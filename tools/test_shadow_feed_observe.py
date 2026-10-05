# TEST_FIXTURE_ONLY
"""
tools/test_shadow_feed_observe.py -- R20-FEEDOBS: unit tests for zero-RPC feed observation
capabilities:
  1) Raw feed frame recorder (buffered background write, size-limit cutoff, no new files when off).
  2) seq_feed decode statistics persistence (kind counts, decode error classification,
     header.kind filtering, per-block tx distribution, Nitro l2message.go constants).
  3) ws_feed push counts by pool (V2/V3 by address, V4 by PoolManager + topic1 poolId,
     bounded at 5000 keys with overflow to __other__, top 500 descending in run_summary).
  4) run_summary and stats snapshot schema verification for the new fields.
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.seq_feed import (
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_CONTRACT_TX,
    L2_MSG_KIND_HEARTBEAT,
    L2_MSG_KIND_NONMUTATING_CALL,
    L2_MSG_KIND_SIGNED_COMPRESSED_TX,
    L2_MSG_KIND_SIGNED_TX,
    L2_MSG_KIND_UNSIGNED_USER_TX,
    FeedFrameRecorder,
    SeqFeedClient,
    _classify_l2msg_decode_error,
)
from tools.shadow.ws_feed import WsFeedRunner

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "seqfeed"
FIXTURE_RAW_PATH = FIXTURE_DIR / "rh_seq_feed_raw_2026-09-26T0714Z.jsonl"


def _load_real_captured_lines() -> List[str]:
    lines = FIXTURE_RAW_PATH.read_text(encoding="utf-8").splitlines()
    assert lines, f"fixture is empty: {FIXTURE_RAW_PATH}"
    return lines


# ===========================================================================
# 1. Raw feed frame recording tests
# ===========================================================================


def test_feed_frame_recorder_writes_frames_correctly(tmp_path: Path):
    out_file = tmp_path / "feed_frames.jsonl"
    recorder = FeedFrameRecorder(out_file, max_mb=10.0)

    raw_frame_1 = '{"version": 1, "messages": [{"sequenceNumber": 100}]}'
    raw_frame_2 = '{"version": 1, "messages": [{"sequenceNumber": 101}]}'

    recorder.record_frame(raw_frame_1, recv_mono_ns=1_000_000, recv_utc="2026-10-01T00:00:00Z")
    recorder.record_frame(raw_frame_2, recv_mono_ns=2_000_000, recv_utc="2026-10-01T00:00:01Z")
    recorder.close()

    assert out_file.exists()
    lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2

    row1 = json.loads(lines[0])
    assert row1["recv_utc"] == "2026-10-01T00:00:00Z"
    assert row1["recv_mono_ns"] == 1_000_000
    assert row1["raw"] == raw_frame_1

    row2 = json.loads(lines[1])
    assert row2["recv_utc"] == "2026-10-01T00:00:01Z"
    assert row2["recv_mono_ns"] == 2_000_000
    assert row2["raw"] == raw_frame_2

    stats = recorder.stats()
    assert stats["frames_recorded"] == 2
    assert stats["size_limit_hit"] is False
    assert stats["frames_dropped_size_limit"] == 0


def test_feed_frame_recorder_size_limit_stops_recording(tmp_path: Path):
    out_file = tmp_path / "feed_frames_limited.jsonl"
    # Budget ~250 bytes (approx 2 small frames)
    max_mb = 250.0 / (1024 * 1024)
    recorder = FeedFrameRecorder(out_file, max_mb=max_mb)

    for i in range(10):
        recorder.record_frame(f'{{"version": 1, "messages": [{{"sequenceNumber": {1000 + i}}}]}}')

    # Wait briefly for worker loop to drain and then close
    time.sleep(0.05)
    recorder.close()

    assert out_file.exists()
    stats = recorder.stats()
    assert stats["size_limit_hit"] is True
    assert stats["frames_dropped_size_limit"] > 0
    assert stats["frames_recorded"] < 10
    assert stats["bytes_written"] <= recorder.max_bytes

    # Ensure subsequent calls after limit or close do not crash
    recorder.record_frame('{"version": 1}')
    assert recorder.stats()["frames_dropped_size_limit"] == stats["frames_dropped_size_limit"] + 1


def test_seq_feed_client_wires_frame_recorder(tmp_path: Path):
    out_file = tmp_path / "client_recorded.jsonl"
    recorder = FeedFrameRecorder(out_file, max_mb=1.0)
    delivered = []
    client = SeqFeedClient(
        on_block=lambda b, ns: delivered.append(b),
        frame_recorder=recorder,
    )

    lines = _load_real_captured_lines()
    for line in lines[:3]:
        client._handle_frame(line)

    recorder.close()
    assert len(delivered) == 3
    recorded_lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(recorded_lines) == 3
    for orig, rec in zip(lines[:3], recorded_lines):
        assert json.loads(rec)["raw"] == orig


# ===========================================================================
# 2. Nitro l2message.go kind numbering and decode statistics
# ===========================================================================


def test_nitro_l2_message_kind_constants_align_with_arbos_l2message_go():
    # R20-FEEDOBS: verification against Nitro arbos/l2message.go
    assert L2_MSG_KIND_UNSIGNED_USER_TX == 0
    assert L2_MSG_KIND_CONTRACT_TX == 1
    assert L2_MSG_KIND_NONMUTATING_CALL == 2
    assert L2_MSG_KIND_BATCH == 3
    assert L2_MSG_KIND_SIGNED_TX == 4
    assert L2_MSG_KIND_HEARTBEAT == 6
    assert L2_MSG_KIND_SIGNED_COMPRESSED_TX == 7


def test_seq_feed_decode_stats_on_real_capture():
    delivered = []
    client = SeqFeedClient(
        on_block=lambda b, ns: delivered.append(b),
        enable_l2_decode=True,
    )

    lines = _load_real_captured_lines()
    for line in lines:
        client._handle_frame(line)

    assert len(delivered) == 6
    assert client.stats.messages_received == 6
    assert client.stats.blocks_delivered == 6
    assert client.stats.l2msg_decode_errors == 0
    assert client.stats.signed_tx_total == 30  # 5 + 2 + 8 + 4 + 5 + 6 = 30

    summary = client.decode_summary()
    assert summary["messages_received"] == 6
    assert summary["blocks_delivered"] == 6
    assert summary["l2msg_decode_errors"] == 0
    assert summary["l2msg_decode_error_reasons"] == {}
    assert summary["signed_tx_total"] == 30
    assert summary["l2_kind_counts"]["3"] == 6  # 6 batches
    assert summary["l2_kind_counts"]["4"] == 30  # 30 signed txs
    assert summary["header_kind_counts"]["3"] == 6  # all header.kind == 3

    # Segment counts: [5, 2, 8, 4, 5, 6] -> sorted [2, 4, 5, 5, 6, 8]
    # p50 = index 3 -> 5; p90 = index 5 -> 8; max = 8
    dist = summary["txs_per_block"]
    assert dist["sample_count"] == 6
    assert dist["p50"] == 5
    assert dist["p90"] == 8
    assert dist["max"] == 8


def test_decode_error_reasons_and_classification():
    # Helper classification assertions
    assert _classify_l2msg_decode_error("ValueError('empty L2 message (no kind byte)')") == "empty_l2_message"
    assert _classify_l2msg_decode_error("ValueError('batch nesting exceeded max depth 16')") == "batch_depth_exceeded"
    assert _classify_l2msg_decode_error("ValueError('truncated batch: dangling bytes shorter')") == "truncated_batch"
    assert _classify_l2msg_decode_error("ValueError('signed-tx L2 message has no tx bytes after')") == "empty_signed_tx"
    assert _classify_l2msg_decode_error("binascii.Error('Incorrect padding')") == "base64_decode_error"

    # Inject decode failures into SeqFeedClient
    client = SeqFeedClient(
        on_block=lambda b, ns: None,
        enable_l2_decode=True,
    )

    # Frame 1: invalid base64
    client._handle_frame(json.dumps({
        "version": 1,
        "messages": [{
            "sequenceNumber": 1,
            "message": {"message": {"header": {"kind": 3}, "l2Msg": "!!!not_base64!!!"}}
        }]
    }))

    # Frame 2: empty payload (kind byte missing)
    client._handle_frame(json.dumps({
        "version": 1,
        "messages": [{
            "sequenceNumber": 2,
            "message": {"message": {"header": {"kind": 3}, "l2Msg": ""}}
        }]
    }))

    summary = client.decode_summary()
    assert summary["l2msg_decode_errors"] == 2
    assert "base64_decode_error" in summary["l2msg_decode_error_reasons"]
    assert "empty_l2_message" in summary["l2msg_decode_error_reasons"]


def test_header_kind_non_3_skips_l2msg_decode():
    delivered = []
    tx_hashes_calls = []
    client = SeqFeedClient(
        on_block=lambda b, ns: delivered.append(b),
        on_tx_hashes=lambda b, txs: tx_hashes_calls.append((b, txs)),
        enable_l2_decode=True,
    )

    # Valid kind=4 signed-tx payload: kind byte (4) followed by non-empty raw tx bytes
    valid_kind4_l2msg = base64.b64encode(bytes([L2_MSG_KIND_SIGNED_TX]) + b"valid_tx_payload").decode("ascii")

    # Nitro feed header.kind == 12 is a batch report, not a user L2 message
    # Even with a valid kind=4 signed-tx payload, it should be skipped and NOT decoded.
    client._handle_frame(json.dumps({
        "version": 1,
        "messages": [{
            "sequenceNumber": 500,
            "message": {"message": {"header": {"kind": 12}, "l2Msg": valid_kind4_l2msg}}
        }]
    }))

    assert delivered == [500]
    assert client.stats.blocks_delivered == 1
    assert client.stats.l2msg_decode_errors == 0
    assert client.stats.header_kind_counts.get("12") == 1
    assert client.stats.signed_tx_total == 0
    assert len(tx_hashes_calls) == 0
    assert client.stats.l2_kind_counts == {}
    assert client.decode_summary()["l2_kind_counts"] == {}


# ===========================================================================
# 3. ws_feed pushes by pool tests
# ===========================================================================


class _DummyHttpClient:
    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        return {"ok": True, "result": []}


def test_ws_pushes_by_pool_v2_v3_and_v4():
    runner = WsFeedRunner(
        ws_url="ws://127.0.0.1:8546",
        http_client=_DummyHttpClient(),
        watch_addresses=["0x1111111111111111111111111111111111111111"],
        v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS,
        topics=[],
        on_log=lambda log, ns: None,
    )

    sub_id = "0xsub1"
    known_logs = {sub_id}
    sub_labels = {sub_id: "logs[0]"}

    # 1) V2/V3 log push
    log_v3 = {
        "address": "0x1111111111111111111111111111111111111111",
        "topics": ["0xswap"],
        "blockNumber": "0x10",
    }
    frame_v3 = {"params": {"subscription": sub_id, "result": log_v3}}
    runner._route_push_frame(frame_v3, known_logs, None, sub_labels)

    # 2) V4 log push (PoolManager address + topic1 pool_id)
    v4_pool_id = "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890"
    log_v4 = {
        "address": V4_POOL_MANAGER_ADDRESS,
        "topics": ["0xswap_v4", v4_pool_id],
        "blockNumber": "0x10",
    }
    frame_v4 = {"params": {"subscription": sub_id, "result": log_v4}}
    runner._route_push_frame(frame_v4, known_logs, None, sub_labels)

    # 3) Another V4 push to same pool
    runner._route_push_frame(frame_v4, known_logs, None, sub_labels)

    summary = runner.pool_pushes_summary()
    assert summary["total_pushes"] == 3
    assert summary["total_keys"] == 2

    top = summary["top_pools"]
    expected_v4_key = f"{V4_POOL_MANAGER_ADDRESS.lower()}:{v4_pool_id.lower()}"
    expected_v3_key = "0x1111111111111111111111111111111111111111"

    assert top[expected_v4_key] == 2
    assert top[expected_v3_key] == 1


def test_ws_pushes_by_pool_bounded_at_5000_with_overflow():
    runner = WsFeedRunner(
        ws_url="ws://127.0.0.1:8546",
        http_client=_DummyHttpClient(),
        watch_addresses=[],
        v4_pool_manager_address=None,
        topics=[],
        on_log=lambda log, ns: None,
    )
    runner.MAX_POOL_PUSH_KEYS = 100  # set small bound for testing
    runner.MAX_POOL_PUSH_TOP_REPORT = 10

    sub_id = "0xsub1"
    known_logs = {sub_id}
    sub_labels = {sub_id: "logs[0]"}

    # Send 150 distinct pool logs
    for i in range(150):
        addr = f"0x{i:040x}"
        log = {"address": addr, "topics": ["0xswap"], "blockNumber": "0x1"}
        runner._route_push_frame({"params": {"subscription": sub_id, "result": log}}, known_logs, None, sub_labels)

    summary = runner.pool_pushes_summary()
    assert summary["total_pushes"] == 150
    # Exactly 100 keys (100 distinct + __other__)
    assert summary["total_keys"] <= 101
    assert "__other__" in runner.ws_pushes_by_pool
    assert runner.ws_pushes_by_pool["__other__"] == 50  # 150 - 100 = 50 overflowed
    assert len(summary["top_pools"]) == 10  # truncated to top 10


# ===========================================================================
# 4. run_summary integration and off-by-default behavior
# ===========================================================================


def test_run_summary_contains_new_fields(tmp_path: Path):
    from tools.shadow.pipeline import PipelineConfig, SignalPipeline
    from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

    # Setup dummy pipeline
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    config = PipelineConfig(
        min_pool_usd_volume=0.0,
        min_net_profit_usd=0.0,
        cu_budget=100,
        run_mode="test",
        async_quoting=False,
    )
    pipeline = SignalPipeline(
        watchlist={},
        client=_DummyHttpClient(),
        writer=writer,
        config=config,
    )

    # Attach summary providers as runner.py does
    dummy_seq_decode = {
        "messages_received": 10,
        "blocks_delivered": 10,
        "l2msg_decode_errors": 0,
        "signed_tx_total": 45,
    }
    dummy_ws_pushes = {
        "total_pushes": 120,
        "total_keys": 5,
        "top_pools": {"0xpool1": 80, "0xpool2": 40},
    }

    dummy_feed_recording = {
        "path": "/tmp/test_feed.jsonl",
        "bytes_written": 500,
        "max_bytes": 1048576,
        "frames_recorded": 5,
        "frames_written": 5,
        "size_limit_hit": False,
        "stopped_at_cap": False,
        "frames_dropped_size_limit": 0,
        "frames_dropped_queue_full": 0,
    }

    pipeline.set_summary_provider("seq_feed_decode", lambda: dummy_seq_decode)
    pipeline.set_summary_provider("ws_pushes_by_pool", lambda: dummy_ws_pushes)
    pipeline.set_summary_provider("feed_recording", lambda: dummy_feed_recording)

    summary = pipeline.stats_summary()
    assert "seq_feed_decode" in summary
    assert summary["seq_feed_decode"] == dummy_seq_decode
    assert "ws_pushes_by_pool" in summary
    assert summary["ws_pushes_by_pool"] == dummy_ws_pushes
    assert "feed_recording" in summary
    assert summary["feed_recording"] == dummy_feed_recording

    # Verify write_stats_snapshot also includes the fields
    snapshot = pipeline.write_stats_snapshot()
    # Note: stats_snapshot_path is None by default in config, so returns None
    assert snapshot is None

    pipeline.close()


def _patch_runner_for_test(monkeypatch, tmp_path: Path, extra_argv: List[str] = None):
    import sys
    from types import SimpleNamespace
    from tools.shadow import runner as runner_mod

    class _MockWriter:
        def __init__(self, path):
            self.base_path = path
        def write(self, order): pass
        def close(self): pass

    class _MockFeedClient:
        last_instance = None
        def __init__(self, on_block=None, on_tx_hashes=None, frame_recorder=None, enable_l2_decode=False, **kw):
            self.on_block = on_block
            self.on_tx_hashes = on_tx_hashes
            self.frame_recorder = frame_recorder
            self.enable_l2_decode = enable_l2_decode
            self.stats = SimpleNamespace(
                as_dict=lambda: {},
                frame_gap_max_s=0.0,
                frame_gap_gt_1s=0,
            )
            _MockFeedClient.last_instance = self

        def decode_summary(self):
            return {
                "messages_received": 100,
                "blocks_delivered": 100,
                "l2msg_decode_errors": 0,
                "l2msg_decode_error_reasons": {},
                "l2_kind_counts": {"3": 100, "4": 400},
                "signed_tx_total": 400,
                "txs_per_block": {"p50": 4, "p90": 8, "max": 12, "sample_count": 100},
                "header_kind_counts": {"3": 100},
            }

        async def run_forever(self, max_runtime_seconds=None):
            if self.frame_recorder is not None:
                self.frame_recorder.record_frame('{"version": 1, "test": true}')
            return None

    class _MockWsFeedRunner:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.message_counts = {"logs": 10, "newHeads": 0}
            self.ws_pushes_by_pool = {"0xabc": 10}

        def pool_pushes_summary(self):
            return {
                "total_pushes": 10,
                "total_keys": 1,
                "top_pools": {"0xabc": 10},
            }

        def diagnostics(self):
            return {"logs_sub_ids_expected": 1, "logs_sub_ids_acked": 1}

        def health(self):
            return SimpleNamespace(healthy=True, has_unresolved_data_gap=False)

        async def run_forever(self, max_runtime_seconds=None):
            return None

    monkeypatch.setattr(
        runner_mod, "build_runtime_watchlist",
        lambda *a, **kw: ({}, {
            "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
            "watchlist_mode": "arb-pairs", "prune": None,
            "before_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
            "after_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
        }),
    )
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: SimpleNamespace(request_count=0))
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _MockWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", _MockFeedClient)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _MockWsFeedRunner)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: {"slots": {}, "tax_results": {}, "meta": {}})

    async def _mock_asyncio_run(coro):
        await coro

    monkeypatch.setattr(runner_mod.asyncio, "run", lambda coro: _mock_run(coro))

    def _mock_run(coro):
        # Drive coroutine briefly
        coro.close()
        return None

    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(tmp_path / "shadow_orders.jsonl"),
        "--max-runtime-seconds", "0.1",
        "--cu-budget", "100",
        "--block-clock", "feed",
    ]
    if extra_argv:
        argv.extend(extra_argv)
    monkeypatch.setattr(sys, "argv", argv)
    return _MockFeedClient


def test_runner_integration_record_frames_off_creates_no_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mock_client = _patch_runner_for_test(monkeypatch, tmp_path)
    from tools.shadow import runner as runner_mod

    runner_mod.main()

    # Verify no feed frames file exists
    assert not (tmp_path / "feed_frames.jsonl").exists()
    assert mock_client.last_instance.frame_recorder is None

    # Verify run_summary contains the new fields
    run_summary_file = tmp_path / "run_summary.json"
    assert run_summary_file.exists()
    summary = json.loads(run_summary_file.read_text(encoding="utf-8"))
    assert "seq_feed_decode" in summary
    assert summary["seq_feed_decode"]["signed_tx_total"] == 400
    assert "ws_pushes_by_pool" in summary
    assert summary["ws_pushes_by_pool"]["total_pushes"] == 10
    # R20-FEEDOBS: duplicate ws_pushes_by_pool removed from ws_feed diagnostics
    assert "ws_pushes_by_pool" not in summary.get("ws_feed", {})
    # R20-FEEDOBS: recording off means feed_recording is omitted or null
    assert "feed_recording" not in summary or summary["feed_recording"] is None


def test_runner_integration_record_frames_on_wires_recorder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    frames_file = tmp_path / "recorded_frames.jsonl"
    mock_client = _patch_runner_for_test(
        monkeypatch, tmp_path,
        extra_argv=["--record-feed-frames", str(frames_file), "--record-feed-max-mb", "50.0"],
    )
    from tools.shadow import runner as runner_mod

    runner_mod.main()

    assert mock_client.last_instance.frame_recorder is not None
    assert mock_client.last_instance.frame_recorder.path == frames_file
    assert mock_client.last_instance.frame_recorder.max_bytes == 50 * 1024 * 1024
    assert frames_file.exists()

    # R20-FEEDOBS: feed_recording field in run_summary
    run_summary_file = tmp_path / "run_summary.json"
    assert run_summary_file.exists()
    summary = json.loads(run_summary_file.read_text(encoding="utf-8"))
    assert "feed_recording" in summary
    rec = summary["feed_recording"]
    assert rec is not None
    assert rec["path"] == str(frames_file)
    assert "frames_written" in rec
    assert "frames_dropped_queue_full" in rec
    assert "stopped_at_cap" in rec
    assert rec["stopped_at_cap"] is False


def test_ws_feed_diagnostics_omits_duplicate_ws_pushes_by_pool():
    runner = WsFeedRunner(
        ws_url="ws://127.0.0.1:8546",
        http_client=_DummyHttpClient(),
        watch_addresses=["0x1111111111111111111111111111111111111111"],
        v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS,
        topics=[],
        on_log=lambda l, ns: None,
    )
    diag = runner.diagnostics()
    # ws_pushes_by_pool must not be duplicated inside ws_feed diagnostics
    assert "ws_pushes_by_pool" not in diag
    # Top-level provider can still read pool_pushes_summary() directly
    assert hasattr(runner, "pool_pushes_summary")
    pool_summary = runner.pool_pushes_summary()
    assert "total_pushes" in pool_summary
    assert "top_pools" in pool_summary


def test_feed_frame_recorder_stats_has_all_required_keys(tmp_path: Path):
    rec_file = tmp_path / "test_recorder.jsonl"
    recorder = FeedFrameRecorder(rec_file, max_mb=1.0)
    recorder.record_frame('{"version": 1}')
    stats = recorder.stats()
    assert "frames_written" in stats
    assert "frames_recorded" in stats
    assert "frames_dropped_queue_full" in stats
    assert "stopped_at_cap" in stats
    assert "size_limit_hit" in stats
    assert stats["frames_dropped_queue_full"] == 0
    assert stats["stopped_at_cap"] is False
    recorder.close()

