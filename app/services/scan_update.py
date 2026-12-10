"""Read-only identification and reviewed, retry-safe scanner stock updates."""
from uuid import uuid4
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy import select
from ..extensions import db
from ..models import Product, Location, StockBalance, Operation, PurchaseOrder, PurchaseOrderItem
from .common import DomainError, scoped, whole, lock_store
from .inventory import quantity, execute
from .locations import room_problem, storage_problem
from .scan import code_matches

ACTIONS = {'sale': ('Sell', 'Confirm sale'), 'use': ('Used in store', 'Confirm stock used'), 'receipt': ('Receive', 'Confirm receipt'),
           'transfer': ('Move', 'Confirm stock moved'), 'waste': ('Waste', 'Confirm waste')}


def actions_for(product):
    """Sell only what is sold to customers and has a selling price; 'Used in store' only for supplies and ingredients."""
    no_sale = product.usage == 'used' or product.price_cents <= 0  # a $0 sale would record revenue wrongly
    return {k: v for k, v in ACTIONS.items() if not (k == 'sale' and no_sale) and not (k == 'use' and product.usage == 'sold')}


def identify(store_id, code):
    """Exact codes take precedence. Names always return a selectable list, never a guessed product."""
    code = code.strip()
    if not code or len(code) > 200:
        raise DomainError('Enter a product name or code of at most 200 characters.')
    exact = code_matches(store_id, code)
    if exact:
        return exact, True
    if code.startswith('stocksense:') or '://' in code or code.isdigit():
        return [], False
    term = '%' + code.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    return db.session.scalars(select(Product).where(Product.store_id == store_id, Product.archived.is_(False),
        Product.name.ilike(term, escape='\\')).order_by(Product.name, Product.id).limit(51)).all(), False


def product_state(store_id, product_id):
    """Gather current product and location stock for a scan."""
    product = scoped(Product, whole(product_id, 1), store_id, True)
    balances = {b.location_id: b for b in db.session.scalars(select(StockBalance).where(
        StockBalance.store_id == store_id, StockBalance.product_id == product.id))}
    locations = db.session.scalars(select(Location).where(Location.store_id == store_id).order_by(Location.code)).all()
    rows = [dict(location=loc, quantity=balances[loc.id].quantity if loc.id in balances else 0,
                 available=0 if loc.archived or loc.status != 'active' else balances[loc.id].quantity if loc.id in balances else 0,
                 version=balances[loc.id].version if loc.id in balances else 0) for loc in locations
            if not loc.archived or loc.id in balances and balances[loc.id].quantity]
    orders = db.session.scalars(select(PurchaseOrder).join(PurchaseOrderItem, PurchaseOrderItem.order_id == PurchaseOrder.id)
        .where(PurchaseOrder.store_id == store_id, PurchaseOrder.status == 'approved', PurchaseOrderItem.product_id == product.id)
        .order_by(PurchaseOrder.id.desc())).unique().all()
    return dict(product=product, stock=rows, total=sum(r['quantity'] for r in rows),
                available=sum(r['available'] for r in rows), locations=[l for l in locations if not l.archived], orders=orders)


def _serializer():
    """Create the signer for scan review tokens."""
    return URLSafeTimedSerializer(current_app.secret_key, salt='scan-update-review-v1')


def read_review(actor, signed, max_age=1800):
    """Validate and decode a signed scan review."""
    try:
        review = _serializer().loads(signed, max_age=max_age)
    except SignatureExpired as exc:
        raise DomainError('This review expired. Check transaction status, then review the action again.') from exc
    except BadSignature as exc:
        raise DomainError('Invalid review. Find the product and review the action again.') from exc
    if review.get('actor_id') != actor.id or review.get('store_id') != actor.store_id:
        raise DomainError('This review belongs to another account. Review the action again.')
    return review


def _validate(actor, kind, payload):
    """Recheck the reviewed inventory action before it is committed."""
    if kind not in ACTIONS:
        raise DomainError('Choose Sell, Used in store, Receive, Move or Waste.')
    p = scoped(Product, payload['product_id'], actor.store_id, True)
    loc = scoped(Location, payload['location_id'], actor.store_id, True)
    qty = whole(payload['quantity'], 1)
    current = quantity(actor.store_id, p.id, loc.id)
    if kind == 'sale' and p.usage == 'used':
        raise DomainError(f'{p.name} is used in the store, not sold. Choose “Used in store” so it is not counted as revenue.')
    if kind == 'sale':
        if loc.status != 'active':
            raise DomainError(f'{loc.code} is unavailable for sales. Choose an active location.')
        if p.price_cents <= 0:
            raise DomainError('Ask the owner to set a selling price before recording sales.')
        unsuitable = storage_problem(p, loc)
        if unsuitable:
            raise DomainError(unsuitable + ' Check the stock before selling it.')
    if kind in ('sale', 'use', 'transfer', 'waste') and qty > current:
        raise DomainError(f'Only {current} {p.unit} available at {loc.code}. Lower the quantity or choose another location.')
    dest = None
    if kind in ('receipt', 'transfer'):
        dest = scoped(Location, payload.get('destination_id', loc.id), actor.store_id, True)
        if kind == 'transfer' and dest.id == loc.id:
            raise DomainError('Choose different source and destination locations.')
        if dest.status != 'active':
            raise DomainError(f'{dest.code} is unavailable. Choose an active destination.')
        problem = storage_problem(p, dest) or room_problem(actor.store_id, p, dest.id, qty)
        if problem:
            raise DomainError(problem + ' Choose a suitable location or reduce the quantity.')
    if kind == 'receipt' and not payload['reason']:
        raise DomainError('Enter the supplier or delivery reference.')
    if kind == 'waste' and payload['reason'].split(' — ', 1)[0] not in ('Expired', 'Damaged', 'Spoiled', 'Other'):
        raise DomainError('Choose a waste reason.')
    return p, loc, dest


