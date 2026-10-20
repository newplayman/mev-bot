#!/usr/bin/env python3
"""bset_proxy.py - CPU-only (no RPC) post-processing of raw/count_chunks.jsonl.

For every candidate new pool we already hold its 0-6h Swap logs. Group them by tx hash across ALL candidate pools:
a tx that carries >=2 Swap logs among candidate-pool logs is a 'multi-leg tx' (necessary condition for a cyclic arbitrage
that routes through >=2 swaps; at least one leg on a launch pool). This is only a ranking proxy for the SUPPLEMENTARY set B;
it is NOT the cyclic-arb detection (that is d2_census.analyze on receipts).
Output: bset_proxy.json (per-pool counters) - nothing hand-typed.
"""
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
POOLMGR = "0x498581ff718922c3f8e6a244956af099b2652b2b"


def pool_key(l):
    return l["topics"][1].lower() if l["address"].lower() == POOLMGR else l["address"].lower()


def main():
    seen = set()
    by_tx = collections.defaultdict(set)         # tx -> set of (pool, logIndex)
    tx_pos = {}                                  # tx -> (block, txIndex)
    swaps = collections.Counter()
    n_lines = 0
    for ln in (HERE / "raw" / "count_chunks.jsonl").open():
        n_lines += 1
        r = json.loads(ln)
        for l in r["v"]:
            key = (l["transactionHash"], l["logIndex"])
            if key in seen:
                continue
            seen.add(key)
            pk = pool_key(l)
            by_tx[l["transactionHash"]].add((pk, l["logIndex"]))
            tx_pos[l["transactionHash"]] = (int(l["blockNumber"], 16), int(l["transactionIndex"], 16))
            swaps[pk] += 1
    multi_txs = {h: v for h, v in by_tx.items() if len(v) >= 2}
    cross = {h: v for h, v in multi_txs.items() if len({p for p, _ in v}) >= 2}
    per_multi, per_cross = collections.Counter(), collections.Counter()
    for h, v in multi_txs.items():
        for p in {p for p, _ in v}:
            per_multi[p] += 1
    for h, v in cross.items():
        for p in {p for p, _ in v}:
            per_cross[p] += 1
    cross_txs = {h: {"block": tx_pos[h][0], "idx": tx_pos[h][1], "pools": sorted({p for p, _ in v})} for h, v in cross.items()}
    out = {"lines": n_lines, "cross_txs": cross_txs, "distinct_swap_logs": len(seen), "txs_with_swaps": len(by_tx),
           "multi_leg_txs": len(multi_txs), "cross_pool_multi_leg_txs": len(cross),
           "pools": {p: {"swaps": swaps[p], "multi_leg_txs": per_multi[p], "cross_pool_multi_leg_txs": per_cross[p]} for p in swaps}}
    (HERE / "bset_proxy.json").write_text(json.dumps(out))
    print({k: v for k, v in out.items() if k not in ("pools", "cross_txs")})


if __name__ == "__main__":
    main()
