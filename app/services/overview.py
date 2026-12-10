"""Read-only Overview projections. Shared ledger and purchasing rules stay unchanged."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil
from zoneinfo import ZoneInfo

from sqlalchemy import select, func, or_, tuple_
from ..extensions import db
from ..models import (Store, Product, Sale, Operation, StockMovement, StockBalance,
                      Location, User, StockCountRequest, CountSession, CountSessionLine, PurchaseOrder, PurchaseOrderItem)
from .reporting import report
from .reorder import recommendations, shelf_refills, utc_bounds, calculate
from .common import units, DomainError


def history(store_id, start=None, end=None, query='', kind=None, page=1, per_page=30):
    """Page business events by actual ledger time; transfer legs share an operation/product key."""
    base = select(StockMovement.operation_id, StockMovement.product_id,
                  func.max(StockMovement.created_at).label('stamp'),
                  func.max(StockMovement.id).label('last_id')).where(StockMovement.store_id == store_id)
    if start and end:
        store = db.session.get(Store, store_id)
        lo, hi = utc_bounds(start, end + timedelta(days=1), store.timezone)
        base = base.where(StockMovement.created_at >= lo, StockMovement.created_at < hi)
    if kind:
        base = base.where(StockMovement.kind == kind)
    if query:
        # Filter matching events, then retrieve all their ledger legs below.
        base = base.join(Product, Product.id == StockMovement.product_id).join(Location, Location.id == StockMovement.location_id).join(User, User.id == StockMovement.actor_id)
        term = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        base = base.where(or_(*(col.ilike(term, escape='\\') for col in
            (Product.name, Product.sku, Location.code, User.name, StockMovement.kind, StockMovement.reason))))
    grouped = base.group_by(StockMovement.operation_id, StockMovement.product_id).subquery()
    total = db.session.scalar(select(func.count()).select_from(grouped))
    keys = db.session.execute(select(grouped).order_by(grouped.c.stamp.desc(), grouped.c.last_id.desc())
                              .offset((page - 1) * per_page).limit(per_page)).all()
    if not keys:
        return dict(events=[], total=total, page=page, pages=max(1, ceil(total / per_page)))
    rows = db.session.execute(select(StockMovement, Product, Location, User, Operation)
        .join(Product, Product.id == StockMovement.product_id)
        .join(Location, Location.id == StockMovement.location_id)
        .join(User, User.id == StockMovement.actor_id)
        .join(Operation, Operation.id == StockMovement.operation_id)
        .where(StockMovement.store_id == store_id, tuple_(StockMovement.operation_id, StockMovement.product_id)
               .in_([(k.operation_id, k.product_id) for k in keys]))
        .order_by(StockMovement.id)).all()
    events = {}
    labels = {'sale': 'Sale recorded', 'receipt': 'Delivery received', 'opening': 'Opening balance',
              'transfer': 'Stock moved', 'waste': 'Waste recorded', 'order_receipt': 'Order received',
              'document_receipt': 'Delivery received', 'document_reversal': 'Delivery reversed',
              'adjustment': 'Count adjustment', 'count_session': 'Count adjustment', 'write_off': 'Stock written off'}
    for m, p, loc, actor, op in rows:
        key = (m.operation_id, m.product_id)
        event = events.setdefault(key, dict(product=p, kind=m.kind, label=labels.get(m.kind, m.kind.replace('_', ' ').title()),
            timestamp=m.created_at, actor=actor.name, legs=[], operation_id=m.operation_id,
            source='', destination='', quantity=0, cost=0, cost_basis='recorded cost'))
        event['timestamp'] = max(event['timestamp'], m.created_at)
        event['legs'].append(dict(location=loc.code, delta=m.delta, reason=m.reason, id=m.id))
        if m.kind == 'transfer':
            if m.delta < 0:
                event.update(source=loc.code, quantity=-m.delta)
            else:
                event['destination'] = loc.code
        else:
            event['quantity'] += m.delta
        if m.kind == 'waste':
            snapshot = op.result.get('waste_cost_cents')
            event['cost'] = snapshot if snapshot is not None else -m.delta * p.cost_cents
            event['cost_basis'] = 'recorded cost' if snapshot is not None else 'current catalog cost'
    return dict(events=[events[(k.operation_id, k.product_id)] for k in keys], total=total,
                page=page, pages=max(1, ceil(total / per_page)))


def priorities(store_id, owner=False):
    """Choose the most urgent inventory tasks for the overview."""
    tasks, recs = [], recommendations(store_id)
    locations = {loc.id: loc for loc in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    usable = {ident for ident, loc in locations.items() if not loc.archived and getattr(loc, 'status', 'active') != 'unavailable'}
    available = defaultdict(int)
    for balance in db.session.scalars(select(StockBalance).where(StockBalance.store_id == store_id)):
        if balance.location_id in usable:
            available[balance.product_id] += balance.quantity
    incoming = defaultdict(int)
    for item in db.session.scalars(select(PurchaseOrderItem).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrder.store_id == store_id, PurchaseOrder.status == 'approved')):
        if item.destination_id in usable:
            incoming[item.product_id] += item.quantity
    for r in recs:
        r['unavailable'] = r['stock'] - available[r['product'].id]
        r.update(calculate(r['sold'], r['days'], r['coverage'], r['threshold'], available[r['product'].id], incoming[r['product'].id]))
    for r in shelf_refills(store_id):
        if not r['suggested'] or r['source'].id not in usable or r['destination'].id not in usable:
            continue
        tasks.append(dict(id=f"refill-{r['rule'].id}", product=r['product'], type='Shelf refill',
            urgent=True, severity='Refill today', rank=0 if r['current'] == 0 else 2,
            reason=f"{r['destination'].code}: {units(r['current'], r['product'].unit)} on shelf · target {r['rule'].target}. "
                   f"{r['source'].code}: {units(r['available'], r['product'].unit)} available.",
            action='Refill shelf', endpoint='inventory.action', params=dict(kind='transfer', product_id=r['product'].id,
                location_id=r['source'].id, destination_id=r['destination'].id, quantity=r['suggested']), reorder=None))
    for r in recs:
        if r['supplier'].archived or not (r['stock'] == 0 or r['low'] or r['risk']):
            continue
        # An incoming order covering the target needs monitoring, not another order.
        covered = r['incoming'] > 0 and r['suggested'] == 0
        if not r['suggested'] and r['stock'] > 0 and not covered:
            continue
        days = r['days_remaining']
        urgent = r['stock'] == 0 or (not covered and ((days is None and r['low']) or (days is not None and days <= r['supplier'].lead_time_days)))
        reason = f"{units(r['stock'], r['product'].unit)} available"
        reason += f" · ≈ {days:.1f} days at recorded demand" if days is not None else ' · demand estimate unavailable'
        reason += f" · {r['supplier'].lead_time_days}-day lead + {r['supplier'].safety_days}-day buffer; reorder level {r['threshold']}."
        if r['unavailable']:
            reason += f" {units(r['unavailable'], r['product'].unit)} in unavailable or archived locations excluded."
        if r['incoming']:
            reason += f" {units(r['incoming'], r['product'].unit)} approved incoming; arrival date untracked."
        tasks.append(dict(id=f"reorder-{r['product'].id}", product=r['product'], type='Incoming stock' if covered else 'Stockout risk',
            urgent=urgent, severity='Out of stock' if r['stock'] == 0 else 'Act today' if urgent else 'Plan ahead',
            rank=1 if r['stock'] == 0 else 3 if urgent else 5, reason=reason,
            action='Review incoming' if covered else 'Review reorder', endpoint='orders.order_list' if covered else 'orders.reorder',
            params={}, reorder=r))
    if owner:
        for c in db.session.scalars(select(StockCountRequest).where(StockCountRequest.store_id == store_id, StockCountRequest.status == 'pending')):
            p, loc = db.session.get(Product, c.product_id), db.session.get(Location, c.location_id)
            balance = db.session.scalar(select(StockBalance).where(StockBalance.store_id == store_id, StockBalance.product_id == p.id, StockBalance.location_id == loc.id))
            current = balance.quantity if balance else 0
            if c.counted_quantity == current:
                continue
            reason = f"{loc.code}: {units(c.counted_quantity, p.unit)} counted · {units(current, p.unit)} currently recorded."
            if (balance.version if balance else 0) != c.observed_version:
                reason += ' Stock changed since the count; recheck needed.'
            tasks.append(dict(id=f'count-{c.id}', product=p, type='Count discrepancy', urgent=True, severity='Review count', rank=4,
                reason=reason, action='Review count', endpoint='inventory.counts', params={'individual': 1}, reorder=None))
        for line, sheet, p, loc in db.session.execute(select(CountSessionLine, CountSession, Product, Location)
            .join(CountSession, CountSession.id == CountSessionLine.session_id).join(Product, Product.id == CountSessionLine.product_id)
            .join(Location, Location.id == CountSessionLine.location_id)
            .where(CountSession.store_id == store_id, CountSession.status == 'submitted',
                   CountSessionLine.counted_quantity != CountSessionLine.expected_quantity)):
            tasks.append(dict(id=f'count-line-{line.id}', product=p, type='Count discrepancy', urgent=True, severity='Review count', rank=4,
                reason=f'{loc.code}: {units(line.expected_quantity, p.unit)} expected · {units(line.counted_quantity, p.unit)} counted.',
                action='Review count', endpoint='reviews.detail', params={'ident': sheet.id}, reorder=None))
    tasks.sort(key=lambda t: (t['rank'], -(t['reorder']['suggested'] * t['product'].price_cents if t['reorder'] else 0), t['product'].name, t['id']))
    return tasks, recs


def overview(store_id, start=None, end=None, owner=False):
    """Gather the store’s current overview metrics and tasks."""
    data = report(store_id, start, end)
    store = db.session.get(Store, store_id)
    zone = ZoneInfo(store.timezone)
    today = datetime.now(zone).date()
    if data['end'] > today:
        raise DomainError('Select a period ending today or earlier in the store timezone.')
    data.update(store_name=store.name, today=today,
        quick_ranges=[(label, (today-timedelta(days=n)).isoformat(), today.isoformat())
                      for label, n in [('Today', 0), ('Last 7 days', 6), ('Last 30 days', 29)]])
    data['tasks'], recs = priorities(store_id, owner)
    data['urgent'] = [t for t in data['tasks'] if t['urgent']]
    data['planned'] = [t for t in data['tasks'] if not t['urgent']]
    data['recent'] = history(store_id, per_page=5)['events']
    data['inventory_updated'] = db.session.scalar(select(func.max(StockMovement.created_at)).where(StockMovement.store_id == store_id))
    data['sales_recorded'] = db.session.scalar(select(func.max(Operation.created_at)).join(Sale, Sale.operation_id == Operation.id).where(Sale.store_id == store_id))
    data['sales_imported'] = db.session.scalar(select(func.max(Operation.created_at)).join(Sale, Sale.operation_id == Operation.id)
        .where(Sale.store_id == store_id, Operation.result['source'].as_string() == 'till import'))
    lo, hi = utc_bounds(data['start'], data['end']+timedelta(days=1), store.timezone)
    waste_rows = db.session.execute(select(StockMovement, Operation).join(Operation, Operation.id == StockMovement.operation_id)
        .where(StockMovement.store_id == store_id, StockMovement.kind == 'waste', StockMovement.created_at >= lo, StockMovement.created_at < hi)).all()
    data['waste_cost'] = sum(op.result.get('waste_cost_cents', -m.delta * data['products'][m.product_id].cost_cents) for m, op in waste_rows)
    data['waste_current_cost'] = any('waste_cost_cents' not in op.result for _, op in waste_rows)
    data['waste_missing_cost'] = any(op.result.get('waste_cost_cents', -m.delta * data['products'][m.product_id].cost_cents) == 0 for m, op in waste_rows)
    balances = db.session.execute(select(StockBalance.product_id, func.sum(StockBalance.quantity)).where(StockBalance.store_id == store_id).group_by(StockBalance.product_id)).all()
    stock = dict(balances)
    data['missing_stock_cost'] = [p for p in data['products'].values() if stock.get(p.id, 0) and not p.cost_cents]
    data['has_inventory'] = bool(data['inventory_updated'])
    data['profit_missing_cost'] = any(not data['products'][s.product_id].cost_cents for s in data['sales'])
    # A missing sales record does not establish a zero-sales business day.
    daily = {day: dict(units=None, revenue=None) for day in data['chart']['labels']}
    by_product = defaultdict(int)
    for sale in data['sales']:
        day = sale.effective_at.replace(tzinfo=timezone.utc).astimezone(zone).date().isoformat()
        daily[day]['units'] = (daily[day]['units'] or 0) + sale.quantity
        daily[day]['revenue'] = (daily[day]['revenue'] or 0) + sale.quantity * sale.price_cents
        by_product[sale.product_id] += sale.quantity
    statuses = [('Today so far · completeness unverified' if day == today.isoformat() else
                 'Future date · no complete data' if day > today.isoformat() else
                 'Recorded sales · completeness unverified') if row['units'] is not None else
                ('Today so far · no sales recorded' if day == today.isoformat() else 'No sales recorded · completeness unknown')
                for day, row in daily.items()]
    chart = dict(labels=list(daily), units=[v['units'] for v in daily.values()], status=statuses,
                 dates=[datetime.strptime(day, '%Y-%m-%d').strftime('%b %d, %Y') for day in daily])
    if owner:
        chart['revenue'] = [v['revenue'] / 100 if v['revenue'] is not None else None for v in daily.values()]
    data['chart'] = chart
    data['fast_products'] = sorted([dict(product=data['products'][pid], units=q) for pid, q in by_product.items()
                                   if not data['products'][pid].archived], key=lambda r: (-r['units'], r['product'].name))
    # Slow stock is an observed estimate over 30 completed days. Require a positive sales
    # record and continuous availability; zero records alone cannot prove absent demand.
    window_start = today - timedelta(days=30)
    window_lo, window_hi = utc_bounds(window_start, today, store.timezone)
    observed_sales = dict(db.session.execute(select(Sale.product_id, func.sum(Sale.quantity)).where(
        Sale.store_id == store_id, Sale.effective_at >= window_lo, Sale.effective_at < window_hi).group_by(Sale.product_id)).all())
    movements = defaultdict(list)
    for m in db.session.scalars(select(StockMovement).where(StockMovement.store_id == store_id).order_by(StockMovement.created_at, StockMovement.id)):
        movements[m.product_id].append(m)
    unavailable_products = set()
    for balance, loc in db.session.execute(select(StockBalance, Location).join(Location, Location.id == StockBalance.location_id)
        .where(StockBalance.store_id == store_id, StockBalance.quantity > 0)):
        if loc.archived or getattr(loc, 'status', 'active') == 'unavailable':
            unavailable_products.add(balance.product_id)
    slow, assessed = [], 0
    for p in data['products'].values():
        sold = observed_sales.get(p.id, 0)
        if p.archived or p.id in unavailable_products or p.created_at > window_lo or stock.get(p.id, 0) <= 0 or sold <= 0:
            continue
        ledger = movements[p.id]
        opening = sum(m.delta for m in ledger if m.created_at < window_lo)
        minimum, running = opening, opening
        # Aggregate a transfer's two legs before checking availability.
        changes = defaultdict(int)
        for m in ledger:
            if window_lo <= m.created_at < window_hi:
                changes[(m.operation_id, m.created_at.date())] += m.delta
        for delta in changes.values():
            running += delta
            minimum = min(minimum, running)
        if minimum <= 0:
            continue
        assessed += 1
        excess = max(0, stock[p.id] - sold)  # 30 days ahead at observed 30-day average
        if excess:
            slow.append(dict(product=p, units=sold, stock=stock[p.id], excess=excess, cents=excess*p.cost_cents))
    slow.sort(key=lambda r: (-r['cents'], r['product'].name))
    data.update(slow_products=slow, slow_window=f'{window_start:%b %d} – {today-timedelta(days=1):%b %d, %Y}',
        slow_assessed=assessed, slow_value=sum(r['cents'] for r in slow) if assessed and all(r['product'].cost_cents for r in slow) else None)
    # Arrival dates, stock availability classifications and complete demand history are not
    # recorded. A monetary lost-sales forecast would claim more than this data supports.
    data['sales_risk'] = None
    return data
