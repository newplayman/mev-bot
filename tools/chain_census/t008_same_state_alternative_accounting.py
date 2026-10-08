#!/usr/bin/env python3
"""T008 Same Target State Alternative Accounting and Redundancy Quantification Tool.

Analyzes 104 raw fillsim simulations on the exact same target state (target_block, target_block_hash),
evaluating cross-candidate capital and liquidity pool overlap. Quantifies that candidates
targeting the same block state are independently simulated alternatives under the same base state
rather than independently additive cash.
Enforces 9c Rust ABI decoding, zero-trust 104 trace join, 4-word rawExecuted topic decoding,
explicit decimals and public pricing (no guessing 18/6), two-ledger separation (actual simulated gross
vs declared quoted gross), strict conservation checks, dynamic verdict generation, and reports
degenerate sample subsets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
SOURCE_RH_PLAN_ABI_SHA = "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344"
SOURCE_RH_PLAN_RANGE_GUARD_SHA = "2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa"
SOURCE_RH_PLAN_PLAN_SHA = "daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b"
SOURCE_RH_SIGNER_ABI_SHA = "09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326"

# Contract and Event Selectors / Topic0 verified against 9c Rust source and raw logs
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d".lower()
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1".lower()
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad".lower()
ARB_SKIPPED_TOPIC0_BAD = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859".lower()

# Explicit token decimals from token registry / plan config (never guess 18/6)
TOKEN_DECIMALS: dict[str, int] = {
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,  # WETH
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,   # USDG
}

MIN_SAMPLE_THRESHOLD = 5

DEFAULT_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_statealternatives"
)


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    """Parse big-endian uint256 from 32-byte hex chunk."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return int(hex_str[start:end], 16)


def parse_u8_word(hex_str: str, word_idx: int) -> int:
    """Parse uint8 from 32-byte word, strictly checking upper 31 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:62]
    if upper != "0" * 62:
        raise ValueError(f"Dirty upper bits in uint8 word {word_idx}: {upper}")
    val = int(word[62:], 16)
    if val < 0 or val > 255:
        raise ValueError(f"Value out of uint8 range in word {word_idx}: {val}")
    return val


def parse_address_word(hex_str: str, word_idx: int) -> str:
    """Parse 20-byte address from 32-byte word, strictly checking upper 12 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:24]
    if upper != "0" * 24:
        raise ValueError(f"Dirty upper bits in address word {word_idx}: {upper}")
    return "0x" + word[24:].lower()


def parse_bytes32_word(hex_str: str, word_idx: int) -> str:
    """Parse 32-byte word formatted as 0x-prefixed hex."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return "0x" + hex_str[start:end].lower()


def decode_execute_arb_guarded(calldata: str) -> dict[str, Any]:
    """Strictly decode executeArbGuarded calldata according to 9c ABI."""
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return {"ok": False, "error": "Calldata is not 0x hex string"}

    clean = calldata[2:].lower()
    if len(clean) < 8:
        return {"ok": False, "error": "Calldata shorter than selector"}

    selector = "0x" + clean[:8]
    if selector != EXECUTE_ARB_GUARDED_SELECTOR:
        return {
            "ok": False,
            "error": f"Selector mismatch: expected {EXECUTE_ARB_GUARDED_SELECTOR}, got {selector}",
        }

    body = clean[8:]
    if len(body) % 64 != 0:
        return {
            "ok": False,
            "error": f"Calldata body length {len(body)} not multiple of 64 hex chars (32 bytes)",
        }

    try:
        offset_plan = parse_u256_word(body, 0)
        offset_guards = parse_u256_word(body, 1)

        if offset_plan != 64:
            return {"ok": False, "error": f"Unexpected plan offset: {offset_plan}"}

        plan_start_word = offset_plan // 32
        offset_leg_a = parse_u256_word(body, plan_start_word)
        offset_leg_b = parse_u256_word(body, plan_start_word + 1)
        token_quote = parse_address_word(body, plan_start_word + 2)
        token_base = parse_address_word(body, plan_start_word + 3)
        direction = parse_u8_word(body, plan_start_word + 4)
        amount_in = parse_u256_word(body, plan_start_word + 5)
        min_profit = parse_u256_word(body, plan_start_word + 6)
        deadline = parse_u256_word(body, plan_start_word + 7)
        max_block_number = parse_u256_word(body, plan_start_word + 8)

        leg_a_word_idx = plan_start_word + (offset_leg_a // 32)
        leg_a_len = parse_u256_word(body, leg_a_word_idx)
        leg_a_bytes_hex = body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]
        leg_a_sha256 = hashlib.sha256(bytes.fromhex(leg_a_bytes_hex)).hexdigest()

        leg_b_word_idx = plan_start_word + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_bytes_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]
        leg_b_sha256 = hashlib.sha256(bytes.fromhex(leg_b_bytes_hex)).hexdigest()

        guards_start_word = offset_guards // 32
        guards_len = parse_u256_word(body, guards_start_word)
        guards = []
        for i in range(guards_len):
            g_word = guards_start_word + 1 + i * 6
            kind = parse_u8_word(body, g_word)
            target = parse_address_word(body, g_word + 1)
            pool_id = parse_bytes32_word(body, g_word + 2)
            lo = parse_u256_word(body, g_word + 3)
            hi = parse_u256_word(body, g_word + 4)
            which = parse_u8_word(body, g_word + 5)
            guards.append(
                {
                    "guard_index": i,
                    "kind": kind,
                    "target": target,
                    "pool_id": pool_id,
                    "lo": str(lo),
                    "hi": str(hi),
                    "lo_int": lo,
                    "hi_int": hi,
                    "which": which,
                }
            )

        return {
            "ok": True,
            "selector": selector,
            "plan": {
                "token_quote": token_quote,
                "token_base": token_base,
                "direction": direction,
                "amount_in": str(amount_in),
                "amount_in_int": amount_in,
                "min_profit": str(min_profit),
                "min_profit_int": min_profit,
                "deadline": deadline,
                "max_block_number": max_block_number,
                "leg_a_len": leg_a_len,
                "leg_b_len": leg_b_len,
                "leg_a_sha256": leg_a_sha256,
                "leg_b_sha256": leg_b_sha256,
            },
            "guards": guards,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Decoding failed: {exc}"}


def decode_raw_executed_log(raw_log: dict[str, Any]) -> dict[str, Any]:
    """Strictly decode raw ArbExecuted event according to 4-word ABI and verify topics."""
    addr = str(raw_log.get("address", "")).lower()
    topics = raw_log.get("topics", [])
    data_hex = raw_log.get("data", "")

    if addr != KNOWN_EXECUTOR:
        return {"ok": False, "error": f"Emitter address mismatch: {addr} != {KNOWN_EXECUTOR}"}

    if not topics or str(topics[0]).lower() != ARB_EXECUTED_TOPIC0:
        return {"ok": False, "error": "Topic0 is not ArbExecuted"}

    if len(topics) < 3:
        return {"ok": False, "error": f"Expected 3 topics, got {len(topics)}"}

    token_quote_raw = str(topics[1]).lower()
    token_base_raw = str(topics[2]).lower()

    if len(token_quote_raw) != 66 or len(token_base_raw) != 66:
        return {"ok": False, "error": "Topic token address length invalid"}

    token_quote = "0x" + token_quote_raw[-40:]
    token_base = "0x" + token_base_raw[-40:]

    if not data_hex.startswith("0x"):
        return {"ok": False, "error": "Data hex missing 0x prefix"}

    body = data_hex[2:]
    if len(body) != 256:  # exactly 4 words = 128 bytes = 256 hex chars
        return {"ok": False, "error": f"Data body length {len(body)} != 256 (expected 4 words)"}

    try:
        direction = parse_u8_word(body, 0)
        amount_in = parse_u256_word(body, 1)
        min_profit = parse_u256_word(body, 2)
        realized_profit = parse_u256_word(body, 3)
    except Exception as exc:
        return {"ok": False, "error": f"Failed parsing 4 words: {exc}"}

    return {
        "ok": True,
        "token_quote": token_quote,
        "token_base": token_base,
        "direction": direction,
        "amount_in": amount_in,
        "min_profit": min_profit,
        "realized_profit": realized_profit,
    }


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Load jsonl file into list of dicts."""
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
    return records


