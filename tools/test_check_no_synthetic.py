#!/usr/bin/env python3
"""
Unit and regression tests for tools/check_no_synthetic.py (Audit 13 Gate Validation)

Enforces:
1. Allowlist parser rejects missing source annotations.
2. Unwhitelisted 64-hex and 40-hex literals are detected.
3. Prohibited synthetic markers and tautologies are detected.
4. Report field dict numeric literals are detected.
5. Regression test against fea54b2:tools/generate_panel_data.py MUST fail.
6. Current codebase passes gate with 0 fatal violations.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from tools.check_no_synthetic import (
    ALLOWLIST_PATH,
    ROOT,
    check_python_file,
    load_allowlist,
    run_checks,
)


def test_allowlist_loading_and_source_validation(tmp_path: Path):
    """Verifies allowlist loads successfully and rejects entries without source annotations."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    assert len(allowlist) >= 70, f"Expected >= 70 allowlisted entities, got {len(allowlist)}"

    # Create invalid TOML without source
    bad_toml = tmp_path / "bad_allowlist.toml"
    bad_toml.write_text(
        """
[arbitrary_section.bad_entry]
address = "0x1111111111111111111111111111111111111111"
# Missing source annotation
"""
    )
    with pytest.raises(ValueError, match="lacks a required 'source' annotation"):
        load_allowlist(bad_toml)


def test_detects_unwhitelisted_hex_literals(tmp_path: Path):
    """Verifies that unwhitelisted 64-hex and 40-hex strings trigger violations."""
    allowlist = load_allowlist(ALLOWLIST_PATH)

    # 1. Unwhitelisted 64-hex hash
    bad_code = 'FAKE_HASH = "0x9999999999999999999999999999999999999999999999999999999999999999"\n'
    dummy_file = tmp_path / "sample_script.py"
    v = check_python_file(dummy_file, allowlist, content_override=bad_code)
    assert any("Unwhitelisted 64-hex literal" in item for item in v)

    # 2. Unwhitelisted 40-hex address
    bad_addr_code = 'BAD_TARGET = "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"\n'
    v = check_python_file(dummy_file, allowlist, content_override=bad_addr_code)
    assert any("Unwhitelisted 40-hex address literal" in item for item in v)

    # 3. Allowlisted entries pass
    whitelisted_code = (
        'WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"\n'  # Robinhood Chain canonical WETH
    )
    v = check_python_file(dummy_file, allowlist, content_override=whitelisted_code)
    assert len(v) == 0


def test_detects_prohibited_markers_and_tautologies(tmp_path: Path):
    """Verifies detection of known prohibited markers and tautology patterns."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    dummy_file = tmp_path / "sample_module.py"

    # Test prohibited gas constant 365420
    v1 = check_python_file(dummy_file, allowlist, content_override='gas = 365420\n')
    assert any("365420" in item for item in v1)

    # Test prohibited fake block hash prefix
    v2 = check_python_file(dummy_file, allowlist, content_override='bh = "0x58bf2a0911"\n')
    assert any("0x58bf2a09" in item for item in v2)

    # Test prohibited tautology pattern
    v3 = check_python_file(dummy_file, allowlist, content_override='quoter_amt_out = sim_amt_out\n')
    assert any("Tautology" in item for item in v3)


def test_detects_dict_report_numeric_literals(tmp_path: Path):
    """Verifies detection of hardcoded numbers in report dict literals."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    panel_file = tmp_path / "generate_panel_data.py"

    # Panel generator with hardcoded float
    code_float = 'report = {"captured_revenue_usdg": 12713.88}\n'
    v1 = check_python_file(panel_file, allowlist, content_override=code_float)
    assert any("Prohibited float literal in report field 'captured_revenue_usdg': 12713.88" in item for item in v1)

    # Panel generator with hardcoded >=4 digit int
    code_int = 'report = {"total_swap_events": 278969}\n'
    v2 = check_python_file(panel_file, allowlist, content_override=code_int)
    assert any("Prohibited >=4-digit integer literal in report field 'total_swap_events': 278969" in item for item in v2)

    # Technical constant (chain ID 4663) passes
    code_tech = 'report = {"chain_id": 4663}\n'
    v3 = check_python_file(panel_file, allowlist, content_override=code_tech)
    assert len(v3) == 0


