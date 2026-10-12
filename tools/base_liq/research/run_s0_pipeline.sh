#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="python3"
fi
export PYTHONPATH="$ROOT/tools/base_liq${PYTHONPATH:+:$PYTHONPATH}"

BASE_DIR="${BASE_DIR:-$HOME/base/c112}"
SECRETS_DIR="${SECRETS_DIR:-$HOME/base/secrets}"

exec "$PY" "$ROOT/tools/base_liq/research/s0_pipeline.py" \
  --with-watchlist \
  --observer "$BASE_DIR/run_7d/out/positions_liq.jsonl" \
  --offset-file "$BASE_DIR/s0/positions_offset.json" \
  --pricer-cache "$BASE_DIR/s0/pricer_cache.jsonl" \
  --watchlist-cache "$BASE_DIR/s0/watchlist_cache.jsonl" \
  --candidates "$BASE_DIR/s0/candidates.jsonl" \
  --loop-stats "$BASE_DIR/s0/loop_stats.jsonl" \
  --heartbeat "$BASE_DIR/s0/candidate_loop_heartbeat.json" \
  --watchlist-heartbeat "$BASE_DIR/s0/watchlist_heartbeat.json" \
  --stop-file "$SECRETS_DIR/S0_STOP" \
  --registry "$BASE_DIR/opportunities/collateral_registry.json" \
  --pool-cache "$BASE_DIR/s0/pool_cache.json" \
  --rpc-log "$BASE_DIR/s0/rpc_log.json" \
  --checkpoint-dir "$BASE_DIR/s0/checkpoints" \
  --poll-interval 2.0 \
  --watchlist-interval 300.0 \
  --watchlist-requests-per-round 150 \
  --max-quote-age-blocks 5 \
  "$@"
