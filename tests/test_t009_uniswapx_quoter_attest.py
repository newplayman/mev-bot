"""tests/test_t009_uniswapx_quoter_attest.py: Comprehensive test suite for OrderQuoter attestation tool.

Covers:
  - Byte mismatch / byte flip calculations
  - Empty bytecode / no data handling
  - Malformed CBOR length parsing
  - Source change & missing dependencies discovery
  - Compiler error handling under missing dependencies
  - Link references & immutable references accounting
  - Worker census re-evaluation & degeneracy triggers (n < 5, zero denominator)
  - Optimizer config changes in bounded matrix
  - End-to-end attestation execution with actual probe and supplied sources
"""

import hashlib
import json
import os
import sys
import tempfile
import pytest

from tools.chain_census.t009_uniswapx_quoter_attest import (
    DEFAULT_PROBE_PATH,
    DEFAULT_QUOTER_SOURCES_DIR,
    DEFAULT_SOURCES_DIR,
    DEFAULT_SOLC_PATH,
    DEFAULT_WORKER_CENSUS_PATH,
    parse_solidity_cbor,
    extract_runtime_from_probe,
    probe_local_compiler,
    read_supplied_sources,
    calculate_byte_diff,
    run_solc_matrix,
    reevaluate_worker_census,
    assemble_attestation_verdict,
    execute_attestation,
)


def test_runtime_extraction_and_cbor_parsing():
    """Verify runtime extraction from probe and CBOR parsing to solc 0.8.30."""
    assert os.path.exists(DEFAULT_PROBE_PATH)
    with open(DEFAULT_PROBE_PATH, "r", encoding="utf-8") as f:
        probe_data = json.load(f)

    runtime_info = extract_runtime_from_probe(probe_data)
    assert runtime_info["target_address"] == "0x00000000a3db63df9078cbf3df88b4cadd5a7f58"
    assert runtime_info["chain_id"] == 4663
    assert runtime_info["raw_bytecode_bytes"] == 3709
    assert runtime_info["raw_bytecode_sha256"] == "b9ae999d8bf3e1f38f3d70f3ce02dad73525d49c1583ca418d20f92bdf9dc167"

    cbor_meta = runtime_info["cbor_metadata"]
    assert cbor_meta["valid"] is True
    assert cbor_meta["cbor_length"] == 51
    assert cbor_meta["solc_version"] == "0.8.30"
    assert cbor_meta["stripped_bytecode_bytes"] == 3656
    assert cbor_meta["ipfs_hash"] is not None


def test_cbor_malformed_length_and_corrupt_bytecode():
    """Verify robust error reporting when CBOR length header is malformed or exceeds bounds."""
    # Bytecode too short
    short_res = parse_solidity_cbor(b"\x00")
    assert short_res["valid"] is False
    assert "too short" in short_res["error"]

    # CBOR length header claims 100 bytes but only 10 bytes available
    corrupt_bytes = b"\x00" * 8 + int(100).to_bytes(2, "big")
    corrupt_res = parse_solidity_cbor(corrupt_bytes)
    assert corrupt_res["valid"] is False
    assert "Invalid CBOR length header" in corrupt_res["error"]

    # Zero length header
    zero_len_bytes = b"\x00" * 8 + int(0).to_bytes(2, "big")
    zero_res = parse_solidity_cbor(zero_len_bytes)
    assert zero_res["valid"] is False


def test_byte_diff_exact_match_and_byte_flip():
    """Verify exact match metric and flipped byte count."""
    sample = b"\xaa\xbb\xcc\xdd\xee"
    exact = calculate_byte_diff(sample, sample)
    assert exact["exact_match"] is True
    assert exact["length_delta"] == 0
    assert exact["total_mismatches"] == 0
    assert exact["common_prefix_bytes"] == 5

    # Flip 1 byte at index 2
    flipped = bytearray(sample)
    flipped[2] = 0x00
    diff = calculate_byte_diff(bytes(flipped), sample)
    assert diff["exact_match"] is False
    assert diff["length_delta"] == 0
    assert diff["mismatches_in_overlap"] == 1
    assert diff["total_mismatches"] == 1
    assert diff["first_diff_offset"] == 2
    assert diff["common_prefix_bytes"] == 2
    assert diff["common_suffix_bytes"] == 2


def test_byte_diff_length_mismatch_and_empty():
    """Verify calculation when bytecode lengths differ or one side is empty."""
    code_a = b"\x11\x22\x33"
    code_b = b"\x11\x22\x33\x44\x55"

    diff = calculate_byte_diff(code_a, code_b)
    assert diff["exact_match"] is False
    assert diff["length_delta"] == -2
    assert diff["mismatches_in_overlap"] == 0
    assert diff["trailing_length_mismatch"] == 2
    assert diff["total_mismatches"] == 2

    # Empty comparison
    empty_diff = calculate_byte_diff(b"", code_b)
    assert empty_diff["exact_match"] is False
    assert empty_diff["compiled_bytes"] == 0
    assert empty_diff["length_delta"] == -5
    assert empty_diff["total_mismatches"] == 5


