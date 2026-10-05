#!/usr/bin/env python3
"""
rh_replay/tools/gen_window_vectors.py -- P1-E1 Differential Vector Generator
Imports PRISTINE a6ba740 code and generates:
  - >= 300 synthetic V3 pool window inits from canned RPC responses
  - >= 300 synthetic V4 pool window inits from canned RPC responses
  - >= 2,000 random liquidity events applied on top of windows
  - First 100 V3/V4 pool window inits from real tape f1.tape.jsonl.gz

Anti-fabrication rules:
  1. No hardcoded conclusion sentences.
  2. Numbers and diffs instead of adjectives.
  3. Explicit DEGENERATE detection if n is small or denominator is 0.
"""

from __future__ import annotations

import gzip
import io
import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ORACLE_DIR = "/tmp/a6ba740_oracle"
if not os.path.isdir(ORACLE_DIR):
    os.makedirs(ORACLE_DIR, exist_ok=True)
    ret = os.system(f"git archive a6ba740 tools config | tar -x -C {ORACLE_DIR}")
    if ret != 0:
        raise RuntimeError(f"Failed to extract a6ba740 archive into {ORACLE_DIR}")

if sys.path[0] != ORACLE_DIR:
    sys.path.insert(0, ORACLE_DIR)

ROOT = Path(__file__).resolve().parent.parent.parent
hotpath_src = ROOT / "tools" / "hotpath_oracle"
hotpath_dst = Path(ORACLE_DIR) / "tools" / "hotpath_oracle"
if hotpath_src.exists() and not hotpath_dst.exists():
    hotpath_dst.symlink_to(hotpath_src)

from Crypto.Hash import keccak

import tools.shadow.local_state as ls
from tools.hotpath_oracle.oracle_dump import OracleStubClient, TapeReplayer
from tools.shadow.local_state import (
    MULTICALL3_ADDRESS,
    LocalStateStore,
    LocalTickWindow,
    canonical_pool_key,
    decode_aggregate3,
    decode_bytes32_array,
    encode_aggregate3,
    encode_extsload_array,
)

# Deterministic clock
FIXED_TIME = 10_000_000_000_000
time.monotonic_ns = lambda: FIXED_TIME
ls.time.monotonic_ns = lambda: FIXED_TIME

SEED = 421337
random.seed(SEED)

V4_POOL_MANAGER_ADDR = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
REAL_TAPE_PATH = Path(
    "/private/tmp/claude-501/-Volumes-My-Passport-Local-Migrations-mev-bot-work-20261004-mev-bot--claude-worktrees-nitro-node-deploy-plan-8d1928/ab44fd4d-077c-4217-a3be-e324e5a2f8b3/scratchpad/realdata/f1.tape.jsonl.gz"
)
REAL_REG_PATH = Path(
    "/private/tmp/claude-501/-Volumes-My-Passport-Local-Migrations-mev-bot-work-20261004-mev-bot--claude-worktrees-nitro-node-deploy-plan-8d1928/ab44fd4d-077c-4217-a3be-e324e5a2f8b3/scratchpad/realdata/pool_registry_v4keys.20261003r.json"
)

OUTPUT_FILE = Path(__file__).resolve().parent.parent / "tests" / "vectors" / "window_vectors.json"
FIXTURE_TAPE_FILE = (
    Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "real_100_inits.tape.jsonl.gz"
)


def _keccak256(b: bytes) -> bytes:
    h = keccak.new(digest_bits=256)
    h.update(b)
    return h.digest()


def encode_aggregate3_result(results: List[Tuple[bool, bytes]]) -> str:
    n = len(results)
    elems = []
    for success, rd in results:
        b_succ = (1 if success else 0).to_bytes(32, "big")
        b_off = (0x40).to_bytes(32, "big")
        b_len = len(rd).to_bytes(32, "big")
        rem = (-len(rd)) % 32
        b_rd = rd + b"\x00" * rem
        elems.append(b_succ + b_off + b_len + b_rd)
    offsets = []
    cur = 32 * n
    for e in elems:
        offsets.append(cur)
        cur += len(e)
    arr = (
        n.to_bytes(32, "big")
        + b"".join(o.to_bytes(32, "big") for o in offsets)
        + b"".join(elems)
    )
    return "0x" + ((0x20).to_bytes(32, "big") + arr).hex()


