"""Purchase-order workflow.

recommendation -> draft (per supplier, never changes stock) -> owner review/edit -> approval (internal only:
StockSense does not send anything to the supplier) -> marked as sent (optional, with a confirmed delivery date)
-> receiving (complete or partial, see inventory.execute 'order_receipt') -> remaining quantity received or
cancelled. Only approved, outstanding quantities count as incoming stock in the reorder assistant.
"""
from datetime import date
from ..extensions import db
from ..models import PurchaseOrder, PurchaseOrderItem, Product, Supplier, Location, now
from .common import DomainError, lock_store, scoped, whole
from .reorder import recommendations, open_orders
from .order_activity import event, check_version, cents, demand_version


def check_destination(store_id, product, location_id):
    """A receiving place must exist, be active and available, and suit the product's storage."""
    from .locations import storage_problem
    try:
        loc = scoped(Location, whole(location_id, 1), store_id, active=True)
    except DomainError:
        raise DomainError(f"Choose where {product.name} will be received.") from None
    if loc.status == "unavailable":
        raise DomainError(f"{loc.code} is marked unavailable. Choose another receiving place for {product.name}.")
    problem = storage_problem(product, loc)
    if problem:
        raise DomainError(f"{product.name} can't be received at {loc.code}. {problem}")
    return loc


def duplicates(store_id, product_ids):
    """{product_id: [open draft ids]} for products that already sit on a draft."""
    found = open_orders(store_id)
    return {pid: found[pid]["drafts"] for pid in product_ids if pid in found and found[pid]["drafts"]}


def create_drafts(actor, destination_id=None, selected=None, lines=None):
    """Owner action: one draft purchase order per supplier. Never changes stock.

    lines = {product_id: {"quantity": n, "destination_id": id}} from the review step (quantities may differ
    from the suggestion; 0 leaves the product out). Without lines, the current suggestions for `selected`
    products (or all) are used with one receiving place (older callers). A product that is already on an
    open draft is refused, so double-clicking or reopening the review never creates a duplicate."""
    try:
        actor = lock_store(actor, owner=True)
        rows = {r["product"].id: r for r in recommendations(actor.store_id)}
        if lines is None:
            if destination_id is None:
                raise DomainError("Choose a receiving place.")
            lines = {pid: dict(quantity=r["order_qty"], destination_id=destination_id) for pid, r in rows.items()
                     if r["order_qty"] > 0 and (selected is None or pid in selected)}
        wanted = {}
        for pid, line in lines.items():
            pid = int(pid)
            if pid not in rows:
                raise DomainError("A selected product is no longer active.")
            qty = whole(line.get("quantity", 0))
            if qty:
                wanted[pid] = (qty, line.get("destination_id"))
        if not wanted:
            raise DomainError("Nothing to order: every quantity is zero.")
        dupes = duplicates(actor.store_id, wanted)
        if dupes:
            pid, ids = next(iter(dupes.items()))
            raise DomainError(f"{rows[pid]['product'].name} is already on draft order #{ids[0]:04d}. "
                              "Open that draft instead of creating another.")
        groups = {}
        for pid, (qty, dest) in wanted.items():
            row = rows[pid]
            if row["supplier"].archived:
                raise DomainError(f"{row['supplier'].name} is archived, so {row['product'].name} can't be ordered from it.")
            loc = check_destination(actor.store_id, row["product"], dest)
            groups.setdefault(row["supplier"].id, []).append((row, qty, loc))
        orders = []
        for supplier_id, items in sorted(groups.items()):
            order = PurchaseOrder(store_id=actor.store_id, supplier_id=supplier_id, created_by=actor.id)
            db.session.add(order)
            db.session.flush()
            for row, qty, loc in items:
                p = row["product"]
                db.session.add(PurchaseOrderItem(store_id=actor.store_id, order_id=order.id, product_id=p.id,
                    destination_id=loc.id, quantity=qty, cost_cents=p.cost_cents, suggested_quantity=row["order_qty"]))
            db.session.flush()
            event(order, actor, "Created", source="Reorder suggestions")
            orders.append(order.id)
        db.session.commit()
        return orders
    except Exception:
        db.session.rollback()
        raise


