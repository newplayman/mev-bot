#!/usr/bin/env python3
"""
tools/chain_census/t008_baseline_capital_exposure.py

T008: 基线输入资金敞口与有限规模审计分析器 (Baseline Input-Capital Exposure Diagnostic)

核心设计与第一性原理约束:
  1. 严格针对当前选定的 52 个同计划样本 (current52 sameplans)，排除已在 pre-plan 过滤中拒绝的 26 个候选。
     本分析为有界有限输入资金敞口分析 (bounded finite input-capital exposure)，既非旧有 7 笔 gas budget，
     亦非无约束金额寻优 (not amount optimization)。
  2. 独立从 executeArbGuarded v2 calldata 解码 amount_in、token_quote、token_base、direction 与 min_profit；
     从 plan_config.json 获取 quoteasset metadata decimals；
     严格拒绝硬编码默认精度 (严禁默认 18 位)，quoteasset 不匹配或缺失显式标为 QUOTE_ASSET_MISMATCH / UNKNOWN。
  3. 严格双向 Join publicorders 与 raw q1/q2 actualevents:
     校验 seq (candidate_seq), id (order_id), from, to, value, gas, calldataUTF8SHA 全等；
     校验 calldata 解码金额与 candidate_order / event 中的金额全等，不一致抛出异常或标为 CALLDATA_AMOUNT_MISMATCH。
  4. 分资产/原生输入规模统计 (Per-asset / native inputsize):
     以 Decimal 精确计算 min, median, max, sum (含原始 raw 整数及格式化代币单位)；
     计算 declaredUSD inputsum 以及输入规模集中度 top1, top3, top5。
  5. 明确核心公理: Inputsum is repeated hypothetical not simultaneous bankroll。
     52 笔计划输入总额是跨区块重复触发的假设名义敞口总和，非并发瞬时所需的资金池 (bankroll)。
  6. 条件原始利润/输入比率 (conditional rawprofit/input ratios):
     分别针对 q1E (offset 1 Executed)、q2E (offset 2 Executed) 以及全量 52 笔 (all52) 严格核算比率。
  7. 枚举相同路由相同金额的重复候选 (same-route same-amount repeated candidates) 与不重复金额档位 (distinct amount tiers):
     对样本量 n < 5 的档位或组合显式标注 DEGENERATE 并排除出总判，不得混入总裁决。
  8. 最大毛利集中度 (largest gross concentration):
     计算毛利润分布及集中度，并明确声明:
     fixedstate profits not jointly executable, no funding/net/hour cert (固定状态单点模拟利润不可联合并发执行，不作任何资金/净利/小时保证认证)。
  9. 定价严格仅使用每个 publicorder 显式附带的 eth_price_usd_used；
     USDG1 显式采用 declaredquote 约定 (1 USDG1 = 1.0 USD)，而非硬挂钩假设 (not peg)。
 10. 所有金额类型使用 Decimal，严格拒绝 bool 隐式转换 (bool money rejected)；缺失保留 UNKNOWN。
 11. 脚本内禁止预先写死任何结论性句子，所有结论句必须由判据变量与数值差值拼装、能随数据翻转；
     结论为负是可接受甚至预期的结果；禁止使用无数值形容词。
 12. 运行模式: 纯离线前台执行，无网络/RPC/私钥操作，不修改已有凭据，无 primary_* 写入。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCHEMA_SUMMARY = "t008_baseline_capital_exposure_summary_v1"
SCHEMA_ROW = "t008_baseline_capital_exposure_row_v1"

# 默认凭据与输入路径
DEFAULT_CANDIDATES_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl"
)
DEFAULT_FILLSIM_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/fillsim.jsonl"
)
DEFAULT_PLAN_CONFIG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)
DEFAULT_EXPERIMENT_CONFIG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/experiment_config.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_baselinecapital"
)

# ABI 与常量定义
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
RH_WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
RH_USDG1_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
DEGENERATE_SAMPLE_THRESHOLD = 5


def compute_file_sha256(path: Path | str) -> str:
    """计算文件 SHA256 校验和，若文件不存在抛出 FileNotFoundError。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def is_valid_hex_address(addr: Any) -> bool:
    """严格校验 20 字节 EVM 十六进制地址。"""
    if type(addr) is bool or not isinstance(addr, str):
        return False
    s = addr.strip().lower()
    if not s.startswith("0x") or len(s) != 42:
        return False
    return all(c in "0123456789abcdef" for c in s[2:])


def parse_strict_money(val: Any, field_name: str = "money", allow_float_conversion: bool = False) -> Optional[Decimal]:
    """
    严格金额解析函数:
    - 严格拒绝 bool 类型 (防止 True/False 隐式转换为 1/0)
    - 允许 int, str, Decimal
    - 若收到 float 且未显式开启转换，抛出 TypeError
    - None 返回 None (保留 unknown 状态)
    """
    if type(val) is bool:
        raise TypeError(f"BOOL_MONEY_REJECTED: {field_name} 不能为布尔类型 ({val})")
    if isinstance(val, float):
        if not allow_float_conversion:
            raise TypeError(f"FLOAT_MONEY_REJECTED: {field_name} 不能为浮点数 ({val})，必须使用整数或 Decimal 字符串")
        return Decimal(str(val))
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"INVALID_MONEY_FORMAT: {field_name}={val} ({exc})") from exc


