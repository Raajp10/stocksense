#!/usr/bin/env bash
# Double-click on macOS to start StockSense at http://127.0.0.1:5050
# (first run installs dependencies; close this window or press Ctrl+C to stop).
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# Open the browser only once the server answers (first run installs packages first).
( for _ in $(seq 1 180); do curl -fs http://127.0.0.1:5050/health >/dev/null 2>&1 && break; sleep 1; done; open "http://127.0.0.1:5050/login" ) &
./scripts/run_mvp.sh "$@"
