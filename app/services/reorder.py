"""Reorder assistant: what to order, why it is needed, and what it will roughly cost.

The proposal's formula (unchanged, see calculate()):
  average daily demand = units sold in the last 14 COMPLETED store days (today excluded) / days counted
  planning horizon     = supplier lead time + safety days
  suggested            = max(0, ceil(average x horizon) - stock)
  Proposal example: 84 sold / 14 days = 6/day; 6 x (3 + 2) = 30; 30 - 8 on hand = order 22.

Two enhancements on top of the proposal, both visible in "How suggestions work":
  1. Reorder level as a MINIMUM TARGET: target = max(reorder level, ceil(average x horizon)), so slow sellers
     never drop below the level the owner chose. (The same number is also the "Low stock" alert TRIGGER
     elsewhere in the app: the alert fires at or below it; here it only sets the floor of the target.)
  2. Incoming: units already ordered (approved, not yet received or cancelled) are subtracted.

What counts:
  demand   = recorded sales only. Waste, transfers between places, counts and adjustments are not demand.
  stock    = eligible stock: active places that are not marked unavailable. A shelf that is short while the
             backroom has stock is a shelf refill (an internal move), not a purchase.
  incoming = outstanding quantity on approved orders (ordered - received - cancelled). Drafts don't count:
             nothing has been agreed with the supplier yet.

The suggestion is then turned into what the supplier sells (purchase_quantity): rounded up to whole cases and
the supplier minimum - but only when something is actually needed.
"""
from datetime import datetime, time, timedelta, timezone
from fractions import Fraction
from math import ceil, floor
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from ..extensions import db
from ..models import Store, Product, Sale, PurchaseOrder, PurchaseOrderItem, StockBalance, StockMovement, Location
from .common import units
from .inventory import quantity

WINDOW = 14
FILTERS = {"needs": "Needs ordering", "risk": "Stockout risk", "on_order": "Already on order",
           "none": "No order needed", "all": "All products"}
STATUS_LABELS = {"risk": "Stockout risk before delivery", "order": "Order suggested",
                 "on_order": "Already on order", "ok": "No order needed"}


def utc_bounds(start, end, zone):
    """Convert a [start, end) range of store-local dates into naive UTC datetimes for database filtering."""
    tz = ZoneInfo(zone)
    return (datetime.combine(start, time.min, tz).astimezone(timezone.utc).replace(tzinfo=None),
            datetime.combine(end, time.min, tz).astimezone(timezone.utc).replace(tzinfo=None))


def calculate(sold, days, coverage, threshold, stock, incoming=0):
    """Pure reorder arithmetic for one product (no database). Uses exact fractions, then rounds up. Returns every input and result for display."""
    # Exact fraction avoids floating-point rounding errors before ceil().
    average = Fraction(sold, days) if days else Fraction(0)
    forecast = ceil(average * coverage)
    target = max(threshold, forecast)
    return dict(sold=sold, days=days, average=float(average), coverage=coverage,
        forecast=forecast, threshold=threshold, target=target, stock=stock, incoming=incoming,
        base=max(0, target-stock), suggested=max(0, target-stock-incoming),
        days_remaining=float(Fraction(stock)/average) if average else None,
        low=stock <= threshold, risk=bool(average and Fraction(stock)/average <= coverage),
        history="Insufficient history" if not days else "No recent sales" if not sold else "Recorded sales")


def purchase_quantity(need, pack=None, minimum=None):
    """Turn the units needed into what the supplier sells: whole cases, at least the supplier minimum.
    Nothing needed -> nothing ordered (a minimum or case size never creates an order on its own)."""
    pack = pack if pack and pack > 1 else None
    if need <= 0:
        return dict(order=0, packs=None, pack=pack, extra=0, note="")
    qty, steps = need, [f"Need {need}"]
    if minimum and minimum > qty:
        qty = minimum
        steps.append(f"supplier minimum {minimum}")
    packs = None
    if pack:
        packs = ceil(qty / pack)
        qty = packs * pack
        steps.append(f"order {packs} {'case' if packs == 1 else 'cases'} of {pack} = {qty}")
    elif qty != need:
        steps.append(f"order {qty}")
    return dict(order=qty, packs=packs, pack=pack, extra=qty - need, note=" → ".join(steps) if len(steps) > 1 else "")


def _local_date(moment, zone):
    """Convert the order timestamp to the store’s business date."""
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).date()


