"""Build constructor-equivalent local state override from a pinned Foundry artifact."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from Crypto.Hash import keccak
from .intent import FUNCTION_SIGNATURE, function_selector

PINNED_ARTIFACT_SHA256 = "e0d8e111327b240799038a2e8123f03afbb3f6ac590814d6ad13abfc4fcd6ad4"


class StateOverrideError(RuntimeError):
    pass


def _storage_key(label: str, slot: int) -> str:
    return f"0x{slot:064x}"


def _mapping_slot(address: str, slot: int) -> str:
    if len(address) != 42 or not address.startswith("0x"):
        raise StateOverrideError("executor is not a 20-byte address")
    packed = bytes.fromhex(address[2:].lower().rjust(64, "0")) + slot.to_bytes(32, "big")
    return "0x" + keccak.new(digest_bits=256, data=packed).hexdigest()


def build_state_override(artifact_path: Path, executor_address: str,
                         owner_address: str, executor_addresses: list[str],
                         expected_artifact_sha256: str = PINNED_ARTIFACT_SHA256) -> dict[str, Any]:
    try:
        raw_artifact = artifact_path.read_bytes()
    except OSError as exc:
        raise StateOverrideError("reviewed Foundry artifact is unavailable") from exc
    artifact_hash = hashlib.sha256(raw_artifact).hexdigest()
    if expected_artifact_sha256 and artifact_hash.lower() != expected_artifact_sha256.lower():
        raise StateOverrideError("Foundry artifact SHA-256 does not match reviewed version")
    try:
        artifact = json.loads(raw_artifact)
        deployed = artifact["deployedBytecode"]
        runtime = "0x" + deployed["object"].removeprefix("0x")
        layout = artifact["storageLayout"]
        storage = layout["storage"]
        types = layout["types"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise StateOverrideError("Foundry artifact lacks deployed bytecode/storage layout") from exc
    if len(runtime) <= 2 or len(runtime) % 2 or not all(ch in "0123456789abcdefABCDEFx" for ch in runtime):
        raise StateOverrideError("Foundry runtime bytecode is malformed")
    if deployed.get("linkReferences"):
        raise StateOverrideError("linked runtime bytecode is not accepted")
    if deployed.get("immutableReferences"):
        raise StateOverrideError("runtime has unexpected immutable references")
    method_selector = artifact.get("methodIdentifiers", {}).get(FUNCTION_SIGNATURE)
    if method_selector != function_selector()[2:]:
        raise StateOverrideError("Foundry artifact liquidate ABI does not match timer calldata")
    entries = {item["label"]: item for item in storage}
    try:
        owner_item = entries["owner"]
        executor_item = entries["executors"]
        count_item = entries["executorCount"]
        lock_item = entries["_entered"]
        executor_type = types[executor_item["type"]]
    except (KeyError, TypeError) as exc:
        raise StateOverrideError("storage layout lacks required owner/executor/lock fields") from exc
    if types[owner_item["type"]].get("label") != "address":
        raise StateOverrideError("owner field is not an address")
    if executor_type.get("encoding") != "mapping" or types[executor_type.get("key", "")].get("label") != "address" or types[executor_type.get("value", "")].get("label") != "bool":
        raise StateOverrideError("executors field is not mapping(address => bool)")
    if "uint256" not in types[count_item["type"]].get("label", "") or "uint256" not in types[lock_item["type"]].get("label", ""):
        raise StateOverrideError("executorCount and _entered must use uint256 storage")
    if not 1 <= len(executor_addresses) <= 3 or len({e.lower() for e in executor_addresses}) != len(executor_addresses):
        raise StateOverrideError("one to three unique temporary executors are required")
    state_diff: dict[str, str] = {}
    for address in (owner_address, *executor_addresses):
        if len(address) != 42 or not address.startswith("0x"):
            raise StateOverrideError("owner or executor is not a 20-byte address")
        int(address[2:], 16)
    for item in storage:
        if types[item["type"]].get("encoding") == "mapping":
            continue
        state_diff[_storage_key(item["label"], int(item["slot"], 0))] = "0x" + "0" * 64
    state_diff[_storage_key("owner", int(owner_item["slot"], 0))] = "0x" + owner_address[2:].lower().rjust(64, "0")
    state_diff[_storage_key("executorCount", int(count_item["slot"], 0))] = "0x" + f"{len(executor_addresses):064x}"
    state_diff[_storage_key("_entered", int(lock_item["slot"], 0))] = "0x" + f"{1:064x}"
    mapping_root = int(executor_item["slot"], 0)
    for address in executor_addresses:
        state_diff[_mapping_slot(address, mapping_root)] = "0x" + f"{1:064x}"
    code_hash = "0x" + keccak.new(digest_bits=256,
                                  data=bytes.fromhex(runtime[2:])).hexdigest()
    return {"artifact_sha256": artifact_hash, "runtime_code": runtime.lower(),
            "runtime_code_hash": code_hash, "owner": owner_address.lower(),
            "executors": [e.lower() for e in executor_addresses],
            "state_override": {executor_address.lower(): {"code": runtime.lower(),
                                                            "stateDiff": state_diff}}}
