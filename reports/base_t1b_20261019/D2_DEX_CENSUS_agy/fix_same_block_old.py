#!/usr/bin/env python3
"""Offline (zero RPC) same_block correction for the 9 finished windows.

Finding: in the old pipeline `eth_getTransactionByHash` sometimes returned `result: null` from the endpoint that was
asked, so ~12.8% of cyclic txs have no `tx_index`; analyze_trigger_swaps then used index 0 and could only see triggers in
EARLIER blocks, i.e. those txs were always classified same_block=False/None.  The receipt's `transactionIndex`
(stored in cyclic_txs.json) is the same value, so the correction is exact.

For every old window this script
  1. re-runs analyze_trigger_swaps on cyclic_txs.json AS IS (missing tx_index -> 0) and must reproduce the stored
     same_block for 100% of txs (validates the offline path against the old pipeline);
  2. re-runs it with tx_index filled from transactionIndex -> corrected same_block / delta_index.
Reads windows/<id>/{cyclic_txs.json,result.json,raw/swap_logs/*.json.gz} (read-only); writes only into
windows_v2/old_windows_same_block_corrected/.
"""
import copy
import glob
import gzip
import json
from pathlib import Path

import d2_census_v2 as m

OUT = Path("windows_v2") / "old_windows_same_block_corrected"
OUT.mkdir(parents=True, exist_ok=True)
IDS = ["20261015_02", "20261015_06", "20261015_10", "20261018_02", "20261018_06", "20261018_10",
       "20261018_14", "20261018_18", "20261018_22"]

for wid in IDS:
    wd = Path("windows") / wid
    cyc_old = json.loads((wd / "cyclic_txs.json").read_text())
    res = json.loads((wd / "result.json").read_text())
    logs = []
    # use exactly the step-50 chunk files the census used (the cache dir may hold leftovers of other chunkings)
    wa, wb = res["window"]["from_block"], res["window"]["to_block"]
    for s0 in range(wa, wb + 1, 50):
        f = wd / "raw" / "swap_logs" / f"{s0}_{min(s0 + 49, wb)}.json.gz"
        with gzip.open(f, "rt") as fh:
            logs.extend(json.loads(fh.read()))
    bots = {c["to"] for c in cyc_old}

    # 1) validation: reproduce the stored values exactly
    a = copy.deepcopy(cyc_old)
    ratio_a, _ = m.analyze_trigger_swaps(a, logs, bots)
    repro_mismatch = sum(1 for x, y in zip(cyc_old, a) if x.get("same_block") != y.get("same_block") or x.get("delta_index") != y.get("delta_index"))

    # 2) corrected
    b = copy.deepcopy(cyc_old)
    missing = 0
    for c in b:
        if "tx_index" not in c:
            c["tx_index"] = c["transactionIndex"]
            c["tx_index_src"] = "receipt"
            missing += 1
    ratio_b, _ = m.analyze_trigger_swaps(b, logs, bots)

    per_tx = [{"tx": c["tx"], "tx_index_src": c.get("tx_index_src", "tx_body"), "same_block_old": o.get("same_block"),
               "same_block_corrected": c.get("same_block"), "delta_index_corrected": c.get("delta_index")}
              for o, c in zip(cyc_old, b)]
    changed = sum(1 for r in per_tx if r["same_block_old"] != r["same_block_corrected"])
    out = {
        "window": wid, "n_cyclic": len(cyc_old), "n_swap_logs_loaded": len(logs), "swap_logs_in_result": res["swap_logs"],
        "n_missing_tx_index": missing,
        "offline_path_reproduces_stored_same_block": repro_mismatch == 0, "repro_mismatch_count": repro_mismatch,
        "same_block_ratio_reported": res["same_block_trigger"]["same_block_ratio"],
        "same_block_ratio_reproduced": ratio_a,
        "same_block_ratio_corrected": ratio_b,
        "n_same_block_changed_by_correction": changed,
        "per_tx": per_tx,
    }
    (OUT / f"{wid}.json").write_text(json.dumps(out))
    print(f"{wid}: cyclic={len(cyc_old)} logs={len(logs)}/{res['swap_logs']} missing_tx_index={missing} "
          f"repro_ok={repro_mismatch == 0} ratio reported={res['same_block_trigger']['same_block_ratio']:.4f} "
          f"reproduced={ratio_a:.4f} corrected={ratio_b:.4f} changed_tx={changed}", flush=True)
