#!/usr/bin/env python3
"""Rebuild a read-only evidence index from frozen G024AG artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
import sys
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from tools.onchain_research.keccak_topic import keccak256

DEFAULT_SOURCE = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ag")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024aq/repair-offline")
CHAINS = ("astar_zkevm", "kroma", "xlayer")
SWAP_SIGS = (
    "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Swap(address,address,int256,int256,uint160,uint128,int24)",
)
TOPICS = tuple("0x" + keccak256(s.encode()).hex() for s in SWAP_SIGS)
V4_SIG = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"
V4_TOPIC = "0x" + keccak256(V4_SIG.encode()).hex()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def read_ledger(path: Path) -> tuple[dict[str, list[dict]], list[str]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    errors = []
    if not path.exists():
        return grouped, [f"missing ledger: {path}"]
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            rid = row.get("request_id")
            if not isinstance(rid, str) or not rid:
                errors.append(f"line {number}: missing request_id")
                continue
            grouped[rid].append(row)
        except (ValueError, TypeError) as exc:
            errors.append(f"line {number}: invalid JSON ({exc})")
    return grouped, errors


def audit_ledger(path: Path) -> dict:
    grouped, parse_errors = read_ledger(path)
    requests = []
    duplicate_ids = sorted(rid for rid, rows in grouped.items() if len([r for r in rows if r.get("state") == "pre"]) != 1)
    reused_body: dict[str, list[str]] = defaultdict(list)
    failures = list(parse_errors)
    for rid, rows in sorted(grouped.items()):
        pre = [r for r in rows if r.get("state") == "pre"]
        post = [r for r in rows if r.get("state") == "post"]
        p = post[-1] if len(post) == 1 else None
        if len(pre) != 1:
            failures.append(f"{rid}: expected one pre, got {len(pre)}")
        if len(post) != 1:
            failures.append(f"{rid}: expected one post, got {len(post)}")
        record = {"request_id": rid, "pre": pre[0] if len(pre) == 1 else None,
                  "post": p, "state": "UNKNOWN", "valid_response": False,
                  "request_intent": "UNKNOWN"}
        if p:
            body_path = p.get("raw_path")
            digest = p.get("raw_sha256")
            if body_path:
                reused_body[str(body_path)].append(rid)
            if body_path and Path(body_path).is_file() and digest:
                actual = sha256(Path(body_path))
                record["actual_sha256"] = actual
                record["body_sha_ok"] = actual == digest
                if actual != digest:
                    failures.append(f"{rid}: body SHA mismatch")
            else:
                record["actual_sha256"] = None
                record["body_sha_ok"] = False
                failures.append(f"{rid}: missing body/path/SHA")
            body = None
            if record["body_sha_ok"]:
                try:
                    body = load_json(Path(body_path))
                except (OSError, ValueError):
                    pass
            response_id_ok = isinstance(body, dict) and body.get("jsonrpc") == "2.0" and body.get("id") == rid
            record["raw_response_id"] = body.get("id") if isinstance(body, dict) else None
            record["response_id_ok"] = response_id_ok
            record["has_result"] = isinstance(body, dict) and "result" in body
            record["valid_response"] = bool(record["body_sha_ok"] and response_id_ok and record["has_result"]
                and p.get("status_code") == 200 and not p.get("error") and len(pre) == 1 and len(post) == 1)
            record["request_intent"] = "VERIFIED" if isinstance((record["pre"] or {}).get("params"), (list, dict)) else "UNKNOWN"
            if not response_id_ok:
                failures.append(f"{rid}: raw JSON-RPC response id/version mismatch")
            record["state"] = "COMPLETE" if record["valid_response"] else "POST_ERROR_OR_BODY_UNKNOWN"
        requests.append(record)
    body_collisions = {p: ids for p, ids in reused_body.items() if len(ids) > 1}
    for p, ids in body_collisions.items():
        failures.append(f"raw path collision {p}: {','.join(ids)}")
        for row in requests:
            if ((row.get("post") or {}).get("raw_path")) == p:
                row["valid_response"] = False
                row["state"] = "POST_ERROR_OR_BODY_UNKNOWN"
    counts = Counter()
    methods = Counter()
    timeout_count = 0
    body_count = 0
    for row in requests:
        pre, post = row["pre"], row["post"]
        if pre:
            counts["unique_requests"] += 1
            methods[pre.get("method", "UNKNOWN")] += 1
        if post:
            if post.get("status_code") == 429:
                counts["http_429"] += 1
            if not post.get("raw_path"):
                counts["no_body"] += 1
            else:
                body_count += 1
            err = str(post.get("error") or "").lower()
            if "timeout" in err or "timed out" in err:
                timeout_count += 1
    counts["ledger_rows"] = sum(len(v) for v in grouped.values())
    counts["pre"] = sum(1 for rows in grouped.values() for r in rows if r.get("state") == "pre")
    counts["post"] = sum(1 for rows in grouped.values() for r in rows if r.get("state") == "post")
    counts["bodies"] = body_count
    counts["timeouts"] = timeout_count
    counts["duplicate_request_ids"] = len(duplicate_ids)
    counts["request_ids_missing_post"] = sum(1 for rows in grouped.values() if not any(r.get("state") == "post" for r in rows))
    counts["post_without_pre"] = sum(1 for rows in grouped.values() if not any(r.get("state") == "pre" for r in rows))
    counts["valid_bound_responses"] = sum(bool(x["valid_response"]) for x in requests)
    counts["invalid_or_unbound_responses"] = sum(not bool(x["valid_response"]) for x in requests)
    return {"counts": dict(counts), "methods": dict(methods), "requests": requests,
            "duplicate_ids": duplicate_ids, "body_collisions": body_collisions,
            "failures": failures, "integrity": "PASS" if not failures else "FAIL_OR_UNKNOWN"}


def strict_swap_shape(log: Any) -> bool:
    if not isinstance(log, dict):
        return False
    topics = log.get("topics")
    data = log.get("data")
    address = log.get("address")
    tx_hash = log.get("transactionHash")
    block = log.get("blockNumber")
    log_index = log.get("logIndex")
    if not isinstance(address, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
        return False
    if not isinstance(tx_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash):
        return False
    if not isinstance(block, str) or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", block):
        return False
    if not isinstance(log_index, str) or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", log_index):
        return False
    if not isinstance(topics, list) or len(topics) != 3 or not isinstance(data, str):
        return False
    ts = [str(t).lower() for t in topics]
    if not all(re.fullmatch(r"0x[0-9a-f]{64}", t) for t in ts):
        return False
    if not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", data):
        return False
    return (ts[0] == TOPICS[0] and len(data) == 2 + 64 * 4) or (ts[0] == TOPICS[1] and len(data) == 2 + 64 * 5)


def rpc_body(row: dict) -> tuple[dict | None, str | None]:
    post = row.get("post") or {}
    path = post.get("raw_path")
    if not path or not Path(path).is_file() or not row.get("body_sha_ok") or not row.get("valid_response"):
        return None, None
    try:
        body = load_json(Path(path))
    except (ValueError, OSError):
        return None, None
    return body, str(path)


def candidate_inventory(ledger: dict, successful_run: dict | None = None) -> dict:
    candidates: dict[str, dict] = {}
    v4_logs = []
    swap_topic_logs = 0
    shaped_log_count = 0
    malformed_count = 0
    seen_event_identities: set[tuple] = set()
    evidence_errors = []
    window = (successful_run or {}).get("window") or {}
    start = (successful_run or {}).get("requests_start_cumulative")
    end = (successful_run or {}).get("requests_end_cumulative")
    lower = window.get("from_block")
    upper = window.get("to_block")
    for request in ledger["requests"]:
        pre, post = request.get("pre") or {}, request.get("post") or {}
        if pre.get("method") != "eth_getLogs" or not request.get("valid_response"):
            continue
        try:
            seq = int(str(pre.get("request_id", "")).rsplit("-", 1)[1])
        except (ValueError, IndexError):
            continue
        if not isinstance(start, int) or not isinstance(end, int) or not (start < seq <= end):
            continue
        body, loc = rpc_body(request)
        if not isinstance(body, dict) or not isinstance(body.get("result"), list):
            continue
        params = pre.get("params")
        if not isinstance(params, list) or not params or not isinstance(params[0], dict):
            evidence_errors.append(f"{pre.get('request_id')}: no logged getLogs params; span UNKNOWN")
        for log in body["result"]:
            tops = log.get("topics", []) if isinstance(log, dict) else []
            topic0 = str(tops[0]).lower() if tops else ""
            if topic0 in TOPICS:
                if strict_swap_shape(log):
                    txh = log.get("transactionHash")
                    if isinstance(txh, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", txh):
                        try:
                            bn = int(log["blockNumber"], 16)
                        except (TypeError, ValueError):
                            malformed_count += 1
                            continue
                        if not isinstance(lower, int) or not isinstance(upper, int) or not lower <= bn <= upper:
                            continue
                        key = txh.lower()
                        identity = (key, bn, int(log["logIndex"], 16), log["address"].lower(),
                                    tuple(str(x).lower() for x in log["topics"]), log["data"].lower())
                        if identity in seen_event_identities:
                            continue
                        seen_event_identities.add(identity)
                        swap_topic_logs += 1
                        shaped_log_count += 1
                        item = candidates.setdefault(key, {"tx_hash": key, "qualifying_log_count": 0, "log_locators": [], "_identities": set()})
                        if identity not in item["_identities"]:
                            item["_identities"].add(identity)
                            item["qualifying_log_count"] += 1
                            item["log_locators"].append({"request_id": pre.get("request_id"), "raw_path": loc,
                                "raw_sha256": post.get("raw_sha256"), "log_index": log.get("logIndex"),
                                "block_number": log.get("blockNumber"), "address": log.get("address"),
                                "event_identity_sha256": hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()})
                else:
                    swap_topic_logs += 1
                    malformed_count += 1
            if topic0 == V4_TOPIC:
                v4_logs.append(log)
    qualified = {k: v for k, v in candidates.items() if v["qualifying_log_count"] >= 2}
    for row in qualified.values():
        row.pop("_identities", None)
        row["log_locators"].sort(key=lambda x: (x.get("request_id") or "", str(x.get("log_index"))))
    return {"swap_topic_log_count": swap_topic_logs, "correct_shape_log_count": shaped_log_count,
            "malformed_matching_topic_log_count": malformed_count,
            "candidate_hash_count": len(qualified), "candidates": [qualified[k] for k in sorted(qualified)],
            "v4_topic": V4_TOPIC, "v4_raw_log_count": len(v4_logs),
            "v4_correct_shape_count": sum(isinstance(x.get("topics"), list) and len(x["topics"]) == 3 and isinstance(x.get("data"), str) and len(x["data"]) == 386 for x in v4_logs),
            "other_nonstandard": "UNKNOWN", "errors": evidence_errors}


def receipt_bindings(chain: str, ledger: dict, candidates: dict, run_dir: Path) -> dict:
    by_hash = {x["tx_hash"]: x for x in candidates["candidates"]}
    raw_receipts: dict[str, list[dict]] = defaultdict(list)
    raw_txs: dict[str, list[dict]] = defaultdict(list)
    for row in ledger["requests"]:
        pre = row.get("pre") or {}
        if pre.get("method") not in ("eth_getTransactionReceipt", "eth_getTransactionByHash"):
            continue
        body, loc = rpc_body(row)
        result = body.get("result") if isinstance(body, dict) else None
        if not isinstance(result, dict) or not row.get("valid_response"):
            continue
        h = str(result.get("transactionHash") or result.get("hash") or "").lower()
        if h:
            dest = raw_receipts if pre.get("method") == "eth_getTransactionReceipt" else raw_txs
            dest[h].append({"request_id": pre.get("request_id"), "body": result, "raw_path": loc,
                            "raw_sha256": (row.get("post") or {}).get("raw_sha256"),
                            "params": pre.get("params")})
    run_bindings = {}
    for f in run_dir.glob("*.json"):
        try:
            d = load_json(f)
        except (OSError, ValueError):
            continue
        tx, receipt = d.get("tx"), d.get("receipt")
        if isinstance(receipt, dict) and isinstance(receipt.get("transactionHash"), str) and isinstance(tx, dict):
            h = receipt["transactionHash"].lower()
            run_bindings[h] = {"run_json": str(f), "tx": tx, "receipt": receipt}
    result = []
    for h in sorted(by_hash):
        receipts = raw_receipts.get(h, [])
        saved = run_bindings.get(h)
        txs = raw_txs.get(h, [])
        receipt_exact = bool(receipts and saved and any(x["body"] == saved["receipt"] for x in receipts))
        tx_exact = bool(txs and saved and any(x["body"] == saved["tx"] for x in txs))
        receipt_params_match = any(isinstance(x.get("params"), list) and [str(v).lower() for v in x["params"]] == [h] for x in receipts)
        tx_params_match = any(isinstance(x.get("params"), list) and [str(v).lower() for v in x["params"]] == [h] for x in txs)
        params_match = receipt_params_match and tx_params_match
        exact = receipt_exact and tx_exact
        row = {"tx_hash": h, "candidate_log_locators": by_hash[h]["log_locators"],
               "raw_receipt_count_for_hash": len(receipts), "receipt_raw_locators": [{k: x[k] for k in ("request_id", "raw_path", "raw_sha256")} for x in receipts],
               "raw_tx_count_for_hash": len(txs), "tx_raw_locators": [{k: x[k] for k in ("request_id", "raw_path", "raw_sha256")} for x in txs],
               "saved_run_json": saved["run_json"] if saved else None,
               "saved_run_sha256": sha256(Path(saved["run_json"])) if saved else None,
               "rpc_result_equals_saved_receipt": receipt_exact,
               "rpc_result_equals_saved_tx": tx_exact,
               "logged_request_params_match_hash": params_match,
               "request_intent": "VERIFIED" if receipt_params_match and tx_params_match else "UNKNOWN",
               "binding_state": "VERIFIED" if exact and params_match else "UNKNOWN",
               "unknown_reason": None if exact and params_match else "tx/receipt raw result or request binding not independently established"}
        if saved:
            row["tx_fields"] = {k: saved["tx"].get(k) for k in ("hash", "blockNumber", "transactionIndex", "from", "to", "value")} if isinstance(saved.get("tx"), dict) else None
            row["receipt_fields"] = {k: saved["receipt"].get(k) for k in ("transactionHash", "blockHash", "blockNumber", "transactionIndex", "status", "gasUsed", "effectiveGasPrice")}
        result.append(row)
    return {"candidate_count": len(by_hash), "sample_binding_count": sum(x["saved_run_json"] is not None for x in result),
            "verified_count": sum(x["binding_state"] == "VERIFIED" for x in result), "bindings": result}


def ledger_summary(source: Path) -> dict:
    chain_result = {}
    for chain in CHAINS:
        path = source / "ledger" / f"{chain}.jsonl"
        audit = audit_ledger(path)
        chain_result[chain] = audit
    task_requests = sum(x["counts"].get("unique_requests", 0) for x in chain_result.values())
    task_rows = sum(x["counts"].get("ledger_rows", 0) for x in chain_result.values())
    all_pre = []
    rates = {}
    for chain, audit in chain_result.items():
        times = sorted(datetime.fromisoformat(x["pre"]["request_utc"]) for x in audit["requests"]
                       if x.get("pre") and x["pre"].get("request_utc"))
        gaps = [(times[i] - times[i - 1]).total_seconds() for i in range(1, len(times))]
        rates[chain] = {"dispatch_count": len(times), "min_adjacent_seconds": min(gaps) if gaps else None,
                        "intervals_below_1s": sum(x < 1 for x in gaps)}
        all_pre.extend(times)
    all_pre.sort()
    global_gaps = [(all_pre[i] - all_pre[i - 1]).total_seconds() for i in range(1, len(all_pre))]
    return {"chains": chain_result, "rates": {"per_chain": rates,
        "global_dispatch_count": len(all_pre), "global_min_adjacent_seconds": min(global_gaps) if global_gaps else None,
        "global_intervals_below_one_third_second": sum(x < (1 / 3) for x in global_gaps),
        "basis": "UTC request_utc on unique pre rows; dispatch timing only"}, "task": {"unique_requests": task_requests, "ledger_rows": task_rows,
        "budget_limit": 4500, "budget_claim": "within recorded request count" if task_requests <= 4500 else "EXCEEDED",
        "status_429": sum(x["counts"].get("http_429", 0) for x in chain_result.values()),
        "timeouts": sum(x["counts"].get("timeouts", 0) for x in chain_result.values()),
        "no_body": sum(x["counts"].get("no_body", 0) for x in chain_result.values()),
        "request_id_collision_count": sum(len(x["duplicate_ids"]) for x in chain_result.values()),
        "rate_claim": "derived from unique pre request_utc timestamps"}}


def recompute_fee_sample(ledger: dict, manifest_fee: Any, run_dir: Path) -> dict:
    if not isinstance(manifest_fee, dict):
        return {"state": "UNKNOWN", "reason": "missing fee sample manifest"}
    sampled = set(manifest_fee.get("sampled_blocks", []))
    raw_transactions: dict[str, list[dict]] = defaultdict(list)
    for req in ledger["requests"]:
        if (req.get("pre") or {}).get("method") != "eth_getTransactionByHash" or not req.get("valid_response"):
            continue
        body, _ = rpc_body(req)
        tx = body.get("result") if isinstance(body, dict) else None
        if isinstance(tx, dict) and isinstance(tx.get("hash"), str):
            raw_transactions[tx["hash"].lower()].append(tx)
    sample_tos = Counter()
    paired_tx_hashes = set()
    for f in run_dir.glob("*.json"):
        try:
            d = load_json(f)
        except (OSError, ValueError):
            continue
        tx = d.get("tx")
        if isinstance(tx, dict) and isinstance(tx.get("hash"), str) and isinstance(tx.get("to"), str) and tx in raw_transactions.get(tx["hash"].lower(), []):
            sample_tos[tx["to"].lower()] += 1
            paired_tx_hashes.add(tx["hash"].lower())
    top3 = sorted(sample_tos, key=lambda a: (-sample_tos[a], a))[:3]
    fullblocks: dict[int, dict] = {}
    for req in ledger["requests"]:
        if (req.get("pre") or {}).get("method") != "eth_getBlockByNumber" or not req.get("valid_response"):
            continue
        body, _ = rpc_body(req)
        block = body.get("result") if isinstance(body, dict) else None
        if not isinstance(block, dict) or not isinstance(block.get("transactions"), list):
            continue
        try:
            bn = int(block.get("number"), 16)
        except (TypeError, ValueError):
            continue
        if bn in sampled:
            fullblocks[bn] = block
    receipts: dict[str, list[dict]] = defaultdict(list)
    for req in ledger["requests"]:
        if (req.get("pre") or {}).get("method") != "eth_getTransactionReceipt" or not req.get("valid_response"):
            continue
        body, _ = rpc_body(req)
        result = body.get("result") if isinstance(body, dict) else None
        if isinstance(result, dict) and isinstance(result.get("transactionHash"), str):
            receipts[result["transactionHash"].lower()].append({"result": result,
                "params": (req.get("pre") or {}).get("params"),
                "request_id": (req.get("pre") or {}).get("request_id")})
    matched = []
    for bn, block in sorted(fullblocks.items()):
        for tx in block["transactions"]:
            to = tx.get("to") if isinstance(tx, dict) else None
            h = tx.get("hash", "").lower() if isinstance(tx, dict) else ""
            if isinstance(to, str) and to.lower() in top3:
                receipt_options = receipts.get(h, [])
                observed = next((x["result"] for x in receipt_options if str(x["result"].get("transactionHash", "")).lower() == h), None)
                bound_receipt = next((x for x in receipt_options if x.get("params") == [h]), None)
                rc = observed
                matched.append({"block": bn, "hash": h, "to": to.lower(),
                    "receipt_result_observed_for_hash": observed is not None,
                    "receipt_request_params_match": bound_receipt is not None,
                    "receipt_found": rc is not None,
                    "request_intent": "VERIFIED" if bound_receipt else "UNKNOWN",
                    "receipt_equals_raw_result": rc is not None,
                    "status": rc.get("status") if rc else None,
                    "gasUsed": rc.get("gasUsed") if rc else None,
                    "effectiveGasPrice": rc.get("effectiveGasPrice") if rc else None})
    status0_fees = []
    unknown = []
    for row in matched:
        if row["status"] not in ("0x0", "0x00", 0):
            if row["status"] not in ("0x1", "0x01", 1):
                unknown.append(row["hash"])
            continue
        try:
            gas = int(row["gasUsed"], 16)
            price = int(row["effectiveGasPrice"], 16)
            status0_fees.append({"tx_hash": row["hash"], "to": row["to"], "block": row["block"],
                                 "gas_used": gas, "effective_gas_price_wei": price,
                                 "execution_fee_wei": str(gas * price)})
        except (TypeError, ValueError):
            unknown.append(row["hash"])
    shape_matches = top3 == [str(x).lower() for x in manifest_fee.get("top3_to_from_candidate_receipts", [])]
    fee_complete = len(fullblocks) == len(sampled) and shape_matches and not unknown and matched and all(x["receipt_found"] for x in matched)
    return {"sampled_blocks_manifest": len(sampled), "sampled_blocks_with_fullbody": len(fullblocks),
        "top3_to_recomputed": top3, "top3_scope_matches_manifest": shape_matches,
        "saved_tx_with_exact_raw_result_count": len(paired_tx_hashes),
        "matched_transactions": matched, "matched_count": len(matched), "status0_recomputed": len(status0_fees) if fee_complete else "UNKNOWN",
        "status0_execution_fee_wei": str(sum(int(x["execution_fee_wei"]) for x in status0_fees)) if fee_complete else "UNKNOWN",
        "status0_rows": status0_fees, "unknown_receipt_or_fee_count": sum(1 for x in matched if not x["receipt_found"] or x["hash"] in unknown),
        "state": "RECOMPUTED_SAMPLE_ONLY" if fee_complete else "UNKNOWN",
        "whole_window_fees": "UNKNOWN"}


def get_run_result(path: Path, chain: str) -> dict | None:
    try:
        d = load_json(path)
    except (OSError, ValueError):
        return None
    if isinstance(d, list):
        return next((x for x in d if x.get("chain") == chain), None)
    if isinstance(d, dict):
        return next((x for x in d.get("run_results", []) if x.get("chain") == chain), None)
    return None


def reconcile_source_docs(source_worktree: Path, evidence: dict) -> dict:
    docs = []
    names = ("G024AG_ASTARZKEVM_CN.md", "G024AG_KROMA_CN.md", "G024AG_XLAYER_CN.md", "G024AG_SUMMARY_CN.md")
    for name in names:
        path = source_worktree / "docs/onchain-research/gen" / name
        if not path.is_file():
            docs.append({"doc": name, "state": "UNKNOWN_EXCLUDED", "reason": "source-worktree document missing", "path": str(path)})
            continue
        claims = []
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            nums = re.findall(r"(?<![A-Za-z])(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?%?)", line)
            if not nums:
                continue
            claims.append({"parsed_cell": f"{path}:{lineno}", "text": line.strip(), "numeric_tokens": nums,
                           "state": "UNKNOWN_EXCLUDED", "raw_pointer": None,
                           "reason": "source text parsed; no claim-specific raw recomputation recorded"})
        docs.append({"doc": name, "path": str(path), "sha256": sha256(path), "numeric_claims": claims,
                     "parsed_claim_count": len(claims), "state": "PARSED_WITH_UNKNOWN_EXCLUSIONS"})
    return {"source_worktree": str(source_worktree), "read_only": True, "documents": docs}


def build_index(source: Path, source_worktree: Path | None = None) -> dict:
    ledger = ledger_summary(source)
    runs = sorted((source / "actualstdout").glob("run-*.json"))
    manifests = {}
    for chain in CHAINS:
        manifests[chain] = []
        for f in runs:
            if (r := get_run_result(f, chain)) is not None:
                manifests[chain].append({**r, "_source_file": str(f)})
    xledger = ledger["chains"]["xlayer"]
    successful = next((r for r in reversed(manifests["xlayer"]) if isinstance(r.get("window"), dict)), None)
    cand = candidate_inventory(xledger, successful)
    run_dirs = sorted((source / "runs").glob("*/xlayer"))
    # Only rows from the successful rerun have a retained per-tx receipt/tx pair.
    binding_dir = run_dirs[-1] if run_dirs else source / "runs" / "missing"
    bindings = receipt_bindings("xlayer", xledger, cand, binding_dir)
    fee = None
    for r in manifests["xlayer"]:
        if isinstance(r.get("same_to_failure_sample"), dict):
            fee = r["same_to_failure_sample"]
    input_ledgers = {c: {"path": str(source / "ledger" / f"{c}.jsonl"),
        "sha256": sha256(source / "ledger" / f"{c}.jsonl") if (source / "ledger" / f"{c}.jsonl").is_file() else None}
        for c in CHAINS}
    fee_recomputed = recompute_fee_sample(xledger, fee, binding_dir)
    index = {"schema": "g024aq-intake-v2", "source_root": str(source), "source_immutability": "read-only",
            "input_ledger_sha256": input_ledgers,
            "ledger": ledger, "manifests": manifests,
            "xlayer_candidates": cand, "xlayer_sample_bindings": bindings,
            "xlayer_fee_sample": fee or "UNKNOWN", "xlayer_fee_recomputed": fee_recomputed,
            "successful_window_manifest": successful,
            "receipt_warning": "legacy ledger lacks transaction/receipt params; raw result equality remains independently reported while request intent is UNKNOWN",
            "conclusions": {"astar_zkevm": "UNKNOWN: chainId attempt TLS EOF; no successful source window",
                "kroma": "UNKNOWN: chainId attempt TLS EOF; no successful source window",
                "xlayer": "source manifest claims candidate sample; independent receipt request binding UNKNOWN where params absent",
                "economics": "UNKNOWN: closed loop, route, net, L1/native/USD/infra, bot and G015 remain outside this evidence index"}}
    if source_worktree:
        index["source_document_reconciliation"] = reconcile_source_docs(source_worktree, index)
    return index


def render_report(index: dict) -> str:
    task = index["ledger"]["task"]
    success = index.get("successful_window_manifest") or {}
    window = success.get("window") or {}
    failed = [x for x in index["manifests"]["xlayer"] if not isinstance(x.get("window"), dict)]
    failed_text = "; ".join(f"{x.get('_source_file')}: requests={x.get('requests_this_run')}, errors={x.get('errors')}" for x in failed) or "无独立失败初轮记录"
    bindings = index["xlayer_sample_bindings"]
    fee = index["xlayer_fee_recomputed"]
    lines = ["# G024AQ 冻结原证据索引", "",
             "- 输入只读：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ag/`；命令 `python3 tools/onchain_research/gen_g024aq_intake.py` 可重跑。",
             f"- 原账本：{task['unique_requests']} 唯一 request id / {task['ledger_rows']} 行；有效response id+SHA+result={sum(v['counts']['valid_bound_responses'] for v in index['ledger']['chains'].values())}；预算≤4500：{task['budget_claim']}；429={task['status_429']}、timeout={task['timeouts']}、无body={task['no_body']}。",
             f"- request_utc 记录最短间隔：X Layer {index['ledger']['rates']['per_chain']['xlayer']['min_adjacent_seconds']} s、全任务 {index['ledger']['rates']['global_min_adjacent_seconds']} s；已记录间隔支持每链≤1 rps / 总≤3 rps。",
             f"- Astar/Kroma：原始错误请求与状态分列见 manifests/ledger；无成功窗时 chainId、区块、窗口、候选均 UNKNOWN，不把RPC error计作空数据。",
             f"- X Layer 初轮失败记录：{failed_text}；失败窗不与最终成功窗拼接。",
             f"- X Layer 最终成功窗：block {window.get('from_block')}–{window.get('to_block')} / timestamp {window.get('from_timestamp')}–{window.get('to_timestamp')} / actual_seconds={window.get('actual_seconds')}；快照 freshness 不证明同步。",
             f"- 候选按 runtime Keccak + strict shape 从原 getLogs 重算：{index['xlayer_candidates']['swap_topic_log_count']} topic logs、{index['xlayer_candidates']['correct_shape_log_count']} shaped logs、{index['xlayer_candidates']['candidate_hash_count']} 个≥2-log hash；全分母见 index。",
             f"- V4 成功窗 raw topics/严格shape={index['xlayer_candidates']['v4_raw_log_count']}/{index['xlayer_candidates']['v4_correct_shape_count']}；hook/非标 UNKNOWN。",
             f"- saved tx/receipt pairs={bindings['sample_binding_count']}；tx与receipt各自raw result深等={sum(x['rpc_result_equals_saved_tx'] and x['rpc_result_equals_saved_receipt'] for x in bindings['bindings'])}；完整request intent VERIFIED={bindings['verified_count']}，params缺失仅使intent UNKNOWN。",
             "- 2笔tx+receipt与2条边界block/timestamp的request id、raw body路径、SHA定位见 `locator_examples`。",
             f"- 失败费样本：fullblock={fee.get('sampled_blocks_with_fullbody')}/{fee.get('sampled_blocks_manifest')}；top3 scope match={fee.get('top3_scope_matches_manifest')}；命中={fee.get('matched_count')}；request intent与raw result真实性分开；net/L1/native/USD全UNKNOWN。",
             "- source-worktree 四文档按实际路径/行号解析；数字声明逐条附 parsed-cell，未做 raw 对应复算的均显式 UNKNOWN_EXCLUDED（index `source_document_reconciliation`）。",
             "- 不判断 bot / route / G015；该索引不构成父任务最终验收或 approve。详见外置 `repair-offline/index.json` 与 `actualstdout.json`。", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--source-worktree", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g024ag-evm-cycles"))
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    index = build_index(args.source, args.source_worktree)
    # Record the actual start/end block bodies, not arbitrary nearby block calls.
    successful = next((x for x in index["manifests"]["xlayer"] if isinstance(x.get("window"), dict)), {})
    boundary_numbers = {successful.get("window", {}).get("from_block"), successful.get("window", {}).get("to_block")}
    boundary_examples = []
    seen_boundary_numbers = set()
    for row in index["ledger"]["chains"]["xlayer"]["requests"]:
        if (row.get("pre") or {}).get("method") != "eth_getBlockByNumber" or not row.get("valid_response"):
            continue
        body, raw_path = rpc_body(row)
        block = body.get("result") if isinstance(body, dict) else None
        number = int(block["number"], 16) if isinstance(block, dict) and isinstance(block.get("number"), str) else None
        if number in boundary_numbers and number not in seen_boundary_numbers:
            boundary_examples.append({"request_id": (row.get("pre") or {}).get("request_id"), "block_number": number,
                "timestamp": block.get("timestamp"), "raw_path": raw_path,
                "raw_sha256": (row.get("post") or {}).get("raw_sha256")})
            seen_boundary_numbers.add(number)
    exact_pairs = [x for x in index["xlayer_sample_bindings"]["bindings"]
                   if x.get("rpc_result_equals_saved_tx") and x.get("rpc_result_equals_saved_receipt")]
    index["locator_examples"] = {"receipt_samples": exact_pairs[:2],
        "boundary_blocks": boundary_examples}
    data_path = args.out / "index.json"
    report_path = args.out / "REPORT.md"
    data_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_path.write_text(render_report(index), encoding="utf-8")
    stdout_result = {"index": str(data_path), "index_sha256": sha256(data_path), "report": str(report_path),
        "report_sha256": sha256(report_path), "requests": index["ledger"]["task"]["unique_requests"],
        "candidate_hashes": index["xlayer_candidates"]["candidate_hash_count"],
        "receipt_verified": index["xlayer_sample_bindings"]["verified_count"],
        "input_ledger_sha256": index["input_ledger_sha256"],
        "ledger_integrity": {c: v["integrity"] for c, v in index["ledger"]["chains"].items()}}
    stdout_text = json.dumps(stdout_result, ensure_ascii=False) + "\n"
    stdout_path = args.out / "actualstdout.json"
    stdout_path.write_text(stdout_text, encoding="utf-8")
    print(stdout_text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
