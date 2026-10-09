#!/usr/bin/env python3
"""T8 Q3b (read-only, offline math + archive eth_call): counterfactual proceeds of selling seized wsNET->NET into V2 pair (0.3%) and the v4 NET/USDG pool (in-range virtual reserves, fee from slot0),
using state at B-1; optimal split; max profitable seize size. usage: t8_q3b.py <rps>"""
import sys, os, json, math
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R, sel
from keccak_topic import keccak256
from t8_morpho import *
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
ra = R("https://robinhood.api.pocket.network", float(sys.argv[1])); ro = R("https://rpc.mainnet.chain.robinhood.com", 0.1)
WS = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"; PAIR = "0x59f95461e68e0c77605299791e1449f175165b54"; PM = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
PID = bytes.fromhex("0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"); BASE = int.from_bytes(keccak256(PID + (6).to_bytes(32, "big")), "big")
LLTV = 0.625; LIF = 1 / (1 - 0.3 * (1 - LLTV))
Q = json.load(open(D + "q3_receipts.json")); OUT = []
def v2_out(U, N, dn, fee=0.003): return U * dn * (1 - fee) / (N + dn * (1 - fee))
def v4_virtual(L, sq):
    s = sq / 2 ** 96; return L / s, L * s     # USDG raw (token0), NET raw (token1)
def best_split(n, U2, N2, U4, N4, f4):
    lo, hi = 0.0, n
    for _ in range(60):
        a = (lo + hi) / 2; e = 1e-4 * max(n, 1)
        g = lambda a_: v2_out(U2, N2, a_) + (U4 * (n - a_) * (1 - f4) / (N4 + (n - a_) * (1 - f4)))
        if g(min(n, a + e)) > g(max(0, a - e)): lo = a
        else: hi = a
    a = (lo + hi) / 2; return a, v2_out(U2, N2, a) + U4 * (n - a) * (1 - f4) / (N4 + (n - a) * (1 - f4))
for q in Q:
    B = q["B"]; L = q["liq"]
    if L["repaid"] < 1_000_000: continue   # dust events (<$1) skipped
    blk = hex(B - 1); ts_B = int(ro.call("eth_getBlockByNumber", [hex(B), False])["result"]["timestamp"], 16)
    idx = int(ra.ec(WS, sel("wsToSNet(uint256)") + hex(10 ** 18)[2:].zfill(64), blk), 16)   # sNET(1e9) per wsNET
    res = ra.ec(PAIR, "0x0902f1ac", blk); r0 = int(res[2:66], 16); r1 = int(res[66:130], 16)
    t0 = ra.ec(PAIR, "0x0dfe1681", blk); usdg_first = t0[-40:].lower() == "5fc5360d0400a0fd4f2af552add042d716f1d168"
    U2, N2 = (r0, r1) if usdg_first else (r1, r0)
    v = int(ra.ec(PM, sel("extsload(bytes32)") + hex(BASE)[2:].zfill(64), blk), 16); sq = v & (2 ** 160 - 1); lpfee = ((v >> 208) & (2 ** 24 - 1)) / 1e6
    liq4 = int(ra.ec(PM, sel("extsload(bytes32)") + hex(BASE + 3)[2:].zfill(64), blk), 16) & (2 ** 128 - 1)
    U4, N4 = v4_virtual(liq4, sq)
    O = price_at(ra, blk, ts_B)
    if O is None: print("oracle revert", B); continue
    seized = L["seized"]; n_net = seized * idx / 1e18          # NET raw (1e9)
    a, proceeds = best_split(n_net, U2, N2, U4, N4, lpfee)
    repaid = L["repaid"]; prof_model = proceeds - repaid
    mkt_ws = (U2 / 1e6) / (N2 / 1e9) * (idx / 1e9); orc_ws = O / 1e36 * 1e18 / 1e6
    # profit(S) curve: S in wsNET raw; repaid(S) = S*O/1e36/LIF
    def prof(S):
        n = S * idx / 1e18; _, pr = best_split(n, U2, N2, U4, N4, lpfee); return pr - (S * O / 1e36) / LIF
    grid = [10 ** 18 * x for x in (0.05, 0.1, 0.2, 0.4, 0.7, 1, 1.5, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128)]
    pv = [(S, prof(S)) for S in grid]; best = max(pv, key=lambda z: z[1]); be = [S for S, p in pv if p > 0]
    rec = dict(B=B, ts_B=ts_B, repaid_usd=repaid / 1e6, seized_ws=seized / 1e18, idx=idx / 1e9, v2_usdg=U2 / 1e6, v2_net=N2 / 1e9, v4_virt_usdg=U4 / 1e6, v4_virt_net=N4 / 1e9, v4_fee=lpfee,
               market_ws_usd=mkt_ws, oracle_ws_usd=orc_ws, mkt_over_oracle=mkt_ws / orc_ws, model_proceeds_usd=proceeds / 1e6, model_net_usd=prof_model / 1e6, model_v2_share=a / n_net,
               realized_profit_usd=(q["usdg_net_top"][0][1] if q["usdg_net_top"] else None), gas_eth=q["gas_eth"],
               opt_seize_ws=best[0] / 1e18, opt_profit_usd=best[1] / 1e6, max_profitable_seize_ws=(max(be) / 1e18 if be else 0), grid_max_ws=grid[-1] / 1e18)
    OUT.append(rec); print(json.dumps(rec), flush=True)
json.dump(OUT, open(D + "q3b_model.json", "w"), indent=1)
