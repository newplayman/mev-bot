#!/usr/bin/env python3
"""P3 deployment, S1 sender, reconciliation, and stop rehearsal on a local Base Anvil fork."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

from sender import Sender, calldata_for, market_id, rpc

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LIQUIDATOR_ROOT = HERE.parent
DEPLOYER = HERE / "deploy_s1.py"
RECONCILER = HERE / "reconcile_daily.py"
MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
MARKET_ID = "0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109"
BORROWER = "0x9a2485f7d51e658c910d04ebb3e40f2135e5bcf4"
POOL_1 = "0xb90fe999be6869af0afc557dccfbe169ea3403d6"
POOL_2 = "0x6c561b446416e1a00e8e93e221854d6ea4171372"
WETH = "0x4200000000000000000000000000000000000006"
CHAINLINK_TEST_FEED = "0x0000000000000000000000000000000000000088"
CHAINLINK_SIGNATURE = "latestRoundData()"
CHAINLINK_PRICE_USD_8 = 300_000_000_000  # $3,000, local Anvil-only feed fixture.
FORK_BLOCK = 50_293_053
HEALTHY_BLOCK = 50_293_052


def rpc_call(url: str, method: str, params: list):
    return rpc(url, method, params, timeout=600)


def wait_ready(proc: subprocess.Popen, url: str, timeout_s: float = 600) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("Anvil exited before JSON-RPC became ready")
        try:
            if int(rpc_call(url, "eth_chainId", []), 16) == 8453:
                return
        except Exception:
            time.sleep(0.1)
    raise TimeoutError("local Anvil fork did not become ready")


def _capture_test_key(proc: subprocess.Popen, timeout_s: float = 30) -> str:
    """Read one Anvil default test key from the child pipe, never echo or persist it."""
    if proc.stdout is None:
        raise RuntimeError("Anvil output capture is unavailable")
    found: queue.Queue[str] = queue.Queue(maxsize=1)

    def consume() -> None:
        reading_keys = False
        for line in proc.stdout:
            if "private keys" in line.lower():
                reading_keys = True
                continue
            if reading_keys:
                match = re.search(r"0x([0-9a-fA-F]{64})", line)
                if match:
                    try:
                        found.put_nowait("0x" + match.group(1))
                    except queue.Full:
                        pass
                    reading_keys = False

    threading.Thread(target=consume, name="anvil-output-drain", daemon=True).start()
    try:
        return found.get(timeout=timeout_s)
    except queue.Empty as exc:
        raise TimeoutError("Anvil default test account key was not emitted") from exc


def start_anvil(fork_url: str, block: int) -> tuple[subprocess.Popen, str, str]:
    executable = shutil.which("anvil")
    if executable is None:
        raise RuntimeError("anvil executable is unavailable")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [executable, "--fork-url", fork_url, "--fork-block-number", str(block),
         "--chain-id", "8453", "--accounts", "1", "--host", "127.0.0.1",
         "--port", str(port), "--timeout", "600000", "--retries", "10"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        key = _capture_test_key(proc, timeout_s=600)
        wait_ready(proc, url)
        return proc, url, key
    except Exception:
        stop_anvil(proc)
        raise


def stop_anvil(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def call_address(url: str, target: str, signature: str) -> str:
    data = "0x" + keccak(text=signature)[:4].hex()
    raw = rpc_call(url, "eth_call", [{"to": to_checksum_address(target), "data": data}, "latest"])
    return "0x" + raw[-40:]


def route_hop(url: str, pool: str, token_in: str) -> dict:
    token0 = call_address(url, pool, "token0()")
    token1 = call_address(url, pool, "token1()")
    if token_in.lower() == token0.lower():
        zero_for_one = True
    elif token_in.lower() == token1.lower():
        zero_for_one = False
    else:
        raise RuntimeError("idx128 route input token is absent from configured pool")
    return {"kind": "UNIV3_ABI", "pool": pool, "zero_for_one": zero_for_one, "min_out": 1}


def install_local_feed(url: str) -> None:
    # Runtime returns Chainlink's five-word tuple and a fresh local timestamp. It is installed
    # only into this process's Anvil state; the fixture is never used against a public endpoint.
    now = int(time.time())
    runtime = (
        "6001600052" + f"65{CHAINLINK_PRICE_USD_8:012x}" + "602052" +
        "60" + f"{now:02x}" + "606052" + "6001608052" + "60a06000f3"
    )
    if now > 255:
        # Push the timestamp as the shortest immediate, up to uint64.
        encoded = now.to_bytes((now.bit_length() + 7) // 8, "big").hex()
        runtime = "6001600052" + f"65{CHAINLINK_PRICE_USD_8:012x}" + "602052" + \
            f"{0x5f + len(encoded) // 2:02x}{encoded}" + "606052" + "6001608052" + "60a06000f3"
    rpc_call(url, "anvil_setCode", [CHAINLINK_TEST_FEED, "0x" + runtime])


def read_market(url: str) -> dict:
    selector = "0x" + keccak(text="idToMarketParams(bytes32)")[:4].hex()
    raw = rpc_call(url, "eth_call", [{"to": to_checksum_address(MORPHO),
        "data": selector + encode(["bytes32"], [bytes.fromhex(MARKET_ID[2:])]).hex()}, "latest"])
    loan, collateral, oracle, irm, lltv = decode(
        ["address", "address", "address", "address", "uint256"], bytes.fromhex(raw[2:]))
    return {"loan_token": to_checksum_address(loan), "collateral_token": to_checksum_address(collateral),
            "oracle": to_checksum_address(oracle), "irm": to_checksum_address(irm), "lltv": int(lltv)}


def idx128_opportunity(url: str, *, block: int = FORK_BLOCK) -> dict:
    mp = read_market(url)
    hops = [route_hop(url, POOL_1, mp["collateral_token"]), route_hop(url, POOL_2, WETH)]
    return {
        "s1_eligible": True,
        "market_params": {**mp, "loan_token_symbol": "USDC", "loan_token_decimals": 6},
        "borrower": BORROWER,
        "seized_assets": 41_243_783_207,
        "route": hops,
        "est_profit_usd": 7_834.0,
        "loan_token_usd": 1.0,
        # Sandbox-only policy record lets the historical idx128 trade exercise the S1 path.
        # The production S1 market/repay approval remains external to this fork rehearsal.
        "repay_usd": 200.0,
        "route_depth_usd": 400.0,
        "collateral_policy": {"verified_contract": True, "fee_on_transfer": False,
            "rebasing": False, "pausable_or_blacklist": False, "upgradeable_proxy": False,
            "transfer_hooks": False, "oracle_type": "chainlink", "tier": "secondary"},
        "signal": {"block": block, "fb_index": 0, "recv_ns": time.time_ns()},
    }


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def compile_artifact(tmp_root: Path) -> tuple[Path, dict]:
    out_dir = tmp_root / "forge-out"
    cache_dir = tmp_root / "forge-cache"
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, C112_FOUNDRY_OUT=str(out_dir), C112_FOUNDRY_CACHE=str(cache_dir))
    built = subprocess.run(["forge", "build", "--out", str(out_dir), "--cache-path", str(cache_dir)],
                           cwd=LIQUIDATOR_ROOT, env=env, capture_output=True, text=True)
    if built.returncode:
        raise RuntimeError("forge build failed (see local command output)")
    artifact_path = out_dir / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
    return artifact_path, json.loads(artifact_path.read_text(encoding="utf-8"))


def runtime_hash(artifact: dict) -> str:
    code = bytearray.fromhex(artifact["deployedBytecode"]["object"].removeprefix("0x"))
    for refs in artifact["deployedBytecode"].get("immutableReferences", {}).values():
        for ref in refs:
            start, length = int(ref["start"]), int(ref["length"])
            code[start:start + length] = b"\0" * length
    return hashlib.sha256(code).hexdigest()


def deploy_with_pins(config_path: Path, artifact_path: Path, artifact: dict,
                     fork_url: str, *, deploy: bool, pins: dict | None = None) -> dict:
    env = dict(os.environ)
    if deploy:
        if not isinstance(pins, dict) or set(pins) != {
                "C112_S1_B6_SOURCE_SHA256", "C112_S1_B6_CREATION_BYTECODE_SHA256",
                "C112_S1_B6_RUNTIME_BYTECODE_SHA256"}:
            raise RuntimeError("deployment requires the complete deploy_s1 preflight hash pin set")
        env.update(pins)
    args = [sys.executable, str(DEPLOYER), "--config", str(config_path), "--artifact", str(artifact_path)]
    if deploy:
        args += ["--deploy", "--anvil-rehearsal", "--ack-user-final-contract"]
    completed = subprocess.run(args, cwd=LIQUIDATOR_ROOT, env=env, capture_output=True, text=True)
    output = completed.stdout.strip()
    if completed.returncode:
        # Do not include endpoint URLs, config, or test-key material in errors.
        raise RuntimeError("deploy_s1 preflight/deployment failed: " + (output[:600] or "no stdout") + " | stderr tail: " + completed.stderr.strip()[-600:])
    return json.loads(output)


def base_config(root: Path, url: str, account: Account, *, work_name: str,
                contract: str = "0x0000000000000000000000000000000000000000") -> dict:
    work = root / work_name
    usdc = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
    return {
        "s1_mode": True, "live": True, "anvil_rehearsal": True,
        "chain_id": 8453, "rpc_endpoints": [url], "live_endpoint_hosts": ["127.0.0.1"],
        "live_host_id": socket.gethostname(), "key_path": str(root / "anvil-test-key"),
        "work_dir": str(work), "live_stop_file": str(work / "LIVE_STOP_BASE"),
        "contract_address": to_checksum_address(contract), "morpho_address": MORPHO,
        "borrow_token_addresses": [usdc], "loan_token_addresses": [usdc],
        "loan_token_decimals_by_address": {usdc.lower(): 6},
        "loan_token_usd_by_address": {usdc.lower(): 1.0},
        "s0_ledger_path": str(root / "s0-reference.jsonl"),
        "eth_usd": 3000, "eth_usd_feed_address": CHAINLINK_TEST_FEED,
        "eth_usd_feed_decimals": 8, "gas_limit": 1_000_000,
        "expected_l1_fee_wei": 0, "revert_probability": 0.5,
        "min_balance_wei": 0, "daily_gas_limit_usd": 4,
        "priority_cap_wei": 2_000_000_000, "deployment_priority_fee_wei": 1_000_000_000,
        "prefetch_interval_s": 0.5, "receipt_timeout_s": 600,
        "morpho_crash_state_file": str(work / "morpho-crash-state.json"),
        "morpho_crash_events_file": str(work / "morpho-crash-events.jsonl"),
        "wallet_address": account.address,
    }


def prepare_account(root: Path, key: str, url: str) -> Account:
    account = Account.from_key(key)
    key_path = root / "anvil-test-key"
    key_path.write_text(key, encoding="ascii")
    key_path.chmod(0o600)
    rpc_call(url, "anvil_setBalance", [account.address, hex(10**21)])
    return account


def install_crash_gate_checkpoint(config: dict, url: str) -> None:
    head = int(rpc_call(url, "eth_blockNumber", []), 16)
    write_json(Path(config["morpho_crash_state_file"]), {
        "paused": False, "crash_day": None, "reason": None,
        "last_scanned_block": head, "window_events": [],
    })


def write_s0_reference(root: Path, opportunity: dict) -> None:
    event_id = f"{opportunity['signal']['block']}:{market_id(opportunity)}:{opportunity['borrower'].lower()}"
    with (root / "s0-reference.jsonl").open("w", encoding="utf-8") as stream:
        stream.write(json.dumps({"event_id": event_id, "kind": "P3_TEST_S0_REFERENCE",
                                 "not_a_signature": True, "broadcast": False}) + "\n")


def token_balance(url: str, token: str, owner: str) -> int:
    data = "0x70a08231" + "0" * 24 + owner.lower().removeprefix("0x")
    return int(rpc_call(url, "eth_call", [{"to": token, "data": data}, "latest"]), 16)


def save_reconcile_opening(config: dict, url: str, account: Account,
                           contract: str, token: str, day: str) -> None:
    write_json(Path(config["work_dir"]) / f"opening-balances-{day}.json", {
        "utc_day": day, "wallet": account.address,
        "wallet_eth_wei": str(int(rpc_call(url, "eth_getBalance", [account.address, "latest"]), 16)),
        "contract": contract,
        "token_balances_raw": {
            account.address: {token: str(token_balance(url, token, account.address))},
            contract: {token: str(token_balance(url, token, contract))},
        },
    })


def run_sender(config: dict, opportunity: dict) -> dict:
    return Sender(config, live_approval=True, reviewed_after_three=True).run([opportunity])


def stop_evidence(name: str, reason: str, *, tx_count_before: int,
                  tx_count_after: int, details: dict | None = None) -> dict:
    if tx_count_after != tx_count_before:
        raise AssertionError(f"{name} stop emitted a new transaction")
    return {"stop": name, "trigger": reason, "tx_count_before": tx_count_before,
            "tx_count_after": tx_count_after, "new_signature_or_tx": False, **(details or {})}


def run_balance_stop(url: str, account: Account, root: Path, base_cfg: dict,
                     opportunity: dict) -> dict:
    rpc_call(url, "anvil_setBalance", [account.address, hex(10**15)])
    config = dict(base_cfg)
    config["work_dir"] = str(root / "balance-stop")
    config["live_stop_file"] = str(root / "balance-stop-never-created")
    install_crash_gate_checkpoint(config, url)
    before = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
    try:
        run_sender(config, opportunity)
        raise AssertionError("balance floor did not stop sender")
    except Exception as exc:
        if "below $40 floor" not in str(exc):
            raise
        breaker = Path(config["work_dir"]) / "attempts.jsonl"
        if breaker.exists() and breaker.stat().st_size:
            raise AssertionError("balance stop happened after an attempt was recorded")
        after = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
        return stop_evidence("balance_below_40_usd", str(exc), tx_count_before=before,
                             tx_count_after=after,
                             details={"wallet_balance_wei": "1000000000000000", "attempts_file_empty": True})


def run_live_stop(url: str, account: Account, root: Path, base_cfg: dict,
                  opportunity: dict) -> dict:
    config = dict(base_cfg)
    config["work_dir"] = str(root / "live-stop")
    config["live_stop_file"] = str(root / "LIVE_STOP_BASE")
    Path(config["live_stop_file"]).touch()
    install_crash_gate_checkpoint(config, url)
    before = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
    try:
        run_sender(config, opportunity)
        raise AssertionError("LIVE_STOP did not stop sender")
    except Exception as exc:
        if "LIVE_STOP_BASE exists" not in str(exc):
            raise
        attempts = Path(config["work_dir"]) / "attempts.jsonl"
        if attempts.exists() and attempts.stat().st_size:
            raise AssertionError("LIVE_STOP was checked after a signing attempt")
        after = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
        return stop_evidence("LIVE_STOP", str(exc), tx_count_before=before,
                             tx_count_after=after,
                             details={"stop_file_exists": True, "attempts_file_empty": True})


def run_loss_stop(fork_url: str, root: Path, artifact_path: Path, artifact: dict,
                  main_account_key: str) -> dict:
    proc, url, key = start_anvil(fork_url, HEALTHY_BLOCK)
    try:
        install_local_feed(url)
        account = prepare_account(root, key, url)
        if account.address.lower() != Account.from_key(main_account_key).address.lower():
            raise RuntimeError("Anvil default test account changed between fork instances")
        config = base_config(root, url, account, work_name="net-loss")
        config_path = root / "net-loss-config.json"
        write_json(config_path, config)
        preflight = deploy_with_pins(config_path, artifact_path, artifact, fork_url, deploy=False)
        deployed = deploy_with_pins(config_path, artifact_path, artifact, fork_url, deploy=True,
                                    pins=preflight["pins"])
        contract = deployed["contract"]
        config["contract_address"] = contract
        write_json(config_path, config)
        install_crash_gate_checkpoint(config, url)
        opportunity = idx128_opportunity(url, block=HEALTHY_BLOCK)
        opportunity["signal"]["base_fee"] = 200_000_000_000
        write_s0_reference(root, opportunity)

        # Send the historical healthy-position liquidation on the fork with a deliberately
        # elevated local base fee. Its actual failed receipt supplies the loss amount.
        rpc_call(url, "anvil_setNextBlockBaseFeePerGas", [hex(200_000_000_000)])
        nonce = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
        tx = {"type": 2, "chainId": 8453, "nonce": nonce,
              "to": to_checksum_address(contract), "value": 0,
              "data": "0x" + calldata_for(opportunity, 5_000_000).hex(),
              "gas": 500_000, "maxPriorityFeePerGas": 1_000_000_000,
              "maxFeePerGas": 250_000_000_000}
        signed = account.sign_transaction(tx)
        tx_hash = rpc_call(url, "eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex()])
        receipt = None
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            receipt = rpc_call(url, "eth_getTransactionReceipt", [tx_hash])
            if receipt:
                break
            time.sleep(0.1)
        if not receipt or int(receipt["status"], 16) != 0:
            raise AssertionError("healthy idx128 B0-1 transaction did not revert on fork")
        gas_used = int(receipt["gasUsed"], 16)
        effective = int(receipt["effectiveGasPrice"], 16)
        l1_fee = int(receipt.get("l1Fee", "0x0"), 16)
        loss_usd = (gas_used * effective + l1_fee) / 1e18 * 3000
        if loss_usd < 10:
            raise AssertionError(f"fork revert cost ${loss_usd:.4f}, below $10 trigger")

        write_s0_reference(root, opportunity)
        work = Path(config["work_dir"])
        work.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date().isoformat()
        # This row is a local harness import of the actual fork receipt above, with loss computed
        # from measured gas and price; sender sees its ordinary realized-PnL ledger schema.
        with (work / "results.jsonl").open("w", encoding="utf-8") as stream:
            stream.write(json.dumps({"tx_hash": tx_hash, "status": 0,
                "block": int(receipt["blockNumber"], 16), "gas_used": gas_used,
                "total_fee_wei": str(gas_used * effective + l1_fee), "loan_token": opportunity["market_params"]["loan_token"].lower(),
                "net_pnl_usd": -loss_usd, "utc_day": today, "receipt": receipt}) + "\n")
        config["live_stop_file"] = str(root / "net-loss-live-stop-never-created")
        write_json(config_path, config)
        install_crash_gate_checkpoint(config, url)
        before = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
        try:
            run_sender(config, opportunity)
            raise AssertionError("cumulative net loss did not stop sender")
        except Exception as exc:
            if "cumulative net loss stop at -$10" not in str(exc):
                raise
            breaker_path = work / "circuit_breaker.json"
            if not breaker_path.is_file():
                raise AssertionError("net-loss stop did not persist circuit breaker")
            breaker = json.loads(breaker_path.read_text(encoding="utf-8"))
            if float(breaker["cumulative_net_usd"]) > -10.0:
                raise AssertionError("persisted cumulative loss is below threshold")
            after = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
            evidence = stop_evidence("cumulative_net_loss_ge_10_usd", str(exc),
                tx_count_before=before, tx_count_after=after,
                details={"trigger_tx_hash": tx_hash, "trigger_receipt_status": 0,
                    "trigger_gas_used": gas_used, "trigger_effective_gas_price_wei": effective,
                    "trigger_l1_fee_wei": l1_fee, "measured_net_loss_usd": round(loss_usd, 6),
                    "circuit_breaker": breaker})
            try:
                run_sender(config, opportunity)
                raise AssertionError("persisted net-loss breaker did not stop next sender cycle")
            except Exception as second:
                if "circuit breaker is latched" not in str(second):
                    raise
            final = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
            if final != after:
                raise AssertionError("latched net-loss breaker allowed another transaction")
            evidence["subsequent_cycle"] = {"reason": "circuit breaker is latched", "new_tx": False}
            evidence["deployment_preflight"] = preflight
            evidence["deployment"] = deployed
            return evidence
    finally:
        stop_anvil(proc)


def run_rehearsal(fork_url: str) -> dict:
    parsed = urllib.parse.urlparse(fork_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("BASE_FORK_URL must be the c2 local counting proxy over loopback HTTP")
    if parsed.username or parsed.password:
        raise RuntimeError("BASE_FORK_URL must not carry credentials")
    tmp_base = Path(os.environ.get("C112_TMPDIR", tempfile.gettempdir()))
    tmp_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="c112-p3-", dir=tmp_base) as temp:
        root = Path(temp)
        artifact_path, artifact = compile_artifact(root)
        proc, url, key = start_anvil(fork_url, FORK_BLOCK)
        try:
            install_local_feed(url)
            account = prepare_account(root, key, url)
            config = base_config(root, url, account, work_name="idx128")
            config_path = root / "idx128-config.json"
            write_json(config_path, config)
            deployment_preflight = deploy_with_pins(config_path, artifact_path, artifact, fork_url, deploy=False)
            deployment = deploy_with_pins(config_path, artifact_path, artifact, fork_url, deploy=True,
                                          pins=deployment_preflight["pins"])
            config["contract_address"] = deployment["contract"]
            write_json(config_path, config)
            opportunity = idx128_opportunity(url)
            write_s0_reference(root, opportunity)
            install_crash_gate_checkpoint(config, url)

            loan = opportunity["market_params"]["loan_token"]
            day = datetime.now(timezone.utc).date().isoformat()
            save_reconcile_opening(config, url, account, deployment["contract"], loan, day)
            initial_nonce = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
            summary = run_sender(config, opportunity)
            result_rows = [json.loads(line) for line in (Path(config["work_dir"]) / "results.jsonl").read_text().splitlines() if line.strip()]
            result = result_rows[-1]
            receipt = result["receipt"]
            if summary.get("successes") != 1 or int(result["status"]) != 1:
                raise AssertionError("S1 idx128 did not mine with status=1: " + json.dumps({"summary": summary, "status": result.get("status"), "gas_used": result.get("gas_used"), "tx_hash": result.get("tx_hash")}, default=str)[:800])
            profit_raw = token_balance(url, loan, deployment["contract"])
            profit_delta = profit_raw
            if not 4_480_000_000 <= profit_delta <= 8_320_000_000:
                raise AssertionError(f"idx128 profit outside accepted range: {profit_delta}")
            if int(receipt["status"], 16) != 1:
                raise AssertionError("receipt status is not 1")
            tx_hash = result["tx_hash"]
            if not tx_hash:
                raise AssertionError("sender result omitted tx hash")
            final_nonce = int(rpc_call(url, "eth_getTransactionCount", [account.address, "pending"]), 16)
            if final_nonce != initial_nonce + 1:
                raise AssertionError("expected exactly one sender transaction")

            reconciled = subprocess.run([sys.executable, str(RECONCILER), "--config", str(config_path),
                "--work-dir", config["work_dir"], "--day", day], cwd=LIQUIDATOR_ROOT,
                capture_output=True, text=True)
            if reconciled.returncode:
                raise RuntimeError("reconcile_daily failed: " + reconciled.stdout[-800:])
            reconcile = json.loads(reconciled.stdout.strip())
            if reconcile.get("reconciled") is not True:
                raise AssertionError("reconcile_daily reported unknown or unreconciled rows")
            deltas = reconcile.get("balance_deltas_raw", {})
            contract_deltas = {k.lower(): v for k, v in deltas[deployment["contract"]].items()}
            contract_delta = int(contract_deltas[loan.lower()])
            wallet_eth_delta = int(deltas["wallet_eth_wei"])
            fee_wei = int(result["total_fee_wei"])
            if contract_delta != profit_delta:
                raise AssertionError("contract loan-token balance delta does not equal realized profit")
            if -wallet_eth_delta != fee_wei:
                raise AssertionError("wallet ETH delta does not equal sender gas plus L1 fee")

            live_stop = run_live_stop(url, account, root, config, opportunity)
            balance_stop = run_balance_stop(url, account, root, config, opportunity)
            loss_stop = run_loss_stop(fork_url, root, artifact_path, artifact, key)
            return {
                "status": "PASS", "chain_id": 8453, "fork_block": FORK_BLOCK,
                "deployment_preflight": deployment_preflight, "deployment": deployment,
                "owner": account.address, "contract": deployment["contract"],
                "sender_tx_hash": tx_hash, "receipt_status": int(result["status"]),
                "sender_gas_used": int(result["gas_used"]), "profit_loan_token_raw": str(profit_delta),
                "profit_usdc": profit_delta / 1e6,
                "opp_to_send_ms": result["opp_to_send_ms"],
                "reconcile": reconcile, "stops": [live_stop, loss_stop, balance_stop],
                "policy_fixture_scope": "local historical integration metadata; not mainnet market approval",
                "anvil_only": True, "mainnet_connected": False,
            }
        finally:
            stop_anvil(proc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fork-url", default=os.environ.get("BASE_FORK_URL", ""),
                        help="local c2 counting proxy; defaults to BASE_FORK_URL")
    args = parser.parse_args()
    if not args.fork_url:
        print(json.dumps({"status": "BLOCKED", "reason": "BASE_FORK_URL is unset",
                          "mainnet_broadcast": False, "anvil_started": False}, sort_keys=True))
        return 2
    try:
        result = run_rehearsal(args.fork_url)
        print(json.dumps(result, sort_keys=True), flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "reason": f"{type(exc).__name__}: {exc}",
                          "mainnet_broadcast": False, "anvil_only": True,
                          "anvil_transactions_may_have_occurred": True}, sort_keys=True), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
