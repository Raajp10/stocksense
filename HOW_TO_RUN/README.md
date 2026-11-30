# How to run StockSense

This folder has everything you need to run StockSense on a new machine, plus a map of the code.

| File | What it is |
|---|---|
| `README.md` | This guide: install, run, sign in, test, troubleshoot |
| `CODE_MAP.md` | What every folder and file does, and how a request flows through the code |
| `start_mac.command` | Double-click on macOS to start the app |
| `start_windows.bat` | Double-click on Windows to start the app |
| `fresh_demo.sh` | Starts a **new, separate** demo database dated today (for the class demo) |

---

## 1. Install (one time, about 5 minutes)

You need **Git** and **uv**. uv is a Python package manager. It downloads the correct Python (3.12) by itself, so you don't have to install Python separately.

**macOS** (in Terminal):

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh      # or: brew install uv
```

**Windows** (in PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Close and reopen the terminal, then check that it works with `uv --version`.

Get the code:

```sh
git clone https://github.com/Raajp10/stocksense.git
cd stocksense
```

## 2. Start the app (every time)

Pick one way:

| Way | Command |
|---|---|
| macOS / Linux, one command | `./scripts/run_mvp.sh` |
| macOS, double-click | open `HOW_TO_RUN/start_mac.command` |
| Windows, double-click | open `HOW_TO_RUN\start_windows.bat` |
| Any OS, manual | `uv sync --frozen` then `uv run python scripts/run_mvp.py` |

The launcher does all of the following automatically:

1. Installs the exact locked dependencies (`uv sync --frozen`).
2. Creates a private `.env` file with a random secret key and demo passwords (only if `.env` is missing).
3. Creates or updates the database tables (`flask db upgrade`).
4. Fills an empty database with the demo café: 18 products, 3 suppliers, 3 locations and 30 days of sales.
5. Checks that the stock balances match the ledger (reconcile).
6. Starts the server at **http://127.0.0.1:5050**.

Open that address in Chrome. To stop the server, press `Ctrl + C` in the terminal.

Options:

- `--port 5051` uses another port (if 5050 is busy).
- `--check` prepares and verifies everything without starting the server.

## 3. Sign in

| Role | Email | Password |
|---|---|---|
| Owner (full access) | `owner@stocksense.test` | the `DEMO_OWNER_PASSWORD` line in your `.env` |
| Staff (sales, deliveries, counts) | `staff@stocksense.test` | the `DEMO_STAFF_PASSWORD` line in your `.env` |

To see the passwords, run `cat .env` (macOS) or `type .env` (Windows) in the project folder. These are fictional local demo accounts. Passwords are never committed to Git.

## 4. Fresh demo for class (December 9)

**Easiest:** double-click `DEMO/START_DEMO_MAC.command`. It does everything below and also opens Chrome and the demo bills folder. Then follow `DEMO/DEMO_SCRIPT.md`.


The reorder numbers use the **last 14 completed days** of sales. A database seeded weeks ago has old sales, so the demo numbers drift. On demo day, run:

```sh
./HOW_TO_RUN/fresh_demo.sh
```

This creates a new database `instance/demo-YYYY-MM-DD.db` seeded for today. Your normal database is **not touched**. Then follow `docs/demo-script.md`. Oat milk shows 84 sold in 14 days, 6/day, target 30, stock 8 → **order 22**, the same example as the proposal slide.

## 5. Optional: free Google Gemini AI (Ask StockSense + bill reading)

Everything works without AI. To turn on Google's **free** Gemini model (`gemini-3.5-flash-lite`):

1. Get a free API key at https://aistudio.google.com/apikey (sign in with a Google account; no credit card needed for the free tier).
2. Open `.env` and set:
   ```
   GEMINI_API_KEY=your-key-here
   ASK_PROVIDER=gemini        # Ask StockSense understands any wording
   BILL_GEMINI=fallback       # Gemini reads a bill only when the local models can't make it add up
   ```
3. Check that it works (this makes 2 real calls):
   ```sh
   uv run python scripts/check_gemini.py
   ```
   You should see `PASS Ask StockSense` and `PASS Bill reader`.
4. Restart the app.

Notes:
- The free tier has per-minute and per-day limits. If you hit one (error 429), the app falls back to its built-in/local readers automatically and keeps working.
- With `ASK_PROVIDER=gemini`, Ask StockSense works like this: Gemini reads the question, StockSense looks up the matching records (plus a short store snapshot: recorded-sales dates, last-30-day totals, top sellers, low stock, stock value), and Gemini writes the answer **from those figures only**. If the answer contains any number that is not in your records, it is not shown and the verified figures are shown instead. This means those figures are sent to Google; on the free tier Google may use inputs to improve its products. Set `ASK_GEMINI_ANSWER=off` to send only the question (Gemini then just picks the lookup).
- Bill photos are sent only when `BILL_GEMINI` is on. Use `BILL_GEMINI=off` (the default) to keep bill photos on your computer.
- `BILL_GEMINI=always` sends every bill to Gemini first. `fallback` is recommended.
- A local alternative is Ollama: `ollama pull llama3.2`, then set `ASK_PROVIDER=ollama`.

## 5b. Bill scanning models

Bill photos are read offline by PP-OCRv6 small, with PP-OCRv4 as a backup when a bill doesn't add up, and free Gemini as an optional last resort (section 5). Change this with `BILL_OCR_ENGINE` in `.env` (`auto` is the default; `ppocrv6` and `ppocrv4` use one model). The benchmark is in `docs/bill-ocr-benchmark.md`.

## 6. Run the tests

```sh
uv run pytest --ignore=tests/e2e -q        # unit / service / HTTP tests
uv run playwright install chromium         # one time
uv run pytest tests/e2e -q                 # 16 real-browser tests
uv run flask --app app reconcile           # stock balances = ledger?
```

GitHub Actions runs the same tests (on SQLite, PostgreSQL and in a browser) on every push. See the **Actions** tab of the repository.

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| `uv: command not found` | Reopen the terminal after installing uv, or run `source ~/.zshrc` |
| `Address already in use` | Another app is on 5050. Use `./scripts/run_mvp.sh --port 5051` |
| macOS: "cannot be opened, unidentified developer" on `start_mac.command` | Right-click it → **Open**, or run `chmod +x HOW_TO_RUN/*.command HOW_TO_RUN/*.sh` |
| Wrong password | Read `.env`. Accounts created earlier keep the password they were created with. Use `fresh_demo.sh` for new ones |
| Camera doesn't start | The camera only works on `localhost` / `127.0.0.1` or HTTPS. Allow camera access in Chrome. You can always type the SKU (e.g. `OAT-001`) instead |
| Reorder numbers look odd | The sales history is old. Run `fresh_demo.sh` |
| `Stock does not reconcile` | The ledger and balances disagree. Don't continue; run `uv run flask --app app reconcile` to see which rows |
| Browser tests fail: "Executable doesn't exist" | Run `uv run playwright install chromium` |

## 8. Where data lives

- Database: `instance/stocksense.db` (SQLite), or `DATABASE_URL` for PostgreSQL.
- Uploaded photos and bills: `instance/uploads/`.
- Secrets: `.env`, which is ignored by Git.

Back up the `instance/` folder to keep your data.
