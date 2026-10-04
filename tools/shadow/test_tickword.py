import pytest
from tools.shadow.amm_math import compute_swap_step, get_sqrt_ratio_at_tick
from tools.shadow.local_state import LocalTickWindow
from tools.shadow.local_quote import (
    quote_leg_v3_v4,
    local_quote_two_leg,
    local_prescreen_estimate,
    LocalLegResult,
    MIN_TICK,
    MAX_TICK,
)
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.runner import build_parser

# ===========================================================================
# 链上语义参考实现（独立最小参考，逐步模拟 nextInitializedTickWithinOneWord）
# ===========================================================================

def ref_next_tick_within_one_word(
    tick: int,
    tick_spacing: int,
    zero_for_one: bool,
    ticks_map: dict[int, int],
) -> tuple[int, bool]:
    """
    Simulates Uniswap V3/V4 TickBitmap.nextInitializedTickWithinOneWord semantics.
    Given current tick and tick_spacing, finds the next initialized tick or stops at word boundary.
    """
    compressed = tick // tick_spacing
    if zero_for_one:
        word_pos = compressed >> 8
        bit_pos = compressed & 255
        word_boundary_tick = (word_pos * 256) * tick_spacing
        candidates = [t for t in ticks_map if word_boundary_tick <= t <= tick]
        if candidates:
            return max(candidates), True
        return max(MIN_TICK, word_boundary_tick), False
    else:
        next_compressed = compressed + 1
        word_pos = next_compressed >> 8
        bit_pos = next_compressed & 255
        word_boundary_tick = (word_pos * 256 + 255) * tick_spacing
        candidates = [t for t in ticks_map if (compressed + 1) * tick_spacing <= t <= word_boundary_tick]
        if candidates:
            return min(candidates), True
        return min(MAX_TICK, word_boundary_tick), False


def ref_swap(
    sqrt_price_x96: int,
    tick: int,
    liquidity: int,
    fee_pips: int,
    tick_spacing: int,
    ticks_map: dict[int, int],
    zero_for_one: bool,
    amount_in: int,
) -> tuple[int, int, int]:
    """
    Step-by-step Uniswap V3/V4 on-chain swap reference simulation.
    Returns (amount_out, ticks_crossed, final_sqrt_price_x96).
    """
    curr_price = sqrt_price_x96
    curr_tick = tick
    curr_liq = liquidity
    rem = amount_in
    total_out = 0
    ticks_crossed = 0

    while rem > 0:
        next_tick, step_init = ref_next_tick_within_one_word(curr_tick, tick_spacing, zero_for_one, ticks_map)
        next_price = get_sqrt_ratio_at_tick(next_tick)

        if curr_liq == 0:
            curr_price = next_price
            if step_init:
                liq_net = ticks_map.get(next_tick, 0)
                if zero_for_one:
                    curr_liq -= liq_net
                    curr_tick = next_tick - 1
                else:
                    curr_liq += liq_net
                    curr_tick = next_tick
                ticks_crossed += 1
            else:
                if zero_for_one:
                    curr_tick = next_tick - 1
                else:
                    curr_tick = next_tick
            continue

        sqrt_price_next, amt_in_used, amt_out, _fee = compute_swap_step(
            curr_price, next_price, curr_liq, rem, fee_pips, zero_for_one,
        )
        rem -= amt_in_used
        total_out += amt_out
        curr_price = sqrt_price_next

        if curr_price == next_price:
            if step_init:
                liq_net = ticks_map.get(next_tick, 0)
                if zero_for_one:
                    curr_liq -= liq_net
                    curr_tick = next_tick - 1
                else:
                    curr_liq += liq_net
                    curr_tick = next_tick
                ticks_crossed += 1
            else:
                if zero_for_one:
                    curr_tick = next_tick - 1
                else:
                    curr_tick = next_tick
        elif amt_in_used == 0 and amt_out == 0:
            break

    return total_out, ticks_crossed, curr_price


# ===========================================================================
# 对照测试：合成池跨多个字边界逐 wei 一致（tickSpacing=1 与 60）
# ===========================================================================

