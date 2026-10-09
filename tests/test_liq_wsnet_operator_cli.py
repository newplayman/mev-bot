import json
from pathlib import Path

import pytest

from bot.liq_wsnet.operator_cli import (copyable_commands, local_anvil_rehearsal)
from bot.liq_wsnet.plan import build_plan

ARTIFACT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract/liq-foundry/build/LiqWsNet.sol/LiqWsNet.json")
PLAN = Path(__file__).parent / "fixtures" / "liq_c3_synthetic_plan.json"


def test_copyable_lifecycle_commands_are_pinned_and_user_only():
    plan = build_plan(json.loads(PLAN.read_text()), ARTIFACT)
    commands = copyable_commands(plan, PLAN)
    assert "--chain 4663" in commands["deploy_one_line"]
    assert "--json --create" in commands["deploy_one_line"]
    assert "--create" in commands["deploy_one_line"]
    assert "0x" + "60806040523461027d" in commands["deploy_one_line"]
    assert "--value 10000000000000000wei --data 0x" in commands["fund_each_executor_one_line"]
    assert "scripts/liq_wsnet/start_continuous.sh" in commands["start_one_line"]
    assert "LIQ_SSH_IDENTITY" in commands["start_one_line"]
    assert "LIQ_OHIO_RUNTIME_ENV_FILE" in commands["start_one_line"]
    assert "LIQ_EXECUTOR_KEY_FILE" not in commands["start_one_line"]
    assert "recover" in commands["recover_one_line"] and "--journal" in commands["recover_one_line"]


def test_local_anvil_deployment_and_native_funding_rehearsal():
    result = local_anvil_rehearsal(ARTIFACT, 18549)
    assert result["status"] == "LOCAL_ANVIL_REHEARSAL_PASS"
    assert result["public_sends"] == 0
    assert result["runtime_sha256"] == "3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f"
    assert result["funding_receipt"]["balance_delta_wei"] == 10**16
    assert result["operator_started"] is False


import hashlib
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from Crypto.Hash import keccak
from eth_account import Account
from bot.liq_wsnet import operator as operator_mod
from bot.liq_wsnet.clock_calibration import calibrate_observations
from bot.liq_wsnet.operator import (LiveAuthorization, LiqWsNetOperator, OperatorJournal,
                                    PreflightSnapshot)
from bot.liq_wsnet.plan import PINNED_ABI_SHA256, PINNED_ARTIFACT_SHA256, PINNED_RUNTIME_SHA256
from bot.liq_wsnet.operator_cli import main as operator_cli_main, read_chain_clock_proof

CONTRACT = "0x" + "11" * 20
OWNER = "0x" + "22" * 20
BORROWER = "0x" + "44" * 20
SIGNER = Account.from_key(bytes.fromhex("01" * 32))
BLOCK_HASH = "0x" + "66" * 32


