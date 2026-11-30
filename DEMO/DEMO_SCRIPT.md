# StockSense live demo (about 7 minutes)

## Before class (2 minutes)

1. Double-click **`DEMO/START_DEMO_MAC.command`** (Windows: `START_DEMO_WINDOWS.bat`).
   - The first run downloads packages (1–2 minutes).
   - Chrome opens at the login page, and the `DEMO/bills` folder opens next to it.
   - The Terminal window shows the owner and staff passwords. **Keep that window open.**
2. Sign in as **owner@stocksense.test** with the password from the Terminal window.
3. Optional: open Oat milk → **Print QR label**, and print it to scan live.
4. All 18 demo products show real photos automatically.

Every start uses a fresh demo store dated today (`instance/demo-YYYY-MM-DD.db`), so the numbers below always match. Your normal data is never touched. To restart from scratch on the same day, close the window, delete that day's `demo-…db` file in `instance/`, and double-click again.

## The demo

| # | Say | Click | You should see |
|---|---|---|---|
| 1 | "Small cafés lose sales from stockouts and waste money over-ordering." | **Overview** | Stock value, a realistic sales chart (busier weekends), fastest and slowest sellers. **Needs attention** names Oat milk: *8 left · about 1 day of sales · Order 22*. The red badge on *Reorder assistant* counts low items. **Thrown away** shows this week's waste cost |
| 1a | "An owner's first question is money, not stock." | **Overview** → scroll to **Where the money is** | Gross profit **≈ $2,616** at **≈ 35% margin**. **≈ $1,385** of cash tied up in slow stock, almost half of it in *New seasonal blend* (no sales in 14 days). **$55.00** of oat-milk sales at risk (10 cartons short before a 3-day delivery could arrive) |
| 2 | "Every product has a photo, SKU and QR label." | **Products → Oat milk** | Shelf A-02 **3**, Backroom B-04 **5**, total **8** |
| 3 | "The reorder suggestion is a formula the owner can trust." | **Reorder assistant** → Oat milk row → *How it's calculated* | 84 sold in 14 days = **6/day** × (3 lead + 2 safety) = **30** − **8** on hand = **order 22** |
| 4 | "Staff record a sale by scanning." | **Scan & record** → *Sell* → scan the QR label or type **OAT-001** → qty **2**, from **A-02** → *Review* → *Confirm* | Before/after screen, then total **6** |
| 5 | "Deliveries come with a bill. Just take a photo." | **Receive & import** → upload `1_printed_invoice_photo.jpg` → *Read document* | 3 items: Oat Milk 1L **12 × 3.50**, Rice 1kg 8 × 4.25, Black Beans 400g 10 × 1.40. Oat milk is matched to the existing product |
| | | Tick *I checked these items* → **Add 3 items to stock** | "Items added". Oat milk now **18** |
| 6 | "It reads thermal receipts…" | Upload `2_thermal_receipt.jpg` → Add | HEAVY CREAM 1L 10 × 4.60, GREEN TEA BAGS 2 × 6.30 |
| 7 | "…and even handwriting." | Upload `3_handwritten_cash_memo.jpg` → Add | Green Tea Bags 6, Orange Juice 2L 6, Oat Milk 5. Oat milk → **23** |
| 8 | "Supplier emails work too." | Upload `5_supplier_email.eml` → Add | 3 items from Midwest Dairy Co. Oat milk → **35** |
| 8a | "Setting up a shop means many products. No typing them one by one." | **Products → Import from Excel** → choose `DEMO/excel/new_products.xlsx` → *Preview import* | Preview: **7 new**, **1 update** (Oat milk price), opening stock at B-04/A-02/F-01, new suppliers. Nothing is saved yet |
| | | **Import 8 products** | "7 new products, 1 updated, 114 opening units added". The new products appear in the library |
| 8b | "Bills that come as spreadsheets work too." | Upload `6_supplier_bill.xlsx` → Add | Lakeshore Bakery LB-3307: Blueberry muffins 24, Banana bread 16, Butter croissants 30 |
| 9 | "If the scan misses something, it can't silently add wrong stock." | Upload `4_tricky_handwritten_with_tax.jpg` → tick → Add | **Blocked**: $122.40 ≠ $130.97, because the small tax line was missed. *(With free Google Gemini on, `BILL_GEMINI=fallback`, Gemini re-reads this bill instead.)* |
| 10 | "The owner can just ask." | **Ask StockSense** → *What should I reorder?* | Reorder table with the same formula numbers |
| 11 | "Oat milk no longer needs ordering." | **Reorder assistant** | Oat milk **35** on hand → **0** suggested |
| 12 | "Staff can't change prices or settings." | Sign out → sign in as **staff@stocksense.test** → open `/manage/staff` | **403 Forbidden** |
| 13 | "Everything is tested automatically." | Open the GitHub repo → **Actions** tab | Green checks: 180+ tests on SQLite, PostgreSQL and a real browser |

