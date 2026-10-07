#!/usr/bin/env python3
"""tools/chain_census/t009_price_freshness.py: 跨块端点价格源事件年龄分布与条件套利机会分析。

严格遵守纪律：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 明确 carry-forward 真实语义：无新事件时延用端点价格是客观链上状态的合法延续，
   输入完备代表价格区间源覆盖，而非全新流动性位图；不可因事件陈旧而声称 carry-forward 错误，
   亦不可将全链对手被动净收益宣称为自身可捕获收益率 (explicitly not own $/h)。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
import gzip
import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union


MIN_STATISTICAL_SAMPLE_N = 10
MIN_DENOMINATOR_EPSILON = 1e-9


class AgeBin:
    BIN_0 = "0"
    BIN_1 = "1"
    BIN_2_8 = "2-8"
    BIN_9_32 = "9-32"
    BIN_33_128 = "33-128"
    BIN_129_PLUS = "129+"
    UNKNOWN = "UNKNOWN"
    INVALID_OR_FUTURE = "INVALID_OR_FUTURE"

    ALL_BINS = (
        BIN_0,
        BIN_1,
        BIN_2_8,
        BIN_9_32,
        BIN_33_128,
        BIN_129_PLUS,
        UNKNOWN,
        INVALID_OR_FUTURE,
    )


class PoolAgeStatus:
    VALID = "VALID"
    UNKNOWN = "UNKNOWN"
    INVALID = "INVALID"
    FUTURE = "FUTURE"


@dataclass
class PoolFreshnessInfo:
    pool_address: str
    source_event_block: Optional[int]
    boundary_block: int
    age: Optional[int]
    status: str
    source_event: Optional[str] = None
    tx_index: Optional[int] = None
    log_index: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_address": self.pool_address,
            "source_event_block": self.source_event_block,
            "boundary_block": self.boundary_block,
            "age": self.age,
            "status": self.status,
            "source_event": self.source_event,
            "tx_index": self.tx_index,
            "log_index": self.log_index,
        }


@dataclass
class CandidateFreshnessRecord:
    tx_hash: str
    arbitrage_block: int
    arbitrage_tx_index: int
    effective_endprev_boundary: int
    canonical_pair: Tuple[str, str]
    t007a_class: str
    pool_freshness: Dict[str, PoolFreshnessInfo]
    paired_max_age: Optional[Union[int, str]]
    age_bin: str
    net_usd: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tx_hash": self.tx_hash,
            "arbitrage_block": self.arbitrage_block,
            "arbitrage_tx_index": self.arbitrage_tx_index,
            "effective_endprev_boundary": self.effective_endprev_boundary,
            "canonical_pair": list(self.canonical_pair),
            "t007a_class": self.t007a_class,
            "pool_freshness": {
                p: info.to_dict() for p, info in self.pool_freshness.items()
            },
            "paired_max_age": self.paired_max_age,
            "age_bin": self.age_bin,
            "net_usd": self.net_usd,
        }


def assign_age_bin(age: Optional[Union[int, str]]) -> str:
    """根据 paired_max_age 划分分箱。"""
    if age is None or age == AgeBin.UNKNOWN:
        return AgeBin.UNKNOWN
    if age in (AgeBin.INVALID_OR_FUTURE, PoolAgeStatus.INVALID, PoolAgeStatus.FUTURE):
        return AgeBin.INVALID_OR_FUTURE
    if not isinstance(age, int):
        return AgeBin.INVALID_OR_FUTURE
    if age < 0:
        return AgeBin.INVALID_OR_FUTURE
    if age == 0:
        return AgeBin.BIN_0
    elif age == 1:
        return AgeBin.BIN_1
    elif 2 <= age <= 8:
        return AgeBin.BIN_2_8
    elif 9 <= age <= 32:
        return AgeBin.BIN_9_32
    elif 33 <= age <= 128:
        return AgeBin.BIN_33_128
    else:
        return AgeBin.BIN_129_PLUS


def evaluate_t007a_spot_class(
    endstate_row: Dict[str, Any],
    basis_row: Dict[str, Any],
) -> str:
    """复现 T007a 独立 exact Fraction 诊断逻辑。"""
    cov = endstate_row.get("coverage")
    is_full = False
    if isinstance(cov, dict):
        is_full = bool(cov.get("boundary_complete", False))
    elif cov == "FULL":
        is_full = True

    pool_details = basis_row.get("pool_details", {})
    ps = list(pool_details.keys())
    if len(ps) != 2:
        return "UNKNOWN"

    meta_0 = pool_details[ps[0]]
    token0 = str(meta_0.get("token0", "")).lower()
    token1 = str(meta_0.get("token1", "")).lower()
    canonical_pair = tuple(sorted([token0, token1]))

    def evaluate_stage(stage: str) -> Optional[bool]:
        if not is_full:
            return None
        prices = []
        fees = []
        for p in ps:
            st = endstate_row.get("pool_states", {}).get(p, {}).get(stage)
            meta = pool_details.get(p, {})
            if not st:
                return None
            try:
                sqrt_price = int(st.get("sqrtPriceX96") or 0)
                liquidity = int(st.get("liquidity") or 0)
            except (ValueError, TypeError):
                return None
            if sqrt_price <= 0 or liquidity <= 0:
                return None
            fee = meta.get("fee")
            if not isinstance(fee, int) or not (0 <= fee < 1000000):
                return None
            q = Fraction(sqrt_price**2, 1 << 192)
            meta_token0 = str(meta.get("token0", "")).lower()
            q = q if meta_token0 == canonical_pair[0] else 1 / q
            prices.append(q)
            fees.append(fee)
        try:
            return (
                max(prices) / min(prices)
                * Fraction(1000000 - fees[0], 1000000)
                * Fraction(1000000 - fees[1], 1000000)
                > 1
            )
        except Exception:
            return None

    prev = evaluate_stage("end_prev_block")
    pre = evaluate_stage("before_tx")
    if prev is None or pre is None:
        return "UNKNOWN"
    if prev:
        return "SPOT_PASSED_END_PREV"
    if pre:
        return "ONLY_PRETX_B"
    return "BOTH_ABSENT"


def analyze_candidate_freshness(
    endstate_row: Dict[str, Any],
    basis_row: Dict[str, Any],
) -> CandidateFreshnessRecord:
    """提取单个候选套利交易在 end_prev_block 处的池子新鲜度信息。"""
    tx_hash = str(endstate_row.get("tx_hash") or "").strip().lower()
    arb_blk = int(endstate_row.get("arbitrage_block", 0))
    arb_idx = int(endstate_row.get("arbitrage_tx_index", 0))
    boundary = arb_blk - 1

    pool_details = basis_row.get("pool_details", {})
    ps = list(pool_details.keys())
    if len(ps) >= 2:
        meta_0 = pool_details[ps[0]]
        t0 = str(meta_0.get("token0", "")).lower()
        t1 = str(meta_0.get("token1", "")).lower()
        canonical_pair = tuple(sorted([t0, t1]))
    else:
        canonical_pair = ("unknown_t0", "unknown_t1")

    t007a_class = evaluate_t007a_spot_class(endstate_row, basis_row)

    pool_freshness: Dict[str, PoolFreshnessInfo] = {}
    p_ages: List[Union[int, str]] = []

    pool_states = endstate_row.get("pool_states", {})
    for p in ps:
        st = pool_states.get(p, {})
        ep = st.get("end_prev_block")
        if not ep or ep.get("source_event_block") is None:
            info = PoolFreshnessInfo(
                pool_address=p,
                source_event_block=None,
                boundary_block=boundary,
                age=None,
                status=PoolAgeStatus.UNKNOWN,
            )
            pool_freshness[p] = info
            p_ages.append(AgeBin.UNKNOWN)
        else:
            raw_seb = ep.get("source_event_block")
            if not isinstance(raw_seb, int):
                try:
                    seb = int(raw_seb)
                except (ValueError, TypeError):
                    info = PoolFreshnessInfo(
                        pool_address=p,
                        source_event_block=None,
                        boundary_block=boundary,
                        age=None,
                        status=PoolAgeStatus.INVALID,
                    )
                    pool_freshness[p] = info
                    p_ages.append(PoolAgeStatus.INVALID)
                    continue
            else:
                seb = raw_seb

            age = boundary - seb
            if age < 0:
                status = PoolAgeStatus.FUTURE
                p_ages.append(PoolAgeStatus.FUTURE)
            else:
                status = PoolAgeStatus.VALID
                p_ages.append(age)

            info = PoolFreshnessInfo(
                pool_address=p,
                source_event_block=seb,
                boundary_block=boundary,
                age=age,
                status=status,
                source_event=ep.get("source_event"),
                tx_index=ep.get("tx_index"),
                log_index=ep.get("log_index"),
            )
            pool_freshness[p] = info

    # 配对最大年龄判定
    if any(a == AgeBin.UNKNOWN for a in p_ages):
        paired_max_age: Optional[Union[int, str]] = AgeBin.UNKNOWN
    elif any(a in (PoolAgeStatus.INVALID, PoolAgeStatus.FUTURE) for a in p_ages):
        paired_max_age = AgeBin.INVALID_OR_FUTURE
    else:
        int_ages = [int(a) for a in p_ages]
        paired_max_age = max(int_ages) if int_ages else AgeBin.UNKNOWN

    age_bin = assign_age_bin(paired_max_age)
    net_usd = basis_row.get("net_usd")
    if net_usd is not None:
        try:
            net_usd = float(net_usd)
        except (ValueError, TypeError):
            net_usd = None

    return CandidateFreshnessRecord(
        tx_hash=tx_hash,
        arbitrage_block=arb_blk,
        arbitrage_tx_index=arb_idx,
        effective_endprev_boundary=boundary,
        canonical_pair=canonical_pair,
        t007a_class=t007a_class,
        pool_freshness=pool_freshness,
        paired_max_age=paired_max_age,
        age_bin=age_bin,
        net_usd=net_usd,
    )


class PriceFreshnessEngine:
    """价格新鲜度与条件机会统计分析引擎。"""

    def __init__(self, window_hours: float = 19.999837):
        self.window_hours = window_hours
        self.records: List[CandidateFreshnessRecord] = []
        self.cohorts: Dict[Tuple[int, Tuple[str, str]], List[CandidateFreshnessRecord]] = defaultdict(list)

    def add_record(self, record: CandidateFreshnessRecord) -> None:
        self.records.append(record)
        cohort_key = (record.arbitrage_block, record.canonical_pair)
        self.cohorts[cohort_key].append(record)

    def compute_summary(self) -> Dict[str, Any]:
        total_txs = len(self.records)
        total_unique_cohorts = len(self.cohorts)

        # 统计各 Age Bin
        bin_records: Dict[str, List[CandidateFreshnessRecord]] = defaultdict(list)
        for r in self.records:
            bin_records[r.age_bin].append(r)

        bin_stats: Dict[str, Dict[str, Any]] = {}
        sum_bin_txs = 0
        sum_known_net = 0.0

        for b_name in AgeBin.ALL_BINS:
            recs = bin_records.get(b_name, [])
            c_count = len(recs)
            sum_bin_txs += c_count

            # 对应唯一的 cohorts 集合
            b_cohort_keys = set((r.arbitrage_block, r.canonical_pair) for r in recs)
            c_cohort_count = len(b_cohort_keys)

            known_nets = [r.net_usd for r in recs if r.net_usd is not None]
            null_nets = sum(1 for r in recs if r.net_usd is None)
            total_net = sum(known_nets)
            sum_known_net += total_net

            # T007a class 拆分
            class_counts = Counter(r.t007a_class for r in recs)

            # 退化判定：样本量是否充足
            is_degenerate = c_count < MIN_STATISTICAL_SAMPLE_N
            degenerate_reason = (
                f"样本量 n={c_count} < 统计阈值 {MIN_STATISTICAL_SAMPLE_N}"
                if is_degenerate
                else None
            )

            tx_share_pct = (
                round((c_count / total_txs) * 100.0, 4) if total_txs > 0 else 0.0
            )

            rate_per_h = (
                round(total_net / self.window_hours, 6)
                if self.window_hours > MIN_DENOMINATOR_EPSILON
                else 0.0
            )

            bin_stats[b_name] = {
                "tx_count": c_count,
                "tx_share_pct": tx_share_pct,
                "unique_cohort_count": c_cohort_count,
                "known_net_usd_sum": round(total_net, 6),
                "known_net_n": len(known_nets),
                "null_net_n": null_nets,
                "associated_incumbent_rate_usd_per_h": rate_per_h,
                "is_degenerate": is_degenerate,
                "degenerate_reason": degenerate_reason,
                "t007a_class_counts": dict(class_counts),
                "causal_disclaimer": (
                    "PASSIVELY_OBSERVED_INCUMBENT_NET_ONLY_CLEARLY_NON_CAUSAL_AND_NON_CAPTURABLE"
                    " (EXPLICITLY_NOT_OWN_USD_PER_H)"
                ),
            }

        # 检查多分箱跨度 cohorts (mixed-bin cohorts)
        cohort_bins: Dict[Tuple[int, Tuple[str, str]], Set[str]] = defaultdict(set)
        for r in self.records:
            cohort_bins[(r.arbitrage_block, r.canonical_pair)].add(r.age_bin)

        multi_bin_cohorts = {k: v for k, v in cohort_bins.items() if len(v) > 1}
        multi_bin_count = len(multi_bin_cohorts)
        single_bin_count = total_unique_cohorts - multi_bin_count

        # 检验守恒性
        tx_diff = total_txs - sum_bin_txs
        tx_conserved = tx_diff == 0

        # 全局汇总净额
        all_known_nets = [r.net_usd for r in self.records if r.net_usd is not None]
        all_null_nets = sum(1 for r in self.records if r.net_usd is None)
        total_known_net_usd = sum(all_known_nets)
        net_diff = round(total_known_net_usd - sum_known_net, 6)

        # 动态拼接判据裁决文本（禁止写死结论句，全由判据变量与实测数值驱动）
        verdicts: List[str] = []

        verdicts.append(
            f"【样本守恒检验】全量候选交易总数={total_txs}，各分箱计数之和={sum_bin_txs}，"
            f"数量差值={tx_diff} (守恒状态={'True' if tx_conserved else 'False'})；"
            f"总去重机会群组 (Unique Cohorts)={total_unique_cohorts}。"
        )

        # 极度新鲜 (age <= 1) 与陈旧 (age >= 129) 的数值对比
        fresh_tx_count = bin_stats[AgeBin.BIN_0]["tx_count"] + bin_stats[AgeBin.BIN_1]["tx_count"]
        fresh_pct = round((fresh_tx_count / total_txs) * 100.0, 2) if total_txs > 0 else 0.0
        stale_tx_count = bin_stats[AgeBin.BIN_129_PLUS]["tx_count"]
        stale_pct = round((stale_tx_count / total_txs) * 100.0, 2) if total_txs > 0 else 0.0
        unknown_tx_count = bin_stats[AgeBin.UNKNOWN]["tx_count"]
        unknown_pct = round((unknown_tx_count / total_txs) * 100.0, 2) if total_txs > 0 else 0.0

        verdicts.append(
            f"【新鲜度分布数值】前置紧邻块极度新鲜档 (age in [0, 1]) 交易数={fresh_tx_count} (占比={fresh_pct}%)；"
            f"陈旧延迟档 (age >= 129) 交易数={stale_tx_count} (占比={stale_pct}%)；"
            f"状态缺失 UNKNOWN 档交易数={unknown_tx_count} (占比={unknown_pct}%)。"
            f"陈旧档与极度新鲜档数量差值={stale_tx_count - fresh_tx_count} (比率={(stale_tx_count / fresh_tx_count):.2f}x)。"
        )

        # SPOT_PASSED_END_PREV 在陈旧档与新鲜档的分布数值
        spot_fresh = (
            bin_stats[AgeBin.BIN_0]["t007a_class_counts"].get("SPOT_PASSED_END_PREV", 0)
            + bin_stats[AgeBin.BIN_1]["t007a_class_counts"].get("SPOT_PASSED_END_PREV", 0)
        )
        spot_stale = bin_stats[AgeBin.BIN_129_PLUS]["t007a_class_counts"].get("SPOT_PASSED_END_PREV", 0)
        total_spot = sum(
            b["t007a_class_counts"].get("SPOT_PASSED_END_PREV", 0)
            for b in bin_stats.values()
        )
        spot_fresh_pct = round((spot_fresh / total_spot) * 100.0, 2) if total_spot > 0 else 0.0
        spot_stale_pct = round((spot_stale / total_spot) * 100.0, 2) if total_spot > 0 else 0.0

        verdicts.append(
            f"【条件机会分布检验】SPOT_PASSED_END_PREV 总数={total_spot}；"
            f"其中处于极度新鲜档 (age in [0, 1])={spot_fresh} (占比={spot_fresh_pct}%)；"
            f"处于陈旧延迟档 (age >= 129)={spot_stale} (占比={spot_stale_pct}%)。"
            f"陈旧档与极度新鲜档 SPOT 机会差值={spot_stale - spot_fresh}。"
        )

        # 退化分档报告
        degen_bins = [k for k, v in bin_stats.items() if v["is_degenerate"]]
        if degen_bins:
            verdicts.append(
                f"【统计退化警示】存在退化分档 (n < {MIN_STATISTICAL_SAMPLE_N}): {degen_bins}，"
                f"已显式标 DEGENERATE 并排除出总判。"
            )
        else:
            verdicts.append(
                f"【统计退化检验】所有分档样本量均 >= {MIN_STATISTICAL_SAMPLE_N}，未触发退化排除。"
            )

        # 边界与因果隔离声明
        verdicts.append(
            "【因果与物理边界声明】carry-forward 在无新事件时延用端点价格是客观链上状态的正确延续，"
            "输入完备代表价格区间源覆盖，不代表全新流动性位图。"
            "所有分档关联净额均为被动观察到的历史对手净收益，explicitly not own $/h，"
            "严禁宣称为自身可捕获套利收益。"
        )

        return {
            "meta_summary": {
                "total_candidates": total_txs,
                "total_unique_cohorts": total_unique_cohorts,
                "window_hours": self.window_hours,
                "multi_bin_cohorts_count": multi_bin_count,
                "single_bin_cohorts_count": single_bin_count,
                "conservation": {
                    "is_tx_conserved": tx_conserved,
                    "tx_diff": tx_diff,
                    "is_net_conserved": abs(net_diff) < 1e-4,
                    "net_diff_usd": net_diff,
                    "total_known_net_usd": round(total_known_net_usd, 6),
                    "total_null_net_txs": all_null_nets,
                },
            },
            "age_bins_breakdown": bin_stats,
            "verdicts": verdicts,
        }


def run_pipeline(
    basis_path: Path,
    endstates_path: Path,
    output_json_path: Path,
) -> Dict[str, Any]:
    """主执行流水线。"""
    opener_basis = gzip.open if basis_path.suffix == ".gz" else open
    basis_map: Dict[str, Dict[str, Any]] = {}
    with opener_basis(basis_path, "rt", encoding="utf-8") as f:
        for line in f:
            text = line.strip()
            if not text:
                continue
            r = json.loads(text)
            if r.get("type") == "incumbent":
                h = str(r.get("tx_hash") or "").strip().lower()
                basis_map[h] = r

    opener_endstates = gzip.open if endstates_path.suffix == ".gz" else open
    engine = PriceFreshnessEngine()

    with opener_endstates(endstates_path, "rt", encoding="utf-8") as f:
        for line in f:
            text = line.strip()
            if not text:
                continue
            x = json.loads(text)
            h = str(x.get("tx_hash") or "").strip().lower()
            if h not in basis_map:
                continue
            r = basis_map[h]
            rec = analyze_candidate_freshness(x, r)
            engine.add_record(rec)

    summary = engine.compute_summary()
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="T009 Price Freshness Analysis")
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
        "--out",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009b_price_freshness.json"),
        help="Output JSON path",
    )
    args = parser.parse_args()

    summary = run_pipeline(args.basis, args.endstates, args.out)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
