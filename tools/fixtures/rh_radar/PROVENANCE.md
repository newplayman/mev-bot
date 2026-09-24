# Fixture Provenance: tools/fixtures/rh_radar/

All fixtures below are genuine, unmodified-value subsets of real production
files from the RH_ATOMIC_TURNOVER_SHADOW_v1.1 checkout on host u26d
(`/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`). No field
value in any fixture was hand-typed, retyped, or estimated; every retained
byte comes verbatim from the source file. This document records exactly what
was kept, what was dropped, and why, per R14-RADARHOURLY's anti-fabrication
rules (no fixture may look like real data without actually being a real
subset).

There are two fixture PAIRS, for two different real code paths in the
(frozen, not-modified-by-this-task) `tools/radar_full_scanner.py`:

- Pair 1 (`pool_registry_slice.json` + `segment_cross_pool_sample.jsonl`,
  sections 1-2 below): two real V2 pools whose factories are NOT in
  `config/v2_fee_table.toml`. After the r14/v2b merge added the V2
  liquidity-depth/factory-fee gate to `execute_precision_quotes()`, this
  fixture deterministically demonstrates that gate's 0-RPC
  `UNSUPPORTED_V2_FEE_UNKNOWN` path on genuine data -- it is used by
  `test_real_run_v2_unsupported_factory_costs_zero_cu` and by the
  scan-only tests (cursor incrementality, `scan_episodes()` correctness),
  which are unaffected by the V2 gate.
- Pair 2 (`pool_registry_v3_slice.json` + `segment_v3_cross_pool_sample.jsonl`,
  section 3 below): two real V3 pools (is_v3=true), which skip the V2 gate
  entirely and reach a genuine on-chain-shaped `QUOTED` result when quoted
  with a mock client. Used by every test that needs to exercise the FULL
  quote path end to end (dry-run preview, CU-budget consumption, report
  schema over a real quoted episode).

## 1. `pool_registry_slice.json`

- Source file: `data/pool_registry.json` (relative to the checkout above).
- Source file sha256: `1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747`
- Extraction method: loaded the source JSON with `json.load`, then built a new
  dict `{"pools": {addr: pools[addr] for addr in (pool_a, pool_b)}}` for the
  two pool addresses below, and wrote it back out with `json.dumps`. Every
  field of both pool entries (`pool`, `token0`, `token1`, `fee`, `factory`,
  `is_v3`, `status`, `venue`, `swap_events_count`) is copied verbatim from the
  live production registry -- nothing was renamed, reformatted to a different
  precision, or invented.
- Pools selected: `0xa3a7494ba9aff9b7936bd3cb07d120abe2e9ef90` and
  `0xea7ba72be3baab20546bfda880b7e285e5a51168`. Both are real `RESOLVED` V2
  pools (per `is_v3: false`, no `is_v4` key) trading the same real pair
  (`token0=0x0bd7d308f8e1639fab988df18a8011f41eacad73` /
  `token1=0x1fcbc77a759e502e36836b7787c9a8b4f5da666c`), i.e. a genuine
  multi-pool pair in the live registry (215 such pairs exist in the full
  registry as of this checkout).

## 2. `segment_cross_pool_sample.jsonl`

- Source file: `data/raw_capture/overnight-w0016/segment_000001.jsonl`
  (relative to the checkout above). This is a real, already-sealed capture
  segment from the production `raw_capture` tree (has a sibling
  `MANIFEST.json` in its run directory).
- Source file sha256: `c3dd512dc305467e0415327d53b4bf62a5bccaf3340f954c1672a49389ac0ac5`
- Source file size: 18,858,972 bytes (too large to check in as-is; the file
  is a single eth_getLogs RPC response covering a wide block range, encoded
  as one JSONL record).
- Extraction method: read line 1 (`local_record_seq: 7`, the record's own
  real value) of the source file with `json.loads`, then:
  1. Copied every top-level envelope field verbatim EXCEPT `raw_body_base64`,
     which was dropped entirely (not truncated or edited) because it encodes
     the full ~3.6MB raw HTTP response body and is never read by
     `scan_episodes()` (which only reads `payload_json.result`); keeping it
     would make the fixture unreasonably large for zero test value.
  2. Inside `payload_json`, kept `id` and `jsonrpc` verbatim, and replaced
     `result` (originally hundreds of log entries across many pools) with
     only the log entries whose `address` (lowercased) equals one of the two
     pool addresses above. All 4 matching entries were kept, in their
     original relative order, with every field of each entry (`address`,
     `blockHash`, `blockNumber`, `blockTimestamp`, `data`, `logIndex`,
     `removed`, `topics`, `transactionHash`, `transactionIndex`) copied
     byte-for-byte from the source. No entry's field values were altered.
  3. `byte_length` was intentionally left at its original value
     (`3628845`) -- it describes the ORIGINAL RPC response's size, not this
     reduced fixture's size. It is left untouched rather than "corrected" to
     avoid introducing a computed/synthetic number into the fixture; readers
     of the fixture should treat this field as informational metadata about
     the source record, not as a true description of `segment_cross_pool_sample.jsonl`
     itself.
- Result fixture: 1 JSONL line, 4 real log entries, 2 real pools
  (`0xa3a7494ba9aff9b7936bd3cb07d120abe2e9ef90`,
  `0xea7ba72be3baab20546bfda880b7e285e5a51168`), spanning real blocks
  70601454-70601458.

