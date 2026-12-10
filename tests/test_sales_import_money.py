"""Till/POS sales import (Square/Toast/Clover CSV or Excel) and the owner's money insights."""
import io
from pathlib import Path
from datetime import timedelta
import pytest
from openpyxl import Workbook
from sqlalchemy import select, func
from app.extensions import db
from app.models import Product, Sale, Location
from app.services.catalog_import import read_rows
from app.services.common import DomainError
from app.services.inventory import quantity, reconciliation
from app.services.reporting import report
from app.services.sales_import import preview, apply

SQUARE = b"""Item Sales Report,,,,
Item Name,Item Variation,SKU,Items Sold,Gross Sales
Oat milk,1 L,,2,$11.00
Oat milk,1 L,OAT-001,1,$5.50
Blueberry muffin,Each,,4,$14.00
Total,,,7,$30.50
"""


def locs():
    """Create the locations needed by this money test."""
    return [l.id for l in db.session.scalars(select(Location).where(Location.store_id == 1).order_by(Location.kind.desc()))]


def test_square_report_preview_combines_rows_and_skips_unknown_items(app):
    """Verify square report preview combines rows and skips unknown items."""
    result = preview(1, read_rows(SQUARE, 'square.csv'), SQUARE)
    (line,) = result['lines']
    assert (line['product'], line['quantity'], line['unit_cents'], line['stock']) == ('Oat milk', 3, 550, 8)
    assert result['problems'] == 1 and not result['blocked'] and result['revenue_cents'] == 1650
    assert any('Not in your product list' in e for r in result['rows'] for e in r['errors'])


def test_apply_records_sales_shelf_first_and_blocks_the_same_file_twice(app, owner):
    """Verify apply records sales shelf first and blocks the same file twice."""
    result = preview(1, read_rows(SQUARE, 'square.csv'), SQUARE)
    shelf, back = locs()  # shelf (3 units) first, then backroom (5)
    out = apply(owner, result['lines'], result['digest'], [shelf, back])
    assert out == {'lines': 1, 'skipped': 0, 'reduced': 0, 'units': 3, 'revenue_cents': 1650}
    oat = db.session.scalar(select(Product).where(Product.store_id == 1))
    assert quantity(1, oat.id, shelf) == 0 and quantity(1, oat.id, back) == 5
    sale = db.session.scalar(select(Sale).order_by(Sale.id.desc()))
    assert sale.quantity == 3 and sale.price_cents == 550 and reconciliation(1) == []
    assert preview(1, read_rows(SQUARE, 'square.csv'), SQUARE)['already_imported']
    with pytest.raises(DomainError, match='already imported'):
        apply(owner, result['lines'], result['digest'], [shelf, back])
    assert quantity(1, oat.id) == 5


def test_more_sold_than_in_stock_is_blocked_and_nothing_is_saved(app, owner):
    """Verify more sold than in stock is blocked and nothing is saved."""
    data = b'Item,Qty,Price\nOat milk,9,5.50\n'
    result = preview(1, read_rows(data, 'till.csv'), data)
    assert result['blocked'] and 'Only 8' in result['lines'][0]['error']
    before = db.session.scalar(select(func.count(Sale.id)))
    with pytest.raises(DomainError, match='Not enough'):
        apply(owner, result['lines'], result['digest'], locs())
    assert db.session.scalar(select(func.count(Sale.id))) == before and quantity(1, result['lines'][0]['product_id']) == 8


def test_toast_style_excel_with_dates_and_unit_price(app, owner):
    """Verify toast style excel with dates and unit price."""
    book = Workbook(); sheet = book.active
    sheet.append(['Menu Item', 'Business Date', 'Qty Sold', 'Avg Price'])
    from datetime import date
    yesterday = date.today() - timedelta(days=1)
    sheet.append(['oat MILK', yesterday.strftime('%m/%d/%Y'), 2, 6])
    sheet.append(['Oat milk', '2030-01-01', 1, 6])
    raw = io.BytesIO(); book.save(raw); data = raw.getvalue()
    result = preview(1, read_rows(data, 'toast.xlsx'), data)
    assert result['lines'][0]['unit_cents'] == 600 and result['lines'][0]['day'] == yesterday.isoformat()
    assert any('future' in e for r in result['rows'] for e in r['errors'])


def test_other_store_products_are_never_matched(app):
    """Verify other store products are never matched."""
    data = b'SKU,Qty\nOAT-001,1\n'
    result = preview(2, read_rows(data, 'x.csv'), data)
    assert result['lines'][0]['product_id'] != preview(1, read_rows(data, 'x.csv'), data)['lines'][0]['product_id']


