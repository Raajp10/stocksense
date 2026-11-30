"""Import products from Excel/CSV (owner only): upload -> preview with errors -> confirm all at once."""
import json
from pathlib import Path
from uuid import uuid4
from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, abort, Response
from flask_login import current_user
from .routes import owner_required, fail
from .services.catalog_import import read_rows, preview, apply, template_xlsx
from .services.common import DomainError

catalog_import = Blueprint('catalog_import', __name__)


def _store(token):
    """Private file holding one pending preview (kept server-side; the browser only gets the token)."""
    if not token or not token.replace('-', '').isalnum() or len(token) > 64: abort(404)
    folder = Path(current_app.instance_path) / 'catalog-imports'
    folder.mkdir(exist_ok=True)
    return folder / f'{token}.json'


@catalog_import.route('/products/import', methods=['GET', 'POST'])
@owner_required
def upload():
    """GET: upload page. POST: read the spreadsheet and show a preview; nothing is saved yet."""
    if request.method == 'POST':
        file = request.files.get('sheet')
        try:
            if not file or not file.filename: raise DomainError('Choose an Excel (.xlsx) or CSV file.')
            result = preview(current_user.store_id, read_rows(file.read(), file.filename))
            token = uuid4().hex
            _store(token).write_text(json.dumps({'store_id': current_user.store_id, 'user_id': current_user.id,
                                                 'filename': file.filename[:200], 'rows': result['rows']}))
            return render_template('catalog_import.html', result=result, token=token, filename=file.filename)
        except DomainError as exc:
            fail(exc)
    return render_template('catalog_import.html', result=None)


@catalog_import.post('/products/import/confirm')
@owner_required
def confirm():
    """Apply a previewed import in one transaction, then delete the pending file."""
    token = request.form.get('token', '')
    path = _store(token)
    if not path.exists():
        flash('This preview has expired or was already imported. Upload the file again.', 'danger')
        return redirect(url_for('catalog_import.upload'))
    pending = json.loads(path.read_text())
    if pending['store_id'] != current_user.store_id or pending['user_id'] != current_user.id: abort(404)
    try:
        result = apply(current_user, pending['rows'], token)
        path.unlink(missing_ok=True)
        flash(f"Imported from {pending['filename']}: {result['created']} new products, {result['updated']} updated, "
              f"{result['units']} opening units added to stock.", 'success')
        return redirect(url_for('catalog.products'))
    except DomainError as exc:
        fail(exc)
        return redirect(url_for('catalog_import.upload'))


@catalog_import.get('/products/import/template.xlsx')
@owner_required
def template():
    """Download the Excel template with example rows."""
    return Response(template_xlsx(), mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename=StockSense_product_import_template.xlsx'})
