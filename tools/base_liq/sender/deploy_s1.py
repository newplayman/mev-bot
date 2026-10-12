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
DEPLOY_ONLY_OWNER="0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3"
DEPLOY_PIN_NAMES=("C112_S1_B6_SOURCE_SHA256", "C112_S1_B6_CREATION_BYTECODE_SHA256",
                  "C112_S1_B6_RUNTIME_BYTECODE_SHA256")
DEPLOY_STATE={"broadcast":False,"tx_hash":None}

def retry_readback(read, valid, label:str, sleep_fn=None, attempts:int=3, delay_s:float=2.0):
    """Retry a post-deployment read at the receipt block, never more than three times."""
    import time
    sleep_fn=sleep_fn or time.sleep
    last=None
    for attempt in range(attempts):
        try:
            value=read()
            if valid(value):return value
            last=RuntimeError(f"{label} returned empty or mismatched value")
        except Exception as exc:
            last=exc
        if attempt+1<attempts:sleep_fn(delay_s)
    raise RuntimeError(f"{label} readback failed after {attempts} attempts: {last}") from last

def read_contract_value(url:str,address:str,selector:str,expected_address:str,block_tag:str,
                        timeout:float=12,sleep_fn=None):
    expected=expected_address[2:].lower()
    return retry_readback(
        lambda:rpc(url,"eth_call",[{"to":address,"data":selector},block_tag],timeout=timeout),
        lambda raw:bool(raw and len(raw)>=42 and raw[-40:].lower()==expected),
        selector,sleep_fn=sleep_fn)

def stopped_result(exc:Exception, broadcast:bool, tx_hash:str|None)->dict:
    result={"status":"stopped","reason":f"{type(exc).__name__}: {exc}","broadcast":broadcast}
    if broadcast:
        result["tx_hash"]=tx_hash
        result["post_deploy_check"]="failed"
    return result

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

def validate_required_pins(actual:dict[str,str],expected:dict[str,str])->None:
    for name in DEPLOY_PIN_NAMES:
        value=expected.get(name,"")
        if len(value)!=64 or actual[name].lower()!=value.lower():
            raise RuntimeError(f"{name} pin missing or does not match")

def load_deploy_only_account(cfg:dict,ack:bool,hostname:str):
    """Validate deployment-only authorization and signer before any RPC send."""
    if not ack:raise RuntimeError("deployment-only mode requires --user-ack-deploy")
    if cfg.get("live") is not False:raise RuntimeError("deployment-only requires LIVE=false")
    if cfg.get("s1_mode") is not True:raise RuntimeError("deployment-only requires s1_mode=true")
    if int(cfg.get("chain_id",0))!=8453:raise RuntimeError("deployment-only chain must be Base 8453")
    if not cfg.get("live_host_id") or cfg["live_host_id"]!=hostname:
        raise RuntimeError("deployment-only host identity mismatch")
    endpoints=cfg.get("rpc_endpoints") or []
    allowed={str(x).lower() for x in cfg.get("live_endpoint_hosts",[])}
    if len(endpoints)!=1 or not allowed:
        raise RuntimeError("deployment-only requires one allowlisted RPC endpoint")
    parsed=urllib.parse.urlparse(endpoints[0])
    if (parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.hostname.lower() not in allowed):
        raise RuntimeError("deployment-only RPC must be HTTPS and host-allowlisted")
    key_path=Path(cfg["key_path"]).expanduser()
    if not key_path.is_file() or stat.S_IMODE(key_path.stat().st_mode)!=0o600:
        raise RuntimeError("key file must have mode 0600")
    account=Account.from_key(key_path.read_text().strip())
    if to_checksum_address(account.address)!=to_checksum_address(DEPLOY_ONLY_OWNER):
        raise RuntimeError("deployment-only signer does not match authorized owner")
    return account

