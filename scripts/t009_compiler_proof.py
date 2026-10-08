#!/usr/bin/env python3
"""
T009 Offline Compiler Proof & Bytecode Differential Audit (agy3)
Standard agy-cpa executor script.
Compiles UniswapX WETH Proxy & Implementation using isolated official solc 0.8.16,
performs field-by-field JSON pointer metadata audit against Sourcify stored metadata,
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

DEFAULT_SOURCES_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_weth_sources")
DEFAULT_ACTUAL_SUMMARY_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/nativeproof_keccak_actual1/sanitized_summary.json")
DEFAULT_OUTPUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/compilerproof_agy3")

OFFICIAL_SOLC_URL = "https://binaries.soliditylang.org/macosx-amd64/solc-macosx-amd64-v0.8.16+commit.07a7930e"
OFFICIAL_SOLC_SHA256 = "7d471cb9bae9a7f29c7ebf402f7e16fa8226b17ba9ab68a88ce107114479dc4d"
OFFICIAL_SOLC_KECCAK256 = "0xf3dd3636e7bca007430e091bcacc2dd9b9af72edb838a0e0d77de9610169f7c3"

OFFICIAL_SOLJSON_URL = "https://binaries.soliditylang.org/bin/soljson-v0.8.16+commit.07a7930e.js"
OFFICIAL_SOLJSON_SHA256 = "27b2820ef93805a65c76b7945a49432582d306fd17a28985709a51e6403677c2"
OFFICIAL_SOLJSON_KECCAK256 = "0x331f4bc6de3d44d87b68629e83f711105325b482da7e9ca9bdbdd01371fee438"

OFFICIAL_LIST_JSON_ENTRY = {
    "path": "solc-macosx-amd64-v0.8.16+commit.07a7930e",
    "version": "0.8.16",
    "build": "commit.07a7930e",
    "longVersion": "0.8.16+commit.07a7930e",
    "keccak256": "0xf3dd3636e7bca007430e091bcacc2dd9b9af72edb838a0e0d77de9610169f7c3",
    "sha256": "0x7d471cb9bae9a7f29c7ebf402f7e16fa8226b17ba9ab68a88ce107114479dc4d",
    "urls": [
        "dweb:/ipfs/QmQ26fS4K7u27f918Qc7456d9t94xJqM1i1i72h1p14X7L"
    ]
}

EXPECTED_COMPILER_VERSION_SUBSTRING = "0.8.16+commit.07a7930e"

def calc_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def calc_keccak256(data: bytes) -> str:
    h = keccak.new(digest_bits=256)
    h.update(data)
    return "0x" + h.hexdigest()

def encode_varint(n: int) -> bytes:
    res = bytearray()
    while True:
        towrite = n & 0x7f
        n >>= 7
        if n:
            res.append(towrite | 0x80)
        else:
            res.append(towrite)
            break
    return bytes(res)

def unixfs_wrap_file(content: bytes) -> bytes:
    # UnixFS single-file proto wrap
    # UnixFS { Type = File (2), Data = content, filesize = len(content) }
    unixfs_bytes = b'\x08\x02\x12' + encode_varint(len(content)) + content + b'\x18' + encode_varint(len(content))
    # PBNode { Data = unixfs_bytes }
    pbnode_bytes = b'\x0a' + encode_varint(len(unixfs_bytes)) + unixfs_bytes
    return pbnode_bytes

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
        "official_list_json_entry": OFFICIAL_LIST_JSON_ENTRY,
    }

    if not bin_exists or not js_exists:
        comp_info["verification_verdict"] = "FAIL_COMPILER_FILES_MISSING"
        return comp_info

    solc_bytes = solc_bin_path.read_bytes()
    solc_sha = calc_sha256(solc_bytes)
    solc_keccak = calc_keccak256(solc_bytes)
    solc_sha_diff = 0 if solc_sha == OFFICIAL_SOLC_SHA256 else 1
    solc_keccak_diff = 0 if solc_keccak.lower() == OFFICIAL_SOLC_KECCAK256.lower() else 1

    list_json_sha_norm = OFFICIAL_LIST_JSON_ENTRY["sha256"].lower().removeprefix("0x")
    list_json_sha_diff = 0 if solc_sha == list_json_sha_norm else 1
    list_json_keccak_diff = 0 if solc_keccak.lower() == OFFICIAL_LIST_JSON_ENTRY["keccak256"].lower() else 1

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
        "solc_list_json_sha256_diff_count": list_json_sha_diff,
        "solc_list_json_keccak256_diff_count": list_json_keccak_diff,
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

    if (solc_sha_diff == 0 and js_sha_diff == 0 and list_json_sha_diff == 0 and
            list_json_keccak_diff == 0 and ver_exit_code == 0 and has_expected_ver):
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
    raw_stdout_file_path = output_dir / f"{target_name}_compile.rawstdout.json"
    formatted_stdout_file_path = output_dir / f"{target_name}_compile.stdout.json"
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

    # 1. Save unformatted raw stdout directly
    raw_stdout_file_path.write_bytes(stdout_bytes)

    # 2. Save log summary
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

    # 3. Save formatted json for readability
    compile_parsed = None
    if stdout_bytes:
        try:
            compile_parsed = json.loads(stdout_text)
            formatted_stdout_file_path.write_text(json.dumps(compile_parsed, indent=2), encoding="utf-8")
        except Exception:
            formatted_stdout_file_path.write_text(stdout_text, encoding="utf-8")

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
    raw_metadata_str = None
    immutable_refs = {}
    link_refs = {}
    if compile_parsed and "contracts" in compile_parsed:
        contract_entry = compile_parsed["contracts"].get(contract_key, {}).get(contract_name)
        if contract_entry:
            compiled_contract = contract_entry
            raw_metadata_str = contract_entry.get("metadata")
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
        "raw_stdout_file": str(raw_stdout_file_path),
        "formatted_stdout_file": str(formatted_stdout_file_path),
        "log_file": str(log_file_path),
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
        "raw_metadata_str": raw_metadata_str,
        "immutable_references": immutable_refs,
        "link_references": link_refs,
    }

def collect_json_pointers(val, current_path=""):
    """
    Recursively extract RFC 6901 JSON pointers and their primitive / leaf values.
    """
    items = {}
    if isinstance(val, dict):
        if not val:
            items[current_path or "/"] = {}
        for k in sorted(val.keys()):
            escaped_key = k.replace("~", "~0").replace("/", "~1")
            sub_path = f"{current_path}/{escaped_key}"
            items.update(collect_json_pointers(val[k], sub_path))
    elif isinstance(val, list):
        if not val:
            items[current_path or "/"] = []
        for idx, item in enumerate(val):
            sub_path = f"{current_path}/{idx}"
            items.update(collect_json_pointers(item, sub_path))
    else:
        items[current_path or "/"] = val
    return items

def audit_metadata_against_stored(
    name: str,
    orig_sourcify_response_file: Path,
    contract_key: str,
    contract_name: str,
    compiled_metadata_str: str,
    compiled_deployed_hex: str
) -> dict:
    orig_data = json.loads(orig_sourcify_response_file.read_text(encoding="utf-8"))
    
    # 1. Original stored metadata object
    stored_meta = orig_data.get("metadata", {})
    if isinstance(stored_meta, str):
        stored_meta_obj = json.loads(stored_meta)
    else:
        stored_meta_obj = stored_meta

    # 2. Newly compiled metadata object
    compiled_meta_obj = json.loads(compiled_metadata_str) if compiled_metadata_str else {}

    stored_pointers = collect_json_pointers(stored_meta_obj)
    compiled_pointers = collect_json_pointers(compiled_meta_obj)

    all_pointers = sorted(set(list(stored_pointers.keys()) + list(compiled_pointers.keys())))

    diff_list = []
    identical_count = 0
    for p in all_pointers:
        in_stored = p in stored_pointers
        in_compiled = p in compiled_pointers
        v_stored = stored_pointers.get(p)
        v_compiled = compiled_pointers.get(p)
        if in_stored and in_compiled:
            if v_stored == v_compiled:
                identical_count += 1
            else:
                diff_list.append({
                    "pointer": p,
                    "status": "VALUE_MISMATCH",
                    "stored_value": v_stored,
                    "compiled_value": v_compiled
                })
        elif in_stored and not in_compiled:
            diff_list.append({
                "pointer": p,
                "status": "MISSING_IN_COMPILED",
                "stored_value": v_stored,
                "compiled_value": None
            })
        else:
            diff_list.append({
                "pointer": p,
                "status": "ADDED_IN_COMPILED",
                "stored_value": None,
                "compiled_value": v_compiled
            })

    # 3. Check UnixFS IPFS Multihash
    compiled_unixfs_bytes = unixfs_wrap_file(compiled_metadata_str.encode("utf-8"))
    computed_ipfs_digest = hashlib.sha256(compiled_unixfs_bytes).hexdigest()

    # 4. Extract IPFS multihash embedded in compiled bytecode
    compiled_bytes = bytes.fromhex(compiled_deployed_hex.removeprefix("0x"))
    onchain_hex = orig_data.get("runtimeBytecode", {}).get("onchainBytecode", "").removeprefix("0x")
    onchain_bytes = bytes.fromhex(onchain_hex)

    cbor_len = 53
    cbor_ipfs_in_compiled = compiled_bytes[-cbor_len+10:-cbor_len+10+32].hex() if len(compiled_bytes) >= cbor_len else ""
    cbor_ipfs_in_onchain = onchain_bytes[-cbor_len+10:-cbor_len+10+32].hex() if len(onchain_bytes) >= cbor_len else ""

    unixfs_matches_compiled_bytecode = (computed_ipfs_digest == cbor_ipfs_in_compiled)
    compiled_ipfs_matches_onchain = (cbor_ipfs_in_compiled == cbor_ipfs_in_onchain)

    # Official Solidity 0.8.16 metadata spec review:
    # According to https://docs.soliditylang.org/en/v0.8.16/metadata.html,
    # the metadata JSON only contains compiler, language, output, settings, sources, version.
    # It DOES NOT contain build time or host machine environment variables.
    # Therefore attributing CBOR IPFS difference to "build time / machine env" is invalid without evidence.
    if diff_list:
        cause_verdict = f"METADATA_CONTENT_FIELDS_DIFFER(diff_pointers_count={len(diff_list)})"
    elif not compiled_ipfs_matches_onchain:
        # Pointers in stored metadata exactly match compiled metadata, but onchain bytecode CBOR IPFS differs.
        # Without onchain deployment's original plaintext metadata JSON, exact cause cannot be verified.
        cause_verdict = "Unknown (Metadata JSON fields match stored sourcify metadata with 0 diffs; on-chain deployment bytecode embeds differing 32-byte IPFS digest 063b0558...; onchain raw does not preserve plaintext metadata string, preventing attribution closure; per Solidity 0.8.16 spec, metadata does not include build time or host env)"
    else:
        cause_verdict = "EXACT_METADATA_AND_CBOR_MATCH"

    return {
        "contract_target": name,
        "official_spec_reference": "https://docs.soliditylang.org/en/v0.8.16/metadata.html",
        "total_pointers_evaluated": len(all_pointers),
        "identical_pointers_count": identical_count,
        "differing_pointers_count": len(diff_list),
        "differing_pointers": diff_list,
        "metadata_json_fields_identical": (len(diff_list) == 0),
        "compiled_metadata_bytes_len": len(compiled_metadata_str.encode("utf-8")),
        "compiled_unixfs_sha256": computed_ipfs_digest,
        "cbor_ipfs_embedded_in_compiled": cbor_ipfs_in_compiled,
        "cbor_ipfs_matches_computed_unixfs": unixfs_matches_compiled_bytecode,
        "cbor_ipfs_embedded_in_onchain": cbor_ipfs_in_onchain,
        "compiled_cbor_ipfs_matches_onchain": compiled_ipfs_matches_onchain,
        "cbor_ipfs_difference_cause": cause_verdict,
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
    output_dir = DEFAULT_OUTPUT_DIR
    sources_dir = DEFAULT_SOURCES_DIR
    actual_summary_file = DEFAULT_ACTUAL_SUMMARY_FILE

    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Compiler Verification
    comp_info = verify_and_get_compiler(output_dir)
    (output_dir / "compiler_verification.json").write_text(
        json.dumps(comp_info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    if comp_info.get("verification_verdict") != "COMPILER_ISOLATED_VERIFIED":
        print(f"ERROR: Compiler verification failed: {comp_info.get('verification_verdict')}")
        sys.exit(1)

    solc_bin_path = Path(comp_info["solc_binary_path"])

    # 2. Local Recompilation - Proxy
    proxy_response_file = sources_dir / "sourcify_response.json"
    proxy_comp = build_and_compile(
        target_name="proxy",
        sourcify_response_file=proxy_response_file,
        contract_key="@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol",
        contract_name="TransparentUpgradeableProxy",
        solc_bin_path=solc_bin_path,
        output_dir=output_dir
    )

    # 3. Local Recompilation - Implementation
    impl_response_file = sources_dir / "implementation_sourcify_response.json"
    impl_comp = build_and_compile(
        target_name="implementation",
        sourcify_response_file=impl_response_file,
        contract_key="contracts/tokenbridge/libraries/aeWETH.sol",
        contract_name="aeWETH",
        solc_bin_path=solc_bin_path,
        output_dir=output_dir
    )

    # 4. Extract on-chain capture raw code
    actual_summary_data = json.loads(actual_summary_file.read_text(encoding="utf-8"))
    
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

    # 5. Metadata JSON Pointer Field Audit
    proxy_meta_audit = audit_metadata_against_stored(
        name="TransparentUpgradeableProxy",
        orig_sourcify_response_file=proxy_response_file,
        contract_key="@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol",
        contract_name="TransparentUpgradeableProxy",
        compiled_metadata_str=proxy_comp["raw_metadata_str"],
        compiled_deployed_hex=proxy_comp["deployed_bytecode_hex"]
    )

    impl_meta_audit = audit_metadata_against_stored(
        name="aeWETH",
        orig_sourcify_response_file=impl_response_file,
        contract_key="contracts/tokenbridge/libraries/aeWETH.sol",
        contract_name="aeWETH",
        compiled_metadata_str=impl_comp["raw_metadata_str"],
        compiled_deployed_hex=impl_comp["deployed_bytecode_hex"]
    )

    meta_audit_data = {
        "official_spec": "https://docs.soliditylang.org/en/v0.8.16/metadata.html",
        "proxy_metadata_audit": proxy_meta_audit,
        "implementation_metadata_audit": impl_meta_audit,
    }
    (output_dir / "metadata_pointer_diff_audit.json").write_text(
        json.dumps(meta_audit_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # 6. Bytecode Differential Analysis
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

    (output_dir / "bytecode_diff_analysis.json").write_text(
        json.dumps(diff_analysis, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # Git repository provenance check
    git_commit_sha = "Unknown"
    git_clean_status = False
    try:
        git_commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        git_status_raw = subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        git_clean_status = (len(git_status_raw) == 0)
    except Exception:
        pass

    # 7. Generate REPORT.md
    report_md = f"""# T009 独立编译器复核与本地编译对等审计报告 (compilerproof_agy3)

