"""Sales history: one set of filters for the summary cards, the product breakdown, recent sales and the CSV.

Revenue definition (the same on Overview and in every CSV): for each recorded sale, quantity × the selling
price saved on that sale when it was recorded. It is what the till/sales screen charged before tax.
StockSense does not record tax, discounts or refunds, so none of them change this figure; stock corrections
(counts, waste, write-offs) change stock only, never revenue.

Source of a sale: Imported (a till report), Scan (Scan & update) or Manual (the sales screen). Sales recorded
before StockSense kept the source count as Manual.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, or_
from ..extensions import db
from ..models import Sale, Product, Location, User, Operation, Store
from .reorder import utc_bounds

SOURCES = {"manual": "Manual", "scan": "Scan", "imported": "Imported"}
SORTS = {"revenue": "Revenue", "quantity": "Quantity sold", "name": "Product name"}
MAX_DAYS = 366
RECENT = 10


def fmt_date(d):
    return f"{d:%b} {d.day}, {d.year}"


def fmt_range(start, end):
    """'Dec 2–8, 2026', 'Nov 28 – Dec 4, 2026', 'Dec 28, 2025 – Jan 3, 2026', or one day."""
    if start == end:
        return fmt_date(start)
    if start.year != end.year:
        return f"{fmt_date(start)} – {fmt_date(end)}"
    if start.month != end.month:
        return f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}"
    return f"{start:%b} {start.day}–{end.day}, {end.year}"


def source_of(op):
    if op.token.startswith("pos-"):
        return "imported"
    return "scan" if (op.result or {}).get("source") == "scan" else "manual"


def reference_of(op, source):
    result = op.result or {}
    if source == "imported":
        bits = [result.get("file") or "Till report"]
        if result.get("transaction"):
            bits.append(f"receipt {result['transaction']}")
        return " · ".join(bits)
    return f"Transaction #{op.id}"


def read_filters(args, today):
    """Validated filters. Bad or reversed dates are explained and the last 7 days (including today) are shown."""
    errors = []
    f = dict(q=args.get("q", "").strip()[:100], source=args.get("source", ""), sort=args.get("sort", "revenue"),
             product=int(args["product"]) if str(args.get("product") or "").isdigit() else None)
    if f["source"] not in SOURCES:
        f["source"] = ""
    if f["sort"] not in SORTS:
        f["sort"] = "revenue"
    start = end = None
    try:
        start = date.fromisoformat(args["start"]) if args.get("start") else today - timedelta(days=6)
        end = date.fromisoformat(args["end"]) if args.get("end") else today
    except ValueError:
        errors.append("Enter dates as calendar dates (the date picker does this for you).")
    if start and end:
        if start > end:
            errors.append(f"From ({fmt_date(start)}) is later than To ({fmt_date(end)}). Showing the last 7 days instead.")
            start = end = None
        elif end > today:
            end = today
        elif (end - start).days > MAX_DAYS:
            errors.append("Choose at most one year at a time.")
            start = end = None
    if not (start and end):
        start, end = today - timedelta(days=6), today
    f.update(start=start, end=end, active=bool(f["q"] or f["source"] or f["product"]))
    return f, errors


def history(store_id, args):
    """Everything the page and the CSV need, computed from the saved sale records."""
    store = db.session.get(Store, store_id)
    today = datetime.now(ZoneInfo(store.timezone)).date()
    f, errors = read_filters(args, today)
    lo, hi = utc_bounds(f["start"], f["end"] + timedelta(days=1), store.timezone)
    query = (select(Sale, Product, Location, User, Operation)
             .join(Product, (Product.id == Sale.product_id) & (Product.store_id == Sale.store_id))
             .join(Location, (Location.id == Sale.location_id) & (Location.store_id == Sale.store_id))
             .join(User, (User.id == Sale.actor_id) & (User.store_id == Sale.store_id))
             .join(Operation, (Operation.id == Sale.operation_id) & (Operation.store_id == Sale.store_id))
             .where(Sale.store_id == store_id, Sale.effective_at >= lo, Sale.effective_at < hi))
    if f["q"]:
        like = f"%{f['q'].lower()}%"
        query = query.where(or_(func.lower(Product.name).like(like), func.lower(Product.sku).like(like)))
    if f["product"]:
        query = query.where(Sale.product_id == f["product"])
    rows = []
    for sale, product, location, user, op in db.session.execute(query.order_by(Sale.effective_at.desc(), Sale.id.desc())):
        source = source_of(op)
        if f["source"] and source != f["source"]:
            continue
        rows.append(dict(sale=sale, product=product, location=location, user=user, op=op, source=source,
                         source_label=SOURCES[source], reference=reference_of(op, source),
                         amount=sale.quantity * sale.price_cents))
    by_product = {}
    for r in rows:
        p = by_product.setdefault(r["product"].id, dict(product=r["product"], quantity=0, revenue=0, sales=0))
        p["quantity"] += r["sale"].quantity
        p["revenue"] += r["amount"]
        p["sales"] += 1
    products = list(by_product.values())
    key = {"revenue": lambda p: (-p["revenue"], p["product"].name.lower()),
           "quantity": lambda p: (-p["quantity"], p["product"].name.lower()),
           "name": lambda p: p["product"].name.lower()}[f["sort"]]
    products.sort(key=key)
    units = sorted({p["product"].unit for p in products})
    same_unit = len(units) == 1  # only then is one "items sold" total meaningful
    summary = dict(revenue=sum(r["amount"] for r in rows), sales=len(rows), products=len(products),
                   item_total=sum(p["quantity"] for p in products) if same_unit else None,
                   unit=units[0] if same_unit else None, unit_list=units)
    focus = by_product.get(f["product"]) if f["product"] else None
    return dict(filters=f, errors=errors, rows=rows, products=products, summary=summary, today=today,
                zone=store.timezone, range_label=fmt_range(f["start"], f["end"]), focus=focus,
                includes_today=f["end"] == today)
