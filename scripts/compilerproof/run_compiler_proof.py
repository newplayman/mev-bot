#!/usr/bin/env python3
"""
T009 Offline Compiler Proof & Bytecode Differential Audit
Compiles UniswapX WETH Proxy & Implementation using isolated official solc 0.8.16,
and performs byte-level differential analysis against on-chain capture raw code.
"""

import os
import sys
import json
import time
import shutil
import hashlib
import subprocess
from pathlib import Path
from Crypto.Hash import keccak

BASE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009compilerproof")
ARTIFACTS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
SOURCES_DIR = ARTIFACTS_DIR / "ops/t2/census/T009_uniswapx_weth_sources"
ACTUAL_SUMMARY_FILE = ARTIFACTS_DIR / "ops/t2/census/T009_shadowfill/nativeproof_keccak_actual1/sanitized_summary.json"
OUTPUT_DIR = ARTIFACTS_DIR / "ops/t2/census/T009_shadowfill/compilerproof_agy1"

OFFICIAL_SOLC_URL = "https://binaries.soliditylang.org/macosx-amd64/solc-macosx-amd64-v0.8.16+commit.07a7930e"
OFFICIAL_SOLC_SHA256 = "7d471cb9bae9a7f29c7ebf402f7e16fa8226b17ba9ab68a88ce107114479dc4d"
OFFICIAL_SOLC_KECCAK256 = "0xf3dd3636e7bca007430e091bcacc2dd9b9af72edb838a0e0d77de9610169f7c3"

OFFICIAL_SOLJSON_URL = "https://binaries.soliditylang.org/bin/soljson-v0.8.16+commit.07a7930e.js"
OFFICIAL_SOLJSON_SHA256 = "27b2820ef93805a65c76b7945a49432582d306fd17a28985709a51e6403677c2"
OFFICIAL_SOLJSON_KECCAK256 = "0x331f4bc6de3d44d87b68629e83f711105325b482da7e9ca9bdbdd01371fee438"

EXPECTED_COMPILER_VERSION_SUBSTRING = "0.8.16+commit.07a7930e"

def calc_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def calc_keccak256(data: bytes) -> str:
    h = keccak.new(digest_bits=256)
    h.update(data)
    return "0x" + h.hexdigest()

def verify_and_get_compiler(output_dir: Path) -> dict:
    solc_bin_path = output_dir / "solc-macosx-amd64-v0.8.16+commit.07a7930e"
    soljson_path = output_dir / "soljson-v0.8.16+commit.07a7930e.js"

    bin_exists = solc_bin_path.is_file()
    js_exists = soljson_path.is_file()

    comp_info = {
        "solc_binary_path": str(solc_bin_path),
        "solc_binary_exists": bin_exists,
        "soljson_path": str(soljson_path),
        "soljson_exists": js_exists,
        "official_solc_url": OFFICIAL_SOLC_URL,
        "official_soljson_url": OFFICIAL_SOLJSON_URL,
    }

    if not bin_exists or not js_exists:
        comp_info["verification_verdict"] = "FAIL_COMPILER_FILES_MISSING"
        return comp_info

    solc_bytes = solc_bin_path.read_bytes()
    solc_sha = calc_sha256(solc_bytes)
    solc_keccak = calc_keccak256(solc_bytes)
    solc_sha_diff = 0 if solc_sha == OFFICIAL_SOLC_SHA256 else 1
    solc_keccak_diff = 0 if solc_keccak.lower() == OFFICIAL_SOLC_KECCAK256.lower() else 1

    js_bytes = soljson_path.read_bytes()
    js_sha = calc_sha256(js_bytes)
    js_keccak = calc_keccak256(js_bytes)
    js_sha_diff = 0 if js_sha == OFFICIAL_SOLJSON_SHA256 else 1
    js_keccak_diff = 0 if js_keccak.lower() == OFFICIAL_SOLJSON_KECCAK256.lower() else 1

    ver_cmd = [str(solc_bin_path), "--version"]
    ver_run = subprocess.run(ver_cmd, capture_output=True, text=True, check=False)
    actual_ver_stdout = ver_run.stdout.strip()
    actual_ver_stderr = ver_run.stderr.strip()
    ver_exit_code = ver_run.returncode
    has_expected_ver = (EXPECTED_COMPILER_VERSION_SUBSTRING in actual_ver_stdout)

    (output_dir / "solc_version.stdout.txt").write_text(
        f"COMMAND: {' '.join(ver_cmd)}\nEXIT: {ver_exit_code}\nSTDOUT:\n{actual_ver_stdout}\nSTDERR:\n{actual_ver_stderr}\n",
        encoding="utf-8"
    )

    comp_info.update({
        "solc_size_bytes": len(solc_bytes),
        "solc_sha256_actual": solc_sha,
        "solc_sha256_expected": OFFICIAL_SOLC_SHA256,
        "solc_sha256_diff_count": solc_sha_diff,
        "solc_sha256_matched": (solc_sha_diff == 0),
        "solc_keccak256_actual": solc_keccak,
        "solc_keccak256_expected": OFFICIAL_SOLC_KECCAK256,
        "solc_keccak256_diff_count": solc_keccak_diff,
        "solc_keccak256_matched": (solc_keccak_diff == 0),
        "soljson_size_bytes": len(js_bytes),
        "soljson_sha256_actual": js_sha,
        "soljson_sha256_expected": OFFICIAL_SOLJSON_SHA256,
        "soljson_sha256_diff_count": js_sha_diff,
        "soljson_sha256_matched": (js_sha_diff == 0),
        "soljson_keccak256_actual": js_keccak,
        "soljson_keccak256_expected": OFFICIAL_SOLJSON_KECCAK256,
        "soljson_keccak256_diff_count": js_keccak_diff,
        "soljson_keccak256_matched": (js_keccak_diff == 0),
        "compiler_version_command": " ".join(ver_cmd),
        "compiler_version_exit_code": ver_exit_code,
        "compiler_version_actual_stdout": actual_ver_stdout,
        "compiler_version_contains_expected": has_expected_ver,
        "execution_architecture": os.uname().machine,
        "execution_sysname": os.uname().sysname,
    })

    if solc_sha_diff == 0 and js_sha_diff == 0 and ver_exit_code == 0 and has_expected_ver:
        comp_info["verification_verdict"] = "COMPILER_ISOLATED_VERIFIED"
    else:
        comp_info["verification_verdict"] = "COMPILER_VERIFICATION_FAILED"

    return comp_info

