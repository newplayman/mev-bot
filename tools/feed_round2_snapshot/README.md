# T006 round-two snapshot tool

This tool captures only bounded, read-only T006 evidence. The node producer is
`remote_reader.py`; send that source through SSH stdin and keep stdout on the
Mac. It uses `nice(19)`, never creates a node file, starts no subprocess, and
does no RPC. It reads only:

- `/home/ubuntu/rhlive/run/{canary,window}/state/{events,ctl_trace}.jsonl`
- `/home/ubuntu/rhlive/run/{canary,window}/diag/engine_diag*.jsonl`
- `/home/ubuntu/rhlive/run/{canary,window}/diag/blockfinal_timing.jsonl`
- `/home/ubuntu/rhlive/run/{canary,window}/engine.log`
- `/home/ubuntu/rhlive/run/{canary,window}/bridge_out/runner_orders.jsonl`
- `/home/ubuntu/rhlive/bridge-state/ledger/receipt_ledger.jsonl`

For example, the parent can generate the stdin body with `--emit-remote-body`,
pipe it into its authorized SSH invocation, and tee/compress the resulting
JSONL outside the node. To materialize a saved stream, use `--ingest --out-dir`
with a new path. `--offline FIXTURE_DIR` exercises the local directory adapter
without SSH or RPC. Both output modes refuse to overwrite an existing snapshot.

Per-file caps are 8 MiB for events and 32 MiB otherwise; the whole snapshot is
capped at 256 MiB. Large engine/diag files retain recent `order_timing`,
`[block-final]`, canonical batch evaluation, and send-return lines plus a tail.
Every absent requested path and every truncation is listed in `manifest.json`.
Sensitive key-like JSON fields and text assignments are redacted before output.

Optional RPC enrichment is off by default. The parent must explicitly supply
`--rpc-url` (explicit loopback port 8547 only) and repeat `--pool` with known
whitelist entries. The implementation allows only `eth_getTransactionReceipt`,
`eth_getBlockByNumber`, `eth_getLogs`, and `eth_getTransactionByHash`, and only
issues receipt/block/log requests for hashes recorded as sent in the captured
events, ctl trace, or runner-order records. Full blocks cover qb through qb+3;
if the receipt lands later, its landing block is fetched separately and the
manifest marks the qb window as clipped. Block evidence retains transaction
hash/index/from/to/input so order and guard-pool calldata can be decoded, while
omitting nonce and value. V2/V3 logs filter pool addresses and swap topics;
V4 logs filter the PoolManager address, Swap topic, and the supplied pool IDs
in topic1. RPC calls are spaced at 100 ms or more. No wallet discovery,
balance, nonce, debug trace, or signing methods are present. T006's one-task P4
exception is labeled `explicitallow_T006` in the RPC evidence and applies only
when this script is invoked for T006.

`manifest.schema.json` documents the snapshot manifest. Local source JSONL is
under `files/`; optional receipt, block-position, and whitelisted trigger-log
evidence is under `rpc/`.
