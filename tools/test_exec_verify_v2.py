#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_exec_verify_v2.py: Unit and regression tests for Uniswap V2 leg support
in ExecSimArbV4.sol (R14-EXECV2).

Verifies, entirely offline (zero RPC, zero network):
1. ExecSimArbV4 still compiles cleanly with the V2 leg branch added.
2. The public ABI (function names, input types, output types) is byte-for-byte
   identical to the pre-existing V3/V4-only contract -- no new external surface.
3. V2 leg encoding (abi.encode(uint8 kind=2, address pair, uint16 feeBps)) round-trips
   through decode_v2_leg exactly, for a range of fees including the boundaries.
4. V2 leg length (96 bytes) never collides with V3 legs (20/32 bytes) or V4 legs
   (>=160 bytes) -- is_v2_leg/is a strict, unambiguous partition.
5. decode_v2_leg rejects wrong lengths and wrong kind tags rather than guessing.
6. Fee table lookup (config/v2_fee_table.toml, copied verbatim from production)
   resolves known factories and explicitly marks unknown factories FEE_UNKNOWN
   rather than defaulting to any fee.
7. A fee_denominator != 10000 entry is also treated as FEE_UNKNOWN (never rescaled/
   guessed), since ExecSimArbV4's on-chain formula is fixed to bps-out-of-10000.
8. resolve_v2_candidate_legs correctly resolves genuine V2 legs, leaves V3/V4 legs
   untouched, and marks a candidate unresolved (not guessed) when any V2 leg's
   factory is unknown.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.solc_resolver import resolve_solc
from tools.exec_verify_v4 import (
    EXEC_SIM_V4_SOL,
    LEG_KIND_V2,
    V2_LEG_BYTE_LENGTH,
    decode_v2_leg,
    encode_v2_leg,
    get_exec_sim_v4_runtime_bytecode,
    is_v2_leg,
    resolve_v2_candidate_legs,
    resolve_v2_leg_fee_bps,
)
from tools.v2_quote_adapter import load_v2_fee_table, DEFAULT_FEE_TABLE_PATH
from tools.conftest import requires_solc

# Reference ABI shape captured from the V3/V4-only contract before R14-EXECV2 added the
# V2 leg branch. Every entry must still be present, unchanged, after the V2 extension --
# executeArbMixed/executeArb ABI (and all other externals) must be byte-for-byte identical.
PRE_EXECV2_FUNCTION_SIGNATURES: Dict[str, Dict[str, Any]] = {
    "POOL_MANAGER": {"inputs": [], "outputs": ["address"]},
    "WETH_ADDR": {"inputs": [], "outputs": ["address"]},
    "algebraSwapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "executeArb": {
        "inputs": ["address", "address", "address", "address", "uint8", "uint256"],
        "outputs": ["tuple"],
    },
    "executeArbMixed": {
        "inputs": ["bytes", "bytes", "address", "address", "uint8", "uint256"],
        "outputs": ["tuple"],
    },
    "pancakeV3SwapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "probeTransfer": {"inputs": ["address", "address", "uint256"], "outputs": ["uint256", "uint256"]},
    "ramsesSwapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "ramsesV3SwapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "swapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "uniswapV3SwapCallback": {"inputs": ["int256", "int256", "bytes"], "outputs": []},
    "unlockCallback": {"inputs": ["bytes"], "outputs": ["bytes"]},
}

SOME_PAIR_A = "0x1111111111111111111111111111111111111111"
SOME_PAIR_B = "0x00000000000000000000000000000000c0ffee00"


def _compile_abi() -> list:
    solc_bin = resolve_solc()
    cmd = [solc_bin, "--via-ir", "--optimize", "--abi", str(EXEC_SIM_V4_SOL)]
    out = subprocess.check_output(cmd, stderr=subprocess.PIPE).decode("utf-8")
    marker = "======= contracts/ExecSimArbV4.sol:ExecSimArbV4 ======="
    assert marker in out, f"ExecSimArbV4 not found in solc output: {out[:200]}"
    part = out.split(marker)[1].split("=======")[0]
    return json.loads(part.split("Contract JSON ABI\n")[1].strip())


@requires_solc
def test_contract_compiles_with_v2_leg_support():
    """Asserts ExecSimArbV4 still compiles to non-trivial runtime bytecode after the V2 leg branch was added."""
    solc_bin = resolve_solc()
    assert Path(solc_bin).is_file(), f"solc binary not found: {solc_bin}"
    assert EXEC_SIM_V4_SOL.is_file(), f"ExecSimArbV4.sol missing: {EXEC_SIM_V4_SOL}"

    bytecode = get_exec_sim_v4_runtime_bytecode(solc_bin)
    assert bytecode.startswith("0x"), "Bytecode must start with 0x"
    assert len(bytecode) > 1000, f"Bytecode unexpectedly short: {len(bytecode)} hex chars"


