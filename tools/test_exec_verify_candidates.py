# TEST_FIXTURE_ONLY
"""
tools/test_exec_verify_candidates.py: Hermetic unit and regression tests for R14-EXECV.

Strictly complies with SPEC.md and Anti-Fabrication Principles:
- Hermetic tests with mock client: zero network requests, zero live RPC, zero solc requirement.
- Verifies applicability pre-filtering: V4/V2/unsupported venues trigger NO RPC calls.
- Verifies RPC call budget enforcement and exact stop on limit with BUDGET_EXHAUSTED.
- Verifies revert data persistence (raw hex and keccak-based decoded errors).
- Verifies exact mathematical calculation of realized_net and sim_minus_quote.
- Verifies missing gas_cost_usdg is strictly labeled as UNKNOWN.
- Verifies function selector derivation equals keccak256 of contracts/ExecSimArb.sol signatures.
- Verifies degenerate segment detection (n < 3) and variable-assembled dynamic conclusions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent

from tools.exec_verify_candidates import (
    EXECUTE_ARB_SELECTOR,
    PROBE_TRANSFER_SELECTOR,
    SLOT0_SELECTOR,
    BudgetedRpcClient,
    BudgetExhaustedError,
    assemble_conclusion,
    classify_exec_revert,
    compute_selector,
    decode_revert_data,
    determine_applicability,
    run_verification,
    analyze_segments,
)


class MockRpcClient:
    """Hermetic mock RPC client tracking call count and returning pre-configured responses."""

    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.responses = responses or {}
        self.call_history: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list, **kwargs) -> Dict[str, Any]:
        self.call_history.append({"method": method, "params": params})

        # Match by calldata selector or method
        if method == "eth_call" and params and isinstance(params[0], dict):
            data = str(params[0].get("data", ""))
            sel = data[:10].lower() if len(data) >= 10 else data.lower()
            if sel in self.responses:
                return self.responses[sel]
            if "default_eth_call" in self.responses:
                return self.responses["default_eth_call"]

        if method in self.responses:
            return self.responses[method]

        return {"ok": True, "result": "0x0"}


def test_selector_keccak_derivation_from_exec_sim_arb():
    """
    Asserts executeArb and probeTransfer selectors match keccak256
    of their Solidity function signatures in contracts/ExecSimArb.sol.
    """
    sol_path = ROOT / "contracts" / "ExecSimArb.sol"
    assert sol_path.is_file(), "ExecSimArb.sol missing"

    content = sol_path.read_text(encoding="utf-8")
    assert "function executeArb(" in content
    assert "function probeTransfer(" in content

    # 1. executeArb signature
    arb_sig = "executeArb(address,address,address,address,uint8,uint256)"
    k_arb = keccak.new(digest_bits=256).update(arb_sig.encode("utf-8")).hexdigest()[:8]
    expected_arb_selector = "0x" + k_arb
    assert expected_arb_selector == "0xe26a7aa8"
    assert EXECUTE_ARB_SELECTOR == expected_arb_selector
    assert compute_selector(arb_sig) == expected_arb_selector

    # 2. probeTransfer signature
    probe_sig = "probeTransfer(address,address,uint256)"
    k_probe = keccak.new(digest_bits=256).update(probe_sig.encode("utf-8")).hexdigest()[:8]
    expected_probe_selector = "0x" + k_probe
    assert expected_probe_selector == "0xd48dba97"
    assert PROBE_TRANSFER_SELECTOR == expected_probe_selector
    assert compute_selector(probe_sig) == expected_probe_selector

    # 3. slot0() signature
    slot0_sig = "slot0()"
    k_slot0 = keccak.new(digest_bits=256).update(slot0_sig.encode("utf-8")).hexdigest()[:8]
    expected_slot0_selector = "0x" + k_slot0
    assert expected_slot0_selector == "0x3850c7bd"
    assert SLOT0_SELECTOR == expected_slot0_selector
    assert compute_selector(slot0_sig) == expected_slot0_selector


def test_applicability_venues_and_zero_rpc(tmp_path: Path):
    """
    Asserts that V4, V2, and unsupported other venues (including non-QUOTED V3 forks)
    are identified prior to RPC calls and dispatch ZERO RPC requests.
    """
    mock_client = MockRpcClient()

    episodes = [
        # 1. Leg A V4
        {
            "episode_id": "ep-v4-side-a",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v4",
            "venue_b": "uniswap_v3",
            "is_v4": True,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
        # 2. Leg B V2
        {
            "episode_id": "ep-v2-side-b",
            "status": "QUOTED",
            "net_profit_usdg": 12.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "other_v2_factory_0x8bceaa40",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
        # 3. Leg A other V3 factory with non-QUOTED status
        {
            "episode_id": "ep-other-v3",
            "status": "FAILED",
            "net_profit_usdg": 15.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "other_v3_factory_0xe51960f1",
            "venue_b": "uniswap_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=10,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    # Assert 0 RPC calls were made because none are applicable
    assert len(mock_client.call_history) == 0, "No RPC calls should be made for unapplicable candidates"

    c_by_id = {c["episode_id"]: c for c in res["candidates"]}
    assert len(c_by_id) == 3
    assert c_by_id["ep-v4-side-a"]["verification_status"] == "UNSUPPORTED_EXEC_VENUE_V4"
    assert c_by_id["ep-v2-side-b"]["verification_status"] == "UNSUPPORTED_EXEC_VENUE_V2"
    assert c_by_id["ep-other-v3"]["verification_status"] == "UNSUPPORTED_EXEC_VENUE_OTHER"

    app_counts = res["summary"]["applicability_counts"]
    assert app_counts.get("UNSUPPORTED_EXEC_VENUE_V4") == 1
    assert app_counts.get("UNSUPPORTED_EXEC_VENUE_V2") == 1
    assert app_counts.get("UNSUPPORTED_EXEC_VENUE_OTHER") == 1
    assert app_counts.get("APPLICABLE", 0) == 0
    assert app_counts.get("APPLICABLE_V3_FORK", 0) == 0


def test_call_budget_enforcement_stops_at_limit(tmp_path: Path):
    """
    Asserts that total RPC calls are strictly capped by --max-calls,
    stops immediately when exhausted, and flags BUDGET_EXHAUSTED.
    """
    mock_client = MockRpcClient()

    episodes = [
        {
            "episode_id": f"ep-app-{i}",
            "status": "QUOTED",
            "net_profit_usdg": 50.0 - i,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
        for i in range(10)
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    max_budget = 4
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=10,
        max_calls=max_budget,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rpc_stats = res["summary"]["rpc_calls"]
    assert rpc_stats["total_calls"] == max_budget, f"Calls ({rpc_stats['total_calls']}) must equal max_budget ({max_budget})"
    assert rpc_stats["budget_exhausted"] is True, "Must report budget_exhausted=True"

    # Verify BUDGET_EXHAUSTED appears in summary failures and candidates
    assert res["summary"]["failure_counts"].get("BUDGET_EXHAUSTED", 0) > 0
    exhausted_candidates = [
        c for c in res["candidates"] if c.get("verification_status") == "BUDGET_EXHAUSTED"
    ]
    assert len(exhausted_candidates) > 0


def test_realized_net_exact_calculation(tmp_path: Path):
    """
    Asserts exact calculation of:
    - realized_gross_usdg = (final_out - amount_in) / scale
    - realized_net_usdg = realized_gross_usdg - gas_cost_usdg
    - sim_minus_quote = realized_net_usdg - quoted_net
    """
    opt_size = 200.0
    gas_cost = 0.08
    quoted_net = 15.0

    # Build ArbResult return data:
    # finalOut = 225 USDG (225 * 10^6), amountIn = 200 USDG (200 * 10^6) -> gross = 25 USDG
    amount_in_raw = int(opt_size * 10**6)
    final_out_raw = int(225.0 * 10**6)
    gross_profit_raw = final_out_raw - amount_in_raw

    # ABI encode ArbResult: head (0x20), success (1), intermediate (0), finalOut, grossProfit, errorOffset (0xa0), errorLen (0)
    arb_ret_bytes = (
        (32).to_bytes(32, "big")  # offset to struct
        + (1).to_bytes(32, "big")  # success = true
        + (0).to_bytes(32, "big")  # intermediate
        + final_out_raw.to_bytes(32, "big")  # finalOut
        + gross_profit_raw.to_bytes(32, "big", signed=True)  # grossProfit
        + (160).to_bytes(32, "big")  # errorReason offset
        + (0).to_bytes(32, "big")  # errorReason length
    )

    # probeTransfer return: sent = 1000, received = 1000 (0 tax)
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    # balanceOf return: 1234567890 for slot discovery
    bal_ret_bytes = (1234567890).to_bytes(32, "big")

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_ret_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    episodes = [
        {
            "episode_id": "ep-realized-calc",
            "status": "QUOTED",
            "net_profit_usdg": quoted_net,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
            ],
            "optimal_size_usdg": opt_size,
            "gas_cost_usdg": gas_cost,
        }
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "VERIFIED"
    assert rec["realized_gross_usdg"] == 25.0
    expected_net = round(25.0 - gas_cost, 6)
    assert rec["realized_net_usdg"] == expected_net
    expected_delta = round(expected_net - quoted_net, 6)
    assert rec["sim_minus_quote"] == expected_delta


def test_gas_missing_marks_unknown(tmp_path: Path):
    """
    Asserts that when gas_cost_usdg is missing / None,
    realized_net, sim_minus_quote, and gas_cost_usdg are explicitly marked UNKNOWN.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")
    arb_ret_bytes = (
        (32).to_bytes(32, "big")
        + (1).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (110 * 10**6).to_bytes(32, "big")
        + (10 * 10**6).to_bytes(32, "big", signed=True)
        + (160).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_ret_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    episodes = [
        {
            "episode_id": "ep-missing-gas",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": None,  # Missing gas cost
        }
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["gas_cost_usdg"] == "UNKNOWN"
    assert rec["realized_net_usdg"] == "UNKNOWN"
    assert rec["sim_minus_quote"] == "UNKNOWN"
    assert rec["verification_status"] == "UNKNOWN"


def test_exec_revert_logging_and_decoding(tmp_path: Path):
    """
    Asserts that executeArb reverts are recorded with raw revert data
    and decoded using keccak-computed error signatures.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    # Build revert data: Error("SPL") with keccak Error(string) selector
    err_msg = b"SPL"
    err_str_bytes = (
        (32).to_bytes(32, "big")
        + len(err_msg).to_bytes(32, "big")
        + err_msg.ljust(32, b"\x00")
    )
    sel_error = compute_selector("Error(string)")
    raw_revert_data = sel_error + err_str_bytes.hex()

    # ArbResult struct with success = false
    err_bytes = bytes.fromhex(raw_revert_data[2:])
    arb_fail_bytes = (
        (32).to_bytes(32, "big")
        + (0).to_bytes(32, "big")  # success = false
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (160).to_bytes(32, "big")  # errorOffset
        + len(err_bytes).to_bytes(32, "big")
        + err_bytes.ljust(((len(err_bytes) + 31) // 32) * 32, b"\x00")
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_fail_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    episodes = [
        {
            "episode_id": "ep-revert-test",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "EXEC_REVERT"
    assert rec["revert_raw_data"] is not None
    assert "SPL" in rec["revert_decoded"]
    assert rec["realized_net_usdg"] == -0.05


def test_slot_probe_failed_classification(tmp_path: Path):
    """
    Asserts that failure to discover token balance storage slot
    correctly classifies candidate as SLOT_PROBE_FAILED and stops execution.
    """
    # Probe returns 0 balance (no slot matches 1234567890)
    mock_client = MockRpcClient({"0x70a08231": {"ok": True, "result": "0x0"}})

    episodes = [
        {
            "episode_id": "ep-slot-fail",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "SLOT_PROBE_FAILED"
    assert res["summary"]["failure_counts"].get("SLOT_PROBE_FAILED") == 1


def test_transfer_restricted_classification(tmp_path: Path):
    """
    Asserts that tokens exhibiting transfer fees or restrictions
    are categorized as TRANSFER_RESTRICTED.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    # probeTransfer showing sent = 1000, received = 900 (10% tax deducted)
    tax_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (900 * 10**6).to_bytes(32, "big")

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + tax_ret_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    episodes = [
        {
            "episode_id": "ep-tax-test",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
    ]

    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "TRANSFER_RESTRICTED"
    assert res["summary"]["failure_counts"].get("TRANSFER_RESTRICTED") == 1


def test_degenerate_segment_detection():
    """
    Asserts that strata with small sample counts (n < 3) are flagged as DEGENERATE
    and recorded in degenerate_segments per Anti-Fabrication Principle 3.
    """
    candidates = [
        # Segment 1: n = 1 (< 3, DEGENERATE)
        {
            "episode_id": "ep-1",
            "segment": "thin_segment",
            "applicability": "APPLICABLE",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 10.0,
            "quoted_net_profit_usdg": 8.0,
            "sim_minus_quote": 2.0,
        },
        # Segment 2: n = 4 (>= 3, VALID)
        {
            "episode_id": "ep-2",
            "segment": "thick_segment",
            "applicability": "APPLICABLE",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 5.0,
            "quoted_net_profit_usdg": 4.0,
            "sim_minus_quote": 1.0,
        },
        {
            "episode_id": "ep-3",
            "segment": "thick_segment",
            "applicability": "APPLICABLE",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 6.0,
            "quoted_net_profit_usdg": 5.0,
            "sim_minus_quote": 1.0,
        },
        {
            "episode_id": "ep-4",
            "segment": "thick_segment",
            "applicability": "APPLICABLE",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 7.0,
            "quoted_net_profit_usdg": 6.0,
            "sim_minus_quote": 1.0,
        },
        {
            "episode_id": "ep-5",
            "segment": "thick_segment",
            "applicability": "APPLICABLE",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 8.0,
            "quoted_net_profit_usdg": 7.0,
            "sim_minus_quote": 1.0,
        },
    ]

    segments, degenerate_list = analyze_segments(candidates)

    assert "thin_segment" in degenerate_list
    assert segments["thin_segment"]["is_degenerate"] is True
    assert segments["thin_segment"]["status"] == "DEGENERATE"

    assert "thick_segment" not in degenerate_list
    assert segments["thick_segment"]["is_degenerate"] is False
    assert segments["thick_segment"]["status"] == "VALID"


def test_conclusion_variable_assembly_and_flipping():
    """
    Asserts conclusion string is assembled dynamically from variables,
    has zero formatting artifacts, and flips properly between positive, negative, and insufficient evidence.
    """
    # 1. Insufficient evidence scenario (verified_total_count = 0)
    conc_insufficient = assemble_conclusion(
        total_screened=10,
        applicability_counts={"APPLICABLE": 5, "UNSUPPORTED_EXEC_VENUE_V4": 5},
        failure_counts={"EXEC_REVERT": 5},
        verified_pos_count=0,
        verified_total_count=0,
        realized_net_sum=0.0,
        quoted_net_sum=150.0,
        delta_sum=-150.0,
        budget_exhausted=False,
        degenerate_segments=["thin_seg"],
    )
    assert "证据不足" in conc_insufficient
    assert "verdict=INSUFFICIENT_EVIDENCE" in conc_insufficient
    assert "thin_seg" in conc_insufficient
    assert "不要粉饰" not in conc_insufficient
    assert "{" not in conc_insufficient and "}" not in conc_insufficient

    # 2. Negative scenario (verified_total_count = 5, verified_pos_count = 0)
    conc_neg = assemble_conclusion(
        total_screened=10,
        applicability_counts={"APPLICABLE": 5, "UNSUPPORTED_EXEC_VENUE_V4": 5},
        failure_counts={},
        verified_pos_count=0,
        verified_total_count=5,
        realized_net_sum=-0.25,
        quoted_net_sum=150.0,
        delta_sum=-150.25,
        budget_exhausted=False,
        degenerate_segments=[],
    )
    assert "结论为负" in conc_neg
    assert "verdict=NEGATIVE" in conc_neg
    assert "实得正净利笔数为 0" in conc_neg
    assert "不要粉饰" not in conc_neg
    assert "{" not in conc_neg and "}" not in conc_neg

    # 3. Positive scenario (verified_total_count = 5, verified_pos_count = 3)
    conc_pos = assemble_conclusion(
        total_screened=10,
        applicability_counts={"APPLICABLE": 10},
        failure_counts={},
        verified_pos_count=3,
        verified_total_count=5,
        realized_net_sum=45.123456,
        quoted_net_sum=40.0,
        delta_sum=5.123456,
        budget_exhausted=False,
        degenerate_segments=[],
    )
    assert "发现正净利样本" in conc_pos
    assert "verdict=POSITIVE_SAMPLES_FOUND" in conc_pos
    assert "45.123456 USDG" in conc_pos
    assert "5.123456 USDG" in conc_pos
    assert "不要粉饰" not in conc_pos
    assert "{" not in conc_pos and "}" not in conc_pos


def test_v3_fork_quoted_applicable_and_dispatches_rpc(tmp_path: Path):
    """
    Asserts that other_v3_factory_* with status=='QUOTED' is classified as APPLICABLE_V3_FORK
    and dispatches execution simulation RPC requests.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")
    arb_ret_bytes = (
        (32).to_bytes(32, "big")
        + (1).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (120 * 10**6).to_bytes(32, "big")
        + (20 * 10**6).to_bytes(32, "big", signed=True)
        + (160).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_ret_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    ep = {
        "episode_id": "ep-fork-quoted",
        "status": "QUOTED",
        "net_profit_usdg": 18.0,
        "pool_a": "0xaaa1111111111111111111111111111111111111",
        "pool_b": "0xaaa2222222222222222222222222222222222222",
        "venue_a": "other_v3_factory_0xe51960f1",
        "venue_b": "uniswap_v3",
        "is_v4": False,
        "tokens": [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        ],
        "optimal_size_usdg": 100,
        "gas_cost_usdg": 0.05,
    }

    # 1. Direct applicability check
    app_status, app_reason = determine_applicability(ep)
    assert app_status == "APPLICABLE_V3_FORK"
    assert "QUOTED" in app_reason

    # 2. End-to-end verification run
    radar_file = tmp_path / "radar_fork.json"
    radar_file.write_text(json.dumps({"sampled_episodes": [ep]}), encoding="utf-8")
    out_file = tmp_path / "out_fork.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    # Must have dispatched RPC requests
    assert len(mock_client.call_history) > 0, "APPLICABLE_V3_FORK candidate must dispatch RPC calls"
    rec = res["candidates"][0]
    assert rec["applicability"] == "APPLICABLE_V3_FORK"
    assert rec["verification_status"] == "VERIFIED"
    assert rec["realized_gross_usdg"] == 20.0
    assert rec["realized_net_usdg"] == 19.95


def test_v3_fork_non_quoted_unsupported_and_zero_rpc(tmp_path: Path):
    """
    Asserts that other_v3_factory_* with status!='QUOTED' is classified as
    UNSUPPORTED_EXEC_VENUE_OTHER and dispatches ZERO RPC requests.
    """
    mock_client = MockRpcClient()

    ep = {
        "episode_id": "ep-fork-nonquoted",
        "status": "FAILED",
        "net_profit_usdg": 18.0,
        "pool_a": "0xaaa1111111111111111111111111111111111111",
        "pool_b": "0xaaa2222222222222222222222222222222222222",
        "venue_a": "other_v3_factory_0xe51960f1",
        "venue_b": "uniswap_v3",
        "is_v4": False,
        "tokens": [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        ],
        "optimal_size_usdg": 100,
        "gas_cost_usdg": 0.05,
    }

    # 1. Direct applicability check
    app_status, app_reason = determine_applicability(ep)
    assert app_status == "UNSUPPORTED_EXEC_VENUE_OTHER"
    assert "without QUOTED status" in app_reason

    # 2. Verification run
    radar_file = tmp_path / "radar_fork_nq.json"
    radar_file.write_text(json.dumps({"sampled_episodes": [ep]}), encoding="utf-8")
    out_file = tmp_path / "out_fork_nq.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    # Must NOT dispatch any RPC requests
    assert len(mock_client.call_history) == 0, "Non-QUOTED fork must dispatch ZERO RPC calls"
    rec = res["candidates"][0]
    assert rec["applicability"] == "UNSUPPORTED_EXEC_VENUE_OTHER"
    assert rec["verification_status"] == "UNSUPPORTED_EXEC_VENUE_OTHER"


def test_callback_unsupported_revert_classification(tmp_path: Path):
    """
    Asserts that executeArb reverts with unknown/unsupported callback errors
    are classified as EXEC_REVERT_CALLBACK_UNSUPPORTED and separated from other reverts.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    # Encode Error("UNKNOWN_CALLBACK")
    err_msg = b"UNKNOWN_CALLBACK"
    err_str_bytes = (
        (32).to_bytes(32, "big")
        + len(err_msg).to_bytes(32, "big")
        + err_msg.ljust(32, b"\x00")
    )
    sel_error = compute_selector("Error(string)")
    raw_revert_data = sel_error + err_str_bytes.hex()

    err_bytes = bytes.fromhex(raw_revert_data[2:])
    arb_fail_bytes = (
        (32).to_bytes(32, "big")
        + (0).to_bytes(32, "big")  # success = false
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (160).to_bytes(32, "big")
        + len(err_bytes).to_bytes(32, "big")
        + err_bytes.ljust(((len(err_bytes) + 31) // 32) * 32, b"\x00")
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_fail_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    ep = {
        "episode_id": "ep-callback-unsupported",
        "status": "QUOTED",
        "net_profit_usdg": 10.0,
        "pool_a": "0xaaa1111111111111111111111111111111111111",
        "pool_b": "0xaaa2222222222222222222222222222222222222",
        "venue_a": "other_v3_factory_0xe51960f1",
        "venue_b": "uniswap_v3",
        "is_v4": False,
        "tokens": [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        ],
        "optimal_size_usdg": 100,
        "gas_cost_usdg": 0.05,
    }

    radar_file = tmp_path / "radar_cb.json"
    radar_file.write_text(json.dumps({"sampled_episodes": [ep]}), encoding="utf-8")
    out_file = tmp_path / "out_cb.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "EXEC_REVERT_CALLBACK_UNSUPPORTED"
    assert "UNKNOWN_CALLBACK" in rec["revert_decoded"]
    assert res["summary"]["failure_counts"].get("EXEC_REVERT_CALLBACK_UNSUPPORTED") == 1
    assert "EXEC_REVERT_CALLBACK_UNSUPPORTED: 1 笔" in res["summary"]["conclusion"]


def test_revert_unclassified_when_cannot_determine(tmp_path: Path):
    """
    Asserts that executeArb reverts with unidentifiable/empty error data
    are classified as EXEC_REVERT_UNCLASSIFIED.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    # ArbResult struct with success = false and errorLen = 0 (empty revert)
    arb_fail_bytes = (
        (32).to_bytes(32, "big")
        + (0).to_bytes(32, "big")  # success = false
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (160).to_bytes(32, "big")  # errorOffset
        + (0).to_bytes(32, "big")  # errorLen = 0
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + arb_fail_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    ep = {
        "episode_id": "ep-unclassified-revert",
        "status": "QUOTED",
        "net_profit_usdg": 10.0,
        "pool_a": "0xaaa1111111111111111111111111111111111111",
        "pool_b": "0xaaa2222222222222222222222222222222222222",
        "venue_a": "uniswap_v3",
        "venue_b": "ramses_v3",
        "is_v4": False,
        "tokens": [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        ],
        "optimal_size_usdg": 100,
        "gas_cost_usdg": 0.05,
    }

    radar_file = tmp_path / "radar_unclass.json"
    radar_file.write_text(json.dumps({"sampled_episodes": [ep]}), encoding="utf-8")
    out_file = tmp_path / "out_unclass.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=1,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    rec = res["candidates"][0]
    assert rec["verification_status"] == "EXEC_REVERT_UNCLASSIFIED"
    assert res["summary"]["failure_counts"].get("EXEC_REVERT_UNCLASSIFIED") == 1


def test_no_4byte_hex_literals_in_source():
    """
    Asserts that tools/exec_verify_candidates.py contains zero 4-byte hex literals.
    All selectors must be computed dynamically via keccak256.
    """
    import re
    src_file = ROOT / "tools" / "exec_verify_candidates.py"
    text = src_file.read_text(encoding="utf-8")

    pat = re.compile(r"\"0x[0-9a-fA-F]{8}\"")
    matches = pat.findall(text)
    assert len(matches) == 0, f"Found hardcoded 4-byte selector literals: {matches}"


def test_verdict_offline_insufficient_evidence(tmp_path: Path):
    """
    Asserts that in --offline mode (offline_only=True), verdict is strictly INSUFFICIENT_EVIDENCE
    with reason OFFLINE_NO_RPC and verified count == 0.
    """
    ep = {
        "episode_id": "ep-offline-1",
        "status": "QUOTED",
        "net_profit_usdg": 10.0,
        "pool_a": "0xaaa1111111111111111111111111111111111111",
        "pool_b": "0xaaa2222222222222222222222222222222222222",
        "venue_a": "uniswap_v3",
        "venue_b": "ramses_v3",
        "is_v4": False,
        "tokens": [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        ],
        "optimal_size_usdg": 100,
        "gas_cost_usdg": 0.05,
    }
    radar_file = tmp_path / "radar_off.json"
    radar_file.write_text(json.dumps({"sampled_episodes": [ep]}), encoding="utf-8")
    out_file = tmp_path / "out_off.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=10,
        max_calls=50,
        out_path=out_file,
        offline_only=True,
    )

    summary = res["summary"]
    assert summary["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert summary["verdict_reason"] == "OFFLINE_NO_RPC"
    assert summary["verified_execution_count"] == 0
    assert "verdict=INSUFFICIENT_EVIDENCE" in summary["conclusion"]
    assert "OFFLINE_NO_RPC" in summary["conclusion"]


def test_verdict_negative_when_five_verified_zero_positive(tmp_path: Path):
    """
    Asserts that when n_verified = 5 and verified_pos_count = 0 in a non-degenerate segment,
    verdict is strictly NEGATIVE.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    def make_arb_res(amt: int):
        return (
            (32).to_bytes(32, "big")
            + (1).to_bytes(32, "big")
            + (0).to_bytes(32, "big")
            + amt.to_bytes(32, "big")
            + (0).to_bytes(32, "big", signed=True)
            + (160).to_bytes(32, "big")
            + (0).to_bytes(32, "big")
        )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + make_arb_res(100 * 10**6).hex()},
    }
    mock_client = MockRpcClient(responses)

    episodes = [
        {
            "episode_id": f"ep-neg-{i}",
            "status": "QUOTED",
            "net_profit_usdg": 5.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
        for i in range(5)
    ]

    radar_file = tmp_path / "radar_neg.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")
    out_file = tmp_path / "out_neg.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=5,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    summary = res["summary"]
    assert summary["verified_execution_count"] == 5
    assert summary["verified_positive_net_count"] == 0
    assert summary["verdict"] == "NEGATIVE"
    assert "verdict=NEGATIVE" in summary["conclusion"]
    assert "结论为负" in summary["conclusion"]
    assert "不要粉饰" not in summary["conclusion"]


def test_verdict_positive_samples_found_when_two_positive(tmp_path: Path):
    """
    Asserts that when n_verified = 5 and verified_pos_count = 2 in a valid segment,
    verdict is strictly POSITIVE_SAMPLES_FOUND, reporting counts and profits.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")

    pos_arb_bytes = (
        (32).to_bytes(32, "big")
        + (1).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (110 * 10**6).to_bytes(32, "big")  # 10 USDG profit
        + (10 * 10**6).to_bytes(32, "big", signed=True)
        + (160).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
    )
    flat_arb_bytes = (
        (32).to_bytes(32, "big")
        + (1).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (100 * 10**6).to_bytes(32, "big")  # 0 profit, net < 0 due to gas
        + (0).to_bytes(32, "big", signed=True)
        + (160).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
    )

    class AlternatingMockClient:
        def __init__(self):
            self.call_history = []
            self.execute_arb_count = 0

        def call_raw(self, method: str, params: list, **kwargs):
            self.call_history.append({"method": method, "params": params})
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = str(params[0].get("data", ""))
                if data.startswith(EXECUTE_ARB_SELECTOR.lower()):
                    self.execute_arb_count += 1
                    if self.execute_arb_count in (1, 2):
                        return {"ok": True, "result": "0x" + pos_arb_bytes.hex()}
                    else:
                        return {"ok": True, "result": "0x" + flat_arb_bytes.hex()}
                elif data.startswith(PROBE_TRANSFER_SELECTOR.lower()):
                    return {"ok": True, "result": "0x" + probe_ret_bytes.hex()}
                elif data.startswith("0x70a08231"):
                    return {"ok": True, "result": "0x" + bal_ret_bytes.hex()}
            return {"ok": True, "result": "0x0"}

    mock_client = AlternatingMockClient()

    episodes = [
        {
            "episode_id": f"ep-pos-{i}",
            "status": "QUOTED",
            "net_profit_usdg": 5.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
        for i in range(5)
    ]

    radar_file = tmp_path / "radar_pos.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")
    out_file = tmp_path / "out_pos.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=5,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    summary = res["summary"]
    assert summary["verified_execution_count"] == 5
    assert summary["verified_positive_net_count"] == 2
    assert summary["verdict"] == "POSITIVE_SAMPLES_FOUND"
    assert summary["realized_net_profit_sum_usdg"] > 0
    assert "verdict=POSITIVE_SAMPLES_FOUND" in summary["conclusion"]
    assert "实得正净利笔数 2 笔" in summary["conclusion"]


def test_verdict_insufficient_evidence_when_all_segments_degenerate(tmp_path: Path):
    """
    Asserts that when all segments are marked DEGENERATE (e.g. n < 3 in every segment),
    verdict is strictly INSUFFICIENT_EVIDENCE even if n_verified >= 3.
    """
    bal_ret_bytes = (1234567890).to_bytes(32, "big")
    probe_ret_bytes = (1000 * 10**6).to_bytes(32, "big") + (1000 * 10**6).to_bytes(32, "big")
    pos_arb_bytes = (
        (32).to_bytes(32, "big")
        + (1).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
        + (110 * 10**6).to_bytes(32, "big")
        + (10 * 10**6).to_bytes(32, "big", signed=True)
        + (160).to_bytes(32, "big")
        + (0).to_bytes(32, "big")
    )

    responses = {
        "0x70a08231": {"ok": True, "result": "0x" + bal_ret_bytes.hex()},
        PROBE_TRANSFER_SELECTOR.lower(): {"ok": True, "result": "0x" + probe_ret_bytes.hex()},
        EXECUTE_ARB_SELECTOR.lower(): {"ok": True, "result": "0x" + pos_arb_bytes.hex()},
    }
    mock_client = MockRpcClient(responses)

    # 4 candidates split into 2 different segments, each segment has count = 2 (< 3 -> DEGENERATE)
    episodes = [
        # Segment 1: MAINSTREAM (2 episodes < 3)
        {
            "episode_id": f"ep-degen-main-{i}",
            "status": "QUOTED",
            "net_profit_usdg": 5.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
        for i in range(2)
    ] + [
        # Segment 2: NICHE_V3_FORK (2 episodes < 3)
        {
            "episode_id": f"ep-degen-fork-{i}",
            "status": "QUOTED",
            "net_profit_usdg": 5.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "other_v3_factory_0x1ac9db4a",
            "venue_b": "ramses_v3",
            "is_v4": False,
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x1111111111111111111111111111111111111111",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        }
        for i in range(2)
    ]

    radar_file = tmp_path / "radar_degen.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")
    out_file = tmp_path / "out_degen.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=4,
        max_calls=50,
        out_path=out_file,
        client=mock_client,
        bytecode="0x608060",
    )

    summary = res["summary"]
    assert summary["verified_execution_count"] == 4
    assert len(summary["valid_segments"]) == 0
    assert len(summary["degenerate_segments"]) == 2
    assert summary["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert "ALL_SEGMENTS_DEGENERATE" in summary["verdict_reason"]
    assert "verdict=INSUFFICIENT_EVIDENCE" in summary["conclusion"]


def test_classify_segment_actually_called_from_census(tmp_path: Path):
    """
    Asserts that candidate episodes are classified by tools.longtail_census.classify_segment
    and strictly match census segment names, with zero coarse venue fallback strings.
    """
    from tools.longtail_census import ALL_SEGMENTS

    episodes = [
        # 1. Mainstream WETH/USDG
        {
            "episode_id": "ep-main",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v3",
            "venue_b": "ramses_v3",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
        # 2. V4 Plain
        {
            "episode_id": "ep-v4",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "uniswap_v4",
            "venue_b": "uniswap_v3",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
        # 3. NICHE_V3_FORK
        {
            "episode_id": "ep-fork",
            "status": "QUOTED",
            "net_profit_usdg": 10.0,
            "pool_a": "0xaaa1111111111111111111111111111111111111",
            "pool_b": "0xaaa2222222222222222222222222222222222222",
            "venue_a": "other_v3_factory_0xe51960f1",
            "venue_b": "ramses_v3",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x1111111111111111111111111111111111111111",
            ],
            "optimal_size_usdg": 100,
            "gas_cost_usdg": 0.05,
        },
    ]

    radar_file = tmp_path / "radar_census.json"
    radar_file.write_text(json.dumps({"sampled_episodes": episodes}), encoding="utf-8")
    out_file = tmp_path / "out_census.json"

    res = run_verification(
        radar_path=radar_file,
        registry_path=ROOT / "data" / "pool_registry.json",
        contracts_toml_path=ROOT / "config" / "contracts.toml",
        max_candidates=10,
        max_calls=50,
        out_path=out_file,
        offline_only=True,
    )

    c_map = {c["episode_id"]: c for c in res["candidates"]}
    assert c_map["ep-main"]["segment"] == "MAINSTREAM"
    assert c_map["ep-v4"]["segment"] == "V4_PLAIN"
    assert c_map["ep-fork"]["segment"] == "NICHE_V3_FORK"

    for c in res["candidates"]:
        assert c["segment"] in ALL_SEGMENTS
        assert "__" not in c["segment"]
        assert c["segment_method_note"] == "tools.longtail_census.classify_segment"

    assert res["summary"]["segment_methodology"] == "tools.longtail_census.classify_segment"


def test_no_forbidden_prompt_phrases_in_source():
    """
    Asserts that prompt instruction phrases like '不要粉饰' are not copied into the tool source.
    """
    src_file = ROOT / "tools" / "exec_verify_candidates.py"
    text = src_file.read_text(encoding="utf-8")
    assert "不要粉饰" not in text

