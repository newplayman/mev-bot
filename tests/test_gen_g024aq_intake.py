"""Adversarial offline checks for frozen G024AG evidence intake."""
import json
from pathlib import Path

from tools.onchain_research.gen_g024aq_intake import (
    audit_ledger, build_index, candidate_inventory, receipt_bindings, strict_swap_shape,
    TOPICS,
)


def _rpc_raw(root: Path, rid: str, result):
    raw = root / "raw" / f"{rid}.body"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}))
    import hashlib
    digest = hashlib.sha256(raw.read_bytes()).hexdigest()
    return str(raw), digest


def _row(rid, method, state, **extra):
    return {"request_id": rid, "chain": "xlayer", "method": method, "state": state,
            "request_utc": "2026-10-11T00:00:00+00:00", **extra}


def test_strict_shape_requires_runtime_topic_and_exact_v2_v3_data_words():
    v2 = {"topics": [TOPICS[0], "0x" + "1" * 64, "0x" + "2" * 64], "data": "0x" + "0" * 256}
    v3 = {"topics": [TOPICS[1], "0x" + "1" * 64, "0x" + "2" * 64], "data": "0x" + "0" * 320}
    complete = {**v2, "address": "0x" + "3" * 40, "transactionHash": "0x" + "4" * 64,
                "blockNumber": "0x10", "logIndex": "0x0"}
    assert strict_swap_shape(complete)
    assert strict_swap_shape({**v3, "address": "0x" + "3" * 40, "transactionHash": "0x" + "4" * 64,
                              "blockNumber": "0x10", "logIndex": "0x1"})
    assert strict_swap_shape(complete)
    assert not strict_swap_shape(v2)
    assert not strict_swap_shape({**complete, "address": None})
    assert not strict_swap_shape({**complete, "data": "0x" + "0" * 255})
    assert not strict_swap_shape({**v2, "topics": ["0x" + "f" * 64, *v2["topics"][1:]]})


def test_candidate_denominator_is_unique_hashes_with_two_shaped_logs(tmp_path: Path):
    logs = []
    for h, n in (("0x" + "a" * 64, 2), ("0x" + "b" * 64, 1)):
        for i in range(n):
            logs.append({"topics": [TOPICS[0], "0x" + "1" * 64, "0x" + "2" * 64],
                         "data": "0x" + "0" * 256, "transactionHash": h,
                         "logIndex": hex(i), "blockNumber": "0x10", "address": "0x" + "3" * 40})
    rid = "xlayer-000001"
    body_path, digest = _rpc_raw(tmp_path, rid, logs)
    ledger = {"requests": [{"pre": _row(rid, "eth_getLogs", "pre", params=[{"fromBlock": "0x1"}]),
        "post": _row(rid, "eth_getLogs", "post", raw_path=body_path, raw_sha256=digest, status_code=200),
        "body_sha_ok": True, "valid_response": True}]}
    inv = candidate_inventory(ledger, {"requests_start_cumulative": 0, "requests_end_cumulative": 1,
                                       "window": {"from_block": 16, "to_block": 16}})
    assert inv["swap_topic_log_count"] == 3
    assert inv["correct_shape_log_count"] == 3
    assert inv["candidate_hash_count"] == 1
    assert inv["candidates"][0]["tx_hash"] == "0x" + "a" * 64


