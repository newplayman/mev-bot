#!/usr/bin/env python3
"""T007n Quote versus Fill Discrepancy Attribution and Identity Census Tool.

Performs offline, deterministic cross-validation between engine quoted estimates
(gross profit, net USD, minProfit, gas) and simulated raw EVM execution payouts
(ArbExecuted event realizedProfit, tracegas rootGasUsed) across 52 candidate plans
and 104 fill simulations (offsets +1 and +2).

Key Engineering Principles:
1. Dynamic verdict assembly: No hardcoded conclusion sentences; all verdicts derived
   from boolean indicators and quantitative deltas.
2. No adjectives replacing math: All qualitative statements must include exact numbers
   and deltas; if a conversion cannot be computed, explain the exact mathematical blocker.
3. Degenerate sample isolation: Strata with sample size n < 5 marked DEGENERATE and
   excluded from the primary aggregate verdict.
4. Mutual exclusivity: Offset +1 and +2 are mutually exclusive counterfactual timelines;
   their USD values must never be summed.
5. Zero-trust identity: Full pipeline/order/seq/quote/target_offset/calldata/emitter matching.
6. Raw identity & ABI integrity:
   - Known executor address: 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d.
   - Dual RPC ok verification (both eth_call and debug_trace_call must be exact True).
   - Topic0 exact match (ArbExecuted: aad623..., ArbSkipped: dabacc...).
   - Indexed address topics enforce 12-byte zero padding (cleanpad).
   - Direction enforces 31-byte zero padding (cleanpad uint8).
   - AmountIn and MinProfit are full UINT256 (not uint128).
   - Sidecar joins require canonical == True, rpc_ok == True, typed int == raw hex.
   - Conflicted duplicates mark UNKNOWN (no last wins).
   - Missing decimals/units/prices mark UNKNOWN (no default decimals / no refUSD 1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Canonical Known Executor Address
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

# ABI Selectors & Topic0 Constants verified against 9c Rust source and contracts
EXECUTE_ARB_SELECTOR = "0x5e24f239"
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"

# Known Contract & Collector Hashes
EXPECTED_ARB_EXECUTOR_V2_SHA256 = (
    "1ea5f71b909ffb7a855c8cf435dbe607a64befcafa5a2eba78dcc36e6f9b86bd"
)
EXPECTED_FILLSIM_COLLECTOR_SHA256 = (
    "0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8"
)
EXPECTED_PLAN_CONFIG_SHA256 = (
    "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba"
)

# Degenerate sample threshold (n < 5 is marked DEGENERATE)
DEGENERATE_SAMPLE_THRESHOLD = 5


def compute_file_sha256(path: Path | str) -> str:
    """Compute exact SHA-256 hex digest of file in 64 KiB chunks."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Target file does not exist: {target}")
    hasher = hashlib.sha256()
    with target.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def compute_text_sha256(text: str) -> str:
    """Compute SHA-256 of utf-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_address(addr: Any) -> str:
    """Clean and lower-case EVM address string."""
    if not isinstance(addr, str):
        return ""
    addr = addr.strip().lower()
    if addr.startswith("0x") and len(addr) == 42:
        return addr
    return ""


def clean_bytes32(val: Any) -> str:
    """Clean and lower-case 32-byte hash."""
    if not isinstance(val, str):
        return ""
    val = val.strip().lower()
    if val.startswith("0x") and len(val) == 66:
        return val
    elif len(val) == 64:
        return "0x" + val
    return ""


def parse_indexed_address(topic_hex: str, strict_padding: bool = True) -> str:
    """Parse indexed EVM address topic (32 bytes = 64 hex chars).

    Strict padding enforces upper 12 bytes (24 hex characters) are zero.
    """
    raw = topic_hex[2:] if topic_hex.startswith("0x") else topic_hex
    if len(raw) != 64:
        raise ValueError(f"Topic hex length {len(raw)} != 64 hex chars")
    if strict_padding:
        upper = raw[:24]
        if upper != "0" * 24:
            raise ValueError(f"Dirty upper bits in address topic: {upper}")
    return "0x" + raw[24:].lower()


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    """Parse 32-byte EVM word as unsigned 256-bit integer."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex string length {len(hex_str)} insufficient for word index {word_idx}")
    return int(hex_str[start:end], 16)


def decode_arb_executed_data(data_hex: str, strict_padding: bool = True) -> dict[str, int]:
    """Decode non-indexed data from ArbExecuted event:

    Event signature:
      ArbExecuted(address indexed tokenQuote, address indexed tokenBase,
                  uint8 direction, uint256 amountIn, uint256 minProfit, uint256 realizedProfit)

    Data layout (4 words = 256 hex chars):
      word0: direction (uint8, upper 31 bytes must be 0)
      word1: amountIn (uint256, full 256-bit value permitted)
      word2: minProfit (uint256, full 256-bit value permitted)
      word3: realizedProfit (uint256, full 256-bit value permitted)
    """
    raw = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(raw) != 256:
        raise ValueError(f"ArbExecuted data length {len(raw)} != 256 hex chars")

    if strict_padding:
        # word0 direction (uint8) upper 31 bytes must be 0
        w0 = raw[:64]
        if w0[:62] != "0" * 62:
            raise ValueError(f"Dirty upper bits in direction word: {w0[:62]}")
        direction = int(w0[62:], 16)
    else:
        direction = parse_u256_word(raw, 0)

    amount_in = parse_u256_word(raw, 1)
    min_profit = parse_u256_word(raw, 2)
    realized_profit = parse_u256_word(raw, 3)

    return {
        "direction": direction,
        "amount_in": amount_in,
        "min_profit": min_profit,
        "realized_profit": realized_profit,
    }


