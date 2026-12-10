"""Stock reviews (stocktakes): count many products at many locations, review the differences, correct stock.

Flow: owner creates a sheet (Draft) -> the team counts and saves progress (In progress) -> submits (Awaiting review)
-> owner applies selected corrections, asks for a recount of some rows, then finishes (Completed); or cancels.
Creating, counting and submitting never change stock. `revision` = number of events, so a second tab can't
overwrite newer work.

Count-time policy (what an approved correction does):
  * Each row keeps a snapshot of the expected quantity (and the ledger position) taken when the sheet was created or
    the counting window started, and a second ledger position taken when the count was SAVED (the row's cutoff).
  * If nothing moved for that product/location between the snapshot and the cutoff, the count is unambiguous. The
    correction is the difference found at count time (counted - expected) and is ADDED to the current balance, so
    sales, deliveries or moves recorded after the count are kept. (Counted 8 of 10, then a sale of 1: approval
    leaves 7, not 8.)
  * If stock moved during the counting window, or another correction/adjustment hit the same place after the count,
    the row is ambiguous: it is marked "needs recount", the movements are shown, and it can't be corrected until it
    is recounted. Nothing is ever guessed.
"""
from datetime import date
from sqlalchemy import select, func
from ..extensions import db
from ..models import (CountSession, CountSessionLine, User, Product, Location, LocationProduct, StockBalance,
                      StockMovement, now)
from .common import DomainError, lock_store, scoped, whole
from .inventory import balance

MAX_ROWS = 500
CORRECTION_KINDS = ("adjustment", "count_session", "write_off", "opening", "document_reversal")
OPEN = ("counting", "submitted")
REASONS = ("Cause not known", "Miscounted before", "Sale not recorded", "Delivery not recorded",
           "Moved without recording", "Damaged or expired, not recorded", "Other")


def event(session, actor, action, detail='', **extra):
    """Append an audit entry (who, what, when) to the sheet's event log."""
    session.events = list(session.events or []) + [dict(actor=actor.name, action=action, detail=detail,
                                                        at=now().isoformat(timespec='seconds'), **extra)]


def accessible(session, actor):
    """Raise unless the user may see this sheet (owners: all; staff: unassigned or assigned to them)."""
    if session.store_id != actor.store_id or (actor.role != 'owner' and session.assignee_id not in (None, actor.id)):
        raise DomainError('Stock review not found or not assigned to you.')


def _last_move(store_id, product_id, location_id):
    """Find the latest stock movement relevant to this count row."""
    return db.session.scalar(select(func.max(StockMovement.id)).where(
        StockMovement.store_id == store_id, StockMovement.product_id == product_id,
        StockMovement.location_id == location_id)) or 0


def _snapshot(line):
    """Take (or retake) the expected quantity and ledger position for a row."""
    row = balance(line.store_id, line.product_id, line.location_id)
    line.expected_quantity = row.quantity if row else 0
    line.observed_version = row.version if row else 0
    line.baseline_movement_id = _last_move(line.store_id, line.product_id, line.location_id)


def _clear_count(line, status='open'):
    """Reset an observation while preserving its audit history."""
    line.counted_quantity = None
    line.counted_at = line.counted_by = line.count_version = line.count_movement_id = None
    line.skip_reason = ''
    line.row_status = status


def location_contents(store_id):
    """{location_id: {product ids assigned to it or with stock there}} for active products."""
    active = set(db.session.scalars(select(Product.id).where(Product.store_id == store_id, Product.archived.is_(False))))
    found = {}
    for pid, lid in db.session.execute(select(LocationProduct.product_id, LocationProduct.location_id).where(
            LocationProduct.store_id == store_id)):
        if pid in active:
            found.setdefault(lid, set()).add(pid)
    for pid, lid in db.session.execute(select(StockBalance.product_id, StockBalance.location_id).where(
            StockBalance.store_id == store_id, StockBalance.quantity > 0)):
        if pid in active:
            found.setdefault(lid, set()).add(pid)
    return found


