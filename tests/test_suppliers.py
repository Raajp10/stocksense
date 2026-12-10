"""Suppliers: list-first page, separate Add/Edit, validation, duplicate warning, logo, audit, archive/restore, permissions."""
from io import BytesIO
from pathlib import Path
from PIL import Image
from sqlalchemy import select, func
from app.extensions import db
from app.models import Supplier, PurchaseOrder, PurchaseOrderItem, now
from tests.test_reorder_assistant import sell, row

BASE = dict(name='Fresh Dairy Co', contact='Maya Lin', email='orders@freshdairy.test', phone='+1 (555) 010-2030',
            lead_time_days='4', safety_days='', address='', notes='')


def png(size=(60, 40), fmt='PNG'):
    """Generate a small PNG logo fixture."""
    data = BytesIO()
    Image.new('RGB', size, 'green').save(data, fmt)
    data.seek(0)
    return data


def supplier(name):
    """Create a supplier for this test."""
    return db.session.scalar(select(Supplier).where(Supplier.store_id == 1, Supplier.name == name))


def count():
    """Count stock movements matching this test’s scope."""
    return db.session.scalar(select(func.count(Supplier.id)).where(Supplier.store_id == 1))


def test_list_first_with_add_button_and_no_inline_form(signed_in):
    """Verify list first with add button and no inline form."""
    page = signed_in.get('/suppliers').get_data(as_text=True)
    assert '+ Add supplier' in page and 'name="name"' not in page and 'Supplier' in page and 'Open' in page
    form = signed_in.get('/suppliers/new').get_data(as_text=True)
    assert 'Add supplier' in form and 'Create supplier' in form and 'Cancel' in form
    assert 'Typical days from placing an order to delivery.' in form and 'More details' in form
    assert 'value="3"' not in form and 'Store default: 3' in form  # no unexplained prefilled lead time
    assert signed_in.get('/manage/suppliers').headers['Location'].endswith('/suppliers')


def test_create_persists_after_refresh_and_logs_who(app, signed_in):
    """Verify create persists after refresh and logs who."""
    response = signed_in.post('/suppliers/new', data=BASE)
    s = supplier('Fresh Dairy Co')
    assert response.status_code == 302 and response.headers['Location'].endswith(f'/suppliers/{s.id}')
    assert (s.contact, s.email, s.lead_time_days, s.safety_days) == ('Maya Lin', 'orders@freshdairy.test', 4, 2)  # blank safety = store default
    assert s.activity[0]['action'] == 'Created' and s.activity[0]['actor'] == 'Owner'
    page = signed_in.get(f'/suppliers/{s.id}').get_data(as_text=True)
    assert 'mailto:orders@freshdairy.test' in page and 'tel:+15550102030' in page and 'Maya Lin' in page
    assert "doesn't send or record emails" in page
    assert 'Fresh Dairy Co' in signed_in.get('/suppliers').get_data(as_text=True)
    assert 'Fresh Dairy Co' in signed_in.get('/suppliers?q=maya').get_data(as_text=True)
    assert 'Fresh Dairy Co' not in signed_in.get('/suppliers?q=nomatch').get_data(as_text=True)


def test_validation_rejects_blank_name_and_bad_email_without_saving(app, signed_in):
    """Verify validation rejects blank name and bad email without saving."""
    before = count()
    blank = signed_in.post('/suppliers/new', data=dict(BASE, name='  '))
    assert blank.status_code == 422 and "Enter the supplier&#39;s name." in blank.get_data(as_text=True)
    bad = signed_in.post('/suppliers/new', data=dict(BASE, email='orders at dairy'))
    assert bad.status_code == 422 and 'Enter a valid email address' in bad.get_data(as_text=True)
    assert 'value="Maya Lin"' in bad.get_data(as_text=True)  # what was typed is kept
    assert signed_in.post('/suppliers/new', data=dict(BASE, lead_time_days='-1')).status_code == 422
    assert count() == before


