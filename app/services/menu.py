"""Menu items and recipes: what a drink or dish is made of, what it costs to make, and its margin.

Quantities are stored in thousandths of the product's unit (`milli`), so "0.25 carton of oat milk"
is 250. Stock stays in whole units: each product keeps a `usage_carry` of thousandths used by
recipes but not yet taken off the shelf, and a whole unit is removed each time it passes 1,000.
"""
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from ..extensions import db
from ..models import MenuItem, RecipeLine, Product
from .common import DomainError, lock_store, scoped
from .documents import name_key, name_sizes

FOOD_COST_TARGET = 35  # % of price; cafés usually aim for 25–35%


def amount_milli(text, label='Amount'):
    """'0.25' -> 250 (thousandths of a unit). Must be > 0, at most 3 decimals, at most 1,000 units."""
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        raise DomainError(f'{label} must be a number like 0.25 or 1.')
    if not value.is_finite() or value <= 0 or value > 1000 or value != value.quantize(Decimal('0.001')):
        raise DomainError(f'{label} must be between 0.001 and 1,000, with at most 3 decimals.')
    return int(value * 1000)


def price_cents(text):
    try:
        value = Decimal(str(text).replace('$', '').strip())
    except InvalidOperation:
        raise DomainError('Menu price must be a number like 5.50.')
    if not value.is_finite() or value < 0 or value > 100000:
        raise DomainError('Menu price must be between 0 and 100,000.')
    return int((value * 100).quantize(Decimal('1')))


def costing(item):
    """Cost, profit and food-cost % for one serving at today's product costs."""
    cost = item.cost_cents
    profit = item.price_cents - cost
    food = round(100 * cost / item.price_cents, 1) if item.price_cents else None
    return dict(item=item, cost=round(cost), profit=round(profit), food_cost=food,
                high=food is not None and food > FOOD_COST_TARGET, loss=profit <= 0)


def menu(store_id, archived=False):
    items = db.session.scalars(select(MenuItem).where(MenuItem.store_id == store_id, MenuItem.archived.is_(archived))
                               .order_by(MenuItem.category, MenuItem.name)).all()
    return [costing(i) for i in items]


def affected_by(store_id, product_id):
    """Active menu items that use a product (for price-change alerts)."""
    return db.session.scalars(select(MenuItem).join(RecipeLine, (RecipeLine.menu_item_id == MenuItem.id) & (RecipeLine.store_id == MenuItem.store_id))
                              .where(MenuItem.store_id == store_id, MenuItem.archived.is_(False), RecipeLine.product_id == product_id)
                              .order_by(MenuItem.name)).all()


def find(store_id, name):
    """Match a till item name to one menu item (case, spacing and punctuation ignored; sizes must agree)."""
    items = db.session.scalars(select(MenuItem).where(MenuItem.store_id == store_id, MenuItem.archived.is_(False))).all()
    same = [i for i in items if name_key(i.name) == name_key(name)
            and not (name_sizes(name) and name_sizes(i.name) and name_sizes(name) != name_sizes(i.name))]
    return same[0] if len(same) == 1 else None


def save(actor, ident, name, category, price, lines):
    """Create (ident=None) or update a menu item and replace its recipe. `lines` = [(product_id, amount_text)]."""
    try:
        actor = lock_store(actor, owner=True)
        name = (name or '').strip()[:120]
        if not name:
            raise DomainError('Enter the menu item name, as it appears on your till.')
        item = scoped(MenuItem, ident, actor.store_id) if ident else MenuItem(store_id=actor.store_id)
        clash = db.session.scalar(select(MenuItem.id).where(MenuItem.store_id == actor.store_id, MenuItem.name == name, MenuItem.id != (ident or 0)))
        if clash:
            raise DomainError(f'A menu item called “{name}” already exists.')
        recipe = {}
        for product_id, amount in lines:
            if not str(product_id or '').strip() and not str(amount or '').strip():
                continue
            if not str(product_id or '').strip():
                raise DomainError('Choose a product for every ingredient amount you entered.')
            product = scoped(Product, int(product_id), actor.store_id, True)
            milli = amount_milli(amount, f'Amount of {product.name}')
            recipe[product.id] = recipe.get(product.id, 0) + milli
        if not recipe:
            raise DomainError('Add at least one ingredient, for example 0.25 carton of oat milk.')
        item.name, item.category, item.price_cents = name, (category or 'Drinks').strip()[:60] or 'Drinks', price_cents(price)
        if not ident:
            db.session.add(item)
        db.session.flush()
        item.lines.clear()
        db.session.flush()
        for product_id, milli in recipe.items():
            item.lines.append(RecipeLine(store_id=actor.store_id, product_id=product_id, milli=milli))
        db.session.commit()
        return item
    except Exception:
        db.session.rollback(); raise


def archive(actor, ident, restore=False):
    try:
        actor = lock_store(actor, owner=True)
        item = scoped(MenuItem, ident, actor.store_id)
        item.archived = not restore
        db.session.commit()
    except Exception:
        db.session.rollback(); raise
