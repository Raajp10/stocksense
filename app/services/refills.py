"""Shelf refills: what to move, from where, and how much.

A refill rule says "when <product> on <shelf> reaches <refill_at> or fewer, bring it back up to <target>,
checking <preferred source> first". Suggestions are advisory: every move is rechecked when it is confirmed.

suggested = min(needed, eligible source stock, known free space at the shelf)
  needed     = max(0, target - shelf quantity)
  eligible   = stock at an active, available place (never the shelf itself)
  free space = the product's configured space at the shelf minus what is there (unknown -> not limited, but said so)
"""
from sqlalchemy import select
from ..extensions import db
from ..models import Location, LocationProduct, Product, ShelfRule, StockBalance, StockMovement, StockTransfer, User
from .common import DomainError, units
from .locations import spaces, storage_problem, used_slots, PLACE_TYPES, place_type

STATUS_LABELS = {"needs": "Needs refill", "partial": "Partial refill", "blocked": "Blocked", "met": "At target"}


def _stock(store_id):
    """Return the quantity available at the requested location."""
    return {(p, l): q for p, l, q in db.session.execute(select(StockBalance.product_id, StockBalance.location_id,
            StockBalance.quantity).where(StockBalance.store_id == store_id))}


def trigger(rule):
    """Shelf quantity at or below which a refill is suggested (older rules: anything below target)."""
    return rule.refill_at if rule.refill_at is not None else max(rule.target - 1, 0)


def suggestions(store_id, include_paused=False):
    """One row per active rule, with the suggested move and a plain-language status. Keeps the older keys
    (rule, product, destination, source, current, available, gap, suggested) for other callers."""
    places = {l.id: l for l in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    stock, space = _stock(store_id), spaces(store_id)
    minimums = {(r.product_id, r.location_id): r.minimum for r in db.session.scalars(
        select(LocationProduct).where(LocationProduct.store_id == store_id)) if r.minimum is not None}
    rows = []
    for rule in db.session.scalars(select(ShelfRule).where(ShelfRule.store_id == store_id)):
        if rule.paused and not include_paused:
            continue
        p, dest, preferred = db.session.get(Product, rule.product_id), places[rule.shelf_id], places[rule.source_id]
        if p.archived or dest.archived:
            continue
        current = stock.get((p.id, dest.id), 0)
        needed = max(0, rule.target - current)
        triggered = needed > 0 and current <= trigger(rule)
        # Eligible sources: preferred first, then any other active, available place holding this product.
        def usable(loc):
            """Check whether this place can be used for the product."""
            return not loc.archived and loc.status != "unavailable" and loc.id != dest.id
        others = sorted((l for l in places.values() if usable(l) and l.id != preferred.id
                         and stock.get((p.id, l.id), 0) > 0), key=lambda l: -stock.get((p.id, l.id), 0))
        candidates = ([preferred] if usable(preferred) else []) + others
        source = next((l for l in candidates if stock.get((p.id, l.id), 0) > 0), preferred)
        available = stock.get((p.id, source.id), 0) if usable(source) else 0
        cap = space.get((p.id, dest.id))
        fits = None if cap is None else max(cap - current, 0)
        reasons, blocked = [], ""
        if dest.status == "unavailable":
            blocked = f"{dest.code} is marked unavailable, so nothing is moved there."
        elif current == 0 and dest.capacity_slots and used_slots(store_id, dest.id) >= dest.capacity_slots:
            blocked = f"{dest.code} has no free product slot ({dest.capacity_slots} of {dest.capacity_slots} used)."
        elif triggered and fits == 0:
            blocked = f"{dest.code} is full for {p.name} ({cap} {p.unit} spaces)."
        elif triggered and available == 0:
            blocked = "No stock available to move."
        suggested = 0 if blocked or not triggered else min(needed, available, fits if fits is not None else needed)
        if suggested and suggested < needed:
            if suggested == available:
                reasons.append(f"only {units(available, p.unit)} at {source.code}")
            if fits is not None and suggested == fits:
                reasons.append(f"only room for {units(fits, p.unit)} at {dest.code}")
        if not triggered:
            status = "met"
        elif blocked:
            status = "blocked"
        elif suggested < needed:
            status = "partial"
        else:
            status = "needs"
        rows.append(dict(
            rule=rule, product=p, destination=dest, source=source, preferred=preferred, current=current,
            available=available, gap=needed, suggested=suggested, target=rule.target, refill_at=trigger(rule),
            status=status, status_label=STATUS_LABELS[status], blocked=blocked, short=needed - suggested,
            short_reason=" and ".join(reasons), capacity=cap, fits=fits, minimum=minimums.get((p.id, dest.id)),
            alternative=source.id != preferred.id, unsuitable=storage_problem(p, dest),
            sources=[(l, stock.get((p.id, l.id), 0)) for l in candidates]))
    # Shared source: several shelves drawing on the same limited stock can't all be guaranteed.
    for r in rows:
        if r["suggested"]:
            sharing = [o for o in rows if o is not r and o["suggested"] and o["product"].id == r["product"].id
                       and o["source"].id == r["source"].id]
            if sharing and sum(o["suggested"] for o in sharing) + r["suggested"] > r["available"]:
                r["shared"] = f"{r['source'].code} also supplies {', '.join(o['destination'].code for o in sharing)}; " \
                              "stock is rechecked when you confirm."
    rows.sort(key=lambda r: (r["status"] == "met", r["current"] > 0,
                             not (r["minimum"] is not None and r["current"] < r["minimum"]), -r["gap"], r["product"].name))
    return rows


def matches(row, term="", dest=None, source=None, status="open"):
    """Search (name, SKU, barcode) and filters. status 'open' = everything that still needs attention."""
    p = row["product"]
    if term and term.lower() not in f"{p.name} {p.sku} {p.barcode or ''}".lower():
        return False
    if dest and row["destination"].id != dest:
        return False
    if source and row["source"].id != source:
        return False
    if status == "open":
        return row["status"] != "met"
    return status == "all" or row["status"] == status


def save_rule(store_id, values, rule_id=None):
    """Create or edit one rule per product + shelf. Never moves stock. Returns (rule, created, merged)."""
    product = db.session.scalar(select(Product).where(Product.store_id == store_id, Product.id == values["product_id"],
                                                      Product.archived.is_(False)))
    dest = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == values["shelf_id"],
                                                    Location.archived.is_(False)))
    source = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == values["source_id"],
                                                      Location.archived.is_(False)))
    if not product or not dest or not source:
        raise DomainError("Choose an active product, shelf and source.")
    if dest.id == source.id:
        raise DomainError("The shelf and the source must be different places.")
    if place_type(dest) == "backroom":
        raise DomainError(f"{dest.code} is a backroom. Choose a shelf, display or fridge to refill.")
    target, refill_at = values["target"], values["refill_at"]
    if target < 1:
        raise DomainError("The target must be at least 1.")
    if refill_at < 0 or refill_at >= target:
        raise DomainError(f"Refill when it reaches a number below the target (0 to {target - 1}).")
    cap = spaces(store_id).get((product.id, dest.id))
    if cap is not None and target > cap:
        raise DomainError(f"The target ({target}) is more than fits at {dest.code} ({cap} {product.unit} spaces).")
    for loc in (dest, source):
        problem = storage_problem(product, loc)
        if problem:
            raise DomainError(f"{product.name} can't be kept there. {problem}")
    rule = db.session.scalar(select(ShelfRule).where(ShelfRule.store_id == store_id, ShelfRule.id == rule_id)) if rule_id else None
    same = db.session.scalar(select(ShelfRule).where(ShelfRule.store_id == store_id, ShelfRule.product_id == product.id,
                                                     ShelfRule.shelf_id == dest.id))
    if rule_id and not rule:
        raise DomainError("That rule no longer exists.")
    merged = False
    if same and (rule is None or same.id != rule.id):
        if rule is not None:
            raise DomainError(f"{product.name} on {dest.code} already has a rule. Edit that one instead.")
        rule, merged = same, True  # adding a pair that exists updates it, so there is never a duplicate
    created = rule is None
    if created:
        rule = ShelfRule(store_id=store_id, product_id=product.id, shelf_id=dest.id, source_id=source.id, target=target)
        db.session.add(rule)
    rule.product_id, rule.shelf_id, rule.source_id = product.id, dest.id, source.id
    rule.target, rule.refill_at = target, refill_at
    db.session.commit()
    return rule, created, merged


