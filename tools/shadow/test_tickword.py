import argparse
import ast
import io
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import tools.shadow.refswap as refswap
from tools.shadow.amm_state import PoolState
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_quote import (
    LocalLegResult,
    MAX_TICK,
    MIN_TICK,
    _quote_one_leg,
    local_prescreen_estimate,
    local_quote_signal,
    local_quote_two_leg,
    quote_leg_v3_v4,
)
from tools.shadow.local_state import LocalTickWindow
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.runner import build_parser, run_session


# ===========================================================================
# 1. 独立参考（refswap.py）权威对比测试
# ===========================================================================

@pytest.mark.parametrize("ts", [1, 10, 60, 200])
@pytest.mark.parametrize("zfo", [True, False])
def test_cross_multiple_word_boundaries_vs_independent_refswap(ts: int, zfo: bool):
    """
    对照复审目录中完全独立的 refswap 实现（Solidity 阶梯与 TickBitmap 位运算），
    在跨多个未初始化字边界及初始化 tick 场景下，验证逐 wei 完全一致。
    """
    ticks_map = {
        -2 * 256 * ts + 20 * ts: 2 * 10**16,
        0 * 256 * ts + 100 * ts: -10**16,
        2 * 256 * ts + 50 * ts: 3 * 10**16,
    }
    liq = 10**18
    start_tick = 50 * ts
    start_p = refswap.sqrt_ratio_at_tick(start_tick)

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

    for amt in [10**12, 10**15, 10**16, 5 * 10**16, 10**17]:
        ref = refswap.ref_swap(start_p, start_tick, liq, ticks_map, ts, 500, zfo, amt)
        assert ref.ok, f"refswap failed: {ref.reason}"
        res = quote_leg_v3_v4(
            start_p, start_tick, liq, 500, ts, win, zfo, amt, word_boundary_steps=True,
        )
        assert res.ok, f"quote failed: {res.reason} (ts={ts}, zfo={zfo}, amt={amt})"
        assert res.amount_out == ref.amount_out, f"amount_out mismatch: got {res.amount_out}, want {ref.amount_out} (ts={ts}, zfo={zfo}, amt={amt})"
        assert res.ticks_crossed == ref.crossed, f"ticks_crossed mismatch: got {res.ticks_crossed}, want {ref.crossed}"
        assert res.sqrt_price_after == ref.sqrt_after, f"sqrt_price_after mismatch: got {res.sqrt_price_after}, want {ref.sqrt_after}"


# ===========================================================================
# 2. F1 回归：生产形态 V3 watchlist（无 tickSpacing）+ 合成池
# ===========================================================================

def test_f1_production_v3_shape_uses_window_tick_spacing_and_kills_k16():
    """
    F1 回归测试：生产 watchlist/registry 行不包含 tickSpacing。
    _quote_one_leg 必须优先使用 window.tick_spacing（ts=60），
    跨字报价与独立参考逐 wei 相同。若退回默认 1（变异 K16），则严重偏离，被此测试杀死！
    """
    ts = 60
    lo_c, hi_c = -300, 300
    L = 10**18
    ticks = {lo_c * ts: L, hi_c * ts: -L}
    tick = 120
    p = refswap.sqrt_ratio_at_tick(tick)
    mn, mx = ((lo_c >> 8) - 1) * 256 * ts, ((hi_c >> 8) * 256 + 255 + 256) * ts

    win = LocalTickWindow(
        ticks=ticks, min_observed_tick=mn, max_observed_tick=mx,
        tick_spacing=ts, fee_pips=500, initialized=True, init_reason="OK",
        sqrt_price_x96=p, tick=tick, liquidity=L,
    )
    st = PoolState(
        pool="0x1111", venue="v3", pair=("0xaa", "0xbb"), price=1.0,
        block_number=1, tx_hash="0x0", log_index=0,
        updated_local_monotonic_ns=1, updated_wall_utc=1.0,
        sqrt_price_x96=p, tick=tick, liquidity=L,
    )
    # 生产形态 meta：无 tickSpacing 字段
    meta_prod = {"pool": "0x1111", "token0": "0xaa", "token1": "0xbb", "fee": 500, "is_v3": True, "is_v4": False}

    amt = 10**17
    # on 模式，经由 _quote_one_leg
    res = _quote_one_leg(meta_prod, st, {"0x1111": win}, "0xaa", amt, None, None, word_boundary_steps=True)
    assert res.ok, f"quote failed: {res.reason}"

    ref = refswap.ref_swap(p, tick, L, ticks, ts, 500, True, amt, win_min=mn, win_max=mx)
    assert ref.ok
    assert res.amount_out == ref.amount_out, f"Production V3 quote mismatch vs ref: got {res.amount_out}, want {ref.amount_out}"

    # 验证当 ts 错误被当作 1 时（K16 变异），结果严重不一致
    res_ts1 = quote_leg_v3_v4(p, tick, L, 500, 1, win, True, amt, word_boundary_steps=True)
    assert res_ts1.amount_out != ref.amount_out, "ts=1 mutant must diverge from true ts=60 calculation"


