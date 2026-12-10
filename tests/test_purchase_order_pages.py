"""Purchase order page behavior with isolated stock and order records."""
from uuid import uuid4
import re
from app.extensions import db
from app.models import PurchaseOrder, Product
from app.services.inventory import quantity
from app.services.orders import stage


def store_today():
    """Today in the store's time zone (CI runs in UTC, which can already be tomorrow)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('America/Chicago')).date()


def login(client, who='owner'):
    """Authenticate the browser or test client as the chosen user."""
    return client.post('/login', data={'email':f'{who}@test.test','password':'test-password'})


def create_manual(client):
    """Create a manual purchase-order draft through HTTP."""
    response=client.post('/orders/new',data={'supplier_id':'1','product_id':'1','destination_id':'2','quantity':'7'})
    assert response.status_code==302
    return int(response.location.rstrip('/').split('/')[-1])


def test_manual_review_latest_edit_export_and_receipt(app, client):
    """Verify manual review latest edit export and receipt."""
    login(client)
    initial=quantity(1,1,2)
    oid=create_manual(client)
    order=db.session.get(PurchaseOrder,oid)
    item=order.items[0]
    page=client.get(f'/orders/{oid}').get_data(as_text=True)
    assert 'Purchase order #0001' in page and 'You are ordering 7 units. The current recommendation is' in page
    from app.services.order_activity import version
    rev=version(order)
    edit={'action':'review','revision':rev,f'qty_{item.id}':'4',f'dest_{item.id}':'2',f'cost_{item.id}':'4.25',
          'shipping':'2.00','internal_notes':'TOP SECRET INTERNAL','supplier_notes':'Ring bell',
          'reason_choice':'Planned demand'}
    reviewed=client.post(f'/orders/{oid}',data=edit,follow_redirects=True)
    assert reviewed.status_code==200
    assert b'Review before approval' in reviewed.data and b'$19.00' in reviewed.data
    assert quantity(1,1,2)==initial
    signed=re.search(r'name="review_token" value="([^"]+)"', reviewed.get_data(as_text=True)).group(1)
    revision=re.search(r'name="revision" value="([^"]+)"', reviewed.get_data(as_text=True)).group(1)
    approved=client.post(f'/orders/{oid}',data={'action':'approve','review_token':signed,'revision':revision},follow_redirects=True)
    assert b'Approved internally' in approved.data
    db.session.expire_all()
    order=db.session.get(PurchaseOrder,oid)
    assert order.items[0].quantity==4 and order.items[0].cost_cents==425 and stage(order)=='Awaiting sending'
    assert quantity(1,1,2)==initial
    csv=client.get(f'/orders/{oid}/export.csv').get_data(as_text=True)
    pdf=client.get(f'/orders/{oid}/purchase-order.pdf').data
    assert 'TOP SECRET INTERNAL' not in csv and b'TOP SECRET INTERNAL' not in pdf
    assert 'Ring bell' in csv and pdf.startswith(b'%PDF')
    assert '4.25' in csv and '19.00' in csv
    # Catalog cost changes never alter the approved price snapshot.
    db.session.get(Product,1).cost_cents=999;db.session.commit()
    assert db.session.get(PurchaseOrder,oid).items[0].cost_cents==425
    token=uuid4().hex
    received=client.post(f'/orders/{oid}',data={'action':'receive','confirm':'yes',f'recv_{item.id}':'2','token':token},follow_redirects=True)
    assert b'2 still expected' in received.data and quantity(1,1,2)==initial+2
    client.post(f'/orders/{oid}',data={'action':'receive','confirm':'yes',f'recv_{item.id}':'2','token':token})
    assert quantity(1,1,2)==initial+2
    order=db.session.get(PurchaseOrder,oid)
    client.post(f'/orders/{oid}',data={'action':'cancel','reason':'Supplier cannot fill', 'revision':version(order)})
    db.session.expire_all()
    assert quantity(1,1,2)==initial+2
    assert order.items[0].cancelled_quantity==2


def test_stale_approval_and_staff_scope(app,client):
    """Verify stale approval and staff scope."""
    login(client)
    oid=create_manual(client)
    order=db.session.get(PurchaseOrder,oid)
    item=order.items[0]
    from app.services.order_activity import version
    rev=version(order)
    data={'action':'review','revision':rev,f'qty_{item.id}':'7',f'dest_{item.id}':'2',f'cost_{item.id}':'3.50','reason_choice':'Planned demand'}
    page=client.post(f'/orders/{oid}',data=data,follow_redirects=True).get_data(as_text=True)
    signed=re.search(r'name="review_token" value="([^"]+)"', page).group(1)
    rev=version(order)
    client.post(f'/orders/{oid}',data={'action':'edit','revision':rev,f'qty_{item.id}':'5',f'dest_{item.id}':'2',f'cost_{item.id}':'3.50'})
    stale=client.post(f'/orders/{oid}',data={'action':'approve','review_token':signed},follow_redirects=True)
    assert b'changed in another session' in stale.data
    assert order.status=='draft'
    client.post('/logout')
    login(client,'staff')
    assert client.post(f'/orders/{oid}',data={'action':'edit','revision':version(order)}).status_code==403
    assert client.post('/orders/new',data={'supplier_id':1,'product_id':1,'destination_id':2,'quantity':1}).status_code==403


def test_add_remove_duplicate_and_mark_ordered(app,client):
    """Verify add remove duplicate and mark ordered."""
    from app.models import Product
    login(client)
    second=Product(store_id=1,supplier_id=1,sku='TEA-002',name='Tea',cost_cents=100,price_cents=200)
    db.session.add(second);db.session.commit()
    initial=quantity(1,1,2)
    oid=create_manual(client)
    order=db.session.get(PurchaseOrder,oid)
    from app.services.order_activity import version
    item=order.items[0]
    added=client.post(f'/orders/{oid}',data={'action':'add','revision':version(order),
        f'qty_{item.id}':'7',f'dest_{item.id}':'2',f'cost_{item.id}':'3.50',
        'add_product':str(second.id),'add_quantity':'2','add_destination':'2'},follow_redirects=True)
    assert added.status_code==200 and len(order.items)==2
    second_line=next(i for i in order.items if i.product_id==second.id)
    removed=client.post(f'/orders/{oid}',data={'action':'edit','remove':str(second_line.id),'revision':version(order),
        f'qty_{item.id}':'7',f'dest_{item.id}':'2',f'cost_{item.id}':'3.50'},follow_redirects=True)
    assert removed.status_code==200 and len(order.items)==1
    assert quantity(1,1,2)==initial
    from app.services.orders import change_order
    from app.models import User
    owner=db.session.get(User,1)
    change_order(owner,oid,'approve',override_reason='Planned demand')
    assert quantity(1,1,2)==initial
    order=db.session.get(PurchaseOrder,oid)
    page=client.get(f'/orders/{oid}').get_data(as_text=True)
    assert 'Open email draft' in page and order.sent_at is None
    posted=client.post(f'/orders/{oid}',data={'action':'sent','revision':version(order),'channel':'Phone',
        'ordered_on':store_today().isoformat()},follow_redirects=True)
    assert posted.status_code==200 and stage(order)=='Ordered'
    assert quantity(1,1,2)==initial
    client.post(f'/orders/{oid}',data={'action':'duplicate','revision':version(order)})
    # Duplication is reserved for closed orders.
    assert db.session.query(PurchaseOrder).count()==1