def open_pairs(store_id, exclude=None):
    """{(product_id, location_id): session id} for rows on sheets that are still open."""
    q = select(CountSessionLine.product_id, CountSessionLine.location_id, CountSession.id).join(
        CountSession, CountSession.id == CountSessionLine.session_id).where(
        CountSession.store_id == store_id, CountSession.status.in_(OPEN))
    if exclude:
        q = q.where(CountSession.id != exclude)
    return {(p, l): s for p, l, s in db.session.execute(q)}


def plan_rows(store_id, product_ids, location_ids, scope='stocked'):
    """The product/location pairs a new sheet would contain."""
    if scope == 'all':
        return [(p, l) for p in product_ids for l in location_ids]
    contents = location_contents(store_id)
    return [(p, l) for p in product_ids for l in location_ids if p in contents.get(l, set())]


def create_session(actor, title, reason, product_ids, location_ids, assignee_id=None, blind=True, due_date=None, scope='all'):
    """Owner creates a count sheet. scope 'stocked' = products assigned to or stocked at the chosen locations;
    'all' = every chosen product at every chosen location (zero-stock positions included). Never changes stock."""
    try:
        actor = lock_store(actor, True)
        title, reason = (title or '').strip(), (reason or '').strip()
        if len(title) > 120 or len(reason) > 250:
            raise DomainError('Keep the title within 120 characters and the notes within 250.')
        if scope not in ('stocked', 'all'):
            raise DomainError('Choose what to count.')
        products = sorted(set(whole(i, 1) for i in product_ids))
        locations = sorted(set(whole(i, 1) for i in location_ids))
        if not products or not locations:
            raise DomainError('Select at least one location and one product.')
        for pid in products:
            scoped(Product, pid, actor.store_id, True)
        for lid in locations:
            scoped(Location, lid, actor.store_id, True)
        pairs = plan_rows(actor.store_id, products, locations, scope)
        if not pairs:
            raise DomainError('None of the selected products are assigned to or stocked at the selected locations. '
                              'Choose “Every selected product at every selected location” to count them anyway.')
        if len(pairs) > MAX_ROWS:
            raise DomainError(f'This selection makes {len(pairs)} count rows; one sheet holds up to {MAX_ROWS}. '
                              'Split it into smaller reviews (for example by location). Nothing was left out silently.')
        busy = open_pairs(actor.store_id)
        clash = [pair for pair in pairs if pair in busy]
        if clash:
            p, l = clash[0]
            raise DomainError(f'{db.session.get(Product, p).name} at {db.session.get(Location, l).code} is already on open '
                              f'review #{busy[(p, l)]}' + (f' (and {len(clash) - 1} more rows)' if len(clash) > 1 else '') +
                              '. Finish or cancel that review first, so two reviews never correct the same stock.')
        if assignee_id:
            user = scoped(User, whole(assignee_id, 1), actor.store_id)
            if not user.active:
                raise DomainError('Choose an active team member.')
            assignee_id = user.id
        else:
            assignee_id = None
        try:
            due = date.fromisoformat(due_date) if due_date else None
        except ValueError:
            raise DomainError('Enter a valid due date.') from None
        contents = location_contents(actor.store_id)
        chosen = {}
        for p, l in pairs:
            chosen.setdefault(l, set()).add(p)
        full = [l for l in locations if contents.get(l, set()) <= chosen.get(l, set())]
        session = CountSession(store_id=actor.store_id, title=title or 'Stock review', reason=reason, created_by=actor.id,
                               assignee_id=assignee_id, blind=blind, due_date=due, scope=scope, full_locations=full)
        db.session.add(session)
        db.session.flush()
        if not title:
            session.title = f'Stock review #{session.id}'
        for pid, lid in pairs:
            line = CountSessionLine(store_id=actor.store_id, session_id=session.id, product_id=pid, location_id=lid,
                                    expected_quantity=0, observed_version=0)
            _snapshot(line)
            db.session.add(line)
        event(session, actor, 'Requested', f'{len(pairs)} positions: {len(products)} products at {len(locations)} locations')
        db.session.commit()
        return session
    except Exception:
        db.session.rollback()
        raise


