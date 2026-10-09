#!/usr/bin/env bash
set -euo pipefail

# Run only after the user/operator has placed this package and selected a local
# predictions.jsonl source on the Ohio host. No remote action is performed here.
OBS_DIR="${LIQ_OBSERVE_DIR:-/opt/liq-wsnet-observation}"
PREDICTIONS="${LIQ_PREDICTIONS:-${OBS_DIR}/predictions.jsonl}"
SHADOW_EVENTS="${LIQ_SHADOW_EVENTS:-${OBS_DIR}/events.jsonl}"
SOURCE_HB="${LIQ_SOURCE_HEARTBEAT:-${OBS_DIR}/heartbeat.json}"
QUOTES="${LIQ_GAS_ETH_QUOTES:-${OBS_DIR}/gas-eth-quotes.json}"
CALL_ARGS=()
RPC_ARGS=(--rpc-budget-rps "${LIQ_RPC_BUDGET_RPS:-0}")
CALLS="${LIQ_CALLS_JSONL:-${OBS_DIR}/calls.jsonl}"
if [[ "${LIQ_ENABLE_ETH_CALL:-0}" == "1" ]]; then
  : "${LIQ_ETH_CALL_RPS:?set LIQ_ETH_CALL_RPS within the parent-approved RPC budget}"
  : "${LIQ_EXPECTED_RUNTIME_CODE_HASH:?set the independently reviewed runtime hash}"
  : "${LIQ_EXPECTED_OWNER_ADDRESS:?set the independently reviewed owner address}"
  RPC_ARGS+=(--enable-eth-call --eth-call-rps "${LIQ_ETH_CALL_RPS}")
  CALL_ARGS+=(--expected-runtime-code-hash "${LIQ_EXPECTED_RUNTIME_CODE_HASH}"
              --expected-owner-address "${LIQ_EXPECTED_OWNER_ADDRESS}")
fi
mkdir -p "${OBS_DIR}"
python3 -m bot.liq_wsnet.adapter \
  --predictions "${PREDICTIONS}" \
  --source-heartbeat "${SOURCE_HB}" \
  --source-events "${SHADOW_EVENTS}" \
  --quotes "${QUOTES}" \
  --calls "${CALLS}" \
  --events "${OBS_DIR}/adapter-events.jsonl" \
  --heartbeat "${OBS_DIR}/adapter-heartbeat.jsonl" \
  --contract-address "${LIQ_CONTRACT_ADDRESS:-}" \
  --min-profit-usdg "${LIQ_MIN_PROFIT_USDG:-0}" \
  --duration-seconds 21600 \
  --poll-seconds 1 \
  > "${OBS_DIR}/adapter.stdout.log" 2>&1 &
ADAPTER_PID=$!
trap 'kill "$ADAPTER_PID" 2>/dev/null || true; wait "$ADAPTER_PID" 2>/dev/null || true' INT TERM
CALL_ARGS+=(--calls "${CALLS}")
if [[ -n "${LIQ_CONTRACT_ADDRESS:-}" ]]; then
  CALL_ARGS+=(--contract-address "${LIQ_CONTRACT_ADDRESS}")
fi
python3 -m bot.liq_wsnet.cli \
  --predictions "${PREDICTIONS}" \
  "${CALL_ARGS[@]}" \
  --events "${OBS_DIR}/timer-events.jsonl" \
  --heartbeat "${OBS_DIR}/heartbeat.jsonl" \
  --guard-state "${OBS_DIR}/guard-state.jsonl" \
  --live-stop "${OBS_DIR}/LIVE_STOP" \
  --duration-seconds 21600 \
  --poll-seconds 1 \
  --daily-gas-budget-usd 2 \
  --event-limit 3 \
  --failure-limit 3 \
  --nonce-accounts 2 \
  --quote-max-age-seconds 5 \
  "${RPC_ARGS[@]}"
wait "$ADAPTER_PID"
python3 -m bot.liq_wsnet.audit accept-observation \
  "${SHADOW_EVENTS}" "${PREDICTIONS}" --timer-events "${OBS_DIR}/timer-events.jsonl" --minimum 3
