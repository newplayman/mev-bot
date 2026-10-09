from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from eth_account import Account

from bot.liq_wsnet.cli import (process_attempt, main as timer_main, SimulationDependencyError,
                               append_jsonl, recover_pending, finish_pending)
from bot.liq_wsnet.intent import build_calldata, function_selector, sign_and_preflight, CHAIN_ID
from bot.liq_wsnet.simulation import EthCallOnly, SimulationError
from bot.liq_wsnet.adapter import Adapter
from bot.liq_wsnet.safety import Guard, SafetyStop, broadcast, check_live_stop
from bot.liq_wsnet.timer import (TimerConfig, eligible_events, read_predictions, plan_attempts,
                                  scheduled_epoch, is_stale_schedule, make_event_record)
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
            "worst_case_gas_usd": 0.25, "eth_usd": 3000,
            "quote_timestamp": time.time(), "nonce_by_slot": [7, 19]}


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


def test_unknown_and_skipped_do_not_trip_known_failure_halt():
    guard = Guard(max_consecutive_failures=3)
    for _ in range(10):
        guard.record_outcome("UNKNOWN")
        guard.record_outcome("SKIPPED")
    assert guard.unknown_outcomes == 10
    assert guard.skipped_attempts == 10
    assert guard.consecutive_failures == 0 and not guard.halted
    guard.record_outcome("KNOWN_FAILURE")
    guard.record_outcome("UNKNOWN")
    guard.record_outcome("KNOWN_FAILURE")
    assert guard.consecutive_failures == 2 and not guard.halted
    guard.record_outcome("KNOWN_FAILURE")
    assert guard.halted


def test_prediction_reader_and_normalizer():
    path = TEST_ROOT / "predictions.jsonl"
    path.write_text(json.dumps({"market": "m", "S0": 200, "top": [{"u": "0x1", "T": 201, "kind": "interest_or_drift"}]}) + "\n")
    rows, offset = read_predictions(path)
    assert offset == path.stat().st_size
    event = next(eligible_events(rows[0]))
    assert event["event_id"] == "m:0x1:201"
    assert event["t_star"] == 201


def test_actual_event_acceptance_and_cashflow():
    from bot.liq_wsnet.cashflow import candidate_attempt_topic
    path = TEST_ROOT / "events.jsonl"
    executor = "0x" + "22" * 20
    borrower = "0x" + "11" * 20
    rows = []
    for i in range(3):
        tx_hash = "0x" + f"{i + 1:064x}"
        block_hash = "0x" + f"{i + 10:064x}"
        block = 100 + i
        success = i == 0
        log = {"address": executor, "transactionHash": tx_hash,
               "blockNumber": hex(block), "blockHash": block_hash,
               "topics": [candidate_attempt_topic(), "0x" + borrower[2:].rjust(64, "0")],
               "data": "0x" + f"{int(success):064x}{1:064x}{10:064x}"}
        rows.append({"mode": "REAL", "included_block": block, "t_star": 10,
                     "attempted_at_ns": i, "tx_index": i, "counterparty": "bot",
                     "fee_usd": 0.1, "success": success, "reason": "included",
                     "gross_profit_usd": 0.5 if success else 0,
                     "budget_basis": "MODEL_USDG_USD_1", "tx_hash": tx_hash,
                     "to": executor, "borrower": borrower,
                     "receipt": {"to": executor, "transactionHash": tx_hash, "blockNumber": hex(block),
                                 "blockHash": block_hash, "status": "0x1",
                                 "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00",
                                 "logs": [log]}})
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert accept_events(path)["actual_events"] == 3
    result = reconcile(path, expected_executor=executor)
    assert result["successes"] == 1 and result["failures"] == 2 and result["unknowns"] == 0
    assert result["gas_paid_wei_known_subtotal"] == 3 * 21_000 * 1_000_000_000
    assert result["gas_usd"] is None and result["gross_profit_usd"] is None
    assert result["net_profit_usd"] is None and result["actual_usd_cost_status"] == "UNKNOWN"
    assert result["reported_or_model_values"][0]["fee_usd"] == 0.1


def test_config_has_shared_rpc_budget_and_single_signer_default():
    assert TimerConfig().rpc_budget_rps == 1.5
    assert TimerConfig().nonce_accounts == 1


def test_attempt_plans_are_parameterized_and_non_dispatching():
    config = TimerConfig(event_attempt_limit=3, first_send_offset_ms=25, nonce_accounts=1)
    jump = plan_attempts({"trigger_kind": "oracle_step_S0"}, config)
    assert [(x["endpoint"], x["offset_ms"]) for x in jump] == [
        ("blockrazor", 25), ("official_rpc", 125), ("official_rpc", 225)]
    assert [x["nonce_slot"] for x in jump] == [0, 0, 0]
    assert all(x["dispatch"] == "DISABLED" for x in jump)
    assert scheduled_epoch(100, 125, 25) == 100.1
    assert is_stale_schedule(100.3, 100, 250)
    assert not is_stale_schedule(100.2, 100, 250)


def test_nonce_accounts_and_rpc_budget_reject_out_of_scope_rates():
    with pytest.raises(ValueError, match="nonce"):
        TimerConfig(nonce_accounts=4)
    with pytest.raises(ValueError, match="RPC"):
        TimerConfig(rpc_budget_rps=1.6)


