import csv
import hashlib
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "tools/onchain_research/gen_g024aw_yield_intake.py"
spec = importlib.util.spec_from_file_location("intake", SCRIPT)
intake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(intake)
ORIGINAL = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g027")


def pair(root, call_id, body=None, *, caller="frozen", started="2026-10-10T00:00:00Z", status="SUCCESS", status_code=200, expected=None, method="eth_call", url="https://rpc.invalid", params=None):
    params = {"to": "0xabc", "data": "0x1234"} if params is None else params
    path = root / "raw" / f"{call_id}-{started[-9:-1]}.raw" if body is not None else None
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    pre = {"caller": caller, "call_id": call_id, "started_at_utc": started, "method": method, "url": url, "params": params, "status": "PENDING", "is_rpc": True}
    post = {**pre, "status": status, "status_code": status_code, "ended_at_utc": "2026-10-10T00:00:01Z", "response_sha256": expected if expected is not None else (hashlib.sha256(body).hexdigest() if body is not None else None), "raw_path": str(path) if path else None}
    return [pre, post]


def write_ledger(root, rows):
    root.mkdir(parents=True, exist_ok=True)
    (root / "ledger.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_real_frozen_g027_offline_replay_conserves_181_attempts(tmp_path):
    if not ORIGINAL.is_dir():
        import pytest
        pytest.skip("frozen G027 original evidence unavailable")
    out = tmp_path / "original-replay"
    intake.extract(ORIGINAL, out)
    index = json.loads((out / "ledger_index.json").read_text())
    manifest = json.loads((out / "sha256_manifest.json").read_text())
    cells = json.loads((out / "quote_rate_cells.json").read_text())
    susde = next(cell for cell in cells if cell["asset_token_hint"] == "sUSDe")
    usde = next(cell for cell in cells if cell["asset_token_hint"] == "USDe")
    gaps = json.loads((out / "coverage_and_unit_gaps.json").read_text())
    summary = index["summary"]
    assert summary["ledger_rows"] == 362
    assert summary["prepost_attempt_count"] == 181
    assert summary["paired_attempt_count"] + summary["excluded_attempt_count"] == 181
    assert summary["unique_call_id_count_within_caller"] == 97
    assert summary["restart_reused_call_id_count"] > 0
    assert summary["body_available_attempts"] == 180
    assert summary["ledger_declared_expected_sha_match_attempts"] == 180
    assert summary["http_request_attempts"] == 181
    assert summary["rpc_terminal_attempts"] == 153
    assert summary["pairing_exclusions_and_errors"]["http_429"] == 1
    assert summary["pairing_exclusions_and_errors"]["rpc_error_body"] == 6
    assert susde["original_value"]["price"] == 1.251469897816912
    assert usde["original_value"]["price"] == 0.9993762798896656
    assert susde["currency"] == susde["unit"] == susde["time_units_status"] == intake.UNKNOWN
    assert usde["currency"] == usde["unit"] == usde["time_units_status"] == intake.UNKNOWN
    assert susde["locator"]["json_pointer"] == "/coins/ethereum:0x9d39a5de30e57443bff2a8307a4256c8797a3497"
    assert usde["locator"]["json_pointer"] == "/coins/ethereum:0x4c9edd5852cd905f086c759e8383e09bff1e68b3"
    assert susde["time_field_locators"]["source_timestamp"]["json_pointer"].endswith("/timestamp")
    assert susde["times"]["http_request_started_at_utc"] == "2026-10-10T22:01:42.642Z"
    codes = {str(item["code"]) for item in index["rpc_error_bodies"]}
    assert codes == {"-32603", "-32029", "3"}
    assert any(item["path"].endswith("ledger.jsonl") for item in manifest["inputs"])
    assert any(item["path"].endswith("dispatch.json") for item in manifest["inputs"])
    assert any(item["path"].endswith("launch.json") for item in manifest["inputs"])
    assert all(c["actual_quote"] == intake.UNKNOWN and c["actual_rate"] == intake.UNKNOWN for c in cells)
    assert "two observed points do not establish continuous duration or 24-hour/7-day coverage" in gaps["global_gaps"]
    assert summary["not_scanned_count"] == 0


def test_restart_reused_id_is_two_prepost_attempts_and_intent_conflict_excluded(tmp_path):
    root = tmp_path / "original-shaped"
    one = pair(root, "reused", b'{"price":1,"currency":"ETH"}', started="2026-10-10T00:00:00Z")
    two = pair(root, "reused", b'{"price":2,"currency":"ETH"}', started="2026-10-10T00:00:03Z", url="https://rpc2.invalid")
    rows = one + two
    # A second pre plus the original post for one composite locator is ambiguous and must be excluded.
    rows.insert(1, dict(one[0]))
    rows.insert(3, dict(one[1]))
    write_ledger(root, rows)
    out = tmp_path / "out"
    intake.extract(root, out)
    summary = json.loads((out / "ledger_index.json").read_text())["summary"]
    attempts = json.loads((out / "ledger_index.json").read_text())["attempts"]
    assert summary["prepost_attempt_count"] == 2
    assert summary["unique_call_id_count_within_caller"] == 1
    assert summary["restart_reused_call_id_count"] == 1
    assert summary["paired_attempt_count"] == 1
    assert attempts[0]["exclusions"] == ["pre_count_not_one", "terminal_count_not_one"]


def test_wrong_sha_quarantines_cell_and_missing_body_and_429_are_counted(tmp_path):
    root = tmp_path / "in"
    body = b'{"quote":{"price":1.2,"currency":"ETH"}}'
    rows = pair(root, "bad", body, expected="0" * 64)
    rows += pair(root, "missing", None, started="2026-10-10T00:00:02Z")
    rows += pair(root, "limited", b'{"jsonrpc":"2.0","error":{"code":-32029,"message":"slow down"}}', started="2026-10-10T00:00:04Z", status="STOPPED_429", status_code=429)
    no_sha = pair(root, "no-sha", b'{"quote":{"price":2.5,"currency":"ETH"}}', started="2026-10-10T00:00:06Z")
    no_sha[1].pop("response_sha256")
    rows += no_sha
    write_ledger(root, rows)
    out = tmp_path / "out"
    intake.extract(root, out)
    index = json.loads((out / "ledger_index.json").read_text())
    cells = json.loads((out / "quote_rate_cells.json").read_text())
    summary = index["summary"]
    assert summary["pairing_exclusions_and_errors"]["bad_sha"] == 1
    assert summary["pairing_exclusions_and_errors"]["missing_body"] == 1
    assert summary["pairing_exclusions_and_errors"]["http_429"] == 1
    assert summary["pairing_exclusions_and_errors"]["rpc_rate_limit_error_body"] == 1
    bad = next(cell for cell in cells if cell["asset_token_hint"] == intake.UNKNOWN or cell["original_value"].get("price") == 1.2)
    no_expected = next(cell for cell in cells if cell["original_value"].get("price") == 2.5)
    assert bad["cell_trust"] == "UNKNOWN_QUARANTINE"
    assert "response_sha_mismatch" in bad["quarantine_reasons"]
    assert bad["actual_quote"] == intake.UNKNOWN
    assert no_expected["cell_trust"] == "UNKNOWN_QUARANTINE"
    assert "no_independent_expected_sha" in no_expected["quarantine_reasons"]
    assert no_expected["raw_sha256"] != intake.UNKNOWN


def test_source_marker_and_http_success_do_not_promote_rpc_error_or_quote(tmp_path):
    root = tmp_path / "in"
    body = json.dumps({"quote": {"price": 1.05, "currency": "USD", "source": "reference feed", "timestamp": "2026-01-01T00:00:00Z"}, "error": {"code": -32603, "message": "execution reverted"}}).encode()
    rows = pair(root, "rpc-error", body, status="SUCCESS", status_code=200)
    write_ledger(root, rows)
    out = tmp_path / "out"
    intake.extract(root, out)
    index = json.loads((out / "ledger_index.json").read_text())
    cells = json.loads((out / "quote_rate_cells.json").read_text())
    assert index["attempts"][0]["http_status"] == "SUCCESS"
    assert index["attempts"][0]["pair_status"] == "EXCLUDED"
    assert index["rpc_error_bodies"][0]["code"] == -32603
    assert cells[0]["cell_trust"] == "UNKNOWN_QUARANTINE"
    assert cells[0]["actual_quote"] == intake.UNKNOWN
    assert cells[0]["source_marker_class"] == "reference_or_cex_marker"
    assert cells[0]["currency_fx_status"] == intake.UNKNOWN


def test_share_underlying_units_clock_and_two_points_stay_unknown(tmp_path):
    root = tmp_path / "in"
    body = json.dumps({"records": [
        {"share_token": "weETH", "underlying_token": "eETH", "base_token": "weETH", "price": 1.1, "currency": "ETH", "unit": "ETH/share", "timestamp": "2026-01-01T00:00:00Z"},
        {"share_token": "weETH", "underlying_token": "eETH", "base_token": "weETH", "rate": 1.2, "currency": "USD", "unit": "share/base", "timestamp": "2026-01-08T00:00:00Z"},
    ]}).encode()
    path = root / "raw" / "shares.raw"
    path.parent.mkdir(parents=True)
    path.write_bytes(body)
    write_ledger(root, [])
    out = tmp_path / "out"
    intake.extract(root, out)
    cells = json.loads((out / "quote_rate_cells.json").read_text())
    gaps = json.loads((out / "coverage_and_unit_gaps.json").read_text())
    assert len(cells) == 2
    assert cells[0]["identity_hints"]["share"] == "weETH"
    assert cells[0]["identity_hints"]["underlying"] == "eETH"
    assert all(cell["share_underlying_relation"] == intake.UNKNOWN for cell in cells)
    assert all(cell["currency_fx_status"] == intake.UNKNOWN and cell["clock_sync_status"] == intake.UNKNOWN for cell in cells)
    assert "two observed points do not establish continuous duration or 24-hour/7-day coverage" in gaps["global_gaps"]


def test_rfc6901_and_csv_row_column_locator(tmp_path):
    helper = intake.load_helper()
    obj = {"a/b": {"x~y": [{"price": 7}]}}
    assert helper.resolve_pointer(obj, "/a~1b/x~0y/0") == {"price": 7}
    assert helper.resolve_pointer(obj, "/a~2b") == intake.UNKNOWN
    path = tmp_path / "rows.csv"
    path.write_text("asset,price,currency\nweETH,1.2,ETH\n")
    cells, err = helper.load_cells(path)
    assert err is None
    assert cells[0][2]["row_number"] == 2
    assert cells[0][2]["columns"]["price"]["value"] == "1.2"
    root = tmp_path / "in"
    (root / "raw").mkdir(parents=True)
    (root / "ledger.jsonl").write_text("")
    (root / "raw" / "candidate.csv").write_text("asset,price,currency\nweETH,1.2,ETH\n")
    (root / "raw" / "escaped.json").write_text(json.dumps(obj))
    out = tmp_path / "out"
    intake.extract(root, out)
    indexed = json.loads((out / "quote_rate_cells.json").read_text())
    assert indexed[0]["locator"]["row_number"] == 2
    assert indexed[0]["locator"]["columns"]["price"]["value"] == "1.2"
    assert any(cell["locator"].get("json_pointer") == "/a~1b/x~0y/0" for cell in indexed)


def test_duplicate_raw_basename_is_excluded(tmp_path):
    root = tmp_path / "in"
    body_a = b'{"quote":{"price":1}}'
    body_b = b'{"quote":{"price":2}}'
    rows = pair(root, "a", body_a, started="2026-10-10T00:00:00Z")
    rows += pair(root, "b", body_b, started="2026-10-10T00:00:02Z")
    # Point the second response to a different directory using the same basename.
    original = Path(rows[1]["raw_path"])
    alt = root / "other" / original.name
    alt.parent.mkdir(parents=True)
    alt.write_bytes(body_b)
    rows[-1]["raw_path"] = str(alt)
    write_ledger(root, rows)
    out = tmp_path / "out"
    intake.extract(root, out)
    index = json.loads((out / "ledger_index.json").read_text())
    assert all(r["pair_status"] == "EXCLUDED" for r in index["attempts"])
    assert all("raw_basename_conflict" in r["exclusions"] for r in index["attempts"])