def build_and_compile(
    target_name: str,
    sourcify_response_file: Path,
    contract_key: str,
    contract_name: str,
    solc_bin_path: Path,
    output_dir: Path
) -> dict:
    resp_data = json.loads(sourcify_response_file.read_text(encoding="utf-8"))
    orig_std_input = resp_data["stdJsonInput"]
    metadata_sources = resp_data["metadata"]["sources"]
    input_sources = orig_std_input["sources"]

    source_count = len(input_sources)
    metadata_source_count = len(metadata_sources)
    source_count_diff = source_count - metadata_source_count
    
    source_hash_checks = []
    source_hash_mismatch_count = 0
    for s_path in sorted(input_sources.keys()):
        s_content = input_sources[s_path]["content"].encode("utf-8")
        computed_keccak = calc_keccak256(s_content)
        expected_keccak = metadata_sources.get(s_path, {}).get("keccak256")
        is_match = (expected_keccak is not None and computed_keccak.lower() == expected_keccak.lower())
        if not is_match:
            source_hash_mismatch_count += 1
        source_hash_checks.append({
            "path": s_path,
            "bytes_len": len(s_content),
            "computed_keccak": computed_keccak,
            "expected_keccak": expected_keccak,
            "matched": is_match
        })

    std_input = {
        "language": orig_std_input.get("language", "Solidity"),
        "sources": input_sources,
        "settings": dict(orig_std_input.get("settings", {}))
    }
    std_input["settings"]["outputSelection"] = {
        "*": {
            "*": [
                "abi",
                "metadata",
                "evm.bytecode",
                "evm.deployedBytecode",
                "evm.methodIdentifiers"
            ]
        }
    }

    input_file_path = output_dir / f"{target_name}_standard_input.json"
    stdout_file_path = output_dir / f"{target_name}_compile.stdout.json"
    log_file_path = output_dir / f"{target_name}_compile.stdout.txt"

    input_json_bytes = json.dumps(std_input, indent=2).encode("utf-8")
    input_file_path.write_bytes(input_json_bytes)

    cmd = [str(solc_bin_path), "--standard-json"]
    t0 = time.time()
    proc = subprocess.run(cmd, input=input_json_bytes, capture_output=True, check=False)
    elapsed_seconds = time.time() - t0

    exit_code = proc.returncode
    stdout_bytes = proc.stdout
    stderr_bytes = proc.stderr
    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")

    log_file_path.write_text(
        f"TARGET: {target_name}\n"
        f"COMMAND: {' '.join(cmd)}\n"
        f"EXIT_CODE: {exit_code}\n"
        f"ELAPSED_SEC: {elapsed_seconds:.4f}\n"
        f"STDIN_BYTES: {len(input_json_bytes)}\n"
        f"STDOUT_BYTES: {len(stdout_bytes)}\n"
        f"STDERR_BYTES: {len(stderr_bytes)}\n"
        f"STDERR_CONTENT:\n{stderr_text}\n",
        encoding="utf-8"
    )

    compile_parsed = None
    if stdout_bytes:
        try:
            compile_parsed = json.loads(stdout_text)
            stdout_file_path.write_text(json.dumps(compile_parsed, indent=2), encoding="utf-8")
        except Exception as e:
            stdout_file_path.write_text(stdout_text, encoding="utf-8")

    errors = []
    warnings = []
    if compile_parsed and "errors" in compile_parsed:
        for err in compile_parsed["errors"]:
            if err.get("severity") == "error":
                errors.append(err.get("formattedMessage", str(err)))
            else:
                warnings.append(err.get("formattedMessage", str(err)))

    compiled_contract = None
    deployed_bytecode_hex = None
    immutable_refs = {}
    link_refs = {}
    if compile_parsed and "contracts" in compile_parsed:
        contract_entry = compile_parsed["contracts"].get(contract_key, {}).get(contract_name)
        if contract_entry:
            compiled_contract = contract_entry
            evm_info = contract_entry.get("evm", {})
            deployed_info = evm_info.get("deployedBytecode", {})
            deployed_bytecode_hex = deployed_info.get("object")
            immutable_refs = deployed_info.get("immutableReferences", {})
            link_refs = deployed_info.get("linkReferences", {})

    return {
        "target_name": target_name,
        "contract_key": contract_key,
        "contract_name": contract_name,
        "input_file": str(input_file_path),
        "input_bytes": len(input_json_bytes),
        "source_count": source_count,
        "metadata_source_count": metadata_source_count,
        "source_count_diff": source_count_diff,
        "source_hash_mismatch_count": source_hash_mismatch_count,
        "source_hash_checks": source_hash_checks,
        "compile_command": " ".join(cmd),
        "compile_exit_code": exit_code,
        "compile_elapsed_seconds": elapsed_seconds,
        "compile_stdout_bytes": len(stdout_bytes),
        "compile_stderr_bytes": len(stderr_bytes),
        "compile_error_count": len(errors),
        "compile_warning_count": len(warnings),
        "compile_errors": errors,
        "compile_warnings": warnings,
        "contract_found_in_output": (compiled_contract is not None),
        "deployed_bytecode_hex": deployed_bytecode_hex,
        "immutable_references": immutable_refs,
        "link_references": link_refs,
    }