def test_likely_duplicate_warns_and_needs_confirmation_never_merges(app, signed_in):
    """Verify likely duplicate warns and needs confirmation never merges."""
    signed_in.post('/suppliers/new', data=BASE)
    warned = signed_in.post('/suppliers/new', data=dict(BASE, name='The Fresh Dairy Co.'))
    assert warned.status_code == 409 and 'looks like a supplier you already have' in warned.get_data(as_text=True)
    assert supplier('The Fresh Dairy Co.') is None
    assert signed_in.post('/suppliers/new', data=dict(BASE, name='The Fresh Dairy Co.', confirm_duplicate='yes')).status_code == 302
    assert supplier('Fresh Dairy Co') and supplier('The Fresh Dairy Co.')


def test_edit_shows_saved_values_persists_and_audits_lead_time(app, signed_in):
    """Verify edit shows saved values persists and audits lead time."""
    page = signed_in.get('/suppliers/1/edit').get_data(as_text=True)
    assert 'Edit Supplier' in page and 'Save changes' in page and 'value="3"' in page and 'data-unsaved-guard' in page
    data = dict(name='Supplier', contact='Ana', email='', phone='', lead_time_days='9', safety_days='1', address='1 Main St', notes='Calls back on Mondays')
    assert signed_in.post('/suppliers/1/edit', data=data).status_code == 302
    db.session.expire_all()
    s = db.session.get(Supplier, 1)
    assert (s.lead_time_days, s.safety_days, s.contact, s.notes) == (9, 1, 'Ana', 'Calls back on Mondays')
    changes = {c['field']: (c['before'], c['after']) for c in s.activity[-1]['changes']}
    assert s.activity[-1]['action'] == 'Edited' and changes['lead_time_days'] == (3, 9) and changes['safety_days'] == (2, 1)
    detail = signed_in.get('/suppliers/1').get_data(as_text=True)
    assert 'Lead time (days)' in detail and 'Edited' in detail and 'by Owner' in detail


def test_cancel_and_unchanged_save_make_no_change(app, signed_in):
    """Verify cancel and unchanged save make no change."""
    before = db.session.get(Supplier, 1).activity
    assert 'href="/suppliers" data-cancel' in signed_in.get('/suppliers/1/edit').get_data(as_text=True)
    data = dict(name='Supplier', contact='', email='', phone='', lead_time_days='3', safety_days='2', address='', notes='')
    signed_in.post('/suppliers/1/edit', data=data)
    db.session.expire_all()
    assert db.session.get(Supplier, 1).activity == before  # nothing changed, nothing logged


def test_lead_time_change_updates_reorder_suggestion(app, owner, signed_in):
    """Verify lead time change updates reorder suggestion."""
    sell(owner, 2)
    short = row()
    data = dict(name='Supplier', contact='', email='', phone='', lead_time_days='20', safety_days='2', address='', notes='')
    assert signed_in.post('/suppliers/1/edit', data=data).status_code == 302
    db.session.expire_all()
    long = row()
    assert long['horizon'] == 22 and short['horizon'] == 5 and long['order_qty'] > short['order_qty']


def test_logo_upload_replace_remove_and_type_check(app, signed_in):
    """Verify logo upload replace remove and type check."""
    uploads = Path(app.config['UPLOAD_DIR'])
    base = dict(name='Supplier', contact='', email='', phone='', lead_time_days='3', safety_days='2', address='', notes='')
    signed_in.post('/suppliers/1/edit', data=dict(base, logo=(png(), 'logo.png')), content_type='multipart/form-data')
    db.session.expire_all()
    first = db.session.get(Supplier, 1).logo_key
    assert first and (uploads / first).exists()
    assert signed_in.get('/suppliers/1/logo').status_code == 200
    assert '/suppliers/1/logo' in signed_in.get('/suppliers').get_data(as_text=True)
    signed_in.post('/suppliers/1/edit', data=dict(base, logo=(png((30, 30), 'JPEG'), 'new.jpg')), content_type='multipart/form-data')
    db.session.expire_all()
    second = db.session.get(Supplier, 1).logo_key
    assert second != first and not (uploads / first).exists()
    bad = signed_in.post('/suppliers/1/edit', data=dict(base, logo=(BytesIO(b'GIF89a not really'), 'x.gif')), content_type='multipart/form-data')
    assert bad.status_code == 422 and 'not a safe, valid image' in bad.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Supplier, 1).logo_key == second
    signed_in.post('/suppliers/1/edit', data=dict(base, remove_logo='yes'))
    db.session.expire_all()
    s = db.session.get(Supplier, 1)
    assert s.logo_key is None and not (uploads / second).exists() and signed_in.get('/suppliers/1/logo').status_code == 404
    assert [e['action'] for e in s.activity][-3:] == ['Logo added', 'Logo replaced', 'Logo removed']
    assert 'sup-initials' in signed_in.get('/suppliers').get_data(as_text=True)


