# StockSense — prototype MVP

A location-aware inventory and reorder assistant for a small café or shop. Built by Raaj Patel for Software Design I. Owners manage stock and suppliers; staff record sales, deliveries, transfers and physical counts. The reorder assistant explains its numbers using recent recorded sales.

**New here? Start with [HOW_TO_RUN/README.md](HOW_TO_RUN/README.md)** for step-by-step setup (macOS/Windows, double-click start scripts, demo-day fresh database) and [HOW_TO_RUN/CODE_MAP.md](HOW_TO_RUN/CODE_MAP.md) for what every file does.

## Problem

Small cafés, restaurants and shops track stock in notebooks or spreadsheets. They discover an item is gone only when a customer asks for it, and they over-order perishables that expire. Owners can't easily see what sells fastest, what is running low, or how much to order. StockSense keeps a live count from recorded sales and deliveries, warns before items run out, and suggests how much to order from each supplier based on recent sales.

## Technologies used

Python 3.12 · Flask + Jinja2 · SQLAlchemy + Alembic (Flask-Migrate) · SQLite (local) / PostgreSQL · Flask-Login + Werkzeug password hashing · Flask-WTF CSRF · Bootstrap 5 · Chart.js · jsQR (camera QR) · RapidOCR + PaddleOCR PP-OCRv6/v4 ONNX (local bill OCR) · pdfplumber/pypdf · Pillow · optional Ollama or Gemini (Ask StockSense) · pytest · Playwright · GitHub Actions · uv.

## Prerequisites

- Git and [uv](https://docs.astral.sh/uv/getting-started/installation/) (uv installs Python 3.12 automatically)
- macOS, Linux or Windows; Chrome for the camera scanner
- Optional: PostgreSQL (tests), Ollama (local AI)

## Run the local prototype

With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, run:

```sh
./scripts/run_mvp.sh
```

The launcher installs the locked environment, creates `.env` with the default demo sign-ins when it is absent, migrates the database, seeds an empty database, checks stock reconciliation and opens a server at **http://127.0.0.1:5050**. Existing data and configuration are retained. Sign in as **owner@stocksense.test / StockSense-owner** or **staff@stocksense.test / StockSense-staff** (also shown on the sign-in page). Existing accounts keep their original passwords. Use `./scripts/run_mvp.sh --check` to prepare/check without starting a server, or `--port 5051` to choose another port.

A fresh clone shows the same store as the screenshots below: The Corner Café, owner Raaj Patel and staff Jamie Lee, 18 products with photos, 3 suppliers and 3 locations. Sales history is generated relative to the day you install, so dates and totals shift with the install date. The only thing not included is an optional `GEMINI_API_KEY`, which stays private in each install's `.env`. Without that key, Ask StockSense answers from store records using built-in mode.

This is the requested local prototype MVP. It runs without a hosting subscription. Paid Render deployment is a future release step; its prepared configuration is retained. See [deployment](docs/deployment.md).

## Features

- **Store Overview:** recorded revenue, inventory value, needs-attention tasks and waste for any date range; today's priorities, a daily sales bar chart (revenue or units), product insights and recent activity, each with a detail page.
- **Waste tracking:** record expired, damaged or spoiled stock with a reason. The Overview shows waste units and cost, and waste never counts as sales demand.
- **Needs-attention alerts:** the Overview names items that are out, low or about to run out (with days left and the suggested order), and a sidebar badge shows on every page.
- **Supplier-ready orders:** download a purchase order as a PDF or open a pre-written email to the supplier.
- **Design and motion:** readable type scale using the bundled Inter font everywhere (tabular figures for numbers), smooth page-to-page transitions and feedback on actions. Everything respects the system's *reduce motion* setting.
- **Package barcodes:** EAN-13/UPC-A/EAN-8/Code 128 on products (check digits validated), scanned by camera (BarcodeDetector or bundled ZXing) or by a USB scanner.
- **Till sales import:** upload the item-sales export from Square, Toast, Clover or any till (CSV/Excel). Items are matched by SKU, barcode or name, stock comes off shelf-first, and the same report can't be recorded twice.
- **Business insights:** owner Overview panel with gross profit and margin, cash tied up in slow stock, and sales at risk before the next delivery; profit per unit on each product page. See `docs/business-case.md` for the pricing and pilot plan.
- Import products from Excel (.xlsx) or CSV: preview with per-row errors, then create/update all at once (prices, reorder levels, suppliers, opening stock). Template download included.
- Whole-list receipt/email importing (photos, PDF, Excel, CSV, email): photos, text/scanned PDFs, CSV, `.eml`, HTML and pasted text; editable supplier/product matching; review before receiving.
- Annual/cycle count sheets covering many products and locations, assignment, blind staff counts, saved progress, owner variance approval and recounts.
- Visual product cards, category navigation, status/location filters, sorting, compact table option and direct stock actions.
- Owner/staff sign-in, server-side permissions, store isolation and CSRF protection. Owners add, edit and deactivate staff accounts under Settings → Team access, and a store always keeps at least one active Owner.
- Products, suppliers, prices, photos, descriptions, stable printable QR labels.
- Camera QR lookup with manual SKU fallback, explicit review and confirmation.
- Stock per shelf/backroom, atomic sales and receipts, transfers and movement history.
- Owner-approved stock corrections with stale-count detection.
- Shelf refill suggestions, separate from supplier purchasing.
- Explainable 14-completed-day reorder recommendations and approved incoming stock.
- Supplier drafts, editable quantities/destinations, approval, cancellation, and full or partial receiving (the remaining quantity can be received later or cancelled; a repeated submission never adds stock twice).
- Date-filtered Overview with owner-only cost metrics and CSV exports.
- Ask StockSense: local AI or optional Gemini questions about stock, sales, product locations and reorder needs, grounded in validated read tools.
- Local browser assets: the demo works without a CDN or AI service.

## Quick start (macOS/Linux)

Install Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). Git is needed to clone the repository. PostgreSQL is optional for local use. Windows users can run through WSL; Gunicorn hosting is Linux.

