#!/usr/bin/env python3
"""
equiv_check_tickword.py -- Verify off-mode equivalence between baseline tree and tip tree.
Runs randomized quote_leg_v3_v4 across tickSpacings {1, 10, 60, 200} with a fixed seed.
Computes sha256 over full LocalLegResult tuples (ok, reason, amount_out, ticks_crossed, sqrt_price_after).
Usage:
    python3 tools/shadow/equiv_check_tickword.py --base <base_tree> --tip <tip_tree> [--n 20000] [--seed 77]
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

MIN_TICK, MAX_TICK = -887272, 887272


def _ladder_sqrt(tick: int) -> int:
    ladder = [
        (0x2, 0xfff97272373d413259a46990580e213a), (0x4, 0xfff2e50f5f656932ef12357cf3c7fdcc),
        (0x8, 0xffe5caca7e10e4e61c3624eaa0941cd0), (0x10, 0xffcb9843d60f6159c9db58835c926644),
        (0x20, 0xff973b41fa98c081472e6896dfb254c0), (0x40, 0xff2ea16466c96a3843ec78b326b52861),
        (0x80, 0xfe5dee046a99a2a811c461f1969c3053), (0x100, 0xfcbe86c7900a88aedcffc83b479aa3a4),
        (0x200, 0xf987a7253ac413176f2b074cf7815e54), (0x400, 0xf3392b0822b70005940c7a398e4b70f3),
        (0x800, 0xe7159475a2c29b7443b29c7fa6e889d9), (0x1000, 0xd097f3bdfd2022b8845ad8f792aa5825),
        (0x2000, 0xa9f746462d870fdf8a65dc1f90e061e5), (0x4000, 0x70d869a156d2a1b890bb3df62baf32f7),
        (0x8000, 0x31be135f97d08fd981231505542fcfa6), (0x10000, 0x9aa508b5b7a84e1c677de54f3e99bc9),
        (0x20000, 0x5d6af8dedb81196699c329225ee604), (0x40000, 0x2216e584f5fa1ea926041bedfe98),
        (0x80000, 0x48a170391f7dc42444e8fa2),
    ]
    abs_tick = -tick if tick < 0 else tick
    ratio = 0xfffcb933bd6fad37aa2d162d1a594001 if (abs_tick & 0x1) else 0x100000000000000000000000000000000
    for bit, c in ladder:
        if abs_tick & bit:
            ratio = (ratio * c) >> 128
    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio
    return (ratio >> 32) + (0 if (ratio % (1 << 32)) == 0 else 1)


def gen_pool(rng: random.Random, ts: int) -> dict:
    span = rng.choice([300, 800, 2500])
    off_c = rng.choice([0, 0, rng.randint(-40000, 40000), -256 * rng.randint(1, 30), 256 * rng.randint(1, 30)])
    if abs(off_c * ts) > 700000:
        off_c = 0
    special = [256 * k + d for k in range(-12, 13) for d in (-1, 0, 1, 254, 255)]

    def pick():
        if rng.random() < 0.35:
            return off_c + rng.choice(special)
        return off_c + rng.randint(-span, span)

    npos = rng.randint(1, 6)
    positions = []
    for _ in range(npos):
        a, b = pick(), pick()
        if a == b:
            b = a + rng.choice([1, 255, 256, 257, 7])
        lo, hi = min(a, b), max(a, b)
        positions.append((lo * ts, hi * ts, rng.choice([10 ** rng.randint(12, 22) * rng.randint(1, 9)])))
    if rng.random() < 0.5:
        positions.append(((off_c - span * 2) * ts, (off_c + span * 2) * ts, 10 ** rng.randint(11, 18)))
    ticks: dict[int, int] = {}
    for lo, hi, L in positions:
        ticks[lo] = ticks.get(lo, 0) + L
        ticks[hi] = ticks.get(hi, 0) - L
    return dict(positions=positions, ticks=ticks, off_c=off_c)


def liq_at(positions: list, tick: int) -> int:
    return sum(L for lo, hi, L in positions if lo <= tick < hi)


def gen_state(rng: random.Random, ts: int, pool: dict) -> Tuple[int, int, int]:
    positions, ticks = pool["positions"], pool["ticks"]
    lo_t = min(ticks)
    hi_t = max(ticks)
    r = rng.random()
    if r < 0.2:
        t = rng.choice(list(ticks)) + rng.choice([0, 0, -1, 1])
    elif r < 0.4:
        k = rng.randint(-12, 12)
        t = (pool["off_c"] // 256 * 256 + 256 * k + rng.choice([0, 255, 254, 1, 256, -1])) * ts
    else:
        t = rng.randint(lo_t, hi_t)
    if rng.random() < 0.5:
        t = (t // ts) * ts
    t = max(MIN_TICK + 5, min(MAX_TICK - 5, t))

    mode = rng.random()
    if mode < 0.4:
        p = _ladder_sqrt(t)
    elif mode < 0.6:
        p = _ladder_sqrt(t + 1) if t + 1 <= MAX_TICK else _ladder_sqrt(t)
    else:
        a, b = _ladder_sqrt(t), _ladder_sqrt(t + 1)
        p = rng.randint(a, max(a, b - 1))
    liq = liq_at(positions, t)
    return t, p, liq


def window_bounds(rng: random.Random, ts: int, pool: dict, t: int) -> Tuple[int, int]:
    ticks = pool["ticks"]
    lo_c = min(min(ticks) // ts, t // ts)
    hi_c = max(max(ticks) // ts, t // ts)
    lo_w = (lo_c >> 8) - rng.choice([0, 1, 2])
    hi_w = (hi_c >> 8) + rng.choice([0, 1, 2])
    mn, mx = lo_w * 256 * ts, (hi_w * 256 + 255) * ts
    min_bound = -((-MIN_TICK) // ts) * ts
    max_bound = (MAX_TICK // ts) * ts
    return max(min_bound, mn), min(max_bound, mx)


_HASH_WORKER_CODE = """
import argparse, hashlib, inspect, json, os, random, sys

