# Governor Implementation Notes

R19-GOV rewrote the Governor's lifecycle to close audit finding M3: pre-R19,
`evaluate()` never accumulated anything and nothing anywhere ever called
`record_outcome()`, so the daily gas cap, daily loss cap, consecutive-failure
stop, and total stop-loss could never actually trigger. This file describes
the lifecycle as it exists now.

## Lifecycle

1. **`evaluate(order, order_id)`** -- a PURE pre-trade check. Runs all 9
   gates (below) against the order and the Governor's current `GovernorState`
   and returns a `GovernorDecision`. It does **not** mutate
   `daily_gas_wei_used`, `daily_loss_usd`, `consecutive_failures`, or
   `cumulative_loss_from_baseline_usd`. The only state it may change is a
   UTC day-boundary rollover (zeroing the *daily* counters when the clock has
   ticked into a new UTC day since the last call) -- a fact of the passage of
   time, not of the order under evaluation. It also unconditionally appends
   one line to the audit log.
2. **`reserve(order_id, gas_wei_estimate)`** -- called by the caller when
   `evaluate()` said `would_allow_if_live` (see below), *before* going on to
   (attempt to) execute the order. This is what makes the daily-gas-cap check
   correct for several orders in flight concurrently: without a reservation,
   N orders submitted back-to-back before any of their outcomes are known
   would each see the same (not-yet-updated) `daily_gas_wei_used` and could
   collectively blow through the cap.
3. **`record_outcome(order_id, result, realized_pnl_usd, gas_spent_wei)`** --
   called once the order's real-world outcome is known. `result` is one of
   `"success"` / `"revert"` / `"not_included"` / `"expired_unknown"`. This is
   the **only** place `daily_gas_wei_used`, `daily_loss_usd`,
   `cumulative_loss_from_baseline_usd`, and `consecutive_failures` actually
   change. It also releases `order_id`'s reservation (if any), regardless of
   outcome.

