#!/usr/bin/env python3
"""tests/test_lc_launch_scan.py - Unit tests for lc_launch_scan.py.

Covers:
1. Topic encoding/padding and unpadding.
2. Binding check: matching factory and tokens (BOUND_ONCHAIN) vs mismatch/revert (UNBOUND).
3. sqrtPriceX96 to price conversion and V2 reserves to price conversion.
4. Longest contiguous duration with gap enforcement (does not bridge gaps > max_gap_s).
5. Cross-pool arbitrage tx identification (>= 2 pools in same tx).
"""
import pytest
from tools.lc_launch_scan import (
    pad32,
    unpad32,
    sqrt_price_x96_to_price,
    v2_reserves_to_price,
    compute_max_contiguous_duration,
    identify_arbitrage_txs,
    verify_pool_binding,
)


def test_topic_padding_and_unpadding():
    addr = "0xd95B44124e475743a7589e68F3D74008A5536D44"
    padded = pad32(addr)
    assert len(padded) == 66
    assert padded.startswith("0x000000000000000000000000")
    assert padded.lower().endswith("d95b44124e475743a7589e68f3d74008a5536d44")
    unpadded = unpad32(padded)
    assert unpadded.lower() == addr.lower()


def test_verify_pool_binding_success():
    emitter = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"
    t0 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    t1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    pool = "0xbad5559f6b39a341cbf62d7dd7ffec6f9e242599"

    def mock_rpc(target, data):
        if data == "0xc45a0155":  # factory()
            return "0x" + "0" * 24 + emitter[2:]
        elif data == "0x0dfe1681":  # token0()
            return "0x" + "0" * 24 + t0[2:]
        elif data == "0xd21220a7":  # token1()
            return "0x" + "0" * 24 + t1[2:]
        raise ValueError("Unknown selector")

    res = verify_pool_binding(pool, emitter, t0, t1, mock_rpc)
    assert res == "BOUND_ONCHAIN"


def test_verify_pool_binding_failure():
    emitter = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"
    wrong_emitter = "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
    t0 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    t1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    pool = "0xbad5559f6b39a341cbf62d7dd7ffec6f9e242599"

    # 1. Factory mismatch
    def mock_rpc_mismatch(target, data):
        if data == "0xc45a0155":
            return "0x" + "0" * 24 + wrong_emitter[2:]
        elif data == "0x0dfe1681":
            return "0x" + "0" * 24 + t0[2:]
        elif data == "0xd21220a7":
            return "0x" + "0" * 24 + t1[2:]
        return None

    assert verify_pool_binding(pool, emitter, t0, t1, mock_rpc_mismatch) == "UNBOUND"

    # 2. Token mismatch
    def mock_rpc_token_mismatch(target, data):
        if data == "0xc45a0155":
            return "0x" + "0" * 24 + emitter[2:]
        elif data == "0x0dfe1681":
            return "0x" + "0" * 24 + wrong_emitter[2:]
        elif data == "0xd21220a7":
            return "0x" + "0" * 24 + t1[2:]
        return None

    assert verify_pool_binding(pool, emitter, t0, t1, mock_rpc_token_mismatch) == "UNBOUND"

    # 3. RPC revert / error
    def mock_rpc_revert(target, data):
        raise RuntimeError("execution reverted")

    assert verify_pool_binding(pool, emitter, t0, t1, mock_rpc_revert) == "UNBOUND"


def test_sqrt_price_x96_to_price():
    # If 1 token0 = 1 token1, and both have same decimals: sqrtPriceX96 = 2^96
    p_1_to_1 = sqrt_price_x96_to_price(2 ** 96, 18, 18)
    assert pytest.approx(p_1_to_1, rel=1e-5) == 1.0

    # Token0 has 18 decimals, Token1 has 6 decimals (e.g. Stock Token (18) vs USDG (6))
    # If price is 250.0 USDG per Stock Token:
    # raw_price = 250.0 / 10^(18-6) = 250 * 10^-12
    # sqrt_ratio = sqrt(250 * 10^-12)
    # sqrtPriceX96 = sqrt_ratio * 2^96
    expected_price = 250.0
    raw_ratio_sq = 250.0 / (10 ** 12)
    sqrt_ratio = raw_ratio_sq ** 0.5
    sqrt_x96 = int(sqrt_ratio * (2 ** 96))
    calc_price = sqrt_price_x96_to_price(sqrt_x96, 18, 6)
    assert pytest.approx(calc_price, rel=1e-5) == expected_price


def test_v2_reserves_to_price():
    # Reserve0 = 100 * 10^18, Reserve1 = 25,000 * 10^6
    # Price = (25000) / (100) = 250.0
    r0 = 100 * 10 ** 18
    r1 = 25000 * 10 ** 6
    p = v2_reserves_to_price(r0, r1, 18, 6)
    assert pytest.approx(p, rel=1e-5) == 250.0


def test_longest_contiguous_duration_no_bridging_gaps():
    # Timestamps:
    # 0 -> 100 (dt=100s <= 300s): spread = 0.0150 (> 0.0100) -> contiguous = 100
    # 100 -> 200 (dt=100s <= 300s): spread = 0.0120 (> 0.0100) -> contiguous = 200
    # 200 -> 800 (dt=600s > 300s GAP!): spread = 0.0150 (> 0.0100) -> broken! current resets to 0!
    # 800 -> 1000 (dt=200s <= 300s): spread = 0.0150 (> 0.0100) -> contiguous = 200
    # 1000 -> 1100 (dt=100s <= 300s): spread = 0.0050 (<= 0.0100) -> contiguous resets to 0
    timestamps = [0, 100, 200, 800, 1000, 1100]
    spreads = [0.0150, 0.0120, 0.0150, 0.0150, 0.0050, 0.0020]

    # For threshold 0.0100 (100 bps)
    max_c, total_c = compute_max_contiguous_duration(timestamps, spreads, threshold=0.0100, max_gap_s=300)
    assert max_c == 200
    assert total_c == 400  # 100 + 100 + 200 = 400 cumulative, but 600s gap was not counted/bridged!

    # If gap was not present (dt <= 300s):
    timestamps_no_gap = [0, 100, 200, 300, 400]
    spreads_no_gap = [0.0150, 0.0120, 0.0150, 0.0150, 0.0150]
    max_c_ng, total_c_ng = compute_max_contiguous_duration(timestamps_no_gap, spreads_no_gap, threshold=0.0100, max_gap_s=300)
    assert max_c_ng == 400
    assert total_c_ng == 400


def test_identify_arbitrage_txs():
    logs = [
        {"transactionHash": "0xtx1", "address": "0xpoolA", "from": "0xuser1", "to": "0xrouter"},
        {"transactionHash": "0xtx1", "address": "0xpoolB", "from": "0xuser1", "to": "0xrouter"},
        {"transactionHash": "0xtx2", "address": "0xpoolA", "from": "0xuser2", "to": "0xrouter"},
        {"transactionHash": "0xtx3", "address": "0xpoolB", "from": "0xuser3", "to": "0xrouter"},
    ]
    arbs = identify_arbitrage_txs(logs)
    assert len(arbs) == 1
    assert arbs[0]["transactionHash"] == "0xtx1"
    assert arbs[0]["from"] == "0xuser1"
    assert arbs[0]["pool_count"] == 2
    assert set(arbs[0]["pools"]) == {"0xpoola", "0xpoolb"}