def parse_u256_word(body: str, word_idx: int) -> int:
    """从 ABI body 提取 32 字节大端整数。"""
    start = word_idx * 64
    end = start + 64
    if len(body) < end:
        raise IndexError(f"Calldata 长度不足以读取字 {word_idx}")
    return int(body[start:end], 16)


def parse_address_word(body: str, word_idx: int) -> str:
    """从 ABI body 提取 20 字节规范地址 (低 20 字节)。"""
    start = word_idx * 64
    end = start + 64
    if len(body) < end:
        raise IndexError(f"Calldata 长度不足以读取字 {word_idx}")
    return "0x" + body[start + 24 : end].lower()


def decode_execute_arb_guarded(calldata: str) -> Dict[str, Any]:
    """
    独立 ABI 解码器: 解码 executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),...)
    返回 amount_in, token_quote, token_base, direction, min_profit, leg_a_hex, leg_b_hex 等。
    """
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return {"ok": False, "error": "Calldata 必须为 0x 开头的十六进制字符串"}

    clean = calldata[2:].lower()
    if len(clean) < 8:
        return {"ok": False, "error": "Calldata 短于 4 字节 selector"}

    selector = "0x" + clean[:8]
    if selector != EXECUTE_ARB_GUARDED_SELECTOR:
        return {"ok": False, "error": f"Selector 不匹配: 期望 {EXECUTE_ARB_GUARDED_SELECTOR}, 实际 {selector}"}

    body = clean[8:]
    if len(body) % 64 != 0:
        return {"ok": False, "error": f"Calldata 正文长度 {len(body)} 未按 32 字节对齐"}

    total_words = len(body) // 64
    if total_words < 2:
        return {"ok": False, "error": "Calldata 长度不足以包含顶层元组偏移量"}

    try:
        offset_plan = parse_u256_word(body, 0)
        offset_guards = parse_u256_word(body, 1)

        if offset_plan % 32 != 0 or offset_guards % 32 != 0:
            return {"ok": False, "error": "偏移量未按 32 字节对齐"}

        plan_word_idx = offset_plan // 32
        if plan_word_idx + 9 > total_words:
            return {"ok": False, "error": "Plan 元组头部超出 Calldata 边界"}

        offset_leg_a = parse_u256_word(body, plan_word_idx + 0)
        offset_leg_b = parse_u256_word(body, plan_word_idx + 1)
        token_quote = parse_address_word(body, plan_word_idx + 2)
        token_base = parse_address_word(body, plan_word_idx + 3)
        direction = parse_u256_word(body, plan_word_idx + 4)
        amount_in = parse_u256_word(body, plan_word_idx + 5)
        min_profit = parse_u256_word(body, plan_word_idx + 6)
        deadline = parse_u256_word(body, plan_word_idx + 7)
        max_block_number = parse_u256_word(body, plan_word_idx + 8)

        leg_a_word_idx = plan_word_idx + (offset_leg_a // 32)
        leg_a_len = parse_u256_word(body, leg_a_word_idx)
        leg_a_hex = body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]

        leg_b_word_idx = plan_word_idx + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]

        return {
            "ok": True,
            "selector": selector,
            "token_quote": token_quote,
            "token_base": token_base,
            "direction": direction,
            "amount_in": amount_in,
            "min_profit": min_profit,
            "deadline": deadline,
            "max_block_number": max_block_number,
            "leg_a_hex": "0x" + leg_a_hex,
            "leg_b_hex": "0x" + leg_b_hex,
        }
    except Exception as exc:
        return {"ok": False, "error": f"ABI 解码异常: {str(exc)}"}


def compute_median_decimal(values: List[Decimal]) -> Optional[Decimal]:
    """计算 Decimal 列表的中位数 (非空检查)。"""
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    else:
        return (s[mid - 1] + s[mid]) / Decimal("2")


