"""Product-first scanner pages; every write requires a signed review and explicit confirmation."""
import re
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, jsonify
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from .extensions import db
from .models import Product, Location, PurchaseOrder, Operation, StockMovement, Sale, User, Store
from .services.common import DomainError, scoped, whole
from .services.scan import BARCODE
from .services.scan_update import ACTIONS, identify, product_state, build_review, read_review, confirm_review

scanner = Blueprint('scanner', __name__)


def _page(product_id=None, action=None, form=None, **extra):
    state = product_state(current_user.store_id, product_id) if product_id else {}
    action = action if action in ACTIONS else None
    return render_template('scan.html', state=state, action=action, actions=ACTIONS, form=form or {},
        code=request.values.get('code', '')[:200], results=None, unknown=False, error=None,
        order_id=request.values.get('order_id', ''), **extra)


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
        return render_template('scan.html', state={}, action=None, actions=ACTIONS, form={}, code=code[:200],
            results=results[:50], more_results=len(results)>50, unknown=not results, error=error,
            order_id=order_id, intended_action=mode if mode in ACTIONS else None,
            add_code=code if BARCODE.fullmatch(code) else '')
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
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(url=url), status
    return redirect(url, code=303)


@scanner.post('/scan/confirm')
@login_required
def confirm():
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
    op = db.session.scalar(select(Operation).where(Operation.store_id == current_user.store_id, Operation.id == ident))
    if not op or (current_user.role != 'owner' and op.actor_id != current_user.id):
        abort(404)
    movements = db.session.execute(select(StockMovement, Product, Location).join(Product, Product.id == StockMovement.product_id)
        .join(Location, Location.id == StockMovement.location_id).where(StockMovement.store_id == current_user.store_id,
        StockMovement.operation_id == op.id).order_by(StockMovement.delta, StockMovement.id)).all()
    sale = db.session.scalar(select(Sale).where(Sale.store_id == current_user.store_id, Sale.operation_id == op.id))
    state = product_state(current_user.store_id, movements[0][1].id) if movements and not movements[0][1].archived else None
    actor = db.session.get(User, op.actor_id)
    store = db.session.get(Store, current_user.store_id)
    return render_template('scan_transaction.html', op=op, movements=movements, sale=sale, state=state, actor=actor,
        zone=store.timezone, actions=ACTIONS, saved=request.args.get('saved')=='1')
