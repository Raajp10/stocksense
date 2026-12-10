import pytest
from app.extensions import db
from app.models import Product
from app.services.common import DomainError
from app.services.scan import resolve, clean_barcode, gtin_valid, barcode_variants


def second_product(app):
    """Create a second product to test barcode uniqueness."""
    with app.app_context():
        first = db.session.get(Product, 1)
        other = Product(store_id=first.store_id, supplier_id=first.supplier_id, sku='RICE-1', name='Rice 1kg')
        db.session.add(other); db.session.commit()
        return other.id


def link(app, product_id, code):
    """Build a link used by the barcode test."""
    with app.app_context():
        db.session.get(Product, product_id).barcode = code; db.session.commit()


def test_gtin_check_digits():
    """Verify gtin check digits."""
    assert gtin_valid('4006381333931') and gtin_valid('012345678905') and gtin_valid('96385074')
    assert not gtin_valid('4006381333932')
    assert clean_barcode(' 4006381333931 ') == '4006381333931' and clean_barcode('') is None
    assert clean_barcode('ABC-128') == 'ABC-128'  # Code 128 can be alphanumeric
    with pytest.raises(DomainError, match='check digit'):
        clean_barcode('4006381333932')


def test_upc_and_ean13_forms_match_same_product(app, owner):
    """Verify upc and ean13 forms match same product."""
    link(app, 1, '012345678905')
    with app.app_context():
        store = db.session.get(Product, 1).store_id
        assert '0012345678905' in barcode_variants('012345678905')
        assert resolve(store, '012345678905').id == 1
        assert resolve(store, '0012345678905').id == 1  # scanner reported EAN-13 form
        assert resolve(store, db.session.get(Product, 1).sku).id == 1  # SKU and QR lookup unchanged
        with pytest.raises(DomainError, match='not linked to a product'):
            resolve(store, '4006381333931')


def test_scan_page_finds_product_by_barcode(app, owner, signed_in):
    """Verify scan page finds product by barcode."""
    link(app, 1, '4006381333931')
    response = signed_in.post('/scan', data={'mode': 'lookup', 'code': '4006381333931'})
    assert response.status_code == 302 and response.headers['Location'].endswith('/scan?product_id=1')


def test_owner_sets_barcode_on_product_and_duplicates_are_refused(app, owner, signed_in):
    """Verify owner sets barcode on product and duplicates are refused."""
    with app.app_context():
        p = db.session.get(Product, 1)
        form = {'name': p.name, 'sku': p.sku, 'category': p.category, 'unit': p.unit, 'supplier_id': p.supplier_id,
                'reorder_level': p.reorder_level, 'cost': '1.00', 'price': '2.00', 'barcode': '4006381333931'}
    other = second_product(app)
    form2 = {**form, 'name': 'Rice 1kg', 'sku': 'RICE-1'}
    assert signed_in.post('/products/1/edit', data=form).status_code == 302
    page = signed_in.get('/products/1').get_data(as_text=True)
    assert '<dt>barcode</dt><dd>4006381333931</dd>' in page.casefold()
    page = signed_in.post(f'/products/{other}/edit', data=form2).get_data(as_text=True)
    assert 'Another product already uses this barcode' in page
    page = signed_in.post(f'/products/{other}/edit', data={**form2, 'barcode': '4006381333932'}).get_data(as_text=True)
    assert 'check digit is wrong' in page


def test_archived_product_barcode_messages(app, owner, signed_in):
    """Verify archived product barcode messages."""
    other = second_product(app); link(app, other, '4006381333931')
    with app.app_context():
        p = db.session.get(Product, other); p.archived = True; db.session.commit(); store = p.store_id
        with pytest.raises(DomainError, match='Rice 1kg .* is archived'):
            resolve(store, '4006381333931')
        first = db.session.get(Product, 1)
        form = {'name': first.name, 'sku': first.sku, 'category': first.category, 'unit': first.unit,
                'supplier_id': first.supplier_id, 'reorder_level': 1, 'cost': '1.00', 'price': '2.00', 'barcode': '4006381333931'}
    page = signed_in.post('/products/1/edit', data=form).get_data(as_text=True)
    assert 'Rice 1kg (RICE-1)' in page and 'archived' in page


def test_sku_typed_in_lower_case_is_found_only_when_unambiguous(app):
    """Verify sku typed in lower case is found only when unambiguous."""
    other = second_product(app)
    with app.app_context():
        store = db.session.get(Product, 1).store_id
        sku = db.session.get(Product, 1).sku
        assert resolve(store, f' {sku.lower()} ').id == 1
        assert resolve(store, 'rice-1').id == other
        db.session.add(Product(store_id=store, supplier_id=db.session.get(Product, 1).supplier_id, sku='rice-1', name='Rice (lower)'))
        db.session.commit()
        assert resolve(store, 'rice-1').name == 'Rice (lower)'  # exact SKU still wins
        with pytest.raises(DomainError):
            resolve(store, 'Rice-1')  # two SKUs differ only by case: refuse to guess
