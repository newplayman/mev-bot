"""Offline-only, unsigned LiqWsNet deployment/funding/launch review plan."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from eth_abi import encode

from .intent import CHAIN_ID

PINNED_ARTIFACT_SHA256 = "a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa"
PINNED_ABI_SHA256 = "a784f6fcda63a1001253313440f2e3a38c3a37d7d7dcb97feffa99f01b54b726"
PINNED_RUNTIME_SHA256 = "3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f"
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ENV_RE = re.compile(r"^\$\{([A-Z][A-Z0-9_]*)\}$")


def _resolve(value: Any) -> tuple[Any, str | None]:
    if not isinstance(value, str):
        return value, None
    match = ENV_RE.fullmatch(value)
    if not match:
        return value, None
    name = match.group(1)
    resolved = os.environ.get(name)
    return (resolved, None) if resolved is not None else (None, name)


def _positive_int(value: Any, label: str, unresolved: list[str]) -> int | None:
    resolved, missing = _resolve(value)
    if missing:
        unresolved.append(f"{label}=${{{missing}}}")
        return None
    if type(resolved) is bool:
        raise ValueError(f"{label} must be a positive integer or ${{ENV_NAME}} reference")
    try:
        result = int(resolved)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a positive integer or ${{ENV_NAME}} reference")
    if result <= 0:
        raise ValueError(f"{label} must be positive")
    return result


def _address(value: Any, label: str, unresolved: list[str]) -> str | None:
    resolved, missing = _resolve(value)
    if missing:
        unresolved.append(f"{label}=${{{missing}}}")
        return None
    if not isinstance(resolved, str) or not ADDRESS_RE.fullmatch(resolved):
        raise ValueError(f"{label} must be a 20-byte address or ${{ENV_NAME}} reference")
    return resolved.lower()


def _load_pinned_artifact(path: Path) -> tuple[str, str, str, int]:
    raw = path.read_bytes()
    artifact_hash = hashlib.sha256(raw).hexdigest()
    if artifact_hash != PINNED_ARTIFACT_SHA256:
        raise ValueError("Foundry artifact SHA-256 differs from reviewed frozen artifact")
    artifact = json.loads(raw)
    abi = artifact.get("abi")
    canonical_abi = json.dumps(abi, separators=(",", ":"), sort_keys=True).encode()
    abi_hash = hashlib.sha256(canonical_abi).hexdigest()
    if abi_hash != PINNED_ABI_SHA256:
        raise ValueError("Foundry artifact ABI hash differs from reviewed ABI")
    constructors = [item for item in abi if item.get("type") == "constructor"]
    if len(constructors) != 1 or [item.get("type") for item in constructors[0].get("inputs", [])] != ["address", "address[]"]:
        raise ValueError("reviewed constructor ABI must be (address,address[])")
    creation = artifact.get("bytecode", {}).get("object", "").removeprefix("0x")
    runtime = artifact.get("deployedBytecode", {}).get("object", "").removeprefix("0x")
    if not creation or not runtime or artifact.get("bytecode", {}).get("linkReferences"):
        raise ValueError("Foundry artifact creation/runtime bytecode missing or link references unresolved")
    creation_bytes, runtime_bytes = bytes.fromhex(creation), bytes.fromhex(runtime)
    runtime_hash = hashlib.sha256(runtime_bytes).hexdigest()
    if runtime_hash != PINNED_RUNTIME_SHA256:
        raise ValueError("Foundry deployed runtime hash differs from reviewed pin")
    return artifact_hash, abi_hash, creation, len(runtime_bytes)


def build_plan(config: dict[str, Any], artifact_path: Path) -> dict[str, Any]:
    if config.get("chain_id") != CHAIN_ID:
        raise ValueError(f"chain_id must be {CHAIN_ID}")
    executors = config.get("executors")
    if not isinstance(executors, list) or not 1 <= len(executors) <= 3:
        raise ValueError("constructor requires 1-3 executor addresses")
    k = config.get("max_event_attempts")
    if type(k) is not int or not 1 <= k <= 3:
        raise ValueError("K/max_event_attempts must be an integer in 1..3")
    daily = config.get("daily_gas_budget_usd")
    if type(daily) not in (int, float) or daily <= 0 or daily > 2:
        raise ValueError("daily gas budget must be >0 and <= USD 2 model/real limit")
    basis = config.get("budget_basis")
    if basis not in ("MODEL_USDG_USD_1", "USD_REFERENCE"):
        raise ValueError("budget_basis must explicitly select MODEL_USDG_USD_1 or USD_REFERENCE")
    unresolved: list[str] = []
    liquidate_gas_limit = _positive_int(config.get("gas_limit_max"), "liquidate_gas_limit_max", unresolved)
    liquidate_gas_price = _positive_int(config.get("max_gas_price_wei"), "liquidate_max_gas_price_wei", unresolved)
    deploy_gas_limit = _positive_int(config.get("deployment_gas_limit_max"), "deployment_gas_limit_max", unresolved)
    deploy_gas_price = _positive_int(config.get("deployment_max_gas_price_wei"), "deployment_max_gas_price_wei", unresolved)
    artifact_hash, abi_hash, creation_bytecode, runtime_len = _load_pinned_artifact(artifact_path)
    if config.get("artifact_sha256") != artifact_hash or config.get("abi_sha256") != abi_hash:
        raise ValueError("configured artifact/ABI hashes do not match reviewed frozen artifact")
    if config.get("runtime_sha256") != PINNED_RUNTIME_SHA256:
        raise ValueError("configured runtime hash does not match reviewed deployed runtime")
    if config.get("nonce_policy") != "fetch_pending_per_eoa_at_runtime":
        raise ValueError("nonce_policy must fetch pending nonce independently per EOA at runtime")
    stop, missing_stop = _resolve(config.get("live_stop"))
    if missing_stop:
        unresolved.append(f"live_stop=${{{missing_stop}}}")
    if not missing_stop and (not isinstance(stop, str) or not stop):
        raise ValueError("live_stop must be an explicit path/reference")
    stop_label = f"${{{missing_stop}}}" if missing_stop else stop
    owner = _address(config.get("owner"), "owner", unresolved)
    executor_addresses = [_address(value, f"executors[{i}]", unresolved) for i, value in enumerate(executors)]
    if owner == "0x" + "0" * 40 or any(value == "0x" + "0" * 40 for value in executor_addresses if value):
        raise ValueError("owner/executors cannot be the zero address")
    concrete = [value for value in executor_addresses if value is not None]
    if len(concrete) != len(set(concrete)):
        raise ValueError("executor addresses must be unique")
    deployment = config.get("deployment", {})
    deployer = _address(deployment.get("deployer"), "deployer", unresolved)
    contract = _address(deployment.get("contract_address"), "contract_address", unresolved)
    initcode = None
    if owner and all(executor_addresses):
        constructor_args = encode(["address", "address[]"], [owner, executor_addresses]).hex()
        initcode = "0x" + creation_bytecode + constructor_args
    funding_sender = _address(config.get("funding_sender"), "funding_sender", unresolved)
    executor_funding = config.get("executor_funding", [])
    if not isinstance(executor_funding, list) or len(executor_funding) != len(executors):
        raise ValueError("executor_funding must allocate native ETH once per constructor executor")
    funding_intents = []
    for i, item in enumerate(executor_funding):
        if not isinstance(item, dict):
            raise ValueError(f"executor_funding[{i}] must be an object")
        recipient = _address(item.get("recipient"), f"executor_funding[{i}].recipient", unresolved)
        if recipient and executor_addresses[i] and recipient != executor_addresses[i]:
            raise ValueError(f"executor_funding[{i}] recipient must match constructor executor")
        amount = _positive_int(item.get("amount_wei"), f"executor_funding[{i}].amount_wei", unresolved)
        funding_intents.append({"from": funding_sender, "to": recipient, "value_wei": amount, "data": "0x",
                                "asset": "native ETH", "broadcast": False})
    funding_total_wei = (sum(item["value_wei"] for item in funding_intents)
                         if all(item["value_wei"] is not None for item in funding_intents) else None)
    return {
        "status": "OFFLINE_REVIEW_ONLY" if not unresolved else "OFFLINE_REVIEW_INCOMPLETE",
        "chain_id": CHAIN_ID,
        "deployment": {"deployer": deployer, "contract_address": contract,
                       "constructor_args": {"owner": owner, "executors": executor_addresses},
                       "unsigned_initcode": initcode,
                       "initcode_sha256": hashlib.sha256(bytes.fromhex(initcode[2:])).hexdigest() if initcode else None,
                       "foundry_artifact_sha256": artifact_hash, "abi_sha256": abi_hash,
                       "runtime_sha256": PINNED_RUNTIME_SHA256, "runtime_bytes": runtime_len,
                       "gas_limit_max": deploy_gas_limit, "max_gas_price_wei": deploy_gas_price,
                       "worst_case_native_gas_wei": deploy_gas_limit * deploy_gas_price if deploy_gas_limit and deploy_gas_price else None,
                       "gas_estimate_status": "USER_CONFIGURED_CAP_NOT_SIMULATED",
                       "broadcast": False},
        "funding_intents": funding_intents,
        "executor_funding_total_wei": funding_total_wei,
        "usdg_funding_required": 0,
        "usdg_funding_note": "LiqWsNet route is self-funded; do not pre-fund USDG",
        "balance_nonce_preflight": {"status": "NOT_RUN", "required_for": ["deployer", "funding_sender", "owner", "each executor"],
                                  "read_balance_and_pending_nonce_independently": True},
        "launch": {"max_event_attempts_K": k, "daily_gas_budget_usd": daily,
                   "budget_basis": basis, "liquidate_gas_limit_max": liquidate_gas_limit,
                   "liquidate_max_gas_price_wei": liquidate_gas_price,
                   "liquidate_worst_case_native_gas_wei": liquidate_gas_limit * liquidate_gas_price if liquidate_gas_limit and liquidate_gas_price else None,
                   "nonce_policy": "fetch_pending_per_eoa_at_runtime", "live_stop_reference": stop_label,
                   "broadcast": False},
        "owner_executor_permissions": {"owner": ["setExecutor", "transferOwnership", "sweep"],
                                       "executor": ["liquidate"], "chain_state_verified": False,
                                       "profits_retained_in_contract": True,
                                       "owner_can_sweep_all_token_balances": True},
        "unresolved_env_refs": unresolved, "unsigned_only": True, "network_access": False,
        "live_readiness": "NOT_READY_PENDING_C2_VERIFIED_POOL_AND_LEVEL1_APPROVAL",
        "real_mode": "LEGACY_CLI_REAL_HARD_REFUSED; user operator path remains externally approval-gated",
        "actual_usd_profit": "UNKNOWN; model values remain separate",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--artifact", required=True, type=Path,
                        help="read-only pinned Foundry artifact; no RPC or signing")
    args = parser.parse_args()
    try:
        config = json.loads(args.plan.read_text(encoding="utf-8"))
        result = build_plan(config, args.artifact)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(json.dumps({"status": "NOT_ACCEPTED", "reason": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
