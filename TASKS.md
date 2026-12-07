# StockSense task status

Current instruction: deliver the prototype MVP, following Raaj's reply “make these proto MVP” to the hosting question. The working local application, repository, tests and course report are the current deliverables; paid deployment is deferred. Requirements and evidence are tracked in docs/requirements.md and docs/release-checklist.md.

- [x] Phase 0: app factory, configuration, initial models, migration, dependency lock, health route, architecture/ERD and CI configuration.
- [x] Phase 1: authentication, server roles/store scoping, catalog, suppliers, photos/descriptions, stable QR labels, locations and staff settings.
- [x] Phase 2: atomic sale/receipt, location balances, ledger, transfers, count submission/approval, duplicate protection and concurrency/rollback checks.
- [x] Phase 3: completed-day reorder calculation, shelf refill suggestions, supplier drafts/edit/approve/cancel/receive and CSV export.
- [x] Phase 4 local application: dashboard, date-filtered chart, snapshots, CSV safety, responsive UI, owner/staff Playwright workflows and synthetic camera tests.
- [x] MVP local delivery: one-command launcher, private demo setup, migration, seed and reconciliation.
- Deferred beyond MVP: Render service and durable media redeployment checks.
- [x] Phase 5 preparation: PostgreSQL checks, report source, diagrams, screenshots, release docs and demo script.
- [x] Phase 5 local/public gates: fresh-install rehearsal, public repository with unauthenticated source access, 25-page generated PDF inspection.
- [x] Phase 5 initial hosted CI gate: run 40745866259 passed SQLite, PostgreSQL, browser, migration, seed and reconciliation. Expanded tests accompany the release update.
- [ ] Phase 6: physical-device camera and presentation rehearsal with Raaj.
- [ ] December 9: actual in-class demonstration and feedback.
- [ ] December 10–13: apply essential feedback, finalize submission, submit PDF/repository URL.

The remaining rehearsal and future course dates below are student follow-up obligations, not unfinished prototype implementation. Optional stretch features remain deferred. No AI API is needed to run the application. Do not mark hosting, physical camera, student understanding or scheduled submission complete without direct evidence.

## October 29 business workflow expansion

- [x] Whole-list document/email import, local OCR, supplier details and editable item matching.
- [x] Explicit order-draft versus delivery choices, atomic receipts and duplicate/reference checks.
- [x] Multi-product/location count sheets, assignment, blind count, saved progress, variance review and recount.
- [x] Visual categories/cards, direct actions, dashboard navigation and short-window sidebar fix.
- [x] Migrations preserve existing application data; core and new workflow tests run on SQLite/PostgreSQL and in a browser.
- [x] Refreshed 25-page report, screenshots, handoff, fresh installation and 95 passing local tests (84 service/configuration/HTTP + 11 browser).
- [x] Expanded-release hosted CI passed: https://github.com/Raajp10/stocksense/actions/runs/40989654598

## November 29 handoff polish

- [x] Docstrings/comments added to every Python module and function, JS files and templates (documentation only; AST-verified no logic change).
- [x] HOW_TO_RUN folder: step-by-step guide, code map, macOS/Windows start scripts, fresh dated demo database script.
- [x] README now has explicit Problem, Technologies and Prerequisites sections.
- [x] 142 tests pass (126 SQLite, 126 PostgreSQL, 16 browser); fresh-install check passed; report rebuilt (25 pages) with current evidence and AI disclosure.
- [x] Bill OCR upgrade: benchmarked 6 engine setups; PP-OCRv6 small + PP-OCRv4 fallback (BILL_OCR_ENGINE); parser fixes; 166 tests pass. See docs/bill-ocr-benchmark.md.
- [x] Optional free Google Gemini (gemini-3.5-flash-lite) bill reader fallback (BILL_GEMINI) + scripts/check_gemini.py live check; 179 tests pass. Live Gemini call still needs Raaj's free key.
- [x] DEMO folder: one-click Mac/Windows launchers, 5 sample bills, click-by-click script; bill lines now match catalog names ignoring size words; full rehearsal passed; 181 tests pass.
- [x] Excel/CSV product import (preview → confirm, atomic, opening stock), Excel supplier bills, 18 product photos in demo seed; 191 tests pass.
- [x] Audit: waste tracking, needs-attention alerts + badge, PO PDF + supplier email, realistic demo data, local times, package barcodes (EAN/UPC/Code 128).
- [x] Retailer/investor pass: till sales import (Square/Toast/Clover CSV/Excel, duplicate-report protection), "Where the money is" dashboard (gross profit, slow-stock cash, sales at risk), per-unit margin, docs/business-case.md (customer, pricing vs competitors, 4-week pilot, risks).

## December 7 live-demo completion

- [x] Store-scoped retrieval with citation-checked Gemini/local-model selections and evidence-only fallback.
- [x] Bottom-seller ranking and independent-question date handling.
- [x] Greetings, compact low-stock questions and ledger-based low-stock/movement history.
- [x] Current main features integrated without losing existing catalogue, barcode or bill fixes; both barcode migration histories reconciled.
- [x] Published combined CI verification passed (47882767331). New fixes are verified in subsequent runs.
- [ ] Physical-device camera and owner/staff rehearsal remain manual follow-up. Hosted deployment remains deferred by the local-MVP scope.

The course report is not updated in this completion pass, per Raaj’s instruction. The assistant retrieves recorded business facts and does not implement learned demand forecasting.