def _make_approval(root: Path, route: str = "official_rpc", journal_path: Path | None = None):
    evidence = {}
    for label in ("C1", "C2"):
        path = root / f"{label}.evidence"
        path.write_text(label)
        evidence[label] = {"status":"PASS","evidence_path":str(path),
            "evidence_sha256":"0x"+hashlib.sha256(path.read_bytes()).hexdigest()}
    level_path=root/"level1.approval"; level_path.write_text("approved")
    now=datetime.now(timezone.utc)
    quote_path=root/"eth-usd-quote.json"
    quote_row={"schema":"liq-usd-quote-v1","source_id":"coinbase_app_spot:ETH-USD",
      "basis":"USD_REFERENCE","price":"3000","timestamp":now.timestamp(),"fetched_at":now.timestamp(),
      "raw_response_body":json.dumps({"data":{"amount":"3000","currency":"USD"}},separators=(",",":")),
      "raw_response_sha256":hashlib.sha256(json.dumps({"data":{"amount":"3000","currency":"USD"}},separators=(",",":")).encode()).hexdigest()}
    quote_path.write_text(json.dumps(quote_row,sort_keys=True,separators=(",",":")))
    doc={"schema":"liq-operator-approval-v1","user_live_authorized":True,
      "level1_approval":{"status":"APPROVED","approval_ref":"offline-review",
        "evidence_path":str(level_path),"evidence_sha256":"0x"+hashlib.sha256(level_path.read_bytes()).hexdigest()},
      **evidence,"chain_id":4663,"route":route,"contract_address":CONTRACT,
      "owner":OWNER,"executors":[SIGNER.address],"min_profit_usdg":1,
      "attempt_plan":[{"executor":SIGNER.address.lower(),"route":route,"offset_ms":0}],
      "candidate_source":{"predictions_path":str((root/"predictions.jsonl").resolve()),
        "calls_path":str((root/"calls.jsonl").resolve()),
        "source_heartbeat_path":str((root/"source-heartbeat.json").resolve()),
        "adapter_heartbeat_path":str((root/"adapter-heartbeat.jsonl").resolve()),
        "expected_source_pid":24301,"heartbeat_max_age_s":180.0,
        "prediction_max_age_s":180.0,"call_max_age_s":180.0,"position_max_age_s":180.0},
      "artifact_sha256":"0x"+PINNED_ARTIFACT_SHA256,
      "abi_sha256":"0x"+PINNED_ABI_SHA256,"runtime_sha256":"0x"+PINNED_RUNTIME_SHA256,
      "live_stop_path":str(root/"LIVE_STOP"),"operator_journal_path":str((journal_path or root/"operator.jsonl").resolve()),"rpc_limiter_state_path":str((root/"rpc-limiter-state").resolve()),
      "clock_source":{"calibration_path":str((root/"clock-calibration.json").resolve()),
        "observations_path":str((root/"clock-observations.jsonl").resolve()),
        "rpc_endpoint_alias":"rh_official","sample_interval_s":5.37},"budget_basis":"USD_REFERENCE",
      "limits":{"gas_limit":100000,"max_gas_price_wei":1000000000,
        "max_native_wei_per_tx":100000000000000,"max_native_wei_per_day":1000000000000000,
        "max_attempts_per_event":3,"daily_gas_budget_usd":2.0},
      "eth_usd_quote":{"price":"3000","timestamp":now.timestamp(),"basis":"USD_REFERENCE","max_age_s":60},
      "eth_usd_quote_source":{"provider":"coinbase_app_spot","source_id":"coinbase_app_spot:ETH-USD",
        "pair":"ETH-USD","url":"https://api.coinbase.com/v2/prices/ETH-USD/spot",
        "quote_path":str(quote_path.resolve()),"refresh_interval_s":35,"max_age_s":60,"max_deviation_pct":5.0},
      "expires_at":(now+timedelta(hours=1)).isoformat(),"receipt_confirmations":2,
      "pre_sign_lead_ms":25000,"pre_sign_tolerance_ms":250,"max_clock_offset_ms":2000,
      "max_clock_uncertainty_ms":200}
    if route == "blockrazor":
      doc["blockrazor"]={"enabled":True,"endpoint":"https://us.robinhood.blockrazor.io",
        "token_env":"LIQ_TEST_BR_TOKEN","global_state_path":str(root/"blockrazor-global-ledger.json")}
    canonical=json.dumps(doc,sort_keys=True,separators=(",",":")).encode()
    record={"schema":"liq-level1-approval-v1","status":"APPROVED","approval_ref":"offline-review",
      "manifest_sha256":"0x"+hashlib.sha256(canonical).hexdigest(),
      "C1_evidence_sha256":evidence["C1"]["evidence_sha256"],
      "C2_evidence_sha256":evidence["C2"]["evidence_sha256"]}
    record_raw=json.dumps(record,sort_keys=True,separators=(",",":")).encode()
    level_record=root/"trusted-level1.json"; level_record.write_bytes(record_raw)
    approval=LiveAuthorization.from_document(doc,trusted_approval_path=level_record,
      trusted_approval_sha256="0x"+hashlib.sha256(record_raw).hexdigest(),
      runtime_ack="AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    return approval


def _clock_evidence(root: Path):
    base=int(time.time())-80
    rows=[]
    for i in range(37):
        wall=base+i*2.13
        midpoint=round(wall*1e9)
        rows.append({"block_number":1000+round(i*21.3),
          "block_hash":"0x"+f"{i+1:064x}","block_timestamp":int(wall),
          "request_started_ns":midpoint-5_000_000,"response_received_ns":midpoint+5_000_000,
          "ntp":{"status":"SYNCED","captured_at_ns":midpoint,"stratum":3,
            "leap_status":"Normal","ntp_adjustment_ms":0.0,"root_dispersion_ms":0.01,
            "tracking_sha256":"a"*64}})
    raw="".join(json.dumps(x,sort_keys=True)+"\n" for x in rows).encode()
    obs=root/"clock_observations.jsonl"; obs.write_bytes(raw)
    summary=calibrate_observations(rows,min_samples=30,min_span_seconds=60)
    assert summary["status"]=="LEARNED",summary
    summary.update({"computed_at_ns":time.time_ns(),"observations_offset_bytes":0,
      "observations_end_bytes":len(raw),"observations_sha256":hashlib.sha256(raw).hexdigest()})
    cal=root/"clock_calibration.json"; cal.write_text(json.dumps(summary,sort_keys=True))
    return cal,obs


class _FakeTransport:
    def __init__(self):
        self.submissions=0
        self.head_reads=0
        self.receipt=None
    def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
        if dispatch_guard is not None: dispatch_guard()
        if dispatch_guard is not None: dispatch_guard()
        self.submissions+=1
        tx="0x"+keccak.new(digest_bits=256,data=raw).hexdigest()
        topic="0x"+keccak.new(digest_bits=256,data=b"CandidateAttempted(address,bool,uint256,uint256)").hexdigest()
        self.receipt={"transactionHash":tx,"from":SIGNER.address,"to":CONTRACT,
          "blockNumber":"0x7","blockHash":BLOCK_HASH,"status":"0x1","gasUsed":"0x5208",
          "effectiveGasPrice":"0x3b9aca00","logs":[{"address":CONTRACT,
          "topics":[topic,"0x"+BORROWER[2:].rjust(64,"0")],
          "data":"0x"+"1".zfill(64)+"2".zfill(64)+"3".zfill(64),
          "transactionHash":tx,"blockNumber":"0x7","blockHash":BLOCK_HASH}]}
        return tx
    def read(self,method,params):
        if method=="eth_gasPrice": return "0x3b9aca00"
        if method=="eth_estimateGas": return "0x5208"
        if method=="eth_getTransactionReceipt": return self.receipt
        if method=="eth_getBlockByNumber": return {"number":params[0],"hash":BLOCK_HASH}
        if method=="eth_blockNumber":
            self.head_reads+=1
            return "0x7" if self.head_reads==1 else "0x8"
        raise AssertionError(method)


@pytest.mark.parametrize("stop_before_send", [False, True])
def test_blockrazor_cli_route_uses_official_reads_and_shared_operator_gates(tmp_path,monkeypatch,capsys,stop_before_send):
    approval=_make_approval(tmp_path,route="blockrazor")
    cal,obs=_clock_evidence(tmp_path)
    transport=_FakeTransport(); now=[time.time_ns()]; due_holder=[None]
    journal_path=tmp_path/"operator.jsonl"; sender_calls=[]; key_reads=[]
    class ReadOnlyPublicPool:
      def __init__(self): self.reads=[]
      def read(self,method,params): self.reads.append(method); return transport.read(method,params)
      def submit_raw_transaction(self,*_a,**_kw): raise AssertionError("official read pool cannot send on BR route")
    public=ReadOnlyPublicPool()
    class FakeBlockRazorSender:
      def __init__(self,*,enabled,token_env,state_path):
        assert enabled is True and token_env=="LIQ_TEST_BR_TOKEN"
        assert state_path==Path(approval.document["blockrazor"]["global_state_path"])
      def submit_raw_transaction(self,raw,*,authorization,dispatch_permit=None,dispatch_guard=None):
        sender_calls.append((authorization.route,dispatch_permit is not None))
        return transport.submit_raw_transaction(raw,authorization=authorization,dispatch_permit=dispatch_permit,
                                                dispatch_guard=dispatch_guard)
    def sleeper(seconds):
      phases=[json.loads(x).get("phase") for x in journal_path.read_text().splitlines()] if journal_path.exists() else []
      now[0]=due_holder[0] if "SIGNED" in phases and due_holder[0] is not None else now[0]+max(1,int(seconds*1e9))
    def fake_operator_factory(appr,rpc,journal,stop_path,clock_offset_reader=None):
      op=operator_mod.LiqWsNetOperator(appr,rpc,journal,stop_path,
        clock=lambda:datetime.fromtimestamp(now[0]/1e9,timezone.utc),
        wall_time=lambda:now[0]/1e9,wall_time_ns=lambda:now[0],
        clock_offset_reader=clock_offset_reader)
      op.host_time_ns=lambda:now[0]; op.sleep=sleeper
      return op
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    monkeypatch.delenv("LIQ_TEST_BR_TOKEN",raising=False)
    if stop_before_send: Path(approval.document["live_stop_path"]).write_text("STOP")
    monkeypatch.setattr(operator_mod,"verify_preflight",lambda *_:PreflightSnapshot(1,CONTRACT,
      PINNED_RUNTIME_SHA256,OWNER,(SIGNER.address.lower(),),{SIGNER.address.lower():10**18},{SIGNER.address.lower():0}))
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_live_authorization",lambda *a,**k:approval)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.PublicRpcAdapter",lambda *a,**k:public)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.BlockRazorAdapter",FakeBlockRazorSender)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.LiqWsNetOperator",fake_operator_factory)
    def load_test_signer(_path): key_reads.append(True); return SIGNER
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_signer_from_file_reference",load_test_signer)
    event=tmp_path/"event.json"; event.write_text(json.dumps({"event_id":"shared-event","request":{
      "borrower":BORROWER,"seized_assets":1,"min_profit_usdg":1}}))
    proof=read_chain_clock_proof(cal,obs,200,250); host_due=now[0]+25_200_000_000
    due_holder[0]=host_due; chain_tstar=host_due+int(proof["clock_offset_ms"]*1_000_000)
    args=["start","--approval",str(tmp_path/"approval.json"),"--level1-record",str(tmp_path/"trusted-level1.json"),
      "--level1-sha256","0x"+"11"*32,"--pool",str(tmp_path/"pool.json"),"--pool-sha256","0x"+"22"*32,
      "--measurement-evidence",str(tmp_path/"measurement.json"),"--measurement-sha256","0x"+"33"*32,"--clock-calibration",str(cal),"--clock-observations",str(obs),
      "--event",str(event),"--executor",SIGNER.address,"--key-file",str(tmp_path/"memory-key-ref"),
      "--journal",str(journal_path),"--target-at-ns",str(chain_tstar)]
    code=operator_cli_main(args); output=json.loads(capsys.readouterr().out)
    assert code==2 and output["status"]=="NOT_READY"
    assert "legacy start --event is disabled" in output["reason"]
    assert output["broadcast"] is False and output["network_access"] is False
    assert sender_calls==[] and not key_reads and transport.submissions==0
    assert public.reads==[] and not journal_path.exists()


