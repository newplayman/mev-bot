#!/usr/bin/env python3
"""Deploy the liquidator and send the accepted idx128 opportunity on a local Anvil fork."""
from __future__ import annotations

import json
import os
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

from sender import Sender, rpc

ROOT = Path(__file__).resolve().parents[1]
MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
XRP_USDC_MARKET = "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109"
BORROWER = "0x9a2485f7d51e658c910d04ebb3e40f2135e5bcf4"
POOL_1 = "0xb90fe999be6869af0afc557dccfbe169ea3403d6"
POOL_2 = "0x6c561b446416e1a00e8e93e221854d6ea4171372"
WETH = "0x4200000000000000000000000000000000000006"


def call_address(url: str, target: str, signature: str) -> str:
    data = "0x" + keccak(text=signature)[:4].hex()
    raw = rpc(url, "eth_call", [{"to": to_checksum_address(target), "data": data}, "latest"])
    return "0x" + raw[-40:]


def route_hop(url: str, pool: str, token_in: str) -> dict:
    token0 = call_address(url, pool, "token0()")
    token1 = call_address(url, pool, "token1()")
    if token_in.lower() == token0.lower():
        zero_for_one = True
    elif token_in.lower() == token1.lower():
        zero_for_one = False
    else:
        raise RuntimeError("configured route input token is absent from pool")
    return {"kind": "UNIV3_ABI", "pool": pool, "zero_for_one": zero_for_one,
            "min_out": 1}


def wait_receipt(url: str, tx_hash: str, timeout_s: float = 45) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        receipt = rpc(url, "eth_getTransactionReceipt", [tx_hash])
        if receipt:
            return receipt
        time.sleep(0.1)
    raise TimeoutError("Anvil transaction receipt timed out")


