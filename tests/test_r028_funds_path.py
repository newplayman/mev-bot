import json
import threading
from decimal import Decimal

import pytest

from scripts.liq_wsnet.r028_funds_path import (
    AppendOnlyJournal, AsyncAppendOnlyJournal, GateError, PairLedgerMachine, SeqBlockEvidence, SeqBlockMapper,
    build_pool_evidence, campaign_budget, choose_target_pool, plan_routes, qualify_competitor,
    recv_to_send_ns, sequence_delta, sequence_for_transaction, trigger_from_swap_log,
    block_position, next_nonce_after, SWAP_TOPIC,
)


def test_production_journal_accepts_head_gate_terminal_statuses(tmp_path):
    journal = AppendOnlyJournal(tmp_path / "gate.jsonl", "gate-run")
    for status in ("HEAD_GATE_PASS", "HEAD_GATE_PAUSE", "HEAD_GATE_UNKNOWN", "EVALUATION_DELAY"):
        journal.append(status, nonce=0, result="gate")
    journal.close()
    assert [json.loads(line)["status"] for line in (tmp_path / "gate.jsonl").read_text().splitlines()] == [
        "HEAD_GATE_PASS", "HEAD_GATE_PAUSE", "HEAD_GATE_UNKNOWN", "EVALUATION_DELAY"]


def test_async_journal_keeps_fifo_and_hot_append_does_not_fsync_caller(tmp_path):
    path = tmp_path / "async.jsonl"
    underlying = AppendOnlyJournal(path, "async-run")
    journal = AsyncAppendOnlyJournal(underlying)
    caller = journal.caller_fsync_count()
    journal.append(nonce=4, status="INTENT", result="zero-self-transfer")
    journal.append(nonce=4, status="PENDING", result="0x" + "12" * 32)
    journal.append(nonce=4, status="TRIGGER", result="0x" + "34" * 32)
    assert journal.caller_fsync_count() == caller
    journal.append(nonce=4, status="NOT_SENT_DISCARDED", result="never broadcast")
    statuses = [json.loads(line)["status"] for line in path.read_text().splitlines()]
    assert statuses == ["INTENT", "PENDING", "TRIGGER", "NOT_SENT_DISCARDED"]
    journal.close()


def test_crash_left_armed_nonce_remains_locked_on_reopen(tmp_path):
    path = tmp_path / "armed.jsonl"
    journal = AppendOnlyJournal(path, "armed-run")
    journal.append("ARMED", nonce=9, result="0x" + "12" * 32, raw_hash="a" * 64,
                   gas_limit=21000, arm_generation=1)
    journal.close()
    with pytest.raises(GateError, match="unresolved nonce"):
        AppendOnlyJournal(path, "next-run")


def test_async_journal_queue_full_fails_closed(tmp_path):
    entered, release = threading.Event(), threading.Event()
    class SlowJournal:
        fsync_by_thread = {}
        closed = False
        def append(self, *args, **kwargs):
            entered.set()
            release.wait(2)
        def close(self): self.closed = True
    base = SlowJournal()
    journal = AsyncAppendOnlyJournal(base, max_queue=1)
    journal.append(nonce=1, status="INTENT")
    assert entered.wait(1)
    journal.append(nonce=1, status="PENDING")
    with pytest.raises(GateError, match="queue full"):
        journal.append(nonce=1, status="TRIGGER")
    release.set()
    journal.close()
    assert base.closed


def test_selects_highest_observed_weth_usdg_swap_pool_with_address_topic_and_hash():
    base = {"pair": "WETH/USDG", "swap_topic": SWAP_TOPIC,
            "source_sha256": "a" * 64, "sample_sha256": "b" * 64, "sample_topic_count": 1,
            "source_path": "reports/audit8/NON_ATOMIC_DETECTION.json"}
    rows = [dict(base, pool_address="0x" + "1" * 40, swap_count=100),
            dict(base, pool_address="0x" + "2" * 40, swap_count=200)]
    assert choose_target_pool(rows)["pool_address"] == "0x" + "2" * 40
    with pytest.raises(GateError, match="UNKNOWN"):
        choose_target_pool([dict(base, pool_address="unknown", swap_count=999)])


def test_authentic_readonly_evidence_selects_highest_pool_and_topic_hit():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    evidence = build_pool_evidence(root / "reports/audit8/NON_ATOMIC_DETECTION.json",
                                   root / "tools/pool_registry.py",
                                   root / "reports/m0_real_capture/m1-live/segment_000000.jsonl")
    chosen = choose_target_pool(evidence)
    assert chosen["pool_address"] == "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    assert chosen["swap_count"] == 100162 and chosen["sample_topic_count"] == 71


