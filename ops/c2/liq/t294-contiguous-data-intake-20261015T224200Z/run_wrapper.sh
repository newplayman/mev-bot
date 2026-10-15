#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-$SCRIPT_DIR}"
LOG_FILE="$OUT_DIR/run.log"
ENDPOINT="${2:-http://127.0.0.1:8547}"

echo "=== Contiguous Family Capture Collector Runner ==="
echo "Starting collector at $(date -u +'%Y-%m-%dT%H:%M:%SZ')"
echo "Target OUT_DIR: $OUT_DIR"
echo "Target ENDPOINT: $ENDPOINT"
echo "PID: $$"

# Ensure nice 10
renice -n 10 $$ >/dev/null 2>&1 || true

exec nice -n 10 python3 "$SCRIPT_DIR/collector.py" \
    --out-dir "$OUT_DIR" \
    --endpoint "$ENDPOINT" \
    --max-duration-s 1080 2>&1 | tee -a "$LOG_FILE"
