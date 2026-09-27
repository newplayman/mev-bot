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
- When that order's `ClosingWatch` later resolves to a WIN/LOSE/TIE verdict
  (or is swept as STILL_OPEN), `SignalPipeline._record_governor_simulated_outcome`
  calls `Governor.record_outcome()` with a verdict-derived simulated result
  -- see `tools/live/GOVERNOR_NOTES.md` for exactly how each verdict maps to
  a `result`/`realized_pnl_usd`/`gas_spent_wei` triple, and
  `governor_sim_wins`/`governor_sim_losses`/`governor_sim_outcomes_recorded`
  on `PipelineStats` for the resulting counters. STILL_OPEN records no
  outcome at all (the reservation is left outstanding).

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

## 3. Deviations from Specification (R19-GOV)
- See `tools/live/GOVERNOR_NOTES.md`'s "Spec Deviations and Unsure Points
  Flagged (R19-GOV)" section -- the failed-attempt gas fraction, the
  LOSE-vs-TIE `result` label choice, the fixed 3-flag per-asset CLI shape,
  and the non-expiring reservation model are all flagged there, not
  duplicated here.

## 4. Test Execution (R19-GOV)
- Unlike the note this superseded, `pytest` WAS run in this task's sandbox
  (not headless-blocked) against:
  - `tools/test_live_governor.py` (30 tests -- lifecycle, per-asset caps,
    persistence-across-restart, day rollover, kill switch, consecutive
    failures, total stop loss)
  - `tools/test_shadow_governor_integration.py` (7 tests -- evaluate-before-
    write ordering, decision/reasons recorded on the order, reservation
    firing on `would_allow_if_live`, `governor=None` backward compatibility,
    schema-shape equality with/without a Governor)
  - `tools/test_shadow_governor_simulated_outcomes.py` (6 tests -- WIN/LOSE/
    TIE/STILL_OPEN each driving `record_outcome` correctly via real
    `ClosingWatch` resolution through `SignalPipeline.handle_log`, plus the
    not-reserved and `governor=None` non-cases)
  - `tools/test_shadow_safety.py` and `tools/check_no_synthetic.py` (both
    still pass unmodified in behavior)
  All pass. `solc` is unavailable in this sandbox, producing 63 known,
  pre-existing, unrelated failures elsewhere in `tools/` (compilation-
  dependent tests); nothing in the Governor or its shadow integration
  depends on `solc`.
