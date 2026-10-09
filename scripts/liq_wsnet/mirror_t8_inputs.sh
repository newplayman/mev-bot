#!/usr/bin/env bash
set -euo pipefail

# Prepared for later parent-approved Mac-to-Ohio mirroring. Do not run before
# approval. This never reads ~/rh, changes services, or removes remote files.
SOURCE_DIR="${LIQ_T8_SOURCE_DIR:?set the existing T8 shadow data directory}"
TARGET="${LIQ_OHIO_TARGET:?set the approved SSH target from secure operator context}"
REMOTE_DIR="${LIQ_OHIO_INPUT_DIR:-/opt/liq-wsnet-observation/input}"
DURATION_SECONDS="${LIQ_MIRROR_DURATION_SECONDS:-21600}"
STARTED="$(date +%s)"

case "${REMOTE_DIR}" in
  /*) ;;
  *) echo "LIQ_OHIO_INPUT_DIR must be an absolute path" >&2; exit 2 ;;
esac

[[ -d "${SOURCE_DIR}" ]] || { echo "T8 shadow source directory does not exist" >&2; exit 2; }
for INPUT in predictions.jsonl events.jsonl heartbeat.json; do
  [[ -f "${SOURCE_DIR}/${INPUT}" ]] || { echo "missing T8 shadow input: ${INPUT}" >&2; exit 2; }
done
while (( $(date +%s) - STARTED < DURATION_SECONDS )); do
  rsync --archive --append-verify --inplace \
    "${SOURCE_DIR}/predictions.jsonl" "${SOURCE_DIR}/events.jsonl" \
    "${TARGET}:${REMOTE_DIR}/"
  rsync --archive --inplace "${SOURCE_DIR}/heartbeat.json" "${TARGET}:${REMOTE_DIR}/"
  sleep 5
done
