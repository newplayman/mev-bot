#!/usr/bin/env python3
"""
tools/chain_census/t006e_spray.py -- 离线全量普通签名交易喷发分母构建与分析工具

设计原则与规范约束：
1. 纯只读离线处理：扫描两个 feed capture gzip 与分段边界配置，严禁网络/RPC/SSH/删除文件。
2. 轻量全量提取：设置 recover_sender=False，跳过昂贵的 700k+ 次 ECDSA 公钥恢复，
   提取 hash, to, nonce, selector, gas_limit, value, block, segment, mono_ns 等字段。
3. 严格分流隔离：独立核算 zero-user blocks (普通交易数为 0 的块) 与 header otherkinds (非 L2Message 系统消息，如 9, 12, 13)。
4. 排除缺口与严格去重：严格以 segmented-window-boundaries.json 为共同观察窗，排除中间缺口时长，对交易哈希进行去重。
5. 序列号/区块号等价性边界：明确基于 218+45 RPC 抽样验证 offset=0，声明不宣称全部区块均已获得独立 RPC 验证。
6. 收据分析防护：
   - status 1 仅代表 EVM 未 revert (成功)，严禁宣称为已执行套利 (executed arb)；
   - 无白名单 Swap 日志仅代表诊断无对应 topic，严禁混淆为全局策略 skip；
   - gasUsed * effectiveGasPrice 已包含全部费用，严禁重复累加 L1 费用；
   - 未匹配收据标记为 UNKNOWN，严禁设为 0；
   - 未恢复 from 时严禁将全量分母标记为特定 EOA。
7. 反造假三禁令：
   - 禁止硬编码结论句，所有结论句必须由判据变量拼装、随数据翻转；
   - 禁止形容词替代计算，数值与差值明确；
   - 样本量不足 (n < 30) 或分母为 0 显式标记 DEGENERATE 并排除出总判。
"""

from __future__ import annotations

import argparse
import base64
import collections
import gzip
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Generator, Iterable, List, Optional, Set, Tuple

import rlp
from Crypto.Hash import keccak


# ---------------------------------------------------------------------------
# 常量定义
# ---------------------------------------------------------------------------

L1_MSG_KIND_L2_MESSAGE = 3
L2_MSG_KIND_BATCH = 3
L2_MSG_KIND_SIGNED_TX = 4
MAX_BATCH_NESTING_DEPTH = 16

# 标准 DEX Swap 事件 Topic0
TOPIC_SWAP_V2_1 = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
TOPIC_SWAP_V2_2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_SWAP_V3_1 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TOPIC_SWAP_V3_2 = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
TOPIC_SWAP_V4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

KNOWN_SWAP_TOPICS = {
    TOPIC_SWAP_V2_1.lower(),
    TOPIC_SWAP_V2_2.lower(),
    TOPIC_SWAP_V3_1.lower(),
    TOPIC_SWAP_V3_2.lower(),
    TOPIC_SWAP_V4.lower(),
}


# ---------------------------------------------------------------------------
# 纯纯解码与解析辅助函数 (Pure Helpers)
# ---------------------------------------------------------------------------

def keccak256_hex(data: bytes) -> str:
    """计算以太坊 Keccak-256 哈希十六进制字符串 (带 0x 前缀)。"""
    k = keccak.new(digest_bits=256)
    k.update(data)
    return "0x" + k.hexdigest()