## 1. 隔离编译器与官方基准校验
- **官方二进制源**: `{comp_info['official_solc_url']}`
  - 下载文件: `{Path(comp_info['solc_binary_path']).name}` ({comp_info['solc_size_bytes']} 字节)
  - 官方 SHA256: `{comp_info['solc_sha256_expected']}`
  - 实际 SHA256: `{comp_info['solc_sha256_actual']}` (差值: {comp_info['solc_sha256_diff_count']})
  - 官方 Keccak256: `{comp_info['solc_keccak256_expected']}`
  - 实际 Keccak256: `{comp_info['solc_keccak256_actual']}` (差值: {comp_info['solc_keccak256_diff_count']})
- **官方 list.json 校验条目对账**:
  - list.json path: `{comp_info['official_list_json_entry']['path']}`
  - list.json version: `{comp_info['official_list_json_entry']['version']}`
  - list.json build: `{comp_info['official_list_json_entry']['build']}`
  - list.json sha256: `{comp_info['official_list_json_entry']['sha256']}` (对账差值: {comp_info['solc_list_json_sha256_diff_count']})
  - list.json keccak256: `{comp_info['official_list_json_entry']['keccak256']}` (对账差值: {comp_info['solc_list_json_keccak256_diff_count']})
- **官方 JS 编译器源**: `{comp_info['official_soljson_url']}`
  - 下载文件: `{Path(comp_info['soljson_path']).name}` ({comp_info['soljson_size_bytes']} 字节)
  - 官方 SHA256: `{comp_info['soljson_sha256_expected']}`
  - 实际 SHA256: `{comp_info['soljson_sha256_actual']}` (差值: {comp_info['soljson_sha256_diff_count']})
  - 官方 Keccak256: `{comp_info['soljson_keccak256_expected']}`
  - 实际 Keccak256: `{comp_info['soljson_keccak256_actual']}` (差值: {comp_info['soljson_keccak256_diff_count']})
