"""Supplier records: form validation, likely-duplicate warnings, an activity log and what archiving affects.

The reorder formula reads lead_time_days + safety_days straight from the supplier, so saving a new lead
time changes the next reorder suggestion without any extra step.
"""
import re
from sqlalchemy import select
from ..extensions import db
from ..models import Supplier, Product, PurchaseOrder, now

DEFAULT_LEAD, DEFAULT_SAFETY = 3, 2     # store defaults used when the owner leaves the field blank
EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"[0-9+()./\s-]{3,40}(\s*(x|ext\.?)\s*\d{1,6})?", re.I)
FIELDS = [("name", "Name"), ("contact", "Contact person"), ("email", "Email"), ("phone", "Phone"),
          ("lead_time_days", "Lead time (days)"), ("safety_days", "Safety days"), ("address", "Address"), ("notes", "Notes")]
LIMITS = {"name": 100, "contact": 250, "email": 150, "phone": 60, "address": 500, "notes": 1000}
_NOISE = {"the", "and", "co", "company", "inc", "llc", "ltd", "limited", "corp", "corporation", "plc", "gmbh"}


def name_key(name):
    """'The Fresh Dairy Co.' and 'fresh dairy' compare equal: lower case, no punctuation or company suffixes."""
    words = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()
    return " ".join(w for w in words if w not in _NOISE) or " ".join(words)


def similar(store_id, name, exclude=None):
    """Suppliers in this store (active or archived) whose name looks like the same business. Never merged automatically."""
    key = name_key(name)
    if not key:
        return []
    return [s for s in db.session.scalars(select(Supplier).where(Supplier.store_id == store_id).order_by(Supplier.name)).all()
            if s.id != exclude and name_key(s.name) == key]


def read_form(form):
    """Validate the add/edit form. Returns (values, errors) where errors maps a field to a message."""
    values, errors = {}, {}
    for key, limit in LIMITS.items():
        value = (form.get(key) or "").strip()
        if len(value) > limit:
            errors[key] = f"Use at most {limit} characters."
        values[key] = value
    if not values["name"]:
        errors["name"] = "Enter the supplier's name."
    if values["email"] and not EMAIL.fullmatch(values["email"]):
        errors["email"] = "Enter a valid email address, like orders@supplier.com."
    if values["phone"] and not PHONE.fullmatch(values["phone"]):
        errors["phone"] = "Use digits, spaces, + ( ) - and an optional extension."
    for key, default in (("lead_time_days", DEFAULT_LEAD), ("safety_days", DEFAULT_SAFETY)):
        raw = (form.get(key) or "").strip()
        if raw == "":
            values[key] = default
        elif not raw.isdigit() or int(raw) > 365:
            errors[key] = "Enter whole days from 0 to 365."
            values[key] = raw
        else:
            values[key] = int(raw)
    return values, errors


def log(supplier, actor, action, changes=None):
    """Append who did what (and the before/after of each changed field) to the supplier's activity."""
    supplier.activity = [*(supplier.activity or []), dict(action=action, actor=actor.name, actor_id=actor.id,
                                                          at=now().isoformat(timespec="seconds"), changes=changes or [])]


def differences(supplier, values):
    """Describe which supplier fields changed."""
    return [dict(field=k, label=label, before=getattr(supplier, k), after=values[k])
            for k, label in FIELDS if getattr(supplier, k) != values[k]]


def save(actor, supplier, values):
    """Create (supplier=None) or update a supplier from validated values; logs the change. Caller commits."""
    if supplier is None:
        supplier = Supplier(store_id=actor.store_id, **values)
        db.session.add(supplier)
        db.session.flush()
        log(supplier, actor, "Created", [dict(field=k, label=label, before=None, after=values[k])
                                         for k, label in FIELDS if values[k] not in ("", None)])
        return supplier, True
    changed = differences(supplier, values)
    for key, value in values.items():
        setattr(supplier, key, value)
    if changed:
        log(supplier, actor, "Edited", changed)
    return supplier, bool(changed)


def archive_effect(store_id, supplier_id):
    """What archiving would affect: active products still using it, open drafts, expected deliveries, order history."""
    products = db.session.scalars(select(Product).where(Product.store_id == store_id, Product.supplier_id == supplier_id,
                                                        Product.archived.is_(False)).order_by(Product.name)).all()
    orders = db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.store_id == store_id,
                                                            PurchaseOrder.supplier_id == supplier_id)).all()
    drafts = [o for o in orders if o.status == "draft"]
    expected = [o for o in orders if o.status == "approved"]
    problems = []
    if products:
        problems.append(f"{len(products)} active product{'s' if len(products) != 1 else ''} still use this supplier. "
                        "Choose another supplier for them (or archive them) first.")
    if drafts:
        problems.append(f"{len(drafts)} draft order{'s' if len(drafts) != 1 else ''} for this supplier "
                        f"{'are' if len(drafts) != 1 else 'is'} not finished. Approve or cancel {'them' if len(drafts) != 1 else 'it'} first.")
    return dict(products=products, drafts=drafts, expected=expected, history=len(orders), problems=problems)
