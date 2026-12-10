"""Stock reviews: scope -> count -> review differences -> approve corrections -> report (the verification table)."""
import csv
import io
from uuid import uuid4
import pytest
from pypdf import PdfReader
from sqlalchemy import select
from werkzeug.datastructures import MultiDict
from app.extensions import db
from app.models import Location, LocationProduct, Product, StockMovement, User
from app.services.common import DomainError
from app.services.inventory import execute, quantity, reconciliation
from app.services.stocktakes import (create_session, record_counts, review_action, add_found_product, last_checks,
                                     location_checks, row_state)

A02, B04 = 1, 2


def token():
    """Generate a unique idempotency token for this test."""
    return uuid4().hex


def staff():
    """Return or create a staff account for this test."""
    return db.session.get(User, 2)


def form(sheet, **values):
    """Build the current stock-review form for this test."""
    data = {'revision': str(len(sheet.events))}
    for line in sheet.lines:
        key = (line.product_id, line.location_id)
        if key in values.get('counts', {}):
            data[f'count_{line.id}'] = str(values['counts'][key])
    for (p, l), why in values.get('skip', {}).items():
        line = next(x for x in sheet.lines if (x.product_id, x.location_id) == (p, l))
        data[f'skip_{line.id}'], data[f'skip_reason_{line.id}'] = 'yes', why
    return MultiDict(data)


def line(sheet, p=1, l=A02):
    """Find a stock-review line for the selected product and place."""
    return next(x for x in sheet.lines if (x.product_id, x.location_id) == (p, l))


def corrections():
    """Collect recorded stock corrections for this review."""
    return db.session.scalars(select(StockMovement).where(StockMovement.kind == 'count_session')).all()


def approve(owner, sheet, lines, reason='Cause not known', key=None, **extra):
    """Approve the selected review lines in the test."""
    payload = {'session_id': sheet.id, 'revision': str(len(sheet.events)), 'line_ids': [x.id for x in lines],
               'reasons': {str(x.id): reason for x in lines}}
    payload.update(extra)
    return execute(owner, 'count_session', payload, key or token())


@pytest.fixture
def ten(app, owner):
    """Oat milk: 10 at A-02 (3 + 7 received), 5 at B-04."""
    execute(owner, 'receipt', dict(product_id=1, location_id=A02, quantity=7, reason='Setup'), token())
    return db.session.get(Product, 1)


def test_create_count_resume_and_explicit_zero_never_change_stock(app, owner, ten):
    """Verify create count resume and explicit zero never change stock."""
    sheet = create_session(owner, '', '', [1], [A02, B04], 2, True, None, 'stocked')
    assert sheet.title == f'Stock review #{sheet.id}' and len(sheet.lines) == 2 and sheet.display_status == 'Draft'
    assert (quantity(1, 1, A02), quantity(1, 1, B04)) == (10, 5)
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}))  # B-04 left blank
    assert line(sheet).counted_quantity == 8 and line(sheet, l=B04).counted_quantity is None   # blank = not counted
    assert line(sheet, l=B04).row_status == 'open' and sheet.progress == (1, 2) and sheet.display_status == 'In progress'
    with pytest.raises(DomainError, match='1 row has no count'):
        record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}), submit=True)
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8, (1, B04): 0}), submit=True)  # "Counted zero"
    assert line(sheet, l=B04).counted_quantity == 0 and line(sheet, l=B04).row_status == 'counted'
    assert sheet.display_status == 'Awaiting review' and (quantity(1, 1, A02), quantity(1, 1, B04)) == (10, 5)


def test_scope_overlap_and_row_limit_are_explained(app, owner, ten):
    """Verify scope overlap and row limit are explained."""
    extra = Product(store_id=1, supplier_id=1, sku='ZERO', name='Never stocked')
    db.session.add(extra); db.session.commit()
    with pytest.raises(DomainError, match='None of the selected products'):
        create_session(owner, 'x', '', [extra.id], [A02], scope='stocked')
    db.session.add(LocationProduct(store_id=1, product_id=extra.id, location_id=A02)); db.session.commit()
    sheet = create_session(owner, 'x', '', [1, extra.id], [A02, B04], scope='stocked')
    assert {(x.product_id, x.location_id) for x in sheet.lines} == {(1, A02), (1, B04), (extra.id, A02)}  # assigned zero-stock kept
    assert sheet.full_locations == [A02, B04]
    with pytest.raises(DomainError, match='already on open review'):
        create_session(owner, 'again', '', [1], [A02], scope='all')
    many = [Product(store_id=1, supplier_id=1, sku=f'BULK{i}', name=f'Bulk {i}') for i in range(251)]
    db.session.add_all(many); db.session.commit()
    with pytest.raises(DomainError, match='makes 502 count rows; one sheet holds up to 500'):
        create_session(owner, 'big', '', [p.id for p in many], [A02, B04], scope='all')


