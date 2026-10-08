#!/usr/bin/env python3
"""test_t070_healthdwell.py

针对 tools/chain_census/t070_healthdwell.py 的完整单元测试与端到端回归套件。
覆盖要求：
  - irregularsampling（不规则采样间隔与大间隔gap处理）
  - stale1s（快照年龄超过1秒及区间中途超期截断）
  - boolhealthy（强类型布尔校验，拒绝数字/伪装布尔）
  - stringfalse（字符串"false"/"true"伪装严格拒绝入UNKNOWN）
  - nonmonotone（非单调逆序时钟样本）
  - durationconservation（时间加权停留积分时间守恒律验证）
  - readerror（文件读取错误保持UNKNOWN隔离）
  - terminalunknown（终端样本end-tail排除，不外推持续时间）
  - P4pause（P4暂停标志强制UNHEALTHY）
  - transientguardneverweakens（瞬时滞后绝不削弱基础守门，日志失败等必拦截）
  - fresh logs structured（结构化日志正常与异常校验）
  - actualwholeinput（全量真实718行观测数据评估）
  - degenerate_detection（退化场景自动识别并隔离）
"""
import math
from pathlib import Path
import pytest

from tools.chain_census.t070_healthdwell import (
    DEFAULT_MAX_SAMPLE_INTERVAL_S,
    DEFAULT_MAX_SNAPSHOT_AGE_S,
    analyze_health_samples,
    compute_time_weighted_dwell,
    parse_sample_row,
)


def _make_base_healthy_sample(epoch: float, wall: float, gap: int = 0, wait_s: float = 0.0) -> dict:
    """构建标准健康快照样本的辅助工厂函数。"""
    return {
        "sampled_epoch": epoch,
        "health": {
            "timestamp_wall": wall,
            "timestamp_monotonic": epoch - 1000.0,
            "healthy": True,
            "fail_closed": False,
            "status": "ALIGNED_HEALTHY" if gap <= 0 else "TRANSIENT_LAG_HEALTHY",
            "verdict_reason": "ok",
            "raw_metrics": {
                "head_gap_blocks": gap,
                "oldest_unreached_wait_s": wait_s,
                "feed_age_s": 0.05,
                "node_age_s": 0.05,
            },
            "optional_node_log": {
                "configured": True,
                "file_present": True,
                "parsed": True,
                "healthy": True,
                "age_s": 1.0,
                "reason": "log_ok",
            },
            "p4_pause_detected": False,
        },
    }


def test_boolhealthy_and_type_safety():
    """验证强类型布尔校验：拒绝 int(1)/float(1.0) 伪装 healthy。"""
    # 正常 bool
    sample_normal = _make_base_healthy_sample(100.0, 100.0)
    rec_normal = parse_sample_row(sample_normal, 0)
    assert rec_normal.classification == "ALIGNED"
    assert rec_normal.healthy_raw is True

    # 伪装数字 1
    sample_fake_num = _make_base_healthy_sample(100.0, 100.0)
    sample_fake_num["health"]["healthy"] = 1
    rec_fake_num = parse_sample_row(sample_fake_num, 1)
    # 数字 1 虽然在 Python 中是 1，但 type(1) is int，不是 bool！
    assert rec_fake_num.classification == "UNKNOWN"
    assert any("INVALID_HEALTHY_TYPE" in r for r in rec_fake_num.reasons)


def test_string_false_and_string_true():
    """验证字符串 'false' 或 'true' 必须被类型拒绝并归为 UNKNOWN。"""
    sample_str_false = _make_base_healthy_sample(100.0, 100.0)
    sample_str_false["health"]["healthy"] = "false"
    rec = parse_sample_row(sample_str_false, 0)
    assert rec.classification == "UNKNOWN"
    assert any("INVALID_HEALTHY_TYPE" in r for r in rec.reasons)

    sample_str_fc = _make_base_healthy_sample(100.0, 100.0)
    sample_str_fc["health"]["fail_closed"] = "true"
    rec_fc = parse_sample_row(sample_str_fc, 1)
    assert rec_fc.classification == "UNKNOWN"
    assert any("INVALID_FAIL_CLOSED_TYPE" in r for r in rec_fc.reasons)


