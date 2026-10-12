#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"
POSITIONS="${C112_OPPORTUNITY_POSITIONS:-$HOME/base/c112/c112a/run_7d/out/positions_liq.jsonl}"
QUOTES="${C112_OPPORTUNITY_QUOTES:-$HOME/base/c112/route_quotes.jsonl}"
REGISTRY="${C112_COLLATERAL_REGISTRY:-$ROOT/tools/base_liq/research/collateral_registry.initial.json}"
OUTPUT="${C112_OPPORTUNITY_OUTPUT:-$HOME/base/c112/opportunities/templates.jsonl}"
mkdir -p "$(dirname "$OUTPUT")"
exec "$PY" "$ROOT/tools/base_liq/research/opportunity_generator.py" \
  --positions "$POSITIONS" --quotes "$QUOTES" --registry "$REGISTRY" --output "$OUTPUT" \
  --max-quote-age-blocks "${C112_MAX_QUOTE_AGE_BLOCKS:-2}"