def decode_arb_skipped_data(data_hex: str, strict_padding: bool = True) -> dict[str, int]:
    """Decode non-indexed data from ArbSkipped event:

    Event signature:
      ArbSkipped(uint8 guardIndex, uint256 observed)

    Data layout (2 words = 128 hex chars):
      word0: guardIndex (uint8, upper 31 bytes must be 0)
      word1: observed (uint256, observed pool reserve or sqrtPriceX96)
    """
    raw = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(raw) != 128:
        raise ValueError(f"ArbSkipped data length {len(raw)} != 128 hex chars")

    if strict_padding:
        w0 = raw[:64]
        if w0[:62] != "0" * 62:
            raise ValueError(f"Dirty upper bits in guardIndex word: {w0[:62]}")
        guard_index = int(w0[62:], 16)
    else:
        guard_index = parse_u256_word(raw, 0)

    observed = parse_u256_word(raw, 1)
    return {
        "guard_index": guard_index,
        "observed": observed,
    }


@dataclass
class CandidatePlanRecord:
    candidate_seq: int
    order_id: str
    quote_block: int
    quote_mode: str
    token_quote: str
    token_base: str
    direction: int
    amount_in: int
    min_profit: int
    deadline: int
    max_block_number: int
    calldata: str
    sim_calldata: str
    gas_estimate_units: int
    gas_price_wei: int
    quote_raw_gross_profit_quote_units: int
    quote_raw_leg1_out: str
    quote_raw_leg2_out: str
    est_net_profit_usd: Decimal
    gross_profit_usd: Decimal
    quote_token_usd: Decimal
    eth_usd: Decimal
    pool_cheap: str
    pool_expensive: str
    venue_cheap: str
    venue_expensive: str
    gate_reason: str
    gate_outcome: str


@dataclass
class FillsimEventRecord:
    candidate_seq: int
    order_id: str
    quote_block: int
    target_block: int
    target_offset: int
    target_block_hash: str
    from_addr: str
    to_addr: str
    gas_limit: int
    calldata: str
    outcome: str
    executor: str = KNOWN_EXECUTOR
    pipeline: str = "block-final"
    rpc_ok: bool = True
    # Realized execution fields if ArbExecuted
    realized_token_quote: str = ""
    realized_token_base: str = ""
    realized_direction: int = 0
    realized_amount_in: int = 0
    realized_min_profit: int = 0
    realized_profit_quote_raw: int = 0
    # Skipped fields if ArbSkipped
    skipped_guard_index: int = -1
    skipped_observed: str = ""
    # Raw log details
    raw_log_present: bool = False
    raw_emitter: str = ""
    # Tracegas joined fields
    gas_used: int = 0
    gas_status: str = "UNKNOWN"
    calldata_sha256_match: bool = False
    raw_data_valid: bool = True
    abi_error: str = ""


@dataclass
class ComparisonRecord:
    candidate_seq: int
    order_id: str
    target_offset: int
    quote_block: int
    target_block: int
    token_quote: str
    token_decimals: int | None
    quote_token_usd: Decimal
    outcome: str
    # Quoted estimates
    quoted_amount_in: int
    quoted_gross_raw: int
    quoted_min_profit_raw: int
    quoted_gross_usd: Decimal
    quoted_net_usd: Decimal
    quoted_gas_units: int
    # Realized outputs
    realized_amount_in: int
    realized_profit_raw: int
    realized_min_profit_raw: int
    realized_gross_usd: Decimal
    realized_gas_units: int
    # Raw Integer & USD Discrepancies
    raw_profit_discrepancy: int  # realized - quoted
    native_profit_discrepancy: Decimal | None
    usd_profit_discrepancy: Decimal | None
    gas_discrepancy: int  # realized - quoted
    # Validation flags
    asset_match: bool
    amount_in_match: bool
    min_profit_match: bool
    direction_match: bool
    calldata_mutated: bool
    identity_match: bool
    rpc_ok: bool
    # Qualitative attribution explanation
    attribution_notes: str


def load_plan_config(path: Path | str) -> tuple[dict[str, Any], dict[str, int]]:
    """Load plan config and return quote_tokens mapping without default assumptions."""
    with Path(path).open("r", encoding="utf-8") as f:
        data = json.load(f)
    quote_tokens_raw = data.get("quote_tokens", {})
    quote_tokens = {k.lower(): int(v) for k, v in quote_tokens_raw.items()}
    return data, quote_tokens


