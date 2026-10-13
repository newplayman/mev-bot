#!/bin/bash
set -euo pipefail
B_PARENT="/home/u00/mev-research/nevm/t106_nc"
B_NEW="/home/u00/mev-research/nevm/t106_nc/avax_resume_20261013T1200Z"

# 1. Preflight assertion checks
[[ -d "$B_PARENT/avax_data" ]] || { echo "ERROR: avax_data missing" >&2; exit 1; }
[[ -f "$B_PARENT/avax_data/request_ledger.json" ]] || { echo "ERROR: ledger missing" >&2; exit 1; }
USED=$(grep -o '"requests_used":[ ]*[0-9]*' "$B_PARENT/avax_data/request_ledger.json" | grep -o '[0-9]*')
[[ "$USED" -eq 40000 ]] || { echo "ERROR: expected requests_used=40000, got $USED" >&2; exit 1; }

# Initialize rate_gate.json
START_UTC=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
cat << JSONEOF > "$B_NEW/rate_gate.json"
{
  "consecutive_429_403": 0,
  "status": "OK",
  "paused": false,
  "last_endpoint_alias": null,
  "last_status_code": null,
  "last_update_utc": "$START_UTC"
}
JSONEOF

export NC_RATE_GATE_FILE="$B_NEW/rate_gate.json"
ulimit -v 3145728

# Execute resume background job
EXACT_CMD="/usr/bin/python3 -u $B_NEW/code_avax/tools/onchain_research/nc_launch.py --plan $B_PARENT/avax_plan.json --data-dir $B_PARENT/avax_data --max-hours 14.0 --max-requests 55000 --max-bytes 3221225472"

nohup nice -n 10 $EXACT_CMD > "$B_NEW/resume.log" 2>&1 &
PID=$!
PGID=$(ps -o pgid= -p "$PID" | tr -d ' ')

# Start background guard
nohup /usr/bin/python3 "$B_NEW/guard.py" "$PID" > "$B_NEW/guard.log" 2>&1 &
GUARD_PID=$!

# Save JOB.json
cat << JOBEOF > "$B_NEW/JOB.json"
{
  "status": "STARTED",
  "pid": $PID,
  "pgid": $PGID,
  "guard_pid": $GUARD_PID,
  "start_utc": "$START_UTC",
  "ledger_start": 40000,
  "max_requests": 55000,
  "max_hours": 14.0,
  "max_bytes": 3221225472,
  "workers": 1,
  "gate_file": "$B_NEW/rate_gate.json",
  "resume_log": "$B_NEW/resume.log",
  "exact_cmd": "$EXACT_CMD",
  "parent_dir": "$B_PARENT",
  "job_dir": "$B_NEW"
}
JOBEOF

echo "Job launched with PID=$PID PGID=$PGID GuardPID=$GUARD_PID"
