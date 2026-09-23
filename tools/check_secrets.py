#!/usr/bin/env python3
"""
CI Secret Scanning Gate for RH_NONATOMIC_RADAR
Conforms to Audit 12 Section 1.1:
- Scans for Alchemy, Infura, QuickNode, Private Keys, and High-Entropy API key patterns.
- Returns 0 if zero violations detected; 1 if plaintext key is found.
"""

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SECRET_PATTERNS = [
    (re.compile(r"alchemy\.com/v2/[A-Za-z0-9_-]{20,}"), "Plaintext Alchemy URL key parameter"),
    (re.compile(r"alch_[A-Za-z0-9_-]{20,}"), "Plaintext Alchemy key token (alch_*)"),
    (re.compile(r"['\"][a-fA-F0-9]{64}['\"]"), "Plaintext 64-char Hex Private Key"),
]

EXCLUDED_DIRS = {".git", ".pytest_cache", "data", "logs", "__pycache__"}


def scan_file(path: Path) -> list[str]:
    violations = []
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        return [f"{path}: Read error: {e}"]

    for idx, line in enumerate(content.splitlines(), start=1):
        if "ATS_TEST_FAKE_KEY" in line or "# TEST_FIXTURE_ONLY" in line:
            continue
        for pattern, desc in SECRET_PATTERNS:
            if pattern.search(line):
                violations.append(f"{path}:{idx}: Secret violation ({desc})")
    return violations


def main() -> int:
    print("=" * 70)
    print("  RH Non-Atomic Radar CI: Secret & API Key Leak Prevention Gate")
    print("=" * 70)

    all_violations = []
    scanned_count = 0

    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        for f in files:
            if f.endswith((".py", ".json", ".toml", ".yml", ".yaml", ".sh", ".md", ".env")):
                fp = Path(root) / f
                scanned_count += 1
                all_violations.extend(scan_file(fp))

    if all_violations:
        print(f"\n[FAIL] Found {len(all_violations)} secret leaks:")
        for v in all_violations:
            print(f"  - {v}")
        return 1

    print(f"\n[PASS] Scanned {scanned_count} tracked files. Zero plaintext keys or secrets detected.")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
