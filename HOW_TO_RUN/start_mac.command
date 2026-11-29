#!/usr/bin/env bash
# Double-click on macOS to start StockSense at http://127.0.0.1:5050
# (first run installs dependencies; close this window or press Ctrl+C to stop).
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
( sleep 6 && open "http://127.0.0.1:5050" ) &
./scripts/run_mvp.sh "$@"
