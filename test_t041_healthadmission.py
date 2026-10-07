"""test_t041_healthadmission.py

针对 T041 健康准入 (Health Admission) 的全面 pytest 自动化测试套件。
严格遵循约束：
  - 前台同步运行，纯内存与注入夹具；
  - 零网络 / 零 RPC / 零 HTTP / 零 SSH；
  - 严禁删除任何文件（不用 unlink/rmtree/remove/rm/TemporaryDirectory cleanup；使用 tempfile.mkdtemp 并保留夹具）；
  - 严禁在测试中预设死结论字符串，所有断言基于数值与布尔判定；
  - 真值表全量覆盖：完全对齐、瞬时延迟、持续滞后、指标缺失、负 head gap、日志故障、陈旧时间戳、布尔/NaN时间戳、未来时间戳、P4暂停、状态伪造；
  - 边界门限精度舍入检验；
  - 退化状态检测检验 (Rule 3)。
"""
from __future__ import annotations

import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t041_healthadmission import (
    DEFAULT_COLLECTOR_SOURCE,
    DEFAULT_GATE_SOURCE,
    DEFAULT_HEALTH_SOURCE,
    DEFAULT_T037_COLLECTOR_LOG,
    DEFAULT_T037_RUNTIME_LOG,
    AdmissionVerdict,
    audit_source_anchors,
    evaluate_health_admission,
    evaluate_t037_real_case,
    generate_finite_injected_frames,
    run_full_audit,
)


# ---------------------------------------------------------------------------
# 1. 注入帧真值表全覆盖测试 (Truth Table All Frames)
# ---------------------------------------------------------------------------
def test_injected_truth_table_all_frames() -> None:
    now_wall = 1791414000.0
    frames = generate_finite_injected_frames(base_now=now_wall)
    assert len(frames) == 11, f"expected 11 frames, got {len(frames)}"

    for frame in frames:
        f_id = frame["frame_id"]
        exp_adm = frame["expected_admitted"]
        exp_status_pfx = frame["expected_status_prefix"]
        payload = frame["payload"]

        verdict = evaluate_health_admission(
            data=payload,
            now_wall=now_wall,
            max_age_s=1.0,
            future_tolerance_s=0.5,
            sustained_behind_threshold_s=1.0,
        )

        assert verdict.admitted == exp_adm, (
            f"Frame {f_id} admission mismatch: expected={exp_adm}, got={verdict.admitted}, reason={verdict.reason}"
        )
        assert verdict.status.startswith(exp_status_pfx), (
            f"Frame {f_id} status mismatch: expected prefix {exp_status_pfx}, got {verdict.status}"
        )


# ---------------------------------------------------------------------------
# 2. 未知与异常数据 Fail-Closed 测试 (Unknown Fails Closed)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_payload", [
    None,
    "string_not_dict",
    [1, 2, 3],
    {},  # 缺失时间戳与所有指标
    {"healthy": True, "fail_closed": False},  # 缺失时间戳与指标
    {"healthy": True, "fail_closed": False, "timestamp_wall": 1791414000.0},  # 缺失 raw_metrics
])
def test_unknown_fails_closed(bad_payload: Any) -> None:
    now_wall = 1791414000.0
    verdict = evaluate_health_admission(data=bad_payload, now_wall=now_wall)
    assert verdict.admitted is False, f"Bad payload {bad_payload!r} must be rejected"
    assert ("REJECTED" in verdict.status or "UNKNOWN" in verdict.status), (
        f"Status must indicate rejection: {verdict.status}"
    )


# ---------------------------------------------------------------------------
# 3. 边界门限精度舍入检验 (Edge Threshold Roundings & Boundaries)
# ---------------------------------------------------------------------------
def test_edge_threshold_sustained_lag_boundary() -> None:
    now_wall = 1791414000.0
    base_payload = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "TRANSIENT_LAG_HEALTHY",
        "raw_metrics": {
            "head_gap_blocks": 1,
            "oldest_unreached_wait_s": 1.000000,  # 恰好等于1.0s阈值
            "feed_age_s": 0.1,
            "node_age_s": 0.1,
        },
    }

    # 1. 恰好等于 1.0s: 仍属于瞬时延迟允许范围
    verdict_at_limit = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_at_limit.admitted is True
    assert verdict_at_limit.status == "ADMITTED_TRANSIENT_LAG"

    # 2. 超过阈值 1微秒: 1.000001s -> 持续滞后必须拒绝
    base_payload["raw_metrics"]["oldest_unreached_wait_s"] = 1.000001
    verdict_over_limit = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_over_limit.admitted is False
    assert verdict_over_limit.status == "REJECTED_SUSTAINED_LAG"
    assert "delta=0.0000s" in verdict_over_limit.reason or "delta=0.0001s" in verdict_over_limit.reason


