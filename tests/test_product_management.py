"""Product library and form: location view, typo-tolerant search, + New pickers, photo on save,
barcode lookup, removing products and managing categories."""
import json
from io import BytesIO
import pytest
from PIL import Image
from app.extensions import db
from app.models import Product, Supplier, StockMovement, PurchaseOrder, PurchaseOrderItem
from app.services import product_lookup
from app.services.inventory import quantity, reconciliation


def base_form(**extra):
    """Build the product form with valid default fields."""
    form = {'name': 'Green tea 20 bags', 'sku': 'TEA-20', 'category': 'Dairy alternatives', 'unit': 'unit', 'supplier_id': '1',
            'reorder_level': '2', 'cost': '1.00', 'price': '2.50', 'description': '', 'opening_quantity': '0', 'token': 'tok-' + 'x' * 20}
    form.update(extra)
    return form


def png(color='green'):
    """Generate a small PNG logo fixture."""
    buffer = BytesIO(); Image.new('RGB', (120, 90), color).save(buffer, 'PNG'); buffer.seek(0)
    return buffer


def test_location_view_lists_only_its_products_with_quantity_there(signed_in):
    """Verify location view lists only its products with quantity there."""
    page = signed_in.get('/products?location=1').get_data(as_text=True)
    assert 'Products at A-02' in page and '3 at A-02' in page  # Oat milk: 3 on the shelf, 5 in the backroom


def test_location_with_nothing_stored_says_so(app, signed_in):
    """Verify location with nothing stored says so."""
    from app.models import Location
    with app.app_context():
        loc = Location(store_id=1, code='Z-09', name='Empty bay', kind='general'); db.session.add(loc); db.session.commit(); ident = loc.id
    page = signed_in.get(f'/products?location={ident}').get_data(as_text=True)
    assert 'Nothing is stored at Z-09 yet' in page


def test_search_tolerates_one_typo_and_says_when_nothing_matches(signed_in):
    """Verify search tolerates one typo and says when nothing matches."""
    page = signed_in.get('/products?q=mlik').get_data(as_text=True)
    assert 'Oat milk' in page and 'Showing close matches' in page
    page = signed_in.get('/products?q=zzzz').get_data(as_text=True)
    assert 'No results found for “zzzz”' in page
    page = signed_in.get('/products?q=oat').get_data(as_text=True)
    assert 'Oat milk' in page and 'close matches' not in page
    assert 'data-live-search' in page and 'data-live-item' in page  # live (as-you-type) search is wired


def test_new_category_unit_and_supplier_are_created_from_the_form(app, signed_in):
    """Verify new category unit and supplier are created from the form."""
    form = base_form(category='__new__', category_new='Tea', unit='__new__', unit_new='tin', supplier_id='__new__',
                     supplier_new='Leaf Traders', supplier_new_email='hi@leaf.example')
    response = signed_in.post('/products/new', data=form)
    assert response.status_code == 302, response.get_data(as_text=True)[-800:]
    with app.app_context():
        p = db.session.query(Product).filter_by(sku='TEA-20').one()
        supplier = db.session.get(Supplier, p.supplier_id)
        assert (p.category, p.unit, supplier.name, supplier.email) == ('Tea', 'tin', 'Leaf Traders', 'hi@leaf.example')
    page = signed_in.get('/products/new').get_data(as_text=True)
    assert '<option value="Tea"' in page and '<option value="tin"' in page and 'Leaf Traders' in page
    assert '+ New category…' in page and '+ New unit…' in page and '+ New supplier…' in page


def test_new_choice_needs_a_value(signed_in):
    """Verify new choice needs a value."""
    page = signed_in.post('/products/new', data=base_form(category='__new__', category_new='')).get_data(as_text=True)
    assert 'role="alert"' in page


def test_photo_can_be_added_from_the_form_and_replaced(app, signed_in):
    """Verify photo can be added from the form and replaced."""
    response = signed_in.post('/products/new', data={**base_form(), 'photo': (png(), 'tea.png')}, content_type='multipart/form-data')
    assert response.status_code == 302
    with app.app_context():
        p = db.session.query(Product).filter_by(sku='TEA-20').one(); first = p.image_key; ident = p.id
    assert first and signed_in.get(f'/products/{ident}/photo').mimetype == 'image/jpeg'
    form = base_form(token='tok-' + 'y' * 20); form.pop('opening_quantity')
    signed_in.post(f'/products/{ident}/edit', data={**form, 'photo': (png('red'), 'red.png')}, content_type='multipart/form-data')
    with app.app_context():
        assert db.session.get(Product, ident).image_key not in (None, first)
    from pathlib import Path
    assert not (Path(app.config['UPLOAD_DIR']) / first).exists()  # old photo file removed