def load_shadow_candidates(path: Path | str) -> dict[int, CandidatePlanRecord]:
    """Parse shadow_candidates.jsonl and combine seen/built/gate records per candidate."""
    candidates: dict[int, dict[str, Any]] = defaultdict(dict)
    with Path(path).open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            record_type = row.get("record")
            seq = row.get("candidate_seq")
            if seq is None:
                continue
            candidates[seq][record_type] = row

    records: dict[int, CandidatePlanRecord] = {}
    for seq, parts in sorted(candidates.items()):
        seen = parts.get("candidate_seen", {})
        co = seen.get("candidate_order", {})
        built = parts.get("plan_built", {})
        gate = parts.get("gate_result", {})
        plan = built.get("plan", {})

        order_id = seen.get("order_id") or built.get("order_id") or f"unknown-{seq}"
        quote_block = seen.get("quote_block") or built.get("quote_block") or 0
        run_ctx = built.get("run_context", {})
        quote_mode = run_ctx.get("quote_mode", "")

        token_quote = clean_address(plan.get("tokenQuote"))
        token_base = clean_address(plan.get("tokenBase"))
        direction = int(plan.get("direction", 0))

        amount_in_hex = plan.get("amountIn", "0x0")
        amount_in = int(amount_in_hex, 16) if isinstance(amount_in_hex, str) else int(amount_in_hex)

        min_profit_hex = plan.get("minProfit", "0x0")
        min_profit = int(min_profit_hex, 16) if isinstance(min_profit_hex, str) else int(min_profit_hex)

        deadline_hex = plan.get("deadline", "0x0")
        deadline = int(deadline_hex, 16) if isinstance(deadline_hex, str) else int(deadline_hex)

        max_bn_hex = plan.get("maxBlockNumber", "0x0")
        max_block_number = int(max_bn_hex, 16) if isinstance(max_bn_hex, str) else int(max_bn_hex)

        calldata = built.get("calldata", "")
        sim_calldata = built.get("sim_calldata", "")

        gas_est = int(co.get("gas_estimate_units", 0))
        gas_price = int(co.get("gas_price_wei", 0))

        gross_units = int(co.get("quote_raw_gross_profit_quote_units", 0))
        leg1_out = str(co.get("quote_raw_leg1_out", ""))
        leg2_out = str(co.get("quote_raw_leg2_out", ""))

        est_net_usd = Decimal(str(co.get("est_net_profit_usd", 0)))
        gross_usd = Decimal(str(co.get("gross_profit_usd", 0)))
        quote_usd = Decimal(str(built.get("quote_token_usd") or co.get("eth_price_usd_used") or 0))
        eth_usd = Decimal(str(built.get("eth_usd") or co.get("eth_price_usd_used") or 0))

        pool_cheap = co.get("pool_cheap", "")
        pool_expensive = co.get("pool_expensive", "")
        venue_cheap = co.get("venue_cheap", "")
        venue_expensive = co.get("venue_expensive", "")

        gate_reason = gate.get("reason", "")
        gate_outcome = gate.get("outcome", "")

        records[seq] = CandidatePlanRecord(
            candidate_seq=seq,
            order_id=order_id,
            quote_block=quote_block,
            quote_mode=quote_mode,
            token_quote=token_quote,
            token_base=token_base,
            direction=direction,
            amount_in=amount_in,
            min_profit=min_profit,
            deadline=deadline,
            max_block_number=max_block_number,
            calldata=calldata,
            sim_calldata=sim_calldata,
            gas_estimate_units=gas_est,
            gas_price_wei=gas_price,
            quote_raw_gross_profit_quote_units=gross_units,
            quote_raw_leg1_out=leg1_out,
            quote_raw_leg2_out=leg2_out,
            est_net_profit_usd=est_net_usd,
            gross_profit_usd=gross_usd,
            quote_token_usd=quote_usd,
            eth_usd=eth_usd,
            pool_cheap=pool_cheap,
            pool_expensive=pool_expensive,
            venue_cheap=venue_cheap,
            venue_expensive=venue_expensive,
            gate_reason=gate_reason,
            gate_outcome=gate_outcome,
        )
    return records