def test_stage2_unknown_router_pool_matches_writes_no_config(tmp_path):
    import gzip
    from scripts.liq_wsnet.r028_funds_path import build_stage2_router_config
    raw = tmp_path / "feed.raw.gz"
    with gzip.open(raw, "wb") as f:
        f.write(b"")
    template = tmp_path / "template.json"
    template.write_text(json.dumps({"eoa": "fixed-reference", "key_file": "path-reference"}))
    config_out, evidence_out = tmp_path / "config.json", tmp_path / "evidence.json"
    pools = [{"pool_address": "0x" + "52" * 20, "pair": "WETH/USDG", "swap_topic": SWAP_TOPIC,
              "swap_count": 1, "sample_topic_count": 1}]
    with pytest.raises(GateError, match="UNKNOWN"):
        build_stage2_router_config(raw, pools, template, config_out, evidence_out)
    assert json.loads(evidence_out.read_text())["status"] == "UNKNOWN"
    assert not config_out.exists()


def test_sequence_block_mapping_uses_observed_pairs_and_allows_many_sequences_per_block():
    mapper = SeqBlockMapper([SeqBlockEvidence(101, 10, "matched_tx"),
                             SeqBlockEvidence(105, 10, "matched_tx"),
                             SeqBlockEvidence(109, 11, "matched_tx")])
    assert mapper.map(105) == 10
    assert sorted(mapper.block_to_seqs[10]) == [101, 105]
    with pytest.raises(GateError, match="UNKNOWN"):
        mapper.map(106)


@pytest.mark.parametrize("eira,br", [(False, True), (True, False)])
def test_unwarmed_socket_stops_without_route_plan(eira, br):
    with pytest.raises(GateError, match="warm"):
        plan_routes(eira_warm=eira, blockrazor_warm=br, br_last_send_ns=None,
                    now_ns=9_000_000_000, route_budget_ok=True)


def test_br_throttle_sends_eira_only_before_six_seconds_then_both():
    args = dict(eira_warm=True, blockrazor_warm=True, now_ns=10_000_000_000,
                route_budget_ok=True)
    assert plan_routes(**args, br_last_send_ns=4_000_000_001) == ("eira_az3",)
    assert plan_routes(**args, br_last_send_ns=4_000_000_000) == ("eira_az3", "blockrazor_us")


def test_budget_rejects_daily_cap_unknown_reserve_and_total_cap():
    with pytest.raises(GateError, match="UNKNOWN"):
        campaign_budget(Decimal("0.1"), Decimal("0.001"), Decimal("0"), Decimal("0.1"))
    with pytest.raises(GateError, match="daily"):
        campaign_budget(Decimal("0"), Decimal("0"), Decimal("0.9"), Decimal("0.11"))
    with pytest.raises(GateError, match="cumulative"):
        campaign_budget(Decimal("2.95"), Decimal("0"), Decimal("0"), Decimal("0.06"))


def test_journal_is_append_only_and_refuses_unsettled_nonce_and_sensitive_fields(tmp_path):
    path = tmp_path / "ledger.jsonl"
    journal = AppendOnlyJournal(path, "unit-run")
    with pytest.raises(GateError, match="exclusively"):
        AppendOnlyJournal(path, "concurrent-run")
    journal.append("PENDING", nonce=7, route="*", tx_hash="0x" + "a" * 64, worst_reserve_usd="0.02")
    journal.close()
    first = path.read_bytes()
    with pytest.raises(GateError, match="unresolved"):
        AppendOnlyJournal(path, "next-run")
    assert path.read_bytes() == first
    fresh = AppendOnlyJournal(tmp_path / "fresh.jsonl", "safe-run")
    with pytest.raises(GateError, match="sensitive"):
        fresh.append("PENDING", nonce=1, raw_tx="secret")
    fresh.close()


def test_unknown_reconciliation_preserves_hash_and_nonce_until_settled(tmp_path):
    path = tmp_path / "journal.jsonl"
    j = AppendOnlyJournal(path, "run-a")
    txhash = "0x" + "b" * 64
    j.append("PENDING", nonce=4, tx_hash=txhash, worst_reserve_usd="0.01")
    j.append("UNKNOWN", nonce=4, route="eira_az3", tx_hash=txhash, errorclass="timeout")
    j.close()
    with pytest.raises(GateError, match="unresolved"):
        AppendOnlyJournal(path, "run-b")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(row["nonce"], row["tx_hash"]) for row in rows] == [(4, txhash), (4, txhash)]


