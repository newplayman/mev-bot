#!/usr/bin/env python3
"""
CI Validation Gate: Anti-Fabrication & Synthetic Data Verification

Enforces Section 1.1 of Audit 11 (MEV_BOT_十一审_f8ba20c):
1. Verifies no prohibited synthetic markers or hardcoded market literals in generator code (tools/, rust/src/).
2. Verifies no tautological self-comparison patterns (e.g., quoter_amt_out = sim_amt_out).
3. Verifies no prohibited references to historical audit evidence (MEV_BOT_AUDIT*) in tools/ outside of test fixtures.
4. Ensures all synthetic test data is strictly isolated within tests/ or marked with # TEST_FIXTURE_ONLY.
"""

import ast
import os
import re
import sys
from pathlib import Path
from typing import List, Tuple

# Known prohibited synthetic markers and fabrication indicators
PROHIBITED_MARKERS: List[Tuple[str, str]] = [
    ("0x987654" + "3210", "Fabricated Morpho borrower address prefix"),
    ("0x7890ab" + "cdef", "Fabricated Morpho market ID prefix"),
    ("0x4337000" + "000000000000000000000000000000000", "Synthetic placeholder address"),
    ("a1b2c3d" + "4e5f6", "Fabricated bytecode metadata signature"),
    ("126." + "85", "Fabricated NVDA tokenized stock price literal"),
    ("260" + "0.0", "Fabricated hardcoded ETH price literal"),
    ("45" + "38", "Fabricated swap count literal in LP detector"),
    ("40." + "99", "Fabricated weekend divergence bps literal"),
    ("* 3." + "40", "Fabricated weekend bps multiplier formula"),
    ("* 3." + "4", "Fabricated weekend bps multiplier formula"),
    ("0x4200000000000000000000000000000000000006", "Prohibited Base WETH on Robinhood Chain"),
]

# Tautology regex patterns (assigning one value to another and equating them)
TAUTOLOGY_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"quoter_amt_out\s*=\s*sim_amt_out"), "Tautology: quoter_amt_out assigned directly from sim_amt_out"),
]

PROHIBITED_PATH_PATTERN = re.compile(r"MEV_BOT_AUDIT\d*")


def is_test_file(path: Path) -> bool:
    """Checks whether the file is a unit/regression test or fixture."""
    name = path.name
    if name.startswith("test_") or name.endswith("_test.py") or name.endswith("_test.rs"):
        return True
    if "tests" in path.parts:
        return True
    return False


def check_python_file(path: Path) -> List[str]:
    """Scans a Python source file for prohibited markers, paths, and tautologies."""
    violations: List[str] = []
    try:
        content = path.read_text(encoding="utf-8")
    except Exception as e:
        return [f"{path}: Failed to read file: {e}"]

    # Unit tests and fixtures explicitly marked # TEST_FIXTURE_ONLY are exempt
    # from market literal checks, but prohibited paths are still gated.
    has_fixture_tag = "# TEST_FIXTURE_ONLY" in content

    lines = content.splitlines()

    # Check prohibited markers (in non-fixture files)
    if not has_fixture_tag and not is_test_file(path):
        for idx, line in enumerate(lines, start=1):
            # Check markers
            for marker, desc in PROHIBITED_MARKERS:
                if marker in line:
                    violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")

            # Check tautology patterns
            for pattern, desc in TAUTOLOGY_PATTERNS:
                if pattern.search(line):
                    violations.append(f"{path}:{idx}: Tautology pattern detected: {desc}")

    # Check prohibited historical audit evidence paths in tools/
    if not has_fixture_tag and not is_test_file(path):
        for idx, line in enumerate(lines, start=1):
            if PROHIBITED_PATH_PATTERN.search(line):
                violations.append(
                    f"{path}:{idx}: Reference to prohibited historical audit path 'MEV_BOT_AUDIT*'. "
                    "Audits cannot be used as market data in generator code."
                )

    # AST check for assignment immediately followed by equality check
    if not has_fixture_tag and not is_test_file(path):
        try:
            tree = ast.parse(content, filename=str(path))
            for node in ast.walk(tree):
                # Check for `quoter == sim` where quoter was assigned from sim
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and isinstance(node.value, ast.Name):
                            if target.id == "quoter_amt_out" and node.value.id == "sim_amt_out":
                                violations.append(
                                    f"{path}:{node.lineno}: AST violation: assigning sim_amt_out to quoter_amt_out"
                                )
        except SyntaxError:
            pass  # Syntax errors will be caught by compiler/linter

    return violations