def stage(order):
    """Where an order is, in plain words (the database status plus receiving and 'sent' details)."""
    received = sum(i.received_quantity or 0 for i in order.items)
    cancelled = sum(i.cancelled_quantity or 0 for i in order.items)
    if order.status == "draft":
        return "Draft"
    if order.status == "cancelled":
        return "Cancelled"
    if order.status == "received":
        return "Closed (rest cancelled)" if cancelled else "Received"
    if received:
        return "Partially received"
    return "Ordered" if order.sent_at else "Awaiting sending"


def change_order(actor, order_id, action, edits=None, override_reason="", expected_on=None, *,
                 revision=None, details=None, additions=None, demand=None, reason=""):
    """Owner action on an order.

    edit / approve  a draft (approving more than the current suggestion needs a 5-250 character reason)
    sent            record that the owner sent an approved order to the supplier (optionally with a delivery date)
    expected        set or clear the supplier's confirmed delivery date
    cancel          a draft or an approved order; if part was already received, the remaining quantity is
                    cancelled and the order is closed (what was received stays in stock)
    """
    try:
        actor = lock_store(actor, owner=True)
        order = scoped(PurchaseOrder, order_id, actor.store_id)
        check_version(order, revision)
        old_status = order.status
        if action == "revise":
            if order.status != "approved" or order.sent_at or any(i.received_quantity for i in order.items):
                raise DomainError("Only an approved order that has not been ordered or received can be revised.")
            if not reason.strip():
                raise DomainError("Enter a revision reason.")
            order.status, order.approved_at, order.approved_by = "draft", None, None
            order.approval_note = ""
        elif action == "cancel":
            if order.status not in ("draft", "approved"):
                raise DomainError("Only draft or approved orders can be cancelled.")
            if revision is not None and not reason.strip():
                raise DomainError("Enter a cancellation reason.")
            if order.sent_at and (details or {}).get("cancellation_confirmed") != "yes":
                event(order, actor, "Cancellation requested", reason=reason)
                db.session.commit()
                return
            if any(i.received_quantity for i in order.items):
                for item in order.items:
                    item.cancelled_quantity = (item.cancelled_quantity or 0) + item.outstanding
                order.status, order.received_at = "received", order.received_at or now()
            else:
                order.status = "cancelled"
        elif action in ("sent", "expected"):
            if order.status != "approved":
                raise DomainError("Only an approved order that is still expected can be updated.")
            if expected_on is not None and not isinstance(expected_on, date):
                raise DomainError("Enter the delivery date as YYYY-MM-DD.")
            if action == "sent":
                if order.sent_at:
                    raise DomainError("This order is already marked as ordered.")
                if revision is not None and (details or {}).get("channel") not in ("Email", "Phone", "Supplier portal", "In person", "Other"):
                    raise DomainError("Choose how the order was communicated to the supplier.")
                order.sent_at = order.sent_at or now()
            order.expected_on = expected_on
        elif action in ("edit", "approve"):
            if order.status != "draft":
                raise DomainError("Only draft orders can be edited or approved.")
            if additions:
                for entry in additions:
                    product = scoped(Product, whole(entry['product_id'], 1), actor.store_id, active=True)
                    if product.supplier_id != order.supplier_id:
                        raise DomainError('Choose a product from this supplier. Create a separate order to use another supplier.')
                    if any(i.product_id == product.id for i in order.items):
                        raise DomainError('This product is already on the order. Edit its quantity instead.')
                    order.items.append(PurchaseOrderItem(store_id=actor.store_id, product_id=product.id,
                        destination_id=check_destination(actor.store_id, product, entry['destination_id']).id,
                        quantity=whole(entry.get('quantity', 1), 1), cost_cents=product.cost_cents))
            if edits is not None:
                for item in list(order.items):
                    edit = edits.get(str(item.id), {})
                    qty = whole(edit.get("quantity", item.quantity))
                    if qty == 0:
                        db.session.delete(item)
                        order.items.remove(item)
                        continue
                    product = scoped(Product, item.product_id, actor.store_id)
                    item.cost_cents = cents(edit["cost"]) if "cost" in edit else item.cost_cents
                    item.quantity = qty
                    item.destination_id = check_destination(actor.store_id, product,
                                                            edit.get("destination_id", item.destination_id)).id
            if not order.items:
                raise DomainError("Keep at least one order line, or cancel this draft.")
            # Re-check demand at approval time; buying more than suggested needs a reason.
            if action == "approve":
                scoped(Supplier, order.supplier_id, actor.store_id, active=True)
                current = {r["product"].id: r for r in recommendations(actor.store_id)}
                if demand is not None and demand != demand_version(current):
                    raise DomainError("Stock or other orders changed. Review the current recommendation again before approving.")
                for item in order.items:
                    product = scoped(Product, item.product_id, actor.store_id, active=True)
                    check_destination(actor.store_id, product, item.destination_id)
                    if item.product_id not in current or item.quantity > current[item.product_id]["order_qty"]:
                        if not 5 <= len(override_reason.strip()) <= 250:
                            raise DomainError("Demand or incoming stock changed. Reduce quantities to the current recommendation before approval, or enter a purchasing override reason (5–250 characters).")
                order.approval_note = override_reason.strip()[:250]
                order.status, order.approved_at, order.approved_by = "approved", now(), actor.id
        else:
            raise DomainError("Unknown order action.")
        if details is not None:
            saved = dict(order.details or {})
            allowed = ('supplier_notes', 'internal_notes', 'supplier_reference', 'shipping_cents') if old_status == 'draft' else ('supplier_reference', 'channel', 'ordered_on')
            for key in allowed:
                if key in details:
                    saved[key] = details[key]
            order.details = saved
            if old_status == 'draft':
                order.expected_on = expected_on
        db.session.flush()
        labels = dict(edit='Draft edited', approve='Approved', sent='Marked ordered', expected='Expected delivery updated',
                      cancel='Outstanding balance cancelled' if any(i.received_quantity for i in order.items) else 'Cancelled', revise='Revised')
        event(order, actor, labels[action], reason=reason or override_reason, expected_on=str(order.expected_on or ''))
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def manual_draft(actor, supplier_id, product_id=None, destination_id=None, quantity=1, duplicate_id=None):
    """Fresh manual draft, or a duplicate with current catalog prices and no prior commitment."""
    try:
        actor = lock_store(actor, owner=True)
        supplier = scoped(Supplier, whole(supplier_id, 1), actor.store_id, active=True)
        order = PurchaseOrder(store_id=actor.store_id, supplier_id=supplier.id, created_by=actor.id)
        db.session.add(order)
        db.session.flush()
        if duplicate_id:
            source = scoped(PurchaseOrder, duplicate_id, actor.store_id)
            if source.supplier_id != supplier.id:
                raise DomainError('Supplier mismatch.')
            entries = [(i.product_id, i.destination_id, i.quantity) for i in source.items]
        else:
            entries = [(whole(product_id, 1), destination_id, whole(quantity, 1))]
        for pid, destination, qty in entries:
            product = scoped(Product, pid, actor.store_id, active=True)
            if product.supplier_id != supplier.id:
                raise DomainError('This product belongs to another supplier. Create a separate order.')
            loc = check_destination(actor.store_id, product, destination)
            order.items.append(PurchaseOrderItem(store_id=actor.store_id, product_id=pid, destination_id=loc.id,
                                                quantity=qty, cost_cents=product.cost_cents))
        db.session.flush()
        event(order, actor, 'Created', source=f'Duplicated from #{duplicate_id:04d}' if duplicate_id else 'Manual purchase')
        db.session.commit()
        return order.id
    except Exception:
        db.session.rollback()
        raise
