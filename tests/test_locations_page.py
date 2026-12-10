"""Stock locations page: pick places, search, see quantities and space; add/move stock with capacity checks."""
import re
from app.extensions import db
from sqlalchemy import select
from app.models import Location, LocationSpace, LocationProduct, StockMovement, StockCountRequest
from app.services.inventory import quantity

A02, B04, OTHER_STORE = 1, 2, 3


def token():
    """Generate a unique idempotency token for this test."""
    from uuid import uuid4
    return uuid4().hex


def page(client, query=''):
    """Provide the page fixture for isolated tests."""
    return client.get('/locations' + query).get_data(as_text=True)


def visible_groups(html):
    """Location ids whose group is shown (not hidden) on first render."""
    return [int(i) for i, hidden in re.findall(r'data-loc-group="(\d+)" ?(hidden)?', html) if not hidden]


def test_first_visit_selects_every_location_and_shows_quantities(signed_in):
    """Verify first visit selects every location and shows quantities."""
    html = page(signed_in)
    assert visible_groups(html) == [A02, B04]
    assert 'Search product, barcode, SKU, or location…' in html and 'All locations' in html and 'Clear selection' in html
    assert len(re.findall(r'<article class="stock-card', html)) == 2  # Oat milk listed separately at A-02 and B-04, never merged
    assert '<strong>3</strong> units remaining' in html and '<strong>5</strong> units remaining' in html
    assert 'Capacity not set' in html and "What’s where" not in html  # old duplicate table is gone
    assert f'data-loc-group="{OTHER_STORE}"' not in html  # other store's places never appear


def test_selection_and_search_are_applied_on_the_server(signed_in):
    """Verify selection and search are applied on the server."""
    assert visible_groups(page(signed_in, f'?loc={B04}')) == [B04]
    assert visible_groups(page(signed_in, '?loc=none')) == [] and 'Pick a location' in page(signed_in, '?loc=none')
    html = page(signed_in, f'?loc={A02}&loc={B04}&q=zzz')
    assert html.count('No products here match your search.') == 2
    assert page(signed_in, '?q=oat').count('class="loc-empty muted" hidden>') == 2  # a match keeps the empty note hidden


def test_move_stock_keeps_store_total_and_refuses_more_than_available(signed_in):
    """Verify move stock keeps store total and refuses more than available."""
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': A02,
                                                 'quantity': 2, 'token': token(), 'loc': [A02, B04], 'q': 'Oat milk'})
    assert r.status_code == 302 and 'loc=1&loc=2&q=Oat+milk' in r.headers['Location']
    assert (quantity(1, 1, A02), quantity(1, 1, B04), quantity(1, 1)) == (5, 3, 8)
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': A02,
                                                 'quantity': 4, 'token': token()}, follow_redirects=True)
    assert 'Only 3 units at B-04' in r.get_data(as_text=True) and quantity(1, 1, B04) == 3
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': A02, 'destination_id': A02,
                                                 'quantity': 1, 'token': token()}, follow_redirects=True)
    assert 'two different places' in r.get_data(as_text=True)


def test_add_stock_needs_a_delivery_reference_and_respects_space(signed_in):
    """Verify add stock needs a delivery reference and respects space."""
    r = signed_in.post('/locations/stock', data={'action': 'add', 'product_id': 1, 'destination_id': A02, 'quantity': 2,
                                                 'token': token()}, follow_redirects=True)
    assert 'invoice or delivery number' in r.get_data(as_text=True) and quantity(1, 1, A02) == 3
    signed_in.post('/locations/capacity', data={'location_id': A02, 'slots': '4', 'product_id': 1, 'space': '6'})
    assert db.session.get(Location, A02).capacity_slots == 4
    html = page(signed_in)
    assert '3 of 6 unit spaces occupied · Room for 3 more' in html and '1 of 4 product slots used' in html
    over = {'action': 'add', 'product_id': 1, 'destination_id': A02, 'quantity': 5, 'reason': 'INV-9'}
    r = signed_in.post('/locations/stock', data=dict(over, token=token()), follow_redirects=True)
    assert 'Only room for 3 units there' in r.get_data(as_text=True) and quantity(1, 1, A02) == 3
    r = signed_in.post('/locations/stock', data=dict(over, token=token(), allow_over='yes'), follow_redirects=True)
    assert 'give a reason' in r.get_data(as_text=True) and quantity(1, 1, A02) == 3  # going over needs a reason
    signed_in.post('/locations/stock', data=dict(over, token=token(), allow_over='yes', override_reason='Big delivery'))
    assert db.session.scalar(select(StockMovement.reason).order_by(StockMovement.id.desc())) == 'INV-9 · Over capacity: Big delivery'
    assert quantity(1, 1, A02) == 8 and '<strong>2 over</strong>' in page(signed_in) and '-2 over' not in page(signed_in)


