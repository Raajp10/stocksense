"""Import a day's (or week's) sales from the till/POS export: Square, Toast, Clover or any CSV/Excel.

Why: a café will not type every latte. The till already knows what sold, so the owner
uploads its "item sales" export, checks a preview, and StockSense records the sales
(stock down, sales history up, reorder suggestions updated) in one transaction.

Columns are matched by name: Item/Name, SKU/Barcode, Qty, Date, and either a unit
price or a gross-sales amount. Rows for the same product and date are combined.
The same file can never be imported twice (tokens derive from the file's content).
"""
import hashlib
import re
from datetime import date, datetime, timedelta, time, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from sqlalchemy import select
from ..extensions import db
from ..models import Product, Location, Operation, Sale, Store, MenuItem, MenuSale
from .common import DomainError, lock_store, scoped
from .catalog_import import _key, _text
from .documents import name_key, name_sizes
from .inventory import quantity

COLUMNS = {
    'name': ('item', 'itemname', 'name', 'product', 'productname', 'description', 'menuitem'),
    'sku': ('sku', 'code', 'itemcode', 'productcode', 'plu'),
    'barcode': ('barcode', 'ean', 'upc', 'gtin'),
    'quantity': ('qty', 'quantity', 'qtysold', 'quantitysold', 'unitssold', 'itemssold', 'count', 'sold', 'units', 'itemsold', 'numberofitems'),
    'date': ('date', 'day', 'saledate', 'businessdate', 'solddate', 'orderdate'),
    'price': ('price', 'unitprice', 'itemprice', 'pricepoint', 'avgprice', 'averageprice'),
    'amount': ('grosssales', 'netsales', 'sales', 'total', 'amount', 'revenue', 'itemtotal', 'grossamount'),
    'category': ('category',),
}
ALIASES = {alias: field for field, names in COLUMNS.items() for alias in names}
DATE_FORMATS = ('%Y-%m-%d', '%m/%d/%Y', '%m/%d/%y', '%d.%m.%Y', '%b %d, %Y', '%B %d, %Y', '%Y/%m/%d')


def _date(value, today):
    if value in (None, ''):
        return today
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().split(' ')[0] if re.match(r'\d{4}-\d{2}-\d{2} ', str(value)) else str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f'date “{value}” is not recognized (use 2026-11-29 or 11/29/2026)')


def _cents(value):
    if value in (None, ''):
        return None
    number = Decimal(str(value).replace('$', '').replace(',', '').strip())
    if not number.is_finite() or number < 0:
        raise InvalidOperation
    return int((number * 100).quantize(Decimal('1')))


def _amount(milli):
    """2750 -> '2.75'; 3000 -> '3'."""
    return f'{milli / 1000:.3f}'.rstrip('0').rstrip('.')


def _deduct(actor, op, product, qty, locations, reason):
    """Take `qty` whole units off stock, from `locations` in order. Returns the first location used."""
    from .inventory import move
    remaining, first = qty, None
    for location in locations:
        take = min(remaining, quantity(actor.store_id, product.id, location.id))
        if take:
            move(actor, op, product, location.id, -take, reason)
            first = first or location.id; remaining -= take
        if not remaining:
            break
    if remaining:
        raise DomainError(f'Not enough {product.name} in stock to record these sales. Record the missing delivery or a stock count first.')
    return first