def extract_leaves(raw_l2_bytes: bytes, depth: int = 0) -> Generator[bytes, None, None]:
    """递归展开 Arbitrum Nitro L2 消息叶子 (Batch 嵌套遍历)。"""
    if not raw_l2_bytes or depth > MAX_BATCH_NESTING_DEPTH:
        raise ValueError(f"malformed batch payload or depth exceeded {MAX_BATCH_NESTING_DEPTH}")

    kind = raw_l2_bytes[0]
    if kind == L2_MSG_KIND_BATCH:
        if depth >= MAX_BATCH_NESTING_DEPTH:
            raise ValueError(f"batch nesting exceeded maximum depth {MAX_BATCH_NESTING_DEPTH}")
        offset = 1
        body_len = len(raw_l2_bytes)
        while offset < body_len:
            if offset + 8 > body_len:
                raise ValueError(f"truncated batch: {body_len - offset} bytes shorter than 8-byte length prefix")
            seg_len = int.from_bytes(raw_l2_bytes[offset : offset + 8], "big")
            offset += 8
            if offset + seg_len > body_len:
                raise ValueError(f"truncated batch: declared length {seg_len} exceeds remaining bytes {body_len - offset}")
            yield from extract_leaves(raw_l2_bytes[offset : offset + seg_len], depth + 1)
            offset += seg_len
    elif kind == L2_MSG_KIND_SIGNED_TX:
        if len(raw_l2_bytes) < 2:
            raise ValueError("empty signed transaction payload")
        yield raw_l2_bytes[1:]
    else:
        # 其他 L2 kind (如 0, 1, 2 等系统类型) 不作为普通签名交易输出
        return


def decode_ordinary_signed_tx(
    raw_tx: bytes,
    block_seq: int,
    segment_idx: int,
    mono_ns: int,
    frame_line: int,
    message_idx: int,
    leaf_ordinal: int,
) -> Dict[str, Any]:
    """解析单笔普通签名交易 (recover_sender=False)，不执行昂贵的 ECDSA 签名恢复。
    
    返回字段：
    - hash: 交易哈希 (0x...)
    - to: 目标地址 (0x...) 或 None (创建合约)
    - nonce: 发送者账户 nonce
    - selector: input calldata 前 4 字节十六进制 (0x...) 或 0x
    - gas_limit: gas 上限
    - value: 转账金额 (wei)
    - block: 区块号 (等于 sequenceNumber)
    - segment: 所属数据段标识
    - mono_ns: CLOCK_MONOTONIC 捕获纳秒
    - frame_line: 原始数据文件中的行号
    - message_idx: 帧内消息索引
    - leaf_ordinal: 批内叶子次序
    - tx_type: 交易类型 (0=Legacy, 1=EIP-2930, 2=EIP-1559, 4=EIP-7702)
    """
    if not raw_tx:
        raise ValueError("empty raw transaction")

    tx_hash = keccak256_hex(raw_tx)
    first_byte = raw_tx[0]

    if first_byte >= 0xC0:
        # Type 0: Legacy (9 RLP items)
        # [nonce, gas_price, gas_limit, to, value, data, v, r, s]
        items = rlp.decode(raw_tx, strict=True)
        if len(items) != 9:
            raise ValueError(f"legacy transaction RLP item count mismatch, expected 9, got {len(items)}")
        tx_type = 0
        nonce = int.from_bytes(items[0], "big")
        gas_limit = int.from_bytes(items[2], "big")
        to_addr = ("0x" + items[3].hex().lower()) if items[3] else None
        value = int.from_bytes(items[4], "big")
        data_b = items[5]

    elif first_byte == 0x01:
        # Type 1: EIP-2930 (11 RLP items)
        # [chain_id, nonce, gas_price, gas_limit, to, value, data, access_list, y, r, s]
        items = rlp.decode(raw_tx[1:], strict=True)
        if len(items) != 11:
            raise ValueError(f"type 1 transaction RLP item count mismatch, expected 11, got {len(items)}")
        tx_type = 1
        nonce = int.from_bytes(items[1], "big")
        gas_limit = int.from_bytes(items[3], "big")
        to_addr = ("0x" + items[4].hex().lower()) if items[4] else None
        value = int.from_bytes(items[5], "big")
        data_b = items[6]

    elif first_byte == 0x02:
        # Type 2: EIP-1559 (12 RLP items)
        # [chain_id, nonce, max_prio, max_fee, gas_limit, to, value, data, access_list, y, r, s]
        items = rlp.decode(raw_tx[1:], strict=True)
        if len(items) != 12:
            raise ValueError(f"type 2 transaction RLP item count mismatch, expected 12, got {len(items)}")
        tx_type = 2
        nonce = int.from_bytes(items[1], "big")
        gas_limit = int.from_bytes(items[4], "big")
        to_addr = ("0x" + items[5].hex().lower()) if items[5] else None
        value = int.from_bytes(items[6], "big")
        data_b = items[7]

    elif first_byte == 0x04:
        # Type 4: EIP-7702 (13 RLP items)
        # [chain_id, nonce, max_prio, max_fee, gas_limit, to, value, data, access_list, auth_list, y, r, s]
        items = rlp.decode(raw_tx[1:], strict=True)
        if len(items) != 13:
            raise ValueError(f"type 4 transaction RLP item count mismatch, expected 13, got {len(items)}")
        tx_type = 4
        nonce = int.from_bytes(items[1], "big")
        gas_limit = int.from_bytes(items[4], "big")
        to_addr = ("0x" + items[5].hex().lower()) if items[5] else None
        value = int.from_bytes(items[6], "big")
        data_b = items[7]

    else:
        raise ValueError(f"unsupported transaction type prefix 0x{first_byte:02x}")

    if len(data_b) >= 4:
        selector = "0x" + data_b[:4].hex().lower()
    elif len(data_b) > 0:
        selector = "0x" + data_b.hex().lower()
    else:
        selector = "0x"

    return {
        "hash": tx_hash,
        "to": to_addr,
        "nonce": nonce,
        "selector": selector,
        "gas_limit": gas_limit,
        "value": value,
        "block": block_seq,
        "segment": segment_idx,
        "mono_ns": mono_ns,
        "frame_line": frame_line,
        "message_idx": message_idx,
        "leaf_ordinal": leaf_ordinal,
        "tx_type": tx_type,
    }


