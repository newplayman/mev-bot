#!/usr/bin/env python3
"""Bounded, offline provenance audit and replay for the frozen G024BD batch."""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
OUT = DATA / "g024bd/out"
CHAINS = ("arbitrum", "linea", "mantle")
MAX_INPUTS, MAX_PAIRS, PER_CHAIN, EXAMPLES = 250, 90, 30, 3
sys.path.insert(0, str(ROOT))
from tools.onchain_research.gen_g024bc_frozen_replay import SourceReader, hx
from tools.onchain_research import cycle_closure as m
from tools.onchain_research import gen_g024ba_real_fixture as ba


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def pointer(value, ptr):
    if not isinstance(ptr, str) or not ptr.startswith("/"):
        raise ValueError("invalid JSON pointer")
    for part in ptr[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def admit_original(expected_sha, actual_sha, ledger_row, original, copied):
    """A copy can only corroborate an independently located, SHA-bound original."""
    if not expected_sha or expected_sha != actual_sha:
        return False, "expected_sha_missing_or_mismatch"
    if not isinstance(ledger_row, dict) or not ledger_row.get("raw_rel_path"):
        return False, "original_locator_missing"
    if not isinstance(original, dict) or not isinstance(copied, dict) or original != copied:
        return False, "copy_differs_from_original_body"
    return True, "body_equal_request_intent_unknown"


def pair_namespace(chain, tx_hash, block_hash, block_number, tx_index):
    return (chain, str(tx_hash).lower(), str(block_hash).lower(),
            str(block_number).lower(), str(tx_index).lower())


def _relpath(row):
    return row.get("raw_rel_path") or row.get("raw_path")


def _walk_pointer(value, ptr):
    try:
        return pointer(value, ptr)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _load_ledger(reader, path):
    raw = reader.read(path)
    if raw is None:
        return [], []
    rows, invalid = [], []
    for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        try:
            item = json.loads(line)
        except ValueError:
            invalid.append(line_no)
            continue
        if isinstance(item, dict):
            item = dict(item)
            item["_line"] = line_no
            rows.append(item)
    reader.parsed.add(reader.key(path))
    return rows, invalid


def _body(reader, root, row, chain):
    rel = _relpath(row)
    if not rel:
        return None
    base = (root / "g024b").resolve()
    path = (base / rel).resolve()
    if not path.is_relative_to(base):
        return None
    raw = reader.read(path)
    if raw is None:
        return None
    actual, expected = sha(raw), row.get("raw_sha256")
    try:
        obj = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        obj = None
    reader.parsed.add(reader.key(path))
    return {"path": path, "body": obj, "actual_sha": actual,
            "expected_sha": expected, "sha_match": bool(expected and expected == actual),
            "row": row, "chain": chain}


def _row_admissible(item, chain_rows):
    row, body = item["row"], item["body"]
    if not item["sha_match"] or row.get("status_code") != 200:
        return False
    if row.get("error") or not isinstance(body, dict) or "error" in body:
        return False
    if not isinstance(body.get("result"), (dict, list)):
        return False
    # Original dispatch/response attempt_id must agree; restart collisions stay isolated.
    attempt = row.get("attempt_id")
    same = [r for r in chain_rows if str(r.get("attempt_id")) == str(attempt)]
    pre = [r for r in same if r.get("utc_before_dispatch") and not _relpath(r)]
    post = [r for r in same if _relpath(r)]
    return bool(attempt and len(pre) == 1 and len(post) == 1 and
                pre[0].get("chain") == row.get("chain") and pre[0].get("method") == row.get("method"))


def _canonical_tx(tx, receipt):
    keys = ("hash", "blockHash", "blockNumber", "transactionIndex", "from", "to")
    if not isinstance(tx, dict) or not isinstance(receipt, dict):
        return False, "tx_or_receipt_not_object"
    for key in keys:
        left = tx.get(key) or (tx.get("transactionHash") if key == "hash" else None)
        right = receipt.get(key) or (receipt.get("transactionHash") if key == "hash" else None)
        if left is None or right is None:
            return False, f"{key}_missing"
        if str(left).lower() != str(right).lower():
            return False, f"{key}_mismatch"
    return True, "all_identity_fields_match"


def _pair_identity(chain, tx):
    return pair_namespace(chain, tx.get("hash"), tx.get("blockHash"),
                          tx.get("blockNumber"), tx.get("transactionIndex"))


def _replay(chain, tx, receipt):
    try:
        analysis = m.analyze(tx, receipt, chain=chain)
        flows = ba.independent_flows(tx, receipt)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        return {"classification": "UNKNOWN", "reason": f"flow_parse_{type(exc).__name__}"}
    actors = {}
    qualifying = []
    for actor, tokens in flows.items():
        actors[actor] = {token: {"gross_in": vals["in"], "gross_out": vals["out"], "delta": vals["delta"]}
                         for token, vals in tokens.items()}
        for token, vals in tokens.items():
            if (vals["in"] > 0 and vals["out"] > 0 and vals["delta"] > 0 and
                    all(other["delta"] == 0 for asset, other in tokens.items() if asset != token)):
                qualifying.append({"actor": actor, "asset": token})
    strict = (analysis.get("observed_token_cycle") is True and
              hx(receipt.get("status")) == 1 and
              analysis.get("swap_event_count", 0) >= 2 and len(qualifying) == 1 and
              ba._m_matches_independent(analysis, flows))
    # A positive requires M and BA independent integer flows to agree exactly.
    positive = strict and ba._positive(analysis, flows)
    gas_used, gas_price = hx(receipt.get("gasUsed")), hx(receipt.get("effectiveGasPrice"))
    fee = {"status": "KNOWN_WEI_ONLY" if gas_used is not None and gas_price is not None else "UNKNOWN",
           "gas_used": gas_used, "effective_gas_price_wei": gas_price,
           "fee_wei": gas_used * gas_price if gas_used is not None and gas_price is not None else "UNKNOWN"}
    return {"classification": "observable_positive" if positive else "UNKNOWN",
            "qualifying_actor_asset": qualifying if positive else [], "actor_asset_flows": actors,
            "decision_reason": "observable_positive" if positive else
                ("receipt_not_successful" if hx(receipt.get("status")) != 1 else
                 "independent_flow_crosscheck_mismatch" if not ba._m_matches_independent(analysis, flows)
                 else "strict_flow_gates_not_met"),
            "swap_event_count": analysis.get("swap_event_count", 0),
            "strict_flow_gate": bool(strict), "flow_crosscheck": "MATCH" if ba._m_matches_independent(analysis, flows) else "UNKNOWN",
            "unknown_reasons": analysis.get("unknown_reasons", []),
            "evidence_errors": analysis.get("evidence_errors", []),
            "fees": fee, "same_to": {"status": "SAMPLE_ONLY", "full_window_count": "UNKNOWN"},
            "full_economics": "UNKNOWN", "net_fx": "UNKNOWN"}


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    reader = SourceReader(MAX_INPUTS)
    ledger_path = DATA / "g024b/ledger/rpc_attempt_ledger.jsonl"
    rows, invalid_lines = _load_ledger(reader, ledger_path)
    by_chain = {c: [r for r in rows if r.get("chain") == c] for c in CHAINS}
    files = {c: sorted(p for p in (DATA / f"g024b/{c}").rglob("*") if p.is_file())
             for c in CHAINS}
    candidate_bodies = {c: [] for c in CHAINS}
    source_rows = {c: [] for c in CHAINS}
    # Scan every fixed chain file through the shared cache gate; ledger-bound paths
    # are then resolved from the same cache, so each physical input counts once.
    for c in CHAINS:
        for p in files[c]:
            raw = reader.read(p)
            if raw is None:
                continue
            try:
                obj = json.loads(raw)
                reader.parsed.add(reader.key(p))
            except (ValueError, UnicodeDecodeError):
                obj = None
            candidate_bodies[c].append({"locator": str(p), "sha256": sha(raw),
                                        "body": obj, "expected_sha256": "MISSING"})
        for row in by_chain[c]:
            rel = _relpath(row)
            if not rel:
                continue
            item = _body(reader, DATA, row, c)
            if item is None:
                continue
            source_rows[c].append(item)

    # Build response candidates only from original ledger rows with independently
    # matching raw SHA; reject attempt-id restarts/duplicates and body-level errors.
    pair_results, replay_items = [], []
    pair_budget = MAX_PAIRS
    for chain in CHAINS:
        grouped = defaultdict(list)
        for item in source_rows[chain]:
            grouped[str(item["row"].get("attempt_id", "UNKNOWN"))].append(item)
        txs, receipts, blocks = [], [], []
        rejection_counts = Counter()
        for attempt_id, items in grouped.items():
            # attempt ids can restart; ambiguous same-id rows are not allowed to bind.
            valid = [x for x in items if _row_admissible(x, by_chain[chain])]
            if len(items) != 1 or len(valid) != 1:
                rejection_counts["attempt_id_duplicate_or_invalid"] += 1
                continue
            item = valid[0]
            method = item["row"].get("method")
            result = item["body"]["result"]
            if method == "eth_getBlockByNumber" and isinstance(result, dict):
                transactions = result.get("transactions")
                if isinstance(transactions, list):
                    blocks.append(item)
                    for index, tx in enumerate(transactions):
                        if isinstance(tx, dict):
                            txs.append((item, f"/result/transactions/{index}", tx))
            elif method == "eth_getTransactionByHash" and isinstance(result, dict):
                txs.append((item, "/result", result))
            elif method == "eth_getTransactionReceipt" and isinstance(result, dict):
                receipts.append((item, "/result", result))
        by_hash_tx, by_hash_receipt = defaultdict(list), defaultdict(list)
        for item, ptr, tx in txs:
            th = tx.get("hash") or tx.get("transactionHash")
            if th:
                by_hash_tx[str(th).lower()].append((item, ptr, tx))
        for item, ptr, receipt in receipts:
            rh = receipt.get("transactionHash") or receipt.get("hash")
            if rh:
                by_hash_receipt[str(rh).lower()].append((item, ptr, receipt))
        def identity_fields(value):
            return tuple(str(value.get(k, "")).lower() for k in
                         ("hash", "blockHash", "blockNumber", "transactionIndex"))
        conflicting_tx = {h for h, matches in by_hash_tx.items()
                          if len({identity_fields(t) for _, _, t in matches}) > 1}
        conflicting_receipt = {h for h, matches in by_hash_receipt.items()
                               if len({(str(r.get("transactionHash", r.get("hash", ""))).lower(),
                                        str(r.get("blockHash", "")).lower(),
                                        str(r.get("blockNumber", "")).lower(),
                                        str(r.get("transactionIndex", "")).lower())
                                       for _, _, r in matches}) > 1}
        consumed = set()
        hash_join_pairs = sum(len(matches) * len(by_hash_receipt.get(txhash, []))
                              for txhash, matches in by_hash_tx.items())
        attempted = 0
        for txhash, txmatches in by_hash_tx.items():
            for tx_item, tx_ptr, tx in txmatches:
                receipt_matches = by_hash_receipt.get(txhash, [])
                for rec_item, rec_ptr, receipt in receipt_matches:
                    if pair_budget <= 0 or attempted >= PER_CHAIN:
                        break
                    attempted += 1
                    pair_budget -= 1
                    good, reason = _canonical_tx(tx, receipt)
                    if txhash in conflicting_tx or txhash in conflicting_receipt:
                        good, reason = False, "transaction_or_receipt_hash_conflict"
                    identity = _pair_identity(chain, tx)
                    key = tuple(identity)
                    if key in consumed:
                        good, reason = False, "duplicate_namespace_hash_block_index"
                    consumed.add(key)
                    entry = {"chain": chain, "identity": list(identity),
                             "tx_locator": str(tx_item["path"]), "tx_sha256": tx_item["actual_sha"],
                             "tx_expected_sha256": tx_item["expected_sha"], "tx_pointer": tx_ptr,
                             "receipt_locator": str(rec_item["path"]), "receipt_sha256": rec_item["actual_sha"],
                             "receipt_expected_sha256": rec_item["expected_sha"], "receipt_pointer": rec_ptr,
                             "method": tx_item["row"].get("method"),
                             "tx_ledger_line": tx_item["row"].get("_line"),
                             "receipt_ledger_line": rec_item["row"].get("_line"),
                             "request_id": "UNKNOWN", "request_intent": "UNKNOWN",
                             "provenance_status": "SHA_MATCH_BODY_OBSERVED_INTENT_UNKNOWN",
                             "identity_status": reason if good else reason}
                    if good:
                        replay = _replay(chain, tx, receipt)
                        entry["replay"] = replay
                        replay_items.append(entry)
                    else:
                        rejection_counts[reason] += 1
                    pair_results.append(entry)
                if pair_budget <= 0 or attempted >= PER_CHAIN:
                    break
        if len(pair_results) > MAX_PAIRS:
            pair_results = pair_results[:MAX_PAIRS]
        if attempted == 0 and hash_join_pairs == 0:
            rejection_counts["no_sha_bound_identity_match"] += 1
        pair_results.append({"chain_summary": chain, "pairs_scanned": attempted,
                             "hash_join_pairs": hash_join_pairs,
                             "not_scanned_pairs": max(0, hash_join_pairs - attempted),
                             "cartesian_tx_receipt_candidates": len(txs) * len(receipts),
                             "block_transactions": len(txs), "receipt_bodies": len(receipts),
                             "original_fullblocks": len(blocks),
                             "independent_pairs": sum(x.get("chain") == chain and
                                 x.get("identity_status") == "all_identity_fields_match"
                                 for x in pair_results),
                             "rejections": dict(sorted(rejection_counts.items()))})

    # Clear, stable summaries for all three priority chains.
    chain_pairs = {c: next(x for x in pair_results if x.get("chain_summary") == c)
                   for c in CHAINS}
    coverage_chains = {}
    for c in CHAINS:
        s = chain_pairs[c]
        positives = [x for x in replay_items if x.get("chain") == c and
                     x.get("replay", {}).get("classification") == "observable_positive"]
        candidates = [x for x in candidate_bodies[c] if isinstance(x["body"], dict)]
        coverage_chains[c] = {"ledger_pre_post_rows": len(by_chain[c]),
            "body_files_read": sum(x["locator"] in reader.inputs for x in candidate_bodies[c]),
            "candidate_bodies_parsed": len(candidates), "pairs_scanned": s["pairs_scanned"],
            "independent_pairs": s["independent_pairs"],
            "hash_join_pairs": s["hash_join_pairs"], "not_scanned_pairs": s["not_scanned_pairs"],
            "observable_positive": len(positives), "positive_examples": len(positives[:EXAMPLES]),
            "full_economics": "UNKNOWN", "net_fx": "UNKNOWN",
            "source_status": "OBSERVED_SHA_BOUND_PAIRS" if s["independent_pairs"] else "UNKNOWN",
            "source_locator_count": len(files[c]), "source_locators": [str(p) for p in files[c]],
            "rejections": s["rejections"]}

    # Ledger denominator is separated from parsed successful bodies; summaries never
    # use raw directory counts as proof of valid source responses.
    admission_chains = {}
    for c in CHAINS:
        rows_c = by_chain[c]
        expected_by_path = defaultdict(set)
        for row in rows_c:
            rel = _relpath(row)
            if rel:
                resolved = ((DATA / "g024b" / rel).resolve())
                if resolved.is_relative_to((DATA / "g024b").resolve()):
                    expected_by_path[str(resolved)].add(row.get("raw_sha256") or "MISSING")
        linked = []
        for item in source_rows[c]:
            row = item["row"]
            linked.append({"ledger_line": row["_line"], "attempt_id": row.get("attempt_id", "UNKNOWN"),
                "method": row.get("method", "UNKNOWN"), "status_code": row.get("status_code", "UNKNOWN"),
                "error": row.get("error") or "UNKNOWN", "locator": str(item["path"]),
                "expected_sha256": item["expected_sha"] or "MISSING", "actual_sha256": item["actual_sha"],
                "sha_match": item["sha_match"], "response_id": item["body"].get("id", "UNKNOWN")
                    if isinstance(item["body"], dict) else "UNKNOWN",
                "result_pointer": "/result" if isinstance(item["body"], dict) and "result" in item["body"] else "UNKNOWN",
                "request_id": "UNKNOWN", "request_intent": "UNKNOWN",
                "raw_error": bool(isinstance(item["body"], dict) and "error" in item["body"])})
        admission_chains[c] = {"ledger_locator": str(ledger_path),
            "source_locators": [str(p) for p in files[c]], "ledger_rows_pre_and_post": len(rows_c),
            "pre_dispatch_rows": sum(bool(r.get("utc_before_dispatch")) for r in rows_c),
            "post_response_rows": sum(bool(_relpath(r)) for r in rows_c),
            "raw_sha_expected_rows": sum(bool(r.get("raw_sha256")) for r in rows_c),
            "request_id_rows": 0, "request_params_intent": "UNKNOWN",
            "linked_bodies": linked,
            "source_files": [{"locator": str(p.resolve()),
                "actual_sha256": reader.inputs.get(reader.key(p), "NOT_SCANNED"),
                "ledger_expected_sha256": sorted(expected_by_path.get(str(p.resolve()), {"MISSING"})),
                "expected_sha_status": ("AVAILABLE" if expected_by_path.get(str(p.resolve())) and
                    expected_by_path[str(p.resolve())] != {"MISSING"} else "MISSING")}
                for p in files[c]],
            "source_status": coverage_chains[c]["source_status"]}
    # Leave comparator locators unscanned: it is optional and never contributes to coverage.
    comparator_dir = DATA / "g024/arbitrum"
    comparator_locators = [str(p) for p in sorted(comparator_dir.rglob("*")) if p.is_file()] if comparator_dir.exists() else []
    not_scanned = list(reader.not_scanned)
    known = set(reader.raw)
    for c in CHAINS:
        for p in files[c]:
            if reader.key(p) not in known and not any(x.get("locator") == reader.key(p) for x in not_scanned):
                not_scanned.append({"locator": reader.key(p), "reason": "NOT_SCANNED_input_budget"})
    manifest = {"input_sha256": dict(sorted(reader.inputs.items())),
        "read_count": len(reader.raw), "parsed_count": len(reader.parsed),
        "not_scanned": not_scanned, "outputs": {}}
    admission = {"chains": admission_chains, "comparator_locators_not_scanned": comparator_locators,
        "ledger_invalid_lines": invalid_lines, "actual_reads": list(sorted(reader.inputs)),
        "read_count": len(reader.raw), "read_budget": MAX_INPUTS,
        "not_scanned": not_scanned,
        "policy": "Offline only; all fixed raw, ledger and derived inputs pass cached SourceReader before read/parse.",
        "request_truth": "UNKNOWN: original ledger params_summary does not preserve independent request params/id."}
    replay_output = {"pairs": pair_results,
        "positive_examples": [x for x in replay_items if x.get("replay", {}).get("classification") == "observable_positive"][:EXAMPLES]}
    coverage = {"priority_chains": coverage_chains,
        "limits": {"max_inputs": MAX_INPUTS, "max_pairs_total": MAX_PAIRS,
                   "max_pairs_per_chain": PER_CHAIN, "max_examples_per_chain": EXAMPLES},
        "unsupported_logs": "Preserved and surfaced by analyzer; they prevent stronger closure claims.",
        "fees": "Malformed fees UNKNOWN; same-to evidence SAMPLE_ONLY; no gas-to-USD conversion.",
        "full_economics": "UNKNOWN", "net_fx": "UNKNOWN",
        "BB_regression": "Regression-only; existing BB positives are not counted in G024BD coverage."}
    outputs = {"admission_matrix.json": admission, "replay_pairs.json": replay_output,
               "coverage_and_gaps.json": coverage}
    for name, value in outputs.items():
        (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    for name in outputs:
        manifest["outputs"][name] = sha((OUT / name).read_bytes())
    summary = {"out": str(OUT), "read_count": len(reader.raw), "parsed_count": len(reader.parsed),
        "chains": {c: {"ledger_pre_post_rows": len(by_chain[c]),
            "pairs_scanned": chain_pairs[c]["pairs_scanned"],
            "independent_pairs": chain_pairs[c]["independent_pairs"],
            "observable_positive": coverage_chains[c]["observable_positive"]} for c in CHAINS},
        "not_scanned": len(not_scanned)}
    stdout = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    (OUT / "stdout.txt").write_text(stdout)
    manifest["outputs"]["stdout.txt"] = sha(stdout.encode())
    (OUT / "inputoutputSHAmanifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False))
    return admission


if __name__ == "__main__":
    run()
