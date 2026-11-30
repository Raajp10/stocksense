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
from ..models import Product, Location, Operation, Sale, Store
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
        if not product:
            errors.append('Not in your product list. Add it under Products (or check the name/SKU), then import again.')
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
        if unit is None and product:
            unit = product.price_cents
        if product and not unit:
            errors.append(f'{product.name} has no selling price. Set one, or include a price/amount column.')
        if qty == 0 and not errors:
            continue  # items with no sales in the report
        item = dict(row=number, name=name or (product.name if product else code), code=code, product_id=product.id if product else None,
                    product=product.name if product else '', quantity=qty, unit_cents=unit or 0, day=day.isoformat(), errors=errors)
        out.append(item)
        if errors:
            problems.append(item)
        else:
            key = (product.id, day.isoformat(), item['unit_cents'])
            if key in combined:
                combined[key]['quantity'] += qty
            else:
                combined[key] = dict(product_id=product.id, product=product.name, unit=product.unit, day=day.isoformat(),
                                     quantity=qty, unit_cents=item['unit_cents'])
    if not out:
        raise DomainError('No sales rows found under the header.')
    lines = sorted(combined.values(), key=lambda l: (l['day'], l['product']))
    for line in lines:  # stock check against current totals (all locations)
        line['stock'] = quantity(store_id, line['product_id'])
    need = {}
    for line in lines:
        need[line['product_id']] = need.get(line['product_id'], 0) + line['quantity']
    for line in lines:
        if need[line['product_id']] > line['stock']:
            line['error'] = f'Only {line["stock"]} {line["unit"]} recorded in stock but the till sold {need[line["product_id"]]}. Record the missing delivery or a stock count first.'
    digest = hashlib.sha256(file_bytes).hexdigest()
    already = db.session.scalar(select(Operation.id).where(Operation.store_id == store_id, Operation.token == f'pos-{digest[:40]}-0'))
    return {'rows': out, 'lines': lines, 'problems': len(problems), 'digest': digest, 'already_imported': bool(already),
            'units': sum(l['quantity'] for l in lines), 'revenue_cents': sum(l['quantity'] * l['unit_cents'] for l in lines),
            'blocked': bool(already) or any('error' in l for l in lines)}


def apply(actor, lines, digest, location_order, skip_unmatched_ok=True):
    """Record every combined line as a sale, in one transaction. Stock comes from `location_order` first."""
    from .inventory import move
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
            product = scoped(Product, int(line['product_id']), actor.store_id, True)
            qty, price = int(line['quantity']), int(line['unit_cents'])
            if qty <= 0 or price <= 0:
                raise DomainError(f'{product.name}: quantity and price must be positive.')
            op = Operation(store_id=actor.store_id, token=f'pos-{digest[:40]}-{index}', fingerprint=digest,
                           kind='sale', actor_id=actor.id, result={'source': 'till import', 'line': index})
            db.session.add(op); db.session.flush()
            remaining, first = qty, None
            for location in locations:  # shelf first, then backroom, etc.
                take = min(remaining, quantity(actor.store_id, product.id, location.id))
                if take:
                    move(actor, op, product, location.id, -take, f'Till sales {line["day"]}')
                    first = first or location.id; remaining -= take
                if not remaining:
                    break
            if remaining:
                raise DomainError(f'Not enough {product.name} in stock to record {qty} sold. Record the missing delivery or a stock count first.')
            day = date.fromisoformat(line['day'])
            effective = datetime.combine(day, time(12), ZoneInfo(store.timezone)).astimezone(timezone.utc).replace(tzinfo=None)
            effective = min(effective, datetime.now(timezone.utc).replace(tzinfo=None))  # today's report: not in the future
            db.session.add(Sale(store_id=actor.store_id, product_id=product.id, location_id=first, quantity=qty,
                                price_cents=price, actor_id=actor.id, operation_id=op.id, effective_at=effective))
            units += qty; revenue += qty * price
        db.session.commit()
        return {'lines': len(lines), 'units': units, 'revenue_cents': revenue}
    except Exception:
        db.session.rollback(); raise
