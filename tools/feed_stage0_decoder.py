#!/usr/bin/env python3
"""
tools/feed_stage0_decoder.py -- 独立离线 Arbitrum Sequencer Feed 解码器

功能：
1. 输入 JSONL 格式的 BroadcastFeedMessage 完整帧。
2. 严格检查外层 header.kind == 3 (L2Message)。
   若 header.kind != 3 (如 6 EndOfBlock, 7 L2FundedByL1, 8 RollupEvent, 9 SubmitRetryable, 11 Initialize, 12 EthDeposit, 13 BatchPostingReport 等)，
   显式标记为 unsupported_l1_header_kind，绝对不按 L2 解释，保留原始 sequenceNumber 与 encounter_ordinal，
   明确标注 ordinal 不是 RPC transactionIndex，不伪造 hash。
3. 严格 base64 校验解码 l2Msg。严格拒绝 malformed/截断/未知格式，不输出半份“成功”。
4. 支持 L2 kind 3 (8 字节大端长度前缀嵌套 batch，深度上限 16)、kind 4 (签名交易)。
   其余 L2 kind (0, 1, 2, 6, 7 等) 显式记录为 unsupported_l2_kind。
5. 使用 eth_account/eth_keys/rlp/Crypto 解析 legacy、type 1、type 2 等交易，
   恢复 hash, from, to, input, tx_type, nonce, value, gas_limit, chain_id 等字段。
   对 Arbitrum 系统/unsigned/deposit 交易不自行伪造 hash。
6. 支持与落盘的 eth_getBlockByNumber 进行双口径离线比对：
   - signed-subsequence (签名交易子序列匹配)
   - full-block-exact (全块完全逐笔匹配，若有系统交易差异必须报不一致)
7. 严格遵守反造假禁令：
   - 无硬编码结论句，所有结论句由判据变量拼装；
   - 无形容词替代计算，数值与差值明确；
   - 样本量不足或分母为 0 显式标记 DEGENERATE。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import rlp
from Crypto.Hash import keccak
from eth_account import Account


# ---------------------------------------------------------------------------
# Nitro 协议常量 (对照 OffchainLabs/nitro arbos/arbostypes & arbos/parse_l2.go)
# ---------------------------------------------------------------------------

# L1 Incoming Message Header Kinds
L1_MSG_KIND_L2_MESSAGE = 3
L1_MSG_KIND_END_OF_BLOCK = 6
L1_MSG_KIND_L2_FUNDED_BY_L1 = 7
L1_MSG_KIND_ROLLUP_EVENT = 8
L1_MSG_KIND_SUBMIT_RETRYABLE = 9
L1_MSG_KIND_BATCH_FOR_GAS_ESTIMATION = 10
L1_MSG_KIND_INITIALIZE = 11
L1_MSG_KIND_ETH_DEPOSIT = 12
L1_MSG_KIND_BATCH_POSTING_REPORT = 13

# L2 Message Kinds
L2_MSG_KIND_UNSIGNED_USER_TX = 0
L2_MSG_KIND_CONTRACT_TX = 1
L2_MSG_KIND_NONMUTATING_CALL = 2
L2_MSG_KIND_BATCH = 3
L2_MSG_KIND_SIGNED_TX = 4
L2_MSG_KIND_HEARTBEAT = 6
L2_MSG_KIND_SIGNED_COMPRESSED_TX = 7

MAX_BATCH_NESTING_DEPTH = 16

# 常见系统监控/非 feed 数据日志行类型集合
NON_FEED_LOG_KINDS = {
    "start", "child_start", "connected", "subscription_ack", "resource",
    "iostat", "pidstat", "mpstat", "head", "nitro_log", "progress",
    "channel_end", "child_end", "end", "feed_connected", "feed_summary",
}


def keccak256(data: bytes) -> bytes:
    """计算以太坊 Keccak-256 哈希。"""
    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()


# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------

@dataclass
class DecodedTransaction:
    """逐笔还原的 L2 签名交易。"""
    sequence_number: int
    encounter_ordinal: int  # 批内物理顺序，从 0 计数
    tx_hash: str
    from_address: Optional[str]
    to_address: Optional[str]
    value: int
    nonce: int
    gas_limit: int
    tx_type: int  # 0=legacy, 1=type1(EIP-2930), 2=type2(EIP-1559)
    input_data: str
    chain_id: Optional[int]
    gas_price: Optional[int] = None
    max_fee_per_gas: Optional[int] = None
    max_priority_fee_per_gas: Optional[int] = None
    access_list: Optional[list] = None
    authorization_list: Optional[list] = None
    note: str = "encounter_ordinal is the physical order within the feed batch, NOT the RPC transactionIndex"

    def to_dict(self) -> Dict[str, Any]:
        return json.loads(json.dumps(asdict(self), default=lambda v: "0x"+v.hex() if isinstance(v, bytes) else str(v)))


@dataclass
class UnsupportedItem:
    """未能作为 L2 签名交易解析的消息条目。"""
    sequence_number: int
    encounter_ordinal: int
    reason: str
    detail: Dict[str, Any] = field(default_factory=dict)
    note: str = "encounter_ordinal is the physical order within the feed batch, NOT the RPC transactionIndex"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FrameDecodeResult:
    """单帧解包与解码汇总。"""
    line_index: int
    sequence_number: Optional[int]
    status: str  # OK | ERROR | LOG_METADATA | MISSING_PAYLOAD | EMPTY
    transactions: List[DecodedTransaction] = field(default_factory=list)
    unsupported_items: List[UnsupportedItem] = field(default_factory=list)
    error_message: Optional[str] = None
    kind_counts: Dict[str, int] = field(default_factory=dict)
    sequence_numbers: List[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 交易解码逻辑 (Legacy / Type 1 / Type 2)
# ---------------------------------------------------------------------------

def decode_raw_signed_transaction(
    raw_tx_bytes: bytes,
    sequence_number: int,
    encounter_ordinal: int,
    recover_sender: bool = True,
) -> DecodedTransaction:
    """解析单笔已签名交易字节流，提取完整字段并恢复发起者地址。
    严格拒绝 malformed / 截断 / noncanonical RLP / 未知类型。
    """
    if not raw_tx_bytes:
        raise ValueError("empty raw transaction bytes")

    first_byte = raw_tx_bytes[0]
    tx_hash = "0x" + keccak256(raw_tx_bytes).hex()

    # 1. 校验交易类型前缀
    if first_byte == 0x03:
        raise ValueError("unsupported transaction type 3 (EIP-4844 BlobTx is not supported by Arbitrum feed)")
    elif 0x64 <= first_byte < 0xC0:
        raise ValueError(
            f"unsupported internal Arbitrum transaction type 0x{first_byte:02x}; "
            "system/unsigned/deposit hashes are not synthetically generated"
        )
    elif first_byte not in (0x01, 0x02, 0x04) and first_byte < 0xC0:
        raise ValueError(f"unsupported or unrecognized transaction prefix 0x{first_byte:02x}")

    # 2. 区分交易类型并解码 RLP
    if first_byte >= 0xC0:
        # Legacy Transaction
        try:
            items = rlp.decode(raw_tx_bytes)
        except Exception as ex:
            raise ValueError(f"malformed legacy transaction RLP: {ex}") from ex

        if not isinstance(items, list) or len(items) != 9:
            raise ValueError(f"legacy transaction RLP item count mismatch, expected 9, got {len(items)}")

        nonce_b, gas_price_b, gas_limit_b, to_b, value_b, data_b, v_b, r_b, s_b = items
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gas_price_b, "big")
        gas_limit = int.from_bytes(gas_limit_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(value_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(v_b, "big")

        chain_id = (v - 35) // 2 if v >= 35 else None
        tx_type = 0
        max_fee_per_gas = None
        max_priority_fee_per_gas = None
        access_list = None
        authorization_list = None

    elif first_byte == 0x01:
        # Type 1 (EIP-2930)
        payload = raw_tx_bytes[1:]
        try:
            items = rlp.decode(payload)
        except Exception as ex:
            raise ValueError(f"malformed type-1 transaction RLP: {ex}") from ex

        if not isinstance(items, list) or len(items) != 11:
            raise ValueError(f"type-1 transaction RLP item count mismatch, expected 11, got {len(items)}")

        chain_id_b, nonce_b, gas_price_b, gas_limit_b, to_b, value_b, data_b, access_list_raw, y_b, r_b, s_b = items
        chain_id = int.from_bytes(chain_id_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gas_price_b, "big")
        gas_limit = int.from_bytes(gas_limit_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(value_b, "big")
        input_data = "0x" + data_b.hex()
        tx_type = 1
        max_fee_per_gas = None
        max_priority_fee_per_gas = None
        access_list = access_list_raw
        authorization_list = None

    elif first_byte == 0x02:
        # Type 2 (EIP-1559)
        payload = raw_tx_bytes[1:]
        try:
            items = rlp.decode(payload)
        except Exception as ex:
            raise ValueError(f"malformed type-2 transaction RLP: {ex}") from ex

        if not isinstance(items, list) or len(items) != 12:
            raise ValueError(f"type-2 transaction RLP item count mismatch, expected 12, got {len(items)}")

        chain_id_b, nonce_b, max_prio_b, max_fee_b, gas_limit_b, to_b, value_b, data_b, access_list_raw, y_b, r_b, s_b = items
        chain_id = int.from_bytes(chain_id_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        max_prio = int.from_bytes(max_prio_b, "big")
        max_fee = int.from_bytes(max_fee_b, "big")
        gas_limit = int.from_bytes(gas_limit_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(value_b, "big")
        input_data = "0x" + data_b.hex()
        tx_type = 2
        gas_price = None
        max_fee_per_gas = max_fee
        max_priority_fee_per_gas = max_prio
        access_list = access_list_raw
        authorization_list = None

    else:
        # Type 4 (EIP-7702)
        payload = raw_tx_bytes[1:]
        try:
            items = rlp.decode(payload)
        except Exception as ex:
            raise ValueError(f"malformed type-4 transaction RLP: {ex}") from ex

        if not isinstance(items, list) or len(items) != 13:
            raise ValueError(f"type-4 transaction RLP item count mismatch, expected 13, got {len(items)}")

        chain_id_b, nonce_b, max_prio_b, max_fee_b, gas_limit_b, to_b, value_b, data_b, access_list_raw, auth_list_raw, y_b, r_b, s_b = items
        chain_id = int.from_bytes(chain_id_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        max_prio = int.from_bytes(max_prio_b, "big")
        max_fee = int.from_bytes(max_fee_b, "big")
        gas_limit = int.from_bytes(gas_limit_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(value_b, "big")
        input_data = "0x" + data_b.hex()
        tx_type = 4
        gas_price = None
        max_fee_per_gas = max_fee
        max_priority_fee_per_gas = max_prio
        access_list = access_list_raw
        authorization_list = auth_list_raw

    # 3. Sender recovery is optional for high-volume classification; decoder default remains strict.
    if recover_sender:
        try:
            from_address = Account.recover_transaction(raw_tx_bytes)
            if not from_address or not from_address.startswith("0x"):
                raise ValueError(f"recovered sender address invalid: {from_address}")
            from_address = from_address.lower()
        except Exception as ex:
            raise ValueError(f"failed to recover sender from transaction: {ex}") from ex
    else:
        from_address = None

    return DecodedTransaction(
        sequence_number=sequence_number,
        encounter_ordinal=encounter_ordinal,
        tx_hash=tx_hash,
        from_address=from_address,
        to_address=to_address,
        value=value,
        nonce=nonce,
        gas_limit=gas_limit,
        tx_type=tx_type,
        input_data=input_data,
        chain_id=chain_id,
        gas_price=gas_price,
        max_fee_per_gas=max_fee_per_gas,
        max_priority_fee_per_gas=max_priority_fee_per_gas,
        access_list=access_list,
        authorization_list=authorization_list,
    )


# ---------------------------------------------------------------------------
# L2 消息递归解析器
# ---------------------------------------------------------------------------

class FeedL2Parser:
    """递归解析 L2 载荷字节流。"""

    def __init__(self, sequence_number: int):
        self.sequence_number = sequence_number
        self.encounter_ordinal = 0
        self.transactions: List[DecodedTransaction] = []
        self.unsupported_items: List[UnsupportedItem] = []
        self.kind_counts: Dict[str, int] = {}

    def parse_message(self, raw: bytes, depth: int = 0) -> None:
        if not raw:
            raise ValueError("empty L2 message (zero length)")
        if depth > MAX_BATCH_NESTING_DEPTH:
            raise ValueError(f"batch nesting exceeded max depth {MAX_BATCH_NESTING_DEPTH}")

        kind = raw[0]
        kind_str = str(kind)
        self.kind_counts[kind_str] = self.kind_counts.get(kind_str, 0) + 1

        if kind == L2_MSG_KIND_BATCH:
            if depth >= MAX_BATCH_NESTING_DEPTH:
                raise ValueError("batch nesting reaches Nitro maximum depth")
            body = raw[1:]
            offset = 0
            body_len = len(body)
            while offset < body_len:
                if offset + 8 > body_len:
                    raise ValueError(
                        f"truncated batch: dangling {body_len - offset} bytes shorter than 8-byte length prefix"
                    )
                seg_len = int.from_bytes(body[offset : offset + 8], "big")
                offset += 8
                if offset + seg_len > body_len:
                    raise ValueError(
                        f"truncated batch: segment declares length {seg_len} but only {body_len - offset} bytes remain"
                    )
                segment = body[offset : offset + seg_len]
                offset += seg_len
                self.parse_message(segment, depth + 1)
            return

        ordinal = self.encounter_ordinal
        self.encounter_ordinal += 1

        if kind == L2_MSG_KIND_SIGNED_TX:
            tx_payload = raw[1:]
            if not tx_payload:
                raise ValueError("signed-tx L2 message has zero bytes after kind prefix")
            tx = decode_raw_signed_transaction(tx_payload, self.sequence_number, ordinal)
            self.transactions.append(tx)
            return

        # 其他 L2 kind 显式记录为 unsupported
        reasons = {
            L2_MSG_KIND_UNSIGNED_USER_TX: "L2_MSG_KIND_UNSIGNED_USER_TX (unsupported, no hash synthesized)",
            L2_MSG_KIND_CONTRACT_TX: "L2_MSG_KIND_CONTRACT_TX (unsupported, no hash synthesized)",
            L2_MSG_KIND_NONMUTATING_CALL: "L2_MSG_KIND_NONMUTATING_CALL (unsupported)",
            L2_MSG_KIND_HEARTBEAT: "L2_MSG_KIND_HEARTBEAT (deprecated)",
            L2_MSG_KIND_SIGNED_COMPRESSED_TX: "L2_MSG_KIND_SIGNED_COMPRESSED_TX (unimplemented by pinned Nitro)",
        }
        reason = reasons.get(kind, f"L2_MSG_KIND_UNKNOWN_{kind}")
        self.unsupported_items.append(
            UnsupportedItem(
                sequence_number=self.sequence_number,
                encounter_ordinal=ordinal,
                reason=reason,
                detail={"kind": kind, "byte_len": len(raw)},
            )
        )


# ---------------------------------------------------------------------------
# 顶层帧解码器
# ---------------------------------------------------------------------------

class FeedStage0Decoder:
    """顶层 feed 帧解码器。"""

    @staticmethod
    def decode_frame_line(line_str: str, line_index: int = 0) -> FrameDecodeResult:
        stripped = line_str.strip()
        if not stripped:
            return FrameDecodeResult(
                line_index=line_index,
                sequence_number=None,
                status="EMPTY",
                error_message="empty line",
            )

        try:
            doc = json.loads(stripped)
        except Exception as ex:
            return FrameDecodeResult(
                line_index=line_index,
                sequence_number=None,
                status="ERROR",
                error_message=f"invalid JSON frame: {ex}",
            )

        # 检查是否为 T007/T008 监控元数据或简化日志
        if isinstance(doc, dict):
            k = doc.get("kind")
            if k == "feed" and "l2Msg" not in doc:
                seq = doc.get("seq")
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="MISSING_PAYLOAD",
                    error_message="missing_payload: record contains seq/mono/wall only, no l2Msg payload",
                )
            if k in NON_FEED_LOG_KINDS and "messages" not in doc:
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=None,
                    status="LOG_METADATA",
                    error_message=f"non-feed log event kind={k}",
                )

        # 标准 BroadcastFeedMessage 格式
        if not isinstance(doc, dict):
            return FrameDecodeResult(line_index, None, "ERROR", error_message="frame must be a JSON object")
        messages = doc.get("messages")
        if messages is None and "sequenceNumber" in doc:
            messages = [doc]
        elif not isinstance(messages, list):
            return FrameDecodeResult(
                line_index=line_index,
                sequence_number=None,
                status="ERROR",
                error_message="invalid BroadcastFeedMessage: missing 'messages' array",
            )

        all_txs: List[DecodedTransaction] = []
        all_unsupported: List[UnsupportedItem] = []
        total_kind_counts: Dict[str, int] = {}
        last_seq = None

        for msg_item in messages:
            if not isinstance(msg_item, dict):
                return FrameDecodeResult(line_index, None, "ERROR", error_message="message must be an object")
            seq = msg_item.get("sequenceNumber")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
                return FrameDecodeResult(line_index, None, "ERROR", error_message="sequenceNumber must be a nonnegative integer")
            wrapped = msg_item.get("message")
            if not isinstance(wrapped, dict) or not isinstance(wrapped.get("message"), dict):
                return FrameDecodeResult(line_index, seq, "ERROR", error_message="invalid message envelope")
            last_seq = seq
            inner_msg = msg_item.get("message", {}).get("message", {})
            header = inner_msg.get("header")
            l2_msg_b64 = inner_msg.get("l2Msg")

            if header is None or not isinstance(header, dict):
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="ERROR",
                    error_message=f"message sequence {seq} missing valid header object",
                )

            header_kind = header.get("kind")
            if header_kind is None:
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="ERROR",
                    error_message=f"message sequence {seq} header missing 'kind'",
                )

            # 外层 header.kind 检查：必须为 3 (L2Message)
            if header_kind != L1_MSG_KIND_L2_MESSAGE:
                # 记录为 unsupported_l1_header_kind，绝对不按 L2 解释，不伪造 hash
                all_unsupported.append(
                    UnsupportedItem(
                        sequence_number=seq if seq is not None else -1,
                        encounter_ordinal=0,
                        reason=f"unsupported_l1_header_kind_{header_kind}",
                        detail={"header": header},
                    )
                )
                continue

            if l2_msg_b64 is None:
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="MISSING_PAYLOAD",
                    error_message=f"message sequence {seq} has L2Message header kind=3 but l2Msg is null/missing",
                )

            # 严格 base64 解码 (validate=True 拒绝非法填充与非法字符)
            try:
                raw_bytes = base64.b64decode(l2_msg_b64, validate=True)
            except Exception as ex:
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="ERROR",
                    error_message=f"invalid base64 in l2Msg: {ex}",
                )

            # 递归解析 L2 载荷
            parser = FeedL2Parser(sequence_number=seq if seq is not None else -1)
            try:
                parser.parse_message(raw_bytes)
            except Exception as ex:
                # 严格拒绝 malformed/截断/未知格式，不输出半份“成功”
                return FrameDecodeResult(
                    line_index=line_index,
                    sequence_number=seq,
                    status="ERROR",
                    error_message=f"malformed L2 message in sequence {seq}: {ex}",
                )

            all_txs.extend(parser.transactions)
            all_unsupported.extend(parser.unsupported_items)
            for k_str, count in parser.kind_counts.items():
                total_kind_counts[k_str] = total_kind_counts.get(k_str, 0) + count

        return FrameDecodeResult(
            line_index=line_index,
            sequence_number=last_seq,
            status="OK",
            transactions=all_txs,
            unsupported_items=all_unsupported,
            kind_counts=total_kind_counts,
            sequence_numbers=[m["sequenceNumber"] for m in messages],
        )


# ---------------------------------------------------------------------------
# 区块核验比对器 (signed-subsequence & full-block-exact)
# ---------------------------------------------------------------------------

@dataclass
class BlockComparisonRecord:
    block_number: int
    feed_tx_count: int
    block_tx_count: int
    ordered_subsequence_match: bool
    full_block_exact_match: bool
    status: str  # EXACT_MATCH | SUBSEQUENCE_MATCH | MISMATCH
    feed_hashes: List[str]
    block_hashes: List[str]
    diff_details: Dict[str, Any]


def load_rpc_blocks_index(rpc_blocks_path: str) -> Dict[int, List[str]]:
    """从落盘的 rpc-blocks.jsonl 读取 eth_getBlockByNumber 的交易 hash 列表。"""
    index: Dict[int, List[str]] = {}
    path = Path(rpc_blocks_path)
    if not path.is_file():
        raise FileNotFoundError(f"RPC blocks file not found: {rpc_blocks_path}")

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                doc = json.loads(line_str)
            except Exception:
                continue
            if doc.get("method") != "eth_getBlockByNumber":
                continue
            res = doc.get("response", {}).get("result")
            if not res or not isinstance(res, dict):
                continue

            num_str = res.get("number")
            if not num_str:
                continue
            block_num = int(num_str, 16)
            raw_txs = res.get("transactions", [])
            hashes: List[str] = []
            for tx in raw_txs:
                if isinstance(tx, dict):
                    h = tx.get("hash")
                    if h:
                        hashes.append(h.lower())
                elif isinstance(tx, str):
                    hashes.append(tx.lower())
            index[block_num] = hashes
    return index


def load_rpc_signed_index(path: str) -> Dict[int, Optional[List[str]]]:
    """Retain every ordinary signed tx: arbitrary subsequence matching is insufficient."""
    result = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("method") != "eth_getBlockByNumber":
            continue
        block = row.get("response", {}).get("result")
        if not block:
            continue
        signed = []
        qualified = True
        for tx in block.get("transactions", []):
            if not isinstance(tx, dict) or "type" not in tx or "hash" not in tx:
                qualified = False
                continue
            kind = int(str(tx["type"]), 0)
            if kind in (0, 1, 2, 4):
                signed.append(tx["hash"].lower())
            elif not 0x64 <= kind <= 0x7f:
                qualified = False
        result[int(block["number"], 16)] = signed if qualified else None
    return result


def compare_block_transactions(
    block_num: int,
    feed_hashes: List[str],
    block_hashes: List[str],
) -> BlockComparisonRecord:
    """严格比对单块交易列表：
    - full_block_exact_match: 两者长度相同且逐项一致。若区块中有系统交易差异必须报不一致。
    - ordered_subsequence_match: feed_hashes 是 block_hashes 的严格顺序子序列。
    """
    f_len = len(feed_hashes)
    b_len = len(block_hashes)
    f_lower = [h.lower() for h in feed_hashes]
    b_lower = [h.lower() for h in block_hashes]

    # 1. 检查 full_block_exact
    full_exact = (f_lower == b_lower)

    # 2. 检查 signed_subsequence
    b_idx = 0
    subsequence_match = True
    for fh in f_lower:
        found = False
        while b_idx < b_len:
            if b_lower[b_idx] == fh:
                found = True
                b_idx += 1
                break
            b_idx += 1
        if not found:
            subsequence_match = False
            break

    diff_details: Dict[str, Any] = {
        "feed_count": f_len,
        "block_count": b_len,
        "count_delta": f_len - b_len,
    }

    if full_exact:
        status = "EXACT_MATCH"
    elif subsequence_match:
        status = "ORDERED_SUBSEQUENCE_ONLY"
        non_feed_indices = []
        feed_set = set(f_lower)
        for i, h in enumerate(b_lower):
            if h not in feed_set:
                non_feed_indices.append({"index": i, "hash": h})
        diff_details["non_feed_block_txs"] = non_feed_indices
    else:
        status = "MISMATCH"
        diff_details["reason"] = "feed hashes not a subsequence of block transactions"

    return BlockComparisonRecord(
        block_number=block_num,
        feed_tx_count=f_len,
        block_tx_count=b_len,
        ordered_subsequence_match=subsequence_match,
        full_block_exact_match=full_exact,
        status=status,
        feed_hashes=f_lower,
        block_hashes=b_lower,
        diff_details=diff_details,
    )


# ---------------------------------------------------------------------------
# CLI 入口与主执行流程
# ---------------------------------------------------------------------------

def run_decoder_pipeline(
    input_path: str,
    output_txs_path: Optional[str] = None,
    output_summary_path: Optional[str] = None,
    rpc_blocks_path: Optional[str] = None,
) -> Dict[str, Any]:
    """执行解码主管道并生成结构化结果。"""
    p = Path(input_path)
    if not p.is_file():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    total_lines = 0
    ok_frames = 0
    error_frames = 0
    missing_payload_frames = 0
    metadata_lines = 0
    empty_lines = 0

    all_txs: List[DecodedTransaction] = []
    all_unsupported: List[UnsupportedItem] = []
    frame_errors: List[Dict[str, Any]] = []

    block_to_feed_txs: Dict[int, List[str]] = {}
    incomplete_feed_blocks = set()

    with p.open("r", encoding="utf-8") as f:
        for line_idx, line in enumerate(f):
            total_lines += 1
            res = FeedStage0Decoder.decode_frame_line(line, line_index=line_idx)
            if res.status == "OK":
                ok_frames += 1
                all_txs.extend(res.transactions)
                all_unsupported.extend(res.unsupported_items)
                # Parent correction: a WS frame can contain multiple block messages.
                for seq in res.sequence_numbers:
                    block_to_feed_txs.setdefault(seq, [])
                for tx in res.transactions:
                    block_to_feed_txs.setdefault(tx.sequence_number, []).append(tx.tx_hash)
                if res.unsupported_items:
                    incomplete_feed_blocks.update(res.sequence_numbers)
            elif res.status == "MISSING_PAYLOAD":
                missing_payload_frames += 1
            elif res.status == "LOG_METADATA":
                metadata_lines += 1
            elif res.status == "EMPTY":
                empty_lines += 1
            else:
                error_frames += 1
                frame_errors.append({
                    "line_index": line_idx,
                    "sequence_number": res.sequence_number,
                    "error": res.error_message,
                })

    # 判据变量动态组装（反造假禁令：禁止硬编码结论，必须能随数据翻转）
    valid_feed_frames = ok_frames + error_frames
    if valid_feed_frames == 0:
        verdict_status = "DEGENERATE"
        verdict_summary = (
            f"有效载荷 feed 帧数为 0 (共扫描行数={total_lines}, missing_payload={missing_payload_frames}, "
            f"metadata_lines={metadata_lines}); 依据禁令排除出成功率计算"
        )
    elif missing_payload_frames or all_unsupported:
        verdict_status = "PARTIAL"
        verdict_summary = f"missing_payload={missing_payload_frames}, unsupported={len(all_unsupported)}, decoded_signed_txs={len(all_txs)}"
    elif error_frames == 0:
        verdict_status = "SUCCESS"
        verdict_summary = (
            f"所有带载荷帧均成功解码: ok_frames={ok_frames}/{valid_feed_frames} "
            f"(解码交易数={len(all_txs)}, 错误数=0)"
        )
    else:
        verdict_status = "FAILED_DECODE"
        verdict_summary = (
            f"存在解码失败帧: error_frames={error_frames}/{valid_feed_frames} "
            f"(错误率={error_frames / valid_feed_frames:.4%})"
        )

    # 导出逐笔交易 JSONL
    if output_txs_path:
        out_p = Path(output_txs_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with out_p.open("w", encoding="utf-8") as f_out:
            for tx in all_txs:
                f_out.write(json.dumps(tx.to_dict(), ensure_ascii=False) + "\n")

    # 区块比对（如果提供了 rpc-blocks.jsonl）
    comparison_summary: Dict[str, Any] = {
        "compared": False,
        "mode": "none",
        "sample_blocks_count": 0,
        "exact_matches": 0,
        "ordered_subsequence_diagnostics": 0,
        "signed_user_exact_matches": 0,
        "mismatches": 0,
        "verdict": "SKIPPED_NO_RPC_FILE",
    }
    comparison_records: List[Dict[str, Any]] = []

    if rpc_blocks_path:
        rpc_index = load_rpc_blocks_index(rpc_blocks_path)
        signed_index = load_rpc_signed_index(rpc_blocks_path)
        common_blocks = sorted(set(block_to_feed_txs.keys()) & set(rpc_index.keys()))
        comparison_summary["compared"] = True
        comparison_summary["sample_blocks_count"] = len(common_blocks)
        comparison_summary["rpc_blocks_in_file"] = len(rpc_index)
        comparison_summary["feed_blocks_in_file"] = len(block_to_feed_txs)

        if not common_blocks:
            comparison_summary["verdict"] = "DEGENERATE_NO_OVERLAPPING_BLOCKS"
            comparison_summary["note"] = (
                f"feed 块范围 [{min(block_to_feed_txs.keys(), default=0)}, {max(block_to_feed_txs.keys(), default=0)}] "
                f"与 RPC 块范围 [{min(rpc_index.keys(), default=0)}, {max(rpc_index.keys(), default=0)}] "
                f"无交集，无法执行交叉比对"
            )
        else:
            for blk in common_blocks:
                f_hashes = block_to_feed_txs[blk]
                b_hashes = rpc_index[blk]
                cmp_rec = compare_block_transactions(blk, f_hashes, b_hashes)
                complete_signed_match = (blk not in incomplete_feed_blocks and
                                         signed_index.get(blk) is not None and
                                         f_hashes == signed_index[blk])
                record = asdict(cmp_rec)
                record["signed_user_exact_match"] = complete_signed_match
                record["rpc_signed_hashes"] = signed_index.get(blk)
                record["feed_contains_unsupported"] = blk in incomplete_feed_blocks
                comparison_records.append(record)
                if complete_signed_match:
                    comparison_summary["signed_user_exact_matches"] += 1
                if cmp_rec.ordered_subsequence_match:
                    comparison_summary["ordered_subsequence_diagnostics"] += 1
                if cmp_rec.full_block_exact_match:
                    comparison_summary["exact_matches"] += 1
                if not complete_signed_match:
                    comparison_summary["mismatches"] += 1

            if comparison_summary["mismatches"] == 0:
                comparison_summary["verdict"] = "SIGNED_USER_SEQUENCE_EXACT"

            else:
                comparison_summary["verdict"] = "INCONSISTENT_MISMATCH_FOUND"

    comparison_summary["mode"] = "full-block-exact-and-complete-signed-user-sequence"
    count = comparison_summary["sample_blocks_count"]
    comparison_summary["full_block_exact_rate"] = comparison_summary["exact_matches"] / count if count else None
    comparison_summary["signed_user_exact_rate"] = comparison_summary["signed_user_exact_matches"] / count if count else None
    comparison_summary["stage0_200_block_gate"] = count >= 200 and comparison_summary["exact_matches"] == count and not incomplete_feed_blocks and not error_frames and not missing_payload_frames
    comparison_summary["signed_user_200_block_gate"] = count >= 200 and comparison_summary["signed_user_exact_matches"] == count and not incomplete_feed_blocks and not error_frames and not missing_payload_frames

    summary_result: Dict[str, Any] = {
        "input_file": str(p.resolve()),
        "total_lines_scanned": total_lines,
        "ok_frames": ok_frames,
        "error_frames": error_frames,
        "missing_payload_frames": missing_payload_frames,
        "metadata_lines": metadata_lines,
        "empty_lines": empty_lines,
        "decoded_tx_count": len(all_txs),
        "unsupported_item_count": len(all_unsupported),
        "verdict_status": verdict_status,
        "verdict_summary": verdict_summary,
        "frame_errors_sample": frame_errors[:10],
        "comparison": comparison_summary,
        "comparison_records": comparison_records,
        "timestamp": time.time(),
    }

    if output_summary_path:
        sum_p = Path(output_summary_path)
        sum_p.parent.mkdir(parents=True, exist_ok=True)
        with sum_p.open("w", encoding="utf-8") as f_sum:
            json.dump(summary_result, f_sum, indent=2, ensure_ascii=False)

    return summary_result


def main():
    parser = argparse.ArgumentParser(description="Arbitrum Sequencer Feed 独立离线解码器")
    parser.add_argument("--input", required=True, help="输入的 JSONL 文件路径")
    parser.add_argument("--output-txs", default=None, help="输出逐笔交易的 JSONL 文件路径")
    parser.add_argument("--output-summary", default=None, help="输出汇总统计的 JSON 文件路径")
    parser.add_argument("--compare-rpc-blocks", default=None, help="落盘的 eth_getBlockByNumber 结果 JSONL 文件")
    args = parser.parse_args()

    result = run_decoder_pipeline(
        input_path=args.input,
        output_txs_path=args.output_txs,
        output_summary_path=args.output_summary,
        rpc_blocks_path=args.compare_rpc_blocks,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
