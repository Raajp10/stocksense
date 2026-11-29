#!/usr/bin/env bash
# Start StockSense on a NEW demo database seeded for today, so the 14-day reorder
# history is current on demo day. Your normal instance/stocksense.db is untouched.
#   ./HOW_TO_RUN/fresh_demo.sh            -> start server on port 5050
#   ./HOW_TO_RUN/fresh_demo.sh --check    -> prepare only
set -euo pipefail
cd "$(dirname "$0")/.."
DAY="$(date +%F)"
# Relative SQLite paths are stored inside instance/. Env vars override .env values.
export DATABASE_URL="sqlite:///demo-${DAY}.db"
echo "Using demo database instance/demo-${DAY}.db"
exec ./scripts/run_mvp.sh "$@"
