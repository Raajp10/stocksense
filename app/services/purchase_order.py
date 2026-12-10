"""Supplier-ready purchase order: printable PDF and a pre-filled email (proposal slide 7).

The email is a mailto: link opened in the owner's own mail app; StockSense never sends
email itself, so no mail server or password is needed.
"""
import io
from urllib.parse import quote
from ..extensions import db
from ..models import Product, Location, Store, Supplier


def order_lines(order):
    """(product, destination, quantity, unit cost cents, line total cents) for each line."""
    out = []
    for item in sorted(order.items, key=lambda i: i.id):
        product = db.session.get(Product, item.product_id)
        out.append((product, db.session.get(Location, item.destination_id), item.quantity, item.cost_cents, item.quantity * item.cost_cents))
    return out


def _money(cents):
    """Format a saved unit cost or total in dollars."""
    return f'${cents // 100:,}.{cents % 100:02d}'


def pdf(order):
    """Render the purchase order as PDF bytes (reportlab, no external service)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape
    store = db.session.get(Store, order.store_id)
    supplier = db.session.get(Supplier, order.supplier_id)
    lines = order_lines(order)
    styles = getSampleStyleSheet()
    green, ink = colors.HexColor('#316e51'), colors.HexColor('#27392f')
    title = ParagraphStyle('t', parent=styles['Title'], textColor=green, alignment=0, fontSize=22, spaceAfter=4)
    body = ParagraphStyle('b', parent=styles['BodyText'], textColor=ink, fontSize=10, leading=14)
    small = ParagraphStyle('s', parent=body, fontSize=8.5, textColor=colors.HexColor('#6b7268'))
    e = lambda v: escape(str(v or ''))
    from datetime import timezone as tz
    from zoneinfo import ZoneInfo
    local = lambda d: d.replace(tzinfo=tz.utc).astimezone(ZoneInfo(store.timezone))  # stored UTC -> store calendar
    from .orders import stage
    heading = f'DRAFT purchase order #{order.id}' if order.status == 'draft' else f'Purchase order #{order.id}'
    story = [Paragraph(heading, title),
             Paragraph(f'{e(store.name)} · Status: <b>{e(stage(order))}</b> · Created {local(order.created_at):%b %d, %Y}'
                       + (f' · Approved {local(order.approved_at):%b %d, %Y}' if order.approved_at else ''), small), Spacer(1, 14)]
    destinations = sorted({f'{l.code} · {l.name}' for _, l, *_ in lines})
    contact = '<br/>'.join(e(x) for x in [supplier.contact, supplier.email, supplier.phone, supplier.address] if x)
    header = Table([[Paragraph('<b>Supplier</b>', body), Paragraph('<b>Deliver to</b>', body)],
                    [Paragraph(f'{e(supplier.name)}<br/>{contact}', body), Paragraph(f'{e(store.name)}<br/>' + '<br/>'.join(e(d) for d in destinations), body)]],
                   colWidths=[260, 260])
    header.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
    story += [header, Spacer(1, 10)]
    if order.status == 'draft':
        story += [Paragraph('<b>DRAFT</b>: not approved and not an order yet. Do not supply against this document.', body), Spacer(1, 10)]
    if order.expected_on:
        story += [Paragraph(f'Confirmed delivery date: {order.expected_on:%b %d, %Y}', body), Spacer(1, 10)]
    rows = [['SKU', 'Product', 'Qty', 'Unit', 'Unit cost', 'Line total']]
    rows += [[p.sku, Paragraph(e(p.name), body), str(q), p.unit, _money(c) if c else 'Cost unavailable', _money(t) if c else '—']
             for p, _, q, c, t in lines]
    unknown = sum(1 for *_, c, _t in lines if not c)
    shipping = (order.details or {}).get('shipping_cents')
    if shipping is not None:
        rows.append(['', '', '', '', 'Shipping', _money(shipping)])
    rows.append(['', '', '', '', 'Estimated total' + (' (known costs)' if unknown else ''), _money(sum(t for *_, t in lines) + (shipping or 0))])
    table = Table(rows, colWidths=[70, 200, 40, 55, 70, 80], repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8ece4')), ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTNAME', (-2, -1), (-1, -1), 'Helvetica-Bold'), ('LINEABOVE', (0, -1), (-1, -1), 0.8, green),
        ('ALIGN', (2, 0), (2, -1), 'RIGHT'), ('ALIGN', (4, 0), (-1, -1), 'RIGHT'), ('FONTSIZE', (0, 0), (-1, -1), 9.5),
        ('GRID', (0, 0), (-1, -2), 0.3, colors.HexColor('#dce3d4')), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    story += [table, Spacer(1, 14)]
    supplier_notes = (order.details or {}).get('supplier_notes')
    if supplier_notes:
        story.append(Paragraph(f'<b>Note to supplier:</b> {e(supplier_notes)}', body))
    story.append(Spacer(1, 18))
    story.append(Paragraph('Totals exclude tax and discounts; shipping is included only when entered.' + (f' {unknown} line(s) have no saved unit cost.' if unknown else ''), small))
    story.append(Paragraph('Please confirm availability and delivery date by reply. Generated by StockSense.', small))
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=letter, leftMargin=45, rightMargin=45, topMargin=45, bottomMargin=45,
                      title=f'Purchase order {order.id}', author=store.name).build(story)
    return out.getvalue()


def email_link(order):
    """mailto: link with subject and the order lines, addressed to the supplier's saved email (if any)."""
    store = db.session.get(Store, order.store_id)
    supplier = db.session.get(Supplier, order.supplier_id)
    lines = order_lines(order)
    body = [f'Hello {supplier.name},', '', f'Please supply the following for {store.name} (purchase order #{order.id}):', '']
    body += [f'- {q} x {p.name} ({p.sku}) @ {_money(c)} = {_money(t)}' if c else f'- {q} x {p.name} ({p.sku}), price to confirm'
             for p, _, q, c, t in lines]
    if (order.details or {}).get('supplier_notes'):
        body += ['', (order.details or {})['supplier_notes']]
    shipping = (order.details or {}).get('shipping_cents')
    body += ['', f'Estimated total (excluding tax, discount and unknown charges): {_money(sum(t for *_, t in lines) + (shipping or 0))}',
             'Deliver to: ' + ', '.join(sorted({f'{l.code} {l.name}' for _, l, *_ in lines})), '',
             'Please confirm availability and the delivery date.', '', 'Thank you,', store.name]
    return (f'mailto:{quote(supplier.email or "", safe="@.")}?subject={quote(f"Purchase order #{order.id} from {store.name}")}'
            f'&body={quote(chr(10).join(body))}')
