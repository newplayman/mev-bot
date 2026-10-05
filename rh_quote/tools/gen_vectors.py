#!/usr/bin/env python3
"""
Deterministic test vector generator for rh_quote (P1-D).
Generates:
  - tests/vectors/leg_vectors.json: 20,000 quote_leg_v2 / quote_leg_v3_v4 cases
  - tests/vectors/two_leg_vectors.json: 3,000 local_quote_two_leg / search_optimal_size cases
  - tests/vectors/prescreen_vectors.json: 1,000 local_prescreen_estimate / prescreen_decide cases
"""

import os
import sys
import json
import math
import random
from pathlib import Path

ORACLE_DIR = "/tmp/a6ba740_oracle"
if not os.path.isdir(ORACLE_DIR):
    os.makedirs(ORACLE_DIR, exist_ok=True)
    os.system(f"git archive a6ba740 tools config | tar -x -C {ORACLE_DIR}")

if sys.path[0] != ORACLE_DIR:
    sys.path.insert(0, ORACLE_DIR)

import tools.shadow.local_quote as lq
from tools.shadow.local_state import LocalTickWindow
from tools.shadow.amm_state import PoolState
from tools.shadow.detect import MispriceSignal
from tools.shadow.quote import CachedTaxStatus, lookup_cached_tax_status
from tools.shadow.unsupported_variants import UnsupportedV3Variants
from tools.shadow.amm_math.v2_math import V2FeeResolution
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick, MIN_TICK, MAX_TICK
from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR

assert lq.__file__.startswith(ORACLE_DIR), f"Oracle local_quote not from {ORACLE_DIR}: {lq.__file__}"

# Monkeypatch time in oracle for 100% determinism
FIXED_TIME = 10_000_000_000_000
import time
from datetime import datetime, timezone
time.perf_counter_ns = lambda: FIXED_TIME
time.monotonic_ns = lambda: FIXED_TIME
lq.time.perf_counter_ns = lambda: FIXED_TIME
lq.time.monotonic_ns = lambda: FIXED_TIME

import tools.rh_tax_probe_cache as tc
tc._now_utc = lambda: datetime(2026, 10, 6, 12, 0, 0, tzinfo=timezone.utc)

SEED = 133742
random.seed(SEED)

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "tests" / "vectors"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def hex_or_none(v):
    if v is None:
        return None
    return float(v).hex()


def str_or_none(v):
    if v is None:
        return None
    return str(v)