def preview(store_id, rows, file_bytes):
    """Match each sales row to a product and combine per product+day. Nothing is saved."""
    store = db.session.get(Store, store_id)
    today = datetime.now(ZoneInfo(store.timezone)).date()
    header_at = next((i for i, row in enumerate(rows[:25]) if 'quantity' in {ALIASES.get(_key(c)) for c in row}
                      and {'name', 'sku', 'barcode'} & {ALIASES.get(_key(c)) for c in row}), None)
    if header_at is None:
        raise DomainError('No header row found. The till export needs an item (or SKU) column and a quantity column.')
    fields = [ALIASES.get(_key(c)) for c in rows[header_at]]
    products = db.session.scalars(select(Product).where(Product.store_id == store_id, Product.archived.is_(False))).all()
    by_code = {p.sku.casefold(): p for p in products} | {p.barcode: p for p in products if p.barcode}
    menu_items = db.session.scalars(select(MenuItem).where(MenuItem.store_id == store_id, MenuItem.archived.is_(False))).all()
    out, combined, problems = [], {}, []
    for number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        cells = {f: v for f, v in zip(fields, row) if f}
        if not any(str(v).strip() for v in cells.values() if v is not None):
            continue
        name = _text(cells.get('name'), 120)
        if re.match(r'^(total|subtotal|grand total|summary)\b', name, re.I):
            continue  # report footer lines
        errors = []
        code = _text(cells.get('sku'), 60) or _text(cells.get('barcode'), 48)
        product = by_code.get(code.casefold()) or by_code.get(code) if code else None
        if not product and name:
            same = [p for p in products if name_key(p.name) == name_key(name)
                    and not (name_sizes(name) and name_sizes(p.name) and name_sizes(name) != name_sizes(p.name))]
            product = same[0] if len(same) == 1 else None
        menu_item = None
        if not product and name:  # a drink/dish the till sells: its recipe says which products it uses
            same = [m for m in menu_items if name_key(m.name) == name_key(name)
                    and not (name_sizes(name) and name_sizes(m.name) and name_sizes(name) != name_sizes(m.name))]
            menu_item = same[0] if len(same) == 1 else None
        if not product and not menu_item:
            errors.append('Not in your products or menu. Add it under Products or Menu & recipes (or check the name/SKU), then import again.')
        try:
            qty = Decimal(str(cells.get('quantity', '')).strip() or '0')
            if qty != qty.to_integral_value() or qty < 0:
                raise InvalidOperation
            qty = int(qty)
        except InvalidOperation:
            errors.append('Quantity must be a whole number.'); qty = 0
        try:
            day = _date(cells.get('date'), today)
            if day > today or (today - day).days > 366:
                errors.append('Date must be within the last year and not in the future.')
        except ValueError as exc:
            errors.append(str(exc).capitalize() + '.'); day = today
        try:
            unit = _cents(cells.get('price'))
            amount = _cents(cells.get('amount'))
        except InvalidOperation:
            errors.append('Price/amount must be a number.'); unit = amount = None
        if unit is None and amount is not None and qty:
            unit = round(amount / qty)
        thing = product or menu_item
        if unit is None and thing:
            unit = thing.price_cents
        if thing and not unit:
            errors.append(f'{thing.name} has no selling price. Set one, or include a price/amount column.')
        if qty == 0 and not errors:
            continue  # items with no sales in the report
        item = dict(row=number, name=name or (thing.name if thing else code), code=code, product_id=product.id if product else None,
                    product=thing.name if thing else '', quantity=qty, unit_cents=unit or 0, day=day.isoformat(), errors=errors)
        out.append(item)
        if errors:
            problems.append(item)
        else:
            key = ('menu' if menu_item else 'product', thing.id, day.isoformat(), item['unit_cents'])
            if key in combined:
                combined[key]['quantity'] += qty
            elif menu_item:
                combined[key] = dict(kind='menu', menu_item_id=menu_item.id, product=menu_item.name, unit='serving', day=day.isoformat(),
                                     quantity=qty, unit_cents=item['unit_cents'],
                                     uses=[(l.product_id, l.product.name, l.milli, l.product.unit) for l in menu_item.lines])
            else:
                combined[key] = dict(kind='product', product_id=product.id, product=product.name, unit=product.unit, day=day.isoformat(),
                                     quantity=qty, unit_cents=item['unit_cents'])
    if not out:
        raise DomainError('No sales rows found under the header.')
    lines = sorted(combined.values(), key=lambda l: (l['day'], l['product']))
    # Stock check: whole units sold directly + recipe usage (thousandths, on top of each product's carry).
    whole_need, milli_need = {}, {}
    for line in lines:
        if line['kind'] == 'product':
            whole_need[line['product_id']] = whole_need.get(line['product_id'], 0) + line['quantity']
        else:
            for pid, _, milli, _ in line['uses']:
                milli_need[pid] = milli_need.get(pid, 0) + line['quantity'] * milli
    short = {}
    for pid in set(whole_need) | set(milli_need):
        product = db.session.get(Product, pid)
        need = whole_need.get(pid, 0) + (product.usage_carry + milli_need.get(pid, 0)) // 1000
        stock = quantity(store_id, pid)
        if need > stock:
            short[pid] = f'{product.name}: only {stock} {product.unit} recorded in stock but these sales use {need}. Record the missing delivery or a stock count first.'
    for line in lines:
        if line['kind'] == 'product':
            line['stock'] = quantity(store_id, line['product_id'])
            pids = [line['product_id']]
        else:
            line['stock'] = None
            line['uses_text'] = ', '.join(f"{_amount(milli * line['quantity'])} {unit} {name}" for _, name, milli, unit in line['uses'])
            pids = [u[0] for u in line['uses']]
        problems_here = [short[p] for p in pids if p in short]
        if problems_here:
            line['error'] = ' '.join(problems_here)
    digest = hashlib.sha256(file_bytes).hexdigest()
    already = db.session.scalar(select(Operation.id).where(Operation.store_id == store_id, Operation.token == f'pos-{digest[:40]}-0'))
    return {'rows': out, 'lines': lines, 'problems': len(problems), 'digest': digest, 'already_imported': bool(already),
            'units': sum(l['quantity'] for l in lines), 'revenue_cents': sum(l['quantity'] * l['unit_cents'] for l in lines),
            'blocked': bool(already) or any('error' in l for l in lines)}


