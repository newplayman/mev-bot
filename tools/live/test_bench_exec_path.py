"""Unit tests for tools/live/bench_exec_path.py.

Verifies:
1. Benchmark runs offline for 5 orders without errors.
2. Every order reaches _send_raw and is refused as expected (refused_at_send_raw == 5).
3. Generated bench_exec_report.json has all required fields for v1 and v2.
4. Generated bench_exec_report.md exists and contains human-readable summary tables.
5. CLI main invocation works end-to-end with --fsync-probe.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.live.bench_exec_path import main, run_benchmark


def test_bench_exec_path_runs_and_reports_fields(tmp_path: Path):
    """Test programmatic execution of run_benchmark with 5 orders."""
    out_dir = tmp_path / "bench_out"
    report_data, md_report = run_benchmark(
        out_dir=out_dir,
        orders=5,
        mode="refuse",
        probe_fsync=True,
    )

    # 1. Check order completion
    assert report_data["v2"]["orders_dispatched"] == 5
    assert report_data["v2"]["refused_at_send_raw"] == 5
    assert report_data["v1"]["orders_dispatched"] == 5
    assert report_data["v1"]["refused_at_send_raw"] == 5

    # 2. Check files on disk
    json_file = out_dir / "bench_exec_report.json"
    md_file = out_dir / "bench_exec_report.md"
    assert json_file.is_file()
    assert md_file.is_file()

    disk_data = json.loads(json_file.read_text(encoding="utf-8"))
    assert disk_data["meta"]["orders_per_version"] == 5
    assert disk_data["meta"]["mode"] == "refuse"
    assert disk_data["meta"]["fsync_probe"] is not None
    assert disk_data["meta"]["fsync_probe"]["n"] == 1000

    # 3. Check section metrics completeness in v1 and v2
    for ver in ("v2", "v1"):
        ver_data = disk_data[ver]
        sm = ver_data["summary_metrics"]
        assert "process_to_send_raw_ms" in sm
        assert "pure_python_to_send_raw_ms" in sm
        assert "signing_ms" in sm
        assert "fsync_per_order_ms" in sm
        assert "fsync_before_send_per_order_ms" in sm
        assert "process_order_total_ms" in sm

        sections = ver_data["sections"]
        for expected_sec in (
            "_build_plan",
            "governor.evaluate",
            "governor.persist_state",
            "receipt_ledger.write",
            "submitter._check_caps_and_charge",
            "signer.sign_execute_arb",
            "_simulate",
            "_write_sim_record",
            "_journal",
            "_append",
            "os.fsync",
            "os.replace",
            "json.dumps",
        ):
            assert expected_sec in sections, f"Missing section {expected_sec} in {ver}"
            sec_stat = sections[expected_sec]
            assert "total_calls" in sec_stat
            assert "calls_per_order" in sec_stat
            assert "status" in sec_stat
            assert "inclusive_ms" in sec_stat
            assert "exclusive_ms" in sec_stat

        # Since n=5 < 20, status must be DEGENERATE
        assert sm["process_to_send_raw_ms"]["status"] == "DEGENERATE"
        assert sm["process_to_send_raw_ms"]["n"] == 5

    # 4. Check Markdown content
    disk_md = md_file.read_text(encoding="utf-8")
    assert "V2 核心耗时指标汇总" in disk_md
    assert "V1 核心耗时指标汇总" in disk_md
    assert "磁盘基线探针测算结果" in disk_md
    assert "V2 vs V1 对照组比对分析" in disk_md


def test_bench_exec_path_cli(tmp_path: Path):
    """Test CLI main() invocation."""
    out_dir = tmp_path / "cli_out"
    code = main(["--out-dir", str(out_dir), "--orders", "5", "--mode", "refuse"])
    assert code == 0
    assert (out_dir / "bench_exec_report.json").is_file()
    assert (out_dir / "bench_exec_report.md").is_file()
