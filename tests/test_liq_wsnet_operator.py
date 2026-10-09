import hashlib
import json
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


def _approval(tmp_path, route="official_rpc", max_attempts=2, daily_budget=1.0):
    evidence = {}
    for label in ("C1", "C2"):
        path = tmp_path / f"{label}.evidence"
        path.write_text(label + " reviewed evidence")
        evidence[label] = {"status": "PASS", "evidence_path": str(path),
                           "evidence_sha256": "0x" + hashlib.sha256(path.read_bytes()).hexdigest()}
    level1_path = tmp_path / "level1.approval"
    level1_path.write_text("independent Level-1 approval")
    now = datetime.now(timezone.utc)
    doc = {"schema": "liq-operator-approval-v1", "user_live_authorized": True,
           "level1_approval": {"status": "APPROVED", "approval_ref": "review-ticket",
             "evidence_path": str(level1_path),
             "evidence_sha256": "0x" + hashlib.sha256(level1_path.read_bytes()).hexdigest()},
           **evidence, "chain_id": 4663, "route": route,
           "contract_address": CONTRACT, "owner": OWNER, "executors": [EOA],
           "artifact_sha256": "0x" + PINNED_ARTIFACT_SHA256,
           "abi_sha256": "0x" + PINNED_ABI_SHA256,
           "runtime_sha256": "0x" + PINNED_RUNTIME_SHA256,
           "live_stop_path": str(tmp_path / "LIVE_STOP"),
           "budget_basis": "USD_REFERENCE", "limits": {
               "gas_limit": 100000, "max_gas_price_wei": 1000000000,
               "max_native_wei_per_tx": 100000000000000,
               "max_native_wei_per_day": 1000000000000000,
               "max_attempts_per_event": max_attempts, "daily_gas_budget_usd": daily_budget},
           "eth_usd_quote": {"price": "3000", "timestamp": now.timestamp(),
                             "basis": "USD_REFERENCE", "max_age_s": 60},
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
    def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None):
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


def test_blockrazor_route_requires_explicit_approved_token_and_shared_ledger_refs(tmp_path):
    approval=_approval(tmp_path)
    doc=dict(approval.document); doc["route"]="blockrazor"
    with pytest.raises(Exception,match="fixed Ohio endpoint, token env reference, and absolute shared ledger"):
        LiveAuthorization.from_document(doc,
            trusted_approval_path=approval._trusted_approval_path,
            trusted_approval_sha256=approval._trusted_approval_sha256,
            runtime_ack="AUTHORIZE_LIQ_WSNET_LIVE_SEND")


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
                                         "min_profit_usdg": 0}, EOA,
                               lambda: _TEST_SIGNER, due_at_ns=due_at)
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
        "min_profit_usdg":0}, EOA, lambda:_TEST_SIGNER, due)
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
    with pytest.raises(Exception, match="terminally skipped"):
        journal.reserve(event_id="skip-event", executor=EOA.lower(), nonce=1, gas_limit=100000,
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
        "min_profit_usdg":0}, EOA, lambda:_TEST_SIGNER, due)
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
    official=_approval(official_dir,route="official_rpc",max_attempts=3,daily_budget=2.0)
    blockrazor=_approval(br_dir,route="blockrazor",max_attempts=3,daily_budget=2.0)
    shared_path=tmp_path/"shared-route-journal.jsonl"
    journal=OperatorJournal(shared_path)
    transport=Rpc(_receipt())
    def preflight(_rpc,_approval):
        return PreflightSnapshot(1,CONTRACT,PINNED_RUNTIME_SHA256,OWNER,(EOA.lower(),),
            {EOA.lower():10**18},{EOA.lower():transport.sent})
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",preflight)
    class FakeBlockRazorRoute:
        def read(self,method,params): return transport.read(method,params)
        def submit_raw_transaction(self,raw,*,authorization,dispatch_permit=None):
            assert authorization.route=="blockrazor"
            return transport.submit_raw_transaction(raw,authorization=authorization,dispatch_permit=dispatch_permit)
    routes=[(official,transport),(blockrazor,FakeBlockRazorRoute()),(official,transport)]
    for _index,(approval,rpc) in enumerate(routes):
        now=[__import__("time").time_ns()]
        operator=LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
            wall_time_ns=lambda:now[0],clock_offset_reader=lambda:0.0)
        due=now[0]+25_000_000_000
        prepared=operator.prepare("shared-event",{"borrower":BORROWER,"seized_assets":1,
            "min_profit_usdg":0},EOA,lambda:_TEST_SIGNER,due)
        assert prepared.nonce==_index
        now[0]=due
        assert operator.dispatch(prepared)["status"]=="SUCCESS"
    rows=[json.loads(x) for x in shared_path.read_text().splitlines()]
    reserved=[row for row in rows if row["phase"]=="RESERVED"]
    assert [row["nonce"] for row in reserved]==[0,1,2]
    assert all(row["event_id"]=="shared-event" for row in reserved)
    assert [row["route"] for row in reserved]==["official_rpc","blockrazor","official_rpc"]
    assert sum(row["phase"]=="SEND_STARTED" for row in rows)==3
    assert sum(Decimal(row["reserve_usd"]) for row in reserved)==Decimal("0.9")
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
        "min_profit_usdg":0},EOA,lambda:_TEST_SIGNER,due)
    assert br_prepared.nonce==3
    now[0]=due; assert br_operator.dispatch(br_prepared)["status"]=="SUCCESS"
    with pytest.raises(Exception,match="BlockRazor attempt cap is one"):
        journal.reserve(event_id="br-cap-event",executor=EOA.lower(),nonce=4,gas_limit=100000,
            gas_price_wei=1000000000,max_native_day=10**15,max_usd_day=Decimal("2"),
            native_usd=Decimal("3000"),max_attempts=3,now=datetime.now(timezone.utc),route="blockrazor")
    assert transport.sent==4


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
        "min_profit_usdg": 0}, EOA, lambda: _TEST_SIGNER, now_ns)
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
        "min_profit_usdg": 0}, EOA, lambda: _TEST_SIGNER, now_ns)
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
    request = {"borrower": BORROWER, "seized_assets": 1, "min_profit_usdg": 0}
    reorg_rpc = Rpc(_receipt(), canonical_hash="0x" + "99" * 32)
    reorg_clock = [due_at - 25_000_000_000]
    reorg_op = LiqWsNetOperator(approval, reorg_rpc, journal, Path(approval.document["live_stop_path"]),
        wall_time_ns=lambda: reorg_clock[0], clock_offset_reader=lambda: 0.0)
    reorg_attempt = reorg_op.prepare("reorg", request, EOA, lambda: _TEST_SIGNER, due_at)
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
    shallow_attempt = shallow_op.prepare("shallow", request, EOA, lambda: _TEST_SIGNER, due_at)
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
