# R20-LIVE core: plan + risk + bookkeeping (no signing, no sending)

Branch `r20/live-core`. Everything here is offline and keyless. Signing/sending belongs to `r20/live-signer`.

| Piece | File | What it guarantees |
|---|---|---|
| A2 plan builder | `live_plan.py` | `minProfit` is a GROSS-profit floor `ceil((gas_est x buffer + tax + target_net)/quote_usd x 10^dec)` (Decimal, rounds up); `maxBlockNumber = l2_head_at_signing + slack`, `deadline = now + slack`; refuses with a stable reason code instead of raising; self-checks the calldata through the independent decoder. |
| A3 health | `plan_health.py` | zero-RPC report: decode OK-rate, old-basis `minProfit < gas` share, new-basis plannable share + first-refusal reasons, maxBlock slack distribution. |
| A7 ledger | `receipt_ledger.py` | durable `order_id <-> tx_hash <-> nonce <-> reservation` (fsync'd JSONL + atomic snapshot, torn tail repaired, mid-log corruption fail-closed); receipt -> `Governor.record_outcome`; a late/duplicate receipt is an alert, never a rewrite. |
| A8 governor | `governor.py`, `limits.py`, `tax_gate.py`, `config/live_limits.{placeholder,conservative}.toml` | see GOVERNOR_NOTES.md "R20-LIVE". Limits are read from a file; the repo holds only UNAPPROVED placeholders. |
| A9 drills | `drills.py` | kill file, 3-failure breaker, `kill -9` restart, STATE_CORRUPT, probe-receipt accounting; fake submitter / fake receipts only. |

## Design choices worth a second look

- Receipts: gas = `gasUsed x effectiveGasPrice` as reported. On Nitro the L1 part is already inside `gasUsed`
  (`gasUsedForL1` is a subset), so it is stored under `settlement["l1"]` and NOT added again (`l1_fee_wei`
  reserved, always `None` for now).
- Spend cap settlement (`--spend-cap-settle-actual`): On Robinhood / Arbitrum Orbit (CHAIN_ID=4663),
  total execution cost is `gasUsed x effectiveGasPrice`. If migrating to OP-stack chains where L1 data fee
  is billed separately (`l1Fee`), actual fee calculation must be revisited to avoid under-counting spend.
  When enabled (`--spend-cap-settle-actual on`), settlement bounds enforce `gasUsed > 0`, `effectiveGasPrice > 0`,
  and `actual <= worst` (in default `off` mode, gasUsed=0 or effectiveGasPrice=0 receipts parse cleanly without halt,
  matching baseline e430a2c). Calculating `new_spent = spent_upper - diff` validates `new_spent >= 0` before mutating
  in-memory or persisted state (m2, independent of assertions).
  **Manual halt handling runbook (I1/I2)**:
  1. `actual > worst` (`malformed_receipt`): Chain actual fee exceeds signed worst-case (`gas_limit * max_fee_per_gas`).
     Submitter halts and keeps worst-case without clamping (so `spent_upper` temporarily under-counts actual spend).
     *Action*: Human must inspect on-chain tx, verify real fee, and **manually credit the overage when clearing state**
     (`spent_upper_wei += (actual - worst)` in `submitter_state.json`), clear `in_flight`, set `halted` to `null`.
  2. Malformed numeric receipt (`malformed_receipt`): Receipt returns `gasUsed <= 0` or `effectiveGasPrice <= 0` in `on` mode,
     or missing/invalid fields/hash mismatch. Submitter halts and keeps worst-case and `in_flight`.
     *Action*: Verify RPC node responses against backup/archive node. If valid on chain, reconcile fee and clear `in_flight`/`halted`.
  3. Negative settlement refund (`spend_settle_negative`): Calculated `new_spent = spent_upper - diff < 0`.
     Indicates `spent_upper_wei` was externally tampered or reset while an order was in flight.
     *Action*: Do NOT blindly clear halt. Audit state file modifications, re-sum actual cumulative spend from session receipts,
     write true total into `spent_upper_wei`, reconcile `in_flight` order, and clear `halted`.
- Governor is authoritative for what it has booked. A ledger entry whose reservation vanished from
  `Governor.pending_orders` (TTL expiry, or a crash between `record_outcome` and the ledger commit) is closed as
  `governor_settled`; a receipt arriving afterwards is a `late_receipt` and is never booked a second time
  (`record_outcome` on an unknown reservation WOULD charge the gas again).
- tokenQuote is whitelisted (WETH, USDG by default; `LivePlanConfig.quote_tokens`). tokenBase is NOT whitelisted:
  it must pass `tax_gate.py` -- for EVERY pool leg the persistent tax cache (`rh_tax_probe_cache.json`) must hold a
  fresh (<= the cache's own 24h TTL), rule_version-matching, status OK entry with deficit_bps == 0. Codes:
  `PLAN_TAX_UNKNOWN` (no cache / no entry / failed status / no deficit / rule mismatch), `PLAN_TAX_STALE`
  (older than TTL or timestamped in the future), `PLAN_TAX_NONZERO`; precedence NONZERO > UNKNOWN > STALE.
  Lookup keys come from the shadow package's own read-only recipient resolver (live -> shadow import only).
  `require_base_tax_clear=False` exists solely for plan_health's "profit gate in isolation" pass.
- Limits: `config/live_limits.conservative.toml` (tier chosen by the user, still `approved_by_user=false` until the
  orchestrator confirms each number). The per-trade borrow cap is stated in USD and converted by the loader at load
  time (rounded down; WETH at the runner's `eth_usd`, stables at `stable_usd`=1.0). Stages `canary` (1 order) and
  `window` (20 orders) set `GovernorConfig.max_orders_total`, counted at `reserve()`, persisted, never reset daily.
- `gas_limit_est` default is 700,000 (was a 1,000,000 placeholder, then 600,000): `eth_estimateGas` for our contract
  measured 384k-535k in the R2 diagnosis and p50 520k / p90 625k / max 685k in the R2 rerun. `slack_blocks` default is 25 (was 3, then 5) and `slack_seconds` 3 (was 2): the runner rebuilds the plan right before signing
  with `maxBlockNumber = max(shadow quote block, newest public-RPC head) + slack_blocks` and `deadline = signing time +
  slack_seconds`, and refuses to sign with less than 15 blocks / 1.5 s left (final safety review, MAJOR-1). The public RPC
  head trails the sequencer by 2-6 blocks and the tx still has to reach the sequencer.

## Mutation results (all killed by the committed tests)

Run with a throwaway script that patches one source line, runs `pytest tools/live tools/test_live_governor.py`,
and restores the file.

| # | Mutation | Killed by |
|---|---|---|
| M1 | minProfit back to 0.95 x est_net | test_live_plan::test_min_profit_is_gross_basis_and_exact (+6) |
| M2 | maxBlock = trigger block + 2 (head taken from the order, slack 2) | test_live_plan::test_max_block_and_deadline_are_rederived_from_signing_time_head (+2) |
| M3 | daily loss ignores in-flight worst case | test_governor_r20::test_daily_loss_counts_in_flight_worst_case (+4) |
| M4 | late receipt may rewrite settlement | test_receipt_ledger::test_late_receipt_cannot_rewrite_a_settled_outcome, drills (+8) |
| M5 | order<->tx mapping not persisted (a: no log/snapshot, b: bind_tx not logged) | test_receipt_ledger::test_mapping_survives_restart_before_any_snapshot, test_drills crash drills (+10/+11) |
| M6 | Governor lock removed | test_governor_r20::test_state_touching_methods_hold_the_lock |
| M7-M18 | hooked V4 allowed, minProfit rounds down, token whitelist off, baseline unwired, EOA floor off, tz unwired, self-check off, L1 gas double-counted, Algebra allowed, amount cap off, ledger sync off, torn tail not truncated | one or more dedicated tests each |
| T1-T6 | tax gate: UNKNOWN passes (missing entry / cache None / failed status), STALE passes, NONZERO passes, only first leg checked, rule_version ignored, gate not wired | dedicated tests in test_live_plan / test_plan_health |
| O1-O4 | order budget never trips / not counted at reserve, USD cap rounds up, WETH cap not converted at eth_usd | test_governor_r20 |
