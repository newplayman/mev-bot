#!/usr/bin/env python3
"""
CI Validation Gate: Anti-Fabrication & Synthetic Data Verification (Audit 13 R13-A Hardened)

Enforces:
1. Verifies no prohibited synthetic markers or hardcoded market literals in generator code (tools/, rust/src/, ui/).
2. 64-bit hex hash literals (0x[0-9a-fA-F]{64}) must be in protocol_constants_allowlist.toml with source annotations.
3. 40-bit address literals (0x[0-9a-fA-F]{40}) must be in protocol_constants_allowlist.toml with source annotations.
4. Dict literals writing report/market fields with numeric literals (>= 4 digits or non-zero floats) are prohibited.
5. All test fixtures must be in tests/ or marked with # TEST_FIXTURE_ONLY.
6. tools/diagnose_throughput.py belongs to concurrent B-lane: violations in it are reported but deferred to B-lane merge.
7. (R15-FEEDFIX / Audit 15) Synthetic sample-padding idioms, e.g. `range(N - len(x))` used to
   generate filler rows up to a fixed threshold count, and `f"syn-{...}"` fabricated-id markers.
8. (R15-FEEDFIX / Audit 15) Fabricated hash literals: hashlib.sha256/sha1/md5() applied to an
   f-string built from interpolated variables instead of digesting real received data.
"""

from __future__ import annotations

import ast
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST_PATH = ROOT / "tools" / "protocol_constants_allowlist.toml"

# Known prohibited synthetic markers and fabrication indicators from Audits 10, 11, 12, 13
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
    ("0x58bf2a09", "Fabricated QuoterV2 reference block hash prefix"),
    ("12713.88", "Fabricated incumbent captured revenue literal"),
    ("365420", "Hardcoded gas constant in flash simulation"),
]

# Tautology regex patterns
TAUTOLOGY_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"quoter_amt_out\s*=\s*sim_amt_out"), "Tautology: quoter_amt_out assigned directly from sim_amt_out"),
]

# R15-FEEDFIX (Audit 15): patterns catching the feed_recorder.py fabrication class of bug —
# synthetic sample generation used to pad a sample count below a required minimum, and
# fabricated hash literals built from other fields rather than digesting real data.
FABRICATION_REGEX_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (
        re.compile(r"""f['"]syn-\{"""),
        "Synthetic sample marker: f-string value built from a 'syn-{...}' prefix "
        "(fabricated id/hash pattern, cf. Audit 15 feed_recorder.py)",
    ),
    (
        re.compile(r"range\(\s*\d+\s*-\s*len\("),
        "Synthetic sample padding: generates exactly the shortfall count to pad a "
        "collection up to a fixed threshold (cf. Audit 15 feed_recorder.py "
        "'Ensure >= 100 samples' pattern)",
    ),
]

PROHIBITED_PATH_PATTERN = re.compile(r"MEV_BOT_AUDIT\d*")

HEX64_PATTERN = re.compile(r"\b0x[0-9a-fA-F]{64}\b")
HEX40_PATTERN = re.compile(r"\b0x[0-9a-fA-F]{40}\b")

# Technical non-market numbers exempt from dict numeric check
TECHNICAL_NUMERIC_ALLOWLIST: Set[Any] = {
    4663,   # Robinhood Chain ID
    56,     # BSC Chain ID
    1,      # Ethereum Mainnet Chain ID
    8788,   # Dashboard Axum port
    8080,   # Alternative HTTP port
    1000, 2000, 3000, 4000, 5000, 10000, 20000, 30000, 60000, # Standard timeouts/intervals (ms)
    65536, 1048576, 8388608, 10485760, 16777216, 67108864, # Standard buffer / byte limits (64KB, 1MB, 8MB, 10MB, 16MB, 64MB)
    1000000, # 1e6 (standard USDG decimal factor / micro-units)
    1000000000000000000, # 1e18 (standard wei decimal factor)
}

