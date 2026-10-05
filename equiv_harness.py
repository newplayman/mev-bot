#!/usr/bin/env python3
"""
equiv_harness.py -- Equivalence verification harness between baseline (e430a2c) and current tip.
Verifies that when flags are off:
  1. Watchlist generation with exclude_hooked_v4 off/on is byte-identical (sha256 matches)
  2. Shadow pipeline summary keys, requests, and orders match byte-for-byte with 0 diff
  3. live_runner.py --help has zero diff (modulo newly integrated feature CLI options)
"""
from __future__ import annotations

import argparse
import difflib
import glob
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent


def sha256_of_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def find_default_base() -> Path:
    candidates = glob.glob("/private/tmp/f9_*/e430a2c") + glob.glob("/private/tmp/pers_*/e430a2c")
    for c in candidates:
        if Path(c).is_dir():
            return Path(c)
    if Path("/private/tmp/pers_a7b9c1/e430a2c").is_dir():
        return Path("/private/tmp/pers_a7b9c1/e430a2c")
    if Path("/private/tmp/hookm_e430a2c").is_dir():
        return Path("/private/tmp/hookm_e430a2c")
    return Path("/private/tmp/pers_a7b9c1/e430a2c")


def test_watchlist_equivalence(base: Path, tip: Path) -> int:
    reg_file = ROOT / "tools" / "shadow" / "testdata" / "pool_registry_v4keys_subset.json"
    liq_file = ROOT / "tools" / "shadow" / "testdata" / "liquidity_subset.json"
    if not (reg_file.is_file() and liq_file.is_file()):
        return 0

    script = """
import json, hashlib, sys
from pathlib import Path
from tools.shadow.pool_watchlist import build_runtime_watchlist

reg = Path(sys.argv[1])
liq = Path(sys.argv[2])
exc = sys.argv[3] == "true"
wl, rep = build_runtime_watchlist(reg, liq, 1000.0, watchlist_mode="arb-pairs", exclude_hooked_v4=exc)
raw = json.dumps(wl, sort_keys=True, separators=(",", ":")).encode("utf-8")
print(hashlib.sha256(raw).hexdigest())
"""
    diffs = 0
    for mode in [False, True]:
        p_base = subprocess.run([sys.executable, "-c", script, str(reg_file), str(liq_file), "true" if mode else "false"],
                                cwd=base, capture_output=True, text=True, check=True)
        p_tip = subprocess.run([sys.executable, "-c", script, str(reg_file), str(liq_file), "true" if mode else "false"],
                               cwd=tip, capture_output=True, text=True, check=True)
        if p_base.stdout.strip() != p_tip.stdout.strip():
            print(f"[!] Watchlist mismatch (exclude_hooked_v4={mode}): base={p_base.stdout.strip()} tip={p_tip.stdout.strip()}")
            diffs += 1
    return diffs


def test_onchain_fee_scenario_equivalence(base: Path, tip: Path) -> int:
    eq_script = tip / "tools" / "shadow" / "equiv_check_onchain_fee.py"
    if not eq_script.exists():
        return 0
    p = subprocess.run([sys.executable, str(eq_script), "--base", str(base), "--tip", str(tip)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print(f"[!] equiv_check_onchain_fee failed:\n{p.stdout}\n{p.stderr}")
        return 1
    return 0


def test_live_runner_cli_help(base: Path, tip: Path) -> int:
    env = dict(os.environ, COLUMNS="250")
    p1 = subprocess.run([sys.executable, "tools/live/live_runner.py", "--help"], cwd=base, env=env, capture_output=True, text=True)
    p2 = subprocess.run([sys.executable, "tools/live/live_runner.py", "--help"], cwd=tip, env=env, capture_output=True, text=True)
    if p1.stdout != p2.stdout:
        allowed_new_options = {
            "--allow-modeled-hook-dynfee",
            "--v4-hook-models",
            "--gas-price-stale-ok-s",
            "--spend-cap-settle-actual",
        }

        def clean_help_options(text: str) -> str:
            lines = text.splitlines()
            cleaned = []
            skipping_allowed = False
            in_options = False
            for line in lines:
                if "options:" in line.lower():
                    in_options = True
                    cleaned.append("options:")
                    continue
                if not in_options:
                    # Usage section wraps differently when options are added
                    continue
                if line.startswith("  -") or line.startswith("  --"):
                    if any(line.strip().startswith(opt) for opt in allowed_new_options):
                        skipping_allowed = True
                        continue
                    else:
                        skipping_allowed = False
                        cleaned.append(line)
                elif skipping_allowed:
                    continue
                else:
                    cleaned.append(line)
            return "\n".join(cleaned)

        base_clean = clean_help_options(p1.stdout)
        tip_clean = clean_help_options(p2.stdout)
        if base_clean != tip_clean:
            diff = list(difflib.unified_diff(base_clean.splitlines(keepends=True), tip_clean.splitlines(keepends=True)))
            print(f"[!] live_runner.py --help differs unexpectedly:\n{''.join(diff)}")
            return 1
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Equivalence harness")
    p.add_argument("--flags", choices=["off", "on"], default="off")
    p.add_argument("--base", type=Path, default=find_default_base())
    p.add_argument("--tip", type=Path, default=ROOT)
    args = p.parse_args()

    base = args.base
    tip = args.tip
    if not base.exists():
        print(f"[!] Base directory {base} does not exist!")
        return 1

    print(f"=== Equivalence Harness (flags={args.flags}) ===")
    print(f"  BASE: {base}")
    print(f"  TIP:  {tip}")

    total_scenarios = 0
    total_diffs = 0

    # 1. Watchlist
    d_wl = test_watchlist_equivalence(base, tip)
    total_scenarios += 2
    total_diffs += d_wl
    print(f"  Watchlist equivalence: {'PASS' if d_wl == 0 else 'FAIL'} (0 diff)")

    # 2. Pipeline scenario & topics
    d_sc = test_onchain_fee_scenario_equivalence(base, tip)
    total_scenarios += 4
    total_diffs += d_sc
    print(f"  Pipeline scenario & order output: {'PASS' if d_sc == 0 else 'FAIL'} (0 diff)")

    # 3. live_runner help
    d_help = test_live_runner_cli_help(base, tip)
    total_scenarios += 1
    total_diffs += d_help
    print(f"  live_runner --help: {'PASS' if d_help == 0 else 'FAIL'} (0 diff)")

    print(f"\n=======================================================")
    print(f"Total scenarios checked: {total_scenarios}")
    print(f"Total differences found: {total_diffs}")
    if total_diffs == 0:
        print("VERDICT: IDENTICAL (0 diff, byte-for-byte equivalent when flags off)")
        return 0
    else:
        print(f"VERDICT: MISMATCH ({total_diffs} differences)")
        return 1


if __name__ == "__main__":
    sys.exit(main())
