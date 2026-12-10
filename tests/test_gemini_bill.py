"""Optional free Google Gemini bill reader: request shape, conversion, modes and graceful failure."""
import base64, json
import pytest
from PIL import Image
from app.services import gemini_bill, local_ocr
from app.services.ask_provider import ProviderError
from app.services.document_reader import ocr_image, parse_text
from app.services.local_ocr import DocumentText

ARGS = {'supplier_name': 'Sunrise Bakery', 'reference': 'B-292', 'document_date': '2026-11-02', 'tax': '8.57', 'total': '130.97',
        'lines': [{'name': 'Chocolate Powder', 'quantity': 6, 'unit_cost': '9.40', 'line_total': '56.40'},
                  {'name': 'Whole Milk 4L', 'quantity': 12, 'unit_cost': '5.10', 'line_total': '61.20'},
                  {'name': 'Butter Croissant', 'quantity': 4, 'unit_cost': '1.20', 'line_total': '4.80'}]}
UNBALANCED = 'Supplier: Sunrise Bakery\nChocolate Powder  6  9.40  56.40\nTotal: 130.97'


def reply(args):
    """Build a controlled Gemini response for the test."""
    return {'candidates': [{'content': {'parts': [{'functionCall': {'name': 'record_bill', 'args': args}}]}}]}


@pytest.fixture
def gemini_on(app):
    """Enable the Gemini path in this isolated app."""
    app.config.update(BILL_GEMINI='fallback', GEMINI_API_KEY='test-private-key', BILL_GEMINI_MODEL='gemini-3.5-flash-lite')
    with app.app_context():
        yield app


def test_request_sends_image_inline_key_in_header_and_one_allowed_function(gemini_on, monkeypatch):
    """Verify request sends image inline key in header and one allowed function."""
    seen = {}
    monkeypatch.setattr(gemini_bill, 'post_json', lambda url, payload, headers=None: seen.update(url=url, payload=payload, headers=headers) or reply(ARGS))
    text, label = gemini_bill.read_bill(Image.new('RGB', (2400, 1200), 'white'))
    assert seen['url'].endswith('/models/gemini-3.5-flash-lite:generateContent') and 'test-private-key' not in seen['url']
    assert seen['headers'] == {'x-goog-api-key': 'test-private-key'}
    image = seen['payload']['contents'][0]['parts'][0]['inlineData']
    assert image['mimeType'] == 'image/jpeg' and max(Image.open(__import__('io').BytesIO(base64.b64decode(image['data']))).size) <= 1600
    assert seen['payload']['toolConfig']['functionCallingConfig'] == {'mode': 'ANY', 'allowedFunctionNames': ['record_bill']}
    assert 'Gemini' in label and 'free' in label


def test_gemini_fields_go_through_the_normal_parser_and_checks():
    """Verify gemini fields go through the normal parser and checks."""
    data = parse_text(gemini_bill.to_text(ARGS))
    assert [(l['name'], l['quantity'], l['cost'], l['sku']) for l in data['lines']] == [
        ('Chocolate Powder', '6', '9.40', ''), ('Whole Milk 4L', '12', '5.10', ''), ('Butter Croissant', '4', '1.20', '')]
    assert data['metadata']['supplier_name'] == 'Sunrise Bakery' and data['metadata']['tax'] == '8.57'
    assert data['validation']['balanced']


def test_bad_model_values_are_dropped_not_trusted():
    """Verify bad model values are dropped not trusted."""
    text = gemini_bill.to_text({'supplier_name': 'X\tY', 'total': 'abc', 'lines': [
        {'name': 'Oat milk', 'quantity': -2, 'unit_cost': '3.50'}, {'name': '', 'quantity': 1, 'unit_cost': '1.00'},
        {'name': 'Rice', 'quantity': True, 'unit_cost': '1'}, {'name': 'Tea', 'quantity': 2.0, 'unit_cost': '-1'}]})
    data = parse_text(text)
    assert [(l['name'], l['quantity']) for l in data['lines']] == [('Tea', '2')]
    assert data['metadata']['total'] == '' and not data['validation']['balanced']


def test_fallback_mode_asks_gemini_only_when_local_models_do_not_balance(gemini_on, monkeypatch):
    """Verify fallback mode asks gemini only when local models do not balance."""
    calls = []
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: calls.append(name) or DocumentText(UNBALANCED, {}))
    monkeypatch.setattr(local_ocr, 'engine_order', lambda: ['ppocrv6', 'ppocrv4'])
    monkeypatch.setattr(gemini_bill, 'post_json', lambda *a, **k: calls.append('gemini') or reply(ARGS))
    data = parse_text(ocr_image(Image.new('RGB', (10, 10))))
    assert calls == ['ppocrv6', 'ppocrv4', 'gemini'] and data['validation']['balanced'] and len(data['lines']) == 3
    assert data['extraction']['cloud'] and data['extraction']['engines_tried'] == ['ppocrv6', 'ppocrv4', 'gemini']