@requires_solc
def test_abi_unchanged_after_v2_extension():
    """
    Asserts the compiled ABI's function set is byte-for-byte identical to the
    pre-existing V3/V4-only contract: same function names, same input types, same
    output types, and no new external functions introduced by the V2 leg support.
    """
    abi = _compile_abi()
    funcs = [f for f in abi if f.get("type") == "function"]
    func_map = {f["name"]: f for f in funcs}

    assert set(func_map.keys()) == set(PRE_EXECV2_FUNCTION_SIGNATURES.keys()), (
        f"Function set changed: got {sorted(func_map.keys())}, "
        f"expected {sorted(PRE_EXECV2_FUNCTION_SIGNATURES.keys())}"
    )

    for name, expected in PRE_EXECV2_FUNCTION_SIGNATURES.items():
        fn = func_map[name]
        got_inputs = [i["type"] for i in fn["inputs"]]
        got_outputs = [o["type"] for o in fn["outputs"]]
        assert got_inputs == expected["inputs"], f"{name} input types changed: {got_inputs} != {expected['inputs']}"
        assert got_outputs == expected["outputs"], f"{name} output types changed: {got_outputs} != {expected['outputs']}"


def test_v2_leg_encode_decode_roundtrip():
    """Asserts encode_v2_leg/decode_v2_leg round-trip exactly for a range of fees, including boundaries."""
    for fee_bps in (0, 1, 30, 25, 9998, 9999):
        leg = encode_v2_leg(SOME_PAIR_A, fee_bps)
        assert len(leg) == V2_LEG_BYTE_LENGTH == 96
        decoded = decode_v2_leg(leg)
        assert decoded["kind"] == LEG_KIND_V2 == 2
        assert decoded["pair"] == SOME_PAIR_A.lower()
        assert decoded["fee_bps"] == fee_bps


def test_v2_leg_encode_rejects_out_of_range_fee():
    """Asserts encode_v2_leg refuses fee_bps >= 10000 or negative rather than silently truncating."""
    with pytest.raises(ValueError):
        encode_v2_leg(SOME_PAIR_A, 10000)
    with pytest.raises(ValueError):
        encode_v2_leg(SOME_PAIR_A, -1)


def test_v2_leg_length_disambiguates_from_v3_and_v4():
    """
    Asserts is_v2_leg partitions leg encodings unambiguously against the V3 (20/32
    byte) and V4 (>=160 byte) leg lengths used by ExecSimArbV4._isV4Leg /
    _decodeV3Pool -- no length value satisfies more than one leg kind.
    """
    v3_leg_20 = b"\x11" * 20
    v3_leg_32 = b"\x00" * 12 + b"\x22" * 20
    v2_leg = encode_v2_leg(SOME_PAIR_B, 25)
    v4_leg = b"\x33" * 160

    assert not is_v2_leg(v3_leg_20)
    assert not is_v2_leg(v3_leg_32)
    assert is_v2_leg(v2_leg)
    assert not is_v2_leg(v4_leg)

    lengths = {len(v3_leg_20), len(v3_leg_32), len(v2_leg), len(v4_leg)}
    assert lengths == {20, 32, 96, 160}, f"Leg lengths must all be distinct, got {lengths}"


def test_v2_leg_decode_rejects_wrong_length_and_kind():
    """Asserts decode_v2_leg raises rather than guessing on malformed input."""
    with pytest.raises(ValueError):
        decode_v2_leg(b"\x11" * 20)  # V3-length leg, not V2
    with pytest.raises(ValueError):
        decode_v2_leg(b"\x33" * 160)  # V4-length leg, not V2

    # Well-formed length but wrong kind tag (kind=3 instead of LEG_KIND_V2=2)
    wrong_kind = (3).to_bytes(32, "big") + bytes.fromhex(SOME_PAIR_A[2:].zfill(64)) + (30).to_bytes(32, "big")
    assert len(wrong_kind) == V2_LEG_BYTE_LENGTH
    with pytest.raises(ValueError):
        decode_v2_leg(wrong_kind)


def test_v2_fee_table_lookup_known_factory():
    """Asserts a factory present in the real (production-copied) v2_fee_table.toml resolves without guessing."""
    assert DEFAULT_FEE_TABLE_PATH.is_file(), f"v2_fee_table.toml missing: {DEFAULT_FEE_TABLE_PATH}"
    table = load_v2_fee_table(DEFAULT_FEE_TABLE_PATH)
    assert len(table) >= 1, "Expected at least one factory entry in v2_fee_table.toml"

    known_factory = next(iter(table.keys()))
    expected_entry = table[known_factory]

    fee_bps, status, reason = resolve_v2_leg_fee_bps(known_factory, fee_table=table)
    assert status == "OK", f"Expected OK for known factory, got {status} ({reason})"
    assert reason is None
    assert fee_bps == expected_entry["fee_numerator"]


