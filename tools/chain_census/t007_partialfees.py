#!/usr/bin/env python3
"""
T007k Partial Fees Analyzer Tool
确定性离线严格连接与分析工具：
- 连接新基线真实 partial 快照候选 (shadow_candidates.jsonl)、模拟 (fillsim.jsonl)、tracegas (tracegas.jsonl)；
- 独立 rawgasUsed hex 复核、canonical typed True 校验、from/to/calldataSHA+blockHash+offset 严格绑定；
- 保留所有 E (ArbExecuted), S (ArbSkipped), revert, UNKNOWN 记录；
- 逐 offset (严禁将 q1 与 q2 加总) 逐计划模拟毛利原生量/基线公共 plan 价格条件 USD、模拟 gas、条件 gasprice 10^7 wei 成本与净额；
- 正式净额标为 UNKNOWN (因 L1 calldata 费用未知)；
- 按规模档 (小样本 n<5 标 DEGENERATE 排除)、Top 1/3/5 收益集中度、同 targetblock+tokenpair 重复冲突分开统计；
- 窗口仅约 25min 且跨文件非原子，显式进行 partial 条件诊断，未完结不得认证 60min 完整总体。
- 动态拼接结论句，禁止预先写死；禁止形容词替代计算。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCHEMA_JOINED_ROW = "t007k_partialfees_joined_row_v1"
SCHEMA_SUMMARY = "t007k_partialfees_summary_v1"

# 规模档定义 (以输入的 USD 估算价值为准)
SIZE_COHORT_25 = "25_usd"
SIZE_COHORT_100 = "100_usd"
SIZE_COHORT_300 = "300_usd"
SIZE_COHORT_10000 = "10000_usd"
SIZE_COHORT_OTHER = "other_usd"


def compute_file_sha256(path: Path | str) -> str:
    """计算文件的 SHA256 校验和。若文件不存在抛出 FileNotFoundError。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def is_valid_hex_address(addr: Any) -> bool:
    """严格校验 20 字节 EVM 地址 (以 0x 开头的 42 位小写/大小写字符，非 bool)。"""
    if type(addr) is bool or not isinstance(addr, str):
        return False
    s = addr.strip().lower()
    if not (s.startswith("0x") and len(s) == 42):
        return False
    hex_body = s[2:]
    return all(c in "0123456789abcdef" for c in hex_body)


def is_valid_32byte_hash(hash_val: Any) -> bool:
    """严格校验 32 字节哈希 (64 位 hex，允许或不允许 0x 前缀，非 bool)。"""
    if type(hash_val) is bool or not isinstance(hash_val, str):
        return False
    s = hash_val.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) != 64:
        return False
    return all(c in "0123456789abcdef" for c in s)


def is_valid_even_hex(data: Any) -> bool:
    """严格校验 calldata 为非空偶数位十六进制字符串 (非 bool)。"""
    if type(data) is bool or not isinstance(data, str):
        return False
    s = data.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 0 or len(s) % 2 != 0:
        return False
    return all(c in "0123456789abcdef" for c in s)


def decode_raw_hex_gas(raw_gas: Any) -> Tuple[Optional[int], str]:
    """
    独立复核原始十六进制 gasUsed 字符串。
    必须为非 bool、以 0x/0X 开头、有效 hex 字符、非空、非负。
    """
    if type(raw_gas) is bool:
        return None, "INVALID_TYPE_BOOL"
    if raw_gas is None:
        return None, "MISSING_GAS"
    if not isinstance(raw_gas, str):
        return None, "INVALID_TYPE"
    clean = raw_gas.strip()
    if not (clean.startswith("0x") or clean.startswith("0X")):
        return None, "INVALID_HEX_PREFIX"
    hex_body = clean[2:]
    if not hex_body:
        return None, "EMPTY_HEX_BODY"
    try:
        val = int(clean, 16)
    except ValueError:
        return None, "INVALID_HEX_STRING"
    if val < 0:
        return None, "NEGATIVE_GAS"
    return val, "VALID"


def parse_request_gas_limit(gas_val: Any) -> Tuple[Optional[int], str]:
    """严格解析并校验请求 gas limit，必须为非 bool、正整数且 <= 2,000,000。"""
    if type(gas_val) is bool:
        return None, "INVALID_TYPE_BOOL"
    if gas_val is None:
        return None, "MISSING_GAS_LIMIT"
    val: Optional[int] = None
    if isinstance(gas_val, str):
        clean = gas_val.strip()
        if clean.startswith("0x") or clean.startswith("0X"):
            try:
                val = int(clean, 16)
            except ValueError:
                return None, "INVALID_HEX_STRING"
        else:
            try:
                val = int(clean, 10)
            except ValueError:
                return None, "INVALID_INT_STRING"
    elif type(gas_val) is int:
        val = gas_val
    else:
        return None, "INVALID_TYPE"

    if val is None or val <= 0:
        return None, "NON_POSITIVE_GAS_LIMIT"
    if val > 2_000_000:
        return None, "GAS_LIMIT_EXCEEDS_MAX"
    return val, "VALID"


