# tools/fixtures/incmkt/ — Provenance

Generated 2026-09-25 on `u26d` (`/home/u00/Documents/ChatGPT/work/ATS_R14INCMKT3_wt`) by
`/tmp/extract_incmkt_fixtures.py` + `/tmp/extract_incmkt_blocklogs.py` (one-off extraction
scripts, not committed), for R14-INCMKT round 3 test sealing. Purpose: let
`tools/test_incumbent_market_size.py` and `tools/test_incumbent_fetch_receipts.py` pass in a
clean worktree that never had production `data/` copied into it, per audit finding
"tests must not depend on data/ copied from the live production checkout".

## Source files (read-only, never modified) and their sha256 at extraction time

| Fixture file | Source path (on u26d, relative to the read-only production checkout `RH_ATOMIC_TURNOVER_SHADOW_v1.1`, whose content was identical in this worktree at extraction time) | Source sha256 |
| --- | --- | --- |
| `cached_analyzed_subset.json` | `data/observation/cached_analyzed_1500.json` | `c36cc0c5cbc0b5e30d71e5faa636b24eef6ae644dfe5228ec7fe5aab9aa46fd8` |
| `candidates_dates_breakdown.json` | `data/observation/multi_swap_txs.json` (only the `dates_breakdown` key was extracted; the file itself is 59MB) | `5e644219cbf64206d86759535a480824b518c6b851c6f9040804b7766727e948` |
| `candidate_block_logs_subset.json` | `data/observation/candidate_block_logs.json` | `0a516f35656e227e407e664a9072a0f87e21d2047643b3f459b78a4e77513f4d` |
| `pool_registry.json` | `data/pool_registry.json` | `1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747` |
| `capture_integrity.json` | `reports/audit8/CAPTURE_INTEGRITY.json` | `0dfa492f874dc211630d7bd43a074f31a6ae2bada90ceaaa164ae16d7d8dc424` |
| `rpc_raw/*.json` | `data/rpc_raw/*.json` (individual files, each already named by the sha256 of its own JSON-RPC response body per `tools/alchemy_audit_client.py:177-181`) | n/a — each file's own filename *is* its sha256; verify with `sha256sum tools/fixtures/incmkt/rpc_raw/<file>.json` |

All of the above were read from the read-only production checkout's copy (the auditor's earlier
evidence-gathering step had copied this same content, unmodified, into this worktree's own
`data/` to run the full pipeline once; the production checkout itself was never written to).

## Extraction rule (verbatim, deterministic, reproducible)

