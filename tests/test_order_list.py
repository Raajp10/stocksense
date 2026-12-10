"""Purchase order list: combined filters, inclusive dates, back to the filtered list, estimates, overdue, next action, status safety."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo
from app.extensions import db
from app.models import PurchaseOrder, PurchaseOrderItem, Supplier, now
from app.services.inventory import execute, quantity
from app.services.orders import stage


def today():
    """Return the store’s current local date for this test."""
    return datetime.now(ZoneInfo('America/Chicago')).date()


def utc_noon(day):
    """Naive UTC for local noon (Chicago) on `day`, like the stored created_at."""
    return datetime(day.year, day.month, day.day, 12, tzinfo=ZoneInfo('America/Chicago')).astimezone(timezone.utc).replace(tzinfo=None)


def order(owner, status='draft', supplier_id=1, created=None, cost=350, qty=4, expected=None, sent=False, received=0):
    """Create a purchase order in the requested stage."""
    o = PurchaseOrder(store_id=1, supplier_id=supplier_id, created_by=owner.id, status=status, expected_on=expected,
                      sent_at=now() if sent else None, created_at=created or now())
    db.session.add(o); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=o.id, product_id=1, destination_id=2, quantity=qty,
                                     cost_cents=cost, received_quantity=received))
    db.session.commit()
    return o


def page(client, query=''):
    """Provide the page fixture for isolated tests."""
    return client.get('/orders' + query).get_data(as_text=True)


def test_empty_state_offers_both_ways_to_create(signed_in):
    """Verify empty state offers both ways to create."""
    html = page(signed_in)
    assert 'No purchase orders yet' in html and 'Create purchase order' in html and 'From reorder suggestions' in html
    assert 'name="q"' not in html  # no filters to fiddle with when there is nothing to filter


def test_search_supplier_status_and_dates_combine(app, owner, signed_in):
    """Verify search supplier status and dates combine."""
    dairy = Supplier(store_id=1, name='Fresh Dairy', lead_time_days=2, safety_days=1)
    db.session.add(dairy); db.session.commit()
    d = today()
    a = order(owner, created=utc_noon(d - timedelta(days=10)))
    b = order(owner, supplier_id=dairy.id, created=utc_noon(d - timedelta(days=3)))
    c = order(owner, status='approved', supplier_id=dairy.id, created=utc_noon(d))
    num = lambda o: f'>#{o.id:04d}<'
    html = page(signed_in, '?q=dairy')
    assert num(b) in html and num(c) in html and num(a) not in html and '<strong>2</strong> of 3 orders match' in html
    assert num(a) in page(signed_in, f'?q=%23{a.id:04d}') and num(b) not in page(signed_in, f'?q={a.id}')
    html = page(signed_in, f'?supplier={dairy.id}&status=Draft')
    assert num(b) in html and num(c) not in html and '<strong>1</strong> of 3 orders match' in html
    # inclusive dates: from == to == the day of b finds b
    day = (d - timedelta(days=3)).isoformat()
    html = page(signed_in, f'?start={day}&end={day}')
    assert num(b) in html and num(a) not in html and num(c) not in html and 'both days included' in html
    html = page(signed_in, f'?q=dairy&status=Awaiting+sending&start={day}&end={d.isoformat()}')
    assert num(c) in html and num(b) not in html
    html = page(signed_in, '?q=nothing-like-this')
    assert 'No purchase orders match these filters' in html and 'Clear filters' in html


def test_from_after_to_is_explained_not_silently_empty(app, owner, signed_in):
    """Verify from after to is explained not silently empty."""
    order(owner)
    html = page(signed_in, f'?start={today().isoformat()}&end={(today() - timedelta(days=5)).isoformat()}')
    assert 'is after To' in html and '#0001' in html
    assert "isn&#39;t a valid date" in page(signed_in, '?start=2026-13-45')


def test_returning_from_an_order_keeps_the_filters(app, owner, signed_in):
    """Verify returning from an order keeps the filters."""
    o = order(owner)
    signed_in.get('/orders?status=Draft&q=supp')
    assert 'href="/orders?status=Draft&amp;q=supp">← Purchase orders' in signed_in.get(f'/orders/{o.id}').get_data(as_text=True)
    signed_in.get('/orders')  # cleared filters are remembered too
    assert 'href="/orders">← Purchase orders' in signed_in.get(f'/orders/{o.id}').get_data(as_text=True)


def test_default_sort_is_most_recent_activity(app, owner, signed_in):
    """Verify default sort is most recent activity."""
    old = order(owner, created=now() - timedelta(days=9))
    new = order(owner, created=now() - timedelta(days=1))
    old.status, old.approved_at = 'approved', now()  # the older order was just approved: most recent activity
    db.session.commit()
    html = page(signed_in)
    assert html.index(f'#{old.id:04d}') < html.index(f'#{new.id:04d}')
    html = page(signed_in, '?sort=number')
    assert html.index(f'#{new.id:04d}') < html.index(f'#{old.id:04d}')


def test_overdue_only_with_a_passed_date_and_units_outstanding(app, owner, signed_in):
    """Verify overdue only with a passed date and units outstanding."""
    late = order(owner, status='approved', sent=True, expected=today() - timedelta(days=1))
    no_date = order(owner, status='approved', sent=True)
    future = order(owner, status='approved', sent=True, expected=today() + timedelta(days=2))
    done = order(owner, status='received', expected=today() - timedelta(days=4), received=4)
    html = page(signed_in)
    rows = {o.id: html[html.index(f'>#{o.id:04d}<'):][:2500].split('</tr>')[0] for o in (late, no_date, future, done)}
    assert 'Overdue' in rows[late.id] and 'Ordered' in rows[late.id]  # shown alongside the real status
    assert all('Overdue' not in rows[o.id] for o in (no_date, future, done))


def test_estimate_is_incomplete_when_a_cost_is_missing(app, owner, signed_in):
    """Verify estimate is incomplete when a cost is missing."""
    full = order(owner, cost=350, qty=4)
    gap = order(owner, cost=0, qty=4)
    html = page(signed_in)
    full_row = html[html.index(f'>#{full.id:04d}<'):].split('</tr>')[0]
    gap_row = html[html.index(f'>#{gap.id:04d}<'):].split('</tr>')[0]
    assert '$14.00 USD' in full_row and 'Estimated · excludes tax &amp; shipping' in full_row
    assert 'Incomplete estimate' in gap_row and '1 item without a cost' in gap_row and 'USD' not in gap_row


def test_next_action_for_every_status_and_role(app, owner, signed_in):
    """Verify next action for every status and role."""
    cases = [(order(owner), 'Review draft', 'View draft'),
             (order(owner, status='approved'), 'Prepare order', 'View order'),
             (order(owner, status='approved', sent=True), 'Receive delivery', 'Receive delivery'),
             (order(owner, status='approved', sent=True, received=1), 'Receive delivery', 'Receive delivery'),
             (order(owner, status='received', received=4), 'View order', 'View order'),
             (order(owner, status='cancelled'), 'View order', 'View order')]
    html = page(signed_in)
    from flask import g
    staff_client = app.test_client()
    g.pop('_login_user', None)  # the test app context caches the signed-in user between clients
    staff_client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    g.pop('_login_user', None)
    staff = page(staff_client)
    g.pop('_login_user', None)
    for o, mine, theirs in cases:
        assert f'{mine} →' in html[html.index(f'>#{o.id:04d}<'):].split('</tr>')[0], (stage(o), mine)
        assert f'{theirs} →' in staff[staff.index(f'>#{o.id:04d}<'):].split('</tr>')[0], (stage(o), theirs)
    assert 'Order total' not in staff and '+ New purchase order' not in staff
    # order number and supplier name both open the order
    first = cases[0][0]
    assert html.count(f'href="/orders/{first.id}"') >= 3


def test_pdf_and_email_draft_never_mark_an_order_as_ordered(app, owner, signed_in):
    """Verify pdf and email draft never mark an order as ordered."""
    o = order(owner, status='approved')
    db.session.get(Supplier, 1).email = 'orders@supplier.test'; db.session.commit()
    detail = signed_in.get(f'/orders/{o.id}').get_data(as_text=True)
    assert 'mailto:orders@supplier.test' in detail
    assert signed_in.get(f'/orders/{o.id}/purchase-order.pdf').status_code == 200
    assert signed_in.get(f'/orders/{o.id}/export.csv').status_code == 200
    db.session.expire_all()
    o = db.session.get(PurchaseOrder, o.id)
    assert o.sent_at is None and stage(o) == 'Awaiting sending'
    assert 'Awaiting sending' in page(signed_in)


def test_receiving_adds_only_the_accepted_quantity(app, owner):
    """Verify receiving adds only the accepted quantity."""
    o = order(owner, status='approved', sent=True, qty=10)
    item = o.items[0]
    before = quantity(1, 1, 2)
    result = execute(owner, 'order_receipt', dict(order_id=o.id, lines={str(item.id): '3'}), uuid4().hex)
    assert quantity(1, 1, 2) == before + 3 and result['remaining'] == 7 and stage(db.session.get(PurchaseOrder, o.id)) == 'Partially received'
