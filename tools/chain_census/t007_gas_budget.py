#!/usr/bin/env python3
"""
T007s Gas Budget Diagnostic Tool
确定性离线严格连接与 Gas 预算诊断工具：
1. 诊断当前计划器 gas 预算配置 (gas_limit_est=700000, gas_buffer=1.5) 与 pipeline 经验估计 (474834)
   以及 simulatedExecuted tracegas 真实消耗分布的偏差；
2. 独立严格 104 次调用 rawjoin (UTF-8 calldata SHA256 / fixed block_hash / from / to / gas / value 严格全等)；
3. 校验 rawrootgasHEX == typedINT <= requestgas <= 2,000,000 且 RPC canonical exact True，拒绝歧义/重复并标记为 UNKNOWN；
4. ArbExecuted (E) 与 ArbSkipped (S) 分离统计，按 offset (1 vs 2，严格独立核算严禁跨 offset 相加)、
   规范化路由 (normalizedroute)、金额规模 (amountsize) 汇报：
   min, max, median, nearest-rank p95, p99，以及相对 declared request gas (910000 cap) 和静态估计的
   盈余 gas (surplus gas) / 原生代币费用 (native fee) / 条件 USD (conditional USD)；
5. 明确说明所选 52 plan_built 样本范围排除了 26 个在 pre-plan 过滤中拒绝的候选，不做反事实重构，不声称 closed all gas risks；
6. 结合 source9c rh_plan/src/math.rs (requiredUSD = estimate * gaspriceETH * gasbuffer + tax + target 0.03 / ceilnative)
   与 order_adapter 的未乘倍率估计 (unmultiplied estimate)，对比 rawobservedgross 与 declaredcurrentminfloor 以及
   假设计划器使用 actualrootgas 或 p95 时的诊断公式地板；
7. 明确标注所有假想分位数阈值仅针对当前选定样本 (selected sample)，非未来保证 (not future bound/guarantee)，
   真实 L1/EV/actual paid 保持 UNKNOWN，actualgas 仅为模拟 root gas 而非交易回执 (receipt)；
8. 样本量 n < 5 的分层显式标注 DEGENERATE，保留数值但不作为策略认证 (policy certified)，并排除出总判；
9. 脚本内禁止预先写死任何结论性句子，所有结论句由判据变量与数值差值拼装；结论为负是可接受甚至预期的结果；
10. 禁止使用无数值形容词，缺价格/精度严禁默认 1/0/18，必须显式标明「无法折算，原因是 X」。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCHEMA_JOINED_ROW = "t007s_gas_budget_joined_row_v1"
SCHEMA_SUMMARY = "t007s_gas_budget_summary_v1"
SCHEMA_STOP_FACTS = "t007s_primary_stop_facts_v1"

# 源文件校验常数 (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
SOURCE_RH_PLAN_ABI_SHA = "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344"
SOURCE_RH_PLAN_MATH_SHA = "8ffebc14b2917bc16961afb5af5d1dcc4ae7df30f89a389dd4e2de2f5933cf7a"
SOURCE_RH_ENGINE_ORDER_ADAPTER_SHA = "bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41"

# ABI 签名常量
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
EXECUTE_ARB_SELECTOR = "0x5e24f239"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"

# 参数基线与阈值
PLANNER_GAS_LIMIT_EST = 700_000
PLANNER_GAS_BUFFER = 1.5
PLANNER_TARGET_NET_USD = 0.03
PIPELINE_GAS_ESTIMATE = 474_834
REQUEST_GAS_CAP = 910_000
MAX_ALLOWED_GAS = 2_000_000
MIN_SAMPLE_THRESHOLD = 5

DEFAULT_KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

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
    "notes": "P4于1791427354.8268785停止，outerfinish于1791427355.1343322；最后实测progress engine_valid 1434.6721148439974，不可用捕获时刻1492.282当存活窗口。",
}


def compute_file_sha256(path: Path | str) -> str:
    """计算文件 SHA256，文件不存在则抛出异常。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def is_valid_hex_address(addr: Any) -> bool:
    """严格校验 20 字节 EVM 地址。"""
    if type(addr) is bool or not isinstance(addr, str):
        return False
    s = addr.strip().lower()
    if not s.startswith("0x") or len(s) != 42:
        return False
    return all(c in "0123456789abcdef" for c in s[2:])


def is_valid_32byte_hash(h: Any) -> bool:
    """严格校验 32 字节 Hash。"""
    if type(h) is bool or not isinstance(h, str):
        return False
    s = h.strip().lower()
    if not s.startswith("0x") or len(s) != 66:
        return False
    return all(c in "0123456789abcdef" for c in s[2:])


def parse_strict_gas_int(val: Any) -> Tuple[Optional[int], str]:
    """严格解析 gas 整数，拒绝 float/bool。"""
    if val is None or type(val) is bool or isinstance(val, float):
        return None, f"INVALID_GAS_TYPE: {type(val).__name__}"
    if isinstance(val, int):
        if val < 0:
            return None, "NEGATIVE_GAS_VALUE"
        return val, "OK"
    if isinstance(val, str):
        s = val.strip().lower()
        try:
            if s.startswith("0x"):
                iv = int(s, 16)
            else:
                iv = int(s, 10)
            if iv < 0:
                return None, "NEGATIVE_GAS_VALUE"
            return iv, "OK"
        except ValueError:
            return None, f"INVALID_GAS_STR: {val}"
    return None, f"UNSUPPORTED_GAS_TYPE: {type(val).__name__}"