## Extra steps (new features, 4 minutes)

| # | Say | Click | You should see |
|---|---|---|---|
| R | "A café sells lattes, not milk. So every drink has a recipe." | **Menu & recipes** | 6 drinks with cost to make, profit and food cost. *Oat latte* costs **$1.01** to make, so it earns **$4.24** at a **19.3%** food cost. *Oat hot chocolate* is highlighted at **37.8%**, above the 35% target |
| $ | "Suppliers raise prices quietly." | **Overview → Price changes** | Oat milk **$3.20 → $3.50 (+9.4%)** on bill MD-2041, with the three oat drinks it affects. Click Oat milk to see its price history |
| T | "Nobody types sales. The till already knows." | **Import till sales** → choose `DEMO/excel/square_item_sales.csv` (a Square *Item sales* export) → *Preview sales* | 3 drinks marked *Menu item* (12 Oat lattes use 3 cartons of oat milk) and 4 products matched: **55 items / $296.04**. *Blueberry muffin* is flagged and skipped |
| | | **Record 55 units sold** | Back on Overview: stock is down and profit is up. Upload the same file again → *This exact report was already recorded* |
| W | "Waste is the other half of the problem." | **Scan & record → Waste** → type **SKU-013** (Croissants) → qty **2**, from **B-04**, reason **Expired** → *Review waste* → *Confirm waste* | The confirm page shows the write-off value at cost. Then **Overview → Thrown away** includes the croissants. Waste never counts as a sale, so it doesn't inflate reorder suggestions |
| P | "Ready to send to the supplier." | **Purchase orders → Order #0001** | **Download PDF** gives a printable purchase order. **Email supplier** opens your mail app with the order already written to `orders@midwest.test` |
| B | "It reads real product barcodes too." | Before class: **Products → Oat milk → Edit details → Barcode**, then type or scan the barcode of a real carton you bring (a USB barcode scanner types it for you) → *Save*. In class: **Scan & record → Sell → Start camera** → hold up the carton | It jumps straight to *Record a sale* for Oat milk. EAN-13, UPC-A, EAN-8 and Code 128 work, and so do StockSense QR labels |

## If something goes wrong

- **Camera won't start:** type **OAT-001** instead. The camera needs `127.0.0.1` and Chrome camera permission.
- **Wrong password:** use the passwords shown in the Terminal window. They're also in `.env`.
- **A bill reads badly:** use *Remove* or edit the row. That's the point of the check screen.
- **Port busy:** the Mac launcher picks the next free port automatically and prints it.

## Likely questions

- *How do recipes take fractions off whole cartons?* Each product keeps the part-carton used so far. 6 lattes × 0.25 = 1.5 cartons: 1 carton comes off stock now, and the 0.5 carries to the next sale.

- *Why would a café pay for this?* See `docs/business-case.md`: competitors start around $200/month plus setup; StockSense aims at $29/month, and the pilot plan says how we'd prove it.
- *How is gross profit calculated?* Units sold × (sale price − today's product cost), for the selected dates. Slow stock = units beyond 30 days of sales, at cost. Sales at risk = units short before a delivery ordered today arrives (supplier lead time), at selling price. See `money_insights` in `app/services/reporting.py`.
- *What if the till export has items you don't stock?* They're shown and skipped. Only matched products change stock, and everything is recorded in one transaction.

- *How does the reorder formula work?* `max(reorder level, ceil(avg daily sales × (lead + safety days))) − stock − approved incoming`. See `app/services/reorder.py`.
- *What stops two cashiers overselling?* Each store is locked during a write, and stock can never go below 0 (`app/services/inventory.py`).
- *Which AI reads bills?* PaddleOCR PP-OCRv6, running offline on the laptop, with PP-OCRv4 as a backup and free Google Gemini as an optional last resort. See `docs/bill-ocr-benchmark.md`: 99.1% of line items read exactly in testing.
- *Is the AI free?* Yes. The local models are free and offline, and Gemini 3.5 Flash-Lite is on Google's free tier.
