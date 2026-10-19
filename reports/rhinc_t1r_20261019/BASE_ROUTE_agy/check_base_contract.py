#!/usr/bin/env python3
"""Base MorphoLiquidator Contract Readonly Verification Script.

Inspects deployed contract 0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF on Base (Chain ID 8453).
Collects on-chain bytecode, queries immutable getters (owner, morpho),
verifies deployment receipt and block, compares against local artifact bytecode with immutable masking,
and records all RPC calls into rpc_log.jsonl.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from eth_utils import keccak, to_checksum_address

HERE = Path(__file__).resolve().parent
RPC_LOG_PATH = HERE / "rpc_log.jsonl"
OUT_JSON_PATH = HERE / "contract_verification.json"

CONTRACT_ADDRESS = "0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF"
DEPLOY_TX_HASH = "0xbc26fa6d6d8337ca5ef5162220e5d02167ebcf681a25e4f2bca95d808bff7374"
EXPECTED_DEPLOY_BLOCK = 52512453
EXPECTED_OWNER = "0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3"
EXPECTED_MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"

ARTIFACT_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r9-fnCWSC/tools/base_liq/out/MorphoLiquidator.sol/MorphoLiquidator.json")

RPC_ENDPOINTS = [
    {"url": "https://base-rpc.publicnode.com", "min_interval": 0.25},
    {"url": "https://gateway.tenderly.co/public/base", "min_interval": 0.35},
    {"url": "https://mainnet.base.org", "min_interval": 0.30},
]

class RpcClient:
    def __init__(self, endpoints: List[Dict[str, Any]], log_path: Path):
        self.endpoints = endpoints
        self.log_path = log_path
        self.last_used = {ep["url"]: 0.0 for ep in endpoints}
        self.ep_index = 0
        self.total_requests = 0

    def _wait_for_slot(self, ep: Dict[str, Any]) -> None:
        min_int = ep.get("min_interval", 0.25)
        now = time.time()
        elapsed = now - self.last_used[ep["url"]]
        if elapsed < min_int:
            time.sleep(min_int - elapsed)
        self.last_used[ep["url"]] = time.time()

    def call(self, method: str, params: list, max_retries: int = 5) -> Any:
        attempts = 0
        last_err = None

        while attempts < max_retries:
            ep = self.endpoints[self.ep_index % len(self.endpoints)]
            self.ep_index += 1
            self._wait_for_slot(ep)
            self.total_requests += 1

            payload = {
                "jsonrpc": "2.0",
                "id": self.total_requests,
                "method": method,
                "params": params,
            }
            req_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                ep["url"],
                data=req_data,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "BaseContractAudit/1.0",
                },
            )

            t0 = time.time()
            ts_iso = datetime.now(timezone.utc).isoformat()
            try:
                with urllib.request.urlopen(req, timeout=12) as resp:
                    raw_resp = resp.read().decode("utf-8")
                elapsed_ms = int((time.time() - t0) * 1000)
                parsed = json.loads(raw_resp)

                # Log RPC call
                with open(self.log_path, "a", encoding="utf-8") as f:
                    log_entry = {
                        "ts": ts_iso,
                        "endpoint": ep["url"],
                        "method": method,
                        "params": params,
                        "elapsed_ms": elapsed_ms,
                        "status_code": 200,
                        "has_result": "result" in parsed,
                        "has_error": "error" in parsed,
                    }
                    f.write(json.dumps(log_entry) + "\n")

                if "error" in parsed:
                    err_msg = parsed["error"].get("message", "unknown error")
                    raise RuntimeError(f"RPC error from {ep['url']}: {err_msg}")

                return parsed.get("result")

            except Exception as exc:
                elapsed_ms = int((time.time() - t0) * 1000)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    log_entry = {
                        "ts": ts_iso,
                        "endpoint": ep["url"],
                        "method": method,
                        "params": params,
                        "elapsed_ms": elapsed_ms,
                        "error": str(exc),
                    }
                    f.write(json.dumps(log_entry) + "\n")
                last_err = exc
                attempts += 1
                time.sleep(0.5 * attempts)

        raise RuntimeError(f"All RPC attempts failed for {method}: {last_err}")


def main():
    print(f"Starting Base contract inspection for {CONTRACT_ADDRESS}...")
    if RPC_LOG_PATH.exists():
        # Clear or keep? User says '只新建文件', let's append or write freshly for this run
        pass

    client = RpcClient(RPC_ENDPOINTS, RPC_LOG_PATH)

    # 1. Chain ID
    chain_id_hex = client.call("eth_chainId", [])
    chain_id = int(chain_id_hex, 16)
    print(f"Connected chainId: {chain_id} (hex: {chain_id_hex})")
    assert chain_id == 8453, f"Expected chainId 8453, got {chain_id}"

    # 2. Get code
    code_hex = client.call("eth_getCode", [CONTRACT_ADDRESS, "latest"])
    if not code_hex or code_hex == "0x":
        raise RuntimeError(f"No bytecode found at {CONTRACT_ADDRESS}")

    code_bytes = bytes.fromhex(code_hex.removeprefix("0x"))
    code_len = len(code_bytes)
    code_keccak = "0x" + keccak(code_bytes).hex()
    code_sha256 = hashlib.sha256(code_bytes).hexdigest()

    print(f"On-chain code length: {code_len} bytes")
    print(f"On-chain keccak256: {code_keccak}")
    print(f"On-chain raw sha256: {code_sha256}")

    # 3. Call owner() (selector: 0x8da5cb5b)
    owner_call_res = client.call("eth_call", [{"to": CONTRACT_ADDRESS, "data": "0x8da5cb5b"}, "latest"])
    owner_address = to_checksum_address("0x" + owner_call_res[-40:])
    print(f"Contract owner(): {owner_address} (match expected: {owner_address.lower() == EXPECTED_OWNER.lower()})")

    # 4. Call morpho() (selector: 0xd8fbc833)
    morpho_call_res = client.call("eth_call", [{"to": CONTRACT_ADDRESS, "data": "0xd8fbc833"}, "latest"])
    morpho_address = to_checksum_address("0x" + morpho_call_res[-40:])
    print(f"Contract morpho(): {morpho_address} (match expected: {morpho_address.lower() == EXPECTED_MORPHO.lower()})")

    # 5. Check deployment transaction receipt
    tx_receipt = client.call("eth_getTransactionReceipt", [DEPLOY_TX_HASH])
    deploy_block = int(tx_receipt["blockNumber"], 16)
    deploy_status = int(tx_receipt["status"], 16)
    deploy_contract = to_checksum_address(tx_receipt["contractAddress"])
    gas_used = int(tx_receipt["gasUsed"], 16)

    print(f"Deploy Tx Block: {deploy_block} (expected: {EXPECTED_DEPLOY_BLOCK})")
    print(f"Deploy Tx Status: {deploy_status} (1=Success)")
    print(f"Deploy Tx ContractAddress: {deploy_contract}")
    print(f"Deploy Gas Used: {gas_used}")

    # 6. Artifact comparison
    artifact_matched = False
    masked_runtime_sha256 = None
    expected_masked_sha256 = None
    immutable_refs = {}

    if ARTIFACT_PATH.exists():
        with open(ARTIFACT_PATH, "r", encoding="utf-8") as f:
            art = json.load(f)

        deployed_hex = art["deployedBytecode"]["object"].removeprefix("0x")
        artifact_bytes = bytearray.fromhex(deployed_hex)
        onchain_masked = bytearray(code_bytes)

        immutable_refs = art["deployedBytecode"].get("immutableReferences", {})
        print(f"Artifact deployedBytecode length: {len(artifact_bytes)} bytes")
        print(f"Artifact immutable references found: {len(immutable_refs)} slots")

        # Mask immutable references on both bytearrays
        for ref_id, refs in immutable_refs.items():
            for ref in refs:
                start = int(ref["start"])
                length = int(ref["length"])
                artifact_bytes[start : start + length] = b"\x00" * length
                onchain_masked[start : start + length] = b"\x00" * length

        expected_masked_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
        masked_runtime_sha256 = hashlib.sha256(onchain_masked).hexdigest()

        artifact_matched = (expected_masked_sha256 == masked_runtime_sha256)
        print(f"Artifact masked runtime SHA256: {expected_masked_sha256}")
        print(f"On-chain masked runtime SHA256: {masked_runtime_sha256}")
        print(f"Masked runtime match: {artifact_matched}")
    else:
        print(f"Artifact not found at {ARTIFACT_PATH}")

    result_summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": chain_id,
        "contract_address": CONTRACT_ADDRESS,
        "deploy_tx": DEPLOY_TX_HASH,
        "deploy_block": deploy_block,
        "deploy_status": deploy_status,
        "owner": owner_address,
        "morpho": morpho_address,
        "code_bytes_length": code_len,
        "code_keccak256": code_keccak,
        "code_sha256_raw": code_sha256,
        "masked_runtime_sha256": masked_runtime_sha256,
        "expected_masked_runtime_sha256": expected_masked_sha256,
        "artifact_matched": artifact_matched,
        "immutable_references_count": len(immutable_refs),
    }

    with open(OUT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(result_summary, f, indent=2)

    print("\nVerification finished successfully. Summary saved to contract_verification.json")

if __name__ == "__main__":
    main()