# Report and market metrics field keywords whose values must not be hardcoded numeric literals
REPORT_FIELD_KEYWORDS: Set[str] = {
    # RPC budget faked fields
    "consumed_requests", "consumed_cu", "official_requests", "alchemy_requests",
    # LP / Swap faked fields
    "total_swap_events", "total_active_pools_24h", "top20_pools_swap_share_pct",
    # Incumbent faked revenue & success fields
    "total_captured_revenue_usdg", "estimated_captured_usdg", "captured_revenue_usdg",
    "success_rate_pct", "swaps_executed", "mean_profit_per_arb_usdg",
    # Simulation faked gas & profit fields
    "mean_simulated_gas_units", "gas_cost_usdg", "simulated_gas_used", "excess_bps",
    "optimal_trade_size_usdg", "q0_estimate_usdg",
    # Throughput faked fields (diagnose_throughput.py - B lane)
    "chain_generation_rate_bps", "max_theoretical_throughput_bps",
    "net_catchup_acceleration_bps", "observed_catchup_throughput_bps",
}


def load_allowlist(allowlist_path: Path) -> Set[str]:
    """Loads protocol constants allowlist and verifies all entries have non-empty source annotations."""
    if not allowlist_path.exists():
        raise FileNotFoundError(f"Allowlist file missing: {allowlist_path}")

    with open(allowlist_path, "rb") as f:
        data = tomllib.load(f)

    allowlist: Set[str] = set()
    for section_name, entries in data.items():
        if not isinstance(entries, dict):
            continue
        for entry_name, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            source = entry.get("source")
            if not source or not str(source).strip():
                raise ValueError(
                    f"Allowlist entry [{section_name}].{entry_name} lacks a required 'source' annotation"
                )
            if "address" in entry:
                allowlist.add(str(entry["address"]).lower())
            if "hash" in entry:
                allowlist.add(str(entry["hash"]).lower())

    return allowlist


def is_test_file(path: Path) -> bool:
    """Checks whether the file is a unit/regression test or fixture."""
    name = path.name
    if name.startswith("test_") or name.endswith("_test.py") or name.endswith("_test.rs"):
        return True
    if "tests" in path.parts:
        return True
    return False


def check_dict_numeric_literals(node: ast.Dict, path: Path) -> List[str]:
    """
    Checks dict literals writing report/market fields for prohibited numeric literals:
    - >= 4 digit integer (abs >= 1000) not in technical allowlist
    - non-zero floating point numbers
    """
    violations: List[str] = []
    is_panel_generator = "panel" in path.name or path.name == "generate_panel_data.py"

    for k, v in zip(node.keys, node.values):
        if k is None or not isinstance(k, ast.Constant) or not isinstance(k.value, str):
            continue
        key_str = k.value.lower()

        if isinstance(v, ast.Constant) and isinstance(v.value, (int, float)) and not isinstance(v.value, bool):
            val = v.value
            if val in TECHNICAL_NUMERIC_ALLOWLIST:
                continue

            # In panel generator, any market field with hardcoded float or >=4 digit int is flagged
            is_market_field = is_panel_generator or (key_str in REPORT_FIELD_KEYWORDS)
            if not is_market_field:
                continue

            if isinstance(val, float) and val != 0.0:
                violations.append(
                    f"{path}:{v.lineno}: Prohibited float literal in report field '{k.value}': {val}"
                )
            elif isinstance(val, int) and len(str(abs(val))) >= 4:
                violations.append(
                    f"{path}:{v.lineno}: Prohibited >=4-digit integer literal in report field '{k.value}': {val}"
                )

    return violations


HASH_FUNCS: Set[str] = {"sha256", "sha1", "sha3_256", "md5"}

