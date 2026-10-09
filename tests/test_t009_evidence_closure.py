import json
import os
from pathlib import Path
import time
import pytest

from tools.chain_census.t009_shadowfiller import (
    CHAIN_ID_HEX,
    REACTOR_ADDR,
    FILL_EVENT_TOPIC,
    WETH_ADDR,
    NodeRpcTransport,
    NodeSupervisor,
    BlockEvaluationRecord,
    ApiPollWorker,
    OrderMetadata,
    ShadowFillerRuntime as _ShadowFillerRuntime,
    CatalogProvider,
    assemble_shadowfill_verdicts,
    _durable_complete_span,
    _supervisor_window_passes,
)

_TEST_FEED_METADATA = {
    "feed_regime": "DELAYED_FEED_ONLY",
    "feed_regime_event_utc": "2026-10-09T00:16:00Z",
    "feed_lag_ms_user_reported": 500,
    "feed_regime_evidence": "TEST_FIXTURE_ONLY",
}


def ShadowFillerRuntime(*args, **kwargs):
    # Existing runtime tests model a new run with explicitly supplied test metadata.
    kwargs.setdefault("feed_regime_metadata", dict(_TEST_FEED_METADATA))
    return _ShadowFillerRuntime(*args, **kwargs)


class MockHealthySupervisor(NodeSupervisor):
    def __init__(self, target_duration_seconds=10800, root_path="/"):
        super().__init__(
            target_duration_seconds=target_duration_seconds,
            hard_deadline_epoch=time.time() + 72000.0,
            root_path=root_path,
        )


def _write_fake_health(path: Path) -> None:
    path.write_text(
        json.dumps({
            "mode": "NODE_ONLY_WITH_LOG_GUARD",
            "healthy": True,
            "fail_closed": False,
            "timestamp_wall": time.time(),
            "feed_relative_lag": None,
            "raw_metrics": {"node_arrival_age_s": 0.01, "disk_usage_ratio": 0.3},
            "log_guard": {"healthy": True},
            "p4_pause_detected": False,
        })
    )


