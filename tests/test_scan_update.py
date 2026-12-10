"""Scanner workflows against isolated migrated databases; each test begins at 3 + 5 cartons."""
import html
import re
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.extensions import db
from app.models import (Product, StockBalance, Sale, StockMovement, StockTransfer, Operation, Location,
                        LocationSpace, PurchaseOrder, PurchaseOrderItem, User)
from app.services.inventory import execute, quantity, reconciliation
from app.services.scan import resolve
from app.services.scan_update import read_review


@pytest.fixture(autouse=True)
def cartons(product):
    """Create carton products and stock for scan tests."""
    product.unit='carton';product.barcode='012345678905';db.session.commit()


def balances():
    """Return current balances before and after this scan test."""
    return quantity(1,1,1),quantity(1,1,2)


def review(client,kind,qty=1,location=1,**extra):
    """Request a signed scan preview without changing stock."""
    return client.post('/scan/review',data=dict(action=kind,product_id=1,quantity=qty,location_id=location,**extra))


def signature(response):
    """Extract the review signature from the preview page."""
    return html.unescape(re.search(r'name="review" value="([^"]+)"',response.get_data(as_text=True)).group(1))


def confirm(client,response,**kwargs):
    """Commit the signed scan update in this test."""
    return client.post('/scan/confirm',data={'review':signature(response)},**kwargs)


def count(model):
    """Count stock movements matching this test’s scope."""
    return db.session.scalar(select(func.count(model.id)).where(model.store_id==1))


@pytest.mark.parametrize('code',['OAT-001','012345678905','0012345678905'])
def test_identification_does_not_write(signed_in,code):
    """Verify identification does not write."""
    before=count(Operation)
    result=signed_in.post('/scan',data={'code':code})
    assert result.status_code==302 and 'product_id=1' in result.location
    page=signed_in.get(result.location).get_data(as_text=True)
    assert 'Oat milk' in page and '3 cartons' in page and '5 cartons' in page
    assert all(f'>{label}</a>' in page for label in ('Sell','Receive','Move','Waste'))
    assert balances()==(3,5) and count(Operation)==before


def test_name_search_requires_selection_and_codes_never_guess(signed_in,product):
    """Verify name search requires selection and codes never guess."""
    p=Product(store_id=1,supplier_id=product.supplier_id,sku='OAT-2',name='Oat milk unsweetened',barcode='0012345678905')
    db.session.add(p);db.session.commit()
    result=signed_in.post('/scan',data={'code':'Oat milk'})
    assert result.status_code==200 and b'Choose the correct product' in result.data
    assert b'Oat milk unsweetened' in result.data
    assert resolve(1,'012345678905').id==1  # exact code wins over another item's padded GTIN
    p.barcode='00099';db.session.commit()
    assert b'Product not found' in signed_in.post('/scan',data={'code':'99'}).data
    assert f'product_id={p.id}' in signed_in.post('/scan',data={'code':'00099'}).location
    p.sku='012345678905';db.session.commit()
    assert b'Choose the correct product' in signed_in.post('/scan',data={'code':'012345678905'}).data


@pytest.mark.parametrize('code',['https://example.com/evil','stocksense:v2:product:bad','stocksense:v1:product:xyz','9999999999999'])
def test_unknown_or_unsafe_code_never_redirects_or_creates_stock(signed_in,code):
    """Verify unknown or unsafe code never redirects or creates stock."""
    before=count(Operation),count(Product)
    result=signed_in.post('/scan',data={'code':code})
    assert result.status_code==200 and b'Product not found' in result.data
    assert b'Try again' in result.data and b'Add product' in result.data
    assert (count(Operation),count(Product))==before and balances()==(3,5)


def test_valid_product_qr_and_unknown_prefill(signed_in,product):
    """Verify valid product qr and unknown prefill."""
    assert 'product_id=1' in signed_in.post('/scan',data={'code':product.qr_payload}).location
    page=signed_in.post('/scan',data={'code':'0000123456'}).get_data(as_text=True)
    assert 'barcode=0000123456' in page
    add=signed_in.get('/products/new?barcode=0000123456').get_data(as_text=True)
    assert 'value="0000123456"' in add and 'name="opening_quantity"' in add
    assert balances()==(3,5)


