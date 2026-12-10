"""Stock locations: what is where, how much room is left, and the owner's location settings.

Capacity is only ever what the owner configured:
- Location.capacity_slots: how many product slots a place has. A product with stock there uses
  LocationProduct.slots of them (1 unless the owner says a wide item needs more).
- LocationSpace.capacity: how many units of ONE product fit at ONE place, in that product's own unit.
Units of different products are never added together, and nothing is guessed when capacity is not set.
"""
import re
from sqlalchemy import select, func, or_
from ..extensions import db
from ..models import (Location, LocationSpace, LocationProduct, Product, ShelfRule, StockBalance, StockMovement,
                      StockTransfer, Sale, PurchaseOrder, PurchaseOrderItem, StockCountRequest, CountSession,
                      CountSessionLine, User)
from .common import DomainError, units

# Owner-facing place types -> the coarse kind the rest of the app uses (refills, sorting, receiving defaults).
PLACE_TYPES = {"shelf": ("Shelf", "shelf"), "display": ("Display", "shelf"), "fridge": ("Fridge", "general"),
               "freezer": ("Freezer", "general"), "backroom": ("Backroom", "backroom"), "bin": ("Bin", "general"),
               "other": ("Other", "general")}
STATUSES = {"active": "Active", "unavailable": "Unavailable"}
STORAGE = {"ambient": "room-temperature", "chilled": "chilled", "frozen": "frozen"}
# Which place types suit each storage need. "other" places are never flagged: we don't know what they are.
SUITS = {"chilled": {"fridge"}, "frozen": {"freezer"}, "ambient": {"shelf", "display", "backroom", "bin"}}


def place_type(loc):
    """The owner's place type for a location (older locations fall back to their kind)."""
    if loc.place_type in PLACE_TYPES:
        return loc.place_type
    return {"shelf": "shelf", "backroom": "backroom"}.get(loc.kind, "other")


def type_label(loc):
    """Return a readable label for this location type."""
    return PLACE_TYPES[place_type(loc)][0]


def storage_problem(product, loc):
    """A short warning when a product's storage need doesn't suit a place (e.g. chilled milk on a dry shelf)."""
    need, kind = product.storage, place_type(loc)
    if need not in SUITS or kind == "other" or kind in SUITS[need]:
        return None
    return f"Needs {STORAGE[need]} storage; {loc.code} is a {PLACE_TYPES[kind][0].lower()}."


def spaces(store_id):
    """{(product_id, location_id): configured capacity in the product's unit}."""
    return {(p, l): c for p, l, c in db.session.execute(select(LocationSpace.product_id, LocationSpace.location_id,
        LocationSpace.capacity).where(LocationSpace.store_id == store_id))}


def plans(store_id):
    """{(product_id, location_id): LocationProduct} - assigned products with their levels and slot needs."""
    return {(r.product_id, r.location_id): r for r in db.session.scalars(
        select(LocationProduct).where(LocationProduct.store_id == store_id))}