def test_paper_budget_pins_basis_and_refuses_mixed_or_legacy_unclassified_spend():
    from bot.liq_wsnet.safety import Guard, SafetyStop
    from datetime import datetime, timezone
    fixed = datetime(2026, 10, 9, tzinfo=timezone.utc)
    guard = Guard()
    guard.reserve_worst_case_gas("event-a", 0.5, fixed, budget_basis="MODEL_USDG_USD_1")
    assert guard.budget_basis_by_day["2026-10-09"] == "MODEL_USDG_USD_1"
    assert guard.paper_reserved_by_day["2026-10-09"] == 0.5
    assert guard.spent_by_day == {} and guard.hypothetical_committed_upper_bound_by_day == {}
    with pytest.raises(SafetyStop, match="cannot mix"):
        guard.reserve_worst_case_gas("event-b", 0.2, fixed, budget_basis="USD_REFERENCE")
    legacy = Guard(spent_by_day={"2026-10-09": 0.25})
    with pytest.raises(SafetyStop, match="unknown valuation basis"):
        legacy.reserve_worst_case_gas("event-c", 0.1, fixed, budget_basis="MODEL_USDG_USD_1")


def test_artifact_state_override_uses_reviewed_storage_layout_and_executor_mapping():
    from bot.liq_wsnet.state_override import build_state_override
    from Crypto.Hash import keccak
    owner = "0x" + "11" * 20
    executor = "0x" + "22" * 20
    from bot.liq_wsnet.intent import FUNCTION_SIGNATURE, function_selector
    artifact = {"deployedBytecode": {"object": "60006000", "linkReferences": {},
                                      "immutableReferences": {}},
        "methodIdentifiers": {FUNCTION_SIGNATURE: function_selector()[2:]},
        "storageLayout": {"storage": [
            {"label": "owner", "slot": "5", "offset": 0, "type": "a"},
            {"label": "executors", "slot": "8", "offset": 0, "type": "m"},
            {"label": "executorCount", "slot": "9", "offset": 0, "type": "u"},
            {"label": "_entered", "slot": "12", "offset": 0, "type": "u"}],
            "types": {"a": {"label": "address", "numberOfBytes": "20"},
                "m": {"label": "mapping(address => bool)", "encoding": "mapping",
                      "key": "a", "value": "b", "numberOfBytes": "32"},
                "b": {"label": "bool", "numberOfBytes": "1"},
                "u": {"label": "uint256", "numberOfBytes": "32"}}}}
    artifact_path = TEST_ROOT / "minimal-liq-artifact.json"
    artifact_path.write_text(json.dumps(artifact))
    result = build_state_override(artifact_path, "0x" + "33" * 20, owner,
                                  [executor], expected_artifact_sha256=None)
    state = result["state_override"]["0x" + "33" * 20]["stateDiff"]
    mapping_slot = "0x" + keccak.new(digest_bits=256, data=(bytes.fromhex(executor[2:].rjust(64, "0"))
        + (8).to_bytes(32, "big"))).hexdigest()
    assert state["0x" + f"{5:064x}"] == "0x" + owner[2:].rjust(64, "0")
    assert state["0x" + f"{9:064x}"] == "0x" + f"{1:064x}"
    assert state["0x" + f"{12:064x}"] == "0x" + f"{1:064x}"
    assert state[mapping_slot] == "0x" + f"{1:064x}"


def test_shared_rpc_gate_enforces_spacing_without_burst():
    from bot.liq_wsnet.rpc import SharedRateGate
    now = [100.0]
    sleeps = []
    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds
    gate_path = TEST_ROOT / "shared-rate.lock"
    gate = SharedRateGate(gate_path, 0.3, clock=lambda: now[0], sleeper=sleep)
    gate.wait_turn()
    gate.wait_turn()
    assert len(sleeps) == 1 and sleeps[0] == pytest.approx(1 / 0.3)


def test_morpho_provider_reads_raw_position_and_market_params_at_one_block_hash():
    from bot.liq_wsnet.morpho import MorphoReadProvider
    from bot.liq_wsnet.intent import USDG, WSNET, ORACLE, IRM, LLTV
    market_id = "0x" + "aa" * 32
    borrower = "0x" + "11" * 20
    def word_int(value): return f"{value:064x}"
    def word_addr(value): return value[2:].lower().rjust(64, "0")
    class FakeRpc:
        request_count = 0
        def snapshot(self):
            return {"block_number": 99, "block_hash": "0x" + "bb" * 32,
                    "block_timestamp": 1_800_000_000,
                    "block_ref": {"blockHash": "0x" + "bb" * 32, "requireCanonical": True}}
        def call(self, _to, data, block_ref):
            assert block_ref == {"blockHash": "0x" + "bb" * 32, "requireCanonical": True}
            self.request_count += 1
            if data.startswith("0x") and data[2:10] == __import__("bot.liq_wsnet.morpho", fromlist=["selector"]).selector("idToMarketParams(bytes32)")[2:]:
                return "0x" + word_addr(USDG) + word_addr(WSNET) + word_addr(ORACLE) + word_addr(IRM) + word_int(LLTV)
            assert data[2:10] == __import__("bot.liq_wsnet.morpho", fromlist=["selector"]).selector("position(bytes32,address)")[2:]
            return "0x" + word_int(0) + word_int(123456789) + word_int(987654321)
    result = MorphoReadProvider(FakeRpc()).position(market_id, borrower)
    assert result["borrow_shares_raw"] == 123456789
    assert result["collateral_assets_raw"] == 987654321
    assert result["market_params"]["loan_token"] == USDG
    assert result["provenance"] == "morpho_position_eth_call_blockhash"
    assert result["block_hash"] == "0x" + "bb" * 32


