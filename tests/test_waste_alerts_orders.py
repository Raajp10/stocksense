"""Waste recording, dashboard attention/waste, sidebar badge, purchase-order PDF and supplier email, realistic seed."""
import io
from urllib.parse import unquote
import pytest
from pypdf import PdfReader
from sqlalchemy import select
from app.extensions import db
from app.models import Product, Location, StockMovement, Sale, PurchaseOrder, PurchaseOrderItem, User, Supplier
from app.services.common import DomainError
from app.services.inventory import execute, quantity, reconciliation
from app.services.reorder import recommendations
from app.services.reporting import report


def stocked(owner):
    """Create a product and a location with initial stock."""
    product = db.session.scalar(select(Product).where(Product.store_id == 1).order_by(Product.id))
    loc = max(db.session.scalars(select(Location).where(Location.store_id == 1)), key=lambda l: quantity(1, product.id, l.id))
    return product, loc


def test_waste_removes_stock_records_cost_and_is_not_a_sale(app, owner):
    """Verify waste removes stock records cost and is not a sale."""
    product, loc = stocked(owner)
    before, sales_before = quantity(1, product.id), db.session.scalar(select(db.func.count()).select_from(Sale))
    demand_before = next(r for r in recommendations(1) if r['product'].id == product.id)['sold']
    result = execute(owner, 'waste', dict(product_id=product.id, location_id=loc.id, quantity=2, reason='Expired — best before'), 'waste-token-000000001')
    assert quantity(1, product.id) == before - 2 and result['waste_cost_cents'] == 2 * product.cost_cents
    move = db.session.scalar(select(StockMovement).where(StockMovement.operation_id == result['operation_id']))
    assert move.kind == 'waste' and move.reason.startswith('Waste: Expired')
    assert db.session.scalar(select(db.func.count()).select_from(Sale)) == sales_before
    assert next(r for r in recommendations(1) if r['product'].id == product.id)['sold'] == demand_before  # waste is not demand
    assert reconciliation(1) == []
    data = report(1)
    assert data['waste_units'] == 2 and data['waste_cost'] == 2 * product.cost_cents and data['waste'][0][0].id == product.id


@pytest.mark.parametrize('reason', ['', 'because', 'sold it'])
def test_waste_needs_a_reason_category(app, owner, reason):
    """Verify waste needs a reason category."""
    product, loc = stocked(owner)
    with pytest.raises(DomainError, match='thrown away'):
        execute(owner, 'waste', dict(product_id=product.id, location_id=loc.id, quantity=1, reason=reason), 'waste-token-' + reason.replace(' ', '') + 'x' * 12)


def test_waste_cannot_exceed_stock_and_staff_can_record(app):
    """Verify waste cannot exceed stock and staff can record."""
    staff = db.session.scalar(select(User).where(User.email == 'staff@test.test'))
    product, loc = stocked(staff)
    with pytest.raises(DomainError, match='Insufficient'):
        execute(staff, 'waste', dict(product_id=product.id, location_id=loc.id, quantity=10_000, reason='Damaged'), 'waste-token-000000002')
    execute(staff, 'waste', dict(product_id=product.id, location_id=loc.id, quantity=1, reason='Damaged — dropped'), 'waste-token-000000003')


def test_waste_http_flow_review_then_confirm(signed_in):
    """Verify waste http flow review then confirm."""
    product, loc = stocked(None)
    assert signed_in.get(f'/inventory/waste?product_id={product.id}').status_code==200
    page = signed_in.post(f'/inventory/waste?product_id={product.id}', data={'product_id': product.id, 'quantity': 1,
        'location_id': loc.id, 'waste_reason': 'Spoiled', 'reason': 'warm fridge', 'token': 'waste-http-token-0001'})
    assert b'Confirm waste' in page.data and b'Spoiled' in page.data and b'Write-off value' in page.data
    before = quantity(1, product.id)
    done = signed_in.post(f'/inventory/waste?product_id={product.id}', data={'product_id': product.id, 'quantity': 1,
        'location_id': loc.id, 'reason': 'Spoiled — warm fridge', 'token': 'waste-http-token-0001', 'confirm': 'yes'}, follow_redirects=True)
    assert done.status_code == 200 and quantity(1, product.id) == before - 1
    assert signed_in.get('/scan?mode=waste').status_code == 200


def test_dashboard_lists_attention_items_waste_and_local_times(signed_in):
    """Verify dashboard lists attention items waste and local times."""
    product, loc = stocked(None)
    page = signed_in.get('/').data
    assert b'Needs attention' in page and b'Waste value' in page and b'Time (UTC)' not in page
    assert b'view=waste' in page and b'Thrown away' not in page


def test_sidebar_badge_counts_low_stock(signed_in):
    """Verify sidebar badge counts low stock."""
    product, _ = stocked(None)
    product.reorder_level = 10_000; db.session.commit()
    page = signed_in.get('/products').data
    assert b'nav-badge' in page and b'> product low on stock' in page  # one product: singular wording
    assert b'title="1 product at or below reorder level"' in page


