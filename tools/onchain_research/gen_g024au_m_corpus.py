#!/usr/bin/env python3
"""Build a bounded, offline corpus from original RPC tx/receipt responses."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
DEFAULT_SOURCES = [DATA / "g024ab", DATA / "g024ag", DATA / "g024ae"]
DEFAULT_OUT = DATA / "g024au/out"
DEFAULT_REPAIR_OUT = DATA / "g024au/repair-offline"
HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")
MAX_RAW, MAX_SAMPLES, MAX_FAILED = 1800, 12, 3
TX_METHOD = "eth_getTransactionByHash"
RECEIPT_METHOD = "eth_getTransactionReceipt"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def quantity(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str) and re.fullmatch(r"0x[0-9a-fA-F]+", v):
        return int(v, 16)
    return None


def load_json(path):
    return json.loads(path.read_text())


def _identity_value(value):
    if isinstance(value, str):
        return value.lower()
    return value


def _same_identity(field, left, right):
    if field in ("blockNumber", "transactionIndex"):
        lq, rq = quantity(left), quantity(right)
        return lq == rq if lq is not None and rq is not None else left == right
    return _identity_value(left) == _identity_value(right)


def _namespace(root: Path, ledger: Path, chain):
    # The ledger path and explicit chain label are provenance, never inferred chain IDs.
    return (str(root.resolve()), str(ledger.resolve()), str(chain) if chain not in (None, "") else ledger.stem)


def _ledger_groups(ledger_rows, excluded, ledger_errors):
    groups = defaultdict(list)
    for root, lp, line, row in ledger_rows:
        rid = row.get("request_id")
        if rid is not None:
            groups[(str(root.resolve()), str(lp.resolve()), str(rid))].append((root, lp, line, row))
        else:
            ledger_errors.append({"ledger": str(lp), "line": line, "reason": "request_id_missing"})
    complete = []
    state_counts = Counter()
    for key, rows in groups.items():
        states = [str(item[3].get("state", "UNKNOWN")).lower() for item in rows]
        state_counts.update(states)
        dispatch_states = {"dispatched", "pre"}
        response_states = {"complete", "post"}
        dispatches = [item for item in rows if str(item[3].get("state", "")).lower() in dispatch_states]
        responses = [item for item in rows if str(item[3].get("state", "")).lower() in response_states or
                     any(token in str(item[3].get("state", "")).lower() for token in ("error", "timeout", "recover"))]
        methods = {item[3].get("method") for item in rows if item[3].get("method") is not None}
        chains = {item[3].get("chain") for item in rows if item[3].get("chain") not in (None, "")}
        reason = None
        if len(rows) != 2:
            reason = "unexpected_request_record_count"
        elif len(dispatches) != 1:
            reason = "dispatch_missing_or_duplicate"
        elif len(responses) != 1:
            reason = "response_missing_or_duplicate"
        elif len(methods) > 1:
            reason = "method_conflict"
        elif len(chains) > 1:
            reason = "chain_conflict"
        elif str(responses[0][3].get("state", "")).lower() != "complete" and str(responses[0][3].get("state", "")).lower() != "post":
            reason = "ledger_error_timeout_or_recovered"
            ledger_errors.append({"ledger": str(rows[0][1]), "request_id": key[2], "state": responses[0][3].get("state"), "reason": reason})
        if reason:
            if reason != "ledger_error_timeout_or_recovered":
                excluded.append({"ledger": str(rows[0][1]), "request_id": key[2], "reason": reason})
            continue
        root, lp, line, response = responses[0]
        dispatch = dispatches[0][3]
        # Ledger fields are independent request evidence only when frozen on dispatch.
        req_id = dispatch.get("rpc_id", dispatch.get("jsonrpc_id"))
        req_method = dispatch.get("request_method")
        req_params = dispatch.get("request_params")
        if isinstance(dispatch.get("request"), dict):
            frozen = dispatch["request"]
            req_id = frozen.get("id", req_id)
            req_method = frozen.get("method", req_method)
            req_params = frozen.get("params", req_params)
        request = {"id": req_id, "method": req_method, "params": req_params}
        chain = next(iter(chains)) if chains else lp.stem
        complete.append((root, lp, line, response, dispatch, request, _namespace(root, lp, chain)))
    return complete, state_counts


def _independent_request_binding(body, request, result_hash):
    # Response-body method/params/id are deliberately ignored: they can self-assert intent.
    if request.get("id") is None or request.get("method") not in (TX_METHOD, RECEIPT_METHOD) or not isinstance(request.get("params"), list):
        return "UNKNOWN", "UNKNOWN"
    if not isinstance(body, dict) or body.get("id") != request["id"] or request["method"] not in (TX_METHOD, RECEIPT_METHOD):
        return "UNKNOWN", "UNKNOWN"
    params = request["params"]
    requested_hash = params[0] if params else None
    if isinstance(requested_hash, str) and HASH.fullmatch(requested_hash) and requested_hash.lower() == result_hash.lower():
        return "MATCH", {"method": request["method"], "params": params}
    return "UNKNOWN", {"method": request["method"], "params": params}


def _swap_topics():
    from Crypto.Hash import keccak
    signatures = (
        b"Swap(address,uint256,uint256,uint256,uint256,address)",
        b"Swap(address,address,int256,int256,uint160,uint128,int24)",
    )
    return {"0x" + keccak.new(digest_bits=256, data=sig).hexdigest() for sig in signatures}


def _event_identity(log):
    fields = ("address", "topics", "data", "transactionHash", "blockNumber", "blockHash", "logIndex")
    if not all(field in log and log[field] is not None for field in fields):
        return None, "log_identity_incomplete"
    if not ADDRESS.fullmatch(str(log["address"])) or not isinstance(log["topics"], list) or not log["topics"] or not all(isinstance(t, str) and WORD.fullmatch(t) for t in log["topics"]):
        return None, "log_identity_malformed"
    if not isinstance(log["data"], str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", log["data"]):
        return None, "log_data_malformed"
    if not HASH.fullmatch(str(log["transactionHash"])) or not HASH.fullmatch(str(log["blockHash"])):
        return None, "log_hash_malformed"
    if quantity(log["blockNumber"]) is None or quantity(log["logIndex"]) is None:
        return None, "log_position_malformed"
    ident = (str(log["address"]).lower(), str(log["transactionHash"]).lower(), quantity(log["blockNumber"]),
             str(log["blockHash"]).lower(), quantity(log["logIndex"]))
    return ident, None


def _swap_count(receipt, expected_hash):
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        return 0, ["receipt_logs_missing"]
    topics = _swap_topics()
    swaps, seen, payloads, unknown = 0, set(), {}, []
    for index, log in enumerate(logs):
        if not isinstance(log, dict):
            unknown.append(f"log_{index}_not_object")
            continue
        event_topics = log.get("topics")
        if not isinstance(event_topics, list) or not event_topics or not isinstance(event_topics[0], str) or event_topics[0].lower() not in topics:
            continue
        ident, problem = _event_identity(log)
        if problem:
            unknown.append(f"log_{index}_{problem}")
            continue
        if ident[1] != expected_hash.lower() or ident[2] != quantity(receipt.get("blockNumber")) or ident[3] != str(receipt.get("blockHash", "")).lower():
            unknown.append(f"log_{index}_receipt_identity_mismatch")
            continue
        # V2 data is four words; V3 data is five words. A topic match alone is insufficient.
        # Compare against signature family directly to avoid depending on set iteration.
        from Crypto.Hash import keccak
        v2 = "0x" + keccak.new(digest_bits=256, data=b"Swap(address,uint256,uint256,uint256,uint256,address)").hexdigest()
        expected_len = 2 + (128 if event_topics[0].lower() == v2 else 160) * 2
        if len(event_topics) != 3:
            unknown.append(f"log_{index}_swap_topics_length_invalid")
            continue
        if len(log["data"]) != expected_len:
            unknown.append(f"log_{index}_swap_data_length_invalid")
            continue
        payload = canonical({k: log[k] for k in ("address", "topics", "data")})
        position = ident[1:]  # A log position cannot name two emitters.
        if position in payloads and payloads[position] != payload:
            unknown.append(f"log_{index}_duplicate_identity_payload_conflict")
            return None, unknown
        if ident not in seen:
            seen.add(ident)
            payloads[position] = payload
            swaps += 1
    return swaps, unknown


def _identity_conflicts(tx, receipt):
    conflict = []
    pairs = (("hash", tx.get("hash"), receipt.get("transactionHash")),
             ("blockHash", tx.get("blockHash"), receipt.get("blockHash")),
             ("blockNumber", tx.get("blockNumber"), receipt.get("blockNumber")),
             ("transactionIndex", tx.get("transactionIndex"), receipt.get("transactionIndex")),
             ("from", tx.get("from"), receipt.get("from")), ("to", tx.get("to"), receipt.get("to")))
    for field, left, right in pairs:
        if left is not None and right is not None and not _same_identity(field, left, right):
            conflict.append(field + "_mismatch")
    return conflict


def analyze_sources(sources, out):
    sources = [Path(p).resolve() for p in sources]
    ledgers, raw_candidates, manifests = [], [], []
    for root in sources:
        manifests.extend(sorted(root.glob("*/manifest.json")))
        ledgers.extend(sorted((root / "ledger").glob("*.jsonl")))
        raw_candidates.extend(sorted(p for p in root.rglob("*.body") if "raw" in p.relative_to(root).parts))
    locator_manifest = ROOT / "tools/onchain_research/fixtures/cycle_closure/real_raw_manifest.json"
    if locator_manifest.is_file():
        manifests.append(locator_manifest)
    raw_candidates = sorted(set(p.resolve() for p in raw_candidates))
    scanned_raw = raw_candidates[:MAX_RAW]
    scanned_set = set(scanned_raw)
    input_hashes = {}
    for p in [*manifests, *ledgers, *scanned_raw]:
        if p.is_file():
            input_hashes[str(p.resolve())] = sha(p)

    ledger_rows, ledger_errors, excluded = [], [], []
    ledger_denominator = 0
    for lp in ledgers:
        root = next(r for r in sources if lp.is_relative_to(r))
        try:
            for n, line in enumerate(lp.read_text().splitlines(), 1):
                if not line.strip():
                    continue
                ledger_denominator += 1
                try:
                    row = json.loads(line)
                    if isinstance(row, dict): ledger_rows.append((root, lp, n, row))
                    else: ledger_errors.append({"ledger": str(lp), "line": n, "reason": "ledger_row_not_object"})
                except json.JSONDecodeError:
                    ledger_errors.append({"ledger": str(lp), "line": n, "reason": "ledger_json_invalid"})
        except OSError:
            ledger_errors.append({"ledger": str(lp), "reason": "ledger_unreadable"})
    pairs, ledger_states = _ledger_groups(ledger_rows, excluded, ledger_errors)
    by_result = defaultdict(list)
    methods = Counter()
    for root, lp, line, row, dispatch, request, namespace in pairs:
        methods[row.get("method", "UNKNOWN")] += 1
        method = row.get("method")
        if method not in (TX_METHOD, RECEIPT_METHOD):
            continue
        rel, expected = row.get("raw_path"), row.get("raw_sha256")
        if not rel or not expected:
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "raw_path_or_declared_sha_missing"})
            continue
        body_path = (lp.parent.parent / rel).resolve()
        if body_path not in scanned_set or not body_path.is_file():
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "raw_outside_1800_scan_budget_or_missing"})
            continue
        actual_sha = input_hashes[str(body_path)]
        if actual_sha.lower() != str(expected).lower():
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "declared_body_sha_mismatch"})
            continue
        try: body = load_json(body_path)
        except (OSError, json.JSONDecodeError):
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "body_json_invalid"})
            continue
        obj = body.get("result") if isinstance(body, dict) else None
        if not isinstance(obj, dict):
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "body_result_not_object"})
            continue
        key_name = "hash" if method == TX_METHOD else "transactionHash"
        txhash = obj.get(key_name)
        if not isinstance(txhash, str) or not HASH.fullmatch(txhash):
            excluded.append({"ledger": str(lp), "line": line, "request_id": row.get("request_id"), "reason": "result_tx_hash_missing_or_invalid"})
            continue
        request_binding, intent = _independent_request_binding(body, request, txhash)
        if request.get("method") != method:
            request_binding, intent = "UNKNOWN", "UNKNOWN"
        result_key = (*namespace, method, txhash.lower())
        by_result[result_key].append({"source_root": str(root), "chain_namespace": namespace[2], "ledger_path": str(lp),
            "ledger_sha256": input_hashes[str(lp)], "line": line, "request_id": row.get("request_id"), "method": method,
            "body_path": str(body_path), "body_sha256": actual_sha, "result": obj,
            "intent": intent, "request_binding": request_binding})

    unique, conflicts = {}, set()
    for key, rows in by_result.items():
        values = {canonical(r["result"]) for r in rows}
        if len(values) != 1:
            conflicts.add(key)
            excluded.append({"source_root": key[0], "ledger": key[1], "chain_namespace": key[2], "method": key[3], "tx_hash": key[4], "reason": "conflicting_original_results"})
        else:
            unique[key] = rows
    tx_keys = {k[:-2] + (k[-1],) for k in unique if k[3] == TX_METHOD}
    receipt_keys = {k[:-2] + (k[-1],) for k in unique if k[3] == RECEIPT_METHOD}
    candidates = []
    for base in sorted(tx_keys & receipt_keys):
        txkey = (*base[:-1], TX_METHOD, base[-1])
        receiptkey = (*base[:-1], RECEIPT_METHOD, base[-1])
        txrows, rrrows = unique[txkey], unique[receiptkey]
        tx, receipt = txrows[0]["result"], rrrows[0]["result"]
        contradiction = _identity_conflicts(tx, receipt)
        if contradiction:
            excluded.append({"tx_hash": base[-1], "source_root": base[0], "ledger": base[1], "reason": "identity_contradiction:" + ",".join(contradiction)})
            continue
        status = quantity(receipt.get("status"))
        swaps, event_unknown = _swap_count(receipt, base[-1])
        if swaps is None:
            excluded.append({"tx_hash": base[-1], "reason": "duplicate_log_identity_payload_conflict", "details": event_unknown})
            continue
        if event_unknown:
            excluded.append({"tx_hash": base[-1], "reason": "event_identity_or_shape_unknown", "details": event_unknown})
            continue
        kind = "failed" if status == 0 else "ordinary_swap_candidate" if status == 1 and swaps == 1 else "multi_swap_candidate" if status == 1 and swaps >= 2 else None
        if kind:
            candidates.append({"hash": base[-1], "tx": tx, "receipt": receipt, "txrows": txrows, "rrrows": rrrows,
                               "status": status, "swaps": swaps, "kind": kind, "event_unknown": event_unknown,
                               "namespace": {"source_root": base[0], "ledger_path": base[1], "chain": base[2]}})

    selected = []
    for kind, limit in (("failed", MAX_FAILED), ("ordinary_swap_candidate", MAX_SAMPLES), ("multi_swap_candidate", MAX_SAMPLES)):
        group = [c for c in candidates if c["kind"] == kind]
        take = min(limit, max(0, MAX_SAMPLES - len(selected)), len(group))
        selected.extend(group[:take])
        for c in group[take:]: excluded.append({"tx_hash": c["hash"], "reason": "failed_example_cap_3" if kind == "failed" and take >= MAX_FAILED else "sample_cap_12"})
    candidates = selected

    m_sha = sha(ROOT / "tools/onchain_research/cycle_closure.py")
    fixtures, diagnostics = [], []
    for i, c in enumerate(candidates, 1):
        txref, rrref = c["txrows"][0], c["rrrows"][0]
        sample_id = f"sample-{i:02d}"
        provenance = {}
        for kind, rows, ref in (("tx", c["txrows"], txref), ("receipt", c["rrrows"], rrref)):
            provenance[kind] = {"original_rpc_body_path": ref["body_path"], "body_sha256": ref["body_sha256"], "json_pointer": "/result",
                "ledger_path": ref["ledger_path"], "ledger_sha256": ref["ledger_sha256"], "request_id": ref["request_id"],
                "source_root": ref["source_root"], "chain_namespace": ref["chain_namespace"], "request_intent": ref["intent"],
                "request_binding": ref["request_binding"], "result_deep_compare": "DEEP_MATCHED_SCANNED_DUPLICATE_ORIGINALS" if len(rows) > 1 else "NOT_USED_NO_SCANNED_DUPLICATE_CANDIDATE",
                "additional_identical_locators": [{"body_path": r["body_path"], "body_sha256": r["body_sha256"], "ledger_path": r["ledger_path"], "request_id": r["request_id"]} for r in rows[1:]]}
        receipt = c["receipt"]
        fixture = {"sample_id": sample_id, "classification": c["kind"], "tx": c["tx"], "receipt": receipt,
            "provenance": provenance, "facts": {"tx_hash": c["hash"], "status": c["status"],
                "block_hash": receipt.get("blockHash", "UNKNOWN"), "block_number": receipt.get("blockNumber", "UNKNOWN"),
                "transaction_index": receipt.get("transactionIndex", "UNKNOWN"), "from": c["tx"].get("from", "UNKNOWN"),
                "to": c["tx"].get("to", "UNKNOWN"), "standard_swap_shape_count": c["swaps"],
                "event_identity_unknown": c["event_unknown"]},
            "namespace": c["namespace"], "scope_unknown": ["native", "internal_transfers", "L1", "FX", "economic_net_profit", "pool_identity", "protocol_identity", "actor_profit"]}
        fixtures.append(fixture)
        diagnostics.append({"sample_id": sample_id, "tx_hash": c["hash"], "analysis": cycle_closure.analyze(c["tx"], c["receipt"]),
            "cycle_closure_sha256": m_sha, "interpretation": "diagnostic only; observed Swap logs do not establish a real asset cycle or profit"})

    kinds = Counter(x["classification"] for x in fixtures)
    tested = {k: "TESTED" if kinds[k] else "NOT_TESTED" for k in ("failed", "ordinary_swap_candidate", "multi_swap_candidate")}
    summary = {"purpose": "future public-M input corpus only; not source-generation acceptance or M finalaccept",
        "source_roots": [str(x) for x in sources], "raw_file_denominator": len(raw_candidates), "raw_scan_budget": MAX_RAW,
        "raw_files_scanned": len(scanned_raw), "raw_files_not_scanned": max(0, len(raw_candidates)-len(scanned_raw)),
        "ledger_paths": [str(x) for x in ledgers], "ledger_row_denominator": ledger_denominator, "ledger_rows_parsed": len(ledger_rows),
        "ledger_state_counts": dict(ledger_states), "dispatched_method_counts": dict(methods), "candidate_pairs": len(tx_keys & receipt_keys),
        "selected_samples": len(fixtures), "failed_cap": MAX_FAILED, "sample_cap": MAX_SAMPLES,
        "selection": "stratified failed, ordinary, multi-Swap; one event per full identity; max 3 failed and 12 total",
        "category_coverage": tested, "unbound_or_excluded_count": len(excluded)+len(ledger_errors), "unbound_or_excluded": excluded+ledger_errors,
        "unscanned_or_unbound_scope": "Raw files beyond 1800 are NOT_SCANNED; request intent without independent frozen request fields is UNKNOWN; no extrapolation.",
        "replica_comparison": "deep comparison performed only for scanned, SHA-verified originals; no unread replica is claimed compared",
        "real_asset_cycle": "UNKNOWN/NOT_TESTED; no complete independent asset and fund-flow evidence supplied",
        "cycle_closure": "unchanged analyze(tx, receipt), diagnostic only", "cycle_closure_sha256": m_sha,
        "economics": {k: "UNKNOWN" for k in ("native", "internal", "L1", "FX", "economic_net_profit")}}
    out.mkdir(parents=True, exist_ok=True)
    for name, obj in (("fixtures.json", fixtures), ("diagnostics.json", diagnostics)):
        (out/name).write_text(json.dumps(obj, indent=2, sort_keys=True)+"\n")
    (out/"fixture_manifest.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
    outputs = [out/n for n in ("fixture_manifest.json", "fixtures.json", "diagnostics.json")]
    (out/"sha256.json").write_text(json.dumps({"generator_sha256": sha(Path(__file__)), "inputs": [{"path": p, "sha256": h} for p,h in sorted(input_hashes.items())], "outputs": {p.name: sha(p) for p in outputs}}, indent=2, sort_keys=True)+"\n")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, action="append", help="repeat for bounded source roots")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--repair-offline", action="store_true", help="write repaired output to the independent repair-offline directory")
    p.add_argument("--repair-out", type=Path, default=DEFAULT_REPAIR_OUT)
    a = p.parse_args()
    out = a.repair_out if a.repair_offline else a.out
    result = analyze_sources(a.source or DEFAULT_SOURCES, out)
    keys = ("raw_file_denominator", "raw_scan_budget", "raw_files_scanned", "raw_files_not_scanned", "ledger_row_denominator", "candidate_pairs", "selected_samples", "category_coverage", "unbound_or_excluded_count", "real_asset_cycle", "cycle_closure_sha256")
    concise = {k: result[k] for k in keys}
    concise["output_dir"] = str(out)
    print(json.dumps(concise, sort_keys=True))


if __name__ == "__main__":
    main()