def build_review(actor, kind, form):
    """Build a signed preview of the requested scan update."""
    if kind not in ACTIONS:
        raise DomainError('Choose a stock action.')
    reason = str(form.get('reason', '')).strip()
    if len(reason) > 200:
        raise DomainError('Keep the reference or note to 200 characters.')
    values = dict(product_id=whole(form.get('product_id'), 1), location_id=whole(form.get('location_id'), 1),
                  quantity=whole(form.get('quantity'), 1), reason=reason)
    if kind == 'transfer':
        values['destination_id'] = whole(form.get('destination_id'), 1)
    if kind == 'waste':
        category = form.get('waste_reason', '')
        if category not in ('Expired', 'Damaged', 'Spoiled', 'Other'):
            raise DomainError('Choose why the stock is being thrown away.')
        values['reason'] = category + (' — ' + reason if reason else '')
    p, loc, dest = _validate(actor, kind, values)
    if kind == 'sale':
        values['source'] = 'scan'  # Sales history shows where each sale came from
        discount = str(form.get('discount', '')).strip().replace('$', '')
        if discount:
            try:
                cents = round(float(discount) * 100)
            except ValueError:
                raise DomainError('Enter the discount as an amount, for example 1.50.') from None
            if cents < 0 or cents > values['quantity'] * p.price_cents:
                raise DomainError("The discount can't be negative or more than the sale total.")
            if cents:
                values['discount_cents'] = cents
    changes, expected = [], {}
    for place, delta in [(loc, -values['quantity'] if kind != 'receipt' else values['quantity'])] + (
            [(dest, values['quantity'])] if kind == 'transfer' else []):
        balance = db.session.scalar(select(StockBalance).where(StockBalance.store_id == actor.store_id,
            StockBalance.product_id == p.id, StockBalance.location_id == place.id))
        before, version = (balance.quantity, balance.version) if balance else (0, 0)
        expected[str(place.id)] = dict(quantity=before, version=version)
        changes.append(dict(id=place.id, code=place.code, name=place.name, before=before, after=before+delta))
    total = quantity(actor.store_id, p.id)
    review = dict(actor_id=actor.id, store_id=actor.store_id, kind=kind, payload=values, expected=expected,
                  price=p.price_cents, cost=p.cost_cents if actor.role == 'owner' else None, unit=p.unit, token=uuid4().hex,
                  changes=changes, total=total, after_total=total if kind == 'transfer' else total + (values['quantity'] if kind == 'receipt' else -values['quantity']),
                  form={k: str(form.get(k, '')) for k in ('product_id', 'quantity', 'location_id', 'destination_id', 'reason', 'waste_reason', 'discount')})
    return review, _serializer().dumps(review)


def confirm_review(actor, signed):
    """Lock before checking versions, capacity, suitability or prices; engine commits all linked records."""
    try:
        # A retry can recover an already committed transaction even after the review has expired.
        review = read_review(actor, signed, max_age=None)
        actor = lock_store(actor)
        existing = db.session.scalar(select(Operation).where(Operation.store_id == actor.store_id, Operation.token == review['token']))
        if existing:
            if existing.actor_id != actor.id:
                raise DomainError('This transaction belongs to another account.')
            return execute(actor, review['kind'], review['payload'], review['token'])
        read_review(actor, signed)
        p = scoped(Product, review['payload']['product_id'], actor.store_id, True)
        for lid, expected in review['expected'].items():
            balance = db.session.scalar(select(StockBalance).where(StockBalance.store_id == actor.store_id,
                StockBalance.product_id == p.id, StockBalance.location_id == int(lid)))
            actual = dict(quantity=balance.quantity if balance else 0, version=balance.version if balance else 0)
            if actual != expected:
                raise DomainError('Stock changed since your review. Check the updated balances before confirming again.')
        if quantity(actor.store_id, p.id) != review['total']:
            raise DomainError('Total stock changed since your review. Check the updated balances before confirming again.')
        if (p.price_cents, p.cost_cents if actor.role == 'owner' else None, p.unit) != (review['price'], review['cost'], review['unit']):
            raise DomainError('Product price, cost or unit changed. Review the updated details before confirming.')
        _validate(actor, review['kind'], review['payload'])
        return execute(actor, review['kind'], review['payload'], review['token'])
    except Exception:
        db.session.rollback()
        raise
