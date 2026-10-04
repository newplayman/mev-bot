#!/usr/bin/env python3
"""Mutation testing for local2 V3/V4 word-boundary swap step splitting (R20-TICKWORD).
Tests mutants against tools/shadow/test_tickword.py.
Includes review adversarial mutants (K1-K17) plus M1-M7.
Note: K4 (min_clamp) and K5 (max_clamp) are excluded because they are equivalent mutants
(probe clamp_probe.py proved that dropping the clamp only changes failure reasons under extreme
ticks/amounts like STATE_RANGE_INCOMPLETE -> TICK_OUT_OF_BOUNDS with identical values and ok states).
All active mutants must be KILLED.
"""
from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
TESTS = ["tools/shadow/test_tickword.py"]

LQ = "tools/shadow/local_quote.py"
PL = "tools/shadow/pipeline.py"
RN = "tools/shadow/runner.py"

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: 不拆步
    (
        "M1",
        LQ,
        "        if word_boundary_steps:\n            if zero_for_one:",
        "        if False and word_boundary_steps:\n            if zero_for_one:",
        "M1: 不拆步 (word_boundary_steps disabled, falls back to legacy candidate)",
    ),
    # M2: 边界差一 (下边界 +1)
    (
        "M2",
        LQ,
        "                word_boundary_tick = (word_pos * 256) * ts",
        "                word_boundary_tick = (word_pos * 256 + 1) * ts",
        "M2: 边界差一 (lower word boundary off by one tick)",
    ),
    # M3: 方向反 (zero_for_one 走向了上边界)
    (
        "M3",
        LQ,
        "                word_boundary_tick = (word_pos * 256) * ts\n                cand = sorted_ticks[idx - 1] if idx > 0 else None",
        "                word_boundary_tick = (word_pos * 256 + 255) * ts\n                cand = sorted_ticks[idx - 1] if idx > 0 else None",
        "M3: 方向反 (zero_for_one takes upper boundary instead of lower)",
    ),
    # M4: 字大小错 (256 改为 128)
    (
        "M4",
        LQ,
        "                word_pos = (curr_tick // ts) >> 8",
        "                word_pos = (curr_tick // ts) >> 7",
        "M4: 字大小错 (word shift 7 instead of 8, word size 128 instead of 256)",
    ),
    # M5: 拆步后不更新 liquidity
    (
        "M5",
        LQ,
        "        if curr_price == next_price:\n            if ((zero_for_one and next_tick <= window.min_observed_tick)\n                    or (not zero_for_one and next_tick >= window.max_observed_tick)) and rem > 0:\n                return LocalLegResult(ok=False, reason=\"STATE_RANGE_INCOMPLETE\")\n            if step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net",
        "        if curr_price == next_price:\n            if ((zero_for_one and next_tick <= window.min_observed_tick)\n                    or (not zero_for_one and next_tick >= window.max_observed_tick)) and rem > 0:\n                return LocalLegResult(ok=False, reason=\"STATE_RANGE_INCOMPLETE\")\n            if False and step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net",
        "M5: 拆步后不更新 liquidity (skip liquidity update when crossing initialized tick)",
    ),
    # M6: off 也生效
    (
        "M6",
        LQ,
        "        if word_boundary_steps:\n            if zero_for_one:",
        "        if True:\n            if zero_for_one:",
        "M6: off 也生效 (word boundary steps always active even when flag is off)",
    ),
    # M7: 上边界差一
    (
        "M7",
        LQ,
        "                word_boundary_tick = (word_pos * 256 + 255) * ts",
        "                word_boundary_tick = (word_pos * 256 + 254) * ts",
        "M7: 上边界差一 (upper word boundary off by one tick)",
    ),
    # K1_zfo_trunc: zfo 向 0 取整
    (
        "K1_zfo_trunc",
        LQ,
        "word_pos = (curr_tick // ts) >> 8",
        "word_pos = int(curr_tick / ts) >> 8",
        "K1: zfo compressed uses truncation toward 0 instead of floor (negative non-multiple ticks)",
    ),
    # K1b_ofz_trunc: ofz compressed+1 向 0 取整
    (
        "K1b_ofz_trunc",
        LQ,
        "next_comp = (curr_tick // ts) + 1",
        "next_comp = int(curr_tick / ts) + 1",
        "K1b: ofz compressed+1 uses truncation toward 0",
    ),
    # K2_ofz_no_plus1: ofz 漏 +1
    (
        "K2_ofz_no_plus1",
        LQ,
        "next_comp = (curr_tick // ts) + 1",
        "next_comp = (curr_tick // ts)",
        "K2: ofz forgets compressed+1 (word of current tick instead of next tick)",
    ),
    # K3a_zfo_no_minus1_main: zfo 未初始化边界主路径漏 -1
    (
        "K3a_zfo_no_minus1_main",
        LQ,
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "K3a: zfo uninitialized boundary: state.tick = tickNext (missing -1) in main step path",
    ),
    # K3b_ofz_plus1_main: ofz 未初始化边界主路径多加 1
    (
        "K3b_ofz_plus1_main",
        LQ,
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick + 1\n        elif amount_in_used == 0",
        "K3b: ofz uninitialized boundary: state.tick = tickNext + 1 in main step path",
    ),
    # K3c_zfo_no_minus1_zeroliq: zfo 零流动性快路径漏 -1
    (
        "K3c_zfo_no_minus1_zeroliq",
        LQ,
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n            continue",
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick\n                else:\n                    curr_tick = next_tick\n            continue",
        "K3c: zfo uninitialized boundary: missing -1 in curr_liq==0 fast path",
    ),
    # K6a_zfo_init_at_word_start: 字首已初始化 tick 判成字外
    (
        "K6a_zfo_init_at_word_start",
        LQ,
        "if cand is not None and cand >= word_boundary_tick:",
        "if cand is not None and cand > word_boundary_tick:",
        "K6a: zfo: initialized tick exactly at word start treated as outside word",
    ),
    # K6b_ofz_init_at_word_end: 字尾已初始化 tick 判成字外
    (
        "K6b_ofz_init_at_word_end",
        LQ,
        "if cand is not None and cand <= word_boundary_tick:",
        "if cand is not None and cand < word_boundary_tick:",
        "K6b: ofz: initialized tick exactly at word end treated as outside word",
    ),
    # K7_uninit_counts_crossed: 未初始化边界计入 ticks_crossed
    (
        "K7_uninit_counts_crossed",
        LQ,
        "            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "            else:\n                ticks_crossed += 1\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "K7: uninitialized boundary counted in ticks_crossed",
    ),
    # K8_prescreen_est_not_forwarded: local_prescreen_estimate 不透传
    (
        "K8_prescreen_est_not_forwarded",
        LQ,
        "tok_quote_decimals=decimals, direction=dir_idx, leg_info=info,\n                word_boundary_steps=word_boundary_steps,\n",
        "tok_quote_decimals=decimals, direction=dir_idx, leg_info=info,\n",
        "K8: local_prescreen_estimate does not forward flag to local_quote_two_leg",
    ),
    # K9_pipeline_local2_est_not_forwarded: pipeline local2 路径不透传
    (
        "K9_pipeline_local2_est_not_forwarded",
        PL,
        "unsupported_v3_variants=self.config.unsupported_v3_variants,\n                word_boundary_steps=(self.config.local2_word_boundary_steps == \"on\"),\n            )\n        except Exception:",
        "unsupported_v3_variants=self.config.unsupported_v3_variants,\n            )\n        except Exception:",
        "K9: pipeline _execute_local2_estimate_and_order does not forward flag to local_prescreen_estimate",
    ),
    # K10_pipeline_local_signal_not_forwarded: pipeline local 路径不透传
    (
        "K10_pipeline_local_signal_not_forwarded",
        PL,
        "v2_fee_table=self.config.v2_fee_table,\n                word_boundary_steps=(self.config.local2_word_boundary_steps == \"on\"),\n            )\n            local_quote_latency_ms",
        "v2_fee_table=self.config.v2_fee_table,\n            )\n            local_quote_latency_ms",
        "K10: pipeline local/local+verify path does not forward flag to local_quote_signal",
    ),
    # K11_runner_not_forwarded: runner 恒传 off
    (
        "K11_runner_not_forwarded",
        RN,
        "local2_word_boundary_steps=getattr(args, \"local2_word_boundary_steps\", \"off\") or \"off\",",
        "local2_word_boundary_steps=\"off\",",
        "K11: runner always builds PipelineConfig with off",
    ),
    # K12_one_leg_not_forwarded: _quote_one_leg 不透传
    (
        "K12_one_leg_not_forwarded",
        LQ,
        "        zero_for_one=zero_for_one, amount_in=amount_in,\n        word_boundary_steps=word_boundary_steps,\n    )",
        "        zero_for_one=zero_for_one, amount_in=amount_in,\n    )",
        "K12: _quote_one_leg does not forward flag to quote_leg_v3_v4",
    ),
    # K13_signal_not_forwarded: local_quote_signal 不透传
    (
        "K13_signal_not_forwarded",
        LQ,
        "local_windows=local_windows, v2_fee_table=v2_fee_table, tok_quote_decimals=decimals,\n            word_boundary_steps=word_boundary_steps,\n",
        "local_windows=local_windows, v2_fee_table=v2_fee_table, tok_quote_decimals=decimals,\n",
        "K13: local_quote_signal does not forward flag to local_quote_two_leg",
    ),
    # K14_iter_cap_too_small: 上限不含字步
    (
        "K14_iter_cap_too_small",
        LQ,
        "max_iterations = len(sorted_ticks) + max_words + 8",
        "max_iterations = len(sorted_ticks) + 4",
        "K14: on-mode iteration cap ignores uninitialized word steps",
    ),
    # K15_init_cross_no_minus1: 已初始化 tick 越过漏 -1
    (
        "K15_init_cross_no_minus1",
        LQ,
        "            if step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net\n                    curr_tick = next_tick - 1\n                else:\n                    curr_liq += liq_net\n                    curr_tick = next_tick\n                ticks_crossed += 1\n            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "            if step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net\n                    curr_tick = next_tick\n                else:\n                    curr_liq += liq_net\n                    curr_tick = next_tick\n                ticks_crossed += 1\n            else:\n                if zero_for_one:\n                    curr_tick = next_tick - 1\n                else:\n                    curr_tick = next_tick\n        elif amount_in_used == 0",
        "K15: zfo crossing of an INITIALIZED tick: state.tick = tickNext (missing -1)",
    ),
    # K16_ts_from_window_ignored_ts_1: tickSpacing 恒 1
    (
        "K16_ts_from_window_ignored_ts_1",
        LQ,
        "        ts = int(tick_spacing)\n",
        "        ts = 1\n",
        "K16: tickSpacing ignored (always 1) in quote_leg_v3_v4",
    ),
    # K17_prescreen_impl_not_forwarded: _prescreen_estimate_impl 不透传 (F2 缺陷)
    (
        "K17_prescreen_impl_not_forwarded",
        PL,
        "            unsupported_v3_variants=self.config.unsupported_v3_variants,  # R20-LQ2\n            word_boundary_steps=(self.config.local2_word_boundary_steps == \"on\"),\n        )",
        "            unsupported_v3_variants=self.config.unsupported_v3_variants,  # R20-LQ2\n        )",
        "K17: pipeline _prescreen_estimate_impl does not forward word_boundary_steps to local_prescreen_estimate",
    ),
    # K21_off_also_failclosed: off 模式也 fail-closed
    (
        "K21_off_also_failclosed",
        LQ,
        "    if word_boundary_steps and tick_spacing <= 0:\n        return LocalLegResult(ok=False, reason=\"INVALID_TICK_SPACING\")\n    if tick_spacing <= 0:",
        "    if tick_spacing <= 0:\n        return LocalLegResult(ok=False, reason=\"INVALID_TICK_SPACING\")\n    if tick_spacing <= 0:",
        "K21: off mode also fail-closed when tickSpacing unresolvable (changes off behaviour)",
    ),
    # K22_no_invalid_ts_guard: quote_leg_v3_v4 on 模式缺失无效 ts 守卫
    (
        "K22_no_invalid_ts_guard",
        LQ,
        "        if tick_spacing is None or tick_spacing <= 0:\n            return LocalLegResult(ok=False, reason=\"INVALID_TICK_SPACING\")\n        ts = int(tick_spacing)",
        "        ts = int(tick_spacing)",
        "K22: quote_leg_v3_v4 on-mode invalid tick_spacing guard removed",
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix=f"muttick_{mid}_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new), encoding="utf-8")
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def verify_mutant_importability(m: Tuple[str, str, str, str, str]) -> None:
    """Pre-flight check: mutant must parse as valid AST and import cleanly."""
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces SyntaxError: {e}") from e

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_tick_{mid}_"))
    try:
        _copy_tree(work)
        (work / rel).write_text(mutated_src, encoding="utf-8")
        mod_name = (rel[:-3] if rel.endswith(".py") else rel).replace("/", ".")
        p = subprocess.run(
            [sys.executable, "-c", f"import {mod_name}"],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        if p.returncode != 0:
            raise AssertionError(f"Mutant {mid} failed to import cleanly:\n{p.stdout}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="muttick_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]

    print(f"Pre-flight import check on {len(ms)} mutants...")
    for m in ms:
        verify_mutant_importability(m)
    print("All mutants are syntactically valid and import cleanly!")

    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