def _stockout_days(store_id, product_id, start, today, zone, total_now):
    """How many completed days in [start, today) ended with no stock at all. Rebuilt from the ledger:
    end-of-day stock = stock now - every movement recorded after that day ended. Days before the product's
    first ledger entry are unknown (stock wasn't being recorded yet), so they are not counted."""
    if start >= today:
        return 0
    first = db.session.scalar(select(func.min(StockMovement.created_at)).where(
        StockMovement.store_id == store_id, StockMovement.product_id == product_id))
    if first is None:
        return 0
    lo, _ = utc_bounds(start, today, zone)
    moves = db.session.execute(select(StockMovement.created_at, StockMovement.delta).where(
        StockMovement.store_id == store_id, StockMovement.product_id == product_id,
        StockMovement.created_at >= lo)).all()
    out = 0
    for i in range((today - start).days):
        day_end, _ = utc_bounds(start + timedelta(days=i + 1), today, zone)
        if day_end <= first:
            continue
        if total_now - sum(d for at, d in moves if at >= day_end) <= 0:
            out += 1
    return out


def _plural(n, word):
    """Choose the singular or plural form for this quantity."""
    return f"{n:g} {word}" if n == 1 else f"{n:g} {word}s"


def open_orders(store_id):
    """{product_id: {"drafts": [order ids], "lines": [(order, item)] on approved orders with something outstanding}}."""
    found = {}
    for item, order in db.session.execute(select(PurchaseOrderItem, PurchaseOrder).join(
            PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id).where(
            PurchaseOrder.store_id == store_id, PurchaseOrder.status.in_(("draft", "approved"))).order_by(PurchaseOrder.id)):
        entry = found.setdefault(item.product_id, dict(drafts=[], lines=[]))
        if order.status == "draft":
            entry["drafts"].append(order.id)
        elif item.outstanding > 0:
            entry["lines"].append((order, item))
    return found


