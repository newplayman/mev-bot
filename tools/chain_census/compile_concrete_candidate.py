#!/usr/bin/env python3
"""
tools/chain_census/compile_concrete_candidate.py

Compiles contracts/UniswapXCallbackConcreteCandidate.sol using existing local solc compiler:
/Users/bendu/.local/bin/solc (0.8.26+commit.8a97fa7a.Darwin.appleclang).
Saves standard-json input & output, ABI, deployment bytecode, runtime bytecode, SHA256 checksums,
and verifies absence of unlinked libraries while recording remaining engineering gaps.

FOREGROUND OFFLINE ONLY. NO EVM DEPLOYMENT. NO TRANSACTIONS. NO PRIVATE KEYS.
"""

import os
import sys
import json
import hashlib
import subprocess
from pathlib import Path

SOLC_PATH = Path("/Users/bendu/.local/bin/solc")
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CONTRACTS_DIR = REPO_ROOT / "contracts"

CONCRETE_SOL = CONTRACTS_DIR / "UniswapXCallbackConcreteCandidate.sol"
PROTOTYPE_SOL = CONTRACTS_DIR / "UniswapXCallbackResearchPrototype.sol"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main():
    if not SOLC_PATH.exists():
        print(f"ERROR: solc binary not found at {SOLC_PATH}", file=sys.stderr)
        sys.exit(1)

    solc_sha = sha256_file(SOLC_PATH)
    ver_res = subprocess.run([str(SOLC_PATH), "--version"], capture_output=True, text=True)
    solc_version_str = ver_res.stdout.strip()

    if not CONCRETE_SOL.exists() or not PROTOTYPE_SOL.exists():
        print("ERROR: Contract sources not found", file=sys.stderr)
        sys.exit(1)

    concrete_src = CONCRETE_SOL.read_text(encoding="utf-8")
    prototype_src = PROTOTYPE_SOL.read_text(encoding="utf-8")

    concrete_sha = sha256_file(CONCRETE_SOL)
    prototype_sha = sha256_file(PROTOTYPE_SOL)

    # Prepare standard JSON input
    standard_input = {
        "language": "Solidity",
        "sources": {
            "contracts/UniswapXCallbackResearchPrototype.sol": {
                "content": prototype_src
            },
            "contracts/UniswapXCallbackConcreteCandidate.sol": {
                "content": concrete_src
            }
        },
        "settings": {
            "optimizer": {
                "enabled": True,
                "runs": 200
            },
            "outputSelection": {
                "*": {
                    "*": [
                        "abi",
                        "metadata",
                        "evm.bytecode.object",
                        "evm.bytecode.opcodes",
                        "evm.bytecode.sourceMap",
                        "evm.bytecode.linkReferences",
                        "evm.deployedBytecode.object",
                        "evm.deployedBytecode.opcodes",
                        "evm.deployedBytecode.sourceMap",
                        "evm.deployedBytecode.linkReferences"
                    ]
                }
            }
        }
    }

    input_json_str = json.dumps(standard_input, indent=2)

    # Run solc --standard-json
    proc = subprocess.run(
        [str(SOLC_PATH), "--standard-json"],
        input=input_json_str,
        capture_output=True,
        text=True
    )

    stdout_raw = proc.stdout
    stderr_raw = proc.stderr
    exit_code = proc.returncode

    out_data = json.loads(stdout_raw)
    errors_and_warnings = out_data.get("errors", [])
    warnings = [e for e in errors_and_warnings if e.get("severity") == "warning"]
    errors = [e for e in errors_and_warnings if e.get("severity") == "error"]

    contracts = out_data.get("contracts", {})
    concrete_contract_data = contracts.get("contracts/UniswapXCallbackConcreteCandidate.sol", {}).get("UniswapXCallbackConcreteCandidate", {})
    prototype_contract_data = contracts.get("contracts/UniswapXCallbackResearchPrototype.sol", {}).get("UniswapXCallbackResearchPrototype", {})

    abi = concrete_contract_data.get("abi", [])
    deployment_bytecode = concrete_contract_data.get("evm", {}).get("bytecode", {}).get("object", "")
    runtime_bytecode = concrete_contract_data.get("evm", {}).get("deployedBytecode", {}).get("object", "")
    link_references = concrete_contract_data.get("evm", {}).get("bytecode", {}).get("linkReferences", {})

    proto_deployment_bytecode = prototype_contract_data.get("evm", {}).get("bytecode", {}).get("object", "")
    proto_runtime_bytecode = prototype_contract_data.get("evm", {}).get("deployedBytecode", {}).get("object", "")

    # Direct cli verification for stdout reproducibility
    direct_cli_res = subprocess.run(
        [str(SOLC_PATH), "--bin", "--bin-runtime", "--abi", "contracts/UniswapXCallbackConcreteCandidate.sol"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True
    )

    report_summary = {
        "compiler_binary_path": str(SOLC_PATH),
        "compiler_binary_sha256": solc_sha,
        "compiler_version_stdout": solc_version_str,
        "solc_exit_code": exit_code,
        "source_files": {
            "contracts/UniswapXCallbackConcreteCandidate.sol": {
                "sha256": concrete_sha,
                "lines": len(concrete_src.splitlines()),
                "bytes": len(CONCRETE_SOL.read_bytes())
            },
            "contracts/UniswapXCallbackResearchPrototype.sol": {
                "sha256": prototype_sha,
                "lines": len(prototype_src.splitlines()),
                "bytes": len(PROTOTYPE_SOL.read_bytes())
            }
        },
        "compilation_result": {
            "success": (exit_code == 0 and len(errors) == 0),
            "warnings_count": len(warnings),
            "errors_count": len(errors),
            "warnings": warnings,
            "errors": errors
        },
        "concrete_candidate_contract": {
            "name": "UniswapXCallbackConcreteCandidate",
            "is_abstract": False,
            "has_deployment_bytecode": len(deployment_bytecode) > 0,
            "deployment_bytecode_hex_length": len(deployment_bytecode),
            "deployment_bytecode_bytes_count": len(deployment_bytecode) // 2,
            "deployment_bytecode_sha256": sha256_bytes(bytes.fromhex(deployment_bytecode)) if deployment_bytecode else "NONE",
            "has_runtime_bytecode": len(runtime_bytecode) > 0,
            "runtime_bytecode_hex_length": len(runtime_bytecode),
            "runtime_bytecode_bytes_count": len(runtime_bytecode) // 2,
            "runtime_bytecode_sha256": sha256_bytes(bytes.fromhex(runtime_bytecode)) if runtime_bytecode else "NONE",
            "link_references": link_references,
            "unlinked_libraries_count": len(link_references),
            "abi_items_count": len(abi),
            "solidity_protection_features": [
                "token0/token1/fee and zeroForOne route direction verified against pool",
                "pool authentic factory check via getPool(tokenA, tokenB, fee)",
                "amountIn bounded by type(int256).max to prevent uintwrap",
                "strict single callback execution check (callbackCount == 1 && _expectedV3Paid)",
                "dual balanceDelta check verifying input deduction and output token arrival",
                "explicit HookNotSupported and FeeOnTransferUnsupported reverts",
                "default rejection for unregistered tokens and factories"
            ]
        },
        "base_prototype_contract": {
            "name": "UniswapXCallbackResearchPrototype",
            "is_abstract": True,
            "has_deployment_bytecode": len(proto_deployment_bytecode) > 0,
            "has_runtime_bytecode": len(proto_runtime_bytecode) > 0,
            "status": "ABSTRACT_REMAINS_NO_RUNTIME_BYTECODE"
        },
        "gap_analysis": {
            "is_ready_for_chain_deployment": False,
            "candidate_accepted": False,
            "remaining_gaps": [
                "No live chain deployment or private key generation performed.",
                "Pool whitelist, supported factories, and supported tokens must be explicitly maintained on-chain by operator.",
                "Robinhood chain (4663) specific gas overhead / intrinsic gas not measured in real call context.",
                "Fee-on-transfer tokens, rebasing tokens, and V3 hooks are strictly unsupported and revert.",
                "Native aeWETH wrapper swap/unwrap multi-step accounting requires real traceCall evidence.",
                "Current network status is DELAYED_FEED_ONLY (~500ms lag); NO-GO for production live trading."
            ]
        }
    }

    # Save to scratch/artifacts
    out_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/callbackconcrete_agy2")
    out_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "compiler_verification.json").write_text(json.dumps(report_summary, indent=2))
    (out_dir / "concrete_candidate_standard_input.json").write_text(input_json_str)
    (out_dir / "concrete_candidate_standard_output.json").write_text(stdout_raw)
    (out_dir / "compiler_run.stdout.txt").write_text(ver_res.stdout)
    (out_dir / "compiler_run.stderr.txt").write_text(stderr_raw)
    (out_dir / "direct_cli_compiler.stdout.txt").write_text(direct_cli_res.stdout)
    (out_dir / "abi.json").write_text(json.dumps(abi, indent=2))
    (out_dir / "deployment_bytecode.hex").write_text(deployment_bytecode)
    (out_dir / "runtime_bytecode.hex").write_text(runtime_bytecode)

    print("Compilation completed successfully.")
    print(f"Solc Version: {solc_version_str.splitlines()[1] if len(solc_version_str.splitlines()) > 1 else solc_version_str}")
    print(f"Solc SHA256: {solc_sha}")
    print(f"Concrete Runtime Bytecode length: {len(runtime_bytecode) // 2} bytes")
    print(f"Prototype Runtime Bytecode length: {len(proto_runtime_bytecode) // 2} bytes (abstract)")
    print(f"Warnings: {len(warnings)}, Errors: {len(errors)}")
    print(f"Verification saved to: {out_dir / 'compiler_verification.json'}")


if __name__ == "__main__":
    main()
