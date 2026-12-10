"""Benchmark one OCR engine through StockSense's real bill pipeline.

usage: python bench.py ENGINE  -> results/ENGINE.json
Every engine is adapted to RapidOCR's output format [(4-point box, text, score)],
so the app's own layout reconstruction and bill parser are identical for all engines.
"""
import sys, json, time, re, resource, statistics
from pathlib import Path
import numpy as np
from PIL import Image
from rapidfuzz import fuzz

import os
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root
ENGINE = sys.argv[1]
HERE = Path(__file__).parent
SROIE = Path(os.getenv('SROIE_DIR', str(HERE / 'sroie/data')))  # optional real receipts; see README


def merge_words(words, gap=1.2):
    """Join word boxes on the same line into phrases (like RapidOCR) when the gap is small."""
    out = []
    for line in words:
        line = sorted(line, key=lambda w: w[0])
        cur = None
        for x0, y0, x1, y1, t, s in line:
            h = max(1, y1 - y0)
            if cur and x0 - cur[2] < gap * h:
                cur = [cur[0], min(cur[1], y0), x1, max(cur[3], y1), cur[4] + ' ' + t, min(cur[5], s)]
            else:
                if cur: out.append(cur)
                cur = [x0, y0, x1, y1, t, s]
        if cur: out.append(cur)
    return [([[a, b], [c, b], [c, d], [a, d]], t, s) for a, b, c, d, t, s in out]


def make_engine(name):
    """Create engine for this test or script."""
    if name == 'rapidocr_ppocrv4':
        from rapidocr_onnxruntime import RapidOCR
        eng = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        return lambda bgr: eng(bgr)[0] or []
    if name.startswith('rapidocr_ppocrv6'):
        from rapidocr import RapidOCR
        eng = RapidOCR(params={'Global.log_level': 'error', 'EngineConfig.onnxruntime.intra_op_num_threads': 2})
        def run(bgr):
            """Run the selected OCR backend against the benchmark fixture."""
            r = eng(bgr)
            if r.boxes is None: return []
            return [(b.tolist(), t, float(s)) for b, t, s in zip(r.boxes, r.txts, r.scores)]
        return run
    if name.startswith('tesseract'):
        import pytesseract
        def run(bgr):
            """Run the selected OCR backend against the benchmark fixture."""
            d = pytesseract.image_to_data(Image.fromarray(bgr[:, :, ::-1]), config='--psm 6' if name == 'tesseract_psm6' else '--psm 3', output_type=pytesseract.Output.DICT)
            lines = {}
            for i, t in enumerate(d['text']):
                if t.strip() and float(d['conf'][i]) > 0:
                    k = (d['block_num'][i], d['par_num'][i], d['line_num'][i])
                    lines.setdefault(k, []).append((d['left'][i], d['top'][i], d['left'][i] + d['width'][i], d['top'][i] + d['height'][i], t, float(d['conf'][i]) / 100))
            return merge_words(lines.values())
        return run
    if name.startswith('onnxtr'):
        from onnxtr.models import ocr_predictor
        det, reco = {'onnxtr_fast': ('fast_base', 'crnn_vgg16_bn'), 'onnxtr_mobile': ('db_mobilenet_v3_large', 'crnn_mobilenet_v3_small'),
                     'onnxtr_parseq': ('fast_base', 'parseq')}[name]
        pred = ocr_predictor(det_arch=det, reco_arch=reco, assume_straight_pages=True)
        def run(bgr):
            """Run the selected OCR backend against the benchmark fixture."""
            h, w = bgr.shape[:2]
            doc = pred([bgr[:, :, ::-1].copy()])
            lines = []
            for b in doc.pages[0].blocks:
                for l in b.lines:
                    lines.append([(wd.geometry[0][0] * w, wd.geometry[0][1] * h, wd.geometry[1][0] * w, wd.geometry[1][1] * h, wd.value, wd.confidence) for wd in l.words])
            return merge_words(lines)
        return run
    raise SystemExit('unknown engine ' + name)


import os
timings = []
if ENGINE == 'app_auto':
    # The app's real default: PP-OCRv6, then PP-OCRv4 only when the bill does not add up.
    os.environ['BILL_OCR_ENGINE'] = 'auto'
    from app.services import local_ocr as _lo
    _orig = _lo.engine
    def _wrapped(name='ppocrv4'):
        """Call the OCR runner while measuring elapsed time."""
        eng = _orig(name)
        def run(bgr):
            """Run the selected OCR backend against the benchmark fixture."""
            t = time.perf_counter(); r = eng(bgr); timings.append(time.perf_counter() - t); return r
        return run
    _lo.engine = _wrapped
    _wrapped('ppocrv6')(np.full((64, 256, 3), 255, np.uint8)); _wrapped('ppocrv4')(np.full((64, 256, 3), 255, np.uint8)); timings.clear()
    raw_engine = None
