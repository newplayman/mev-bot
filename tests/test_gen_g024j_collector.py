"""Offline evidence and budget guardrails for the G024J collector."""
import json
from pathlib import Path

from tools.onchain_research import gen_g024j_collector as c
from tools.onchain_research.cycle_closure import analyze
from tools.onchain_research.keccak_topic import keccak256


def test_chain_identity_and_runtime_topic_are_explicit():
    assert {k: v["chain_id"] for k, v in c.CHAINS.items()} == {
        "polygon_zkevm": 1101,
        "kava": 2222,
        "rootstock": 30,
    }
    assert c.TOPICS == ["0x" + keccak256(x.encode()).hex() for x in c.SIGNATURES]
    assert all("key=" not in v["url"].lower() for v in c.CHAINS.values())
    assert all(v["symbol"] is None and v["decimals"] is None for v in c.CHAINS.values())


def test_ledger_restart_counts_unique_requests_and_never_reuses_ids(tmp_path: Path):
    p = tmp_path / "ledger" / "kava.jsonl"
    p.parent.mkdir()
    p.write_text("".join(json.dumps(x) + "\n" for x in [
        {"request_id": "kava-000001", "state": "dispatched"},
        {"request_id": "kava-000001", "state": "error", "status_code": 503},
        {"request_id": "kava-000002", "state": "dispatched"},
    ]))
    rpc = c.RPC("kava", tmp_path)
    assert rpc.count == 2 and rpc.seq == 2 and rpc.ledger_entries == 3


def test_receipt_sample_cap_is_50_by_default():
    import inspect
    assert inspect.signature(c.analyze_chain).parameters["max_candidates"].default == 50


def test_unproven_cycle_stays_unknown_through_shared_module():
    tx = {"hash": "0x01", "blockNumber": "0x3", "from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "value": "0x0"}
    receipt = {"transactionHash": "0x01", "blockNumber": "0x3", "status": "0x1", "logs": []}
    d = analyze(tx, receipt, chain="kava")
    assert d["full_closure"] is None
    assert d["net_profit"] == "UNKNOWN"
    assert d["bot_identity"] == "UNKNOWN"


def test_candidate_scoped_top_to_and_failed_fee_unknown_when_incomplete():
    targets = c.candidate_to_targets([{"to": "0xA"}, {"to": "0xa"}, {"to": "0xB"}])
    assert targets == ["0xa", "0xb"]
    out = c.same_to_failure_accounting([{"hash": "0xf", "to": "0xA"}], {"0xf": {"status": "0x0", "gasUsed": "0x10"}}, targets)
    assert out["matched_transaction_denominator"] == 1
    assert out["known_failure_count"] == 1
    assert out["known_failure_execution_fees_wei"] == "UNKNOWN"
    assert out["full_window_failure_count"] == "UNKNOWN"


def test_same_to_failure_accounting_gas_price_fallback():
    targets = ["0xa"]
    out = c.same_to_failure_accounting(
        [{"hash": "0xf", "to": "0xa"}],
        {"0xf": {"status": "0x0", "gasUsed": "0x10", "gasPrice": "0x5"}},
        targets
    )
    assert out["matched_transaction_denominator"] == 1
    assert out["known_failure_count"] == 1
    assert out["known_failure_execution_fees_wei"] == str(16 * 5)


def test_snapshot_freshness_fresh_stale_and_missing():
    # Fresh within 1 minute
    fresh = c.evaluate_snapshot_freshness(1791673800, "2026-10-10T23:11:00+00:00")
    assert fresh["freshness_state"] == "FRESH"
    assert not fresh["is_historical_diagnostic"]
    assert fresh["lag_seconds"] == 60.0

    # Polygon zkEVM real stale snapshot: July 2026 vs October 2026 (~99 days)
    stale = c.evaluate_snapshot_freshness(1783094144, "2026-10-10T23:11:39.338825+00:00")
    assert stale["freshness_state"] == "STALE_ENDPOINT_SNAPSHOT"
    assert stale["is_historical_diagnostic"] is True
    assert stale["lag_seconds"] > 8500000

    # Missing timestamp
    missing = c.evaluate_snapshot_freshness(None, "2026-10-10T23:11:00+00:00")
    assert missing["freshness_state"] == "MISSING"
    assert missing["lag_seconds"] is None


def test_non_json_error_body_persists_sha_in_ledger(tmp_path: Path, monkeypatch):
    import urllib.request, urllib.error, hashlib
    rpc = c.RPC("polygon_zkevm", tmp_path)
    error_bytes = b"error code: 502\n"

    def mock_urlopen(*args, **kwargs):
        raise urllib.error.HTTPError("http://dummy", 502, "Bad Gateway", {}, None)

    class FakeHTTPError(urllib.error.HTTPError):
        def read(self): return error_bytes

    def mock_urlopen_raise(*args, **kwargs):
        raise FakeHTTPError("http://dummy", 502, "Bad Gateway", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen_raise)
    try:
        rpc.call("eth_getBlockByNumber", ["0x1", False])
    except RuntimeError:
        pass

    assert rpc.count == 1
    ledger_lines = [json.loads(x) for x in rpc.ledger.read_text().splitlines() if x.strip()]
    completed = [x for x in ledger_lines if x.get("state") == "error"]
    assert len(completed) == 1
    entry = completed[0]
    assert entry["status_code"] == 502
    assert entry["raw_sha256"] == hashlib.sha256(error_bytes).hexdigest()
    raw_saved = (tmp_path / entry["raw_path"]).read_bytes()
    assert raw_saved == error_bytes