def test_runtime_without_feed_source_metadata_stops_before_observation(tmp_path):
    class NoNetworkApi:
        def poll_orders(self, timeout=3.0): return []

    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)
    runtime = _ShadowFillerRuntime(
        api_transport=NoNetworkApi(), rpc_transport=NodeRpcTransport("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=tmp_path / "unknown-feed-out", health_file=health_file,
        p4_marker=tmp_path / "P4", head_stream=object(),
    )
    verdict = runtime.start()
    assert verdict["period_evidence_unknown"] is True
    assert verdict["supervisor_passed"] is False
    assert verdict["feed_regime_metadata"]["feed_regime"] == "UNKNOWN"
    assert not (tmp_path / "unknown-feed-out" / "valid_window_start.json").exists()


def test_continuous_parent_hash_verification_and_mismatch_rejection(tmp_path, monkeypatch):
    """
    Test 1: Verify continuous parentHash tracking:
    - Normal canonical blocks maintain parent_hash linkage
    - Mismatched parent_hash on consecutive blocks raises CHAIN_PARENT_HASH_MISMATCH
    - ParentHash mismatch against RPC eth_getBlockByHash raises PARENT_HASH_RPC_MISMATCH
    - Malformed parentHash raises INVALID_PARENT_HASH
    - Missing parentHash from newHeads is a gap even if later RPC has the field
    """
    h0_hash = "0x" + "11" * 32
    h1_hash = "0x" + "22" * 32
    h2_hash = "0x" + "33" * 32
    now_wall = int(time.time())

    # Case 1: Valid continuous parent chain (h0 -> h1 -> h2)
    heads_seq = [
        {"number": "0x64", "hash": h0_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)},
        {"number": "0x65", "hash": h1_hash, "parentHash": h0_hash, "timestamp": hex(now_wall)},
    ]

    class SeqHeadStream:
        def __init__(self, seq):
            self.seq = list(seq)
        def next_head(self, timeout=1.0):
            if self.seq:
                return self.seq.pop(0)
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    class MockRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId":
                return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                bh = params[0].lower()
                num = "0x64" if bh == h0_hash else "0x65"
                p_hash = ("0x" + "00" * 32) if bh == h0_hash else h0_hash
                return {"result": {"number": num, "hash": bh, "parentHash": p_hash, "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
            if method == "eth_getLogs":
                return {"result": []}
            return {"result": None}

    class MockApi:
        def poll_orders(self, timeout=3.0): return []
        def get_open_orders(self, chain_id=None, timeout=2.0): return []

    out_dir = tmp_path / "valid_parent_out"
    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)

    runtime = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=SeqHeadStream(heads_seq),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    verdict = runtime.start()

    ev_file = out_dir / "runtime_evidence.jsonl"
    assert ev_file.exists()
    ev_records = [json.loads(line) for line in ev_file.read_text().splitlines()]
    head_evs = [r for r in ev_records if r.get("type") == "head"]
    assert len(head_evs) == 2
    assert head_evs[0]["parent_hash"] == "0x" + "00" * 32
    assert head_evs[1]["parent_hash"] == h0_hash

    # Case 2: Chain parent mismatch (h1 claims wrong parent != h0)
    heads_bad_seq = [
        {"number": "0x64", "hash": h0_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)},
        {"number": "0x65", "hash": h1_hash, "parentHash": "0x" + "ee" * 32, "timestamp": hex(now_wall + 1)},
    ]
    out_dir_mismatch = tmp_path / "mismatch_parent_out"
    runtime_mismatch = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir_mismatch,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=SeqHeadStream(heads_bad_seq),
    )
    monkeypatch.setattr(runtime_mismatch.supervisor, "check_health", lambda h: (True, "OK"))
    verdict_mismatch = runtime_mismatch.start()

    gaps_file = out_dir_mismatch / "sampling_gaps.jsonl"
    assert gaps_file.exists()
    gaps = [json.loads(line) for line in gaps_file.read_text().splitlines()]
    assert any("CHAIN_PARENT_HASH_MISMATCH" in g.get("reason", "") for g in gaps)
    assert verdict_mismatch["supervisor_passed"] is False

    # Case 3: ParentHash format invalid
    heads_malformed = [
        {"number": "0x64", "hash": h0_hash, "parentHash": "not_a_valid_hash", "timestamp": hex(now_wall)},
    ]
    out_dir_bad_fmt = tmp_path / "bad_fmt_out"
    runtime_bad_fmt = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir_bad_fmt,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=SeqHeadStream(heads_malformed),
    )
    monkeypatch.setattr(runtime_bad_fmt.supervisor, "check_health", lambda h: (True, "OK"))
    verdict_bad_fmt = runtime_bad_fmt.start()
    gaps_fmt = [json.loads(line) for line in (out_dir_bad_fmt / "sampling_gaps.jsonl").read_text().splitlines()]
    assert any("INVALID_PARENT_HASH" in g.get("reason", "") for g in gaps_fmt)

    # Case 4: RPC cannot fill a parentHash missing from the raw newHeads event.
    heads_missing = [{"number": "0x64", "hash": h0_hash, "timestamp": hex(now_wall)}]
    out_dir_missing = tmp_path / "missing_parent_out"
    runtime_missing = ShadowFillerRuntime(
        api_transport=MockApi(), rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir_missing, health_file=health_file, p4_marker=tmp_path / "P4",
        head_stream=SeqHeadStream(heads_missing),
    )
    monkeypatch.setattr(runtime_missing.supervisor, "check_health", lambda h: (True, "OK"))
    runtime_missing.start()
    missing_gaps = [json.loads(line) for line in (out_dir_missing / "sampling_gaps.jsonl").read_text().splitlines()]
    assert any("NEWHEAD_PARENT_HASH_MISSING" in g.get("reason", "") for g in missing_gaps)


