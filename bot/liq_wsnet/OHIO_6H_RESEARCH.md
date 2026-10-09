# Ohio six-hour research runbook

This runbook prepares a bounded shadow/timing observation only. The mirror and observation scripts are not run by this task; wait for parent authorization before connecting to Ohio. No service manager, clock service, cron, or production route is changed.

The input mirror contains only the existing T8 `predictions.jsonl`, `events.jsonl`, and `heartbeat.json` files. Keep the source at the configured T8 shadow directory for PID 24301; never read `~/rh`. The adapter reuses the live T8 prediction stream and event stream. It does not start a predictor or query a feed.

`mirror_t8_inputs.sh` copies append-only JSONL with rsync append verification and refreshes the small heartbeat file every five seconds. It never uses `--delete`. Run it from the machine that can read the T8 data only after the parent authorizes the target. The remote input directory must be a dedicated observation directory.

On Ohio, `observe_6h.sh` starts the adapter and timer for six hours. The adapter reads raw integer `seized_assets_raw` or `repaid_shares_raw` only; the current T8 schema has rounded `debt_usd` and therefore produces `SKIPPED_MISSING_OR_AMBIGUOUS_RAW_AMOUNT` until a reviewed source provides exact units. Missing/stale gas, ETH/USD, nonce, contract address, or min-profit inputs are recorded as skips while adapter and timer heartbeats continue.

All outputs remain under `LIQ_OBSERVE_DIR`: `adapter-events.jsonl`, `adapter-heartbeat.jsonl`, `calls.jsonl`, `timer-events.jsonl`, `heartbeat.jsonl`, `guard-state.jsonl`, and stdout logs. The guard journal and event log fsync appends. If `LIVE_STOP` appears, the timer refuses each pending attempt. The optional RPC path is disabled by default and requires a parent-approved budget; it verifies runtime code with `eth_getCode`, verifies `owner()` with `eth_call`, then makes only an `eth_call` for the contract intent. Empty return data is UNKNOWN.

After the window, `accept-observation` requires at least three actual T8 Liquidate events with a prior matching T* prediction. If fewer events arrive, the sample is insufficient and must be reported that way. A successful timing observation does not establish contract settlement, gas, or profit; C1/fork and C3 cash-flow evidence remain separate gates.