```sh
git clone https://github.com/Raajp10/stocksense.git
cd stocksense
uv sync --frozen
cp .env.example .env
```

Edit `.env`: replace `SECRET_KEY` with a random value and set `DEMO_OWNER_PASSWORD` and `DEMO_STAFF_PASSWORD` to different passwords of at least 10 characters. Generate a key with `uv run python -c 'import secrets; print(secrets.token_hex(32))'`. Keep `.env` private.

```sh
uv run flask --app app db upgrade
uv run flask --app app seed-demo
uv run flask --app app reconcile
uv run flask --app app run --port 5050
```

Open **http://127.0.0.1:5050**. Sign in as `owner@stocksense.test` or `staff@stocksense.test` using the passwords you set (the launcher's defaults are `StockSense-owner` and `StockSense-staff`). These are fictional local accounts. The seed includes a separate isolation-test owner (`other@stocksense.test`, same configured owner password); it has no access to the café.

The seed creates 18 products, three suppliers, three stock locations, 30 days of synthetic sales, a shelf rule, a draft and an approved order. It refuses to overwrite existing stores. `--reference-date YYYY-MM-DD` creates repeatable history for a specified day; normal setup uses today's Chicago business date. For a fresh demo, use a new database path rather than deleting your data.

Without uv, create a Python 3.12 virtual environment and `pip install -r requirements.txt`, then invoke `flask` from that environment. Development checks use the locked uv environment.

## Import a receipt or supplier email

Open **Purchasing → Receive deliveries**. Prefer an original text PDF or CSV when available; for a paper slip upload a clear JPEG/PNG/WebP or use the phone photo picker. Photos and scanned PDFs are read offline on the CPU by bundled PaddleOCR models: **PP-OCRv6 small** first, then **PP-OCRv4** as a second opinion only when the bill's numbers don't add up (about 47 MB of models in total; set `BILL_OCR_ENGINE` in `.env` to `auto`, `ppocrv6` or `ppocrv4`). In a benchmark of 63 varied bills (invoices, thermal receipts, handwritten memos; clean, photographed and low-res) plus 40 real receipts, this reads 99.1% of line items exactly, up from 71.8% before. See [bill OCR benchmark](docs/bill-ocr-benchmark.md). Optionally, `BILL_GEMINI=fallback` sends only the bills the local models can't balance to free Google Gemini; its answer goes through the same checks. It's off by default because the photo leaves the computer. Install the locked Python dependencies with `uv sync`; no separate OCR executable, cloud account or GPU is required. Spatial row/column reconstruction preserves invoice tables. Review all suggestions; mismatched line totals or document totals block finalization. Files stay local in the configured private upload directory.

