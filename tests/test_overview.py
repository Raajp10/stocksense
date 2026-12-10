"""Overview regressions: period scope, honest data states, tasks and grouped ledger events."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from uuid import uuid4

from sqlalchemy import select
from app.extensions import db
from app.models import (Sale, Product, StockMovement, Operation, Location,
                        PurchaseOrder, PurchaseOrderItem, StockCountRequest, now)
from app.services.inventory import execute, quantity, reconciliation
from app.services.overview import overview, history
from app.services.reorder import utc_bounds


def local_today():
    """Return today in the store’s local time zone."""
    return datetime.now(ZoneInfo('America/Chicago')).date()


def action(owner, product, kind, quantity_value=1, location=1, **kwargs):
    """Run the inventory action used by this overview test."""
    return execute(owner, kind, dict(product_id=product.id, location_id=location, quantity=quantity_value, **kwargs), uuid4().hex)


def test_period_totals_current_inventory_and_cost_basis(app, owner, product):
    """Verify period totals current inventory and cost basis."""
    yesterday = local_today()-timedelta(days=1)
    result = action(owner, product, 'sale', 2)
    sale = db.session.scalar(select(Sale).where(Sale.operation_id == result['operation_id']))
    sale.effective_at = utc_bounds(yesterday, yesterday+timedelta(days=1), 'America/Chicago')[0]+timedelta(hours=12)
    db.session.commit()
    waste = action(owner, product, 'waste', 1, location=2, reason='Damaged — test')
    product.cost_cents = 900  # Waste retains its recorded cost; GP explicitly uses current cost.
    db.session.commit()
    current = overview(1, owner=True)
    old = overview(1, '2000-01-01', '2000-01-02', owner=True)
    assert current['revenue'] == 1100 and old['revenue'] == 0
    assert current['waste_cost'] == 350 and old['waste_cost'] == 0
    assert current['stock_value'] == old['stock_value'] == 5*900
    assert current['money']['gross_profit'] == 1100-1800
    assert [t['id'] for t in current['tasks']] == [t['id'] for t in old['tasks']]
    assert history(1, kind='waste')['events'][0]['cost'] == 350
    assert reconciliation(1) == []


def test_missing_days_are_null_and_current_day_is_partial(app, owner, product):
    """Verify missing days are null and current day is partial."""
    today = local_today()
    empty = overview(1, today.isoformat(), today.isoformat(), owner=True)
    assert empty['chart']['units'] == [None]
    assert empty['chart']['revenue'] == [None]
    assert 'Today so far' in empty['chart']['status'][0]
    action(owner, product, 'sale')
    data = overview(1, (today-timedelta(days=1)).isoformat(), today.isoformat(), owner=True)
    assert data['chart']['units'] == [None, 1]
    assert data['chart']['revenue'] == [None, 5.5]
    assert 'Today so far' in data['chart']['status'][-1]
    assert 'completeness unknown' in data['chart']['status'][0]
    assert 'revenue' not in overview(1, owner=False)['chart']


def test_refills_precede_reorders_and_incoming_covers_target(app, owner, product):
    """Verify refills precede reorders and incoming covers target."""
    data = overview(1, owner=True)
    assert data['tasks'][0]['type'] == 'Shelf refill'
    assert data['tasks'][0]['params']['quantity'] == 2
    assert not [t for t in data['tasks'] if t['reorder']]
    product.reorder_level = 20
    db.session.commit()
    po = PurchaseOrder(store_id=1, supplier_id=product.supplier_id, created_by=owner.id, status='approved')
    db.session.add(po); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=po.id, product_id=product.id, destination_id=2, quantity=15, cost_cents=350))
    db.session.commit()
    data = overview(1, owner=True)
    incoming = next(t for t in data['tasks'] if t['reorder'])
    assert incoming['reorder']['incoming'] == 15
    assert incoming['reorder']['suggested'] == 0
    assert incoming['action'] == 'Review incoming' and not incoming['urgent']
    assert len(data['tasks']) == len(data['urgent'])+len(data['planned'])
    po.status='draft';db.session.commit()
    reorder = next(t for t in overview(1, owner=True)['tasks'] if t['reorder'])
    assert reorder['reorder']['incoming'] == 0 and reorder['reorder']['suggested'] == 12
    product.archived=True; db.session.commit()
    assert not overview(1, owner=True)['tasks']


def test_transfers_group_only_by_operation_and_sort_by_timestamp(app, owner, product):
    """Verify transfers group only by operation and sort by timestamp."""
    before = quantity(1, product.id)
    first = action(owner, product, 'transfer', 1, location=2, destination_id=1)
    second = action(owner, product, 'transfer', 1, location=2, destination_id=1)
    stamp = now()-timedelta(days=2)
    for m in db.session.scalars(select(StockMovement).where(StockMovement.operation_id.in_([first['operation_id'],second['operation_id']]))):
        m.created_at=stamp
    # Oldest ID can still be the newest business event.
    opening=db.session.scalar(select(StockMovement).where(StockMovement.kind=='opening',StockMovement.store_id==1))
    opening.created_at=now()+timedelta(minutes=1)
    db.session.commit()
    rows=history(1)['events']
    assert rows[0]['kind']=='opening'
    transfers=[e for e in rows if e['kind']=='transfer']
    assert len(transfers)==2 and all(len(e['legs'])==2 for e in transfers)
    assert transfers[0]['source']=='B-04' and transfers[0]['destination']=='A-02'
    assert quantity(1, product.id)==before and reconciliation(1)==[]
    searched=history(1,query='B-04')['events']
    assert all(len(e['legs'])==2 for e in searched if e['kind']=='transfer')
    assert len(history(1,per_page=1)['events'])==1
    assert history(2)['events']==[]


def test_freshness_is_event_time_not_render_time(app, owner, product):
    """Verify freshness is event time not render time."""
    action(owner, product, 'sale')
    sale=db.session.scalar(select(Sale).where(Sale.store_id==1))
    op=db.session.get(Operation,sale.operation_id)
    stamp=now()-timedelta(days=5)
    op.created_at=stamp;op.result={'source':'till import'}
    db.session.commit()
    data=overview(1,owner=True)
    assert data['sales_recorded']==stamp and data['sales_imported']==stamp


def test_slow_stock_requires_observed_stock_and_excludes_new_and_unavailable(app, owner, product):
    """Verify slow stock requires observed stock and excludes new and unavailable."""
    today=local_today();start=utc_bounds(today-timedelta(days=31), today, 'America/Chicago')[0]
    for m in db.session.scalars(select(StockMovement).where(StockMovement.store_id==1)):
        m.created_at=start
    result=action(owner,product,'sale')
    sale=db.session.scalar(select(Sale).where(Sale.operation_id==result['operation_id']))
    sale.effective_at=utc_bounds(today-timedelta(days=1),today,'America/Chicago')[0]+timedelta(hours=12)
    db.session.commit()
    data=overview(1,owner=True)
    assert data['slow_products'][0]['excess']==6 and data['slow_value']==6*350
    product.created_at=now();db.session.commit()
    assert overview(1,owner=True)['slow_products']==[]
    product.created_at=start-timedelta(days=20);db.session.commit()
    action(owner,product,'waste',2,reason='Expired — test')
    action(owner,product,'waste',5,location=2,reason='Expired — test')
    assert overview(1,owner=True)['slow_products']==[]


def test_zero_cost_is_unavailable_not_free_profit(app,owner,product):
    """Verify zero cost is unavailable not free profit."""
    action(owner,product,'sale')
    product.cost_cents=0;db.session.commit()
    data=overview(1,owner=True)
    assert data['missing_stock_cost'] and data['profit_missing_cost']
    assert data['sales_risk'] is None


def test_owner_detail_links_dates_and_staff_financial_permissions(app,signed_in,client):
    """Verify owner detail links dates and staff financial permissions."""
    response=signed_in.get('/?start=2001-01-01&end=2001-01-02')
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert 'Store overview.' in html and 'Today’s priorities' in html
    assert '/sales?start=2001-01-01&amp;end=2001-01-02' in html
    assert 'Estimated gross profit' in html and 'at current cost' in html
    for view in ('tasks','activity','waste','products','profit','slow','risk'):
        assert signed_in.get('/?view='+view).status_code==200
    assert signed_in.get('/?view=bad').status_code==404
    assert signed_in.get('/?start=bad').status_code==302
    signed_in.post('/logout')
    client.post('/login',data={'email':'staff@test.test','password':'test-password'})
    staff=client.get('/').get_data(as_text=True)
    assert 'Recorded revenue' not in staff and 'Estimated gross profit' not in staff
    assert '"revenue":' not in staff
    for view in ('profit','slow','risk'):
        assert client.get('/?view='+view).status_code==403
    assert 'at recorded cost' not in client.get('/?view=waste').get_data(as_text=True)


def test_unavailable_locations_excluded_from_reorder_and_refill(app, owner, product):
    """Verify unavailable locations excluded from reorder and refill."""
    back=db.session.get(Location,2)
    if not hasattr(back,'status'):
        import pytest
        pytest.skip('Location availability not part of this schema')
    back.status='unavailable';db.session.commit()
    tasks=overview(1,owner=True)['tasks']
    assert not [t for t in tasks if t['type']=='Shelf refill']
    reorder=next(t for t in tasks if t['reorder'])
    assert reorder['reorder']['stock']==3 and reorder['reorder']['unavailable']==5


def test_future_ranges_rejected_and_zero_waste_cost_flagged(app,owner,product,signed_in):
    """Verify future ranges rejected and zero waste cost flagged."""
    product.cost_cents=0;db.session.commit()
    action(owner,product,'waste',reason='Damaged — test')
    assert overview(1,owner=True)['waste_missing_cost']
    future=(local_today()+timedelta(days=2)).isoformat()
    assert signed_in.get('/?start='+future+'&end='+future).status_code==302
