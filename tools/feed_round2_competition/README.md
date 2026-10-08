# T006 offline competition adapter

Run from the repository root:

```sh
python3 tools/feed_round2_competition/analyze.py SNAPSHOT_ROOT --out OUTPUT.json
```

The tool reads JSON, JSONL, log, and text evidence under the snapshot root and rejects an input set larger than 256 MiB. It supports `file_snapshot` envelopes, extracts `order_timing`, `canonical_batch_eval`, and `node_ws_log_arrival`, and converts only exact transaction-hash joins from decoded `feed_tx` records. Raw/base64 feed frames never count as a transaction match. It pairs block-final eval with the exact trigger-log block when the event receive timestamp joins uniquely; otherwise it marks quote-block fallback explicitly.

For competitor positions, it decodes the static `PoolGuard[]` portion of our landed `executeArbGuarded` transaction, gathers Swap logs for every guarded pool, and joins transaction hashes into full blocks for `from`/`to`/index/count. This reports same-pair pool activity; it does not establish a completed profitable arbitrage. Receipt logs are required to report `ArbExecuted` gross or `ArbSkipped.guardIndex`. UTC values derived from a same-node wall/monotonic calibration are labeled estimates, and event monotonic timestamps remain primary.

This is an adapter, not a verdict generator. In particular, a transaction touching a pool is not sufficient evidence that it completed the same arbitrage, and skip attribution remains `UNKNOWN` unless per-order RPC parameters, returned blocks and selected-pool log queries establish complete coverage. Guard classifications describe state evidence and explicitly do not establish a root cause; weaker snapshots still preserve price-match facts.

Historical sibling snapshots under a `snapshots` directory are scanned in two bounded passes to recover only per-order events/timing and exact eval/log timestamp joins. Historical RPC and ledger are excluded. Source SHA256 and scan budget are recorded; budget overflow raises rather than returning a completed analysis.
