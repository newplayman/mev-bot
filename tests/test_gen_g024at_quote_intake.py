import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tools.onchain_research.gen_g024at_quote_intake import (
    UNKNOWN, extract, pointer, resolve_pointer, timestamp_observation,
)

RAW = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g026/raw")


def test_real_g026_raw_replay_and_two_source_cells():
    if not RAW.exists():
        return
    rows, pairs = extract(RAW)
    assert len(rows) == 444
    assert pairs == []
    path = RAW / "req_0031_200_bbb6a1098bb4.raw"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = {
        "/coins/arbitrum:0xaf88d065e77c8cc2239327c5edb3a432268e5831":
            (0.9997200228926814, 1791582956),
        "/coins/arbitrum:0xff970a61a04b1ca14834a43f5de4533ebddb5cc8":
            (0.9997029528249101, 1791582783),
    }
    found = {row["locator"]["json_pointer"]: row for row in rows
             if row["raw_path"] == str(path) and row["locator"]["json_pointer"] in expected}
    assert set(found) == set(expected)
    for ptr, (price, timestamp) in expected.items():
        row = found[ptr]
        assert row["raw_sha256"] == digest
        assert resolve_pointer(json.loads(path.read_bytes()), ptr) == row["original_cell"]
        assert row["price"] == price
        assert row["source_timestamp"] == timestamp
        assert row["source_time_unit"] == row["source_time_semantics"] == UNKNOWN
        assert row["currency_unit"] == UNKNOWN
        assert row["http_request_utc"] == UNKNOWN
        assert row["actual_dex_quote"] == UNKNOWN


def test_json_root_pointer_escaping_and_parent_recalculation(tmp_path):
    document = {"a/b": {"m~n": 7}}
    assert pointer(()) == ""
    assert resolve_pointer(document, "") == document
    assert pointer(("a/b", "m~n")) == "/a~1b/m~0n"
    assert resolve_pointer(document, "/a~1b/m~0n") == 7
    assert resolve_pointer({"a": [3]}, "/a/7") == UNKNOWN
    path = tmp_path / "root.json"
    path.write_text('{"price":12}')
    rows, _ = extract(tmp_path)
    assert rows[0]["locator"] == {"locator_type": "json_pointer", "json_pointer": ""}
    assert rows[0]["original_cell"] == {"price": 12}


def test_csv_uses_explicit_one_based_rows_and_header_cell_mapping(tmp_path):
    path = tmp_path / "quotes.csv"
    path.write_text("source,price,token\ndex dashboard,2.5,AAA\n")
    rows, _ = extract(tmp_path)
    locator = rows[0]["locator"]
    assert locator["locator_type"] == "csv_row_columns"
    assert locator["row_number"] == 2
    assert locator["row_numbering"] == "1-based; header is row 1"
    assert locator["header_row"] == 1
    assert locator["columns"]["price"] == {"header": "price", "value": "2.5"}
    assert "json_pointer" not in locator
    assert rows[0]["original_cell"]["price"] == "2.5"


def test_source_markers_do_not_prove_actual_quote_or_pair(tmp_path):
    doc = {"quotes": [
        {"source": "dex dashboard", "price": 1, "symbol": "USDC", "chain": "a", "token": "USDC"},
        {"source": "pool onchain", "price": 1.1, "symbol": "USDC", "chain": "b", "token": "USDC"},
        {"source": "CoinGecko reference", "price_usd": 1, "symbol": "USDC", "chain": "a"},
    ]}
    (tmp_path / "markers.json").write_text(json.dumps(doc))
    rows, pairs = extract(tmp_path)
    marked = rows[:2]
    assert all(row["source_marker_class"] == "dex_pool_onchain_marker_only" for row in marked)
    assert all(row["actual_dex_quote"] == UNKNOWN for row in marked)
    assert all("missing evidence" in row["candidate_reason"] for row in marked)
    assert rows[2]["actual_dex_quote"] is False
    assert len(pairs) == 1
    assert pairs[0]["crosschain_identity"] == UNKNOWN
    assert pairs[0]["actual_quote_pair"] == UNKNOWN


def test_same_ticker_or_same_address_across_chains_is_not_identity(tmp_path):
    doc = {"quotes": [
        {"source": "dex", "price": 1, "symbol": "ABC", "chain": "chain-a", "token": "0x123"},
        {"source": "dex", "price": 1, "symbol": "ABC", "chain": "chain-b", "token": "0x123"},
    ]}
    (tmp_path / "cross.json").write_text(json.dumps(doc))
    _, pairs = extract(tmp_path)
    assert len(pairs) == 1
    assert pairs[0]["crosschain_identity"] == UNKNOWN
    assert pairs[0]["actual_quote_pair"] == UNKNOWN


