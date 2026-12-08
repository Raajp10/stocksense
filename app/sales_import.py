"""Owner imports the till/POS "item sales" export (Square, Toast, Clover, any CSV/Excel): upload -> preview -> record."""
import json
from pathlib import Path
from uuid import uuid4
from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, abort
from flask_login import current_user
from sqlalchemy import select
from .extensions import db
from .models import Location
from .routes import owner_required, fail
from .services.catalog_import import read_rows
from .services.sales_import import preview, apply
from .services.common import DomainError

sales_import = Blueprint('sales_import', __name__)


def _pending(token):
    """Server-side file holding one previewed till report (the browser only gets the token)."""
    if not token or not token.isalnum() or len(token) > 64: abort(404)
    folder = Path(current_app.instance_path) / 'sales-imports'
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f'{token}.json'


def _locations():
    """Active locations, shop-floor shelves first (that is where till sales leave from)."""
    rows = db.session.scalars(select(Location).where(Location.store_id == current_user.store_id, Location.archived.is_(False))).all()
    return sorted(rows, key=lambda l: ({'shelf': 0, 'general': 1, 'backroom': 2}.get(l.kind, 3), l.code))


@sales_import.route('/sales/import', methods=['GET', 'POST'])
@owner_required
def upload():
    """GET: upload page. POST: read the till export and show a preview; nothing is saved yet."""
    if request.method == 'POST':
        file = request.files.get('sheet')
        try:
            if not file or not file.filename: raise DomainError('Choose the till export (.csv or .xlsx).')
            data = file.read()
            result = preview(current_user.store_id, read_rows(data, file.filename), data)
            token = uuid4().hex
            _pending(token).write_text(json.dumps({'store_id': current_user.store_id, 'user_id': current_user.id,
                                                   'filename': file.filename[:200], 'digest': result['digest'],
                                                   'lines': [l for l in result['lines'] if 'error' not in l]}))
            return render_template('sales_import.html', result=result, token=token, filename=file.filename, locations=_locations())
        except DomainError as exc:
            fail(exc)
    return render_template('sales_import.html', result=None)


@sales_import.post('/sales/import/confirm')
@owner_required
def confirm():
    """Record every previewed sale in one transaction, then delete the pending file."""
    path = _pending(request.form.get('token', ''))
    if not path.exists():
        flash('This preview has expired or was already recorded. Upload the till report again.', 'danger')
        return redirect(url_for('sales_import.upload'))
    pending = json.loads(path.read_text())
    if pending['store_id'] != current_user.store_id or pending['user_id'] != current_user.id: abort(404)
    order = [l.id for l in _locations()]
    try:
        first = int(request.form.get('location_id') or order[0])
        order = [first] + [i for i in order if i != first]
    except (ValueError, IndexError):
        pass
    try:
        result = apply(current_user, pending['lines'], pending['digest'], order)
        path.unlink(missing_ok=True)
        flash(f"Recorded {result['units']} unit{'' if result['units'] == 1 else 's'} sold ({result['revenue_cents'] / 100:,.2f} in sales) from {pending['filename']}. "
              "Stock and reorder suggestions are updated.", 'success')
        return redirect(url_for('dashboard.index'))
    except DomainError as exc:
        fail(exc)
        return redirect(url_for('sales_import.upload'))


@sales_import.get('/sales')
@owner_required
def history():
    """Owner: sales history for chosen dates (default last 7 days) - totals, per product, and each sale."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from .models import Product, Sale, Store, User
    from .services.reorder import utc_bounds
    store = db.session.get(Store, current_user.store_id)
    today = datetime.now(ZoneInfo(store.timezone)).date()
    try:
        start = datetime.strptime(request.args['start'], '%Y-%m-%d').date() if request.args.get('start') else today - timedelta(days=6)
        end = datetime.strptime(request.args['end'], '%Y-%m-%d').date() if request.args.get('end') else today
        if end < start or (end - start).days > 366:
            raise DomainError('Choose a start date before the end date, at most a year apart.')
    except (ValueError, DomainError) as exc:
        flash(str(exc) if isinstance(exc, DomainError) else 'Enter valid dates.', 'danger')
        start, end = today - timedelta(days=6), today
    lo, hi = utc_bounds(start, end + timedelta(days=1), store.timezone)
    sales = db.session.execute(select(Sale, Product, Location.code, User.name)
        .join(Product, (Product.id == Sale.product_id) & (Product.store_id == Sale.store_id))
        .join(Location, (Location.id == Sale.location_id) & (Location.store_id == Sale.store_id))
        .join(User, (User.id == Sale.actor_id) & (User.store_id == Sale.store_id))
        .where(Sale.store_id == store.id, Sale.effective_at >= lo, Sale.effective_at < hi)
        .order_by(Sale.effective_at.desc(), Sale.id.desc())).all()
    by_product = {}
    for sale, product, _, _ in sales:
        row = by_product.setdefault(product.id, {'product': product, 'units': 0, 'revenue': 0})
        row['units'] += sale.quantity; row['revenue'] += sale.quantity * sale.price_cents
    products = sorted(by_product.values(), key=lambda r: (-r['revenue'], r['product'].name))
    return render_template('sales_history.html', start=start, end=end, today=today, timezone=store.timezone, timedelta=timedelta,
        sales=sales[:300], total_sales=len(sales), products=products,
        units=sum(r['units'] for r in products), revenue=sum(r['revenue'] for r in products))