def test_purchase_order_pdf_and_email(signed_in):
    """Verify purchase order pdf and email."""
    product, loc = stocked(None)
    supplier = db.session.get(Supplier, product.supplier_id); supplier.email = 'orders@example.test'
    order = PurchaseOrder(store_id=1, supplier_id=supplier.id, created_by=1); db.session.add(order); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=product.id, destination_id=loc.id, quantity=7, cost_cents=350))
    db.session.commit()
    draft = PdfReader(io.BytesIO(signed_in.get(f'/orders/{order.id}/purchase-order.pdf').data)).pages[0].extract_text()
    assert f'DRAFT purchase order #{order.id}' in draft and 'not approved' in draft
    assert 'href="mailto:' not in signed_in.get(f'/orders/{order.id}').data.decode()  # drafts can't be emailed
    order.status = 'approved'; db.session.commit()
    response = signed_in.get(f'/orders/{order.id}/purchase-order.pdf')
    assert response.status_code == 200 and response.mimetype == 'application/pdf'
    text = PdfReader(io.BytesIO(response.data)).pages[0].extract_text()
    assert f'Purchase order #{order.id}' in text and product.name in text and '$24.50' in text and supplier.name in text
    assert 'Totals exclude tax and discounts' in text
    page = signed_in.get(f'/orders/{order.id}').data.decode()
    link = unquote(page.split('href="mailto:')[1].split('"')[0].replace('&amp;', '&'))
    assert link.startswith('orders@example.test?subject=Purchase order #') and f'7 x {product.name}' in link and 'Estimated total (excluding tax, discount and unknown charges): $24.50' in link
    signed_in.post('/logout'); signed_in.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert signed_in.get(f'/orders/{order.id}/purchase-order.pdf').status_code == 403


def test_demo_seed_is_realistic_and_keeps_the_oat_milk_story(tmp_path, monkeypatch):
    """Verify demo seed is realistic and keeps the oat milk story."""
    from app import create_app
    from app.cli import seed
    monkeypatch.setenv('DEMO_OWNER_PASSWORD', 'owner-password-123'); monkeypatch.setenv('DEMO_STAFF_PASSWORD', 'staff-password-123')
    demo = create_app({'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/demo.db', 'UPLOAD_DIR': str(tmp_path / 'up'), 'TESTING': True})
    with demo.app_context():
        from flask_migrate import upgrade
        upgrade(directory='migrations'); seed(demo)
        oat = db.session.scalar(select(Product).where(Product.sku == 'OAT-001'))
        rec = next(r for r in recommendations(oat.store_id) if r['product'].id == oat.id)
        assert (rec['sold'], rec['stock'], rec['target'], rec['suggested']) == (84, 8, 30, 22)
        chart = report(oat.store_id)['chart']['values']
        assert len(set(chart[:-1])) > 5  # varied, not a flat line
        data = report(oat.store_id)
        assert data['waste_units'] == 10 and data['attention'] and reconciliation(oat.store_id) == []
        assert all(s.email.endswith('.test') for s in db.session.scalars(select(Supplier).where(Supplier.store_id == oat.store_id)))


@pytest.mark.parametrize('code,ok', [('4006381333931', True), ('4006381333932', False), ('036000291452', True), ('96385074', True),
                                     ('ABC-128-XYZ', True), ('12', False), ('bad<code>', False), ('', None)])
def test_barcode_validation_with_check_digits(code, ok):
    """Verify barcode validation with check digits."""
    from app.services.scan import barcode_value
    if ok is None:
        assert barcode_value(code) is None
    elif ok:
        assert barcode_value(code) == code
    else:
        with pytest.raises(DomainError):
            barcode_value(code)


def test_product_barcode_saved_unique_and_scannable(signed_in):
    """Verify product barcode saved unique and scannable."""
    product, _ = stocked(None)
    other = Product(store_id=1, supplier_id=product.supplier_id, sku='OTHER-1', name='Other item', category='General', unit='unit')
    db.session.add(other); db.session.commit()
    form = {'name': product.name, 'sku': product.sku, 'description': '', 'category': product.category, 'unit': product.unit,
            'cost': '1.00', 'price': '2.00', 'reorder_level': '1', 'supplier_id': product.supplier_id, 'barcode': '4006381333931'}
    signed_in.post(f'/products/{product.id}/edit', data=form)
    assert db.session.get(Product, product.id).barcode == '4006381333931'
    page = signed_in.post(f'/products/{other.id}/edit', data=dict(form, name=other.name, sku=other.sku), follow_redirects=True)
    assert b'already uses this barcode' in page.data
    found = signed_in.post('/scan?mode=sale', data={'code': '4006381333931'})
    assert found.status_code == 302 and f'product_id={product.id}' in found.headers['Location']
    assert b'<dt>Barcode</dt><dd>4006381333931</dd>' in signed_in.get(f'/products/{product.id}').data
    assert product.name.encode() in signed_in.get('/products?q=4006381333931').data


def test_excel_import_reads_barcode_column(app, owner):
    """Verify excel import reads barcode column."""
    from openpyxl import Workbook
    from app.services.catalog_import import read_rows, preview, apply
    book = Workbook(); sheet = book.active
    for row in [['Name', 'SKU', 'Barcode', 'Price'], ['Scanned soda', 'SODA-1', 4006381333931, 2], ['Bad code', 'SODA-2', '4006381333932', 2]]:
        sheet.append(row)
    out = io.BytesIO(); book.save(out)
    rows = preview(1, read_rows(out.getvalue(), 'x.xlsx'))['rows']
    assert rows[0]['barcode'] == '4006381333931' and not rows[0]['errors'] and 'check digit' in rows[1]['errors'][0]
    apply(owner, rows[:1], 'excel-barcode-token-0001')
    assert db.session.scalar(select(Product).where(Product.sku == 'SODA-1')).barcode == '4006381333931'