1. **Tx hash allowlist** (`analyzed_txs` records kept from `cached_analyzed_1500.json`, verbatim, unmodified):
   - **All 23** real records with `date == "2026-09-22"` (the complete real day — already the
     smallest possible unit, not a further sample; this is what keeps the DEGENERATE-stratum
     test scenario real: 4 RECEIPT_MISSING + 16 ETH_LEG_UNRESOLVED, n_eff=3, exactly as in the
     production R3 report).
   - **First 250** real records with `date == "2026-09-23"`, sorted ascending by lowercase
     `tx_hash` (a deterministic, reproducible "random-looking" slice, since tx hashes are
     effectively uniform — this is not cherry-picked).
   - **Forced union**: the 10 real Top-10-positive-profit tx hashes from the R3 audit
     (`0x567b09ed...`, `0xfd584b49...`, `0xccb0ccfa...`, `0x4d06c6a2...`, `0x8a561ca4...`,
     `0x229e879b...`, `0x95904c54...`, `0x9dd25747...`, `0xc1bf1b74...`, `0xce5daf68...`) and the
     2 regression-test hashes `0x95359101...` (#9) and `0x9454d863...` (#12) — all real, full
     hashes recorded in `_extraction_manifest.json`.
   - Result: 283 unique real records (250 + 23 + the 10 already inside the 250 slice for one of
     them plus the 10 forced not already present, minus overlaps — see
     `_extraction_manifest.json` for the exact final count).
   - `price_cache` in the fixture keeps only the entries keyed by the `block_number` of a kept tx.
2. **`candidates_dates_breakdown.json`**: only the `dates_breakdown` object (2 integers:
   `{"2026-09-22": 6374, "2026-09-23": 405398}`) was extracted from the 59MB
   `multi_swap_txs.json` — these are the real total candidate-pool population sizes `N_d`,
   verbatim.
3. **`candidate_block_logs_subset.json`**: `candidate_block_logs.json` is keyed by
   `hex(block_number)`. Kept only the keys whose block number matches a kept tx's
   `block_number` (283 blocks needed; 172 were present in the source file — the source file
   does not cover every block for every one of the 1,500 original samples, this is a property
   of the real data, not an extraction bug). Each kept block's log list is copied in full
   (not filtered further down to only the target tx's own logs), since `build_cbl_swap_index`
   uses whole-block log data.
4. **`pool_registry.json`**: copied in full (18,797 pools, unmodified), not trimmed. Trimming it
   correctly would require tracing every V4 pool id touched transitively by every log in every
   kept block, which was judged too error-prone for the time available; the file is already a
   static lookup table with no test assertions on its size, so a full verbatim copy still fully
   satisfies "no dependency on production data/" (sealing is about location, not about maximal
   minimality here). A future pass could trim this properly if repo size becomes a concern.
5. **`capture_integrity.json`**: copied in full (already small). Its production coverage figures
   (`covered_blocks=405180`, `total_span_blocks=405919`, `coverage_ratio=0.998179`) are therefore
   unchanged real numbers, not fixture-scale numbers.
6. **`rpc_raw/`**: copied byte-identical only the receipt files whose `result.transactionHash`
   is in the tx hash allowlist above (203 files matched 202 unique tx hashes — one tx hash had
   two cached raw responses in production, kept both harmlessly). The remaining 81 of the 283
   fixture tx hashes have **no** receipt file — this is what makes them naturally resolve to
   `RECEIPT_MISSING` when the pipeline runs against this fixture, exactly the same mechanism as
   production, just at fixture scale.

## Resulting fixture-scale numbers (recomputed by the sealed tests, not asserted from memory)

Running `run_pipeline()` against this fixture set (verified 2026-09-25 on u26d) yields:
`total_sample_size=283`, `receipt_missing_count=81` (4 on 2026-09-22 + 77 on 2026-09-23),
`eth_leg_unresolved_count=137` (16 + 121), `clean_cyclic_sample_count=28`,
`pricing_suspect_count=12`. Stratum `2026-09-22`: `n_eff` MCAR=3 (DEGENERATE, same as real
production since the day is kept whole), zero-imputation=19. Stratum `2026-09-23` (fixture
scale, not real production scale): `n_eff` MCAR=62 (COMPUTED, non-degenerate), zero-imputation=183.
Top-10 audit reproduces the real R3 finding exactly (`suspect_outflow_count=7`,
`authentic_count=3`, #01 `0x567b09ed...` → `PRICING_SUSPECT_OUTFLOW_UNPRICED`, `JEVHUB` unpriced
outflow) because all 10 real Top-10 hashes and their real receipts are in the fixture verbatim.

## Regenerating this fixture

Re-run (from a checkout with the real production `data/` available, e.g. a fresh read-only copy
of `data/` from `RH_ATOMIC_TURNOVER_SHADOW_v1.1`, never the production checkout itself):
`/tmp/extract_incmkt_fixtures.py` then `/tmp/extract_incmkt_blocklogs.py` (see this repo's
r14/incmkt3 branch history for the scripts' content if they are no longer on disk), then
re-verify sha256 of the 5 source files above still match this table (if not, the extraction
rule's *result* may change and every hardcoded fixture-scale number in the two test files must
be recomputed and updated to match).
