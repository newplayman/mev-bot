#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
: "${C112_E1_C107_DIR:?Set C112_E1_C107_DIR to the C107 out/r2 directory}"
: "${C112_E1_A4_JSON:?Set C112_E1_A4_JSON to k0_winners_by_target_and_eoa.json}"
: "${C112_E1_K_RESULTS:?Set C112_E1_K_RESULTS to c1 k_results JSONL}"
: "${C112_E1_EXITNET:?Set C112_E1_EXITNET to c2 exitnet_r2.jsonl}"
OUT="${C112_E1_OUT:-$HOME/base/c112/e1}"
args=(
  --c107-winners "$C112_E1_C107_DIR/out/liquidations_analyzed.json" \
  --c107-k-distribution "$C112_E1_C107_DIR/r2/k_distribution.json" \
  --a4-k0 "$C112_E1_A4_JSON" --k-results "$C112_E1_K_RESULTS" --exitnet "$C112_E1_EXITNET" --output-dir "$OUT" \
)
if [[ -n "${C112_E1_OBSERVATION_DAYS:-}" ]]; then args+=(--observation-days "$C112_E1_OBSERVATION_DAYS"); fi
exec "$PY" "$ROOT/tools/base_liq/research/e1_bid_economics.py" "${args[@]}"
