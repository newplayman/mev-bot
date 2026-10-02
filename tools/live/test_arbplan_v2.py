#!/usr/bin/env python3
"""
tools/live/test_arbplan_v2.py -- Tests for ArbExecutorV2 calldata encoding, decoding,
ABI consistency with solc output, and build_guards_for_plan.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest
from Crypto.Hash import keccak
import eth_abi

from tools.live.arbplan import (
    ArbPlan,
    ArbPlanError,
    LegSpec,
    PoolGuard,
    EXECUTE_ARB_SELECTOR,
    EXECUTE_ARB_GUARDED_SELECTOR,
    EXECUTE_ARB_GUARDED_SIGNATURE,
    encode_execute_arb,
    encode_execute_arb_guarded,
    build_guards_for_plan,
    build_arb_plan,
)
from tools.live.live_plan import classify_leg
from tools.live.arbplan_decode import (
    decode_execute_arb_calldata,
    decode_execute_arb_guarded_calldata,
)
from tools.live.receipt_ledger import ARB_SKIPPED_SIGNATURE, ARB_SKIPPED_TOPIC0

ROOT = Path(__file__).resolve().parent.parent.parent
ABI_PATH = ROOT / "contracts" / "build" / "ArbExecutorV2.abi.json"

WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
POOL_MGR = "0x000000000004444c5dc75cB358380D2e3dE08A90"
POOL_V2 = "0x1111111111111111111111111111111111111111"
POOL_V3 = "0x2222222222222222222222222222222222222222"
POOL_V4 = "0x3333333333333333333333333333333333333333"
POOL_ID_V4 = "0x" + "aa" * 32


def _keccak256_hex(data: bytes) -> str:
    k = keccak.new(digest_bits=256)
    k.update(data)
    return "0x" + k.hexdigest()


def _make_sample_plan() -> ArbPlan:
    leg_a = LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=POOL_V3).encode()
    return ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=USDG,
        token_base=WETH,
        direction=1,
        amount_in=10_000_000,
        min_profit=500_000,
        max_block_number=20_000_000,
        deadline=1_800_000_000,
    )


def test_abi_json_selector_and_topic0_consistency():
    """Verify EXECUTE_ARB_GUARDED_SELECTOR and ARB_SKIPPED_TOPIC0 against ArbExecutorV2.abi.json."""
    assert ABI_PATH.exists(), f"ABI file missing at {ABI_PATH}"
    abi = json.loads(ABI_PATH.read_text(encoding="utf-8"))

    # Find executeArbGuarded function
    guarded_fn = next((item for item in abi if item.get("name") == "executeArbGuarded"), None)
    assert guarded_fn is not None, "executeArbGuarded not found in ABI JSON"

    def _type_str(comp: dict) -> str:
        t = comp["type"]
        if t.startswith("tuple"):
            subtypes = ",".join(_type_str(c) for c in comp["components"])
            return f"({subtypes})" + t[5:]
        return t

    input_types = ",".join(_type_str(arg) for arg in guarded_fn["inputs"])
    fn_sig = f"executeArbGuarded({input_types})"
    assert fn_sig == EXECUTE_ARB_GUARDED_SIGNATURE, f"Signature mismatch: {fn_sig} vs {EXECUTE_ARB_GUARDED_SIGNATURE}"

    computed_selector = _keccak256_hex(fn_sig.encode("utf-8"))[:10]
    assert computed_selector == EXECUTE_ARB_GUARDED_SELECTOR == "0x38c73b70"

    # Find ArbSkipped event
    skipped_ev = next((item for item in abi if item.get("name") == "ArbSkipped"), None)
    assert skipped_ev is not None, "ArbSkipped not found in ABI JSON"

    ev_types = ",".join(arg["type"] for arg in skipped_ev["inputs"])
    ev_sig = f"ArbSkipped({ev_types})"
    assert ev_sig == ARB_SKIPPED_SIGNATURE, f"Event signature mismatch: {ev_sig} vs {ARB_SKIPPED_SIGNATURE}"

    computed_topic0 = _keccak256_hex(ev_sig.encode("utf-8"))
    assert computed_topic0 == ARB_SKIPPED_TOPIC0 == "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"


def test_eth_abi_exact_encoding_match():
    """Compare encode_execute_arb_guarded against eth_abi.encode for 0, 1, and 4 guards."""
    plan = _make_sample_plan()
    plan_tuple = (
        plan.leg_a,
        plan.leg_b,
        bytes.fromhex(plan.token_quote[2:]),
        bytes.fromhex(plan.token_base[2:]),
        plan.direction,
        plan.amount_in,
        plan.min_profit,
        plan.deadline,
        plan.max_block_number,
    )

    plan_abi_type = "(bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256)"
    guard_abi_type = "(uint8,address,bytes32,uint256,uint256,uint8)"
    outer_abi_types = [plan_abi_type, f"{guard_abi_type}[]"]

    # Test 0 guards
    guards_0 = []
    py_calldata_0 = encode_execute_arb_guarded(plan, guards_0)
    eth_calldata_0 = "0x38c73b70" + eth_abi.encode(outer_abi_types, [plan_tuple, []]).hex()
    assert py_calldata_0 == eth_calldata_0

    # Test 1 guard (V3 kind 2)
    g1 = PoolGuard(kind=2, target=POOL_V3, lo=12345, hi=12345)
    g1_tuple = (2, bytes.fromhex(POOL_V3[2:]), b"\x00" * 32, 12345, 12345, 0)
    py_calldata_1 = encode_execute_arb_guarded(plan, [g1])
    eth_calldata_1 = "0x38c73b70" + eth_abi.encode(outer_abi_types, [plan_tuple, [g1_tuple]]).hex()
    assert py_calldata_1 == eth_calldata_1

    # Test 4 guards (V2 res0, res1, V3 sqrt, V4 sqrt)
    g_list = [
        PoolGuard(kind=1, target=POOL_V2, lo=1000, hi=1000, which=0),
        PoolGuard(kind=1, target=POOL_V2, lo=2000, hi=2000, which=1),
        PoolGuard(kind=2, target=POOL_V3, lo=3000, hi=3000),
        PoolGuard(kind=3, target=POOL_MGR, pool_id=POOL_ID_V4, lo=4000, hi=4000),
    ]
    g_tuples = [
        (1, bytes.fromhex(POOL_V2[2:]), b"\x00" * 32, 1000, 1000, 0),
        (1, bytes.fromhex(POOL_V2[2:]), b"\x00" * 32, 2000, 2000, 1),
        (2, bytes.fromhex(POOL_V3[2:]), b"\x00" * 32, 3000, 3000, 0),
        (3, bytes.fromhex(POOL_MGR[2:]), bytes.fromhex(POOL_ID_V4[2:]), 4000, 4000, 0),
    ]
    py_calldata_4 = encode_execute_arb_guarded(plan, g_list)
    eth_calldata_4 = "0x38c73b70" + eth_abi.encode(outer_abi_types, [plan_tuple, g_tuples]).hex()
    assert py_calldata_4 == eth_calldata_4


def test_roundtrip_encode_decode():
    """Verify that decoded calldata exactly matches the original plan and guards."""
    plan = _make_sample_plan()
    guards = [
        PoolGuard(kind=1, target=POOL_V2, lo=1000, hi=1000, which=0),
        PoolGuard(kind=2, target=POOL_V3, lo=3000, hi=3000),
        PoolGuard(kind=3, target=POOL_MGR, pool_id=POOL_ID_V4, lo=4000, hi=4000),
    ]
    calldata = encode_execute_arb_guarded(plan, guards)
    decoded = decode_execute_arb_guarded_calldata(calldata)

    assert decoded["selector"].lower() == EXECUTE_ARB_GUARDED_SELECTOR.lower()
    assert decoded["tokenQuote"].lower() == plan.token_quote.lower()
    assert decoded["tokenBase"].lower() == plan.token_base.lower()
    assert decoded["direction"] == plan.direction
    assert decoded["amountIn"] == plan.amount_in
    assert decoded["minProfit"] == plan.min_profit
    assert decoded["maxBlockNumber"] == plan.max_block_number
    assert decoded["deadline"] == plan.deadline
    assert decoded["legA"].lower() == "0x" + plan.leg_a.hex().lower()
    assert decoded["legB"].lower() == "0x" + plan.leg_b.hex().lower()

    g = decoded["guards"]
    assert len(g) == 3
    assert g[0]["kind"] == 1 and g[0]["target"].lower() == POOL_V2.lower() and g[0]["lo"] == 1000 and g[0]["which"] == 0
    assert g[1]["kind"] == 2 and g[1]["target"].lower() == POOL_V3.lower() and g[1]["lo"] == 3000
    assert g[2]["kind"] == 3 and g[2]["target"].lower() == POOL_MGR.lower() and g[2]["poolId"] == POOL_ID_V4.lower() and g[2]["lo"] == 4000


def test_decode_refuses_non_canonical_and_corrupt_calldata():
    """Verify decode_execute_arb_guarded_calldata refuses malformed or trailing bytes."""
    plan = _make_sample_plan()
    valid_calldata = encode_execute_arb_guarded(plan, [PoolGuard(kind=2, target=POOL_V3, lo=10, hi=10)])

    # Trailing dirty bytes
    with pytest.raises(ValueError, match="trailing"):
        decode_execute_arb_guarded_calldata(valid_calldata + "00" * 32)

    # Wrong selector (v1 selector instead of v2)
    with pytest.raises(ValueError, match="selector"):
        decode_execute_arb_guarded_calldata(EXECUTE_ARB_SELECTOR + valid_calldata[10:])

    # Truncated calldata
    with pytest.raises(ValueError):
        decode_execute_arb_guarded_calldata(valid_calldata[:-10])

    # Odd-length hex
    with pytest.raises(ValueError):
        decode_execute_arb_guarded_calldata(valid_calldata + "a")


def test_build_guards_for_plan_combinations():
    """Test guard construction across pool types (V2/V3, V3/V4, V4/V4, V2/V2)."""
    # 1. V2 / V3 -> 3 guards (2 V2 + 1 V3)
    plan_v2_v3 = ArbPlan(
        leg_a=LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode(),
        leg_b=LegSpec(kind="v3", pool=POOL_V3).encode(),
        token_quote=USDG, token_base=WETH, direction=1, amount_in=1000,
        min_profit=10, max_block_number=100, deadline=200,
    )
    observed = [
        {"pool": POOL_V2, "kind": "v2", "reserve0": 100_000, "reserve1": 200_000},
        {"pool": POOL_V3, "kind": "v3", "value": 1234567},
    ]
    guards = build_guards_for_plan(plan_v2_v3, observed)
    assert guards is not None and len(guards) == 3
    assert guards[0].kind == 1 and guards[0].which == 0 and guards[0].lo == 100_000
    assert guards[1].kind == 1 and guards[1].which == 1 and guards[1].lo == 200_000
    assert guards[2].kind == 2 and guards[2].target.lower() == POOL_V3.lower() and guards[2].lo == 1234567

    # 2. V3 / V4 -> 2 guards (1 V3 + 1 V4)
    plan_v3_v4 = ArbPlan(
        leg_a=LegSpec(kind="v3", pool=POOL_V3).encode(),
        leg_b=LegSpec(kind="v4", pool=POOL_V4, token0=WETH, token1=USDG, fee=3000, tick_spacing=60).encode(),
        token_quote=USDG, token_base=WETH, direction=1, amount_in=1000,
        min_profit=10, max_block_number=100, deadline=200,
    )
    v4_pool_id = _keccak256_hex(plan_v3_v4.leg_b)
    observed_v4 = [
        {"pool": POOL_V3, "kind": "v3", "value": 1234567},
        {"pool": POOL_V4, "kind": "v4", "value": 7654321, "pool_id": v4_pool_id},
    ]
    guards = build_guards_for_plan(plan_v3_v4, observed_v4)
    assert guards is not None and len(guards) == 2
    assert guards[0].kind == 2 and guards[0].target.lower() == POOL_V3.lower()
    assert guards[1].kind == 3 and guards[1].pool_id.lower() == v4_pool_id.lower() and guards[1].lo == 7654321

    # 3. V2 / V2 -> 4 guards (2 + 2 = 4, exactly MAX_GUARDS)
    POOL_V2_B = "0x4444444444444444444444444444444444444444"
    plan_v2_v2 = ArbPlan(
        leg_a=LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode(),
        leg_b=LegSpec(kind="v2", pool=POOL_V2_B, fee_bps=30).encode(),
        token_quote=USDG, token_base=WETH, direction=1, amount_in=1000,
        min_profit=10, max_block_number=100, deadline=200,
    )
    observed_v2_v2 = [
        {"pool": POOL_V2, "kind": "v2", "reserve0": 10, "reserve1": 20},
        {"pool": POOL_V2_B, "kind": "v2", "reserve0": 30, "reserve1": 40},
    ]
    guards = build_guards_for_plan(plan_v2_v2, observed_v2_v2)
    assert guards is not None and len(guards) == 4

    # 4. Missing observed -> returns None
    guards_missing = build_guards_for_plan(plan_v2_v3, [observed[0]])  # only leg A
    assert guards_missing is None

    # 5. Algebra pool -> returns None
    guards_algebra = build_guards_for_plan(plan_v2_v3, observed, algebra_pools={POOL_V3.lower()})
    assert guards_algebra is None


def test_pool_guard_validation():
    """Verify validation constraints inside PoolGuard dataclass."""
    # kind not in {1, 2, 3}
    with pytest.raises(ArbPlanError, match="kind"):
        PoolGuard(kind=4, target=POOL_V2, lo=1, hi=1)

    # lo > hi
    with pytest.raises(ArbPlanError, match="lo <= hi"):
        PoolGuard(kind=1, target=POOL_V2, lo=10, hi=5)

    # which not in {0, 1} for kind 1
    with pytest.raises(ArbPlanError, match="which"):
        PoolGuard(kind=1, target=POOL_V2, lo=1, hi=1, which=2)

    # kind 3 missing 32-byte pool_id
    with pytest.raises(ArbPlanError, match=r"(?i)pool_?id"):
        PoolGuard(kind=3, target=POOL_MGR, lo=1, hi=1, pool_id="0x1234")

    # invalid target address
    with pytest.raises(ArbPlanError, match="target"):
        PoolGuard(kind=2, target="not-an-address", lo=1, hi=1)