def record_counts(actor, ident, form, submit=False):
    """Save counts. Blank = not counted (never zero); 'Counted zero' sends 0. A row can be skipped with a reason.
    Submitting needs every row counted or skipped. The row's count cutoff is the moment its count is saved."""
    try:
        actor = lock_store(actor)
        session = scoped(CountSession, ident, actor.store_id)
        accessible(session, actor)
        if session.status != 'counting':
            raise DomainError('This sheet is no longer open for counting.')
        if whole(form.get('revision')) != len(session.events or []):
            raise DomainError('This count sheet changed in another tab. Reload before entering more counts.')
        if session.assignee_id is None and actor.role != 'owner':
            session.assignee_id = actor.id
        plan = []
        for line in session.lines:
            if line.row_status not in ('open', 'counted', 'skipped', 'recount'):
                continue
            value = str(form.get(f'count_{line.id}', '')).strip()
            note = str(form.get(f'note_{line.id}', line.note or '')).strip()
            skip = form.get(f'skip_{line.id}') == 'yes'
            skip_reason = str(form.get(f'skip_reason_{line.id}', '')).strip()
            if len(note) > 250 or len(skip_reason) > 250:
                raise DomainError('Keep each note within 250 characters.')
            counted = whole(value) if value else None
            if counted is None and skip and not skip_reason:
                raise DomainError('Say why a row is skipped (for example “Shelf blocked”).')
            plan.append((line, counted, note, skip and counted is None, skip_reason))
        missing = sum(1 for _, counted, _, skip, _ in plan if counted is None and not skip)
        if submit and missing:
            raise DomainError(f'{missing} row{"s have" if missing != 1 else " has"} no count. Enter a count, use “Counted zero” '
                              'when you found none, or mark the row skipped with a reason.')
        stamp = now()
        for line, counted, note, skip, skip_reason in plan:
            line.note = note
            if counted is not None:
                if counted != line.counted_quantity or line.row_status != 'counted':
                    row = balance(actor.store_id, line.product_id, line.location_id)
                    line.counted_quantity, line.row_status = counted, 'counted'
                    line.counted_at, line.counted_by = stamp, actor.id
                    line.count_version = row.version if row else 0
                    line.count_movement_id = _last_move(actor.store_id, line.product_id, line.location_id)
                    line.skip_reason = ''
            elif skip:
                _clear_count(line, 'skipped')
                line.skip_reason = skip_reason
            elif line.row_status in ('counted', 'skipped'):
                _clear_count(line, 'open')
        done = sum(1 for l in session.lines if l.row_status in ('counted', 'skipped', 'adjusted', 'matched', 'unchanged'))
        if submit:
            session.status, session.submitted_at = 'submitted', now()
        event(session, actor, 'Submitted for review' if submit else 'Progress saved', f'{done} of {len(session.lines)} positions counted or skipped')
        db.session.commit()
        return session
    except Exception:
        db.session.rollback()
        raise


