"""Refill shelves: suggestions (needed vs source vs space), review + one confirmation, rules that never move stock."""
from uuid import uuid4
from sqlalchemy import select
from app.extensions import db
from app.models import Location, LocationSpace, ShelfRule, StockTransfer, User
from app.services.inventory import quantity, execute
from app.services.refills import suggestions

A02, B04 = 1, 2


def token():
    """Generate a unique idempotency token for this test."""
    return uuid4().hex


def row():
    """Find the recommendation or refill row under test."""
    return suggestions(1)[0]


def move(client, qty, source=B04, **extra):
    """Record a stock transfer for refill tests."""
    rule = db.session.scalar(select(ShelfRule.id))
    data = {'rule_id': rule, 'source_id': source, 'quantity': qty, 'token': token()}
    data.update(extra)
    return client.post('/refills/move', data=data, follow_redirects=True)


def owner():
    """Provide the owner fixture for isolated tests."""
    return db.session.get(User, 1)


def test_full_refill_3_to_5_from_source_of_5(signed_in):
    """Verify full refill 3 to 5 from source of 5."""
    r = row()
    assert (r['current'], r['target'], r['available'], r['suggested'], r['status']) == (3, 5, 5, 2, 'needs')
    html = signed_in.get('/refills').get_data(as_text=True)
    assert 'Refill shelves' in html and 'Move available stock to shelves that need it.' in html
    assert '3 units now → <strong>5 after refill</strong>' in html and 'Target: 5 units' in html
    assert '5 units available' in html and 'Move 2 units' in html and 'Target reached after refill' in html
    assert 'Capacity not configured—check shelf space' in html and 'Remove rule' not in html
    text = move(signed_in, 2, expected_from=5, expected_to=3).get_data(as_text=True)
    assert 'Stock moved (transfer #' in text and 'Target reached' in text and 'Store total unchanged (8 units)' in text
    assert (quantity(1, 1, A02), quantity(1, 1, B04), quantity(1, 1)) == (5, 3, 8)
    assert row()['status'] == 'met' and 'Your shelves are at their configured targets.' in text
    assert 'Oat milk</strong> · 2 units · B-04 → A-02' in text  # recent refill history


def test_partial_refill_shows_remaining_shortage(signed_in):
    """Verify partial refill shows remaining shortage."""
    execute(owner(), 'transfer', dict(product_id=1, location_id=A02, destination_id=B04, quantity=2), token())  # shelf 1
    execute(owner(), 'waste', dict(product_id=1, location_id=B04, quantity=5, reason='Expired'), token())  # source 2
    r = row()
    assert (r['current'], r['available'], r['suggested'], r['short'], r['status']) == (1, 2, 2, 2, 'partial')
    assert 'Still 2 units below target: only 2 units at B-04.' in signed_in.get('/refills').get_data(as_text=True)


def test_empty_source_blocks_and_points_to_purchasing(signed_in):
    """Verify empty source blocks and points to purchasing."""
    execute(owner(), 'waste', dict(product_id=1, location_id=B04, quantity=5, reason='Damaged'), token())
    r = row()
    assert (r['suggested'], r['status'], r['blocked']) == (0, 'blocked', 'No stock available to move.')
    html = signed_in.get('/refills').get_data(as_text=True)
    assert 'Review purchasing →' in html and 'Review refill' not in html
    assert 'Only 0 units at B-04' in move(signed_in, 1).get_data(as_text=True) and quantity(1, 1, A02) == 3


def test_alternative_source_when_preferred_is_empty(signed_in):
    """Verify alternative source when preferred is empty."""
    signed_in.post('/locations/save', data={'name': 'Cooler', 'code': 'C-1', 'place_type': 'bin', 'status': 'active'})
    cooler = db.session.scalar(select(Location.id).where(Location.code == 'C-1'))
    execute(owner(), 'transfer', dict(product_id=1, location_id=B04, destination_id=cooler, quantity=5), token())
    r = row()
    assert (r['source'].id, r['suggested'], r['alternative']) == (cooler, 2, True)
    assert 'B-04 (preferred) is empty, so C-1 is offered instead.' in signed_in.get('/refills').get_data(as_text=True)


def test_capacity_limits_suggestion(signed_in):
    """Verify capacity limits suggestion."""
    db.session.add(LocationSpace(store_id=1, product_id=1, location_id=A02, capacity=4)); db.session.commit()
    r = row()
    assert (r['suggested'], r['short'], r['fits']) == (1, 1, 1)
    assert 'Only room for 1 unit' in move(signed_in, 2).get_data(as_text=True) and quantity(1, 1, A02) == 3


