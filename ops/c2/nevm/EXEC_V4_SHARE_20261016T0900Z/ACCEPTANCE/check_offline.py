import json, os, sys, hashlib

OUT_DIR = '/data2/c2-nevm-exec-v4-share-20261016T0900Z'
HERE = '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z'
STAGE1C = '/data2/t1-fastline-capacity-20261015T100509Z/stage1c.jsonl'

EXPECTED_K1_SHA = '049cfe0ba0a1b35d0a9c19e692aef9d166b5f57d7a71cb71ab8d48bbfe2fc14f'
EXPECTED_STAGE1C_SHA = 'c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794'

def sha256_file(p):
    if not os.path.isfile(p): return None
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def check():
    checks = []
    
    # 1. SHA checks
    k1_sha = sha256_file(os.path.join(HERE, "RESULT.json"))
    s1c_sha = sha256_file(STAGE1C)
    checks.append(("K1 RESULT.json SHA256", k1_sha == EXPECTED_K1_SHA, f"expected {EXPECTED_K1_SHA}, got {k1_sha}"))
    checks.append(("stage1c.jsonl SHA256", s1c_sha == EXPECTED_STAGE1C_SHA, f"expected {EXPECTED_STAGE1C_SHA}, got {s1c_sha}"))

    # 2. Rows count & uniqueness
    rows_path = os.path.join(OUT_DIR, "rows.jsonl")
    with open(rows_path) as f:
        rows = [json.loads(line) for line in f]
    
    checks.append(("rows.jsonl count == 203", len(rows) == 203, f"count={len(rows)}"))
    tx_set = set(r["tx"].lower() for r in rows)
    checks.append(("tx uniqueness == 203", len(tx_set) == 203, f"unique txs={len(tx_set)}"))

    # 3. Denominator match with exec_events
    with open(os.path.join(HERE, "exec_events.jsonl")) as f:
        exec_events = [json.loads(line) for line in f]
    e_tx_map = {e["tx"].lower(): e for e in exec_events}
    
    mismatches = []
    for r in rows:
        tx = r["tx"].lower()
        if tx not in e_tx_map:
            mismatches.append(f"tx {tx} not in exec_events")
            continue
        e = e_tx_map[tx]
        if abs(r["weight"] - float(e["weight"])) > 1e-6:
            mismatches.append(f"tx {tx} weight mismatch: {r['weight']} vs {e['weight']}")
        if abs(r["usd_gross"] - float(e["competitor_gross_usd"])) > 1e-4:
            mismatches.append(f"tx {tx} usd mismatch: {r['usd_gross']} vs {e['competitor_gross_usd']}")
    
    checks.append(("all rows match exec_events on weight and usd", len(mismatches) == 0, f"mismatches: {len(mismatches)}"))

    # 4. Check category mutual exclusivity and completeness
    cat_counts = collections.Counter(r["category"] for r in rows)
    checks.append(("mutual exclusive categories sum to 203", sum(cat_counts.values()) == 203, str(dict(cat_counts))))
    checks.append(("UNKNOWN count == 0", cat_counts["UNKNOWN"] == 0, f"UNKNOWN={cat_counts['UNKNOWN']}"))

    # 5. Check daily_rows against rows.jsonl
    daily_path = os.path.join(OUT_DIR, "daily_rows.jsonl")
    with open(daily_path) as f:
        daily_rows = [json.loads(line) for line in f]
    
    checks.append(("daily_rows count == 7", len(daily_rows) == 7, f"count={len(daily_rows)}"))
    
    daily_sum_raw = sum(dr["all_exec_raw"] for dr in daily_rows)
    daily_sum_weighted = sum(dr["all_exec_weighted"] for dr in daily_rows)
    daily_sum_usd = sum(dr["all_exec_weighted_usd"] for dr in daily_rows)
    
    checks.append(("daily sum raw == 203", daily_sum_raw == 203, f"sum={daily_sum_raw}"))
    checks.append(("daily sum weighted == 654.43", abs(daily_sum_weighted - 654.43) < 1e-2, f"sum={daily_sum_weighted:.4f}"))
    checks.append(("daily sum usd == 797.998", abs(daily_sum_usd - 797.998) < 1e-2, f"sum={daily_sum_usd:.4f}"))

    # 6. Check RESULT.json consistency
    res_path = os.path.join(OUT_DIR, "RESULT.json")
    with open(res_path) as f:
        res = json.load(f)
    
    g_z = res["global_summary"]["V4_ZERO_HOOK_ONLY"]
    checks.append(("RESULT V4_ZERO_HOOK_ONLY raw == 114", g_z["total_raw"] == 114, f"raw={g_z['total_raw']}"))
    checks.append(("RESULT V4_ZERO_HOOK_ONLY weighted == 373.29", abs(g_z["total_weighted"] - 373.29) < 1e-2, f"weighted={g_z['total_weighted']}"))
    checks.append(("RESULT V4_ZERO_HOOK_ONLY usd == 405.0313", abs(g_z["total_weighted_usd"] - 405.0313) < 1e-2, f"usd={g_z['total_weighted_usd']}"))
    checks.append(("RESULT V4_ZERO_HOOK_ONLY usd_pct == 50.7559%", abs(g_z["total_weighted_usd_pct"] - 50.7559) < 1e-2, f"usd_pct={g_z['total_weighted_usd_pct']}"))

    g_s = res["global_summary"]["V4_SUPPORTED"]
    checks.append(("RESULT V4_SUPPORTED raw == 119", g_s["total_raw"] == 119, f"raw={g_s['total_raw']}"))
    checks.append(("RESULT V4_SUPPORTED usd == 417.4056", abs(g_s["total_weighted_usd"] - 417.4056) < 1e-2, f"usd={g_s['total_weighted_usd']}"))
    checks.append(("RESULT V4_SUPPORTED usd_pct == 52.3066%", abs(g_s["total_weighted_usd_pct"] - 52.3066) < 1e-2, f"usd_pct={g_s['total_weighted_usd_pct']}"))

    print("=================== OFFLINE CHECKER RESULTS ===================")
    all_ok = True
    for name, ok, detail in checks:
        status = "PASS" if ok else "FAIL"
        if not ok: all_ok = False
        print(f"[{status}] {name}: {detail}")
    print("===============================================================")
    print(f"OVERALL STATUS: {'ALL CHECKS PASSED' if all_ok else 'CHECKS FAILED'}")
    return all_ok

if __name__ == "__main__":
    import collections
    ok = check()
    sys.exit(0 if ok else 1)
