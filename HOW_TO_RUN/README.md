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

The reorder numbers use the **last 14 completed days** of sales. A database seeded weeks ago has old sales, so the demo numbers drift. On demo day, run:

```sh
./HOW_TO_RUN/fresh_demo.sh
```

This creates a new database `instance/demo-YYYY-MM-DD.db` seeded for today. Your normal database is **not touched**. Then follow `docs/demo-script.md`. Oat milk shows 84 sold in 14 days, 6/day, target 30, stock 8 → **order 22**, the same example as the proposal slide.

## 5. Optional: Ask StockSense with AI

Ask StockSense works **without any AI** by default (`ASK_PROVIDER=builtin` in `.env`). To use a local AI model:

```sh
brew install ollama        # or download it from ollama.com
ollama pull llama3.2
ollama serve               # leave this running
```

Then set `ASK_PROVIDER=ollama` in `.env` and restart the app. For Gemini, set `ASK_PROVIDER=gemini` and `GEMINI_API_KEY=your-key`. If the model fails, the app falls back to the built-in interpreter automatically and shows a notice.

## 5b. Bill scanning models

Bill photos are read offline by PP-OCRv6 small, with PP-OCRv4 as a backup when a bill doesn't add up. Change this with `BILL_OCR_ENGINE` in `.env` (`auto` is the default; `ppocrv6` and `ppocrv4` use one model). The benchmark is in `docs/bill-ocr-benchmark.md`.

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
