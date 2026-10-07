#!/usr/bin/env python3
"""
T020: 真实高 Revert 发送方联合入块同步、重叠与执行特征普查工具 (t020_jointblocks.py)

规范原则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何比较或判定必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
"""

from datetime import datetime, timezone
import argparse
import glob
import itertools
import json
import math
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import rlp


def parse_raw_tx(raw_hex: str) -> Tuple[int, int, str, str]:
    """
    解析 RLP 编码的原始交易十六进制字符串。
    返回: (tx_type, nonce, to_address, selector)
    """
    clean_hex = raw_hex.removeprefix("0x").strip()
    if not clean_hex:
        return -1, -1, "", "0x"
    try:
        raw_bytes = bytes.fromhex(clean_hex)
    except Exception:
        return -1, -1, "", "0x"

    if not raw_bytes:
        return -1, -1, "", "0x"

    try:
        if raw_bytes[0] < 0x7F:
            tx_type = raw_bytes[0]
            payload = raw_bytes[1:]
            decoded = rlp.decode(payload)
            if tx_type == 2:  # EIP-1559
                nonce = int.from_bytes(decoded[1], "big") if decoded[1] else 0
                to_addr = ("0x" + decoded[5].hex()) if decoded[5] else ""
                data = decoded[7]
            elif tx_type == 1:  # EIP-2930
                nonce = int.from_bytes(decoded[1], "big") if decoded[1] else 0
                to_addr = ("0x" + decoded[4].hex()) if decoded[4] else ""
                data = decoded[6]
            else:
                nonce = 0
                to_addr = ""
                data = b""
        else:
            tx_type = 0  # Legacy
            decoded = rlp.decode(raw_bytes)
            nonce = int.from_bytes(decoded[0], "big") if decoded[0] else 0
            to_addr = ("0x" + decoded[3].hex()) if decoded[3] else ""
            data = decoded[5]

        selector = ("0x" + data[:4].hex()) if len(data) >= 4 else "0x"
        return tx_type, nonce, to_addr.lower(), selector.lower()
    except Exception:
        return -1, -1, "", "0x"


def parse_hex_or_int(val: Any) -> Optional[int]:
    """解析十六进制或整数值，异常返回 None"""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        v = val.strip()
        if v.startswith("0x") or v.startswith("0X"):
            try:
                return int(v, 16)
            except ValueError:
                return None
        try:
            return int(v)
        except ValueError:
            return None
    return None


def calculate_overlap_metrics(
    blocks_a: Set[int],
    blocks_b: Set[int],
    denominator_n: Optional[int],
    min_samples: int = 5,
) -> Dict[str, Any]:
    """
    计算两组区块集合的交集、并集、Jaccard 相似度以及说明性齐次独立期望重叠。
    严格隔离 DEGENERATE 退化情况，不做任何预设结论。
    """
    n_a = len(blocks_a)
    n_b = len(blocks_b)
    inter = blocks_a & blocks_b
    union = blocks_a | blocks_b
    observed_overlap = len(inter)
    union_count = len(union)

    # 检查样本规模退化
    is_sample_degenerate = (n_a < min_samples or n_b < min_samples)
    
    # Jaccard
    if union_count == 0:
        jaccard = 0.0
        jaccard_status = "DEGENERATE_EMPTY_UNION"
    else:
        jaccard = float(observed_overlap / union_count)
        jaccard_status = "VALID"

    # 分母有效性与期望重叠计算
    if denominator_n is None or denominator_n <= 0:
        expected_overlap = None
        overlap_delta = None
        overlap_ratio = None
        expectation_status = "DEGENERATE_MISSING_OR_ZERO_DENOMINATOR"
        expectation_msg = "无法折算，原因是分母缺失或小于等于0"
    else:
        expected_overlap = float((n_a * n_b) / denominator_n)
        overlap_delta = float(observed_overlap - expected_overlap)
        if expected_overlap > 0:
            overlap_ratio = float(observed_overlap / expected_overlap)
            expectation_status = "VALID"
            expectation_msg = f"比率={overlap_ratio:.4f} (观测值={observed_overlap}, 期望值={expected_overlap:.4f}, 差值={overlap_delta:+.4f})"
        else:
            overlap_ratio = None
            expectation_status = "DEGENERATE_ZERO_EXPECTATION"
            expectation_msg = "无法折算，原因是期望值等于0"

    is_degenerate = (
        is_sample_degenerate
        or jaccard_status != "VALID"
        or expectation_status != "VALID"
    )

    return {
        "n_blocks_a": n_a,
        "n_blocks_b": n_b,
        "observed_overlap": observed_overlap,
        "union_count": union_count,
        "jaccard": jaccard,
        "jaccard_status": jaccard_status,
        "denominator_blocks": denominator_n,
        "expected_overlap": expected_overlap,
        "overlap_delta": overlap_delta,
        "overlap_ratio": overlap_ratio,
        "expectation_status": expectation_status,
        "expectation_msg": expectation_msg,
        "is_degenerate": is_degenerate,
        "assumption_note": "ILLUSTRATIVE_HOMOGENEOUS_INDEPENDENT_OCCUPANCY_ASSUMPTION_NOT_VALID_P_VALUE_OR_CONTROLLER_CAUSE_PROOF",
    }