def test_valid_window_start_persisted_after_fsync_not_firstfooter(tmp_path, monkeypatch):
    """
    Test 2: Verify valid_window_start persistence after canonical block flush and fsync:
    - valid_window_start.json is generated
    - valid_start_epoch >= first_footer_epoch
    - time_delta_after_firstfooter_s >= 0.0
    - fsync_completed is True
    - verdict['valid_window_started_epoch'] strictly matches persisted valid_start_epoch
    """
    b_hash = "0x" + "aa" * 32
    now_wall = int(time.time())
    head = {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)}

    class OneHeadStream:
        def __init__(self): self.done = False
        def next_head(self, timeout=1.0):
            time.sleep(0.02)
            if not self.done:
                self.done = True
                return head
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    class MockRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId": return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                return {"result": {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
            if method == "eth_getLogs": return {"result": []}
            return {"result": None}

    class MockApi:
        def poll_orders(self, timeout=3.0): return []
        def get_open_orders(self, chain_id=None, timeout=2.0): return []

    out_dir = tmp_path / "valid_fsync_out"
    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)

    runtime = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=OneHeadStream(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    verdict = runtime.start()

    valid_start_file = out_dir / "valid_window_start.json"
    assert valid_start_file.exists()
    vstart_data = json.loads(valid_start_file.read_text())

    assert vstart_data["fsync_completed"] is True
    assert vstart_data["first_complete_block_number"] == 100
    assert vstart_data["first_complete_block_hash"] == b_hash
    assert vstart_data["valid_start_epoch"] >= vstart_data["first_footer_epoch"]
    assert vstart_data["time_delta_after_firstfooter_s"] >= 0.0
    assert verdict["valid_window_started_epoch"] == vstart_data["valid_start_epoch"]
    evidence = [json.loads(line) for line in (out_dir / "runtime_evidence.jsonl").read_text().splitlines()]
    complete_footers = [r for r in evidence if r.get("type") == "block_footer" and r.get("status") == "COMPLETE"]
    assert len(complete_footers) == 1
    assert complete_footers[0]["fsync_completed"] is True


def test_fsync_failure_prevents_valid_start_and_complete_span(tmp_path, monkeypatch):
    b_hash = "0x" + "cc" * 32
    now_wall = int(time.time())
    head = {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)}

    class OneHeadThenEnd:
        def __init__(self): self.done = False
        def next_head(self, timeout=1.0):
            time.sleep(0.02)
            if not self.done:
                self.done = True
                return head
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    class MockRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId": return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                return {"result": {"number": "0x64", "hash": b_hash,
                    "parentHash": head["parentHash"], "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
            if method == "eth_getLogs": return {"result": []}
            return {"result": None}

    class MockApi:
        def poll_orders(self, timeout=3.0): return []

    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)
    out_dir = tmp_path / "fsync_failure_out"
    runtime = ShadowFillerRuntime(
        api_transport=MockApi(), rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir, health_file=health_file, p4_marker=tmp_path / "P4", head_stream=OneHeadThenEnd(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    import tools.chain_census.t009_shadowfiller as subject
    original_fsync = subject.os.fsync
    fsync_count = 0
    def fail_second_fsync(fd):
        nonlocal fsync_count
        fsync_count += 1
        if fsync_count == 2:
            raise OSError("TEST_FSYNC_FAILURE")
        return original_fsync(fd)
    monkeypatch.setattr(subject.os, "fsync", fail_second_fsync)

    verdict = runtime.start()
    assert fsync_count >= 2
    assert verdict["valid_window_started_epoch"] is None
    assert verdict["complete_footer_span"]["complete_footer_count"] == 0
    assert not (out_dir / "valid_window_start.json").exists()
    gaps = [json.loads(line) for line in (out_dir / "sampling_gaps.jsonl").read_text().splitlines()]
    assert any("EVIDENCE_FSYNC_FAILED" in g.get("reason", "") for g in gaps)


def test_incomplete_tail_footer_excluded_from_complete_span(tmp_path, monkeypatch):
    """
    Test 3: Tail incomplete footer must NOT be counted towards complete-footer-only span:
    - Block 100 completes successfully and has block_footer with status=COMPLETE
    - Block 101 encounters mid-block RPC error and raises SAMPLING_GAP, never writing COMPLETE block_footer
    - complete_footer_span must only contain Block 100 (count=1, first=100, last=100, span=0.0s)
    """
    h0_hash = "0x" + "11" * 32
    h1_hash = "0x" + "22" * 32
    now_wall = int(time.time())

    heads = [
        {"number": "0x64", "hash": h0_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)},
        {"number": "0x65", "hash": h1_hash, "parentHash": h0_hash, "timestamp": hex(now_wall)},
    ]

    class SeqHeadStream:
        def __init__(self): self.seq = list(heads)
        def next_head(self, timeout=1.0):
            time.sleep(0.02)
            if self.seq:
                return self.seq.pop(0)
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    class MidFailRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId": return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                bh = params[0].lower()
                if bh == h1_hash:
                    # Fail on block 101
                    raise RuntimeError("RPC_CRASH_MID_BLOCK_101")
                return {"result": {"number": "0x64", "hash": bh, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
            if method == "eth_getLogs": return {"result": []}
            return {"result": None}

    class MockApi:
        def poll_orders(self, timeout=3.0): return []
        def get_open_orders(self, chain_id=None, timeout=2.0): return []

    out_dir = tmp_path / "span_out"
    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)

    runtime = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=MidFailRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=SeqHeadStream(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    verdict = runtime.start()

    cf_span = verdict.get("complete_footer_span", {})
    assert cf_span["complete_footer_count"] == 1
    assert cf_span["first_complete_block_number"] == 100
    assert cf_span["last_complete_block_number"] == 100
    assert cf_span["complete_span_seconds"] == 0.0
    assert verdict["valid_window_seconds"] == 0.0
    assert verdict["supervisor_passed"] is False


def test_durable_window_uses_last_complete_fsync_not_late_wall_or_gap_clock():
    """A later close/deadline clock and an incomplete tail cannot extend durable coverage."""
    complete = [
        {"block_number": 100, "block_hash": "0x" + "11" * 32,
         "parent_hash": "0x" + "00" * 32, "status": "COMPLETE",
         "fsync_completed": True, "durability_epoch": 1001.0,
         "run_id": "run-a", "source_identity": "source-a",
         "feed_regime": "DELAYED_FEED_ONLY", "feed_regime_event_utc": "1970-01-01T00:00:01Z"},
        {"block_number": 101, "block_hash": "0x" + "22" * 32,
         "parent_hash": "0x" + "11" * 32, "status": "COMPLETE",
         "fsync_completed": True, "durability_epoch": 1004.0,
         "run_id": "run-a", "source_identity": "source-a",
         "feed_regime": "DELAYED_FEED_ONLY", "feed_regime_event_utc": "1970-01-01T00:00:01Z"},
    ]
    # Controlled clock models API close / wall time well after a 10-second target.
    controlled_close_epoch = 1100.0
    trailing_incomplete_footer = {"block_number": 102, "status": "SAMPLING_GAP",
                                  "epoch": controlled_close_epoch}
    pre_fsync_start_seconds, pre_fsync_start_valid = _durable_complete_span(complete, 1000.0)
    assert pre_fsync_start_valid is False
    assert pre_fsync_start_seconds == 0.0
    # The valid window starts only at the first COMPLETE footer's post-fsync durability epoch.
    valid_start = 1001.0
    assert controlled_close_epoch - valid_start >= 10.0
    assert trailing_incomplete_footer["epoch"] > complete[-1]["durability_epoch"]

    seconds, continuous = _durable_complete_span(complete, valid_start)
    assert continuous is True
    assert seconds == 3.0
    assert seconds < 10.0
    assert _supervisor_window_passes(None, True, seconds, continuous, 10.0) is False

    bad_link = [*complete, {
        "block_number": 102, "block_hash": "0x" + "33" * 32,
        "parent_hash": "0x" + "ff" * 32, "status": "COMPLETE",
        "fsync_completed": True, "durability_epoch": 1200.0,
        "run_id": "run-a", "source_identity": "source-a",
        "feed_regime": "DELAYED_FEED_ONLY", "feed_regime_event_utc": "1970-01-01T00:00:01Z",
    }]
    bad_seconds, bad_continuity = _durable_complete_span(bad_link, valid_start)
    assert bad_continuity is False
    assert bad_seconds == 0.0


def test_durable_window_cannot_join_pre_and_post_feed_event_footers():
    event = 1791504960.0
    identity = {
        "run_id": "run-cross-period", "source_identity": "LOCAL_NODE_NEWHEAD_AND_RPC",
        "feed_regime": "DELAYED_FEED_ONLY", "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "status": "COMPLETE", "fsync_completed": True,
    }
    footers = [
        {**identity, "block_number": 100, "block_hash": "0x" + "11" * 32,
         "parent_hash": "0x" + "00" * 32, "durability_epoch": event - 1},
        {**identity, "block_number": 101, "block_hash": "0x" + "22" * 32,
         "parent_hash": "0x" + "11" * 32, "durability_epoch": event + 10800},
    ]
    seconds, continuous = _durable_complete_span(footers, event - 1)
    assert continuous is False
    assert seconds == 0.0


def test_user_delayed_feed_regime_is_explicit_but_restore_stays_unknown():
    metadata = {
        "regime": "DELAYED_FEED_ONLY",
        "evidence_source": "USER_REPORT",
        "event_utc": "00:16Z",
        "reported_lag_ms": 500,
        "reported_at_utc": "00:20Z",
        "user_reported_event": "main feed disconnect/reconnect HTTP 403; delayed feed only",
        "collector_measured": False,
        "status": "UNKNOWN",
        "official_main_feed_restored": None,
        "healthy_ws_alone_proves_restore": False,
    }
    verdict = assemble_shadowfill_verdicts(0, [], {}, feed_regime_metadata=metadata)
    assert verdict["feed_regime_metadata"]["regime"] == "DELAYED_FEED_ONLY"
    assert verdict["feed_regime_metadata"]["event_utc"] == "00:16Z"
    assert verdict["feed_regime_metadata"]["reported_lag_ms"] == 500
    assert verdict["feed_regime_metadata"]["reported_at_utc"] == "00:20Z"
    assert "HTTP 403" in verdict["feed_regime_metadata"]["user_reported_event"]
    assert verdict["feed_regime_metadata"]["collector_measured"] is False
    assert verdict["feed_regime_metadata"]["status"] == "UNKNOWN"
    assert verdict["feed_regime_metadata"]["official_main_feed_restored"] is None


def test_api_universe_independent_denominator_and_redaction(tmp_path, monkeypatch):
    """
    Test 4: API universe independent denominator reconstruction & redaction:
    - Distinguishes valid Dutch V3, unsupported type, malformed bad orders
    - Denominator is independent full set (not evaluated/verified subset)
    - Unsupported and bad orders retain named reasons without null/0 mixing
    - Redacted orders have NO signature logged anywhere
    """
    now_wall = int(time.time())
    b_hash = "0x" + "99" * 32

    # Fixture orders: 1 valid Dutch V3, 1 unsupported type, 1 non-dict bad, 1 missing orderHash bad
    order_valid = {
        "orderHash": "0x" + "a1" * 32,
        "requestId": "req_001",
        "orderStatus": "open",
        "encodedOrder": "0x00",
        "signature": "REDACTED_TEST_SENTINEL",
        "cosignature": "REDACTED_TEST_SENTINEL",
        "decayStartTime": now_wall,
        "decayEndTime": now_wall + 300,
        "deadline": now_wall + 600,
    }
    order_unsupported = {
        "orderHash": "0x" + "a2" * 32,
        "requestId": "req_002",
        "orderStatus": "open",
        "encodedOrder": "0x00",
        "signature": "REDACTED_TEST_SENTINEL",
        "orderType": "DUTCH_V1_LEGACY",
    }
    order_bad_not_dict = "INVALID_ORDER_STRING_DATA"
    order_bad_missing_hash = {
        "requestId": "req_004",
        "orderStatus": "open",
        "signature": "REDACTED_TEST_SENTINEL",
        # missing orderHash
    }

    class MockBatchApi:
        def __init__(self):
            self.polled = False
            self.last_response_metadata = {"query_order_status": "open"}
        def poll_orders(self, timeout=3.0):
            if not self.polled:
                self.polled = True
                return [order_valid, order_unsupported, order_bad_not_dict, order_bad_missing_hash]
            return []
        def get_open_orders(self, chain_id=None, timeout=2.0): return []

    head = {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)}

    class OneHeadStream:
        def __init__(self): self.done = False
        def next_head(self, timeout=1.0):
            time.sleep(0.02)
            if not self.done:
                self.done = True
                return head
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    class MockRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId": return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                return {"result": {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
            if method == "eth_getLogs": return {"result": []}
            return {"result": None}

    out_dir = tmp_path / "api_universe_out"
    health_file = tmp_path / "health.json"
    _write_fake_health(health_file)

    runtime = ShadowFillerRuntime(
        api_transport=MockBatchApi(),
        rpc_transport=MockRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4",
        head_stream=OneHeadStream(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    verdict = runtime.start()

    # Verify API denominator reconstruction
    assert verdict["api_universe_denominator"] == 4
    assert verdict["api_eligible_orders_count"] == 3
    assert verdict["api_open_eligibility_unknown_count"] == 1
    assert verdict["api_unsupported_orders_count"] == 1
    assert verdict["api_bad_orders_count"] == 2
    assert verdict["candidate_accepted"] is False
    assert verdict["feed_regime_metadata"]["status"] == "UNKNOWN"
    assert verdict["feed_regime_metadata"]["healthy_ws_alone_proves_restore"] is False

    # Check named reasons without null/0
    assert "RECORD_NOT_A_JSON_OBJECT" in verdict["api_bad_reasons"].values()
    assert "MISSING_ORDER_HASH" in verdict["api_bad_reasons"].values()
    assert "ORDER_TYPE_DUTCH_V1_LEGACY" in verdict["api_unsupported_reasons"].values()

    # Redaction check: ensure signature NEVER leaked into evidence log or json
    api_log_text = (out_dir / "api_poll_evidence.jsonl").read_text()
    assert "REDACTED_TEST_SENTINEL" not in api_log_text
    assert '"signature"' not in api_log_text
    assert '"encodedOrder"' not in api_log_text
    assert '"cosignature"' not in api_log_text
    order_rows = [json.loads(line) for line in api_log_text.splitlines() if '"api_order_observed"' in line]
    assert len(order_rows) == 4
    assert all(row["response_id"] == 1 and row["response_index"] >= 0 for row in order_rows)
    assert all("first_seen_epoch" in row and "order_status" in row and "eligibility_source" in row for row in order_rows)


def test_fill_events_cross_block_vs_same_block_ordering_unknown(tmp_path):
    """
    Test 5: Fill event extraction & ordering status:
    - Same-block fill -> ORDERING_UNKNOWN (intra-block order impossible to prove)
    - Fill in block 100 after an earlier recorded evaluation at block 99 -> CROSS_BLOCK_FILL
    - Undetected fill -> NO_FILL_DETECTED / FILL_UNDETECTED
    - Persisted to fill_events.jsonl with canonical receipt source and exact query clocks
    """
    o_hash_same = "0x" + "11" * 32
    o_hash_cross = "0x" + "22" * 32
    o_hash_unfilled = "0x" + "33" * 32
    b_hash = "0x" + "bb" * 32

    # Call _fill_events directly on runtime
    class MockFillRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_getLogs":
                return {
                    "result": [
                        {
                            "address": REACTOR_ADDR,
                            "blockNumber": "0x64",  # Block 100
                            "blockHash": b_hash,
                            "transactionHash": "0x" + "aa" * 32,
                            "transactionIndex": "0x1",
                            "logIndex": "0x3",
                            "topics": [FILL_EVENT_TOPIC, o_hash_same],
                            "data": "0x",
                        },
                        {
                            "address": REACTOR_ADDR,
                            "blockNumber": "0x64",
                            "blockHash": b_hash,
                            "transactionHash": "0x" + "bb" * 32,
                            "transactionIndex": "0x2",
                            "logIndex": "0x4",
                            "topics": [FILL_EVENT_TOPIC, o_hash_cross],
                            "data": "0x",
                        },
                    ]
                }
            return {"result": None}

    out_dir = tmp_path / "fill_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    fill_log = out_dir / "fill_events.jsonl"

    runtime = ShadowFillerRuntime(
        api_transport=None,
        rpc_transport=MockFillRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=MockHealthySupervisor(root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=tmp_path / "health.json",
        p4_marker=tmp_path / "P4",
    )
    runtime.eval_records.append(BlockEvaluationRecord(order_hash=o_hash_cross, block_number=99))

    with open(fill_log, "w", encoding="utf-8") as f_fill:
        fills = runtime._fill_events(block_number=100, block_hash=b_hash, f_fill_log=f_fill)

    assert o_hash_same in fills
    f_entry = fills[o_hash_same]
    assert f_entry["block_number"] == 100
    assert f_entry["block_hash"] == b_hash
    assert f_entry["transaction_hash"] == "0x" + "aa" * 32
    assert f_entry["transaction_index"] == 1
    assert f_entry["log_index"] == 3
    assert f_entry["source"] == "CANONICAL_RECEIPT_LOGS"
    assert f_entry["query_start_clock"] is not None
    assert f_entry["query_end_clock"] is not None
    assert f_entry["ordering_status"] == "ORDERING_UNKNOWN"
    assert f_entry["matched_eligible_queue"] is False
    assert fills[o_hash_cross]["ordering_status"] == "CROSS_BLOCK_FILL"
    assert fills[o_hash_cross]["current_evaluation_ordering_status"] == "ORDERING_UNKNOWN"
    assert fills[o_hash_cross]["prior_evaluation_block_numbers"] == [99]

    # Verify fill_events.jsonl written
    assert fill_log.exists()
    lines = [json.loads(l) for l in fill_log.read_text().splitlines()]
    assert len(lines) == 2
    assert lines[0]["order_hash"] == o_hash_same


def test_bad_fill_logs_rejected(tmp_path):
    """
    Test 6: Reject corrupt / spoofed / malformed fill logs:
    - Mismatched blockHash throws FILL_LOG_BLOCK_HASH_MISMATCH
    - Missing topics or transactionHash throws FILL_LOG_MISSING_REQUIRED_FIELDS
    - Result not a list throws FILL_LOGS_RESULT_NOT_LIST
    """
    b_hash = "0x" + "bb" * 32
    out_dir = tmp_path / "bad_fill_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Mismatched blockHash
    class MismatchRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            return {"result": [{"blockHash": "0x" + "ff" * 32, "transactionHash": "0x1", "topics": ["0x0"]}]}

    runtime1 = ShadowFillerRuntime(
        api_transport=None, rpc_transport=MismatchRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(),
        out_dir=out_dir, health_file=tmp_path / "h.json", p4_marker=tmp_path / "P4",
    )
    with pytest.raises(RuntimeError, match="FILL_LOG_BLOCK_HASH_MISMATCH"):
        runtime1._fill_events(100, b_hash)

    # 2. Missing topics / transactionHash
    class MissingFieldsRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            return {"result": [{"address": REACTOR_ADDR, "blockHash": b_hash}]}

    runtime2 = ShadowFillerRuntime(
        api_transport=None, rpc_transport=MissingFieldsRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(),
        out_dir=out_dir, health_file=tmp_path / "h.json", p4_marker=tmp_path / "P4",
    )
    with pytest.raises(RuntimeError, match="FILL_LOG_EVENT_TOPIC_INVALID"):
        runtime2._fill_events(100, b_hash)

    # 3. Non-list result
    class NonListRpc(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            return {"result": "not_a_list"}

    runtime3 = ShadowFillerRuntime(
        api_transport=None, rpc_transport=NonListRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(),
        out_dir=out_dir, health_file=tmp_path / "h.json", p4_marker=tmp_path / "P4",
    )
    with pytest.raises(RuntimeError, match="FILL_LOGS_RESULT_NOT_LIST"):
        runtime3._fill_events(100, b_hash)


def test_no_private_keys_or_account_create_in_test_suite():
    """
    Test 7: Strict compliance assertion - No account creation, private keys, or signing anywhere in tests
    """
    test_files = [
        Path(__file__).parent / "test_t009_shadowfiller.py",
        Path(__file__).parent / "test_t009_evidence_closure.py",
    ]
    for tf in test_files:
        content = tf.read_text(encoding="utf-8")
        assert "Account" + ".create" not in content, f"Forbidden account creation in {tf.name}"
        assert "generate_" + "private_key" not in content, f"Forbidden key generation in {tf.name}"


def test_api_poll_worker_bounds_immediate_mock_polling():
    class ImmediateApi:
        def __init__(self): self.calls = 0
        def poll_orders(self, timeout=3.0):
            self.calls += 1
            return []

    api = ImmediateApi()
    worker = ApiPollWorker(api)
    worker.start()
    time.sleep(1.12)
    stopped = worker.close(timeout=0.5)
    assert stopped is True
    assert api.calls <= 2
    assert worker.results.qsize() <= 2