The default **Receive deliveries** flow is now **upload → check items → add stock** for owners and workers. Correct product names, quantities and unit costs, confirm the delivery location once, then add the whole list. Supplier details stay saved from the bill; SKUs are generated for new products. No company/contact setup or selling-price entry is required to receive. Owners can open **More options** for the full review and purchase-order workflow. New products start without a selling price, display **Set selling price** to the owner, and cannot record sales until priced. Workers can access their own bill records; owners can review all store records.

Recognition supports common tabular and receipt layouts; it is not a guarantee that every unfamiliar layout, handwriting, currency or case-size convention is understood. Up to 10 MB, 5 PDF pages and 100 item lines per import. Non-USD costs require explicit conversion to the store's USD unit costs before confirmation. Supplier-reference and exact-document checks prevent common duplicate imports. Existing catalog prices/costs are retained; receipt costs stay on the document/order. An owner can explicitly update supplier contact details.

## Products: search, categories, photos and removing

- **Search** filters the product cards as you type (name, SKU, barcode, category or supplier) and tolerates one typo per word ("mlik" finds milk); **Apply filters** runs the full search with category, location, stock and sort filters. Opening a location's **View products** shows only what is stored there, with the quantity at that spot.
- **Product form:** Category, Stock unit and Supplier are pickers; choose **+ New…** to create one on the spot. Add a photo directly in the form (phones can take it with the camera). **Scan** reads a barcode or QR code into the Barcode field: a code already in your store links to that product; a retail barcode is looked up in the free Open Food Facts database to fill the name, category and description (only the barcode digits are sent; set `BARCODE_LOOKUP=off` to disable).
- **Remove product** (product page): a product that was never stocked or sold is deleted; otherwise any stock left is written off in the ledger and the product is archived so past sales stay correct. **Manage categories** renames a category or removes it by moving its products to another one.

## Barcodes and QR labels

**Scan & record** reads StockSense QR labels and manufacturer barcodes: EAN-13, EAN-8, UPC-A, UPC-E, Code 128, Code 39 and ITF. It uses the browser's native BarcodeDetector when available (Chrome on Android, Safari 17+) and the bundled ZXing decoder otherwise; frames never leave the device. A 1-D barcode must read the same twice in a row before it is accepted.

Link a barcode to a product with **Edit product → Barcode** (scan it with a USB/Bluetooth scanner or type it). UPC-A and EAN-13 forms of the same number match each other, check digits are verified, and one barcode belongs to one product. Scanning an unlinked barcode tells you to add it; a barcode on an archived product says so. The camera needs HTTPS or localhost.

## Request a stock review

Open **Stock reviews**, select many products (optionally filtered by category), choose locations, assign a team member and set a purpose/due date. Every selected product/location pair becomes a count row, including zero-stock positions. Staff can save progress and submit the complete sheet; expected quantities are hidden by default. Owners see baseline, counted quantity, variance and current stock, then approve all corrections together or request a manual recount. An untouched sheet can refresh its baseline when physical counting starts. Movements after that baseline require a recount before approval. Review activity and previous observations are retained. Sheet CSV and print actions are included. Owners can cancel an unneeded open request without changing stock. Archived catalog records have owner-only Restore actions, and active count sheets must be resolved before their products or locations can be archived.

## Verification

```sh
uv run pytest --ignore=tests/e2e -q
uv run playwright install chromium
uv run pytest tests/e2e -q
uv run flask --app app db check
uv run flask --app app reconcile
```

Run PostgreSQL checks only against a **disposable dedicated test database**; the test fixture recreates its tables:

```sh
createdb stocksense_test
TEST_DATABASE_URL=postgresql+psycopg:///stocksense_test uv run pytest --ignore=tests/e2e -q
```

