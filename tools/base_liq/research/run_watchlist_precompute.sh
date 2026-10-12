#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="python3"
fi
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"

exec "$PY" "$ROOT/tools/base_liq/research/watchlist_precompute.py" "$@"
