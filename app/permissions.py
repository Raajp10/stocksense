"""Settings → Staff permissions: the owner chooses what each staff member can see and do (services/access.py)."""
from uuid import uuid4
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select, func
from .extensions import db
from .models import User, Operation
from .routes import owner_required, fail
from .services.access import PERMISSIONS, DEFAULTS, OWNER_ONLY, granted, clean
from .services.common import DomainError, lock_store

access = Blueprint("access", __name__)
ALWAYS = ("Find products, scan and see stock levels and locations", "Record sales and stock used in the store",
          "Receive, move and throw away stock; refill shelves", "Count stock (an owner approves corrections)")


def _staff():
    """Check whether the user has the staff role."""
    return db.session.scalars(select(User).where(User.store_id == current_user.store_id, User.role == "staff")
                              .order_by(User.active.desc(), func.lower(User.name))).all()


def _history(person_ids):
    """Latest permission change per person: who changed it, when, and what was turned on or off."""
    ops = db.session.scalars(select(Operation).where(Operation.store_id == current_user.store_id, Operation.kind == "permissions")
                             .order_by(Operation.id.desc()).limit(200)).all()
    names = dict(db.session.execute(select(User.id, User.name).where(User.store_id == current_user.store_id)).all())
    latest = {}
    for op in ops:
        pid = (op.result or {}).get("user_id")
        if pid in person_ids and pid not in latest:
            latest[pid] = dict(op=op, by=names.get(op.actor_id, "Someone"), on=", ".join(PERMISSIONS[k][0] for k in op.result.get("turned_on", []) if k in PERMISSIONS),
                               off=", ".join(PERMISSIONS[k][0] for k in op.result.get("turned_off", []) if k in PERMISSIONS))
    return latest


@access.get("/settings/staff-permissions")
@owner_required
def permissions():
    """Return the permissions available to this store user."""
    people = _staff()
    return render_template("staff_permissions.html", people=people, granted={p.id: granted(p) for p in people},
                           permissions=PERMISSIONS, defaults=DEFAULTS, always=ALWAYS, owner_only=OWNER_ONLY,
                           history=_history({p.id for p in people}), saved=request.args.get("saved", type=int))


@access.post("/settings/staff-permissions/<int:ident>")
@owner_required
def save(ident):
    """Save the requested permission settings."""
    try:
        actor = lock_store(current_user, owner=True)
        person = db.session.scalar(select(User).where(User.id == ident, User.store_id == actor.store_id))
        if person is None or person.role != "staff":
            raise DomainError("Choose a staff account. Owners can always see everything.")
        before = granted(person)
        reset = request.form.get("reset") == "standard"
        person.permissions = None if reset else clean(request.form.getlist("permission"))  # None = standard staff access
        after = granted(person)
        on, off = sorted(after - before), sorted(before - after)
        if on or off or reset:
            # Audit trail: who changed whose access, and what changed (shown on this page).
            db.session.add(Operation(store_id=actor.store_id, token="perm-" + uuid4().hex, fingerprint=uuid4().hex, kind="permissions",
                                     actor_id=actor.id, result=dict(user_id=person.id, turned_on=on, turned_off=off)))
        db.session.commit()
        label = lambda keys: ", ".join(PERMISSIONS[k][0] for k in keys)
        changes = "; ".join(bit for bit in ((f"turned on {label(on)}" if on else ""), (f"turned off {label(off)}" if off else "")) if bit)
        flash(f"Saved {person.name}'s access" + (f": {changes}." if changes else " (no changes).")
              + " It applies on their next page.", "success")
        return redirect(url_for("access.permissions", saved=person.id) + f"#person-{person.id}")
    except DomainError as exc:
        db.session.rollback()
        fail(exc)
        return redirect(url_for("access.permissions"))