def test_receipt_requires_exact_raw_rpc_result_and_logged_hash_params(tmp_path: Path):
    h = "0x" + "a" * 64
    receipt = {"transactionHash": h, "status": "0x1"}
    tx = {"hash": h, "blockNumber": "0x10"}
    rrid, trid = "xlayer-000009", "xlayer-000010"
    receipt_path, receipt_sha = _rpc_raw(tmp_path, rrid, receipt)
    tx_path, tx_sha = _rpc_raw(tmp_path, trid, tx)
    rows = [
        {"pre": _row(rrid, "eth_getTransactionReceipt", "pre", params=[h]),
         "post": _row(rrid, "eth_getTransactionReceipt", "post", raw_path=receipt_path, raw_sha256=receipt_sha, status_code=200),
         "body_sha_ok": True, "valid_response": True},
        {"pre": _row(trid, "eth_getTransactionByHash", "pre", params=[h]),
         "post": _row(trid, "eth_getTransactionByHash", "post", raw_path=tx_path, raw_sha256=tx_sha, status_code=200),
         "body_sha_ok": True, "valid_response": True},
    ]
    candidate = {"candidates": [{"tx_hash": h, "log_locators": []}]}
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "sample.json").write_text(json.dumps({"tx": tx, "receipt": receipt}))
    bound = receipt_bindings("xlayer", {"requests": rows}, candidate, run_dir)
    assert bound["verified_count"] == 1
    assert bound["bindings"][0]["rpc_result_equals_saved_receipt"] is True
    rows[0]["pre"].pop("params")
    bound = receipt_bindings("xlayer", {"requests": rows}, candidate, run_dir)
    assert bound["verified_count"] == 0
    assert bound["bindings"][0]["binding_state"] == "UNKNOWN"
    rows[0]["pre"]["params"] = [h]
    run_dir.joinpath("sample.json").write_text(json.dumps({"tx": {**tx, "blockNumber": "0x11"}, "receipt": receipt}))
    bound = receipt_bindings("xlayer", {"requests": rows}, candidate, run_dir)
    assert bound["verified_count"] == 0
    assert bound["bindings"][0]["rpc_result_equals_saved_tx"] is False
    assert bound["bindings"][0]["rpc_result_equals_saved_receipt"] is True
    assert bound["bindings"][0]["binding_state"] == "UNKNOWN"
    run_dir.joinpath("sample.json").write_text(json.dumps({"tx": tx, "receipt": {**receipt, "status": "0x0"}}))
    bound = receipt_bindings("xlayer", {"requests": rows}, candidate, run_dir)
    assert bound["verified_count"] == 0
    assert bound["bindings"][0]["rpc_result_equals_saved_tx"] is True
    assert bound["bindings"][0]["rpc_result_equals_saved_receipt"] is False


def test_ledger_rejects_bad_sha_missing_post_duplicate_id_and_body_path_collision(tmp_path: Path):
    raw, sha = _rpc_raw(tmp_path, "r1", {"ok": 1})
    ledger = tmp_path / "ledger.jsonl"
    rows = [_row("r1", "eth_getLogs", "pre"), _row("r1", "eth_getLogs", "post", raw_path=raw, raw_sha256="bad", status_code=200),
            _row("r1", "eth_getLogs", "pre"), _row("r2", "eth_getLogs", "pre")]
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
    audit = audit_ledger(ledger)
    assert audit["integrity"] == "FAIL_OR_UNKNOWN"
    assert "r1" in audit["duplicate_ids"]
    assert any("SHA mismatch" in x for x in audit["failures"])
    assert any("r2: expected one post" in x for x in audit["failures"])


def test_missing_body_simulation_by_rename_is_unknown_not_pass(tmp_path: Path):
    raw, digest = _rpc_raw(tmp_path, "r1", {"ok": 1})
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps(r) + "\n" for r in [
        _row("r1", "eth_getLogs", "pre"),
        _row("r1", "eth_getLogs", "post", raw_path=raw, raw_sha256=digest, status_code=200),
    ]))
    moved = Path(raw + ".held")
    Path(raw).rename(moved)
    audit = audit_ledger(ledger)
    assert audit["integrity"] == "FAIL_OR_UNKNOWN"
    assert any("missing body/path/SHA" in x for x in audit["failures"])
    assert moved.is_file()


def test_audit_excludes_wrong_jsonrpc_id_and_reused_body_path(tmp_path: Path):
    ledger = tmp_path / "ledger.jsonl"
    raw, digest = _rpc_raw(tmp_path, "r1", {"ok": 1})
    body = json.loads(Path(raw).read_text())
    body["id"] = "other-request"
    Path(raw).write_text(json.dumps(body))
    digest = __import__("hashlib").sha256(Path(raw).read_bytes()).hexdigest()
    rows = [
        _row("r1", "eth_chainId", "pre", params=[]),
        _row("r1", "eth_chainId", "post", raw_path=raw, raw_sha256=digest, status_code=200),
        _row("r2", "eth_chainId", "pre", params=[]),
        _row("r2", "eth_chainId", "post", raw_path=raw, raw_sha256=digest, status_code=200),
    ]
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
    audit = audit_ledger(ledger)
    assert audit["counts"]["valid_bound_responses"] == 0
    assert all(not row["valid_response"] for row in audit["requests"])
    assert any("response id/version mismatch" in message for message in audit["failures"])
    assert any("raw path collision" in message for message in audit["failures"])