## Golden output (recorded for test-assertion traceability, not asserted blindly)

Running the actual, unmodified `tools.radar_full_scanner.scan_episodes()`
against `{registry_file: pool_registry_slice.json, raw_dir: <a directory
containing segment_cross_pool_sample.jsonl as its sole segment file>}` on
2026-09-25 (this checkout, commit `9eba9a7`) produces exactly one completed
CROSS_POOL episode:

```
episode_id       = ep-cp-70601458-1
pair             = WETH/0x1fcb...666c
pool_a           = 0xea7ba72be3baab20546bfda880b7e285e5a51168
pool_b           = 0xa3a7494ba9aff9b7936bd3cb07d120abe2e9ef90
is_v4            = False
open_block       = 70601458
close_block      = 70601458
duration_blocks  = 1
gap_bps          = 287.25
hurdle_bps       = 60.0
excess_bps       = 227.25
peak_excess_bps  = 227.25
```

`tools/test_rh_radar_hourly.py` asserts against these exact real, observed
values (not invented expectations) wherever it exercises the Pair-1 fixture
through `scan_episodes()`.

## 3. `pool_registry_v3_slice.json` + `segment_v3_cross_pool_sample.jsonl` (Pair 2)

Added when the r14/v2b merge (origin/main, commit `d42c3ad`) introduced a
liquidity-depth/factory-fee gate for V2 legs into `execute_precision_quotes()`.
`estimate_v2_leg_usd_depth()` (radar_full_scanner.py) can only price a V2
pool reserve side that is USDG, USDC, or WETH -- so ANY V2 pool paired
against a third, non-canonical token (the common case in this domain)
deterministically hits `UNSUPPORTED_V2_DEPTH_UNPRICED` before reaching the
main quote call, regardless of mock RPC responses. Pair 1 above (real V2
pools) can therefore never reach a `QUOTED` result under the current, frozen
`execute_precision_quotes()` -- which is why a full-quote-path test needs a
second, V3-based fixture pair instead of a modified Pair 1.

- Registry source file: `data/pool_registry.json`, same source and sha256 as
  section 1 (`1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747`).
  Extraction method identical to section 1's (verbatim `pools[addr]` copy for
  the two addresses below).
- Pools selected: `0x5553b85f8450510715adfe03ac1a79b0939588b1` (venue
  `uniswap_v3`, `is_v3: true`) and `0x50136d4174129585ec766eacf2f00cd1856690ca`
  (venue `other_v3_factory_0xe51960f1`, `is_v3: true`), a real multi-pool V3
  pair (`token0=0x0ab8d01664d4bb625705f9f3c595a8a19b3dcfb0` /
  `token1=WETH`). This exact pair/pool combination is independently
  corroborated by a REAL, pre-existing production report,
  `reports/audit8/RADAR_FULL_COVERAGE.json`'s `sampled_episodes` entry
  `ep-cp-70442777-14258` (`peak_excess_bps: 1621.88`, `open_block: 70442777`)
  -- produced by an earlier, independent run of the unmodified
  `radar_full_scanner.py` pipeline over the full production dataset, not by
  this fixture-extraction script.
- Segment source file: `data/raw_capture/overnight-w0010/segment_000001.jsonl`.
  Source file sha256: `c86e5ec19048dcc8e76365b5d663e2db0df4cb06b587bca4799aaac45f6dee9a`.
- Extraction method: identical procedure to section 2 (read the matching
  line -- line index 4, `local_record_seq: 12`, `received_utc:
  2026-09-23T11:24:09.182Z` -- with `json.loads`; drop `raw_body_base64`
  entirely; keep `payload_json.id`/`jsonrpc` verbatim; replace `result` with
  only the 2 log entries (array indices 1414 and 1415 in the original
  ~thousands-of-entries array) whose `address` matches one of the two pools
  above, in original order, every field byte-for-byte). `byte_length` is
  again left at its original (larger, whole-response) value for the same
  reason as section 2.
- Result fixture: 1 JSONL line, 2 real Uniswap-V3-Swap-event log entries
  (topic0 `0xc42079f9...`), both at real block `70442777`
  (`0x432df19`), same-block tick pair (freshness 0).

### Golden output for Pair 2

Running the actual, unmodified `scan_episodes()` against
`{registry_file: pool_registry_v3_slice.json, raw_dir: <a directory
containing segment_v3_cross_pool_sample.jsonl as its sole segment file>}`
on 2026-09-25 (checkout at commit `cc2a2eb` / `d42c3ad`) produces exactly
one completed CROSS_POOL episode, matching `ep-cp-70442777-14258`'s
`peak_excess_bps` from the independent production report above:

```
episode_id       = ep-cp-70442777-1
pair             = 0x0ab8...cfb0/WETH
pool_a           = 0x5553b85f8450510715adfe03ac1a79b0939588b1
pool_b           = 0x50136d4174129585ec766eacf2f00cd1856690ca
is_v4            = False
open_block       = 70442777
close_block      = 70442777
duration_blocks  = 1
gap_bps          = 1821.88
hurdle_bps       = 200.0
excess_bps       = 1621.88
peak_excess_bps  = 1621.88
```

Because both pools are `is_v3: true`, this episode skips the V2 gate
entirely in `execute_precision_quotes()` and reaches a genuine `QUOTED`
status (with a zero-network mock `AlchemyAuditClient`) -- unlike Pair 1,
which deterministically cannot.