def test_blind_count_hides_expected_and_totals_from_staff(app, owner, client, ten):
    """Verify blind count hides expected and totals from staff."""
    sheet = create_session(owner, 'Blind', '', [1], [A02], 2, True, None, 'stocked')
    client.post('/login', data={'email': 'staff@test.test', 'password': 'test-password'})
    page = client.get(f'/stocktakes/{sheet.id}').get_data(as_text=True)
    assert 'Oat milk' in page and 'Expected' not in page and '10 cartons' not in page and 'value="10"' not in page
    assert 'across store' not in client.get('/stocktakes').get_data(as_text=True)
    text = client.get(f'/stocktakes/{sheet.id}/export.csv').get_data(as_text=True)
    assert 'Expected' not in text and 'Blind count' in text
    assert client.get('/stocktakes?tab=new').status_code == 200 and b'Create count sheet' not in client.get('/stocktakes?tab=new').data
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}), submit=True)
    assert client.post(f'/stocktakes/{sheet.id}', data={'action': 'approve', 'line_ids': line(sheet).id,
                                                         'revision': len(sheet.events), 'token': token()}).status_code == 403
    with pytest.raises(DomainError):
        approve(staff(), sheet, [line(sheet)])
    assert quantity(1, 1, A02) == 10 and not corrections()


def test_approve_ten_counted_eight_once_then_retry_is_safe(app, owner, ten):
    """Verify approve ten counted eight once then retry is safe."""
    sheet = create_session(owner, 'Shelf', '', [1], [A02], scope='stocked')
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}), submit=True)
    key = token()
    approve(owner, sheet, [line(sheet)], 'Miscounted before', key=key)
    assert quantity(1, 1, A02) == 8 and [m.delta for m in corrections()] == [-2]
    assert line(sheet).row_status == 'adjusted' and line(sheet).adjustment_operation_id and line(sheet).decided_by == owner.id
    # Same request again (double click / retry) and a fresh request: never a second correction.
    assert execute(owner, 'count_session', {'session_id': sheet.id, 'revision': str(len(sheet.events) - 1),
                   'line_ids': [line(sheet).id], 'reasons': {str(line(sheet).id): 'Miscounted before'}}, key)['duplicate']
    with pytest.raises(DomainError):
        approve(owner, sheet, [line(sheet)])
    assert [m.delta for m in corrections()] == [-2] and reconciliation(1) == []
    review_action(owner, sheet.id, 'finish', '', str(len(sheet.events)))
    assert sheet.display_status == 'Completed'
    with pytest.raises(DomainError):
        review_action(owner, sheet.id, 'recount', 'again', str(len(sheet.events)))  # completed reviews are final


def test_sale_after_count_is_preserved(app, owner, ten):
    """Verify sale after count is preserved."""
    sheet = create_session(owner, 'Shelf', '', [1], [A02], scope='stocked')
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}), submit=True)
    execute(owner, 'sale', dict(product_id=1, location_id=A02, quantity=1), token())
    state = row_state(line(sheet))
    assert (state['difference'], state['current'], state['result'], state['needs_recount']) == (-2, 9, 7, False)
    approve(owner, sheet, [line(sheet)])
    assert quantity(1, 1, A02) == 7  # 8 counted, then 1 sold: not reset to 8


def test_movement_while_counting_or_later_correction_needs_recount(app, owner, ten):
    """Verify movement while counting or later correction needs recount."""
    sheet = create_session(owner, 'Shelf', '', [1], [A02], scope='stocked')
    execute(owner, 'sale', dict(product_id=1, location_id=A02, quantity=1), token())  # before the count was saved
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}), submit=True)
    state = row_state(line(sheet))
    assert state['needs_recount'] and len(state['during']) == 1 and state['during'][0].kind == 'sale'
    with pytest.raises(DomainError, match='needs a recount'):
        approve(owner, sheet, [line(sheet)])
    assert quantity(1, 1, A02) == 9 and not corrections()


