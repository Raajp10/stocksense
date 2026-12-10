"""Encryption at rest, staff permissions, refunds and discounts, stock used in the store, and Ask StockSense answers."""
import csv
from datetime import timedelta
from uuid import uuid4
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text, func
from app.extensions import db
from app.models import Product, Sale, SaleRefund, Supplier, User, Operation, DocumentImport, StockMovement
from app.services.access import can, granted, DEFAULTS
from app.services.common import DomainError
from app.services.inventory import execute, quantity, reconciliation
from app.services.reorder import recommendations
from app.services.reporting import report
from app.services.sales_history import history
from app.services.revenue import totals


def staff():
    """Return or create a staff account for this test."""
    return db.session.scalar(select(User).where(User.email == 'staff@test.test'))


def sign_in(client, email):
    """Authenticate the test client as the chosen user."""
    from flask import g
    g.pop('_login_user', None)
    client.post('/logout')
    assert client.post('/login', data={'email': email, 'password': 'test-password'}).status_code == 302
    return client


def sell(actor, qty=1, **extra):
    """Record a sale to prepare test stock or sales history."""
    result = execute(actor, 'sale', dict(product_id=1, location_id=1, quantity=qty, **extra), uuid4().hex)
    return db.session.scalar(select(Sale).where(Sale.operation_id == result['operation_id']))


def cups(owner):
    """Create cup products and stock for the test."""
    from app.models import now
    p = Product(store_id=1, supplier_id=1, sku='CUP-12', name='12 oz cups', unit='unit', cost_cents=8, price_cents=0, usage='used', reorder_level=10,
                created_at=now() - timedelta(days=30))
    db.session.add(p); db.session.commit()
    execute(owner, 'receipt', dict(product_id=p.id, location_id=1, quantity=200, reason='Delivery'), uuid4().hex)
    return p


# ---- encryption at rest ----

def test_supplier_contacts_and_bill_text_are_encrypted_in_the_database(app, owner, signed_in):
    """Verify supplier contacts and bill text are encrypted in the database."""
    s = db.session.get(Supplier, 1)
    s.email, s.phone, s.notes = 'orders@dairy.test', '(219) 555-0142', 'Bank: 12345678'
    db.session.add(DocumentImport(store_id=1, source_name='bill.txt', source_hash='a' * 64, source_text='IBAN GB00 1234', data={}, created_by=owner.id))
    db.session.commit()
    raw = db.session.execute(text('SELECT email, phone, notes FROM supplier WHERE id = 1')).one()
    assert all(v.startswith('enc1:') for v in raw) and 'dairy' not in ''.join(raw) and '12345678' not in ''.join(raw)
    assert db.session.execute(text('SELECT source_text FROM document_import')).scalar().startswith('enc1:')
    db.session.expire_all()
    assert db.session.get(Supplier, 1).email == 'orders@dairy.test'  # decrypted when read
    page = signed_in.get('/suppliers?q=dairy').get_data(as_text=True)  # search still finds it after decrypting
    assert 'orders@dairy.test' in page


def test_plain_values_from_before_are_read_and_encrypted_by_encrypt_data(app):
    """Verify plain values from before are read and encrypted by encrypt data."""
    db.session.execute(text("UPDATE supplier SET email = 'old@plain.test' WHERE id = 1")); db.session.commit()
    db.session.expire_all()
    assert db.session.get(Supplier, 1).email == 'old@plain.test'
    result = app.test_cli_runner().invoke(args=['encrypt-data'])
    assert 'Encrypted' in result.output
    assert db.session.execute(text('SELECT email FROM supplier WHERE id = 1')).scalar().startswith('enc1:')


def test_a_different_key_cannot_read_the_data(app):
    """Verify a different key cannot read the data."""
    s = db.session.get(Supplier, 1); s.email = 'secret@x.test'; db.session.commit()
    keys = app.config['DATA_ENCRYPTION_KEYS']
    app.config['DATA_ENCRYPTION_KEYS'] = [Fernet.generate_key().decode()]
    try:
        db.session.expire_all()
        with pytest.raises(Exception, match='DATA_ENCRYPTION_KEY does not match'):
            db.session.get(Supplier, 1).email
    finally:
        db.session.rollback(); app.config['DATA_ENCRYPTION_KEYS'] = keys


def test_production_refuses_to_start_without_a_key(monkeypatch, tmp_path):
    """Verify production refuses to start without a key."""
    from app.crypto import load_keys
    monkeypatch.delenv('DATA_ENCRYPTION_KEY', raising=False)
    with pytest.raises(RuntimeError, match='DATA_ENCRYPTION_KEY'):
        load_keys(tmp_path, production=True)
    assert load_keys(tmp_path, production=False) == load_keys(tmp_path, production=False)  # one local key, reused


