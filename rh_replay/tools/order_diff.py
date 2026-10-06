#!/usr/bin/env python3
"""
order_diff.py - Compare Rust emitted orders vs Python Oracle dump per order.
Prints every differing field (oracle vs rust values and the delta) for each order,
followed by a summary match table.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def open_jsonl(path: str | Path):
    path = str(path)
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, "r", encoding="utf-8")


def parse_val(v: Any) -> Tuple[Any, Optional[int], Optional[float]]:
    """Try to parse hex float or int or float, returning (typed_val, int_rep, float_rep)."""
    if v is None:
        return None, None, None
    if isinstance(v, int):
        flt = float(v) if abs(v) < 10**300 else None
        return v, v, flt
    if isinstance(v, float):
        return v, None, v
    if isinstance(v, str):
        # Check hex float
        if ("p" in v.lower()) and ("0x" in v.lower()):
            try:
                flt = float.fromhex(v)
                return flt, None, flt
            except (ValueError, OverflowError):
                pass
        # Check dec int
        if v.isdigit() or (v.startswith("-") and v[1:].isdigit()):
            try:
                ival = int(v)
                flt = float(ival) if abs(ival) < 10**300 else None
                return ival, ival, flt
            except ValueError:
                pass
        # Check dec float
        try:
            flt = float(v)
            return flt, None, flt
        except ValueError:
            pass
    return v, None, None


def values_differ(ov: Any, rv: Any) -> bool:
    if ov == rv:
        return False
    # If both are strings and can be hex floats:
    if isinstance(ov, str) and isinstance(rv, str):
        if ("p" in ov.lower() or "p" in rv.lower()) and ("0x" in ov.lower() or "0x" in rv.lower()):
            try:
                of = float.fromhex(ov)
                rf = float.fromhex(rv)
                if math.isnan(of) and math.isnan(rf):
                    return False
                import struct
                ob = struct.unpack(">Q", struct.pack(">d", of))[0]
                rb = struct.unpack(">Q", struct.pack(">d", rf))[0]
                return ob != rb
            except (ValueError, OverflowError):
                pass
    return True


def diff_dict(o_dict: Dict[str, Any], r_dict: Dict[str, Any], prefix: str = "") -> List[Dict[str, Any]]:
    diffs = []
    all_keys = sorted(set(o_dict.keys()) | set(r_dict.keys()))
    for k in all_keys:
        full_k = f"{prefix}{k}" if not prefix else f"{prefix}.{k}"
        ov = o_dict.get(k)
        rv = r_dict.get(k)
        if isinstance(ov, dict) and isinstance(rv, dict):
            sub = diff_dict(ov, rv, full_k)
            diffs.extend(sub)
        elif values_differ(ov, rv):
            delta_str = ""
            _, oint, oflt = parse_val(ov)
            _, rint, rflt = parse_val(rv)
            if oint is not None and rint is not None:
                d_int = rint - oint
                delta_str = f"{d_int:+d}"
            elif oflt is not None and rflt is not None:
                d = rflt - oflt
                delta_str = f"{d:+g}"
                if d != 0:
                    delta_str += f" (hex: {d.hex()})"
            diffs.append({
                "field": full_k,
                "oracle": ov,
                "rust": rv,
                "delta": delta_str,
            })
    return diffs


def main():
    parser = argparse.ArgumentParser(description="Diff Rust orders against Oracle orders")
    parser.add_argument("--oracle", required=True, help="Path to oracle dump (.jsonl or .jsonl.gz)")
    parser.add_argument("--rust", required=True, help="Path to Rust dumped orders (.jsonl or .jsonl.gz)")
    args = parser.parse_args()

    # 1. Load oracle orders
    oracle_orders: List[Dict[str, Any]] = []
    with open_jsonl(args.oracle) as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            for sig in rec.get("signals", []):
                if sig.get("gate_outcome") == "order":
                    oracle_orders.append({
                        "i": rec.get("i"),
                        "block": rec.get("block"),
                        "log_index": rec.get("log_index"),
                        "pool_cheap": sig.get("pool_cheap"),
                        "pool_expensive": sig.get("pool_expensive"),
                        "order": sig.get("order", {}),
                        "estimate": sig.get("estimate", {}),
                    })

    # 2. Load rust orders
    rust_orders: List[Dict[str, Any]] = []
    with open_jsonl(args.rust) as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            if "order" in rec and isinstance(rec["order"], dict):
                rust_orders.append({
                    "i": rec.get("i"),
                    "block": rec.get("block"),
                    "log_index": rec.get("log_index"),
                    "pool_cheap": rec.get("pool_cheap"),
                    "pool_expensive": rec.get("pool_expensive"),
                    "order": rec["order"],
                    "estimate": rec.get("estimate", {}),
                })
            else:
                # Standalone order object
                rust_orders.append({
                    "i": rec.get("signal_log_index"),
                    "block": rec.get("detected_at_block"),
                    "log_index": rec.get("signal_log_index"),
                    "pool_cheap": rec.get("pool_cheap"),
                    "pool_expensive": rec.get("pool_expensive"),
                    "order": rec,
                    "estimate": {},
                })

    print(f"=== ORDER DIFF: Oracle orders={len(oracle_orders)}, Rust orders={len(rust_orders)} ===")

    field_match_counts: Dict[str, int] = {}
    total_orders = len(oracle_orders)
    exact_match_orders = 0

    for idx, o_entry in enumerate(oracle_orders):
        r_entry = None
        # Try matching by (i, cheap, exp)
        for cand in rust_orders:
            if (
                cand.get("i") == o_entry.get("i")
                and str(cand.get("pool_cheap", "")).lower() == str(o_entry.get("pool_cheap", "")).lower()
                and str(cand.get("pool_expensive", "")).lower() == str(o_entry.get("pool_expensive", "")).lower()
            ):
                r_entry = cand
                break
        if r_entry is None and idx < len(rust_orders):
            r_entry = rust_orders[idx]

        order_no = idx + 1
        i_val = o_entry.get("i")
        blk_val = o_entry.get("block")
        log_idx = o_entry.get("log_index")
        pc = o_entry.get("pool_cheap")
        pe = o_entry.get("pool_expensive")

        print(f"\n--- Order #{order_no:02d} [log_i={i_val}, block={blk_val}, idx={log_idx}] ---")
        print(f"    cheap={pc}  exp={pe}")

        if r_entry is None:
            print("    [MISSING] No matching Rust order found!")
            continue

        o_ord = dict(o_entry["order"])
        r_ord = dict(r_entry["order"])

        # Also add estimate fields of interest
        if "effective_excess" in o_entry["estimate"]:
            o_ord["effective_excess(estimate)"] = o_entry["estimate"]["effective_excess"]
            r_ord["effective_excess(estimate)"] = r_entry.get("estimate", {}).get("effective_excess")

        for ef in ("expected_gross_profit", "expected_gross_profit_usd", "expected_net_profit_usd", "amount_in", "direction"):
            if ef in o_entry["estimate"]:
                o_ord[f"estimate.{ef}"] = o_entry["estimate"][ef]
                r_ord[f"estimate.{ef}"] = r_entry.get("estimate", {}).get(ef)

        diffs = diff_dict(o_ord, r_ord)

        # Update per-field stats
        all_checked_fields = sorted(set(o_ord.keys()) | set(r_ord.keys()))
        diff_field_set = {d["field"].split(".")[0] for d in diffs}
        for fld in all_checked_fields:
            top_fld = fld.split(".")[0]
            field_match_counts.setdefault(top_fld, 0)
            if top_fld not in diff_field_set:
                field_match_counts[top_fld] += 1

        if not diffs:
            exact_match_orders += 1
            print("    [BIT-EXACT MATCH] All fields identical!")
        else:
            print(f"    [MISMATCH] {len(diffs)} field differences:")
            for d in diffs:
                f_name = d["field"]
                o_v = d["oracle"]
                r_v = d["rust"]
                delta = d["delta"]
                delta_part = f" | delta: {delta}" if delta else ""
                print(f"      * {f_name}:")
                print(f"          oracle: {o_v}")
                print(f"          rust:   {r_v}{delta_part}")

    print("\n" + "=" * 60)
    print(f"SUMMARY: Exact Match Orders = {exact_match_orders} / {total_orders}")
    print("PER-FIELD MATCH COUNTS:")
    for fld in sorted(field_match_counts.keys()):
        cnt = field_match_counts[fld]
        print(f"  {fld:35s}: {cnt:2d} / {total_orders}")
    print("=" * 60)


if __name__ == "__main__":
    main()
