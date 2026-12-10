"""Till imports (upload -> preview -> record) and Sales history. Staff need the matching permission (services/access.py)."""
import json
from pathlib import Path
from uuid import uuid4
from datetime import timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, abort, session
from flask_login import current_user
from sqlalchemy import select
from .extensions import db
from .models import Location
from .routes import fail
from .services.access import permission_required, can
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
@permission_required('import_sales')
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
                                                   'filename': file.filename[:200], 'digest': result['digest'], 'content': result['content'],
                                                   'failed': result['problems'], 'skipped': result['skipped'],
                                                   'lines': [l for l in result['lines'] if 'error' not in l]}))
            return render_template('sales_import.html', result=result, token=token, filename=file.filename, locations=_locations())
        except DomainError as exc:
            fail(exc)
    return render_template('sales_import.html', result=None)


@sales_import.post('/sales/import/confirm')
@permission_required('import_sales')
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
        result = apply(current_user, pending['lines'], pending['digest'], order, content=pending.get('content'),
                       filename=pending['filename'], separate=request.form.get('separate') == 'yes')
        path.unlink(missing_ok=True)
        skipped, failed, reduced = result['skipped'], pending.get('failed', 0), result['reduced']
        amount = f"${result['revenue_cents'] / 100:,.2f}" if can(current_user, 'see_money') else 'the'
        flash(f"Imported {result['lines']} line{'' if result['lines'] == 1 else 's'} from {pending['filename']}: {amount} in sales. "
              f"Skipped {skipped} line{'' if skipped == 1 else 's'} already imported"
              + (f"; recorded only the extra quantity on {reduced} line{'' if reduced == 1 else 's'}" if reduced else '')
              + f"; {failed} row{'' if failed == 1 else 's'} failed. Stock and reorder suggestions are updated.", 'success')
        days = sorted(l['day'] for l in pending['lines'])
        return redirect(url_for('sales_import.history', start=days[0], end=days[-1], source='imported'))
    except DomainError as exc:
        fail(exc)
        return redirect(url_for('sales_import.upload'))


def _remember():
    """Keep the current filters so the way back from a sale (and from View all) lands on the same view."""
    session['sales_query'] = request.query_string.decode()[:500]


def sales_list_url():
    """Build the sales-history URL with the current filters."""
    query = session.get('sales_query', '')
    return url_for('sales_import.history') + (f'?{query}' if query else '')


@sales_import.app_context_processor
def _sales_link():
    """Build a link to the selected sale record."""
    return dict(sales_list_url=sales_list_url)


@sales_import.get('/sales')
@permission_required('sales')
def history():
    """Owner: sales for chosen dates - revenue, number of sales, products sold, breakdown and recent sales."""
    from .services.sales_history import history as build, SOURCES, SORTS, RECENT, fmt_date
    args, sorts = request.args, SORTS
    if not can(current_user, 'see_money'):  # revenue is hidden, so don't rank or sort by it
        args = request.args.to_dict()
        if args.get('sort', 'revenue') == 'revenue':
            args['sort'] = 'quantity'
        sorts = {k: v for k, v in SORTS.items() if k != 'revenue'}
    data = build(current_user.store_id, args)
    for e in data['errors']:
        flash(e, 'warning')
    _remember()
    return render_template('sales_history.html', **data, sources=SOURCES, sorts=sorts, recent=data['rows'][:RECENT],
                           fmt_date=fmt_date, timedelta=timedelta)


@sales_import.get('/sales/all')
@permission_required('sales')
def all_sales():
    """Every sale behind the page's totals, same filters, 100 per page."""
    from .services.sales_history import history as build, SOURCES, fmt_date
    data = build(current_user.store_id, request.args)
    _remember()
    page = max(1, request.args.get('page', 1, type=int))
    pages = max(1, -(-len(data['rows']) // 100))
    page = min(page, pages)
    return render_template('sales_all.html', **data, sources=SOURCES, page=page, pages=pages,
                           shown=data['rows'][(page - 1) * 100:page * 100], fmt_date=fmt_date)


@sales_import.get('/sales/export.csv')
@permission_required('sales')
def export():
    """CSV of exactly what the page shows (same dates, search, source and product), one row per sale."""
    from .routes import csv_response
    from .services.sales_history import history as build, SOURCES, fmt_range
    data = build(current_user.store_id, request.args)
    if data['errors']:
        abort(400)
    f = data['filters']
    scope = [fmt_range(f['start'], f['end']) + f' ({data["zone"]} dates, both days included)']
    if f['q']: scope.append(f'search “{f["q"]}”')
    if f['source']: scope.append(f'source {SOURCES[f["source"]]}')
    if data['focus']: scope.append(f'product {data["focus"]["product"].name}')
    money_ok, price_ok = can(current_user, 'see_money'), can(current_user, 'see_prices')
    def cash(cents, allowed=True):
        """Format a saved monetary amount for the sales page."""
        return f"{cents / 100:.2f}" if allowed else 'Hidden'
    summary = data['summary']
    notes = ['Sales history: ' + ', '.join(scope) + '.',
             f'{summary["sales"]} sales and {summary["refund_count"]} refunds; revenue {cash(summary["revenue"], money_ok)} '
             f'(sold {cash(summary["gross"], money_ok)} − discounts {cash(summary["discounts"], money_ok)} − refunds {cash(summary["refunds"], money_ok)}).',
             'Revenue = quantity × the price saved on each sale − its discount, minus refunds given in these dates; before tax. '
             'Refund rows have negative amounts. Stock used in the store and waste are not included.']
    from zoneinfo import ZoneInfo
    from datetime import timezone as tz
    def local(dt):
        """Format a stored UTC timestamp in the store’s local time."""
        return dt.replace(tzinfo=tz.utc).astimezone(ZoneInfo(data['zone'])).strftime('%Y-%m-%d %H:%M')
    return csv_response('sales-history', ['Type', 'Sale ID', f'Date and time ({data["zone"]})', 'SKU', 'Product', 'Quantity', 'Unit',
                                         'Unit price', 'Discount', 'Amount', 'Source', 'Reference', 'Location', 'Recorded by'],
        [['Refund' if r['kind'] == 'refund' else 'Sale', r['sale'].id, local(r['at']), r['product'].sku, r['product'].name,
          -r['quantity'] if r['kind'] == 'refund' else r['quantity'], r['product'].unit,
          cash(r['price'], price_ok) if r['price'] is not None else '', cash(r['discount'], money_ok), cash(r['amount'], money_ok),
          r['source_label'], r['reference'] + (f" · {r['refund'].reason}" if r['kind'] == 'refund' else ''),
          r['location'].code if r['location'] else '', r['user'].name] for r in data['rows']], notes=notes)