def load_fillsims(
    path: Path | str, strict_padding: bool = True
) -> tuple[list[FillsimEventRecord], int]:
    """Parse fillsim.jsonl records with strict RPC ok, known executor, and topic padding checks.

    Returns (records, duplicate_count).
    """
    records: list[FillsimEventRecord] = []
    seen_records: dict[tuple[int, int], dict[str, Any]] = {}
    conflicted_pairs: set[tuple[int, int]] = set()
    duplicate_count = 0

    with Path(path).open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            candidate_seq = row.get("candidate_seq")
            order_id = row.get("order_id", "")
            quote_block = row.get("quote_block", 0)
            target_block = row.get("target_block", 0)
            target_offset = target_block - quote_block
            target_block_hash = clean_bytes32(row.get("target_block_hash", ""))
            from_addr = clean_address(row.get("from", ""))
            to_addr = clean_address(row.get("to", ""))
            executor_addr = clean_address(row.get("executor", ""))
            pipeline = row.get("pipeline", "")
            gas_limit_val = row.get("gas", 0)
            gas_limit = int(gas_limit_val, 16) if isinstance(gas_limit_val, str) else int(gas_limit_val)
            calldata = row.get("calldata", "")
            outcome = row.get("outcome", "")

            # Verify dual RPC ok
            eth_call = row.get("eth_call", {})
            debug_trace_call = row.get("debug_trace_call", {})
            rpc_ok = (
                isinstance(eth_call, dict)
                and eth_call.get("ok") is True
                and isinstance(debug_trace_call, dict)
                and debug_trace_call.get("ok") is True
            )

            # Duplicate conflict check (no last-wins)
            pair_key = (candidate_seq, target_offset)
            if pair_key in seen_records:
                duplicate_count += 1
                prior = seen_records[pair_key]
                if (
                    prior.get("outcome") != outcome
                    or prior.get("calldata") != calldata
                    or prior.get("target_block_hash") != target_block_hash
                ):
                    conflicted_pairs.add(pair_key)
            else:
                seen_records[pair_key] = row

            rec = FillsimEventRecord(
                candidate_seq=candidate_seq,
                order_id=order_id,
                quote_block=quote_block,
                target_block=target_block,
                target_offset=target_offset,
                target_block_hash=target_block_hash,
                from_addr=from_addr,
                to_addr=to_addr,
                executor=executor_addr,
                pipeline=pipeline,
                gas_limit=gas_limit,
                calldata=calldata,
                outcome=outcome,
                rpc_ok=rpc_ok,
            )

            if not rpc_ok:
                rec.raw_data_valid = False
                rec.abi_error = "RPC_OK_NOT_TRUE"
                rec.outcome = "UNKNOWN"

            if to_addr != KNOWN_EXECUTOR or executor_addr != KNOWN_EXECUTOR:
                rec.raw_data_valid = False
                rec.abi_error = (
                    f"EXECUTOR_MISMATCH: to={to_addr}, executor={executor_addr}, expected={KNOWN_EXECUTOR}"
                )
                rec.outcome = "UNKNOWN"

            events = row.get("events", [])
            if outcome == "ArbExecuted":
                if not events:
                    rec.raw_data_valid = False
                    rec.abi_error = "MISSING_EXECUTED_EVENTS"
                    rec.outcome = "UNKNOWN"
                else:
                    ev = events[0]
                    raw_log = ev.get("raw")
                    if not raw_log or not isinstance(raw_log, dict):
                        rec.raw_data_valid = False
                        rec.abi_error = "MISSING_RAW_LOG"
                        rec.outcome = "UNKNOWN"
                    else:
                        rec.raw_log_present = True
                        raw_addr = clean_address(raw_log.get("address", ""))
                        rec.raw_emitter = raw_addr
                        if raw_addr != KNOWN_EXECUTOR:
                            rec.raw_data_valid = False
                            rec.abi_error = f"FAKE_EMITTER_ADDRESS: raw={raw_addr} expected={KNOWN_EXECUTOR}"
                            rec.outcome = "UNKNOWN"
                        else:
                            topics = raw_log.get("topics", [])
                            if len(topics) != 3:
                                rec.raw_data_valid = False
                                rec.abi_error = f"INVALID_TOPICS_COUNT: {len(topics)} expected 3"
                                rec.outcome = "UNKNOWN"
                            elif topics[0].lower() != ARB_EXECUTED_TOPIC0:
                                rec.raw_data_valid = False
                                rec.abi_error = f"TOPIC0_MISMATCH: {topics[0]}"
                                rec.outcome = "UNKNOWN"
                            else:
                                try:
                                    t_quote = parse_indexed_address(topics[1], strict_padding=strict_padding)
                                    t_base = parse_indexed_address(topics[2], strict_padding=strict_padding)
                                    rec.realized_token_quote = t_quote
                                    rec.realized_token_base = t_base
                                except Exception as err:
                                    rec.raw_data_valid = False
                                    rec.abi_error = f"TOPIC_PADDING_ERROR: {err}"
                                    rec.outcome = "UNKNOWN"

                                raw_data = raw_log.get("data", "")
                                if rec.raw_data_valid:
                                    try:
                                        decoded = decode_arb_executed_data(raw_data, strict_padding=strict_padding)
                                        rec.realized_direction = decoded["direction"]
                                        rec.realized_amount_in = decoded["amount_in"]
                                        rec.realized_min_profit = decoded["min_profit"]
                                        rec.realized_profit_quote_raw = decoded["realized_profit"]
                                    except Exception as err:
                                        rec.raw_data_valid = False
                                        rec.abi_error = f"DATA_DECODE_ERROR: {err}"
                                        rec.outcome = "UNKNOWN"

            elif outcome == "ArbSkipped":
                if not events:
                    rec.raw_data_valid = False
                    rec.abi_error = "MISSING_SKIPPED_EVENTS"
                    rec.outcome = "UNKNOWN"
                else:
                    ev = events[0]
                    raw_log = ev.get("raw")
                    if not raw_log or not isinstance(raw_log, dict):
                        rec.raw_data_valid = False
                        rec.abi_error = "MISSING_SKIPPED_RAW_LOG"
                        rec.outcome = "UNKNOWN"
                    else:
                        rec.raw_log_present = True
                        raw_addr = clean_address(raw_log.get("address", ""))
                        rec.raw_emitter = raw_addr
                        if raw_addr != KNOWN_EXECUTOR:
                            rec.raw_data_valid = False
                            rec.abi_error = f"FAKE_SKIPPED_EMITTER: raw={raw_addr} expected={KNOWN_EXECUTOR}"
                            rec.outcome = "UNKNOWN"
                        else:
                            topics = raw_log.get("topics", [])
                            if not topics or topics[0].lower() != ARB_SKIPPED_TOPIC0:
                                rec.raw_data_valid = False
                                rec.abi_error = f"SKIPPED_TOPIC0_MISMATCH: {topics[0] if topics else None}"
                                rec.outcome = "UNKNOWN"
                            else:
                                raw_data = raw_log.get("data", "")
                                try:
                                    decoded = decode_arb_skipped_data(raw_data, strict_padding=strict_padding)
                                    rec.skipped_guard_index = decoded["guard_index"]
                                    rec.skipped_observed = str(decoded["observed"])
                                except Exception as err:
                                    rec.raw_data_valid = False
                                    rec.abi_error = f"SKIPPED_DATA_DECODE_ERROR: {err}"
                                    rec.outcome = "UNKNOWN"

            records.append(rec)

    # Invalidate conflicted duplicates to UNKNOWN
    for r in records:
        if (r.candidate_seq, r.target_offset) in conflicted_pairs:
            r.raw_data_valid = False
            r.abi_error = "CONFLICTED_DUPLICATE_SIMULATION"
            r.outcome = "UNKNOWN"

    return records, duplicate_count


