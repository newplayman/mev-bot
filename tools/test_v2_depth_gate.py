#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_depth_gate.py: Zero-network coverage for R14-V2 Task B fixes.

Covers (Task C):
1. estimate_v2_leg_usd_depth() pure-function pricing rule, hand-computed exact values.
2. A V2 leg whose block reserves convert to < v2_min_depth_usd on one side is excluded
   (UNSUPPORTED_V2_LOW_LIQUIDITY) BEFORE the expensive roundtrip-quoter eth_call is
   ever made, and increments stats["v2_low_liquidity_exclusions"].
3. A V2 leg whose reserve side is a token with no USDG/USDC/WETH pricing rule is
   excluded (UNSUPPORTED_V2_DEPTH_UNPRICED), separate from LOW_LIQUIDITY, and does not
   spend the roundtrip-quoter eth_call either.
4. A V2 leg with a factory present-but-unverified in config/v2_fee_table.toml (the real
   "0x8bceaa40..." entry, 30 bps / denominator 10000) that clears the depth gate gets a
   real quote: leg1_out_raw is asserted bit-for-bit against
   tools.v2_quote_adapter.compute_v2_amount_out() (cross-checked against an inline
   replica of the same integer formula), evidence_level == "V2_FEE_INFERRED", and its
   gross/net numbers are isolated from the verified-only tally
   (stats["valid_quoted"]/["net_positive_count"]) while appearing in the parallel
   "including V2-inferred" tally (stats["*_incl_v2_inferred"]).

All RPC responses are hand-constructed hex literals fed to a small in-file mock client
(DepthGateMockClient below) — zero real network/RPC calls anywhere in this file. No
fixture files are needed: every number here is either a synthetic test vector chosen by
this test (analogous to the pre-existing test_integer_math_manual_test_vectors in
tools/test_v2_quote_adapter.py) or read directly from the tracked
config/v2_fee_table.toml (not from data/ or reports/).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from tools.radar_full_scanner import (
    STATE_OVERRIDE_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    estimate_v2_leg_usd_depth,
    execute_precision_quotes,
)
from tools.v2_quote_adapter import SELECTOR_GET_RESERVES, V2QuoteAdapter, compute_v2_amount_out

# Real factory entry from config/v2_fee_table.toml (tracked file, not data/ or reports/):
# inferred 30 bps / 10000 denominator, verified=false. Read it live so this test tracks
# the real config rather than a copy that could silently drift out of sync.
_KNOWN_UNVERIFIED_FACTORY = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
_FEE_TABLE = V2QuoteAdapter().fee_table
assert _KNOWN_UNVERIFIED_FACTORY in _FEE_TABLE, (
    f"Test fixture assumption violated: {_KNOWN_UNVERIFIED_FACTORY} must be present in "
    "config/v2_fee_table.toml with verified=false for this test to exercise V2_FEE_INFERRED"
)
assert _FEE_TABLE[_KNOWN_UNVERIFIED_FACTORY]["verified"] is False, (
    f"Test fixture assumption violated: {_KNOWN_UNVERIFIED_FACTORY} is now verified=true "
    "in config/v2_fee_table.toml — this test's V2_FEE_INFERRED expectation is stale"
)
_FEE_NUM = _FEE_TABLE[_KNOWN_UNVERIFIED_FACTORY]["fee_numerator"]
_FEE_DEN = _FEE_TABLE[_KNOWN_UNVERIFIED_FACTORY]["fee_denominator"]


def _word(value: int) -> str:
    if value < 0:
        value = (1 << 256) + value
    return hex(value)[2:].zfill(64)


def _encode_reserves(reserve0: int, reserve1: int, block_timestamp_last: int = 0) -> str:
    return "0x" + _word(reserve0) + _word(reserve1) + _word(block_timestamp_last)


def _encode_roundtrip_result(
    size_usdg: int,
    direction: int,
    leg1_out: int,
    leg2_out: int,
    gross_profit_raw: int,
    model_a: int,
    model_b: int,
) -> str:
    return "0x" + "".join(
        _word(v) for v in (size_usdg, direction, leg1_out, leg2_out, gross_profit_raw, model_a, model_b)
    )