def test_skip_needs_reason_and_finish_requires_decisions(app, owner, ten):
    """Verify skip needs reason and finish requires decisions."""
    sheet = create_session(owner, 'Both', '', [1], [A02, B04], scope='stocked')
    with pytest.raises(DomainError, match='Say why'):
        record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}, skip={(1, B04): ''}), submit=True)
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}, skip={(1, B04): 'Shelf blocked by delivery'}), submit=True)
    assert line(sheet, l=B04).row_status == 'skipped'
    with pytest.raises(DomainError, match='not corrected yet'):
        review_action(owner, sheet.id, 'finish', '', str(len(sheet.events)))
    review_action(owner, sheet.id, 'finish', 'Will recheck next week', str(len(sheet.events)), leave_unchanged=True)
    assert line(sheet).row_status == 'unchanged' and quantity(1, 1, A02) == 10 and not corrections()


def test_recount_keeps_original_submission(app, owner, ten):
    """Verify recount keeps original submission."""
    sheet = create_session(owner, 'Shelf', '', [1], [A02, B04], scope='stocked')
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8, (1, B04): 5}), submit=True)
    review_action(owner, sheet.id, 'recount', 'Check the top shelf', str(len(sheet.events)), [line(sheet).id])
    assert line(sheet).row_status == 'recount' and line(sheet).counted_quantity is None
    assert line(sheet, l=B04).counted_quantity == 5  # rows not chosen keep their count
    earlier = next(e for e in sheet.events if e['action'] == 'Previous observations')['observations']
    assert earlier[0]['count'] == 8 and earlier[0]['expected'] == 10
    assert sheet.display_status == 'Recount required'


def test_cancel_changes_nothing_and_is_refused_after_a_correction(app, owner, ten):
    """Verify cancel changes nothing and is refused after a correction."""
    sheet = create_session(owner, 'Shelf', '', [1], [A02], scope='stocked')
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8}))
    review_action(owner, sheet.id, 'cancel', 'Wrong shelf', str(len(sheet.events)))
    assert sheet.display_status == 'Cancelled' and quantity(1, 1, A02) == 10 and not corrections()
    other = create_session(owner, 'Two', '', [1], [A02, B04], scope='stocked')
    record_counts(staff(), other.id, form(other, counts={(1, A02): 8, (1, B04): 5}), submit=True)
    approve(owner, other, [line(other)])
    with pytest.raises(DomainError, match='Finish it instead'):
        review_action(owner, other.id, 'cancel', 'Changed my mind', str(len(other.events)))


def test_last_counted_and_partial_vs_full_location(app, owner, ten):
    """Verify last counted and partial vs full location."""
    extra = Product(store_id=1, supplier_id=1, sku='EXTRA', name='Extra')
    db.session.add(extra); db.session.commit()
    execute(owner, 'receipt', dict(product_id=extra.id, location_id=A02, quantity=2, reason='Setup'), token())
    assert last_checks(1) == {}  # nothing counted yet; creating a draft doesn't count
    partial = create_session(owner, 'Partial', '', [1], [A02], scope='stocked')
    assert partial.full_locations == [] and last_checks(1) == {}
    record_counts(staff(), partial.id, form(partial, counts={(1, A02): 10}), submit=True)
    check = last_checks(1)[(1, A02)]
    assert check['counted_at'] and check['counted_by'] == 2 and check['reviewed_at'] is None
    review_action(owner, partial.id, 'finish', '', str(len(partial.events)))
    check = last_checks(1)[(1, A02)]
    assert check['reviewed_by'] == owner.id and check['review_session'] == partial.id
    loc = location_checks(1)[A02]
    assert loc['last_partial'] and loc['last_full'] is None
    full = create_session(owner, 'Full', '', [1, extra.id], [A02], scope='stocked')
    record_counts(staff(), full.id, form(full, counts={(1, A02): 10, (extra.id, A02): 2}), submit=True)
    review_action(owner, full.id, 'finish', '', str(len(full.events)))
    assert location_checks(1)[A02]['full_session'] == full.id
    db.session.get(Location, B04).count_every_days = 7; db.session.commit()
    assert location_checks(1)[B04]['overdue']  # never fully counted, schedule set


