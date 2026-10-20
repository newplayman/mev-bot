import json, glob
for f in sorted(glob.glob("raw_rpc_samples_mw/*.json")):
    d = json.load(open(f)); r = d["row"]
    print("="*100); print(f, "| class", r["trigger_class"], "| L", r["block_number"], "| window", r["window_blocks"], "| tx_index", r["tx_index"])
    vals = {}
    for x in d["raw"]:
        resp = x.get("response", {}); res = resp.get("result")
        name = x["name"]
        if isinstance(res, str) and name.startswith("eth_call(getAccountLiquidity"):
            sf = int(res[2+128:2+192], 16); err = int(res[2:66], 16); lq = int(res[2+64:2+128], 16)
            print(f"  [{x['endpoint']}] {name}: raw={res[:10]}...{res[-24:]} -> err={err} liquidity={lq/1e18:.4f} shortfall={sf/1e18:.4f} (USD)")
        elif isinstance(res, str) and "oracle.getUnderlyingPrice" in name:
            vals[name] = int(res, 16); print(f"  [{x['endpoint']}] {name}: raw={res} -> {int(res,16)}")
        elif isinstance(res, str) and "exchangeRateStored" in name:
            vals["ex"] = int(res, 16); print(f"  [{x['endpoint']}] {name}: raw={res} -> {int(res,16)}")
        elif name == "eth_getTransactionReceipt":
            n = len(res["logs"]); print(f"  [{x['endpoint']}] receipt: status={res['status']} gasUsed={int(res['gasUsed'],16)} effGasPrice={int(res['effectiveGasPrice'],16)} l1Fee={int(res.get('l1Fee','0x0'),16)} to={res['to']} nLogs={n}; txIndex={int(res['transactionIndex'],16)}")
            LB = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"
            ps = [l for l in res["logs"] if l["topics"][0] in ("0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f","0x8d530b9ddc4b318d28fdd4c3a21fcfecece54c1a72a824f262985b99afef009b")]
            print(f"      price-update logs inside this tx: {len(ps)}; LiquidateBorrow logs: {sum(1 for l in res['logs'] if l['topics'][0]==LB)}")
            vals["gas"] = (int(res['gasUsed'],16)*int(res['effectiveGasPrice'],16)+int(res.get('l1Fee','0x0'),16))/1e18
        elif x["method"] == "eth_getLogs":
            logs = res; print(f"  [{x['endpoint']}] {name}: {len(logs)} log(s); txIndex list={[int(l['transactionIndex'],16) for l in logs]}; emitters={[l['address'][:10] for l in logs]}")
        elif x["method"] == "eth_getTransactionByHash":
            print(f"  [{x['endpoint']}] push tx: to={res['to']} selector={res['input'][:10]} txIndex={int(res['transactionIndex'],16)} block={int(res['blockNumber'],16)}")
        elif "revert" in x:
            print("  REVERT", name, x["revert"][:80])
    pB = [v for k, v in vals.items() if "debt" in k]; pC = [v for k, v in vals.items() if "collateral" in k]
    if "ex" in vals and pB and pC and "oracle.getUnderlyingPrice(debt))@L" in " ".join(vals) or True:
        kb = [k for k in vals if "(debt))@L" in k and "@L-1" not in k]; kc = [k for k in vals if "(collateral))@L" in k and "@L-1" not in k]
        if kb and kc and "ex" in vals:
            repay = r["debt_to_cover"] * vals[kb[0]] / 1e36
            seized = r["collateral_amount"] * vals["ex"] / 1e18 * vals[kc[0]] / 1e36
            print(f"  复算: repay_usd={repay:.4f} (row {r['repay_usd']}), seized_usd={seized:.4f} (row {r['seized_usd']}), ratio={seized/repay:.4f}, gross={seized-repay:.4f} (row {r['gross_bonus_usd']})")
    print(f"  row: net_est={r['net_est_usd']} gas_usd={r['gas_usd']} net_liq={r['net_liq_usd']} reason={r['trigger_reason'][:140]}")