# ---- stock used in the store ----

def test_used_in_store_lowers_stock_counts_as_demand_but_is_never_revenue(app, owner, signed_in):
    """Verify used in store lowers stock counts as demand but is never revenue."""
    p = cups(owner)
    with pytest.raises(DomainError, match='used in the store, not sold'):
        execute(owner, 'sale', dict(product_id=p.id, location_id=1, quantity=1), uuid4().hex)
    execute(owner, 'use', dict(product_id=p.id, location_id=1, quantity=30, reason='Drinks'), uuid4().hex)
    assert quantity(1, p.id) == 170 and reconciliation(1) == []
    assert db.session.scalar(select(func.count(Sale.id)).where(Sale.product_id == p.id)) == 0
    page = signed_in.get('/sales').get_data(as_text=True)
    assert 'Used in the store' in page and '30 units' in page and 'not revenue' in page
    # demand: yesterday's use counts towards the daily average
    for m in db.session.scalars(select(StockMovement).where(StockMovement.kind == 'use')):
        m.created_at -= timedelta(days=1)
    db.session.commit()
    rec = next(r for r in recommendations(1) if r['product'].id == p.id)
    assert rec['sold'] == 30


def test_till_import_skips_products_used_in_the_store(app, owner):
    """Verify till import skips products used in the store."""
    from app.services.catalog_import import read_rows
    from app.services.sales_import import preview
    cups(owner)
    data = b'Item,Qty,Gross Sales\n12 oz cups,10,30.90\nOat milk,1,5.50\n'
    result = preview(1, read_rows(data, 't.csv'), data)
    assert result['problems'] == 1 and [l['product'] for l in result['lines']] == ['Oat milk']
    assert any('used in the store' in e for r in result['rows'] for e in r['errors'])


def test_scan_offers_used_in_store_and_not_sell_for_supplies(app, owner, signed_in):
    """Verify scan offers used in store and not sell for supplies."""
    p = cups(owner)
    page = signed_in.get(f'/scan?product_id={p.id}').get_data(as_text=True)
    assert 'Used in store' in page and '>Sell<' not in page
    review = signed_in.post('/scan/review', data={'action': 'use', 'product_id': p.id, 'location_id': 1, 'quantity': 5})
    assert review.status_code == 200 and b'not a sale' in review.data


def test_new_product_without_a_price_offers_no_sell_until_priced(app, owner, signed_in):
    # A product created from a bill has no selling price yet; selling it would record $0 revenue.
    p = Product(store_id=1, supplier_id=1, sku='MUF-1', name='Blueberry muffins', unit='unit', cost_cents=110, price_cents=0, reorder_level=0)
    db.session.add(p); db.session.commit()
    scan = signed_in.get(f'/scan?product_id={p.id}&action=sale').get_data(as_text=True)
    detail = signed_in.get(f'/products/{p.id}').get_data(as_text=True)
    for page in (scan, detail):
        assert 'Selling is off until this product has a selling price' in page and 'Set selling price' in page
    assert '>Sell<' not in scan and 'Sell stock' not in detail
    with pytest.raises(DomainError, match='selling price'):  # the server refuses it too
        execute(owner, 'sale', dict(product_id=p.id, location_id=1, quantity=1), uuid4().hex)
    p.price_cents = 350; db.session.commit()
    assert 'Sell stock' in signed_in.get(f'/products/{p.id}').get_data(as_text=True)


# ---- refunds and discounts ----

def test_discount_and_partial_refund_net_revenue_everywhere(app, owner, signed_in):
    """Verify discount and partial refund net revenue everywhere."""
    sale = sell(owner, 2, discount_cents=100)          # 2 × $5.50 − $1.00 = $10.00
    assert (sale.discount_cents, sale.source) == (100, 'manual')
    stock = quantity(1, 1)
    result = execute(owner, 'refund', dict(sale_id=sale.id, quantity=1, reason='Spilled', restock=False), uuid4().hex)
    assert result['refunded_cents'] == 500 and quantity(1, 1) == stock  # half of what was paid; stock unchanged
    data = history(1, {})
    s = data['summary']
    assert (s['gross'], s['discounts'], s['refunds'], s['revenue'], s['sales'], s['refund_count']) == (1100, 100, 500, 500, 1, 1)
    lo, hi = data['filters']['start'], data['filters']['end']
    assert report(1, lo.isoformat(), hi.isoformat())['revenue'] == 500  # Overview uses the same definition
    lines = signed_in.get('/sales/export.csv').get_data(as_text=True).splitlines()
    rows = list(csv.DictReader(lines[next(i for i, l in enumerate(lines) if l.startswith('Type,')):]))
    amounts = [(r['Type'], r['Amount'].lstrip("'")) for r in rows]  # CSV guards a leading minus against formula injection
    assert amounts == [('Refund', '-5.00'), ('Sale', '10.00')] and round(sum(float(a) for _, a in amounts) * 100) == 500
    page = signed_in.get('/sales').get_data(as_text=True)
    assert '$11.00 sold − $1.00 discounts − $5.00 refunded' in page and 'Refund of transaction' in page


