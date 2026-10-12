#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"
OUT="${C112_A1_OUT:-$HOME/base/c112/a1/frames.jsonl}"
mkdir -p "$(dirname "$OUT")"
exec "$PY" "$ROOT/tools/base_liq/research/a1_flashblock_order.py" --output "$OUT" --subblocks "${C112_A1_SUBBLOCKS:-200}" --timeout-s "${C112_A1_TIMEOUT_S:-5400}"