def page_data(store_id, archived=False):
    """Locations with their products (stock, space, levels, status) for the Stock locations page."""
    locations = db.session.scalars(select(Location).where(Location.store_id == store_id, Location.archived.is_(archived))
                                   .order_by(Location.kind != 'shelf', Location.code)).all()
    products = {p.id: p for p in db.session.scalars(select(Product).where(Product.store_id == store_id,
                                                                              Product.archived.is_(False)))}
    stock = {(p, l): q for p, l, q in db.session.execute(select(StockBalance.product_id, StockBalance.location_id,
        StockBalance.quantity).where(StockBalance.store_id == store_id))}
    space, plan = spaces(store_id), plans(store_id)
    rules = {(p, l): t for p, l, t in db.session.execute(select(ShelfRule.product_id, ShelfRule.shelf_id, ShelfRule.target)
                                                          .where(ShelfRule.store_id == store_id))}
    totals = {}
    for (pid, _), q in stock.items():
        totals[pid] = totals.get(pid, 0) + q
    names = {l.id: l for l in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    groups = []
    for loc in locations:
        # A product belongs on this location's list when it has stock here, or the owner planned it here.
        ids = {pid for (pid, lid), q in stock.items() if lid == loc.id and q} | \
              {pid for (pid, lid) in space if lid == loc.id} | {pid for (pid, lid) in rules if lid == loc.id} | \
              {pid for (pid, lid) in plan if lid == loc.id}
        items = []
        for pid in ids:
            product = products.get(pid)
            if not product:
                continue
            qty = stock.get((pid, loc.id), 0)
            cap = space.get((pid, loc.id))
            p = plan.get((pid, loc.id))
            minimum = p.minimum if p else None
            target = (p.target if p and p.target else None) or rules.get((pid, loc.id))
            if qty == 0:
                status = ('out', 'Out of stock here')
            elif minimum is not None and qty < minimum:
                status = ('low', f'Below minimum of {minimum}')
            elif totals.get(pid, 0) <= product.reorder_level:
                status = ('low', 'Low stock')
            elif target and qty < target:
                status = ('low', f'Below target of {target}')
            else:
                status = None
            items.append({'product': product, 'qty': qty, 'capacity': cap, 'status': status,
                          'unsuitable': storage_problem(product, loc),
                          'free': None if cap is None else cap - qty, 'minimum': minimum, 'target': target,
                          'slots': p.slots if p else 1, 'refill': max(target - qty, 0) if target else 0})
        items.sort(key=lambda i: i['product'].name.lower())
        used = sum(i['slots'] for i in items if i['qty'] > 0)
        groups.append({'location': loc, 'items': items, 'used_slots': used, 'type': type_label(loc),
                       'parent': names.get(loc.parent_id),
                       'free_slots': None if loc.capacity_slots is None else loc.capacity_slots - used})
    return groups, stock, space


def used_slots(store_id, location_id):
    """Product slots in use at a place: each stocked product counts its slot need (default 1)."""
    stocked = db.session.scalars(select(StockBalance.product_id).where(StockBalance.store_id == store_id,
        StockBalance.location_id == location_id, StockBalance.quantity > 0)).all()
    need = {r.product_id: r.slots for r in db.session.scalars(select(LocationProduct).where(
        LocationProduct.store_id == store_id, LocationProduct.location_id == location_id))}
    return sum(need.get(pid, 1) for pid in stocked)


def room_problem(store_id, product, location_id, adding):
    """Why `adding` more units of `product` would not fit at a place, or None when it fits / nothing is configured."""
    now = db.session.scalar(select(StockBalance.quantity).where(StockBalance.store_id == store_id,
        StockBalance.product_id == product.id, StockBalance.location_id == location_id)) or 0
    cap = spaces(store_id).get((product.id, location_id))
    if cap is not None and now + adding > cap:
        return (f"Only room for {units(max(cap - now, 0), product.unit)} there "
                f"({now} of {cap} {product.unit} spaces used).")
    loc = db.session.get(Location, location_id)
    if now == 0 and adding > 0 and loc and loc.capacity_slots:
        plan = db.session.scalar(select(LocationProduct).where(LocationProduct.store_id == store_id,
            LocationProduct.product_id == product.id, LocationProduct.location_id == location_id))
        need, used = (plan.slots if plan else 1), used_slots(store_id, location_id)
        if used + need > loc.capacity_slots:
            return (f"{loc.code} has no free product slot ({used} of {loc.capacity_slots} used; "
                    f"{product.name} needs {need}).")
    return None


def check_room(store_id, product, location_id, adding, override_reason=None, is_owner=False):
    """Refuse to overfill a place. Only the owner may go over, and must say why (the reason is kept in history).
    Returns the text to add to the movement's reason when an override was used."""
    problem = room_problem(store_id, product, location_id, adding)
    if not problem:
        return ""
    if not is_owner:
        raise DomainError(problem + " Lower the quantity, or ask the owner to approve going over.")
    if not override_reason:
        raise DomainError(problem + " Lower the quantity, or tick “Go over capacity” and give a reason.")
    return f" · Over capacity: {override_reason}"


def set_capacity(store_id, location_id, slots=None, product_id=None, space=None, commit=True):
    """Owner: set or clear a location's product slots and/or one product's space there (blank clears)."""
    loc = _active(store_id, location_id)
    if slots is not None:
        loc.capacity_slots = slots or None
    if product_id is not None and space is not None:
        _product(store_id, product_id)
        row = db.session.scalar(select(LocationSpace).where(LocationSpace.store_id == store_id,
            LocationSpace.product_id == product_id, LocationSpace.location_id == location_id))
        if space:
            if row:
                row.capacity = space
            else:
                db.session.add(LocationSpace(store_id=store_id, product_id=product_id, location_id=location_id, capacity=space))
        elif row:
            db.session.delete(row)
    if commit:
        db.session.commit()
    return loc


def set_plan(store_id, location_id, product_id, minimum=None, target=None, slots=1, space=None, remove=False):
    """Owner: assign a product to a place with optional minimum/target levels, slot need and space (0 clears space)."""
    loc = _active(store_id, location_id)
    product = _product(store_id, product_id)
    row = db.session.scalar(select(LocationProduct).where(LocationProduct.store_id == store_id,
        LocationProduct.product_id == product_id, LocationProduct.location_id == location_id))
    if remove:
        if db.session.scalar(select(StockBalance.quantity).where(StockBalance.store_id == store_id,
                StockBalance.product_id == product_id, StockBalance.location_id == location_id)):
            raise DomainError(f"{product.name} still has stock at {loc.code}. Move it out before unassigning.")
        if row:
            db.session.delete(row)
        set_capacity(store_id, location_id, product_id=product_id, space=0, commit=False)
        db.session.commit()
        return loc, product
    if minimum is not None and target is not None and minimum > target:
        raise DomainError("The minimum can't be higher than the target.")
    if space and target and target > space:
        raise DomainError(f"The target ({target}) is more than fits there ({space}).")
    if not row:
        row = LocationProduct(store_id=store_id, product_id=product_id, location_id=location_id)
        db.session.add(row)
    row.minimum, row.target, row.slots = minimum, target, slots or 1
    if space is not None:
        set_capacity(store_id, location_id, product_id=product_id, space=space, commit=False)
    db.session.commit()
    return loc, product


def _active(store_id, location_id):
    """Check whether the location is active and usable."""
    loc = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == location_id,
                                                   Location.archived.is_(False)))
    if not loc:
        raise DomainError("Choose a location.")
    return loc


