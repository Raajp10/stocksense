"""Supplier price tracking: when a delivery comes in at a different unit cost, update the catalog cost and keep the history."""
from ..extensions import db
from ..models import PriceChange


def record(actor, product, new_cents, supplier_id, source):
    """Called inside a receiving transaction. Returns the PriceChange, or None if the cost is unknown or unchanged."""
    if not new_cents or new_cents <= 0 or new_cents == product.cost_cents:
        return None
    change = PriceChange(store_id=actor.store_id, product_id=product.id, supplier_id=supplier_id,
                         old_cents=product.cost_cents, new_cents=int(new_cents), source=source[:200])
    product.cost_cents = int(new_cents)
    db.session.add(change)
    return change
