# tools/fixtures/bscradar/ — provenance

All records in these fixtures are byte-for-byte copies of lines actually produced by
the live BSC-forward collector (PID 2876106, `~/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward/segments/`,
mirrored read-only for this task at
`~/Documents/ChatGPT/work/ATS_R14BSCFWD_wt/data/bsc_forward/segments/*.sealed`). Nothing
in these files was hand-written or synthesized; every line was extracted verbatim with
`zcat` + exact JSON-line match on `blockNumber`/`address`, then copied unmodified into
these fixtures (whitespace/field order unchanged from the source `json.dumps` output).

## segment_20260924_fixture_seq0001.jsonl.gz.sealed

Five lines, in this order:

1. **header** record for block `0x75fcadd` — copied verbatim from the FIRST header
   record of `segment_20260924_07_seq0001.jsonl.gz.sealed` (used to exercise the
   "record_type == header is ignored by scan_episodes" path).
2. **PancakeV3 Swap** on pool `0xab5ec7b18d3b184ed85bef7f4277f59c673da1f5` (USDT/USDC,
   fee tier 5 = 0.0005%), block `0x75fcb34` (123718452 decimal), tx
   `0x50c09121f41542f70ec709f893b0323422a2e2fd100b394220ba0ab5910d6dc8`, logIndex
   `0xa8`. Extracted from `segment_20260924_08_seq0002.jsonl.gz.sealed`.
3. **PancakeV3 Swap** on pool `0x46ee2c5f2b9de7c6e08ffe3bde8dd88a46d6f568` (same
   USDT/USDC pair, fee tier 2 = 0.0002%), SAME block `0x75fcb34`, SAME tx (both legs of
   one arbitrage transaction), logIndex `0xaf`. Extracted from the same source segment.
   Lines 2+3 together are a REAL, byte-for-byte example of the exact
   two-pool-same-pair mispricing shape this scanner's `scan_episodes()` is built to
   detect: verified independently via `tools/bsc_radar_scanner.scan_episodes()` run
   against the FULL real segment set on 2026-09-25, which found this exact
   (pool_a=0x46ee2c5f..., pool_b=0xab5ec7b1..., block=123718452) episode with
   peak_excess_bps=0.00031241503333549747 (hurdle_bps=0.07 = fee 2/100 + fee 5/100).
4. **Uniswap V4 PoolManager Swap** (topic0 `0x40e9cecb...`) on address
   `0x28e2ea090877bf75740558f6bfb36a5ffee9e9df`, block `0x75fcbc4`. One of only 2 such
   events found across all 5 real sealed segments (source="http_backfill"). Used to
   exercise the "V4 events are counted as v4_poolid_unresolved_count, never priced" path.
   NOTE: this address also appears in data/bsc_pool_meta.json with
   `pool_status="NOT_A_PAIR"` (its token0()/token1() calls failed) — see
   pool_meta_fixture.json entry for it below; this is itself real collected metadata,
   not a coincidence manufactured for the test.
5. **PancakeV2 Swap** on pool `0x531febfeb9a61d948c384acfbe6dcc51057aea7e`, block
   `0x75ff527`. Extracted from `segment_20260924_09_seq0003.jsonl.gz.sealed` (one of
   the 9 real lines in that segment). Used to exercise the standalone V2-Swap-implied
   price math path (this specific pool has no comparable sibling pool captured in the
   fixture, so it does not itself produce an episode here — it is included for the V2
   price-parsing unit test, not the episode-detection test).

## pool_meta_fixture.json

Four entries, each copied verbatim (all fields, including `updated_at_utc`) from
`~/Documents/ChatGPT/work/ATS_R14BSCFWD_wt/data/bsc_pool_meta.json` via
`python3 -c "json.load(...)['<addr>']"`:
- `0x46ee2c5f2b9de7c6e08ffe3bde8dd88a46d6f568` and
  `0xab5ec7b18d3b184ed85bef7f4277f59c673da1f5` — the two V3 USDT/USDC pools above.
- `0x28e2ea090877bf75740558f6bfb36a5ffee9e9df` — the real `NOT_A_PAIR` entry for the V4
  address above (demonstrates load_pool_meta() correctly excluding non-OK/non-V2V3
  entries).
- `0x531febfeb9a61d948c384acfbe6dcc51057aea7e` — the real V2 pool (USDT/AAST) metadata
  for the standalone V2 fixture swap above.

## Quote-token config

Tests reference the actual committed `config/bsc_quote_tokens.toml` in this repository
directly (not a copy) — it is itself the real, main-reviewer-verified configuration this
scanner is specified to use in production, so duplicating it into a fixture would only
create a second copy that could drift from the real one.