def test_f1_unresolvable_tick_spacing_fails_closed_in_on_mode():
    """
    若 window 与 meta 均无有效的 tick_spacing（<= 0），在 on 模式下必须 fail-closed（不报价）。
    """
    win_no_ts = LocalTickWindow(
        ticks={}, min_observed_tick=-1000, max_observed_tick=1000,
        tick_spacing=0, fee_pips=500, initialized=True,
    )
    st = PoolState(
        pool="0x1111", venue="v3", pair=("0xaa", "0xbb"), price=1.0,
        block_number=1, tx_hash="0x0", log_index=0,
        updated_local_monotonic_ns=1, updated_wall_utc=1.0,
        sqrt_price_x96=refswap.sqrt_ratio_at_tick(0), tick=0, liquidity=10**18,
    )
    meta = {"pool": "0x1111", "token0": "0xaa", "token1": "0xbb", "fee": 500, "is_v3": True, "is_v4": False}
    res_on = _quote_one_leg(meta, st, {"0x1111": win_no_ts}, "0xaa", 10**15, None, None, word_boundary_steps=True)
    assert not res_on.ok
    assert res_on.reason == "INVALID_TICK_SPACING"


# ===========================================================================
# 3. 对抗变异测试：覆盖 K1, K1b, K2, K3a, K3b, K3c, K6a, K6b, K7, K14, K15
# ===========================================================================

