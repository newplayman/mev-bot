#!/usr/bin/env python3
"""Offline G024D reconciliation from preserved ledgers and raw response bodies."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from tools.onchain_research.gen_g024d_collector import candidate_to_targets, same_to_failure_accounting


def read_json(path: Path):
    return json.loads(path.read_bytes())


def reconcile_chain(root: Path, chain: str):
    ledger=root/"ledger"/f"{chain}.jsonl"
    rows=[json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
    candidates_path=root/chain/"transactions.jsonl"
    candidates=[]
    if candidates_path.exists():
        for line in candidates_path.read_text().splitlines():
            if line.strip():
                tx=json.loads(line).get("tx")
                if isinstance(tx,dict): candidates.append(tx)
    targets=candidate_to_targets(candidates)

    receipt_map={}
    full_blocks=[]
    manifest_path=root/chain/"manifest.json"
    sampled_numbers=set(read_json(manifest_path).get("fee_sampling",{}).get("sampled_block_numbers",[])) if manifest_path.exists() else set()
    fullblock_refs=[]
    for row in rows:
        if row.get("state") not in ("complete","error") or not row.get("raw_path"): continue
        path=root/row["raw_path"]
        try: body=read_json(path)
        except (OSError,ValueError): continue
        method=row.get("method")
        result=body.get("result") if isinstance(body,dict) else None
        reqno=int(str(row.get("request_id","")).split("-")[-1] or 0)
        known_twenty_fullblocks=int(result.get("number","0x0"),16) in sampled_numbers if isinstance(result,dict) else False
        if method=="eth_getBlockByNumber" and isinstance(result,dict) and isinstance(result.get("transactions"),list) and (any(isinstance(x,dict) for x in result["transactions"]) or known_twenty_fullblocks):
            full_blocks.extend(x for x in result["transactions"] if isinstance(x,dict))
            fullblock_refs.append({"request_id":row.get("request_id"),"raw_path":row["raw_path"],"raw_sha256":row.get("raw_sha256"),"block_number":result.get("number"),"transaction_count":len(result["transactions"])})
        elif method=="eth_getTransactionReceipt" and isinstance(result,dict) and result.get("transactionHash"):
            receipt_map[result["transactionHash"].lower()]=result

    accounting=same_to_failure_accounting(full_blocks,receipt_map,targets)
    candidate_counts=Counter((x.get("to") or "").lower() for x in candidates if x.get("to"))
    all_full_counts=Counter((x.get("to") or "").lower() for x in full_blocks if x.get("to"))
    raw_refs=[]
    for row in rows:
        if row.get("raw_path"):
            p=root/row["raw_path"]
            actual=hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
            raw_refs.append({"request_id":row.get("request_id"),"raw_path":row["raw_path"],"expected_sha256":row.get("raw_sha256"),"actual_sha256":actual,"sha_match":actual==row.get("raw_sha256")})
    return {
        "chain":chain,
        "candidate_transaction_count":len(candidates),
        "candidate_to_counts_for_selected_targets":{x:candidate_counts[x] for x in targets},
        "sampled_full_block_count":len(fullblock_refs),
        "sampled_full_block_transaction_count":len(full_blocks),
        "fullblock_top_to_diagnostic_only":all_full_counts.most_common(3),
        "fullblock_references":fullblock_refs,
        "same_to_failure_accounting":accounting,
        "receipt_raw_hash_join_count":len(receipt_map),
        "raw_response_count":len(raw_refs),
        "raw_response_sha_match_count":sum(x["sha_match"] for x in raw_refs),
        "raw_response_sha_mismatch_count":sum(not x["sha_match"] for x in raw_refs),
        "raw_responses":raw_refs,
        "unknowns":{"route":"UNKNOWN","net_profit":"UNKNOWN","native_currency":"UNKNOWN","l1_fee":"UNKNOWN","infrastructure_fee":"UNKNOWN","bot_identity":"UNKNOWN","candidate_completeness":"UNKNOWN","full_window_failure_count":"UNKNOWN"},
    }


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir",required=True)
    p.add_argument("--output-dir",required=True)
    a=p.parse_args()
    root=Path(a.data_dir); out=Path(a.output_dir); out.mkdir(parents=True,exist_ok=True)
    result={"source_evidence":str(root),"network_requests":0,"chains":{}}
    for chain in ("sonic","celo","hyperevm"):
        if (root/"ledger"/f"{chain}.jsonl").exists(): result["chains"][chain]=reconcile_chain(root,chain)
    ledger_events=[]
    for chain in ("sonic","celo","hyperevm"):
        lp=root/"ledger"/f"{chain}.jsonl"
        if lp.exists(): ledger_events.extend(json.loads(x) for x in lp.read_text().splitlines() if x.strip())
    dispatched=[x for x in ledger_events if x.get("state")=="dispatched"]
    no_body=[{"request_id":x.get("request_id"),"error":next((y.get("error") for y in ledger_events if y.get("request_id")==x.get("request_id") and y.get("state")!="dispatched"),None)} for x in dispatched if not next((y.get("raw_path") for y in ledger_events if y.get("request_id")==x.get("request_id") and y.get("state")!="dispatched"),None)]
    result["evidence_inventory"]={"ledger_pre_post_events":len(ledger_events),"dispatched_requests":len(dispatched),"response_bodies":sum(v["raw_response_count"] for v in result["chains"].values()),"response_sha_matches":sum(v["raw_response_sha_match_count"] for v in result["chains"].values()),"response_sha_mismatches":sum(v["raw_response_sha_mismatch_count"] for v in result["chains"].values()),"no_body_errors":no_body,"sonic_window_seconds":3599,"hyperevm_window_seconds":3600,"hyperevm_window_coverage":"anchor only; getLogs failed/rate limit halted; no log coverage","celo":"UNKNOWN; chainId request ended SSL EOF with no body"}
    dest=out/"reconciliation.json"; dest.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    sample=next((x for v in result["chains"].values() for x in v["same_to_failure_accounting"]["transactions"]),None)
    print(json.dumps({"output":str(dest),"network_requests":0,"evidence_inventory":result["evidence_inventory"],"summary":{c:{"candidate_targets":v["same_to_failure_accounting"]["candidate_target_addresses"],"same_to_denominator":v["same_to_failure_accounting"]["matched_transaction_denominator"],"known_status":v["same_to_failure_accounting"]["known_status_count"],"unknown_status":v["same_to_failure_accounting"]["unknown_or_missing_status_count"],"known_failures_in_scope":v["same_to_failure_accounting"]["known_failure_count"],"full_window_failures":"UNKNOWN","raw_sha":f"{v['raw_response_sha_match_count']}/{v['raw_response_count']}"} for c,v in result["chains"].items()},"sample_match":sample},ensure_ascii=False))


if __name__=="__main__": main()