def test_barcode_lookup_existing_product_qr_and_open_food_facts(app, signed_in, monkeypatch):
    """Verify barcode lookup existing product qr and open food facts."""
    with app.app_context():
        p = db.session.get(Product, 1); p.barcode = '4006381333931'; db.session.commit(); qr = p.qr_payload
    data = signed_in.get('/products/barcode-lookup?code=4006381333931').get_json()
    assert data['source'] == 'store' and data['product_id'] == 1
    assert signed_in.get('/products/barcode-lookup?code=' + qr).get_json()['product_id'] == 1
    monkeypatch.setattr(product_lookup, 'lookup', lambda code: {'name': 'Oatly Oat Drink 1 L', 'brand': 'Oatly', 'size': '1 L',
                                                                 'category': 'Plant-based milks', 'description': 'Oat drink'})
    data = signed_in.get('/products/barcode-lookup?code=7394376616037').get_json()
    assert data['found'] and data['name'] == 'Oatly Oat Drink 1 L' and data['category'] == 'Plant-based milks'
    monkeypatch.setattr(product_lookup, 'lookup', lambda code: None)
    data = signed_in.get('/products/barcode-lookup?code=7394376616037').get_json()
    assert not data['found'] and data['barcode'] == '7394376616037' and 'fill them in' in data['message']


def test_open_food_facts_parsing_and_failures(monkeypatch):
    """Verify open food facts parsing and failures."""
    class Reply:
        def __init__(self, body):
            """Initialize this test helper with the supplied state."""
            self.body = body
        def __enter__(self):
            """Enter this test helper’s context."""
            return self
        def __exit__(self, *a):
            """Leave this test helper’s context and restore state."""
            return False
        def read(self, n):
            """Read fixture data for this test."""
            return json.dumps(self.body).encode()
    monkeypatch.setenv('BARCODE_LOOKUP', 'on')
    body = {'status': 1, 'product': {'product_name': 'Oat Drink', 'brands': 'Oatly,Oatly AB', 'quantity': '1 L',
                                      'categories': 'Plant-based foods, Milk substitutes, en:oat-milks'}}
    monkeypatch.setattr(product_lookup.urllib.request, 'urlopen', lambda req, timeout: Reply(body))
    assert product_lookup.lookup('7394376616037') == {'name': 'Oatly Oat Drink 1 L', 'brand': 'Oatly', 'size': '1 L',
                                                       'category': 'Plant-based foods', 'description': ''}
    monkeypatch.setattr(product_lookup.urllib.request, 'urlopen', lambda req, timeout: Reply({'status': 0}))
    assert product_lookup.lookup('7394376616037') is None
    def offline(req, timeout):
        """Simulate the product lookup service being unavailable."""
        raise product_lookup.urllib.error.URLError('offline')
    monkeypatch.setattr(product_lookup.urllib.request, 'urlopen', offline)
    assert product_lookup.lookup('7394376616037') is None
    monkeypatch.setenv('BARCODE_LOOKUP', 'off')
    assert product_lookup.lookup('7394376616037') is None


def test_never_used_product_is_deleted(app, signed_in):
    """Verify never used product is deleted."""
    signed_in.post('/products/new', data=base_form())
    with app.app_context():
        ident = db.session.query(Product).filter_by(sku='TEA-20').one().id
    page = signed_in.post(f'/products/{ident}/remove', data={'confirm': 'yes', 'token': 'r' * 32}, follow_redirects=True).get_data(as_text=True)
    assert 'deleted' in page
    with app.app_context():
        assert db.session.get(Product, ident) is None


def test_product_with_stock_is_written_off_and_archived_keeping_history(app, signed_in):
    """Verify product with stock is written off and archived keeping history."""
    page = signed_in.get('/products/1').get_data(as_text=True)
    assert 'Remove product' in page and 'still on hand will be written off' in page
    page = signed_in.post('/products/1/remove', data={'confirm': 'yes', 'token': 'w' * 32, 'reason': 'Discontinued'},
                          follow_redirects=True).get_data(as_text=True)
    assert 'removed' in page and 'written off' in page
    with app.app_context():
        p = db.session.get(Product, 1)
        assert p.archived and quantity(1, 1) == 0 and reconciliation(1) == []
        reasons = [m.reason for m in db.session.query(StockMovement).filter_by(product_id=1, kind='write_off')]
        assert reasons and all('Discontinued' in r for r in reasons)


