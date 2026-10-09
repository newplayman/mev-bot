"""User-only lifecycle CLI; live operation is approval-gated and local rehearsal is loopback-only."""
from __future__ import annotations
import argparse, hashlib, json, os, re, socket, subprocess, time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from .operator import (LiqWsNetOperator, OperatorJournal, OperatorStop,
                       load_live_authorization, load_signer_from_file_reference)
from .operator_rpc import PublicRpcAdapter
from .plan import PINNED_RUNTIME_SHA256, build_plan

ACK_ENV = "LIQ_LIVE_RUNTIME_ACK"
ACK_VALUE = "AUTHORIZE_LIQ_WSNET_LIVE_SEND"
HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


def read_chrony_clock_proof(command: str = "chronyc") -> dict[str, Any]:
    """Read and hash raw local chrony tracking; never alter host time."""
    try:
        raw_output = subprocess.run([command, "tracking"], check=True, text=True,
                                capture_output=True, timeout=3).stdout
        out = raw_output.splitlines()
    except Exception as exc:
        raise OperatorStop("read-only chronyc tracking unavailable") from exc
    leap = next((x.split(":", 1)[1].strip() for x in out if x.strip().startswith("Leap status")), "")
    raw = next((x.split(":", 1)[1].strip() for x in out if x.strip().startswith("System time")), "")
    m = re.fullmatch(r"([+-]?[0-9.eE]+)\s+(seconds|milliseconds|microseconds|nanoseconds)\s+(fast|slow) of NTP time", raw)
    if leap != "Normal" or not m:
        raise OperatorStop("chrony raw proof missing or leap status is not Normal")
    scale = {"seconds": 1000, "milliseconds": 1, "microseconds": .001, "nanoseconds": .000001}[m[2]]
    offset = float(m[1]) * scale * (-1 if m[3] == "slow" else 1)
    if not (-1e6 < offset < 1e6):
        raise OperatorStop("chrony clock offset is out of range")
    return {"source":"chronyc tracking", "clock_offset_ms":offset,
            "raw_output_sha256":hashlib.sha256(raw_output.encode()).hexdigest()}


def chrony_clock_offset_ms(command: str = "chronyc") -> float:
    return float(read_chrony_clock_proof(command)["clock_offset_ms"])


def copyable_commands(plan: dict[str, Any], plan_path: Path) -> dict[str, str]:
    dep = plan["deployment"]
    initcode = dep.get("unsigned_initcode") or "$LIQ_UNSIGNED_INITCODE_FROM_REVIEWED_PLAN"
    deploy = ('cast send --rpc-url "$LIQ_RPC_URL" --account "$LIQ_DEPLOYER_ACCOUNT" '
      '--password-file "$LIQ_PASSWORD_FILE" --create "' + initcode +
      '" --gas-limit "$LIQ_DEPLOY_GAS_LIMIT_MAX" --gas-price "$LIQ_DEPLOY_MAX_GAS_PRICE_WEI" --chain 4663 --json')
    funds = []
    for n, item in enumerate(plan.get("funding_intents", []), 1):
        recipient = item.get("to") or f"$LIQ_EXECUTOR_{n}"
        amount = f'{item["value_wei"]}wei' if item.get("value_wei") is not None else f"$LIQ_EXECUTOR_{n}_FUNDING_WEI"
        funds.append(f'cast send --rpc-url "$LIQ_RPC_URL" --account "$LIQ_FUNDING_ACCOUNT" --password-file "$LIQ_PASSWORD_FILE" {recipient} --value {amount} --data 0x --chain 4663 --json')
    start = ('LIQ_LIVE_RUNTIME_ACK=AUTHORIZE_LIQ_WSNET_LIVE_SEND python -m bot.liq_wsnet.operator_cli start '
      '--approval "$LIQ_APPROVAL_MANIFEST" --level1-record "$LIQ_LEVEL1_RECORD" --level1-sha256 "$LIQ_LEVEL1_SHA256" '
      '--pool "$LIQ_RPC_POOL" --pool-sha256 "$LIQ_RPC_POOL_SHA256" --measurement-sha256 "$LIQ_RPC_MEASUREMENT_SHA256" '
      '--event "$LIQ_EVENT_JSON" --executor "$LIQ_EXECUTOR_ADDRESS" --key-file "$LIQ_EXECUTOR_KEY_FILE" '
      '--journal "$LIQ_OPERATOR_JOURNAL" --target-at-ns "$LIQ_TARGET_AT_NS"')
    recover = ('LIQ_LIVE_RUNTIME_ACK=AUTHORIZE_LIQ_WSNET_LIVE_SEND python -m bot.liq_wsnet.operator_cli recover '
      '--approval "$LIQ_APPROVAL_MANIFEST" --level1-record "$LIQ_LEVEL1_RECORD" --level1-sha256 "$LIQ_LEVEL1_SHA256" '
      '--pool "$LIQ_RPC_POOL" --pool-sha256 "$LIQ_RPC_POOL_SHA256" --measurement-sha256 "$LIQ_RPC_MEASUREMENT_SHA256" '
      '--journal "$LIQ_OPERATOR_JOURNAL"')
    return {"deploy_one_line": deploy, "fund_each_executor_one_line": " && ".join(funds),
      "start_one_line": start, "recover_one_line": recover, "plan_file": str(plan_path), "commands_are_user_only": True,
      "warning": "部署/充值命令会在用户执行时广播；需先完成C1/C2与独立一级/用户批准。"}