def test_weth_usdg_live_quote_keeps_currency_unknown_and_requires_fresh_slot(monkeypatch):
    from bot.liq_wsnet.morpho import GasEthQuoteProvider, selector
    from bot.liq_wsnet.rpc import RpcError
    # Static mock represents values returned by one block-hash anchored RPC batch.
    class FakeRpc:
        request_count = 0
        def snapshot(self):
            return {"block_number": 50, "block_hash": "0x" + "cc" * 32,
                    "block_timestamp": 1_800_000_000,
                    "block_ref": {"blockHash": "0x" + "cc" * 32, "requireCanonical": True}}
        def gas_price(self): self.request_count += 1; return 1_000_000_000
        def request(self, method, params):
            self.request_count += 1
            assert method == "eth_getCode"
            return "0x6000"
        def call(self, to, data, _block):
            self.request_count += 1
            if to == "factory": return "0x" + ("00" * 12) + "55" * 20
            if data == "0x3850c7bd": return "0x" + f"{2**96:064x}" + "0" * 64 * 5 + f"{1:064x}"
            raise AssertionError((to, data))
    quote = GasEthQuoteProvider(FakeRpc(), "factory", "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                                host_clock=lambda: 1_800_000_001).quote(500000)
    assert quote["quote_source"] == "eth_gasPrice+uniswap_v3_WETH_USDG_slot0"
    assert quote["quote_unit"] == "USDG;USDG_USD_parity_unknown"
    assert Decimal(quote["eth_usdg_per_weth"]) == Decimal(10**12)
    assert "worst_case_gas_usd" not in quote
    stale = GasEthQuoteProvider(FakeRpc(), "factory", "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                                max_age_seconds=1, host_clock=lambda: 1_800_000_010)
    with pytest.raises(RpcError, match="stale"):
        stale.quote(500000)


def test_provider_quote_uses_labeled_model_budget_but_keeps_real_usd_unknown():
    from bot.liq_wsnet.adapter import Adapter, LLTV_BY_MARKET
    market = next(iter(LLTV_BY_MARKET))
    adapter = Adapter(TEST_ROOT / "pred.jsonl", TEST_ROOT / "source-hb.json", None,
        TEST_ROOT / "calls-usdg.jsonl", TEST_ROOT / "adapter-usdg.jsonl",
        TEST_ROOT / "adapter-usdg-hb.jsonl", "0x" + "22" * 20, 1)
    event = {"event_id": "e", "market": market, "borrower": "0x" + "11" * 20,
             "t_star": int(time.time()) + 10}
    position = {"borrow_shares_raw": 123, "collateral_assets_raw": 456,
        "market_params": {"loan_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                           "collateral_token": "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea",
                           "oracle": "0xcde9599059f8ae6d6b9f33a0af7877827ec75f16",
                           "irm": "0x2bd3d5965b26b51814ac95127b2b80dd6ccc0fa1",
                           "lltv": LLTV_BY_MARKET[market]}}
    class LiveProviderMarker: pass
    adapter.morpho_provider = LiveProviderMarker()
    position.update({"block_number": 99, "block_hash": "0x" + "bb" * 32,
                     "block_timestamp": int(time.time()), "provenance": "morpho_position_eth_call_blockhash"})
    quote = {"quote_timestamp": time.time(), "quote_unit": "USDG;USDG_USD_parity_unknown",
             "gas_limit": 500000, "gas_price_wei": 1_000_000_000,
             "eth_usdg_per_weth": "2000", "worst_case_gas_usdg": "1",
             "quote_source": "eth_gasPrice+uniswap_v3_WETH_USDG_slot0",
             "block_hash": "0x" + "bb" * 32, "block_timestamp": int(time.time()),
             "nonce_by_slot": []}
    intent, reason = adapter._build(event, position, quote)
    assert reason is None and intent is not None
    assert intent["budget_basis"] == "MODEL_USDG_USD_1"
    assert intent["gas_limit_calibration_status"] == "CALIBRATION_PENDING"
    assert intent["real_usd_cost_status"] == "UNKNOWN"
    assert intent["eth_usd"] is None and intent["eth_usd_model"] == "2000"
    assert intent["worst_case_gas_usd"] is None
    assert Decimal(intent["worst_case_gas_usd_model"]) >= Decimal("1")
    assert intent["quote_provenance"]["block_hash"] == position["block_hash"]
    no_gas_price = dict(quote)
    no_gas_price.pop("gas_price_wei")
    refused, reason = adapter._build(event, position, no_gas_price)
    assert refused is None and reason == "SKIPPED_INVALID_GAS_ETH_NONCE_QUOTE"


def test_quote_expiring_during_rpc_verification_is_rejected_before_signing(monkeypatch):
    import bot.liq_wsnet.cli as cli
    from bot.liq_wsnet.safety import SafetyStop
    now = [1_800_000_000.0]
    monkeypatch.setattr(cli.time, "time", lambda: now[0])
    event = {"event_id": "m:borrower:320", "market": "m",
             "borrower": "0x" + "11" * 20, "t_star": 320,
             "trigger_kind": "oracle_step_S0"}
    call = sample_call(event["event_id"])
    call["quote_timestamp"] = now[0]
    call["quote_provenance"] = {"block_number": 100, "block_hash": "0x" + "ab" * 32}
    signer = Account.create()
    class SlowReadOnlySimulator:
        def verify_runtime_override(self, *_args):
            now[0] += 6
            return {"verification": "MOCKED"}
        def transaction_count(self, _address, _block="latest"): return 0
    simulator = SlowReadOnlySimulator()
    config = TimerConfig(approved_contract_address=call["contract_address"],
        quote_max_age_seconds=5, expected_runtime_code_hash="0x" + "aa" * 32,
        expected_owner_address=signer.address, simulation_runtime_code="0x6000",
        simulation_state_override={call["contract_address"]: {"code": "0x6000"}},
        expected_executor_addresses=(signer.address,))
    events = TEST_ROOT / "quote-expired-during-verification.jsonl"
    with pytest.raises(SafetyStop, match="expired during runtime/nonce verification"):
        process_attempt(event, plan_attempts(event, config)[0], call, signer, 0,
                        Guard(), config, events, simulator)
    assert not events.exists() or events.read_text() == ""


def test_model_usdg_budget_signing_intent_preserves_unknown_real_usd_cost():
    from bot.liq_wsnet.cli import process_attempt
    event = {"event_id": "m:borrower:321", "market": "m",
             "borrower": "0x" + "11" * 20, "t_star": 321,
             "trigger_kind": "oracle_step_S0"}
    call = sample_call(event["event_id"])
    call.update({"budget_basis": "MODEL_USDG_USD_1", "real_usd_cost_status": "UNKNOWN",
                 "usdg_usd_assumption": "1", "eth_usd_model": "2000",
                 "eth_usdg_per_weth": "2000", "worst_case_gas_usd_model": "0.25",
                 "quote_unit": "USDG;USDG_USD_parity_unknown",
                 "quote_provenance": {"quote_source": "eth_gasPrice+uniswap_v3_WETH_USDG_slot0",
                     "block_timestamp": int(time.time()), "block_hash": "0x" + "bb" * 32},
                 "position_provenance": {"block_hash": "0x" + "bb" * 32}})
    call["eth_usd"] = None
    call["worst_case_gas_usd"] = None
    events = TEST_ROOT / "model-budget-events.jsonl"
    guard = Guard()
    result = process_attempt(event, plan_attempts(event, TimerConfig())[0], call,
        Account.create(), 0, guard,
        TimerConfig(approved_contract_address=call["contract_address"]), events, None)
    assert result == "NOT_RUN_OFFLINE"
    intent = json.loads(events.read_text().splitlines()[-1])
    assert intent["budget_basis"] == "MODEL_USDG_USD_1"
    assert intent["real_usd_cost_status"] == "UNKNOWN"
    assert intent["eth_usd_reference"] is None and intent["eth_usd_model"] == "2000"
    assert intent["worst_case_gas_reserve_usd"] is None
    assert intent["worst_case_gas_reserve_paper_usd"] == 0.25
    assert guard.budget_basis_by_day
    from bot.liq_wsnet.safety import SafetyStop
    unproven = dict(call)
    unproven["quote_provenance"] = {"quote_source": "eth_gasPrice+uniswap_v3_WETH_USDG_slot0",
                                    "block_timestamp": int(time.time())}
    with pytest.raises(SafetyStop, match="block-hash/time provenance"):
        process_attempt(event, plan_attempts(event, TimerConfig())[0], unproven,
            Account.create(), 0, Guard(),
            TimerConfig(approved_contract_address=call["contract_address"]),
            TEST_ROOT / "model-budget-unproven.jsonl", None)


def test_process_attempt_signs_contract_call_and_fsyncs_intent_before_blocked_send(monkeypatch):
    import bot.liq_wsnet.cli as cli
    fsync_calls = []
    monkeypatch.setattr(cli.os, "fsync", lambda fd: fsync_calls.append(fd))
    def inspect_blocked_send(_raw):
        rows = [json.loads(line) for line in events.read_text().splitlines()]
        assert [row["phase"] for row in rows] == ["signing", "intent"]
        assert fsync_calls
        raise SafetyStop("broadcast transport is not implemented")
    monkeypatch.setattr(cli, "broadcast", inspect_blocked_send)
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
    assert guard.paper_reserved_by_day
    assert not guard.spent_by_day and not guard.hypothetical_committed_upper_bound_by_day
    assert record["phase"] == "intent" and fsync_calls



def test_prepares_intent_before_due_with_rpc_nonce_when_adapter_nonce_array_empty():
    import bot.liq_wsnet.cli as cli
    event = {"event_id": "m:borrower:prepared", "market": "m",
             "borrower": "0x" + "11" * 20, "t_star": int(time.time()) + 120,
             "trigger_kind": "oracle_step_S0"}
    call = sample_call(event["event_id"])
    call.update({"nonce_by_slot": [], "quote_provenance": {"block_number": 1234,
        "block_hash": "0x" + "ab" * 32}, "position_provenance": {"block_hash": "0x" + "ab" * 32}})
    signer = Account.create()
    class ReadOnlySimulator:
        calls = []
        def verify_runtime_override(self, *args):
            self.calls.append(("verify", args[-2]))
            return {"verification": "STATE_OVERRIDE_OWNER_EXECUTORS_VERIFIED"}
        def transaction_count(self, address, block):
            self.calls.append(("nonce", block))
            return 23
        def call(self, *_args, **_kwargs):
            raise AssertionError("simulation must wait until due")
    simulator = ReadOnlySimulator()
    config = TimerConfig(approved_contract_address=call["contract_address"],
        expected_runtime_code_hash="0x" + "aa" * 32, expected_owner_address=signer.address,
        simulation_runtime_code="0x6000", simulation_state_override={call["contract_address"]: {"code": "0x6000"}},
        expected_executor_addresses=(signer.address,))
    events = TEST_ROOT / "prepared-before-due.jsonl"
    prepared = cli.process_attempt(event, plan_attempts(event, config)[0], call, signer, 0,
        Guard(), config, events, simulator, prepare_only=True)
    rows = [json.loads(line) for line in events.read_text().splitlines()]
    assert isinstance(prepared, dict)
    assert prepared["intent"]["nonce"] == 23
    assert prepared["block_selector"] == {"blockHash": "0x" + "ab" * 32,
                                           "requireCanonical": True}
    assert [row["phase"] for row in rows] == ["signing", "intent"]
    assert all("raw" not in row for row in rows)
    assert simulator.calls[-1] == ("nonce", {"blockHash": "0x" + "ab" * 32,
                                               "requireCanonical": True})



def test_due_time_simulation_rechecks_live_stop_and_quote_age_before_eth_call():
    from bot.liq_wsnet.cli import simulate_prepared
    event = {"event_id": "m:b:due", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": int(time.time()) + 1, "trigger_kind": "oracle_step_S0"}
    signer = Account.create()
    stop = TEST_ROOT / "due-LIVE_STOP"
    config = TimerConfig(live_stop=stop, quote_max_age_seconds=1,
        simulation_block_selector={"blockHash": "0x" + "ab" * 32, "requireCanonical": True})
    prepared = {"call_spec": {"quote_timestamp": time.time()}, "event": event,
        "plan": {"attempt": 1}, "intent": {"to": "0x" + "22" * 20, "gas_limit": 500000,
        "data": "0x1234"}, "record": {"from": signer.address}, "tx_hash": "0x" + "11" * 32,
        "quote_epoch": time.time(), "block_selector": config.simulation_block_selector}
    class NoCall:
        def call(self, *_args, **_kwargs): raise AssertionError("must refuse before eth_call")
    stop.touch()
    with pytest.raises(SafetyStop, match="LIVE_STOP"):
        simulate_prepared(prepared, config, NoCall(), TEST_ROOT / "due-stop-events.jsonl")
    prepared["quote_epoch"] = time.time() - 2
    clear_stop_config = TimerConfig(live_stop=TEST_ROOT / "absent-LIVE_STOP",
        quote_max_age_seconds=1,
        simulation_block_selector=config.simulation_block_selector)
    with pytest.raises(SafetyStop, match="expired before scheduled simulation"):
        simulate_prepared(prepared, clear_stop_config, NoCall(), TEST_ROOT / "due-stale-events.jsonl")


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


def test_pending_is_retained_until_terminal_fsync_and_state_snapshot():
    events = TEST_ROOT / "pending-events.jsonl"
    state = TEST_ROOT / "pending-guard.jsonl"
    event = {"event_id": "m:b:100", "market": "m", "borrower": "b", "t_star": 100}
    plan = {"attempt": 1, "offset_ms": 0, "nonce_slot": 0, "endpoint": "official_rpc"}
    guard = Guard(pending_attempts={"m:b:100:1": {"event": event, "plan": plan, "due": 100}})
    pending = {(event["event_id"], 1): (event, plan, 100.0)}
    args = type("Args", (), {"events": events, "guard_state": state})()
    finish_pending((event["event_id"], 1), event, plan, "SKIPPED_NO_CALLDATA", "no data",
                   pending, guard, args, "SKIPPED")
    final_event = json.loads(events.read_text().splitlines()[-1])
    resumed = Guard.load(state)
    assert final_event["terminal"] is True
    assert pending == {} and resumed.pending_attempts == {}
    assert resumed.skipped_attempts == 1


def test_crash_after_intent_is_recovered_as_unknown_without_replay():
    events = TEST_ROOT / "crash-events.jsonl"
    state = TEST_ROOT / "crash-guard.jsonl"
    event = {"event_id": "m:b:101", "market": "m", "borrower": "b", "t_star": 101}
    plan = {"attempt": 1, "offset_ms": 0, "nonce_slot": 0, "endpoint": "official_rpc"}
    guard = Guard(pending_attempts={"m:b:101:1": {"event": event, "plan": plan, "due": 101}})
    guard.save(state)
    append_jsonl(events, {"event_id": event["event_id"], "attempt": 1, "phase": "intent"})
    recovered = recover_pending(Guard.load(state), events, state)
    final_event = json.loads(events.read_text().splitlines()[-1])
    resumed = Guard.load(state)
    assert recovered == {} and final_event["status"] == "UNKNOWN_RECOVERED_AFTER_INTENT"
    assert resumed.unknown_outcomes == 1 and not resumed.pending_attempts


def test_crash_after_signing_marker_is_recovered_without_resigning():
    events = TEST_ROOT / "crash-signing-events.jsonl"
    state = TEST_ROOT / "crash-signing-guard.jsonl"
    event = {"event_id": "m:b:102", "market": "m", "borrower": "b", "t_star": 102}
    plan = {"attempt": 1, "offset_ms": 0, "nonce_slot": 0, "endpoint": "official_rpc"}
    guard = Guard(pending_attempts={"m:b:102:1": {"event": event, "plan": plan, "due": 102}})
    guard.save(state)
    append_jsonl(events, {"event_id": event["event_id"], "attempt": 1, "phase": "signing"})
    recovered = recover_pending(Guard.load(state), events, state)
    terminal = json.loads(events.read_text().splitlines()[-1])
    assert recovered == {} and terminal["status"] == "UNKNOWN_RECOVERED_AFTER_INTENT"


def test_runtime_expectations_are_operator_pinned_not_quote_supplied():
    event = {"event_id": "m:borrower:123", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": 123, "trigger_kind": "oracle_step_S0"}
    call = {**sample_call(event["event_id"]), "simulation_target": {
        "runtime_code_hash": "0x" + "aa" * 32, "owner_address": "0x" + "33" * 20}}
    class NeverCalled:
        calls_made = 0
        def verify_contract(self, *_args):
            raise AssertionError("caller-owned runtime attestation must not be consumed")
    with pytest.raises(SimulationDependencyError, match="runtime artifact/state layout"):
        process_attempt(event, plan_attempts(event, TimerConfig())[0], call, Account.create(), 0,
                        Guard(), TimerConfig(approved_contract_address=call["contract_address"]),
                        TEST_ROOT / "untrusted-runtime.jsonl", NeverCalled())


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


def test_observation_audit_refuses_manual_clock_status_without_observer_artifacts():
    events = TEST_ROOT / "observed-shadow-events.jsonl"
    predictions = TEST_ROOT / "observed-predictions.jsonl"
    timer = TEST_ROOT / "observed-timer-events.jsonl"
    heartbeat = TEST_ROOT / "observed-timer-heartbeat.jsonl"
    baseline = TEST_ROOT / "observed-run-start.json"
    for path in (events, predictions, timer, heartbeat):
        path.write_text("{}\n")
    baseline.write_text(json.dumps({"started_utc": "1970-01-01T00:01:29Z",
        "acceptance_window_seconds": 21_600, "event_offset_bytes": 0,
        "prediction_offset_bytes": 0, "clock_offset_calibration_status": "REVIEWED"}))
    with pytest.raises(ValueError, match="clock observer artifacts"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)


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
    assert client.call({"to": "0x" + "22" * 20, "data": "0x12345678"})["status"] == "EXECUTION_NO_REVERT_OUTCOME_UNKNOWN"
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
    with pytest.raises(SimulationDependencyError, match="runtime artifact/state layout"):
        process_attempt(event, plan_attempts(event, TimerConfig())[0], call,
                        Account.create(), 0, Guard(),
                        TimerConfig(approved_contract_address=call["contract_address"]),
                        TEST_ROOT / "unverified-simulation.jsonl", simulator)
    assert simulator.calls_made == 0


def test_runtime_and_owner_require_actual_rpc_responses(monkeypatch):
    import bot.liq_wsnet.simulation as simulation
    from Crypto.Hash import keccak

    code = "0x60006000"
    code_hash = "0x" + keccak.new(digest_bits=256, data=bytes.fromhex(code[2:])).digest().hex()
    owner = "0x" + "33" * 20
    responses = [
        {"jsonrpc": "2.0", "id": 1, "result": code},
        {"jsonrpc": "2.0", "id": 2, "result": "0x" + "0" * 24 + owner[2:]},
    ]
    methods = []
    class Response:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return json.dumps(self.body).encode()
    def fake_urlopen(request, timeout):
        payload = json.loads(request.data)
        methods.append(payload["method"])
        response = responses.pop(0)
        return Response(response)
    monkeypatch.setenv("LIQ_READ_RPC_URL", "http://local.invalid")
    monkeypatch.setattr(simulation, "urlopen", fake_urlopen)
    client = EthCallOnly("LIQ_READ_RPC_URL", 100)
    proof = client.verify_contract("0x" + "22" * 20, code_hash, owner)
    assert proof["verification"] == "RPC_VERIFIED"
    assert methods == ["eth_getCode", "eth_call"]
    assert client.calls_made == 2


def test_state_override_verifies_temporary_owner_executors_and_count(monkeypatch):
    import bot.liq_wsnet.simulation as simulation
    from Crypto.Hash import keccak

    runtime = "0x60006000"
    runtime_hash = "0x" + keccak.new(digest_bits=256,
        data=bytes.fromhex(runtime[2:])).digest().hex()
    owner = "0x" + "33" * 20
    executor = "0x" + "44" * 20
    target = "0x" + "55" * 20
    state_override = {target: {"code": runtime, "stateDiff": {
        "0x" + f"{0:064x}": "0x" + owner[2:].rjust(64, "0"),
        "0x" + f"{2:064x}": "0x" + f"{1:064x}",
        "0x" + f"{3:064x}": "0x" + f"{1:064x}"}}}
    answers = [
        "0x" + "0" * 24 + owner[2:],
        "0x" + f"{1:064x}",
        "0x" + f"{1:064x}",
    ]
    captured = []
    class Response:
        def __init__(self, result): self.result = result
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self):
            return json.dumps({"jsonrpc": "2.0", "id": len(captured),
                               "result": self.result}).encode()
    def fake_urlopen(request, timeout):
        captured.append(json.loads(request.data))
        return Response(answers.pop(0))
    monkeypatch.setenv("LIQ_READ_RPC_URL", "http://local.invalid")
    monkeypatch.setattr(simulation, "urlopen", fake_urlopen)
    client = EthCallOnly("LIQ_READ_RPC_URL", 100)
    proof = client.verify_runtime_override(target, runtime, runtime_hash, owner,
                                            [executor], state_override)
    assert proof["verification"] == "STATE_OVERRIDE_OWNER_EXECUTORS_VERIFIED"
    assert [row["method"] for row in captured] == ["eth_call"] * 3
    assert all(row["params"][0]["from"] == owner for row in captured)
    assert all(row["params"][2] == state_override for row in captured)
    assert state_override[target]["stateDiff"]["0x" + f"{3:064x}"] == "0x" + f"{1:064x}"


def test_empty_runtime_code_fails_verification_without_owner_attestation(monkeypatch):
    import bot.liq_wsnet.simulation as simulation
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x"}'
    monkeypatch.setenv("LIQ_READ_RPC_URL", "http://local.invalid")
    monkeypatch.setattr(simulation, "urlopen", lambda *_a, **_k: Response())
    client = EthCallOnly("LIQ_READ_RPC_URL", 100)
    with pytest.raises(SimulationError, match="no runtime code"):
        client.verify_contract("0x" + "22" * 20, "0x" + "00" * 32, "0x" + "33" * 20)
    assert client.calls_made == 1


def test_live_t8_adapter_skips_predictor_rows_without_raw_token_units_and_keeps_heartbeat():
    from bot.liq_wsnet.adapter import LLTV_BY_MARKET
    root = TEST_ROOT / "adapter-no-raw"
    root.mkdir(parents=True, exist_ok=True)
    market = next(iter(LLTV_BY_MARKET))
    borrower = "0x" + "11" * 20
    t_star = int(time.time()) + 10
    prediction = {"market": market, "ts": int(time.time()), "S0": t_star,
                  "n_flip_at_S0": 1, "usd_flip_at_S0": 1.25,
                  "top": [{"u": borrower, "T": t_star,
                               "kind": "oracle_step_S0", "debt_usd": 1.25}]}
    (root / "predictions.jsonl").write_text(json.dumps(prediction) + "\n")
    (root / "source-events.jsonl").write_text("")
    (root / "source-heartbeat.json").write_text(json.dumps({"t": time.time(), "pid": 24301}))
    adapter = Adapter(root / "predictions.jsonl", root / "source-heartbeat.json",
                      root / "quotes.json", root / "calls.jsonl", root / "adapter-events.jsonl",
                      root / "heartbeat.jsonl", "0x" + "22" * 20, 1)
    adapter.source_events = root / "source-events.jsonl"
    result = adapter.run_once()
    hb = json.loads((root / "heartbeat.jsonl").read_text().splitlines()[-1])
    row = json.loads((root / "adapter-events.jsonl").read_text().splitlines()[-1])
    assert result == {"built": 0, "skipped": 1}
    assert hb["heartbeat"] == "RUNNING" and hb["source_fresh"] is True
    assert row["status"] == "SKIPPED_MISSING_OR_AMBIGUOUS_RAW_AMOUNT"
    assert not (root / "calls.jsonl").exists()


def test_live_t8_adapter_uses_raw_amounts_and_refuses_missing_quotes_without_stopping():
    from bot.liq_wsnet.adapter import LLTV_BY_MARKET
    root = TEST_ROOT / "adapter-raw"
    root.mkdir(parents=True, exist_ok=True)
    market = next(iter(LLTV_BY_MARKET))
    borrower = "0x" + "11" * 20
    t_star = int(time.time()) + 10
    prediction = {"market": market, "ts": int(time.time()), "S0": t_star,
                  "n_flip_at_S0": 1, "usd_flip_at_S0": 1.25,
                  "top": [{"u": borrower, "T": t_star,
                           "kind": "oracle_step_S0", "debt_usd": 1.25,
                           "seized_assets_raw": "1234567890123456789"}]}
    (root / "predictions.jsonl").write_text(json.dumps(prediction) + "\n")
    (root / "source-events.jsonl").write_text("")
    (root / "source-heartbeat.json").write_text(json.dumps({"t": time.time(), "pid": 24301}))
    adapter = Adapter(root / "predictions.jsonl", root / "source-heartbeat.json",
                      root / "quotes.json", root / "calls.jsonl", root / "adapter-events.jsonl",
                      root / "heartbeat.jsonl", "0x" + "22" * 20, 1)
    adapter.source_events = root / "source-events.jsonl"
    adapter.run_once()
    skipped = json.loads((root / "adapter-events.jsonl").read_text().splitlines()[-1])
    assert skipped["status"] == "SKIPPED_MISSING_OR_STALE_GAS_ETH_QUOTE"
    quote = {"quote_timestamp": time.time(), "gas_limit": 500000, "gas_price_wei": 1000000,
             "eth_usd": 3000, "nonce_by_slot": [7, 9]}
    (root / "quotes.json").write_text(json.dumps(quote))
    result = adapter.run_once()
    call = json.loads((root / "calls.jsonl").read_text().splitlines()[-1])
    assert result["built"] == 1
    assert call["requests"][0]["seized_assets"] == 1234567890123456789
    assert call["requests"][0]["repaid_shares"] == 0
    assert call["requests"][0]["market_params"]["lltv"] == LLTV_BY_MARKET[market]
    assert Decimal(call["worst_case_gas_usd"]) >= Decimal(500000 * 1000000) / Decimal(10**18) * Decimal(3000)


def test_record_actual_gas_cost_does_not_fold_paper_reserve_into_spent():
    guard = Guard(daily_gas_budget_usd=2.0)
    guard.reserve_worst_case_gas("e1", 0.5, reservation_id="e1:1")
    guard.commit_reservation("e1:1")
    guard.record_gas_cost(0.2, datetime(2026, 10, 9, tzinfo=timezone.utc))
    assert guard.spent_by_day["2026-10-09"] == pytest.approx(0.2)
    assert guard.hypothetical_committed_upper_bound_by_day["2026-10-09"] == pytest.approx(0.5)


def test_paper_reserve_releases_before_dispatch_and_commits_only_after_dispatch_marker():
    when = datetime(2026, 10, 9, tzinfo=timezone.utc)
    guard = Guard(daily_gas_budget_usd=1.0)
    guard.reserve_worst_case_gas("e1", 0.6, when, reservation_id="e1:1")
    guard.release_reservation("e1:1")
    assert guard.paper_reserved_by_day == {}
    assert guard.hypothetical_committed_upper_bound_by_day == {}
    guard.reserve_worst_case_gas("e2", 0.6, when, reservation_id="e2:1")
    guard.commit_reservation("e2:1")
    assert guard.paper_reserved_by_day == {}
    assert guard.hypothetical_committed_upper_bound_by_day["2026-10-09"] == 0.6
    with pytest.raises(SafetyStop, match="exceed daily"):
        guard.reserve_worst_case_gas("e3", 0.5, when, reservation_id="e3:1")


def test_due_lateness_is_rechecked_after_shared_rpc_queue_before_eth_call(monkeypatch):
    import bot.liq_wsnet.cli as cli
    now = [2_000.4]
    monkeypatch.setattr(cli.time, "time", lambda: now[0])
    event = {"event_id": "m:b:due-late", "market": "m", "borrower": "0x" + "11" * 20,
             "t_star": 2_000, "trigger_kind": "oracle_step_S0"}
    due = 2_000.0
    record = {"from": Account.create().address, "scheduled_due_ns": int(due * 1e9)}
    prepared = {"call_spec": {}, "event": event, "plan": {"attempt": 1},
        "intent": {"to": "0x" + "22" * 20, "gas_limit": 500_000, "data": "0x1234"},
        "record": record, "tx_hash": "0x" + "11" * 32,
        "quote_epoch": now[0], "block_selector": "latest"}
    class SharedGateDelay:
        last_request_started_ns = None
        last_response_received_ns = None
        called = False
        def call(self, *_args, before_request=None, **_kwargs):
            now[0] += 15.7
            before_request()
            self.called = True
            raise AssertionError("late request must not reach transport")
    simulator = SharedGateDelay()
    events = TEST_ROOT / "rpc-queue-late-events.jsonl"
    config = TimerConfig(live_stop=TEST_ROOT / "absent-stop-for-rpc-late", quote_max_age_seconds=100)
    with pytest.raises(SafetyStop, match="after shared RPC admission"):
        cli.simulate_prepared(prepared, config, simulator, events, max_lateness_ms=250)
    assert not simulator.called
    assert not events.exists() or not any(json.loads(row).get("phase") == "would_dispatch"
                                          for row in events.read_text().splitlines())


def test_pre_sign_crash_releases_reservation_without_resigning():
    events = TEST_ROOT / "pre-sign-crash-events.jsonl"
    state = TEST_ROOT / "pre-sign-crash-guard.jsonl"
    event = {"event_id": "m:b:103", "market": "m", "borrower": "b", "t_star": 103}
    plan = {"attempt": 1, "offset_ms": 0, "nonce_slot": 0, "endpoint": "official_rpc"}
    guard = Guard(pending_attempts={"m:b:103:1": {"event": event, "plan": plan, "due": 103}})
    guard.reserve_worst_case_gas("m:b:103", 0.5, reservation_id="m:b:103:1")
    guard.save(state)
    recovered = recover_pending(Guard.load(state), events, state)
    resumed = Guard.load(state)
    assert recovered == {}
    assert resumed.paper_reserved_by_day == {}
    rows = [json.loads(row) for row in events.read_text().splitlines()]
    assert rows[-1]["status"] == "RECOVERED_BEFORE_SIGNING"


def test_clock_observer_samples_without_any_candidate_at_no_more_than_point_two_rps(monkeypatch):
    import types
    import bot.liq_wsnet.adapter as adapter_module
    now = [100.0]
    monkeypatch.setattr(adapter_module.time, "monotonic", lambda: now[0])
    class FakeRpc:
        request_count = 0
        def snapshot(self):
            self.request_count += 1
            wall = time.time_ns()
            return {"block_number": 100 + self.request_count, "block_hash": "0x" + f"{self.request_count:064x}",
                    "block_timestamp": int(time.time()), "request_started_ns": wall - 2_000_000,
                    "response_received_ns": wall}
    root = TEST_ROOT / f"clock-no-candidate-{time.time_ns()}"
    rpc = FakeRpc()
    adapter = Adapter(root / "predictions.jsonl", root / "source-hb.json", None,
        root / "calls.jsonl", root / "adapter-events.jsonl", root / "adapter-heartbeat.jsonl",
        "0x" + "22" * 20, 1)
    adapter.morpho_provider = types.SimpleNamespace(rpc=rpc)
    adapter.source_events = root / "source-events.jsonl"
    adapter.clock_observer.ntp_reader = lambda: {"status": "UNKNOWN", "captured_at_ns": time.time_ns()}
    adapter.run_once()
    now[0] += 4.9
    adapter.run_once()
    assert rpc.request_count == 1
    now[0] += 0.5
    adapter.run_once()
    assert rpc.request_count == 2
    rows = adapter.clock_observations_path.read_text().splitlines()
    assert len(rows) == 2 and all(json.loads(row)["block_hash"].startswith("0x") for row in rows)
    assert adapter.prediction_offset == 0


def test_timer_audit_intent_carries_ohio_reader_receipt_time():
    event = {"event_id": "m:b:500", "market": "m", "borrower": "b", "t_star": 500,
             "prediction_t": 490, "reader_received_at_ns": 491_000_000_000,
             "clock_calibration_status": "UNKNOWN", "clock_offset_uncertainty_ms": None}
    record = make_event_record(event, attempted_ns=492_000_000_000)
    assert record["prediction_t"] == 490
    assert record["reader_received_at_ns"] == 491_000_000_000
    assert record["clock_calibration_status"] == "UNKNOWN"


def test_timer_unknown_clock_waits_without_consuming_or_dispatching_prediction(monkeypatch, capsys):
    import argparse
    import bot.liq_wsnet.cli as cli
    root = TEST_ROOT / f"unknown-clock-wait-{time.time_ns()}"
    root.mkdir(parents=True, exist_ok=True)
    predictions = root / "predictions.jsonl"
    now = int(time.time())
    predictions.write_text(json.dumps({"t": now, "market": "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        "top": [{"u": "0x" + "11" * 20, "T": now + 300}]}) + "\n")
    monkeypatch.setattr(cli, "read_calibration", lambda *_a, **_k: {"status": "UNKNOWN", "reason": "stale"})
    args = argparse.Namespace(real=False, live_stop=root / "LIVE_STOP", daily_gas_budget_usd=2.0,
        event_limit=3, failure_limit=3, nonce_accounts=1, clock_offset_ms=0.0,
        rpc_budget_rps=1.5, first_send_offset_ms=0.0, retry_delays_ms="100,200,300",
        drift_window_ms=2500, block_interval_ms=1000, contract_address=None,
        quote_max_age_seconds=60, guard_state=root / "guard.json", enable_eth_call=False,
        offset=0, duration_seconds=60, events=root / "events.jsonl", clock_calibration=root / "calibration.json",
        clock_observations=root / "observations.jsonl", clock_observations_offset=0,
        heartbeat=root / "heartbeat.jsonl", once=True, poll_seconds=1, predictions=predictions)
    assert cli.run(args) == 0
    assert not args.events.exists()
    heartbeat = json.loads(args.heartbeat.read_text().splitlines()[-1])
    assert heartbeat["clock_calibration_status"] == "UNKNOWN"
    assert heartbeat["broadcasts"] == 0
    assert json.loads(capsys.readouterr().out)["events_seen"] == 0
