# Verification evidence — current release, November 29, 2026

Latest full run, after the bill OCR upgrade (PP-OCRv6 + PP-OCRv4 fallback, parser fixes, 24 new bill-reading tests); see bill-ocr-benchmark.md for the model benchmark. Environment: Linux x86_64, CPython 3.12.3, locked dependencies, PostgreSQL 16, Playwright 1.64.1 Chromium.

| Command / check | Actual result | Evidence |
|---|---|---|
| `TZ=UTC uv run pytest --ignore=tests/e2e -q --junitxml=docs/evidence-sqlite.xml` | 213 passed | `evidence-sqlite.xml` |
| `TEST_DATABASE_URL=postgresql+psycopg:///stocksense_test uv run pytest --ignore=tests/e2e -q --junitxml=docs/evidence-postgres.xml` | 213 passed | `evidence-postgres.xml` |
| `uv run pytest tests/e2e -q --junitxml=docs/evidence-browser.xml` | 21 passed | `evidence-browser.xml` |
| `TZ=UTC uv run pytest -q --junitxml=docs/evidence-mvp.xml` | 234 passed (213 service/HTTP/config/OCR/Gemini/Excel/waste/barcode/till-sales/money/menu/price + 21 browser) | `evidence-mvp.xml` |
| `uv run python scripts/fresh_install_check.py` | Passed: fresh launcher, credentials, migration, seed, reconcile, two-worker Gunicorn login | Isolated temporary directory |
| `./HOW_TO_RUN/fresh_demo.sh --check` | Passed: new dated demo database; Oat milk 84 sold / 14 days, target 30, stock 8, suggestion 22 | Matches proposal example |
| Bill OCR benchmark (6 engine setups, 63 synthetic bills + 40 real SROIE receipts) | Default auto mode: 99.1% line items exact (was 71.8%), 92.1% bills fully correct, real-receipt totals 62.5% (was 22.5%) | `docs/bill-ocr-benchmark.md`, `benchmarks/bill_ocr/results/` |
| Hosted GitHub Actions before this update | Passed (Ask StockSense release `417e552`) | https://github.com/Raajp10/stocksense/actions/runs/45250542305 |
| Free Google Gemini (Ask + bill reader) live call | Not run here: API host blocked from this environment. Request/response handling tested with fixtures | Run `scripts/check_gemini.py` with your free key |
| One-click class demo (`DEMO/START_DEMO_MAC.command`) full rehearsal in Chromium | Passed: launcher, all 5 demo bills, sale, matching to existing products, safety block, Ask, staff 403 | `DEMO/DEMO_SCRIPT.md` numbers come from this run |
| Excel product import + Excel bill on the one-click demo store | Passed: 7 new, 1 updated, 114 opening units; Excel bill matched imported products | `DEMO/excel/new_products.xlsx`, `DEMO/bills/6_supplier_bill.xlsx` |
| Full-site crawl as owner and staff (status, console/page errors, broken images, labels, mobile overflow) | 208 page visits, no errors | Audit, November 29 |
| Synthetic camera stream with drawn EAN-13 barcode (ZXing path) | Passed: opens the matching product | `test_camera_reads_a_package_barcode_ean13` |
| Physical camera on actual demo device | Not run | Requires Raaj's device rehearsal |

The sections below are the historical record of earlier releases.

---

# Earlier verification — expanded business MVP, October 29, 2026

Environment: macOS x86_64, CPython 3.12.14, locked Python dependencies, SQLite and PostgreSQL 14.18. Browser: Playwright 1.64.1 Chromium (plus an initial run through installed Chrome). Test databases and records are disposable and synthetic.

