"""Product-first scanner pages; every write requires a signed review and explicit confirmation."""
import re
from uuid import uuid4
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, jsonify
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from .extensions import db
from .models import Product, Location, PurchaseOrder, Operation, StockMovement, Sale, SaleRefund, User, Store
from .services.access import can, permission_required
from .services.inventory import execute
from .services.revenue import sale_amount
from .services.common import DomainError, scoped, whole
from .services.scan import BARCODE
from .services.scan_update import ACTIONS, actions_for, identify, product_state, build_review, read_review, confirm_review

scanner = Blueprint('scanner', __name__)


def _page(product_id=None, action=None, form=None, **extra):
    """Render the scan page with its current search and action state."""
    state = product_state(current_user.store_id, product_id) if product_id else {}
    allowed = actions_for(state['product']) if state else ACTIONS
    action = action if action in allowed else None
    return render_template('scan.html', state=state, action=action, actions=allowed, form=form or {},
        code=request.values.get('code', '')[:200], results=None, unknown=False, error=None,
        order_id=request.values.get('order_id', ''), **extra)


def _online_details(code):
    """A retail barcode not in this store -> public product details from Open Food Facts, or None."""
    from .services.scan import gtin_valid
    from .services.product_lookup import lookup
    digits = code if code.isdigit() else ''
    if not digits or not gtin_valid(digits.zfill(13) if len(digits) == 12 else digits):
        return None
    return lookup(digits)


def scan_page():
    """Delegated from inventory.scan so existing navigation and order-line scans keep their URLs."""
    code = request.values.get('code', '').strip()
    mode = request.values.get('mode', 'lookup')
    if mode not in ('lookup', *ACTIONS):
        abort(400)
    order_id = request.values.get('order_id', '')
    order = None
    if order_id:
        try:
            order = scoped(PurchaseOrder, whole(order_id, 1), current_user.store_id)
        except DomainError:
            abort(404)
    if request.method == 'POST':
        results, exact, error = [], False, None
        try:
            place = re.fullmatch(r'stocksense:v1:location:(\d{1,9})', code)
            if place:
                location = scoped(Location, int(place.group(1)), current_user.store_id, True)
                return redirect(url_for('inventory.locations', loc=location.id, _anchor=f'loc-{location.id}'))
            results, exact = identify(current_user.store_id, code)
            if exact and len(results) == 1:
                p = results[0]
                if order:
                    if p.id not in {i.product_id for i in order.items}:
                        raise DomainError('Product is not a line on this order.')
                    flash(f'Matched {p.name}. Confirm every line on the complete order.', 'success')
                    return redirect(url_for('orders.order_detail', ident=order.id))
                return redirect(url_for('inventory.scan', product_id=p.id, action=mode if mode in ACTIONS else None))
        except DomainError as exc:
            error = str(exc)
        online = _online_details(code) if not results and not error else None
        return render_template('scan.html', state={}, action=None, actions=ACTIONS, form={}, code=code[:200],
            results=results[:50], more_results=len(results)>50, unknown=not results, error=error,
            order_id=order_id, intended_action=mode if mode in ACTIONS else None,
            add_code=code if BARCODE.fullmatch(code) else '', online=online)
    ident = request.args.get('product_id')
    try:
        if ident and order:
            product = scoped(Product, whole(ident, 1), current_user.store_id, True)
            if product.id not in {i.product_id for i in order.items}:
                raise DomainError('Product is not a line on this order.')
            return redirect(url_for('orders.order_detail', ident=order.id))
        return _page(ident, request.args.get('action'))
    except DomainError:
        abort(404)


@scanner.route('/scan/review', methods=['GET', 'POST'])
@login_required
def review():
    """Build a scan review before an inventory action is committed."""
    if request.method == 'GET':
        signed = request.args.get('review', '')
        try:
            previous = read_review(current_user, signed)
            kind, form = previous['kind'], previous['form']
        except DomainError as exc:
            flash(str(exc), 'warning')
            return redirect(url_for('inventory.scan'))
    else:
        form, kind = request.form, request.form.get('action')
    try:
        if kind == 'receipt' and form.get('receiving') == 'order':
            order = scoped(PurchaseOrder, whole(form.get('purchase_order_id'), 1), current_user.store_id)
            if order.status != 'approved' or whole(form.get('product_id'), 1) not in {i.product_id for i in order.items}:
                raise DomainError('Choose an approved order containing this product.')
            return redirect(url_for('orders.order_detail', ident=order.id))
        reviewed, signed = build_review(current_user, kind, form)
        return render_template('scan_review.html', review=reviewed, signed=signed, actions=ACTIONS,
            product=scoped(Product, reviewed['payload']['product_id'], current_user.store_id, True))
    except DomainError as exc:
        flash(str(exc), 'warning')
        try:
            return _page(form.get('product_id'), kind, form), 400
        except DomainError:
            return redirect(url_for('inventory.scan'))


def _confirm_response(url, status=200):
    """Create the response shown after a scan update is confirmed."""
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(url=url), status
    return redirect(url, code=303)


