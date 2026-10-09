#!/usr/bin/env bash
set -euo pipefail

# Run only after the user/operator has placed this package and selected a local
# predictions.jsonl source on the Ohio host. No remote action is performed here.
OBS_DIR="${LIQ_OBSERVE_DIR:-/home/ubuntu/ohio_research/liq-l1-T001-final/data}"
PYTHON="${LIQ_PYTHON:-${OBS_DIR}/../.venv/bin/python}"
[[ -x "${PYTHON}" ]] || { echo "LIQ_PYTHON virtualenv interpreter is unavailable" >&2; exit 2; }
PREDICTIONS="${LIQ_PREDICTIONS:-${OBS_DIR}/predictions.jsonl}"
SHADOW_EVENTS="${LIQ_SHADOW_EVENTS:-${OBS_DIR}/events.jsonl}"
SOURCE_HB="${LIQ_SOURCE_HEARTBEAT:-${OBS_DIR}/heartbeat.json}"
QUOTES="${LIQ_GAS_ETH_QUOTES:-${OBS_DIR}/gas-eth-quotes.json}"
mkdir -p "${OBS_DIR}"
CALL_ARGS=()
RPC_ARGS=(--rpc-budget-rps "${LIQ_RPC_BUDGET_RPS:-1.5}")
CLOCK_OBSERVATIONS="${LIQ_CLOCK_OBSERVATIONS:-${OBS_DIR}/clock-observations.jsonl}"
CLOCK_CALIBRATION="${LIQ_CLOCK_CALIBRATION:-${OBS_DIR}/clock-calibration.json}"
[[ -f "${CLOCK_OBSERVATIONS}" ]] || : > "${CLOCK_OBSERVATIONS}"
CLOCK_OBSERVATIONS_OFFSET="$(wc -c < "${CLOCK_OBSERVATIONS}" | tr -d " ")"
CALLS="${LIQ_CALLS_JSONL:-${OBS_DIR}/calls.jsonl}"
CALL_ARGS+=(--rpc-gate-path "${OBS_DIR}/rpc-rate.lock")
if [[ "${LIQ_ENABLE_ETH_CALL:-0}" == "1" ]]; then
  : "${LIQ_ETH_CALL_RPS:?set LIQ_ETH_CALL_RPS within the parent-approved RPC budget}"
  : "${LIQ_RUNTIME_ARTIFACT:?set the reviewed LiqWsNet Foundry artifact path}"
  RPC_ARGS+=(--enable-eth-call --eth-call-rps "${LIQ_ETH_CALL_RPS}")
  CALL_ARGS+=(--runtime-artifact "${LIQ_RUNTIME_ARTIFACT}")