def test_capacity_is_owner_only_and_blank_clears_it(app, client, signed_in):
    """Verify capacity is owner only and blank clears it."""
    signed_in.post('/locations/capacity', data={'location_id': A02, 'slots': '4', 'product_id': 1, 'space': '6'})
    signed_in.post('/locations/capacity', data={'location_id': A02, 'slots': ''})  # slots cleared, product space kept
    assert db.session.get(Location, A02).capacity_slots is None
    assert db.session.query(LocationSpace).count() == 1
    signed_in.post('/locations/capacity', data={'location_id': A02, 'slots': '', 'product_id': 1, 'space': ''})
    assert db.session.query(LocationSpace).count() == 0
    assert signed_in.post('/locations/capacity', data={'location_id': OTHER_STORE, 'slots': '3'}, follow_redirects=True).status_code == 200
    assert db.session.get(Location, OTHER_STORE).capacity_slots is None  # other store's place untouched
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert client.post('/locations/capacity', data={'location_id': A02, 'slots': '9'}).status_code == 403
    html = page(client)
    assert 'Set capacity' not in html and 'Add stock' in html and 'Move stock' in html


def new_location(client, **extra):
    """Create a location with the requested status and storage rules."""
    data = {'name': 'Dairy fridge', 'code': 'f-01', 'place_type': 'fridge', 'status': 'active',
            'description': 'Glass door', 'directions': 'Back wall', 'loc': [A02]}
    data.update(extra)
    return client.post('/locations/save', data=data)


def test_verification_flow_create_assign_receive_move_archive(signed_in):
    """The owner's checklist: create, edit, assign, receive, transfer, check capacity + history, empty it, archive."""
    r = new_location(signed_in)
    fridge = db.session.scalar(select(Location).where(Location.code == 'F-01'))
    assert fridge.kind == 'general' and fridge.place_type == 'fridge' and fridge.status == 'active'
    assert r.status_code == 302 and f'loc={A02}&loc={fridge.id}#loc-{fridge.id}' in r.headers['Location']  # filters kept, new place shown
    new_location(signed_in, location_id=fridge.id, code='F-01', description='Glass door, chilled 4°C')
    assert db.session.get(Location, fridge.id).description == 'Glass door, chilled 4°C'
    signed_in.post('/locations/plan', data={'location_id': fridge.id, 'product_id': 1, 'minimum': '2', 'target': '6',
                                            'space': '8', 'slots': '1'})
    html = page(signed_in)
    assert 'Min 2 · Target 6' in html and 'Dairy fridge' in html and 'How to find it:' in html
    signed_in.post('/locations/stock', data={'action': 'add', 'product_id': 1, 'destination_id': fridge.id,
                                             'quantity': 5, 'reason': 'INV-77', 'token': token()})
    signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': fridge.id,
                                             'destination_id': A02, 'quantity': 2, 'token': token()})
    assert (quantity(1, 1, fridge.id), quantity(1, 1, A02), quantity(1, 1)) == (3, 5, 13)
    assert '3 of 8 unit spaces occupied · Room for 5 more' in page(signed_in)
    hist = signed_in.get(f'/locations/{fridge.id}/history').get_data(as_text=True)
    assert 'INV-77' in hist and 'F-01 → A-02' in hist and 'Undo move' not in hist  # the outgoing leg has no undo
    r = signed_in.post(f'/locations/{fridge.id}/archive', follow_redirects=True)
    assert 'still has stock' in r.get_data(as_text=True) and not db.session.get(Location, fridge.id).archived
    signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': fridge.id,
                                             'destination_id': B04, 'quantity': 3, 'token': token()})
    signed_in.post(f'/locations/{fridge.id}/archive')
    assert db.session.get(Location, fridge.id).archived and quantity(1, 1) == 13  # store total unchanged throughout
    html = page(signed_in)
    assert f'data-loc-group="{fridge.id}"' not in html and 'Archived (1)' in html
    archived = signed_in.get('/locations?show=archived').get_data(as_text=True)
    assert 'Restore' in archived and 'Can’t delete: has stock history' in archived
    r = signed_in.post(f'/locations/{fridge.id}/delete', follow_redirects=True)
    assert 'stays archived' in r.get_data(as_text=True) and db.session.get(Location, fridge.id)
    signed_in.post(f'/locations/{fridge.id}/restore')
    assert not db.session.get(Location, fridge.id).archived


