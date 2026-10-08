#!/usr/bin/env bash
# Stop only the exact local SSH launcher recorded by start_node_shadow.sh.
set -euo pipefail
SESSION_DIR="${1:-}"
if [ -z "${SESSION_DIR}" ]; then echo "Usage: $0 <session_directory>"; exit 1; fi
PID_FILE="${SESSION_DIR}/node_shadow.pid"
IDENTITY_FILE="${SESSION_DIR}/node_shadow.identity.json"
STOPPED_FILE="${SESSION_DIR}/node_shadow.stopped.json"
if [ ! -f "${PID_FILE}" ] || [ ! -f "${IDENTITY_FILE}" ]; then
    echo "ERROR: [AUDIT_FILE_MISSING] PID or identity record missing."; exit 2
fi
SHADOW_PID="$(tr -d '[:space:]' < "${PID_FILE}")"
case "${SHADOW_PID}" in ''|*[!0-9]*) echo "ERROR: [INVALID_PID_FILE]"; exit 2;; esac

read_identity() {
    python3 - "${IDENTITY_FILE}" "$1" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    d = json.load(f)
v = d.get(sys.argv[2])
if not isinstance(v, str) or not v:
    raise SystemExit("missing identity field: " + sys.argv[2])
print(v)
PY
}
process_alive() {
    kill -0 "${SHADOW_PID}" 2>/dev/null || return 1
    local state
    state="$(ps -p "${SHADOW_PID}" -o stat= 2>/dev/null | tr -d '[:space:]')"
    case "${state}" in Z*|'') return 1;; esac
    return 0
}
verify_identity() {
    local owner started command
    owner="$(ps -p "${SHADOW_PID}" -o user= 2>/dev/null | awk '{$1=$1; print}')" || return 1
    started="$(ps -p "${SHADOW_PID}" -o lstart= 2>/dev/null | sed 's/^ *//;s/ *$//')" || return 1
    command="$(ps -p "${SHADOW_PID}" -o command= 2>/dev/null | sed 's/^ *//;s/ *$//')" || return 1
    if [ -z "${owner}" ] || [ "${owner}" != "${EXPECTED_OWNER}" ] ||
       [ "${started}" != "${EXPECTED_START}" ] || [ "${command}" != "${EXPECTED_COMMAND}" ]; then
        echo "ERROR: [PID_IDENTITY_MISMATCH] pid=${SHADOW_PID} owner=${owner} start=${started} command=${command}" >&2
        return 1
    fi
}

if ! process_alive; then
    ACTION="ALREADY_EXITED"
else
    EXPECTED_OWNER="$(read_identity process_owner)"
    EXPECTED_START="$(read_identity process_started)"
    EXPECTED_COMMAND="$(read_identity process_command)"
    verify_identity || exit 3
    # Recheck all identity components immediately before the signal.
    process_alive || ACTION="ALREADY_EXITED"
    if [ "${ACTION:-}" != "ALREADY_EXITED" ]; then
        verify_identity || exit 3
        kill -TERM "${SHADOW_PID}"
        ACTION="SIGTERM_SENT"
        for _ in $(seq 1 10); do
            process_alive || break
            sleep 1
        done
        if process_alive; then
            verify_identity || exit 3
            process_alive || ACTION="EXITED_DURING_RECHECK"
            if [ "${ACTION}" != "EXITED_DURING_RECHECK" ]; then
                verify_identity || exit 3
                kill -KILL "${SHADOW_PID}"
                ACTION="SIGKILL_SENT_AFTER_IDENTITY_RECHECK"
            fi
        else
            ACTION="STOPPED_AFTER_SIGTERM"
        fi
    fi
fi

python3 - "${STOPPED_FILE}" "${SHADOW_PID}" "${ACTION:-ALREADY_EXITED}" <<'PY'
import json, sys, time
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump({"stopped_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "pid": int(sys.argv[2]), "action": sys.argv[3],
               "identity_rechecked_before_each_signal": True,
               "audit_files_retained": True}, f, indent=2)
    f.write("\n")
PY
echo "STATUS: ${ACTION:-ALREADY_EXITED}; PID and identity audit files retained."