fi
mkdir -p "${OBS_DIR}"
[[ -f "${PREDICTIONS}" ]] || { echo "fresh prediction input missing" >&2; exit 2; }
[[ -f "${SHADOW_EVENTS}" ]] || : > "${SHADOW_EVENTS}"
PREDICTION_OFFSET="$(wc -c < "${PREDICTIONS}" | tr -d " ")"
EVENT_OFFSET="$(wc -c < "${SHADOW_EVENTS}" | tr -d " ")"
RUN_STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
export RUN_STARTED PREDICTION_OFFSET EVENT_OFFSET CLOCK_OBSERVATIONS_OFFSET OBS_DIR CLOCK_OBSERVATIONS CLOCK_CALIBRATION
"${PYTHON}" -c 'import hashlib,json,os,sys; p,e=sys.argv[1:3]; row={"started_utc":os.environ["RUN_STARTED"],"prediction_offset_bytes":int(os.environ["PREDICTION_OFFSET"]),"event_offset_bytes":int(os.environ["EVENT_OFFSET"]),"clock_observations_offset_bytes":int(os.environ["CLOCK_OBSERVATIONS_OFFSET"]),"clock_observations_path":os.environ["CLOCK_OBSERVATIONS"],"clock_calibration_path":os.environ["CLOCK_CALIBRATION"],"clock_max_uncertainty_ms":1000,"max_lateness_ms":250,"prediction_sha256":hashlib.sha256(open(p,"rb").read()).hexdigest(),"events_sha256":hashlib.sha256(open(e,"rb").read()).hexdigest(),"acceptance_window_seconds":21600,"mode":"ZERO_SEND_REAL_INPUTS","ntp_evidence":"chronyc tracking; read-only"}; f=open(os.path.join(os.environ["OBS_DIR"],"run-start.json"),"x"); json.dump(row,f,sort_keys=True); f.write("\n"); f.close()' "${PREDICTIONS}" "${SHADOW_EVENTS}"
: "${LIQ_GAS_LIMIT:=1200000}"
[[ "${LIQ_GAS_LIMIT}" =~ ^[0-9]+$ ]] || { echo "LIQ_GAS_LIMIT must be an integer" >&2; exit 2; }
LIQ_GAS_CALIBRATION_STATUS="${LIQ_GAS_CALIBRATION_STATUS:-CALIBRATION_PENDING}"
[[ "${LIQ_GAS_CALIBRATION_STATUS}" == "CALIBRATION_PENDING" || "${LIQ_GAS_CALIBRATION_STATUS}" == "REVIEWED" ]] || { echo "invalid LIQ_GAS_CALIBRATION_STATUS" >&2; exit 2; }
: "${LIQ_MIN_PROFIT_USDG:?set the reviewed minimum profit in raw USDG units}"
: "${LIQ_CONTRACT_ADDRESS:?set the reviewed executor/state-override address}"
"${PYTHON}" -m bot.liq_wsnet.adapter \
  --predictions "${PREDICTIONS}" \
  --rpc-rps "${LIQ_RPC_BUDGET_RPS:-1.5}" \
  --rpc-gate-path "${OBS_DIR}/rpc-rate.lock" \
  --source-heartbeat "${SOURCE_HB}" \
  --source-events "${SHADOW_EVENTS}" \
  --clock-observations "${CLOCK_OBSERVATIONS}" \
  --clock-calibration "${CLOCK_CALIBRATION}" \
  --clock-observations-offset "${CLOCK_OBSERVATIONS_OFFSET}" \
  --initial-prediction-offset "${PREDICTION_OFFSET}" \
  --initial-event-offset "${EVENT_OFFSET}" \
  --quotes "${QUOTES}" \
  --calls "${CALLS}" \
  --events "${OBS_DIR}/adapter-events.jsonl" \
  --heartbeat "${OBS_DIR}/adapter-heartbeat.jsonl" \
  --contract-address "${LIQ_CONTRACT_ADDRESS}" \
  --min-profit-usdg "${LIQ_MIN_PROFIT_USDG}" \
  --gas-limit "${LIQ_GAS_LIMIT}" \
  --gas-calibration-status "${LIQ_GAS_CALIBRATION_STATUS}" \
  --duration-seconds 21600 \
  --poll-seconds 1 \
  > "${OBS_DIR}/adapter.stdout.log" 2>&1 &
ADAPTER_PID=$!
trap 'kill "$ADAPTER_PID" 2>/dev/null || true; wait "$ADAPTER_PID" 2>/dev/null || true' INT TERM
CALL_ARGS+=(--calls "${CALLS}")
CALL_ARGS+=(--contract-address "${LIQ_CONTRACT_ADDRESS}")
"${PYTHON}" -m bot.liq_wsnet.cli \
  --predictions "${PREDICTIONS}" \
  "${CALL_ARGS[@]}" \
  --events "${OBS_DIR}/timer-events.jsonl" \
  --heartbeat "${OBS_DIR}/heartbeat.jsonl" \
  --clock-calibration "${CLOCK_CALIBRATION}" \
  --clock-observations "${CLOCK_OBSERVATIONS}" \
  --clock-observations-offset "${CLOCK_OBSERVATIONS_OFFSET}" \
  --guard-state "${OBS_DIR}/guard-state.jsonl" \
  --live-stop "${OBS_DIR}/LIVE_STOP" \
  --duration-seconds 21600 \
  --poll-seconds 1 \
  --daily-gas-budget-usd 2 \
  --event-limit 3 \
  --offset "${PREDICTION_OFFSET}" \
  --failure-limit 3 \
  --nonce-accounts "${LIQ_NONCE_ACCOUNTS:-1}" \
  --quote-max-age-seconds 60 \
  "${RPC_ARGS[@]}" \
  > "${OBS_DIR}/timer.stdout.log" 2>&1 &
TIMER_PID=$!
export ADAPTER_PID TIMER_PID
"${PYTHON}" -c 'import json,os; row={"adapter_pid":int(os.environ["ADAPTER_PID"]),"timer_pid":int(os.environ["TIMER_PID"]),"coordinator_pid":os.getppid(),"duration_seconds":21600,"command":"python -m bot.liq_wsnet.adapter + python -m bot.liq_wsnet.cli (zero-send; dispatch disabled)"}; f=open(os.path.join(os.environ["OBS_DIR"],"run-processes.json"),"x"); json.dump(row,f,sort_keys=True); f.write("\n"); f.close()'
wait "$TIMER_PID"
wait "$ADAPTER_PID"
echo "C2_AUDIT_STATUS=NOT_RUN_WINDOW_AUDITOR_REQUIRED"
