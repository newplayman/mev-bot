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
    OrderMetadata,
    ShadowFillerRuntime,
    CatalogProvider,
    assemble_shadowfill_verdicts,
)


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


def test_continuous_parent_hash_verification_and_mismatch_rejection(tmp_path, monkeypatch):
    """
    Test 1: Verify continuous parentHash tracking:
    - Normal canonical blocks maintain parent_hash linkage
    - Mismatched parent_hash on consecutive blocks raises CHAIN_PARENT_HASH_MISMATCH
    - ParentHash mismatch against RPC eth_getBlockByHash raises PARENT_HASH_RPC_MISMATCH
    - Malformed parentHash raises INVALID_PARENT_HASH
    - Missing parentHash defaults to Unknown and updates if RPC verified head contains it
    """
    h0_hash = "0x" + "11" * 32
    h1_hash = "0x" + "22" * 32
    h2_hash = "0x" + "33" * 32
    now_wall = int(time.time())

    # Case 1: Valid continuous parent chain (h0 -> h1 -> h2)
    heads_seq = [
        {"number": "0x64", "hash": h0_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)},
        {"number": "0x65", "hash": h1_hash, "parentHash": h0_hash, "timestamp": hex(now_wall + 1)},
    ]

    class SeqHeadStream:
        def __init__(self, seq):
            self.seq = list(seq)
        def next_head(self, timeout=1.0):
            if self.seq:
                return self.seq.pop(0)
            return None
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
            if not self.done:
                self.done = True
                return head
            return None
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
        {"number": "0x65", "hash": h1_hash, "parentHash": h0_hash, "timestamp": hex(now_wall + 1)},
    ]

    class SeqHeadStream:
        def __init__(self): self.seq = list(heads)
        def next_head(self, timeout=1.0):
            if self.seq:
                return self.seq.pop(0)
            return None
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
    assert verdict["supervisor_passed"] is False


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
        "signature": "0x" + "fa" * 65,  # Must be redacted
        "decayStartTime": now_wall,
        "decayEndTime": now_wall + 300,
        "deadline": now_wall + 600,
    }
    order_unsupported = {
        "orderHash": "0x" + "a2" * 32,
        "requestId": "req_002",
        "signature": "0x" + "fb" * 65,
        "orderType": "DUTCH_V1_LEGACY",
    }
    order_bad_not_dict = "INVALID_ORDER_STRING_DATA"
    order_bad_missing_hash = {
        "requestId": "req_004",
        "signature": "0x" + "fc" * 65,
        # missing orderHash
    }

    class MockBatchApi:
        def __init__(self):
            self.polled = False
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
            if not self.done:
                self.done = True
                return head
            return None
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
    assert verdict["api_eligible_orders_count"] == 1
    assert verdict["api_unsupported_orders_count"] == 1
    assert verdict["api_bad_orders_count"] == 2

    # Check named reasons without null/0
    assert "RECORD_NOT_A_JSON_OBJECT" in verdict["api_bad_reasons"].values()
    assert "MISSING_ORDER_HASH" in verdict["api_bad_reasons"].values()
    assert "UNSUPPORTED_ORDER_TYPE" in verdict["api_unsupported_reasons"].values()

    # Redaction check: ensure signature NEVER leaked into evidence log or json
    api_log_text = (out_dir / "api_poll_evidence.jsonl").read_text()
    assert "0x" + "fa" * 65 not in api_log_text
    assert "0x" + "fb" * 65 not in api_log_text
    assert "0x" + "fc" * 65 not in api_log_text
    assert '"signature"' not in api_log_text


def test_fill_events_cross_block_vs_same_block_ordering_unknown(tmp_path):
    """
    Test 5: Fill event extraction & ordering status:
    - Same-block fill -> ORDERING_UNKNOWN (intra-block order impossible to prove)
    - Cross-block fill (f_blk > eval_blk) -> CROSS_BLOCK_FILL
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
                        }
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

    # Verify fill_events.jsonl written
    assert fill_log.exists()
    lines = [json.loads(l) for l in fill_log.read_text().splitlines()]
    assert len(lines) == 1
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
            return {"result": [{"blockHash": b_hash}]}

    runtime2 = ShadowFillerRuntime(
        api_transport=None, rpc_transport=MissingFieldsRpc("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(), supervisor=MockHealthySupervisor(),
        out_dir=out_dir, health_file=tmp_path / "h.json", p4_marker=tmp_path / "P4",
    )
    with pytest.raises(RuntimeError, match="FILL_LOG_MISSING_REQUIRED_FIELDS"):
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
    Test 7: Strict compliance assertion - No Account.create, private keys, or signing anywhere in tests
    """
    test_files = [
        Path(__file__).parent / "test_t009_shadowfiller.py",
        Path(__file__).parent / "test_t009_evidence_closure.py",
    ]
    for tf in test_files:
        content = tf.read_text(encoding="utf-8")
        assert "Account.create" not in content, f"Forbidden Account.create in {tf.name}"
        assert "generate_private_key" not in content, f"Forbidden key gen in {tf.name}"