def generate_leg_vectors():
    print("Generating leg_vectors.json (20,000 cases)...")
    vectors = []

    # 1. V2 legs (5,000 cases)
    for i in range(5000):
        if i < 50:
            r_in = random.choice([0, 1, 10, 100, 1000])
            r_out = random.choice([0, 1, 10, 100, 1000])
        elif i < 200:
            r_in = random.randint(10**18, 10**24)
            r_out = random.randint(10**18, 10**24)
        else:
            r_in = random.randint(10**6, 10**28)
            r_out = random.randint(10**6, 10**28)

        if i % 10 == 0:
            amt_in = 0
        elif i % 10 == 1:
            amt_in = 1
        elif i % 10 == 2:
            amt_in = r_in * 2
        else:
            amt_in = random.randint(1, max(1, r_in // 2))

        fee_choices = [
            (30, 10000, True, True),
            (25, 10000, True, True),
            (100, 10000, True, True),
            (0, 10000, True, True),
            (30, 10000, True, False),
            (0, 0, False, False),
        ]
        fn, fd, fok, fver = fee_choices[i % len(fee_choices)]
        fee_res = V2FeeResolution(
            ok=fok,
            reason="OK" if fok else "FEE_ERR",
            fee_numerator=fn,
            fee_denominator=fd,
            source="test",
            verified=fver,
        )

        res = lq.quote_leg_v2(r_in, r_out, amt_in, fee_res)
        vectors.append({
            "t": "v2",
            "rin": str(r_in),
            "rout": str(r_out),
            "ain": str(amt_in),
            "fn": fn,
            "fd": fd,
            "fok": fok,
            "fver": fver,
            "ok": res.ok,
            "reason": res.reason,
            "aout": str(res.amount_out),
            "tc": res.ticks_crossed,
        })

    # 2. V3/V4 legs (15,000 cases)
    spacings = [1, 10, 60, 200]
    fee_pips_list = [100, 500, 3000, 10000, 2500]

    for i in range(15000):
        ts = spacings[i % len(spacings)]
        fee_pips = fee_pips_list[(i // len(spacings)) % len(fee_pips_list)]
        zero_for_one = (i % 2 == 0)
        word_boundary = ((i // 2) % 2 == 1)

        if i < 200:
            tick = (random.randint(-100, 100) // ts) * ts
        elif i < 500:
            tick = -887200 if zero_for_one else 887200
            tick = (tick // ts) * ts
        else:
            tick = (random.randint(-100000, 100000) // ts) * ts

        tick = max(MIN_TICK, min(MAX_TICK, tick))
        sp = get_sqrt_ratio_at_tick(tick)

        if i % 20 == 0:
            liq = 0
        elif i % 20 == 1:
            liq = random.randint(1, 1000)
        else:
            liq = random.randint(10**6, 10**22)

        num_ticks = random.randint(1, 6)
        ticks = {}
        min_obs = tick - 100 * ts
        max_obs = tick + 100 * ts

        if i % 15 == 0:
            min_obs = tick - 2 * ts
            max_obs = tick + 2 * ts

        for k in range(1, num_ticks + 1):
            t_down = max(MIN_TICK, tick - k * ts * 2)
            t_up = min(MAX_TICK, tick + k * ts * 2)
            net_val = random.randint(10**6, 10**18)
            ticks[t_down] = net_val
            ticks[t_up] = -net_val

        initialized = True
        init_reason = ""
        if i % 30 == 0:
            initialized = False
            init_reason = "MOCK_UNINITIALIZED"

        win = LocalTickWindow(
            ticks=ticks,
            min_observed_tick=min_obs,
            max_observed_tick=max_obs,
            tick_spacing=ts,
            fee_pips=fee_pips & 0xFFFFFF,
            initialized=initialized,
            init_reason=init_reason,
            sqrt_price_x96=sp,
            tick=tick,
            liquidity=liq,
        )

        if i % 10 == 0:
            amt_in = 0
        elif i % 10 == 1:
            amt_in = 1
        elif i % 10 == 2:
            amt_in = random.randint(10**26, 10**32)
        else:
            amt_in = random.randint(10**4, 10**18)

        res = lq.quote_leg_v3_v4(
            sqrt_price_x96=sp,
            tick=tick,
            liquidity=liq,
            fee_pips=fee_pips,
            tick_spacing=ts,
            window=win,
            zero_for_one=zero_for_one,
            amount_in=amt_in,
            word_boundary_steps=word_boundary,
        )

        vectors.append({
            "t": "v3_v4",
            "sp": str(sp),
            "tick": tick,
            "liq": str(liq),
            "fee": fee_pips,
            "ts": ts,
            "zfo": zero_for_one,
            "ain": str(amt_in),
            "wb": word_boundary,
            "win": {
                "ticks": [[t, str(ticks[t])] for t in sorted(ticks.keys())],
                "min": min_obs,
                "max": max_obs,
                "ts": ts,
                "fee": fee_pips & 0xFFFFFF,
                "init": initialized,
                "r": init_reason,
            },
            "ok": res.ok,
            "reason": res.reason,
            "aout": str(res.amount_out),
            "tc": res.ticks_crossed,
            "spa": str_or_none(res.sqrt_price_after),
        })

    out_file = OUTPUT_DIR / "leg_vectors.json"
    with open(out_file, "w") as f:
        json.dump(vectors, f, separators=(",", ":"))
    print(f"leg_vectors.json written: {len(vectors)} vectors, size: {out_file.stat().st_size / 1024 / 1024:.2f} MB")


def generate_two_leg_vectors():
    print("Generating two_leg_vectors.json (3,000 cases)...")
    vectors = []

    tokens = [USDG_ADDR, USDC_ADDR, WETH_ADDR]
    other_tokens = [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x6982508145454ce325ddbe47a25d4ec3d2311933",
        "0xdac17f958d2ee523a2206206994597c13d831ec7",
    ]

    for i in range(2000):
        pair_type_idx = i % 4
        is_v3_c = pair_type_idx in (1, 2)
        is_v4_c = pair_type_idx == 3
        is_v3_e = pair_type_idx == 2
        is_v4_e = pair_type_idx in (2, 3)

        tok_quote = tokens[i % len(tokens)]
        tok_base = other_tokens[i % len(other_tokens)]
        decimals = 6 if tok_quote in (USDG_ADDR, USDC_ADDR) else 18
        direction = 1 if (i % 2 == 0) else 2
        word_boundary = ((i // 2) % 2 == 1)

        pool_c = f"0x1111{i:04x}11111111111111111111111111111111"
        pool_e = f"0x2222{i:04x}22222222222222222222222222222222"

        factory_c = f"0xfc{i % 5:02x}000000000000000000000000000000000000"
        factory_e = f"0xfe{i % 5:02x}000000000000000000000000000000000000"
        v2_fee_table = {
            factory_c: {"fee_numerator": 30, "fee_denominator": 10000, "verified": True},
            factory_e: {"fee_numerator": 30, "fee_denominator": 10000, "verified": True},
        }

        meta_c = {
            "pool": pool_c,
            "token0": min(tok_quote, tok_base),
            "token1": max(tok_quote, tok_base),
            "factory": factory_c,
            "fee": 3000 if (is_v3_c or is_v4_c) else 30,
            "fee_pips": 3000 if (is_v3_c or is_v4_c) else None,
            "is_v3": is_v3_c,
            "is_v4": is_v4_c,
            "tick_spacing": 60 if (is_v3_c or is_v4_c) else None,
        }
        meta_e = {
            "pool": pool_e,
            "token0": min(tok_quote, tok_base),
            "token1": max(tok_quote, tok_base),
            "factory": factory_e,
            "fee": 3000 if (is_v3_e or is_v4_e) else 30,
            "fee_pips": 3000 if (is_v3_e or is_v4_e) else None,
            "is_v3": is_v3_e,
            "is_v4": is_v4_e,
            "tick_spacing": 60 if (is_v3_e or is_v4_e) else None,
        }

        r0_c = random.randint(10**18, 10**24)
        r1_c = random.randint(10**18, 10**24)
        r0_e = random.randint(10**18, 10**24)
        r1_e = random.randint(10**18, 10**24)

        sp_c = get_sqrt_ratio_at_tick(0)
        sp_e = get_sqrt_ratio_at_tick(120)
        liq_c = random.randint(10**12, 10**20)
        liq_e = random.randint(10**12, 10**20)

        v4_proto_c = ((i % 16) << 12) | ((i * 3) % 16) if is_v4_c else None
        v4_proto_e = (((i + 1) % 16) << 12) | ((i * 5) % 16) if is_v4_e else None
        v4_swap_zfo_c = (500 if i % 7 == 0 else None) if is_v4_c else None
        v4_swap_ofz_c = (600 if i % 7 == 0 else None) if is_v4_c else None

        state_c = PoolState(
            pool=pool_c,
            venue="v3" if is_v3_c else "v4" if is_v4_c else "v2",
            pair=(meta_c["token0"], meta_c["token1"]),
            price=1.0,
            block_number=1000,
            tx_hash=None,
            log_index=None,
            updated_local_monotonic_ns=1000,
            updated_wall_utc=0.0,
            reserve0=r0_c if not (is_v3_c or is_v4_c) else None,
            reserve1=r1_c if not (is_v3_c or is_v4_c) else None,
            sqrt_price_x96=sp_c if (is_v3_c or is_v4_c) else None,
            tick=0 if (is_v3_c or is_v4_c) else None,
            liquidity=liq_c if (is_v3_c or is_v4_c) else None,
            v4_swap_fee_zfo=v4_swap_zfo_c,
            v4_swap_fee_ofz=v4_swap_ofz_c,
        )
        state_e = PoolState(
            pool=pool_e,
            venue="v3" if is_v3_e else "v4" if is_v4_e else "v2",
            pair=(meta_e["token0"], meta_e["token1"]),
            price=1.0,
            block_number=1000,
            tx_hash=None,
            log_index=None,
            updated_local_monotonic_ns=1000,
            updated_wall_utc=0.0,
            reserve0=r0_e if not (is_v3_e or is_v4_e) else None,
            reserve1=r1_e if not (is_v3_e or is_v4_e) else None,
            sqrt_price_x96=sp_e if (is_v3_e or is_v4_e) else None,
            tick=120 if (is_v3_e or is_v4_e) else None,
            liquidity=liq_e if (is_v3_e or is_v4_e) else None,
        )

        windows = {}
        if is_v3_c or is_v4_c:
            win_c = LocalTickWindow(
                ticks={-600: 10**18, 600: -10**18},
                min_observed_tick=-6000,
                max_observed_tick=6000,
                tick_spacing=60,
                fee_pips=3000,
                initialized=True,
                v4_protocol_fee=v4_proto_c,
                v4_lp_fee=2500 if is_v4_c else None,
            )
            windows[pool_c.lower()] = win_c
        if is_v3_e or is_v4_e:
            win_e = LocalTickWindow(
                ticks={-600: 10**18, 600: -10**18},
                min_observed_tick=-6000,
                max_observed_tick=6000,
                tick_spacing=60,
                fee_pips=3000,
                initialized=True,
                v4_protocol_fee=v4_proto_e,
                v4_lp_fee=2500 if is_v4_e else None,
            )
            windows[pool_e.lower()] = win_e

        if i % 15 == 0:
            amt_in = 0
        elif i % 15 == 1:
            amt_in = 10**30
        else:
            amt_in = random.randint(10**4, 10**16)

        leg_info = {}
        res_quote, _elapsed = lq.local_quote_two_leg(
            tok_quote=tok_quote,
            tok_base=tok_base,
            amount_in=amt_in,
            pool_meta_cheap=meta_c,
            pool_meta_expensive=meta_e,
            state_cheap=state_c,
            state_expensive=state_e,
            local_windows=windows,
            v2_fee_table=v2_fee_table,
            tok_quote_decimals=decimals,
            direction=direction,
            leg_info=leg_info,
            word_boundary_steps=word_boundary,
        )

        vectors.append({
            "type": "two_leg",
            "tok_q": tok_quote,
            "tok_b": tok_base,
            "ain": str(amt_in),
            "dir": direction,
            "wb": word_boundary,
            "dec": decimals,
            "mc": meta_c,
            "me": meta_e,
            "sc": {
                "venue": state_c.venue,
                "reserve0": str_or_none(state_c.reserve0),
                "reserve1": str_or_none(state_c.reserve1),
                "sqrt_price_x96": str_or_none(state_c.sqrt_price_x96),
                "tick": state_c.tick,
                "liquidity": str_or_none(state_c.liquidity),
                "v4_swap_fee_zfo": state_c.v4_swap_fee_zfo,
                "v4_swap_fee_ofz": state_c.v4_swap_fee_ofz,
            },
            "se": {
                "venue": state_e.venue,
                "reserve0": str_or_none(state_e.reserve0),
                "reserve1": str_or_none(state_e.reserve1),
                "sqrt_price_x96": str_or_none(state_e.sqrt_price_x96),
                "tick": state_e.tick,
                "liquidity": str_or_none(state_e.liquidity),
                "v4_swap_fee_zfo": state_e.v4_swap_fee_zfo,
                "v4_swap_fee_ofz": state_e.v4_swap_fee_ofz,
            },
            "wins": {
                k: {
                    "ticks": [[t, str(w.ticks[t])] for t in sorted(w.ticks.keys())],
                    "min": w.min_observed_tick,
                    "max": w.max_observed_tick,
                    "ts": w.tick_spacing,
                    "fee": w.fee_pips,
                    "init": w.initialized,
                    "v4_proto": w.v4_protocol_fee,
                    "v4_lp": w.v4_lp_fee,
                }
                for k, w in windows.items()
            },
            "v2_fees": v2_fee_table,
            "res": {
                "ok": res_quote.ok,
                "reason": res_quote.reason,
                "sz": str(res_quote.size_quote_units),
                "dir": res_quote.direction,
                "l1": str(res_quote.leg1_out),
                "l2": str(res_quote.leg2_out),
                "gross": str(res_quote.gross_profit_quote_units),
                "mc": res_quote.model_cheap,
                "me": res_quote.model_expensive,
                "fee1": res_quote.fee_pips_leg1,
                "fee2": res_quote.fee_pips_leg2,
            },
        })

    # 2. 1,000 cases of search_optimal_size
    for i in range(1000):
        lo = random.randint(1, 1000)
        hi = lo + random.randint(100, 1000000)
        min_step = random.choice([1, 5, 10, 50])
        max_evals = random.choice([15, 30, 60])

        pattern = i % 5
        if pattern == 0:
            peak_x = random.randint(lo, hi)
            def pfn(x, px=peak_x):
                return -(x - px)**2 + 10**12
            ctype = "unimodal"
            cparams = {"peak_x": peak_x}
        elif pattern == 1:
            def pfn(x):
                return 2 * x + 100
            ctype = "increasing"
            cparams = {}
        elif pattern == 2:
            def pfn(x):
                return -3 * x + 10**8
            ctype = "decreasing"
            cparams = {}
        elif pattern == 3:
            def pfn(x):
                return None
            ctype = "infeasible_all"
            cparams = {}
        else:
            feas_hi = lo + (hi - lo) // 2
            peak_x = lo + (feas_hi - lo) // 2
            def pfn(x, fh=feas_hi, px=peak_x):
                if x > fh:
                    return None
                return -(x - px)**2 + 10**10
            ctype = "infeasible_upper"
            cparams = {"feas_hi": feas_hi, "peak_x": peak_x}

        bx, bp, evals = lq.search_optimal_size(pfn, lo=lo, hi=hi, min_step=min_step, max_evals=max_evals)

        vectors.append({
            "type": "search_size",
            "lo": str(lo),
            "hi": str(hi),
            "step": str(min_step),
            "max_evals": max_evals,
            "ctype": ctype,
            "cparams": cparams,
            "bx": str(bx),
            "bp": str_or_none(bp if bp != -1 else None),
            "evals": evals,
        })

    out_file = OUTPUT_DIR / "two_leg_vectors.json"
    with open(out_file, "w") as f:
        json.dump(vectors, f, separators=(",", ":"))
    print(f"two_leg_vectors.json written: {len(vectors)} vectors, size: {out_file.stat().st_size / 1024 / 1024:.2f} MB")


def generate_prescreen_vectors():
    print("Generating prescreen_vectors.json (1,000 cases)...")
    vectors = []

    tokens = [USDG_ADDR, USDC_ADDR, WETH_ADDR]
    other_tokens = [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x6982508145454ce325ddbe47a25d4ec3d2311933",
        "0xdac17f958d2ee523a2206206994597c13d831ec7",
    ]

    for i in range(1000):
        tok_quote = tokens[i % len(tokens)]
        tok_base = other_tokens[i % len(other_tokens)]

        pool_c = f"0x1111{i:04x}11111111111111111111111111111111"
        pool_e = f"0x2222{i:04x}22222222222222222222222222222222"

        fail_mode = i % 25

        if fail_mode == 1:
            pair = ("0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")
        else:
            pair = (tok_quote, tok_base)

        sig = MispriceSignal(
            pool_cheap=pool_c,
            pool_expensive=pool_e,
            pair=pair,
            price_cheap=2000.0,
            price_expensive=2050.0,
            gap_bps=250.0,
            hurdle_bps=50.0,
            excess_bps=200.0,
            fee_cheap_bps=30.0,
            fee_expensive_bps=30.0,
            usd_volume_cheap=100000.0,
            usd_volume_expensive=100000.0,
            block_number=1234567 + i,
            detected_local_monotonic_ns=FIXED_TIME,
        )

        pair_type = (i // 25) % 4
        is_v3_c = pair_type in (1, 2)
        is_v4_c = pair_type == 3
        is_v3_e = pair_type == 2
        is_v4_e = pair_type in (2, 3)

        factory_c = "0x5c69bee701ef814a2b6a3edd4b1652cb9cc5aa6f"
        factory_e = "0x5c69bee701ef814a2b6a3edd4b1652cb9cc5aa6f"
        if fail_mode == 4:
            factory_c = "0xc802000000000000000000000000000000000000"

        meta_c = {
            "pool": pool_c,
            "token0": min(pair[0], pair[1]),
            "token1": max(pair[0], pair[1]),
            "factory": factory_c,
            "fee": 3000 if (is_v3_c or is_v4_c) else (0 if fail_mode == 4 else 30),
            "fee_pips": 3000 if (is_v3_c or is_v4_c) else None,
            "is_v3": is_v3_c,
            "is_v4": is_v4_c,
            "tick_spacing": 60 if (is_v3_c or is_v4_c) else None,
            "hooks": "0x0000000000000000000000000000000000000001" if (fail_mode == 3 and is_v4_c) else "0x0000000000000000000000000000000000000000",
        }
        meta_e = {
            "pool": pool_e,
            "token0": min(pair[0], pair[1]),
            "token1": max(pair[0], pair[1]),
            "factory": factory_e,
            "fee": 3000 if (is_v3_e or is_v4_e) else 30,
            "fee_pips": 3000 if (is_v3_e or is_v4_e) else None,
            "is_v3": is_v3_e,
            "is_v4": is_v4_e,
            "tick_spacing": 60 if (is_v3_e or is_v4_e) else None,
            "hooks": "0x0000000000000000000000000000000000000000",
        }

        state_c = PoolState(
            pool=pool_c,
            venue="v3" if is_v3_c else "v4" if is_v4_c else "v2",
            pair=(meta_c["token0"], meta_c["token1"]),
            price=2000.0,
            block_number=1234567 + i,
            tx_hash=None,
            log_index=None,
            updated_local_monotonic_ns=FIXED_TIME,
            updated_wall_utc=0.0,
            reserve0=2000000 * 10**6 if not (is_v3_c or is_v4_c) else None,
            reserve1=1000 * 10**18 if not (is_v3_c or is_v4_c) else None,
            sqrt_price_x96=get_sqrt_ratio_at_tick(0) if (is_v3_c or is_v4_c) else None,
            tick=0 if (is_v3_c or is_v4_c) else None,
            liquidity=10**18 if (is_v3_c or is_v4_c) else None,
        )
        state_e = PoolState(
            pool=pool_e,
            venue="v3" if is_v3_e else "v4" if is_v4_e else "v2",
            pair=(meta_e["token0"], meta_e["token1"]),
            price=2050.0,
            block_number=1234567 + i,
            tx_hash=None,
            log_index=None,
            updated_local_monotonic_ns=FIXED_TIME,
            updated_wall_utc=0.0,
            reserve0=2050000 * 10**6 if not (is_v3_e or is_v4_e) else None,
            reserve1=1000 * 10**18 if not (is_v3_e or is_v4_e) else None,
            sqrt_price_x96=get_sqrt_ratio_at_tick(120) if (is_v3_e or is_v4_e) else None,
            tick=120 if (is_v3_e or is_v4_e) else None,
            liquidity=10**18 if (is_v3_e or is_v4_e) else None,
        )

        pool_states = {}
        if fail_mode != 2:
            pool_states[pool_c] = state_c
            pool_states[pool_e] = state_e

        windows = {}
        last_ref_ns = FIXED_TIME - (100 * 10**9 if fail_mode == 11 else 5 * 10**9)
        min_obs = -60 if fail_mode == 12 else -60000
        max_obs = 60 if fail_mode == 12 else 60000

        if is_v3_c or is_v4_c:
            win_c = LocalTickWindow(
                ticks={-600: 10**18, 600: -10**18},
                min_observed_tick=min_obs,
                max_observed_tick=max_obs,
                tick_spacing=60,
                fee_pips=3000,
                initialized=(fail_mode != 7),
                init_reason="MOCK_UNINIT" if fail_mode == 7 else "",
                last_refresh_block=1234560,
                last_refresh_monotonic_ns=last_ref_ns,
                pinned_block=1234560,
            )
            windows[pool_c.lower()] = win_c

        if is_v3_e or is_v4_e:
            win_e = LocalTickWindow(
                ticks={-600: 10**18, 600: -10**18},
                min_observed_tick=min_obs,
                max_observed_tick=max_obs,
                tick_spacing=60,
                fee_pips=3000,
                initialized=True,
                last_refresh_block=1234560,
                last_refresh_monotonic_ns=last_ref_ns,
                pinned_block=1234560,
            )
            windows[pool_e.lower()] = win_e

        v2_fee_table = {
            factory_c: {"fee_numerator": 30, "fee_denominator": 10000, "verified": fail_mode != 6},
            factory_e: {"fee_numerator": 30, "fee_denominator": 10000, "verified": True},
        }

        eth_price = None if fail_mode == 9 else 2000.0
        base_fee = None if fail_mode == 8 else 10 * 10**9
        caps = {"USDG": 100000 * 10**6, "USDC": 100000 * 10**6, "WETH": 50 * 10**18}
        prune_dir = (fail_mode == 10) or (i % 3 == 0)
        word_boundary = (i % 2 == 1)

        tax_cache = None
        if i % 4 == 0:
            from tools.shadow.quote import _recipient_kind_and_addr_for_leg
            kc, rc, vc = _recipient_kind_and_addr_for_leg(meta_c, pool_c)
            ke, re, ve = _recipient_kind_and_addr_for_leg(meta_e, pool_e)
            key_c = f"{tok_base.lower()}|{kc}|{rc.lower()}"
            key_e = f"{tok_base.lower()}|{ke}|{re.lower()}"
            now_str = "2026-10-06T12:00:00+00:00"
            tax_cache = {
                "tax_results": {
                    key_c: {
                        "rule_version": vc,
                        "probed_at_utc": now_str,
                        "status": "OK",
                        "deficit_bps": 50.0,
                    },
                    key_e: {
                        "rule_version": ve,
                        "probed_at_utc": now_str,
                        "status": "OK",
                        "deficit_bps": 20.0,
                    },
                }
            }

        tax_res = lookup_cached_tax_status(
            persistent_cache=tax_cache,
            tok_base=tok_base,
            pool_meta_cheap=meta_c,
            pool_meta_expensive=meta_e,
            pool_addr_cheap=sig.pool_cheap,
            pool_addr_expensive=sig.pool_expensive,
        )
        tax_probe_for_rust = {
            "status": tax_res.status,
            "def_c": hex_or_none(tax_res.deficit_bps_cheap),
            "def_e": hex_or_none(tax_res.deficit_bps_expensive),
        }

        res = lq.local_prescreen_estimate(
            signal=sig,
            pool_meta_cheap=meta_c,
            pool_meta_expensive=meta_e,
            pool_states=pool_states,
            local_windows=windows,
            eth_price_usd=eth_price,
            flashloan_cap_wei_by_asset=caps,
            v2_fee_table=v2_fee_table,
            tax_probe_cache=tax_cache,
            base_fee_wei=base_fee,
            median_gas_used=200000,
            min_net_profit_usd=0.0,
            prune_directions=prune_dir,
            unsupported_v3_variants=None,
            word_boundary_steps=word_boundary,
        )

        interior = lq.is_partial_grid_interior(res)
        is_hooked = (meta_c.get("is_v4") and lq.v4_hooks_nonzero(meta_c)) or (meta_e.get("is_v4") and lq.v4_hooks_nonzero(meta_e))
        hooked_policy = "drop" if i % 2 == 0 else "pass"
        max_win_age = 10.0 if fail_mode == 11 else 0.0

        dec_tuple = lq.prescreen_decide(
            res=res,
            is_hooked=is_hooked,
            hooked_policy=hooked_policy,
            min_net_profit_usd=0.0,
            m_abs_usd=0.02,
            m_bps=5.0,
            holdout_pct=0.0,
            rng=None,
            max_window_age_s=max_win_age,
        )

        vectors.append({
            "sig": {
                "c": sig.pool_cheap,
                "e": sig.pool_expensive,
                "pair": list(sig.pair),
                "blk": sig.block_number,
                "mono": sig.detected_local_monotonic_ns,
            },
            "mc": meta_c,
            "me": meta_e,
            "states": {
                p: {
                    "venue": s.venue,
                    "reserve0": str_or_none(s.reserve0),
                    "reserve1": str_or_none(s.reserve1),
                    "sqrt_price_x96": str_or_none(s.sqrt_price_x96),
                    "tick": s.tick,
                    "liquidity": str_or_none(s.liquidity),
                }
                for p, s in pool_states.items()
            },
            "wins": {
                p: {
                    "ticks": [[t, str(w.ticks[t])] for t in sorted(w.ticks.keys())],
                    "min": w.min_observed_tick,
                    "max": w.max_observed_tick,
                    "ts": w.tick_spacing,
                    "fee": w.fee_pips,
                    "init": w.initialized,
                    "r": w.init_reason,
                    "lrb": w.last_refresh_block,
                    "mono": w.last_refresh_monotonic_ns,
                    "pin": w.pinned_block,
                }
                for p, w in windows.items()
            },
            "eth_hex": hex_or_none(eth_price),
            "caps": {k: str(v) for k, v in caps.items()},
            "v2_fees": v2_fee_table,
            "tax_probe": tax_probe_for_rust,
            "base_fee": str_or_none(base_fee),
            "gas": 200000,
            "min_net_hex": hex_or_none(0.0),
            "prune": prune_dir,
            "wb": word_boundary,
            "hooked": is_hooked,
            "hook_policy": hooked_policy,
            "m_abs_hex": hex_or_none(0.02),
            "m_bps_hex": hex_or_none(5.0),
            "max_age_hex": hex_or_none(max_win_age),
            "res": {
                "ok": res.ok,
                "reason": res.reason,
                "d1_ok": res.dir1_ok,
                "d1_sz": str_or_none(res.dir1_size),
                "d1_sz_usd": hex_or_none(res.dir1_size_usd),
                "d1_out": str_or_none(res.dir1_amount_out),
                "d1_gross": str_or_none(res.dir1_gross),
                "d1_gross_usd": hex_or_none(res.dir1_gross_usd),
                "d1_net_usd": hex_or_none(res.dir1_net_usd),
                "d2_ok": res.dir2_ok,
                "d2_sz": str_or_none(res.dir2_size),
                "d2_sz_usd": hex_or_none(res.dir2_size_usd),
                "d2_out": str_or_none(res.dir2_amount_out),
                "d2_gross": str_or_none(res.dir2_gross),
                "d2_gross_usd": hex_or_none(res.dir2_gross_usd),
                "d2_net_usd": hex_or_none(res.dir2_net_usd),
                "best_dir": res.best_dir,
                "best_sz": str_or_none(res.best_size),
                "best_sz_usd": hex_or_none(res.best_size_usd),
                "best_gross": str_or_none(res.best_gross),
                "best_gross_usd": hex_or_none(res.best_gross_usd),
                "best_net_usd": hex_or_none(res.best_net_usd),
                "tax_status": res.tax_status,
                "tax_cost_usd": hex_or_none(res.tax_cost_usd),
                "pg_reason": res.partial_grid_reason,
                "lrb_c": res.window_last_refresh_block_cheap,
                "lrb_e": res.window_last_refresh_block_expensive,
                "age_c": hex_or_none(res.window_age_s_cheap),
                "age_e": hex_or_none(res.window_age_s_expensive),
                "pin_c": res.window_pinned_cheap,
                "pin_e": res.window_pinned_expensive,
                "nt_c": res.window_n_ticks_cheap,
                "nt_e": res.window_n_ticks_expensive,
            },
            "interior": interior,
            "decide": {
                "decision": dec_tuple[0],
                "holdout": dec_tuple[1],
                "max_net_hex": hex_or_none(dec_tuple[2]),
                "margin_hex": hex_or_none(dec_tuple[3]),
                "reason": dec_tuple[4],
            },
        })

    out_file = OUTPUT_DIR / "prescreen_vectors.json"
    with open(out_file, "w") as f:
        json.dump(vectors, f, separators=(",", ":"))
    print(f"prescreen_vectors.json written: {len(vectors)} vectors, size: {out_file.stat().st_size / 1024 / 1024:.2f} MB")


def main():
    generate_leg_vectors()
    generate_two_leg_vectors()
    generate_prescreen_vectors()
    print("All vectors generated successfully.")


if __name__ == "__main__":
    main()
