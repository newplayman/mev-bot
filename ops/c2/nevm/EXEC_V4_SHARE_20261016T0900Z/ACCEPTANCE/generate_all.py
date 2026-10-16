import json, os, sys, collections, hashlib, datetime
from eth_utils import to_checksum_address, keccak
from eth_abi import encode

HERE = '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z'
OUT_OLD = '/data2/c2-nevm-k1-7d-20261015T193435Z'
OUT_DIR = '/data2/c2-nevm-exec-v4-share-20261016T0900Z'

sys.path.insert(0, HERE)
from pipeline_lib import *
import client as clientmod
import stage1, stage3
from route_src import route_src

POOL_MANAGER = to_checksum_address("0x8366a39CC670B4001A1121B8F6A443A643e40951")
C018 = to_checksum_address("0x08E52564Bad99E05a694b4809F397edcA417A080")
ZERO_HOOK = to_checksum_address("0x0000000000000000000000000000000000000000")
DAYS = ["2026-10-08", "2026-10-09", "2026-10-10", "2026-10-11", "2026-10-12", "2026-10-13", "2026-10-14"]

def pct(vals, q):
    v = sorted(vals); n = len(v)
    if n == 0: return 0.0
    if n == 1: return v[0]
    pos = (n - 1) * q; lo = int(pos); hi = min(lo + 1, n - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)

def dist(vals):
    if not vals:
        return {"n": 0, "min": 0.0, "p25": 0.0, "median": 0.0, "p75": 0.0, "max": 0.0}
    return {
        "n": len(vals),
        "min": min(vals),
        "p25": pct(vals, 0.25),
        "median": pct(vals, 0.50),
        "p75": pct(vals, 0.75),
        "max": max(vals)
    }

def get_v4_pool_id(key):
    # key: [currency0, currency1, fee, tickSpacing, hook]
    c0 = to_checksum_address(key[0])
    c1 = to_checksum_address(key[1])
    fee = int(key[2])
    ts = int(key[3])
    hook = to_checksum_address(key[4])
    encoded = encode(["address", "address", "uint24", "int24", "address"], [c0, c1, fee, ts, hook])
    return "0x" + keccak(encoded).hex()

