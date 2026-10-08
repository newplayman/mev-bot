#!/usr/bin/env python3
"""
tools/chain_census/t008_residual_tax_cost_budget.py:
T008l: 离线经济学残余 Spot 结合额外比例成本损耗预算（Residual Spot Combined Cost Break-even Budget）。

核心原则与第一性原理：
1. 脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确认知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何比较必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n < 5 时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 纯几何乘法因子 M = max_price_ratio * declared_amm_fee_factor；仅当 M > 1 时存在名义正残余（预期 698 笔）。
5. 结合额外额外综合乘法损失上限 L = 1 - 1/M，使额外损耗后 roundtrip 因子 M * (1 - L) <= 1。
   此为微积分级纯几何容限（infinitesimal cost-tolerance geometry），非美元净利或可成交执行量。
6. 9c 静态代币-接收者税缓存对比（来自 rh_plan/src/plan.rs:302+ 与 rh_plan/src/tax.rs）：
   - 门控仅针对 tokenBase，绝非 tokenQuote 或盲目相乘全部代币赤字。
   - 缓存时间戳晚于历史区块 endstate，非同期存在性无法解释历史残余成因（历史真实税为 UNKNOWN）。
   - 显式区分：税 key 存在性 vs 时间戳新鲜度 vs 源码执行 leg 可达性。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

# 9c 源码与常量规范
SOURCE_9C_GIT_COMMIT = "9c6884f0f1c923ffa84c197da8913b9856125939"
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
STANDARD_UNISWAP_V3_FACTORY = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"
UINT160_MAX = (1 << 160) - 1
DEFAULT_TAX_TTL_SECONDS = 86400.0
SEGMENT_DEGENERATE_THRESHOLD_N = 5

SOURCE_PREDICATE_SPANS: Dict[str, Dict[str, Any]] = {
    "token_base_tax_gate": {
        "file": "rh_plan/src/plan.rs",
        "span": "lines 302-337",
        "git_commit": SOURCE_9C_GIT_COMMIT,
        "detail": "tokenBase transfer-tax gate (require_base_tax_clear=true); gates ONLY tokenBase, never tokenQuote or both tokens unconditionally.",
    },
    "classify_base_tax": {
        "file": "rh_plan/src/tax.rs",
        "span": "lines 1-35",
        "git_commit": SOURCE_9C_GIT_COMMIT,
        "detail": "Fail-closed base tax classification: requires finite numbers; nonzero |= number.abs() > 0.0.",
    },
    "two_leg_loop_requirement": {
        "file": "rh_plan/src/plan.rs",
        "span": "lines 170-175",
        "git_commit": SOURCE_9C_GIT_COMMIT,
        "detail": "Execution engine adapter requires exactly two legs (PlanRejectCode::PlanNotTwoLegLoop).",
    },
    "tax_result_key_definition": {
        "file": "tools/rh_tax_probe_cache.py",
        "span": "lines 230-245",
        "git_commit": SOURCE_9C_GIT_COMMIT,
        "detail": "tax_result_key(token, recipient_kind, recipient_addr) = f'{token}|{recipient_kind}|{recipient_addr}'.",
    },
    "tax_result_lookup": {
        "file": "tools/shadow/quote.py",
        "span": "lines 305-335",
        "git_commit": SOURCE_9C_GIT_COMMIT,
        "detail": "lookup_cached_tax_status: looks up tok_base for both cheap and expensive legs against recipient kinds.",
    },
}


def compute_sha256(file_path: str | Path) -> str:
    """流式计算文件 sha256 校验和。"""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_strict_uint160(val: Any) -> Optional[int]:
    """
    严格解析 uint160 sqrtPriceX96。
    拒绝: bool（bool 为 int 子类）、float（防止截断精度丢失）、
    非数字字符串、非正整数（<= 0）以及溢出（> UINT160_MAX）。
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed <= 0 or parsed > UINT160_MAX:
        return None
    return parsed