@pytest.mark.parametrize("ts", [1, 60])
@pytest.mark.parametrize("zfo", [True, False])
def test_cross_multiple_word_boundaries_exact_match_reference(ts: int, zfo: bool):
    """
    构造跨多个字边界的合成池（tickSpacing=1 与 60，涵盖正负 word）：
    - 字内有初始化 tick
    - 字内无初始化 tick（空字）
    对照独立实现的链上语义参考实现，验证逐 wei 完全一致。
    """
    # 字 -2 有 tick，字 -1 为空字，字 0 有 tick，字 1 为空字，字 2 有 tick
    ticks_map = {
        -2 * 256 * ts + 20 * ts: 2 * 10**16,
        0 * 256 * ts + 100 * ts: -10**16,
        2 * 256 * ts + 50 * ts: 3 * 10**16,
    }
    liq = 10**18
    start_tick = 50 * ts
    start_p = get_sqrt_ratio_at_tick(start_tick)

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-8 * 256 * ts,
        max_observed_tick=8 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=start_p,
        tick=start_tick,
        liquidity=liq,
    )

    # 包含小额（字内）、中额（跨过空字边界）、大额（跨多个字边界及初始化 tick）
    for amt in [10**12, 10**15, 10**16, 5 * 10**16, 10**17]:
        ref_out, ref_crossed, ref_p = ref_swap(
            start_p, start_tick, liq, 500, ts, ticks_map, zfo, amt,
        )
        res = quote_leg_v3_v4(
            start_p, start_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=True,
        )
        assert res.ok, f"quote failed: {res.reason} (ts={ts}, zfo={zfo}, amt={amt})"
        assert res.amount_out == ref_out, f"amount_out mismatch: got {res.amount_out}, want {ref_out} (ts={ts}, zfo={zfo}, amt={amt})"
        assert res.ticks_crossed == ref_crossed, f"ticks_crossed mismatch: got {res.ticks_crossed}, want {ref_crossed}"
        assert res.sqrt_price_after == ref_p, f"sqrt_price_after mismatch: got {res.sqrt_price_after}, want {ref_p}"


def test_zero_liquidity_across_word_boundaries():
    """
    当当前 tick 活跃流动性为 0 时，跨过未初始化字边界，再触碰已初始化 tick 并加载流动性。
    """
    ts = 10
    ticks_map = {
        2 * 256 * ts + 10 * ts: 10**18,  # word 2 has positive liquidityNet
    }
    start_tick = 0  # word 0, liquidity is 0
    start_p = get_sqrt_ratio_at_tick(start_tick)

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-4 * 256 * ts,
        max_observed_tick=4 * 256 * ts,
        tick_spacing=ts,
        fee_pips=300,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=start_p,
        tick=start_tick,
        liquidity=0,
    )

    amt = 10**16
    ref_out, ref_crossed, ref_p = ref_swap(
        start_p, start_tick, 0, 300, ts, ticks_map, False, amt,
    )
    res = quote_leg_v3_v4(
        start_p, start_tick, 0, 300, ts, win, False, amt, word_boundary_steps=True,
    )
    assert res.ok
    assert res.amount_out == ref_out
    assert res.ticks_crossed == ref_crossed
    assert res.sqrt_price_after == ref_p


# ===========================================================================
# 变异杀手：分别针对各项变异进行针对性断言
# ===========================================================================

def test_off_mode_equivalence_to_baseline_and_kills_always_on():
    """
    当开关为 off 时，与 e430a2c 基线算法逐 wei 等价。
    在一个跨越空字边界的场景中，on 产生 19501443886845340，而 off 产生 19501443886845342（差 2 wei）。
    断言 off 产生的值与基线一致，且如果 off 错误执行了拆步（MUTANT_ALWAYS_ON），将被此测试杀死！
    """
    ts = 1
    zfo = False
    ticks_map = {
        1 * 256 * ts + 200 * ts: -10**16,
    }
    liq = 10**18
    curr_tick = 50 * ts
    curr_p = get_sqrt_ratio_at_tick(curr_tick)
    amt = 2 * 10**16

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-8 * 256 * ts,
        max_observed_tick=8 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=curr_p,
        tick=curr_tick,
        liquidity=liq,
    )

    res_off = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=False)
    res_on = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=True)

    # 基线不拆步的值为 19501443886845342
    assert res_off.amount_out == 19501443886845342, "off mode must be byte-for-byte identical to baseline"
    # 拆步后的正确链上值为 19501443886845340
    assert res_on.amount_out == 19501443886845340, "on mode must match exact on-chain step splitting"
    # 确保两者确实有数值差异（差 2 wei），从而杀死 MUTANT_NO_SPLIT 和 MUTANT_ALWAYS_ON
    assert res_off.amount_out != res_on.amount_out, "on and off must differ when crossing word boundary"


def test_liquidity_update_after_initialized_tick_kills_no_liq_update():
    """
    测试在拆步跨越初始化 tick 后必须正确更新 liquidityNet。
    如果变异体在拆步后没有更新 liquidity（MUTANT_NO_LIQ_UPDATE），此测试必杀！
    """
    ts = 1
    ticks_map = {
        0 * 256 * ts + 80 * ts: 5 * 10**17,  # large liquidity injection at tick 80
    }
    liq = 10**16
    curr_tick = 50 * ts
    curr_p = get_sqrt_ratio_at_tick(curr_tick)
    amt = 10**16  # pushes price past tick 80 into higher liquidity

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-4 * 256 * ts,
        max_observed_tick=4 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=curr_p,
        tick=curr_tick,
        liquidity=liq,
    )

    ref_out, ref_crossed, ref_p = ref_swap(curr_p, curr_tick, liq, 500, ts, ticks_map, False, amt)
    res = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1
    assert res.amount_out == ref_out, "Must match reference; if liquidity was not updated, output will differ heavily"