def test_unused_location_can_be_deleted_for_good(signed_in):
    """Verify unused location can be deleted for good."""
    new_location(signed_in, code='TMP-1')
    loc = db.session.scalar(select(Location).where(Location.code == 'TMP-1'))
    signed_in.post('/locations/plan', data={'location_id': loc.id, 'product_id': 1, 'target': '4'})
    r = signed_in.post(f'/locations/{loc.id}/delete', follow_redirects=True)
    assert 'Archive the location before deleting it' in r.get_data(as_text=True)
    signed_in.post(f'/locations/{loc.id}/archive')
    signed_in.post(f'/locations/{loc.id}/delete')
    db.session.expire_all()
    assert db.session.get(Location, loc.id) is None and db.session.query(LocationProduct).count() == 0


def test_location_form_rules(signed_in, client):
    """Verify location form rules."""
    r = new_location(signed_in, code='A-02', follow_redirects=True)
    r = signed_in.get('/locations')  # flash shown on next page
    assert db.session.query(Location).filter_by(store_id=1).count() == 2  # duplicate code refused
    new_location(signed_in, code='P-1', name='Parent')
    parent = db.session.scalar(select(Location).where(Location.code == 'P-1'))
    new_location(signed_in, code='C-1', name='Child', parent_id=parent.id)
    child = db.session.scalar(select(Location).where(Location.code == 'C-1'))
    assert child.parent_id == parent.id
    new_location(signed_in, location_id=parent.id, code='P-1', name='Parent', parent_id=child.id)
    assert db.session.get(Location, parent.id).parent_id is None  # no loops
    r = signed_in.post(f'/locations/{parent.id}/archive', follow_redirects=True)
    assert 'Other locations sit inside it' in r.get_data(as_text=True)
    new_location(signed_in, code='X')  # another store's code is fine here
    assert db.session.scalar(select(Location).where(Location.store_id == 1, Location.code == 'X'))
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert new_location(client, code='S-1').status_code == 403
    assert client.post(f'/locations/{A02}/archive').status_code == 403
    html = page(client)
    assert 'Add location' not in html and 'Print QR label' in html and 'View history' in html and 'Edit details' not in html


def test_stale_stock_is_refused(signed_in):
    """Verify stale stock is refused."""
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': A02,
                                                 'quantity': 1, 'expected_from': '9', 'expected_to': '3', 'token': token()},
                       follow_redirects=True)
    assert 'changed while you were working: it is now 5, not 9' in r.get_data(as_text=True)
    assert (quantity(1, 1, A02), quantity(1, 1, B04)) == (3, 5)


def test_count_and_refill(signed_in, client):
    """Verify count and refill."""
    r = signed_in.post('/locations/stock', data={'action': 'count', 'product_id': 1, 'location_id': A02, 'counted': '3',
                                                 'token': token()}, follow_redirects=True)
    assert 'Count matches' in r.get_data(as_text=True) and db.session.query(StockCountRequest).count() == 0
    r = signed_in.post('/locations/stock', data={'action': 'count', 'product_id': 1, 'location_id': A02, 'counted': '2',
                                                 'token': token()}, follow_redirects=True)
    assert 'Add a short reason' in r.get_data(as_text=True) and quantity(1, 1, A02) == 3
    signed_in.post('/locations/stock', data={'action': 'count', 'product_id': 1, 'location_id': A02, 'counted': '2',
                                             'reason': 'One carton damaged', 'token': token()})
    assert quantity(1, 1, A02) == 2  # owner count applies straight away
    signed_in.post('/locations/plan', data={'location_id': A02, 'product_id': 1, 'target': '6'})
    assert 'Refill to target (4)' in page(signed_in)
    signed_in.post('/locations/stock', data={'action': 'refill', 'product_id': 1, 'location_id': B04, 'destination_id': A02,
                                             'quantity': 4, 'token': token()})
    assert (quantity(1, 1, A02), quantity(1, 1, B04)) == (6, 1) and 'Refill to target' not in page(signed_in)
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    r = client.post('/locations/stock', data={'action': 'count', 'product_id': 1, 'location_id': A02, 'counted': '5',
                                              'reason': 'Recount', 'token': token()}, follow_redirects=True)
    assert 'Count sent to the owner' in r.get_data(as_text=True) and quantity(1, 1, A02) == 6
    assert db.session.scalar(select(StockCountRequest.status).order_by(StockCountRequest.id.desc())) == 'pending'


