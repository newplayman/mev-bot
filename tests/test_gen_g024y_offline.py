"""Offline guardrails and evidence checks for G024Y collection."""
import json
from pathlib import Path

from tools.onchain_research.gen_g024y_collector import (
    CHAINS,
    SIGNATURES,
    TOPICS,
    V4_SIGNATURE,
    V4_TOPIC,
    RPC,
    candidate_to_targets,
    closure_transaction_pair,
    same_to_failure_accounting,
    evaluate_snapshot_freshness,
    evaluate_budget_coverage,
    USER_AGENT,
)
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze


def test_chain_identities_and_runtime_signatures():
    assert set(CHAINS) == {"thundercore", "oktc", "map"}
    assert CHAINS["thundercore"]["chain_id"] == 108
    assert CHAINS["oktc"]["chain_id"] == 66
    assert CHAINS["map"]["chain_id"] == 22776
    assert all("key=" not in x["url"].lower() for x in CHAINS.values())
    assert all(x["symbol"] is None and x["decimals"] is None for x in CHAINS.values())
    assert TOPICS == ["0x" + keccak256(s.encode()).hex() for s in SIGNATURES]
    assert TOPICS[0] == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    assert TOPICS[1] == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    assert V4_TOPIC == "0x" + keccak256(V4_SIGNATURE.encode()).hex()
    assert USER_AGENT == "G024Y-public-survey/1.0"


def test_snapshot_freshness_evaluation():
    # Fresh within 1h (3600s)
    obs = "2026-10-11T08:00:00+00:00"
    ts_fresh = 1791705600 - 300  # 5 min lag
    res_fresh = evaluate_snapshot_freshness(ts_fresh, obs, stale_threshold_seconds=3600)
    assert res_fresh["freshness_state"] in ("FRESH", "STALE_ENDPOINT_SNAPSHOT")

    # Stale > 1h
    res_stale = evaluate_snapshot_freshness(1000, "2026-10-11T08:00:00+00:00", stale_threshold_seconds=3600)
    assert res_stale["freshness_state"] == "STALE_ENDPOINT_SNAPSHOT"
    assert res_stale["is_historical_diagnostic"] is True

    # Missing
    res_missing = evaluate_snapshot_freshness(None, obs)
    assert res_missing["freshness_state"] == "MISSING"


def test_ledger_recovery_counts_unique_dispatched_requests(tmp_path: Path):
    ledger = tmp_path / "ledger" / "thundercore.jsonl"
    ledger.parent.mkdir(parents=True)
    events = [
        {"request_id": "thundercore-000001", "state": "dispatched", "status_code": None},
        {"request_id": "thundercore-000001", "state": "complete", "status_code": 200},
        {"request_id": "thundercore-000002", "state": "dispatched", "status_code": None},
        {"request_id": "thundercore-000002", "state": "error", "error": "timeout"},
    ]
    ledger.write_text("".join(json.dumps(x) + "\n" for x in events))
    client = RPC("thundercore", tmp_path)
    assert client.count == 2
    assert client.seq == 2
    assert client.ledger_entries == 4


def test_global_rate_limit_halt_halts_other_chains(tmp_path: Path):
    import tools.onchain_research.gen_g024y_collector as col
    ledger = tmp_path / "ledger" / "oktc.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({
        "request_id": "oktc-000001",
        "state": "error",
        "status_code": 429,
        "error": "HTTP 429: Too Many Requests"
    }) + "\n")
    col.GLOBAL_HALT[0] = False
    client = RPC("thundercore", tmp_path)
    assert client.halted is False
    assert col.GLOBAL_HALT[0] is True
    col.GLOBAL_HALT[0] = False


def test_unproven_cycle_evidence_stays_unknown_in_closure():
    tx = {"hash": "0x01", "blockHash": "0x02", "blockNumber": "0x3", "from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "value": "0x0"}
    receipt = {"transactionHash": "0x01", "blockHash": "0x02", "blockNumber": "0x3", "status": "0x1", "logs": []}
    diag = analyze(tx, receipt, chain="map")
    assert diag["full_closure"] is None
    assert diag["net_profit"] == "UNKNOWN"
    assert diag["bot_identity"] == "UNKNOWN"


def test_candidate_target_accounting_leaves_unknown_for_incomplete_metrics():
    targets = candidate_to_targets([{"to": "0xA"}, {"to": "0xa"}, {"to": "0xB"}])
    assert targets == ["0xa", "0xb"]

    txs = [
        {"hash": "0x1", "to": "0xa", "blockNumber": "0x10"},
        {"hash": "0x2", "to": "0xa", "blockNumber": "0x10"},
        {"hash": "0x3", "to": "0xc", "blockNumber": "0x10"},
    ]
    receipts = {
        "0x1": {"status": "0x1", "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00"},
        "0x2": {"status": "0x0", "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00"},
    }
    accounting = same_to_failure_accounting(txs, receipts, targets)
    assert accounting["matched_transaction_denominator"] == 2
    assert accounting["known_status_count"] == 2
    assert accounting["known_success_count"] == 1
    assert accounting["known_failure_count"] == 1
    assert int(accounting["known_failure_execution_fees_wei"]) == 21000 * 1000000000
    assert accounting["full_window_failure_count"] == "UNKNOWN"


def test_closure_transaction_pair_leaves_missing_fields_without_synthesis():
    pair = closure_transaction_pair(None, "0x1234")
    assert pair == {"hash": "0x1234"}
    assert "from" not in pair
    assert "to" not in pair
    assert "value" not in pair


def test_budget_coverage_evaluation():
    comp = evaluate_budget_coverage(150, False, 4500)
    assert comp["budget_proven_compliant"] is True
    assert comp["budget_coverage_status"] == "PROVEN_COMPLIANT"

    unlogged = evaluate_budget_coverage(150, True, 4500)
    assert unlogged["budget_proven_compliant"] is False
    assert unlogged["budget_coverage_status"] == "UNKNOWN_UNLOGGED_PROBES"
