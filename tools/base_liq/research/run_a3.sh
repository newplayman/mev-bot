#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"
OUT="${C112_A3_OUT:-$HOME/base/c112/a3/transmits.jsonl}"
mkdir -p "$(dirname "$OUT")"
exec "$PY" "$ROOT/tools/base_liq/research/a3_transmit_positions.py" --rpc "${C112_A3_RPC:-https://mainnet.base.org}" --output "$OUT" --start "${C112_A3_START:-52340933}" --end "${C112_A3_END:-52346290}"
