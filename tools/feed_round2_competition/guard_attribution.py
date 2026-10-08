#!/usr/bin/env python3
"""Evidence-bounded attribution for an on-chain StaticPoolGuard skip.

This module reads no files and performs no RPC. A price match is evidence of a
state value at a swap log; it is not proof of a profitable trade or a causal
root cause. Missing coverage and unsupported V2 reserve guards remain UNKNOWN.
"""
from __future__ import annotations

import re
from typing import Any

EXECUTE_GUARDED_SELECTOR = "38c73b70"
ARBSKIPPED_TOPIC = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
V3_SWAP_TOPICS = {
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
}
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


def _int(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value, 16) if isinstance(value, str) and value.lower().startswith("0x") else int(value)
    except (TypeError, ValueError):
        return None


def _hex_bytes(value):
    if not isinstance(value, str):
        return None
    text = value[2:] if value.startswith("0x") else value
    if len(text) % 2 or not re.fullmatch(r"[0-9a-fA-F]*", text):
        return None
    try:
        return bytes.fromhex(text)
    except ValueError:
        return None


def decode_static_pool_guards(calldata):
    """Decode the StaticPoolGuard[] argument of selector 0x38c73b70.

    Layout matches the observed ABI: argument word 1 is the dynamic-array
    offset, then six static 32-byte words per guard: kind,target,pool_id,lo,hi,which.
    Invalid or unsupported calldata returns an empty list, never guessed guards.
    """
    if not isinstance(calldata, str) or not calldata.lower().startswith("0x" + EXECUTE_GUARDED_SELECTOR):
        return []
    raw = _hex_bytes(calldata[10:])
    if raw is None or len(raw) < 64:
        return []
    offset = int.from_bytes(raw[32:64], "big")
    if offset % 32 or offset + 32 > len(raw):
        return []
    count = int.from_bytes(raw[offset:offset + 32], "big")
    start = offset + 32
    if count > 32 or start + count * 192 > len(raw):
        return []
    guards = []
    for i in range(count):
        p = start + i * 192
        word = lambda j: raw[p + j * 32:p + (j + 1) * 32]
        kind = int.from_bytes(word(0), "big")
        target = "0x" + word(1)[12:].hex()
        pool_id = "0x" + word(2).hex()
        lo = int.from_bytes(word(3), "big")
        hi = int.from_bytes(word(4), "big")
        which = int.from_bytes(word(5), "big")
        if lo > hi:
            return []
        guards.append({"index": i, "kind": kind, "target": target, "pool_id": pool_id,
                       "lo": lo, "hi": hi, "lo_decimal": str(lo), "hi_decimal": str(hi), "which": which,
                       "pool_key": pool_id.lower() if kind == 3 else target.lower()})
    return guards


def decode_arb_skipped(own_transaction, receipt):
    """Return the unique executor-emitted ArbSkipped guard index and observed value."""
    executor = str(own_transaction.get("to") or "").lower()
    tx_hash = str(own_transaction.get("hash") or own_transaction.get("transactionHash") or "").lower()
    if not executor or not isinstance(receipt, dict):
        return None
    receipt_tx = str(receipt.get("transactionHash") or "").lower()
    if tx_hash and receipt_tx and tx_hash != receipt_tx:
        return None
    status = _int(receipt.get("status"))
    if status is not None and status != 1:
        return None
    found = []
    for log in receipt.get("logs") or []:
        topics = [str(t).lower() for t in (log.get("topics") or [])]
        if str(log.get("address") or "").lower() != executor or topics != [ARBSKIPPED_TOPIC]:
            continue
        data = _hex_bytes(log.get("data"))
        if data is None or len(data) != 64:
            continue
        found.append({"guard_index": int.from_bytes(data[:32], "big"),
                      "observed": int.from_bytes(data[32:], "big"),
                      "emitter": executor,
                      "tx_hash": str(log.get("transactionHash") or receipt_tx or tx_hash).lower() or None,
                      "block": _int(log.get("blockNumber", receipt.get("blockNumber"))),
                      "transaction_index": _int(log.get("transactionIndex", receipt.get("transactionIndex")))})
    return found[0] if len(found) == 1 else None