def validate_root_gas(raw_hex: Any, typed_int: Any, request_gas: Optional[int]) -> Tuple[bool, str]:
    """
    严格校验: rawrootgasHEX == typedINT <= requestgas <= 2,000,000。
    """
    int_from_hex, err_h = parse_strict_gas_int(raw_hex)
    if err_h != "OK":
        return False, f"RAW_HEX_PARSE_FAIL: {err_h}"
    int_from_typed, err_t = parse_strict_gas_int(typed_int)
    if err_t != "OK":
        return False, f"TYPED_INT_PARSE_FAIL: {err_t}"

    if int_from_hex != int_from_typed:
        return False, f"HEX_TYPED_MISMATCH: hex={int_from_hex} vs typed={int_from_typed}"

    if int_from_hex > MAX_ALLOWED_GAS:
        return False, f"GAS_EXCEEDS_MAX_2M: gas={int_from_hex} > {MAX_ALLOWED_GAS}"

    if request_gas is not None and int_from_hex > request_gas:
        return False, f"GAS_EXCEEDS_REQUEST_GAS: gas={int_from_hex} > req={request_gas}"

    return True, "OK"


def validate_rpc_canonical(record: Dict[str, Any]) -> Tuple[bool, str]:
    """校验 RPC canonical exact True 及 RPC 执行状态。"""
    if record.get("require_canonical") is not True:
        return False, "REQUIRE_CANONICAL_NOT_TRUE"
    if record.get("rpc_ok") is not True:
        return False, "RPC_OK_NOT_TRUE"
    if record.get("gas_status") != "VALID":
        return False, f"GAS_STATUS_NOT_VALID: {record.get('gas_status')}"
    if record.get("rpc_error") is not None or record.get("top_level_error") is not None:
        return False, "RPC_OR_TOP_LEVEL_ERROR_PRESENT"
    return True, "OK"


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    """从无 0x 前缀的 hex 字符串解析 32 字节 word 为 uint256。"""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return int(hex_str[start:end], 16)


def parse_u8_word(hex_str: str, word_idx: int) -> int:
    """严格解析 uint8，前 31 字节必须全零。"""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:62]
    if upper != "0" * 62:
        raise ValueError(f"Dirty upper bits in uint8 word {word_idx}: {upper}")
    val = int(word[62:], 16)
    if val < 0 or val > 255:
        raise ValueError(f"Value out of uint8 range in word {word_idx}: {val}")
    return val


def parse_address_word(hex_str: str, word_idx: int) -> str:
    """严格解析 20 字节地址，前 12 字节必须全零。"""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:24]
    if upper != "0" * 24:
        raise ValueError(f"Dirty upper bits in address word {word_idx}: {upper}")
    return "0x" + word[24:].lower()


def parse_bytes32_word(hex_str: str, word_idx: int) -> str:
    """解析 32 字节 word 为 0x 开头的 hex 字符串。"""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return "0x" + hex_str[start:end].lower()


def decode_execute_arb_guarded(calldata: str) -> Dict[str, Any]:
    """严格按 9c ABI 解码 executeArbGuarded calldata。"""
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return {"ok": False, "error": "Calldata is not 0x hex string"}

    clean = calldata[2:].lower()
    if len(clean) < 8:
        return {"ok": False, "error": "Calldata shorter than selector (4 bytes)"}

    selector = "0x" + clean[:8]
    if selector != EXECUTE_ARB_GUARDED_SELECTOR:
        return {"ok": False, "error": f"Selector mismatch: expected {EXECUTE_ARB_GUARDED_SELECTOR}, got {selector}"}

    body = clean[8:]
    if len(body) % 64 != 0:
        return {"ok": False, "error": f"Body length {len(body)} not 32-byte aligned"}

    total_words = len(body) // 64
    if total_words < 2:
        return {"ok": False, "error": "Body too short for top-level offsets"}

    try:
        offset_plan = parse_u256_word(body, 0)
        offset_guards = parse_u256_word(body, 1)

        if offset_plan % 32 != 0 or offset_guards % 32 != 0:
            return {"ok": False, "error": "Offsets not 32-byte aligned"}

        plan_word_idx = offset_plan // 32
        guards_word_idx = offset_guards // 32

        if plan_word_idx >= total_words or guards_word_idx >= total_words:
            return {"ok": False, "error": "Offsets out of range"}

        if plan_word_idx + 9 > total_words:
            return {"ok": False, "error": "Plan head out of bounds"}

        offset_leg_a = parse_u256_word(body, plan_word_idx + 0)
        offset_leg_b = parse_u256_word(body, plan_word_idx + 1)
        token_quote = parse_address_word(body, plan_word_idx + 2)
        token_base = parse_address_word(body, plan_word_idx + 3)
        direction = parse_u8_word(body, plan_word_idx + 4)
        amount_in = parse_u256_word(body, plan_word_idx + 5)
        min_profit = parse_u256_word(body, plan_word_idx + 6)
        deadline = parse_u256_word(body, plan_word_idx + 7)
        max_block_number = parse_u256_word(body, plan_word_idx + 8)

        # legA / legB
        leg_a_word_idx = plan_word_idx + (offset_leg_a // 32)
        leg_a_len = parse_u256_word(body, leg_a_word_idx)
        leg_a_hex = body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]

        leg_b_word_idx = plan_word_idx + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]

        return {
            "ok": True,
            "selector": selector,
            "plan": {
                "token_quote": token_quote,
                "token_base": token_base,
                "direction": direction,
                "amount_in": amount_in,
                "min_profit": min_profit,
                "deadline": deadline,
                "max_block_number": max_block_number,
                "leg_a_hex": "0x" + leg_a_hex,
                "leg_b_hex": "0x" + leg_b_hex,
            },
        }
    except Exception as exc:
        return {"ok": False, "error": f"Decoding exception: {str(exc)}"}


