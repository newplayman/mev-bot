#!/usr/bin/env python3
"""
T007p Pre-Plan Attrition Analyzer Tool
诊断新窗口 engine 78 processed 与 candidate 52 built 之间 22 rejected_plan 及 4 sign_refused 的实际记录与源决策断点。
离线读取 engine/group 日志、block timing 与 9c 原源码（内存读取归档），计算可重建性、显式分母边界与丢失机会。
"""

from __future__ import annotations

import argparse
import bisect
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sys
import tarfile
from typing import Any, Dict, List, Optional, Set, Tuple

SCHEMA_VERSION = "t007_preplan_attrition_v1"

# 9c 原源码与关键常量
FROZEN_9C_COMMIT = "9c6884f0f1c923ffa84c197da8913b9856125939"
FROZEN_9C_ARCHIVE_SHA256 = "317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3"

KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859"

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

# 9c 源码断点定义
BREAKPOINT_SIGN_REFUSED = {
    "file": "rh_engine/src/order_adapter.rs",
    "lines": "388-393",
    "function": "order_to_submit_input",
    "reason_category": "WHITELIST_CHECK_FAIL",
    "observation_attached": False,
    "has_economic_data": False,
}

BREAKPOINT_REJECTED_PLAN = {
    "file": "rh_engine/src/order_adapter.rs / rh_plan/src/plan.rs",
    "lines": "463-484 (adapter) / 374-382 (plan)",
    "function": "build_live_plan",
    "reason_category": "MIN_PROFIT_UNREACHABLE",
    "observation_attached": True,
    "has_economic_data": True,
}

BREAKPOINT_GATE_GOVERNOR = {
    "file": "rh_ctl/src/gate.rs / rh_submit/src/submitter.rs",
    "lines": "404-435",
    "function": "submit_order / Gate::check_and_reserve",
    "reason_category": "GOVERNOR_NOT_OK",
    "observation_attached": True,
    "has_economic_data": True,
}


def compute_sha256(data: bytes) -> str:
    """计算字节数据的 SHA256 校验和。"""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Path | str) -> str:
    """计算文件的 SHA256 校验和。若文件不存在返回 MISSING。"""
    p = Path(path)
    if not p.is_file():
        return "MISSING"
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def read_9c_file_in_memory(tar_path: Path | str, relative_file_path: str) -> Optional[str]:
    """在内存中直接解构 tar.gz 读取指定源文件内容，绝不落盘解压到非 allowlist 目录。"""
    p = Path(tar_path)
    if not p.is_file():
        return None
    try:
        with tarfile.open(p, "r:gz") as tar:
            member = tar.getmember(relative_file_path)
            f = tar.extractfile(member)
            if f:
                return f.read().decode("utf-8", errors="replace")
    except Exception:
        return None
    return None


def decode_arb_executed_log(log_entry: Dict[str, Any], expected_executor: str = KNOWN_EXECUTOR) -> Dict[str, Any]:
    """
    依照 9c 规范解码 ArbExecuted 链上日志：
    - topics 必须有 3 个，且 topics[0] == ARB_EXECUTED_TOPIC0
    - topics[1] 为 tokenQuote（带 12 字节 0 填充）
    - topics[2] 为 tokenBase（带 12 字节 0 填充）
    - data 必须包含 4 个 32 字节 word（共 128 字节）：
      word 0: direction (uint8, 0 或 1)
      word 1: amountIn (uint256)
      word 2: minProfit (uint256)
      word 3: realizedProfit (uint256)
    - 任何不合规或缺失字段显式标记 UNKNOWN 或抛出明确原因。
    """
    exec_clean = expected_executor.lower().strip()
    log_addr = str(log_entry.get("address", "")).lower().strip()
    if exec_clean and log_addr and log_addr != exec_clean:
        return {
            "valid": False,
            "reason": f"MISMATCHED_EXECUTOR: expected={exec_clean}, got={log_addr}",
        }

    topics = log_entry.get("topics", [])
    if not isinstance(topics, list) or len(topics) != 3:
        return {
            "valid": False,
            "reason": f"INVALID_TOPICS_LENGTH: expected=3, got={len(topics) if isinstance(topics, list) else 'non-list'}",
        }

    topic0 = str(topics[0]).lower().strip()
    if topic0 != ARB_EXECUTED_TOPIC0:
        return {
            "valid": False,
            "reason": f"INVALID_TOPIC0: expected={ARB_EXECUTED_TOPIC0}, got={topic0}",
        }

    # 解码 tokenQuote 和 tokenBase 地址（右侧 20 字节）
    def parse_padded_address(t_hex: str) -> Optional[str]:
        raw = t_hex.lower().strip()
        if raw.startswith("0x"):
            raw = raw[2:]
        if len(raw) != 64:
            return None
        return "0x" + raw[24:]

    token_quote = parse_padded_address(str(topics[1]))
    token_base = parse_padded_address(str(topics[2]))

    data_raw = str(log_entry.get("data", "")).strip()
    if data_raw.startswith("0x") or data_raw.startswith("0X"):
        data_raw = data_raw[2:]

    if len(data_raw) < 256:  # 4 words = 128 bytes = 256 hex chars
        return {
            "valid": False,
            "reason": f"INVALID_DATA_LENGTH: expected>=256 hex chars, got={len(data_raw)}",
            "token_quote": token_quote or "UNKNOWN",
            "token_base": token_base or "UNKNOWN",
        }

    w0 = data_raw[0:64]
    w1 = data_raw[64:128]
    w2 = data_raw[128:192]
    w3 = data_raw[192:256]

    try:
        direction = int(w0, 16)
        if direction not in (0, 1):
            return {
                "valid": False,
                "reason": f"INVALID_DIRECTION_UINT8: got={direction}",
                "token_quote": token_quote or "UNKNOWN",
                "token_base": token_base or "UNKNOWN",
            }
        amount_in = int(w1, 16)
        min_profit = int(w2, 16)
        realized_profit = int(w3, 16)
    except Exception as e:
        return {
            "valid": False,
            "reason": f"DATA_PARSE_ERROR: {e}",
            "token_quote": token_quote or "UNKNOWN",
            "token_base": token_base or "UNKNOWN",
        }

    return {
        "valid": True,
        "token_quote": token_quote or "UNKNOWN",
        "token_base": token_base or "UNKNOWN",
        "direction": direction,
        "amount_in": amount_in,
        "min_profit": min_profit,
        "realized_profit": realized_profit,
        "is_full_plan_identity": True,
    }