def rule_sentence(rule, product, dest, source):
    """Describe when a refill rule asks staff to move stock."""
    return (f"When {product.name.lower()} on {dest.code} reaches {units(trigger(rule), product.unit)} or fewer, "
            f"suggest refilling to {units(rule.target, product.unit)} from {source.code}.")


def recent(store_id, limit=5):
    """Completed refills, newest first: one row per transfer."""
    q = select(StockTransfer, Product, User.name, StockMovement.created_at).join(
        Product, Product.id == StockTransfer.product_id).join(
        StockMovement, (StockMovement.operation_id == StockTransfer.operation_id) & (StockMovement.delta > 0)).join(
        User, User.id == StockMovement.actor_id).where(
        StockTransfer.store_id == store_id,
        StockMovement.reason.like("Shelf refill%") | StockMovement.reason.like("Refilled%")).order_by(
        StockMovement.created_at.desc(), StockTransfer.id.desc()).limit(limit)
    codes = {l.id: l.code for l in db.session.scalars(select(Location).where(Location.store_id == store_id))}
    return [dict(transfer=t, product=p, who=who, at=at, route=f"{codes.get(t.source_id)} → {codes.get(t.destination_id)}")
            for t, p, who, at in db.session.execute(q)]


def destinations(store_id):
    """List the suitable destinations for a refill."""
    return [l for l in db.session.scalars(select(Location).where(Location.store_id == store_id, Location.archived.is_(False))
                                          .order_by(Location.code)) if place_type(l) != "backroom"]


__all__ = ["suggestions", "matches", "save_rule", "rule_sentence", "recent", "destinations", "trigger", "PLACE_TYPES"]