def test_slots_override_is_owner_only(signed_in, client):
    """Verify slots override is owner only."""
    new_location(signed_in, code='S-2', place_type='shelf')
    shelf = db.session.scalar(select(Location).where(Location.code == 'S-2'))
    signed_in.post('/locations/capacity', data={'location_id': shelf.id, 'slots': '1'})
    signed_in.post('/locations/plan', data={'location_id': shelf.id, 'product_id': 1, 'slots': '2'})
    move = {'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': shelf.id, 'quantity': 1}
    r = signed_in.post('/locations/stock', data=dict(move, token=token()), follow_redirects=True)
    assert 'no free product slot (0 of 1 used; Oat milk needs 2)' in r.get_data(as_text=True)
    signed_in.post('/logout')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    r = client.post('/locations/stock', data=dict(move, token=token(), allow_over='yes', override_reason='please'),
                    follow_redirects=True)
    assert 'ask the owner' in r.get_data(as_text=True) and quantity(1, 1, shelf.id) == 0


def test_undo_move_and_unavailable_blocks_sales(signed_in):
    """Verify undo move and unavailable blocks sales."""
    signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': A02,
                                             'quantity': 2, 'token': token()})
    op = db.session.scalar(select(StockMovement.operation_id).order_by(StockMovement.id.desc()))
    assert 'Undo move' in signed_in.get(f'/locations/{A02}/history').get_data(as_text=True)
    signed_in.post(f'/locations/undo/{op}', data={'token': token(), 'location_id': A02})
    assert (quantity(1, 1, A02), quantity(1, 1, B04)) == (3, 5)
    r = signed_in.post(f'/locations/undo/{op}', data={'token': token(), 'location_id': A02}, follow_redirects=True)
    assert 'already undone' in r.get_data(as_text=True) and quantity(1, 1, A02) == 3
    loc = db.session.get(Location, A02)
    new_location(signed_in, location_id=A02, name=loc.name, code='A-02', place_type='shelf', status='unavailable')
    assert 'Unavailable · no sales from here' in page(signed_in)
    from app.models import User
    from app.services.inventory import execute
    from app.services.common import DomainError
    import pytest
    with pytest.raises(DomainError, match='marked unavailable'):
        execute(db.session.get(User, 1), 'sale', {'product_id': 1, 'quantity': 1, 'location_id': A02}, token())
    assert quantity(1, 1, A02) == 3


def test_location_qr_label_and_scan(signed_in):
    """Verify location qr label and scan."""
    assert 'Print a location label' in signed_in.get(f'/locations/{A02}/label').get_data(as_text=True)
    assert signed_in.get(f'/locations/{A02}/qr.png').mimetype == 'image/png'
    r = signed_in.post('/scan?mode=lookup', data={'code': f'stocksense:v1:location:{A02}'})
    assert r.status_code == 302 and f'/locations?loc={A02}#loc-{A02}' in r.headers['Location']
    r = signed_in.post('/scan?mode=lookup', data={'code': f'stocksense:v1:location:{OTHER_STORE}'}, follow_redirects=True)
    assert r.request.path != '/locations'  # another store's place is never opened


def test_storage_suitability_is_flagged(signed_in):
    """Verify storage suitability is flagged."""
    from app.models import Product
    db.session.get(Product, 1).storage = 'chilled'; db.session.commit()
    html = page(signed_in)
    assert 'Needs chilled storage; A-02 is a shelf.' in html and 'Needs chilled storage; B-04 is a backroom.' in html
    new_location(signed_in, code='F-2', place_type='fridge')
    fridge = db.session.scalar(select(Location).where(Location.code == 'F-2'))
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': B04, 'destination_id': fridge.id,
                                                 'quantity': 1, 'token': token()}, follow_redirects=True)
    assert 'Check where Oat milk is kept' not in r.get_data(as_text=True) and quantity(1, 1, fridge.id) == 1
    r = signed_in.post('/locations/stock', data={'action': 'move', 'product_id': 1, 'location_id': fridge.id, 'destination_id': A02,
                                                 'quantity': 1, 'token': token()}, follow_redirects=True)
    assert 'Check where Oat milk is kept: Needs chilled storage; A-02 is a shelf.' in r.get_data(as_text=True)