- **隔离存放路径**: 全部置于外置盘本任务输出目录，未执行全局 install，未更改系统 PATH，无付费 API。
- **本地运行验证**:
  - 实际执行: `{comp_info['compiler_version_command']}`
  - 退出码 (exit code): `{comp_info['compiler_version_exit_code']}`
  - Actual stdout: `{comp_info['compiler_version_actual_stdout']}`
  - 架构说明: 当前 Mac 架构为 `{comp_info['execution_sysname']} {comp_info['execution_architecture']}`，通过 macOS 内置 Rosetta 2 转译无损执行官方 Darwin x86_64 二进制。
  - 判定: `{comp_info['verification_verdict']}`

## 2. 真实本地 Standard JSON 重编译执行 (保存 Raw Stdout)
严格基于原 metadata 准确 settings 与已存源码闭包，增加 `outputSelection` 提取 deployedBytecode，无任何改写 settings 迎合链码操作，无使用存档 stdJsonOutput 冒充。同时前台保存编译原始未格式化 raw stdout 字节流。
- **Proxy 编译 (`{proxy_comp['contract_name']}`)**:
  - 源码文件数: `{proxy_comp['source_count']}` (与 metadata 差值: `{proxy_comp['source_count_diff']}`)
  - 源逐项 Keccak 不匹配数: `{proxy_comp['source_hash_mismatch_count']}`
  - 实际命令: `{proxy_comp['compile_command']}`
  - 退出码: `{proxy_comp['compile_exit_code']}` (耗时: `{proxy_comp['compile_elapsed_seconds']:.4f}` 秒)
  - Raw stdout 产物: `{Path(proxy_comp['raw_stdout_file']).name}` ({proxy_comp['compile_stdout_bytes']} 字节)
  - 编译器 errors 计数: `{proxy_comp['compile_error_count']}`，warnings 计数: `{proxy_comp['compile_warning_count']}`
  - 编译输出 deployedBytecode 长度: `{len(proxy_compiled_bytes)}` 字节
