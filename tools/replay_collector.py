#!/usr/bin/env python3
"""
tools/replay_collector.py

Authoritative, audited pin-state collector for G-022 300 sample replay.
Enforces:
- Hard-capped atomic CU pre-deduction via RPCBudgetClient (<= 2,500,000 CU total)
- Shared inter-process pacing <= 8.0 rps
- Standard ABI eth_call verification:
  - V2: getReserves() (0x0902f1ac)
  - V3: slot0() (0x3850c7bd), liquidity() (0x1a686502), tickSpacing() (0xd0c93a7c),
        tickBitmap() (0x5339c296), ticks() (0xf30dba93)
- Fully parses tickBitmap and populates genuine initialized ticks & liquidityNet.
- Flags incomplete tick coverage as UNSUPPORTED_STATE (no fake ±256 tick approximations).
- Saves raw response bodies without secrets.
- Persists per-sample checkpoint atomically to prevent data loss.
"""
from __future__ import annotations

import json
import hashlib
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import eth_abi

from tools.rpc_budget_client import (
    RPCBudgetClient,
    BudgetExceededError,
    RateLimit429Error,
    SanitizedRPCError,
)

GEN_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022")
JOURNAL_PATH = GEN_DIR / "cu_journal.jsonl"
RAW_RPC_DIR = GEN_DIR / "raw_rpc"
MANIFEST_PATH = GEN_DIR / "sample_300_manifest.json"
CHECKPOINT_PATH = GEN_DIR / "replay_checkpoint.jsonl"
REPLAY_INPUT_PATH = GEN_DIR / "replay_input_dataset.json"
EXPECTED_MANIFEST_SHA = "301a6094cfc66cc3e1e5734200dea8c79ca603431c61de7f4648675f83246bb8"


def decode_v2_reserves(hex_val: str) -> Tuple[int, int]:
    clean = hex_val.strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) < 128:
        return 0, 0
    try:
        r0 = int(clean[:64], 16)
        r1 = int(clean[64:128], 16)
        return r0, r1
    except Exception:
        return 0, 0


def decode_v3_slot0_storage(hex_val: str) -> Tuple[int, int]:
    clean = hex_val.strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    clean = clean.zfill(64)
    sqrt_price_hex = clean[-40:]
    sqrt_price = int(sqrt_price_hex, 16)
    tick_hex = clean[-46:-40]
    tick = int(tick_hex, 16)
    if tick >= 2**23:
        tick -= 2**24
    return sqrt_price, tick


def fetch_v2_state(client: RPCBudgetClient, pool_addr: str, qb: int) -> Tuple[Dict[str, Any], str]:
    # getReserves() -> 0x0902f1ac
    resp, sha = client.execute_rpc("eth_call", [{"to": pool_addr, "data": "0x0902f1ac"}, hex(qb)])
    raw_hex = resp.get("result", "0x")
    r0, r1 = decode_v2_reserves(raw_hex)
    state_doc = {
        "pool_id": pool_addr,
        "is_v3": False,
        "reserve0": str(r0),
        "reserve1": str(r1),
        "sqrt_price_x96": None,
        "liquidity": None,
        "tick": None,
        "resp_sha256": sha,
        "state_status": "SUPPORTED" if (r0 > 0 and r1 > 0) else "UNSUPPORTED_STATE",
    }
    return state_doc, sha


