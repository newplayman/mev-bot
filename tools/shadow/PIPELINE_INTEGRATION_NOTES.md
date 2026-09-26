# Pipeline Integration Notes: Governor Risk-Gate Integration

## 1. Shadow-Order JSONL Write Path Gating Check
- In `/tmp/pipeline.py` (lines 183-184):
  `self.writer.write(order)` and `self.stats.shadow_orders_written += 1` execute before the `if self.governor is not None:` evaluation block on line 186.
- A Governor rejection (`decision.allowed == False`) or stop signal (`decision.stop == True`) increments `self.stats.governor_rejected` or `self.stats.governor_stopped`; it does not drop, branch around, or alter the `ShadowOrder` written to disk.

## 2. Backward Compatibility with governor=None
- `SignalPipeline.__init__` declares parameter `governor: Optional[Governor] = None`.
- When `governor=None`, `self.governor` is stored as `None`.
- The evaluation block in `_try_signal` is wrapped by `if self.governor is not None:`.
- All four `PipelineStats` governor counters (`governor_allowed`, `governor_rejected`, `governor_would_allow_if_live`, `governor_stopped`) initialize to `0` and remain `0`.
- In `runner.py` and `replay.py`, omitting `--governor-audit-log` sets `governor = None`.

## 3. Deviations from Specification
- Zero deviations. All CLI flags, field names, dataclass fields, and behavior match the prompt specification.

## 4. Unverified Items Flagged for Review (Headless Sandbox Constraints)
- Per headless sandbox constraint, no shell/pytest execution was run to execute tests.
- `tools/test_shadow_governor_integration.py` monkeypatches `judge_pair`, `quote_signal`, `compute_net_profit_usd`, and `build_exec_sim_arb_v4_calldata` rather than constructing raw ABI log events, because external pool contracts and RPC fixtures are not available in this environment.
- The test suite defines 4 specific tests to run with `pytest tools/test_shadow_governor_integration.py`:
  1. `test_shadow_order_gets_gas_fields_populated`: checks `order.gas_estimate_units == DEFAULT_MEDIAN_GAS_USED` and `order.gas_price_wei == config.base_fee_wei`.
  2. `test_governor_none_by_default_is_fully_backward_compatible`: checks `governor=None` allows execution and leaves governor stats at 0.
  3. `test_governor_wired_increments_stats_on_reject`: checks rejection increments `governor_rejected` to 1 while `shadow_orders_written` is 1.
  4. `test_governor_does_not_mutate_shadow_order_stream_shape`: checks dataclass keys and JSON record schema are identical with or without Governor.
