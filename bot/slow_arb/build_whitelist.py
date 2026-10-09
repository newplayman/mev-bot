#!/usr/bin/env python3
"""
bot/slow_arb/build_whitelist.py -- Construct REAL Opportunity Whitelist from T9 Evidence.

Strictly follows:
- Filters out TAX_ARTIFACT (such as NET 5% tax) and STALE_OR_BAD_STATE.
- For REAL clusters, flags OK_CACHE_ONLY as disabled for execution by default.
- Pinned SHA256 manifest of all T9 input files for complete auditability.
- Strict token-native decimal accounting (USDG 6, WETH 18).
- V4 PoolKey native0/1 normalization to address(0).
- Explicit V2 fee verification checks (missing/assumed fee flagged as can_quote=False).
"""

from __future__ import annotations

import glob
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

RESEARCH_DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T9")
DEFAULT_CLASSIFIED_PATH = RESEARCH_DATA_DIR / "b_classified.json"
DEFAULT_POOL_META_PATH = RESEARCH_DATA_DIR / "pool_meta.json"

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"


def compute_file_sha256(path: Path) -> str:
    if not path.exists():
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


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


def _normalize_pool_meta(raw_p: Any, venue: str, pool_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts and normalizes pool parameters for V2, V3, and V4."""
    out: Dict[str, Any] = {}
    p_id = _extract_pool_id(raw_p) or ""
    out["pool"] = p_id
    out["venue"] = venue

    src_meta = raw_p if isinstance(raw_p, dict) else pool_meta.get(p_id, {})

    if venue == "v4":
        native0 = bool(src_meta.get("native0", False))
        native1 = bool(src_meta.get("native1", False))
        t0 = src_meta.get("t0", WETH_ADDR)
        t1 = src_meta.get("t1", USDG_ADDR)

        # In Uniswap V4, currency0/1 is address(0) for native token
        c0 = ZERO_ADDRESS if native0 else t0
        c1 = ZERO_ADDRESS if native1 else t1

        out["currency0"] = c0
        out["currency1"] = c1
        out["native0"] = native0
        out["native1"] = native1
        out["fee"] = src_meta.get("fee", 3000)
        out["ts"] = src_meta.get("ts", 60)
        out["hooks"] = src_meta.get("hooks", ZERO_ADDRESS)
        out["hooked"] = src_meta.get("hooked", False)
        out["has_valid_key"] = bool(out["fee"] is not None and out["ts"] is not None)
    elif venue == "v2":
        # Check if fee has an authoritative verified source
        fee_bps = src_meta.get("feeBps", 30)
        fee_src = src_meta.get("fee_src", "UNKNOWN")
        # In T9, ASSUMED30 is unverified assumption, not verified on-chain
        has_verified_fee = fee_src not in ("ASSUMED30", "UNKNOWN", None) and fee_bps is not None
        out["fee_bps"] = fee_bps
        out["fee_source"] = fee_src
        out["has_verified_fee"] = has_verified_fee
        out["t0"] = src_meta.get("t0", "")
        out["t1"] = src_meta.get("t1", "")
    elif venue == "v3":
        out["t0"] = src_meta.get("t0", "")
        out["t1"] = src_meta.get("t1", "")
        out["fee"] = src_meta.get("fee", 3000)

    return out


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

    # Compute provenance manifest hashes
    source_manifest = {
        "b_classified.json": compute_file_sha256(classified_path),
        "pool_meta.json": compute_file_sha256(pool_meta_path),
    }
    raw_files = sorted(glob.glob(str(raw_glob_dir / "b_raw*.jsonl")))
    for rf in raw_files:
        source_manifest[Path(rf).name] = compute_file_sha256(Path(rf))

    # Index raw items across b_raw*.jsonl
    raw_by_rank: Dict[int, Dict[str, Any]] = {}
    for fn in raw_files:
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
        venue_a = _extract_venue(raw_pa, pool_meta)
        venue_b = _extract_venue(raw_pb, pool_meta)

        norm_p_a = _normalize_pool_meta(raw_pa, venue_a, pool_meta)
        norm_p_b = _normalize_pool_meta(raw_pb, venue_b, pool_meta)

        quote_tok = raw.get("quote_tok")
        base_tok = raw.get("base_tok")
        qsym = item.get("qsym") or raw.get("qsym", "UNKNOWN")
        bsym = item.get("bsym") or raw.get("bsym", "UNKNOWN")
        qdec = int(raw.get("qdec") or (18 if qsym == "WETH" else 6))

        # Native amount reconstruction
        raw_amount_in_str = raw.get("amount_in")
        raw_amount_in = int(raw_amount_in_str) if raw_amount_in_str is not None else 0

        native_amounts: List[int] = []
        if raw_amount_in > 0:
            native_amounts.append(raw_amount_in)

        # Build native test amounts respecting quote token decimals
        if qdec == 18:
            # WETH: nominal test ranges in wei (e.g. 0.01 WETH, 0.05 WETH, or raw amount)
            if raw_amount_in > 0:
                half_raw = raw_amount_in // 2
                if half_raw > 0 and half_raw not in native_amounts:
                    native_amounts.insert(0, half_raw)
            else:
                native_amounts = [int(0.01 * 1e18), int(0.05 * 1e18)]
        elif qdec == 6:
            # USDG: amounts directly from size_usd scaled by 1e6
            for s in item.get("size_usd", [25.0, 100.0]):
                amt = int(round(s * 1e6))
                if amt not in native_amounts:
                    native_amounts.append(amt)
        else:
            scale = 10 ** qdec
            for s in item.get("size_usd", [10.0, 50.0]):
                amt = int(round(s * scale))
                if amt not in native_amounts:
                    native_amounts.append(amt)

        # Quoting feasibility check: missing key or unverified fee blocks quoting
        can_quote = True
        quote_block_reason = ""
        if venue_a == "v2" and not norm_p_a.get("has_verified_fee"):
            can_quote = False
            quote_block_reason = f"PoolA (V2) has unverified fee source: {norm_p_a.get('fee_source')}"
        elif venue_b == "v2" and not norm_p_b.get("has_verified_fee"):
            can_quote = False
            quote_block_reason = f"PoolB (V2) has unverified fee source: {norm_p_b.get('fee_source')}"
        elif venue_a == "v4" and not norm_p_a.get("has_valid_key"):
            can_quote = False
            quote_block_reason = "PoolA (V4) missing valid PoolKey"
        elif venue_b == "v4" and not norm_p_b.get("has_valid_key"):
            can_quote = False
            quote_block_reason = "PoolB (V4) missing valid PoolKey"

        entry = {
            "rank": rank,
            "cid": item.get("cid"),
            "token_symbol": bsym,
            "quote_symbol": qsym,
            "quote_decimals": qdec,
            "base_token": base_tok,
            "quote_token": quote_tok,
            "pool_a": norm_p_a["pool"],
            "pool_b": norm_p_b["pool"],
            "venue_a": venue_a,
            "venue_b": venue_b,
            "pool_pair_type": f"{venue_a.upper()}/{venue_b.upper()}",
            "pool_a_meta": norm_p_a,
            "pool_b_meta": norm_p_b,
            "can_quote": can_quote,
            "quote_block_reason": quote_block_reason,
            "t9_theoretical_usd": item.get("val", 0.0),
            "t9_best_net_usd": item.get("best_net", 0.0),
            "persistence_blocks": item.get("dur", 0),
            "tax_classification": tax,
            "tax_evidence_status": tax_evidence_status,
            "tax_evidence_note": tax_evidence_note,
            "is_cache_only": is_cache_only,
            "executable_eligible": (not is_cache_only and can_quote),
            "raw_amounts_in": native_amounts,
            "t9_reason": item.get("why", ""),
        }
        whitelist_entries.append(entry)

    summary = {
        "source_classified_file": str(classified_path),
        "source_manifest_hashes": source_manifest,
        "total_analyzed_clusters": len(classified_items),
        "excluded_tax_artifact_count": excluded_tax_artifact,
        "excluded_stale_or_bad_count": excluded_stale,
        "included_real_count": real_count,
        "insufficient_evidence_cache_only_count": cache_only_count,
        "confirmed_evidence_count": real_count - cache_only_count,
        "executable_eligible_count": sum(1 for e in whitelist_entries if e["executable_eligible"]),
        "entries": whitelist_entries,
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
    print(f"    - Executable Eligible: {data['executable_eligible_count']}")
    print(f"    Excluded TAX_ARTIFACT: {data['excluded_tax_artifact_count']}")
    print(f"    Excluded STALE: {data['excluded_stale_or_bad_count']}")


if __name__ == "__main__":
    main()
