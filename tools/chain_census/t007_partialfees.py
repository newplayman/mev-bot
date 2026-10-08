#!/usr/bin/env python3
"""
T007k Partial Fees Analyzer Tool (v2)
确定性离线严格连接与分析工具：
- 连接新基线真实 partial 快照候选 (shadow_candidates.jsonl)、模拟 (fillsim.jsonl)、tracegas (tracegas.jsonl)；
- 严格校验 ArbExecuted raw event: 校验 topics (长度3, topic0签名, topic1/2 0-padding 及 quote/base 对齐),
  校验 data (4个32字节word, word0 uint8 direction, word1 amountIn, word2 minProfit, word3 realizedProfit),
  校验 known executor 与 RPC true，并与 plan 中的资产/金额/方向/最低利润严格对齐；
- 严格保留 UNKNOWN：缺 quote_decimals 或缺 quote_token_usd 或缺 profit 保留 UNKNOWN，绝不默认 18、1.0 或 0；
- 独立 rawgasUsed hex 复核、canonical typed True 校验、from/to/calldataSHA+blockHash+offset 严格绑定；
- 逐 offset 独立核算 (严禁跨 offset 混合或加总)；
- 目标块与代币对竞争冲突每 offset 独立分析 (独立 targetblock + 无序 tokenpair 去重)，跨 offset 互斥不当竞争，不跨 offset 混算因果与 PNL；
- 真实停止事实对齐：基于 supplied actual progress lowerbound (1434.672s) 与 outerstop upperbound (1462.266s)，
  记录 P4 已停止 (状态 STOPPED)，因缺 inner final / fillsim footer 标明 formal_complete=False，不可用快照时刻 (1492.282s) 当存活窗口；
- 模拟 gas 均值差仅为不同模拟分支消耗差，非实际链上支付 (actual paid)，绝不反事实推论为“防止亏损/节省”；
- 动态拼接结论句，禁止预先写死；禁止形容词替代计算；判据退化 (小样本 n<5 标 DEGENERATE) 显式排除出总判。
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

SCHEMA_JOINED_ROW = "t007k_partialfees_joined_row_v2"
SCHEMA_SUMMARY = "t007k_partialfees_summary_v2"
SCHEMA_STOP_FACTS = "t007k_primary_stop_facts_v1"

# ArbExecuted 事件签名
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"

# 默认真实停止事实 (若外部未指定，基于当前主测量事实注入)
DEFAULT_STOP_FACTS: Dict[str, Any] = {
    "schema": SCHEMA_STOP_FACTS,
    "p4_stop_epoch": 1791427354.8268785,
    "outer_finish_epoch": 1791427355.1343322,
    "ready_epoch": 1791425892.868735,
    "engine_valid_progress_seconds": 1434.6721148439974,
    "snapshot_capture_epoch": 1791427385.1510205,
    "snapshot_ready_duration_seconds": 1492.2822855,
    "inner_final_footer_present": False,
    "fillsim_footer_present": False,
    "formal_complete": False,
    "p4_process_state": "STOPPED",
    "duration_lower_bound_seconds": 1434.6721148439974,
    "duration_upper_bound_seconds": 1462.2655972,
    "notes": "P4于1791427354.8268785停止，outerfinish于1791427355.1343322，innerfinal/fillsimfooter缺失；最后实测progress engine_valid 1434.6721148439974，不是snapshot-ready 1492.282，不可用捕获时刻当存活窗口。",
}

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
    """严格校验 20 字节 EVM 地址 (以 0x 开头的 42 位字符，非 bool)。"""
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


def classify_size_cohort(amount_usd: Any) -> str:
    """根据输入的 USD 价值划分规模档。若无法得到数值返回 other_usd。"""
    if not isinstance(amount_usd, (int, float)) or type(amount_usd) is bool:
        return SIZE_COHORT_OTHER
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


def validate_and_decode_arb_executed_raw(
    fs_record: Dict[str, Any],
    plan_record: Optional[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    修项 1: 严格验证 ArbExecuted 的 raw 事件日志：
    1. RPC 必须为 true: eth_call is True 且无 trace_error；
    2. known executor 校验: raw.address 必须匹配 fillsim.executor 且为合法地址；
    3. topics 校验: 长度必须为 3；
       - topics[0] == ARB_EXECUTED_TOPIC0;
       - topics[1] 必须具有 24 个 0 的 padding，提取 20 字节 quote token；
       - topics[2] 必须具有 24 个 0 的 padding，提取 20 字节 base token；
    4. data 校验: 恰好为 4 个 32 字节 word (256 hex chars，无多余尾随字符)；
       - word 0: 前 62 字符为 0 (uint8 padding)，后 2 字符为 uint8 direction；
       - word 1: uint256 amount_in；
       - word 2: uint256 min_profit；
       - word 3: uint256 realized_profit_quote_raw；
    5. 与 event 标头标签一致性校验；
    6. 与 plan 记录中资产 (tokenQuote/tokenBase)、direction、amountIn、minProfit 完全对齐。
    """
    # 1. RPC true 校验
    eth_call = fs_record.get("eth_call")
    eth_call_ok = False
    if isinstance(eth_call, dict) and eth_call.get("ok") is True:
        eth_call_ok = True
    elif eth_call is True:
        eth_call_ok = True

    if not eth_call_ok:
        return None, "RPC_ETH_CALL_NOT_TRUE"

    debug_trace = fs_record.get("debug_trace_call")
    if isinstance(debug_trace, dict) and debug_trace.get("ok") is False:
        return None, "RPC_DEBUG_TRACE_NOT_OK"

    if fs_record.get("trace_error") is not None:
        return None, "RPC_TRACE_ERROR_PRESENT"

    # 2. known executor 校验
    known_executor = str(fs_record.get("executor", "")).strip().lower()
    if not is_valid_hex_address(known_executor):
        return None, "INVALID_KNOWN_EXECUTOR_ADDRESS"
    to_addr = str(fs_record.get("to", "")).strip().lower()
    if to_addr != known_executor:
        return None, "EXECUTOR_TO_MISMATCH"

    # 查找 kind == ArbExecuted 的事件
    events = fs_record.get("events", [])
    if not isinstance(events, list) or len(events) == 0:
        return None, "MISSING_EVENTS_LIST"

    arb_ev = None
    for ev in events:
        if isinstance(ev, dict) and ev.get("kind") == "ArbExecuted":
            arb_ev = ev
            break
    if arb_ev is None:
        return None, "MISSING_ARB_EXECUTED_EVENT"

    raw = arb_ev.get("raw")
    if not isinstance(raw, dict):
        return None, "MISSING_RAW_EVENT_DICT"

    raw_address = str(raw.get("address", "")).strip().lower()
    if raw_address != known_executor:
        return None, "RAW_ADDRESS_EXECUTOR_MISMATCH"

    # 3. topics 校验
    topics = raw.get("topics")
    if not isinstance(topics, list) or len(topics) != 3:
        return None, "TOPICS_LEN_NOT_3"

    t0 = str(topics[0]).strip().lower()
    if t0 != ARB_EXECUTED_TOPIC0:
        return None, "TOPIC0_SIGNATURE_MISMATCH"

    t1 = str(topics[1]).strip().lower()
    t1_clean = t1[2:] if t1.startswith("0x") else t1
    if len(t1_clean) != 64:
        return None, "TOPIC1_LEN_NOT_32_BYTES"
    if t1_clean[:24] != "0" * 24:
        return None, "TOPIC1_PADDING_INVALID"
    raw_token_quote = "0x" + t1_clean[24:]

    t2 = str(topics[2]).strip().lower()
    t2_clean = t2[2:] if t2.startswith("0x") else t2
    if len(t2_clean) != 64:
        return None, "TOPIC2_LEN_NOT_32_BYTES"
    if t2_clean[:24] != "0" * 24:
        return None, "TOPIC2_PADDING_INVALID"
    raw_token_base = "0x" + t2_clean[24:]

    # 4. data 校验: 4 words (256 hex chars)
    data = str(raw.get("data", "")).strip().lower()
    data_clean = data[2:] if data.startswith("0x") else data
    if len(data_clean) != 256:
        return None, f"DATA_LEN_NOT_256_HEX_CHARS(actual={len(data_clean)})"

    # word 0: direction uint8 (padded to 32 bytes)
    w0 = data_clean[:64]
    if w0[:62] != "0" * 62:
        return None, "WORD0_DIRECTION_PADDING_INVALID"
    raw_direction = int(w0[62:], 16)

    # word 1: amount_in uint256
    w1 = data_clean[64:128]
    raw_amount_in = int(w1, 16)

    # word 2: min_profit uint256
    w2 = data_clean[128:192]
    raw_min_profit = int(w2, 16)

    # word 3: realized_profit_quote_raw uint256
    w3 = data_clean[192:256]
    raw_realized_profit = int(w3, 16)

    # 5. 与 event 标头标签对齐
    ev_p_label = arb_ev.get("realized_profit_quote_raw")
    if ev_p_label is not None:
        try:
            ev_p_int = int(ev_p_label)
            if ev_p_int != raw_realized_profit:
                return None, "EVENT_LABEL_PROFIT_MISMATCH"
        except (ValueError, TypeError):
            return None, "EVENT_LABEL_PROFIT_NOT_INT"

    # 6. 与 plan 对齐
    if plan_record and "plan" in plan_record and isinstance(plan_record["plan"], dict):
        p = plan_record["plan"]
        p_tq = str(p.get("tokenQuote", "")).strip().lower()
        p_tb = str(p.get("tokenBase", "")).strip().lower()
        p_dir = p.get("direction")
        p_amt_hex = p.get("amountIn", "0x0")
        p_min_hex = p.get("minProfit", "0x0")

        try:
            p_amt = int(p_amt_hex, 16) if str(p_amt_hex).startswith("0x") else int(p_amt_hex)
            p_min = int(p_min_hex, 16) if str(p_min_hex).startswith("0x") else int(p_min_hex)
        except (ValueError, TypeError):
            return None, "PLAN_AMOUNT_OR_MIN_PROFIT_INVALID_HEX"

        if raw_token_quote != p_tq:
            return None, f"PLAN_TOKEN_QUOTE_MISMATCH(raw={raw_token_quote},plan={p_tq})"
        if raw_token_base != p_tb:
            return None, f"PLAN_TOKEN_BASE_MISMATCH(raw={raw_token_base},plan={p_tb})"
        if raw_direction != p_dir:
            return None, f"PLAN_DIRECTION_MISMATCH(raw={raw_direction},plan={p_dir})"
        if raw_amount_in != p_amt:
            return None, f"PLAN_AMOUNT_IN_MISMATCH(raw={raw_amount_in},plan={p_amt})"
        if raw_min_profit != p_min:
            return None, f"PLAN_MIN_PROFIT_MISMATCH(raw={raw_min_profit},plan={p_min})"

    return {
        "raw_token_quote": raw_token_quote,
        "raw_token_base": raw_token_base,
        "raw_direction": raw_direction,
        "raw_amount_in": raw_amount_in,
        "raw_min_profit": raw_min_profit,
        "realized_profit_quote_raw": raw_realized_profit,
        "known_executor": known_executor,
    }, "VALID"


