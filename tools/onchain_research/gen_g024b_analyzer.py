#!/usr/bin/env python3
"""Unified Transfer and Receipt Analyzer for Cyclic Arbitrage.

Strict criteria:
- Every candidate tx analyzes receipt Transfer logs
- Computes per-token inflows, outflows, and net deltas for tx.from, tx.to, and merged union
- Only transactions where starting asset == ending asset with BOTH non-zero inflow and outflow
  AND all other token net changes == 0 (<= dust) qualify as cyclic candidates
- Unverified pool route and unverified direction cannot be declared strict closed loop
- Malformed hex transfer data or non-standard ERC20 lengths are explicitly marked UNKNOWN
- Single-sided airdrops / grants without outflow are strictly rejected from cycles
- DUST tolerance must be explicitly specified per asset decimals (default: 0)
- Missing receipt, unverified pool route, or multi-asset unclosed surpluses are marked UNKNOWN / DIAGNOSTIC
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from tools.onchain_research.keccak_topic import keccak256

# Compute Transfer topic at runtime from official ERC20 event signature
TRANSFER_TOPIC = "0x" + keccak256(b"Transfer(address,address,uint256)").hex().lower()


def hexint(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        val = val.strip()
        if not val or val == "0x":
            return 0
        if val.startswith("0x") or val.startswith("0X"):
            return int(val, 16)
        return int(val)
    return None


def parse_transfer_logs(logs: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Parse ERC20 Transfer logs strictly.
    
    Returns (transfers, malformed_reason). If any log claiming Transfer signature
    is corrupt/malformed/non-ERC20, returns empty/partial with malformed_reason set.
    """
    transfers = []
    for idx, log in enumerate(logs):
        topics = log.get("topics", [])
        if not topics:
            continue
        if topics[0].lower() == TRANSFER_TOPIC:
            # ERC721 Transfer(address,address,uint256 tokenId) has 4 topics (tokenId indexed)
            if len(topics) == 4:
                return [], f"ERC721_NON_ERC20_TRANSFER_TOPIC_COUNT_{len(topics)}_AT_LOG_{idx}"
            if len(topics) != 3:
                return [], f"MALFORMED_TRANSFER_TOPIC_COUNT_{len(topics)}_AT_LOG_{idx}"

            token = (log.get("address") or "").lower()
            if not token or len(token) != 42:
                return [], f"MALFORMED_TOKEN_ADDRESS_AT_LOG_{idx}"

            raw_src = topics[1]
            raw_dst = topics[2]
            if not isinstance(raw_src, str) or len(raw_src) < 42 or not isinstance(raw_dst, str) or len(raw_dst) < 42:
                return [], f"MALFORMED_TOPIC_ADDRESS_HEX_AT_LOG_{idx}"

            src = ("0x" + raw_src[-40:]).lower()
            dst = ("0x" + raw_dst[-40:]).lower()

            data_val = log.get("data", "0x0")
            if not isinstance(data_val, str) or not data_val.startswith("0x"):
                return [], f"MALFORMED_DATA_NON_HEX_AT_LOG_{idx}"

            # Strict hex decode; do NOT swallow exceptions to 0!
            try:
                # uint256 hex value
                clean_hex = data_val[2:]
                if not clean_hex:
                    val = 0
                else:
                    # Validate all characters are hex
                    int(clean_hex, 16)
                    val = int(data_val, 16)
            except Exception as e:
                return [], f"MALFORMED_DATA_HEX_DECODE_ERROR_AT_LOG_{idx}_{str(e)}"

            transfers.append({
                "token": token,
                "from": src,
                "to": dst,
                "value": val,
                "logIndex": hexint(log.get("logIndex")),
            })
    return transfers, None