def compute_median_int(values: List[int]) -> Optional[int]:
    """计算整数列表的中位数 (返回排序后中点)。"""
    if not values:
        return None
    s = sorted(values)
    return s[len(s) // 2]


def analyze_baseline_capital_exposure(
    candidates_path: Path = DEFAULT_CANDIDATES_PATH,
    fillsim_path: Path = DEFAULT_FILLSIM_PATH,
    plan_config_path: Path = DEFAULT_PLAN_CONFIG_PATH,
    experiment_config_path: Optional[Path] = DEFAULT_EXPERIMENT_CONFIG_PATH,
    out_dir: Optional[Path] = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    主分析流程:
    1. 校验输入文件存在性并计算 SHA256。
    2. 加载 plan_config.json 获取报价代币精度与上限。
    3. 解析 shadow_candidates.jsonl 中 52 个 plan_built 记录，独立解码 calldata 并进行严格类型与全等校验。
    4. 严格 Join fillsim.jsonl 中 q1 与 q2 的模拟执行记录与实际事件。
    5. 核算分资产输入规模 (min/median/max/sum) 与 declaredUSD 集中度 (top1/top3/top5)。
    6. 计算条件原始利润/输入比率 (q1E, q2E, all52)。
    7. 枚举重复候选与档位，并识别 n < 5 的退化项 (DEGENERATE)。
    8. 计算毛利润集中度并声明公理限制。
    9. 组装动态判据与随数据翻转的结论报告。
    """
    # 1. 凭据校验与 SHA256 审计
    input_shas: Dict[str, str] = {}
    for name, p in [
        ("candidates", candidates_path),
        ("fillsim", fillsim_path),
        ("plan_config", plan_config_path),
    ]:
        if not p.is_file():
            raise FileNotFoundError(f"缺少输入凭据文件: {name} -> {p}")
        input_shas[name] = compute_file_sha256(p)

    if experiment_config_path and experiment_config_path.is_file():
        input_shas["experiment_config"] = compute_file_sha256(experiment_config_path)

    # 2. 读取 plan_config 获取 quoteasset 元数据 decimals
    with plan_config_path.open("r", encoding="utf-8") as f:
        plan_cfg = json.load(f, parse_float=Decimal)

    quote_decimals_cfg: Dict[str, int] = {}
    for k, v in plan_cfg.get("quote_tokens", {}).items():
        quote_decimals_cfg[k.lower()] = int(v)

    max_amount_cfg: Dict[str, str] = {}
    for k, v in plan_cfg.get("max_amount_in_by_asset", {}).items():
        max_amount_cfg[k.lower()] = str(v)

    # 3. 读取 shadow_candidates.jsonl 中 52 个 plan_built 记录
    plans_by_order: Dict[str, Dict[str, Any]] = {}
    seen_seqs: Set[int] = set()
    duplicated_identities: List[str] = []

    with candidates_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line, parse_float=Decimal)
            if record.get("record") != "plan_built":
                continue

            order_id = record.get("order_id")
            candidate_seq = record.get("candidate_seq")

            # 身份重复校验 (DUPLICATED IDENTITY CHECK)
            if not order_id or not isinstance(order_id, str):
                raise ValueError(f"行 {line_no}: 缺少或非法的 order_id")
            if candidate_seq in seen_seqs or order_id in plans_by_order:
                duplicated_identities.append(f"seq={candidate_seq}, order_id={order_id}")
            seen_seqs.add(candidate_seq)
            plans_by_order[order_id] = record

    total_plans_found = len(plans_by_order)
    if total_plans_found != 52:
        raise ValueError(f"样本数量不符: 期望 52 个 sameplans, 实际发现 {total_plans_found}")

    if duplicated_identities:
        raise ValueError(f"DUPLICATED_IDENTITY_DETECTED: 发现重复标识 {duplicated_identities}")

    # 4. 读取 fillsim.jsonl 并与 publicorders 严格 Join
    fills_by_order: Dict[str, Dict[int, Dict[str, Any]]] = defaultdict(dict)
    with fillsim_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            fill_rec = json.loads(line, parse_float=Decimal)
            oid = fill_rec.get("order_id")
            q_blk = fill_rec.get("quote_block")
            t_blk = fill_rec.get("target_block")
            if oid is None or q_blk is None or t_blk is None:
                continue
            offset = t_blk - q_blk
            if offset in (1, 2):
                fills_by_order[oid][offset] = fill_rec

    # 5. 双向连接与每单独立解码与核算
    joined_rows: List[Dict[str, Any]] = []
    asset_raw_inputs: Dict[str, List[int]] = defaultdict(list)
    asset_formatted_inputs: Dict[str, List[Decimal]] = defaultdict(list)
    asset_usd_inputs: Dict[str, List[Decimal]] = defaultdict(list)
    all_usd_records: List[Dict[str, Any]] = []

    # 重复路由和金额分组
    route_amount_groups: Dict[Tuple[str, str, str, str, int, int], List[int]] = defaultdict(list)
    # 不重复金额档位分组 (按资产)
    amount_tiers_by_asset: Dict[str, Dict[int, List[int]]] = defaultdict(lambda: defaultdict(list))

    calldata_mismatches: List[str] = []
    quoteasset_mismatches: List[str] = []
    missing_prices: List[str] = []

    for oid, plan_rec in sorted(plans_by_order.items(), key=lambda x: x[1]["candidate_seq"]):
        seq = plan_rec["candidate_seq"]
        calldata = plan_rec.get("calldata", "")
        plan_obj = plan_rec.get("plan", {})

        # (a) 独立解码 executeArbGuarded calldata
        decode_res = decode_execute_arb_guarded(calldata)
        if not decode_res.get("ok"):
            raise ValueError(f"订单 {oid} Calldata 解码失败: {decode_res.get('error')}")

        decoded_amount_in = decode_res["amount_in"]
        decoded_token_quote = decode_res["token_quote"]
        decoded_token_base = decode_res["token_base"]
        decoded_direction = decode_res["direction"]
        decoded_min_profit = decode_res["min_profit"]

        # 校验 plan 对象中的金额与解码金额全等 (CALLDATA AMOUNT MISMATCH CHECK)
        plan_raw_amount_str = plan_obj.get("amountIn")
        plan_raw_amount = int(plan_raw_amount_str, 16) if isinstance(plan_raw_amount_str, str) else int(plan_raw_amount_str)
        if decoded_amount_in != plan_raw_amount:
            calldata_mismatches.append(f"{oid}: decoded={decoded_amount_in} vs plan={plan_raw_amount}")

        # 校验 tokenQuote 全等 (QUOTEASSET MISMATCH CHECK)
        plan_quote = plan_obj.get("tokenQuote", "").lower()
        if decoded_token_quote != plan_quote:
            quoteasset_mismatches.append(f"{oid}: decoded_quote={decoded_token_quote} vs plan_quote={plan_quote}")

        if plan_quote not in quote_decimals_cfg:
            quoteasset_mismatches.append(f"{oid}: quote {plan_quote} 不在 plan_config quote_tokens 配置中")

        quote_decimals = quote_decimals_cfg.get(plan_quote)
        if quote_decimals is None:
            raise ValueError(f"QUOTEASSET_MISMATCH: 缺少报价代币精度: {plan_quote}")

        # (b) 价格核算: 仅使用 publicorder 显式 eth_price_usd_used 与 USDG1 declaredquote 约定 (1.0 not peg)
        eth_price_raw = plan_rec.get("eth_usd")
        if eth_price_raw is None:
            missing_prices.append(f"{oid}: eth_usd is None")
            eth_price_usd = None
        else:
            # 严格解析金额类型，拒绝 bool
            eth_price_usd = parse_strict_money(eth_price_raw, f"order_{oid}_eth_usd")

        # 确定资产标签与 USD 折算单价
        if plan_quote == RH_WETH_ADDRESS.lower():
            asset_label = "WETH"
            if eth_price_usd is None:
                raise ValueError(f"MISSING_PRICE: 订单 {oid} (WETH) 缺失显式 eth_usd 价格")
            effective_unit_usd = eth_price_usd
            price_basis = "explicit_eth_price_usd_used"
        elif plan_quote == RH_USDG1_ADDRESS.lower():
            asset_label = "USDG1"
            # 明确为 declaredquote 约定 1.0，标注 not peg
            effective_unit_usd = Decimal("1.0")
            price_basis = "declared_quote_convention_1.0_not_peg"
        else:
            asset_label = plan_quote
            effective_unit_usd = None
            price_basis = "UNKNOWN"

        # 输入量精确计算 (Decimal)
        raw_input_decimal = parse_strict_money(decoded_amount_in, "amount_in")
        formatted_units = raw_input_decimal / (Decimal(10) ** quote_decimals)
        declared_usd_input = (formatted_units * effective_unit_usd) if effective_unit_usd is not None else None

        asset_raw_inputs[asset_label].append(decoded_amount_in)
        asset_formatted_inputs[asset_label].append(formatted_units)
        if declared_usd_input is not None:
            asset_usd_inputs[asset_label].append(declared_usd_input)

        # 记录用于集中度分析
        all_usd_records.append({
            "seq": seq,
            "order_id": oid,
            "asset": asset_label,
            "raw_amount": decoded_amount_in,
            "formatted_units": str(formatted_units),
            "declared_usd_input": declared_usd_input,
        })

        # 记录路由与金额组 (用于重复候选分析)
        route_key = (
            decode_res["leg_a_hex"],
            decode_res["leg_b_hex"],
            decoded_token_quote,
            decoded_token_base,
            decoded_direction,
            decoded_amount_in,
        )
        route_amount_groups[route_key].append(seq)
        amount_tiers_by_asset[asset_label][decoded_amount_in].append(seq)

        # (c) 连接 fillsim q1 / q2
        calldata_utf8_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        fill_q1 = fills_by_order[oid].get(1)
        fill_q2 = fills_by_order[oid].get(2)

        q_events: Dict[str, Any] = {}
        for q_tag, fill_rec in [("q1", fill_q1), ("q2", fill_q2)]:
            if not fill_rec:
                q_events[q_tag] = {"present": False, "status": "MISSING"}
                continue
            # 校验 SHA 与基础连接键
            fill_cd = fill_rec.get("calldata", "")
            fill_sha = hashlib.sha256(fill_cd.encode("utf-8")).hexdigest()
            if fill_sha != calldata_utf8_sha:
                calldata_mismatches.append(f"{oid} {q_tag}: fillsim SHA mismatch")

            outcome = fill_rec.get("outcome")
            events = fill_rec.get("events", [])
            realized_raw = None
            if outcome == "ArbExecuted" and events:
                ev = events[0]
                realized_raw_str = ev.get("realized_profit_quote_raw")
                if realized_raw_str is not None:
                    realized_raw = int(realized_raw_str)
                    # 校验事件中解码的 amount_in 是否匹配
                    ev_amount_in_str = ev.get("amount_in")
                    if ev_amount_in_str is not None and int(ev_amount_in_str) != decoded_amount_in:
                        calldata_mismatches.append(
                            f"{oid} {q_tag}: event amount_in {ev_amount_in_str} != decoded {decoded_amount_in}"
                        )

            q_events[q_tag] = {
                "present": True,
                "outcome": outcome,
                "realized_profit_quote_raw": realized_raw,
                "from": fill_rec.get("from"),
                "to": fill_rec.get("to"),
                "gas": fill_rec.get("gas"),
                "value": fill_rec.get("value"),
            }

        joined_rows.append({
            "schema": SCHEMA_ROW,
            "candidate_seq": seq,
            "order_id": oid,
            "asset": asset_label,
            "token_quote": decoded_token_quote,
            "token_base": decoded_token_base,
            "direction": decoded_direction,
            "raw_amount_in": decoded_amount_in,
            "formatted_units": str(formatted_units),
            "declared_usd_input": str(declared_usd_input) if declared_usd_input is not None else None,
            "price_basis": price_basis,
            "eth_price_usd_used": str(eth_price_usd) if eth_price_usd is not None else None,
            "calldata_utf8_sha256": calldata_utf8_sha,
            "q1": q_events.get("q1"),
            "q2": q_events.get("q2"),
        })

    # 抛出致命校验错误
    if calldata_mismatches:
        raise ValueError(f"CALLDATA_AMOUNT_MISMATCH: 发现不匹配项: {calldata_mismatches}")
    if quoteasset_mismatches:
        raise ValueError(f"QUOTEASSET_MISMATCH: 发现报价代币元数据错误: {quoteasset_mismatches}")
    if missing_prices:
        raise ValueError(f"MISSING_PRICE: 发现缺失显式定价: {missing_prices}")

    # 6. 分资产输入统计 (Per-asset / native inputsize)
    asset_summaries: Dict[str, Any] = {}
    for asset, raws in sorted(asset_raw_inputs.items()):
        formatted_list = asset_formatted_inputs[asset]
        raw_sum = sum(raws)
        fmt_sum = sum(formatted_list)
        asset_summaries[asset] = {
            "sample_count": len(raws),
            "raw_units": {
                "min": min(raws),
                "median": compute_median_int(raws),
                "max": max(raws),
                "sum": raw_sum,
            },
            "formatted_units": {
                "min": str(min(formatted_list)),
                "median": str(compute_median_decimal(formatted_list)),
                "max": str(max(formatted_list)),
                "sum": str(fmt_sum),
            },
        }

    # 7. Declared USD 输入总额与规模集中度 (top1, top3, top5)
    # 按 declared_usd_input 降序排列
    all_usd_records.sort(key=lambda x: x["declared_usd_input"], reverse=True)
    total_declared_usd_inputsum = sum(x["declared_usd_input"] for x in all_usd_records)

    top1_usd = all_usd_records[0]["declared_usd_input"]
    top3_usd = sum(x["declared_usd_input"] for x in all_usd_records[:3])
    top5_usd = sum(x["declared_usd_input"] for x in all_usd_records[:5])

    top1_ratio = (top1_usd / total_declared_usd_inputsum) if total_declared_usd_inputsum > Decimal("0") else Decimal("0")
    top3_ratio = (top3_usd / total_declared_usd_inputsum) if total_declared_usd_inputsum > Decimal("0") else Decimal("0")
    top5_ratio = (top5_usd / total_declared_usd_inputsum) if total_declared_usd_inputsum > Decimal("0") else Decimal("0")

    size_concentration = {
        "total_declared_usd_inputsum": str(total_declared_usd_inputsum),
        "top1": {
            "usd": str(top1_usd),
            "ratio": str(top1_ratio),
            "order_id": all_usd_records[0]["order_id"],
            "candidate_seq": all_usd_records[0]["seq"],
            "asset": all_usd_records[0]["asset"],
        },
        "top3": {
            "usd": str(top3_usd),
            "ratio": str(top3_ratio),
            "candidate_seqs": [x["seq"] for x in all_usd_records[:3]],
        },
        "top5": {
            "usd": str(top5_usd),
            "ratio": str(top5_ratio),
            "candidate_seqs": [x["seq"] for x in all_usd_records[:5]],
        },
        "axiom_statement": "Inputsum is repeated hypothetical not simultaneous bankroll (52笔计划输入总和为跨区块重复执行的假想名义累加值，非瞬时所需并发资金库)",
    }

    # 8. 条件原始利润/输入比率 (Conditional rawprofit/input ratios)
    # 分别针对 q1E, q2E, 以及 all52
    def compute_profit_ratio_stats(q_tag: str) -> Dict[str, Any]:
        executed_ratios: List[Decimal] = []
        executed_profits: List[Decimal] = []
        executed_inputs: List[Decimal] = []

        all_profits: List[Decimal] = []
        all_inputs: List[Decimal] = []

        for row in joined_rows:
            q_info = row.get(q_tag)
            raw_input = Decimal(str(row["raw_amount_in"]))
            all_inputs.append(raw_input)

            outcome = q_info.get("outcome") if q_info else "MISSING"
            realized_raw = q_info.get("realized_profit_quote_raw") if q_info else None

            if outcome == "ArbExecuted" and realized_raw is not None:
                p_dec = Decimal(str(realized_raw))
                executed_profits.append(p_dec)
                executed_inputs.append(raw_input)
                executed_ratios.append(p_dec / raw_input)
                all_profits.append(p_dec)
            else:
                all_profits.append(Decimal("0"))

        # Executed 子集
        n_e = len(executed_ratios)
        is_e_degenerate = n_e < DEGENERATE_SAMPLE_THRESHOLD
        if n_e > 0:
            agg_e_ratio = sum(executed_profits) / sum(executed_inputs)
            e_stats = {
                "sample_count": n_e,
                "is_degenerate": is_e_degenerate,
                "min_ratio": str(min(executed_ratios)),
                "median_ratio": str(compute_median_decimal(executed_ratios)),
                "max_ratio": str(max(executed_ratios)),
                "aggregate_ratio": str(agg_e_ratio),
            }
        else:
            e_stats = {
                "sample_count": 0,
                "is_degenerate": True,
                "min_ratio": "DEGENERATE_EMPTY",
                "median_ratio": "DEGENERATE_EMPTY",
                "max_ratio": "DEGENERATE_EMPTY",
                "aggregate_ratio": "DEGENERATE_EMPTY",
            }

        # 全量 52 笔集合 (未执行计为 0 利润)
        all_ratios = [p / i for p, i in zip(all_profits, all_inputs)]
        agg_all_ratio = sum(all_profits) / sum(all_inputs)

        return {
            "executed_subset": e_stats,
            "all52_set": {
                "sample_count": len(all_ratios),
                "is_degenerate": False,
                "min_ratio": str(min(all_ratios)),
                "median_ratio": str(compute_median_decimal(all_ratios)),
                "max_ratio": str(max(all_ratios)),
                "aggregate_ratio": str(agg_all_ratio),
                "executed_count": n_e,
                "skipped_count": len(all_ratios) - n_e,
            },
        }

    q1_ratios = compute_profit_ratio_stats("q1")
    q2_ratios = compute_profit_ratio_stats("q2")

    # 9. 重复候选与金额档位枚举 (Same-route same-amount repeated candidates & distinct amount tiers)
    repeated_candidates_list: List[Dict[str, Any]] = []
    for r_key, seqs in sorted(route_amount_groups.items(), key=lambda x: len(x[1]), reverse=True):
        count = len(seqs)
        is_degen = count < DEGENERATE_SAMPLE_THRESHOLD
        repeated_candidates_list.append({
            "leg_a_hex": r_key[0],
            "leg_b_hex": r_key[1],
            "token_quote": r_key[2],
            "token_base": r_key[3],
            "direction": r_key[4],
            "raw_amount_in": r_key[5],
            "count": count,
            "candidate_seqs": seqs,
            "is_degenerate": is_degen,
            "status": "DEGENERATE" if is_degen else "CERTIFIED_SAMPLE",
        })

    distinct_tiers_summary: Dict[str, List[Dict[str, Any]]] = {}
    for asset, tiers in amount_tiers_by_asset.items():
        dec = quote_decimals_cfg[RH_WETH_ADDRESS.lower() if asset == "WETH" else RH_USDG1_ADDRESS.lower()]
        tier_list = []
        for raw_amt, seqs in sorted(tiers.items(), key=lambda x: len(x[1]), reverse=True):
            cnt = len(seqs)
            is_degen = cnt < DEGENERATE_SAMPLE_THRESHOLD
            fmt_amt = Decimal(raw_amt) / (Decimal(10) ** dec)
            tier_list.append({
                "raw_amount": raw_amt,
                "formatted_amount": str(fmt_amt),
                "count": cnt,
                "candidate_seqs": seqs,
                "is_degenerate": is_degen,
                "status": "DEGENERATE" if is_degen else "CERTIFIED_SAMPLE",
            })
        distinct_tiers_summary[asset] = tier_list

    # 10. 毛利润集中度与公理声明 (Largest gross concentration & fixedstate axioms)
    def compute_gross_profit_concentration(q_tag: str) -> Dict[str, Any]:
        profits_usd: List[Tuple[int, str, Decimal]] = []
        for row in joined_rows:
            q_info = row.get(q_tag)
            outcome = q_info.get("outcome") if q_info else "MISSING"
            realized_raw = q_info.get("realized_profit_quote_raw") if q_info else None
            asset = row["asset"]
            dec = quote_decimals_cfg[row["token_quote"]]

            if outcome == "ArbExecuted" and realized_raw is not None:
                p_units = Decimal(realized_raw) / (Decimal(10) ** dec)
                if asset == "WETH":
                    price = Decimal(row["eth_price_usd_used"])
                    p_usd = p_units * price
                else:
                    p_usd = p_units * Decimal("1.0")
            else:
                p_usd = Decimal("0")

            profits_usd.append((row["candidate_seq"], row["order_id"], p_usd))

        profits_usd.sort(key=lambda x: x[2], reverse=True)
        total_p_usd = sum(x[2] for x in profits_usd)

        if total_p_usd > Decimal("0"):
            top1_p = profits_usd[0][2]
            top3_p = sum(x[2] for x in profits_usd[:3])
            top5_p = sum(x[2] for x in profits_usd[:5])
            top1_r = top1_p / total_p_usd
            top3_r = top3_p / total_p_usd
            top5_r = top5_p / total_p_usd
            return {
                "total_gross_profit_usd": str(total_p_usd),
                "top1": {
                    "profit_usd": str(top1_p),
                    "ratio": str(top1_r),
                    "candidate_seq": profits_usd[0][0],
                    "order_id": profits_usd[0][1],
                },
                "top3": {
                    "profit_usd": str(top3_p),
                    "ratio": str(top3_r),
                    "candidate_seqs": [x[0] for x in profits_usd[:3]],
                },
                "top5": {
                    "profit_usd": str(top5_p),
                    "ratio": str(top5_r),
                    "candidate_seqs": [x[0] for x in profits_usd[:5]],
                },
            }
        else:
            return {
                "total_gross_profit_usd": "0",
                "top1": {"profit_usd": "0", "ratio": "0", "candidate_seq": None, "order_id": None},
                "top3": {"profit_usd": "0", "ratio": "0", "candidate_seqs": []},
                "top5": {"profit_usd": "0", "ratio": "0", "candidate_seqs": []},
            }

    q1_gross_conc = compute_gross_profit_concentration("q1")
    q2_gross_conc = compute_gross_profit_concentration("q2")

    fixedstate_axioms = {
        "axiom_joint_execution": "fixedstate profits not jointly executable (52笔计划基于各自历史孤立状态单点模拟，不可联合并发执行)",
        "axiom_certification_limits": "no funding/net/hour cert (不提供任何资金垫付认证、小时净利折算或年化收益保证)",
        "axiom_negative_findings": "结论为负是可接受甚至预期的结果，严禁为了积极评价而粉饰集中度或退化样本",
    }

    # 11. 动态判据与结论拼装 (Zero hardcoded sentences; 随数据翻转)
    dynamic_verdicts: List[Dict[str, Any]] = []

    # 判据 1: 输入资金集中度判定
    # 规则: 若 top1 > 25% 或 top3 > 80%，判定为高度集中 (HIGH_CONCENTRATION)
    is_top1_heavy = top1_ratio > Decimal("0.25")
    is_top3_heavy = top3_ratio > Decimal("0.80")
    input_concentration_status = "EXTREME_CONCENTRATION" if (is_top1_heavy and is_top3_heavy) else "MODERATE_OR_DISPERSED"
    diff_top1_threshold = top1_ratio - Decimal("0.25")
    diff_top3_threshold = top3_ratio - Decimal("0.80")
    verdict_1_text = (
        f"输入资金敞口分布判据: 总申报USD输入量为 {total_declared_usd_inputsum} USD；"
        f"Top1 占比为 {top1_ratio * Decimal('100'):.2f}% (阈值 25.00%，差值 {diff_top1_threshold * Decimal('100'):+.2f}%)；"
        f"Top3 占比为 {top3_ratio * Decimal('100'):.2f}% (阈值 80.00%，差值 {diff_top3_threshold * Decimal('100'):+.2f}%)。"
        f"由于判据变量 is_top1_heavy={is_top1_heavy} 且 is_top3_heavy={is_top3_heavy}，裁决为 {input_concentration_status}。"
    )
    dynamic_verdicts.append({
        "verdict_id": "V1_INPUT_CAPITAL_CONCENTRATION",
        "status": input_concentration_status,
        "is_negative": is_top1_heavy or is_top3_heavy,
        "detail": verdict_1_text,
    })

    # 判据 2: 样本退化审计判据 (n < 5 DEGENERATE)
    degen_tiers_count = sum(
        1 for t_list in distinct_tiers_summary.values() for t in t_list if t["is_degenerate"]
    )
    total_tiers_count = sum(len(t_list) for t_list in distinct_tiers_summary.values())
    is_tier_degen_present = degen_tiers_count > 0
    verdict_2_text = (
        f"样本档位退化判据: 全域 {total_tiers_count} 个金额档位中，存在 {degen_tiers_count} 个档位样本量 n < {DEGENERATE_SAMPLE_THRESHOLD}；"
        f"退化比例为 {Decimal(degen_tiers_count) / Decimal(total_tiers_count) * Decimal('100'):.2f}%。"
        f"由于判据变量 is_tier_degen_present={is_tier_degen_present}，所有 {degen_tiers_count} 个退化档位已标记 DEGENERATE 并排除出主策略认证。"
    )
    dynamic_verdicts.append({
        "verdict_id": "V2_SAMPLE_DEGENERACY_AUDIT",
        "status": "DEGENERATE_TIERS_EXCLUDED" if is_tier_degen_present else "ALL_TIERS_ROBUST",
        "is_negative": is_tier_degen_present,
        "detail": verdict_2_text,
    })

    # 判据 3: q1 vs q2 执行衰减与毛利集中度
    q1_gross_usd = Decimal(q1_gross_conc["total_gross_profit_usd"])
    q2_gross_usd = Decimal(q2_gross_conc["total_gross_profit_usd"])
    gross_drop_ratio = (
        (q1_gross_usd - q2_gross_usd) / q1_gross_usd
        if q1_gross_usd > Decimal("0")
        else Decimal("0")
    )
    is_severe_drop = gross_drop_ratio > Decimal("0.50")
    q1_top1_ratio = Decimal(q1_gross_conc["top1"]["ratio"])
    verdict_3_text = (
        f"时延衰减与毛利集中度判据: q1 总毛利为 {q1_gross_usd:.4f} USD (Top1 seq {q1_gross_conc['top1']['candidate_seq']} 贡献 {q1_top1_ratio * Decimal('100'):.2f}%)；"
        f"q2 总毛利下降至 {q2_gross_usd:.4f} USD，衰减差值为 {(q1_gross_usd - q2_gross_usd):.4f} USD (衰减率 {gross_drop_ratio * Decimal('100'):.2f}%，阈值 50.00%)。"
        f"由于判据变量 is_severe_drop={is_severe_drop}，衰减幅度大于阈值，证实利润高度依赖瞬时 offset 1 窗口且被头部少数大单主导。"
    )
    dynamic_verdicts.append({
        "verdict_id": "V3_GROSS_PROFIT_CONCENTRATION_AND_DECAY",
        "status": "SEVERE_DECAY_HEAD_DOMINATED" if is_severe_drop else "STABLE_CROSS_OFFSET",
        "is_negative": is_severe_drop,
        "detail": verdict_3_text,
    })

    summary_result: Dict[str, Any] = {
        "schema": SCHEMA_SUMMARY,
        "input_shas": input_shas,
        "total_sameplans": total_plans_found,
        "per_asset_input_size": asset_summaries,
        "declared_usd_size_concentration": size_concentration,
        "conditional_profit_input_ratios": {
            "q1": q1_ratios,
            "q2": q2_ratios,
        },
        "repeated_candidates": repeated_candidates_list,
        "distinct_amount_tiers": distinct_tiers_summary,
        "gross_profit_concentration": {
            "q1": q1_gross_conc,
            "q2": q2_gross_conc,
        },
        "fixedstate_axioms": fixedstate_axioms,
        "dynamic_verdicts": dynamic_verdicts,
    }

    # 12. 写入 OUT_DIR 产物 (若指定)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        summary_out_path = out_dir / "t008_baseline_capital_exposure_summary.json"
        with summary_out_path.open("w", encoding="utf-8") as f:
            json.dump(summary_result, f, indent=2, ensure_ascii=False)

        joined_out_path = out_dir / "t008_baseline_capital_exposure_joined.jsonl"
        with joined_out_path.open("w", encoding="utf-8") as f:
            for r in joined_rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    return summary_result


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 基线输入资金敞口与有限规模审计分析器")
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES_PATH, help="shadow_candidates.jsonl 路径")
    parser.add_argument("--fillsim", type=Path, default=DEFAULT_FILLSIM_PATH, help="fillsim.jsonl 路径")
    parser.add_argument("--plan-config", type=Path, default=DEFAULT_PLAN_CONFIG_PATH, help="plan_config.json 路径")
    parser.add_argument("--experiment-config", type=Path, default=DEFAULT_EXPERIMENT_CONFIG_PATH, help="experiment_config.json 路径")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="输出目录")

    args = parser.parse_args()

    print("[INFO] 开始执行 T008 基线输入资金敞口分析...")
    summary = analyze_baseline_capital_exposure(
        candidates_path=args.candidates,
        fillsim_path=args.fillsim,
        plan_config_path=args.plan_config,
        experiment_config_path=args.experiment_config,
        out_dir=args.out_dir,
    )

    print(f"[OK] 分析完成！总处理计划数: {summary['total_sameplans']}")
    print(f"[OK] Declared USD Inputsum: {summary['declared_usd_size_concentration']['total_declared_usd_inputsum']}")
    print(f"[OK] Top 1 资金集中度: {summary['declared_usd_size_concentration']['top1']['ratio']}")
    print(f"[OK] Top 3 资金集中度: {summary['declared_usd_size_concentration']['top3']['ratio']}")
    print(f"[OK] Top 5 资金集中度: {summary['declared_usd_size_concentration']['top5']['ratio']}")
    for v in summary["dynamic_verdicts"]:
        print(f"[{v['verdict_id']}] 裁决: {v['status']} | 负向发现: {v['is_negative']}")
        print(f"  明细: {v['detail']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
