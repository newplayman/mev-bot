import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from tools.shadow.w3leg_node_adapter import (
    HostGuardrail,
    PoolGetterBudget,
    PoolStateSnapshot,
    DynamicTickRangeCalculator,
    ThreePoolConsistencyGate,
    CandidatePhaseTimingRecord,
)


def test_host_guardrail_disk_and_p4():
    # 1. 正常情况
    g_ok = HostGuardrail(mock_disk_used_pct=40.0, mock_nice_level=19, p4_window_active=False)
    passed, reason = g_ok.check_all()
    assert passed is True
    assert reason == "GUARDRAILS_PASSED"

    # 2. 根盘超 85% 刚性拦截
    g_disk = HostGuardrail(mock_disk_used_pct=85.1, mock_nice_level=19, p4_window_active=False)
    passed, reason = g_disk.check_all()
    assert passed is False
    assert "DISK_CAPACITY_EXCEEDED" in reason

    # 3. P4 窗口避让拦截
    g_p4 = HostGuardrail(mock_disk_used_pct=40.0, mock_nice_level=19, p4_window_active=True)
    passed, reason = g_p4.check_all()
    assert passed is False
    assert "P4_WINDOW_ACTIVE" in reason


def test_poolgetter_budget_limits():
    budget = PoolGetterBudget(max_qps=3, max_calls_per_block=2, max_pools_per_batch=10)

    # 批大小超限
    ok, reason = budget.record_call(block_number=100, pool_count=11, now_s=1000.0)
    assert ok is False
    assert "EXCEEDED_BATCH_SIZE" in reason

    # 正常调用 1
    ok, _ = budget.record_call(block_number=100, pool_count=5, now_s=1000.0)
    assert ok is True

    # 正常调用 2
    ok, _ = budget.record_call(block_number=100, pool_count=5, now_s=1000.1)
    assert ok is True

    # 同块第 3 次调用超限
    ok, reason = budget.record_call(block_number=100, pool_count=5, now_s=1000.2)
    assert ok is False
    assert "EXCEEDED_BLOCK_CALL_BUDGET" in reason

    # 换块后恢复
    ok, _ = budget.record_call(block_number=101, pool_count=5, now_s=1000.3)
    assert ok is True

    # QPS 超限 (1 秒内超过 3 次调用: 1000.0, 1000.1, 1000.3, 第4次在 1000.4)
    ok, reason = budget.record_call(block_number=101, pool_count=5, now_s=1000.4)
    assert ok is False
    assert "EXCEEDED_QPS_BUDGET" in reason


def test_dynamic_tick_range_model():
    # 模拟一个 V3 池：当前 tick = 1000, 流动性很大
    # 小额输入: 10^17 (0.1 token) -> 对应 span 极小
    req_min, req_max, delta = DynamicTickRangeCalculator.calculate_required_tick_span(
        amount_in=10**17,
        liquidity=10**22,
        sqrt_price_x96=79228162514264337593543950336,  # 1.0
        current_tick=1000,
    )
    assert delta <= 10
    assert req_min >= 990
    assert req_max <= 1010

    state = PoolStateSnapshot(
        pool_id="0xpool_v3",
        block_number=200,
        block_hash="0xhash200",
        pool_type="V3",
        token0="0xt0",
        token1="0xt1",
        sqrt_price_x96=79228162514264337593543950336,
        tick=1000,
        liquidity=10**22,
        initialized_ticks={950, 1050},  # 虽只有 2 个 tick，但覆盖了 [990, 1010]
    )

    # 验证不需要硬编码 >= 120 ticks，只要覆盖了必要区间即判定通过！
    passed, _, _, reason = DynamicTickRangeCalculator.verify_tick_coverage(state, amount_in=10**17)
    assert passed is True
    assert "TICK_COVERAGE_SUFFICIENT" in reason

    # 如果输入金额剧增至 10^24，所需 span 极大，超出 [950, 1050]
    passed_large, r_min, r_max, reason_large = DynamicTickRangeCalculator.verify_tick_coverage(state, amount_in=10**24)
    assert passed_large is False
    assert "INSUFFICIENT_TICKS" in reason_large


def test_three_pool_consistency_gate_and_reorg():
    gate = ThreePoolConsistencyGate(
        guardrail=HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19),
        budget=PoolGetterBudget(),
    )

    # 1. 接收 canonical block 500
    ok, _ = gate.process_new_head(500, "0xhash500", "0xhash499", 1000000)
    assert ok is True

    # 更新三个池状态绑定在 0xhash500
    p1 = "0xpool1"
    p2 = "0xpool2"
    p3 = "0xpool3"
    gate.update_pool_from_event(p1, 500, "0xhash500", "V2", "0xa", "0xb", reserve0=1000, reserve1=1000)
    gate.update_pool_from_event(p2, 500, "0xhash500", "V2", "0xb", "0xc", reserve0=1000, reserve1=1000)
    gate.update_pool_from_event(p3, 500, "0xhash500", "V2", "0xc", "0xa", reserve0=1000, reserve1=1000)

    # 2. 评估三池同 hash 环路 -> 通过
    passed, status, meta = gate.evaluate_three_leg_gate([p1, p2, p3], amount_in=1000)
    assert passed is True
    assert status == "ELIGIBLE"
    assert meta["all_hashes_matched"] is True

    # 3. 推进区块 501，只有 p1 有新事件，p2 和 p3 从父块继承
    ok, _ = gate.process_new_head(501, "0xhash501", "0xhash500", 2000000)
    assert ok is True
    gate.update_pool_from_event(p1, 501, "0xhash501", "V2", "0xa", "0xb", reserve0=1050, reserve1=950)

    # 检查 p2 和 p3 是否被继承到 0xhash501
    assert gate.pool_states[p2].block_hash == "0xhash501"
    assert gate.pool_states[p2].inherited_from_parent is True
    assert gate.pool_states[p2].inheritance_depth == 1

    # 再次评估 -> 三池同处于 0xhash501，通过
    passed, status, _ = gate.evaluate_three_leg_gate([p1, p2, p3], amount_in=1000)
    assert passed is True
    assert status == "ELIGIBLE"

    # 4. 模拟跨 Hash 错误：若强制将 p3 的 hash 改为残留的 0xhash500
    gate.pool_states[p3].block_hash = "0xhash500"
    passed, status, meta = gate.evaluate_three_leg_gate([p1, p2, p3], amount_in=1000)
    assert passed is False
    assert status == "INCONSISTENT_BLOCK_HASH"
    assert "0xhash500 != expected 0xhash501" in meta["failure_reason"]

    # 5. 测试 Reorg 探测
    # 若接收 502 但其 parentHash != 0xhash501
    ok, reason = gate.process_new_head(502, "0xfork502", "0xwrong_parent", 3000000)
    assert ok is False
    assert "REORG_DETECTED" in reason
