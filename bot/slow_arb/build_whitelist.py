#!/usr/bin/env python3
"""
bot/slow_arb/build_whitelist.py -- Construct REAL Opportunity Whitelist from T9 Evidence.

Strictly follows:
- Filters out TAX_ARTIFACT (such as NET 5% tax) and STALE_OR_BAD_STATE.
- For REAL clusters, flags any OK_CACHE_ONLY entries as INSUFFICIENT_EVIDENCE.
- Sourced entirely from offline on-chain research data without active network calls.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

RESEARCH_DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T9")
DEFAULT_CLASSIFIED_PATH = RESEARCH_DATA_DIR / "b_classified.json"
DEFAULT_POOL_META_PATH = RESEARCH_DATA_DIR / "pool_meta.json"


def _extract_pool_id(p: Any) -> Optional[str]:
    if isinstance(p, dict):
        return p.get("pool")
    elif isinstance(p, str):
        return p
    return None


def _extract_venue(p: Any, meta: Dict[str, Any]) -> str:
    if isinstance(p, dict) and p.get("venue"):
        return p["venue"]
    p_id = _extract_pool_id(p)
    if p_id and p_id in meta:
        return meta[p_id].get("venue", "unknown")
    return "unknown"


def build_whitelist_records(
    classified_path: Path = DEFAULT_CLASSIFIED_PATH,
    pool_meta_path: Path = DEFAULT_POOL_META_PATH,
    raw_glob_dir: Path = RESEARCH_DATA_DIR,
) -> Dict[str, Any]:
    with open(classified_path, "r", encoding="utf-8") as f:
        classified_items: List[Dict[str, Any]] = json.load(f)

    pool_meta: Dict[str, Any] = {}
    if pool_meta_path.exists():
        with open(pool_meta_path, "r", encoding="utf-8") as f:
            pool_meta = json.load(f)

    # Index raw items across b_raw*.jsonl
    raw_by_rank: Dict[int, Dict[str, Any]] = {}
    for fn in glob.glob(str(raw_glob_dir / "b_raw*.jsonl")):
        with open(fn, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                rank = item.get("rank")
                if rank is not None and rank not in raw_by_rank:
                    raw_by_rank[rank] = item

    excluded_tax_artifact = 0
    excluded_stale = 0
    real_count = 0
    cache_only_count = 0

    whitelist_entries: List[Dict[str, Any]] = []

    for item in classified_items:
        cls = item.get("cls")
        rank = item.get("rank")
        tax = item.get("tax")

        if cls == "TAX_ARTIFACT":
            excluded_tax_artifact += 1
            continue
        elif cls == "STALE_OR_BAD_STATE":
            excluded_stale += 1
            continue
        elif cls == "REAL":
            real_count += 1
        else:
            continue

        raw = raw_by_rank.get(rank, {})

        is_cache_only = (tax == "OK_CACHE_ONLY")
        if is_cache_only:
            cache_only_count += 1
            tax_evidence_status = "INSUFFICIENT_EVIDENCE"
            tax_evidence_note = "OK_CACHE_ONLY: transfer probe balance-slot not found; verified only in engine cache"
        elif tax == "OK_BASE":
            tax_evidence_status = "CONFIRMED_BASE"
            tax_evidence_note = "Base token transfer verified zero fee"
        else:
            tax_evidence_status = "CONFIRMED_REAL_PROBE"
            tax_evidence_note = "Slot override balance probe verified authentic 0-deficit transfer"

        raw_pa = raw.get("poolA")
        raw_pb = raw.get("poolB")
        pool_a_id = _extract_pool_id(raw_pa)
        pool_b_id = _extract_pool_id(raw_pb)
        venue_a = _extract_venue(raw_pa, pool_meta)
        venue_b = _extract_venue(raw_pb, pool_meta)

        quote_tok = raw.get("quote_tok")
        base_tok = raw.get("base_tok")
        qsym = item.get("qsym") or raw.get("qsym")
        bsym = item.get("bsym") or raw.get("bsym")

        entry = {
            "rank": rank,
            "cid": item.get("cid"),
            "token_symbol": bsym,
            "quote_symbol": qsym,
            "base_token": base_tok,
            "quote_token": quote_tok,
            "pool_a": pool_a_id,
            "pool_b": pool_b_id,
            "venue_a": venue_a,
            "venue_b": venue_b,
            "pool_pair_type": f"{venue_a.upper()}/{venue_b.upper()}",
            "pool_a_meta": raw_pa if isinstance(raw_pa, dict) else {},
            "pool_b_meta": raw_pb if isinstance(raw_pb, dict) else {},
            "t9_theoretical_usd": item.get("val", 0.0),
            "t9_best_net_usd": item.get("best_net", 0.0),
            "persistence_blocks": item.get("dur", 0),
            "tax_classification": tax,
            "tax_evidence_status": tax_evidence_status,
            "tax_evidence_note": tax_evidence_note,
            "is_cache_only": is_cache_only,
            "amounts_tested": item.get("size_usd", []),
            "t9_reason": item.get("why", "")
        }
        whitelist_entries.append(entry)

    summary = {
        "source_classified_file": str(classified_path),
        "total_analyzed_clusters": len(classified_items),
        "excluded_tax_artifact_count": excluded_tax_artifact,
        "excluded_stale_or_bad_count": excluded_stale,
        "included_real_count": real_count,
        "insufficient_evidence_cache_only_count": cache_only_count,
        "confirmed_evidence_count": real_count - cache_only_count,
        "entries": whitelist_entries
    }
    return summary


def main() -> None:
    data = build_whitelist_records()
    out_path = Path(__file__).resolve().parent / "whitelist.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"[*] Generated whitelist at {out_path}")
    print(f"    Total REAL: {data['included_real_count']}")
    print(f"    - Confirmed Evidence: {data['confirmed_evidence_count']}")
    print(f"    - Insufficient Evidence (OK_CACHE_ONLY): {data['insufficient_evidence_cache_only_count']}")
    print(f"    Excluded TAX_ARTIFACT: {data['excluded_tax_artifact_count']}")
    print(f"    Excluded STALE: {data['excluded_stale_or_bad_count']}")


if __name__ == "__main__":
    main()