def test_remove_needs_confirmation_and_is_blocked_by_open_orders(app, signed_in):
    """Verify remove needs confirmation and is blocked by open orders."""
    page = signed_in.post('/products/1/remove', data={'token': 'a' * 32}, follow_redirects=True).get_data(as_text=True)
    assert 'Tick the box' in page
    with app.app_context():
        order = PurchaseOrder(store_id=1, supplier_id=1, status='draft', created_by=1); db.session.add(order); db.session.flush()
        db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=1, destination_id=2, quantity=1, cost_cents=100)); db.session.commit()
    page = signed_in.post('/products/1/remove', data={'confirm': 'yes', 'token': 'b' * 32}, follow_redirects=True).get_data(as_text=True)
    assert 'open purchase order' in page
    with app.app_context():
        assert not db.session.get(Product, 1).archived and quantity(1, 1) == 8


def test_categories_rename_and_remove(app, signed_in):
    """Verify categories rename and remove."""
    signed_in.post('/products/new', data=base_form(category='__new__', category_new='Tea'))
    page = signed_in.get('/categories').get_data(as_text=True)
    assert 'Tea' in page and 'Remove category' in page
    signed_in.post('/categories', data={'old': 'Tea', 'new': 'Hot drinks', 'action': 'rename'})
    with app.app_context():
        assert db.session.query(Product).filter_by(sku='TEA-20').one().category == 'Hot drinks'
    original = None
    with app.app_context():
        original = db.session.get(Product, 1).category
    page = signed_in.post('/categories', data={'old': 'Hot drinks', 'new': original, 'action': 'remove'}, follow_redirects=True).get_data(as_text=True)
    assert f'moved to {original}' in page
    assert 'Hot drinks' not in signed_in.get('/categories').get_data(as_text=True)


def test_staff_cannot_use_owner_product_tools(client):
    """Verify staff cannot use owner product tools."""
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    for path in ['/categories', '/products/barcode-lookup?code=1']:
        assert client.get(path).status_code == 403
    assert client.post('/products/1/remove', data={'confirm': 'yes'}).status_code == 403


def test_unit_words_agree_with_counts():
    """Verify unit words agree with counts."""
    from app.services.common import units
    assert [units(97, 'unit'), units(1, 'unit'), units('1', 'carton'), units(4, 'box'), units(2, 'kg'), units(5, 'battery')] == \
        ['97 units', '1 unit', '1 carton', '4 boxes', '2 kg', '5 batteries']


def test_label_print_options_price_code_and_copies(signed_in):
    """Verify label print options price code and copies."""
    client = signed_in
    page = client.get('/products/1/label').get_data(as_text=True)
    assert 'Show price' in page and page.count('class="qr-label"') == 1
    page = client.get('/products/1/label?options=1&price=1&code=1&copies=4').get_data(as_text=True)
    assert page.count('class="qr-label"') == 4 and 'label-price' in page and 'Print 4 labels' in page
    page = client.get('/products/1/label?options=1&copies=1').get_data(as_text=True)
    assert 'label-price' not in page and 'label-code' not in page  # both boxes unticked
    assert client.get('/products/1/label?copies=999').get_data(as_text=True).count('class="qr-label"') == 12
    assert client.get('/products/1/label?copies=abc').status_code == 200


def test_demo_seed_links_the_printed_barcodes():
    """Verify demo seed links the printed barcodes."""
    import csv
    from pathlib import Path
    from app.cli import seed  # noqa: F401  (the list lives in seed; the sheet must match it)
    rows = list(csv.DictReader((Path(__file__).parent / 'fixtures' / 'samples' / 'demo_barcodes.csv').open()))
    source = (Path(__file__).parents[1] / 'app' / 'cli.py').read_text()
    assert len(rows) == 18 and all(r['Barcode (EAN-13)'] in source for r in rows)


def test_scan_page_shows_online_details_for_an_unknown_barcode(signed_in, monkeypatch):
    """An unknown retail barcode on Scan & update shows the Open Food Facts name and an Add this product button."""
    monkeypatch.setattr(product_lookup, 'lookup', lambda code: {'name': 'Lindt Excellence 85% cacao 100g', 'brand': 'Lindt',
                                                                 'size': '100g', 'category': 'Dark chocolate bars', 'description': ''})
    page = signed_in.post('/scan', data={'code': '3046920022606'}).get_data(as_text=True)
    assert 'Found online' in page and 'Lindt Excellence 85% cacao 100g' in page and 'Add this product' in page
    assert 'barcode=3046920022606' in page
    monkeypatch.setattr(product_lookup, 'lookup', lambda code: None)
    page = signed_in.post('/scan', data={'code': '3046920022606'}).get_data(as_text=True)
    assert 'Product not found' in page and 'Found online' not in page
