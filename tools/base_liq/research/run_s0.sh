#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
KEY="${C112_S0_KEY_FILE:-$HOME/base/secrets/probe_key}"
IN="${C112_S0_INPUT:-$HOME/base/c112/s0/candidates.jsonl}"
OUT="${C112_S0_OUT:-$HOME/base/c112/s0/signed.jsonl}"
mkdir -p "$(dirname "$OUT")"
exec "$PY" "$ROOT/tools/base_liq/research/s0_shadow_sign.py" --key-file "$KEY" --input "$IN" --output "$OUT"