def _rpc(url: str, method: str, params: list[Any]) -> Any:
    req = Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(),
      headers={"Content-Type":"application/json"}, method="POST")
    with urlopen(req, timeout=2) as resp: body = json.loads(resp.read())
    if body.get("id") != 1 or body.get("error") or "result" not in body: raise RuntimeError("local JSON-RPC failed")
    return body["result"]


def local_anvil_rehearsal(artifact: Path, port: int = 18545) -> dict[str, Any]:
    """Deploy and fund via unlocked ephemeral accounts on a fresh localhost Anvil."""
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0: raise RuntimeError("local Anvil port occupied")
    child = subprocess.Popen(["anvil","--silent","--host","127.0.0.1","--port",str(port),"--chain-id","4663"],
      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    endpoint = f"http://127.0.0.1:{port}"
    try:
        accounts = None
        for _ in range(200):
            if child.poll() is not None: raise RuntimeError("Anvil exited before readiness")
            try: accounts = _rpc(endpoint,"eth_accounts",[]); break
            except Exception: time.sleep(.05)
        if not accounts or len(accounts)<3: raise RuntimeError("Anvil accounts unavailable")
        deployer, owner, executor = [str(a).lower() for a in accounts[:3]]
        cfg = {"chain_id":4663,"owner":owner,"executors":[executor],
          "deployment":{"deployer":deployer,"contract_address":"0x"+"00"*20},
          "abi_sha256":"a784f6fcda63a1001253313440f2e3a38c3a37d7d7dcb97feffa99f01b54b726",
          "runtime_sha256":PINNED_RUNTIME_SHA256,"gas_limit_max":1200000,"max_gas_price_wei":1000000000,
          "max_event_attempts":1,"daily_gas_budget_usd":2.0,"budget_basis":"MODEL_USDG_USD_1",
          "nonce_policy":"fetch_pending_per_eoa_at_runtime","live_stop":"./LIVE_STOP",
          "artifact_sha256":"a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa",
          "deployment_gas_limit_max":6500000,"deployment_max_gas_price_wei":1000000000,
          "executor_funding":[{"recipient":executor,"amount_wei":10**16}],"funding_sender":deployer}
        plan=build_plan(cfg,artifact)
        tx=_rpc(endpoint,"eth_sendTransaction",[{"from":deployer,"data":plan["deployment"]["unsigned_initcode"],
          "gas":hex(6500000),"gasPrice":hex(1000000000),"value":"0x0"}])
        receipt=None
        for _ in range(100):
            receipt=_rpc(endpoint,"eth_getTransactionReceipt",[tx])
            if receipt: break
            time.sleep(.05)
        if not receipt or int(receipt["status"],16)!=1 or not receipt.get("contractAddress"): raise RuntimeError("local deployment failed")
        contract=receipt["contractAddress"].lower()
        code=_rpc(endpoint,"eth_getCode",[contract,"latest"])
        runtime=hashlib.sha256(bytes.fromhex(code[2:])).hexdigest()
        if runtime!=PINNED_RUNTIME_SHA256: raise RuntimeError("deployed runtime pin mismatch")
        def call(selector, arg=""): return _rpc(endpoint,"eth_call",[{"to":contract,"data":"0x"+selector+arg},"latest"])
        owner_read=call("8da5cb5b")[-40:].lower()
        count=int(call("8ec1f4ca"),16)
        enabled=int(call("9ac2a011",executor[2:].rjust(64,"0")),16)
        if (owner_read,count,enabled)!=(owner[2:],1,1): raise RuntimeError("constructor readback failed")
        before=int(_rpc(endpoint,"eth_getBalance",[executor,"latest"]),16)
        funding=plan["funding_intents"][0]
        ftx=_rpc(endpoint,"eth_sendTransaction",[{"from":deployer,"to":executor,"value":hex(funding["value_wei"]),
          "data":"0x","gas":"0x5208","gasPrice":hex(1000000000)}])
        fr=None
        for _ in range(100):
            fr=_rpc(endpoint,"eth_getTransactionReceipt",[ftx])
            if fr: break
            time.sleep(.05)
        after=int(_rpc(endpoint,"eth_getBalance",[executor,"latest"]),16)
        if not fr or int(fr["status"],16)!=1 or after<=before: raise RuntimeError("native ETH funding failed")
        return {"status":"LOCAL_ANVIL_REHEARSAL_PASS","scope":"127.0.0.1 temporary Anvil only","chain_id":4663,
          "public_sends":0,"contract":contract,"owner_verified":owner,"executor_verified":executor,
          "runtime_sha256":runtime,"deployment_receipt":{"tx_hash":tx,"status":receipt["status"],"gas_used":receipt["gasUsed"]},
          "funding_receipt":{"tx_hash":ftx,"status":fr["status"],"value_wei":funding["value_wei"],"balance_delta_wei":after-before},
          "operator_started":False,"USDG_funding_required":0}
    finally:
        child.terminate()
        try: child.wait(timeout=3)
        except subprocess.TimeoutExpired: child.kill(); child.wait(timeout=3)


def _load_operator(a: argparse.Namespace, runtime_ack: str | None = None) -> LiqWsNetOperator:
    for value in (a.level1_sha256,a.pool_sha256,a.measurement_sha256):
        if not HASH_RE.fullmatch(value): raise OperatorStop("external approval/pool evidence SHA pin required")
    approval=load_live_authorization(a.approval,trusted_approval_path=a.level1_record,
      trusted_approval_sha256=a.level1_sha256,runtime_ack=runtime_ack)
    rpc=PublicRpcAdapter(a.pool,trusted_pool_sha256=a.pool_sha256.removeprefix("0x"),
      trusted_measurement_sha256=a.measurement_sha256.removeprefix("0x"))
    journal=OperatorJournal(a.journal)
    def read_clock() -> float:
        proof=read_chrony_clock_proof()
        journal.append({"phase":"CLOCK_PROOF","source":proof["source"],
          "clock_offset_ms":proof["clock_offset_ms"],"raw_output_sha256":proof["raw_output_sha256"]})
        return float(proof["clock_offset_ms"])
    return LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
      clock_offset_reader=read_clock)


