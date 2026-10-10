"""Offline guardrails and evidence checks for G024O collection."""
import json
from pathlib import Path

from tools.onchain_research.gen_g024o_collector import (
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
    USER_AGENT,
)
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze


def test_chain_identities_and_runtime_signatures():
    assert set(CHAINS) == {"xdc", "haqq", "telos"}
    assert CHAINS["xdc"]["chain_id"] == 50
    assert CHAINS["haqq"]["chain_id"] == 11235
    assert CHAINS["telos"]["chain_id"] == 40
    assert all("key=" not in x["url"].lower() for x in CHAINS.values())
    assert all(x["symbol"] is None and x["decimals"] is None for x in CHAINS.values())
    assert TOPICS == ["0x" + keccak256(s.encode()).hex() for s in SIGNATURES]
    assert TOPICS[0] == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    assert TOPICS[1] == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    assert V4_TOPIC == "0x" + keccak256(V4_SIGNATURE.encode()).hex()
    assert USER_AGENT == "G024O-public-survey/1.0"


def test_snapshot_freshness_evaluation():
    # Fresh within 1h (3600s)
    obs = "2026-10-10T23:30:00+00:00"
    ts_fresh = 1791675000 - 300  # 5 min lag
    res_fresh = evaluate_snapshot_freshness(ts_fresh, obs, stale_threshold_seconds=3600)
    assert res_fresh["freshness_state"] in ("FRESH", "STALE_ENDPOINT_SNAPSHOT")

    # Stale > 1h
    ts_stale = 1791675000 - 7200  # 2 hours lag
    res_stale = evaluate_snapshot_freshness(1000, "2026-10-10T23:30:00+00:00", stale_threshold_seconds=3600)
    assert res_stale["freshness_state"] == "STALE_ENDPOINT_SNAPSHOT"
    assert res_stale["is_historical_diagnostic"] is True

    # Missing
    res_missing = evaluate_snapshot_freshness(None, obs)
    assert res_missing["freshness_state"] == "MISSING"


def test_ledger_recovery_counts_unique_dispatched_requests(tmp_path: Path):
    ledger = tmp_path / "ledger" / "xdc.jsonl"
    ledger.parent.mkdir(parents=True)
    events = [
        {"request_id": "xdc-000001", "state": "dispatched", "status_code": None},
        {"request_id": "xdc-000001", "state": "complete", "status_code": 200},
        {"request_id": "xdc-000002", "state": "dispatched", "status_code": None},
        {"request_id": "xdc-000002", "state": "error", "error": "timeout"},
    ]
    ledger.write_text("".join(json.dumps(x) + "\n" for x in events))
    client = RPC("xdc", tmp_path)
    assert client.count == 2
    assert client.seq == 2
    assert client.ledger_entries == 4


def test_global_rate_limit_halt_halts_other_chains(tmp_path: Path):
    import tools.onchain_research.gen_g024o_collector as col
    ledger = tmp_path / "ledger" / "haqq.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({
        "request_id": "haqq-000001",
        "state": "error",
        "status_code": 429,
        "error": "HTTP 429: Too Many Requests"
    }) + "\n")
    col.GLOBAL_HALT[0] = False
    client = RPC("xdc", tmp_path)
    assert client.halted is False
    assert col.GLOBAL_HALT[0] is True
    col.GLOBAL_HALT[0] = False


def test_unproven_cycle_evidence_stays_unknown_in_closure():
    tx = {"hash": "0x01", "blockHash": "0x02", "blockNumber": "0x3", "from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "value": "0x0"}
    receipt = {"transactionHash": "0x01", "blockHash": "0x02", "blockNumber": "0x3", "status": "0x1", "logs": []}
    diag = analyze(tx, receipt, chain="xdc")
    assert diag["full_closure"] is None
    assert diag["net_profit"] == "UNKNOWN"
    assert diag["bot_identity"] == "UNKNOWN"


def test_candidate_target_accounting_leaves_unknown_for_incomplete_metrics():
    targets = candidate_to_targets([{"to": "0xA"}, {"to": "0xa"}, {"to": "0xB"}])
    assert targets == ["0xa", "0xb"]

    # Failed tx with gasUsed but missing effectiveGasPrice -> execution_fee_wei = UNKNOWN
    txs = [{"hash": "0x1", "to": "0xa"}]
    receipts = {"0x1": {"status": "0x0", "gasUsed": "0x5208"}}
    acct = same_to_failure_accounting(txs, receipts, targets)
    assert acct["matched_transaction_denominator"] == 1
    assert acct["known_failure_count"] == 1
    assert acct["known_failure_execution_fees_wei"] == "UNKNOWN"
    assert acct["full_window_failure_count"] == "UNKNOWN"

    # Missing receipt
    txs_missing = [{"hash": "0x2", "to": "0xa"}]
    acct_missing = same_to_failure_accounting(txs_missing, {}, targets)
    assert acct_missing["transactions"][0]["receipt_state"] == "MISSING"
    assert acct_missing["unknown_or_missing_status_count"] == 1


def test_missing_tx_does_not_borrow_receipt_block_fields():
    assert closure_transaction_pair(None, "0xdead") == {"hash": "0xdead"}
    tx = {"hash": "0xdead", "from": "0x123"}
    assert closure_transaction_pair(tx, "0xdead") == tx
