# StockSense code map

This file describes what each part of the code does. Every Python file also starts with a docstring explaining itself, and every function has a one-line docstring.

## How one request flows

```
Browser (Jinja page + app.js / scanner.js)
   │  HTML form POST with a CSRF token and a one-time submission token
   ▼
Blueprint view (app/routes.py, documents.py, reviews.py, assistant.py)
   │  checks login and role, reads the form, catches DomainError → friendly message
   ▼
Service (app/services/*.py)          ← all business rules live here
   │  lock_store() → validate → change balances + ledger → commit (or roll back everything)
   ▼
Models (app/models.py) → SQLite or PostgreSQL via SQLAlchemy
```

Rule of thumb: **views never change stock themselves**. They call `services/inventory.execute()` (or another service), which does everything in one transaction.

## Top level

| Path | What it does |
|---|---|
| `app/` | The Flask web application |
| `migrations/` | Alembic database migrations (`flask db upgrade` creates or updates the tables) |
| `tests/` | pytest unit/service/HTTP tests; `tests/e2e/` holds the Playwright browser tests |
| `scripts/` | Launcher, `check_gemini.py` (live free-Gemini check), report builder, screenshot capture, fresh-install check |
| `benchmarks/bill_ocr/` | Bill OCR model benchmark: synthetic bill generator, scoring harness, results |
| `docs/` | Report PDF and its source, architecture, requirements, test evidence, demo script, AI disclosure |
| `DEMO/` | One-click class demo launchers, 5 sample bills and the click-by-click demo script |
| `HOW_TO_RUN/` | This guide and the start scripts |
| `pyproject.toml`, `uv.lock` | Dependencies, locked to exact versions |
| `requirements.txt` | The same dependencies for plain `pip` |
| `.env.example` | Template for private settings (copy it to `.env`) |
| `render.yaml` | Prepared cloud-hosting config (Render). Not deployed; hosting is a future step |
| `.github/workflows/ci.yml` | GitHub Actions runs the tests on SQLite, PostgreSQL and a browser on every push |

## `app/`: web layer

| File | What it does | Main URLs |
|---|---|---|
| `__init__.py` | `create_app()`: settings, database, login, CSRF, security headers, registers blueprints | `/health` |
| `extensions.py` | The shared `db`, `login`, `csrf` and `migrate` objects | |
| `models.py` | All database tables (Store, User, Supplier, Product, Location, StockBalance, StockMovement, Sale, PurchaseOrder, CountSession …) | |
| `routes.py` | Login, dashboard, products, scan, sales/receipts/transfers, refills, counts, reorder, orders, CSV exports, owner settings | `/login`, `/`, `/products`, `/scan`, `/inventory/<kind>`, `/refills`, `/reorder`, `/orders`, `/exports/*.csv`, `/manage/*` |
| `documents.py` | Receive deliveries: bills, receipts, PDFs and emails | `/imports` |
| `reviews.py` | Stock reviews: Active / History & reports / New review tabs, counting, difference review, CSV and PDF reports, location schedule | `/stocktakes`, `/stocktakes/<id>`, `/stocktakes/<id>/export.csv`, `/stocktakes/<id>/report.pdf` |
| `suppliers.py` | Suppliers (owner): list with search and Active/Archived, separate Add and Edit pages (unsaved-changes warning), detail page (contacts, lead time, products, open and recent orders, activity), logo or initials, archive with an explanation first, restore | `/suppliers`, `/suppliers/new`, `/suppliers/<id>`, `/suppliers/<id>/edit`, `/suppliers/<id>/archive` |
| `purchasing.py` | Purchase order pages: list (search, supplier, status and inclusive date filters remembered for “← Purchase orders”), new manual order, order detail (edit, review & approve with a signed review, mark ordered, revise, cancel, receive accepted quantities, duplicate) | `/orders`, `/orders/new`, `/orders/<id>` |
| `catalog_import.py` | Import products from Excel/CSV: upload, preview, confirm, template download | `/products/import` |
| `sales_import.py` | Sales history routes (page, View all, CSV) and till-report import: upload, preview (receipt duplicates, overlaps), record | `/sales`, `/sales/all`, `/sales/export.csv`, `/sales/import` |
| `permissions.py` | Settings → Permissions: the owner chooses each staff member's access; every change is logged | `/settings/staff-permissions` |
| `crypto.py` | Encryption at rest for supplier contacts and bill text (Fernet; key from `DATA_ENCRYPTION_KEY` or `instance/data-encryption.key`); `flask encrypt-data` | — |
| `assistant.py` | Ask StockSense page (owner only) | `/ask` |
| `seed_images/` | Product photos used by the demo seed (`<SKU>.jpg`) | |
| `cli.py` | `flask seed-demo` (demo café) and `flask reconcile` (balances = ledger) | |
| `templates/` | Jinja HTML pages. Each one starts with a `{# … #}` comment saying what it is | |
| `static/app.js` | Double-submit guard, import row editing, stock review selection, dashboard chart, Ask examples | |
| `static/scanner.js` | Camera scanning: QR (jsQR) and package barcodes (BarcodeDetector or ZXing) | |
| `static/vendor/` | Bootstrap, Chart.js and jsQR bundled locally (works offline), with their licenses | |

