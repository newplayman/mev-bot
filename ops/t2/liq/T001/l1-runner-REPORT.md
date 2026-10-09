[DONE] C3 continuous runner implementation freeze

- Branch `liq/l1-runner`, base `b685ee375a158d724a44bb37f9e491f8a2cd396f`; implementation commit `9a56a85b787c87fee37f772dc18e0c07562cdec5` + follow-up `eadec172fb120cfc294d8d897586e446cee52394` + race fix `0511e851c7e74ef6f4753f9f419c8e46228a6c4f`.
- Added `bot/liq_wsnet/continuous_runner.py` and `tests/test_liq_wsnet_continuous_runner.py`; no core/CLI files modified.
- Runner joins T8 prediction `eligible_events()` and adapter calls by exact event ID; validates pinned market, borrower, raw amount, min-profit, chain/contract, PID/heartbeats, and fresh block-hash position provenance.
- Material digest excludes block hash/time but validates provenance on every poll and immediately before dispatch; same request on a newer fresh block remains eligible, changed amount cancels known-unsent prepared attempt without re-signing.
- Producer PID is manifest-pinned and validated as a positive PID; the module does not hardcode an old observation process ID.
- Uses per-route core `prepare/dispatch(wait_for_receipt=False)/recover_pending`; no resends, one shared journal/singleton lock; approved attempt plan only, max three EOAs, no blanket official-route 5s gate.
- Receipt streak advances only for canonical FAIL or deterministic prepare failure; canonical SUCCESS resets; pending submit, UNKNOWN, SKIP and recovery transport errors do not count as success/failure.
- Verification: `python3 -m pytest -q tests/test_liq_wsnet_continuous_runner.py` → `9 passed`; `python3 -m py_compile bot/liq_wsnet/continuous_runner.py tests/test_liq_wsnet_continuous_runner.py` → exit 0; `git diff --check` → exit 0; branch clean after commit.
- Scope boundary: module has no standalone production CLI wrapper; core author must wire the continuous command and hard-reject legacy real `start --event`. T8/C2 source freshness/current deployment are not certified by these offline tests.
- Awaiting independent cross-review by `/root/l1_contract_review`; this report is implementation evidence, not C3 readiness, deployment, or live authorization.
