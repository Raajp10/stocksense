"""Sales history: mixed units, store-local date boundaries, revenue reconciliation (page = records = CSV = Overview),
filters together, source, sorting, recent sales / view all, the way back, and duplicate-safe till imports."""
import csv
import io
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from app.extensions import db
from app.models import Product, Sale, Operation
from app.services.inventory import execute, quantity
from app.services.reporting import report
from app.services.sales_history import fmt_range, history
from app.services.catalog_import import read_rows
from app.services.sales_import import preview, apply

ZONE = ZoneInfo('America/Chicago')


def today():
    """Return the store’s current local date for this test."""
    return datetime.now(ZONE).date()


def at_local(day, hour, minute=0):
    """Build a timestamp at the specified store-local time."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE).astimezone(timezone.utc).replace(tzinfo=None)


def carton(owner):
    """Create carton stock and sales history for this test."""
    p = Product(store_id=1, supplier_id=1, sku='MLK-1L', name='Whole milk', unit='carton', cost_cents=100, price_cents=300, reorder_level=1)
    db.session.add(p); db.session.commit()
    execute(owner, 'receipt', dict(product_id=p.id, location_id=1, quantity=50, reason='Delivery'), uuid4().hex)
    return p


def sell(owner, product_id, qty, when=None, source=None, location=1):
    """Record a sale to prepare test stock or sales history."""
    if quantity(1, product_id, location) < qty:  # keep enough on the shelf for the test's sales
        execute(owner, 'receipt', dict(product_id=product_id, location_id=location, quantity=20, reason='Top up'), uuid4().hex)
    payload = dict(product_id=product_id, location_id=location, quantity=qty)
    if source:
        payload['source'] = source
    result = execute(owner, 'sale', payload, uuid4().hex)
    sale = db.session.scalar(select(Sale).where(Sale.operation_id == result['operation_id']))
    if when:
        sale.effective_at = when
    db.session.commit()
    return sale


def csv_rows(response):
    """Parse the downloaded CSV into rows for assertions."""
    lines = response.get_data(as_text=True).splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith('Type,'))
    return list(csv.DictReader(lines[start:]))


def test_range_label_formats():
    """Verify range label formats."""
    assert fmt_range(date(2026, 12, 2), date(2026, 12, 8)) == 'Dec 2–8, 2026'
    assert fmt_range(date(2026, 11, 28), date(2026, 12, 4)) == 'Nov 28 – Dec 4, 2026'
    assert fmt_range(date(2025, 12, 28), date(2026, 1, 3)) == 'Dec 28, 2025 – Jan 3, 2026'
    assert fmt_range(date(2026, 12, 8), date(2026, 12, 8)) == 'Dec 8, 2026'


def test_mixed_units_are_not_added_up(app, owner, signed_in):
    """Verify mixed units are not added up."""
    milk = carton(owner)
    sell(owner, 1, 2); sell(owner, milk.id, 3)
    page = signed_in.get('/sales').get_data(as_text=True)
    assert 'Products sold' in page and 'Items sold' not in page and '2 different units' in page
    assert '3 cartons' in page and '2 units' in page and '5 units' not in page
    only_milk = signed_in.get('/sales?q=whole').get_data(as_text=True)  # one unit: a total is meaningful again
    assert 'Items sold' in only_milk and '3 cartons' in only_milk


def test_store_timezone_boundaries_and_empty_period(app, owner, signed_in):
    """Verify store timezone boundaries and empty period."""
    d = today() - timedelta(days=3)
    late = sell(owner, 1, 1, at_local(d, 23, 30))   # still that local day
    sell(owner, 1, 2, at_local(d + timedelta(days=1), 0, 30))  # next local day
    data = history(1, {'start': d.isoformat(), 'end': d.isoformat()})
    assert [r['sale'].id for r in data['rows']] == [late.id] and data['range_label'] == fmt_range(d, d)
    empty = signed_in.get(f'/sales?start={(d - timedelta(days=30)).isoformat()}&end={(d - timedelta(days=20)).isoformat()}').get_data(as_text=True)
    assert 'No sales match these dates' in empty and '$0.00' in empty


def test_from_after_to_is_explained(app, signed_in):
    """Verify from after to is explained."""
    page = signed_in.get(f'/sales?start={today().isoformat()}&end={(today() - timedelta(days=3)).isoformat()}', follow_redirects=True).get_data(as_text=True)
    assert 'is later than To' in page and 'Showing the last 7 days instead' in page


def test_today_and_last_7_days_include_today(app, owner, signed_in):
    """Verify today and last 7 days include today."""
    sell(owner, 1, 1)
    page = signed_in.get('/sales').get_data(as_text=True)
    assert 'includes today so far' in page and '“Last 7 days” and “Last 30 days” include today' in page
    assert history(1, {})['summary']['sales'] == 1


def test_revenue_uses_price_at_sale_and_reconciles_with_records_csv_and_overview(app, owner, signed_in):
    """Verify revenue uses price at sale and reconciles with records csv and overview."""
    milk = carton(owner)
    sell(owner, 1, 2); sell(owner, milk.id, 4)
    milk.price_cents = 999; db.session.commit()  # later price change must not rewrite history
    data = history(1, {})
    saved = db.session.scalar(select(func.sum(Sale.quantity * Sale.price_cents)).where(Sale.store_id == 1))
    assert data['summary']['revenue'] == saved == 2 * 550 + 4 * 300
    rows = csv_rows(signed_in.get('/sales/export.csv'))
    assert round(sum(float(r['Amount']) for r in rows) * 100) == saved and len(rows) == data['summary']['sales'] == 2
    assert report(1, data['filters']['start'].isoformat(), data['filters']['end'].isoformat())['revenue'] == saved
    page = signed_in.get('/sales').get_data(as_text=True)
    assert '$23.00' in page and 'before tax' in page and 'minus refunds given in these dates' in page


def test_filters_work_together_on_cards_breakdown_recent_and_csv(app, owner, signed_in):
    """Verify filters work together on cards breakdown recent and csv."""
    milk = carton(owner)
    sell(owner, 1, 1, source='scan'); sell(owner, 1, 2); sell(owner, milk.id, 3, source='scan')
    data = history(1, {'source': 'scan'})
    assert data['summary']['sales'] == 2 and {r['source'] for r in data['rows']} == {'scan'}
    both = history(1, {'source': 'scan', 'q': 'oat'})
    assert [r['sale'].quantity for r in both['rows']] == [1] and both['summary']['revenue'] == 550
    page = signed_in.get('/sales?source=manual&q=oat').get_data(as_text=True)
    assert '$11.00' in page and 'Whole milk' not in page
    rows = csv_rows(signed_in.get('/sales/export.csv?source=scan&q=oat'))
    assert [(r['Product'], r['Quantity'], r['Source']) for r in rows] == [('Oat milk', '1', 'Scan')]
    focus = signed_in.get(f'/sales?product={milk.id}').get_data(as_text=True)
    assert 'Sales of Whole milk' in focus and '← All products' in focus and 'Oat milk</strong>' not in focus


def test_breakdown_sorts_by_revenue_or_quantity(app, owner, signed_in):
    """Verify breakdown sorts by revenue or quantity."""
    milk = carton(owner)
    sell(owner, 1, 2)            # $11.00, 2 units
    sell(owner, milk.id, 3)      # $9.00, 3 cartons
    by_revenue = [p['product'].name for p in history(1, {})['products']]
    by_qty = [p['product'].name for p in history(1, {'sort': 'quantity'})['products']]
    assert by_revenue == ['Oat milk', 'Whole milk'] and by_qty == ['Whole milk', 'Oat milk']


def test_recent_sales_view_all_and_the_way_back(app, owner, signed_in):
    """Verify recent sales view all and the way back."""
    for _ in range(12):
        sell(owner, 1, 1)
    page = signed_in.get('/sales?q=oat').get_data(as_text=True)
    assert 'Recent sales' in page and '10 of ' in page and 'View all' in page
    all_page = signed_in.get('/sales/all?q=oat').get_data(as_text=True)
    assert all_page.count('Transaction #') >= 8 and '← Sales history' in all_page
    op = db.session.scalar(select(Sale.operation_id).limit(1))
    tx = signed_in.get(f'/scan/transactions/{op}?back=sales').get_data(as_text=True)
    assert 'href="/sales?q=oat">← Sales history' in tx


def test_staff_cannot_see_sales_history(app, client):
    """Verify staff cannot see sales history."""
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    for path in ('/sales', '/sales/all', '/sales/export.csv'):
        assert client.get(path).status_code in (302, 403), path


# ---- till imports: duplicates ----

def till(rows):
    """Create a sale through the test till workflow."""
    text = '\n'.join(','.join(map(str, r)) for r in rows) + '\n'
    return text.encode()


def run_import(owner, data, name='till.csv', separate=False):
    """Import the prepared sales file for assertions."""
    result = preview(1, read_rows(data, name), data)
    todo = [l for l in result['lines'] if 'error' not in l]
    if (result['blocked'] or result['nothing_new']) and not separate:
        return result, None
    return result, apply(owner, todo, result['digest'], [1, 2], content=result['content'], filename=name, separate=separate)


def test_receipt_ids_make_repeated_and_overlapping_imports_safe(app, owner):
    """Verify receipt ids make repeated and overlapping imports safe."""
    d = (today() - timedelta(days=1)).isoformat()
    first = till([['Date', 'Receipt #', 'Item', 'Qty', 'Gross Sales'], [d, 'R-1', 'Oat milk', 1, '5.50'], [d, 'R-2', 'Oat milk', 2, '11.00']])
    result, out = run_import(owner, first)
    assert result['ready'] == 2 and out == {'lines': 2, 'skipped': 0, 'reduced': 0, 'units': 3, 'revenue_cents': 1650}
    stock = quantity(1, 1)
    again, out = run_import(owner, first)  # exactly the same file
    assert again['nothing_new'] and again['skipped'] == 2 and out is None
    # an overlapping export: R-2 again plus a new receipt R-3
    overlap = till([['Receipt #', 'Date', 'Item', 'Qty', 'Gross Sales'], ['R-2', d, 'Oat milk', 2, '11.00'], ['R-3', d, 'Oat milk', 1, '5.50']])
    result, out = run_import(owner, overlap)
    assert result['skipped'] == 1 and result['ready'] == 1 and out['lines'] == 1
    assert quantity(1, 1) == stock - 1
    assert db.session.scalar(select(func.sum(Sale.quantity * Sale.price_cents)).where(Sale.store_id == 1)) == 1650 + 550


def test_reports_without_receipt_ids_only_add_the_extra_quantity(app, owner):
    """Verify reports without receipt ids only add the extra quantity."""
    d = (today() - timedelta(days=1)).isoformat()
    original = till([['Date', 'Item', 'Qty', 'Gross Sales'], [d, 'Oat milk', 2, '11.00']])  # midday export
    run_import(owner, original)
    resaved = till([['Item', 'Qty', 'Gross Sales', 'Date'], ['Oat milk', 2, '11.00', d], ['', '', '', '']])  # other bytes, same sales
    result, out = run_import(owner, resaved)
    assert result['already_imported'] and out is None
    smaller = till([['Date', 'Item', 'Qty', 'Gross Sales'], [d, 'Oat milk', 1, '5.50']])  # already covered by the 2 recorded
    result, out = run_import(owner, smaller)
    assert result['ready'] == 0 and result['skipped'] == 1 and 'already recorded 2' in result['lines'][0]['covered'] and out is None
    later = till([['Date', 'Item', 'Qty', 'Gross Sales'], [d, 'Oat milk', 3, '16.50']])  # end-of-day export: 3 in total
    result, out = run_import(owner, later)
    assert result['reduced'] == 1 and result['units'] == 1 and result['revenue_cents'] == 550 and 'only the 1 extra' in result['lines'][0]['partial']
    assert out == {'lines': 1, 'skipped': 0, 'reduced': 1, 'units': 1, 'revenue_cents': 550}
    assert db.session.scalar(select(func.sum(Sale.quantity)).where(Sale.store_id == 1)) == 3  # never more than the till's total
    second_till = till([['Date', 'Item', 'Qty', 'Gross Sales', 'Register'], [d, 'Oat milk', 1, '5.50', 'Till 2']])
    _, out = run_import(owner, second_till, separate=True)  # the owner says these are different sales
    assert out['lines'] == 1 and db.session.scalar(select(func.sum(Sale.quantity)).where(Sale.store_id == 1)) == 4


def test_mixed_file_checks_receipt_lines_and_unreceipted_lines_separately(app, owner):
    """Verify mixed file checks receipt lines and unreceipted lines separately."""
    d = (today() - timedelta(days=1)).isoformat()
    run_import(owner, till([['Date', 'Receipt #', 'Item', 'Qty', 'Gross Sales'], [d, 'R-1', 'Oat milk', 1, '5.50'], [d, '', 'Oat milk', 2, '11.00']]))
    again = till([['Date', 'Receipt #', 'Item', 'Qty', 'Gross Sales'], [d, 'R-1', 'Oat milk', 1, '5.50'], [d, '', 'Oat milk', 3, '16.50'], [d, 'R-2', 'Oat milk', 1, '5.50']])
    result, out = run_import(owner, again)
    notes = {l['transaction']: l for l in result['lines']}
    assert 'duplicate' in notes['R-1'] and notes['']['record'] == 1 and notes['R-2']['record'] == 1
    assert out['lines'] == 2 and out['units'] == 2
    assert db.session.scalar(select(func.sum(Sale.quantity)).where(Sale.store_id == 1)) == 1 + 2 + 1 + 1


def test_discounts_and_net_sales_from_the_till(app, owner):
    """Verify discounts and net sales from the till."""
    d = (today() - timedelta(days=1)).isoformat()
    data = till([['Date', 'Item', 'Qty', 'Gross Sales', 'Discounts', 'Net Sales'], [d, 'Oat milk', 2, '$11.00', '-$1.00', '$10.00']])
    result, out = run_import(owner, data)
    line = result['lines'][0]
    assert (line['unit_cents'], line['discount_cents']) == (550, 100) and out['revenue_cents'] == 1000
    sale = db.session.scalar(select(Sale).order_by(Sale.id.desc()))
    assert (sale.discount_cents, sale.source) == (100, 'imported')
    data = history(1, {})
    assert data['summary']['revenue'] == 1000 and data['summary']['discounts'] == 100 and data['summary']['gross'] == 1100


def test_import_page_reports_imported_skipped_and_failed(app, owner, signed_in):
    """Verify import page reports imported skipped and failed."""
    d = (today() - timedelta(days=1)).isoformat()
    data = till([['Date', 'Receipt #', 'Item', 'Qty', 'Gross Sales'], [d, 'R-9', 'Oat milk', 1, '5.50'], [d, 'R-9', 'Mystery item', 1, '2.00']])
    page = signed_in.post('/sales/import', data={'sheet': (io.BytesIO(data), 'day.csv')}, content_type='multipart/form-data').get_data(as_text=True)
    assert '1</strong> line ready to import' in page and '0</strong> already imported' in page and '1</strong> row failed' in page
    token = page.split('name="token" value="')[1].split('"')[0]
    done = signed_in.post('/sales/import/confirm', data={'token': token, 'location_id': 1}, follow_redirects=True).get_data(as_text=True)
    assert 'Imported 1 line from day.csv' in done and '1 row failed' in done and 'Imported' in done and 'receipt R-9' in done
    repeat = signed_in.post('/sales/import', data={'sheet': (io.BytesIO(data), 'day.csv')}, content_type='multipart/form-data').get_data(as_text=True)
    assert 'already imported' in repeat and 'Record 1 sales line' not in repeat
    assert db.session.scalar(select(func.count(Operation.id)).where(Operation.store_id == 1, Operation.token.like('pos-tx-%'))) == 1
