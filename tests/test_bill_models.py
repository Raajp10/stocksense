"""Bill reader upgrade tests: PP-OCRv6 + PP-OCRv4 fallback, receipt totals, two-line items, handwritten totals."""
from pathlib import Path
import pytest
from PIL import Image
from app.services import local_ocr
from app.services.document_reader import parse_text, receipt_total, ocr_image
from app.services.local_ocr import DocumentText

FIXTURE = Path(__file__).parent / 'fixtures' / 'invoice_test_1042.jpg'


def test_two_line_receipt_items_attach_name_from_previous_line():
    """Verify two line receipt items attach name from previous line."""
    text = 'SUNRISE BAKERY\nHEAVY CREAM 1L\n10 x 4.60\t46.00\nGREEN TEA BAGS\n2 x 6.30   12.60\nTOTAL 58.60'
    data = parse_text(text)
    assert [(l['name'], l['quantity'], l['cost'], l['source_total']) for l in data['lines']] == [
        ('HEAVY CREAM 1L', '10', '4.60', '46.00'), ('GREEN TEA BAGS', '2', '6.30', '12.60')]
    assert data['metadata']['total'] == '58.60' and data['validation']['balanced']


def test_two_line_item_without_x_needs_matching_arithmetic():
    """Verify two line item without x needs matching arithmetic."""
    ok = parse_text('HOME MASTER HARDWARE\n24MM TAPE\n1.00\t15.90\t15.90\tSR\nTotal Amt Rounded\t15.90')
    assert [(l['name'], l['quantity'], l['cost']) for l in ok['lines']] == [('24MM TAPE', '1', '15.90')]
    wrong = parse_text('HOME MASTER HARDWARE\n24MM TAPE\n2.00\t15.90\t15.90\tSR\nTotal\t15.90')
    assert not any(l['quantity'] == '2' and l['cost'] == '15.90' for l in wrong['lines'])


@pytest.mark.parametrize('lines,expected', [
    (['Total Excl. of GST\t15.00', 'Total Incl. of GST\t15.90', 'Total Amt Rounded\t15.90', 'Total Item(6) : 1'], '15.90'),
    (['Total Amount: $8.20', 'Nett Total: $8.20', 'CASH\t$8.20'], '8.20'),
    (['Total: 150.00 9.00', 'Total Amt Incl. GST @ 6% :\t159.00', 'Total Amt Payable :\t159.00', 'Total Qty Tender :\t202'], '159.00'),
    (['Subtotal 10.00', 'Change Due 2.00'], ''),
])
def test_receipt_total_label_variants(lines, expected):
    """Verify receipt total label variants."""
    assert receipt_total(lines) == expected


def test_tab_separated_total_and_currency_word():
    """Verify tab separated total and currency word."""
    assert parse_text('Oat milk  2  3.50  7.00\nTotal:\tRM 7.00')['metadata']['total'] == '7.00'


def test_handwritten_lone_total_is_accepted_only_when_it_adds_up():
    """Verify handwritten lone total is accepted only when it adds up."""
    good = parse_text('Supplier: Sunrise Bakery\nTax: 11.80\nItem\tQty\tRate\tAmount\nChocolate Powder\t4\t9.40\t37.60\nEspresso Beans 1kg\t8\t18.90\t151.20\n200.60')
    assert good['metadata']['total'] == '200.60' and good['validation']['balanced']
    bad = parse_text('Supplier: Sunrise Bakery\nItem\tQty\tRate\tAmount\nChocolate Powder\t4\t9.40\t37.60\n99.99')
    assert bad['metadata']['total'] == ''


def test_supplier_fallback_skips_labelled_and_phone_lines():
    """Verify supplier fallback skips labelled and phone lines."""
    data = parse_text('Phone: 219-555-0177\nInvoice: R1\nSUNRISE BAKERY\nCROISSANT  2  1.20  2.40\nTOTAL 2.40')
    assert data['metadata']['supplier_name'] == 'SUNRISE BAKERY'


def test_engine_order_setting(app, monkeypatch):
    """Verify engine order setting."""
    with app.app_context():
        for value, order in [('auto', ['ppocrv6', 'ppocrv4']), ('ppocrv6', ['ppocrv6']), ('ppocrv4', ['ppocrv4']), ('', ['ppocrv6', 'ppocrv4'])]:
            app.config['BILL_OCR_ENGINE'] = value
            assert local_ocr.engine_order() == order