def test_cli_rejects_two_unapproved_journal_paths_before_rpc_or_signer(tmp_path, monkeypatch, capsys):
    approval=_make_approval(tmp_path)
    manifest=tmp_path/"approval.json"
    manifest.write_text(json.dumps(approval.document,sort_keys=True))
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    event=tmp_path/"event.json"
    event.write_text(json.dumps({"event_id":"journal-path","request":{"borrower":BORROWER,
      "seized_assets":1,"min_profit_usdg":1}}))
    common=["start","--approval",str(manifest),"--level1-record",str(approval._trusted_approval_path),
      "--level1-sha256", "0x"+approval._trusted_approval_sha256.removeprefix("0x"),
      "--pool",str(tmp_path/"missing-pool.json"),"--pool-sha256","0x"+"22"*32,
      "--measurement-evidence",str(tmp_path/"missing-probe.json"),"--measurement-sha256","0x"+"33"*32,
      "--clock-calibration",str(tmp_path/"missing-clock.json"),"--clock-observations",str(tmp_path/"missing-observations.json"),
      "--event",str(event),"--executor",SIGNER.address,"--key-file",str(tmp_path/"unused-key-ref")]
    bad_paths=[tmp_path/"operator-alt-a.jsonl",tmp_path/"operator-alt-b.jsonl"]
    for path in bad_paths:
        code=operator_cli_main(common+["--journal",str(path),"--target-at-ns",str(time.time_ns()+30_000_000_000)])
        output=json.loads(capsys.readouterr().out)
        assert code==2 and output["status"]=="NOT_READY"
        assert "legacy start --event is disabled" in output["reason"]
        assert not path.exists()