MIN_TICK, MAX_TICK = -887272, 887272

def _ladder_sqrt(tick: int) -> int:
    ladder = [
        (0x2, 0xfff97272373d413259a46990580e213a), (0x4, 0xfff2e50f5f656932ef12357cf3c7fdcc),
        (0x8, 0xffe5caca7e10e4e61c3624eaa0941cd0), (0x10, 0xffcb9843d60f6159c9db58835c926644),
        (0x20, 0xff973b41fa98c081472e6896dfb254c0), (0x40, 0xff2ea16466c96a3843ec78b326b52861),
        (0x80, 0xfe5dee046a99a2a811c461f1969c3053), (0x100, 0xfcbe86c7900a88aedcffc83b479aa3a4),
        (0x200, 0xf987a7253ac413176f2b074cf7815e54), (0x400, 0xf3392b0822b70005940c7a398e4b70f3),
        (0x800, 0xe7159475a2c29b7443b29c7fa6e889d9), (0x1000, 0xd097f3bdfd2022b8845ad8f792aa5825),
        (0x2000, 0xa9f746462d870fdf8a65dc1f90e061e5), (0x4000, 0x70d869a156d2a1b890bb3df62baf32f7),
        (0x8000, 0x31be135f97d08fd981231505542fcfa6), (0x10000, 0x9aa508b5b7a84e1c677de54f3e99bc9),
        (0x20000, 0x5d6af8dedb81196699c329225ee604), (0x40000, 0x2216e584f5fa1ea926041bedfe98),
        (0x80000, 0x48a170391f7dc42444e8fa2),
    ]
    abs_tick = -tick if tick < 0 else tick
    ratio = 0xfffcb933bd6fad37aa2d162d1a594001 if (abs_tick & 0x1) else 0x100000000000000000000000000000000
    for bit, c in ladder:
        if abs_tick & bit:
            ratio = (ratio * c) >> 128
    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio
    return (ratio >> 32) + (0 if (ratio % (1 << 32)) == 0 else 1)

