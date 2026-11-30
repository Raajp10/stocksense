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
| 1 | "Small cafés lose sales from stockouts and waste money over-ordering." | **Overview** | Stock value, sales chart, fastest and slowest sellers |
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

## If something goes wrong

- **Camera won't start:** type **OAT-001** instead. The camera needs `127.0.0.1` and Chrome camera permission.
- **Wrong password:** use the passwords shown in the Terminal window. They're also in `.env`.
- **A bill reads badly:** use *Remove* or edit the row. That's the point of the check screen.
- **Port busy:** the Mac launcher picks the next free port automatically and prints it.

## Likely questions

- *How does the reorder formula work?* `max(reorder level, ceil(avg daily sales × (lead + safety days))) − stock − approved incoming`. See `app/services/reorder.py`.
- *What stops two cashiers overselling?* Each store is locked during a write, and stock can never go below 0 (`app/services/inventory.py`).
- *Which AI reads bills?* PaddleOCR PP-OCRv6, running offline on the laptop, with PP-OCRv4 as a backup and free Google Gemini as an optional last resort. See `docs/bill-ocr-benchmark.md`: 99.1% of line items read exactly in testing.
- *Is the AI free?* Yes. The local models are free and offline, and Gemini 3.5 Flash-Lite is on Google's free tier.
