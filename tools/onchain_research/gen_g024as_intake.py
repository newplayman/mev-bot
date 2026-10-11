#!/usr/bin/env python3
"""Offline frozen-evidence intake for G024AS; never performs RPC or HTTP."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from tools.onchain_research.gen_g024ai_offline import V2, V3, supported_swap

DEFAULT_ROOT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
DEFAULT_AK = DEFAULT_ROOT / "g024ak"
DEFAULT_AB = DEFAULT_ROOT / "g024ab"
DEFAULT_AI = DEFAULT_ROOT / "g024ai"
DEFAULT_OUT = DEFAULT_ROOT / "g024as/out"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing/invalid JSON evidence: {path}") from exc


def utc(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except ValueError:
        return None


def original_receipts(ab: Path):
    ledger_path = ab / "ledger/pulsechain.jsonl"
    rows = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    rpc = {}
    for row in rows:
        if row.get("state") != "complete" or row.get("method") != "eth_getTransactionReceipt":
            continue
        body = ab / row["raw_path"]
        if not body.is_file() or sha(body) != row.get("raw_sha256"):
            raise ValueError(f"AB original receipt body SHA missing/mismatch: {row.get('request_id')}")
        payload = read_json(body)
        if payload.get("jsonrpc") != "2.0" or str(payload.get("id")) != str(row.get("request_id")):
            raise ValueError(f"AB receipt response id mismatch: {row.get('request_id')}")
        result = payload.get("result")
        if isinstance(result, dict):
            key = str(result.get("transactionHash", "")).lower()
            rpc.setdefault(key, []).append((result, row, body))
    files = sorted((ab / "pulsechain").glob("*.receipt.json"))
    if len(files) != 50:
        raise ValueError(f"G024AB accepted receipt denominator must be 50, got {len(files)}")
    receipts = []
    for path in files:
        obj = read_json(path)
        txh = str(obj.get("transactionHash", "")).lower()
        hits = rpc.get(txh, [])
        if not hits or any(hit[0] != obj for hit in hits):
            raise ValueError(f"receipt lacks exact original RPC result binding: {path.name}")
        receipts.append((path, obj, sha(path), hits[0][1], hits[0][2]))
    return receipts


def build_roster(ab: Path, ak: Path):
    counts, anchors = Counter(), {}
    receipt_refs = {}
    for path, receipt, receipt_sha, ledger, body in original_receipts(ab):
        receipt_refs[path.name] = {"path": str(path), "sha256": receipt_sha,
                                   "rpc_id": ledger.get("request_id"), "body_path": str(body),
                                   "body_sha256": sha(body)}
        for log in receipt.get("logs", []):
            topics = log.get("topics") if isinstance(log, dict) else None
            topic = str(topics[0]).lower() if isinstance(topics, list) and topics else ""
            if topic not in (V2, V3) or supported_swap(log) is None:
                continue
            emitter = str(log.get("address", "")).lower()
            if not re.fullmatch(r"0x[0-9a-f]{40}", emitter):
                continue
            counts[emitter] += 1
            anchors.setdefault(emitter, {"receipt_file": path.name, "receipt_path": str(path),
                "receipt_sha256": receipt_sha, "rpc_id": ledger.get("request_id"),
                "rpc_body_path": str(body), "rpc_body_sha256": sha(body),
                "block": log.get("blockNumber"), "tx_hash": log.get("transactionHash") or receipt.get("transactionHash"),
                "log_index": log.get("logIndex"), "event_kind": "V2" if topic == V2 else "V3"})
    ranked = sorted(counts, key=lambda a: (-counts[a], a))
    expected = [{"emitter": a, "event_count": counts[a], "anchor": anchors[a]} for a in ranked[:12]]
    index = read_json(ak / "emitters.json")
    indexed = index.get("emitters", [])
    comparisons = []
    for i in range(max(len(expected), len(indexed))):
        exp = expected[i] if i < len(expected) else None
        old = indexed[i] if i < len(indexed) else None
        fields_ok = bool(exp and old and str(old.get("emitter", "")).lower() == exp["emitter"]
                         and old.get("event_count") == exp["event_count"]
                         and str(old.get("evidence", {}).get("receipt_sha256", "")).lower() == exp["anchor"]["receipt_sha256"].lower()
                         and str(old.get("evidence", {}).get("tx_hash", "")).lower() == str(exp["anchor"]["tx_hash"]).lower()
                         and str(old.get("evidence", {}).get("block_number", "")).lower() == str(exp["anchor"]["block"]).lower()
                         and str(old.get("evidence", {}).get("log_index", "")).lower() == str(exp["anchor"]["log_index"]).lower())
        comparisons.append({"rank": i + 1, "computed_emitter": exp["emitter"] if exp else None,
            "computed_frequency": exp["event_count"] if exp else None,
            "indexed_emitter": old.get("emitter") if old else None,
            "indexed_frequency": old.get("event_count") if old else None,
            "result": "EQUAL" if fields_ok else "EXCLUDE", "compared_anchor": bool(exp and old)})
    return expected, comparisons, {"sample_receipts": len(receipt_refs), "supported_swap_denominator": sum(counts.values()),
        "emitter_denominator": len(counts), "raw_receipt_bindings": receipt_refs,
        "index_selected_count": index.get("selected_count"), "index_emitter_denominator": index.get("candidate_emitter_denominator")}


def request_ledger(ak: Path):
    path = ak / "ledger.jsonl"
    try:
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("missing/invalid AK request ledger") from exc
    dispatches, posts = {}, {}
    dup_ids, malformed = [], []
    for row in rows:
        state, rid = row.get("state"), row.get("id")
        dest = dispatches if state == "dispatch" else posts if state == "post" else None
        if dest is not None:
            if rid in dest:
                dup_ids.append(rid)
            dest[rid] = row
        else:
            malformed.append(row)
    raw = []
    bound_posts = 0
    statuses = Counter()
    for rid in sorted(set(dispatches) | set(posts), key=lambda x: (str(type(x)), str(x))):
        pre, post = dispatches.get(rid), posts.get(rid)
        item = {"request_id": rid, "dispatch_utc": pre.get("utc") if pre else None,
                "method": (pre or post or {}).get("method"), "block": (pre or post or {}).get("block"),
                "dispatch_present": pre is not None, "post_present": post is not None,
                "request_params_present": bool(pre and "params" in pre)}
        if pre is None or post is None:
            item.update(status="PREPOST_MISSING", semantic="UNKNOWN")
        else:
            http = post.get("http_status", post.get("status_code"))
            item.update(http_status=http, rpc_error=post.get("rpc_error"), raw_path=post.get("raw_path"),
                        body_sha256=post.get("body_sha256"), jsonrpc_id=post.get("jsonrpc_id"),
                        raw_return="UNKNOWN", semantic="UNKNOWN_PARAMS_MISSING")
            if http == 429:
                item["status"] = "HTTP_429_STOP_BOUNDARY"
            elif not isinstance(http, int) or not 200 <= http < 300:
                item["status"] = "HTTP_ERROR_OR_3XX_NOT_ACCEPTED"
            else:
                item["status"] = "HTTP_2XX"
            raw_path = post.get("raw_path")
            body = Path(raw_path) if isinstance(raw_path, str) else Path("/__missing__")
            if not body.is_absolute():
                body = ak / body
            if not raw_path or not body.is_file():
                item["raw_binding"] = "MISSING_BODY"
            else:
                actual = sha(body)
                payload = read_json(body)
                item["body_sha256_actual"] = actual
                item["jsonrpc_id_actual"] = payload.get("id")
                item["raw_return"] = "RESPONSE_BODY_PRESENT" if "result" in payload else "NO_RESULT_FIELD"
                id_ok = (str(payload.get("id")) == str(post.get("jsonrpc_id", rid)) == str(rid) and rid not in dup_ids)
                sha_ok = bool(SHA_RE.fullmatch(str(post.get("body_sha256", "")))) and actual == post.get("body_sha256")
                item["raw_binding"] = "MATCH" if id_ok and sha_ok else "BAD_ID_OR_SHA"
                item["semantic"] = "UNKNOWN_PARAMS_MISSING" if "params" not in pre else "UNVERIFIED"
                bound_posts += int(id_ok and sha_ok)
            statuses[item["status"]] += 1
        raw.append(item)
    parsed_times = [utc(row.get("utc")) for row in dispatches.values()]
    time_complete = all(x is not None for x in parsed_times)
    times = sorted(x for x in parsed_times if x is not None)
    gaps = [round(b - a, 6) for a, b in zip(times, times[1:])] if time_complete else []
    attempts = sum(1 for row in rows if row.get("state") == "dispatch") + sum(
        1 for row in rows if row.get("state") == "post" and row.get("id") not in dispatches) + sum(
        1 for row in rows if row.get("state") not in ("dispatch", "post") and row.get("id") is not None)
    first_429_row = next((i for i, row in enumerate(rows) if row.get("state") == "post"
                          and row.get("http_status", row.get("status_code")) == 429), None)
    dispatch_after_429 = (sum(1 for row in rows[first_429_row + 1:] if row.get("state") == "dispatch")
                          if first_429_row is not None else None)
    return {"ledger_path": str(path), "ledger_sha256": sha(path), "rows": raw,
        "source_ledger_rows": rows,
        "dispatch_count": sum(1 for row in rows if row.get("state") == "dispatch"),
        "post_count": sum(1 for row in rows if row.get("state") == "post"), "attempt_count": attempts,
        "total_rows_including_failures": len(rows), "duplicate_request_ids": dup_ids,
        "unclassified_ledger_rows": len(malformed), "body_id_sha_matches": bound_posts,
        "http_status_counts": dict(statuses), "budget_cap": 300,
        "budget_within_cap": attempts <= 300, "budget_remaining": max(0, 300-attempts),
        "http_429_count": statuses.get("HTTP_429_STOP_BOUNDARY", 0),
        "dispatches_after_first_429": dispatch_after_429,
        "stop_at_first_429": ("UNKNOWN_NO_429" if first_429_row is None else dispatch_after_429 == 0),
        "dispatch_utc_complete": time_complete,
        "minimum_dispatch_interval_seconds": min(gaps) if gaps else None,
        "dispatch_interval_evidence": gaps,
        "one_rps_satisfied": (min(gaps) >= 1.0) if gaps else "UNKNOWN",
        "params_missing_dispatches": sum(1 for x in raw if x["dispatch_present"] and not x["request_params_present"]),
        "semantics": "UNKNOWN: dispatch records omit params; response cannot be attributed to selector/emitter; post-state is not target-tx pre-state"}


def build(ak=DEFAULT_AK, ab=DEFAULT_AB, ai=DEFAULT_AI, out=DEFAULT_OUT):
    out.mkdir(parents=True, exist_ok=True)
    roster, comparisons, abstats = build_roster(ab, ak)
    ledger = request_ledger(ak)
    ai_manifest = read_json(ai / "out/provenance_manifest.json")
    ab_manifest = ab / "pulsechain/manifest.json"
    accepted_manifest_sha = sha(ab_manifest)
    ai_manifest_ref = ai_manifest.get("accepted_body_manifest", {})
    ai_binding = {"ai_manifest_path": str(ai / "out/provenance_manifest.json"),
        "ai_manifest_sha256": sha(ai / "out/provenance_manifest.json"),
        "accepted_ab_manifest_sha256": ai_manifest_ref.get("sha256"),
        "ab_manifest_sha256_actual": accepted_manifest_sha,
        "accepted_manifest_match": ai_manifest_ref.get("sha256") == accepted_manifest_sha,
        "ai_receipt_join_status": ai_manifest.get("counts", {}).get("receipt_join_status", "UNKNOWN")}
    ai_inputs = {str(Path(row.get("path", "")).resolve()): row.get("sha256")
                 for row in ai_manifest.get("inputs", []) if isinstance(row, dict)}
    ai_receipt_checks = [{"path": ref["path"], "expected_sha256": ref["sha256"],
        "ai_bound_sha256": ai_inputs.get(str(Path(ref["path"]).resolve())),
        "match": ai_inputs.get(str(Path(ref["path"]).resolve())) == ref["sha256"]}
        for ref in abstats["raw_receipt_bindings"].values()]
    ai_binding["receipt_input_count"] = len(ai_receipt_checks)
    ai_binding["receipt_inputs_all_match"] = len(ai_receipt_checks) == 50 and all(x["match"] for x in ai_receipt_checks)
    ai_binding["receipt_input_checks"] = ai_receipt_checks
    if (not ai_binding["accepted_manifest_match"] or ai_binding["ai_receipt_join_status"] != "MATCH"
            or not ai_binding["receipt_inputs_all_match"]):
        raise ValueError("G024AI accepted manifest does not bind to frozen G024AB")
    candidate_rows = []
    for i, (row, comparison) in enumerate(zip(roster, comparisons)):
        candidate_rows.append({"rank": i+1, "emitter": row["emitter"], "swap_frequency": row["event_count"],
            "anchor": row["anchor"], "index_comparison": comparison,
            "ak_response_binding": "UNKNOWN_NO_REQUEST_PARAMS",
            "ak_code_metadata_state": "PRESENTNESS_ONLY_SEMANTICS_UNKNOWN"})
    # Two independently locatable event anchors and two independently locatable AK responses.
    anchors = [x["anchor"] for x in candidate_rows[:2]]
    responses = [x for x in ledger["rows"] if x.get("post_present") and x.get("body_sha256")][:2]
    summary = {"task": "G024AS", "status": "FROZEN_INTAKE_EVIDENCE",
        "attempt_count": ledger["attempt_count"], "dispatch_count": ledger["dispatch_count"],
        "post_count": ledger["post_count"], "raw_body_id_sha_matches": ledger["body_id_sha_matches"],
        "http_status_counts": ledger["http_status_counts"], "http_429_count": ledger["http_429_count"],
        "request_budget": {"cap": 300, "attempts": ledger["attempt_count"], "within_cap": ledger["budget_within_cap"]},
        "minimum_dispatch_interval_seconds": ledger["minimum_dispatch_interval_seconds"],
        "one_rps_satisfied": ledger["one_rps_satisfied"],
        "ab_sample_receipts": abstats["sample_receipts"], "strict_swap_logs": abstats["supported_swap_denominator"],
        "strict_emitter_denominator": abstats["emitter_denominator"],
        "roster_candidate_count": len(roster), "index_comparisons": Counter(x["result"] for x in comparisons),
        "actual_code_metadata_state_semantics": "UNKNOWN; raw response presence and params missing only",
        "block_semantics": "block tag denotes historical block post-state; not target transaction pre-state",
        "g015_net_infra_executable_route": "UNKNOWN",
        "ai_rpc_binding": ai_binding, "two_event_anchors": anchors,
        "two_response_locators": [{k: x.get(k) for k in ("request_id", "raw_path", "jsonrpc_id", "body_sha256", "body_sha256_actual", "raw_binding")} for x in responses]}
    files = {}
    for name, obj in (("requestledger.json", ledger), ("candidate12.json", {"candidates": candidate_rows,
        "comparison_rows": comparisons, "ab_receipt_audit": abstats}), ("summary.json", summary)):
        p = out / name; p.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n"); files[name] = p
    with (out / "candidate12.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["rank", "emitter", "swap_frequency", "actual_block", "tx_hash", "log_index", "receipt_sha256", "index_result"])
        w.writeheader()
        for i, row in enumerate(candidate_rows):
            a = row["anchor"]
            w.writerow({"rank":i+1,"emitter":row["emitter"],"swap_frequency":row["swap_frequency"],
                "actual_block":a["block"],"tx_hash":a["tx_hash"],"log_index":a["log_index"],
                "receipt_sha256":a["receipt_sha256"],"index_result":row["index_comparison"]["result"]})
    outputs = sorted(p for p in out.iterdir() if p.is_file() and p.name not in ("provenance.json", "actual.stdout.txt", "pytest.stdout.txt"))
    input_paths = [ak / "ledger.jsonl", ak / "emitters.json", ab_manifest, ab / "ledger/pulsechain.jsonl",
        ai / "out/provenance_manifest.json"] + sorted((ab / "pulsechain").glob("*.receipt.json"))
    provenance = {"inputs": [{"path":str(p),"sha256":sha(p)} for p in input_paths],
        "outputs": [{"path":str(p),"sha256":sha(p)} for p in outputs],
        "read_only_scope": "G024AK/G024AB/G024AI frozen evidence; no HTTP/RPC/CLI network",
        "ak_raw_body_count": len(list((ak / "raw").glob("*.body"))),
        "ak_raw_body_sha256": [{"path":str(p),"sha256":sha(p)} for p in sorted((ak / "raw").glob("*.body"))]}
    p = out / "provenance.json"; p.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"summary":summary,"output_sha256":{p.name:sha(p) for p in sorted(out.iterdir())
        if p.is_file() and p.name not in ("actual.stdout.txt", "pytest.stdout.txt")}},sort_keys=True))
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ak", type=Path, default=DEFAULT_AK)
    parser.add_argument("--ab", type=Path, default=DEFAULT_AB)
    parser.add_argument("--ai", type=Path, default=DEFAULT_AI)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    build(args.ak, args.ab, args.ai, args.out)


if __name__ == "__main__":
    main()
