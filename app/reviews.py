"""Stock review pages: active reviews, history & reports, new review; counting, difference review and reports."""
import json
from datetime import date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, make_response
from flask_login import login_required, current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from .extensions import db
from .models import CountSession, Product, Location, User, Store
from .routes import owner_required, rows, find, fail, csv_response
from .services.common import DomainError, whole
from .services.inventory import execute, quantity
from .services.stocktakes import (create_session, record_counts, review_action, accessible, start_counting, add_found_product,
                                  row_state, summary, location_checks, location_contents, open_pairs, MAX_ROWS, REASONS)

reviews = Blueprint('reviews', __name__)
VIEWS = {'differences': 'Differences only', 'matches': 'Matches', 'skipped': 'Skipped', 'recount': 'Needs recount', 'all': 'All rows'}


def _store():
    """Return the store owned by the current signed-in user."""
    return db.session.get(Store, current_user.store_id)


def _visible_sessions():
    """Return stock reviews the current user is allowed to see."""
    query = select(CountSession).where(CountSession.store_id == current_user.store_id)
    if current_user.role != 'owner':
        query = query.where((CountSession.assignee_id.is_(None)) | (CountSession.assignee_id == current_user.id))
    return db.session.scalars(query.order_by(CountSession.id.desc())).all()


def _today():
    """Return today in the store’s configured time zone."""
    return datetime.now(ZoneInfo(_store().timezone)).date()


def _history_filters(sessions, users):
    """Apply the requested filters to stock review history."""
    f = dict(q=request.args.get('q', '').strip()[:80], start=request.args.get('start', ''), end=request.args.get('end', ''),
             location=request.args.get('location', type=int), person=request.args.get('person', type=int),
             status=request.args.get('status', ''), discrepancies=request.args.get('discrepancies') == '1')
    out = []
    for s in sessions:
        if s.status not in ('approved', 'rejected'):
            continue
        when = (s.reviewed_at or s.created_at).date()
        if f['q'] and f['q'].lower().lstrip('#') not in f'{s.id} {s.title}'.lower():
            continue
        try:
            if f['start'] and when < date.fromisoformat(f['start']):
                continue
            if f['end'] and when > date.fromisoformat(f['end']):
                continue
        except ValueError:
            pass
        if f['location'] and f['location'] not in {l.location_id for l in s.lines}:
            continue
        if f['person'] and f['person'] not in {s.assignee_id, s.reviewed_by, s.created_by} | {l.counted_by for l in s.lines}:
            continue
        if f['status'] == 'completed' and s.status != 'approved' or f['status'] == 'cancelled' and s.status != 'rejected':
            continue
        if f['discrepancies'] and not summary(s)['differences']:
            continue
        out.append(s)
    return out, f


@reviews.get('/stocktakes')
@login_required
def list_reviews():
    """Stock reviews: Active reviews, History & reports, New review (owners)."""
    owner = current_user.role == 'owner'
    sessions = _visible_sessions()
    users = {u.id: u for u in rows(User, False)}
    active = [s for s in sessions if s.status in ('counting', 'submitted')]
    today = _today()
    checks = location_checks(current_user.store_id, today)
    scheduled = any(c['every'] for c in checks.values())
    overdue_sheets = [s for s in active if s.due_date and s.due_date < today]
    overdue_places = [lid for lid, c in checks.items() if c['overdue']] if owner else []
    tab = request.args.get('tab') or ('active' if active else 'history' if any(s.status in ('approved', 'rejected') for s in sessions) or not owner else 'new')
    if tab == 'new' and not owner:
        tab = 'active'
    history, filters = _history_filters(sessions, users) if tab == 'history' else ([], {})
    data = dict(tab=tab, sessions=sessions, active=active, history=history, filters=filters, users=users,
                summaries=dict(in_progress=sum(s.status == 'counting' for s in active), awaiting=sum(s.status == 'submitted' for s in active),
                               overdue=len(overdue_sheets) + len(overdue_places),
                               show_overdue=scheduled or any(s.due_date for s in active)),
                stats={s.id: summary(s) for s in (active + history)}, checks=checks, today=today,
                locations=rows(Location), all_locations={l.id: l for l in rows(Location, False)})
    if tab == 'new':
        products = rows(Product)
        contents = location_contents(current_user.store_id)
        data.update(products=products, categories=sorted({p.category for p in products}),
                    plan_json=json.dumps(dict(contents={str(k): sorted(v) for k, v in contents.items()},
                                              busy=[[p, l] for (p, l) in open_pairs(current_user.store_id)], max=MAX_ROWS)),
                    product_totals={p.id: quantity(current_user.store_id, p.id) for p in products})
    return render_template('stocktakes.html', **data)