def test_equal_timestamp_observation_does_not_prove_sync_and_naive_time_is_unknown(tmp_path):
    doc = {"quotes": [
        {"source": "pool", "price": 1, "symbol": "ABC", "chain": "a", "token": "ABC", "block_timestamp": "2026-01-01T00:00:00Z"},
        {"source": "pool", "price": 1.1, "symbol": "ABC", "chain": "b", "token": "ABC", "block_timestamp": "2026-01-01T00:00:00Z"},
    ]}
    (tmp_path / "same.json").write_text(json.dumps(doc))
    _, pairs = extract(tmp_path)
    assert pairs[0]["timestamp_equal_observation"] is True
    assert pairs[0]["same_snapshot"] == UNKNOWN
    assert pairs[0]["actual_quote_pair"] == UNKNOWN
    assert pairs[0]["asynchronous"] == UNKNOWN
    assert timestamp_observation("2026-01-01T00:00:00") is None
    assert timestamp_observation(1791582956) is None


def test_offset_qualified_iso_deltas_preserve_distinct_clock_fields(tmp_path):
    doc = {"quotes": [
        {"source": "dex", "price": 1, "symbol": "ABC", "chain": "a", "token": "ABC",
         "block_timestamp": "2026-01-01T00:00:00+00:00", "event_timestamp": "E1", "received_at": "R1", "request_utc": "Q1"},
        {"source": "dex", "price": 1.1, "symbol": "ABC", "chain": "b", "token": "ABC",
         "block_timestamp": "2026-01-01T00:07:05Z", "event_timestamp": "E2", "received_at": "R2", "request_utc": "Q2"},
    ]}
    (tmp_path / "async.json").write_text(json.dumps(doc))
    _, pairs = extract(tmp_path)
    pair = pairs[0]
    assert pair["block_time_delta_seconds"] == 425
    assert pair["temporal_eligibility"] == "false"
    assert pair["same_snapshot"] is False
    assert pair["left_event_time"] == "E1" and pair["right_event_time"] == "E2"
    assert pair["left_receive_time"] == "R1" and pair["right_receive_time"] == "R2"
    assert pair["left_http_request_utc"] == "Q1" and pair["right_http_request_utc"] == "Q2"


def test_sha_mismatch_and_missing_body(tmp_path):
    path = tmp_path / "x.json"
    path.write_text('{"price":1}')
    rows, _ = extract(tmp_path, {"x.json": "0" * 64})
    assert rows[0]["status"] == "raw_sha_mismatch"
    path.rename(tmp_path / "x.json.isolated")
    (tmp_path / "empty.json").write_text("")
    rows, _ = extract(tmp_path)
    assert any(row.get("status") == "missing_or_empty_body" for row in rows)


def test_cli_writes_input_output_manifest(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    raw = source / "q.json"
    raw.write_text('{"source":"dex","price":2}')
    output = tmp_path / "out"
    result = subprocess.run([
        sys.executable, "tools/onchain_research/gen_g024at_quote_intake.py",
        "--input", str(source), "--out", str(output),
    ], check=True, capture_output=True, text=True)
    stdout = json.loads(result.stdout)
    manifest = json.loads((output / "sha256_manifest.json").read_text())
    assert manifest["inputs"][0]["sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
    assert set(manifest["outputs"]) == {"quote_cells.json", "quote_cells.csv", "candidate_pairs.json"}
    assert "sha256_manifest.json" in stdout["output_sha256"]
    with (output / "quote_cells.csv").open(newline="") as stream:
        exported = next(csv.DictReader(stream))
    assert "json_pointer" not in exported


def test_equivalent_offsets_and_unknown_numeric_units_do_not_prove_asynchrony(tmp_path):
    for left_time, right_time in [("2026-01-01T00:00:00Z", "2026-01-01T01:00:00+01:00"), (100, 200)]:
        document = {"quotes": [
            {"source": "dex", "price": 1, "token": "T", "chain": "a", "block_time": left_time},
            {"source": "dex", "price": 2, "token": "T", "chain": "b", "block_time": right_time},
        ]}
        raw = tmp_path / "q.json"
        raw.write_text(json.dumps(document))
        _, pairs = extract(tmp_path)
        pair = pairs[0]
        assert pair["same_snapshot"] == UNKNOWN
        assert pair["temporal_eligibility"] == UNKNOWN
        for side in ("left", "right"):
            assert pair[side + "_raw_path"] == str(raw)
            assert pair[side + "_raw_sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
            assert resolve_pointer(json.loads(raw.read_text()), pair[side + "_locator"]["json_pointer"])["chain"] == ("a" if side == "left" else "b")
