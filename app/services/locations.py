"""Stock locations page data: what is where, and how much room is left.

Capacity is only ever what the owner configured:
- Location.capacity_slots: how many product slots a place has; "used" = products with stock there.
- LocationSpace.capacity: how many units of ONE product fit at ONE place, in that product's own unit.
Units of different products are never added together, and nothing is guessed when capacity is not set.
"""
from sqlalchemy import select
from ..extensions import db
from ..models import Location, LocationSpace, Product, ShelfRule, StockBalance
from .common import DomainError, plural_unit, units


def spaces(store_id):
    """{(product_id, location_id): configured capacity in the product's unit}."""
    return {(p, l): c for p, l, c in db.session.execute(select(LocationSpace.product_id, LocationSpace.location_id,
        LocationSpace.capacity).where(LocationSpace.store_id == store_id))}


def page_data(store_id):
    """Locations with their products (stock, space, status) for the Stock locations page."""
    locations = db.session.scalars(select(Location).where(Location.store_id == store_id, Location.archived.is_(False))
                                   .order_by(Location.kind != 'shelf', Location.code)).all()
    products = {p.id: p for p in db.session.scalars(select(Product).where(Product.store_id == store_id,
                                                                              Product.archived.is_(False)))}
    stock = {(p, l): q for p, l, q in db.session.execute(select(StockBalance.product_id, StockBalance.location_id,
        StockBalance.quantity).where(StockBalance.store_id == store_id))}
    space = spaces(store_id)
    rules = {(p, l): t for p, l, t in db.session.execute(select(ShelfRule.product_id, ShelfRule.shelf_id, ShelfRule.target)
                                                          .where(ShelfRule.store_id == store_id))}
    totals = {}
    for (pid, _), q in stock.items():
        totals[pid] = totals.get(pid, 0) + q
    groups = []
    for loc in locations:
        # A product belongs on this location's list when it has stock here, or the owner planned space/a shelf rule here.
        ids = {pid for (pid, lid), q in stock.items() if lid == loc.id and q} | \
              {pid for (pid, lid) in space if lid == loc.id} | {pid for (pid, lid) in rules if lid == loc.id}
        items = []
        for pid in ids:
            product = products.get(pid)
            if not product:
                continue
            qty = stock.get((pid, loc.id), 0)
            cap = space.get((pid, loc.id))
            if qty == 0:
                status = ('out', 'Out of stock here')
            elif totals.get(pid, 0) <= product.reorder_level:
                status = ('low', 'Low stock')
            elif (pid, loc.id) in rules and qty < rules[(pid, loc.id)]:
                status = ('low', f'Below shelf target of {rules[(pid, loc.id)]}')
            else:
                status = None
            items.append({'product': product, 'qty': qty, 'capacity': cap, 'status': status,
                          'free': None if cap is None else cap - qty})
        items.sort(key=lambda i: i['product'].name.lower())
        used = sum(1 for i in items if i['qty'] > 0)
        groups.append({'location': loc, 'items': items, 'used_slots': used,
                       'free_slots': None if loc.capacity_slots is None else loc.capacity_slots - used})
    return groups, stock, space


def check_room(store_id, product, location_id, adding, allow_over):
    """Refuse to put more units at a place than its configured space for this product (unless the user insists)."""
    cap = spaces(store_id).get((product.id, location_id))
    if cap is None or allow_over:
        return
    now = db.session.scalar(select(StockBalance.quantity).where(StockBalance.store_id == store_id,
        StockBalance.product_id == product.id, StockBalance.location_id == location_id)) or 0
    if now + adding > cap:
        room = max(cap - now, 0)
        raise DomainError(f"Only room for {units(room, product.unit)} there ({now} of {cap} {product.unit} "
                          f"spaces used). Lower the quantity, or tick “Save anyway” to go over the space.")


def set_capacity(store_id, location_id, slots=None, product_id=None, space=None):
    """Owner: set or clear a location's product slots and/or one product's space there (blank clears)."""
    loc = db.session.scalar(select(Location).where(Location.store_id == store_id, Location.id == location_id,
                                                   Location.archived.is_(False)))
    if not loc:
        raise DomainError("Choose a location.")
    if slots is not None:
        loc.capacity_slots = slots or None
    if product_id is not None and space is not None:
        if not db.session.scalar(select(Product.id).where(Product.store_id == store_id, Product.id == product_id)):
            raise DomainError("Choose a product.")
        row = db.session.scalar(select(LocationSpace).where(LocationSpace.store_id == store_id,
            LocationSpace.product_id == product_id, LocationSpace.location_id == location_id))
        if space:
            if row:
                row.capacity = space
            else:
                db.session.add(LocationSpace(store_id=store_id, product_id=product_id, location_id=location_id, capacity=space))
        elif row:
            db.session.delete(row)
    db.session.commit()
    return loc