def test_two_shelves_share_one_source(signed_in):
    """Verify two shelves share one source."""
    signed_in.post('/locations/save', data={'name': 'Display', 'code': 'D-1', 'place_type': 'display', 'status': 'active'})
    d1 = db.session.scalar(select(Location.id).where(Location.code == 'D-1'))
    signed_in.post('/refills', data={'product_id': 1, 'shelf_id': d1, 'source_id': B04, 'refill_at': 2, 'target': 4})
    rows = {r['destination'].code: r for r in suggestions(1)}
    assert rows['A-02']['suggested'] == 2 and rows['D-1']['suggested'] == 4 and 'also supplies' in rows['D-1']['shared']
    rule = db.session.scalar(select(ShelfRule.id).where(ShelfRule.shelf_id == d1))
    signed_in.post('/refills/move', data={'rule_id': rule, 'source_id': B04, 'quantity': 4, 'token': token()})
    rows = {r['destination'].code: r for r in suggestions(1)}
    assert rows['A-02']['available'] == 1 and rows['A-02']['suggested'] == 1 and rows['A-02']['status'] == 'partial'


def test_rules_never_move_stock_and_stay_unique(signed_in):
    """Verify rules never move stock and stay unique."""
    before = (quantity(1, 1, A02), quantity(1, 1, B04))
    r = signed_in.post('/refills', data={'product_id': 1, 'shelf_id': A02, 'source_id': B04, 'refill_at': 3, 'target': 6},
                       follow_redirects=True)
    text = r.get_data(as_text=True)
    assert 'already had a rule, so it was updated' in text and 'No stock was moved.' in text
    assert 'When oat milk on A-02 reaches 3 units or fewer, suggest refilling to 6 units from B-04.' in text
    assert db.session.query(ShelfRule).count() == 1
    rule = db.session.scalar(select(ShelfRule))
    for bad, msg in [({'refill_at': 6}, 'below the target'), ({'source_id': A02}, 'must be different'),
                     ({'shelf_id': B04, 'source_id': A02}, 'is a backroom')]:
        data = {'rule_id': rule.id, 'product_id': 1, 'shelf_id': A02, 'source_id': B04, 'refill_at': 3, 'target': 6}
        data.update(bad)
        assert msg in signed_in.post('/refills', data=data, follow_redirects=True).get_data(as_text=True)
    signed_in.post(f'/refills/{rule.id}/pause')
    assert db.session.get(ShelfRule, rule.id).paused and suggestions(1) == []
    signed_in.post(f'/refills/{rule.id}/pause')
    signed_in.post(f'/refills/{rule.id}/delete')
    assert db.session.query(ShelfRule).count() == 0 and (quantity(1, 1, A02), quantity(1, 1, B04)) == before
    assert 'Set up your first refill rule.' in signed_in.get('/refills').get_data(as_text=True)


def test_trigger_waits_until_shelf_is_low_enough(signed_in):
    """Verify trigger waits until shelf is low enough."""
    rule = db.session.scalar(select(ShelfRule)); rule.refill_at = 2; db.session.commit()
    assert row()['status'] == 'met'  # 3 on the shelf, refill only at 2 or fewer
    assert 'Your shelves are at their configured targets.' in signed_in.get('/refills').get_data(as_text=True)
    assert 'Oat milk' in signed_in.get('/refills?status=all').get_data(as_text=True)


def test_duplicate_and_stale_confirmations(signed_in):
    """Verify duplicate and stale confirmations."""
    t = token()
    for _ in range(2):
        move(signed_in, 2, token=t)
    assert db.session.query(StockTransfer).count() == 1 and quantity(1, 1, A02) == 5
    signed_in.post('/refills', data={'product_id': 1, 'shelf_id': A02, 'source_id': B04, 'refill_at': 5, 'target': 7})
    r = signed_in.post('/refills/move', data={'rule_id': 1, 'source_id': B04, 'quantity': 1, 'expected_from': 5,
                                              'expected_to': 3, 'token': token(), 'q': 'oat', 'status': 'all'})
    assert r.status_code == 302 and 'review=1' in r.headers['Location'] and 'q=oat' in r.headers['Location']
    assert quantity(1, 1, A02) == 5  # refused: stock changed since the review opened
    r = signed_in.post('/refills/move', data={'rule_id': 1, 'source_id': B04, 'quantity': 1, 'token': token(),
                                              'q': 'oat', 'dest': A02})
    assert 'review' not in r.headers['Location'] and 'q=oat' in r.headers['Location'] and f'dest={A02}' in r.headers['Location']


def test_filters_and_staff(signed_in, client):
    """Verify filters and staff."""
    assert 'No matching refills.' in signed_in.get('/refills?q=zzz').get_data(as_text=True)
    assert 'Move 2 units' in signed_in.get('/refills?q=OAT-001&dest=1&source=2&status=needs').get_data(as_text=True)
    assert 'No matching refills.' in signed_in.get('/refills?status=blocked').get_data(as_text=True)
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    html = client.get('/refills').get_data(as_text=True)
    assert 'Review refill' in html and 'Manage refill rules' not in html and 'Delete rule' not in html
    assert client.post('/refills/1/delete').status_code == 403
    assert 'Stock moved' in move(client, 2).get_data(as_text=True) and quantity(1, 1, A02) == 5