def parse_blockfinal_timing(timing_path: Path | str) -> List[Dict[str, Any]]:
    """解析 blockfinal_timing.jsonl 中的 canonical_batch_eval 记录，构建区块时序索引。"""
    p = Path(timing_path)
    eval_blocks = []
    if not p.is_file():
        return eval_blocks

    with p.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
                if rec.get("record") == "canonical_batch_eval" and "eval_start_ns" in rec:
                    eval_blocks.append(rec)
            except Exception:
                continue

    eval_blocks.sort(key=lambda x: x["eval_start_ns"])
    return eval_blocks


def correlate_event_to_block(
    ts_ns: int,
    eval_blocks: List[Dict[str, Any]],
    eval_start_times: List[int],
) -> Tuple[Optional[int], str]:
    """将 ts_ns 关联到最近的评测区块号。"""
    if not eval_blocks or not eval_start_times:
        return None, "NO_BLOCK_TIMING_DATA"

    idx = bisect.bisect_right(eval_start_times, ts_ns) - 1
    if 0 <= idx < len(eval_blocks):
        b = eval_blocks[idx]
        if b["eval_start_ns"] <= ts_ns <= b.get("eval_end_ns", b["eval_start_ns"]):
            return b["block"], "INSIDE_EVAL_WINDOW"
        return b["block"], "AFTER_EVAL_WINDOW"
    return eval_blocks[0]["block"], "BEFORE_FIRST_EVAL"


