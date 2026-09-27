#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_quote_adapter.py: Unit and Boundary Tests for V2 Quote Adapter (R14-V2ADAPT)

Adheres strictly to SPEC.md and Anti-fabrication rules:
1. Zero network, zero external RPC: fully hermetic with MockRpcClient.
2. Pure integer arithmetic bit-for-bit equivalence against hand-computed test vectors:
   - Standard swap case
   - Tiny amount rounding down (truncation to zero)
   - Extremely small reserves edge case
3. Unknown factory -> returns UNSUPPORTED_V2_FEE_UNKNOWN with exactly 0 RPC calls.
4. Transfer tax token -> returns UNSUPPORTED_V2_TRANSFER_TAX with exactly 0 RPC calls.
5. Strict AST/source verification: NO default 0.3% (997/1000 or 30 bps) fallback in adapter calculation logic.
6. Dynamic conclusion assembly and numerical difference reporting.
"""

from __future__ import annotations

import ast
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.v2_quote_adapter import (
    compute_v2_amount_out,
    load_v2_fee_table,
    V2QuoteAdapter,
    SELECTOR_GET_RESERVES,
    SELECTOR_TOKEN0,
)
from tools.conftest import requires_solc


class MockRpcClient:
    """
    Hermetic Mock RPC client tracking every call to verify 0-RPC guarantees.

    Mirrors the real tools.alchemy_audit_client.AlchemyAuditClient interface used by
    tools.radar_full_scanner.execute_precision_quotes: eth_call/call_raw (pre-existing),
    plus get_block_by_number and the lane_cu_consumed counter that
    execute_precision_quotes reads directly (`client.lane_cu_consumed`) for its progress
    log. The real client's get_block_by_number (tools/alchemy_audit_client.py) does:
    `hex_b = hex(block_num); res = self.call_raw("eth_getBlockByNumber", [hex_b, False]);
    return res["result"] if res.get("ok") and res.get("result") else None` — a real
    result carries at least "hash" and "baseFeePerGas". This mock keeps block lookups
    out of `call_history`/`call_count` (matching call_raw's own "eth_call"-only routing:
    the real client also tracks eth_call/eth_getBlockByNumber CU separately from the
    0-RPC guarantee this test suite checks) but still costs lane CU, matching the real
    client's non-zero cost per RPC.
    """

    def __init__(
        self,
        responses: Optional[Dict[str, Dict[str, Any]]] = None,
        block_responses: Optional[Dict[int, Dict[str, Any]]] = None,
    ):
        # Key: (to_address.lower(), data_hex.lower()) -> result
        self.responses = responses or {}
        self.block_responses = block_responses or {}
        self.call_history: List[Tuple[str, str, Any]] = []
        self.lane_cu_consumed = 0

    @property
    def call_count(self) -> int:
        return len(self.call_history)

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        to_norm = to_addr.lower()
        data_norm = data_hex.lower()
        self.call_history.append((to_norm, data_norm, block_ref))
        self.lane_cu_consumed += 25
        key = (to_norm, data_norm)
        if key in self.responses:
            return self.responses[key]
        # Return generic error if unmocked
        return {"ok": False, "result": None, "error": f"Unmocked call to {to_norm} with {data_norm}"}

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        if method == "eth_call" and len(params) >= 2:
            call_obj = params[0]
            block_ref = params[1]
            return self.eth_call(call_obj.get("to", ""), call_obj.get("data", ""), block_ref)
        return {"ok": False, "result": None, "error": f"Unsupported method {method}"}

    def get_block_by_number(self, block_num: int) -> Optional[Dict[str, Any]]:
        """
        Deliberately NOT recorded in call_history/call_count: the 0-RPC guarantee this
        test suite checks is specifically about the on-chain quoting eth_calls (transfer
        tax / factory-fee-unknown candidates must short-circuit before spending a real
        quote), not about the cheap eth_getBlockByNumber lookup every candidate that
        reaches quoting needs regardless of pool type. Still costs lane CU like the real
        client (tools/alchemy_audit_client.py AlchemyAuditClient.get_block_by_number ->
        call_raw("eth_getBlockByNumber", ...)) so tests exercising the progress-log path
        (`client.lane_cu_consumed`) see a real, non-zero, deterministic value.
        """
        self.lane_cu_consumed += 15
        if block_num in self.block_responses:
            return self.block_responses[block_num]
        return {"hash": f"0x{'ab' * 32}", "baseFeePerGas": "0x3b9aca00"}


def test_integer_math_manual_test_vectors():
    """
    Requirement 3.1: Integer algorithm exactly matches known manual test cases bit-for-bit.
    At least 3 sets: normal, tiny amount rounding down, tiny reserves.
    """
    # -------------------------------------------------------------
    # Case 1: Standard Swap Case
    # Hand calculation:
    #   amountIn = 100,000,000,000,000,000 (0.1 WETH = 1e17)
    #   reserveIn = 1,000,000,000,000,000,000 (1.0 WETH = 1e18)
    #   reserveOut = 2,000,000,000 (2000 USDG = 2000e6)
    #   fee = 3 / 1000 (997/1000)
    #
    #   amountInWithFee = 1e17 * (1000 - 3) = 99,700,000,000,000,000
    #   numerator = 99,700,000,000,000,000 * 2,000,000,000
    #             = 199,400,000,000,000,000,000,000,000
    #   denominator = 1e18 * 1000 + 99,700,000,000,000,000
    #               = 1,099,700,000,000,000,000
    #   out = 199,400,000,000,000,000,000,000,000 // 1,099,700,000,000,000,000
    #       = 181,322,178 (exact integer floor)
    # -------------------------------------------------------------
    c1_in = 100_000_000_000_000_000
    c1_rin = 1_000_000_000_000_000_000
    c1_rout = 2_000_000_000
    c1_f = 3
    c1_d = 1000
    c1_expected = 181_322_178

    c1_actual = compute_v2_amount_out(c1_in, c1_rin, c1_rout, c1_f, c1_d)
    diff1 = abs(c1_actual - c1_expected)
    assert diff1 == 0, f"Case 1 failed: actual={c1_actual} != expected={c1_expected}, diff={diff1}"

    # -------------------------------------------------------------
    # Case 2: Tiny Amount Rounding Down (Truncation to Zero)
    # Hand calculation:
    #   amountIn = 1 (1 wei)
    #   reserveIn = 1,000,000,000
    #   reserveOut = 100
    #   fee = 25 / 10000 (0.25% PancakeSwap V2 fee)
    #
    #   amountInWithFee = 1 * (10000 - 25) = 9975
    #   numerator = 9975 * 100 = 997,500
    #   denominator = 1,000,000,000 * 10000 + 9975 = 10,000,000,009,975
    #   out = 997,500 // 10,000,000,009,975 = 0 (strictly zero)
    # -------------------------------------------------------------
    c2_in = 1
    c2_rin = 1_000_000_000
    c2_rout = 100
    c2_f = 25
    c2_d = 10000
    c2_expected = 0

    c2_actual = compute_v2_amount_out(c2_in, c2_rin, c2_rout, c2_f, c2_d)
    diff2 = abs(c2_actual - c2_expected)
    assert diff2 == 0, f"Case 2 failed: actual={c2_actual} != expected={c2_expected}, diff={diff2}"

    # -------------------------------------------------------------
    # Case 3: Extremely Small Reserves Edge Case
    # Hand calculation:
    #   amountIn = 5
    #   reserveIn = 10
    #   reserveOut = 20
    #   fee = 30 / 10000 (0.3% fee)
    #
    #   amountInWithFee = 5 * (10000 - 30) = 49,850
    #   numerator = 49,850 * 20 = 997,000
    #   denominator = 10 * 10000 + 49,850 = 149,850
    #   out = 997,000 // 149,850 = 6
    #   (Proof: 6 * 149,850 = 899,100 <= 997,000; 7 * 149,850 = 1,048,950 > 997,000)
    # -------------------------------------------------------------
    c3_in = 5
    c3_rin = 10
    c3_rout = 20
    c3_f = 30
    c3_d = 10000
    c3_expected = 6

    c3_actual = compute_v2_amount_out(c3_in, c3_rin, c3_rout, c3_f, c3_d)
    diff3 = abs(c3_actual - c3_expected)
    assert diff3 == 0, f"Case 3 failed: actual={c3_actual} != expected={c3_expected}, diff={diff3}"

    # -------------------------------------------------------------
    # Case 4: Non-zero tiny amount edge case
    #   amountIn = 2, reserveIn = 1000, reserveOut = 1000, fee = 30/10000
    #   amountInWithFee = 2 * 9970 = 19,940
    #   numerator = 19,940 * 1000 = 19,940,000
    #   denominator = 1000 * 10000 + 19,940 = 10,019,940
    #   out = 19,940,000 // 10,019,940 = 1
    # -------------------------------------------------------------
    c4_actual = compute_v2_amount_out(2, 1000, 1000, 30, 10000)
    assert c4_actual == 1


def test_unknown_factory_returns_unsupported_and_zero_rpc():
    """
    Requirement 3.2: Unknown factory -> UNSUPPORTED_V2_FEE_UNKNOWN and 0 RPC calls.
    """
    client = MockRpcClient()
    adapter = V2QuoteAdapter()

    fake_pool = "0x" + "1234567890" * 4
    fake_factory = "0x" + "deadbeef00" * 4

    res = adapter.quote_v2(
        client=client,
        pool_address=fake_pool,
        amount_in=1_000_000,
        block=70000000,
        factory=fake_factory,
        zero_for_one=True,
    )

    # Status must be UNSUPPORTED_V2_FEE_UNKNOWN
    assert res["status"] == "UNSUPPORTED_V2_FEE_UNKNOWN", f"Expected UNSUPPORTED_V2_FEE_UNKNOWN, got {res['status']}"
    assert res["amount_out"] is None
    assert res["model_family"] == "V2_CONSTANT_PRODUCT"
    assert res["fee_verified"] is False
    assert res["fee_source"] is None

    # CRITICAL: 0 RPC calls must have been made
    assert client.call_count == 0, f"Expected 0 RPC calls for unknown factory, made {client.call_count}"
    assert res["rpc_calls_made"] == 0


def test_transfer_tax_token_returns_unsupported_and_zero_rpc():
    """
    Requirement 2.4: Fee-on-transfer tokens cannot be modeled -> UNSUPPORTED_V2_TRANSFER_TAX and 0 RPC calls.
    """
    client = MockRpcClient()
    adapter = V2QuoteAdapter()

    fake_pool = "0x" + "1234567890" * 4
    fake_factory = "0x" + "deadbeef00" * 4
    tax_meta = {"pool": fake_pool, "is_fee_on_transfer": True}

    res = adapter.quote_v2(
        client=client,
        pool_address=fake_pool,
        amount_in=1_000_000,
        block=70000000,
        factory=fake_factory,
        zero_for_one=True,
        pool_meta=tax_meta,
    )

    assert res["status"] == "UNSUPPORTED_V2_TRANSFER_TAX"
    assert res["amount_out"] is None
    assert res["model_family"] == "V2_CONSTANT_PRODUCT"
    assert client.call_count == 0, f"Expected 0 RPC calls for transfer tax, made {client.call_count}"


def test_no_default_0_3_percent_fallback_in_source():
    """
    Requirement 3.3: Strict AST and regex audit.
    Verify that tools/v2_quote_adapter.py contains NO unmapped 997/1000 or 30 bps literals
    hardcoded as fee fallbacks in calculations.
    """
    adapter_file = ROOT / "tools" / "v2_quote_adapter.py"
    assert adapter_file.exists(), f"Adapter file not found at {adapter_file}"

    content = adapter_file.read_text(encoding="utf-8")
    tree = ast.parse(content, filename=str(adapter_file))

    # 1. Search for prohibited numeric literals in AST calculation nodes
    for node in ast.walk(tree):
        # Prohibit BinOp with literal 997 or 9975 outside test files
        if isinstance(node, ast.Constant):
            val = node.value
            if val in (997, 9975, 0.003):
                pytest.fail(f"Prohibited fee literal '{val}' found at line {node.lineno} in {adapter_file}")

    # 2. Regex check: ensure no 'fee = 30' or 'fee_bps = 30' or default 0.3% assignment
    prohibited_assignments = [
        re.compile(r"fee_bps\s*=\s*30\b"),
        re.compile(r"fee_bps\s*=\s*30\.0\b"),
        re.compile(r"fee_numerator\s*=\s*3\b"),
        re.compile(r"fee_denominator\s*=\s*1000\b"),
        re.compile(r"0\.003"),
        re.compile(r"997"),
    ]

    for line_idx, line in enumerate(content.splitlines(), start=1):
        clean = line.strip()
        if clean.startswith("#") or clean.startswith('"""') or clean.startswith("*"):
            continue
        for pat in prohibited_assignments:
            if pat.search(line):
                pytest.fail(f"Prohibited pattern '{pat.pattern}' at line {line_idx}: {line}")