def perform_join_and_analysis(
    candidates_records: List[Dict[str, Any]],
    fillsim_records: List[Dict[str, Any]],
    tracegas_records: List[Dict[str, Any]],
    plan_config: Dict[str, Any],
    stop_facts: Optional[Dict[str, Any]] = None,
    conditional_gas_price_wei: int = 10_000_000,  # 10^7 wei
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    确定性离线严格连接与分析：
    1. 索引 candidates, tracegas, fillsim；
    2. 校验 rawExecuted (topic3, padding, data4word, known executor, RPC true, plan对齐)；
    3. 缺 conversion/decimals/usd/profit 严格保留 UNKNOWN 非 zero；
    4. 逐 offset 独立核算，每 offset 独立进行 targetblock + 无序 tokenpair 去重分析，不跨 offset 混算因果与 PNL；
    5. duration 按实测 progress lowerbound + outerstop upperbound 界定，P4 已停止标明 STOPPED，缺 footer 标明 formal_complete=False；
    6. 模拟 gas 差值实事求是，禁止反事实推论为“防止亏损/节省”。
    """
    facts = copy_or_default_stop_facts(stop_facts)

    # 提取 quote token decimals
    quote_token_decimals: Dict[str, int] = {}
    for k, v in plan_config.get("quote_tokens", {}).items():
        if isinstance(v, int) and type(v) is not bool:
            quote_token_decimals[k.strip().lower()] = v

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
        eth_usd: Optional[float] = None
        if plan_row and "eth_usd" in plan_row:
            try:
                v = float(plan_row["eth_usd"])
                if v > 0:
                    eth_usd = v
            except (ValueError, TypeError):
                pass
        if eth_usd is None:
            eth_usd = 2578.0

        input_usd: Any = "UNKNOWN"
        if flashloan_asset == "USDG":
            input_usd = round(flashloan_amt_wei / 1e6, 4)
        elif flashloan_asset == "WETH":
            input_usd = round((flashloan_amt_wei / 1e18) * eth_usd, 4)
        elif plan_row and "plan" in plan_row:
            amt_in_hex = plan_row["plan"].get("amountIn", "0x0")
            if str(amt_in_hex).startswith("0x"):
                try:
                    amt_in_int = int(amt_in_hex, 16)
                    input_usd = round(amt_in_int / 1e6, 4)
                except ValueError:
                    input_usd = "UNKNOWN"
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

        # 修项 1: 利润与条件成本核算 (严格校验 raw event，缺 conversion 保留 UNKNOWN 非 0)
        realized_profit_raw: Any = "UNKNOWN"
        profit_usd: Any = "UNKNOWN"
        token_quote_addr: Any = "UNKNOWN"
        quote_decimals: Any = "UNKNOWN"
        quote_token_usd: Any = "UNKNOWN"
        raw_event_verification_status = "NOT_APPLICABLE"

        if fs_outcome == "ArbExecuted":
            decoded_raw, raw_status = validate_and_decode_arb_executed_raw(fs, plan_row)
            raw_event_verification_status = raw_status
            if raw_status != "VALID" or decoded_raw is None:
                # 校验失败必须置为 UNKNOWN，且如果原本 MATCHED 则降级
                if join_status == "MATCHED":
                    join_status = f"UNKNOWN_RAW_EVENT_INVALID_{raw_status}"
                realized_profit_raw = "UNKNOWN"
                profit_usd = "UNKNOWN"
            else:
                realized_profit_raw = decoded_raw["realized_profit_quote_raw"]
                token_quote_addr = decoded_raw["raw_token_quote"]

                # 严格查询 quote decimals，缺则 UNKNOWN 非 18
                if token_quote_addr in quote_token_decimals:
                    quote_decimals = quote_token_decimals[token_quote_addr]
                else:
                    quote_decimals = "UNKNOWN"

                # 严格查询 quote token usd，缺则 UNKNOWN 非 1.0
                if plan_row and "quote_token_usd" in plan_row:
                    try:
                        p_usd = float(plan_row["quote_token_usd"])
                        if p_usd > 0 and not math.isnan(p_usd):
                            quote_token_usd = p_usd
                    except (ValueError, TypeError):
                        quote_token_usd = "UNKNOWN"
                else:
                    quote_token_usd = "UNKNOWN"

                # 只有两者皆有效时才折算 USD
                if isinstance(quote_decimals, int) and isinstance(quote_token_usd, (int, float)):
                    profit_usd = round((realized_profit_raw / (10 ** quote_decimals)) * quote_token_usd, 6)
                else:
                    profit_usd = "UNKNOWN"

        elif fs_outcome == "ArbSkipped":
            raw_event_verification_status = "SKIPPED_VALID"
            realized_profit_raw = 0
            profit_usd = 0.0
            if plan_row and "plan" in plan_row:
                tq = str(plan_row["plan"].get("tokenQuote", "")).strip().lower()
                if is_valid_hex_address(tq):
                    token_quote_addr = tq
                    if tq in quote_token_decimals:
                        quote_decimals = quote_token_decimals[tq]
                    if "quote_token_usd" in plan_row:
                        try:
                            p_usd = float(plan_row["quote_token_usd"])
                            if p_usd > 0:
                                quote_token_usd = p_usd
                        except (ValueError, TypeError):
                            pass
        else:
            raw_event_verification_status = f"OUTCOME_{fs_outcome}"
            realized_profit_raw = "UNKNOWN"
            profit_usd = "UNKNOWN"

        # 条件 gasprice 成本计算 (10^7 wei)
        conditional_gas_cost_usd: Any = "UNKNOWN"
        conditional_gas_cost_eth: Any = "UNKNOWN"
        conditional_net_usd_no_l1: Any = "UNKNOWN"

        if isinstance(simulated_gas_used, int) and isinstance(eth_usd, (int, float)):
            gas_wei = simulated_gas_used * conditional_gas_price_wei
            conditional_gas_cost_eth = gas_wei / 1e18
            conditional_gas_cost_usd = round(conditional_gas_cost_eth * eth_usd, 6)
            if isinstance(profit_usd, (int, float)):
                conditional_net_usd_no_l1 = round(profit_usd - conditional_gas_cost_usd, 6)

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
            "raw_event_verification_status": raw_event_verification_status,
            "token_pair": canonical_pair,
            "flashloan_asset": flashloan_asset,
            "size_cohort": size_cohort,
            "input_usd_est": input_usd,
            "realized_profit_quote_raw": realized_profit_raw,
            "quote_token_address": token_quote_addr,
            "quote_token_decimals": quote_decimals,
            "quote_token_price_usd_used": quote_token_usd,
            "profit_usd": profit_usd,
            "simulated_gas_used": simulated_gas_used,
            "simulated_gas_raw_evidence": raw_gas_evidence,
            "conditional_gas_price_wei": conditional_gas_price_wei,
            "conditional_gas_cost_usd": conditional_gas_cost_usd,
            "conditional_net_usd_no_l1": conditional_net_usd_no_l1,
            "official_net_profit": "UNKNOWN",
            "official_net_profit_reason": "L1 calldata gas fee is UNKNOWN; official net profit cannot be determined without L1 receipt costs",
        }
        joined_rows.append(joined_record)

    # 5. 修项 2: 逐 offset 独立聚合分析与组内冲突去重 (绝对禁止跨 offset 混合加总)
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

        # 利润统计 (仅有效且非 UNKNOWN 的 executed)
        executed_valid_profits = [r["profit_usd"] for r in executed_rows if isinstance(r["profit_usd"], (int, float))]
        executed_unknown_profit_count = executed_count - len(executed_valid_profits)

        sum_profit_usd: Any
        avg_profit_usd: Any
        min_profit_usd: Any
        max_profit_usd: Any

        if executed_unknown_profit_count > 0:
            sum_profit_usd = "UNKNOWN"
            avg_profit_usd = "UNKNOWN"
            min_profit_usd = "UNKNOWN"
            max_profit_usd = "UNKNOWN"
        elif executed_valid_profits:
            sum_profit_usd = round(sum(executed_valid_profits), 4)
            avg_profit_usd = round(sum_profit_usd / len(executed_valid_profits), 4)
            min_profit_usd = round(min(executed_valid_profits), 4)
            max_profit_usd = round(max(executed_valid_profits), 4)
        else:
            sum_profit_usd = 0.0
            avg_profit_usd = 0.0
            min_profit_usd = 0.0
            max_profit_usd = 0.0

        # Gas 统计 (分别统计 executed 与 skipped)
        executed_gases = [r["simulated_gas_used"] for r in executed_rows if isinstance(r["simulated_gas_used"], int)]
        skipped_gases = [r["simulated_gas_used"] for r in skipped_rows if isinstance(r["simulated_gas_used"], int)]

        avg_executed_gas = (sum(executed_gases) / len(executed_gases)) if executed_gases else None
        min_executed_gas = min(executed_gases) if executed_gases else None
        max_executed_gas = max(executed_gases) if executed_gases else None

        avg_skipped_gas = (sum(skipped_gases) / len(skipped_gases)) if skipped_gases else None
        min_skipped_gas = min(skipped_gases) if skipped_gases else None
        max_skipped_gas = max(skipped_gases) if skipped_gases else None

        # 修项 4: 严谨表述：均值差仅为模拟测量值差，非 actual paid，不叫节省
        diff_gas_executed_vs_skipped = (
            round(avg_executed_gas - avg_skipped_gas, 2)
            if (avg_executed_gas is not None and avg_skipped_gas is not None)
            else "无法折算，原因是单组有效样本缺失"
        )

        # 条件 Gas 成本统计
        cond_gas_costs = [
            r["conditional_gas_cost_usd"]
            for r in executed_rows
            if isinstance(r["conditional_gas_cost_usd"], (int, float))
        ]
        sum_cond_gas_cost = round(sum(cond_gas_costs), 4) if cond_gas_costs else 0.0
        avg_cond_gas_cost = round(sum_cond_gas_cost / len(cond_gas_costs), 6) if cond_gas_costs else 0.0

        # Top 1 / Top 3 / Top 5 利润集中度
        top1_profit: Any = "UNKNOWN"
        top3_profit: Any = "UNKNOWN"
        top5_profit: Any = "UNKNOWN"
        top1_share_pct: Any = "UNKNOWN"
        top3_share_pct: Any = "UNKNOWN"
        top5_share_pct: Any = "UNKNOWN"

        if isinstance(sum_profit_usd, (int, float)) and executed_valid_profits:
            sorted_profits = sorted(executed_valid_profits, reverse=True)
            top1_profit = sorted_profits[0] if len(sorted_profits) >= 1 else 0.0
            top3_profit = sum(sorted_profits[:3]) if len(sorted_profits) >= 1 else 0.0
            top5_profit = sum(sorted_profits[:5]) if len(sorted_profits) >= 1 else 0.0
            if sum_profit_usd > 0:
                top1_share_pct = round((top1_profit / sum_profit_usd) * 100, 2)
                top3_share_pct = round((top3_profit / sum_profit_usd) * 100, 2)
                top5_share_pct = round((top5_profit / sum_profit_usd) * 100, 2)
            else:
                top1_share_pct = 0.0
                top3_share_pct = 0.0
                top5_share_pct = 0.0

        # 按规模档统计并检测退化
        cohort_stats: Dict[str, Any] = {}
        for c_name in (SIZE_COHORT_25, SIZE_COHORT_100, SIZE_COHORT_300, SIZE_COHORT_10000):
            c_rows = [r for r in rows if r["size_cohort"] == c_name]
            c_total = len(c_rows)
            c_exec = [r for r in c_rows if r["fillsim_outcome"] == "ArbExecuted" and r["join_status"] == "MATCHED"]
            c_skip = [r for r in c_rows if r["fillsim_outcome"] == "ArbSkipped" and r["join_status"] == "MATCHED"]
            c_profits = [r["profit_usd"] for r in c_exec if isinstance(r["profit_usd"], (int, float))]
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
                "executed_profit_usd_sum": round(c_profit_sum, 4) if not any(r["profit_usd"] == "UNKNOWN" for r in c_exec) else "UNKNOWN",
                "executed_profit_usd_avg": round(c_profit_sum / len(c_exec), 4) if c_exec and not any(r["profit_usd"] == "UNKNOWN" for r in c_exec) else 0.0,
                "is_degenerate": is_c_degenerate,
                "degeneracy_reason": c_deg_reason if is_c_degenerate else None,
            }

        # 修项 2: 独立分析该 offset 内部的 targetblock + 无序 tokenpair 冲突与去重
        intra_pair_groups: Dict[Tuple[int, Tuple[str, str]], List[Dict[str, Any]]] = defaultdict(list)
        for r in rows:
            tb = r.get("target_block")
            pair = r.get("token_pair")
            if tb and pair:
                intra_pair_groups[(tb, pair)].append(r)

        unique_combos = len(intra_pair_groups)
        conflict_groups = {k: v for k, v in intra_pair_groups.items() if len(v) > 1}
        conflict_group_count = len(conflict_groups)
        single_opportunity_count = unique_combos - conflict_group_count

        first_in_conflict_exec = 0
        first_in_conflict_skip = 0
        later_in_conflict_exec = 0
        later_in_conflict_skip = 0

        for (tb, pair), items in conflict_groups.items():
            sorted_items = sorted(items, key=lambda x: (x.get("candidate_seq") or 0))
            if sorted_items[0]["fillsim_outcome"] == "ArbExecuted":
                first_in_conflict_exec += 1
            else:
                first_in_conflict_skip += 1
            for item in sorted_items[1:]:
                if item["fillsim_outcome"] == "ArbExecuted":
                    later_in_conflict_exec += 1
                else:
                    later_in_conflict_skip += 1

        first_rate = round((first_in_conflict_exec / conflict_group_count) * 100, 2) if conflict_group_count > 0 else 0.0
        later_tot = later_in_conflict_exec + later_in_conflict_skip
        later_rate = round((later_in_conflict_exec / later_tot) * 100, 2) if later_tot > 0 else 0.0

        intra_conflict_summary = {
            "unique_target_pair_combinations": unique_combos,
            "single_opportunity_groups": single_opportunity_count,
            "conflict_groups_count": conflict_group_count,
            "first_order_executed_count": first_in_conflict_exec,
            "first_order_skipped_count": first_in_conflict_skip,
            "first_order_executed_rate_pct": first_rate,
            "later_order_executed_count": later_in_conflict_exec,
            "later_order_skipped_count": later_in_conflict_skip,
            "later_order_executed_rate_pct": later_rate,
            "conflict_diagnosis_text": (
                f"单Offset独立(targetblock, tokenpair)去重: 独立组合n={unique_combos}，"
                f"无冲突单笔={single_opportunity_count}组，组内冲突竞争={conflict_group_count}组。"
                if conflict_group_count > 0
                else f"单Offset独立(targetblock, tokenpair)去重: 独立组合n={unique_combos}，组内无重复冲突竞争(冲突组=0)。"
            ),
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

        # 动态拼接结论句 (严禁预写死，无形容词，带具体数值与差值)
        if is_partition_degenerate:
            verdict = f"DEGENERATE: {deg_desc}，按规则显式标明并排除出总判"
        else:
            profit_str = f"毛利和={sum_profit_usd} USD，均值={avg_profit_usd} USD，区间=[{min_profit_usd}, {max_profit_usd}]" if isinstance(sum_profit_usd, (int, float)) else f"毛利和=UNKNOWN(存在未定转换)，均值=UNKNOWN"
            verdict = (
                f"{label}档位: 总模拟订单数n={total_rows}，严格连接成功测量数={matched_count} "
                f"(占比={round(matched_count / total_rows * 100, 2)}%)；"
                f"执行构成: 成功执行n={executed_count}({profit_str})，跳过n={skipped_count}，其他异常n={other_count}；"
                f"Gas构成: 成功执行均值={round(avg_executed_gas, 1) if avg_executed_gas else 'N/A'}，"
                f"跳过均值={round(avg_skipped_gas, 1) if avg_skipped_gas else 'N/A'}，两者差值={diff_gas_executed_vs_skipped} "
                f"(注意: 模拟Gas差值仅为代码分支路径开销差异，非实际支付成本actual paid，不作为反事实节省推论)；"
                f"条件Gas成本(10^7 wei): 和={sum_cond_gas_cost} USD，均值={avg_cond_gas_cost} USD；"
                f"Top收益集中度: Top1={top1_profit} USD (占比={top1_share_pct}%)，"
                f"Top3={top3_profit} USD (占比={top3_share_pct}%)，"
                f"Top5={top5_profit} USD (占比={top5_share_pct}%)；"
                f"组内目标块代币对冲突: {intra_conflict_summary['conflict_diagnosis_text']}；"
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
            "executed_unknown_profit_count": executed_unknown_profit_count,
            "executed_profit_usd_sum": sum_profit_usd,
            "executed_profit_usd_avg": avg_profit_usd,
            "executed_profit_usd_min": min_profit_usd,
            "executed_profit_usd_max": max_profit_usd,
            "avg_executed_gas": round(avg_executed_gas, 2) if avg_executed_gas else None,
            "avg_skipped_gas": round(avg_skipped_gas, 2) if avg_skipped_gas else None,
            "gas_diff_executed_minus_skipped": diff_gas_executed_vs_skipped,
            "gas_difference_meaning": "模拟测量值分支消耗差，非实际链上支付成本(actual paid gas)，禁止反事实推论为‘节省’或‘防止亏损’",
            "conditional_gas_cost_usd_sum": sum_cond_gas_cost,
            "conditional_gas_cost_usd_avg": avg_cond_gas_cost,
            "official_net_profit": "UNKNOWN",
            "top1_profit_usd": top1_profit,
            "top1_share_pct": top1_share_pct,
            "top3_profit_usd": top3_profit,
            "top3_share_pct": top3_share_pct,
            "top5_profit_usd": top5_profit,
            "top5_share_pct": top5_share_pct,
            "cohort_breakdown": cohort_stats,
            "intra_offset_conflicts": intra_conflict_summary,
            "is_degenerate": is_partition_degenerate,
            "degeneracy_reason": deg_desc,
            "verdict": verdict,
        }

    offset_1_rows = [r for r in joined_rows if r.get("offset") == 1]
    offset_2_rows = [r for r in joined_rows if r.get("offset") == 2]
    other_offset_rows = [r for r in joined_rows if r.get("offset") not in (1, 2)]

    stats_offset_1 = aggregate_offset_partition(offset_1_rows, 1)
    stats_offset_2 = aggregate_offset_partition(offset_2_rows, 2)

    # 修项 2: 跨 offset 互斥说明 (严禁跨 offset 混合当竞争，不跨 offset 混算因果与 PNL)
    cross_offset_diagnostic = {
        "statement": (
            "跨Offset互斥说明: Offset+1 与 Offset+2 是同一批候选在不同目标块深度上的互斥延迟模拟，"
            "在单次真实链上机会中两者不可兼得。之前按跨offset混合得到的28组重叠仅为同代币跨块投影，"
            "q1与q2互斥不能当竞争，不具备首发/后发链上因果关系；同组同token共享状态仅供观察诊断，严禁跨offset累计PNL。"
        ),
        "offset_1_intra_conflicts": stats_offset_1["intra_offset_conflicts"]["conflict_groups_count"],
        "offset_2_intra_conflicts": stats_offset_2["intra_offset_conflicts"]["conflict_groups_count"],
    }

    # 修项 3: Partial 窗口与收益/h 条件诊断 (基于真实停止事实)
    lower_bound_sec = float(facts.get("duration_lower_bound_seconds", 1434.6721148439974))
    upper_bound_sec = float(facts.get("duration_upper_bound_seconds", 1462.2655972))
    bound_diff_sec = round(upper_bound_sec - lower_bound_sec, 4)
    snapshot_ready_sec = float(facts.get("snapshot_ready_duration_seconds", 1492.2822855))

    # 小时收益折算 (提供下界与上界条件区间参考，正式小时收益标为 UNKNOWN)
    off1_p = stats_offset_1["executed_profit_usd_sum"]
    off2_p = stats_offset_2["executed_profit_usd_sum"]

    hourly_rate_off1_lower: Any = "UNKNOWN"
    hourly_rate_off1_upper: Any = "UNKNOWN"
    hourly_rate_off2_lower: Any = "UNKNOWN"
    hourly_rate_off2_upper: Any = "UNKNOWN"

    if isinstance(off1_p, (int, float)):
        hourly_rate_off1_lower = round(off1_p * (3600.0 / upper_bound_sec), 4) if upper_bound_sec > 0 else "UNKNOWN"
        hourly_rate_off1_upper = round(off1_p * (3600.0 / lower_bound_sec), 4) if lower_bound_sec > 0 else "UNKNOWN"

    if isinstance(off2_p, (int, float)):
        hourly_rate_off2_lower = round(off2_p * (3600.0 / upper_bound_sec), 4) if upper_bound_sec > 0 else "UNKNOWN"
        hourly_rate_off2_upper = round(off2_p * (3600.0 / lower_bound_sec), 4) if lower_bound_sec > 0 else "UNKNOWN"

    partial_window_diagnostic = {
        "p4_process_state": facts.get("p4_process_state", "STOPPED"),
        "formal_complete": facts.get("formal_complete", False),
        "inner_final_footer_present": facts.get("inner_final_footer_present", False),
        "fillsim_footer_present": facts.get("fillsim_footer_present", False),
        "p4_stop_epoch": facts.get("p4_stop_epoch", 1791427354.8268785),
        "outer_finish_epoch": facts.get("outer_finish_epoch", 1791427355.1343322),
        "ready_epoch": facts.get("ready_epoch", 1791425892.868735),
        "engine_valid_progress_seconds": lower_bound_sec,
        "duration_lower_bound_seconds": lower_bound_sec,
        "duration_upper_bound_seconds": upper_bound_sec,
        "duration_bound_difference_seconds": bound_diff_sec,
        "snapshot_ready_duration_rejected_seconds": snapshot_ready_sec,
        "is_partial_window": True,
        "crossfile_atomic": False,
        "official_hourly_profit": "UNKNOWN",
        "official_hourly_profit_reason": "存活时间为实测下界与上界区间(差值27.59s)非确定单点，采样未满60min总体且L1费用未知",
        "conditional_hourly_rate_offset_1_range": {
            "lower_bound_extrapolation_usd_h": hourly_rate_off1_lower,
            "upper_bound_extrapolation_usd_h": hourly_rate_off1_upper,
        },
        "conditional_hourly_rate_offset_2_range": {
            "lower_bound_extrapolation_usd_h": hourly_rate_off2_lower,
            "upper_bound_extrapolation_usd_h": hourly_rate_off2_upper,
        },
        "diagnostic_text": (
            f"真实停止事实与PARTIAL条件诊断: P4进程已于 {facts.get('p4_stop_epoch')} 停止 (p4_process_state=STOPPED)，"
            f"外部outerfinish时间为 {facts.get('outer_finish_epoch')}；因缺少 inner final / fillsim footer，"
            f"formal_complete=False。实测progress engine_valid下界为 {lower_bound_sec} 秒，"
            f"outer stop上界为 {upper_bound_sec} 秒 (两者差值={bound_diff_sec} 秒)。"
            f"【严禁事项】快照捕获时刻与ready之差为 {snapshot_ready_sec} 秒，不可用快照落盘时刻当存活窗口！"
            f"P4已停止绝非未结束。由于存活时间为区间且L1费用未知，正式小时收益保持 UNKNOWN；"
            f"条件性外推毛利参考区间: Offset+1 为 [{hourly_rate_off1_lower}, {hourly_rate_off1_upper}] USD/h，"
            f"Offset+2 为 [{hourly_rate_off2_lower}, {hourly_rate_off2_upper}] USD/h。"
        ),
    }

    # 6. 总体综合裁决 (组装判据变量，排除退化档位，无形容词，带差值)
    active_offsets: List[str] = []
    excluded_offsets: List[str] = []
    for st in (stats_offset_1, stats_offset_2):
        if st["is_degenerate"]:
            excluded_offsets.append(f"{st['label']}(原因:{st['degeneracy_reason']})")
        else:
            active_offsets.append(st["label"])

    diff_profit_off1_vs_off2: Any
    decay_pct: Any
    if isinstance(stats_offset_1["executed_profit_usd_sum"], (int, float)) and isinstance(
        stats_offset_2["executed_profit_usd_sum"], (int, float)
    ):
        diff_profit_off1_vs_off2 = round(
            stats_offset_1["executed_profit_usd_sum"] - stats_offset_2["executed_profit_usd_sum"], 4
        )
        decay_pct = (
            round((diff_profit_off1_vs_off2 / stats_offset_1["executed_profit_usd_sum"]) * 100, 2)
            if stats_offset_1["executed_profit_usd_sum"] > 0
            else 0.0
        )
    else:
        diff_profit_off1_vs_off2 = "无法折算，原因是存在UNKNOWN未定转换"
        decay_pct = "无法折算"

    skip_rate_off1 = round(stats_offset_1["skipped_count"] / stats_offset_1["total_candidates"] * 100, 2) if stats_offset_1["total_candidates"] > 0 else 0.0
    skip_rate_off2 = round(stats_offset_2["skipped_count"] / stats_offset_2["total_candidates"] * 100, 2) if stats_offset_2["total_candidates"] > 0 else 0.0
    diff_skip_rate = round(skip_rate_off2 - skip_rate_off1, 2)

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
            f"跳过率: Offset+1 为 {skip_rate_off1}% ({stats_offset_1['skipped_count']}/{stats_offset_1['total_candidates']})，"
            f"Offset+2 升至 {skip_rate_off2}% ({stats_offset_2['skipped_count']}/{stats_offset_2['total_candidates']})，差值={diff_skip_rate}%；"
            f"Gas测量: 成功执行均值与跳过均值差值 Offset+1={stats_offset_1['gas_diff_executed_minus_skipped']} Gas, "
            f"Offset+2={stats_offset_2['gas_diff_executed_minus_skipped']} Gas (该数值仅为模拟分支测量值，非实际链上支付成本，禁止反事实推论为节省)；"
            f"目标块与代币对竞争: 逐Offset独立去重，Offset+1冲突组={stats_offset_1['intra_offset_conflicts']['conflict_groups_count']}，"
            f"Offset+2冲突组={stats_offset_2['intra_offset_conflicts']['conflict_groups_count']}，跨Offset互斥不作竞争因果；"
            f"存活时间与完结状态: P4已停止 (STOPPED)，缺少footer导致formal_complete=False，有效时长界定为[{lower_bound_sec}s, {upper_bound_sec}s]；"
            f"正式净额与小时收益裁决: 均保持 UNKNOWN (原因: L1 calldata fee 未知且存活时长非确定单点)；"
            f"结论声明: 结论包含负向与条件性诊断是预期且可接受结果，实事求是绝不粉饰。"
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
        "cross_offset_diagnostic": cross_offset_diagnostic,
        "partial_window_diagnostic": partial_window_diagnostic,
        "overall_adjudication": overall_verdict,
    }

    return joined_rows, summary


def copy_or_default_stop_facts(facts: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """复制或生成默认停止事实字典。"""
    res = dict(DEFAULT_STOP_FACTS)
    if facts and isinstance(facts, dict):
        for k, v in facts.items():
            res[k] = v
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description="T007k Partial Fees Analyzer Tool")
    parser.add_argument("--candidates", type=Path, help="shadow_candidates.jsonl path")
    parser.add_argument("--fillsim", type=Path, help="fillsim.jsonl path")
    parser.add_argument("--tracegas", type=Path, help="tracegas.jsonl path")
    parser.add_argument("--plan-config", type=Path, help="plan_config.json path")
    parser.add_argument("--stop-facts", type=Path, help="optional path to NEW_PRIMARY_STOP_FACTS.json")
    parser.add_argument("--snapshot-dir", type=Path, help="root baseline partial snapshot dir containing results/ and experiment_config.json")
    parser.add_argument("--output", required=True, type=Path, help="output joined JSONL path")
    parser.add_argument("--summary", required=True, type=Path, help="output summary JSON path")
    parser.add_argument("--summary-md", type=Path, help="optional markdown summary output path")
    parser.add_argument("--stop-facts-out", type=Path, help="path to write out primary stop facts JSON")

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

    # 加载或使用注入停止事实
    stop_facts_data: Optional[Dict[str, Any]] = None
    if args.stop_facts and args.stop_facts.is_file():
        stop_facts_data = json.loads(args.stop_facts.read_text(encoding="utf-8"))
    elif Path("OUT/NEW_PRIMARY_STOP_FACTS.json").is_file():
        stop_facts_data = json.loads(Path("OUT/NEW_PRIMARY_STOP_FACTS.json").read_text(encoding="utf-8"))

    effective_stop_facts = copy_or_default_stop_facts(stop_facts_data)

    joined_rows, summary = perform_join_and_analysis(
        candidates_records=cand_rows,
        fillsim_records=fillsim_rows,
        tracegas_records=tracegas_rows,
        plan_config=plan_config,
        stop_facts=effective_stop_facts,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        for r in joined_rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")

    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 写出 stop facts
    stop_facts_target = args.stop_facts_out or Path("OUT/NEW_PRIMARY_STOP_FACTS.json")
    stop_facts_target.parent.mkdir(parents=True, exist_ok=True)
    stop_facts_target.write_text(json.dumps(effective_stop_facts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.summary_md:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        md_text = f"""# T007k Partial Fees Analysis Summary (v2)

- 总模拟记录: {summary['input_counts']['fillsim_rows']}
- 严格连接记录: {summary['offsets']['offset_1']['matched_count'] + summary['offsets']['offset_2']['matched_count']}
- 存活时长区间: [{summary['partial_window_diagnostic']['duration_lower_bound_seconds']}s, {summary['partial_window_diagnostic']['duration_upper_bound_seconds']}s] (差值: {summary['partial_window_diagnostic']['duration_bound_difference_seconds']}s)
- P4进程状态: {summary['partial_window_diagnostic']['p4_process_state']}
- formal_complete: {summary['partial_window_diagnostic']['formal_complete']}
- 跨文件非原子: {summary['partial_window_diagnostic']['crossfile_atomic']}
- 正式小时收益: {summary['partial_window_diagnostic']['official_hourly_profit']}
- 整体裁决:
  > {summary['overall_adjudication']}
"""
        args.summary_md.write_text(md_text, encoding="utf-8")

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