@reviews.post('/stocktakes/new')
@owner_required
def new_review():
    """Owner: create a count sheet from the selected products and locations. Never changes stock."""
    try:
        session = create_session(current_user, request.form.get('title', ''), request.form.get('reason', ''),
                                 request.form.getlist('product_ids'), request.form.getlist('location_ids'),
                                 request.form.get('assignee_id'), request.form.get('show_expected') != 'yes',
                                 request.form.get('due_date'), request.form.get('scope', 'stocked'))
        flash(f'Review #{session.id} created with {len(session.lines)} positions to count. Stock doesn’t change until corrections are approved.', 'success')
        return redirect(url_for('reviews.detail', ident=session.id))
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return redirect(url_for('reviews.list_reviews', tab='new'))


@reviews.post('/stocktakes/schedule')
@owner_required
def schedule():
    """Owner: optional review frequency for a location (blank clears it)."""
    try:
        loc = find(Location, whole(request.form.get('location_id'), 1))
        value = request.form.get('every_days', '').strip()
        loc.count_every_days = whole(value, 1, 366) if value else None
        db.session.commit()
        flash(f'{loc.code}: ' + (f'review every {loc.count_every_days} days.' if loc.count_every_days else 'no review schedule.'), 'success')
    except DomainError as exc:
        fail(exc)
    return redirect(url_for('reviews.list_reviews', tab='history', schedules=1))


@reviews.route('/stocktakes/<int:ident>', methods=['GET', 'POST'])
@login_required
def detail(ident):
    """Counting screen (open sheets), difference review (owner, awaiting review) and report (finished sheets)."""
    session = find(CountSession, ident)
    try:
        accessible(session, current_user)
    except DomainError:
        abort(404)
    owner = current_user.role == 'owner'
    if request.method == 'POST':
        action = request.form.get('action')
        revision = request.form.get('revision')
        try:
            if action == 'start':
                start_counting(current_user, ident, revision)
                message = 'Counting started from current stock. No stock changed.'
            elif action in ('save', 'submit'):
                record_counts(current_user, ident, request.form, submit=action == 'submit')
                message = 'Submitted for review. Stock doesn’t change until the owner approves corrections.' if action == 'submit' else 'Progress saved.'
            elif action == 'found':
                add_found_product(current_user, ident, request.form.get('found_product_id'), request.form.get('found_location_id'), revision)
                message = 'Row added for the product you found.'
            elif action in ('recount', 'reject', 'cancel', 'finish'):
                if not owner:
                    abort(403)
                review_action(current_user, ident, action, request.form.get('review_reason', ''), revision,
                              request.form.getlist('line_ids') or None, request.form.get('leave_unchanged') == 'yes')
                message = {'recount': 'Recount requested. Earlier observations are kept in the activity record.',
                           'finish': 'Review completed.'}.get(action, 'Review cancelled. No stock changed.')
            elif action == 'approve':
                if not owner:
                    abort(403)
                ids = request.form.getlist('line_ids')
                payload = {'session_id': ident, 'revision': revision}
                if ids or request.form.get('confirmed') != 'yes':
                    payload.update(line_ids=sorted(int(i) for i in ids if str(i).isdigit()),
                                   reasons={i: (request.form.get(f'reason_{i}', '') + (' – ' + request.form.get(f'reason_note_{i}', '').strip()
                                            if request.form.get(f'reason_note_{i}', '').strip() else '')).strip(' –') for i in ids})
                result = execute(current_user, 'count_session', payload, request.form.get('token'))
                message = 'Already applied; no duplicate correction.' if result.get('duplicate') else \
                    f'{result["lines"]} correction{"s" if result["lines"] != 1 else ""} applied (linked to operation #{result["operation_id"]}).'
            else:
                raise DomainError('Choose a count or review action.')
            flash(message, 'success')
            return redirect(url_for('reviews.detail', ident=ident, view=request.args.get('view')))
        except (DomainError, IntegrityError, OperationalError) as exc:
            fail(exc)
    products = {p.id: p for p in rows(Product, False)}
    locations = {l.id: l for l in rows(Location, False)}
    show_expected = owner or not session.blind
    state = {l.id: row_state(l, products[l.product_id]) for l in session.lines} if show_expected else {}
    view = request.args.get('view', 'differences' if session.status == 'submitted' else 'all')
    view = view if view in VIEWS else 'all'

    def keep(line):
        """Check whether this review matches the selected history filters."""
        st = state.get(line.id, {})
        if view == 'differences':
            return bool(st.get('difference'))
        if view == 'matches':
            return st.get('difference') == 0
        if view == 'skipped':
            return line.row_status == 'skipped'
        if view == 'recount':
            return st.get('needs_recount') or line.row_status == 'recount'
        return True
    shown = [l for l in session.lines if keep(l)] if session.status != 'counting' and show_expected else list(session.lines)
    shown.sort(key=lambda l: (locations[l.location_id].code, products[l.product_id].name))
    users = {u.id: u for u in rows(User, False)}
    return render_template('stocktake_detail.html', sheet=session, products=products, locations=locations, state=state, shown=shown,
                           view=view, views=VIEWS, show_expected=show_expected, users=users, stats=summary(session) if show_expected else None,
                           reasons=REASONS, zone=_store().timezone, token=request.form.get('token') or uuid4().hex,
                           untouched=all(l.counted_quantity is None and l.row_status == 'open' for l in session.lines),
                           stale=show_expected and session.status == 'counting' and any(state[l.id]['current'] != l.expected_quantity for l in session.lines),
                           sheet_locations=sorted({l.location_id for l in session.lines}, key=lambda i: locations[i].code),
                           all_products=rows(Product) if session.status == 'counting' else [])


