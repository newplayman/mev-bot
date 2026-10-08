import json
import pytest
from pathlib import Path
from tools.chain_census.t009_running_monitor import T009RunningMonitor


def test_analyze_block_continuity_complete_and_incomplete(tmp_path):
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
        collector_target_valid_seconds=100.0,
    )

    # 1. 模拟未达标窗口（不足100s）
    runtime_evidence_short = [
        {
            "type": "head",
            "number": 1000,
            "hash": "0x1",
            "timestamp": 1000,
            "received_epoch": 1000.1,
        },
        {
            "type": "block_footer",
            "block_number": 1000,
            "block_hash": "0x1",
            "block_timestamp": 1000,
            "consumer_lag_s": 0.1,
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1000.15,
        },
        {
            "type": "head",
            "number": 1001,
            "hash": "0x2",
            "timestamp": 1001,
            "received_epoch": 1001.1,
        },
        {
            "type": "block_footer",
            "block_number": 1001,
            "block_hash": "0x2",
            "block_timestamp": 1001,
            "consumer_lag_s": 0.12,
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1010.15,
        },
    ]

    res = monitor.analyze_block_continuity(runtime_evidence_short)
    assert res["complete_footers_count"] == 2
    assert res["continuity_intact"] is True
    assert res["actual_valid_seconds"] == pytest.approx(10.0)
    assert res["valid_seconds_delta"] == pytest.approx(-90.0)
    assert res["completion_ratio"] == pytest.approx(0.10)
    assert res["window_verdict_code"] == "WINDOW_TARGET_NOT_REACHED"
    assert "未达目标" in res["window_verdict_sentence"]
    assert "连续完整块数 2" in res["continuity_sentence"]

    # 2. 模拟达标窗口（>=100s）
    runtime_evidence_long = [
        {
            "type": "block_footer",
            "block_number": 1000,
            "block_hash": "0x1",
            "block_timestamp": 1000,
            "consumer_lag_s": 0.1,
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1000.0,
        },
        {
            "type": "block_footer",
            "block_number": 1001,
            "block_hash": "0x2",
            "block_timestamp": 1001,
            "consumer_lag_s": 0.1,
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1150.0,
        },
    ]
    res_long = monitor.analyze_block_continuity(runtime_evidence_long)
    assert res_long["actual_valid_seconds"] == pytest.approx(150.0)
    assert res_long["valid_seconds_delta"] == pytest.approx(50.0)
    assert res_long["window_verdict_code"] == "WINDOW_TARGET_REACHED"
    assert "达到或超过目标" in res_long["window_verdict_sentence"]


def test_analyze_block_continuity_broken_sequence(tmp_path):
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
        collector_target_valid_seconds=100.0,
    )
    broken_evidence = [
        {
            "type": "block_footer",
            "block_number": 1000,
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1000.0,
        },
        {
            "type": "block_footer",
            "block_number": 1003,  # 跳过 1001, 1002
            "complete": True,
            "status": "COMPLETE",
            "epoch": 1002.0,
        },
    ]
    res = monitor.analyze_block_continuity(broken_evidence)
    assert res["continuity_intact"] is False
    assert 1003 in res["missing_blocks"]
    assert "存在断号" in res["continuity_sentence"]


