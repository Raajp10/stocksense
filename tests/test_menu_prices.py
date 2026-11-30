"""Menu items with recipes (costing, till import uses ingredients) and supplier price-change tracking."""
import pytest
from sqlalchemy import select, func
from app.extensions import db
from app.models import MenuItem, MenuSale, Product, Sale, Location, PriceChange, PurchaseOrder, PurchaseOrderItem, Supplier
from app.services.catalog_import import read_rows
from app.services.common import DomainError
from app.services.inventory import quantity, reconciliation, execute
from app.services.menu import save, menu, amount_milli, affected_by
from app.services.reporting import report
from app.services.sales_import import preview, apply


def oat():
    return db.session.scalar(select(Product).where(Product.store_id == 1))


def locs():
    return [l.id for l in db.session.scalars(select(Location).where(Location.store_id == 1).order_by(Location.kind.desc()))]


def latte(owner, price='5.25', amount='0.25'):
    return save(owner, None, 'Oat latte', 'Coffee', price, [(oat().id, amount), ('', '')])


def test_amounts_are_thousandths_and_validated():
    assert amount_milli('0.25') == 250 and amount_milli('1') == 1000 and amount_milli('0.018') == 18
    for bad in ('0', '-1', 'abc', '0.0005', '5000'):
        with pytest.raises(DomainError):
            amount_milli(bad)


def test_menu_costing_profit_and_food_cost(app, owner):
    item = latte(owner)
    (row,) = menu(1)
    assert row['cost'] == 88 and row['profit'] == 438 and row['food_cost'] == pytest.approx(16.7) and not row['high']
    save(owner, item.id, 'Oat latte', 'Coffee', '1.00', [(oat().id, '0.25')])
    (row,) = menu(1)
    assert row['high'] and row['food_cost'] == pytest.approx(87.5)
    assert [m.name for m in affected_by(1, oat().id)] == ['Oat latte']


def test_menu_validation(app, owner):
    with pytest.raises(DomainError, match='at least one ingredient'):
        save(owner, None, 'Empty', '', '3', [])
    latte(owner)
    with pytest.raises(DomainError, match='already exists'):
        latte(owner)
    with pytest.raises(DomainError):  # other store's product
        other = db.session.scalar(select(Product).where(Product.store_id == 2))
        save(owner, None, 'Sneaky', '', '3', [(other.id, '1')])


def test_till_import_of_menu_items_uses_recipe_ingredients_with_carry(app, owner):
    latte(owner)
    data = b'Item,Qty,Gross sales\nOat latte,6,31.50\n'  # 6 x 0.25 = 1.5 cartons -> 1 off stock, 0.5 carried
    result = preview(1, read_rows(data, 'till.csv'), data)
    (line,) = result['lines']
    assert line['kind'] == 'menu' and line['unit_cents'] == 525 and '1.5 unit Oat milk' in line['uses_text']
    apply(owner, result['lines'], result['digest'], locs())
    assert quantity(1, oat().id) == 7 and oat().usage_carry == 500
    ms = db.session.scalar(select(MenuSale))
    assert (ms.quantity, ms.price_cents, ms.cost_cents) == (6, 525, 525)  # 6 x 87.5 cents
    used = db.session.scalar(select(Sale).where(Sale.menu_sale_id == ms.id))
    assert used.quantity == 1 and used.price_cents == 0
    data2 = b'Item,Qty\nOat latte,2\n'  # 0.5 carried + 0.5 -> exactly 1 more carton
    r2 = preview(1, read_rows(data2, 't2.csv'), data2)
    apply(owner, r2['lines'], r2['digest'], locs())
    assert quantity(1, oat().id) == 6 and oat().usage_carry == 0 and reconciliation(1) == []
    m = report(1)['money']
    assert m['revenue'] == 8 * 525 and m['gross_profit'] == 8 * 525 - (525 + 175)
    assert m['earners'][0]['menu'] and m['earners'][0]['name'] == 'Oat latte'
    assert report(1)['units'] == 8  # lattes sold, not cartons used


def test_menu_item_needing_more_than_stock_is_blocked(app, owner):
    latte(owner, amount='2')
    data = b'Item,Qty\nOat latte,5\n'  # 10 cartons, only 8
    result = preview(1, read_rows(data, 'till.csv'), data)
    assert result['blocked'] and 'only 8' in result['lines'][0]['error']
    with pytest.raises(DomainError):
        apply(owner, result['lines'], result['digest'], locs())
    assert quantity(1, oat().id) == 8 and db.session.scalar(select(func.count(MenuSale.id))) == 0 and oat().usage_carry == 0