# Field/variable names that claim to carry real on-chain transaction/block evidence.
# Scoped narrowly (not "hash" in general) so internal-only synthetic identifiers such as
# an analysis "episode_id" (a legitimate deterministic composite key, not evidence of a
# real transaction) are not flagged.
SUSPICIOUS_HASH_FIELD_NAME_PATTERN = re.compile(r"tx_?hash|block_?hash", re.IGNORECASE)


def _unwrap_encode_call(node: ast.AST) -> ast.AST:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "encode"
        and node.func.value is not None
    ):
        return node.func.value
    return node


def _find_fabricated_hash_call_lineno(value_node: ast.AST) -> Optional[int]:
    """Walks a value subtree for a hashlib.<hash_func>(<f-string with interpolation>) call."""
    for sub in ast.walk(value_node):
        if not isinstance(sub, ast.Call):
            continue
        func = sub.func
        if not (isinstance(func, ast.Attribute) and func.attr in HASH_FUNCS):
            continue
        if not sub.args:
            continue
        arg = _unwrap_encode_call(sub.args[0])
        if isinstance(arg, ast.JoinedStr) and any(
            isinstance(v, ast.FormattedValue) for v in arg.values
        ):
            return sub.lineno
    return None


def check_fabricated_hash_from_fstring(tree: ast.AST, path: Path) -> List[str]:
    """
    R15-FEEDFIX (Audit 15): detects tx_hash/block_hash-named fields or variables whose value
    is built via hashlib.sha256(...)/sha1(...)/md5(...) over an f-string containing
    interpolated values, e.g. hashlib.sha256(f"{seq}:{l2_b}".encode()) or
    hashlib.sha256(f"syn-{seq}".encode()).

    A real tx/block hash digests actual received bytes (a raw frame, an RLP-encoded tx,
    etc). Hashing a string built by formatting other already-known fields together produces
    a well-formed-looking hex digest that does not correspond to any real transaction or
    frame — this is exactly how feed_recorder.py fabricated tx_hash values for both its
    'VERIFIED_EMPIRICAL' and synthetic-padding sample paths (Audit 15).

    Scoped to fields whose name claims real tx/block evidence (tx_hash, block_hash, ...);
    a hash-of-formatted-string used as a purely internal, non-evidentiary identifier (e.g.
    an "episode_id" grouping key derived from known pool addresses) is not flagged.
    """
    violations: List[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if not (isinstance(k, ast.Constant) and isinstance(k.value, str)):
                    continue
                if not SUSPICIOUS_HASH_FIELD_NAME_PATTERN.search(k.value):
                    continue
                lineno = _find_fabricated_hash_call_lineno(v)
                if lineno is not None:
                    violations.append(
                        f"{path}:{lineno}: Fabricated hash: field '{k.value}' is built from "
                        "hashlib.<hash_func>() over an f-string of interpolated variables "
                        "rather than real received data (synthetic tx_hash/block_hash "
                        "pattern, cf. Audit 15 feed_recorder.py)"
                    )
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if not (isinstance(target, ast.Name) and SUSPICIOUS_HASH_FIELD_NAME_PATTERN.search(target.id)):
                    continue
                lineno = _find_fabricated_hash_call_lineno(node.value)
                if lineno is not None:
                    violations.append(
                        f"{path}:{lineno}: Fabricated hash: variable '{target.id}' is built "
                        "from hashlib.<hash_func>() over an f-string of interpolated "
                        "variables rather than real received data (synthetic tx_hash/"
                        "block_hash pattern, cf. Audit 15 feed_recorder.py)"
                    )

    return violations


def check_host_path_literals(path: Path, content: str) -> List[str]:
    """
    Scans for prohibited absolute host path literals (/home/... or /Users/...).
    Applies to tools/*.py (including test files). deploy/ directory is exempt.
    """
    if "deploy" in path.parts:
        return []

    violations: List[str] = []
    try:
        tree = ast.parse(content, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value.strip()
                if v.startswith("/home/") or v.startswith("/Users/"):
                    violations.append(
                        f"{path}:{node.lineno}: Prohibited absolute host path literal '{v}' (starts with /home/ or /Users/)"
                    )
    except SyntaxError:
        for idx, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.search(r'["\']/(?:home|Users)/', line):
                violations.append(
                    f"{path}:{idx}: Prohibited absolute host path literal detected in line: {line.strip()}"
                )
    return violations


def check_python_file(path: Path, allowlist: Set[str], content_override: Optional[str] = None) -> List[str]:
    """Scans a Python source file for prohibited markers, unwhitelisted hexes, dict numbers, and host paths."""
    violations: List[str] = []
    if content_override is not None:
        content = content_override
    else:
        try:
            content = path.read_text(encoding="utf-8")
        except Exception as e:
            return [f"{path}: Failed to read file: {e}"]

    # Check host path literals across ALL files (including tests and fixtures, unless deploy/)
    violations.extend(check_host_path_literals(path, content))

    has_fixture_tag = "# TEST_FIXTURE_ONLY" in content
    if has_fixture_tag or is_test_file(path):
        return violations

    lines = content.splitlines()

    # 1. Prohibited markers and tautology patterns
    for idx, line in enumerate(lines, start=1):
        for marker, desc in PROHIBITED_MARKERS:
            if marker in line:
                violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")
        for pattern, desc in TAUTOLOGY_PATTERNS:
            if pattern.search(line):
                violations.append(f"{path}:{idx}: Tautology pattern detected: {desc}")
        for pattern, desc in FABRICATION_REGEX_PATTERNS:
            if pattern.search(line):
                violations.append(f"{path}:{idx}: {desc}")
        if PROHIBITED_PATH_PATTERN.search(line):
            violations.append(
                f"{path}:{idx}: Reference to prohibited historical audit path 'MEV_BOT_AUDIT*'."
            )

    # 2. Check 64-hex and 40-hex literals against allowlist
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue

        for m in HEX64_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 64-hex literal '{m}' (not in protocol_constants_allowlist.toml)"
                )
        for m in HEX40_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 40-hex address literal '{m}' (not in protocol_constants_allowlist.toml)"
                )

    # 3. AST check for dict numeric literals, assignments, and fabricated hash literals
    try:
        tree = ast.parse(content, filename=str(path))
        violations.extend(check_fabricated_hash_from_fstring(tree, path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                violations.extend(check_dict_numeric_literals(node, path))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and isinstance(node.value, ast.Name):
                        if target.id == "quoter_amt_out" and node.value.id == "sim_amt_out":
                            violations.append(
                                f"{path}:{node.lineno}: AST violation: assigning sim_amt_out to quoter_amt_out"
                            )
    except SyntaxError:
        pass

    return violations


def check_rust_file(path: Path, allowlist: Set[str]) -> List[str]:
    """Scans a Rust source file for prohibited markers and unwhitelisted hex literals."""
    violations: List[str] = []
    try:
        content = path.read_text(encoding="utf-8")
    except Exception as e:
        return [f"{path}: Failed to read file: {e}"]

    has_fixture_tag = "// TEST_FIXTURE_ONLY" in content or "/* TEST_FIXTURE_ONLY */" in content
    if has_fixture_tag or is_test_file(path):
        return violations

    lines = content.splitlines()
    in_test_mod = False

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#[cfg(test)]"):
            in_test_mod = True
        if in_test_mod:
            continue

        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue

        for marker, desc in PROHIBITED_MARKERS:
            if marker in line:
                violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")

        for m in HEX64_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 64-hex literal '{m}' in Rust source"
                )
        for m in HEX40_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 40-hex address literal '{m}' in Rust source"
                )

    return violations


