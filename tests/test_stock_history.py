from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from app.extensions import db
from app.models import StockMovement, Store, Product
from app.services.ask import answer, local_plan, date_range


def test_missing_spaces_and_period():
    plan=local_plan('showlowstock fromlast20days',today=date(2026,12,7))
    assert plan['tool']=='low_stock'
    assert date_range(plan,date(2026,12,7))==(date(2026,11,18),date(2026,12,7))


def test_greeting_without_model(app,owner,monkeypatch):
    monkeypatch.setattr('app.services.rag.grounded_selection',lambda *a: (_ for _ in ()).throw(AssertionError()))
    assert answer(owner,'hi')['title'].startswith('Hello!')


def test_historical_low_stock_reverses_future_changes(app,owner):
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
