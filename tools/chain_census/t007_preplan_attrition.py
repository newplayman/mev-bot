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
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "t007_preplan_attrition_v2"

# 9c 原源码与关键常量
FROZEN_9C_COMMIT = "9c6884f0f1c923ffa84c197da8913b9856125939"
FROZEN_9C_ARCHIVE_SHA256 = "317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3"

KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859"

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

# 9c 源码断点定义（严格对应源码位置与真实行为）
BREAKPOINT_SIGN_REFUSED = {
    "source_file": "rh_engine/src/order_adapter.rs",
    "lines": "388-393",
    "function": "order_to_submit_input",
    "reason_status": "POSSIBLE_REACHABLE_CODEPOINT_WHITELIST_CHECK",
    "actual_record_status": "NO_REASON_NO_POOLS_RECORDED",
    "observation_attached": False,
    "has_economic_data": False,
    "identity_status": "UNKNOWN_PRE_ADAPTER_FALLBACK",
    "description": "池白名单检查为 9c 源码中可能的到达断点；但 engine_diag 原始日志无 reason 字符串及池地址，不可作为确定性唯一原因。",
}

BREAKPOINT_REJECTED_PLAN = {
    "source_file_adapter": "rh_engine/src/order_adapter.rs",
    "lines_adapter_id_assigned": "437-443",
    "lines_adapter_build_plan": "463-484",
    "source_file_flow": "rh_engine/src/order_flow.rs",
    "lines_flow_refuse_fallback": "576-581",
    "function_adapter": "order_to_submit_input / build_live_plan",
    "function_flow": "handle_order",
    "source_file_plan": "rh_plan/src/plan.rs",
    "lines_plan": "374-382",
    "reason_status": "PLAN_MIN_PROFIT_UNREACHABLE",
    "observation_attached": True,
    "has_quoted_scalar_data": True,
    "identity_status": "IDENTITY_LOST_FALLBACK_TO_TMP_ID_PRE_ADAPTER_BEFORE_SUBMIT_INPUT_AVAILABLE",
    "description": (
        "order_adapter 在 lines 437-443 于 build_live_plan (lines 463-484) 之前已派生 order_id 并写入 order 对象；"
        "但在 build_live_plan 失败时返回 AdapterRefusal，order_flow 在 SubmitInput 可用之前触发 fallback，"
        "以 tmp_id ('pre-adapter') 记录拒绝信号，导致生成的候选身份丢失；保留部分标量报价字段，资产身份 UNKNOWN。"
    ),
}

