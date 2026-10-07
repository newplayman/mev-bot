#!/usr/bin/env python3
"""tools/chain_census/t006_qb_split.py: 套利交易触发时序严格拆分与类别重叠统计分析工具。

严格遵循三大禁令与第一性原理纪律：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何判定必须紧跟实测数值与差值；做不出换算显式注明「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 严格区分候选关联 (Candidate Association) 与因果证实 (Strict Causal Proof)。
   linked_episodes 中 direction_verified=False 仅为候选，绝不能冒充严格证实。
5. 竞争对手延迟实现 (competitor delayed realization) 绝非 end-qb 可执行 EV 的证明。
   全链总计 (如 $104.08/h) 绝不是可触达上限 (not an attainable bound without costs/capital/causality)。
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


MIN_STATISTICAL_SAMPLE_N = 10
MIN_DENOMINATOR_EPSILON = 1e-9


class TimingClass:
    SAME_BLOCK_LATER = "SAME_BLOCK_LATER"
    QB_PLUS1 = "QB_PLUS1"
    QB_PLUS2PLUS = "QB_PLUS2PLUS"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"

    ALL = (SAME_BLOCK_LATER, QB_PLUS1, QB_PLUS2PLUS, UNKNOWN, CONFLICT)


class CandidateCategory:
    CANDIDATE_EPISODE_ASSOCIATED = "CANDIDATE_EPISODE_ASSOCIATED"
    CANDIDATE_POOL_SWAP_ONLY = "CANDIDATE_POOL_SWAP_ONLY"
    NONE = "NONE"


@dataclass
class TriggerEvidence:
    tx_hash: str
    trigger_tx_hash: str
    trigger_block: int
    trigger_tx_index: int
    arbitrage_block: int
    arbitrage_tx_index: int
    direction_verified: bool
    pool_match_verified: bool
    evidence_level: str
    source: str


def parse_trigger_evidence_file(path: Optional[Path]) -> Dict[str, List[TriggerEvidence]]:
    """解析可选的 --trigger-evidence JSONL 证据文件。
    
    返回以 tx_hash (小写) 为键的证据列表映射。
    """
    evidence_map: Dict[str, List[TriggerEvidence]] = defaultdict(list)
    if not path or not path.exists():
        return evidence_map

    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            text = line.strip()
            if not text:
                continue
            try:
                data = json.loads(text)
            except Exception:
                continue

            tx_hash = str(data.get("tx_hash") or "").strip().lower()
            if not tx_hash:
                continue

            trig_hash = str(data.get("trigger_tx_hash") or "").strip().lower()
            trig_blk = data.get("trigger_block")
            trig_idx = data.get("trigger_tx_index")
            arb_blk = data.get("arbitrage_block")
            arb_idx = data.get("arbitrage_tx_index")
            dir_ver = bool(data.get("direction_verified", False))
            pool_ver = bool(data.get("pool_match_verified", False))
            ev_level = str(data.get("evidence_level") or "").strip()
            source = str(data.get("source") or "").strip()

            if trig_blk is None or trig_idx is None or arb_blk is None or arb_idx is None:
                continue

            try:
                ev = TriggerEvidence(
                    tx_hash=tx_hash,
                    trigger_tx_hash=trig_hash,
                    trigger_block=int(trig_blk),
                    trigger_tx_index=int(trig_idx),
                    arbitrage_block=int(arb_blk),
                    arbitrage_tx_index=int(arb_idx),
                    direction_verified=dir_ver,
                    pool_match_verified=pool_ver,
                    evidence_level=ev_level,
                    source=source,
                )
                evidence_map[tx_hash].append(ev)
            except (ValueError, TypeError):
                continue

    return evidence_map


def check_is_crossfee(pool_details: Optional[Dict[str, Any]]) -> bool:
    """判定是否为同一实际代币对在不同费用或场所间的跨池结构 (crossfee)。
    
    规则：在 pool_details 字典中，存在同一个代币对 (token0, token1 字典序排序小写)
    在 >= 2 个池中出现，且包含 >= 2 个不同的 venue 或 fee。
    """
    if not pool_details or not isinstance(pool_details, dict):
        return False

    details = [x for x in pool_details.values() if isinstance(x, dict)]
    pair_pools: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for x in details:
        t0 = x.get("token0")
        t1 = x.get("token1")
        if t0 and t1:
            pair_key = tuple(sorted([str(t0).lower(), str(t1).lower()]))
            pair_pools[pair_key].append(x)

    for pools in pair_pools.values():
        if len(pools) >= 2:
            venues = set(p.get("venue") for p in pools if p.get("venue"))
            fees = set(p.get("fee") for p in pools if p.get("fee") is not None)
            if len(venues) >= 2 or len(fees) >= 2:
                return True
    return False


def classify_tx_timing(
    row: Dict[str, Any],
    evidence_list: List[TriggerEvidence],
) -> Tuple[str, str, str]:
    """对单笔套利交易进行严格时序分类与候选分类。
    
    返回元组: (timing_class, unknown_reason, candidate_category)
    timing_class 必须为 TimingClass 中的严格枚举之一。
    """
    # 1. 优先检查外部显式证据
    if evidence_list:
        # 去重相同证据
        unique_evs = []
        seen_keys = set()
        for ev in evidence_list:
            key = (
                ev.trigger_tx_hash,
                ev.trigger_block,
                ev.trigger_tx_index,
                ev.arbitrage_block,
                ev.arbitrage_tx_index,
                ev.direction_verified,
                ev.pool_match_verified,
                ev.evidence_level,
            )
            if key not in seen_keys:
                seen_keys.add(key)
                unique_evs.append(ev)

        # 检查是否有多条相互冲突的证据
        if len(unique_evs) > 1:
            # 检查是否有实质冲突（不同 trigger block 或不同 trigger tx hash）
            trig_blocks = {ev.trigger_block for ev in unique_evs}
            trig_hashes = {ev.trigger_tx_hash for ev in unique_evs if ev.trigger_tx_hash}
            if len(trig_blocks) > 1 or len(trig_hashes) > 1:
                return (
                    TimingClass.CONFLICT,
                    f"CONFLICTING_TRIGGER_EVIDENCE: 多条证据指向不同触发源或区块 (blocks={sorted(trig_blocks)})",
                    CandidateCategory.NONE,
                )

        ev = unique_evs[0]

        # 候选标记维护
        cand_cat = CandidateCategory.NONE
        if ev.evidence_level == "PRECEDING_POOL_SWAP_ONLY":
            cand_cat = CandidateCategory.CANDIDATE_POOL_SWAP_ONLY
        elif not ev.direction_verified:
            cand_cat = CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED

        # 严格时序准入校验
        if not ev.trigger_tx_hash:
            return (TimingClass.UNKNOWN, "MISSING_TRIGGER_TX_HASH", cand_cat)
        if not ev.pool_match_verified:
            return (TimingClass.UNKNOWN, "POOL_MATCH_NOT_VERIFIED", cand_cat)
        if not ev.direction_verified:
            return (TimingClass.UNKNOWN, "DIRECTION_NOT_VERIFIED", cand_cat)
        if ev.evidence_level == "PRECEDING_POOL_SWAP_ONLY":
            return (
                TimingClass.UNKNOWN,
                "PRECEDING_POOL_SWAP_ONLY_NOT_CAUSAL_PROOF",
                cand_cat,
            )

        # 验证块序与延迟
        lag = ev.arbitrage_block - ev.trigger_block
        if lag < 0:
            return (
                TimingClass.CONFLICT,
                f"NEGATIVE_LAG_ARBITRAGE_BEFORE_TRIGGER (lag={lag})",
                cand_cat,
            )
        elif lag == 0:
            if ev.arbitrage_tx_index <= ev.trigger_tx_index:
                return (
                    TimingClass.UNKNOWN,
                    f"SAME_BLOCK_ORDERING_INVALID_ARBITRAGE_NOT_LATER (arb_idx={ev.arbitrage_tx_index} <= trig_idx={ev.trigger_tx_index})",
                    cand_cat,
                )
            return (TimingClass.SAME_BLOCK_LATER, "", cand_cat)
        elif lag == 1:
            return (TimingClass.QB_PLUS1, "", cand_cat)
        else:
            return (TimingClass.QB_PLUS2PLUS, "", cand_cat)

    # 2. 若无外部显式证据，退回检查 row['linked_episodes']
    episodes = row.get("linked_episodes") or []
    if episodes and isinstance(episodes, list) and len(episodes) > 0:
        has_verified_direction = False
        verified_lags = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            dv = ep.get("direction_verified", False)
            lag = ep.get("lag_blocks")
            if lag is None and "open_block" in ep and "close_block" in ep:
                try:
                    lag = int(ep["close_block"]) - int(ep["open_block"])
                except (ValueError, TypeError):
                    lag = None
            if dv is True:
                has_verified_direction = True
                if lag is not None:
                    verified_lags.append(int(lag))

        if has_verified_direction and verified_lags:
            min_lag = min(verified_lags)
            if min_lag < 0:
                return (
                    TimingClass.CONFLICT,
                    f"NEGATIVE_LAG_IN_EPISODE (min_lag={min_lag})",
                    CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED,
                )
            elif min_lag == 0:
                return (
                    TimingClass.SAME_BLOCK_LATER,
                    "",
                    CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED,
                )
            elif min_lag == 1:
                return (
                    TimingClass.QB_PLUS1,
                    "",
                    CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED,
                )
            else:
                return (
                    TimingClass.QB_PLUS2PLUS,
                    "",
                    CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED,
                )
        else:
            return (
                TimingClass.UNKNOWN,
                "DIRECTION_NOT_VERIFIED_EPISODE_CANDIDATE_ONLY",
                CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED,
            )

    return (TimingClass.UNKNOWN, "MISSING_TRIGGER_EVIDENCE", CandidateCategory.NONE)


@dataclass
class TimingBucketStats:
    timing_class: str
    tx_count: int = 0
    tx_share_pct: float = 0.0
    known_net_tx_count: int = 0
    unknown_net_tx_count: int = 0
    net_usd: float = 0.0
    net_usd_per_h: float = 0.0
    avg_net_usd_per_tx: Optional[float] = None
    is_degenerate: bool = False
    degeneracy_reason: str = ""

    def finalize(self, total_tx: int, total_hours: float) -> None:
        if total_tx > 0:
            self.tx_share_pct = round((self.tx_count / total_tx) * 100.0, 4)
        else:
            self.tx_share_pct = 0.0

        if total_hours > MIN_DENOMINATOR_EPSILON:
            self.net_usd_per_h = round(self.net_usd / total_hours, 6)
        else:
            self.net_usd_per_h = 0.0

        if self.known_net_tx_count > 0:
            self.avg_net_usd_per_tx = round(self.net_usd / self.known_net_tx_count, 6)
        else:
            self.avg_net_usd_per_tx = None

        if self.tx_count == 0:
            self.is_degenerate = True
            self.degeneracy_reason = f"DEGENERATE: 样本笔数 n=0，此档位无观测数据"
        elif self.tx_count < MIN_STATISTICAL_SAMPLE_N:
            self.is_degenerate = True
            self.degeneracy_reason = (
                f"DEGENERATE: 样本笔数 n={self.tx_count} < {MIN_STATISTICAL_SAMPLE_N}，统计代表性不足"
            )
        else:
            self.is_degenerate = False
            self.degeneracy_reason = "NORMAL"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timing_class": self.timing_class,
            "tx_count": self.tx_count,
            "tx_share_pct": self.tx_share_pct,
            "known_net_tx_count": self.known_net_tx_count,
            "unknown_net_tx_count": self.unknown_net_tx_count,
            "net_usd": round(self.net_usd, 6),
            "net_usd_per_h": self.net_usd_per_h,
            "avg_net_usd_per_tx": self.avg_net_usd_per_tx,
            "is_degenerate": self.is_degenerate,
            "degeneracy_reason": self.degeneracy_reason,
        }


@dataclass
class CategoryStats:
    name: str
    description: str
    tx_count: int = 0
    tx_share_pct: float = 0.0
    known_net_tx_count: int = 0
    unknown_net_tx_count: int = 0
    net_usd: float = 0.0
    net_usd_per_h: float = 0.0
    avg_net_usd_per_tx: Optional[float] = None
    is_degenerate: bool = False
    degeneracy_reason: str = ""

    def finalize(self, total_tx: int, total_hours: float) -> None:
        if total_tx > 0:
            self.tx_share_pct = round((self.tx_count / total_tx) * 100.0, 4)
        else:
            self.tx_share_pct = 0.0

        if total_hours > MIN_DENOMINATOR_EPSILON:
            self.net_usd_per_h = round(self.net_usd / total_hours, 6)
        else:
            self.net_usd_per_h = 0.0

        if self.known_net_tx_count > 0:
            self.avg_net_usd_per_tx = round(self.net_usd / self.known_net_tx_count, 6)
        else:
            self.avg_net_usd_per_tx = None

        if self.tx_count == 0:
            self.is_degenerate = True
            self.degeneracy_reason = f"DEGENERATE: 样本笔数 n=0"
        elif self.tx_count < MIN_STATISTICAL_SAMPLE_N:
            self.is_degenerate = True
            self.degeneracy_reason = (
                f"DEGENERATE: 样本笔数 n={self.tx_count} < {MIN_STATISTICAL_SAMPLE_N}"
            )
        else:
            self.is_degenerate = False
            self.degeneracy_reason = "NORMAL"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.name,
            "description": self.description,
            "tx_count": self.tx_count,
            "tx_share_pct": self.tx_share_pct,
            "known_net_tx_count": self.known_net_tx_count,
            "unknown_net_tx_count": self.unknown_net_tx_count,
            "net_usd": round(self.net_usd, 6),
            "net_usd_per_h": self.net_usd_per_h,
            "avg_net_usd_per_tx": self.avg_net_usd_per_tx,
            "is_degenerate": self.is_degenerate,
            "degeneracy_reason": self.degeneracy_reason,
        }


class QBSplitEngine:
    def __init__(
        self,
        trigger_evidence_map: Optional[Dict[str, List[TriggerEvidence]]] = None,
    ):
        self.evidence_map = trigger_evidence_map or {}
        self.metadata: Dict[str, Any] = {}
        self.total_window_seconds: float = 0.0
        self.total_window_hours: float = 0.0

        # 全局去重与累加
        self.seen_tx_hashes: Set[str] = set()
        self.duplicate_tx_count: int = 0
        self.total_valid_tx_count: int = 0
        self.total_known_net_count: int = 0
        self.total_unknown_net_count: int = 0
        self.total_net_usd: float = 0.0

        # 严格时序拆分
        self.timing_buckets: Dict[str, TimingBucketStats] = {
            c: TimingBucketStats(timing_class=c) for c in TimingClass.ALL
        }

        # 候选分类统计
        self.candidate_associated_tx_count: int = 0
        self.candidate_associated_known_net_count: int = 0
        self.candidate_associated_unknown_net_count: int = 0
        self.candidate_associated_net_usd: float = 0.0

        # 5 个边缘维度统计 (允许重叠)
        self.category_buckets: Dict[str, CategoryStats] = {
            "2legplain": CategoryStats("2legplain", "2腿且无Hook触碰 (swap_count == 2 and not touches_hooked)"),
            "3leg": CategoryStats("3leg", "3腿套利 (swap_count == 3)"),
            "hooked": CategoryStats("hooked", "触碰Uniswap v4 Hook池 (touches_hooked is True)"),
            "crossfee": CategoryStats("crossfee", "同实际代币对跨费率或跨场所池套利 (same token pair across different venues/fees)"),
            "whitelistoutside": CategoryStats("whitelistoutside", "含观察名单外代币/池 (not all_legs_in_watchlist)"),
        }

        # 重叠互斥网格分析 (用于验证总守恒)
        # grid key: leg_cat|hooked|watchlist|crossfee
        self.orthogonal_grid: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {"tx_count": 0, "known_net_count": 0, "unknown_net_count": 0, "net_usd": 0.0}
        )

        # 跨段跟踪
        self.segment_tx_counts: Dict[str, int] = defaultdict(int)

        # 逐笔记录输出缓存
        self.per_tx_records: List[Dict[str, Any]] = []

    def process_metadata(self, meta: Dict[str, Any]) -> None:
        self.metadata = meta
        win_s = 0.0
        if "total_window_seconds" in meta and meta["total_window_seconds"]:
            win_s = float(meta["total_window_seconds"])
        elif "segments" in meta and isinstance(meta["segments"], list):
            win_s = sum(float(s.get("window_seconds", 0.0)) for s in meta["segments"] if isinstance(s, dict))
        self.total_window_seconds = win_s
        self.total_window_hours = win_s / 3600.0 if win_s > 0 else 0.0

    def process_row(self, row: Dict[str, Any]) -> bool:
        row_type = row.get("type", "incumbent")
        if row_type == "metadata":
            self.process_metadata(row)
            return False

        # 校验准入状态：严格限定 CONFIRMED 与 CONFIRMED_SINK
        status = row.get("validation_status")
        if status not in ("CONFIRMED", "CONFIRMED_SINK"):
            return False

        tx_hash = str(row.get("tx_hash") or "").strip().lower()
        if not tx_hash:
            return False

        # 交易哈希去重：避免重复统计金额
        if tx_hash in self.seen_tx_hashes:
            self.duplicate_tx_count += 1
            return False
        self.seen_tx_hashes.add(tx_hash)

        seg = str(row.get("segment") or "unknown_seg")
        self.segment_tx_counts[seg] += 1

        net_val = row.get("net_usd")
        has_net = net_val is not None
        net_usd = float(net_val) if has_net else 0.0

        # 全局累加
        self.total_valid_tx_count += 1
        if has_net:
            self.total_known_net_count += 1
            self.total_net_usd += net_usd
        else:
            self.total_unknown_net_count += 1

        # 1. 严格时序与候选分类
        ev_list = self.evidence_map.get(tx_hash, [])
        timing_cat, unknown_reason, cand_cat = classify_tx_timing(row, ev_list)

        tb = self.timing_buckets[timing_cat]
        tb.tx_count += 1
        if has_net:
            tb.known_net_tx_count += 1
            tb.net_usd += net_usd
        else:
            tb.unknown_net_tx_count += 1

        # 候选关联记录 (严格分离)
        is_candidate_associated = (cand_cat != CandidateCategory.NONE)
        if is_candidate_associated:
            self.candidate_associated_tx_count += 1
            if has_net:
                self.candidate_associated_known_net_count += 1
                self.candidate_associated_net_usd += net_usd
            else:
                self.candidate_associated_unknown_net_count += 1

        # 2. 5 个重叠边缘分类
        swap_cnt = row.get("swap_count")
        touches_hooked = bool(row.get("touches_hooked", False))
        all_wl = bool(row.get("all_legs_in_watchlist", False))
        is_crossfee = check_is_crossfee(row.get("pool_details"))

        is_2leg_plain = (swap_cnt == 2 and not touches_hooked)
        is_3leg = (swap_cnt == 3)
        is_hooked = touches_hooked
        is_outside_wl = (not all_wl)

        def _update_cat(cat_key: str, match: bool) -> None:
            if not match:
                return
            b = self.category_buckets[cat_key]
            b.tx_count += 1
            if has_net:
                b.known_net_tx_count += 1
                b.net_usd += net_usd
            else:
                b.unknown_net_tx_count += 1

        _update_cat("2legplain", is_2leg_plain)
        _update_cat("3leg", is_3leg)
        _update_cat("hooked", is_hooked)
        _update_cat("crossfee", is_crossfee)
        _update_cat("whitelistoutside", is_outside_wl)

        # 3. 互斥正交网格累加
        leg_label = f"{swap_cnt}leg" if swap_cnt in (2, 3, 4) else "otherleg"
        hook_label = "hooked" if touches_hooked else "plain"
        wl_label = "in_wl" if all_wl else "outside_wl"
        cf_label = "crossfee" if is_crossfee else "non_crossfee"
        grid_key = f"{leg_label}|{hook_label}|{wl_label}|{cf_label}"

        g = self.orthogonal_grid[grid_key]
        g["tx_count"] += 1
        if has_net:
            g["known_net_count"] += 1
            g["net_usd"] += net_usd
        else:
            g["unknown_net_count"] += 1

        # 逐笔明细存储
        self.per_tx_records.append({
            "tx_hash": tx_hash,
            "block_number": row.get("block_number"),
            "transaction_index": row.get("transaction_index"),
            "segment": seg,
            "timing_class": timing_cat,
            "unknown_reason": unknown_reason,
            "candidate_category": cand_cat,
            "net_usd": round(net_usd, 6) if has_net else None,
            "swap_count": swap_cnt,
            "touches_hooked": touches_hooked,
            "is_crossfee": is_crossfee,
            "all_legs_in_watchlist": all_wl,
        })

        return True

    def finalize(self) -> Dict[str, Any]:
        """完成所有汇总计算、守恒性校验与动态结论拼装。"""
        # 1. 完成各时序与类别统计
        for tb in self.timing_buckets.values():
            tb.finalize(self.total_valid_tx_count, self.total_window_hours)

        for cb in self.category_buckets.values():
            cb.finalize(self.total_valid_tx_count, self.total_window_hours)

        # 2. 守恒性校验断言 (Conserved Totals Assertions)
        timing_sum_tx = sum(tb.tx_count for tb in self.timing_buckets.values())
        timing_sum_known = sum(tb.known_net_tx_count for tb in self.timing_buckets.values())
        timing_sum_unknown = sum(tb.unknown_net_tx_count for tb in self.timing_buckets.values())
        timing_sum_net = sum(tb.net_usd for tb in self.timing_buckets.values())

        grid_sum_tx = sum(g["tx_count"] for g in self.orthogonal_grid.values())
        grid_sum_known = sum(g["known_net_count"] for g in self.orthogonal_grid.values())
        grid_sum_unknown = sum(g["unknown_net_count"] for g in self.orthogonal_grid.values())
        grid_sum_net = sum(g["net_usd"] for g in self.orthogonal_grid.values())

        assert timing_sum_tx == self.total_valid_tx_count, f"Timing tx sum mismatch: {timing_sum_tx} != {self.total_valid_tx_count}"
        assert timing_sum_known == self.total_known_net_count, f"Timing known net count mismatch: {timing_sum_known} != {self.total_known_net_count}"
        assert timing_sum_unknown == self.total_unknown_net_count, f"Timing unknown net count mismatch: {timing_sum_unknown} != {self.total_unknown_net_count}"
        assert abs(timing_sum_net - self.total_net_usd) < 1e-5, f"Timing net USD sum mismatch: {timing_sum_net} vs {self.total_net_usd}"

        assert grid_sum_tx == self.total_valid_tx_count, f"Grid tx sum mismatch: {grid_sum_tx} != {self.total_valid_tx_count}"
        assert abs(grid_sum_net - self.total_net_usd) < 1e-5, f"Grid net USD sum mismatch: {grid_sum_net} vs {self.total_net_usd}"

        # 3. 候选关联速率与理论上限
        cand_rate = (
            round(self.candidate_associated_net_usd / self.total_window_hours, 6)
            if self.total_window_hours > MIN_DENOMINATOR_EPSILON
            else 0.0
        )
        total_rate = (
            round(self.total_net_usd / self.total_window_hours, 6)
            if self.total_window_hours > MIN_DENOMINATOR_EPSILON
            else 0.0
        )

        strict_qb1 = self.timing_buckets[TimingClass.QB_PLUS1]
        strict_qb1_tx = strict_qb1.tx_count
        strict_qb1_net = strict_qb1.net_usd
        strict_qb1_rate = strict_qb1.net_usd_per_h

        # 4. 动态结论拼装 (依据数据与判据变量拼装，无写死结论，能随数据翻转)
        verdict_statements = []
        if self.total_valid_tx_count == 0:
            verdict_statements.append("【判据退化】全链有效套利交易样本量 n=0，所有时序判定退化，无法形成有效结论。")
        else:
            # 严格 QB+1 判定
            if strict_qb1_tx == 0:
                diff_to_total = round(0.0 - total_rate, 4)
                verdict_statements.append(
                    f"【严格因果时序判定】在未提供显式证实触发源证据（或证据缺失/未经验证）的情形下，"
                    f"严格证实 QB+1 笔数 n=0，占总样本 0.0000%，对应实现净额为 $0.000000 ($0.0000/h)。"
                    f"严格证实收益与全链总收益差值为 {diff_to_total:+.4f}/h（证实占比 0.00%）。"
                    f"结论为负是符合真实链上证据链与第一性原理的客观结果，不可虚假粉饰。"
                )
            else:
                share_pct = round((strict_qb1_tx / self.total_valid_tx_count) * 100.0, 4)
                rate_pct = (
                    round((strict_qb1_rate / total_rate) * 100.0, 4)
                    if total_rate > MIN_DENOMINATOR_EPSILON
                    else 0.0
                )
                verdict_statements.append(
                    f"【严格因果时序判定】依据显式因果触发证据，严格证实 QB+1 笔数 n={strict_qb1_tx}，"
                    f"占总样本 {share_pct:.2f}%，对应实现净额为 ${strict_qb1_net:.6f} (${strict_qb1_rate:.4f}/h)，"
                    f"占全链总观测实现净额的 {rate_pct:.2f}%。"
                )

            # 候选关联对比说明
            cand_share_pct = (
                round((self.candidate_associated_tx_count / self.total_valid_tx_count) * 100.0, 4)
                if self.total_valid_tx_count > 0
                else 0.0
            )
            verdict_statements.append(
                f"【候选关联与严格证实分离】全链共有推测关联候选 {self.candidate_associated_tx_count} 笔（占比 {cand_share_pct:.2f}%），"
                f"候选关联净额为 ${self.candidate_associated_net_usd:.6f} (${cand_rate:.4f}/h)。"
                f"由于其关联方向未经证实 (direction_verified=False) 或仅为池前序交易，属于机会候选而非因果证明。"
                f"候选关联金额与严格证实 QB+1 之间存在差值 +${self.candidate_associated_net_usd - strict_qb1_net:.6f} "
                f"(+${cand_rate - strict_qb1_rate:.4f}/h)，严禁将推测候选混同于证实实现。"
            )

            # 理论上限警告
            verdict_statements.append(
                f"【可执行 EV 边界警告】全链所有对手已实现净额总计 ${self.total_net_usd:.6f} (${total_rate:.4f}/h)。"
                f"竞争对手的延迟实现 (competitor delayed realization) 绝非 end-qb 可执行 EV 的证明。"
                f"由于对手可能依赖私有订单流、先发优势、自身流动性对冲或不同风险偏好，"
                f"且 end-qb 执行面临竞争抢跑、链上回滚、Gas 磨损与资金成本，"
                f"在无自身因果模拟与成本扣减前，全链总额 ${total_rate:.4f}/h 绝非可触达上限 (not an attainable bound without costs/capital/causality)。"
            )

        summary: Dict[str, Any] = {
            "metadata": {
                "basis_schema": self.metadata.get("schema", "unknown"),
                "total_window_seconds": self.total_window_seconds,
                "total_window_hours": round(self.total_window_hours, 6),
                "segments": self.metadata.get("segments", []),
            },
            "overall_totals": {
                "total_valid_tx_count": self.total_valid_tx_count,
                "duplicate_tx_count": self.duplicate_tx_count,
                "known_net_tx_count": self.total_known_net_count,
                "unknown_net_tx_count": self.total_unknown_net_count,
                "total_known_net_usd": round(self.total_net_usd, 6),
                "total_net_usd_per_h": total_rate,
                "avg_net_usd_per_tx": (
                    round(self.total_net_usd / self.total_known_net_count, 6)
                    if self.total_known_net_count > 0
                    else None
                ),
            },
            "strict_timing_split": {
                k: v.to_dict() for k, v in self.timing_buckets.items()
            },
            "candidate_association": {
                "candidate_tx_count": self.candidate_associated_tx_count,
                "candidate_share_pct": (
                    round((self.candidate_associated_tx_count / self.total_valid_tx_count) * 100.0, 4)
                    if self.total_valid_tx_count > 0
                    else 0.0
                ),
                "known_net_tx_count": self.candidate_associated_known_net_count,
                "unknown_net_tx_count": self.candidate_associated_unknown_net_count,
                "candidate_net_usd": round(self.candidate_associated_net_usd, 6),
                "candidate_net_usd_per_h": cand_rate,
                "note": "direction_verified=False 或 PRECEDING_POOL_SWAP_ONLY，仅作候选，严禁纳入严格证实",
            },
            "theoretical_capture_ceiling": {
                "observed_realized_net_usd": round(self.total_net_usd, 6),
                "observed_rate_per_h": total_rate,
                "warning": "Do not call full 104/h an attainable bound without costs/capital/causality.",
            },
            "overlapping_categories_marginal": {
                k: v.to_dict() for k, v in self.category_buckets.items()
            },
            "orthogonal_grid_summary": {
                k: {
                    "tx_count": v["tx_count"],
                    "known_net_count": v["known_net_count"],
                    "unknown_net_count": v["unknown_net_count"],
                    "net_usd": round(v["net_usd"], 6),
                }
                for k, v in sorted(self.orthogonal_grid.items())
            },
            "verdicts": verdict_statements,
        }
        return summary


def run_pipeline(
    basis_path: Path,
    trigger_evidence_path: Optional[Path],
    out_dir: Path,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    evidence_map = parse_trigger_evidence_file(trigger_evidence_path)
    engine = QBSplitEngine(trigger_evidence_map=evidence_map)

    opener = gzip.open if basis_path.suffix == ".gz" else open
    with opener(basis_path, "rt", encoding="utf-8") as f:
        for line in f:
            text = line.strip()
            if not text:
                continue
            row = json.loads(text)
            engine.process_row(row)

    summary = engine.finalize()

    # 输出 summary.json
    sum_path = out_dir / "summary.json"
    sum_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 输出逐笔拆分详情 per_tx_split.jsonl.gz
    detail_path = out_dir / "per_tx_split.jsonl.gz"
    with gzip.open(detail_path, "wt", encoding="utf-8") as f:
        for rec in engine.per_tx_records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T006 QB Split: 套利交易触发时序严格拆分与类别重叠统计分析工具"
    )
    parser.add_argument("--basis", type=Path, required=True, help="T005_basis.jsonl 路径")
    parser.add_argument(
        "--trigger-evidence",
        type=Path,
        default=None,
        help="可选触发证据文件路径 (JSONL)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="输出结果目录",
    )
    args = parser.parse_args()

    summary = run_pipeline(
        basis_path=args.basis,
        trigger_evidence_path=args.trigger_evidence,
        out_dir=args.out_dir,
    )

    print("=== T006 QB Split 分析完成 ===")
    print(f"总交易笔数: {summary['overall_totals']['total_valid_tx_count']}")
    print(f"总窗口小时: {summary['metadata']['total_window_hours']:.4f} h")
    print(f"全链已知净额: ${summary['overall_totals']['total_known_net_usd']:.4f} (${summary['overall_totals']['total_net_usd_per_h']:.4f}/h)")
    print("\n--- 严格时序拆分 (Strict Timing Split) ---")
    for k, v in summary["strict_timing_split"].items():
        print(f"  {k:18s}: {v['tx_count']:5d} 笔 ({v['tx_share_pct']:6.2f}%), 净额: ${v['net_usd']:10.4f} (${v['net_usd_per_h']:8.4f}/h) [{v['degeneracy_reason']}]")

    print("\n--- 候选关联 (Candidate Association) ---")
    c = summary["candidate_association"]
    print(f"  推测候选笔数: {c['candidate_tx_count']} 笔 ({c['candidate_share_pct']:.2f}%), 候选净额: ${c['candidate_net_usd']:.4f} (${c['candidate_net_usd_per_h']:.4f}/h)")

    print("\n--- 5 维度重叠边缘分布 (Marginal Overlapping) ---")
    for k, v in summary["overlapping_categories_marginal"].items():
        print(f"  {k:18s}: {v['tx_count']:5d} 笔 ({v['tx_share_pct']:6.2f}%), 净额: ${v['net_usd']:10.4f} (${v['net_usd_per_h']:8.4f}/h) [{v['degeneracy_reason']}]")

    print("\n--- 动态判决结论 (Verdicts) ---")
    for v in summary["verdicts"]:
        print(f"  * {v}")


if __name__ == "__main__":
    main()
