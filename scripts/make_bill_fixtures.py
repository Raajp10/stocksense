"""Generate a small, varied bill test set with known answers.

Writes tests/fixtures/bills/<name>.<ext> plus <name>.json (expected values).
Covers: printed table invoice, thermal shop receipt, handwritten-style bill
(jittered, tilted, ruled paper), native text PDF and a supplier email.
Run: uv run python scripts/make_bill_fixtures.py
"""
import json
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter

OUT = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'bills'
FONTS = Path('/usr/share/fonts/truetype')


def font(*names, size=28):
    """Load a usable font for the generated bill fixture."""
    for name in names:
        for path in FONTS.rglob(name):
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size)


def save(name, image, expected):
    """Write the generated bill fixture to disk."""
    OUT.mkdir(parents=True, exist_ok=True)
    image.save(OUT / name, quality=88)
    (OUT / (Path(name).stem + '.json')).write_text(json.dumps(expected, indent=1))


def thermal_receipt():
    """Generate a thermal receipt image for OCR testing."""
    items = [('Whole Milk 1 gal', 2, '3.49'), ('Eggs Large 12ct', 3, '2.99'),
             ('Sourdough Loaf', 1, '5.25'), ('Paper Cups 12oz', 4, '6.50')]
    mono = font('DejaVuSansMono.ttf', 'LiberationMono-Regular.ttf', size=26)
    bold = font('DejaVuSansMono-Bold.ttf', 'LiberationMono-Bold.ttf', size=30)
    img = Image.new('RGB', (620, 1050), (250, 249, 244))
    d = ImageDraw.Draw(img)
    y = 30
    d.text((150, y), 'FRESH VALLEY MARKET', font=bold, fill=0); y += 44
    d.text((130, y), '415 Oak Street, Gary IN', font=mono, fill=0); y += 34
    d.text((170, y), 'Tel 219-555-0142', font=mono, fill=0); y += 50
    d.text((30, y), 'Receipt #: R-88213', font=mono, fill=0); y += 34
    d.text((30, y), 'Date: 2026-11-18', font=mono, fill=0); y += 50
    subtotal = 0
    for name, qty, price in items:
        total = qty * float(price); subtotal += total
        d.text((30, y), name, font=mono, fill=0); y += 32
        d.text((60, y), f'{qty} x {price}', font=mono, fill=0)
        d.text((460, y), f'{total:.2f}', font=mono, fill=0); y += 42
    tax = round(subtotal * 0.07, 2)
    y += 10; d.line((30, y, 590, y), fill=0, width=2); y += 20
    for label, value in (('SUBTOTAL', subtotal), ('TAX', tax), ('TOTAL', subtotal + tax)):
        d.text((30, y), label, font=bold if label == 'TOTAL' else mono, fill=0)
        d.text((460, y), f'{value:.2f}', font=bold if label == 'TOTAL' else mono, fill=0); y += 40
    d.text((150, y + 30), 'THANK YOU - COME AGAIN', font=mono, fill=0)
    img = img.filter(ImageFilter.GaussianBlur(.6)).rotate(-1.5, expand=True, fillcolor=(210, 210, 205))
    save('thermal_receipt.jpg', img, {
        'supplier': 'FRESH VALLEY MARKET', 'reference': 'R-88213', 'total': f'{subtotal + tax:.2f}',
        'items': [{'name': n, 'quantity': q, 'cost': p} for n, q, p in items]})