def analyze_shared_blocks_micro(
    shared_blocks: Set[int],
    txs_a_by_block: Dict[int, List[Dict[str, Any]]],
    txs_b_by_block: Dict[int, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """
    在重叠的共享区块内，分析单块交易数、块内执行顺序及相对状态 (bothrevert/one/none)。
    严格使用实际观测普通区块序号与 leaf_ordinal，排除跨段间隙，不将批次帧到达时间解释为网络延迟。
    """
    shared_count = len(shared_blocks)
    if shared_count == 0:
        return {
            "shared_block_count": 0,
            "is_degenerate": True,
            "status_message": "无法折算，原因是共享区块数为0",
            "status_breakdown": {
                "both_revert": 0,
                "both_revert_ratio": 0.0,
                "a_revert_b_success": 0,
                "a_revert_b_success_ratio": 0.0,
                "b_revert_a_success": 0,
                "b_revert_a_success_ratio": 0.0,
                "none_revert": 0,
                "none_revert_ratio": 0.0,
                "unknown_status_blocks": 0,
                "unknown_status_ratio": 0.0,
            },
            "tx_index_order": {
                "a_strictly_before_b": 0,
                "a_strictly_before_b_ratio": 0.0,
                "b_strictly_before_a": 0,
                "b_strictly_before_a_ratio": 0.0,
                "interleaved": 0,
                "interleaved_ratio": 0.0,
                "unknown_order": 0,
                "unknown_order_ratio": 0.0,
            },
            "leaf_ordinal_order": {
                "a_strictly_before_b": 0,
                "a_strictly_before_b_ratio": 0.0,
                "b_strictly_before_a": 0,
                "b_strictly_before_a_ratio": 0.0,
                "interleaved": 0,
                "interleaved_ratio": 0.0,
                "unknown_order": 0,
                "unknown_order_ratio": 0.0,
            },
            "tx_multiplicity": {
                "total_tx_a_in_shared": 0,
                "total_tx_b_in_shared": 0,
                "max_tx_a_single_block": 0,
                "max_tx_b_single_block": 0,
            },
        }

    # 1. 状态分类计数
    both_revert = 0
    a_revert_b_success = 0
    b_revert_a_success = 0
    none_revert = 0
    unknown_status = 0

    # 2. 顺序分类计数 (transactionIndex)
    tx_idx_a_before = 0
    tx_idx_b_before = 0
    tx_idx_interleaved = 0
    tx_idx_unknown = 0

    # 3. 顺序分类计数 (leaf_ordinal)
    leaf_a_before = 0
    leaf_b_before = 0
    leaf_interleaved = 0
    leaf_unknown = 0

    # 4. 交易数量统计
    total_tx_a = 0
    total_tx_b = 0
    max_tx_a = 0
    max_tx_b = 0

    for b in sorted(shared_blocks):
        t_a = txs_a_by_block.get(b, [])
        t_b = txs_b_by_block.get(b, [])
        
        len_a = len(t_a)
        len_b = len(t_b)
        total_tx_a += len_a
        total_tx_b += len_b
        if len_a > max_tx_a:
            max_tx_a = len_a
        if len_b > max_tx_b:
            max_tx_b = len_b

        # 状态分析 (status: 0=revert, 1=success, None=unknown)
        statuses_a = [t.get("status") for t in t_a]
        statuses_b = [t.get("status") for t in t_b]

        has_unknown = any(s not in (0, 1) for s in statuses_a + statuses_b)
        if has_unknown:
            unknown_status += 1
        else:
            a_has_revert = any(s == 0 for s in statuses_a)
            b_has_revert = any(s == 0 for s in statuses_b)
            if a_has_revert and b_has_revert:
                both_revert += 1
            elif a_has_revert and not b_has_revert:
                a_revert_b_success += 1
            elif not a_has_revert and b_has_revert:
                b_revert_a_success += 1
            else:
                none_revert += 1

        # transactionIndex 执行顺序分析
        tx_indices_a = [t.get("tx_index") for t in t_a]
        tx_indices_b = [t.get("tx_index") for t in t_b]
        if any(idx is None for idx in tx_indices_a + tx_indices_b):
            tx_idx_unknown += 1
        else:
            min_a, max_a = min(tx_indices_a), max(tx_indices_a)
            min_b, max_b = min(tx_indices_b), max(tx_indices_b)
            if max_a < min_b:
                tx_idx_a_before += 1
            elif max_b < min_a:
                tx_idx_b_before += 1
            else:
                tx_idx_interleaved += 1

        # leaf_ordinal Feed 叶顺序分析
        leaves_a = [t.get("leaf_ordinal") for t in t_a]
        leaves_b = [t.get("leaf_ordinal") for t in t_b]
        if any(lo is None for lo in leaves_a + leaves_b):
            leaf_unknown += 1
        else:
            min_la, max_la = min(leaves_a), max(leaves_a)
            min_lb, max_lb = min(leaves_b), max(leaves_b)
            if max_la < min_lb:
                leaf_a_before += 1
            elif max_lb < min_la:
                leaf_b_before += 1
            else:
                leaf_interleaved += 1

    denom = float(shared_count)
    return {
        "shared_block_count": shared_count,
        "is_degenerate": False,
        "status_message": f"计算完成，分母={shared_count}",
        "status_breakdown": {
            "both_revert": both_revert,
            "both_revert_ratio": float(both_revert / denom),
            "a_revert_b_success": a_revert_b_success,
            "a_revert_b_success_ratio": float(a_revert_b_success / denom),
            "b_revert_a_success": b_revert_a_success,
            "b_revert_a_success_ratio": float(b_revert_a_success / denom),
            "none_revert": none_revert,
            "none_revert_ratio": float(none_revert / denom),
            "unknown_status_blocks": unknown_status,
            "unknown_status_ratio": float(unknown_status / denom),
        },
        "tx_index_order": {
            "a_strictly_before_b": tx_idx_a_before,
            "a_strictly_before_b_ratio": float(tx_idx_a_before / denom),
            "b_strictly_before_a": tx_idx_b_before,
            "b_strictly_before_a_ratio": float(tx_idx_b_before / denom),
            "interleaved": tx_idx_interleaved,
            "interleaved_ratio": float(tx_idx_interleaved / denom),
            "unknown_order": tx_idx_unknown,
            "unknown_order_ratio": float(tx_idx_unknown / denom),
        },
        "leaf_ordinal_order": {
            "a_strictly_before_b": leaf_a_before,
            "a_strictly_before_b_ratio": float(leaf_a_before / denom),
            "b_strictly_before_a": leaf_b_before,
            "b_strictly_before_a_ratio": float(leaf_b_before / denom),
            "interleaved": leaf_interleaved,
            "interleaved_ratio": float(leaf_interleaved / denom),
            "unknown_order": leaf_unknown,
            "unknown_order_ratio": float(leaf_unknown / denom),
            "timing_note": "SAMEFRAME_BATCHED_TIMESTAMPS_NOT_INTERPRETED_AS_NETWORK_LATENCY",
        },
        "tx_multiplicity": {
            "total_tx_a_in_shared": total_tx_a,
            "total_tx_b_in_shared": total_tx_b,
            "max_tx_a_single_block": max_tx_a,
            "max_tx_b_single_block": max_tx_b,
        },
    }


def build_dynamic_pairwise_verdict(pair_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    根据判据变量纯动态拼装两两结论，严禁写死结论句，随数据翻转。
    显式标记 DEGENERATE，若退化则排除出总裁决。
    """
    ov = pair_data["overall_overlap"]
    micro = pair_data["shared_blocks_micro"]

    if ov["is_degenerate"]:
        return {
            "status": "DEGENERATE",
            "narrative": (
                f"两两对判定退化: EOA_A({pair_data['eoa_a'][:10]}...) 与 EOA_B({pair_data['eoa_b'][:10]}...) "
                f"区块占用样本过小或分母缺失 (n_A={ov['n_blocks_a']}, n_B={ov['n_blocks_b']}, 分母={ov['denominator_blocks']})，"
                f"排除出总裁决。"
            ),
            "is_degenerate": True,
        }

    # 动态数值比较
    delta = ov["overlap_delta"]
    ratio = ov["overlap_ratio"]
    observed = ov["observed_overlap"]
    expected = ov["expected_overlap"]
    jaccard = ov["jaccard"]

    if delta > 0:
        dir_text = f"高出独立随机齐次基准 (差值={delta:+.4f}, 比率={ratio:.4f})"
    elif delta < 0:
        dir_text = f"低于独立随机齐次基准 (差值={delta:+.4f}, 比率={ratio:.4f})"
    else:
        dir_text = f"恰好等于独立随机齐次基准 (差值=0.0000, 比率=1.0000)"

    # 相同目标合约与控制权声明
    same_router = (pair_data["target_a"] == pair_data["target_b"])
    router_text = (
        f"目标合约相同 (`{pair_data['target_a'][:10]}...`)"
        if same_router
        else f"目标合约不同 (`{pair_data['target_a'][:10]}...` vs `{pair_data['target_b'][:10]}...`)"
    )

    sb_st = micro["status_breakdown"]
    micro_text = (
        f"共享块={observed}块 (Jaccard={jaccard * 100:.2f}%)；"
        f"相对状态: 双方均出现至少一笔revert={sb_st['both_revert']}块({sb_st['both_revert_ratio']*100:.1f}%), "
        f"仅一方revert={sb_st['a_revert_b_success'] + sb_st['b_revert_a_success']}块("
        f"{(sb_st['a_revert_b_success_ratio'] + sb_st['b_revert_a_success_ratio'])*100:.1f}%), "
        f"双方交易均为success={sb_st['none_revert']}块({sb_st['none_revert_ratio']*100:.1f}%)"
    )

    narrative = (
        f"【动态判据】{router_text}；观测重叠={observed}块，期望重叠={expected:.4f}块，{dir_text}；{micro_text}。"
        f"声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。"
    )

    return {
        "status": "VALID",
        "narrative": narrative,
        "is_degenerate": False,
        "delta": delta,
        "ratio": ratio,
        "observed": observed,
        "expected": expected,
        "jaccard": jaccard,
    }


def run_census(
    accounting_path: str,
    heads_signed_path: str,
    heads_summary_path: str,
    receipt_paths: List[str],
    boundaries_path: Optional[str] = None,
    out_dir: str = "../mev-bot-artifacts/ops/t2/census/T020_jointblocks",
    min_samples: int = 5,
) -> Dict[str, Any]:
    """
    运行 T020 联合入块特征普查核心流程。
    """
    # 1. 读取主账，提取 top10_by_revert[:4]
    with open(accounting_path, "r", encoding="utf-8") as f:
        accounting = json.load(f)

    top4_accounting_rows = accounting.get("top10_by_revert", [])[:4]
    top4_from_list = [row["from"].lower() for row in top4_accounting_rows]
    top4_from_set = set(top4_from_list)
    top4_targets = {row["from"].lower(): row.get("to", "").lower() for row in top4_accounting_rows}
    top4_expected_n = {row["from"].lower(): row.get("n", 0) for row in top4_accounting_rows}

    # 2. 读取 heads_selection_summary.json
    with open(heads_summary_path, "r", encoding="utf-8") as f:
        heads_summary = json.load(f)

    selected_to = set(addr.lower() for addr in heads_summary.get("selected_to", []))
    observed_blocks_by_segment_raw = heads_summary.get("observed_blocks_by_segment", {})
    
    seg0_blocks_total = observed_blocks_by_segment_raw.get("0")
    seg1_blocks_total = observed_blocks_by_segment_raw.get("1")
    
    if seg0_blocks_total is not None and seg1_blocks_total is not None:
        overall_blocks_total = seg0_blocks_total + seg1_blocks_total
    else:
        overall_blocks_total = None

    # 3. 收集回执并去重 tx_hash
    clean_receipt_files = [
        f for f in receipt_paths
        if os.path.exists(f) and os.path.getsize(f) > 0 and "heads_signed" not in os.path.basename(f)
    ]

    receipt_map = {}  # tx_hash -> receipt
    duplicate_receipts_count = 0
    unknown_receipt_entries = 0

    for rf in clean_receipt_files:
        with open(rf, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    unknown_receipt_entries += 1
                    continue
                tx_h = d.get("tx_hash", "").lower()
                rcpt = d.get("receipt")
                if not tx_h or rcpt is None:
                    unknown_receipt_entries += 1
                    continue
                if tx_h in receipt_map:
                    duplicate_receipts_count += 1
                else:
                    receipt_map[tx_h] = rcpt

    # 4. 扫描 heads_signed.jsonl 并去重唯一交易
    seen_heads_hashes = set()
    duplicate_heads_hashes_count = 0
    out_of_scope_target_count = 0
    matched_records_by_from = defaultdict(list)
    total_heads_signed_lines = 0

    with open(heads_signed_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            total_heads_signed_lines += 1
            try:
                d = json.loads(line)
            except Exception:
                continue

            tx_h = d.get("tx_hash", "").lower()
            if not tx_h:
                continue

            if tx_h in seen_heads_hashes:
                duplicate_heads_hashes_count += 1
                continue
            seen_heads_hashes.add(tx_h)

            # 目标合约范围过滤 (Scope all included calls to selected contracts only)
            tx_to = d.get("to", "").lower()
            if selected_to and tx_to not in selected_to:
                out_of_scope_target_count += 1
                continue

            # Join receipt
            if tx_h in receipt_map:
                rcpt = receipt_map[tx_h]
                frm = rcpt.get("from", "").lower()
                if frm in top4_from_set:
                    # 提取执行状态
                    status_raw = rcpt.get("status")
                    parsed_status = parse_hex_or_int(status_raw)

                    # 提取 transactionIndex
                    tx_idx_raw = rcpt.get("transactionIndex")
                    parsed_tx_idx = parse_hex_or_int(tx_idx_raw)

                    record = {
                        "tx_hash": tx_h,
                        "from": frm,
                        "to": tx_to,
                        "block": int(d.get("block", 0)),
                        "segment": int(d.get("segment", 0)),
                        "mono_ns": int(d.get("mono_ns", 0)),
                        "leaf_ordinal": parse_hex_or_int(d.get("leaf_ordinal", 0)),
                        "nonce": parse_hex_or_int(d.get("nonce", 0)),
                        "tx_index": parsed_tx_idx,
                        "status": parsed_status,
                    }
                    matched_records_by_from[frm].append(record)

    # 5. 构建每个 EOA 的区块占用集合与单块交易索引
    eoa_data = {}
    for frm in top4_from_list:
        records = matched_records_by_from[frm]
        blocks_all = set(r["block"] for r in records)
        blocks_seg0 = set(r["block"] for r in records if r["segment"] == 0)
        blocks_seg1 = set(r["block"] for r in records if r["segment"] == 1)
        
        txs_by_block = defaultdict(list)
        for r in records:
            txs_by_block[r["block"]].append(r)

        eoa_data[frm] = {
            "from": frm,
            "target": top4_targets.get(frm, ""),
            "expected_n": top4_expected_n.get(frm, 0),
            "matched_tx_count": len(records),
            "total_blocks": len(blocks_all),
            "seg0_blocks": len(blocks_seg0),
            "seg1_blocks": len(blocks_seg1),
            "blocks_set_all": blocks_all,
            "blocks_set_seg0": blocks_seg0,
            "blocks_set_seg1": blocks_seg1,
            "txs_by_block": txs_by_block,
        }

    # 6. 计算 6 个两两配对组合 (Pairwise Analysis)
    pairwise_results = []
    pair_combos = list(itertools.combinations(range(len(top4_from_list)), 2))

    for idx_a, idx_b in pair_combos:
        frm_a = top4_from_list[idx_a]
        frm_b = top4_from_list[idx_b]
        data_a = eoa_data[frm_a]
        data_b = eoa_data[frm_b]

        # 总体、Seg0、Seg1 独立计算
        overall_metrics = calculate_overlap_metrics(
            data_a["blocks_set_all"],
            data_b["blocks_set_all"],
            denominator_n=overall_blocks_total,
            min_samples=min_samples,
        )
        seg0_metrics = calculate_overlap_metrics(
            data_a["blocks_set_seg0"],
            data_b["blocks_set_seg0"],
            denominator_n=seg0_blocks_total,
            min_samples=min_samples,
        )
        seg1_metrics = calculate_overlap_metrics(
            data_a["blocks_set_seg1"],
            data_b["blocks_set_seg1"],
            denominator_n=seg1_blocks_total,
            min_samples=min_samples,
        )

        # 共享区块内部微观分析 (总体)
        shared_blocks = data_a["blocks_set_all"] & data_b["blocks_set_all"]
        micro_metrics = analyze_shared_blocks_micro(
            shared_blocks=shared_blocks,
            txs_a_by_block=data_a["txs_by_block"],
            txs_b_by_block=data_b["txs_by_block"],
        )

        pair_entry = {
            "pair_index": [idx_a, idx_b],
            "eoa_a": frm_a,
            "eoa_b": frm_b,
            "target_a": data_a["target"],
            "target_b": data_b["target"],
            "same_target_contract": (data_a["target"] == data_b["target"]),
            "overall_overlap": overall_metrics,
            "segment_0_overlap": seg0_metrics,
            "segment_1_overlap": seg1_metrics,
            "shared_blocks_micro": micro_metrics,
            "declarations": {
                "scope": "ALL_INCLUDED_CALLS_TO_SELECTED_CONTRACTS_ONLY",
                "denominator_source": "OBSERVED_BLOCKS_BY_SEGMENT",
                "router_equality_inference": "NONE",
                "common_controller_evidence": "UNKNOWN",
                "private_channels_evidence": "UNKNOWN",
                "network_latency_from_feed_arrival": "REJECTED_SAMEFRAME_BATCHED",
            },
        }

        verdict = build_dynamic_pairwise_verdict(pair_entry)
        pair_entry["verdict"] = verdict
        pairwise_results.append(pair_entry)

    # 7. 汇总对象构造
    summary_doc = {
        "task": "T020_jointblocks",
        "timestamp_iso": datetime.now(timezone.utc).isoformat(),
        "benchmark_denominators": {
            "source": "heads_selection_summary.json:observed_blocks_by_segment",
            "segment_0_observed_blocks": seg0_blocks_total,
            "segment_1_observed_blocks": seg1_blocks_total,
            "overall_observed_blocks": overall_blocks_total,
        },
        "input_statistics": {
            "total_heads_signed_lines": total_heads_signed_lines,
            "unique_heads_hashes": len(seen_heads_hashes),
            "duplicate_heads_hashes": duplicate_heads_hashes_count,
            "receipts_indexed": len(receipt_map),
            "duplicate_receipts": duplicate_receipts_count,
            "unknown_receipt_entries": unknown_receipt_entries,
            "out_of_scope_target_excluded": out_of_scope_target_count,
        },
        "top4_actors": [
            {
                "index": i,
                "eoa": frm,
                "target": eoa_data[frm]["target"],
                "expected_n": eoa_data[frm]["expected_n"],
                "matched_tx_count": eoa_data[frm]["matched_tx_count"],
                "match_delta": eoa_data[frm]["matched_tx_count"] - eoa_data[frm]["expected_n"],
                "occupied_blocks_total": eoa_data[frm]["total_blocks"],
                "occupied_blocks_seg0": eoa_data[frm]["seg0_blocks"],
                "occupied_blocks_seg1": eoa_data[frm]["seg1_blocks"],
            }
            for i, frm in enumerate(top4_from_list)
        ],
        "pairwise_analyses": pairwise_results,
    }

    # 8. 写入产物目录
    os.makedirs(out_dir, exist_ok=True)
    summary_json_path = os.path.join(out_dir, "jointblocks_summary.json")
    with open(summary_json_path, "w", encoding="utf-8") as f:
        # 序列化排除集合对象
        def sanitize_for_json(obj):
            if isinstance(obj, set):
                return sorted(list(obj))
            raise TypeError(f"Type {type(obj)} not serializable")
        json.dump(summary_doc, f, indent=2, default=sanitize_for_json)

    return summary_doc


def generate_markdown_report(summary: Dict[str, Any]) -> str:
    """依据计算结果格式化生成普查报告 Markdown 文本"""
    bd = summary["benchmark_denominators"]
    inp = summary["input_statistics"]
    actors = summary["top4_actors"]
    pairs = summary["pairwise_analyses"]

    lines = [
        "# T020: 真实高 Revert 发送方联合入块同步、重叠与执行特征普查报告",
        "",
        "## 1. 窗口基准与分母来源核定",
        f"- **分母来源**: 严格源自 `heads_selection_summary.json` 中的 `observed_blocks_by_segment`，拒绝任何硬编码或 `max - min` 估算。",
        f"  - **Segment 0 观测块数**: {bd['segment_0_observed_blocks']} 块",
        f"  - **Segment 1 观测块数**: {bd['segment_1_observed_blocks']} 块",
        f"  - **总体 (Overall) 观测块数**: {bd['overall_observed_blocks']} 块",
        f"- **输入原件与去重核算**:",
        f"  - `heads_signed.jsonl` 总行数: {inp['total_heads_signed_lines']} 行，唯一 Hash 数: {inp['unique_heads_hashes']}，重复 Hash 丢弃: {inp['duplicate_heads_hashes']} 行",
        f"  - 回执库唯一 Hash 索引: {inp['receipts_indexed']} 笔，重复丢弃: {inp['duplicate_receipts']} 笔，未知或无效行: {inp['unknown_receipt_entries']} 行",
        f"  - 目标合约超出 `selected_to` 排除交易数: {inp['out_of_scope_target_excluded']} 笔",
        "",
        "## 2. Top 4 高 Revert 发送方区块占用集合概况",
        "",
        "| 索引 | 发送方 EOA (前缀) | 目标合约 (前缀) | 已匹配/预期交易数 (差值) | 独立区块数 (总体) | Segment 0 块数 | Segment 1 块数 |",
        "|---|---|---|---|---|---|---|",
    ]

    for a in actors:
        lines.append(
            f"| {a['index']} | `{a['eoa'][:10]}...` | `{a['target'][:10]}...` | "
            f"{a['matched_tx_count']}/{a['expected_n']} (差={a['match_delta']}) | "
            f"{a['occupied_blocks_total']} | {a['occupied_blocks_seg0']} | {a['occupied_blocks_seg1']} |"
        )

    lines.extend([
        "",
        "## 3. 6 组两两重叠度与说明性齐次独立期望对比",
        "",
        "> [!IMPORTANT]",
        "> **齐次独立期望说明**: 期望重叠值 $E = \\frac{n_A \\times n_B}{N}$ 基于完全随机均匀入块假设，**明确声明非有效统计检验 p 值，亦非同一控制者或因果证据**；路由地址相等亦不构成任何同控推断依据。",
        "",
        "| 两两组合 (A, B) | 目标合约匹配 | 实际观测重叠块 | 并集块数 | Jaccard 相似度 | 独立齐次期望块 | 差值 (Obs - Exp) | 观测/期望比率 | 判据状态 |",
        "|---|---|---|---|---|---|---|---|---|",
    ])

    for p in pairs:
        ov = p["overall_overlap"]
        same_tgt = "相同" if p["same_target_contract"] else "不同"
        vd_st = p["verdict"]["status"]
        lines.append(
            f"| ({p['pair_index'][0]}, {p['pair_index'][1]}) | {same_tgt} | "
            f"{ov['observed_overlap']} | {ov['union_count']} | {ov['jaccard']*100:.2f}% | "
            f"{ov['expected_overlap']:.4f} | {ov['overlap_delta']:+.4f} | "
            f"{f'{ov['overlap_ratio']:.2f}x' if ov['overlap_ratio'] is not None else 'N/A'} | {vd_st} |"
        )

    lines.extend([
        "",
        "## 4. 共享区块内部微观执行特征与相对状态",
        "",
        "| 两两组合 | 共享块数 | 双方皆 Revert (笔/占比) | 仅一方 Revert (笔/占比) | 双方皆成功 (笔/占比) | A 先于 B 执行 (txIndex) | B 先于 A 执行 (txIndex) | 交织/未知 (txIndex) |",
        "|---|---|---|---|---|---|---|---|",
    ])

    for p in pairs:
        m = p["shared_blocks_micro"]
        sb = m["status_breakdown"]
        ord_tx = m["tx_index_order"]
        one_rev = sb["a_revert_b_success"] + sb["b_revert_a_success"]
        one_rev_r = sb["a_revert_b_success_ratio"] + sb["b_revert_a_success_ratio"]
        lines.append(
            f"| ({p['pair_index'][0]}, {p['pair_index'][1]}) | {m['shared_block_count']} | "
            f"{sb['both_revert']} ({sb['both_revert_ratio']*100:.1f}%) | "
            f"{one_rev} ({one_rev_r*100:.1f}%) | "
            f"{sb['none_revert']} ({sb['none_revert_ratio']*100:.1f}%) | "
            f"{ord_tx['a_strictly_before_b']} ({ord_tx['a_strictly_before_b_ratio']*100:.1f}%) | "
            f"{ord_tx['b_strictly_before_a']} ({ord_tx['b_strictly_before_a_ratio']*100:.1f}%) | "
            f"{ord_tx['interleaved'] + ord_tx['unknown_order']} ({(ord_tx['interleaved_ratio'] + ord_tx['unknown_order_ratio'])*100:.1f}%) |"
        )

    lines.extend([
        "",
        "## 5. 动态判据组装与逐对裁决明细",
        "",
    ])

    for p in pairs:
        lines.append(f"### 对组合 ({p['pair_index'][0]}, {p['pair_index'][1]}): `{p['eoa_a'][:10]}...` vs `{p['eoa_b'][:10]}...`")
        lines.append(f"- **裁决状态**: `{p['verdict']['status']}`")
        lines.append(f"- **动态判据叙述**: {p['verdict']['narrative']}")
        s0 = p["segment_0_overlap"]
        s1 = p["segment_1_overlap"]
        lines.append(f"- **分段观测重叠**: Segment 0={s0['observed_overlap']} 块 (期望={s0['expected_overlap']:.4f}, 差={s0['overlap_delta']:+.4f})；Segment 1={s1['observed_overlap']} 块 (期望={s1['expected_overlap']:.4f}, 差={s1['overlap_delta']:+.4f})")
        lines.append("")

    lines.extend([
        "## 6. 核心科学边界与不确定性声明",
        "- **无网络延迟推断**: Feed 到达时间戳为同一批次帧打包的时间戳（sameframe batched timestamps），严禁解释为网络延迟；",
        "- **无因果与盲区推断**: 入块重叠度、相对执行先后与 Revert 伴随率，不能推导其控制者身份、私有通道存在性或竞争盲区，上述性质严格维持 `UNKNOWN`；",
        "- **负向结论接受**: 数据结论完全由判据变量驱动，不粉饰任何负向或无统计显著性的发现。",
    ])

    return "\n".join(lines)


def parse_args():
    parser = argparse.ArgumentParser(description="T020 真实高 Revert 发送方联合入块同步普查工具")
    parser.add_argument("--accounting", default="../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json", help="accounting json")
    parser.add_argument("--heads-signed", default="../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_signed.jsonl", help="heads_signed.jsonl")
    parser.add_argument("--heads-summary", default="../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_selection_summary.json", help="heads_selection_summary.json")
    parser.add_argument("--receipts", nargs="*", default=None, help="receipts jsonl files")
    parser.add_argument("--boundaries", default="../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json", help="window boundaries json")
    parser.add_argument("--out-dir", default="../mev-bot-artifacts/ops/t2/census/T020_jointblocks", help="output directory")
    parser.add_argument("--min-samples", type=int, default=5, help="minimum samples threshold for degenerate check")
    return parser.parse_args()


def main():
    args = parse_args()

    # 构造默认回执文件列表
    if not args.receipts:
        base_dir = os.path.dirname(args.accounting)
        candidate_receipts = [
            os.path.join(base_dir, "pairs_receipts.jsonl"),
            os.path.join(base_dir, "heads_0.jsonl"),
            os.path.join(base_dir, "heads_1.jsonl"),
            os.path.join(base_dir, "heads_2.jsonl"),
            os.path.join(base_dir, "heads_3.jsonl"),
            os.path.join(base_dir, "remaining_0.jsonl"),
            os.path.join(base_dir, "remaining_1.jsonl"),
            os.path.join(base_dir, "remaining_2.jsonl"),
            os.path.join(base_dir, "remaining_3.jsonl"),
            os.path.join(base_dir, "remaining_4.jsonl"),
            os.path.join(base_dir, "remaining_5.jsonl"),
        ]
        receipt_paths = [f for f in candidate_receipts if os.path.exists(f)]
    else:
        receipt_paths = args.receipts

    summary = run_census(
        accounting_path=args.accounting,
        heads_signed_path=args.heads_signed,
        heads_summary_path=args.heads_summary,
        receipt_paths=receipt_paths,
        boundaries_path=args.boundaries,
        out_dir=args.out_dir,
        min_samples=args.min_samples,
    )

    # 打印前台摘要
    pairs = summary["pairwise_analyses"]
    print("SUCCESS: T020 Jointblocks census complete.")
    print(f"  Analyzed {len(summary['top4_actors'])} Top 4 EOA actors across {len(pairs)} pairs.")
    for p in pairs:
        ov = p["overall_overlap"]
        print(f"  Pair ({p['pair_index'][0]}, {p['pair_index'][1]}): observed={ov['observed_overlap']} blocks, expected={ov['expected_overlap']:.4f}, diff={ov['overlap_delta']:+.4f}, jaccard={ov['jaccard']*100:.2f}% (status={p['verdict']['status']})")
    print(f"  Artifacts saved to {args.out_dir}")


if __name__ == "__main__":
    main()