def add_found_product(actor, ident, product_id, location_id, revision):
    """A counter found a product that isn't on the sheet: add a row for it (expected taken now, hidden if blind)."""
    try:
        actor = lock_store(actor)
        session = scoped(CountSession, ident, actor.store_id)
        accessible(session, actor)
        if session.status != 'counting':
            raise DomainError('This sheet is no longer open for counting.')
        if whole(revision) != len(session.events or []):
            raise DomainError('This count sheet changed in another tab. Reload first.')
        product = scoped(Product, whole(product_id, 1), actor.store_id, True)
        loc = scoped(Location, whole(location_id, 1), actor.store_id, True)
        if any(l.product_id == product.id and l.location_id == loc.id for l in session.lines):
            raise DomainError(f'{product.name} at {loc.code} is already on this sheet.')
        if len(session.lines) >= MAX_ROWS:
            raise DomainError(f'This sheet already has {MAX_ROWS} rows.')
        other = open_pairs(actor.store_id, exclude=session.id).get((product.id, loc.id))
        if other:
            raise DomainError(f'{product.name} at {loc.code} is on open review #{other}. Count it there.')
        line = CountSessionLine(store_id=actor.store_id, session_id=session.id, product_id=product.id, location_id=loc.id,
                                expected_quantity=0, observed_version=0)
        _snapshot(line)
        db.session.add(line)
        session.lines.append(line)
        if session.full_locations and loc.id in session.full_locations:
            pass  # still complete: the sheet now also covers the product that was found there
        event(session, actor, 'Unexpected product reported', f'{product.name} found at {loc.code}')
        db.session.commit()
        return line
    except Exception:
        db.session.rollback()
        raise


def movements_between(store_id, line, after_id, upto_id=None):
    """List ledger movements that happened during the counting window."""
    q = select(StockMovement).where(StockMovement.store_id == store_id, StockMovement.product_id == line.product_id,
                                    StockMovement.location_id == line.location_id, StockMovement.id > (after_id or 0))
    if upto_id is not None:
        q = q.where(StockMovement.id <= upto_id)
    return list(db.session.scalars(q.order_by(StockMovement.id)))


def row_state(line, product=None):
    """How a row stands for the reviewer: difference, value impact, and whether it can be corrected safely."""
    store_id = line.store_id
    product = product or db.session.get(Product, line.product_id)
    row = balance(store_id, line.product_id, line.location_id)
    current = row.quantity if row else 0
    diff = None if line.counted_quantity is None or line.row_status not in ('counted', 'adjusted', 'matched', 'unchanged') \
        else line.counted_quantity - line.expected_quantity
    during, after, reason = [], [], ''
    if line.row_status == 'counted':
        if line.count_movement_id is not None and line.baseline_movement_id is not None:
            during = movements_between(store_id, line, line.baseline_movement_id, line.count_movement_id)
            after = movements_between(store_id, line, line.count_movement_id)
        elif (row.version if row else 0) != line.count_version:  # older sheets: only versions are known
            reason = 'Stock changed after this row was counted and the exact timing is unknown.'
        if during:
            reason = f'Stock moved while counting ({len(during)} movement{"s" if len(during) != 1 else ""}), so the count may or may not include them.'
        elif any(m.kind in CORRECTION_KINDS for m in after):
            reason = 'Another correction was recorded here after this count.'
    value = diff * product.cost_cents if diff and product.cost_cents else None
    return dict(current=current, difference=diff, during=during, after=after, needs_recount=bool(reason) and diff is not None,
                ambiguity=reason, value=value, value_known=bool(product.cost_cents),
                result=None if diff is None else current + diff)


