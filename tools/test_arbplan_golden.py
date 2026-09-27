#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_arbplan_golden.py -- R19-PLAN golden tests for tools/live/arbplan.py.

solc is unavailable in this sandbox (see tools/check_no_synthetic.py's own
run and the 63 solc-dependent env-only failures already present on main --
this task's baseline), so ArbExecutorV1's real selector/ABI cannot be
recompiled and cross-checked here the way tools/test_exec_verify_v2.py does
for ExecSimArbV4. Two things stand in for that on-chain confirmation:

1. `test_execute_arb_selector_matches_sol_struct_field_order` parses
   contracts/ArbExecutorV1.sol's ACTUAL `struct ArbPlan { ... }` declaration
   (field names/types, in source order) with a small regex -- not hardcoded
   -- builds the executeArb((...)) signature string from what the .sol file
   itself currently says, computes its keccak-256 selector via pycryptodome
   (the same library tools/exec_verify_v4.py already uses), and asserts it
   matches tools.live.arbplan.EXECUTE_ARB_SELECTOR. If a future edit to the
   struct's field order/types drifts from EXECUTE_ARB_SIGNATURE, this test
   fails immediately rather than silently encoding calldata for the wrong
   selector.

2. `test_encode_execute_arb_matches_independent_reference_reimplementation`
   ABI-encodes several fixed inputs with tools.live.arbplan.encode_execute_arb
   AND with `_reference_encode_execute_arb` below -- a standalone copy of the
   pre-R19-PLAN inline encoder that lived in tools/exec0_verify_replay.py
   before this task moved it into tools/live/arbplan.py (see that module's
   git history / docstring). Byte-for-byte equality against this
   independently-written oracle is the "assert equality between the new
   module and the old inline encoder on the same inputs" fallback this
   task's spec calls for when no committed historical calldata fixture is
   available in this checkout (tools/exec0_verify_replay.py's own
   EXECCHK_R15.json / pool_registry_with_v4keys.json inputs live under a
   prior review's home directory, not in this repo).

The remaining tests pin fixed, hardcoded-in-this-test-file hex vectors
("golden" in the ordinary regression-test sense: computed once, checked in,
and never silently regenerated) for each leg kind and for a full ArbPlan, so
any future change to the encoding is caught byte-for-byte.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
ARB_EXECUTOR_V1_SOL = ROOT / "contracts" / "ArbExecutorV1.sol"

from tools.live.arbplan import (  # noqa: E402
    ArbPlanError,
    EXECUTE_ARB_SELECTOR,
    EXECUTE_ARB_SIGNATURE,
    LegSpec,
    build_arb_plan,
    compute_max_block_number,
    compute_min_profit,
    compute_selector,
    encode_execute_arb,
    encode_execute_arb_calldata,
    leg_spec_from_pool_meta,
)

# Fixed, realistic RH-chain (chain_id 4663) addresses -- WETH/USDG match
# tools/protocol_constants_allowlist.toml's [tokens] entries; the pool/pair
# addresses are deliberately synthetic (0xAA../0xBB../0xCC..-style) test
# fixtures, exempt from the hex-literal allowlist gate since this is a
# test_*.py file (see tools/check_no_synthetic.py's is_test_file).
WETH = "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73"
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
V2_PAIR = "0xAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
V3_POOL = "0xBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
ZERO_ADDR = "0x0000000000000000000000000000000000000000"

# The exact RH values contracts/ArbExecutorV1_NOTES.md records as evidence for
# the L2-vs-L1 block-number distinction (section (a)/(g).3, 2026-09-26).
REAL_L1_DERIVED_BLOCK_NUMBER = 26_056_941
REAL_L2_HEIGHT = 72_524_222


# ---------------------------------------------------------------------------
# 1. Selector vs. the ACTUAL .sol struct declaration (not hardcoded twice)
# ---------------------------------------------------------------------------


def _extract_arbplan_field_types(sol_text: str) -> list[str]:
    m = re.search(r"struct\s+ArbPlan\s*\{(.*?)\}", sol_text, re.DOTALL)
    assert m is not None, "contracts/ArbExecutorV1.sol no longer declares `struct ArbPlan`"
    body = m.group(1)
    types: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.split("//")[0].strip()
        if not line or not line.endswith(";"):
            continue
        field_type = line[:-1].split()[0]
        types.append(field_type)
    return types


def test_execute_arb_selector_matches_sol_struct_field_order():
    sol_text = ARB_EXECUTOR_V1_SOL.read_text(encoding="utf-8")
    field_types = _extract_arbplan_field_types(sol_text)
    # ArbPlan's own declared field order, read directly from the .sol source.
    assert field_types == [
        "bytes", "bytes", "address", "address", "uint8",
        "uint256", "uint256", "uint256", "uint256",
    ]

    signature = f"executeArb(({','.join(field_types)}))"
    assert signature == EXECUTE_ARB_SIGNATURE

    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    selector = "0x" + k.hexdigest()[:8]

    assert selector == EXECUTE_ARB_SELECTOR
    # Matches the literal ArbExecutorV1_NOTES.md / tools/exec0_verify_replay.py
    # (pre-move) both independently recorded after grepping the real compiled
    # runtime bytecode for this exact 4-byte value.
    assert selector == "0x5e24f239"
    assert compute_selector(signature) == selector

    # The function itself is declared exactly once, taking the struct by
    # calldata reference -- confirms EXECUTE_ARB_SIGNATURE isn't accidentally
    # matching some other function of the same name.
    assert re.search(
        r"function\s+executeArb\s*\(\s*ArbPlan\s+calldata\s+plan\s*\)\s+external",
        sol_text,
    )


# ---------------------------------------------------------------------------
# 2. Independent reference re-implementation (pre-R19-PLAN inline encoder)
# ---------------------------------------------------------------------------


def _reference_encode_execute_arb(
    leg_a_bytes: bytes,
    leg_b_bytes: bytes,
    token_quote: str,
    token_base: str,
    direction: int,
    amount_in: int,
    min_profit: int,
    deadline: int,
    max_block_number: int,
) -> str:
    """Verbatim copy of tools/exec0_verify_replay.py's `encode_execute_arb`
    AS IT EXISTED before R19-PLAN moved it into tools/live/arbplan.py.
    Deliberately NOT calling anything in tools.live.arbplan -- an
    independent oracle, not a tautological self-comparison."""
    selector = "0x5e24f239"
    NUM_MEMBERS = 9
    tuple_head_size = NUM_MEMBERS * 32

    def encode_dynamic_bytes(b: bytes) -> bytes:
        pad_len = ((len(b) + 31) // 32) * 32
        return len(b).to_bytes(32, "big") + b.ljust(pad_len, b"\x00")

    leg_a_encoded = encode_dynamic_bytes(leg_a_bytes)
    leg_b_encoded = encode_dynamic_bytes(leg_b_bytes)
    offset_leg_a = tuple_head_size
    offset_leg_b = tuple_head_size + len(leg_a_encoded)

    def addr_word(a: str) -> bytes:
        return bytes.fromhex(a.lower().replace("0x", "").zfill(64))

    def uint_word(n: int) -> bytes:
        return int(n).to_bytes(32, "big")

    tuple_head = (
        uint_word(offset_leg_a) + uint_word(offset_leg_b)
        + addr_word(token_quote) + addr_word(token_base)
        + uint_word(direction) + uint_word(amount_in) + uint_word(min_profit)
        + uint_word(deadline) + uint_word(max_block_number)
    )
    tuple_tail = leg_a_encoded + leg_b_encoded
    top_level = uint_word(0x20) + tuple_head + tuple_tail
    return selector + top_level.hex()


REFERENCE_CASES = [
    dict(
        leg_a_bytes=LegSpec(kind="v2", pool=V2_PAIR, fee_bps=30).encode(),
        leg_b_bytes=LegSpec(kind="v3", pool=V3_POOL).encode(),
        token_quote=USDG, token_base=WETH, direction=1,
        amount_in=1_000_000_000, min_profit=9_500_000,
        deadline=2_000_000_000, max_block_number=72_524_224,
    ),
    dict(
        leg_a_bytes=LegSpec(
            kind="v4", token0=ZERO_ADDR, token1=WETH, fee=3000, tick_spacing=60, hooks=ZERO_ADDR,
        ).encode(),
        leg_b_bytes=LegSpec(kind="v2", pool=V2_PAIR, fee_bps=30).encode(),
        token_quote=WETH, token_base=USDG, direction=2,
        amount_in=500_000_000_000_000_000, min_profit=12345,
        deadline=1_800_000_000, max_block_number=80_000_000,
    ),
    dict(
        leg_a_bytes=LegSpec(kind="v3", pool=V3_POOL, v3_word_length=32).encode(),
        leg_b_bytes=LegSpec(kind="v3", pool=V2_PAIR, v3_word_length=32).encode(),
        token_quote=WETH, token_base=USDG, direction=1,
        amount_in=1, min_profit=1,
        deadline=1, max_block_number=1,
    ),
]


@pytest.mark.parametrize("case", REFERENCE_CASES)
def test_encode_execute_arb_matches_independent_reference_reimplementation(case):
    got = encode_execute_arb(**case)
    want = _reference_encode_execute_arb(**case)
    assert got == want
    assert got.startswith(EXECUTE_ARB_SELECTOR)


def test_exec0_verify_replay_reexports_the_same_function_object():
    """R19-PLAN moved the encoder out of tools/exec0_verify_replay.py; existing
    call sites (tools/exec0_verify_f1.py, tools/exec0_verify_round2.py) import
    `encode_execute_arb` from tools.exec0_verify_replay and must keep working
    unchanged -- confirms this is a genuine re-export, not a duplicate."""
    from tools.exec0_verify_replay import encode_execute_arb as replay_fn
    from tools.exec0_verify_f1 import encode_execute_arb as f1_fn
    from tools.exec0_verify_round2 import encode_execute_arb as round2_fn
    from tools.live.arbplan import encode_execute_arb as arbplan_fn

    assert replay_fn is arbplan_fn
    assert f1_fn is arbplan_fn
    assert round2_fn is arbplan_fn


# ---------------------------------------------------------------------------
# 3. Pinned golden hex vectors, per leg kind and for a full plan
# ---------------------------------------------------------------------------


def test_v2_leg_golden_bytes():
    leg = LegSpec(kind="v2", pool=V2_PAIR, fee_bps=30).encode()
    assert leg.hex() == (
        "0000000000000000000000000000000000000000000000000000000000000002"
        "000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        "000000000000000000000000000000000000000000000000000000000000001e"
    )
    assert len(leg) == 96


def test_v3_leg_golden_bytes_20_and_32_byte_forms():
    leg20 = LegSpec(kind="v3", pool=V3_POOL).encode()
    assert leg20.hex() == "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    assert len(leg20) == 20

    leg32 = LegSpec(kind="v3", pool=V3_POOL, v3_word_length=32).encode()
    assert leg32.hex() == (
        "000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    )
    assert len(leg32) == 32


def test_v4_leg_golden_bytes():
    leg = LegSpec(
        kind="v4", token0=ZERO_ADDR, token1=WETH, fee=3000, tick_spacing=60, hooks=ZERO_ADDR,
    ).encode()
    assert leg.hex() == (
        "0000000000000000000000000000000000000000000000000000000000000000"
        "0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
        "0000000000000000000000000000000000000000000000000000000000000bb8"
        "000000000000000000000000000000000000000000000000000000000000003c"
        "0000000000000000000000000000000000000000000000000000000000000000"
    )
    assert len(leg) == 160


GOLDEN_CALLDATA_V2V3 = (
    "0x5e24f239"
    "0000000000000000000000000000000000000000000000000000000000000020"
    "0000000000000000000000000000000000000000000000000000000000000120"
    "00000000000000000000000000000000000000000000000000000000000001a0"
    "0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168"
    "0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
    "0000000000000000000000000000000000000000000000000000000000000001"
    "000000000000000000000000000000000000000000000000000000003b9aca00"
    "000000000000000000000000000000000000000000000000000000000090f560"
    "0000000000000000000000000000000000000000000000000000000077359400"
    "000000000000000000000000000000000000000000000000000000000452a1c0"
    "0000000000000000000000000000000000000000000000000000000000000060"
    "0000000000000000000000000000000000000000000000000000000000000002"
    "000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    "000000000000000000000000000000000000000000000000000000000000001e"
    "0000000000000000000000000000000000000000000000000000000000000014"
    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb000000000000000000000000"
)


def test_full_plan_golden_calldata_v2_then_v3():
    plan = build_arb_plan(
        leg_a=LegSpec(kind="v2", pool=V2_PAIR, fee_bps=30),
        leg_b=LegSpec(kind="v3", pool=V3_POOL),
        token_quote=USDG, token_base=WETH,
        direction=1, amount_in=1_000_000_000,
        est_net_profit_raw=10_000_000,
        target_l2_block=REAL_L2_HEIGHT,
        deadline=2_000_000_000,
    )
    assert plan.min_profit == 9_500_000  # 10_000_000 * 0.95 default safety factor
    assert plan.max_block_number == REAL_L2_HEIGHT + 2  # default slack

    calldata = encode_execute_arb_calldata(plan)
    assert calldata == GOLDEN_CALLDATA_V2V3
    # Independently reproduced by the reference re-implementation on the exact
    # same already-encoded leg bytes + derived fields.
    assert calldata == _reference_encode_execute_arb(
        plan.leg_a, plan.leg_b, plan.token_quote, plan.token_base,
        plan.direction, plan.amount_in, plan.min_profit, plan.deadline, plan.max_block_number,
    )


def test_leg_spec_from_pool_meta_matches_manual_v3_construction():
    """Cross-checks leg_spec_from_pool_meta's V3 branch against the exact
    manual byte construction tools/exec0_verify_replay.py's `resolve_leg`
    uses for the historical V3 replay records
    (`bytes.fromhex(pool_id_norm.replace('0x','').zfill(40)[-40:])`),
    confirming the shadow-pipeline-facing helper and the historical replay
    tooling agree on one V3 leg encoding."""
    meta = {"is_v3": True, "is_v4": False, "factory": "0xdeadbeef00000000000000000000000000000001"}
    spec = leg_spec_from_pool_meta(V3_POOL, meta)
    manual = bytes.fromhex(V3_POOL.lower().replace("0x", "").zfill(40)[-40:])
    assert spec.encode() == manual


def test_leg_spec_from_pool_meta_v4_and_v2():
    v4_meta = {
        "is_v4": True, "token0": ZERO_ADDR, "token1": WETH, "fee": 3000,
        "tickSpacing": 60, "hooks": ZERO_ADDR,
    }
    spec = leg_spec_from_pool_meta("unused-for-v4", v4_meta)
    assert spec.encode() == LegSpec(
        kind="v4", token0=ZERO_ADDR, token1=WETH, fee=3000, tick_spacing=60, hooks=ZERO_ADDR,
    ).encode()

    v2_meta = {"is_v3": False, "is_v4": False}
    spec2 = leg_spec_from_pool_meta(V2_PAIR, v2_meta, fee_bps_if_v2=30)
    assert spec2.encode() == LegSpec(kind="v2", pool=V2_PAIR, fee_bps=30).encode()

    with pytest.raises(ArbPlanError):
        leg_spec_from_pool_meta(V2_PAIR, v2_meta)  # missing fee_bps_if_v2


# ---------------------------------------------------------------------------
# 4. maxBlockNumber: hard L2-scale sanity bound (never L1/block.number-scale)
# ---------------------------------------------------------------------------


def test_max_block_number_rejects_the_real_l1_derived_value_from_notes_md():
    # The exact L1-derived block.number value ArbExecutorV1_NOTES.md recorded
    # at the same real instant as REAL_L2_HEIGHT (2026-09-26) -- a caller that
    # accidentally passed this in would silently defeat the on-chain
    # BLOCK_TOO_HIGH staleness check.
    with pytest.raises(ArbPlanError, match="L2-scale sanity bound"):
        compute_max_block_number(REAL_L1_DERIVED_BLOCK_NUMBER)


def test_max_block_number_rejects_sanity_bound_exactly():
    with pytest.raises(ArbPlanError):
        compute_max_block_number(50_000_000)  # boundary itself must not pass


def test_max_block_number_accepts_real_l2_height_with_default_slack():
    assert compute_max_block_number(REAL_L2_HEIGHT) == REAL_L2_HEIGHT + 2


def test_max_block_number_custom_slack_and_negative_slack_rejected():
    assert compute_max_block_number(REAL_L2_HEIGHT, slack_blocks=100) == REAL_L2_HEIGHT + 100
    assert compute_max_block_number(REAL_L2_HEIGHT, slack_blocks=0) == REAL_L2_HEIGHT
    with pytest.raises(ArbPlanError):
        compute_max_block_number(REAL_L2_HEIGHT, slack_blocks=-1)


def test_build_arb_plan_rejects_l1_scale_target_block():
    with pytest.raises(ArbPlanError, match="L2-scale sanity bound"):
        build_arb_plan(
            leg_a=LegSpec(kind="v3", pool=V3_POOL), leg_b=LegSpec(kind="v3", pool=V2_PAIR),
            token_quote=USDG, token_base=WETH, direction=1, amount_in=1,
            est_net_profit_raw=1, target_l2_block=REAL_L1_DERIVED_BLOCK_NUMBER, deadline=1,
        )


# ---------------------------------------------------------------------------
# 5. minProfit: derived from est net profit, never <= 0 -- and NEVER
#    fabricated (floored to a fake positive value) for a non-positive
#    estimate either (Q1 review, PR #63).
# ---------------------------------------------------------------------------


def test_min_profit_scales_by_safety_factor():
    assert compute_min_profit(1_000_000, safety_factor=0.95) == 950_000
    assert compute_min_profit(1_000_000, safety_factor=0.5, floor_raw=1) == 500_000


def test_min_profit_rejects_non_positive_estimate_rather_than_flooring_it():
    """Q1 review (PR #63): a zero or negative est_net_profit_raw must raise
    ArbPlanError("NON_POSITIVE_EST_PROFIT: ...") -- NOT be silently floored up
    to floor_raw. Flooring a net-negative/breakeven estimate to a positive
    minProfit would fabricate an on-chain profit guarantee for a plan this
    pipeline itself never expected to be profitable."""
    for bad_estimate in (0, -1, -5_000_000):
        with pytest.raises(ArbPlanError, match="NON_POSITIVE_EST_PROFIT"):
            compute_min_profit(bad_estimate)
        with pytest.raises(ArbPlanError, match="NON_POSITIVE_EST_PROFIT"):
            compute_min_profit(bad_estimate, floor_raw=42)


def test_build_arb_plan_rejects_non_positive_est_net_profit_when_no_override():
    """Same NON_POSITIVE_EST_PROFIT rejection surfaces through build_arb_plan
    when no explicit min_profit_override is given -- this is exactly the path
    tools/shadow/pipeline.py hits for a net-negative/breakeven order, and
    tools/test_shadow_arbplan_wiring.py confirms it ends up in
    ShadowOrder.arbplan_error, not a fabricated ShadowOrder.arb_plan."""
    for bad_estimate in (0, -1_000_000):
        with pytest.raises(ArbPlanError, match="NON_POSITIVE_EST_PROFIT"):
            build_arb_plan(
                leg_a=LegSpec(kind="v3", pool=V3_POOL), leg_b=LegSpec(kind="v3", pool=V2_PAIR),
                token_quote=USDG, token_base=WETH, direction=1, amount_in=1,
                est_net_profit_raw=bad_estimate, target_l2_block=REAL_L2_HEIGHT, deadline=1,
            )
    # An explicit min_profit_override bypasses compute_min_profit entirely,
    # so a non-positive est_net_profit_raw alongside a valid positive
    # override must still succeed (the override is exact, not derived).
    plan = build_arb_plan(
        leg_a=LegSpec(kind="v3", pool=V3_POOL), leg_b=LegSpec(kind="v3", pool=V2_PAIR),
        token_quote=USDG, token_base=WETH, direction=1, amount_in=1,
        est_net_profit_raw=-1_000_000, target_l2_block=REAL_L2_HEIGHT, deadline=1,
        min_profit_override=5,
    )
    assert plan.min_profit == 5


def test_min_profit_floor_dominates_when_scaled_value_is_smaller():
    # A tiny estimated profit scaled down further by safety_factor must still
    # clamp up to floor_raw, never sit below it.
    assert compute_min_profit(2, safety_factor=0.1, floor_raw=5) == 5


def test_min_profit_rejects_non_positive_floor_and_bad_safety_factor():
    with pytest.raises(ArbPlanError):
        compute_min_profit(1_000_000, floor_raw=0)
    with pytest.raises(ArbPlanError):
        compute_min_profit(1_000_000, floor_raw=-1)
    with pytest.raises(ArbPlanError):
        compute_min_profit(1_000_000, safety_factor=0.0)
    with pytest.raises(ArbPlanError):
        compute_min_profit(1_000_000, safety_factor=1.5)


def test_build_arb_plan_min_profit_override_must_still_be_positive():
    with pytest.raises(ArbPlanError):
        build_arb_plan(
            leg_a=LegSpec(kind="v3", pool=V3_POOL), leg_b=LegSpec(kind="v3", pool=V2_PAIR),
            token_quote=USDG, token_base=WETH, direction=1, amount_in=1,
            est_net_profit_raw=1_000_000, target_l2_block=REAL_L2_HEIGHT, deadline=1,
            min_profit_override=0,
        )


# ---------------------------------------------------------------------------
# 6. Other hard invariants
# ---------------------------------------------------------------------------


def test_build_arb_plan_rejects_zero_amount_in():
    with pytest.raises(ArbPlanError, match="ZERO_AMOUNT_IN"):
        build_arb_plan(
            leg_a=LegSpec(kind="v3", pool=V3_POOL), leg_b=LegSpec(kind="v3", pool=V2_PAIR),
            token_quote=USDG, token_base=WETH, direction=1, amount_in=0,
            est_net_profit_raw=1, target_l2_block=REAL_L2_HEIGHT, deadline=1,
        )


def test_build_arb_plan_accepts_raw_bytes_legs_not_just_legspec():
    raw_leg_a = LegSpec(kind="v3", pool=V3_POOL).encode()
    raw_leg_b = LegSpec(kind="v3", pool=V2_PAIR).encode()
    plan = build_arb_plan(
        leg_a=raw_leg_a, leg_b=raw_leg_b,
        token_quote=USDG, token_base=WETH, direction=1, amount_in=1,
        est_net_profit_raw=1, target_l2_block=REAL_L2_HEIGHT, deadline=1,
    )
    assert plan.leg_a == raw_leg_a
    assert plan.leg_b == raw_leg_b


def test_v2_leg_rejects_fee_bps_out_of_range():
    with pytest.raises(ValueError):
        LegSpec(kind="v2", pool=V2_PAIR, fee_bps=10_000).encode()  # denominator itself, must be < 10000


def test_unknown_leg_kind_rejected():
    with pytest.raises(ArbPlanError):
        LegSpec(kind="v5", pool=V3_POOL).encode()
