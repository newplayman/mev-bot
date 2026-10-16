# T506 → T518 source delta

Baseline: T506 v4 source manifest `c1f1c8a51efea75cc78cd9585a1868e041e850f56a6827b44a09ff933f964d89` (38 files), complete output manifest `9bc76f5818c79e9cf50bb24c8136154d07dc0b3c56016a361522ef0b542e56be`.

Only two inherited source files changed: `src/arb_runtime_adapter.py` now sources all native financial/fuse state from frozen `NativeWeiLedger._load()`; `src/tests/test_t506_r4_policy_and_tightening.py` writes its unsigned proof into a retained unique test-artifact directory under the new candidate. Eight T518 tests were added in `src/tests/test_t518_native_loader_authority.py`. Frozen bridge, N+8→Nobs+1 transformation, R4 rollback code, submit primitive, native module, smoke code, sender, runtime, and caps are byte-identical to T506.

Ten new source/fixture entries comprise the parent source-manifest provenance copy, the exact real 11-row ledger, six exact seq5/seq8 artifact copies, the explicit offline-only path map, and the T518 test module. Artifact copies are test-only and do not make the absent production paths available.

Final candidate source manifest SHA-256: `0f62f367b6a67f5070127bd030797f78024204f36fe6ddfba77dec255213853e` (48 file entries). The full output manifest at `OUT-MANIFEST.json` covers all files, test runtime artifacts, raw logs, reports, and superseded harness attempts under this T518 OUT.