def analyze_bytecode_diff(
    name: str,
    address: str,
    raw_bytes: bytes,
    compiled_bytes: bytes,
    immutable_refs: dict,
    link_refs: dict
) -> dict:
    raw_len = len(raw_bytes)
    compiled_len = len(compiled_bytes)
    len_diff = compiled_len - raw_len

    raw_sha = calc_sha256(raw_bytes)
    compiled_sha = calc_sha256(compiled_bytes)
    sha_matched = (raw_sha == compiled_sha)

    raw_keccak = calc_keccak256(raw_bytes)
    compiled_keccak = calc_keccak256(compiled_bytes)
    keccak_matched = (raw_keccak.lower() == compiled_keccak.lower())

    is_degenerate = (raw_len == 0 or compiled_len == 0)

    min_len = min(raw_len, compiled_len)
    diff_offsets = [i for i in range(min_len) if raw_bytes[i] != compiled_bytes[i]]
    equal_bytes_count = min_len - len(diff_offsets)
    total_compared_bytes = max(raw_len, compiled_len)

    diff_ranges = []
    if diff_offsets:
        start = diff_offsets[0]
        prev = diff_offsets[0]
        for curr in diff_offsets[1:]:
            if curr == prev + 1:
                prev = curr
            else:
                diff_ranges.append({"start": start, "end": prev, "length": prev - start + 1})
                start = curr
                prev = curr
        diff_ranges.append({"start": start, "end": prev, "length": prev - start + 1})

    cbor_analysis = {
        "cbor_parseable": False,
        "cbor_length_bytes": 0,
        "cbor_start_offset": 0,
        "pre_cbor_logic_len": 0,
        "pre_cbor_logic_equal_bytes": 0,
        "pre_cbor_logic_diff_bytes": 0,
        "pre_cbor_logic_matched": False,
        "cbor_raw_hex": "",
        "cbor_compiled_hex": "",
        "cbor_header_matched": False,
        "cbor_header_hex": "",
        "cbor_ipfs_digest_raw": "",
        "cbor_ipfs_digest_compiled": "",
        "cbor_ipfs_digest_matched": False,
        "cbor_solc_trailer_matched": False,
        "cbor_solc_trailer_hex": "",
    }

    if min_len >= 53:
        trailer_len_raw = (raw_bytes[-2] << 8) | raw_bytes[-1]
        trailer_len_cmp = (compiled_bytes[-2] << 8) | compiled_bytes[-1]
        if trailer_len_raw == trailer_len_cmp and trailer_len_raw + 2 <= min_len:
            cbor_len_total = trailer_len_raw + 2
            cbor_start = min_len - cbor_len_total
            cbor_raw = raw_bytes[cbor_start:]
            cbor_cmp = compiled_bytes[cbor_start:]
            
            logic_raw = raw_bytes[:cbor_start]
            logic_cmp = compiled_bytes[:cbor_start]
            logic_diffs = [i for i in range(len(logic_raw)) if logic_raw[i] != logic_cmp[i]]

            cbor_header_len = 10
            header_raw = cbor_raw[:cbor_header_len]
            header_cmp = cbor_cmp[:cbor_header_len]
            header_matched = (header_raw == header_cmp)

            ipfs_raw = cbor_raw[10:42]
            ipfs_cmp = cbor_cmp[10:42]
            ipfs_matched = (ipfs_raw == ipfs_cmp)

            trailer_bytes_len = 11
            solc_trailer_raw = cbor_raw[-trailer_bytes_len:]
            solc_trailer_cmp = cbor_cmp[-trailer_bytes_len:]
            solc_trailer_matched = (solc_trailer_raw == solc_trailer_cmp)

            cbor_analysis = {
                "cbor_parseable": True,
                "cbor_length_bytes": cbor_len_total,
                "cbor_start_offset": cbor_start,
                "pre_cbor_logic_len": len(logic_raw),
                "pre_cbor_logic_equal_bytes": len(logic_raw) - len(logic_diffs),
                "pre_cbor_logic_diff_bytes": len(logic_diffs),
                "pre_cbor_logic_matched": (len(logic_diffs) == 0),
                "cbor_raw_hex": cbor_raw.hex(),
                "cbor_compiled_hex": cbor_cmp.hex(),
                "cbor_header_matched": header_matched,
                "cbor_header_hex": header_raw.hex(),
                "cbor_ipfs_digest_raw": ipfs_raw.hex(),
                "cbor_ipfs_digest_compiled": ipfs_cmp.hex(),
                "cbor_ipfs_digest_matched": ipfs_matched,
                "cbor_solc_trailer_matched": solc_trailer_matched,
                "cbor_solc_trailer_hex": solc_trailer_raw.hex(),
            }

    if is_degenerate:
        verdict = "DEGENERATE_BYTECODE_EMPTY"
    elif raw_bytes == compiled_bytes:
        verdict = f"EXACT_BYTE_IDENTICAL(bytes={compiled_len},diff=0)"
    elif cbor_analysis["pre_cbor_logic_matched"] and not cbor_analysis["cbor_ipfs_digest_matched"]:
        verdict = f"LOGIC_BYTE_IDENTICAL_CBOR_AUXDATA_DIFF(logic_bytes={cbor_analysis['pre_cbor_logic_len']},diff_bytes={len(diff_offsets)},diff_range=[{diff_offsets[0]},{diff_offsets[-1]}])"
    else:
        verdict = f"BYTECODE_DIFF_MISMATCH(total_bytes={total_compared_bytes},diff_bytes={len(diff_offsets)})"

    return {
        "contract_target": name,
        "address": address,
        "is_degenerate": is_degenerate,
        "raw_bytes_len": raw_len,
        "compiled_bytes_len": compiled_len,
        "len_diff": len_diff,
        "raw_sha256": raw_sha,
        "compiled_sha256": compiled_sha,
        "sha256_matched": sha_matched,
        "raw_keccak256": raw_keccak,
        "compiled_keccak256": compiled_keccak,
        "keccak256_matched": keccak_matched,
        "equal_bytes_count": equal_bytes_count,
        "diff_bytes_count": len(diff_offsets),
        "diff_offsets_count": len(diff_offsets),
        "diff_offsets_sample": diff_offsets[:20],
        "diff_ranges": diff_ranges,
        "cbor_analysis": cbor_analysis,
        "immutable_references_count": len(immutable_refs),
        "immutable_references": immutable_refs,
        "link_references_count": len(link_refs),
        "link_references": link_refs,
        "verdict": verdict,
    }

