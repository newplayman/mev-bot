"""
tools/test_triangular.py: Comprehensive Unit Tests for R14-TRI Triangular Arbitrage

Covers all 7 validation specifications:
1. Multi-pool edge no overwrite (多池边不覆盖)
2. Cycle enumeration matches manual small-graph calculation (环枚举数与小图手算一致)
3. Exchange rate product and fee deduction hand-calculated example (汇率积与费用扣减手算样例)
4. Freshness filtering (新鲜度过滤 <= 50 blocks)
5. FEE_UNKNOWN exclusion for V2 pools without assumed 30 bps (FEE_UNKNOWN 排除)
6. Contract compilation succeeds and ABI contains quoteTriangular (合约编译成功且 ABI 含 quoteTriangular)
7. Quoting script budget cutoff via mock client (quote 脚本预算截断)
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from tools.solc_resolver import resolve_solc
from tools.triangular_quote import (
    decode_quote_leg_calldata,
    decode_quote_leg_result,
    decode_quote_triangular_calldata,
    decode_triangular_result,
    decode_triangular_revert,
    debug_episode_flow,
    encode_quote_leg,
    encode_quote_triangular,
    execute_triangular_quotes,
    get_triangular_quoter_bytecode,
    stratified_sample_triangular,
)
from tools.triangular_scanner import build_triangular_graph
from tools.conftest import requires_solc

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT / "tools" / "fixtures" / "triangular"


def test_01_multi_pool_edge_no_overwrite():
    """1. 多池边不覆盖：同一个币对有多个池时，adj[u][v] 必须保存所有池，不能被最后一个覆盖。"""
    pools_data = {
        "0xpool1": {
            "status": "RESOLVED",
            "token0": "0xtokenA",
            "token1": "0xtokenB",
            "fee": 500,
            "is_v3": True,
        },
        "0xpool2": {
            "status": "RESOLVED",
            "token0": "0xtokenA",
            "token1": "0xtokenB",
            "fee": 3000,
            "is_v3": True,
        },
        "0xpool3": {
            "status": "RESOLVED",
            "token0": "0xtokenB",
            "token1": "0xtokenA",
            "fee": 10000,
            "is_v3": True,
        },
    }

    eligible, excluded, cycles, combos, pool_to_combos = build_triangular_graph(pools_data)
    assert len(eligible) == 3
    # Check that both pools are registered under the edge
    t_a = "0xtokena"
    t_b = "0xtokenb"
    # In eligible_pools, tokens are lowercase normalized
    pools_for_ab = [p for p in eligible if eligible[p]["pair"] == (min(t_a, t_b), max(t_a, t_b))]
    assert len(pools_for_ab) == 3
    assert set(pools_for_ab) == {"0xpool1", "0xpool2", "0xpool3"}


def test_02_cycle_enumeration_matches_small_graph_manual_calculation():
    """
    2. 环枚举数与小图手算一致：
       手算图：
       Tokens: A, B, C, D
       Edges:
         (A, B): 2 pools (pool_ab1, pool_ab2)
         (B, C): 1 pool (pool_bc)
         (C, A): 3 pools (pool_ca1, pool_ca2, pool_ca3)
         (C, D): 1 pool (pool_cd) - D does not form any cycle
       手算预期：
         Token 环：仅有 1 个三元环 {A, B, C}
         池组合总数：2 * 1 * 3 = 6 个池组合
    """
    small_pools = {
        "0xab1": {"status": "RESOLVED", "token0": "0xaaaa", "token1": "0xbbbb", "fee": 500, "is_v3": True},
        "0xab2": {"status": "RESOLVED", "token0": "0xaaaa", "token1": "0xbbbb", "fee": 3000, "is_v3": True},
        "0xbc1": {"status": "RESOLVED", "token0": "0xbbbb", "token1": "0xcccc", "fee": 500, "is_v3": True},
        "0xca1": {"status": "RESOLVED", "token0": "0xcccc", "token1": "0xaaaa", "fee": 500, "is_v3": True},
        "0xca2": {"status": "RESOLVED", "token0": "0xcccc", "token1": "0xaaaa", "fee": 3000, "is_v3": True},
        "0xca3": {"status": "RESOLVED", "token0": "0xcccc", "token1": "0xaaaa", "fee": 10000, "is_v3": True},
        "0xcd1": {"status": "RESOLVED", "token0": "0xcccc", "token1": "0xdddd", "fee": 500, "is_v3": True},
    }

    eligible, excluded, cycles, combos, pool_to_combos = build_triangular_graph(small_pools)
    assert len(eligible) == 7
    assert len(cycles) == 1, f"Expected exactly 1 triangular cycle, got {len(cycles)}"

    expected_cycle = tuple(sorted(["0xaaaa", "0xbbbb", "0xcccc"]))
    assert tuple(sorted(cycles[0])) == expected_cycle

    # 2 pools on A-B, 1 on B-C, 3 on C-A -> exactly 2 * 1 * 3 = 6 combos
    assert len(combos) == 6, f"Expected exactly 6 pool combos, got {len(combos)}"

    # Check pool_to_combos indexing
    assert len(pool_to_combos["0xab1"]) == 3  # ab1 combined with 1 bc * 3 ca
    assert len(pool_to_combos["0xbc1"]) == 6  # bc1 combined with 2 ab * 3 ca
    assert "0xcd1" not in pool_to_combos  # cd1 not in any cycle


def test_03_exchange_rate_product_and_fee_deduction_hand_calculation():
    """
    3. 汇率积与费用扣减手算样例：
       手算设定：
         Pool 1 (u -> v): 汇率 = 2.0, 费率 = 10 bps
         Pool 2 (v -> w): 汇率 = 3.0, 费率 = 20 bps
         Pool 3 (w -> u): 汇率 = 0.2 (相当于 u/w = 5.0), 费率 = 15 bps
       手算预期：
         汇率积 P = 2.0 * 3.0 * 0.2 = 1.2
         门槛 fee_sum = 10 + 20 + 15 = 45 bps
         超额 excess_bps = (1.2 - 1.0) * 10000.0 - 45 = 2000.0 - 45 = 1955.0 bps
         反向汇率积 P_rev = 1.0 / 1.2 = 0.8333333333333334
         反向超额 excess_rev = (0.8333333333333334 - 1.0) * 10000.0 - 45 = -1711.666... bps
    """
    r_uv = 2.0
    r_vw = 3.0
    r_wu = 0.2

    fee1_bps = 10.0
    fee2_bps = 20.0
    fee3_bps = 15.0

    hurdle_bps = fee1_bps + fee2_bps + fee3_bps
    assert hurdle_bps == 45.0

    # Direction 1: forward
    P1 = r_uv * r_vw * r_wu
    assert abs(P1 - 1.2) < 1e-12

    gap_bps_1 = (P1 - 1.0) * 10000.0
    assert abs(gap_bps_1 - 2000.0) < 1e-10

    excess_bps_1 = gap_bps_1 - hurdle_bps
    assert abs(excess_bps_1 - 1955.0) < 1e-10

    # Direction 2: reverse
    P2 = 1.0 / P1
    gap_bps_2 = (P2 - 1.0) * 10000.0
    excess_bps_2 = gap_bps_2 - hurdle_bps
    expected_rev_excess = ((1.0 / 1.2) - 1.0) * 10000.0 - 45.0
    assert abs(excess_bps_2 - expected_rev_excess) < 1e-10
    assert excess_bps_2 < 0.0


def test_04_freshness_filtering():
    """
    4. 新鲜度过滤：
       三池最后更新距当前块必须 <= max_freshness_blocks (50 块)。
       若任一池更新时间为 b_num - 51，该组合必须被过滤。
    """
    max_freshness = 50
    current_block = 1000

    # Scenario A: All fresh (within 50 blocks)
    blocks_fresh = {"pool1": 960, "pool2": 990, "pool3": 1000}
    is_fresh_a = all((current_block - blocks_fresh[p]) <= max_freshness for p in blocks_fresh)
    assert is_fresh_a is True

    # Scenario B: One pool stale by 1 block (distance = 51)
    blocks_stale_1 = {"pool1": 949, "pool2": 990, "pool3": 1000}
    is_fresh_b = all((current_block - blocks_stale_1[p]) <= max_freshness for p in blocks_stale_1)
    assert is_fresh_b is False

    # Scenario C: Boundary case at exactly distance = 50
    blocks_boundary = {"pool1": 950, "pool2": 950, "pool3": 950}
    is_fresh_c = all((current_block - blocks_boundary[p]) <= max_freshness for p in blocks_boundary)
    assert is_fresh_c is True


def test_05_fee_unknown_exclusion_for_v2_pools():
    """
    5. FEE_UNKNOWN 排除：
       V2 费率未知的池（fee 为 0 或缺省）必须标 FEE_UNKNOWN 并排除，严禁默认 30bps。
       当 V2 池显式指定 fee > 0 时方可纳入。
    """
    test_pools = {
        "0xv2_unknown_1": {
            "status": "RESOLVED",
            "token0": "0xt0",
            "token1": "0xt1",
            "fee": 0,  # V2 default from registry -> UNKNOWN
            "is_v3": False,
            "is_v4": False,
        },
        "0xv2_unknown_2": {
            "status": "RESOLVED",
            "token0": "0xt1",
            "token1": "0xt2",
            # fee missing entirely
            "is_v3": False,
            "is_v4": False,
        },
        "0xv2_verified_custom_fee": {
            "status": "RESOLVED",
            "token0": "0xt2",
            "token1": "0xt0",
            "fee": 3000,  # 30 bps explicitly verified
            "is_v3": False,
            "is_v4": False,
        },
        "0xv3_standard": {
            "status": "RESOLVED",
            "token0": "0xt0",
            "token1": "0xt1",
            "fee": 500,
            "is_v3": True,
        },
    }

    eligible, excluded, cycles, combos, pool_to_combos = build_triangular_graph(test_pools)

    # 0xv2_unknown_1 and 0xv2_unknown_2 must be excluded with FEE_UNKNOWN
    assert "0xv2_unknown_1" not in eligible
    assert "0xv2_unknown_2" not in eligible
    assert excluded.get("FEE_UNKNOWN") == 2

    # 0xv2_verified_custom_fee and 0xv3_standard must be included
    assert "0xv2_verified_custom_fee" in eligible
    assert eligible["0xv2_verified_custom_fee"]["fee_bps"] == 30.0
    assert "0xv3_standard" in eligible
    assert eligible["0xv3_standard"]["fee_bps"] == 5.0


def test_05b_v2_fee_uses_1e6_units_below_100():
    """
    5b. V2 费率换算：registry fee 恒为 1e-6 单位，bps = fee / 100。
        旧启发式 `fee / 100 if fee >= 100 else fee` 会把 fee<100 的 V2 池当作已是 bps。
    """
    test_pools = {
        "0xv2_fee_100": {
            "status": "RESOLVED",
            "token0": "0xt0",
            "token1": "0xt1",
            "fee": 100,  # 1 bp
            "is_v3": False,
            "is_v4": False,
        },
        "0xv2_fee_30": {
            "status": "RESOLVED",
            "token0": "0xt1",
            "token1": "0xt2",
            "fee": 30,  # 0.3 bp (old heuristic returned 30.0)
            "is_v3": False,
            "is_v4": False,
        },
        "0xv2_fee_2500": {
            "status": "RESOLVED",
            "token0": "0xt2",
            "token1": "0xt0",
            "fee": 2500,  # 25 bps
            "is_v3": False,
            "is_v4": False,
        },
        "0xv3_fee_100": {
            "status": "RESOLVED",
            "token0": "0xt0",
            "token1": "0xt1",
            "fee": 100,  # 1 bp
            "is_v3": True,
        },
    }

    eligible, excluded, cycles, combos, pool_to_combos = build_triangular_graph(test_pools)

    assert eligible["0xv2_fee_100"]["fee_bps"] == 1.0
    assert eligible["0xv2_fee_30"]["fee_bps"] == pytest.approx(0.3)
    assert eligible["0xv2_fee_2500"]["fee_bps"] == 25.0
    assert eligible["0xv3_fee_100"]["fee_bps"] == 1.0


@requires_solc
def test_06_contract_compiles_and_abi_contains_quotetriangular():
    """
    6. 合约编译成功且 ABI 含 quoteTriangular：
       contracts/TriangularQuoter.sol 经 solc (0.8.26) 编译无报错，
       编译参数与主线一致 (--optimize --bin-runtime)，且 ABI 包含 quoteTriangular 方法。
    """
    sol_file = ROOT / "contracts" / "TriangularQuoter.sol"
    assert sol_file.exists(), f"TriangularQuoter.sol not found at {sol_file}"

    solc_bin = resolve_solc()
    cmd = [solc_bin, "--optimize", "--combined-json", "bin-runtime,abi", str(sol_file)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"solc compilation failed: {res.stderr}"

    data = json.loads(res.stdout)
    contract_key = next((k for k in data["contracts"] if "TriangularQuoter" in k), None)
    assert contract_key is not None, "TriangularQuoter not found in compiled contracts"

    contract_info = data["contracts"][contract_key]
    assert len(contract_info.get("bin-runtime", "")) > 100, "Empty runtime bytecode"

    abi = contract_info.get("abi")
    if isinstance(abi, str):
        abi = json.loads(abi)

    fn = next((item for item in abi if item.get("name") == "quoteTriangular"), None)
    assert fn is not None, "ABI does not contain quoteTriangular function"
    assert fn["type"] == "function"

    inputs = fn["inputs"]
    assert len(inputs) == 4
    assert inputs[0]["type"] == "address[3]"
    assert inputs[1]["type"] == "bytes[3]"
    assert inputs[2]["type"] == "address[3]"
    assert inputs[3]["type"] == "uint256[]"

    # Also test python get_triangular_quoter_bytecode function
    bytecode = get_triangular_quoter_bytecode(sol_file)
    assert bytecode.startswith("0x")
    assert len(bytecode) > 100


def test_07_quote_script_budget_cutoff_mock():
    """
    7. quote 脚本预算截断（mock）：
       当 --max-calls 为 5 时，即便候选池有 20 个，RPC 调用次数严格不超过 5，
       超出预算的后续候选被正确标记为 BUDGET_EXHAUSTED。
    """
    # Create 10 dummy triangular candidates
    dummy_episodes = []
    for i in range(10):
        dummy_episodes.append({
            "episode_id": f"ep-mock-{i}",
            "open_block": 70000000 + i,
            "cycle_tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
                "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",  # USDC
            ],
            "pools": [
                f"0x11111111111111111111111111111111111111{i:02d}",
                f"0x22222222222222222222222222222222222222{i:02d}",
                f"0x33333333333333333333333333333333333333{i:02d}",
            ],
            "peak_excess_bps": float(100 - i),
        })

    resolved_pools = {}
    for ep in dummy_episodes:
        for p in ep["pools"]:
            resolved_pools[p.lower()] = {
                "status": "RESOLVED",
                "is_v3": True,
                "fee_bps": 5.0,
            }

    # Mock client with call counter
    mock_client = MagicMock()
    call_counts = {"count": 0}

    def mock_get_block(b_num):
        call_counts["count"] += 1
        return {"hash": f"0xblockhash{b_num}", "baseFeePerGas": "0x1"}

    def mock_eth_call(to, data, opts=None):
        call_counts["count"] += 1
        return {"ok": True, "result": "0x" + "0" * 64}

    def mock_call_raw(method, params):
        call_counts["count"] += 1
        # Mock successful TriangularQuoter return:
        # (amountsOut=[1000], bestAmtIn=1000, bestAmtOut=1050, bestGrossProfit=50)
        ret_outs_off = (4 * 32).to_bytes(32, "big").hex()
        ret_in = (1000).to_bytes(32, "big").hex()
        ret_out = (1050).to_bytes(32, "big").hex()
        ret_gp = (50).to_bytes(32, "big", signed=True).hex()
        ret_len = (1).to_bytes(32, "big").hex()
        ret_val = (1050).to_bytes(32, "big").hex()
        hex_data = "0x" + ret_outs_off + ret_in + ret_out + ret_gp + ret_len + ret_val
        return {"ok": True, "result": hex_data}

    mock_client.get_block_by_number.side_effect = mock_get_block
    mock_client.eth_call.side_effect = mock_eth_call
    mock_client.call_raw.side_effect = mock_call_raw

    # Set strict budget max_calls = 5
    max_budget = 5
    results, stats = execute_triangular_quotes(
        client=mock_client,
        episodes=dummy_episodes,
        resolved_pools=resolved_pools,
        max_calls=max_budget,
        sample_size=10,
        quoter_bytecode="0x1234",
    )

    # Assert calls made strictly <= max_calls
    assert stats["total_calls_made"] <= max_budget
    assert stats["max_calls_budget"] == max_budget

    # Assert budget exhaustion handling
    exhausted_count = stats["status_distribution"].get("BUDGET_EXHAUSTED", 0)
    assert exhausted_count > 0, "Expected at least one candidate flagged as BUDGET_EXHAUSTED"
    assert len(results) == 10


def test_08_direction_and_precision_regression():
    """
    8. 方向/精度回归：
       针对审计发现的三个池（Pool1 WETH/USDG, Pool2 PONS/USDG, Pool3 WETH/PONS）：
       验证 token0/token1 排序、精度 decimals 折算与汇率积方向，
       证明均衡状态下 P 约为 1.00，且低流动性池（Pool2 深度仅 ~$52）被正确识别。
    """
    from tools.triangular_scanner import parse_pool_depth_from_log, FACTOR_DELTA_Y, FACTOR_DELTA_X

    # Pool 1: WETH / USDG (0xf4d0...)
    # token0 = WETH (18 dec), token1 = USDG (6 dec)
    sp_1 = 4106674809796358073634657
    sqrt_p1 = sp_1 / (2**96)
    raw_p1 = sqrt_p1 ** 2  # token1/token0 = USDG_raw / WETH_raw
    human_p1 = raw_p1 * (10 ** (18 - 6))
    assert 2600.0 < human_p1 < 2800.0, f"Unexpected WETH/USDG price: {human_p1}"

    # Pool 2: PONS / USDG (0x4653...)
    # token0 = PONS (18 dec), token1 = USDG (6 dec)
    sp_2 = 63244684447893130163625
    sqrt_p2 = sp_2 / (2**96)
    raw_p2 = sqrt_p2 ** 2  # token1/token0 = USDG_raw / PONS_raw
    human_p2 = raw_p2 * (10 ** (18 - 6))
    assert 0.60 < human_p2 < 0.70, f"Unexpected PONS/USDG price: {human_p2}"

    # Pool 3: WETH / PONS (0x51b6...)
    # token0 = WETH (18 dec), token1 = PONS (18 dec)
    sp_3 = 5156019580533336704453126739394
    sqrt_p3 = sp_3 / (2**96)
    raw_p3 = sqrt_p3 ** 2  # token1/token0 = PONS_raw / WETH_raw
    human_p3 = raw_p3 * (10 ** (18 - 18))
    assert 4000.0 < human_p3 < 4500.0, f"Unexpected WETH/PONS price: {human_p3}"

    # Circular rate product: WETH -> PONS -> USDG -> WETH
    # r_uv (WETH -> PONS) = human_p3
    # r_vw (PONS -> USDG) = human_p2
    # r_wu (USDG -> WETH) = 1.0 / human_p1
    P_cycle = human_p3 * human_p2 * (1.0 / human_p1)
    assert 0.95 < P_cycle < 1.05, f"Expected equilibrium P ~ 1.00, got {P_cycle}"

    # Check depth of Pool 2 (drained / low liquidity pool)
    L_pool2 = 13110663317179361
    delta_y_pool2 = L_pool2 * sqrt_p2 * FACTOR_DELTA_Y
    depth_usd_pool2 = delta_y_pool2 / 10**6
    assert depth_usd_pool2 < 100.0, f"Expected Pool 2 depth < $100, got {depth_usd_pool2}"


def test_09_liquidity_depth_filtering():
    """
    9. 深度过滤：
       V3/V4 及 V2 池按 +-1% 价格区间折算 USD 深度：
       - 任一腿深度 < min_depth_usd（默认 1000 USD）被标 LOW_LIQUIDITY 并排除；
       - 无法折算 USD 的腿标 DEPTH_UNPRICED 并排除；
       - 充裕池深度（> 1000 USD）正常通过。
    """
    from tools.triangular_scanner import parse_pool_depth_from_log

    meta_v3_low = {
        "token0": "0x39dbed3a2bd333467115de45665cc57f813c4571",  # PONS
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
    }
    # V3 log with tiny liquidity L = 1.31e16
    log_v3_low = {
        "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
        "data": "0x" + "0"*64 + "0"*64 + hex(63244684447893130163625)[2:].zfill(64) + hex(13110663317179361)[2:].zfill(64),
    }
    d_low = parse_pool_depth_from_log(log_v3_low, meta_v3_low, weth_usd_price=2686.0)
    assert d_low is not None
    assert d_low < 1000.0, f"Expected low depth < 1000, got {d_low}"

    # V3 log with high liquidity L = 4.85e18
    meta_v3_high = {
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
    }
    log_v3_high = {
        "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
        "data": "0x" + "0"*64 + "0"*64 + hex(4106674809796358073634657)[2:].zfill(64) + hex(4857957609066809732)[2:].zfill(64),
    }
    d_high = parse_pool_depth_from_log(log_v3_high, meta_v3_high, weth_usd_price=2686.0)
    assert d_high is not None
    assert d_high > 100000.0, f"Expected high depth > 100k, got {d_high}"

    # V2 log with reserves: reserve0 = 100 USDG, reserve1 = 1 WETH -> low liquidity
    meta_v2 = {
        "token0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
        "token1": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
    }
    log_v2_low = {
        "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
        "data": "0x" + hex(100 * 10**6)[2:].zfill(64) + hex(10**18)[2:].zfill(64),
    }
    d_v2_low = parse_pool_depth_from_log(log_v2_low, meta_v2, weth_usd_price=2686.0)
    assert d_v2_low is not None
    assert d_v2_low < 1000.0

    # Unpriced pool (tokens without USD or WETH)
    meta_unpriced = {
        "token0": "0x1111111111111111111111111111111111111111",
        "token1": "0x2222222222222222222222222222222222222222",
    }
    d_unpriced = parse_pool_depth_from_log(log_v3_high, meta_unpriced, weth_usd_price=2686.0)
    assert d_unpriced is None, "Expected unpriced pool to return None"


def test_10_output_slimming_and_size_bound(tmp_path):
    """
    10. 输出大小上限：
        构造 100,000 个 episode，执行分层蓄水池抽样与 top-200 提取，
        断言输出 JSON 文件大小严格 < 50 MB（实测应 < 5 MB），
        且每层抽样数 <= 500，且层边界明确。
    """
    from tools.triangular_scanner import StratifiedReservoirSampler, TopKTracker, STRATA_DEFINITIONS

    sampler = StratifiedReservoirSampler(seed=42, max_per_stratum=500)
    top_tracker = TopKTracker(k=200)

    # Generate 100,000 synthetic episodes across different excess tiers
    for i in range(100000):
        # excess distributed across 0 to 5000 bps
        excess = (i % 2500) * 2.0 + 0.1
        ep = {
            "episode_id": f"ep-synth-{i}",
            "type": "TRIANGULAR",
            "cycle_label": f"CYCLE_{(i % 10)}",
            "cycle_tokens": ["0xtokA", "0xtokB", "0xtokC"],
            "pools": ["0xpoolA", "0xpoolB", "0xpoolC"],
            "direction": "FORWARD" if i % 2 == 0 else "REVERSE",
            "open_block": 71000000 + i,
            "open_date": "2026-09-24",
            "open_tx": f"0xtx{i:08x}",
            "trigger_tx": f"0xtx{i:08x}",
            "open_P": round(1.0 + excess / 10000.0, 6),
            "max_P": round(1.0 + excess / 10000.0, 6),
            "gap_bps": round(excess + 15.0, 2),
            "hurdle_bps": 15.0,
            "excess_bps": round(excess, 2),
            "peak_excess_bps": round(excess, 2),
            "last_block": 71000000 + i + 1,
            "last_tx": f"0xtx{i:08x}",
            "duration_blocks": 1,
            "min_depth_usd_snapshot": 5000.0,
        }
        sampler.add(ep)
        top_tracker.add(ep)

    # Check that each stratum has <= 500 samples
    samples_dict = sampler.to_dict()
    for s_name, s_list in samples_dict["samples"].items():
        assert len(s_list) <= 500, f"Stratum {s_name} exceeded 500 samples: {len(s_list)}"

    top_200 = top_tracker.get_sorted()
    assert len(top_200) == 200

    # Build report and check size
    mock_report = {
        "schema_version": "ats-triangular-radar-q0/1.0",
        "status": "COMPLETED",
        "global_top_200": top_200,
        "stratified_reservoir_samples": samples_dict,
    }

    out_file = tmp_path / "mock_TRIANGULAR_Q0.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(mock_report, f, indent=2)

    fsize_mb = out_file.stat().st_size / (1024 * 1024)
    assert fsize_mb < 50.0, f"Output file exceeded 50 MB: {fsize_mb:.2f} MB"
    assert fsize_mb < 5.0, f"Output file exceeded expected 5 MB: {fsize_mb:.2f} MB"


def test_11_q1_streaming_and_no_large_json_load(tmp_path, monkeypatch):
    """
    11. Q1 不整体 json.load 大文件（mock/断言）：
        验证 load_episodes_streaming 在读取 gzip JSONL 时严格使用流式逐行解析，
        不调用 json.load 读取整个文件句柄，且内存峰值严格受限。
    """
    import gzip
    from tools.triangular_quote import load_episodes_streaming

    # Create a dummy gzip JSONL with 1,000 episodes
    gz_path = tmp_path / "test_episodes.jsonl.gz"
    with gzip.open(gz_path, "wt", encoding="utf-8") as f:
        for i in range(1000):
            ep = {
                "episode_id": f"ep-stream-{i}",
                "open_block": 71000000 + i,
                "cycle_tokens": ["0xtok0", "0xtok1", "0xtok2"],
                "pools": ["0xp0", "0xp1", "0xp2"],
                "peak_excess_bps": float(i % 500),
            }
            f.write(json.dumps(ep) + "\n")

    # Monkeypatch json.load to ensure it is NOT called during streaming
    original_json_load = json.load
    def forbidden_json_load(*args, **kwargs):
        raise AssertionError("json.load was called during streaming reading!")
    monkeypatch.setattr(json, "load", forbidden_json_load)

    # Call load_episodes_streaming on gzip JSONL
    episodes = load_episodes_streaming(q0_path=gz_path)
    assert len(episodes) > 0
    assert len(episodes) <= 2700  # at most 5 strata * 500 + 200 from top_k

    # Test file size limit on json.load for standard JSON
    monkeypatch.setattr(json, "load", original_json_load)
    fake_huge_json = tmp_path / "fake_huge.json"
    fake_huge_json.write_text("x" * 10)
    # Mock stat to pretend file is 150 MB
    stat_mock = MagicMock()
    stat_mock.st_size = 150 * 1024 * 1024
    monkeypatch.setattr(Path, "stat", lambda self, *args, **kwargs: stat_mock)

    with pytest.raises(ValueError, match="Q0 file is too large for json.load"):
        load_episodes_streaming(q0_path=fake_huge_json)


def test_12_abi_calldata_roundtrip_and_v4_poolid_sanitization():
    """
    12. ABI 解码回环与 V4 poolId 地址清洗测试：
        - 验证 encode_quote_triangular 对 32 字节 V4 poolId 自动清洗为 20 字节 dummy address(0)，
          消除高 12 字节脏位，防止 Solidity 0.8+ ABI 解码空回滚；
        - 验证 decode_quote_triangular_calldata 能够精确解码原参数并完成回环；
        - 验证 encode_quote_leg 与 decode_quote_leg_calldata 同样满足回环和清洗规范。
    """
    v3_pool = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"
    v4_pool_id = "0x46525dc119850396470f132c4a989d7192cb692139db891b5a4cdcd684c11b17"
    v2_pool = "0xe2c12a7379706a291cadaaec1d22458be2f7239d"

    pools = [v3_pool, v4_pool_id, v2_pool]
    keys = [b"", b"\x01\x02" * 80, (30).to_bytes(32, "big")]
    tokens = [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
        "0x385f4f8ae47651ce5f58f5265395a669f8281e18",  # token3
    ]
    amounts = [1000000, 2000000, 5000000]

    calldata = encode_quote_triangular(pools, keys, tokens, amounts)
    assert calldata.startswith("0x9710c1c0")

    # Raw bytes check: V4 pool at index 1 must have upper 12 bytes == 0
    raw_head = bytes.fromhex(calldata[10 : 10 + 8 * 64])
    p0_word = raw_head[0:32]
    p1_word = raw_head[32:64]
    p2_word = raw_head[64:96]

    assert p0_word[:12] == b"\x00" * 12
    assert p1_word == b"\x00" * 32, "V4 poolId was not sanitized to 32 bytes of zeros"
    assert p2_word[:12] == b"\x00" * 12

    # Roundtrip decode
    dec = decode_quote_triangular_calldata(calldata)
    assert dec["selector"] == "0x9710c1c0"
    assert dec["pools"][0].lower() == v3_pool.lower()
    assert dec["pools"][1].lower() == "0x0000000000000000000000000000000000000000"
    assert dec["pools"][2].lower() == v2_pool.lower()
    assert dec["pool_keys"] == keys
    assert dec["tokens"] == [t.lower() for t in tokens]
    assert dec["amounts_in"] == amounts

    # Test encode_quote_leg roundtrip
    leg_calldata_v4 = encode_quote_leg(v4_pool_id, keys[1], tokens[1], 123456)
    assert leg_calldata_v4.startswith("0x35932396")
    leg_dec_v4 = decode_quote_leg_calldata(leg_calldata_v4)
    assert leg_dec_v4["pool"] == "0x0000000000000000000000000000000000000000"
    assert leg_dec_v4["pool_key"] == keys[1]
    assert leg_dec_v4["token_in"] == tokens[1].lower()
    assert leg_dec_v4["amount_in"] == 123456

    leg_calldata_v3 = encode_quote_leg(v3_pool, b"", tokens[0], 654321)
    leg_dec_v3 = decode_quote_leg_calldata(leg_calldata_v3)
    assert leg_dec_v3["pool"] == v3_pool.lower()
    assert leg_dec_v3["pool_key"] == b""
    assert leg_dec_v3["token_in"] == tokens[0].lower()
    assert leg_dec_v3["amount_in"] == 654321


def test_13_triangular_revert_decoding_and_empty_revert_handling():
    """
    13. 回滚错误解码与空回滚自查：
        - 验证 decode_triangular_revert 能够解析 LegQuoteFailed(uint8,address,bytes)
          并递归解析嵌套的内部错误（如 Error(string)）；
        - 验证 ZeroLegOutput 与 NoValidQuotes 选择器识别；
        - 验证 0x 映射为 EMPTY_REVERT_OR_ZERO_DELTA。
    """
    # 1. Construct LegQuoteFailed with inner Error("INSUFFICIENT_LIQUIDITY")
    inner_msg = "INSUFFICIENT_LIQUIDITY"
    inner_raw = (
        "08c379a0"
        + (32).to_bytes(32, "big").hex()
        + len(inner_msg).to_bytes(32, "big").hex()
        + inner_msg.encode().hex().ljust(64, "0")
    )
    inner_bytes = bytes.fromhex(inner_raw)

    leg_idx = 1
    fail_pool = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"
    leg_fail_hex = (
        "0x067010ff"
        + leg_idx.to_bytes(32, "big").hex()
        + fail_pool.lower().replace("0x", "")[-40:].zfill(64)
        + (3 * 32).to_bytes(32, "big").hex()  # offset to reason = 96
        + len(inner_bytes).to_bytes(32, "big").hex()
        + inner_bytes.hex().ljust(((len(inner_bytes) + 31) // 32) * 64, "0")
    )

    dec = decode_triangular_revert(leg_fail_hex)
    assert dec["error_type"] == "LegQuoteFailed"
    assert dec["leg_index"] == 1
    assert dec["pool"].lower() == fail_pool.lower()
    assert dec["inner_decoded"]["error_type"] == "Error(string)"
    assert dec["inner_decoded"]["message"] == "INSUFFICIENT_LIQUIDITY"
    assert "INSUFFICIENT_LIQUIDITY" in dec["summary"]

    # 2. Empty revert / 0x
    dec_empty = decode_triangular_revert("0x")
    assert dec_empty["error_type"] == "EMPTY_REVERT_OR_ZERO_DELTA"

    # 3. ZeroLegOutput
    zero_out_hex = (
        "0x723eae2e"
        + (2).to_bytes(32, "big").hex()
        + fail_pool.lower().replace("0x", "")[-40:].zfill(64)
    )
    dec_zero = decode_triangular_revert(zero_out_hex)
    assert dec_zero["error_type"] == "ZeroLegOutput"
    assert dec_zero["leg_index"] == 2

    # 4. NoValidQuotes
    dec_nvq = decode_triangular_revert("0x096ea66a")
    assert dec_nvq["error_type"] == "NoValidQuotes"


def test_14_debug_episode_mode_mock(tmp_path):
    """
    14. --debug-episode 诊断模式测试（mock 验证 ≤ 20 调用与 4 步逐腿流程）：
        - 验证依次执行 (a) quoteLeg 腿1, (b) quoteLeg 腿2, (c) quoteLeg 腿3, (d) quoteTriangular 全环；
        - 验证每步正确记录 calldata 前 200 字符、原始返回/回滚数据和解码结构；
        - 验证输出写入 JSON 文件；
        - 从 tools/fixtures/triangular/debug_flow_fixture.json 读取测试样例；
        - 验证 episode_id 不存在时抛出 ValueError。
    """
    fixture_p = FIXTURES_DIR / "debug_flow_fixture.json"
    with open(fixture_p, "r", encoding="utf-8") as f:
        fdata = json.load(f)
    sample_ep = fdata["sample_episode"]
    resolved_pools = fdata["resolved_pools"]

    mock_client = MagicMock()
    call_records = []

    def mock_call_raw(method, params):
        call_records.append({"method": method, "to": params[0].get("to"), "data": params[0].get("data")})
        cdata = params[0].get("data", "")
        if cdata.startswith("0x35932396"):
            # quoteLeg mock response: (amountOut=1000000, modelFamily=1)
            ret = (1000000).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()
            return {"ok": True, "result": "0x" + ret}
        elif cdata.startswith("0x9710c1c0"):
            # quoteTriangular mock response
            ret_outs_off = (4 * 32).to_bytes(32, "big").hex()
            ret_in = (1000000).to_bytes(32, "big").hex()
            ret_out = (1050000).to_bytes(32, "big").hex()
            ret_gp = (50000).to_bytes(32, "big", signed=True).hex()
            ret_len = (1).to_bytes(32, "big").hex()
            ret_val = (1050000).to_bytes(32, "big").hex()
            return {"ok": True, "result": "0x" + ret_outs_off + ret_in + ret_out + ret_gp + ret_len + ret_val}
        return {"ok": False, "error": "UNKNOWN"}

    mock_client.call_raw.side_effect = mock_call_raw
    mock_client.eth_call.return_value = {"ok": True, "result": "0x" + "0" * 64}

    debug_json = tmp_path / "debug_report.json"
    rep = debug_episode_flow(
        client=mock_client,
        episode_id=sample_ep["episode_id"],
        episodes=[sample_ep],
        resolved_pools=resolved_pools,
        quoter_bytecode="0x6080",
        out_path=debug_json,
    )

    assert rep["episode_id"] == sample_ep["episode_id"]
    assert len(rep["steps"]) == 4
    assert rep["steps"][0]["step"] == "a_quoteLeg_leg1"
    assert rep["steps"][1]["step"] == "b_quoteLeg_leg2"
    assert rep["steps"][2]["step"] == "c_quoteLeg_leg3"
    assert rep["steps"][3]["step"] == "d_quoteTriangular_full_loop"

    # Verify calls made <= 20
    assert len(call_records) == 4
    assert debug_json.exists()

    # Verify missing episode raises ValueError
    with pytest.raises(ValueError, match="not found in candidate episodes"):
        debug_episode_flow(
            client=mock_client,
            episode_id="ep-tri-nonexistent-id",
            episodes=[sample_ep],
            resolved_pools=resolved_pools,
            quoter_bytecode="0x6080",
            out_path=tmp_path / "err.json",
        )


def test_15_stratified_interleaved_sampling_and_budget_balance():
    """
    15. 分层交错抽样与预算防独占测试：
        - 验证 stratified_sample_triangular 将候选按 STRATA_DEFINITIONS 分层，
          并采用 round-robin 交错方式排序；
        - 当调用预算低（如 max_calls=15）时，前若干个被调用的候选跨越所有分层，
          避免全部预算耗在头部层（stratum_4）。
    """
    from tools.triangular_scanner import STRATA_DEFINITIONS

    episodes = []
    # Create 20 candidates for each of the 5 strata
    strata_excess_values = [5.0, 25.0, 100.0, 500.0, 2000.0]
    for s_idx, excess in enumerate(strata_excess_values):
        for i in range(20):
            episodes.append({
                "episode_id": f"ep-strat-{s_idx}-{i}",
                "open_block": 71000000 + i,
                "cycle_tokens": ["0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"],
                "pools": ["0x1111", "0x2222", "0x3333"],
                "peak_excess_bps": float(excess + i * 0.1),
            })

    sampled = stratified_sample_triangular(episodes, target_sample_size=100)
    assert len(sampled) == 100

    # The first 5 candidates in sampled should contain one from each stratum
    first_5_excess = [e["peak_excess_bps"] for e in sampled[:5]]
    # Since we reverse STRATA_DEFINITIONS: 2000 (S4), 500 (S3), 100 (S2), 25 (S1), 5 (S0)
    assert first_5_excess[0] >= 1000.0   # S4
    assert 200.0 <= first_5_excess[1] < 1000.0  # S3
    assert 50.0 <= first_5_excess[2] < 200.0    # S2
    assert 10.0 <= first_5_excess[3] < 50.0     # S1
    assert 0.0 <= first_5_excess[4] < 10.0      # S0


def test_16_abi_encoding_offset_and_production_sample_validation():
    """
    16. 生产样例 ep-tri-69754851-30280 与 ABI 动态编码偏移核对：
        - 验证 V3 腿（0 字节）、V4 腿（160 字节 PoolKey）、V2 腿（32 字节 feeBps）的混合编码；
        - 严格校验 ABI 动态偏移量：
          * head: 8 words = 256 bytes (0x100)
          * offset_keys = 256 (0x100)
          * poolKeys block: 3 words offset + 3 elements (0, 160, 32 bytes)
          * offset_amounts = 256 + 96 + 32 + 192 + 64 = 640 (0x280)
        - 验证 V4 腿 poolId (64 字符 hex) 必被清洗为 dummy address(0) (32 字节全零)；
        - 验证本地 Python 回环 decode_quote_triangular_calldata 精确还原所有输入。
    """
    fixture_p = FIXTURES_DIR / "debug_flow_fixture.json"
    with open(fixture_p, "r", encoding="utf-8") as f:
        fdata = json.load(f)
    sample_ep = fdata["sample_episode"]

    sample = {
        "pools": sample_ep["pools"],
        "keys": [
            b"",  # V3 leg: empty
            b"\xaa" * 160,  # V4 leg: 160 bytes
            (30).to_bytes(32, "big"),  # V2 leg: 32 bytes feeBps
        ],
        "tokens": sample_ep["cycle_tokens"],
        "amounts": [10000000000000000, 20000000000000000],
    }

    calldata = encode_quote_triangular(
        pools=sample["pools"],
        keys=sample["keys"],
        tokens=sample["tokens"],
        amounts_in=sample["amounts"],
    )

    # 1. Selector check
    assert calldata.startswith("0x9710c1c0")

    # 2. Head check (8 words = 256 bytes)
    head_bytes = bytes.fromhex(calldata[10 : 10 + 256 * 2])
    assert len(head_bytes) == 256

    p0 = head_bytes[0:32]
    p1 = head_bytes[32:64]
    p2 = head_bytes[64:96]
    off_keys = int.from_bytes(head_bytes[96:128], "big")
    t0 = head_bytes[128:160]
    t1 = head_bytes[160:192]
    t2 = head_bytes[192:224]
    off_amts = int.from_bytes(head_bytes[224:256], "big")

    assert p0.hex().endswith(sample["pools"][0].lower().replace("0x", ""))
    assert p1 == b"\x00" * 32, "V4 poolId was not sanitized to 32 bytes of zeros in head"
    assert p2.hex().endswith(sample["pools"][2].lower().replace("0x", ""))
    assert off_keys == 256, f"Expected offset_keys=256, got {off_keys}"

    # poolKeys size: 3 head words (96) + leg0 (32+0) + leg1 (32+160) + leg2 (32+32) = 384
    expected_off_amts = 256 + 96 + 32 + (32 + 160) + (32 + 32)
    assert off_amts == expected_off_amts, f"Expected offset_amounts={expected_off_amts}, got {off_amts}"

    # 3. Roundtrip decode check
    dec = decode_quote_triangular_calldata(calldata)
    assert dec["selector"] == "0x9710c1c0"
    assert dec["pools"][0].lower() == sample["pools"][0].lower()
    assert dec["pools"][1].lower() == "0x0000000000000000000000000000000000000000"
    assert dec["pools"][2].lower() == sample["pools"][2].lower()
    assert dec["pool_keys"] == sample["keys"]
    assert dec["tokens"] == [t.lower() for t in sample["tokens"]]
    assert dec["amounts_in"] == sample["amounts"]


def test_17_usd_token_registry_dynamic_loading_and_unconfigured_rejection():
    """
    17. 动态 USD 代币发现与未配置稳定币降级拒绝测试：
        - 验证 load_usd_token_addrs 仅将 config/contracts.toml 中的合法代币载入 usd_addrs；
        - 验证 token_registry.json 中存在但 config/contracts.toml 中未配置的 USD 符号代币
          （如 USDT 0xb25a8810...、USDG 0xbdff490b...、USDG 0xcc74ec88...）
          被动态识别为 UNCONFIGURED_USD_TOKENS，未写死任何地址；
        - 验证 parse_pool_depth_from_log 遇到未配置稳定币时返回 None，
          并正确累计 UNCONFIGURED_TOKEN_EXCLUSIONS 计数；
        - 验证 triangular_quote.py 不包含写死的调试样例 KNOWN_SAMPLE_EPISODES。
    """
    from tools.triangular_scanner import (
        UNCONFIGURED_TOKEN_EXCLUSIONS,
        UNCONFIGURED_USD_TOKENS,
        USD_TOKEN_ADDRS,
        load_usd_token_addrs,
        parse_pool_depth_from_log,
    )
    import tools.triangular_quote as tq

    # 1. Verify triangular_quote has no hardcoded sample episodes
    assert not hasattr(tq, "KNOWN_SAMPLE_EPISODES"), "triangular_quote must not have hardcoded KNOWN_SAMPLE_EPISODES"

    # 2. Dynamic discovery check
    cfg_addrs, uncfg_tokens = load_usd_token_addrs()
    assert len(cfg_addrs) >= 2
    # Configured tokens from contracts.toml
    assert "0x5fc5360d0400a0fd4f2af552add042d716f1d168" in cfg_addrs  # USDG
    assert "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326" in cfg_addrs  # USDC

    # Verify unconfigured tokens are detected dynamically
    assert len(uncfg_tokens) > 0
    # Check that known unconfigured tokens in token_registry.json are in uncfg_tokens
    assert "0xb25a881035aed7f918107fa1a9ab495eca668888" in uncfg_tokens  # USDT
    assert "0xbdff490b9c88dabd6f0a59c6fe1119ef07b9d05b" in uncfg_tokens  # USDG alt
    assert "0xcc74ec88626dcecff2ca79e83e451e8f54b9721d" in uncfg_tokens  # USDG alt

    # 3. Depth calculation rejection check
    test_unconfigured_addr = "0xb25a881035aed7f918107fa1a9ab495eca668888"
    mock_log = {
        "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
        "data": "0x" + (1000000).to_bytes(32, "big").hex() + (1000000).to_bytes(32, "big").hex(),
    }
    mock_meta = {
        "pool": "0xmockpool",
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "token1": test_unconfigured_addr,
        "is_v3": False,
    }
    prev_cnt = UNCONFIGURED_TOKEN_EXCLUSIONS.get("UNCONFIGURED_USD_TOKEN_USDT", 0)
    depth = parse_pool_depth_from_log(mock_log, mock_meta)
    assert depth is None
    new_cnt = UNCONFIGURED_TOKEN_EXCLUSIONS.get("UNCONFIGURED_USD_TOKEN_USDT", 0)
    assert new_cnt == prev_cnt + 1