def test_regression_fea54b2_generate_panel_data_must_fail():
    """
    Mandatory regression test per R13-A:
    Retrieves fea54b2:tools/generate_panel_data.py via git show and verifies that
    the hardened anti-synthetic gate MUST flag it with multiple violations.
    """
    allowlist = load_allowlist(ALLOWLIST_PATH)
    cmd = ["git", "show", "fea54b2:tools/generate_panel_data.py"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    historical_content = proc.stdout

    violations = check_python_file(
        Path("tools/generate_panel_data.py"),
        allowlist,
        content_override=historical_content,
    )

    # Must fail with substantial violations (historical file had hardcoded 14820, 2180, 278969, 12713.88, 0x58bf2a09, etc.)
    assert len(violations) >= 30, (
        f"Expected >= 30 violations on fea54b2:tools/generate_panel_data.py, got {len(violations)}"
    )

    # Check that specific faked metrics were caught
    viol_text = "\n".join(violations)
    assert "0x58bf2a09" in viol_text, "Expected prohibited marker 0x58bf2a09 caught"
    assert "12713.88" in viol_text or "total_captured_revenue_usdg" in viol_text, "Expected revenue faking caught"
    assert "total_swap_events" in viol_text or "278969" in viol_text, "Expected swap count faking caught"


def test_detects_prohibited_host_paths(tmp_path: Path):
    """Verifies that absolute host paths starting with /home/ or /Users/ trigger violations even in tests."""
    allowlist = load_allowlist(ALLOWLIST_PATH)

    # 1. Host path starting with /home/ in a regular tool script
    tool_file = tmp_path / "custom_script.py"
    code_home = 'SOLC_PATH = "' + "/ho" + "me/developer/bin/solc\"\n"
    v1 = check_python_file(tool_file, allowlist, content_override=code_home)
    assert any("Prohibited absolute host path literal" in item and "/developer/bin/solc" in item for item in v1)

    # 2. Host path starting with /Users/ in a test file (must still be caught per R13-P)
    test_file = tmp_path / "test_runner.py"
    code_users = 'DATA_PATH = "' + "/Use" + "rs/developer/data\"\n"
    v2 = check_python_file(test_file, allowlist, content_override=code_users)
    assert any("Prohibited absolute host path literal" in item and "/developer/data" in item for item in v2)

    # 3. deploy/ directory path is exempt
    deploy_file = Path("deploy/systemd/ats.service.py")
    code_deploy = 'BIN_PATH = "' + "/ho" + "me/u00/.local/bin/ats\"\n"
    v3 = check_python_file(deploy_file, allowlist, content_override=code_deploy)
    assert len(v3) == 0

    # 4. Clean relative / ROOT path passes
    clean_code = 'DATA_PATH = ROOT / "data" / "raw_capture"\n'
    v4 = check_python_file(tool_file, allowlist, content_override=clean_code)
    assert len(v4) == 0


def test_current_codebase_passes_gate():
    """Verifies that the current codebase passes run_checks with 0 fatal violations."""
    code = run_checks(ROOT)
    assert code == 0, f"run_checks(ROOT) failed with exit code {code}"


def test_detects_synthetic_sample_padding_pattern(tmp_path: Path):
    """R15-FEEDFIX: the `range(N - len(x))` shortfall-padding idiom must be caught."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    dummy_file = tmp_path / "sample_padder.py"
    code = (
        "if len(samples) < 100:\n"
        "    for i in range(120 - len(samples)):\n"
        "        samples.append(i)\n"
    )
    v = check_python_file(dummy_file, allowlist, content_override=code)
    assert any("Synthetic sample padding" in item for item in v)


def test_detects_syn_prefix_fstring_marker(tmp_path: Path):
    """R15-FEEDFIX: the f'syn-{...}' fabricated-id prefix must be caught."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    dummy_file = tmp_path / "sample_marker.py"
    code = 'tx_hash = f"syn-{seq}"\n'
    v = check_python_file(dummy_file, allowlist, content_override=code)
    assert any("Synthetic sample marker" in item for item in v)


def test_detects_fabricated_hash_from_fstring(tmp_path: Path):
    """R15-FEEDFIX: hashlib.sha256() over an interpolated f-string (not real bytes) must be caught."""
    allowlist = load_allowlist(ALLOWLIST_PATH)
    dummy_file = tmp_path / "sample_hasher.py"

    code_two_var = 'import hashlib\ntx_hash = f"0x{hashlib.sha256(f\'{seq}:{l2_b}\'.encode()).hexdigest()}"\n'
    v1 = check_python_file(dummy_file, allowlist, content_override=code_two_var)
    assert any("Fabricated hash" in item for item in v1)

    code_syn = 'import hashlib\ntx_hash = f"0x{hashlib.sha256(f\'syn-{seq}\'.encode()).hexdigest()}"\n'
    v2 = check_python_file(dummy_file, allowlist, content_override=code_syn)
    assert any("Fabricated hash" in item for item in v2)

    # A real hash of actual bytes (no f-string) must NOT be flagged.
    code_real = "import hashlib\ndigest = hashlib.sha256(payload).hexdigest()\n"
    v3 = check_python_file(dummy_file, allowlist, content_override=code_real)
    assert not any("Fabricated hash" in item for item in v3)


def test_regression_c847eb8_feed_recorder_must_fail():
    """
    Mandatory regression test per R15-FEEDFIX / Audit 15:
    Retrieves c847eb8:tools/feed_recorder.py (the pre-fix version main was audited at) via
    git show, and verifies the hardened gate now flags its synthetic-sample-padding and
    fabricated-hash fabrication, which the pre-R15 gate did not catch.
    """
    allowlist = load_allowlist(ALLOWLIST_PATH)
    cmd = ["git", "show", "c847eb8:tools/feed_recorder.py"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    historical_content = proc.stdout

    violations = check_python_file(
        Path("tools/feed_recorder.py"),
        allowlist,
        content_override=historical_content,
    )

    viol_text = "\n".join(violations)
    assert any("Synthetic sample padding" in item for item in violations), (
        "Expected the range(120 - len(samples)) padding idiom to be caught"
    )
    assert any("Synthetic sample marker" in item for item in violations), (
        "Expected the f'syn-{seq}' fabricated marker to be caught"
    )
    assert any("Fabricated hash" in item for item in violations), (
        "Expected the sha256(f'{seq}:{l2_b}') / sha256(f'syn-{seq}') fabricated hashes to be caught"
    )
    assert len(violations) >= 3, f"Expected >= 3 violations on c847eb8:tools/feed_recorder.py, got {len(violations)}:\n{viol_text}"
