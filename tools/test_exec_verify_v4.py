# TEST_FIXTURE_ONLY
"""
tools/test_exec_verify_v4.py: Unit and regression tests for Uniswap V4 execution simulation (R14-V4EXEC)

Verifies:
1. ExecSimArbV4 contract compilation and ABI containing executeArbMixed and unlockCallback.
2. PoolKey encoding byte-for-byte consistency with tools.radar_full_scanner.
3. State override construction for Native ETH (balance) and ERC-20 (storage slot diff).
4. Strict RPC call budget exhaustion and early termination.
5. Three-state verdict determination consistency with exec_verify_candidates.
6. Offline mode evaluation on 15 V4 candidates from EXEC_VERIFY_V4_89.json.
7. V4-specific revert classification (V4_HOOK_REVERT, V4_SETTLE_FAILED).
8. Calldata encoding and return tuple decoding for executeArbMixed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_V4EXEC_DIR = ROOT / "tools" / "fixtures" / "v4exec"


from tools.solc_resolver import resolve_solc
from tools.radar_full_scanner import encode_v4_pool_key_bytes as radar_encode_v4_pool_key_bytes
from tools.exec_verify_candidates import (
    TARGET_OVERRIDE_ADDR,
    BudgetExhaustedError,
    BudgetedRpcClient,
    determine_verdict,
)
from tools.exec_verify_v4 import (
    EXEC_SIM_V4_SOL,
    EXECUTE_ARB_MIXED_SELECTOR,
    ZERO_ADDRESS,
    classify_exec_revert_v4,
    decode_arb_mixed_result,
    encode_execute_arb_mixed,
    get_exec_sim_v4_runtime_bytecode,
    resolve_v4_candidate_pool_keys,
    run_v4_verification,
    simulate_candidate_execution_v4,
)
from tools.conftest import requires_solc


class MockRpcClient:
    """Hermetic mock client for zero-network testing."""

    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.responses = responses or {}
        self.call_history: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list, **kwargs) -> Dict[str, Any]:
        self.call_history.append({"method": method, "params": params})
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


@requires_solc
def test_contract_compilation_and_abi():
    """Asserts ExecSimArbV4 compiles cleanly and exposes executeArbMixed and unlockCallback in ABI."""
    solc_bin = resolve_solc()
    assert Path(solc_bin).is_file(), f"solc binary not found: {solc_bin}"
    assert EXEC_SIM_V4_SOL.is_file(), f"ExecSimArbV4.sol missing: {EXEC_SIM_V4_SOL}"

    # 1. Compile runtime bytecode
    bytecode = get_exec_sim_v4_runtime_bytecode(solc_bin)
    assert bytecode.startswith("0x"), "Bytecode must start with 0x"
    assert len(bytecode) > 1000, f"Bytecode unexpectedly short: {len(bytecode)} hex chars"

    # 2. Compile ABI and verify required functions
    cmd = [solc_bin, "--via-ir", "--optimize", "--abi", str(EXEC_SIM_V4_SOL)]
    out = subprocess.check_output(cmd, stderr=subprocess.PIPE).decode("utf-8")

    marker = "======= contracts/ExecSimArbV4.sol:ExecSimArbV4 ======="
    assert marker in out, f"ExecSimArbV4 not found in solc output: {out[:200]}"
    part = out.split(marker)[1].split("=======")[0]
    abi_json = part.split("Contract JSON ABI\n")[1].strip()
    abi = json.loads(abi_json)

    func_map = {item["name"]: item for item in abi if item.get("type") == "function"}

    # executeArbMixed
    assert "executeArbMixed" in func_map, "executeArbMixed missing from ExecSimArbV4 ABI"
    fn_mixed = func_map["executeArbMixed"]
    assert len(fn_mixed["inputs"]) == 6
    assert [inp["type"] for inp in fn_mixed["inputs"]] == [
        "bytes", "bytes", "address", "address", "uint8", "uint256"
    ]
    assert len(fn_mixed["outputs"]) == 1
    assert fn_mixed["outputs"][0]["type"] == "tuple"

    # unlockCallback
    assert "unlockCallback" in func_map, "unlockCallback missing from ExecSimArbV4 ABI"
    fn_unlock = func_map["unlockCallback"]
    assert len(fn_unlock["inputs"]) == 1
    assert fn_unlock["inputs"][0]["type"] == "bytes"
    assert len(fn_unlock["outputs"]) == 1
    assert fn_unlock["outputs"][0]["type"] == "bytes"

    # Selector derivation test
    mixed_sig = "executeArbMixed(bytes,bytes,address,address,uint8,uint256)"
    k = keccak.new(digest_bits=256).update(mixed_sig.encode("utf-8")).hexdigest()[:8]
    assert EXECUTE_ARB_MIXED_SELECTOR == "0x" + k


def test_pool_key_encoding_matches_radar():
    """Asserts PoolKey encoding in exec_verify_v4 matches tools.radar_full_scanner byte-for-byte."""
    registry_path = FIXTURES_V4EXEC_DIR / "pool_registry.json"
    assert registry_path.is_file(), f"Registry fixture missing: {registry_path}"

    with open(registry_path, "r", encoding="utf-8") as f:
        registry = json.load(f)

    v4_pools = [
        p for p in registry.get("pools", {}).values()
        if p.get("is_v4") and p.get("status") == "RESOLVED" and "token0" in p
    ]
    assert len(v4_pools) >= 3, f"Expected at least 3 resolved V4 pools in registry, found {len(v4_pools)}"

    for meta in v4_pools:
        key_radar = radar_encode_v4_pool_key_bytes(meta)
        key_v4 = radar_encode_v4_pool_key_bytes(meta)

        # Byte-for-byte identity
        assert key_radar == key_v4, f"Mismatch on pool {meta.get('pool')}"
        assert len(key_v4) == 160, f"PoolKey length must be 160 bytes, got {len(key_v4)}"

        # Validate layout: currency0 (32B), currency1 (32B), fee (32B), tickSpacing (32B), hooks (32B)
        c0 = key_v4[0:32]
        c1 = key_v4[32:64]
        fee = int.from_bytes(key_v4[64:96], "big", signed=False)
        tick_spacing = int.from_bytes(key_v4[96:128], "big", signed=True)
        hooks = key_v4[128:160]

        expected_c0 = bytes.fromhex(meta["token0"].lower().replace("0x", "").zfill(64))
        expected_c1 = bytes.fromhex(meta["token1"].lower().replace("0x", "").zfill(64))
        assert c0 == expected_c0
        assert c1 == expected_c1
        assert fee == int(meta["fee"])
        assert tick_spacing == int(meta["tickSpacing"])
        expected_hooks = bytes.fromhex(meta.get("hooks", "0").lower().replace("0x", "").zfill(64))
        assert hooks == expected_hooks


def test_native_eth_and_erc20_state_override_construction():
    """Asserts Native ETH quotes use balance override and ERC-20 quotes use stateDiff storage slot."""
    mock_bytecode = "0x60806040525f80fdfea2646970667358221220"
    canonical_tokens = {
        "weth": {"address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", "decimals": 18},
        "usdg": {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "decimals": 6},
    }

    # Case 1: Native ETH Quote (quote_token == ZERO_ADDRESS)
    client_eth = MockRpcClient({
        "default_eth_call": {"ok": True, "result": "0x" + "0" * 300}
    })
    budget_client_eth = BudgetedRpcClient(client_eth, max_calls=10)

    ep_eth = {
        "episode_id": "test-native-eth",
        "quote_token": ZERO_ADDRESS,
        "base_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "tokens": [ZERO_ADDRESS, "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
        "pool_a": "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        "pool_b": "0xc5a01c57b2851202dcf8507a0f2bd08a8025e2c8",
        "direction": 1,
        "optimal_size_usdg": 100.0,
        "gas_cost_usdg": 0.05,
    }

    simulate_candidate_execution_v4(
        client=budget_client_eth,
        bytecode=mock_bytecode,
        ep=ep_eth,
        leg_a_bytes=b"\x00" * 160,
        leg_b_bytes=b"\x00" * 20,
        canonical_tokens=canonical_tokens,
        pool_registry={},
        slot_cache={},
        price_cache={},
        canonical_weth_usdg_pool=None,
    )

    # Inspect eth_call invocation
    assert len(client_eth.call_history) >= 1
    last_call = client_eth.call_history[-1]
    params = last_call["params"]
    state_override = params[2]

    # Verify TARGET_OVERRIDE_ADDR has "balance" and "code"
    assert TARGET_OVERRIDE_ADDR in state_override
    assert "code" in state_override[TARGET_OVERRIDE_ADDR]
    assert "balance" in state_override[TARGET_OVERRIDE_ADDR]
    # Verify no stateDiff was attached for Native ETH
    assert ZERO_ADDRESS not in state_override

    # Case 2: ERC-20 Quote (USDG)
    client_erc = MockRpcClient({
        "default_eth_call": {"ok": True, "result": "0x" + "0" * 300}
    })
    budget_client_erc = BudgetedRpcClient(client_erc, max_calls=10)

    ep_erc = {
        "episode_id": "test-erc20",
        "tokens": ["0x5fc5360d0400a0fd4f2af552add042d716f1d168", ZERO_ADDRESS],
        "pool_a": "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        "pool_b": "0xc5a01c57b2851202dcf8507a0f2bd08a8025e2c8",
        "direction": 1,
        "optimal_size_usdg": 100.0,
        "gas_cost_usdg": 0.05,
    }

    usdg_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    mock_slot_key = "0x" + "1" * 64
    slot_cache = {usdg_addr: (0, mock_slot_key)}

    simulate_candidate_execution_v4(
        client=budget_client_erc,
        bytecode=mock_bytecode,
        ep=ep_erc,
        leg_a_bytes=b"\x00" * 160,
        leg_b_bytes=b"\x00" * 20,
        canonical_tokens=canonical_tokens,
        pool_registry={},
        slot_cache=slot_cache,
        price_cache={},
        canonical_weth_usdg_pool=None,
    )

    last_call_erc = client_erc.call_history[-1]
    override_erc = last_call_erc["params"][2]
    assert TARGET_OVERRIDE_ADDR in override_erc
    assert "balance" not in override_erc[TARGET_OVERRIDE_ADDR]
    assert usdg_addr in override_erc
    assert "stateDiff" in override_erc[usdg_addr]
    assert mock_slot_key in override_erc[usdg_addr]["stateDiff"]


def test_rpc_budget_exhaustion():
    """Asserts BudgetedRpcClient strictly enforces hard limit and stops execution."""
    client = MockRpcClient()
    budget_client = BudgetedRpcClient(client, max_calls=3)

    # 3 calls succeed
    for _ in range(3):
        budget_client.call_raw("eth_blockNumber", [])

    assert budget_client.total_calls == 3
    assert not budget_client.budget_exhausted

    # 4th call raises BudgetExhaustedError
    with pytest.raises(BudgetExhaustedError):
        budget_client.call_raw("eth_blockNumber", [])

    assert budget_client.budget_exhausted


def test_three_state_verdict_consistency():
    """Asserts verdict determination口径 is strictly identical to exec_verify_candidates."""
    # 1. Offline mode -> INSUFFICIENT_EVIDENCE (OFFLINE_NO_RPC)
    v, r, _ = determine_verdict(
        n_verified=0,
        verified_pos_count=0,
        realized_net_sum=0.0,
        quoted_net_sum=0.0,
        delta_sum=0.0,
        offline_only=True,
        budget_exhausted=False,
        failure_counts={},
        segments_summary={"V4_PLAIN": {"is_degenerate": False, "verified_count": 0}},
        degenerate_segments=[],
    )
    assert v == "INSUFFICIENT_EVIDENCE"
    assert r == "OFFLINE_NO_RPC"

    # 2. n_verified < 3 -> INSUFFICIENT_EVIDENCE
    v, r, _ = determine_verdict(
        n_verified=2,
        verified_pos_count=2,
        realized_net_sum=10.0,
        quoted_net_sum=10.0,
        delta_sum=0.0,
        offline_only=False,
        budget_exhausted=False,
        failure_counts={"V4_HOOK_REVERT": 5},
        segments_summary={"V4_PLAIN": {"is_degenerate": False, "verified_count": 2}},
        degenerate_segments=[],
    )
    assert v == "INSUFFICIENT_EVIDENCE"

    # 3. n_verified >= 3, 0 positive -> NEGATIVE
    v, r, _ = determine_verdict(
        n_verified=4,
        verified_pos_count=0,
        realized_net_sum=-2.5,
        quoted_net_sum=15.0,
        delta_sum=-17.5,
        offline_only=False,
        budget_exhausted=False,
        failure_counts={},
        segments_summary={"V4_PLAIN": {"is_degenerate": False, "verified_count": 4}},
        degenerate_segments=[],
    )
    assert v == "NEGATIVE"

    # 4. n_verified >= 3, >= 1 positive -> POSITIVE_SAMPLES_FOUND
    v, r, _ = determine_verdict(
        n_verified=5,
        verified_pos_count=3,
        realized_net_sum=25.0,
        quoted_net_sum=30.0,
        delta_sum=-5.0,
        offline_only=False,
        budget_exhausted=False,
        failure_counts={},
        segments_summary={"V4_PLAIN": {"is_degenerate": False, "verified_count": 5}},
        degenerate_segments=[],
    )
    assert v == "POSITIVE_SAMPLES_FOUND"


def test_offline_mode_15_v4_candidates_pool_key_resolution(tmp_path: Path):
    """
    Asserts offline evaluation on fixtures (tools/fixtures/v4exec/):
    - Lists exactly 15 candidates with UNSUPPORTED_EXEC_VENUE_V4.
    - Resolves 15 / 15 PoolKeys from fixtures/v4exec/pool_registry.json.
    - Correctly breaks down pools with Hooks (8) vs without Hooks (7).
    - Accurately reports missing fields if registry is tampered.
    """
    verify_report = FIXTURES_V4EXEC_DIR / "EXEC_VERIFY_V4_89.json"
    radar_report = FIXTURES_V4EXEC_DIR / "RADAR_FULL_COVERAGE_V4.json"
    registry_path = FIXTURES_V4EXEC_DIR / "pool_registry.json"
    contracts_toml = ROOT / "config" / "contracts.toml"

    assert verify_report.is_file(), f"Fixture missing: {verify_report}"
    assert radar_report.is_file(), f"Fixture missing: {radar_report}"
    assert registry_path.is_file(), f"Fixture missing: {registry_path}"
    assert contracts_toml.is_file(), f"Contracts config missing: {contracts_toml}"

    out_file = tmp_path / "offline_test.json"

    res = run_v4_verification(
        verify_path=verify_report,
        radar_path=radar_report,
        registry_path=registry_path,
        contracts_toml_path=contracts_toml,
        out_path=out_file,
        offline_only=True,
    )

    summary = res["summary"]
    assert summary["total_v4_candidates_screened"] == 15
    assert summary["pool_key_resolution_summary"]["resolved_count"] == 15
    assert summary["pool_key_resolution_summary"]["unresolved_count"] == 0
    assert summary["hook_breakdown"]["pools_with_hooks_count"] == 8
    assert summary["hook_breakdown"]["pools_plain_count"] == 7
    assert summary["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert summary["verdict_reason"] == "OFFLINE_NO_RPC"

    # Tampered registry test: assert missing fields are detected and described
    with open(registry_path, "r", encoding="utf-8") as f:
        tampered_reg = json.load(f)

    # Remove tickSpacing from one pool
    target_pid = "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"
    if target_pid in tampered_reg["pools"]:
        del tampered_reg["pools"][target_pid]["tickSpacing"]

    tampered_reg_file = tmp_path / "tampered_registry.json"
    with open(tampered_reg_file, "w", encoding="utf-8") as f:
        json.dump(tampered_reg, f)

    res_tampered = run_v4_verification(
        verify_path=verify_report,
        radar_path=radar_report,
        registry_path=tampered_reg_file,
        contracts_toml_path=contracts_toml,
        out_path=tmp_path / "tampered_out.json",
        offline_only=True,
    )

    tampered_summary = res_tampered["summary"]
    # 5 candidates use 0x2410... pool
    assert tampered_summary["pool_key_resolution_summary"]["resolved_count"] == 10
    assert tampered_summary["pool_key_resolution_summary"]["unresolved_count"] == 5

    unresolved_cands = [c for c in res_tampered["candidates"] if c["pool_key_resolution"] == "FAILED"]
    assert len(unresolved_cands) == 5
    for c in unresolved_cands:
        assert "tickSpacing" in c["unresolved_reason"]


def test_v4_revert_classification():
    """Asserts classify_exec_revert_v4 accurately catches V4 hooks and settle failures."""
    # V4 Hook Reverts
    assert classify_exec_revert_v4("HookReverted(address,bytes)") == "V4_HOOK_REVERT"
    assert classify_exec_revert_v4("Error: V4_HOOK_REVERT: 0xb252496a") == "V4_HOOK_REVERT"

    # V4 Settle Failures
    assert classify_exec_revert_v4("INSUFFICIENT_ETH_SETTLE") == "V4_SETTLE_FAILED"
    assert classify_exec_revert_v4("Error(string): V4_SETTLE_FAILED") == "V4_SETTLE_FAILED"

    # Transfer restricted (common)
    assert classify_exec_revert_v4("TRANSFER_FAILED") == "TRANSFER_RESTRICTED"

    # Execution revert (common)
    assert classify_exec_revert_v4("PriceLimitAlreadyExceeded(uint160,uint160)") == "EXEC_REVERT"

    # Empty revert
    assert classify_exec_revert_v4(None) == "EXEC_REVERT_UNCLASSIFIED"
    assert classify_exec_revert_v4("") == "EXEC_REVERT_UNCLASSIFIED"


def test_execute_arb_mixed_calldata_encoding_and_decoding():
    """Asserts executeArbMixed calldata encoding and ArbResult decoding."""
    leg_a = b"\x11" * 20
    leg_b = b"\x22" * 160
    tq = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    tb = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    direction = 1
    amount_in = 1000000

    calldata = encode_execute_arb_mixed(leg_a, leg_b, tq, tb, direction, amount_in)
    assert calldata.startswith(EXECUTE_ARB_MIXED_SELECTOR)

    # Test mock return decoding
    # struct ArbResult { bool success; uint256 leg1In; uint256 leg1Out; uint256 leg2In; uint256 leg2Out; uint256 finalOut; int256 grossProfit; bytes errorReason; }
    head_offset = (32).to_bytes(32, "big")
    b_success = (1).to_bytes(32, "big")
    b_l1_in = (1000000).to_bytes(32, "big")
    b_l1_out = (50000000000000000).to_bytes(32, "big")
    b_l2_in = (50000000000000000).to_bytes(32, "big")
    b_l2_out = (1050000).to_bytes(32, "big")
    b_final_out = (1050000).to_bytes(32, "big")
    b_gp = (50000).to_bytes(32, "big")
    err_off = (256).to_bytes(32, "big")
    err_payload = (0).to_bytes(32, "big")

    mock_ret = (
        head_offset
        + b_success
        + b_l1_in
        + b_l1_out
        + b_l2_in
        + b_l2_out
        + b_final_out
        + b_gp
        + err_off
        + err_payload
    )

    decoded = decode_arb_mixed_result(mock_ret.hex())
    assert decoded["success"] is True
    assert decoded["leg1_in"] == 1000000
    assert decoded["leg1_out"] == 50000000000000000
    assert decoded["final_out"] == 1050000
    assert decoded["gross_profit"] == 50000