def _normalize_blocktx(blocktx):
    if not isinstance(blocktx, dict):
        return {}, {}
    coverage = blocktx.get("coverage") or blocktx.get("_coverage") or {}
    blocks = blocktx.get("blocks") if isinstance(blocktx.get("blocks"), dict) else blocktx
    normalized = {}
    for key, value in blocks.items():
        if key in ("coverage", "_coverage", "blocks"):
            continue
        bn = _int(key)
        if bn is None:
            continue
        if isinstance(value, dict):
            txs = value.get("transactions") or value.get("txs") or []
        else:
            txs = value if isinstance(value, list) else []
        txmap = {}
        for i, tx in enumerate(txs):
            if isinstance(tx, dict):
                h = str(tx.get("hash") or tx.get("transactionHash") or "").lower()
                idx = _int(tx.get("transactionIndex", tx.get("index", i)))
            elif isinstance(tx, str):
                h, idx = tx.lower(), i
            else:
                continue
            if h:
                txmap[h] = idx
        normalized[bn] = txmap
    return normalized, coverage if isinstance(coverage, dict) else {}


def _guard_match(log, guard):
    topics = [str(x).lower() for x in (log.get("topics") or [])]
    address = str(log.get("address") or "").lower()
    if guard["kind"] == 3:
        return address == V4_POOL_MANAGER and len(topics) > 1 and topics[0] == V4_SWAP_TOPIC and topics[1] == guard["pool_id"].lower()
    if guard["kind"] == 2:
        return address == guard["target"].lower() and bool(topics) and topics[0] in V3_SWAP_TOPICS
    return False


def _swap_state(log):
    topics = [str(x).lower() for x in (log.get("topics") or [])]
    address = str(log.get("address") or "").lower()
    if topics and topics[0] in V3_SWAP_TOPICS:
        pool_type = "V3_OR_ALGEBRA"
    elif topics and topics[0] == V4_SWAP_TOPIC and address == V4_POOL_MANAGER:
        pool_type = "V4"
    else:
        return None, "UNSUPPORTED_SWAP_ABI"
    raw = _hex_bytes(log.get("data"))
    if raw is None or len(raw) < 96:
        return None, "MALFORMED_SWAP_DATA"
    value = int.from_bytes(raw[64:96], "big")
    if value >= 1 << 160:
        return None, "SQRT_PRICE_OUT_OF_UINT160"
    return value, pool_type


def _coverage_complete(coverage, quote_block, landing_block, guard):
    """Prove selected-pool log coverage over qb..landing; absence is not success."""
    if not isinstance(coverage, dict) or coverage.get("no_rpc_error") is not True:
        return False, "missing_or_failed_rpc_coverage"
    if coverage.get("empty_blocks_are_successfully_queried") is not True:
        return False, "empty_block_coverage_not_proven"
    queried = {_int(x) for x in coverage.get("queried_blocks", [])}
    if quote_block is None or landing_block is None or landing_block < quote_block or landing_block - quote_block > 512:
        return False, "invalid_or_unbounded_block_range"
    expected = set(range(quote_block, landing_block + 1))
    if not expected.issubset(queried):
        return False, "block_range_not_fully_queried"
    pool_keys = {str(x).lower() for x in coverage.get("pool_keys", [])}
    if guard["pool_key"] not in pool_keys:
        return False, "failed_guard_pool_not_in_coverage"
    if _int(coverage.get("successful_queries")) in (None, 0):
        return False, "successful_query_count_missing"
    return True, "selected_pool_and_block_range_covered"


