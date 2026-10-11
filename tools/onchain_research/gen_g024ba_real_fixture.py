#!/usr/bin/env python3
"""Validate a bounded set of frozen real tx/receipt fixtures, offline."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure as m  # noqa: E402

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
INDEXES = (
    DATA / "g024au/parent-review2/main-replay/fixtures.json",
    DATA / "g024av/parent-review2/main-replay/fixtures.json",
)
OUT = DATA / "g024ba/out"
MAX_FILES, MAX_PAIRS, MAX_FIXTURES = 400, 150, 3
TRANSFER = m.TRANSFER
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def transfer_topic() -> str:
    k = keccak.new(digest_bits=256)
    k.update(b"Transfer(address,address,uint256)")
    return "0x" + k.hexdigest()


def pair_sha(tx, receipt) -> str:
    raw = json.dumps({"tx": tx, "receipt": receipt}, sort_keys=True,
                     separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def pointer(value, ptr):
    if not isinstance(ptr, str) or not ptr.startswith("/"):
        raise ValueError("invalid JSON pointer")
    for part in ptr[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def transfer_rows(receipt):
    """Return strictly decoded receipt Transfer entries with original locators."""
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        raise ValueError("receipt logs missing or invalid")
    rows = []
    for ordinal, log in enumerate(logs):
        topics = log.get("topics") if isinstance(log, dict) else None
        if not isinstance(topics, list) or not topics or not isinstance(topics[0], str):
            continue
        if topics[0].lower() != TRANSFER.lower():
            continue
        if (not ADDR.fullmatch(str(log.get("address", ""))) or len(topics) != 3
                or not all(isinstance(t, str) and WORD.fullmatch(t) for t in topics)
                or any(t[2:26].lower() != "0" * 24 for t in topics[1:])
                or not isinstance(log.get("data"), str) or not WORD.fullmatch(log["data"])):
            raise ValueError(f"malformed Transfer log at ordinal {ordinal}")
        rows.append({"token": log["address"].lower(), "from": "0x" + topics[1][-40:].lower(),
                     "to": "0x" + topics[2][-40:].lower(), "amount": int(log["data"], 16),
                     "ordinal": ordinal, "logIndex": log.get("logIndex")})
    return rows


def independent_flows(tx, receipt):
    actors = {str(tx.get("from", "")).lower(), str(tx.get("to", "")).lower()} - {""}
    flows = {a: {} for a in sorted(actors)}
    for row in transfer_rows(receipt):
        for actor in actors:
            if actor not in (row["from"], row["to"]):
                continue
            item = flows[actor].setdefault(row["token"], {"out": 0, "in": 0, "log_indices": []})
            if row["from"] == actor:
                item["out"] += row["amount"]
                item["log_indices"].append(row["logIndex"] if row["logIndex"] is not None else row["ordinal"])
            if row["to"] == actor:
                item["in"] += row["amount"]
                item["log_indices"].append(row["logIndex"] if row["logIndex"] is not None else row["ordinal"])
    for tokens in flows.values():
        for x in tokens.values():
            x["delta"] = x["in"] - x["out"]
    return flows


def _ledger_request_binding(ledger_path, expected_sha, body_path, method):
    """Bind raw body to a completed ledger row and its dispatch; intent stays unknown."""
    rows = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    raw_rel = None
    try:
        raw_rel = str(body_path.resolve().relative_to(ledger_path.resolve().parents[1]))
    except ValueError:
        raw_rel = body_path.name
    complete = [r for r in rows if r.get("state") == "complete" and r.get("method") == method
                and r.get("raw_sha256") == expected_sha and r.get("raw_path") in (raw_rel, body_path.name)]
    if len(complete) != 1 or not complete[0].get("request_id"):
        return {"status": "UNKNOWN", "reason": "independent_request_id_or_unique_ledger_match_missing"}
    row = complete[0]
    dispatched = [r for r in rows if r.get("request_id") == row["request_id"] and r.get("state") == "dispatched"]
    if len(dispatched) != 1:
        return {"status": "UNKNOWN", "reason": "unique_dispatch_record_missing", "request_id": row["request_id"]}
    return {"status": "BOUND_RESPONSE_REQUEST_INTENT_UNKNOWN", "request_id": row["request_id"],
            "method": method, "raw_sha256": expected_sha, "raw_path": row.get("raw_path"),
            "dispatch_state": "dispatched", "dispatch_request_fields": {
                k: dispatched[0].get(k) for k in ("rpc_id", "jsonrpc_id", "request_method", "request_params")
                if dispatched[0].get(k) is not None}}


def verify_pair(index_path, row):
    provenance = row.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("fixture provenance missing")
    result = {}
    for kind, method in (("tx", "eth_getTransactionByHash"), ("receipt", "eth_getTransactionReceipt")):
        bind = provenance.get(kind)
        if not isinstance(bind, dict):
            raise ValueError(f"{kind} provenance missing")
        required = ("original_rpc_body_path", "body_sha256", "json_pointer", "ledger_path", "ledger_sha256")
        if any(not bind.get(k) for k in required):
            raise ValueError(f"{kind} expected SHA / locator missing")
        body, ledger = Path(bind["original_rpc_body_path"]), Path(bind["ledger_path"])
        if sha(body) != bind["body_sha256"]:
            raise ValueError(f"{kind} original body SHA mismatch")
        if sha(ledger) != bind["ledger_sha256"]:
            raise ValueError(f"{kind} ledger SHA mismatch")
        original = pointer(json.loads(body.read_text()), bind["json_pointer"])
        if original != row.get(kind):
            raise ValueError(f"{kind} copied result differs from original JSON pointer")
        result[kind] = {"body_path": str(body), "body_sha256": bind["body_sha256"],
                        "json_pointer": bind["json_pointer"], "ledger_path": str(ledger),
                        "ledger_sha256": bind["ledger_sha256"],
                        "ledger_locator": _ledger_request_binding(ledger, bind["body_sha256"], body, method)}
    return result


def _m_matches_independent(result, flows):
    # M exposes the sender/recipient actor ledgers under actors.{from,to}.gross_raw.
    m_actors = result.get("actors", {})
    for actor, tokens in flows.items():
        labels = [label for label in ("from", "to") if result.get("tx_" + label, "").lower() == actor]
        m_tokens = m_actors.get(labels[0], {}).get("gross_raw", {}) if labels else {}
        for token, v in tokens.items():
            mv = m_tokens.get(token)
            if mv is None or any(int(mv[k]) != v[k] for k in ("out", "in", "delta")):
                return False
        for token, mv in m_tokens.items():
            if token.startswith("native:"):
                continue
            iv = tokens.get(token, {"out": 0, "in": 0, "delta": 0})
            if any(int(mv[k]) != iv[k] for k in ("out", "in", "delta")):
                return False
    return True


def _positive(result, flows):
    if result.get("observed_token_cycle") is not True or result.get("swap_event_count", 0) < 2:
        return False
    dust = {}  # M's existing default: zero raw token units.
    for actor, tokens in flows.items():
        qualifying = [t for t, f in tokens.items() if f["out"] > 0 and f["in"] > 0 and f["delta"] > 0
                      and all(abs(g["delta"]) <= dust.get(other, 0) for other, g in tokens.items() if other != t)]
        if qualifying:
            return True
    return False


def _mini_result(result):
    return {k: result.get(k) for k in ("tx_hash", "status", "observed_token_cycle", "full_closure",
            "swap_event_count", "actors", "actor_cycle_assets", "unknown_reasons", "evidence_errors", "gas")}


def scan():
    inputs = {}
    pairs = []
    skipped = []
    for index in INDEXES:
        if not index.is_file():
            skipped.append({"path": str(index), "status": "NOT_FOUND"})
            continue
        inputs[str(index)] = sha(index)
        rows = json.loads(index.read_text())
        if not isinstance(rows, list):
            raise ValueError(f"index is not a list: {index}")
        for row in rows:
            if len(pairs) >= MAX_PAIRS:
                skipped.append({"path": str(index), "status": "PAIR_BUDGET_NOT_SCANNED"})
                break
            provenance = row.get("provenance", {})
            key = (provenance.get("tx", {}).get("body_sha256"), provenance.get("receipt", {}).get("body_sha256"))
            if any(p["key"] == key for p in pairs):
                continue
            bindings = verify_pair(index, row)
            for part in bindings.values():
                for k in ("body_path", "ledger_path"):
                    path = part[k]
                    inputs[path] = part["body_sha256"] if k == "body_path" else part["ledger_sha256"]
            pairs.append({"index": index, "row": row, "bindings": bindings, "key": key})
    if len(inputs) > MAX_FILES:
        raise ValueError("file budget exceeded; no wider scan attempted")
    return inputs, pairs, skipped


def run(out=OUT):
    if transfer_topic() != TRANSFER:
        raise RuntimeError("runtime Keccak Transfer signature differs from M constant")
    m_sha_start = sha(ROOT / "tools/onchain_research/cycle_closure.py")
    inputs, pairs, skipped = scan()
    analyzed, independent = [], []
    for item in pairs:
        row = item["row"]
        tx, receipt = row["tx"], row["receipt"]
        before = copy.deepcopy((tx, receipt))
        result = m.analyze(tx, receipt, chain=str((row.get("namespace") or {}).get("chain", row.get("chain", "unknown"))))
        if (tx, receipt) != before:
            raise ValueError("M analyzer mutated original fixture")
        flows = independent_flows(tx, receipt) if int(str(receipt.get("status", "0x0")), 16) == 1 else {}
        match = _m_matches_independent(result, flows)
        positive = match and _positive(result, flows)
        sample = str(row.get("sample_id", "UNKNOWN"))
        av_kind = row.get("classification") if sample.startswith("g024av-") else None
        status = m.hxint(receipt.get("status"))
        if positive:
            label = "OBSERVED_TOKEN_CYCLE"
        elif status == 0:
            label = "FAILED_COUNTEREXAMPLE"
        elif av_kind == "singleSwap" or result.get("swap_event_count") == 1:
            label = "SINGLE_SWAP_COUNTEREXAMPLE"
        else:
            label = "NOT_CONFIRMED"
        analyzed.append({"sample_id": sample, "source_index": str(item["index"]),
            "classification": label, "source_bindings": item["bindings"],
            "expected_pair_sha256": pair_sha(tx, receipt), "m_actor_flow_match": match,
            "independent_actor_flows": flows, "m_result": _mini_result(result),
            "independent_request_id": {k: v["ledger_locator"] for k, v in item["bindings"].items()}})
        independent.append({"sample_id": sample, "tx_hash": tx.get("hash") or tx.get("transactionHash"),
                            "actor_flows": flows, "m_actor_flow_match": match})
    # Select actual originals only: AV failed + AV singleSwap + one verified positive, if any.
    selected = []
    for wanted in ("FAILED_COUNTEREXAMPLE", "SINGLE_SWAP_COUNTEREXAMPLE", "OBSERVED_TOKEN_CYCLE"):
        found = next((x for x in analyzed if x["classification"] == wanted), None)
        if found is None:
            continue
        source = next(x for x in pairs if str(x["row"].get("sample_id")) == found["sample_id"])
        tx, receipt = source["row"]["tx"], source["row"]["receipt"]
        selected.append({"sample_id": found["sample_id"], "classification": wanted,
                         "expected_pair_sha256": found["expected_pair_sha256"],
                         "copied_pair": {"tx": tx, "receipt": receipt},
                         "source_bindings": source["bindings"]})
    positives = sum(x["classification"] == "OBSERVED_TOKEN_CYCLE" for x in analyzed)
    m_sha_end = sha(ROOT / "tools/onchain_research/cycle_closure.py")
    if m_sha_start != m_sha_end:
        raise RuntimeError("M source SHA changed during run")
    out.mkdir(parents=True, exist_ok=True)
    m_path = ROOT / "tools/onchain_research/cycle_closure.py"
    manifest_inputs = dict(inputs)
    manifest_inputs[str(m_path)] = m_sha_start
    # The selected, source-bound copies are derived fixture files represented in the
    # candidate artifact; count each against the explicitly bounded file budget.
    accounted_files = len(inputs) + 1 + len(selected)
    if accounted_files > MAX_FILES:
        raise ValueError("source, M, and derived fixture file budget exceeded")
    coverage = {"status": "OBSERVED_REAL_POSITIVE" if positives else "NOT_FOUND",
        "positive_count": positives, "positive_status": "TESTED" if positives else "NOT_TESTED",
        "pair_count": len(pairs), "input_file_count": accounted_files, "input_files": manifest_inputs,
        "derived_fixture_count": len(selected),
        "caps": {"input_files": MAX_FILES, "tx_receipt_pairs": MAX_PAIRS, "final_fixtures": MAX_FIXTURES},
        "final_fixture_count": len(selected), "counterexamples": {
            "failed": sum(x["classification"] == "FAILED_COUNTEREXAMPLE" for x in analyzed),
            "single_swap": sum(x["classification"] == "SINGLE_SWAP_COUNTEREXAMPLE" for x in analyzed)},
        "skipped": skipped, "request_binding": "response SHA/path and ledger request id bound where available; request intent remains UNKNOWN",
        "full_economic_closure": "UNKNOWN without complete native/internal trace, fee valuation and FX evidence",
        "m_source_sha256_start": m_sha_start, "m_source_sha256_end": m_sha_end}
    (out / "fixture_candidates.json").write_text(json.dumps({"candidates": analyzed, "final_fixtures": selected}, indent=2) + "\n")
    (out / "independent_actor_flows.json").write_text(json.dumps(independent, indent=2) + "\n")
    (out / "coverage.json").write_text(json.dumps(coverage, indent=2) + "\n")
    manifest = {"inputs": manifest_inputs, "derived_fixture_count": len(selected),
                "outputs": {p.name: sha(p) for p in sorted(out.iterdir()) if p.is_file() and p.name != "inputoutputSHAmanifest.json"}}
    (out / "inputoutputSHAmanifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return coverage


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=OUT)
    args = p.parse_args()
    summary = run(args.out)
    print(json.dumps({k: summary[k] for k in ("status", "positive_count", "positive_status", "pair_count",
          "input_file_count", "derived_fixture_count", "counterexamples", "m_source_sha256_start",
          "m_source_sha256_end", "full_economic_closure")}, sort_keys=True))


if __name__ == "__main__":
    main()
