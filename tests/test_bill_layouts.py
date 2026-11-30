"""Bill layouts the local reader must handle: thermal receipt, handwritten-style "Bill no" memo, native PDF."""
import json
from pathlib import Path
import pytest
from app.services.document_reader import extract_document, parse_text

BILLS = Path(__file__).parent / 'fixtures' / 'bills'


@pytest.mark.parametrize('name', ['thermal_receipt.jpg', 'handwritten_bill.jpg', 'native_invoice.pdf'])
def test_local_reader_handles_varied_bills(name):
    want = json.loads((BILLS / (Path(name).stem + '.json')).read_text())
    data = parse_text(extract_document((BILLS / name).read_bytes(), name))
    assert [(l['quantity'], l['cost']) for l in data['lines']] == [(str(i['quantity']), i['cost']) for i in want['items']]
    assert data['metadata']['total'] == want['total']
    assert data['metadata']['reference'] == want['reference']  # "Bill no: 457" counts as the bill number
    assert want['supplier'].casefold() in data['metadata']['supplier_name'].casefold()  # name above the item table is kept
    assert data['validation']['balanced']
