#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BIN="${WORKSPACE_ROOT}/rh_engine/target/release/deps/determinism-f4bc5291e570c69f"
if [ ! -x "$BIN" ]; then
    BIN=$(find "$WORKSPACE_ROOT/rh_engine/target/release/deps" -maxdepth 1 -name "determinism-*" -perm +111 -type f 2>/dev/null | grep -v '\.d$' | head -n 1 || true)
fi

if [ -z "$BIN" ] || [ ! -x "$BIN" ]; then
    echo "ERROR: Test binary not found. Build with cargo test --release --manifest-path rh_engine/Cargo.toml --test determinism --no-run"
    exit 1
fi
echo "[Loaded Loop] Using test binary: $BIN"

TOTAL_RUNS=20
NUM_HOGS=8
HOG_PIDS=()

cleanup() {
    echo "Cleaning up CPU hogs..."
    for pid in "${HOG_PIDS[@]}"; do
        kill -9 "$pid" 2>/dev/null || true
    done
}
trap cleanup EXIT INT TERM

echo "[Loaded Loop] Starting $NUM_HOGS parallel CPU hogs (yes > /dev/null)..."
for i in $(seq 1 "$NUM_HOGS"); do
    yes > /dev/null &
    HOG_PIDS+=($!)
done

# Verify all hogs are running
running_hogs=0
for pid in "${HOG_PIDS[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
        running_hogs=$((running_hogs + 1))
    fi
done
echo "[Loaded Loop] CPU hogs actively running: $running_hogs / $NUM_HOGS"

PASS_COUNT=0
FAIL_COUNT=0
START_ALL=$(date +%s)

echo "[Loaded Loop] Commencing $TOTAL_RUNS consecutive runs under CPU load..."
for i in $(seq 1 "$TOTAL_RUNS"); do
    t_start=$(date +%s)
    set +e
    out=$("$BIN" 2>&1)
    exit_code=$?
    set -e
    t_end=$(date +%s)
    duration=$((t_end - t_start))

    if [ "$exit_code" -eq 0 ]; then
        PASS_COUNT=$((PASS_COUNT + 1))
        status="PASS"
    else
        FAIL_COUNT=$((FAIL_COUNT + 1))
        status="FAIL"
        echo "=== Failure output for run $i ==="
        echo "$out"
        echo "=================================="
    fi
    echo "Run $i/$TOTAL_RUNS: $status in ${duration}s (exit_code=$exit_code)"
done

END_ALL=$(date +%s)
TOTAL_DURATION=$((END_ALL - START_ALL))

cleanup
trap - EXIT INT TERM

VERDICT="FAIL"
if [ "$PASS_COUNT" -eq "$TOTAL_RUNS" ] && [ "$FAIL_COUNT" -eq 0 ]; then
    VERDICT="PASS"
fi

echo "=========================================="
echo "SUMMARY:"
echo "total_runs=$TOTAL_RUNS"
echo "passed=$PASS_COUNT"
echo "failed=$FAIL_COUNT"
echo "total_duration_sec=$TOTAL_DURATION"
echo "verdict=$VERDICT"
echo "=========================================="

if [ "$VERDICT" != "PASS" ]; then
    exit 1
fi