def test_received_order_at_new_cost_records_price_change(app, owner):
    p = oat(); supplier = db.session.scalar(select(Supplier).where(Supplier.store_id == 1))
    order = PurchaseOrder(store_id=1, supplier_id=supplier.id, status='approved', created_by=owner.id, approved_by=owner.id)
    db.session.add(order); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=p.id, destination_id=locs()[1], quantity=4, cost_cents=385))
    db.session.commit()
    execute(owner, 'order_receipt', dict(order_id=order.id), 'receive_order_price_000001')
    change = db.session.scalar(select(PriceChange))
    assert (change.old_cents, change.new_cents, change.supplier_id) == (350, 385, supplier.id) and oat().cost_cents == 385
    latte(owner)
    (alert,) = report(1)['price_changes']
    assert alert['up'] and alert['pct'] == 10.0 and [m.name for m in alert['menu']] == ['Oat latte']


def test_same_cost_records_nothing(app, owner):
    p = oat(); supplier = db.session.scalar(select(Supplier).where(Supplier.store_id == 1))
    order = PurchaseOrder(store_id=1, supplier_id=supplier.id, status='approved', created_by=owner.id, approved_by=owner.id)
    db.session.add(order); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=p.id, destination_id=locs()[1], quantity=1, cost_cents=350))
    db.session.commit()
    execute(owner, 'order_receipt', dict(order_id=order.id), 'receive_order_price_000002')
    assert db.session.scalar(select(func.count(PriceChange.id))) == 0


def test_menu_pages_owner_only(app, client, signed_in, owner):
    assert signed_in.get('/menu').status_code == 200
    page = signed_in.post('/menu/new', data={'name': 'Oat latte', 'category': 'Coffee', 'price': '5.25',
                                             'product_id': [str(oat().id), ''], 'amount': ['0.25', '']}, follow_redirects=True)
    assert b'Saved Oat latte' in page.data and b'16.7%' in page.data
    item = db.session.scalar(select(MenuItem))
    detail = signed_in.get(f'/menu/{item.id}')
    assert b'Cost to make' in detail.data and b'0.25 unit' in detail.data
    assert b'Used in menu items' in signed_in.get(f'/products/{oat().id}').data
    bad = signed_in.post('/menu/new', data={'name': 'X', 'price': '2', 'product_id': [str(oat().id)], 'amount': ['abc']}, follow_redirects=True)
    assert b'must be a number' in bad.data
    signed_in.post('/logout'); client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    assert client.get('/menu').status_code in (302, 403)


def test_demo_seed_has_menu_and_price_history(tmp_path, monkeypatch):
    from app import create_app
    from app.cli import seed
    monkeypatch.setenv('DEMO_OWNER_PASSWORD', 'owner-password-123'); monkeypatch.setenv('DEMO_STAFF_PASSWORD', 'staff-password-123')
    demo = create_app({'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/demo.db', 'UPLOAD_DIR': str(tmp_path / 'up'), 'TESTING': True})
    with demo.app_context():
        from flask_migrate import upgrade
        upgrade(directory='migrations'); seed(demo)
        rows = {r['item'].name: r for r in menu(1)}
        assert len(rows) == 6 and rows['Oat hot chocolate']['high'] and not rows['Oat latte']['high']
        alerts = {a['change'].product.name: a for a in report(1)['price_changes']}
        assert alerts['Oat milk']['up'] and {m.name for m in alerts['Oat milk']['menu']} >= {'Oat latte', 'Oat hot chocolate'}
        from pathlib import Path
        demo_file = Path('DEMO/excel/square_item_sales.csv').read_bytes()
        result = preview(1, read_rows(demo_file, 'square_item_sales.csv'), demo_file)
        assert sum(l['kind'] == 'menu' for l in result['lines']) == 3 and result['problems'] == 1 and not result['blocked']


def test_supplier_bill_with_new_price_updates_cost_and_history(app, owner):
    from tests.test_business_workflows import TEXT, ready_import, key
    draft = ready_import(owner, TEXT.replace('OAT-001,Oat milk,12,3.50,42.00', 'OAT-001,Oat milk,12,3.85,46.20').replace('Total: 57.00', 'Total: 61.20'))
    execute(owner, 'document_receipt', {'draft_id': draft.id, 'version': draft.version}, key())
    change = db.session.scalar(select(PriceChange).where(PriceChange.product_id == oat().id))
    assert (change.old_cents, change.new_cents) == (350, 385) and 'INV-1042' in change.source and oat().cost_cents == 385
    assert db.session.scalar(select(func.count(PriceChange.id))) == 1  # the brand-new product starts at its bill cost
