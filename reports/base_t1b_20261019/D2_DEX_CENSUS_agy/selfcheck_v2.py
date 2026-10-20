#!/usr/bin/env python3
"""v2 self-check: re-derive 20 already-known cyclic txs of the finished window 20261018_02 with d2_census_v2
(only receipts / headers / tx bodies of those 20 txs are fetched; the window's swap logs come from the READ-ONLY
stage-1 cache of the old run, all other known cyclic txs are only used as trigger-exclusion markers) and compare with
windows/20261018_02/cyclic_txs.json. Tolerance 1e-4 USD on gross_usd / net_usd, exact on same_block.
"""
import json
import sys
from pathlib import Path

import d2_census_v2 as m

WID = "20261018_02"
TOL = 1e-4

meta = {w["id"]: w for w in json.loads(Path("windows.json").read_text())}[WID]
old_dir = Path("windows") / WID
old = json.loads((old_dir / "cyclic_txs.json").read_text())
print(f"old cyclic txs: {len(old)}")


def pick(old):
    clean = [c for c in old if c.get("priced") and not c.get("suspect")]
    flagged = [c for c in old if c.get("suspect")]
    xblk = [c for c in clean if c.get("same_block") is False]
    chosen, seen = [], set()

    def add(c):
        if c["tx"] not in seen and len(chosen) < 20:
            seen.add(c["tx"])
            chosen.append(c)

    for c in xblk[:3]:
        add(c)
    for c in flagged[:3]:
        add(c)
    step = max(1, len(clean) // 14)
    for c in clean[::step]:
        add(c)
    for c in clean:
        add(c)
    return chosen


chosen = pick(old)
chosen_h = {c["tx"] for c in chosen}
print(f"chosen {len(chosen)} txs; same_block mix: "
      f"{sum(1 for c in chosen if c.get('same_block') is True)} True / {sum(1 for c in chosen if c.get('same_block') is False)} False / "
      f"{sum(1 for c in chosen if c.get('same_block') is None)} None; suspect/lp_op: {sum(1 for c in chosen if c.get('suspect'))}")

out_dir = Path("windows_v2") / ("selfcheck_20261018_02" + (sys.argv[1] if len(sys.argv) > 1 else ""))
res = m.run_census(chain_id=8453, rpc_file="rpc_pools_tier0.json", from_block=meta["from_block"], to_block=meta["to_block"],
                   out_dir=str(out_dir), workers=3, rpc_log_file="windows_v2/rpc_log.jsonl",
                   only_txs=chosen_h, trigger_exclude={c["tx"] for c in old},
                   stage1_seed_dir=str(old_dir / "raw" / "swap_logs"))
new = {c["tx"]: c for c in json.loads((out_dir / "cyclic_txs.json").read_text())}
print(f"v2 recomputed cyclic txs: {len(new)} of {len(chosen_h)} chosen")

# expected same_block: stored value when the old run had a real tx_index; otherwise the offline-corrected value
# (old run lacked tx_index for ~12.8% of txs because eth_getTransactionByHash answered null -> see fix_same_block_old.py)
corr = {r["tx"]: r for r in json.loads((Path("windows_v2") / "old_windows_same_block_corrected" / f"{WID}.json").read_text())["per_tx"]}
rows, bad = [], 0
for c in chosen:
    n = new.get(c["tx"])
    if n is None:
        rows.append({"tx": c["tx"], "ok": False, "why": "not cyclic in v2 recompute (or native-in filtered)"})
        bad += 1
        continue
    d = {}
    ok = True
    for k in ("gross_usd", "net_usd"):
        a, b = c.get(k), n.get(k)
        if a is None and b is None:
            d[k] = 0.0
        elif a is None or b is None:
            d[k] = None
            ok = False
        else:
            d[k] = abs(a - b)
            ok = ok and d[k] < TOL
    old_missing_idx = "tx_index" not in c
    exp_sb = corr[c["tx"]]["same_block_corrected"] if old_missing_idx else c.get("same_block")
    exp_di = corr[c["tx"]]["delta_index_corrected"] if old_missing_idx else c.get("delta_index")
    sb_ok = exp_sb == n.get("same_block")
    ok = ok and sb_ok
    extra = {k: (c.get(k) == n.get(k)) for k in ("gas_wei", "priority_fee_wei", "lp_op", "suspect", "priced", "pools", "pos", "block")}
    extra["tx_index(vs receipt transactionIndex)"] = (n.get("tx_index") == c.get("transactionIndex"))
    extra["delta_index(vs expected)"] = (exp_di == n.get("delta_index"))
    ok = ok and all(extra.values())
    if not ok:
        bad += 1
    rows.append({"tx": c["tx"], "ok": ok, "old_gross": c.get("gross_usd"), "new_gross": n.get("gross_usd"), "old_net": c.get("net_usd"),
                 "new_net": n.get("net_usd"), "abs_diff": d, "old_same_block": c.get("same_block"), "new_same_block": n.get("same_block"), "expected_same_block": exp_sb,
                 "old_run_lacked_tx_index": old_missing_idx,
                 "extra_fields_equal": extra})

summary = {"window": WID, "n_chosen_where_old_run_lacked_tx_index": sum(1 for c in chosen if "tx_index" not in c),
           "n_where_old_same_block_differs_from_corrected": sum(1 for r in rows if r.get("old_run_lacked_tx_index") and r.get("old_same_block") != r.get("expected_same_block")), "n_chosen": len(chosen), "n_recomputed": len(new), "n_mismatch": bad, "tolerance_usd": TOL,
           "max_abs_diff_gross": max((r["abs_diff"].get("gross_usd") or 0) for r in rows if r.get("abs_diff")) if any(r.get("abs_diff") for r in rows) else None,
           "max_abs_diff_net": max((r["abs_diff"].get("net_usd") or 0) for r in rows if r.get("abs_diff")) if any(r.get("abs_diff") for r in rows) else None,
           "pass": bad == 0, "rows": rows, "rpc_usage": res["rpc_usage"], "v2_disk": res["v2_disk"]}
(out_dir / "selfcheck_result.json").write_text(json.dumps(summary, indent=2, default=str))
print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=2, default=str))
for r in rows:
    print(("OK  " if r["ok"] else "BAD ") + r["tx"][:14], r.get("old_gross"), r.get("new_gross"), r.get("old_net"), r.get("new_net"),
          "sb old/exp/new:", r.get("old_same_block"), r.get("expected_same_block"), r.get("new_same_block"),
          "old_lacked_idx" if r.get("old_run_lacked_tx_index") else "", r.get("why", ""))
sys.exit(0 if bad == 0 else 1)
