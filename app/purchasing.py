"""Purchase order screens; owner review signs the saved version and current demand."""
from datetime import date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user
from .services.access import permission_required
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy import select
from .extensions import db
from .models import PurchaseOrder, Product, Location, Supplier, Store, User, StockMovement, Operation
from .services.common import DomainError, scoped
from .services.orders import change_order, manual_draft, stage
from .services.order_activity import version, totals, demand_version, cents
from .services.reorder import recommendations
from .services.inventory import execute, quantity
from .services.purchase_order import email_link

purchasing = Blueprint('purchasing', __name__)


def records(model):
    """Return store-scoped rows of the requested model."""
    return list(db.session.scalars(select(model).where(model.store_id == current_user.store_id)))


def serializer():
    """Create the signer used for short-lived purchase reviews."""
    return URLSafeTimedSerializer(current_app.secret_key, salt='purchase-review-v1')


def parse_date(value):
    """Parse an optional date field or reject an invalid date."""
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        raise DomainError('Enter the date as YYYY-MM-DD.') from None


def owner():
    """Require the current user to be a store owner."""
    if current_user.role != 'owner':
        abort(403)


def list_page():
    """Purchase orders list. The filters are remembered so “← Purchase orders” on an order returns to the same view."""
    from .services.order_list import list_rows, STATUSES, SORTS, fmt_date
    store = db.session.get(Store, current_user.store_id)
    rows, filters, errors, total, suppliers = list_rows(store.id, store.timezone, request.args, current_user.role == 'owner')
    session['po_list_query'] = request.query_string.decode()[:500] if filters['active'] or filters['sort'] != 'recent' else ''
    return render_template('orders.html', rows=rows, filters=filters, errors=errors, total=total,
                           suppliers=sorted(suppliers.values(), key=lambda s: (s.archived, s.name.lower())),
                           statuses=STATUSES, sorts=SORTS, zone=store.timezone, fmt_date=fmt_date)


def list_url():
    """The purchase order list as the owner last filtered it (empty filters when they cleared them)."""
    query = session.get('po_list_query', '')
    return url_for('orders.order_list') + (f'?{query}' if query else '')


@purchasing.route('/orders/new', methods=['GET', 'POST'])
@permission_required('purchasing')
def new():
    """Create a manual purchase-order draft for the selected supplier."""
    owner()
    if request.method == 'POST':
        try:
            ident = manual_draft(current_user, request.form.get('supplier_id'), request.form.get('product_id'),
                                 request.form.get('destination_id'), request.form.get('quantity', '1'))
            return redirect(url_for('orders.order_detail', ident=ident))
        except DomainError as exc:
            flash(str(exc), 'danger')
    return render_template('order_new.html', suppliers=[s for s in records(Supplier) if not s.archived],
                           products=[p for p in records(Product) if not p.archived],
                           locations=[l for l in records(Location) if not l.archived and l.status != 'unavailable'])