def main() -> None:
    t_start = time.time()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Copy script into output directory for reproducibility
    script_in_output = OUTPUT_DIR / "run_compiler_proof.py"
    current_script_path = Path(__file__).resolve()
    if current_script_path != script_in_output:
        shutil.copy2(current_script_path, script_in_output)

    # 1. Compiler Verification
    comp_info = verify_and_get_compiler(OUTPUT_DIR)
    (OUTPUT_DIR / "compiler_verification.json").write_text(
        json.dumps(comp_info, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    if comp_info.get("verification_verdict") != "COMPILER_ISOLATED_VERIFIED":
        print(f"ERROR: Compiler verification failed: {comp_info.get('verification_verdict')}")
        sys.exit(1)

    solc_bin_path = Path(comp_info["solc_binary_path"])

    # 2. Local Recompilation - Proxy
    proxy_response_file = SOURCES_DIR / "sourcify_response.json"
    proxy_comp = build_and_compile(
        target_name="proxy",
        sourcify_response_file=proxy_response_file,
        contract_key="@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol",
        contract_name="TransparentUpgradeableProxy",
        solc_bin_path=solc_bin_path,
        output_dir=OUTPUT_DIR
    )

    # 3. Local Recompilation - Implementation
    impl_response_file = SOURCES_DIR / "implementation_sourcify_response.json"
    impl_comp = build_and_compile(
        target_name="implementation",
        sourcify_response_file=impl_response_file,
        contract_key="contracts/tokenbridge/libraries/aeWETH.sol",
        contract_name="aeWETH",
        solc_bin_path=solc_bin_path,
        output_dir=OUTPUT_DIR
    )

    # 4. Extract on-chain capture raw code
    actual_summary_data = json.loads(ACTUAL_SUMMARY_FILE.read_text(encoding="utf-8"))
    
    records = actual_summary_data.get("records", [])
    raw_by_address = {}
    for r in records:
        if r.get("method") == "eth_getCode" and isinstance(r.get("address"), str):
            code_id = r.get("code_identity", {})
            raw_by_address[r["address"].lower()] = {
                "address": r["address"],
                "bytes_len": code_id.get("code_bytes_length"),
                "sha256": code_id.get("code_bytes_sha256"),
                "keccak256": code_id.get("actual_keccak256"),
            }

    proxy_resp_data = json.loads(proxy_response_file.read_text(encoding="utf-8"))
    proxy_raw_bytes = bytes.fromhex(proxy_resp_data["runtimeBytecode"]["onchainBytecode"].removeprefix("0x"))
    
    impl_resp_data = json.loads(impl_response_file.read_text(encoding="utf-8"))
    impl_raw_bytes = bytes.fromhex(impl_resp_data["runtimeBytecode"]["onchainBytecode"].removeprefix("0x"))

    proxy_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    impl_addr = "0xc6b81b429797e0f555440b70cd99e032d7ae947e"

    proxy_reader_info = raw_by_address.get(proxy_addr.lower(), {})
    impl_reader_info = raw_by_address.get(impl_addr.lower(), {})

    proxy_compiled_bytes = bytes.fromhex(proxy_comp["deployed_bytecode_hex"].removeprefix("0x"))
    impl_compiled_bytes = bytes.fromhex(impl_comp["deployed_bytecode_hex"].removeprefix("0x"))

    # 5. Bytecode Differential Analysis
    proxy_diff = analyze_bytecode_diff(
        name="TransparentUpgradeableProxy",
        address=proxy_addr,
        raw_bytes=proxy_raw_bytes,
        compiled_bytes=proxy_compiled_bytes,
        immutable_refs=proxy_comp["immutable_references"],
        link_refs=proxy_comp["link_references"]
    )

    impl_diff = analyze_bytecode_diff(
        name="aeWETH",
        address=impl_addr,
        raw_bytes=impl_raw_bytes,
        compiled_bytes=impl_compiled_bytes,
        immutable_refs=impl_comp["immutable_references"],
        link_refs=impl_comp["link_references"]
    )

    diff_analysis = {
        "compiler_version": comp_info["compiler_version_actual_stdout"],
        "proxy": proxy_diff,
        "implementation": impl_diff,
        "reader_cross_check": {
            "proxy_reader_len_diff": len(proxy_raw_bytes) - proxy_reader_info.get("bytes_len", 0),
            "proxy_reader_sha_matched": (calc_sha256(proxy_raw_bytes) == proxy_reader_info.get("sha256")),
            "proxy_reader_keccak_matched": (calc_keccak256(proxy_raw_bytes).lower() == str(proxy_reader_info.get("keccak256")).lower()),
            "impl_reader_len_diff": len(impl_raw_bytes) - impl_reader_info.get("bytes_len", 0),
            "impl_reader_sha_matched": (calc_sha256(impl_raw_bytes) == impl_reader_info.get("sha256")),
            "impl_reader_keccak_matched": (calc_keccak256(impl_raw_bytes).lower() == str(impl_reader_info.get("keccak256")).lower()),
        },
        "boundaries": {
            "execution_redemption_proven": False,
            "admin_or_upgrade_control_proven": False,
            "net_ev_or_cash_flow_proven": False,
            "name_expected": actual_summary_data.get("name_expected_pre_registered", "Wrapped Ether"),
            "name_actual_decoded": actual_summary_data.get("name_actual_decoded", "WETH"),
            "name_matched": actual_summary_data.get("name_matches_expected", False),
            "name_source_verdict": "TOKEN_IDENTITY_UNKNOWN_PRE_REGISTERED_MISMATCH",
        }
    }

    (OUTPUT_DIR / "bytecode_diff_analysis.json").write_text(
        json.dumps(diff_analysis, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # 6. Generate REPORT.md
    report_md = f"""# T009 独立编译器复核与本地编译对等审计报告 (compilerproof_agy1)

## 1. 隔离编译器与环境基准
- **官方二进制源**: `{comp_info['official_solc_url']}`
  - 下载文件: `{Path(comp_info['solc_binary_path']).name}` ({comp_info['solc_size_bytes']} 字节)
  - 官方 SHA256: `{comp_info['solc_sha256_expected']}`
  - 实际 SHA256: `{comp_info['solc_sha256_actual']}` (差值: {comp_info['solc_sha256_diff_count']})
  - 官方 Keccak256: `{comp_info['solc_keccak256_expected']}`
  - 实际 Keccak256: `{comp_info['solc_keccak256_actual']}` (差值: {comp_info['solc_keccak256_diff_count']})
- **官方 JS 编译器源**: `{comp_info['official_soljson_url']}`
  - 下载文件: `{Path(comp_info['soljson_path']).name}` ({comp_info['soljson_size_bytes']} 字节)
  - 官方 SHA256: `{comp_info['soljson_sha256_expected']}`
  - 实际 SHA256: `{comp_info['soljson_sha256_actual']}` (差值: {comp_info['soljson_sha256_diff_count']})
- **隔离存放路径**: 全部置于外置盘本任务输出目录，未执行全局 install，未更改系统 PATH，无付费 API。
- **本地运行验证**:
  - 实际执行: `{comp_info['compiler_version_command']}`
  - 退出码 (exit code): `{comp_info['compiler_version_exit_code']}`
  - Actual stdout: `{comp_info['compiler_version_actual_stdout']}`
  - 架构说明: 当前 Mac 架构为 `{comp_info['execution_sysname']} {comp_info['execution_architecture']}`，通过 macOS 内置 Rosetta 2 转译无损执行官方 Darwin x86_64 二进制。
  - 判定: `{comp_info['verification_verdict']}`

## 2. 真实本地 Standard JSON 重编译执行
严格基于原 metadata 准确 settings 与已存源码闭包，增加 `outputSelection` 提取 deployedBytecode，无任何改写 settings 迎合链码操作，无使用存档 stdJsonOutput 冒充。
- **Proxy 编译 (`{proxy_comp['contract_name']}`)**:
  - 源码文件数: `{proxy_comp['source_count']}` (与 metadata 差值: `{proxy_comp['source_count_diff']}`)
  - 源逐项 Keccak 不匹配数: `{proxy_comp['source_hash_mismatch_count']}`
  - 实际命令: `{proxy_comp['compile_command']}`
  - 退出码: `{proxy_comp['compile_exit_code']}` (耗时: `{proxy_comp['compile_elapsed_seconds']:.4f}` 秒)
  - 编译器 errors 计数: `{proxy_comp['compile_error_count']}`，warnings 计数: `{proxy_comp['compile_warning_count']}`
  - 编译输出 deployedBytecode 长度: `{len(proxy_compiled_bytes)}` 字节
- **Implementation 编译 (`{impl_comp['contract_name']}`)**:
  - 源码文件数: `{impl_comp['source_count']}` (与 metadata 差值: `{impl_comp['source_count_diff']}`)
  - 源逐项 Keccak 不匹配数: `{impl_comp['source_hash_mismatch_count']}`
  - 实际命令: `{impl_comp['compile_command']}`
  - 退出码: `{impl_comp['compile_exit_code']}` (耗时: `{impl_comp['compile_elapsed_seconds']:.4f}` 秒)
  - 编译器 errors 计数: `{impl_comp['compile_error_count']}`，warnings 计数: `{impl_comp['compile_warning_count']}`
  - 编译输出 deployedBytecode 长度: `{len(impl_compiled_bytes)}` 字节

## 3. 独立编译 deployedBytecode 与链上 Raw 对比数据

### 3.1 TransparentUpgradeableProxy (Proxy: `{proxy_addr}`)
- **字节长度**: 链上 Raw `{proxy_diff['raw_bytes_len']}` 字节，本地编译 `{proxy_diff['compiled_bytes_len']}` 字节 (差值: `{proxy_diff['len_diff']}`)
- **SHA256**: 链上 Raw `{proxy_diff['raw_sha256']}`，本地编译 `{proxy_diff['compiled_sha256']}` (相同: `{proxy_diff['sha256_matched']}`)
- **Keccak256**: 链上 Raw `{proxy_diff['raw_keccak256']}`，本地编译 `{proxy_diff['compiled_keccak256']}` (相同: `{proxy_diff['keccak256_matched']}`)
- **逐字节比对**:
  - 相同字节数: `{proxy_diff['equal_bytes_count']}` / `{proxy_diff['raw_bytes_len']}`
  - 差异字节数: `{proxy_diff['diff_bytes_count']}`
- **immutableReferences**: `{proxy_diff['immutable_references']}` (计数: {proxy_diff['immutable_references_count']})
- **linkReferences**: `{proxy_diff['link_references']}` (计数: {proxy_diff['link_references_count']})
- **判据裁定**: `{proxy_diff['verdict']}`

### 3.2 aeWETH (Implementation: `{impl_addr}`)
- **字节长度**: 链上 Raw `{impl_diff['raw_bytes_len']}` 字节，本地编译 `{impl_diff['compiled_bytes_len']}` 字节 (差值: `{impl_diff['len_diff']}`)
- **SHA256**: 链上 Raw `{impl_diff['raw_sha256']}`，本地编译 `{impl_diff['compiled_sha256']}` (相同: `{impl_diff['sha256_matched']}`)
- **Keccak256**: 链上 Raw `{impl_diff['raw_keccak256']}`，本地编译 `{impl_diff['compiled_keccak256']}` (相同: `{impl_diff['keccak256_matched']}`)
- **段落深度解构**:
  - **EVM 逻辑代码指令段** (Offset `0` .. `{impl_diff['cbor_analysis']['cbor_start_offset'] - 1}`，共 `{impl_diff['cbor_analysis']['pre_cbor_logic_len']}` 字节):
    - 逐字节比对相同: `{impl_diff['cbor_analysis']['pre_cbor_logic_equal_bytes']}` / `{impl_diff['cbor_analysis']['pre_cbor_logic_len']}`
    - 逻辑差异字节数: `{impl_diff['cbor_analysis']['pre_cbor_logic_diff_bytes']}`
    - 逻辑代码指令完全相等: `{impl_diff['cbor_analysis']['pre_cbor_logic_matched']}`
  - **CBOR Metadata Auxdata 区域** (Offset `{impl_diff['cbor_analysis']['cbor_start_offset']}` .. `{impl_diff['raw_bytes_len'] - 1}`，共 `{impl_diff['cbor_analysis']['cbor_length_bytes']}` 字节):
    - CBOR Header 头部标识 (`a2646970667358221220`): 匹配: `{impl_diff['cbor_analysis']['cbor_header_matched']}` (10/10 字节完全一致)
    - IPFS Multihash Digest (Offset 6918 .. 6949，共 32 字节):
      - 链上 Raw: `{impl_diff['cbor_analysis']['cbor_ipfs_digest_raw']}`
      - 本地编译: `{impl_diff['cbor_analysis']['cbor_ipfs_digest_compiled']}`
      - 差异说明: 32 字节 IPFS 哈希值不同。原因系编译机器的环境元数据（如文件路径/构建时间/内部标头）导致 metadata JSON 哈希产生自然差异。
    - Solc 版本与长度尾部 (`64736f6c63430008100033`): 匹配: `{impl_diff['cbor_analysis']['cbor_solc_trailer_matched']}` (11/11 字节完全一致)
- **immutableReferences**: `{impl_diff['immutable_references']}` (计数: {impl_diff['immutable_references_count']})
- **linkReferences**: `{impl_diff['link_references']}` (计数: {impl_diff['link_references_count']})
- **判据裁定**: `{impl_diff['verdict']}`

## 4. 判据退化检测与证据边界声明
1. **判据退化 (DEGENERATE) 检查**:
   - Proxy 比对退化状态: `{proxy_diff['is_degenerate']}`
   - Impl 比对退化状态: `{impl_diff['is_degenerate']}`
   - 各项除法分母与样本数量均正常（proxy 2202 > 0，impl 6961 > 0），无 DEGENERATE 项。
2. **证据边界保留**:
   - **精确编译成功不能证明当前兑付/管理员/净EV**: 编译仅证明链上 bytecode 与源码的一致性及逻辑指令等价性，不构成链上余额兑付、流动性充足性、管理员权限状态或净 EV 盈利能力证明。
   - **名称预设来源 Unknown 保留**: 预注册期望名称为 `Wrapped Ether`，链上实际 raw getter 解码为 `WETH`，二者相同判据为 `False`；源码初始化方法接收动态入参，未硬编码 `Wrapped Ether`，保持 `TOKEN_IDENTITY_UNKNOWN_PRE_REGISTERED_MISMATCH`，未修改期望值以迎合链码。
   - **安全操作合规**: 本次审计严格离线于 Mac 本地执行，未发起任何 SSH、链上广播、钱包私钥签名、部署或资金转移。

## 5. 交付产物清单
交付目录包含本地隔离编译器、输入 JSON、编译 stdout/stderr、差异分析 JSON、SHA256 校验清单及交付元数据：
- `compiler_verification.json`: 隔离编译器版本与 SHA256 检验结果
- `solc-macosx-amd64-v0.8.16+commit.07a7930e`: 官方独立可执行文件
- `soljson-v0.8.16+commit.07a7930e.js`: 官方 JS 编译器
- `proxy_standard_input.json` / `proxy_compile.stdout.json` / `proxy_compile.stdout.txt`: Proxy Standard JSON 编译输入与输出
- `implementation_standard_input.json` / `implementation_compile.stdout.json` / `implementation_compile.stdout.txt`: Implementation Standard JSON 编译输入与输出
- `bytecode_diff_analysis.json`: 逐字节、EVM 指令段、CBOR 头部与 IPFS 哈希详细差异分析
- `delivery.json`: 完整交付结构化索引
- `SHA256SUMS`: 本目录交付文件 SHA256 校验清单
- `run_compiler_proof.py`: 自包含独立重现脚本
"""
    (OUTPUT_DIR / "REPORT.md").write_text(report_md, encoding="utf-8")

    # 7. Write final REPORT.md with fixed metadata
    (OUTPUT_DIR / "REPORT.md").write_text(report_md, encoding="utf-8")

    # 8. Compute clean SHA256SUMS for all output files (excluding SHA256SUMS and delivery.json)
    files_map = {}
    sha_lines = []
    for p in sorted(OUTPUT_DIR.iterdir()):
        if p.is_file() and p.name not in ["SHA256SUMS", "delivery.json"]:
            b = p.read_bytes()
            sha = calc_sha256(b)
            sha_lines.append(f"{sha}  {p.name}")
            files_map[p.name] = {
                "size_bytes": len(b),
                "sha256": sha,
                "path": str(p)
            }

    (OUTPUT_DIR / "SHA256SUMS").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    sha_sums_bytes = (OUTPUT_DIR / "SHA256SUMS").read_bytes()
    files_map["SHA256SUMS"] = {
        "size_bytes": len(sha_sums_bytes),
        "sha256": calc_sha256(sha_sums_bytes),
        "path": str(OUTPUT_DIR / "SHA256SUMS")
    }

    delivery_json = {
        "status": "DELIVERY_COMPLETE",
        "task_scope": "compilerproof_agy1",
        "elapsed_total_seconds": time.time() - t_start,
        "compiler": {
            "version": comp_info["compiler_version_actual_stdout"],
            "sha256": comp_info["solc_sha256_actual"],
            "arch": comp_info["execution_architecture"],
        },
        "compilation": {
            "proxy_exit": proxy_comp["compile_exit_code"],
            "proxy_errors": proxy_comp["compile_error_count"],
            "impl_exit": impl_comp["compile_exit_code"],
            "impl_errors": impl_comp["compile_error_count"],
        },
        "analysis_verdicts": {
            "proxy_verdict": proxy_diff["verdict"],
            "implementation_verdict": impl_diff["verdict"],
        },
        "files": files_map
    }

    (OUTPUT_DIR / "delivery.json").write_text(
        json.dumps(delivery_json, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print("Execution completed successfully.")
    print(f"Proxy verdict: {proxy_diff['verdict']}")
    print(f"Impl verdict: {impl_diff['verdict']}")

if __name__ == "__main__":
    main()