def _report_rows(session, products, locations, users, zone, show_expected):
    """Build export rows from saved review observations and approvals."""
    def local(value):
        """Format a stored UTC timestamp in the store’s local time."""
        return value.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(zone)).strftime('%Y-%m-%d %H:%M %Z') if value else ''
    out = []
    for l in sorted(session.lines, key=lambda l: (locations[l.location_id].code, products[l.product_id].name)):
        p, loc = products[l.product_id], locations[l.location_id]
        counted = '' if l.counted_quantity is None or l.row_status in ('open', 'recount') else l.counted_quantity
        row = [loc.code, p.name, p.sku, p.unit]
        if show_expected:
            diff = '' if counted == '' else counted - l.expected_quantity
            row += [l.expected_quantity, counted, diff]
        else:
            row += [counted]
        row += [{'open': 'Not counted', 'recount': 'Recount requested', 'counted': 'Counted', 'skipped': 'Skipped',
                 'adjusted': 'Corrected', 'matched': 'Matched', 'unchanged': 'Difference left unchanged'}[l.row_status],
                local(l.counted_at), users[l.counted_by].name if l.counted_by in users else '', l.note, l.skip_reason]
        if show_expected:
            value = (counted - l.expected_quantity) * p.cost_cents if counted != '' and p.cost_cents else None
            row += ['' if l.adjusted_delta is None else l.adjusted_delta, l.correction_reason,
                    f'#{l.adjustment_operation_id}' if l.adjustment_operation_id else '',
                    f'{p.cost_cents / 100:.2f}' if p.cost_cents else 'Cost unavailable',
                    '' if counted == '' or counted == l.expected_quantity else (f'{value / 100:.2f}' if value is not None else 'Value unavailable'),
                    local(l.decided_at), users[l.decided_by].name if l.decided_by in users else '']
        out.append(row)
    return out


def _report_context(ident):
    """Gather the scoped records needed to render a review report."""
    session = find(CountSession, ident)
    try:
        accessible(session, current_user)
    except DomainError:
        abort(404)
    show_expected = current_user.role == 'owner' or not session.blind
    store = _store()
    products = {p.id: p for p in rows(Product, False)}
    locations = {l.id: l for l in rows(Location, False)}
    users = {u.id: u for u in rows(User, False)}
    return session, show_expected, store, products, locations, users


