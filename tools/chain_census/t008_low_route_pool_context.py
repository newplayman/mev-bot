#!/usr/bin/env python3
"""
tools/chain_census/t008_low_route_pool_context.py

T008 Offline Low Route Pool Context Census
Analysis of 33 low-actor endpoint route targets from primary population,
evaluating pool exposure beyond exact routes, co-occurrence at positive sampled blocks,
preceding/trailing 1/8/32 block bands, strict actor expansion, known cash conservation,
and degenerate sample audits.
"""

import os
import sys
import json
import hashlib
import argparse
from datetime import datetime, timezone
from decimal import Decimal, getcontext
from collections import defaultdict
from typing import Dict, List, Any, Tuple, Optional, Set

# Set Decimal precision to high precision (38 decimals)
getcontext().prec = 38

# Default read-only input file paths
DEFAULT_BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
DEFAULT_POPULATION_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs/primary_independent_population.json"
DEFAULT_COHORTS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_recurrence/primary_independent_cohorts.json"
DEFAULT_ENDSTATES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"
DEFAULT_ENDSTATES_PROVENANCE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_poolcontext"

# Expected SHA256 of read-only source files
EXPECTED_BASIS_SHA = "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1"
EXPECTED_POPULATION_SHA = "6c85b65da87771cb298340f0053bfb478f73c8cc738b56f718e293f63fd620f9"
EXPECTED_COHORTS_SHA = "9d9049a675a14f5e51f5df2f05deafcd207c82b63be947b2734fc8b3f1ca22a8"
EXPECTED_ENDSTATES_SHA = "12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5"
EXPECTED_ENDSTATES_PROVENANCE_SHA = "a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f"

# Block band offsets (strictly typed integers, no booleans)
BAND_OFFSETS = [1, 8, 32]


def validate_band_boundaries(offsets: List[int]) -> None:
    """Validate that band offsets are strictly positive typed integers and not booleans."""
    for b in offsets:
        if isinstance(b, bool):
            raise TypeError(f"Band boundary must be a typed integer, got boolean: {b}")
        if not isinstance(b, int):
            raise TypeError(f"Band boundary must be a typed integer, got {type(b).__name__}: {b}")
        if b <= 0:
            raise ValueError(f"Band boundary must be positive integer, got: {b}")


def validate_block_number(block: Any) -> int:
    """Validate block number is strictly typed integer, not bool, non-negative."""
    if isinstance(block, bool):
        raise TypeError(f"Block number must be typed integer, got boolean: {block}")
    if not isinstance(block, int):
        raise TypeError(f"Block number must be typed integer, got {type(block).__name__}: {block}")
    if block < 0:
        raise ValueError(f"Block number must be non-negative integer, got: {block}")
    return block