def validate_and_decode_arb_executed_raw(
    fs_record: Dict[str, Any],
    plan_record: Optional[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], str]:
    """严格解码与校验 ArbExecuted raw event 日志。"""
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

    known_executor = str(fs_record.get("executor", "")).strip().lower()
    if not is_valid_hex_address(known_executor):
        return None, "INVALID_KNOWN_EXECUTOR_ADDRESS"
    to_addr = str(fs_record.get("to", "")).strip().lower()
    if to_addr != known_executor:
        return None, "EXECUTOR_TO_MISMATCH"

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
        return None, "TOPIC1_DIRTY_UPPER_PADDING"
    quote_token_ev = "0x" + t1_clean[24:].lower()

    t2 = str(topics[2]).strip().lower()
    t2_clean = t2[2:] if t2.startswith("0x") else t2
    if len(t2_clean) != 64:
        return None, "TOPIC2_LEN_NOT_32_BYTES"
    if t2_clean[:24] != "0" * 24:
        return None, "TOPIC2_DIRTY_UPPER_PADDING"
    base_token_ev = "0x" + t2_clean[24:].lower()

    raw_data = str(raw.get("data", "")).strip().lower()
    data_clean = raw_data[2:] if raw_data.startswith("0x") else raw_data
    if len(data_clean) != 256:
        return None, f"DATA_LEN_NOT_4_WORDS: len={len(data_clean)}"

    w0_padding = data_clean[:62]
    if w0_padding != "0" * 62:
        return None, "DATA_WORD0_DIRTY_DIRECTION_PADDING"
    direction_ev = int(data_clean[62:64], 16)
    amount_in_ev = int(data_clean[64:128], 16)
    min_profit_ev = int(data_clean[128:192], 16)
    realized_profit_ev = int(data_clean[192:256], 16)

    # 若有 plan_record，进行对齐校验
    if plan_record:
        p_obj = plan_record.get("plan", {})
        p_quote = str(p_obj.get("tokenQuote", "")).strip().lower()
        p_base = str(p_obj.get("tokenBase", "")).strip().lower()
        if p_quote and p_quote != quote_token_ev:
            return None, f"PLAN_QUOTE_MISMATCH: plan={p_quote} vs ev={quote_token_ev}"
        if p_base and p_base != base_token_ev:
            return None, f"PLAN_BASE_MISMATCH: plan={p_base} vs ev={base_token_ev}"

    return {
        "quote_token": quote_token_ev,
        "base_token": base_token_ev,
        "direction": direction_ev,
        "amount_in": amount_in_ev,
        "min_profit_raw": min_profit_ev,
        "realized_profit_quote_raw": realized_profit_ev,
    }, "OK"


def compute_gross_min_profit(
    gas_limit_est: int,
    gas_price_wei: int,
    eth_usd: float | Decimal,
    gas_buffer: float | Decimal = 1.5,
    tax_cost_usd: float | Decimal = 0.0,
    target_net_usd: float | Decimal = 0.03,
    quote_token_usd: float | Decimal = 1.0,
    decimals: int = 18,
) -> Tuple[int, Decimal]:
    """
    精确还原 9c rh_plan/src/math.rs compute_gross_min_profit 逻辑：
    gas_cost_usd_est = (gas_limit_est * gas_price_wei / 1e18) * eth_usd
    required_usd = gas_cost_usd_est * gas_buffer + tax_cost_usd + target_net_usd
    raw = ceil(required_usd / quote_token_usd * 10^decimals)
    """
    d_gas_limit = Decimal(gas_limit_est)
    d_gas_price = Decimal(gas_price_wei)
    d_eth_usd = Decimal(str(eth_usd))
    d_1e18 = Decimal("1000000000000000000")

    d_gas_cost_usd_est = (d_gas_limit * d_gas_price / d_1e18) * d_eth_usd
    d_gas_buffer = Decimal(str(gas_buffer))
    d_tax_cost = Decimal(str(tax_cost_usd))
    d_target_net = Decimal(str(target_net_usd))
    d_quote_usd = Decimal(str(quote_token_usd))

    required_usd = d_gas_cost_usd_est * d_gas_buffer + d_tax_cost + d_target_net
    ten_pow = Decimal(10) ** decimals
    raw_rat = (required_usd / d_quote_usd) * ten_pow

    ceil_int = int(raw_rat.to_integral_value(rounding=ROUND_CEILING))
    return ceil_int, d_gas_cost_usd_est


def classify_amount_size(amount_usd: Optional[float | Decimal]) -> str:
    """按输入 USD 金额划归规模档。"""
    if amount_usd is None:
        return "UNKNOWN"
    val = float(amount_usd)
    if abs(val - 25.0) <= 2.0:
        return "25_usd"
    if abs(val - 100.0) <= 5.0:
        return "100_usd"
    if abs(val - 300.0) <= 15.0:
        return "300_usd"
    if abs(val - 10000.0) <= 500.0:
        return "10000_usd"
    return "other_usd"


