# PROVENANCE: tools/fixtures/bsc/

## Scope

Covers the four fixtures in this directory, consumed by
`tools/test_bsc_rpc_client.py::test_record_audit_with_real_fixture`,
`tools/test_probe_endpoints.py::{test_eip1898_fixture, test_limit_exceeded_fixture,
test_missing_trie_node_fixture}`, and
`tools/test_census_incumbents.py::test_parse_real_swap_logs`:

- `real_eip1898_response.json`
- `real_limit_exceeded_error.json`
- `real_missing_trie_node_error.json`
- `real_swap_logs_slice.json`

## What I did in this round (R14-BSCINT) vs. what I inherited

I did **not** create these four fixtures in this integration round. They were
already present, flat, in `tools/fixtures/*.json` in
`/home/u00/Documents/ChatGPT/work/ATS_R14BSCFWD_wt` (first committed at
`35659fe` "feat(bsc): complete Phase 0 radar reports... per R13-C", 2026-09-24;
present unchanged through round 4/5). I copied them verbatim into this worktree
(commit `da0c406`) and, in this commit, moved them from the flat
`tools/fixtures/` directory into `tools/fixtures/bsc/` to match this repo's
established per-feature fixture layout (see `tools/fixtures/v4key/`,
`tools/fixtures/v4exec/`, `tools/fixtures/capsweep/`, `tools/fixtures/triangular/`
for the same pattern), updating the three consuming test files' path
references accordingly. **I did not modify a single byte of any fixture's
content.**

## Self-declared provenance in each fixture

Each fixture carries its own `source_raw_sha256` field (or, for
`real_swap_logs_slice.json`, `sample_logs` under the same top-level key),
asserting it was extracted from a real raw BSC JSON-RPC HTTP response whose
SHA-256 is recorded. This is the *only* provenance record that ships with
these files; no extraction script, source raw file path, or capture
timestamp was ever committed alongside them by whoever produced them in the
R13-C Phase 0 round.

## What I verified, and what I could not verify (main reviewer: please read this)

I searched this worktree's entire `data/raw/` directory (the directory
`tools/bsc_rpc_client.py`'s `DATA_RAW_DIR` writes raw RPC responses to; 656
files as of this check) for any file whose SHA-256 matches one of the four
`source_raw_sha256` values declared in these fixtures:

```
a7c78b4fc2c012c015da30ed32565ef7c232e2bdcaea2b75edde165d8b3c68af  (real_eip1898_response.json)
476dab1766a8444a77c9f4ba57b68b322e94a491b717bdda6602e930e9ae64dd  (real_limit_exceeded_error.json)
9d40e719cf3d56ef4cfed35e92d21221da875c527cc9cd5a4cbb577b22c76b1a  (real_missing_trie_node_error.json)
01fe73ad9bdb1fb5cd373ebca6768fe9cfb1eec427a35799f8711283c47fd45e  (real_swap_logs_slice.json)
```

**None of the 656 files in `data/raw/` matched any of these four hashes.**
The raw HTTP response each fixture claims to be extracted from is therefore
**not present anywhere in this repository copy**, and I have no way to
independently recompute or verify these `source_raw_sha256` claims from
files retained here. This is a gap, not a confirmation -- I am flagging it
rather than asserting these fixtures are verified.

What I *can* say affirmatively, from inspecting the content itself:

- `real_eip1898_response.json` and the two error fixtures contain
  well-formed JSON-RPC 2.0 envelopes (`jsonrpc`, `id`, and either `result`
  or a JSON-RPC `error` object) with error codes (`-32005` "limit exceeded",
  `-32000` "missing trie node") that match documented go-ethereum/BSC node
  error codes, not arbitrary strings.
- `real_swap_logs_slice.json`'s sample logs carry `topics[0]` values that
  independently match the keccak-256 hashes this same test file computes
  from the human-readable event signatures in
  `test_keccak_topic_computation` (e.g. V3 Swap topic0
  `0xc42079f9...fbcca67`, verified via `compute_keccak_topic(...)`, not a
  hardcoded string copied from the fixture) -- i.e. the log *shape* is
  internally self-consistent with a genuine PancakeSwap/Uniswap V3 Swap
  event, though this does not prove the specific address/amount values were
  observed on-chain rather than constructed to match the shape.

## Recommendation to the main reviewer

Treat these four fixtures as "inherited, internally well-formed, but with an
unverifiable raw-source provenance claim" rather than as fully re-verified
real data. If bit-for-bit provenance matters for these specific fixtures
(as opposed to the watchdog/capture logic these fixtures merely exercise via
already-passing, unrelated tests), re-deriving them from a fresh raw
`eth_call`/`eth_getLogs` capture against `bsc-rpc.publicnode.com` and
re-running this same hash-search against the new `data/raw/` would close
the gap; I did not do that in this round because it would require live
network access this task's constraints reserve for the actual capture
process, not fixture regeneration.
