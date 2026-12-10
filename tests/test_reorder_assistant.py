"""Reorder assistant: the proposal formula, data quality, purchasing constraints, drafts, approval and partial receiving."""
import csv
from datetime import timedelta
from io import StringIO
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.extensions import db
from app.models import (Location, LocationSpace, Product, PurchaseOrder, PurchaseOrderItem, Sale, StockMovement,
                        Supplier, User, now)
from app.services.common import DomainError
from app.services.inventory import execute, quantity, reconciliation
from app.services.orders import change_order, create_drafts, stage
from app.services.reorder import calculate, purchase_quantity, recommendations, utc_bounds

A02, B04 = 1, 2


def token():
    """Generate a unique idempotency token for this test."""
    return uuid4().hex


def today():
    """Return the store’s current local date for this test."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('America/Chicago')).date()


def sell(owner, per_day, days=14, product_id=1, location=B04):
    """Recorded sales of `per_day` units on each of the last `days` completed days (stock received first)."""
    d = today()
    execute(owner, 'receipt', dict(product_id=product_id, location_id=location, quantity=per_day * days, reason='History'), token())
    for back in range(days, 0, -1):
        result = execute(owner, 'sale', dict(product_id=product_id, location_id=location, quantity=per_day), token())
        sale = db.session.scalar(select(Sale).where(Sale.operation_id == result['operation_id']))
        sale.effective_at = utc_bounds(d - timedelta(days=back), d, 'America/Chicago')[0] + timedelta(hours=12)
    db.session.commit()


def row(pid=1):
    """Find the recommendation or refill row under test."""
    return next(r for r in recommendations(1) if r['product'].id == pid)


def approved_order(owner, qty, product_id=1, dest=B04):
    """Create an approved order with the requested quantity."""
    order = PurchaseOrder(store_id=1, supplier_id=1, created_by=owner.id, status='approved', approved_at=now(), approved_by=owner.id)
    db.session.add(order); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=product_id, destination_id=dest, quantity=qty, cost_cents=350))
    db.session.commit()
    return order


# --- Calculation ---------------------------------------------------------------------------------------------

def test_proposal_baseline_is_preserved(app, owner, product):
    """Proposal: 84 sold / 14 days = 6/day; lead 3 + safety 2 = 5; 6 x 5 = 30; 30 - 8 on hand = 22."""
    assert calculate(84, 14, 5, 0, 8)['suggested'] == 22
    sell(owner, 6)
    r = row()
    assert (r['sold'], r['days'], r['average'], r['horizon'], r['available'], r['suggested'], r['order_qty']) == (84, 14, 6, 5, 8, 22, 22)
    assert r['reason'] == 'About 1.3 days of stock; supplier takes 3 days.'
    assert r['status'] == 'risk' and r['stockout_risk']  # 1.3 days of cover, 3-day lead time, nothing incoming


def test_reorder_level_is_a_minimum_target_not_the_trigger(app, owner, product):
    """Verify reorder level is a minimum target not the trigger."""
    product.reorder_level = 20; db.session.commit()
    r = row()  # no sales: forecast 0, so the reorder level sets the target
    assert (r['forecast'], r['target'], r['suggested']) == (0, 20, 12)
    assert r['reason'].startswith('No recent demand') and 'below the reorder level 20' in r['reason']


def test_today_is_excluded_and_waste_and_transfers_are_not_demand(app, owner, product):
    """Verify today is excluded and waste and transfers are not demand."""
    sell(owner, 6)
    execute(owner, 'sale', dict(product_id=1, location_id=B04, quantity=1), token())  # today: not a completed day
    execute(owner, 'waste', dict(product_id=1, location_id=B04, quantity=1, reason='Expired'), token())
    execute(owner, 'transfer', dict(product_id=1, location_id=B04, destination_id=A02, quantity=2), token())
    assert row()['sold'] == 84


def test_zero_demand_never_rounds_up_to_case_or_minimum(app, owner, product):
    """Verify zero demand never rounds up to case or minimum."""
    product.pack_size, product.min_order_qty = 12, 24; db.session.commit()
    r = row()
    assert r['order_qty'] == 0 and r['pack_note'] == '' and r['cover'] is None
    assert r['reason'].startswith('No recent demand (no sales in the last 14 days).')
    assert purchase_quantity(0, 12, 24)['order'] == 0


def test_pack_size_and_minimum_order(app, owner, product):
    """Verify pack size and minimum order."""
    assert purchase_quantity(22, 12)['note'] == 'Need 22 → order 2 cases of 12 = 24'
    assert purchase_quantity(3, None, 10) == dict(order=10, packs=None, pack=None, extra=7, note='Need 3 → supplier minimum 10 → order 10')
    assert purchase_quantity(3, 12, 30)['order'] == 36
    sell(owner, 6)
    product.pack_size = 12; db.session.commit()
    r = row()
    assert (r['suggested'], r['order_qty'], r['packs'], r['cost']) == (22, 24, 2, 24 * 350)


def test_cost_unavailable_instead_of_zero(app, owner, signed_in, product):
    """Verify cost unavailable instead of zero."""
    sell(owner, 6)
    product.cost_cents = 0; db.session.commit()
    assert row()['cost'] is None
    page = signed_in.get('/reorder').get_data(as_text=True)
    assert 'Cost unavailable' in page and '$0.00' not in page


def test_limited_history_and_hidden_stockouts_are_flagged(app, owner, product):
    """Verify limited history and hidden stockouts are flagged."""
    product.created_at = now() - timedelta(days=4); db.session.commit()
    r = row()
    assert r['days'] in (3, 4) and any(f.startswith('Limited history') for f in r['flags'])
    # Ledger shows stock was at zero at the end of several days: demand may be understated.
    product.created_at = now() - timedelta(days=40)
    for m in db.session.scalars(select(StockMovement)):
        m.created_at = now() - timedelta(days=30)
    db.session.commit()
    execute(owner, 'sale', dict(product_id=1, location_id=A02, quantity=3), token())
    execute(owner, 'sale', dict(product_id=1, location_id=B04, quantity=5), token())
    for m in db.session.scalars(select(StockMovement).where(StockMovement.kind == 'sale')):
        m.created_at = now() - timedelta(days=6)
    execute(owner, 'receipt', dict(product_id=1, location_id=B04, quantity=10, reason='Restock'), token())
    db.session.commit()
    r = row()
    assert r['stockout_days'] >= 4 and any('Out of stock on' in f and 'real demand may be higher' in f for f in r['flags'])


def test_unavailable_places_are_not_counted(app, owner, product):
    """Verify unavailable places are not counted."""
    db.session.get(Location, B04).status = 'unavailable'; db.session.commit()
    r = row()
    assert (r['stock'], r['available'], r['excluded']) == (8, 3, 5)
    assert any('not counted' in f for f in r['flags'])


def test_shelf_short_with_backroom_stock_is_a_refill_not_an_order(app, owner, product, signed_in):
    """Verify shelf short with backroom stock is a refill not an order."""
    r = row()  # shelf A-02 has 3 (rule target 5), backroom has 5; no demand, stock above reorder level 5
    assert r['order_qty'] == 0 and r['refill'] and 'refill shelves instead' in r['reason']
    assert b'Refill shelves' in signed_in.get('/reorder?view=all').data


def test_incoming_is_outstanding_approved_quantity_only(app, owner, product):
    """Verify incoming is outstanding approved quantity only."""
    sell(owner, 6)
    ids = create_drafts(owner, B04, {1})
    assert row()['incoming'] == 0 and row()['drafts'] == ids  # a draft is not incoming
    db.session.get(PurchaseOrder, ids[0]).status = 'cancelled'; db.session.commit()
    order = approved_order(owner, 10)
    assert row()['incoming'] == 10 and row()['suggested'] == 12
    item = order.items[0]
    execute(owner, 'order_receipt', dict(order_id=order.id, lines={str(item.id): '6'}), token())
    r = row()
    assert r['incoming'] == 4 and r['available'] == 14
    change_order(owner, order.id, 'cancel')  # cancel the remaining 4
    assert row()['incoming'] == 0


def test_stockout_before_delivery_and_unconfirmed_dates(app, owner, product):
    """Verify stockout before delivery and unconfirmed dates."""
    sell(owner, 6)
    order = approved_order(owner, 30)
    r = row()  # 1.3 days of cover; the incoming order is estimated at approval + 3-day lead time: after the run-out
    assert r['suggested'] == 0 and r['stockout_risk'] and r['status'] == 'on_order'
    assert any('Delivery date not confirmed' in f for f in r['flags'])
    assert any('after stock is expected to run out' in f for f in r['flags'])
    change_order(owner, order.id, 'sent', expected_on=today() + timedelta(days=1))
    r = row()
    assert not r['stockout_risk'] and r['arrivals'][0]['known']
    assert not any('not confirmed' in f for f in r['flags'])


def test_capacity_and_shelf_life_warnings(app, owner, product):
    """Verify capacity and shelf life warnings."""
    sell(owner, 6)
    for loc in (A02, B04):
        db.session.add(LocationSpace(store_id=1, product_id=1, location_id=loc, capacity=10))
    product.shelf_life_days = 2
    db.session.commit()
    flags = ' '.join(row()['flags'])
    assert 'May not fit: known space for 20' in flags and '2-day shelf life' in flags


# --- Page ----------------------------------------------------------------------------------------------------

def test_page_defaults_to_needs_ordering_with_empty_state(app, signed_in):
    """Verify page defaults to needs ordering with empty state."""
    page = signed_in.get('/reorder').get_data(as_text=True)
    assert '<h1>Reorder assistant</h1>' in page and 'Review what to order, why it is needed, and the estimated cost.' in page
    assert 'No additional orders suggested based on current stock and available data.' in page
    assert '<details class="reorder-help">' in page and '<details class="reorder-help" open' not in page  # collapsed
    for label in ('Needs ordering', 'Stockout risk', 'Already on order', 'No order needed', 'All products'):
        assert label in page
    assert 'Oat milk' in signed_in.get('/reorder?view=all').get_data(as_text=True)


def test_page_filters_search_supplier_and_urgent_first(app, owner, signed_in, product):
    """Verify page filters search supplier and urgent first."""
    other = Supplier(store_id=1, name='Bakery Co', lead_time_days=1, safety_days=0)
    db.session.add(other); db.session.flush()
    bread = Product(store_id=1, supplier_id=other.id, sku='BREAD', name='Bread', cost_cents=100, price_cents=300,
                    reorder_level=4, created_at=now() - timedelta(days=30))
    db.session.add(bread); db.session.commit()
    sell(owner, 6)  # oat milk: stockout risk; bread: below its reorder level, no demand
    rows = recommendations(1)
    assert [r['product'].name for r in rows[:2]] == ['Oat milk', 'Bread'] and rows[0]['status'] == 'risk'
    page = signed_in.get('/reorder').get_data(as_text=True)
    assert page.index('Oat milk') < page.index('Bread')
    assert 'Bread' not in signed_in.get('/reorder?q=oat').get_data(as_text=True)
    only = signed_in.get(f'/reorder?supplier={other.id}').get_data(as_text=True)
    assert 'Bread' in only and 'OAT-001' not in only
    risk = signed_in.get('/reorder?view=risk').get_data(as_text=True)
    assert 'Oat milk' in risk and 'BREAD' not in risk
    assert 'About 1.3 days of stock; supplier takes 3 days.' in page and 'Planning horizon 5 days' in page


# --- Drafts --------------------------------------------------------------------------------------------------

def test_review_creates_one_draft_per_supplier_without_changing_stock(app, owner, signed_in, product):
    """Verify review creates one draft per supplier without changing stock."""
    sell(owner, 6)
    before = (quantity(1, 1), db.session.scalar(select(func.count(StockMovement.id))))
    page = signed_in.get('/reorder/review?product_ids=1').get_data(as_text=True)
    assert 'Choose where it will be received' in page and 'Formula: 22' in page
    # No receiving place chosen -> refused, nothing created.
    r = signed_in.post('/reorder/review', data={'product_ids': 1, 'qty_1': '22', 'dest_1': ''}, follow_redirects=True)
    assert b'Choose where Oat milk will be received' in r.data and not db.session.scalar(select(PurchaseOrder.id))
    r = signed_in.post('/reorder/review', data={'product_ids': 1, 'qty_1': '20', 'dest_1': B04}, follow_redirects=True)
    assert b'Drafts don\xe2\x80\x99t change stock' in r.data
    order = db.session.scalar(select(PurchaseOrder))
    assert order.status == 'draft' and order.items[0].quantity == 20 and order.items[0].suggested_quantity == 22
    assert (quantity(1, 1), db.session.scalar(select(func.count(StockMovement.id)))) == before
    # Submitting again (double click / back button) never creates a duplicate.
    r = signed_in.post('/reorder/review', data={'product_ids': 1, 'qty_1': '20', 'dest_1': B04}, follow_redirects=True)
    assert b'already on draft order #' in r.data and db.session.scalar(select(func.count(PurchaseOrder.id))) == 1
    assert b'Already on a draft' in signed_in.get('/reorder/review?product_ids=1').data


def test_receiving_place_must_suit_storage(app, owner, product):
    """Verify receiving place must suit storage."""
    sell(owner, 6)
    product.storage = 'chilled'
    db.session.get(Location, A02).place_type = 'shelf'
    fridge = Location(store_id=1, code='F-1', name='Fridge', kind='shelf', place_type='fridge')
    db.session.add(fridge); db.session.commit()
    with pytest.raises(DomainError, match="can't be received at A-02"):
        create_drafts(owner, lines={1: dict(quantity=22, destination_id=A02)})
    db.session.get(Location, B04).status = 'unavailable'; db.session.commit()
    with pytest.raises(DomainError, match='marked unavailable'):
        create_drafts(owner, lines={1: dict(quantity=22, destination_id=B04)})
    assert create_drafts(owner, lines={1: dict(quantity=22, destination_id=fridge.id)})


# --- Approval, sending, receiving ----------------------------------------------------------------------------

def test_approval_is_internal_and_staff_cannot_approve(app, owner, client, product):
    """Verify approval is internal and staff cannot approve."""
    sell(owner, 6)
    oid = create_drafts(owner, B04, {1})[0]
    staff = db.session.scalar(select(User).where(User.role == 'staff'))
    with pytest.raises(DomainError):
        change_order(staff, oid, 'approve')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert client.post(f'/orders/{oid}', data={'action': 'approve'}).status_code == 403
    assert client.get('/reorder/review?product_ids=1').status_code == 403
    assert client.post('/reorder', data={'product_ids': 1}).status_code == 403
    change_order(owner, oid, 'approve')
    order = db.session.get(PurchaseOrder, oid)
    assert stage(order) == 'Awaiting sending' and order.sent_at is None
    change_order(owner, oid, 'sent', expected_on=today() + timedelta(days=2))
    assert stage(order) == 'Ordered' and order.expected_on == today() + timedelta(days=2)


def test_partial_receiving_then_cancel_remaining(app, owner, product):
    """Verify partial receiving then cancel remaining."""
    order = approved_order(owner, 10)
    item = order.items[0]
    start = quantity(1, 1)
    key = token()
    result = execute(owner, 'order_receipt', dict(order_id=order.id, lines={str(item.id): '6'}), key)
    assert (result['received'], result['remaining'], result['complete']) == (6, 4, False)
    assert execute(owner, 'order_receipt', dict(order_id=order.id, lines={str(item.id): '6'}), key)['duplicate']
    assert quantity(1, 1) == start + 6 and item.outstanding == 4 and stage(order) == 'Partially received'
    with pytest.raises(DomainError, match='Only 4'):
        execute(owner, 'order_receipt', dict(order_id=order.id, lines={str(item.id): '5'}), token())
    with pytest.raises(DomainError, match='at least one line'):
        execute(owner, 'order_receipt', dict(order_id=order.id, lines={str(item.id): '0'}), token())
    change_order(owner, order.id, 'cancel')
    assert (order.status, item.cancelled_quantity, item.outstanding, quantity(1, 1)) == ('received', 4, 0, start + 6)
    assert stage(order) == 'Closed (rest cancelled)'
    with pytest.raises(DomainError):
        execute(owner, 'order_receipt', dict(order_id=order.id), token())
    assert reconciliation(1) == []


def test_partial_receiving_over_http_by_staff(app, owner, client, product):
    """Verify partial receiving over http by staff."""
    order = approved_order(owner, 10)
    item = order.items[0]
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    page = client.get(f'/orders/{order.id}').get_data(as_text=True)
    assert 'Receive delivery' in page and 'Approve order' not in page
    data = {'action': 'receive', 'confirm': 'yes', f'recv_{item.id}': '6', 'token': token()}
    r = client.post(f'/orders/{order.id}', data=data, follow_redirects=True)
    assert b'4 still expected' in r.data
    r = client.post(f'/orders/{order.id}', data=data, follow_redirects=True)
    assert b'no duplicate stock' in r.data and item.received_quantity == 6
    data.update(token=token(), **{f'recv_{item.id}': '4'})
    assert b'Order complete' in client.post(f'/orders/{order.id}', data=data, follow_redirects=True).data
    assert db.session.get(PurchaseOrder, order.id).status == 'received' and quantity(1, 1) == 18


# --- Exports -------------------------------------------------------------------------------------------------

def test_exports_state_scope_draft_status_and_unknown_costs(app, owner, signed_in, product):
    """Verify exports state scope draft status and unknown costs."""
    sell(owner, 6)
    text = signed_in.get('/exports/reorder.csv').get_data(as_text=True)
    lines = list(csv.reader(StringIO(text)))
    assert lines[0][0].startswith('StockSense reorder suggestions. Scope: Needs ordering (1 of 1 active products)')
    assert 'exclude tax and shipping' in lines[1][0] and lines[3][0] == 'SKU' and lines[4][18] == '22'
    product.cost_cents = 0; db.session.commit()
    oid = create_drafts(owner, B04, {1})[0]
    text = signed_in.get(f'/orders/{oid}/export.csv').get_data(as_text=True)
    assert "DRAFT: not approved and not sent to the supplier." in text and "Totals exclude tax and discounts" in text
    assert 'Cost unavailable' in text and ',0.00' not in text
    assert signed_in.get(f'/orders/{oid}/purchase-order.pdf').status_code == 200


def test_product_form_saves_purchasing_details(app, signed_in, product):
    """Verify product form saves purchasing details."""
    data = dict(name='Oat milk', sku='OAT-001', category='Milk', unit='carton', supplier_id=1, cost='3.50', price='5.50',
                reorder_level='5', description='', pack_size='12', min_order_qty='24', shelf_life_days='10')
    assert signed_in.post('/products/1/edit', data=data).status_code == 302
    db.session.refresh(product)
    assert (product.pack_size, product.min_order_qty, product.shelf_life_days) == (12, 24, 10)
    data.update(pack_size='', min_order_qty='', shelf_life_days='')
    signed_in.post('/products/1/edit', data=data); db.session.refresh(product)
    assert product.pack_size is None and product.min_order_qty is None
