# Real Observation Data Slices: Hermetic CI Fixtures

This directory contains authentic, real on-chain observation slices and system status snapshots. **No synthetic data has been generated or injected.**

## Provenance Metadata

### 1. Canonical Quotes Head (`canonical_quotes_head.jsonl`)
- **Source File Path**: `data/observation/canonical_quotes.jsonl`
- **Source File SHA-256**: `47ec1fe671c29bc094e9dc4f0d2cb164201f402c8f1963fb555f2cde12f201ae`
- **Extracted Line Range**: 1 to 200 (inclusive)
- **Slice File Path**: `tests/fixtures/real_slices/canonical_quotes_head.jsonl`
- **Slice File SHA-256**: `8f9093498ba75b0db2169da3189853efce96fa58e36223b78a70fc0939e25543`
- **Line Count**: 200
- **Purpose**: Enables offline CI execution of `tools/test_audit9_regression.py::test_05` without committing the full 26 MB unversioned raw observation file into git.
- **Reference**: Thirteen Audit Section 1 (#2) and R13 Task Specification Section 2 (R13-1).

### 2. Capture Integrity Summary Slice (`capture_integrity_slice.json`)
- **Source File Path**: `reports/audit8/CAPTURE_INTEGRITY.json`
- **Source File SHA-256**: `3268ba6b452fe730e6b1a92bbc7123f1b0170c760866ec79390f0eb8162afa1e`
- **Extracted Content**: Complete top-level summary metrics (`total_covered_blocks: 685235`, `total_span_blocks: 1220336`, `coverage_rate: 0.56151339`, `earliest_block: 69754044`, `latest_durable_block: 70974379`) and first 5 authentic covered intervals.
- **Slice File Path**: `tests/fixtures/real_slices/capture_integrity_slice.json`
- **Slice File SHA-256**: `567a35595e121c0756b184d259220da7265264ef36cd4cdf9e25ecaa76816f0b`
- **Purpose**: Enables hermetic execution of `tools/test_r13h_radar_fullcoverage.py::test_stratified_extrapolation_formula_and_degenerate_isolation` without depending on unversioned/untracked real-time capture reports.
- **Reference**: Thirteen Audit Section 1 and R13-P Hermetic Specification.

### 3. F1 Head Lag Monitor Slice (`f1_head_lag_monitor_slice.json`)
- **Source File Path**: `reports/audit8/F1_HEAD_LAG_MONITOR.json`
- **Source File SHA-256**: `25669f0edbb3ccebaac9babe8e2262e66e21e0c94af18fec3a0c0ea28a412ef0`
- **Extracted Content**: Authentic schema version, monitor target, poll interval, and first 260 real-time poll sample points (indices 0..259) spanning from block 70891000 onwards.
- **Slice File Path**: `tests/fixtures/real_slices/f1_head_lag_monitor_slice.json`
- **Slice File SHA-256**: `052ae1088aa6e289a788e838e7d3ed59ed806c2147db1c5517079172b8e20a41`
- **Purpose**: Enables hermetic execution of `tools/test_f1_verdict.py` without coupling tests to mutating background daemon outputs.
- **Reference**: Thirteen Audit Section 1 and R13-P Hermetic Specification.

### 4. Pool Registry Slice (`pool_registry_slice.json`)
- **Source File Path**: `data/pool_registry.json`
- **Source File SHA-256**: `1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747`
- **Extracted Content**: 104 authentic resolved on-chain liquidity pools across Uniswap V3, Pancakeswap V3, and Ramses V3, including all verified stock token pairs and canonical test pools.
- **Slice File Path**: `tests/fixtures/real_slices/pool_registry_slice.json`
- **Slice File SHA-256**: `560d660c8d2f0a639d26f5f91f7b4e29cbf47994bf664447e5b440c0704ca169`
- **Purpose**: Enables hermetic execution of `tools/test_stock_token_radar.py` and offline radar components in CI where `data/` is gitignored.
- **Reference**: Thirteen Audit Section 1 and R13-P Hermetic Specification.