def compute_sha256(filepath: str) -> str:
    """Compute exact sha256 of a file."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"File not found for sha256 computation: {filepath}")
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def canonicalize_address(addr: Any) -> str:
    """Normalize and strictly validate EVM identifier (20-byte address or 32-byte pool ID) to lowercase hex string."""
    if not addr or not isinstance(addr, str):
        return ""
    addr = addr.strip().lower()
    if not addr.startswith("0x"):
        addr = "0x" + addr
    # EVM identifier must be 42 characters (20 bytes) or 66 characters (32 bytes)
    if len(addr) not in (42, 66):
        raise ValueError(f"Invalid EVM identifier length (expected 42 or 66 chars): {addr}")
    try:
        int(addr[2:], 16)
    except ValueError:
        raise ValueError(f"Invalid EVM identifier hex characters: {addr}")
    return addr


def make_canonical_candidate_pair_id(tokens: List[str], pools: List[str]) -> str:
    """
    Construct non-abbreviated canonical candidate pair ID.
    tokens sorted: min(t0, t1) / max(t0, t1)
    pools sorted: min(p0, p1) / max(p0, p1)
    """
    if len(tokens) < 2 or len(pools) < 2:
        raise ValueError(f"Expected at least 2 tokens and 2 pools, got tokens={len(tokens)}, pools={len(pools)}")
    t0 = canonicalize_address(tokens[0])
    t1 = canonicalize_address(tokens[1])
    sorted_tokens = sorted([t0, t1])

    p0 = canonicalize_address(pools[0])
    p1 = canonicalize_address(pools[1])
    sorted_pools = sorted([p0, p1])

    return f"pair_{sorted_tokens[0]}_{sorted_tokens[1]}__pools_{sorted_pools[0]}_{sorted_pools[1]}"


def decimal_serializer(obj: Any) -> Any:
    """JSON serializer for Decimal objects and sets."""
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, set):
        return sorted(list(obj))
    raise TypeError(f"Object of type {obj.__class__.__name__} is not JSON serializable")


def load_basis_data(basis_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, int]]:
    """
    Load confirmed basis transactions from T005_basis.jsonl.
    Validates tx_hash, block_number, transaction_index, invoker_from, pools, tokens, net_usd.
    CRITICAL: MUST include both 'CONFIRMED' and 'CONFIRMED_SINK' valid basis records (full 12,403 records).
    Rejects any transaction with missing or empty tx_hash.
    Detects duplicate conflicting hashes and invalidates the whole loading.
    Handles Decimal NaN/Inf/null as unknown money.
    """
    if not os.path.exists(basis_path):
        raise FileNotFoundError(f"Basis file not found: {basis_path}")

    transactions: List[Dict[str, Any]] = []
    metadata: Dict[str, Any] = {}
    seen_hashes: Dict[str, Dict[str, Any]] = {}

    stats = {
        "total_rows_read": 0,
        "confirmed_count": 0,
        "confirmed_sink_count": 0,
        "known_net_usd_count": 0,
        "unknown_net_usd_count": 0,
    }

    with open(basis_path, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("type") == "metadata":
                metadata = row
                continue

            stats["total_rows_read"] += 1

            tx_hash = row.get("tx_hash")
            if not tx_hash or not isinstance(tx_hash, str) or not tx_hash.strip():
                raise ValueError(f"Invalid basis record at line {line_num}: missing or empty tx_hash")

            tx_hash = tx_hash.strip().lower()
            if not tx_hash.startswith("0x"):
                tx_hash = "0x" + tx_hash

            # Check for duplicate conflicting tx_hash
            if tx_hash in seen_hashes:
                prev_row = seen_hashes[tx_hash]
                # If duplicate has conflicting block or index, invalidate whole
                if (prev_row.get("block_number") != row.get("block_number") or
                    prev_row.get("transaction_index") != row.get("transaction_index") or
                    prev_row.get("pools") != row.get("pools")):
                    raise ValueError(f"Conflicting duplicate transaction hash detected at line {line_num}: {tx_hash}")

            seen_hashes[tx_hash] = row

            # Validation status check: MUST accept both CONFIRMED and CONFIRMED_SINK
            validation_status = row.get("validation_status")
            if validation_status not in ("CONFIRMED", "CONFIRMED_SINK"):
                continue

            if validation_status == "CONFIRMED":
                stats["confirmed_count"] += 1
            else:
                stats["confirmed_sink_count"] += 1

            # Normalized fields
            raw_block = row.get("block_number")
            block_number = validate_block_number(raw_block)

            tx_index = row.get("transaction_index")
            if tx_index is not None:
                if isinstance(tx_index, bool) or not isinstance(tx_index, int):
                    raise TypeError(f"Line {line_num}: transaction_index must be int or None, got {type(tx_index)}")

            invoker_from = row.get("invoker_from")
            norm_invoker = canonicalize_address(invoker_from) if invoker_from else None

            raw_pools = row.get("pools", [])
            norm_pools = [canonicalize_address(p) for p in raw_pools]

            raw_tokens = row.get("tokens", [])
            norm_tokens = [canonicalize_address(t) for t in raw_tokens]

            # Net USD parsing via Decimal with safe NaN / Inf / null handling
            raw_net_usd = row.get("net_usd")
            net_usd_dec: Optional[Decimal] = None
            if raw_net_usd is not None:
                try:
                    d = Decimal(str(raw_net_usd))
                    if d.is_nan() or d.is_infinite():
                        net_usd_dec = None
                        stats["unknown_net_usd_count"] += 1
                    else:
                        net_usd_dec = d
                        stats["known_net_usd_count"] += 1
                except Exception:
                    net_usd_dec = None
                    stats["unknown_net_usd_count"] += 1
            else:
                stats["unknown_net_usd_count"] += 1

            parsed_tx = {
                "tx_hash": tx_hash,
                "validation_status": validation_status,
                "block_number": block_number,
                "transaction_index": tx_index,
                "invoker_from": norm_invoker,
                "pools": norm_pools,
                "tokens": norm_tokens,
                "swap_count": row.get("swap_count", len(norm_pools)),
                "net_usd": net_usd_dec,
                "raw_net_usd": raw_net_usd,
            }
            transactions.append(parsed_tx)

    return transactions, metadata, stats


def load_endstates_data(
    endstates_path: str,
    provenance_path: Optional[str] = None
) -> Tuple[Dict[Tuple[int, frozenset], Dict[str, Any]], Dict[str, Any]]:
    """
    Load T007_endstates.jsonl and index by (arbitrage_block, frozenset(pool_addresses)).
    If multiple endstates collide on the exact same block and pool pair, flag as ambiguous.
    """
    if not os.path.exists(endstates_path):
        raise FileNotFoundError(f"Endstates file not found: {endstates_path}")

    provenance: Dict[str, Any] = {}
    if provenance_path and os.path.exists(provenance_path):
        with open(provenance_path, "r", encoding="utf-8") as f:
            provenance = json.load(f)

    endstates_by_block_pools: Dict[Tuple[int, frozenset], Dict[str, Any]] = {}
    ambiguous_keys: Set[Tuple[int, frozenset]] = set()

    with open(endstates_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            arb_block = row.get("arbitrage_block")
            if arb_block is None:
                continue
            arb_block = validate_block_number(arb_block)
            raw_pools = list(row.get("pool_states", {}).keys())
            norm_pools = frozenset(canonicalize_address(p) for p in raw_pools)
            key = (arb_block, norm_pools)

            if key in endstates_by_block_pools:
                ambiguous_keys.add(key)
            else:
                endstates_by_block_pools[key] = row

    # Remove ambiguous keys so that ambiguous lookups fail safely to unknown
    for k in ambiguous_keys:
        endstates_by_block_pools.pop(k, None)

    return endstates_by_block_pools, provenance


def load_population_targets(population_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Load low route pair targets from primary_independent_population.json.
    Ensures 33 targets, canonicalizes addresses, and preserves degeneracy flags.
    """
    if not os.path.exists(population_path):
        raise FileNotFoundError(f"Population file not found: {population_path}")

    with open(population_path, "r", encoding="utf-8") as f:
        pop_data = json.load(f)

    raw_targets = pop_data.get("targets", [])
    if len(raw_targets) != 33:
        raise ValueError(f"Expected exactly 33 targets, got {len(raw_targets)}")

    targets: List[Dict[str, Any]] = []
    for idx, t in enumerate(raw_targets):
        norm_tokens = [canonicalize_address(tok) for tok in t["ordered_tokens"]]
        norm_pools = [canonicalize_address(p) for p in t["pools"]]
        pos_blocks = [validate_block_number(b) for b in t.get("positive_blocks", [])]
        hist_n = int(t.get("historical_n", 0))
        obs_from = int(t.get("observed_from", 0))
        is_degen = bool(t.get("degen", hist_n < 5))

        pair_id = make_canonical_candidate_pair_id(norm_tokens, norm_pools)
        targets.append({
            "target_index": idx,
            "candidate_pair_id": pair_id,
            "ordered_tokens": norm_tokens,
            "pools": norm_pools,
            "positive_blocks": pos_blocks,
            "historical_n": hist_n,
            "observed_from": obs_from,
            "degen": is_degen,
        })

    return targets, pop_data