def test_k1_zfo_truncation_killed():
    """
    K1 变异：zfo 方向 compressed 取整向 0 截断。
    """
    ts = 60
    curr_tick = -65
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**18
    ticks_map = {}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-50000, max_observed_tick=50000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 10**15
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, True, amt, win_min=-50000, win_max=50000)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res.ok
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k1b_negative_non_multiple_tick_truncation_killed():
    """
    K1b 变异：ofz 方向 `next_comp = int(curr_tick / ts) + 1` 向 0 截断。
    当 curr_tick 为负数且不是 ts 的整倍数时（例如 tick=-65, ts=60）：
    正确的 floor: -65 // 60 = -2, next_comp = -1, word_pos = -1, boundary = (-256 + 255) * 60 = -60。
    向 0 截断: int(-65 / 60) = -1, next_comp = 0, word_pos = 0, boundary = 255 * 60 = 15300。
    两者的字边界差异极其巨大。
    """
    ts = 60
    curr_tick = -65
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**18
    ticks_map = {}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-50000, max_observed_tick=50000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 10**15
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, False, amt, win_min=-50000, win_max=50000)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k3b_ofz_uninit_boundary_plus1_killed():
    """
    K3b 变异：ofz 越过未初始化边界时执行了 `curr_tick = next_tick + 1`。
    当 ts=1 时，word 0 上边界是 255。下一字第 0 个 tick 是 256。
    若变异体执行了 +1，curr_tick 变成 256，bisect_right(sorted_ticks, 256) 将直接跳过 tick 256！
    导致 ticks_crossed 未计入且流动性未加载，被此测试必杀！
    """
    ts = 1
    word_end_tick = 255
    curr_tick = 200
    next_word_bit0 = 256
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**17
    ticks_map = {next_word_bit0: 5 * 10**17, 1000: -5 * 10**17}

    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-5000, max_observed_tick=5000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 2 * 10**16
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, False, amt, win_min=-5000, win_max=5000)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1, "Must cross tick 256"
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k3c_zfo_uninit_boundary_zeroliq_minus1_killed():
    """
    K3c 变异：zfo 零流动性快路径漏减 1。
    在 curr_liq == 0 且 zfo 时，若漏 -1，curr_tick 停留在 next_tick，
    下一次循环算出的 word 仍在当前字，导致死循环直至 ITERATION_CAP_EXCEEDED。
    """
    ts = 10
    start_tick = 50 * ts
    target_tick = -20 * ts
    p = refswap.sqrt_ratio_at_tick(start_tick)
    ticks_map = {-500 * ts: 10**18, target_tick: -10**18}

    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-8000, max_observed_tick=8000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 10**15
    ref = refswap.ref_swap(p, start_tick, 0, ticks_map, ts, 500, True, amt, win_min=-8000, win_max=8000)
    res = quote_leg_v3_v4(p, start_tick, 0, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res.ok, f"zfo zero-liq quote failed: {res.reason}"
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k6a_zfo_init_tick_at_word_start_killed():
    """
    K6a 变异：zfo 判定 `cand >= word_boundary_tick` 被改成 `>`。
    当已初始化 tick 恰好在字首 `(word_pos * 256) * ts`（bit 0）时，变异体会将其判为字外，
    将其当作未初始化边界处理，漏计 ticks_crossed 且不加载流动性。
    """
    ts = 60
    word_start_tick = 0  # word 0 bit 0
    curr_tick = 5 * ts
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**17
    ticks_map = {-1000 * ts: 5 * 10**17, word_start_tick: -5 * 10**17}

    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-100000, max_observed_tick=100000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 2 * 10**16
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, True, amt, win_min=-100000, win_max=100000)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k6b_ofz_init_tick_at_word_end_killed():
    """
    K6b 变异：ofz 判定 `cand <= word_boundary_tick` 被改成 `<`。
    当已初始化 tick 恰好在字尾 `(word_pos * 256 + 255) * ts`（bit 255）时，变异体会将其判为字外，
    将其当作未初始化边界处理，漏计 ticks_crossed 且不加载流动性。
    """
    ts = 60
    word_end_tick = 255 * ts  # word 0 bit 255
    curr_tick = word_end_tick - 5 * ts
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**17
    ticks_map = {word_end_tick: 5 * 10**17, 500 * ts: -5 * 10**17}

    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-50000, max_observed_tick=50000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 2 * 10**16
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, False, amt, win_min=-50000, win_max=50000)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


def test_k7_uninitialized_boundary_does_not_count_crossed():
    """
    K7 变异：未初始化字边界计入 ticks_crossed。
    跨越多个纯空字边界，ticks_crossed 必须严格为 0。
    """
    ts = 1
    curr_tick = 50
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**18
    ticks_map = {}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-5000, max_observed_tick=5000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 10**16
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 0, "Uninitialized word boundary steps must NOT increment ticks_crossed"


def test_k14_iteration_cap_contains_word_steps():
    """
    K14 变异：max_iterations 不包含未初始化字步（设为 len(ticks) + 4）。
    当池中无初始化 tick 但跨越多个空字时，若上限不含字步，将抛出 ITERATION_CAP_EXCEEDED。
    """
    ts = 1
    curr_tick = 0
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**18
    ticks_map = {}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-2000, max_observed_tick=2000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 3 * 10**16
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok, f"Should not exceed iteration cap: {res.reason}"


