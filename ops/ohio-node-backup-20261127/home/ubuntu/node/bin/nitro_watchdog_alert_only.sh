#!/usr/bin/env bash
# ==============================================================================
# nitro_watchdog_alert_only.sh - Robinhood Chain Nitro Node Liveness Watchdog (Alert Only)
# Checks local RPC progress every 2 minutes. If stalled for >5m, LOGS CRITICAL ALERT ONLY.
# DOES NOT EXECUTE ANY SYSTEMCTL RESTART OR START. Manual intervention required.
# ==============================================================================

set -u

STATE_FILE="/home/ubuntu/node/watchdog_state.txt"
LOG_TAG="nitro-watchdog"
RPC_URL="http://127.0.0.1:8547"
MAX_STALL_FAILS=3  # 3 checks * 2 mins = 6 minutes

# 1. Check if nitro container is running
CONTAINER_ID=$(docker ps -q -f name=^nitro$)
if [ -z "$CONTAINER_ID" ]; then
    # Container is not running, systemd service manager handles crash recovery
    exit 0
fi

# 2. Query block number with a 5-second timeout
RESP=$(curl -s -m 5 -X POST -H "Content-Type: application/json" \
    --data '{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}' \
    "$RPC_URL" 2>/dev/null || true)

CURRENT_HEX=$(echo "$RESP" | jq -r '.result // empty' 2>/dev/null || true)

NOW=$(date +%s)

# Read previous state: LAST_TS:LAST_BLOCK:FAIL_COUNT
if [ -f "$STATE_FILE" ]; then
    IFS=':' read -r LAST_TS LAST_BLOCK FAIL_COUNT < "$STATE_FILE"
    LAST_TS=${LAST_TS:-0}
    LAST_BLOCK=${LAST_BLOCK:-0}
    FAIL_COUNT=${FAIL_COUNT:-0}
else
    LAST_TS=0
    LAST_BLOCK=0
    FAIL_COUNT=0
fi

if [ -n "$CURRENT_HEX" ] && [ "$CURRENT_HEX" != "null" ]; then
    CURRENT_BLOCK=$(( CURRENT_HEX ))
    if [ "$CURRENT_BLOCK" -gt "$LAST_BLOCK" ]; then
        # Normal forward progress
        echo "$NOW:$CURRENT_BLOCK:0" > "$STATE_FILE"
        exit 0
    else
        # Block height did not advance
        NEW_FAIL=$(( FAIL_COUNT + 1 ))
        echo "$NOW:$CURRENT_BLOCK:$NEW_FAIL" > "$STATE_FILE"
        logger -t "$LOG_TAG" "WARN: Nitro block unchanged at $CURRENT_BLOCK (fail_count=$NEW_FAIL/$MAX_STALL_FAILS)"
    fi
else
    # RPC unresponsive
    NEW_FAIL=$(( FAIL_COUNT + 1 ))
    echo "$NOW:$LAST_BLOCK:$NEW_FAIL" > "$STATE_FILE"
    logger -t "$LOG_TAG" "WARN: Nitro RPC unresponsive (fail_count=$NEW_FAIL/$MAX_STALL_FAILS)"
fi

# Check if exceeded maximum stall limit (ALERT ONLY - NO RESTART)
if [ "$NEW_FAIL" -ge "$MAX_STALL_FAILS" ]; then
    logger -t "$LOG_TAG" "CRITICAL: Nitro stalled for >5 minutes! ALERT ONLY - Manual intervention required. NOT restarting nitro.service."
    echo "$NOW:$CURRENT_BLOCK:$NEW_FAIL" > "$STATE_FILE"
fi
