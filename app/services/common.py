"""Small helpers shared by every service: the business-error type, store-scoped lookup, write lock and number validation."""
from flask import abort
from sqlalchemy import select, update
from ..extensions import db
from ..models import Store, User


class DomainError(ValueError):
    """A business-rule failure with a message safe to show to the user (e.g. 'Insufficient stock')."""
    pass


def scoped(model, ident, store_id, active=False):
    """Fetch a record by id ONLY if it belongs to `store_id` (and is not archived when active=True). Stops cross-store access."""
    obj = db.session.scalar(select(model).where(model.id == ident, model.store_id == store_id))
    if not obj or (active and getattr(obj, "archived", False)):
        raise DomainError("Record not found or unavailable.")
    return obj


def lock_store(actor, owner=False):
    """Start a write: lock the store row, then re-check the actor is an active owner/staff (owner=True requires owner).

    Every stock-changing action calls this first, so two simultaneous requests are
    processed one after the other and can never oversell.
    """
    # A write lock is portable: SQLite locks writers; PostgreSQL locks this store row.
    # All mutations use this ordering before reading balances/status/version.
    sid, uid = actor.store_id, actor.id
    db.session.execute(update(Store).where(Store.id == sid).values(revision=Store.revision+1))
    db.session.expire_all()
    user = scoped(User, uid, sid)
    if not user.active or user.role not in ("owner", "staff") or (owner and user.role != "owner"):
        raise DomainError("This action requires an active authorized account.")
    return user


def whole(value, minimum=0, maximum=1_000_000_000):
    """Validate a form value as a whole number in [minimum, maximum] and return it as int."""
    text = str(value)
    if not text.isascii() or not text.isdigit() or not minimum <= int(text) <= maximum:
        raise DomainError(f"Enter a whole number between {minimum:,} and {maximum:,}.")
    return int(text)


# Abbreviations and words that never take a plural "s" ("12 kg", "3 dozen").
_UNCOUNTED = {"kg", "g", "mg", "lb", "lbs", "oz", "l", "ml", "cl", "dozen", "each", "ea", "pcs"}


def plural_unit(unit, count):
    """Unit word that agrees with the count: 1 carton, 97 cartons, 4 boxes, 2 kg."""
    unit = (unit or "unit").strip()
    try:
        count = abs(float(str(count).strip()))  # bill lines carry quantities as text ("1")
    except ValueError:
        return unit
    if count == 1 or not unit or unit.lower() in _UNCOUNTED or not unit[-1].isalpha() or unit.lower().endswith("s"):
        return unit
    if unit.lower().endswith(("x", "ch", "sh")):
        return unit + "es"
    if unit.lower().endswith("y") and unit[-2:-1].lower() not in "aeiou":
        return unit[:-1] + "ies"
    return unit + "s"


def units(count, unit):
    """'97 cartons', '1 carton'."""
    return f"{count} {plural_unit(unit, count)}"
