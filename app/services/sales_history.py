"""Sales history: one set of filters for the summary cards, the product breakdown, recent sales and the CSV.

Revenue definition (services/revenue.py, the same on Overview, in every CSV and in Ask StockSense):
sales in the dates (quantity × the price saved on the sale − its discount) minus refunds given in the dates.
Before tax. Stock used in the store, waste and count corrections change stock only, never revenue.

Source of a sale, saved on the sale: Imported (a till report), Scan (Scan & update) or Manual (the sales screen).
Sales recorded before the source was saved show "Not recorded" rather than a guess.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, or_
from ..extensions import db
from ..models import Sale, SaleRefund, Product, Location, User, Operation, Store, StockMovement
from .reorder import utc_bounds
from .revenue import sale_amount, refunded

SOURCES = {"manual": "Manual", "scan": "Scan", "imported": "Imported", "unknown": "Not recorded"}
SORTS = {"revenue": "Revenue", "quantity": "Quantity sold", "name": "Product name"}
MAX_DAYS = 366
RECENT = 10


def fmt_date(d):
    """Format a business date for sales history."""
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


def reference_of(op, source):
    """Return the source reference associated with a sale."""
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
    """Everything the page and the CSV need, computed from the saved sale and refund records."""
    store = db.session.get(Store, store_id)
    today = datetime.now(ZoneInfo(store.timezone)).date()
    f, errors = read_filters(args, today)
    lo, hi = utc_bounds(f["start"], f["end"] + timedelta(days=1), store.timezone)

    def narrow(query, product_col):
        """Filter the sales records to the requested scope."""
        if f["q"]:
            like = f"%{f['q'].lower()}%"
            query = query.where(or_(func.lower(Product.name).like(like), func.lower(Product.sku).like(like)))
        if f["product"]:
            query = query.where(product_col == f["product"])
        if f["source"]:
            query = query.where(Sale.source == f["source"])
        return query

    joins = lambda q, model: (q.join(Product, (Product.id == model.product_id) & (Product.store_id == model.store_id))
                              .join(User, (User.id == model.actor_id) & (User.store_id == model.store_id))
                              .join(Operation, (Operation.id == model.operation_id) & (Operation.store_id == model.store_id)))
    sales = narrow(joins(select(Sale, Product, Location, User, Operation), Sale)
                   .join(Location, (Location.id == Sale.location_id) & (Location.store_id == Sale.store_id))
                   .where(Sale.store_id == store_id, Sale.effective_at >= lo, Sale.effective_at < hi), Sale.product_id)
    refunds = narrow(joins(select(SaleRefund, Sale, Product, User, Operation), SaleRefund)
                     .join(Sale, (Sale.id == SaleRefund.sale_id) & (Sale.store_id == SaleRefund.store_id))
                     .where(SaleRefund.store_id == store_id, SaleRefund.created_at >= lo, SaleRefund.created_at < hi), SaleRefund.product_id)
    rows = []
    for sale, product, location, user, op in db.session.execute(sales):
        rows.append(dict(kind="sale", sale=sale, product=product, location=location, user=user, op=op, source=sale.source,
                         source_label=SOURCES.get(sale.source, "Not recorded"), reference=reference_of(op, sale.source),
                         at=sale.effective_at, quantity=sale.quantity, price=sale.price_cents,
                         discount=sale.discount_cents, amount=sale_amount(sale)))
    for refund, sale, product, user, op in db.session.execute(refunds):
        rows.append(dict(kind="refund", refund=refund, sale=sale, product=product, location=None, user=user, op=op, source=sale.source,
                         source_label=SOURCES.get(sale.source, "Not recorded"), reference=f"Refund of transaction #{sale.operation_id}",
                         at=refund.created_at, quantity=refund.quantity, price=None, discount=0, amount=-refund.amount_cents))
    rows.sort(key=lambda r: (r["at"], r["op"].id), reverse=True)
    already = refunded({r["sale"].id for r in rows if r["kind"] == "sale"})
    for r in rows:
        if r["kind"] == "sale":
            r["refunded_units"], r["refunded_cents"] = already.get(r["sale"].id, (0, 0))
    by_product = {}
    for r in rows:
        p = by_product.setdefault(r["product"].id, dict(product=r["product"], quantity=0, revenue=0, sales=0, refunds=0, refunded_units=0))
        p["revenue"] += r["amount"]
        if r["kind"] == "sale":
            p["quantity"] += r["quantity"]
            p["sales"] += 1
        else:
            p["refunds"] += -r["amount"]
            p["refunded_units"] += r["quantity"]
    products = list(by_product.values())
    key = {"revenue": lambda p: (-p["revenue"], p["product"].name.lower()),
           "quantity": lambda p: (-p["quantity"], p["product"].name.lower()),
           "name": lambda p: p["product"].name.lower()}[f["sort"]]
    products.sort(key=key)
    units = sorted({p["product"].unit for p in products if p["quantity"]})
    same_unit = len(units) == 1  # only then is one "items sold" total meaningful
    sold = [r for r in rows if r["kind"] == "sale"]
    summary = dict(revenue=sum(r["amount"] for r in rows), sales=len(sold), products=sum(1 for p in products if p["quantity"]),
                   gross=sum(r["quantity"] * r["price"] for r in sold), discounts=sum(r["discount"] for r in sold),
                   refunds=sum(-r["amount"] for r in rows if r["kind"] == "refund"),
                   refund_count=sum(1 for r in rows if r["kind"] == "refund"),
                   item_total=sum(p["quantity"] for p in products) if same_unit else None,
                   unit=units[0] if same_unit else None, unit_list=units)
    focus = by_product.get(f["product"]) if f["product"] else None
    return dict(filters=f, errors=errors, rows=rows, products=products, summary=summary, today=today,
                zone=store.timezone, range_label=fmt_range(f["start"], f["end"]), focus=focus,
                includes_today=f["end"] == today, used=used_in_store(store_id, lo, hi, f))


def used_in_store(store_id, lo, hi, f):
    """Stock used in the store in the same dates (cups, beans, syrups): shown beside sales, never part of revenue."""
    if f["source"]:
        return []
    query = (select(Product, func.sum(-StockMovement.delta)).join(Product, (Product.id == StockMovement.product_id) & (Product.store_id == StockMovement.store_id))
             .where(StockMovement.store_id == store_id, StockMovement.kind == "use", StockMovement.created_at >= lo, StockMovement.created_at < hi)
             .group_by(Product.id).order_by(func.lower(Product.name)))
    if f["q"]:
        like = f"%{f['q'].lower()}%"
        query = query.where(or_(func.lower(Product.name).like(like), func.lower(Product.sku).like(like)))
    if f["product"]:
        query = query.where(Product.id == f["product"])
    return [dict(product=p, quantity=int(q)) for p, q in db.session.execute(query)]
