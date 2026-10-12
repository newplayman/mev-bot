#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112_PYTHON:-$HOME/base/c112p/venv/bin/python}"
exec "$PY" "$ROOT/tools/base_liq/sender/reconcile_daily.py" \
  --config "$HOME/base/c112-s1/config.json" --work-dir "$HOME/base/c112-s1" "$@"