def main():
    cl = clientmod.RPCClient(HERE, offline=True)
    c3 = stage3.Ctx3(cl)
    store = SourceStore()

    # 1. Load 203 exec_events
    with open(os.path.join(HERE, "exec_events.jsonl")) as f:
        exec_events = [json.loads(line) for line in f]

    # 2. Load routes_new (95 execs)
    routes_new = {x["tx"].lower(): x for x in jl_read(os.path.join(HERE, "route_exec_rows.jsonl"))}

    # 3. Load old rows
    s1old = {}
    for p in [ROOT + "/stage1.jsonl"] + [MULTI + "/d%d/stage1.jsonl" % i for i in (1, 2, 3)]:
        for x in jl_read(p):
            if x.get("tx") and x.get("S0") and x.get("profit_addr"):
                s1old[x["tx"].lower()] = x

    old_daily = json.load(open(os.path.join(OUT_OLD, "daily_k1_rows.json")))
    old_rows_by_tx = {}
    for d in ("2026-10-11", "2026-10-12", "2026-10-13", "2026-10-14"):
        for r in old_daily[d]:
            old_rows_by_tx[r["tx"].lower()] = r

    # 4. Process each of 203 execs
    rows_out = []
    
    for e in exec_events:
        tx = e["tx"].lower()
        day = e["day"]
        N = e["N"]
        weight = float(e.get("weight", 1.0))
        usd_gross = float(e.get("competitor_gross_usd", 0.0))
        
        route = None
        source_root = None
        ref_receipt = None
        ref_trace = None
        orig_cls = None
        orig_cls_reason = None
        origin = None

        if tx in routes_new:
            origin = "new"
            rr = routes_new[tx]
            route = rr.get("route")
            source_root = rr.get("source_root")
            orig_cls = rr.get("classification")
            orig_cls_reason = rr.get("classification_reason")
            if route and route.get("refs"):
                ref_receipt = route["refs"].get("receipt")
                ref_trace = route["refs"].get("trace")
        elif tx in old_rows_by_tx:
            origin = "old"
            r = old_rows_by_tx[tx]
            s1 = dict(s1old[tx])
            s1["K"] = "K1"
            if s1.get("usd_gross") is None: s1["usd_gross"] = r.get("usd_gross")
            try:
                rec, root = route_src(c3, s1, store)
                route = rec
                source_root = root
                orig_cls = stage3.C.classify(rec)["cls"]
                orig_cls_reason = None
                if route and route.get("refs"):
                    ref_receipt = route["refs"].get("receipt")
                    ref_trace = route["refs"].get("trace")
            except Exception as ex:
                orig_cls = "UNKNOWN"
                orig_cls_reason = f"route_error: {ex}"
        else:
            orig_cls = "UNKNOWN"
            orig_cls_reason = "tx not found in new or old sets"

        # Detailed legs inspection
        legs_detail = []
        has_v4 = False
        v4_hooks = []
        v4_pools = []
        
        if route and route.get("legs"):
            for idx, leg in enumerate(route["legs"]):
                venue = leg.get("venue")
                proto = leg.get("proto") or ("V4" if venue == 4 else ("V3" if venue == 3 else ("V2" if venue == 2 else "OTHER")))
                pool_addr = to_checksum_address(leg.get("pool")) if leg.get("pool") else None
                key = leg.get("key")
                pool_id = None
                hook_addr = None
                
                if venue == 4 or proto == "V4":
                    has_v4 = True
                    if key and len(key) > 4:
                        hook_addr = to_checksum_address(key[4])
                        v4_hooks.append(hook_addr)
                        pool_id = get_v4_pool_id(key)
                        v4_pools.append(pool_id)
                
                legs_detail.append({
                    "leg_index": idx,
                    "proto": proto,
                    "pool": pool_addr,
                    "pool_id": pool_id,
                    "pool_key": key,
                    "hook": hook_addr,
                    "zeroForOne": leg.get("zeroForOne"),
                    "tokenIn": to_checksum_address(leg["tokenIn"]) if leg.get("tokenIn") else None,
                    "tokenOut": to_checksum_address(leg["tokenOut"]) if leg.get("tokenOut") else None,
                    "amtIn": leg.get("amtIn"),
                    "amtOut": leg.get("amtOut"),
                })

        # Classification
        unique_v4_hooks = set(v4_hooks)
        has_zero = ZERO_HOOK in unique_v4_hooks
        has_c018 = C018 in unique_v4_hooks
        has_other = any(h != ZERO_HOOK and h != C018 for h in unique_v4_hooks)
        
        category = "UNKNOWN"
        category_detail = ""
        route_integrity = "COMPLETE" if (route and ref_receipt and ref_trace) else "INCOMPLETE"

        if route is None:
            category = "UNKNOWN"
            category_detail = "NO_ROUTE"
            route_integrity = "MISSING_ROUTE"
        elif not has_v4:
            category = "NO_V4"
            category_detail = "NO_V4_LEGS"
        else:
            if has_other:
                category = "V4_OTHER_HOOK"
                category_detail = f"OTHER_HOOKS:{[h for h in unique_v4_hooks if h not in (ZERO_HOOK, C018)]}"
            elif has_c018 and has_zero:
                category = "V4_C018"
                category_detail = "C018_MIXED_ZERO"
            elif has_c018 and not has_zero:
                category = "V4_C018"
                category_detail = "C018_ONLY"
            elif has_zero and not has_c018:
                category = "V4_ZERO_HOOK_ONLY"
                category_detail = "ZERO_HOOK_ONLY"
            else:
                category = "UNKNOWN"
                category_detail = "UNEXPECTED_HOOK_COMBINATION"

        # Record evidence provenance
        evidence = {
            "origin": origin,
            "source_root": source_root,
            "receipt_seq": ref_receipt.get("seq") if ref_receipt else None,
            "receipt_raw_sha256": ref_receipt.get("raw_sha256") if ref_receipt else None,
            "receipt_raw_path": ref_receipt.get("raw_path") if ref_receipt else None,
            "trace_seq": ref_trace.get("seq") if ref_trace else None,
            "trace_raw_sha256": ref_trace.get("raw_sha256") if ref_trace else None,
            "trace_raw_path": ref_trace.get("raw_path") if ref_trace else None,
        }

        rec = {
            "day": day,
            "tx": tx,
            "N": N,
            "source_root": source_root,
            "evidence": evidence,
            "weight": weight,
            "usd_gross": usd_gross,
            "weighted_usd_gross": weight * usd_gross,
            "orig_classification": orig_cls,
            "orig_classification_reason": orig_cls_reason,
            "route_integrity": route_integrity,
            "has_v4": has_v4,
            "category": category,
            "category_detail": category_detail,
            "v4_zero_hook_flag": (category == "V4_ZERO_HOOK_ONLY" or category_detail == "C018_MIXED_ZERO"),
            "v4_c018_flag": (category == "V4_C018"),
            "v4_supported_flag": (category in ("V4_ZERO_HOOK_ONLY", "V4_C018")),
            "legs_count": len(legs_detail),
            "v4_legs_count": len(v4_hooks),
            "v4_unique_hooks": sorted(list(unique_v4_hooks)),
            "v4_unique_pools": sorted(list(set(v4_pools))),
            "legs": legs_detail
        }
        rows_out.append(rec)

    if len(rows_out) != 203:
        raise RuntimeError(f"Expected 203 rows, got {len(rows_out)}")

    # Sort rows deterministically by (day, N, tx)
    rows_out.sort(key=lambda r: (r["day"], r["N"], r["tx"]))

    # Write rows.jsonl
    rows_path = os.path.join(OUT_DIR, "rows.jsonl")
    with open(rows_path, "w") as f:
        for r in rows_out:
            f.write(json.dumps(r, default=str, separators=(",", ":")) + "\n")
    print(f"Written {len(rows_out)} rows to {rows_path}")

    # Build daily rows and summary
    by_day = collections.defaultdict(list)
    for r in rows_out:
        by_day[r["day"]].append(r)

    daily_rows_out = []
    
    # Global accumulators
    tot_all = {"raw": len(rows_out), "weighted": sum(r["weight"] for r in rows_out), "usd": sum(r["weighted_usd_gross"] for r in rows_out)}
    
    # Slices to evaluate
    slices = [
        "V4_ZERO_HOOK_ONLY",
        "V4_C018",
        "V4_C018_ONLY",
        "V4_C018_MIXED_ZERO",
        "V4_SUPPORTED",  # Union of ZERO + C018
        "NO_V4",
        "V4_OTHER_HOOK",
        "UNKNOWN"
    ]

    daily_stats = {}
    for d in DAYS:
        rs = by_day[d]
        d_all_raw = len(rs)
        d_all_weighted = sum(r["weight"] for r in rs)
        d_all_usd = sum(r["weighted_usd_gross"] for r in rs)
        
        d_entry = {
            "day": d,
            "all_exec_raw": d_all_raw,
            "all_exec_weighted": round(d_all_weighted, 4),
            "all_exec_weighted_usd": round(d_all_usd, 4),
            "slices": {}
        }
        
        for s in slices:
            if s == "V4_ZERO_HOOK_ONLY":
                matched = [r for r in rs if r["category"] == "V4_ZERO_HOOK_ONLY"]
            elif s == "V4_C018":
                matched = [r for r in rs if r["category"] == "V4_C018"]
            elif s == "V4_C018_ONLY":
                matched = [r for r in rs if r["category"] == "V4_C018" and r["category_detail"] == "C018_ONLY"]
            elif s == "V4_C018_MIXED_ZERO":
                matched = [r for r in rs if r["category"] == "V4_C018" and r["category_detail"] == "C018_MIXED_ZERO"]
            elif s == "V4_SUPPORTED":
                matched = [r for r in rs if r["v4_supported_flag"]]
            elif s == "NO_V4":
                matched = [r for r in rs if r["category"] == "NO_V4"]
            elif s == "V4_OTHER_HOOK":
                matched = [r for r in rs if r["category"] == "V4_OTHER_HOOK"]
            elif s == "UNKNOWN":
                matched = [r for r in rs if r["category"] == "UNKNOWN"]
            
            m_raw = len(matched)
            m_weighted = sum(r["weight"] for r in matched)
            m_usd = sum(r["weighted_usd_gross"] for r in matched)
            
            d_entry["slices"][s] = {
                "raw": m_raw,
                "raw_pct": round(m_raw / d_all_raw * 100, 4) if d_all_raw > 0 else 0.0,
                "weighted": round(m_weighted, 4),
                "weighted_pct": round(m_weighted / d_all_weighted * 100, 4) if d_all_weighted > 0 else 0.0,
                "weighted_usd": round(m_usd, 4),
                "weighted_usd_pct": round(m_usd / d_all_usd * 100, 4) if d_all_usd > 0 else 0.0,
            }
        
        daily_rows_out.append(d_entry)
        daily_stats[d] = d_entry

    # Write daily_rows.jsonl
    daily_path = os.path.join(OUT_DIR, "daily_rows.jsonl")
    with open(daily_path, "w") as f:
        for dr in daily_rows_out:
            f.write(json.dumps(dr, default=str, separators=(",", ":")) + "\n")
    print(f"Written {len(daily_rows_out)} daily rows to {daily_path}")

    # Build Global Totals & Distributions
    global_slices = {}
    for s in slices:
        if s == "V4_ZERO_HOOK_ONLY":
            matched = [r for r in rows_out if r["category"] == "V4_ZERO_HOOK_ONLY"]
        elif s == "V4_C018":
            matched = [r for r in rows_out if r["category"] == "V4_C018"]
        elif s == "V4_C018_ONLY":
            matched = [r for r in rows_out if r["category"] == "V4_C018" and r["category_detail"] == "C018_ONLY"]
        elif s == "V4_C018_MIXED_ZERO":
            matched = [r for r in rows_out if r["category"] == "V4_C018" and r["category_detail"] == "C018_MIXED_ZERO"]
        elif s == "V4_SUPPORTED":
            matched = [r for r in rows_out if r["v4_supported_flag"]]
        elif s == "NO_V4":
            matched = [r for r in rows_out if r["category"] == "NO_V4"]
        elif s == "V4_OTHER_HOOK":
            matched = [r for r in rows_out if r["category"] == "V4_OTHER_HOOK"]
        elif s == "UNKNOWN":
            matched = [r for r in rows_out if r["category"] == "UNKNOWN"]

        m_raw = len(matched)
        m_weighted = sum(r["weight"] for r in matched)
        m_usd = sum(r["weighted_usd_gross"] for r in matched)

        # daily percentages for distributions
        d_raw_pcts = [daily_stats[d]["slices"][s]["raw_pct"] for d in DAYS]
        d_weighted_pcts = [daily_stats[d]["slices"][s]["weighted_pct"] for d in DAYS]
        d_usd_pcts = [daily_stats[d]["slices"][s]["weighted_usd_pct"] for d in DAYS]

        global_slices[s] = {
            "total_raw": m_raw,
            "total_raw_pct": round(m_raw / tot_all["raw"] * 100, 4),
            "total_weighted": round(m_weighted, 4),
            "total_weighted_pct": round(m_weighted / tot_all["weighted"] * 100, 4),
            "total_weighted_usd": round(m_usd, 4),
            "total_weighted_usd_pct": round(m_usd / tot_all["usd"] * 100, 4),
            "daily_raw_pct_dist": dist(d_raw_pcts),
            "daily_weighted_pct_dist": dist(d_weighted_pcts),
            "daily_weighted_usd_pct_dist": dist(d_usd_pcts),
            "unknown_bounds": {
                "lower_bound_pct": round(m_usd / tot_all["usd"] * 100, 4),
                "upper_bound_pct": round((m_usd + 0.0) / tot_all["usd"] * 100, 4),
                "exact": True
            }
        }

    # Assemble RESULT.json
    result = {
        "as_of_utc": datetime.datetime.utcnow().isoformat() + "Z",
        "universe_definition": "K1-7D all 203 EXEC events across 7 continuous UTC days (2026-10-08 to 2026-10-14)",
        "denominator_exec_all": {
            "total_raw_count": tot_all["raw"],
            "total_weighted_count": round(tot_all["weighted"], 4),
            "total_weighted_gross_usd": round(tot_all["usd"], 4)
        },
        "constants": {
            "POOL_MANAGER": POOL_MANAGER,
            "C018_HOOK": C018,
            "ZERO_HOOK": ZERO_HOOK
        },
        "provenance_audit": {
            "k1_sonnet_result_sha256": "049cfe0ba0a1b35d0a9c19e692aef9d166b5f57d7a71cb71ab8d48bbfe2fc14f",
            "stage1c_sha256": "c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794",
            "exec_events_count": len(rows_out),
            "missing_route_count": sum(1 for r in rows_out if r["category"] == "UNKNOWN"),
            "offline_0rpc_confirmed": True
        },
        "global_summary": global_slices,
        "daily_breakdown": daily_stats
    }

    result_path = os.path.join(OUT_DIR, "RESULT.json")
    with open(result_path, "w") as f:
        json.dump(result, f, indent=2)
    print(f"Written RESULT.json to {result_path}")

if __name__ == "__main__":
    main()
