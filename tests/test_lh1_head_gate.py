import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_head_gate import evaluate, probe


def test_lag_50_passes_and_checkpoint_is_carried():
    result = evaluate({"chain_id": 4663, "head": 950},
                      {"chain_id": 4663, "head": 1000},
                      checked_utc_ns=123, checkpoint="batch-7")
    assert (result.state, result.lag_blocks, result.checkpoint) == ("PASS", 50, "batch-7")


def test_lag_51_pauses():
    result = evaluate({"chain_id": 4663, "head": 949},
                      {"chain_id": 4663, "head": 1000}, checked_utc_ns=123)
    assert (result.state, result.reason, result.lag_blocks) == ("PAUSE", "LAG_OVER_LIMIT", 51)


def test_reference_error_is_unknown_and_pauses_before_work():
    calls = []

    def reader(url, timeout):
        calls.append(url)
        if url == "reference":
            raise OSError("reference unavailable")
        return {"chain_id": 4663, "head": 1000}

    result = probe("local", "reference", reader=reader)
    heavy_requests = []
    if result.state == "PASS":
        heavy_requests.append("eth_getLogs")
    assert result.state == "PAUSE"
    assert result.reason == "REFERENCE_HEAD_UNKNOWN"
    assert calls == ["local", "reference"]
    assert heavy_requests == []


def test_http_error_status_is_reported_without_error_text():
    import urllib.error

    def reader(url, timeout):
        if url == "reference":
            raise urllib.error.HTTPError(url, 403, "blocked", {}, None)
        return {"chain_id": 4663, "head": 1000}

    result = probe("local", "reference", reader=reader)
    assert result.state == "PAUSE"
    assert result.reason == "REFERENCE_HEAD_UNKNOWN"
    assert result.reference_read_status == "HTTP_403"


def test_resume_requires_a_fresh_gate_and_keeps_checkpoint():
    checkpoint = "tx-0xabc-pool-3"
    paused = evaluate({"chain_id": 4663, "head": 10}, {}, checked_utc_ns=123,
                      checkpoint=checkpoint)
    resumed = evaluate({"chain_id": 4663, "head": 100},
                       {"chain_id": 4663, "head": 150}, checked_utc_ns=456,
                       checkpoint=checkpoint)
    assert paused.state == "PAUSE"
    assert paused.local_head == 10 and paused.reference_head is None
    assert resumed.state == "PASS" and resumed.checked_utc_ns > paused.checked_utc_ns
    assert resumed.checkpoint == checkpoint


def test_wrong_chain_or_local_ahead_pauses():
    wrong = evaluate({"chain_id": 1, "head": 1}, {"chain_id": 4663, "head": 2})
    ahead = evaluate({"chain_id": 4663, "head": 20}, {"chain_id": 4663, "head": 10})
    assert (wrong.state, wrong.reason) == ("PAUSE", "CHAIN_ID_INVALID_OR_MISMATCH")
    assert (ahead.state, ahead.reason, ahead.lag_blocks) == ("PAUSE", "LOCAL_AHEAD_OF_REFERENCE", -10)
