"""test_t008_offline_shadow_experiment_manifest.py

Comprehensive offline test suite for T-008 shadow experiment manifests.
Strictly adheres to:
- No network / RPC / HTTP / subprocess execution
- Retain fixtures with mkdtemp under external TMPDIR (NO file deletions / unlink / rmtree)
- Negative findings accepted; no hardcoded static conclusions
- Exclusion of degenerate bins (n < 5) from primary solvency; NO financial cert from n alone
- Integrity checks covering all 5 primary review feedback points:
  1. Sixfield actual call join key + separate identities + exact UTF8 hexstring hashing (not hex bytes)
  2. No tx_hash or chain_id in raw candidate records
  3. Owner/callfrom (0x25f...) vs Executor/to (0x742...) distinction and inversion fixtures
  4. Historical binary under /home/ubuntu/hotpath source reference only; proposed destination under /data/hotpath_gates/<source_sha>/... default NOT_STAGED_NOT_RUNTIME_CERTIFIED; planned argv points /data path only
  5. Dynamic local M source actual SHA256 and bytes computation + retained accepted reference + changed byte hash detection
  6. changedwatchlistSHA
  7. whitelist missing pool
  8. dangling index
  9. source 32-byte / 20-byte ID validation
  10. nonunique trial paths
  11. unsigned flags
  12. P4 default paused
  13. min 3600 valid not bootstrap
  14. footer unknown (never fabricate rc0/time)
  15. default authorization null (DATA_UNKNOWN)
  16. do not add two offset cash
  17. end-to-end 10 manifests validation and supervisor compatibility
"""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import pytest

repo_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(repo_root))

from tools.chain_census.t008_offline_shadow_experiment_manifest import (
    DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
    DEFAULT_OUT_DIR,
    DEFAULT_OWNER_CALL_FROM_ADDRESS,
    DISALLOWED_SECURITY_TOKENS,
    HISTORICAL_BLOCK_FINAL_BINARY_PATH,
    PINNED_BLOCK_FINAL_BINARY_SHA256,
    PINNED_BLOCK_FINAL_SOURCE_SHA,
    PLANNED_ENGINE_SECONDS,
    PROPOSED_BLOCK_FINAL_BINARY_PATH,
    READONLY_DEFAULT_BASELINE_FILLSIM,
    READONLY_DEFAULT_BASELINE_TRACEGAS,
    READONLY_DEFAULT_DECISION_TABLE,
    READONLY_DEFAULT_EXP_CFG,
    READONLY_DEFAULT_LOCAL_M_SOURCE,
    READONLY_DEFAULT_T007B_DIR,
    READONLY_DEFAULT_T007M_ACCEPTANCE,
    READONLY_DEFAULT_TRIALS_DIR,
    REQUIRED_VALID_SECONDS,
    ShadowExperimentManifestBuilder,
    compute_calldata_utf8_sha256,
    compute_local_m_source_verification,
    compute_sha256_and_bytes,
    derive_and_verify_execution_identity,
    evaluate_completion_footer,
    evaluate_offset_cash_rule,
    evaluate_sample_degeneration,
    extract_candidate_join_key,
    read_and_validate_baseline_row_identities,
    validate_dest_paths,
    validate_execution_window,
    validate_pool_id_format,
    validate_security_flags,
)

# Optional import of readonly supervisor validator
sup_dir = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_extended78_staging"
)
if sup_dir.exists():
    sys.path.insert(0, str(sup_dir))
    import t007_single_shadow_supervisor as supervisor
else:
    supervisor = None


def create_retained_tmpdir(prefix: str = "t008_fixture_") -> Path:
    """Create a retained fixture directory using mkdtemp under TMPDIR without cleanup."""
    base_tmp = os.environ.get("TMPDIR", None)
    temp_dir = tempfile.mkdtemp(prefix=prefix, dir=base_tmp)
    return Path(temp_dir)


