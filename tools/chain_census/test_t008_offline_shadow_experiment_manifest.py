"""test_t008_offline_shadow_experiment_manifest.py

Comprehensive offline test suite for T-008 shadow experiment manifests.
Strictly adheres to:
- No network / RPC / HTTP / subprocess execution
- Retain fixtures with mkdtemp under external TMPDIR (NO file deletions / unlink / rmtree)
- Negative findings accepted; no hardcoded static conclusions
- Exclusion of degenerate bins (n < 5) from primary solvency
- Integrity checks:
  1. changedwatchlistSHA
  2. whitelist missing pool
  3. dangling index
  4. source 32-byte / 20-byte ID validation
  5. nonunique trial paths
  6. unsigned flags
  7. P4 default paused
  8. min 3600 valid not bootstrap
  9. footer unknown (never fabricate rc0/time)
  10. default authorization null
  11. do not add two offset cash
  12. end-to-end 10 manifests validation and supervisor compatibility
"""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import pytest

# Ensure tools/chain_census is importable
repo_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(repo_root))

from tools.chain_census.t008_offline_shadow_experiment_manifest import (
    DEFAULT_OUT_DIR,
    DISALLOWED_SECURITY_TOKENS,
    PLANNED_ENGINE_SECONDS,
    PUBLIC_EXECUTOR_ADDRESS,
    READONLY_DEFAULT_DECISION_TABLE,
    READONLY_DEFAULT_EXP_CFG,
    READONLY_DEFAULT_T007B_DIR,
    READONLY_DEFAULT_TRIALS_DIR,
    REQUIRED_VALID_SECONDS,
    ShadowExperimentManifestBuilder,
    compute_sha256_and_bytes,
    evaluate_completion_footer,
    evaluate_offset_cash_rule,
    evaluate_sample_degeneration,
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


def test_changed_watchlist_sha():
    """Check 1: Tampering watchlist content changes SHA256 and is strictly detected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    assert source_trial.exists()

    fixture_dir = create_retained_tmpdir("t008_check1_sha_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    # Copy files without modification first
    for fname in ("trial_manifest.json", "trial_whitelist.json", "trial_watchlist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    # Tamper trial_watchlist.json by adding a comment/space
    wt_content = json.loads((trial_copy / "trial_watchlist.json").read_text(encoding="utf-8"))
    wt_content["_meta"]["tamper_test"] = "unauthorized_change"
    (trial_copy / "trial_watchlist.json").write_text(json.dumps(wt_content), encoding="utf-8")

    # Compute new hash
    tampered_sha, _ = compute_sha256_and_bytes((trial_copy / "trial_watchlist.json").read_bytes())
    orig_sha, _ = compute_sha256_and_bytes((source_trial / "trial_watchlist.json").read_bytes())

    assert tampered_sha != orig_sha, f"SHA should change: {tampered_sha} != {orig_sha}"

    # Builder building single trial with tampered data must record tampered hash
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
    """Check 2: Pool present in target pair but missing from whitelist is rejected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    fixture_dir = create_retained_tmpdir("t008_check2_white_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    for fname in ("trial_manifest.json", "trial_watchlist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    # Alter whitelist to omit one pool
    (trial_copy / "trial_whitelist.json").write_text(
        json.dumps(["0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"]),
        encoding="utf-8",
    )

    builder = ShadowExperimentManifestBuilder()
    with pytest.raises(ValueError) as excinfo:
        builder.validate_trial_directory(trial_copy)
    assert "WHITELIST_MISSING_POOL" in str(excinfo.value)


def test_dangling_index():
    """Check 3: pair_index referencing a pool missing from watchlist pools dict is rejected."""
    source_trial = READONLY_DEFAULT_TRIALS_DIR / "trial_01_seed_seq_4"
    fixture_dir = create_retained_tmpdir("t008_check3_dangling_")
    trial_copy = fixture_dir / "trial_01_seed_seq_4"
    trial_copy.mkdir(parents=True)

    for fname in ("trial_manifest.json", "trial_whitelist.json"):
        (trial_copy / fname).write_bytes((source_trial / fname).read_bytes())

    wt_data = json.loads((source_trial / "trial_watchlist.json").read_text(encoding="utf-8"))
    # Delete one pool from pools dictionary while keeping it in pair_index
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
    """Check 4: Pool identifier must be valid hex 20-byte address or 32-byte identifier."""
    # Valid 20-byte address
    validate_pool_id_format("0x8132252bd65e7c03f7b57739e1db1c58d6ee792f")
    # Valid 32-byte id
    validate_pool_id_format("0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e")

    # Invalid: missing 0x
    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("8132252bd65e7c03f7b57739e1db1c58d6ee792f")
    assert "INVALID_POOL_ID_PREFIX" in str(excinfo.value)

    # Invalid: bad length (odd / 21 bytes)
    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("0x8132252bd65e7c03f7b57739e1db1c58d6ee792fa")
    assert "INVALID_POOL_ID_LENGTH" in str(excinfo.value)

    # Invalid: non-hex characters
    with pytest.raises(ValueError) as excinfo:
        validate_pool_id_format("0xzz32252bd65e7c03f7b57739e1db1c58d6ee792f")
    assert "INVALID_POOL_ID_HEX" in str(excinfo.value)


def test_nonunique_trial_paths():
    """Check 5: Duplicate destination paths or paths in hotpath must be rejected."""
    paths_ok = [
        "/data/census_work/t007_census_trial_01",
        "/data/census_work/t007_census_trial_02",
    ]
    validate_dest_paths(paths_ok)

    # Duplicate paths
    with pytest.raises(ValueError) as excinfo:
        validate_dest_paths([
            "/data/census_work/t007_census_trial_01",
            "/data/census_work/t007_census_trial_01",
        ])
    assert "NON_UNIQUE_DEST_PATH" in str(excinfo.value)

    # Prohibited hotpath destination
    with pytest.raises(ValueError) as excinfo:
        validate_dest_paths(["/home/ubuntu/hotpath/t007_census_trial_01"])
    assert "INVALID_DEST_PATH_PREFIX" in str(excinfo.value) or "PROHIBITED_HOTPATH_DEST" in str(
        excinfo.value
    )


def test_unsigned_flags():
    """Check 6: Shadow engine flags must NOT contain signing or sending tokens."""
    safe_argv = [
        "nice",
        "-n",
        "19",
        "rh-engine-shadow",
        "run",
        "--mode",
        "shadow",
        "--quote-mode",
        "block-final",
        "--shadow-owner-address",
        PUBLIC_EXECUTOR_ADDRESS,
    ]
    validate_security_flags(safe_argv)

    for disallowed in DISALLOWED_SECURITY_TOKENS:
        bad_argv = safe_argv + [disallowed]
        with pytest.raises(ValueError) as excinfo:
            validate_security_flags(bad_argv)
        assert "DISALLOWED_SECURITY_TOKEN" in str(excinfo.value)


def test_p4_default_paused():
    """Check 7: RPC pause defaults to True, no auto-restore, and P4 presence fails closed."""
    builder = ShadowExperimentManifestBuilder()
    bundle = builder.generate_all_manifests()

    for trial_id, m in bundle["manifests"].items():
        assert m["control_gate"]["current_rpc_pause"] is True
        assert m["control_gate"]["auto_restore_rpc"] is False
        p4_check = m["structured_runtime_requirements"]["live_rpc_p4_absence_check"]
        assert p4_check["fail_stop_on_present"] is True
        assert p4_check["marked_status_on_abort"] == "BLOCKED"


def test_min_3600_valid_not_bootstrap():
    """Check 8: Execution window must be >= 3600s valid engine time, bootstrap excluded."""
    # Valid window >= 3600s passes
    validate_execution_window(3600.0, is_bootstrap=False)
    validate_execution_window(3900.0, is_bootstrap=False)

    # < 3600s rejected
    with pytest.raises(ValueError) as excinfo:
        validate_execution_window(3599.9, is_bootstrap=False)
    assert "WINDOW_BELOW_REQUIRED_3600S" in str(excinfo.value)

    # Bootstrap period cannot satisfy window
    with pytest.raises(ValueError) as excinfo:
        validate_execution_window(3700.0, is_bootstrap=True)
    assert "BOOTSTRAP_PERIOD_CANNOT_SATISFY_VALID_WINDOW" in str(excinfo.value)


def test_footer_unknown():
    """Check 9: Missing completion footer / proof marks BLOCKED; NEVER fabricates rc0 or duration."""
    # Missing footer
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

    # Children non-zero exit
    res_err = evaluate_completion_footer(
        children_rc={"block-final": 0, "fillsim": 2},
        footer_present=True,
        engine_valid_s=3650.0,
    )
    assert res_err["status"] == "FAILED"
    assert "CHILDREN_NONZERO_EXIT" in res_err["reason"]

    # Legitimate complete
    res_ok = evaluate_completion_footer(
        children_rc={"block-final": 0, "fillsim": 0},
        footer_present=True,
        engine_valid_s=3625.5,
    )
    assert res_ok["status"] == "COMPLETE"
    assert res_ok["engine_valid_s"] == 3625.5


def test_default_authorization_null():
    """Check 10: futurewindowReleaseAuthorization field must explicitly default to None (null)."""
    builder = ShadowExperimentManifestBuilder()
    bundle = builder.generate_all_manifests()

    for trial_id, m in bundle["manifests"].items():
        assert m["control_gate"]["futurewindowReleaseAuthorization"] is None
        assert "futurewindowReleaseAuthorization" in m["control_gate"]


def test_do_not_add_two_offset_cash():
    """Check 11: Summing fixed-state simulated profits from multiple offset variants is strictly prohibited."""
    res = evaluate_offset_cash_rule([150.0, 320.0])
    assert res["rule"] == "SUM_OFFSET_CASH_PROHIBITED"
    assert res["sequential_executability"] == "UNKNOWN"
    assert res["joint_executability"] == "UNKNOWN"
    assert res["combined_net_cash_verdict"] == "UNKNOWN"


def test_sample_degeneration_exclusion():
    """Check 12: Small sample sizes (n < 5) are identified as DEGENERATE and excluded from primary solvency."""
    # Small n < 5 (e.g. n=4 for trial_08, 09, 10)
    degen_res = evaluate_sample_degeneration(4, role="small_sample_diagnostic", threshold=5)
    assert degen_res["is_degenerate"] is True
    assert degen_res["sample_status"] == "DEGENERATE"
    assert degen_res["primary_solvency_inclusion"] is False

    # Endpoint n >= 5 (e.g. n=14, 5, 7 for trial_05, 06, 07)
    non_degen_res = evaluate_sample_degeneration(
        14, role="endpoint_selected_diagnostic", threshold=5
    )
    assert non_degen_res["is_degenerate"] is False
    assert non_degen_res["sample_status"] == "NON_DEGENERATE"
    assert non_degen_res["primary_solvency_inclusion"] is True

    # Baseline seed calibration
    seed_res = evaluate_sample_degeneration(
        "FROM_OLD_SEVEN_DECLARATION", role="baseline_seed_calibration", threshold=5
    )
    assert seed_res["is_seed"] is True
    assert seed_res["is_degenerate"] is False
    assert seed_res["primary_solvency_inclusion"] is True


def test_all_10_manifests_materialized_and_supervisor_compatible():
    """Check 13: All 10 materialized experiment manifests exist and strictly pass supervisor validate_config."""
    builder = ShadowExperimentManifestBuilder()
    result = builder.materialize_to_out()

    assert result["written_manifests"] == 10
    assert result["summary"]["total_staged_trials"] == 10
    assert result["summary"]["baseline_seeds_count"] == 4
    assert result["summary"]["non_degenerate_endpoint_diagnostics_count"] == 3
    assert result["summary"]["degenerate_small_sample_diagnostics_count"] == 3

    # Check that supervisor validate_config passes for every trial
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
            supervisor.validate_config(cfg_data, enforce_paths=True)