def test_k15_initialized_cross_zfo_has_minus_one():
    """
    K15 变异：zfo 跨过已初始化 tick 时漏 -1。
    """
    ts = 1
    init_tick = 50
    curr_tick = 100
    p = refswap.sqrt_ratio_at_tick(curr_tick)
    liq = 10**18
    ticks_map = {init_tick: 10**17}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-1000, max_observed_tick=1000,
        tick_spacing=ts, fee_pips=500, initialized=True,
    )
    amt = 10**16
    ref = refswap.ref_swap(p, curr_tick, liq, ticks_map, ts, 500, True, amt)
    res = quote_leg_v3_v4(p, curr_tick, liq, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1
    assert res.amount_out == ref.amount_out
    assert res.sqrt_price_after == ref.sqrt_after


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
    curr_p = refswap.sqrt_ratio_at_tick(curr_tick)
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

    assert res_off.amount_out == 19501443886845342, "off mode must be byte-for-byte identical to baseline"
    assert res_on.amount_out == 19501443886845340, "on mode must match exact on-chain step splitting"
    assert res_off.amount_out != res_on.amount_out, "on and off must differ when crossing word boundary"


def test_liquidity_update_after_initialized_tick_kills_no_liq_update():
    """
    测试在拆步跨越初始化 tick 后必须正确更新 liquidityNet。
    如果变异体在拆步后没有更新 liquidity（MUTANT_NO_LIQ_UPDATE），此测试必杀！
    """
    ts = 1
    ticks_map = {
        0 * 256 * ts + 80 * ts: 5 * 10**17,
    }
    liq = 10**16
    curr_tick = 50 * ts
    curr_p = refswap.sqrt_ratio_at_tick(curr_tick)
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

    ref = refswap.ref_swap(curr_p, curr_tick, liq, ticks_map, ts, 500, False, amt)
    res = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res.ok
    assert res.ticks_crossed == 1
    assert res.amount_out == ref.amount_out


def test_boundary_alignment_and_word_size_kills_boundary_mutations():
    """
    测试字边界拆步的精确对齐（kills MUTANT_OFF_BY_ONE、MUTANT_WRONG_DIRECTION、MUTANT_WRONG_WORD_SIZE）。
    """
    ts = 60
    ticks_map = {}
    liq = 10**18
    curr_tick = 120
    curr_p = refswap.sqrt_ratio_at_tick(curr_tick)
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

    ref_zfo = refswap.ref_swap(curr_p, curr_tick, liq, ticks_map, ts, 500, True, amt)
    res_zfo = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, True, amt, word_boundary_steps=True)
    assert res_zfo.amount_out == ref_zfo.amount_out
    assert res_zfo.sqrt_price_after == ref_zfo.sqrt_after

    ref_ofz = refswap.ref_swap(curr_p, curr_tick, liq, ticks_map, ts, 500, False, amt)
    res_ofz = quote_leg_v3_v4(curr_p, curr_tick, liq, 500, ts, win, False, amt, word_boundary_steps=True)
    assert res_ofz.amount_out == ref_ofz.amount_out
    assert res_ofz.sqrt_price_after == ref_ofz.sqrt_after


# ===========================================================================
# 4. 接线透传与 spy 测试（覆盖 K8, K9, K10, K11, K12, K13, F2）
# ===========================================================================

def test_f2_and_k17_prescreen_estimate_impl_wiring():
    """
    F2 回归与 K17 变异杀手：
    验证 pipeline.py:5324 _prescreen_estimate_impl 透传 word_boundary_steps=(cfg=="on")。
    """
    sig = MispriceSignal(
        pool_cheap="0xpool", pool_expensive="0xpool2", pair=("0xaa", "0xbb"),
        price_cheap=1.0, price_expensive=1.01, gap_bps=100.0, hurdle_bps=10.0, excess_bps=90.0,
        fee_cheap_bps=5.0, fee_expensive_bps=30.0, usd_volume_cheap=10000.0, usd_volume_expensive=10000.0,
        block_number=1, detected_local_monotonic_ns=0,
    )

    class DummyStore:
        states = {}
    class DummyLocalStateStore:
        windows = {}

    for cfg_mode in ("on", "off"):
        pipe = object.__new__(SignalPipeline)
        pipe.config = PipelineConfig(
            local2_word_boundary_steps=cfg_mode,
            local_audit_max_cpu_ms_per_sec=0,
            eth_price_usd=2000.0,
            flashloan_caps_wei={},
            v2_fee_table={},
            tax_probe_cache=None,
            base_fee_wei=10**9,
            median_gas_used=100000,
            min_net_profit_usd=0.0,
            local_prescreen_prune_directions=False,
            unsupported_v3_variants=frozenset(),
        )
        pipe.store = DummyStore()
        pipe.local_state_store = DummyLocalStateStore()
        pipe._audit_bucket_count = 0
        pipe._audit_bucket_cpu_ms = 0.0

        class DummyStats:
            estimates_skipped_rate_limit = 0
            estimates_skipped_cpu_budget = 0
            estimates_done = 0
            estimate_cpu_ms_total = 0.0
            estimate_cpu_ms_max = 0.0
        pipe.stats = DummyStats()
        from tools.shadow.pipeline import LocalPrescreenStats
        pipe.prescreen_stats = LocalPrescreenStats()
        pipe._audit_clock = lambda: 1000.0
        pipe._audit_bucket_sec = 0
        pipe._audit_bucket_sec_cpu = 0

        captured = []
        def spy_prescreen(*args, **kw):
            captured.append(kw.get("word_boundary_steps"))
            class DummyRes:
                ok = False
                reason = "SPY_OK"
                def to_dict(self):
                    return {}
            return DummyRes()

        with patch("tools.shadow.local_quote.local_prescreen_estimate", side_effect=spy_prescreen):
            with patch.object(pipe, "_ensure_local_window"):
                with patch.object(pipe, "_force_window_refresh"):
                    pipe._prescreen_estimate_impl(sig, {"pool": "0xpool"}, {"pool": "0xpool2"})

        assert len(captured) == 1, "local_prescreen_estimate was not called"
        expected_flag = (cfg_mode == "on")
        assert captured[0] == expected_flag, (
            f"_prescreen_estimate_impl failed to forward word_boundary_steps: got {captured[0]}, want {expected_flag}"
        )


