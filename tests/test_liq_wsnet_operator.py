import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from Crypto.Hash import keccak
from eth_account import Account
import pytest
from types import SimpleNamespace

from bot.liq_wsnet.operator import (LiveAuthorization, LiqWsNetOperator,
                                    OperatorJournal, PreflightSnapshot,
                                    verify_preflight)
from bot.liq_wsnet.plan import (PINNED_ABI_SHA256, PINNED_ARTIFACT_SHA256,
                                PINNED_RUNTIME_SHA256)

CONTRACT = "0x" + "11" * 20
OWNER = "0x" + "22" * 20
_TEST_SIGNER = Account.from_key(bytes.fromhex("01" * 32))
EOA = _TEST_SIGNER.address
BORROWER = "0x" + "44" * 20
TX = "0x" + "55" * 32
BLOCK_HASH = "0x" + "66" * 32


def _approval(tmp_path, route="official_rpc", max_attempts=2, daily_budget=1.0, executors=None):
    evidence = {}
    for label in ("C1", "C2"):
        path = tmp_path / f"{label}.evidence"
        path.write_text(label + " reviewed evidence")
        evidence[label] = {"status": "PASS", "evidence_path": str(path),
                           "evidence_sha256": "0x" + hashlib.sha256(path.read_bytes()).hexdigest()}
    level1_path = tmp_path / "level1.approval"
    level1_path.write_text("independent Level-1 approval")
    now = datetime.now(timezone.utc)
    quote_path = tmp_path / "eth-usd-quote.json"
    quote_row = {"schema":"liq-usd-quote-v1","source_id":"coinbase_app_spot:ETH-USD",
        "basis":"USD_REFERENCE","price":"3000",
        "timestamp":now.timestamp(),"fetched_at":now.timestamp(),
        "raw_response_body":json.dumps({"data":{"amount":"3000","currency":"USD"}},separators=(",",":")),
        "raw_response_sha256":hashlib.sha256(json.dumps({"data":{"amount":"3000","currency":"USD"}},separators=(",",":")).encode()).hexdigest()}
    quote_path.write_text(json.dumps(quote_row,sort_keys=True,separators=(",",":")))
    executor_addresses = [_value.lower() for _value in (executors or [EOA])]
    if len(executor_addresses) == 3:
        attempt_plan = [{"executor":executor_addresses[0],"route":"blockrazor","offset_ms":0},
                        {"executor":executor_addresses[1],"route":"official_rpc","offset_ms":1000},
                        {"executor":executor_addresses[2],"route":"official_rpc","offset_ms":2000}]
    else:
        attempt_plan = [{"executor":executor_addresses[0],"route":route,"offset_ms":0}]
    doc = {"schema": "liq-operator-approval-v1", "user_live_authorized": True,
           "level1_approval": {"status": "APPROVED", "approval_ref": "review-ticket",
             "evidence_path": str(level1_path),
             "evidence_sha256": "0x" + hashlib.sha256(level1_path.read_bytes()).hexdigest()},
           **evidence, "chain_id": 4663, "route": route,
           "contract_address": CONTRACT, "owner": OWNER, "executors": list(executors or [EOA]),
           "min_profit_usdg":1,"attempt_plan":attempt_plan,
           "candidate_source":{"predictions_path":str((tmp_path/"predictions.jsonl").resolve()),
             "calls_path":str((tmp_path/"calls.jsonl").resolve()),
             "source_heartbeat_path":str((tmp_path/"source-heartbeat.json").resolve()),
             "adapter_heartbeat_path":str((tmp_path/"adapter-heartbeat.jsonl").resolve()),
             "expected_source_pid":24301,"heartbeat_max_age_s":180.0,
             "prediction_max_age_s":180.0,"call_max_age_s":180.0,"position_max_age_s":180.0},
           "artifact_sha256": "0x" + PINNED_ARTIFACT_SHA256,
           "abi_sha256": "0x" + PINNED_ABI_SHA256,
           "runtime_sha256": "0x" + PINNED_RUNTIME_SHA256,
           "live_stop_path": str(tmp_path / "LIVE_STOP"),
           "operator_journal_path": str((tmp_path / "operator-journal.jsonl").resolve()),
           "rpc_limiter_state_path": str((tmp_path / "rpc-limiter-state").resolve()),
           "clock_source":{"calibration_path":str((tmp_path/"clock-calibration.json").resolve()),
             "observations_path":str((tmp_path/"clock-observations.jsonl").resolve()),
             "rpc_endpoint_alias":"rh_official","sample_interval_s":5.37},
           "budget_basis": "USD_REFERENCE", "limits": {
               "gas_limit": 100000, "max_gas_price_wei": 1000000000,
               "max_native_wei_per_tx": 100000000000000,
               "max_native_wei_per_day": 1000000000000000,
               "max_attempts_per_event": max_attempts, "daily_gas_budget_usd": daily_budget},
           "eth_usd_quote": {"price": "3000", "timestamp": now.timestamp(),
                             "basis": "USD_REFERENCE", "max_age_s": 60},
           "eth_usd_quote_source": {"provider":"coinbase_app_spot","source_id":"coinbase_app_spot:ETH-USD",
             "pair":"ETH-USD","url":"https://api.coinbase.com/v2/prices/ETH-USD/spot",
             "quote_path":str(quote_path.resolve()),"refresh_interval_s":35,"max_age_s":60,
             "max_deviation_pct":5.0},
           "expires_at": (now + timedelta(hours=1)).isoformat(),
           "receipt_confirmations": 12, "pre_sign_lead_ms": 25000,
           "pre_sign_tolerance_ms": 250, "max_clock_offset_ms": 50}
    if route == "blockrazor":
        doc["blockrazor"] = {"enabled": True,
            "endpoint": "https://us.robinhood.blockrazor.io",
            "token_env": "LIQ_TEST_BR_TOKEN",
            "global_state_path": str(tmp_path / "blockrazor-global-ledger.json")}
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    record = {"schema": "liq-level1-approval-v1", "status": "APPROVED",
              "approval_ref": "review-ticket",
              "manifest_sha256": "0x" + hashlib.sha256(canonical).hexdigest(),
              "C1_evidence_sha256": evidence["C1"]["evidence_sha256"],
              "C2_evidence_sha256": evidence["C2"]["evidence_sha256"]}
    trusted_path = tmp_path / "trusted-level1-record.json"
    record_raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    trusted_path.write_bytes(record_raw)
    return LiveAuthorization.from_document(doc, trusted_approval_path=trusted_path,
        trusted_approval_sha256="0x" + hashlib.sha256(record_raw).hexdigest(), runtime_ack="AUTHORIZE_LIQ_WSNET_LIVE_SEND")


