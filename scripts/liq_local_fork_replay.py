#!/usr/bin/env python3
"""Replay one liquidation against a local Anvil fork through the approved read-only proxy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from eth_abi import encode
from eth_utils import keccak


PROXY = "http://127.0.0.1:8765"
DEFAULT_OWNER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
CONTRACT = "0x000000000000000000000000000000000000dEaD"
USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
SNET = "0xb773ec2c326b7f98a5a83fc098825492f020a4c7"
STAKING = "0xb078cc304a0b264c5f3680dc0488954accd02e87"
MORPHO = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
MARKET_PARAMS = (
    USDG,
    "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA",
    "0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
    "0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1",
    625_000_000_000_000_000,
)
REQUEST_TYPE = "((address,address,address,address,uint256),address,uint256,uint256,uint256)[]"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default="http://127.0.0.1:8549", help="local Anvil RPC only")
    parser.add_argument("--artifact", default="liq-foundry/build/LiqWsNet.sol/LiqWsNet.json")
    parser.add_argument("--block", required=True, type=int, help="historical target block")
    parser.add_argument("--timestamp", required=True, type=int, help="target block timestamp")
    parser.add_argument("--borrower", required=True)
    parser.add_argument("--seized-assets", type=int, default=0)
    parser.add_argument("--repaid-shares", type=int, default=0)
    parser.add_argument("--min-profit-usdg", type=int, default=1)
    parser.add_argument("--owner", default=DEFAULT_OWNER, help="Anvil's local unlocked test account")
    parser.add_argument("--out-dir", default=os.environ.get("TMPDIR"))
    return parser.parse_args()


class Rpc:
    def __init__(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise SystemExit("refusing RPC outside loopback; this runner is local-Anvil only")
        self.url = url
        self.serial = 0

    def __call__(self, method, params):
        self.serial += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.serial, "method": method, "params": params}).encode()
        request = Request(self.url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=600) as response:
            result = json.loads(response.read())
        if result.get("error"):
            raise RuntimeError(f"{method}: {result['error']}")
        return result.get("result")


def word(value):
    return value.to_bytes(32, "big")


def address_word(address):
    return bytes.fromhex(address.removeprefix("0x")).rjust(32, b"\0")


def main():
    args = parse_args()
    if args.seized_assets == 0 and args.repaid_shares == 0:
        raise SystemExit("exactly one of --seized-assets and --repaid-shares must be nonzero")
    if args.seized_assets != 0 and args.repaid_shares != 0:
        raise SystemExit("exactly one of --seized-assets and --repaid-shares must be nonzero")
    if not args.out_dir:
        raise SystemExit("TMPDIR or --out-dir must point to external storage")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = Path(args.artifact)
    artifact = json.loads(artifact_path.read_text())
    runtime = artifact["deployedBytecode"]["object"].removeprefix("0x")
    runtime_hash = hashlib.sha256(bytes.fromhex(runtime)).hexdigest()
    owner_word = address_word(args.owner)
    rpc = Rpc(args.rpc)

    rpc("anvil_reset", [{"forking": {"jsonRpcUrl": PROXY, "blockNumber": args.block - 1}}])
    rpc("anvil_setCode", [CONTRACT, "0x" + runtime])
    rpc("anvil_setStorageAt", [CONTRACT, "0x0", "0x" + owner_word.hex()])
    rpc("anvil_setStorageAt", [CONTRACT, "0x2", "0x" + word(1).hex()])
    rpc("anvil_setStorageAt", [CONTRACT, "0x3", "0x" + word(1).hex()])
    executor_slot = keccak(owner_word + word(1))
    rpc("anvil_setStorageAt", [CONTRACT, "0x" + executor_slot.hex(), "0x" + word(1).hex()])
    rpc("anvil_setNextBlockTimestamp", [args.timestamp])

    request = (MARKET_PARAMS, args.borrower, args.seized_assets, args.repaid_shares, args.min_profit_usdg)
    calldata = "0x12724043" + encode([REQUEST_TYPE], [[request]]).hex()
    tx_hash = rpc("eth_sendTransaction", [{"from": args.owner, "to": CONTRACT, "data": calldata, "gas": "0x989680"}])
    rpc("anvil_mine", ["0x1"])
    receipt = rpc("eth_getTransactionReceipt", [tx_hash])
    if receipt is None:
        raise RuntimeError("local Anvil did not produce a transaction receipt")
    trace = rpc("debug_traceTransaction", [tx_hash, {"tracer": "callTracer", "timeout": "120s"}])
    block = rpc("eth_getBlockByNumber", [receipt["blockNumber"], False])
    post_balance = int(rpc("eth_call", [{"to": USDG, "data": "0x70a08231" + CONTRACT[2:].lower().rjust(64, "0")}, "latest"]), 16)
    allowance_data = "0xdd62ed3e" + CONTRACT[2:].lower().rjust(64, "0") + STAKING[2:].lower().rjust(64, "0")
    staking_allowance = int(rpc("eth_call", [{"to": SNET, "data": allowance_data}, "latest"]), 16)

    stem = f"liq-fork-{args.block}-{tx_hash[2:10]}"
    for suffix, value in (("receipt.json", receipt), ("trace.json", trace), ("block.json", block)):
        (out_dir / f"{stem}-{suffix}").write_text(json.dumps(value, indent=2) + "\n")
    evidence = {
        "target_block": args.block,
        "target_timestamp": args.timestamp,
        "local_block_number": int(receipt["blockNumber"], 16),
        "local_block_hash": receipt["blockHash"],
        "local_parent_hash": block["parentHash"],
        "tx_hash": tx_hash,
        "status": int(receipt["status"], 16),
        "gas_used": int(receipt["gasUsed"], 16),
        "contract": CONTRACT,
        "runtime_sha256": runtime_hash,
        "calldata": calldata,
        "usdG_balance_after_raw": post_balance,
        "snet_staking_allowance_after": staking_allowance,
        "receipt_file": str(out_dir / f"{stem}-receipt.json"),
        "trace_file": str(out_dir / f"{stem}-trace.json"),
        "block_file": str(out_dir / f"{stem}-block.json"),
    }
    evidence_path = out_dir / f"{stem}-evidence.json"
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