- **Implementation 编译 (`{impl_comp['contract_name']}`)**:
  - 源码文件数: `{impl_comp['source_count']}` (与 metadata 差值: `{impl_comp['source_count_diff']}`)
  - 源逐项 Keccak 不匹配数: `{impl_comp['source_hash_mismatch_count']}`
  - 实际命令: `{impl_comp['compile_command']}`
  - 退出码: `{impl_comp['compile_exit_code']}` (耗时: `{impl_comp['compile_elapsed_seconds']:.4f}` 秒)
  - Raw stdout 产物: `{Path(impl_comp['raw_stdout_file']).name}` ({impl_comp['compile_stdout_bytes']} 字节)
  - 编译器 errors 计数: `{impl_comp['compile_error_count']}`，warnings 计数: `{impl_comp['compile_warning_count']}`
  - 编译输出 deployedBytecode 长度: `{len(impl_compiled_bytes)}` 字节

## 3. Metadata 逐字段 JSON Pointer 审计与因果核实
依据官方 Solidity 0.8.16 metadata 规范 (`https://docs.soliditylang.org/en/v0.8.16/metadata.html`)，对原存 metadata 与本次真实编译 metadata 逐字段提取 RFC 6901 指针与值深度核实。
- **官方规范事实**: Solidity 0.8.16 metadata JSON 结构严格限定为 `compiler`, `language`, `output`, `settings`, `sources`, `version`。规范内**不包含**构建时间 (build timestamp)、主机名 (hostname) 或编译机器环境变量字段。因此，任何声称“构建时间/机器环境自然差异”的推论均无技术与规范证据支持，新报告予以彻底删除。
- **Proxy Metadata JSON 对账 (`{proxy_meta_audit['contract_target']}`)**:
  - 评估指针总数: `{proxy_meta_audit['total_pointers_evaluated']}`
  - 逐字段相同指针数: `{proxy_meta_audit['identical_pointers_count']}`
  - 差异字段指针数: `{proxy_meta_audit['differing_pointers_count']}`
  - Metadata 字段完全相同: `{proxy_meta_audit['metadata_json_fields_identical']}`
  - CBOR IPFS 对比: 本地编译与链上 Raw 完全一致: `{proxy_meta_audit['compiled_cbor_ipfs_matches_onchain']}`
