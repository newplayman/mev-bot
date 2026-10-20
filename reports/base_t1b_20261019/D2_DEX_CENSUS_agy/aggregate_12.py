#!/usr/bin/env python3
"""12-window summary for the Base D2 DEX atomic-arb census (9 old windows in windows/ + 3 v2 windows in windows_v2/).

Every number is recomputed from the per-window cyclic_txs.json / result.json files (no hand-typed values).
Net/gross are counted ONLY over txs that are priced AND not suspect AND not lp_op ("clean", = the census' P_clean).
same_block for the 9 old windows is taken from windows_v2/old_windows_same_block_corrected/ (see notes): the old pipeline
lost tx_index for 12.8% of cyclic txs and mis-classified them as cross-block; the originally reported values are kept
side by side as *_as_reported.  The 3 v2 windows were produced with the fixed pipeline (corrected == reported).

Usage: python3 aggregate_12.py <delivery_dir>
"""
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

BASE = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
META = json.loads((BASE / "windows.json").read_text())
META = {w["id"]: w for w in META}
OLD_IDS = ["20261015_02", "20261015_06", "20261015_10", "20261018_02", "20261018_06", "20261018_10",
           "20261018_14", "20261018_18", "20261018_22"]
NEW_IDS = ["20261015_14", "20261015_18", "20261015_22"]
ORDER = sorted(OLD_IDS + NEW_IDS, key=lambda i: (META[i]["day"], META[i]["hour"]))


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def r(x, n=2):
    return None if x is None else round(x, n)


def share_top1(vals):
    s = sum(vals)
    return (max(vals) / s) if vals and s > 0 else None


def load_window(wid):
    d = (BASE / "windows" / wid) if wid in OLD_IDS else (BASE / "windows_v2" / wid)
    res = json.loads((d / "result.json").read_text())
    cyc = json.loads((d / "cyclic_txs.json").read_text())
    corr = None
    if wid in OLD_IDS:
        corr = json.loads((BASE / "windows_v2" / "old_windows_same_block_corrected" / f"{wid}.json").read_text())
    return res, cyc, corr


