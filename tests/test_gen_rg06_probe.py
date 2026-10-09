import copy
import json
import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

from tools.onchain_research.gen_rg06_probe import (
    evaluate_endpoint_capabilities,
    format_parameterized_conclusion,
    update_rpc_pool_json,
    verify_non_empty_hex,
    decode_abi_string_weth,
    TARGET_CHAIN_ID_HEX,
    TARGET_CHAIN_ID_INT,
)


def test_chain_id_mismatch_halts_immediately():
    """Verify that when chainId does not match 0x1237/4663, probe halts with exactly 1 request."""
    call_count = 0

    def mock_execute(url, method, params, alias, pacer=None, timeout_s=10.0, target_rps=2.0):
        nonlocal call_count
        call_count += 1
        assert method == "eth_chainId"
        return {
            "alias": alias,
            "method": method,
            "start_utc": "2026-10-09T14:00:00Z",
            "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            "status_code": 200,
            "latency_ms": 50,
            "response_bytes_len": 40,
            "response_sha256": "mock_sha",
            "response_json": {"jsonrpc": "2.0", "id": 1, "result": "0x1"},  # Mismatch (Ethereum mainnet)
            "error_class": None,
            "error_message": None,
            "end_utc": "2026-10-09T14:00:00.050Z",
            "raw_response_str": '{"jsonrpc": "2.0", "id": 1, "result": "0x1"}',
        }

    with tempfile.TemporaryDirectory() as tmp_dir:
        with patch("tools.onchain_research.gen_rg06_probe.execute_single_rpc_request", side_effect=mock_execute):
            summary = evaluate_endpoint_capabilities(
                alias="rh_mock_mismatch",
                url="https://mock.rpc.test",
                pacer=None,
                output_raw_dir=tmp_dir,
            )

    assert call_count == 1, "Must immediately halt on chainId mismatch without sending head/call/code/logs queries"
    assert summary["chain_id_verified"] is False
    assert summary["status"] == "REJECTED"
    assert "CHAIN_ID_MISMATCH" in summary["rejection_reason"]
    assert summary["capabilities"]["head_state"] is False
    assert summary["capabilities"]["archive_state"] is False
    assert summary["capabilities"]["eth_getLogs"] is False

    conclusion = format_parameterized_conclusion(summary)
    assert "REJECTED" in conclusion
    assert "CHAIN_ID_MISMATCH" in conclusion


