#!/usr/bin/env bash
set -euo pipefail

# User-only Mac coordinator: bounded T8 mirror over rsync/SSH, then Ohio's
# manifest-pinned adapter and continuous operator runner. This script is never
# run by the agent and does not enable RH_LIVE_ARMED or alter LIVE_STOP.
: "${LIQ_T8_SOURCE_DIR:?set the existing T8 shadow data directory}"
: "${LIQ_OHIO_TARGET:?set the user-approved Ohio SSH alias}"
: "${LIQ_OHIO_APP_DIR:?set the installed bot directory on Ohio}"
: "${LIQ_OHIO_RUNTIME_ENV_FILE:?set a protected Ohio runtime env-file reference}"
: "${LIQ_SSH_IDENTITY:?set the SSH identity file reference for bounded mirroring}"
: "${LIQ_OHIO_INPUT_DIR:?set the Ohio mirror directory pinned in both route manifests}"
RUNNER_SECONDS="${LIQ_RUNNER_DURATION_SECONDS:-21600}"
# Reserve five minutes for the fresh clock learner and readonly adapter readiness
# before runner time begins. Mirror must outlive that startup delay plus the runner.
MIRROR_SECONDS="${LIQ_MIRROR_DURATION_SECONDS:-$((RUNNER_SECONDS + 300))}"
[[ "${RUNNER_SECONDS}" =~ ^[0-9]+$ && "${MIRROR_SECONDS}" =~ ^[0-9]+$ ]] || { echo "durations must be integer seconds" >&2; exit 2; }
(( RUNNER_SECONDS > 0 && RUNNER_SECONDS <= 21600 && MIRROR_SECONDS >= RUNNER_SECONDS + 300 )) || {
  echo "mirror duration must cover runner plus 300s startup/readiness margin (maximum runner 21600s)" >&2; exit 2;
}
[[ "${LIQ_OHIO_INPUT_DIR}" = /* ]] || { echo "Ohio input directory must be absolute" >&2; exit 2; }
for INPUT in predictions.jsonl events.jsonl heartbeat.json; do
  [[ -f "${LIQ_T8_SOURCE_DIR}/${INPUT}" ]] || { echo "missing T8 input: ${INPUT}" >&2; exit 2; }
done

export LIQ_MIRROR_DURATION_SECONDS="${MIRROR_SECONDS}"
export LIQ_OHIO_INPUT_DIR
bash scripts/liq_wsnet/mirror_t8_inputs.sh &
MIRROR_PID=$!
stop_mirror() {
  if kill -0 "${MIRROR_PID}" 2>/dev/null; then
    kill -TERM "${MIRROR_PID}" 2>/dev/null || true
    wait "${MIRROR_PID}" 2>/dev/null || true
  fi
}
trap stop_mirror EXIT INT TERM
printf -v Q_APP '%q' "${LIQ_OHIO_APP_DIR}"
printf -v Q_ENV '%q' "${LIQ_OHIO_RUNTIME_ENV_FILE}"
REMOTE_COMMAND="cd ${Q_APP} && LIQ_OHIO_RUNTIME_ENV_FILE=${Q_ENV} bash scripts/liq_wsnet/start_continuous_ohio.sh"
ssh -- "${LIQ_OHIO_TARGET}" "${REMOTE_COMMAND}"