def test_unexpected_product_can_be_added_while_counting(app, owner, ten):
    """Verify unexpected product can be added while counting."""
    extra = Product(store_id=1, supplier_id=1, sku='FOUND', name='Found item')
    db.session.add(extra); db.session.commit()
    sheet = create_session(owner, 'Shelf', '', [1], [A02], scope='stocked')
    add_found_product(staff(), sheet.id, extra.id, A02, str(len(sheet.events)))
    assert any(x.product_id == extra.id for x in sheet.lines) and quantity(1, extra.id) == 0


def test_reports_match_saved_review_and_flag_missing_cost(app, owner, signed_in, ten):
    """Verify reports match saved review and flag missing cost."""
    ten.cost_cents = 0; db.session.commit()
    sheet = create_session(owner, 'Report me', '', [1], [A02, B04], scope='stocked')
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 8, (1, B04): 5}), submit=True)
    draft = signed_in.get(f'/stocktakes/{sheet.id}/export.csv').get_data(as_text=True)
    assert 'Draft—inventory corrections not finalized.' in draft
    approve(owner, sheet, [line(sheet)], 'Miscounted before', finish=True)
    rows = list(csv.reader(io.StringIO(signed_in.get(f'/stocktakes/{sheet.id}/export.csv').get_data(as_text=True))))
    assert 'Status: Completed' in rows[0][0] and 'Draft' not in ''.join(r[0] for r in rows[:6] if r)
    assert any('1 of 2 counted positions matched exactly' in r[0] for r in rows[:6] if r)
    header = rows.index(next(r for r in rows if r and r[0] == 'Location'))
    data = {r[0]: dict(zip(rows[header], r)) for r in rows[header + 1:]}
    a = data['A-02']
    op = corrections()[0].operation_id
    assert (a['Expected at count time'], a['Counted'], a['Difference'], a['Approved adjustment']) == ('10', '8', '-2', '-2')
    assert a['Adjustment operation'] == f'#{op}' and a['Unit cost'] == 'Cost unavailable' and a['Estimated value impact'] == 'Value unavailable'
    assert data['B-04']['Row status'] == 'Matched' and ('CST' in a['Counted at'] or 'CDT' in a['Counted at'])
    pdf = PdfReader(io.BytesIO(signed_in.get(f'/stocktakes/{sheet.id}/report.pdf').data)).pages[0].extract_text()
    assert f'Stock review #{sheet.id}' in pdf and 'DRAFT' not in pdf


def test_pages_tabs_history_filters_and_report_links(app, owner, signed_in, ten):
    """Verify pages tabs history filters and report links."""
    page = signed_in.get('/stocktakes').get_data(as_text=True)
    assert 'Check physical stock, review differences, and keep a record of corrections.' in page and '+ New review' in page
    assert 'Create count sheet' in page  # nothing pending -> New review tab
    sheet = create_session(owner, 'Dairy check', '', [1], [A02], scope='stocked')
    page = signed_in.get('/stocktakes').get_data(as_text=True)
    assert 'Dairy check' in page and '0 of 1' in page and 'Awaiting approval' in page
    record_counts(staff(), sheet.id, form(sheet, counts={(1, A02): 9}), submit=True)
    review = signed_in.get(f'/stocktakes/{sheet.id}').get_data(as_text=True)
    assert 'Expected at count time' in review and '−1 unit' in review and 'Apply selected corrections' in review
    review_action(owner, sheet.id, 'finish', 'Leave it', str(len(sheet.events)), leave_unchanged=True)
    assert 'Dairy check' in signed_in.get('/stocktakes?tab=history&discrepancies=1').get_data(as_text=True)
    assert 'Dairy check' not in signed_in.get('/stocktakes?tab=history&status=cancelled').get_data(as_text=True)
    assert 'Dairy check' not in signed_in.get('/stocktakes?tab=history&q=bakery').get_data(as_text=True)
    product_page = signed_in.get('/products/1').get_data(as_text=True)
    assert 'Last counted' in product_page and f'/stocktakes/{sheet.id}' in product_page
    assert 'Last full count' in signed_in.get('/locations').get_data(as_text=True)
