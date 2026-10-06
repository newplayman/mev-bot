#!/usr/bin/env python3
"""
order_first_divergence.py - per-order decision/numeric comparison of Rust orders vs Python oracle orders.

For every oracle order (gate_outcome == "order") it reports:
  * present        : a Rust order with the same (block, log_index, pool_cheap, pool_expensive) exists
  * direction/size : direction and size tier (size_in_wei) equal
  * arb_plan       : the arb_plan dict (and executeArb calldata) is identical
  * first divergence: the FIRST differing variable in dependency order
                      (hurdle/gap -> direction -> size -> leg outputs -> gross -> net -> arb_plan),
                      with the relative error vs the oracle value (DEGENERATE when |oracle| < 1e-12)
  * profit rel diff: |rust - oracle| / |oracle| for est_net_profit_usd

Usage: order_first_divergence.py --oracle f.oracle.jsonl.gz --rust OUT/orders.jsonl
Exit code 0 always (this is a report); a final line gives PASS/FAIL counts for the acceptance rule:
  decision layer 100% (present, direction, size, arb_plan) and profit rel diff <= 1e-9.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import struct
from typing import Any, Dict, List, Optional, Tuple

DEPENDENCY_ORDER = [
    "gap_bps", "hurdle_bps", "excess_bps", "direction", "size_in_wei", "flashloan_amount_wei",
    "quote_raw_leg1_out", "quote_raw_leg2_out", "quote_raw_gross_profit_quote_units",
    "gross_profit_usd", "gas_cost_usd", "tax_cost_usd", "est_net_profit_usd",
    "arb_plan", "arb_executor_v1_calldata", "exec_sim_arb_v4_calldata",
]
DEGENERATE_DENOM = 1e-12


def open_jsonl(path: str):
    return gzip.open(path, "rt", encoding="utf-8") if path.endswith(".gz") else open(path, "r", encoding="utf-8")


def num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if "p" in s.lower() and "0x" in s.lower():
            try:
                return float.fromhex(s)
            except ValueError:
                return None
        try:
            return float(int(s))
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return None
    return None


def bits(f: float) -> int:
    return struct.unpack(">Q", struct.pack(">d", f))[0]


def same(o: Any, r: Any) -> bool:
    if o == r:
        return True
    if isinstance(o, str) and isinstance(r, str) and "0x" in o.lower() and "p" in o.lower():
        a, b = num(o), num(r)
        return a is not None and b is not None and bits(a) == bits(b)
    return False


def rel_err(o: Any, r: Any) -> Tuple[Optional[float], bool]:
    a, b = num(o), num(r)
    if a is None or b is None:
        return None, False
    den = abs(a)
    if den < DEGENERATE_DENOM:
        return abs(b - a), True
    return abs(b - a) / den, False


def key(blk, idx, pc, pe) -> Tuple:
    return (blk, idx, str(pc).lower(), str(pe).lower())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--oracle", required=True)
    ap.add_argument("--rust", required=True)
    args = ap.parse_args()

    oracle: List[Dict[str, Any]] = []
    with open_jsonl(args.oracle) as f:
        for line in f:
            rec = json.loads(line)
            if "_oracle_summary" in rec:
                continue
            for sig in rec.get("signals", []):
                if sig.get("gate_outcome") == "order":
                    oracle.append({"k": key(rec["block"], rec["log_index"], sig["pool_cheap"], sig["pool_expensive"]),
                                   "i": rec["i"], "order": sig.get("order") or {}, "est": sig.get("estimate") or {}})
    rust: Dict[Tuple, Dict[str, Any]] = {}
    with open_jsonl(args.rust) as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            rust[key(rec["block"], rec["log_index"], rec["pool_cheap"], rec["pool_expensive"])] = rec

    n_ok = 0
    for n, o in enumerate(oracle, 1):
        k = o["k"]
        r = rust.get(k)
        print(f"--- order #{n:02d} log_i={o['i']} block={k[0]} idx={k[1]} cheap={k[2][:10]} exp={k[3][:10]}")
        if r is None:
            print("    present=NO  (Rust emitted no order for this signal)  -> FAIL")
            continue
        oo, ro = o["order"], r.get("order") or {}
        dir_ok = oo.get("direction") == ro.get("direction")
        size_ok = same(oo.get("size_in_wei"), ro.get("size_in_wei"))
        plan_ok = oo.get("arb_plan") == ro.get("arb_plan")
        first = None
        for fld in DEPENDENCY_ORDER:
            if not same(oo.get(fld), ro.get(fld)):
                first = fld
                break
        extra = [k2 for k2 in sorted(set(oo) | set(ro)) if k2 not in DEPENDENCY_ORDER and not same(oo.get(k2), ro.get(k2))]
        pr, pdeg = rel_err(oo.get("est_net_profit_usd"), ro.get("est_net_profit_usd"))
        print(f"    present=YES direction_eq={dir_ok} size_tier_eq={size_ok} arb_plan_eq={plan_ok}")
        if first is None and not extra:
            print("    first divergence: none (all order fields bit-identical)")
        else:
            if first is not None:
                e, deg = rel_err(oo.get(first), ro.get(first))
                es = "n/a" if e is None else f"{e:.3e}" + (" DEGENERATE(|oracle|<1e-12, abs err)" if deg else "")
                print(f"    first divergence: {first}: oracle={oo.get(first)!r} rust={ro.get(first)!r} rel_err={es}")
            if extra:
                print(f"    other differing fields: {extra}")
        pr_s = "n/a" if pr is None else f"{pr:.3e}" + (" DEGENERATE" if pdeg else "")
        print(f"    est_net_profit_usd rel diff = {pr_s}")
        ok = dir_ok and size_ok and plan_ok and (pr is not None and pr <= 1e-9)
        n_ok += 1 if ok else 0
        print(f"    acceptance (decision 100% & profit rel<=1e-9): {'PASS' if ok else 'FAIL'}")
    print(f"\nORDERS: oracle={len(oracle)} rust={len(rust)} acceptance_pass={n_ok}/{len(oracle)}")


if __name__ == "__main__":
    main()
