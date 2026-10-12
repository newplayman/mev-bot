#!/usr/bin/env python3
"""Fail-closed Base deployment helper. Intentionally not run as part of preparation."""
from __future__ import annotations
import argparse, hashlib, json, os, stat, subprocess, sys, urllib.parse, urllib.request
import socket
from pathlib import Path
from eth_account import Account
from eth_abi import encode
from eth_utils import keccak, to_checksum_address
from s1_gates import S1GateError,SerializedEndpointGate,validate_live_config

ROOT=Path(__file__).resolve().parents[1]
B5_COMMIT="1b05eb9256204d30d7f00bc3e775329a80712318"
CONTRACT=ROOT/"contracts/MorphoLiquidator.sol"
UA="c112-s1-deployer/1.0"
GATE=SerializedEndpointGate()

def rpc(url:str,method:str,params:list):
    def once():
        body=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode()
        req=urllib.request.Request(url,body,{"Content-Type":"application/json","User-Agent":UA})
        with urllib.request.urlopen(req,timeout=12) as response: data=json.loads(response.read())
        if "error" in data: raise RuntimeError(f"RPC {method} failed")
        return data["result"]
    max_attempts=1 if method=="eth_sendRawTransaction" else 6
    for attempt in range(max_attempts):
        try:return GATE.call(once)
        except S1GateError:raise
        except Exception:
            if attempt==max_attempts-1:raise

def main()->int:
    ap=argparse.ArgumentParser();ap.add_argument("--config",type=Path,required=True)
    ap.add_argument("--artifact",type=Path,required=True);ap.add_argument("--deploy",action="store_true")
    ap.add_argument("--ack-user-final-contract",action="store_true");args=ap.parse_args()
    cfg=json.loads(args.config.read_text())
    b5=subprocess.run(["git","merge-base","--is-ancestor",B5_COMMIT,"HEAD"],cwd=ROOT,check=False)
    if b5.returncode!=0: raise RuntimeError("current source is not descended from accepted B5 commit")
    expected_source=os.environ.get("C112_S1_B6_SOURCE_SHA256","")
    actual_source=hashlib.sha256(CONTRACT.read_bytes()).hexdigest()
    if len(expected_source)!=64 or actual_source.lower()!=expected_source.lower():
        raise RuntimeError("B6 source hash pin missing or does not match")
    artifact=json.loads(args.artifact.read_text());creation=artifact["bytecode"]["object"].removeprefix("0x")
    code=bytes.fromhex(creation);creation_sha=hashlib.sha256(code).hexdigest()
    expected_bytecode=os.environ.get("C112_S1_B6_CREATION_BYTECODE_SHA256","")
    if len(expected_bytecode)!=64 or creation_sha.lower()!=expected_bytecode.lower():
        raise RuntimeError("compiled creation bytecode hash pin missing or does not match")
    if not args.deploy:
        print(json.dumps({"status":"preflight_only","b5_ancestor":True,"source_sha256":actual_source,
                          "creation_bytecode_sha256":creation_sha,"broadcast":False},sort_keys=True));return 0
    try:validate_live_config(cfg,args.ack_user_final_contract,socket.gethostname())
    except S1GateError as exc:raise RuntimeError(f"deployment gate: {exc}") from exc
    key_path=Path(cfg["key_path"]).expanduser()
    if not key_path.is_file() or stat.S_IMODE(key_path.stat().st_mode)!=0o600: raise RuntimeError("key file must have mode 0600")
    account=Account.from_key(key_path.read_text().strip())
    morpho=to_checksum_address(cfg["morpho_address"])
    init=code+encode(["address","address"],[account.address,morpho])
    url=cfg["rpc_endpoints"][0]
    parsed=urllib.parse.urlparse(url)
    if parsed.scheme!="https" or parsed.hostname not in {x.lower() for x in cfg["live_endpoint_hosts"]}:
        raise RuntimeError("deployment RPC failed HTTPS/host allowlist gate")
    if int(rpc(url,"eth_chainId",[]),16)!=8453: raise RuntimeError("RPC chain id is not Base mainnet")
    nonce=int(rpc(url,"eth_getTransactionCount",[account.address,"pending"]),16)
    block=rpc(url,"eth_getBlockByNumber",["latest",False]);base=int(block["baseFeePerGas"],16)
    tx={"type":2,"chainId":8453,"nonce":nonce,"value":0,"data":"0x"+init.hex(),
        "gas":int(cfg.get("deployment_gas_limit",4_000_000)),"maxPriorityFeePerGas":int(cfg["deployment_priority_fee_wei"]),
        "maxFeePerGas":2*base+int(cfg["deployment_priority_fee_wei"])}
    signed=account.sign_transaction(tx)
    tx_hash=rpc(url,"eth_sendRawTransaction",["0x"+signed.raw_transaction.hex()])
    del signed
    import time
    deadline=time.monotonic()+600;receipt=None
    while time.monotonic()<deadline:
        receipt=rpc(url,"eth_getTransactionReceipt",[tx_hash])
        if receipt:break
        time.sleep(1)
    if not receipt or int(receipt["status"],16)!=1: raise RuntimeError("deployment receipt missing or failed")
    address=to_checksum_address(receipt["contractAddress"])
    owner_raw=rpc(url,"eth_call",[{"to":address,"data":"0x8da5cb5b"},"latest"])
    morpho_raw=rpc(url,"eth_call",[{"to":address,"data":"0x6dc7e1a0"},"latest"])
    if owner_raw[-40:].lower()!=account.address[2:].lower(): raise RuntimeError("deployed owner mismatch")
    if morpho_raw[-40:].lower()!=morpho[2:].lower(): raise RuntimeError("deployed Morpho address mismatch")
    runtime=bytearray.fromhex(rpc(url,"eth_getCode",[address,"latest"])[2:])
    deployed=artifact["deployedBytecode"]["object"].removeprefix("0x")
    expected_runtime_bytes=bytearray.fromhex(deployed)
    # Solidity immutable values (owner, Morpho) differ per deployment; mask them for code identity.
    for refs in artifact["deployedBytecode"].get("immutableReferences",{}).values():
        for ref in refs:
            start=int(ref["start"]);length=int(ref["length"])
            runtime[start:start+length]=b"\0"*length
            expected_runtime_bytes[start:start+length]=b"\0"*length
    runtime_sha=hashlib.sha256(runtime).hexdigest()
    expected_runtime_sha=hashlib.sha256(expected_runtime_bytes).hexdigest()
    expected_runtime=os.environ.get("C112_S1_B6_RUNTIME_BYTECODE_SHA256","")
    if len(expected_runtime)!=64 or expected_runtime_sha.lower()!=expected_runtime.lower() or runtime_sha.lower()!=expected_runtime_sha.lower():
        raise RuntimeError("deployed runtime bytecode hash mismatch")
    print(json.dumps({"status":"deployed_and_verified","tx_hash":tx_hash,"contract":address,
                      "owner":account.address,"morpho":morpho,"creation_bytecode_sha256":creation_sha,
                      "runtime_bytecode_sha256":runtime_sha},sort_keys=True));return 0

if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status":"stopped","reason":f"{type(exc).__name__}: {exc}","broadcast":False},sort_keys=True),file=sys.stderr)
        raise SystemExit(1)
