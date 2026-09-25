#!/usr/bin/env python3
"""
R15-BSCLAT step 1: extract STRICT positive-profit trades and build the
target-block / interesting-pool / arb-tx-hash indices needed for step 2's
single streaming pass over the raw segment files.

Read-only. Writes only under ~/r14_artifacts/bsclat/.
"""
import json
import os

SRC = os.path.expanduser("~/r14_artifacts/bscstrict/BSC_REALIZED_STRICT_R15e.json")
OUT_DIR = os.path.expanduser("~/r14_artifacts/bsclat")

with open(SRC) as f:
    d = json.load(f)

ev = d["closed_loop_arbitrage"]["events_sample"]
coverage = d["coverage"]
final_summary = d["final_summary"]
losing = d["losing_contract_analysis"]

# All detected closed-loop arbitrage candidates (STRICT+LOOSE+REJECTED) --
# used operationally to define "non-arbitrage swap" when searching for a
# trigger: a preceding swap whose tx_hash is in this set is itself part of
# a detected arb loop and is skipped when looking for the trigger.
all_arb_tx_hashes = sorted(set(e["tx_hash"] for e in ev))

strict_pos = [
    e for e in ev
    if e.get("strict_verdict") == "STRICT" and (e.get("net_profit_after_gas_usd") or 0) > 0
]

assert len(strict_pos) == final_summary["positive_count"], (
    len(strict_pos), final_summary["positive_count"]
)
tot = round(sum(e["net_profit_after_gas_usd"] for e in strict_pos), 6)
assert abs(tot - final_summary["positive_sum_usd"]) < 0.01, (tot, final_summary["positive_sum_usd"])

flagged_losing_tx_to = set(
    c["tx_to"] for c in losing["contracts"] if c.get("flagged_losing_contract_suspected_hook_drain")
)

trades = []
for e in strict_pos:
    trades.append({
        "tx_hash": e["tx_hash"],
        "block_number": e["block_number"],
        "pools": e["pools"],
        "net_profit_after_gas_usd": e["net_profit_after_gas_usd"],
        "tx_to": e.get("tx_to"),
        "flagged_losing_contract": bool(e.get("flagged_losing_contract")) or (e.get("tx_to") in flagged_losing_tx_to),
    })

target_blocks = sorted(set(t["block_number"] for t in trades))
interesting_pools = sorted(set(p for t in trades for p in t["pools"]))

os.makedirs(OUT_DIR, exist_ok=True)
with open(os.path.join(OUT_DIR, "step1_trades.json"), "w") as f:
    json.dump({
        "source_file": SRC,
        "coverage": coverage,
        "n_strict_positive": len(trades),
        "sum_net_profit_after_gas_usd": tot,
        "sum_excl_flagged_losing": round(sum(t["net_profit_after_gas_usd"] for t in trades if not t["flagged_losing_contract"]), 6),
        "n_flagged_losing": sum(1 for t in trades if t["flagged_losing_contract"]),
        "target_block_count": len(target_blocks),
        "interesting_pool_count": len(interesting_pools),
        "all_arb_tx_hash_count": len(all_arb_tx_hashes),
        "trades": trades,
    }, f)

with open(os.path.join(OUT_DIR, "step1_target_blocks.json"), "w") as f:
    json.dump(target_blocks, f)

with open(os.path.join(OUT_DIR, "step1_interesting_pools.json"), "w") as f:
    json.dump(interesting_pools, f)

with open(os.path.join(OUT_DIR, "step1_arb_tx_hashes.json"), "w") as f:
    json.dump(all_arb_tx_hashes, f)

print(f"n_strict_positive={len(trades)} sum={tot} target_blocks={len(target_blocks)} "
      f"interesting_pools={len(interesting_pools)} all_arb_tx={len(all_arb_tx_hashes)}")
