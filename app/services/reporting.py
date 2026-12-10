"""Dashboard figures: revenue, gross profit, cash tied up in slow stock, sales at risk, units, stock value, fastest/slowest sellers, daily sales chart and recent activity."""
from datetime import datetime, timedelta
from math import ceil
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from ..extensions import db
from ..models import Sale, Product, Store, StockMovement, Location, User
from .reorder import utc_bounds, recommendations
from .inventory import quantity
from .common import DomainError


def range_label(start, end):
    """Short date range such as 'Nov 9 – Dec 8, 2026' (year shown once when both dates share it)."""
    def md(d):
        """Convert this report section to Markdown."""
        return f"{d:%b} {d.day}"
    if start == end:
        return f"{md(start)}, {start.year}"
    if start.year == end.year:
        return f"{md(start)} – {md(end)}, {end.year}"
    return f"{md(start)}, {start.year} – {md(end)}, {end.year}"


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
    products = db.session.scalars(select(Product).where(Product.store_id == store_id)).all()
    by_id = {p.id:p for p in products}
    units = {p.id:0 for p in products if not p.archived}
    daily = { (start+timedelta(days=i)).isoformat():0 for i in range((end-start).days+1)}
    for sale in sales:
        units[sale.product_id] = units.get(sale.product_id, 0)+sale.quantity
        day = sale.effective_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(store.timezone)).date().isoformat()
        daily[day] += sale.quantity
    # Rank products by units sold (ties by name) for fastest/slowest lists.
    ranked = sorted(((by_id[k], v) for k,v in units.items()), key=lambda t:(-t[1], t[0].name))
    active_ranked = [(p,q) for p,q in ranked if not p.archived and p.usage != "used"]  # supplies are used, never sold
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
    from .revenue import totals
    takings = totals(store_id, lo, hi)  # net of discounts and refunds; the definition shared with Sales history and CSVs
    money = money_insights(sales, by_id, recs, refunds_cents=takings["refunds"])
    return dict(money=money, start=start, end=end, range_label=range_label(start, end), quick_ranges=[(label, (today-timedelta(days=n)).isoformat(), today.isoformat()) for label, n in (("Last 7 days", 6), ("Last 30 days", 29), ("Last 90 days", 89))], timezone=store.timezone, sales=sales, products=by_id,
        waste=waste, waste_units=sum(w[1] for w in waste), waste_cost=sum(w[2] for w in waste), attention=attention,
        revenue=takings["net"], takings=takings, units=sum(s.quantity for s in sales),
        stock_value=sum(quantity(store_id,p.id)*p.cost_cents for p in products),
        low_count=sum(r["low"] for r in recs), risk_count=sum(r["risk"] for r in recs),
        fastest=ranked[:5], slowest=sorted(active_ranked,key=lambda t:(t[1],t[0].name))[:5],
        chart={"labels":list(daily), "values":list(daily.values())}, activity=activity)


def money_insights(sales, products, recs, cover_days=30, refunds_cents=0):
    """The owner's money questions: what did I make, where is cash stuck, what will I lose by running out.

    - gross profit = revenue (sales − discounts − refunds) − qty sold × today's catalog cost, for the selected dates
    - tied up: units beyond `cover_days` of expected sales (all of it if nothing sold in 14 days), at cost
    - at risk: units short before a delivery ordered today could arrive (lead time), at selling price
    """
    from .revenue import sale_amount
    revenue = sum(sale_amount(s) for s in sales) - refunds_cents
    cost = sum(s.quantity * products[s.product_id].cost_cents for s in sales)
    profit = {}
    for s in sales:
        profit[s.product_id] = profit.get(s.product_id, 0) + sale_amount(s) - s.quantity * products[s.product_id].cost_cents
    earners = sorted(((products[pid], cents) for pid, cents in profit.items()), key=lambda t: (-t[1], t[0].name))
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
