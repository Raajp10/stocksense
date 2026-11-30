# Bill reading model benchmark (November 29, 2026)

**Goal:** read any kind of bill (printed invoices, thermal receipts, handwritten cash memos, phone photos, low-quality scans) accurately, using a **lightweight model that runs offline on a normal laptop CPU**.

**Result:** StockSense now uses **PP-OCRv6 small** (via RapidOCR 3.10, 31 MB) as the main reader. The original **PP-OCRv4** (16 MB) is kept as a second opinion that runs only when a bill's numbers don't add up. The bill parser was also improved. Together, the share of line items read exactly went from **71.8% to 99.1%**, and the share of totals found on real receipts went from **22.5% to 62.5%**.

## Test set

| Set | Bills | What it checks |
|---|---|---|
| Synthetic bills with exact answers | 63 | 5 layouts (invoice with SKUs, invoice without SKUs, thermal receipt with inline items, thermal receipt with two-line items, handwritten cash memo in 3 handwriting fonts) plus the repo's real test invoice, each in 3 conditions: **clean**, **phone photo** (tilt, perspective, shadow, blur, noise, JPEG) and **low resolution** |
| Real scanned receipts (ICDAR-2019 SROIE) | 40 | Real thermal receipts from shops and restaurants, with labelled store name, total and every printed text line |

## Metrics

- **Line items exact:** product name (fuzzy match ≥ 80) **and** quantity **and** unit cost all correct.
- **Bills 100% correct:** every line exact, no extra lines, and the total correct.
- **Bill adds up:** the app's own check passes (qty × cost = line totals; items + tax = total), so the owner can just review and add the stock.
- **Real receipts: words read:** share of the labelled words that appear in the extracted text.
- **Real receipts: total found:** the parser's total equals the labelled total.
- **Speed and RAM:** measured on a 2-core cloud CPU (a laptop is usually faster). Model loading is excluded from timings.

## Results

| Engine | Line items exact | Bills 100% correct | Total correct | Bill adds up | Real receipts: words read | Real receipts: total found | Sec / bill | Peak RAM | Model size |
|---|---|---|---|---|---|---|---|---|---|
| Before (old app: v4 + old parser) | 71.8% | 68.3% | 98.4% | 60.3% | 39.9% | 22.5% | 1.12 | 710 MB | 16 MB |
| Tesseract 5 (psm6) | 59.7% | 38.1% | 71.4% | 39.7% | 57.5% | 57.5% | 0.35 | 140 MB | system package |
| OnnxTR / docTR (fast_base + crnn_vgg16) | 75.5% | 69.8% | 93.7% | 73.0% | 65.1% | 60.0% | 1.51 | 2019 MB | ~85 MB |
| PP-OCRv4 only | 93.5% | 81.0% | 98.4% | 79.4% | 39.9% | 62.5% | 1.24 | 808 MB | 16 MB |
| PP-OCRv6 small only | 99.5% | 81.0% | 90.5% | 81.0% | 63.1% | 60.0% | 1.37 | 810 MB | 31 MB |
| **Auto: v6 + v4 fallback (new default)** | **99.1%** | **92.1%** | **98.4%** | **88.9%** | 58.4% | **62.5%** | 1.91 | 879 MB | 47 MB |

Line items read exactly, by bill type and condition:

| Engine | Test invoice | Table + SKU | Table, no SKU | Thermal inline | Thermal two-line | Handwritten | Clean | Photo | Low-res |
|---|---|---|---|---|---|---|---|---|---|
| Before | 100% | 100% | 100% | 100% | 0% | 67% | 72% | 72% | 71% |
| Tesseract 5 | 0% | 71% | 80% | 51% | 71% | 23% | 79% | 38% | 62% |
| OnnxTR / docTR | 100% | 76% | 80% | 77% | 90% | 33% | 92% | 43% | 92% |
| PP-OCRv4 | 100% | 100% | 100% | 100% | 92% | 67% | 96% | 93% | 92% |
| PP-OCRv6 small | 100% | 100% | 100% | 100% | 100% | 97% | 99% | 100% | 100% |
| **Auto (default)** | 100% | 100% | 100% | 100% | 100% | 93% | 99% | 100% | 99% |

## What we learned (trial and error)

1. **The parser mattered more than the model.** The first run showed that every engine scored 0% on two-line receipts and found only about 25% of real-receipt totals, even when the OCR had read the total correctly. Three parser fixes followed:
   - two-line items (`HEAVY CREAM 1L` / `10 x 4.60  46.00`), including when the OCR drops the `x` (accepted only if qty × price = line total);
   - receipt total labels such as *Total Amt Rounded*, *Nett Total*, *Total Amt Payable* and *Total Incl. GST*, tab-separated values and currency words (RM/USD), while ignoring *Total Excl.*, *Total Qty* and *Total Items*;
   - a handwritten total whose word "Total" was lost, accepted only when the lone amount equals items + tax.

   These fixes also stopped phone-number lines from being picked as the supplier name.
2. **PP-OCRv6 small is the best lightweight model.** It reads handwriting much better than v4 (97% vs 67%) and reads more of the words on real receipts (63% vs 40%). It sometimes misses the word "Total" on handwritten bills.
3. **Keeping both models is best.** In auto mode the app runs v6 first; only if the bill does not add up does v4 also read it. The app then keeps the reading with the best item rows, and if that reading has no total it takes the total from the other model. This fixed the remaining handwritten totals. A final filter drops misread Total/Tax lines (such as `AX 9.91` or `T0+01`) so they don't become products, which raised the share of fully correct bills from 88.9% to 92.1%. The extra pass only runs on bills that don't balance, so on average it adds about 0.5 s per bill (1.9 s vs 1.4 s for v6 alone). Set `BILL_OCR_ENGINE=ppocrv6` if speed matters more.
4. **Tesseract** is the lightest and fastest, but it is weak on tables, photos and handwriting. **OnnxTR/docTR** reads real receipt text well, but it uses 2.5× the RAM and is weaker on photos and handwriting.

## Not tested, and why

Large vision-language models (Qwen2.5-VL, PaddleOCR-VL, GLM-OCR, Llama 3.2 Vision) could not be downloaded in the benchmark environment, because Hugging Face and the Ollama registry were blocked. They are also not lightweight (roughly 1–8 GB, and slow on CPU). EasyOCR needs PyTorch, which is about 700 MB or more. The current choice runs offline in under 50 MB of models.

## Limitations

The synthetic bills have exact answers but are generated, and the real-receipt set is 40 receipts from Malaysian shops. The app always shows the extracted items for review before stock changes, and blocks a bill whose numbers don't add up.

## Settings

`BILL_OCR_ENGINE` in `.env`:
- `auto` (default): PP-OCRv6, then PP-OCRv4 when needed.
- `ppocrv6`: v6 only, a little faster.
- `ppocrv4`: the original model only.

Optional cloud reader: `BILL_GEMINI=fallback` (with a free `GEMINI_API_KEY`) asks Google's free `gemini-3.5-flash-lite` only when both local models fail to balance a bill. It could not be benchmarked here because Google's API was blocked from the test environment; run `scripts/check_gemini.py` to verify it with your key.

Reproduce the benchmark with the scripts in `benchmarks/bill_ocr/`.