def _product(store_id, product_id):
    """Load a store-scoped product for the location plan."""
    product = db.session.scalar(select(Product).where(Product.store_id == store_id, Product.id == product_id,
                                                      Product.archived.is_(False)))
    if not product:
        raise DomainError("Choose a product.")
    return product


def save_location(store_id, loc, values):
    """Create (loc=None) or edit a location from cleaned form values. Returns the location (not committed)."""
    code = values["code"].strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 ._-]{0,39}", code):
        raise DomainError("Use a short code of letters, numbers, dots or dashes, such as A-02.")
    if values["place_type"] not in PLACE_TYPES:
        raise DomainError("Choose what kind of place this is.")
    if values["status"] not in STATUSES:
        raise DomainError("Choose Active or Unavailable.")
    clash = db.session.scalar(select(Location).where(Location.store_id == store_id, func.upper(Location.code) == code))
    if clash and (loc is None or clash.id != loc.id):
        raise DomainError(f"Code {code} is already used by {clash.name}{' (archived)' if clash.archived else ''}.")
    parent_id = values.get("parent_id")
    if parent_id:
        parent = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == parent_id,
                                                          Location.archived.is_(False)))
        if not parent:
            raise DomainError("Choose an active parent location.")
        seen, step = set(), parent
        while step:  # walk up: a place can't sit inside itself or its own children
            if loc is not None and step.id == loc.id:
                raise DomainError("A location can't be inside itself or one of its own sub-locations.")
            if step.id in seen:
                break
            seen.add(step.id)
            step = db.session.get(Location, step.parent_id) if step.parent_id else None
    if loc is None:
        loc = Location(store_id=store_id)
        db.session.add(loc)
    loc.name, loc.code, loc.place_type = values["name"], code, values["place_type"]
    loc.kind = PLACE_TYPES[values["place_type"]][1]
    loc.description, loc.directions = values["description"], values["directions"]
    loc.parent_id, loc.status = parent_id or None, values["status"]
    return loc