def main()->int:
    DEPLOY_STATE.update(broadcast=False,tx_hash=None)
    ap=argparse.ArgumentParser();ap.add_argument("--config",type=Path,required=True)
    ap.add_argument("--artifact",type=Path,required=True)
    deploy_modes=ap.add_mutually_exclusive_group()
    deploy_modes.add_argument("--deploy",action="store_true")
    deploy_modes.add_argument("--deploy-only",action="store_true",help="deploy the contract while keeping sender LIVE=false")
    ap.add_argument("--anvil-rehearsal",action="store_true",help="permit deployment only to a loopback Anvil Base fork")
    ap.add_argument("--ack-user-final-contract",action="store_true")
    ap.add_argument("--user-ack-deploy",action="store_true",help="explicit acknowledgment for deployment-only mode")
    args=ap.parse_args()
    if args.user_ack_deploy and not args.deploy_only:
        ap.error("--user-ack-deploy is valid only with --deploy-only")
    if args.deploy_only and args.anvil_rehearsal:
        ap.error("--deploy-only is for Base mainnet; use --deploy --anvil-rehearsal for fork rehearsals")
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
    if not args.deploy and not args.deploy_only:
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
    actual_pins={"C112_S1_B6_SOURCE_SHA256":actual_source,
                 "C112_S1_B6_CREATION_BYTECODE_SHA256":creation_sha,
                 "C112_S1_B6_RUNTIME_BYTECODE_SHA256":expected_runtime_sha}
    expected_pins={"C112_S1_B6_SOURCE_SHA256":expected_source,
                   "C112_S1_B6_CREATION_BYTECODE_SHA256":expected_bytecode,
                   "C112_S1_B6_RUNTIME_BYTECODE_SHA256":expected_runtime}
    validate_required_pins(actual_pins,expected_pins)
    if args.deploy_only:
        account=load_deploy_only_account(cfg,args.user_ack_deploy,socket.gethostname())
    elif args.anvil_rehearsal:
        if cfg.get("anvil_rehearsal") is not True or cfg.get("live") is not True or not args.ack_user_final_contract:
            raise RuntimeError("Anvil rehearsal requires explicit live config and acknowledgment")
        if int(cfg.get("chain_id",0))!=8453 or cfg.get("live_host_id")!=socket.gethostname():
            raise RuntimeError("Anvil rehearsal Base chain/host identity gate failed")
        account=None
    else:
        try:validate_live_config(cfg,args.ack_user_final_contract,socket.gethostname())
        except S1GateError as exc:raise RuntimeError(f"deployment gate: {exc}") from exc
        account=None
    if account is None:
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
    DEPLOY_STATE.update(broadcast=True,tx_hash=tx_hash)
    del signed
    import time
    deadline=time.monotonic()+600;receipt=None
    while time.monotonic()<deadline:
        receipt=rpc(url,"eth_getTransactionReceipt",[tx_hash],timeout=rpc_timeout)
        if receipt:break
        time.sleep(1)
    if not receipt or int(receipt["status"],16)!=1: raise RuntimeError("deployment receipt missing or failed")
    address=to_checksum_address(receipt["contractAddress"])
    receipt_block=receipt["blockNumber"]
    owner_raw=read_contract_value(url,address,OWNER_SELECTOR,account.address,receipt_block,
                                  timeout=rpc_timeout)
    morpho_raw=read_contract_value(url,address,MORPHO_SELECTOR,morpho,receipt_block,
                                   timeout=rpc_timeout)
    runtime_hex=retry_readback(
        lambda:rpc(url,"eth_getCode",[address,receipt_block],timeout=rpc_timeout),
        lambda raw:bool(raw and raw.startswith("0x") and len(raw)>2),
        "runtime code",)
    runtime=bytearray.fromhex(runtime_hex[2:])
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
        print(json.dumps(stopped_result(exc,DEPLOY_STATE["broadcast"],DEPLOY_STATE["tx_hash"]),sort_keys=True),file=sys.stderr)
        raise SystemExit(1)