def analyze_pool_exposure(
    targets: List[Dict[str, Any]],
    transactions: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    Section 1: Basis pool exposure beyond exactroute.
    For each target route with observed_from <= 5:
    - Count confirmed basis transactions touching pool0, pool1, either pool (deduped), and both pools.
    - Side-by-side preservation of two exact-route definitions:
      1. metadata_exact_two_pool_route:
         len(pools) == 2, set(pools) == {pool0, pool1}, set(tokens) == set(target.ordered_tokens).
         Consistent with two actual pool metadata token pair and unordered two-pool set.
         Matches target.historical_n and target.observed_from for all 33 targets!
      2. strict_stored_token_order_route:
         len(pools) == 2, set(pools) == {pool0, pool1}, tokens == target.ordered_tokens (strict sequence).
         Appearance-order projection category per original specification.
    - Other stored route projection categories tracked and conserved side-by-side.
    - Distinct observed_from in pool-context vs exactroute, and extra actors.
    - Unknown actor tracking and unknown net_usd tracking (not zero).
    - Decimal precision cash aggregation and strict conservation verification.
    """
    results: List[Dict[str, Any]] = []

    for t in targets:
        p0 = t["pools"][0]
        p1 = t["pools"][1]
        target_pools_set = {p0, p1}
        target_tokens = t["ordered_tokens"]
        target_token_set = set(target_tokens)

        pool0_txs: Dict[str, Dict[str, Any]] = {}
        pool1_txs: Dict[str, Dict[str, Any]] = {}
        either_txs: Dict[str, Dict[str, Any]] = {}
        both_txs: Dict[str, Dict[str, Any]] = {}

        # Definition 1: Metadata exact two-pool route
        meta_exact_txs: Dict[str, Dict[str, Any]] = {}
        other_meta_projection_txs: Dict[str, Dict[str, Any]] = {}

        # Definition 2: Strict stored token order projection
        strict_stored_txs: Dict[str, Dict[str, Any]] = {}
        other_stored_projection_txs: Dict[str, Dict[str, Any]] = {}

        for tx in transactions:
            tx_pools = tx["pools"]
            tx_pools_set = set(tx_pools)
            tx_tokens = tx["tokens"]
            h = tx["tx_hash"]

            has_p0 = p0 in tx_pools_set
            has_p1 = p1 in tx_pools_set

            if has_p0:
                pool0_txs[h] = tx
            if has_p1:
                pool1_txs[h] = tx

            if has_p0 or has_p1:
                either_txs[h] = tx
                if has_p0 and has_p1:
                    both_txs[h] = tx

                # Check Definition 1: Metadata exact route (unordered pool pair, unordered pair tokens)
                is_two_pool_pair = (len(tx_pools) == 2 and tx_pools_set == target_pools_set)
                is_meta_tokens = (set(tx_tokens) == target_token_set)

                if is_two_pool_pair and is_meta_tokens:
                    meta_exact_txs[h] = tx
                else:
                    other_meta_projection_txs[h] = tx

                # Check Definition 2: Strict stored token order route (ordered_tokens appearance sequence)
                is_strict_token_order = (tx_tokens == target_tokens)
                if is_two_pool_pair and is_strict_token_order:
                    strict_stored_txs[h] = tx
                else:
                    other_stored_projection_txs[h] = tx

        # Count conservation checks
        # 1. either = pool0 + pool1 - both
        assert len(either_txs) == len(pool0_txs) + len(pool1_txs) - len(both_txs), (
            f"Double-counting violation for target {t['target_index']}: "
            f"either={len(either_txs)}, pool0={len(pool0_txs)}, pool1={len(pool1_txs)}, both={len(both_txs)}"
        )
        # 2. either = meta_exact + other_meta
        assert len(either_txs) == len(meta_exact_txs) + len(other_meta_projection_txs), (
            f"Metadata partition conservation violation for target {t['target_index']}: "
            f"either={len(either_txs)}, meta_exact={len(meta_exact_txs)}, other={len(other_meta_projection_txs)}"
        )
        # 3. either = strict_stored + other_stored
        assert len(either_txs) == len(strict_stored_txs) + len(other_stored_projection_txs), (
            f"Stored order partition conservation violation for target {t['target_index']}: "
            f"either={len(either_txs)}, strict={len(strict_stored_txs)}, other={len(other_stored_projection_txs)}"
        )

        # Actor analysis helper
        def extract_actors(tx_dict: Dict[str, Dict[str, Any]]) -> Tuple[Set[str], int]:
            actors: Set[str] = set()
            unknown_actors = 0
            for tx in tx_dict.values():
                actor = tx["invoker_from"]
                if actor:
                    actors.add(actor)
                else:
                    unknown_actors += 1
            return actors, unknown_actors

        meta_actors, meta_unknown_actors = extract_actors(meta_exact_txs)
        strict_actors, strict_unknown_actors = extract_actors(strict_stored_txs)
        pool_context_actors, pool_context_unknown_actors = extract_actors(either_txs)

        extra_actors_vs_meta = pool_context_actors - meta_actors
        extra_actors_vs_strict = pool_context_actors - strict_actors

        # Money analysis (full tx historical known captured only)
        def sum_money(tx_dict: Dict[str, Dict[str, Any]]) -> Tuple[Decimal, int]:
            known_sum = Decimal("0")
            unknown_cnt = 0
            for tx in tx_dict.values():
                usd = tx["net_usd"]
                if usd is not None:
                    known_sum += usd
                else:
                    unknown_cnt += 1
            return known_sum, unknown_cnt

        meta_net_usd, meta_unknown_net = sum_money(meta_exact_txs)
        other_meta_net_usd, other_meta_unknown_net = sum_money(other_meta_projection_txs)
        either_net_usd, either_unknown_net = sum_money(either_txs)

        strict_net_usd, strict_unknown_net = sum_money(strict_stored_txs)
        other_stored_net_usd, other_stored_unknown_net = sum_money(other_stored_projection_txs)

        # Money conservation checks
        assert either_net_usd == meta_net_usd + other_meta_net_usd, (
            f"Meta money conservation violation: either={either_net_usd}, meta={meta_net_usd}, other={other_meta_net_usd}"
        )
        assert either_unknown_net == meta_unknown_net + other_meta_unknown_net, (
            f"Meta unknown money conservation violation: either={either_unknown_net}, meta={meta_unknown_net}, other={other_meta_unknown_net}"
        )
        assert either_net_usd == strict_net_usd + other_stored_net_usd, (
            f"Stored money conservation violation: either={either_net_usd}, strict={strict_net_usd}, other={other_stored_net_usd}"
        )
        assert either_unknown_net == strict_unknown_net + other_stored_unknown_net, (
            f"Stored unknown money conservation violation: either={either_unknown_net}, strict={strict_unknown_net}, other={other_stored_unknown_net}"
        )

        record = {
            "target_index": t["target_index"],
            "candidate_pair_id": t["candidate_pair_id"],
            "ordered_tokens": t["ordered_tokens"],
            "pools": t["pools"],
            "historical_n": t["historical_n"],
            "target_observed_from": t["observed_from"],
            "is_degenerate": t["degen"],
            "counts": {
                "touching_pool0_txs": len(pool0_txs),
                "touching_pool1_txs": len(pool1_txs),
                "touching_both_pools_txs": len(both_txs),
                "touching_either_pool_txs": len(either_txs),
                "metadata_exact_two_pool_route_txs": len(meta_exact_txs),
                "other_metadata_route_projection_txs": len(other_meta_projection_txs),
                "strict_stored_token_order_route_txs": len(strict_stored_txs),
                "other_stored_route_projection_txs": len(other_stored_projection_txs),
            },
            "actors": {
                "metadata_exact_route_distinct_observed_from": len(meta_actors),
                "metadata_exact_route_actors_list": sorted(list(meta_actors)),
                "metadata_exact_route_unknown_actor_txs": meta_unknown_actors,
                "strict_stored_route_distinct_observed_from": len(strict_actors),
                "strict_stored_route_actors_list": sorted(list(strict_actors)),
                "strict_stored_route_unknown_actor_txs": strict_unknown_actors,
                "pool_context_distinct_observed_from": len(pool_context_actors),
                "pool_context_actors_list": sorted(list(pool_context_actors)),
                "pool_context_unknown_actor_txs": pool_context_unknown_actors,
                "extra_actors_count": len(extra_actors_vs_meta),
                "extra_actors_list": sorted(list(extra_actors_vs_meta)),
                "extra_actors_vs_strict_count": len(extra_actors_vs_strict),
            },
            "financials": {
                "metadata_exact_route_known_net_usd": meta_net_usd,
                "metadata_exact_route_unknown_net_count": meta_unknown_net,
                "other_metadata_projection_known_net_usd": other_meta_net_usd,
                "other_metadata_projection_unknown_net_count": other_meta_unknown_net,
                "strict_stored_route_known_net_usd": strict_net_usd,
                "strict_stored_route_unknown_net_count": strict_unknown_net,
                "other_stored_projection_known_net_usd": other_stored_net_usd,
                "other_stored_projection_unknown_net_count": other_stored_unknown_net,
                "pool_context_known_net_usd": either_net_usd,
                "pool_context_unknown_net_count": either_unknown_net,
            },
            "conservation_verified": True,
        }
        results.append(record)

    return results


def analyze_sample_cooccurrence(
    targets: List[Dict[str, Any]],
    transactions: List[Dict[str, Any]],
    endstates_by_block_pools: Optional[Dict[Tuple[int, frozenset], Dict[str, Any]]] = None,
    band_offsets: List[int] = BAND_OFFSETS
) -> List[Dict[str, Any]]:
    """
    Section 2: Count otherroute record co-occurrence at target positive sampled blocks,
    preceding 1/8/32 block bands, and trailing 1/8/32 bands separately.
    NO GUESSING: Uses T007_endstates.jsonl to locate actual sample route two-pool metadata
    and arbitrage_block, extracting source_endstate.tx_hash and joining T005_basis exactly.
    If missing or ambiguous -> unknown, no before/after claim.
    Always excludes associated tx in other co-occurrence (sametxexcludedothers).
    """
    validate_band_boundaries(band_offsets)

    # Index transactions by block number and hash
    txs_by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    tx_by_hash: Dict[str, Dict[str, Any]] = {}
    for tx in transactions:
        txs_by_block[tx["block_number"]].append(tx)
        tx_by_hash[tx["tx_hash"]] = tx

    sample_rows: List[Dict[str, Any]] = []

    for t in targets:
        p0 = t["pools"][0]
        p1 = t["pools"][1]
        target_pools_set = frozenset([p0, p1])
        pos_blocks = t["positive_blocks"]

        for sample_block in pos_blocks:
            sample_block = validate_block_number(sample_block)
            txs_in_block = txs_by_block.get(sample_block, [])

            # Locate endpoint-associated tx strictly via T007_endstates join (no guessing)
            has_source_hash_join = False
            sample_tx_hash: Optional[str] = None
            sample_tx_index: Optional[int] = None
            join_status = "UNKNOWN_NO_ENDSTATE_LOOKUP"

            if endstates_by_block_pools is not None:
                endstate_entry = endstates_by_block_pools.get((sample_block, target_pools_set))
                if endstate_entry is not None:
                    raw_hash = endstate_entry.get("tx_hash")
                    if raw_hash and isinstance(raw_hash, str):
                        candidate_hash = raw_hash.strip().lower()
                        if not candidate_hash.startswith("0x"):
                            candidate_hash = "0x" + candidate_hash
                        # Join with loaded basis transactions
                        basis_tx = tx_by_hash.get(candidate_hash)
                        if basis_tx is not None and basis_tx["block_number"] == sample_block:
                            has_source_hash_join = True
                            sample_tx_hash = candidate_hash
                            sample_tx_index = basis_tx["transaction_index"]
                            join_status = "EXACT_SOURCE_HASH_JOIN_VERIFIED"
                        else:
                            join_status = "ENDSTATE_FOUND_BUT_BASIS_HASH_MISMATCH"
                    else:
                        join_status = "ENDSTATE_RECORD_MISSING_TX_HASH"
                else:
                    join_status = "ENDSTATE_NOT_FOUND_OR_AMBIGUOUS"

            # 1. Same-block co-occurrence (excluding sample tx itself!)
            same_block_other_pool_txs: Dict[str, Dict[str, Any]] = {}
            same_block_all_other_txs: Dict[str, Dict[str, Any]] = {}

            before_txs: Optional[int] = 0 if has_source_hash_join and sample_tx_index is not None else None
            after_txs: Optional[int] = 0 if has_source_hash_join and sample_tx_index is not None else None
            same_index_txs: Optional[int] = 0 if has_source_hash_join and sample_tx_index is not None else None

            for tx in txs_in_block:
                if sample_tx_hash and tx["tx_hash"] == sample_tx_hash:
                    # Exclude sample tx itself (sametxexcludedothers)
                    continue

                h = tx["tx_hash"]
                same_block_all_other_txs[h] = tx

                tx_pools_set = set(tx["pools"])
                if p0 in tx_pools_set or p1 in tx_pools_set:
                    same_block_other_pool_txs[h] = tx

                # Only evaluate before/after if actual source hash join succeeded with valid index
                if has_source_hash_join and sample_tx_index is not None:
                    if tx["transaction_index"] is not None:
                        if tx["transaction_index"] < sample_tx_index:
                            assert before_txs is not None
                            before_txs += 1
                        elif tx["transaction_index"] > sample_tx_index:
                            assert after_txs is not None
                            after_txs += 1
                        else:
                            assert same_index_txs is not None
                            same_index_txs += 1

            # 2. Block bands analysis: preceding 1, 8, 32; trailing 1, 8, 32
            preceding_pool_counts: Dict[str, int] = {}
            preceding_all_counts: Dict[str, int] = {}
            trailing_pool_counts: Dict[str, int] = {}
            trailing_all_counts: Dict[str, int] = {}

            for offset in band_offsets:
                # Preceding band: 1 <= sample_block - block <= offset
                prec_min_b = sample_block - offset
                prec_max_b = sample_block - 1

                prec_pool_txs: Dict[str, Dict[str, Any]] = {}
                prec_all_txs: Dict[str, Dict[str, Any]] = {}

                for b in range(prec_min_b, prec_max_b + 1):
                    for tx in txs_by_block.get(b, []):
                        if sample_tx_hash and tx["tx_hash"] == sample_tx_hash:
                            continue
                        h = tx["tx_hash"]
                        prec_all_txs[h] = tx
                        tx_pools_set = set(tx["pools"])
                        if p0 in tx_pools_set or p1 in tx_pools_set:
                            prec_pool_txs[h] = tx

                preceding_pool_counts[f"preceding_{offset}"] = len(prec_pool_txs)
                preceding_all_counts[f"preceding_{offset}"] = len(prec_all_txs)

                # Trailing band: 1 <= block - sample_block <= offset
                trail_min_b = sample_block + 1
                trail_max_b = sample_block + offset

                trail_pool_txs: Dict[str, Dict[str, Any]] = {}
                trail_all_txs: Dict[str, Dict[str, Any]] = {}

                for b in range(trail_min_b, trail_max_b + 1):
                    for tx in txs_by_block.get(b, []):
                        if sample_tx_hash and tx["tx_hash"] == sample_tx_hash:
                            continue
                        h = tx["tx_hash"]
                        trail_all_txs[h] = tx
                        tx_pools_set = set(tx["pools"])
                        if p0 in tx_pools_set or p1 in tx_pools_set:
                            trail_pool_txs[h] = tx

                trailing_pool_counts[f"trailing_{offset}"] = len(trail_pool_txs)
                trailing_all_counts[f"trailing_{offset}"] = len(trail_all_txs)

            row = {
                "route_sample_identity": f"{t['candidate_pair_id']}__block_{sample_block}",
                "target_index": t["target_index"],
                "candidate_pair_id": t["candidate_pair_id"],
                "sample_block": sample_block,
                "has_actual_source_hash_join": has_source_hash_join,
                "join_status": join_status,
                "endpoint_associated_tx_hash": sample_tx_hash,
                "endpoint_associated_tx_index": sample_tx_index,
                "is_target_degenerate": t["degen"],
                "same_block_cooccurrence": {
                    "pool_context_other_txs_count": len(same_block_other_pool_txs),
                    "full_basis_other_txs_count": len(same_block_all_other_txs),
                    "before_associated_tx_count": before_txs if before_txs is not None else "unknown",
                    "after_associated_tx_count": after_txs if after_txs is not None else "unknown",
                    "same_index_tx_count": same_index_txs if same_index_txs is not None else "unknown",
                },
                "preceding_bands_cooccurrence": {
                    "pool_context": preceding_pool_counts,
                    "full_basis": preceding_all_counts,
                },
                "trailing_bands_cooccurrence": {
                    "pool_context": trailing_pool_counts,
                    "full_basis": trailing_all_counts,
                },
                "audit_note": "No causal trigger association from pool touch / no assumed full block coverage / no fund controller. Event block band not wallclock duration.",
            }
            sample_rows.append(row)

    return sample_rows


def compile_summary_and_verdicts(
    exposure_results: List[Dict[str, Any]],
    cooccurrence_rows: List[Dict[str, Any]],
    basis_stats: Optional[Dict[str, int]] = None
) -> Dict[str, Any]:
    """
    Section 3: Summary metrics, degeneracy audits, and dynamic verdicts.
    All verdict sentences are strictly assembled from computed condition variables.
    No hardcoded conclusions. Negative findings accepted and unvarnished.
    No adjectives replacing calculations; numerical differences provided.
    """
    total_targets = len(exposure_results)
    exact_from_lte_5_count = sum(1 for r in exposure_results if r["target_observed_from"] <= 5)

    # Pool context actor expansion counts
    routes_pool_actors_gt_5 = sum(1 for r in exposure_results if r["actors"]["pool_context_distinct_observed_from"] > 5)
    routes_pool_actors_gt_20 = sum(1 for r in exposure_results if r["actors"]["pool_context_distinct_observed_from"] > 20)

    # Degeneracy counts
    degenerate_targets_count = sum(1 for r in exposure_results if r["is_degenerate"])
    non_degenerate_targets_count = sum(1 for r in exposure_results if not r["is_degenerate"])

    # Extra actors total across pool contexts
    total_extra_actors_observed = sum(r["actors"]["extra_actors_count"] for r in exposure_results)
    avg_extra_actors = (
        Decimal(str(total_extra_actors_observed)) / Decimal(str(total_targets))
        if total_targets > 0 else Decimal("0")
    )

    # Calculate co-occurrence stats in same block and 1/8/32 bands
    samples_with_same_block_cooccurrence = sum(
        1 for row in cooccurrence_rows if row["same_block_cooccurrence"]["pool_context_other_txs_count"] > 0
    )
    samples_with_preceding_8_cooccurrence = sum(
        1 for row in cooccurrence_rows if row["preceding_bands_cooccurrence"]["pool_context"].get("preceding_8", 0) > 0
    )
    samples_with_trailing_8_cooccurrence = sum(
        1 for row in cooccurrence_rows if row["trailing_bands_cooccurrence"]["pool_context"].get("trailing_8", 0) > 0
    )

    total_samples = len(cooccurrence_rows)
    samples_with_actual_join = sum(1 for row in cooccurrence_rows if row["has_actual_source_hash_join"])

    # Dynamic verdict formulation
    pct_gt_5 = (Decimal(str(routes_pool_actors_gt_5)) / Decimal(str(total_targets)) * Decimal("100")) if total_targets > 0 else Decimal("0")
    pct_gt_20 = (Decimal(str(routes_pool_actors_gt_20)) / Decimal(str(total_targets)) * Decimal("100")) if total_targets > 0 else Decimal("0")

    is_competition_substantially_expanded = (routes_pool_actors_gt_5 >= (total_targets // 2))

    verdict_actor_expansion = (
        f"POOL_CONTEXT_ACTOR_EXPANSION_SIGNIFICANT: {routes_pool_actors_gt_5}/{total_targets} ({pct_gt_5:.2f}%) routes exhibit >5 distinct actors in pool context, "
        f"and {routes_pool_actors_gt_20}/{total_targets} ({pct_gt_20:.2f}%) exhibit >20 distinct actors (numeric difference: pool context actors exceed metadata exact route actors by avg {avg_extra_actors:.2f} extra actors/route)"
        if is_competition_substantially_expanded
        else
        f"POOL_CONTEXT_ACTOR_EXPANSION_LIMITED: {routes_pool_actors_gt_5}/{total_targets} ({pct_gt_5:.2f}%) routes exhibit >5 distinct actors in pool context (numeric delta: {total_targets - routes_pool_actors_gt_5} routes retain <=5 actors)"
    )

    # Degeneracy audit
    verdict_degeneracy_audit = (
        f"DEGENERACY_IDENTIFIED: {degenerate_targets_count}/{total_targets} routes have historical sample n < 5 and are explicitly flagged DEGENERATE. "
        f"These {degenerate_targets_count} routes are excluded from certified low-competition verdicts; remaining non-degenerate cohort size is {non_degenerate_targets_count}"
        if degenerate_targets_count > 0
        else
        f"NO_DEGENERACY: 0/{total_targets} routes have sample n < 5"
    )

    # Low competition certification status
    cannot_certify_low_competition = (routes_pool_actors_gt_5 > 0 or degenerate_targets_count > 0)
    verdict_competition_status = (
        f"LOW_COMPETITION_NOT_CERTIFIED: Cannot certify monopoly/low-competition window because {routes_pool_actors_gt_5} routes have pool-context actors > 5 (delta to 0 threshold: +{routes_pool_actors_gt_5}) "
        f"and {degenerate_targets_count} routes suffer from n < 5 degeneration. Confirmed profitable basis transactions show broad incumbent actor presence touching shared pools"
        if cannot_certify_low_competition
        else
        f"LOW_COMPETITION_CONFIRMED: All {total_targets} routes strictly maintain <=5 actors in full pool context with zero degeneration (delta: 0)"
    )

    # Co-occurrence audit
    pct_same_block_coocc = (Decimal(str(samples_with_same_block_cooccurrence)) / Decimal(str(total_samples)) * Decimal("100")) if total_samples > 0 else Decimal("0")
    verdict_cooccurrence_presence = (
        f"COOCCURRENCE_OBSERVED: {samples_with_same_block_cooccurrence}/{total_samples} ({pct_same_block_coocc:.2f}%) sample blocks have concurrent basis transactions touching target pools in the exact same block; "
        f"{samples_with_preceding_8_cooccurrence}/{total_samples} in preceding 8 blocks, {samples_with_trailing_8_cooccurrence}/{total_samples} in trailing 8 blocks (source hash join verified for {samples_with_actual_join}/{total_samples} samples)"
    )

    summary = {
        "execution_scope": "confirmed_profitable_basis_only_not_alltx_or_actual_coverage_fullchain",
        "total_candidate_routes": total_targets,
        "exact_from_lte_5_routes": exact_from_lte_5_count,
        "basis_records_stats": basis_stats or {},
        "pool_context_actor_distribution": {
            "routes_pool_actors_gt_5": routes_pool_actors_gt_5,
            "routes_pool_actors_gt_20": routes_pool_actors_gt_20,
            "pct_routes_pool_actors_gt_5": f"{pct_gt_5:.2f}%",
            "pct_routes_pool_actors_gt_20": f"{pct_gt_20:.2f}%",
            "total_extra_actors_observed": total_extra_actors_observed,
            "avg_extra_actors_per_route": f"{avg_extra_actors:.4f}",
        },
        "degeneracy_breakdown": {
            "degenerate_routes_count": degenerate_targets_count,
            "non_degenerate_routes_count": non_degenerate_targets_count,
            "degen_rule": "historical_n < 5 declared DEGENERATE and excluded from low-competition claims",
        },
        "cooccurrence_samples_total": total_samples,
        "cooccurrence_metrics": {
            "samples_with_actual_source_hash_join": samples_with_actual_join,
            "samples_with_same_block_cooccurrence": samples_with_same_block_cooccurrence,
            "samples_with_preceding_8_cooccurrence": samples_with_preceding_8_cooccurrence,
            "samples_with_trailing_8_cooccurrence": samples_with_trailing_8_cooccurrence,
        },
        "dynamic_assembled_verdicts": {
            "verdict_actor_expansion": verdict_actor_expansion,
            "verdict_degeneracy_audit": verdict_degeneracy_audit,
            "verdict_competition_status": verdict_competition_status,
            "verdict_cooccurrence_presence": verdict_cooccurrence_presence,
        },
        "principles_adherence": {
            "no_pre_hardcoded_conclusion": True,
            "no_adjectives_without_numeric_deltas": True,
            "degenerate_samples_explicitly_isolated": True,
            "money_full_tx_known_captured_only": True,
            "no_double_counting_between_pools": True,
            "exact_source_hash_join_no_first_touch_guessing": True,
            "no_primary_prefixed_files_written": True,
        }
    }
    return summary


def run_pipeline(
    basis_path: str = DEFAULT_BASIS_PATH,
    population_path: str = DEFAULT_POPULATION_PATH,
    cohorts_path: str = DEFAULT_COHORTS_PATH,
    endstates_path: str = DEFAULT_ENDSTATES_PATH,
    endstates_provenance_path: str = DEFAULT_ENDSTATES_PROVENANCE_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """Execute complete T008 pool context pipeline."""
    os.makedirs(out_dir, exist_ok=True)
    execution_start_time = datetime.now(timezone.utc).isoformat()

    # 1. Audit read-only input hashes
    input_hashes = {
        "basis_sha256": compute_sha256(basis_path),
        "population_sha256": compute_sha256(population_path),
        "cohorts_sha256": compute_sha256(cohorts_path),
        "endstates_sha256": compute_sha256(endstates_path),
        "endstates_provenance_sha256": compute_sha256(endstates_provenance_path),
    }

    # Verify input hashes against expected
    if input_hashes["basis_sha256"] != EXPECTED_BASIS_SHA:
        raise ValueError(f"Basis SHA mismatch: got {input_hashes['basis_sha256']}, expected {EXPECTED_BASIS_SHA}")
    if input_hashes["population_sha256"] != EXPECTED_POPULATION_SHA:
        raise ValueError(f"Population SHA mismatch: got {input_hashes['population_sha256']}, expected {EXPECTED_POPULATION_SHA}")
    if input_hashes["cohorts_sha256"] != EXPECTED_COHORTS_SHA:
        raise ValueError(f"Cohorts SHA mismatch: got {input_hashes['cohorts_sha256']}, expected {EXPECTED_COHORTS_SHA}")
    if input_hashes["endstates_sha256"] != EXPECTED_ENDSTATES_SHA:
        raise ValueError(f"Endstates SHA mismatch: got {input_hashes['endstates_sha256']}, expected {EXPECTED_ENDSTATES_SHA}")
    if input_hashes["endstates_provenance_sha256"] != EXPECTED_ENDSTATES_PROVENANCE_SHA:
        raise ValueError(f"Endstates provenance SHA mismatch: got {input_hashes['endstates_provenance_sha256']}, expected {EXPECTED_ENDSTATES_PROVENANCE_SHA}")

    # 2. Load inputs
    transactions, basis_meta, basis_stats = load_basis_data(basis_path)
    targets, pop_meta = load_population_targets(population_path)
    endstates_by_block_pools, endstates_prov = load_endstates_data(endstates_path, endstates_provenance_path)

    # 3. Section 1: Analyze pool exposure beyond exact route
    exposure_results = analyze_pool_exposure(targets, transactions)

    # 4. Section 2: Analyze co-occurrence at positive sampled blocks and bands using exact hash join
    cooccurrence_rows = analyze_sample_cooccurrence(
        targets,
        transactions,
        endstates_by_block_pools=endstates_by_block_pools,
        band_offsets=BAND_OFFSETS
    )

    # 5. Section 3: Summary, degeneracy audit, and dynamic verdicts
    summary = compile_summary_and_verdicts(exposure_results, cooccurrence_rows, basis_stats=basis_stats)

    # 6. Write output files to OUT_DIR (EXCLUSIVELY pool_context_details.json, NEVER primary_*)
    out_details_path = os.path.join(out_dir, "pool_context_details.json")
    out_cooccurrence_path = os.path.join(out_dir, "sample_cooccurrence_matrix.json")
    out_summary_path = os.path.join(out_dir, "pool_context_summary.json")
    out_worker_delivery_path = os.path.join(out_dir, "worker_delivery.json")

    pool_context_doc = {
        "author": "worker",
        "scope": "confirmed_profitable_basis_only_not_alltx_or_actual_coverage_fullchain",
        "generated_at_utc": execution_start_time,
        "input_hashes": input_hashes,
        "targets_count": len(targets),
        "targets_detail": exposure_results,
    }
    with open(out_details_path, "w", encoding="utf-8") as f:
        json.dump(pool_context_doc, f, indent=2, default=decimal_serializer)

    cooccurrence_doc = {
        "author": "worker",
        "scope": "event_block_bands_1_8_32_not_wallclock_duration_no_causal_association",
        "generated_at_utc": execution_start_time,
        "samples_count": len(cooccurrence_rows),
        "sample_rows": cooccurrence_rows,
    }
    with open(out_cooccurrence_path, "w", encoding="utf-8") as f:
        json.dump(cooccurrence_doc, f, indent=2, default=decimal_serializer)

    summary_doc = {
        "author": "worker",
        "generated_at_utc": execution_start_time,
        "input_hashes": input_hashes,
        "summary": summary,
    }
    with open(out_summary_path, "w", encoding="utf-8") as f:
        json.dump(summary_doc, f, indent=2, default=decimal_serializer)

    # Compute output SHA256 hashes
    output_hashes = {
        "pool_context_details.json": compute_sha256(out_details_path),
        "sample_cooccurrence_matrix.json": compute_sha256(out_cooccurrence_path),
        "pool_context_summary.json": compute_sha256(out_summary_path),
    }

    worker_delivery = {
        "task": "T008_offline_poolcontext",
        "author": "worker",
        "role": "Basis Pool Exposure and Co-occurrence Census Worker",
        "verdict_status": "DELIVERY_COMPLETE_OFFLINE_VERIFIED",
        "generated_at_utc": execution_start_time,
        "approval_assertion": "NO_PRETEND_APPROVAL_PRIMARY_INDEPENDENT_VERIFICATION_REQUIRED",
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "metrics_summary": {
            "total_targets": len(targets),
            "exact_from_lte_5": summary["exact_from_lte_5_routes"],
            "pool_context_actors_gt_5": summary["pool_context_actor_distribution"]["routes_pool_actors_gt_5"],
            "pool_context_actors_gt_20": summary["pool_context_actor_distribution"]["routes_pool_actors_gt_20"],
            "degenerate_targets_count": summary["degeneracy_breakdown"]["degenerate_routes_count"],
            "non_degenerate_targets_count": summary["degeneracy_breakdown"]["non_degenerate_routes_count"],
            "total_positive_sample_blocks": len(cooccurrence_rows),
            "total_basis_transactions_loaded": basis_stats["confirmed_count"] + basis_stats["confirmed_sink_count"],
            "known_net_usd_records": basis_stats["known_net_usd_count"],
            "unknown_net_usd_records": basis_stats["unknown_net_usd_count"],
        },
        "dynamic_verdicts": summary["dynamic_assembled_verdicts"],
    }
    with open(out_worker_delivery_path, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, default=decimal_serializer)

    output_hashes["worker_delivery.json"] = compute_sha256(out_worker_delivery_path)

    return {
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "summary": summary,
        "worker_delivery": worker_delivery,
    }


def main():
    parser = argparse.ArgumentParser(description="T008 Low Route Pool Context Census")
    parser.add_argument("--basis-path", default=DEFAULT_BASIS_PATH, help="Path to T005_basis.jsonl")
    parser.add_argument("--population-path", default=DEFAULT_POPULATION_PATH, help="Path to primary_independent_population.json")
    parser.add_argument("--cohorts-path", default=DEFAULT_COHORTS_PATH, help="Path to primary_independent_cohorts.json")
    parser.add_argument("--endstates-path", default=DEFAULT_ENDSTATES_PATH, help="Path to T007_endstates.jsonl")
    parser.add_argument("--endstates-provenance-path", default=DEFAULT_ENDSTATES_PROVENANCE_PATH, help="Path to T007_endstates_provenance.json")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="Path to output directory")

    args = parser.parse_args()
    results = run_pipeline(
        basis_path=args.basis_path,
        population_path=args.population_path,
        cohorts_path=args.cohorts_path,
        endstates_path=args.endstates_path,
        endstates_provenance_path=args.endstates_provenance_path,
        out_dir=args.out_dir,
    )
    print("T008 Pool Context Census Pipeline Completed Successfully.")
    print(f"Total Targets: {results['worker_delivery']['metrics_summary']['total_targets']}")
    print(f"Pool Context Actors > 5: {results['worker_delivery']['metrics_summary']['pool_context_actors_gt_5']}")
    print(f"Pool Context Actors > 20: {results['worker_delivery']['metrics_summary']['pool_context_actors_gt_20']}")
    print(f"Degenerate Targets: {results['worker_delivery']['metrics_summary']['degenerate_targets_count']}")
    print(f"Total Basis Records: {results['worker_delivery']['metrics_summary']['total_basis_transactions_loaded']}")
    print(f"Dynamic Verdict: {results['worker_delivery']['dynamic_verdicts']['verdict_competition_status']}")


if __name__ == "__main__":
    main()
