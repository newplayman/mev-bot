"""User-only lifecycle CLI; live operation is approval-gated and local rehearsal is loopback-only."""
from __future__ import annotations
import argparse, hashlib, json, math, os, re, shlex, socket, subprocess, time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from .operator import (LiqWsNetOperator, OperatorJournal, OperatorStop,
                       load_live_authorization, load_signer_from_file_reference)
from .operator_rpc import BlockRazorAdapter, OperatorRouteRpc, PublicRpcAdapter
from .usd_quote import CoinbaseEthUsdQuoteProvider
from .clock_calibration import read_calibration
from .plan import PINNED_RUNTIME_SHA256, build_plan

ACK_VALUE = "AUTHORIZE_LIQ_WSNET_LIVE_SEND"
HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


def read_chain_clock_proof(calibration_path: Path, observations_path: Path,
                           max_uncertainty_ms: float, tolerance_ms: float) -> dict[str, Any]:
    """Recompute fresh chain-vs-host offset from the reviewed raw observation window."""
    if not 0 < max_uncertainty_ms <= 1000 or not 0 < tolerance_ms <= 1000:
        raise OperatorStop("reviewed chain-clock uncertainty/tolerance bounds are invalid")
    try:
        calibration_raw = calibration_path.read_bytes()
        data = read_calibration(calibration_path, observations_path,
                                max_uncertainty_ms=max_uncertainty_ms, max_age_seconds=20.0)
    except OSError as exc:
        raise OperatorStop("raw chain-clock observations or calibration are unavailable") from exc
    if data.get("status") != "LEARNED":
        raise OperatorStop("chain-vs-host clock calibration is UNKNOWN or stale")
    try:
        offset = float(data["clock_offset_ms"])
        uncertainty = float(data["uncertainty_ms"])
        latest = int(data["latest_valid_observation_ns"])
        computed = int(data["computed_at_ns"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OperatorStop("chain-clock proof fields are incomplete") from exc
    if (not all(map(math.isfinite, (offset, uncertainty))) or uncertainty < 0
            or uncertainty > min(max_uncertainty_ms, tolerance_ms)
            or computed < latest or time.time_ns() - latest > 20_000_000_000):
        raise OperatorStop("chain-clock proof uncertainty/freshness exceeds approved bound")
    return {"status":"LEARNED", "source":"f09da4cb pooled latest-block + chrony observations",
        "clock_offset_ms":offset, "uncertainty_ms":uncertainty,
        "latest_valid_observation_ns":latest, "computed_at_ns":computed,
        "observations_sha256":str(data["observations_sha256"]),
        "calibration_sha256":hashlib.sha256(calibration_raw).hexdigest()}


def copyable_commands(plan: dict[str, Any], plan_path: Path) -> dict[str, str]:
    dep = plan["deployment"]
    initcode = dep.get("unsigned_initcode") or "$LIQ_UNSIGNED_INITCODE_FROM_REVIEWED_PLAN"
    deploy = ('cast send --rpc-url "$LIQ_RPC_URL" --account "$LIQ_DEPLOYER_ACCOUNT" '
      '--password-file "$LIQ_PASSWORD_FILE" --gas-limit "$LIQ_DEPLOY_GAS_LIMIT_MAX" '
      '--gas-price "$LIQ_DEPLOY_MAX_GAS_PRICE_WEI" --chain 4663 --json --create "' + initcode + '"')
    funds = []
    for n, item in enumerate(plan.get("funding_intents", []), 1):
        recipient = item.get("to") or f"$LIQ_EXECUTOR_{n}"
        amount = f'{item["value_wei"]}wei' if item.get("value_wei") is not None else f"$LIQ_EXECUTOR_{n}_FUNDING_WEI"
        funds.append(f'cast send --rpc-url "$LIQ_RPC_URL" --account "$LIQ_FUNDING_ACCOUNT" --password-file "$LIQ_PASSWORD_FILE" {recipient} --value {amount} --data 0x --chain 4663 --json')
    start = ('LIQ_T8_SOURCE_DIR="$LIQ_T8_SOURCE_DIR" LIQ_OHIO_TARGET="$LIQ_OHIO_TARGET" '
      'LIQ_OHIO_APP_DIR="$LIQ_OHIO_APP_DIR" LIQ_OHIO_RUNTIME_ENV_FILE="$LIQ_OHIO_RUNTIME_ENV_FILE" '
      'LIQ_SSH_IDENTITY="$LIQ_SSH_IDENTITY" '
      'LIQ_OHIO_INPUT_DIR="$LIQ_OHIO_INPUT_DIR" LIQ_RUNNER_DURATION_SECONDS="$LIQ_RUNNER_DURATION_SECONDS" '
      'LIQ_MIRROR_DURATION_SECONDS="$LIQ_MIRROR_DURATION_SECONDS" scripts/liq_wsnet/start_continuous.sh')
    recover = ('LIQ_LIVE_RUNTIME_ACK=AUTHORIZE_LIQ_WSNET_LIVE_SEND python -m bot.liq_wsnet.operator_cli recover '
      '--approval "$LIQ_APPROVAL_MANIFEST" --level1-record "$LIQ_LEVEL1_RECORD" --level1-sha256 "$LIQ_LEVEL1_SHA256" '
      '--pool "$LIQ_RPC_POOL" --measurement-evidence "$LIQ_RPC_MEASUREMENT_FILE" --pool-sha256 "$LIQ_RPC_POOL_SHA256" --measurement-sha256 "$LIQ_RPC_MEASUREMENT_SHA256" '
      '--journal "$LIQ_OPERATOR_JOURNAL"')
    return {"deploy_one_line": deploy, "fund_each_executor_one_line": " && ".join(funds),
      "start_one_line": start, "recover_one_line": recover, "plan_file": str(plan_path), "commands_are_user_only": True,
      "producer_chain_one_line": start,
      "warning": "部署/充值命令会在用户执行时广播；启动命令会镜像T8并在Ohio启动只读adapter及continuous runner；仅用户执行，仍需C1/C2与独立一级/用户批准。"}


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
        commands=copyable_commands(plan,Path("synthetic-plan.json"))
        deploy_cmd=commands["deploy_one_line"].replace(
          '--rpc-url "$LIQ_RPC_URL" --account "$LIQ_DEPLOYER_ACCOUNT" --password-file "$LIQ_PASSWORD_FILE"',
          f'--rpc-url {endpoint} --unlocked --from {deployer}').replace(
          '"$LIQ_DEPLOY_GAS_LIMIT_MAX"','6500000').replace(
          '"$LIQ_DEPLOY_MAX_GAS_PRICE_WEI"','1000000000')
        deployed_tx=subprocess.run(shlex.split(deploy_cmd),check=False,text=True,capture_output=True,timeout=20)
        if deployed_tx.returncode: raise RuntimeError("local cast deploy failed: "+deployed_tx.stderr[-500:])
        deploy_json=json.loads(deployed_tx.stdout)
        tx=str(deploy_json.get("transactionHash") or deploy_json.get("transaction_hash") or "")
        if not HASH_RE.fullmatch(tx): raise RuntimeError("cast deployment output lacks transaction hash")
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
        funding_cmd=commands["fund_each_executor_one_line"].replace(
          '--rpc-url "$LIQ_RPC_URL" --account "$LIQ_FUNDING_ACCOUNT" --password-file "$LIQ_PASSWORD_FILE"',
          f'--rpc-url {endpoint} --unlocked --from {deployer}')
        funded_tx=subprocess.run(shlex.split(funding_cmd),check=False,text=True,capture_output=True,timeout=20)
        if funded_tx.returncode: raise RuntimeError("local cast funding failed: "+funded_tx.stderr[-500:])
        funding_json=json.loads(funded_tx.stdout)
        ftx=str(funding_json.get("transactionHash") or funding_json.get("transaction_hash") or "")
        if not HASH_RE.fullmatch(ftx): raise RuntimeError("cast funding output lacks transaction hash")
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
          "cast_deploy_stdout_sha256":hashlib.sha256(deployed_tx.stdout.encode()).hexdigest(),
          "cast_funding_stdout_sha256":hashlib.sha256(funded_tx.stdout.encode()).hexdigest(),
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
    quote_source=approval.document["eth_usd_quote_source"]
    quote_provider=CoinbaseEthUsdQuoteProvider(Path(quote_source["quote_path"]),
      max_age_s=float(quote_source["max_age_s"]),
      refresh_interval_s=float(quote_source["refresh_interval_s"]),
      max_deviation_pct=float(quote_source["max_deviation_pct"]),
      anchor_price=str(approval.document["eth_usd_quote"]["price"]))
    object.__setattr__(approval,"quote_refresher",quote_provider.refresh)
    approved_journal=Path(approval.document["operator_journal_path"]).resolve(strict=False)
    requested_journal=Path(a.journal).resolve(strict=False)
    if requested_journal != approved_journal:
        raise OperatorStop("CLI journal path differs from externally pinned shared operator_journal_path")
    approved_limiter=Path(approval.document["rpc_limiter_state_path"]).resolve(strict=False)
    env_limiter=os.environ.get("LIQ_RPC_LIMITER_STATE_PATH")
    if env_limiter and Path(env_limiter).resolve(strict=False) != approved_limiter:
        raise OperatorStop("LIQ_RPC_LIMITER_STATE_PATH differs from externally pinned shared limiter path")
    read_rpc=PublicRpcAdapter(a.pool,trusted_pool_sha256=a.pool_sha256.removeprefix("0x"),
      trusted_measurement_sha256=a.measurement_sha256.removeprefix("0x"),
      measurement_evidence_path=getattr(a,"measurement_evidence",None),
      trusted_limiter_state_path=approved_limiter)
    if hasattr(a, "clock_calibration") and hasattr(a, "clock_observations"):
      clock_source=approval.document["clock_source"]
      for attr, field in (("clock_calibration", "calibration_path"),
                          ("clock_observations", "observations_path")):
        if Path(getattr(a, attr)).resolve(strict=False) != Path(clock_source[field]):
          raise OperatorStop(f"CLI {attr} differs from externally pinned clock_source path")
      if not any(ep.name == clock_source["rpc_endpoint_alias"]
                 and "eth_getBlockByNumber" in ep.capabilities for ep in read_rpc.endpoints):
        raise OperatorStop("pinned official clock RPC alias is not configured with the required method")
    if approval.route == "blockrazor":
        br=approval.document["blockrazor"]
        send_rpc=BlockRazorAdapter(enabled=True, token_env=br["token_env"],
                                   state_path=Path(br["global_state_path"]))
        rpc=OperatorRouteRpc(read_rpc,send_rpc)
    else:
        rpc=read_rpc
    journal=OperatorJournal(a.journal)
    max_uncertainty=approval.document.get("max_clock_uncertainty_ms")
    if type(max_uncertainty) not in (int,float) or max_uncertainty <= 0 or max_uncertainty > 1000:
        raise OperatorStop("approval manifest must pin max_clock_uncertainty_ms in (0,1000]")
    if not hasattr(a,"clock_calibration") or not hasattr(a,"clock_observations"):
        def missing_clock() -> dict[str,Any]:
            raise OperatorStop("chain-clock calibration and raw observation paths are required")
        proof_reader=missing_clock
    else:
        clock_cache: dict[str,Any] = {"stat":None,"proof":None,"journaled_at":0.0}
        def proof_reader() -> dict[str,Any]:
            try:
                cal_stat=a.clock_calibration.stat()
                obs_stat=a.clock_observations.stat()
                signature=(cal_stat.st_ino,cal_stat.st_size,cal_stat.st_mtime_ns,
                           obs_stat.st_ino,obs_stat.st_size,obs_stat.st_mtime_ns)
            except OSError as exc:
                raise OperatorStop("clock proof files are unavailable") from exc
            proof=clock_cache["proof"] if signature == clock_cache["stat"] else None
            if proof is None:
                proof=read_chain_clock_proof(a.clock_calibration,a.clock_observations,
                    float(max_uncertainty),float(approval.document["pre_sign_tolerance_ms"]))
                clock_cache["stat"],clock_cache["proof"]=signature,proof
            now_ns=time.time_ns()
            latest=int(proof.get("latest_valid_observation_ns",0))
            computed=int(proof.get("computed_at_ns",0))
            if (proof.get("status") != "LEARNED" or latest <= 0 or latest > now_ns
                    or computed <= 0 or computed > now_ns
                    or now_ns-latest > 20_000_000_000 or now_ns-computed > 20_000_000_000):
                raise OperatorStop("cached raw clock proof is no longer fresh/LEARNED")
            monotonic_now=time.monotonic()
            signature_to_record=(proof["observations_sha256"],proof["calibration_sha256"])
            if (clock_cache.get("journal_signature") != signature_to_record
                    or monotonic_now-clock_cache["journaled_at"] >= 1.0):
                journal.append({"phase":"CHAIN_CLOCK_PROOF","source":proof["source"],
                  "clock_offset_ms":proof["clock_offset_ms"],"uncertainty_ms":proof["uncertainty_ms"],
                  "latest_valid_observation_ns":proof["latest_valid_observation_ns"],
                  "computed_at_ns":proof["computed_at_ns"],"observations_sha256":proof["observations_sha256"],
                  "calibration_sha256":proof["calibration_sha256"]})
                clock_cache["journal_signature"],clock_cache["journaled_at"]=signature_to_record,monotonic_now
            return dict(proof)
    op=LiqWsNetOperator(approval,rpc,journal,Path(approval.document["live_stop_path"]),
      clock_offset_reader=lambda:float(proof_reader()["clock_offset_ms"]))
    op.chain_clock_proof_reader=proof_reader
    return op


def run_start_window(op: LiqWsNetOperator, event: dict[str,Any], executor: str,
                     signer_loader: Any, chain_tstar_ns: int,
                     clock_proof_reader: Any, now_ns: Any=time.time_ns,
                     sleep: Any=time.sleep) -> dict[str,Any]:
    """Shared start control flow. Chain T* is translated to host due by subtracting offset."""
    approval=op.approval; stop=Path(approval.document["live_stop_path"])
    lead=int(approval.document["pre_sign_lead_ms"])*1_000_000
    tolerance=int(approval.document["pre_sign_tolerance_ms"])*1_000_000
    if type(chain_tstar_ns) is not int or chain_tstar_ns <= 0:
        raise OperatorStop("chain T* must be a positive Unix nanosecond integer")
    while True:
        proof=clock_proof_reader()
        if proof.get("status")!="LEARNED": raise OperatorStop("chain clock proof is not LEARNED")
        uncertainty=float(proof["uncertainty_ms"])*1_000_000
        if uncertainty > tolerance: raise OperatorStop("chain clock uncertainty exceeds pre-sign tolerance")
        entry=approval.attempt_plan_entry(executor)
        host_due_ns=chain_tstar_ns+int(entry["offset_ms"])*1_000_000-int(float(proof["clock_offset_ms"])*1_000_000)
        op.expected_host_due_ns=host_due_ns
        delta=host_due_ns-now_ns()
        if delta <= 0: raise OperatorStop("translated host due time passed")
        if delta > lead+tolerance:
            if stop.exists(): raise OperatorStop("LIVE_STOP present")
            sleep(min((delta-lead-tolerance)/1e9,0.25)); continue
        if delta < lead-tolerance: raise OperatorStop("missed chain-adjusted 25-second pre-sign window")
        break
    prepared=op.prepare(str(event["event_id"]),event["request"],executor,signer_loader,host_due_ns,
                        chain_tstar_ns=chain_tstar_ns)
    while True:
        if stop.exists(): raise OperatorStop("LIVE_STOP present")
        proof=clock_proof_reader()
        current_due=chain_tstar_ns+int(entry["offset_ms"])*1_000_000-int(float(proof["clock_offset_ms"])*1_000_000)
        bound=min(tolerance,int((float(proof["uncertainty_ms"])+float(uncertainty/1_000_000))*1_000_000))
        if abs(current_due-host_due_ns)>bound:
            raise OperatorStop("chain-clock due-time moved outside combined uncertainty; no dispatch")
        result=op.dispatch(prepared)
        if result["status"]!="WAIT_DUE": break
        sleep(0.01)
    if result["status"] in {"UNKNOWN_PENDING_RECEIPT","UNKNOWN_RECEIPT_SHAPE","UNKNOWN_REORG","UNKNOWN_CHAIN_HEAD","UNKNOWN_CONFIRMATIONS","UNKNOWN_CANONICAL_CHECK"}:
        deadline=time.monotonic()+120
        while time.monotonic()<deadline and not stop.exists():
            recovered=op.recover_pending()
            row=next((r for r in recovered if r.get("tx_hash")==prepared.tx_hash),None)
            if row and row.get("status") not in {"UNKNOWN_PENDING_RECEIPT","UNKNOWN_RECEIPT_SHAPE","UNKNOWN_REORG","UNKNOWN_CHAIN_HEAD","UNKNOWN_CONFIRMATIONS","UNKNOWN_CANONICAL_CHECK"}:
                result.update(row); break
            sleep(1)
        else:
            result["status"]="UNKNOWN_STOPPED" if stop.exists() else "UNKNOWN_RECOVERY_TIMEOUT"
            result["resend"]=False
    return result

def _start(a: argparse.Namespace) -> int:
    """Fail closed: the legacy hand-authored single-event live path is retired."""
    raise OperatorStop(
        "legacy start --event is disabled with zero network I/O; use the pinned continuous runner"
    )


def main(argv: list[str] | None=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("commands"); p.add_argument("--plan",type=Path,required=True); p.add_argument("--artifact",type=Path,required=True)
    p=sub.add_parser("start",help="disabled legacy one-event entrypoint; always zero-I/O")
    for flag in ("approval","level1-record","pool","measurement-evidence","event","key-file","journal","clock-calibration","clock-observations"):
        p.add_argument("--"+flag,type=Path,required=True)
    for flag in ("level1-sha256","pool-sha256","measurement-sha256","executor","target-at-ns"):
        p.add_argument("--"+flag,required=True)
    p._option_string_actions["--target-at-ns"].help="chain T* Unix nanoseconds; translated to host due by subtracting the learned chain-host offset"
    p=sub.add_parser("continuous-start",help="user-only bounded runner; starts the manifest-pinned read-only adapter")
    for flag in ("official-approval","official-level1-record"):
        p.add_argument("--"+flag,type=Path,required=True)
    p.add_argument("--official-level1-sha256",required=True)
    for flag in ("blockrazor-approval","blockrazor-level1-record"):
        p.add_argument("--"+flag,type=Path)
    p.add_argument("--blockrazor-level1-sha256")
    for flag in ("pool","measurement-evidence","clock-calibration","clock-observations","journal","source-dir"):
        p.add_argument("--"+flag,type=Path,required=True)
    for flag in ("pool-sha256","measurement-sha256"):
        p.add_argument("--"+flag,required=True)
    p.add_argument("--signer-ref",action="append",required=True,
                    help="executor address=file-reference; private key bytes are opened only by a due user-runtime sign")
    p.add_argument("--duration-seconds",type=float,default=21600.0)
    p=sub.add_parser("recover",help="read-only receipt reconciliation; never re-signs or resends")
    for flag in ("approval","level1-record","pool","measurement-evidence","journal"):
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
        elif a.command=="continuous-start":
            from .operator_continuous import run_continuous_start
            result=run_continuous_start(a)
            out={"status":result.get("status"),"reason":result.get("reason"),
                 "pending":result.get("pending"),"confirmed_submissions":result.get("confirmed_submissions"),
                 "unknown_send_outcomes":result.get("unknown_send_outcomes"),
                 "skipped_receipts":result.get("skipped_receipts"),"unknown_receipts":result.get("unknown_receipts"),
                 "broadcast_field_is_count_only":True,"adapter":result.get("adapter"),"raw_transaction_logged":False}
        elif a.command=="recover":
            if os.environ.get("LIQ_LIVE_RUNTIME_ACK") != ACK_VALUE: raise OperatorStop("user runtime acknowledgement missing")
            op=_load_operator(a,os.environ["LIQ_LIVE_RUNTIME_ACK"])
            rows=op.recover_pending()
            out={"status":"RECOVERY_READ_ONLY","resend":False,"broadcast":False,"rows":rows}
        else: return _start(a)
    except Exception as exc:
        reason = (str(exc) if isinstance(exc, OperatorStop) else type(exc).__name__) if a.command in {"start", "continuous-start"} else str(exc)
        print(json.dumps({"status":"NOT_READY","reason":reason,"broadcast":False,"network_access":False},sort_keys=True)); return 2
    print(json.dumps(out,sort_keys=True)); return 0

if __name__=="__main__": raise SystemExit(main())