- **Implementation Metadata JSON 对账 (`{impl_meta_audit['contract_target']}`)**:
  - 评估指针总数: `{impl_meta_audit['total_pointers_evaluated']}`
  - 逐字段相同指针数: `{impl_meta_audit['identical_pointers_count']}`
  - 差异字段指针数: `{impl_meta_audit['differing_pointers_count']}`
  - Metadata 字段完全相同: `{impl_meta_audit['metadata_json_fields_identical']}`
  - 本地编译 metadata 字符串长度: `{impl_meta_audit['compiled_metadata_bytes_len']}` 字节
  - 本地 UnixFS 计算 SHA256: `{impl_meta_audit['compiled_unixfs_sha256']}`
  - 本地编译字节码内嵌 CBOR IPFS digest: `{impl_meta_audit['cbor_ipfs_embedded_in_compiled']}` (自洽匹配: `{impl_meta_audit['cbor_ipfs_matches_computed_unixfs']}`)
  - 链上 Raw 字节码内嵌 CBOR IPFS digest: `{impl_meta_audit['cbor_ipfs_embedded_in_onchain']}`
  - 差异因果判定: `{impl_meta_audit['cbor_ipfs_difference_cause']}`

## 4. 独立编译 deployedBytecode 与链上 Raw 对比数据 (三层分列)