def test_auto_mode_falls_back_to_second_model_when_first_does_not_balance(monkeypatch):
    """Verify auto mode falls back to second model when first does not balance."""
    calls = []
    readings = {'ppocrv6': 'Supplier: X\nOat milk  2  3.50  7.00\nTotal: 9.99',
                'ppocrv4': 'Supplier: X\nOat milk  2  3.50  7.00\nTotal: 7.00'}

    def fake_read(image, name=None):
        """Provide a controlled read for this test."""
        calls.append(name); return DocumentText(readings[name], {'engine': name})
    monkeypatch.setattr(local_ocr, 'read_image', fake_read)
    monkeypatch.setattr(local_ocr, 'engine_order', lambda: ['ppocrv6', 'ppocrv4'])
    text = ocr_image(Image.new('RGB', (10, 10)))
    assert calls == ['ppocrv6', 'ppocrv4'] and 'Total: 7.00' in text and text.extraction['engines_tried'] == calls


def test_auto_mode_stops_after_first_balanced_reading(monkeypatch):
    """Verify auto mode stops after first balanced reading."""
    calls = []
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: calls.append(name) or DocumentText('Supplier: X\nOat milk  2  3.50  7.00\nTotal: 7.00', {}))
    monkeypatch.setattr(local_ocr, 'engine_order', lambda: ['ppocrv6', 'ppocrv4'])
    ocr_image(Image.new('RGB', (10, 10)))
    assert calls == ['ppocrv6']


@pytest.mark.parametrize('name', ['ppocrv6', 'ppocrv4'])
def test_both_bundled_models_read_the_real_invoice_offline(name):
    """Verify both bundled models read the real invoice offline."""
    with Image.open(FIXTURE) as image:
        data = parse_text(local_ocr.read_image(image, name))
    assert [(l['sku'], l['quantity'], l['cost']) for l in data['lines']] == [('OAT-001', '12', '3.50'), ('RIC-002', '8', '4.25'), ('BEA-003', '10', '1.40')]
    assert data['validation']['balanced'] and data['extraction']['engine'] == local_ocr.ENGINE_LABELS[name]


def test_auto_mode_keeps_best_items_and_borrows_missing_total(monkeypatch):
    """Verify auto mode keeps best items and borrows missing total."""
    readings = {'ppocrv6': 'Supplier: X\nOat milk  2  3.50  7.00\nRice 1kg  1  4.25  4.25',
                'ppocrv4': 'Supplier: X\nOat mlk  2  3.50\nTotal: 11.25'}
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: DocumentText(readings[name], {}))
    monkeypatch.setattr(local_ocr, 'engine_order', lambda: ['ppocrv6', 'ppocrv4'])
    data = parse_text(ocr_image(Image.new('RGB', (10, 10))))
    assert [l['name'] for l in data['lines']] == ['Oat milk', 'Rice 1kg']
    assert data['metadata']['total'] == '11.25' and data['validation']['balanced']
    assert data['extraction']['total_from_second_model']


@pytest.mark.parametrize('name,noise', [('AX', True), ('T0+01', True), ('TOo+01', True), ('T0+0a1l', True), ('Totai', True), ('Tax 6%', True),
                                        ('Tote', False), ('7UP', False), ('Tea', False), ('Oat milk', False)])
def test_misread_total_or_tax_lines_do_not_become_products(name, noise):
    """Verify misread total or tax lines do not become products."""
    from app.services.document_reader import summary_label
    assert summary_label(name) is noise


def test_garbled_total_line_is_not_an_item():
    """Verify garbled total line is not an item."""
    data = parse_text('MIDWEST DAIRY CO\nPaper Straws  1  3.15  3.15\nAX  9.91\nTOTAL  3.15')
    assert [l['name'] for l in data['lines']] == ['Paper Straws']


def test_bill_lines_match_catalog_names_ignoring_size_words_but_not_different_sizes(app, owner):
    """Verify bill lines match catalog names ignoring size words but not different sizes."""
    from app.services.documents import match_suggestions
    from app.extensions import db
    from app.models import Product
    with app.app_context():
        store = owner.store_id if hasattr(owner, 'store_id') else 1
        catalog = {p.name: p.id for p in db.session.query(Product).filter_by(store_id=store)}
        name = next(iter(catalog))
        data = {'metadata': {'supplier_name': '', 'email': ''}, 'lines': [
            dict(name=name.upper() + ' 1L', sku='', category='', unit='', price='', product_id='', location_id=''),
            dict(name=name + ' IL', sku='', category='', unit='', price='', product_id='', location_id=''),
            dict(name='Completely New Thing', sku='', category='', unit='', price='', product_id='', location_id='')]}
        out = match_suggestions(store, data)['lines']
        assert out[0]['product_id'] == out[1]['product_id'] == str(catalog[name]) and 'size words ignored' in out[0]['match']
        assert out[2]['product_id'] == ''


def test_different_printed_sizes_never_auto_match():
    """Verify different printed sizes never auto match."""
    from app.services.documents import name_key, name_sizes
    assert name_key('12 oz cups') == name_key('16 oz cups')
    assert name_sizes('12 oz cups') != name_sizes('16 oz cups')
    assert name_sizes('Oat Milk IL') == name_sizes('Oat milk 1L') == {'1l'}
