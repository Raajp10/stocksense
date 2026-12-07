"""Product list import from Excel (.xlsx) or CSV: read -> preview -> confirm (all rows or none).

Columns are matched by name (any order, common synonyms):
  Name*, SKU, Category, Unit, Cost, Price, Reorder level, Supplier, Opening stock, Location, Description, Barcode
Rows whose SKU already exists UPDATE that product (name, prices, category, unit, reorder
level, supplier). New SKUs CREATE products; their opening stock is recorded in the
ledger. Stock of existing products is never changed here (use Stock reviews for that).
"""
import csv
import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4
from sqlalchemy import select
from ..extensions import db
from ..models import Product, Supplier, Location, Operation
from .common import DomainError, lock_store

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 1000
COLUMNS = {
    'name': ('name', 'product', 'productname', 'item', 'itemname', 'title'),
    'sku': ('sku', 'code', 'itemcode', 'productcode', 'id', 'productid'),
    'barcode': ('barcode', 'ean', 'upc', 'gtin', 'ean13', 'upca'),
    'category': ('category', 'type', 'group', 'department'),
    'unit': ('unit', 'units', 'uom', 'pack'),
    'cost': ('cost', 'unitcost', 'costprice', 'buyprice', 'purchaseprice'),
    'price': ('price', 'sellingprice', 'saleprice', 'retailprice', 'sellprice', 'unitprice'),
    'reorder_level': ('reorderlevel', 'reorder', 'reorderpoint', 'minstock', 'minimum', 'threshold', 'lowstock'),
    'supplier': ('supplier', 'vendor', 'suppliername'),
    'opening_stock': ('openingstock', 'stock', 'quantity', 'qty', 'onhand', 'instock', 'currentstock', 'count'),
    'location': ('location', 'locationcode', 'shelf', 'bin', 'storedat'),
    'description': ('description', 'notes', 'details'),
}
ALIASES = {alias: field for field, names in COLUMNS.items() for alias in names}
TEMPLATE_ROWS = [
    ['Name', 'SKU', 'Category', 'Unit', 'Cost', 'Price', 'Reorder level', 'Supplier', 'Opening stock', 'Location', 'Description', 'Barcode'],
    ['Chai latte mix', 'CHAI-001', 'Pantry', 'bag', 6.20, 9.50, 4, 'Sunrise Pantry', 10, 'B-04', 'Powdered chai for lattes', ''],
    ['Paper straws', 'STR-001', 'Supplies', 'box', 3.15, 0, 5, 'CupCo Supplies', 20, 'B-04', '', ''],
    ['Oat milk', 'OAT-001', 'Dairy alternatives', 'carton', 3.40, 5.75, 6, 'Midwest Dairy', '', '', 'Existing SKU: updates price/cost', ''],
]


