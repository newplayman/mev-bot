#!/usr/bin/env python3
"""Minimal Anvil-only S1-P7-v2 rehearsal for truncated liquidation and minProfit rollback."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from eth_utils import keccak, to_checksum_address

from crash_gate import MorphoCrashGate
from fork_rehearsal import (FORK_BLOCK, LIQUIDATOR_ROOT, Sender, base_config,
    compile_artifact, deploy_with_pins, idx128_opportunity, prepare_account,
    rpc_call, start_anvil, stop_anvil, token_balance, write_json, write_s0_reference)
from sender import calldata_for
from s1_gates import truncate_crash_tier_opportunity

HERE=Path(__file__).resolve().parent
REAL_BURST_FIXTURE=HERE/"fixtures"/"base_morpho_liquidations_20261008_burst.jsonl"
CRASH_WINDOW="p7-v2-fork-rehearsal"
LIQUIDATED_TOPIC="0x"+keccak(text="Liquidated(bytes32,address,uint256,uint256,uint256,uint256)").hex()
INSUFFICIENT_PROFIT_SELECTOR=keccak(text="InsufficientProfit()")[:4].hex()


class AnvilFixturePriceSender(Sender):
    """Use the explicit local test price for gas accounting; never alters market oracle state."""
    def read_verified_eth_usd(self,endpoint:str)->float:
        del endpoint
        return float(self.config["eth_usd"])


def validate_fork_url(value:str)->None:
    parsed=urllib.parse.urlparse(value)
    if parsed.scheme!="http" or parsed.hostname not in {"127.0.0.1","localhost","::1"}:
        raise ValueError("BASE_FORK_URL must use c2's loopback counting proxy")
    if parsed.username or parsed.password:
        raise ValueError("BASE_FORK_URL must not contain credentials")


def _seed_crash_pause(config:dict,url:str)->None:
    rows=[json.loads(line) for line in REAL_BURST_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows)<4 or any(int(row.get("chain_id",0))!=8453 for row in rows):
        raise RuntimeError("real Base Morpho burst fixture is invalid")
    gate=MorphoCrashGate(Path(config["morpho_crash_state_file"]),
        Path(config["morpho_crash_events_file"]),notifier=lambda _:None)
    gate.paused=True;gate.crash_day="2026-10-08";gate.reason="recorded Base Morpho burst fixture"
    gate.events.clear()
    gate.events.extend((float(row["block_timestamp"]),
        f"{row['transactionHash']}:{int(row['logIndex'],16)}") for row in rows)
    gate.last_scanned_block=int(rpc_call(url,"eth_blockNumber",[]),16)
    gate._save()
    gate._append_event({"kind":"p7_recorded_fixture_latch","fixture":REAL_BURST_FIXTURE.name,
        "chain_id":8453,"window_id":CRASH_WINDOW})


def _wait_receipt(url:str,tx_hash:str,timeout_s:float=600)->dict:
    deadline=time.monotonic()+timeout_s
    while time.monotonic()<deadline:
        receipt=rpc_call(url,"eth_getTransactionReceipt",[tx_hash])
        if receipt:return receipt
        time.sleep(.1)
    raise TimeoutError("Anvil test receipt timed out")


def _deploy_on_fork(fork_url:str,root:Path,artifact_path:Path,artifact:dict,case_name:str):
    proc,url,key=start_anvil(fork_url,FORK_BLOCK)
    try:
        account=prepare_account(root,key,url)
        config=base_config(root,url,account,work_name=case_name)
        config_path=root/f"{case_name}-config.json"
        write_json(config_path,config)
        preflight=deploy_with_pins(config_path,artifact_path,artifact,fork_url,deploy=False)
        deployed=deploy_with_pins(config_path,artifact_path,artifact,fork_url,deploy=True,pins=preflight["pins"])
        config["contract_address"]=deployed["contract"]
        write_json(config_path,config)
        return proc,url,account,config,config_path,preflight,deployed
    except Exception:
        stop_anvil(proc)
        raise


def _liquidated_values(receipt:dict,contract:str)->tuple[int,int,int]:
    for log in receipt.get("logs",[]):
        if log.get("address","").lower()!=contract.lower() or not log.get("topics") or log["topics"][0].lower()!=LIQUIDATED_TOPIC.lower():
            continue
        data=bytes.fromhex(log["data"].removeprefix("0x"))
        return tuple(int.from_bytes(data[i:i+32],"big") for i in (0,32,64))
    raise AssertionError("successful receipt omitted MorphoLiquidator.Liquidated event")


def _run_truncated_success(fork_url:str,root:Path,artifact_path:Path,artifact:dict)->dict:
    proc,url,account,config,config_path,preflight,deployed=_deploy_on_fork(
        fork_url,root,artifact_path,artifact,"p7-v2-truncated")
    try:
        oracle=idx128_opportunity(url)["market_params"]["oracle"]
        oracle_code_before=rpc_call(url,"eth_getCode",[oracle,"latest"])
        opportunity=idx128_opportunity(url)
        opportunity.update({"repay_usd":54_330.622661,"route_depth_usd":30_000.0})
        expected=truncate_crash_tier_opportunity(opportunity)
        write_s0_reference(root,opportunity)
        _seed_crash_pause(config,url)
        with patch("sender.t2_notify_cgen",lambda _:None):
            runner=AnvilFixturePriceSender(config,live_approval=True,reviewed_after_three=True,
                crash_tier_ack=CRASH_WINDOW,config_path=config_path)
            summary=runner.run([opportunity])
        rows=[json.loads(line) for line in runner.results_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        result=rows[-1]
        receipt=result["receipt"]
        if summary.get("successes")!=1 or int(result["status"])!=1:
            raise AssertionError("truncated idx128 liquidation failed: "+json.dumps({
                "summary":summary,"status":result.get("status"),"reason":result.get("error")})[:700])
        seized,repaid,profit=_liquidated_values(receipt,deployed["contract"])
        if seized!=expected["seized_assets"] or not 0<seized<int(opportunity["seized_assets"]):
            raise AssertionError(f"seized amount was not truncated: expected={expected['seized_assets']} got={seized}")
        if repaid<=0 or profit<=0 or token_balance(url,opportunity["market_params"]["loan_token"],
                deployed["contract"])<profit:
            raise AssertionError("truncated liquidation did not repay and leave realized profit")
        oracle_code_after=rpc_call(url,"eth_getCode",[oracle,"latest"])
        if oracle_code_after!=oracle_code_before:
            raise AssertionError("market oracle code changed during truncated liquidation rehearsal")
        return {"status":"PASS","receipt_status":1,"contract":deployed["contract"],
            "repay_usd_after_truncation":expected["repay_usd"],
            "repay_factor":expected["crash_tier_repay_factor"],
            "seized_assets_requested":seized,"repaid_assets":repaid,"profit_assets":profit,
            "profit_balance":token_balance(url,opportunity["market_params"]["loan_token"],deployed["contract"]),
            "oracle_code_unchanged":True,"deployment_preflight":preflight}
    finally:
        stop_anvil(proc)


def _run_min_profit_rollback(fork_url:str,root:Path,artifact_path:Path,artifact:dict)->dict:
    proc,url,account,config,config_path,preflight,deployed=_deploy_on_fork(
        fork_url,root,artifact_path,artifact,"p7-v2-min-profit-rollback")
    try:
        opportunity=idx128_opportunity(url)
        oracle=opportunity["market_params"]["oracle"]
        oracle_code_before=rpc_call(url,"eth_getCode",[oracle,"latest"])
        loan=opportunity["market_params"]["loan_token"]
        collateral=opportunity["market_params"]["collateral_token"]
        balances_before={"contract_loan":token_balance(url,loan,deployed["contract"]),
            "contract_collateral":token_balance(url,collateral,deployed["contract"])}
        block=rpc_call(url,"eth_getBlockByNumber",["latest",False])
        base_fee=int(block["baseFeePerGas"],16)
        tx={"type":2,"chainId":8453,"nonce":int(rpc_call(url,"eth_getTransactionCount",[account.address,"pending"]),16),
            "to":to_checksum_address(deployed["contract"]),"value":0,
            "data":"0x"+calldata_for(opportunity,10**30).hex(),"gas":1_000_000,
            "maxPriorityFeePerGas":1_000_000_000,"maxFeePerGas":2*base_fee+1_000_000_000}
        signed=account.sign_transaction(tx)
        tx_hash=str(rpc_call(url,"eth_sendRawTransaction",["0x"+signed.raw_transaction.hex()]))
        receipt=_wait_receipt(url,tx_hash)
        if int(receipt["status"],16)!=0:
            raise AssertionError("impossibly high minProfit unexpectedly succeeded")
        trace=rpc_call(url,"debug_traceTransaction",[tx_hash,{}])
        revert_data=str(trace.get("returnValue","")).lower().removeprefix("0x")
        if not trace.get("failed",False) or not revert_data.startswith(INSUFFICIENT_PROFIT_SELECTOR):
            raise AssertionError("fork revert was not MorphoLiquidator.InsufficientProfit")
        balances_after={"contract_loan":token_balance(url,loan,deployed["contract"]),
            "contract_collateral":token_balance(url,collateral,deployed["contract"])}
        if balances_after!=balances_before:
            raise AssertionError("minProfit revert changed liquidator token balances")
        if rpc_call(url,"eth_getCode",[oracle,"latest"])!=oracle_code_before:
            raise AssertionError("market oracle code changed during minProfit rollback rehearsal")
        return {"status":"PASS","receipt_status":0,"revert":"InsufficientProfit",
            "tx_hash":tx_hash,"min_profit_raw":str(10**30),"token_balances_unchanged":True,
            "oracle_code_unchanged":True,"deployment_preflight":preflight}
    finally:
        stop_anvil(proc)


def run_rehearsal(fork_url:str)->dict:
    validate_fork_url(fork_url)
    tmp_base=Path(os.environ.get("C112_TMPDIR",tempfile.gettempdir()))
    tmp_base.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="c112-p7-v2-",dir=tmp_base) as temp:
        root=Path(temp)
        artifact_path,artifact=compile_artifact(root)
        truncated=_run_truncated_success(fork_url,root,artifact_path,artifact)
        rollback=_run_min_profit_rollback(fork_url,root,artifact_path,artifact)
        return {"status":"PASS","anvil_only":True,"mainnet_broadcast":False,
            "fork_block":FORK_BLOCK,"oracle_rewrite":False,
            "truncated_liquidation":truncated,"min_profit_rollback":rollback}


def main()->int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fork-url",default=os.environ.get("BASE_FORK_URL",""))
    args=parser.parse_args()
    if not args.fork_url:
        print(json.dumps({"status":"BLOCKED","reason":"BASE_FORK_URL is unset",
            "mainnet_broadcast":False},sort_keys=True))
        return 2
    try:
        result=run_rehearsal(args.fork_url)
        print(json.dumps(result,sort_keys=True),flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({"status":"BLOCKED","reason":f"{type(exc).__name__}: {exc}",
            "anvil_only":True,"mainnet_broadcast":False},sort_keys=True),flush=True)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