def test_sixfield_actualcall_join_key_and_utf8_hashing():
    """Fix 1: Sixfield join key (calldata_utf8_sha256,target_block_hash,from,to,gas,value) and UTF8 hashing."""
    # Test calldata UTF8 hexstring hashing vs raw bytes hashing
    sample_calldata = "0x38c73b700000000000000000000000000000000000000000000000000000000000000040"
    utf8_hash = compute_calldata_utf8_sha256(sample_calldata)
    expected_utf8 = hashlib.sha256(sample_calldata.encode("utf-8")).hexdigest()
    assert utf8_hash == expected_utf8

    # Ensure it is NOT decoded hex bytes hashing (bytes.fromhex)
    raw_hex_bytes = bytes.fromhex(sample_calldata[2:])
    hex_bytes_hash = hashlib.sha256(raw_hex_bytes).hexdigest()
    assert utf8_hash != hex_bytes_hash, "Must strictly use UTF-8 string hashing, not hex bytes"

    # Test baseline row extraction and validation
    if READONLY_DEFAULT_BASELINE_FILLSIM.exists() and READONLY_DEFAULT_BASELINE_TRACEGAS.exists():
        row_eval = read_and_validate_baseline_row_identities(
            fillsim_path=READONLY_DEFAULT_BASELINE_FILLSIM,
            tracegas_path=READONLY_DEFAULT_BASELINE_TRACEGAS,
            max_rows=5,
        )
        assert row_eval["status"] == "VALIDATED"
        assert row_eval["rows_compared"] > 0
        assert row_eval["calldata_hashing_exact_utf8_verified"] is True
        for comp in row_eval["row_comparisons"]:
            assert len(comp["calldata_utf8_sha256"]) == 64
            assert comp["from"] == DEFAULT_OWNER_CALL_FROM_ADDRESS
            assert comp["to"] == DEFAULT_EXECUTOR_CONTRACT_ADDRESS
            assert comp["target_block_hash"].startswith("0x")


def test_no_chain_id_or_tx_hash_in_raw_candidate():
    """Fix 1: Raw candidate row must NOT contain chain_id or tx_hash; error if present."""
    valid_record = {
        "calldata": "0x12345678",
        "target_block_hash": "0x" + "a" * 64,
        "from": DEFAULT_OWNER_CALL_FROM_ADDRESS,
        "to": DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
        "gas": "0xde2b0",
        "value": "0x0",
        "order_id": "ord-123",
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "offset": 0,
    }
    extracted = extract_candidate_join_key(valid_record)
    assert extracted["has_chain_id"] is False
    assert extracted["has_tx_hash"] is False
    assert len(extracted["six_field_join_key"]) == 6

    # Erroneous inclusion of chain_id
    bad_record_chain = dict(valid_record, chain_id=56)
    with pytest.raises(ValueError) as excinfo:
        extract_candidate_join_key(bad_record_chain)
    assert "UNEXPECTED_CHAIN_ID_IN_RAW_CANDIDATE" in str(excinfo.value)

    # Erroneous inclusion of tx_hash
    bad_record_tx = dict(valid_record, tx_hash="0x" + "b" * 64)
    with pytest.raises(ValueError) as excinfo:
        extract_candidate_join_key(bad_record_tx)
    assert "UNEXPECTED_TX_HASH_IN_RAW_CANDIDATE" in str(excinfo.value)


