"""Import a day's (or week's) sales from the till/POS export: Square, Toast, Clover or any CSV/Excel.

Why: a café will not type every latte. The till already knows what sold, so the owner
uploads its "item sales" export, checks a preview, and StockSense records the sales
(stock down, sales history up, reorder suggestions updated) in one transaction.

Columns are matched by name: Item/Name, SKU/Barcode, Qty, Date, and either a unit
price or a gross-sales amount. Rows for the same product and date are combined.
Duplicates: when the export has a transaction/receipt ID column, each receipt line gets a permanent key and a
line that was already recorded is skipped (never counted twice). Without IDs, a file whose sales content matches
an earlier import is refused, and sales for a product and day that already has imported sales are flagged so
the owner must confirm they are different sales.
"""
import json
import hashlib
import re
from datetime import date, datetime, time, timezone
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
    'transaction': ('transactionid', 'transaction', 'receiptid', 'receiptnumber', 'receiptno', 'receipt', 'orderid', 'ordernumber',
                    'ticketid', 'ticketnumber', 'ticket', 'checknumber', 'checkid', 'paymentid', 'saleid'),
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
        txid = _text(cells.get('transaction'), 80)
        item = dict(row=number, name=name or (product.name if product else code), code=code, product_id=product.id if product else None,
                    product=product.name if product else '', quantity=qty, unit_cents=unit or 0, day=day.isoformat(), errors=errors,
                    transaction=txid)
        out.append(item)
        if errors:
            problems.append(item)
        else:
            key = (product.id, day.isoformat(), item['unit_cents'], txid)
            if key in combined:
                combined[key]['quantity'] += qty
            else:
                combined[key] = dict(product_id=product.id, product=product.name, unit=product.unit, day=day.isoformat(),
                                     quantity=qty, unit_cents=item['unit_cents'], transaction=txid)
    if not out:
        raise DomainError('No sales rows found under the header.')
    lines = sorted(combined.values(), key=lambda l: (l['day'], l['product'], l['transaction']))
    digest = hashlib.sha256(file_bytes).hexdigest()
    content = content_digest(store_id, lines)
    already = bool(db.session.scalar(select(Operation.id).where(Operation.store_id == store_id, Operation.token.in_(
        [f'pos-{digest[:40]}-0', f'pos-{content[:40]}-0']))))
    recorded = set(db.session.scalars(select(Operation.token).where(Operation.store_id == store_id,
        Operation.token.in_([line_token(store_id, l) for l in lines if l['transaction']])))) if lines else set()
    imported_days = _imported_days(store_id, store.timezone, lines)
    for line in lines:
        if line['transaction'] and line_token(store_id, line) in recorded:
            line['duplicate'] = f'Receipt {line["transaction"]} was already imported. Skipped.'
        elif not line['transaction'] and (line['product_id'], line['day']) in imported_days:
            line['overlap'] = 'Imported sales already exist for this product on this day. Check this is not the same sale.'
    todo = [l for l in lines if 'duplicate' not in l]
    need = {}
    for line in todo:  # stock check against current totals (all locations), only for what will be recorded
        line['stock'] = quantity(store_id, line['product_id'])
        need[line['product_id']] = need.get(line['product_id'], 0) + line['quantity']
    for line in todo:
        if need[line['product_id']] > line['stock']:
            line['error'] = f'Only {line["stock"]} {line["unit"]} recorded in stock but the till sold {need[line["product_id"]]}. Record the missing delivery or a stock count first.'
    return {'rows': out, 'lines': lines, 'problems': len(problems), 'digest': digest, 'content': content, 'already_imported': already,
            'ready': len(todo), 'skipped': len(lines) - len(todo), 'overlaps': sum('overlap' in l for l in todo),
            'units': sum(l['quantity'] for l in todo), 'revenue_cents': sum(l['quantity'] * l['unit_cents'] for l in todo),
            'blocked': already or not todo or any('error' in l for l in todo)}


