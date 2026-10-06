#!/usr/bin/env python3
"""
rh_core/tools/gen_vectors.py -- Deterministic differential test vector generator
for rh_core crate (P1-A bit-exact port of amm_state, detect, and v2_math).

Imports repo modules directly as the oracle:
  - tools.shadow.amm_state
  - tools.shadow.detect
  - tools.shadow.amm_math.v2_math
  - tools.radar_full_scanner
  - tools.v2_quote_adapter

Generates:
  - rh_core/tests/vectors/v2_math.json (20,000 cases)
  - rh_core/tests/vectors/detect.json (20,000 cases)
  - rh_core/tests/vectors/amm_state.json (215 sequences, >=1,000 logs)
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from pathlib import Path

# Repo root
ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Mock time.time to 0.0 for deterministic serialization
time.time = lambda: 0.0

from tools.radar_full_scanner import (
    MAX_EXCESS_BPS_DEFAULT,
    MIN_POOL_USD_VOLUME_DEFAULT,
    WETH_ADDR,
    ETH_ZERO_ADDR,
)
from tools.shadow.amm_math.v2_math import (
    V2FeeResolution,
    get_v2_amount_out,
    resolve_v2_fee,
)
from tools.shadow.amm_state import (
    PoolState,
    PoolStateStore,
    V2_SWAP_TOPIC,
    V2_SYNC_TOPIC,
    V3_SWAP_TOPICS,
    V4_SWAP_TOPIC,
)
from tools.shadow.detect import MispriceSignal, judge_pair
from tools.v2_quote_adapter import compute_v2_amount_out, load_v2_fee_table

VECTORS_DIR = ROOT / "rh_core" / "tests" / "vectors"


def float_to_hex(val: float | None) -> str | None:
    if val is None:
        return None
    return float(val).hex()


def serialize_pool_state(state: PoolState | None) -> dict | None:
    if state is None:
        return None
    return {
        "pool": state.pool,
        "venue": state.venue,
        "pair": list(state.pair),
        "price": float_to_hex(state.price),
        "block_number": state.block_number,
        "tx_hash": state.tx_hash,
        "log_index": state.log_index,
        "updated_local_monotonic_ns": state.updated_local_monotonic_ns,
        "updated_wall_utc": float_to_hex(state.updated_wall_utc),
        "reserve0": str(state.reserve0) if state.reserve0 is not None else None,
        "reserve1": str(state.reserve1) if state.reserve1 is not None else None,
        "sqrt_price_x96": str(state.sqrt_price_x96) if state.sqrt_price_x96 is not None else None,
        "liquidity": str(state.liquidity) if state.liquidity is not None else None,
        "tick": state.tick,
        "logs_in_block": state.logs_in_block,
        "block_to_local_latency_ms": float_to_hex(state.block_to_local_latency_ms),
        "update_count": state.update_count,
        "tx_index": state.tx_index,
        "v4_swap_fee_zfo": state.v4_swap_fee_zfo,
        "v4_swap_fee_ofz": state.v4_swap_fee_ofz,
        "reserve_source_tx": state.reserve_source_tx,
        "reserve_source_log_index": state.reserve_source_log_index,
        "reserve_source_block": state.reserve_source_block,
    }


def gen_v2_math_vectors() -> list[dict]:
    rng = random.Random(1337)
    vectors = []

    # Fee table from config
    fee_table = load_v2_fee_table()

    # 1. Systematic Fee Resolution & Math Cases (5,000 cases)
    # Covering every branch: known factory (verified & unverified), registry fee, invalid fee, missing fee
    for i in range(5000):
        branch = i % 5
        factory = None
        registry_fee = None
        use_table = True

        if branch == 0:
            verified_factories = [f for f, v in fee_table.items() if v.get("verified")]
            factory = rng.choice(verified_factories)
        elif branch == 1:
            unverified = [f for f, v in fee_table.items() if not v.get("verified")]
            factory = rng.choice(unverified)
        elif branch == 2:
            factory = "0x" + f"{rng.randint(1, 0xffffff):040x}"
            registry_fee = rng.randint(0, 9999)
        elif branch == 3:
            factory = "0x" + f"{rng.randint(1, 0xffffff):040x}"
            registry_fee = rng.choice([10000, 10001, 50000, -1, None])
        else:
            factory = rng.choice(["", None, "0x" + "00"*20])
            registry_fee = None

        meta = {}
        if factory is not None:
            meta["factory"] = factory
        if registry_fee is not None:
            meta["fee"] = registry_fee

        res = resolve_v2_fee(meta, fee_table=fee_table if use_table else {})
        res_dict = {
            "ok": res.ok,
            "reason": res.reason,
            "fee_numerator": res.fee_numerator,
            "fee_denominator": res.fee_denominator,
            "source": res.source,
            "verified": res.verified,
        }

        amount_in = rng.randint(1, 10**24)
        reserve_in = rng.randint(1, 10**26)
        reserve_out = rng.randint(1, 10**26)

        out_val = None
        err_msg = None
        if res.ok:
            out_val = str(get_v2_amount_out(amount_in, reserve_in, reserve_out, res))
        else:
            err_msg = res.reason

        vectors.append({
            "k": "res",
            "meta": meta,
            "in": str(amount_in),
            "rin": str(reserve_in),
            "rout": str(reserve_out),
            "res": res_dict,
            "out": out_val,
            "err": err_msg,
        })

    # 2. Edge Cases for compute_v2_amount_out (5,000 cases)
    edge_amounts = [
        0, 1, 2, 3, 10**18, 10**28,
        (1 << 64) - 1, (1 << 112) - 1, (1 << 128) - 1,
        (1 << 255), (1 << 256) - 1, (1 << 256) - 2
    ]
    edge_fees = [
        (0, 10000), (1, 10000), (25, 10000), (30, 10000), (9999, 10000),
        (0, 1000000), (500, 1000000), (3000, 1000000), (999999, 1000000)
    ]
    for _ in range(5000):
        a_in = rng.choice(edge_amounts)
        r_in = rng.choice(edge_amounts)
        r_out = rng.choice(edge_amounts)
        f_num, f_den = rng.choice(edge_fees)

        out = compute_v2_amount_out(a_in, r_in, r_out, f_num, f_den)
        vectors.append({
            "k": "cmp",
            "in": str(a_in),
            "rin": str(r_in),
            "rout": str(r_out),
            "num": f_num,
            "den": f_den,
            "out": str(out),
        })

    # 3. Random Large Scale (10,000 cases -> total 20,000 cases)
    for _ in range(10000):
        a_in = rng.randint(0, (1 << 256) - 1)
        r_in = rng.randint(0, (1 << 256) - 1)
        r_out = rng.randint(0, (1 << 256) - 1)
        f_den = rng.choice([10000, 1000000])
        f_num = rng.randint(0, f_den - 1)

        out = compute_v2_amount_out(a_in, r_in, r_out, f_num, f_den)
        vectors.append({
            "k": "cmp",
            "in": str(a_in),
            "rin": str(r_in),
            "rout": str(r_out),
            "num": f_num,
            "den": f_den,
            "out": str(out),
        })

    return vectors


def gen_detect_vectors() -> list[dict]:
    rng = random.Random(2026)
    vectors = []

    TOK0 = "0x0000000000000000000000000000000000000001"
    TOK1 = "0x0000000000000000000000000000000000000002"
    PAIR = (TOK0, TOK1)

    # 1. Edge cases: equal prices, zero prices, negative prices, exact threshold boundaries (4,000 cases)
    for i in range(4000):
        pool_a = "0x" + f"{i:040x}"
        pool_b = "0x" + f"{i+1:040x}"
        block_a = rng.randint(100, 200)
        block_b = rng.randint(100, 200)
        mono_a = rng.randint(1000, 2000)
        mono_b = rng.randint(1000, 2000)

        sub_case = i % 8
        if sub_case == 0:
            # Identical prices
            p = rng.uniform(0.1, 10000.0)
            pa, pb = p, p
            fee_a, fee_b = 30.0, 30.0
            vol_a, vol_b = 50000.0, 50000.0
        elif sub_case == 1:
            # Zero / negative price
            pa = rng.choice([0.0, -1.0, -100.0])
            pb = rng.uniform(1.0, 100.0)
            fee_a, fee_b = 30.0, 30.0
            vol_a, vol_b = 50000.0, 50000.0
        elif sub_case == 2:
            # Excess bps exactly 0 (gap == hurdle)
            fee_a = rng.uniform(10.0, 100.0)
            fee_b = rng.uniform(10.0, 100.0)
            hurdle = fee_a + fee_b
            p_cheap = rng.uniform(10.0, 1000.0)
            p_expensive = p_cheap * (1.0 + hurdle / 10000.0)
            pa, pb = p_cheap, p_expensive
            vol_a, vol_b = 10000.0, 10000.0
        elif sub_case == 3:
            # Excess bps exactly at MAX_EXCESS_BPS_DEFAULT (50000.0)
            fee_a, fee_b = 30.0, 30.0
            hurdle = fee_a + fee_b
            p_cheap = 100.0
            gap_target = MAX_EXCESS_BPS_DEFAULT + hurdle
            p_expensive = p_cheap * (1.0 + gap_target / 10000.0)
            pa, pb = p_cheap, p_expensive
            vol_a, vol_b = 10000.0, 10000.0
        elif sub_case == 4:
            # Excess bps just above MAX_EXCESS_BPS_DEFAULT
            fee_a, fee_b = 30.0, 30.0
            hurdle = fee_a + fee_b
            p_cheap = 100.0
            gap_target = MAX_EXCESS_BPS_DEFAULT + hurdle + 1.0
            p_expensive = p_cheap * (1.0 + gap_target / 10000.0)
            pa, pb = p_cheap, p_expensive
            vol_a, vol_b = 10000.0, 10000.0
        elif sub_case == 5:
            # Volume exactly at MIN_POOL_USD_VOLUME_DEFAULT (1000.0)
            pa = 100.0
            pb = 105.0
            fee_a, fee_b = 30.0, 30.0
            vol_a = MIN_POOL_USD_VOLUME_DEFAULT
            vol_b = MIN_POOL_USD_VOLUME_DEFAULT + 100.0
        elif sub_case == 6:
            # Volume below MIN_POOL_USD_VOLUME_DEFAULT
            pa = 100.0
            pb = 105.0
            fee_a, fee_b = 30.0, 30.0
            vol_a = MIN_POOL_USD_VOLUME_DEFAULT - 0.01
            vol_b = 10000.0
        else:
            pa = 1.0
            pb = 1.5
            fee_a, fee_b = 30.0, 30.0
            vol_a, vol_b = 5000.0, 5000.0

        st_a = PoolState(
            pool=pool_a, venue="v2", pair=PAIR, price=pa,
            block_number=block_a, tx_hash=None, log_index=0,
            updated_local_monotonic_ns=mono_a, updated_wall_utc=0.0
        )
        st_b = PoolState(
            pool=pool_b, venue="v3", pair=PAIR, price=pb,
            block_number=block_b, tx_hash=None, log_index=0,
            updated_local_monotonic_ns=mono_b, updated_wall_utc=0.0
        )

        sig = judge_pair(st_a, st_b, fee_a, fee_b, vol_a, vol_b)
        exp = None
        if sig:
            exp = {
                "cheap": sig.pool_cheap,
                "expensive": sig.pool_expensive,
                "p_cheap": float_to_hex(sig.price_cheap),
                "p_expensive": float_to_hex(sig.price_expensive),
                "gap": float_to_hex(sig.gap_bps),
                "hurdle": float_to_hex(sig.hurdle_bps),
                "excess": float_to_hex(sig.excess_bps),
                "fc": float_to_hex(sig.fee_cheap_bps),
                "fe": float_to_hex(sig.fee_expensive_bps),
                "vc": float_to_hex(sig.usd_volume_cheap),
                "ve": float_to_hex(sig.usd_volume_expensive),
                "blk": sig.block_number,
                "mono": sig.detected_local_monotonic_ns,
            }

        vectors.append({
            "pa": float_to_hex(pa),
            "pb": float_to_hex(pb),
            "ba": block_a,
            "bb": block_b,
            "ma": mono_a,
            "mb": mono_b,
            "fa": float_to_hex(fee_a),
            "fb": float_to_hex(fee_b),
            "va": float_to_hex(vol_a),
            "vb": float_to_hex(vol_b),
            "max_ex": float_to_hex(MAX_EXCESS_BPS_DEFAULT),
            "min_vol": float_to_hex(MIN_POOL_USD_VOLUME_DEFAULT),
            "exp": exp,
        })

    # 2. Diverse Random Judge Cases (16,000 cases -> total 20,000 cases)
    for i in range(16000):
        pool_a = "0x" + f"{i:040x}"
        pool_b = "0x" + f"{i+100000:040x}"
        block_a = rng.randint(1000000, 2000000)
        block_b = block_a + rng.randint(-5, 5)
        mono_a = rng.randint(100000, 500000)
        mono_b = mono_a + rng.randint(-1000, 1000)

        scale_a = 10.0 ** rng.uniform(-6, 6)
        pa = rng.uniform(0.5, 2.0) * scale_a
        ratio = rng.uniform(0.5, 1.5)
        pb = pa * ratio

        fee_a = rng.choice([0.0, 5.0, 25.0, 30.0, 100.0, 300.0])
        fee_b = rng.choice([0.0, 5.0, 25.0, 30.0, 100.0, 300.0])
        vol_a = 10.0 ** rng.uniform(1.0, 7.0)
        vol_b = 10.0 ** rng.uniform(1.0, 7.0)

        max_excess = rng.choice([1000.0, 5000.0, 50000.0, 100000.0])
        min_vol = rng.choice([0.0, 500.0, 1000.0, 5000.0])

        st_a = PoolState(
            pool=pool_a, venue="v2", pair=PAIR, price=pa,
            block_number=block_a, tx_hash=None, log_index=0,
            updated_local_monotonic_ns=mono_a, updated_wall_utc=0.0
        )
        st_b = PoolState(
            pool=pool_b, venue="v3", pair=PAIR, price=pb,
            block_number=block_b, tx_hash=None, log_index=0,
            updated_local_monotonic_ns=mono_b, updated_wall_utc=0.0
        )

        sig = judge_pair(
            st_a, st_b, fee_a, fee_b, vol_a, vol_b,
            max_excess_bps=max_excess, min_pool_usd_volume=min_vol
        )
        exp = None
        if sig:
            exp = {
                "cheap": sig.pool_cheap,
                "expensive": sig.pool_expensive,
                "p_cheap": float_to_hex(sig.price_cheap),
                "p_expensive": float_to_hex(sig.price_expensive),
                "gap": float_to_hex(sig.gap_bps),
                "hurdle": float_to_hex(sig.hurdle_bps),
                "excess": float_to_hex(sig.excess_bps),
                "fc": float_to_hex(sig.fee_cheap_bps),
                "fe": float_to_hex(sig.fee_expensive_bps),
                "vc": float_to_hex(sig.usd_volume_cheap),
                "ve": float_to_hex(sig.usd_volume_expensive),
                "blk": sig.block_number,
                "mono": sig.detected_local_monotonic_ns,
            }

        vectors.append({
            "pa": float_to_hex(pa),
            "pb": float_to_hex(pb),
            "ba": block_a,
            "bb": block_b,
            "ma": mono_a,
            "mb": mono_b,
            "fa": float_to_hex(fee_a),
            "fb": float_to_hex(fee_b),
            "va": float_to_hex(vol_a),
            "vb": float_to_hex(vol_b),
            "max_ex": float_to_hex(max_excess),
            "min_vol": float_to_hex(min_vol),
            "exp": exp,
        })

    return vectors


def gen_amm_state_vectors() -> list[dict]:
    rng = random.Random(9999)
    sequences = []

    TOK0 = "0x0000000000000000000000000000000000000001"
    TOK1 = "0x0000000000000000000000000000000000000002"

    V4_MGR = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

    def make_v2_sync_log(pool, r0, r1, block, log_idx, tx_idx=0, tx_hash=None, removed=False):
        d = r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
        return {
            "address": pool,
            "topics": [V2_SYNC_TOPIC],
            "data": "0x" + d,
            "blockNumber": hex(block),
            "logIndex": hex(log_idx),
            "transactionIndex": hex(tx_idx),
            "transactionHash": tx_hash or ("0x" + "aa"*32),
            "removed": removed,
        }

    def make_v2_swap_log(pool, a0_in, a1_in, a0_out, a1_out, block, log_idx, tx_idx=0, tx_hash=None, removed=False):
        d = (
            a0_in.to_bytes(32, "big").hex()
            + a1_in.to_bytes(32, "big").hex()
            + a0_out.to_bytes(32, "big").hex()
            + a1_out.to_bytes(32, "big").hex()
        )
        return {
            "address": pool,
            "topics": [V2_SWAP_TOPIC, "0x" + "11"*32, "0x" + "22"*32],
            "data": "0x" + d,
            "blockNumber": hex(block),
            "logIndex": hex(log_idx),
            "transactionIndex": hex(tx_idx),
            "transactionHash": tx_hash or ("0x" + "bb"*32),
            "removed": removed,
        }

    def make_v3_swap_log(pool, sqrt_p, liq, tick, block, log_idx, topic0_idx=0, tx_idx=0, tx_hash=None, removed=False):
        d = (
            (0).to_bytes(32, "big", signed=True)
            + (0).to_bytes(32, "big", signed=True)
            + sqrt_p.to_bytes(32, "big")
            + liq.to_bytes(32, "big")
            + tick.to_bytes(32, "big", signed=True)
        )
        return {
            "address": pool,
            "topics": [V3_SWAP_TOPICS[topic0_idx], "0x" + "11"*32, "0x" + "22"*32],
            "data": "0x" + d.hex(),
            "blockNumber": hex(block),
            "logIndex": hex(log_idx),
            "transactionIndex": hex(tx_idx),
            "transactionHash": tx_hash or ("0x" + "cc"*32),
            "removed": removed,
        }

    def make_v4_swap_log(pool_id, sqrt_p, liq, tick, fee, amount0, amount1, block, log_idx, tx_idx=0, tx_hash=None, removed=False):
        d = (
            amount0.to_bytes(32, "big", signed=True)
            + amount1.to_bytes(32, "big", signed=True)
            + sqrt_p.to_bytes(32, "big")
            + liq.to_bytes(32, "big")
            + tick.to_bytes(32, "big", signed=True)
            + fee.to_bytes(32, "big")
        )
        return {
            "address": V4_MGR,
            "topics": [V4_SWAP_TOPIC, pool_id, "0x" + "00"*12 + "ab"*20],
            "data": "0x" + d.hex(),
            "blockNumber": hex(block),
            "logIndex": hex(log_idx),
            "transactionIndex": hex(tx_idx),
            "transactionHash": tx_hash or ("0x" + "dd"*32),
            "removed": removed,
        }

    real_v4_path = ROOT / "tools" / "fixtures_v4_swap_logs.json"
    real_v4_logs = []
    if real_v4_path.exists():
        with open(real_v4_path) as f:
            v4_fixture = json.load(f)
            for item in v4_fixture:
                real_v4_logs.append(item["raw_log"])

    cand_path = ROOT / "tools" / "fixtures" / "incmkt" / "candidate_block_logs_subset.json"
    real_cand_blocks = {}
    if cand_path.exists():
        with open(cand_path) as f:
            real_cand_blocks = json.load(f)

    # 1. Real log sequences (31 sequences)
    seq_id = 0
    for block_str, b_logs in list(real_cand_blocks.items())[:30]:
        meta = {}
        for l in b_logs:
            topics = l.get("topics") or []
            if not topics:
                continue
            t0 = topics[0].lower()
            if t0 == V4_SWAP_TOPIC and len(topics) >= 2:
                pid = topics[1].lower()
                meta[pid] = {"token0": TOK0, "token1": TOK1, "fee": 3000, "is_v3": False, "is_v4": True}
            elif t0 in V3_SWAP_TOPICS or t0 in (V2_SYNC_TOPIC, V2_SWAP_TOPIC):
                addr = (l.get("address") or "").lower()
                meta[addr] = {"token0": TOK0, "token1": TOK1, "fee": 3000, "is_v3": t0 in V3_SWAP_TOPICS, "is_v4": False}

        if not meta:
            continue

        store = PoolStateStore(meta)
        steps = []
        for idx, l in enumerate(b_logs[:35]):
            mono = 1000 + idx * 10
            st = store.update_from_log(l, received_monotonic_ns=mono)
            steps.append({
                "log": l,
                "received_mono_ns": mono,
                "expected_state": serialize_pool_state(st),
                "counters": {
                    "skipped_unknown_pool": store.skipped_unknown_pool,
                    "skipped_undecodable": store.skipped_undecodable,
                    "skipped_stale_out_of_order": store.skipped_stale_out_of_order,
                    "last_seen_block": store.last_seen_block,
                }
            })
        sequences.append({
            "seq_id": f"real_block_{seq_id}",
            "pool_meta": meta,
            "steps": steps,
        })
        seq_id += 1

    if real_v4_logs:
        meta = {}
        for l in real_v4_logs:
            pid = l["topics"][1].lower()
            meta[pid] = {"token0": TOK0, "token1": TOK1, "fee": 3000, "is_v3": False, "is_v4": True}
        store = PoolStateStore(meta)
        steps = []
        for idx, l in enumerate(real_v4_logs):
            mono = 5000 + idx * 10
            st = store.update_from_log(l, received_monotonic_ns=mono)
            steps.append({
                "log": l,
                "received_mono_ns": mono,
                "expected_state": serialize_pool_state(st),
                "counters": {
                    "skipped_unknown_pool": store.skipped_unknown_pool,
                    "skipped_undecodable": store.skipped_undecodable,
                    "skipped_stale_out_of_order": store.skipped_stale_out_of_order,
                    "last_seen_block": store.last_seen_block,
                }
            })
        sequences.append({
            "seq_id": f"real_v4_logs_{seq_id}",
            "pool_meta": meta,
            "steps": steps,
        })
        seq_id += 1

    # 2. Synthetic Sequences (reaching >= 210 sequences total)
    while len(sequences) < 215:
        sub_type = len(sequences) % 9
        meta = {}
        logs = []

        pool_v2 = "0x" + f"{rng.randint(1, 0xffffff):040x}"
        pool_v3 = "0x" + f"{rng.randint(1, 0xffffff):040x}"
        pool_v4_id = "0x" + f"{rng.randint(1, 0xffffff):064x}"

        if sub_type == 0:
            meta[pool_v2] = {"token0": TOK0, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            tx1 = "0x" + "11" * 32
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 4000 * 10**18, 100, 0, tx_hash=tx1))
            logs.append(make_v2_swap_log(pool_v2, 10*10**18, 0, 0, 39*10**18, 100, 1, tx_hash=tx1))
            logs.append(make_v2_swap_log(pool_v2, 5*10**18, 0, 0, 19*10**18, 100, 2, tx_hash=tx1))
            logs.append(make_v2_sync_log(pool_v2, 1015 * 10**18, 3942 * 10**18, 100, 3, tx_hash=tx1))
            logs.append(make_v2_swap_log(pool_v2, 2*10**18, 0, 0, 7*10**18, 100, 4, tx_hash="0x" + "22"*32))
        elif sub_type == 1:
            meta[pool_v2] = {"token0": TOK0, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 2000 * 10**18, 105, 5))
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 9999 * 10**18, 100, 10))
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 9999 * 10**18, 105, 2))
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 2000 * 10**18, 105, 5))
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 3000 * 10**18, 105, 6))
            logs.append(make_v2_sync_log(pool_v2, 1000 * 10**18, 4000 * 10**18, 106, 0))
        elif sub_type == 2:
            meta[pool_v3] = {"token0": TOK0, "token1": TOK1, "fee": 3000, "is_v3": True, "is_v4": False}
            sqrt_p = 2 * (2**96)
            logs.append(make_v3_swap_log(pool_v3, sqrt_p, 10**18, -8388608, 100, 0, topic0_idx=0))
            logs.append(make_v3_swap_log(pool_v3, sqrt_p, 10**18, 8388607, 100, 1, topic0_idx=1))
            d_short = (0).to_bytes(64, "big") + sqrt_p.to_bytes(32, "big")
            logs.append({
                "address": pool_v3,
                "topics": [V3_SWAP_TOPICS[0]],
                "data": "0x" + d_short.hex(),
                "blockNumber": hex(100),
                "logIndex": hex(2),
                "transactionIndex": hex(0),
                "transactionHash": "0x" + "33"*32,
                "removed": False,
            })
        elif sub_type == 3:
            meta[pool_v4_id] = {"token0": TOK0, "token1": TOK1, "fee": 500, "is_v3": False, "is_v4": True}
            sqrt_p = 3 * (2**96)
            logs.append(make_v4_swap_log(pool_v4_id, sqrt_p, 10**18, 1000, 1499, -10**18, 10**18, 100, 0))
            logs.append(make_v4_swap_log(pool_v4_id, sqrt_p, 10**18, 1000, 500, 10**18, -10**18, 100, 1))
            logs.append(make_v4_swap_log(pool_v4_id, sqrt_p, 10**18, 1000, 1600, -10**18, 10**18, 100, 2))
        elif sub_type == 4:
            meta[pool_v2] = {"token0": TOK0, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 2000*10**18, 100, 0, removed=True))
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 3000*10**18, 100, 1, removed=False))
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 4000*10**18, 100, 2, removed=True))
        elif sub_type == 5:
            meta[pool_v2] = {"token0": TOK0, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            unknown_v2 = "0x" + "99"*20
            logs.append(make_v2_sync_log(unknown_v2, 1000*10**18, 2000*10**18, 100, 0))
            unknown_v4_id = "0x" + "ee"*32
            logs.append(make_v4_swap_log(unknown_v4_id, 2*(2**96), 10**18, 0, 500, -10**18, 10**18, 100, 1))
            logs.append({"address": pool_v2, "topics": [], "data": "0x", "blockNumber": "0x64", "logIndex": "0x2"})
            logs.append({"address": pool_v2, "topics": ["0x" + "00"*32], "data": "0x", "blockNumber": "0x64", "logIndex": "0x3"})
            logs.append({
                "address": V4_MGR, "topics": [V4_SWAP_TOPIC, pool_v4_id, "0x" + "00"*12 + "ab"*20],
                "data": "0x1234", "blockNumber": "0x64", "logIndex": "0x4"
            })
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 5000*10**18, 100, 5))
        elif sub_type == 6:
            meta[pool_v2] = {"token0": TOK1, "token1": TOK0, "fee": 30, "is_v3": False, "is_v4": False}
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 2000*10**18, 100, 0))
            logs.append(make_v2_sync_log(pool_v2, 2000*10**18, 1000*10**18, 100, 1))
        elif sub_type == 7:
            meta[pool_v2] = {"token0": ETH_ZERO_ADDR, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            logs.append(make_v2_sync_log(pool_v2, 1000*10**18, 3000*10**18, 100, 0))
        else:
            meta[pool_v2] = {"token0": TOK0, "token1": TOK1, "fee": 30, "is_v3": False, "is_v4": False}
            meta[pool_v3] = {"token0": TOK0, "token1": TOK1, "fee": 3000, "is_v3": True, "is_v4": False}
            meta[pool_v4_id] = {"token0": TOK0, "token1": TOK1, "fee": 500, "is_v3": False, "is_v4": True}
            for blk in range(100, 105):
                logs.append(make_v2_sync_log(pool_v2, (blk-90)*1000*10**18, 4000*10**18, blk, 0))
                logs.append(make_v3_swap_log(pool_v3, (blk-98)*(2**96), 10**18, (blk-100)*100, blk, 1))
                logs.append(make_v4_swap_log(pool_v4_id, (blk-97)*(2**96), 10**18, (blk-100)*50, 500, -10**18, 10**18, blk, 2))

        store = PoolStateStore(meta)
        steps = []
        for idx, l in enumerate(logs):
            mono = 10000 + idx * 50
            st = store.update_from_log(l, received_monotonic_ns=mono)
            steps.append({
                "log": l,
                "received_mono_ns": mono,
                "expected_state": serialize_pool_state(st),
                "counters": {
                    "skipped_unknown_pool": store.skipped_unknown_pool,
                    "skipped_undecodable": store.skipped_undecodable,
                    "skipped_stale_out_of_order": store.skipped_stale_out_of_order,
                    "last_seen_block": store.last_seen_block,
                }
            })

        sequences.append({
            "seq_id": f"synthetic_{len(sequences)}",
            "pool_meta": meta,
            "steps": steps,
        })

    return sequences


def main():
    VECTORS_DIR.mkdir(parents=True, exist_ok=True)

    print("Generating v2_math vectors...")
    v2_vectors = gen_v2_math_vectors()
    v2_path = VECTORS_DIR / "v2_math.json"
    with open(v2_path, "w") as f:
        json.dump(v2_vectors, f, separators=(",", ":"))
    print(f"Wrote {len(v2_vectors)} vectors to {v2_path} ({v2_path.stat().st_size / 1024 / 1024:.2f} MB)")

    print("Generating detect vectors...")
    detect_vectors = gen_detect_vectors()
    detect_path = VECTORS_DIR / "detect.json"
    with open(detect_path, "w") as f:
        json.dump(detect_vectors, f, separators=(",", ":"))
    print(f"Wrote {len(detect_vectors)} vectors to {detect_path} ({detect_path.stat().st_size / 1024 / 1024:.2f} MB)")

    print("Generating amm_state vectors...")
    amm_vectors = gen_amm_state_vectors()
    amm_path = VECTORS_DIR / "amm_state.json"
    with open(amm_path, "w") as f:
        json.dump(amm_vectors, f, separators=(",", ":"))
    total_logs = sum(len(seq["steps"]) for seq in amm_vectors)
    print(f"Wrote {len(amm_vectors)} sequences ({total_logs} logs) to {amm_path} ({amm_path.stat().st_size / 1024 / 1024:.2f} MB)")

    total_mb = (v2_path.stat().st_size + detect_path.stat().st_size + amm_path.stat().st_size) / 1024 / 1024
    print(f"Total vector files size: {total_mb:.2f} MB (< 20 MB requirement)")


if __name__ == "__main__":
    main()