def recommendations(store_id, today=None):
    """One row per active product: demand, eligible stock, incoming, the formula's suggestion, what to actually
    order (cases / minimum), estimated cost, a one-line reason and any data-quality warnings."""
    from .locations import spaces
    from .refills import suggestions as refill_suggestions
    store = db.session.get(Store, store_id)
    zone = store.timezone
    today = today or datetime.now(ZoneInfo(zone)).date()
    # Window = the 14 completed days before today (today's partial sales are ignored).
    start = today - timedelta(days=WINDOW)
    _, end_utc = utc_bounds(start, today, zone)
    places = {l.id: l for l in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    usable = {i for i, l in places.items() if not l.archived and l.status != "unavailable"}
    balances = {}
    for pid, lid, q in db.session.execute(select(StockBalance.product_id, StockBalance.location_id, StockBalance.quantity)
                                          .where(StockBalance.store_id == store_id)):
        balances.setdefault(pid, {})[lid] = q
    space = spaces(store_id)
    ordered = open_orders(store_id)
    refills = {}
    for r in refill_suggestions(store_id):
        if r["suggested"]:
            refills.setdefault(r["product"].id, []).append(r)
    rows = []
    for p in db.session.scalars(select(Product).where(Product.store_id == store_id, Product.archived.is_(False)).order_by(Product.name)):
        supplier = p.supplier
        created = _local_date(p.created_at, zone)
        # New products only count the days they have existed.
        days = max(0, min(WINDOW, (today - created).days))
        effective_start = max(start, created)
        lo, _ = utc_bounds(effective_start, today, zone)
        sold = db.session.scalar(select(func.coalesce(func.sum(Sale.quantity), 0)).where(
            Sale.store_id == store_id, Sale.product_id == p.id, Sale.effective_at >= lo, Sale.effective_at < end_utc))
        # Stock used in the store (cups, beans) is demand too, even though it is not a sale.
        sold += db.session.scalar(select(func.coalesce(func.sum(-StockMovement.delta), 0)).where(
            StockMovement.store_id == store_id, StockMovement.product_id == p.id, StockMovement.kind == "use",
            StockMovement.created_at >= lo, StockMovement.created_at < end_utc))
        held = balances.get(p.id, {})
        total = quantity(store_id, p.id)
        available = sum(q for lid, q in held.items() if lid in usable)
        entry = ordered.get(p.id, dict(drafts=[], lines=[]))
        incoming = sum(item.outstanding for _, item in entry["lines"])
        lead = supplier.lead_time_days
        r = calculate(sold, days, lead + supplier.safety_days, p.reorder_level, available, incoming)
        buy = purchase_quantity(r["suggested"], p.pack_size, p.min_order_qty)
        cover = r["days_remaining"]
        # Arrival of what is already ordered: the confirmed date, or an estimate from the lead time.
        arrivals = []
        for order, item in entry["lines"]:
            if order.expected_on:
                when, known = order.expected_on, True
            else:
                when, known = _local_date(order.sent_at or order.approved_at or order.created_at, zone) + timedelta(days=lead), False
            arrivals.append(dict(order=order.id, quantity=item.outstanding, date=when, known=known))
        arrivals.sort(key=lambda a: a["date"])
        runout = today + timedelta(days=floor(cover)) if cover is not None else None
        flags = []
        # Stockout before delivery: stock runs out before a new order (lead time) or the incoming one can arrive.
        demand = r["average"] > 0
        late = [a for a in arrivals if runout is not None and a["date"] > runout]
        if demand and available <= 0:
            stockout = True
        elif demand and cover is not None and cover < lead:
            stockout = not arrivals or bool(late) and len(late) == len(arrivals)
        else:
            stockout = False
        for a in late:
            if demand and cover is not None and cover < (a["date"] - today).days:
                flags.append(f"Order #{a['order']} is due {a['date']:%b %d}, after stock is expected to run out (about {runout:%b %d}).")
        for a in arrivals:
            if not a["known"]:
                flags.append(f"Delivery date not confirmed for order #{a['order']} (estimated {a['date']:%b %d} from the {lead}-day lead time).")
        if days == 0:
            flags.append("No sales history yet: this product is new, so the suggestion only uses the reorder level.")
        elif days < WINDOW:
            flags.append(f"Limited history: only {_plural(days, 'completed day')} of sales (product added {created:%b %d}).")
        empty_days = _stockout_days(store_id, p.id, effective_start, today, zone, total)
        if empty_days:
            flags.append(f"Out of stock on {empty_days} of the last {_plural(days, 'day')}, so real demand may be higher than recorded.")
        excluded = total - available
        if excluded:
            flags.append(f"{units(excluded, p.unit)} in unavailable or archived places not counted.")
        known_space = {lid: c for (pid, lid), c in space.items() if pid == p.id and lid in usable}
        holding = {lid for lid, q in held.items() if q > 0 and lid in usable}
        capacity = sum(known_space.values()) if known_space and holding <= set(known_space) else None
        after = available + incoming + buy["order"]
        if capacity is not None and buy["order"] and after > capacity:
            flags.append(f"May not fit: known space for {units(capacity, p.unit)}; this order would bring stock to {after}.")
        if p.shelf_life_days and buy["order"] and demand and after / r["average"] > p.shelf_life_days:
            flags.append(f"May not sell within its {p.shelf_life_days}-day shelf life at current demand "
                         f"(about {after / r['average']:.0f} days of stock after this order).")
        # Shelf short but stock elsewhere in the store: that's a refill, not a purchase.
        refill = refills.get(p.id, [])
        # Plain-language reason.
        if not demand:
            reason = f"No recent demand (no sales in the last {_plural(days, 'day')})" if days else "No sales history yet"
            reason += f"; stock {available} is below the reorder level {p.reorder_level}." if r["suggested"] else "."
        elif cover is not None:
            reason = f"About {cover:.1f} days of stock; supplier takes {_plural(lead, 'day')}."
            if incoming:
                reason += f" {incoming} already on order."
        else:
            reason = ""
        if refill and not buy["order"]:
            reason += " Shelf is low but there is stock elsewhere: refill shelves instead of ordering."
        if buy["order"]:
            status = "risk" if stockout else "order"
        elif incoming or entry["drafts"]:
            status = "on_order"
        else:
            status = "ok"
        rows.append(dict(r, stock=total, available=available, excluded=excluded, product=p, supplier=supplier,
            start=effective_start, end=today - timedelta(days=1), lead=lead, horizon=lead + supplier.safety_days,
            cover=cover, demand=demand, stockout_risk=stockout, order_qty=buy["order"], packs=buy["packs"],
            pack=buy["pack"], pack_note=buy["note"], cost=buy["order"] * p.cost_cents if p.cost_cents else None,
            arrivals=arrivals, drafts=entry["drafts"], refill=refill, flags=flags, reason=reason.strip(),
            status=status, status_label=STATUS_LABELS[status], capacity=capacity, stockout_days=empty_days))
    order = {"risk": 0, "order": 1, "on_order": 2, "ok": 3}
    rows.sort(key=lambda x: (order[x["status"]], x["cover"] if x["cover"] is not None else float("inf"), x["product"].name))
    return rows


def matches(row, view="needs", term="", supplier=None):
    """Filters on the reorder page. 'needs' = something to order now (urgent first)."""
    p = row["product"]
    if term and term.lower() not in f"{p.name} {p.sku} {p.barcode or ''} {row['supplier'].name}".lower():
        return False
    if supplier and row["supplier"].id != supplier:
        return False
    if view == "needs":
        return row["order_qty"] > 0
    if view == "risk":
        return row["stockout_risk"]
    if view == "on_order":
        return bool(row["incoming"] or row["drafts"])
    if view == "none":
        return row["order_qty"] == 0
    return True


def shelf_refills(store_id):
    """Shelf refill suggestions (see services/refills.py): what to move from where to each shelf, and how much."""
    from .refills import suggestions
    return suggestions(store_id)