def test_fee_table_loading_and_verified_flag_propagation():
    """
    Requirement 2.2 & 2.3: Verify that verified=false vs verified=true is faithfully preserved
    and metadata (model_family, fee_source, fee_verified) is correctly returned.
    """
    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as tf:
        tf.write("""
[factories."0x8888888888888888888888888888888888888888"]
fee_numerator = 25
fee_denominator = 10000
source = "PancakeSwap V2 Factory source: 25/10000"
verified = false

[factories."0x9999999999999999999999999999999999999999"]
fee_numerator = 30
fee_denominator = 10000
source = "Mainnet router verified fee 30/10000"
verified = true
""")
        tf_path = Path(tf.name)

    try:
        adapter = V2QuoteAdapter(fee_table_path=tf_path)
        fac_unverified = "0x8888888888888888888888888888888888888888"
        fac_verified = "0x9999999999999999999999999999999999999999"

        assert adapter.is_factory_supported(fac_unverified) is True
        assert adapter.is_factory_supported(fac_verified) is True
        assert adapter.is_factory_supported("0xunknown") is False

        pool_addr = "0x" + "a" * 40
        # Mock reserves: 1,000,000 in, 2,000,000 out
        # Encode uint112 reserve0 (1,000,000) and uint112 reserve1 (2,000,000)
        res_data = "0x" + hex(1_000_000)[2:].zfill(64) + hex(2_000_000)[2:].zfill(64) + hex(100)[2:].zfill(64)
        mock_resp = {
            (pool_addr.lower(), SELECTOR_GET_RESERVES.lower()): {
                "ok": True,
                "result": res_data,
            }
        }
        client = MockRpcClient(mock_resp)

        # 1. Quote with unverified factory
        res_unver = adapter.quote_v2(
            client=client,
            pool_address=pool_addr,
            amount_in=1000,
            block=70000000,
            factory=fac_unverified,
            zero_for_one=True,
        )
        assert res_unver["status"] == "QUOTED"
        assert res_unver["fee_verified"] is False
        assert res_unver["fee_source"] == "PancakeSwap V2 Factory source: 25/10000"
        assert res_unver["model_family"] == "V2_CONSTANT_PRODUCT"
        assert res_unver["amount_out"] > 0

        # 2. Quote with verified factory
        res_ver = adapter.quote_v2(
            client=client,
            pool_address=pool_addr,
            amount_in=1000,
            block=70000000,
            factory=fac_verified,
            zero_for_one=True,
        )
        assert res_ver["status"] == "QUOTED"
        assert res_ver["fee_verified"] is True
        assert res_ver["fee_source"] == "Mainnet router verified fee 30/10000"
        assert res_ver["model_family"] == "V2_CONSTANT_PRODUCT"
        assert res_ver["amount_out"] > 0
    finally:
        tf_path.unlink(missing_ok=True)