def window_row(wid):
    res, cyc, corr = load_window(wid)
    meta = META[wid]
    corr_by_tx = {x["tx"]: x for x in corr["per_tx"]} if corr else None
    for c in cyc:
        c["same_block_as_reported"] = c.get("same_block")
        if corr_by_tx is not None:
            c["same_block"] = corr_by_tx[c["tx"]]["same_block_corrected"]
    clean = [c for c in cyc if c.get("priced") and not c.get("suspect") and not c.get("lp_op")]
    gross = sum(c["gross_usd"] for c in clean)
    net = sum(c["net_usd"] for c in clean)
    gas = sum(c["gas_usd"] for c in clean)

    def net_where(pred, key="same_block"):
        return sum(c["net_usd"] for c in clean if pred(c.get(key)))

    net_cross = net_where(lambda v: v is False)
    net_same = net_where(lambda v: v is True)
    net_none = net_where(lambda v: v is None)
    net_cross_rep = net_where(lambda v: v is False, "same_block_as_reported")
    bots = {}
    for c in clean:
        b = bots.setdefault(c["to"], {"g": 0.0, "n": 0})
        b["g"] += c["gross_usd"]
        b["n"] += 1
    prio = [c["priority_fee_ratio"] for c in clean if c.get("priority_fee_ratio") is not None]
    tot = [c["total_fee_ratio"] for c in clean if c.get("total_fee_ratio") is not None]

    def sb_ratio(txs, key):
        t = sum(1 for c in txs if c.get(key) is True)
        f = sum(1 for c in txs if c.get(key) is False)
        return (t / (t + f)) if (t + f) else None

    row = {
        "window": wid, "day": meta["day"], "hour_utc": meta["hour"], "tag": meta["tag"],
        "source": "windows/ (old pipeline, same_block corrected offline)" if wid in OLD_IDS else "windows_v2/ (v2 pipeline)",
        "from_block": res["window"]["from_block"], "to_block": res["window"]["to_block"],
        "candidates": res["candidates"], "cyclic": res["cyclic"],
        "cyclic_priced": res["cyclic_priced"], "cyclic_unpriced": res["cyclic_unpriced"],
        "cyclic_suspect_or_lp_excluded": res["cyclic_priced_suspect_excluded"],
        "clean_n": len(clean),
        "gross_usd": r(gross), "gas_usd": r(gas), "net_usd": r(net),
        "net_positive_txs": sum(1 for c in clean if c["net_usd"] > 0),
        "bots": len(bots),
        "top1_share_gross": r(share_top1([b["g"] for b in bots.values()]), 4),
        "top1_share_txcount": r(share_top1([b["n"] for b in bots.values()]), 4),
        "priority_fee_over_gross_median": r(med(prio), 4),
        "total_fee_over_gross_median": r(med(tot), 4),
        "same_block_ratio_pipeline_def": r(sb_ratio(cyc, "same_block"), 4),
        "same_block_ratio_pipeline_def_as_reported": r(res["same_block_trigger"]["same_block_ratio"], 4),
        "same_block_ratio_clean_txs": r(sb_ratio(clean, "same_block"), 4),
        "net_usd_same_block_true": r(net_same), "net_usd_cross_block_false": r(net_cross), "net_usd_same_block_none": r(net_none),
        "net_usd_cross_block_false_as_reported": r(net_cross_rep),
        "n_same_block_true_clean": sum(1 for c in clean if c.get("same_block") is True),
        "n_same_block_false_clean": sum(1 for c in clean if c.get("same_block") is False),
        "n_same_block_none_clean": sum(1 for c in clean if c.get("same_block") is None),
        "n_tx_index_from_receipt_fallback": sum(1 for c in cyc if c.get("tx_index_src") == "receipt") if wid in NEW_IDS else (corr["n_missing_tx_index"] if corr else None),
        "check_vs_result_json": {
            "headline_n": res["headline"]["n"], "headline_gross": res["headline"]["gross_usd"], "headline_net": res["headline"]["net_usd"],
            "n_match": res["headline"]["n"] == len(clean),
            "gross_abs_diff": r(abs(res["headline"]["gross_usd"] - gross), 4), "net_abs_diff": r(abs(res["headline"]["net_usd"] - net), 4),
            "bots_match": res["distinct_bot_contracts"] == len(bots),
            "top1_gross_abs_diff": r(abs((res["top1_share_gross"] or 0) - (share_top1([b["g"] for b in bots.values()]) or 0)), 6),
            "top1_tx_abs_diff": r(abs((res["top1_share_txcount"] or 0) - (share_top1([b["n"] for b in bots.values()]) or 0)), 6),
            "prio_median_abs_diff": r(abs((res["priority_fee_ratio"]["p50_median"] or 0) - (med(prio) or 0)), 6),
            "total_median_abs_diff": r(abs((res["total_fee_ratio"]["p50_median"] or 0) - (med(tot) or 0)), 6),
        },
    }
    pooled = {"prio": prio, "tot": tot, "clean": clean, "cyc": cyc}
    return row, pooled