def test_sampled_epoch_non_finite_or_bool():
    """验证 sampled_epoch 为 NaN、Inf 或 bool 时被拒绝归为 UNKNOWN。"""
    rec_nan = parse_sample_row({"sampled_epoch": float("nan")}, 0)
    assert rec_nan.classification == "UNKNOWN"
    assert not rec_nan.is_valid_type

    rec_bool = parse_sample_row({"sampled_epoch": True}, 1)
    assert rec_bool.classification == "UNKNOWN"
    assert not rec_bool.is_valid_type


def test_read_error_preserved_as_unknown():
    """验证读取错误（如 FileNotFoundError）保留为 UNKNOWN。"""
    rec = parse_sample_row({"sampled_epoch": 100.0, "read_error": "FileNotFoundError"}, 0)
    assert rec.classification == "UNKNOWN"
    assert rec.read_error == "FileNotFoundError"
    assert any("READ_ERROR:FileNotFoundError" in r for r in rec.reasons)


def test_stale_1s_snapshot():
    """验证快照年龄超过 1.0s 时识别为陈旧并归为 UNKNOWN。"""
    # 采样时间 102.5，快照时间 101.0 -> snapshot_age = 1.5s > 1.0s
    sample = _make_base_healthy_sample(102.5, 101.0)
    rec = parse_sample_row(sample, 0)
    assert rec.classification == "UNKNOWN"
    assert any("STALE_SNAPSHOT" in r for r in rec.reasons)


def test_p4_pause_guard():
    """验证 P4 暂停标志触发时强制归为 UNHEALTHY，绝不降级。"""
    sample = _make_base_healthy_sample(100.0, 100.0)
    sample["health"]["p4_pause_detected"] = True
    rec = parse_sample_row(sample, 0)
    assert rec.classification == "UNHEALTHY"
    assert any("P4_PAUSE_DETECTED" in r for r in rec.reasons)
    assert not rec.hypothetical_admit_strict
    assert not rec.hypothetical_admit_threshold


def test_fresh_logs_structured():
    """验证结构化节点日志健康检查：配置了日志但 healthy=False 必归为 UNHEALTHY。"""
    sample = _make_base_healthy_sample(100.0, 100.0)
    sample["health"]["optional_node_log"]["healthy"] = False
    sample["health"]["optional_node_log"]["reason"] = "configured_log_empty_fail_closed"
    rec = parse_sample_row(sample, 0)
    assert rec.classification == "UNHEALTHY"
    assert any("NODE_LOG_UNHEALTHY" in r for r in rec.reasons)


def test_transient_guard_never_weakens():
    """验证瞬时抖动守门绝不削弱：即使 head_gap > 0 且 oldest_wait <= 1s，若持续滞后超期或日志失败，仍为 UNHEALTHY。"""
    # 正常瞬时抖动
    s_normal_transient = _make_base_healthy_sample(100.0, 100.0, gap=2, wait_s=0.5)
    r1 = parse_sample_row(s_normal_transient, 0)
    assert r1.classification == "TRANSIENT"
    assert not r1.hypothetical_admit_strict
    assert r1.hypothetical_admit_threshold

    # head_gap > 0 但 oldest_wait > 1.0s -> 超出持续门限，必须判定为 UNHEALTHY
    s_sustained = _make_base_healthy_sample(100.0, 100.0, gap=2, wait_s=1.2)
    r2 = parse_sample_row(s_sustained, 1)
    assert r2.classification == "UNHEALTHY"
    assert any("SUSTAINED_BEHIND" in r for r in r2.reasons)

    # head_gap > 0 且 oldest_wait <= 1.0s，但 node log 失败 -> 必须判定为 UNHEALTHY
    s_log_fail = _make_base_healthy_sample(100.0, 100.0, gap=1, wait_s=0.2)
    s_log_fail["health"]["optional_node_log"]["healthy"] = False
    r3 = parse_sample_row(s_log_fail, 2)
    assert r3.classification == "UNHEALTHY"