def _receipt(success=True):
    topic = "0x" + keccak.new(digest_bits=256,
        data=b"CandidateAttempted(address,bool,uint256,uint256)").hexdigest()
    borrower_topic = "0x" + BORROWER[2:].rjust(64, "0")
    log = {"address": CONTRACT, "topics": [topic, borrower_topic],
           "data": "0x" + ("1" if success else "0").zfill(64) + ("2").zfill(64) + ("3").zfill(64),
           "transactionHash": TX, "blockNumber": "0x7", "blockHash": BLOCK_HASH}
    return {"transactionHash": TX, "from": EOA, "to": CONTRACT, "blockNumber": "0x7",
            "blockHash": BLOCK_HASH, "status": "0x1", "gasUsed": "0x5208",
            "effectiveGasPrice": "0x3b9aca00", "logs": [log]}


class Rpc:
    def __init__(self, receipt, stop_path=None, canonical_hash=BLOCK_HASH, head="0x12"):
        self.receipt = receipt
        self.sent = 0
        self.stop_path = stop_path
        self.canonical_hash = canonical_hash
        self.head = head
    def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
        if dispatch_guard is not None: dispatch_guard()
        self.sent += 1
        tx_hash = "0x" + keccak.new(digest_bits=256, data=raw).hexdigest()
        self.receipt["transactionHash"] = tx_hash
        for log in self.receipt.get("logs", []):
            log["transactionHash"] = tx_hash
        if self.stop_path is not None:
            self.stop_path.write_text("LIVE_STOP")
        return tx_hash
    def read(self, method, params):
        if method == "eth_getTransactionReceipt":
            return self.receipt
        if method == "eth_gasPrice":
            return "0x3b9aca00"
        if method == "eth_estimateGas":
            return "0x5208"
        if method == "eth_getBlockByNumber":
            return {"number": params[0], "hash": self.canonical_hash}
        if method == "eth_blockNumber":
            return self.head
        raise AssertionError("unexpected fake RPC method")



