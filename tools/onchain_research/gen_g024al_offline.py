#!/usr/bin/env python3
"""Offline audit of the frozen X Layer candidate window and its RPC evidence."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ag")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024al/out")
SUCCESS_RUN = "actualstdout/run-2026-10-11T005424.651602+0000.json"
LEDGER = "ledger/xlayer.jsonl"
V2_SIG = "Swap(address,uint256,uint256,uint256,uint256,address)"
V3_SIG = "Swap(address,address,int256,int256,uint160,uint128,int24)"
V2_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V3_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
HEX32 = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
HEXDATA = re.compile(r"^0x(?:[0-9a-fA-F]{2})*$")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def keccak_topic(signature: str) -> str:
    try:
        from Crypto.Hash import keccak
        h = keccak.new(digest_bits=256); h.update(signature.encode()); return "0x" + h.hexdigest()
    except ImportError:
        from eth_hash.auto import keccak
        return "0x" + keccak(signature.encode()).hex()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def swap_identity(log: dict[str, Any]) -> str:
    return canonical({"address": log["address"].lower(), "topics": [t.lower() for t in log["topics"]], "data": log["data"].lower(), "transactionHash": log["transactionHash"].lower(), "blockNumber": log["blockNumber"].lower(), "logIndex": log["logIndex"].lower()})


def assert_deep_equal(original: Any, copied: Any, label: str = "RPC result") -> None:
    if original != copied:
        raise ValueError(f"copy differs from {label}")


def load_ledger(root: Path) -> list[dict[str, Any]]:
    path = root / LEDGER
    if not path.is_file():
        raise ValueError(f"missing input ledger: {path}")
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ids = [r.get("request_id") for r in rows]
    if len(ids) != len(set((x, r.get("state")) for x, r in zip(ids, rows))):
        raise ValueError("duplicate request_id/state in ledger")
    return rows


def raw_path(root: Path, entry: dict[str, Any]) -> Path:
    p = Path(entry.get("raw_path", ""))
    if not p.is_absolute(): p = root / p
    if not p.is_file(): raise ValueError(f"raw body missing for {entry.get('request_id')}: {p}")
    return p


def checked_body(root: Path, entry: dict[str, Any]) -> tuple[dict[str, Any], str, Path]:
    p = raw_path(root, entry); data = p.read_bytes(); digest = sha256(data)
    if digest != entry.get("raw_sha256"):
        raise ValueError(f"original raw SHA mismatch: {p}")
    try: obj = json.loads(data)
    except Exception as exc: raise ValueError(f"invalid RPC JSON body: {p}: {exc}") from exc
    if not isinstance(obj, dict) or ("result" not in obj and "error" not in obj):
        raise ValueError(f"RPC body has neither explicit result nor error: {p}")
    return obj, digest, p


def word_shape(log: dict[str, Any], version: str) -> tuple[bool, str]:
    address = log.get("address")
    if not isinstance(address, str) or not ADDRESS.fullmatch(address): return False, "bad_address"
    topics = log.get("topics")
    if not isinstance(topics, list) or len(topics) != 3 or not all(isinstance(t, str) and HEX32.fullmatch(t) for t in topics): return False, "bad_topics"
    data = log.get("data")
    expected = 258 if version == "v2" else 322
    if not isinstance(data, str) or len(data) != expected or not HEXDATA.fullmatch(data): return False, "bad_data"
    for field in ("blockNumber", "logIndex"):
        value = log.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value): return False, f"bad_{field}"
    th = log.get("transactionHash")
    if not isinstance(th, str) or not HEX32.fullmatch(th): return False, "bad_transactionHash"
    return True, "ok"


def event_kind(log: Any) -> tuple[str, str]:
    if not isinstance(log, dict): return "malformed", "not_object"
    topics = log.get("topics")
    if not isinstance(topics, list) or not topics or not isinstance(topics[0], str): return "malformed", "missing_topic0"
    topic0 = topics[0].lower()
    if topic0 == V2_TOPIC:
        ok, reason = word_shape(log, "v2"); return ("v2_swap", "ok") if ok else ("malformed", reason)
    if topic0 == V3_TOPIC:
        ok, reason = word_shape(log, "v3"); return ("v3_swap", "ok") if ok else ("malformed", reason)
    if topic0 == TRANSFER_TOPIC: return "transfer", "observed_only"
    return "other", "unsupported_or_non_swap"


def verified_entries(root: Path, ledger: list[dict[str, Any]], method: str) -> list[tuple[dict[str, Any], dict[str, Any], str, Path]]:
    output = []
    for e in ledger:
        if e.get("state") != "post" or e.get("method") != method: continue
        body, digest, path = checked_body(root, e)
        if e.get("error") is None and "result" in body:
            output.append((e, body, digest, path))
    return output


def index_samples(root: Path, ledger: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    run = json.loads((root / SUCCESS_RUN).read_text())
    if len(run.get("run_results", [])) != 1 or run["run_results"][0].get("chain") != "xlayer":
        raise ValueError("successful independent X Layer run identity mismatch")
    success = run["run_results"][0]
    window = success.get("window")
    if not window or success.get("errors"):
        raise ValueError("no final successful window; failure and recovery runs cannot be merged")
    tx_rows: dict[str, tuple[dict[str, Any], str, Path]] = {}
    receipt_rows: dict[str, tuple[dict[str, Any], str, Path, dict[str, Any]]] = {}
    for e, body, digest, path in verified_entries(root, ledger, "eth_getTransactionByHash"):
        result = body["result"]
        if isinstance(result, dict) and isinstance(result.get("hash"), str):
            key = result["hash"].lower()
            if key in tx_rows and tx_rows[key][0] != result: raise ValueError(f"conflicting tx RPC results: {key}")
            tx_rows[key] = (result, digest, path)
    for e, body, digest, path in verified_entries(root, ledger, "eth_getTransactionReceipt"):
        result = body["result"]
        if isinstance(result, dict) and isinstance(result.get("transactionHash"), str):
            key = result["transactionHash"].lower()
            if key in receipt_rows and receipt_rows[key][0] != result: raise ValueError(f"conflicting receipt RPC results: {key}")
            receipt_rows[key] = (result, digest, path, e)
    # Candidate copies are part of the frozen successful run evidence. Resolve the
    # manifest by exact run start time so a failed/recovery window cannot contribute.
    run_key = success.get("started_utc")
    manifests = []
    for candidate in (root / "runs").glob("*/xlayer/manifest.json"):
        try: manifest = json.loads(candidate.read_text())
        except Exception as exc: raise ValueError(f"invalid candidate manifest: {candidate}: {exc}") from exc
        if manifest.get("started_utc") == run_key: manifests.append((candidate, manifest))
    if len(manifests) != 1: raise ValueError(f"successful-window candidate manifest missing/duplicate: {run_key}")
    candidate_manifest_path, candidate_manifest = manifests[0]
    if candidate_manifest.get("chain") != "xlayer" or candidate_manifest.get("window") != window:
        raise ValueError("candidate manifest window differs from final successful run")
    candidate_dir = candidate_manifest_path.parent
    candidate_files = sorted(candidate_dir.glob("*.json"))
    candidate_files = [p for p in candidate_files if p.name != "manifest.json"]
    copied: dict[str, tuple[dict[str, Any], Path]] = {}
    for path in candidate_files:
        try: candidate = json.loads(path.read_text())
        except Exception as exc: raise ValueError(f"invalid candidate copy {path}: {exc}") from exc
        tx = candidate.get("tx") if isinstance(candidate, dict) else None
        receipt = candidate.get("receipt") if isinstance(candidate, dict) else None
        txh = tx.get("hash", "").lower() if isinstance(tx, dict) and isinstance(tx.get("hash"), str) else ""
        if not HEX32.fullmatch(txh) or not isinstance(receipt, dict): raise ValueError(f"candidate copy missing tx/receipt: {path}")
        if txh in copied:
            if copied[txh][0] != candidate: raise ValueError(f"conflicting candidate copies for {txh}")
            raise ValueError(f"duplicate candidate copy for {txh}")
        if txh not in tx_rows: raise ValueError(f"candidate has no original transaction RPC result: {txh}")
        if txh not in receipt_rows: raise ValueError(f"candidate has no original receipt RPC result: {txh}")
        assert_deep_equal(tx_rows[txh][0], tx, f"original transaction RPC result {txh}")
        assert_deep_equal(receipt_rows[txh][0], receipt, f"original receipt RPC result {txh}")
        copied[txh] = (candidate, path)
    if len(candidate_files) != 50 or len(copied) != 50:
        raise ValueError(f"candidate copy count missing/duplicate: expected 50, got {len(candidate_files)} files and {len(copied)} hashes")
    selected = sorted(copied)
    if len(selected) != 50: raise ValueError("sample denominator mismatch")
    rows = []
    for txh in selected:
        receipt, rsha, rpath, receipt_entry = receipt_rows[txh]
        tx, txsha, txpath = tx_rows[txh]
        candidate, candidate_path = copied[txh]
        if tx.get("hash", "").lower() != txh: raise ValueError(f"transaction hash join mismatch: {txh}")
        if receipt.get("transactionHash", "").lower() != txh: raise ValueError(f"receipt hash join mismatch: {txh}")
        logs = receipt.get("logs")
        if not isinstance(logs, list): raise ValueError(f"receipt logs missing for {txh}")
        supported = sum(event_kind(log)[0] in ("v2_swap", "v3_swap") for log in logs)
        if supported < 2:
            raise ValueError(f"sampled receipt lacks two strict V2/V3 Swap events: {txh}")
        ordered = sorted(logs, key=lambda x: parse_int(x.get("logIndex")) if isinstance(x, dict) else 2**256)
        events, transfers, bad = [], [], []
        for log in ordered:
            kind, reason = event_kind(log)
            if not isinstance(log, dict): continue
            ev = {"txHash": txh, "blockNumber": log.get("blockNumber", "UNKNOWN"), "logIndex": log.get("logIndex", "UNKNOWN"), "emitter": log.get("address", "UNKNOWN"), "eventKind": kind, "shape": reason, "topics": log.get("topics", "UNKNOWN"), "data": log.get("data", "UNKNOWN")}
            events.append(ev)
            if reason not in ("ok", "observed_only", "unsupported_or_non_swap"): bad.append(ev)
            if kind == "transfer":
                t = log.get("topics") or []
                transfers.append({"logIndex": log.get("logIndex", "UNKNOWN"), "emitter": log.get("address", "UNKNOWN"), "from": "0x" + t[1][-40:].lower() if len(t)>1 and isinstance(t[1],str) and HEX32.fullmatch(t[1]) else "UNKNOWN", "to": "0x" + t[2][-40:].lower() if len(t)>2 and isinstance(t[2],str) and HEX32.fullmatch(t[2]) else "UNKNOWN"})
        rows.append({"txHash": txh, "blockNumber": receipt.get("blockNumber", "UNKNOWN"), "transactionIndex": receipt.get("transactionIndex", "UNKNOWN"), "status": receipt.get("status", "UNKNOWN"), "receipt": receipt, "receipt_rpc_body": str(rpath), "receipt_rpc_sha256": rsha, "receipt_request_id": receipt_entry.get("request_id"), "tx": tx, "tx_rpc_body": str(txpath), "tx_rpc_sha256": txsha, "tx_request_id": next(e.get("request_id") for e in ledger if e.get("state") == "post" and e.get("method") == "eth_getTransactionByHash" and e.get("raw_path") == str(txpath)), "candidate_copy": str(candidate_path), "events": events, "transfer_observations": transfers, "shape_anomalies": bad, "getLogs_comparison": "PENDING"})
    return rows, {"run": run, "successful_window": success, "candidate_manifest": str(candidate_manifest_path), "selected_tx_hashes": selected, "candidate_count": success.get("candidate_count", "UNKNOWN"), "receipt_sample_denominator": len(rows)}


def parse_int(v: Any) -> int:
    try: return int(v, 16) if isinstance(v, str) and v.startswith("0x") else int(v)
    except (TypeError, ValueError): return 2**256


def compare_getlogs(root: Path, ledger: list[dict[str, Any]], rows: list[dict[str, Any]], window: dict[str, Any]) -> None:
    sample = {r["txHash"]: r for r in rows}
    span_logs: dict[tuple[int, int], dict[str, Counter[str]]] = {}
    covered_blocks: dict[str, set[int]] = {h: set() for h in sample}
    for e, body, _, _ in verified_entries(root, ledger, "eth_getLogs"):
        result = body["result"]
        if not isinstance(result, list): continue
        span = e.get("block_span")
        if not isinstance(span, list) or len(span) != 2: continue
        lo, hi = parse_int(span[0]), parse_int(span[1])
        # Isolate the final successful window; never mix the failed initial run.
        if lo < window["from_block"] or hi > window["to_block"]: continue
        bucket = span_logs.setdefault((lo, hi), {})
        for txh, row in sample.items():
            block = parse_int(row["blockNumber"])
            if lo <= block <= hi: covered_blocks[txh].add(block)
        for log in result:
            if not isinstance(log, dict) or not isinstance(log.get("transactionHash"), str): continue
            txh = log["transactionHash"].lower()
            if txh not in sample: continue
            kind, reason = event_kind(log)
            if reason == "ok" and kind in ("v2_swap", "v3_swap"):
                bucket.setdefault(txh, Counter())[swap_identity(log)] += 1
    observed: dict[str, Counter[str]] = {h: Counter() for h in sample}
    for by_hash in span_logs.values():
        for txh, counts in by_hash.items():
            for identity, count in counts.items():
                observed[txh][identity] = max(observed[txh][identity], count)
    for row in rows:
        txh = row["txHash"]
        receipt_logs = row["receipt"].get("logs", [])
        expected = Counter()
        for log in receipt_logs:
            if not isinstance(log, dict): continue
            kind, reason = event_kind(log)
            if reason == "ok" and kind in ("v2_swap", "v3_swap"):
                expected[swap_identity(log)] += 1
        block = parse_int(row["blockNumber"])
        # Ledger did not freeze getLogs filters. Empty/partial coverage is unknown;
        # only compare the same strict event scope when a successful span covers it.
        if block not in covered_blocks[txh]:
            row["getLogs_comparison"] = "UNKNOWN_INCOMPLETE_BLOCK_COVERAGE"
        else:
            actual = observed[txh]
            row["getLogs_comparison"] = {"result": "MATCH" if expected == actual else "MISMATCH", "receipt_only": sum((expected-actual).values()), "getlogs_only": sum((actual-expected).values()), "receipt_strict_swap_count": sum(expected.values()), "getlogs_strict_swap_count": sum(actual.values()), "basis": "strict V2/V3 Swap standard-shape multiset; address/topics/data/transactionHash/blockNumber/logIndex"}


def reconstruct_candidates(root: Path, ledger: list[dict[str, Any]], window: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
    events: dict[str, set[str]] = {}
    seen: Counter[str] = Counter()
    for e, body, _, _ in verified_entries(root, ledger, "eth_getLogs"):
        span = e.get("block_span")
        if not isinstance(span, list) or len(span) != 2 or span[0] < window["from_block"] or span[1] > window["to_block"]:
            continue
        result = body["result"]
        if not isinstance(result, list): continue
        for log in result:
            if not isinstance(log, dict) or not isinstance(log.get("transactionHash"), str): continue
            kind, reason = event_kind(log)
            if reason != "ok" or kind not in ("v2_swap", "v3_swap"): continue
            txh = log["transactionHash"].lower()
            identity = canonical(log)
            if identity in events.setdefault(txh, set()): seen[txh] += 1
            events[txh].add(identity)
    counts = {h: len(v) for h, v in events.items()}
    return counts, dict(seen)


def audit(root: Path = DEFAULT_ROOT, out: Path = DEFAULT_OUT) -> dict[str, Any]:
    ledger = load_ledger(root)
    runtime_topics = {"v2": keccak_topic(V2_SIG), "v3": keccak_topic(V3_SIG)}
    if runtime_topics != {"v2": V2_TOPIC, "v3": V3_TOPIC}:
        raise ValueError(f"runtime Keccak signature mismatch: {runtime_topics}")
    rows, meta = index_samples(root, ledger)
    compare_getlogs(root, ledger, rows, meta["successful_window"]["window"])
    candidate_event_counts, duplicate_event_rows = reconstruct_candidates(root, ledger, meta["successful_window"]["window"])
    reconstructed_candidates = {h for h,n in candidate_event_counts.items() if n >= 2}
    if len(reconstructed_candidates) != meta["candidate_count"]:
        raise ValueError(f"candidate count reconstructed from frozen logs differs: {len(reconstructed_candidates)} vs {meta['candidate_count']}")
    if not set(meta["selected_tx_hashes"]).issubset(reconstructed_candidates):
        raise ValueError("receipt sample includes hashes absent from reconstructed candidate set")
    emissions = Counter(e["emitter"].lower() for r in rows for e in r["events"] if isinstance(e.get("emitter"), str))
    windows = meta["successful_window"]
    pre = [x for x in ledger if x.get("state") == "pre"]
    run = meta["run"]
    raw_manifest = []
    for e in ledger:
        if e.get("state") != "post": continue
        body, digest, path = checked_body(root, e)
        raw_manifest.append({"request_id":e.get("request_id"),"method":e.get("method"),"raw_path":str(path),"raw_sha256":digest,"status_code":e.get("status_code","UNKNOWN"),"error":e.get("error"),"has_result":"result" in body})
    stdout_runs = [json.loads((root / SUCCESS_RUN).read_text()), json.loads((root / "actualstdout/run-2026-10-11T005016.395397+0000.json").read_text())]
    reported_totals = [x.get("task_total_cumulative") for x in stdout_runs]
    chain_ledger_counts = {}
    for chain in ("astar_zkevm", "kroma", "xlayer"):
        q = root / f"ledger/{chain}.jsonl"
        chain_ledger_counts[chain] = sum(json.loads(line).get("state") == "pre" for line in q.read_text().splitlines() if line.strip()) if q.is_file() else "UNKNOWN"
    report = {"chain": "xlayer", "source_is_unaccepted_candidate_delivery": True, "window": windows.get("window"), "candidate_manifest": meta["candidate_manifest"], "candidate_count": meta["candidate_count"], "reconstructed_candidate_count": len(reconstructed_candidates), "candidate_event_duplicate_rows": sum(duplicate_event_rows.values()), "candidate_event_duplicate_tx_count": len(duplicate_event_rows), "sample_denominator": len(rows), "sampled_receipts_with_tx_rpc_body": len(rows), "successful_run": {k: windows.get(k) for k in ("started_utc", "ended_utc", "requests_start_cumulative", "requests_end_cumulative", "requests_this_run", "errors")}, "cumulative_xlayer_requests_from_ledger": len(pre), "cumulative_task_requests_from_all_chain_ledgers": sum(chain_ledger_counts.values()), "per_chain_ledger_pre_counts": chain_ledger_counts, "task_cumulative_requests_reported_by_stdout": reported_totals, "stdout_aggregate_note":"run stdout task_total_cumulative is repeated across chain rows (90 then 762); ledger per-chain pre counts provide the auditable 254 total", "ledger_rows_pre": len(pre), "ledger_rows_post": sum(x.get("state") == "post" for x in ledger), "methods_pre": dict(Counter(x.get("method") for x in pre)), "failed_post": [{"request_id":x.get("request_id"),"method":x.get("method"),"error":x.get("error")} for x in ledger if x.get("state")=="post" and x.get("error")], "event_count": sum(len(r["events"]) for r in rows), "shape_anomaly_count": sum(len(r["shape_anomalies"]) for r in rows), "strict_swap_event_count": sum(e["eventKind"] in ("v2_swap","v3_swap") for r in rows for e in r["events"]), "getlogs_match_count": sum(isinstance(r["getLogs_comparison"],dict) and r["getLogs_comparison"]["result"]=="MATCH" for r in rows), "getlogs_mismatch_count": sum(isinstance(r["getLogs_comparison"],dict) and r["getLogs_comparison"]["result"]=="MISMATCH" for r in rows), "getlogs_unknown_count": sum(isinstance(r["getLogs_comparison"],str) for r in rows), "getlogs_limitation":"only standard-shape V2/V3 Swap logs are compared; request topic filters are not frozen, so block-span coverage is necessary but not sufficient for completeness", "emitter_frequency": dict(emissions.most_common()), "claims": {"pool_identity":"UNKNOWN", "token_identity":"UNKNOWN", "protocol_identity":"UNKNOWN", "bot_identity":"UNKNOWN", "economic_closure":"UNKNOWN", "native_asset":"UNKNOWN", "L1_cost":"UNKNOWN", "USD":"UNKNOWN", "net":"UNKNOWN", "infrastructure":"UNKNOWN", "full_window_failure_rate":"UNKNOWN", "G015":"EVIDENCE_PENDING"}, "source_sha256": {str(p):sha256(p.read_bytes()) for p in [root / LEDGER, root / SUCCESS_RUN, root / "actualstdout/run-2026-10-11T005016.395397+0000.json"]}, "raw_body_sha256_index":raw_manifest}
    out.mkdir(parents=True, exist_ok=True)
    (out / "xlayer_sample_events.json").write_text(json.dumps({"summary":report,"samples":rows},indent=2,sort_keys=True)+"\n")
    with (out / "xlayer_sample_events.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["txHash","blockNumber","transactionIndex","status","receipt_rpc_body","receipt_rpc_sha256","tx_rpc_body","tx_rpc_sha256","event_count","swap_count","transfer_count","events_json","transfers_json","shape_anomalies","getLogs_comparison"]); w.writeheader()
        for r in rows: w.writerow({"txHash":r["txHash"],"blockNumber":r["blockNumber"],"transactionIndex":r["transactionIndex"],"status":r["status"],"receipt_rpc_body":r["receipt_rpc_body"],"receipt_rpc_sha256":r["receipt_rpc_sha256"],"tx_rpc_body":r["tx_rpc_body"],"tx_rpc_sha256":r["tx_rpc_sha256"],"event_count":len(r["events"]),"swap_count":sum(e["eventKind"] in ("v2_swap","v3_swap") for e in r["events"]),"transfer_count":len(r["transfer_observations"]),"events_json":json.dumps(r["events"],sort_keys=True),"transfers_json":json.dumps(r["transfer_observations"],sort_keys=True),"shape_anomalies":len(r["shape_anomalies"]),"getLogs_comparison":json.dumps(r["getLogs_comparison"],sort_keys=True)})
    (out / "summary.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    return report


def main() -> None:
    p=argparse.ArgumentParser(); p.add_argument("--root",type=Path,default=DEFAULT_ROOT); p.add_argument("--out",type=Path,default=DEFAULT_OUT); a=p.parse_args()
    print(json.dumps(audit(a.root,a.out),sort_keys=True))


if __name__ == "__main__": main()
