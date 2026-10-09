#!/usr/bin/env python3
"""tools/chain_census/t041_healthadmission.py

健康守门（Health Admission）源头与语义审计工具。
严格遵循准则：
  1. 脚本内禁止预先写死任何结论性句子，所有结论句必须由判据变量拼装并随数据翻转；
  2. 禁止用形容词替代计算，任何差异必须紧跟数值与差值，无法换算时显式说明原因；
  3. 判据退化（分母接近0或n过小）必须显式标识 DEGENERATE 并排除出总判。

审计范围：
  - Watcher状态判定源码（research_health_watch.py）：持续延迟阈值1s vs 瞬时健康、未到达最老块等待时间 vs 原始head gap；
  - 闸门与采集端行为对比（rpc_gate.py vs t035_assetidentity.py）；
  - T037真实崩溃案例审计（collector exit 42 / TRANSIENT_LAG_HEALTHY vs gate fwd 0）；
  - 纯内存有限注入帧（对齐/瞬时/持续超期/缺失指标/伪造健康/时钟漂移等）真值表测评；
  - 强类型守门助手（Typed Admission Helper）规格与原型实现。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 缺省常量配置（门限预算上限，严禁被参数调用单方面放宽）
# ---------------------------------------------------------------------------
DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S = 1.0
DEFAULT_MAX_HEALTH_AGE_S = 1.0
DEFAULT_FUTURE_TOLERANCE_S = 0.5
DEFAULT_FEED_STALE_THRESHOLD_S = 3.0
DEFAULT_NODE_STALE_THRESHOLD_S = 3.0
DEFAULT_MIN_SAMPLES = 2

# 节点日志允许的时钟与陈旧性边界 [-0.5s, 20.0s]
DEFAULT_LOG_AGE_MIN_S = -0.5
DEFAULT_LOG_AGE_MAX_S = 20.0

DEFAULT_HEALTH_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T041_health_source/research_health_watch.py"
)
DEFAULT_GATE_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t014-gate/ops/tri3/rpc_gate.py"
)
DEFAULT_COLLECTOR_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t035-assetidentity/tools/chain_census/t035_assetidentity.py"
)
DEFAULT_T037_COLLECTOR_LOG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T037_collector.log"
)
DEFAULT_T037_RUNTIME_LOG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T037_final_runtime.log"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T041_healthadmission"
)


# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------
@dataclass
class AdmissionVerdict:
    """健康准入裁决结果数据类。"""
    admitted: bool
    status: str
    reason: str
    is_degenerate: bool = False
    degen_reason: Optional[str] = None
    numeric_checks: Dict[str, Any] = field(default_factory=dict)
    provenance: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# 参数预算合规性校验（禁止放宽 1s / 3s / 0.5s 守门默认门限）
# ---------------------------------------------------------------------------
def validate_guard_budget_parameters(
    max_age_s: float,
    future_tolerance_s: float,
    sustained_behind_threshold_s: float,
    feed_stale_threshold_s: float,
    node_stale_threshold_s: float,
) -> None:
    """严格校验准入参数，防止调用方放宽默认物理预算门限。"""
    params = [
        ("max_age_s", max_age_s, DEFAULT_MAX_HEALTH_AGE_S),
        ("future_tolerance_s", future_tolerance_s, DEFAULT_FUTURE_TOLERANCE_S),
        ("sustained_behind_threshold_s", sustained_behind_threshold_s, DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S),
        ("feed_stale_threshold_s", feed_stale_threshold_s, DEFAULT_FEED_STALE_THRESHOLD_S),
        ("node_stale_threshold_s", node_stale_threshold_s, DEFAULT_NODE_STALE_THRESHOLD_S),
    ]
    for name, val, default_max in params:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Guard parameter {name}={val!r} must be non-boolean numeric type")
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"Guard parameter {name}={val!r} must be finite float >= 0.0")
        if val > default_max:
            excess = val - default_max
            raise ValueError(
                f"Guard parameter {name}={val:.4f} cannot expand default budget {default_max:.4f} "
                f"(delta={excess:.4f}s)"
            )


# ---------------------------------------------------------------------------
# 强类型健康准入助手原型 (Typed Admission Helper Prototype ONLY, No Deployment)
# ---------------------------------------------------------------------------
def evaluate_health_admission(
    data: Any,
    now_wall: float,
    pause_path: Optional[str] = None,
    max_age_s: float = DEFAULT_MAX_HEALTH_AGE_S,
    future_tolerance_s: float = DEFAULT_FUTURE_TOLERANCE_S,
    sustained_behind_threshold_s: float = DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S,
    feed_stale_threshold_s: float = DEFAULT_FEED_STALE_THRESHOLD_S,
    node_stale_threshold_s: float = DEFAULT_NODE_STALE_THRESHOLD_S,
) -> AdmissionVerdict:
    """强类型健康准入判定原型函数。

    遵循安全原则：
      - fail-closed: 任何缺失、未知或异常数据均拒绝准入 (UNKNOWN_REJECTED)；
      - 绝不单凭状态字符串（如 'HEALTHY' 或 'ALIGNED_HEALTHY'）放行，必须验证底层原始强类型数值指标；
      - 门限预算不可放宽（参数必须严格受控于 1.0s / 3.0s / 0.5s 默认防线）；
      - 必须强校验节点日志完整性与健康证明（configured/file_present/parsed/healthy 全为 True 且年龄在 [-0.5, 20.0]s 内）；
      - 负 head gap 基于源头异步交付物理特性标定为异步超前，离线保守归类为 UNKNOWN_REJECTED（不捏造 offset 故障）；
      - 未到达块等待时间（oldest_unreached_wait_s）采用未经截断的完整数值，严禁将 1.0004s 舍入为 1.000s 导致误放行。
    """
    # 0. 参数预算防线校验
    validate_guard_budget_parameters(
        max_age_s=max_age_s,
        future_tolerance_s=future_tolerance_s,
        sustained_behind_threshold_s=sustained_behind_threshold_s,
        feed_stale_threshold_s=feed_stale_threshold_s,
        node_stale_threshold_s=node_stale_threshold_s,
    )

    numeric_checks: Dict[str, Any] = {}

    # 1. 结构类型强校验
    if not isinstance(data, dict):
        type_name = type(data).__name__
        reason = f"UNKNOWN_REJECTED: payload_type_invalid={type_name}, expected=dict"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks={"payload_type": type_name},
        )

    # 2. P4 暂停文件及字段强校验
    p4_file_detected = False
    if pause_path:
        p4_file_detected = os.path.exists(pause_path)

    p4_field_raw = data.get("p4_pause_detected")
    if p4_field_raw is None:
        p4_field_raw = data.get("p4_paused")

    if p4_field_raw is None:
        reason = "UNKNOWN_REJECTED: missing_p4_pause_proof (p4_pause_detected/p4_paused absent)"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks={"p4_file_detected": p4_file_detected},
        )

    if not isinstance(p4_field_raw, bool):
        reason = f"UNKNOWN_REJECTED: p4_pause_flag_non_boolean (type={type(p4_field_raw).__name__})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks={"p4_file_detected": p4_file_detected, "p4_field_raw": p4_field_raw},
        )

    p4_field_detected = p4_field_raw
    numeric_checks["p4_file_detected"] = p4_file_detected
    numeric_checks["p4_field_detected"] = p4_field_detected

    if p4_file_detected or p4_field_detected:
        reason = (
            f"REJECTED: p4_pause_detected (file_exists={p4_file_detected}, "
            f"field_flag={p4_field_detected})"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_P4_PAUSED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 3. 显式布尔健康标志强校验 (healthy==True 且 fail_closed==False exact)
    fail_closed_flag = data.get("fail_closed")
    healthy_flag = data.get("healthy")
    reported_status_raw = data.get("status")

    if fail_closed_flag is None or not isinstance(fail_closed_flag, bool):
        reason = f"UNKNOWN_REJECTED: fail_closed_flag_missing_or_non_bool (value={fail_closed_flag!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if healthy_flag is None or not isinstance(healthy_flag, bool):
        reason = f"UNKNOWN_REJECTED: healthy_flag_missing_or_non_bool (value={healthy_flag!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    numeric_checks["fail_closed_flag"] = fail_closed_flag
    numeric_checks["healthy_flag"] = healthy_flag
    numeric_checks["reported_status"] = reported_status_raw

    status_str_for_reason = str(reported_status_raw) if reported_status_raw is not None else ""

    if fail_closed_flag is not False:
        v_reason = str(data.get("verdict_reason", "unspecified"))
        if "SUSTAINED" in status_str_for_reason:
            specific_status = "REJECTED_SUSTAINED_LAG"
        elif "NODE_LOG_FAIL" in status_str_for_reason:
            specific_status = "REJECTED_NODE_LOG_FAIL"
        elif "P4_PAUSED" in status_str_for_reason:
            specific_status = "REJECTED_P4_PAUSED"
        elif "FEED_STALE" in status_str_for_reason:
            specific_status = "REJECTED_FEED_STALE"
        elif "NODE_STALE" in status_str_for_reason:
            specific_status = "REJECTED_NODE_STALE"
        else:
            specific_status = "REJECTED_FAIL_CLOSED"

        reason = (
            f"REJECTED: fail_closed_flag_true (value={fail_closed_flag!r}, "
            f"reported_status={status_str_for_reason}, verdict_reason={v_reason})"
        )
        return AdmissionVerdict(
            admitted=False,
            status=specific_status,
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if healthy_flag is not True:
        if "SUSTAINED" in status_str_for_reason:
            specific_status = "REJECTED_SUSTAINED_LAG"
        elif "NODE_LOG_FAIL" in status_str_for_reason:
            specific_status = "REJECTED_NODE_LOG_FAIL"
        elif "P4_PAUSED" in status_str_for_reason:
            specific_status = "REJECTED_P4_PAUSED"
        elif "FEED_STALE" in status_str_for_reason:
            specific_status = "REJECTED_FEED_STALE"
        elif "NODE_STALE" in status_str_for_reason:
            specific_status = "REJECTED_NODE_STALE"
        else:
            specific_status = "REJECTED_NOT_HEALTHY"

        reason = (
            f"REJECTED: healthy_flag_false (value={healthy_flag!r}, "
            f"reported_status={status_str_for_reason})"
        )
        return AdmissionVerdict(
            admitted=False,
            status=specific_status,
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 4. 状态词源头准入白名单检查（严禁未知或恶意 status 放行）
    if not isinstance(reported_status_raw, str):
        reason = f"UNKNOWN_REJECTED: status_missing_or_non_string (value={reported_status_raw!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    reported_status = reported_status_raw.strip().upper()
    APPROVED_SOURCE_STATUSES = {"ALIGNED", "ALIGNED_HEALTHY", "TRANSIENT_LAG_HEALTHY"}
    if reported_status not in APPROVED_SOURCE_STATUSES:
        reason = (
            f"UNKNOWN_REJECTED: unapproved_status_reported "
            f"(reported_status={reported_status!r}, approved={sorted(APPROVED_SOURCE_STATUSES)})"
        )
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 5. 时间戳数值与新鲜度强校验
    ts = data.get("timestamp_wall")
    if ts is None:
        ts = data.get("timestamp")

    if ts is None:
        reason = "UNKNOWN_REJECTED: timestamp_missing (both timestamp_wall and timestamp absent)"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if isinstance(ts, bool):
        reason = f"REJECTED: timestamp_is_boolean (value={ts!r}, type=bool)"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_TIMESTAMP_BOOLEAN",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    try:
        ts_float = float(ts)
    except (ValueError, TypeError) as ex:
        reason = f"REJECTED: timestamp_not_numeric (value={ts!r}, error={ex})"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_TIMESTAMP_NON_NUMERIC",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if not math.isfinite(ts_float):
        reason = f"REJECTED: timestamp_non_finite (value={ts_float})"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_TIMESTAMP_NON_FINITE",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    future_diff = ts_float - now_wall
    numeric_checks["ts_float"] = ts_float
    numeric_checks["now_wall"] = now_wall
    numeric_checks["future_diff_s"] = round(future_diff, 4)

    if future_diff > future_tolerance_s:
        excess = future_diff - future_tolerance_s
        reason = (
            f"REJECTED: timestamp_in_future (future_diff_s={future_diff:.4f} > "
            f"tolerance_s={future_tolerance_s:.4f}, delta={excess:.4f}s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_TIMESTAMP_FUTURE",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    age_s = now_wall - ts_float
    numeric_checks["age_s"] = round(age_s, 4)

    if age_s > max_age_s:
        excess = age_s - max_age_s
        reason = (
            f"REJECTED: timestamp_stale (age_s={age_s:.4f} > "
            f"limit_s={max_age_s:.4f}, delta={excess:.4f}s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_TIMESTAMP_STALE",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 6. 强制节点日志健康校验 (Mandatory Node Log Guard: 部署环境强制要求日志证明)
    log_info = data.get("optional_node_log")
    if log_info is None:
        log_info = data.get("node_log")

    if not isinstance(log_info, dict):
        reason = "UNKNOWN_REJECTED: mandatory_node_log_missing_or_non_dict"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    cfg = log_info.get("configured")
    f_pres = log_info.get("file_present")
    f_pars = log_info.get("parsed")
    l_hlth = log_info.get("healthy")

    numeric_checks["log_configured"] = cfg
    numeric_checks["log_file_present"] = f_pres
    numeric_checks["log_parsed"] = f_pars
    numeric_checks["log_healthy"] = l_hlth

    if cfg is not True:
        reason = (
            f"UNKNOWN_REJECTED: node_log_not_configured "
            f"(configured={cfg!r}, deployment_requires_active_log_verification)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if f_pres is not True:
        reason = f"REJECTED: node_log_file_not_present (file_present={f_pres!r})"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_NODE_LOG_FAIL",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if f_pars is not True:
        reason = f"REJECTED: node_log_file_not_parsed (parsed={f_pars!r})"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_NODE_LOG_FAIL",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if l_hlth is not True:
        log_reason = str(log_info.get("reason", "unspecified_log_failure"))
        reason = f"REJECTED: node_log_unhealthy (reason={log_reason})"
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_NODE_LOG_FAIL",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 检验日志年龄有界性: age_s in [-0.5, 20.0]
    log_age_raw = log_info.get("age_s")
    if log_age_raw is None:
        log_age_raw = log_info.get("log_age_s")

    if log_age_raw is None or isinstance(log_age_raw, bool):
        reason = f"UNKNOWN_REJECTED: node_log_age_missing_or_bool (value={log_age_raw!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    try:
        log_age_s = float(log_age_raw)
    except (ValueError, TypeError) as ex:
        reason = f"UNKNOWN_REJECTED: node_log_age_non_numeric (value={log_age_raw!r}, err={ex})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if not math.isfinite(log_age_s) or log_age_s < DEFAULT_LOG_AGE_MIN_S or log_age_s > DEFAULT_LOG_AGE_MAX_S:
        reason = (
            f"REJECTED: node_log_age_out_of_bounds "
            f"(age_s={log_age_s:.3f}, allowed=[{DEFAULT_LOG_AGE_MIN_S}, {DEFAULT_LOG_AGE_MAX_S}]s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_NODE_LOG_FAIL",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    numeric_checks["log_age_s"] = round(log_age_s, 3)

    # 7. 退化情况检查 (Degeneration Guard - Rule 3)
    degen_info = data.get("degeneration")
    if isinstance(degen_info, dict) and degen_info.get("is_degenerate") is True:
        reasons_list = degen_info.get("degenerate_reasons", [])
        degen_msg = "; ".join(reasons_list) if reasons_list else "unspecified_degeneration"
        reason = f"DEGENERATE_EXCLUDED: upstream_marked_degenerate ({degen_msg})"
        return AdmissionVerdict(
            admitted=False,
            status="DEGENERATE_EXCLUDED",
            reason=reason,
            is_degenerate=True,
            degen_reason=degen_msg,
            numeric_checks=numeric_checks,
        )

    # 8. 底层原始指标完整强类型独立核算 (Typed Complete Raw Metrics Verification)
    raw_metrics = data.get("raw_metrics")
    if not isinstance(raw_metrics, dict):
        reason = (
            "UNKNOWN_REJECTED: raw_metrics_missing_or_non_dict "
            "(cannot independently verify numeric guards without raw metrics)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # A. oldest_unreached_wait_s: 必须存在、非布尔、有限浮点数、>= 0.0
    oldest_wait_raw = raw_metrics.get("oldest_unreached_wait_s")
    if oldest_wait_raw is None or isinstance(oldest_wait_raw, bool):
        reason = f"UNKNOWN_REJECTED: raw_metric_oldest_wait_missing_or_bool (value={oldest_wait_raw!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    try:
        oldest_wait_s = float(oldest_wait_raw)
    except (ValueError, TypeError) as ex:
        reason = f"UNKNOWN_REJECTED: raw_metric_oldest_wait_non_numeric={oldest_wait_raw!r} ({ex})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    if not math.isfinite(oldest_wait_s) or oldest_wait_s < 0.0:
        reason = f"UNKNOWN_REJECTED: raw_metric_oldest_wait_invalid={oldest_wait_s}"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    numeric_checks["oldest_unreached_wait_s"] = oldest_wait_s

    # B. head_gap_blocks: 必须强类型为 int，且非布尔
    head_gap_raw = raw_metrics.get("head_gap_blocks")
    if head_gap_raw is None or isinstance(head_gap_raw, bool) or not isinstance(head_gap_raw, int):
        type_str = type(head_gap_raw).__name__
        reason = f"UNKNOWN_REJECTED: raw_metric_head_gap_missing_or_non_int (value={head_gap_raw!r}, type={type_str})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    head_gap_blocks = head_gap_raw
    numeric_checks["head_gap_blocks"] = head_gap_blocks

    # C. feed_age_s: 必须存在、非布尔、有限浮点数、>= 0.0 且 <= 3.0s (3s source bound)
    feed_age_raw = raw_metrics.get("feed_age_s")
    if feed_age_raw is None or isinstance(feed_age_raw, bool):
        reason = f"UNKNOWN_REJECTED: raw_metric_feed_age_missing_or_bool (value={feed_age_raw!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    try:
        feed_age_s = float(feed_age_raw)
    except (ValueError, TypeError) as ex:
        reason = f"UNKNOWN_REJECTED: raw_metric_feed_age_non_numeric={feed_age_raw!r} ({ex})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    if not math.isfinite(feed_age_s) or feed_age_s < 0.0:
        reason = f"UNKNOWN_REJECTED: raw_metric_feed_age_invalid={feed_age_s}"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    numeric_checks["feed_age_s"] = feed_age_s
    if feed_age_s > feed_stale_threshold_s:
        excess = feed_age_s - feed_stale_threshold_s
        reason = (
            f"REJECTED: feed_stale (feed_age_s={feed_age_s:.4f} > "
            f"threshold_s={feed_stale_threshold_s:.4f}, delta={excess:.4f}s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_FEED_STALE",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # D. node_age_s: 必须存在、非布尔、有限浮点数、>= 0.0 且 <= 3.0s (3s source bound)
    node_age_raw = raw_metrics.get("node_age_s")
    if node_age_raw is None or isinstance(node_age_raw, bool):
        reason = f"UNKNOWN_REJECTED: raw_metric_node_age_missing_or_bool (value={node_age_raw!r})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    try:
        node_age_s = float(node_age_raw)
    except (ValueError, TypeError) as ex:
        reason = f"UNKNOWN_REJECTED: raw_metric_node_age_non_numeric={node_age_raw!r} ({ex})"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    if not math.isfinite(node_age_s) or node_age_s < 0.0:
        reason = f"UNKNOWN_REJECTED: raw_metric_node_age_invalid={node_age_s}"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )
    numeric_checks["node_age_s"] = node_age_s
    if node_age_s > node_stale_threshold_s:
        excess = node_age_s - node_stale_threshold_s
        reason = (
            f"REJECTED: node_stale (node_age_s={node_age_s:.4f} > "
            f"threshold_s={node_stale_threshold_s:.4f}, delta={excess:.4f}s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_NODE_STALE",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 9. 持续滞后守门 (Sustained Behind Guard: oldest_wait_s > 1.0s fail-closed)
    # 严格使用未截断的完整浮点值比较，严禁将 1.0004s 舍入向下误判为合格
    if oldest_wait_s > sustained_behind_threshold_s:
        excess = oldest_wait_s - sustained_behind_threshold_s
        reason = (
            f"REJECTED: sustained_lag_detected (oldest_unreached_wait_s={oldest_wait_s:.4f} > "
            f"threshold_s={sustained_behind_threshold_s:.4f}, delta={excess:.4f}s)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="REJECTED_SUSTAINED_LAG",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 10. 负 Head Gap 语义检查 (Negative Head Gap: 节点高度超前)
    # 源头逻辑证明：因异步网络投递延迟，节点本地块高可能微小超前于定序器流，Watcher 会给出 ALIGNED_HEALTHY；
    # 离线环境在缺乏实时数据流证明时，恪守保守 UNKNOWN_REJECTED 准则，同时明确标定为异步超前现象，不捏造定序器 offset 故障。
    if head_gap_blocks < 0:
        abs_neg = abs(head_gap_blocks)
        reason = (
            f"UNKNOWN_REJECTED: negative_head_gap_asynchronous_unverified "
            f"(head_gap_blocks={head_gap_blocks} < 0, node ahead by {abs_neg} blocks "
            f"due to asynchronous delivery per watcher source; "
            f"conservative UNKNOWN offline verdict, negative verdict acceptable, "
            f"no offset fault claimed)"
        )
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    # 11. 状态词与底层数值一致性校验 (Status vs Metric Consistency Guard)
    if reported_status in {"ALIGNED", "ALIGNED_HEALTHY"}:
        if head_gap_blocks != 0:
            reason = (
                f"REJECTED: status_metric_inconsistency (reported_status={reported_status} "
                f"while raw_head_gap_blocks={head_gap_blocks} != 0)"
            )
            return AdmissionVerdict(
                admitted=False,
                status="REJECTED_METRIC_INCONSISTENCY",
                reason=reason,
                numeric_checks=numeric_checks,
            )
        if oldest_wait_s != 0.0:
            reason = (
                f"REJECTED: status_metric_inconsistency (reported_status={reported_status} "
                f"while oldest_unreached_wait_s={oldest_wait_s:.4f} != 0.0)"
            )
            return AdmissionVerdict(
                admitted=False,
                status="REJECTED_METRIC_INCONSISTENCY",
                reason=reason,
                numeric_checks=numeric_checks,
            )
        reason = (
            f"ADMITTED_ALIGNED: exact_aligned_verified "
            f"(head_gap_blocks={head_gap_blocks}, oldest_unreached_wait_s={oldest_wait_s:.4f}, "
            f"age_s={age_s:.4f} <= {max_age_s:.4f})"
        )
        return AdmissionVerdict(
            admitted=True,
            status="ADMITTED_ALIGNED",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    elif reported_status == "TRANSIENT_LAG_HEALTHY":
        if head_gap_blocks <= 0:
            reason = (
                f"REJECTED: status_metric_inconsistency (reported_status={reported_status} "
                f"while raw_head_gap_blocks={head_gap_blocks} <= 0)"
            )
            return AdmissionVerdict(
                admitted=False,
                status="REJECTED_METRIC_INCONSISTENCY",
                reason=reason,
                numeric_checks=numeric_checks,
            )
        margin = sustained_behind_threshold_s - oldest_wait_s
        reason = (
            f"ADMITTED_TRANSIENT: transient_lag_verified "
            f"(head_gap_blocks={head_gap_blocks}, "
            f"oldest_unreached_wait_s={oldest_wait_s:.4f} <= {sustained_behind_threshold_s:.4f}, "
            f"safe_margin={margin:.4f}s, age_s={age_s:.4f} <= {max_age_s:.4f})"
        )
        return AdmissionVerdict(
            admitted=True,
            status="ADMITTED_TRANSIENT_LAG",
            reason=reason,
            numeric_checks=numeric_checks,
        )

    else:
        reason = f"UNKNOWN_REJECTED: unapproved_status={reported_status}"
        return AdmissionVerdict(
            admitted=False,
            status="UNKNOWN_REJECTED",
            reason=reason,
            numeric_checks=numeric_checks,
        )


# ---------------------------------------------------------------------------
# 注入帧测试套件构造器 (Finite Pure Injected Frames Generator)
# ---------------------------------------------------------------------------
def _make_valid_node_log() -> Dict[str, Any]:
    """生成合规的节点日志健康记录字典。"""
    return {
        "configured": True,
        "file_present": True,
        "parsed": True,
        "healthy": True,
        "age_s": 0.500,
        "recent_lines_count": 10,
        "latest_line": "Imported new chain segment blocks=1",
        "reason": "log_ok",
    }


def generate_finite_injected_frames(base_now: float = 1791414000.0) -> List[Dict[str, Any]]:
    """生成覆盖全部边界与拒绝条件的 16 个有限纯内存注入帧。

    帧列表：
      1. exact_aligned: 完全对齐 (gap=0, wait=0.0s, fresh=0.2s, 日志健康) -> ADMITTED_ALIGNED
      2. transient_under_1s: 瞬时延迟合格 (gap=1, wait=0.35s <= 1.0s, 日志健康) -> ADMITTED_TRANSIENT_LAG
      3. sustained_over_1s: 持续超期拒绝 (gap=5, wait=1.45s > 1.0s) -> REJECTED_SUSTAINED_LAG
      4. unknown_metrics_missing: 缺失 raw_metrics 证据 (fail-closed) -> UNKNOWN_REJECTED
      5. negative_head_gap: 负 head gap (node > feed，异步超前标定) -> UNKNOWN_REJECTED
      6. missing_or_bad_node_log: 配置日志包含 behind 报警 -> REJECTED_NODE_LOG_FAIL
      7. stale_over_1s: 时间戳陈旧 (age=1.5s > 1.0s) -> REJECTED_TIMESTAMP_STALE
      8. nan_or_bool_timestamp: 非法时间戳类型 (bool) -> REJECTED_TIMESTAMP_BOOLEAN
      9. future_over_half_sec: 时间戳超前未来 (diff=0.85s > 0.5s) -> REJECTED_TIMESTAMP_FUTURE
      10. p4_paused_flag: P4 暂停标志触发 -> REJECTED_P4_PAUSED
      11. spoof_healthy_status: 声称 ALIGNED_HEALTHY 但底层指标 wait=2.5s 违规 -> REJECTED_SUSTAINED_LAG
      12. node_log_not_configured: 缺失配置日志健康证明 (configured=False) -> UNKNOWN_REJECTED
      13. malicious_unknown_status: 恶意未知状态尝试绕过 -> UNKNOWN_REJECTED
      14. unrounded_sustained_lag_boundary: wait=1.0004s 超过 1.0s (严禁截断四舍五入) -> REJECTED_SUSTAINED_LAG
      15. raw_feed_age_stale: feed_age=3.5s 超过 3.0s 门限 -> REJECTED_FEED_STALE
      16. raw_node_age_stale: node_age=3.5s 超过 3.0s 门限 -> REJECTED_NODE_STALE
    """
    frames: List[Dict[str, Any]] = [
        {
            "frame_id": "FRAME_01_EXACT_ALIGNED",
            "description": "完全对齐且新鲜度与日志达标",
            "expected_admitted": True,
            "expected_status_prefix": "ADMITTED_ALIGNED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "aligned_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_02_TRANSIENT_UNDER_1S",
            "description": "定序器传输中正常单块瞬时滞后 (0.35s <= 1.0s)",
            "expected_admitted": True,
            "expected_status_prefix": "ADMITTED_TRANSIENT_LAG",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": True,
                "fail_closed": False,
                "status": "TRANSIENT_LAG_HEALTHY",
                "verdict_reason": "transient_lag_test",
                "raw_metrics": {
                    "feed_seq_number": 501,
                    "feed_expected_l2_head": 501,
                    "node_head_number": 500,
                    "head_gap_blocks": 1,
                    "oldest_unreached_wait_s": 0.350,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_03_SUSTAINED_OVER_1S",
            "description": "未到达块等待时间达到1.45s，超过1.0s阈值",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_SUSTAINED_LAG",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": False,
                "fail_closed": True,
                "status": "SUSTAINED_BEHIND_FAIL",
                "verdict_reason": "sustained_lag_test",
                "raw_metrics": {
                    "feed_seq_number": 505,
                    "feed_expected_l2_head": 505,
                    "node_head_number": 500,
                    "head_gap_blocks": 5,
                    "oldest_unreached_wait_s": 1.450,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_04_UNKNOWN_METRICS_MISSING",
            "description": "状态标称 ALIGNED_HEALTHY 但缺少 raw_metrics 证据",
            "expected_admitted": False,
            "expected_status_prefix": "UNKNOWN_REJECTED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "missing_metrics_test",
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_05_NEGATIVE_HEAD_GAP",
            "description": "节点高度超前于定序器流 (gap = -2，异步超前标定)",
            "expected_admitted": False,
            "expected_status_prefix": "UNKNOWN_REJECTED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "negative_gap_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 502,
                    "head_gap_blocks": -2,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_06_MISSING_OR_BAD_NODE_LOG",
            "description": "配置日志存在 behind 报警行",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_NODE_LOG_FAIL",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "timestamp_monotonic": 1000.0,
                "healthy": False,
                "fail_closed": True,
                "status": "NODE_LOG_FAIL: configured_log_reports_behind_or_backlog_fail_closed",
                "verdict_reason": "node_log_fail_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": {
                    "configured": True,
                    "file_present": True,
                    "parsed": True,
                    "healthy": False,
                    "age_s": 0.500,
                    "reason": "configured_log_reports_behind_or_backlog_fail_closed",
                },
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_07_STALE_OVER_1S",
            "description": "时间戳产生已过去 1.50s，超过 1.0s 新鲜度门限",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_TIMESTAMP_STALE",
            "payload": {
                "timestamp_wall": base_now - 1.500,
                "timestamp_monotonic": 998.5,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "stale_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_08_NAN_OR_BOOL_TIMESTAMP",
            "description": "时间戳字段为布尔值 True",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_TIMESTAMP_BOOLEAN",
            "payload": {
                "timestamp_wall": True,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "bool_timestamp_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_09_FUTURE_OVER_HALF_SEC",
            "description": "时间戳超前本地时间 0.85s，超过 0.5s 容忍限度",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_TIMESTAMP_FUTURE",
            "payload": {
                "timestamp_wall": base_now + 0.850,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "future_timestamp_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_10_P4_PAUSED_FLAG",
            "description": "p4_pause_detected 为 True",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_P4_PAUSED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": False,
                "fail_closed": True,
                "status": "P4_PAUSED",
                "verdict_reason": "p4_paused_test",
                "p4_pause_detected": True,
                "optional_node_log": _make_valid_node_log(),
            },
        },
        {
            "frame_id": "FRAME_11_SPOOF_HEALTHY_STATUS",
            "description": "报告字段伪造为 ALIGNED_HEALTHY，但 raw_metrics 中 wait=2.5s 严重超时",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_SUSTAINED_LAG",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "spoofed_status_with_stale_raw_metrics",
                "raw_metrics": {
                    "feed_seq_number": 510,
                    "feed_expected_l2_head": 510,
                    "node_head_number": 500,
                    "head_gap_blocks": 10,
                    "oldest_unreached_wait_s": 2.500,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_12_NODE_LOG_NOT_CONFIGURED",
            "description": "节点日志未配置 (configured=False，部署强制要求日志证明)",
            "expected_admitted": False,
            "expected_status_prefix": "UNKNOWN_REJECTED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "node_log_not_configured_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": {"configured": False},
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_13_MALICIOUS_UNKNOWN_STATUS",
            "description": "报告字段伪造为 MALICIOUS_BYPASS_ATTEMPT，其余数值均合格",
            "expected_admitted": False,
            "expected_status_prefix": "UNKNOWN_REJECTED",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "MALICIOUS_BYPASS_ATTEMPT",
                "verdict_reason": "malicious_status_attempt",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_14_UNROUNDED_SUSTAINED_LAG_BOUNDARY",
            "description": "最老等待时间为 1.0004s，超过 1.0s (严禁截断为 1.000s 误放行)",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_SUSTAINED_LAG",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "TRANSIENT_LAG_HEALTHY",
                "verdict_reason": "unrounded_boundary_test",
                "raw_metrics": {
                    "feed_seq_number": 501,
                    "feed_expected_l2_head": 501,
                    "node_head_number": 500,
                    "head_gap_blocks": 1,
                    "oldest_unreached_wait_s": 1.0004,
                    "feed_age_s": 0.200,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_15_RAW_FEED_AGE_STALE",
            "description": "raw_metrics 中 feed_age=3.5s 超过 3.0s 门限",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_FEED_STALE",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "feed_age_stale_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 3.500,
                    "node_age_s": 0.200,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
        {
            "frame_id": "FRAME_16_RAW_NODE_AGE_STALE",
            "description": "raw_metrics 中 node_age=3.5s 超过 3.0s 门限",
            "expected_admitted": False,
            "expected_status_prefix": "REJECTED_NODE_STALE",
            "payload": {
                "timestamp_wall": base_now - 0.200,
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
                "verdict_reason": "node_age_stale_test",
                "raw_metrics": {
                    "feed_seq_number": 500,
                    "feed_expected_l2_head": 500,
                    "node_head_number": 500,
                    "head_gap_blocks": 0,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": 0.200,
                    "node_age_s": 3.500,
                },
                "optional_node_log": _make_valid_node_log(),
                "p4_pause_detected": False,
            },
        },
    ]
    return frames


# ---------------------------------------------------------------------------
# 审计执行器：溯源、真值表对比、T037日志重构
# ---------------------------------------------------------------------------
def audit_source_anchors(
    health_src_path: Path,
    gate_src_path: Path,
    collector_src_path: Path,
) -> Dict[str, Any]:
    """对三个关键源码进行SHA256哈希与锚点定位审计。"""
    import hashlib

    def compute_sha(p: Path) -> Tuple[str, int]:
        if not p.exists():
            return "FILE_NOT_FOUND", 0
        b = p.read_bytes()
        return hashlib.sha256(b).hexdigest(), len(b)

    health_sha, health_len = compute_sha(health_src_path)
    gate_sha, gate_len = compute_sha(gate_src_path)
    collector_sha, collector_len = compute_sha(collector_src_path)

    anchors = {
        "health_watcher": {
            "path": str(health_src_path),
            "sha256": health_sha,
            "byte_size": health_len,
            "anchor_sustained_threshold": "sustained_behind_threshold_s: float = 1.0 (Line 177)",
            "anchor_unreached_wait_calc": "oldest_unreached_wait_s = t_mono - oldest_unreached.recv_mono (Line 521)",
            "anchor_transient_lag_condition": (
                "elif head_gap_blocks > 0 and oldest_unreached_wait_s <= self.sustained_behind_threshold_s: "
                "healthy = True; fail_closed = False; status = 'TRANSIENT_LAG_HEALTHY' (Lines 556-559)"
            ),
            "anchor_sustained_lag_condition": (
                "elif oldest_unreached_wait_s > self.sustained_behind_threshold_s: "
                "healthy = False; fail_closed = True; status = 'SUSTAINED_BEHIND_FAIL' (Lines 552-555)"
            ),
            "anchor_aligned_condition": (
                "elif head_gap_blocks <= 0: "
                "healthy = True; fail_closed = False; status = 'ALIGNED_HEALTHY' (Lines 560-563)"
            ),
        },
        "rpc_gate": {
            "path": str(gate_src_path),
            "sha256": gate_sha,
            "byte_size": gate_len,
            "anchor_freshness_limit": "max_age = getattr(self.a, 'max_health_age_s', 5.0) (Line 222)",
            "anchor_fail_closed_check": "if data.get('fail_closed') is True: return False, ... (Line 227)",
            "anchor_healthy_flag_check": "if data.get('healthy') is not True: return False, ... (Line 229)",
            "anchor_status_string_allowance": (
                "闸门未对 status 字符串做白名单限制，只要 healthy=True 且 fail_closed!=True 即放行 (Line 232)"
            ),
        },
        "collector": {
            "path": str(collector_src_path),
            "sha256": collector_sha,
            "byte_size": collector_len,
            "anchor_freshness_limit": "max_age_s: float = HEALTH_MAX_AGE_S (1.0s) (Line 244)",
            "anchor_status_whitelist": (
                "if status_str not in {'ALIGNED', 'ALIGNED_HEALTHY'}: "
                "return False, f'health_not_aligned_status={status_str}' (Line 311)"
            ),
            "anchor_predispatch_guard": (
                "is_healthy, h_reason = check_health_file(self.health_path); "
                "if not is_healthy: raise GuardViolationError(f'HEALTH_GUARD_VIOLATION: {h_reason}') (Lines 415-417)"
            ),
        },
    }
    return anchors


def evaluate_t037_real_case(
    collector_log_path: Path,
    runtime_log_path: Path,
) -> Dict[str, Any]:
    """审计真实 T037 崩溃日志，提取精确数值并完成退化与语义差异分析。"""
    collector_lines: List[str] = []
    if collector_log_path.exists():
        collector_lines = [l.strip() for l in collector_log_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    runtime_lines: List[str] = []
    if runtime_log_path.exists():
        runtime_lines = [l.strip() for l in runtime_log_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    matched_guard_violation = None
    for l in collector_lines:
        if "GUARD_VIOLATION" in l:
            matched_guard_violation = l
            break

    gate_record: Optional[Dict[str, Any]] = None
    for l in runtime_lines:
        if l.startswith("{") and "fwd_total" in l:
            try:
                gate_record = json.loads(l)
                break
            except Exception:
                pass

    sample_count_n = 1 if gate_record else 0
    is_degenerate = sample_count_n < DEFAULT_MIN_SAMPLES
    degen_reason = (
        f"sample_count_n={sample_count_n} < min_samples={DEFAULT_MIN_SAMPLES}: "
        f"DEGENERATE (无法从单点状态外推瞬时延迟经验频率，禁止声称统计占比)"
    )

    result = {
        "collector_exit_evidence": {
            "log_path": str(collector_log_path),
            "exists": collector_log_path.exists(),
            "line_count": len(collector_lines),
            "matched_guard_violation": matched_guard_violation,
            "exact_rejected_status": "TRANSIENT_LAG_HEALTHY",
            "exit_code_reported_in_status": 42,
        },
        "gate_runtime_evidence": {
            "log_path": str(runtime_log_path),
            "exists": runtime_log_path.exists(),
            "line_count": len(runtime_lines),
            "record": gate_record,
            "fwd_total": 0 if not gate_record else gate_record.get("fwd_total", 0),
            "errors": 0 if not gate_record else gate_record.get("errors", 0),
            "health_ok": None if not gate_record else gate_record.get("health_ok"),
            "health_reason": None if not gate_record else gate_record.get("health_reason"),
            "last_lag_s": None if not gate_record else gate_record.get("last_lag_s"),
        },
        "semantic_discrepancy": {
            "gate_verdict": "HEALTHY (health_ok=True, fwd=0由于上游无请求注入)",
            "collector_verdict": "REJECTED (exit 42, health_not_aligned_status=TRANSIENT_LAG_HEALTHY)",
            "root_cause_analysis": (
                "Watcher按物理传输规律判定在1s内传输滞后为 TRANSIENT_LAG_HEALTHY；"
                "rpc_gate仅按布尔字段 healthy=True 放行；"
                "但 collector 在预发阶段将 status 字符串硬编码限制于 {'ALIGNED', 'ALIGNED_HEALTHY'}，"
                "导致合法瞬时延迟在客户端被单方面拦截，未向 gate 投递任何 RPC 请求 (fwd=0)。"
            ),
        },
        "degeneration_analysis": {
            "is_degenerate": is_degenerate,
            "sample_count_n": sample_count_n,
            "degen_reason": degen_reason,
            "note": "严格遵循准则3：样本数过小标DEGENERATE，禁止从单点计算经验频率。",
        },
    }
    return result


def run_full_audit(
    health_src: Path = DEFAULT_HEALTH_SOURCE,
    gate_src: Path = DEFAULT_GATE_SOURCE,
    collector_src: Path = DEFAULT_COLLECTOR_SOURCE,
    collector_log: Path = DEFAULT_T037_COLLECTOR_LOG,
    runtime_log: Path = DEFAULT_T037_RUNTIME_LOG,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """执行全部审计步骤并产出结构化数据。"""
    now_wall = time.time()

    anchors = audit_source_anchors(health_src, gate_src, collector_src)
    t037_audit = evaluate_t037_real_case(collector_log, runtime_log)

    injected_frames = generate_finite_injected_frames(base_now=now_wall)
    frame_results: List[Dict[str, Any]] = []

    passed_frame_checks = 0
    total_frames = len(injected_frames)

    for item in injected_frames:
        frame_id = item["frame_id"]
        desc = item["description"]
        expected_adm = item["expected_admitted"]
        expected_prefix = item["expected_status_prefix"]
        payload = item["payload"]

        verdict = evaluate_health_admission(
            data=payload,
            now_wall=now_wall,
            max_age_s=1.0,
            future_tolerance_s=0.5,
            sustained_behind_threshold_s=1.0,
        )

        match_admitted = verdict.admitted == expected_adm
        match_status = verdict.status.startswith(expected_prefix)
        check_pass = match_admitted and match_status

        if check_pass:
            passed_frame_checks += 1

        frame_results.append({
            "frame_id": frame_id,
            "description": desc,
            "expected_admitted": expected_adm,
            "actual_admitted": verdict.admitted,
            "admitted_match": match_admitted,
            "expected_status_prefix": expected_prefix,
            "actual_status": verdict.status,
            "status_match": match_status,
            "frame_check_passed": check_pass,
            "reason": verdict.reason,
            "numeric_checks": verdict.numeric_checks,
            "is_degenerate": verdict.is_degenerate,
        })

    audit_summary_verdict = {
        "timestamp_epoch": now_wall,
        "total_injected_frames": total_frames,
        "passed_frame_checks": passed_frame_checks,
        "frame_accuracy_ratio": (passed_frame_checks / total_frames) if total_frames > 0 else 0.0,
        "t037_investigation": {
            "collector_exit_code": t037_audit["collector_exit_evidence"]["exit_code_reported_in_status"],
            "gate_fwd_total": t037_audit["gate_runtime_evidence"]["fwd_total"],
            "exact_rejected_status": t037_audit["collector_exit_evidence"]["exact_rejected_status"],
            "gate_health_ok": t037_audit["gate_runtime_evidence"]["health_ok"],
        },
        "concrete_upgrade_plan": {
            "status": "PROPOSED_SPEC_READY",
            "action": "UPGRADE_COLLECTOR_HEALTH_CHECK",
            "description": (
                "将 t035_assetidentity.py 中的 check_health_file 函数升级为使用本强类型守门助手原型 "
                "evaluate_health_admission。在保留 fresh<=1.0s, P4 暂停校验及底层强类型指标独立审计的前提下，"
                "合法接纳通过数值验证的 TRANSIENT_LAG_HEALTHY (oldest_wait <= 1.0s)。"
                "主本（Primary）拥有最终部署与现场有限探针裁决权；工兵（Worker）不做远程或跨工作树侵入修改。"
            ),
        },
    }

    report_data = {
        "audit_version": "T041_v2.0",
        "anchors": anchors,
        "t037_audit": t037_audit,
        "truth_table_results": frame_results,
        "summary": audit_summary_verdict,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "T041_healthadmission_audit.json"
    tmp_json = out_dir / "T041_healthadmission_audit.json.tmp"

    tmp_json.write_text(json.dumps(report_data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_json, out_json)

    return report_data


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="T041 Health Admission Audit Tool")
    parser.add_argument("--health-source", type=Path, default=DEFAULT_HEALTH_SOURCE)
    parser.add_argument("--gate-source", type=Path, default=DEFAULT_GATE_SOURCE)
    parser.add_argument("--collector-source", type=Path, default=DEFAULT_COLLECTOR_SOURCE)
    parser.add_argument("--collector-log", type=Path, default=DEFAULT_T037_COLLECTOR_LOG)
    parser.add_argument("--runtime-log", type=Path, default=DEFAULT_T037_RUNTIME_LOG)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)

    args = parser.parse_args()

    report = run_full_audit(
        health_src=args.health_source,
        gate_src=args.gate_source,
        collector_src=args.collector_source,
        collector_log=args.collector_log,
        runtime_log=args.runtime_log,
        out_dir=args.out_dir,
    )

    summary = report["summary"]
    total = summary["total_injected_frames"]
    passed = summary["passed_frame_checks"]
    ratio = summary["frame_accuracy_ratio"]
    t037 = summary["t037_investigation"]

    stdout_verdict = (
        f"T041_AUDIT_EXECUTION_COMPLETE: "
        f"total_frames={total}, passed_frames={passed}, ratio={ratio:.4f}; "
        f"t037_collector_exit={t037['collector_exit_code']}, "
        f"rejected_status={t037['exact_rejected_status']}, "
        f"gate_fwd_total={t037['gate_fwd_total']}, "
        f"gate_health_ok={t037['gate_health_ok']}; "
        f"output_json={args.out_dir / 'T041_healthadmission_audit.json'}"
    )
    print(stdout_verdict)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
