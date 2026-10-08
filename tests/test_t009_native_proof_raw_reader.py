import hashlib
import json

import pytest

from tools.chain_census import t009_native_proof_raw_reader as reader
from tools.chain_census import t009_native_proof_validator as validator


BLOCK = "0x" + "ab" * 32
TAG = {"blockHash": BLOCK, "requireCanonical": True}


def _abi_string(value):
    body = value.encode().hex()
    return "0x" + f"{32:064x}" + f"{len(body) // 2:064x}" + body.ljust(((len(body) + 63) // 64) * 64, "0")


def _record(method, params, result, address=None, block_hash=None, request_id=1, response_id=None):
    request = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    response = {"jsonrpc": "2.0", "id": request_id if response_id is None else response_id, "result": result}
    return {"method": method, "address": address, "params": params, "block_hash": block_hash or "",
            "result": result, "request_id": request_id, "response_id": response["id"],
            "request": request, "response": response, "request_started_utc": "2026-10-08T21:25:00+00:00",
            "response_received_utc": "2026-10-08T21:25:00.001+00:00", "transport_error": None, "test_only": False}


def _fixture_records():
    rows = [
        _record("eth_chainId", [], "0x1237"),
        _record("eth_getBlockByNumber", ["latest", False], {"hash": BLOCK, "number": "0x4f"}),
        _record("eth_getCode", [validator.EXPECTED_PROXY_ADDRESS, TAG], "0x6001", validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_getCode", [validator.EXPECTED_IMPL_ADDRESS, TAG], "0x6002", validator.EXPECTED_IMPL_ADDRESS, BLOCK),
        _record("eth_getStorageAt", [validator.EXPECTED_PROXY_ADDRESS, validator.EIP1967_IMPL_SLOT, TAG],
                "0x" + "00" * 12 + validator.EXPECTED_IMPL_ADDRESS[2:], validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_call", [{"to": validator.EXPECTED_PROXY_ADDRESS, "data": validator.SELECTORS["name"]}, TAG], _abi_string("WETH"), validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_call", [{"to": validator.EXPECTED_PROXY_ADDRESS, "data": validator.SELECTORS["symbol"]}, TAG], _abi_string("WETH"), validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_call", [{"to": validator.EXPECTED_PROXY_ADDRESS, "data": validator.SELECTORS["decimals"]}, TAG], "0x" + f"{18:064x}", validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_getBalance", [validator.EXPECTED_PROXY_ADDRESS, TAG], "0x10", validator.EXPECTED_PROXY_ADDRESS, BLOCK),
        _record("eth_call", [{"to": validator.EXPECTED_PROXY_ADDRESS, "data": validator.SELECTORS["totalSupply"]}, TAG], "0x" + f"{16:064x}", validator.EXPECTED_PROXY_ADDRESS, BLOCK),
    ]
    for i, row in enumerate(rows, 1):
        row["request_id"] = row["response_id"] = i
        row["request"]["id"] = row["response"]["id"] = i
    return rows


def _write_capture(tmp_path, rows):
    path = tmp_path / "capture.jsonl"
    path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))
    data = path.read_bytes()
    return path, hashlib.sha256(data).hexdigest(), len(data)


def test_sanitized_reader_binds_raw_and_reports_typed_name_and_code_diagnostics(tmp_path):
    rows = _fixture_records()
    path, digest, size = _write_capture(tmp_path, rows)
    summary = reader.summarize_capture(path, digest, size)
    assert summary["network_requests"] == 0
    assert summary["raw_sha256_before"] == summary["raw_sha256_after"] == digest
    assert summary["record_count"] == 10
    assert summary["selected_block_hash"] == BLOCK
    assert summary["slot_matches_pre_registered_address"] is True
    assert summary["implementation_code_query_derived_from_slot"] is False
    assert summary["name_actual_decoded"] == "WETH"
    assert summary["name_matches_expected"] is False
    assert summary["solvency_status"] == "SOLVENT_EXACT_EQUAL"
    encoded = json.dumps(summary)
    assert "6001" not in encoded and "6002" not in encoded
    assert all("result_body" not in record for record in summary["records"])
    assert summary["sanitized_summary_bytes"] <= reader.MAX_OUTPUT_BYTES


def test_reader_classifies_missing_keccak_backend_without_claiming_hash_mismatch(tmp_path, monkeypatch):
    rows = _fixture_records()
    path, digest, size = _write_capture(tmp_path, rows)
    monkeypatch.setattr(validator, "_keccak", None)
    monkeypatch.setattr(validator, "_python_keccak256", None)
    summary = reader.summarize_capture(path, digest, size)
    code_rows = [r for r in summary["records"] if r["method"] == "eth_getCode"]
    assert all(row["code_identity"]["cause"] == "KECCAK_BACKEND_UNAVAILABLE" for row in code_rows)
    assert all(row["code_identity"]["actual_keccak256"] is None for row in code_rows)


def test_reader_uses_python_keccak_fallback_when_crypto_backend_is_missing(tmp_path, monkeypatch):
    rows = _fixture_records()
    path, digest, size = _write_capture(tmp_path, rows)
    monkeypatch.setattr(validator, "_keccak", None)
    summary = reader.summarize_capture(path, digest, size)
    code_rows = [r for r in summary["records"] if r["method"] == "eth_getCode"]
    assert summary["keccak_backend"] == "python_keccak_f1600_fallback"
    assert all(row["code_identity"]["keccak_backend"] == "python_keccak_f1600_fallback" for row in code_rows)
    assert all(row["code_identity"]["actual_keccak256"] is not None for row in code_rows)


@pytest.mark.parametrize("mutation", ["id", "cross_hash", "wrong_code_address", "test_only"])
def test_reader_exposes_binding_counterexamples_fail_closed(tmp_path, mutation):
    rows = _fixture_records()
    if mutation == "id":
        rows[2]["response"]["id"] += 99
        rows[2]["response_id"] += 99
    elif mutation == "cross_hash":
        rows[2]["params"][-1] = {"blockHash": "0x" + "cd" * 32, "requireCanonical": True}
        rows[2]["request"]["params"] = rows[2]["params"]
    elif mutation == "wrong_code_address":
        rows[2]["address"] = "0x" + "11" * 20
        rows[2]["params"][0] = "0x" + "11" * 20
        rows[2]["request"]["params"] = rows[2]["params"]
    elif mutation == "test_only":
        rows[2]["test_only"] = True
    path, digest, size = _write_capture(tmp_path, rows)
    summary = reader.summarize_capture(path, digest, size)
    assert summary["validator_typed_verdict"] != "PROOF_VALID"


def test_reader_rejects_wrong_sha_or_size_before_read(tmp_path):
    path, digest, size = _write_capture(tmp_path, _fixture_records())
    with pytest.raises(reader.RawReaderError, match="SHA256_MISMATCH"):
        reader.summarize_capture(path, "0" * 64, size)
    with pytest.raises(reader.RawReaderError, match="SIZE_MISMATCH"):
        reader.summarize_capture(path, digest, size + 1)


def test_error_summary_keeps_fields_without_emitting_message_body():
    message = "mock body 0xdeadbeef"
    summary = reader._error_summary({"error": {"code": -32000, "message": message}}, None)
    assert summary["kind"] == "rpc"
    assert summary["code"] == -32000
    assert summary["message_length"] == len(message)
    assert summary["message_sha256"] == hashlib.sha256(message.encode()).hexdigest()
    assert "message" not in summary
    assert "deadbeef" not in json.dumps(summary)


def test_cli_refuses_unaccepted_candidate_manifest(tmp_path, capsys):
    source = reader.Path(reader.__file__).resolve()
    source_sha = reader._sha256(source)
    manifest = {
        "parent_accepted": False,
        "reader_source_sha256": source_sha,
        "accepted_source_sha256": None,
        "raw_path": str(tmp_path / "missing.jsonl"),
        "raw_sha256": "0" * 64,
        "raw_size_bytes": 1,
    }
    manifest_path = tmp_path / "candidate.json"
    manifest_path.write_text(json.dumps(manifest))
    manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert reader._cli(["--binding-manifest", str(manifest_path), "--manifest-sha256", manifest_sha]) == 2
    assert "PARENT_ACCEPTANCE_NOT_TRUE" in capsys.readouterr().out