def test_owner_vs_executor_distinction_and_inversion_fixture():
    """Fix 2: Distinguish owner/callfrom (0x25f...) from executor/to (0x742...); detect inversion."""
    # Valid derived identity
    res = derive_and_verify_execution_identity(
        cfg_owner=DEFAULT_OWNER_CALL_FROM_ADDRESS,
        raw_from=DEFAULT_OWNER_CALL_FROM_ADDRESS,
        raw_executor=DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
        raw_to=DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
    )
    assert res["owner_address"] == DEFAULT_OWNER_CALL_FROM_ADDRESS
    assert res["call_from"] == DEFAULT_OWNER_CALL_FROM_ADDRESS
    assert res["executor_contract_address"] == DEFAULT_EXECUTOR_CONTRACT_ADDRESS
    assert res["executor_to"] == DEFAULT_EXECUTOR_CONTRACT_ADDRESS
    assert res["owner_is_executor"] is False
    assert res["owner_labeled_as_executor"] is False

    # Inversion fixture: owner and executor swapped
    with pytest.raises(ValueError) as excinfo:
        derive_and_verify_execution_identity(
            cfg_owner=DEFAULT_OWNER_CALL_FROM_ADDRESS,
            raw_from=DEFAULT_EXECUTOR_CONTRACT_ADDRESS,  # Inverted!
            raw_executor=DEFAULT_OWNER_CALL_FROM_ADDRESS,
            raw_to=DEFAULT_OWNER_CALL_FROM_ADDRESS,
        )
    assert "OWNER_FROM_MISMATCH" in str(excinfo.value)

    # Conflation fixture: owner set equal to executor
    with pytest.raises(ValueError) as excinfo:
        derive_and_verify_execution_identity(
            cfg_owner=DEFAULT_OWNER_CALL_FROM_ADDRESS,
            raw_from=DEFAULT_OWNER_CALL_FROM_ADDRESS,
            raw_executor=DEFAULT_OWNER_CALL_FROM_ADDRESS,  # Conflated!
            raw_to=DEFAULT_OWNER_CALL_FROM_ADDRESS,
        )
    assert "PROHIBITED_OWNER_EXECUTOR_CONFLATION" in str(excinfo.value)


def test_historical_binary_vs_proposed_destination_path():
    """Fix 3: Historical hotpath binary is reference only; proposed /data binary is NOT_STAGED."""
    builder = ShadowExperimentManifestBuilder()
    bundle = builder.generate_all_manifests()

    for trial_id, m in bundle["manifests"].items():
        bin_ref = m["binaries_reference"]["block_final"]
        assert bin_ref["historical_source_reference_path"] == HISTORICAL_BLOCK_FINAL_BINARY_PATH
        assert bin_ref["historical_path_role"] == "SOURCE_REFERENCE_ONLY"
        assert bin_ref["proposed_destination_binary_path"] == PROPOSED_BLOCK_FINAL_BINARY_PATH
        assert bin_ref["proposed_destination_binary_path"].startswith(
            f"/data/hotpath_gates/{PINNED_BLOCK_FINAL_SOURCE_SHA}/"
        )
        assert bin_ref["status"] == "NOT_STAGED_NOT_RUNTIME_CERTIFIED"
        assert bin_ref["cannot_launch_unverified"] is True
        assert bin_ref["deployed"] is False

        # planned argv points to proposed /data path ONLY
        argv = m["planned_argv_shadow_nice19"]
        assert argv[3] == PROPOSED_BLOCK_FINAL_BINARY_PATH
        assert HISTORICAL_BLOCK_FINAL_BINARY_PATH not in argv

        # supervisor config path points to future proposed /data path
        sup_bin = m["supervisor_config"]["binaries"]["block-final"]
        assert sup_bin["path"] == PROPOSED_BLOCK_FINAL_BINARY_PATH
        assert sup_bin["historical_reference_path"] == HISTORICAL_BLOCK_FINAL_BINARY_PATH


def test_compute_source_actual_sha_bytes_and_changed_reference_byte_hash():
    """Fix 4: Compute actual SHA bytes of local M source and detect changed reference hash."""
    assert READONLY_DEFAULT_LOCAL_M_SOURCE.exists()
    assert READONLY_DEFAULT_T007M_ACCEPTANCE.exists()

    m_eval = compute_local_m_source_verification(
        local_m_path=READONLY_DEFAULT_LOCAL_M_SOURCE,
        acceptance_path=READONLY_DEFAULT_T007M_ACCEPTANCE,
    )
    assert m_eval["actual_computed_sha256"] == "2b7b81f94bab73e39ca16eade1bdd889463f8e89131d7a314352ecdeb44258ea"
    assert m_eval["actual_computed_bytes"] == 45191
    assert m_eval["reference_accepted_source_sha256"] == "6c57749a3edb6570035772df00a04faf3b2f6adc2a224fb8f5dc77b6dfbf28ae"
    assert m_eval["computed_matches_fixed"] is True
    assert m_eval["status"] == "NOT_DEPLOYED_REFERENCE_ONLY"

    # Changed reference byte hash test in retained fixture
    fixture_dir = create_retained_tmpdir("t008_changed_m_")
    tampered_m = fixture_dir / "t007_cleanup_signals.py"
    tampered_bytes = READONLY_DEFAULT_LOCAL_M_SOURCE.read_bytes() + b"\n# changed byte"
    tampered_m.write_bytes(tampered_bytes)

    m_eval_tampered = compute_local_m_source_verification(
        local_m_path=tampered_m,
        acceptance_path=READONLY_DEFAULT_T007M_ACCEPTANCE,
    )
    assert m_eval_tampered["actual_computed_sha256"] != m_eval["actual_computed_sha256"]
    assert m_eval_tampered["computed_matches_fixed"] is False


