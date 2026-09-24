# TEST_FIXTURE_ONLY
"""
tools/test_stock_arb_quote_tokens.py: Unit tests for R14-STOCKQT quote token extension and unquoted splitting.

Strict conformance to CONSTRAINTS & COMMON_RULES_CN.md:
1. WETH pricing and dollar conversion with hand-calculated examples.
2. Default parameter regression: preserves exact original online radar behavior (USDG only).
3. UNSUPPORTED_QUOTE_TOKEN counting and top 10 breakdown.
4. unquoted summary splitting: cu_truncated vs skipped_unsupported_quote_token.
5. Priority ordering: USDG > USDC > WETH dynamically loaded from config/contracts.toml.
6. Zero network, zero RPC, isolated via tmp_path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List
import pytest

from tools.block_time_index import BlockTimeIndex
from tools.stock_arb_hourly import (
    CANONICAL_USDG,
    CANONICAL_USDC,
    CANONICAL_WETH,
    load_canonical_quote_tokens,
    quote_candidate_episodes,
)
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    MEDIAN_GAS_USED,
    USDC_ADDR,
    USDG_ADDR,
    WETH_ADDR,
)


class MockQuoterClient:
    """Mock client returning deterministic quoter and simulation responses without RPC."""

    def __init__(
        self,
        cu_per_block: int = 15,
        cu_per_call: int = 25,
        amt_in_raw: int = 100 * 10**6,
        gross_raw: int = 10 * 10**6,
        direction: int = 1,
        eth_price: float = 2500.0,
    ):
        self.lane_cu_consumed = 0
        self.cu_per_block = cu_per_block
        self.cu_per_call = cu_per_call
        self.amt_in_raw = amt_in_raw
        self.gross_raw = gross_raw
        self.direction = direction
        self.eth_price = eth_price

    def get_block_by_number(self, b_num: int):
        self.lane_cu_consumed += self.cu_per_block
        return {
            "hash": f"0xblock_{b_num:016x}".ljust(66, "0"),
            "baseFeePerGas": "0x10",  # 16 wei
            "timestamp": hex(1790195400 + (b_num % 1000) * 12),
        }

    def call_raw(self, method: str, params: Any):
        self.lane_cu_consumed += self.cu_per_call
        call_obj = params[0] if params else {}
        calldata = call_obj.get("data", "")

        # Slot0 call for WETH/USDG price check
        if calldata == "0x3850c7bd":
            return {"ok": False}  # triggers fallback to price_cache or 2750.0

        # Storage slot probing call (balanceOf)
        if calldata.startswith("0x70a08231"):
            # Return balance 1234567890 (hex: 0x499602d2) for slot 0
            return {"ok": True, "result": "0x" + hex(1234567890)[2:].zfill(64)}

        # Simulation call (starts with 0xe26a7aa8)
        if calldata.startswith("0xe26a7aa8"):
            # Tuple: success (0:32), intermediate (32:64), final_out (64:96), gross_profit (96:128), err_off (128:160)
            tuple_bytes = (
                (1).to_bytes(32, "big")
                + (100 * 10**18).to_bytes(32, "big")
                + (110 * 10**6).to_bytes(32, "big")
                + self.gross_raw.to_bytes(32, "big", signed=True)
                + (160).to_bytes(32, "big")
            )
            raw_ret = "0x" + (32).to_bytes(32, "big").hex() + tuple_bytes.hex()
            return {"ok": True, "result": raw_ret}

        # Universal Quoter return
        model_a = 1  # V3_EXACT
        model_b = 1  # V3_EXACT
        leg1_out = 100 * 10**18
        leg2_out = 110 * 10**6
        raw_ret = (
            "0x"
            + hex(self.amt_in_raw)[2:].zfill(64)
            + hex(self.direction)[2:].zfill(64)
            + hex(leg1_out)[2:].zfill(64)
            + hex(leg2_out)[2:].zfill(64)
            + hex(self.gross_raw)[2:].zfill(64)
            + hex(model_a)[2:].zfill(64)
            + hex(model_b)[2:].zfill(64)
        )
        return {"ok": True, "result": raw_ret}


def test_weth_pricing_and_dollar_conversion_hand_calc():
    """
    R14-STOCKQT Requirement 1 & 4:
    WETH Pricing and Dollar Conversion with Hand-Calculated Example.

    Hand Calculation Specification:
    - Given eth_price = 2500.0 USDG / WETH.
    - Base fee = 16 wei (0x10), MEDIAN_GAS_USED = 120,000 gas.
      gas_cost_usdg = (120,000 * 16 / 1e18) * 2500.0
                    = (1,920,000 / 1e18) * 2500.0
                    = 1.92e-12 * 2500.0
                    = 0.0000048 USDG
      round(gas_cost_usdg, 6) = 0.000005 USDG.
    - Quoter returns:
      amt_in_raw = 400,000,000,000,000,000 wei (0.4 WETH).
      gross_raw  = 8,000,000,000,000,000 wei (0.008 WETH).
    - Dollar conversion for optimal size:
      optimal_size_usdg = round((0.4 WETH) * 2500.0, 2) = 1000.0 USDG.
    - Dollar conversion for gross profit:
      gross_profit_usdg = (0.008 WETH) * 2500.0 = 20.0 USDG.
    - Net profit in USDG:
      net_profit_usdg = gross_profit_usdg - gas_cost_usdg
                      = 20.0 - 0.0000048 = 19.9999952 USDG
      round(net_profit_usdg, 6) = 19.999995 USDG.
    """
    eth_price = 2500.0
    amt_in_weth_wei = int(0.4 * 10**18)   # 400,000,000,000,000,000 wei
    gross_weth_wei = int(0.008 * 10**18)  # 8,000,000,000,000,000 wei

    client = MockQuoterClient(
        amt_in_raw=amt_in_weth_wei,
        gross_raw=gross_weth_wei,
        eth_price=eth_price,
    )

    tok_weth = CANONICAL_WETH.lower()
    tok_stock = "0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a".lower()  # PLTR

    candidates = [
        {
            "episode_id": "ep-weth-test-01",
            "open_block": 90001,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [tok_weth, tok_stock],
            "peak_excess_bps": 200.0,
            "market_session": "REGULAR",
        }
    ]

    price_cache: Dict[str, float] = {}
    block_hash_cache: Dict[int, Any] = {
        90001: ("0x" + "a" * 64, 16, 1790195400)
    }
    price_cache["0x" + "a" * 64] = eth_price

    hourly_quoted, hourly_positive, unquoted, summary = quote_candidate_episodes(
        candidates=candidates,
        client=client,
        cu_limit=10000,
        block_hash_cache=block_hash_cache,
        price_cache=price_cache,
        quoter_state_override={},
        exec_bytecode="0x60006000",
        quote_tokens=[CANONICAL_USDG, CANONICAL_USDC, CANONICAL_WETH],
    )

    assert len(hourly_quoted) == 1
    rec = hourly_quoted[0]

    # Verify token and quote type
    assert rec["tok_quote"] == tok_weth
    assert rec["tok_base"] == tok_stock
    assert rec["quote_type"] == "WETH"

    # Hand calculation assertions
    expected_optimal_size = 1000.0
    expected_gross = 20.0
    expected_gas_cost = round((MEDIAN_GAS_USED * 16 / 1e18) * eth_price, 6)
    expected_net = round(expected_gross - ((MEDIAN_GAS_USED * 16 / 1e18) * eth_price), 6)

    assert rec["optimal_size_usdg"] == expected_optimal_size
    assert rec["gross_profit_usdg"] == expected_gross
    assert rec["gas_cost_usdg"] == expected_gas_cost
    assert rec["net_profit_usdg"] == expected_net
    assert rec["is_net_positive"] is True

    # Simulation assertions
    assert len(hourly_positive) == 1
    assert rec["sim_success"] is True
    assert rec["sim_gross_profit_usdg"] == expected_gross
    assert rec["sim_net_profit_usdg"] == expected_net


def test_default_quote_tokens_regression_preserves_usdg_only():
    """
    R14-STOCKQT Requirement 2 & 4:
    When quote_tokens parameter is omitted (quote_tokens=None),
    the behavior MUST remain 100% backward compatible with online hourly radar:
    only USDG candidates are quoted, and non-USDG candidates are unquoted.
    """
    client = MockQuoterClient()
    tok_usdg = CANONICAL_USDG.lower()
    tok_weth = CANONICAL_WETH.lower()
    tok_usdc = CANONICAL_USDC.lower()
    tok_stock = "0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a".lower()

    candidates = [
        # Candidate 1: USDG pair -> should be quoted
        {
            "episode_id": "ep-usdg",
            "open_block": 91001,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [tok_usdg, tok_stock],
            "peak_excess_bps": 500.0,
            "market_session": "REGULAR",
        },
        # Candidate 2: WETH pair -> should be skipped under default (quote_tokens=None)
        {
            "episode_id": "ep-weth",
            "open_block": 91002,
            "pool_a": "0x3333333333333333333333333333333333333333",
            "pool_b": "0x4444444444444444444444444444444444444444",
            "tokens": [tok_weth, tok_stock],
            "peak_excess_bps": 1200.0,
            "market_session": "REGULAR",
        },
        # Candidate 3: USDC pair -> should be skipped under default (quote_tokens=None)
        {
            "episode_id": "ep-usdc",
            "open_block": 91003,
            "pool_a": "0x5555555555555555555555555555555555555555",
            "pool_b": "0x6666666666666666666666666666666666666666",
            "tokens": [tok_usdc, tok_stock],
            "peak_excess_bps": 300.0,
            "market_session": "REGULAR",
        },
    ]

    block_hash_cache: Dict[int, Any] = {
        91001: ("0x" + "1" * 64, 16, 1790195400),
        91002: ("0x" + "2" * 64, 16, 1790195412),
        91003: ("0x" + "3" * 64, 16, 1790195424),
    }
    price_cache: Dict[str, float] = {
        "0x" + "1" * 64: 2500.0,
        "0x" + "2" * 64: 2500.0,
        "0x" + "3" * 64: 2500.0,
    }

    # Call with quote_tokens=None (the default)
    hourly_quoted, hourly_positive, unquoted, summary = quote_candidate_episodes(
        candidates=candidates,
        client=client,
        cu_limit=10000,
        block_hash_cache=block_hash_cache,
        price_cache=price_cache,
        quoter_state_override={},
    )

    # Only ep-usdg was quoted
    assert len(hourly_quoted) == 1
    assert hourly_quoted[0]["episode_id"] == "ep-usdg"
    assert hourly_quoted[0]["quote_type"] == "USDG"

    # Remaining 2 candidates (WETH and USDC) are unquoted
    assert len(unquoted) == 2
    unquoted_ids = [e["episode_id"] for e in unquoted]
    assert "ep-weth" in unquoted_ids
    assert "ep-usdc" in unquoted_ids

    # Unquoted summary reflects the skipped non-USDG tokens
    assert summary["skipped_unsupported_quote_token_count"] == 2
    assert summary["cu_truncated_count"] == 0


def test_unsupported_quote_tokens_counting_and_top10():
    """
    R14-STOCKQT Requirement 1 & 4:
    Non-supported quote tokens (e.g. 0x3ba5... WORM, 0x76cf... hOHM) are counted under
    UNSUPPORTED_QUOTE_TOKEN, and top 10 addresses with episode counts are tracked.
    """
    client = MockQuoterClient()
    tok_stock = "0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a".lower()  # PLTR

    worm_addr = "0x3ba500f1ababbcf0f0247d06d1c56fd7e6c4c09d".lower()   # WORM
    hohm_addr = "0x76cf788606f3d968b93b8a243d0e185c974ee407".lower()   # hOHM
    rvh_addr = "0x96765066f6a040a21eb027167d2315b707c82633".lower()    # RVH

    candidates: List[Dict[str, Any]] = []
    # 4 WORM episodes
    for i in range(4):
        candidates.append({
            "episode_id": f"ep-worm-{i}",
            "open_block": 92000 + i,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [worm_addr, tok_stock],
            "peak_excess_bps": 150.0 + i,
            "market_session": "REGULAR",
        })
    # 3 hOHM episodes
    for i in range(3):
        candidates.append({
            "episode_id": f"ep-hohm-{i}",
            "open_block": 92100 + i,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [hohm_addr, tok_stock],
            "peak_excess_bps": 80.0 + i,
            "market_session": "REGULAR",
        })
    # 2 RVH episodes
    for i in range(2):
        candidates.append({
            "episode_id": f"ep-rvh-{i}",
            "open_block": 92200 + i,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [rvh_addr, tok_stock],
            "peak_excess_bps": 60.0 + i,
            "market_session": "REGULAR",
        })

    # Quote with [USDG, USDC, WETH]
    hourly_quoted, hourly_positive, unquoted, summary = quote_candidate_episodes(
        candidates=candidates,
        client=client,
        cu_limit=10000,
        block_hash_cache={},
        price_cache={},
        quoter_state_override={},
        quote_tokens=[CANONICAL_USDG, CANONICAL_USDC, CANONICAL_WETH],
    )

    assert len(hourly_quoted) == 0
    assert len(unquoted) == 9
    assert summary["skipped_unsupported_quote_token_count"] == 9
    assert summary["cu_truncated_count"] == 0

    top10 = summary["unsupported_quote_tokens_top10"]
    assert len(top10) == 3
    assert top10[0]["address"] == worm_addr
    assert top10[0]["episode_count"] == 4
    assert top10[1]["address"] == hohm_addr
    assert top10[1]["episode_count"] == 3
    assert top10[2]["address"] == rvh_addr
    assert top10[2]["episode_count"] == 2


def test_unquoted_summary_split_cu_truncated_vs_unsupported_quote_token():
    """
    R14-STOCKQT Requirement 3 & 4:
    Fixes Round 2 mixing bug:
    cu_truncated and skipped_unsupported_quote_token MUST have separate counts
    and separate max_peak_excess_bps.
    A non-supported token with 1,147.32 bps must NOT taint the cu_truncated max excess!
    """
    client = MockQuoterClient(cu_per_block=15, cu_per_call=25)
    tok_usdg = CANONICAL_USDG.lower()
    tok_worm = "0x3ba500f1ababbcf0f0247d06d1c56fd7e6c4c09d".lower()
    tok_stock = "0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a".lower()

    candidates = [
        # Candidate 0: Unsupported quote token (WORM/PLTR) with huge excess = 1147.32 bps
        {
            "episode_id": "ep-unsupported-huge",
            "open_block": 93000,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [tok_worm, tok_stock],
            "peak_excess_bps": 1147.32,
            "market_session": "REGULAR",
        },
        # Candidate 1: USDG candidate 1, excess = 500.0 bps (will be quoted)
        {
            "episode_id": "ep-usdg-1",
            "open_block": 93001,
            "pool_a": "0x3333333333333333333333333333333333333333",
            "pool_b": "0x4444444444444444444444444444444444444444",
            "tokens": [tok_usdg, tok_stock],
            "peak_excess_bps": 500.0,
            "market_session": "REGULAR",
        },
        # Candidate 2: USDG candidate 2, excess = 300.0 bps (truncated by CU limit)
        {
            "episode_id": "ep-usdg-2",
            "open_block": 93002,
            "pool_a": "0x5555555555555555555555555555555555555555",
            "pool_b": "0x6666666666666666666666666666666666666666",
            "tokens": [tok_usdg, tok_stock],
            "peak_excess_bps": 300.0,
            "market_session": "REGULAR",
        },
        # Candidate 3: USDG candidate 3, excess = 100.0 bps (truncated by CU limit)
        {
            "episode_id": "ep-usdg-3",
            "open_block": 93003,
            "pool_a": "0x7777777777777777777777777777777777777777",
            "pool_b": "0x8888888888888888888888888888888888888888",
            "tokens": [tok_usdg, tok_stock],
            "peak_excess_bps": 100.0,
            "market_session": "REGULAR",
        },
    ]

    block_hash_cache: Dict[int, Any] = {
        93000: ("0x" + "0" * 64, 16, 1790195400),
        93001: ("0x" + "1" * 64, 16, 1790195412),
        93002: ("0x" + "2" * 64, 16, 1790195424),
        93003: ("0x" + "3" * 64, 16, 1790195436),
    }
    price_cache: Dict[str, float] = {
        "0x" + "0" * 64: 2500.0,
        "0x" + "1" * 64: 2500.0,
        "0x" + "2" * 64: 2500.0,
        "0x" + "3" * 64: 2500.0,
    }

    # Set cu_limit=100: ep-unsupported takes 0 CU (skipped), ep-usdg-1 consumes ~90 CU,
    # then 90 + 60 = 150 > 100 CU limit -> ep-usdg-2 and ep-usdg-3 are CU-truncated!
    hourly_quoted, hourly_positive, unquoted, summary = quote_candidate_episodes(
        candidates=candidates,
        client=client,
        cu_limit=100,
        block_hash_cache=block_hash_cache,
        price_cache=price_cache,
        quoter_state_override={},
        quote_tokens=[CANONICAL_USDG, CANONICAL_USDC, CANONICAL_WETH],
    )

    # 1. Exactly candidate ep-usdg-1 is quoted
    assert len(hourly_quoted) == 1
    assert hourly_quoted[0]["episode_id"] == "ep-usdg-1"

    # 2. Total unquoted = 3 (1 unsupported + 2 cu_truncated)
    assert len(unquoted) == 3
    assert summary["unquoted_count"] == 3

    # 3. Separated CU truncation metrics:
    assert summary["cu_truncated_count"] == 2
    assert summary["cu_truncated"]["count"] == 2
    # CU truncated max excess MUST be 300.0, NOT 1147.32!
    assert summary["cu_truncated_max_peak_excess_bps"] == 300.0
    assert summary["cu_truncated"]["max_peak_excess_bps"] == 300.0

    # 4. Separated Unsupported Quote Token metrics:
    assert summary["skipped_unsupported_quote_token_count"] == 1
    assert summary["skipped_unsupported_quote_token"]["count"] == 1
    assert summary["skipped_unsupported_quote_token_max_peak_excess_bps"] == 1147.32
    assert summary["skipped_unsupported_quote_token"]["max_peak_excess_bps"] == 1147.32

    # 5. Core invariant: cu_truncated_max_peak_excess_bps <= quoted minimum excess
    min_quoted = min(e["peak_excess_bps"] for e in hourly_quoted)
    assert summary["cu_truncated_max_peak_excess_bps"] <= min_quoted  # 300.0 <= 500.0


def test_quote_priority_usdg_over_usdc_over_weth():
    """
    R14-STOCKQT Requirement 1:
    Enforces tok_quote priority: USDG > USDC > WETH.
    Addresses are dynamically resolved from config/contracts.toml.
    """
    canonical_tokens = load_canonical_quote_tokens()
    assert "USDG" in canonical_tokens
    assert "USDC" in canonical_tokens
    assert "WETH" in canonical_tokens

    usdg = canonical_tokens["USDG"]
    usdc = canonical_tokens["USDC"]
    weth = canonical_tokens["WETH"]

    client = MockQuoterClient()
    block_hash_cache = {94001: ("0x" + "1" * 64, 16, 1790195400)}
    price_cache = {"0x" + "1" * 64: 2500.0}

    # Case 1: Pair contains both USDG and WETH -> tok_quote MUST be USDG
    cand1 = [{
        "episode_id": "ep-usdg-weth",
        "open_block": 94001,
        "pool_a": "0x1111111111111111111111111111111111111111",
        "pool_b": "0x2222222222222222222222222222222222222222",
        "tokens": [weth, usdg],
        "peak_excess_bps": 100.0,
        "market_session": "REGULAR",
    }]
    res1, _, _, _ = quote_candidate_episodes(
        candidates=cand1,
        client=client,
        cu_limit=10000,
        block_hash_cache=dict(block_hash_cache),
        price_cache=dict(price_cache),
        quoter_state_override={},
        quote_tokens=[weth, usdc, usdg],  # pass in reverse order to ensure priority sorting works
    )
    assert res1[0]["tok_quote"] == usdg
    assert res1[0]["quote_type"] == "USDG"

    # Case 2: Pair contains both USDC and WETH -> tok_quote MUST be USDC
    cand2 = [{
        "episode_id": "ep-usdc-weth",
        "open_block": 94001,
        "pool_a": "0x1111111111111111111111111111111111111111",
        "pool_b": "0x2222222222222222222222222222222222222222",
        "tokens": [weth, usdc],
        "peak_excess_bps": 100.0,
        "market_session": "REGULAR",
    }]
    res2, _, _, _ = quote_candidate_episodes(
        candidates=cand2,
        client=client,
        cu_limit=10000,
        block_hash_cache=dict(block_hash_cache),
        price_cache=dict(price_cache),
        quoter_state_override={},
        quote_tokens=[weth, usdc, usdg],
    )
    assert res2[0]["tok_quote"] == usdc
    assert res2[0]["quote_type"] == "USDC"