| Command / check | Actual result | Evidence |
|---|---|---|
| `uv run pytest --ignore=tests/e2e -q --junitxml=docs/evidence-sqlite.xml` | 84 passed | `evidence-sqlite.xml` |
| `TEST_DATABASE_URL=postgresql+psycopg:///stocksense_codex_test uv run pytest --ignore=tests/e2e -q --junitxml=docs/evidence-postgres.xml` | 84 passed | `evidence-postgres.xml` |
| `uv run pytest tests/e2e -q --junitxml=docs/evidence-browser.xml` | 11 passed | `evidence-browser.xml` |
| `TZ=UTC uv run pytest -q --junitxml=docs/evidence-mvp.xml` | 95 passed (84 service/HTTP/config + 11 browser) | Latest combined MVP verification |
| `uv run flask --app app db upgrade` on empty SQLite database | Passed | Initial migration applied; also exercised in each test fixture |
| `uv run flask --app app db check` | Passed: no new upgrade operations | Live local schema/model comparison |
| `uv run flask --app app reconcile` | Passed | All per-location balances match movement sums |
| `uv run python scripts/capture_screenshots.py` | Passed | Actual screenshots in `screenshots/`; no JavaScript page errors |
| `uv run python scripts/fresh_install_check.py` | Passed: fresh locked install, empty migration, seed, reconcile, two-worker Gunicorn health/login | Executed in an isolated temporary directory |
| Hosted GitHub Actions | Passed for initial published implementation (`e189fb5`): SQLite, PostgreSQL, browser, migration/seed/reconcile | https://github.com/Raajp10/stocksense/actions/runs/40745866259 |
| Render deployment and photo persistence after redeploy | Deferred beyond requested local prototype MVP | Prepared Blueprint retained |
| Free Google Gemini (Ask + bill reader) live call | Not run here: API host blocked from this environment. Request/response handling tested with fixtures | Run `scripts/check_gemini.py` with your free key |
| One-click class demo (`DEMO/START_DEMO_MAC.command`) full rehearsal in Chromium | Passed: launcher, all 5 demo bills, sale, matching to existing products, safety block, Ask, staff 403 | `DEMO/DEMO_SCRIPT.md` numbers come from this run |
| Excel product import + Excel bill on the one-click demo store | Passed: 7 new, 1 updated, 114 opening units; Excel bill matched imported products | `DEMO/excel/new_products.xlsx`, `DEMO/bills/6_supplier_bill.xlsx` |
| Full-site crawl as owner and staff (status, console/page errors, broken images, labels, mobile overflow) | 208 page visits, no errors | Audit, November 29 |
| Synthetic camera stream with drawn EAN-13 barcode (ZXing path) | Passed: opens the matching product | `test_camera_reads_a_package_barcode_ean13` |
| Physical camera on actual demo device | Not run | Requires Raaj's device/lighting/permission rehearsal |

## What the automated cases prove

- Exact 84/14/5-day example gives 22; ten approved incoming units reduce the suggestion to 12. Zero sales and zero completed days use threshold fallback without invented days remaining.
- Completed business-day windows exclude today's sale and include zero-sale days. New-product denominators and DST interval conversion are checked.
- Shelf sale, backroom transfer and delivery preserve the requested 8 → 6 → 6 → 30 arithmetic. Balance/ledger reconciliation is asserted.
- Same-token retries apply once; changed payload reuse is rejected. Two simultaneous sales or transfers cannot consume more than source stock.
- Injected failure during transfer or later order line rolls back all changes. Order receipt is accepted once. Approval recomputes other incoming stock.
- A changed stock version invalidates a count. Staff cannot approve corrections, edit prices/settings, approve/cancel orders or retrieve cost exports.
- Wrong-store IDs/QR codes cannot disclose or mutate objects. SQL composite foreign keys reinforce scope.
- Historical revenue retains price snapshots. CSV formula-leading text is neutralized. Invalid/oversized/high-pixel uploads are rejected; valid images normalize and survive application recreation with persistent paths.
- Browser workflows cover owner catalog/supplier/location/staff setup, photo upload, sale → transfer → order approval → receipt, staff denial, narrow layouts, manual fallback, and real jsQR decoding of a generated video stream.

## Defects observed and fixed

Initial model import used a mixin column name before class construction; relationship configuration was corrected before migration. Pytest import-path configuration was made explicit. Screenshot review found a silent chart initialization ordering bug; initialization now waits for DOMContentLoaded, and browser tests assert the chart exists. Expanded setup coverage found ambiguous select labels; accessible names were made explicit. All final evidence files must show passing results after these changes.

## Verification limits

Synthetic video exercises the real decoder and repeated frames, but cannot prove physical camera focus, classroom lighting or permission UX. Restart persistence proves local path durability, not a Render disk lifecycle. Local PostgreSQL tests do not certify a hosted service, backups or production TLS. Performance, penetration testing, physical camera rehearsal and actual classroom defense are not claimed.

The final local suite expands the initial hosted run with lifecycle, grouping, database-constraint, manual/QR parity and production-configuration cases. Inspect the latest main-branch Actions run for the expanded release suite.

MVP launcher: `./scripts/run_mvp.sh --check` prepares the configured local database, preserves existing records and verifies reconciliation. The user requested the prototype MVP in response to the hosting question, so paid hosting is outside the current handoff.

Hosted UTC-boundary defect: the final MVP CI exposed tests constructing history with the runner's `date.today()` while production correctly used the store calendar. Test fixtures now use America/Chicago, and a fixed UTC-midnight regression verifies that a Chicago-today sale is excluded. The failed run was 40981165183; the correction is verified by the subsequent release run.

## Receipt / annual review expansion

