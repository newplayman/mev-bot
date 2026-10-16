# T475 review clarification 1

This note supplements `review.json`; it does not change its verdict or overwrite any prior artifact.

The `review.json` field `gas_review.replay_safe_facts.reserve_wei = 9,374,976,000,000` reproduces the raw T464 trace field. In the trace writer, `tests/test_t464_live_rpc42_replay.py:90` reads `result['gas']['cost_cap_wei']`; `early_smoke.py:496` has already set that field to `final_cost`, and test line 104 asserts the trace alias equals actual transaction cost. It is therefore the replay cost, not the authorized ledger reservation.

The authorized T472 reservation is **9,454,536,000,000 wei** (`native_wei.py:28`). The replay transaction cost is **9,374,976,000,000 wei** (`156,000 × 60,096,000`), leaving **79,560,000,000 wei** below the reservation. For a `not_submitted` ledger terminal, actual ledger fee remains **0 wei**. The independent verdict remains **REJECT** for source-pin drift and missing post-lock same-round reconciliation binding.

Structured correction: `REVIEW-CORRECTION-1.json`. Supplemental hashes: `EVIDENCE-SHA256-ADDENDUM-1.txt`.