def group_stats(rows, pooled_list):
    n = len(rows)
    clean = [c for p in pooled_list for c in p["clean"]]
    cyc_all = [c for p in pooled_list for c in p["cyc"]]

    def s(k):
        return sum(x[k] for x in rows)

    def pooled_sb(txs, key):
        t = sum(1 for c in txs if c.get(key) is True)
        f = sum(1 for c in txs if c.get(key) is False)
        return (t / (t + f)) if (t + f) else None

    return {
        "windows": [x["window"] for x in rows], "n_windows": n,
        "sum_candidates": s("candidates"), "sum_cyclic": s("cyclic"), "sum_clean_n": s("clean_n"),
        "sum_gross_usd": r(s("gross_usd")), "sum_gas_usd": r(s("gas_usd")), "sum_net_usd": r(s("net_usd")),
        "window_median_gross_usd": r(med([x["gross_usd"] for x in rows])),
        "window_median_net_usd": r(med([x["net_usd"] for x in rows])),
        "daily_upper_bound_gross_usd_sum_x4": r(s("gross_usd") * 4),
        "daily_upper_bound_net_usd_sum_x4": r(s("net_usd") * 4),
        "window_median_net_x24_usd": r(med([x["net_usd"] for x in rows]) * 24),
        "bots_per_window_median": med([x["bots"] for x in rows]),
        "bots_distinct_across_group": len({c["to"] for c in clean}),
        "top1_share_gross_window_median": r(med([x["top1_share_gross"] for x in rows]), 4),
        "top1_share_txcount_window_median": r(med([x["top1_share_txcount"] for x in rows]), 4),
        "priority_fee_over_gross_median_of_windows": r(med([x["priority_fee_over_gross_median"] for x in rows]), 4),
        "priority_fee_over_gross_median_pooled_txs": r(med([c["priority_fee_ratio"] for c in clean if c.get("priority_fee_ratio") is not None]), 4),
        "total_fee_over_gross_median_of_windows": r(med([x["total_fee_over_gross_median"] for x in rows]), 4),
        "total_fee_over_gross_median_pooled_txs": r(med([c["total_fee_ratio"] for c in clean if c.get("total_fee_ratio") is not None]), 4),
        "same_block_ratio_mean_of_windows": r(sum(x["same_block_ratio_pipeline_def"] for x in rows) / n, 4),
        "same_block_ratio_pooled_pipeline_def": r(pooled_sb(cyc_all, "same_block"), 4),
        "same_block_ratio_pooled_pipeline_def_as_reported": r(pooled_sb(cyc_all, "same_block_as_reported"), 4),
        "same_block_ratio_pooled_clean_txs": r(pooled_sb(clean, "same_block"), 4),
        "cross_block_net_usd_sum": r(s("net_usd_cross_block_false")),
        "cross_block_net_usd_window_median": r(med([x["net_usd_cross_block_false"] for x in rows])),
        "cross_block_net_usd_daily_upper_bound_x4": r(s("net_usd_cross_block_false") * 4),
        "cross_block_net_usd_sum_as_reported_old_pipeline": r(s("net_usd_cross_block_false_as_reported")),
        "same_block_net_usd_sum": r(s("net_usd_same_block_true")),
        "same_block_none_net_usd_sum": r(s("net_usd_same_block_none")),
        "cross_block_net_share_of_net": r(s("net_usd_cross_block_false") / s("net_usd"), 4) if s("net_usd") else None,
    }


def main():
    rows, pooled = {}, {}
    missing = []
    for wid in ORDER:
        try:
            rows[wid], pooled[wid] = window_row(wid)
        except FileNotFoundError as e:
            missing.append({"window": wid, "error": str(e)})
    groups = {}
    for day, name in (("2026-10-18", "calm_2026-10-18"), ("2026-10-15", "burst_2026-10-15")):
        ids = [i for i in ORDER if META[i]["day"] == day and i in rows]
        if ids:
            groups[name] = group_stats([rows[i] for i in ids], [pooled[i] for i in ids])
            groups[name]["complete_6_of_6"] = len(ids) == 6
    out = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "DONE" if not missing and len(rows) == 12 else "PARTIAL",
        "missing_windows": missing,
        "definitions": {
            "clean": "priced AND NOT suspect AND NOT lp_op (suspect = gross>$50k or lp_op); unpriced txs never enter net/gross",
            "net_usd": "sum over clean txs of (gross_usd - gas_usd), gas incl. L1 data fee",
            "cross_block": "same_block == false (latest prior trigger swap on the arb's pools is in an EARLIER block); same_block None = no prior swap in window (kept separate)",
            "daily_upper_bound": "sum of the 6 windows of that day x 4 (windows are 1h, spaced 4h)",
            "window_median": "statistics.median over that day's windows",
            "ratio_medians": "per-window median over clean txs; 'pooled' = median over all clean txs of the day",
            "same_block_ratio_pipeline_def": "True/(True+False) over ALL cyclic txs of the window (census definition); *_clean_txs over clean txs only",
        },
        "same_block_correction_note": (
            "Old-window cyclic_txs.json lack tx_index for ~12.8% of txs (eth_getTransactionByHash returned result:null on the queried "
            "free endpoint) -> analyze_trigger_swaps used index 0 and could only find triggers in earlier blocks -> same_block was "
            "always False/None for them. The receipt transactionIndex (stored in cyclic_txs.json) is identical to tx.transactionIndex; "
            "same_block/delta_index were re-derived offline with the unchanged analyze_trigger_swaps from the cached stage-1 swap logs "
            "(fix_same_block_old.py: reproduces the stored values for 100% of txs when run as-is). gross/net/cyclic/candidate counts are unaffected."),
        "windows": [rows[i] for i in ORDER if i in rows],
        "groups": groups,
    }
    p = BASE / "d2_windows_summary_12.json"
    p.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"wrote {p} status={out['status']} windows={len(rows)} missing={len(missing)}")


if __name__ == "__main__":
    main()