def test_irregular_sampling_and_gap():
    """验证不规则采样与大间隔 gap 处理：
    采样间隔 <= 1.0s 维持左端点状态；> 1.0s 时判定为采样间隙 GAP，整段进入 UNKNOWN。
    """
    samples = [
        _make_base_healthy_sample(100.0, 100.0),
        _make_base_healthy_sample(100.25, 100.25),
        # 产生一个 1.5s 的大间隙（> 1.0s）
        _make_base_healthy_sample(101.75, 101.75),
        _make_base_healthy_sample(102.00, 102.00),
    ]
    res = analyze_health_samples(samples, min_samples=2)
    assert not res["degeneration"]["is_degenerate"]
    # 间隙时长为 101.75 - 100.25 = 1.5s
    assert math.isclose(res["durations_s"]["gap_s"], 1.5, abs_tol=1e-4)
    # 总跨度为 102.00 - 100.0 = 2.0s
    assert math.isclose(res["duration_conservation"]["total_interval_span_s"], 2.0, abs_tol=1e-4)


def test_mid_interval_snapshot_expiration_truncation():
    """验证快照在区间中途陈旧超期时的精准截断：
    t_start = 100.0, t_end = 100.8 (delta = 0.8s <= 1.0s)。
    但是快照 wall_ts = 99.5，快照在 100.5 时刻达到 1.0s 上限！
    因此在 [100.0, 100.5] 的 0.5s 内快照新鲜（维持有效状态）；
    在 [100.5, 100.8] 的 0.3s 内快照陈旧过期，进入 UNKNOWN！
    """
    samples = [
        _make_base_healthy_sample(100.0, 99.5),   # age at start = 0.5s <= 1.0s
        _make_base_healthy_sample(100.8, 100.8),  # 采样点2
        _make_base_healthy_sample(101.0, 101.0),  # 采样点3
    ]
    res = analyze_health_samples(samples, min_samples=2)
    # 区间0跨度 0.8s，其中有效 0.5s，超期 0.3s
    assert math.isclose(res["durations_s"]["stale_expired_s"], 0.3, abs_tol=1e-4)
    assert res["duration_conservation"]["conserved"]


def test_non_monotone_sampled_epoch():
    """验证非单调乱序采样点（delta_t <= 0）时标记并不破坏统计守恒。"""
    samples = [
        _make_base_healthy_sample(100.0, 100.0),
        _make_base_healthy_sample(99.0, 99.0),   # 逆序 (99 - 100 = -1.0s <= 0)
        _make_base_healthy_sample(101.0, 101.0), # 101 - 99 = 2.0s > 1.0s (GAP)
    ]
    res = analyze_health_samples(samples, min_samples=2)
    # 正确识别非单调区间并记录
    assert res["clock_and_jitter_boundary"]["non_monotonic_intervals_count"] == 1


def test_terminal_unknown_no_forward_extrapolation():
    """验证终端样本 end-tail 不向前外推，总积分时长严格等于 t_last - t_first。"""
    samples = [
        _make_base_healthy_sample(10.0, 10.0),
        _make_base_healthy_sample(11.0, 11.0),
    ]
    res = analyze_health_samples(samples)
    assert math.isclose(res["duration_conservation"]["total_interval_span_s"], 1.0, abs_tol=1e-4)
    assert math.isclose(res["duration_conservation"]["sum_of_durations_s"], 1.0, abs_tol=1e-4)