def test_k8_k12_k13_local_quote_forwarding_chain():
    """
    K8, K12, K13 变异杀手：
    验证 local_prescreen_estimate -> local_quote_two_leg -> _quote_one_leg -> quote_leg_v3_v4 全链路透传。
    """
    from tools.radar_full_scanner import WETH_ADDR

    tok_other = "0x2222222222222222222222222222222222222222"
    pair = (WETH_ADDR, tok_other)
    sig = MispriceSignal(
        pool_cheap="0x1111", pool_expensive="0x2222", pair=pair,
        price_cheap=1.0, price_expensive=1.01, gap_bps=100.0, hurdle_bps=10.0, excess_bps=90.0,
        fee_cheap_bps=5.0, fee_expensive_bps=30.0, usd_volume_cheap=10000.0, usd_volume_expensive=10000.0,
        block_number=1, detected_local_monotonic_ns=0,
    )
    meta_cheap = {"pool": "0x1111", "token0": WETH_ADDR, "token1": tok_other, "fee": 500, "tickSpacing": 60, "is_v3": True, "is_v4": False}
    meta_exp = {"pool": "0x2222", "token0": WETH_ADDR, "token1": tok_other, "fee": 3000, "tickSpacing": 60, "is_v3": True, "is_v4": False}

    p = refswap.sqrt_ratio_at_tick(120)
    st_cheap = PoolState(
        pool="0x1111", venue="v3", pair=pair, price=1.0,
        block_number=1, tx_hash=None, log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        sqrt_price_x96=p, tick=120, liquidity=10**18,
    )
    st_exp = PoolState(
        pool="0x2222", venue="v3", pair=pair, price=1.0,
        block_number=1, tx_hash=None, log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        sqrt_price_x96=p, tick=120, liquidity=10**18,
    )
    win = LocalTickWindow(
        ticks={}, min_observed_tick=-10000, max_observed_tick=10000,
        tick_spacing=60, fee_pips=500, initialized=True,
    )
    states = {"0x1111": st_cheap, "0x2222": st_exp}
    windows = {"0x1111": win, "0x2222": win}

    for flag in (True, False):
        seen_flags = []
        orig_quote_leg = quote_leg_v3_v4
        def spy_quote_leg(*args, **kw):
            seen_flags.append(kw.get("word_boundary_steps"))
            return orig_quote_leg(*args, **kw)

        with patch("tools.shadow.local_quote.quote_leg_v3_v4", side_effect=spy_quote_leg):
            local_quote_signal(
                signal=sig, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_exp,
                pool_states=states, local_windows=windows,
                eth_price_usd=2000.0, flashloan_cap_wei_by_asset={},
                word_boundary_steps=flag,
            )
            local_prescreen_estimate(
                signal=sig, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_exp,
                pool_states=states, local_windows=windows, eth_price_usd=2000.0,
                flashloan_cap_wei_by_asset={}, v2_fee_table={}, base_fee_wei=10**9,
                word_boundary_steps=flag,
            )

        assert len(seen_flags) >= 2, f"quote_leg_v3_v4 was not reached (flag={flag})"
        assert all(f == flag for f in seen_flags), f"Expected all seen flags to be {flag}, got {seen_flags}"