def _notes(session, store, show_expected, users, locations):
    """Describe the review status and limitations shown in exports."""
    def local(value):
        """Format a stored UTC timestamp in the store’s local time."""
        return value.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M %Z') if value else 'not yet'
    lines = [f'{store.name} · Stock review #{session.id}: {session.title} · Status: {session.display_status}']
    if session.status != 'approved':
        lines.append('Draft—inventory corrections not finalized.' if session.status != 'rejected' else 'Cancelled: no corrections from this review.')
    lines.append('Locations: ' + ', '.join(sorted({locations[l.location_id].code for l in session.lines})) +
                 f' · Scope: {"products assigned to or stocked at these locations" if session.scope == "stocked" else "every selected product at every selected location" if session.scope == "all" else "selected products and locations"}')
    lines.append(f'Created {local(session.created_at)} by {users[session.created_by].name if session.created_by in users else "?"} · '
                 f'Submitted {local(session.submitted_at)} · Reviewed {local(session.reviewed_at)}'
                 + (f' by {users[session.reviewed_by].name}' if session.reviewed_by in users else ''))
    if show_expected:
        s = summary(session)
        lines.append(f'{s["counted"]} of {s["positions"]} positions counted, {s["skipped"]} skipped, {s["open"]} not counted. '
                     f'{s["match_text"]} (positions not counted are left out of this figure).')
        lines.append(f'Shortage value {s["shortage_cents"] / 100:.2f}; surplus value {s["surplus_cents"] / 100:.2f} (at recorded cost, kept separate)'
                     + (f'; {s["value_unknown"]} difference(s) have no recorded cost' if s['value_unknown'] else '') + '.')
    else:
        lines.append('Blind count: expected quantities are not included.')
    return lines


@reviews.get('/stocktakes/<int:ident>/export.csv')
@login_required
def export(ident):
    """Review report as CSV (blind counters get the count sheet without expected quantities)."""
    session, show_expected, store, products, locations, users = _report_context(ident)
    columns = ['Location', 'Product', 'SKU', 'Unit'] + (['Expected at count time', 'Counted', 'Difference'] if show_expected else ['Counted']) + \
        ['Row status', 'Counted at', 'Counted by', 'Note', 'Skip reason']
    if show_expected:
        columns += ['Approved adjustment', 'Correction reason', 'Adjustment operation', 'Unit cost', 'Estimated value impact', 'Decided at', 'Reviewed by']
    return csv_response(f'stock-review-{ident}', columns, _report_rows(session, products, locations, users, store.timezone, show_expected),
                        notes=_notes(session, store, show_expected, users, locations))


@reviews.get('/stocktakes/<int:ident>/report.pdf')
@login_required
def report_pdf(ident):
    """Printable review report (PDF)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape
    import io
    session, show_expected, store, products, locations, users = _report_context(ident)
    styles = getSampleStyleSheet()
    body = ParagraphStyle('b', parent=styles['BodyText'], fontSize=8.5, leading=11)
    title = ParagraphStyle('t', parent=styles['Title'], alignment=0, fontSize=18, textColor=colors.HexColor('#1e4d37'))
    story = [Paragraph(escape(('DRAFT — ' if session.status != 'approved' else '') + f'Stock review #{session.id}: {session.title}'), title)]
    story += [Paragraph(escape(n), body) for n in _notes(session, store, show_expected, users, locations)] + [Spacer(1, 10)]
    data = _report_rows(session, products, locations, users, store.timezone, show_expected)
    if show_expected:
        head = ['Location', 'Product', 'Unit', 'Expected', 'Counted', 'Diff.', 'Status', 'Counted', 'Adjust.', 'Reason', 'Value']
        table = [[r[0], Paragraph(escape(r[1]), body), r[3], r[4], r[5], r[6], r[7], r[8][:16], r[12], Paragraph(escape(r[13] or r[11] or ''), body), r[16]] for r in data]
        widths = [50, 130, 45, 48, 45, 38, 90, 80, 42, 140, 62]
    else:
        head = ['Location', 'Product', 'Unit', 'Counted', 'Status', 'Note']
        table = [[r[0], Paragraph(escape(r[1]), body), r[3], r[4], r[5], Paragraph(escape(r[8] or r[9] or ''), body)] for r in data]
        widths = [60, 200, 60, 60, 110, 230]
    t = Table([head] + table, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8ece4')), ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                           ('FONTSIZE', (0, 0), (-1, -1), 8), ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#dce3d4')),
                           ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
    story.append(t)
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=landscape(letter), leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30,
                      title=f'Stock review {session.id}').build(story)
    response = make_response(out.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename=stock-review-{ident}.pdf'
    return response