def content_digest(store_id, lines):
    """Fingerprint of the sales themselves (not the file bytes), so a re-saved or converted copy is still recognised."""
    body = [[l['product_id'], l['day'], l['quantity'], l['unit_cents'], l['transaction']] for l in lines]
    return hashlib.sha256(json.dumps([store_id, body]).encode()).hexdigest()


def line_token(store_id, line):
    """Permanent key for one product on one till receipt: the same receipt line can only ever be recorded once."""
    key = f"{store_id}|{line['transaction'].strip().casefold()}|{line['product_id']}|{line['day']}"
    return 'pos-tx-' + hashlib.sha256(key.encode()).hexdigest()[:40]


def _imported_days(store_id, zone, lines):
    """(product, local day) pairs that already have imported till sales."""
    ids = {l['product_id'] for l in lines if not l['transaction']}
    if not ids:
        return set()
    rows = db.session.execute(select(Sale.product_id, Sale.effective_at).join(Operation, Operation.id == Sale.operation_id)
        .where(Sale.store_id == store_id, Sale.product_id.in_(ids), Operation.token.like('pos-%'))).all()
    tz = ZoneInfo(zone)
    return {(pid, at.replace(tzinfo=timezone.utc).astimezone(tz).date().isoformat()) for pid, at in rows}


def apply(actor, lines, digest, location_order, content=None, filename='', confirm_overlap=False):
    """Record the previewed lines as sales in one transaction. Stock comes from `location_order` first.

    Receipt lines already recorded (same transaction ID) are skipped, so a repeated import never adds revenue or
    takes stock twice. Returns counts of imported and skipped lines.
    """
    from .inventory import move
    try:
        actor = lock_store(actor, owner=True)
        if not re.fullmatch(r'[0-9a-f]{64}', digest or '') or (content and not re.fullmatch(r'[0-9a-f]{64}', content)):
            raise DomainError('Upload the till file again.')
        tokens = [f'pos-{digest[:40]}-0'] + ([f'pos-{content[:40]}-0'] if content else [])
        if db.session.scalar(select(Operation.id).where(Operation.store_id == actor.store_id, Operation.token.in_(tokens))):
            raise DomainError('This till report was already imported, so its sales were not recorded twice.')
        store = db.session.get(Store, actor.store_id)
        if not confirm_overlap and _imported_days(actor.store_id, store.timezone, lines) & {(l['product_id'], l['day']) for l in lines if not l.get('transaction')}:
            raise DomainError('Some of these products already have imported sales on the same day. Tick the box to confirm they are different sales.')
        locations = [scoped(Location, lid, actor.store_id, True) for lid in location_order]
        units = revenue = imported = skipped = 0
        base = (content or digest)[:40]
        for index, line in enumerate(lines):
            line.setdefault('transaction', '')
            product = scoped(Product, int(line['product_id']), actor.store_id, True)
            qty, price = int(line['quantity']), int(line['unit_cents'])
            if qty <= 0 or price <= 0:
                raise DomainError(f'{product.name}: quantity and price must be positive.')
            token = line_token(actor.store_id, line) if line['transaction'] else f'pos-{base}-{index}'
            if line['transaction'] and db.session.scalar(select(Operation.id).where(Operation.store_id == actor.store_id, Operation.token == token)):
                skipped += 1
                continue
            op = Operation(store_id=actor.store_id, token=token, fingerprint=digest, kind='sale', actor_id=actor.id,
                           result={'source': 'till import', 'line': index, 'file': filename[:120], 'transaction': line['transaction']})
            db.session.add(op); db.session.flush()
            remaining, first = qty, None
            for location in locations:  # shelf first, then backroom, etc.
                take = min(remaining, quantity(actor.store_id, product.id, location.id))
                if take:
                    move(actor, op, product, location.id, -take, f'Till sales {line["day"]}' + (f' · receipt {line["transaction"]}' if line['transaction'] else ''))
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
            units += qty; revenue += qty * price; imported += 1
        if not imported:
            raise DomainError('Every line in this report was already imported. Nothing was added.')
        db.session.commit()
        return {'lines': imported, 'skipped': skipped, 'units': units, 'revenue_cents': revenue}
    except Exception:
        db.session.rollback(); raise
