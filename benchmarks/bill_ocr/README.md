# Bill OCR benchmark

This compares bill/receipt reading models through StockSense's **real** pipeline. Every engine's output is converted to the same text-box format and then goes through the app's own layout rebuild (`local_ocr.reconstruct`) and bill parser (`document_reader.parse_text`). Results are in `results/`, and the write-up is in [docs/bill-ocr-benchmark.md](../../docs/bill-ocr-benchmark.md).

```sh
./benchmarks/bill_ocr/fetch_data.sh                     # fonts + 40 real SROIE receipts (not committed)
uv run python benchmarks/bill_ocr/make_bills.py         # 63 synthetic bills with exact answers -> set/
uv run python benchmarks/bill_ocr/bench.py app_auto     # the app's default (PP-OCRv6 + PP-OCRv4 fallback)
uv run python benchmarks/bill_ocr/bench.py rapidocr_ppocrv6
uv run python benchmarks/bill_ocr/bench.py rapidocr_ppocrv4
# optional extra engines: pip install pytesseract "onnxtr[cpu]" rapidfuzz
uv run python benchmarks/bill_ocr/bench.py tesseract_psm6
uv run python benchmarks/bill_ocr/bench.py onnxtr_fast
```

`bench.py` needs `rapidfuzz` (`uv pip install rapidfuzz`).
