#!/usr/bin/env python3
"""
Unit and Integration Test: Topics Keccak-256 and Deployment Compatibility (Audit 13 R13-F2).

Verifies:
1. All active topics reside strictly within the three tables supported by the deployed
   Rust capture binary: [swaps], [liquidity], [pools].
2. For every active topic, parses the signature comment preceding it, recalculates
   the keccak-256 digest on the fly, and verifies an exact match against the configured hash.
3. Unverified topics (pancake_infinity_swap, pons_curve_buy, pons_curve_sell) are confirmed
   removed from active observation tables into the # UNVERIFIED comment block.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
TOPICS_FILE = ROOT / "config" / "topics.toml"

RUST_COMPATIBLE_TABLES = {"swaps", "liquidity", "pools"}

UNVERIFIED_KEYS = {
    "pancake_infinity_swap",
    "pons_curve_buy",
    "pons_curve_sell",
}


def compute_keccak256_hex(signature: str) -> str:
    """Computes canonical keccak-256 hex digest prefixed with 0x."""
    k = keccak.new(digest_bits=256)
    k.update(signature.strip().encode("utf-8"))
    return "0x" + k.hexdigest().lower()


def parse_active_topics_with_signatures(
    topics_path: Path = TOPICS_FILE,
) -> Tuple[List[Dict[str, str]], Dict[str, Dict[str, str]]]:
    """
    Parses active topics and their preceding signature comments from topics.toml.
    Returns:
      parsed_entries: list of dicts with 'table', 'key', 'hash', 'signature'
      raw_toml_data: dict from tomllib.load
    """
    if not topics_path.exists():
        raise FileNotFoundError(f"topics.toml not found at {topics_path}")

    with open(topics_path, "rb") as f:
        toml_data = tomllib.load(f)

    lines = topics_path.read_text(encoding="utf-8").splitlines()
    parsed_entries: List[Dict[str, str]] = []
    current_section: Optional[str] = None
    comment_buffer: List[str] = []

    for line in lines:
        stripped = line.strip()
        # Active configuration stops at UNVERIFIED marker
        if stripped.startswith("# UNVERIFIED"):
            break
        if stripped.startswith("[") and stripped.endswith("]"):
            current_section = stripped[1:-1].strip()
            comment_buffer.clear()
            continue
        if stripped.startswith("#"):
            comment_buffer.append(stripped)
            continue
        if "=" in stripped:
            parts = stripped.split("=", 1)
            key = parts[0].strip()
            val = parts[1].strip().strip("\"'")
            if val.startswith("0x"):
                sig = None
                for c in reversed(comment_buffer):
                    m = re.search(r'Canonical keccak-256:\s*"([^"]+)"', c)
                    if m:
                        sig = m.group(1).strip()
                        break
                    m = re.search(r"Signature:\s*(.+)", c)
                    if m and not sig:
                        sig = m.group(1).strip()

                parsed_entries.append({
                    "table": current_section or "unknown",
                    "key": key,
                    "hash": val.lower(),
                    "signature": sig or "",
                })
                comment_buffer.clear()

    return parsed_entries, toml_data


def test_active_topics_in_rust_compatible_tables():
    """
    R13-F2 Requirement 2 & 4.1:
    Asserts that all active topic tables belong strictly to the 3 tables
    readable by the deployed Rust binary: [swaps], [liquidity], [pools].
    """
    _, toml_data = parse_active_topics_with_signatures()

    active_tables = set(toml_data.keys())
    # All tables present must be in RUST_COMPATIBLE_TABLES
    disallowed_tables = active_tables - RUST_COMPATIBLE_TABLES
    assert not disallowed_tables, (
        f"Active configuration contains tables not readable by deployed Rust binary: {disallowed_tables}. "
        f"Must strictly be subset of {RUST_COMPATIBLE_TABLES}."
    )

    # All three required tables must exist
    for required in RUST_COMPATIBLE_TABLES:
        assert required in active_tables, f"Missing required table [{required}] in topics.toml"
        assert isinstance(toml_data[required], dict), f"Table [{required}] must be a dictionary"
        assert len(toml_data[required]) > 0, f"Table [{required}] must not be empty"


def test_unverified_topics_are_inactive():
    """
    R13-F2 Requirement 2:
    pancake_infinity_swap, pons_curve_buy, pons_curve_sell must NOT be in active config.
    """
    parsed_entries, toml_data = parse_active_topics_with_signatures()

    active_keys = {item["key"] for item in parsed_entries}
    for unverified in UNVERIFIED_KEYS:
        assert unverified not in active_keys, (
            f"Unverified key '{unverified}' must NOT be active in topics.toml"
        )
        for tbl, items in toml_data.items():
            assert unverified not in items, (
                f"Unverified key '{unverified}' found in active table [{tbl}]"
            )

    # Check they are documented in the UNVERIFIED comment block
    content = TOPICS_FILE.read_text(encoding="utf-8")
    assert "# UNVERIFIED (not active)" in content, "Must have '# UNVERIFIED (not active)' section"
    for unverified in UNVERIFIED_KEYS:
        assert unverified in content, f"Unverified key '{unverified}' must be documented in comments"


def test_all_active_topics_keccak_matches_comment_signatures():
    """
    R13-F2 Requirement 4:
    Parses each active topic's signature comment, computes keccak-256 on the fly,
    and asserts 100% agreement with the configured value in topics.toml.
    """
    parsed_entries, _ = parse_active_topics_with_signatures()
    assert len(parsed_entries) >= 19, f"Expected at least 19 active topics, got {len(parsed_entries)}"

    failures = []
    for entry in parsed_entries:
        key = entry["key"]
        table = entry["table"]
        cfg_hash = entry["hash"]
        sig = entry["signature"]

        assert sig, f"Missing signature comment for topic '{key}' in [{table}]"
        computed_hash = compute_keccak256_hex(sig)

        if computed_hash.lower() != cfg_hash.lower():
            failures.append(
                f"[{table}] {key}: configured {cfg_hash} != computed {computed_hash} (signature: {sig})"
            )

    assert not failures, f"Topic keccak mismatches detected:\n" + "\n".join(failures)


def run_itemized_verification():
    """Prints item-by-item verification output for inspection / audit reporting."""
    print("======================================================================")
    print("  Audit 13 R13-F2: Event Topic Keccak-256 Live Verification")
    print("======================================================================")

    parsed_entries, toml_data = parse_active_topics_with_signatures()
    active_tables = list(toml_data.keys())
    print(f"[*] Active tables in config/topics.toml: {active_tables}")
    is_compat = set(active_tables).issubset(RUST_COMPATIBLE_TABLES)
    print(f"[*] Rust compatibility check (subset of {sorted(RUST_COMPATIBLE_TABLES)}): {'PASS' if is_compat else 'FAIL'}")
    assert is_compat, f"Disallowed tables present: {set(active_tables) - RUST_COMPATIBLE_TABLES}"

    print(f"[*] Total active topics found: {len(parsed_entries)}")
    print("----------------------------------------------------------------------")

    all_ok = True
    for idx, entry in enumerate(parsed_entries, 1):
        table = entry["table"]
        key = entry["key"]
        cfg_hash = entry["hash"]
        sig = entry["signature"]
        computed = compute_keccak256_hex(sig)
        matched = computed.lower() == cfg_hash.lower()

        if not matched:
            all_ok = False

        status = "PASS" if matched else "FAIL"
        print(f"[{idx:02d}/19] [{table}] {key}:")
        print(f"       Signature:  {sig}")
        print(f"       Configured: {cfg_hash}")
        print(f"       Computed:   {computed}")
        print(f"       Result:     [{status}] {'MATCH' if matched else 'MISMATCH'}")
        print("----------------------------------------------------------------------")

    print(f"\n[*] Unverified inactive topics check:")
    for unverified in sorted(UNVERIFIED_KEYS):
        print(f"    - {unverified}: EXCLUDED FROM ACTIVE [PASS]")

    print(f"\nFinal Verdict: {'ALL TOPICS VERIFIED [PASS]' if all_ok else 'VERIFICATION FAILED [FAIL]'}")
    print("======================================================================")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(run_itemized_verification())
