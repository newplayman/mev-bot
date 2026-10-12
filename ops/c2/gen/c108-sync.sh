#!/usr/bin/env bash
# tools/onchain_research/c108_sync_predictions.sh
# Syncs C108 shadow predictions from AMD host to Mac local research directory.
# Strict rule: append-only, NO --delete.
# 2026-10-12 C025: failures are no longer swallowed — each failed pull logs a FAIL line;
# OK->FAIL and FAIL->OK transitions t2-notify once; heartbeat is written only after a fully successful pass.

set -uo pipefail

REMOTE_HOST="${REMOTE_HOST:-d3-111-claude}"
REMOTE_WORK_DIR="${REMOTE_WORK_DIR:-/home/d3/mev-research/gen/c108_wsnet_shadow}"
LOCAL_DEST_DIR="${LOCAL_DEST_DIR:-/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c108}"
SYNC_LOG="${SYNC_LOG:-$LOCAL_DEST_DIR/sync.log}"
HEARTBEAT="${HEARTBEAT:-$LOCAL_DEST_DIR/sync_heartbeat.json}"
NOTIFY="${NOTIFY:-/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify}"
STATE=unknown

mkdir -p "$LOCAL_DEST_DIR"
# Create empty outputs up front so freshness guards see the files even before the first pull.
touch "$LOCAL_DEST_DIR/predicted_times.jsonl" "$LOCAL_DEST_DIR/eval.jsonl" "$LOCAL_DEST_DIR/hourly_summary.json"

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# Returns 0 ok, 2 remote file absent (not yet produced; logged ABSENT, not a failure), 1 real failure (logged FAIL).
pull() {
    local err rc
    err=$(rsync -az --inplace "${REMOTE_HOST}:${REMOTE_WORK_DIR}/$1" "${LOCAL_DEST_DIR}/" 2>&1 >/dev/null); rc=$?
    [[ $rc -eq 0 ]] && return 0
    if [[ $rc -eq 23 && $err == *"link_stat"*"No such file or directory"* ]]; then
        ABSENT+=("$1"); return 2
    fi
    echo "[$(now)] FAIL $1 rc=$rc: ${err//$'\n'/ }" >> "$SYNC_LOG"
    return 1
}

sync_once() {
    local failed=0 rc
    ABSENT=()
    pull predicted_times.jsonl; [[ $? -eq 1 ]] && failed=1
    pull eval.jsonl; [[ $? -eq 1 ]] && failed=1
    pull out/hourly_summary.json; rc=$?
    if [[ $rc -eq 2 ]]; then pull hourly_summary.json; rc=$?; fi
    [[ $rc -ne 0 ]] && failed=1
    if [[ $failed -eq 0 ]]; then
        printf '{"ts_utc":"%s","status":"ok","remote_absent":"%s"}\n' "$(now)" "${ABSENT[*]:-}" > "$HEARTBEAT"
        [[ $STATE == fail ]] && T2_NAME="${T2_NAME:-cgen}" "$NOTIFY" "[DONE] c108-sync 恢复 $(now)" >/dev/null 2>&1
        STATE=ok
    else
        [[ $STATE != fail ]] && T2_NAME="${T2_NAME:-cgen}" "$NOTIFY" "[BLOCKED] c108-sync 拉取失败 $(now)，见 $SYNC_LOG" >/dev/null 2>&1
        STATE=fail
    fi
    return $failed
}

if [[ "${1:-}" == "--once" || "${1:-}" == "-1" ]]; then
    echo "[$(now)] Running single sync iteration..."
    sync_once; rc=$?
    echo "[$(now)] Single sync completed rc=$rc."
    exit $rc
fi

echo "[$(now)] Starting continuous sync loop (every 2s)..."
while true; do
    sync_once
    sleep 2
done
