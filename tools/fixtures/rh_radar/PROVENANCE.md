# Fixture Provenance: tools/fixtures/rh_radar/

Both fixtures below are genuine, unmodified-value subsets of real production
files from the RH_ATOMIC_TURNOVER_SHADOW_v1.1 checkout on host u26d
(`/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`). No field
value in either fixture was hand-typed, retyped, or estimated; every retained
byte comes verbatim from the source file. This document records exactly what
was kept, what was dropped, and why, per R14-RADARHOURLY's anti-fabrication
rules (no fixture may look like real data without actually being a real
subset).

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
values (not invented expectations) wherever it exercises the fixture through
`scan_episodes()`.