def read_rows(data, filename):
    """Return the sheet as a list of rows (lists of cell values). Accepts .xlsx and .csv."""
    if not data or len(data) > MAX_BYTES:
        raise DomainError('Choose an Excel (.xlsx) or CSV file no larger than 5 MB.')
    name = filename.lower()
    if name.endswith('.xls') or data[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        raise DomainError('Old .xls files are not supported. In Excel choose File → Save As → Excel Workbook (.xlsx).')
    if name.endswith('.xlsx') or data[:2] == b'PK':
        from openpyxl import load_workbook  # uses defusedxml when installed (safe XML parsing)
        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise DomainError('This Excel file could not be read. Save it again as .xlsx and retry.') from exc
        try:
            sheet = next((s for s in book.worksheets if s.title.strip().lower() in ('products', 'product list', 'items')), book.worksheets[0])
            rows = []
            for row in sheet.iter_rows(values_only=True):
                rows.append(list(row))
                if len(rows) > MAX_ROWS + 20:
                    raise DomainError(f'Import up to {MAX_ROWS} products at a time. Split the sheet into smaller files.')
            return rows
        finally:
            book.close()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('latin-1')
    rows = list(csv.reader(io.StringIO(text), delimiter=max((',', ';', '\t'), key=text[:2000].count)))
    if len(rows) > MAX_ROWS + 20:
        raise DomainError(f'Import up to {MAX_ROWS} products at a time.')
    return rows


def _key(value):
    """Header key for column matching: "Unit Price ($)" -> "unitprice"."""
    return re.sub(r'[^a-z]', '', str(value or '').lower())


def _text(value, limit):
    """Spreadsheet cell -> trimmed text (12.0 from Excel becomes "12"), cut to `limit` characters."""
    if value is None: return ''
    if isinstance(value, float) and value.is_integer(): value = int(value)
    return ' '.join(str(value).split())[:limit]


def _money(value, label, errors):
    """Cell -> integer cents, or None if blank; adds a readable message to `errors` if invalid."""
    if value is None or str(value).strip() == '': return None
    try:
        number = Decimal(str(value).replace('$', '').replace(',', '').strip())
    except InvalidOperation:
        errors.append(f'{label} “{value}” is not a number.'); return None
    cents = (number * 100).quantize(Decimal('1'), ROUND_HALF_UP)
    if not number.is_finite() or number < 0 or number > 1_000_000 or abs(number * 100 - cents) > Decimal('0.0001'):
        errors.append(f'{label} must be a positive amount with at most 2 decimals.'); return None
    return int(cents)


def _whole(value, label, errors):
    """Cell -> whole number >= 0, or None if blank; adds a readable message to `errors` if invalid."""
    if value is None or str(value).strip() == '': return None
    try:
        number = Decimal(str(value).strip())
        if number != number.to_integral_value() or number < 0 or number > 1_000_000: raise InvalidOperation
        return int(number)
    except InvalidOperation:
        errors.append(f'{label} must be a whole number 0 or more.'); return None


def preview(store_id, rows):
    """Validate every row against this store and describe what confirming would do."""
    header_at = next((i for i, row in enumerate(rows[:20]) if {'name', 'description'} & {ALIASES.get(_key(c)) for c in row}), None)
    if header_at is None:
        raise DomainError('No header row found. The first row needs column names such as Name, SKU, Cost, Price, Opening stock.')
    fields = [ALIASES.get(_key(c)) for c in rows[header_at]]
    if 'name' not in fields:  # many sheets call the product name "Description"
        fields = ['name' if f == 'description' else f for f in fields]
    products = {p.sku.casefold(): p for p in db.session.scalars(select(Product).where(Product.store_id == store_id))}
    suppliers = {s.name.casefold(): s for s in db.session.scalars(select(Supplier).where(Supplier.store_id == store_id, Supplier.archived.is_(False)))}
    locations = {l.code.casefold(): l for l in db.session.scalars(select(Location).where(Location.store_id == store_id, Location.archived.is_(False)))}
    default_location = next((l for l in locations.values() if l.kind == 'backroom'), next(iter(locations.values()), None))
    default_supplier = next(iter(sorted(suppliers.values(), key=lambda s: s.id)), None)
    barcodes = {p.barcode: p.id for p in products.values() if p.barcode}
    out, seen, seen_barcodes = [], set(), set()
    for number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        cells = {f: v for f, v in zip(fields, row) if f}
        if not any(str(v).strip() for v in cells.values() if v is not None): continue
        if len(out) >= MAX_ROWS: raise DomainError(f'Import up to {MAX_ROWS} products at a time.')
        errors = []
        name = _text(cells.get('name'), 120)
        if not name: errors.append('Name is required.')
        sku = _text(cells.get('sku'), 60)
        if sku and not re.fullmatch(r'[A-Za-z0-9_.-]{1,60}', sku):
            errors.append('SKU may only use letters, numbers, dots, underscores and hyphens.')
        existing = products.get(sku.casefold()) if sku else None
        if existing and existing.archived: errors.append(f'SKU {sku} belongs to an archived product. Restore it first.')
        if sku and sku.casefold() in seen: errors.append(f'SKU {sku} appears twice in this file.')
        if sku: seen.add(sku.casefold())
        barcode = None
        if _text(cells.get('barcode'), 48):
            from .scan import barcode_value
            try:
                barcode = barcode_value(_text(cells.get('barcode'), 48))
            except DomainError as exc:
                errors.append(str(exc))
        if barcode:
            owner_of = barcodes.get(barcode)
            if owner_of and (not existing or owner_of != existing.id): errors.append(f'Barcode {barcode} already belongs to another product.')
            if barcode in seen_barcodes: errors.append(f'Barcode {barcode} appears twice in this file.')
            seen_barcodes.add(barcode)
        supplier_name = _text(cells.get('supplier'), 100)
        opening = _whole(cells.get('opening_stock'), 'Opening stock', errors)
        location_code = _text(cells.get('location'), 40)
        location = locations.get(location_code.casefold()) if location_code else default_location
        if location_code and not location: errors.append(f'Location “{location_code}” does not exist. Use a code such as {", ".join(sorted(l.code for l in locations.values())[:3])}.')
        if opening and not location: errors.append('Add a stock location before importing opening stock.')
        item = dict(row=number, name=name, sku=sku, action='update' if existing else 'create', product_id=existing.id if existing else None,
                    category=_text(cells.get('category'), 60), unit=_text(cells.get('unit'), 30),
                    cost_cents=_money(cells.get('cost'), 'Cost', errors), price_cents=_money(cells.get('price'), 'Price', errors),
                    reorder_level=_whole(cells.get('reorder_level'), 'Reorder level', errors),
                    supplier=supplier_name, supplier_id=(suppliers[supplier_name.casefold()].id if supplier_name.casefold() in suppliers else None),
                    new_supplier=bool(supplier_name) and supplier_name.casefold() not in suppliers,
                    opening=opening or 0, location_id=location.id if location else None, location=location.code if location else '',
                    description=_text(cells.get('description'), 1000), barcode=barcode, notes=[], errors=errors)
        if not supplier_name and not existing and default_supplier is None and not errors:
            item['new_supplier'] = True; item['supplier'] = 'General supplier'
        if existing and opening:
            item['notes'].append('Existing product: stock is not changed by imports. Use Stock reviews to correct counts.')
            item['opening'] = 0
        if item['new_supplier']: item['notes'].append(f'New supplier “{item["supplier"]}” will be created.')
        if not existing and not sku: item['notes'].append('A SKU will be generated.')
        if not existing and not item['price_cents']: item['notes'].append('No selling price: the item cannot be sold until the owner sets one.')
        out.append(item)
    if not out: raise DomainError('The sheet has a header but no product rows.')
    return {'rows': out, 'errors': sum(bool(r['errors']) for r in out),
            'creates': sum(r['action'] == 'create' and not r['errors'] for r in out),
            'updates': sum(r['action'] == 'update' and not r['errors'] for r in out),
            'units': sum(r['opening'] for r in out if not r['errors'])}


def apply(actor, rows, token):
    """Create/update every row in ONE transaction. Re-validates against current data; any error = nothing saved."""
    from .inventory import move
    try:
        actor = lock_store(actor, owner=True)
        if not re.fullmatch(r'[a-zA-Z0-9_-]{16,64}', token or ''): raise DomainError('Invalid import token. Upload the file again.')
        fingerprint = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
        previous = db.session.scalar(select(Operation).where(Operation.store_id == actor.store_id, Operation.token == token))
        if previous:
            if previous.fingerprint != fingerprint: raise DomainError('This import was already used for different data.')
            db.session.commit(); return dict(previous.result, duplicate=True)
        check = preview(actor.store_id, [list(TEMPLATE_ROWS[0])] + [[r['name'], r['sku'], r['category'], r['unit'],
            None if r['cost_cents'] is None else Decimal(r['cost_cents']) / 100, None if r['price_cents'] is None else Decimal(r['price_cents']) / 100,
            r['reorder_level'], r['supplier'], r['opening'] or None, r['location'], r['description'], r.get('barcode')] for r in rows])
        bad = [(original, r) for original, r in zip(rows, check['rows']) if r['errors']]
        if bad: raise DomainError(f'Row {bad[0][0]["row"]}: ' + ' '.join(bad[0][1]['errors']) + ' Upload the corrected file again.')
        op = Operation(store_id=actor.store_id, token=token, fingerprint=fingerprint, kind='catalog_import', actor_id=actor.id)
        db.session.add(op); db.session.flush()
        suppliers = {s.name.casefold(): s for s in db.session.scalars(select(Supplier).where(Supplier.store_id == actor.store_id, Supplier.archived.is_(False)))}
        default_supplier = next(iter(sorted(suppliers.values(), key=lambda s: s.id)), None)
        created = updated = units = 0
        for r in check['rows']:
            supplier = suppliers.get(r['supplier'].casefold()) if r['supplier'] else default_supplier
            if supplier is None:
                supplier = Supplier(store_id=actor.store_id, name=r['supplier'] or 'General supplier')
                db.session.add(supplier); db.session.flush(); suppliers[supplier.name.casefold()] = supplier
            if r['action'] == 'update':
                p = db.session.get(Product, r['product_id'])
                p.name = r['name']
                for field in ('category', 'unit', 'description'):
                    if r[field]: setattr(p, field, r[field])
                for field in ('cost_cents', 'price_cents', 'reorder_level'):
                    if r[field] is not None: setattr(p, field, r[field])
                if r['supplier']: p.supplier_id = supplier.id
                if r['barcode']: p.barcode = r['barcode']
                updated += 1
            else:
                p = Product(store_id=actor.store_id, supplier_id=supplier.id, name=r['name'], sku=r['sku'] or 'XL-' + uuid4().hex[:8].upper(),
                            category=r['category'] or 'General', unit=r['unit'] or 'unit', description=r['description'],
                            cost_cents=r['cost_cents'] or 0, price_cents=r['price_cents'] or 0, reorder_level=r['reorder_level'] or 0,
                            barcode=r['barcode'])
                db.session.add(p); db.session.flush(); created += 1
                if r['opening']:
                    move(actor, op, p, r['location_id'], r['opening'], 'Opening balance (Excel import)', 'opening'); units += r['opening']
        op.result = {'created': created, 'updated': updated, 'units': units}
        db.session.commit()
        return dict(op.result, duplicate=False)
    except Exception:
        db.session.rollback(); raise


def template_xlsx():
    """A ready-to-fill Excel template with example rows and a How-to sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    book = Workbook(); sheet = book.active; sheet.title = 'Products'
    for row in TEMPLATE_ROWS: sheet.append(row)
    for cell in sheet[1]: cell.font = Font(bold=True); cell.fill = PatternFill('solid', fgColor='E8ECE4')
    for column, width in zip('ABCDEFGHIJKL', (24, 12, 18, 10, 8, 8, 13, 18, 14, 10, 32, 16)): sheet.column_dimensions[column].width = width
    sheet.freeze_panes = 'A2'
    help_sheet = book.create_sheet('How to')
    for line in ['StockSense product import', '',
                 'Name is required. Other columns are optional and can be in any order.',
                 'SKU: if it matches an existing product, that product is UPDATED (prices, category, unit, reorder level, supplier).',
                 'New SKU or blank SKU: a new product is CREATED (a SKU is generated when blank).',
                 'Opening stock + Location (e.g. B-04): starting quantity for NEW products only. Blank location = backroom.',
                 'Supplier: matched by name; a new name creates a new supplier.',
                 'Barcode (optional): the EAN/UPC printed on the package, so the camera or a USB scanner finds the product.',
                 'Cost / Price: numbers like 3.50. Reorder level / Opening stock: whole numbers.',
                 'You will see a preview with any errors before anything is saved.']:
        help_sheet.append([line])
    help_sheet.column_dimensions['A'].width = 110; help_sheet['A1'].font = Font(bold=True, size=14)
    out = io.BytesIO(); book.save(out); return out.getvalue()
