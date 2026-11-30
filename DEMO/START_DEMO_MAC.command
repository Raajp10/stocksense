#!/usr/bin/env bash
# StockSense class demo, one click (macOS): double-click this file.
# Creates a fresh demo store for today (your normal data is untouched), starts the app,
# opens Chrome at the login page and opens the demo bills folder. Ctrl+C or close to stop.
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
clear
echo "=============================================="
echo "   StockSense - class demo"
echo "=============================================="
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed. Paste this in Terminal, then double-click again:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  read -r -p "Press Enter to close." _; exit 1
fi
PORT=5050
while lsof -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; do PORT=$((PORT+1)); done
DAY="$(date +%F)"
export DATABASE_URL="sqlite:///demo-${DAY}.db"     # fresh store dated today -> reorder numbers are current
echo "Preparing (first run downloads packages, about 1-2 minutes)..."
uv sync --frozen -q || { read -r -p "Setup failed. Press Enter to close." _; exit 1; }
uv run python scripts/run_mvp.py --check >/dev/null || { read -r -p "Setup failed. Press Enter to close." _; exit 1; }
OWNER=$(grep '^DEMO_OWNER_PASSWORD=' .env | cut -d= -f2-)
STAFF=$(grep '^DEMO_STAFF_PASSWORD=' .env | cut -d= -f2-)
echo
echo "  Open:   http://127.0.0.1:${PORT}"
echo "  Owner:  owner@stocksense.test   password: ${OWNER}"
echo "  Staff:  staff@stocksense.test   password: ${STAFF}"
if grep -q '^GEMINI_API_KEY=.\+' .env; then echo "  Google Gemini: key found (Ask: $(grep '^ASK_PROVIDER=' .env | tail -1 | cut -d= -f2), bills: $(grep '^BILL_GEMINI=' .env | tail -1 | cut -d= -f2))"
else echo "  Google Gemini: off (optional, see HOW_TO_RUN/README.md section 5)"; fi
echo "  Demo bills: DEMO/bills   |   Script: DEMO/DEMO_SCRIPT.md"
echo
echo "  Keep this window open during the demo. Press Ctrl+C to stop."
echo "=============================================="
(
  for _ in $(seq 1 180); do curl -fs "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 && break; sleep 1; done
  open -a "Google Chrome" "http://127.0.0.1:${PORT}/login" 2>/dev/null || open "http://127.0.0.1:${PORT}/login"
  open DEMO/bills
) &
exec uv run python scripts/run_mvp.py --port "$PORT"
