#!/usr/bin/env python3
"""
Differential test fixture and runner between Python settle_order_receipt and Rust ReceiptParser.
Covers 6 canonical scenarios:
  1. success: standard trade with transfer logs
  2. revert: EVM reverted execution (status = 0)
  3. skipped_onchain: guard check skipped condition (ArbSkipped log, status = 1)
  4. out_of_gas: out of gas execution (status = 0, gasUsed = gasLimit)
  5. no_transfer: status = 1 but no transfer logs (fallback to ArbExecuted)
  6. multi_transfer: status = 1 with multiple transfers for executor across tokens
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from Crypto.Hash import keccak

# Add project root to sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.live.governor import Governor, GovernorConfig, USDG_ADDR, WETH_ADDR
from tools.live.receipt_ledger import ARB_SKIPPED_TOPIC0, ReceiptLedger
from tools.live.live_runner import settle_order_receipt

EXECUTOR = "0xe0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0"
USDC_ADDR = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"
WETH_ADDR_LOWER = WETH_ADDR.lower()
ETH_USD = 2500.0

TRANSFER_TOPIC0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

def pad_addr(addr: str) -> str:
    return "0x" + addr.lower().replace("0x", "").zfill(64)

def encode_uint256(val: int) -> str:
    return "0x" + val.to_bytes(32, "big").hex()

def arb_executed_log(realized_profit: int, token_quote: str = USDC_ADDR, emitter: str = EXECUTOR) -> Dict[str, Any]:
    k = keccak.new(digest_bits=256)
    k.update(b"ArbExecuted(address,address,uint8,uint256,uint256,uint256)")
    topic0 = "0x" + k.hexdigest()
    w1 = (1).to_bytes(32, "big").hex()
    w2 = (25_000_000).to_bytes(32, "big").hex()
    w3 = (10_000).to_bytes(32, "big").hex()
    w4 = realized_profit.to_bytes(32, "big").hex()
    return {
        "address": emitter,
        "topics": [topic0, pad_addr(token_quote), pad_addr(WETH_ADDR)],
        "data": "0x" + w1 + w2 + w3 + w4,
    }

def arb_skipped_log(emitter: str = EXECUTOR) -> Dict[str, Any]:
    w1 = (100).to_bytes(32, "big").hex()
    w2 = (200).to_bytes(32, "big").hex()
    return {
        "address": emitter,
        "topics": [ARB_SKIPPED_TOPIC0],
        "data": "0x" + w1 + w2,
    }

def transfer_log(token: str, from_addr: str, to_addr: str, amount: int) -> Dict[str, Any]:
    return {
        "address": token,
        "topics": [TRANSFER_TOPIC0, pad_addr(from_addr), pad_addr(to_addr)],
        "data": encode_uint256(amount),
    }

def get_test_vectors() -> List[Dict[str, Any]]:
    pool1 = "0x1111111111111111111111111111111111111111"
    pool2 = "0x2222222222222222222222222222222222222222"

    return [
        # 1. Success with Transfer logs
        # Hand-calculation:
        # gasUsed = 120,000, effectiveGasPrice = 25,000,000,000 (25 gwei)
        # gas_wei = 120,000 * 25,000,000,000 = 3,000,000,000,000,000 (3e15 wei)
        # result = "success"
        {
            "name": "success",
            "receipt": {
                "transactionHash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "status": "0x1",
                "gasUsed": hex(120_000),
                "effectiveGasPrice": hex(25_000_000_000),
                "logs": [
                    transfer_log(WETH_ADDR_LOWER, pool1, EXECUTOR, 1_000_000),
                    transfer_log(WETH_ADDR_LOWER, EXECUTOR, pool2, 800_000),
                ],
                "blockNumber": hex(100_001),
            },
            "expected_hand": {
                "result": "success",
                "gas_wei": 3_000_000_000_000_000,
            },
        },
        # 2. Revert (status 0)
        # Hand-calculation:
        # gasUsed = 75,000, effectiveGasPrice = 20,000,000,000 (20 gwei)
        # gas_wei = 75,000 * 20,000,000,000 = 1,500,000,000,000,000 (1.5e15 wei)
        # result = "revert"
        {
            "name": "revert",
            "receipt": {
                "transactionHash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "status": "0x0",
                "gasUsed": hex(75_000),
                "effectiveGasPrice": hex(20_000_000_000),
                "logs": [],
                "blockNumber": hex(100_002),
            },
            "expected_hand": {
                "result": "revert",
                "gas_wei": 1_500_000_000_000_000,
            },
        },
        # 3. Skipped onchain (status 1, ArbSkipped)
        # Hand-calculation:
        # gasUsed = 42,000, effectiveGasPrice = 20,000,000,000 (20 gwei)
        # gas_wei = 42,000 * 20,000,000,000 = 840,000,000,000,000 (8.4e14 wei)
        # result = "skipped_onchain"
        {
            "name": "skipped_onchain",
            "receipt": {
                "transactionHash": "0xcccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
                "status": "0x1",
                "gasUsed": hex(42_000),
                "effectiveGasPrice": hex(20_000_000_000),
                "logs": [arb_skipped_log(EXECUTOR)],
                "blockNumber": hex(100_003),
            },
            "expected_hand": {
                "result": "skipped_onchain",
                "gas_wei": 840_000_000_000_000,
            },
        },
        # 4. Out of Gas (status 0, gasUsed = gasLimit)
        # Hand-calculation:
        # gasUsed = 300,000, effectiveGasPrice = 30,000_000_000 (30 gwei)
        # gas_wei = 300,000 * 30,000,000,000 = 9,000,000,000,000,000 (9e15 wei)
        # result = "revert"
        {
            "name": "out_of_gas",
            "receipt": {
                "transactionHash": "0xdddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
                "status": "0x0",
                "gasUsed": hex(300_000),
                "effectiveGasPrice": hex(30_000_000_000),
                "logs": [],
                "blockNumber": hex(100_004),
            },
            "expected_hand": {
                "result": "revert",
                "gas_wei": 9_000_000_000_000_000,
            },
        },
        # 5. No Transfer (status 1, no transfer logs, single ArbExecuted)
        # Hand-calculation:
        # gasUsed = 50,000, effectiveGasPrice = 20,000_000_000 (20 gwei)
        # gas_wei = 50,000 * 20,000,000,000 = 1,000,000,000,000,000 (1e15 wei)
        # result = "success"
        {
            "name": "no_transfer",
            "receipt": {
                "transactionHash": "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
                "status": "0x1",
                "gasUsed": hex(50_000),
                "effectiveGasPrice": hex(20_000_000_000),
                "logs": [arb_executed_log(12345, USDC_ADDR, EXECUTOR)],
                "blockNumber": hex(100_005),
            },
            "expected_hand": {
                "result": "success",
                "gas_wei": 1_000_000_000_000_000,
            },
        },
        # 6. Multi Transfer (status 1, multiple transfers across multiple tokens)
        # Hand-calculation:
        # gasUsed = 180,000, effectiveGasPrice = 22,000,000,000 (22 gwei)
        # gas_wei = 180,000 * 22,000,000,000 = 3,960,000,000,000,000 (3.96e15 wei)
        # result = "success"
        {
            "name": "multi_transfer",
            "receipt": {
                "transactionHash": "0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
                "status": "0x1",
                "gasUsed": hex(180_000),
                "effectiveGasPrice": hex(22_000_000_000),
                "logs": [
                    transfer_log(WETH_ADDR_LOWER, pool1, EXECUTOR, 500),
                    transfer_log(WETH_ADDR_LOWER, EXECUTOR, pool2, 300),
                    transfer_log(USDC_ADDR, pool2, EXECUTOR, 1000),
                    transfer_log(USDC_ADDR, EXECUTOR, pool1, 1500),
                ],
                "blockNumber": hex(100_006),
            },
            "expected_hand": {
                "result": "success",
                "gas_wei": 3_960_000_000_000_000,
            },
        },
    ]

def settle_with_python(receipt: Dict[str, Any], executor: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cfg = GovernorConfig(
            live_trading_env_flag=True, live_trading_config_flag=True,
            max_borrow_wei_per_trade_by_asset={USDG_ADDR: 10**9, WETH_ADDR: 10**20},
            max_gas_wei_per_trade=10**18, max_gas_wei_per_day=10**19, max_loss_usd_per_day=1000.0,
            max_consecutive_failures=10, total_stop_loss_usd=5000.0,
            kill_switch_file=tmp_path / "kill", audit_log_path=tmp_path / "audit.jsonl", state_file=tmp_path / "state.json",
        )
        gov = Governor(cfg)
        led = ReceiptLedger(tmp_path / "ledger", gov, executor_address=executor)
        tx_hash = receipt["transactionHash"]
        led.register_order("order-1", gas_wei_estimate=10**16, worst_loss_usd=1.0, target_block=1)
        led.bind_tx("order-1", tx_hash, 1)

        sr = settle_order_receipt(led, receipt, eth_usd=ETH_USD)
        return {
            "result": sr.result,
            "gas_wei": sr.gas_wei,
        }

def main():
    if "--export-vectors" in sys.argv:
        vectors = get_test_vectors()
        print(json.dumps(vectors, indent=2))
        return

    if "--settle" in sys.argv:
        input_data = json.loads(sys.stdin.read())
        receipt = input_data["receipt"]
        executor = input_data.get("executor", EXECUTOR)
        res = settle_with_python(receipt, executor)
        print(json.dumps(res))
        return

    # Default self-test mode
    vectors = get_test_vectors()
    print(f"=== Verifying {len(vectors)} test vectors against Python settle_order_receipt ===")
    all_ok = True
    for v in vectors:
        name = v["name"]
        rcpt = v["receipt"]
        hand = v["expected_hand"]
        py_res = settle_with_python(rcpt, EXECUTOR)

        match_res = (py_res["result"] == hand["result"])
        match_gas = (py_res["gas_wei"] == hand["gas_wei"])
        ok = match_res and match_gas
        all_ok = all_ok and ok

        status_str = "PASS" if ok else "FAIL"
        print(f"[{status_str}] Scenario '{name}':")
        print(f"       Result: py='{py_res['result']}' expected='{hand['result']}' (match={match_res})")
        print(f"       GasWei: py={py_res['gas_wei']} expected={hand['gas_wei']} (match={match_gas})")

    if not all_ok:
        sys.exit(1)
    print("All Python settlement vectors matched hand-calculated expectations perfectly.")

if __name__ == "__main__":
    main()