def attribute_guard_skip(own_transaction, receipt, quote_block, selected_logs, blocktx):
    """Classify only supported, position-resolved pool sqrt-price evidence.

    `selected_logs` may be a list or `{logs: [...], coverage: {...}}`. Coverage
    may also be supplied as `blocktx['coverage']`. The blocktx map can be keyed
    by integer/hex block number or use `{blocks: {...}, coverage: {...}}`.
    """
    guards = decode_static_pool_guards(own_transaction.get("input"))
    skipped = decode_arb_skipped(own_transaction, receipt)
    base = {"schema": "t006.guard_attribution.v1", "classification": "UNKNOWN",
            "evidence_label": None, "reason": "insufficient_evidence", "guards": guards,
            "failed_guard": None, "receipt_observed": None, "coverage": {"complete": False},
            "price_states": [], "classified_evidence": None,
            "root_cause_established": False,
            "scope": "state-value evidence classification only; no root-cause, profit, or arbitrage claim"}
    if not guards:
        base["reason"] = "guard_calldata_undecodable_or_unsupported_selector"
        return base
    if skipped is None:
        base["reason"] = "unique_executor_emitted_ArbSkipped_receipt_not_proven"
        return base
    if skipped["guard_index"] >= len(guards):
        base["reason"] = "receipt_guard_index_out_of_range"
        base["receipt_observed"] = skipped
        return base
    guard = guards[skipped["guard_index"]]
    base["failed_guard"] = guard
    inside_observed = guard["lo"] <= skipped["observed"] <= guard["hi"]
    base["receipt_observed"] = {**skipped, "inside_guard": inside_observed,
                                "value_decimal": str(skipped["observed"])}
    if guard["kind"] == 1:
        base["reason"] = "V2_reserve_state_not_measured"
        return base
    if guard["kind"] not in (2, 3) or guard["which"] != 0:
        base["reason"] = "unsupported_guard_kind_or_state_selector"
        return base

    own_hash = str(own_transaction.get("hash") or own_transaction.get("transactionHash") or "").lower()
    landing = _int(receipt.get("blockNumber"))
    own_index = _int(receipt.get("transactionIndex"))
    if own_index is None:
        own_index = _int(own_transaction.get("transactionIndex"))
    if landing is None:
        landing = skipped.get("block")
    qb = _int(quote_block)
    logs_coverage = selected_logs.get("coverage", {}) if isinstance(selected_logs, dict) else {}
    logs = selected_logs.get("logs", []) if isinstance(selected_logs, dict) else selected_logs
    logs = logs if isinstance(logs, list) else []
    block_map, block_coverage = _normalize_blocktx(blocktx)
    coverage = logs_coverage or block_coverage
    complete, coverage_reason = _coverage_complete(coverage, qb, landing, guard)
    base["coverage"] = {"complete": complete, "reason": coverage_reason,
                         "quote_block": qb, "landing_block": landing,
                         "queried_blocks": sorted(_int(x) for x in coverage.get("queried_blocks", []) if _int(x) is not None) if isinstance(coverage, dict) else []}

    states = []
    for log in logs:
        if not _guard_match(log, guard):
            continue
        bn = _int(log.get("blockNumber", log.get("block")))
        tx_hash = str(log.get("transactionHash") or log.get("tx_hash") or "").lower()
        idx = _int(log.get("transactionIndex", log.get("tx_index")))
        if idx is None and bn is not None and tx_hash:
            idx = block_map.get(bn, {}).get(tx_hash)
        log_idx = _int(log.get("logIndex", log.get("log_index")))
        value, pool_type = _swap_state(log)
        if bn is None or idx is None or value is None or qb is None or not (qb <= bn <= landing):
            continue
        before_own = (bn < landing or (bn == landing and own_index is not None and idx < own_index))
        states.append({"block": bn, "transaction_index": idx, "log_index": log_idx,
                       "source_tx": tx_hash or None, "pool_type": pool_type,
                       "sqrt_price_x96": str(value), "inside_guard": guard["lo"] <= value <= guard["hi"],
                       "before_own_transaction": before_own})
    states.sort(key=lambda x: (x["block"], x["transaction_index"], -1 if x["log_index"] is None else x["log_index"]))
    base["price_states"] = states
    if not inside_observed:
        base["evidence_label"] = "RECEIPT_OBSERVED_OUTSIDE_FAILED_GUARD"
    else:
        base["reason"] = "receipt_observed_value_is_inside_decoded_failed_guard_bounds"
        return base

    matching = [s for s in states if int(s["sqrt_price_x96"]) == skipped["observed"] and s["before_own_transaction"]]
    later_matches = [s for s in matching if qb is not None and s["block"] > qb]
    if later_matches:
        base["evidence_label"] = "LATER_BLOCK_PRICE_MATCH" if later_matches[-1]["block"] < landing else "SAME_BLOCK_PRICE_MATCH"

    # A last swap in qb establishes qb-close price only when the selected pool
    # log query covers the complete block and there is at least one such swap.
    qb_states = [s for s in states if s["block"] == qb]
    if complete and qb_states:
        qb_close = qb_states[-1]
        base["qb_close_state"] = qb_close
        if not qb_close["inside_guard"]:
            base["classification"] = "QUOTE_GUARD_ALREADY_INVALID_AT_QB_CLOSE"
            base["reason"] = "covered_qb_block_last_swap_was_outside_guard"
            base["classified_evidence"] = qb_close
            return base
    else:
        base["qb_close_state"] = None
        base["qb_close_reason"] = "no_qb_swap_state_or_selected_pool_coverage_incomplete"

    prior_same = [s for s in matching if s["block"] == landing]
    if complete and prior_same and own_index is not None:
        base["classification"] = "PRIOR_SAME_BLOCK_POOL_MOVE"
        base["reason"] = "covered_pre_own_same_block_swap_price_matches_receipt_observed"
        base["classified_evidence"] = prior_same[-1]
        return base
    later_prior = [s for s in matching if qb is not None and qb < s["block"] < landing]
    if complete and later_prior:
        base["classification"] = "LATER_BLOCK_POOL_MOVE"
        base["reason"] = "covered_intervening_block_swap_price_matches_receipt_observed"
        base["classified_evidence"] = later_prior[-1]
        return base
    base["reason"] = coverage_reason if not complete else "no_covered_swap_state_matches_receipt_observed"
    return base
