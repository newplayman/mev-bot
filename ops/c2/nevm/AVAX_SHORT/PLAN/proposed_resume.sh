#!/bin/bash
# HISTORICAL PROPOSAL: budget approved 12:00Z with NEW single-worker/rate-gate conditions.
# Do not execute this original-code variant; START builds the compliant isolated copy.
# SINGLE approved research run only; no backgrounding, no env secrets.
set -euo pipefail
B="/home/u00/mev-research/nevm/t106_nc"
cd "$B"
# Preflight: cache existence & ledger state check
[[ -d "$B/avax_data" ]] || { echo "ERROR: data dir missing" >&2; exit 1; }
[[ -f "$B/avax_data/request_ledger.json" ]] || { echo "ERROR: ledger missing" >&2; exit 1; }
USED=$(grep -o '"requests_used":[ ]*[0-9]*' "$B/avax_data/request_ledger.json" | grep -o '[0-9]*')
[[ "$USED" -eq 40000 ]] || { echo "ERROR: expected requests_used=40000, got $USED" >&2; exit 1; }
# Source code checksum integrity verification
EXPECTED_LAUNCH="b08f84c67baa11dfbba017f3970648273d3b1fd54767648c004df506a0895a1a"
CALC_LAUNCH=$(sha256sum "$B/code_avax/tools/onchain_research/nc_launch.py" | cut -d' ' -f1)
[[ "$CALC_LAUNCH" == "$EXPECTED_LAUNCH" ]] || { echo "ERROR: nc_launch mismatch" >&2; exit 1; }
EXPECTED_CENSUS="4ff51ef6dcfec5013c008986f73bac77951ba11b68d77ea849b030d394fcf890"
CALC_CENSUS=$(sha256sum "$B/code_avax/tools/onchain_research/evm_arb_census.py" | cut -d' ' -f1)
[[ "$CALC_CENSUS" == "$EXPECTED_CENSUS" ]] || { echo "ERROR: evm_arb_census mismatch" >&2; exit 1; }
python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); assert m["status"]=="PARTIAL_BUDGET_STOP"; assert m["requests_used"]==40000' "$B/avax_data/manifest.json"
# Bounded resource constraints: 3GiB virtual memory & nice 10
ulimit -v 3145728
exec nice -n 10 /usr/bin/python3 -u code_avax/tools/onchain_research/nc_launch.py \
  --plan avax_plan.json \
  --data-dir "$B/avax_data" \
  --max-hours 14.0 \
  --max-requests 55000 \
  --max-bytes 3221225472
