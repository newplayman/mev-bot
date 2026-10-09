from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from eth_account import Account

from bot.liq_wsnet.cli import process_attempt, main as timer_main
from bot.liq_wsnet.intent import build_calldata, function_selector, sign_and_preflight, CHAIN_ID
from bot.liq_wsnet.simulation import EthCallOnly, SimulationError
from bot.liq_wsnet.safety import Guard, SafetyStop, broadcast, check_live_stop
from bot.liq_wsnet.timer import (TimerConfig, eligible_events, read_predictions, plan_attempts,
                                  scheduled_epoch, is_stale_schedule)
from tools.liq_wsnet.audit import accept_events, reconcile, accept_observation


TEST_ROOT = Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")) / f"liq-timer-tests-{time.time_ns()}"
TEST_ROOT.mkdir(parents=True, exist_ok=True)


def test_broadcast_boundary_always_refuses():
    with pytest.raises(SafetyStop, match="not implemented"):
        broadcast(b"probe")


def sample_call(event_id="m:borrower:1"):
    return {"event_id": event_id, "market": "m", "contract_address": "0x" + "22" * 20,
            "requests": [{"borrower": "0x" + "11" * 20, "seized_assets": 10,
                          "repaid_shares": 0, "min_profit_usdg": 1}],
            "gas_limit": 500000, "gas_price_wei": 1000000,
            "worst_case_gas_usd": 0.25, "eth_usd": 3000, "nonce_by_slot": [7, 19]}


def test_real_liquidate_abi_builder_and_signed_intent_preflight():
    calldata = build_calldata(sample_call()["requests"])
    assert calldata.startswith(function_selector())
    assert len(calldata) > 10
    signer = Account.create()
    payload = {"chain_id": CHAIN_ID, "to": sample_call()["contract_address"],
               "data": calldata, "gas_limit": 500000, "gas_price_wei": 1000000,
               "value": 0, "nonce": 7}
    raw, tx_hash = sign_and_preflight(payload, signer)
    assert len(raw) > 100 and len(tx_hash) == 64
    with pytest.raises(SafetyStop, match="selector"):
        sign_and_preflight({**payload, "data": "0x12345678" + calldata[10:]}, signer)


def test_live_stop_and_limits_fail_closed():
    stop = TEST_ROOT / "LIVE_STOP"
    stop.touch()
    with pytest.raises(SafetyStop, match="LIVE_STOP"):
        check_live_stop(stop)
    guard = Guard(max_event_attempts=1, max_consecutive_failures=2)
    guard.authorize_attempt("e1", datetime(2026, 10, 9, tzinfo=timezone.utc))
    with pytest.raises(SafetyStop, match="event attempt limit"):
        guard.authorize_attempt("e1", datetime(2026, 10, 9, tzinfo=timezone.utc))
    guard.record_result(False)
    guard.record_result(False)
    with pytest.raises(SafetyStop, match="halted"):
        guard.authorize_attempt("e2")


def test_prediction_reader_and_normalizer():
    path = TEST_ROOT / "predictions.jsonl"
    path.write_text(json.dumps({"market": "m", "S0": 200, "top": [{"u": "0x1", "T": 201, "kind": "interest_or_drift"}]}) + "\n")
    rows, offset = read_predictions(path)
    assert offset == path.stat().st_size
    event = next(eligible_events(rows[0]))
    assert event["event_id"] == "m:0x1:201"
    assert event["t_star"] == 201


def test_actual_event_acceptance_and_cashflow():
    path = TEST_ROOT / "events.jsonl"
    rows = [{"mode": "REAL", "included_block": i, "t_star": 10, "attempted_at_ns": i,
             "tx_index": i, "counterparty": "bot", "fee_usd": 0.1, "success": i == 0,
             "reason": "included", "gross_profit_usd": 0.5 if i == 0 else 0}
            for i in range(3)]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert accept_events(path)["actual_events"] == 3
    result = reconcile(path)
    assert result["successes"] == 1 and result["gas_usd"] == 0.3
    assert result["net_profit_usd"] == 0.2


def test_config_has_safe_zero_rpc_default():
    assert TimerConfig().rpc_budget_rps == 0.0


def test_attempt_plans_are_parameterized_and_non_dispatching():
    config = TimerConfig(event_attempt_limit=3, first_send_offset_ms=25, nonce_accounts=2)
    jump = plan_attempts({"trigger_kind": "oracle_step_S0"}, config)
    assert [(x["endpoint"], x["offset_ms"]) for x in jump] == [
        ("blockrazor", 25), ("official_rpc", 125), ("official_rpc", 225)]
    assert [x["nonce_slot"] for x in jump] == [0, 1, 0]
    assert all(x["dispatch"] == "DISABLED" for x in jump)
    assert scheduled_epoch(100, 125, 25) == 100.1
    assert is_stale_schedule(100.3, 100, 250)
    assert not is_stale_schedule(100.2, 100, 250)