def test_sales_import_pages_are_owner_only_and_work_end_to_end(app, client, signed_in):
    """Verify sales import pages are owner only and work end to end."""
    page = signed_in.get('/sales/import')
    assert page.status_code == 200 and b'Import till sales' in page.data
    preview_page = signed_in.post('/sales/import', data={'sheet': (io.BytesIO(SQUARE), 'square.csv')}, content_type='multipart/form-data')
    assert b'Record 1 sales line' in preview_page.data and b'1</strong> line ready to import' in preview_page.data and b'Blueberry muffin' in preview_page.data
    token = preview_page.data.split(b'name="token" value="')[1].split(b'"')[0].decode()
    done = signed_in.post('/sales/import/confirm', data={'token': token, 'location_id': locs()[1]}, follow_redirects=True)
    assert b'Imported 1 line from square.csv' in done.data and b'Skipped 0 lines already imported' in done.data
    oat = db.session.scalar(select(Product).where(Product.store_id == 1))
    assert quantity(1, oat.id, locs()[1]) == 2  # backroom chosen first
    signed_in.post('/logout'); client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert client.get('/sales/import').status_code in (302, 403)


def test_money_insights_profit_slow_stock_and_sales_at_risk(app, owner):
    """Verify money insights profit slow stock and sales at risk."""
    data = b'Item,Qty\nOat milk,6\n'
    result = preview(1, read_rows(data, 'till.csv'), data)
    apply(owner, result['lines'], result['digest'], locs())
    m = report(1)['money']
    assert m['gross_profit'] == 6 * (550 - 350) and m['margin'] == pytest.approx(36.4)
    assert m['earners'][0][1] == 1200
    # No completed-day sales yet -> all 2 remaining units count as slow stock; nothing at risk without history.
    assert m['tied_cents'] == 2 * 350 and m['tied'][0]['why'] == 'No sales in 14 days' and m['at_risk'] == []


def test_money_insights_on_the_demo_seed(tmp_path, monkeypatch):
    """Verify money insights on the demo seed."""
    from app import create_app
    from app.cli import seed
    monkeypatch.setenv('DEMO_OWNER_PASSWORD', 'owner-password-123'); monkeypatch.setenv('DEMO_STAFF_PASSWORD', 'staff-password-123')
    demo = create_app({'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/demo.db', 'UPLOAD_DIR': str(tmp_path / 'up'), 'TESTING': True})
    with demo.app_context():
        from flask_migrate import upgrade
        upgrade(directory='migrations'); seed(demo)
        m = report(1)['money']
        assert m['gross_profit'] > 0 and 20 < m['margin'] < 60
        assert m['at_risk'][0]['product'].sku == 'OAT-001'  # 8 cartons, ~6/day, 3-day lead time
        assert any(t['product'].name == 'New seasonal blend' for t in m['tied'])
        demo_file = Path('tests/fixtures/square_item_sales.csv').read_bytes()
        result = preview(1, read_rows(demo_file, 'square_item_sales.csv'), demo_file)
        assert len(result['lines']) == 5 and result['problems'] == 2 and not result['blocked']  # muffin unknown; cups are used, not sold
        assert any('used in the store' in e for r in result['rows'] for e in r['errors'])
        cups = db.session.scalar(select(Product).where(Product.store_id == 1, Product.name == '12 oz cups'))
        assert cups.usage == 'used' and not db.session.scalar(select(Sale.id).where(Sale.product_id == cups.id))


def test_money_filter_handles_negative_values(app):
    """Verify money filter handles negative values."""
    assert app.jinja_env.filters['money'](-195) == '−$1.95'


def test_sales_history_lists_sales_and_links_import(app, signed_in):
    """Verify sales history lists sales and links import."""
    preview_page = signed_in.post('/sales/import', data={'sheet': (io.BytesIO(SQUARE), 'square.csv')}, content_type='multipart/form-data')
    token = preview_page.data.split(b'name="token" value="')[1].split(b'"')[0].decode()
    signed_in.post('/sales/import/confirm', data={'token': token, 'location_id': locs()[1]})
    page = signed_in.get('/sales').get_data(as_text=True)
    assert 'Sales history' in page and 'Import sales from till' in page and 'Download CSV' in page
    assert 'Oat milk' in page and 'Recent sales' in page and 'Imported' in page and 'square.csv' in page
    assert 'href="/sales" aria-current="page"' in page  # sidebar marks Sales history as current
    assert signed_in.get('/sales?start=2026-13-01').status_code == 200  # bad date -> message, default range
    assert 'No sales match these dates' in signed_in.get('/sales?start=2001-01-01&end=2001-01-02').get_data(as_text=True)


def test_grouped_sidebar_for_owner_and_staff(app, client, signed_in):
    """Verify grouped sidebar for owner and staff."""
    page = signed_in.get('/').get_data(as_text=True)
    for group in ('Inventory', 'Purchasing', 'Sales', 'Settings'):
        assert f'</span>{group}' in page
    assert 'Ask StockSense' in page and 'Team access' in page and 'Store locations' in page
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    page = client.get('/').get_data(as_text=True)
    assert '</span>Inventory' in page and '</span>Purchasing' in page
    for hidden in ('</span>Sales<', 'Settings', 'Team access', 'Ask StockSense', 'Suppliers'):
        assert hidden not in page
    assert client.get('/sales').status_code == 403
