# StockSense: business case (one page)

Written for the Dec 9 demo Q&A: the questions a café owner and an investor ask before they pay, and where the product answers each one. Competitor prices were checked on 2026-11-29 (sources at the end). Market sizes are not claimed here because none were measured.

## Who buys it

An independent café or bakery with 1–3 locations. The owner does the ordering, already uses a till (Square, Toast or Clover), and pays for perishables (milk, pastries) that either run out or get thrown away. Ordering is done from memory or a notebook.

## The owner's questions, and the answer in the product

| Owner asks | StockSense answer | Where in the app |
|---|---|---|
| "Do I have to type every sale?" | No. Upload the till's item-sales export; StockSense matches items, takes them off stock and blocks importing the same report twice | **Import till sales** |
| "Do I have to type every delivery?" | No. Photo, PDF, email or spreadsheet bill is read locally (99.1% of line items exact in the benchmark), with a check screen before stock changes | **Receive & import** |
| "What should I order today?" | A formula the owner can check: average daily sales × (lead + safety days) − stock − already ordered | **Reorder assistant** |
| "Am I making money on it?" | Gross profit and margin for any dates, profit per unit on every product, and cost, profit and food-cost % for every drink | **Overview → Where the money is**, product page, **Menu & recipes** |
| "My till sells lattes, not milk." | Each menu item has a recipe (0.25 carton oat milk, 1 cup…). Importing latte sales takes the ingredients off stock | **Menu & recipes**, **Import till sales** |
| "Did my supplier put prices up?" | A delivery at a new price updates the cost, keeps the history and lists the drinks it affects | **Overview → Price changes**, product page |
| "Where is my cash stuck?" | Stock beyond 30 days of sales, valued at cost (the demo café has about $1,385 tied up, almost half of it in one product that hasn't sold in two weeks) | **Where the money is** |
| "What will I lose if I don't order now?" | Sales at risk: units short before a delivery ordered today can arrive, at selling price | **Where the money is** |
| "What did I throw away?" | Waste by reason (expired, damaged, spoiled), valued at cost, never counted as a sale | **Overview → Thrown away** |
| "Can staff mess things up?" | Staff can't see costs or change prices; every stock change is in a ledger; stock can't go negative | Roles, product history |
| "Setup?" | Import the product list from Excel; print QR labels; barcodes already on packages also scan | **Products → Import from Excel** |

## Competition and price

| Product | Published price | Note |
|---|---|---|
| MarketMan | From $199/month (Starter), $500 setup on monthly plans | Full restaurant back office |
| Square Restaurant Inventory by MarketMan | +$99/month per location, on top of Square Plus/Premium | Square-only |
| WISK.ai | $249/month per location for one venue, $750 setup | Bar/restaurant focus |
| Square for Retail Plus | $89/month per location | Retail POS, not café ordering |
| Notebook / spreadsheet | Free | What most small cafés use today |

**Feature gap check (what the paid tools have):**

| Feature | MarketMan | WISK | Square add-on | StockSense |
|---|---|---|---|---|
| Recipe costing, food-cost %, menu margin | ✓ | ✓ | ✓ | ✓ **Menu & recipes** |
| Till sales use recipe ingredients | ✓ (POS link) | ✓ (POS link) | ✓ | ✓ CSV/Excel till import |
| Supplier price tracking and alerts | ✓ | ✓ | – | ✓ **Price changes** panel and product price history |
| Invoice scanning | ✓ (20–50 scans/month) | ✓ (75/month) | ✓ | ✓ unlimited, local model |
| Purchase orders, waste, counts, barcodes | ✓ | ✓ | ✓ | ✓ |
| Live POS API connection | ✓ | ✓ | Square only | Not yet (CSV upload) |
| Accounting / bill payment (QuickBooks, AP) | ✓ | – | – | Not planned for v1 |
| Bluetooth scale, native phone app | – | ✓ | Square app | Not yet (web app works on phones) |

**Positioning:** the tools that do this well start around $200/month plus setup, which is a lot for a one-location café. StockSense targets the gap between a free spreadsheet and those tools.

**Proposed price (to test in the pilot, not validated):** $29/month per location, no setup fee, one month free. The local OCR runs on the server at no per-scan cost, and the optional Gemini reader uses Google's free tier.

**Why it can be cheap:** no per-invoice AI fees (bills are read by a local model), a single small server per few hundred stores (SQLite or PostgreSQL), and CSV/Excel import instead of paid POS integrations in version 1.

## Pilot plan (4 weeks, 3 cafés)

1. **Week 0:** import product list from Excel, print labels, one 30-minute training.
2. **Weeks 1–4:** owner uploads the till report daily and photographs every delivery bill.
3. **Measure before vs after:** stockouts per week on the top 10 items, waste in dollars per week, minutes spent ordering per week, and the dashboard's "cash tied up" number.
4. **Success:** at least 2 of 3 cafés keep using it after week 4, and each reports fewer stockouts or lower waste. Ask each whether they would pay $29/month.

## Honest risks (what an investor will push on)

- **Square/Toast build their own.** Basic inventory is already free inside Square. The answer has to be ordering and money insight that works across tills, plus bill reading, not stock counting alone.
- **CSV upload is manual.** A daily upload is fine for a pilot; a live POS connection (Square API first) is the next build if the pilot works.
- **Profit uses today's cost.** Gross profit uses the current catalog cost, not the cost at the time of each sale. Good enough for a weekly decision, not for accounting.
- **Lost sales are estimated.** Recorded sales understate demand during stockouts, so the forecast and "sales at risk" are conservative.
- **Student project.** No support team, security audit or hosting yet. The Render configuration is ready once someone pays for hosting.

## Sources

- MarketMan pricing: Capterra and The Restaurant HQ (checked 2026-11-29)
- Square Restaurant Inventory by MarketMan: squareup.com/us/en/inventory-management/restaurants
- Square for Retail pricing: squareup.com/us/en/point-of-sale/retail/features
- WISK.ai pricing: wisk.ai/price and Freedom251 summary