def test_process_attempt_signs_contract_call_and_logs_intent_before_blocked_send():
    event = {"event_id": "m:borrower:123", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": 123, "trigger_kind": "oracle_step_S0"}
    plan = plan_attempts(event, TimerConfig())[0]
    call = sample_call(event["event_id"])
    signer = Account.create()
    events = TEST_ROOT / "intent-events.jsonl"
    guard = Guard()
    config = TimerConfig(approved_contract_address=call["contract_address"])
    status = process_attempt(event, plan, call, signer, 7, guard, config, events, None)
    record = json.loads(events.read_text().splitlines()[-1])
    assert status == "NOT_RUN_OFFLINE"
    assert record["selector"] == function_selector()
    assert record["nonce"] == 7 and record["from"] == signer.address
    assert record["dispatch"] == "DISABLED" and record["fee_usd"] is None
    assert guard.spent_by_day


def test_unknown_worst_case_gas_refuses_before_signing():
    event = {"event_id": "m:b:10", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": 10, "trigger_kind": "oracle_step_S0"}
    with pytest.raises(SafetyStop, match="worst-case"):
        process_attempt(event, plan_attempts(event, TimerConfig())[0],
                        {**sample_call(event["event_id"]), "worst_case_gas_usd": None},
                        Account.create(), 0, Guard(),
                        TimerConfig(approved_contract_address=sample_call(event["event_id"])["contract_address"]),
                        TEST_ROOT / "must-not-exist.jsonl", None)


def test_guard_journal_recovers_nonce_budget_offsets_and_pending_schedule():
    path = TEST_ROOT / "recovery-guard.jsonl"
    first = Guard()
    assert first.next_nonce(0, 42) == 42
    first.spent_by_day["2026-10-09"] = 0.5
    first.prediction_offset = 1234
    first.seen_events.append("m:b:1")
    first.pending_attempts["m:b:1:1"] = {"due": 200}
    first.save(path)
    resumed = Guard.load(path)
    assert resumed.next_nonce(0, 42) == 43
    assert resumed.spent_by_day["2026-10-09"] == 0.5
    assert resumed.prediction_offset == 1234 and resumed.pending_attempts["m:b:1:1"]["due"] == 200


def test_intent_binds_contract_market_and_borrower_to_event():
    event = {"event_id": "m:borrower:123", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": 123, "trigger_kind": "oracle_step_S0"}
    plan = plan_attempts(event, TimerConfig())[0]
    call = sample_call(event["event_id"])
    call["requests"][0]["borrower"] = "0x" + "33" * 20
    with pytest.raises(SafetyStop, match="borrower"):
        process_attempt(event, plan, call, Account.create(), 1, Guard(),
                        TimerConfig(approved_contract_address=call["contract_address"]),
                        TEST_ROOT / "bad-borrower.jsonl", None)


def test_empty_live_prediction_source_still_emits_heartbeat(monkeypatch):
    pred = TEST_ROOT / "empty-live-predictions.jsonl"
    pred.write_text("")
    args = ["runner", "--predictions", str(pred), "--events", str(TEST_ROOT / "no-events.jsonl"),
            "--heartbeat", str(TEST_ROOT / "heartbeat.jsonl"), "--guard-state", str(TEST_ROOT / "empty-guard.json"),
            "--live-stop", str(TEST_ROOT / "absent-stop"), "--once"]
    monkeypatch.setattr("sys.argv", args)
    assert timer_main() == 0
    hb = json.loads((TEST_ROOT / "heartbeat.jsonl").read_text().splitlines()[-1])
    assert hb["events_seen"] == 0 and hb["broadcasts"] == 0


def test_observation_acceptance_matches_actual_t8_event_fields():
    market = "0x" + "aa" * 32
    borrower = "0x" + "11" * 20
    predictions = TEST_ROOT / "observed-predictions.jsonl"
    events = TEST_ROOT / "observed-shadow-events.jsonl"
    predictions.write_text("".join(json.dumps({"market": market, "ts": 90 + i,
        "top": [{"u": borrower, "T": 102 + i, "kind": "interest_or_drift"}]}) + "\n" for i in range(3)))
    events.write_text("".join(json.dumps({"market": market, "borrower": borrower,
        "block": 200 + i, "ts": 100 + i, "txIndex": i}) + "\n" for i in range(3)))
    result = accept_observation(events, predictions)
    assert result["matched_predictions"] == 3
    assert result["median_prediction_error_s"] == 3


def test_optional_transport_can_only_issue_eth_call(monkeypatch):
    import bot.liq_wsnet.simulation as simulation

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def read(self):
            return b'{"jsonrpc":"2.0","id":1,"result":"0x"}'

    captured = {}
    def fake_urlopen(request, timeout):
        captured["request"] = json.loads(request.data)
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setenv("LIQ_READ_RPC_URL", "http://local.invalid")
    monkeypatch.setattr(simulation, "urlopen", fake_urlopen)
    client = EthCallOnly("LIQ_READ_RPC_URL", 2)
    assert client.call({"to": "0x" + "22" * 20, "data": "0x12345678"})["status"] == "EMPTY_RETURN_UNVERIFIED"
    assert captured["request"]["method"] == "eth_call"
    with pytest.raises(SimulationError, match="unsupported fields"):
        client.call({"to": "0x" + "22" * 20, "method": "eth_sendRawTransaction"})


def test_eth_call_without_verified_runtime_and_owner_stays_not_run(monkeypatch):
    import bot.liq_wsnet.simulation as simulation
    monkeypatch.setenv("LIQ_READ_RPC_URL", "http://local.invalid")
    def forbidden_network(*_args, **_kwargs):
        raise AssertionError("unverified simulation must not call RPC")
    monkeypatch.setattr(simulation, "urlopen", forbidden_network)
    simulator = EthCallOnly("LIQ_READ_RPC_URL", 1)
    event = {"event_id": "m:0x1111111111111111111111111111111111111111:123",
             "market": "m", "borrower": "0x" + "11" * 20, "t_star": 123,
             "trigger_kind": "oracle_step_S0"}
    call = sample_call(event["event_id"])
    status = process_attempt(event, plan_attempts(event, TimerConfig())[0], call,
                             Account.create(), 0, Guard(),
                             TimerConfig(approved_contract_address=call["contract_address"]),
                             TEST_ROOT / "unverified-simulation.jsonl", simulator)
    assert status == "NOT_RUN_SIMULATION_DEPENDENCY"
    assert simulator.calls_made == 0