def test_refund_limits_restock_and_traceability(app, owner, signed_in):
    """Verify refund limits restock and traceability."""
    sale = sell(owner, 2)
    with pytest.raises(DomainError, match='Only 2'):
        execute(owner, 'refund', dict(sale_id=sale.id, quantity=3, reason='x'), uuid4().hex)
    with pytest.raises(DomainError, match='left to refund'):
        execute(owner, 'refund', dict(sale_id=sale.id, quantity=1, amount_cents=5000, reason='x'), uuid4().hex)
    shelf = quantity(1, 1, 1)
    page = signed_in.get(f'/scan/transactions/{sale.operation_id}').get_data(as_text=True)
    assert 'Refund this sale' in page
    token = page.split('name="token" value="')[1].split('"')[0]
    done = signed_in.post(f'/scan/transactions/{sale.operation_id}/refund', data={'token': token, 'quantity': 2, 'reason': 'Returned unopened',
                          'restock': 'yes', 'location_id': 1}, follow_redirects=True).get_data(as_text=True)
    assert 'Refund recorded' in done and 'sale #' in done
    assert quantity(1, 1, 1) == shelf + 2 and reconciliation(1) == []
    again = signed_in.post(f'/scan/transactions/{sale.operation_id}/refund', data={'token': token, 'quantity': 2, 'reason': 'Returned unopened',
                           'restock': 'yes', 'location_id': 1}, follow_redirects=True).get_data(as_text=True)
    assert 'nothing was refunded twice' in again and db.session.scalar(select(func.count(SaleRefund.id))) == 1
    assert 'fully refunded' in signed_in.get(f'/scan/transactions/{sale.operation_id}').get_data(as_text=True)


def test_refunds_lower_revenue_on_the_day_given(app, owner):
    """Verify refunds lower revenue on the day given."""
    sale = sell(owner, 1)
    sale.effective_at -= timedelta(days=3); db.session.commit()
    execute(owner, 'refund', dict(sale_id=sale.id, quantity=1, reason='Late complaint'), uuid4().hex)
    from app.services.reorder import utc_bounds
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo('America/Chicago')).date()
    sale_day = utc_bounds(today - timedelta(days=3), today - timedelta(days=2), 'America/Chicago')
    assert totals(1, *sale_day)['net'] == 550  # the sale day is unchanged
    assert totals(1, *utc_bounds(today, today + timedelta(days=1), 'America/Chicago'))['net'] == -550


# ---- staff permissions ----

def test_standard_staff_access_and_owner_only_pages(app, client):
    """Verify standard staff access and owner only pages."""
    person = staff()
    assert granted(person) == DEFAULTS and can(person, 'see_prices') and not can(person, 'see_money')
    sign_in(client, 'staff@test.test')
    for path, code in (('/sales', 403), ('/sales/import', 403), ('/ask', 403), ('/suppliers', 403),
                       ('/settings/staff-permissions', 403), ('/orders', 200), ('/reorder', 200), ('/imports', 200), ('/products', 200)):
        assert client.get(path).status_code in ((code,) if code == 200 else (302, 403)), path
    nav = client.get('/products').get_data(as_text=True)
    assert 'Sales history' not in nav and 'Ask StockSense' not in nav and 'Receive deliveries' in nav
    assert 'Your account doesn' in client.get('/sales').get_data(as_text=True)