def archive_problem(store_id, location_id):
    """Why this location can't be archived yet, or None. Archiving keeps all history."""
    sid = store_id
    if db.session.scalar(select(StockBalance.id).where(StockBalance.store_id == sid, StockBalance.location_id == location_id,
                                                      StockBalance.quantity > 0).limit(1)):
        return "It still has stock. Move the stock somewhere else first."
    if db.session.scalar(select(CountSessionLine.id).join(CountSession, CountSession.id == CountSessionLine.session_id).where(
            CountSession.store_id == sid, CountSession.status.in_(['counting', 'submitted']),
            CountSessionLine.location_id == location_id).limit(1)):
        return "A stock review sheet is still open for it. Finish or cancel that review first."
    if db.session.scalar(select(StockCountRequest.id).where(StockCountRequest.store_id == sid,
            StockCountRequest.location_id == location_id, StockCountRequest.status == "pending").limit(1)):
        return "A count for it is waiting for approval. Approve or reject it first."
    if db.session.scalar(select(PurchaseOrderItem.id).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id).where(
            PurchaseOrder.store_id == sid, PurchaseOrder.status.in_(["draft", "approved"]),
            PurchaseOrderItem.destination_id == location_id).limit(1)):
        return "An open purchase order is set to deliver there. Change or receive that order first."
    if db.session.scalar(select(ShelfRule.id).where(ShelfRule.store_id == sid, or_(ShelfRule.shelf_id == location_id,
            ShelfRule.source_id == location_id)).limit(1)):
        return "A shelf refill rule uses it. Remove that rule in Refill shelves first."
    if db.session.scalar(select(Location.id).where(Location.store_id == sid, Location.parent_id == location_id,
                                                   Location.archived.is_(False)).limit(1)):
        return "Other locations sit inside it. Archive or move those first."
    return None


def delete_problem(store_id, location_id):
    """Why this archived location can't be deleted for good, or None. Only never-used places can go."""
    checks = [
        (StockMovement, StockMovement.location_id), (StockBalance, StockBalance.location_id),
        (Sale, Sale.location_id), (StockCountRequest, StockCountRequest.location_id),
        (CountSessionLine, CountSessionLine.location_id), (PurchaseOrderItem, PurchaseOrderItem.destination_id),
        (StockTransfer, StockTransfer.source_id), (StockTransfer, StockTransfer.destination_id),
        (ShelfRule, ShelfRule.shelf_id), (ShelfRule, ShelfRule.source_id),
    ]
    for model, ref in checks:
        if db.session.scalar(select(model.id).where(model.store_id == store_id, ref == location_id).limit(1)):
            return "It has stock history, so it stays archived to keep your records complete."
    if db.session.scalar(select(Location.id).where(Location.store_id == store_id, Location.parent_id == location_id).limit(1)):
        return "Other locations sit inside it."
    return None