def test_duration_conservation_law():
    """验证时间守恒律：在混合场景下，各分项持续时间之和严格等于总物理区间跨度。"""
    samples = [
        _make_base_healthy_sample(100.0, 100.0, gap=0),       # ALIGNED
        _make_base_healthy_sample(100.3, 100.3, gap=1, wait_s=0.2), # TRANSIENT
        _make_base_healthy_sample(100.7, 100.7, gap=5, wait_s=1.5), # UNHEALTHY (sustained behind)
        {"sampled_epoch": 101.0, "read_error": "TimeoutError"},     # UNKNOWN
        _make_base_healthy_sample(102.5, 102.5, gap=0),       # GAP (> 1.0s)
        _make_base_healthy_sample(103.0, 103.0, gap=0),       # ALIGNED
    ]
    res = analyze_health_samples(samples)
    assert res["duration_conservation"]["conserved"]
    diff = res["duration_conservation"]["difference_s"]
    assert diff < 1e-5


def test_degenerate_detection():
    """验证退化场景（样本数过小或分母为0）显式标识 DEGENERATE 并排除出总判决。"""
    # 样本数只有 2，小于 5
    samples = [
        _make_base_healthy_sample(10.0, 10.0),
        _make_base_healthy_sample(10.5, 10.5),
    ]
    res = analyze_health_samples(samples, min_samples=5)
    assert res["degeneration"]["is_degenerate"]
    assert any("total_samples_too_small" in r for r in res["degeneration"]["reasons"])
    assert "DEGENERATE" in res["dynamic_verdict"]


def test_actual_whole_input_evaluation():
    """端到端回归测试：如果存在实际供给的 718 条观测数据，进行全量评估断言。"""
    actual_path = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health_samples.jsonl"
    )
    if not actual_path.exists():
        pytest.skip(f"Actual input {actual_path} not supplied, skipping whole input test")

    import json
    lines = []
    with open(actual_path, "r", encoding="utf-8") as f:
        for line in f:
            lines.append(json.loads(line))

    assert len(lines) == 718, f"Expected exactly 718 lines in actual T069 observation, got {len(lines)}"

    res = analyze_health_samples(lines)

    # 1. 退化检查
    assert not res["degeneration"]["is_degenerate"]

    # 2. 计数断言
    assert res["counts"]["total"] == 718
    assert res["counts"]["valid_denominator"] == 709
    assert res["counts"]["aligned"] == 609
    assert res["counts"]["transient"] == 8
    assert res["counts"]["unhealthy"] == 92
    assert res["counts"]["unknown"] == 9
    assert res["counts"]["sub_categories"]["read_error"] == 1
    assert res["counts"]["sub_categories"]["degenerate"] == 8

    # 3. 时间守恒断言
    assert res["duration_conservation"]["conserved"]
    assert res["duration_conservation"]["difference_s"] < 1e-4

    # 4. 时长断言
    assert math.isclose(res["durations_s"]["aligned_s"], 152.4972, abs_tol=1e-2)
    assert math.isclose(res["durations_s"]["transient_s"], 2.0069, abs_tol=1e-2)
    assert math.isclose(res["durations_s"]["unhealthy_s"], 22.8939, abs_tol=1e-2)

    # 5. 假想准入对比断言
    assert res["hypothetical_comparison"]["deltas"]["delta_count"] == 8
    assert math.isclose(res["hypothetical_comparison"]["deltas"]["delta_dwell_duration_s"], 2.0069, abs_tol=1e-2)

    # 6. 动态结论组装断言
    verdict = res["dynamic_verdict"]
    assert "有效观测总时长=" in verdict
    assert "完全对齐（ALIGNED）驻留时长=152.497s" in verdict
    assert "瞬时抖动（TRANSIENT）驻留时长=2.007s" in verdict
    assert "非健康（UNHEALTHY）驻留时长=22.894s" in verdict
    assert "符合守恒律" in verdict
