#!/usr/bin/env python3
"""
CI Secret Scanner
Enforces Audit 12 Section 1.1:
1. Regex scanning for Alchemy keys (alchemy.com/v2/<token>, alch_<token>, WykEMB<token>).
2. Generic scanning for high-entropy API keys / secret tokens.
3. Verification that no secret files (*.env, secrets*, *.key, *.pem) are tracked in git.
"""

import os
import re
import sys
import subprocess
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Forbidden patterns
SECRET_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"alchemy\.com/v2/[A-Za-z0-9_-]{15,}"), "Plaintext Alchemy URL key parameter"),
    (re.compile(r"\balch_[A-Za-z0-9_-]{15,}\b"), "Plaintext Alchemy key token (alch_*)"),
    (re.compile(r"\bWykEMB[A-Za-z0-9_-]{12,}\b"), "Plaintext leaked Key 3 token"),
    (re.compile(r'(?:api[_-]?key|secret_key|private_key)\s*[:=]\s*["\']([a-zA-Z0-9_\-]{32,})["\']', re.IGNORECASE), "High-entropy API key or secret assignment"),
]

# Prohibited file extensions or patterns in git
FORBIDDEN_FILE_PATTERNS = [
    re.compile(r"(?:^|/)\.env(?:\..+)?$"),
    re.compile(r"(?:^|/)secrets.*$"),
    re.compile(r".*\.pem$"),
    re.compile(r".*\.key$"),
]

EXEMPT_PATTERNS = [
    re.compile(r"\.env\.example$"),
    re.compile(r"ATS_TEST_FAKE_KEY"),
    re.compile(r"\[REDACTED"),
    re.compile(r"0x[a-fA-F0-9]{64}"),  # Standard transaction/block/contract hashes
]


def get_target_files() -> List[Path]:
    """Gets all files tracked in git or in repository source trees."""
    try:
        res = subprocess.run(
            ["git", "ls-files"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        files = [ROOT / p for p in res.stdout.splitlines() if p.strip()]
        return files
    except Exception:
        # Fallback to traversing source directories
        files = []
        for p in ROOT.rglob("*"):
            if p.is_file() and not any(part in p.parts for part in (".git", "target", "node_modules", "data", "scratch", ".pytest_cache")):
                files.append(p)
        return files


def check_file(path: Path) -> List[str]:
    violations: List[str] = []
    rel_path = path.relative_to(ROOT).as_posix()

    # 1. File name check
    if not rel_path.endswith(".env.example"):
        for pattern in FORBIDDEN_FILE_PATTERNS:
            if pattern.search(rel_path):
                violations.append(f"{rel_path}: Tracked file matches forbidden secret pattern {pattern.pattern}")

    # 2. Skip binary files
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return violations
    except Exception as e:
        return [f"{rel_path}: Could not read file: {e}"]

    # 3. Content scanning
    lines = content.splitlines()
    for line_num, line in enumerate(lines, start=1):
        if any(exempt.search(line) for exempt in EXEMPT_PATTERNS):
            continue

        for regex, desc in SECRET_PATTERNS:
            match = regex.search(line)
            if match:
                matched_text = match.group(0)
                # Ensure it's not a dummy hash or placeholder
                if "ATS_TEST_FAKE_KEY" in matched_text or "REDACTED" in matched_text:
                    continue
                violations.append(f"{rel_path}:{line_num}: Secret violation ({desc})")

    return violations


def main() -> int:
    print("=" * 70)
    print("  CI Verification: Secret & API Key Leak Prevention Gate")
    print("=" * 70)

    target_files = get_target_files()
    all_violations: List[str] = []

    for f in target_files:
        if f.is_file():
            violations = check_file(f)
            all_violations.extend(violations)

    if all_violations:
        print("\n[FAIL] Found secret violations in repository:\n")
        for v in all_violations:
            print(f"  - {v}")
        print("\nFix all violations before pushing. Plaintext keys are forbidden per Audit 12 Section 1.1.")
        return 1

    print(f"\n[PASS] Scanned {len(target_files)} tracked files. Zero plaintext keys or secrets detected.")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
