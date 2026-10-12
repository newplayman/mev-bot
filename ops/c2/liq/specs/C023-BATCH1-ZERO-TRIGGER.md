unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C023 Why did C020 batch1 get 0 qualifying triggers in 1800 s? (offline diagnosis only)

GOAL: Decide, with evidence, whether batch1 (2026-10-12 09:36–10:06Z, 20 probes, official route, 0 ms) got 0 triggers because
(A) the market was quiet (few router swaps hitting target pools pre-US-market), or
(B) a trigger-pipeline defect (registry/selector mismatch, candidate-pool set mismatch, address case, schema, sidecar match path never emitting events, stale target-pool evidence).
Then recommend: "rerun at 13:35Z with original params" vs "fix trigger first" (+ what exactly to fix).

CONTEXT (all local, read-only copies; DATA = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c023/data):
- `r028_trigger_runner.py` = the immutable runner actually used. Key code: `validate_trigger` (line ~191), `InProcessFeedSource` (line ~344, how feed txs become trigger events: pool matching, `match_method` calldata_verified / router_selector_proxy, `candidate_pools`), `R028TriggerRunner` (line ~710), `_validate_g018_pool_evidence` (~1720), `_pool_protocols_from_evidence` (~1836). Read only the parts you need.
- `registry.json` (trusted_router_selectors: router -> allowed selectors), `target-pool-evidence.json` (target pools), `r028-live-config.json` (live config; contains only secret *paths* — never open those paths).
- `feed-20261012T09-0000.jsonl.gz`, `feed-20261012T10-0000.jsonl.gz` = raw feed recorded during batch1 (fields: seq, to, from, selector, calldata_length, recv_wall_ns …; NO calldata). Batch window = 09:36:00–10:06:30Z (recv_wall_ns).
- `firstconnect-feed-20261012T06.jsonl.gz` = 600 s recording 06:24–06:34Z (comparison).
- `timed-journal.jsonl` = shared journal: batch1 rows have status SIGNED/ARMED/NOT_SENT_DISCARDED (29 presign_refresh, 1 no_trigger), 0 SETTLED.
- Historical reference (10/10–10/11 real probes that DID trigger): look only under `/Volumes/My Passport/Local-Migrations/codex-t2/r041-live/` and `ops/t2/liq/REPORT-R046-R041-EMERGENCY.md`, `ops/t2/liq/T001/` (grep for SETTLED / trigger). If none found, write UNKNOWN.

TASKS:
1. From the runner code, write the exact trigger funnel (each gate, file:line) from raw feed tx → emitted trigger → validate_trigger → armed send.
2. Offline funnel over batch1 window and over the firstconnect window, per gate as far as the raw fields allow:
   total txs; txs with `to` ∈ registry routers; + selector ∈ allowed selectors for that router; txs with `to` ∈ target pools (direct pool calls); per-minute rate of the router+selector matches. Note which gates CANNOT be evaluated from raw (no calldata) — mark UNKNOWN, do not guess.
3. Cross-check consistency: are registry router addresses / target pools lowercase-consistent with how the runner compares them? Is every router in registry also allowed by `r028-live-config.json`? Does any gate make the proxy path impossible (e.g. `candidate_pools` must be subset of target pools AND `pool` empty)? Does the in-process source receive calldata at all (if the source event lacks calldata, `trusted_router_selectors` check always fails)?
4. Verdict A / B / mixed with numbers, and recommendation.

CONSTRAINTS: no network, no ssh, no feed, no RPC, never open any path under /home/ubuntu/rh/secrets or any key file. Do not modify any file outside OUT. Do NOT use run_in_background / background shells; run everything in the foreground and finish. Every number must come from a command you ran; unknown = UNKNOWN, never 0.

CWD: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
OUT: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c023/out/

DELIVERABLES (in OUT):
- `c023_funnel.py` (stdlib only; reads DATA, prints/writes funnel JSON),
- `funnel.json` (both windows, per gate counts, per-minute rates),
- `REPORT-C023.md` ≤40 lines: funnel table, gate list with file:line, verdict A/B, recommendation, UNKNOWNs.

VALIDATION: `python3 OUT/c023_funnel.py` re-runs and reproduces funnel.json byte-identical; paste its stdout tail into the report.