@scanner.post('/scan/confirm')
@login_required
def confirm():
    """Validate and commit the reviewed scan action once."""
    signed = request.form.get('review', '')
    try:
        result = confirm_review(current_user, signed)
        return _confirm_response(url_for('scanner.transaction', ident=result['operation_id'], saved=1))
    except DomainError as exc:
        flash(str(exc), 'warning')
        return _confirm_response(url_for('scanner.review', review=signed), 409)
    except (IntegrityError, OperationalError):
        db.session.rollback()
        # The same review token is retained. The browser checks status before offering a retry.
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(error='The database could not confirm the result. Check transaction status before retrying.'), 503
        flash('Could not confirm the result. Check transaction status before retrying.', 'warning')
        try:
            review_data = read_review(current_user, signed, max_age=None)
            return redirect(url_for('scanner.status', token=review_data['token']))
        except DomainError:
            return redirect(url_for('inventory.scan'))


@scanner.get('/scan/status/<token>')
@login_required
def status(token):
    """Report whether a scan update was already committed."""
    if not re.fullmatch(r'[a-f0-9]{32}', token):
        abort(404)
    op = db.session.scalar(select(Operation).where(Operation.store_id == current_user.store_id,
        Operation.actor_id == current_user.id, Operation.token == token))
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(recorded=bool(op), url=url_for('scanner.transaction', ident=op.id, saved=1) if op else None)
    if op:
        return redirect(url_for('scanner.transaction', ident=op.id))
    return render_template('scan_status.html', token=token)


@scanner.get('/scan/transactions/<int:ident>')
@login_required
def transaction(ident):
    """Show a previously recorded scan transaction."""
    op = db.session.scalar(select(Operation).where(Operation.store_id == current_user.store_id, Operation.id == ident))
    sales_record = op is not None and op.kind in ('sale', 'refund')
    if not op or (current_user.role != 'owner' and op.actor_id != current_user.id and not (sales_record and can(current_user, 'sales'))):
        abort(404)
    movements = db.session.execute(select(StockMovement, Product, Location).join(Product, Product.id == StockMovement.product_id)
        .join(Location, Location.id == StockMovement.location_id).where(StockMovement.store_id == current_user.store_id,
        StockMovement.operation_id == op.id).order_by(StockMovement.delta, StockMovement.id)).all()
    refund = db.session.scalar(select(SaleRefund).where(SaleRefund.store_id == current_user.store_id, SaleRefund.operation_id == op.id))
    sale = db.session.scalar(select(Sale).where(Sale.store_id == current_user.store_id,
                                               Sale.id == refund.sale_id if refund else Sale.operation_id == op.id))
    refunds = db.session.scalars(select(SaleRefund).where(SaleRefund.store_id == current_user.store_id, SaleRefund.sale_id == sale.id)
                                 .order_by(SaleRefund.id)).all() if sale else []
    product = db.session.get(Product, sale.product_id) if sale else (movements[0][1] if movements else None)
    state = product_state(current_user.store_id, product.id) if product and not product.archived else None
    actor = db.session.get(User, op.actor_id)
    store = db.session.get(Store, current_user.store_id)
    left_units = sale.quantity - sum(r.quantity for r in refunds) if sale else 0
    left_cents = sale_amount(sale) - sum(r.amount_cents for r in refunds) if sale else 0
    places = db.session.scalars(select(Location).where(Location.store_id == current_user.store_id, Location.archived.is_(False),
                                                      Location.status == 'active').order_by(Location.code)).all()
    return render_template('scan_transaction.html', op=op, movements=movements, sale=sale, refund=refund, refunds=refunds,
        product=product, state=state, actor=actor, zone=store.timezone, actions=ACTIONS, saved=request.args.get('saved') == '1',
        sale_amount=sale_amount(sale) if sale else 0, left_units=left_units, left_cents=left_cents, places=places,
        sale_op=db.session.get(Operation, sale.operation_id) if sale and refund else None, token=uuid4().hex,
        names=dict(db.session.execute(select(User.id, User.name).where(User.store_id == current_user.store_id)).all()))


@scanner.post('/scan/transactions/<int:ident>/refund')
@permission_required('refunds')
def refund(ident):
    """Give money back for (part of) a recorded sale; optionally put the returned items back on a shelf."""
    sale = db.session.scalar(select(Sale).where(Sale.store_id == current_user.store_id, Sale.operation_id == ident))
    if not sale:
        abort(404)
    form = request.form
    try:
        amount = form.get('amount', '').strip().replace('$', '')
        if amount:
            try:
                amount = round(float(amount) * 100)
            except ValueError:
                raise DomainError('Enter the refund as an amount, for example 5.50, or leave it blank.') from None
        payload = dict(sale_id=sale.id, quantity=form.get('quantity', ''), amount_cents=amount if amount != '' else None,
                       reason=form.get('reason', '')[:250], restock=form.get('restock') == 'yes',
                       location_id=form.get('location_id') if form.get('restock') == 'yes' else None)
        result = execute(current_user, 'refund', payload, form.get('token', ''))
        flash(('Already recorded; nothing was refunded twice.' if result['duplicate'] else
               f"Refund recorded: {result['quantity']} {'item' if result['quantity'] == 1 else 'items'}"
               + (', back in stock.' if result['restocked'] else ', not returned to stock.')
               + ' Revenue for today goes down by the refunded amount.'), 'success')
        return redirect(url_for('scanner.transaction', ident=result['operation_id']))
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        flash(str(exc) if isinstance(exc, DomainError) else 'The refund could not be saved. Try again.', 'danger')
        return redirect(url_for('scanner.transaction', ident=ident) + '#refund')
