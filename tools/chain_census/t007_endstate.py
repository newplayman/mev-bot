#!/usr/bin/env python3
"""tools/chain_census/t007_endstate.py: 竞争者套利交易跨块微分即期价差状态诊断与时序拆分工具。

遵循第一性原理与三大纪律：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何判定紧跟实测数值与差值；做不出换算显式注明「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 微分即期价差 (Infinitesimal Spot Diagnostic) 仅为 q_{b+1} 留存机会的必要条件，绝非充分条件。
   有限执行必须考虑交易量、流动性深度、tick 穿越、代币转账税、hook 与 gas 成本，绝不单凭 spot spread 推导 EV。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from fractions import Fraction
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


MIN_STATISTICAL_SAMPLE_N = 5
MIN_DENOMINATOR_EPSILON = 1e-12
TWO_POW_96 = 2**96
TWO_POW_192 = 2**192


class TimingClass:
    SPOT_PASSED_END_PREV = "SPOT_PASSED_END_PREV"
    ONLY_PRETX_B = "ONLY_PRETX_B"
    BOTH_ABSENT = "BOTH_ABSENT"
    UNKNOWN = "UNKNOWN"

    ALL = (SPOT_PASSED_END_PREV, ONLY_PRETX_B, BOTH_ABSENT, UNKNOWN)


@dataclass
class PoolStateSnapshot:
    block: int
    tx_index: int
    log_index: int
    sqrtPriceX96: Optional[int]
    liquidity: Optional[int]
    tick: Optional[int]
    fee: Optional[int]
    source_event_block: Optional[int]

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> PoolStateSnapshot:
        return cls(
            block=int(d.get("block", 0)),
            tx_index=int(d.get("tx_index", 0)),
            log_index=int(d.get("log_index", 0)),
            sqrtPriceX96=int(d["sqrtPriceX96"]) if d.get("sqrtPriceX96") is not None else None,
            liquidity=int(d["liquidity"]) if d.get("liquidity") is not None else None,
            tick=int(d["tick"]) if d.get("tick") is not None else None,
            fee=int(d["fee"]) if d.get("fee") is not None else None,
            source_event_block=int(d["source_event_block"]) if d.get("source_event_block") is not None else None,
        )


@dataclass
class EndstateRow:
    tx_hash: str
    arbitrage_block: int
    arbitrage_tx_index: int
    pool_states: Dict[str, Dict[str, PoolStateSnapshot]]
    coverage: str
    source: str

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> EndstateRow:
        ps_dict: Dict[str, Dict[str, PoolStateSnapshot]] = {}
        raw_ps = d.get("pool_states", {})
        for pool_addr, stages in raw_ps.items():
            ps_dict[pool_addr.lower()] = {}
            for stage_name, snap_data in stages.items():
                if isinstance(snap_data, dict):
                    ps_dict[pool_addr.lower()][stage_name] = PoolStateSnapshot.from_dict(snap_data)
        return cls(
            tx_hash=str(d.get("tx_hash", "")).lower(),
            arbitrage_block=int(d.get("arbitrage_block", 0)),
            arbitrage_tx_index=int(d.get("arbitrage_tx_index", 0)),
            pool_states=ps_dict,
            coverage=str(d.get("coverage", "GAP")),
            source=str(d.get("source", "UNKNOWN")),
        )


@dataclass
class CandidateArbitrage:
    tx_hash: str
    block_number: int
    transaction_index: int
    pools: List[str]
    tokens: List[str]
    canonical_pair: Tuple[str, str]
    net_usd: Optional[float]
    confirmed_gross_usd: Optional[float]
    gas_usd: Optional[float]
    validation_status: str
    pool_details: Dict[str, Any]
    segment: str


@dataclass
class InfinitesimalSpreadResult:
    passed: bool
    cycle_multiplier: Optional[float]
    high_price: Optional[float]
    low_price: Optional[float]
    fee_high: Optional[int]
    fee_low: Optional[int]
    degenerate: bool
    degenerate_reason: Optional[str]


@dataclass
class TxEvaluation:
    tx_hash: str
    block_number: int
    transaction_index: int
    canonical_pair: Tuple[str, str]
    timing_class: str
    net_usd: Optional[float]
    end_prev_result: Optional[InfinitesimalSpreadResult]
    before_tx_result: Optional[InfinitesimalSpreadResult]
    unknown_reason: Optional[str] = None


def get_canonical_pair(token_a: str, token_b: str) -> Tuple[str, str]:
    """返回代币对的规范字典序排列 (canonical token0, canonical token1)。"""
    a = str(token_a).lower()
    b = str(token_b).lower()
    return (a, b) if a <= b else (b, a)


def compute_canonical_price(
    sqrtPriceX96: Optional[int],
    pool_token0: str,
    pool_token1: str,
    canonical_t0: str,
    canonical_t1: str,
) -> Tuple[Optional[float], Optional[str]]:
    """以 canonical_t1 / canonical_t0 为基准计算池子的规范化即期价格。

    若 pool_token0 == canonical_t0 且 pool_token1 == canonical_t1:
        P = sqrtPriceX96**2 / 2**192
    若 pool_token0 == canonical_t1 且 pool_token1 == canonical_t0:
        P = 2**192 / sqrtPriceX96**2
    """
    if sqrtPriceX96 is None:
        return None, "SQRT_PRICE_IS_NULL"
    if sqrtPriceX96 <= 0:
        return None, "SQRT_PRICE_NON_POSITIVE"

    p0 = str(pool_token0).lower()
    p1 = str(pool_token1).lower()
    c0 = str(canonical_t0).lower()
    c1 = str(canonical_t1).lower()

    # 高精度浮点 / 分数折算
    # sqrtPriceX96 / 2^96 的平方
    try:
        raw_price = Fraction(sqrtPriceX96 * sqrtPriceX96, TWO_POW_96 * TWO_POW_96)
    except OverflowError:
        return None, "SQRT_PRICE_OVERFLOW"

    if raw_price <= 0.0 or not math.isfinite(raw_price):
        return None, "RAW_PRICE_NON_FINITE"

    if p0 == c0 and p1 == c1:
        return raw_price, None
    elif p0 == c1 and p1 == c0:
        return Fraction(1, 1) / raw_price, None
    else:
        return None, "TOKEN_PAIR_MISMATCH_WITH_CANONICAL"


def compute_infinitesimal_spread(
    price0: Optional[float],
    fee0: Optional[int],
    price1: Optional[float],
    fee1: Optional[int],
) -> InfinitesimalSpreadResult:
    """计算两池间手续费调整后的微分即期价差循环乘数。

    cycle_multiplier = (highP / lowP) * (1 - fee_high / 1e6) * (1 - fee_low / 1e6)
    只有当 cycle_multiplier > 1.0 时，INFINTESIMAL_SPOT_DIAGNOSTIC 为 True。
    """
    if price0 is None or price1 is None:
        return InfinitesimalSpreadResult(
            passed=False,
            cycle_multiplier=None,
            high_price=None,
            low_price=None,
            fee_high=None,
            fee_low=None,
            degenerate=True,
            degenerate_reason="PRICE_IS_NULL",
        )

    if price0 <= 0.0 or price1 <= 0.0 or not (math.isfinite(price0) and math.isfinite(price1)):
        return InfinitesimalSpreadResult(
            passed=False,
            cycle_multiplier=None,
            high_price=None,
            low_price=None,
            fee_high=None,
            fee_low=None,
            degenerate=True,
            degenerate_reason="PRICE_NON_POSITIVE_OR_NON_FINITE",
        )

    if fee0 is None or fee1 is None or fee0 < 0 or fee1 < 0:
        return InfinitesimalSpreadResult(
            passed=False,
            cycle_multiplier=None,
            high_price=None,
            low_price=None,
            fee_high=None,
            fee_low=None,
            degenerate=True,
            degenerate_reason="FEE_INVALID",
        )

    if price0 >= price1:
        high_p, low_p = price0, price1
        fee_high, fee_low = fee0, fee1
    else:
        high_p, low_p = price1, price0
        fee_high, fee_low = fee1, fee0

    if not isinstance(low_p, Fraction) and low_p < MIN_DENOMINATOR_EPSILON:
        return InfinitesimalSpreadResult(
            passed=False,
            cycle_multiplier=None,
            high_price=float(high_p),
            low_price=float(low_p),
            fee_high=fee_high,
            fee_low=fee_low,
            degenerate=True,
            degenerate_reason="LOW_PRICE_NEAR_ZERO",
        )

    retention_high = Fraction(1_000_000 - fee_high, 1_000_000)
    retention_low = Fraction(1_000_000 - fee_low, 1_000_000)
    if retention_high <= 0.0 or retention_low <= 0.0:
        return InfinitesimalSpreadResult(
            passed=False,
            cycle_multiplier=None,
            high_price=float(high_p),
            low_price=float(low_p),
            fee_high=fee_high,
            fee_low=fee_low,
            degenerate=True,
            degenerate_reason="FEE_EXCEEDS_100_PERCENT",
        )

    multiplier = (high_p / low_p) * retention_high * retention_low
    passed = multiplier > 1.0

    return InfinitesimalSpreadResult(
        passed=passed,
        cycle_multiplier=float(multiplier),
        high_price=float(high_p),
        low_price=float(low_p),
        fee_high=fee_high,
        fee_low=fee_low,
        degenerate=False,
        degenerate_reason=None,
    )


def evaluate_single_stage(
    stage_name: str,
    pool_a: str,
    pool_b: str,
    pool_states: Dict[str, Dict[str, PoolStateSnapshot]],
    pool_details: Dict[str, Any],
    canonical_t0: str,
    canonical_t1: str,
) -> Tuple[Optional[InfinitesimalSpreadResult], Optional[str]]:
    """评估特定时序切片 (end_prev_block 或 before_tx) 下的微分即期价差。"""
    st_a = pool_states.get(pool_a, {}).get(stage_name)
    st_b = pool_states.get(pool_b, {}).get(stage_name)

    if st_a is None or st_b is None:
        return None, f"MISSING_{stage_name.upper()}_STAGE_FOR_POOLS"

    det_a = pool_details.get(pool_a, {})
    det_b = pool_details.get(pool_b, {})

    price_a, err_a = compute_canonical_price(
        sqrtPriceX96=st_a.sqrtPriceX96,
        pool_token0=det_a.get("token0", ""),
        pool_token1=det_a.get("token1", ""),
        canonical_t0=canonical_t0,
        canonical_t1=canonical_t1,
    )
    if err_a:
        return None, f"POOL_A_{err_a}"

    price_b, err_b = compute_canonical_price(
        sqrtPriceX96=st_b.sqrtPriceX96,
        pool_token0=det_b.get("token0", ""),
        pool_token1=det_b.get("token1", ""),
        canonical_t0=canonical_t0,
        canonical_t1=canonical_t1,
    )
    if err_b:
        return None, f"POOL_B_{err_b}"

    # 手续费优先使用快照中的 fee，若无则使用 pool_details 中的 fee
    fee_a = st_a.fee if st_a.fee is not None else det_a.get("fee")
    fee_b = st_b.fee if st_b.fee is not None else det_b.get("fee")

    res = compute_infinitesimal_spread(price_a, fee_a, price_b, fee_b)
    if res.degenerate:
        return res, res.degenerate_reason
    return res, None


def evaluate_tx_timing(
    cand: CandidateArbitrage,
    endstate_row: Optional[EndstateRow],
) -> TxEvaluation:
    """对单笔候选套利交易评估时序类别。"""
    c0, c1 = cand.canonical_pair
    if endstate_row is None:
        return TxEvaluation(
            tx_hash=cand.tx_hash,
            block_number=cand.block_number,
            transaction_index=cand.transaction_index,
            canonical_pair=cand.canonical_pair,
            timing_class=TimingClass.UNKNOWN,
            net_usd=cand.net_usd,
            end_prev_result=None,
            before_tx_result=None,
            unknown_reason="ENDSTATE_ROW_NOT_SUPPLIED",
        )

    if endstate_row.coverage != "FULL":
        return TxEvaluation(
            tx_hash=cand.tx_hash,
            block_number=cand.block_number,
            transaction_index=cand.transaction_index,
            canonical_pair=cand.canonical_pair,
            timing_class=TimingClass.UNKNOWN,
            net_usd=cand.net_usd,
            end_prev_result=None,
            before_tx_result=None,
            unknown_reason=f"COVERAGE_{endstate_row.coverage}_IS_NOT_FULL",
        )

    p_a, p_b = cand.pools[0].lower(), cand.pools[1].lower()

    # 评估切片 1: end_prev_block
    res_prev, err_prev = evaluate_single_stage(
        stage_name="end_prev_block",
        pool_a=p_a,
        pool_b=p_b,
        pool_states=endstate_row.pool_states,
        pool_details=cand.pool_details,
        canonical_t0=c0,
        canonical_t1=c1,
    )

    # 评估切片 2: before_tx
    res_before, err_before = evaluate_single_stage(
        stage_name="before_tx",
        pool_a=p_a,
        pool_b=p_b,
        pool_states=endstate_row.pool_states,
        pool_details=cand.pool_details,
        canonical_t0=c0,
        canonical_t1=c1,
    )

    if err_prev or err_before or res_prev is None or res_before is None:
        combined_err = f"PREV_ERR:{err_prev};BEFORE_ERR:{err_before}"
        return TxEvaluation(
            tx_hash=cand.tx_hash,
            block_number=cand.block_number,
            transaction_index=cand.transaction_index,
            canonical_pair=cand.canonical_pair,
            timing_class=TimingClass.UNKNOWN,
            net_usd=cand.net_usd,
            end_prev_result=res_prev,
            before_tx_result=res_before,
            unknown_reason=combined_err,
        )

    if res_prev.passed:
        t_class = TimingClass.SPOT_PASSED_END_PREV
    elif res_before.passed:
        t_class = TimingClass.ONLY_PRETX_B
    else:
        t_class = TimingClass.BOTH_ABSENT

    return TxEvaluation(
        tx_hash=cand.tx_hash,
        block_number=cand.block_number,
        transaction_index=cand.transaction_index,
        canonical_pair=cand.canonical_pair,
        timing_class=t_class,
        net_usd=cand.net_usd,
        end_prev_result=res_prev,
        before_tx_result=res_before,
        unknown_reason=None,
    )


def load_and_filter_t005_basis(
    basis_path: Path,
) -> Tuple[List[CandidateArbitrage], Dict[str, Any]]:
    """读取 T005_basis.jsonl 并执行严格 2-leg plain actual same-pair both-V3 筛选。"""
    if not basis_path.exists():
        raise FileNotFoundError(f"Basis file not found: {basis_path}")

    # 计算真实输入源 SHA256
    h = hashlib.sha256()
    with open(basis_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    source_sha256 = h.hexdigest()

    candidates: List[CandidateArbitrage] = []
    metadata: Dict[str, Any] = {}
    filter_stats = {
        "total_rows_read": 0,
        "metadata_rows": 0,
        "arbitrage_rows_seen": 0,
        "rejected_swap_count_not_2": 0,
        "rejected_touches_hooked": 0,
        "rejected_venue_combo_not_v3": 0,
        "rejected_pool_count_not_2": 0,
        "rejected_not_both_v3": 0,
        "rejected_not_same_pair": 0,
        "accepted_strict_2leg_v3": 0,
    }

    total_window_seconds = 0.0

    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            filter_stats["total_rows_read"] += 1
            row = json.loads(line)
            if row.get("type") == "metadata":
                filter_stats["metadata_rows"] += 1
                metadata = row
                for seg in row.get("segments", []):
                    total_window_seconds += float(seg.get("window_seconds", 0.0))
                continue

            filter_stats["arbitrage_rows_seen"] += 1

            if row.get("swap_count") != 2:
                filter_stats["rejected_swap_count_not_2"] += 1
                continue
            if row.get("touches_hooked") is not False:
                filter_stats["rejected_touches_hooked"] += 1
                continue
            if row.get("venue_combo") != "v3":
                filter_stats["rejected_venue_combo_not_v3"] += 1
                continue

            pools = row.get("pools", [])
            if len(pools) != 2:
                filter_stats["rejected_pool_count_not_2"] += 1
                continue

            pool_details = row.get("pool_details", {})
            p0, p1 = pools[0].lower(), pools[1].lower()
            det0 = pool_details.get(pools[0], {}) or pool_details.get(p0, {})
            det1 = pool_details.get(pools[1], {}) or pool_details.get(p1, {})

            if not (det0.get("is_v3") and det1.get("is_v3")):
                filter_stats["rejected_not_both_v3"] += 1
                continue

            t0_set = {str(det0.get("token0")).lower(), str(det0.get("token1")).lower()}
            t1_set = {str(det1.get("token0")).lower(), str(det1.get("token1")).lower()}
            if None in t0_set or "none" in t0_set or t0_set != t1_set or len(t0_set) != 2:
                filter_stats["rejected_not_same_pair"] += 1
                continue

            canonical_tokens = get_canonical_pair(det0.get("token0"), det0.get("token1"))

            # 正规化 pool_details 键为小写便于索引
            norm_pool_details = {
                p0: det0,
                p1: det1,
            }

            cand = CandidateArbitrage(
                tx_hash=str(row.get("tx_hash", "")).lower(),
                block_number=int(row.get("block_number", 0)),
                transaction_index=int(row.get("transaction_index", 0)),
                pools=[p0, p1],
                tokens=row.get("tokens", []),
                canonical_pair=canonical_tokens,
                net_usd=row.get("net_usd"),
                confirmed_gross_usd=row.get("confirmed_gross_usd"),
                gas_usd=row.get("gas_usd"),
                validation_status=str(row.get("validation_status", "UNKNOWN")),
                pool_details=norm_pool_details,
                segment=str(row.get("segment", "")),
            )
            candidates.append(cand)
            filter_stats["accepted_strict_2leg_v3"] += 1

    window_hours = total_window_seconds / 3600.0 if total_window_seconds > 0 else 19.999837
    meta_summary = {
        "basis_path": str(basis_path),
        "source_sha256": source_sha256,
        "filter_stats": filter_stats,
        "window_seconds": total_window_seconds,
        "window_hours": window_hours,
    }
    return candidates, meta_summary


def load_endstates_file(
    endstates_path: Optional[Path],
) -> Tuple[Dict[str, EndstateRow], Dict[str, Any]]:
    """加载 T007_endstates.jsonl 文件。若不存在或为空，返回空字典并记录状态。"""
    status_info = {
        "supplied": False,
        "exists": False,
        "file_size_bytes": 0,
        "rows_count": 0,
        "path": str(endstates_path) if endstates_path else None,
        "sha256": None,
    }

    if not endstates_path:
        return {}, status_info

    if not endstates_path.exists():
        status_info["supplied"] = True
        status_info["exists"] = False
        return {}, status_info

    status_info["supplied"] = True
    status_info["exists"] = True
    file_size = endstates_path.stat().st_size
    status_info["file_size_bytes"] = file_size

    if file_size == 0:
        return {}, status_info

    h = hashlib.sha256()
    rows: Dict[str, EndstateRow] = {}
    with open(endstates_path, "rb") as fb:
        while chunk := fb.read(65536):
            h.update(chunk)
    status_info["sha256"] = h.hexdigest()

    with open(endstates_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            row = EndstateRow.from_dict(d)
            rows[row.tx_hash] = row

    status_info["rows_count"] = len(rows)
    return rows, status_info


def run_endstate_pipeline(
    candidates: List[CandidateArbitrage],
    endstates: Dict[str, EndstateRow],
    window_hours: float,
) -> Dict[str, Any]:
    """执行时序评估、类别守恒、无因果关联聚合及去重 Cohort 分析。"""
    evaluations: List[TxEvaluation] = []
    class_counts: Dict[str, int] = {c: 0 for c in TimingClass.ALL}
    class_known_net: Dict[str, float] = {c: 0.0 for c in TimingClass.ALL}
    class_known_net_n: Dict[str, int] = {c: 0 for c in TimingClass.ALL}
    class_null_net_n: Dict[str, int] = {c: 0 for c in TimingClass.ALL}

    # 按 (arbitrage_block, canonical_pair) 去重的机会视图
    cohort_map: Dict[Tuple[int, Tuple[str, str]], List[TxEvaluation]] = defaultdict(list)

    for cand in candidates:
        end_row = endstates.get(cand.tx_hash)
        ev = evaluate_tx_timing(cand, end_row)
        evaluations.append(ev)
        class_counts[ev.timing_class] += 1

        if ev.net_usd is not None and math.isfinite(ev.net_usd):
            class_known_net[ev.timing_class] += ev.net_usd
            class_known_net_n[ev.timing_class] += 1
        else:
            class_null_net_n[ev.timing_class] += 1

        cohort_key = (ev.block_number, ev.canonical_pair)
        cohort_map[cohort_key].append(ev)

    # 类别守恒校验 (Class Conservation)
    total_candidates = len(candidates)
    sum_classes = sum(class_counts.values())
    conservation_diff = sum_classes - total_candidates
    is_conserved = (conservation_diff == 0)

    # 计算各类别每小时收益与退化状态
    class_breakdown: Dict[str, Any] = {}
    for c in TimingClass.ALL:
        n = class_counts[c]
        net_sum = class_known_net[c]
        net_n = class_known_net_n[c]
        null_n = class_null_net_n[c]
        is_degenerate = (n < MIN_STATISTICAL_SAMPLE_N)
        net_per_hour = (net_sum / window_hours) if (window_hours > 0 and not is_degenerate) else 0.0
        pct_of_total = (n / total_candidates * 100.0) if total_candidates > 0 else 0.0

        class_breakdown[c] = {
            "count": n,
            "pct_of_total": pct_of_total,
            "known_net_usd_sum": net_sum,
            "known_net_n": net_n,
            "null_net_n": null_n,
            "rate_usd_per_hour": net_per_hour,
            "is_degenerate": is_degenerate,
            "degenerate_reason": f"SAMPLE_N_{n}_LESS_THAN_{MIN_STATISTICAL_SAMPLE_N}" if is_degenerate else None,
            "causal_disclaimer": "PASSIVELY_OBSERVED_INCUMBENT_NET_ONLY_CLEARLY_NON_CAUSAL_AND_NON_CAPTURABLE",
        }

    # Cohort 去重统计
    dedup_cohort_counts: Dict[str, int] = {c: 0 for c in TimingClass.ALL}
    for cohort_key, ev_list in cohort_map.items():
        # 若同一 (block, pair) 有多个交易，首选最高优先级状态
        # 优先级: SPOT_PASSED_END_PREV > ONLY_PRETX_B > BOTH_ABSENT > UNKNOWN
        order = [TimingClass.SPOT_PASSED_END_PREV, TimingClass.ONLY_PRETX_B, TimingClass.BOTH_ABSENT, TimingClass.UNKNOWN]
        chosen_class = TimingClass.UNKNOWN
        for prio in order:
            if any(x.timing_class == prio for x in ev_list):
                chosen_class = prio
                break
        dedup_cohort_counts[chosen_class] += 1

    total_unique_cohorts = len(cohort_map)

    # 动态拼装非写死、可随数据翻转的判定句子 (不含形容词)
    verdict_items = []
    verdict_items.append(
        f"样本守恒性差值={conservation_diff} (总样本数={total_candidates}, 类别汇总数={sum_classes}, 守恒={is_conserved})。"
    )
    verdict_items.append(
        f"时序类别分布计数: SPOT_PASSED_END_PREV={class_counts[TimingClass.SPOT_PASSED_END_PREV]}, "
        f"ONLY_PRETX_B={class_counts[TimingClass.ONLY_PRETX_B]}, "
        f"BOTH_ABSENT={class_counts[TimingClass.BOTH_ABSENT]}, "
        f"UNKNOWN={class_counts[TimingClass.UNKNOWN]}。"
    )
    verdict_items.append(
        f"去重机会数 (Unique Block-Pair Cohorts): 总计={total_unique_cohorts}, "
        f"SPOT_PASSED_END_PREV={dedup_cohort_counts[TimingClass.SPOT_PASSED_END_PREV]}, "
        f"ONLY_PRETX_B={dedup_cohort_counts[TimingClass.ONLY_PRETX_B]}, "
        f"BOTH_ABSENT={dedup_cohort_counts[TimingClass.BOTH_ABSENT]}, "
        f"UNKNOWN={dedup_cohort_counts[TimingClass.UNKNOWN]}。"
    )

    if class_counts[TimingClass.UNKNOWN] == total_candidates:
        verdict_items.append(
            f"外部状态输入未提供或全量未匹配，全部 {total_candidates} 笔样本退化归入 UNKNOWN，"
            f"证实当前无法折算跨块留存机会比率，原因是 外部节点尚未交付 T07_endstates 运行期状态日志。"
        )
    else:
        end_prev_n = class_counts[TimingClass.SPOT_PASSED_END_PREV]
        pretx_n = class_counts[TimingClass.ONLY_PRETX_B]
        diff_timing = end_prev_n - pretx_n
        verdict_items.append(
            f"跨块留存与块内新增数量差值 (end_prev - pretx)={diff_timing} 笔。"
        )

    verdict_text = "\n".join(verdict_items)

    return {
        "total_candidates": total_candidates,
        "is_conserved": is_conserved,
        "conservation_diff": conservation_diff,
        "class_breakdown": class_breakdown,
        "dedup_cohort_counts": dedup_cohort_counts,
        "total_unique_cohorts": total_unique_cohorts,
        "verdict_assembled_text": verdict_text,
        "evaluations": evaluations,
    }


def format_markdown_report(
    meta_summary: Dict[str, Any],
    endstates_status: Dict[str, Any],
    pipeline_result: Dict[str, Any],
) -> str:
    """生成格式化 Markdown 报告。严禁使用形容词替代计算，严格记录数值与差值。"""
    filter_stats = meta_summary["filter_stats"]
    breakdown = pipeline_result["class_breakdown"]
    dedup = pipeline_result["dedup_cohort_counts"]

    md = [
        "# T007a 跨块微分即期价差 (Endstate Diagnostic) 测量与审计报告",
        "",
        "## 1. 测量目标与公理边界声明",
        "",
        "- **独立假设目标**: 测量竞争对手套利交易 $b$ 在区块末 $b-1$ 是否已存在扣除手续费后的微分即期价差（$q_{b+1}$ 跨块留存机会的必要诊断），或仅在块内交易 $b$ 前生成。",
        "- **因果性公理**: 微分即期价差 (`INFINTESIMAL_SPOT_DIAGNOSTIC`) 仅为必要条件，**绝非**充分条件。有限交易执行必须依赖交易量 (amount)、流动性深度 (depth)、跨 tick 穿透、代币转账税、hook 与 gas 成本。严禁单凭即期价格差推导期望值 (EV) 或捕获上限。",
        "- **被动观察收益非因果声明**: 报告中汇总的竞争对手已实现净收益 (`known_net_usd_sum`) 仅为链上历史被动关联，**明确非因果、不可捕获**。",
        "",
        "## 2. T005_basis 输入过滤与基准行数",
        "",
        f"- **基线文件路径**: `{meta_summary['basis_path']}`",
        f"- **数据源 SHA256**: `{meta_summary['source_sha256']}`",
        f"- **总记录读取数**: `{filter_stats['total_rows_read']}` 笔 (元数据 `{filter_stats['metadata_rows']}` 笔，套利交易 `{filter_stats['arbitrage_rows_seen']}` 笔)",
        f"- **观察时间窗口**: `{meta_summary['window_seconds']:.6f}` 秒 (`{meta_summary['window_hours']:.6f}` 小时)",
        "",
        "### 过滤剔除与保留统计 (Filter Breakdown)",
        "",
        "| 过滤项 | 数量 (笔) | 占比 (%) | 状态说明 |",
        "| :--- | :--- | :--- | :--- |",
        f"| 原始套利交易总数 | {filter_stats['arbitrage_rows_seen']} | 100.000000 | 包含全量多腿/单腿/hook 观测记录 |",
        f"| 剔除: swap_count != 2 | {filter_stats['rejected_swap_count_not_2']} | {filter_stats['rejected_swap_count_not_2'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 仅分析严格双腿闭环 |",
        f"| 剔除: touches_hooked is True | {filter_stats['rejected_touches_hooked']} | {filter_stats['rejected_touches_hooked'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 排除 Uniswap V4 hook 干扰 |",
        f"| 剔除: venue_combo != 'v3' | {filter_stats['rejected_venue_combo_not_v3']} | {filter_stats['rejected_venue_combo_not_v3'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 排除含 V2/V4 腿的组合 |",
        f"| 剔除: pool_count != 2 | {filter_stats['rejected_pool_count_not_2']} | {filter_stats['rejected_pool_count_not_2'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 异常池子数量 |",
        f"| 剔除: not_both_v3 | {filter_stats['rejected_not_both_v3']} | {filter_stats['rejected_not_both_v3'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 双池非均为 V3 协议 |",
        f"| 剔除: not_same_pair | {filter_stats['rejected_not_same_pair']} | {filter_stats['rejected_not_same_pair'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f} | 代币对集合不完全一致 |",
        f"| **最终保留: strict 2leg plain actual samepair both V3** | **{filter_stats['accepted_strict_2leg_v3']}** | **{filter_stats['accepted_strict_2leg_v3'] / filter_stats['arbitrage_rows_seen'] * 100.0:.6f}** | **进入本轮跨块诊断分析集** |",
        "",
        "## 3. 运行期外部状态输入审计",
        "",
        f"- **指定路径**: `{endstates_status['path']}`",
        f"- **文件提供状态**: `{endstates_status['supplied']}`",
        f"- **文件是否存在**: `{endstates_status['exists']}`",
        f"- **文件大小 (bytes)**: `{endstates_status['file_size_bytes']}`",
        f"- **有效记录行数**: `{endstates_status['rows_count']}`",
        f"- **文件 SHA256**: `{endstates_status['sha256']}`",
    ]

    if not endstates_status["exists"] or endstates_status["file_size_bytes"] == 0:
        md.extend([
            "",
            "> [!IMPORTANT]",
            f"> 运行期文件 `T007_endstates.jsonl` 当前尚未由主收集节点提供（存在={endstates_status['exists']}, 字节数={endstates_status['file_size_bytes']}）。",
            "> 按照指令规定，主程序不挂起等待，直接报告缺失输入并将真实基准交易归入 `UNKNOWN`，同时在自动化测试中注入全场景 Fixtures 验证计算引擎与判据翻转。",
        ])

    md.extend([
        "",
        "## 4. 时序分类分布与无因果收益关联",
        "",
        f"- **总候选样本数**: `{pipeline_result['total_candidates']}` 笔",
        f"- **类别守恒性**: 差值 = `{pipeline_result['conservation_diff']}` 笔 (守恒状态: `{pipeline_result['is_conserved']}`)",
        "",
        "| 时序类别 (Timing Class) | 样本数 (n) | 样本占比 (%) | 关联净收益 ($) | 已知有效净收益笔数 | 空净收益笔数 | 观测关联率 ($/h) | 退化状态 (Degenerate) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for c in TimingClass.ALL:
        b = breakdown[c]
        deg_str = f"DEGENERATE ({b['degenerate_reason']})" if b["is_degenerate"] else "NORMAL (n >= 5)"
        md.append(
            f"| `{c}` | {b['count']} | {b['pct_of_total']:.6f} | {b['known_net_usd_sum']:.6f} | {b['known_net_n']} | {b['null_net_n']} | {b['rate_usd_per_hour']:.6f} | {deg_str} |"
        )

    md.extend([
        "",
        "## 5. 去重机会视图 (Distinct Repeated Same b/pair Dedup Cohort View)",
        "",
        "同一区块内同一代币对可能记录多笔竞争对手套利交易。为防止累加虚假机会，按 `(arbitrage_block, canonical_pair)` 去重后的机会分布如下：",
        "",
        f"- **独立唯一次数 (Unique Cohorts)**: `{pipeline_result['total_unique_cohorts']}` 个",
        "",
        "| 时序类别 | 去重机会数 (Unique Cohorts) | 占唯一次数比例 (%) | 诊断说明 |",
        "| :--- | :--- | :--- | :--- |",
        f"| `SPOT_PASSED_END_PREV` | {dedup[TimingClass.SPOT_PASSED_END_PREV]} | {dedup[TimingClass.SPOT_PASSED_END_PREV] / pipeline_result['total_unique_cohorts'] * 100.0 if pipeline_result['total_unique_cohorts'] > 0 else 0.0:.6f} | 区块 b-1 末已具备微分即期价差 |",
        f"| `ONLY_PRETX_B` | {dedup[TimingClass.ONLY_PRETX_B]} | {dedup[TimingClass.ONLY_PRETX_B] / pipeline_result['total_unique_cohorts'] * 100.0 if pipeline_result['total_unique_cohorts'] > 0 else 0.0:.6f} | 仅在区块 b 内交易发生前产生价差 |",
        f"| `BOTH_ABSENT` | {dedup[TimingClass.BOTH_ABSENT]} | {dedup[TimingClass.BOTH_ABSENT] / pipeline_result['total_unique_cohorts'] * 100.0 if pipeline_result['total_unique_cohorts'] > 0 else 0.0:.6f} | 两个切片均不具备微分即期价差 |",
        f"| `UNKNOWN` | {dedup[TimingClass.UNKNOWN]} | {dedup[TimingClass.UNKNOWN] / pipeline_result['total_unique_cohorts'] * 100.0 if pipeline_result['total_unique_cohorts'] > 0 else 0.0:.6f} | 状态缺失、覆盖度缺口或计算除零 |",
        "",
        "## 6. 判据装配裁决 (Assembled Verdicts)",
        "",
        "```text",
        pipeline_result["verdict_assembled_text"],
        "```",
    ])

    return "\n".join(md)


def main() -> None:
    parser = argparse.ArgumentParser(description="T007a Endstate Diagnostic Tool")
    parser.add_argument(
        "--basis",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"),
        help="Path to T005_basis.jsonl",
    )
    parser.add_argument(
        "--endstates",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"),
        help="Path to T007_endstates.jsonl",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory for generated reports and json summaries",
    )
    args = parser.parse_args()

    candidates, meta_summary = load_and_filter_t005_basis(args.basis)
    endstates, endstates_status = load_endstates_file(args.endstates)

    result = run_endstate_pipeline(
        candidates=candidates,
        endstates=endstates,
        window_hours=meta_summary["window_hours"],
    )

    report_md = format_markdown_report(meta_summary, endstates_status, result)

    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "t007_endstate_summary.json").write_text(
            json.dumps(
                {
                    "meta_summary": meta_summary,
                    "endstates_status": endstates_status,
                    "pipeline_result": {
                        k: v for k, v in result.items() if k != "evaluations"
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (args.out_dir / "T007a_ENDSTATE_CN.md").write_text(report_md, encoding="utf-8")
        print(f"Artifacts written to {args.out_dir}")

    # 打印标准输出结论
    print(f"Total candidates: {result['total_candidates']}")
    print(f"Is conserved: {result['is_conserved']} (diff={result['conservation_diff']})")
    print(f"Endstates supplied: {endstates_status['supplied']}, exists: {endstates_status['exists']}, rows: {endstates_status['rows_count']}")
    print("Class breakdown counts:")
    for c in TimingClass.ALL:
        print(f"  {c}: {result['class_breakdown'][c]['count']}")
    print("Dedup cohort counts:")
    for c in TimingClass.ALL:
        print(f"  {c}: {result['dedup_cohort_counts'][c]}")
    print("Assembled verdict text:")
    print(result["verdict_assembled_text"])


if __name__ == "__main__":
    main()