def _start(a: argparse.Namespace) -> int:
    if os.environ.get("LIQ_LIVE_RUNTIME_ACK") != ACK_VALUE: raise OperatorStop("user runtime acknowledgement missing")
    op=_load_operator(a,os.environ["LIQ_LIVE_RUNTIME_ACK"])
    approval=op.approval
    event=json.loads(a.event.read_text(encoding="utf-8"))
    if not isinstance(event.get("request"),dict) or not event.get("event_id"): raise OperatorStop("event JSON requires event_id and request")
    target=int(a.target_at_ns); lead=int(approval.document["pre_sign_lead_ms"])*1_000_000
    while True:
        now=time.time_ns()
        if now>=target: raise OperatorStop("target passed before pre-sign")
        wait=target-lead-now
        if wait<=250_000_000: break
        if Path(approval.document["live_stop_path"]).exists(): raise OperatorStop("LIVE_STOP present")
        time.sleep(min(wait/1e9,.25))
    prepared=op.prepare(str(event["event_id"]),event["request"],a.executor,
      lambda:load_signer_from_file_reference(a.key_file),target)
    while True:
        if Path(approval.document["live_stop_path"]).exists(): raise OperatorStop("LIVE_STOP present")
        result=op.dispatch(prepared)
        if result["status"]!="WAIT_DUE":
            if result["status"] in {"UNKNOWN_PENDING_RECEIPT","UNKNOWN_RECEIPT_SHAPE","UNKNOWN_REORG","UNKNOWN_CHAIN_HEAD","UNKNOWN_CONFIRMATIONS","UNKNOWN_CANONICAL_CHECK"}:
                deadline=time.monotonic()+120
                while time.monotonic()<deadline and not Path(approval.document["live_stop_path"]).exists():
                    recovered=op.recover_pending()
                    row=next((r for r in recovered if r.get("tx_hash")==prepared.tx_hash),None)
                    if row and row.get("status") not in {"UNKNOWN_PENDING_RECEIPT","UNKNOWN_RECEIPT_SHAPE","UNKNOWN_REORG","UNKNOWN_CHAIN_HEAD","UNKNOWN_CONFIRMATIONS","UNKNOWN_CANONICAL_CHECK"}:
                        result.update(row); break
                    time.sleep(1)
                else:
                    result["status"]="UNKNOWN_STOPPED" if Path(approval.document["live_stop_path"]).exists() else "UNKNOWN_RECOVERY_TIMEOUT"
                    result["resend"]=False
            print(json.dumps({"status":result["status"],"broadcast":result.get("broadcast",True),
              "tx_hash":result.get("tx_hash"),"confirmations":result.get("observed_confirmations"),
              "journal":str(a.journal),"raw_transaction_logged":False,"actual_usd_profit":"UNKNOWN",
              "blockrazor":"DISABLED_UNKNOWN"},sort_keys=True))
            return 0 if result.get("status") in {"SUCCESS","FAIL","UNKNOWN_PENDING_RECEIPT","UNKNOWN_REORG","UNKNOWN_CONFIRMATIONS"} else 2
        time.sleep(.01)