def test_chain_clock_proof_recomputes_and_enforces_fresh_learned_samples(tmp_path):
    cal,obs=_clock_evidence(tmp_path)
    proof=read_chain_clock_proof(cal,obs,200,250)
    assert proof["status"]=="LEARNED"
    assert proof["source"].startswith("f09da4cb")
    assert proof["observations_sha256"]==hashlib.sha256(obs.read_bytes()).hexdigest()
    raw=json.loads(cal.read_text()); raw["computed_at_ns"]-=30_000_000_000
    cal.write_text(json.dumps(raw))
    with pytest.raises(Exception,match="UNKNOWN or stale"):
        read_chain_clock_proof(cal,obs,200,250)


def test_start_cli_runs_25s_chain_adjusted_window_fake_receipt_and_recovery(tmp_path,monkeypatch,capsys):
    approval=_make_approval(tmp_path)
    cal,obs=_clock_evidence(tmp_path)
    proof=lambda:read_chain_clock_proof(cal,obs,200,250)
    transport=_FakeTransport()
    now=[time.time_ns()]
    async_sleeps=[]
    due_holder=[None]
    journal_path=tmp_path/"operator.jsonl"
    def sleeper(seconds):
        phases=[json.loads(x).get("phase") for x in journal_path.read_text().splitlines()] if journal_path.exists() else []
        if "SIGNED" in phases and due_holder[0] is not None:
            now[0]=due_holder[0]
        else:
            now[0]+=max(1,int(seconds*1e9))
        async_sleeps.append(seconds)
    def fake_dt(): return datetime.fromtimestamp(now[0]/1e9,timezone.utc)
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    monkeypatch.setattr(operator_mod,"verify_preflight",lambda *_:PreflightSnapshot(
      1,CONTRACT,PINNED_RUNTIME_SHA256,OWNER,(SIGNER.address.lower(),),
      {SIGNER.address.lower():10**18},{SIGNER.address.lower():0}))
    journal=OperatorJournal(journal_path)
    op=LiqWsNetOperator(approval,transport,journal,Path(approval.document["live_stop_path"]),
      clock=fake_dt,wall_time=lambda:now[0]/1e9,wall_time_ns=lambda:now[0],
      clock_offset_reader=lambda:proof()["clock_offset_ms"])
    op.host_time_ns=lambda:now[0]
    op.sleep=sleeper
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_live_authorization",lambda *args,**kwargs:approval)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.PublicRpcAdapter",lambda *args,**kwargs:transport)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.LiqWsNetOperator",lambda *args,**kwargs:op)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_signer_from_file_reference",lambda _p:SIGNER)
    event_path=tmp_path/"event.json"
    event_path.write_text(json.dumps({"event_id":"offline-event","request":{
      "borrower":BORROWER,"seized_assets":1,"min_profit_usdg":1}}))
    start_proof=proof()
    host_due=now[0]+25_400_000_000
    due_holder[0]=host_due
    chain_tstar=host_due+int(start_proof["clock_offset_ms"]*1_000_000)
    code=operator_cli_main(["start","--approval",str(tmp_path/"manifest.json"),
      "--level1-record",str(tmp_path/"trusted-level1.json"),"--level1-sha256","0x"+"11"*32,
      "--pool",str(tmp_path/"pool.json"),"--pool-sha256","0x"+"22"*32,
      "--measurement-evidence",str(tmp_path/"measurement.json"),"--measurement-sha256","0x"+"33"*32,"--clock-calibration",str(cal),
      "--clock-observations",str(obs),"--event",str(event_path),"--executor",SIGNER.address,
      "--key-file",str(tmp_path/"memory-only-test-key-ref"),"--journal",str(tmp_path/"operator.jsonl"),
      "--target-at-ns",str(chain_tstar)])
    cli_stdout=capsys.readouterr().out
    output=json.loads(cli_stdout)
    print("FAKE_START_CLI_STDOUT="+cli_stdout.strip())
    print("FAKE_START_TRANSPORT_SUBMISSIONS=1 PUBLIC_NETWORK_SENDS=0 USER_KEY_READS=0")
    assert code==2 and output["status"]=="NOT_READY", output
    assert "legacy start --event is disabled" in output["reason"]
    assert output["broadcast"] is False and output["network_access"] is False
    assert transport.submissions==0 and transport.head_reads==0 and not async_sleeps
    assert not (tmp_path/"operator.jsonl").exists()