def test_owner_grants_sales_without_money_and_it_is_hidden_everywhere(app, owner, client):
    """Verify owner grants sales without money and it is hidden everywhere."""
    sell(owner, 2)
    sign_in(client, 'owner@test.test')
    page = client.get('/settings/staff-permissions').get_data(as_text=True)
    assert 'Staff' in page and 'Costs, revenue and totals' in page and 'Standard staff access' in page
    sid = staff().id
    client.post(f'/settings/staff-permissions/{sid}', data={'permission': ['see_prices', 'sales', 'ask']})
    op = db.session.scalar(select(Operation).where(Operation.kind == 'permissions'))
    assert op.result['turned_on'] == ['ask', 'sales'] and 'receive' in op.result['turned_off']  # audit trail
    assert 'Last changed by Owner' in client.get('/settings/staff-permissions').get_data(as_text=True)
    sign_in(client, 'staff@test.test')
    sales = client.get('/sales').get_data(as_text=True)
    assert sales.count('Hidden') >= 2 and '$11.00' not in sales and '$5.50' in sales  # revenue hidden, prices shown
    # No revenue column or revenue sort, and no import button they couldn't use.
    assert '<th>Revenue</th>' not in sales and '>Revenue</a>' not in sales and 'Import sales from till' not in sales
    lines = client.get('/sales/export.csv').get_data(as_text=True)
    assert 'Hidden' in lines and '11.00' not in lines
    assert client.get('/imports').status_code == 403  # receiving was turned off
    from app.services.ask import answer
    result = answer(staff(), 'How much revenue did we make in the last 7 days?')
    assert '$' not in result['summary'] and 'Revenue' not in result['headers']
    sign_in(client, 'owner@test.test')
    owner_sales = client.get('/sales').get_data(as_text=True)
    assert '<th>Revenue</th>' in owner_sales and 'Import sales from till' in owner_sales and '$11.00' in owner_sales


def test_staff_without_sales_get_a_clear_ask_answer_and_no_money_evidence(app, owner):
    """Verify staff without sales get a clear ask answer and no money evidence."""
    person = staff()
    person.permissions = ['ask']; db.session.commit()
    from app.services.ask import answer
    result = answer(person, 'What were my top 5 sellers last month?')
    assert result['title'] == 'Sales figures are not included in your account'
    from app.services.rag import collect
    facts, _, _ = collect(person, 'supplier email cost price revenue')
    assert facts and not any('$' in f['text'] or f['id'].endswith('.contact') or f['id'].endswith('.sales') for f in facts)
    owner_facts, _, _ = collect(owner, 'supplier email cost price revenue')
    assert any('$' in f['text'] for f in owner_facts)
    assert answer(person, 'What is the cost of oat milk?')['title'] == 'Costs and money figures are not included in your account'
    assert answer(person, 'What is the email for the supplier?')['title'] == 'Supplier contact details are not included in your account'


# ---- Ask StockSense answers ----

def test_ask_gives_a_direct_runout_answer_with_units(app, owner):
    """Verify ask gives a direct runout answer with units."""
    from app.services.ask import answer
    execute(owner, 'receipt', dict(product_id=1, location_id=1, quantity=30, reason='d'), uuid4().hex)
    for days in range(1, 4):  # 30 sold over 3 recent days: about 2.1 a day, 8 left
        sale = sell(owner, 10)
        sale.effective_at -= timedelta(days=days)
    db.session.commit()
    result = answer(owner, 'What will run out in the next 7 days?')
    assert result['summary'].startswith('Oat milk may run out in about') and '8 units left' in result['summary']
    assert result['headers'][3] == 'Runs out' and result['rows'][0][1] == '8 units'


def test_ask_sales_does_not_add_mixed_units_and_lists_every_product(app, owner):
    """Verify ask sales does not add mixed units and lists every product."""
    from app.services.ask import answer, correct_model_plan, validate_plan
    milk = Product(store_id=1, supplier_id=1, sku='MLK', name='Whole milk', unit='carton', cost_cents=100, price_cents=300)
    db.session.add(milk); db.session.commit()
    execute(owner, 'receipt', dict(product_id=milk.id, location_id=1, quantity=10, reason='d'), uuid4().hex)
    sell(owner, 1); execute(owner, 'sale', dict(product_id=milk.id, location_id=1, quantity=3), uuid4().hex)
    result = answer(owner, 'How much did we sell in the last 7 days?')
    assert '2 products sold' in result['summary'] and 'not added up' in result['summary'] and '4 units' not in result['summary']
    assert len(result['rows']) == 2 and '$14.50' in result['summary']
    plan = correct_model_plan(validate_plan({'tool': 'sales', 'limit': 1, 'period': 'last_7_days'}), 'How much revenue did I make this week?', None, None)
    assert plan['limit'] == 10  # a model's "1" no longer cuts the table to one row


def test_ask_how_much_was_used(app, owner):
    """Verify ask how much was used."""
    from app.services.ask import answer, local_plan
    p = cups(owner)
    execute(owner, 'use', dict(product_id=p.id, location_id=1, quantity=40, reason='Drinks'), uuid4().hex)
    assert local_plan('How many cups did we use last week?')['tool'] == 'usage'
    result = answer(owner, 'How many cups did we use in the last 7 days?')
    assert '40 units of 12 oz cups used in the store' in result['summary'] and result['rows'][0][2] == '40 units'