The expanded local run passed 95 tests. Standalone SQLite and PostgreSQL runs passed 84 service/configuration/HTTP cases each, and Playwright passed 11 workflows. Real local Tesseract processed generated receipt photos and scanned PDFs; text PDF and HTML email extraction were also exercised. Tests cover editable supplier details, new/existing SKU matching, all-line receipt rollback/idempotency, duplicate references, order drafts with unchanged stock, owner purchasing reasons, multi-product/location sheets, blind counts, saved progress, stale sheet revisions, baseline refresh, recount history and atomic approval. Browser cases click actual row/location/count/recount/print actions and verify role restrictions, reachable sign-out/navigation and mobile layouts.

OCR results are suggestions, not universal receipt understanding. This historical run used Tesseract; the ML correction below supersedes that dependency. Original supplier PDFs/CSV and reviewed data are preferred. Private uploaded documents stay outside Git.

The button audit additionally verified owner-only restoration with stable QR tokens, blocked archival during active count sheets, and cancellation of an open request without stock changes.

Expanded business-workflow hosted CI passed for implementation commit `a3e8049`: https://github.com/Raajp10/stocksense/actions/runs/40989654598 . The job installed Tesseract and passed SQLite, PostgreSQL, all browser workflows, migrations, seeding and reconciliation.


## Actual invoice ML correction

The supplied fictional TEST-1042 image exposed a real failure missed by the earlier generated fixtures: supplier/reference columns were mixed, and a delivery label became an inventory row. The replacement bundles RapidOCR PP-OCRv4 ONNX CPU models and reconstructs fields/tables from positions. The exact image now yields Midwest Demo Supplies, TEST-1042, Oat Milk 1L × 12 at $3.50, Rice 1kg × 8 at $4.25, Black Beans 400g × 10 at $1.40, and $90.00. The fictional fixture is public; private uploads are excluded.

Regression checks include actual image recognition, resized/tilted variants, scanned/native PDF tables, money mismatch blocking, legacy finalization blocking, saved-source re-reading, replacement gating, explicit atomic/idempotent reversals and insufficient-stock rollback. Playwright verifies uploading the actual image, editing all rows, receiving and explicitly reversing the receipt. Local browser verification also confirmed the user's corrected draft #2 and unchanged movement count. The original wrong receipt was not silently reversed or re-received.

Final local verification: 98 SQLite service/HTTP tests and 12 Playwright workflows passed. The isolated 14-case ML/recovery suite also passed after the printed-line-total input validation change. Hosted PostgreSQL verification is recorded in the corresponding Actions run.


## Simple receiving for owners and workers

Local verification passed 103 service/HTTP cases and 15 Playwright workflows. Both owner and staff browser cases upload the actual TEST-1042 photo, verify the default destination, confirm delivery and add all three products without company or selling-price fields. Additional checks cover manual item controls, mobile layout, own-document restrictions, ignored privileged form fields, unchanged catalog prices, missing suppliers, mismatched totals, whole-list receipt safety, duplicate posts and blocked sales until new products are priced. Live draft #2 was checked at desktop and 390px width without receiving stock.


## Ask StockSense — November 23

The owner assistant adds validated stock, location, low-stock, depletion, reorder, sales, top/slow-seller tools. The current local Llama 3.2 model was exercised through Ollama and the actual browser UI. It correctly interpreted location and reorder questions; a new global question resets an earlier product filter. Local CPU timing varied; one browser answer took about 22 seconds during concurrent verification. No live inventory or purchasing mutation was submitted.

The expanded suite passed 124 service/HTTP cases separately on SQLite and on a newly created disposable PostgreSQL database, which was removed after the run. Assistant cases cover exact reorder quantities, calendar-month bounds, saved sale prices, store/owner isolation, write/secret requests, malformed model calls, provider outages, XSS escaping, date limits, provider request contracts and context reset. Gemini's adapter used protocol fixtures; live Gemini inference was not verified without a key. Browser coverage includes examples, follow-up dates, reset, linked source screens and mobile width. Committed JUnit evidence is refreshed for the report.

Final browser verification passed all 16 workflows. Playwright output now uses a dedicated subdirectory so it preserves the SQLite/PostgreSQL JUnit files for CI artifacts.

Ranking correction: the exact question “bottom 5 sellers for last month” previously allowed a model to choose top sellers, while built-in interpretation missed “bottom”. Explicit ranking direction and count now override model guesses. Regression cases force an incorrect top-seller model response and verify ascending quantities including zero sales, the requested calendar month and a five-row limit; top-three ordering is checked too. All 23 assistant cases and the assistant browser workflow passed. The exact question was also verified against the running local model and store records.
