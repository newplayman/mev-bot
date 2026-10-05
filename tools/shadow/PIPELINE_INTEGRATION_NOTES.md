# Pipeline Integration Notes: Governor Risk-Gate Integration

## 1. Shadow-Order JSONL Write Path Gating Check (updated by R19-GOV)
- As of R19-GOV, `SignalPipeline._finalize_quote_result` calls
  `self.governor.evaluate(order, order_id)` **before**
  `self.writer.write(order)` (previously evaluate() ran after the write,
  which was purely cosmetic since nothing consumed the decision -- see
  audit finding M3). The evaluated decision is now recorded directly on the
  `ShadowOrder` (`order.governor_decision`, `order.governor_would_allow_if_live`,
  `order.governor_stop`, `order.governor_reasons`) before it is written.
- The order is still written to the shadow stream **unconditionally**
  either way (a Governor rejection or stop never drops, branches around, or
  alters the `ShadowOrder` written to disk) -- shadow mode wants the "what
  would the governor have done" data, not a filtered stream.
- When `decision.would_allow_if_live` is `True`, the pipeline immediately
  calls `self.governor.reserve(order_id, gas_wei_estimate)` -- gated on
  `would_allow_if_live`, never on `decision.allowed` (which is always
  `False` in shadow/replay mode, since the `LIVE_TRADING` env/config flags
  are inert there; gating on `allowed` would mean a shadow run never
  reserves or records a single simulated outcome).
- When that order's `ClosingWatch` later resolves to a WIN/LOSE/TIE/STILL_OPEN
  verdict, `SignalPipeline._record_governor_simulated_outcome` calls
  `Governor.record_outcome()` with a verdict-derived simulated result --
  see `tools/live/GOVERNOR_NOTES.md` for exactly how each verdict maps to a
  `result`/`realized_pnl_usd`/`gas_spent_wei` triple, and
  `governor_sim_wins`/`governor_sim_losses`/`governor_sim_outcomes_recorded`/
  `governor_expired_unknown` on `PipelineStats` for the resulting counters.
  **Q1 review of PR #64**: STILL_OPEN (any `reason_code`) now calls
  `record_outcome(result="expired_unknown")` immediately -- releasing the
  reservation and charging its full gas estimate as a worst-case
  `daily_gas_wei_used` spend -- rather than leaving it outstanding forever,
  which was a genuine reservation leak (see `tools/live/GOVERNOR_NOTES.md`'s
  "Reservation expiry" section). This also covers a watch finalized
  STILL_OPEN at pipeline shutdown (`finalize_all_remaining` routes through
  the same `_finalize_closing` call).
- **Q1 review of PR #64 (M5)**: `ShadowOrder.to_json_line()` drops the 4
  `governor_*` keys entirely from the written JSON when the order was never
  evaluated by a Governor (`governor_decision == ""`), so a `governor=None`
  run's on-disk schema stays byte-for-byte identical to the pre-R19-GOV field
  list. Object-level access is unaffected.

## 2. Backward Compatibility with governor=None
- `SignalPipeline.__init__` declares parameter `governor: Optional[Governor] = None`.
- When `governor=None`, `self.governor` is stored as `None`.
- The evaluate/reserve block in `_finalize_quote_result`, and the simulated-
  outcome block in `_finalize_closing`, are both wrapped by
  `if self.governor is not None:`.
- All `PipelineStats` governor counters (`governor_allowed`,
  `governor_rejected`, `governor_would_allow_if_live`, `governor_stopped`,
  and the R19-GOV additions `governor_sim_outcomes_recorded`,
  `governor_sim_wins`, `governor_sim_losses`) initialize to `0` and remain
  `0`. The `governor_*` fields on every written `ShadowOrder` stay at their
  neutral defaults (`""` / `None` / `False` / `{}`).
- In `runner.py` and `replay.py`, omitting `--governor-audit-log` sets
  `governor = None` (via `tools.live.governor.build_governor_from_cli_args`).

