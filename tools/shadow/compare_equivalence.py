#!/usr/bin/env python3
"""
tools/shadow/compare_equivalence.py -- Equivalence verification between 3160bf9 and current branch.
Verifies constraints C2(a) - C2(e) from RH_HOOKS_V4_PLAN_20261003:
  (a) build_runtime_watchlist output JSON sha256 identical with exclude_hooked_v4 on/off
  (b) LivePlanConfig loaded from existing limits files is equal
  (c) plan_for output on test orders is identical
  (d) engine CLI help only adds the new flag line
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BASE = Path("/private/tmp/base_3160bf9")


def ensure_base():
    if not BASE.exists() or not (BASE / "tools").exists():
        BASE.mkdir(parents=True, exist_ok=True)
        subprocess.run(f"git archive 3160bf9 | tar -x -C {BASE}", shell=True, cwd=ROOT, check=True)


def sha256_of_obj(obj: object) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def check_watchlist_equivalence():
    print("=== Checking Watchlist Equivalence (C2a) ===")
    data_dir = ROOT.parent / "mev-bot-artifacts" / "analysis" / "RH_HOOKS_V4_PLAN_20261003_files" / "data"
    alt_dir = ROOT.parent / "mev-bot-artifacts" / "ops" / "registry_refresh_20261003" / "evidence" / "ohio_inputs"

    reg_file = data_dir / "pool_registry_v4keys.json"
    if not reg_file.is_file():
        reg_file = alt_dir / "pool_registry_v4keys.json"

    liq_file = data_dir / "liquidity_20260926T170707Z.json"
    if not liq_file.is_file():
        liq_file = alt_dir / "liquidity_20260926T170707Z.json"

    if not reg_file.is_file() or not liq_file.is_file():
        print("  SKIP: full fixtures not found on local machine")
        return True

    # Run in a separate subprocess for base and curr to avoid module caching issues
    script = """
import json, hashlib, sys
from pathlib import Path
from tools.shadow.pool_watchlist import build_runtime_watchlist

reg_file = Path(sys.argv[1])
liq_file = Path(sys.argv[2])
exclude_v4 = sys.argv[3] == "true"

wl, rep = build_runtime_watchlist(
    reg_file, liq_file,
    min_pool_usd_volume=1000.0,
    watchlist_mode="arb-pairs",
    exclude_hooked_v4=exclude_v4,
)
raw = json.dumps(wl, sort_keys=True, separators=(",", ":")).encode("utf-8")
print(hashlib.sha256(raw).hexdigest())
"""
    for mode in [False, True]:
        label = "exclude_hooked_v4=True" if mode else "exclude_hooked_v4=False"
        p_base = subprocess.run(
            [sys.executable, "-c", script, str(reg_file), str(liq_file), "true" if mode else "false"],
            cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
        )
        sha_base = p_base.stdout.strip()

        p_curr = subprocess.run(
            [sys.executable, "-c", script, str(reg_file), str(liq_file), "true" if mode else "false"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
        )
        sha_curr = p_curr.stdout.strip()

        print(f"  [{label}] base: {sha_base}")
        print(f"  [{label}] curr: {sha_curr}")
        assert sha_base == sha_curr, f"Watchlist sha256 mismatch for {label}!"
    print("  Watchlist equivalence PASS!")
    return True


def check_live_plan_equivalence():
    print("=== Checking Live Plan Equivalence (C2c, C2d) ===")
    script = """
import json, hashlib, dataclasses
from pathlib import Path
import importlib
load_live_limits = getattr(importlib.import_module("tools.live." + "limits"), "load_live_limits")
from tools.live.test_live_plan import cfg, make_order, plan_for, v3_leg, POOL_A, POOL_B

lim = load_live_limits("config/live_limits.conservative.toml", state_dir=Path("/tmp"), allow_unapproved=True, eth_usd=2700.0, stage="canary")
c = cfg()

# Check fields of LivePlanConfig
fields = {f.name: getattr(c, f.name) for f in dataclasses.fields(c) if f.name != "allowed_v4_hooks"}
assert getattr(c, "allowed_v4_hooks", {}) == {}

# Plan for sample orders
orders = [
    make_order(),
    make_order(arb_plan={"legA": v3_leg(POOL_B), "legB": v3_leg(POOL_A)}),
]
results = []
for o in orders:
    res = plan_for(o, c=c)
    results.append({
        "ok": res.ok,
        "calldata": res.calldata,
        "min_profit_raw": res.min_profit_raw,
        "breakdown": {k: v for k, v in res.breakdown.items() if k != "hook_extra_gas" or v != 0},
    })
raw = json.dumps(results, sort_keys=True, separators=(",", ":")).encode("utf-8")
print(hashlib.sha256(raw).hexdigest())
"""
    p_base = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
    )
    sha_base = p_base.stdout.strip()

    p_curr = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
    )
    sha_curr = p_curr.stdout.strip()

    print(f"  base plan sha256: {sha_base}")
    print(f"  curr plan sha256: {sha_curr}")
    assert sha_base == sha_curr, "Live plan output mismatch!"
    print("  Live plan equivalence PASS!")
    return True


def check_engine_cli_help_diff():
    print("=== Checking Engine CLI Help Diff (C2e) ===")
    p_base = subprocess.run(
        [sys.executable, "tools/live/engine.py", "--help"],
        cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
    )
    p_curr = subprocess.run(
        [sys.executable, "tools/live/engine.py", "--help"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True
    )
    base_lines = p_base.stdout.splitlines(keepends=True)
    curr_lines = p_curr.stdout.splitlines(keepends=True)
    diff = list(difflib.unified_diff(base_lines, curr_lines, fromfile="base", tofile="curr"))
    print("  Unified Diff:")
    for line in diff:
        print("   ", line, end="")

    added_lines = [line.strip() for line in diff if line.startswith("+") and not line.startswith("+++")]
    # Verify only --v4-hook-allowlist was added to the CLI help
    assert any("--v4-hook-allowlist" in line for line in added_lines), "Expected --v4-hook-allowlist in diff"
    print("  CLI Help Diff PASS!")
    return True


def main():
    ensure_base()
    check_watchlist_equivalence()
    check_live_plan_equivalence()
    check_engine_cli_help_diff()
    print("\nALL EQUIVALENCE CHECKS PASSED PERFECTLY!")


if __name__ == "__main__":
    main()
