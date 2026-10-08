#!/usr/bin/env bash
# start_t009_runtime.sh -- Start T009 Shadowfill Runtime in foreground or detached background with nohup
set -euo pipefail

BASE_DIR="/data/census_work/T009_shadowfill"
PID_FILE="${BASE_DIR}/runtime.pid"
LOG_FILE="${BASE_DIR}/logs/runtime.log"
HEALTH_FILE="/data/census_work/health.json"
P4_MARKER="/tmp/p4_window.lock"
CATALOG_FILE="${BASE_DIR}/config/primary_explicit_standard_v3_catalog.json"
DURATION=10800  # Strict >= 10800s (3 hours)

# 1. P4 lock check
if [ -f "${P4_MARKER}" ]; then
    echo "ERROR: P4 window active (${P4_MARKER} exists). Cannot start T009 shadowfiller."
    exit 1
fi

# 2. Disk space check (> 15% free)
FREE_KB=$(df -k /data | tail -1 | awk '{print $4}')
TOTAL_KB=$(df -k /data | tail -1 | awk '{print $2}')
FREE_RATIO=$(awk "BEGIN {print ${FREE_KB}/${TOTAL_KB}}")
if (( $(awk "BEGIN {print (${FREE_RATIO} < 0.15)}") )); then
    echo "ERROR: Disk free ratio ${FREE_RATIO} < 0.15 on /data. Stoppping."
    exit 1
fi

# 3. Single instance check
if [ -f "${PID_FILE}" ]; then
    PID=$(cat "${PID_FILE}")
    if ps -p "${PID}" > /dev/null 2>&1; then
        echo "ERROR: T009 Shadowfiller already running with PID ${PID}."
        exit 1
    else
        rm -f "${PID_FILE}"
    fi
fi

# 4. Check that no second engine is started
if pgrep -f "t007_engine" > /dev/null 2>&1; then
    echo "NOTICE: T007 engine is running. T009 will run as independent nice read-only collector."
fi

echo "==> Starting T009 Shadowfiller Runtime (nice 19, duration=${DURATION}s)..."
nice -n 19 nohup python3 "${BASE_DIR}/bin/t009_shadowfiller.py" run \
    --catalog-file "${CATALOG_FILE}" \
    --out-dir "${BASE_DIR}" \
    --health-file "${HEALTH_FILE}" \
    --p4-marker "${P4_MARKER}" \
    --duration "${DURATION}" >> "${LOG_FILE}" 2>&1 &

NEW_PID=$!
echo "${NEW_PID}" > "${PID_FILE}"
echo "==> Started with PID: ${NEW_PID}. Logs: ${LOG_FILE}"