def test_no_financial_cert_from_sample_size_alone():
    """Fix 4: Sample size alone (even n >= 5) NEVER certifies financial solvency."""
    # Endpoint candidate with n=14 >= 5
    res_n14 = evaluate_sample_degeneration(14, role="endpoint_selected_diagnostic", threshold=5)
    assert res_n14["is_degenerate"] is False
    assert res_n14["sample_status"] == "NON_DEGENERATE"
    assert res_n14["financial_solvency_certified"] is False
    assert res_n14["primary_solvency_status"] == "DESCRIPTIVE_SAMPLE_ONLY_NO_FINANCIAL_CERT"
    assert "primary_solvency_inclusion" not in res_n14

    # Degenerate candidate with n=4 < 5
    res_n4 = evaluate_sample_degeneration(4, role="small_sample_diagnostic", threshold=5)
    assert res_n4["is_degenerate"] is True
    assert res_n4["sample_status"] == "DEGENERATE"
    assert res_n4["financial_solvency_certified"] is False
    assert res_n4["primary_solvency_status"] == "EXCLUDED_FROM_PRIMARY_SOLVENCY_DEGENERATE"

    # Baseline seed calibration
    res_seed = evaluate_sample_degeneration("FROM_OLD_SEVEN_DECLARATION", role="baseline_seed_calibration")
    assert res_seed["is_seed"] is True
    assert res_seed["is_degenerate"] is False
    assert res_seed["financial_solvency_certified"] is False
    assert res_seed["primary_solvency_status"] == "NOT_FINANCIALLY_CERTIFIED_SEED_ONLY"