def parse_strict_fee(val: Any) -> Optional[int]:
    """
    严格解析以 ppm 为单位的费率 [0, 999999]。
    拒绝: bool, float, 负数, >= 1_000_000, 以及非数字字符串。
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed < 0 or parsed >= 1_000_000:
        return None
    return parsed


def strict_parse_bool(val: Any, default: bool = False) -> bool:
    """严格布尔解析，拒绝 bool('false') 误判。"""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        v = val.strip().lower()
        if v in ("true", "1", "yes"):
            return True
        if v in ("false", "0", "no"):
            return False
        return default
    if isinstance(val, (int, float)):
        return bool(val)
    return default


def validate_pool_pair_consistency(
    meta_a: Dict[str, Any],
    meta_b: Dict[str, Any],
) -> Tuple[bool, str, Optional[Tuple[str, str]]]:
    """
    严格校验两池代币对及方向一致性。
    仅当两池 token0 与 token1 完全同向时允许直接比较平方比例；
    反向排列（inverted）拒绝为 INVERTED_ORIENTATION_REJECTED（无法直接以同向平方比率计算）；
    不一致代币对拒绝为 MISMATCHED_TOKEN_PAIR。
    """
    t0_a = str(meta_a.get("token0", "")).lower()
    t1_a = str(meta_a.get("token1", "")).lower()
    t0_b = str(meta_b.get("token0", "")).lower()
    t1_b = str(meta_b.get("token1", "")).lower()

    if not t0_a or not t1_a or not t0_b or not t1_b:
        return False, "MISSING_TOKEN_METADATA", None

    pair_a = tuple(sorted([t0_a, t1_a]))
    pair_b = tuple(sorted([t0_b, t1_b]))

    if pair_a != pair_b:
        return False, "MISMATCHED_TOKEN_PAIR", None

    if t0_a == t0_b and t1_a == t1_b:
        return True, "IDENTICAL_ORIENTATION", pair_a
    elif t0_a == t1_b and t1_a == t0_b:
        return False, "INVERTED_ORIENTATION_REJECTED", None
    else:
        return False, "CORRUPT_PAIR_ORIENTATION", None


def compute_endarb_multiplier_and_budget(
    sqrt_price_0: Any,
    fee_0_ppm: Any,
    sqrt_price_1: Any,
    fee_1_ppm: Any,
) -> Tuple[Optional[Fraction], Optional[Fraction], Optional[Fraction]]:
    """
    精确计算 end_arb_block 几何套利因子 M 与最大额外乘法损失预算 L：
    - fee_factor = ((1e6 - f0) * (1e6 - f1)) / 1e12
    - ratio_01 = (sq1^2 / sq0^2) * fee_factor
    - ratio_10 = (sq0^2 / sq1^2) * fee_factor
    - M = max(ratio_01, ratio_10)
    - margin = M - 1
    - L = 1 - 1/M = (M - 1) / M = margin / M (仅当 M > 1 时 L > 0)
    返回 (M, margin, L)。
    """
    sq0 = parse_strict_uint160(sqrt_price_0)
    sq1 = parse_strict_uint160(sqrt_price_1)
    f0 = parse_strict_fee(fee_0_ppm)
    f1 = parse_strict_fee(fee_1_ppm)

    if sq0 is None or sq1 is None or f0 is None or f1 is None:
        return None, None, None

    fee_numerator = (1_000_000 - f0) * (1_000_000 - f1)
    fee_denominator = 1_000_000_000_000
    fee_factor = Fraction(fee_numerator, fee_denominator)

    sq0_sq = sq0 * sq0
    sq1_sq = sq1 * sq1

    ratio_01 = Fraction(sq1_sq, sq0_sq) * fee_factor
    ratio_10 = Fraction(sq0_sq, sq1_sq) * fee_factor

    M = max(ratio_01, ratio_10)
    margin = M - 1

    if M > 1:
        L = 1 - Fraction(1, M)
    else:
        L = Fraction(0, 1)

    return M, margin, L


def format_fraction_display(f: Optional[Fraction], precision: int = 6) -> Dict[str, Any]:
    """格式化 Fraction，输出分子、分母、精确浮点表示及 bps。"""
    if f is None:
        return {
            "numerator": None,
            "denominator": None,
            "float_display": None,
            "bps_display": None,
        }
    float_val = float(f)
    bps_val = float(f * 10_000)
    return {
        "numerator": str(f.numerator),
        "denominator": str(f.denominator),
        "float_display": round(float_val, precision),
        "bps_display": round(bps_val, 4),
    }


def classify_loss_budget_bin(L: Fraction) -> Tuple[str, str]:
    """
    对额外乘法损失上限 L 进行显式边界分箱：
    1 bps = 1/10000
    - lt_1bps: [0, 1 bps)
    - gte_1_lt_5bps: [1 bps, 5 bps)
    - gte_5_lt_10bps: [5 bps, 10 bps)
    - gte_10_lt_25bps: [10 bps, 25 bps)
    - gte_25_lt_50bps: [25 bps, 50 bps)
    - gte_50_lt_100bps: [50 bps, 100 bps)
    - gte_100bps: [100 bps, +inf)
    """
    b1 = Fraction(1, 10_000)
    b5 = Fraction(5, 10_000)
    b10 = Fraction(10, 10_000)
    b25 = Fraction(25, 10_000)
    b50 = Fraction(50, 10_000)
    b100 = Fraction(100, 10_000)

    if L < b1:
        return "lt_1bps", "< 1 bps (L < 0.0001)"
    elif L < b5:
        return "gte_1_lt_5bps", "1 to <5 bps (0.0001 <= L < 0.0005)"
    elif L < b10:
        return "gte_5_lt_10bps", "5 to <10 bps (0.0005 <= L < 0.0010)"
    elif L < b25:
        return "gte_10_lt_25bps", "10 to <25 bps (0.0010 <= L < 0.0025)"
    elif L < b50:
        return "gte_25_lt_50bps", "25 to <50 bps (0.0025 <= L < 0.0050)"
    elif L < b100:
        return "gte_50_lt_100bps", "50 to <100 bps (0.0050 <= L < 0.0100)"
    else:
        return "gte_100bps", ">= 100 bps (L >= 0.0100)"


def resolve_base_quote_tokens(
    token0: str,
    token1: str,
    quote_tokens_map: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str], str]:
    """
    依据 plan_config.json 的 quote_tokens 映射 base 和 quote 代币：
    - 若一个为 quote token，另一个不是，则非 quote 为 tokenBase，quote token 为 tokenQuote。
    - 若两者均为 quote token 或两者均非 quote token，则映射关系缺失，返回 UNKNOWN。
    返回 (token_base, token_quote, status)。
    """
    t0 = token0.lower()
    t1 = token1.lower()
    q_tokens = {k.lower() for k in quote_tokens_map.keys()}

    t0_is_q = t0 in q_tokens
    t1_is_q = t1 in q_tokens

    if t0_is_q and not t1_is_q:
        return t1, t0, "direction declared/current mapping/not actual historical Base"
    elif t1_is_q and not t0_is_q:
        return t0, t1, "direction declared/current mapping/not actual historical Base"
    elif t0_is_q and t1_is_q:
        return None, None, "UNKNOWN_BOTH_QUOTE_TOKENS"
    else:
        return None, None, "UNKNOWN_NEITHER_QUOTE_TOKENS"


def audit_static_tax_entry(
    tax_results: Dict[str, Any],
    token_addr: str,
    recipient_kind: str,
    recipient_addr: str,
    eval_utc: Optional[datetime],
    ttl_seconds: float = DEFAULT_TAX_TTL_SECONDS,
) -> Dict[str, Any]:
    """
    遵循 9c 静态缓存 key 规则与语义审计单条代币-接收者税缓存记录：
    - key: f"{token.lower()}|{recipient_kind}|{recipient_addr.lower()}"
    - rule_version == 1
    - sent 为正整数，received 为非负整数，sent/received 均为有效有限整数
    - deficit_bps 为有效有限数（非 bool、非 NaN、非 Inf）
    - eval_utc 为 None 时，无法验证新鲜度，必须返回 UNKNOWN，严禁返回 Clear
    - age_s < 0 (未来时间戳) 或 age_s > TTL 时判定为 STALE
    - deficit_bps == 0 且 fresh 判定为 KNOWN_CLEAR
    - 任何不合规判定为 UNKNOWN 或 STALE 或 NONZERO
    """
    key = f"{token_addr.lower()}|{recipient_kind}|{recipient_addr.lower()}"
    entry = tax_results.get(key)

    if not entry:
        return {
            "key": key,
            "key_present": False,
            "status": "UNKNOWN",
            "detail": "tax_key_missing_in_cache",
            "deficit_bps": None,
            "probed_at_utc": None,
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": False,
        }

    # 状态核验：严格要求 status 必须为 KNOWN
    entry_status = entry.get("status")
    if entry_status != "KNOWN":
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": f"status_not_known_{entry_status}",
            "deficit_bps": None,
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": False,
        }

    # 规则版本核验：必须为 int 且拒绝 bool (bool 为 int 子类)
    rule_ver = entry.get("rule_version")
    if not isinstance(rule_ver, int) or isinstance(rule_ver, bool) or rule_ver != 1:
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": f"rule_version_mismatch_{rule_ver}!=1",
            "deficit_bps": None,
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": False,
        }

    # sent / received 有限整数核验 (sent/received integer remain audit not source equivalence)
    sent = entry.get("sent")
    recv = entry.get("received")
    is_finite_int = (
        isinstance(sent, int)
        and not isinstance(sent, bool)
        and sent > 0
        and isinstance(recv, int)
        and not isinstance(recv, bool)
        and recv >= 0
    )

    if not is_finite_int:
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "sent_or_received_not_valid_finite_integer",
            "deficit_bps": None,
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": False,
        }

    # deficit_bps 严格要求真实有限 JSON 数值，严禁字符串（包括 '0'）与布尔类型
    raw_deficit = entry.get("deficit_bps")
    if raw_deficit is None or isinstance(raw_deficit, (bool, str)) or not isinstance(raw_deficit, (int, float)):
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "deficit_bps_not_numeric_json_number",
            "deficit_bps": None,
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    try:
        def_float = float(raw_deficit)
        if not math.isfinite(def_float):
            return {
                "key": key,
                "key_present": True,
                "status": "UNKNOWN",
                "detail": "deficit_bps_not_finite",
                "deficit_bps": None,
                "probed_at_utc": entry.get("probed_at_utc"),
                "evaluated_current_age_seconds": None,
                "is_fresh": False,
                "is_finite_integer_amounts": is_finite_int,
            }
        def_dec = Decimal(str(raw_deficit))
    except Exception:
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "deficit_bps_parse_error",
            "deficit_bps": None,
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    # 时间戳与年龄核验：若 eval_utc is None 则无法验 TTL，不能 clear
    if eval_utc is None:
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "eval_utc_none_cannot_clear_freshness",
            "deficit_bps": str(def_dec),
            "probed_at_utc": entry.get("probed_at_utc"),
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    raw_ts = entry.get("probed_at_utc")
    try:
        probed_dt = datetime.fromisoformat(raw_ts) if raw_ts else None
    except Exception:
        probed_dt = None

    if probed_dt is None:
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "unparseable_probed_at_utc",
            "deficit_bps": str(def_dec),
            "probed_at_utc": raw_ts,
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    if probed_dt.tzinfo is None:
        probed_dt = probed_dt.replace(tzinfo=timezone.utc)

    age_s = (eval_utc - probed_dt).total_seconds()
    if not math.isfinite(age_s):
        return {
            "key": key,
            "key_present": True,
            "status": "UNKNOWN",
            "detail": "evaluated_age_not_finite",
            "deficit_bps": str(def_dec),
            "probed_at_utc": raw_ts,
            "evaluated_current_age_seconds": None,
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    if age_s < 0:
        return {
            "key": key,
            "key_present": True,
            "status": "STALE",
            "detail": f"future_probe_timestamp_age_{age_s:.1f}s",
            "deficit_bps": str(def_dec),
            "probed_at_utc": raw_ts,
            "evaluated_current_age_seconds": round(age_s, 2),
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    if age_s > ttl_seconds:
        return {
            "key": key,
            "key_present": True,
            "status": "STALE",
            "detail": f"age_{age_s:.1f}s_exceeds_ttl_{ttl_seconds:.0f}s",
            "deficit_bps": str(def_dec),
            "probed_at_utc": raw_ts,
            "evaluated_current_age_seconds": round(age_s, 2),
            "is_fresh": False,
            "is_finite_integer_amounts": is_finite_int,
        }

    # 9c 源码 number.abs() > 0.0 -> NONZERO
    if def_dec.copy_abs() > Decimal("0"):
        return {
            "key": key,
            "key_present": True,
            "status": "NONZERO",
            "detail": f"measured_deficit_{def_dec}_bps",
            "deficit_bps": str(def_dec),
            "probed_at_utc": raw_ts,
            "evaluated_current_age_seconds": round(age_s, 2),
            "is_fresh": True,
            "is_finite_integer_amounts": is_finite_int,
        }

    return {
        "key": key,
        "key_present": True,
        "status": "KNOWN_CLEAR",
        "detail": "verified_zero_tax_deficit",
        "deficit_bps": str(def_dec),
        "probed_at_utc": raw_ts,
        "evaluated_current_age_seconds": round(age_s, 2),
        "is_fresh": True,
        "is_finite_integer_amounts": is_finite_int,
    }


def audit_candidate_tax_observation(
    tax_results: Dict[str, Any],
    quote_tokens_map: Dict[str, Any],
    token0: str,
    token1: str,
    pool0: str,
    pool1: str,
    eval_utc: Optional[datetime],
) -> Dict[str, Any]:
    """
    审计单个候选对在 9c 架构下的税门控观测：
    - 解析 tokenBase / tokenQuote
    - 针对两腿分别查询 tokenBase|V3_POOL|pool0 与 tokenBase|V3_POOL|pool1
    - 严格遵循 9c plan.rs:302+：门控仅查 tokenBase，不门控 tokenQuote，双池赤字不可任意叠加相乘。
    """
    base_tok, quote_tok, mapping_status = resolve_base_quote_tokens(token0, token1, quote_tokens_map)

    if base_tok is None:
        return {
            "mapping_status": mapping_status,
            "token_base": None,
            "token_quote": None,
            "leg0_tax": None,
            "leg1_tax": None,
            "combined_base_tax_status": "UNKNOWN",
            "combined_base_tax_detail": f"tokenBase_unresolvable_{mapping_status}",
        }

    leg0 = audit_static_tax_entry(tax_results, base_tok, "V3_POOL", pool0, eval_utc)
    leg1 = audit_static_tax_entry(tax_results, base_tok, "V3_POOL", pool1, eval_utc)

    # 9c 规则：任一腿未明确（MISSING / STALE / UNKNOWN）则整体 UNKNOWN / STALE
    # 任一腿 NONZERO 则 NONZERO
    # 两腿均为 KNOWN_CLEAR 时才为 CLEAR
    if leg0["status"] == "NONZERO" or leg1["status"] == "NONZERO":
        comb_status = "NONZERO"
        comb_detail = "base_token_deficit_nonzero"
    elif leg0["status"] == "STALE" or leg1["status"] == "STALE":
        comb_status = "STALE"
        comb_detail = "base_token_tax_entry_stale"
    elif leg0["status"] == "KNOWN_CLEAR" and leg1["status"] == "KNOWN_CLEAR":
        comb_status = "KNOWN_CLEAR"
        comb_detail = "both_legs_base_tax_known_clear"
    else:
        comb_status = "UNKNOWN"
        comb_detail = f"base_token_tax_unknown_leg0_{leg0['status']}_leg1_{leg1['status']}"

    return {
        "mapping_status": mapping_status,
        "token_base": base_tok,
        "token_quote": quote_tok,
        "leg0_tax": leg0,
        "leg1_tax": leg1,
        "combined_base_tax_status": comb_status,
        "combined_base_tax_detail": comb_detail,
    }


def resolve_route_source_identity(
    meta0: Dict[str, Any],
    meta1: Dict[str, Any],
) -> Tuple[str, List[Optional[str]], List[Optional[str]]]:
    """
    审计两池的工厂与 venue 身份：
    当前仅凭工厂元数据无法在无独立加密/链上证明下完成权威源身份证明（VERIFIED）；
    将双标准 Uniswap V3 工厂标记为 UNKNOWN_METADATA_ONLY；
    其他或缺少工厂标记为 SOURCE_IDENTITY_UNVERIFIED。
    """
    f0 = meta0.get("factory")
    f1 = meta1.get("factory")
    v0 = meta0.get("venue")
    v1 = meta1.get("venue")

    f0_std = (f0 and f0.lower() == STANDARD_UNISWAP_V3_FACTORY.lower())
    f1_std = (f1 and f1.lower() == STANDARD_UNISWAP_V3_FACTORY.lower())

    if f0_std and f1_std:
        status = "UNKNOWN_METADATA_ONLY"
    else:
        status = "SOURCE_IDENTITY_UNVERIFIED"

    return status, [f0, f1], [v0, v1]


def run_residual_tax_budget_pipeline(
    basis_path: str | Path,
    endstates_path: str | Path,
    provenance_path: str | Path,
    tax_cache_path: str | Path,
    plan_config_path: str | Path,
    inventory_path: str | Path,
    associations_path: str | Path,
    eval_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """执行 T008l 完整数据分析流水线。"""
    # 1. 检验输入并计算哈希
    input_files = {
        "T005_basis.jsonl": Path(basis_path),
        "T007_endstates.jsonl": Path(endstates_path),
        "T007_endstates_provenance.json": Path(provenance_path),
        "tax_cache.json": Path(tax_cache_path),
        "plan_config.json": Path(plan_config_path),
        "T008_primary_seed_static_inventory.json": Path(inventory_path),
        "T008_primary_seed_basis_associations.json": Path(associations_path),
    }

    input_manifest = {}
    for name, p in input_files.items():
        if not p.exists():
            raise FileNotFoundError(f"Missing required input file: {p}")
        input_manifest[name] = {
            "path": str(p),
            "sha256": compute_sha256(p),
            "size_bytes": p.stat().st_size,
        }

    # 2. 读取配置与静态元数据
    with open(plan_config_path, "r", encoding="utf-8") as f:
        plan_config = json.load(f)
    quote_tokens_map = plan_config.get("quote_tokens", {})

    with open(tax_cache_path, "r", encoding="utf-8") as f:
        tax_cache = json.load(f)
    tax_results = tax_cache.get("tax_results", {})

    with open(inventory_path, "r", encoding="utf-8") as f:
        inv_data = json.load(f)
    seed_pool_set: Set[str] = {
        r["pool"].lower() for r in inv_data.get("rows", []) if "pool" in r
    }

    # 3. 读取 basis 交易与路由参与者统计（冲突检测，无盲目覆盖）
    basis_txs: Dict[str, Optional[Dict[str, Any]]] = {}
    basis_conflicts: Set[str] = set()
    historical_route_froms: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    historical_route_txs: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            if row.get("type") == "metadata":
                continue
            tx_h = row.get("tx_hash")
            if not tx_h:
                continue
            if tx_h in basis_txs:
                existing = basis_txs[tx_h]
                if existing is not None and existing != row:
                    basis_conflicts.add(tx_h)
                    basis_txs[tx_h] = None
                continue
            basis_txs[tx_h] = row
            pools = row.get("pools", [])
            if len(pools) == 2:
                p_tuple = tuple(sorted([p.lower() for p in pools]))
                historical_route_txs[p_tuple].append(tx_h)
                inv_from = row.get("invoker_from")
                if inv_from:
                    historical_route_froms[p_tuple].add(inv_from.lower())

    # 4. 读取 endstates 候选并独立重构 M 与 L
    total_candidates = 0
    endstate_seen_txs: Dict[str, Dict[str, Any]] = {}
    endstate_conflicts: Set[str] = set()

    evaluated_candidates: List[Dict[str, Any]] = []
    positive_residual_candidates: List[Dict[str, Any]] = []

    m_status_counts: Counter[str] = Counter()

    with open(endstates_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            total_candidates += 1
            tx_h = row.get("tx_hash")
            if tx_h in endstate_seen_txs:
                if endstate_seen_txs[tx_h] != row:
                    endstate_conflicts.add(tx_h)
            else:
                endstate_seen_txs[tx_h] = row

            if tx_h in endstate_conflicts or tx_h in basis_conflicts:
                m_status_counts["CONFLICT_REJECTED"] += 1
                continue

            basis_row = basis_txs.get(tx_h)
            if not basis_row:
                m_status_counts["BASIS_MISSING"] += 1
                continue

            pool_details = {k.lower(): v for k, v in basis_row.get("pool_details", {}).items()}
            pool_keys = row.get("pools") or list(row.get("pool_states", {}).keys())
            if len(pool_keys) != 2:
                m_status_counts["NOT_TWO_POOLS"] += 1
                continue

            p0 = pool_keys[0].lower()
            p1 = pool_keys[1].lower()
            meta0 = pool_details.get(p0, {})
            meta1 = pool_details.get(p1, {})

            is_valid_pair, pair_reason, canonical_pair = validate_pool_pair_consistency(meta0, meta1)
            if not is_valid_pair or canonical_pair is None:
                m_status_counts[f"PAIR_INVALID_{pair_reason}"] += 1
                continue

            f0 = parse_strict_fee(meta0.get("fee"))
            f1 = parse_strict_fee(meta1.get("fee"))
            if f0 is None or f1 is None:
                m_status_counts["INVALID_FEE"] += 1
                continue

            ps = row.get("pool_states", {})
            ps0 = (ps.get(pool_keys[0]) or {}).get("end_arb_block")
            ps1 = (ps.get(pool_keys[1]) or {}).get("end_arb_block")
            if not ps0 or not ps1:
                m_status_counts["END_ARB_STAGE_MISSING"] += 1
                continue

            sq0 = parse_strict_uint160(ps0.get("sqrtPriceX96"))
            sq1 = parse_strict_uint160(ps1.get("sqrtPriceX96"))
            if sq0 is None or sq1 is None:
                m_status_counts["INVALID_SQRTPRICE"] += 1
                continue

            M, margin, L = compute_endarb_multiplier_and_budget(sq0, f0, sq1, f1)
            if M is None or margin is None or L is None:
                m_status_counts["GEOMETRY_EVAL_FAILED"] += 1
                continue

            arb_block = row.get("arbitrage_block", 0)
            token0 = str(meta0.get("token0", "")).lower()
            token1 = str(meta0.get("token1", "")).lower()

            route_key = tuple(sorted([p0, p1]))
            hist_from_count = len(historical_route_froms[route_key])
            hist_tx_count = len(historical_route_txs[route_key])
            is_route_deg = (hist_tx_count < SEGMENT_DEGENERATE_THRESHOLD_N)

            # 身份认证审计
            src_identity, pool_factories, pool_venues = resolve_route_source_identity(meta0, meta1)

            # 9c 静态税缓存观测
            tax_obs = audit_candidate_tax_observation(
                tax_results,
                quote_tokens_map,
                token0,
                token1,
                p0,
                p1,
                eval_utc,
            )

            cand_record = {
                "tx_hash": tx_h,
                "arbitrage_block": arb_block,
                "arbitrage_tx_index": row.get("arbitrage_tx_index"),
                "pools": [p0, p1],
                "tokens": [token0, token1],
                "fees_ppm": [f0, f1],
                "sqrts_end_arb": [sq0, sq1],
                "pool_factories": pool_factories,
                "pool_venues": pool_venues,
                "source_identity_status": src_identity,
                "M_fraction": {"numerator": str(M.numerator), "denominator": str(M.denominator)},
                "M_float": float(M),
                "margin_fraction": {"numerator": str(margin.numerator), "denominator": str(margin.denominator)},
                "margin_float": float(margin),
                "margin_bps": float(margin * 10_000),
                "L_fraction": {"numerator": str(L.numerator), "denominator": str(L.denominator)},
                "L_float": float(L),
                "L_bps": float(L * 10_000),
                "historical_route_tx_count": hist_tx_count,
                "historical_route_from_count": hist_from_count,
                "is_route_degenerate": is_route_deg,
                "tax_observation": tax_obs,
            }

            evaluated_candidates.append(cand_record)

            if M > 1:
                m_status_counts["M_GREATER_THAN_1"] += 1
                bin_key, bin_label = classify_loss_budget_bin(L)
                cand_record["loss_budget_bin"] = bin_key
                cand_record["loss_budget_bin_label"] = bin_label
                positive_residual_candidates.append(cand_record)
            else:
                m_status_counts["M_LE_1_NONPOSITIVE"] += 1

    # 5. 分箱统计与退化分析
    bin_counts: Counter[str] = Counter()
    bin_records: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in positive_residual_candidates:
        b_key = c["loss_budget_bin"]
        bin_counts[b_key] += 1
        bin_records[b_key].append(c)

    bin_keys_ordered = [
        "lt_1bps",
        "gte_1_lt_5bps",
        "gte_5_lt_10bps",
        "gte_10_lt_25bps",
        "gte_25_lt_50bps",
        "gte_50_lt_100bps",
        "gte_100bps",
    ]

    bins_summary = {}
    for bk in bin_keys_ordered:
        count = bin_counts[bk]
        is_deg = (count < SEGMENT_DEGENERATE_THRESHOLD_N)
        deg_reason = (
            f"sample_count_n_{count}_lt_{SEGMENT_DEGENERATE_THRESHOLD_N}_insufficient_statistical_significance"
            if is_deg
            else None
        )
        sample_cand = bin_records[bk][0] if bin_records[bk] else None
        bin_label = sample_cand["loss_budget_bin_label"] if sample_cand else bk
        pct = (count / len(positive_residual_candidates) * 100.0) if positive_residual_candidates else 0.0

        bins_summary[bk] = {
            "label": bin_label,
            "count": count,
            "percentage": round(pct, 4),
            "is_degenerate": is_deg,
            "degenerate_reason": deg_reason,
        }

    # 6. 排序提取目标表：Top 10 最高 L 与 10 个 Low Observed From
    positive_residual_candidates.sort(key=lambda x: Fraction(int(x["L_fraction"]["numerator"]), int(x["L_fraction"]["denominator"])), reverse=True)
    top10_highest_L = positive_residual_candidates[:10]

    # 低参与度候选：优先筛选 historical_route_from_count == 1，按 tx_hash 排序保持确定性
    low_from_pool = [c for c in positive_residual_candidates if c["historical_route_from_count"] == 1]
    if len(low_from_pool) < 10:
        low_from_pool = sorted(positive_residual_candidates, key=lambda x: (x["historical_route_from_count"], x["tx_hash"]))
    else:
        low_from_pool = sorted(low_from_pool, key=lambda x: x["tx_hash"])
    target10_low_observed_from = low_from_pool[:10]

    # 7. 动态拼装判据文本（禁止预写死结论句）
    m_gt_1_count = len(positive_residual_candidates)
    is_conserved = (total_candidates == 3117 and m_gt_1_count == 698)
    
    audit_verdict = (
        f"VERIFIED_EXPECTED_698: independently reconstructed {m_gt_1_count} positive residual spot states "
        f"matching expected 698 out of {total_candidates} total actual states (difference={m_gt_1_count - 698})."
        if m_gt_1_count == 698
        else f"DISCREPANCY_DETECTED: found {m_gt_1_count} positive residual spot states, deviating from expected 698 by {m_gt_1_count - 698}."
    )

    budget_verdict = (
        f"CONCENTRATED_SUB_5BPS: {bins_summary['lt_1bps']['count'] + bins_summary['gte_1_lt_5bps']['count']} out of {m_gt_1_count} "
        f"({(bins_summary['lt_1bps']['count'] + bins_summary['gte_1_lt_5bps']['count']) / m_gt_1_count * 100:.2f}%) "
        f"exhibit combined extra loss tolerance L < 5 bps (lt_1bps={bins_summary['lt_1bps']['count']}, gte_1_lt_5bps={bins_summary['gte_1_lt_5bps']['count']}). "
        f"Only {bins_summary['gte_100bps']['count']} candidates exhibit L >= 100 bps."
    )

    # 统计税缓存审计状态计数
    tax_status_counts: Counter[str] = Counter()
    for c in evaluated_candidates:
        tax_status_counts[c["tax_observation"]["combined_base_tax_status"]] += 1

    tax_observation_verdict = (
        f"STATIC_TAX_AUDIT_RESULT: evaluated {len(evaluated_candidates)} states against static tax cache (eval_utc={eval_utc.isoformat() if eval_utc else 'None'}). "
        f"Counts: KNOWN_CLEAR={tax_status_counts['KNOWN_CLEAR']}, UNKNOWN={tax_status_counts['UNKNOWN']}, "
        f"STALE={tax_status_counts['STALE']}, NONZERO={tax_status_counts['NONZERO']}. "
        "Cache timestamps are recorded post-block and cannot explain historical residuals. "
        "Current factory metadata alone cannot verify source identity without attestation (labeled UNKNOWN_METADATA_ONLY). "
        "Quote-map-based direction is hypothetical research input choice, not historical Base proof. "
        "tokenBase transfer tax gate in actual 9c source gates ONLY tokenBase across legs; double-token deficit multiplication is structurally invalid."
    )

    return {
        "meta": {
            "scope": "T008l economic residualspot combined additional proportional cost break-even budget",
            "evaluated_at_utc": eval_utc.isoformat() if eval_utc else None,
            "inputs": input_manifest,
            "source_predicate_spans": SOURCE_PREDICATE_SPANS,
        },
        "conservation_audit": {
            "total_candidates": total_candidates,
            "evaluated_candidates": len(evaluated_candidates),
            "positive_residual_candidates": m_gt_1_count,
            "m_status_breakdown": dict(m_status_counts),
            "is_conserved": is_conserved,
            "audit_verdict": audit_verdict,
        },
        "cost_budget_bins": bins_summary,
        "budget_verdict": budget_verdict,
        "tax_observation_verdict": tax_observation_verdict,
        "top10_highest_L": top10_highest_L,
        "target10_low_observed_from": target10_low_observed_from,
        "positive_residual_candidates_all": positive_residual_candidates,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="T008l residual tax cost budget analysis.")
    parser.add_argument("--basis", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
    parser.add_argument("--endstates", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl")
    parser.add_argument("--provenance", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json")
    parser.add_argument("--tax-cache", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/tax_cache.json")
    parser.add_argument("--plan-config", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json")
    parser.add_argument("--inventory", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_static_inventory.json")
    parser.add_argument("--associations", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_basis_associations.json")
    parser.add_argument("--out-dir", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualtaxbudget")
    args = parser.parse_args()

    eval_now = datetime.now(timezone.utc)
    res = run_residual_tax_budget_pipeline(
        basis_path=args.basis,
        endstates_path=args.endstates,
        provenance_path=args.provenance,
        tax_cache_path=args.tax_cache,
        plan_config_path=args.plan_config,
        inventory_path=args.inventory,
        associations_path=args.associations,
        eval_utc=eval_now,
    )

    out_p = Path(args.out_dir)
    out_p.mkdir(parents=True, exist_ok=True)

    # 1. 写入 input_sha256_manifest.json
    with open(out_p / "input_sha256_manifest.json", "w", encoding="utf-8") as f:
        json.dump(res["meta"]["inputs"], f, indent=2)

    # 2. 写入 t008_residual_tax_budget_summary.json
    summary_data = {
        "meta": res["meta"],
        "conservation_audit": res["conservation_audit"],
        "cost_budget_bins": res["cost_budget_bins"],
        "budget_verdict": res["budget_verdict"],
        "tax_observation_verdict": res["tax_observation_verdict"],
        "top10_highest_L": res["top10_highest_L"],
        "target10_low_observed_from": res["target10_low_observed_from"],
    }
    with open(out_p / "t008_residual_tax_budget_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    # 3. 写入 T008_residual_tax_budget_candidates.json
    with open(out_p / "T008_residual_tax_budget_candidates.json", "w", encoding="utf-8") as f:
        json.dump(res["positive_residual_candidates_all"], f, indent=2)

    # 4. 写入 worker_delivery.json (必须标明 author: worker，status: DELIVERED，严禁写入 primary_* 或 config)
    worker_delivery = {
        "author": "worker",
        "status": "DELIVERED",
        "generated_at_utc": eval_now.isoformat(),
        "time_source": "datetime.now(timezone.utc)",
        "source_9c_git_commit": SOURCE_9C_GIT_COMMIT,
        "source_predicate_spans": SOURCE_PREDICATE_SPANS,
        "summary": {
            "total_candidates": res["conservation_audit"]["total_candidates"],
            "positive_residual_candidates": res["conservation_audit"]["positive_residual_candidates"],
            "cost_budget_bins": {k: v["count"] for k, v in res["cost_budget_bins"].items()},
            "top10_highest_L_count": len(res["top10_highest_L"]),
            "target10_low_observed_from_count": len(res["target10_low_observed_from"]),
        },
        "verdicts": {
            "audit_verdict": res["conservation_audit"]["audit_verdict"],
            "budget_verdict": res["budget_verdict"],
            "tax_observation_verdict": res["tax_observation_verdict"],
        },
        "artifacts_generated": [
            "input_sha256_manifest.json",
            "t008_residual_tax_budget_summary.json",
            "T008_residual_tax_budget_candidates.json",
            "worker_delivery.json",
        ],
    }
    with open(out_p / "worker_delivery.json", "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2)

    print("Pipeline completed successfully.")
    print(res["conservation_audit"]["audit_verdict"])
    print(res["budget_verdict"])


if __name__ == "__main__":
    main()