def test_v2_fee_table_lookup_unknown_factory_is_fee_unknown():
    """Asserts a factory absent from the fee table is marked FEE_UNKNOWN and skipped, never guessed."""
    table = load_v2_fee_table(DEFAULT_FEE_TABLE_PATH)
    unknown_factory = "0xdeaddeaddeaddeaddeaddeaddeaddeaddeaddead"
    assert unknown_factory not in table, "Test factory unexpectedly present in real fee table"

    fee_bps, status, reason = resolve_v2_leg_fee_bps(unknown_factory, fee_table=table)
    assert fee_bps is None
    assert status == "FEE_UNKNOWN"
    assert reason is not None and unknown_factory in reason


def test_v2_fee_table_lookup_missing_factory_argument_is_fee_unknown():
    """Asserts an empty/None factory (candidate lacks factory metadata) is FEE_UNKNOWN, not a silent default."""
    table = load_v2_fee_table(DEFAULT_FEE_TABLE_PATH)
    for missing in (None, "", "   "):
        fee_bps, status, reason = resolve_v2_leg_fee_bps(missing, fee_table=table)
        assert fee_bps is None
        assert status == "FEE_UNKNOWN"


def test_v2_fee_table_non_10000_denominator_is_fee_unknown_not_rescaled():
    """
    Asserts a fee table entry whose fee_denominator != 10000 is treated as
    FEE_UNKNOWN rather than being rescaled into feeBps -- ExecSimArbV4's on-chain
    formula is fixed to bps-out-of-10000, so any rescale would be a guess.
    """
    synthetic_table = {
        "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": {
            "fee_numerator": 3,
            "fee_denominator": 1000,  # NOT 10000
            "source": "synthetic_test_vector",
            "verified": True,
        }
    }
    fee_bps, status, reason = resolve_v2_leg_fee_bps(
        "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", fee_table=synthetic_table
    )
    assert fee_bps is None
    assert status == "FEE_UNKNOWN"
    assert "fee_denominator" in reason


def test_resolve_v2_candidate_legs_resolves_known_and_flags_unknown_factory():
    """
    Asserts resolve_v2_candidate_legs resolves a genuine V2 leg whose factory is
    known, and marks the candidate unresolved (FEE_UNKNOWN) when the other V2 leg's
    factory is absent from the fee table -- without ever guessing a fee for it.
    """
    table = load_v2_fee_table(DEFAULT_FEE_TABLE_PATH)
    known_factory = next(iter(table.keys()))

    pool_a = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    pool_b = "0xcccccccccccccccccccccccccccccccccccccccc"[:42]

    pool_registry = {
        "pools": {
            pool_a: {"is_v3": False, "is_v4": False, "factory": known_factory},
            pool_b: {"is_v3": False, "is_v4": False, "factory": "0xdeaddeaddeaddeaddeaddeaddeaddeaddeaddead"},
        }
    }
    candidate = {"pool_a": pool_a, "pool_b": pool_b}

    res = resolve_v2_candidate_legs(candidate, pool_registry, fee_table=table)

    assert res["has_v2_leg"] is True
    assert res["leg_a"]["is_v2"] is True
    assert res["leg_a"]["status"] == "RESOLVED"
    assert res["leg_a"]["leg_bytes"] is not None
    assert is_v2_leg(res["leg_a"]["leg_bytes"])

    assert res["leg_b"]["is_v2"] is True
    assert res["leg_b"]["status"] == "FEE_UNKNOWN"
    assert res["leg_b"]["leg_bytes"] is None

    assert res["all_resolved"] is False
    assert res["unresolved_reason"] is not None and "FEE_UNKNOWN" in res["unresolved_reason"]


def test_resolve_v2_candidate_legs_leaves_v3_v4_legs_untouched():
    """Asserts resolve_v2_candidate_legs correctly identifies non-V2 pools (V3/V4) as NOT_V2_LEG."""
    v3_pool = "0xdddddddddddddddddddddddddddddddddddddddd"[:42]
    v4_pool = "0x" + "e" * 64  # V4 pools are keyed by 32-byte pool id in this registry

    pool_registry = {
        "pools": {
            v3_pool: {"is_v3": True, "is_v4": False, "fee": 3000},
            v4_pool: {"is_v4": True, "token0": "0x0", "token1": "0x0"},
        }
    }
    candidate = {"pool_a": v3_pool, "pool_b": v4_pool}

    res = resolve_v2_candidate_legs(candidate, pool_registry)

    assert res["has_v2_leg"] is False
    assert res["leg_a"]["status"] == "NOT_V2_LEG"
    assert res["leg_b"]["status"] == "NOT_V2_LEG"
    assert res["all_resolved"] is True
    assert res["unresolved_reason"] is None