class DepthGateMockClient:
    """
    Minimal hermetic mock: routes getReserves() eth_calls by pool address, and the
    on-chain roundtrip-quoter eth_call (to STATE_OVERRIDE_ADDR) to a single
    pre-baked response, so tests do not need to replicate
    encode_quote_roundtrip_universal's exact calldata bytes to match a dict key.
    Records every eth_call in call_history so tests can assert which calls were (not)
    made — in particular, that the expensive roundtrip-quoter call is never issued for a
    candidate excluded by the depth gate.
    """

    def __init__(
        self,
        reserves_by_pool: Optional[Dict[str, str]] = None,
        roundtrip_result_hex: Optional[str] = None,
        block_info: Optional[Dict[str, Any]] = None,
    ):
        self.reserves_by_pool = {k.lower(): v for k, v in (reserves_by_pool or {}).items()}
        self.roundtrip_result_hex = roundtrip_result_hex
        self.block_info = block_info or {"hash": "0x" + "ab" * 32, "baseFeePerGas": "0x0"}
        self.call_history: List[Tuple[str, str, Any]] = []
        self.lane_cu_consumed = 0

    @property
    def call_count(self) -> int:
        return len(self.call_history)

    def get_block_by_number(self, block_num: int) -> Optional[Dict[str, Any]]:
        self.lane_cu_consumed += 15
        return self.block_info

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        to_norm = to_addr.lower()
        self.call_history.append((to_norm, data_hex.lower(), block_ref))
        self.lane_cu_consumed += 25
        if data_hex.lower() == SELECTOR_GET_RESERVES.lower() and to_norm in self.reserves_by_pool:
            return {"ok": True, "result": self.reserves_by_pool[to_norm]}
        if to_norm == STATE_OVERRIDE_ADDR and self.roundtrip_result_hex is not None:
            return {"ok": True, "result": self.roundtrip_result_hex}
        return {"ok": False, "result": None, "error": f"Unmocked eth_call to {to_norm} data={data_hex}"}

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        if method == "eth_call" and len(params) >= 2:
            call_obj = params[0]
            block_ref = params[1]
            return self.eth_call(call_obj.get("to", ""), call_obj.get("data", ""), block_ref)
        return {"ok": False, "result": None, "error": f"Unsupported method {method}"}


def _v2_v3_candidate(pool_v2: str, pool_v3: str, open_block: int, token0: str, token1: str) -> Dict[str, Any]:
    return {
        "open_block": open_block,
        "pool_a": pool_v2,
        "pool_b": pool_v3,
        "tokens": [token0, token1],
        "pair": "WETH/USDG",
        "type": "CROSS_POOL",
    }


def _v3_meta(pool_addr: str) -> Dict[str, Any]:
    return {
        "pool": pool_addr,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
        "is_v3": True,
        "is_v4": False,
        "venue": "uniswap_v3",
        "status": "RESOLVED",
    }


# ---------------------------------------------------------------------------
# 1. estimate_v2_leg_usd_depth: pure-function pricing rule, hand-computed exact values.
# ---------------------------------------------------------------------------

def test_estimate_v2_leg_usd_depth_usdg_exact():
    # 5,000,000 raw units at 6 decimals = 5.0 USDG = $5.00 exactly (1 USD/USDG rule).
    assert estimate_v2_leg_usd_depth(USDG_ADDR, 5_000_000, eth_price=9999.0) == 5.0


def test_estimate_v2_leg_usd_depth_weth_exact():
    # 2 WETH (2 * 10**18 raw) at eth_price=3000.0 -> exactly 6000.0 USD.
    assert estimate_v2_leg_usd_depth(WETH_ADDR, 2 * 10**18, eth_price=3000.0) == 6000.0


def test_estimate_v2_leg_usd_depth_unpriced_token_returns_none():
    other_token = "0x" + "77" * 20
    assert estimate_v2_leg_usd_depth(other_token, 123_456, eth_price=3000.0) is None


# ---------------------------------------------------------------------------
# 2. Low-liquidity exclusion: gate fires before the roundtrip-quoter eth_call.
# ---------------------------------------------------------------------------