def test_read_supplied_sources_and_missing_dependencies():
    """Verify source scanning discovers imported files and flags missing dependencies."""
    sources, meta, missing_deps = read_supplied_sources(
        DEFAULT_QUOTER_SOURCES_DIR,
        DEFAULT_SOURCES_DIR,
    )
    assert "lens/OrderQuoter.sol" in sources
    assert "interfaces/IReactorCallback.sol" in sources
    assert "interfaces/IReactor.sol" in sources
    assert "base/ReactorStructs.sol" in sources

    # OrderQuoter imports ReactorStructs which imports IValidationCallback and ERC20
    assert "interfaces/IValidationCallback.sol" in missing_deps
    assert "solmate/src/tokens/ERC20.sol" in missing_deps


def test_local_compiler_probe():
    """Verify local compiler identity at DEFAULT_SOLC_PATH is 0.8.26."""
    info = probe_local_compiler(DEFAULT_SOLC_PATH)
    assert info["available"] is True
    assert info["version"] == "0.8.26"
    assert "commit" in info["commit"]


def test_worker_census_reevaluation_and_degeneracy():
    """Verify worker census re-evaluation and degeneration handling."""
    # Existing census file should evaluate valid
    res = reevaluate_worker_census(DEFAULT_WORKER_CENSUS_PATH)
    assert res["is_degenerate"] is False
    assert res["total_orders"] == 67
    assert res["successful_encodings"] == 67
    assert res["failed_encodings"] == 0
    assert res["success_rate"] == 1.0
    assert res["worker_verdict_verified"] is True

    # Degeneracy test: n = 0
    temp_dir = tempfile.mkdtemp()
    zero_file = os.path.join(temp_dir, "zero_census.json")
    with open(zero_file, "w", encoding="utf-8") as f:
        json.dump({"metrics": {"total_orders": 0, "successful_encodings": 0, "failed_encodings": 0}}, f)

    zero_res = reevaluate_worker_census(zero_file)
    assert zero_res["is_degenerate"] is True
    assert zero_res["status"] == "DEGENERATE_ZERO_SAMPLE"

    # Degeneracy test: small sample n = 3 (< min_sample 5)
    small_file = os.path.join(temp_dir, "small_census.json")
    with open(small_file, "w", encoding="utf-8") as f:
        json.dump({"metrics": {"total_orders": 3, "min_sample_size": 5, "successful_encodings": 3, "failed_encodings": 0}}, f)

    small_res = reevaluate_worker_census(small_file)
    assert small_res["is_degenerate"] is True
    assert small_res["status"] == "DEGENERATE_SMALL_SAMPLE"


def test_supplied_only_matrix_compiler_errors():
    """Verify that compiling without injected stubs yields compiler errors due to missing dependencies."""
    sources, _, _ = read_supplied_sources(DEFAULT_QUOTER_SOURCES_DIR, DEFAULT_SOURCES_DIR)
    deployed_mock = b"\x00" * 3709

    matrix = run_solc_matrix(DEFAULT_SOLC_PATH, sources, deployed_mock, deployed_mock)
    assert len(matrix) == 8
    for cfg in matrix:
        assert cfg["compilation_success"] is False
        assert cfg["binary_empty"] is True
        assert cfg["compiler_errors_count"] >= 1


def test_injected_fixtures_link_and_immutable_accounting():
    """Verify that injected fixtures produce binaries without unresolved link references."""
    sources, _, _ = read_supplied_sources(DEFAULT_QUOTER_SOURCES_DIR, DEFAULT_SOURCES_DIR)
    from tools.chain_census.t009_uniswapx_quoter_attest import STUB_FIXTURES
    sources.update(STUB_FIXTURES)

    deployed_mock = b"\x00" * 3709
    matrix = run_solc_matrix(DEFAULT_SOLC_PATH, sources, deployed_mock, deployed_mock)
    assert len(matrix) == 8
    for cfg in matrix:
        assert cfg["compilation_success"] is True
        assert cfg["binary_empty"] is False
        assert cfg["has_link_references"] is False
        assert cfg["has_immutable_references"] is False
        assert cfg["compiled_raw_length"] > 2000


def test_end_to_end_attestation_and_artifact_generation():
    """Verify full end-to-end attestation execution and artifact writing."""
    out_temp = tempfile.mkdtemp()
    res = execute_attestation(out_dir=out_temp)

    assert os.path.exists(res["report_path"])
    assert os.path.exists(res["matrix_path"])
    assert os.path.exists(res["missing_path"])

    verdict = res["full_report"]["attestation_verdict"]
    assert verdict["verdict_code"] == "MISMATCH_COMPILER_AND_DEPENDENCIES"
    assert verdict["chain_compiler_version"] == "0.8.30"
    assert verdict["local_compiler_version"] == "0.8.26"
    assert verdict["compiler_version_patch_delta"] == -4
    assert verdict["missing_dependencies_count"] == 2
    assert verdict["supplied_compilation_successes"] == 0
    assert verdict["fixture_compilation_successes"] == 8
