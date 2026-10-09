#!/usr/bin/env bash
set -euo pipefail

# Prepared for later parent-approved Mac-to-Ohio mirroring. Do not run before
# approval. This never reads ~/rh, changes services, or removes remote files.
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
SSH_RSH="ssh -i ${IDENTITY} -o IdentitiesOnly=yes -o BatchMode=yes"
while (( $(date +%s) - STARTED < DURATION_SECONDS )); do
  rsync --archive --append-verify --inplace -e "${SSH_RSH}" \
    "${SOURCE_DIR}/predictions.jsonl" "${TARGET}:${REMOTE_DIR}/"
  if [[ -f "${SOURCE_DIR}/events.jsonl" ]]; then
    rsync --archive --append-verify --inplace -e "${SSH_RSH}" \
      "${SOURCE_DIR}/events.jsonl" "${TARGET}:${REMOTE_DIR}/"
  fi
  rsync --archive --inplace -e "${SSH_RSH}" "${SOURCE_DIR}/heartbeat.json" "${TARGET}:${REMOTE_DIR}/"
  sleep 5
done