def gen_pool(rng: random.Random, ts: int) -> dict:
    span = rng.choice([300, 800, 2500])
    off_c = rng.choice([0, 0, rng.randint(-40000, 40000), -256 * rng.randint(1, 30), 256 * rng.randint(1, 30)])
    if abs(off_c * ts) > 700000:
        off_c = 0
    special = [256 * k + d for k in range(-12, 13) for d in (-1, 0, 1, 254, 255)]

    def pick():
        if rng.random() < 0.35:
            return off_c + rng.choice(special)
        return off_c + rng.randint(-span, span)

    npos = rng.randint(1, 6)
    positions = []
    for _ in range(npos):
        a, b = pick(), pick()
        if a == b:
            b = a + rng.choice([1, 255, 256, 257, 7])
        lo, hi = min(a, b), max(a, b)
        positions.append((lo * ts, hi * ts, rng.choice([10 ** rng.randint(12, 22) * rng.randint(1, 9)])))
    if rng.random() < 0.5:
        positions.append(((off_c - span * 2) * ts, (off_c + span * 2) * ts, 10 ** rng.randint(11, 18)))
    ticks: dict[int, int] = {}
    for lo, hi, L in positions:
        ticks[lo] = ticks.get(lo, 0) + L
        ticks[hi] = ticks.get(hi, 0) - L
    return dict(positions=positions, ticks=ticks, off_c=off_c)

def liq_at(positions: list, tick: int) -> int:
    return sum(L for lo, hi, L in positions if lo <= tick < hi)

