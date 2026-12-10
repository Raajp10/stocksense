"""Read-only historical stock reconstruction from the store's inventory ledger."""
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select
from ..extensions import db
from ..models import Store, Product, StockBalance, StockMovement, Location
from .reorder import utc_bounds


def answer_history(actor, question, context=None,prepared=None):
    """Summarize recorded stock movements for a product."""
    from .ask import local_plan, date_range
    from .common import DomainError
    from .access import can
    if not actor.active or not can(actor,'ask'):
        raise DomainError('Your account does not include Ask StockSense. Ask the store owner.')
    store=db.session.get(Store,actor.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    plan=dict(prepared) if prepared is not None else local_plan(question,context,today)
    if plan['tool']=='low_stock_history': plan['tool']='low_stock'
    if context and context.get('history_mode')=='low_stock' and plan['tool']=='help': plan['tool']='low_stock'
    start,end=date_range(plan,today)
    if end>today:
        raise DomainError('Stock history cannot include future dates. Ask for a period ending today or earlier.')
    lo,hi=utc_bounds(start,end+timedelta(days=1),store.timezone)
    result=dict(title='Stock history',summary='',headers=[],rows=[],notes=[],links=[('Open products','/products')],
                checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'),timezone=store.timezone,
                engine='Inventory ledger',fallback='',context={**plan,'history_mode':'low_stock' if plan['tool']=='low_stock' else 'movements'},total=0)
    products=db.session.scalars(select(Product).where(Product.store_id==actor.store_id).order_by(Product.name)).all()
    named=[p for p in products if p.name.casefold() in question.casefold() or p.sku.casefold() in question.casefold()]
    if named: products=named
    movements=db.session.scalars(select(StockMovement).where(StockMovement.store_id==actor.store_id).order_by(StockMovement.created_at,StockMovement.id)).all()
    if plan['tool']!='low_stock':
        names={p.id:p.name for p in products}
        locations={l.id:l.code for l in db.session.scalars(select(Location).where(Location.store_id==actor.store_id))}
        rows=[m for m in movements if m.product_id in names and lo<=m.created_at<hi]
        result.update(summary=f'{len(rows)} recorded stock movements from {start} through {end}.',headers=['Recorded at','Product','Location','Action','Change','Reason'],
                      rows=[[m.created_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'),names[m.product_id],locations.get(m.location_id,'Unknown location'),m.kind,f'{m.delta:+d}',m.reason] for m in rows[-20:][::-1]],total=len(rows))
    else:
        current=defaultdict(int)
        for b in db.session.scalars(select(StockBalance).where(StockBalance.store_id==actor.store_id)): current[b.product_id]+=b.quantity
        changes=defaultdict(list)
        for m in movements: changes[m.product_id].append(m)
        rows=[]
        for p in products:
            ledger=changes[p.id]
            if not ledger: continue
            # Reverse subsequent movements from current balances, preserving seed/count adjustments.
            closing=current[p.id]-sum(m.delta for m in ledger if m.created_at>=hi)
            first=min(m.created_at for m in ledger).replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(store.timezone)).date()
            daily=defaultdict(int)
            for m in ledger:
                if lo<=m.created_at<hi:
                    daily[m.created_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(store.timezone)).date()]+=m.delta
            low_days=[];minimum=None;day=end
            while day>=start:
                if day>=first:
                    minimum=closing if minimum is None else min(minimum,closing)
                    if closing<=p.reorder_level: low_days.append(day)
                closing-=daily[day];day-=timedelta(days=1)
            if low_days: rows.append([p.name,p.sku,str(len(low_days)),str(minimum),str(p.reorder_level),min(low_days).isoformat(),max(low_days).isoformat()])
        result.update(title='Low-stock history',summary=f'{len(rows)} products at or below their configured reorder level at day end from {start} through {end}.',
                      headers=['Product','SKU','Low-stock days','Minimum units','Reorder level','First low day','Last low day'],rows=rows[:20],total=len(rows))
        result['notes']+=['Reconstructed from recorded inventory movements across all locations, using current configured reorder levels; historical threshold settings are not saved. Only days from each product’s first ledger entry are covered. Intraday shortages and unrecorded events are excluded.']
    if end==today: result['notes'].append('Today is still in progress: its balance is current stock, not a final closing balance.')
    result['notes'].append('Movement history uses the time stock changes were recorded. Backdated till sales appear in sales reports on their sale dates, but change the inventory ledger when imported.')
    result['notes'].append('Dates use '+store.timezone+'. History reflects recorded events, not events that were never entered. Showing up to 20 results.')
    return result
