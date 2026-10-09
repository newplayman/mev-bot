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


def _approval(tmp_path):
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
           **evidence, "chain_id": 4663, "route": "official_rpc",
           "contract_address": CONTRACT, "owner": OWNER, "executors": [EOA],
           "artifact_sha256": "0x" + PINNED_ARTIFACT_SHA256,
           "abi_sha256": "0x" + PINNED_ABI_SHA256,
           "runtime_sha256": "0x" + PINNED_RUNTIME_SHA256,
           "live_stop_path": str(tmp_path / "LIVE_STOP"),
           "budget_basis": "USD_REFERENCE", "limits": {
               "gas_limit": 100000, "max_gas_price_wei": 1000000000,
               "max_native_wei_per_tx": 100000000000000,
               "max_native_wei_per_day": 1000000000000000,
               "max_attempts_per_event": 2, "daily_gas_budget_usd": 1.0},
           "eth_usd_quote": {"price": "3000", "timestamp": now.timestamp(),
                             "basis": "USD_REFERENCE", "max_age_s": 60},
           "expires_at": (now + timedelta(hours=1)).isoformat()}
    return LiveAuthorization.from_document(doc)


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
    def __init__(self, receipt, stop_path=None):
        self.receipt = receipt
        self.sent = 0
        self.stop_path = stop_path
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
        raise AssertionError("unexpected fake RPC method")


def test_dispatch_requires_due_and_matches_contract_event_emitter(tmp_path, monkeypatch):
    approval = _approval(tmp_path)
    rpc = Rpc(_receipt())
    journal = OperatorJournal(tmp_path / "journal.jsonl")
    monkeypatch.setattr("bot.liq_wsnet.operator.verify_preflight",
        lambda _rpc, _approval: PreflightSnapshot(1, CONTRACT,
            PINNED_RUNTIME_SHA256, OWNER, (EOA.lower(),), {EOA.lower(): 10**18}, {EOA.lower(): 0}))
    operator = LiqWsNetOperator(approval, rpc, journal, Path(approval.document["live_stop_path"]))
    due_at = __import__("time").time_ns()
    attempt = operator.prepare("evt1", {"borrower": BORROWER, "seized_assets": 1,
                                         "min_profit_usdg": 0}, EOA,
                               lambda: _TEST_SIGNER, due_at_ns=due_at)
    assert operator.dispatch(attempt, now_ns=due_at - 1)["status"] == "WAIT_DUE"
    assert rpc.sent == 0
    result = operator.dispatch(attempt, now_ns=due_at)
    assert rpc.sent == 1
    assert result["status"] == "SUCCESS"
    assert result["actual_gross_profit_usd"] is None
    assert result["verification_scope"].startswith("receipt/log structural")
    with pytest.raises(Exception, match="in-memory operator-prepared"):
        operator.dispatch(attempt, now_ns=due_at + 1)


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
    pre_op = LiqWsNetOperator(approval, pre_rpc, OperatorJournal(tmp_path / "pre.jsonl"), stop_path)
    now_ns = __import__("time").time_ns()
    prepped = pre_op.prepare("pre", {"borrower": BORROWER, "seized_assets": 1,
        "min_profit_usdg": 0}, EOA, lambda: _TEST_SIGNER, now_ns)
    stop_path.write_text("LIVE_STOP")
    with pytest.raises(Exception, match="LIVE_STOP"):
        pre_op.dispatch(prepped, now_ns)
    assert pre_rpc.sent == 0

    # A stop arriving during a fake send is observed immediately after send; recovery owns outcome.
    post_tmp = tmp_path / "postcase"
    post_tmp.mkdir()
    post_approval = _approval(post_tmp)
    post_stop_path = Path(post_approval.document["live_stop_path"])
    post_rpc = Rpc(_receipt(), stop_path=post_stop_path)
    post_op = LiqWsNetOperator(post_approval, post_rpc,
                               OperatorJournal(post_tmp / "post.jsonl"), post_stop_path)
    now_ns = __import__("time").time_ns()
    prepped = post_op.prepare("post", {"borrower": BORROWER, "seized_assets": 1,
        "min_profit_usdg": 0}, EOA, lambda: _TEST_SIGNER, now_ns)
    with pytest.raises(Exception, match="LIVE_STOP"):
        post_op.dispatch(prepped, now_ns)
    assert post_rpc.sent == 1
    assert [json.loads(line)["phase"] for line in (post_tmp / "post.jsonl").read_text().splitlines()] == ["RESERVED", "SIGNED", "SEND_STARTED", "SUBMITTED"]
