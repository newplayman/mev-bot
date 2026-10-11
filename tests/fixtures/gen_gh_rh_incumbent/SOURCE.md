# Raw fixture provenance

These are byte-preserved parsed JSON response results copied from the bounded read-only RH RPC pilot. The original HTTP JSON-RPC envelopes and their separate response-body hashes are recorded in the external ledger/manifest; the P3 receipt envelope body was overwritten during the initial multi-process-ID defect, so the standalone parsed result is not represented as the original full HTTP body.

- `p3_anchor_block.json` SHA256 `3636e5cb9af91d4e1719a08358fee7b83573ef6284f50fa196ed9e17444734a9` (1995 bytes)
- `p3_v2v3_block_trace.json` SHA256 `ee6abead3fbcf96a5d8381b4f885a83c733ce0bc4470c215594f5f1cae530531` (58628 bytes)
- `p3_v2v3_receipt.json` SHA256 `fef4548c9b0379eae8624eb47bbc162dc56ed4fcfb401e687d3a693d9339415a` (5343 bytes)
- `recent_block_trace.json` SHA256 `fa25a062b92b5e15a0a97a139e04344bc5a1c165d2c0e172449e0f5f2ca01f46` (32890 bytes)
- `recent_head_block_rpc.json` SHA256 `850cf12d96076c75d52cf200be58a1f482ed13813652131b6c03d5a1bf242cc3` (2167 bytes)
- `recent_v3_receipt.json` SHA256 `89246d85ebe182396b7379781aec82433e2ca315eefbbc37591fbd9d318b0d08` (3832 bytes)

## External raw response references

References point to the preserved first pilot output and its original request ledger. They are evidence references, not new copies.

- P3 anchor block response `raw_0001_eth_getBlockByNumber.json`: body SHA256 `9ec41419372854f15a8e0185fb825e4d098834caec73ed3de6f80b1ef2d464b1`.
- P3 full-block trace response `raw_0003_debug_traceBlockByNumber.json`: body SHA256 `78f5b5f8bfd03bd24052d2706cace68d10e28ea7d658bdaa996614d3c9441156`.
- P3 receipt request for `0xbb21…32cc48d`, run-local request ID 2: original body SHA256 `6427e09f2d82879466e1f4676cd0ec29745234b0c7129567fa2160b32324f8dc` in the ledger. Its raw file was overwritten by a later reused ID; the response cannot be independently re-read from that path.
- Recent receipt body `raw_0004_eth_getTransactionReceipt.json`: SHA256 `a6a6694b5648674e8f6e4d38363bf178f3f208543e439b5206e99344cc8d9b69`.
- Recent full-block trace response `raw_0004_debug_traceBlockByNumber.json`: SHA256 `81b0c44e606362c5c23eeb0e2125a3210d66f916b7ff4f9c7762f2be41552293`.
- Recent receipt and trace bind the tx hash at `transactionIndex=3`, receipt block number/hash, token Transfer integers and gas fee. That pilot did not preserve a matching full block header, so it is not claimed as a full-block-order proof.
