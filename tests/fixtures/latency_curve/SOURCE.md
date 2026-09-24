# Real Observation Data Slice: Latency Curve Fixtures

This fixture directory contains authentic, real on-chain observation slices and cached transaction receipts taken directly from existing reports and authentic RPC caches. **Zero synthetic data has been generated or injected.**

## Purpose & Scope

Enables fully hermetic, offline CI execution of latency-to-capturable net profit curve evaluation and competitor profiling (`tools/latency_capture_curve.py` and `tools/test_latency_capture_curve.py`) without requiring live RPC access, without writing to production report directories (`reports/audit8/`), and without brittle assertions tied to shifting real-time stream data.

## Provenance Metadata

### 1. Stock Radar Slice (`stock_radar_slice.json`)
- **Source File**: `reports/audit8/STOCK_TOKEN_ARB_RADAR.json`
- **Source SHA-256**: `d1829408a0cee1bc36e2ed9a1fdf264c2dc11b787d87adfd950100f2ae8a57bf`
- **Fixture Path**: `tests/fixtures/latency_curve/stock_radar_slice.json`
- **Fixture SHA-256**: `e7b32308dcd90c493bafa06ad790127e17cdcd29e63294a0646027277e64f106`
- **Extraction Method**: Selected 8 real opportunities (7 closed, 1 unclosed) covering varied durations (1-block, 2-block, 10-block, 13-block, 19-block) and the authentic `trading_day_summary` metadata.

### 2. Radar Full Coverage Slice (`radar_full_coverage_slice.json`)
- **Source File**: `reports/audit8/RADAR_FULL_COVERAGE.json`
- **Source SHA-256**: `003db663c384f7cfb24169c233569d07e6f91827d0e7a4aff75f25048f102b67`
- **Fixture Path**: `tests/fixtures/latency_curve/radar_full_coverage_slice.json`
- **Fixture SHA-256**: `ba21715e3c35b717092a4d24e398f447bb24f5f4fbe4553bfb92a90659204757`
- **Extraction Method**: Selected 2 authentic `CLEAN` risk group verified opportunities (`ep-cp-70351642-1969`, `ep-cp-70606008-86161`) and their corresponding entries in `sampled_episodes`.

### 3. Closing Transactions Cache Slice (`closing_txs_cache.json`)
- **Source File**: `data/closing_txs_cache.json` (SHA-256: `db1d266cbf97bec3c51babdda011c1517bbde42c154274186719c5fb16fee5b1`)
- **Fixture Path**: `tests/fixtures/latency_curve/closing_txs_cache.json`
- **Fixture SHA-256**: `d9a1bedd098b81e1d21db8d3e44b8072a5f94ccf13e121172325028118e096ec`
- **Extraction Method**: Exact slice of `tx` and `receipt` objects matching the 9 closed opportunities in the test fixture slice.

### 4. Verified Transaction Receipts (`receipts/`)
- **Source**: Authentic Robinhood Chain `eth_getTransactionReceipt` RPC responses.
- **Fixture Files**:
  - `receipts/0x9cdf0d392aa8afc43cbca09df393a1832a7bf13e60402d676c10efe6b804e4e2.json`
    - SHA-256: `fbabe84be91abe81804f188828b2c5d34fc3e8b1f640b61c21deced7a85955c7`
    - Closer Contract: `0xa16fe6a621c81e7acf38d46135c43d39f387e4d7`
  - `receipts/0xd08bc82f583bfcaac4ce642e03ea5fdc853dfcbfe907a22fbb83c4504e919d37.json`
    - SHA-256: `b255007d53c4d53eae9e4804da3f7bd5238d9290f331cab7d0501688c4e1d639`
    - Closer Contract: `0x65050a9b7e5075a2ba5ced7b1b64ee66262c40dc`
  - `receipts/0x38ba6091014c93fa92ddbb5f4312ceed91d1195eb5d9bf9fcfe2c36bace22b52.json`
    - SHA-256: `7665f3a3227fc993e97c4f4e39c071719e68300f852eb24a0181df15f4b0a75f`
    - Closer Contract: `0xed17fe51dab48084c0e83dde16fdb440e3341b48`

### 5. Stock Block Timestamp Cache Slice (`stock_block_cache_slice.json`)
- **Source File**: `data/stock_block_cache.json`
- **Source SHA-256**: `1e9c9f12263cfb80a000f726be970346ad8a62ee27193aa592f1c5a8281c1c73`
- **Fixture Path**: `tests/fixtures/latency_curve/stock_block_cache_slice.json`
- **Fixture SHA-256**: `c825fc815bf2ef68a1168337d074f5827c282410367d5f79d9b4c4cfd37829e5`
- **Extraction Method**: Selected 20 real block header timestamp tuples spanning the full block height range (min block 69764471 to max block 70934026) to accurately calculate empirical block intervals without needing the full cache.
