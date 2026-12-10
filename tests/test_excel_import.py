"""Excel/CSV product import (preview -> confirm, all-or-nothing) and Excel supplier bills."""
import io
from pathlib import Path
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from app.extensions import db
from app.models import Product, Supplier, StockMovement
from app.services.catalog_import import read_rows, preview, apply, template_xlsx
from app.services.common import DomainError
from app.services.document_reader import extract_document, parse_text
from app.services.inventory import quantity, reconciliation

HEADER = ['Name', 'SKU', 'Category', 'Unit', 'Cost', 'Price', 'Reorder level', 'Supplier', 'Opening stock', 'Location']


def xlsx(rows, title='Products'):
    """Create a workbook with the given import rows."""
    book = Workbook(); sheet = book.active; sheet.title = title
    for row in rows: sheet.append(row)
    out = io.BytesIO(); book.save(out); return out.getvalue()


def existing_sku():
    """Create or find a product matching the import SKU."""
    return db.session.scalar(select(Product.sku).where(Product.store_id == 1).order_by(Product.id))


def test_preview_creates_updates_and_flags_errors(app):
    """Verify preview creates updates and flags errors."""
    sku = existing_sku()
    rows = read_rows(xlsx([HEADER,
        ['Chai latte mix', 'CHAI-001', 'Pantry', 'bag', 6.2, 9.5, 4, 'Brand New Supplier', 10, ''],
        ['Renamed item', sku, '', '', 3.4, 5.75, 6, '', 50, ''],
        ['', 'BAD-1', '', '', 'abc', -1, 2.5, '', 'x', 'ZZ-99'],
        [None] * 10]), 'list.xlsx')
    result = preview(1, rows)
    new, update, bad = result['rows']
    assert (new['action'], new['cost_cents'], new['price_cents'], new['opening'], new['new_supplier']) == ('create', 620, 950, 10, True)
    assert update['action'] == 'update' and update['opening'] == 0 and any('not changed' in n for n in update['notes'])
    assert bad['row'] == 4 and len(bad['errors']) >= 4  # name, cost, price, reorder, stock, location
    assert result['errors'] == 1 and result['creates'] == 1 and result['updates'] == 1


def test_apply_is_atomic_creates_supplier_opening_stock_and_updates(app, owner):
    """Verify apply is atomic creates supplier opening stock and updates."""
    sku = existing_sku()
    before = {p.sku: quantity(1, p.id) for p in db.session.scalars(select(Product).where(Product.store_id == 1))}
    rows = preview(1, read_rows(xlsx([HEADER,
        ['Chai latte mix', 'CHAI-001', 'Pantry', 'bag', 6.2, 9.5, 4, 'Brand New Supplier', 10, ''],
        ['Paper straws', '', 'Supplies', 'box', '3.15', '', 5, '', 0, ''],
        ['Renamed item', sku, '', '', 3.4, 5.75, 6, '', '', '']]), 'x.xlsx'))['rows']
    result = apply(owner, rows, 'excel-import-token-0001')
    assert result == {'created': 2, 'updated': 1, 'units': 10, 'duplicate': False}
    chai = db.session.scalar(select(Product).where(Product.sku == 'CHAI-001'))
    assert quantity(1, chai.id) == 10 and chai.price_cents == 950
    assert db.session.scalar(select(Supplier).where(Supplier.name == 'Brand New Supplier', Supplier.store_id == 1))
    straws = db.session.scalar(select(Product).where(Product.name == 'Paper straws'))
    assert straws.sku.startswith('XL-') and straws.price_cents == 0
    renamed = db.session.scalar(select(Product).where(Product.sku == sku, Product.store_id == 1))
    assert renamed.name == 'Renamed item' and renamed.cost_cents == 340 and quantity(1, renamed.id) == before[sku]
    assert reconciliation(1) == []
    assert apply(owner, rows, 'excel-import-token-0001')['duplicate'] is True  # double click = one import
    assert db.session.scalar(select(db.func.count()).select_from(Product).where(Product.sku == 'CHAI-001')) == 1


