#!/usr/bin/env python3
"""
tools/generate_sample_manifest.py

Extracts, filters, and deterministically samples 300 V2/V3 transactions from:
ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl
(SHA: 52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5)

Rules enforced:
1. Mutually exclusive universe audit:
   Total tri3 (swap_count==3, CONFIRMED/CONFIRMED_SINK): 6640
   - HOOKED: touches_hooked == True (1670)
   - UNKNOWN: missing pool metadata / status!=RESOLVED (229)
   - OUT_OF_SCOPE_V4_PLAIN: any pool is Uniswap V4 without hook (2620)
   - ELIGIBLE_V2_V3: pure V2/V3 pools, no hooks, resolved (2121)
   Sum = 6640 strictly conserved.
2. Stratified sampling with fixed seed (42):
   Exactly 50 txs per segment across seg1..seg6 = 300 txs.
3. Outputs frozen sample manifest with SHA256.
"""
from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from pathlib import Path

BASIS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl")
EXPECTED_BASIS_SHA = "52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run():
    print(f"Auditing basis file: {BASIS_PATH}")
    basis_sha = sha256_file(BASIS_PATH)
    assert basis_sha == EXPECTED_BASIS_SHA, f"Basis SHA mismatch: {basis_sha} vs {EXPECTED_BASIS_SHA}"
    print(f"Basis SHA256 verified: {basis_sha}")

    eligible_by_seg = {}
    categories = Counter()
    total_tri3 = 0

    with BASIS_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            data = json.loads(line)
            if data.get("type") == "metadata":
                continue
            if data.get("swap_count") == 3 and data.get("validation_status") in ("CONFIRMED", "CONFIRMED_SINK"):
                total_tri3 += 1
                pools = data.get("pools", [])
                details = data.get("pool_details", {})

                has_unknown = any(
                    not details.get(p) or details.get(p).get("status") != "RESOLVED" or not details.get(p).get("venue")
                    for p in pools
                )
                touches_hooked = data.get("touches_hooked", False)
                has_v4 = any(
                    details.get(p) and (details[p].get("is_v4") or "v4" in str(details[p].get("venue", "")).lower())
                    for p in pools
                )

                if has_unknown:
                    categories["UNKNOWN"] += 1
                elif touches_hooked:
                    categories["HOOKED"] += 1
                elif has_v4:
                    categories["OUT_OF_SCOPE_V4_PLAIN"] += 1
                else:
                    categories["ELIGIBLE_V2_V3"] += 1
                    seg = data.get("segment")
                    eligible_by_seg.setdefault(seg, []).append(data)

    print(f"Tri3 total: {total_tri3}")
    print(f"Categorization: {dict(categories)}")
    assert sum(categories.values()) == 6640 == total_tri3, "Conservation violated!"

    # Deterministic stratified sampling: seed 42, 50 per segment
    rng = random.Random(42)
    sampled = []
    for seg_name in sorted(eligible_by_seg.keys()):
        lst = eligible_by_seg[seg_name]
        lst.sort(key=lambda x: x["tx_hash"])
        chosen = rng.sample(lst, 50)
        chosen.sort(key=lambda x: (x["block_number"], x["transaction_index"]))
        sampled.extend(chosen)

    assert len(sampled) == 300, f"Sample size must be 300, got {len(sampled)}"

    out_dir = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022")
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "sample_300_manifest.json"
    with manifest_path.open("w", encoding="utf-8") as f:
        json.dump(
            {
                "basis_sha256": basis_sha,
                "seed": 42,
                "total_tri3": total_tri3,
                "categories": dict(categories),
                "sample_count": len(sampled),
                "samples": sampled,
            },
            f,
            indent=2,
        )

    manifest_sha = sha256_file(manifest_path)
    print(f"Saved 300 sample manifest to: {manifest_path}")
    print(f"Manifest SHA256: {manifest_sha}")


if __name__ == "__main__":
    run()
