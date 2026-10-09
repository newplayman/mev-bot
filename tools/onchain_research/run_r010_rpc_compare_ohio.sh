#!/usr/bin/env bash
set -euo pipefail

RUN_ID="${1:?pass UTC id YYYYMMDDTHHMMSSZ}"
if [[ ! "$RUN_ID" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]; then
  printf '%s\n' 'invalid run id' >&2
  exit 64
fi

TASK_ROOT="$HOME/ohio_research/liq-r010-rpc-$RUN_ID"
RAW_DIR="$TASK_ROOT/raw"
START_EPOCH="$(date -u +%s.%N)"
export R010_TASK_START_EPOCH="$START_EPOCH"

# GNU timeout creates a task-only process group; only this Python runner and its source-loader child are signaled.
# SSH stays foreground. The outer 30-minute hard wall leaves five seconds for the runner's own flush.
exec timeout --signal=TERM --kill-after=0.1s 1800s python3 "$TASK_ROOT/r010_rpc_compare.py" \
  --main-file "$HOME/rh/secrets.env" \
  --shadow-file "$HOME/rh/rh_shadow_secrets.env" \
  --alchemy-file "$HOME/rh/secrets/rpc_bench.env" \
  --raw-dir "$RAW_DIR" \
  --duration-seconds 1800