def detail_page(ident):
    """Display or process actions on one purchase order."""
    order = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==ident, PurchaseOrder.store_id==current_user.store_id))
    if order is None:
        abort(404)
    review = None
    if request.method == 'POST':
        action = request.form.get('action')
        try:
            if action == 'receive':
                if request.form.get('confirm') != 'yes':
                    raise DomainError('Confirm the accepted quantities and destinations before receiving.')
                lines = {str(i.id): request.form.get(f'recv_{i.id}', '0') for i in order.items}
                result = execute(current_user, 'order_receipt', dict(order_id=ident, lines=lines), request.form.get('token'))
                flash('Already received; no duplicate stock added.' if result.get('duplicate') else (f'Received {result["received"]} units. Order complete.' if result['complete'] else f'Received {result["received"]} units. {result["remaining"]} still expected: receive them later or cancel the rest.'), 'success')
            else:
                owner()
                revision = request.form.get('revision', '')
                if action == 'duplicate':
                    if order.status not in ('received', 'cancelled'):
                        raise DomainError('Duplicate only a received or cancelled order.')
                    new_id = manual_draft(current_user, order.supplier_id, duplicate_id=ident)
                    return redirect(url_for('orders.order_detail', ident=new_id))
                if action == 'approve':
                    try:
                        signed = serializer().loads(request.form.get('review_token', ''), max_age=900)
                    except (BadSignature, SignatureExpired):
                        raise DomainError('This review expired. Review the draft again before approval.') from None
                    if signed['actor'] != current_user.id or signed['store'] != current_user.store_id or signed['order'] != ident:
                        abort(403)
                    change_order(current_user, ident, 'approve', override_reason=signed['reason'], revision=signed['version'], demand=signed['demand'])
                    flash('Approved internally. Prepare the supplier email or record how you placed this order.', 'success')
                else:
                    if action not in ('review','edit','add','sent','expected','cancel','revise'):
                        raise DomainError('Unknown order action.')
                    details = dict(supplier_notes=request.form.get('supplier_notes','').strip(),
                                   internal_notes=request.form.get('internal_notes','').strip(),
                                   supplier_reference=request.form.get('supplier_reference','').strip(),
                                   channel=request.form.get('channel',''), cancellation_confirmed=request.form.get('cancellation_confirmed'))
                    if any(len(details[k]) > 2000 for k in ('supplier_notes','internal_notes','supplier_reference')):
                        raise DomainError('Keep notes and references within 2,000 characters.')
                    if action in ('review', 'edit', 'add'):
                        details['shipping_cents'] = cents(request.form['shipping']) if request.form.get('shipping','').strip() else None
                    if action == 'sent':
                        ordered_on = parse_date(request.form.get('ordered_on'))
                        today = datetime.now(ZoneInfo(db.session.get(Store,current_user.store_id).timezone)).date()
                        if not ordered_on or ordered_on > today:
                            raise DomainError('Enter the actual order date, no later than today.')
                        details['ordered_on'] = ordered_on.isoformat()
                    edits = {str(i.id): dict(quantity='0' if request.form.get('remove') == str(i.id) else request.form.get(f'qty_{i.id}',i.quantity),
                            destination_id=request.form.get(f'dest_{i.id}',i.destination_id), cost=request.form.get(f'cost_{i.id}',f'{i.cost_cents/100:.2f}')) for i in order.items}
                    additions = [dict(product_id=request.form.get('add_product'), destination_id=request.form.get('add_destination'), quantity=request.form.get('add_quantity','1'))] if action == 'add' else None
                    reason = request.form.get('override_reason','').strip()
                    choice = request.form.get('reason_choice','')
                    if choice in ('Planned demand','Pack size','Supplier minimum'):
                        reason = choice + (': ' + reason if reason else '')
                    change_order(current_user, ident, 'edit' if action in ('review','add') else action,
                                 edits=edits if action in ('review','edit','add') else None,
                                 revision=revision, details=details, additions=additions,
                                 expected_on=parse_date(request.form.get('expected_on')), reason=request.form.get('reason',''))
                    if action == 'review':
                        current = {r['product'].id:r for r in recommendations(current_user.store_id)}
                        needs_reason = any(i.quantity > current.get(i.product_id,{}).get('order_qty',0) for i in order.items)
                        if needs_reason and not 5 <= len(reason) <= 250:
                            flash('Draft saved. Reason required for quantities above the current recommendation. Choose a reason or enter 5–250 characters.', 'warning')
                            return redirect(url_for('orders.order_detail', ident=ident))
                        review = serializer().dumps(dict(actor=current_user.id, store=current_user.store_id, order=ident,
                                                        version=version(order), demand=demand_version(current), reason=reason))
                    else:
                        flash('Order updated.', 'success')
            if not review:
                return redirect(url_for('orders.order_detail', ident=ident))
        except DomainError as exc:
            db.session.rollback()
            flash(str(exc), 'danger')
    products = {p.id:p for p in records(Product)}
    locations = {l.id:l for l in records(Location)}
    store = db.session.get(Store, current_user.store_id)
    from .services.locations import storage_problem
    choices = {p.id:[l for l in locations.values() if not l.archived and l.status != 'unavailable' and not storage_problem(p,l)] for p in products.values()}
    current = {r['product'].id:r for r in recommendations(current_user.store_id)}
    operations = list(db.session.scalars(select(Operation).where(Operation.store_id==current_user.store_id, Operation.kind=='order_receipt')))
    receipts = [op for op in operations if (op.result or {}).get('order_id') == ident]
    movements = {op.id:list(db.session.scalars(select(StockMovement).where(StockMovement.operation_id==op.id))) for op in receipts}
    return render_template('order_detail.html', order=order, stage=stage(order), supplier=scoped(Supplier,order.supplier_id,current_user.store_id),
        products=products, location_map=locations, places=choices, recommendations=current,
        current_balances={i.id:quantity(current_user.store_id,i.product_id,i.destination_id) for i in order.items},
        users={u.id:u for u in records(User)}, estimate=totals(order), zone=store.timezone,
        today=datetime.now(ZoneInfo(store.timezone)).date(), revision=version(order), review_token=review,
        token=uuid4().hex, order_email=email_link(order), receipts=receipts, movements=movements,
        available_products=[p for p in products.values() if p.supplier_id==order.supplier_id and not p.archived and p.id not in {i.product_id for i in order.items}])


@purchasing.app_context_processor
def _list_link():
    """Build the current purchase-order list URL with updated filters."""
    return dict(po_list_url=list_url)