def test_changed_watchlist_sha():
    """Check: Tampering watchlist content changes SHA256 and is strictly detected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    assert source_trial.exists()

    fixture_dir = create_retained_tmpdir("t008_check1_sha_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    for fname in ("trial_manifest.json", "trial_whitelist.json", "trial_watchlist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    wt_content = json.loads((trial_copy / "trial_watchlist.json").read_text(encoding="utf-8"))
    wt_content["_meta"]["tamper_test"] = "unauthorized_change"
    (trial_copy / "trial_watchlist.json").write_text(json.dumps(wt_content), encoding="utf-8")

    tampered_sha, _ = compute_sha256_and_bytes((trial_copy / "trial_watchlist.json").read_bytes())
    orig_sha, _ = compute_sha256_and_bytes((source_trial / "trial_watchlist.json").read_bytes())

    assert tampered_sha != orig_sha

    builder = ShadowExperimentManifestBuilder(
        trials_dir=fixture_dir,
        t007b_dir=READONLY_DEFAULT_T007B_DIR,
        exp_cfg_path=READONLY_DEFAULT_EXP_CFG,
        decision_table_path=READONLY_DEFAULT_DECISION_TABLE,
    )
    builder.load_frozen_basis()
    trial_info = builder.validate_trial_directory(trial_copy)
    assert trial_info["sha256"]["trial_watchlist.json"] == tampered_sha
    assert trial_info["sha256"]["trial_watchlist.json"] != orig_sha


def test_whitelist_missing_pool():
    """Check: Pool present in target pair but missing from whitelist is rejected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    fixture_dir = create_retained_tmpdir("t008_check2_white_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    for fname in ("trial_manifest.json", "trial_watchlist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    (trial_copy / "trial_whitelist.json").write_text(
        json.dumps(["0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"]),
        encoding="utf-8",
    )

    builder = ShadowExperimentManifestBuilder()
    with pytest.raises(ValueError) as excinfo:
        builder.validate_trial_directory(trial_copy)
    assert "WHITELIST_MISSING_POOL" in str(excinfo.value)


def test_dangling_index():
    """Check: pair_index referencing a pool missing from watchlist pools dict is rejected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    fixture_dir = create_retained_tmpdir("t008_check3_dangling_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    for fname in ("trial_manifest.json", "trial_whitelist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    wt_data = json.loads((source_trial / "trial_watchlist.json").read_text(encoding="utf-8"))
    pool_to_delete = "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f"
    del wt_data["pools"][pool_to_delete]
    (trial_copy / "trial_watchlist.json").write_text(json.dumps(wt_data), encoding="utf-8")

    builder = ShadowExperimentManifestBuilder()
    with pytest.raises(ValueError) as excinfo:
        builder.validate_trial_directory(trial_copy)
    assert "WATCHLIST_MISSING_POOL" in str(excinfo.value) or "DANGLING_INDEX_POOL" in str(
        excinfo.value
    )


def test_source_32byte_id():
    """Check: Pool identifier must be valid hex 20-byte address or 32-byte identifier."""
    validate_pool_id_format("0x8132252bd65e7c03f7b57739e1db1c58d6ee792f")
    validate_pool_id_format("0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e")

    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("8132252bd65e7c03f7b57739e1db1c58d6ee792f")
    assert "INVALID_POOL_ID_PREFIX" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("0x8132252bd65e7c03f7b57739e1db1c58d6ee792fa")
    assert "INVALID_POOL_ID_LENGTH" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("0xzz32252bd65e7c03f7b57739e1db1c58d6ee792f")
    assert "INVALID_POOL_ID_HEX" in str(excinfo.value)


def test_nonunique_trial_paths():
    """Check: Duplicate destination paths or paths in hotpath must be rejected."""
    paths_ok = [
        "/data/census_work/t007_census_trial_01",
        "/data/census_work/t007_census_trial_02",
    ]
    validate_dest_paths(paths_ok)

    with pytest.raises(ValueError) as excinfo:
        validate_dest_paths([
            "/data/census_work/t007_census_trial_01",
            "/data/census_work/t007_census_trial_01",
        ])
    assert "NON_UNIQUE_DEST_PATH" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        validate_dest_paths(["/home/ubuntu/hotpath/t007_census_trial_01"])
    assert "INVALID_DEST_PATH_PREFIX" in str(excinfo.value) or "PROHIBITED_HOTPATH_DEST" in str(
        excinfo.value
    )


def test_unsigned_flags():
    """Check: Shadow engine flags must NOT contain signing or sending tokens."""
    safe_argv = [
        "nice",
        "-n",
        "19",
        PROPOSED_BLOCK_FINAL_BINARY_PATH,
        "run",
        "--mode",
        "shadow",
        "--quote-mode",
        "block-final",
        "--shadow-owner-address",
        DEFAULT_OWNER_CALL_FROM_ADDRESS,
    ]
    validate_security_flags(safe_argv)

    for disallowed in DISALLOWED_SECURITY_TOKENS:
        bad_argv = safe_argv + [disallowed]
        with pytest.raises(ValueError) as excinfo:
            validate_security_flags(bad_argv)
        assert "DISALLOWED_SECURITY_TOKEN" in str(excinfo.value)


def test_p4_default_paused():
    """Check: RPC pause defaults to True, no auto-restore, and P4 presence fails closed."""
    builder = ShadowExperimentManifestBuilder()
    bundle = builder.generate_all_manifests()

    for trial_id, m in bundle["manifests"].items():
        assert m["control_gate"]["current_rpc_pause"] is True
        assert m["control_gate"]["auto_restore_rpc"] is False
        p4_check = m["structured_runtime_requirements"]["live_rpc_p4_absence_check"]
        assert p4_check["fail_stop_on_present"] is True
        assert p4_check["marked_status_on_abort"] == "BLOCKED"


def test_min_3600_valid_not_bootstrap():
    """Check: Execution window must be >= 3600s valid engine time, bootstrap excluded."""
    validate_execution_window(3600.0, is_bootstrap=False)
    validate_execution_window(3900.0, is_bootstrap=False)

    with pytest.raises(ValueError) as excinfo:
        validate_execution_window(3599.9, is_bootstrap=False)
    assert "WINDOW_BELOW_REQUIRED_3600S" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        validate_execution_window(3700.0, is_bootstrap=True)
    assert "BOOTSTRAP_PERIOD_CANNOT_SATISFY_VALID_WINDOW" in str(excinfo.value)


def test_footer_unknown():
    """Check: Missing completion footer / proof marks BLOCKED; NEVER fabricates rc0 or duration."""
    res_no_footer = evaluate_completion_footer(
        children_rc={"block-final": 0, "fillsim": 0},
        footer_present=False,
        engine_valid_s=3650.0,
    )
    assert res_no_footer["status"] == "BLOCKED"
    assert res_no_footer["reason"] == "MISSING_COMPLETION_FOOTER_OR_PROOF"
    assert res_no_footer["fabricated_rc0"] is False
    assert res_no_footer["fabricated_time"] is False
    assert res_no_footer["engine_valid_s"] is None

    res_err = evaluate_completion_footer(
        children_rc={"block-final": 0, "fillsim": 2},
        footer_present=True,
        engine_valid_s=3650.0,
    )
    assert res_err["status"] == "FAILED"
    assert "CHILDREN_NONZERO_EXIT" in res_err["reason"]

    res_ok = evaluate_completion_footer(
        children_rc={"block-final": 0, "fillsim": 0},
        footer_present=True,
        engine_valid_s=3625.5,
    )
    assert res_ok["status"] == "COMPLETE"
    assert res_ok["engine_valid_s"] == 3625.5


def test_default_authorization_null():
    """Check: futurewindowReleaseAuthorization must be null/None and DATA_UNKNOWN."""
    builder = ShadowExperimentManifestBuilder()
    bundle = builder.generate_all_manifests()

    for trial_id, m in bundle["manifests"].items():
        assert m["control_gate"]["futurewindowReleaseAuthorization"] is None
        assert m["control_gate"]["futurewindowReleaseAuthorization_status"] == "DATA_UNKNOWN"


def test_do_not_add_two_offset_cash():
    """Check: Summing fixed-state simulated profits from multiple offset variants is strictly prohibited."""
    res = evaluate_offset_cash_rule([150.0, 320.0])
    assert res["rule"] == "SUM_OFFSET_CASH_PROHIBITED"
    assert res["sequential_executability"] == "UNKNOWN"
    assert res["joint_executability"] == "UNKNOWN"
    assert res["combined_net_cash_verdict"] == "UNKNOWN"


def test_all_10_manifests_materialized_and_supervisor_compatible():
    """Check: All 10 materialized experiment manifests exist, schema compatible, supervisor checked."""
    builder = ShadowExperimentManifestBuilder()
    result = builder.materialize_to_out()

    assert result["written_manifests"] == 10
    assert result["summary"]["total_staged_trials"] == 10
    assert result["summary"]["baseline_seeds_count"] == 4
    assert result["summary"]["non_degenerate_endpoint_diagnostics_count"] == 3
    assert result["summary"]["degenerate_small_sample_diagnostics_count"] == 3

    if supervisor is not None:
        for trial_id in [
            "trial_01_seed_seq_4",
            "trial_02_seed_seq_7",
            "trial_03_seed_seq_13",
            "trial_04_seed_seq_16",
            "trial_05_cand_idx_21",
            "trial_06_cand_idx_15",
            "trial_07_cand_idx_04",
            "trial_08_cand_idx_06",
            "trial_09_cand_idx_03",
            "trial_10_cand_idx_24",
        ]:
            cfg_path = DEFAULT_OUT_DIR / trial_id / "experiment_config.json"
            assert cfg_path.exists()
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))

            # General supervisor config validation passes
            supervisor.validate_config(cfg_data, enforce_paths=False)

            # Historical supervisor with enforce_paths=True strictly rejects future /data binary path
            with pytest.raises(ValueError) as excinfo:
                supervisor.validate_config(cfg_data, enforce_paths=True)
            assert "CONFIG_BLOCK_FINAL_PATH_MISMATCH" in str(excinfo.value)
