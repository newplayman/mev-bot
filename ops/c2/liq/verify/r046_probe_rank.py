#!/usr/bin/env python3
"""c2-liq: read-only N+1 rank of R-041-runner probes vs opponent atomic-arb positions.
usage: r046_probe_rank.py <journal.jsonl> <opponent arbs.csv> <out.json> [rpc]
Probe: TRIGGER record (result = trigger tx hash) and SEND_START/ACK/PENDING (result = own tx hash), joined by nonce.
j = own block - trigger block; p = own tx index. Opponent arb: k (0/1/>=2_or_UNKNOWN), q = tx_index.
Pairwise (per opponent arb): k=0 -> lose; k>=2 -> win iff our probe lands at j=1; k=1 -> win iff j=1 and p<q.
Win rate is averaged over our probe empirical distribution."""
import csv, json, re, sys, urllib.request, statistics as st
from collections import defaultdict
H = re.compile(r"0x[0-9a-fA-F]{64}$")
J, A, OUT = sys.argv[1:4]; RPC = sys.argv[4] if len(sys.argv) > 4 else "http://127.0.0.1:8547"
def rpc(m, p):
    q = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=60)).get("result")
recs = [json.loads(l) for l in open(J) if l.strip()]
trig, own, route = {}, defaultdict(set), {}
for r in recs:
    h, n = str(r.get("result", "")).lower(), r.get("nonce")
    if r.get("status") == "TRIGGER" and H.fullmatch(h): trig[n] = h
    if r.get("status") in ("SEND_START", "ACK", "PENDING") and H.fullmatch(h):
        own[n].add(h); route.setdefault(n, r.get("route"))
probes = []
for n in sorted(own, key=str):
    row = {"nonce": n, "route": route.get(n), "trigger_tx": trig.get(n), "own_txs": sorted(own[n])}
    landed = [(h, rpc("eth_getTransactionReceipt", [h])) for h in own[n]]
    landed = [(h, x) for h, x in landed if x]
    if len(landed) != 1: row["status"] = f"UNKNOWN_landed_{len(landed)}"; probes.append(row); continue
    h, rc = landed[0]; ob, p = int(rc["blockNumber"], 16), int(rc["transactionIndex"], 16)
    blk = rpc("eth_getBlockByNumber", [hex(ob), False])
    row.update(own_tx=h, own_block=ob, p=p, block_tx_count=len(blk["transactions"]), status_ok=rc["status"] == "0x1")
    if trig.get(n):
        tr = rpc("eth_getTransactionReceipt", [trig[n]])
        if tr:
            tb = int(tr["blockNumber"], 16); row.update(trigger_block=tb, trigger_index=int(tr["transactionIndex"], 16), j=ob - tb)
    row["status"] = "OK" if "j" in row else "UNKNOWN_trigger"
    probes.append(row)
ok = [x for x in probes if x["status"] == "OK"]
j1 = [x["p"] for x in ok if x["j"] == 1]
opp = list(csv.DictReader(open(A)))
def usd(x):
    try: return float(x["profit_usd"])
    except Exception: return None
wins, wsum, tot = 0.0, 0.0, 0.0; byk = defaultdict(lambda: [0, 0.0, 0.0])
frac_j1 = len(j1) / len(ok) if ok else None
for o in opp:
    k = o["k"]; q = int(o["tx_index"]); u = usd(o)
    if not ok: break
    w = 0.0 if k == "0" else (frac_j1 if k != "1" else sum(1 for p in j1 if p < q) / len(ok))
    wins += w; byk[k][0] += 1; byk[k][1] += w
    if u is not None: wsum += w * u; tot += u; byk[k][2] += w * u
q1 = sorted(int(o["tx_index"]) for o in opp if o["k"] == "1")
res = {"probes_n": len(probes), "probes_ok": len(ok), "j_dist": {str(j): sum(1 for x in ok if x["j"] == j) for j in sorted({x["j"] for x in ok})},
       "p_at_j1": {"n": len(j1), "p50": st.median(j1) if j1 else None, "min": min(j1) if j1 else None, "max": max(j1) if j1 else None, "values": sorted(j1)},
       "by_route": {r: {"n": len([x for x in ok if x["route"] == r]), "p50_j1": (st.median([x["p"] for x in ok if x["route"] == r and x["j"] == 1]) if [x for x in ok if x["route"] == r and x["j"] == 1] else None)} for r in {x["route"] for x in ok}},
       "opp_k1_index": {"n": len(q1), "p50": st.median(q1) if q1 else None},
       "pairwise_win_count_share": wins / len(opp) if opp and ok else None,
       "pairwise_win_usd_share": wsum / tot if tot else None,
       "win_by_k": {k: {"n": v[0], "win_count_share": v[1] / v[0] if v[0] else None, "win_usd": v[2]} for k, v in byk.items()},
       "probes": probes}
json.dump(res, open(OUT, "w"), indent=1, default=str)
print(json.dumps({k: v for k, v in res.items() if k != "probes"}, indent=1, default=str))
