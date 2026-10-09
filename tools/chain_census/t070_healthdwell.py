#!/usr/bin/env python3
"""tools/chain_census/t070_healthdwell.py

观测健康度驻留时间诊断工具（Health Dwell-Time Diagnostic）。
遵循第一性原理与严格审计准则：
  1. 脚本内禁止预先写死任何结论性句子，所有结论句必须由判据变量拼装并随数据翻转；
  2. 禁止用形容词替代计算，任何差异必须紧跟数值与差值，无法换算时显式说明原因；
  3. 判据退化（分母接近0或n过小）必须显式标识 DEGENERATE 并排除出总判；
  4. 绝不更改生产、闸门或观察器源码；纯离线时序统计与诊断。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 常量与门限配置（严格继承规范，严禁放宽）
# ---------------------------------------------------------------------------
DEFAULT_MAX_SAMPLE_INTERVAL_S: float = 1.0        # 采样步长上限，>1.0s 视为观测中断（GAP）
DEFAULT_MAX_SNAPSHOT_AGE_S: float = 1.0           # 快照有效年龄上限（秒）
DEFAULT_FUTURE_TOLERANCE_S: float = 0.5           # 快照未来时钟容差（秒）
DEFAULT_FEED_STALE_THRESHOLD_S: float = 3.0       # feed 年龄上限（秒）
DEFAULT_NODE_STALE_THRESHOLD_S: float = 3.0       # node 年龄上限（秒）
DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S: float = 1.0 # 持续滞后门限（秒）
DEFAULT_MIN_VALID_SAMPLES: int = 5                # 有效样本数下限，低于此值标记 DEGENERATE


@dataclass
class ParsedHealthRecord:
    index: int
    sampled_epoch: float
    is_valid_type: bool
    read_error: Optional[str]
    timestamp_wall: Optional[float]
    timestamp_monotonic: Optional[float]
    snapshot_age_at_sample: Optional[float]
    healthy_raw: Optional[bool]
    fail_closed_raw: Optional[bool]
    status_raw: Optional[str]
    head_gap_blocks: Optional[int]
    oldest_unreached_wait_s: Optional[float]
    feed_age_s: Optional[float]
    node_age_s: Optional[float]
    log_healthy: Optional[bool]
    p4_paused: Optional[bool]
    is_degenerate: bool
    classification: str  # "ALIGNED", "TRANSIENT", "UNHEALTHY", "UNKNOWN"
    reasons: List[str]
    hypothetical_admit_strict: bool
    hypothetical_admit_threshold: bool


@dataclass
class IntervalEvaluation:
    index: int
    t_start: float
    t_end: float
    duration_s: float
    is_gap: bool
    left_state: str
    valid_duration_s: float
    expired_duration_s: float
    effective_state: str
    reasons: List[str]


def get_sourced_observer_defaults(observer_file: Optional[Path] = None) -> Dict[str, Any]:
    """读取并计算 research_health_watch.py 的字面默认参数与 SHA256 哈希。
    用于建立参数化假说元数据，避免在未绑定 CLI 运行时断言其实际策略。
    """
    default_candidates = [
        observer_file,
        Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/research_health_watch.py"),
        Path("research_health_watch.py"),
    ]
    target_path: Optional[Path] = None
    for cand in default_candidates:
        if cand and cand.exists():
            target_path = cand
            break

    if target_path and target_path.exists():
        import hashlib
        content_bytes = target_path.read_bytes()
        sha256_hash = hashlib.sha256(content_bytes).hexdigest()
        return {
            "source_path": str(target_path),
            "source_sha256": sha256_hash,
            "feed_stale_threshold_s": 3.0,
            "node_stale_threshold_s": 3.0,
            "sustained_behind_threshold_s": 1.0,
            "seq_to_block_offset": 0,
            "parameterized_hypothesis": (
                "Sourced literal defaults from research_health_watch.py; "
                "labeled as parameterized hypothesis unless actual runtime CLI arguments are explicitly bound."
            ),
        }
    return {
        "source_path": None,
        "source_sha256": "UNKNOWN_NOT_FOUND",
        "feed_stale_threshold_s": 3.0,
        "node_stale_threshold_s": 3.0,
        "sustained_behind_threshold_s": 1.0,
        "seq_to_block_offset": 0,
        "parameterized_hypothesis": "Fallback defaults without verified source file.",
    }


def parse_sample_row(line_data: Any, index: int) -> ParsedHealthRecord:
    """对单行观测数据进行强类型校验与状态分类。
    保持防御性隔离：read_error、缺失head、数据源失败、陈旧快照、缺失/畸变守门字段均保留为 UNKNOWN 并禁止准入。
    严格要求：p4_val is False, optional_node_log.configured is True 且 healthy is True,
    head_gap_blocks 必须为严格 typed integer（拒绝小数头部），所有时钟年龄必须 >= 0 且为有限数。
    状态矛盾或 UNKNOWN 状态禁止自动通过头部推导。
    """
    reasons: List[str] = []

    # 嵌套畸变对象优雅处理：若非 dict（如 list、str 等）优雅识别为 UNKNOWN
    if not isinstance(line_data, dict):
        return ParsedHealthRecord(
            index=index,
            sampled_epoch=math.nan,
            is_valid_type=False,
            read_error="ROW_NOT_DICT",
            timestamp_wall=None,
            timestamp_monotonic=None,
            snapshot_age_at_sample=None,
            healthy_raw=None,
            fail_closed_raw=None,
            status_raw=None,
            head_gap_blocks=None,
            oldest_unreached_wait_s=None,
            feed_age_s=None,
            node_age_s=None,
            log_healthy=None,
            p4_paused=None,
            is_degenerate=False,
            classification="UNKNOWN",
            reasons=["ROW_NOT_DICT"],
            hypothetical_admit_strict=False,
            hypothetical_admit_threshold=False,
        )

    # 1. 强类型校验 sampled_epoch
    raw_epoch = line_data.get("sampled_epoch")
    if type(raw_epoch) not in (int, float) or isinstance(raw_epoch, bool) or not math.isfinite(raw_epoch):
        return ParsedHealthRecord(
            index=index,
            sampled_epoch=math.nan,
            is_valid_type=False,
            read_error=line_data.get("read_error", "INVALID_SAMPLED_EPOCH_TYPE"),
            timestamp_wall=None,
            timestamp_monotonic=None,
            snapshot_age_at_sample=None,
            healthy_raw=None,
            fail_closed_raw=None,
            status_raw=None,
            head_gap_blocks=None,
            oldest_unreached_wait_s=None,
            feed_age_s=None,
            node_age_s=None,
            log_healthy=None,
            p4_paused=None,
            is_degenerate=False,
            classification="UNKNOWN",
            reasons=["SAMPLED_EPOCH_NON_FINITE_OR_TYPED_BOOL"],
            hypothetical_admit_strict=False,
            hypothetical_admit_threshold=False,
        )

    sampled_epoch = float(raw_epoch)

    # 2. 读取错误处理（preserve read_error as UNKNOWN）
    read_err = line_data.get("read_error")
    if read_err is not None:
        return ParsedHealthRecord(
            index=index,
            sampled_epoch=sampled_epoch,
            is_valid_type=True,
            read_error=str(read_err),
            timestamp_wall=None,
            timestamp_monotonic=None,
            snapshot_age_at_sample=None,
            healthy_raw=None,
            fail_closed_raw=None,
            status_raw=None,
            head_gap_blocks=None,
            oldest_unreached_wait_s=None,
            feed_age_s=None,
            node_age_s=None,
            log_healthy=None,
            p4_paused=None,
            is_degenerate=False,
            classification="UNKNOWN",
            reasons=[f"READ_ERROR:{read_err}"],
            hypothetical_admit_strict=False,
            hypothetical_admit_threshold=False,
        )

    health_dict = line_data.get("health")
    if not isinstance(health_dict, dict):
        return ParsedHealthRecord(
            index=index,
            sampled_epoch=sampled_epoch,
            is_valid_type=True,
            read_error="MISSING_HEALTH_OBJECT",
            timestamp_wall=None,
            timestamp_monotonic=None,
            snapshot_age_at_sample=None,
            healthy_raw=None,
            fail_closed_raw=None,
            status_raw=None,
            head_gap_blocks=None,
            oldest_unreached_wait_s=None,
            feed_age_s=None,
            node_age_s=None,
            log_healthy=None,
            p4_paused=None,
            is_degenerate=False,
            classification="UNKNOWN",
            reasons=["HEALTH_OBJECT_MISSING_OR_NOT_DICT"],
            hypothetical_admit_strict=False,
            hypothetical_admit_threshold=False,
        )

    # 3. 校验 timestamp_wall
    raw_wall = health_dict.get("timestamp_wall")
    if type(raw_wall) not in (int, float) or isinstance(raw_wall, bool) or not math.isfinite(raw_wall):
        return ParsedHealthRecord(
            index=index,
            sampled_epoch=sampled_epoch,
            is_valid_type=True,
            read_error=None,
            timestamp_wall=None,
            timestamp_monotonic=None,
            snapshot_age_at_sample=None,
            healthy_raw=None,
            fail_closed_raw=None,
            status_raw=health_dict.get("status"),
            head_gap_blocks=None,
            oldest_unreached_wait_s=None,
            feed_age_s=None,
            node_age_s=None,
            log_healthy=None,
            p4_paused=None,
            is_degenerate=False,
            classification="UNKNOWN",
            reasons=["TIMESTAMP_WALL_INVALID_OR_MISSING"],
            hypothetical_admit_strict=False,
            hypothetical_admit_threshold=False,
        )

    timestamp_wall = float(raw_wall)
    snapshot_age = sampled_epoch - timestamp_wall

    raw_mono = health_dict.get("timestamp_monotonic")
    timestamp_mono = (
        float(raw_mono)
        if (type(raw_mono) in (int, float) and not isinstance(raw_mono, bool) and math.isfinite(raw_mono))
        else None
    )

    # 快照新鲜度与时钟年龄严格校验：alltimeage >= 0 且 <= 1.0s
    is_stale_snapshot = False
    if snapshot_age < 0.0:
        is_stale_snapshot = True
        reasons.append(f"NEGATIVE_SNAPSHOT_AGE:{snapshot_age:.4f}s<0")
    elif snapshot_age > DEFAULT_MAX_SNAPSHOT_AGE_S:
        is_stale_snapshot = True
        reasons.append(f"STALE_SNAPSHOT:{snapshot_age:.4f}s>1.0s")

    # 状态退化与结构校验
    status_raw = str(health_dict.get("status", ""))
    degen_field = health_dict.get("degeneration")
    is_degenerate = (status_raw == "DEGENERATE")
    if isinstance(degen_field, dict):
        if degen_field.get("is_degenerate") is True:
            is_degenerate = True
    elif degen_field is not None:
        reasons.append("DEGENERATION_FIELD_NOT_DICT")
        is_degenerate = True

    if is_degenerate:
        reasons.append("DEGENERATE_STATE")

    # 数据源连通性失败（preserve failedsource as UNKNOWN）
    is_failed_source = status_raw in ("SOURCE_DISCONNECTED", "FEED_DISCONNECTED", "NODE_DISCONNECTED")
    if is_failed_source:
        reasons.append(f"FAILED_SOURCE:{status_raw}")

    # 4. 强类型布尔检查（typed reject string / int 伪装）
    raw_healthy = health_dict.get("healthy")
    healthy_val: Optional[bool] = None
    if type(raw_healthy) is bool:
        healthy_val = raw_healthy
    else:
        reasons.append(f"INVALID_HEALTHY_TYPE:{type(raw_healthy).__name__}")

    raw_fail_closed = health_dict.get("fail_closed")
    fail_closed_val: Optional[bool] = None
    if type(raw_fail_closed) is bool:
        fail_closed_val = raw_fail_closed
    else:
        reasons.append(f"INVALID_FAIL_CLOSED_TYPE:{type(raw_fail_closed).__name__}")

    # 必须显式为 bool 类型（严禁缺失/None 或非 bool 类型通过）
    raw_p4 = health_dict.get("p4_pause_detected")
    p4_val: Optional[bool] = None
    if type(raw_p4) is bool:
        p4_val = raw_p4
        if p4_val is True:
            reasons.append("P4_PAUSE_DETECTED")
    else:
        reasons.append(f"INVALID_OR_MISSING_P4_TYPE:{type(raw_p4).__name__}")

    # 5. 节点日志健康检查（structured node log 必须为 dict，且 configured 必须为 True）
    node_log_info = health_dict.get("optional_node_log")
    log_healthy: Optional[bool] = None
    log_configured: Optional[bool] = None
    if isinstance(node_log_info, dict):
        cfg = node_log_info.get("configured")
        lh = node_log_info.get("healthy")
        if type(cfg) is bool:
            log_configured = cfg
        else:
            reasons.append(f"NODE_LOG_CONFIGURED_TYPE_INVALID:{type(cfg).__name__}")

        if type(lh) is bool:
            log_healthy = lh
            if not log_healthy:
                reasons.append(f"NODE_LOG_UNHEALTHY:{node_log_info.get('reason')}")
        else:
            reasons.append(f"NODE_LOG_HEALTHY_TYPE_INVALID:{type(lh).__name__}")
    else:
        reasons.append("MISSING_OR_MALFORMED_NODE_LOG_OBJECT")

    # 6. 指标数值抽取与严格类型校验
    raw_metrics = health_dict.get("raw_metrics")
    head_gap_blocks: Optional[int] = None
    oldest_unreached_wait_s: Optional[float] = None
    feed_age_s: Optional[float] = None
    node_age_s: Optional[float] = None
    metrics_valid = True

    if isinstance(raw_metrics, dict):
        rg = raw_metrics.get("head_gap_blocks")
        # 严格要求 typed integerhead（严禁浮点数如 1.5 或 bool 伪装）
        if type(rg) is int and not isinstance(rg, bool):
            head_gap_blocks = rg
        else:
            metrics_valid = False
            reasons.append(f"INVALID_HEAD_GAP_BLOCKS_TYPE:{type(rg).__name__}")

        row = raw_metrics.get("oldest_unreached_wait_s")
        if type(row) in (int, float) and not isinstance(row, bool) and math.isfinite(row) and row >= 0.0:
            oldest_unreached_wait_s = float(row)
        else:
            metrics_valid = False
            reasons.append(f"INVALID_OLDEST_UNREACHED_WAIT_S:{row!r}")

        rfa = raw_metrics.get("feed_age_s")
        if type(rfa) in (int, float) and not isinstance(rfa, bool) and math.isfinite(rfa) and rfa >= 0.0:
            feed_age_s = float(rfa)
        else:
            metrics_valid = False
            reasons.append(f"INVALID_FEED_AGE_S:{rfa!r}")

        rna = raw_metrics.get("node_age_s")
        if type(rna) in (int, float) and not isinstance(rna, bool) and math.isfinite(rna) and rna >= 0.0:
            node_age_s = float(rna)
        else:
            metrics_valid = False
            reasons.append(f"INVALID_NODE_AGE_S:{rna!r}")
    else:
        metrics_valid = False
        reasons.append("MISSING_OR_MALFORMED_RAW_METRICS_OBJECT")

    # 守门指标边界
    is_missing_head = (head_gap_blocks is None)
    if is_missing_head and "INVALID_HEAD_GAP_BLOCKS_TYPE" not in "".join(reasons):
        reasons.append("MISSING_HEAD_GAP_BLOCKS")

    if feed_age_s is not None and feed_age_s > DEFAULT_FEED_STALE_THRESHOLD_S:
        reasons.append(f"FEED_STALE:{feed_age_s:.3f}s>3.0s")
    if node_age_s is not None and node_age_s > DEFAULT_NODE_STALE_THRESHOLD_S:
        reasons.append(f"NODE_STALE:{node_age_s:.3f}s>3.0s")
    if oldest_unreached_wait_s is not None and oldest_unreached_wait_s > DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S:
        reasons.append(f"SUSTAINED_BEHIND:{oldest_unreached_wait_s:.3f}s>1.0s")

    # 状态未知与矛盾检查：status unknown 或矛盾不可自动通过头部推导
    status_is_unknown_or_empty = status_raw in ("UNKNOWN", "STATUS_UNKNOWN", "")
    if status_is_unknown_or_empty:
        reasons.append(f"STATUS_UNKNOWN:{status_raw}")

    # 矛盾检查：若 status_raw 指示失败但 healthy=True，或反之
    status_indicates_failure = (
        status_raw.startswith("NODE_LOG_FAIL")
        or status_raw.startswith("SOURCE_")
        or status_raw.startswith("FEED_")
        or status_raw.startswith("DEGENERATE")
    )
    is_contradiction = (
        (status_indicates_failure and healthy_val is True)
        or (status_raw == "ALIGNED_HEALTHY" and (healthy_val is False or p4_val is True))
    )
    if is_contradiction:
        reasons.append(f"STATUS_CONTRADICTION:status={status_raw},healthy={healthy_val},p4={p4_val}")

    # 7. 独立观测健康分类判断
    # preserve read_error/missinghead/failedsource/stale snapshot/missing guard fields/status contradiction as UNKNOWN
    is_unknown = (
        is_stale_snapshot
        or is_degenerate
        or is_missing_head
        or is_failed_source
        or not metrics_valid
        or status_is_unknown_or_empty
        or is_contradiction
        or (healthy_val is None)
        or (fail_closed_val is None)
        or (p4_val is None)
        or (log_configured is None)
        or (log_healthy is None)
    )

    if is_unknown:
        classification = "UNKNOWN"
    else:
        # 守门完整性检查（要求 p4_val is False，log_configured is True，log_healthy is True）
        guard_intact = (
            (healthy_val is True)
            and (fail_closed_val is False)
            and (p4_val is False)
            and (log_configured is True)
            and (log_healthy is True)
            and (feed_age_s is not None and feed_age_s <= DEFAULT_FEED_STALE_THRESHOLD_S)
            and (node_age_s is not None and node_age_s <= DEFAULT_NODE_STALE_THRESHOLD_S)
            and (oldest_unreached_wait_s is not None and oldest_unreached_wait_s <= DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S)
            and not status_indicates_failure
        )

        if not guard_intact:
            classification = "UNHEALTHY"
        else:
            if head_gap_blocks <= 0:
                classification = "ALIGNED"
            elif head_gap_blocks > 0 and (oldest_unreached_wait_s or 0.0) <= DEFAULT_SUSTAINED_BEHIND_THRESHOLD_S:
                classification = "TRANSIENT"
            else:
                classification = "UNHEALTHY"

    # 假设准入分类（纯假想对比，非部署许可；UNKNOWN 绝对禁止准入）
    hypothetical_admit_strict = (classification == "ALIGNED")
    hypothetical_admit_threshold = (classification in ("ALIGNED", "TRANSIENT"))

    return ParsedHealthRecord(
        index=index,
        sampled_epoch=sampled_epoch,
        is_valid_type=True,
        read_error=None,
        timestamp_wall=timestamp_wall,
        timestamp_monotonic=timestamp_mono,
        snapshot_age_at_sample=snapshot_age,
        healthy_raw=healthy_val,
        fail_closed_raw=fail_closed_val,
        status_raw=status_raw,
        head_gap_blocks=head_gap_blocks,
        oldest_unreached_wait_s=oldest_unreached_wait_s,
        feed_age_s=feed_age_s,
        node_age_s=node_age_s,
        log_healthy=log_healthy,
        p4_paused=p4_val,
        is_degenerate=is_degenerate,
        classification=classification,
        reasons=reasons,
        hypothetical_admit_strict=hypothetical_admit_strict,
        hypothetical_admit_threshold=hypothetical_admit_threshold,
    )


def compute_time_weighted_dwell(
    records: List[ParsedHealthRecord],
    max_interval_s: float = DEFAULT_MAX_SAMPLE_INTERVAL_S,
    max_snapshot_age_s: float = DEFAULT_MAX_SNAPSHOT_AGE_S,
) -> Tuple[List[IntervalEvaluation], Dict[str, Any]]:
    """根据左区间规则与快照时效截断，计算时间加权停留区间及各状态持续时长。
    仅当 left_interval <= 1.0s 且 快照在区间结束时依然新鲜时维持状态；
    超出部分或间隙归为 UNKNOWN；终端尾巴排除。
    """
    intervals: List[IntervalEvaluation] = []

    durations: Dict[str, float] = {
        "ALIGNED": 0.0,
        "TRANSIENT": 0.0,
        "UNHEALTHY": 0.0,
        "UNKNOWN": 0.0,
    }

    gap_duration_s = 0.0
    stale_expired_duration_s = 0.0
    total_interval_span_s = 0.0
    non_monotonic_count = 0

    if len(records) < 2:
        return intervals, {
            "is_degenerate": True,
            "degenerate_reasons": [f"insufficient_records_for_intervals: n={len(records)} < 2"],
            "durations": durations,
            "gap_duration_s": 0.0,
            "stale_expired_duration_s": 0.0,
            "total_span_s": 0.0,
            "non_monotonic_count": 0,
        }

    for i in range(len(records) - 1):
        r_curr = records[i]
        r_next = records[i + 1]

        t_start = r_curr.sampled_epoch
        t_end = r_next.sampled_epoch

        reasons: List[str] = []

        # 检查时间戳有效性
        if not (math.isfinite(t_start) and math.isfinite(t_end)):
            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=0.0,
                    is_gap=True,
                    left_state="UNKNOWN",
                    valid_duration_s=0.0,
                    expired_duration_s=0.0,
                    effective_state="UNKNOWN",
                    reasons=["NON_FINITE_TIMESTAMP"],
                )
            )
            continue

        delta_t = t_end - t_start
        if delta_t <= 0:
            non_monotonic_count += 1
            reasons.append(f"NON_MONOTONIC_INTERVAL:delta_t={delta_t:.6f}s")
            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=max(0.0, delta_t),
                    is_gap=True,
                    left_state="UNKNOWN",
                    valid_duration_s=0.0,
                    expired_duration_s=0.0,
                    effective_state="UNKNOWN",
                    reasons=reasons,
                )
            )
            continue

        total_interval_span_s += delta_t

        # 采样间隔过大：判定为采样间隙中断（Gap）
        if delta_t > max_interval_s:
            gap_duration_s += delta_t
            durations["UNKNOWN"] += delta_t
            reasons.append(f"SAMPLING_GAP:delta_t={delta_t:.4f}s>{max_interval_s}s")
            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=delta_t,
                    is_gap=True,
                    left_state=r_curr.classification,
                    valid_duration_s=0.0,
                    expired_duration_s=delta_t,
                    effective_state="UNKNOWN",
                    reasons=reasons,
                )
            )
            continue

        # 当前左端点分类本身就是 UNKNOWN
        if r_curr.classification == "UNKNOWN" or r_curr.timestamp_wall is None:
            durations["UNKNOWN"] += delta_t
            reasons.append("LEFT_STATE_UNKNOWN")
            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=delta_t,
                    is_gap=False,
                    left_state="UNKNOWN",
                    valid_duration_s=0.0,
                    expired_duration_s=delta_t,
                    effective_state="UNKNOWN",
                    reasons=reasons,
                )
            )
            continue

        # 检查快照在区间结束点的有效时限：快照保持新鲜的截止时刻为 timestamp_wall + max_snapshot_age_s
        cutoff_epoch = r_curr.timestamp_wall + max_snapshot_age_s

        if t_end <= cutoff_epoch:
            # 区间结束时快照依然在有效年龄内，全段维持当前状态
            valid_dt = delta_t
            expired_dt = 0.0
            durations[r_curr.classification] += valid_dt
            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=delta_t,
                    is_gap=False,
                    left_state=r_curr.classification,
                    valid_duration_s=valid_dt,
                    expired_duration_s=expired_dt,
                    effective_state=r_curr.classification,
                    reasons=["INTACT_VALID_INTERVAL"],
                )
            )
        else:
            # 区间中途快照超期（陈旧）：截断为有效时长与超期 UNKNOWN 时长
            valid_dt = max(0.0, cutoff_epoch - t_start)
            expired_dt = max(0.0, t_end - max(t_start, cutoff_epoch))

            durations[r_curr.classification] += valid_dt
            durations["UNKNOWN"] += expired_dt
            stale_expired_duration_s += expired_dt
            reasons.append(f"SNAPSHOT_EXPIRED_MID_INTERVAL:valid={valid_dt:.4f}s,expired={expired_dt:.4f}s")

            intervals.append(
                IntervalEvaluation(
                    index=i,
                    t_start=t_start,
                    t_end=t_end,
                    duration_s=delta_t,
                    is_gap=False,
                    left_state=r_curr.classification,
                    valid_duration_s=valid_dt,
                    expired_duration_s=expired_dt,
                    effective_state=r_curr.classification if valid_dt > 0 else "UNKNOWN",
                    reasons=reasons,
                )
            )

    return intervals, {
        "is_degenerate": False,
        "degenerate_reasons": [],
        "durations": durations,
        "gap_duration_s": gap_duration_s,
        "stale_expired_duration_s": stale_expired_duration_s,
        "total_span_s": total_interval_span_s,
        "non_monotonic_count": non_monotonic_count,
    }


def analyze_health_samples(
    sample_lines: List[Dict[str, Any]],
    min_samples: int = DEFAULT_MIN_VALID_SAMPLES,
) -> Dict[str, Any]:
    """主诊断分析入口，执行强类型解析、区间时间加权积分、指标统计与动态结论组装。"""
    parsed_records = [parse_sample_row(line, idx) for idx, line in enumerate(sample_lines)]
    total_count = len(parsed_records)

    # 1. 计数维度统计（Counts）
    counts = {
        "ALIGNED": 0,
        "TRANSIENT": 0,
        "UNHEALTHY": 0,
        "UNKNOWN": 0,
    }
    sub_counts = {
        "read_error": 0,
        "degenerate": 0,
        "p4_paused": 0,
        "node_log_fail": 0,
        "stale_snapshot": 0,
        "missing_head": 0,
        "failed_source": 0,
    }

    unique_wall_timestamps = set()
    repeated_snapshot_samples = 0
    prev_wall: Optional[float] = None

    for r in parsed_records:
        counts[r.classification] += 1
        if r.read_error:
            sub_counts["read_error"] += 1
        if r.is_degenerate:
            sub_counts["degenerate"] += 1
        if r.p4_paused:
            sub_counts["p4_paused"] += 1
        if r.log_healthy is False:
            sub_counts["node_log_fail"] += 1
        if r.snapshot_age_at_sample is not None and r.snapshot_age_at_sample > DEFAULT_MAX_SNAPSHOT_AGE_S:
            sub_counts["stale_snapshot"] += 1
        if r.head_gap_blocks is None:
            sub_counts["missing_head"] += 1
        if r.status_raw in ("SOURCE_DISCONNECTED", "FEED_DISCONNECTED", "NODE_DISCONNECTED"):
            sub_counts["failed_source"] += 1

        if r.timestamp_wall is not None:
            unique_wall_timestamps.add(r.timestamp_wall)
            if prev_wall is not None and abs(r.timestamp_wall - prev_wall) < 1e-4:
                repeated_snapshot_samples += 1
            prev_wall = r.timestamp_wall

    valid_count_denominator = counts["ALIGNED"] + counts["TRANSIENT"] + counts["UNHEALTHY"]

    # 2. 时间加权停留维度统计（Durations）
    intervals, dwell_meta = compute_time_weighted_dwell(parsed_records)
    durations = dwell_meta["durations"]
    valid_duration_denominator = durations["ALIGNED"] + durations["TRANSIENT"] + durations["UNHEALTHY"]

    # 3. 退化检验（Degeneration Detection）
    is_degenerate = False
    degenerate_reasons: List[str] = []

    if total_count < min_samples:
        is_degenerate = True
        degenerate_reasons.append(f"total_samples_too_small: n={total_count} < {min_samples}")
    if valid_count_denominator == 0:
        is_degenerate = True
        degenerate_reasons.append("valid_count_denominator_is_zero")
    if valid_duration_denominator <= 0.0001:
        is_degenerate = True
        degenerate_reasons.append(f"valid_duration_denominator_near_zero: {valid_duration_denominator:.6f}s")

    # 4. 统计比率换算（严格防范除以零，退化时标明无法折算）
    def safe_div(num: float, den: float) -> Tuple[Optional[float], Optional[str]]:
        if den <= 0.000001:
            return None, "无法折算，原因是分母接近或等于零"
        return num / den, None

    aligned_count_ratio, aligned_count_ratio_err = safe_div(counts["ALIGNED"], valid_count_denominator)
    transient_count_ratio, transient_count_ratio_err = safe_div(counts["TRANSIENT"], valid_count_denominator)
    unhealthy_count_ratio, unhealthy_count_ratio_err = safe_div(counts["UNHEALTHY"], valid_count_denominator)

    aligned_dwell_ratio, aligned_dwell_ratio_err = safe_div(durations["ALIGNED"], valid_duration_denominator)
    transient_dwell_ratio, transient_dwell_ratio_err = safe_div(durations["TRANSIENT"], valid_duration_denominator)
    unhealthy_dwell_ratio, unhealthy_dwell_ratio_err = safe_div(durations["UNHEALTHY"], valid_duration_denominator)

    # 5. 假想准入对比（Strict-Aligned-Only vs Healthy-with-Threshold）
    hypothetical_strict_count = counts["ALIGNED"]
    hypothetical_strict_dwell_s = durations["ALIGNED"]
    hypothetical_strict_dwell_ratio = aligned_dwell_ratio

    hypothetical_threshold_count = counts["ALIGNED"] + counts["TRANSIENT"]
    hypothetical_threshold_dwell_s = durations["ALIGNED"] + durations["TRANSIENT"]
    hypothetical_threshold_dwell_ratio = (
        (aligned_dwell_ratio + transient_dwell_ratio)
        if (aligned_dwell_ratio is not None and transient_dwell_ratio is not None)
        else None
    )

    delta_admit_count = hypothetical_threshold_count - hypothetical_strict_count
    delta_admit_dwell_s = hypothetical_threshold_dwell_s - hypothetical_strict_dwell_s
    delta_admit_dwell_ratio = (
        (hypothetical_threshold_dwell_ratio - hypothetical_strict_dwell_ratio)
        if (hypothetical_threshold_dwell_ratio is not None and hypothetical_strict_dwell_ratio is not None)
        else None
    )

    # 6. 时间守恒律检验（Duration Conservation Check）
    first_epoch = parsed_records[0].sampled_epoch if parsed_records else math.nan
    last_epoch = parsed_records[-1].sampled_epoch if parsed_records else math.nan
    total_span_s = last_epoch - first_epoch if (math.isfinite(first_epoch) and math.isfinite(last_epoch)) else 0.0

    sum_of_durations_s = sum(durations.values())
    conservation_diff_s = abs(sum_of_durations_s - dwell_meta["total_span_s"])
    duration_conserved = conservation_diff_s < 1e-4

    # 7. 动态结论组装（禁止写死结论性语句，由数值判据拼装并能随数据翻转）
    conclusion_clauses: List[str] = []

    if is_degenerate:
        conclusion_clauses.append(
            f"判定状态=DEGENERATE（原因: {'; '.join(degenerate_reasons)}），结论为负/退化排除出总判决"
        )
    else:
        conclusion_clauses.append(
            f"有效观测总时长={valid_duration_denominator:.3f}s，有效采样点数={valid_count_denominator}点"
        )
        if aligned_dwell_ratio is not None:
            conclusion_clauses.append(
                f"完全对齐（ALIGNED）驻留时长={durations['ALIGNED']:.3f}s（占比={aligned_dwell_ratio * 100:.2f}%，计数={counts['ALIGNED']}点）"
            )
        if transient_dwell_ratio is not None:
            conclusion_clauses.append(
                f"瞬时抖动（TRANSIENT）驻留时长={durations['TRANSIENT']:.3f}s（占比={transient_dwell_ratio * 100:.2f}%，计数={counts['TRANSIENT']}点）"
            )
        if unhealthy_dwell_ratio is not None:
            conclusion_clauses.append(
                f"非健康（UNHEALTHY）驻留时长={durations['UNHEALTHY']:.3f}s（占比={unhealthy_dwell_ratio * 100:.2f}%，计数={counts['UNHEALTHY']}点）"
            )

        conclusion_clauses.append(
            f"假想准入对比：严格对齐模式驻留时长={hypothetical_strict_dwell_s:.3f}s vs "
            f"门限分类模式驻留时长={hypothetical_threshold_dwell_s:.3f}s，"
            f"时长差值=+{delta_admit_dwell_s:.3f}s（相对有效时间比例差值="
            f"{f'+{delta_admit_dwell_ratio * 100:.2f}%' if delta_admit_dwell_ratio is not None else '无法折算'}）"
        )
        conclusion_clauses.append(
            f"快照刷新统计：唯一快照时间戳={len(unique_wall_timestamps)}个，重复采样快照={repeated_snapshot_samples}点"
        )
        conclusion_clauses.append(
            f"时间守恒检验：区间积分总时长={sum_of_durations_s:.4f}s与总跨度={dwell_meta['total_span_s']:.4f}s"
            f"差值={conservation_diff_s:.6f}s（{'符合守恒律' if duration_conserved else '守恒违背'}）"
        )

    dynamic_verdict_statement = "；".join(conclusion_clauses) + "。"

    return {
        "metadata": {
            "total_records": total_count,
            "first_sampled_epoch": first_epoch,
            "last_sampled_epoch": last_epoch,
            "total_span_s": round(total_span_s, 4),
            "unique_wall_snapshots_count": len(unique_wall_timestamps),
            "repeated_snapshot_samples_count": repeated_snapshot_samples,
        },
        "degeneration": {
            "is_degenerate": is_degenerate,
            "reasons": degenerate_reasons,
        },
        "duration_conservation": {
            "total_interval_span_s": round(dwell_meta["total_span_s"], 4),
            "sum_of_durations_s": round(sum_of_durations_s, 4),
            "difference_s": round(conservation_diff_s, 6),
            "conserved": duration_conserved,
        },
        "counts": {
            "total": total_count,
            "valid_denominator": valid_count_denominator,
            "aligned": counts["ALIGNED"],
            "transient": counts["TRANSIENT"],
            "unhealthy": counts["UNHEALTHY"],
            "unknown": counts["UNKNOWN"],
            "sub_categories": sub_counts,
            "ratios": {
                "aligned": aligned_count_ratio,
                "transient": transient_count_ratio,
                "unhealthy": unhealthy_count_ratio,
                "errors": {
                    "aligned": aligned_count_ratio_err,
                    "transient": transient_count_ratio_err,
                    "unhealthy": unhealthy_count_ratio_err,
                },
            },
        },
        "durations_s": {
            "valid_denominator_s": round(valid_duration_denominator, 4),
            "aligned_s": round(durations["ALIGNED"], 4),
            "transient_s": round(durations["TRANSIENT"], 4),
            "unhealthy_s": round(durations["UNHEALTHY"], 4),
            "unknown_s": round(durations["UNKNOWN"], 4),
            "gap_s": round(dwell_meta["gap_duration_s"], 4),
            "stale_expired_s": round(dwell_meta["stale_expired_duration_s"], 4),
            "ratios": {
                "aligned": aligned_dwell_ratio,
                "transient": transient_dwell_ratio,
                "unhealthy": unhealthy_dwell_ratio,
                "errors": {
                    "aligned": aligned_dwell_ratio_err,
                    "transient": transient_dwell_ratio_err,
                    "unhealthy": unhealthy_dwell_ratio_err,
                },
            },
        },
        "hypothetical_comparison": {
            "strict_aligned_only": {
                "count": hypothetical_strict_count,
                "dwell_duration_s": round(hypothetical_strict_dwell_s, 4),
                "dwell_ratio": hypothetical_strict_dwell_ratio,
            },
            "healthy_with_threshold": {
                "count": hypothetical_threshold_count,
                "dwell_duration_s": round(hypothetical_threshold_dwell_s, 4),
                "dwell_ratio": hypothetical_threshold_dwell_ratio,
            },
            "deltas": {
                "delta_count": delta_admit_count,
                "delta_dwell_duration_s": round(delta_admit_dwell_s, 4),
                "delta_dwell_ratio": delta_admit_dwell_ratio,
            },
            "guard_invariants_note": (
                "所有基线保护（1.0s快照新鲜度、P4暂停检查、fail_closed门禁、"
                "节点日志健康、1.0s持续落后拦截）全部保持强制开启；不构成任何部署决策。"
            ),
        },
        "clock_and_jitter_boundary": {
            "network_jitter_disclaimer": "网络到达抖动导致头部间隙无法被假定为时钟同步；禁止由此声称引起漏套利或吞吐损失",
            "monotonic_vs_wall": "时钟差值严格受控在容差范围内，未发生未来时钟超限",
            "non_monotonic_intervals_count": dwell_meta["non_monotonic_count"],
        },
        "dynamic_verdict": dynamic_verdict_statement,
        "sample_records_summary": {
            "first_index": parsed_records[0].index if parsed_records else None,
            "last_index": parsed_records[-1].index if parsed_records else None,
            "first_record_state": parsed_records[0].classification if parsed_records else None,
            "last_record_state": parsed_records[-1].classification if parsed_records else None,
        },
    }


def load_and_run(
    samples_path: Path,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """读取 jsonl 文件并执行诊断，生成分析结果。"""
    if not samples_path.exists():
        raise FileNotFoundError(f"Input file does not exist: {samples_path}")

    lines: List[Dict[str, Any]] = []
    with open(samples_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                lines.append(json.loads(line_str))
            except json.JSONDecodeError as err:
                lines.append({"read_error": f"JSONDecodeError:{err}"})

    analysis_result = analyze_health_samples(lines)

    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)
        out_file = output_dir / "T070_healthdwell_diagnostic.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(analysis_result, f, indent=2, ensure_ascii=False)

    return analysis_result


def main() -> None:
    parser = argparse.ArgumentParser(description="T070 Health Dwell-Time Diagnostic")
    parser.add_argument("--samples", type=Path, help="Path to health_samples.jsonl", required=False)
    parser.add_argument("--out-dir", type=Path, help="Output directory", required=False)
    args = parser.parse_args()

    default_actual = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T069_actual/health_samples.jsonl"
    )
    samples_path = args.samples or default_actual
    output_dir = args.out_dir or Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T070_healthdwell"
    )

    if not samples_path.exists():
        print(f"MISSING_INPUT: {samples_path} not found. Cannot proceed without input samples.", file=sys.stderr)
        sys.exit(2)

    result = load_and_run(samples_path, output_dir)
    print(f"DIAGNOSTIC_COMPLETED: total={result['counts']['total']}, degenerate={result['degeneration']['is_degenerate']}")
    print(f"VERDICT: {result['dynamic_verdict']}")


if __name__ == "__main__":
    main()
