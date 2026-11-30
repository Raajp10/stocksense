"""Dashboard figures: revenue, gross profit, cash tied up in slow stock, sales at risk, units, stock value, fastest/slowest sellers, daily sales chart and recent activity."""
from datetime import datetime, timedelta
from math import ceil
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from ..extensions import db
from ..models import Sale, Product, Store, StockMovement, Location, User, MenuSale, PriceChange
from .reorder import utc_bounds, recommendations
from .inventory import quantity
from .common import DomainError


def report(store_id, start=None, end=None):
    """Build all dashboard numbers for a date range (default: last 30 days, max 367 days)."""
    store = db.session.get(Store, store_id)
    today = datetime.now(ZoneInfo(store.timezone)).date()
    try:
        start = datetime.strptime(start, "%Y-%m-%d").date() if start else today-timedelta(days=29)
        end = datetime.strptime(end, "%Y-%m-%d").date() if end else today
    except ValueError as exc:
        raise DomainError("Enter valid report dates.") from exc
    if end < start or (end-start).days > 366:
        raise DomainError("Select an ordered date range of at most 367 days.")
    lo, hi = utc_bounds(start, end+timedelta(days=1), store.timezone)
    sales = db.session.scalars(select(Sale).where(Sale.store_id == store_id,
        Sale.effective_at >= lo, Sale.effective_at < hi).order_by(Sale.effective_at)).all()
    menu_sales = db.session.scalars(select(MenuSale).where(MenuSale.store_id == store_id,
        MenuSale.effective_at >= lo, MenuSale.effective_at < hi)).all()
    products = db.session.scalars(select(Product).where(Product.store_id == store_id)).all()
    by_id = {p.id:p for p in products}
    units = {p.id:0 for p in products if not p.archived}
    daily = { (start+timedelta(days=i)).isoformat():0 for i in range((end-start).days+1)}
    for sale in sales:
        units[sale.product_id] = units.get(sale.product_id, 0)+sale.quantity
        day = sale.effective_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(store.timezone)).date().isoformat()
        if sale.menu_sale_id is None:  # ingredients used by menu items are stock movement, not items sold
            daily[day] += sale.quantity
    for ms in menu_sales:
        daily[ms.effective_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(store.timezone)).date().isoformat()] += ms.quantity
    # Rank products by units sold (ties by name) for fastest/slowest lists.
    ranked = sorted(((by_id[k], v) for k,v in units.items()), key=lambda t:(-t[1], t[0].name))
    active_ranked = [(p,q) for p,q in ranked if not p.archived]
    recs = recommendations(store_id)
    activity = db.session.execute(select(StockMovement, Product.name, Location.code, User.name).join(
        Product, Product.id == StockMovement.product_id).join(Location, Location.id == StockMovement.location_id).join(
        User, User.id == StockMovement.actor_id).where(StockMovement.store_id == store_id).order_by(
        StockMovement.id.desc()).limit(12)).all()
    # Waste (expired/damaged/spoiled) in the same dates, valued at current catalog cost.
    wasted = db.session.execute(select(StockMovement.product_id, func.sum(-StockMovement.delta)).where(
        StockMovement.store_id == store_id, StockMovement.kind == "waste",
        StockMovement.created_at >= lo, StockMovement.created_at < hi).group_by(StockMovement.product_id)).all()
    waste = sorted(((by_id[pid], int(units), int(units) * by_id[pid].cost_cents) for pid, units in wasted),
                   key=lambda t: (-t[2], t[0].name))
    # Needs attention: out of stock, at/below threshold, or projected to run out within its supplier cover.
    attention = sorted((r for r in recs if r["stock"] == 0 or r["low"] or r["risk"]),
                       key=lambda r: (r["days_remaining"] if r["days_remaining"] is not None else (0 if r["stock"] == 0 else 999), r["product"].name))
    money = money_insights(sales, by_id, recs, menu_sales)
    since = datetime.now(ZoneInfo("UTC")).replace(tzinfo=None) - timedelta(days=30)
    price_changes = db.session.scalars(select(PriceChange).where(PriceChange.store_id == store_id,
        PriceChange.created_at >= since).order_by(PriceChange.created_at.desc(), PriceChange.id.desc())).all()
    return dict(money=money, start=start, end=end, timezone=store.timezone, sales=sales, products=by_id,
        waste=waste, waste_units=sum(w[1] for w in waste), waste_cost=sum(w[2] for w in waste), attention=attention,
        price_changes=price_alerts(store_id, price_changes),
        revenue=money["revenue"], units=sum(s.quantity for s in sales if s.menu_sale_id is None)+sum(m.quantity for m in menu_sales),
        stock_value=sum(quantity(store_id,p.id)*p.cost_cents for p in products),
        low_count=sum(r["low"] for r in recs), risk_count=sum(r["risk"] for r in recs),
        fastest=ranked[:5], slowest=sorted(active_ranked,key=lambda t:(t[1],t[0].name))[:5],
        chart={"labels":list(daily), "values":list(daily.values())}, activity=activity)


