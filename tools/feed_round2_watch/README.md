# T006 bounded watcher

This code is an explicitly invoked Mac-side runner. It never starts automatically. It uses the fixed authorized SSH destination `ubuntu@18.191.158.48` with the identity file referenced by `~/.ssh/aws-rh.pem`; each remote Python body is sent on stdin, runs under `nice -n 19`, and creates no node files. The one-minute lightweight poll reads only `run/{canary,window}/state/{events,ctl_trace}.jsonl` tails and `/proc/<pid>/stat` for the expected engine and bridge PID/start-time pairs. Health stop uses only explicit `head_lag_ms` or `head_lag_s` fields; block timestamps or integer block lag are never interpreted as elapsed seconds. It stops on either identity mismatch, a recorded head lag above one second, the UTC deadline, two ordinary consecutive poll/snapshot errors, or the 10 GB raw-output cap.

Only hashes newly observed as actual `order_sent` events trigger a detailed snapshot and RPC enrichment. Canary and window events count; the historical ledger is not used to discover orders. On the node, RPC requests go only to `127.0.0.1:8547`, use receipt/transaction/full-block/selected-pool-log methods, and are spaced at no more than 9 requests per second. Receipt and query errors are kept as JSON records. The loopback RPC endpoint is never called from the Mac. Full-block range is capped at eight block numbers including landing when it lies outside the initial range. Full-block transactions retain only hash, index, from, to, and input. No balance, nonce, trace, or write methods are issued.

Optional `--capture-dir` streams the existing local `.jsonl.gz` captures through `feed_stage0_decoder.py`; it records decoder-derived transaction hashes and recovered sender/recipient/input with source frame mono/wall time, frame index, transaction count, and feed sequence. It scans at most 1 GB compressed per indexing pass. A missing or incomplete capture produces no synthesized feed time.

Example for parent-controlled launch (not run by this worker):

```sh
python3 tools/feed_round2_watch/runner.py \
  --out-root ../mev-bot-artifacts/ops/t2/feed/T006-logs/watch-worker \
  --artifacts-root ../mev-bot-artifacts \
  --capture-dir ../mev-bot-artifacts/ops/t2/feed/T006-capture
```

The final `state.json` records the unique actual send count (`actual_sample_count`), poll count (`sample_count`), raw byte count, child/window identities, stop reason, paths, and errors. RPC evidence and per-order query coverage are append-only in `rpc-evidence.jsonl` and `rpc-query-coverage.jsonl`; decoded feed rows and matching node log/head arrivals are cumulative in `decoded_feed.jsonl` and `node_ws_evidence.jsonl`. At 10 reconciled orders, each additional 30, and window end, the runner invokes the competition analyzer and renders reports. A report is `[DONE]` only when it has at least 10 analyzer rows and its transaction hashes exactly reconcile to observed sends. Missing data remains UNKNOWN; fewer than 10 orders are marked DEGENERATE.
