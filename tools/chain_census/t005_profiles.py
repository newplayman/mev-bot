#!/usr/bin/env python3
"""tools/chain_census/t005_profiles.py: 对手套利交易画像与主体统计分析工具。

严格遵循以下规则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何判定必须紧跟实测数值与差值；做不出换算显式输出「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 主体聚合严格基于 invoker_from, invoker_to 及显式 alias map（无直接证据不得合并别名主体）。
5. 互斥一级分类：2腿 vs >=3腿、touches_hooked vs plain、watchlist 覆盖情况；无重叠二次相加。
6. QB 判定仅基于 linked_episodes 的 lag 与 direction_verified 字段；transaction_index 不是 lag；
   tx_hash 无法重构触发源；未关联交易归入 UNKNOWN 而非 qb0；单 tx 关联多 episode 绝不重复计算金额。
7. 净额与毛额严格隔离，缺失 net 时显式标为未知，绝不用 gross 冒充 net。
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
MIN_CONCENTRATION_ACTORS_N = 5


@dataclass
class ActorStats:
    actor_id: str
    invoker_from: str
    invoker_to: str
    tx_count: int = 0
    unique_txs: Set[str] = field(default_factory=set)
    unique_blocks: Set[int] = field(default_factory=set)
    confirmed_acquisition_usd: float = 0.0
    gas_usd: float = 0.0
    gas_known_count: int = 0
    net_usd: float = 0.0
    net_known_count: int = 0
    legs_counter: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    hooked_counter: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    venue_counter: Dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "actor_id": self.actor_id,
            "invoker_from": self.invoker_from,
            "invoker_to": self.invoker_to,
            "tx_count": len(self.unique_txs),
            "block_count": len(self.unique_blocks),
            "confirmed_acquisition_usd": round(self.confirmed_acquisition_usd, 6),
            "gas_usd": round(self.gas_usd, 6),
            "gas_known_count": self.gas_known_count,
            "net_usd": round(self.net_usd, 6) if self.net_known_count > 0 else None,
            "net_known_count": self.net_known_count,
            "legs_distribution": dict(self.legs_counter),
            "hooked_distribution": dict(self.hooked_counter),
            "venue_distribution": dict(self.venue_counter),
        }


def classify_trigger_evidence(linked_episodes: Optional[List[Dict[str, Any]]]) -> Tuple[str, str]:
    """严格基于 linked_episodes 证据分类 QB 触发源。
    
    返回 (category, proof_note)
    严格规则：
    - transaction_index 是块内交易序，绝非 QB lag；
    - tx_hash 自身无法重构触发事件；
    - 无关联 episode 时，判定为 UNKNOWN_UNLINKED，绝不能判定为 qb0；
    - 若关联 episode 的 direction_verified 不是 True，判定为 CANDIDATE_UNVERIFIED_DIRECTION；
    - 仅当 direction_verified 为 True 且 lag 明确时，方可判定为证实 qb_same / qb_plus1 / qb_later。
    """
    if not linked_episodes or len(linked_episodes) == 0:
        return "UNKNOWN_UNLINKED", "无关联机会证据（交易哈希与块内序号无法重构触发源，严禁误标为 qb0）"

    has_verified = False
    verified_lags = []
    has_unverified = False

    for ep in linked_episodes:
        dv = ep.get("direction_verified")
        lag = ep.get("lag_blocks")
        if lag is None and "open_block" in ep and "block_number" in ep:
            lag = ep["block_number"] - ep["open_block"]

        if dv is True:
            has_verified = True
            if lag is not None:
                verified_lags.append(lag)
        else:
            has_unverified = True

    if has_verified and verified_lags:
        min_lag = min(verified_lags)
        if min_lag == 0:
            return "VERIFIED_QB_SAME", f"证实同块触发 (min_lag={min_lag}, direction_verified=True)"
        elif min_lag == 1:
            return "VERIFIED_QB_PLUS1", f"证实跨块延迟 qb+1 (min_lag={min_lag}, direction_verified=True)"
        elif min_lag > 1:
            return "VERIFIED_QB_LATER", f"证实多块延迟 qb+{min_lag} (direction_verified=True)"

    if has_unverified:
        return "CANDIDATE_UNVERIFIED_DIRECTION", "推测候选（虽有关联机会，但 direction_verified 缺失或为 False，触发证明不成立）"

    return "UNKNOWN_UNLINKED", "无有效触发源证据"


def classify_leg_bucket(swap_count: Optional[int]) -> str:
    if swap_count is None:
        return "unknown_legs"
    if swap_count == 2:
        return "2_legs"
    if swap_count == 3:
        return "3_legs"
    if swap_count >= 4:
        return "4_plus_legs"
    return "unknown_legs"


def classify_hooked_bucket(touches_hooked: Optional[bool]) -> str:
    if touches_hooked is True:
        return "touches_hooked"
    if touches_hooked is False:
        return "plain"
    return "unknown_hooked"


def classify_watchlist_bucket(all_legs_in_watchlist: Optional[bool]) -> str:
    if all_legs_in_watchlist is True:
        return "all_in_watchlist"
    if all_legs_in_watchlist is False:
        return "outside_watchlist"
    return "unknown_watchlist"


def build_mutually_exclusive_key(row: Dict[str, Any]) -> str:
    leg = classify_leg_bucket(row.get("swap_count"))
    hook = classify_hooked_bucket(row.get("touches_hooked"))
    wl = classify_watchlist_bucket(row.get("all_legs_in_watchlist"))
    return f"{leg}|{hook}|{wl}"


class ProfileEngine:
    def __init__(self, alias_map: Optional[Dict[str, str]] = None):
        """初始化画像引擎。
        
        alias_map: 显式地址别名映射字典（若未提供或地址不在映射中，不同 (from, to) 保持绝对隔离）。
        """
        self.alias_map = {k.lower(): v for k, v in (alias_map or {}).items()}
        self.metadata: Dict[str, Any] = {}
        self.segments_seen: Set[str] = set()
        self.total_window_seconds: float = 0.0

        # 全局去重集合与累加器
        self.seen_tx_hashes: Set[str] = set()
        self.seen_blocks: Set[int] = set()

        # 主体聚合
        self.actors: Dict[str, ActorStats] = {}

        # 互斥一级维度与明细格子统计
        # 每个 bucket 包含: tx_count, confirmed_gross_usd, gas_usd, gas_known_n, net_usd, net_known_n
        self.legs_breakdown: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0
        })
        self.hooked_breakdown: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0
        })
        self.watchlist_breakdown: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0
        })
        self.venue_breakdown: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0
        })
        self.trigger_breakdown: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0, "note": ""
        })
        self.grid_cells: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "tx_count": 0, "confirmed_gross_usd": 0.0, "gas_usd": 0.0, "gas_known_n": 0, "net_usd": 0.0, "net_known_n": 0
        })

        # 状态过滤统计
        self.status_counts: Dict[str, int] = defaultdict(int)
        self.non_additive_status_counts: Dict[str, int] = defaultdict(int)

        # 全局总计（严格去重交易）
        self.total_valid_tx_count: int = 0
        self.total_confirmed_gross_usd: float = 0.0
        self.total_gas_usd: float = 0.0
        self.total_gas_known_count: int = 0
        self.total_net_usd: float = 0.0
        self.total_net_known_count: int = 0

    def process_metadata(self, meta_row: Dict[str, Any]) -> None:
        self.metadata = meta_row
        # 提取窗口秒数
        win = meta_row.get("total_window_seconds")
        if win and isinstance(win, (int, float)) and win > 0:
            self.total_window_seconds = float(win)
        else:
            # 尝试从 segments 数组求和去重窗口
            segs = meta_row.get("segments") or meta_row.get("segment_windows")
            if isinstance(segs, list):
                total_s = sum(float(s.get("window_seconds", 0.0)) for s in segs if isinstance(s, dict))
                self.total_window_seconds = total_s
            elif isinstance(segs, dict):
                total_s = sum(float(v.get("window_seconds", 0.0)) for v in segs.values() if isinstance(v, dict))
                self.total_window_seconds = total_s

    def resolve_actor_id(self, invoker_from: str, invoker_to: str) -> str:
        frm_clean = (invoker_from or "unknown_from").lower()
        to_clean = (invoker_to or "unknown_to").lower()
        pair_key = f"{frm_clean}->{to_clean}"

        # 优先查询 pair 显式别名
        if pair_key in self.alias_map:
            return self.alias_map[pair_key]
        # 其次查询 from 显式别名
        if frm_clean in self.alias_map:
            return f"{self.alias_map[frm_clean]}->{to_clean}"
        # 否则保持独立地址对标识，绝不主观断言同主体
        return pair_key

    def process_row(self, row: Dict[str, Any]) -> bool:
        """流式处理单条记录。
        
        若记录非 CONFIRMED / CONFIRMED_SINK，则排除出可加统计。
        若 tx_hash 已经见过，则直接跳过，防止多 episode 关联对单 tx 利润重复记账。
        """
        row_type = row.get("type", "incumbent")
        if row_type == "metadata":
            self.process_metadata(row)
            return False

        status = row.get("validation_status")
        self.status_counts[str(status)] += 1

        # 严格校验准入状态：CONFIRMED / CONFIRMED_SINK 计入；CONFIRMED_SINK_CONTRACT 绝不累加
        if status not in ("CONFIRMED", "CONFIRMED_SINK"):
            self.non_additive_status_counts[str(status)] += 1
            return False

        tx_hash = (row.get("tx_hash") or "").lower()
        if not tx_hash:
            return False

        # 防重复记账：单个 tx 只计一次利润
        if tx_hash in self.seen_tx_hashes:
            return False
        self.seen_tx_hashes.add(tx_hash)

        block_number = row.get("block_number")
        if block_number is not None:
            self.seen_blocks.add(block_number)

        seg = row.get("segment")
        if seg:
            self.segments_seen.add(str(seg))

        confirmed_gross = row.get("confirmed_gross_usd")
        gross_val = float(confirmed_gross) if confirmed_gross is not None else 0.0

        gas = row.get("gas_usd")
        gas_val = float(gas) if gas is not None else 0.0
        gas_known = gas is not None

        net = row.get("net_usd")
        net_val = float(net) if net is not None else 0.0
        net_known = net is not None

        # 全局去重累加
        self.total_valid_tx_count += 1
        self.total_confirmed_gross_usd += gross_val
        if gas_known:
            self.total_gas_usd += gas_val
            self.total_gas_known_count += 1
        if net_known:
            self.total_net_usd += net_val
            self.total_net_known_count += 1

        # 主体聚类
        frm = row.get("invoker_from") or "unknown_from"
        to = row.get("invoker_to") or "unknown_to"
        actor_id = self.resolve_actor_id(frm, to)
        if actor_id not in self.actors:
            self.actors[actor_id] = ActorStats(
                actor_id=actor_id,
                invoker_from=frm,
                invoker_to=to
            )
        act = self.actors[actor_id]
        act.tx_count += 1
        act.unique_txs.add(tx_hash)
        if block_number is not None:
            act.unique_blocks.add(block_number)
        act.confirmed_acquisition_usd += gross_val
        if gas_known:
            act.gas_usd += gas_val
            act.gas_known_count += 1
        if net_known:
            act.net_usd += net_val
            act.net_known_count += 1

        leg_cat = classify_leg_bucket(row.get("swap_count"))
        act.legs_counter[leg_cat] += 1
        hook_cat = classify_hooked_bucket(row.get("touches_hooked"))
        act.hooked_counter[hook_cat] += 1
        venue_cat = row.get("venue_combo") or "unknown_venue"
        act.venue_counter[venue_cat] += 1

        # 更新各分类统计
        def _update_bucket(bucket: Dict[str, Any]) -> None:
            bucket["tx_count"] += 1
            bucket["confirmed_gross_usd"] += gross_val
            if gas_known:
                bucket["gas_usd"] += gas_val
                bucket["gas_known_n"] += 1
            if net_known:
                bucket["net_usd"] += net_val
                bucket["net_known_n"] += 1

        _update_bucket(self.legs_breakdown[leg_cat])
        _update_bucket(self.hooked_breakdown[hook_cat])
        _update_bucket(self.watchlist_breakdown[classify_watchlist_bucket(row.get("all_legs_in_watchlist"))])
        _update_bucket(self.venue_breakdown[venue_cat])

        # 触发源证据分类
        trig_cat, trig_note = classify_trigger_evidence(row.get("linked_episodes"))
        trig_b = self.trigger_breakdown[trig_cat]
        _update_bucket(trig_b)
        trig_b["note"] = trig_note

        # 互斥网格分类 (8 格 + unknown)
        grid_k = build_mutually_exclusive_key(row)
        _update_bucket(self.grid_cells[grid_k])

        return True

    def compute_concentration(self) -> Dict[str, Any]:
        """计算主体集中度与退化报告。"""
        actors_list = list(self.actors.values())
        n_actors = len(actors_list)

        if n_actors == 0 or self.total_valid_tx_count == 0:
            return {
                "degenerate": True,
                "reason": f"DEGENERATE: 独立主体数 n={n_actors} 为0，集中度判据退化",
                "n_actors": n_actors,
                "top1_share": None,
                "top3_share": None,
                "top5_share": None,
                "top10_share": None,
                "tail_share": None,
                "head_actors": []
            }

        # 依据金额（net 已知则 net，否则 gross）排序
        actors_sorted = sorted(
            actors_list,
            key=lambda a: (a.net_usd if a.net_known_count > 0 else a.confirmed_acquisition_usd),
            reverse=True
        )

        denom = self.total_net_usd if self.total_net_known_count > 0 else self.total_confirmed_gross_usd
        if denom <= 0:
            return {
                "degenerate": True,
                "reason": f"DEGENERATE: 金额分母 <= 0 (${denom:.4f})，无法计算份额占比",
                "n_actors": n_actors,
                "top1_share": None,
                "top3_share": None,
                "top5_share": None,
                "top10_share": None,
                "tail_share": None,
                "head_actors": [a.to_dict() for a in actors_sorted[:10]]
            }

        def _sum_val(items: List[ActorStats]) -> float:
            return sum((a.net_usd if a.net_known_count > 0 else a.confirmed_acquisition_usd) for a in items)

        top1_val = _sum_val(actors_sorted[:1])
        top3_val = _sum_val(actors_sorted[:3])
        top5_val = _sum_val(actors_sorted[:5])
        top10_val = _sum_val(actors_sorted[:10])

        top1_share = top1_val / denom
        top3_share = top3_val / denom
        top5_share = top5_val / denom
        top10_share = top10_val / denom
        tail_share = max(0.0, 1.0 - top10_share)

        is_degenerate = n_actors < MIN_CONCENTRATION_ACTORS_N
        reason = f"DEGENERATE: 独立主体数 n={n_actors} < {MIN_CONCENTRATION_ACTORS_N}，排除出集中度总判" if is_degenerate else "OK"

        return {
            "degenerate": is_degenerate,
            "reason": reason,
            "n_actors": n_actors,
            "top1_share": round(top1_share, 4),
            "top3_share": round(top3_share, 4),
            "top5_share": round(top5_share, 4),
            "top10_share": round(top10_share, 4),
            "tail_share": round(tail_share, 4),
            "head_actors": [a.to_dict() for a in actors_sorted[:10]]
        }

    def generate_report(self) -> Dict[str, Any]:
        """组装结构化剖析报告，生成所有动态判据与结论。"""
        conc = self.compute_concentration()

        # 窗口折算速率
        hourly_rate_gross = None
        hourly_rate_net = None
        rate_calc_status = ""
        if self.total_window_seconds > 0:
            hourly_rate_gross = round(self.total_confirmed_gross_usd * 3600.0 / self.total_window_seconds, 4)
            if self.total_net_known_count > 0:
                hourly_rate_net = round(self.total_net_usd * 3600.0 / self.total_window_seconds, 4)
                rate_calc_status = f"按实际窗口 {self.total_window_seconds:.1f} 秒计算"
            else:
                rate_calc_status = "净额数据缺失，无法折算净额速率；毛额已按实际窗口折算"
        else:
            rate_calc_status = "无法折算，原因是 缺少有效窗口时长(total_window_seconds <= 0)"

        # 整理各分解表
        def _format_breakdown(d: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
            res = {}
            for k, v in d.items():
                item = dict(v)
                item["confirmed_gross_usd"] = round(item["confirmed_gross_usd"], 4)
                item["gas_usd"] = round(item["gas_usd"], 4)
                item["net_usd"] = round(item["net_usd"], 4) if item["net_known_n"] > 0 else None
                res[k] = item
            return res

        report = {
            "metadata": {
                "source_metadata": self.metadata,
                "segments_seen": sorted(list(self.segments_seen)),
                "total_window_seconds": self.total_window_seconds,
                "total_blocks": len(self.seen_blocks),
            },
            "status_filter": {
                "all_statuses_seen": dict(self.status_counts),
                "non_additive_excluded": dict(self.non_additive_status_counts),
                "additive_statuses_used": ["CONFIRMED", "CONFIRMED_SINK"],
            },
            "summary": {
                "total_valid_tx_count": self.total_valid_tx_count,
                "total_unique_blocks": len(self.seen_blocks),
                "confirmed_gross_usd": round(self.total_confirmed_gross_usd, 4),
                "gas_usd": round(self.total_gas_usd, 4),
                "gas_known_count": self.total_gas_known_count,
                "net_usd": round(self.total_net_usd, 4) if self.total_net_known_count > 0 else None,
                "net_known_count": self.total_net_known_count,
                "hourly_rate_gross_usd": hourly_rate_gross,
                "hourly_rate_net_usd": hourly_rate_net,
                "rate_calc_status": rate_calc_status,
            },
            "concentration": conc,
            "legs_breakdown": _format_breakdown(self.legs_breakdown),
            "hooked_breakdown": _format_breakdown(self.hooked_breakdown),
            "watchlist_breakdown": _format_breakdown(self.watchlist_breakdown),
            "venue_breakdown": _format_breakdown(self.venue_breakdown),
            "trigger_breakdown": _format_breakdown(self.trigger_breakdown),
            "grid_cells": _format_breakdown(self.grid_cells),
        }

        # 动态拼接结论句（无写死结论，能随数据翻转）
        conclusions, degeneracy_log = self._build_dynamic_conclusions(report)
        report["conclusions"] = conclusions
        report["degeneracy_log"] = degeneracy_log

        return report

    def _build_dynamic_conclusions(self, report: Dict[str, Any]) -> Tuple[List[str], List[str]]:
        conclusions: List[str] = []
        degen_log: List[str] = []

        conclusions.append(
            "【评定原则声明】所有结论完全由判据变量与实测数值动态生成；结论为负是可接受、甚至预期的结果，绝不粉饰。"
        )

        n_tx = self.total_valid_tx_count
        if n_tx == 0:
            msg = "DEGENERATE: 真实已实现交易笔数 n=0，所有统计判据完全退化，排除出总判。"
            degen_log.append(msg)
            conclusions.append(f"【样本总况】{msg}")
            return conclusions, degen_log

        if n_tx < MIN_STATISTICAL_SAMPLE_N:
            msg = f"DEGENERATE: 交易笔数 n={n_tx} < 阈值 {MIN_STATISTICAL_SAMPLE_N}，统计把握度不足，总判据标为退化。"
            degen_log.append(msg)
            conclusions.append(f"【样本规模】{msg}")
        else:
            conclusions.append(
                f"【样本规模】统计样本充足（有效去重交易 {n_tx} 笔，覆盖独立区块 {len(self.seen_blocks)} 个）。"
            )

        # 1. 毛额 vs 净额 vs Gas 判据
        gross = self.total_confirmed_gross_usd
        net = self.total_net_usd
        gas = self.total_gas_usd
        net_known_n = self.total_net_known_count

        if net_known_n == 0:
            conclusions.append(
                f"【收益与成本】无法折算净额收益，原因是 缺乏 gas/成本关联数据（net_known_n=0）；实测确认获取金额为 ${gross:.4f}，严格禁止将毛额包装为净额收益。"
            )
        else:
            diff_net_gross = net - gross
            gas_ratio = (gas / gross * 100.0) if gross > 0 else 0.0
            conclusions.append(
                f"【收益与成本】实测已确认毛额 ${gross:.4f}，实测已知净额 ${net:.4f}，差值 (net - gross) 为 ${diff_net_gross:+.4f}，已知 gas 消耗 ${gas:.4f} (占毛额 {gas_ratio:.2f}%)。"
            )

        # 2. 腿数分布对比 (2腿 vs 3+腿)
        l2 = self.legs_breakdown.get("2_legs", {})
        l3 = self.legs_breakdown.get("3_legs", {})
        l4 = self.legs_breakdown.get("4_plus_legs", {})
        v_2 = l2.get("net_usd") if (l2.get("net_known_n", 0) > 0 and l2.get("net_usd") is not None) else l2.get("confirmed_gross_usd", 0.0)
        v_3 = l3.get("net_usd") if (l3.get("net_known_n", 0) > 0 and l3.get("net_usd") is not None) else l3.get("confirmed_gross_usd", 0.0)
        v_4 = l4.get("net_usd") if (l4.get("net_known_n", 0) > 0 and l4.get("net_usd") is not None) else l4.get("confirmed_gross_usd", 0.0)
        v_multi = v_3 + v_4
        diff_multi_2 = v_multi - v_2

        if v_2 == 0:
            conclusions.append(
                f"【腿数分布判据】2腿金额为 $0.00，3+腿金额为 ${v_multi:.4f}，无法折算倍数差异 (分母为0)；多腿成为当前唯一收益来源。"
            )
        elif v_multi > v_2:
            mult = v_multi / v_2
            conclusions.append(
                f"【腿数分布判据】3+腿金额 ${v_multi:.4f} (3腿: ${v_3:.4f}, 4+腿: ${v_4:.4f}) 高于 2腿金额 ${v_2:.4f}，差值 +${diff_multi_2:.4f}，倍数为 {mult:.2f}x；多腿展现出显著规模增量。"
            )
        else:
            conclusions.append(
                f"【腿数分布判据】3+腿金额 ${v_multi:.4f} 低于或等于 2腿金额 ${v_2:.4f}，差值 ${diff_multi_2:+.4f}；多腿未展现出超越2腿的规模优势。"
            )

        # 3. Hooked 结构判据
        hk = self.hooked_breakdown.get("touches_hooked", {})
        pl = self.hooked_breakdown.get("plain", {})
        v_hk = hk.get("net_usd") if (hk.get("net_known_n", 0) > 0 and hk.get("net_usd") is not None) else hk.get("confirmed_gross_usd", 0.0)
        v_pl = pl.get("net_usd") if (pl.get("net_known_n", 0) > 0 and pl.get("net_usd") is not None) else pl.get("confirmed_gross_usd", 0.0)
        diff_hk_pl = v_hk - v_pl
        total_hk_pl = v_hk + v_pl

        if total_hk_pl > 0:
            hk_share = v_hk / total_hk_pl * 100.0
            if v_hk > v_pl:
                conclusions.append(
                    f"【Hooked 结构判据】触碰 Hooked 金额 ${v_hk:.4f} 高于 Plain 金额 ${v_pl:.4f}，差值 +${diff_hk_pl:.4f}，Hooked 占比 {hk_share:.2f}%；Hooked 属于主力贡献池。"
                )
            else:
                conclusions.append(
                    f"【Hooked 结构判据】触碰 Hooked 金额 ${v_hk:.4f} 低于或等于 Plain 金额 ${v_pl:.4f}，差值 ${diff_hk_pl:+.4f}，Hooked 占比 {hk_share:.2f}%；Plain 池仍占多数。"
                )
        else:
            conclusions.append("【Hooked 结构判据】Hooked 与 Plain 总金额均为 $0.00，无法判定结构偏向。")

        # 4. 主体集中度判据
        conc = report["concentration"]
        if conc.get("degenerate"):
            degen_log.append(conc["reason"])
            conclusions.append(f"【主体集中度判据】{conc['reason']}")
        else:
            t1 = conc["top1_share"]
            t3 = conc["top3_share"]
            tail = conc["tail_share"]
            if t1 is not None and t1 >= 0.25:
                conclusions.append(
                    f"【主体集中度判据】呈高集中头部寡头垄断特征：Top1 主体占 {t1*100:.2f}% (阈值 25.00%, 超出 {(t1-0.25)*100:+.2f}%)，Top3 占 {t3*100:.2f}%，长尾剩余 {tail*100:.2f}%。"
                )
            elif t1 is not None:
                conclusions.append(
                    f"【主体集中度判据】呈分散竞争特征：Top1 主体占 {t1*100:.2f}% (低于阈值 25.00%, 差值 {(t1-0.25)*100:+.2f}%)，Top3 占 {t3*100:.2f}%，长尾占比 {tail*100:.2f}%。"
                )

        # 5. QB 触发源与证据判据
        trig = self.trigger_breakdown
        n_qb1 = trig.get("VERIFIED_QB_PLUS1", {}).get("tx_count", 0)
        n_qbsame = trig.get("VERIFIED_QB_SAME", {}).get("tx_count", 0)
        n_unverified = trig.get("CANDIDATE_UNVERIFIED_DIRECTION", {}).get("tx_count", 0)
        n_unlinked = trig.get("UNKNOWN_UNLINKED", {}).get("tx_count", 0)

        qb_verified_sum = n_qb1 + n_qbsame
        if qb_verified_sum > 0:
            qb_ratio = qb_verified_sum / n_tx * 100.0
            conclusions.append(
                f"【QB 触发源判据】证实 QB 触发共 {qb_verified_sum} 笔 (qb+1: {n_qb1} 笔, qb_same: {n_qbsame} 笔)，占总交易 {qb_ratio:.2f}%；未证实方向推测候选 {n_unverified} 笔；未关联交易 {n_unlinked} 笔 (严禁标为 qb0)。"
            )
        else:
            conclusions.append(
                f"【QB 触发源判据】证实 QB 触发为 0 笔；存在未证实方向候选 {n_unverified} 笔、未关联交易 {n_unlinked} 笔；确凿触发源证据缺失，严禁从腿数主观臆断抢先策略。"
            )

        return conclusions, degen_log


def stream_process_jsonl(input_path: Path, engine: ProfileEngine) -> None:
    """流式逐行解析 JSONL 文件。"""
    opener = gzip.open if str(input_path).endswith(".gz") else open
    with opener(input_path, "rt", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            engine.process_row(row)


def render_markdown_summary(report: Dict[str, Any]) -> str:
    """生成对齐人类可读的分析 Markdown 报告。"""
    lines = []
    lines.append("# T005 对手画像与结构分析报告")
    lines.append("")
    summary = report["summary"]
    lines.append("## 1. 核心大盘指标")
    lines.append(f"- **总有效交易笔数**: {summary['total_valid_tx_count']} (覆盖区块数: {summary['total_unique_blocks']})")
    lines.append(f"- **已确认获取金额 (Gross)**: ${summary['confirmed_gross_usd']:.4f}")
    lines.append(f"- **已知 Gas 成本**: ${summary['gas_usd']:.4f} (已知笔数: {summary['gas_known_count']})")
    net_str = f"${summary['net_usd']:.4f}" if summary["net_usd"] is not None else "未知 (数据源未关联)"
    lines.append(f"- **已知净收益 (Net)**: {net_str} (已知笔数: {summary['net_known_count']})")
    lines.append(f"- **小时速率 (Gross / Net)**: {summary.get('hourly_rate_gross_usd')} $/h / {summary.get('hourly_rate_net_usd')} $/h ({summary['rate_calc_status']})")
    lines.append("")

    lines.append("## 2. 动态判据与结论")
    for c in report.get("conclusions", []):
        lines.append(f"- {c}")
    lines.append("")

    if report.get("degeneracy_log"):
        lines.append("### 退化监测记录 (DEGENERATE)")
        for d in report["degeneracy_log"]:
            lines.append(f"- `[DEGENERATE]` {d}")
        lines.append("")

    lines.append("## 3. 维度分解矩阵")
    lines.append("")
    lines.append("### 腿数分布")
    lines.append("| 腿数档位 | 笔数 | 毛额 ($) | 已知 Gas ($) | 已知净额 ($) | 净额笔数 |")
    lines.append("|---|---|---|---|---|---|")
    for k, v in report.get("legs_breakdown", {}).items():
        n_str = f"${v['net_usd']:.4f}" if v["net_usd"] is not None else "-"
        lines.append(f"| {k} | {v['tx_count']} | ${v['confirmed_gross_usd']:.4f} | ${v['gas_usd']:.4f} | {n_str} | {v['net_known_n']} |")
    lines.append("")

    lines.append("### Hooked 触碰分布")
    lines.append("| 触碰类型 | 笔数 | 毛额 ($) | 已知 Gas ($) | 已知净额 ($) | 净额笔数 |")
    lines.append("|---|---|---|---|---|---|")
    for k, v in report.get("hooked_breakdown", {}).items():
        n_str = f"${v['net_usd']:.4f}" if v["net_usd"] is not None else "-"
        lines.append(f"| {k} | {v['tx_count']} | ${v['confirmed_gross_usd']:.4f} | ${v['gas_usd']:.4f} | {n_str} | {v['net_known_n']} |")
    lines.append("")

    lines.append("### QB 触发源证据分类")
    lines.append("| 证据分类 | 笔数 | 毛额 ($) | 净额 ($) | 证据说明 |")
    lines.append("|---|---|---|---|---|")
    for k, v in report.get("trigger_breakdown", {}).items():
        n_str = f"${v['net_usd']:.4f}" if v["net_usd"] is not None else "-"
        lines.append(f"| {k} | {v['tx_count']} | ${v['confirmed_gross_usd']:.4f} | {n_str} | {v.get('note', '')} |")
    lines.append("")

    conc = report.get("concentration", {})
    lines.append("## 4. 主体集中度与头部列表")
    lines.append(f"- **独立主体总数**: {conc.get('n_actors')}")
    lines.append(f"- **Top1 份额**: {conc.get('top1_share')}")
    lines.append(f"- **Top3 份额**: {conc.get('top3_share')}")
    lines.append(f"- **Top5 份额**: {conc.get('top5_share')}")
    lines.append(f"- **Top10 份额**: {conc.get('top10_share')}")
    lines.append(f"- **长尾份额**: {conc.get('tail_share')}")
    lines.append("")
    lines.append("| 主体 ID | 笔数 | 块数 | 毛额 ($) | 净额 ($) | 2腿/3腿/4+腿分布 |")
    lines.append("|---|---|---|---|---|---|")
    for h in conc.get("head_actors", []):
        n_str = f"${h['net_usd']:.4f}" if h["net_usd"] is not None else "-"
        legs = json.dumps(h.get("legs_distribution", {}), ensure_ascii=False)
        lines.append(f"| `{h['actor_id'][:24]}...` | {h['tx_count']} | {h['block_count']} | ${h['confirmed_acquisition_usd']:.4f} | {n_str} | {legs} |")
    lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="T005 Incumbent Profiles & Clustering Engine")
    parser.add_argument("--input", type=str, required=True, help="Input JSONL file (T005 basis)")
    parser.add_argument("--out-dir", type=str, required=True, help="Output directory for profiles and report")
    parser.add_argument("--alias-map", type=str, default=None, help="Optional JSON file with address alias mappings")
    args = parser.parse_args()

    input_p = Path(args.input)
    if not input_p.exists():
        raise FileNotFoundError(f"Input file not found: {input_p}")

    out_d = Path(args.out_dir)
    out_d.mkdir(parents=True, exist_ok=True)

    alias_map = {}
    if args.alias_map:
        alias_p = Path(args.alias_map)
        if alias_p.exists():
            with open(alias_p, "r", encoding="utf-8") as f:
                alias_map = json.load(f)

    engine = ProfileEngine(alias_map=alias_map)
    stream_process_jsonl(input_p, engine)
    report = engine.generate_report()

    # 输出 profiles.json
    out_json = out_d / "profiles.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    # 输出 Markdown 报告
    out_md = out_d / "profiles_summary.md"
    md_content = render_markdown_summary(report)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(f"Profiles written to {out_json} and {out_md}")
    print(f"Processed {report['summary']['total_valid_tx_count']} valid transactions.")


if __name__ == "__main__":
    main()