def price_alerts(store_id, changes):
    """Latest change per product (last 30 days) with % change and the menu items whose cost it moves."""
    from .menu import affected_by
    seen, out = set(), []
    for c in changes:
        if c.product_id in seen:
            continue
        seen.add(c.product_id)
        pct = round(100 * (c.new_cents - c.old_cents) / c.old_cents, 1) if c.old_cents else None
        out.append(dict(change=c, pct=pct, up=c.new_cents > c.old_cents, menu=affected_by(store_id, c.product_id)))
    return out


def money_insights(sales, products, recs, menu_sales=(), cover_days=30):
    """The owner's money questions: what did I make, where is cash stuck, what will I lose by running out.

    - gross profit = sum of qty × (sale price − today's catalog cost) for the selected dates
    - tied up: units beyond `cover_days` of expected sales (all of it if nothing sold in 14 days), at cost
    - at risk: units short before a delivery ordered today could arrive (lead time), at selling price
    """
    direct = [s for s in sales if s.menu_sale_id is None]  # ingredient usage is costed through its menu sale
    revenue = sum(s.quantity * s.price_cents for s in direct) + sum(m.quantity * m.price_cents for m in menu_sales)
    cost = sum(s.quantity * products[s.product_id].cost_cents for s in direct) + sum(m.cost_cents for m in menu_sales)
    profit = {}
    for s in direct:
        p = products[s.product_id]
        key = ('product', p.id)
        name, url = p.name, ('catalog.product_detail', p.id)
        profit.setdefault(key, [name, url, 0])[2] += s.quantity * (s.price_cents - p.cost_cents)
    for m in menu_sales:
        key = ('menu', m.menu_item_id)
        profit.setdefault(key, [m.menu_item.name, ('menu.edit', m.menu_item_id), 0])[2] += m.quantity * m.price_cents - m.cost_cents
    earners = sorted((dict(name=n, endpoint=u[0], ident=u[1], cents=c, menu=k[0] == 'menu') for k, (n, u, c) in profit.items()),
                     key=lambda e: (-e['cents'], e['name']))
    tied, at_risk = [], []
    for r in recs:
        p = r["product"]
        need = ceil(r["average"] * cover_days)
        extra = r["stock"] - need
        if extra > 0 and p.cost_cents:
            tied.append(dict(product=p, units=extra, cents=extra * p.cost_cents, sold=r["sold"],
                             why="No sales in 14 days" if not r["sold"] else f"≈ {r['stock'] / r['average']:.0f} days of sales on hand"))
        lead = r["supplier"].lead_time_days
        short = max(0, ceil(r["average"] * lead) - r["stock"] - r["incoming"])
        if short and p.price_cents:
            at_risk.append(dict(product=p, units=short, cents=short * p.price_cents, lead=lead,
                                per_day=round(r["average"] * p.price_cents)))
    tied.sort(key=lambda t: (-t["cents"], t["product"].name))
    at_risk.sort(key=lambda t: (-t["cents"], t["product"].name))
    return dict(revenue=revenue, cogs=cost, gross_profit=revenue - cost,
                margin=round(100 * (revenue - cost) / revenue, 1) if revenue else None,
                earners=earners[:5], tied=tied, tied_cents=sum(t["cents"] for t in tied),
                at_risk=at_risk, at_risk_cents=sum(t["cents"] for t in at_risk))
