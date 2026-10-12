#!/usr/bin/env python3
"""Fail-closed Base deployment helper. Intentionally not run as part of preparation."""
from __future__ import annotations
import argparse, hashlib, json, os, stat, subprocess, sys, urllib.parse, urllib.request, ipaddress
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
OWNER_SELECTOR="0x8da5cb5b"  # owner()
MORPHO_SELECTOR="0x"+keccak(text="morpho()")[:4].hex()

def rpc(url:str,method:str,params:list,timeout:float=12):
    def once():
        body=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode()
        req=urllib.request.Request(url,body,{"Content-Type":"application/json","User-Agent":UA})
        with urllib.request.urlopen(req,timeout=timeout) as response: data=json.loads(response.read())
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
    ap.add_argument("--anvil-rehearsal",action="store_true",help="permit deployment only to a loopback Anvil Base fork")
    ap.add_argument("--ack-user-final-contract",action="store_true");args=ap.parse_args()
    cfg=json.loads(args.config.read_text())
    b5=subprocess.run(["git","merge-base","--is-ancestor",B5_COMMIT,"HEAD"],cwd=ROOT,check=False)
    if b5.returncode!=0: raise RuntimeError("current source is not descended from accepted B5 commit")
    actual_source=hashlib.sha256(CONTRACT.read_bytes()).hexdigest()
    artifact=json.loads(args.artifact.read_text());creation=artifact["bytecode"]["object"].removeprefix("0x")
    code=bytes.fromhex(creation);creation_sha=hashlib.sha256(code).hexdigest()
    deployed=artifact["deployedBytecode"]["object"].removeprefix("0x")
    expected_runtime_bytes=bytearray.fromhex(deployed)
    for refs in artifact["deployedBytecode"].get("immutableReferences",{}).values():
        for ref in refs:
            start=int(ref["start"]);length=int(ref["length"])
            expected_runtime_bytes[start:start+length]=b"\0"*length
    expected_runtime_sha=hashlib.sha256(expected_runtime_bytes).hexdigest()
    expected_source=os.environ.get("C112_S1_B6_SOURCE_SHA256","")
    expected_bytecode=os.environ.get("C112_S1_B6_CREATION_BYTECODE_SHA256","")
    expected_runtime=os.environ.get("C112_S1_B6_RUNTIME_BYTECODE_SHA256","")
    if not args.deploy:
        pins={"C112_S1_B6_SOURCE_SHA256":actual_source,
              "C112_S1_B6_CREATION_BYTECODE_SHA256":creation_sha,
              "C112_S1_B6_RUNTIME_BYTECODE_SHA256":expected_runtime_sha}
        for name,value in (("C112_S1_B6_SOURCE_SHA256",expected_source),
                           ("C112_S1_B6_CREATION_BYTECODE_SHA256",expected_bytecode),
                           ("C112_S1_B6_RUNTIME_BYTECODE_SHA256",expected_runtime)):
            if value and (len(value)!=64 or value.lower()!=pins[name].lower()):
                raise RuntimeError(f"{name} pin does not match current artifact")
        print(json.dumps({"status":"preflight_only","b5_ancestor":True,
            "source_sha256":actual_source,"creation_bytecode_sha256":creation_sha,
            "runtime_bytecode_sha256":expected_runtime_sha,"pins":pins,"broadcast":False},
            sort_keys=True));return 0
    for name,value,actual in (("C112_S1_B6_SOURCE_SHA256",expected_source,actual_source),
                              ("C112_S1_B6_CREATION_BYTECODE_SHA256",expected_bytecode,creation_sha),
                              ("C112_S1_B6_RUNTIME_BYTECODE_SHA256",expected_runtime,expected_runtime_sha)):
        if len(value)!=64 or actual.lower()!=value.lower():
            raise RuntimeError(f"{name} pin missing or does not match")
    if args.anvil_rehearsal:
        if cfg.get("anvil_rehearsal") is not True or cfg.get("live") is not True or not args.ack_user_final_contract:
            raise RuntimeError("Anvil rehearsal requires explicit live config and acknowledgment")
        if int(cfg.get("chain_id",0))!=8453 or cfg.get("live_host_id")!=socket.gethostname():
            raise RuntimeError("Anvil rehearsal Base chain/host identity gate failed")
    else:
        try:validate_live_config(cfg,args.ack_user_final_contract,socket.gethostname())
        except S1GateError as exc:raise RuntimeError(f"deployment gate: {exc}") from exc
    key_path=Path(cfg["key_path"]).expanduser()
    if not key_path.is_file() or stat.S_IMODE(key_path.stat().st_mode)!=0o600: raise RuntimeError("key file must have mode 0600")
    account=Account.from_key(key_path.read_text().strip())
    morpho=to_checksum_address(cfg["morpho_address"])
    init=code+encode(["address","address"],[account.address,morpho])
    url=cfg["rpc_endpoints"][0]
    # The Anvil fork may hydrate state through a throttled upstream proxy. Keep
    # the production RPC timeout unchanged and widen only this explicit mode.
    rpc_timeout=600 if args.anvil_rehearsal else 12
    parsed=urllib.parse.urlparse(url)
    if args.anvil_rehearsal:
        try: is_loopback=parsed.hostname is not None and ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError: is_loopback=parsed.hostname=="localhost"
        if (not is_loopback or parsed.scheme!="http" or parsed.hostname not in
                {str(x).lower() for x in cfg.get("live_endpoint_hosts",[])}):
            raise RuntimeError("Anvil rehearsal endpoint must be allowlisted loopback HTTP")
    elif parsed.scheme!="https" or parsed.hostname not in {x.lower() for x in cfg["live_endpoint_hosts"]}:
        raise RuntimeError("deployment RPC failed HTTPS/host allowlist gate")
    expected_chain=int(cfg.get("chain_id",8453)) if args.anvil_rehearsal else 8453
    if int(rpc(url,"eth_chainId",[],timeout=rpc_timeout),16)!=expected_chain:
        raise RuntimeError("RPC chain id does not match deployment mode")
    nonce=int(rpc(url,"eth_getTransactionCount",[account.address,"pending"],timeout=rpc_timeout),16)
    block=rpc(url,"eth_getBlockByNumber",["latest",False],timeout=rpc_timeout);base=int(block["baseFeePerGas"],16)
    tx={"type":2,"chainId":expected_chain,"nonce":nonce,"value":0,"data":"0x"+init.hex(),
        "gas":int(cfg.get("deployment_gas_limit",4_000_000)),"maxPriorityFeePerGas":int(cfg["deployment_priority_fee_wei"]),
        "maxFeePerGas":2*base+int(cfg["deployment_priority_fee_wei"])}
    signed=account.sign_transaction(tx)
    tx_hash=rpc(url,"eth_sendRawTransaction",["0x"+signed.raw_transaction.hex()],timeout=rpc_timeout)
    del signed
    import time
    deadline=time.monotonic()+600;receipt=None
    while time.monotonic()<deadline:
        receipt=rpc(url,"eth_getTransactionReceipt",[tx_hash],timeout=rpc_timeout)
        if receipt:break
        time.sleep(1)
    if not receipt or int(receipt["status"],16)!=1: raise RuntimeError("deployment receipt missing or failed")
    address=to_checksum_address(receipt["contractAddress"])
    owner_raw=rpc(url,"eth_call",[{"to":address,"data":OWNER_SELECTOR},"latest"],timeout=rpc_timeout)
    morpho_raw=rpc(url,"eth_call",[{"to":address,"data":MORPHO_SELECTOR},"latest"],timeout=rpc_timeout)
    if owner_raw[-40:].lower()!=account.address[2:].lower(): raise RuntimeError("deployed owner mismatch")
    if morpho_raw[-40:].lower()!=morpho[2:].lower(): raise RuntimeError("deployed Morpho address mismatch")
    runtime=bytearray.fromhex(rpc(url,"eth_getCode",[address,"latest"],timeout=rpc_timeout)[2:])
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