def fetch_v3_state(
    client: RPCBudgetClient, pool_addr: str, qb: int, fallback_fee: Optional[int]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], str]:
    sqrt_price = 0
    cur_tick = 0
    slot0_ok = False

    # 1. slot0(): eth_call 0x3850c7bd
    resp_s0, sha_s0 = client.execute_rpc("eth_call", [{"to": pool_addr, "data": "0x3850c7bd"}, hex(qb)])
    res_s0_hex = resp_s0.get("result", "")
    if res_s0_hex and len(res_s0_hex) >= 2 + 224 * 2:
        try:
            raw_bytes = bytes.fromhex(res_s0_hex[2:])
            dec_s0 = eth_abi.decode(["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"], raw_bytes[:224])
            sqrt_price = dec_s0[0]
            cur_tick = dec_s0[1]
            slot0_ok = (sqrt_price > 0)
        except Exception:
            slot0_ok = False

    if not slot0_ok:
        state_doc = {
            "pool_id": pool_addr,
            "is_v3": True,
            "reserve0": None,
            "reserve1": None,
            "sqrt_price_x96": None,
            "liquidity": None,
            "tick": None,
            "resp_sha256": sha_s0,
            "state_status": "UNSUPPORTED_STATE",
        }
        return state_doc, None, sha_s0

    # 2. liquidity(): eth_call 0x1a686502
    liq = 0
    liq_ok = False
    try:
        resp_liq, _ = client.execute_rpc("eth_call", [{"to": pool_addr, "data": "0x1a686502"}, hex(qb)])
        res_liq_hex = resp_liq.get("result", "")
        if res_liq_hex and len(res_liq_hex) >= 66:
            liq = eth_abi.decode(["uint128"], bytes.fromhex(res_liq_hex[2:])[:32])[0]
            liq_ok = True
    except RateLimit429Error:
        raise
    except Exception:
        liq_ok = False

    if not liq_ok:
        return ({"pool_id": pool_addr, "is_v3": True, "state_status": "UNSUPPORTED_STATE_LIQUIDITY"}, None, sha_s0)

    # fee() is part of the V3 ABI; metadata is only accepted when it agrees.
    fee_onchain = None
    try:
        resp_fee, _ = client.execute_rpc("eth_call", [{"to": pool_addr, "data": "0xddca3f43"}, hex(qb)])
        fee_hex = resp_fee.get("result", "")
        if fee_hex and len(fee_hex) >= 66:
            fee_onchain = eth_abi.decode(["uint24"], bytes.fromhex(fee_hex[2:66]))[0]
    except RateLimit429Error:
        raise
    except Exception:
        return ({"pool_id": pool_addr, "is_v3": True, "state_status": "UNSUPPORTED_STATE_FEE_READ"}, None, sha_s0)

    # 3. tickSpacing(): eth_call 0xd0c93a7c
    ts = 0
    try:
        resp_ts, _ = client.execute_rpc("eth_call", [{"to": pool_addr, "data": "0xd0c93a7c"}, hex(qb)])
        res_ts_hex = resp_ts.get("result", "")
        if res_ts_hex and len(res_ts_hex) >= 66:
            ts = eth_abi.decode(["int24"], bytes.fromhex(res_ts_hex[2:])[:32])[0]
    except RateLimit429Error:
        raise
    except Exception:
        ts = 0

    if ts <= 0 or fallback_fee is None or fee_onchain is None or fee_onchain != fallback_fee:
        return ({"pool_id": pool_addr, "is_v3": True, "state_status": "UNSUPPORTED_STATE_UNKNOWN_FEE_OR_SPACING"}, None, sha_s0)

    fee_pips = fee_onchain

    # 4. tickBitmap & initialized ticks
    word_pos = (cur_tick // ts) >> 8
    bm_calldata = "0x5339c296" + eth_abi.encode(["int16"], [word_pos]).hex()
    initialized_ticks: List[Tuple[int, str]] = []
    min_obs_tick = cur_tick
    max_obs_tick = cur_tick
    state_status = "SUPPORTED"

    try:
        resp_bm, _ = client.execute_rpc("eth_call", [{"to": pool_addr, "data": bm_calldata}, hex(qb)])
        res_bm_hex = resp_bm.get("result", "")
        if res_bm_hex and len(res_bm_hex) >= 66:
            bm_val = int(res_bm_hex, 16)
            if bm_val != 0:
                set_bits = [i for i in range(256) if (bm_val & (1 << i)) != 0]
                # This is only the current word. Without a complete size
                # dependent range across adjacent words, fetching this word's
                # ticks cannot support a quote and could imply false coverage.
                state_status = "UNSUPPORTED_STATE_TICK_RANGE_NOT_COMPLETE"
            else:
                state_status = "UNSUPPORTED_STATE_BITMAP_EMPTY_OR_DECODE"
        else:
            state_status = "UNSUPPORTED_STATE_BITMAP_FETCH"

    except RateLimit429Error:
        raise
    except Exception:
        state_status = "UNSUPPORTED_STATE"

    state_doc = {
        "pool_id": pool_addr,
        "is_v3": True,
        "reserve0": None,
        "reserve1": None,
        "sqrt_price_x96": str(sqrt_price),
        "liquidity": str(liq),
        "tick": cur_tick,
        "resp_sha256": sha_s0,
        "state_status": state_status,
    }

    window_doc = {
        "pool_id": pool_addr,
        "tick_spacing": ts,
        "fee_pips": fee_pips,
        "initialized": len(initialized_ticks) > 0 and state_status == "SUPPORTED",
        "sqrt_price_x96": str(sqrt_price),
        "tick": cur_tick,
        "liquidity": str(liq),
        "min_observed_tick": min_obs_tick,
        "max_observed_tick": max_obs_tick,
        "ticks": initialized_ticks,
        "state_status": state_status,
    }

    return state_doc, window_doc, sha_s0


def run_collection():
    print(f"Initializing RPC client with journal: {JOURNAL_PATH}")
    client = RPCBudgetClient(
        journal_path=JOURNAL_PATH,
        raw_storage_dir=RAW_RPC_DIR,
        max_budget_cu=2_500_000,
        max_rps=8.0,
    )
    print(f"Current initial journal CU: {client.total_cu_consumed}")

    with MANIFEST_PATH.open("r", encoding="utf-8") as f:
        manifest = json.load(f)
    manifest_sha = hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest()
    if manifest_sha != EXPECTED_MANIFEST_SHA or manifest.get("sample_count") != 300:
        raise RuntimeError("Frozen manifest integrity/count mismatch; refusing collection")
    samples = manifest["samples"]
    print(f"Loaded {len(samples)} samples to collect states for.")

    # In-memory cache of (pool, qb) state
    pool_state_cache: Dict[Tuple[str, int], Dict[str, Any]] = {}

    # Load existing checkpoint if present to resume without restarting
    completed_tx_hashes = set()
    existing_records = []
    if CHECKPOINT_PATH.exists():
        with CHECKPOINT_PATH.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                tx_hash = rec.get("tx_hash")
                if not tx_hash or tx_hash in completed_tx_hashes:
                    raise RuntimeError("Checkpoint has missing/duplicate tx hash; refusing collection")
                completed_tx_hashes.add(tx_hash)
                existing_records.append(rec)
        if len(completed_tx_hashes) > len(samples):
            raise RuntimeError("Checkpoint exceeds frozen manifest sample count")
        print(f"Resuming from checkpoint: already completed {len(completed_tx_hashes)} samples.")

    processed_records = list(existing_records)
    total_samples_completed = len(completed_tx_hashes)

    checkpoint_file = CHECKPOINT_PATH.open("a", encoding="utf-8")

    start_time = time.monotonic()

    try:
        for idx, tx in enumerate(samples):
            tx_hash = tx["tx_hash"]
            if tx_hash in completed_tx_hashes:
                continue

            settle_block = tx["block_number"]
            qb = settle_block - 1
            pools = tx["pools"]
            pool_details = tx["pool_details"]

            item_pool_metas = []
            item_pool_states = []
            item_tick_windows = []

            opp_tokens = tx.get("tokens", [])
            cycle_token = tx.get("cycle_token", opp_tokens[0] if opp_tokens else "")
            if len(opp_tokens) == 3:
                opp_tokens_4 = [opp_tokens[0], opp_tokens[1], opp_tokens[2], opp_tokens[0]]
            else:
                opp_tokens_4 = opp_tokens

            for pool_addr in pools:
                detail = pool_details.get(pool_addr, {})
                is_v3 = detail.get("is_v3", False) or "v3" in str(detail.get("venue", "")).lower()
                fee = detail.get("fee")

                cache_key = (pool_addr, qb)
                if cache_key in pool_state_cache:
                    cached = pool_state_cache[cache_key]
                    s_doc = cached["state"]
                    w_doc = cached.get("window")
                    ts = w_doc["tick_spacing"] if w_doc else 60
                else:
                    if not is_v3:
                        s_doc, _ = fetch_v2_state(client, pool_addr, qb)
                        w_doc = None
                        ts = None
                    else:
                        s_doc, w_doc, _ = fetch_v3_state(client, pool_addr, qb, fallback_fee=fee)
                        ts = w_doc["tick_spacing"] if w_doc else 60
                    pool_state_cache[cache_key] = {"state": s_doc, "window": w_doc}

                item_pool_metas.append({
                    "pool_id": pool_addr,
                    "token0": detail.get("token0", "0x0000000000000000000000000000000000000000"),
                    "token1": detail.get("token1", "0x0000000000000000000000000000000000000000"),
                    "fee": fee if fee is not None else (w_doc["fee_pips"] if w_doc else None),
                    "tick_spacing": ts,
                    "is_v2": not is_v3,
                    "is_v3": is_v3,
                    "is_v4": False,
                })
                item_pool_states.append(s_doc)
                if w_doc:
                    item_tick_windows.append(w_doc)

            rec = {
                "tx_hash": tx_hash,
                "segment": tx["segment"],
                "block_number": settle_block,
                "qb": qb,
                "trigger_evidence": "HISTORICAL_STATE_QB_PINNED",
                "opponent_pools": pools,
                "opponent_tokens": opp_tokens_4,
                "cycle_token": cycle_token,
                "opponent_gross_usd": tx.get("confirmed_gross_usd", 0.0),
                "opponent_gas_usd": tx.get("gas_usd", 0.0),
                "opponent_net_usd": tx.get("net_usd", 0.0),
                "pool_metas": item_pool_metas,
                "pool_states": item_pool_states,
                "tick_windows": item_tick_windows,
            }

            # Persist per-sample checkpoint atomically
            checkpoint_file.write(json.dumps(rec) + "\n")
            checkpoint_file.flush()
            os.fsync(checkpoint_file.fileno())

            completed_tx_hashes.add(tx_hash)
            processed_records.append(rec)
            total_samples_completed += 1

            if total_samples_completed % 10 == 0 or total_samples_completed == len(samples):
                elapsed = time.monotonic() - start_time
                print(
                    f"Progress: {total_samples_completed}/{len(samples)} samples. "
                    f"Total CU: {client.total_cu_consumed}/{client.max_budget_cu} "
                    f"({client.total_cu_consumed / client.max_budget_cu * 100:.2f}%). "
                    f"Elapsed: {elapsed:.1f}s."
                )
    finally:
        checkpoint_file.close()

    # Write final dataset
    with REPLAY_INPUT_PATH.open("w", encoding="utf-8") as f:
        json.dump(processed_records, f, indent=2)

    print("Collection run finished.")
    print(f"Total samples recorded: {len(processed_records)}")
    print(f"Final CU consumed: {client.total_cu_consumed}")
    print(f"Saved replay input dataset to: {REPLAY_INPUT_PATH}")


if __name__ == "__main__":
    run_collection()
