"""
tests/test_w3leg_segment_safety.py -- 验证诊断段防覆写独占创建与时钟单调性
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from tools.shadow.w3leg_segment_collector import (
    ExclusiveFileOpener,
    run_segment_collection,
)


def test_exclusive_file_opener_refuses_overwrite(tmp_path):
    target = tmp_path / "protected_target.log"
    target.write_text("INITIAL_CONTENT")

    with pytest.raises(FileExistsError):
        ExclusiveFileOpener.open_exclusive_writer(target)

    with pytest.raises(FileExistsError):
        ExclusiveFileOpener.open_exclusive_binary_writer(target)

    # 验证原文件内容未被破坏
    assert target.read_text() == "INITIAL_CONTENT"


def test_segment_collector_mock_mode_lifecycle_and_monotonicity(tmp_path):
    base_dir = tmp_path / "artifact_base"
    base_dir.mkdir(parents=True)

    adapter_script = Path(__file__).resolve().parent.parent / "tools" / "shadow" / "w3leg_node_adapter.py"
    res = run_segment_collection(
        base_artifact_dir=base_dir,
        max_duration_s=5.0,
        adapter_script_path=adapter_script,
        mock_mode=True,
    )

    seg_dir = Path(res["segment_dir"])
    assert seg_dir.exists()
    assert (seg_dir / "node_shadow.identity.json").exists()
    assert (seg_dir / "node_shadow.pid").exists()
    assert (seg_dir / "raw_stream.jsonl").exists()
    assert (seg_dir / "raw_stream.command.log").exists()
    assert (seg_dir / "node_shadow.stopped.json").exists()

    # 验证单调时钟约束
    assert res["mono_end_ns"] >= res["mono_start_ns"]
    assert res["duration_s"] >= 0.0

    # 验证再次尝试创建同名目录引发 FileExistsError
    with pytest.raises(FileExistsError):
        os.makedirs(seg_dir, exist_ok=False)


def test_segment_collector_yield_directive_stops_before_start(tmp_path):
    base_dir = tmp_path / "artifact_yield"
    base_dir.mkdir(parents=True)
    directives_file = base_dir / "PARENT_DIRECTIVES_CN.md"
    directives_file.write_text("STOP_NOW: 1\n")

    res = run_segment_collection(
        base_artifact_dir=base_dir,
        max_duration_s=5.0,
        mock_mode=True,
    )

    assert "STOPPED_BEFORE_START" in res["action"]
    assert res["pid"] is None
    assert res["frames_received"] == 0
