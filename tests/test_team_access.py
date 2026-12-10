"""Team access edits, role boundaries and last-owner protection."""
from sqlalchemy import select
from werkzeug.security import check_password_hash
from app.extensions import db
from app.models import User


def login(client,who='owner'):
    """Authenticate the browser or test client as the chosen user."""
    assert client.post('/login',data={'email':f'{who}@test.test','password':'test-password'}).status_code==302


def test_list_edit_password_actions_and_last_owner(app,client):
    """Verify list edit password actions and last owner."""
    login(client)
    listing=client.get('/manage/staff').get_data(as_text=True)
    assert all(text in listing for text in ('Owner','Staff','Active','Edit','owner@test.test','staff@test.test'))
    assert 'Reset password' not in listing
    edit=client.get('/manage/staff/2').get_data(as_text=True)
    assert all(text in edit for text in ('Save changes','Cancel','Account actions','Reset password','Deactivate account'))
    assert 'New password' in edit and '<details class="team-actions">' in edit
    assert 'name="password"' not in edit.split('<details class="team-actions">')[0]
    changed=client.post('/manage/staff/2',data={'name':'Team member','email':'newstaff@test.test','role':'staff','active':'1'},follow_redirects=True)
    assert b'Changes saved.' in changed.data
    staff=db.session.get(User,2)
    assert (staff.name,staff.email,staff.role,staff.active)==('Team member','newstaff@test.test','staff',True)
    old_hash=staff.password_hash
    client.post('/manage/staff/2/reset-password',data={'password':'new-strong-password'})
    assert staff.password_hash!=old_hash and check_password_hash(staff.password_hash,'new-strong-password')
    client.post('/manage/staff/2/deactivate')
    assert not staff.active
    client.post('/logout')
    assert client.post('/login',data={'email':'newstaff@test.test','password':'new-strong-password'}).status_code==200
    login(client)
    for data in ({'name':'Owner','email':'owner@test.test','role':'staff','active':'1'},
                 {'name':'Owner','email':'owner@test.test','role':'owner'}):
        response=client.post('/manage/staff/1',data=data)
        assert response.status_code==422 and b'at least one active Owner' in response.data
    assert client.post('/manage/staff/1/deactivate').status_code==302
    assert db.session.get(User,1).role=='owner' and db.session.get(User,1).active


def test_create_owner_then_demote_and_staff_server_permissions(app,client):
    """Verify create owner then demote and staff server permissions."""
    login(client)
    response=client.post('/manage/staff',data={'name':'Second Owner','email':'second@test.test','role':'owner','active':'1','password':'initial-pass-123'})
    assert response.status_code==302
    second=db.session.scalar(select(User).where(User.email=='second@test.test'))
    assert second.role=='owner'
    response=client.post('/manage/staff/1',data={'name':'Owner','email':'owner@test.test','role':'staff','active':'1'})
    assert response.status_code==302 and db.session.get(User,1).role=='staff'
    client.post('/login',data={'email':'owner@test.test','password':'test-password'})
    assert client.get('/manage/staff').status_code==403
    assert client.post('/manage/staff/2',data={'name':'X','email':'x@test.test','role':'owner','active':'1'}).status_code==403
    assert client.post('/manage/staff/2/reset-password',data={'password':'password-123'}).status_code==403
    assert client.post('/manage/staff/2/deactivate').status_code==403
    assert client.post('/orders/new',data={'supplier_id':1,'product_id':1,'destination_id':2,'quantity':1}).status_code==403
    assert client.post('/products/1/edit',data={'name':'Wrong'}).status_code==403
    assert client.post('/suppliers/new',data={'name':'Wrong'}).status_code==403
    assert client.get('/scan').status_code==200
    assert client.get('/stocktakes').status_code==200
