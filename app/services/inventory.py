"""Core stock engine: every stock change goes through execute().

Rules: authorize -> check the submission token (no double submits) -> update
balances with a 'never below zero' guard -> write ledger rows -> commit all
together. Any error rolls the whole action back.
"""
import hashlib
import json
import re
from sqlalchemy import select, update, func
from ..extensions import db
from ..models import (Product, Location, StockBalance, Operation, StockMovement,
    Sale, SaleRefund, StockTransfer, StockCountRequest, PurchaseOrder, PurchaseOrderItem, now)
from .common import DomainError, scoped, lock_store, whole

WASTE_REASONS = ("expired", "damaged", "spoiled", "other")


def balance(store_id, product_id, location_id):
    """Return the StockBalance row for one product at one location (or None)."""
    row = db.session.scalar(select(StockBalance).where(
        StockBalance.store_id == store_id, StockBalance.product_id == product_id,
        StockBalance.location_id == location_id))
    return row


def quantity(store_id, product_id, location_id=None):
    """Units on hand for a product: one location if given, otherwise the total across all locations."""
    query = select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
        StockBalance.store_id == store_id, StockBalance.product_id == product_id)
    if location_id is not None:
        query = query.where(StockBalance.location_id == location_id)
    return db.session.scalar(query)


def move(actor, op, product, location_id, delta, reason, kind=None):
    """Apply `delta` units to one product/location and write the matching ledger row.

    The UPDATE only succeeds if the result stays >= 0, so stock can never go negative,
    even with concurrent requests.
    """
    scoped(Location, location_id, actor.store_id, active=True)
    row = balance(actor.store_id, product.id, location_id)
    if row is None:
        row = StockBalance(store_id=actor.store_id, product_id=product.id,
                           location_id=location_id, quantity=0, version=0)
        db.session.add(row)
        db.session.flush()
    result = db.session.execute(update(StockBalance).where(StockBalance.id == row.id,
        StockBalance.quantity + delta >= 0).values(quantity=StockBalance.quantity+delta,
        version=StockBalance.version+1))
    if result.rowcount != 1:
        raise DomainError("Insufficient stock at the selected location.")
    db.session.add(StockMovement(store_id=actor.store_id, product_id=product.id,
        location_id=location_id, delta=delta, kind=kind or op.kind, actor_id=actor.id,
        operation_id=op.id, reason=reason[:250]))


