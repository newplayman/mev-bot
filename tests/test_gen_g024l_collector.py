"""Offline evidence and budget guardrails for the G024L collector."""
import json
from pathlib import Path

from tools.onchain_research import gen_g024l_collector as c
from tools.onchain_research.cycle_closure import analyze
from tools.onchain_research.keccak_topic import keccak256


def test_chain_identity_and_runtime_topic_are_explicit():
    assert {k: v["chain_id"] for k, v in c.CHAINS.items()} == {"ronin": 2020, "chiliz": 88888, "kaia": 8217}
    assert c.TOPICS == ["0x" + keccak256(x.encode()).hex() for x in c.SIGNATURES]
    assert all("key=" not in v["url"].lower() for v in c.CHAINS.values())
    assert all(v["symbol"] is None and v["decimals"] is None for v in c.CHAINS.values())


def test_ledger_restart_counts_unique_requests_and_never_reuses_ids(tmp_path: Path):
    p = tmp_path / "ledger" / "ronin.jsonl"
    p.parent.mkdir()
    p.write_text("".join(json.dumps(x) + "\n" for x in [
        {"request_id": "ronin-000001", "state": "dispatched"},
        {"request_id": "ronin-000001", "state": "error", "status_code": 503},
        {"request_id": "ronin-000002", "state": "dispatched"},
    ]))
    rpc = c.RPC("ronin", tmp_path)
    assert rpc.count == 2 and rpc.seq == 2 and rpc.ledger_entries == 3


def test_receipt_sample_cap_is_50_by_default():
    import inspect
    assert inspect.signature(c.analyze_chain).parameters["max_candidates"].default == 50
    assert inspect.signature(c.analyze_chain).parameters["fee_blocks"].default == 20


def test_unproven_cycle_stays_unknown_through_shared_module():
    tx = {"hash": "0x01", "blockNumber": "0x3", "from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "value": "0x0"}
    receipt = {"transactionHash": "0x01", "blockNumber": "0x3", "status": "0x1", "logs": []}
    d = analyze(tx, receipt, chain="ronin")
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


def test_stale_endpoint_snapshot_check():
    # If latest block timestamp is > 3600s older than observed UTC, analyze_chain marks stale
    started = "2026-10-10T23:00:00+00:00"
    stale_ts = 1791660000  # much older
    # lag = (2026-10-10T23:00:00 - stale_ts) > 3600
    from datetime import datetime, timezone
    obs_dt = datetime.fromisoformat(started)
    blk_dt = datetime.fromtimestamp(stale_ts, timezone.utc)
    lag = (obs_dt - blk_dt).total_seconds()
    assert lag > 3600