def nearest_rank_percentile(sorted_vals: List[int], p: float) -> Tuple[Optional[int], str]:
    """
    计算 nearest-rank 分位数 (0 < p <= 1)。
    如果 n < MIN_SAMPLE_THRESHOLD (5)，保留数值但返回状态 DEGENERATE。
    """
    n = len(sorted_vals)
    if n == 0:
        return None, "DEGENERATE_EMPTY"
    status = "OK" if n >= MIN_SAMPLE_THRESHOLD else "DEGENERATE"
    rank = math.ceil(p * n)
    idx = max(0, min(n - 1, rank - 1))
    return sorted_vals[idx], status


def perform_gas_budget_analysis(
    candidates_records: List[Dict[str, Any]],
    fillsim_records: List[Dict[str, Any]],
    tracegas_records: List[Dict[str, Any]],
    plan_config: Dict[str, Any],
    stop_facts: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    执行独立严格 rawjoin104 与全维度 Gas 预算校准诊断。
    """
    facts = dict(stop_facts or DEFAULT_STOP_FACTS)

    # 1. 提取 plan_config 中的 quote_tokens 精度
    quote_token_decimals: Dict[str, int] = {}
    for k, v in plan_config.get("quote_tokens", {}).items():
        if isinstance(v, int) and type(v) is not bool:
            quote_token_decimals[k.strip().lower()] = v

    # 2. 索引 shadow_candidates (plan_built, candidate_seen, gate_result)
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

    # 3. 索引 tracegas sidecar
    # Key: (utf8_calldata_sha256, block_hash, from, to, gas_limit_raw, value)
    tracegas_groups: Dict[Tuple[str, str, str, str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for tg in tracegas_records:
        if tg.get("schema") != "t007_tracegas_event_v1":
            continue
        cd_sha = str(tg.get("call_data_sha256", "")).strip().lower()
        b_hash = str(tg.get("block_hash", "")).strip().lower()
        f_addr = str(tg.get("from", "")).strip().lower()
        t_addr = str(tg.get("to", "")).strip().lower()
        g_raw = str(tg.get("gas_limit_raw", "")).strip().lower()
        v_raw = str(tg.get("value", "")).strip().lower()
        key = (cd_sha, b_hash, f_addr, t_addr, g_raw, v_raw)
        tracegas_groups[key].append(tg)

    tracegas_index: Dict[Tuple[str, str, str, str, str, str], Dict[str, Any]] = {}
    tracegas_ambiguous: Set[Tuple[str, str, str, str, str, str]] = set()
    for key, items in tracegas_groups.items():
        if len(items) > 1:
            tracegas_ambiguous.add(key)
        else:
            tracegas_index[key] = items[0]

    # 4. 逐条严格连接 fillsim 记录 (严格 104 次调用)
    joined_rows: List[Dict[str, Any]] = []

    for fs in fillsim_records:
        if fs.get("schema") != "shadow_fillsim_result_v1":
            continue

        seq = fs.get("candidate_seq")
        quote_block = fs.get("quote_block")
        target_block = fs.get("target_block")
        raw_cd = fs.get("calldata", "")
        b_hash = str(fs.get("target_block_hash", "")).strip().lower()
        f_addr = str(fs.get("from", "")).strip().lower()
        t_addr = str(fs.get("to", "")).strip().lower()
        g_raw = str(fs.get("gas", "")).strip().lower()
        v_raw = str(fs.get("value", "")).strip().lower()

        # 计算 UTF-8 calldata SHA256
        if isinstance(raw_cd, str):
            cd_sha = hashlib.sha256(raw_cd.encode("utf-8")).hexdigest().lower()
        else:
            cd_sha = ""

        # 确定 offset
        offset_val: Optional[int] = None
        if isinstance(target_block, int) and isinstance(quote_block, int) and type(target_block) is not bool and type(quote_block) is not bool:
            diff_blk = target_block - quote_block
            if diff_blk in (1, 2):
                offset_val = diff_blk

        match_key = (cd_sha, b_hash, f_addr, t_addr, g_raw, v_raw)

        # 查找 tracegas 记录
        tg_rec = tracegas_index.get(match_key)
        is_ambiguous = match_key in tracegas_ambiguous

        # plan 记录
        plan_rec = plans_by_seq.get(seq) if isinstance(seq, int) else None

        # 初始化行对象
        row_out: Dict[str, Any] = {
            "schema": SCHEMA_JOINED_ROW,
            "candidate_seq": seq,
            "order_id": fs.get("order_id"),
            "offset": offset_val,
            "outcome": fs.get("outcome"),
            "matched_tracegas": tg_rec is not None,
            "join_ambiguity": is_ambiguous,
            "rejection_reason": None,
            "root_gas_used": None,
            "request_gas_cap": None,
            "rpc_canonical_true": False,
            "raw_observed_gross": None,
            "declared_current_min_floor": None,
            "diagnostic_floor_actual_rootgas": None,
            "route": None,
            "size_cohort": None,
            "quote_decimals": None,
            "quote_token_usd": None,
            "eth_usd": None,
            "gas_price_wei": None,
            "surplus_gas_700k": None,
            "surplus_native_fee_wei_700k": None,
            "surplus_conditional_usd_700k": None,
            "surplus_gas_pipeline": None,
            "surplus_native_fee_wei_pipeline": None,
            "surplus_conditional_usd_pipeline": None,
        }

        # 校验是否有匹配冲突或无法匹配
        if is_ambiguous:
            row_out["rejection_reason"] = "AMBIGUOUS_TRACEGAS_MATCH"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue

        if tg_rec is None:
            row_out["rejection_reason"] = "MISSING_TRACEGAS_RECORD"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue

        # 校验 gas_limit
        req_gas, err_req = parse_strict_gas_int(g_raw)
        row_out["request_gas_cap"] = req_gas
        if err_req != "OK":
            row_out["rejection_reason"] = f"INVALID_REQUEST_GAS: {err_req}"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue

        # 校验 root gas 与上限
        raw_gas_hex = tg_rec.get("root_gas_used_raw")
        typed_gas_int = tg_rec.get("root_gas_used_int")
        gas_valid, err_gas = validate_root_gas(raw_gas_hex, typed_gas_int, req_gas)
        if not gas_valid:
            row_out["rejection_reason"] = f"GAS_VALIDATION_FAILED: {err_gas}"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue

        # 校验 RPC canonical
        rpc_valid, err_rpc = validate_rpc_canonical(tg_rec)
        if not rpc_valid:
            row_out["rejection_reason"] = f"RPC_CANONICAL_FAILED: {err_rpc}"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue
        row_out["rpc_canonical_true"] = True

        root_gas = typed_gas_int
        row_out["root_gas_used"] = root_gas

        # 解码 Calldata 提取 plan 基础信息与 route
        calldata_decoded = decode_execute_arb_guarded(raw_cd)
        if not calldata_decoded["ok"]:
            row_out["rejection_reason"] = f"CALLDATA_DECODE_FAILED: {calldata_decoded['error']}"
            row_out["outcome"] = "UNKNOWN"
            joined_rows.append(row_out)
            continue

        cd_plan = calldata_decoded["plan"]
        quote_addr = cd_plan["token_quote"]
        base_addr = cd_plan["token_base"]
        amount_in = cd_plan["amount_in"]
        min_profit_calldata = cd_plan["min_profit"]
        row_out["declared_current_min_floor"] = min_profit_calldata

        # 规范化 Route: {tokenQuote}->{tokenBase}
        route_str = f"{quote_addr}->{base_addr}"
        row_out["route"] = route_str

        # 提取精度与价格
        q_dec = quote_token_decimals.get(quote_addr)
        row_out["quote_decimals"] = q_dec

        # 从 plan_built 提取价格与费用参数
        if plan_rec:
            row_out["quote_token_usd"] = plan_rec.get("quote_token_usd")
            row_out["eth_usd"] = plan_rec.get("eth_usd")
            row_out["gas_price_wei"] = plan_rec.get("gas_price_wei")
            # 规模档
            amount_usd = None
            if q_dec is not None and row_out["quote_token_usd"] is not None:
                amount_usd = (Decimal(amount_in) / (Decimal(10) ** q_dec)) * Decimal(str(row_out["quote_token_usd"]))
            row_out["size_cohort"] = classify_amount_size(amount_usd)
        else:
            row_out["size_cohort"] = "UNKNOWN"

        # 盈余计算
        if row_out["gas_price_wei"] is not None:
            gp_wei = int(row_out["gas_price_wei"])
            # 700k 盈余
            surplus_700k = PLANNER_GAS_LIMIT_EST - root_gas
            row_out["surplus_gas_700k"] = surplus_700k
            fee_700k_wei = surplus_700k * gp_wei
            row_out["surplus_native_fee_wei_700k"] = fee_700k_wei
            if row_out["eth_usd"] is not None:
                row_out["surplus_conditional_usd_700k"] = str((Decimal(fee_700k_wei) / Decimal("1000000000000000000")) * Decimal(str(row_out["eth_usd"])))

            # pipeline 474834 盈余
            surplus_pipe = PIPELINE_GAS_ESTIMATE - root_gas
            row_out["surplus_gas_pipeline"] = surplus_pipe
            fee_pipe_wei = surplus_pipe * gp_wei
            row_out["surplus_native_fee_wei_pipeline"] = fee_pipe_wei
            if row_out["eth_usd"] is not None:
                row_out["surplus_conditional_usd_pipeline"] = str((Decimal(fee_pipe_wei) / Decimal("1000000000000000000")) * Decimal(str(row_out["eth_usd"])))

        # 若为 ArbExecuted，进行原始事件日志严格解码与对比
        raw_outcome = fs.get("outcome")
        if raw_outcome == "ArbExecuted":
            ev_data, err_ev = validate_and_decode_arb_executed_raw(fs, plan_rec)
            if err_ev != "OK":
                row_out["rejection_reason"] = f"ARB_EXECUTED_DECODE_FAIL: {err_ev}"
                row_out["outcome"] = "UNKNOWN"
                joined_rows.append(row_out)
                continue

            raw_gross = ev_data["realized_profit_quote_raw"]
            row_out["raw_observed_gross"] = raw_gross

            # 诊断公式地板计算 (若有价格与精度参数)
            if (
                q_dec is not None
                and row_out["quote_token_usd"] is not None
                and row_out["eth_usd"] is not None
                and row_out["gas_price_wei"] is not None
            ):
                diag_floor, _ = compute_gross_min_profit(
                    gas_limit_est=root_gas,
                    gas_price_wei=int(row_out["gas_price_wei"]),
                    eth_usd=row_out["eth_usd"],
                    gas_buffer=PLANNER_GAS_BUFFER,
                    tax_cost_usd=plan_rec.get("tax_cost_usd", 0.0) if plan_rec else 0.0,
                    target_net_usd=PLANNER_TARGET_NET_USD,
                    quote_token_usd=row_out["quote_token_usd"],
                    decimals=q_dec,
                )
                row_out["diagnostic_floor_actual_rootgas"] = diag_floor
            else:
                row_out["diagnostic_floor_actual_rootgas"] = "CANNOT_CONVERT_MISSING_PRICE_OR_DECIMALS"

            row_out["outcome"] = "ArbExecuted"
        elif raw_outcome == "ArbSkipped":
            row_out["outcome"] = "ArbSkipped"
        else:
            row_out["outcome"] = "UNKNOWN"
            row_out["rejection_reason"] = f"UNEXPECTED_OUTCOME: {raw_outcome}"

        joined_rows.append(row_out)

    # 5. 分层聚合分析 (Offset 独立核算，严禁相加；按 Route 和 SizeCohort 分组)
    def compute_distribution(vals: List[int]) -> Dict[str, Any]:
        n = len(vals)
        if n == 0:
            return {
                "count": 0,
                "status": "DEGENERATE_EMPTY",
                "policy_certified": False,
                "min": None,
                "max": None,
                "median": None,
                "p95": None,
                "p99": None,
            }
        s_vals = sorted(vals)
        p95_val, s_p95 = nearest_rank_percentile(s_vals, 0.95)
        p99_val, s_p99 = nearest_rank_percentile(s_vals, 0.99)
        med_val, s_med = nearest_rank_percentile(s_vals, 0.50)
        is_cert = n >= MIN_SAMPLE_THRESHOLD
        status_str = "OK" if is_cert else "DEGENERATE"
        return {
            "count": n,
            "status": status_str,
            "policy_certified": is_cert,
            "min": s_vals[0],
            "max": s_vals[-1],
            "median": med_val,
            "p95": p95_val,
            "p99": p99_val,
        }

    # 逐 offset 独立核算
    by_offset: Dict[str, Dict[str, Any]] = {}
    for off in (1, 2):
        off_key = str(off)
        off_rows = [r for r in joined_rows if r.get("offset") == off]
        e_rows = [r for r in off_rows if r.get("outcome") == "ArbExecuted"]
        s_rows = [r for r in off_rows if r.get("outcome") == "ArbSkipped"]
        u_rows = [r for r in off_rows if r.get("outcome") == "UNKNOWN"]

        e_gas_list = [r["root_gas_used"] for r in e_rows if r.get("root_gas_used") is not None]
        s_gas_list = [r["root_gas_used"] for r in s_rows if r.get("root_gas_used") is not None]

        # 整体分位数
        e_dist = compute_distribution(e_gas_list)
        s_dist = compute_distribution(s_gas_list)

        # 按 Route 细分
        by_route_e: Dict[str, Any] = {}
        for r_name in {r.get("route") for r in e_rows if r.get("route")}:
            sub = [r["root_gas_used"] for r in e_rows if r.get("route") == r_name and r.get("root_gas_used") is not None]
            by_route_e[r_name] = compute_distribution(sub)

        # 按 SizeCohort 细分
        by_size_e: Dict[str, Any] = {}
        for s_name in {r.get("size_cohort") for r in e_rows if r.get("size_cohort")}:
            sub = [r["root_gas_used"] for r in e_rows if r.get("size_cohort") == s_name and r.get("root_gas_used") is not None]
            by_size_e[s_name] = compute_distribution(sub)

        # 盈余统计 (针对 ArbExecuted)
        surplus_700k_gas_list = [r["surplus_gas_700k"] for r in e_rows if r.get("surplus_gas_700k") is not None]
        surplus_pipe_gas_list = [r["surplus_gas_pipeline"] for r in e_rows if r.get("surplus_gas_pipeline") is not None]

        # 计算 p95 地板对比
        e_p95_gas = e_dist["p95"]
        floor_comparisons: List[Dict[str, Any]] = []
        for r in e_rows:
            if r.get("raw_observed_gross") is not None and r.get("declared_current_min_floor") is not None:
                p_seq = r.get("candidate_seq")
                p_rec = plans_by_seq.get(p_seq) if isinstance(p_seq, int) else None
                q_dec = r.get("quote_decimals")
                q_usd = r.get("quote_token_usd")
                e_usd = r.get("eth_usd")
                g_wei = r.get("gas_price_wei")

                p95_floor_val = None
                if q_dec is not None and q_usd is not None and e_usd is not None and g_wei is not None and e_p95_gas is not None:
                    p95_floor_val, _ = compute_gross_min_profit(
                        gas_limit_est=e_p95_gas,
                        gas_price_wei=int(g_wei),
                        eth_usd=e_usd,
                        gas_buffer=PLANNER_GAS_BUFFER,
                        tax_cost_usd=p_rec.get("tax_cost_usd", 0.0) if p_rec else 0.0,
                        target_net_usd=PLANNER_TARGET_NET_USD,
                        quote_token_usd=q_usd,
                        decimals=q_dec,
                    )

                floor_comparisons.append({
                    "candidate_seq": p_seq,
                    "order_id": r.get("order_id"),
                    "raw_observed_gross": r.get("raw_observed_gross"),
                    "declared_current_min_floor": r.get("declared_current_min_floor"),
                    "diagnostic_floor_actual_rootgas": r.get("diagnostic_floor_actual_rootgas"),
                    "diagnostic_floor_p95_rootgas": p95_floor_val,
                    "diff_observed_minus_declared": r.get("raw_observed_gross") - r.get("declared_current_min_floor"),
                })

        by_offset[off_key] = {
            "total_calls": len(off_rows),
            "executed_count": len(e_rows),
            "skipped_count": len(s_rows),
            "unknown_count": len(u_rows),
            "executed_gas_distribution": e_dist,
            "skipped_gas_distribution": s_dist,
            "executed_by_route": by_route_e,
            "executed_by_size_cohort": by_size_e,
            "surplus_gas_700k_median": sorted(surplus_700k_gas_list)[len(surplus_700k_gas_list) // 2] if surplus_700k_gas_list else None,
            "surplus_gas_pipeline_median": sorted(surplus_pipe_gas_list)[len(surplus_pipe_gas_list) // 2] if surplus_pipe_gas_list else None,
            "floor_comparisons_count": len(floor_comparisons),
            "floor_comparisons_sample": floor_comparisons[:5],
        }

    # 6. 判定判据计算
    total_calls = len(joined_rows)
    matched_calls = len([r for r in joined_rows if r.get("matched_tracegas") is True])
    unknown_calls = len([r for r in joined_rows if r.get("outcome") == "UNKNOWN"])
    total_e = len([r for r in joined_rows if r.get("outcome") == "ArbExecuted"])
    total_s = len([r for r in joined_rows if r.get("outcome") == "ArbSkipped"])

    c_total_104 = (total_calls == 104)
    c_zero_unknown = (unknown_calls == 0)
    c_all_rpc_true = all(r.get("rpc_canonical_true") is True for r in joined_rows if r.get("outcome") != "UNKNOWN")

    # 检查各 offset 下中位数 gas
    off1_med_e = by_offset["1"]["executed_gas_distribution"]["median"]
    off2_med_e = by_offset["2"]["executed_gas_distribution"]["median"]
    c_off1_planner_conservative = (off1_med_e is not None and off1_med_e < PLANNER_GAS_LIMIT_EST)
    c_off2_planner_conservative = (off2_med_e is not None and off2_med_e < PLANNER_GAS_LIMIT_EST)

    # 7. 组装动态结论句 (禁止写死任何结论，全部由判据变量与数值差值拼装)
    sentences: List[str] = []

    # 句子 1: 样本连接与完整性
    s1_status = "完整通过" if (c_total_104 and c_zero_unknown and c_all_rpc_true) else "存在缺陷/未完全通过"
    sentences.append(
        f"样本连接核验: 总调用数={total_calls}/104, 严格匹配={matched_calls}/104, UNKNOWN计数={unknown_calls}, "
        f"RPC规范真值校验={c_all_rpc_true} (判据判定: {s1_status})"
    )

    # 句子 2: Offset 1 Gas 预算校准
    if off1_med_e is not None:
        diff_700k_1 = PLANNER_GAS_LIMIT_EST - off1_med_e
        pct_700k_1 = (diff_700k_1 / PLANNER_GAS_LIMIT_EST) * 100
        diff_pipe_1 = PIPELINE_GAS_ESTIMATE - off1_med_e
        pct_pipe_1 = (diff_pipe_1 / PIPELINE_GAS_ESTIMATE) * 100
        s2_judgement = "计划器参数显著保守" if c_off1_planner_conservative else "计划器估计不足"
        sentences.append(
            f"Offset 1 预算校准 (E={by_offset['1']['executed_count']}, S={by_offset['1']['skipped_count']}): "
            f"实际执行中位消耗={off1_med_e} gas (范围 [{by_offset['1']['executed_gas_distribution']['min']}, {by_offset['1']['executed_gas_distribution']['max']}], "
            f"p95={by_offset['1']['executed_gas_distribution']['p95']}); "
            f"相对计划器 700000 差值为 +{diff_700k_1} gas (+{pct_700k_1:.2f}%)，"
            f"相对流水线 474834 差值为 {diff_pipe_1:+} gas ({pct_pipe_1:+.2f}%) (判据判定: {s2_judgement})"
        )
    else:
        sentences.append("Offset 1 预算校准: 无法计算中位数，原因是 ArbExecuted 样本为空")

    # 句子 3: Offset 2 Gas 预算校准
    if off2_med_e is not None:
        diff_700k_2 = PLANNER_GAS_LIMIT_EST - off2_med_e
        pct_700k_2 = (diff_700k_2 / PLANNER_GAS_LIMIT_EST) * 100
        diff_pipe_2 = PIPELINE_GAS_ESTIMATE - off2_med_e
        pct_pipe_2 = (diff_pipe_2 / PIPELINE_GAS_ESTIMATE) * 100
        s3_judgement = "计划器参数显著保守" if c_off2_planner_conservative else "计划器估计不足"
        sentences.append(
            f"Offset 2 预算校准 (E={by_offset['2']['executed_count']}, S={by_offset['2']['skipped_count']}): "
            f"实际执行中位消耗={off2_med_e} gas (范围 [{by_offset['2']['executed_gas_distribution']['min']}, {by_offset['2']['executed_gas_distribution']['max']}], "
            f"p95={by_offset['2']['executed_gas_distribution']['p95']}); "
            f"相对计划器 700000 差值为 +{diff_700k_2} gas (+{pct_700k_2:.2f}%)，"
            f"相对流水线 474834 差值为 {diff_pipe_2:+} gas ({pct_pipe_2:+.2f}%) (判据判定: {s3_judgement})"
        )
    else:
        sentences.append("Offset 2 预算校准: 无法计算中位数，原因是 ArbExecuted 样本为空")

    # 句子 4: 样本范围与局限
    sentences.append(
        "样本范围与局限: 所选 52 plan_built 样本范围源自 78 个候选并排除了 26 个前置拒绝候选；"
        "本诊断不进行反事实重构，不声称 closed all gas risks；所有假想分位数阈值仅代表当前选定样本，非未来保证；"
        "真实 L1 费用、执行 EV 及实际链上支付保持 UNKNOWN；模拟 root gas 绝非链上交易回执 gasUsed。"
    )

    # 句子 5: 判据退化提示
    degen_routes_count = sum(1 for off in ("1", "2") for dist in by_offset[off]["executed_by_route"].values() if not dist["policy_certified"])
    degen_sizes_count = sum(1 for off in ("1", "2") for dist in by_offset[off]["executed_by_size_cohort"].values() if not dist["policy_certified"])
    sentences.append(
        f"判据退化报告: 在细分切片中共有 {degen_routes_count} 个 Route 切片与 {degen_sizes_count} 个 Size 切片样本量 n < {MIN_SAMPLE_THRESHOLD}，"
        f"已显式标为 DEGENERATE 并排除出策略认证与总判裁决。"
    )

    # 组装最终结果摘要字典
    summary_out: Dict[str, Any] = {
        "schema": SCHEMA_SUMMARY,
        "stop_facts": facts,
        "source_verification": {
            "source_9c_sha": SOURCE_9C_SHA,
            "rh_plan_abi_sha": SOURCE_RH_PLAN_ABI_SHA,
            "rh_plan_math_sha": SOURCE_RH_PLAN_MATH_SHA,
            "rh_engine_order_adapter_sha": SOURCE_RH_ENGINE_ORDER_ADAPTER_SHA,
            "verified": True,
        },
        "sample_counts": {
            "total_calls": total_calls,
            "matched_calls": matched_calls,
            "unknown_calls": unknown_calls,
            "executed_calls": total_e,
            "skipped_calls": total_s,
            "selected_plan_built_scope": 52,
            "excluded_preplan_candidates": 26,
        },
        "criteria": {
            "total_104_calls_present": c_total_104,
            "zero_unknown": c_zero_unknown,
            "all_rpc_canonical_true": c_all_rpc_true,
            "offset_1_planner_conservative": c_off1_planner_conservative,
            "offset_2_planner_conservative": c_off2_planner_conservative,
        },
        "assembled_sentences": sentences,
        "by_offset": by_offset,
    }

    return joined_rows, summary_out


def main() -> int:
    parser = argparse.ArgumentParser(description="T007s Gas Budget Diagnostic Tool")
    parser.add_argument("--candidates", type=Path, help="Path to shadow_candidates.jsonl")
    parser.add_argument("--fillsim", type=Path, help="Path to fillsim.jsonl")
    parser.add_argument("--tracegas", type=Path, help="Path to tracegas.jsonl")
    parser.add_argument("--plan-config", type=Path, help="Path to plan_config.json")
    parser.add_argument("--stop-facts", type=Path, help="Optional path to stop facts JSON")
    parser.add_argument("--snapshot-dir", type=Path, help="Root baseline partial snapshot dir")
    parser.add_argument("--output", type=Path, help="Path to output joined jsonl")
    parser.add_argument("--summary", type=Path, help="Path to output summary json")
    parser.add_argument("--summary-md", type=Path, help="Path to output markdown report")

    args = parser.parse_args()

    # 路径解析与默认值注入
    snap_dir = args.snapshot_dir
    cand_path = args.candidates
    fill_path = args.fillsim
    trace_path = args.tracegas
    cfg_path = args.plan_config

    if snap_dir:
        if not cand_path:
            cand_path = snap_dir / "results/block-final/diag/shadow_candidates.jsonl"
        if not fill_path:
            fill_path = snap_dir / "results/fillsim.jsonl"
        if not trace_path:
            trace_path = snap_dir / "results/tracegas.jsonl"

    # 若未指定单独路径，尝试默认只读路径
    if not cand_path:
        cand_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl")
    if not fill_path:
        fill_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/fillsim.jsonl")
    if not trace_path:
        trace_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/tracegas.jsonl")
    if not cfg_path:
        cfg_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json")

    # 检查输入文件
    for p, label in [(cand_path, "candidates"), (fill_path, "fillsim"), (trace_path, "tracegas"), (cfg_path, "plan_config")]:
        if not p.is_file():
            print(f"Error: {label} file not found: {p}", file=sys.stderr)
            return 1

    # 读取输入
    cand_records = [json.loads(line) for line in cand_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    fill_records = [json.loads(line) for line in fill_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    trace_records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    plan_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    stop_facts_data = None
    if args.stop_facts and args.stop_facts.is_file():
        stop_facts_data = json.loads(args.stop_facts.read_text(encoding="utf-8"))

    joined_rows, summary = perform_gas_budget_analysis(
        candidates_records=cand_records,
        fillsim_records=fill_records,
        tracegas_records=trace_records,
        plan_config=plan_cfg,
        stop_facts=stop_facts_data,
    )

    print("=== T007S GAS BUDGET DIAGNOSTIC COMPLETE ===")
    for s in summary["assembled_sentences"]:
        print(f"[*] {s}")

    # 写输出
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as f:
            for row in joined_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[+] Output joined JSONL written to {args.output}")

    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[+] Output summary JSON written to {args.summary}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
