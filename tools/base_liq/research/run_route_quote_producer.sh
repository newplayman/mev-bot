#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"
exec "$PY" "$ROOT/tools/base_liq/research/route_quote_producer.py" \
  --runtime-dir "${C112_RUNTIME_DIR:-$HOME/base/c112/run_7d/runtime}" \
  --registry-output "${C112_COLLATERAL_REGISTRY:-$HOME/base/c112/opportunities/collateral_registry.json}" \
  --quotes-output "${C112_ROUTE_QUOTES:-$HOME/base/c112/route_quotes.jsonl}" \
  --pool-cache "${C112_POOL_CACHE:-$HOME/base/c112/opportunities/pool_cache.json}" \
  --interval-s "${C112_QUOTE_INTERVAL_S:-1800}" --max-rps "${C112_QUOTE_MAX_RPS:-3}" \
  ${C112_QUOTE_ONCE:+--once}