def main(argv: list[str] | None=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("commands"); p.add_argument("--plan",type=Path,required=True); p.add_argument("--artifact",type=Path,required=True)
    p=sub.add_parser("start")
    for flag in ("approval","level1-record","pool","event","key-file","journal"):
        p.add_argument("--"+flag,type=Path,required=True)
    for flag in ("level1-sha256","pool-sha256","measurement-sha256","executor","target-at-ns"):
        p.add_argument("--"+flag,required=True)
    p=sub.add_parser("recover",help="read-only receipt reconciliation; never re-signs or resends")
    for flag in ("approval","level1-record","pool","journal"):
        p.add_argument("--"+flag,type=Path,required=True)
    for flag in ("level1-sha256","pool-sha256","measurement-sha256"):
        p.add_argument("--"+flag,required=True)
    p=sub.add_parser("rehearse-anvil"); p.add_argument("--artifact",type=Path,required=True); p.add_argument("--port",type=int,default=18545)
    a=parser.parse_args(argv)
    try:
        if a.command=="commands":
            plan=build_plan(json.loads(a.plan.read_text()),a.artifact)
            out={"status":plan["status"],"commands":copyable_commands(plan,a.plan),"broadcast":False,
              "network_access":False,"live_readiness":plan["live_readiness"]}
        elif a.command=="rehearse-anvil": out=local_anvil_rehearsal(a.artifact,a.port)
        elif a.command=="recover":
            if os.environ.get("LIQ_LIVE_RUNTIME_ACK") != ACK_VALUE: raise OperatorStop("user runtime acknowledgement missing")
            op=_load_operator(a,os.environ["LIQ_LIVE_RUNTIME_ACK"])
            rows=op.recover_pending()
            out={"status":"RECOVERY_READ_ONLY","resend":False,"broadcast":False,"rows":rows}
        else: return _start(a)
    except Exception as exc:
        reason = type(exc).__name__ if a.command == "start" else str(exc)
        print(json.dumps({"status":"NOT_READY","reason":reason,"broadcast":False,"network_access":False},sort_keys=True)); return 2
    print(json.dumps(out,sort_keys=True)); return 0

if __name__=="__main__": raise SystemExit(main())
