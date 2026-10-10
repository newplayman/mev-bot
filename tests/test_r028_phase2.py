import json
import hashlib

from scripts.liq_wsnet.r028_phase2 import contains_feed_4xx, connection_has_feed_peer, validate_gates
from tools.onchain_research.r028_rpc_capture import _full_block_rpc


def test_phase2_requires_phase1_and_r018_clean_exit_manifests(tmp_path):
    good_sha = "a" * 64
    source = tmp_path / "r018.py"
    source.write_text("# approved R018 source\n")
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    test_output = tmp_path / "r018-tests.stdout"
    test_output.write_text("20 passed in 0.03s\n")
    test_sha = hashlib.sha256(test_output.read_bytes()).hexdigest()
    validate_gates({"status": "PASS", "accepted_sha256": good_sha},
                   {"status": "EXITED", "ten_min_pass": True, "validation_duration_seconds": 600,
                    "feed_processes": 0, "feed_connections": 0, "tests_status": "PASS",
                    "accepted_sha256": source_sha, "source_path": str(source),
                    "tests_stdout_path": str(test_output), "tests_stdout_sha256": test_sha})
    for bad in ({"status": "PENDING"}, {"status": "PASS", "accepted_sha256": "bad"}):
        try:
            validate_gates(bad, {})
        except RuntimeError as exc:
            assert "phase1" in str(exc)
        else:
            raise AssertionError("phase1 fail-open")
    try:
        validate_gates({"status": "PASS", "accepted_sha256": good_sha},
                       {"status": "EXITED", "ten_min_pass": True, "validation_duration_seconds": 600,
                        "feed_processes": 1, "feed_connections": 0, "tests_status": "PASS",
                        "accepted_sha256": source_sha, "source_path": str(source),
                        "tests_stdout_path": str(test_output), "tests_stdout_sha256": test_sha})
    except RuntimeError as exc:
        assert "R018" in str(exc)
    else:
        raise AssertionError("R018 process fail-open")


def test_feed_http_4xx_detection_is_status_driven():
    assert contains_feed_4xx("WebSocket upgrade rejected: HTTP/1.1 403 forbidden")
    assert contains_feed_4xx("request failed status 429")
    assert not contains_feed_4xx("HTTP/1.1 101 Switching Protocols")
    assert not contains_feed_4xx("socket closed after 60 seconds")


def test_ss_check_reads_peer_column_for_v4_and_v6():
    assert connection_has_feed_peer("ESTAB 0 0 10.0.0.2:40000 192.0.2.8:443 users:(\"x\",pid=1)", {"192.0.2.8"})
    assert connection_has_feed_peer("ESTAB 0 0 [::1]:40000 [2001:db8::8]:443", {"2001:db8::8"})
    assert not connection_has_feed_peer("ESTAB 0 0 192.0.2.8:443 10.0.0.2:40000", {"192.0.2.8"})


def test_rpc_capture_uses_one_r010_rpc_call_but_requests_full_block_transactions():
    class Provider:
        pass
    seen = {}
    def original(self, method, params, deadline, stop=lambda: False):
        seen.update(method=method, params=params)
        return {"ok": True}
    old_rpc = _full_block_rpc.__globals__["_rpc"]
    try:
        _full_block_rpc.__globals__["_rpc"] = original
        provider = Provider()
        result = _full_block_rpc(provider, "eth_getBlockByNumber", ["0x10", False], 99)
    finally:
        _full_block_rpc.__globals__["_rpc"] = old_rpc
    assert result == {"ok": True}
    assert seen == {"method": "eth_getBlockByNumber", "params": ["0x10", True]}


def test_feed_recorder_preserves_raw_capture_instead_of_r009_rm_compression(tmp_path):
    from tools.r028_feed_capture import PreserveRawRecorder
    raw = tmp_path / "feed.raw"
    raw.write_text("owned test evidence")
    PreserveRawRecorder(raw_dir=tmp_path / "raw", summary_path=tmp_path / "summary.jsonl").compress_file_zstd(raw)
    assert raw.read_text() == "owned test evidence"
    assert not raw.with_suffix(".raw.zst").exists()


def test_analyzer_keeps_low_sample_count_degenerate_and_no_claimed_lead(tmp_path):
    from tools.r028_align_feed_rpc import analyze
    feed = tmp_path / "feed.jsonl"
    feed.write_text(json.dumps({"sequence": 500, "first_arrival_monotonic_ns": 1_000_000_000,
                                "transactions": [{"tx_hash": "0x" + "a" * 64}]}) + "\n")
    rpc = tmp_path / "rpc"
    rpc.mkdir()
    for source in ("official", "chainstack_main", "chainstack_shadow", "alchemy"):
        (rpc / f"{source}.jsonl").write_text("")
    result = analyze(feed, rpc)
    assert result["status"] == "DEGENERATE"
    assert result["verified_exact_tx_seq_block_samples"] == 0
    assert result["seq_minus_block_offset_blocks"]["p50"] is None


def test_analyzer_quantifies_exact_seq_block_offsets_and_sampling_phase(tmp_path):
    from tools.r028_align_feed_rpc import analyze
    feed = tmp_path / "feed.jsonl"
    rpc = tmp_path / "rpc"
    rpc.mkdir()
    feed_rows = []
    by_source = {s: [] for s in ("official", "chainstack_main", "chainstack_shadow", "alchemy")}
    for height in range(100, 200):
        txh = "0x" + f"{height:064x}"
        recv_s = 10_000.0 + height
        feed_rows.append({"sequence": height + 10, "first_arrival_monotonic_ns": int(recv_s * 1e9),
                          "transactions": [{"tx_hash": txh}]})
        for source in by_source:
            common = {"method": "eth_getBlockByNumber", "params": [hex(height), True],
                      "http_status": 200, "valid_jsonrpc": True}
            by_source[source].append(dict(common, result=None, result_is_null=True,
                                          end_mono=recv_s - 1.0, start_mono=recv_s - 1.1))
            block = {"number": hex(height), "hash": "0x" + f"{height:064x}",
                     "transactions": [{"hash": txh, "transactionIndex": "0x0"}]}
            by_source[source].append(dict(common, result=block, result_is_null=False,
                                          end_mono=recv_s - 0.1, start_mono=recv_s - 0.2))
    feed.write_text("".join(json.dumps(row) + "\n" for row in feed_rows))
    for source, rows in by_source.items():
        (rpc / f"{source}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = analyze(feed, rpc)
    assert result["status"] == "SAMPLED"
    assert result["verified_exact_tx_seq_block_samples"] == 100
    assert result["seq_minus_block_offset_blocks"]["p50"] == 10
    assert result["feed_minus_rpc_first_seen_ms_by_source"]["official"]["p50"] == 100.0
    assert abs(result["quantized_sample_phase_interval_ms_by_source"]["official"]["p50"] - 900.0) < 1e-6