## `app/services/`: business logic

| File | What it does |
|---|---|
| `common.py` | `DomainError`, `scoped()` (store-safe lookup), `lock_store()` (write lock + role check), `whole()` (number validation) |
| `inventory.py` | **Stock engine.** `execute()` records sale, receipt, transfer, opening, order receipt, bill receipt, reversal or count approval atomically, with duplicate-submit protection. `reconciliation()` |
| `reorder.py` | **Reorder formula** `max(threshold, ceil(avg/day × (lead + safety))) − available stock − outstanding incoming`; case/minimum rounding (`purchase_quantity`), stock cover, stockout-before-delivery, data-quality flags, page filters (`matches`) |
| `locations.py` | **Stock locations page**: products per place with quantities, owner-set capacity (product slots per place, space per product in its own unit), per-place minimum/target levels, the room check (owner override needs a reason), add/edit locations (type, description, directions, parent, status, photo), archive/restore/delete-if-unused rules, history and undo of a move |
| `orders.py` | Draft purchase orders per supplier (duplicate drafts refused, receiving place checked for storage); edit, approve (override reason if over the suggestion), mark sent with delivery date, cancel or cancel the remaining quantity. `stage()` names where an order is. Partial receiving is `order_receipt` in `inventory.py` |
| `order_list.py` | Purchase order list rules: filters, sorting (most recent activity by default), Overdue only when a confirmed date passed with units outstanding, Incomplete estimate when a cost is missing, the next action per status and role |
| `order_activity.py` | Order version check (stale edits refused), activity log entries, estimates |
| `suppliers.py` (services) | Supplier form validation (name required, email format, 0–365 days; blank lead/safety = store default 3/2), likely-duplicate names (warned, never merged), the activity log, what archiving affects |
| `access.py` | Staff permissions: the keys (selling prices, costs/revenue, sales, imports, refunds, purchasing, receiving, supplier contacts, Ask), defaults, `can()` and `permission_required` |
| `revenue.py` | **The revenue definition**: sales × saved price − discounts − refunds given in the dates (before tax), used by Sales history, Overview, CSVs and Ask |
| `sales_history.py` | One filter set (dates, search, source, product, sort) drives the cards, by-product breakdown, rows and CSV; no total across mixed units; revenue = quantity × saved sale price, before tax |
| `sales_import.py` (services) | Till report parsing; receipt-number tokens so a re-import skips recorded receipts; whole-file duplicate refusal; same-day overlap needs confirmation |
| `reporting.py` | Dashboard numbers, chart data, **needs-attention** list and **waste** totals |
| `purchase_order.py` | Purchase order **PDF** and pre-written **supplier email** (mailto link) |
| `scan.py` | QR payload, SKU or package **barcode** → product; barcode check-digit validation |
| `media.py` | Safe photo upload (type, size and pixel limits; resize; JPEG) |
| `stocktakes.py` | Count sheets: scope (stocked/assigned or every pair), per-row count cutoff, skip, found products, selected corrections applied once, row recounts, finish, cancel; count-time policy (later movements kept, movements while counting → recount); last counted / last full count |
| `document_reader.py` | Bytes (PDF, image, CSV, email, HTML, text) → text → supplier details + item lines |
| `local_ocr.py` | Local OCR: PP-OCRv6 small (main) and PP-OCRv4 (fallback) via RapidOCR ONNX on the CPU; rebuilds invoice tables from text positions |
| `document_checks.py` | Exact money checks: qty × cost = line total; items + tax + shipping − discount = total |
| `documents.py` | Import drafts, review saving, supplier/product matching, receive stock, create an order, reverse a receipt |
| `quick_receive.py` | The simple upload → check items → add stock form, shared by owners and workers |
| `catalog_import.py` | Excel/CSV product list: read sheet, match columns by name, validate rows, apply all-or-nothing with opening stock in the ledger |
| `ask.py` | Ask StockSense: picks one **read-only** tool, runs it on this store's data, builds the answer table |
| `gemini_bill.py` | Optional free Google Gemini bill reader (`BILL_GEMINI`): returns structured fields that go through the same parser and checks |
| `ask_provider.py` | Calls Ollama (local) or Gemini to choose the tool; with Gemini, also writes the answer from the retrieved figures (never writes SQL) |