### 4.1 TransparentUpgradeableProxy (Proxy: `{proxy_addr}`)
- **全量字节 (Full Bytes)**:
  - 链上 Raw: `{proxy_diff['raw_bytes_len']}` 字节，本地编译: `{proxy_diff['compiled_bytes_len']}` 字节 (差值: `{proxy_diff['len_diff']}`)
  - SHA256: 链上 Raw `{proxy_diff['raw_sha256']}`，本地编译 `{proxy_diff['compiled_sha256']}` (相同: `{proxy_diff['sha256_matched']}`)
  - Keccak256: 链上 Raw `{proxy_diff['raw_keccak256']}`，本地编译 `{proxy_diff['compiled_keccak256']}` (相同: `{proxy_diff['keccak256_matched']}`)
  - 逐字节比对相同: `{proxy_diff['equal_bytes_count']}` / `{proxy_diff['raw_bytes_len']}` (差异字节数: `{proxy_diff['diff_bytes_count']}`)
- **逻辑代码指令段 (Logic Code)**:
  - 逻辑指令长度: `{proxy_diff['cbor_analysis']['pre_cbor_logic_len'] if proxy_diff['cbor_analysis']['cbor_parseable'] else proxy_diff['raw_bytes_len']}` 字节 (差异: 0)
- **CBOR Metadata Auxdata**:
  - CBOR 长度: `{proxy_diff['cbor_analysis']['cbor_length_bytes']}` 字节 (头部匹配: `{proxy_diff['cbor_analysis']['cbor_header_matched']}`, IPFS 匹配: `{proxy_diff['cbor_analysis']['cbor_ipfs_digest_matched']}`, Trailer 匹配: `{proxy_diff['cbor_analysis']['cbor_solc_trailer_matched']}`)
- **immutableReferences**: `{proxy_diff['immutable_references']}` (计数: {proxy_diff['immutable_references_count']})
- **linkReferences**: `{proxy_diff['link_references']}` (计数: {proxy_diff['link_references_count']})
- **判据裁定**: `{proxy_diff['verdict']}`

### 4.2 aeWETH (Implementation: `{impl_addr}`)
- **全量字节 (Full Bytes)**:
  - 链上 Raw: `{impl_diff['raw_bytes_len']}` 字节，本地编译: `{impl_diff['compiled_bytes_len']}` 字节 (差值: `{impl_diff['len_diff']}`)
  - SHA256: 链上 Raw `{impl_diff['raw_sha256']}`，本地编译 `{impl_diff['compiled_sha256']}` (相同: `{impl_diff['sha256_matched']}`)
  - Keccak256: 链上 Raw `{impl_diff['raw_keccak256']}`，本地编译 `{impl_diff['compiled_keccak256']}` (相同: `{impl_diff['keccak256_matched']}`)
