"""Order versions, estimates and activity. No inventory mutations here."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from ..models import now
from .common import DomainError


def snapshot(order):
    """Capture the current purchase-order lines for the activity log."""
    return [dict(id=i.id, product_id=i.product_id, destination_id=i.destination_id, quantity=i.quantity,
                 cost_cents=i.cost_cents, received=i.received_quantity or 0, cancelled=i.cancelled_quantity or 0)
            for i in sorted(order.items, key=lambda i: i.id or 0)]


def version(order):
    """Hash the order state to detect conflicting edits."""
    body = [order.status, order.supplier_id, str(order.expected_on), str(order.sent_at), order.details, snapshot(order)]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def check_version(order, expected):
    """Reject an edit based on an outdated order state."""
    if expected is not None and expected != version(order):
        raise DomainError('This order changed in another session. Reload the order and review the latest version before continuing.')


def event(order, actor, action, **data):
    """Append a timestamped purchase-order activity record."""
    details = dict(order.details or {})
    details['events'] = [*details.get('events', []), dict(action=action, actor=actor.name, actor_id=actor.id,
                       at=now().isoformat(), lines=snapshot(order), **data)]
    order.details = details


def cents(value):
    """Validate a decimal price and convert it to whole cents."""
    if str(value).strip() == '':
        return 0
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount > 10000000 or amount * 100 != (amount * 100).to_integral_value():
            raise InvalidOperation
        return int(amount * 100)
    except (InvalidOperation, ValueError):
        raise DomainError('Enter a non-negative price with at most two decimal places.') from None


def totals(order):
    """Calculate known line costs and any entered shipping charge."""
    known = sum(i.quantity * i.cost_cents for i in order.items)
    missing = sum(not i.cost_cents for i in order.items)
    shipping = (order.details or {}).get('shipping_cents')
    return dict(subtotal=known, missing=missing, shipping=shipping, total=known + (shipping or 0), currency='USD')


def demand_version(rows):
    """Hash current recommendations to detect changed demand."""
    return hashlib.sha256(json.dumps({pid: [r['order_qty'], r['available'], r.get('incoming')] for pid,r in rows.items()},
                                    sort_keys=True, default=str).encode()).hexdigest()