def test_frozen_source_rebuild_keeps_receipt_claim_unknown_without_request_params():
    src = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ag")
    if not src.exists():
        return
    index = build_index(src, Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g024ag-evm-cycles"))
    assert index["ledger"]["task"]["unique_requests"] == sum(x["counts"]["unique_requests"] for x in index["ledger"]["chains"].values())
    assert index["xlayer_candidates"]["candidate_hash_count"] == len(index["xlayer_candidates"]["candidates"])
    assert all(x["qualifying_log_count"] >= 2 for x in index["xlayer_candidates"]["candidates"])
    assert index["xlayer_sample_bindings"]["verified_count"] == 0
    assert index["xlayer_fee_recomputed"]["sampled_blocks_manifest"] == len(index["xlayer_fee_sample"]["sampled_blocks"])
    assert index["xlayer_fee_recomputed"]["state"] in {"UNKNOWN", "RECOMPUTED_SAMPLE_ONLY"}
    assert all(row["receipt_result_observed_for_hash"] and row["receipt_equals_raw_result"]
               for row in index["xlayer_fee_recomputed"]["matched_transactions"])
    assert all(row["request_intent"] == "UNKNOWN" for row in index["xlayer_fee_recomputed"]["matched_transactions"])
    assert index["ledger"]["rates"]["per_chain"]["xlayer"]["min_adjacent_seconds"] > 1
    assert index["ledger"]["rates"]["global_intervals_below_one_third_second"] == 0
    assert len(index["source_document_reconciliation"]["documents"]) == 4


def test_production_candidate_rejects_repeated_single_event_and_unbound_or_bad_raw(tmp_path: Path):
    h = "0x" + "a" * 64
    event = {"topics": [TOPICS[0], "0x" + "1" * 64, "0x" + "2" * 64],
             "data": "0x" + "0" * 256, "transactionHash": h, "logIndex": "0x7",
             "blockNumber": "0x10", "address": "0x" + "3" * 40}
    duplicated = [event, dict(event)]
    rid = "xlayer-000029"
    raw, digest = _rpc_raw(tmp_path, rid, duplicated)
    row = {"request_id": rid, "pre": _row(rid, "eth_getLogs", "pre"),
           "post": _row(rid, "eth_getLogs", "post", raw_path=raw, raw_sha256=digest, status_code=200),
           "body_sha_ok": True, "valid_response": True}
    first_rid = "xlayer-000028"
    first_events = [{**event, "logIndex": "0x8"}, {**event, "logIndex": "0x9"}]
    first_raw, first_digest = _rpc_raw(tmp_path, first_rid, first_events)
    first_row = {"request_id": first_rid, "pre": _row(first_rid, "eth_getLogs", "pre"),
                 "post": _row(first_rid, "eth_getLogs", "post", raw_path=first_raw, raw_sha256=first_digest, status_code=200),
                 "body_sha_ok": True, "valid_response": True}
    success = {"requests_start_cumulative": 28, "requests_end_cumulative": 29,
               "window": {"from_block": 16, "to_block": 16}}
    inv = candidate_inventory({"requests": [first_row, row]}, success)
    assert inv["correct_shape_log_count"] == 1
    assert inv["candidate_hash_count"] == 0
    assert candidate_inventory({"requests": [dict(row, valid_response=False)]}, success)["swap_topic_log_count"] == 0
    body = json.loads(Path(raw).read_text())
    body["id"] = "wrong-id"
    Path(raw).write_text(json.dumps(body))
    row["body_sha_ok"] = True
    row["valid_response"] = False
    assert candidate_inventory({"requests": [row]}, success)["swap_topic_log_count"] == 0