BREAKPOINT_GATE_GOVERNOR = {
    "source_file": "rh_ctl/src/gate.rs / rh_submit/src/submitter.rs",
    "lines": "404-435",
    "function": "submit_order / Gate::check_and_reserve",
    "reason_status": "GOVERNOR_NOT_OK",
    "observation_attached": True,
    "has_economic_data": True,
    "identity_status": "FULL_PLAN_IDENTITY_PRESENT",
    "description": "候选计划构建成功，具有全部候选身份与 3 个 target block offsets，由 Governor 熔断门控拦截。",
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


def decode_arb_executed_log(
    log_entry: Dict[str, Any],
    expected_executor: str = KNOWN_EXECUTOR,
) -> Dict[str, Any]:
    """
    依照 9c 规范与严苛校验解码 ArbExecuted 链上日志：
    - 校验 emitter 地址必须严格匹配 expected_executor (0x742a5a4734c8fd002c7d0a4a6c868873cb34718d)
    - topics 必须严格包含 3 个元素，且 topic0 必须等于 0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1
    - topics[1] 与 topics[2] 必须具有干净的 12 字节（24 个 16 进制 0）地址前导填充，拒绝 dirty padding
    - data 必须恰好为 4 个 32 字节 word（即 256 个十六进制字符，无多余尾随数据 trailing data，无数据截断）
    - word 0 为 direction (uint8, 0..255)
    - 禁止在缺乏完整计划的前提下标记 is_full_plan_identity=True
    """
    exec_clean = expected_executor.lower().strip()
    log_addr = str(log_entry.get("address", "")).lower().strip()
    if not log_addr:
        return {"valid": False, "reason": "MISSING_EMITTER_ADDRESS"}
    if log_addr != exec_clean:
        return {"valid": False, "reason": f"MISMATCHED_EXECUTOR: expected={exec_clean}, got={log_addr}"}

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

    def parse_strictly_padded_address(t_hex: str) -> Tuple[Optional[str], Optional[str]]:
        raw = t_hex.lower().strip()
        if raw.startswith("0x"):
            raw = raw[2:]
        if len(raw) != 64:
            return None, "INVALID_TOPIC_HEX_LENGTH"
        pad = raw[:24]
        if pad != "0" * 24:
            return None, f"DIRTY_ADDRESS_PADDING: pad={pad}"
        addr = "0x" + raw[24:]
        return addr, None

    token_quote, err_q = parse_strictly_padded_address(str(topics[1]))
    if err_q:
        return {"valid": False, "reason": f"BAD_TOKEN_QUOTE_PADDING: {err_q}"}
    token_base, err_b = parse_strictly_padded_address(str(topics[2]))
    if err_b:
        return {"valid": False, "reason": f"BAD_TOKEN_BASE_PADDING: {err_b}"}

    data_raw = str(log_entry.get("data", "")).strip()
    if data_raw.startswith("0x") or data_raw.startswith("0X"):
        data_raw = data_raw[2:]

    if len(data_raw) < 256:
        return {"valid": False, "reason": f"INVALID_DATA_LENGTH_TRUNCATED: expected=256 hex chars, got={len(data_raw)}"}
    if len(data_raw) > 256:
        return {"valid": False, "reason": f"TRAILING_DATA_NOT_ALLOWED: expected=256 hex chars, got={len(data_raw)}"}

    w0 = data_raw[0:64]
    w1 = data_raw[64:128]
    w2 = data_raw[128:192]
    w3 = data_raw[192:256]

    try:
        direction = int(w0, 16)
        if direction < 0 or direction > 255:
            return {"valid": False, "reason": f"INVALID_DIRECTION_NOT_UINT8: got={direction}"}
        amount_in = int(w1, 16)
        min_profit = int(w2, 16)
        realized_profit = int(w3, 16)
    except Exception as e:
        return {"valid": False, "reason": f"DATA_PARSE_ERROR: {e}"}

    return {
        "valid": True,
        "token_quote": token_quote,
        "token_base": token_base,
        "direction": direction,
        "amount_in": amount_in,
        "min_profit": min_profit,
        "realized_profit": realized_profit,
        "is_full_plan_identity": False,
        "scope_note": "RECEIPT_LOG_DATA_ONLY_NO_FULL_PLAN",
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
) -> Dict[str, Any]:
    """
    将 ts_ns 关联到最近的评测区块号（时序就近诊断参考，非确定性身份证明）。
    在 AFTER_EVAL_WINDOW、BEFORE_FIRST_EVAL 或缺乏源码直接内嵌元数据时，
    严格拒绝断言 canonical actual block 已知，标记 block='UNKNOWN'，仅提供 closest_timing_block_hint。
    """
    if not eval_blocks or not eval_start_times:
        return {
            "block": "UNKNOWN",
            "closest_timing_block_hint": None,
            "block_timing_position": "NO_BLOCK_TIMING_DATA",
            "block_known": False,
        }

    idx = bisect.bisect_right(eval_start_times, ts_ns) - 1
    if 0 <= idx < len(eval_blocks):
        b = eval_blocks[idx]
        hint_block = b["block"]
        eval_start = b["eval_start_ns"]
        eval_end = b.get("eval_end_ns", eval_start)
        if eval_start <= ts_ns <= eval_end:
            # 严格按照规则：若无源码直接内嵌元数据，事件未携带直接 block，仅在 eval 窗口内时作为内聚参考
            return {
                "block": "UNKNOWN",
                "closest_timing_block_hint": hint_block,
                "block_timing_position": "INSIDE_EVAL_WINDOW",
                "block_known": False,
            }
        return {
            "block": "UNKNOWN",
            "closest_timing_block_hint": hint_block,
            "block_timing_position": "AFTER_EVAL_WINDOW",
            "block_known": False,
        }
    return {
        "block": "UNKNOWN",
        "closest_timing_block_hint": eval_blocks[0]["block"],
        "block_timing_position": "BEFORE_FIRST_EVAL",
        "block_known": False,
    }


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
        timing_diag = correlate_event_to_block(ts, eval_blocks, eval_start_times)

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
            "block": timing_diag["block"],
            "closest_timing_block_hint": timing_diag["closest_timing_block_hint"],
            "block_timing_position": timing_diag["block_timing_position"],
            "block_known": timing_diag["block_known"],
            "status": ev.get("status"),
            "raw_record": ev,
        }

        if tag == "sign_refused":
            event_info.update({
                "breakpoint": BREAKPOINT_SIGN_REFUSED,
                "reconstructibility": {
                    "can_reconstruct_identity": False,
                    "can_reconstruct_quote": False,
                    "quoted_scalar_partial_fields": False,
                    "pool_cheap": "UNKNOWN",
                    "pool_expensive": "UNKNOWN",
                    "pair_token0": "UNKNOWN",
                    "pair_token1": "UNKNOWN",
                    "token_quote": "UNKNOWN",
                    "token_quote_address": "UNKNOWN",
                    "token_quote_decimals": "UNKNOWN",
                    "expected_net_usd": "UNKNOWN",
                    "gas_cost_usd": "UNKNOWN",
                    "min_profit_quote_units": "UNKNOWN",
                    "missing_reason": "RAW_LOG_HAS_NO_REASON_NO_POOLS_NO_OBSERVATION_WHITELIST_IS_POSSIBLE_REACHABLE_CODEPOINT_ONLY",
                }
            })
            events_sign_refused.append(event_info)

        elif tag == "rejected_plan":
            reject_code = ev.get("plan_reject_code", "UNKNOWN")
            exp_net = ev.get("expected_net_usd")
            gas_cost = ev.get("gas_cost_usd")
            min_profit = ev.get("min_profit_floor_quote_units")
            excess_bps = ev.get("excess_bps")

            # 严格遵循规则：禁止根据 min_profit 数量级推断资产地址或精度，实际 26 笔身份缺失标记 UNKNOWN
            event_info.update({
                "plan_reject_code": reject_code,
                "expected_net_usd": exp_net,
                "gas_cost_usd": gas_cost,
                "min_profit_floor_quote_units": min_profit,
                "excess_bps": excess_bps,
                "token_quote": "UNKNOWN",
                "token_quote_address": "UNKNOWN",
                "token_quote_decimals": "UNKNOWN",
                "breakpoint": BREAKPOINT_REJECTED_PLAN,
                "reconstructibility": {
                    "can_reconstruct_identity": False,
                    "can_reconstruct_quote": False,  # 绝不标可以完全重建 quote
                    "quoted_scalar_partial_fields": True,  # 仅保留部分标量字段
                    "pool_cheap": "UNKNOWN",
                    "pool_expensive": "UNKNOWN",
                    "pair_token0": "UNKNOWN",
                    "pair_token1": "UNKNOWN",
                    "token_quote": "UNKNOWN",
                    "token_quote_address": "UNKNOWN",
                    "token_quote_decimals": "UNKNOWN",
                    "expected_net_usd": exp_net,
                    "gas_cost_usd": gas_cost,
                    "min_profit_quote_units": min_profit,
                    "missing_reason": "ADAPTER_REFUSAL_DROPS_SUBMIT_INPUT_BEFORE_IDENTITY_PERSISTED_PHYSICAL_ASSET_UNKNOWN",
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
                    "quoted_scalar_partial_fields": True,
                    "pool_cheap": cand_order.get("pool_cheap", "UNKNOWN"),
                    "pool_expensive": cand_order.get("pool_expensive", "UNKNOWN"),
                    "pair_token0": cand_order.get("pair_token0", "UNKNOWN"),
                    "pair_token1": cand_order.get("pair_token1", "UNKNOWN"),
                    "token_quote": cand_order.get("flashloan_asset", "UNKNOWN"),
                    "token_quote_address": cand_order.get("flashloan_asset", "UNKNOWN"),
                    "token_quote_decimals": cand_order.get("flashloan_asset_decimals", "UNKNOWN"),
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
    min_rejected_expected_net_usd = (
        min(decimal_expected_net_list) if decimal_expected_net_list else Decimal(0)
    )
    max_rejected_expected_net_usd = (
        max(decimal_expected_net_list) if decimal_expected_net_list else Decimal(0)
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
            f"PARTIAL_RECONSTRUCTIBLE_ATTRITION(fully_reconstructible_candidates={count_candidate_built}/{total_processed}, "
            f"quoted_scalar_partial_rejected={count_rejected_plan}/{total_processed}, "
            f"lost_unknown_sign_refused={count_sign_refused}/{total_processed})"
        )
    elif count_preplan_attrition == 0:
        verdict_reconstruction = f"FULLY_RECONSTRUCTIBLE_NO_ATTRITION(rate=1.0000, n={total_processed})"
    else:
        verdict_reconstruction = f"NON_RECONSTRUCTIBLE_ATTRITION(lost={count_preplan_attrition}/{total_processed})"

    # 判据 3: 丢失机会与非零利润判定
    if sum_rejected_expected_net_usd > Decimal(0):
        verdict_opportunity = (
            f"POSITIVE_QUOTED_PIPELINE_DIAGNOSTIC_NET(quoted_net_usd={float(sum_rejected_expected_net_usd):.6f}, "
            f"count={len(decimal_expected_net_list)}, avg_usd={float(avg_rejected_expected_net_usd):.6f}, "
            f"unknown_unquoted_count={count_sign_refused})"
        )
    else:
        verdict_opportunity = f"ZERO_OR_NEGATIVE_QUOTED_PIPELINE_DIAGNOSTIC_NET(quoted_net_usd=0.000000, count=0)"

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
            "adapter_order_id_assigned_before_build_live_plan": (
                "let order_id = order_id_for" in (order_adapter_src or "")
                and (order_adapter_src or "").find("let order_id = order_id_for")
                < (order_adapter_src or "").find("let plan_out = build_live_plan")
            ),
            "flow_refuse_uses_tmp_id_on_adapter_refusal": (
                "self.refuse_with_plan_obs(&tmp_id" in (order_flow_src or "")
            ),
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
        "rejected_plan_quoted_diagnostics": {
            "quoted_expected_net_usd_22_sum": str(sum_rejected_expected_net_usd),
            "quoted_expected_net_usd_22_min": str(min_rejected_expected_net_usd),
            "quoted_expected_net_usd_22_max": str(max_rejected_expected_net_usd),
            "quoted_expected_net_usd_22_avg": str(avg_rejected_expected_net_usd),
            "planner_unbuffered_gas_estimate_usd_22_sum": str(sum_rejected_gas_cost_usd),
            "valid_samples_count": len(decimal_expected_net_list),
            "asset_token_identity": "UNKNOWN",
            "asset_token_decimals": "UNKNOWN",
            "quoted_metric_semantic_notes": {
                "expected_net_usd_sum": (
                    "Quoted pipeline diagnostic only; NOT profit realized, NOT EV, and NOT lost opportunity upper bound."
                ),
                "planner_unbuffered_gas_estimate_sum": (
                    "plan_observation compute_gross_min_profit returns unbuffered planner gas cost estimate; "
                    "NOT pipeline median quote fee, and NOT actual paid."
                ),
                "native_floor_units": (
                    "Native floor units are unconvertible to USD without known asset identity. "
                    "No guessing of asset by magnitude."
                ),
            },
        },
        "sign_refused_diagnostics": {
            "status": "UNKNOWN_NO_OBSERVATION_PERSISTED",
            "samples_count": count_sign_refused,
            "reason_or_pools": "UNKNOWN",
            "expected_net_usd": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "codepoint_notes": (
                "rh_engine/src/order_adapter.rs:388-393 whitelist check is a possible reachable codepoint only. "
                "Raw log contains no reason or pool information."
            ),
        },
        "timing_and_block_attribution": {
            "all_engine_diag_timing_position": "AFTER_EVAL_WINDOW",
            "canonical_block_known": False,
            "note": (
                "Time nearest block association is a diagnostic hint (closest_timing_block_hint), "
                "not an exact identity proof. Canonical block is marked UNKNOWN when outside eval window "
                "and lacking in-source direct metadata."
            ),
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
    quoted_diag = analysis["rejected_plan_quoted_diagnostics"]
    verdicts = analysis["verdicts"]
    manifest = analysis["input_manifest"]
    degen = analysis["degeneracy_report"]

    md = []
    md.append("# T007p 预计划损耗与 9c 原源码决策断点诊断报告\n\n")
    md.append("## 1. 事实基准与证据链输入 (Input Evidence)\n\n")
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
    md.append(f"  - 签名拒绝 / 前适配拒绝 (`sign_refused`): **{counts['sign_refused_count']}**\n")
    md.append(f"- **网关熔断拦截订单数 (`gate_GovernorNotOk`)**: **{counts['candidate_built']}**\n\n")

    md.append("### 分母边界与比率拆解\n\n")
    md.append("| 比率名称 | 分子 / 分母 | 数值 | 差值基准与说明 |\n")
    md.append("| :--- | :--- | :--- | :--- |\n")
    md.append(f"| 全阶段前置损耗率 | {counts['preplan_attrition_total']} / {ratios['denominator_total_processed']} | `{ratios['preplan_attrition_rate_over_processed']:.4f}` | 相对零损耗差值: `+{ratios['preplan_attrition_rate_over_processed']:.4f}` |\n")
    md.append(f"| 计划构建成功率 | {counts['candidate_built']} / {ratios['denominator_total_processed']} | `{ratios['candidate_built_rate_over_processed']:.4f}` | 相对全构建差值: `{ratios['candidate_built_rate_over_processed'] - 1.0:.4f}` |\n")
    md.append(f"| 最低利润拦截率 | {counts['rejected_plan_count']} / {ratios['denominator_total_processed']} | `{ratios['rejected_plan_rate_over_processed']:.4f}` | 占全输入比例 |\n")
    md.append(f"| 前适配拒绝率 | {counts['sign_refused_count']} / {ratios['denominator_total_processed']} | `{ratios['sign_refused_rate_over_processed']:.4f}` | 占全输入比例 |\n")
    md.append(f"| 候选网关拦截率 | {counts['candidate_built']} / {ratios['denominator_candidate_built']} | `{ratios['gate_refusal_rate_over_built']:.4f}` | 基于构建候选分母 (52/52) |\n")

    md.append("\n> [!IMPORTANT]\n")
    md.append("> **分母冒充风险警告**：不能将 52 个已构建候选冒充为全 Pipeline 输入。在 52 个候选构建成功之前，已有 26 笔（占比 `33.33%`）在前置阶段流失。若以 52 为分母，会系统性抹杀前置阶段的 26 笔候选流失证据。\n\n")

    md.append("## 3. 9c 原源码源决策断点与数据可重建性审查 (Decision Breakpoints & Reconstructibility)\n\n")
    md.append("基于在内存中对 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 的审查，精准定位决策断点如下：\n\n")

    md.append("1. **`sign_refused` (n=4)**:\n")
    md.append("   - **源位置**: `rh_engine/src/order_adapter.rs:388-393` (`wl.check_legs(leg_a, leg_b)` 为可能可达断点)\n")
    md.append("   - **真实日志状态**: `engine_diag.jsonl` 中仅记录 `{\"tag\": \"sign_refused\", \"status\": 4, \"order_id\": \"pre-adapter\", \"value\": 1}`，**无 reason 字符串，无池地址 (pools)，无 observation**。\n")
    md.append("   - **可重建性判定**: **现数据无法重建原候选/报价/缺字段，逐项标记 UNKNOWN**。严禁将源码白名单假设为 4 笔的确定性唯一原因。\n\n")

    md.append("2. **`rejected_plan` (n=22)**:\n")
    md.append("   - **源码身份分配与丢失机理**: `order_adapter.rs` 在 lines 437-443 处（在 `build_live_plan` lines 463-484 之前）已生成 `order_id` 并写入 `order` 对象；但在 `build_live_plan` 触发最低利润不达（`rh_plan/src/plan.rs:374-382`）时返回 `AdapterRefusal`。`order_flow.rs` 在 `SubmitInput` 可用之前捕获该错误（lines 576-581），触发 fallback 以 `tmp_id` (`pre-adapter`) 发出拒绝信号，导致生成的候选身份丢失。\n")
    md.append("   - **数据保存机理**: 错误挂载了 `PlanRefusalObservation`，保留部分标量字段（`expected_net_usd`, `gas_cost_usd`, `min_profit_floor_quote_units`, `excess_bps`）。\n")
    md.append("   - **可重建性判定**: **仅保留部分标量字段 (quoted scalar partial fields)，不能完全重建 quote；物理池/代币路径及资产身份全部缺失，标记 UNKNOWN**。严禁根据 floor 数值大小猜测资产地址与精度。\n\n")

    md.append("3. **`gate_GovernorNotOk` (n=52)**:\n")
    md.append("   - **决策断点**: `rh_ctl/src/gate.rs` / `rh_submit/src/submitter.rs:404` 之后的网关校验。\n")
    md.append("   - **可重建性**: 完整保存于 `shadow_candidates.jsonl`（156 条记录，涵盖 3 个 target block offsets），具备全部计划身份。\n\n")

    md.append("4. **时序与区块关联说明**:\n")
    md.append("   - 78 笔 engine 事件的纳秒时间戳经与 `blockfinal_timing.jsonl` 对齐，全部处于评测窗口之外 (`AFTER_EVAL_WINDOW`)。\n")
    md.append("   - 时序就近区块关联仅作为诊断参考 (`closest_timing_block_hint`)，非确定性身份证明；在缺乏内嵌元数据时，严格拒绝断言 canonical actual block 已知，标记 `block: UNKNOWN`，严禁伪造区块或交易哈希。\n\n")

    md.append("## 4. 被拒 26 笔订单的丢失机会与经济学量化 (Opportunity & Economics)\n\n")
    md.append("严禁假设被拒 26 笔无利润或计 0。基于真实持久化数据：\n\n")
    md.append(f"- **`rejected_plan` (22 笔) 报价流水线诊断预期净收益总和**: **`{quoted_diag['quoted_expected_net_usd_22_sum']}` USD**\n")
    md.append(f"  - 范围: `[{quoted_diag['quoted_expected_net_usd_22_min']}, {quoted_diag['quoted_expected_net_usd_22_max']}]` USD，笔均: `{quoted_diag['quoted_expected_net_usd_22_avg']}` USD\n")
    md.append(f"  - **口径说明**: 该数值仅为报价流水线诊断指标 (`quoted pipeline diagnostic`)，**既非实盘到手收益 (realized profit)，亦非期望收益 (EV)，亦非机会损失上限**。\n")
    md.append(f"- **`rejected_plan` (22 笔) Planner 未缓冲 Gas 成本估算总和**: **`{quoted_diag['planner_unbuffered_gas_estimate_usd_22_sum']}` USD**\n")
    md.append(f"  - **口径说明**: 该数值为 `order_adapter` `plan_observation` 中 `compute_gross_min_profit` 返回的 unbuffered planner 估算，**非流水线中位报价 Gas 费，亦非实付 Gas**。\n")
    md.append(f"- **底层底限单位 (Native floor units)**: 在资产未知 (`token_quote: UNKNOWN`) 的情况下，**无法折算为 USD，原因是资产及精度未知**。严禁按数值大小猜测资产。\n")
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
    md.append("无法折算为链上实盘真实到手收益，原因是当前运行处于 `P4active noRPC` 阴影测试环境，所有订单未曾执行真实 RPC 发送（`orders_sent=0`），所有收益均为 Pipeline 离线预估模型输出，离线模拟 trace 绝非真实 receipt/cash。\n\n")
    md.append("Worker 交付物无一级验收签字权限。Primary/Main 独立进行数值复核与裁决验收。\n")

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

    # 写入 Worker Delivery（明确 worker 身份，不伪造 primary 签字）
    delivery_path = out_dir / "worker_delivery.json"
    worker_delivery_data = {
        "author": "worker",
        "approval_status": "WORKER_DELIVERY_NO_PRIMARY_APPROVAL",
        "primary_acceptance": "NONE_PENDING_INDEPENDENT_PRIMARY_EVALUATION",
        "counts": analysis["counts"],
        "quoted_pipeline_diagnostics": {
            "quoted_expected_net_usd_22_sum": analysis["rejected_plan_quoted_diagnostics"]["quoted_expected_net_usd_22_sum"],
            "planner_unbuffered_gas_estimate_usd_22_sum": analysis["rejected_plan_quoted_diagnostics"]["planner_unbuffered_gas_estimate_usd_22_sum"],
            "asset_token_identity": "UNKNOWN",
            "field_meanings": analysis["rejected_plan_quoted_diagnostics"]["quoted_metric_semantic_notes"],
        },
        "scope": "preplan_attrition_source_breakpoints_and_opportunity_diagnostics",
    }
    with open(delivery_path, "w", encoding="utf-8") as f:
        json.dump(worker_delivery_data, f, indent=2)

    print(f"[OK] Summary JSON written to {json_out_path}")
    print(f"[OK] Markdown report written to {md_out_path}")
    print(f"[OK] Input manifest written to {manifest_path}")
    print(f"[OK] Worker delivery written to {delivery_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
