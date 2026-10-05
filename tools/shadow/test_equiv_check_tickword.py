"""
test_equiv_check_tickword.py -- Tests for tickword off-mode equivalence checker.
Includes:
  1. Negative control: identical pristine trees must yield byte-for-byte 0 diff.
  2. Positive control (sensitivity test): comparing against a mutated tree where the
     default is changed from off to on must detect discrepancies and fail with non-zero exit code.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
EQUIV_SCRIPT = ROOT / "tools" / "shadow" / "equiv_check_tickword.py"


def _copy_tree_to_temp() -> Path:
    work = Path(tempfile.mkdtemp(prefix="tw_equiv_mut_"))
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        src_dir = ROOT / extra
        if src_dir.exists():
            shutil.copytree(src_dir, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
    return work


def test_equiv_check_negative_control_identical_trees():
    """Negative control: running equiv_check_tickword between identical unmutated trees
    must succeed and verify 0 diff.
    """
    cmd = [
        sys.executable,
        str(EQUIV_SCRIPT),
        "--base",
        str(ROOT),
        "--tip",
        str(ROOT),
        "--n",
        "200",
        "--seed",
        "77",
    ]
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
    assert p.returncode == 0, f"equiv_check failed on identical trees:\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
    assert "EQUIVALENCE VERIFIED: 0 diff" in p.stdout


def test_equiv_check_positive_control_mutated_default_on():
    """Positive control: mutating default word_boundary_steps from False to True
    must cause tip default-off hash to diverge from base, causing equiv_check_tickword
    to fail with an error.
    """
    mut_tree = _copy_tree_to_temp()
    lq_file = mut_tree / "tools" / "shadow" / "local_quote.py"
    content = lq_file.read_text(encoding="utf-8")

    # Mutate default off to on in quote_leg_v3_v4 definition
    target = "word_boundary_steps: bool = False"
    assert content.count(target) >= 1, f"Expected '{target}' in local_quote.py, found {content.count(target)}"
    mutated_content = content.replace(target, "word_boundary_steps: bool = True", 1)
    lq_file.write_text(mutated_content, encoding="utf-8")

    cmd = [
        sys.executable,
        str(EQUIV_SCRIPT),
        "--base",
        str(ROOT),
        "--tip",
        str(mut_tree),
        "--n",
        "200",
        "--seed",
        "77",
    ]
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)

    assert p.returncode != 0, (
        f"equiv_check_tickword MUST fail when tip has default off mutated to on, but exited with 0!\nOutput:\n{p.stdout}"
    )
    assert "tip default-off hash mismatch with base" in p.stderr or "tip default-off hash mismatch with base" in p.stdout