[Actual results](docs/test-results.md) distinguish automated scanner verification from physical camera testing. GitHub Actions runs SQLite, PostgreSQL and browser checks. [Architecture](docs/architecture.md), [requirements](docs/requirements.md) and [decisions](docs/decisions.md) explain the design.

## Interface

The sidebar has Overview, then folding groups: **Inventory** (Products, Scan & record, Stock locations, Refill shelves, Stock reviews), **Purchasing** (Reorder assistant, Purchase orders, Receive deliveries, Suppliers) and, for owners, **Sales** (Sales history, Import sales), **Ask StockSense** and **Settings** (Store locations, Team access). **Stock locations** lets anyone tick one or more places, search, see each product's photo, quantity and remaining space there, and add or move stock in a small dialog; owners can set measured capacity (never guessed). Scan mode finds a product; the next form chooses units and locations; the confirmation page shows before/after quantities. Stock changes only after server confirmation.

![Overview](docs/screenshots/overview.png)

![Scanner](docs/screenshots/scanner.png)

## Inventory arithmetic

Product stock is the sum of location balances. A sale subtracts from the selected physical source; a transfer subtracts and adds the same units; a delivery adds to its destination. Every change and its ledger entry commit together. Reusing a submission token with the same request returns the original receipt; different payloads with that token are rejected.

Reorder uses the previous 14 completed business-calendar days, including zero-sales days and excluding today. A new product uses completed days since creation. The target is the greater of the manual threshold and `ceil(average daily sales × (lead time + safety days))`. Suggested units are `max(0, target − total stock − approved incoming units)`. The proposal fixture gives `84 / 14 × 5 − 8 = 22`. Draft orders do not count as incoming.

## Data and hosting

SQLite and uploads live in ignored `instance/` locally. Set `DATABASE_URL` for PostgreSQL and `UPLOAD_DIR` to durable storage in hosting. `render.yaml` describes a Render web service, PostgreSQL database, and persistent media disk, with deployment after CI checks pass. Provisioning these resources may cost money; see [deployment instructions](docs/deployment.md). Production requires `APP_ENV=production`, a random `SECRET_KEY` and a `DATA_ENCRYPTION_KEY` (see below). Never expose Flask's debugger. Back up PostgreSQL and media together.

**Encryption at rest.** Supplier contact details (contact, email, phone, address, notes) and the text of uploaded bills are encrypted in the database with Fernet (`app/crypto.py`), so a copied database file or backup doesn't reveal them. Locally a key is generated once in `instance/data-encryption.key`; in production set `DATA_ENCRYPTION_KEY` (generate with `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). **Back the key up with the database: without it those fields can't be read.** To rotate, put the new key first (`DATA_ENCRYPTION_KEY=new,old`) and run `uv run flask --app app encrypt-data`.

**Staff permissions.** Owners choose what each staff member can see under *Settings → Permissions*: selling prices, costs/revenue/totals (shown as “Hidden” when off), Sales history, till imports, refunds, purchasing, receiving deliveries, supplier contacts and Ask StockSense. Ask answers and CSV downloads follow the same rules, and every change is logged with who made it.

## Scope and limitations

One store per user, whole-number units and custom product-type QR codes. Not included: payments, fractional weights, customer returns, recipes, lot/expiry automation and direct supplier integrations. Purchase orders can be downloaded as a PDF and a pre-written email opens in the user's own mail app; StockSense does not send email itself or confirm delivery. Barcodes in the store are linked to products by the owner; for an unknown retail barcode the product form and Scan & update look it up in the free Open Food Facts database, which may not list every product and whose details should be checked before saving. Recorded sales can understate demand during stockouts. The reorder formula is deterministic arithmetic, not learned forecasting. A new token for the same physical delivery cannot always be detected as a duplicate. Ask StockSense provides optional model-assisted read-only Q&A.

Course deliverables include an executable application, public repository, a PDF report of at least 20 pages, and an in-class demonstration on December 9. Submission is December 13 by 11:59 p.m.; confirm the LMS timezone and demonstration timing. See the [report](docs/StockSense_Report.pdf), the [project proposal](docs/Project_Proposal.pptx) and the [AI-assisted testing record](docs/ai-usage.md).