def check_ui_file(path: Path, allowlist: Set[str]) -> List[str]:
    """Scans frontend UI files for prohibited synthetic markers and literals."""
    violations: List[str] = []
    if path.name == "demo.html":
        return violations

    try:
        content = path.read_text(encoding="utf-8")
    except Exception as e:
        return [f"{path}: Failed to read file: {e}"]

    lines = content.splitlines()
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue

        for marker, desc in PROHIBITED_MARKERS:
            if marker in line:
                violations.append(f"{path}:{idx}: Prohibited synthetic marker '{marker}' ({desc})")

        if PROHIBITED_PATH_PATTERN.search(line):
            violations.append(
                f"{path}:{idx}: Reference to prohibited historical audit path in UI: {line.strip()}"
            )

        for m in HEX64_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 64-hex literal in UI: '{m}'"
                )
        for m in HEX40_PATTERN.findall(line):
            if m.lower() not in allowlist:
                violations.append(
                    f"{path}:{idx}: Unwhitelisted 40-hex address literal in UI: '{m}'"
                )

    return violations


def run_checks(workspace_root: Path) -> int:
    """Executes full scan of tools/, rust/src/, and ui/."""
    fatal_violations: List[str] = []
    b_lane_violations: List[str] = []
    self_path = Path(__file__).resolve()

    print("=" * 70)
    print("  CI Verification: Anti-Fabrication & Synthetic Data Gate (Hardened)")
    print("=" * 70)

    try:
        allowlist = load_allowlist(ALLOWLIST_PATH)
        print(f"[✓] Protocol constants allowlist loaded: {len(allowlist)} authorized entities")
    except Exception as e:
        print(f"[FAIL] Failed to load protocol constants allowlist: {e}")
        return 1

    # 1. Check tools/ directory
    tools_dir = workspace_root / "tools"
    if tools_dir.exists():
        for root, _, files in os.walk(tools_dir):
            for file in sorted(files):
                if not file.endswith(".py"):
                    continue
                file_path = Path(root) / file
                if file_path.resolve() == self_path:
                    continue
                v = check_python_file(file_path, allowlist)
                if file_path.name == "diagnose_throughput.py":
                    # B-lane concurrent task per R13 Dispatch. Violations reported but deferred to B-lane merge.
                    b_lane_violations.extend(v)
                else:
                    fatal_violations.extend(v)

    # 2. Check rust/src/ directory
    rust_src_dir = workspace_root / "rust" / "src"
    if rust_src_dir.exists():
        for root, _, files in os.walk(rust_src_dir):
            for file in sorted(files):
                if not file.endswith(".rs"):
                    continue
                file_path = Path(root) / file
                v = check_rust_file(file_path, allowlist)
                fatal_violations.extend(v)

    # 3. Check ui/ directory
    ui_dir = workspace_root / "ui"
    if ui_dir.exists():
        for root, _, files in os.walk(ui_dir):
            for file in sorted(files):
                if not (file.endswith(".html") or file.endswith(".js") or file.endswith(".css")):
                    continue
                file_path = Path(root) / file
                v = check_ui_file(file_path, allowlist)
                fatal_violations.extend(v)

    # Report B-lane deferred items if any
    if b_lane_violations:
        print(f"\n[INFO] {len(b_lane_violations)} findings in tools/diagnose_throughput.py (B-lane concurrent task, deferred to B-lane merge):")
        for v in b_lane_violations:
            print(f"  * {v}")

    if fatal_violations:
        print(f"\n[FAIL] Found {len(fatal_violations)} synthetic/fabrication violations:")
        for v in fatal_violations:
            print(f"  - {v}")
        print("\nPlease eliminate all synthetic markers, unwhitelisted literals, and hardcoded figures.")
        return 1

    print("\n[PASS] Zero synthetic data markers, unwhitelisted literals, or hardcoded figures found.")
    print("       All scanned code complies with Audit 13 anti-fabrication gate standards.")
    print("=" * 70)
    return 0


def main():
    workspace_root = Path(__file__).resolve().parent.parent
    sys.exit(run_checks(workspace_root))


if __name__ == "__main__":
    main()
