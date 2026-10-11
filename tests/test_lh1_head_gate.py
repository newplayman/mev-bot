import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_head_gate import evaluate, guarded_call, probe, read_local


def block(timestamp, number=100):
    return {"number": hex(number), "timestamp": hex(timestamp)}


def test_freshness_boundary_10_seconds_passes_and_carries_checkpoint():
    result = evaluate(4663, False, block(1000), 1010.0, checked_utc_ns=12,
                      checkpoint="tx-3/pool-2")
    assert (result.state, result.age_seconds, result.checkpoint) == ("PASS", 10.0, "tx-3/pool-2")


def test_stale_10_point_001_seconds_pauses_without_calling_heavy_work():
    result = evaluate(4663, False, block(1000), 1010.001, checked_utc_ns=13)
    called = []
    action = guarded_call(result, lambda: called.append("heavy-rpc"))
    assert (result.state, result.reason) == ("PAUSE", "LATEST_BLOCK_STALE")
    assert action["work_called"] is False and called == []


def test_syncing_true_or_unknown_pauses():
    for syncing in (True, None, {"startingBlock": "0x1"}):
        result = evaluate(4663, syncing, block(1000), 1000.0)
        assert (result.state, result.reason) == ("PAUSE", "SYNCING_OR_UNKNOWN")


def test_reference_errors_are_not_used_and_pause_local_gate():
    result = probe("local", checkpoint="tx-9", reader=lambda *_: (_ for _ in ()).throw(OSError()),
                   clock=lambda: 1000.0)
    assert (result.state, result.reason, result.checkpoint) == ("PAUSE", "RPC_RESPONSE_UNKNOWN", "tx-9")


def test_missing_or_malformed_latest_pauses():
    for latest in (None, {}, {"number": "0x1", "timestamp": "badZ"}):
        result = evaluate(4663, False, latest, 1000.0)
        assert result.state == "PAUSE"
        assert result.reason == "LATEST_BLOCK_UNKNOWN"


def test_wrong_chain_and_future_timestamp_pause():
    wrong = evaluate(1, False, block(1000), 1000.0)
    future = evaluate(4663, False, block(1001), 1000.0)
    assert (wrong.state, wrong.reason) == ("PAUSE", "CHAIN_ID_INVALID")
    assert (future.state, future.reason) == ("PAUSE", "FUTURE_OR_INVALID_TIMESTAMP")


def test_resume_uses_fresh_probe_and_preserves_checkpoint():
    checkpoint = "block-100/tx-abc"
    paused = evaluate(4663, True, block(1000), 1000.0, checked_utc_ns=1, checkpoint=checkpoint)
    resumed = evaluate(4663, False, block(1010), 1010.0, checked_utc_ns=2, checkpoint=checkpoint)
    assert paused.state == "PAUSE" and resumed.state == "PASS"
    assert resumed.checked_utc_ns > paused.checked_utc_ns and resumed.checkpoint == checkpoint


def test_rpc_reads_only_light_local_gate_methods():
    calls = []
    def reader(url, method, params, timeout):
        calls.append((url, method, params))
        return {"eth_chainId": "0x1237", "eth_syncing": False,
                "eth_getBlockByNumber": block(1000)}[method]
    result = read_local("http://127.0.0.1:8547", rpc=reader)
    assert result == (4663, False, block(1000))
    assert [method for _, method, _ in calls] == ["eth_chainId", "eth_syncing", "eth_getBlockByNumber"]
    assert calls[-1][2] == ["latest", False]