def execute(actor, kind, payload, token):
    """One transaction for authorization, idempotency, balances, ledger and receipt.

    kind: sale | use | refund | receipt | transfer | opening | waste | order_receipt | document_receipt |
    document_reversal | count_session | adjustment | write_off.
    `token` is a one-time id from the form: resending the same form returns the
    first result instead of recording the sale twice.
    """
    try:
        actor = lock_store(actor, owner=kind in ("opening", "adjustment", "document_reversal", "count_session", "write_off"))
        # Idempotency: the same token + same data returns the first result; same token + different data is refused.
        if not re.fullmatch(r"[a-zA-Z0-9_-]{16,64}", token or ""):
            raise DomainError("Invalid submission token. Reload the form.")
        fingerprint = hashlib.sha256(json.dumps({"kind": kind, "actor": actor.id,
            "payload": payload}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        previous = db.session.scalar(select(Operation).where(Operation.store_id == actor.store_id,
                                                               Operation.token == token))
        if previous:
            if previous.fingerprint != fingerprint:
                raise DomainError("Submission token was already used for a different action.")
            result = dict(previous.result, duplicate=True)
            db.session.commit()
            return result
        # New action: save its receipt row first so ledger rows can reference it.
        op = Operation(store_id=actor.store_id, token=token, fingerprint=fingerprint,
                       kind=kind, actor_id=actor.id)
        db.session.add(op)
        db.session.flush()
        result = {"operation_id": op.id}
        # Single-product actions.
        if kind in ("sale", "use", "receipt", "transfer", "opening", "waste"):
            product = scoped(Product, whole(payload["product_id"], 1), actor.store_id, active=True)
            if kind == "sale" and product.usage == "used":
                raise DomainError(f"{product.name} is marked as used in the store, not sold, so it can't be recorded as a sale "
                                  "(that would count it as revenue). Record it as Used in store instead.")
            if kind == "sale" and product.price_cents <= 0:
                raise DomainError("Ask the owner to set a selling price for this new item before recording sales.")
            qty = whole(payload["quantity"], 1)
            source = whole(payload["location_id"], 1)
            reason = str(payload.get("reason", "")).strip()
            if kind == "receipt" and not reason:
                raise DomainError("Enter the supplier/delivery reference.")
            if kind == "sale":
                discount = whole(payload.get("discount_cents") or 0)
                if discount > qty * product.price_cents:
                    raise DomainError("The discount can't be more than the sale total.")
                place = scoped(Location, source, actor.store_id)
                if place.status == "unavailable":
                    raise DomainError(f"{place.code} is marked unavailable, so sales can't come from it. "
                                      "Choose another place, or make it active on Stock locations.")
            if kind == "waste" and not reason.lower().startswith(WASTE_REASONS):
                raise DomainError("Choose why the stock is being thrown away (expired, damaged, spoiled or other).")
            if kind == "opening" and db.session.scalar(select(StockMovement.id).where(
                    StockMovement.store_id == actor.store_id, StockMovement.product_id == product.id)):
                raise DomainError("Opening stock can only be recorded once before other movements.")
            if kind == "transfer":
                dest = whole(payload["destination_id"], 1)
                if source == dest:
                    raise DomainError("Choose different source and destination locations.")
                scoped(Location, dest, actor.store_id, active=True)
                move(actor, op, product, source, -qty, reason or "Internal transfer")
                move(actor, op, product, dest, qty, reason or "Internal transfer")
                db.session.add(StockTransfer(store_id=actor.store_id, product_id=product.id,
                    source_id=source, destination_id=dest, quantity=qty, operation_id=op.id))
            elif kind == "use":
                # Used in the store (cups, beans, syrups): stock goes down and counts as demand, but it is not revenue.
                move(actor, op, product, source, -qty, ("Used in store: " + reason if reason else "Used in store")[:250])
                result["use_cost_cents"] = qty * product.cost_cents
            elif kind == "waste":
                # Thrown-away stock leaves the shelf but is NOT a sale, so it never inflates reorder demand.
                move(actor, op, product, source, -qty, f"Waste: {reason}")
                result["waste_cost_cents"] = qty * product.cost_cents
            else:
                move(actor, op, product, source, -qty if kind == "sale" else qty,
                     reason or ("Recorded sale" if kind == "sale" else "Opening balance"))
                if kind == "sale":
                    result["source"] = "scan" if payload.get("source") == "scan" else "manual"
                    db.session.add(Sale(store_id=actor.store_id, product_id=product.id,
                        location_id=source, quantity=qty, price_cents=product.price_cents,
                        discount_cents=discount, source=result["source"],
                        actor_id=actor.id, operation_id=op.id))
            db.session.flush()
            result.update(product_id=product.id, total=quantity(actor.store_id, product.id))
        # Refund (part of) a recorded sale: money back lowers revenue today; returned items can go back on a shelf.
        elif kind == "refund":
            from .access import can
            if not can(actor, "refunds"):
                raise DomainError("Your account can't record refunds. Ask the store owner.")
            from .revenue import refunded, sale_amount
            sale = scoped(Sale, whole(payload["sale_id"], 1), actor.store_id)
            product = scoped(Product, sale.product_id, actor.store_id)
            qty = whole(payload["quantity"], 1)
            done_units, done_cents = refunded([sale.id]).get(sale.id, (0, 0))
            if qty > sale.quantity - done_units:
                raise DomainError(f"Only {sale.quantity - done_units} {product.unit} of this sale can still be refunded.")
            left = sale_amount(sale) - done_cents
            amount = whole(payload["amount_cents"]) if payload.get("amount_cents") not in (None, "") else None
            if amount is None:  # the same share of what the customer actually paid
                amount = min(left, round(sale_amount(sale) * qty / sale.quantity))
            if amount > left:
                raise DomainError(f"Only ${left / 100:,.2f} of this sale is left to refund.")
            reason = str(payload.get("reason", "")).strip()[:250]
            if not reason:
                raise DomainError("Say why the money is being given back.")
            restock = bool(payload.get("restock"))
            place = None
            if restock:
                place = scoped(Location, whole(payload["location_id"], 1), actor.store_id, active=True)
                move(actor, op, product, place.id, qty, f"Refund of sale #{sale.id}: returned to stock", "refund")
            db.session.add(SaleRefund(store_id=actor.store_id, sale_id=sale.id, product_id=product.id, quantity=qty,
                amount_cents=amount, restocked=restock, location_id=place.id if place else None, reason=reason,
                actor_id=actor.id, operation_id=op.id))
            result.update(sale_id=sale.id, product_id=product.id, refunded_cents=amount, quantity=qty, restocked=restock)
        # Receive an approved purchase order: everything still outstanding, or payload["lines"] =
        # {item id: units arriving now} for a partial delivery. Stock changes once per operation token, and a
        # line can never receive more than is still outstanding. The order closes when nothing is left.
        elif kind == "order_receipt":
            order = scoped(PurchaseOrder, whole(payload["order_id"], 1), actor.store_id)
            if order.status != "approved":
                raise DomainError("Only an approved order that is still expected can be received.")
            if not order.items:
                raise DomainError("Order has no items.")
            lines = payload.get("lines")
            received = 0
            for item in sorted(order.items, key=lambda i: (i.product_id, i.destination_id)):
                product = scoped(Product, item.product_id, actor.store_id, active=True)
                now_in = item.outstanding if lines is None else whole(lines.get(str(item.id), 0))
                if now_in > item.outstanding:
                    raise DomainError(f"Only {item.outstanding} {product.unit} of {product.name} are still expected on this order.")
                if now_in:
                    move(actor, op, product, item.destination_id, now_in, f"Order #{order.id}", "order_receipt")
                    item.received_quantity = (item.received_quantity or 0) + now_in
                    received += now_in
            if not received:
                raise DomainError("Enter how many arrived for at least one line.")
            order.received_by = actor.id
            complete = all(i.outstanding == 0 for i in order.items)
            if complete:
                order.status, order.received_at = "received", now()
            from .order_activity import event
            event(order, actor, 'Fully received' if complete else 'Partially received', operation_id=op.id,
                  receipt_lines={str(i.id): (lines.get(str(i.id), 0) if lines is not None else None) for i in order.items})
            result.update(order_id=order.id, received=received, complete=complete,
                          remaining=sum(i.outstanding for i in order.items))
        elif kind == "document_receipt":
            from .documents import receive_document
            result.update(receive_document(actor,op,payload))
        elif kind == "document_reversal":
            from .documents import reverse_receipt
            result.update(reverse_receipt(actor,op,payload))
        # Owner removes a product that still has stock: zero every location (ledger keeps why), then archive it.
        elif kind == "write_off":
            product = scoped(Product, whole(payload["product_id"], 1), actor.store_id, active=True)
            reason = str(payload.get("reason", "")).strip()[:200] or "Product removed"
            rows = db.session.scalars(select(StockBalance).where(StockBalance.store_id == actor.store_id,
                StockBalance.product_id == product.id, StockBalance.quantity > 0).order_by(StockBalance.location_id)).all()
            written = 0
            for row in rows:
                written += row.quantity
                move(actor, op, product, row.location_id, -row.quantity, f"Written off: {reason}", "write_off")
            product.archived = True
            result.update(product_id=product.id, written_off=written)
        elif kind == "count_session":
            from .stocktakes import approve_session
            result.update(approve_session(actor,op,payload))
        # Owner approves a single count: refuse if stock moved after it was counted.
        elif kind == "adjustment":
            count = scoped(StockCountRequest, whole(payload["count_id"], 1), actor.store_id)
            if count.status != "pending":
                raise DomainError("Count is no longer pending.")
            product = scoped(Product, count.product_id, actor.store_id, active=True)
            row = balance(actor.store_id, product.id, count.location_id)
            version, current = (row.version, row.quantity) if row else (0, 0)
            if version != count.observed_version:
                raise DomainError("Stock changed since this count. Reject it and request a fresh count.")
            move(actor, op, product, count.location_id, count.counted_quantity-current, count.reason)
            count.status, count.approver_id = "approved", actor.id
            result["count_id"] = count.id
        else:
            raise DomainError("Unknown inventory action.")
        op.result = result
        db.session.commit()
        return dict(result, duplicate=False)
    # Any failure undoes every change made in this action.
    except Exception:
        db.session.rollback()
        raise


def submit_count(actor, product_id, location_id, counted, reason):
    """Save a staff member's single physical count as a pending request for the owner to approve."""
    try:
        actor = lock_store(actor)
        product = scoped(Product, product_id, actor.store_id, active=True)
        scoped(Location, location_id, actor.store_id, active=True)
        if not reason.strip() or len(reason) > 250:
            raise DomainError("A count reason of 1–250 characters is required.")
        row = balance(actor.store_id, product.id, location_id)
        count = StockCountRequest(store_id=actor.store_id, product_id=product.id,
            location_id=location_id, counted_quantity=whole(counted),
            observed_version=row.version if row else 0, reason=reason,
            requester_id=actor.id)
        db.session.add(count)
        db.session.commit()
        return count
    except Exception:
        db.session.rollback()
        raise


def reconciliation(store_id):
    """Check that every balance equals the sum of its ledger movements. Returns a list of mismatches (empty = healthy)."""
    balances = db.session.scalars(select(StockBalance).where(StockBalance.store_id == store_id)).all()
    problems = []
    keys = {(b.product_id, b.location_id): b.quantity for b in balances}
    ledger = db.session.execute(select(StockMovement.product_id, StockMovement.location_id,
        func.sum(StockMovement.delta)).where(StockMovement.store_id == store_id).group_by(
        StockMovement.product_id, StockMovement.location_id)).all()
    totals = {(p, l): q for p, l, q in ledger}
    for key in keys.keys() | totals.keys():
        if keys.get(key, 0) != totals.get(key, 0):
            problems.append({"product_location": key, "balance": keys.get(key, 0), "ledger": totals.get(key, 0)})
    return problems