def test_journal_new_run_does_not_hide_prior_winner_and_spend(tmp_path):
    path = tmp_path / "journal.jsonl"
    j = AppendOnlyJournal(path, "first")
    j.append("CANONICAL_WINNER", nonce=2, route="eira_az3", tx_hash="0x" + "c" * 64)
    j.append("SETTLED", nonce=2, route="*", tx_hash="0x" + "c" * 64, spend_usd="0.018")
    j.close()
    reopened = AppendOnlyJournal(path, "second")
    reopened.append("RUN_PREFLIGHT", nonce=3, prior_ledger_sha256="a" * 64)
    reopened.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["run_id"] == "first" and rows[1]["spend_usd"] == "0.018"


def test_two_pair_mock_preserves_first_winner_and_second_unknown_hash(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = AppendOnlyJournal(path, "two-pairs")
    machine = PairLedgerMachine(journal)
    h1, h2 = "0x" + "d" * 64, "0x" + "e" * 64
    assert machine.apply_mock_outcomes(10, {"eira_az3": h1, "blockrazor_us": h1},
                                       {"eira_az3": "CANONICAL", "blockrazor_us": "LOSS_ACK"}, "0.01") == "SETTLED"
    assert machine.apply_mock_outcomes(11, {"eira_az3": h2, "blockrazor_us": h2},
                                       {"eira_az3": "UNKNOWN", "blockrazor_us": "CANONICAL"}, "0.02") == "UNKNOWN"
    assert next_nonce_after(10, "SETTLED") == 11
    with pytest.raises(GateError, match="unsettled"):
        next_nonce_after(11, "UNKNOWN")
    journal.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert any(row["nonce"] == 10 and row["status"] == "CANONICAL_WINNER" for row in rows)
    assert any(row["nonce"] == 10 and row["status"] == "SETTLED" and row["spend_usd"] == "0.01" for row in rows)
    assert any(row["nonce"] == 11 and row["status"] == "UNKNOWN" and row["tx_hash"] == h2 for row in rows)
    with pytest.raises(GateError, match="unresolved"):
        AppendOnlyJournal(path, "new-run")


def test_competitor_is_first_later_same_pool_proxy_only():
    got = qualify_competitor(20, [{"seq": 23, "pool_touch": True},
                                  {"seq": 21, "pool_touch": False},
                                  {"seq": 24, "pool_touch": True}])
    assert got == {"competitor_seq": 23, "delta_seq": 3, "causal_claim": "proxy_only"}
    with pytest.raises(GateError, match="missing"):
        qualify_competitor(20, [{"seq": 21, "pool_touch": False}])


def test_trigger_tx_sequence_and_our_block_position_require_evidence():
    txh = "0x" + "f" * 64
    feeds = [{"sequence": 33, "transactions": [{"tx_hash": txh}]}]
    log = {"address": "0x" + "1" * 40, "topics": [SWAP_TOPIC], "transactionHash": txh}
    trigger = trigger_from_swap_log(log, "0x" + "1" * 40, feeds)
    assert trigger["trigger_seq"] == 33
    assert sequence_delta(33, 38) == 5
    block = {"number": "0x10", "hash": "0x" + "a" * 64,
             "transactions": [{"hash": "0x" + "2" * 64, "transactionIndex": "0x0"},
                             {"hash": txh, "transactionIndex": "0x1"}]}
    assert block_position(block, txh)["transaction_index"] == 1
    with pytest.raises(GateError, match="UNKNOWN"):
        sequence_for_transaction("0x" + "9" * 64, feeds)
    with pytest.raises(GateError, match="disagrees"):
        block_position({"number": "0x10", "hash": "0x" + "a" * 64,
                        "transactions": [{"hash": txh, "transactionIndex": "0x1"}]}, txh)


def test_timing_requires_monotonic_order_and_reports_components():
    got = recv_to_send_ns(100, 150, 170, 230)
    assert got == {"recv_to_decision_ns": 50, "decision_to_sign_ns": 20,
                   "sign_to_send_ns": 60, "recv_to_send_ns": 130}
    with pytest.raises(GateError, match="order"):
        recv_to_send_ns(100, 150, 120, 230)


def test_skipped_throttle_is_enqueued_off_hotpath(tmp_path):
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal
    base = AppendOnlyJournal(tmp_path / "throttle.jsonl", "throttle")
    journal = AsyncAppendOnlyJournal(base)
    before = journal.all_fsync_count()
    journal.append(nonce=1, route="blockrazor_us", status="SKIPPED_THROTTLE", result="fake")
    after = journal.all_fsync_count()
    journal.close()
    rows = [json.loads(line) for line in (tmp_path / "throttle.jsonl").read_text().splitlines()]
    assert before == after == 0
    assert rows[-1]["status"] == "SKIPPED_THROTTLE"
