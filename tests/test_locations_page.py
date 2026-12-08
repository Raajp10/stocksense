"""Stock locations page: pick places, search, see quantities and space; add/move stock with capacity checks."""
import re
from app.extensions import db
from app.models import Location, LocationSpace
from app.services.inventory import quantity

A02, B04, OTHER_STORE = 1, 2, 3


def token():
    from uuid import uuid4
    return uuid4().hex


def page(client, query=''):
    return client.get('/locations' + query).get_data(as_text=True)


def visible_groups(html):
    """Location ids whose group is shown (not hidden) on first render."""
    return [int(i) for i, hidden in re.findall(r'data-loc-group="(\d+)" ?(hidden)?', html) if not hidden]


def test_first_visit_selects_every_location_and_shows_quantities(signed_in):
    html = page(signed_in)
    assert visible_groups(html) == [A02, B04]
    assert 'Search product, barcode, SKU, or location…' in html and 'All locations' in html and 'Clear selection' in html
    assert len(re.findall(r'<article class="stock-card', html)) == 2  # Oat milk listed separately at A-02 and B-04, never merged
    assert '<strong>3</strong> units remaining' in html and '<strong>5</strong> units remaining' in html
    assert 'Capacity not set' in html and "What’s where" not in html  # old duplicate table is gone
    assert f'data-loc-group="{OTHER_STORE}"' not in html  # other store's places never appear


def test_selection_and_search_are_applied_on_the_server(signed_in):
    assert visible_groups(page(signed_in, f'?loc={B04}')) == [B04]
    assert visible_groups(page(signed_in, '?loc=none')) == [] and 'Pick a location' in page(signed_in, '?loc=none')
    html = page(signed_in, f'?loc={A02}&loc={B04}&q=zzz')
    assert html.count('No products here match your search.') == 2
    assert page(signed_in, '?q=oat').count('class="loc-empty muted" hidden>') == 2  # a match keeps the empty note hidden


def test_move_stock_keeps_store_total_and_refuses_more_than_available(signed_in):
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
    signed_in.post('/locations/stock', data=dict(over, token=token(), allow_over='yes'))
    assert quantity(1, 1, A02) == 8 and '<strong>2 over</strong>' in page(signed_in) and '-2 over' not in page(signed_in)


def test_capacity_is_owner_only_and_blank_clears_it(app, client, signed_in):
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
