# r20/node-provider: own Nitro node as the ONE read channel (design, base a6ba740)

## 1. Switches (engine; every one defaults to "off" => a6ba740 behaviour byte for byte)
- `--node-read-http <url>` + `--node-read-ws <url>` (both or neither) + `--node-read-allow-host <ip>`.
- allow-host must be an RFC1918 IPv4 literal (10/8, 172.16/12, 192.168/16) and BOTH URLs must name it exactly. Plain http/ws is allowed ONLY for
  that host (any port); a public host is never accepted (it cannot be the allow-host), so public stays https/wss-only. No userinfo / path / query.
- `--ru-limit-mode {chainstack,off}` (default chainstack). `off` only together with the node flags (on Chainstack it would bill without a limit).
- `--node-max-lag-blocks N` (default 3). `--node-read-fallback` is NOT implemented: in node mode Chainstack is never contacted at all.
- Node URLs carry no key (may be printed / logged). Chainstack URL scrubbing is untouched.

## 2. Read takeover
- live_runner: executor read transport, sync-gas reader, balance cache, head-anchor refresher, gas-price cache, receipt reads (the submitter reads
  through the runner's budgeted transport) = `HttpTransport(node, allow_rfc1918=True)` (`LiveRunner._node_read_transport`). Node + fast-read
  endpoint together is a config error (ONE read channel). `--max-rpc-calls` / `--cu-budget` stay in force.
- shadow session (`runner.run_session`): `provider_config` = `node_provider_config(...)` (re-validated) instead of env/`--secrets-file`
  (not even read); quotes (`JsonRpcHttpClient`), getLogs backfill and the logs/newHeads WS (`WsFeedRunner(ws_url=node ws)`) all go to the node.
- RU: `off` => `PipelineConfig.ru_budget_per_hour=None`: `RuMeter` keeps counting + writing ru_meter.jsonl, no bucket, no degradation ladder.

## 3. Send invariant
- Sends: only `LiveSubmitter._send_transport` = `HttpTransport(cfg.sequencer_url)`, `SubmitterConfig` pins sequencer to the official https host.
- Added belt and braces (`node_provider.assert_not_node_send_target`: not RFC1918, not the allow-host, not a node URL host, https + official host):
  at `validate_config` (node mode), in `LiveSubmitter._send_raw` (cfg.sequencer_url) and in `HttpTransport.post` for every `eth_send*` method
  (so a node / read transport can never carry a send even if mis-wired). `validate_endpoint(allow_rfc1918=)` is node-read only, never for sends.

## 4. Startup + runtime
- `LiveRunner.startup`: after the normal chain-id check, in node mode `check_node_startup`: node `eth_chainId==4663`, node `eth_blockNumber` vs the
  official `https://rpc.mainnet.chain.robinhood.com` head; lag > `--node-max-lag-blocks` (or any unreadable answer) => StartupCheckFailed (exit 3).
- WS down: `WsFeedRunner` already reconnects with backoff + getLogs backfill (against the node). NEW fail-closed gate in node mode only
  (`Engine._dispatch`): an order is NOT processed unless the pipeline's `FeedHealth` is healthy and has no unresolved gap (no pipeline / no answer /
  exception => not ok). Dropped orders are counted (`engine.node_provider.feed_unhealthy_drops`) + `node_feed_unhealthy_drop` events.

## 5. Not done / notes
- `--rpc-rate-limit` (25 RPS local limiter, Chainstack-sized) is a separate existing switch: set it explicitly for the node if wanted.
- Tests: `tools/live/test_node_provider.py`; mutants: `python3 -m tools.live.mutation_check_node_provider --jobs 3` (46 mutants).