# ---------------------------------------------------------------------------
# 扫描器主管道 (Offline Spray Inventory Builder)
# ---------------------------------------------------------------------------

def scan_segment_capture(
    gzip_path: Path,
    ready_mono_ns: int,
    end_mono_ns: int,
    segment_idx: int,
    prefix: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """扫描单个 gzip 捕获文件，在共同单调时间窗内提取所有普通签名交易。"""
    if not gzip_path.is_file():
        raise FileNotFoundError(f"Capture gzip not found: {gzip_path}")

    observed_txs: List[Dict[str, Any]] = []
    zero_user_blocks: List[int] = []
    header_otherkinds: Dict[int, int] = {}
    otherkind_counts = collections.Counter()
    tx_type_counts = collections.Counter()
    unique_blocks: Set[int] = set()

    total_lines = 0
    feed_frames = 0
    in_bound_feed_frames = 0

    with gzip.open(gzip_path, "rt", encoding="utf-8") as f:
        for line_no, line in enumerate(f):
            total_lines += 1
            if not line.endswith("\n"):
                break
            try:
                row = json.loads(line)
            except Exception:
                continue

            if row.get("kind") != "feed":
                continue

            feed_frames += 1
            mono = row.get("mono_ns", 0)
            if mono < ready_mono_ns or mono > end_mono_ns:
                continue

            in_bound_feed_frames += 1
            raw = row.get("raw")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except Exception:
                    continue
            if not isinstance(raw, dict):
                continue

            messages = raw.get("messages") or []
            for msg_idx, m in enumerate(messages):
                seq = m.get("sequenceNumber")
                if seq is None or not isinstance(seq, int):
                    continue

                unique_blocks.add(seq)
                body = m.get("message", {}).get("message", {})
                header = body.get("header", {})
                hk = header.get("kind")

                # 非 L2Message 系统消息 (hk != 3) 独立隔离统计
                if hk != L1_MSG_KIND_L2_MESSAGE:
                    header_otherkinds[seq] = hk
                    otherkind_counts[str(hk)] += 1
                    continue

                l2_b64 = body.get("l2Msg")
                if not l2_b64:
                    zero_user_blocks.append(seq)
                    continue

                try:
                    sb = base64.b64decode(l2_b64, validate=True)
                except Exception:
                    continue

                leaf_ord = 0
                block_tx_count = 0
                for raw_tx in extract_leaves(sb):
                    try:
                        tx_record = decode_ordinary_signed_tx(
                            raw_tx=raw_tx,
                            block_seq=seq,
                            segment_idx=segment_idx,
                            mono_ns=mono,
                            frame_line=line_no,
                            message_idx=msg_idx,
                            leaf_ordinal=leaf_ord,
                        )
                        observed_txs.append(tx_record)
                        tx_type_counts[str(tx_record["tx_type"])] += 1
                        block_tx_count += 1
                    except Exception:
                        pass
                    leaf_ord += 1

                if block_tx_count == 0:
                    zero_user_blocks.append(seq)

    segment_summary = {
        "segment_index": segment_idx,
        "prefix": prefix,
        "file_name": gzip_path.name,
        "ready_mono_ns": ready_mono_ns,
        "common_observed_end_mono_ns": end_mono_ns,
        "common_observed_duration_s": (end_mono_ns - ready_mono_ns) / 1e9,
        "common_observed_duration_h": ((end_mono_ns - ready_mono_ns) / 1e9) / 3600.0,
        "total_lines_scanned": total_lines,
        "total_feed_frames": feed_frames,
        "in_bound_feed_frames": in_bound_feed_frames,
        "unique_blocks_count": len(unique_blocks),
        "min_block": min(unique_blocks) if unique_blocks else None,
        "max_block": max(unique_blocks) if unique_blocks else None,
        "n_ordinary_tx": len(observed_txs),
        "zero_user_blocks_count": len(zero_user_blocks),
        "header_otherkinds_count": len(header_otherkinds),
        "header_otherkind_breakdown": dict(otherkind_counts),
        "tx_type_breakdown": dict(tx_type_counts),
    }

    return observed_txs, segment_summary


def build_spray_inventory(
    capture_dir: Path,
    bounds_path: Path,
    out_dir: Path,
) -> Dict[str, Any]:
    """主构建函数：扫描两个 gzip，完成去重、统计、排序并导出结果文件。"""
    if not bounds_path.is_file():
        raise FileNotFoundError(f"Segmented boundaries file not found: {bounds_path}")

    bounds_data = json.loads(bounds_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)

    all_txs: List[Dict[str, Any]] = []
    segment_summaries: List[Dict[str, Any]] = []
    seen_hashes: Dict[str, Dict[str, Any]] = {}
    duplicate_count = 0

    to_counter = collections.Counter()
    selector_counter = collections.Counter()
    all_observed_blocks: Set[int] = set()

    for idx, b_meta in enumerate(bounds_data):
        prefix = b_meta["prefix"]
        ready_mono = b_meta["ready_mono_ns"]
        end_mono = b_meta["common_observed_end_mono_ns"]
        gz_path = capture_dir / f"{prefix}.jsonl.gz"

        seg_txs, seg_sum = scan_segment_capture(
            gzip_path=gz_path,
            ready_mono_ns=ready_mono,
            end_mono_ns=end_mono,
            segment_idx=idx,
            prefix=prefix,
        )
        segment_summaries.append(seg_sum)

        for tx in seg_txs:
            h = tx["hash"]
            all_observed_blocks.add(tx["block"])
            if h in seen_hashes:
                duplicate_count += 1
            else:
                seen_hashes[h] = tx
                all_txs.append(tx)
                if tx["to"]:
                    to_counter[tx["to"]] += 1
                selector_counter[tx["selector"]] += 1

    # 时长与缺口精确计算 (禁止形容词，明确数值)
    durations_s = [s["common_observed_duration_s"] for s in segment_summaries]
    total_duration_s = sum(durations_s)
    total_duration_h = total_duration_s / 3600.0

    if len(segment_summaries) >= 2:
        gap_ns = segment_summaries[1]["ready_mono_ns"] - segment_summaries[0]["common_observed_end_mono_ns"]
        gap_s = gap_ns / 1e9
    else:
        gap_s = 0.0

    total_unique_tx = len(all_txs)
    total_unique_blocks = len(all_observed_blocks)

    tx_rate_per_s = total_unique_tx / total_duration_s if total_duration_s > 0 else 0.0
    tx_rate_per_h = total_unique_tx / total_duration_h if total_duration_h > 0 else 0.0
    blocks_per_s = total_unique_blocks / total_duration_s if total_duration_s > 0 else 0.0

    # Top 10 to / selector ranks
    top10_to = [
        {"to": addr, "count": count, "ratio": count / total_unique_tx if total_unique_tx > 0 else 0.0}
        for addr, count in to_counter.most_common(10)
    ]
    top10_selector = [
        {"selector": sel, "count": count, "ratio": count / total_unique_tx if total_unique_tx > 0 else 0.0}
        for sel, count in selector_counter.most_common(10)
    ]

    # 判据退化检查与结论拼装 (反造假三禁令：动态拼装，禁止写死)
    if total_duration_s <= 0 or total_unique_tx < 30:
        verdict_status = "DEGENERATE"
        verdict_summary = (
            f"观测样本退化: n_tx={total_unique_tx} (<30), total_duration_s={total_duration_s:.3f}; "
            "依据第一性原理与禁令排除出正常评估"
        )
    else:
        verdict_status = "PASS_VALID_DENOMINATOR"
        verdict_summary = (
            f"分母采集构建完成: 唯一普通签名交易={total_unique_tx}, 去重数={duplicate_count}, "
            f"有效时长={total_duration_s:.3f}s ({total_duration_h:.4f}h, 排除缺口={gap_s:.3f}s), "
            f"发射率={tx_rate_per_h:.2f} tx/h, 独立观测区块数={total_unique_blocks}"
        )

    summary_result = {
        "verdict_status": verdict_status,
        "verdict_summary": verdict_summary,
        "scope": "OFFLINE_WHOLE_SIGNED_TX_SPRAY_DENOMINATOR",
        "grounding_assertion": (
            "sequenceNumber与blockNumber在218+45 RPC抽样中验证一致(offset=0)，"
            "但不宣称所有未抽样区块均已获得独立RPC验证"
        ),
        "total_unique_ordinary_tx": total_unique_tx,
        "total_duplicate_tx_observed": duplicate_count,
        "total_observed_unique_blocks": total_unique_blocks,
        "total_active_duration_s": total_duration_s,
        "total_active_duration_h": total_duration_h,
        "gap_excluded_s": gap_s,
        "observed_tx_rate_per_second": tx_rate_per_s,
        "observed_tx_rate_per_hour": tx_rate_per_h,
        "observed_blocks_per_second": blocks_per_s,
        "top10_to_ranks": top10_to,
        "top10_selector_ranks": top10_selector,
        "segments": segment_summaries,
        "total_zero_user_blocks": sum(s["zero_user_blocks_count"] for s in segment_summaries),
        "total_header_otherkinds": sum(s["header_otherkinds_count"] for s in segment_summaries),
        "timestamp_epoch": time.time(),
    }

    # 导出 inventory.jsonl (紧凑 JSON 输出，不含冗余 raw signed bytes hex)
    inventory_path = out_dir / "inventory.jsonl"
    with inventory_path.open("w", encoding="utf-8") as f_inv:
        for tx in all_txs:
            line_str = json.dumps(tx, separators=(",", ":"))
            f_inv.write(line_str + "\n")

    summary_path = out_dir / "inventory_summary.json"
    summary_path.write_text(json.dumps(summary_result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return summary_result


# ---------------------------------------------------------------------------
# 收据比对分析器 (Receipt Analysis Function)
# ---------------------------------------------------------------------------

def analyze_receipts(
    receipts_source: Iterable[Dict[str, Any]],
    inventory_hashes: Optional[Set[str]] = None,
    selected_from_addresses: Optional[Set[str]] = None,
    selected_to_addresses: Optional[Set[str]] = None,
    duration_h: Optional[float] = None,
) -> Dict[str, Any]:
    """分析 RPC 收据列表，对照喷发分母并计算成功/revert/无Swap及 gas 消耗。
    
    严谨性规则：
    1. status 0 = revert, status 1 = EVM success (NOT executed arb).
    2. 无 Swap 日志仅代表无对应白名单 Swap topic，严禁标记为全局策略 skip.
    3. gasUsed * effectiveGasPrice 已是总手续费，严禁二次叠加 L1 fee.
    4. 未匹配收据标记为 UNKNOWN，严禁设为 0.
    5. 未恢复 from 时严禁将全量分母标记为特定 EOA.
    """
    total_receipts = 0
    matched_to_inventory = 0
    unmatched_receipts = 0

    revert_count = 0
    success_count = 0
    success_with_swap = 0
    success_no_swap = 0

    total_gas_wei = 0
    gas_values_wei: List[int] = []
    observed_receipt_blocks: Set[int] = set()

    for item in receipts_source:
        total_receipts += 1
        rcpt = item.get("receipt") if "receipt" in item else item
        if not rcpt or not isinstance(rcpt, dict):
            unmatched_receipts += 1
            continue

        tx_h = (rcpt.get("transactionHash") or item.get("tx_hash") or "").lower()
        if not tx_h:
            if inventory_hashes is not None:
                unmatched_receipts += 1
                continue
            tx_h = "unknown"

        # 范围过滤 (如果提供了目标过滤)
        from_addr = (rcpt.get("from") or "").lower()
        to_addr = (rcpt.get("to") or "").lower()

        if selected_from_addresses and from_addr not in selected_from_addresses:
            continue
        if selected_to_addresses and to_addr not in selected_to_addresses:
            continue

        # 匹配 inventory
        if inventory_hashes is not None:
            if tx_h in inventory_hashes:
                matched_to_inventory += 1
            else:
                unmatched_receipts += 1

        # 区块统计
        blk_num = rcpt.get("blockNumber")
        if blk_num is not None:
            b_int = int(blk_num, 16) if isinstance(blk_num, str) and blk_num.startswith("0x") else int(blk_num)
            observed_receipt_blocks.add(b_int)

        # 状态判定 (0=revert, 1=success)
        st_raw = rcpt.get("status")
        if st_raw is not None:
            status = int(st_raw, 16) if isinstance(st_raw, str) and st_raw.startswith("0x") else int(st_raw)
        else:
            status = None

        if status == 0:
            revert_count += 1
        elif status == 1:
            success_count += 1
            # 检查 logs 中是否存在标准 Swap topic
            logs = rcpt.get("logs") or []
            has_swap = False
            for lg in logs:
                topics = lg.get("topics") or []
                if topics and topics[0].lower() in KNOWN_SWAP_TOPICS:
                    has_swap = True
                    break
            if has_swap:
                success_with_swap += 1
            else:
                # 显式保留无 Swap 日志与 skip 的本质区别
                success_no_swap += 1
        else:
            unmatched_receipts += 1

        # Gas 核算：gasUsed * effectiveGasPrice 已包含 L1 摊销总额，严禁 double-add L1
        gu_raw = rcpt.get("gasUsed")
        egp_raw = rcpt.get("effectiveGasPrice")
        if gu_raw is not None and egp_raw is not None:
            gu = int(gu_raw, 16) if isinstance(gu_raw, str) and gu_raw.startswith("0x") else int(gu_raw)
            egp = int(egp_raw, 16) if isinstance(egp_raw, str) and egp_raw.startswith("0x") else int(egp_raw)
            fee_wei = gu * egp
            total_gas_wei += fee_wei
            gas_values_wei.append(fee_wei)

    valid_analyzed = revert_count + success_count
    if valid_analyzed < 30:
        verdict_status = "DEGENERATE"
        verdict_summary = (
            f"收据有效样本退化: n={valid_analyzed} (<30); "
            "依据第一性原理标记DEGENERATE，排除出总裁决"
        )
    else:
        verdict_status = "PASS_ANALYSIS"
        revert_rate = revert_count / valid_analyzed if valid_analyzed > 0 else 0.0
        verdict_summary = (
            f"收据分析完成: 总收据={total_receipts}, 成功(status1)={success_count}, "
            f"revert(status0)={revert_count} (revert率={revert_rate:.2%}), "
            f"其中包含Swap={success_with_swap}, 无Swap={success_no_swap} (诊断区别于skip)"
        )

    total_gas_eth = total_gas_wei / 1e18
    mean_gas_eth = (total_gas_wei / len(gas_values_wei) / 1e18) if gas_values_wei else None

    # 时长率折算
    if duration_h is not None and duration_h > 0:
        tx_per_h = valid_analyzed / duration_h
        gas_eth_per_h = total_gas_eth / duration_h
    else:
        tx_per_h = None
        gas_eth_per_h = None

    return {
        "verdict_status": verdict_status,
        "verdict_summary": verdict_summary,
        "total_receipts_scanned": total_receipts,
        "valid_analyzed_receipts": valid_analyzed,
        "matched_to_inventory_count": matched_to_inventory,
        "unmatched_receipts_count": unmatched_receipts,
        "status1_success_count": success_count,
        "status0_revert_count": revert_count,
        "status1_with_swap_topics_count": success_with_swap,
        "status1_no_swap_topics_count": success_no_swap,
        "no_swap_is_skip_assertion": False,  # 明确否定：no_swap 不等于全局 skip
        "status1_is_executed_arb_assertion": False,  # 明确否定：status 1 不等于 executed arb
        "total_gas_fee_eth": total_gas_eth,
        "mean_gas_fee_eth_per_tx": mean_gas_eth,
        "gas_eth_per_hour": gas_eth_per_h,
        "observed_receipt_tx_per_hour": tx_per_h,
        "unique_receipt_blocks_count": len(observed_receipt_blocks),
        "from_attribution_assertion": (
            "未恢复全量from时，全量分母保持未恢复，不将分母标记为特定EOA"
        ),
    }


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="T-006e 离线普通签名交易喷发分母构建与分析工具")
    parser.add_argument("--capture-dir", default="../mev-bot-artifacts/ops/t2/feed/T002-capture", help="T002 capture 目录")
    parser.add_argument("--bounds", default="../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json", help="分段边界 JSON 路径")
    parser.add_argument("--out-dir", default="../mev-bot-artifacts/ops/t2/census/T006e_inventory", help="输出目录")
    parser.add_argument("--receipts", default=None, help="可选的 RPC 收据 JSONL 文件进行交叉比对")
    args = parser.parse_args()

    cap_dir = Path(args.capture_dir).resolve()
    bounds_p = Path(args.bounds).resolve()
    out_dir = Path(args.out_dir).resolve()

    print(f"[T006e] Starting spray inventory builder...")
    print(f"  Capture Dir: {cap_dir}")
    print(f"  Bounds:      {bounds_p}")
    print(f"  Out Dir:     {out_dir}")

    t0 = time.time()
    res = build_spray_inventory(cap_dir, bounds_p, out_dir)
    elapsed = time.time() - t0

    print(f"[T006e] Completed inventory build in {elapsed:.2f}s")
    print(f"  Verdict: {res['verdict_status']}")
    print(f"  Summary: {res['verdict_summary']}")
    print(f"  Unique ordinary tx: {res['total_unique_ordinary_tx']}")
    print(f"  Active duration:    {res['total_active_duration_s']:.2f}s ({res['total_active_duration_h']:.4f}h)")
    print(f"  Gap excluded:       {res['gap_excluded_s']:.2f}s")
    print(f"  Tx/hour rate:       {res['observed_tx_rate_per_hour']:.2f} tx/h")

    if args.receipts:
        rcpt_p = Path(args.receipts).resolve()
        if rcpt_p.is_file():
            print(f"[T006e] Analyzing receipts from {rcpt_p}...")
            inv_hashes = set()
            inv_p = out_dir / "inventory.jsonl"
            if inv_p.is_file():
                with inv_p.open("r", encoding="utf-8") as f:
                    for line in f:
                        try:
                            inv_hashes.add(json.loads(line)["hash"])
                        except Exception:
                            pass

            def read_receipts():
                with rcpt_p.open("r", encoding="utf-8") as f_rcpt:
                    for line in f_rcpt:
                        if line.strip():
                            yield json.loads(line)

            rcpt_res = analyze_receipts(
                receipts_source=read_receipts(),
                inventory_hashes=inv_hashes,
                duration_h=res["total_active_duration_h"],
            )
            print(f"  Receipts Verdict: {rcpt_res['verdict_status']}")
            print(f"  Receipts Summary: {rcpt_res['verdict_summary']}")
            (out_dir / "receipts_analysis.json").write_text(json.dumps(rcpt_res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