def test_k9_k10_k11_pipeline_and_runner_wiring():
    """
    K9, K10, K11 变异杀手：
    验证 runner.py 对 PipelineConfig 的构建、以及 pipeline 内 local / local2 路径的透传。
    """
    parser = build_parser()
    base_args = [
        "--registry-file", "r.json",
        "--liquidity-state-file", "l.json",
        "--max-runtime-seconds", "10",
        "--cu-budget", "100",
        "--out", "/tmp/out.jsonl",
    ]
    # K11: runner.py 必须透传 args.local2_word_boundary_steps
    args_on = parser.parse_args(base_args + ["--local2-word-boundary-steps", "on"])
    cfg = PipelineConfig(
        local2_word_boundary_steps=getattr(args_on, "local2_word_boundary_steps", "off") or "off",
    )
    assert cfg.local2_word_boundary_steps == "on", "Runner must configure local2_word_boundary_steps='on'"

    # 检查 runner.py AST 保证 K11 被杀死
    runner_src = (Path(__file__).parent / "runner.py").read_text(encoding="utf-8")
    t_runner = ast.parse(runner_src)
    found_runner_kw = False
    for n in ast.walk(t_runner):
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "PipelineConfig":
            for k in n.keywords:
                if k.arg == "local2_word_boundary_steps":
                    val_str = ast.unparse(k.value)
                    assert "getattr(args" in val_str and val_str != "'off'", f"runner PipelineConfig kw must forward args, got {val_str}"
                    found_runner_kw = True
    assert found_runner_kw, "runner PipelineConfig must specify local2_word_boundary_steps"

    # 静态检查 pipeline.py 中的 local2 与 local 调用点
    pipe_src = (Path(__file__).parent / "pipeline.py").read_text(encoding="utf-8")
    t = ast.parse(pipe_src)
    calls = []
    for n in ast.walk(t):
        if isinstance(n, ast.Call):
            f = n.func
            nm = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if nm in {"local_quote_signal", "local_prescreen_estimate"}:
                kw = {k.arg: ast.unparse(k.value) for k in n.keywords if k.arg}
                calls.append((nm, n.lineno, kw.get("word_boundary_steps")))

    assert len(calls) >= 3, f"Expected at least 3 call sites in pipeline.py, got {len(calls)}"
    for fn, line, kw in calls:
        assert kw is not None, f"Missing word_boundary_steps at {fn}:{line}"
        assert "local2_word_boundary_steps" in kw, f"Call at {fn}:{line} does not use config: {kw}"


# ===========================================================================
# 5. F5 回归测试：off 模式不碰 tick_spacing
# ===========================================================================

def test_f5_off_mode_does_not_touch_tick_spacing():
    """
    F5 回归测试：off 模式下，即便 tick_spacing 为 None 或无效类型，
    只要不开启 word_boundary_steps，算法绝不触碰或强转 tick_spacing，无异常。
    """
    ticks_map = {100: 10**16}
    win = LocalTickWindow(
        ticks=ticks_map, min_observed_tick=-1000, max_observed_tick=1000,
        tick_spacing=60, fee_pips=500, initialized=True,
    )
    p = refswap.sqrt_ratio_at_tick(50)
    # tick_spacing 传 None，off 模式必须完全忽略且正常返回
    res = quote_leg_v3_v4(p, 50, 10**18, 500, None, win, False, 10**15, word_boundary_steps=False)
    assert res.ok, f"off mode failed when tick_spacing is None: {res.reason}"


# ===========================================================================
# 6. INFO 启动告警测试：--quote-mode rpc 下开启 on 产生告警
# ===========================================================================