def test_any_bad_row_saves_nothing(app, owner):
    """Verify any bad row saves nothing."""
    count = db.session.scalar(select(db.func.count()).select_from(Product))
    rows = preview(1, read_rows(xlsx([HEADER, ['Good', 'G-1', '', '', 1, 2, 1, '', 5, ''], ['Bad', 'G-1', '', '', 1, 2, 1, '', 5, '']]), 'x.xlsx'))['rows']
    with pytest.raises(DomainError, match='appears twice'):
        apply(owner, rows, 'excel-import-token-0002')
    assert db.session.scalar(select(db.func.count()).select_from(Product)) == count


def test_staff_cannot_apply(app):
    """Verify staff cannot apply."""
    from app.models import User
    staff = db.session.scalar(select(User).where(User.email == 'staff@test.test'))
    rows = preview(1, read_rows(xlsx([HEADER, ['Good', 'G-2', '', '', 1, 2, 1, '', 0, '']]), 'x.xlsx'))['rows']
    with pytest.raises(DomainError):
        apply(staff, rows, 'excel-import-token-0003')


def test_csv_description_header_and_xls_rejected(app):
    """Verify csv description header and xls rejected."""
    rows = read_rows('Description;Qty;Selling price\nGranola bites;12;2.50\n'.encode(), 'list.csv')
    item = preview(1, rows)['rows'][0]
    assert (item['name'], item['opening'], item['price_cents']) == ('Granola bites', 12, 250)
    with pytest.raises(DomainError, match='xlsx'):
        read_rows(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'0' * 100, 'old.xls')
    with pytest.raises(DomainError, match='header'):
        preview(1, [['a', 'b'], [1, 2]])


def test_template_downloads_as_valid_workbook_that_previews(app):
    """Verify template downloads as valid workbook that previews."""
    book = load_workbook(io.BytesIO(template_xlsx()))
    assert book.sheetnames == ['Products', 'How to']
    assert preview(1, read_rows(template_xlsx(), 'template.xlsx'))['rows'][0]['name'] == 'Chai latte mix'


def test_http_flow_owner_preview_confirm_and_staff_forbidden(signed_in, client):
    """Verify http flow owner preview confirm and staff forbidden."""
    data = {'sheet': (io.BytesIO(xlsx([HEADER, ['Web import item', 'WEB-1', 'Pantry', 'unit', 1, 2, 1, '', 3, '']])), 'web.xlsx')}
    page = signed_in.post('/products/import', data=data, content_type='multipart/form-data')
    assert page.status_code == 200 and b'Web import item' in page.data and b'Import 1 products' in page.data
    token = page.data.split(b'name="token" value="')[1].split(b'"')[0].decode()
    done = signed_in.post('/products/import/confirm', data={'token': token}, follow_redirects=True)
    assert b'1 new products' in done.data
    assert signed_in.post('/products/import/confirm', data={'token': token}, follow_redirects=True).data.count(b'expired') == 1
    assert signed_in.get('/products/import/template.xlsx').data[:2] == b'PK'
    signed_in.post('/logout'); signed_in.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert signed_in.get('/products/import').status_code == 403


def test_excel_supplier_bill_reads_like_any_other_bill():
    """Verify excel supplier bill reads like any other bill."""
    data = xlsx([['Lakeshore Bakery'], ['Invoice:', 'LB-3307'], [], ['Description', 'Qty', 'Unit Price', 'Amount'],
                 ['Blueberry muffins', 24, 1.10, 26.40], ['Banana bread', 16, 0.9, 14.4], [], [None, None, 'Total', 40.8]], 'Invoice')
    parsed = parse_text(extract_document(data, 'bill.xlsx'))
    assert [(l['name'], l['quantity'], l['cost']) for l in parsed['lines']] == [('Blueberry muffins', '24', '1.10'), ('Banana bread', '16', '0.90')]
    assert parsed['metadata']['total'] == '40.80' and parsed['metadata']['reference'] == 'LB-3307' and parsed['validation']['balanced']


def test_demo_excel_files_are_valid():
    """Verify demo excel files are valid."""
    root = Path(__file__).parents[1] / 'DEMO'
    assert parse_text(extract_document((root / 'bills/6_supplier_bill.xlsx').read_bytes(), '6_supplier_bill.xlsx'))['validation']['balanced']
    assert len(read_rows((root / 'excel/new_products.xlsx').read_bytes(), 'new_products.xlsx')) == 9