@pytest.mark.parametrize('kind,qty,location,extra,expected,sales,movements',[
    ('sale',2,1,{},(1,5),1,1),('receipt',4,2,{'reason':'Supplier delivery 42'},(3,9),0,1),
    ('transfer',2,2,{'destination_id':1},(5,3),0,2),('waste',1,1,{'waste_reason':'Damaged'},(2,5),0,1)])
def test_review_confirm_persisted_atomic_records(signed_in,owner,kind,qty,location,extra,expected,sales,movements):
    """Verify review confirm persisted atomic records."""
    initial=count(StockMovement)
    response=review(signed_in,kind,qty,location,**extra)
    assert response.status_code==200 and balances()==(3,5)
    decoded=read_review(owner,signature(response))
    assert decoded['changes'][0]['before'] in (3,5)
    result=confirm(signed_in,response)
    assert result.status_code==303
    assert balances()==expected and count(Sale)==sales and count(StockMovement)==initial+movements
    op=db.session.scalar(select(Operation).where(Operation.token==decoded['token']))
    rows=db.session.scalars(select(StockMovement).where(StockMovement.operation_id==op.id)).all()
    assert len(rows)==movements and all(m.actor_id==owner.id for m in rows)
    if kind=='transfer':
        assert sum(m.delta for m in rows)==0 and count(StockTransfer)==1
    assert reconciliation(1)==[]
    done=signed_in.get(result.location)
    assert b'Update recorded' in done.data and b'Scan next product' in done.data and b'View transaction' in done.data
    assert signed_in.get(result.location).status_code==200 and balances()==expected


@pytest.mark.parametrize('qty',['0','-1','1.5','NaN','abc','1000000001'])
def test_invalid_quantities_rejected_server_side(signed_in,qty):
    """Verify invalid quantities rejected server side."""
    assert review(signed_in,'sale',qty).status_code==400
    assert balances()==(3,5) and count(Sale)==0


def test_invalid_stock_same_location_missing_waste_reason_and_cancel(signed_in):
    """Verify invalid stock same location missing waste reason and cancel."""
    assert review(signed_in,'sale',4).status_code==400
    assert review(signed_in,'transfer',1,1,destination_id=1).status_code==400
    assert review(signed_in,'waste',1).status_code==400
    assert review(signed_in,'receipt',1).status_code==400
    good=review(signed_in,'transfer',2,2,destination_id=1)
    assert good.status_code==200
    assert signed_in.get('/scan?product_id=1').status_code==200  # Cancel link is read-only.
    assert balances()==(3,5) and count(Sale)==0


def test_duplicate_confirmation_and_status_after_lost_response(signed_in,owner):
    """Verify duplicate confirmation and status after lost response."""
    response=review(signed_in,'sale',2)
    token=read_review(owner,signature(response))['token']
    assert signed_in.get('/scan/status/'+token,headers={'Accept':'application/json'}).json['recorded'] is False
    first=confirm(signed_in,response)
    second=confirm(signed_in,response)
    assert first.location==second.location and balances()==(1,5) and count(Sale)==1
    status=signed_in.get('/scan/status/'+token,headers={'Accept':'application/json'}).json
    assert status['recorded'] is True and str(status['url']).startswith('/scan/transactions/')


def test_stale_versions_require_review_even_when_quantity_is_unchanged(signed_in,owner):
    """Verify stale versions require review even when quantity is unchanged."""
    response=review(signed_in,'sale',2)
    execute(owner,'transfer',{'product_id':1,'quantity':1,'location_id':1,'destination_id':2},uuid4().hex)
    execute(owner,'transfer',{'product_id':1,'quantity':1,'location_id':2,'destination_id':1},uuid4().hex)
    result=confirm(signed_in,response,headers={'Accept':'application/json'})
    assert result.status_code==409 and count(Sale)==0 and balances()==(3,5)
    refreshed=signed_in.get(result.json['url'])
    assert b'Stock changed' in refreshed.data
    assert confirm(signed_in,refreshed).status_code==303 and balances()==(1,5)


def test_concurrent_change_insufficient_stock_preserves_values(signed_in,owner):
    """Verify concurrent change insufficient stock preserves values."""
    response=review(signed_in,'sale',3)
    execute(owner,'sale',{'product_id':1,'quantity':1,'location_id':1},uuid4().hex)
    result=confirm(signed_in,response,headers={'Accept':'application/json'})
    assert result.status_code==409 and balances()==(2,5)
    page=signed_in.get(result.json['url'])
    assert page.status_code==400 and b'value="3"' in page.data and b'Only 2' in page.data
    assert count(Sale)==1