def test_edge_threshold_freshness_boundary() -> None:
    now_wall = 1791414000.0
    base_payload = {
        "timestamp_wall": now_wall - 1.000000,  # 恰好 1.0s 新鲜度
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {
            "head_gap_blocks": 0,
            "oldest_unreached_wait_s": 0.0,
            "feed_age_s": 0.1,
            "node_age_s": 0.1,
        },
    }

    # 恰好 1.0s
    verdict_at_fresh = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_at_fresh.admitted is True

    # 超过 1.0s (1.001s)
    base_payload["timestamp_wall"] = now_wall - 1.001000
    verdict_stale = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_stale.admitted is False
    assert verdict_stale.status == "REJECTED_TIMESTAMP_STALE"


def test_edge_threshold_future_boundary() -> None:
    now_wall = 1791414000.0
    base_payload = {
        "timestamp_wall": now_wall + 0.500000,  # 恰好超前 0.5s 容忍限度
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {
            "head_gap_blocks": 0,
            "oldest_unreached_wait_s": 0.0,
        },
    }

    verdict_at_future = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_at_future.admitted is True

    # 超过 0.5s (0.501s)
    base_payload["timestamp_wall"] = now_wall + 0.501000
    verdict_future_reject = evaluate_health_admission(base_payload, now_wall=now_wall)
    assert verdict_future_reject.admitted is False
    assert verdict_future_reject.status == "REJECTED_TIMESTAMP_FUTURE"


# ---------------------------------------------------------------------------
# 4. 伪造健康状态防范测试 (Anti-Spoofing: NEVER trust status word alone)
# ---------------------------------------------------------------------------
def test_spoofed_status_word_alone_fails_closed() -> None:
    now_wall = 1791414000.0

    # 伪造案例 A: status 声明 ALIGNED_HEALTHY，但完全不给 raw_metrics
    payload_a = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
    }
    verdict_a = evaluate_health_admission(payload_a, now_wall=now_wall)
    assert verdict_a.admitted is False
    assert verdict_a.status == "UNKNOWN_REJECTED"

    # 伪造案例 B: status 声明 ALIGNED_HEALTHY，但 raw_metrics 中 wait_s = 3.5s
    payload_b = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {
            "head_gap_blocks": 0,
            "oldest_unreached_wait_s": 3.5,
        },
    }
    verdict_b = evaluate_health_admission(payload_b, now_wall=now_wall)
    assert verdict_b.admitted is False
    assert verdict_b.status == "REJECTED_SUSTAINED_LAG"

    # 伪造案例 C: status 声明 ALIGNED_HEALTHY，但 head_gap_blocks = 3 (状态与指标冲突)
    payload_c = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {
            "head_gap_blocks": 3,
            "oldest_unreached_wait_s": 0.2,
        },
    }
    verdict_c = evaluate_health_admission(payload_c, now_wall=now_wall)
    assert verdict_c.admitted is False
    assert verdict_c.status == "REJECTED_METRIC_INCONSISTENCY"


# ---------------------------------------------------------------------------
# 5. 时间戳异常格式与时钟异常测试 (Clock Skew & Extreme Timestamps)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_ts, expected_status", [
    (True, "REJECTED_TIMESTAMP_BOOLEAN"),
    (False, "REJECTED_TIMESTAMP_BOOLEAN"),
    (float("nan"), "REJECTED_TIMESTAMP_NON_FINITE"),
    (float("inf"), "REJECTED_TIMESTAMP_NON_FINITE"),
    (-float("inf"), "REJECTED_TIMESTAMP_NON_FINITE"),
    ("not_a_number", "REJECTED_TIMESTAMP_NON_NUMERIC"),
])
def test_clock_skew_and_extreme_timestamps(bad_ts: Any, expected_status: str) -> None:
    now_wall = 1791414000.0
    payload = {
        "timestamp_wall": bad_ts,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0},
    }
    verdict = evaluate_health_admission(payload, now_wall=now_wall)
    assert verdict.admitted is False
    assert verdict.status == expected_status