def test_archive_explains_blocks_while_in_use_keeps_history_and_restores(app, owner, signed_in):
    """Verify archive explains blocks while in use keeps history and restores."""
    blocked = signed_in.get('/suppliers/1/archive').get_data(as_text=True)
    assert "Can't archive yet" in blocked and 'Oat milk' in blocked and 'Archive supplier' not in blocked
    assert signed_in.post('/suppliers/1/archive').status_code == 200
    assert not db.session.get(Supplier, 1).archived
    signed_in.post('/suppliers/new', data=dict(BASE))
    s = supplier('Fresh Dairy Co')
    order = PurchaseOrder(store_id=1, supplier_id=s.id, created_by=owner.id, status='received', received_at=now())
    db.session.add(order); db.session.flush()
    db.session.add(PurchaseOrderItem(store_id=1, order_id=order.id, product_id=1, destination_id=2, quantity=2, cost_cents=350, received_quantity=2))
    db.session.commit()
    page = signed_in.get(f'/suppliers/{s.id}/archive').get_data(as_text=True)
    assert 'no new purchase orders can be created' in page and '1 past purchase order stays in history' in page
    assert signed_in.post(f'/suppliers/{s.id}/archive').status_code == 302
    db.session.expire_all()
    assert supplier('Fresh Dairy Co').archived and db.session.get(PurchaseOrder, order.id).supplier_id == s.id
    assert '<strong>Fresh Dairy Co</strong>' not in signed_in.get('/suppliers').get_data(as_text=True)
    assert '<strong>Fresh Dairy Co</strong>' in signed_in.get('/suppliers?status=archived').get_data(as_text=True)
    assert 'Fresh Dairy Co' not in signed_in.get('/products/new').get_data(as_text=True)  # not offered for new products
    assert f'#{order.id:04d}' in signed_in.get(f'/suppliers/{s.id}').get_data(as_text=True)
    assert signed_in.post(f'/suppliers/{s.id}/restore').status_code == 302
    db.session.expire_all()
    assert not supplier('Fresh Dairy Co').archived
    assert [e['action'] for e in supplier('Fresh Dairy Co').activity][-2:] == ['Archived', 'Restored']


def test_staff_and_other_stores_are_denied(app, client):
    """Verify staff and other stores are denied."""
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    for path in ['/suppliers', '/suppliers/new', '/suppliers/1', '/suppliers/1/edit', '/suppliers/1/archive', '/manage/suppliers']:
        assert client.get(path).status_code == 403, path
    for path in ['/suppliers/new', '/suppliers/1/edit', '/suppliers/1/archive', '/suppliers/1/restore']:
        assert client.post(path, data=dict(BASE)).status_code == 403, path
    assert count() == 1 and db.session.get(Supplier, 1).lead_time_days == 3
    client.post('/logout')
    assert client.post('/login', data={'email': 'other@test.test', 'password': 'test-password'}).status_code == 302
    for path in ['/suppliers/1', '/suppliers/1/edit', '/suppliers/1/archive', '/suppliers/1/logo']:
        assert client.get(path).status_code == 404, path
    assert client.post('/suppliers/1/edit', data=dict(BASE)).status_code == 404
    db.session.expire_all()
    assert db.session.get(Supplier, 1).name == 'Supplier'


def test_product_form_new_supplier_is_logged(app, signed_in):
    """Verify product form new supplier is logged."""
    data = dict(name='Tea', sku='TEA-1', category='Drinks', unit='unit', supplier_id='__new__', supplier_new='Leaf Traders',
                price='2.00', cost='1.00', reorder_level='1', opening_quantity='0', opening_location_id='1')
    assert signed_in.post('/products/new', data=data).status_code == 302
    s = supplier('Leaf Traders')
    assert s.activity[0]['action'] == 'Created from the product form' and s.activity[0]['actor'] == 'Owner'