def test_server_rechecks_capacity_storage_and_location_status(signed_in,product):
    """Verify server rechecks capacity storage and location status."""
    response=review(signed_in,'receipt',4,2,reason='Delivery')
    db.session.add(LocationSpace(store_id=1,product_id=1,location_id=2,capacity=6));db.session.commit()
    assert confirm(signed_in,response,headers={'Accept':'application/json'}).status_code==409
    assert balances()==(3,5)
    assert review(signed_in,'receipt',4,2,reason='Delivery').status_code==400
    product.storage='frozen';db.session.commit()
    assert review(signed_in,'transfer',1,2,destination_id=1).status_code==400
    product.storage=None;db.session.get(Location,1).status='unavailable';db.session.commit()
    assert review(signed_in,'sale',1).status_code==400
    db.session.get(Location,1).archived=True;db.session.commit()
    assert review(signed_in,'waste',1,waste_reason='Expired').status_code==400


def test_tampering_cross_store_and_different_actor_rejected(signed_in,client,owner):
    """Verify tampering cross store and different actor rejected."""
    response=review(signed_in,'sale',2)
    signed=signature(response)
    assert client.post('/scan/confirm',data={'review':signed+'tamper'},headers={'Accept':'application/json'}).status_code==409
    assert review(signed_in,'sale',1,3).status_code==400
    signed_in.post('/logout');client.post('/login',data={'email':'staff@test.test','password':'test-password'})
    assert client.post('/scan/confirm',data={'review':signed},headers={'Accept':'application/json'}).status_code==409
    assert balances()==(3,5)
    staff_review=review(client,'waste',1,waste_reason='Expired')
    staff=db.session.scalar(select(User).where(User.email=='staff@test.test'))
    assert read_review(staff,signature(staff_review))['cost'] is None
    assert b'Current catalog cost' not in staff_review.data
    assert confirm(client,staff_review).status_code==303


def test_order_receiving_uses_existing_workflow_once(signed_in,owner):
    """Verify order receiving uses existing workflow once."""
    order=PurchaseOrder(store_id=1,supplier_id=1,created_by=owner.id,status='approved')
    db.session.add(order);db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1,order_id=order.id,product_id=1,destination_id=2,quantity=4,cost_cents=350));db.session.commit()
    response=signed_in.post('/scan/review',data={'action':'receipt','product_id':1,'receiving':'order','purchase_order_id':order.id})
    assert response.status_code==302 and response.location.endswith('/orders/'+str(order.id))
    assert balances()==(3,5)
    result=execute(owner,'order_receipt',{'order_id':order.id},'scanner_order_test_001')
    assert execute(owner,'order_receipt',{'order_id':order.id},'scanner_order_test_001')['duplicate']
    assert balances()==(3,9) and count(Sale)==0
    assert db.session.get(PurchaseOrder,order.id).status=='received'
    assert len(db.session.scalars(select(StockMovement).where(StockMovement.operation_id==result['operation_id'])).all())==1


def test_simultaneous_confirms_share_one_operation(app,signed_in,owner):
    """Verify simultaneous confirms share one operation."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.services.scan_update import confirm_review
    signed=signature(review(signed_in,'sale',2));actor_id=owner.id
    barrier=Barrier(2)
    def submit():
        """Submit a test form while simulating a lost response."""
        with app.app_context():
            actor=db.session.get(User,actor_id)
            barrier.wait(timeout=5)
            return confirm_review(actor,signed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:submit(),range(2)))
    db.session.expire_all()
    assert {r['operation_id'] for r in results} and len({r['operation_id'] for r in results})==1
    assert sorted(r['duplicate'] for r in results)==[False,True]
    assert balances()==(1,5) and count(Sale)==1 and reconciliation(1)==[]


def test_other_location_change_refreshes_reviewed_total(signed_in,owner):
    """Verify other location change refreshes reviewed total."""
    response=review(signed_in,'receipt',1,2,reason='Delivery')
    execute(owner,'sale',{'product_id':1,'quantity':1,'location_id':1},uuid4().hex)
    result=confirm(signed_in,response,headers={'Accept':'application/json'})
    assert result.status_code==409 and balances()==(2,5)