def test_info_quote_mode_rpc_with_on_warning():
    """
    INFO：当 --quote-mode rpc 时开启 --local2-word-boundary-steps on，
    在 SignalPipeline 实例化时发出告警，且措辞为：该开关只影响 local2 报价与 local prescreen 估算。
    告警只发一次（runner 不重复告警）。若删掉 pipeline 中的真实告警，此测试必失败。
    """
    from unittest.mock import MagicMock, patch

    # 1. on 模式：真实实例化 SignalPipeline，必须触发 logger.warning
    cfg_on = PipelineConfig(quote_mode="rpc", local2_word_boundary_steps="on")
    with patch("tools.shadow.pipeline.logger.warning") as mock_warn:
        SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg_on)
        assert mock_warn.called, "SignalPipeline should log a warning when quote_mode=rpc and local2_word_boundary_steps=on"
        warn_msgs = [call.args[0] for call in mock_warn.call_args_list if call.args]
        assert any("该开关只影响 local2 报价与 local prescreen 估算" in m for m in warn_msgs), (
            f"Warning message did not match expected phrasing: {warn_msgs}"
        )

    # 2. off 模式：真实实例化 SignalPipeline，不得发出该告警
    cfg_off = PipelineConfig(quote_mode="rpc", local2_word_boundary_steps="off")
    with patch("tools.shadow.pipeline.logger.warning") as mock_warn_off:
        SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg_off)
        warn_msgs_off = [call.args[0] for call in mock_warn_off.call_args_list if call.args]
        assert not any("该开关只影响 local2 报价与 local prescreen 估算" in m for m in warn_msgs_off)


# ===========================================================================
# 7. 复审对抗变异覆盖测试：K21（off 缺失 ts 仍报价）与 K22（on 模式无效 ts 守卫）
# ===========================================================================

def test_k21_off_mode_unresolvable_tick_spacing_still_quotes():
    """
    K21: off 模式下，当 window.tick_spacing 与 pool_meta 均缺失/为 0 时，
    必须保持回退至 tick_spacing=1 并正常报价，而不是像 on 模式那样 fail-closed。
    若变异体在 off 模式也 fail-closed，此测试失败。
    """
    p = refswap.sqrt_ratio_at_tick(0)
    state = PoolState(
        pool="0x1111", venue="v3", pair=("0xaa", "0xbb"), price=1.0,
        block_number=1, tx_hash="0x0", log_index=0,
        updated_local_monotonic_ns=1, updated_wall_utc=1.0,
        sqrt_price_x96=p, tick=0, liquidity=10**18,
    )
    win = LocalTickWindow(
        ticks={-500: 10**18, 500: -10**18},
        min_observed_tick=-2000,
        max_observed_tick=2000,
        tick_spacing=0,  # window 无有效 tick_spacing
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=p,
        tick=0,
        liquidity=10**18,
    )
    meta = {"pool": "0x1111", "token0": "0xaa", "token1": "0xbb", "fee": 500, "is_v3": True, "is_v4": False}
    # word_boundary_steps=False (off 模式)
    res = _quote_one_leg(
        meta,
        state,
        {"0x1111": win},
        "0xaa",
        1000,
        None,
        None,
        word_boundary_steps=False,
    )
    assert res.ok is True, f"off mode should succeed but got: {res.reason}"
    assert res.reason == "OK"


def test_k22_quote_leg_v3_v4_on_mode_invalid_tick_spacing_fails_closed():
    """
    K22: 纵深防御测试：直接调用 quote_leg_v3_v4 时，若开启 word_boundary_steps=True，
    而 tick_spacing 为 0 或 None，必须 fail-closed 返回 INVALID_TICK_SPACING。
    若变异体移除了此守卫，此测试失败。
    """
    p = refswap.sqrt_ratio_at_tick(0)
    win = LocalTickWindow(
        ticks={0: 10**18},
        min_observed_tick=-1000,
        max_observed_tick=1000,
        tick_spacing=60,
        fee_pips=500,
        initialized=True,
        init_reason="OK",
        sqrt_price_x96=p,
        tick=0,
        liquidity=10**18,
    )
    for invalid_ts in [0, -1, None]:
        res = quote_leg_v3_v4(
            p, 0, 10**18, 500, invalid_ts, win, True, 10**15, word_boundary_steps=True
        )
        assert res.ok is False, f"Expected failure for tick_spacing={invalid_ts}, but got ok"
        assert res.reason == "INVALID_TICK_SPACING", f"Expected INVALID_TICK_SPACING for tick_spacing={invalid_ts}, got {res.reason}"