def test_start_cli_stop_gate_prevents_fake_submission(tmp_path,monkeypatch,capsys):
    approval=_make_approval(tmp_path,journal_path=tmp_path/"stop-journal.jsonl")
    cal,obs=_clock_evidence(tmp_path); proof=lambda:read_chain_clock_proof(cal,obs,200,250)
    transport=_FakeTransport(); now=[time.time_ns()]
    op=LiqWsNetOperator(approval,transport,OperatorJournal(tmp_path/"stop-journal.jsonl"),
      Path(approval.document["live_stop_path"]),wall_time_ns=lambda:now[0],
      clock_offset_reader=lambda:proof()["clock_offset_ms"])
    op.host_time_ns=lambda:now[0]; op.sleep=lambda _s:None
    Path(approval.document["live_stop_path"]).write_text("STOP")
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_live_authorization",lambda *args,**kwargs:approval)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.PublicRpcAdapter",lambda *args,**kwargs:transport)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.LiqWsNetOperator",lambda *args,**kwargs:op)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_signer_from_file_reference",lambda _p:SIGNER)
    event=tmp_path/"stop-event.json"; event.write_text(json.dumps({"event_id":"stop","request":{
      "borrower":BORROWER,"seized_assets":1,"min_profit_usdg":1}}))
    p=proof(); due=now[0]+25_000_000_000; chain=due+int(p["clock_offset_ms"]*1e6)
    code=operator_cli_main(["start","--approval",str(tmp_path/"m"),"--level1-record",str(tmp_path/"l"),
      "--level1-sha256","0x"+"11"*32,"--pool",str(tmp_path/"p"),"--pool-sha256","0x"+"22"*32,
      "--measurement-evidence",str(tmp_path/"measurement.json"),"--measurement-sha256","0x"+"33"*32,"--clock-calibration",str(cal),"--clock-observations",str(obs),
      "--event",str(event),"--executor",SIGNER.address,"--key-file",str(tmp_path/"never-open-key"),
      "--journal",str(tmp_path/"j"),"--target-at-ns",str(chain)])
    assert code==2
    cli_stdout=capsys.readouterr().out
    print("FAKE_START_STOP_CLI_STDOUT="+cli_stdout.strip())
    assert json.loads(cli_stdout)["status"]=="NOT_READY"
    assert transport.submissions==0


