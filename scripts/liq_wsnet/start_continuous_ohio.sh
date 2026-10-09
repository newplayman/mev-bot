#!/usr/bin/env bash
set -euo pipefail

# User-only Ohio entrypoint. The env file contains references/pins, never key bytes.
: "${LIQ_OHIO_RUNTIME_ENV_FILE:?set a protected Ohio runtime environment-file reference}"
[[ -r "${LIQ_OHIO_RUNTIME_ENV_FILE}" ]] || { echo "runtime env-file reference is unavailable" >&2; exit 2; }
set -a
source "${LIQ_OHIO_RUNTIME_ENV_FILE}"
set +a

: "${LIQ_OHIO_INPUT_DIR:?set the mirrored T8 input directory}"
: "${LIQ_APPROVAL_OFFICIAL:?set the official-route manifest reference}"
: "${LIQ_LEVEL1_RECORD_OFFICIAL:?set the official Level-1 record reference}"
: "${LIQ_LEVEL1_SHA256_OFFICIAL:?set the official Level-1 record SHA-256}"
: "${LIQ_RPC_POOL:?set the reviewed generated RH pool reference}"
: "${LIQ_RPC_POOL_SHA256:?set the external RH pool SHA-256}"
: "${LIQ_RPC_MEASUREMENT_FILE:?set the raw RH measurement evidence reference}"
: "${LIQ_RPC_MEASUREMENT_SHA256:?set the raw RH measurement evidence SHA-256}"
: "${LIQ_CLOCK_CALIBRATION:?set the reviewed f09 calibration reference}"
: "${LIQ_CLOCK_OBSERVATIONS:?set the raw f09 observations reference}"
: "${LIQ_OPERATOR_JOURNAL:?set the manifest-pinned canonical journal path}"
: "${LIQ_RUNNER_DURATION_SECONDS:?set a bounded runner duration no greater than 21600}"

ARGS=(continuous-start --official-approval "${LIQ_APPROVAL_OFFICIAL}"
  --official-level1-record "${LIQ_LEVEL1_RECORD_OFFICIAL}"
  --official-level1-sha256 "${LIQ_LEVEL1_SHA256_OFFICIAL}"
  --pool "${LIQ_RPC_POOL}" --pool-sha256 "${LIQ_RPC_POOL_SHA256}"
  --measurement-evidence "${LIQ_RPC_MEASUREMENT_FILE}"
  --measurement-sha256 "${LIQ_RPC_MEASUREMENT_SHA256}"
  --clock-calibration "${LIQ_CLOCK_CALIBRATION}"
  --clock-observations "${LIQ_CLOCK_OBSERVATIONS}"
  --source-dir "${LIQ_OHIO_INPUT_DIR}" --journal "${LIQ_OPERATOR_JOURNAL}"
  --duration-seconds "${LIQ_RUNNER_DURATION_SECONDS}")
if [[ -n "${LIQ_APPROVAL_BLOCKRAZOR:-}${LIQ_LEVEL1_RECORD_BLOCKRAZOR:-}${LIQ_LEVEL1_SHA256_BLOCKRAZOR:-}" ]]; then
  : "${LIQ_APPROVAL_BLOCKRAZOR:?BlockRazor route approval must be complete}"
  : "${LIQ_LEVEL1_RECORD_BLOCKRAZOR:?BlockRazor Level-1 record reference is required}"
  : "${LIQ_LEVEL1_SHA256_BLOCKRAZOR:?BlockRazor Level-1 SHA-256 is required}"
  ARGS+=(--blockrazor-approval "${LIQ_APPROVAL_BLOCKRAZOR}"
    --blockrazor-level1-record "${LIQ_LEVEL1_RECORD_BLOCKRAZOR}"
    --blockrazor-level1-sha256 "${LIQ_LEVEL1_SHA256_BLOCKRAZOR}")
fi
SIGNER_COUNT=0
for SLOT in 1 2 3; do
  ADDRESS_VAR="LIQ_EXECUTOR_${SLOT}_ADDRESS"
  KEY_FILE_VAR="LIQ_EXECUTOR_${SLOT}_KEY_FILE"
  ADDRESS="${!ADDRESS_VAR:-}"
  KEY_FILE="${!KEY_FILE_VAR:-}"
  if [[ -n "${ADDRESS}${KEY_FILE}" ]]; then
    [[ -n "${ADDRESS}" && -n "${KEY_FILE}" ]] || { echo "executor signer reference pair is incomplete" >&2; exit 2; }
    ARGS+=(--signer-ref "${ADDRESS}=${KEY_FILE}")
    SIGNER_COUNT=$((SIGNER_COUNT + 1))
  fi
done
(( SIGNER_COUNT >= 1 )) || { echo "at least one executor key-file reference is required" >&2; exit 2; }
export LIQ_LIVE_RUNTIME_ACK=AUTHORIZE_LIQ_WSNET_LIVE_SEND
exec python3 -m bot.liq_wsnet.operator_cli "${ARGS[@]}"