## 3. Deviations from Specification (R19-GOV, updated by Q1 review of PR #64)
- See `tools/live/GOVERNOR_NOTES.md`'s "Spec Deviations and Unsure Points
  Flagged (R19-GOV)" section -- the failed-attempt gas fraction, the
  LOSE-vs-TIE `result` label choice, the fixed 3-flag per-asset CLI shape,
  the reservation-TTL default, and the "process never restarts" edge case
  are all flagged there, not duplicated here. The originally-flagged
  "reservations do not expire" gap is now FIXED (TTL expiry +
  `"expired_unknown"`), not merely flagged.

## 4. Test Execution (R19-GOV, updated by Q1 review of PR #64)
- `pytest` WAS run in this task's sandbox (not headless-blocked) against:
  - `tools/test_live_governor.py` (lifecycle, per-asset caps,
    persistence-across-restart, day rollover, kill switch, consecutive
    failures, total stop loss, reservation-leak regression, TTL expiry,
    `expired_unknown` accounting, corrupt-state-file quarantine/reject-all)
  - `tools/test_shadow_governor_integration.py` (evaluate-before-write
    ordering, decision/reasons recorded on the order, reservation firing on
    `would_allow_if_live`, `governor=None` backward compatibility,
    JSON-schema superset/pre-PR-schema-exact-match with/without a Governor)
  - `tools/test_shadow_governor_simulated_outcomes.py` (WIN/LOSE/TIE/
    STILL_OPEN each driving `record_outcome` correctly via real
    `ClosingWatch` resolution through `SignalPipeline.handle_log`, plus
    pipeline-shutdown finalization, not-reserved, and `governor=None`
    non-cases)
  - `tools/test_shadow_safety.py` and `tools/check_no_synthetic.py` (both
    still pass unmodified in behavior)
  All pass. `solc` is unavailable in this sandbox, producing 63 known,
  pre-existing, unrelated failures elsewhere in `tools/` (compilation-
  dependent tests); nothing in the Governor or its shadow integration
  depends on `solc`.

## 5. Pair Persistence Filter (R20-PERSIST)
- **Offline table builder** (`tools/persistence_table.py`):
  Aggregates census `episodes.jsonl.gz` by unordered canonical pair key (`min(a,b):max(a,b)`).
  Filters: only `CROSS_POOL` episodes, excludes `hurdle_status == UNKNOWN`, deduplicates repeated `episode_id`, excludes left-censored episodes from duration/le1 metrics.
  Guards: bad line rate guard (>0.1% raises RuntimeError), memory guard (RSS exceeded raises RuntimeError).
  Computes n, uncensored_n, censored_n, uncensored duration p50/p25, P(duration<=1), P(alive_end_of_plus3), arbitrage close fraction, last seen block.
  Flags `uncensored_n < min_samples` as `insufficient`.
  Output formats: compact table by default, `--full` for full metrics. Both write top-level `_meta` (`generated_at_utc`, `source_max_block`, etc.) and `pairs`.
- **Pipeline and Runner filter**:
  CLI flags: `--pair-persistence-file`, `--min-pair-persist-p50-blocks`, `--max-pair-close-le1-frac`, `--pair-persist-unknown {allow,drop}`, `--pair-persistence-max-age-hours`.
  Startup validation: providing `--pair-persistence-file` without an active threshold (`--max-pair-close-le1-frac` or `--min-pair-persist-p50-blocks`) is rejected upfront.
  Loader validation: fail-closed validation of every entry shape (dict values, finite float/int numeric fields, rejects NaN/inf/string/bool).
  Loader backward compatibility: seamlessly loads both legacy dict format and new `{"_meta": ..., "pairs": ...}` format.
  Filtered out signals are dropped with `PAIR_PERSISTENCE_LOW` or `PAIR_PERSISTENCE_UNKNOWN` and written to `dropped_signals.jsonl`.
  Default off: 100% byte-for-byte equivalent to baseline (no extra stats or run_summary keys emitted; all `pair_persistence_*` stats keys popped).
  When enabled: records sha256, metadata (`generated_at_utc`, `source_max_block`), drop counters, lookups/hits, unknown/insufficient processing counters, and 0-hit mismatch warning in `run_summary.json`.