def test_opaque_preflight_moves_rpc_outside_signing_window_and_is_one_use(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    journal = OperatorJournal(tmp_path / "opaque-preflight.jsonl")
    now = [time.time_ns()]
    monotonic = [100.0]
    due = now[0] + 60_000_000_000
    request = {"borrower": BORROWER, "seized_assets": 1, "min_profit_usdg": 1}
    rpc_reads = []
    class PreflightRpc(Rpc):
        def read(self, method, params):
            rpc_reads.append(method)
            return super().read(method, params)
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT, PINNED_RUNTIME_SHA256,
          OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    operator = LiqWsNetOperator(approval, PreflightRpc(_receipt()), journal,
        Path(approval.document["live_stop_path"]), wall_time_ns=lambda: now[0],
        clock_offset_reader=lambda: 0.0)
    operator.monotonic = lambda: monotonic[0]
    digest = "ab" * 32
    snapshot = operator.preflight("scheduled-event", request, EOA,
        chain_tstar_ns=due, due_at_ns=due, candidate_sha256=digest)
    initial_reads = tuple(rpc_reads)
    assert initial_reads == ("eth_gasPrice", "eth_estimateGas")
    # The actual signer is called only after the immutable 25-second lead opens;
    # the already completed RPC preflight does not block that window.
    now[0] = due - 25_000_000_000
    monotonic[0] += 35.0
    loaded = []
    prepared = operator.prepare("scheduled-event", request, EOA,
        lambda: (loaded.append(True) or _TEST_SIGNER), due,
        chain_tstar_ns=due, preflight=snapshot, candidate_sha256=digest)
    assert prepared.executor == EOA.lower() and loaded == [True]
    assert tuple(rpc_reads) == initial_reads
    with pytest.raises(Exception, match="opaque preflight"):
        operator.prepare("scheduled-event", request, EOA, lambda: pytest.fail("must not sign twice"),
            due, chain_tstar_ns=due, preflight=snapshot, candidate_sha256=digest)


def test_opaque_preflight_expiry_and_candidate_binding_fail_before_signer(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    now = [time.time_ns()]
    monotonic = [10.0]
    due = now[0] + 60_000_000_000
    request = {"borrower": BORROWER, "seized_assets": 1, "min_profit_usdg": 1}
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda *_: PreflightSnapshot(1, CONTRACT, PINNED_RUNTIME_SHA256,
          OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    operator = LiqWsNetOperator(approval, Rpc(_receipt()), OperatorJournal(tmp_path / "opaque-expiry.jsonl"),
        Path(approval.document["live_stop_path"]), wall_time_ns=lambda: now[0],
        clock_offset_reader=lambda: 0.0)
    operator.monotonic = lambda: monotonic[0]
    snapshot = operator.preflight("bound-event", request, EOA,
        chain_tstar_ns=due, due_at_ns=due, candidate_sha256="cd" * 32)
    now[0] = due - 25_000_000_000
    monotonic[0] += 61.0
    signer_called = []
    with pytest.raises(Exception, match="opaque preflight"):
        operator.prepare("bound-event", request, EOA,
          lambda: (signer_called.append(True) or _TEST_SIGNER), due,
          chain_tstar_ns=due, preflight=snapshot, candidate_sha256="ef" * 32)
    assert signer_called == []

def test_blockrazor_route_requires_explicit_approved_token_and_shared_ledger_refs(tmp_path):
    approval=_approval(tmp_path)
    doc=dict(approval.document); doc["route"]="blockrazor"
    with pytest.raises(Exception,match="fixed Ohio endpoint, token env reference, and absolute shared ledger"):
        LiveAuthorization.from_document(doc,
            trusted_approval_path=approval._trusted_approval_path,
            trusted_approval_sha256=approval._trusted_approval_sha256,
            runtime_ack="AUTHORIZE_LIQ_WSNET_LIVE_SEND")


def test_slow_readonly_preflight_that_consumes_sign_window_never_loads_signer(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    journal = OperatorJournal(tmp_path / "slow-preflight-journal.jsonl")
    now = [__import__("time").time_ns()]
    due = now[0] + 25_000_000_000
    calls = []
    class SlowReadOnlyRpc(Rpc):
        def read(self, method, params):
            calls.append(method)
            value = super().read(method, params)
            if method == "eth_estimateGas":
                now[0] += 1_000_000_000
            return value
    rpc = SlowReadOnlyRpc(_receipt())
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    operator = LiqWsNetOperator(approval, rpc, journal,
        Path(approval.document["live_stop_path"]), wall_time_ns=lambda: now[0],
        clock_offset_reader=lambda: 0.0)
    signer_calls = []
    def load_signer():
        signer_calls.append(True)
        return _TEST_SIGNER
    with pytest.raises(Exception, match="pre-sign window"):
        operator.prepare("slow-read-event", {"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":1}, EOA, load_signer, due, chain_tstar_ns=due)
    assert "eth_estimateGas" in calls and not signer_calls
    assert not journal.path.exists() and rpc.sent == 0


def test_dispatch_requires_due_and_matches_contract_event_emitter(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    rpc = Rpc(_receipt())
    journal = OperatorJournal(tmp_path / "journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    clock = [__import__("time").time_ns()]
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda: clock[0], clock_offset_reader=lambda: 0.0)
    due_at = clock[0] + 25_000_000_000
    attempt = operator.prepare("evt1", {"borrower": BORROWER, "seized_assets": 1,
                                         "min_profit_usdg": 1}, EOA,
                               lambda: _TEST_SIGNER, due_at_ns=due_at, chain_tstar_ns=due_at)
    assert operator.dispatch(attempt)["status"] == "WAIT_DUE"
    assert rpc.sent == 0
    clock[0] = due_at
    result = operator.dispatch(attempt)
    assert rpc.sent == 1
    assert result["status"] == "SUCCESS"
    assert result["actual_gross_profit_usd"] is None
    assert result["verification_scope"].startswith("receipt/log structural")
    with pytest.raises(Exception, match="in-memory operator-prepared"):
        operator.dispatch(attempt)


def _skipped_receipt():
    reason = "0x" + keccak.new(digest_bits=256, data=b"HEALTHY").hexdigest()
    topic = "0x" + keccak.new(digest_bits=256,
        data=b"CandidateSkipped(address,bytes32)").hexdigest()
    log = {"address":CONTRACT, "topics":[topic,
        "0x"+BORROWER[2:].rjust(64,"0"), reason], "data":"0x",
        "transactionHash":TX, "blockNumber":"0x7", "blockHash":BLOCK_HASH}
    receipt = _receipt()
    receipt["logs"] = [log]
    return receipt


def test_candidate_skipped_closes_measured_nonce_charges_actual_native_and_quote_budget(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    rpc = Rpc(_skipped_receipt())
    journal = OperatorJournal(tmp_path / "skip-journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    clock = [__import__("time").time_ns()]
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda: clock[0], clock_offset_reader=lambda: 0.0)
    due = clock[0] + 25_000_000_000
    operator.prepare("skip-event", {"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1}, EOA, lambda:_TEST_SIGNER, due, chain_tstar_ns=due)
    clock[0] = due
    result = operator.dispatch(next(iter(operator._prepared.values())))
    assert result["status"] == "SKIPPED" and result["resend"] is False
    assert result["candidate_skip_reason"] == "HEALTHY"
    assert result["gas_paid_native_wei"] == 21_000 * 1_000_000_000
    assert result["actual_fee_usd"] is None and result["actual_net_profit_usd"] is None
    terminal = json.loads(journal.path.read_text().splitlines()[-1])
    assert terminal["phase"] == "RECEIPT"
    assert terminal["actual_native_wei"] == 21_000 * 1_000_000_000
    assert Decimal(terminal["usd_budget_charge_quote"]) == Decimal("0.3")
    assert terminal["liquidation_outcome"] == "SKIPPED"
    with pytest.raises(Exception, match="pending nonce has not advanced"):
        journal.reserve(event_id="skip-event", executor=EOA.lower(), nonce=0, gas_limit=100000,
            gas_price_wei=1000000000, max_native_day=10**15, max_usd_day=Decimal("1"),
            native_usd=Decimal("3000"), max_attempts=3, now=datetime.now(timezone.utc))
    assert rpc.sent == 1


def test_unclassified_successful_receipt_keeps_nonce_and_reservation_unresolved(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    receipt = _receipt(); receipt["logs"] = []
    rpc = Rpc(receipt)
    journal = OperatorJournal(tmp_path / "unknown-journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    clock = [__import__("time").time_ns()]
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda: clock[0], clock_offset_reader=lambda: 0.0)
    due = clock[0] + 25_000_000_000
    operator.prepare("unknown-event", {"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1}, EOA, lambda:_TEST_SIGNER, due, chain_tstar_ns=due)
    clock[0] = due
    result = operator.dispatch(next(iter(operator._prepared.values())))
    assert result["status"] == "UNKNOWN" and result["resend"] is False
    assert json.loads(journal.path.read_text().splitlines()[-1])["phase"] == "UNKNOWN"
    with pytest.raises(Exception, match="unresolved nonce/receipt"):
        journal.reserve(event_id="second-event", executor=EOA.lower(), nonce=1, gas_limit=100000,
            gas_price_wei=1000000000, max_native_day=10**15, max_usd_day=Decimal("1"),
            native_usd=Decimal("3000"), max_attempts=3, now=datetime.now(timezone.utc))
    recovered = operator.recover_pending()
    assert recovered[0]["status"] == "UNKNOWN" and recovered[0]["resend"] is False
    assert json.loads(journal.path.read_text().splitlines()[-1])["phase"] == "UNKNOWN"
    assert rpc.sent == 1


def test_limiter_delay_expiring_send_window_cancels_before_transport_io(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    clock = [__import__("time").time_ns()]
    class DelayedRpc(Rpc):
        def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
            clock[0] += 300_000_000  # simulated shared endpoint limiter wait beyond 250ms
            if dispatch_guard is not None: dispatch_guard()
            self.sent += 1
            raise AssertionError("HTTP opener must not run after the approved lateness window")
    rpc = DelayedRpc(_receipt())
    journal = OperatorJournal(tmp_path / "delayed-journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT, PINNED_RUNTIME_SHA256,
            OWNER, (EOA.lower(),), {EOA.lower():10**18}, {EOA.lower():0}))
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda:clock[0], clock_offset_reader=lambda:0.0)
    due = clock[0] + 25_000_000_000
    prepared = operator.prepare("late-event", {"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1}, EOA, lambda:_TEST_SIGNER, due, chain_tstar_ns=due)
    clock[0] = due
    with pytest.raises(Exception, match="cancelled before HTTP request"):
        operator.dispatch(prepared)
    assert rpc.sent == 0
    rows = journal.read_rows()
    assert [r["phase"] for r in rows][-2:] == ["SEND_STARTED", "CANCELLED"]
    assert rows[-1]["network_attempted"] is False
    # Known pre-IO cancellation releases this nonce/reservation; it cannot strand the EOA.
    new_id = journal.reserve(event_id="next-event", executor=EOA.lower(), nonce=0,
        gas_limit=10, gas_price_wei=10, max_native_day=10**15,
        max_usd_day=Decimal("2"), native_usd=Decimal("3000"), max_attempts=3,
        now=datetime.now(timezone.utc))
    assert new_id


def test_dispatch_source_gate_cancels_stale_candidate_before_network_io(tmp_path, monkeypatch):
    from bot.liq_wsnet.operator import OperatorStop
    approval=_approval(tmp_path)
    clock=[__import__("time").time_ns()]
    rpc=Rpc(_receipt())
    journal=OperatorJournal(tmp_path/"source-gate.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc,_approval:PreflightSnapshot(1,CONTRACT,PINNED_RUNTIME_SHA256,OWNER,
            (EOA.lower(),),{EOA.lower():10**18},{EOA.lower():0}))
    operator=LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda:clock[0],clock_offset_reader=lambda:0.0)
    due=clock[0]+25_000_000_000
    prepared=operator.prepare("source-changed",{"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1},EOA,lambda:_TEST_SIGNER,due,chain_tstar_ns=due)
    clock[0]=due
    def invalidated_source(): raise OperatorStop("fresh candidate digest changed")
    with pytest.raises(Exception,match="cancelled before HTTP request"):
        operator.dispatch(prepared,pre_send_check=invalidated_source)
    assert rpc.sent==0
    terminal=journal.read_rows()[-1]
    assert terminal["phase"]=="CANCELLED" and terminal["network_attempted"] is False


def test_cancel_prepared_releases_only_owned_unsent_reservation(tmp_path, monkeypatch):
    approval=_approval(tmp_path)
    clock=[__import__("time").time_ns()]
    rpc=Rpc(_receipt())
    journal=OperatorJournal(tmp_path/"manual-cancel.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc,_approval:PreflightSnapshot(1,CONTRACT,PINNED_RUNTIME_SHA256,OWNER,
            (EOA.lower(),),{EOA.lower():10**18},{EOA.lower():0}))
    operator=LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda:clock[0],clock_offset_reader=lambda:0.0)
    due=clock[0]+25_000_000_000
    prepared=operator.prepare("invalidated",{"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1},EOA,lambda:_TEST_SIGNER,due,chain_tstar_ns=due)
    operator.cancel_prepared(prepared,"source heartbeat stale")
    assert prepared.attempt_id not in operator._prepared and rpc.sent==0
    assert journal.read_rows()[-1]["network_attempted"] is False
    with pytest.raises(Exception,match="only the owning operator"):
        LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"])).cancel_prepared(
            prepared,"foreign operator")


def test_transport_failure_after_opener_keeps_attempt_unknown_and_nonce_locked(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    clock = [__import__("time").time_ns()]
    class OpenThenFailRpc(Rpc):
        def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
            if dispatch_guard is not None: dispatch_guard()
            self.sent += 1  # marks that the request crossed the opener boundary
            raise OSError("synthetic connection reset after request")
    rpc = OpenThenFailRpc(_receipt())
    journal = OperatorJournal(tmp_path / "opened-failure-journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT, PINNED_RUNTIME_SHA256,
            OWNER, (EOA.lower(),), {EOA.lower():10**18}, {EOA.lower():0}))
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda:clock[0], clock_offset_reader=lambda:0.0)
    due = clock[0] + 25_000_000_000
    prepared = operator.prepare("open-event", {"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1}, EOA, lambda:_TEST_SIGNER, due, chain_tstar_ns=due)
    clock[0] = due
    with pytest.raises(Exception, match="outcome unknown"):
        operator.dispatch(prepared)
    assert rpc.sent == 1
    assert journal.read_rows()[-1]["phase"] == "UNKNOWN"
    with pytest.raises(Exception, match="unresolved nonce/receipt"):
        journal.reserve(event_id="other-event", executor=EOA.lower(), nonce=0,
            gas_limit=10, gas_price_wei=10, max_native_day=10**15,
            max_usd_day=Decimal("2"), native_usd=Decimal("3000"), max_attempts=3,
            now=datetime.now(timezone.utc))


def test_recovery_closes_receipt_without_resending(tmp_path):
    approval = _approval(tmp_path)
    rpc = Rpc(_receipt(success=False))
    journal = OperatorJournal(tmp_path / "journal.jsonl")
    journal.append({"phase": "RESERVED", "attempt_id": "a2", "event_id": "evt2",
                    "executor": EOA, "nonce": 4, "day": "2026-10-09",
                    "reserve_native_wei": 100, "reserve_usd": "0.01", "native_usd": "3000"})
    journal.append({"phase": "SIGNED", "attempt_id": "a2", "event_id": "evt2",
                    "tx_hash": TX, "contract_address": CONTRACT, "borrower": BORROWER})
    journal.append({"phase": "UNKNOWN", "attempt_id": "a2", "event_id": "evt2", "tx_hash": TX})
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]))
    rows = operator.recover_pending()
    assert rows[0]["status"] == "FAIL"
    assert rows[0]["resend"] is False
    assert rpc.sent == 0
    assert json.loads(journal.path.read_text().splitlines()[-1])["phase"] == "RECEIPT"


def test_persistent_nonce_budget_isolated_per_executor(tmp_path):
    journal_path = tmp_path / "journal.jsonl"
    journal = OperatorJournal(journal_path)
    now = datetime.now(timezone.utc)
    args = {"event_id": "event-a", "gas_limit": 10, "gas_price_wei": 10,
            "max_native_day": 1000, "max_usd_day": Decimal("2"),
            "native_usd": Decimal("3000"), "max_attempts": 3, "now": now}
    journal.reserve(executor=EOA.lower(), nonce=7, **args)
    # A cold-started journal object preserves the reserved nonce and budget.
    cold = OperatorJournal(journal_path)
    cold.reserve(executor="0x" + "77" * 20, nonce=2,
                 **{**args, "event_id": "event-b"})
    with pytest.raises(Exception, match="unresolved nonce/receipt"):
        OperatorJournal(journal_path).reserve(executor=EOA.lower(), nonce=7,
            **{**args, "event_id": "event-c"})


def test_official_and_blockrazor_routes_share_event_nonce_budget_and_k3(tmp_path, monkeypatch):
    official_dir=tmp_path/"official"; official_dir.mkdir()
    br_dir=tmp_path/"blockrazor"; br_dir.mkdir()
    route_signers=[Account.from_key(bytes([value])*32) for value in (11,12,13)]
    route_eoas=[signer.address.lower() for signer in route_signers]
    official=_approval(official_dir,route="official_rpc",max_attempts=3,daily_budget=2.0,executors=route_eoas)
    blockrazor=_approval(br_dir,route="blockrazor",max_attempts=3,daily_budget=2.0,executors=route_eoas)
    shared_path=tmp_path/"shared-route-journal.jsonl"
    journal=OperatorJournal(shared_path)
    transport=Rpc(_receipt())
    nonce_by_executor={address:0 for address in route_eoas}
    def preflight(_rpc,_approval):
        return PreflightSnapshot(1,CONTRACT,PINNED_RUNTIME_SHA256,OWNER,tuple(route_eoas),
            {address:10**18 for address in route_eoas},dict(nonce_by_executor))
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",preflight)
    class FakeBlockRazorRoute:
        def read(self,method,params): return transport.read(method,params)
        def submit_raw_transaction(self,raw,*,authorization,dispatch_permit=None,dispatch_guard=None):
            assert authorization.route=="blockrazor"
            return transport.submit_raw_transaction(raw,authorization=authorization,dispatch_permit=dispatch_permit,
                                                    dispatch_guard=dispatch_guard)
    routes=[(official,transport,1),(blockrazor,FakeBlockRazorRoute(),0),(official,transport,2)]
    chain_tstar=__import__("time").time_ns()+25_000_000_000
    for _index,(approval,rpc,executor_index) in enumerate(routes):
        plan_offset=approval.attempt_plan_entry(route_eoas[executor_index])["offset_ms"]
        now=[chain_tstar+plan_offset*1_000_000-25_000_000_000]
        operator=LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
            wall_time_ns=lambda:now[0],clock_offset_reader=lambda:0.0)
        due=chain_tstar+plan_offset*1_000_000
        prepared=operator.prepare("shared-event",{"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":1},route_eoas[executor_index],lambda i=executor_index:route_signers[i],due,
            chain_tstar_ns=chain_tstar)
        assert prepared.nonce==nonce_by_executor[route_eoas[executor_index]]
        transport.receipt["from"]=route_eoas[executor_index]
        now[0]=due
        assert operator.dispatch(prepared)["status"]=="SUCCESS"
        nonce_by_executor[route_eoas[executor_index]]+=1
    rows=[json.loads(x) for x in shared_path.read_text().splitlines()]
    reserved=[row for row in rows if row["phase"]=="RESERVED"]
    assert [row["nonce"] for row in reserved]==[0,0,0]
    assert all(row["event_id"]=="shared-event" for row in reserved)
    assert [row["route"] for row in reserved]==["official_rpc","blockrazor","official_rpc"]
    assert sum(row["phase"]=="SEND_STARTED" for row in rows)==3
    assert sum(Decimal(row["reserve_usd"]) for row in reserved)==Decimal("0.945")
    with pytest.raises(Exception,match="K event attempt limit"):
        journal.reserve(event_id="shared-event",executor=EOA.lower(),nonce=3,gas_limit=100000,
            gas_price_wei=1000000000,max_native_day=10**15,max_usd_day=Decimal("2"),
            native_usd=Decimal("3000"),max_attempts=3,now=datetime.now(timezone.utc))
    # A second candidate can use BR once; its next attempt must use the approved official route.
    now=[__import__("time").time_ns()]
    br_operator=LiqWsNetOperator(blockrazor,FakeBlockRazorRoute(),journal,
        Path(blockrazor.document["live_stop_path"]),wall_time_ns=lambda:now[0],clock_offset_reader=lambda:0.0)
    due=now[0]+25_000_000_000
    br_prepared=br_operator.prepare("br-cap-event",{"borrower":BORROWER,"seized_assets":1,
        "min_profit_usdg":1},route_eoas[0],lambda:route_signers[0],due,chain_tstar_ns=due)
    assert br_prepared.nonce==nonce_by_executor[route_eoas[0]]
    transport.receipt["from"]=route_eoas[0]
    now[0]=due; assert br_operator.dispatch(br_prepared)["status"]=="SUCCESS"
    with pytest.raises(Exception,match="BlockRazor attempt cap is one"):
        journal.reserve(event_id="br-cap-event",executor=EOA.lower(),nonce=4,gas_limit=100000,
            gas_price_wei=1000000000,max_native_day=10**15,max_usd_day=Decimal("2"),
            native_usd=Decimal("3000"),max_attempts=3,now=datetime.now(timezone.utc),route="blockrazor")
    assert transport.sent==4


def test_parallel_same_event_reservations_count_k_and_survive_skipped_attempt(tmp_path, monkeypatch):
    signers = [Account.from_key(bytes([value]) * 32) for value in (1, 2, 3)]
    executors = [signer.address.lower() for signer in signers]
    approvals = []
    for index, route in enumerate(("blockrazor", "official_rpc", "official_rpc")):
        folder = tmp_path / f"route-{index}"
        folder.mkdir()
        approvals.append(_approval(folder, route=route, max_attempts=3,
                                   daily_budget=2.0, executors=executors))
    journal = OperatorJournal(tmp_path / "parallel-journal.jsonl")
    shared_clock = [__import__("time").time_ns()]
    due = shared_clock[0] + 25_000_000_000
    rpc_by_index = []
    operator_by_index = []

    class FakeBr:
        def __init__(self, inner): self.inner = inner
        def read(self, method, params): return self.inner.read(method, params)
        def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
            assert authorization.route == "blockrazor"
            return self.inner.submit_raw_transaction(raw, authorization=authorization,
                dispatch_permit=dispatch_permit, dispatch_guard=dispatch_guard)

    for index, approval in enumerate(approvals):
        receipt = _skipped_receipt() if index == 0 else _receipt()
        receipt["from"] = executors[index]
        rpc = Rpc(receipt)
        rpc_by_index.append(rpc)
        def preflight(_rpc, _approval):
            return PreflightSnapshot(1, CONTRACT, PINNED_RUNTIME_SHA256, OWNER,
                tuple(executors), {address: 10**18 for address in executors},
                {address: 0 for address in executors})
        monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight", preflight)
        route_rpc = FakeBr(rpc) if index == 0 else rpc
        operator = LiqWsNetOperator(approval, route_rpc, journal,
            Path(approval.document["live_stop_path"]), wall_time_ns=lambda: shared_clock[0],
            clock_offset_reader=lambda: 0.0)
        operator_by_index.append(operator)

    prepared = []
    for index, operator in enumerate(operator_by_index):
        plan_offset=approval=operator.approval.attempt_plan_entry(executors[index])["offset_ms"]
        shared_clock[0]=due-25_000_000_000+plan_offset*1_000_000
        host_due=due+plan_offset*1_000_000
        item = operator.prepare("parallel-event", {"borrower": BORROWER,
            "seized_assets": 1, "min_profit_usdg": 1}, executors[index],
            lambda index=index: signers[index], host_due, chain_tstar_ns=due)
        prepared.append(item)
    rows = [json.loads(line) for line in journal.path.read_text().splitlines()]
    reservations = [row for row in rows if row["phase"] == "RESERVED"]
    assert len(reservations) == 3
    assert [row["route"] for row in reservations] == ["blockrazor", "official_rpc", "official_rpc"]
    assert len({row["executor"] for row in reservations}) == 3
    with pytest.raises(Exception, match="K event attempt limit"):
        journal.reserve(event_id="parallel-event", executor="0x" + "77" * 20,
            nonce=0, gas_limit=100000, gas_price_wei=1000000000,
            max_native_day=10**15, max_usd_day=Decimal("2"),
            native_usd=Decimal("3000"), max_attempts=3, now=datetime.now(timezone.utc))

    shared_clock[0] = due
    skipped = operator_by_index[0].dispatch(prepared[0])
    assert skipped["status"] == "SKIPPED" and skipped["resend"] is False
    # The already prepared second EOA remains dispatchable after the first EOA's SKIP.
    shared_clock[0] = due + 1_000_000_000
    success = operator_by_index[1].dispatch(prepared[1])
    assert success["status"] == "SUCCESS" and success["resend"] is False
    with pytest.raises(Exception, match="pending nonce has not advanced"):
        journal.reserve(event_id="another-event", executor=executors[0], nonce=0,
            gas_limit=100000, gas_price_wei=1000000000, max_native_day=10**15,
            max_usd_day=Decimal("2"), native_usd=Decimal("3000"),
            max_attempts=3, now=datetime.now(timezone.utc))
    rows = [json.loads(line) for line in journal.path.read_text().splitlines()]
    assert sum(row.get("phase") == "SEND_STARTED" and row.get("event_id") == "parallel-event"
               for row in rows) == 2


def test_preflight_pins_chain_runtime_owner_and_each_executor():
    code = "0x6000"
    runtime_hash = hashlib.sha256(bytes.fromhex(code[2:])).hexdigest()
    doc = {"contract_address": CONTRACT, "owner": OWNER,
           "executors": [EOA], "runtime_sha256": "0x" + runtime_hash,
           "limits": {"max_native_wei_per_tx": 1}}
    approval = SimpleNamespace(document=doc)
    class FakeReadOnlyRpc:
        def read(self, method, params):
            if method == "eth_chainId": return "0x1237"
            if method == "eth_blockNumber": return "0x9"
            if method == "eth_getCode": return code
            if method == "eth_getBalance": return "0x100"
            if method == "eth_getTransactionCount": return "0x4"
            if method == "eth_call":
                call_data = params[0]["data"]
                if call_data.startswith("0x8da5cb5b"):
                    return "0x" + OWNER[2:].rjust(64, "0")
                if call_data.startswith("0x") and len(call_data) == 10:
                    return "0x1"
                return "0x1"
            raise AssertionError(method)
    result = verify_preflight(FakeReadOnlyRpc(), approval)
    assert result.block_number == 9
    assert result.runtime_sha256 == runtime_hash
    assert result.executors == (EOA.lower(),)
    assert result.pending_nonces[EOA.lower()] == 4


def test_live_stop_before_and_after_send_is_observed(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    stop_path = Path(approval.document["live_stop_path"])
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    # LIVE_STOP created after preparation prevents the send call.
    pre_rpc = Rpc(_receipt())
    pre_clock = [__import__("time").time_ns()]
    pre_op = LiqWsNetOperator(approval, pre_rpc, OperatorJournal(tmp_path / "pre.jsonl"), stop_path,
        wall_time_ns=lambda: pre_clock[0], clock_offset_reader=lambda: 0.0)
    now_ns = pre_clock[0] + 25_000_000_000
    prepped = pre_op.prepare("pre", {"borrower": BORROWER, "seized_assets": 1,
        "min_profit_usdg": 1}, EOA, lambda: _TEST_SIGNER, now_ns, chain_tstar_ns=now_ns)
    stop_path.write_text("LIVE_STOP")
    with pytest.raises(Exception, match="LIVE_STOP"):
        pre_op.dispatch(prepped)
    assert pre_rpc.sent == 0

    # A stop arriving during a fake send is observed immediately after send; recovery owns outcome.
    post_tmp = tmp_path / "postcase"
    post_tmp.mkdir()
    post_approval = _approval(post_tmp)
    post_stop_path = Path(post_approval.document["live_stop_path"])
    post_rpc = Rpc(_receipt(), stop_path=post_stop_path)
    post_clock = [__import__("time").time_ns()]
    post_op = LiqWsNetOperator(post_approval, post_rpc,
        OperatorJournal(post_tmp / "post.jsonl"), post_stop_path,
        wall_time_ns=lambda: post_clock[0], clock_offset_reader=lambda: 0.0)
    now_ns = post_clock[0] + 25_000_000_000
    prepped = post_op.prepare("post", {"borrower": BORROWER, "seized_assets": 1,
        "min_profit_usdg": 1}, EOA, lambda: _TEST_SIGNER, now_ns, chain_tstar_ns=now_ns)
    post_clock[0] = now_ns
    with pytest.raises(Exception, match="LIVE_STOP"):
        post_op.dispatch(prepped)
    assert post_rpc.sent == 1
    assert [json.loads(line)["phase"] for line in (post_tmp / "post.jsonl").read_text().splitlines()] == ["RESERVED", "SIGNED", "SEND_STARTED", "SUBMITTED"]


def test_authorization_defaults_deny_and_requires_external_binding(tmp_path):
    denied = LiveAuthorization(document={}, sha256="0x" + "00" * 32)
    assert denied.network_send_authorized is False
    with pytest.raises(Exception, match="runtime acknowledgement"):
        LiveAuthorization.from_document({}, runtime_ack="")
    with pytest.raises(Exception, match="trusted external"):
        LiveAuthorization.from_document({}, runtime_ack="AUTHORIZE_LIQ_WSNET_LIVE_SEND")


def test_receipt_requires_canonical_block_and_confirmation_depth(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    journal = OperatorJournal(tmp_path / "journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    due_at = __import__("time").time_ns() + 25_000_000_000
    request = {"borrower": BORROWER, "seized_assets": 1, "min_profit_usdg": 1}
    reorg_rpc = Rpc(_receipt(), canonical_hash="0x" + "99" * 32)
    reorg_clock = [due_at - 25_000_000_000]
    reorg_op = LiqWsNetOperator(approval, reorg_rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda: reorg_clock[0], clock_offset_reader=lambda: 0.0)
    reorg_attempt = reorg_op.prepare("reorg", request, EOA, lambda: _TEST_SIGNER, due_at, chain_tstar_ns=due_at)
    reorg_clock[0] = due_at
    result = reorg_op.dispatch(reorg_attempt)
    assert result["status"] == "UNKNOWN_REORG" and result["resend"] is False
    assert reorg_rpc.sent == 1
    assert json.loads(journal.path.read_text().splitlines()[-1])["phase"] == "UNKNOWN"
    with pytest.raises(Exception, match="in-memory operator-prepared"):
        reorg_op.dispatch(reorg_attempt)
    assert reorg_rpc.sent == 1

    shallow_dir = tmp_path / "shallow"
    shallow_dir.mkdir()
    shallow_approval = _approval(shallow_dir)
    shallow_rpc = Rpc(_receipt(), head="0xa")  # only four confirmations
    shallow_journal = OperatorJournal(shallow_dir / "journal.jsonl")
    shallow_clock = [due_at - 25_000_000_000]
    shallow_op = LiqWsNetOperator(shallow_approval, shallow_rpc, shallow_journal,
        Path(shallow_approval.document["live_stop_path"]), wall_time_ns=lambda: shallow_clock[0],
        clock_offset_reader=lambda: 0.0)
    shallow_attempt = shallow_op.prepare("shallow", request, EOA, lambda: _TEST_SIGNER, due_at, chain_tstar_ns=due_at)
    shallow_clock[0] = due_at
    result = shallow_op.dispatch(shallow_attempt)
    assert result["status"] == "UNKNOWN_CONFIRMATIONS" and result["resend"] is False
    assert json.loads(shallow_journal.path.read_text().splitlines()[-1])["phase"] == "UNKNOWN"


def test_authorization_is_revoked_if_manifest_mutates_after_ack(tmp_path):
    approval = _approval(tmp_path)
    assert approval.network_send_authorized is True
    approval.document["route"] = "blockrazor"
    assert approval.network_send_authorized is False


def test_25_second_presign_window_and_clock_gate():
    from bot.liq_wsnet.operator import plan_presign_window
    now = 1_000_000_000_000
    due = now + 25_000_000_000
    plan = plan_presign_window(due, now, 12.5, 50)
    assert plan["status"] == "SIGN_NOW"
    assert plan["sign_at_ns"] == now
    assert plan["broadcast"] is False and plan["network_access"] is False
    waiting = plan_presign_window(due, now - 5_000_000_000, 0, 50)
    assert waiting["status"] == "WAIT_UNTIL_PRESIGN_WINDOW"
    with pytest.raises(Exception, match="missed the 25-second"):
        plan_presign_window(due, now + 500_000_000, 0, 50)
    with pytest.raises(Exception, match="clock offset"):
        plan_presign_window(due, now, 51, 50)


def test_chain_second_quantization_offset_is_separate_from_uncertainty_gate():
    from bot.liq_wsnet.operator import plan_presign_window
    now = 2_000_000_000_000
    due = now + 25_000_000_000
    # f09 learned chain-vs-host offsets can approach one whole chain-second;
    # uncertainty remains checked independently by the proof reader.
    result = plan_presign_window(due, now, -779.0, 2000)
    assert result["status"] == "SIGN_NOW"
    with pytest.raises(Exception, match="clock offset"):
        plan_presign_window(due, now, -2001.0, 2000)


def test_prepare_rejects_unpinned_profit_executor_and_chain_due_before_signing(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    rpc = Rpc(_receipt())
    journal = OperatorJournal(tmp_path / "plan-binding.jsonl")
    clock = [__import__("time").time_ns()]
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda:clock[0],clock_offset_reader=lambda:0.0)
    due=clock[0]+25_000_000_000
    with pytest.raises(Exception,match="min_profit_usdg"):
        operator.prepare("threshold-mismatch",{"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":0},EOA,lambda:_TEST_SIGNER,due,chain_tstar_ns=due)
    other="0x"+"77"*20
    with pytest.raises(Exception,match="attempt_plan"):
        operator.prepare("unplanned-executor",{"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":1},other,lambda:_TEST_SIGNER,due,chain_tstar_ns=due)
    with pytest.raises(Exception,match="host due time"):
        operator.prepare("due-override",{"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":1},EOA,lambda:_TEST_SIGNER,due,chain_tstar_ns=due-1_000_000_000)
    assert rpc.sent==0 and journal.read_rows()==[]


def test_journal_runner_metadata_uses_shared_snapshot_and_cannot_forge_tx_phase(tmp_path):
    from bot.liq_wsnet.operator import OperatorJournal, OperatorStop
    journal = OperatorJournal((tmp_path / "shared.jsonl").resolve())
    journal.append_runner_record({"phase":"RUNNER_EVENT_SEEN","event_id":"event-1",
                                  "source_cursor":"cursor-1"})
    assert journal.read_rows() == [{"event_id":"event-1","phase":"RUNNER_EVENT_SEEN",
                                    "source_cursor":"cursor-1"}]
    with pytest.raises(OperatorStop, match="only accepts lifecycle"):
        journal.append_runner_record({"phase":"RECEIPT","event_id":"event-1"})


def test_zero_send_schedule_cli_reports_wait_only(monkeypatch, capsys):
    import time
    from bot.liq_wsnet import operator_plan
    now = 1_000_000_000_000
    monkeypatch.setattr(operator_plan.time, "time_ns", lambda: now)
    result = operator_plan.main(["--target-time-ns", str(now + 30_000_000_000),
        "--clock-offset-ms", "0", "--max-clock-offset-ms", "50"])
    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output["status"] == "WAIT_UNTIL_PRESIGN_WINDOW"
    assert output["broadcast"] is False and output["network_access"] is False
    assert output["live_readiness"] == "NOT_READY" and output["operator_started"] is False


def test_external_level1_pin_change_revokes_runtime_authorization(tmp_path):
    approval = _approval(tmp_path)
    assert approval.network_send_authorized is True
    approval._trusted_approval_path.write_text("changed approval record")
    assert approval.network_send_authorized is False