def test_fallback_mode_never_sends_a_bill_that_local_models_already_read(gemini_on, monkeypatch):
    """Verify fallback mode never sends a bill that local models already read."""
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: DocumentText('Supplier: X\nOat milk  2  3.50  7.00\nTotal: 7.00', {}))
    monkeypatch.setattr(gemini_bill, 'post_json', lambda *a, **k: pytest.fail('bill was sent to Gemini'))
    assert 'Total: 7.00' in ocr_image(Image.new('RGB', (10, 10)))


def test_off_by_default_and_without_key(app, monkeypatch):
    """Verify off by default and without key."""
    monkeypatch.setattr(gemini_bill, 'post_json', lambda *a, **k: pytest.fail('bill was sent to Gemini'))
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: DocumentText(UNBALANCED, {}))
    with app.app_context():
        for config in ({'BILL_GEMINI': 'off', 'GEMINI_API_KEY': 'k'}, {'BILL_GEMINI': 'fallback', 'GEMINI_API_KEY': ''}):
            app.config.update(config)
            assert gemini_bill.mode() == 'off'
            ocr_image(Image.new('RGB', (10, 10)))


def test_always_mode_uses_gemini_first(gemini_on, monkeypatch):
    """Verify always mode uses gemini first."""
    gemini_on.config['BILL_GEMINI'] = 'always'
    monkeypatch.setattr(local_ocr, 'read_image', lambda *a, **k: pytest.fail('local OCR should not be needed'))
    monkeypatch.setattr(gemini_bill, 'post_json', lambda *a, **k: reply(ARGS))
    assert parse_text(ocr_image(Image.new('RGB', (10, 10))))['validation']['balanced']


@pytest.mark.parametrize('failure', [ProviderError('The language model is unavailable.'), {'candidates': []},
                                     reply('not json'), {'candidates': [{'content': {'parts': [{'text': 'no call'}]}}]}])
def test_quota_outage_or_bad_reply_keeps_local_reading(gemini_on, monkeypatch, failure):
    """Verify quota outage or bad reply keeps local reading."""
    def fake(*a, **k):
        """Return a controlled external-service response for this test."""
        if isinstance(failure, Exception): raise failure
        return failure
    monkeypatch.setattr(gemini_bill, 'post_json', fake)
    monkeypatch.setattr(local_ocr, 'read_image', lambda image, name=None: DocumentText(UNBALANCED, {}))
    text = ocr_image(Image.new('RGB', (10, 10)))
    assert 'Chocolate Powder' in text and 'gemini_error' in text.extraction and 'gemini' not in text.extraction['engines_tried']


def test_same_photo_uploaded_twice_is_one_draft_and_one_gemini_call(app, signed_in, monkeypatch):
    # Regression: drafts were de-duplicated by extracted text, but Gemini can read the same photo
    # slightly differently each time -> the same bill could create two drafts (and be received twice).
    """Verify same photo uploaded twice is one draft and one gemini call."""
    from io import BytesIO
    from app.extensions import db
    from app.models import DocumentImport
    app.config.update(BILL_GEMINI='always', GEMINI_API_KEY='test-private-key')
    second = json.loads(json.dumps(ARGS)); second['lines'][0]['name'] = 'Chocolate powder 1kg'
    replies = [reply(ARGS), reply(second)]
    calls = []
    monkeypatch.setattr(gemini_bill, 'post_json', lambda *a, **k: calls.append(1) or replies.pop(0))
    buffer = BytesIO(); Image.new('RGB', (800, 1000), 'white').save(buffer, 'PNG')
    first = signed_in.post('/imports', data={'document': (BytesIO(buffer.getvalue()), 'bill.png')}, content_type='multipart/form-data')
    again = signed_in.post('/imports', data={'document': (BytesIO(buffer.getvalue()), 'bill.png')}, content_type='multipart/form-data', follow_redirects=True)
    assert first.status_code == 302 and 'already exists' in again.get_data(as_text=True)
    assert len(calls) == 1
    with app.app_context():
        assert db.session.query(DocumentImport).count() == 1


def test_empty_upload_says_empty_not_too_large(signed_in):
    """Verify empty upload says empty not too large."""
    from io import BytesIO
    page = signed_in.post('/imports', data={'document': (BytesIO(b''), 'bill.jpg')}, content_type='multipart/form-data')
    assert 'That file is empty' in page.get_data(as_text=True)