def test_v2_low_liquidity_excluded_before_roundtrip_call():
    pool_v2 = "0x" + "aa" * 20
    pool_v3 = "0x" + "bb" * 20
    resolved_pools = {
        pool_v2: {
            "pool": pool_v2,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": _KNOWN_UNVERIFIED_FACTORY,
            "is_v3": False,
            "is_v4": False,
            "venue": "other_v2_factory_0x8bceaa40",
            "status": "RESOLVED",
        },
        pool_v3: _v3_meta(pool_v3),
    }
    candidates = [_v2_v3_candidate(pool_v2, pool_v3, open_block=70000000, token0=WETH_ADDR, token1=USDG_ADDR)]

    # WETH-side reserve is 1 wei (~$0.0000000000000028 even at a generous fallback
    # price) — unambiguously below any sane v2_min_depth_usd threshold regardless of
    # exact eth_price. USDG-side reserve is deliberately large so only ONE side is thin,
    # proving the gate checks BOTH sides (min of the two), not just one.
    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _encode_reserves(reserve0=1, reserve1=200_000 * 10**6)},
        roundtrip_result_hex=None,  # must never be consulted
    )

    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
        v2_min_depth_usd=1000.0,
    )

    assert results[0]["status"] == "UNSUPPORTED_V2_LOW_LIQUIDITY"
    assert results[0]["gross_profit_usdg"] is None
    assert results[0]["net_profit_usdg"] is None
    assert stats["v2_low_liquidity_exclusions"] == 1
    assert stats["v2_depth_unpriced_exclusions"] == 0
    assert stats["valid_quoted"] == 0
    assert stats["v2_fee_inferred_quoted_count"] == 0

    # The expensive roundtrip-quoter eth_call must never have been made.
    assert not any(addr == STATE_OVERRIDE_ADDR for addr, _data, _blk in client.call_history), (
        "Low-liquidity V2 candidate must be excluded before the roundtrip-quoter eth_call"
    )
    # Exactly one getReserves() call was spent (on the V2 leg being gated).
    reserve_calls = [c for c in client.call_history if c[1] == SELECTOR_GET_RESERVES.lower()]
    assert len(reserve_calls) == 1


def test_v2_depth_unpriced_when_side_token_has_no_pricing_rule():
    pool_v2 = "0x" + "cc" * 20
    pool_v3 = "0x" + "dd" * 20
    other_token = "0x" + "77" * 20
    resolved_pools = {
        pool_v2: {
            "pool": pool_v2,
            "token0": WETH_ADDR,
            "token1": other_token,
            "factory": _KNOWN_UNVERIFIED_FACTORY,
            "is_v3": False,
            "is_v4": False,
            "venue": "other_v2_factory_0x8bceaa40",
            "status": "RESOLVED",
        },
        pool_v3: _v3_meta(pool_v3),
    }
    candidates = [_v2_v3_candidate(pool_v2, pool_v3, open_block=70000001, token0=WETH_ADDR, token1=other_token)]

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _encode_reserves(reserve0=100 * 10**18, reserve1=500_000 * 10**18)},
        roundtrip_result_hex=None,
    )

    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
        v2_min_depth_usd=1000.0,
    )

    assert results[0]["status"] == "UNSUPPORTED_V2_DEPTH_UNPRICED"
    assert results[0]["gross_profit_usdg"] is None
    assert stats["v2_depth_unpriced_exclusions"] == 1
    assert stats["v2_low_liquidity_exclusions"] == 0
    assert not any(addr == STATE_OVERRIDE_ADDR for addr, _data, _blk in client.call_history)


# ---------------------------------------------------------------------------
# 3. V2_FEE_INFERRED quoting: hand-computed exact match, isolated from the verified-only
#    tally, present in the "including V2-inferred" parallel tally.
# ---------------------------------------------------------------------------

