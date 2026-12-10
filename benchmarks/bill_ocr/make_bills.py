"""Generate varied synthetic bills with exact ground truth for OCR benchmarking.

Layouts: table invoice (SKU), invoice without SKU, thermal receipt (inline),
thermal receipt (two-line items), handwritten cash memo.
Conditions: clean scan, phone photo (tilt/perspective/shadow/blur/noise/JPEG), low resolution.
"""
import json, random, io
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

F = Path(__file__).parent / 'fonts'
OUT = Path(__file__).parent / 'set'
OUT.mkdir(exist_ok=True)
SANS = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
SANSB = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
MONO = '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'
CATALOG = [('OAT', 'Oat Milk 1L', '3.50'), ('ALM', 'Almond Milk 1L', '3.75'), ('CUP', '12 oz Cups', '0.08'),
           ('LID', '12 oz Lids', '0.04'), ('CRO', 'Butter Croissant', '1.20'), ('ESP', 'Espresso Beans 1kg', '18.90'),
           ('SUG', 'Sugar Sachets 100', '4.25'), ('NAP', 'Paper Napkins', '2.60'), ('WMK', 'Whole Milk 4L', '5.10'),
           ('VAN', 'Vanilla Syrup', '7.80'), ('CHO', 'Chocolate Powder', '9.40'), ('RIC', 'Rice 1kg', '4.25'),
           ('BEA', 'Black Beans 400g', '1.40'), ('TEA', 'Green Tea Bags', '6.30'), ('STR', 'Paper Straws', '3.15'),
           ('JUI', 'Orange Juice 2L', '4.95'), ('BAG', 'Bagels 6 pack', '3.80'), ('CRM', 'Heavy Cream 1L', '4.60')]
SUPPLIERS = ['Midwest Dairy Co', 'CupCo Supplies', 'Sunrise Bakery', 'Lakeshore Foods', 'Prairie Coffee Roasters', 'Northside Wholesale']


def font(path, size):
    """Load a usable font for the generated bill fixture."""
    return ImageFont.truetype(str(path), size)


def money(c):
    """Format a monetary value in the generated bill."""
    return f'{c // 100}.{c % 100:02d}'


def pick(rng):
    """Choose a value from the fixture options."""
    items = rng.sample(CATALOG, rng.randint(2, 5))
    lines = []
    for code, name, price in items:
        qty = rng.choice([1, 2, 3, 4, 5, 6, 8, 10, 12, 24])
        cents = int(price.replace('.', ''))
        lines.append(dict(sku=f'{code}-{rng.randint(100, 999)}', name=name, qty=qty, cost=cents, amount=qty * cents))
    sub = sum(l['amount'] for l in lines)
    tax = round(sub * rng.choice([0, 0, 0.07, 0.0625]))
    return lines, sub, tax


def gt(supplier, lines, total):
    """Return ground-truth fields for the generated bill."""
    return dict(supplier=supplier, total=money(total),
                lines=[dict(name=l['name'], qty=str(l['qty']), cost=money(l['cost'])) for l in lines])


def table_invoice(rng, with_sku=True):
    """Generate a table-style invoice for OCR testing."""
    W, H = 1240, 1650
    im = Image.new('RGB', (W, H), 'white'); d = ImageDraw.Draw(im)
    supplier = rng.choice(SUPPLIERS); lines, sub, tax = pick(rng); total = sub + tax
    d.text((80, 70), 'INVOICE', font=font(SANSB, 54), fill='black')
    y = 170
    for k, v in [('Supplier', supplier), ('Invoice', f'INV-{rng.randint(1000, 9999)}'),
                 ('Date', f'2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}'), ('Phone', '(219) 555-0142')]:
        d.text((80, y), f'{k}:', font=font(SANSB, 28), fill='black'); d.text((300, y), v, font=font(SANS, 28), fill='black'); y += 46
    y += 50
    cols = ([('SKU', 80), ('Description', 260), ('Qty', 700), ('Unit Price', 820), ('Amount', 1030)] if with_sku else
            [('Description', 80), ('Qty', 640), ('Rate', 790), ('Amount', 1010)])
    d.rectangle([60, y - 12, W - 60, y + 44], fill='#e8ece4')
    for name, x in cols: d.text((x, y), name, font=font(SANSB, 28), fill='black')
    y += 70
    for l in lines:
        vals = ([l['sku'], l['name'], str(l['qty']), money(l['cost']), money(l['amount'])] if with_sku else
                [l['name'], str(l['qty']), money(l['cost']), money(l['amount'])])
        for (n, x), v in zip(cols, vals): d.text((x, y), v, font=font(SANS, 28), fill='black')
        d.line([60, y + 50, W - 60, y + 50], fill='#cccccc'); y += 66
    y += 30
    for k, v in [('Subtotal', sub), ('Tax', tax), ('Total', total)]:
        f = font(SANSB if k == 'Total' else SANS, 30)
        d.text((780, y), f'{k}:', font=f, fill='black'); d.text((1030, y), money(v), font=f, fill='black'); y += 50
    return im, gt(supplier, lines, total)


