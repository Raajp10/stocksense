"""Bill layouts the local reader must handle: thermal receipt, handwritten-style "Bill no" memo, native PDF."""
import json
from pathlib import Path
import pytest
from app.services.document_reader import extract_document, parse_text

BILLS = Path(__file__).parent / 'fixtures' / 'bills'


@pytest.mark.parametrize('name', ['thermal_receipt.jpg', 'handwritten_bill.jpg', 'native_invoice.pdf'])
def test_local_reader_handles_varied_bills(name):
    """Verify local reader handles varied bills."""
    want = json.loads((BILLS / (Path(name).stem + '.json')).read_text())
    data = parse_text(extract_document((BILLS / name).read_bytes(), name))
    assert [(l['quantity'], l['cost']) for l in data['lines']] == [(str(i['quantity']), i['cost']) for i in want['items']]
    assert data['metadata']['total'] == want['total']
    assert data['metadata']['reference'] == want['reference']  # "Bill no: 457" counts as the bill number
    assert want['supplier'].casefold() in data['metadata']['supplier_name'].casefold()  # name above the item table is kept
    assert data['validation']['balanced']


# Exact local-OCR text of DEMO/bills/4_tricky_handwritten_with_tax.jpg: the handwritten "Tax" label is lost.
TAX_LABEL_LOST = ('Supplier: Sunrise Bakery\nInvoice: 292\nCASH MEMO\nHem\tQty\tRate\tAmount\n'
                  'Chocolate Powder\t6\t9.40\t56.40\nWhole Milk 4L\t12\t5.10\t61.20\nButter Croissant\t4\t1.20\t4.80\n'
                  '8.57\nTOo+01\t130.97\nTotal: 130.97')


def test_lone_amount_that_closes_the_gap_is_read_as_tax():
    """Verify lone amount that closes the gap is read as tax."""
    data = parse_text(TAX_LABEL_LOST)
    assert data['metadata']['tax'] == '8.57' and data['metadata']['total'] == '130.97'
    assert len(data['lines']) == 3 and data['validation']['balanced']


def test_lone_amount_that_does_not_close_the_gap_is_not_tax():
    """Verify lone amount that does not close the gap is not tax."""
    data = parse_text(TAX_LABEL_LOST.replace('\n8.57\n', '\n8.12\n'))
    assert data['metadata']['tax'] == '' and not data['validation']['balanced']


def test_demo_tax_bill_photo_balances_and_a_misread_quantity_is_blocked():
    """Verify demo tax bill photo balances and a misread quantity is blocked."""
    from app.services.document_checks import inspect_document
    photo = Path(__file__).parents[1] / 'DEMO' / 'bills' / '4_tricky_handwritten_with_tax.jpg'
    data = parse_text(extract_document(photo.read_bytes(), photo.name))
    assert data['metadata']['tax'] == '8.57' and data['validation']['balanced']
    lines = [dict(l) for l in data['lines']]
    next(l for l in lines if 'chocolate' in l['name'].lower())['quantity'] = '7'
    assert not inspect_document(data['metadata'], lines)['balanced']
