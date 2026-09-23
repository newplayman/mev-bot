# Real Observation Data Slice: Canonical Quotes Head

This fixture contains an authentic, real on-chain observation slice taken from `data/observation/canonical_quotes.jsonl`. No synthetic data has been generated or injected.

## Provenance Metadata

- **Source File Path**: `data/observation/canonical_quotes.jsonl`
- **Source File SHA-256**: `47ec1fe671c29bc094e9dc4f0d2cb164201f402c8f1963fb555f2cde12f201ae`
- **Extracted Line Range**: 1 to 200 (inclusive)
- **Slice File Path**: `tests/fixtures/real_slices/canonical_quotes_head.jsonl`
- **Slice File SHA-256**: `8f9093498ba75b0db2169da3189853efce96fa58e36223b78a70fc0939e25543`
- **Line Count**: 200
- **Purpose**: Enables offline CI execution of `tools/test_audit9_regression.py::test_05` without committing the full 26 MB unversioned raw observation file into git.
- **Reference**: Thirteen Audit Section 1 (#2) and R13 Task Specification Section 2 (R13-1).