def test_v2_fee_inferred_quote_matches_hand_computation_and_is_isolated():
    pool_v2 = "0x" + "ee" * 20
    pool_v3 = "0x" + "ff11" + "22" * 18  # distinct fake V3 pool address
    resolved_pools = {
        pool_v2: {
            "pool": pool_v2,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": _KNOWN_UNVERIFIED_FACTORY,
            "is_v3": False,
            "is_v4": False,
            "venue": "other_v2_factory_0x8bceaa40",
            "status": "RESOLVED",
        },
        pool_v3: _v3_meta(pool_v3),
    }
    candidates = [_v2_v3_candidate(pool_v2, pool_v3, open_block=70000002, token0=WETH_ADDR, token1=USDG_ADDR)]

    # Reserves: 100 WETH / 200,000 USDG — both sides clear a $1000 depth gate at any
    # sane eth_price (even the code's own 2750.0 fallback: 100 * 2750 = $275,000).
    reserve_weth = 100 * 10**18
    reserve_usdg = 200_000 * 10**6

    # Leg 1 (the V2 leg, pool_a): swap 1 WETH into the pool (token0->token1 direction).
    amount_in = 1 * 10**18

    # Hand computation #1: call the real reference implementation directly.
    expected_leg1_out = compute_v2_amount_out(
        amount_in=amount_in,
        reserve_in=reserve_weth,
        reserve_out=reserve_usdg,
        fee_numerator=_FEE_NUM,
        fee_denominator=_FEE_DEN,
    )
    # Hand computation #2: inline replica of the exact same UniswapV2Library formula,
    # cross-checked against #1 before either is trusted (task requirement: replicate
    # the formula inline and cross-check both give the same number).
    amount_in_with_fee = amount_in * (_FEE_DEN - _FEE_NUM)
    replica_leg1_out = (amount_in_with_fee * reserve_usdg) // (reserve_weth * _FEE_DEN + amount_in_with_fee)
    assert expected_leg1_out == replica_leg1_out, (
        f"Cross-check failed: compute_v2_amount_out={expected_leg1_out} vs inline replica={replica_leg1_out}"
    )
    assert expected_leg1_out > 0, "DEGENERATE test vector: hand-computed leg1_out must be positive"

    # The round-trip's OTHER leg (V3, not under test here) and overall gross profit are
    # arbitrary-but-fixed synthetic numbers: this test verifies that
    # execute_precision_quotes correctly SURFACES the roundtrip contract's already-
    # computed numbers instead of nulling them out for a V2 leg — it does not re-test
    # the V3 quoter or the contract's own profit-maximizing search, which are covered
    # elsewhere (tools/test_wp2_quoter_boundary.py).
    gross_profit_raw = 2000 * 10**6  # 2000.0 USDG raw (6 decimals)
    leg2_out_raw_value = 202_000 * 10**6
    size_usdg_raw = 1000 * 10**6
    direction = 0

    roundtrip_hex = _encode_roundtrip_result(
        size_usdg=size_usdg_raw,
        direction=direction,
        leg1_out=expected_leg1_out,
        leg2_out=leg2_out_raw_value,
        gross_profit_raw=gross_profit_raw,
        model_a=2,  # MODEL_V2_ADAPTER_VERIFIED_FEE — pool_a (the V2 leg) is queried first
        model_b=1,  # MODEL_V3_EXACT
    )

    client = DepthGateMockClient(
        reserves_by_pool={pool_v2: _encode_reserves(reserve0=reserve_weth, reserve1=reserve_usdg)},
        roundtrip_result_hex=roundtrip_hex,
        # baseFeePerGas=0x0 -> gas_cost_usdg is exactly 0.0 regardless of eth_price, so
        # net_profit_usdg == gross_profit_usdg == 2000.0 exactly, with no float fuzz
        # from the (unmocked, fallback 2750.0) WETH/USDG price entering the arithmetic.
        block_info={"hash": "0x" + "cd" * 32, "baseFeePerGas": "0x0"},
    )

    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
        v2_min_depth_usd=1000.0,
    )

    r = results[0]
    assert r["status"] == "QUOTED"
    assert r["evidence_level"] == "V2_FEE_INFERRED"
    assert r["fee_verified"] is False
    assert r["model_family"] == "V2_CONSTANT_PRODUCT"
    assert r["leg1_out_raw"] == "0x" + hex(expected_leg1_out)[2:].zfill(64)
    assert r["gross_profit_usdg"] == 2000.0
    assert r["net_profit_usdg"] == 2000.0
    assert r["is_net_positive"] is True

    # Isolation: excluded from the verified-only headline tally — with only this one
    # (inferred-fee) candidate sampled, the verified-only net_profits list is empty, so
    # compute_distribution() returns all-None (see tools/radar_full_scanner.py
    # compute_distribution: `if not vals: return {"min": None, ...}`).
    assert stats["valid_quoted"] == 0
    assert stats["net_positive_count"] == 0
    assert stats["net_profit_distribution"]["max"] is None
    # ...but present in the "including V2-inferred" parallel tally.
    assert stats["v2_fee_inferred_quoted_count"] == 1
    assert stats["valid_quoted_incl_v2_inferred"] == 1
    assert stats["net_positive_count_incl_v2_inferred"] == 1
    assert stats["net_profit_distribution_incl_v2_inferred"]["max"] == 2000.0

    # The two result sets are genuinely separate stats-dict keys, not a single merged
    # number under two names.
    assert "net_positive_count" in stats and "net_positive_count_incl_v2_inferred" in stats
    assert stats["net_positive_count"] != stats["net_positive_count_incl_v2_inferred"]