def test_boundary_alignment_and_word_size_kills_boundary_mutations():
    """
    测试字边界拆步的精确对齐（kills MUTANT_OFF_BY_ONE、MUTANT_WRONG_DIRECTION、MUTANT_WRONG_WORD_SIZE）。
    """
    ts = 60
    # 池子无初始化 tick，纯跨越字边界
    ticks_map = {}
    liq = 10**18
    # 处于 word 0 的内部 (tick 120, compressed 2)
    curr_tick = 120
    curr_p = get_sqrt_ratio_at_tick(curr_tick)
    amt = 10**16

    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-4 * 256 * ts,
        max_observed_tick=4 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=curr_p,
        tick=curr_tick,
        liquidity=liq,
    )

    # zero_for_one=True: 下边界必须严格对准 (word_pos * 256) * ts = 0
    ref_out_zfo, _, ref_p_zfo = ref_swap(curr_p, curr_tick, liq, 500, ts, ticks_map, True, amt)
    res_zfo = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res_zfo.amount_out == ref_out_zfo
    assert res_zfo.sqrt_price_after == ref_p_zfo

    # zero_for_one=False: 上边界必须严格对准 (word_pos * 256 + 255) * ts = 15300
    ref_out_ofz, _, ref_p_ofz = ref_swap(curr_p, curr_tick, liq, 500, ts, ticks_map, False, amt)
    res_ofz = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res_ofz.amount_out == ref_out_ofz
    assert res_ofz.sqrt_price_after == ref_p_ofz


# ===========================================================================
# CLI 与 PipelineConfig 接线测试
# ===========================================================================

def test_cli_and_pipeline_config_wiring():
    parser = build_parser()
    base_args = [
        "--registry-file", "r.json",
        "--liquidity-state-file", "l.json",
        "--max-runtime-seconds", "10",
        "--cu-budget", "100",
        "--out", "/tmp/out.jsonl",
    ]
    args_default = parser.parse_args(base_args)
    assert args_default.local2_word_boundary_steps == "off"

    args_on = parser.parse_args(base_args + ["--local2-word-boundary-steps", "on"])
    assert args_on.local2_word_boundary_steps == "on"

    cfg = PipelineConfig()
    assert cfg.local2_word_boundary_steps == "off"

    cfg_on = PipelineConfig(local2_word_boundary_steps="on")
    assert cfg_on.local2_word_boundary_steps == "on"


def test_two_leg_and_prescreen_estimate_wiring():
    """Verify word_boundary_steps propagates through local_quote_two_leg and local_prescreen_estimate."""
    ts = 1
    ticks_map = {1 * 256 * ts + 200 * ts: -10**16}
    liq = 10**18
    curr_tick = 50 * ts
    curr_p = get_sqrt_ratio_at_tick(curr_tick)
    win = LocalTickWindow(
        ticks=ticks_map,
        min_observed_tick=-8 * 256 * ts,
        max_observed_tick=8 * 256 * ts,
        tick_spacing=ts,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=curr_p,
        tick=curr_tick,
        liquidity=liq,
    )
    from tools.shadow.amm_state import PoolState
    pool_meta_v3 = {"pool": "0x1111", "token0": "0xaa", "token1": "0xbb", "fee": 500, "tickSpacing": 1, "is_v3": True}
    pool_meta_v2 = {"pool": "0x2222", "token0": "0xaa", "token1": "0xbb", "fee": 3000, "is_v3": False, "is_v4": False}
    st_v3 = PoolState(
        pool="0x1111", venue="v3", pair=("0xaa", "0xbb"), price=1.0,
        block_number=100, tx_hash=None, log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        sqrt_price_x96=curr_p, tick=curr_tick, liquidity=liq,
    )
    st_v2 = PoolState(
        pool="0x2222", venue="v2", pair=("0xaa", "0xbb"), price=1.0,
        block_number=100, tx_hash=None, log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        reserve0=10**24, reserve1=10**24,
    )
    windows = {"0x1111": win}

    # Off
    q_off, _ = local_quote_two_leg(
        "0xbb", "0xaa", 2 * 10**16,
        pool_meta_v3, pool_meta_v2, st_v3, st_v2,
        windows, word_boundary_steps=False,
    )
    # On
    q_on, _ = local_quote_two_leg(
        "0xbb", "0xaa", 2 * 10**16,
        pool_meta_v3, pool_meta_v2, st_v3, st_v2,
        windows, word_boundary_steps=True,
    )
    assert q_off.ok and q_on.ok
    assert q_off.leg1_out != q_on.leg1_out, "word_boundary_steps must affect leg1 calculation"
    assert q_off.leg1_out == 19501443886845342
    assert q_on.leg1_out == 19501443886845340