def analyze_tx_transfers(
    tx_hash: str,
    receipt: Dict[str, Any],
    dust_threshold_wei: int = 0,
    native_fee_symbol: str = "ETH",
) -> Dict[str, Any]:
    tx_from = (receipt.get("from") or "").lower()
    tx_to = (receipt.get("to") or "").lower()

    transfers, malformed_err = parse_transfer_logs(receipt.get("logs", []))

    if malformed_err:
        gas_used = hexint(receipt.get("gasUsed"))
        effective_price = hexint(receipt.get("effectiveGasPrice"))
        l1_fee = hexint(receipt.get("l1Fee"))
        exec_fee = (gas_used * effective_price) if (gas_used is not None and effective_price is not None) else None
        # Strict: Do NOT fallback exec_fee to total_fee if L1 fee is missing on L2
        total_fee = (exec_fee + l1_fee) if (exec_fee is not None and l1_fee is not None) else None

        return {
            "tx_hash": tx_hash.lower(),
            "from_signer": tx_from,
            "to_recipient": tx_to,
            "block_number": hexint(receipt.get("blockNumber")),
            "transaction_index": hexint(receipt.get("transactionIndex")),
            "status": hexint(receipt.get("status")),
            "transfer_count": 0,
            "from_deltas": {},
            "to_deltas": {},
            "union_deltas": {},
            "is_strict_closed_loop": False,
            "diagnostic_single_asset": False,
            "cycle_asset": None,
            "net_asset_delta": None,
            "classification": f"UNKNOWN_MALFORMED_TRANSFER_{malformed_err}",
            "gas_used": gas_used,
            "effective_gas_price_wei": effective_price,
            "execution_fee_wei": exec_fee,
            "l1_fee_wei": l1_fee,
            "total_fee_wei": total_fee,
            "native_fee_symbol": native_fee_symbol,
        }

    # Tracking detailed inflows and outflows per token
    from_inflows: Dict[str, int] = defaultdict(int)
    from_outflows: Dict[str, int] = defaultdict(int)
    to_inflows: Dict[str, int] = defaultdict(int)
    to_outflows: Dict[str, int] = defaultdict(int)
    union_inflows: Dict[str, int] = defaultdict(int)
    union_outflows: Dict[str, int] = defaultdict(int)

    all_tokens: Set[str] = set()

    for tr in transfers:
        tok = tr["token"]
        val = tr["value"]
        src = tr["from"]
        dst = tr["to"]
        all_tokens.add(tok)

        if src == tx_from:
            from_outflows[tok] += val
        if dst == tx_from:
            from_inflows[tok] += val

        if src == tx_to:
            to_outflows[tok] += val
        if dst == tx_to:
            to_inflows[tok] += val

        # Union accounts for internal transfers between from and to canceling out
        is_src_in_union = src in (tx_from, tx_to)
        is_dst_in_union = dst in (tx_from, tx_to)

        if is_src_in_union and not is_dst_in_union:
            union_outflows[tok] += val
        elif is_dst_in_union and not is_src_in_union:
            union_inflows[tok] += val

    from_deltas = {tok: from_inflows[tok] - from_outflows[tok] for tok in all_tokens}
    to_deltas = {tok: to_inflows[tok] - to_outflows[tok] for tok in all_tokens}
    union_deltas = {tok: union_inflows[tok] - union_outflows[tok] for tok in all_tokens}

    to_non_zero = {t: amt for t, amt in to_deltas.items() if abs(amt) > dust_threshold_wei}
    union_non_zero = {t: amt for t, amt in union_deltas.items() if abs(amt) > dust_threshold_wei}

    # Check closed-loop first principles:
    # A true cyclic arbitrage REQUIRES:
    # 1. The target entity MUST have BOTH actual outflow (spending/borrowing/trading out)
    #    AND actual inflow (receiving back). Single-sided airdrop or deposit is NOT a cycle!
    # 2. All other tokens must have net delta <= dust.
    # 3. Even with single token net delta, until on-chain pool identities & directions are verified,
    #    it is only a DIAGNOSTIC single-asset candidate, NOT an authenticated strict closed-loop route.
    diagnostic_single_asset = False
    cycle_asset = None
    net_asset_delta = None
    is_airdrop_or_unilateral = False

    target_non_zero = to_non_zero if to_non_zero else union_non_zero
    target_inflows = to_inflows if to_non_zero else union_inflows
    target_outflows = to_outflows if to_non_zero else union_outflows

    if len(target_non_zero) == 1:
        candidate_tok, candidate_net = next(iter(target_non_zero.items()))
        tok_in = target_inflows.get(candidate_tok, 0)
        tok_out = target_outflows.get(candidate_tok, 0)

        # Boundary check: Must have BOTH inflow > 0 and outflow > 0
        if tok_in > 0 and tok_out > 0:
            diagnostic_single_asset = True
            cycle_asset = candidate_tok
            net_asset_delta = candidate_net
        else:
            is_airdrop_or_unilateral = True

    # Classification determination
    # Strict closed loop routes REQUIRE on-chain verified hop-by-hop pool registry.
    # Therefore, is_strict_closed_loop is strictly False until pool registry & direction are proven.
    is_strict_closed_loop = False

    if not transfers:
        classification = "UNKNOWN_EMPTY_TRANSFERS"
    elif is_airdrop_or_unilateral:
        classification = "SINGLE_SIDED_TRANSFER_WITHOUT_OUTFLOW_OR_INFLOW"
    elif diagnostic_single_asset:
        if net_asset_delta > 0:
            classification = "DIAGNOSTIC_SINGLE_ASSET_SURPLUS_UNVERIFIED_POOL"
        elif net_asset_delta < 0:
            classification = "DIAGNOSTIC_SINGLE_ASSET_DEFICIT_UNVERIFIED_POOL"
        else:
            classification = "DIAGNOSTIC_SINGLE_ASSET_ZERO_UNVERIFIED_POOL"
    else:
        classification = "MULTI_ASSET_UNCLOSED_OR_BREAK"

    # Fee fields calculation
    gas_used = hexint(receipt.get("gasUsed"))
    effective_price = hexint(receipt.get("effectiveGasPrice"))
    l1_fee = hexint(receipt.get("l1Fee"))
    exec_fee = (gas_used * effective_price) if (gas_used is not None and effective_price is not None) else None

    # Strict: Missing L1 fee on L2 cannot fallback exec_fee to total_fee!
    # If l1Fee is absent, total_fee_wei is None (UNKNOWN)
    total_fee = (exec_fee + l1_fee) if (exec_fee is not None and l1_fee is not None) else None

    return {
        "tx_hash": tx_hash.lower(),
        "from_signer": tx_from,
        "to_recipient": tx_to,
        "block_number": hexint(receipt.get("blockNumber")),
        "transaction_index": hexint(receipt.get("transactionIndex")),
        "status": hexint(receipt.get("status")),
        "transfer_count": len(transfers),
        "from_deltas": from_deltas,
        "to_deltas": to_deltas,
        "union_deltas": union_deltas,
        "to_inflows": dict(to_inflows),
        "to_outflows": dict(to_outflows),
        "is_strict_closed_loop": is_strict_closed_loop,
        "diagnostic_single_asset": diagnostic_single_asset,
        "cycle_asset": cycle_asset,
        "net_asset_delta": net_asset_delta,
        "classification": classification,
        "gas_used": gas_used,
        "effective_gas_price_wei": effective_price,
        "execution_fee_wei": exec_fee,
        "l1_fee_wei": l1_fee,
        "total_fee_wei": total_fee,
        "native_fee_symbol": native_fee_symbol,
    }
