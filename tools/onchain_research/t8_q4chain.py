#!/usr/bin/env python3
"""T8 Q4 (read-only): time series of sNET index, NET spot (pair reserves), treasury RFV/backing, epoch distribute, at lookbacks. rps small."""
import sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R, sel
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
ro = R("https://rpc.mainnet.chain.robinhood.com", 0.25); ra = R("https://robinhood.api.pocket.network", 0.25)
WS = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"; PAIR = "0x59f95461e68e0c77605299791e1449f175165b54"; TR = "0x04822ea321a0dee6f40656172f29312104855d66"
ST = "0xb078cc304a0b264c5f3680dc0488954accd02e87"; SNET = "0xb773ec2c326b7f98a5a83fc098825492f020a4c7"; NET = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
head = ro.call("eth_getBlockByNumber", ["latest", False])["result"]; hn = int(head["number"], 16); ht = int(head["timestamp"], 16)
out = []
for d in [0, 1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 75, 83]:
    b = hn - int(d * 86400 * 9.88)
    try:
        ts = int(ro.call("eth_getBlockByNumber", [hex(b), False])["result"]["timestamp"], 16); blk = hex(b)
        idx = int(ra.ec(WS, sel("wsToSNet(uint256)") + hex(10 ** 18)[2:].zfill(64), blk), 16)
        res = ra.ec(PAIR, "0x0902f1ac", blk); r0 = int(res[2:66], 16); r1 = int(res[66:130], 16)
        # token0/1 order: USDG(6) vs NET(9): USDG reserve is the one with larger raw/1e6 scale; decide by token0()
        t0 = ra.ec(PAIR, "0x0dfe1681", blk)
        usdg_first = t0[-40:].lower() == "5fc5360d0400a0fd4f2af552add042d716f1d168"
        U, N = (r0, r1) if usdg_first else (r1, r0)
        rec = dict(days_ago=d, block=b, ts=ts, index=idx / 1e9, pool_usdg=U / 1e6, pool_net=N / 1e9, net_spot=(U / 1e6) / (N / 1e9),
                   rfv=int(ra.ec(TR, "0x4dc8d6df", blk), 16) / 1e18, backing=int(ra.ec(TR, "0x1521843e", blk), 16) / 1e18,
                   net_supply=int(ra.ec(NET, sel("totalSupply()"), blk), 16) / 1e9, snet_circ=int(ra.ec(SNET, sel("circulatingSupply()"), blk), 16) / 1e9)
        ep = ra.ec(ST, sel("epoch()"), blk); rec["epoch_number"] = int(ep[66:130], 16); rec["distribute"] = int(ep[194:258], 16) / 1e9
        out.append(rec); print(json.dumps(rec), flush=True)
    except Exception as e:
        print("fail", d, repr(e)[:150], flush=True)
json.dump(out, open(D + "q4_chain_series.json", "w"), indent=1)