def encode_bytes32_array_result(words: List[bytes]) -> str:
    n = len(words)
    arr = (0x20).to_bytes(32, "big") + n.to_bytes(32, "big") + b"".join(words)
    return "0x" + arr.hex()


def window_to_dict(w: LocalTickWindow) -> Dict[str, Any]:
    ticks_list = [[t, str(w.ticks[t])] for t in sorted(w.ticks.keys())]
    return {
        "ticks": ticks_list,
        "min_observed_tick": w.min_observed_tick,
        "max_observed_tick": w.max_observed_tick,
        "tick_spacing": w.tick_spacing,
        "fee_pips": w.fee_pips,
        "initialized": w.initialized,
        "last_refresh_block": w.last_refresh_block,
        "init_reason": w.init_reason,
        "sqrt_price_x96": str(w.sqrt_price_x96) if w.sqrt_price_x96 is not None else None,
        "tick": w.tick,
        "liquidity": str(w.liquidity) if w.liquidity is not None else None,
        "bootstrap_calls": w.bootstrap_calls,
        "pinned_block": w.pinned_block,
        "applied_event_max_block": w.applied_event_max_block,
        "v4_protocol_fee": w.v4_protocol_fee,
        "v4_lp_fee": w.v4_lp_fee,
        "onchain_fee_pips": w.onchain_fee_pips,
        "revision": w.revision,
    }


class CannedMockClient:
    """Mock RPC client that records requests and returns canned responses."""

    def __init__(self, response_map: Dict[Tuple[str, str], str]):
        self.response_map = response_map
        self.calls: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        canonical = json.dumps(params, sort_keys=True, separators=(",", ":"))
        self.calls.append({"method": method, "params": params})
        key = (method, canonical)
        if key in self.response_map:
            return {"ok": True, "result": self.response_map[key]}
        raise KeyError(f"Unexpected canned RPC call: {method} {canonical}")