def review_action(actor, ident, action, reason='', revision=None, line_ids=None, leave_unchanged=False):
    """Owner decision on a sheet.
    recount  selected rows (default: every undecided row) are cleared and counted again; earlier observations are kept
    cancel   close an open sheet without changing stock (not possible once a correction was applied - finish instead)
    reject   same as cancel (older wording)
    finish   complete a submitted sheet: matches are recorded, remaining differences are left unchanged only when
             leave_unchanged is confirmed; completed sheets can't change again."""
    try:
        actor = lock_store(actor, True)
        session = scoped(CountSession, ident, actor.store_id)
        if whole(revision) != len(session.events or []):
            raise DomainError('The review changed. Reload before reviewing it.')
        reason = (reason or '').strip()
        if action in ('cancel', 'reject'):
            if session.status not in OPEN:
                raise DomainError('Only an open review can be cancelled.')
            if any(l.row_status == 'adjusted' for l in session.lines):
                raise DomainError('Corrections were already applied from this review. Finish it instead of cancelling.')
            if not reason or len(reason) > 250:
                raise DomainError('Enter a cancellation reason of 1–250 characters.')
            session.status, session.reviewed_by, session.reviewed_at = 'rejected', actor.id, now()
            event(session, actor, 'Cancelled', reason)
        elif action == 'recount':
            if session.status not in OPEN:
                raise DomainError('Only an open review can be recounted.')
            if not reason or len(reason) > 250:
                raise DomainError('Enter a recount reason of 1–250 characters.')
            chosen = {int(i) for i in line_ids} if line_ids else None
            rows = [l for l in session.lines if l.row_status in ('counted', 'skipped', 'open', 'recount')
                    and (chosen is None or l.id in chosen)]
            if not rows:
                raise DomainError('Choose at least one row to recount.')
            observations = [dict(line_id=l.id, product_id=l.product_id, location_id=l.location_id, count=l.counted_quantity,
                                 expected=l.expected_quantity, skipped=l.skip_reason or None,
                                 counted_at=l.counted_at.isoformat(timespec='seconds') if l.counted_at else None) for l in rows]
            for l in rows:
                _clear_count(l, 'recount')
                _snapshot(l)
            session.status, session.submitted_at = 'counting', None
            event(session, actor, 'Recount requested', f'{len(rows)} row{"s" if len(rows) != 1 else ""}: {reason}')
            event(session, actor, 'Previous observations', observations=observations)
        elif action == 'finish':
            if session.status != 'submitted':
                raise DomainError('Only a review awaiting approval can be finished.')
            _finish(session, actor, leave_unchanged, reason)
        else:
            raise DomainError('Unknown review action.')
        db.session.commit()
        return session
    except Exception:
        db.session.rollback()
        raise


def _finish(session, actor, leave_unchanged, reason=''):
    """Mark a review complete once every row is resolved."""
    stamp = now()
    left = [l for l in session.lines if l.row_status == 'counted' and l.counted_quantity != l.expected_quantity]
    if left and not leave_unchanged:
        raise DomainError(f'{len(left)} difference{"s are" if len(left) != 1 else " is"} not corrected yet. Apply them, '
                          'request a recount, or confirm leaving them unchanged.')
    for l in session.lines:
        if l.row_status == 'counted':
            l.row_status = 'matched' if l.counted_quantity == l.expected_quantity else 'unchanged'
            if l.row_status == 'unchanged':
                l.correction_reason = (reason or 'Left unchanged at review')[:250]
            l.decided_by, l.decided_at = actor.id, stamp
    session.status, session.reviewed_by, session.reviewed_at = 'approved', actor.id, stamp
    counts = {k: sum(l.row_status == k for l in session.lines) for k in ('adjusted', 'matched', 'unchanged', 'skipped')}
    event(session, actor, 'Completed', f"{counts['adjusted']} corrected, {counts['matched']} matched, "
                                       f"{counts['unchanged']} left unchanged, {counts['skipped']} skipped")


