#!/usr/bin/env python3
"""tools/chain_census/t009_uniswapx_quoter_attest.py: Independent reproducible source-to-runtime attestation for UniswapX OrderQuoter.

Features:
  1. Extracts captured deployed runtime bytecode (3709 bytes), chain context (chain_id 4663, block hash,
     target quoter 0x00000000a3db63df9078cbf3df88b4cadd5a7f58) from deployment probe evidence.
  2. Parses Solidity CBOR metadata to extract compiler version (solc 0.8.30) and IPFS hash without external libraries.
  3. Probes local installed compiler (/Users/bendu/.local/bin/solc version 0.8.26) and calculates exact version deltas.
  4. Inspects supplied source dependencies (OrderQuoter.sol, IReactorCallback.sol, IReactor.sol, ReactorStructs.sol),
     records source SHA256 hashes, and mechanically discovers missing dependencies.
  5. Executes bounded standard JSON recompilation matrix (up to 8 configurations toggling optimizer runs and viaIR).
  6. Calculates raw and CBOR-stripped byte differences, lengths, and SHA256 deltas.
  7. Re-evaluates worker numeric verdicts independently and detects degenerate cases (e.g. n < 5 or zero denominators).
  8. Generates strictly dynamic, metric-driven verdicts without hardcoded conclusions or adjective substitutions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

DEFAULT_PROBE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json"
DEFAULT_QUOTER_SOURCES_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_quoter_sources"
DEFAULT_SOURCES_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources"
DEFAULT_WORKER_CENSUS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoter/order_quoter_census.json"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest"
DEFAULT_SOLC_PATH = "/Users/bendu/.local/bin/solc"

TARGET_QUOTER_ADDRESS = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58".lower()
TARGET_REACTOR_ADDRESS = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
TARGET_CHAIN_ID = 4663
TARGET_BLOCK_HASH = "0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269".lower()

# Minimal stub fixtures for missing dependencies when testing compilation matrix
STUB_FIXTURES = {
    "interfaces/IValidationCallback.sol": (
        "// SPDX-License-Identifier: GPL-2.0-or-later\n"
        "pragma solidity ^0.8.0;\n\n"
        "interface IValidationCallback {}\n"
    ),
    "solmate/src/tokens/ERC20.sol": (
        "// SPDX-License-Identifier: AGPL-3.0-only\n"
        "pragma solidity >=0.8.0;\n\n"
        "abstract contract ERC20 {}\n"
    ),
}


def parse_solidity_cbor(bytecode: bytes) -> Dict[str, Any]:
    """Parse Solidity CBOR metadata from the end of the bytecode without external dependencies."""
    if len(bytecode) < 2:
        return {"valid": False, "error": "Bytecode too short for CBOR length prefix", "cbor_length": 0}

    cbor_len = int.from_bytes(bytecode[-2:], "big")
    if cbor_len <= 0 or cbor_len + 2 > len(bytecode):
        return {
            "valid": False,
            "error": f"Invalid CBOR length header: {cbor_len} bytes vs total bytecode {len(bytecode)} bytes",
            "cbor_length": cbor_len,
        }

    cbor_bytes = bytecode[-2 - cbor_len : -2]
    stripped_code = bytecode[: -2 - cbor_len]

    parsed: Dict[str, Any] = {
        "valid": True,
        "cbor_length": cbor_len,
        "cbor_hex": cbor_bytes.hex(),
        "stripped_bytecode_bytes": len(stripped_code),
        "stripped_bytecode_sha256": hashlib.sha256(stripped_code).hexdigest(),
        "solc_version": None,
        "ipfs_hash": None,
        "bzzr_hash": None,
        "experimental": None,
    }

    # Search for known keys in Solidity CBOR
    # Key 'solc' (0x64 73 6f 6c 63) followed by 3 bytes string 0x43 XX YY ZZ (header len is 6)
    solc_idx = cbor_bytes.find(b"\x64solc\x43")
    if solc_idx != -1 and solc_idx + 9 <= len(cbor_bytes):
        v_bytes = cbor_bytes[solc_idx + 6 : solc_idx + 9]
        parsed["solc_version"] = f"{v_bytes[0]}.{v_bytes[1]}.{v_bytes[2]}"

    # Key 'ipfs' (0x64 69 70 66 73) followed by 0x58 0x22 (34 bytes byte string)
    ipfs_idx = cbor_bytes.find(b"\x64ipfs\x58\x22")
    if ipfs_idx != -1 and ipfs_idx + 41 <= len(cbor_bytes):
        parsed["ipfs_hash"] = cbor_bytes[ipfs_idx + 7 : ipfs_idx + 41].hex()

    # Key 'bzzr1' (0x65 62 7a 7a 72 31)
    bzzr_idx = cbor_bytes.find(b"\x65bzzr1\x58\x20")
    if bzzr_idx != -1 and bzzr_idx + 39 <= len(cbor_bytes):
        parsed["bzzr_hash"] = cbor_bytes[bzzr_idx + 7 : bzzr_idx + 39].hex()

    return parsed


def extract_runtime_from_probe(probe_data: Dict[str, Any]) -> Dict[str, Any]:
    """Extract captured quoter bytecode and RPC verification context from primary deployment probe."""
    calls = probe_data.get("calls", [])
    quoter_code_hex: Optional[str] = None
    quoter_call_meta: Optional[Dict[str, Any]] = None

    for call in calls:
        method = call.get("requested_method")
        params = call.get("requested_params", [])
        if method == "eth_getCode" and len(params) > 0:
            addr = str(params[0]).lower()
            if addr == TARGET_QUOTER_ADDRESS:
                raw_resp = call.get("raw_response", {})
                if isinstance(raw_resp, dict) and "result" in raw_resp:
                    quoter_code_hex = raw_resp["result"]
                    quoter_call_meta = {
                        "requested_params": params,
                        "started_epoch": call.get("started_epoch"),
                        "finished_epoch": call.get("finished_epoch"),
                    }
                    break

    if not quoter_code_hex:
        # Check code_observations fallback
        obs_list = probe_data.get("code_observations", [])
        for obs in obs_list:
            if obs.get("address", "").lower() == TARGET_QUOTER_ADDRESS:
                # If result is string or dict
                res = obs.get("result")
                if isinstance(res, str) and res.startswith("0x") and len(res) > 10:
                    quoter_code_hex = res
                    break

    if not quoter_code_hex:
        raise ValueError(f"Could not find eth_getCode record for target quoter {TARGET_QUOTER_ADDRESS} in probe calls")

    clean_hex = quoter_code_hex[2:] if quoter_code_hex.startswith("0x") else quoter_code_hex
    raw_bytes = bytes.fromhex(clean_hex)

    cbor_info = parse_solidity_cbor(raw_bytes)

    fixed_header = probe_data.get("fixed_header", {})

    return {
        "target_address": TARGET_QUOTER_ADDRESS,
        "target_reactor": TARGET_REACTOR_ADDRESS,
        "chain_id": TARGET_CHAIN_ID,
        "pinned_block_hash": TARGET_BLOCK_HASH,
        "fixed_header": {
            "number": fixed_header.get("number"),
            "hash": fixed_header.get("hash"),
            "timestamp": fixed_header.get("timestamp"),
            "baseFeePerGas": fixed_header.get("baseFeePerGas"),
        },
        "rpc_call_meta": quoter_call_meta,
        "raw_bytecode_hex_len": len(clean_hex),
        "raw_bytecode_bytes": len(raw_bytes),
        "raw_bytecode_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "cbor_metadata": cbor_info,
        "raw_bytes": raw_bytes,
    }


def probe_local_compiler(solc_path: str) -> Dict[str, Any]:
    """Inspect local solc compiler version and identity."""
    if not os.path.exists(solc_path):
        return {
            "available": False,
            "path": solc_path,
            "version": None,
            "commit": None,
            "raw_output": None,
            "error": f"solc binary does not exist at {solc_path}",
        }

    try:
        proc = subprocess.run([solc_path, "--version"], capture_output=True, text=True, check=True)
        out = proc.stdout.strip()
        version_match = re.search(r"Version:\s*([0-9]+\.[0-9]+\.[0-9]+)(\+commit\.[0-9a-fA-F]+)?", out)
        version_str = version_match.group(1) if version_match else None
        commit_str = version_match.group(2) if version_match and version_match.group(2) else None

        return {
            "available": True,
            "path": solc_path,
            "version": version_str,
            "commit": commit_str,
            "raw_output": out,
            "error": None,
        }
    except Exception as e:
        return {
            "available": False,
            "path": solc_path,
            "version": None,
            "commit": None,
            "raw_output": None,
            "error": str(e),
        }


def read_supplied_sources(quoter_dir: str, sources_dir: str) -> Tuple[Dict[str, str], Dict[str, Any], List[str]]:
    """Read supplied source files and extract imports to discover missing dependencies."""
    files_to_find = {
        "lens/OrderQuoter.sol": [
            os.path.join(quoter_dir, "OrderQuoter.sol"),
            os.path.join(sources_dir, "OrderQuoter.sol"),
        ],
        "interfaces/IReactorCallback.sol": [
            os.path.join(quoter_dir, "IReactorCallback.sol"),
            os.path.join(sources_dir, "IReactorCallback.sol"),
        ],
        "interfaces/IReactor.sol": [
            os.path.join(quoter_dir, "IReactor.sol"),
            os.path.join(sources_dir, "IReactor.sol"),
        ],
        "base/ReactorStructs.sol": [
            os.path.join(sources_dir, "ReactorStructs.sol"),
            os.path.join(quoter_dir, "ReactorStructs.sol"),
        ],
    }

    loaded_sources: Dict[str, str] = {}
    sources_meta: Dict[str, Any] = {}

    for virt_path, candidates in files_to_find.items():
        found = False
        for c in candidates:
            if os.path.exists(c):
                with open(c, "r", encoding="utf-8") as f:
                    content = f.read()
                loaded_sources[virt_path] = content
                sources_meta[virt_path] = {
                    "disk_path": c,
                    "bytes": len(content.encode("utf-8")),
                    "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                }
                found = True
                break
        if not found:
            sources_meta[virt_path] = {
                "disk_path": None,
                "bytes": 0,
                "sha256": None,
                "error": "File not found in supplied directories",
            }

    # Discover imported paths across loaded sources
    discovered_imports: set[str] = set()
    import_regex = re.compile(r'import\s+(?:\{[^}]+\}\s+from\s+)?["\']([^"\']+)["\'];')
    for virt_path, content in loaded_sources.items():
        base_dir = os.path.dirname(virt_path)
        for m in import_regex.finditer(content):
            imp = m.group(1)
            # Resolve relative import
            if imp.startswith("./") or imp.startswith("../"):
                norm = os.path.normpath(os.path.join(base_dir, imp))
            else:
                norm = imp
            discovered_imports.add(norm)

    missing_deps: List[str] = []
    for imp in sorted(discovered_imports):
        if imp not in loaded_sources:
            missing_deps.append(imp)

    return loaded_sources, sources_meta, missing_deps


def calculate_byte_diff(compiled_bytes: bytes, deployed_bytes: bytes) -> Dict[str, Any]:
    """Compute exact byte mismatch count, byte length delta, and prefix/suffix match metrics."""
    min_len = min(len(compiled_bytes), len(deployed_bytes))
    max_len = max(len(compiled_bytes), len(deployed_bytes))
    length_delta = len(compiled_bytes) - len(deployed_bytes)

    mismatch_count = 0
    first_diff_offset = None
    for i in range(min_len):
        if compiled_bytes[i] != deployed_bytes[i]:
            mismatch_count += 1
            if first_diff_offset is None:
                first_diff_offset = i

    # Remaining trailing bytes in length differences are considered mismatches
    trailing_mismatch = max_len - min_len
    total_mismatches = mismatch_count + trailing_mismatch

    is_exact_match = (length_delta == 0 and mismatch_count == 0)

    # Compute common prefix and suffix
    prefix_len = 0
    while prefix_len < min_len and compiled_bytes[prefix_len] == deployed_bytes[prefix_len]:
        prefix_len += 1

    suffix_len = 0
    while (
        suffix_len < min_len - prefix_len
        and compiled_bytes[len(compiled_bytes) - 1 - suffix_len] == deployed_bytes[len(deployed_bytes) - 1 - suffix_len]
    ):
        suffix_len += 1

    return {
        "exact_match": is_exact_match,
        "compiled_bytes": len(compiled_bytes),
        "deployed_bytes": len(deployed_bytes),
        "length_delta": length_delta,
        "mismatches_in_overlap": mismatch_count,
        "trailing_length_mismatch": trailing_mismatch,
        "total_mismatches": total_mismatches,
        "first_diff_offset": first_diff_offset if first_diff_offset is not None else (min_len if length_delta != 0 else -1),
        "common_prefix_bytes": prefix_len,
        "common_suffix_bytes": suffix_len,
    }


def run_solc_matrix(
    solc_path: str,
    sources: Dict[str, str],
    deployed_raw: bytes,
    deployed_stripped: bytes,
) -> List[Dict[str, Any]]:
    """Execute bounded compiler matrix (up to 8 configs toggling optimizer and viaIR)."""
    # 8-config bounded matrix
    matrix_configs = [
        {"cfg_id": "cfg1_noopt_ir0", "optimizer_enabled": False, "runs": 200, "via_ir": False},
        {"cfg_id": "cfg2_opt200_ir0", "optimizer_enabled": True, "runs": 200, "via_ir": False},
        {"cfg_id": "cfg3_opt1000_ir0", "optimizer_enabled": True, "runs": 1000, "via_ir": False},
        {"cfg_id": "cfg4_opt10000_ir0", "optimizer_enabled": True, "runs": 10000, "via_ir": False},
        {"cfg_id": "cfg5_noopt_ir1", "optimizer_enabled": False, "runs": 200, "via_ir": True},
        {"cfg_id": "cfg6_opt200_ir1", "optimizer_enabled": True, "runs": 200, "via_ir": True},
        {"cfg_id": "cfg7_opt1000_ir1", "optimizer_enabled": True, "runs": 1000, "via_ir": True},
        {"cfg_id": "cfg8_opt10000_ir1", "optimizer_enabled": True, "runs": 10000, "via_ir": True},
    ]

    results: List[Dict[str, Any]] = []

    for cfg in matrix_configs:
        std_input = {
            "language": "Solidity",
            "sources": {k: {"content": v} for k, v in sources.items()},
            "settings": {
                "optimizer": {
                    "enabled": cfg["optimizer_enabled"],
                    "runs": cfg["runs"],
                },
                "viaIR": cfg["via_ir"],
                "outputSelection": {
                    "*": {
                        "*": ["abi", "evm.bytecode", "evm.deployedBytecode", "metadata"]
                    }
                },
            },
        }

        input_json_bytes = json.dumps(std_input).encode("utf-8")
        input_sha256 = hashlib.sha256(input_json_bytes).hexdigest()

        try:
            proc = subprocess.run(
                [solc_path, "--standard-json"],
                input=input_json_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            raw_stdout = proc.stdout.decode("utf-8", errors="replace")
            raw_stderr = proc.stderr.decode("utf-8", errors="replace")
            exit_code = proc.returncode

            resp = json.loads(raw_stdout) if raw_stdout.strip() else {}
            errors = resp.get("errors", [])
            has_fatal_errors = any(e.get("severity") == "error" for e in errors)

            contracts = resp.get("contracts", {})
            order_quoter_data = (
                contracts.get("lens/OrderQuoter.sol", {}).get("OrderQuoter")
                or contracts.get("OrderQuoter.sol", {}).get("OrderQuoter")
            )

            if order_quoter_data and not has_fatal_errors:
                evm_info = order_quoter_data.get("evm", {})
                deployed_bytecode_obj = evm_info.get("deployedBytecode", {}).get("object", "")
                link_refs = evm_info.get("deployedBytecode", {}).get("linkReferences", {})
                immutable_refs = evm_info.get("deployedBytecode", {}).get("immutableReferences", {})

                compiled_raw_bytes = bytes.fromhex(deployed_bytecode_obj) if deployed_bytecode_obj else b""
                compiled_cbor = parse_solidity_cbor(compiled_raw_bytes)

                cbor_len = compiled_cbor.get("cbor_length", 0)
                if compiled_cbor.get("valid", False) and cbor_len > 0:
                    compiled_stripped_bytes = compiled_raw_bytes[: -2 - cbor_len]
                else:
                    compiled_stripped_bytes = compiled_raw_bytes

                raw_diff = calculate_byte_diff(compiled_raw_bytes, deployed_raw)
                stripped_diff = calculate_byte_diff(compiled_stripped_bytes, deployed_stripped)

                results.append({
                    "cfg_id": cfg["cfg_id"],
                    "optimizer_enabled": cfg["optimizer_enabled"],
                    "runs": cfg["runs"],
                    "via_ir": cfg["via_ir"],
                    "standard_input_sha256": input_sha256,
                    "exit_code": exit_code,
                    "compiler_stderr_bytes": len(raw_stderr),
                    "compiler_errors_count": len(errors),
                    "compilation_success": True,
                    "binary_empty": len(compiled_raw_bytes) == 0,
                    "has_link_references": len(link_refs) > 0,
                    "link_references": link_refs,
                    "has_immutable_references": len(immutable_refs) > 0,
                    "immutable_references": immutable_refs,
                    "compiled_raw_length": len(compiled_raw_bytes),
                    "compiled_raw_sha256": hashlib.sha256(compiled_raw_bytes).hexdigest(),
                    "compiled_cbor_info": compiled_cbor,
                    "raw_comparison": raw_diff,
                    "stripped_comparison": stripped_diff,
                })
            else:
                error_messages = [e.get("formattedMessage", e.get("message", "")) for e in errors]
                results.append({
                    "cfg_id": cfg["cfg_id"],
                    "optimizer_enabled": cfg["optimizer_enabled"],
                    "runs": cfg["runs"],
                    "via_ir": cfg["via_ir"],
                    "standard_input_sha256": input_sha256,
                    "exit_code": exit_code,
                    "compiler_stderr_bytes": len(raw_stderr),
                    "compiler_errors_count": len(errors),
                    "compilation_success": False,
                    "binary_empty": True,
                    "error_summary": error_messages[:3],
                    "raw_comparison": {
                        "exact_match": False,
                        "compiled_bytes": 0,
                        "deployed_bytes": len(deployed_raw),
                        "length_delta": -len(deployed_raw),
                        "total_mismatches": len(deployed_raw),
                    },
                    "stripped_comparison": {
                        "exact_match": False,
                        "compiled_bytes": 0,
                        "deployed_bytes": len(deployed_stripped),
                        "length_delta": -len(deployed_stripped),
                        "total_mismatches": len(deployed_stripped),
                    },
                })
        except Exception as e:
            results.append({
                "cfg_id": cfg["cfg_id"],
                "optimizer_enabled": cfg["optimizer_enabled"],
                "runs": cfg["runs"],
                "via_ir": cfg["via_ir"],
                "standard_input_sha256": input_sha256,
                "exit_code": -1,
                "compiler_stderr_bytes": 0,
                "compiler_errors_count": 1,
                "compilation_success": False,
                "binary_empty": True,
                "error_summary": [str(e)],
                "raw_comparison": {
                    "exact_match": False,
                    "compiled_bytes": 0,
                    "deployed_bytes": len(deployed_raw),
                    "length_delta": -len(deployed_raw),
                    "total_mismatches": len(deployed_raw),
                },
                "stripped_comparison": {
                    "exact_match": False,
                    "compiled_bytes": 0,
                    "deployed_bytes": len(deployed_stripped),
                    "length_delta": -len(deployed_stripped),
                    "total_mismatches": len(deployed_stripped),
                },
            })

    return results


def reevaluate_worker_census(worker_census_path: str) -> Dict[str, Any]:
    """Independently re-evaluate worker verdicts and flag degeneracy (n < 5 or zero denominators)."""
    if not os.path.exists(worker_census_path):
        return {
            "census_path": worker_census_path,
            "status": "FILE_NOT_FOUND",
            "is_degenerate": True,
            "degeneracy_reason": "worker census file missing",
            "worker_verdict_verified": False,
            "total_orders": 0,
            "successful_encodings": 0,
            "failed_encodings": 0,
            "success_rate": 0.0,
            "failure_rate": 0.0,
        }

    try:
        with open(worker_census_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        metrics = data.get("metrics", {})
        total_orders = int(metrics.get("total_orders", 0))
        successful = int(metrics.get("successful_encodings", 0))
        failed = int(metrics.get("failed_encodings", 0))

        # Check degeneracy
        min_sample = int(metrics.get("min_sample_size", 5))
        if total_orders == 0:
            return {
                "census_path": worker_census_path,
                "status": "DEGENERATE_ZERO_SAMPLE",
                "is_degenerate": True,
                "degeneracy_reason": "total_orders is 0 (zero denominator)",
                "worker_verdict_verified": False,
                "total_orders": 0,
                "successful_encodings": successful,
                "failed_encodings": failed,
                "success_rate": 0.0,
                "failure_rate": 0.0,
            }

        if total_orders < min_sample:
            return {
                "census_path": worker_census_path,
                "status": "DEGENERATE_SMALL_SAMPLE",
                "is_degenerate": True,
                "degeneracy_reason": f"total_orders {total_orders} < min_sample_size {min_sample}",
                "worker_verdict_verified": False,
                "total_orders": total_orders,
                "successful_encodings": successful,
                "failed_encodings": failed,
                "success_rate": successful / total_orders,
                "failure_rate": failed / total_orders,
            }

        calc_success_rate = successful / total_orders
        calc_failure_rate = failed / total_orders

        reported_success_rate = float(metrics.get("success_rate", -1.0))
        rate_diff = abs(calc_success_rate - reported_success_rate)

        # Verified numeric claim
        is_verified = (rate_diff < 1e-6 and (successful + failed == total_orders))

        return {
            "census_path": worker_census_path,
            "status": "VALID_NUMERIC_EVALUATION" if is_verified else "METRIC_RECOMPUTE_MISMATCH",
            "is_degenerate": False,
            "degeneracy_reason": None,
            "worker_verdict_verified": is_verified,
            "total_orders": total_orders,
            "successful_encodings": successful,
            "failed_encodings": failed,
            "success_rate": calc_success_rate,
            "failure_rate": calc_failure_rate,
            "rate_delta_vs_worker": rate_diff,
            "sourcify_status": data.get("sourcify_rh_quoter_status", "UNKNOWN"),
        }
    except Exception as e:
        return {
            "census_path": worker_census_path,
            "status": "DEGENERATE_PARSE_ERROR",
            "is_degenerate": True,
            "degeneracy_reason": f"JSON parse error: {str(e)}",
            "worker_verdict_verified": False,
            "total_orders": 0,
            "successful_encodings": 0,
            "failed_encodings": 0,
            "success_rate": 0.0,
            "failure_rate": 0.0,
        }


def assemble_attestation_verdict(
    runtime_info: Dict[str, Any],
    compiler_info: Dict[str, Any],
    missing_deps: List[str],
    supplied_matrix: List[Dict[str, Any]],
    fixture_matrix: List[Dict[str, Any]],
    worker_eval: Dict[str, Any],
) -> Dict[str, Any]:
    """Dynamically assemble verdicts based solely on variables, counts, and deltas."""
    cbor_meta = runtime_info.get("cbor_metadata", {})
    chain_solc = cbor_meta.get("solc_version")
    local_solc = compiler_info.get("version")

    # Version comparison
    version_match = (chain_solc is not None and local_solc is not None and chain_solc == local_solc)
    version_delta_patch = None
    if chain_solc and local_solc:
        try:
            chain_parts = [int(x) for x in chain_solc.split(".")]
            local_parts = [int(x) for x in local_solc.split(".")]
            if len(chain_parts) == 3 and len(local_parts) == 3:
                version_delta_patch = local_parts[2] - chain_parts[2]
        except Exception:
            pass

    # Exact matches count in matrices
    supplied_exact_raw = sum(1 for m in supplied_matrix if m.get("raw_comparison", {}).get("exact_match", False))
    supplied_exact_stripped = sum(1 for m in supplied_matrix if m.get("stripped_comparison", {}).get("exact_match", False))
    fixture_exact_raw = sum(1 for m in fixture_matrix if m.get("raw_comparison", {}).get("exact_match", False))
    fixture_exact_stripped = sum(1 for m in fixture_matrix if m.get("stripped_comparison", {}).get("exact_match", False))

    has_missing_deps = len(missing_deps) > 0
    supplied_compilation_successes = sum(1 for m in supplied_matrix if m.get("compilation_success", False))
    fixture_compilation_successes = sum(1 for m in fixture_matrix if m.get("compilation_success", False))

    # Determine verdict code
    if supplied_exact_raw > 0:
        verdict_code = "VERIFIED_EXACT_RAW_MATCH"
    elif supplied_exact_stripped > 0:
        verdict_code = "VERIFIED_STRIPPED_MATCH_METADATA_MISMATCH"
    elif fixture_exact_raw > 0:
        verdict_code = "FIXTURE_EXACT_RAW_MATCH"
    elif fixture_exact_stripped > 0:
        verdict_code = "FIXTURE_STRIPPED_MATCH_METADATA_MISMATCH"
    elif has_missing_deps and not version_match:
        verdict_code = "MISMATCH_COMPILER_AND_DEPENDENCIES"
    elif has_missing_deps:
        verdict_code = "MISSING_OFFICIAL_DEPENDENCIES"
    elif not version_match:
        verdict_code = "COMPILER_VERSION_MISMATCH"
    else:
        verdict_code = "BYTECODE_MISMATCH_ALL_CONFIGS"

    # Assemble verdict sentences dynamically from variables
    text_parts = [
        f"Attestation verdict: code={verdict_code}.",
        f"Chain deployed runtime: bytes={runtime_info['raw_bytecode_bytes']}, cbor_solc={chain_solc}.",
        f"Local compiler: path={compiler_info['path']}, version={local_solc}, patch_delta={version_delta_patch}.",
        f"Supplied sources: missing_dependencies_count={len(missing_deps)} (items: {missing_deps}).",
        f"Supplied matrix (8 configs): successful_compiles={supplied_compilation_successes}/8, exact_raw_matches={supplied_exact_raw}/8, exact_stripped_matches={supplied_exact_stripped}/8.",
        f"Injected fixture matrix (8 configs): successful_compiles={fixture_compilation_successes}/8, exact_raw_matches={fixture_exact_raw}/8, exact_stripped_matches={fixture_exact_stripped}/8.",
        f"Worker re-evaluation: status={worker_eval['status']}, is_degenerate={worker_eval['is_degenerate']}, orders_n={worker_eval['total_orders']}, verified={worker_eval['worker_verdict_verified']}.",
    ]

    return {
        "verdict_code": verdict_code,
        "verdict_text": " ".join(text_parts),
        "version_match": version_match,
        "chain_compiler_version": chain_solc,
        "local_compiler_version": local_solc,
        "compiler_version_patch_delta": version_delta_patch,
        "missing_dependencies_count": len(missing_deps),
        "missing_dependencies": missing_deps,
        "supplied_compilation_successes": supplied_compilation_successes,
        "supplied_exact_raw_matches": supplied_exact_raw,
        "supplied_exact_stripped_matches": supplied_exact_stripped,
        "fixture_compilation_successes": fixture_compilation_successes,
        "fixture_exact_raw_matches": fixture_exact_raw,
        "fixture_exact_stripped_matches": fixture_exact_stripped,
        "sourcify_status": worker_eval.get("sourcify_status", "UNKNOWN"),
        "source_pin_guarantee": "HEAD_PROVE_ONLY_NO_FUTURE_UPGRADE_GUARANTEE",
    }


def execute_attestation(
    probe_path: str = DEFAULT_PROBE_PATH,
    quoter_sources_dir: str = DEFAULT_QUOTER_SOURCES_DIR,
    sources_dir: str = DEFAULT_SOURCES_DIR,
    worker_census_path: str = DEFAULT_WORKER_CENSUS_PATH,
    solc_path: str = DEFAULT_SOLC_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """Execute complete independent attestation pipeline and output all artifacts."""
    # 1. Read deployment probe evidence
    if not os.path.exists(probe_path):
        raise FileNotFoundError(f"Primary deployment probe file not found: {probe_path}")

    with open(probe_path, "r", encoding="utf-8") as f:
        probe_data = json.load(f)

    runtime_info = extract_runtime_from_probe(probe_data)
    deployed_raw = runtime_info["raw_bytes"]
    cbor_meta = runtime_info["cbor_metadata"]
    cbor_len = cbor_meta.get("cbor_length", 0)
    deployed_stripped = deployed_raw[: -2 - cbor_len] if cbor_meta.get("valid", False) else deployed_raw

    # 2. Probe local compiler
    compiler_info = probe_local_compiler(solc_path)

    # 3. Read supplied sources
    supplied_sources, sources_meta, missing_deps = read_supplied_sources(quoter_sources_dir, sources_dir)

    # 4. Strict supplied-only compilation matrix
    supplied_matrix = run_solc_matrix(solc_path, supplied_sources, deployed_raw, deployed_stripped)

    # 5. Injected fixture compilation matrix
    injected_sources = dict(supplied_sources)
    injected_sources.update(STUB_FIXTURES)
    fixture_matrix = run_solc_matrix(solc_path, injected_sources, deployed_raw, deployed_stripped)

    # 6. Worker census re-evaluation
    worker_eval = reevaluate_worker_census(worker_census_path)

    # 7. Verdict assembly
    verdict_data = assemble_attestation_verdict(
        runtime_info=runtime_info,
        compiler_info=compiler_info,
        missing_deps=missing_deps,
        supplied_matrix=supplied_matrix,
        fixture_matrix=fixture_matrix,
        worker_eval=worker_eval,
    )

    # Prepare outputs
    # Remove raw_bytes before serialization
    runtime_serializable = dict(runtime_info)
    runtime_serializable.pop("raw_bytes", None)

    full_report = {
        "census_target": "UniswapX_OrderQuoter_Attestation",
        "runtime_context": runtime_serializable,
        "compiler_probed": compiler_info,
        "sources_inspected": sources_meta,
        "missing_dependencies": missing_deps,
        "worker_census_reevaluation": worker_eval,
        "attestation_verdict": verdict_data,
    }

    matrix_report = {
        "census_target": "UniswapX_OrderQuoter_Matrix_Recompilation",
        "runtime_context": {
            "raw_bytecode_bytes": runtime_info["raw_bytecode_bytes"],
            "raw_bytecode_sha256": runtime_info["raw_bytecode_sha256"],
            "cbor_solc_version": cbor_meta.get("solc_version"),
            "stripped_bytecode_bytes": len(deployed_stripped),
            "stripped_bytecode_sha256": hashlib.sha256(deployed_stripped).hexdigest(),
        },
        "supplied_only_matrix": supplied_matrix,
        "injected_fixture_matrix": fixture_matrix,
    }

    missing_deps_report = {
        "census_target": "UniswapX_OrderQuoter_Missing_Dependencies",
        "missing_dependencies_count": len(missing_deps),
        "missing_dependencies": missing_deps,
        "injected_fixture_keys": list(STUB_FIXTURES.keys()),
        "status": "DEPENDENCIES_UNRESOLVED_WITHOUT_FIXTURES" if missing_deps else "ALL_DEPENDENCIES_RESOLVED",
    }

    # Ensure output directory exists and write artifacts
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "quoter_attestation_report.json")
    matrix_path = os.path.join(out_dir, "matrix_recompilation.json")
    missing_path = os.path.join(out_dir, "missing_dependencies_report.json")

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(full_report, f, indent=2)
    with open(matrix_path, "w", encoding="utf-8") as f:
        json.dump(matrix_report, f, indent=2)
    with open(missing_path, "w", encoding="utf-8") as f:
        json.dump(missing_deps_report, f, indent=2)

    return {
        "report_path": report_path,
        "matrix_path": matrix_path,
        "missing_path": missing_path,
        "full_report": full_report,
        "matrix_report": matrix_report,
        "missing_report": missing_deps_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="UniswapX OrderQuoter independent source-to-runtime attestation")
    parser.add_argument("--probe-path", default=DEFAULT_PROBE_PATH, help="Path to primary deployment probe JSON")
    parser.add_argument("--quoter-sources-dir", default=DEFAULT_QUOTER_SOURCES_DIR, help="Path to quoter sources dir")
    parser.add_argument("--sources-dir", default=DEFAULT_SOURCES_DIR, help="Path to primary sources dir")
    parser.add_argument("--worker-census-path", default=DEFAULT_WORKER_CENSUS_PATH, help="Path to worker census JSON")
    parser.add_argument("--solc-path", default=DEFAULT_SOLC_PATH, help="Path to local solc binary")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="Path to output directory")

    args = parser.parse_args()

    try:
        out = execute_attestation(
            probe_path=args.probe_path,
            quoter_sources_dir=args.quoter_sources_dir,
            sources_dir=args.sources_dir,
            worker_census_path=args.worker_census_path,
            solc_path=args.solc_path,
            out_dir=args.out_dir,
        )
        verdict = out["full_report"]["attestation_verdict"]
        print(f"[STATUS] {verdict['verdict_code']}")
        print(f"[SUMMARY] {verdict['verdict_text']}")
        print(f"[ARTIFACTS] Written to {args.out_dir}")
        sys.exit(0)
    except Exception as e:
        print(f"[FATAL_ERROR] {str(e)}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