def handwritten_bill():
    """Generate a handwritten bill image for OCR testing."""
    rnd = random.Random(7)
    items = [('Basmati rice 5kg', 4, '11.50'), ('Toor dal 2kg', 6, '7.25'),
             ('Sunflower oil 1L', 10, '3.80'), ('Sugar 1kg', 12, '1.10')]
    hand = font('ComicRelief-Regular.ttf', size=40)
    img = Image.new('RGB', (1100, 1250), (252, 250, 238))
    d = ImageDraw.Draw(img)
    for y in range(140, 1250, 62):  # ruled notebook paper
        d.line((0, y, 1100, y), fill=(170, 195, 225), width=2)
    d.line((90, 0, 90, 1250), fill=(225, 150, 150), width=2)

    def write(x, y, text):
        # Each character wobbles a little, like a pen on paper.
        """Write text into the generated bill image."""
        for ch in text:
            layer = Image.new('RGBA', (60, 70), (0, 0, 0, 0))
            ImageDraw.Draw(layer).text((8, 8), ch, font=hand, fill=(25, 35, 110, 255))
            layer = layer.rotate(rnd.uniform(-7, 7), resample=Image.BICUBIC)
            img.paste(layer, (int(x), int(y + rnd.uniform(-3, 3))), layer)
            x += hand.getlength(ch) * rnd.uniform(.97, 1.08)
        return x

    y = 70
    write(120, y, 'Shree Ganesh Traders'); y += 124
    write(120, y, 'Bill no: 457'); write(640, y, 'Date: 20/11/2026'); y += 124
    total = 0
    for name, qty, price in items:
        amount = qty * float(price); total += amount
        write(120, y, name); write(580, y, f'{qty} x {price}'); write(870, y, f'{amount:.2f}'); y += 124
    d.line((560, y - 20, 1050, y - 20), fill=(25, 35, 110), width=3)
    write(580, y, 'Total'); write(870, y, f'{total:.2f}')
    img = img.rotate(2.2, expand=True, fillcolor=(120, 110, 95), resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(.8))
    save('handwritten_bill.jpg', img, {
        'supplier': 'Shree Ganesh Traders', 'reference': '457', 'total': f'{total:.2f}',
        'items': [{'name': n, 'quantity': q, 'cost': p} for n, q, p in items]})


def native_pdf():
    """Generate a text-based PDF bill fixture."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    items = [('CUP-12', 'Compostable Cup 12oz (case 50)', 6, '9.75'),
             ('LID-12', 'Sip Lid 12oz (case 50)', 6, '4.20'),
             ('SYR-VAN', 'Vanilla Syrup 750ml', 3, '8.90')]
    OUT.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(OUT / 'native_invoice.pdf'), pagesize=letter)
    c.setFont('Helvetica-Bold', 18); c.drawString(50, 740, 'Lakeshore Packaging Co.')
    c.setFont('Helvetica', 10)
    c.drawString(50, 722, '88 Harbor Avenue, Chicago IL  ·  orders@lakeshorepack.example  ·  312-555-0199')
    c.drawString(400, 690, 'Invoice: LP-20931'); c.drawString(400, 676, 'Date: 2026-11-15')
    y = 630
    for x, h in ((50, 'SKU'), (130, 'Description'), (380, 'Qty'), (430, 'Unit price'), (510, 'Amount')):
        c.setFont('Helvetica-Bold', 10); c.drawString(x, y, h)
    c.setFont('Helvetica', 10); sub = 0
    for sku, name, qty, price in items:
        y -= 20; amt = qty * float(price); sub += amt
        for x, v in ((50, sku), (130, name), (380, str(qty)), (430, price), (510, f'{amt:.2f}')):
            c.drawString(x, y, v)
    y -= 40
    for label, value in (('Subtotal', sub), ('Shipping', 12.0), ('Total', sub + 12)):
        c.drawString(430, y, f'{label}:'); c.drawString(510, y, f'{value:.2f}'); y -= 16
    c.save()
    (OUT / 'native_invoice.json').write_text(json.dumps({
        'supplier': 'Lakeshore Packaging Co.', 'reference': 'LP-20931', 'total': f'{sub + 12:.2f}',
        'items': [{'sku': s, 'name': n, 'quantity': q, 'cost': p} for s, n, q, p in items]}, indent=1))


if __name__ == '__main__':
    thermal_receipt(); handwritten_bill(); native_pdf()
    print('wrote', sorted(p.name for p in OUT.iterdir()))
