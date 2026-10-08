# T009 local hot runtime audit

Audited integrated worktree `wt-feed-stage1`, commit `5a87c978164c821398792dd406658a1388d7c685`. No production code was changed. The source-only audit found a deterministic canonical-advance blocker:

- `automatic_prefetch.rs:659-697` fetches the ChainConfig length and data slots, assembles only `RuntimeChainConfigBytes`, and never appends those `PrefetchDone` values to the `dones` vector.
- The bootstrap snapshot is constructed from `entries: dones` at `automatic_prefetch.rs:810-815`; `bootstrap_from_cold_seed` then uses `snapshot.entries` for frame `dones` (`hot_runtime.rs:680-700`). The phase1/phase2 snapshot plan does not request the ChainConfig length slot; production `length_request` use is the separate `automatic_prefetch.rs:659` request.
- Canonical head handling calls `apply_canonical_diff(..., None, ...)` (`hot_runtime.rs:977-985`; raw probe path also passes `None` at 563-569). ChainConfig inheritance requires finding `length_request` in `parent_frame.dones` and returns an error if absent (`hot_state.rs:1008-1014`). Therefore the bootstrap-produced frame cannot advance on a canonical diff. This implies HOT remains anchored at the seed and subsequent parent-anchor jobs miss until some separate bootstrap/refresh changes that frame.

Bootstrap/queue behavior:

- `seed_from_feed` sends one feed job as the bootstrap seed only while cache is empty (`main.rs:52-75`). Bootstrap runs synchronously on the single background worker and publishes the frame after `execute_job` completes (`hot_runtime.rs:531-555,655-700`). An observed node identity can therefore arrive before a hot frame is published; initial HOT misses during this interval are expected.
- Background command capacity is 8 (`hot_runtime.rs:36,506`). Main ignores `on_head` submit errors (`main.rs:79-91`), and `try_send` returns `BACKGROUND_QUEUE_FULL`; notifications during a blocked bootstrap may be dropped.
- Catch-up is capped at 128 blocks (`hot_runtime.rs:37,742-745`). A head gap above 128 returns without progressing, and future heads remain discontinuous while the cache is behind. No window-specific block-count evidence was reviewed, so whether the reported ~20 second bootstrap exceeded this cap is unknown.
- Reorg recovery is also absent in this path: a same-height replacement has `gap=0`, fails the continuity condition, and returns; subsequent child heads have a parent hash different from the stale cached tip. `HotStateCache::invalidate_reorg` exists but has no call from `hot_runtime.rs` (`rg` results contained only its definition and cache test). This is a conditional deterministic stall if a reorg occurs.

Enriched fixture audit (`background-diff-enriched-probe.json`, SHA256 `f602684b08def4e9fb2d71fc0214ef251f8e27110002f98d5884500cc8fc6638`):

- `canonical_body_validation` labels it “separate retrospective read; fixture evidence only, not live prediction”. It has 3 canonical hashes, 3 trace entries, and ordered trace `txHash` equality; all entries have no top-level error and `result.pre`/`result.post` objects. `pre` carries balance/nonce/code/codeHash/storage; `post` contains changed balance/nonce/storage fields. No `deleted: true` flags occur.
- The exact ChainConfig byte slots are derived from `chain_config_plan` (owner `0xa4b05fffffffffffffffffffffffffffffffffff`, subspace 7 offsets 0..20). The four ArbOS storage slots touched by this fixture do not overlap those byte slots. Thus this fixture would not trigger the precise ChainConfig-slot rejection if the parent frame had the required ChainConfig `dones`.
- A one-off offline Rust unit test in the independent A3 worktree parsed the fixture and applied it using a synthetic parent frame containing the exact ChainConfig length/data reads: `temporary_t009_enriched_fixture_apply_audit ... ok`, 1 passed, 0 failed. The temporary test was removed after the run. This checks parser/apply behavior for the fixture but does not substitute for the real bootstrap readset; under the actual bootstrap frame construction the missing length `done` above is decisive.

No node/RPC calls were made, and no window qualification or NET sample conclusion is claimed. The user-reported initial ~20-second all-cache-miss observation and identity observation were treated as input context only.
