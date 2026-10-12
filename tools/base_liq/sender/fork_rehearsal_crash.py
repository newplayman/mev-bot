#!/usr/bin/env python3
"""Anvil-only crash-tier rehearsal: accepted liquidation then a measured losing revert."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

from eth_account import Account
from eth_utils import to_checksum_address

from fork_rehearsal import (LIQUIDATOR_ROOT, Sender, base_config,
    compile_artifact, deploy_with_pins, idx128_opportunity, install_local_feed,
    prepare_account, rpc_call, start_anvil, stop_anvil, write_json, write_s0_reference)
from sender import market_id, today_utc
from crash_gate import MorphoCrashGate

HERE = Path(__file__).resolve().parent
REAL_BURST_FIXTURE = HERE / "fixtures" / "base_morpho_liquidations_20261008_burst.jsonl"


def validate_fork_url(value: str) -> None:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("BASE_FORK_URL must use c2's loopback counting proxy")
    if parsed.username or parsed.password:
        raise ValueError("BASE_FORK_URL must not contain credentials")


def recorded_burst_block() -> int:
    rows=[json.loads(line) for line in REAL_BURST_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows)<4 or any(int(row.get("chain_id",0))!=8453 for row in rows):
        raise RuntimeError("real Base burst fixture is incomplete or has wrong chain id")
    return min(int(row["blockNumber"],16) for row in rows)


def recorded_liquidation_opportunity(url: str, fork_block: int) -> dict:
    rows=[json.loads(line) for line in REAL_BURST_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
    event=min(rows,key=lambda row:int(row["blockNumber"],16))
    # Morpho Liquidate indexes caller and borrower in topics 2 and 3; word 2 is seizedAssets.
    borrower=to_checksum_address("0x"+event["topics"][3][-40:])
    data=event["data"].removeprefix("0x")
    words=[int(data[i:i+64],16) for i in range(0,len(data),64) if len(data[i:i+64])==64]
    if len(words)<3 or words[2]<=0:
        raise RuntimeError("recorded Morpho Liquidate fixture lacks seizedAssets")
    opportunity=idx128_opportunity(url,block=fork_block)
    opportunity["borrower"]=borrower
    opportunity["seized_assets"]=words[2]
    opportunity["repay_usd"]=100.0
    opportunity["route_depth_usd"]=300.0
    return opportunity


def lock_with_recorded_burst(config: dict, window_id: str) -> None:
    rows=[json.loads(line) for line in REAL_BURST_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
    events=[{"timestamp":float(row["block_timestamp"]),
             "id":f"{row['transactionHash']}:{int(row['logIndex'],16)}"} for row in rows]
    gate=MorphoCrashGate(Path(config["morpho_crash_state_file"]),Path(config["morpho_crash_events_file"]))
    # The recorded real Base burst is represented as the existing P7 pause latch in this fork-only harness.
    gate.paused=True
    gate.crash_day="2026-10-08"
    gate.reason="recorded Base Morpho burst fixture"
    gate.events.clear()
    gate.events.extend((row["timestamp"],row["id"]) for row in events)
    gate.last_scanned_block=int(rpc_call(config["rpc_endpoints"][0],"eth_blockNumber",[]),16)
    gate._save()
    gate._append_event({"kind":"p7_recorded_fixture_latch","window_id":window_id,
                        "fixture":REAL_BURST_FIXTURE.name,"chain_id":8453})


def _wait_receipt(url: str, tx_hash: str, timeout_s: float=600) -> dict:
    deadline=time.monotonic()+timeout_s
    while time.monotonic()<deadline:
        receipt=rpc_call(url,"eth_getTransactionReceipt",[tx_hash])
        if receipt:return receipt
        time.sleep(0.1)
    raise TimeoutError("Anvil test transaction receipt timed out")


def run_rehearsal(fork_url: str, window_id: str) -> dict:
    validate_fork_url(fork_url)
    if not window_id.strip() or len(window_id)>128:
        raise ValueError("window id is required and must be at most 128 characters")
    event_block=recorded_burst_block()
    fork_block=event_block-1
    tmp_base=Path(os.environ.get("C112_TMPDIR",tempfile.gettempdir()))
    tmp_base.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="c112-crash-tier-",dir=tmp_base) as temp:
        root=Path(temp)
        artifact_path,artifact=compile_artifact(root)
        proc,url,key=start_anvil(fork_url,fork_block)
        try:
            install_local_feed(url)
            account=prepare_account(root,key,url)
            config=base_config(root,url,account,work_name="crash-tier")
            config_path=root/"crash-tier-config.json"
            write_json(config_path,config)
            preflight=deploy_with_pins(config_path,artifact_path,artifact,fork_url,deploy=False)
            deployed=deploy_with_pins(config_path,artifact_path,artifact,fork_url,deploy=True,pins=preflight["pins"])
            config["contract_address"]=deployed["contract"]
            config["gas_limit"]=1_000_000
            write_json(config_path,config)
            lock_with_recorded_burst(config,window_id)

            opportunity=recorded_liquidation_opportunity(url,fork_block)
            opportunity["signal"]["base_fee"]=int(rpc_call(url,"eth_getBlockByNumber",["latest",False])["baseFeePerGas"],16)
            write_s0_reference(root,opportunity)
            sender=Sender(config,live_approval=True,reviewed_after_three=True,
                          crash_tier_ack=window_id,config_path=config_path)
            first_summary=sender.run([opportunity])
            result_rows=[json.loads(line) for line in sender.results_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            success=result_rows[-1]
            if first_summary.get("successes")!=1 or int(success["status"])!=1:
                raise AssertionError("crash-tier fork liquidation did not succeed: "+json.dumps({"summary":first_summary,"status":success.get("status"),"gas_used":success.get("gas_used"),"tx":success.get("tx_hash"),"reason":success.get("reason") or success.get("error")},default=str)[:900])
            active=sender.crash_gate.tier_status()
            if active["crash_tier"]!="active":
                raise AssertionError("crash tier did not remain active after successful receipt")

            # A deliberately invalid call is sent only to local Anvil and must revert.
            # Sender settles its real receipt to exercise the actual loss-to-cooldown path.
            nonce=int(rpc_call(url,"eth_getTransactionCount",[account.address,"pending"]),16)
            block=rpc_call(url,"eth_getBlockByNumber",["latest",False])
            base_fee=int(block["baseFeePerGas"],16)
            tx={"type":2,"chainId":8453,"nonce":nonce,"to":to_checksum_address(deployed["contract"]),
                "value":0,"data":"0xdeadbeef","gas":250_000,
                "maxPriorityFeePerGas":1_000_000_000,"maxFeePerGas":2*base_fee+1_000_000_000}
            signed=account.sign_transaction(tx)
            tx_hash=str(rpc_call(url,"eth_sendRawTransaction",["0x"+signed.raw_transaction.hex()]))
            receipt=_wait_receipt(url,tx_hash)
            if int(receipt["status"],16)!=0:
                raise AssertionError("invalid-call loss fixture unexpectedly succeeded")
            sender._append(sender.attempts_file,{"kind":"attempt","utc_day":today_utc(),"tx_hash":tx_hash,
                "crash_tier_window_id":window_id,"harness":"intentional_local_revert"})
            submission={"tx_hash":tx_hash,"base_fee":base_fee,"estimated_fee_wei":0,"estimated_usd":0.0,
                "market_id":market_id(opportunity),"borrower":opportunity["borrower"],
                "signal_block":fork_block+1,"signal_fb_index":0,"opp_to_send_ms":0.0,
                "loan_token":opportunity["market_params"]["loan_token"].lower(),
                "s0_reference":"fork-harness","s1_loan_token_decimals":6,
                "s1_loan_token_usd":1.0,"crash_tier_window_id":window_id}
            loss=sender.settle_receipt(submission)
            state=sender.crash_gate.tier_status()
            if int(loss["status"])!=0 or state["crash_tier"]!="cooling" or state["cooldown_remaining_s"]<=0:
                raise AssertionError("measured losing receipt did not trigger 30-minute crash-tier cooldown")
            return {"status":"PASS","anvil_only":True,"mainnet_connected":False,
                "fixture":REAL_BURST_FIXTURE.name,"fixture_first_block":hex(recorded_burst_block()),
                "fork_block":fork_block,"window_id":window_id,"deployment":deployed,
                "successful_tx_hash":success["tx_hash"],"successful_status":int(success["status"]),
                "loss_tx_hash":tx_hash,"loss_status":int(loss["status"]),"loss_gas_used":loss["gas_used"],
                "loss_net_pnl_usd":loss["net_pnl_usd"],"cooldown":state,
                "reconcile":"run by sender after cooldown transition","deployment_preflight":preflight}
        finally:
            stop_anvil(proc)


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fork-url",default=os.environ.get("BASE_FORK_URL",""))
    parser.add_argument("--window-id",required=True,help="user-authorized crash window ID")
    args=parser.parse_args()
    if not args.fork_url:
        print(json.dumps({"status":"BLOCKED","reason":"BASE_FORK_URL is unset","mainnet_broadcast":False},sort_keys=True))
        return 2
    try:
        result=run_rehearsal(args.fork_url,args.window_id)
        print(json.dumps(result,sort_keys=True),flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({"status":"BLOCKED","reason":f"{type(exc).__name__}: {exc}",
                          "anvil_only":True,"mainnet_broadcast":False,
                          "anvil_transactions_may_have_occurred":True},sort_keys=True),flush=True)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