For an earlier incorrect receipt, open its record and choose **Re-read saved source with local ML**. This prepares a new editable draft without changing inventory. **Reverse incorrect receipt** previews the exact original movements and requires explicit confirmation; it appends compensating movements and preserves history. Receive a replacement only after the original receipt is reversed.


## Ask StockSense

Owners can open **Ask StockSense** in the sidebar and ask, in their own words (month names like “sales in February”, “jan to mar”, “last week”, typos included), about current stock, product locations, low-stock items, stockout estimates, reorder quantities, top/slow sellers, recorded revenue and stock value. Suggested questions, follow-up date questions and links back to source screens are included. Answers use store-scoped read functions and the existing reorder arithmetic; models cannot execute SQL or write inventory.

Choose a question interpreter in the private `.env` file and restart the app:

- `ASK_PROVIDER=builtin`: instant built-in interpretation for common questions; no LLM or network required.
- `ASK_PROVIDER=ollama`: local AI using an already installed [Ollama](https://docs.ollama.com/) server. Start `ollama serve` if needed, install the model with `ollama pull llama3.2`, and use `ASK_OLLAMA_MODEL=llama3.2:latest`. This model is about 2 GB on disk; first load and CPU-only answers may take longer. Model downloads are a separate setup step, never triggered by an app question.
- `ASK_PROVIDER=gemini`: set your private `GEMINI_API_KEY` (free key from https://aistudio.google.com/apikey) and `ASK_GEMINI_MODEL=gemini-3.5-flash-lite`, which is on Google's free tier. Check it with `uv run python scripts/check_gemini.py`. Gemini picks a permitted read-only lookup; StockSense runs it on your records and adds a short store snapshot (recorded-sales dates, last-30-day totals, top sellers, low stock, stock value); Gemini then writes the answer from those retrieved figures only (retrieval-augmented). An answer containing any number that is not in the retrieved data is discarded and the verified figures are shown instead. Those figures are sent to Google; set `ASK_GEMINI_ANSWER=off` to send only the question.

Responses show which interpreter actually ran. A model outage or invalid response falls back to the built-in interpreter with a visible notice. Unsupported questions ask for clarification. Questions are bounded to 500 characters, result lists to 20 rows and sales ranges to 367 days. “Last month” uses the previous calendar month in the store timezone; revenue uses saved sale prices. Recommendations remain sales-based estimates, not machine-learning forecasts.

The local Llama model was exercised live on the developer machine; Gemini's request/response adapter is tested with fixtures. A live Gemini request requires your own configured key and is not claimed as verified.

## Live-demo RAG answers

Ask StockSense now retrieves current store facts for broader questions, rather than choosing only a predefined report. Try “Which supplier has the shortest configured lead time?”, “Compare Oat milk cost and price”, “Explain my business overview”, or “Who recorded the latest Oat milk movement?”. Answers link each selected fact to a product, supplier, bill, order, stock review or guide. Exact sales rankings and date calculations still use the existing verified reports.

The lightweight retrieval uses lexical BM25-style ranking, live SQLAlchemy records and a small model context. A model selects supporting fact IDs; the app verifies every ID and renders its original fact text. This rejects invented figures, explanations and citations, but it does not guarantee relevance, complete retrieval, or correctness of the underlying business data. Unsupported questions and causes are explicitly identified. Source evidence remains visible if the API is unavailable. Verified repeated answers are cached only against unchanged, freshly retrieved evidence.

Gemini uses the existing `.env` settings and receives the selected evidence when `ASK_GEMINI_ANSWER=on`. Set it to `off` for evidence-only mode without sharing records with Google. `ASK_PROVIDER=ollama` uses the local installed model; built-in mode retrieves evidence without an LLM. No model is downloaded by a question. Evidence covers up to 200 active products, 100 suppliers and the latest 50 orders, bills, count sheets and movements of each type. This is a store assistant, not a general web-search chatbot.

For a demo store with current dates, run `./HOW_TO_RUN/fresh_demo.sh`. The dated demo database keeps recent sales and reorder examples current, without replacing your normal data.
