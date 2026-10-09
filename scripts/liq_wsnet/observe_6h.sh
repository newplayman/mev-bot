#!/usr/bin/env bash
set -euo pipefail

# Run only after the user/operator has placed this package and selected a local
# predictions.jsonl source on the Ohio host. No remote action is performed here.
OBS_DIR="${LIQ_OBSERVE_DIR:-/opt/liq-wsnet-observation}"
PREDICTIONS="${LIQ_PREDICTIONS:-${OBS_DIR}/predictions.jsonl}"
SHADOW_EVENTS="${LIQ_SHADOW_EVENTS:-${OBS_DIR}/events.jsonl}"
CALL_ARGS=()
RPC_ARGS=(--rpc-budget-rps "${LIQ_RPC_BUDGET_RPS:-0}")
if [[ -n "${LIQ_CALLS_JSONL:-}" ]]; then
  : "${LIQ_CONTRACT_ADDRESS:?set deployed LiqWsNet address from operator-approved config}"
  CALL_ARGS+=(--calls "${LIQ_CALLS_JSONL}" --contract-address "${LIQ_CONTRACT_ADDRESS}")
fi
if [[ "${LIQ_ENABLE_ETH_CALL:-0}" == "1" ]]; then
  : "${LIQ_ETH_CALL_RPS:?set LIQ_ETH_CALL_RPS within the parent-approved RPC budget}"
  RPC_ARGS+=(--enable-eth-call --eth-call-rps "${LIQ_ETH_CALL_RPS}")
fi
mkdir -p "${OBS_DIR}"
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
  "${RPC_ARGS[@]}"
python3 -m bot.liq_wsnet.audit accept-observation \
  "${SHADOW_EVENTS}" "${PREDICTIONS}" --timer-events "${OBS_DIR}/timer-events.jsonl" --minimum 3
