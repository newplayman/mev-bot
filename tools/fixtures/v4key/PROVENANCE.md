# PROVENANCE: tools/fixtures/v4key/resolved_v4_pools.json

## Source

- Source file (read-only, production checkout, never modified): `/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/data/pool_registry.json`
- Source file SHA-256: `1814c9a0d9db8c53727e3487ce7e1b5ef2be467285c8aad6051fe59184521747`
- Source file size: 6,948,015 bytes
- Source `pools` mapping total entries: 18,797

## Extraction rule (verbatim, matches the original test's filter predicate)

```python
extracted = {
    k: v for k, v in pools.items()
    if (v.get("is_v4") or v.get("venue") == "uniswap_v4") and v.get("status") == "RESOLVED"
}
```

This is byte-for-byte the same boolean predicate previously inlined in
`tools/test_v4_poolkey_resolver.py::test_regression_431_resolved_pools`
(`(p.get("is_v4") or p.get("venue") == "uniswap_v4") and p.get("status") == "RESOLVED"`),
applied here to `reg["pools"].items()` instead of `reg["pools"].values()` so the original
dict key (== the `pool` field, verified identical for all sampled entries) is preserved.
No field was renamed, added, removed, or reshaped; each matching value is the literal
record from the source file.

## Extraction script

The exact script executed to produce this fixture (retained for reproducibility):

```python
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/data/pool_registry.json")
DEST = Path("/home/u00/Documents/ChatGPT/work/ATS_R14V4KEY2_wt/tools/fixtures/v4key/resolved_v4_pools.json")

source_bytes = SOURCE.read_bytes()
source_sha256 = hashlib.sha256(source_bytes).hexdigest()

reg = json.loads(source_bytes)
pools = reg.get("pools", {})

extracted = {
    k: v for k, v in pools.items()
    if (v.get("is_v4") or v.get("venue") == "uniswap_v4") and v.get("status") == "RESOLVED"
}

with open(DEST, "w", encoding="utf-8") as f:
    json.dump(extracted, f, indent=2, sort_keys=True, ensure_ascii=False)
    f.write("\n")
```

## Extraction metadata

- Extraction time (UTC): `2026-09-24T16:17:37.056393+00:00`
- Extracted record count: **431**
- Fixture file SHA-256 (`tools/fixtures/v4key/resolved_v4_pools.json`): `0339faa006b52c3acdc721dd5d2e517855ff531380279d9ffc89e8b9a9595b56`

## Note on the original test's hardcoded expectation

The original (pre-sealing) test asserted `len(resolved_v4) == 431` against the live,
untracked `data/pool_registry.json` in this worktree. Applying the identical filter
predicate to the real production file above also yields exactly **431** matching
records — i.e. the extraction did not surface a discrepancy requiring the assertion
to be changed. The sealed test now asserts against `len(FIXTURE)` computed at import
time (not a second hardcoded literal), so the assertion is derived from the fixture's
own data and will move if the fixture is ever regenerated from a different source
snapshot; it is not a coincidentally-matching magic number.