def check_rust_file(path: Path) -> List[str]:
    """Scans a Rust source file for prohibited markers and tautologies."""
    violations: List[str] = []
    try:
        content = path.read_text(encoding="utf-8")
    except Exception as e:
        return [f"{path}: Failed to read file: {e}"]

    has_fixture_tag = "// TEST_FIXTURE_ONLY" in content or "/* TEST_FIXTURE_ONLY */" in content
    if has_fixture_tag or is_test_file(path):
        return violations

    lines = content.splitlines()
    for idx, line in enumerate(lines, start=1):
        for marker, desc in PROHIBITED_MARKERS:
            if marker in line:
                violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")

    return violations


def check_ui_file(path: Path) -> List[str]:
    """Scans frontend UI files for prohibited synthetic markers and market literals per Audit 12 Section 5 D1."""
    violations: List[str] = []
    if path.name == "demo.html":
        return violations  # Demo scaffold is exempt

    try:
        content = path.read_text(encoding="utf-8")
    except Exception as e:
        return [f"{path}: Failed to read file: {e}"]

    lines = content.splitlines()
    for idx, line in enumerate(lines, start=1):
        for marker, desc in PROHIBITED_MARKERS:
            if marker in line:
                violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")
        if PROHIBITED_PATH_PATTERN.search(line):
            violations.append(
                f"{path}:{idx}: Reference to prohibited historical audit path in UI: {line.strip()}"
            )

    return violations


def run_checks(workspace_root: Path) -> int:
    """Executes full scan of tools/, rust/src/, and ui/."""
    all_violations: List[str] = []
    self_path = Path(__file__).resolve()

    print("=" * 70)
    print("  CI Verification: Anti-Fabrication & Synthetic Data Gate")
    print("=" * 70)

    # 1. Check tools/ directory
    tools_dir = workspace_root / "tools"
    if tools_dir.exists():
        for root, _, files in os.walk(tools_dir):
            for file in sorted(files):
                if not file.endswith(".py"):
                    continue
                file_path = Path(root) / file
                if file_path.resolve() == self_path:
                    continue  # Skip this validator script itself
                violations = check_python_file(file_path)
                all_violations.extend(violations)

    # 2. Check rust/src/ directory
    rust_src_dir = workspace_root / "rust" / "src"
    if rust_src_dir.exists():
        for root, _, files in os.walk(rust_src_dir):
            for file in sorted(files):
                if not file.endswith(".rs"):
                    continue
                file_path = Path(root) / file
                violations = check_rust_file(file_path)
                all_violations.extend(violations)

    # 3. Check ui/ directory per Audit 12 Section 5 D1
    ui_dir = workspace_root / "ui"
    if ui_dir.exists():
        for root, _, files in os.walk(ui_dir):
            for file in sorted(files):
                if not (file.endswith(".html") or file.endswith(".js") or file.endswith(".css")):
                    continue
                file_path = Path(root) / file
                violations = check_ui_file(file_path)
                all_violations.extend(violations)

    if all_violations:
        print(f"\n[FAIL] Found {len(all_violations)} synthetic/fabrication violations:")
        for v in all_violations:
            print(f"  - {v}")
        print("\nPlease eliminate all synthetic markers, tautologies, and audit evidence paths.")
        return 1

    print("\n[PASS] Zero synthetic data markers, tautologies, or prohibited audit paths found.")
    print("       All generator code and UI comply with Audit 11/12 anti-fabrication standards.")
    print("=" * 70)
    return 0


def main():
    workspace_root = Path(__file__).resolve().parent.parent
    sys.exit(run_checks(workspace_root))


if __name__ == "__main__":
    main()