def deploy(url: str, account, bytecode: str, nonce: int) -> tuple[str, dict]:
    block = rpc(url, "eth_getBlockByNumber", ["latest", False])
    base_fee = int(block["baseFeePerGas"], 16)
    constructor = encode(["address", "address"], [account.address, MORPHO]).hex()
    tx = {"type": 2, "chainId": 31337, "nonce": nonce, "value": 0,
          "data": "0x" + bytecode + constructor, "gas": 4_000_000,
          "maxPriorityFeePerGas": 1_000_000_000,
          "maxFeePerGas": 2 * base_fee + 1_000_000_000}
    signed = account.sign_transaction(tx)
    tx_hash = rpc(url, "eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex()])
    receipt = wait_receipt(url, tx_hash)
    if int(receipt["status"], 16) != 1:
        raise RuntimeError("MorphoLiquidator deployment reverted on local Anvil fork")
    return receipt["contractAddress"], receipt


def main() -> int:
    fork_url = os.environ.get("BASE_FORK_URL", "").strip()
    if not fork_url:
        print("BLOCKED: BASE_FORK_URL is unset")
        return 2
    # B2 supplies a local counting proxy; this keeps provider credentials out of the Anvil argv.
    import urllib.parse
    parsed = urllib.parse.urlparse(fork_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        print("BLOCKED: BASE_FORK_URL must refer to the local counting proxy")
        return 2

    out_dir = Path(os.environ.get("C112_FOUNDRY_OUT", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out"))
    cache_dir = Path(os.environ.get("C112_FOUNDRY_CACHE", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache"))
    subprocess.run(["forge", "build", "--out", str(out_dir), "--cache-path", str(cache_dir)],
                   cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    artifact_path = out_dir / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    bytecode = artifact["bytecode"]["object"].removeprefix("0x")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    anvil = shutil.which("anvil")
    if anvil is None:
        print("BLOCKED: anvil executable is unavailable")
        return 2
    proc = subprocess.Popen([anvil, "--fork-url", fork_url, "--fork-block-number", "50293053",
                            "--chain-id", "31337", "--port", str(port), "--silent"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    temp_base = Path(os.environ.get("C112_TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112"))
    temp_base.mkdir(parents=True, exist_ok=True)
    temp_dir = None
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("Anvil fork process exited before readiness")
            try:
                if int(rpc(url, "eth_chainId", []), 16) == 31337:
                    break
            except Exception:
                time.sleep(0.1)
        else:
            raise TimeoutError("Anvil fork did not become ready")

        temp_dir = tempfile.TemporaryDirectory(prefix="c112-b4-", dir=temp_base)
        temp_root = Path(temp_dir.name)
        account = Account.create()
        rpc(url, "anvil_setBalance", [account.address, hex(10**21)])
        contract, deployment_receipt = deploy(url, account, bytecode, 0)
        mp_raw = rpc(url, "eth_call", [{"to": to_checksum_address(MORPHO),
            "data": "0x" + keccak(text="idToMarketParams(bytes32)")[:4].hex() +
                    encode(["bytes32"], [bytes.fromhex(XRP_USDC_MARKET[2:])]).hex()}, "latest"])
        loan, collateral, oracle, irm, lltv = decode(
            ["address", "address", "address", "address", "uint256"], bytes.fromhex(mp_raw[2:]))
        route = [route_hop(url, POOL_1, collateral), route_hop(url, POOL_2, WETH)]
        config = {"chain_id": 31337, "rpc_endpoints": [url],
                  "work_dir": str(temp_root / "sender"), "key_path": str(temp_root / "sender-key"),
                  "contract_address": to_checksum_address(contract), "eth_usd": 3000,
                  "borrow_token_addresses": [loan],
                  "loan_token_decimals_by_address": {loan.lower(): 6},
                  "loan_token_usd_by_address": {loan.lower(): 1.0},
                  "revert_probability": 0.5,
                  "daily_gas_limit_usd": 100, "gas_limit": 3_000_000,
                  "priority_cap_wei": 1_000_000_000, "min_balance_wei": 0,
                  "receipt_timeout_s": 600,
                  "min_profit": 4_480_000_000}
        Path(config["key_path"]).write_text(account.key.hex(), encoding="ascii")
        Path(config["key_path"]).chmod(0o600)
        opportunity = {"market_params": {"loan_token": loan, "loan_token_symbol": "USDC",
                         "loan_token_decimals": 6, "collateral_token": collateral,
                         "oracle": oracle, "irm": irm, "lltv": lltv},
                       "borrower": BORROWER, "seized_assets": 41_243_783_207,
                       "route": route, "est_profit_usd": 7_834,
                       "loan_token_usd": 1.0,
                       "min_profit": 4_480_000_000,
                       "signal": {"block": 50_293_053, "fb_index": 0,
                                  "recv_ns": time.time_ns(), "base_fee": int(
                                      rpc(url, "eth_getBlockByNumber", ["latest", False])["baseFeePerGas"], 16)}}
        summary = Sender(config).run([opportunity])
        result = json.loads((Path(config["work_dir"]) / "results.jsonl").read_text().splitlines()[-1])
        profit_raw = rpc(url, "eth_call", [{"to": to_checksum_address(loan),
            "data": "0x" + keccak(text="balanceOf(address)")[:4].hex() +
                    encode(["address"], [contract]).hex()}, "latest"])
        profit = int(profit_raw, 16)
        if summary["successes"] != 1 or result["status"] != 1:
            raise AssertionError("sender transaction did not mine with status=1")
        if not 4_480_000_000 <= profit <= 8_320_000_000:
            raise AssertionError(f"idx128 profit outside accepted range: {profit}")
        print(json.dumps({"status": 1, "deployment_gas": int(deployment_receipt["gasUsed"], 16),
                          "sender_gas": result["gas_used"], "profit_usdc": profit / 1e6,
                          "profit_wei": profit, "opp_to_send_ms": result["opp_to_send_ms"]}), flush=True)
        return 0
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if temp_dir is not None:
            temp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