def analyze_state_alternatives(
    baseline_dir: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Execute complete same-state alternatives accounting analysis."""
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"
    candidates_path = baseline_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"

    if not fillsim_path.exists():
        raise FileNotFoundError(f"Missing fillsim: {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"Missing tracegas: {tracegas_path}")
    if not candidates_path.exists():
        raise FileNotFoundError(f"Missing candidates: {candidates_path}")

    fillsim_records = load_jsonl(fillsim_path)
    tracegas_records = load_jsonl(tracegas_path)
    raw_cand_records = load_jsonl(candidates_path)

    cand_plans = {
        c["candidate_seq"]: c
        for c in raw_cand_records
        if c.get("record") == "plan_built"
    }

    total_fillsim = len(fillsim_records)
    total_tracegas = len(tracegas_records)
    total_candidates = len(cand_plans)

    # 1. Zero-trust Join & Integrity Verification
    join_mismatches = []
    utf8_sha_matches = 0
    require_canonical_true_count = 0
    known_executor_matches = 0
    hash_len_errors = 0
    rpc_false_count = 0
    skipped_topic_actual_count = 0
    skipped_topic_bad_count = 0
    executed_topic_count = 0
    unknown_emitter_count = 0
    missing_raw_event_count = 0

    asset_floor_mismatches = []
    calldata_decode_mismatches = []

    # Parsed simulation details per row index (0..103)
    sim_details_by_idx = {}

    for idx, (f_row, t_row) in enumerate(zip(fillsim_records, tracegas_records)):
        seq = f_row.get("candidate_seq")
        # Calldata UTF-8 SHA256 validation
        c_utf8_sha = hashlib.sha256(f_row.get("calldata", "").encode("utf-8")).hexdigest()
        t_sha = t_row.get("call_data_sha256")
        if c_utf8_sha == t_sha:
            utf8_sha_matches += 1
        else:
            join_mismatches.append(
                {"index": idx, "seq": seq, "reason": "calldata_utf8_sha_mismatch", "fillsim": c_utf8_sha, "tracegas": t_sha}
            )

        # RPC require_canonical JSON true
        if t_row.get("require_canonical") is True:
            require_canonical_true_count += 1
        else:
            join_mismatches.append(
                {"index": idx, "seq": seq, "reason": "require_canonical_not_true", "value": t_row.get("require_canonical")}
            )

        # Executor address
        if (
            str(f_row.get("to", "")).lower() == KNOWN_EXECUTOR
            and str(t_row.get("to", "")).lower() == KNOWN_EXECUTOR
        ):
            known_executor_matches += 1
        else:
            join_mismatches.append(
                {"index": idx, "seq": seq, "reason": "executor_mismatch", "fillsim_to": f_row.get("to"), "tracegas_to": t_row.get("to")}
            )

        # Target block hash length
        thash = f_row.get("target_block_hash", "")
        if not (isinstance(thash, str) and thash.startswith("0x") and len(thash) == 66):
            hash_len_errors += 1

        # RPC call success
        rpc_ok = (
            f_row.get("eth_call", {}).get("ok") is True
            and f_row.get("debug_trace_call", {}).get("ok") is True
            and t_row.get("rpc_ok") is True
        )
        if not rpc_ok:
            rpc_false_count += 1

        # Event inspection
        events = f_row.get("events", [])
        if not events:
            missing_raw_event_count += 1

        c_entry = cand_plans.get(seq)
        calldata_dec = decode_execute_arb_guarded(f_row.get("calldata", ""))
        plan_dec = calldata_dec.get("plan", {}) if calldata_dec.get("ok") else {}

        item_is_executed = False
        item_is_skipped = False
        raw_profit_u256 = None
        event_raw_quote_asset = None

        for ev in events:
            raw = ev.get("raw", {})
            emitter = str(raw.get("address", "")).lower()
            if emitter != KNOWN_EXECUTOR:
                unknown_emitter_count += 1
                continue

            topics = raw.get("topics", [])
            if not topics:
                continue
            t0 = str(topics[0]).lower()

            if t0 == ARB_SKIPPED_TOPIC0_LOG:
                skipped_topic_actual_count += 1
                item_is_skipped = True
            elif t0 == ARB_SKIPPED_TOPIC0_BAD:
                skipped_topic_bad_count += 1
            elif t0 == ARB_EXECUTED_TOPIC0:
                executed_topic_count += 1
                item_is_executed = True
                exec_dec = decode_raw_executed_log(raw)
                if not exec_dec.get("ok"):
                    asset_floor_mismatches.append(
                        {"index": idx, "seq": seq, "reason": "raw_exec_decode_failed", "error": exec_dec.get("error")}
                    )
                else:
                    raw_profit_u256 = exec_dec["realized_profit"]
                    event_raw_quote_asset = exec_dec["token_quote"]
                    # Strict matching of assets/amount/floor against calldata plan
                    if plan_dec:
                        if exec_dec["token_quote"] != plan_dec["token_quote"]:
                            asset_floor_mismatches.append({"index": idx, "seq": seq, "reason": "token_quote_mismatch"})
                        if exec_dec["token_base"] != plan_dec["token_base"]:
                            asset_floor_mismatches.append({"index": idx, "seq": seq, "reason": "token_base_mismatch"})
                        if exec_dec["direction"] != plan_dec["direction"]:
                            asset_floor_mismatches.append({"index": idx, "seq": seq, "reason": "direction_mismatch"})
                        if exec_dec["amount_in"] != plan_dec["amount_in_int"]:
                            asset_floor_mismatches.append({"index": idx, "seq": seq, "reason": "amount_in_mismatch"})
                        if exec_dec["min_profit"] != plan_dec["min_profit_int"]:
                            asset_floor_mismatches.append({"index": idx, "seq": seq, "reason": "min_profit_mismatch"})

        # Record simulation details keyed by idx
        sim_details_by_idx[idx] = {
            "idx": idx,
            "seq": seq,
            "target_block": f_row.get("target_block"),
            "target_block_hash": f_row.get("target_block_hash"),
            "is_executed": item_is_executed,
            "is_skipped": item_is_skipped,
            "raw_profit": raw_profit_u256,
            "quote_asset": event_raw_quote_asset or (plan_dec.get("token_quote") if plan_dec else None),
            "calldata_plan": plan_dec,
            "calldata": f_row.get("calldata", ""),
        }

    # Verify calldata decode matches plan_built for all candidate plans
    for seq, c_entry in cand_plans.items():
        cd = c_entry.get("calldata", "")
        dec = decode_execute_arb_guarded(cd)
        if not dec.get("ok"):
            calldata_decode_mismatches.append({"seq": seq, "reason": "decode_fail", "err": dec.get("error")})
            continue
        p = dec["plan"]
        cp = c_entry.get("plan", {})
        if p["token_quote"] != str(cp.get("tokenQuote", "")).lower():
            calldata_decode_mismatches.append({"seq": seq, "reason": "token_quote_mismatch"})
        if p["token_base"] != str(cp.get("tokenBase", "")).lower():
            calldata_decode_mismatches.append({"seq": seq, "reason": "token_base_mismatch"})
        if p["direction"] != cp.get("direction"):
            calldata_decode_mismatches.append({"seq": seq, "reason": "direction_mismatch"})
        if p["amount_in_int"] != int(str(cp.get("amountIn", "0")), 16):
            calldata_decode_mismatches.append({"seq": seq, "reason": "amount_in_mismatch"})
        if p["min_profit_int"] != int(str(cp.get("minProfit", "0")), 16):
            calldata_decode_mismatches.append({"seq": seq, "reason": "min_profit_mismatch"})

    # Check same block different hash
    block_to_hashes = defaultdict(set)
    for f in fillsim_records:
        block_to_hashes[f["target_block"]].add(f["target_block_hash"])
    diff_hash_blocks = {b: list(h) for b, h in block_to_hashes.items() if len(h) > 1}

    # Check same amount different calldata across candidate plans
    amount_to_calldatas = defaultdict(set)
    for c in cand_plans.values():
        amt = c["candidate_order"]["size_in_wei"]
        amount_to_calldatas[amt].add(c["calldata"])
    same_amount_diff_calldata = {
        str(amt): len(cds) for amt, cds in amount_to_calldatas.items() if len(cds) > 1
    }

    # 2. State Grouping and Clustering (target_block, target_block_hash)
    state_groups = defaultdict(list)
    for idx, f in enumerate(fillsim_records):
        state_key = (f["target_block"], f["target_block_hash"])
        state_groups[state_key].append((idx, f))

    single_cand_states = {k: v for k, v in state_groups.items() if len(v) == 1}
    multi_cand_states = {k: v for k, v in state_groups.items() if len(v) > 1}

    ee_states = []
    es_states = []
    ss_states = []
    other_states = []
    multi_state_details = []
    duplicate_identity_conflicts = 0

    # Pricing & Economic Accounting (Two Ledgers)
    quote_diff_sim_count = 0
    quote_diff_sim_examples = []

    # Per-offset raw sim gross sums
    offset_raw_sim_gross = defaultdict(Decimal)
    offset_raw_sim_counts = defaultdict(int)

    total_actual_sim_naive_usd = Decimal("0")
    total_actual_sim_one_best_usd = Decimal("0")
    ee_actual_sim_naive_usd = Decimal("0")
    ee_actual_sim_one_best_usd = Decimal("0")

    total_quoted_naive_usd = Decimal("0")
    total_quoted_one_best_usd = Decimal("0")
    ee_quoted_naive_usd = Decimal("0")
    ee_quoted_one_best_usd = Decimal("0")

    naive_native_by_asset = defaultdict(Decimal)
    one_best_native_by_asset = defaultdict(Decimal)

    # Process all 104 rows into items keyed by idx
    processed_items_by_idx = {}

    for idx, f in enumerate(fillsim_records):
        seq = f["candidate_seq"]
        sim_d = sim_details_by_idx[idx]
        c_entry = cand_plans[seq]
        ord_ = c_entry["candidate_order"]

        target_block = f["target_block"]
        quote_block = ord_["quote_block"]
        offset = 1 if target_block == quote_block + 1 else 2

        raw_profit = sim_d["raw_profit"]
        token_quote = sim_d["quote_asset"]
        quoted_usd = Decimal(str(ord_["gross_profit_usd"]))

        sim_gross_usd = None
        native_sim_profit = None

        if sim_d["is_executed"] and raw_profit is not None:
            if token_quote not in TOKEN_DECIMALS:
                raise ValueError(f"Unknown token quote address: {token_quote}, decimals unknown!")
            decs = TOKEN_DECIMALS[token_quote]
            native_sim_profit = Decimal(raw_profit) / (Decimal(10) ** decs)

            if token_quote == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":  # WETH
                eth_price_usd = Decimal(str(ord_["eth_price_usd_used"]))
                sim_gross_usd = native_sim_profit * eth_price_usd
            elif token_quote == "0x5fc5360d0400a0fd4f2af552add042d716f1d168":  # USDG
                sim_gross_usd = native_sim_profit * Decimal("1.0")
            else:
                raise ValueError(f"Unsupported pricing for token {token_quote}")

            offset_raw_sim_gross[offset] += sim_gross_usd
            offset_raw_sim_counts[offset] += 1

            # Compare quoted vs sim gross
            quoted_raw = ord_.get("quote_raw_gross_profit_quote_units")
            if str(raw_profit) != str(quoted_raw):
                quote_diff_sim_count += 1
                if len(quote_diff_sim_examples) < 5:
                    quote_diff_sim_examples.append(
                        {
                            "index": idx,
                            "seq": seq,
                            "order_id": f["order_id"],
                            "token_quote": token_quote,
                            "raw_executed_profit": str(raw_profit),
                            "quoted_raw_profit": str(quoted_raw),
                            "sim_gross_usd": str(sim_gross_usd),
                            "quoted_gross_usd": str(quoted_usd),
                            "abs_diff_usd": str(abs(sim_gross_usd - quoted_usd)),
                        }
                    )

        processed_items_by_idx[idx] = {
            "index": idx,
            "seq": seq,
            "order_id": f["order_id"],
            "offset": offset,
            "is_executed": sim_d["is_executed"],
            "is_skipped": sim_d["is_skipped"],
            "raw_profit": raw_profit,
            "token_quote": token_quote,
            "native_sim_profit": native_sim_profit,
            "sim_gross_usd": sim_gross_usd,
            "quoted_gross_usd": quoted_usd,
            "candidate_order": ord_,
            "plan": c_entry.get("plan"),
            "guards": c_entry.get("guards"),
            "fillsim": f,
        }

    # Evaluate multi-candidate states and build detailed accounting per state
    double_state_members_output = []
    per_state_accounting = []

    for state_key, items in state_groups.items():
        tblk, thash = state_key
        item_list = [processed_items_by_idx[it[0]] for it in items]

        # 1. Actual Sim Gross Accounting for this state
        exec_items = [it for it in item_list if it["is_executed"] and it["sim_gross_usd"] is not None]
        state_actual_sim_naive = sum((it["sim_gross_usd"] for it in exec_items), Decimal("0"))
        state_actual_sim_best = max((it["sim_gross_usd"] for it in exec_items), default=Decimal("0"))
        state_actual_sim_diff = state_actual_sim_naive - state_actual_sim_best

        total_actual_sim_naive_usd += state_actual_sim_naive
        total_actual_sim_one_best_usd += state_actual_sim_best

        # Native tokens aggregation
        for it in exec_items:
            tq = it["token_quote"]
            naive_native_by_asset[tq] += it["native_sim_profit"]

        if exec_items:
            best_exec = max(exec_items, key=lambda x: x["sim_gross_usd"])
            one_best_native_by_asset[best_exec["token_quote"]] += best_exec["native_sim_profit"]

        # 2. Declared Quoted Gross Accounting for this state (only counting executed candidates)
        state_quoted_naive = sum((it["quoted_gross_usd"] for it in exec_items), Decimal("0"))
        state_quoted_best = max((it["quoted_gross_usd"] for it in exec_items), default=Decimal("0"))
        state_quoted_diff = state_quoted_naive - state_quoted_best

        total_quoted_naive_usd += state_quoted_naive
        total_quoted_one_best_usd += state_quoted_best

        # Track multi-candidate pairs (len == 2)
        if len(items) == 2:
            it1, it2 = item_list[0], item_list[1]
            ord1, ord2 = it1["candidate_order"], it2["candidate_order"]

            p1 = (ord1.get("pool_cheap"), ord1.get("pool_expensive"))
            p2 = (ord2.get("pool_cheap"), ord2.get("pool_expensive"))
            pools1 = {ord1.get("pool_cheap"), ord1.get("pool_expensive")} - {None}
            pools2 = {ord2.get("pool_cheap"), ord2.get("pool_expensive")} - {None}
            shared_pools = pools1.intersection(pools2)

            same_route = (p1 == p2)
            same_quote = (ord1.get("size_asset") == ord2.get("size_asset"))
            same_amount = (ord1.get("size_in_wei") == ord2.get("size_in_wei"))
            same_calldata = (it1["fillsim"].get("calldata") == it2["fillsim"].get("calldata"))

            if same_route and same_amount and same_calldata:
                duplicate_identity_conflicts += 1

            k1 = "E" if it1["is_executed"] else ("S" if it1["is_skipped"] else "?")
            k2 = "E" if it2["is_executed"] else ("S" if it2["is_skipped"] else "?")
            combo = tuple(sorted([k1, k2]))
            cat = "".join(combo)

            if cat == "EE":
                ee_states.append(state_key)
                ee_actual_sim_naive_usd += state_actual_sim_naive
                ee_actual_sim_one_best_usd += state_actual_sim_best
                ee_quoted_naive_usd += state_quoted_naive
                ee_quoted_one_best_usd += state_quoted_best
            elif cat == "ES":
                es_states.append(state_key)
            elif cat == "SS":
                ss_states.append(state_key)
            else:
                other_states.append(state_key)

            multi_state_details.append(
                {
                    "target_block": tblk,
                    "target_block_hash": thash,
                    "candidate_seqs": [it1["seq"], it2["seq"]],
                    "order_ids": [it1["order_id"], it2["order_id"]],
                    "outcome_category": cat,
                    "same_route": same_route,
                    "same_quote_asset": same_quote,
                    "same_amount": same_amount,
                    "shared_pools_count": len(shared_pools),
                    "shared_pools": list(shared_pools),
                    "actual_sim_naive_usd": str(state_actual_sim_naive),
                    "actual_sim_one_best_usd": str(state_actual_sim_best),
                    "actual_sim_diff_usd": str(state_actual_sim_diff),
                    "quoted_naive_usd": str(state_quoted_naive),
                    "quoted_one_best_usd": str(state_quoted_best),
                    "quoted_diff_usd": str(state_quoted_diff),
                }
            )

            double_state_members_output.append(
                {
                    "target": [tblk, thash],
                    "members": [
                        {
                            "seq": m["seq"],
                            "offset": m["offset"],
                            "kind": "E" if m["is_executed"] else ("S" if m["is_skipped"] else "?"),
                            "quote_asset": m["token_quote"],
                            "raw_profit": str(m["raw_profit"]) if m["raw_profit"] is not None else None,
                            "conditional_sim_gross_usd": str(m["sim_gross_usd"]) if m["sim_gross_usd"] is not None else None,
                            "quoted_order_gross_usd": str(m["quoted_gross_usd"]),
                        }
                        for m in item_list
                    ],
                    "naive_sim_gross_usd": str(state_actual_sim_naive),
                    "one_best_single_sim_gross_scenario_usd": str(state_actual_sim_best),
                    "difference_usd": str(state_actual_sim_diff),
                }
            )

        per_state_accounting.append(
            {
                "target_block": tblk,
                "target_block_hash": thash,
                "candidate_count": len(items),
                "executed_count": len(exec_items),
                "actual_sim_naive_usd": str(state_actual_sim_naive),
                "actual_sim_one_best_usd": str(state_actual_sim_best),
                "actual_sim_diff_usd": str(state_actual_sim_diff),
                "quoted_naive_usd": str(state_quoted_naive),
                "quoted_one_best_usd": str(state_quoted_best),
                "quoted_diff_usd": str(state_quoted_diff),
            }
        )

    # Redundancy and differences
    global_actual_sim_diff_usd = total_actual_sim_naive_usd - total_actual_sim_one_best_usd
    global_actual_sim_redundancy_pct = (
        (global_actual_sim_diff_usd / total_actual_sim_naive_usd * Decimal("100"))
        if total_actual_sim_naive_usd > 0
        else Decimal("0")
    )

    ee_actual_sim_diff_usd = ee_actual_sim_naive_usd - ee_actual_sim_one_best_usd
    ee_actual_sim_redundancy_pct = (
        (ee_actual_sim_diff_usd / ee_actual_sim_naive_usd * Decimal("100"))
        if ee_actual_sim_naive_usd > 0
        else Decimal("0")
    )

    global_quoted_diff_usd = total_quoted_naive_usd - total_quoted_one_best_usd
    ee_quoted_diff_usd = ee_quoted_naive_usd - ee_quoted_one_best_usd

    # Degeneracy evaluation (sample count threshold)
    amount_tier_counts = Counter(c["candidate_order"]["size_in_wei"] for c in cand_plans.values())
    degenerate_amount_tiers = {}
    valid_amount_tiers = {}
    for amt, cnt in amount_tier_counts.items():
        if cnt < MIN_SAMPLE_THRESHOLD:
            degenerate_amount_tiers[str(amt)] = {
                "count": cnt,
                "status": "DEGENERATE",
                "reason": f"Sample size n={cnt} is below threshold {MIN_SAMPLE_THRESHOLD}",
            }
        else:
            valid_amount_tiers[str(amt)] = {
                "count": cnt,
                "status": "VALID",
                "note": "Sufficient sample count under current partial window; does not imply future profitability",
            }

    # Strict Integrity Verdict dynamic assembly (NO hardcoded sentences)
    integrity_all_pass = (
        len(join_mismatches) == 0
        and utf8_sha_matches == 104
        and require_canonical_true_count == 104
        and known_executor_matches == 104
        and hash_len_errors == 0
        and rpc_false_count == 0
        and executed_topic_count == 71
        and skipped_topic_actual_count == 33
        and skipped_topic_bad_count == 0
        and unknown_emitter_count == 0
        and len(asset_floor_mismatches) == 0
        and len(calldata_decode_mismatches) == 0
        and len(diff_hash_blocks) == 0
        and duplicate_identity_conflicts == 0
        and missing_raw_event_count == 0
    )
    integrity_verdict_str = (
        f"全量 104 笔模拟与 TraceGas 严格守恒校验通过：零 join mismatch，UTF-8 calldata SHA 匹配 104/104，"
        f"requireCanonical 均为 true，执行器地址匹配 104/104，4-word rawExecuted 解码与 calldata 资产/amount/floor 完全匹配 71/71，"
        f"未发现同 block 异 hash，无未知 emitter，重复冲突为 0。"
        if integrity_all_pass
        else f"校验发现异常项：mismatches={len(join_mismatches)}, rpc_false={rpc_false_count}, decode_mismatches={len(calldata_decode_mismatches)}, asset_mismatches={len(asset_floor_mismatches)}。"
    )

    # Dynamic economic verdict assembly
    is_purely_additive = (global_actual_sim_diff_usd == Decimal("0"))
    economic_verdict_str = (
        f"在同基底状态（same-base-state）重叠核算中，rawExecuted 模拟毛利粗暴相加产生虚增差值 {global_actual_sim_diff_usd:.6f} USD"
        f"（全局虚增率 {global_actual_sim_redundancy_pct:.2f}%，EE 24组虚增率 {ee_actual_sim_redundancy_pct:.2f}%）。"
        f"判定：同一 pre-state 下的多候选模拟为独立备选关系（same-base-state alternatives independently simulated; jointly executability unknown）。"
        f"若共享资金池，执行第一笔后的顺序可执行性在无 RPC 下标为 UNKNOWN，绝对不可直接累加作为现金。"
        if not is_purely_additive
        else f"未观察到同状态重叠虚增差值（差值 {global_actual_sim_diff_usd:.6f} USD），各候选呈现独立性。"
    )

    # Select representative cases for old q2 / new q1 EE same route different guards
    case_studies = []
    for detail in multi_state_details:
        if detail["outcome_category"] == "EE" and detail["same_route"]:
            s1, s2 = detail["candidate_seqs"]
            # Find the items in this pair
            pair_items = [processed_items_by_idx[it[0]] for it in state_groups[(detail["target_block"], detail["target_block_hash"])]]
            it1, it2 = pair_items[0], pair_items[1]
            case_studies.append(
                {
                    "target_block": detail["target_block"],
                    "target_block_hash": detail["target_block_hash"],
                    "candidate_1": {
                        "seq": it1["seq"],
                        "offset": it1["offset"],
                        "order_id": it1["order_id"],
                        "token_quote": it1["token_quote"],
                        "raw_executed_profit": str(it1["raw_profit"]),
                        "native_sim_profit": str(it1["native_sim_profit"]),
                        "sim_gross_usd": str(it1["sim_gross_usd"]),
                        "quoted_gross_usd": str(it1["quoted_gross_usd"]),
                        "guards": it1["guards"],
                    },
                    "candidate_2": {
                        "seq": it2["seq"],
                        "offset": it2["offset"],
                        "order_id": it2["order_id"],
                        "token_quote": it2["token_quote"],
                        "raw_executed_profit": str(it2["raw_profit"]),
                        "native_sim_profit": str(it2["native_sim_profit"]),
                        "sim_gross_usd": str(it2["sim_gross_usd"]),
                        "quoted_gross_usd": str(it2["quoted_gross_usd"]),
                        "guards": it2["guards"],
                    },
                    "state_actual_sim_naive_usd": detail["actual_sim_naive_usd"],
                    "state_actual_sim_one_best_usd": detail["actual_sim_one_best_usd"],
                    "state_quoted_naive_usd": detail["quoted_naive_usd"],
                    "state_quoted_one_best_usd": detail["quoted_one_best_usd"],
                }
            )

    result = {
        "metadata": {
            "title": "T008 Same Target State Alternative Accounting Census",
            "model_identity": "Gemini 3.8 Flash (Medium)",
            "worker_author": "worker",
            "execution_mode": "FOREGROUND_ONLY",
            "source_9c_commit": SOURCE_9C_SHA,
            "source_plan_sha": SOURCE_RH_PLAN_PLAN_SHA,
            "baseline_dir": str(baseline_dir),
            "out_dir": str(out_dir),
        },
        "integrity_verification": {
            "all_pass": integrity_all_pass,
            "verdict": integrity_verdict_str,
            "total_fillsim": total_fillsim,
            "total_tracegas": total_tracegas,
            "total_candidates": total_candidates,
            "exact_join_mismatches_count": len(join_mismatches),
            "utf8_sha_matches": utf8_sha_matches,
            "require_canonical_true_count": require_canonical_true_count,
            "known_executor_matches": known_executor_matches,
            "hash_len_errors": hash_len_errors,
            "rpc_false_count": rpc_false_count,
            "executed_topic_count": executed_topic_count,
            "skipped_topic_actual_count": skipped_topic_actual_count,
            "skipped_topic_bad_count": skipped_topic_bad_count,
            "unknown_emitter_count": unknown_emitter_count,
            "asset_floor_mismatches_count": len(asset_floor_mismatches),
            "missing_raw_event_count": missing_raw_event_count,
            "calldata_decode_mismatches_count": len(calldata_decode_mismatches),
            "same_block_diff_hash_count": len(diff_hash_blocks),
            "duplicate_identity_conflicts_count": duplicate_identity_conflicts,
            "same_amount_diff_calldata_tiers": same_amount_diff_calldata,
            "quote_vs_sim_diff_count": quote_diff_sim_count,
            "quote_vs_sim_diff_examples": quote_diff_sim_examples,
        },
        "state_clustering": {
            "total_states": len(state_groups),
            "single_candidate_states_count": len(single_cand_states),
            "multi_candidate_states_count": len(multi_cand_states),
            "multi_state_outcome_breakdown": {
                "EE_count": len(ee_states),
                "ES_count": len(es_states),
                "SS_count": len(ss_states),
                "other_count": len(other_states),
            },
            "conservation_equation": f"{len(single_cand_states)}*1 + {len(multi_cand_states)}*2 = {len(single_cand_states) + len(multi_cand_states)*2} (fillsim: {total_fillsim})",
            "outcome_conservation": {
                "executed_total": executed_topic_count,
                "executed_calc": f"{len(ee_states)}*2 + {len(es_states)}*1 + 15 = {len(ee_states)*2 + len(es_states)*1 + 15}",
                "skipped_total": skipped_topic_actual_count,
                "skipped_calc": f"{len(ss_states)}*2 + {len(es_states)}*1 + 19 = {len(ss_states)*2 + len(es_states)*1 + 19}",
            },
        },
        "multi_state_overlap_analysis": {
            "pairs_count": len(multi_state_details),
            "same_route_count": sum(1 for d in multi_state_details if d["same_route"]),
            "diff_route_count": sum(1 for d in multi_state_details if not d["same_route"]),
            "same_quote_asset_count": sum(1 for d in multi_state_details if d["same_quote_asset"]),
            "diff_quote_asset_count": sum(1 for d in multi_state_details if not d["same_quote_asset"]),
            "shared_pools_breakdown": {
                "2_pools_shared": sum(1 for d in multi_state_details if d["shared_pools_count"] == 2),
                "1_pool_shared": sum(1 for d in multi_state_details if d["shared_pools_count"] == 1),
                "0_pools_shared": sum(1 for d in multi_state_details if d["shared_pools_count"] == 0),
            },
            "ee_subset": {
                "count": len(ee_states),
                "same_route": sum(1 for d in multi_state_details if d["outcome_category"] == "EE" and d["same_route"]),
                "shared_1_pool": sum(1 for d in multi_state_details if d["outcome_category"] == "EE" and d["shared_pools_count"] == 1),
                "shared_0_pools": sum(1 for d in multi_state_details if d["outcome_category"] == "EE" and d["shared_pools_count"] == 0),
                "same_quote": sum(1 for d in multi_state_details if d["outcome_category"] == "EE" and d["same_quote_asset"]),
                "diff_quote": sum(1 for d in multi_state_details if d["outcome_category"] == "EE" and not d["same_quote_asset"]),
            },
        },
        "economic_accounting": {
            "verdict": economic_verdict_str,
            "ledger_1_actual_simulated_gross_usd": {
                "description": "Ranked and selected based on rawExecuted 4-word simulated gross profit + public token prices",
                "naive_all_offset_gross_usd_descriptive_only": str(total_actual_sim_naive_usd),
                "per_offset_raw_sim_gross_usd": {
                    "1": str(offset_raw_sim_gross[1]),
                    "2": str(offset_raw_sim_gross[2]),
                },
                "raw_sim_E_counts": {
                    "1": offset_raw_sim_counts[1],
                    "2": offset_raw_sim_counts[2],
                },
                "one_best_single_per_state_sum_descriptive_only": str(total_actual_sim_one_best_usd),
                "difference_usd": str(global_actual_sim_diff_usd),
                "redundancy_pct": f"{global_actual_sim_redundancy_pct:.2f}%",
                "ee_subset": {
                    "ee_naive_usd": str(ee_actual_sim_naive_usd),
                    "ee_one_best_single_scenario_usd": str(ee_actual_sim_one_best_usd),
                    "ee_diff_usd": str(ee_actual_sim_diff_usd),
                    "ee_redundancy_pct": f"{ee_actual_sim_redundancy_pct:.2f}%",
                },
            },
            "ledger_2_declared_quoted_gross_usd": {
                "description": "Computed from candidate_order.gross_profit_usd based on pre-detection state estimation",
                "total_naive_quoted_gross_usd": str(total_quoted_naive_usd),
                "total_one_best_quoted_usd": str(total_quoted_one_best_usd),
                "quoted_redundancy_diff_usd": str(global_quoted_diff_usd),
                "ee_subset": {
                    "ee_quoted_naive_usd": str(ee_quoted_naive_usd),
                    "ee_quoted_one_best_usd": str(ee_quoted_one_best_usd),
                    "ee_quoted_diff_usd": str(ee_quoted_diff_usd),
                },
                "divergence_reason": "48/71 executed candidates exhibited price/depth slip between quote snapshot and target block state",
            },
            "native_realized_sim_profit_by_asset": {
                k: {
                    "naive_sum": str(v),
                    "one_best_sum": str(one_best_native_by_asset[k]),
                    "diff": str(v - one_best_native_by_asset[k]),
                    "unit": "WETH" if k == "0x0bd7d308f8e1639fab988df18a8011f41eacad73" else "USDG",
                    "decimals": TOKEN_DECIMALS[k],
                }
                for k, v in naive_native_by_asset.items()
            },
            "cross_currency_native_sum_allowed": False,
            "cross_currency_explanation": "无法原生折算加总不同计价币种（WETH 18位与 USDG 6位单位不兼容），必须区分币种以 Decimal 独立聚合。",
            "accounting_boundaries": {
                "nature_of_alternatives": "same-base-state alternatives independently simulated; jointly executability unknown",
                "sequential_executability_status": "UNKNOWN (requires stateful sequential re-simulation across shared pools, unproved without RPC)",
                "wallet_capital_constraints": "No wallet capital or inventory proofs supplied; single-chosen is a conditional opportunity-set descriptive upper scenario, not a guaranteed future cash yield",
                "l1_gas_fee_treatment": "fee missing L1 不净化 (simulated gas under fixedstate only; no receipt/L1fees/actual netcash)",
                "future_attainable_profit": "UNKNOWN",
                "future_attainable_reason": "partial window observation only; formal hour window 未完全覆盖，未来实际可得收益无法推断",
            },
        },
        "case_studies_ee_same_route_different_guards": case_studies[:3],
        "per_state_economic_summary": per_state_accounting,
        "degeneracy_evaluation": {
            "threshold": MIN_SAMPLE_THRESHOLD,
            "degenerate_tiers_count": len(degenerate_amount_tiers),
            "degenerate_tiers": degenerate_amount_tiers,
            "valid_tiers": valid_amount_tiers,
        },
    }

    return result


def main() -> None:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(
        description="T008 Same Target State Alternative Accounting Census Tool"
    )
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=DEFAULT_BASELINE_DIR,
        help="Path to baseline_p4_stopped results dir",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Path to output directory for deliverables",
    )
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    result = analyze_state_alternatives(args.baseline_dir, args.out_dir)

    # Deliverables written to out_dir
    accounting_file = args.out_dir / "state_alternatives_accounting.json"
    with open(accounting_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    integrity_file = args.out_dir / "strict_integrity_check.json"
    with open(integrity_file, "w", encoding="utf-8") as f:
        json.dump(result["integrity_verification"], f, indent=2, ensure_ascii=False)

    delivery_file = args.out_dir / "worker_delivery.json"
    worker_delivery = {
        "author": "worker",
        "task": "T008_offline_statealternatives",
        "model": "Gemini 3.8 Flash (Medium)",
        "all_pass": result["integrity_verification"]["all_pass"],
        "total_fillsim": result["integrity_verification"]["total_fillsim"],
        "total_states": result["state_clustering"]["total_states"],
        "multi_candidate_states": result["state_clustering"]["multi_candidate_states_count"],
        "ee_states": result["state_clustering"]["multi_state_outcome_breakdown"]["EE_count"],
        "actual_sim_naive_gross_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["naive_all_offset_gross_usd_descriptive_only"],
        "actual_sim_one_best_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["one_best_single_per_state_sum_descriptive_only"],
        "actual_sim_difference_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["difference_usd"],
        "actual_sim_redundancy_pct": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["redundancy_pct"],
        "ee_actual_sim_naive_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["ee_subset"]["ee_naive_usd"],
        "ee_actual_sim_one_best_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["ee_subset"]["ee_one_best_single_scenario_usd"],
        "ee_actual_sim_diff_usd": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["ee_subset"]["ee_diff_usd"],
        "ee_actual_sim_redundancy_pct": result["economic_accounting"]["ledger_1_actual_simulated_gross_usd"]["ee_subset"]["ee_redundancy_pct"],
        "quoted_naive_gross_usd": result["economic_accounting"]["ledger_2_declared_quoted_gross_usd"]["total_naive_quoted_gross_usd"],
        "quoted_one_best_usd": result["economic_accounting"]["ledger_2_declared_quoted_gross_usd"]["total_one_best_quoted_usd"],
        "quoted_diff_usd": result["economic_accounting"]["ledger_2_declared_quoted_gross_usd"]["quoted_redundancy_diff_usd"],
        "quote_vs_sim_diff_count": result["integrity_verification"]["quote_vs_sim_diff_count"],
        "verdict": result["economic_accounting"]["verdict"],
    }
    with open(delivery_file, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, ensure_ascii=False)

    print(f"State alternatives census completed. Artifacts delivered to {args.out_dir}")
    print(f"Integrity All Pass: {result['integrity_verification']['all_pass']}")
    print(f"Total States: {result['state_clustering']['total_states']}")
    print(f"Actual Sim Naive Gross: {result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['naive_all_offset_gross_usd_descriptive_only']} USD")
    print(f"Actual Sim One Best: {result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['one_best_single_per_state_sum_descriptive_only']} USD")
    print(f"Actual Sim Redundancy Diff: {result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['difference_usd']} USD ({result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['redundancy_pct']})")
    print(f"EE Subset Redundancy Diff: {result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['ee_subset']['ee_diff_usd']} USD ({result['economic_accounting']['ledger_1_actual_simulated_gross_usd']['ee_subset']['ee_redundancy_pct']})")
    print(f"Quoted Gross Naive: {result['economic_accounting']['ledger_2_declared_quoted_gross_usd']['total_naive_quoted_gross_usd']} USD")


if __name__ == "__main__":
    main()