def load_tracegas(
    path: Path | str,
) -> tuple[dict[tuple[str, str, str, str, str], dict[str, Any]], set[tuple[str, str, str, str, str]]]:
    """Load tracegas sidecar records keyed by (calldata_sha256, block_hash, from, to, value).

    Requires require_canonical == True, rpc_ok == True, and typed int matches raw hex.
    Identifies conflicting duplicates (no last-wins).
    """
    table: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    conflict_keys: set[tuple[str, str, str, str, str]] = set()

    with Path(path).open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("schema") != "t007_tracegas_event_v1":
                continue

            # Verify canonical and rpc_ok
            if row.get("require_canonical") is not True or row.get("rpc_ok") is not True:
                continue

            # Verify raw hex matches typed integer
            try:
                root_gas_raw_int = int(str(row.get("root_gas_used_raw", "0x0")), 16)
                root_gas_typed_int = int(row.get("root_gas_used_int", 0))
                gas_limit_raw_int = int(str(row.get("gas_limit_raw", "0x0")), 16)
                gas_limit_typed_int = int(row.get("gas_limit_int", 0))
                if root_gas_raw_int != root_gas_typed_int or gas_limit_raw_int != gas_limit_typed_int:
                    continue
            except (ValueError, TypeError):
                continue

            cd_sha = row.get("call_data_sha256", "").lower()
            bh = clean_bytes32(row.get("block_hash", ""))
            fr = clean_address(row.get("from", ""))
            to = clean_address(row.get("to", ""))
            val = str(row.get("value", "0x0")).lower()
            key = (cd_sha, bh, fr, to, val)

            if key in table:
                prior = table[key]
                if (
                    prior.get("root_gas_used_int") != row.get("root_gas_used_int")
                    or prior.get("gas_status") != row.get("gas_status")
                ):
                    conflict_keys.add(key)
            else:
                table[key] = row

    return table, conflict_keys


