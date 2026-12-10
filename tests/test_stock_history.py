from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from app.extensions import db
from app.models import StockMovement, Store, Product
from app.services.ask import answer, local_plan, date_range


def test_missing_spaces_and_period():
    """Verify missing spaces and period."""
    plan=local_plan('showlowstock fromlast20days',today=date(2026,12,7))
    assert plan['tool']=='low_stock'
    assert date_range(plan,date(2026,12,7))==(date(2026,11,18),date(2026,12,7))


def test_greeting_without_model(app,owner,monkeypatch):
    """Verify greeting without model."""
    monkeypatch.setattr('app.services.rag.grounded_selection',lambda *a: (_ for _ in ()).throw(AssertionError()))
    assert answer(owner,'hi')['title'].startswith('Hello!')


def test_historical_low_stock_reverses_future_changes(app,owner):
    """Verify historical low stock reverses future changes."""
    store=db.session.get(Store,owner.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    moves=db.session.scalars(select(StockMovement).where(StockMovement.store_id==owner.store_id,StockMovement.product_id==1).order_by(StockMovement.id)).all()
    assert moves
    # Existing 8-unit balance: move its ledger origin back, use a 10-unit threshold.
    for m in moves: m.created_at=datetime.combine(today-timedelta(days=25),datetime.min.time())
    db.session.get(Product,1).reorder_level=10
    db.session.commit()
    before=db.session.scalar(select(func.count()).select_from(StockMovement))
    result=answer(owner,'showlowstock fromlast20days')
    row=next(r for r in result['rows'] if r[1]=='OAT-001')
    assert row[2]=='20' and row[3]=='8'
    assert 'current configured reorder levels' in ' '.join(result['notes'])
    assert db.session.scalar(select(func.count()).select_from(StockMovement))==before
    history=answer(owner,'show stock history last 20 days')
    assert history['engine']=='Inventory ledger'


def test_history_reverses_later_delivery_and_preserves_followup(app,owner):
    """Verify history reverses later delivery and preserves followup."""
    from app.services.inventory import execute
    store=db.session.get(Store,owner.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    # Ledger began before the requested window, then stock was replenished today.
    for m in db.session.scalars(select(StockMovement).where(StockMovement.store_id==owner.store_id)):
        m.created_at=datetime.combine(today-timedelta(days=25),datetime.min.time())
    db.session.get(Product,1).reorder_level=10
    db.session.commit()
    execute(owner,'receipt',dict(product_id=1,location_id=2,quantity=10,reason='Replenished today'),'history_later_receipt_001')
    result=answer(owner,'showlowstockfromlast20days')
    row=next(r for r in result['rows'] if r[1]=='OAT-001')
    assert row[2]=='19' and row[3]=='8'
    assert row[6]==(today-timedelta(days=1)).isoformat()
    previous=answer(owner,'and yesterday',result['context'])
    assert previous['title']=='Low-stock history' and previous['rows'][0][2]=='1'
    movements=answer(owner,'stock history today')
    assert movements['rows'][0][2]=='B-04'
    assert movements['rows'][0][4]=='+10'
    assert all('Other' not in str(r) for r in movements['rows'])


def test_invalid_date_is_friendly_in_page(signed_in):
    """Verify invalid date is friendly in page."""
    response=signed_in.post('/ask',data={'question':'show low stock from 2026-99-99'})
    assert response.status_code==200
    assert b'Use valid calendar dates' in response.data


def test_history_future_and_staff_rejected(app,owner):
    """Verify history future and staff rejected."""
    import pytest
    from app.services.common import DomainError
    from app.services.stock_history import answer_history
    from app.models import User
    with pytest.raises(DomainError,match='future'):
        answer(owner,'show low stock 2099-01-01')
    staff=db.session.scalar(select(User).where(User.role=='staff'))
    with pytest.raises(DomainError,match='Ask StockSense'):
        answer_history(staff,'stock history')


def test_invalid_calendar_year_and_oversized_period_are_not_silent_defaults(app,owner):
    """Verify invalid calendar year and oversized period are not silent defaults."""
    import pytest
    from app.services.common import DomainError
    for question in ['sales january 0000','sales december 9999','low stock last 999 days','low stock last 0 days']:
        with pytest.raises(DomainError): answer(owner,question)