def generate_synthetic_v3(n_pools: int = 300) -> Tuple[List[Dict[str, Any]], List[Tuple[str, LocalTickWindow, int, int]]]:
    vectors = []
    active_windows = []

    spacings = [1, 10, 60, 200, 50, 100, 250]
    fees = [100, 500, 3000, 10000, 2500, 4200]

    for p_idx in range(n_pools):
        pool_addr = f"0x{random.randint(1, 2**160 - 1):040x}"
        ts = random.choice(spacings)
        fee_pips = random.choice(fees)
        current_block = 100_000 + p_idx * 10
        block_ref = hex(current_block)

        # Generate realistic tick and sqrt_price
        curr_tick = random.randint(-200_000, 200_000)
        curr_tick = (curr_tick // ts) * ts
        sqrt_price = random.randint(10**20, 10**32)
        liquidity = random.randint(0, 10**24)

        read_ts_onchain = (p_idx % 2 == 0)
        onchain_fee_val = random.choice([fee_pips, fee_pips + 50, None])

        # Step 1 response
        step1_calls = []
        if read_ts_onchain:
            step1_calls.append((True, ts.to_bytes(32, "big")))
        s0_bytes = sqrt_price.to_bytes(32, "big") + (curr_tick & ((1 << 256) - 1)).to_bytes(32, "big")
        step1_calls.append((True, s0_bytes))
        step1_calls.append((True, liquidity.to_bytes(32, "big")))
        if onchain_fee_val is not None:
            step1_calls.append((True, onchain_fee_val.to_bytes(32, "big")))
        else:
            step1_calls.append((False, b""))

        res1_hex = encode_aggregate3_result(step1_calls)

        # Tick bitmap layout
        tick_index = curr_tick // ts if ts else curr_tick
        center_word = tick_index >> 8
        half_width = 16
        words = list(range(center_word - half_width, center_word + half_width + 1))

        # Random initialized ticks
        n_ticks = random.randint(0, 15)
        ticks_data = {}
        words_bitmap = {w: 0 for w in words}

        for _ in range(n_ticks):
            w = random.choice(words)
            bit = random.randint(0, 255)
            words_bitmap[w] |= (1 << bit)
            raw_t = (w * 256 + bit) * ts
            liq_net = random.randint(-10**20, 10**20)
            liq_gross = random.randint(abs(liq_net), abs(liq_net) + 10**21)
            ticks_data[raw_t] = (liq_gross, liq_net)

        # Step 2 response (bitmap)
        step2_calls = []
        for w in words:
            step2_calls.append((True, words_bitmap[w].to_bytes(32, "big")))
        res2_hex = encode_aggregate3_result(step2_calls)

        # Step 3 response (ticks)
        initialized_raw_ticks = []
        for w in words:
            bm = words_bitmap[w]
            for bit in range(256):
                if (bm >> bit) & 1:
                    initialized_raw_ticks.append((w * 256 + bit) * ts)

        res3_hex = None
        if initialized_raw_ticks:
            step3_calls = []
            for rt in initialized_raw_ticks:
                lg, ln = ticks_data.get(rt, (10**18, 0))
                ln_bytes = (ln & ((1 << 256) - 1)).to_bytes(32, "big")
                step3_calls.append((True, lg.to_bytes(32, "big") + ln_bytes))
            res3_hex = encode_aggregate3_result(step3_calls)

        # Map calldata to response
        calls1 = []
        if read_ts_onchain:
            calls1.append((pool_addr, bytes.fromhex(ls.SEL_TICK_SPACING[2:])))
        calls1.append((pool_addr, bytes.fromhex(ls.SEL_SLOT0[2:])))
        calls1.append((pool_addr, bytes.fromhex(ls.SEL_LIQUIDITY[2:])))
        calls1.append((pool_addr, bytes.fromhex(ls.SEL_FEE[2:])))
        req1_cd = encode_aggregate3(calls1)

        calls2 = [
            (pool_addr, bytes.fromhex(ls.SEL_TICK_BITMAP[2:]) + (w & ((1 << 256) - 1)).to_bytes(32, "big"))
            for w in words
        ]
        req2_cd = encode_aggregate3(calls2)

        resp_map = {
            ("eth_call", json.dumps([{"data": req1_cd, "to": MULTICALL3_ADDRESS}, block_ref], sort_keys=True, separators=(",", ":"))): res1_hex,
            ("eth_call", json.dumps([{"data": req2_cd, "to": MULTICALL3_ADDRESS}, block_ref], sort_keys=True, separators=(",", ":"))): res2_hex,
        }

        if res3_hex is not None:
            calls3 = [
                (pool_addr, bytes.fromhex(ls.SEL_TICKS[2:]) + (rt & ((1 << 256) - 1)).to_bytes(32, "big"))
                for rt in initialized_raw_ticks
            ]
            req3_cd = encode_aggregate3(calls3)
            resp_map[("eth_call", json.dumps([{"data": req3_cd, "to": MULTICALL3_ADDRESS}, block_ref], sort_keys=True, separators=(",", ":")))] = res3_hex

        # Run pristine oracle store
        client = CannedMockClient(resp_map)
        store = LocalStateStore(bootstrap_mode="batch", half_width_words=half_width, read_v3_fee=True)
        win = store.init_v3_window(
            client,
            pool_addr,
            None if read_ts_onchain else ts,
            fee_pips,
            block_ref=block_ref,
            current_block=current_block,
            read_fee=True,
        )

        assert win.initialized, f"V3 pool {p_idx} failed init: {win.init_reason}"

        recorded_reqs = client.calls
        recorded_resps = [
            resp_map[("eth_call", json.dumps(c["params"], sort_keys=True, separators=(",", ":")))]
            for c in recorded_reqs
        ]

        vectors.append({
            "kind": "v3_init",
            "pool_addr": pool_addr,
            "tick_spacing": None if read_ts_onchain else ts,
            "fee_pips": fee_pips,
            "block_ref": block_ref,
            "current_block": current_block,
            "read_fee": True,
            "requests": recorded_reqs,
            "responses": recorded_resps,
            "expected_window": window_to_dict(win),
        })

        active_windows.append((pool_addr, win, curr_tick, current_block))

    return vectors, active_windows


def generate_synthetic_v4(n_pools: int = 300) -> Tuple[List[Dict[str, Any]], List[Tuple[str, LocalTickWindow, int, int]]]:
    vectors = []
    active_windows = []

    spacings = [1, 10, 60, 200, 50, 100, 250]
    fees = [100, 500, 3000, 10000, 2500, 4200]

    for p_idx in range(n_pools):
        pool_id_bytes = bytes([random.randint(0, 255) for _ in range(32)])
        pool_id_hex = "0x" + pool_id_bytes.hex()
        ts = random.choice(spacings)
        fee_pips = random.choice(fees)
        current_block = 200_000 + p_idx * 10
        block_ref = hex(current_block)

        curr_tick = random.randint(-200_000, 200_000)
        curr_tick = (curr_tick // ts) * ts
        sqrt_price = random.randint(10**20, 10**32)
        liquidity = random.randint(0, 10**24)
        proto_fee = random.randint(0, 1000)
        lp_fee = fee_pips

        # Pack slot0
        val0 = (
            (sqrt_price & ((1 << 160) - 1))
            | ((curr_tick & ((1 << 24) - 1)) << 160)
            | ((proto_fee & ((1 << 24) - 1)) << 184)
            | ((lp_fee & ((1 << 24) - 1)) << 208)
        )
        s0_word = val0.to_bytes(32, "big")
        liq_word = liquidity.to_bytes(32, "big")

        state_slot = _keccak256(pool_id_bytes + (6).to_bytes(32, "big"))
        state_slot_int = int.from_bytes(state_slot, "big")
        liquidity_slot = (state_slot_int + 3).to_bytes(32, "big")
        ticks_base_slot = (state_slot_int + 4).to_bytes(32, "big")
        bitmap_base_slot = (state_slot_int + 5).to_bytes(32, "big")

        res1_hex = encode_bytes32_array_result([s0_word, liq_word])

        # Tick bitmap layout
        tick_index = curr_tick // ts if ts else curr_tick
        center_word = tick_index >> 8
        half_width = 16
        words = list(range(center_word - half_width, center_word + half_width + 1))

        n_ticks = random.randint(0, 15)
        ticks_data = {}
        words_bitmap = {w: 0 for w in words}

        for _ in range(n_ticks):
            w = random.choice(words)
            bit = random.randint(0, 255)
            words_bitmap[w] |= (1 << bit)
            raw_t = (w * 256 + bit) * ts
            liq_net = random.randint(-10**20, 10**20)
            liq_gross = random.randint(abs(liq_net), abs(liq_net) + 10**21)
            ticks_data[raw_t] = (liq_gross, liq_net)

        step2_slots = []
        step2_words = []
        for w in words:
            slot_key = (w & ((1 << 256) - 1)).to_bytes(32, "big")
            slot = _keccak256(slot_key + bitmap_base_slot)
            step2_slots.append(slot)
            step2_words.append(words_bitmap[w].to_bytes(32, "big"))
        res2_hex = encode_bytes32_array_result(step2_words)

        initialized_raw_ticks = []
        for w in words:
            bm = words_bitmap[w]
            for bit in range(256):
                if (bm >> bit) & 1:
                    initialized_raw_ticks.append((w * 256 + bit) * ts)

        res3_hex = None
        step3_slots = []
        if initialized_raw_ticks:
            step3_words = []
            for rt in initialized_raw_ticks:
                slot_key = (rt & ((1 << 256) - 1)).to_bytes(32, "big")
                slot = _keccak256(slot_key + ticks_base_slot)
                step3_slots.append(slot)
                lg, ln = ticks_data.get(rt, (10**18, 0))
                word_val = (lg & ((1 << 128) - 1)) | ((ln & ((1 << 128) - 1)) << 128)
                step3_words.append(word_val.to_bytes(32, "big"))
            res3_hex = encode_bytes32_array_result(step3_words)

        req1_cd = encode_extsload_array([state_slot, liquidity_slot])
        req2_cd = encode_extsload_array(step2_slots)

        resp_map = {
            ("eth_call", json.dumps([{"data": req1_cd, "to": V4_POOL_MANAGER_ADDR}, block_ref], sort_keys=True, separators=(",", ":"))): res1_hex,
            ("eth_call", json.dumps([{"data": req2_cd, "to": V4_POOL_MANAGER_ADDR}, block_ref], sort_keys=True, separators=(",", ":"))): res2_hex,
        }

        if res3_hex is not None:
            req3_cd = encode_extsload_array(step3_slots)
            resp_map[("eth_call", json.dumps([{"data": req3_cd, "to": V4_POOL_MANAGER_ADDR}, block_ref], sort_keys=True, separators=(",", ":")))] = res3_hex

        client = CannedMockClient(resp_map)
        store = LocalStateStore(bootstrap_mode="batch", half_width_words=half_width)
        win = store.init_v4_window(
            client,
            pool_id_hex,
            V4_POOL_MANAGER_ADDR,
            ts,
            fee_pips,
            block_ref=block_ref,
            current_block=current_block,
        )

        assert win.initialized, f"V4 pool {p_idx} failed init: {win.init_reason}"

        recorded_reqs = client.calls
        recorded_resps = [
            resp_map[("eth_call", json.dumps(c["params"], sort_keys=True, separators=(",", ":")))]
            for c in recorded_reqs
        ]

        vectors.append({
            "kind": "v4_init",
            "pool_id": pool_id_hex,
            "pool_manager_addr": V4_POOL_MANAGER_ADDR,
            "tick_spacing": ts,
            "fee_pips": fee_pips,
            "block_ref": block_ref,
            "current_block": current_block,
            "requests": recorded_reqs,
            "responses": recorded_resps,
            "expected_window": window_to_dict(win),
        })

        active_windows.append((pool_id_hex, win, curr_tick, current_block))

    return vectors, active_windows


def generate_liquidity_events(
    v3_windows: List[Tuple[str, LocalTickWindow, int, int]],
    v4_windows: List[Tuple[str, LocalTickWindow, int, int]],
    n_events: int = 2000,
) -> List[Dict[str, Any]]:
    vectors = []
    store = LocalStateStore()

    # Pre-populate store with windows
    for p_addr, win, _, _ in v3_windows:
        store.windows[canonical_pool_key(p_addr)] = win
    for p_id, win, _, _ in v4_windows:
        store.windows[canonical_pool_key(p_id)] = win

    event_kinds = ["v3_mint", "v3_burn", "v4_modify"]

    for ev_idx in range(n_events):
        ekind = random.choice(event_kinds)
        if ekind in ("v3_mint", "v3_burn"):
            pool_key, win, curr_t, base_blk = random.choice(v3_windows)
            ts = win.tick_spacing
        else:
            pool_key, win, curr_t, base_blk = random.choice(v4_windows)
            ts = win.tick_spacing

        # Randomize tick_lower and tick_upper
        t_low = (random.randint(-150_000, 150_000) // ts) * ts
        t_high = t_low + random.randint(1, 50) * ts

        amt = random.randint(10**12, 10**22)
        # Event block: test stale (<= base_blk) vs fresh (> base_blk)
        if ev_idx % 20 == 0:
            ev_block = base_blk - random.randint(0, 5)
        else:
            ev_block = base_blk + random.randint(1, 20)
        log_index = ev_idx

        expected_applied = False
        raw_log = {}

        if ekind == "v3_mint":
            topics = [
                ls.V3_MINT_TOPIC,
                f"0x{random.randint(1, 2**160-1):064x}",
                f"0x{(t_low & ((1 << 256) - 1)):064x}",
                f"0x{(t_high & ((1 << 256) - 1)):064x}",
            ]
            sender_word = f"{random.randint(1, 2**160-1):064x}"
            amt_word = f"{amt:064x}"
            other_word = f"{0:064x}"
            data_hex = "0x" + sender_word + amt_word + other_word
            raw_log = {
                "address": pool_key,
                "topics": topics,
                "data": data_hex,
                "blockNumber": hex(ev_block),
                "logIndex": hex(log_index),
            }
            dec = LocalStateStore.decode_v3_mint_or_burn_log(raw_log)
            assert dec is not None and dec["kind"] == "v3_mint"
            expected_applied = store.apply_v3_mint(
                pool_key,
                dec["tick_lower"],
                dec["tick_upper"],
                dec["amount"],
                block_number=ev_block,
                current_tick=curr_t,
                log_index=log_index,
            )
        elif ekind == "v3_burn":
            topics = [
                ls.V3_BURN_TOPIC,
                f"0x{random.randint(1, 2**160-1):064x}",
                f"0x{(t_low & ((1 << 256) - 1)):064x}",
                f"0x{(t_high & ((1 << 256) - 1)):064x}",
            ]
            amt_word = f"{amt:064x}"
            other_word = f"{0:064x}"
            data_hex = "0x" + amt_word + other_word
            raw_log = {
                "address": pool_key,
                "topics": topics,
                "data": data_hex,
                "blockNumber": hex(ev_block),
                "logIndex": hex(log_index),
            }
            dec = LocalStateStore.decode_v3_mint_or_burn_log(raw_log)
            assert dec is not None and dec["kind"] == "v3_burn"
            expected_applied = store.apply_v3_burn(
                pool_key,
                dec["tick_lower"],
                dec["tick_upper"],
                dec["amount"],
                block_number=ev_block,
                current_tick=curr_t,
                log_index=log_index,
            )
        else:  # v4_modify
            delta = amt if random.random() > 0.3 else -amt
            delta_u256 = delta & ((1 << 256) - 1)
            topics = [
                ls.V4_MODIFY_LIQUIDITY_TOPIC,
                pool_key.lower().rjust(66, "0") if pool_key.startswith("0x") else "0x" + pool_key.rjust(64, "0"),
            ]
            w0 = f"{(t_low & ((1 << 256) - 1)):064x}"
            w1 = f"{(t_high & ((1 << 256) - 1)):064x}"
            w2 = f"{delta_u256:064x}"
            data_hex = "0x" + w0 + w1 + w2
            raw_log = {
                "address": V4_POOL_MANAGER_ADDR,
                "topics": topics,
                "data": data_hex,
                "blockNumber": hex(ev_block),
                "logIndex": hex(log_index),
            }
            dec = LocalStateStore.decode_v4_modify_liquidity_log(raw_log)
            assert dec is not None
            expected_applied = store.apply_v4_modify_liquidity(
                pool_key,
                dec["tick_lower"],
                dec["tick_upper"],
                dec["liquidity_delta"],
                block_number=ev_block,
                current_tick=curr_t,
                log_index=log_index,
            )

        updated_win = store.windows[canonical_pool_key(pool_key)]

        vectors.append({
            "kind": "liquidity_event",
            "event_type": ekind,
            "pool_key": pool_key,
            "raw_log": raw_log,
            "current_tick": curr_t,
            "expected_applied": expected_applied,
            "expected_window": window_to_dict(updated_win),
        })

    return vectors


def generate_real_tape_cases(n_cases: int = 100) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not REAL_TAPE_PATH.exists():
        raise FileNotFoundError(f"Real tape file not found: {REAL_TAPE_PATH}")
    if not REAL_REG_PATH.exists():
        raise FileNotFoundError(f"Real registry file not found: {REAL_REG_PATH}")

    with open(REAL_REG_PATH, "r") as f:
        reg = json.load(f)["pools"]

    v4_by_slot = {}
    for p in reg.values():
        if p.get("is_v4"):
            pid = p.get("pool", "").lower().replace("0x", "")
            if len(pid) == 64:
                slot = _keccak256(bytes.fromhex(pid) + (6).to_bytes(32, "big")).hex()
                v4_by_slot[slot] = p

    # Find the first 100 inits in tape
    inits_info = []
    with gzip.open(REAL_TAPE_PATH, "rt") as f:
        for i, line in enumerate(f):
            data = json.loads(line)
            to = data["params"][0]["to"].lower()
            cd = data["params"][0]["data"]
            blk_ref = data["params"][1]
            if "8366a39c" in to and cd.startswith("0xdbd035ff") and len(cd) == 266:
                d_bytes = bytes.fromhex(cd[10:])
                off = int.from_bytes(d_bytes[0:32], "big")
                slot0 = d_bytes[off + 32 : off + 64].hex()
                p_meta = v4_by_slot.get(slot0)
                if p_meta:
                    inits_info.append(("v4", p_meta["pool"], int(p_meta["tickSpacing"]), int(p_meta.get("fee", 0)), blk_ref))
            elif "ca11bde" in to and "3850c7bd" in cd:
                d_bytes = bytes.fromhex(cd[10:])
                off = int.from_bytes(d_bytes[0:32], "big")
                base = off + 32
                tup_off = base + int.from_bytes(d_bytes[base : base + 32], "big")
                target = "0x" + d_bytes[tup_off + 12 : tup_off + 32].hex()
                p_meta = reg.get(target.lower())
                if p_meta and p_meta.get("is_v3"):
                    inits_info.append(("v3", target.lower(), None, int(p_meta.get("fee", 0)), blk_ref))
            if len(inits_info) >= n_cases:
                break

    # Replay using pristine TapeReplayer on REAL_TAPE_PATH and capture consumed entries
    tape_replayer = TapeReplayer(REAL_TAPE_PATH)
    used_tape_entries = []
    orig_get_response = tape_replayer.get_response

    def recording_get_response(method, params):
        entry = orig_get_response(method, params)
        used_tape_entries.append(entry)
        return entry

    tape_replayer.get_response = recording_get_response
    client = OracleStubClient(tape_reader=tape_replayer)
    store = LocalStateStore(bootstrap_mode="batch", half_width_words=16, read_v3_fee=True)

    vectors = []
    for p_type, pool_key, tick_spacing, fee_pips, blk_ref in inits_info[:n_cases]:
        blk_num = int(blk_ref, 16)
        calls_before = len(client.calls)

        if p_type == "v4":
            win = store.init_v4_window(
                client,
                pool_key,
                V4_POOL_MANAGER_ADDR,
                tick_spacing,
                fee_pips,
                block_ref=blk_ref,
                current_block=blk_num,
            )
        else:
            win = store.init_v3_window(
                client,
                pool_key,
                tick_spacing,
                fee_pips,
                block_ref=blk_ref,
                current_block=blk_num,
                read_fee=True,
                fee_required=False,
            )

        issued_calls = client.calls[calls_before:]
        reqs = [{"method": m, "params": p} for m, p in issued_calls]

        vectors.append({
            "kind": "real_tape",
            "pool_type": p_type,
            "pool_key": pool_key,
            "tick_spacing": tick_spacing,
            "fee_pips": fee_pips,
            "block_ref": blk_ref,
            "current_block": blk_num,
            "requests": reqs,
            "expected_window": window_to_dict(win),
        })

    # Write fixture tape file (compact, compressed) containing exactly the consumed tape entries
    FIXTURE_TAPE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FIXTURE_TAPE_FILE, "wb") as f_bin:
        with gzip.GzipFile(filename="", mode="wb", fileobj=f_bin, mtime=0.0) as gz_out:
            with io.TextIOWrapper(gz_out, encoding="utf-8") as f_out:
                for entry in used_tape_entries:
                    f_out.write(json.dumps(entry, sort_keys=True) + "\n")
    print(f"  Saved {len(used_tape_entries)} entries to {FIXTURE_TAPE_FILE.name}")

    # Offline verification
    offline_replayer = TapeReplayer(FIXTURE_TAPE_FILE)
    assert offline_replayer.total_entries == len(used_tape_entries), f"Mismatch in written tape count: {offline_replayer.total_entries} != {len(used_tape_entries)}"

    return vectors, inits_info


def main():
    t0 = time.time()
    print("Generating P1-E1 differential test vectors...")

    # 1. Synthetic V3
    print("1/4 Generating synthetic V3 pools (>= 300)...")
    v3_vecs, v3_windows = generate_synthetic_v3(300)
    print(f"  V3 pools generated: {len(v3_vecs)}")

    # 2. Synthetic V4
    print("2/4 Generating synthetic V4 pools (>= 300)...")
    v4_vecs, v4_windows = generate_synthetic_v4(300)
    print(f"  V4 pools generated: {len(v4_vecs)}")

    # 3. Liquidity events
    print("3/4 Generating random liquidity events (>= 2000)...")
    event_vecs = generate_liquidity_events(v3_windows, v4_windows, 2000)
    print(f"  Liquidity events generated: {len(event_vecs)}")

    # 4. Real tape inits
    print("4/4 Generating real tape cases (first 100 inits)...")
    real_vecs, real_inits = generate_real_tape_cases(100)
    print(f"  Real tape inits generated: {len(real_vecs)}")

    all_vectors = v3_vecs + v4_vecs + event_vecs + real_vecs
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(all_vectors, f, indent=2, sort_keys=True)

    elapsed = time.time() - t0
    fsize_mb = OUTPUT_FILE.stat().st_size / (1024 * 1024)

    # Verification / Anti-fabrication output
    v3_n = len(v3_vecs)
    v4_n = len(v4_vecs)
    ev_n = len(event_vecs)
    real_n = len(real_vecs)
    total_n = len(all_vectors)

    degenerate_v3 = v3_n < 300
    degenerate_v4 = v4_n < 300
    degenerate_ev = ev_n < 2000
    degenerate_real = real_n < 100

    print(f"\nVector generation completed in {elapsed:.2f}s, size: {fsize_mb:.2f} MB")
    print(f"V3 inits: {v3_n}/300 (degenerate={degenerate_v3})")
    print(f"V4 inits: {v4_n}/300 (degenerate={degenerate_v4})")
    print(f"Events: {ev_n}/2000 (degenerate={degenerate_ev})")
    print(f"Real tape inits: {real_n}/100 (degenerate={degenerate_real})")
    print(f"Total vector count: {total_n}")


if __name__ == "__main__":
    main()
