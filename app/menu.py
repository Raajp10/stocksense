"""Menu & recipes pages (owner): list menu items with cost, profit and food-cost %; create, edit and archive them."""
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import current_user
from sqlalchemy import select
from .extensions import db
from .models import MenuItem, Product
from .routes import owner_required, fail
from .services.common import DomainError, scoped
from .services.menu import menu as menu_rows, save, archive, costing, FOOD_COST_TARGET

menu = Blueprint('menu', __name__)
ROWS = 8  # ingredient rows on the form


def _products():
    return db.session.scalars(select(Product).where(Product.store_id == current_user.store_id, Product.archived.is_(False))
                              .order_by(Product.name)).all()


@menu.get('/menu')
@owner_required
def index():
    """All menu items with what each costs to make and earns."""
    return render_template('menu.html', rows=menu_rows(current_user.store_id), archived=menu_rows(current_user.store_id, True),
                           target=FOOD_COST_TARGET)


def _form(item):
    """Show the form (item=None for a new menu item), keeping what the owner typed after an error."""
    if request.method == 'POST':
        lines = list(zip(request.form.getlist('product_id'), request.form.getlist('amount')))
        values = dict(name=request.form.get('name', ''), category=request.form.get('category', ''), price=request.form.get('price', ''))
    else:
        lines = [(str(l.product_id), f'{l.milli / 1000:.3f}'.rstrip('0').rstrip('.')) for l in item.lines] if item else []
        values = dict(name=item.name, category=item.category, price=f'{item.price_cents / 100:.2f}') if item \
            else dict(name='', category='Drinks', price='')
    lines += [('', '')] * max(0, ROWS - len(lines))
    return render_template('menu_form.html', item=item, values=values, lines=lines, products=_products(),
                           costed=costing(item) if item else None, target=FOOD_COST_TARGET)


@menu.route('/menu/new', methods=['GET', 'POST'])
@owner_required
def new():
    if request.method == 'POST':
        try:
            item = save(current_user, None, request.form.get('name'), request.form.get('category'), request.form.get('price'),
                        zip(request.form.getlist('product_id'), request.form.getlist('amount')))
            flash(f'Saved {item.name}. It now costs out from today\'s product costs.', 'success')
            return redirect(url_for('menu.index'))
        except (DomainError, ValueError) as exc:
            fail(exc if isinstance(exc, DomainError) else DomainError('Check the ingredient rows.'))
    return _form(None)


@menu.route('/menu/<int:ident>', methods=['GET', 'POST'])
@owner_required
def edit(ident):
    try:
        item = scoped(MenuItem, ident, current_user.store_id)
    except DomainError:
        from flask import abort; abort(404)
    if request.method == 'POST':
        try:
            item = save(current_user, ident, request.form.get('name'), request.form.get('category'), request.form.get('price'),
                        zip(request.form.getlist('product_id'), request.form.getlist('amount')))
            flash(f'Saved {item.name}.', 'success')
            return redirect(url_for('menu.index'))
        except (DomainError, ValueError) as exc:
            fail(exc if isinstance(exc, DomainError) else DomainError('Check the ingredient rows.'))
            item = scoped(MenuItem, ident, current_user.store_id)
    return _form(item)


@menu.post('/menu/<int:ident>/archive')
@owner_required
def archive_item(ident):
    try:
        archive(current_user, ident, restore=request.form.get('restore') == '1')
        flash('Menu item restored.' if request.form.get('restore') == '1' else 'Menu item archived. Till rows with its name will no longer match.', 'success')
    except DomainError as exc:
        fail(exc)
    return redirect(url_for('menu.index'))