def test_zero_hex_and_empty_not_assigned_archive_or_logs():
    """Verify that '0x', empty results, or empty logs are NEVER assigned capabilities (fail closed)."""
    # 1. Non-empty hex check
    assert verify_non_empty_hex("0x") is False
    assert verify_non_empty_hex("0x0") is True  # valid hex char but len > 2
    assert verify_non_empty_hex("") is False
    assert verify_non_empty_hex(None) is False
    assert verify_non_empty_hex("0x1234") is True

    # 2. ABI decoding on 0x or empty
    ok, reason = decode_abi_string_weth("0x")
    assert ok is False
    assert reason == "EMPTY_OR_INVALID_HEX"

    # 3. Simulate scenario where chainId & head match, but historical call/code return "0x" and getLogs returns []
    def mock_execute(url, method, params, alias, pacer=None, timeout_s=10.0, target_rps=2.0):
        if method == "eth_chainId":
            return {
                "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
                "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                "status_code": 200, "latency_ms": 40, "response_bytes_len": 40,
                "response_sha256": "sha", "response_json": {"jsonrpc": "2.0", "id": 1, "result": "0x1237"},
                "error_class": None, "error_message": None, "end_utc": "2026-10-09T14:00:00.040Z",
                "raw_response_str": '{"result": "0x1237"}',
            }
        elif method == "eth_blockNumber":
            return {
                "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
                "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                "status_code": 200, "latency_ms": 40, "response_bytes_len": 40,
                "response_sha256": "sha", "response_json": {"jsonrpc": "2.0", "id": 1, "result": "0x5030000"},
                "error_class": None, "error_message": None, "end_utc": "2026-10-09T14:00:00.040Z",
                "raw_response_str": '{"result": "0x5030000"}',
            }
        elif method == "eth_getCode":
            # Latest returns valid bytecode, historical returns "0x"
            block_tag = params[1]
            ret_code = "0x6080604052" if block_tag == "latest" else "0x"
            return {
                "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
                "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                "status_code": 200, "latency_ms": 40, "response_bytes_len": len(ret_code),
                "response_sha256": "sha", "response_json": {"jsonrpc": "2.0", "id": 1, "result": ret_code},
                "error_class": None, "error_message": None, "end_utc": "2026-10-09T14:00:00.040Z",
                "raw_response_str": f'{{"result": "{ret_code}"}}',
            }
        elif method == "eth_call":
            # Latest returns valid ABI string WETH, historical returns "0x"
            block_tag = params[1]
            if block_tag == "latest":
                ret_data = "0x000000000000000000000000000000000000000000000000000000000000002000000000000000000000000000000000000000000000000000000000000000045745544800000000000000000000000000000000000000000000000000000000"
            else:
                ret_data = "0x"
            return {
                "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
                "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                "status_code": 200, "latency_ms": 40, "response_bytes_len": len(ret_data),
                "response_sha256": "sha", "response_json": {"jsonrpc": "2.0", "id": 1, "result": ret_data},
                "error_class": None, "error_message": None, "end_utc": "2026-10-09T14:00:00.040Z",
                "raw_response_str": f'{{"result": "{ret_data}"}}',
            }
        elif method == "eth_getLogs":
            # Returns empty list []
            return {
                "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
                "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                "status_code": 200, "latency_ms": 40, "response_bytes_len": 20,
                "response_sha256": "sha", "response_json": {"jsonrpc": "2.0", "id": 1, "result": []},
                "error_class": None, "error_message": None, "end_utc": "2026-10-09T14:00:00.040Z",
                "raw_response_str": '{"result": []}',
            }
        raise ValueError(f"Unexpected method {method}")

    with tempfile.TemporaryDirectory() as tmp_dir:
        with patch("tools.onchain_research.gen_rg06_probe.execute_single_rpc_request", side_effect=mock_execute):
            summary = evaluate_endpoint_capabilities(
                alias="rh_mock_nonarchive",
                url="https://mock.nonarchive.test",
                pacer=None,
                output_raw_dir=tmp_dir,
            )

    # Validate fail-closed capability assignment
    assert summary["capabilities"]["head_state"] is True
    assert summary["capabilities"]["eth_call"] is True
    assert summary["capabilities"]["archive_state"] is False, "0x historical response must NEVER grant archive_state"
    assert summary["capabilities"]["eth_getLogs"] is False, "Empty logs [] cannot prove non-empty integrity"
    assert summary["capabilities"]["max_getlogs_span"] == 0
    assert summary["capabilities"]["addressless_getlogs"] is False
    assert any("RETURNED_EMPTY_LOGS" in flag for flag in summary["degenerate_flags"])