## Key safety ideas (useful for questions in the demo)

- **Store isolation:** every table has `store_id`, every query filters by it, and composite foreign keys block links between stores.
- **No negative stock:** `UPDATE … WHERE quantity + delta >= 0`. If no row is updated, the action fails.
- **Atomic:** a balance change and its ledger row commit together, or nothing commits.
- **No double submit:** each form has a one-time token. The same token returns the first result.
- **Concurrency:** `lock_store()` serializes writers per store, so two cashiers can't both sell the last unit.
- **Stale counts:** a count saves the balance `version`. If stock moved since then, approval is refused.
- **Money:** always stored as integer cents; sale prices are copied at the time of sale.
- **Roles:** owner-only routes use `@owner_required`, and services re-check the role on the server.

## Tests

| File | Covers |
|---|---|
| `tests/conftest.py` | Fixtures: migrated temporary database, two stores, owner/staff users, sample stock |
| `test_domain.py` | Reorder maths, atomic moves, idempotency, concurrency, rollback, counts |
| `test_stock_reviews.py` | Stock reviews: blank vs counted zero, blind counts, one correction per approval, later sales kept, recount history, cancel, partial vs full location, reports |
| `test_suppliers.py` | Suppliers: list first, create/edit persist, validation, duplicate warning, logo add/replace/remove, lead time change moves the reorder horizon, archive explained and restored, staff and other stores denied |
| `test_order_list.py` | Purchase order list: combined filters, inclusive dates, From after To, back to the filtered list, sorting, overdue, incomplete estimate, next action per status and role, PDF/email never mark ordered, receiving adds only accepted units |
| `test_reorder_assistant.py` | Proposal baseline (22), demand/data-quality flags, eligible stock, incoming, cases/minimums, cost unavailable, page filters, drafts, approval, partial receiving, exports |
| `test_http.py` | Login, roles, store isolation, CSRF, pages, exports |
| `test_business_workflows.py` | Imports, purchasing, stock reviews, archiving |
| `test_invoice_ml.py` | OCR on a real invoice image (resized/tilted), PDF and email parsing |
| `test_quick_receive.py` | Simple bill receive flow |
| `test_bill_models.py` | Both OCR models, auto fallback and total borrowing, two-line items, receipt total labels, misread Total/Tax lines |
| `test_gemini_bill.py` | Gemini bill reader: request shape, off by default, fallback only when local fails, quota/outage handling |
| `test_waste_alerts_orders.py` | Waste, dashboard alerts/badge, PO PDF and email, barcodes, realistic seed |
| `test_excel_import.py` | Excel/CSV import preview, atomic apply, duplicate protection, staff denied, Excel bills, template |
| `test_ask.py` | Ask StockSense validation, fallback, scoping, no writes |
| `test_config.py` | Production secret rule, secure cookies and security headers |
| `e2e/test_workflows.py` | Real browser: sale, transfer, orders, scanner (synthetic camera), imports, reviews, Ask, mobile |