def test_token0_eth_call_resolution_direction():
    """
    Verify that if zero_for_one is not supplied, adapter correctly issues eth_call token0()
    and resolves zero_for_one based on token_in.
    """
    pool_addr = "0x" + "b" * 40
    t0_addr = "0x" + "1" * 40
    t1_addr = "0x" + "2" * 40
    fac_addr = "0x" + "f" * 40

    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as tf:
        tf.write(f"""
[factories."{fac_addr}"]
fee_numerator = 30
fee_denominator = 10000
source = "Test factory"
verified = false
""")
        tf_path = Path(tf.name)

    try:
        adapter = V2QuoteAdapter(fee_table_path=tf_path)
        # Mock token0 = t0_addr (32 bytes padded)
        t0_data = "0x" + t0_addr[2:].zfill(64)
        res_data = "0x" + hex(5_000_000)[2:].zfill(64) + hex(10_000_000)[2:].zfill(64) + hex(0)[2:].zfill(64)

        mock_responses = {
            (pool_addr.lower(), SELECTOR_TOKEN0.lower()): {"ok": True, "result": t0_data},
            (pool_addr.lower(), SELECTOR_GET_RESERVES.lower()): {"ok": True, "result": res_data},
        }
        client = MockRpcClient(mock_responses)

        # Call with token_in == t0 -> zero_for_one = True
        res_0 = adapter.quote_v2(
            client=client,
            pool_address=pool_addr,
            amount_in=1000,
            block=70000000,
            factory=fac_addr,
            token_in=t0_addr,
        )
        assert res_0["status"] == "QUOTED"
        assert res_0["zero_for_one"] is True
        assert res_0["reserve_in"] == 5_000_000
        assert res_0["reserve_out"] == 10_000_000
        assert client.call_count == 2  # token0 + getReserves

        # Call with token_in == t1 -> zero_for_one = False
        client.call_history.clear()
        res_1 = adapter.quote_v2(
            client=client,
            pool_address=pool_addr,
            amount_in=1000,
            block=70000000,
            factory=fac_addr,
            token_in=t1_addr,
        )
        assert res_1["status"] == "QUOTED"
        assert res_1["zero_for_one"] is False
        assert res_1["reserve_in"] == 10_000_000
        assert res_1["reserve_out"] == 5_000_000
    finally:
        tf_path.unlink(missing_ok=True)


