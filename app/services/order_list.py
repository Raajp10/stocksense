"""Purchase order list: filters (search, supplier, status, inclusive created dates), sorting, overdue and next action.

Dates are compared in the store's time zone, so "Created from Dec 1 to Dec 8" includes everything created on
both of those local days.
"""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select
from ..extensions import db
from ..models import PurchaseOrder, Supplier
from .orders import stage
from .order_activity import totals

STATUSES = ["Draft", "Awaiting sending", "Ordered", "Partially received", "Received", "Closed (rest cancelled)", "Cancelled"]
SORTS = {"recent": "Most recent activity", "action": "Needs action first", "number": "Order number (newest)"}
_ACTION_RANK = {"Draft": 1, "Awaiting sending": 2, "Partially received": 3, "Ordered": 4}


def fmt_date(value):
    """The store's date format everywhere on these pages: 'Dec 8, 2026'."""
    return f"{value:%b} {value.day}, {value.year}" if value else ""


def local(dt, zone):
    """Convert an order timestamp to the store’s local time."""
    return dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))


def read_filters(args):
    """Validated filters from the query string, plus any errors to show beside them."""
    f = dict(q=args.get("q", "").strip()[:100], supplier=args.get("supplier", "").strip(),
             status=args.get("status", "").strip(), start=None, end=None, sort=args.get("sort", "recent"))
    errors = []
    if f["status"] not in STATUSES:
        f["status"] = ""
    if f["sort"] not in SORTS:
        f["sort"] = "recent"
    f["supplier"] = int(f["supplier"]) if f["supplier"].isdigit() else None
    for key, label in (("start", "Created from"), ("end", "To")):
        raw = args.get(key, "").strip()
        if raw:
            try:
                f[key] = date.fromisoformat(raw)
            except ValueError:
                errors.append(f"{label} isn't a valid date.")
    f["raw_start"], f["raw_end"] = f["start"], f["end"]  # what the owner typed, for the date hints
    if f["start"] and f["end"] and f["start"] > f["end"]:
        errors.append(f"Created from ({fmt_date(f['start'])}) is after To ({fmt_date(f['end'])}). "
                      "Choose a start date on or before the end date.")
        f["start"] = f["end"] = None  # don't silently show an empty list for an impossible range
    f["active"] = bool(f["q"] or f["supplier"] or f["status"] or args.get("start") or args.get("end"))
    return f, errors


def matches_search(order, supplier_name, term):
    """'12', '#0012' and '0012' find order 12; any part of the supplier name matches too."""
    term = term.strip().lower()
    if not term:
        return True
    number = term.lstrip("#")
    if number.isdigit() and int(number) == order.id:
        return True
    return term in supplier_name.lower() or (number.isdigit() and number in f"{order.id:04d}")


def last_activity(order):
    """When something last happened to the order: newest of its activity log and its own timestamps (UTC, naive)."""
    moments = [t for t in (order.created_at, order.approved_at, order.sent_at, order.received_at) if t]
    for entry in (order.details or {}).get("events", []):
        try:
            when = datetime.fromisoformat(entry.get("at", ""))
            moments.append(when.astimezone(timezone.utc).replace(tzinfo=None) if when.tzinfo else when)
        except (TypeError, ValueError):
            pass
    return max(moments)


def outstanding(order):
    """Count units on this order that have not been received or cancelled."""
    return sum(i.outstanding for i in order.items)


def is_overdue(order, today):
    """Overdue only when a confirmed delivery date has passed and units are still expected. No date, never overdue."""
    return bool(order.status == "approved" and order.expected_on and order.expected_on < today and outstanding(order) > 0)


def next_action(order, status, owner):
    """The one thing to do next, for this person."""
    if status == "Draft":
        return "Review draft" if owner else "View draft"
    if status == "Awaiting sending":
        return "Prepare order" if owner else "View order"
    if status in ("Ordered", "Partially received"):
        return "Receive delivery"
    return "View order"


def estimate_note(t):
    """Explain which costs or charges are missing from an estimate."""
    if t["missing"]:
        return f"{t['missing']} item{'s' if t['missing'] != 1 else ''} without a cost"
    return "Estimated · excludes tax" + (" & shipping" if t["shipping"] is None else " · includes shipping")


def list_rows(store_id, zone, args, owner):
    """Everything the list page shows. Returns (rows, filters, errors, total_count, suppliers)."""
    f, errors = read_filters(args)
    suppliers = {s.id: s for s in db.session.scalars(select(Supplier).where(Supplier.store_id == store_id))}
    orders = db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.store_id == store_id)).all()
    today = datetime.now(ZoneInfo(zone)).date()
    rows = []
    for o in orders:
        supplier = suppliers[o.supplier_id]
        status = stage(o)
        created = local(o.created_at, zone)
        if not matches_search(o, supplier.name, f["q"]):
            continue
        if f["supplier"] and o.supplier_id != f["supplier"]:
            continue
        if f["status"] and status != f["status"]:
            continue
        if f["start"] and created.date() < f["start"] or f["end"] and created.date() > f["end"]:
            continue
        t = totals(o)
        overdue = is_overdue(o, today)
        rows.append(dict(order=o, supplier=supplier, status=status, created=created, overdue=overdue,
                         activity=last_activity(o), estimate=t, estimate_note=estimate_note(t),
                         action=next_action(o, status, owner)))
    if f["sort"] == "number":
        rows.sort(key=lambda r: -r["order"].id)
    elif f["sort"] == "action":
        rows.sort(key=lambda r: (0 if r["overdue"] else _ACTION_RANK.get(r["status"], 9), -r["activity"].timestamp(), -r["order"].id))
    else:
        rows.sort(key=lambda r: (r["activity"], r["order"].id), reverse=True)
    return rows, f, errors, len(orders), suppliers