def test_pool_json_patching_preserves_existing_endpoints():
    """Verify that update_rpc_pool_json patches only target endpoints while strictly preserving Alchemy and existing settings."""
    initial_pool = {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [
            {
                "alias": "rh_pocket",
                "url": "https://robinhood.api.pocket.network",
                "tier": 0,
                "role": "research_primary",
                "priority": 1,
                "rps": 2.0,
                "enabled": True,
            },
            {
                "alias": "rh_alchemy_lastresort",
                "env": "RPC_RH_ALCHEMY_HTTP",
                "tier": 2,
                "role": "last_resort",
                "priority": 100,
                "opt_in": True,
                "enabled": False,
            },
        ],
        "rejected_candidates": [
            {"url": "https://rpc.ankr.com/robinhood", "reason": "HTTP 403 Forbidden"}
        ]
    }

    mock_probe_results = [
        {
            "alias": "rh_nodeflare",
            "url": "https://rpc.nodeflare.app/robinhood/public",
            "status": "QUALIFIED",
            "total_requests": 6,
            "capabilities": {
                "head_state": True,
                "archive_state": False,
                "eth_call": True,
                "eth_getLogs": True,
                "max_getlogs_span": 500,
                "addressless_getlogs": True,
            },
            "observed_latency_ms": 350,
            "rejection_reason": None,
        },
        {
            "alias": "rh_routeme",
            "url": "https://lb.routeme.sh/rpc/evm/4663",
            "status": "REJECTED",
            "total_requests": 1,
            "capabilities": {
                "head_state": False,
                "archive_state": False,
                "eth_call": False,
                "eth_getLogs": False,
                "max_getlogs_span": 0,
                "addressless_getlogs": False,
            },
            "observed_latency_ms": 200,
            "rejection_reason": "CHAIN_ID_MISMATCH",
        }
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        pool_path = os.path.join(tmp_dir, "test_pool.json")
        with open(pool_path, "w", encoding="utf-8") as f:
            json.dump(initial_pool, f, indent=2)

        updated = update_rpc_pool_json(pool_path, mock_probe_results)

        # 1. Existing rh_pocket unchanged
        assert any(ep["alias"] == "rh_pocket" and ep["priority"] == 1 for ep in updated["endpoints"])
        # 2. Existing Alchemy tier 2 unchanged
        alchemy_ep = next(ep for ep in updated["endpoints"] if ep["alias"] == "rh_alchemy_lastresort")
        assert alchemy_ep["tier"] == 2
        assert alchemy_ep["enabled"] is False

        # 3. rh_nodeflare added to tier 0
        nodeflare_ep = next(ep for ep in updated["endpoints"] if ep["alias"] == "rh_nodeflare")
        assert nodeflare_ep["tier"] == 0
        assert nodeflare_ep["priority"] == 5
        assert nodeflare_ep["enabled"] is True
        assert nodeflare_ep["capabilities"]["max_getlogs_span"] == 500
        assert nodeflare_ep["capabilities"]["addressless_getlogs"] is True

        # 4. rh_routeme rejected candidate added
        assert any(r["url"] == "https://lb.routeme.sh/rpc/evm/4663" for r in updated["rejected_candidates"])


def test_anti_fraud_rules_and_reversibility():
    """Verify anti-fraud principles: dynamic conclusions flip with data, degenerate flags handled."""
    positive_summary = {
        "alias": "rh_test_pos",
        "url": "https://pos.rpc.test",
        "status": "QUALIFIED",
        "total_requests": 6,
        "chain_id_verified": True,
        "chain_id_observed": "0x1237",
        "head_block_number": 84500000,
        "capabilities": {
            "head_state": True,
            "archive_state": True,
            "eth_call": True,
            "eth_getLogs": True,
            "max_getlogs_span": 5000,
            "addressless_getlogs": True,
        },
        "observed_latency_ms": 412,
        "degenerate_flags": [],
        "rejection_reason": None,
    }

    negative_summary = {
        "alias": "rh_test_neg",
        "url": "https://neg.rpc.test",
        "status": "REJECTED",
        "total_requests": 1,
        "chain_id_verified": False,
        "chain_id_observed": "0x1",
        "head_block_number": None,
        "capabilities": {
            "head_state": False,
            "archive_state": False,
            "eth_call": False,
            "eth_getLogs": False,
            "max_getlogs_span": 0,
            "addressless_getlogs": False,
        },
        "observed_latency_ms": 120,
        "degenerate_flags": ["DEGENERATE_CHAIN_MISMATCH"],
        "rejection_reason": "CHAIN_ID_MISMATCH_EXPECTED_0x1237_GOT_0x1",
    }

    c_pos = format_parameterized_conclusion(positive_summary)
    c_neg = format_parameterized_conclusion(negative_summary)

    # Reversible: positive must say verified/capable, negative must say rejected
    assert "verified capable" in c_pos
    assert "rejected for operational pool" in c_neg
    assert "CHAIN_ID_MISMATCH" in c_neg
    # No subjective hype words without numbers
    assert "优于" not in c_pos and "稳健" not in c_pos and "充裕" not in c_pos


def test_chain_id_query_failure_no_mismatch_tag():
    """Verify that when chainId query fails (timeout or 429), rejection_reason must NOT state CHAIN_ID_MISMATCH."""
    def mock_timeout_execute(url, method, params, alias, pacer=None, timeout_s=10.0, target_rps=2.0):
        return {
            "alias": alias, "method": method, "start_utc": "2026-10-09T14:00:00Z",
            "request": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            "status_code": 0, "latency_ms": 10000, "response_bytes_len": 0,
            "response_sha256": None, "response_json": None,
            "error_class": "URLError", "error_message": "<urlopen error timed out>",
            "end_utc": "2026-10-09T14:00:10Z", "raw_response_str": None,
        }

    with tempfile.TemporaryDirectory() as tmp_dir:
        with patch("tools.onchain_research.gen_rg06_probe.execute_single_rpc_request", side_effect=mock_timeout_execute):
            summary = evaluate_endpoint_capabilities(
                alias="rh_mock_timeout",
                url="https://mock.timeout.test",
                pacer=None,
                output_raw_dir=tmp_dir,
            )

    assert summary["chain_id_verified"] is False
    assert summary["chain_id_observed"] is None
    assert summary["status"] == "REJECTED"
    # Crucial assertion: unseen chainId cannot assert mismatch
    assert "CHAIN_ID_MISMATCH" not in summary["rejection_reason"]
    assert "CHAIN_ID_QUERY_FAILED" in summary["rejection_reason"]


def test_raw_telemetry_reconciliation_table():
    """Offline reconciliation test verifying frozen raw telemetry files and SHA integrity."""
    import hashlib

    raw_dir = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rg06"
    nodeflare_raw = os.path.join(raw_dir, "probe_raw_rh_nodeflare.json")
    routeme_raw = os.path.join(raw_dir, "probe_raw_rh_routeme.json")
    summary_raw = os.path.join(raw_dir, "rg06_probe_summary.json")

    # 1. File existence
    assert os.path.exists(nodeflare_raw), f"Missing {nodeflare_raw}"
    assert os.path.exists(routeme_raw), f"Missing {routeme_raw}"
    assert os.path.exists(summary_raw), f"Missing {summary_raw}"

    # 2. File whole-bytes SHA256 integrity
    def file_sha256(path: str) -> str:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    nodeflare_file_sha = file_sha256(nodeflare_raw)
    routeme_file_sha = file_sha256(routeme_raw)
    summary_file_sha = file_sha256(summary_raw)

    assert nodeflare_file_sha == "93260ba2c96869d99ffd1305a691960a61d9440137eacda9628c747b91087777"
    assert routeme_file_sha == "f5d8b1084c5531833672a397b604f01d67cd443ef25b42aa4cf2ea655e1e9933"
    assert summary_file_sha == "0b95816d0642f9cae1091490393d88d44095ae28bc79a67ef02830a433dc0719"

    # 3. Read and reconcile telemetry fields
    with open(nodeflare_raw, "r", encoding="utf-8") as f:
        data_nodeflare = json.load(f)
    with open(routeme_raw, "r", encoding="utf-8") as f:
        data_routeme = json.load(f)

    # Self-reference embedded hash is NOT file whole-bytes hash
    assert data_nodeflare["raw_file_sha256"] != nodeflare_file_sha
    assert data_routeme["raw_file_sha256"] != routeme_file_sha

    # Exactly 1 request each
    assert data_nodeflare["total_requests"] == 1
    assert data_routeme["total_requests"] == 1
    assert len(data_nodeflare["telemetry_requests"]) == 1
    assert len(data_routeme["telemetry_requests"]) == 1
    assert data_nodeflare["telemetry_requests"][0]["method"] == "eth_chainId"
    assert data_routeme["telemetry_requests"][0]["method"] == "eth_chainId"

    # Telemetry latency check: routeme is strictly 488ms (not 3021ms)
    assert data_routeme["telemetry_requests"][0]["latency_ms"] == 488
    assert data_nodeflare["telemetry_requests"][0]["latency_ms"] == 10020

    # Response bytes SHA check
    assert data_nodeflare["telemetry_requests"][0]["response_sha256"] is None
    assert data_routeme["telemetry_requests"][0]["response_sha256"] == (
        "9926889e7012d39c9313b7f767f6d45deb0bb1f4e8728b90a7b0d050b03b4c15"
    )
    assert data_routeme["telemetry_requests"][0]["response_bytes_len"] == 198

    # Capabilities: unprobed / degenerate (not 0, not confirmed capable)
    assert data_nodeflare["capabilities"]["head_state"] is False
    assert data_routeme["capabilities"]["head_state"] is False

    # 4. rh_rpc_pool.json integrity check
    pool_file = os.path.join(REPO_ROOT, "tools", "onchain_research", "rh_rpc_pool.json")
    with open(pool_file, "r", encoding="utf-8") as f:
        pool = json.load(f)

    # Existing endpoints cap/rps/Alchemy unchanged
    pocket = next(ep for ep in pool["endpoints"] if ep["alias"] == "rh_pocket")
    assert pocket["rps"] == 2.0 and pocket["enabled"] is True
    alchemy = next(ep for ep in pool["endpoints"] if ep["alias"] == "rh_alchemy_lastresort")
    assert alchemy["tier"] == 2 and alchemy["enabled"] is False and alchemy["priority"] == 100

    # Rejection reasons clean
    rej_nodeflare = next(r for r in pool["rejected_candidates"] if "nodeflare" in r["url"])
    rej_routeme = next(r for r in pool["rejected_candidates"] if "routeme" in r["url"])
    assert "CHAIN_ID_MISMATCH" not in rej_nodeflare["reason"]
    assert "CHAIN_ID_MISMATCH" not in rej_routeme["reason"]
    assert "timeout" in rej_nodeflare["reason"]
    assert "429" in rej_routeme["reason"]


