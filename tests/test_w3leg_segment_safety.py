"""
tests/test_w3leg_segment_safety.py -- 验证诊断段防覆写独占创建、节点单一时钟单调性、G3对齐及反例护栏
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from tools.shadow.w3leg_node_adapter import (
    FakeWsTransport,
    NitroWSShadowCollector,
    SecurityDisciplineViolation,
    load_formal_pool_whitelist,
    parse_formal_pool_whitelist_bytes,
)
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
    assert (seg_dir / "remote_kill.proof.json").exists()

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


def test_segment_events_and_clock_epoch_alignment(tmp_path):
    base_dir = tmp_path / "artifact_align"
    base_dir.mkdir(parents=True)

    adapter_script = Path(__file__).resolve().parent.parent / "tools" / "shadow" / "w3leg_node_adapter.py"
    res = run_segment_collection(
        base_artifact_dir=base_dir,
        max_duration_s=5.0,
        adapter_script_path=adapter_script,
        mock_mode=True,
    )

    seg_dir = Path(res["segment_dir"])
    stream_file = seg_dir / "raw_stream.jsonl"
    assert stream_file.exists()

    records = []
    with open(stream_file, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))

    assert len(records) > 0

    # 1. 验证事件类型包含 READY, HEARTBEAT, STREAM_END, CLOSEOUT_EOF
    types = [r.get("type") for r in records]
    assert "INPUT_BINDING" in types
    assert "READY" in types
    assert "STREAM_END" in types
    assert "CLOSEOUT_EOF" in types

    # 2. 验证所有记录绑定统一的 segment_id / stream_id 与 clock_identity
    expected_stream_id = res["segment_id"]
    clock_identities = []
    for r in records:
        assert r.get("stream_id") == expected_stream_id
        assert r.get("segment_id") == expected_stream_id
        cid = r.get("clock_identity")
        assert isinstance(cid, dict)
        assert cid.get("source") == "node_monotonic"
        assert cid.get("host_id") is not None
        assert cid.get("epoch_id") is not None
        clock_identities.append((cid["source"], cid["host_id"], cid["epoch_id"]))

    # 验证同一段内所有记录的时钟身份严格唯一
    assert len(set(clock_identities)) == 1

    # 3. 验证 READY 在收到 ACK 之后才发射，且带有 subscription ID
    ready_rec = next(r for r in records if r["type"] == "READY")
    assert ready_rec["chain_id"] == 4663
    assert ready_rec["nice_level"] == 19
    assert ready_rec["new_heads_sub_id"] is not None
    assert ready_rec["logs_sub_id"] is not None

    # 4. 验证 G3 window metrics 解析器对该数据流无 clock mismatch 异常
    g3_metrics_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-state/tools/shadow/w3leg_window_metrics.py")
    if g3_metrics_path.exists():
        import subprocess
        out_json = tmp_path / "g3_out.json"
        out_md = tmp_path / "g3_out.md"
        g3_run = subprocess.run([
            sys.executable, str(g3_metrics_path),
            "-i", str(stream_file),
            "--output-json", str(out_json),
            "--output-markdown", str(out_md),
        ], capture_output=True, text=True, check=False)

        assert g3_run.returncode == 0, f"G3 metrics run failed: {g3_run.stderr}"
        g3_data = json.loads(out_json.read_text())
        # G3 验证公共有效窗口成功识别，时钟身份匹配
        assert g3_data.get("common_clock_identity") is not None
        assert "CLOCK_IDENTITY_MISMATCH" not in g3_data.get("common_window_reason", "")
        assert "MISSING_CLOCK_IDENTITY" not in g3_data.get("common_window_reason", "")
        # 验证单流下窗口识别为 VERIFIED_READY_TO_END_OR_HEARTBEAT
        stream_win = g3_data.get("stream_windows", {}).get(expected_stream_id, {})
        assert stream_win.get("reason") == "VERIFIED_READY_TO_END_OR_HEARTBEAT"
        assert stream_win.get("duration_seconds") is not None
        assert stream_win.get("duration_seconds") > 0.0


def test_fail_closed_on_whitelist_corruption(tmp_path):
    # 反例：篡改白名单 SHA256 必须 fail closed
    corrupt_bytes = b'["0x0000000000000000000000000000000000000001"]'
    with pytest.raises(SecurityDisciplineViolation) as exc:
        parse_formal_pool_whitelist_bytes(corrupt_bytes)
    assert "POOL_WHITELIST_SHA256_MISMATCH" in str(exc.value)

    # 反例：空白名单
    with pytest.raises(SecurityDisciplineViolation):
        parse_formal_pool_whitelist_bytes(b"")


@pytest.mark.asyncio
async def test_no_ready_before_ack_is_received():
    # 反例：未收到 ACK 前，绝不发射 READY
    class HangingTransport:
        async def send(self, msg): pass
        async def recv(self):
            await asyncio.sleep(0.5)
            raise EOFError()

    collector = NitroWSShadowCollector(
        is_mock_fixture=True,
        transport=HangingTransport(),
        stream_to_stdout=False,
    )
    assert not collector.ready_emitted
    summary = await collector.run_collector_loop(max_duration_s=0.1)
    # 验证未收到 ACK 前未假冒 READY
    assert not collector.ready_emitted
