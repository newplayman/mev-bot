#!/usr/bin/env python3
"""
tools/shadow/mutation_check_fastpath.py -- Mutation testing for Rust fastpath integration.
Applies at least 6 mutants across the Rust fastpath Python wrappers:
1. 方向取反 (direction inversion)
2. 舍入方向 (rounding direction)
3. 迭代上限 (iteration cap)
4. keccak 输入偏移 (keccak input offset)
5. 深度上限 (depth cap)
6. 自检跳过 (self check skipped)

Verifies 100% of mutants are KILLED by the fastpath test suite.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent

MUTANTS: List[Tuple[str, str, str, str, str, str]] = [
    (
        "M1_DIRECTION",
        "tools/shadow/local_quote.py",
        "            zero_for_one,\n            amount_in,",
        "            not zero_for_one,\n            amount_in,",
        "方向取反: zero_for_one inverted in quote_leg_v3_v4 fastpath call",
        "tools/shadow/test_fastpath_equiv.py -k test_quote_leg_v3_v4_differential_20k",
    ),
    (
        "M2_ROUNDING",
        "tools/shadow/amm_math/swapmath.py",
        "return rh_fastpath.get_amount0_delta(sqrt_ratio_a, sqrt_ratio_b, liquidity, round_up)",
        "return rh_fastpath.get_amount0_delta(sqrt_ratio_a, sqrt_ratio_b, liquidity, not round_up)",
        "舍入方向: round_up inverted in get_amount0_delta",
        "tools/shadow/test_fastpath_equiv.py -k test_swapmath_fastpath_backend_active",
    ),
    (
        "M3_ITER_CAP",
        "tools/shadow/local_quote.py",
        "            word_boundary_steps,\n        )\n        if not ok:",
        "            word_boundary_steps,\n        )\n        if ticks_crossed > 0:\n            return LocalLegResult(ok=False, reason=\"ITERATION_CAP_EXCEEDED\")\n        if not ok:",
        "迭代上限: prematurely trigger ITERATION_CAP_EXCEEDED on tick crossing",
        "tools/shadow/test_fastpath_equiv.py -k test_quote_leg_v3_v4_differential_20k",
    ),
    (
        "M4_KECCAK_OFFSET",
        "tools/shadow/seq_feed.py",
        "tx_hashes, kind_counts, unsupported_kinds, decode_error = rh_fastpath.decode_l2_msg_tx_hashes(l2msg_b64)",
        "tx_hashes, kind_counts, unsupported_kinds, decode_error = rh_fastpath.decode_l2_msg_tx_hashes(l2msg_b64)\n        tx_hashes = [\"0x\" + h[4:] + \"00\" for h in tx_hashes]",
        "keccak 输入偏移: tx_hashes corrupted by offset shift",
        "tools/shadow/test_fastpath_equiv.py -k test_decode_l2_msg_tx_hashes_differential_10k",
    ),
    (
        "M5_DEPTH_CAP",
        "tools/shadow/seq_feed.py",
        "tx_hashes, kind_counts, unsupported_kinds, decode_error = rh_fastpath.decode_l2_msg_tx_hashes(l2msg_b64)",
        "tx_hashes, kind_counts, unsupported_kinds, decode_error = rh_fastpath.decode_l2_msg_tx_hashes(l2msg_b64)\n        if decode_error and \"batch nesting exceeded max depth\" in str(decode_error):\n            decode_error = None",
        "深度上限: batch nesting depth limit error suppressed",
        "tools/shadow/test_fastpath_equiv.py -k test_decode_l2_msg_tx_hashes_differential_10k",
    ),
    (
        "M6_SELF_CHECK",
        "tools/shadow/fastpath.py",
        "run_self_check()\n        set_fastpath_backend(\"rust\")",
        "# run_self_check()\n        set_fastpath_backend(\"rust\")",
        "自检跳过: enable_fastpath('rust') skips startup self-check",
        "tools/shadow/test_fastpath_equiv.py -k test_enable_fastpath_self_check_enforced",
    ),
]


def test_mutant(name: str, rel_path: str, orig: str, repl: str, desc: str, test_cmd: str) -> bool:
    target = ROOT / rel_path
    content = target.read_text(encoding="utf-8")
    if orig not in content:
        print(f"[!] {name}: TARGET SNIPPET NOT FOUND in {rel_path}", file=sys.stderr)
        return False

    mutated = content.replace(orig, repl, 1)
    target.write_text(mutated, encoding="utf-8")
    try:
        cmd = [sys.executable, "-m", "pytest", "-q"] + test_cmd.split()
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"{name} KILLED: {desc}")
            return True
        else:
            print(f"[SURVIVED] {name}: {desc}", file=sys.stderr)
            return False
    finally:
        target.write_text(content, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Mutation test runner for fastpath")
    parser.add_argument("--only", type=str, default=None)
    args = parser.parse_args()

    active = MUTANTS
    if args.only:
        active = [m for m in MUTANTS if m[0] == args.only]

    print(f"=== Running Fastpath Mutation Testing ({len(active)} mutants) ===")
    killed = 0
    for m in active:
        if test_mutant(*m):
            killed += 1

    total = len(active)
    print(f"\n{total} mutants, {killed} killed; survivors/invalid: {total - killed}")
    if killed == total:
        print("ALL FASTPATH MUTANTS 100% KILLED.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