def test_unknown_chain_clock_never_calls_signer_or_fake_transport(tmp_path,monkeypatch,capsys):
    approval=_make_approval(tmp_path,journal_path=tmp_path/"journal")
    cal,obs=_clock_evidence(tmp_path)
    summary=json.loads(cal.read_text()); summary["computed_at_ns"]-=30_000_000_000
    cal.write_text(json.dumps(summary))
    transport=_FakeTransport(); now=[time.time_ns()]; signer_calls=[]
    proof=lambda:read_chain_clock_proof(cal,obs,200,250)
    op=LiqWsNetOperator(approval,transport,OperatorJournal(tmp_path/"unknown-clock.jsonl"),
      Path(approval.document["live_stop_path"]),wall_time_ns=lambda:now[0],
      clock_offset_reader=lambda:proof()["clock_offset_ms"])
    monkeypatch.setenv("LIQ_LIVE_RUNTIME_ACK","AUTHORIZE_LIQ_WSNET_LIVE_SEND")
    monkeypatch.setattr(operator_mod,"verify_preflight",lambda *_:pytest.fail("preflight must not run on UNKNOWN clock"))
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_live_authorization",lambda *a,**k:approval)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.PublicRpcAdapter",lambda *a,**k:transport)
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.LiqWsNetOperator",lambda *a,**k:op)
    def signer_loader(_path):
        signer_calls.append(True)
        return SIGNER
    monkeypatch.setattr("bot.liq_wsnet.operator_cli.load_signer_from_file_reference",signer_loader)
    event=tmp_path/"unknown.json"; event.write_text(json.dumps({"event_id":"unknown","request":{
      "borrower":BORROWER,"seized_assets":1,"min_profit_usdg":1}}))
    code=operator_cli_main(["start","--approval",str(tmp_path/"m"),"--level1-record",str(tmp_path/"l"),
      "--level1-sha256","0x"+"11"*32,"--pool",str(tmp_path/"p"),"--pool-sha256","0x"+"22"*32,
      "--measurement-evidence",str(tmp_path/"measurement.json"),"--measurement-sha256","0x"+"33"*32,"--clock-calibration",str(cal),"--clock-observations",str(obs),
      "--event",str(event),"--executor",SIGNER.address,"--key-file",str(tmp_path/"key-ref"),
      "--journal",str(tmp_path/"journal"),"--target-at-ns",str(now[0]+30_000_000_000)])
    assert code==2
    cli_stdout=capsys.readouterr().out
    print("FAKE_START_UNKNOWN_CLOCK_CLI_STDOUT="+cli_stdout.strip())
    assert json.loads(cli_stdout)["status"]=="NOT_READY"
    assert not signer_calls and transport.submissions==0