def thermal(rng, two_line=False):
    """Generate a thermal receipt for OCR testing."""
    W = 600; lines, sub, tax = pick(rng); total = sub + tax
    f = font(rng.choice([MONO, F / 'courier.ttf']), 24); big = font(SANSB, 30)
    rows = 14 + len(lines) * (2 if two_line else 1)
    im = Image.new('RGB', (W, 120 + rows * 38), '#fbfbf7'); d = ImageDraw.Draw(im)
    supplier = rng.choice(SUPPLIERS).upper()
    d.text((W / 2, 40), supplier, font=big, fill='black', anchor='mm')
    y = 80
    for t in ['123 MAIN ST, HAMMOND IN', 'TEL 219-555-0177', f'RECEIPT NO: R{rng.randint(10000, 99999)}', f'DATE: 11/{rng.randint(1, 28):02d}/2026 14:{rng.randint(10, 59)}', '-' * 34]:
        d.text((W / 2, y), t, font=f, fill='black', anchor='mm'); y += 38
    for l in lines:
        if two_line:
            d.text((30, y), l['name'].upper(), font=f, fill='black'); y += 36
            d.text((60, y), f"{l['qty']} x {money(l['cost'])}", font=f, fill='black')
            d.text((W - 30, y), money(l['amount']), font=f, fill='black', anchor='ra'); y += 38
        else:
            d.text((30, y), l['name'][:18], font=f, fill='black'); d.text((330, y), str(l['qty']), font=f, fill='black')
            d.text((400, y), money(l['cost']), font=f, fill='black')
            d.text((W - 30, y), money(l['amount']), font=f, fill='black', anchor='ra'); y += 38
    d.text((W / 2, y), '-' * 34, font=f, fill='black', anchor='mm'); y += 38
    for k, v in [('SUBTOTAL', sub), ('TAX', tax), ('TOTAL', total)]:
        d.text((30, y), k, font=f, fill='black'); d.text((W - 30, y), money(v), font=f, fill='black', anchor='ra'); y += 38
    d.text((W / 2, y + 20), 'THANK YOU!', font=f, fill='black', anchor='mm')
    return im, gt(supplier, lines, total)


def handwritten(rng):
    """Generate a handwritten bill for OCR testing."""
    W, H = 1100, 1400
    im = Image.new('RGB', (W, H), '#f7f1dc'); d = ImageDraw.Draw(im)
    for yy in range(300, H - 80, 70): d.line([50, yy, W - 50, yy], fill='#b9c7d9', width=2)
    hand = font(rng.choice([F / 'kalam.ttf', F / 'caveat.ttf', F / 'shadows.ttf']), 46)
    head = font(F / 'kalam.ttf', 54)
    supplier = rng.choice(SUPPLIERS); lines, sub, tax = pick(rng); total = sub + tax
    ink = rng.choice(['#1b2a6b', '#111111', '#203080'])
    d.text((W / 2, 70), 'CASH MEMO', font=head, fill='#7a1f1f', anchor='mm')
    d.text((70, 150), f'Supplier: {supplier}', font=hand, fill=ink)
    d.text((70, 215), f'Bill no: {rng.randint(100, 999)}', font=hand, fill=ink)
    y = 305
    for t, x in [('Item', 70), ('Qty', 600), ('Rate', 740), ('Amount', 900)]: d.text((x, y), t, font=hand, fill='#7a1f1f')
    y += 70
    for l in lines:
        jitter = lambda: rng.randint(-5, 5)
        d.text((70 + jitter(), y + jitter()), l['name'], font=hand, fill=ink)
        d.text((610 + jitter(), y + jitter()), str(l['qty']), font=hand, fill=ink)
        d.text((740 + jitter(), y + jitter()), money(l['cost']), font=hand, fill=ink)
        d.text((900 + jitter(), y + jitter()), money(l['amount']), font=hand, fill=ink); y += 70
    if tax:
        d.text((600, y), 'Tax', font=hand, fill=ink); d.text((900, y), money(tax), font=hand, fill=ink); y += 70
    d.text((600, y), 'Total', font=hand, fill=ink); d.text((900, y), money(total), font=hand, fill=ink)
    return im, gt(supplier, lines, total)