def test_analyze_api_and_orders_deduplication_and_degeneracy(tmp_path):
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )

    api_polls = [
        {
            "received_epoch": 100.0,
            "metadata": {
                "http_status": 200,
                "order_count": 0,
                "order_summaries": [],
            },
        },
        {
            "received_epoch": 101.0,
            "metadata": {
                "http_status": 200,
                "order_count": 1,
                "order_summaries": [{"order_hash": "0xaaa"}],
            },
        },
        {
            "received_epoch": 102.0,
            "metadata": {
                "http_status": 200,
                "order_count": 2,
                "order_summaries": [{"order_hash": "0xaaa"}, {"order_hash": "0xbbb"}],
            },
        },
    ]

    evaluations = [
        {
            "order_hash": "0xaaa",
            "is_gross_positive": False,
            "gas_status": "GAS_UNMEASURED",
            "net_profit_status": "UNMEASURED_NO_CALLBACK_EXACTCALL",
            "route_used": "TWO_HOP",
        }
    ]

    res = monitor.analyze_api_and_orders(api_polls, evaluations)
    assert res["total_api_polls"] == 3
    assert res["empty_responses_count"] == 1
    assert res["nonempty_responses_count"] == 2
    assert res["unique_orders_count"] == 2
    assert "0xaaa" in res["unique_orders"]
    assert "0xbbb" in res["unique_orders"]
    assert res["unique_orders"]["0xaaa"]["seen_count"] == 2
    assert res["unique_orders"]["0xbbb"]["seen_count"] == 1
    assert res["measured_poll_rps"] == pytest.approx(1.0)
    assert res["degeneracy_status"] == "DEGENERATE"
    assert "DEGENERATE" in res["degeneracy_explanation"]
    assert res["gas_unmeasured_count"] == 1
    assert res["net_profit_measured_count"] == 0


def test_manifest_and_delivery_generation(tmp_path):
    artifacts_dir = tmp_path / "artifacts"
    artifacts_dir.mkdir(parents=True)
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=artifacts_dir,
    )

    summary = {
        "preflight": {
            "ssh_connection": True,
            "p4_status": "ABSENT",
            "root_usage_percent": 63.0,
        },
        "block_analysis": {
            "actual_valid_seconds": 294.7,
            "valid_seconds_delta": -10805.3,
            "completion_ratio": 0.0265,
            "window_verdict_code": "WINDOW_TARGET_NOT_REACHED",
            "window_verdict_sentence": "有效采样时长 294.700s 未达目标 11100.000s（差值: -10805.300s，完成率: 2.65%）。",
            "complete_footers_count": 2881,
            "continuity_intact": True,
            "continuity_sentence": "完整 Footer 块号序列完全连续。",
        },
        "api_analysis": {
            "total_api_polls": 295,
            "unique_orders_count": 3,
            "total_evaluations": 53,
            "net_profit_measured_count": 0,
            "net_profit_finding": "净费用标记为 Unknown，确证次数为 0。",
            "degeneracy_status": "DEGENERATE",
            "degeneracy_explanation": "样本容量不足，标记为 DEGENERATE。",
        },
        "stop_reasons": ["NEWHEAD_CONSUMER_LAG_OUT_OF_RANGE:2.078s:limit=2.000s"],
        "supplemental_api_summary": {
            "http_status": 200,
            "order_count": 0,
            "body_bytes": 13,
        },
    }

    # 写假文件用于 manifest 校验
    (artifacts_dir / "commands.stdout.log").write_text("cmd", encoding="utf-8")
    (artifacts_dir / "preflight.json").write_text("{}", encoding="utf-8")
    (artifacts_dir / "periodic_states.jsonl").write_text("{}\n", encoding="utf-8")
    (artifacts_dir / "summary.json").write_text("{}", encoding="utf-8")
    (artifacts_dir / "supplemental_api_snapshot.json").write_text("{}", encoding="utf-8")
    (artifacts_dir / "REPORT.md").write_text("# Report", encoding="utf-8")

    monitor.generate_manifest_and_delivery(summary)

    assert monitor.manifest_json_path.exists()
    assert monitor.delivery_json_path.exists()

    manifest = json.loads(monitor.manifest_json_path.read_text(encoding="utf-8"))
    assert "commands.stdout.log" in manifest
    assert "sha256" in manifest["commands.stdout.log"]

    delivery = json.loads(monitor.delivery_json_path.read_text(encoding="utf-8"))
    assert delivery["window_verdict_code"] == "WINDOW_TARGET_NOT_REACHED"
    assert delivery["degeneracy_status"] == "DEGENERATE"