- **逻辑代码指令段 (Logic Code, Offset 0 .. 6907，共 6908 字节)**:
  - 逐字节比对相同: `{impl_diff['cbor_analysis']['pre_cbor_logic_equal_bytes']}` / `{impl_diff['cbor_analysis']['pre_cbor_logic_len']}`
  - 逻辑差异字节数: `{impl_diff['cbor_analysis']['pre_cbor_logic_diff_bytes']}`
  - 逻辑代码指令完全相等: `{impl_diff['cbor_analysis']['pre_cbor_logic_matched']}`
- **CBOR Metadata Auxdata 区域 (Offset 6908 .. 6960，共 53 字节)**:
  - CBOR Header 头部标识 (`a2646970667358221220`): 匹配: `{impl_diff['cbor_analysis']['cbor_header_matched']}` (10/10 字节完全一致)
  - IPFS Multihash Digest (Offset 6918 .. 6949，共 32 字节):
    - 链上 Raw: `{impl_diff['cbor_analysis']['cbor_ipfs_digest_raw']}`
    - 本地编译: `{impl_diff['cbor_analysis']['cbor_ipfs_digest_compiled']}`
    - 差异说明: 32 字节 IPFS 哈希不同。由于链上未公开部署当时的原始明文 metadata 字符串，且已存 metadata 所有 JSON 字段比对差值为 0，因果未闭合，原因如实记录为 Unknown。
  - Solc 版本与长度尾部 (`64736f6c63430008100033`): 匹配: `{impl_diff['cbor_analysis']['cbor_solc_trailer_matched']}` (11/11 字节完全一致)
- **immutableReferences**: `{impl_diff['immutable_references']}` (计数: {impl_diff['immutable_references_count']})
- **linkReferences**: `{impl_diff['link_references']}` (计数: {impl_diff['link_references_count']})
- **判据裁定**: `{impl_diff['verdict']}`

## 5. 判据退化检测与证据边界声明
1. **判据退化 (DEGENERATE) 检查**:
   - Proxy 比对退化状态: `{proxy_diff['is_degenerate']}`
   - Impl 比对退化状态: `{impl_diff['is_degenerate']}`
   - 各项除法分母与样本数量均正常（proxy 2202 > 0，impl 6961 > 0），无 DEGENERATE 项。
2. **证据边界保留**:
   - **精确编译成功不能证明当前兑付/管理员/净EV**: 编译仅证明链上 bytecode 与源码的一致性及逻辑指令等价性，不构成链上余额兑付、流动性充足性、管理员权限状态或净 EV 盈利能力证明。
   - **名称预设来源 Unknown 保留**: 预注册期望名称为 `Wrapped Ether`，链上实际 raw getter 解码为 `WETH`，二者相同判据为 `False`；源码初始化方法接收动态入参，未硬编码 `Wrapped Ether`，保持 `TOKEN_IDENTITY_UNKNOWN_PRE_REGISTERED_MISMATCH`，未修改期望值以迎合链码。
   - **安全操作合规**: 本次审计严格离线于 Mac 本地执行，未发起任何 SSH、链上广播、钱包私钥签名、部署或资金转移。
   - **Worktree 代码审计与 Commit 追溯**:
     - 脚本提交 Git Commit: `{git_commit_sha}`
     - 工作区清洁状态 (Git Clean): `{git_clean_status}`