def photo(im, rng):
    """Phone-photo look: tilt, perspective, shadow, blur, sensor noise, JPEG."""
    w, h = im.size
    bg = Image.new('RGB', (int(w * 1.15), int(h * 1.1)), tuple(rng.randint(60, 120) for _ in range(3)))
    bg.paste(im, ((bg.width - w) // 2, (bg.height - h) // 2))
    im = bg.rotate(rng.uniform(-4, 4), resample=Image.BICUBIC, fillcolor=(80, 80, 80))
    w, h = im.size; m = 0.03
    quad = [rng.uniform(0, m) * w, rng.uniform(0, m) * h, rng.uniform(0, m) * w, h - rng.uniform(0, m) * h,
            w - rng.uniform(0, m) * w, h - rng.uniform(0, m) * h, w - rng.uniform(0, m) * w, rng.uniform(0, m) * h]
    im = im.transform((w, h), Image.QUAD, quad, Image.BICUBIC)
    a = np.asarray(im).astype(np.float32)
    grad = np.linspace(rng.uniform(0.6, 0.8), 1.05, w)[None, :, None] * np.linspace(1.0, rng.uniform(0.75, 0.95), h)[:, None, None]
    a = a * grad + np.random.default_rng(rng.randint(0, 9999)).normal(0, 7, a.shape)
    im = Image.fromarray(a.clip(0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.1)))
    return jpeg(im, 55)


def lowres(im, rng):
    """Downsample the fixture to test low-resolution OCR."""
    im = im.resize((int(im.width * 0.45), int(im.height * 0.45)), Image.BILINEAR)
    return jpeg(im, 70)


def jpeg(im, q):
    """Save the fixture as a JPEG for OCR benchmarking."""
    b = io.BytesIO(); im.save(b, 'JPEG', quality=q); b.seek(0); return Image.open(b).convert('RGB')


LAYOUTS = {'table_sku': lambda r: table_invoice(r, True), 'table_nosku': lambda r: table_invoice(r, False),
           'thermal_inline': lambda r: thermal(r, False), 'thermal_twoline': lambda r: thermal(r, True),
           'handwritten': handwritten}
manifest = []
for layout, fn in LAYOUTS.items():
    for seed in range(4):
        rng = random.Random(f'{layout}-{seed}')
        im, truth = fn(rng)
        for cond, tf in [('clean', lambda i, r: i), ('photo', photo), ('lowres', lowres)]:
            name = f'{layout}-{seed}-{cond}.jpg'
            tf(im, random.Random(f'{layout}-{seed}-{cond}')).save(OUT / name, 'JPEG', quality=92)
            manifest.append(dict(file=name, layout=layout, condition=cond, kind='synthetic', **truth))
# Real fixture invoice from the repository (photographed-style, known answer).
fx = Image.open(Path(__file__).resolve().parents[2] / 'tests/fixtures/invoice_test_1042.jpg').convert('RGB')
fx_truth = dict(supplier='Midwest Demo Supplies', total='90.00', lines=[dict(name='Oat Milk 1L', qty='12', cost='3.50'),
            dict(name='Rice 1kg', qty='8', cost='4.25'), dict(name='Black Beans 400g', qty='10', cost='1.40')])
for cond, tf in [('clean', lambda i, r: i), ('photo', photo), ('lowres', lowres)]:
    name = f'fixture1042-{cond}.jpg'
    tf(fx, random.Random(cond)).save(OUT / name, 'JPEG', quality=92)
    manifest.append(dict(file=name, layout='fixture_invoice', condition=cond, kind='synthetic', **fx_truth))
json.dump(manifest, open(OUT / 'manifest.json', 'w'), indent=1)
print(len(manifest), 'synthetic bills')