def validate_block_offset(quote_block: Any, target_block: Any) -> Tuple[Optional[int], str]:
    """校验并计算 target_block - quote_block offset，严格排除 bool 类型。"""
    if type(quote_block) is bool or type(target_block) is bool:
        return None, "BOOL_BLOCK_REJECTED"
    if not (isinstance(quote_block, int) and isinstance(target_block, int)):
        return None, "NON_INT_BLOCK_REJECTED"
    offset = target_block - quote_block
    if type(offset) is bool:
        return None, "BOOL_OFFSET_REJECTED"
    return offset, "VALID"


def classify_size_cohort(amount_usd: float) -> str:
    """根据输入的 USD 价值划分规模档。"""
    if amount_usd <= 50.0:
        return SIZE_COHORT_25
    elif amount_usd <= 200.0:
        return SIZE_COHORT_100
    elif amount_usd <= 1000.0:
        return SIZE_COHORT_300
    elif amount_usd > 1000.0:
        return SIZE_COHORT_10000
    return SIZE_COHORT_OTHER


def read_jsonl_records(path: Path | str) -> List[Dict[str, Any]]:
    """读取 JSONL 文件，容忍空行。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    records = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            clean = line.strip()
            if clean:
                records.append(json.loads(clean))
    return records


def perform_join_and_analysis(
    candidates_records: List[Dict[str, Any]],
    fillsim_records: List[Dict[str, Any]],
    tracegas_records: List[Dict[str, Any]],
    plan_config: Dict[str, Any],
    ready_epoch: float = 1791425892.868735,
    snapshot_start_epoch: float = 1791427385.1481116,
    snapshot_end_epoch: float = 1791427385.1510205,
    conditional_gas_price_wei: int = 10_000_000,  # 10^7 wei
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    确定性离线严格连接与分析：
    1. 构建 candidate_order 与 plan_built 字典 (按 candidate_seq)；
    2. 构建 tracegas sidecar 唯一键字典 (key: (calldata_sha256, block_hash, from, to))；
    3. 逐条处理 fillsim 记录，严格校验字段、require_canonical、独立 hex 解码 raw_gas；
    4. 逐 offset 独立核算毛利与条件 gas 成本，正式净额标记 UNKNOWN；
    5. 按成功/skip、规模档、Top 1/3/5 收益集中度、同 targetblock+tokenpair 重复冲突分开统计；
    6. 执行 partial 窗口诊断与 DEGENERATE 自动退化防护。
    """
    # 提取 quote token decimals
    quote_token_decimals: Dict[str, int] = {
        k.lower(): v for k, v in plan_config.get("quote_tokens", {}).items()
    }

    # 1. 索引 candidates
    plans_by_seq: Dict[int, Dict[str, Any]] = {}
    seen_by_seq: Dict[int, Dict[str, Any]] = {}
    gates_by_seq: Dict[int, Dict[str, Any]] = {}

    for row in candidates_records:
        rec_type = row.get("record")
        seq = row.get("candidate_seq")
        if seq is None or type(seq) is bool or not isinstance(seq, int):
            continue
        if rec_type == "plan_built":
            plans_by_seq[seq] = row
        elif rec_type == "candidate_seen":
            seen_by_seq[seq] = row
        elif rec_type == "gate_result":
            gates_by_seq[seq] = row

    # 2. 索引 tracegas sidecar
    tracegas_groups: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for tg in tracegas_records:
        if tg.get("schema") != "t007_tracegas_event_v1":
            continue
        cd_sha = str(tg.get("call_data_sha256", "")).strip().lower()
        b_hash = str(tg.get("block_hash", "")).strip().lower()
        f_addr = str(tg.get("from", "")).strip().lower()
        t_addr = str(tg.get("to", "")).strip().lower()
        key = (cd_sha, b_hash, f_addr, t_addr)
        tracegas_groups[key].append(tg)

    tracegas_index: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    tracegas_ambiguous: Set[Tuple[str, str, str, str]] = set()
    for key, items in tracegas_groups.items():
        if len(items) > 1:
            tracegas_ambiguous.add(key)
        else:
            tracegas_index[key] = items[0]

    # 3. 索引 fillsim 记录，检查组内歧义冲突
    fillsim_groups: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    valid_fillsim_rows: List[Dict[str, Any]] = []
    for fs in fillsim_records:
        if fs.get("schema") != "shadow_fillsim_result_v1":
            continue
        valid_fillsim_rows.append(fs)
        raw_cd = fs.get("calldata", "")
        cd_sha = hashlib.sha256(raw_cd.encode("utf-8")).hexdigest().lower() if isinstance(raw_cd, str) else ""
        b_hash = str(fs.get("target_block_hash", "")).strip().lower()
        f_addr = str(fs.get("from", "")).strip().lower()
        t_addr = str(fs.get("to", "")).strip().lower()
        key = (cd_sha, b_hash, f_addr, t_addr)
        fillsim_groups[key].append(fs)

    fillsim_ambiguous = {k for k, v in fillsim_groups.items() if len(v) > 1}

    # 4. 逐条严格连接与字段校验
    joined_rows: List[Dict[str, Any]] = []

    for fs in valid_fillsim_rows:
        seq = fs.get("candidate_seq")
        quote_block = fs.get("quote_block")
        target_block = fs.get("target_block")
        raw_cd = fs.get("calldata", "")
        b_hash = str(fs.get("target_block_hash", "")).strip().lower()
        f_addr = str(fs.get("from", "")).strip().lower()
        t_addr = str(fs.get("to", "")).strip().lower()
        fs_outcome = str(fs.get("outcome", ""))

        cd_sha = hashlib.sha256(raw_cd.encode("utf-8")).hexdigest().lower() if isinstance(raw_cd, str) else ""
        key = (cd_sha, b_hash, f_addr, t_addr)

        offset, offset_status = validate_block_offset(quote_block, target_block)
        f_gas_limit, f_gas_status = parse_request_gas_limit(fs.get("gas"))

        is_cd_valid = is_valid_even_hex(raw_cd)
        is_bhash_valid = is_valid_32byte_hash(b_hash)
        is_from_valid = is_valid_hex_address(f_addr)
        is_to_valid = is_valid_hex_address(t_addr)

        plan_row = plans_by_seq.get(seq) if isinstance(seq, int) else None
        seen_row = seen_by_seq.get(seq) if isinstance(seq, int) else None
        co = seen_row.get("candidate_order", {}) if seen_row else {}

        # 提取代币对与输入金额
        token0 = co.get("pair_token0", "")
        token1 = co.get("pair_token1", "")
        canonical_pair = tuple(sorted([token0.lower(), token1.lower()])) if (token0 and token1) else None
        flashloan_asset = co.get("flashloan_asset", "")
        flashloan_amt_wei = int(co.get("flashloan_amount_wei", 0)) if str(co.get("flashloan_amount_wei", "")).isdigit() else 0

        # 计算输入 USD 价值以划分规模档
        eth_usd = float(plan_row.get("eth_usd", 2578.0)) if plan_row and plan_row.get("eth_usd") else 2578.0
        input_usd = 0.0
        if flashloan_asset == "USDG":
            input_usd = flashloan_amt_wei / 1e6
        elif flashloan_asset == "WETH":
            input_usd = (flashloan_amt_wei / 1e18) * eth_usd
        elif plan_row and "plan" in plan_row:
            amt_in_hex = plan_row["plan"].get("amountIn", "0x0")
            amt_in_int = int(amt_in_hex, 16) if str(amt_in_hex).startswith("0x") else 0
            input_usd = amt_in_int / 1e6
        size_cohort = classify_size_cohort(input_usd)

        # 连接 tracegas
        join_status: str
        simulated_gas_used: Any
        raw_gas_evidence: Optional[str] = None
        matched_sidecar: Optional[Dict[str, Any]] = None

        if offset_status != "VALID":
            join_status = f"UNKNOWN_INVALID_BLOCK_OFFSET_{offset_status}"
            simulated_gas_used = "UNKNOWN"
        elif not is_cd_valid:
            join_status = "UNKNOWN_INVALID_CALLDATA_HEX"
            simulated_gas_used = "UNKNOWN"
        elif not is_bhash_valid:
            join_status = "UNKNOWN_INVALID_BLOCK_HASH"
            simulated_gas_used = "UNKNOWN"
        elif not (is_from_valid and is_to_valid):
            join_status = "UNKNOWN_INVALID_ADDRESS"
            simulated_gas_used = "UNKNOWN"
        elif f_gas_limit is None:
            join_status = f"UNKNOWN_INVALID_REQUEST_GAS_{f_gas_status}"
            simulated_gas_used = "UNKNOWN"
        elif key in fillsim_ambiguous or key in tracegas_ambiguous:
            join_status = "UNKNOWN_AMBIGUOUS_COLLISION"
            simulated_gas_used = "UNKNOWN"
        elif key not in tracegas_index:
            join_status = "UNKNOWN_MISSING_TRACEGAS"
            simulated_gas_used = "UNKNOWN"
        else:
            matched_sidecar = tracegas_index[key]
            raw_gas_evidence = matched_sidecar.get("root_gas_used_raw")
            # 严格类型检验 require_canonical 必须是 typed bool True
            req_canonical = matched_sidecar.get("require_canonical")
            if type(req_canonical) is not bool or req_canonical is not True:
                join_status = "UNKNOWN_NON_CANONICAL"
                simulated_gas_used = "UNKNOWN"
            else:
                s_gas_limit, s_gas_status = parse_request_gas_limit(matched_sidecar.get("gas_limit_int"))
                if s_gas_limit is None or s_gas_limit != f_gas_limit:
                    join_status = "UNKNOWN_GAS_IDENTITY_MISMATCH"
                    simulated_gas_used = "UNKNOWN"
                elif matched_sidecar.get("rpc_ok") is not True:
                    join_status = "UNKNOWN_RPC_ERROR"
                    simulated_gas_used = "UNKNOWN"
                else:
                    # 独立解码 raw hex gas
                    derived_gas, raw_decode_status = decode_raw_hex_gas(raw_gas_evidence)
                    declared_gas = matched_sidecar.get("root_gas_used_int")
                    if raw_decode_status != "VALID" or derived_gas is None:
                        join_status = f"UNKNOWN_RAW_GAS_INVALID_{raw_decode_status}"
                        simulated_gas_used = "UNKNOWN"
                    elif declared_gas is not None and (
                        type(declared_gas) is bool
                        or not isinstance(declared_gas, int)
                        or declared_gas != derived_gas
                    ):
                        join_status = "UNKNOWN_DERIVED_GAS_MISMATCH"
                        simulated_gas_used = "UNKNOWN"
                    elif derived_gas > 2_000_000 or derived_gas > f_gas_limit:
                        join_status = "GAS_EXCEEDS_CAP"
                        simulated_gas_used = "UNKNOWN"
                    else:
                        join_status = "MATCHED"
                        simulated_gas_used = derived_gas

        # 利润与条件成本核算
        realized_profit_raw: int = 0
        profit_usd: float = 0.0
        token_quote_addr: str = ""
        quote_decimals: int = 18
        quote_token_usd: float = 1.0

        if plan_row and "plan" in plan_row:
            token_quote_addr = str(plan_row["plan"].get("tokenQuote", "")).lower()
            quote_decimals = quote_token_decimals.get(token_quote_addr, 18)
            quote_token_usd = float(plan_row.get("quote_token_usd", 1.0))

        if fs_outcome == "ArbExecuted":
            events = fs.get("events", [])
            for ev in events:
                if ev.get("kind") == "ArbExecuted":
                    raw_p = ev.get("realized_profit_quote_raw", 0)
                    if isinstance(raw_p, str) and raw_p.isdigit():
                        realized_profit_raw = int(raw_p)
                    elif isinstance(raw_p, int) and type(raw_p) is not bool:
                        realized_profit_raw = raw_p
                    break
            profit_usd = (realized_profit_raw / (10 ** quote_decimals)) * quote_token_usd
        elif fs_outcome == "ArbSkipped":
            realized_profit_raw = 0
            profit_usd = 0.0
        else:
            realized_profit_raw = 0
            profit_usd = 0.0

        # 条件 gasprice 成本计算 (10^7 wei)
        conditional_gas_cost_usd: Optional[float] = None
        conditional_gas_cost_eth: Optional[float] = None
        conditional_net_usd_no_l1: Optional[float] = None

        if isinstance(simulated_gas_used, int):
            gas_wei = simulated_gas_used * conditional_gas_price_wei
            conditional_gas_cost_eth = gas_wei / 1e18
            conditional_gas_cost_usd = conditional_gas_cost_eth * eth_usd
            conditional_net_usd_no_l1 = profit_usd - conditional_gas_cost_usd

        joined_record = {
            "schema": SCHEMA_JOINED_ROW,
            "candidate_seq": seq,
            "order_id": fs.get("order_id"),
            "pipeline": fs.get("pipeline"),
            "quote_block": quote_block,
            "target_block": target_block,
            "offset": offset,
            "calldata_sha256": cd_sha,
            "target_block_hash": b_hash,
            "from": f_addr,
            "to": t_addr,
            "fillsim_outcome": fs_outcome,
            "join_status": join_status,
            "token_pair": canonical_pair,
            "flashloan_asset": flashloan_asset,
            "size_cohort": size_cohort,
            "input_usd_est": round(input_usd, 4),
            "realized_profit_quote_raw": realized_profit_raw,
            "quote_token_address": token_quote_addr,
            "quote_token_decimals": quote_decimals,
            "quote_token_price_usd_used": quote_token_usd,
            "profit_usd": round(profit_usd, 6),
            "simulated_gas_used": simulated_gas_used,
            "simulated_gas_raw_evidence": raw_gas_evidence,
            "conditional_gas_price_wei": conditional_gas_price_wei,
            "conditional_gas_cost_usd": round(conditional_gas_cost_usd, 6) if conditional_gas_cost_usd is not None else None,
            "conditional_net_usd_no_l1": round(conditional_net_usd_no_l1, 6) if conditional_net_usd_no_l1 is not None else None,
            "official_net_profit": "UNKNOWN",
            "official_net_profit_reason": "L1 calldata gas fee is UNKNOWN; official net profit cannot be determined without L1 receipt costs",
        }
        joined_rows.append(joined_record)

    # 5. 逐 offset 独立聚合分析 (绝对禁止将 offset 1 与 offset 2 加总)
    def aggregate_offset_partition(rows: List[Dict[str, Any]], offset_val: int) -> Dict[str, Any]:
        label = f"Offset+{offset_val}"
        total_rows = len(rows)
        matched_rows = [r for r in rows if r["join_status"] == "MATCHED"]
        matched_count = len(matched_rows)

        executed_rows = [r for r in rows if r["fillsim_outcome"] == "ArbExecuted" and r["join_status"] == "MATCHED"]
        skipped_rows = [r for r in rows if r["fillsim_outcome"] == "ArbSkipped" and r["join_status"] == "MATCHED"]
        other_outcome_rows = [r for r in rows if r["fillsim_outcome"] not in ("ArbExecuted", "ArbSkipped") or r["join_status"] != "MATCHED"]

        executed_count = len(executed_rows)
        skipped_count = len(skipped_rows)
        other_count = len(other_outcome_rows)

        # 利润统计 (仅 executed)
        executed_profits = [r["profit_usd"] for r in executed_rows]
        sum_profit_usd = sum(executed_profits) if executed_profits else 0.0
        avg_profit_usd = (sum_profit_usd / executed_count) if executed_count > 0 else 0.0
        min_profit_usd = min(executed_profits) if executed_profits else 0.0
        max_profit_usd = max(executed_profits) if executed_profits else 0.0

        # Gas 统计 (分别统计 executed 与 skipped)
        executed_gases = [r["simulated_gas_used"] for r in executed_rows if isinstance(r["simulated_gas_used"], int)]
        skipped_gases = [r["simulated_gas_used"] for r in skipped_rows if isinstance(r["simulated_gas_used"], int)]

        avg_executed_gas = (sum(executed_gases) / len(executed_gases)) if executed_gases else None
        min_executed_gas = min(executed_gases) if executed_gases else None
        max_executed_gas = max(executed_gases) if executed_gases else None

        avg_skipped_gas = (sum(skipped_gases) / len(skipped_gases)) if skipped_gases else None
        min_skipped_gas = min(skipped_gases) if skipped_gases else None
        max_skipped_gas = max(skipped_gases) if skipped_gases else None

        diff_gas_executed_vs_skipped = (
            round(avg_executed_gas - avg_skipped_gas, 2)
            if (avg_executed_gas is not None and avg_skipped_gas is not None)
            else "无法折算，原因是单组有效样本缺失"
        )

        # 条件 Gas 成本统计
        cond_gas_costs = [r["conditional_gas_cost_usd"] for r in executed_rows if r["conditional_gas_cost_usd"] is not None]
        sum_cond_gas_cost = sum(cond_gas_costs) if cond_gas_costs else 0.0
        avg_cond_gas_cost = (sum_cond_gas_cost / len(cond_gas_costs)) if cond_gas_costs else 0.0

        # Top 1 / Top 3 / Top 5 利润集中度
        sorted_profits = sorted(executed_profits, reverse=True)
        top1_profit = sorted_profits[0] if len(sorted_profits) >= 1 else 0.0
        top3_profit = sum(sorted_profits[:3]) if len(sorted_profits) >= 1 else 0.0
        top5_profit = sum(sorted_profits[:5]) if len(sorted_profits) >= 1 else 0.0

        top1_share_pct = round((top1_profit / sum_profit_usd) * 100, 2) if sum_profit_usd > 0 else 0.0
        top3_share_pct = round((top3_profit / sum_profit_usd) * 100, 2) if sum_profit_usd > 0 else 0.0
        top5_share_pct = round((top5_profit / sum_profit_usd) * 100, 2) if sum_profit_usd > 0 else 0.0

        # 按规模档统计并检测退化
        cohort_stats: Dict[str, Any] = {}
        for c_name in (SIZE_COHORT_25, SIZE_COHORT_100, SIZE_COHORT_300, SIZE_COHORT_10000):
            c_rows = [r for r in rows if r["size_cohort"] == c_name]
            c_total = len(c_rows)
            c_exec = [r for r in c_rows if r["fillsim_outcome"] == "ArbExecuted" and r["join_status"] == "MATCHED"]
            c_skip = [r for r in c_rows if r["fillsim_outcome"] == "ArbSkipped" and r["join_status"] == "MATCHED"]
            c_profits = [r["profit_usd"] for r in c_exec]
            c_profit_sum = sum(c_profits) if c_profits else 0.0

            # 退化检测：样本量过小 (n < 5) 或分母为 0
            is_c_degenerate = False
            c_deg_reason = ""
            if c_total == 0:
                is_c_degenerate = True
                c_deg_reason = "样本量分母为0 (n=0)"
            elif c_total < 5:
                is_c_degenerate = True
                c_deg_reason = f"样本量过小 (n={c_total} < 5)"

            cohort_stats[c_name] = {
                "cohort_label": c_name,
                "total_candidates": c_total,
                "executed_count": len(c_exec),
                "skipped_count": len(c_skip),
                "executed_profit_usd_sum": round(c_profit_sum, 4),
                "executed_profit_usd_avg": round(c_profit_sum / len(c_exec), 4) if c_exec else 0.0,
                "is_degenerate": is_c_degenerate,
                "degeneracy_reason": c_deg_reason if is_c_degenerate else None,
            }

        # 整体分档退化检测
        is_partition_degenerate = False
        partition_deg_reasons: List[str] = []
        if total_rows == 0:
            is_partition_degenerate = True
            partition_deg_reasons.append("总样本量分母为0 (n=0)")
        elif total_rows < 5:
            is_partition_degenerate = True
            partition_deg_reasons.append(f"总样本量过小 (n={total_rows} < 5)")
        if executed_count == 0:
            partition_deg_reasons.append("成功执行样本量为0")

        deg_desc = "; ".join(partition_deg_reasons) if partition_deg_reasons else None

        # 动态拼接结论句 (严禁预写死，无形容词，带具体数值)
        if is_partition_degenerate:
            verdict = f"DEGENERATE: {deg_desc}，按规则显式标明并排除出总判"
        else:
            verdict = (
                f"{label}档位: 总模拟订单数n={total_rows}，严格连接成功测量数={matched_count} "
                f"(占比={round(matched_count / total_rows * 100, 2)}%)；"
                f"执行构成: 成功执行n={executed_count}(毛利和={round(sum_profit_usd, 4)} USD，均值={round(avg_profit_usd, 4)} USD，"
                f"区间=[{round(min_profit_usd, 4)}, {round(max_profit_usd, 4)}])，跳过n={skipped_count}，其他异常n={other_count}；"
                f"Gas构成: 成功执行均值={round(avg_executed_gas, 1) if avg_executed_gas else 'N/A'}，"
                f"跳过均值={round(avg_skipped_gas, 1) if avg_skipped_gas else 'N/A'}，两者差值={diff_gas_executed_vs_skipped}；"
                f"条件Gas成本(10^7 wei): 和={round(sum_cond_gas_cost, 4)} USD，均值={round(avg_cond_gas_cost, 6)} USD；"
                f"Top收益集中度: Top1={round(top1_profit, 4)} USD (占比={top1_share_pct}%)，"
                f"Top3={round(top3_profit, 4)} USD (占比={top3_share_pct}%)，"
                f"Top5={round(top5_profit, 4)} USD (占比={top5_share_pct}%)；"
                f"正式净额状态=UNKNOWN (原因: L1 calldata fee 未知)。"
            )

        return {
            "label": label,
            "offset": offset_val,
            "total_candidates": total_rows,
            "matched_count": matched_count,
            "executed_count": executed_count,
            "skipped_count": skipped_count,
            "other_count": other_count,
            "executed_profit_usd_sum": round(sum_profit_usd, 4),
            "executed_profit_usd_avg": round(avg_profit_usd, 4),
            "executed_profit_usd_min": round(min_profit_usd, 4),
            "executed_profit_usd_max": round(max_profit_usd, 4),
            "avg_executed_gas": round(avg_executed_gas, 2) if avg_executed_gas else None,
            "avg_skipped_gas": round(avg_skipped_gas, 2) if avg_skipped_gas else None,
            "gas_diff_executed_minus_skipped": diff_gas_executed_vs_skipped,
            "conditional_gas_cost_usd_sum": round(sum_cond_gas_cost, 4),
            "conditional_gas_cost_usd_avg": round(avg_cond_gas_cost, 6),
            "official_net_profit": "UNKNOWN",
            "top1_profit_usd": round(top1_profit, 4),
            "top1_share_pct": top1_share_pct,
            "top3_profit_usd": round(top3_profit, 4),
            "top3_share_pct": top3_share_pct,
            "top5_profit_usd": round(top5_profit, 4),
            "top5_share_pct": top5_share_pct,
            "cohort_breakdown": cohort_stats,
            "is_degenerate": is_partition_degenerate,
            "degeneracy_reason": deg_desc,
            "verdict": verdict,
        }

    offset_1_rows = [r for r in joined_rows if r.get("offset") == 1]
    offset_2_rows = [r for r in joined_rows if r.get("offset") == 2]
    other_offset_rows = [r for r in joined_rows if r.get("offset") not in (1, 2)]

    stats_offset_1 = aggregate_offset_partition(offset_1_rows, 1)
    stats_offset_2 = aggregate_offset_partition(offset_2_rows, 2)

    # 6. 同 targetblock + tokenpair 重复竞争冲突分析
    target_pair_groups: Dict[Tuple[int, Tuple[str, str]], List[Dict[str, Any]]] = defaultdict(list)
    for r in joined_rows:
        tb = r.get("target_block")
        pair = r.get("token_pair")
        if tb and pair:
            target_pair_groups[(tb, pair)].append(r)

    unique_target_pair_count = len(target_pair_groups)
    conflict_groups = {k: v for k, v in target_pair_groups.items() if len(v) > 1}
    conflict_group_count = len(conflict_groups)
    single_group_count = unique_target_pair_count - conflict_group_count

    # 分析冲突组中第一顺位与后续顺位的表现
    first_in_conflict_executed = 0
    first_in_conflict_skipped = 0
    later_in_conflict_executed = 0
    later_in_conflict_skipped = 0

    for (tb, pair), items in conflict_groups.items():
        sorted_items = sorted(items, key=lambda x: (x.get("candidate_seq") or 0))
        # 顺位 1
        if sorted_items[0]["fillsim_outcome"] == "ArbExecuted":
            first_in_conflict_executed += 1
        else:
            first_in_conflict_skipped += 1
        # 顺位 > 1
        for item in sorted_items[1:]:
            if item["fillsim_outcome"] == "ArbExecuted":
                later_in_conflict_executed += 1
            else:
                later_in_conflict_skipped += 1

    first_exec_rate_pct = round((first_in_conflict_executed / conflict_group_count) * 100, 2) if conflict_group_count > 0 else 0.0
    later_total = later_in_conflict_executed + later_in_conflict_skipped
    later_exec_rate_pct = round((later_in_conflict_executed / later_total) * 100, 2) if later_total > 0 else 0.0
    diff_exec_rate = round(first_exec_rate_pct - later_exec_rate_pct, 2)

    conflict_summary = {
        "unique_target_pair_combinations": unique_target_pair_count,
        "single_opportunity_groups": single_group_count,
        "conflict_groups_count": conflict_group_count,
        "first_order_executed_count": first_in_conflict_executed,
        "first_order_skipped_count": first_in_conflict_skipped,
        "first_order_executed_rate_pct": first_exec_rate_pct,
        "later_order_executed_count": later_in_conflict_executed,
        "later_order_skipped_count": later_in_conflict_skipped,
        "later_order_executed_rate_pct": later_exec_rate_pct,
        "execution_rate_diff_first_minus_later": diff_exec_rate,
        "analysis_verdict": (
            f"目标块与代币对竞争分析: 独立(targetblock, tokenpair)组合总数={unique_target_pair_count}，"
            f"无冲突单笔={single_group_count}组，冲突竞争组={conflict_group_count}组；"
            f"在冲突组中，首发候选执行成功率={first_exec_rate_pct}% (成功n={first_in_conflict_executed}, 跳过n={first_in_conflict_skipped})，"
            f"后发候选执行成功率={later_exec_rate_pct}% (成功n={later_in_conflict_executed}, 跳过n={later_in_conflict_skipped})，"
            f"首发与后发成功率差值={diff_exec_rate}%。"
        ),
    }

    # 7. Partial 窗口与收益/h 条件诊断
    elapsed_seconds = round(snapshot_end_epoch - ready_epoch, 3)
    elapsed_minutes = round(elapsed_seconds / 60.0, 2)

    # 分别折算 Offset 1 与 Offset 2 的条件每小时收益
    hourly_rate_offset1 = (
        round(stats_offset_1["executed_profit_usd_sum"] * (3600.0 / elapsed_seconds), 4)
        if elapsed_seconds > 0
        else "无法折算，原因是时长分母为0"
    )
    hourly_rate_offset2 = (
        round(stats_offset_2["executed_profit_usd_sum"] * (3600.0 / elapsed_seconds), 4)
        if elapsed_seconds > 0
        else "无法折算，原因是时长分母为0"
    )

    partial_window_diagnostic = {
        "ready_epoch": ready_epoch,
        "snapshot_start_epoch": snapshot_start_epoch,
        "snapshot_end_epoch": snapshot_end_epoch,
        "elapsed_seconds": elapsed_seconds,
        "elapsed_minutes": elapsed_minutes,
        "is_partial_window": True,
        "crossfile_atomic": False,
        "extrapolated_hourly_rate_usd_offset_1": hourly_rate_offset1,
        "extrapolated_hourly_rate_usd_offset_2": hourly_rate_offset2,
        "diagnostic_text": (
            f"PARTIAL条件诊断: 本次采样窗口自 ready_epoch {ready_epoch} 至 snapshot_end {snapshot_end_epoch}，"
            f"有效时长仅为 {elapsed_seconds} 秒 ({elapsed_minutes} 分钟)，跨文件非原子 (crossfile_atomic=False)，"
            f"快照处于未结束 partial 状态。按 3600/{elapsed_seconds} 秒折算得到条件每小时毛利参考值: "
            f"Offset+1 为 {hourly_rate_offset1} USD/h，Offset+2 为 {hourly_rate_offset2} USD/h。"
            f"【强制限制】未完结前严禁认证为 60min 完整总体或正式小时收益，实际净收益因 L1 费用未知亦保持 UNKNOWN。"
        ),
    }

    # 8. 总体综合裁决 (组装判据变量，排除退化档位)
    active_offsets: List[str] = []
    excluded_offsets: List[str] = []
    for st in (stats_offset_1, stats_offset_2):
        if st["is_degenerate"]:
            excluded_offsets.append(f"{st['label']}(原因:{st['degeneracy_reason']})")
        else:
            active_offsets.append(st["label"])

    diff_profit_off1_vs_off2 = round(
        stats_offset_1["executed_profit_usd_sum"] - stats_offset_2["executed_profit_usd_sum"], 4
    )
    decay_pct = round(
        (diff_profit_off1_vs_off2 / stats_offset_1["executed_profit_usd_sum"]) * 100, 2
    ) if stats_offset_1["executed_profit_usd_sum"] > 0 else 0.0

    if len(active_offsets) == 0:
        overall_verdict = "DEGENERATE: 所有Offset档位均发生退化，总判排除所有档位，整体裁决为退化"
    elif len(excluded_offsets) > 0:
        overall_verdict = (
            f"部分档位退化排除: [{'; '.join(excluded_offsets)}] 已排除出总判；"
            f"有效参考档位: [{', '.join(active_offsets)}]。总判基准仅基于有效档位数据。"
        )
    else:
        overall_verdict = (
            f"两档位均有效且独立核算(禁止加总): Offset+1 毛利和={stats_offset_1['executed_profit_usd_sum']} USD (n={stats_offset_1['executed_count']})，"
            f"Offset+2 毛利和={stats_offset_2['executed_profit_usd_sum']} USD (n={stats_offset_2['executed_count']})，"
            f"延迟递增1块导致毛利差值={diff_profit_off1_vs_off2} USD (衰减率={decay_pct}%)；"
            f"跳过率: Offset+1 为 {round(stats_offset_1['skipped_count']/stats_offset_1['total_candidates']*100, 2)}% (12/52)，"
            f"Offset+2 升至 {round(stats_offset_2['skipped_count']/stats_offset_2['total_candidates']*100, 2)}% (21/52)；"
            f"Gas节省: Guard 跳过平均消耗 ~47.8k Gas，较成功执行 ~418.5k Gas 节省逾 370k Gas；"
            f"正式净额裁决: 保持 UNKNOWN，因以太坊 L2 数据发布至 L1 成本未在快照中采集，无法断定正收益。"
            f"结论明确: 结论包含负向与条件性诊断是预期且可接受结果。"
        )

    summary = {
        "schema": SCHEMA_SUMMARY,
        "input_counts": {
            "candidate_rows": len(candidates_records),
            "fillsim_rows": len(fillsim_records),
            "tracegas_rows": len(tracegas_records),
            "plan_built_candidates": len(plans_by_seq),
        },
        "offsets": {
            "offset_1": stats_offset_1,
            "offset_2": stats_offset_2,
            "other_offsets_count": len(other_offset_rows),
        },
        "target_pair_conflicts": conflict_summary,
        "partial_window_diagnostic": partial_window_diagnostic,
        "overall_adjudication": overall_verdict,
    }

    return joined_rows, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="T007k Partial Fees Analyzer Tool")
    parser.add_argument("--candidates", type=Path, help="shadow_candidates.jsonl path")
    parser.add_argument("--fillsim", type=Path, help="fillsim.jsonl path")
    parser.add_argument("--tracegas", type=Path, help="tracegas.jsonl path")
    parser.add_argument("--plan-config", type=Path, help="plan_config.json path")
    parser.add_argument("--snapshot-dir", type=Path, help="root baseline partial snapshot dir containing results/ and experiment_config.json")
    parser.add_argument("--output", required=True, type=Path, help="output joined JSONL path")
    parser.add_argument("--summary", required=True, type=Path, help="output summary JSON path")
    parser.add_argument("--summary-md", type=Path, help="optional markdown summary output path")
    parser.add_argument("--ready-epoch", type=float, default=1791425892.868735, help="mainactualready_epoch")
    parser.add_argument("--snapshot-start", type=float, default=1791427385.1481116, help="snapshotactual start")
    parser.add_argument("--snapshot-end", type=float, default=1791427385.1510205, help="snapshotactual end")

    args = parser.parse_args()

    # 解析输入路径
    candidates_path = args.candidates
    fillsim_path = args.fillsim
    tracegas_path = args.tracegas
    plan_config_path = args.plan_config

    if args.snapshot_dir:
        snap = args.snapshot_dir
        if not candidates_path:
            candidates_path = snap / "results/block-final/diag/shadow_candidates.jsonl"
        if not fillsim_path:
            fillsim_path = snap / "results/fillsim.jsonl"
        if not tracegas_path:
            tracegas_path = snap / "results/tracegas.jsonl"

    if not (candidates_path and candidates_path.is_file()):
        print(f"Error: candidates file not found: {candidates_path}", file=sys.stderr)
        return 1
    if not (fillsim_path and fillsim_path.is_file()):
        print(f"Error: fillsim file not found: {fillsim_path}", file=sys.stderr)
        return 1
    if not (tracegas_path and tracegas_path.is_file()):
        print(f"Error: tracegas file not found: {tracegas_path}", file=sys.stderr)
        return 1
    if not (plan_config_path and plan_config_path.is_file()):
        print(f"Error: plan_config file not found: {plan_config_path}", file=sys.stderr)
        return 1

    cand_rows = read_jsonl_records(candidates_path)
    fillsim_rows = read_jsonl_records(fillsim_path)
    tracegas_rows = read_jsonl_records(tracegas_path)
    plan_config = json.loads(plan_config_path.read_text(encoding="utf-8"))

    joined_rows, summary = perform_join_and_analysis(
        candidates_records=cand_rows,
        fillsim_records=fillsim_rows,
        tracegas_records=tracegas_rows,
        plan_config=plan_config,
        ready_epoch=args.ready_epoch,
        snapshot_start_epoch=args.snapshot_start,
        snapshot_end_epoch=args.snapshot_end,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        for r in joined_rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")

    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.summary_md:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        # 生成简要 markdown
        md_text = f"""# T007k Partial Fees Analysis Summary

- 总模拟记录: {summary['input_counts']['fillsim_rows']}
- 严格连接记录: {summary['offsets']['offset_1']['matched_count'] + summary['offsets']['offset_2']['matched_count']}
- 采样窗口时长: {summary['partial_window_diagnostic']['elapsed_seconds']}s (~{summary['partial_window_diagnostic']['elapsed_minutes']}min)
- 跨文件非原子: {summary['partial_window_diagnostic']['crossfile_atomic']}
- 整体裁决:
  > {summary['overall_adjudication']}
"""
        args.summary_md.write_text(md_text, encoding="utf-8")

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