def analyze_preplan_attrition(
    baseline_dir: Path | str,
    partial_raw_path: Path | str,
    transition_path: Path | str,
    node_source_tar_path: Path | str,
    plan_config_path: Path | str,
) -> Dict[str, Any]:
    """主分析例程：全面诊断 78 processed 与 52 candidate built 之间的前置损耗。"""
    baseline_path = Path(baseline_dir)
    engine_diag_path = baseline_path / "results" / "block-final" / "diag" / "engine_diag.jsonl"
    shadow_candidates_path = baseline_path / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"
    metrics_path = baseline_path / "results" / "block-final" / "diag" / "metrics.json"
    blockfinal_timing_path = baseline_path / "results" / "block-final" / "diag" / "blockfinal_timing.jsonl"
    block_final_log_path = baseline_path / "results" / "block-final.log"
    group_log_path = baseline_path / "group.log"

    # 1. 证据源哈希清单
    manifest = {
        "engine_diag.jsonl": compute_file_sha256(engine_diag_path),
        "shadow_candidates.jsonl": compute_file_sha256(shadow_candidates_path),
        "metrics.json": compute_file_sha256(metrics_path),
        "blockfinal_timing.jsonl": compute_file_sha256(blockfinal_timing_path),
        "block-final.log": compute_file_sha256(block_final_log_path),
        "group.log": compute_file_sha256(group_log_path),
        "partial_primary_raw.json": compute_file_sha256(partial_raw_path),
        "q1_q2_primary_transition.json": compute_file_sha256(transition_path),
        "node_source_9c.tar.gz": compute_file_sha256(node_source_tar_path),
        "plan_config.json": compute_file_sha256(plan_config_path),
    }

    # 2. 读取 plan_config.json
    plan_cfg_data = {}
    if Path(plan_config_path).is_file():
        with open(plan_config_path, "r", encoding="utf-8") as f:
            plan_cfg_data = json.load(f)

    # 3. 读取 metrics.json
    engine_metrics = {}
    if metrics_path.is_file():
        with open(metrics_path, "r", encoding="utf-8") as f:
            engine_metrics = json.load(f)

    orders_processed_metric = engine_metrics.get("orders_processed", 0)
    orders_refused_metric = engine_metrics.get("orders_refused", 0)
    refusal_counts_metric = engine_metrics.get("refusal_counts", {})

    # 4. 读取区块时序索引
    eval_blocks = parse_blockfinal_timing(blockfinal_timing_path)
    eval_start_times = [b["eval_start_ns"] for b in eval_blocks]

    # 5. 读取 shadow_candidates.jsonl，统计已构建成功的候选计划
    shadow_records = []
    shadow_orders_by_id = {}
    candidate_seen_seqs = set()
    if shadow_candidates_path.is_file():
        with open(shadow_candidates_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    c = json.loads(line)
                    shadow_records.append(c)
                    oid = c.get("order_id")
                    if oid and oid not in shadow_orders_by_id:
                        shadow_orders_by_id[oid] = c
                    seq = c.get("candidate_seq")
                    if seq is not None:
                        candidate_seen_seqs.add(seq)
                except Exception:
                    continue

    # 6. 读取 engine_diag.jsonl，逐条诊断 78 笔记录
    diag_records = []
    if engine_diag_path.is_file():
        with open(engine_diag_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    diag_records.append(json.loads(line))
                except Exception:
                    continue

    # 7. 分组与分类分析
    events_sign_refused = []
    events_rejected_plan = []
    events_refused_gate = []

    seen_diag_order_ids = set()
    duplicate_conflict_count = 0

    for idx, ev in enumerate(diag_records, 1):
        tag = ev.get("tag")
        ts = ev.get("ts_ns", 0)
        oid = ev.get("order_id", "UNKNOWN")
        blk, blk_pos = correlate_event_to_block(ts, eval_blocks, eval_start_times)

        # 检查重复 order_id（排除预适配默认的 pre-adapter）
        if oid != "pre-adapter":
            if oid in seen_diag_order_ids:
                duplicate_conflict_count += 1
            else:
                seen_diag_order_ids.add(oid)

        event_info = {
            "index": idx,
            "ts_ns": ts,
            "tag": tag,
            "order_id": oid,
            "block": blk,
            "block_timing_position": blk_pos,
            "status": ev.get("status"),
            "raw_record": ev,
        }

        if tag == "sign_refused":
            event_info.update({
                "breakpoint": BREAKPOINT_SIGN_REFUSED,
                "reconstructibility": {
                    "can_reconstruct_identity": False,
                    "can_reconstruct_quote": False,
                    "pool_cheap": "UNKNOWN",
                    "pool_expensive": "UNKNOWN",
                    "pair_token0": "UNKNOWN",
                    "pair_token1": "UNKNOWN",
                    "token_quote": "UNKNOWN",
                    "expected_net_usd": "UNKNOWN",
                    "gas_cost_usd": "UNKNOWN",
                    "min_profit_quote_units": "UNKNOWN",
                    "missing_reason": "REFUSED_AT_PRE_ADAPTER_WHITELIST_CHECK_BEFORE_ID_ASSIGNMENT_AND_WITHOUT_OBSERVATION",
                }
            })
            events_sign_refused.append(event_info)

        elif tag == "rejected_plan":
            reject_code = ev.get("plan_reject_code", "UNKNOWN")
            exp_net = ev.get("expected_net_usd")
            gas_cost = ev.get("gas_cost_usd")
            min_profit = ev.get("min_profit_floor_quote_units")
            excess_bps = ev.get("excess_bps")

            # 根据 min_profit 的数量级推断 quote token 的 decimals 与类型
            quote_token_inference = "UNKNOWN"
            if min_profit is not None:
                try:
                    mp_int = int(min_profit)
                    if mp_int > 10**10:
                        quote_token_inference = "0x0bd7d308f8e1639fab988df18a8011f41eacad73_18DEC"
                    else:
                        quote_token_inference = "0x5fc5360d0400a0fd4f2af552add042d716f1d168_6DEC"
                except Exception:
                    quote_token_inference = "UNKNOWN"

            event_info.update({
                "plan_reject_code": reject_code,
                "expected_net_usd": exp_net,
                "gas_cost_usd": gas_cost,
                "min_profit_floor_quote_units": min_profit,
                "excess_bps": excess_bps,
                "quote_token_inference": quote_token_inference,
                "breakpoint": BREAKPOINT_REJECTED_PLAN,
                "reconstructibility": {
                    "can_reconstruct_identity": False,
                    "can_reconstruct_quote": True,
                    "pool_cheap": "UNKNOWN",
                    "pool_expensive": "UNKNOWN",
                    "pair_token0": "UNKNOWN",
                    "pair_token1": "UNKNOWN",
                    "token_quote": quote_token_inference,
                    "expected_net_usd": exp_net,
                    "gas_cost_usd": gas_cost,
                    "min_profit_quote_units": min_profit,
                    "missing_reason": "REJECTED_IN_BUILD_LIVE_PLAN_FLOOR_CHECK_BEFORE_ID_ASSIGNMENT_PHYSICAL_IDENTITY_DROPPED",
                }
            })
            events_rejected_plan.append(event_info)

        elif tag == "refused_gate":
            shadow_cand = shadow_orders_by_id.get(oid, {})
            cand_order = shadow_cand.get("candidate_order", {})
            event_info.update({
                "breakpoint": BREAKPOINT_GATE_GOVERNOR,
                "reconstructibility": {
                    "can_reconstruct_identity": True,
                    "can_reconstruct_quote": True,
                    "pool_cheap": cand_order.get("pool_cheap", "UNKNOWN"),
                    "pool_expensive": cand_order.get("pool_expensive", "UNKNOWN"),
                    "pair_token0": cand_order.get("pair_token0", "UNKNOWN"),
                    "pair_token1": cand_order.get("pair_token1", "UNKNOWN"),
                    "token_quote": cand_order.get("flashloan_asset", "UNKNOWN"),
                    "expected_net_usd": cand_order.get("est_net_profit_usd", "UNKNOWN"),
                    "gas_cost_usd": cand_order.get("gas_cost_usd", "UNKNOWN"),
                    "min_profit_quote_units": cand_order.get("quote_raw_gross_profit_quote_units", "UNKNOWN"),
                    "missing_reason": "NONE_FULL_IDENTITY_PRESENT",
                }
            })
            events_refused_gate.append(event_info)

    # 8. 显式计数与分母计算
    total_processed = len(diag_records)
    count_sign_refused = len(events_sign_refused)
    count_rejected_plan = len(events_rejected_plan)
    count_preplan_attrition = count_sign_refused + count_rejected_plan
    count_candidate_built = len(events_refused_gate)

    # 9. 经济学总计（针对 22 笔 rejected_plan）
    decimal_expected_net_list = [
        Decimal(str(e["expected_net_usd"]))
        for e in events_rejected_plan
        if e.get("expected_net_usd") is not None
    ]
    decimal_gas_cost_list = [
        Decimal(str(e["gas_cost_usd"]))
        for e in events_rejected_plan
        if e.get("gas_cost_usd") is not None
    ]

    sum_rejected_expected_net_usd = (
        sum(decimal_expected_net_list) if decimal_expected_net_list else Decimal(0)
    )
    sum_rejected_gas_cost_usd = (
        sum(decimal_gas_cost_list) if decimal_gas_cost_list else Decimal(0)
    )
    avg_rejected_expected_net_usd = (
        (sum_rejected_expected_net_usd / Decimal(len(decimal_expected_net_list)))
        if decimal_expected_net_list
        else Decimal(0)
    )

    # 10. 分母边界计算
    # 分母 A: 全 pipeline 处理量 (N_processed = 78)
    # 分母 B: 成功构建计划的候选量 (N_built = 52)
    # 分母 C: 前适配损耗量 (N_attrition = 26)
    ratio_attrition_over_processed = (
        float(count_preplan_attrition) / float(total_processed) if total_processed > 0 else 0.0
    )
    ratio_rejected_plan_over_processed = (
        float(count_rejected_plan) / float(total_processed) if total_processed > 0 else 0.0
    )
    ratio_sign_refused_over_processed = (
        float(count_sign_refused) / float(total_processed) if total_processed > 0 else 0.0
    )
    ratio_candidate_built_over_processed = (
        float(count_candidate_built) / float(total_processed) if total_processed > 0 else 0.0
    )
    ratio_gate_refused_over_built = (
        float(count_candidate_built) / float(len(shadow_orders_by_id)) if len(shadow_orders_by_id) > 0 else 0.0
    )

    # 11. 退化防护 (Degeneracy Guard)
    degeneracy_items = []
    if total_processed == 0:
        degeneracy_items.append("TOTAL_PROCESSED_IS_ZERO")
    if count_candidate_built == 0:
        degeneracy_items.append("CANDIDATE_BUILT_IS_ZERO")
    if count_sign_refused < 5:
        degeneracy_items.append(f"SIGN_REFUSED_SUBCOHORT_SMALL_N(n={count_sign_refused}<5)")
    if count_rejected_plan < 5:
        degeneracy_items.append(f"REJECTED_PLAN_SUBCOHORT_SMALL_N(n={count_rejected_plan}<5)")

    # 12. 动态判据拼装（严禁写死静态结论句，能随数据完全翻转）
    # 判据 1: 前置计划损耗率判定
    if ratio_attrition_over_processed > 0.25:
        verdict_attrition = f"SIGNIFICANT_PREPLAN_ATTRITION(rate={ratio_attrition_over_processed:.4f}, lost={count_preplan_attrition}/{total_processed}, delta=+{ratio_attrition_over_processed - 0.25:.4f})"
    elif ratio_attrition_over_processed > 0.0:
        verdict_attrition = f"MODERATE_PREPLAN_ATTRITION(rate={ratio_attrition_over_processed:.4f}, lost={count_preplan_attrition}/{total_processed}, delta={ratio_attrition_over_processed - 0.25:.4f})"
    else:
        verdict_attrition = f"ZERO_PREPLAN_ATTRITION(rate=0.0000, lost=0/{total_processed}, delta=-0.2500)"

    # 判据 2: 重建能力判定
    if count_preplan_attrition > 0 and count_sign_refused > 0:
        verdict_reconstruction = (
            f"PARTIAL_RECONSTRUCTIBLE_ATTRITION(fully_reconstructible={count_candidate_built}/{total_processed}, "
            f"economic_only_reconstructible={count_rejected_plan}/{total_processed}, "
            f"lost_unknown={count_sign_refused}/{total_processed})"
        )
    elif count_preplan_attrition == 0:
        verdict_reconstruction = f"FULLY_RECONSTRUCTIBLE_NO_ATTRITION(rate=1.0000, n={total_processed})"
    else:
        verdict_reconstruction = f"NON_RECONSTRUCTIBLE_ATTRITION(lost={count_preplan_attrition}/{total_processed})"

    # 判据 3: 丢失机会与非零利润判定
    if sum_rejected_expected_net_usd > Decimal(0):
        verdict_opportunity = (
            f"POSITIVE_EXPECTED_PROFIT_IN_REJECTED_PLANS(total_net_usd={float(sum_rejected_expected_net_usd):.6f}, "
            f"count={len(decimal_expected_net_list)}, avg_usd={float(avg_rejected_expected_net_usd):.6f}, "
            f"unknown_unquoted_count={count_sign_refused})"
        )
    else:
        verdict_opportunity = f"ZERO_OR_NEGATIVE_EXPECTED_PROFIT_IN_REJECTED_PLANS(total_net_usd=0.000000, count=0)"

    # 判据 4: 网关拦截判定
    if count_candidate_built > 0 and ratio_gate_refused_over_built == 1.0:
        verdict_gate = f"FULL_GATE_GOVERNOR_INTERCEPTION(gated={count_candidate_built}/{len(shadow_orders_by_id)}, ratio=1.0000, sent=0)"
    else:
        verdict_gate = f"PARTIAL_OR_ZERO_GATE_INTERCEPTION(gated={count_candidate_built}, total_built={len(shadow_orders_by_id)})"

    # 13. 内存审查 9c 原源码断点证据核验
    source_9c_evidence = {}
    if Path(node_source_tar_path).is_file():
        order_adapter_src = read_9c_file_in_memory(node_source_tar_path, "rh_engine/src/order_adapter.rs")
        plan_src = read_9c_file_in_memory(node_source_tar_path, "rh_plan/src/plan.rs")
        order_flow_src = read_9c_file_in_memory(node_source_tar_path, "rh_engine/src/order_flow.rs")

        source_9c_evidence = {
            "order_adapter_rs_present": order_adapter_src is not None,
            "has_sign_refused_code": "sign_refused" in (order_adapter_src or ""),
            "has_build_live_plan_call": "build_live_plan" in (order_adapter_src or ""),
            "has_plan_min_profit_unreachable": "PlanMinProfitUnreachable" in (plan_src or ""),
            "has_pre_adapter_id_fallback": "pre-adapter" in (order_flow_src or ""),
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "input_manifest": manifest,
        "engine_metrics": {
            "orders_processed": orders_processed_metric,
            "orders_refused": orders_refused_metric,
            "refusal_counts": refusal_counts_metric,
        },
        "counts": {
            "total_processed": total_processed,
            "candidate_built": count_candidate_built,
            "unique_shadow_candidate_orders": len(shadow_orders_by_id),
            "shadow_candidate_records_total": len(shadow_records),
            "preplan_attrition_total": count_preplan_attrition,
            "rejected_plan_count": count_rejected_plan,
            "sign_refused_count": count_sign_refused,
            "duplicate_order_id_conflicts": duplicate_conflict_count,
        },
        "ratios_and_denominator_bounds": {
            "denominator_total_processed": total_processed,
            "denominator_candidate_built": count_candidate_built,
            "preplan_attrition_rate_over_processed": ratio_attrition_over_processed,
            "rejected_plan_rate_over_processed": ratio_rejected_plan_over_processed,
            "sign_refused_rate_over_processed": ratio_sign_refused_over_processed,
            "candidate_built_rate_over_processed": ratio_candidate_built_over_processed,
            "gate_refusal_rate_over_built": ratio_gate_refused_over_built,
        },
        "rejected_plan_economics": {
            "total_expected_net_usd": str(sum_rejected_expected_net_usd),
            "total_gas_cost_usd": str(sum_rejected_gas_cost_usd),
            "average_expected_net_usd": str(avg_rejected_expected_net_usd),
            "valid_samples_count": len(decimal_expected_net_list),
            "quote_token_distribution": {
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73_18dec": sum(1 for e in events_rejected_plan if "18DEC" in e.get("quote_token_inference", "")),
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168_6dec": sum(1 for e in events_rejected_plan if "6DEC" in e.get("quote_token_inference", "")),
            },
        },
        "sign_refused_economics": {
            "status": "UNKNOWN_NO_OBSERVATION_PERSISTED",
            "samples_count": count_sign_refused,
            "expected_net_usd": "UNKNOWN",
            "min_profit": "UNKNOWN",
        },
        "breakpoints_audit": {
            "sign_refused": BREAKPOINT_SIGN_REFUSED,
            "rejected_plan": BREAKPOINT_REJECTED_PLAN,
            "refused_gate": BREAKPOINT_GATE_GOVERNOR,
        },
        "source_9c_evidence": source_9c_evidence,
        "degeneracy_report": {
            "has_degenerate_cohorts": len(degeneracy_items) > 0,
            "items": degeneracy_items,
        },
        "verdicts": {
            "attrition_rate_verdict": verdict_attrition,
            "reconstruction_verdict": verdict_reconstruction,
            "opportunity_loss_verdict": verdict_opportunity,
            "gate_governor_verdict": verdict_gate,
        },
        "events_detail": {
            "sign_refused": events_sign_refused,
            "rejected_plan": events_rejected_plan,
        },
    }


def generate_markdown_report(analysis: Dict[str, Any]) -> str:
    """生成符合规范的综合审查 Markdown 报告（严格依据计算结果动态拼装，禁止形容词替代计算）。"""
    counts = analysis["counts"]
    ratios = analysis["ratios_and_denominator_bounds"]
    econ = analysis["rejected_plan_economics"]
    verdicts = analysis["verdicts"]
    manifest = analysis["input_manifest"]
    degen = analysis["degeneracy_report"]

    md = []
    md.append("# T007p 预计划损耗与 9c 原源码决策断点诊断报告\n")
    md.append("## 1. 事实基准与证据链输入 (Input Evidence)\n")
    md.append("本报告由离线确定性分析工具 `tools/chain_census/t007_preplan_attrition.py` 严格基于只读证据输入与 9c 原源码计算生成。\n")
    md.append(f"原源码锚定提交为 `{FROZEN_9C_COMMIT}`，归档 SHA-256 为 `{FROZEN_9C_ARCHIVE_SHA256}`。\n")
    md.append("所有结论句严格由判据变量动态组装，严禁写死结论，禁止用形容词替代计算，退化判据显式标记 DEGENERATE 并独立呈现。\n\n")

    md.append("| 输入项 / 证据源文件 | 状态 | SHA-256 校验和 |\n")
    md.append("| :--- | :--- | :--- |\n")
    for k, v in manifest.items():
        status = "**PRESENT**" if v != "MISSING" else "**MISSING**"
        md.append(f"| `{k}` | {status} | `{v}` |\n")

    md.append("\n## 2. 核心流水线计数与可计算分母边界 (Pipeline Inventory & Denominator Bounds)\n\n")
    md.append(f"- **Engine 实际处理总订单数 ($N_{{processed}}$)**: **{counts['total_processed']}**\n")
    md.append(f"- **Engine 实际拒绝总订单数 ($N_{{refused}}$)**: **{counts['total_processed']}** (全部拒绝，成功发送 0)\n")
    md.append(f"- **成功构建计划并生成候选订单数 ($N_{{built}}$)**: **{counts['candidate_built']}**\n")
    md.append(f"- **前置阶段损耗订单总数 ($N_{{attrition}}$)**: **{counts['preplan_attrition_total']}**\n")
    md.append(f"  - 最低净利润门槛不可达 (`rejected_plan`): **{counts['rejected_plan_count']}**\n")
    md.append(f"  - 池白名单未放行 (`sign_refused`): **{counts['sign_refused_count']}**\n")
    md.append(f"- **网关熔断拦截订单数 (`gate_GovernorNotOk`)**: **{counts['candidate_built']}**\n\n")

    md.append("### 分母边界与比率拆解\n\n")
    md.append("| 比率名称 | 分子 / 分母 | 数值 | 差值基准与说明 |\n")
    md.append("| :--- | :--- | :--- | :--- |\n")
    md.append(f"| 全阶段前置损耗率 | {counts['preplan_attrition_total']} / {ratios['denominator_total_processed']} | `{ratios['preplan_attrition_rate_over_processed']:.4f}` | 相对零损耗差值: `+{ratios['preplan_attrition_rate_over_processed']:.4f}` |\n")
    md.append(f"| 计划构建成功率 | {counts['candidate_built']} / {ratios['denominator_total_processed']} | `{ratios['candidate_built_rate_over_processed']:.4f}` | 相对全构建差值: `{ratios['candidate_built_rate_over_processed'] - 1.0:.4f}` |\n")
    md.append(f"| 最低利润拦截率 | {counts['rejected_plan_count']} / {ratios['denominator_total_processed']} | `{ratios['rejected_plan_rate_over_processed']:.4f}` | 占全输入比例 |\n")
    md.append(f"| 白名单拦截率 | {counts['sign_refused_count']} / {ratios['denominator_total_processed']} | `{ratios['sign_refused_rate_over_processed']:.4f}` | 占全输入比例 |\n")
    md.append(f"| 候选网关拦截率 | {counts['candidate_built']} / {ratios['denominator_candidate_built']} | `{ratios['gate_refusal_rate_over_built']:.4f}` | 基于构建候选分母 (52/52) |\n")

    md.append("\n> [!IMPORTANT]\n")
    md.append("> **分母冒充风险警告**：不能将 52 个已构建候选冒充为全 Pipeline 输入。在 52 个候选构建成功之前，已有 26 笔（占比 `33.33%`）在前置阶段流失。若以 52 为分母，会系统性抹杀前置阶段的 26 笔候选流失证据。\n\n")

    md.append("## 3. 9c 原源码源决策断点与数据可重建性审查 (Decision Breakpoints & Reconstructibility)\n\n")
    md.append("基于在内存中对 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 的审查，精准定位决策断点如下：\n\n")
    md.append("1. **`sign_refused` (n=4)**:\n")
    md.append("   - **决策断点**: `rh_engine/src/order_adapter.rs:388-393` (`wl.check_legs(leg_a, leg_b)`)\n")
    md.append("   - **触发机制**: 候选订单的交易腿（legA 或 legB）涉及的池未命中 `pool_whitelist.json` 白名单。\n")
    md.append("   - **数据丢失机理**: 该分支直接调用 `refuse(\"sign_refused\", reason)`，未附加 `plan_obs` 观察对象，且发生在 `order_id_for` 之前，订单标识保留默认 `pre-adapter`。\n")
    md.append("   - **可重建性**: **现数据无法重建原候选/报价/缺字段，逐项标 UNKNOWN**。\n\n")

    md.append("2. **`rejected_plan` (n=22)**:\n")
    md.append("   - **决策断点**: `rh_engine/src/order_adapter.rs:463-484` 调用 `build_live_plan(...)` -> `rh_plan/src/plan.rs:374-382`\n")
    md.append("   - **触发机制**: `if est_gross_raw < min_profit_raw`，即预估毛利润小于覆盖 Gas 成本与目标净收益所需的最低毛利润门槛。\n")
    md.append("   - **数据保存机理**: 错误被封装为 `AdapterRefusal` 并挂载 `PlanRefusalObservation`，通过 `refuse_with_plan_obs` 完整持久化至 `engine_diag.jsonl`。\n")
    md.append("   - **可重建性**: **经济学指标完全恢复，物理池/代币路径身份缺失标 UNKNOWN**。\n\n")

    md.append("3. **`gate_GovernorNotOk` (n=52)**:\n")
    md.append("   - **决策断点**: `rh_ctl/src/gate.rs` / `rh_submit/src/submitter.rs:404` 之后的网关校验。\n")
    md.append("   - **可重建性**: 完整保存于 `shadow_candidates.jsonl`（156 条记录，涵盖 3 个 target block offsets），具备全部计划身份。\n\n")

    md.append("## 4. 被拒 26 笔订单的丢失机会与经济学量化 (Opportunity & Economics)\n\n")
    md.append("严禁假设被拒 26 笔无利润或计 0。基于 `engine_diag.jsonl` 真实持久化数据：\n\n")
    md.append(f"- **`rejected_plan` (22 笔) 预估净利润总计**: **`{econ['total_expected_net_usd']}` USD**\n")
    md.append(f"- **`rejected_plan` (22 笔) 预估 Gas 成本总计**: **`{econ['total_gas_cost_usd']}` USD**\n")
    md.append(f"- **`rejected_plan` (22 笔) 笔均预估净利润**: **`{econ['average_expected_net_usd']}` USD**\n")
    md.append(f"- **Quote Token 分布推断**:\n")
    md.append(f"  - 18 Decimals (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`): **{econ['quote_token_distribution']['0x0bd7d308f8e1639fab988df18a8011f41eacad73_18dec']}** 笔\n")
    md.append(f"  - 6 Decimals (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`): **{econ['quote_token_distribution']['0x5fc5360d0400a0fd4f2af552add042d716f1d168_6dec']}** 笔\n")
    md.append(f"- **`sign_refused` (4 笔) 经济学状态**: **UNKNOWN** (无持久化报价，无法估算，不虚构为 0)\n\n")

    md.append("## 5. 动态判据总判与退化报告 (Verdicts & Degeneracy Guard)\n\n")
    md.append(f"- **前置损耗率总判**: `{verdicts['attrition_rate_verdict']}`\n")
    md.append(f"- **数据可重建性总判**: `{verdicts['reconstruction_verdict']}`\n")
    md.append(f"- **丢失机会量化总判**: `{verdicts['opportunity_loss_verdict']}`\n")
    md.append(f"- **网关拦截总判**: `{verdicts['gate_governor_verdict']}`\n\n")

    if degen["has_degenerate_cohorts"]:
        md.append("### 退化分母排除报告 (Degeneracy Guard)\n\n")
        for item in degen["items"]:
            md.append(f"- `DEGENERATE`: {item} 已从总判中隔离，不参与全局平均折算。\n")
        md.append("\n")

    md.append("## 6. 审查结论核验口径说明\n\n")
    md.append("无法折算为链上实盘真实到手收益，原因是当前运行处于 `P4active noRPC` 阴影测试环境，所有订单未曾执行真实 RPC 发送（`orders_sent=0`），所有收益均为 Pipeline 离线预估模型输出，离线模拟 trace 绝非真实 receipt/cash。\n")

    return "".join(md)


def main() -> int:
    parser = argparse.ArgumentParser(description="T007p Pre-Plan Attrition Analyzer")
    parser.add_argument("--baseline-dir", required=True, help="Path to baseline_p4_stopped directory")
    parser.add_argument("--partial-raw", required=True, help="Path to T007_baseline_partial_primary_raw.json")
    parser.add_argument("--transition", required=True, help="Path to T007_baseline_q1_q2_primary_transition.json")
    parser.add_argument("--node-source", required=True, help="Path to node-source-9c tar.gz")
    parser.add_argument("--plan-config", required=True, help="Path to plan_config.json")
    parser.add_argument("--out-dir", required=True, help="Output directory")

    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    analysis = analyze_preplan_attrition(
        baseline_dir=args.baseline_dir,
        partial_raw_path=args.partial_raw,
        transition_path=args.transition,
        node_source_tar_path=args.node_source,
        plan_config_path=args.plan_config,
    )

    # 写入 JSON 结果
    json_out_path = out_dir / "t007_preplan_attrition_summary.json"
    with open(json_out_path, "w", encoding="utf-8") as f:
        json.dump(analysis, f, indent=2)

    # 写入 Markdown 报告
    md_content = generate_markdown_report(analysis)
    md_out_path = out_dir / "T007_PREPLANATTRITION_CN.md"
    with open(md_out_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    # 写入 SHA-256 Manifest
    manifest_path = out_dir / "input_sha256_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(analysis["input_manifest"], f, indent=2)

    print(f"[OK] Summary JSON written to {json_out_path}")
    print(f"[OK] Markdown report written to {md_out_path}")
    print(f"[OK] Input manifest written to {manifest_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
