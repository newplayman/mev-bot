#!/usr/bin/env python3
"""Hand-verification helper: print raw receipt transfers + swap logs of one tx (fresh RPC fetch, read-only).
   python3 tools/onchain_research/verify_tx.py --chain-id 130 --rpc-file tools/onchain_research/rpc_pools.json --tx 0x..."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import evm_arb_census as m

ap = argparse.ArgumentParser()
ap.add_argument("--chain-id", required=True); ap.add_argument("--rpc-file", required=True); ap.add_argument("--tx", required=True)
a = ap.parse_args()
cfg = json.loads(Path(a.rpc_file).read_text())["chains"][a.chain_id]
pool = m.RpcPool(cfg)
rc, _ = pool.call("eth_getTransactionReceipt", [a.tx])
tx, _ = pool.call("eth_getTransactionByHash", [a.tx])
print("from", rc["from"], "to", rc["to"], "block", int(rc["blockNumber"], 16), "status", rc["status"], "tx.value", int(tx["value"], 16))
print("gasUsed", int(rc["gasUsed"], 16), "effGasPrice", int(rc.get("effectiveGasPrice", "0x0"), 16), "l1Fee", int(rc.get("l1Fee", "0x0") or "0x0", 16))
A = {rc["from"].lower(), rc["to"].lower()}
bal = {}
for i, l in enumerate(rc["logs"]):
    t = l["topics"]; ad = l["address"]
    if t[0] in m.SWAP_TOPICS:
        print(f"[{i}] SWAP {m.SWAP_TOPICS[t[0]]:14s} pool {ad}")
    elif t[0] == m.T_TRANSFER and len(t) == 3:
        f, to = m.addr_of(t[1]), m.addr_of(t[2]); v = int(l["data"], 16)
        tag = ("A-IN" if to in A else "") + ("A-OUT" if f in A else "")
        print(f"[{i}] TRANSFER token {ad} {f[:8]}.. -> {to[:8]}.. {v} {tag}")
        bal[ad.lower()] = bal.get(ad.lower(), 0) + (v if to in A else 0) - (v if f in A else 0)
    elif t[0] in (m.T_DEPOSIT, m.T_WITHDRAW):
        print(f"[{i}] {'DEPOSIT' if t[0]==m.T_DEPOSIT else 'WITHDRAW'} {ad} {m.addr_of(t[1])[:8]}.. {int(l['data'],16)}")
print("A-delta per token (raw, before WETH-wrap offsets):", bal)