else:
    os.environ['BILL_OCR_ENGINE'] = 'ppocrv4'  # one OCR pass per bill; the engine below is swapped in
    raw_engine = make_engine(ENGINE)


def timed(bgr):
    """Time an OCR function and record its output."""
    t = time.perf_counter(); r = raw_engine(bgr); timings.append(time.perf_counter() - t); return r


from app.services import local_ocr
from app.services.document_reader import extract_document, parse_text
if raw_engine:
    local_ocr.engine = lambda name=None: (lambda bgr: (timed(bgr), None))

norm = lambda s: re.sub(r'\s+', ' ', str(s)).strip().casefold()


def run_doc(path):
    """Run OCR against one prepared document."""
    try:
        text = extract_document(path.read_bytes(), path.name)
        data = parse_text(text)
        return str(text), data
    except Exception as exc:
        return '', {'error': str(exc), 'lines': [], 'metadata': {}}


def money_eq(a, b):
    """Compare expected and extracted monetary amounts."""
    try: return abs(float(str(a).replace(',', '').replace('$', '')) - float(str(b).replace(',', '').replace('$', '').strip())) < 0.005
    except ValueError: return False


results = {'engine': ENGINE, 'synthetic': [], 'sroie': []}
raw_engine and raw_engine(np.full((64, 256, 3), 255, np.uint8))  # warm-up (model load) excluded from timings
for item in json.load(open(HERE / 'set/manifest.json')):
    n0 = len(timings)
    text, data = run_doc(HERE / 'set' / item['file'])
    pred = data.get('lines', []); truth = item['lines']
    used = set(); exact = name_ok = 0
    for t in truth:
        best = max(((fuzz.ratio(norm(p.get('name', '')), norm(t['name'])), i) for i, p in enumerate(pred) if i not in used), default=(0, None))
        if best[0] >= 80:
            used.add(best[1]); name_ok += 1
            p = pred[best[1]]
            if str(p.get('quantity', '')).strip() == t['qty'] and money_eq(p.get('cost', ''), t['cost']): exact += 1
    meta = data.get('metadata', {})
    results['synthetic'].append(dict(file=item['file'], layout=item['layout'], condition=item['condition'],
        gt_lines=len(truth), pred_lines=len(pred), exact=exact, names=name_ok,
        total_ok=money_eq(meta.get('total', ''), item['total']),
        supplier_ok=fuzz.partial_ratio(norm(meta.get('supplier_name', '')), norm(item['supplier'])) >= 85 and bool(meta.get('supplier_name')),
        balanced=bool(data.get('validation', {}).get('balanced')),
        seconds=sum(timings[n0:]), error=data.get('error')))
for key in sorted(SROIE.glob('key/*.json')) if SROIE.exists() else []:
    img = SROIE / 'img' / (key.stem + '.jpg')
    truth = json.load(open(key))
    gt_words = [w for line in open(SROIE / 'box' / (key.stem + '.csv'), errors='ignore') for w in line.strip().split(',', 8)[-1].split()]
    n0 = len(timings)
    text, data = run_doc(img)
    got = text.split()
    from collections import Counter
    g, p = Counter(map(str.casefold, gt_words)), Counter(map(str.casefold, got))
    hit = sum((g & p).values())
    meta = data.get('metadata', {})
    results['sroie'].append(dict(file=img.name, word_recall=hit / max(1, sum(g.values())), word_precision=hit / max(1, sum(p.values())),
        total_ok=money_eq(meta.get('total', ''), truth.get('total', 'x')),
        total_in_text=truth.get('total', '@@') in text,
        supplier_ok=fuzz.partial_ratio(norm(meta.get('supplier_name', '')), norm(truth.get('company', ''))) >= 80 and bool(meta.get('supplier_name')),
        seconds=sum(timings[n0:]), error=data.get('error')))
results['peak_rss_mb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
results['median_seconds'] = statistics.median(timings) if timings else None
(HERE / 'results').mkdir(exist_ok=True)
json.dump(results, open(HERE / f'results/{ENGINE}.json', 'w'), indent=1)
s = results['synthetic']; r = results['sroie']
if not r: r = [dict(word_recall=0, total_ok=0)]
print(ENGINE, 'line-exact %.3f' % (sum(x['exact'] for x in s) / sum(x['gt_lines'] for x in s)),
      'total %.3f' % (sum(x['total_ok'] for x in s) / len(s)), 'sroie-recall %.3f' % statistics.mean(x['word_recall'] for x in r),
      'sroie-total %.3f' % statistics.mean(x['total_ok'] for x in r), 'median %.2fs' % results['median_seconds'], 'rss %.0fMB' % results['peak_rss_mb'])
