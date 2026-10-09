#!/usr/bin/env bash
set -euo pipefail

# Parent-approved bounded Mac-to-Ohio mirror of append-only T8 research inputs.
# This never reads ~/rh, changes services, or removes remote files.
SOURCE_DIR="${LIQ_T8_SOURCE_DIR:?set the existing T8 shadow data directory}"
TARGET="${LIQ_OHIO_TARGET:?set the approved SSH target from secure operator context}"
REMOTE_DIR="${LIQ_OHIO_INPUT_DIR:-/home/ubuntu/ohio_research/liq-l1-T001-final/input}"
IDENTITY="${LIQ_SSH_IDENTITY:?set SSH identity file reference (contents are never read)}"
DURATION_SECONDS="${LIQ_MIRROR_DURATION_SECONDS:-21600}"
STARTED="$(date +%s)"

case "${REMOTE_DIR}" in
  /*) ;;
  *) echo "LIQ_OHIO_INPUT_DIR must be an absolute path" >&2; exit 2 ;;
esac

[[ -d "${SOURCE_DIR}" ]] || { echo "T8 shadow source directory does not exist" >&2; exit 2; }
[[ -r "${IDENTITY}" ]] || { echo "SSH identity reference is unreadable" >&2; exit 2; }
for INPUT in predictions.jsonl heartbeat.json; do
  [[ -f "${SOURCE_DIR}/${INPUT}" ]] || { echo "missing T8 shadow input: ${INPUT}" >&2; exit 2; }
done
SSH_RSH="ssh -i ${IDENTITY} -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=1"
BACKOFF_SECONDS=5
while (( $(date +%s) - STARTED < DURATION_SECONDS )); do
  TRANSFER_OK=1
  rsync --archive --inplace -e "${SSH_RSH}" \
    "${SOURCE_DIR}/predictions.jsonl" "${TARGET}:${REMOTE_DIR}/" || TRANSFER_OK=0
  if [[ -f "${SOURCE_DIR}/events.jsonl" ]]; then
    rsync --archive --inplace -e "${SSH_RSH}" \
      "${SOURCE_DIR}/events.jsonl" "${TARGET}:${REMOTE_DIR}/" || TRANSFER_OK=0
  fi
  # Publish source liveness only after the matching data transfer succeeded.
  if (( TRANSFER_OK )); then
    rsync --archive --inplace -e "${SSH_RSH}" \
      "${SOURCE_DIR}/heartbeat.json" "${TARGET}:${REMOTE_DIR}/" || TRANSFER_OK=0
  fi
  if (( TRANSFER_OK )); then
    BACKOFF_SECONDS=5
  else
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) mirror transfer failed; bounded retry in ${BACKOFF_SECONDS}s" >&2
  fi
  REMAINING_SECONDS=$((DURATION_SECONDS - ($(date +%s) - STARTED)))
  (( REMAINING_SECONDS > 0 )) || break
  DELAY_SECONDS=${BACKOFF_SECONDS}
  (( DELAY_SECONDS <= REMAINING_SECONDS )) || DELAY_SECONDS=${REMAINING_SECONDS}
  sleep "${DELAY_SECONDS}"
  if (( ! TRANSFER_OK && BACKOFF_SECONDS < 60 )); then
    BACKOFF_SECONDS=$((BACKOFF_SECONDS * 2))
    (( BACKOFF_SECONDS <= 60 )) || BACKOFF_SECONDS=60
  fi
done
