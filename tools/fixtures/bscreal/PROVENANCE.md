# tools/fixtures/bscreal/ — provenance

## real_tx_59dec1fd_excerpt.jsonl.gz

Byte-exact excerpt extracted from a **read-only sealed segment** of the live
BSC forward collector (PID 2876106, worktree `ATS_R14BSCINT_wt`). No bytes
were regenerated, re-encoded, or hand-edited; each line below was extracted
verbatim with `zcat | sed -n '<line>p'` and re-gzipped without modification.

- Source file (absolute path, read-only, not modified):
  `/home/u00/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward/segments/segment_20260924_17_seq0001.jsonl.gz.sealed`
- Source file sha256 (verified against `manifest.json`'s `sealed_segments[0].sha256`):
  `7f0c2b33805b90b4a6cdbdfa856de56ecb8c9d412895b68582468e84243ab8d6`
- Decompressed line numbers extracted (1-indexed, from `zcat`):
  - Lines 61–64: the 4 Swap/Sync logs of tx
    `0x59dec1fdf061b5440977cb3aeaa747d5d344d16e222acf972a5818dc5620d466`
    (block 123797719, tx_index 58): PancakeV2_Sync + PancakeV2_Swap on pool
    `0xf6c42ccaa4381e4a4a1ecc201f9558f5e51ab506` (log_index 465/466), then
    PancakeV2_Sync + PancakeV2_Swap on pool
    `0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae` (log_index 471/472).
  - Line 12: the `record_type=header` line for block 123797719 (needed so the
    analyzer's block/timestamp coverage fields are populated for this fixture).
- Extraction commands actually run (on host `u26d`, read-only):
  ```
  zcat "$SEG" | sed -n '61,64p' > fixture_raw.jsonl
  zcat "$SEG" | python3 -c '...match record_type=="header" and number==123797719...' >> fixture_raw.jsonl
  gzip -k fixture_raw.jsonl -> real_tx_59dec1fd_excerpt.jsonl.gz
  ```
- Why this tx: pool `0xf6c42ccaa4381e4a4a1ecc201f9558f5e51ab506` (the first hop)
  is genuinely **absent** from `data/bsc_pool_meta.json`
  (`/home/u00/Documents/ChatGPT/work/ATS_R14BSCFWD_wt/data/bsc_pool_meta.json`,
  checked directly: `d.get('0xf6c42ccaa4381e4a4a1ecc201f9558f5e51ab506')` ->
  `None`), while the second hop's pool
  (`0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae`, USDT/WBNB) IS present. This is
  a genuine, real production instance of the `POOL_METADATA_MISSING` ->
  `PATH_INCOMPLETE` case documented in `tools/bsc_realized_arb.py`, not a
  synthetic construction — used by
  `tools/test_bsc_realized_arb.py::test_real_sealed_segment_excerpt_path_incomplete`.
- No other fields, amounts, addresses, or topics in the fixture were altered
  from the original capture.
