import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))

from gen_g009_analyze import TRANSFER_TOPIC, ZERO_ADDRESS, analyze_chain


def _topic_address(address):
    return "0x" + ("0" * 24) + address[2:].lower()


def _log(token, src, dst, amount, block, index):
    return {
        "address": token,
        "topics": [TRANSFER_TOPIC, _topic_address(src), _topic_address(dst)],
        "data": "0x" + format(amount, "064x"),
        "blockNumber": hex(block),
        "blockHash": "0x" + format(block, "064x"),
        "transactionHash": "0x" + format(index + 1, "064x"),
        "logIndex": hex(index),
    }


def _fixture(tmp_path, logs, start=10, end=11, manifest_ranges=None):
    chain_dir = tmp_path / "fixture"
    raw_dir = chain_dir / "raw"
    raw_dir.mkdir(parents=True)
    window = {
        "chain": "fixture",
        "chain_id": 1,
        "start_block": start,
        "head_block": end,
        "start_timestamp": 1000,
        "head_timestamp": 1001,
        "start_utc": "1970-01-01T00:16:40Z",
        "head_utc": "1970-01-01T00:16:41Z",
    }
    (chain_dir / "window.json").write_text(json.dumps(window), encoding="utf-8")
    headers = [
        {"block_number": start, "timestamp": 1000, "hash": "0x" + format(start, "064x")},
        {"block_number": end, "timestamp": 1001, "hash": "0x" + format(end, "064x")},
    ]
    (chain_dir / "headers.jsonl").write_text("".join(json.dumps(row) + "\n" for row in headers), encoding="utf-8")
    (chain_dir / "daily_boundaries.json").write_text(json.dumps({"boundaries": []}), encoding="utf-8")
    ranges = manifest_ranges or [(start, end, logs)]
    manifest = []
    for number, (lo, hi, range_logs) in enumerate(ranges):
        name = f"raw-{number}.json.gz"
        payload = {
            "endpoint_alias": "fixture",
            "method": "eth_getLogs",
            "params": [{"fromBlock": hex(lo), "toBlock": hex(hi), "topics": [TRANSFER_TOPIC]}],
            "response": {"jsonrpc": "2.0", "id": 1, "result": range_logs},
        }
        with gzip.open(raw_dir / name, "wt", encoding="utf-8") as f:
            json.dump(payload, f)
        manifest.append({
            "from_block": lo,
            "to_block": hi,
            "ok": True,
            "leaf_success": True,
            "endpoint_alias": "fixture",
            "log_count": len(range_logs),
            "raw_path": str(raw_dir / name),
        })
    (chain_dir / "manifest.jsonl").write_text("".join(json.dumps(row) + "\n" for row in manifest), encoding="utf-8")
    return chain_dir


def test_exact_large_integer_signed_legs_and_dedup(tmp_path):
    token = "0x" + "a" * 40
    a, b, c = "0x" + "1" * 40, "0x" + "2" * 40, "0x" + "3" * 40
    huge = 2**200 + 12345678901234567890
    first = _log(token, a, b, huge, 10, 0)
    logs = [first, dict(first), _log(token, b, c, 7, 11, 1)]
    chain_dir = _fixture(tmp_path, logs)
    result = analyze_chain(chain_dir)
    rows = result["per_token_flow_observations"][0]["observed_positive_net_entities"]
    by_address = {row["address"]: row for row in rows}
    assert result["raw_validation"]["valid_standard_transfer_logs_after_dedup"] == 2
    assert result["raw_validation"]["duplicate_logs_removed"] == 1
    assert result["coverage"]["status"] == "READY"
    assert result["coverage"]["full_window_complete"] is True
    assert by_address[b]["net_inbound_raw"] == str(huge - 7)
    assert by_address[c]["net_inbound_raw"] == "7"
    assert result["cross_token_usd_ranking"]["status"] == "UNKNOWN"


def test_gap_prevents_full_window_top20(tmp_path):
    token = "0x" + "b" * 40
    dst = "0x" + "4" * 40
    logs = [_log(token, ZERO_ADDRESS, dst, 123, 10, 0)]
    chain_dir = _fixture(tmp_path, logs, start=10, end=13, manifest_ranges=[(10, 11, logs)])
    result = analyze_chain(chain_dir)
    assert result["coverage"]["full_window_complete"] is False
    assert result["coverage"]["status"] == "NOT_READY"
    assert result["coverage"]["gap_ranges"] == [[12, 13]]
    assert result["per_token_flow_observations"][0]["ranking_label"] == "PARTIAL_SAMPLE_PER_TOKEN_OBSERVATIONS_NOT_GLOBAL_TOP20"


def test_no_cross_token_raw_integer_ranking_when_price_unknown(tmp_path):
    token_a, token_b = "0x" + "c" * 40, "0x" + "d" * 40
    dst_a, dst_b = "0x" + "5" * 40, "0x" + "6" * 40
    logs = [_log(token_a, ZERO_ADDRESS, dst_a, 10**35, 10, 0), _log(token_b, ZERO_ADDRESS, dst_b, 1, 11, 1)]
    result = analyze_chain(_fixture(tmp_path, logs))
    assert {row["token_address"] for row in result["per_token_flow_observations"]} == {token_a, token_b}
    assert result["cross_token_usd_ranking"]["status"] == "UNKNOWN"
    assert result["cross_token_usd_ranking"]["top20"] is None
    assert all(row["decimals"] is None for row in result["token_metadata"].values())


def test_usd_ranking_requires_verified_decimals_and_block_prices(tmp_path):
    token_a, token_b = "0x" + "e" * 40, "0x" + "f" * 40
    dst_a, dst_b = "0x" + "7" * 40, "0x" + "8" * 40
    logs = [_log(token_a, ZERO_ADDRESS, dst_a, 10**35, 10, 0), _log(token_b, ZERO_ADDRESS, dst_b, 1, 11, 1)]
    metadata = {
        token_a: {"decimals": 36, "symbol": "A", "source": "fixture primary source", "verified": True},
        token_b: {"decimals": 0, "symbol": "B", "source": "fixture primary source", "verified": True},
    }
    prices = {
        token_a: {"prices": [{"from_block": 10, "to_block": 10, "usd_price": "1", "source": "fixture price", "verified": True}]},
        token_b: {"prices": [{"from_block": 11, "to_block": 11, "usd_price": "1000000", "source": "fixture price", "verified": True}]},
    }
    price_map = {token: row["prices"] for token, row in prices.items()}
    result = analyze_chain(_fixture(tmp_path, logs), metadata, price_map)
    assert result["cross_token_usd_ranking"]["status"] == "VERIFIED_COMPLETE"
    assert result["cross_token_usd_ranking"]["top20"][0] == {"address": dst_b, "usd_net_inbound": "1000000"}