def apply(actor, lines, digest, location_order, skip_unmatched_ok=True):
    """Record every combined line as a sale, in one transaction. Stock comes from `location_order` first."""
    try:
        actor = lock_store(actor, owner=True)
        if not re.fullmatch(r'[0-9a-f]{64}', digest or ''):
            raise DomainError('Upload the till file again.')
        if db.session.scalar(select(Operation.id).where(Operation.store_id == actor.store_id, Operation.token == f'pos-{digest[:40]}-0')):
            raise DomainError('This till report was already imported, so its sales were not recorded twice.')
        store = db.session.get(Store, actor.store_id)
        locations = [scoped(Location, lid, actor.store_id, True) for lid in location_order]
        units = revenue = 0
        for index, line in enumerate(lines):
            qty, price = int(line['quantity']), int(line['unit_cents'])
            day = date.fromisoformat(line['day'])
            effective = datetime.combine(day, time(12), ZoneInfo(store.timezone)).astimezone(timezone.utc).replace(tzinfo=None)
            effective = min(effective, datetime.now(timezone.utc).replace(tzinfo=None))  # today's report: not in the future
            if qty <= 0 or price <= 0:
                raise DomainError(f'{line.get("product", "A line")}: quantity and price must be positive.')
            if line.get('kind', 'product') == 'product':
                product = scoped(Product, int(line['product_id']), actor.store_id, True)
                op = Operation(store_id=actor.store_id, token=f'pos-{digest[:40]}-{index}', fingerprint=digest,
                               kind='sale', actor_id=actor.id, result={'source': 'till import', 'line': index})
                db.session.add(op); db.session.flush()
                first = _deduct(actor, op, product, qty, locations, f'Till sales {line["day"]}')
                db.session.add(Sale(store_id=actor.store_id, product_id=product.id, location_id=first, quantity=qty,
                                    price_cents=price, actor_id=actor.id, operation_id=op.id, effective_at=effective))
            else:  # a menu item: record the menu sale, then use its recipe ingredients
                item = scoped(MenuItem, int(line['menu_item_id']), actor.store_id, True)
                if not item.lines:
                    raise DomainError(f'{item.name} has no recipe. Add its ingredients under Menu & recipes.')
                op = Operation(store_id=actor.store_id, token=f'pos-{digest[:40]}-{index}', fingerprint=digest,
                               kind='menu_sale', actor_id=actor.id, result={'source': 'till import', 'line': index})
                db.session.add(op); db.session.flush()
                menu_sale = MenuSale(store_id=actor.store_id, menu_item_id=item.id, quantity=qty, price_cents=price,
                                     cost_cents=round(qty * item.cost_cents), actor_id=actor.id, operation_id=op.id, effective_at=effective)
                db.session.add(menu_sale); db.session.flush()
                for k, recipe in enumerate(item.lines):
                    product = scoped(Product, recipe.product_id, actor.store_id, True)
                    total = product.usage_carry + qty * recipe.milli
                    whole, product.usage_carry = divmod(total, 1000)
                    if not whole:
                        continue  # less than one unit used so far: carried to the next sale
                    use = Operation(store_id=actor.store_id, token=f'pos-{digest[:40]}-{index}-{k}', fingerprint=digest,
                                    kind='sale', actor_id=actor.id, result={'source': 'till import', 'menu_item': item.id})
                    db.session.add(use); db.session.flush()
                    first = _deduct(actor, use, product, whole, locations, f'Used in {qty} × {item.name} · till {line["day"]}')
                    db.session.add(Sale(store_id=actor.store_id, product_id=product.id, location_id=first, quantity=whole,
                                        price_cents=0, actor_id=actor.id, operation_id=use.id, effective_at=effective,
                                        menu_sale_id=menu_sale.id))
            units += qty; revenue += qty * price
        db.session.commit()
        return {'lines': len(lines), 'units': units, 'revenue_cents': revenue}
    except Exception:
        db.session.rollback(); raise
