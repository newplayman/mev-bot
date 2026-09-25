# Governor Implementation Notes

### Gates Checked by Governor (`evaluate`)
1. `kill_switch`: checks `not config.kill_switch_file.exists()`; fails and sets `stop=True` if file is present.
2. `live_trading_env`: checks `config.live_trading_env_flag is True`.
3. `live_trading_config`: checks `config.live_trading_config_flag is True`.
4. `max_borrow_per_trade`: checks `order.flashloan_amount_wei <= config.max_borrow_wei_per_trade`.
5. `max_gas_per_trade`: checks `gas_wei_estimate <= config.max_gas_wei_per_trade` where `gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei`.
6. `max_gas_per_day`: checks `state.daily_gas_wei_used + gas_wei_estimate <= config.max_gas_wei_per_day`.
7. `max_loss_per_day`: checks `state.daily_loss_usd < config.max_loss_usd_per_day`.
8. `max_consecutive_failures`: checks `state.consecutive_failures < config.max_consecutive_failures`; fails and sets `stop=True` on breach.
9. `total_stop_loss`: checks `state.cumulative_loss_from_baseline_usd < config.total_stop_loss_usd`; fails and sets `stop=True` on breach.

### State Mutation Guarantees
- `evaluate()` does not mutate `daily_gas_wei_used`, `daily_loss_usd`, `consecutive_failures`, or `cumulative_loss_from_baseline_usd`. It only updates `current_day` and resets `daily_gas_wei_used` and `daily_loss_usd` to 0 when `state.current_day != get_current_utc_date()`.
- `record_outcome(gas_wei_used, realized_pnl_usd, success)` is the only mutator for running execution totals (`daily_gas_wei_used += gas_wei_used`, `daily_loss_usd += max(0.0, -realized_pnl_usd)`, `cumulative_loss_from_baseline_usd -= realized_pnl_usd`, `consecutive_failures = 0 if success else consecutive_failures + 1`).

### Signer Method Name vs Scanner Token Tension (Part 2)
- `tools/live/signer.py` declares the abstract method `def sign_transaction(self, tx: dict) -> bytes:`.
- A naive substring scanner checking for `sign_transaction` flags this declaration.
- Flagged: The scanner for `tools/live/` should distinguish between method declarations (`def sign_transaction`) and execution calls or account import methods (`Account.from_key`, `Account.from_mnemonic`, `eth_account`).

### Spec Deviations and Unsure Points Flagged
- **Import Strategy in Tests**: `test_governor.py` implements `try: from tools.live... except ImportError: from ...` so the test suite can be imported both when placed in the repo root and when run directly against `/tmp`.
- **max_loss_per_day Evaluation**: Evaluated as `state.daily_loss_usd < config.max_loss_usd_per_day` using current pre-execution state. Because `Governor` does not contain an ETH/USD oracle feed to price gas in USD, `order.gas_cost_usd` is not projected into `daily_loss_usd`.
- **Stop Reason Formatting**: When multiple hard-stop conditions trip in a single evaluation (e.g. kill switch and consecutive failures), `stop_reason` joins each active reason with `; `.
- **Test Execution**: Per the sandbox constraint, pytest was not executed; test functions specify exact assertions for caller execution.