Every state-mutating call (the day-rollover/reservation-expiry branches of
`evaluate()`, `reserve()`, `record_outcome()`) persists `GovernorState`
atomically to `config.state_file` (temp-file-then-`os.replace`, fsync'd) so a
process restart does not reset a day's accumulated gas/loss, a live
consecutive-failure trip, or a total-stop-loss trip. A fresh
`Governor(config)` with no explicit `state=` loads that file automatically if
present.

### Reservation expiry (`"expired_unknown"`) -- Q1 review of PR #64

A reservation that is **never** resolved by `record_outcome()` (a shadow
closing watch that times out `STILL_OPEN`, a live tx whose receipt never
arrives) would otherwise leak forever: `daily_gas_wei_reserved` is
deliberately **not** reset by a day rollover (it represents genuinely
in-flight orders, independent of which day their outcome lands in), so it
would grow without bound and permanently bias `max_gas_per_day` against
later, unrelated orders. This was confirmed by the Q1 reviewer's own repro
(`scratch_reservation_leak_test.py`, ported into
`tools/test_live_governor.py` as
`test_reservation_leak_regression_20_unresolved_orders_never_falsely_reject`):
20 never-resolved orders rejected everything from order #4 onward, purely on
phantom reservations, with `daily_gas_wei_used == 0` the entire time.

Two mechanisms close this, both landing on the same `"expired_unknown"`
accounting path:

- **TTL expiry**: `evaluate()` first force-expires any reservation older
  than `config.reservation_ttl_seconds` (default **120s**, CLI
  `--governor-reservation-ttl-seconds`) before running its own checks. This
  also runs once whenever a `Governor` loads persisted state from disk (a
  previous process's stale reservations from before a restart).
- **Explicit shadow finalization**: `tools/shadow/pipeline.py` calls
  `record_outcome(result="expired_unknown")` directly the moment a closing
  watch resolves `STILL_OPEN` (any `reason_code` -- `NO_CLOSE_WITHIN_HORIZON`,
  `DATA_GAP`, `PENDING_ANCHOR_AT_SHUTDOWN`, `PAIR_NOT_WATCHED`), including at
  pipeline shutdown (`finalize_all_remaining` routes through the same
  `_finalize_closing` call) -- rather than waiting out the TTL.

`"expired_unknown"` releases the reservation and charges the reservation's
**full originally-reserved gas estimate** (the worst case -- the real
outcome is genuinely unknown) to `daily_gas_wei_used`, with **no** pnl change
and **no** effect on `consecutive_failures` (`GovernorState.record_outcome`'s
`success` parameter is `Optional[bool]`: `True`/`False`/`None` for
success/failure/unknown -- `None` leaves `consecutive_failures` completely
untouched, neither resetting nor extending a failure streak). It is counted
separately in `GovernorState.expired_unknown_count`, and in
`tools/shadow/pipeline.py`'s `PipelineStats.governor_expired_unknown`.

Note this is conservative accounting, not a magic fix that makes unresolved
orders free: a session with many genuinely-never-resolving orders will still
legitimately exhaust `max_gas_wei_per_day` once enough worst-case charges
accumulate -- that is the cap correctly protecting against unknown risk, not
a leak. What the fix guarantees is that `daily_gas_wei_reserved` itself never
grows unbounded, and that a stale reservation stops blocking *later,
independent* orders once it has been expired/finalized.

Each `reserve(order_id, gas_wei_estimate, target_block=None)` call also now
records a wall-clock `created_at_utc` (the TTL clock) and an optional
`target_block` (the order's target L2 block, recorded for audit/debugging
only -- never consulted by any gate or by TTL expiry, which is purely
wall-clock based).

### Recovering from a corrupt state file -- Q1 review of PR #64

If `config.state_file` exists but cannot be parsed as valid persisted state
(corrupted, truncated, from an incompatible format), the Governor does
**not** crash and does **not** silently start fresh as if nothing had
happened (a real prior day's risk counters, or an active kill-switch/
stop-loss/consecutive-failure trip, may be sitting in that file). Instead:

1. The bad file is renamed aside to `<state_file>.corrupt-<UTC timestamp>`
   (e.g. `governor_state.json.corrupt-20260927T120000Z`) -- never deleted.
2. That `Governor` instance answers **every** `evaluate()` call for its
   entire process lifetime with a hard reject + stop
   (`stop_reason` containing `STATE_CORRUPT`), regardless of any other
   config or state.
3. An operator must inspect the quarantined file (decide whether it holds
   real, recoverable history worth restoring, or can simply be discarded)
   and then **restart the process** before trading resumes -- there is no
   in-process way to clear this state; it is intentionally permanent for the
   lifetime of the affected instance.
4. If the quarantine rename itself fails (e.g. filesystem permissions), the
   Governor still refuses everything -- it never proceeds as if the corrupt
   file did not exist.

An explicit `state=` parameter to `Governor(config, state=...)` bypasses
loading `config.state_file` entirely (as it already did before this
mechanism existed), and therefore bypasses corrupt-file detection too --
useful for tests, or a caller managing state some other way.

## Gates Checked by Governor (`evaluate`)

1. `kill_switch`: checks `not config.kill_switch_file.exists()`; fails and
   sets `stop=True` if the file is present. Checked fresh on every call, not
   cached.
2. `live_trading_env`: checks `config.live_trading_env_flag is True` (backed
   by the `LIVE_TRADING` process env var).
3. `live_trading_config`: checks `config.live_trading_config_flag is True`
   (an explicit CLI/config opt-in, independent of the env var).
4. `max_borrow_per_trade` (**per asset**, R19-GOV): `order.flashloan_asset`
   is resolved to a lowercase token address (accepting either a raw address
   or one of the well-known labels `WETH`/`USDG`/`USDC` --
   `ASSET_LABEL_TO_ADDRESS`), then checked against
   `config.max_borrow_wei_per_trade_by_asset[address]`. An asset that fails
   to resolve, or that resolves but has no configured cap, **fails closed**
   (never silently unlimited) -- this replaces the old single scalar cap,
   which applied one wei number to both 6-decimal (USDG/USDC) and
   18-decimal (WETH) borrows alike.
5. `max_gas_per_trade`: checks `gas_wei_estimate <= config.max_gas_wei_per_trade`
   where `gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei`.
6. `max_gas_per_day`: checks
   `state.daily_gas_wei_used + state.daily_gas_wei_reserved + gas_wei_estimate <= config.max_gas_wei_per_day`
   -- the `daily_gas_wei_reserved` term is the R19-GOV addition: outstanding
   reservations from `reserve()` for orders whose outcome is not known yet.
7. `max_loss_per_day`: checks `state.daily_loss_usd < config.max_loss_usd_per_day`.
8. `max_consecutive_failures`: checks
   `state.consecutive_failures < config.max_consecutive_failures`; fails and
   sets `stop=True` on breach.
9. `total_stop_loss`: checks
   `state.cumulative_loss_from_baseline_usd < config.total_stop_loss_usd`;
   fails and sets `stop=True` on breach. Never reset by a day rollover.

`would_allow_if_live` is `all(risk_checks.values())` where `risk_checks`
excludes `live_trading_env`/`live_trading_config` -- i.e. "would every
*risk* gate have let this through, ignoring whether live trading is actually
turned on". This is the field shadow/replay mode uses to decide whether to
`reserve()`/simulate an outcome for an order, since `allowed` is always
`False` in shadow mode (the LIVE_TRADING flags are inert there).

## Defaults (R19-GOV, audit finding M3 #3)

- All numeric limits (`max_gas_wei_per_trade`, `max_gas_wei_per_day`,
  `max_loss_usd_per_day`, `max_consecutive_failures`, `total_stop_loss_usd`)
  and `max_borrow_wei_per_trade_by_asset` default to `0` / `0.0` / `{}` --
  fail-closed. A `GovernorConfig()` built with no explicit limits allows
  nothing.
- `kill_switch_file` / `audit_log_path` / `state_file` default under
  `~/.local/state/ats/governor/` (overridable via the `ATS_GOVERNOR_STATE_DIR`
  env var), **not** `/tmp` -- a live/micro-live deployment's kill-switch file
  and persisted risk counters must survive a routine `/tmp` cleanup or
  reboot. This class default is only a fallback for ad-hoc/script use of
  `GovernorConfig()` directly.
- `tools/shadow/runner.py` and `tools/shadow/replay.py` still **require**
  every `--governor-*` path/limit to be passed explicitly whenever
  `--governor-audit-log` is given (see
  `tools.live.governor.build_governor_from_cli_args`) -- there is no
  implicit-default path for a real run, only for the class default above.
  The one exception is `reservation_ttl_seconds` (default **120s**,
  `--governor-reservation-ttl-seconds`): it has a safe default and does not
  gate live trading the way the other limits do, so it is not in the
  required-if-enabled list.

## Shadow/replay integration (`tools/shadow/pipeline.py`)

- `evaluate()` now runs **before** the `ShadowOrder` is written (previously
  it ran after, which was purely cosmetic since nothing consumed the
  decision). The order is still written to the shadow stream
  **unconditionally** either way -- shadow mode wants the "what would the
  governor have done" data, not a filtered stream -- but the order now
  carries the decision on itself: `governor_decision`
  (`""`/`"ALLOWED"`/`"REJECTED"`), `governor_would_allow_if_live`,
  `governor_stop`, `governor_reasons`.
- When `would_allow_if_live` is `True`, the pipeline calls `reserve()`
  immediately (gated on `would_allow_if_live`, never on `allowed`, since
  `allowed` is always `False` in shadow mode).
- When a closing verdict (`WIN`/`LOSE`/`TIE`/`STILL_OPEN`, from the existing
  R18-SHADOW-OHIO in-process reconciliation) is finalized for a reserved
  order, `SignalPipeline._record_governor_simulated_outcome` calls the same
  `Governor.record_outcome()` a real live runner would call, with numbers
  derived from the verdict:
  - `WIN` -> `result="success"`, `realized_pnl_usd=`the order's own
    estimated net profit, `gas_spent_wei=`its full estimated gas.
  - `LOSE` -> `result="not_included"`, a conservative failed-attempt cost
    (`GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION`, currently `0.3`, of the order's
    gas estimate/cost -- an explicit estimate, not a measurement).
  - `TIE` -> the audit's explicit conservative choice: counted as a failure
    (`result="revert"`), same cost accounting as `LOSE`, never as a win.
  - `STILL_OPEN` (any `reason_code`) -> **Q1 review of PR #64**:
    `record_outcome(result="expired_unknown")` is called immediately (see
    the "Reservation expiry" section above) rather than leaving the
    reservation outstanding forever, which was a genuine leak. This also
    covers a watch finalized `STILL_OPEN` at pipeline shutdown
    (`finalize_all_remaining` routes through the same `_finalize_closing`
    call), so no reservation is silently abandoned when a run ends with
    orders still open.
  There is no separate "shadow Governor" object -- this runs on the exact
  same `Governor` instance wired into the pipeline; everything a
  shadow/replay run does with a Governor is inherently simulated (never
  signs or broadcasts anything).
- `governor=None` (the default -- no `--governor-audit-log` given) takes the
  exact same code path as before this task: no evaluation, no reservation, no
  simulated outcome, all `governor_*` stats stay at 0. **Q1 review of PR #64
  (M5)**: the 4 `governor_*` fields on `ShadowOrder` are additionally dropped
  entirely from the written JSON (not merely left at a neutral default) when
  the order was never evaluated by a Governor, so a `governor=None` run's
  on-disk schema stays byte-for-byte identical to the pre-R19-GOV field list.
  Object-level field access (`order.governor_decision`, etc.) is unaffected --
  only the JSONL wire format changes.

## RECOMMENDED MICRO-LIVE STARTING LIMITS -- PLACEHOLDERS, NOT APPROVED

**Nothing below is a recommendation this task is authorized to make binding,
and none of it has been reviewed or approved by anyone.** These are
placeholder numbers only, sized to be obviously conservative for a *first*
micro-live smoke run, meant to give whoever configures that run a concrete
starting point to challenge, not a value to copy in unreviewed. Every single
number below **requires explicit user/operator sign-off before a micro-live
run uses it** -- this file cannot grant that sign-off, and no prior audit or
task description in this repo has approved specific dollar or wei figures for
a real run.

| Limit | Placeholder | Rationale (also unapproved) |
|---|---|---|
| `max_borrow_wei_per_trade` (WETH) | 0.02 WETH | Small enough that a total loss of the whole borrowed principal is not a meaningful sum, for a FIRST run only. |
| `max_borrow_wei_per_trade` (USDG / USDC) | 50 USDG / 50 USDC | Same rationale, at each token's own 6-decimal scale. |
| `max_gas_wei_per_trade` | equivalent of ~$5 at run-start gas price | Bounds a single pathological gas estimate from being treated as sane. |
| `max_gas_wei_per_day` | equivalent of ~$25 at run-start gas price | ~5 full-price failed/successful attempts before the day's gas budget is exhausted. |
| `max_loss_usd_per_day` | $20 | A small, first-day loss ceiling -- deliberately tighter than any single trade's expected upside. |
| `max_consecutive_failures` | 3 | Stops the run after a short losing streak rather than after any single loss. |
| `total_stop_loss_usd` | $50 | A hard kill for the whole micro-live experiment, not just one day. |
| `stop_loss_baseline_usd` | (operator's actual funded balance at run start) | Must be set to a REAL, MEASURED balance, never guessed. |

Before ANY of these (or any other numbers) are used against real funds:

1. A human operator must explicitly approve each limit in writing (this file
   is not that approval).
2. `LIVE_TRADING` (env) and `--governor-live-trading-config-flag` (CLI) must
   both be explicitly set True by that same operator -- both gates exist
   precisely so no single flag flip is ever sufficient.
3. The kill switch file's location must be known to, and reachable by, the
   operator at all times during the run (see `--governor-kill-switch-file`).
4. `tools/live/signer.py` and `tools/live/submitter.py` remain unimplemented
   interfaces in this repository as of R19-GOV -- there is currently no
   signing or broadcast path at all, live or otherwise (see
   `tools/test_shadow_safety.py` / `tools/check_no_synthetic.py`, which this
   task keeps passing). A micro-live run additionally requires those to be
   implemented, reviewed, and separately approved.

### Spec Deviations and Unsure Points Flagged (R19-GOV)

- **Failed-attempt gas fraction**: `GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION =
  0.3` (in `tools/shadow/pipeline.py`) is an explicit estimate for a shadow
  LOSE/TIE's simulated gas cost, not a measurement of any real transaction --
  there is no existing "failed tx gas" concept elsewhere in this codebase to
  reuse. Flagged for review; a real measured distribution (once live data
  exists) should replace it.
- **TIE treated as `result="revert"`, LOSE as `result="not_included"`**: the
  audit only specified "TIE -> conservative: failed"; this task picked
  distinct `result` labels for LOSE vs TIE (both count as a failure
  identically for `consecutive_failures`/loss accounting) purely so the
  Governor's own audit log can distinguish the two verdicts if anyone reviews
  it later. This distinction is not load-bearing for any gate.
- **Per-asset borrow cap CLI flags**: implemented as three explicit flags
  (`--governor-max-borrow-wei-per-trade-{weth,usdg,usdc}`), matching this
  repo's existing fixed 3-asset universe (`tools/shadow/quote.py`'s
  USDG/USDC/WETH-only pricing), rather than a generic repeatable
  `KEY=VALUE` flag -- simpler and fail-closed-by-construction (argparse
  requires all three), but does not extend automatically if a 4th priced
  asset is ever added.
- **Reservations did not expire (FIXED by Q1 review of PR #64)**: the
  original version of this task left `daily_gas_wei_reserved`/
  `pending_orders` entries released only by a matching `record_outcome()`
  call, with no timeout -- flagged here as a known gap. Q1 review confirmed
  this was a genuine leak (a 20-order repro rejected orders from #4 onward on
  phantom reservations with zero real gas ever recorded) and it is now fixed
  via TTL expiry + explicit STILL_OPEN/shutdown `"expired_unknown"`
  finalization -- see the "Reservation expiry" section above. A crash
  between `reserve()` and any finalization is still eventually handled: the
  reservation survives the restart via the persisted state file, and TTL
  expiry runs once on that load.
- **A process that crashes and never restarts** still leaves a reservation
  outstanding forever in that scenario specifically (nothing runs
  `evaluate()`/Governor-load expiry if the process never comes back up at
  all) -- this is an inherent limit of an in-process TTL check, not
  something a smarter accounting scheme fixes; an operator restarting the
  process (even just to inspect state) is what triggers the load-time
  expiry sweep.
- **Reservation TTL default (120s) is a placeholder, not a measured value**:
  chosen as "long enough that a normal shadow/live latency doesn't spuriously
  expire an in-flight order, short enough that a genuinely abandoned
  reservation doesn't linger the whole session" -- not derived from any
  measured RH-chain confirmation-time distribution. Flagged for review
  alongside the other PLACEHOLDER limits above.
- **Test Execution**: unlike the original version of this file, R19-GOV's
  full test suite (`tools/test_live_governor.py`,
  `tools/test_shadow_governor_integration.py`,
  `tools/test_shadow_governor_simulated_outcomes.py`, plus the existing
  `tools/test_shadow_safety.py` / `tools/check_no_synthetic.py`) was actually
  executed via `pytest` in this task's sandbox and passes; `solc` was
  unavailable in that sandbox, but nothing in the Governor or its shadow
  integration depends on it (the sandbox's 63 solc-only failures are
  pre-existing and unrelated to this change).

## R20-LIVE (branch r20/live-core) -- Governor hardening (A8)

Nothing below approves any limit. The numbers still live only in `config/live_limits.placeholder.toml`
(`approved_by_user = false`, header "UNAPPROVED PLACEHOLDERS / 未经用户批准"); `tools/live/limits.py`
refuses to load it unless the caller passes `allow_unapproved=True` (tests / drills / `plan_health` only).

- **`stop_loss_baseline_usd` is now wired** (it was a dead field). `evaluate(..., eoa_equity_usd=X)`: when
  `stop_loss_baseline_usd > 0` and the caller passes the current equity, `total_stop_loss` also requires
  `baseline - equity < total_stop_loss_usd` (reason `BASELINE_DRAWDOWN`). Callers that pass no equity (the
  shadow pipeline) see no change. Baseline must be a MEASURED funded balance, never a guess.
- **`day_boundary_tz` is now wired** (it was a dead field). `"UTC"` keeps the old behaviour byte-for-byte
  (still through `get_current_utc_date()`); any other IANA name sets the calendar day that resets the daily
  counters, and an unknown name raises at construction.
- **`max_loss_per_day` counts what is still in flight.** The gate is now
  `daily_loss + sum(worst_loss_usd of every pending reservation) + this order's own worst case (gas_cost_usd)
  <= cap`, so realised daily loss cannot overshoot the cap by even one order. The old `daily_loss < cap`
  condition is kept as an additional condition. `reserve(order_id, gas_wei, target_block, worst_loss_usd=...)`
  stores the per-order worst case; a reservation made without one (the shadow pipeline) is charged
  `config.inflight_worst_loss_usd_default` (0.0 = old behaviour).
- **EOA balance floor** (`config.min_eoa_balance_wei`, 0 = off): `evaluate(..., eoa_balance_wei=B)` requires
  `B - reserved_gas - this_order_gas >= floor` (post-trade floor); an unknown balance with the floor
  configured is refused (`EOA_BALANCE_UNKNOWN`). A breach is a fuse: `stop=True`. The check key
  `eoa_balance_floor` is present only when the floor is configured.
- **Thread lock**: an `RLock` serialises `evaluate` / `reserve` / `record_outcome` / TTL expiry.
- Shadow with the Governor disabled is untouched; with it enabled, the only change is two extra audit-log
  fields (`inflight_worst_loss_usd`, `eoa_balance_wei`).

## R20-LIVE -- what else lives in tools/live (see LIVE_CORE_NOTES.md)

`live_plan.py` (A2 plan builder), `plan_health.py` (A3), `receipt_ledger.py` (A7), `drills.py` (A9),
`limits.py` (config loader). None of them signs or sends anything.

- **`max_orders_total`** (None = unlimited): hard cap on distinct order_ids ever reserved (canary 1, window 20). Counted
  at `reserve()`, persisted in the state file (`orders_total`), never reset by a day rollover; reaching it is a stop
  (`ORDER_BUDGET_EXHAUSTED`). The `max_orders_total` check key exists only when configured.
