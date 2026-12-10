"""Store-scoped team accounts and owner-only account controls."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, logout_user
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import generate_password_hash
from .extensions import db
from .models import User
from .services.common import DomainError, lock_store, scoped

team = Blueprint('team', __name__)


def _person(ident):
    """Find a team member in this store or return 404."""
    person = db.session.scalar(select(User).where(User.id == ident, User.store_id == current_user.store_id))
    if person is None:
        abort(404)
    return person


def _people():
    """List this store’s people in name order."""
    return list(db.session.scalars(select(User).where(User.store_id == current_user.store_id)
                                   .order_by(func.lower(User.name), User.id)))


def _last_owner(person, new_role, new_active):
    """Reject a change that would leave the store without an active owner."""
    if person.role == 'owner' and person.active and (new_role != 'owner' or not new_active):
        others = db.session.scalar(select(func.count(User.id)).where(
            User.store_id == current_user.store_id, User.role == 'owner', User.active.is_(True), User.id != person.id))
        if not others:
            raise DomainError('Keep at least one active Owner for this store. Add or activate another Owner first.')


def _clean(form, creating=False):
    """Normalize the lookup input before searching."""
    name = form.get('name', '').strip()
    email = form.get('email', '').strip().lower()
    role = form.get('role', '')
    if not name or len(name) > 100:
        raise DomainError('Enter a name of 1–100 characters.')
    if not email or len(email) > 150 or '@' not in email or email.startswith('@') or email.endswith('@'):
        raise DomainError('Enter a valid email address.')
    if role not in ('owner', 'staff'):
        raise DomainError('Choose Owner or Staff.')
    active = form.get('active') == '1'
    if creating and not active:
        raise DomainError('Create the account as active; deactivate it later if needed.')
    return name, email, role, active


def _page(person=None, status=200):
    """Render the team list or editor with its current state."""
    return render_template('team.html', people=_people(), person=person,
                           adding=(request.args.get('add') == '1' or request.method == 'POST') and person is None), status


def manage_team(ident=None):
    """Called by the legacy /manage/staff routes after owner authorization."""
    person = _person(ident) if ident is not None else None
    if request.method == 'GET':
        return _page(person)
    try:
        lock_store(current_user, owner=True)
        person = _person(ident) if ident is not None else None
        name, email, role, active = _clean(request.form, person is None)
        if person:
            _last_owner(person, role, active)
            person.name, person.email, person.role, person.active = name, email, role, active
            message = f'Saved changes to {name}.'
        else:
            password = request.form.get('password', '')
            if not 10 <= len(password) <= 128:
                raise DomainError('Set an initial password of 10–128 characters.')
            person = User(store_id=current_user.store_id, name=name, email=email, role=role,
                          active=True, password_hash=generate_password_hash(password))
            db.session.add(person)
            message = f'Added {name}.'
        db.session.commit()
        flash(message, 'success')
        if person.id == current_user.id and (person.role != 'owner' or not person.active):
            logout_user()
            return redirect(url_for('auth.login_view'))
        return redirect(url_for('catalog.manage', entity='staff', saved=person.id))
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        flash('That email is already in use.' if isinstance(exc, IntegrityError) else str(exc), 'danger')
        return _page(_person(ident) if ident is not None else None, 422)


@team.post('/manage/staff/<int:ident>/reset-password')
def reset_password(ident):
    """Set a new password for a member of this store’s team."""
    if not current_user.is_authenticated:
        return redirect(url_for('auth.login_view'))
    if current_user.role != 'owner':
        abort(403)
    person = _person(ident)
    password = request.form.get('password', '')
    if not 10 <= len(password) <= 128:
        flash('Use a password of 10–128 characters.', 'danger')
        return redirect(url_for('catalog.manage', entity='staff', ident=ident))
    try:
        lock_store(current_user, owner=True)
        person = _person(ident)
        person.password_hash = generate_password_hash(password)
        db.session.commit()
        flash(f'Password reset for {person.name}. Give the new password to them securely.', 'success')
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        flash(str(exc), 'danger')
    return redirect(url_for('catalog.manage', entity='staff', ident=ident))


@team.post('/manage/staff/<int:ident>/deactivate')
def deactivate(ident):
    """Disable a team account while retaining its past work."""
    if not current_user.is_authenticated:
        return redirect(url_for('auth.login_view'))
    if current_user.role != 'owner':
        abort(403)
    try:
        lock_store(current_user, owner=True)
        person = _person(ident)
        _last_owner(person, person.role, False)
        person.active = False
        db.session.commit()
        flash(f'Deactivated {person.name}. They can no longer sign in.', 'success')
        if person.id == current_user.id:
            logout_user()
            return redirect(url_for('auth.login_view'))
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        flash(str(exc), 'danger')
    return redirect(url_for('catalog.manage', entity='staff', ident=ident))