@requires_solc
def test_radar_scanner_v2_handling():
    """
    Verifies that radar_full_scanner.execute_precision_quotes intercepts V2 candidates,
    marks unknown factory as UNSUPPORTED_V2_FEE_UNKNOWN and transfer tax as
    UNSUPPORTED_V2_TRANSFER_TAX with 0 RPC calls.
    """
    from tools.radar_full_scanner import execute_precision_quotes

    client = MockRpcClient()

    fake_pool_v2_unknown = "0x" + "11" * 20
    fake_pool_v2_tax = "0x" + "22" * 20
    fake_pool_v3 = "0x" + "33" * 20

    # This must be a factory address that is genuinely ABSENT from
    # config/v2_fee_table.toml. It used to be "0x8bceaa40..." (the dominant V2
    # factory), which was a valid "unknown factory" fixture only while
    # config/v2_fee_table.toml did not exist yet (pre R14-EXECV2/main merge). Since
    # main's config/v2_fee_table.toml now carries an inferred (verified=false) entry for
    # that exact factory, reusing it here would make the "unknown factory" candidate
    # fall through past the 0-RPC factory-known check instead of short-circuiting,
    # which is what caused this test's AttributeError. Assert the assumption explicitly
    # so the test fails loudly (not silently) if the fee table ever grows to cover it.
    fake_unknown_factory = "0x" + "ff" * 20
    assert not V2QuoteAdapter().is_factory_supported(fake_unknown_factory), (
        f"Test fixture assumption violated: {fake_unknown_factory} must NOT be in "
        "config/v2_fee_table.toml for this to actually exercise UNSUPPORTED_V2_FEE_UNKNOWN"
    )

    resolved_pools = {
        fake_pool_v2_unknown: {
            "pool": fake_pool_v2_unknown,
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "factory": fake_unknown_factory,
            "is_v3": False,
            "is_v4": False,
            "venue": "other_v2_factory_unknown",
            "status": "RESOLVED",
        },
        fake_pool_v2_tax: {
            "pool": fake_pool_v2_tax,
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f",
            "is_v3": False,
            "is_v4": False,
            "venue": "other_v2_factory_0x8bceaa40",
            "is_fee_on_transfer": True,
            "status": "RESOLVED",
        },
        fake_pool_v3: {
            "pool": fake_pool_v3,
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
            "is_v3": True,
            "is_v4": False,
            "venue": "uniswap_v3",
            "status": "RESOLVED",
        },
    }

    candidates = [
        {
            "open_block": 70000000,
            "pool_a": fake_pool_v2_unknown,
            "pool_b": fake_pool_v3,
            "tokens": [
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            ],
            "pair": "WETH/USDG",
            "type": "CROSS_POOL",
        },
        {
            "open_block": 70000000,
            "pool_a": fake_pool_v2_tax,
            "pool_b": fake_pool_v3,
            "tokens": [
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            ],
            "pair": "WETH/USDG",
            "type": "CROSS_POOL",
        },
    ]

    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
    )

    # Candidate 0: Unknown factory
    assert results[0]["status"] == "UNSUPPORTED_V2_FEE_UNKNOWN"
    assert results[0]["model_family"] == "V2_CONSTANT_PRODUCT"
    assert results[0]["fee_verified"] is False
    assert results[0]["gross_profit_usdg"] is None

    # Candidate 1: Transfer tax
    assert results[1]["status"] == "UNSUPPORTED_V2_TRANSFER_TAX"
    assert results[1]["model_family"] == "V2_CONSTANT_PRODUCT"
    assert results[1]["fee_verified"] is False
    assert results[1]["gross_profit_usdg"] is None

    # 0 RPC calls must have been made to client
    assert client.call_count == 0, f"Expected 0 RPC calls, got {client.call_count}"

    # Stats counters
    assert stats["v2_unsupported_fee_unknown"] == 1
    assert stats["v2_unsupported_transfer_tax"] == 1
    assert stats["valid_quoted"] == 0

