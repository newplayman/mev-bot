#!/usr/bin/env python3
"""
tools/feed_stage0_t002_analysis.py -- Bounded Offline Stage 0 Analyzer.

Conforms strictly to Anti-Falsification Rules:
1. No pre-written conclusion sentences. All statements are dynamically assembled
   from metric variables and flip with data changes. Negative results are acceptable and expected.
2. No adjectives without computations. Comparisons provide exact values and deltas.
3. Explicit DEGENERATE handling when denominators are near zero or sample size n is too small.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import rlp
from Crypto.Hash import keccak
from eth_account import Account

from tools.feed_stage0_decoder import (
    DecodedTransaction,
    FeedStage0Decoder,
    FeedL2Parser,
    decode_raw_signed_transaction,
    compare_block_transactions,
    BlockComparisonRecord,
    load_rpc_signed_index,
    keccak256,
    L1_MSG_KIND_L2_MESSAGE,
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_SIGNED_TX,
)


# ---------------------------------------------------------------------------
# Canonical Engine Event Topics & Addresses
# ---------------------------------------------------------------------------

TOPIC_V2_SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
TOPIC_V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TOPIC_PANCAKE_V3_SWAP = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

CONFIGURED_CANONICAL_ROUTERS = {
    "0xcaf681a66d020601342297493863e78c959e5cb2": "Uniswap V3 SwapRouter02 (contracts.toml)",
    "0x8876789976decbfcbbbe364623c63652db8c0904": "Uniswap Universal Router (pool_registry.py)",
}

CONFIGURED_ENTRYPOINT_TARGET_HINTS = {
    # Repository test_wp5_classifier_regression.py:7 address hint only; deployment/version not verified.
    "0x4337084d9e255ff0702461cf8895ce9e3b5ff108": "repository ERC4337 address hint; identity unverified",
}

MULTICALL_SELECTORS = {
    "0xac9650d8": "multicall8",
    "0x5ae401dc": "multicall_deadline",
    "0x765e827f": "entrypoint_handleOps",
}

DIRECT_POOL_SELECTORS = {
    "0x022c0d9f": "v2_swap",
    "0x128acb08": "v3_swap",
}

ZERO_ADDRESS_HOOK = "0x0000000000000000000000000000000000000000"


# ---------------------------------------------------------------------------
# Statistics Helper (Continuous linear interpolation quantile)
# ---------------------------------------------------------------------------

def calc_interpolated_stats(values: List[float], min_sample_size: int = 30) -> Dict[str, Any]:
    n = len(values)
    if n == 0:
        return {
            "n": 0,
            "min": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "max": None,
            "mean": None,
            "std": None,
            "negative_n": 0,
            "zero_n": 0,
            "status": "DEGENERATE",
            "reason": "n = 0",
        }

    vals = sorted(values)

    def percentile(p: float) -> float:
        if n == 1:
            return float(vals[0])
        k = (n - 1) * (p / 100.0)
        f = int(k)
        c = min(f + 1, n - 1)
        d = k - f
        return float(vals[f] + d * (vals[c] - vals[f]))

    mean_val = float(sum(vals) / n)
    if n > 1:
        var_val = float(sum((x - mean_val) ** 2 for x in vals) / (n - 1))
        std_val = float(math.sqrt(max(0.0, var_val)))
    else:
        var_val = 0.0
        std_val = 0.0

    neg_n = sum(1 for v in values if v < 0.0)
    zero_n = sum(1 for v in values if v == 0.0)

    if n < min_sample_size:
        status = "DEGENERATE"
        reason = f"n = {n} (< {min_sample_size}), sample size too small for quantile inference"
    elif var_val == 0.0:
        status = "DEGENERATE"
        reason = "variance is zero"
    else:
        status = "DESCRIPTIVE"
        reason = None

    res: Dict[str, Any] = {
        "n": n,
        "min": float(vals[0]),
        "p50": percentile(50.0),
        "p90": percentile(90.0),
        "p95": percentile(95.0),
        "max": float(vals[-1]),
        "mean": mean_val,
        "std": std_val,
        "negative_n": neg_n,
        "zero_n": zero_n,
        "status": status,
    }
    if reason:
        res["reason"] = reason
    return res


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass
class FeedTxEntry:
    tx_hash: str
    earliest_mono_ns: int
    earliest_wall_ns: int
    sequence_number: int
    encounter_ordinal: int
    raw_tx_bytes: Optional[bytes] = None
    tx_type: Optional[int] = None
    repeat_count: int = 1


@dataclass
class LogEventRecord:
    block_number: Optional[int]
    block_hash: Optional[str]
    tx_hash: str
    log_index: int
    mono_ns: int
    wall_ns: int
    venue_type: str  # V2 | V3 | V4
    pool_key: str
    topic0: str
    is_whitelist_pool: bool
    metadata_status: str  # METADATA_FOUND | METADATA_MISSING
    has_nonzero_hook: bool
    lead_ms: Optional[float] = None
    feed_matched: bool = False
    unmatched_reason: Optional[str] = None


@dataclass
class TxClassificationRecord:
    tx_hash: str
    matched_feed: bool
    top_target: Optional[str]
    top_category: str
    selector: Optional[str]
    touched_venues: List[str]
    touched_pools: List[str]
    v4_hook_status: str  # NO_V4 | HOOKED | NO_HOOK | UNKNOWN_METADATA
    lead_ms: Optional[float] = None
    sender_status: str = "NOT_RECOVERED_CLASSIFICATION_ONLY"


# ---------------------------------------------------------------------------
# Formal Inputs Loader
# ---------------------------------------------------------------------------

def load_formal_inputs(formal_inputs_path: Path) -> Tuple[Set[str], Dict[str, Dict[str, Any]]]:
    """Load pool_whitelist (set of lowercase hex) and watchlist metadata dict."""
    whitelist_pools: Set[str] = set()
    watchlist_pools: Dict[str, Dict[str, Any]] = {}

    if not formal_inputs_path.exists():
        raise FileNotFoundError(f"formal-inputs file not found: {formal_inputs_path}")

    with open(formal_inputs_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            doc = json.loads(line)
            name = doc.get("name")
            val = doc.get("value")
            if name == "pool_whitelist.json" and isinstance(val, list):
                for p in val:
                    if isinstance(p, str):
                        whitelist_pools.add(p.lower())
            elif name == "watchlist.json" and isinstance(val, dict):
                pools_obj = val.get("pools", {})
                if isinstance(pools_obj, dict):
                    for k, v in pools_obj.items():
                        if isinstance(k, str) and isinstance(v, dict):
                            watchlist_pools[k.lower()] = v

    return whitelist_pools, watchlist_pools


# ---------------------------------------------------------------------------
# Fast Stream Tx Extractor
# ---------------------------------------------------------------------------

def fast_extract_feed_txs(raw_l2_msg_b64: str, sequence_number: int) -> Tuple[List[Tuple[str, int, bytes, int]], List[Dict[str, Any]], Dict[str, int]]:
    """
    Decodes L2 payload, recursively extracts (tx_hash, encounter_ordinal, raw_tx_bytes, tx_type).
    Skips ECDSA recover unless needed later, maximizing stream processing throughput.
    Strictly reports malformed/unsupported items and kind inventory.
    """
    try:
        raw_bytes = base64.b64decode(raw_l2_msg_b64, validate=True)
    except Exception as ex:
        raise ValueError(f"invalid base64 in l2Msg: {ex}") from ex

    results: List[Tuple[str, int, bytes, int]] = []
    unsupported_items: List[Dict[str, Any]] = []
    kind_counts: Dict[str, int] = {}
    encounter_ordinal = 0

    def walk(b: bytes, depth: int) -> None:
        nonlocal encounter_ordinal
        if not b:
            raise ValueError("empty L2 sub-message")
        if depth > 16:
            raise ValueError("batch nesting exceeds maximum depth 16")

        kind = b[0]
        k_str = str(kind)
        kind_counts[k_str] = kind_counts.get(k_str, 0) + 1

        if kind == L2_MSG_KIND_BATCH:
            if depth >= 16:
                raise ValueError("batch nesting reaches Nitro maximum depth")
            body = b[1:]
            offset = 0
            body_len = len(body)
            while offset < body_len:
                if offset + 8 > body_len:
                    raise ValueError(f"batch truncated: length prefix shorter than 8 bytes at offset {offset}")
                seg_len = int.from_bytes(body[offset : offset + 8], "big")
                offset += 8
                if offset + seg_len > body_len:
                    raise ValueError(f"segment declares length {seg_len} but only {body_len - offset} remain")
                sub_bytes = body[offset : offset + seg_len]
                offset += seg_len
                walk(sub_bytes, depth + 1)
        elif kind == L2_MSG_KIND_SIGNED_TX:
            tx_bytes = b[1:]
            if not tx_bytes:
                raise ValueError("empty signed transaction payload")
            fb = tx_bytes[0]
            if fb == 0x03:
                unsupported_items.append({
                    "sequence_number": sequence_number,
                    "encounter_ordinal": encounter_ordinal,
                    "reason": "unsupported_tx_type_0x03_blobtx",
                })
                encounter_ordinal += 1
                return
            elif 0x64 <= fb < 0xC0:
                unsupported_items.append({
                    "sequence_number": sequence_number,
                    "encounter_ordinal": encounter_ordinal,
                    "reason": f"internal_arbitrum_tx_0x{fb:02x}",
                })
                encounter_ordinal += 1
                return
            elif fb not in (0x01, 0x02, 0x04) and fb < 0xC0:
                unsupported_items.append({
                    "sequence_number": sequence_number,
                    "encounter_ordinal": encounter_ordinal,
                    "reason": f"unknown_tx_prefix_0x{fb:02x}",
                })
                encounter_ordinal += 1
                return

            tx_hash = "0x" + keccak256(tx_bytes).hex()
            tx_type = 0 if fb >= 0xC0 else fb
            results.append((tx_hash, encounter_ordinal, tx_bytes, tx_type))
            encounter_ordinal += 1
        else:
            unsupported_items.append({
                "sequence_number": sequence_number,
                "encounter_ordinal": encounter_ordinal,
                "reason": f"unsupported_l2_kind_{kind}",
            })
            encounter_ordinal += 1

    walk(raw_bytes, 0)
    return results, unsupported_items, kind_counts


# ---------------------------------------------------------------------------
# Stream Analyzer Engine
# ---------------------------------------------------------------------------

def classify_known_system_message(message: Dict[str, Any]) -> Optional[str]:
    """Pinned Nitro parse_l2.go:59/67/76; validate structure, never synthesize internal hashes."""
    header = message.get("header", {})
    kind = header.get("kind")
    if kind not in (9, 12, 13):
        return None
    body = base64.b64decode(message.get("l2Msg", ""), validate=True)
    if len(body) > 256 * 1024:
        raise ValueError("system payload exceeds Nitro MaxL2MessageSize")
    if kind in (9, 12):
        rid = header.get("requestId")
        if not isinstance(rid, str) or not rid.startswith("0x") or len(rid) != 66 or len(bytes.fromhex(rid[2:])) != 32:
            raise ValueError("system requestId missing/malformed")
    if kind == 12:
        if len(body) != 52:
            raise ValueError("EthDeposit payload must contain address20/value32")
        return "EthDeposit"
    if kind == 9:
        if len(body) < 288 or int.from_bytes(body[256:288], "big") != len(body) - 288:
            raise ValueError("SubmitRetryable payload length mismatch")
        if int.from_bytes(body[192:224], "big") >= 2**64:
            raise ValueError("SubmitRetryable gasLimit exceeds uint64")
        return "SubmitRetryable"
    if len(body) not in (148, 156) or int.from_bytes(body[84:116], "big") >= 2**64:
        raise ValueError("BatchPostingReport fields truncated/nonuint64 batchNum")
    gas = message.get("batchGasCost")
    tokens = message.get("batchDataTokens")
    valid_gas = isinstance(gas, int) and not isinstance(gas, bool) and 0 <= gas < 2**64
    valid_tokens = isinstance(tokens, dict) and all(isinstance(tokens.get(k), int) and not isinstance(tokens.get(k), bool) and 0 <= tokens[k] < 2**64 for k in ("length", "nonzeros")) and tokens["nonzeros"] <= tokens["length"]
    if not (valid_gas or valid_tokens):
        raise ValueError("BatchPostingReport lacks valid gas metadata")
    return "BatchPostingReport"

class FeedStage0T002Analyzer:
    def __init__(
        self,
        formal_inputs_path: Path,
        capture_path: Path,
        outdir: Path,
    ):
        self.formal_inputs_path = formal_inputs_path
        self.capture_path = capture_path
        self.outdir = outdir

        # Load metadata
        self.whitelist_pools, self.watchlist_pools = load_formal_inputs(formal_inputs_path)

        # Inventory trackers
        self.start_record: Optional[Dict[str, Any]] = None
        self.channels_ready_record: Optional[Dict[str, Any]] = None
        self.end_record: Optional[Dict[str, Any]] = None

        self.feed_tx_index: Dict[str, FeedTxEntry] = {}
        self.feed_frame_count = 0
        self.feed_message_count = 0
        self.feed_tx_total_count = 0
        self.feed_repeat_tx_count = 0
        self.feed_sequence_numbers: Set[int] = set()
        self.feed_sequence_hashes: List[Tuple[int, str]] = []
        self.feed_seq_hashes: Dict[int, List[str]] = defaultdict(list)
        self.feed_valid_sequences: Set[int] = set()
        self.feed_sequence_signatures: Dict[int, Tuple[str, ...]] = {}
        self.feed_sequence_conflicts: List[Dict[str, Any]] = []

        self.tx_type_counts: Counter[int] = Counter()
        self.internal_tx_count = 0
        self.system_message_records: List[Dict[str, Any]] = []
        self.unsupported_items: List[Dict[str, Any]] = []
        self.frame_decode_errors: List[Dict[str, Any]] = []

        # Logs records
        self.log_event_records: List[LogEventRecord] = []
        self.seen_log_keys: Set[Tuple[Any, str, int]] = set()
        self.log_removed_count = 0
        self.non_swap_log_count = 0

        # RPC Block index for sampled validation
        self.rpc_blocks: Dict[int, List[Dict[str, Any]]] = {}
        self.rpc_block_meta: Dict[int, Dict[str, Any]] = {}
        self.head_hashes: Dict[int, str] = {}
        self.subscription_acks: List[Dict[str, Any]] = []
        self.capture_errors: List[Dict[str, Any]] = []
        self.guard_records: List[Dict[str, Any]] = []
        self.eof_records: List[Dict[str, Any]] = []
        self.gap_records: List[Dict[str, Any]] = []

    def _open_stream(self, path: Path) -> Iterable[str]:
        if str(path).endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    yield line
        else:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    yield line

    def run_stream_ingest(self) -> None:
        """Stream JSONL and dispatch per record kind."""
        for line_idx, line in enumerate(self._open_stream(self.capture_path)):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                doc = json.loads(line_str)
            except Exception as ex:
                self.frame_decode_errors.append({
                    "line_index": line_idx,
                    "error": f"JSON parse error: {ex}",
                })
                continue

            kind = doc.get("kind")
            mono_ns = doc.get("mono_ns", 0)
            wall_ns = doc.get("wall_ns", 0)

            if kind == "start":
                self.start_record = doc
            elif kind == "channels_ready":
                self.channels_ready_record = doc
            elif kind == "end":
                self.end_record = doc
            elif kind == "feed":
                self._handle_feed_record(doc, line_idx)
            elif kind == "logs":
                self._handle_logs_record(doc, mono_ns, wall_ns)
            elif kind == "rpc_block":
                self._handle_rpc_block(doc)
            elif kind == "head":
                raw = doc.get("raw", {})
                if isinstance(raw, str):
                    try: raw = json.loads(raw)
                    except Exception: raw = {}
                result = raw.get("params", {}).get("result", raw)
                try:
                    n = int(result["number"], 16) if isinstance(result.get("number"), str) else int(result["number"])
                    self.head_hashes[n] = str(result["hash"]).lower()
                except Exception: pass
            elif kind == "subscription_ack": self.subscription_acks.append(doc)
            elif kind in ("error", "collector_error"): self.capture_errors.append(doc)
            elif kind in ("guard", "guard_trip"): self.guard_records.append(doc)
            elif kind in ("eof", "stream_eof"): self.eof_records.append(doc)
            elif kind in ("gap", "feed_gap", "log_gap"): self.gap_records.append(doc)

    def _handle_feed_record(self, doc: Dict[str, Any], line_idx: int) -> None:
        self.feed_frame_count += 1
        mono_ns = doc.get("mono_ns", 0)
        wall_ns = doc.get("wall_ns", 0)

        raw = doc.get("raw")
        if raw is None:
            self.frame_decode_errors.append({
                "line_index": line_idx,
                "error": "feed record missing raw field",
            })
            return

        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception as ex:
                self.frame_decode_errors.append({
                    "line_index": line_idx,
                    "error": f"feed raw string is invalid JSON: {ex}",
                })
                return

        if "confirmedSequenceNumberMessage" in raw:
            seq = raw["confirmedSequenceNumberMessage"].get("sequenceNumber")
            if seq is not None:
                self.feed_sequence_numbers.add(seq)
                self.feed_seq_hashes[seq]
            return

        messages = raw.get("messages")
        if not isinstance(messages, list):
            self.frame_decode_errors.append({
                "line_index": line_idx,
                "error": "feed raw missing messages list",
            })
            return

        for msg in messages:
            if not isinstance(msg, dict):
                continue
            self.feed_message_count += 1
            seq = msg.get("sequenceNumber")
            seq_valid = isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0
            if not seq_valid:
                self.frame_decode_errors.append({"line_index": line_idx, "sequence_number": seq, "error": "missing or invalid feed sequenceNumber"})
                seq = None
            if seq is not None:
                self.feed_sequence_numbers.add(seq)

            inner_msg = msg.get("message", {}).get("message", {})
            header = inner_msg.get("header", {})
            header_kind = header.get("kind")

            if header_kind != L1_MSG_KIND_L2_MESSAGE:
                try:
                    system_name = classify_known_system_message(inner_msg)
                except Exception as ex:
                    self.frame_decode_errors.append({"line_index": line_idx, "sequence_number": seq, "error": str(ex)})
                    continue
                if system_name:
                    if seq is None:
                        self.frame_decode_errors.append({"line_index": line_idx, "error": "system sequence missing"})
                        continue
                    prior = self.feed_sequence_signatures.get(seq)
                    if prior is not None and prior != ():
                        self.feed_sequence_conflicts.append({"sequence_number": seq, "reason": "system/signed sequence conflict"})
                    self.feed_sequence_signatures[seq] = ()
                    self.feed_valid_sequences.add(seq)
                    self.system_message_records.append({"sequence_number": seq, "header_kind": header_kind, "name": system_name, "mono_ns": mono_ns, "payload_bytes": len(base64.b64decode(inner_msg["l2Msg"])), "signed_user_count": 0, "internal_hashes_decoded": False})
                    continue
                self.unsupported_items.append({
                    "sequence_number": seq,
                    "encounter_ordinal": 0,
                    "reason": f"unsupported_l1_header_kind_{header_kind}",
                })
                continue

            l2_msg_b64 = inner_msg.get("l2Msg")
            if not l2_msg_b64:
                self.unsupported_items.append({
                    "sequence_number": seq,
                    "encounter_ordinal": 0,
                    "reason": "missing_l2Msg_payload",
                })
                continue

            try:
                tx_tuples, unsupp, _ = fast_extract_feed_txs(l2_msg_b64, seq if seq is not None else -1)
            except Exception as ex:
                self.frame_decode_errors.append({
                    "line_index": line_idx,
                    "sequence_number": seq,
                    "error": f"L2 decode failure: {ex}",
                })
                continue

            if seq is not None and not unsupp: self.feed_valid_sequences.add(seq)
            sequence_new = seq is not None and seq not in self.feed_sequence_signatures
            if seq is not None:
                signature = tuple(tx[0] for tx in tx_tuples)
                prior = self.feed_sequence_signatures.get(seq)
                if prior is not None and prior != signature:
                    self.feed_sequence_conflicts.append({"sequence_number": seq, "previous_hashes": list(prior), "new_hashes": list(signature)})
                elif prior is not None:
                    pass  # exact repeated notification; keep its first sequence/hash ordering only
                else:
                    self.feed_sequence_signatures[seq] = signature

            self.unsupported_items.extend(unsupp)
            for u in unsupp:
                if "internal_arbitrum_tx" in u["reason"]:
                    self.internal_tx_count += 1

            for tx_h, enc_ord, tx_bytes, t_type in tx_tuples:
                if sequence_new:
                    self.feed_sequence_hashes.append((seq, tx_h))
                    self.feed_seq_hashes[seq].append(tx_h)
                self.feed_tx_total_count += 1
                self.tx_type_counts[t_type] += 1

                if tx_h in self.feed_tx_index:
                    self.feed_repeat_tx_count += 1
                    # Keep earliest original arrival
                    entry = self.feed_tx_index[tx_h]
                    entry.repeat_count += 1
                    if mono_ns < entry.earliest_mono_ns:
                        entry.earliest_mono_ns = mono_ns
                        entry.earliest_wall_ns = wall_ns
                        entry.sequence_number = seq if seq is not None else entry.sequence_number
                        entry.encounter_ordinal = enc_ord
                else:
                    self.feed_tx_index[tx_h] = FeedTxEntry(
                        tx_hash=tx_h,
                        earliest_mono_ns=mono_ns,
                        earliest_wall_ns=wall_ns,
                        sequence_number=seq if seq is not None else -1,
                        encounter_ordinal=enc_ord,
                        raw_tx_bytes=tx_bytes,
                        tx_type=t_type,
                    )

    def _handle_logs_record(self, doc: Dict[str, Any], mono_ns: int, wall_ns: int) -> None:
        raw = doc.get("raw", {})
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                return

        # raw can be a single log object or a list of logs or standard node WS subscription payload
        params = raw.get("params", {})
        result = params.get("result", raw if "topics" in raw else None)

        logs_list = [result] if isinstance(result, dict) else (result if isinstance(result, list) else [])
        for log_item in logs_list:
            if not isinstance(log_item, dict):
                continue
            if log_item.get("removed", False):
                self.log_removed_count += 1
                rh = str(log_item.get("transactionHash", "")).lower()
                ri = log_item.get("logIndex", "0x0")
                ri = int(ri, 16) if isinstance(ri, str) else int(ri)
                rb = str(log_item.get("blockHash", ""))
                self.log_event_records = [e for e in self.log_event_records if not (e.block_hash == rb and e.tx_hash == rh and e.log_index == ri)]
                self.seen_log_keys.discard((rb, rh, ri))
                continue

            tx_hash_raw = log_item.get("transactionHash")
            if not tx_hash_raw:
                continue
            tx_h = tx_hash_raw.lower()

            log_idx_raw = log_item.get("logIndex", "0x0")
            log_idx = int(log_idx_raw, 16) if isinstance(log_idx_raw, str) else int(log_idx_raw)

            b_num_raw = log_item.get("blockNumber")
            b_num = int(b_num_raw, 16) if isinstance(b_num_raw, str) else (int(b_num_raw) if b_num_raw else None)
            b_hash = log_item.get("blockHash")

            key = (b_hash or b_num, tx_h, log_idx)
            if key in self.seen_log_keys:
                continue
            self.seen_log_keys.add(key)

            topics = log_item.get("topics", [])
            if not topics or not isinstance(topics, list):
                continue
            t0 = topics[0].lower()
            addr = (log_item.get("address") or "").lower()

            # Classify event topic and pool target
            venue_type = None
            pool_key = None

            if t0 in (TOPIC_V2_SYNC, TOPIC_V2_SWAP):
                venue_type = "V2"
                pool_key = addr
            elif t0 in (TOPIC_V3_SWAP, TOPIC_PANCAKE_V3_SWAP):
                venue_type = "V3"
                pool_key = addr
            elif t0 == TOPIC_V4_SWAP and addr == V4_POOL_MANAGER_ADDRESS and len(topics) >= 2:
                venue_type = "V4"
                pool_key = topics[1].lower()
            else:
                self.non_swap_log_count += 1
                continue

            is_wl = pool_key in self.whitelist_pools
            meta_status = "METADATA_FOUND" if pool_key in self.watchlist_pools else "METADATA_MISSING"

            has_nonzero_hook = False
            if pool_key in self.watchlist_pools:
                h_val = (self.watchlist_pools[pool_key].get("hooks") or "").lower()
                has_nonzero_hook = (h_val != "" and h_val != ZERO_ADDRESS_HOOK)

            rec = LogEventRecord(
                block_number=b_num,
                block_hash=b_hash,
                tx_hash=tx_h,
                log_index=log_idx,
                mono_ns=mono_ns,
                wall_ns=wall_ns,
                venue_type=venue_type,
                pool_key=pool_key,
                topic0=t0,
                is_whitelist_pool=is_wl,
                metadata_status=meta_status,
                has_nonzero_hook=has_nonzero_hook,
                lead_ms=None,
                feed_matched=False,
                unmatched_reason=None,
            )
            self.log_event_records.append(rec)

    def _match_logs_with_feed(self) -> None:
        """Post-ingest match: accurately matches logs with feed regardless of stream line ordering."""
        for rec in self.log_event_records:
            if rec.tx_hash in self.feed_tx_index:
                rec.feed_matched = True
                f_entry = self.feed_tx_index[rec.tx_hash]
                rec.lead_ms = (rec.mono_ns - f_entry.earliest_mono_ns) / 1e6
            else:
                rec.feed_matched = False
                rec.unmatched_reason = "tx_not_in_feed_index"

    def _handle_rpc_block(self, doc: Dict[str, Any]) -> None:
        raw = doc.get("raw", {})
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                return
        res = raw.get("result", raw)
        if not isinstance(res, dict):
            return
        b_num_raw = res.get("number")
        if not b_num_raw:
            return
        b_num = int(b_num_raw, 16) if isinstance(b_num_raw, str) else int(b_num_raw)
        txs = res.get("transactions", [])
        if isinstance(txs, list):
            self.rpc_blocks[b_num] = txs
            self.rpc_block_meta[b_num] = res

    # -----------------------------------------------------------------------
    # Sampling Fullblock Exact Ordered Equality Check (>=200 sampled)
    # -----------------------------------------------------------------------
    def run_sampled_block_comparison(self) -> Dict[str, Any]:
        """
        Samples available fullblocks, compares against feed sequence transactions.
        Distinguishes exact fullblock vs ordered signed users equality.
        Explicitly isolates internal 0x64..0x7f transactions.
        """
        sampled_records: List[Dict[str, Any]] = []
        zero_user_valid_blocks = 0
        exact_matches = 0
        signed_user_exact_matches = 0
        ordered_subsequence_matches = 0
        mismatches = 0
        incomplete_metadata = 0
        unsupported_rpc_types = 0

        # Calibrate sequence-to-block offset only when a full observed head hash confirms a block.
        offsets = Counter()
        tx_to_seqs: Dict[str, List[int]] = defaultdict(list)
        for seq, tx_hash in self.feed_sequence_hashes: tx_to_seqs[tx_hash].append(seq)
        for block_num, meta in self.rpc_block_meta.items():
            block_hash = str(meta.get("hash", "")).lower()
            if block_hash and self.head_hashes.get(block_num) == block_hash:
                for tx in self.rpc_blocks.get(block_num, []):
                    if isinstance(tx, dict):
                        for seq in tx_to_seqs.get(str(tx.get("hash", "")).lower(), []): offsets[block_num - seq] += 1
        offset = next(iter(offsets)) if len(offsets) == 1 else None
        feed_seq_txs: Dict[int, List[str]] = defaultdict(list)
        valid_block_numbers = set()
        if offset is not None:
            valid_block_numbers = {s + offset for s in self.feed_valid_sequences}
        for seq, tx_hash in self.feed_sequence_hashes:
            if offset is not None:
                feed_seq_txs[seq + offset].append(tx_hash)

        # Sort candidate blocks
        available_blocks = sorted(b for b in self.rpc_blocks if self.head_hashes.get(b) == str(self.rpc_block_meta.get(b, {}).get("hash", "")).lower())
        for b_num in available_blocks:
            rpc_txs = self.rpc_blocks[b_num]

            signed_rpc_hashes: List[str] = []
            internal_rpc_hashes: List[str] = []
            all_rpc_hashes: List[str] = []

            metadata_before, unknown_before = incomplete_metadata, unsupported_rpc_types
            for tx in rpc_txs:
                if isinstance(tx, dict):
                    h = str(tx.get("hash") or "").lower()
                    t_val = tx.get("type")
                    try:
                        t_int = int(str(t_val), 16) if isinstance(t_val, str) and t_val.startswith("0x") else int(t_val)
                    except Exception:
                        t_int = None
                elif isinstance(tx, str):
                    h = tx.lower()
                    t_int = None
                else:
                    h, t_int = "", None
                if not h or t_int is None:
                    mismatches += 1
                    incomplete_metadata += 1
                    continue
                all_rpc_hashes.append(h)
                if 0x64 <= t_int <= 0x7F:
                    internal_rpc_hashes.append(h)
                else:
                    signed_rpc_hashes.append(h)
                    if t_int not in (0, 1, 2, 4): unsupported_rpc_types += 1

            feed_hashes = feed_seq_txs.get(b_num, [])

            block_valid = (b_num in valid_block_numbers and incomplete_metadata == metadata_before and unsupported_rpc_types == unknown_before)
            if len(signed_rpc_hashes) == 0 and block_valid:
                zero_user_valid_blocks += 1

            # Exact signed equality check
            signed_exact = block_valid and (feed_hashes == signed_rpc_hashes)
            full_exact = block_valid and (feed_hashes == all_rpc_hashes)

            # Subsequence check
            it = iter(all_rpc_hashes)
            is_subseq = all(h in it for h in feed_hashes)

            if full_exact:
                exact_matches += 1
            if signed_exact:
                signed_user_exact_matches += 1
            elif is_subseq:
                ordered_subsequence_matches += 1
            else:
                mismatches += 1

            sampled_records.append({
                "block_number": b_num,
                "feed_tx_count": len(feed_hashes),
                "rpc_all_tx_count": len(all_rpc_hashes),
                "rpc_signed_tx_count": len(signed_rpc_hashes),
                "rpc_internal_tx_count": len(internal_rpc_hashes),
                "full_exact_match": full_exact,
                "eligible_complete_block": block_valid,
                "internal_type_counts": dict(Counter(t.get("type") for t in rpc_txs if isinstance(t, dict) and t.get("hash", "").lower() in internal_rpc_hashes)),
                "signed_user_exact_match": signed_exact,
                "ordered_subsequence_match": is_subseq,
            })

        n_sampled = len(sampled_records)
        gate_status = "PASS" if (n_sampled >= 200 and signed_user_exact_matches == n_sampled and offset is not None and not self.feed_sequence_conflicts and incomplete_metadata == 0 and unsupported_rpc_types == 0) else (
            "DEGENERATE" if n_sampled < 200 else "FAIL"
        )

        return {
            "n_sampled_blocks": n_sampled,
            "gate_200_required": 200,
            "gate_status": gate_status,
            "zero_user_valid_blocks": zero_user_valid_blocks,
            "exact_matches": exact_matches,
            "signed_user_exact_matches": signed_user_exact_matches,
            "ordered_subsequence_matches": ordered_subsequence_matches,
            "mismatches": mismatches,
            "records": sampled_records,
            "calibrated_sequence_offset": offset,
            "offset_votes": dict(offsets),
            "incomplete_rpc_metadata": incomplete_metadata,
            "unsupported_rpc_types": unsupported_rpc_types,
            "valid_feed_messages": len(self.feed_valid_sequences),
        }

    # -----------------------------------------------------------------------
    # Lead Times & Whitelist Intersections
    # -----------------------------------------------------------------------
    def compute_lead_time_distributions(self) -> Dict[str, Any]:
        """
        Calculates Lead Time for V2, V3, V4, Whitelist Intersections:
        - By Event
        - By Unique TX
        Preserves negative leads without fake unmatched times or outlier clipping.
        """
        # Filter for whitelist pools only
        ready = self.channels_ready_record.get("mono_ns") if self.channels_ready_record else None
        end = self.end_record.get("mono_ns") if self.end_record else None
        whitelist_events = [e for e in self.log_event_records if e.is_whitelist_pool and ready is not None and ready <= e.mono_ns and (end is None or e.mono_ns <= end)]

        # 1. Event Level Lead Times
        event_leads: Dict[str, List[float]] = {"all": [], "v2": [], "v3": [], "v4": []}
        event_unmatched_counts: Dict[str, int] = {"all": 0, "v2": 0, "v3": 0, "v4": 0}

        for e in whitelist_events:
            v_key = e.venue_type.lower()
            if e.feed_matched and e.lead_ms is not None:
                event_leads["all"].append(e.lead_ms)
                if v_key in event_leads:
                    event_leads[v_key].append(e.lead_ms)
            else:
                event_unmatched_counts["all"] += 1
                if v_key in event_unmatched_counts:
                    event_unmatched_counts[v_key] += 1

        # 2. Unique TX Level Lead Times
        tx_earliest_event: Dict[str, LogEventRecord] = {}
        tx_venue_event: Dict[Tuple[str, str], LogEventRecord] = {}
        for e in whitelist_events:
            if e.tx_hash not in tx_earliest_event:
                tx_earliest_event[e.tx_hash] = e
            else:
                # pick earlier mono_ns
                prev = tx_earliest_event[e.tx_hash]
                if e.mono_ns < prev.mono_ns:
                    tx_earliest_event[e.tx_hash] = e
            key = (e.tx_hash, e.venue_type)
            if key not in tx_venue_event or e.mono_ns < tx_venue_event[key].mono_ns:
                tx_venue_event[key] = e

        tx_leads: Dict[str, List[float]] = {"all": [], "v2": [], "v3": [], "v4": []}
        tx_unmatched_counts: Dict[str, int] = {"all": 0, "v2": 0, "v3": 0, "v4": 0}

        for tx_h, e in tx_earliest_event.items():
            v_key = e.venue_type.lower()
            if e.feed_matched and e.lead_ms is not None:
                tx_leads["all"].append(e.lead_ms)
            else:
                tx_unmatched_counts["all"] += 1
        for (tx_h, venue), e in tx_venue_event.items():
            key = venue.lower()
            if e.feed_matched and e.lead_ms is not None: tx_leads[key].append(e.lead_ms)
            else: tx_unmatched_counts[key] += 1

        stats_event = {k: calc_interpolated_stats(vals) for k, vals in event_leads.items()}
        for k in stats_event:
            stats_event[k]["unmatched_n"] = event_unmatched_counts[k]
            stats_event[k]["total_denominator"] = len(event_leads[k]) + event_unmatched_counts[k]

        stats_tx = {k: calc_interpolated_stats(vals) for k, vals in tx_leads.items()}
        for k in stats_tx:
            stats_tx[k]["unmatched_n"] = tx_unmatched_counts[k]
            stats_tx[k]["total_denominator"] = len(tx_leads[k]) + tx_unmatched_counts[k]

        return {
            "by_event": stats_event,
            "by_unique_tx": stats_tx,
            "whitelist_event_count": len(whitelist_events),
            "whitelist_unique_tx_count": len(tx_earliest_event),
        }

    # -----------------------------------------------------------------------
    # True Trigger TX Classification (Dual-Axis)
    # -----------------------------------------------------------------------
    def classify_trigger_transactions(self) -> Tuple[List[TxClassificationRecord], Dict[str, Any]]:
        """
        Classifies all trigger candidate transactions across two separate execution axes:
        - Axis A: Top-level Target (`tx.to`)
        - Axis B: Touched Pool Venue (V2 / V3 / V4 Hooked / V4 No-Hook / V4 Unknown Meta)
        """
        # Map all txs that touched whitelist pools
        touched_tx_events: Dict[str, List[LogEventRecord]] = defaultdict(list)
        ready = self.channels_ready_record.get("mono_ns") if self.channels_ready_record else None
        end = self.end_record.get("mono_ns") if self.end_record else None
        for e in self.log_event_records:
            if e.is_whitelist_pool and ready is not None and ready <= e.mono_ns and (end is None or e.mono_ns <= end):
                touched_tx_events[e.tx_hash].append(e)

        classified_records: List[TxClassificationRecord] = []
        top_category_counts: Counter[str] = Counter()
        venue_counts: Counter[str] = Counter()
        overlap_matrix: Dict[str, Counter[str]] = defaultdict(Counter)

        v4_hooked_count = 0
        v4_nohook_count = 0
        v4_unknown_metadata_count = 0

        for tx_h, ev_list in touched_tx_events.items():
            feed_entry = self.feed_tx_index.get(tx_h)
            matched = (feed_entry is not None)

            # Axis B: Touched pool venues
            touched_venues = sorted(list(set(e.venue_type for e in ev_list)))
            touched_pools = sorted(list(set(e.pool_key for e in ev_list)))

            # Hook status on touched pools
            has_v4 = any(e.venue_type == "V4" for e in ev_list)
            v4_hook_status = "NO_V4"
            if has_v4:
                v4_events = [e for e in ev_list if e.venue_type == "V4"]
                if any(e.has_nonzero_hook for e in v4_events):
                    v4_hook_status = "HOOKED"
                    v4_hooked_count += 1
                elif any(e.metadata_status == "METADATA_MISSING" for e in v4_events):
                    v4_hook_status = "UNKNOWN_METADATA"
                    v4_unknown_metadata_count += 1
                else:
                    v4_hook_status = "NO_HOOK"
                    v4_nohook_count += 1

            for v in touched_venues:
                venue_counts[v] += 1

            # Axis A: Top-level Target
            top_target = None
            top_category = "other_or_unclassified"
            selector = None

            if feed_entry and feed_entry.raw_tx_bytes:
                try:
                    dec_tx = decode_raw_signed_transaction(
                        feed_entry.raw_tx_bytes,
                        feed_entry.sequence_number,
                        feed_entry.encounter_ordinal,
                        recover_sender=False,
                    )
                    top_target = (dec_tx.to_address or "").lower()
                    inp = dec_tx.input_data or ""
                    selector = inp[:10].lower() if len(inp) >= 10 else None
                except Exception:
                    top_category = "decode_failed_unclassified"

            if top_target:
                # 1. Direct pool swap
                if top_target in self.whitelist_pools:
                    if selector in DIRECT_POOL_SELECTORS:
                        top_category = "direct_pool_swap"
                    else:
                        top_category = "direct_pool_nonstandard_selector"
                # 2. Configured router
                elif top_target in CONFIGURED_CANONICAL_ROUTERS:
                    top_category = "configured_router"
                # 3. Aggregator / Multicall
                elif top_target in CONFIGURED_ENTRYPOINT_TARGET_HINTS:
                    top_category = "entrypoint_target_hint_unverified"
                elif selector in MULTICALL_SELECTORS:
                    top_category = "aggregator_multicall_selector_heuristic"
                # 4. V4 Singleton directly
                elif top_target == V4_POOL_MANAGER_ADDRESS:
                    top_category = "v4_pool_manager_direct"
                else:
                    top_category = "other_or_unclassified"

            top_category_counts[top_category] += 1
            for v in touched_venues:
                overlap_matrix[top_category][v] += 1

            rep_lead = min((e.lead_ms for e in ev_list if e.lead_ms is not None), default=None)

            classified_records.append(TxClassificationRecord(
                tx_hash=tx_h,
                matched_feed=matched,
                top_target=top_target,
                top_category=top_category,
                selector=selector,
                touched_venues=touched_venues,
                touched_pools=touched_pools,
                v4_hook_status=v4_hook_status,
                lead_ms=rep_lead,
                sender_status="NOT_RECOVERED_CLASSIFICATION_ONLY",
            ))

        # Check genuine V4 exposure
        v4_total_exposed = v4_hooked_count + v4_nohook_count + v4_unknown_metadata_count
        exclude_hooked_v4_count = v4_hooked_count

        classification_summary = {
            "total_trigger_txs": len(touched_tx_events),
            "top_category_distribution": dict(top_category_counts),
            "venue_distribution": dict(venue_counts),
            "overlap_matrix": {k: dict(v) for k, v in overlap_matrix.items()},
            "v4_exposure": {
                "total_v4_txs": v4_total_exposed,
                "hooked_v4_txs": v4_hooked_count,
                "nohook_v4_txs": v4_nohook_count,
                "unknown_metadata_v4_txs": v4_unknown_metadata_count,
                "nonzero_hook_metadata_txs": v4_hooked_count,
            },
        }

        return classified_records, classification_summary

    # -----------------------------------------------------------------------
    # Run Full Pipeline & Deliver Artifacts
    # -----------------------------------------------------------------------
    def run_pipeline(self) -> Dict[str, Any]:
        self.run_stream_ingest()
        self._match_logs_with_feed()

        # Capture duration check (>= 7200s required)
        start_mono = self.start_record.get("mono_ns") if self.start_record else None
        ready_mono = self.channels_ready_record.get("mono_ns") if self.channels_ready_record else None
        end_mono = self.end_record.get("mono_ns") if self.end_record else None

        active_start_mono = ready_mono if ready_mono is not None else start_mono
        if ready_mono is not None and end_mono is not None and end_mono >= ready_mono:
            capture_duration_s = float(end_mono - active_start_mono) / 1e9
        else:
            capture_duration_s = 0.0

        end_status = str((self.end_record or {}).get("status", "MISSING"))
        is_duration_qualified = (ready_mono is not None and end_mono is not None and end_status == "COMPLETED" and capture_duration_s >= 7200.0)
        duration_status = "QUALIFIED" if is_duration_qualified else "LOW_DURATION"

        # Block verification
        block_verification = self.run_sampled_block_comparison()

        # Lead time distribution
        lead_time_distributions = self.compute_lead_time_distributions()

        # Classification
        tx_classified, class_summary = self.classify_trigger_transactions()

        # Antifalsification Metric-based dynamic verdict builder
        verdicts = []
        subscriptions_ok = len(self.subscription_acks) == 8
        non_internal_unsupported = [u for u in self.unsupported_items if "internal_arbitrum_tx" not in u.get("reason", "")]
        integrity_ok = not (self.frame_decode_errors or self.capture_errors or self.guard_records or self.gap_records or self.eof_records or non_internal_unsupported or self.feed_sequence_conflicts)
        if not is_duration_qualified:
            verdicts.append(f"CAPTURE_DURATION_{duration_status}: actual {capture_duration_s:.2f}s < required 7200.00s (delta {capture_duration_s - 7200.0:.2f}s)")
        else:
            verdicts.append(f"CAPTURE_DURATION_{duration_status}: actual {capture_duration_s:.2f}s >= required 7200.00s")

        if block_verification["gate_status"] == "PASS":
            verdicts.append(f"BLOCK_GATE_PASS: {block_verification['signed_user_exact_matches']}/{block_verification['n_sampled_blocks']} signed user exact matches")
        elif block_verification["gate_status"] == "DEGENERATE":
            verdicts.append(f"BLOCK_GATE_DEGENERATE: sampled {block_verification['n_sampled_blocks']} blocks < 200 required")
        else:
            verdicts.append(f"BLOCK_GATE_FAIL: {block_verification['mismatches']} mismatches out of {block_verification['n_sampled_blocks']} blocks")

        gates = {"duration": is_duration_qualified, "subscriptions": subscriptions_ok, "integrity": integrity_ok, "block_comparison": block_verification["gate_status"] == "PASS"}
        overall_status = "QUALIFIED" if all(gates.values()) else ("DEGENERATE" if block_verification["gate_status"] == "DEGENERATE" or capture_duration_s == 0 else "REJECTED")
        verdicts.append(f"SUBSCRIPTION_GATE_{'PASS' if subscriptions_ok else 'FAIL'}: successful_ack_count={len(self.subscription_acks)}")
        verdicts.append(f"INTEGRITY_GATE_{'PASS' if integrity_ok else 'FAIL'}: frame_errors={len(self.frame_decode_errors)} capture_errors={len(self.capture_errors)} guards={len(self.guard_records)} gaps={len(self.gap_records)} eof={len(self.eof_records)} unsupported_non_internal={len(non_internal_unsupported)} sequence_conflicts={len(self.feed_sequence_conflicts)}")

        result_payload = {
            "overall_status": overall_status,
            "verdicts": verdicts,
            "capture_duration_s": capture_duration_s,
            "capture_duration_status": duration_status,
            "end_status": end_status,
            "qualification_gates": gates,
            "statistics_scope": "completed ready-to-end window" if self.end_record else "PARTIAL observed records after ready; duration gate fails; no synthetic end",
            "classification_sender_recovery": "not performed; strict RLP target/input extraction only; decoder defaults to recovery",
            "configured_router_identity": "repository configuration targets; deployment not independently verified",
            "entrypoint_identity": "repository address hint only; deployment/version unverified",
            "feed_inventory": {
                "frames_count": self.feed_frame_count,
                "messages_count": self.feed_message_count,
                "unique_sequences_count": len(self.feed_sequence_numbers),
                "total_tx_encountered": self.feed_tx_total_count,
                "unique_tx_indexed": len(self.feed_tx_index),
                "repeat_tx_count": self.feed_repeat_tx_count,
                "tx_type_breakdown": {str(k): v for k, v in self.tx_type_counts.items()},
                "internal_arbitrum_tx_count": self.internal_tx_count,
                "known_system_header_count": len(self.system_message_records),
                "known_system_header_types": dict(Counter(r["name"] for r in self.system_message_records)),
                "unsupported_items_count": len(self.unsupported_items),
                "sequence_conflicts_count": len(self.feed_sequence_conflicts),
                "frame_decode_errors_count": len(self.frame_decode_errors),
                "capture_errors_count": len(self.capture_errors), "guard_count": len(self.guard_records),
                "gap_count": len(self.gap_records), "eof_count": len(self.eof_records),
            },
            "logs_inventory": {
                "total_candidate_events": len(self.log_event_records),
                "removed_events_discarded": self.log_removed_count,
                "non_swap_events_ignored": self.non_swap_log_count,
                "startup_events_excluded": sum(1 for e in self.log_event_records if self.channels_ready_record and e.mono_ns < self.channels_ready_record.get("mono_ns", 0)),
                "after_end_events_excluded": sum(1 for e in self.log_event_records if self.end_record and e.mono_ns > self.end_record.get("mono_ns", 0)),
                "whitelist_pool_events": sum(1 for e in self.log_event_records if e.is_whitelist_pool),
                "unknown_metadata_events": sum(1 for e in self.log_event_records if e.is_whitelist_pool and e.metadata_status == "METADATA_MISSING"),
            },
            "block_verification": block_verification,
            "lead_time_distributions": lead_time_distributions,
            "classification_summary": class_summary,
        }

        # Write artifacts
        self.outdir.mkdir(parents=True, exist_ok=True)
        res_json_path = self.outdir / "result.json"
        res_json_path.write_text(json.dumps(result_payload, indent=2), encoding="utf-8")

        (self.outdir / "system_messages.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.system_message_records), encoding="utf-8")

        # Distributions and comparisons
        dist_jsonl_path = self.outdir / "distributions_and_comparisons.jsonl"
        with dist_jsonl_path.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "lead_time_by_event", "data": lead_time_distributions["by_event"]}) + "\n")
            f.write(json.dumps({"type": "lead_time_by_unique_tx", "data": lead_time_distributions["by_unique_tx"]}) + "\n")
            for b_rec in block_verification["records"]:
                f.write(json.dumps({"type": "block_comparison", "data": b_rec}) + "\n")

        # Event lead times
        ev_jsonl_path = self.outdir / "event_lead_times.jsonl"
        with ev_jsonl_path.open("w", encoding="utf-8") as f:
            for ev in self.log_event_records:
                f.write(json.dumps(asdict(ev)) + "\n")

        # Tx lead times & classification
        tx_jsonl_path = self.outdir / "tx_lead_times.jsonl"
        with tx_jsonl_path.open("w", encoding="utf-8") as f:
            for tx_c in tx_classified:
                f.write(json.dumps(asdict(tx_c)) + "\n")

        return result_payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Feed Stage 0 T002 Bounded Offline Analyzer")
    parser.add_argument(
        "--formal-inputs",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl",
        help="Path to formal-inputs.jsonl",
    )
    parser.add_argument(
        "--capture",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/volume-pilot-feed.jsonl.gz",
        help="Path to capture feed / logs streaming JSONL or JSONL.GZ",
    )
    parser.add_argument(
        "--outdir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-logs",
        help="Output directory for results and JSONL dump",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    analyzer = FeedStage0T002Analyzer(
        formal_inputs_path=Path(args.formal_inputs),
        capture_path=Path(args.capture),
        outdir=Path(args.outdir),
    )
    res = analyzer.run_pipeline()
    print(f"Analysis complete. Overall status: {res['overall_status']}")
    for v in res["verdicts"]:
        print(f" - {v}")


if __name__ == "__main__":
    main()
