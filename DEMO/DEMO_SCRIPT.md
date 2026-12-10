# StockSense live demo (about 7 minutes)

## Before class (2 minutes)

1. Double-click **`DEMO/START_DEMO_MAC.command`** (Windows: `START_DEMO_WINDOWS.bat`).
   - The first run downloads packages (1–2 minutes).
   - Chrome opens at the login page, and the `DEMO/bills` folder opens next to it.
   - The Terminal window shows the owner and staff passwords. **Keep that window open.**
2. Sign in as **owner@stocksense.test** with the password from the Terminal window.
3. Optional: open Oat milk → **Print QR label** (tick *Show price*, pick copies) and print it to scan live. For barcodes, print `DEMO/barcodes/demo_barcodes.pdf`.
4. All 18 demo products show real photos automatically.

Every start uses a fresh demo store dated today (`instance/demo-YYYY-MM-DD.db`), so the numbers below always match. Your normal data is never touched. To restart from scratch on the same day, close the window, delete that day's `demo-…db` file in `instance/`, and double-click again.

## The demo

| # | Say | Click | You should see |
|---|---|---|---|
| 1 | "Small cafés lose sales from stockouts and waste money over-ordering." | **Overview** | Recorded revenue, inventory value, a realistic sales chart (busier weekends) and **Product insights** (fastest sellers). **Needs attention** and **Today's priorities** name Oat milk with a suggested order. The red badge on *Reorder assistant* counts low items. The **Waste value** card shows this period's waste cost; click it for the waste records |
| 1a | "An owner's first question is money, not stock." | **Overview** → scroll to **Business insights** | **Estimated gross profit** (about **$2,000** for the default dates in the demo store), with *How calculated* explaining it is revenue minus current cost, not net profit. **Cash tied up in slow stock** and **Estimated sales at risk** say *Insufficient data* in a fresh demo store: they only estimate once a product has 30 days of continuous stock and sales, and they say so rather than guess. *View breakdown* opens the per-product profit table |
| 2 | "Every product has a photo, SKU and QR label." | **Products → Oat milk** | Shelf A-02 **3**, Backroom B-04 **5**, total **8** |
| 3 | "The reorder suggestion is a formula the owner can trust." | **Reorder assistant** (opens on *Needs ordering*, most urgent first) → Oat milk row: *About 1.3 days of stock; supplier takes 3 days* → *Show the calculation*. *How suggestions work* (top) explains the formula and what was added to the proposal | 84 sold in 14 days = **6/day** × (3 lead + 2 safety) = **30** − **8** available = **order 22**, est. **$77.00**, badge *Stockout risk before delivery* |
| 3a | "From suggestion to purchase order, without accidents." | Keep Oat milk ticked → **Review supplier drafts** → choose *Receive at* **B-04** → **Create drafts** → **Review & approve** → **Confirm approval** (optional: skip in the live demo so step 10 still lists Oat milk) | The draft changes no stock; approval is internal and the list shows **Awaiting sending** (downloading the PDF or opening the email draft doesn't change that). *Mark as ordered* records how and when you placed it. *Receive delivery* starts every line at 0 and adds only what you accept (e.g. 10 of 22 → **12 still expected**), and *Cancel remaining quantity* closes the rest. Trying to create the same draft twice is refused |
| 4 | "Staff record a sale by scanning." | **Scan & record** → *Sell* → scan the QR label or type **OAT-001** → qty **2**, from **A-02** → *Review* → *Confirm* | Before/after screen, then total **6** |
| 5 | "Deliveries come with a bill. Just take a photo." | **Purchasing → Receive deliveries** → upload `1_printed_invoice_photo.jpg` → *Read document* | 3 items: Oat Milk 1L **12 × 3.50**, Rice 1kg 8 × 4.25, Black Beans 400g 10 × 1.40. Oat milk is matched to the existing product |
| | | Tick *I checked these items* → **Add 3 items to stock** | "Items added". Oat milk now **18** |
| 6 | "It reads thermal receipts…" | Upload `2_thermal_receipt.jpg` → Add | HEAVY CREAM 1L 10 × 4.60, GREEN TEA BAGS 2 × 6.30 |
| 7 | "…and even handwriting." | Upload `3_handwritten_cash_memo.jpg` → Add | Green Tea Bags 6, Orange Juice 2L 6, Oat Milk 5. Oat milk → **23** |
| 8 | "Supplier emails work too." | Upload `5_supplier_email.eml` → Add | 3 items from Midwest Dairy Co. Oat milk → **35** |
| 8a | "Setting up a shop means many products. No typing them one by one." | **Products → Import from Excel** → choose `DEMO/excel/new_products.xlsx` → *Preview import* | Preview: **7 new**, **1 update** (Oat milk price), opening stock at B-04/A-02/F-01, new suppliers. Nothing is saved yet |
| | | **Import 8 products** | "7 new products, 1 updated, 114 opening units added". The new products appear in the library |
| 8b | "Bills that come as spreadsheets work too." | Upload `6_supplier_bill.xlsx` → Add | Lakeshore Bakery LB-3307: Blueberry muffins 24, Banana bread 16, Butter croissants 30 |
| 9 | "If a number is wrong, it can't silently add wrong stock." | Upload `4_tricky_handwritten_with_tax.jpg` → point out it read the **$8.57 tax** and the bill balances at **$130.97** → change *Chocolate Powder* quantity **6 → 7** (a misread) → tick → **Add** | **Blocked** in red: quantity × unit cost no longer matches the printed line total, and the items no longer add up to the bill total. Change it back to 6 and it adds. |
| 10 | "The owner can just ask." | **Ask StockSense** → *What should I reorder?* | After the deliveries above: **0 products** to reorder, because Oat milk is restocked. (Asked before step 5, it lists Oat milk **order 22**, the same formula numbers.) |
| 11 | "Oat milk no longer needs ordering." | **Reorder assistant** | Oat milk **35** on hand → **0** suggested |
| 12 | "Staff can't change prices or settings." | Sign out → sign in as **staff@stocksense.test** → open `/manage/staff` | **403 Forbidden**. The sidebar only lists what the owner allowed (see step P) |
| 13 | "Everything is tested automatically." | Open the GitHub repo → **Actions** tab | Green checks: 290+ tests on SQLite, PostgreSQL and a real browser |

## Extra steps (new features, 3 minutes)

| # | Say | Click | You should see |
|---|---|---|---|
| T | "Nobody types sales. The till already knows." | **Sales → Import sales** → choose `DEMO/excel/square_item_sales.csv` (a Square *Item sales* export) → *Preview sales* | After step 8a: 6 lines ready, **$174.94** (*Blueberry muffins* was added by the Excel import). If you skipped 8a: 5 ready, **$157.44**, and *Blueberry muffin* is flagged as not in the product list. Either way **12 oz cups** is refused: cups are *used in the store*, not sold, so they never count as revenue → **Record N sales lines** lands on **Sales history** filtered to *Imported*. Importing the same file again is refused (no double revenue or stock); a file with receipt numbers skips receipts already recorded, and a later report without them (e.g. the end-of-day export after a midday one) records only the extra quantity |
| U2 | "Supplies aren't sales." | **Products → 12 oz cups** | The buttons offer *Record stock used*, not *Sell*. Sales history shows cups, lids, napkins, cocoa and sugar under **Used in the store · not revenue**; they still count towards reorder suggestions |
| RF | "Refunds stay traceable." | **Sales history** → open any sale's *Transaction #* → **Refund this sale…** → qty 1, reason *Spilled* → **Record refund** | Revenue drops by the refund **today** (the card shows *sold − discounts − refunded*); the refund row links back to the original transaction. A sale can never be refunded twice |
| P | "The owner decides what staff see." | **Settings → Permissions** → Jamie Lee: tick *Sales history* and *Ask StockSense*, leave *Costs, revenue and totals* off → **Save** | Signed in as staff: Sales history shows quantities but revenue reads **Hidden**; Ask “How much revenue did I make this week?” answers in quantities only; Suppliers is 403. The change is logged (*Last changed by …*) |
| S | "Revenue you can trust, product by product." | **Sales → Sales history** | Range reads *Dec 2–8, 2026*; cards show revenue, **Products sold** (units differ, so quantities aren't added up) and sales recorded; the *By product* total matches the revenue card. Click **Oat milk** → its 6 sales and *34 cartons* (now *Items sold*, one unit). Search, Source and sort apply to the cards, table, *View all* and **Download CSV** |
| | | **Record 37 units sold** | Back on Overview: stock is down and profit is up. Upload the same file again → *This exact report was already recorded* |
| W | "Waste is the other half of the problem." | **Scan & record → Waste** → type **SKU-013** (Croissants) → qty **2**, from **B-04**, reason **Expired** → *Review waste* → *Confirm waste* | The confirm page shows the write-off value at cost. Then **Overview → Waste value** card opens the waste records, which include the croissants. Waste never counts as a sale, so it doesn't inflate reorder suggestions |
| S | "Counting the shelves finds what the records miss, without overwriting real sales." | **Inventory → Stock reviews → + New review** → tick **A-02**, search *oat* → tick Oat milk → *Create count sheet* (blind) → enter **6** (expected is hidden from staff) → *Submit for review* → as owner, tick the difference, reason *Cause not known* → **Apply selected corrections** → **Finish review** | Creating and submitting change nothing. The review shows expected, counted, difference and value at cost. One linked correction is applied once; a sale recorded after the count stays. **History & reports** has the report (CSV/PDF), and the product page shows *Last counted* / *Last approved review* per location |
| P | "Ready to send to the supplier." | **Purchase orders → Order #0001** (Midwest Dairy; the list shows newest first, so it is below #0002) | **Download PDF** gives a printable purchase order. **Email supplier** opens your mail app with the order already written to `orders@midwest.test` |
| U | "One place for every supplier, and changing a lead time changes the order." | **Management → Suppliers** → open **Midwest Dairy** → **Edit** → set *Lead time* to **7** → **Save changes** | The detail page shows contacts (email and phone are clickable), products supplied, open and recent orders, and an *Activity* entry: *Lead time (days): 3 → 7* by the owner. The reorder assistant now covers 7 + safety days for its products. *+ Add supplier* is a separate page; typing an existing name warns about a likely duplicate. *Archive…* explains the effect first and is refused while active products still use the supplier |
| B | "It reads real product barcodes too." | Before class: print `DEMO/barcodes/demo_barcodes.pdf` (every demo product already has its barcode linked; the code also shows on each product page). In class: **Scan & record → Sell → Start camera** → hold up the *Oat milk* barcode | It jumps straight to *Record a sale* for Oat milk. EAN-13, UPC-A, EAN-8 and Code 128 work, and so do StockSense QR labels. A USB barcode scanner can type the code into the box instead |
| L | "Every place in the store, and what belongs there." | **Inventory → Stock locations** → **+ Add location** → name *Dairy fridge*, code **F-02**, type *Fridge*, a description and *How to find it* → *Add location*. On its **⋯** menu: **Assign a product** → Oat milk, minimum **2**, target **6**, space **8**. On the Oat milk card: **Add stock** 5 (invoice *INV-77*), then **Move stock** 2 to A-02 | Each dialog previews before → after. The card shows **Min 2 · Target 6** and **3 of 8 carton spaces occupied**. **⋯ → View history** lists both changes; the owner can *Undo move*. Move the last 3 out, then **⋯ → Archive**: the store total never changed except the 5 received, and your chosen locations stay selected. If a place is full, only the owner can go over, and must say why |
| R | "Staff see exactly what to move, from where, and how much." | **Inventory → Refill shelves** | Oat milk: **A-02 · 3 cartons now → 5 after refill**, **B-04 · 5 cartons available**, **Move 2 cartons**. *Review refill* shows B-04 5 → 3 and A-02 3 → 5; **Confirm stock moved** only after moving them (skip confirming if you still need A-02 = 3 for later steps). **Manage refill rules** shows the rule in plain words; saving, pausing or deleting a rule never moves stock |

## If something goes wrong

- **Camera won't start:** type **OAT-001** instead. The camera needs `127.0.0.1` and Chrome camera permission.
- **Wrong password:** use the passwords shown in the Terminal window. They're also in `.env`.
- **A bill reads badly:** use *Remove* or edit the row. That's the point of the check screen.
- **Port busy:** the Mac launcher picks the next free port automatically and prints it.

## Likely questions

- *Why would a café pay for this?* See `docs/business-case.md`: competitors start around $200/month plus setup; StockSense aims at $29/month, and the pilot plan says how we'd prove it.
- *How is gross profit calculated?* Units sold × (sale price − today's product cost), for the selected dates. Slow stock = units beyond 30 days of sales, at cost. Sales at risk = units short before a delivery ordered today arrives (supplier lead time), at selling price. See `money_insights` in `app/services/reporting.py`.
- *What if the till export has items you don't stock?* They're shown and skipped. Only matched products change stock, and everything is recorded in one transaction.

- *How does the reorder formula work?* Proposal: `ceil(avg daily sales × (lead + safety days)) − stock`. Added: the reorder level is a minimum target (`max(reorder level, …)`), approved-but-unreceived quantities are subtracted, only available places count as stock, and the result is rounded up to whole cases / the supplier minimum only when something is needed. See `app/services/reorder.py`.
- *What stops two cashiers overselling?* Each store is locked during a write, and stock can never go below 0 (`app/services/inventory.py`).
- *Which AI reads bills?* PaddleOCR PP-OCRv6, running offline on the laptop, with PP-OCRv4 as a backup and free Google Gemini as an optional last resort. See `docs/bill-ocr-benchmark.md`: 99.1% of line items read exactly in testing.
- *Is the AI free?* Yes. The local models are free and offline, and Gemini 3.5 Flash-Lite is on Google's free tier.