def delete_location(store_id, location_id):
    """Permanently remove an archived, never-used location (and its capacity/assignment settings). Not committed."""
    loc = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == location_id))
    if not loc or not loc.archived:
        raise DomainError("Archive the location before deleting it.")
    problem = delete_problem(store_id, location_id)
    if problem:
        raise DomainError(f"Can't delete {loc.code}: {problem}")
    for model in (LocationSpace, LocationProduct):
        for row in db.session.scalars(select(model).where(model.store_id == store_id, model.location_id == location_id)):
            db.session.delete(row)
    db.session.flush()  # settings rows go first, or the foreign keys would refuse the location's delete
    code, image = loc.code, loc.image_key
    db.session.delete(loc)
    return code, image


UNDO_PREFIX = "Undo of move #"


def _undone_ops(store_id):
    """Operation ids of moves that have already been undone."""
    out = set()
    for reason in db.session.scalars(select(StockMovement.reason).where(
            StockMovement.store_id == store_id, StockMovement.reason.like(UNDO_PREFIX + "%"))):
        head = reason[len(UNDO_PREFIX):].split(" ", 1)[0]
        if head.isdigit():
            out.add(int(head))
    return out


def history(store_id, location_id, limit=200):
    """Recent ledger rows at one place, newest first, with whether a move can still be undone."""
    rows = db.session.execute(select(StockMovement, Product, User.name).join(
        Product, Product.id == StockMovement.product_id).join(User, User.id == StockMovement.actor_id).where(
        StockMovement.store_id == store_id, StockMovement.location_id == location_id)
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc()).limit(limit)).all()
    ops = {m.operation_id for m, _, _ in rows if m.kind == "transfer"}
    transfers = {t.operation_id: t for t in db.session.scalars(select(StockTransfer).where(
        StockTransfer.store_id == store_id, StockTransfer.operation_id.in_(ops)))} if ops else {}
    undone = _undone_ops(store_id)
    codes = {l.id: l.code for l in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    out = []
    for m, product, who in rows:
        t = transfers.get(m.operation_id)
        is_undo = m.reason.startswith(UNDO_PREFIX)
        out.append({"movement": m, "product": product, "who": who, "transfer": t,
                    "route": f"{codes.get(t.source_id)} → {codes.get(t.destination_id)}" if t else "",
                    "undone": m.operation_id in undone, "can_undo": bool(t) and not is_undo and m.operation_id not in undone})
    return out


def undo_payload(store_id, operation_id):
    """Ledger payload that reverses one earlier move (stock goes back where it came from)."""
    t = db.session.scalar(select(StockTransfer).where(StockTransfer.store_id == store_id,
                                                      StockTransfer.operation_id == operation_id))
    if not t:
        raise DomainError("Only moves between places can be undone here.")
    if operation_id in _undone_ops(store_id):
        raise DomainError("That move was already undone.")
    if db.session.scalar(select(StockMovement.id).where(StockMovement.store_id == store_id,
            StockMovement.operation_id == operation_id, StockMovement.reason.like(UNDO_PREFIX + "%")).limit(1)):
        raise DomainError("That entry is itself an undo.")
    product = db.session.get(Product, t.product_id)
    here = db.session.scalar(select(StockBalance.quantity).where(StockBalance.store_id == store_id,
        StockBalance.product_id == t.product_id, StockBalance.location_id == t.destination_id)) or 0
    if here < t.quantity:
        dest = db.session.get(Location, t.destination_id)
        raise DomainError(f"Only {units(here, product.unit)} of {product.name} left at {dest.code}, "
                          f"so the move of {t.quantity} can't be undone.")
    source = db.session.get(Location, t.source_id)
    if source.archived:
        raise DomainError(f"{source.code} is archived. Restore it before undoing this move.")
    return product, {"product_id": t.product_id, "quantity": t.quantity, "location_id": t.destination_id,
                     "destination_id": t.source_id, "reason": f"{UNDO_PREFIX}{operation_id} (stock returned)"}