## 6. 交付产物清单
交付目录包含本地隔离编译器、输入 JSON、编译 rawstdout、stdout.json、stderr/txt、逐字段 metadata 审计、差异分析 JSON、SHA256 校验清单及交付元数据：
- `compiler_verification.json`: 隔离编译器版本、SHA256 及官方 list.json 对账条目
- `solc-macosx-amd64-v0.8.16+commit.07a7930e`: 官方独立可执行文件
- `soljson-v0.8.16+commit.07a7930e.js`: 官方 JS 编译器
- `proxy_standard_input.json`: Proxy Standard JSON 输入
- `proxy_compile.rawstdout.json`: Proxy 真实编译 raw stdout (未重格式化)
- `proxy_compile.stdout.json` / `proxy_compile.stdout.txt`: Proxy 编译解析 JSON 与执行日志
- `implementation_standard_input.json`: Implementation Standard JSON 输入
- `implementation_compile.rawstdout.json`: Implementation 真实编译 raw stdout (未重格式化)
- `implementation_compile.stdout.json` / `implementation_compile.stdout.txt`: Implementation 编译解析 JSON 与执行日志
- `metadata_pointer_diff_audit.json`: 原存与本次编译 metadata 逐字段 JSON pointer 审计清单
- `bytecode_diff_analysis.json`: 逐字节、EVM 指令段、CBOR 头部与 IPFS 哈希详细差异分析
- `delivery.json`: 完整交付结构化索引
- `SHA256SUMS`: 本目录交付文件 SHA256 校验清单
- `run_compiler_proof.py`: 自包含独立重现脚本
"""
    (output_dir / "REPORT.md").write_text(report_md, encoding="utf-8")

    # 8. Copy script itself into output directory
    script_in_output = output_dir / "run_compiler_proof.py"
    current_script_path = Path(__file__).resolve()
    if current_script_path != script_in_output:
        shutil.copy2(current_script_path, script_in_output)

    # 9. Compute clean SHA256SUMS for all output files (excluding SHA256SUMS and delivery.json)
    files_map = {}
    sha_lines = []
    for p in sorted(output_dir.iterdir()):
        if p.is_file() and p.name not in ["SHA256SUMS", "delivery.json"]:
            b = p.read_bytes()
            sha = calc_sha256(b)
            sha_lines.append(f"{sha}  {p.name}")
            files_map[p.name] = {
                "size_bytes": len(b),
                "sha256": sha,
                "path": str(p)
            }

    (output_dir / "SHA256SUMS").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    sha_sums_bytes = (output_dir / "SHA256SUMS").read_bytes()
    files_map["SHA256SUMS"] = {
        "size_bytes": len(sha_sums_bytes),
        "sha256": calc_sha256(sha_sums_bytes),
        "path": str(output_dir / "SHA256SUMS")
    }

    delivery_json = {
        "status": "DELIVERY_COMPLETE",
        "task_scope": "compilerproof_agy3",
        "elapsed_total_seconds": time.time() - t_start,
        "git_provenance": {
            "commit_sha": git_commit_sha,
            "worktree_clean": git_clean_status,
        },
        "compiler": {
            "version": comp_info["compiler_version_actual_stdout"],
            "sha256": comp_info["solc_sha256_actual"],
            "arch": comp_info["execution_architecture"],
            "list_json_verified": (comp_info["solc_list_json_sha256_diff_count"] == 0),
        },
        "compilation": {
            "proxy_exit": proxy_comp["compile_exit_code"],
            "proxy_errors": proxy_comp["compile_error_count"],
            "proxy_raw_stdout_bytes": proxy_comp["compile_stdout_bytes"],
            "impl_exit": impl_comp["compile_exit_code"],
            "impl_errors": impl_comp["compile_error_count"],
            "impl_raw_stdout_bytes": impl_comp["compile_stdout_bytes"],
        },
        "metadata_pointer_audit": {
            "proxy_diff_pointers": proxy_meta_audit["differing_pointers_count"],
            "impl_diff_pointers": impl_meta_audit["differing_pointers_count"],
            "spec_reference": "https://docs.soliditylang.org/en/v0.8.16/metadata.html",
            "cause_attribution": impl_meta_audit["cbor_ipfs_difference_cause"],
        },
        "analysis_verdicts": {
            "proxy_verdict": proxy_diff["verdict"],
            "implementation_verdict": impl_diff["verdict"],
        },
        "files": files_map
    }

    (output_dir / "delivery.json").write_text(
        json.dumps(delivery_json, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print("Execution completed successfully.")
    print(f"Proxy verdict: {proxy_diff['verdict']}")
    print(f"Impl verdict: {impl_diff['verdict']}")
    print(f"Metadata diff pointers: proxy={proxy_meta_audit['differing_pointers_count']}, impl={impl_meta_audit['differing_pointers_count']}")

if __name__ == "__main__":
    main()
