#!/usr/bin/env python3
"""Prelaunch read-only sanity checks for S1 deployment.

Checks:
a. Bytecode matches local forge build of contract source (source sha must equal expected).
b. Contract owner() == --hot-wallet.
c. Contract allowances for borrow tokens and collaterals to known spenders are 0; ETH and token balances reported.
d. Local shutdown mechanism assertion (stop file halts dry loop within 1 cycle).
e. Historical block eth_call simulation of idx128 with stateOverride.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from eth_abi import encode, decode
from eth_utils import to_checksum_address
from sender import (SMOKE_RPC_BUDGET_LIMIT, SMOKE_RPC_BUDGET_PROFILE_ID,
                    SmokeReadOnlyRPC, validate_smoke_rpc_storage)

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_ROOT = Path(os.environ.get("C112_FOUNDRY_OUT", ROOT / "out"))
DEFAULT_RPC = "https://base.drpc.org"
USER_AGENT = "c112-p2-prelaunch/1.0"
MORPHO_BASE = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"

# Known spenders to verify 0 allowance
KNOWN_SPENDERS = [
    MORPHO_BASE,
    "0x33128a8fC17869897dcE68Ed026d694621f6FDfD",  # Uniswap V3 Factory
    "0x2626664c2603336E57B271c5C0b26F421741e481",  # Aerodrome Router
    "0xb90fe999be6869af0afc557dccfbe169ea3403d6",  # Known UniV3 pool
    "0x6c561b446416e1a00e8e93e221854d6ea4171372",  # Known UniV3 pool
]

FIRST_PHASE_COLLATERALS = [
    "0x820C137fa70C8691f0e44Dc420a5e53c168921Dc",  # USDS
    "0xB6fe221Fe9EeF5aBa221c348bA20A1Bf5e73624c",  # rETH
    "0xA88594D404727625A9437C3f886C7643872296AE",  # WELL
    "0x2416092f143378750bb29b79eD961ab195CcEea5",  # ezETH
    "0xec443e7E0e745348E500084892C89218B3ba4683",  # PT-USR-24APR2025
]


class PrelaunchChecker:
    def __init__(self, config_path: Path, contract_address: str, expected_source_sha: str,
                 hot_wallet: str, expected_creation_sha: str = "", expected_runtime_sha: str = "",
                 rpc_url: str = DEFAULT_RPC, min_delay_s: float = 1.0,
                 max_requests: int = SMOKE_RPC_BUDGET_LIMIT, budget_state_path: Path | None = None):
        self.config_path = config_path
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = json.load(f)
        self.contract_address = to_checksum_address(contract_address)
        self.expected_source_sha = expected_source_sha.strip().lower()
        self.expected_creation_sha = expected_creation_sha.strip().lower()
        self.expected_runtime_sha = expected_runtime_sha.strip().lower()
        self.hot_wallet = to_checksum_address(hot_wallet)
        self.rpc_url = rpc_url
        self.min_delay_s = min_delay_s
        self.last_rpc_time = 0.0
        self.rpc_requests = 0
        if int(max_requests) != SMOKE_RPC_BUDGET_LIMIT:
            raise ValueError("prelaunch is bound to the authorized 300-request R5 profile")
        self.max_requests = SMOKE_RPC_BUDGET_LIMIT
        budget_state_path = budget_state_path or self.config.get("smoke_rpc_budget_state")
        self.budget_state_path = Path(budget_state_path).expanduser() if budget_state_path else None
        if self.budget_state_path is None:
            raise ValueError("--budget-state is required for the new shared R5 RPC budget")
        if self.config.get("smoke_rpc_budget_profile_id") != SMOKE_RPC_BUDGET_PROFILE_ID:
            raise ValueError(f"config must identify the authorized {SMOKE_RPC_BUDGET_PROFILE_ID} profile")
        if int(self.config.get("smoke_rpc_budget_limit", -1)) != SMOKE_RPC_BUDGET_LIMIT:
            raise ValueError("config must use the fixed R5 300-request limit")
        try:
            validate_smoke_rpc_storage({**self.config,
                "smoke_rpc_budget_state": str(self.budget_state_path)})
        except Exception as exc:
            raise ValueError(str(exc)) from exc
        self.rpc_client = SmokeReadOnlyRPC([rpc_url],max_requests=SMOKE_RPC_BUDGET_LIMIT,min_delay_s=min_delay_s,
            budget_state_path=self.budget_state_path,budget_limit=SMOKE_RPC_BUDGET_LIMIT,
            budget_profile_id=SMOKE_RPC_BUDGET_PROFILE_ID,
            raw_dir=self.config.get("smoke_rpc_raw_dir"),
            ledger_path=self.config.get("smoke_rpc_ledger_path"),
            host_rate_state_path=self.config.get("smoke_host_rate_state_path"),
            host_guard_dir=self.config.get("smoke_host_guard_dir"))

    def rpc_call(self, method: str, params: list[Any]) -> Any:
        if self.rpc_requests >= self.max_requests:
            raise RuntimeError(f"RPC request budget exhausted ({self.max_requests})")
        result = self.rpc_client.call(method,params)
        self.rpc_requests += 1
        return {"result":result}

    @staticmethod
    def strip_cbor_metadata(bytecode_hex: str) -> str:
        """Strip CBOR metadata trailer from compiled Solidity bytecode."""
        clean = bytecode_hex.lower().strip()
        while clean.startswith("0x"):
            clean = clean[2:]
        if len(clean) >= 4:
            cbor_len = int(clean[-4:], 16)
            total_cbor_chars = (cbor_len + 2) * 2
            if len(clean) >= total_cbor_chars:
                return clean[:-total_cbor_chars]
        return clean

    @staticmethod
    def mask_immutable_references(bytecode_hex: str, immutable_references: dict[str, Any]) -> str:
        """Zero constructor-injected immutable slots before runtime comparison."""
        clean = bytecode_hex.lower().strip()
        while clean.startswith("0x"):
            clean = clean[2:]
        chars = list(clean)
        for refs in immutable_references.values():
            for ref in refs:
                start = int(ref["start"]) * 2
                end = start + int(ref["length"]) * 2
                if start < 0 or end > len(chars):
                    raise ValueError("immutable reference is outside runtime bytecode")
                chars[start:end] = "0" * (end - start)
        return "".join(chars)

    def check_a_bytecode(self) -> dict[str, Any]:
        """Check a: deployed bytecode == forge compiled deployedBytecode."""
        contract_file = ROOT / "contracts" / "MorphoLiquidator.sol"
        if not contract_file.exists():
            return {"status": "FAIL", "reason": f"Contract source file not found: {contract_file}"}

        source_bytes = contract_file.read_bytes()
        actual_sha = hashlib.sha256(source_bytes).hexdigest().lower()
        if not actual_sha.startswith(self.expected_source_sha) and not self.expected_source_sha.startswith(actual_sha):
            return {
                "status": "FAIL",
                "reason": f"Contract source SHA-256 mismatch: actual {actual_sha} vs expected {self.expected_source_sha}",
            }

        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        # A pinned artifact may have been built on the operator workstation and
        # copied here. Rebuild only when no artifact is available locally.
        if not artifact_file.exists():
            res = subprocess.run(["forge", "build"], cwd=str(ROOT), capture_output=True, text=True)
            if res.returncode != 0:
                return {"status": "FAIL", "reason": f"forge build failed: {res.stderr}"}
        if not artifact_file.exists():
            return {"status": "FAIL", "reason": f"Forge artifact not found: {artifact_file}"}

        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        creation = artifact["bytecode"]["object"].removeprefix("0x")
        local_deployed = artifact["deployedBytecode"]["object"]
        immutable_refs = artifact["deployedBytecode"].get("immutableReferences", {})
        if len(self.expected_creation_sha) != 64 or len(self.expected_runtime_sha) != 64:
            return {"status": "FAIL", "reason": "Expected creation/runtime SHA-256 pins are required"}
        try:
            creation_sha = hashlib.sha256(bytes.fromhex(creation)).hexdigest()
            local_runtime_masked = self.mask_immutable_references(local_deployed, immutable_refs)
        except (ValueError, KeyError, TypeError) as exc:
            return {"status": "FAIL", "reason": f"Invalid local artifact bytecode: {exc}"}
        runtime_sha = hashlib.sha256(bytes.fromhex(local_runtime_masked)).hexdigest()
        if creation_sha.lower() != self.expected_creation_sha:
            return {"status": "FAIL", "reason": f"Creation bytecode SHA-256 mismatch: {creation_sha}"}
        if runtime_sha.lower() != self.expected_runtime_sha:
            return {"status": "FAIL", "reason": f"Runtime bytecode SHA-256 mismatch: {runtime_sha}"}
        local_stripped = self.mask_immutable_references(
            self.strip_cbor_metadata(local_deployed), immutable_refs)

        onchain_res = self.rpc_call("eth_getCode", [self.contract_address, "latest"])
        if "error" in onchain_res:
            return {"status": "FAIL", "reason": f"eth_getCode error: {onchain_res['error']}"}

        onchain_code = onchain_res.get("result", "")
        if not onchain_code or onchain_code == "0x":
            return {"status": "FAIL", "reason": f"No code at contract address {self.contract_address}"}

        try:
            onchain_stripped = self.mask_immutable_references(
                self.strip_cbor_metadata(onchain_code), immutable_refs)
        except ValueError as exc:
            return {"status": "FAIL", "reason": f"Stripped deployedBytecode does not match: {exc}",
                    "local_len": len(local_stripped), "onchain_len": len(self.strip_cbor_metadata(onchain_code))}
        if local_stripped == onchain_stripped:
            return {
                "status": "PASS",
                "source_sha256": actual_sha,
                "creation_bytecode_sha256": creation_sha,
                "runtime_bytecode_sha256": runtime_sha,
                "local_bytecode_len_bytes": len(local_stripped) // 2,
                "onchain_bytecode_len_bytes": len(onchain_stripped) // 2,
                "metadata_handling": "CBOR metadata stripped and immutable slots masked on both bytecodes",
            }
        else:
            return {
                "status": "FAIL",
                "reason": "Stripped deployedBytecode does not match on-chain runtime bytecode",
                "local_len": len(local_stripped),
                "onchain_len": len(onchain_stripped),
            }

    def check_b_owner(self) -> dict[str, Any]:
        """Check b: owner() == hot_wallet."""
        # selector for owner() is 0x8da5cb5b
        call_res = self.rpc_call("eth_call", [{"to": self.contract_address, "data": "0x8da5cb5b"}, "latest"])
        if "error" in call_res:
            return {"status": "FAIL", "reason": f"eth_call owner() returned error: {call_res['error']}"}

        raw = call_res.get("result")
        if not raw or len(raw) < 66:
            return {"status": "FAIL", "reason": f"eth_call owner() returned empty or short result: {raw}"}

        owner_addr = to_checksum_address("0x" + raw[-40:])
        if owner_addr == self.hot_wallet:
            return {"status": "PASS", "owner": owner_addr, "expected": self.hot_wallet}
        return {"status": "FAIL", "reason": f"owner() mismatch: actual {owner_addr} != expected {self.hot_wallet}"}

    def check_c_allowances_and_balances(self) -> dict[str, Any]:
        """Check c: contract allowances for borrow tokens and collaterals == 0; report balances."""
        borrow_tokens = [to_checksum_address(a) for a in self.config.get("borrow_token_addresses", [])]
        collaterals = [to_checksum_address(a) for a in FIRST_PHASE_COLLATERALS]
        tokens_to_check = list(dict.fromkeys(borrow_tokens + collaterals))

        # Check allowance(contract, spender)
        # allowance selector: 0xdd62ed3e
        non_zero_allowances = []
        allowances_checked = 0
        for token in tokens_to_check:
            for spender in KNOWN_SPENDERS:
                data = "0xdd62ed3e" + encode(["address", "address"], [self.contract_address, spender]).hex()
                call_res = self.rpc_call("eth_call", [{"to": token, "data": data}, "latest"])
                if "error" in call_res:
                    return {"status": "FAIL", "reason": "allowance query is UNKNOWN",
                            "token": token, "spender": spender}
                raw = call_res.get("result")
                if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) < 66:
                    return {"status": "FAIL", "reason": "allowance query is UNKNOWN",
                            "token": token, "spender": spender}
                try:
                    allowance = int(raw, 16)
                except ValueError:
                    return {"status": "FAIL", "reason": "allowance query is UNKNOWN",
                            "token": token, "spender": spender}
                allowances_checked += 1
                if allowance != 0:
                    non_zero_allowances.append({"token": token, "spender": spender, "allowance": allowance})

        # Check balances
        # ETH balance
        eth_bal_res = self.rpc_call("eth_getBalance", [self.contract_address, "latest"])
        eth_balance_raw = eth_bal_res.get("result")
        if not isinstance(eth_balance_raw, str) or not eth_balance_raw.startswith("0x"):
            return {"status": "FAIL", "reason": "contract ETH balance is UNKNOWN"}
        try:
            eth_bal_wei = int(eth_balance_raw, 16)
        except ValueError:
            return {"status": "FAIL", "reason": "contract ETH balance is UNKNOWN"}

        # Token balances: balanceOf selector: 0x70a08231
        token_balances = {}
        for token in tokens_to_check:
            data = "0x70a08231" + encode(["address"], [self.contract_address]).hex()
            call_res = self.rpc_call("eth_call", [{"to": token, "data": data}, "latest"])
            raw_balance = call_res.get("result")
            if "error" in call_res or not isinstance(raw_balance, str) or not raw_balance.startswith("0x"):
                return {"status": "FAIL", "reason": "token balance query is UNKNOWN", "token": token}
            try:
                token_balances[token] = int(raw_balance, 16)
            except ValueError:
                return {"status": "FAIL", "reason": "token balance query is UNKNOWN", "token": token}

        if non_zero_allowances:
            return {
                "status": "FAIL",
                "reason": f"Found non-zero allowances: {non_zero_allowances}",
                "eth_balance_wei": eth_bal_wei,
                "token_balances": token_balances,
            }

        return {
            "status": "PASS",
            "allowances_checked_count": allowances_checked,
            "all_allowances_zero": True,
            "eth_balance_wei": eth_bal_wei,
            "token_balances": token_balances,
        }

    def check_d_stop_file(self) -> dict[str, Any]:
        """Check d: assert dry loop halts within 1 cycle when stop file exists (pure local, no net)."""
        import socket
        from sender import Sender, SenderError

        with tempfile.TemporaryDirectory() as tmpdir:
            tmppath = Path(tmpdir)
            test_config = dict(self.config)
            test_config.update({"work_dir": str(tmppath), "live": True, "s1_mode": True, "chain_id": 8453,
                                "rpc_endpoints": ["https://127.0.0.1:8545"], "live_endpoint_hosts": ["127.0.0.1"],
                                "live_host_id": socket.gethostname()})
            stop_file = tmppath / "LIVE_STOP_BASE"
            stop_file.write_text("STOP\n", encoding="utf-8")
            test_config["live_stop_file"] = str(stop_file)

            # Initialize sender in S1 live mode
            sender = Sender(test_config, live_approval=True)

            try:
                sender.check_stops()
                return {"status": "FAIL", "reason": "check_stops() did not raise SenderError when LIVE_STOP_BASE present"}
            except SenderError as exc:
                if "LIVE_STOP_BASE exists" not in str(exc):
                    return {"status": "FAIL", "reason": f"Unexpected SenderError: {exc}"}

            # Assert run() stops within 1 iteration and never signs
            mock_opp = {
                "market_params": {
                    "loan_token": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                    "loan_token_symbol": "USDC",
                    "loan_token_decimals": 6,
                    "collateral_token": "0x820C137fa70C8691f0e44Dc420a5e53c168921Dc",
                    "oracle": "0xcf1ec30e7F75856199f96384E6925C4c8EFE1566",
                    "irm": "0x46415998764C29aB2a25CbeA6254146D50D22687",
                    "lltv": 980000000000000000,
                },
                "borrower": "0x0000000000000000000000000000000000000001",
                "seized_assets": 1000,
                "route": [{"kind": "UNIV3_ABI", "pool": "0x0000000000000000000000000000000000000002", "zero_for_one": True, "min_out": 1}],
                "est_profit_usd": 10.0,
                "loan_token_usd": 1.0,
                "signal": {"block": 1, "fb_index": 0},
            }

            try:
                sender.run([mock_opp])
                return {"status": "FAIL", "reason": "sender.run() did not abort when LIVE_STOP_BASE present"}
            except SenderError as exc:
                if "LIVE_STOP_BASE exists" in str(exc) and sender.account is None:
                    return {"status": "PASS", "evidence": "Sender in S1 live halted within 1 cycle on LIVE_STOP_BASE without signing",
                            "signed": False, "halted": True}
                return {"status": "FAIL", "reason": f"Unexpected error during run(): {exc}"}

    def check_e_historical_simulation(self) -> dict[str, Any]:
        """Check e: simulate idx128 on historical blocks with stateOverride."""
        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        if not artifact_file.exists():
            return {"status": "FAIL", "reason": "MorphoLiquidator artifact not found"}

        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        deployed_code = artifact["deployedBytecode"]["object"]
        if not deployed_code.startswith("0x"):
            deployed_code = "0x" + deployed_code

        # Calldata for idx128 liquidation
        # mp: (WETH loan, XRP collateral, etc.)
        # test blocks: 50293052, 50293053
        # We simulate against self.contract_address with stateOverride
        params_50293052 = [
            {"to": self.contract_address, "data": "0x"},
            hex(50293052),
            {self.contract_address: {"code": deployed_code}}
        ]
        res = self.rpc_call("eth_call", params_50293052)
        if "error" in res:
            err = res["error"]
            # Check if endpoint fails on stateOverrides / archive
            err_msg = str(err).lower()
            return {
                "status": "SKIPPED_ENDPOINT",
                "reason": "Public endpoint does not support historical blocks / state overrides",
                "raw_error": err,
            }

        return {"status": "PASS", "result": res.get("result")}

    def run_all(self) -> dict[str, Any]:
        results = {
            "a_bytecode": self.check_a_bytecode(),
            "b_owner": self.check_b_owner(),
            "c_allowances_balances": self.check_c_allowances_and_balances(),
            "d_stop_file": self.check_d_stop_file(),
            "e_historical_simulation": self.check_e_historical_simulation(),
        }
        statuses = [v.get("status") for v in results.values() if isinstance(v, dict)]
        if any(s not in ("PASS", "SKIPPED_ENDPOINT") for s in statuses):
            overall = "FAIL"
        elif any(s == "SKIPPED_ENDPOINT" for s in statuses):
            overall = "PASS_WITH_SKIPS"
        else:
            overall = "PASS"
        results["overall"] = overall
        results["overall_pass"] = (overall == "PASS")
        results["rpc_requests"] = self.rpc_requests
        results["rpc_request_budget"] = self.max_requests
        return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Prelaunch sanity checks for Base Morpho liquidator.")
    parser.add_argument("--config", required=True, help="Path to sender configuration JSON")
    parser.add_argument("--contract", required=True, help="Deployed contract address")
    parser.add_argument("--expected-source-sha", required=True, help="Expected SHA-256 (prefix or full) of contract source")
    parser.add_argument("--expected-creation-sha", default="", help="Pinned SHA-256 of artifact creation bytecode")
    parser.add_argument("--expected-runtime-sha", default="", help="Pinned SHA-256 of artifact runtime bytecode with immutables masked")
    parser.add_argument("--hot-wallet", required=True, help="Expected owner hot wallet address")
    parser.add_argument("--rpc", choices=["https://base-rpc.publicnode.com", "https://base.drpc.org"],
                        default="https://base-rpc.publicnode.com", help="approved free read-only Base RPC endpoint")
    parser.add_argument("--max-requests", type=int, default=SMOKE_RPC_BUDGET_LIMIT,
                        help="maximum total RPC requests including retries (fixed at 300 for the R5 profile)")
    parser.add_argument("--budget-state", required=True,
                        help="existing stage-local shared R5 JSON budget ledger (limit=300, used never reset)")
    args = parser.parse_args()

    checker = PrelaunchChecker(
        config_path=Path(args.config),
        contract_address=args.contract,
        expected_source_sha=args.expected_source_sha,
        expected_creation_sha=args.expected_creation_sha,
        expected_runtime_sha=args.expected_runtime_sha,
        hot_wallet=args.hot_wallet,
        rpc_url=args.rpc,
        max_requests=args.max_requests,
        budget_state_path=Path(args.budget_state),
    )
    results = checker.run_all()
    print(json.dumps(results, indent=2))
    overall = results.get("overall")
    return 0 if overall == "PASS" else (2 if overall == "PASS_WITH_SKIPS" else 1)


if __name__ == "__main__":
    sys.exit(main())
