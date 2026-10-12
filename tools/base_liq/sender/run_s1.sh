#!/usr/bin/env bash
set -euo pipefail
PYTHON="${C112_PYTHON:-$HOME/base/c112p/venv/bin/python}"
exec "$PYTHON" "$(dirname "$0")/sender.py" --config "$HOME/base/c112-s1/config.json" \
  --opportunities "$HOME/base/c112-s1/opportunities.jsonl" "$@"