# ---------------------------------------------------------------------------
# 6. 负 Head Gap 语义测试 (Negative Head Gap Fails Closed)
# ---------------------------------------------------------------------------
def test_negative_head_gap_fails_closed() -> None:
    now_wall = 1791414000.0
    payload = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {
            "feed_seq_number": 500,
            "feed_expected_l2_head": 500,
            "node_head_number": 503,
            "head_gap_blocks": -3,  # 节点超前3块
            "oldest_unreached_wait_s": 0.0,
        },
    }
    verdict = evaluate_health_admission(payload, now_wall=now_wall)
    assert verdict.admitted is False
    assert verdict.status == "UNKNOWN_REJECTED"
    assert "negative_head_gap_unverified" in verdict.reason


# ---------------------------------------------------------------------------
# 7. P4 暂停标志与文件测试 (P4 Pause Guards Without Deletion)
# ---------------------------------------------------------------------------
def test_p4_pause_guard_field_and_file() -> None:
    now_wall = 1791414000.0

    # 1. 字段触发
    payload_flag = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "p4_pause_detected": True,
        "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0},
    }
    verdict_flag = evaluate_health_admission(payload_flag, now_wall=now_wall)
    assert verdict_flag.admitted is False
    assert verdict_flag.status == "REJECTED_P4_PAUSED"

    # 2. 文件触发 (使用 mkdtemp，严禁 cleanup/删除)
    tmp_dir = tempfile.mkdtemp(prefix="t041_test_p4_")
    pause_file_path = os.path.join(tmp_dir, "P4_PAUSE")
    with open(pause_file_path, "w", encoding="utf-8") as f:
        f.write("test_pause")

    payload_clean = {
        "timestamp_wall": now_wall - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0},
    }
    verdict_file = evaluate_health_admission(payload_clean, now_wall=now_wall, pause_path=pause_file_path)
    assert verdict_file.admitted is False
    assert verdict_file.status == "REJECTED_P4_PAUSED"
    # 注意：遵循规则，严禁 unlink/rmdir 清理该目录


# ---------------------------------------------------------------------------
# 8. 真实 T037 证据审计与退化检测 (T037 Evidence & Degenerate Check)
# ---------------------------------------------------------------------------
def test_t037_real_case_audit() -> None:
    audit_res = evaluate_t037_real_case(DEFAULT_T037_COLLECTOR_LOG, DEFAULT_T037_RUNTIME_LOG)

    # 校验提取的证据数据
    coll_info = audit_res["collector_exit_evidence"]
    assert coll_info["exact_rejected_status"] == "TRANSIENT_LAG_HEALTHY"
    assert coll_info["exit_code_reported_in_status"] == 42
    assert "health_not_aligned_status=TRANSIENT_LAG_HEALTHY" in str(coll_info["matched_guard_violation"])

    gate_info = audit_res["gate_runtime_evidence"]
    assert gate_info["fwd_total"] == 0
    assert gate_info["health_ok"] is True
    assert gate_info["last_lag_s"] == 0.92

    # 校验退化标识 (Rule 3)
    degen_info = audit_res["degeneration_analysis"]
    assert degen_info["is_degenerate"] is True
    assert degen_info["sample_count_n"] == 1
    assert "DEGENERATE" in degen_info["degen_reason"]


# ---------------------------------------------------------------------------
# 9. 源码锚点与 SHA256 审计 (Source Anchors Audit)
# ---------------------------------------------------------------------------
def test_source_anchors_audit() -> None:
    anchors = audit_source_anchors(DEFAULT_HEALTH_SOURCE, DEFAULT_GATE_SOURCE, DEFAULT_COLLECTOR_SOURCE)
    assert anchors["health_watcher"]["sha256"] != "FILE_NOT_FOUND"
    assert anchors["rpc_gate"]["sha256"] != "FILE_NOT_FOUND"
    assert anchors["collector"]["sha256"] != "FILE_NOT_FOUND"

    assert len(anchors["health_watcher"]["sha256"]) == 64
    assert len(anchors["rpc_gate"]["sha256"]) == 64
    assert len(anchors["collector"]["sha256"]) == 64


# ---------------------------------------------------------------------------
# 10. 全审计流程与报告产出测试 (Full Audit & Output Check)
# ---------------------------------------------------------------------------
def test_full_audit_execution() -> None:
    # 建立测试输出目录 (保留夹具，不删除)
    tmp_out = Path(tempfile.mkdtemp(prefix="t041_test_out_"))
    report = run_full_audit(out_dir=tmp_out)

    assert report["audit_version"] == "T041_v1.0"
    summary = report["summary"]
    assert summary["total_injected_frames"] == 11
    assert summary["passed_frame_checks"] == 11
    assert summary["frame_accuracy_ratio"] == 1.0

    out_json = tmp_out / "T041_healthadmission_audit.json"
    assert out_json.exists()
    assert out_json.stat().st_size > 500
