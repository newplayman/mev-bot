#!/usr/bin/env python3
"""Recompute N015 from frozen Tron raw blocks and receipts; no network access."""
import gzip
import hashlib
import json
import os
from datetime import datetime
from collections import Counter, defaultdict

DATA = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TRON/20261010T204320Z-high-luna"
OPS = os.path.join(os.path.dirname(__file__), "../../ops/t2/nevm/N015/TRON")
SWAPS = {"d78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", "c42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"}
TRANSFER = "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
DUST = 1000

def addr(value):
    return (value or "").lower()[-40:]

def flows(logs):
    gross = defaultdict(lambda: defaultdict(lambda: {"out": 0, "in": 0}))
    for log in logs:
        topics = log.get("topics", [])
        if len(topics) < 3 or topics[0].lower() != TRANSFER:
            continue
        token = (log.get("address") or "").lower()
        source, target = addr(topics[1]), addr(topics[2])
        raw = log.get("data")
        try:
            amount = int(raw, 16) if raw else 0
        except (TypeError, ValueError):
            continue
        gross[token][source]["out"] += amount
        gross[token][target]["in"] += amount
    return gross

def classify(owner, logs, success, dust=DUST):
    """Gross out/in are distinct counters; net-positive A and owned dust are required."""
    fx = flows(logs)
    signer = addr(owner)
    swap_n = sum(1 for l in logs if l.get("topics", [""])[0].lower() in SWAPS)
    owned = {t: v.get(signer, {"out": 0, "in": 0}) for t, v in fx.items()}
    aset = [t for t, c in owned.items() if c["out"] > 0 and c["in"] > 0 and c["in"] - c["out"] > 0]
    if not success:
        return {"strict": False, "reason": "receipt_not_success", "swap_count": swap_n, "owned": owned}
    if swap_n < 2:
        return {"strict": False, "reason": "fewer_than_two_swap_events", "swap_count": swap_n, "owned": owned}
    if not signer or not aset:
        return {"strict": False, "reason": "no_signer_asset_with_gross_out_and_gross_in_and_positive_net", "swap_count": swap_n, "owned": owned}
    for asset in aset:
        intermediates = {t: c["in"] - c["out"] for t, c in owned.items() if t != asset}
        if any(delta < 0 or abs(delta) > dust for delta in intermediates.values()):
            continue
        return {"strict": True, "reason": "gross_out_in_positive_net_and_intermediates_within_dust", "swap_count": swap_n,
                "asset": asset, "asset_gross_out": owned[asset]["out"], "asset_gross_in": owned[asset]["in"],
                "asset_net": owned[asset]["in"] - owned[asset]["out"], "intermediate_net": intermediates, "owned": owned}
    return {"strict": False, "reason": "intermediate_negative_or_above_dust", "swap_count": swap_n, "owned": owned}

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    import glob
    manifest = json.load(open(os.path.join(DATA, "manifest.json")))
    blocks = sorted(glob.glob(os.path.join(DATA, "raw/blocks/*.json.gz")))
    receipts = sorted(glob.glob(os.path.join(DATA, "raw/receipts/*.json.gz")))
    rmap_by_block = {}
    for path in receipts:
        with gzip.open(path, "rt") as f:
            rows = json.load(f)
        rmap_by_block[os.path.basename(path).split("_")[1].split(".")[0]] = {r.get("id"): r for r in rows}
    totals = Counter()
    failed_fee = successful_fee = 0
    failed_energy = 0
    strict = []
    dex_samples = []
    signer_failures = Counter()
    for bp in blocks:
        with gzip.open(bp, "rt") as f:
            b = json.load(f)
        bn = str(b.get("block_header", {}).get("raw_data", {}).get("number", ""))
        rmap = rmap_by_block.get(bn, {})
        for tx in b.get("transactions", []):
            totals["transactions"] += 1
            contract = (tx.get("raw_data", {}).get("contract") or [{}])[0]
            val = contract.get("parameter", {}).get("value", {})
            owner, target = val.get("owner_address", ""), val.get("contract_address", "")
            rcpt = rmap.get(tx.get("txID"))
            if rcpt is None:
                totals["missing_receipt"] += 1
                continue
            result = rcpt.get("receipt", {}).get("result", (tx.get("ret") or [{}])[0].get("contractRet", "UNKNOWN"))
            ok = result == "SUCCESS"
            fee = int(rcpt.get("fee") or 0)
            energy = int(rcpt.get("receipt", {}).get("energy_usage_total") or 0)
            if ok:
                successful_fee += fee
            else:
                failed_fee += fee
                failed_energy += energy
                totals["failed"] += 1
                signer_failures[owner] += 1
            if contract.get("type") == "TriggerSmartContract":
                totals["trigger"] += 1
            logs = rcpt.get("log", [])
            nswap = sum(1 for l in logs if l.get("topics", [""])[0].lower() in SWAPS)
            if nswap:
                totals["swap_events"] += nswap
                totals["swap_transactions"] += 1
                if nswap >= 2:
                    totals["transactions_ge_2_swaps"] += 1
            if target:
                dex_samples.append((bn, tx, rcpt, owner, target, ok, nswap, bp))
            if ok and nswap >= 2:
                verdict = classify(owner, logs, ok)
                row = {"txid": tx.get("txID"), "block": int(bn), "owner": owner, "target": target,
                       "fee_sun": fee, "energy_usage": energy, "result": result, **verdict}
                if verdict["strict"]:
                    strict.append(row)
    n = len(strict)
    start_dt = datetime.fromisoformat(manifest["window_utc_start"].replace("Z", "+00:00"))
    end_dt = datetime.fromisoformat(manifest["window_utc_end"].replace("Z", "+00:00"))
    duration = int((end_dt - start_dt).total_seconds())
    entries = manifest.get("manifest_entries", [])
    elapsed = [float(e["elapsed_s"]) for e in entries if e.get("elapsed_s") is not None]
    response_shas = [e.get("sha256") for e in entries if e.get("sha256")]
    expansion = manifest["total_window_blocks"] / manifest["sample_count"]
    daily_formula = "sample_net_usd * (total_window_blocks/sample_blocks) * (86400/duration_seconds)"
    status = "CANDIDATES_FOUND" if n else "NO_CANDIDATE_OBSERVED_DEGENERATE"
    conclusion = (f"观测到{n}笔通过逐笔严格判据的样本候选；" if n else
                  f"样本内通过逐笔严格判据的候选为{n}笔，分母样本{totals['transactions']}笔、区块覆盖{manifest['sample_count']}/{manifest['total_window_blocks']}；该结果不代表总体为零。")
    failed_actors = [{"signer": a, "failed_transactions": c} for a, c in signer_failures.most_common(20)]
    res = {
      "task":"N015-TRON-v2", "status":status, "conclusion":conclusion,
      "scope":{"utc_start":manifest["window_utc_start"],"utc_end":manifest["window_utc_end"],"start_block":manifest["start_block"],"end_block":manifest["end_block"],"sample_blocks":len(blocks),"sample_denominator_blocks":manifest["total_window_blocks"],"coverage_fraction":len(blocks)/manifest["total_window_blocks"],"seed":manifest["seed"],"duration_seconds":duration,"uniform_step":manifest["sample_step"]},
      "counts":dict(totals),"strict_detector":{"criterion":"same signer and token gross_out>0 AND gross_in>0 AND net_inflow>0; >=2 actual Swap logs; every other signer-owned observed token net is nonnegative and <= dust base units","dust_base_units":DUST,"candidate_count":n,"status":"DEGENERATE" if n < 3 else "USABLE_SAMPLE_ONLY","candidates":strict},
      "accounting":{"successful_fee_sun":successful_fee,"failed_total_fee_sun":failed_fee,"failed_total_fee_trx":failed_fee/1e6,"failed_total_energy_usage":failed_energy,"same_actor_failed_fee_subset":"UNKNOWN; no proven link from failed transactions to a strict profitable actor candidate","same_actor_failed_transactions":failed_actors,"tips":"UNKNOWN; TRON-specific tip field/priority payment not established in cached receipt schema","native_TRX_and_resource_offsets":"UNKNOWN; receipt fields do not establish full signer native balance changes or energy/bandwidth replacement cost","realized_usd_profit":"UNKNOWN; cached spot price timestamp is outside transaction window and token-unit/decimal pricing is not proven per candidate","unpriced_candidate_count":n,"daily_usd":"UNKNOWN unless each sample candidate has priced net USD","daily_formula":daily_formula,"expansion_factor":expansion,"coverage_ratio":"UNKNOWN; numerator and total execution cost incomplete"},
      "facility_costs":{"unauthenticated_data_endpoint_cost_usd":0,"total_execution_cost":"UNKNOWN; bandwidth/energy acquisition and resource offsets are not fully priced","commercial_quote":"UNKNOWN; no source evidence retained for current public quote"},
      "failed_ledger_scope":"All sampled failed transactions, not an arbitrage-actor cost subset","sources":{"TronGrid":"https://api.trongrid.io/wallet/getblockbynum","TronGrid_receipts":"https://api.trongrid.io/wallet/gettransactioninfobyblocknum","TronScan":"https://tronscan.org/","TRX_spot_cache":"https://data-api.binance.vision/api/v3/ticker/price?symbol=TRXUSDT","Tron_DEX_volume_proxy":"https://api.llama.fi/overview/dexs/tron"},
      "request_evidence":{"acquisition_utc":"UNKNOWN; frozen manifest has no per-request timestamp","request_method":"JSON POST (collector request construction)","block_endpoint":"https://api.trongrid.io/wallet/getblockbynum","receipt_endpoint":"https://api.trongrid.io/wallet/gettransactioninfobyblocknum","http_status_counts":dict(Counter(str(e.get("status","UNKNOWN")) for e in entries)),"request_count":len(entries),"elapsed_seconds":{"min":min(elapsed) if elapsed else None,"max":max(elapsed) if elapsed else None,"mean":round(sum(elapsed)/len(elapsed),4) if elapsed else None},"raw_response_sha256_count":len(response_shas),"response_sha256_values_in_manifest":True,"manifest_path":os.path.join(DATA,"manifest.json")},
      "artifacts":{"data_dir":DATA,"manifest_sha256":sha(os.path.join(DATA,"manifest.json")),"price_cache_sha256":sha(os.path.join(DATA,"price_cache.json")),"block_files":len(blocks),"receipt_files":len(receipts)},
      "exclusion_samples":[]}
    # Select real cached samples by computed type, preserving independent assertions.
    for typ, pred in (("multi_swap_non_strict", lambda x:x[6]>=2 and not classify(x[3],x[2].get("log",[]),x[5])["strict"]), ("single_swap",lambda x:x[6]==1), ("failed_contract",lambda x:not x[5] and x[4])):
        picked = next((x for x in dex_samples if pred(x)), None)
        if picked:
            bn, tx, rcpt, owner, target, ok, ns, bp = picked
            rp = os.path.join(DATA,"raw/receipts",f"receipts_{bn}.json.gz")
            verdict = classify(owner, rcpt.get("log",[]),ok)
            fx = flows(rcpt.get("log",[]))
            own = addr(owner)
            owner_flows = {t:{"gross_out":c.get(own,{}).get("out",0),"gross_in":c.get(own,{}).get("in",0),"net":c.get(own,{}).get("in",0)-c.get(own,{}).get("out",0)} for t,c in fx.items() if c.get(own,{}).get("in",0) or c.get(own,{}).get("out",0)}
            res["exclusion_samples"].append({"type":typ,"txid":tx.get("txID"),"block":int(bn),"browser_url":f"https://tronscan.org/#/transaction/{tx.get('txID')}","owner":owner,"target":target,"result":rcpt.get("receipt",{}).get("result","UNKNOWN"),"swap_events":ns,"fee_sun":int(rcpt.get("fee") or 0),"energy_usage":rcpt.get("receipt",{}).get("energy_usage_total"),"owner_token_flows":owner_flows,"criterion_result":verdict,"raw_block_file":os.path.relpath(bp,DATA),"raw_block_sha256":sha(bp),"raw_receipt_file":os.path.relpath(rp,DATA),"raw_receipt_sha256":sha(rp)})
    os.makedirs(OPS,exist_ok=True)
    with open(os.path.join(OPS,"RESULT.json"),"w") as f: json.dump(res,f,ensure_ascii=False,indent=2)
    row={"chain":"TRON","status":status,"sample_candidate_count":n,"sample_scope":res["scope"],"sampled_strict_net_usd":"UNKNOWN","reachable_daily_profit_usd":"UNKNOWN","same_actor_fee_coverage":"UNKNOWN","total_execution_cost":"UNKNOWN","recommended_classification":"WAIT_T1_RULING","degradation":"DEGENERATE" if n<3 else "NONE","source_urls":res["sources"],"result_path":"ops/t2/nevm/N015/TRON/RESULT.json"}
    with open(os.path.join(OPS,"PROPOSED_ROW.json"),"w") as f: json.dump(row,f,ensure_ascii=False,indent=2)
    print(f"raw_blocks={len(blocks)} raw_receipts={len(receipts)} txs={totals['transactions']} missing_receipts={totals['missing_receipt']}")
    print(f"failed={totals['failed']} failed_fee_sun={failed_fee} failed_energy={failed_energy} swap_events={totals['swap_events']} ge2swap_txs={totals['transactions_ge_2_swaps']}")
    print(f"strict_candidates={n} strict_status={status} coverage={len(blocks)}/{manifest['total_window_blocks']} ({len(blocks)/manifest['total_window_blocks']:.6f})")
    print(f"exclusion_samples={len(res['exclusion_samples'])} manifest_sha256={res['artifacts']['manifest_sha256']}")

if __name__ == "__main__": main()