def approve_session(actor, op, payload):
    """Apply corrections inside inventory.execute() (one operation token = applied once, even on retry).
    payload: session_id, revision, optional line_ids + reasons {line id: reason} and finish flag.
    Without line_ids (older callers) every difference is corrected and the sheet is completed."""
    from .inventory import move
    session = scoped(CountSession, whole(payload['session_id'], 1), actor.store_id)
    if session.status != 'submitted':
        raise DomainError('Only a review awaiting approval can be corrected.')
    if whole(payload.get('revision')) != len(session.events or []):
        raise DomainError('The count sheet changed. Reload before approving.')
    legacy = payload.get('line_ids') is None
    if legacy and any(l.row_status in ('open', 'recount') for l in session.lines):
        raise DomainError('Every row needs a physical count.')
    wanted = {int(i) for i in payload.get('line_ids') or []}
    reasons = {str(k): str(v).strip()[:250] for k, v in (payload.get('reasons') or {}).items()}
    lines = [l for l in session.lines if (l.id in wanted if not legacy else
             l.row_status == 'counted' and l.counted_quantity != l.expected_quantity)]
    if not legacy and not lines:
        raise DomainError('Select at least one difference to correct.')
    plan = []
    for line in sorted(lines, key=lambda l: (l.product_id, l.location_id)):
        product = scoped(Product, line.product_id, actor.store_id, True)
        loc = scoped(Location, line.location_id, actor.store_id, True)
        if line.row_status != 'counted':
            raise DomainError(f'{product.name} at {loc.code} was already decided or isn’t counted.')
        state = row_state(line, product)
        if not state['difference']:
            raise DomainError(f'{product.name} at {loc.code} matches; there is nothing to correct.')
        if state['needs_recount']:
            raise DomainError(f'{product.name} at {loc.code} needs a recount before it can be corrected: {state["ambiguity"]}'
                              if not legacy else 'Stock changed after this sheet was requested. Request a recount before approving.')
        why = reasons.get(str(line.id)) or (line.note or session.reason or 'Stock review' if legacy else '')
        if not why:
            raise DomainError(f'Choose a reason for correcting {product.name} at {loc.code}. “Cause not known” is fine.')
        if state['current'] + state['difference'] < 0:
            raise DomainError(f'{product.name} at {loc.code}: later movements leave too little stock to apply this correction. Request a recount.')
        plan.append((line, product, state['difference'], why))
    stamp = now()
    for line, product, delta, why in plan:
        move(actor, op, product, line.location_id, delta, f'Stock review #{session.id}: {why}', 'count_session')
        line.row_status, line.adjusted_delta, line.adjustment_operation_id = 'adjusted', delta, op.id
        line.correction_reason, line.decided_by, line.decided_at = why, actor.id, stamp
    event(session, actor, 'Corrections applied', f'{len(plan)} position{"s" if len(plan) != 1 else ""} corrected (operation #{op.id})')
    if legacy or payload.get('finish'):
        _finish(session, actor, legacy or bool(payload.get('leave_unchanged')), payload.get('finish_reason', ''))
    return {'session_id': session.id, 'lines': len(plan), 'completed': session.status == 'approved'}


def start_counting(actor, ident, revision):
    """Refresh an untouched sheet's expected snapshot when the team actually starts counting (no stock changes)."""
    try:
        actor = lock_store(actor)
        session = scoped(CountSession, ident, actor.store_id)
        accessible(session, actor)
        if session.status != 'counting' or any(line.counted_quantity is not None for line in session.lines):
            raise DomainError('Only an untouched count sheet can start a new counting window. Ask the owner for a recount after submitting observations.')
        if whole(revision) != len(session.events or []):
            raise DomainError('The sheet changed. Reload before starting.')
        if session.assignee_id is None and actor.role != 'owner':
            session.assignee_id = actor.id
        for line in session.lines:
            _snapshot(line)
        event(session, actor, 'Counting window started', 'Expected baseline refreshed before physical counting; no stock changed')
        db.session.commit()
        return session
    except Exception:
        db.session.rollback()
        raise


# ---- History, "last counted" and reports ------------------------------------------------------------------------

