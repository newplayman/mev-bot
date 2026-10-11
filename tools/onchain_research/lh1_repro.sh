#!/usr/bin/env bash
set -euo pipefail

# lh1-bind-c2 full reproduction commands

# 1. Bind V4 pools using canonical Initialize + trace-extracted PoolKey
nice -n 10 python3 lh1_trace_poolkey_binder.py \
  --trace-raw partial-trace-raw-20261011.jsonl \
  --canonical-init init-20261011T1437Z/initialize-canonical.jsonl \
  --out init-20261011T1437Z/initialize-canonical-with-trace.jsonl \
  --ledger-out init-20261011T1437Z/trace-binding-ledger.jsonl

# 2. Run full test suite (63 passed)
nice -n 10 prlimit --as=4294967296:4294967296 -- python3 -m pytest -q \
  test_lh1_head_gate.py test_lh1_collect_state.py test_lh1_v4_initialize.py \
  test_lh1_verify_initialize.py test_lh1_rebuild_initialize.py test_lh1_v4_ticks.py \
  test_lh1_followup_state.py test_lh1_v3_model.py test_lh1_followup.py \
  test_lh1_sample_audit.py test_lh1_trace_sample.py test_lh1_trace_poolkey.py \
  test_lh1_trace_poolkey_binder.py

# 3. Run followup offline replay with augmented bindings
nice -n 10 prlimit --as=4294967296:4294967296 -- /usr/bin/time -v python3 lh1_followup_state.py \
  --summary summary-repaired-high-v4-20261011.json \
  --state state-20261011T1508Z/pool-state.jsonl \
  --initialize init-20261011T1437Z/initialize-canonical-with-trace.jsonl \
  --ticks ticks-20261011T1510Z/tick-state.jsonl \
  --wsnet-address 0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea \
  --initialize-ledger init-20261011T1437Z/initialize-ledger.jsonl \
  --audit offline-output-20261011T1412Z/lh1-sample-audit.json \
  --raw-ledger init-20261011T1437Z/initialize-ledger.jsonl \
  --raw-ledger init-20261011T1437Z/canonical-ledger.jsonl \
  --raw-ledger init-20261011T1437Z/trace-binding-ledger.jsonl \
  --raw-ledger state-20261011T1508Z/rpc-ledger.jsonl \
  --raw-ledger ticks-20261011T1510Z/tick-rpc-ledger.jsonl \
  --raw-ledger repro-commands.txt \
  --raw-ledger test_lh1_followup_state.py \
  --out offline-output-20261011-bind-c2

# 4. Run LH1 Replay R2 (L-H1 sell-leg specification correction replay)
nice -n 10 python3 lh1_replay_r2.py \
  --summary summary-repaired-high-v4-20261011.json \
  --state state-20261011T1508Z/pool-state.jsonl \
  --ticks ticks-20261011T1510Z/tick-state.jsonl \
  --out replay-r2-output