def gen_state(rng: random.Random, ts: int, pool: dict):
    positions, ticks = pool["positions"], pool["ticks"]
    lo_t = min(ticks)
    hi_t = max(ticks)
    r = rng.random()
    if r < 0.2:
        t = rng.choice(list(ticks)) + rng.choice([0, 0, -1, 1])
    elif r < 0.4:
        k = rng.randint(-12, 12)
        t = (pool["off_c"] // 256 * 256 + 256 * k + rng.choice([0, 255, 254, 1, 256, -1])) * ts
    else:
        t = rng.randint(lo_t, hi_t)
    if rng.random() < 0.5:
        t = (t // ts) * ts
    t = max(MIN_TICK + 5, min(MAX_TICK - 5, t))

    mode = rng.random()
    if mode < 0.4:
        p = _ladder_sqrt(t)
    elif mode < 0.6:
        p = _ladder_sqrt(t + 1) if t + 1 <= MAX_TICK else _ladder_sqrt(t)
    else:
        a, b = _ladder_sqrt(t), _ladder_sqrt(t + 1)
        p = rng.randint(a, max(a, b - 1))
    liq = liq_at(positions, t)
    return t, p, liq

def window_bounds(rng: random.Random, ts: int, pool: dict, t: int):
    ticks = pool["ticks"]
    lo_c = min(min(ticks) // ts, t // ts)
    hi_c = max(max(ticks) // ts, t // ts)
    lo_w = (lo_c >> 8) - rng.choice([0, 1, 2])
    hi_w = (hi_c >> 8) + rng.choice([0, 1, 2])
    mn, mx = lo_w * 256 * ts, (hi_w * 256 + 255) * ts
    min_bound = -((-MIN_TICK) // ts) * ts
    max_bound = (MAX_TICK // ts) * ts
    return max(min_bound, mn), min(max_bound, mx)

def run(tree, n, seed, explicit_off):
    abs_tree = os.path.abspath(tree)
    sys.path.insert(0, abs_tree)

    from tools.shadow.local_state import LocalTickWindow
    from tools.shadow.local_quote import quote_leg_v3_v4
    import tools.shadow.local_quote as lq_mod

    loaded_from = os.path.realpath(lq_mod.__file__ or "")
    if not loaded_from.startswith(os.path.realpath(abs_tree)):
        raise RuntimeError(f"Loaded local_quote from {loaded_from}, expected inside {abs_tree}")

    rng = random.Random(seed)
    h = hashlib.sha256()
    total_cases = 0
    ok_cases = 0
    has_flag = "word_boundary_steps" in inspect.signature(quote_leg_v3_v4).parameters

    for ts in (1, 10, 60, 200):
        for _ in range(n):
            pool = gen_pool(rng, ts)
            t, p, liq = gen_state(rng, ts, pool)
            mn, mx = window_bounds(rng, ts, pool, t)
            fee = rng.choice([100, 500, 3000, 10000, 0, 2500])
            zfo = rng.random() < 0.5
            amt = int(10 ** rng.uniform(3, 23))
            win = LocalTickWindow(
                ticks=dict(pool["ticks"]),
                min_observed_tick=mn,
                max_observed_tick=mx,
                tick_spacing=ts,
                fee_pips=fee,
                initialized=True,
            )
            kw = {}
            if explicit_off and has_flag:
                kw["word_boundary_steps"] = False
            r = quote_leg_v3_v4(p, t, liq, fee, ts, win, zfo, amt, **kw)
            record = [r.ok, r.reason, r.amount_out, r.ticks_crossed, r.sqrt_price_after]
            h.update(json.dumps(record, separators=(",", ":")).encode("utf-8"))
            total_cases += 1
            if r.ok:
                ok_cases += 1

    return {"cases": total_cases, "ok_cases": ok_cases, "sha256": h.hexdigest(), "loaded_from": loaded_from}

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tree", required=True)
    p.add_argument("--n", type=int, default=20000)
    p.add_argument("--seed", type=int, default=77)
    p.add_argument("--explicit-off", action="store_true")
    args = p.parse_args()
    res = run(args.tree, args.n, args.seed, args.explicit_off)
    print(json.dumps(res))
"""


def compute_hash_in_subprocess(tree: str, n: int, seed: int, explicit_off: bool = False) -> Dict[str, Any]:
    abs_tree = str(Path(tree).resolve())
    cmd = [
        sys.executable,
        "-c",
        _HASH_WORKER_CODE,
        "--tree",
        abs_tree,
        "--n",
        str(n),
        "--seed",
        str(seed),
    ]
    if explicit_off:
        cmd.append("--explicit-off")
    p = subprocess.run(cmd, cwd=abs_tree, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        print(f"Error computing hash on {tree}:\n{p.stderr}", file=sys.stderr)
        p.check_returncode()
    return json.loads(p.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description="Tickword off-mode equivalence checker")
    parser.add_argument("--base", help="Path to base tree")
    parser.add_argument("--tip", help="Path to tip tree")
    parser.add_argument("--tree", help="Single tree path to inspect")
    parser.add_argument("--n", type=int, default=20000, help="Cases per tickSpacing (total = 4*n)")
    parser.add_argument("--seed", type=int, default=77, help="Random seed")
    args = parser.parse_args()

    if args.tree:
        res = compute_hash_in_subprocess(args.tree, args.n, args.seed)
        print(f"[*] tree: {args.tree} cases: {res['cases']} ok: {res['ok_cases']} sha256: {res['sha256']}")
        return 0

    if not args.base or not args.tip:
        parser.error("Specify either --tree or both --base and --tip")

    from concurrent.futures import ThreadPoolExecutor
    print(f"[*] Computing base and tip hashes (n={args.n} per spacing, total {4 * args.n} cases, seed={args.seed})...", flush=True)
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_base = ex.submit(compute_hash_in_subprocess, args.base, args.n, args.seed)
        f_tip_default = ex.submit(compute_hash_in_subprocess, args.tip, args.n, args.seed, False)
        f_tip_explicit = ex.submit(compute_hash_in_subprocess, args.tip, args.n, args.seed, True)
        res_base = f_base.result()
        res_tip_default = f_tip_default.result()
        res_tip_explicit = f_tip_explicit.result()

    print(f"    Base sha256: {res_base['sha256']} (cases={res_base['cases']}, ok={res_base['ok_cases']})")
    print(f"    Tip default sha256: {res_tip_default['sha256']}")
    print(f"    Tip explicit-off sha256: {res_tip_explicit['sha256']}")

    if res_base["sha256"] != res_tip_default["sha256"]:
        print("[!] ERROR: tip default-off hash mismatch with base!", file=sys.stderr)
        return 1
    if res_base["sha256"] != res_tip_explicit["sha256"]:
        print("[!] ERROR: tip explicit-off hash mismatch with base!", file=sys.stderr)
        return 1

    print(
        f"[*] EQUIVALENCE VERIFIED: 0 diff (base and tip quote_leg results byte-for-byte identical across {res_base['cases']} cases)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