def last_checks(store_id, product_id=None, location_id=None):
    """{(product_id, location_id): dict(counted_at, counted_by, count_session, reviewed_at, reviewed_by, review_session)}.
    Last counted = latest saved count on a sheet that wasn't cancelled. Last approved review = latest row a reviewer
    decided on a completed sheet. Opening pages or creating drafts never changes these."""
    q = select(CountSessionLine, CountSession).join(CountSession, CountSession.id == CountSessionLine.session_id).where(
        CountSession.store_id == store_id, CountSession.status != 'rejected', CountSessionLine.counted_at.is_not(None))
    if product_id:
        q = q.where(CountSessionLine.product_id == product_id)
    if location_id:
        q = q.where(CountSessionLine.location_id == location_id)
    out = {}
    for line, session in db.session.execute(q):
        key = (line.product_id, line.location_id)
        entry = out.setdefault(key, dict(counted_at=None, counted_by=None, count_session=None,
                                         reviewed_at=None, reviewed_by=None, review_session=None))
        if entry['counted_at'] is None or line.counted_at > entry['counted_at']:
            entry.update(counted_at=line.counted_at, counted_by=line.counted_by, count_session=session.id)
        if session.status == 'approved' and line.decided_at and line.row_status in ('adjusted', 'matched', 'unchanged') \
                and (entry['reviewed_at'] is None or line.decided_at > entry['reviewed_at']):
            entry.update(reviewed_at=line.decided_at, reviewed_by=line.decided_by, review_session=session.id)
    return out


def location_checks(store_id, today=None):
    """{location_id: dict(last_full, full_session, last_partial, partial_session, every, next_due, overdue)} from
    completed sheets. A sheet is 'full' for a location only if it covered every product assigned to or stocked there."""
    today = today or date.today()
    out = {}
    for loc in db.session.scalars(select(Location).where(Location.store_id == store_id)):
        out[loc.id] = dict(last_full=None, full_session=None, last_partial=None, partial_session=None,
                           every=loc.count_every_days, next_due=None, overdue=False)
    for session in db.session.scalars(select(CountSession).where(CountSession.store_id == store_id,
                                                                 CountSession.status == 'approved')):
        full = set(session.full_locations or [])
        for lid in {l.location_id for l in session.lines}:
            entry = out.get(lid)
            if entry is None:
                continue
            kind = 'full' if lid in full else 'partial'
            if entry[f'last_{kind}'] is None or session.reviewed_at > entry[f'last_{kind}']:
                entry[f'last_{kind}'], entry[f'{kind}_session'] = session.reviewed_at, session.id
    from datetime import timedelta
    for entry in out.values():
        if entry['every']:
            entry['next_due'] = (entry['last_full'].date() + timedelta(days=entry['every'])) if entry['last_full'] else today
            entry['overdue'] = entry['next_due'] < today or entry['last_full'] is None
    return out


def summary(session):
    """Report figures that never add up different units: positions, matches, differences, and shortage and surplus
    value kept apart. Match rate only over counted positions."""
    products = {p.id: p for p in db.session.scalars(select(Product).where(Product.store_id == session.store_id))}
    counted = [l for l in session.lines if l.counted_quantity is not None and l.row_status not in ('open', 'recount', 'skipped')]
    diffs = [l for l in counted if l.counted_quantity != l.expected_quantity]
    short = sum((l.counted_quantity - l.expected_quantity) * products[l.product_id].cost_cents
                for l in diffs if l.counted_quantity < l.expected_quantity and products[l.product_id].cost_cents)
    over = sum((l.counted_quantity - l.expected_quantity) * products[l.product_id].cost_cents
               for l in diffs if l.counted_quantity > l.expected_quantity and products[l.product_id].cost_cents)
    return dict(positions=len(session.lines), counted=len(counted), skipped=sum(l.row_status == 'skipped' for l in session.lines),
                open=sum(l.row_status in ('open', 'recount') for l in session.lines), matched=len(counted) - len(diffs),
                differences=len(diffs), adjusted=sum(l.row_status == 'adjusted' for l in session.lines),
                unchanged=sum(l.row_status == 'unchanged' for l in session.lines),
                shortage_cents=short, surplus_cents=over,
                value_unknown=sum(1 for l in diffs if not products[l.product_id].cost_cents),
                match_text=f'{len(counted) - len(diffs)} of {len(counted)} counted positions matched exactly' if counted else 'No positions counted yet')