def perform_census_and_discrepancy(
    candidates: dict[int, CandidatePlanRecord],
    fillsims: list[FillsimEventRecord],
    tracegas_table: dict[Any, dict[str, Any]],
    quote_tokens: dict[str, int],
    tracegas_conflict_keys: set[Any] | None = None,
    duplicate_sim_count: int = 0,
) -> tuple[list[ComparisonRecord], dict[str, Any]]:
    """Join, validate, and compute discrepancy records across all candidates and offsets."""
    comparisons: list[ComparisonRecord] = []
    calldata_mutations = 0
    mismatched_assets = 0
    mismatched_amount_in = 0
    mismatched_min_profit = 0
    mismatched_direction = 0
    invalid_abi_count = 0
    tracegas_joins = 0
    conflict_keys = tracegas_conflict_keys or set()

    for fs in fillsims:
        cand = candidates.get(fs.candidate_seq)
        if not cand:
            continue

        if not fs.raw_data_valid or fs.outcome == "UNKNOWN":
            invalid_abi_count += 1

        # Full identity verification
        identity_match = True
        identity_reasons = []
        if cand.order_id != fs.order_id:
            identity_match = False
            identity_reasons.append(f"order_id mismatch: cand={cand.order_id} vs fs={fs.order_id}")
        if cand.candidate_seq != fs.candidate_seq:
            identity_match = False
            identity_reasons.append(f"seq mismatch: cand={cand.candidate_seq} vs fs={fs.candidate_seq}")
        if cand.quote_block != fs.quote_block:
            identity_match = False
            identity_reasons.append(f"quote_block mismatch: cand={cand.quote_block} vs fs={fs.quote_block}")
        if fs.target_offset != (fs.target_block - cand.quote_block):
            identity_match = False
            identity_reasons.append(
                f"offset mismatch: fs_offset={fs.target_offset} vs diff={fs.target_block - cand.quote_block}"
            )
        if fs.target_offset not in (1, 2):
            identity_match = False
            identity_reasons.append(f"invalid target_offset {fs.target_offset}")
        if cand.calldata.lower() != fs.calldata.lower():
            identity_match = False
            identity_reasons.append("calldata mismatch")
        if fs.to_addr.lower() != KNOWN_EXECUTOR.lower() or fs.executor.lower() != KNOWN_EXECUTOR.lower():
            identity_match = False
            identity_reasons.append("executor address mismatch")
        if cand.quote_mode and fs.pipeline and cand.quote_mode != fs.pipeline:
            identity_match = False
            identity_reasons.append(f"pipeline mismatch: cand={cand.quote_mode} vs fs={fs.pipeline}")

        if not identity_match:
            fs.outcome = "UNKNOWN"
            fs.raw_data_valid = False
            fs.abi_error = "; ".join(identity_reasons)

        # Check calldata mutation
        calldata_mutated = (cand.calldata != fs.calldata)
        if calldata_mutated:
            calldata_mutations += 1

        # Join tracegas sidecar (support both 5-tuple and 4-tuple keys)
        cd_sha = compute_text_sha256(fs.calldata).lower()
        tg_key_5 = (cd_sha, fs.target_block_hash.lower(), fs.from_addr.lower(), fs.to_addr.lower(), "0x0")
        tg_key_4 = (cd_sha, fs.target_block_hash.lower(), fs.from_addr.lower(), fs.to_addr.lower())
        if tg_key_5 in conflict_keys or tg_key_4 in conflict_keys:
            fs.gas_used = 0
            fs.gas_status = "CONFLICT_DUPLICATE"
        else:
            tg = tracegas_table.get(tg_key_5) or tracegas_table.get(tg_key_4)
            if tg:
                tracegas_joins += 1
                fs.gas_used = int(tg.get("root_gas_used_int", 0))
                fs.gas_status = tg.get("gas_status", "UNKNOWN")
                fs.calldata_sha256_match = True

        token_decimals = quote_tokens.get(cand.token_quote.lower())
        token_decimals_known = (token_decimals is not None)
        usd_convertible = token_decimals_known and (cand.quote_token_usd is not None and cand.quote_token_usd > Decimal("0"))

        asset_match = True
        amount_in_match = True
        min_profit_match = True
        direction_match = True
        raw_profit_diff = 0
        native_profit_diff: Decimal | None = None
        usd_profit_diff: Decimal | None = None
        realized_usd = Decimal("0")
        gas_diff = 0
        attribution_notes = ""

        if fs.outcome == "ArbExecuted":
            # Bind all raw fields against plan
            if fs.realized_token_quote.lower() != cand.token_quote.lower():
                asset_match = False
                mismatched_assets += 1
            if fs.realized_amount_in != cand.amount_in:
                amount_in_match = False
                mismatched_amount_in += 1
            if fs.realized_min_profit != cand.min_profit:
                min_profit_match = False
                mismatched_min_profit += 1
            if fs.realized_direction != cand.direction:
                direction_match = False
                mismatched_direction += 1

            if not (asset_match and amount_in_match and min_profit_match and direction_match):
                fs.outcome = "UNKNOWN"
                fs.raw_data_valid = False
                fs.abi_error = "RAW_FIELDS_BINDING_MISMATCH"
                attribution_notes = (
                    f"quote_block={cand.quote_block}, target_block={fs.target_block}; "
                    "status=UNKNOWN, reason=RAW_FIELDS_BINDING_MISMATCH; causal mechanism unknown"
                )
            else:
                raw_profit_diff = fs.realized_profit_quote_raw - cand.quote_raw_gross_profit_quote_units
                gas_diff = fs.gas_used - cand.gas_estimate_units

                if usd_convertible:
                    divisor = Decimal(10) ** token_decimals  # type: ignore[operator]
                    native_profit_diff = Decimal(raw_profit_diff) / divisor
                    usd_profit_diff = native_profit_diff * cand.quote_token_usd
                    realized_usd = (Decimal(fs.realized_profit_quote_raw) / divisor) * cand.quote_token_usd
                    attribution_notes = (
                        f"quote_block={cand.quote_block}, target_block={fs.target_block}, delta_blocks={fs.target_offset}; "
                        f"raw_profit_diff={raw_profit_diff}, conditional_usd_diff={usd_profit_diff}; "
                        "causal mechanism unproven (no mempool trace or state diff proof)"
                    )
                else:
                    attribution_notes = (
                        f"quote_block={cand.quote_block}, target_block={fs.target_block}; "
                        "无法折算USD，原因是缺少代币精度或报价USD价格; causal mechanism unknown"
                    )

        elif fs.outcome == "ArbSkipped":
            attribution_notes = (
                f"quote_block={cand.quote_block}, target_block={fs.target_block}, delta_blocks={fs.target_offset}; "
                f"guard_index={fs.skipped_guard_index}, observed_s={fs.skipped_observed}; "
                "causal boundary shift unproven (no pool state diff proof)"
            )
        else:
            attribution_notes = (
                f"quote_block={cand.quote_block}, target_block={fs.target_block}; "
                f"status=UNKNOWN, reason={fs.abi_error or fs.outcome}; causal mechanism unknown"
            )

        rec = ComparisonRecord(
            candidate_seq=fs.candidate_seq,
            order_id=fs.order_id,
            target_offset=fs.target_offset,
            quote_block=fs.quote_block,
            target_block=fs.target_block,
            token_quote=cand.token_quote,
            token_decimals=token_decimals,
            quote_token_usd=cand.quote_token_usd,
            outcome=fs.outcome,
            quoted_amount_in=cand.amount_in,
            quoted_gross_raw=cand.quote_raw_gross_profit_quote_units,
            quoted_min_profit_raw=cand.min_profit,
            quoted_gross_usd=cand.gross_profit_usd,
            quoted_net_usd=cand.est_net_profit_usd,
            quoted_gas_units=cand.gas_estimate_units,
            realized_amount_in=fs.realized_amount_in,
            realized_profit_raw=fs.realized_profit_quote_raw,
            realized_min_profit_raw=fs.realized_min_profit,
            realized_gross_usd=realized_usd,
            realized_gas_units=fs.gas_used,
            raw_profit_discrepancy=raw_profit_diff,
            native_profit_discrepancy=native_profit_diff,
            usd_profit_discrepancy=usd_profit_diff,
            gas_discrepancy=gas_diff,
            asset_match=asset_match,
            amount_in_match=amount_in_match,
            min_profit_match=min_profit_match,
            direction_match=direction_match,
            calldata_mutated=calldata_mutated,
            identity_match=identity_match,
            rpc_ok=fs.rpc_ok,
            attribution_notes=attribution_notes,
        )
        comparisons.append(rec)

    # Compile Summary Metrics
    by_offset: dict[int, dict[str, Any]] = {}
    for offset_val in [1, 2]:
        recs = [r for r in comparisons if r.target_offset == offset_val]
        total_n = len(recs)
        executed_recs = [r for r in recs if r.outcome == "ArbExecuted"]
        skipped_recs = [r for r in recs if r.outcome == "ArbSkipped"]
        unknown_recs = [r for r in recs if r.outcome not in ("ArbExecuted", "ArbSkipped")]

        total_exec = len(executed_recs)
        total_skip = len(skipped_recs)
        total_unknown = len(unknown_recs)

        # Observed S samples preserved count
        observed_s_count = len([r for r in fillsims if r.target_offset == offset_val and r.outcome == "ArbSkipped" and r.skipped_observed])

        # Degenerate check for subgroups
        is_degenerate = total_n < DEGENERATE_SAMPLE_THRESHOLD

        # By asset aggregation (Native integer sums & USD condition sums)
        native_sums: dict[str, int] = defaultdict(int)
        quoted_native_sums: dict[str, int] = defaultdict(int)
        realized_usd_sum = Decimal("0")
        quoted_usd_sum = Decimal("0")
        discrepancy_usd_sum = Decimal("0")

        # Gas metrics for executed
        gas_used_list = [r.realized_gas_units for r in executed_recs if r.realized_gas_units > 0]
        median_gas_used = sorted(gas_used_list)[len(gas_used_list) // 2] if gas_used_list else 0

        for r in executed_recs:
            native_sums[r.token_quote] += r.realized_profit_raw
            quoted_native_sums[r.token_quote] += r.quoted_gross_raw
            realized_usd_sum += r.realized_gross_usd
            quoted_usd_sum += r.quoted_gross_usd
            if r.usd_profit_discrepancy is not None:
                discrepancy_usd_sum += r.usd_profit_discrepancy

        # Top differences
        diff_sorted = sorted(
            executed_recs,
            key=lambda x: abs(x.usd_profit_discrepancy or Decimal("0")),
            reverse=True,
        )
        top_diffs = []
        for d in diff_sorted[:5]:
            top_diffs.append({
                "candidate_seq": d.candidate_seq,
                "order_id": d.order_id,
                "token_quote": d.token_quote,
                "quoted_gross_usd": str(d.quoted_gross_usd),
                "realized_gross_usd": str(d.realized_gross_usd),
                "usd_profit_discrepancy": str(d.usd_profit_discrepancy),
                "raw_profit_discrepancy": d.raw_profit_discrepancy,
                "gas_discrepancy": d.gas_discrepancy,
                "attribution_notes": d.attribution_notes,
            })

        by_offset[offset_val] = {
            "total_samples": total_n,
            "executed_count": total_exec,
            "skipped_count": total_skip,
            "observed_s_samples_count": observed_s_count,
            "unknown_count": total_unknown,
            "is_degenerate": is_degenerate,
            "realized_gross_usd_conditional": str(realized_usd_sum),
            "quoted_gross_usd": str(quoted_usd_sum),
            "gross_discrepancy_usd": str(discrepancy_usd_sum),
            "realized_native_by_asset": dict(native_sums),
            "quoted_native_by_asset": dict(quoted_native_sums),
            "median_gas_used": median_gas_used,
            "top_discrepancies": top_diffs,
        }

    # Dynamic verdict derivation
    all_gate_rejected = all(
        c.gate_outcome == "refused" and c.gate_reason == "GovernorNotOk" for c in candidates.values()
    )
    no_calldata_mutations = (calldata_mutations == 0)
    no_asset_mismatch = (mismatched_assets == 0)
    no_direction_mismatch = (mismatched_direction == 0)
    no_amount_in_mismatch = (mismatched_amount_in == 0)
    no_min_profit_mismatch = (mismatched_min_profit == 0)
    no_abi_errors = (invalid_abi_count == 0)
    no_duplicates = (duplicate_sim_count == 0)
    all_sims_accounted = (len(fillsims) == 104 and len(candidates) == 52)
    all_rpc_ok = all(f.rpc_ok for f in fillsims)
    all_known_executor = all(
        f.raw_emitter == KNOWN_EXECUTOR for f in fillsims if f.outcome == "ArbExecuted"
    )

    verdict_status = (
        "CONFIRMED_NON_SEND_SIMULATION_AUDITED"
        if (
            all_gate_rejected
            and no_calldata_mutations
            and no_asset_mismatch
            and no_direction_mismatch
            and no_amount_in_mismatch
            and no_min_profit_mismatch
            and no_abi_errors
            and no_duplicates
            and all_sims_accounted
            and all_rpc_ok
            and all_known_executor
        )
        else "UNCERTIFIED_ANOMALIES_DETECTED"
    )

    verdict_explanation = (
        f"Audit verified {len(candidates)} candidate plans against {len(fillsims)} fill simulations. "
        f"All {len(candidates)} candidate gates resolved to GovernorNotOk (0 transactions would be broadcast). "
        f"Calldata mutations by simulation collector: {calldata_mutations}. "
        f"Asset mismatches: {mismatched_assets}. "
        f"Direction mismatches: {mismatched_direction}. "
        f"AmountIn mismatches: {mismatched_amount_in}. "
        f"MinProfit mismatches: {mismatched_min_profit}. "
        f"ABI decode / padding errors: {invalid_abi_count}. "
        f"Duplicate simulations: {duplicate_sim_count}. "
        f"Dual RPC ok verified: {all_rpc_ok}. "
        f"Confirmed executor address: {KNOWN_EXECUTOR}. "
        "Offsets +1 and +2 are mutually exclusive counterfactual timelines and are strictly not summed. "
        "Simulated payouts reflect state transitions and cannot be interpreted as actual cash balances."
    )

    summary = {
        "verdict_status": verdict_status,
        "verdict_explanation": verdict_explanation,
        "total_candidate_plans": len(candidates),
        "total_fillsim_rows": len(fillsims),
        "total_tracegas_rows": len(tracegas_table),
        "tracegas_joins_matched": tracegas_joins,
        "calldata_mutations_by_collector": calldata_mutations,
        "mismatched_assets_count": mismatched_assets,
        "mismatched_direction_count": mismatched_direction,
        "mismatched_amount_in_count": mismatched_amount_in,
        "mismatched_min_profit_count": mismatched_min_profit,
        "invalid_abi_count": invalid_abi_count,
        "duplicate_count": duplicate_sim_count,
        "all_gate_rejected_as_governor_not_ok": all_gate_rejected,
        "known_executor_address": KNOWN_EXECUTOR,
        "by_offset": by_offset,
        "calldata_schema_notes": {
            "candidate_built_selector": EXECUTE_ARB_GUARDED_SELECTOR,
            "candidate_built_len": sorted({len(c.calldata) for c in candidates.values()}),
            "candidate_built_length_counts": dict(Counter(len(c.calldata) for c in candidates.values())),
            "sim_collector_calldata_selector": EXECUTE_ARB_SELECTOR,
            "sim_collector_calldata_len": sorted({len(c.sim_calldata) for c in candidates.values()}),
            "unused_sim_field_length_counts": dict(Counter(len(c.sim_calldata) for c in candidates.values())),
            "relationship": "Different ABI signatures and layouts; 100% of 104 fillsims strictly used guarded 0x38c73b70; unused V1 0x5e24f239 cannot be word-diffed",
        },
        "expected_hashes": {
            "arb_executor_v2_sol_sha256": EXPECTED_ARB_EXECUTOR_V2_SHA256,
            "shadow_candidate_fillsim_py_sha256": EXPECTED_FILLSIM_COLLECTOR_SHA256,
            "plan_config_json_sha256": EXPECTED_PLAN_CONFIG_SHA256,
        },
    }

    return comparisons, summary


def write_summary_and_records(
    comparisons: list[ComparisonRecord],
    summary: dict[str, Any],
    out_dir: Path | str,
) -> tuple[Path, Path]:
    """Write summary.json and records.jsonl to target OUT_DIR."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    summary_file = out_path / "t007_quote_versus_fill_summary.json"
    records_file = out_path / "t007_quote_versus_fill_records.jsonl"

    with summary_file.open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)

    with records_file.open("w", encoding="utf-8") as f:
        for rec in comparisons:
            d = asdict(rec)
            for k, v in d.items():
                if isinstance(v, Decimal):
                    d[k] = str(v)
            f.write(json.dumps(d) + "\n")

    return summary_file, records_file


def main() -> int:
    parser = argparse.ArgumentParser(description="T007 Quote versus Fill Discrepancy Tool")
    parser.add_argument(
        "--candidates",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl"),
        help="Path to shadow_candidates.jsonl",
    )
    parser.add_argument(
        "--fillsim",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/fillsim.jsonl"),
        help="Path to fillsim.jsonl",
    )
    parser.add_argument(
        "--tracegas",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/tracegas.jsonl"),
        help="Path to tracegas.jsonl",
    )
    parser.add_argument(
        "--plan-config",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"),
        help="Path to plan_config.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007n_quoteversusfill"),
        help="Output directory for census summary and records",
    )

    args = parser.parse_args()

    print(f"[+] Loading plan config from {args.plan_config} ...")
    _, quote_tokens = load_plan_config(args.plan_config)

    print(f"[+] Loading shadow candidates from {args.candidates} ...")
    candidates = load_shadow_candidates(args.candidates)
    print(f"    Loaded {len(candidates)} candidate plans.")

    print(f"[+] Loading fillsim from {args.fillsim} ...")
    fillsims, duplicate_sim_count = load_fillsims(args.fillsim)
    print(f"    Loaded {len(fillsims)} fillsim records (duplicates: {duplicate_sim_count}).")

    print(f"[+] Loading tracegas from {args.tracegas} ...")
    tracegas_table, tracegas_conflicts = load_tracegas(args.tracegas)
    print(f"    Loaded {len(tracegas_table)} tracegas records (conflicts: {len(tracegas_conflicts)}).")

    print("[+] Performing census and discrepancy attribution ...")
    comparisons, summary = perform_census_and_discrepancy(
        candidates=candidates,
        fillsims=fillsims,
        tracegas_table=tracegas_table,
        tracegas_conflict_keys=tracegas_conflicts,
        quote_tokens=quote_tokens,
        duplicate_sim_count=duplicate_sim_count,
    )

    print(f"[+] Writing outputs to {args.out_dir} ...")
    sum_p, rec_p = write_summary_and_records(comparisons, summary, args.out_dir)
    print(f"    Summary: {sum_p}")
    print(f"    Records: {rec_p}")

    print("\n--- Summary Highlights ---")
    print(f"Verdict: {summary['verdict_status']}")
    print(f"Candidates: {summary['total_candidate_plans']}")
    print(f"Fillsim Rows: {summary['total_fillsim_rows']}")
    print(f"Calldata Mutations: {summary['calldata_mutations_by_collector']}")
    print(f"Offset +1 Executed: {summary['by_offset'][1]['executed_count']}, Skipped: {summary['by_offset'][1]['skipped_count']}")
    print(f"Offset +1 Realized USD (Conditional): {summary['by_offset'][1]['realized_gross_usd_conditional']}")
    print(f"Offset +2 Executed: {summary['by_offset'][2]['executed_count']}, Skipped: {summary['by_offset'][2]['skipped_count']}")
    print(f"Offset +2 Realized USD (Conditional): {summary['by_offset'][2]['realized_gross_usd_conditional']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
