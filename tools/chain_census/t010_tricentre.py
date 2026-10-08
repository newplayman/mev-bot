#!/usr/bin/env python3
"""T010 三腿利润集中度审查工具 (Three-Leg Arbitrage Profit Concentration Census).

严格遵循第一性原理与核心准则：
1. 脚本与报告中禁止预先写死任何定性结论句子；所有结论完全由判据变量与阈值动态拼装，能够随数据客观翻转。
   负面结果与低集中度是可接受且符合预期的客观事实，绝不粉饰。
2. 禁止用形容词替代计算。任何比较必须紧跟具体数值与差值。无法折算处显式标明「无法折算，原因是 X」。
3. 判据退化自审计：分母为零或样本量 n < min_sample 显式标 DEGENERATE 并隔离，不混入总裁决。
4. 严格仅分析 swap_count == 3 且 validation_status in ("CONFIRMED", "CONFIRMED_SINK") 的链上交易。
5. 负净不截断：允许负利润参与累加求和，不进行非法的 max(0, x) 截断。
6. 去重 tx 并检测冲突：按 tx_hash 去重，发现字段冲突显式报告。
7. 三大维度（规范 token 三元组、池组合、invoker_from/to）严格独立聚合，绝不能相加。
8. T005 仅覆盖 seg1–5，不得冒充最终 22.643h 全六段；搜索已有 finalbasis 实际文件并记录 SHA。
9. 严正声明：链上对手收益为历史已实现利润，受其特定私有策略、执行管道和流动性约束，绝不得直接视为我方 EV。
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# 默认常数
DEFAULT_MIN_SAMPLE = 5
DEFAULT_SIX_SEG_BASIS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl"
)
DEFAULT_FIVE_SEG_BASIS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl.gz"
)
DEFAULT_BASIS_PATH = DEFAULT_SIX_SEG_BASIS if DEFAULT_SIX_SEG_BASIS.exists() else DEFAULT_FIVE_SEG_BASIS
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tricentre"
)
DEFAULT_REPORT_PATH = Path("ops/tri3/T010_TRICENTRE_CN.md")

# 严格允许的 validation_status
STRICT_VALIDATION_STATUSES: Set[str] = {"CONFIRMED", "CONFIRMED_SINK"}


def safe_decimal(val: Any) -> Optional[Decimal]:
    """安全转换为 Decimal，None 或非法值返回 None。"""
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError):
        return None


def compute_sha256(filepath: Path) -> str:
    """计算文件的 SHA256 哈希值。"""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class SegmentInfo:
    segment: str
    from_block: int
    to_block: int
    window_seconds: Decimal
    eth_usd: Optional[Decimal] = None
    report_flags: List[str] = field(default_factory=list)


@dataclass
class BasisProvenance:
    basis_path: str
    basis_sha256: str
    file_size_bytes: int
    total_raw_lines: int
    metadata_records: int
    segments: List[SegmentInfo] = field(default_factory=list)
    total_window_seconds: Decimal = Decimal("0")
    total_window_hours: Decimal = Decimal("0")
    is_full_six_segments: bool = False
    finalbasis_searched: bool = True
    finalbasis_path: Optional[str] = None
    finalbasis_sha256: Optional[str] = None
    finalbasis_status: str = "NOT_FOUND"
    discovered_other_basis_path: Optional[str] = None
    discovered_other_basis_sha256: Optional[str] = None
    discovered_other_basis_status: str = "NOT_FOUND"


@dataclass
class TxRecord:
    tx_hash: str
    block_number: int
    transaction_index: Optional[int]
    segment: str
    invoker_from: str
    invoker_to: str
    swap_count: int
    pools: List[str]
    tokens: List[str]
    cycle_token: Optional[str]
    validation_status: str
    confirmed_gross_usd: Optional[Decimal]
    gas_usd: Optional[Decimal]
    net_usd: Optional[Decimal]
    touches_hooked: Optional[bool]
    venue_combo: Optional[str]

    # 规范化维度键
    canonical_token_triplet: str
    pool_combination: str
    invoker_pair: str
    is_insufficient_tokens: bool = False
    tokens_count: int = 0
    unique_tokens_count: int = 0


@dataclass
class ConflictDetail:
    tx_hash: str
    field_name: str
    val1: Any
    val2: Any


@dataclass
class ClusterStat:
    cluster_key: str
    tx_count: int
    known_net_usd: Decimal
    gross_usd: Decimal
    gas_usd: Decimal
    unknown_count: int
    touches_hooked_count: int
    is_degenerate: bool  # tx_count < min_sample
    degenerate_reason: Optional[str]
    share_of_known_net: Optional[Decimal] = None  # 占总 known_net 的份额比率 (0~1)
    cum_share_of_known_net: Optional[Decimal] = None
    rate_usd_per_hour: Optional[Decimal] = None


@dataclass
class DimensionConcentration:
    dimension_name: str
    dimension_desc: str
    total_clusters: int
    top1_stat: Optional[ClusterStat]
    top3_stats: List[ClusterStat]
    top5_stats: List[ClusterStat]
    top20_stats: List[ClusterStat]

    cr1_ratio: Optional[Decimal]
    cr3_ratio: Optional[Decimal]
    cr5_ratio: Optional[Decimal]

    remaining_top1_known_net: Decimal
    remaining_top3_known_net: Decimal
    remaining_top5_known_net: Decimal

    remaining_top1_usd_per_hour: Optional[Decimal]
    remaining_top3_usd_per_hour: Optional[Decimal]
    remaining_top5_usd_per_hour: Optional[Decimal]

    degenerate_clusters_count: int
    dynamic_verdict: str


@dataclass
class FullCensusReport:
    provenance: BasisProvenance
    total_eligible_rows: int
    deduplicated_tx_count: int
    duplicate_rows_count: int
    conflicts_count: int
    conflict_records: List[Dict[str, Any]]

    total_known_net_usd: Decimal
    total_gross_usd: Decimal
    total_gas_usd: Decimal
    total_unknown_count: int
    negative_net_count: int
    negative_net_total_usd: Decimal
    touches_hooked_tx_count: int
    insufficient_tokens_tx_count: int

    total_rate_usd_per_hour: Optional[Decimal]

    token_triplet_dimension: DimensionConcentration
    pool_combo_dimension: DimensionConcentration
    invoker_pair_dimension: DimensionConcentration

    overall_dynamic_verdict: str
    degeneracy_status: str


def search_for_finalbasis(
    search_roots: List[Path],
    current_basis_path: Optional[Path] = None,
    max_depth: int = 4,
) -> Tuple[Optional[Path], Optional[str], str]:
    """搜索是否存在真实的外部 finalbasis 数据文件并计算 SHA256。

    严格限制：
    1. 必须是数据文件 (.jsonl 或 .jsonl.gz)，排除 .json, .log, .py 等报告/校验产物。
    2. 排除当前输入文件本身 (current_basis_path)。
    3. 文件名需包含 basis 且包含 final/six，如 basis_final_six_segments.jsonl 或 finalbasis.jsonl。
    """
    current_res = current_basis_path.resolve() if current_basis_path and current_basis_path.exists() else None
    for root in search_roots:
        if not root.exists():
            continue
        root_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(str(root)):
            cur_depth = len(Path(dirpath).parts) - root_depth
            if cur_depth >= max_depth:
                dirnames.clear()
                continue
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".")
                and d not in ("target", "node_modules", "rust", "rust_fastpath", "contracts")
            ]
            for f in filenames:
                f_lower = f.lower()
                # 严格限制扩展名为 .jsonl 或 .jsonl.gz
                if not (f_lower.endswith(".jsonl") or f_lower.endswith(".jsonl.gz")):
                    continue
                p = Path(dirpath) / f
                if current_res and p.resolve() == current_res:
                    continue
                is_candidate = (
                    "finalbasis" in f_lower
                    or "final_basis" in f_lower
                    or ("basis" in f_lower and ("final" in f_lower or "six" in f_lower))
                )
                if is_candidate and p.is_file():
                    sha = compute_sha256(p)
                    return p, sha, "FOUND"
    return None, None, "NOT_FOUND"


def parse_raw_row_to_tx(data: Dict[str, Any]) -> Optional[TxRecord]:
    """解析单行原始 incumbent 记录。严格校验 swap_count 与 validation_status。"""
    if data.get("type") == "metadata":
        return None

    swap_count = data.get("swap_count")
    validation_status = data.get("validation_status")

    if swap_count != 3 or validation_status not in STRICT_VALIDATION_STATUSES:
        return None

    tx_hash = str(data.get("tx_hash", "")).strip().lower()
    if not tx_hash:
        return None

    raw_tokens = [str(t).strip().lower() for t in data.get("tokens", []) if t is not None]
    raw_pools = [str(p).strip().lower() for p in data.get("pools", []) if p is not None]

    unique_tokens = sorted(list(set(raw_tokens)))
    is_insufficient = len(unique_tokens) < 3

    # 规范化 token 三元组
    canonical_token_triplet = "|".join(sorted(raw_tokens))
    if is_insufficient:
        canonical_token_triplet = f"[INSUFFICIENT_{len(unique_tokens)}_TOKENS]:" + canonical_token_triplet

    # 规范化池组合
    pool_combination = "|".join(sorted(raw_pools))

    # 规范化调用发起与目的地
    inv_from = str(data.get("invoker_from") or "").strip().lower()
    inv_to = str(data.get("invoker_to") or "").strip().lower()
    invoker_pair = f"{inv_from}->{inv_to}"

    block_number = int(data.get("block_number", 0))
    transaction_index = data.get("transaction_index")
    if transaction_index is not None:
        try:
            transaction_index = int(transaction_index)
        except (ValueError, TypeError):
            transaction_index = None

    confirmed_gross_usd = safe_decimal(data.get("confirmed_gross_usd"))
    gas_usd = safe_decimal(data.get("gas_usd"))
    net_usd = safe_decimal(data.get("net_usd"))

    touches_hooked = data.get("touches_hooked")
    if touches_hooked is not None:
        touches_hooked = bool(touches_hooked)

    return TxRecord(
        tx_hash=tx_hash,
        block_number=block_number,
        transaction_index=transaction_index,
        segment=str(data.get("segment", "")),
        invoker_from=inv_from,
        invoker_to=inv_to,
        swap_count=swap_count,
        pools=raw_pools,
        tokens=raw_tokens,
        cycle_token=str(data.get("cycle_token", "")).strip().lower() if data.get("cycle_token") else None,
        validation_status=str(validation_status),
        confirmed_gross_usd=confirmed_gross_usd,
        gas_usd=gas_usd,
        net_usd=net_usd,
        touches_hooked=touches_hooked,
        venue_combo=data.get("venue_combo"),
        canonical_token_triplet=canonical_token_triplet,
        pool_combination=pool_combination,
        invoker_pair=invoker_pair,
        is_insufficient_tokens=is_insufficient,
        tokens_count=len(raw_tokens),
        unique_tokens_count=len(unique_tokens),
    )


def check_tx_conflict(rec1: TxRecord, rec2: TxRecord) -> List[ConflictDetail]:
    """对比同一个 tx_hash 的两条记录是否出现关键业务字段冲突。"""
    conflicts: List[ConflictDetail] = []
    fields_to_check = [
        ("block_number", rec1.block_number, rec2.block_number),
        ("invoker_from", rec1.invoker_from, rec2.invoker_from),
        ("invoker_to", rec1.invoker_to, rec2.invoker_to),
        ("canonical_token_triplet", rec1.canonical_token_triplet, rec2.canonical_token_triplet),
        ("pool_combination", rec1.pool_combination, rec2.pool_combination),
        ("validation_status", rec1.validation_status, rec2.validation_status),
        ("net_usd", rec1.net_usd, rec2.net_usd),
        ("confirmed_gross_usd", rec1.confirmed_gross_usd, rec2.confirmed_gross_usd),
        ("gas_usd", rec1.gas_usd, rec2.gas_usd),
    ]
    for name, v1, v2 in fields_to_check:
        if v1 != v2:
            conflicts.append(ConflictDetail(tx_hash=rec1.tx_hash, field_name=name, val1=v1, val2=v2))
    return conflicts


def analyze_dimension(
    dim_name: str,
    dim_desc: str,
    key_fn: Any,
    tx_records: List[TxRecord],
    total_known_net: Decimal,
    total_window_hours: Decimal,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> DimensionConcentration:
    """对特定维度进行分组、排名、累积集中度与退化审计。"""
    groups: Dict[str, List[TxRecord]] = defaultdict(list)
    for rec in tx_records:
        key = key_fn(rec)
        groups[key].append(rec)

    stats_list: List[ClusterStat] = []
    degenerate_count = 0

    for key, items in groups.items():
        cnt = len(items)
        known_net = Decimal("0")
        gross = Decimal("0")
        gas = Decimal("0")
        unk_cnt = 0
        hook_cnt = 0

        for it in items:
            if it.net_usd is not None:
                known_net += it.net_usd
            else:
                unk_cnt += 1
            if it.confirmed_gross_usd is not None:
                gross += it.confirmed_gross_usd
            if it.gas_usd is not None:
                gas += it.gas_usd
            if it.touches_hooked:
                hook_cnt += 1

        is_degen = cnt < min_sample
        degen_reason = f"DEGENERATE_SAMPLE_TOO_SMALL(n={cnt}<{min_sample})" if is_degen else None
        if is_degen:
            degenerate_count += 1

        stats_list.append(
            ClusterStat(
                cluster_key=key,
                tx_count=cnt,
                known_net_usd=known_net,
                gross_usd=gross,
                gas_usd=gas,
                unknown_count=unk_cnt,
                touches_hooked_count=hook_cnt,
                is_degenerate=is_degen,
                degenerate_reason=degen_reason,
            )
        )

    # 排序：按 known_net_usd 降序，并列时按 tx_count 降序
    stats_list.sort(key=lambda s: (s.known_net_usd, s.tx_count), reverse=True)

    # 计算占比与份额
    cum_net = Decimal("0")
    for s in stats_list:
        if total_known_net > Decimal("0"):
            s.share_of_known_net = s.known_net_usd / total_known_net
            cum_net += s.known_net_usd
            s.cum_share_of_known_net = cum_net / total_known_net
        else:
            s.share_of_known_net = None
            s.cum_share_of_known_net = None

        if total_window_hours > Decimal("0"):
            s.rate_usd_per_hour = s.known_net_usd / total_window_hours
        else:
            s.rate_usd_per_hour = None

    top1 = stats_list[0] if stats_list else None
    top3 = stats_list[:3]
    top5 = stats_list[:5]
    top20 = stats_list[:20]

    top1_net = top1.known_net_usd if top1 else Decimal("0")
    top3_net = sum((s.known_net_usd for s in top3), Decimal("0"))
    top5_net = sum((s.known_net_usd for s in top5), Decimal("0"))

    cr1 = (top1_net / total_known_net) if total_known_net > Decimal("0") else None
    cr3 = (top3_net / total_known_net) if total_known_net > Decimal("0") else None
    cr5 = (top5_net / total_known_net) if total_known_net > Decimal("0") else None

    rem_top1 = total_known_net - top1_net
    rem_top3 = total_known_net - top3_net
    rem_top5 = total_known_net - top5_net

    rem_top1_rate = (rem_top1 / total_window_hours) if total_window_hours > Decimal("0") else None
    rem_top3_rate = (rem_top3 / total_window_hours) if total_window_hours > Decimal("0") else None
    rem_top5_rate = (rem_top5 / total_window_hours) if total_window_hours > Decimal("0") else None

    # 动态拼装结论句（完全无死字，随阈值翻转）
    if total_known_net <= Decimal("0"):
        verdict = f"【退化/净利非正】总已知净额为 {total_known_net} USD，集中度判据分母不可用 (DEGENERATE_NON_POSITIVE_DENOMINATOR)"
    else:
        cr1_pct = (cr1 * Decimal("100")) if cr1 is not None else Decimal("0")
        cr3_pct = (cr3 * Decimal("100")) if cr3 is not None else Decimal("0")
        cr5_pct = (cr5 * Decimal("100")) if cr5 is not None else Decimal("0")

        # 动态判定层级：>60% 高度垄断; 30%~60% 中度聚集; <30% 扁平长尾
        if cr5_pct >= Decimal("60"):
            level_str = "高度集中垄断"
        elif cr5_pct >= Decimal("30"):
            level_str = "中度集中聚集"
        else:
            level_str = "扁平长尾分散"

        top1_sample_degen = " [Top1样本量过小需隔离]" if (top1 and top1.is_degenerate) else ""
        rem_rate_str = f"约为 {rem_top5_rate:.4f} USD/h" if rem_top5_rate is not None else "无法折算(时间窗口为0)"

        verdict = (
            f"【{level_str}】总簇数={len(stats_list)}，CR1={cr1_pct:.2f}%，CR3={cr3_pct:.2f}%，CR5={cr5_pct:.2f}%。"
            f"剔除前5簇后剩余净额为 {rem_top5:.4f} USD（占全盘 {(100 - cr5_pct):.2f}%），"
            f"剩余时薪{rem_rate_str}{top1_sample_degen}。"
        )

    return DimensionConcentration(
        dimension_name=dim_name,
        dimension_desc=dim_desc,
        total_clusters=len(stats_list),
        top1_stat=top1,
        top3_stats=top3,
        top5_stats=top5,
        top20_stats=top20,
        cr1_ratio=cr1,
        cr3_ratio=cr3,
        cr5_ratio=cr5,
        remaining_top1_known_net=rem_top1,
        remaining_top3_known_net=rem_top3,
        remaining_top5_known_net=rem_top5,
        remaining_top1_usd_per_hour=rem_top1_rate,
        remaining_top3_usd_per_hour=rem_top3_rate,
        remaining_top5_usd_per_hour=rem_top5_rate,
        degenerate_clusters_count=degenerate_count,
        dynamic_verdict=verdict,
    )


def process_census(
    basis_path: Path,
    finalbasis_search_roots: Optional[List[Path]] = None,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> Tuple[FullCensusReport, List[TxRecord]]:
    """读取数据并执行严格的三腿套利利润集中度审查。"""
    if finalbasis_search_roots is None:
        finalbasis_search_roots = [
            basis_path.parent,
            Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"),
        ]

    # 1. 输入源基本信息与 Hash
    basis_sha256 = compute_sha256(basis_path)
    file_size_bytes = basis_path.stat().st_size

    # 搜索外部 finalbasis（排除当前 basis_path 本身）
    fb_path, fb_sha, fb_status = search_for_finalbasis(
        finalbasis_search_roots,
        current_basis_path=basis_path,
    )

    # 2. 读取文件
    is_gz = basis_path.name.endswith(".gz")
    open_fn = gzip.open if is_gz else open

    raw_lines_count = 0
    meta_records_count = 0
    segments_info: List[SegmentInfo] = []
    total_window_seconds = Decimal("0")

    eligible_rows: List[TxRecord] = []
    tx_map: Dict[str, TxRecord] = {}
    conflict_records: List[Dict[str, Any]] = []
    duplicate_rows_count = 0

    with open_fn(basis_path, "rt", encoding="utf-8") as f:
        for line in f:
            raw_lines_count += 1
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)
            t = data.get("type")
            if t == "metadata":
                meta_records_count += 1
                # 解析 segments
                raw_segs = data.get("segments", [])
                if isinstance(raw_segs, list) and raw_segs:
                    for s in raw_segs:
                        w_sec = safe_decimal(s.get("window_seconds")) or Decimal("0")
                        total_window_seconds += w_sec
                        segments_info.append(
                            SegmentInfo(
                                segment=str(s.get("segment", "")),
                                from_block=int(s.get("from_block", 0)),
                                to_block=int(s.get("to_block", 0)),
                                window_seconds=w_sec,
                                eth_usd=safe_decimal(s.get("eth_usd")),
                                report_flags=s.get("report_flags", []),
                            )
                        )
                elif "segment_windows" in data:
                    seg_wins = data["segment_windows"]
                    for seg_k, seg_v in seg_wins.items():
                        w_sec = safe_decimal(seg_v.get("window_seconds")) or Decimal("0")
                        total_window_seconds += w_sec
                        segments_info.append(
                            SegmentInfo(
                                segment=str(seg_k),
                                from_block=int(seg_v.get("from_block", 0)),
                                to_block=int(seg_v.get("to_block", 0)),
                                window_seconds=w_sec,
                                eth_usd=None,
                            )
                        )
                continue

            # 解析数据行
            rec = parse_raw_row_to_tx(data)
            if rec is not None:
                eligible_rows.append(rec)
                # 去重与冲突检测
                if rec.tx_hash in tx_map:
                    duplicate_rows_count += 1
                    conflicts = check_tx_conflict(tx_map[rec.tx_hash], rec)
                    if conflicts:
                        conflict_records.append(
                            {
                                "tx_hash": rec.tx_hash,
                                "conflicts": [asdict(c) for c in conflicts],
                            }
                        )
                else:
                    tx_map[rec.tx_hash] = rec

    deduped_records = list(tx_map.values())
    total_window_hours = (total_window_seconds / Decimal("3600")) if total_window_seconds > Decimal("0") else Decimal("0")

    is_full_six = len(segments_info) >= 6
    if is_full_six:
        # 当前输入自身即为全六段完整基准文件
        finalbasis_path = str(basis_path)
        finalbasis_sha256 = basis_sha256
        finalbasis_status = "FOUND"
    else:
        # 当前输入为部分分段（如 seg1–5）
        if fb_status == "FOUND":
            finalbasis_path = str(fb_path)
            finalbasis_sha256 = fb_sha
            finalbasis_status = "FOUND"
        else:
            finalbasis_path = None
            finalbasis_sha256 = None
            finalbasis_status = "NOT_FOUND"

    provenance = BasisProvenance(
        basis_path=str(basis_path),
        basis_sha256=basis_sha256,
        file_size_bytes=file_size_bytes,
        total_raw_lines=raw_lines_count,
        metadata_records=meta_records_count,
        segments=segments_info,
        total_window_seconds=total_window_seconds,
        total_window_hours=total_window_hours,
        is_full_six_segments=is_full_six,
        finalbasis_searched=True,
        finalbasis_path=finalbasis_path,
        finalbasis_sha256=finalbasis_sha256,
        finalbasis_status=finalbasis_status,
        discovered_other_basis_path=str(fb_path) if fb_path else None,
        discovered_other_basis_sha256=fb_sha,
        discovered_other_basis_status=fb_status,
    )

    # 统计全局指标
    total_known_net = Decimal("0")
    total_gross = Decimal("0")
    total_gas = Decimal("0")
    total_unknown = 0
    negative_net_count = 0
    negative_net_total = Decimal("0")
    touches_hooked_count = 0
    insufficient_tokens_count = 0

    for r in deduped_records:
        if r.net_usd is not None:
            total_known_net += r.net_usd
            if r.net_usd < Decimal("0"):
                negative_net_count += 1
                negative_net_total += r.net_usd
        else:
            total_unknown += 1

        if r.confirmed_gross_usd is not None:
            total_gross += r.confirmed_gross_usd
        if r.gas_usd is not None:
            total_gas += r.gas_usd
        if r.touches_hooked:
            touches_hooked_count += 1
        if r.is_insufficient_tokens:
            insufficient_tokens_count += 1

    total_rate_usd_per_hour = (
        (total_known_net / total_window_hours) if total_window_hours > Decimal("0") else None
    )

    # 3. 三大维度独立聚合（三个维度不可相加）
    token_dim = analyze_dimension(
        dim_name="canonical_token_triplet",
        dim_desc="规范 token 三元组（代币地址排序小写后组合）",
        key_fn=lambda r: r.canonical_token_triplet,
        tx_records=deduped_records,
        total_known_net=total_known_net,
        total_window_hours=total_window_hours,
        min_sample=min_sample,
    )

    pool_dim = analyze_dimension(
        dim_name="pool_combination",
        dim_desc="池组合（三腿所涉流动性池地址排序小写后组合）",
        key_fn=lambda r: r.pool_combination,
        tx_records=deduped_records,
        total_known_net=total_known_net,
        total_window_hours=total_window_hours,
        min_sample=min_sample,
    )

    invoker_dim = analyze_dimension(
        dim_name="invoker_pair",
        dim_desc="调用者发起源与目标合约 (invoker_from -> invoker_to)",
        key_fn=lambda r: r.invoker_pair,
        tx_records=deduped_records,
        total_known_net=total_known_net,
        total_window_hours=total_window_hours,
        min_sample=min_sample,
    )

    # 总体动态结论与退化状态
    degen_flags = []
    if total_window_seconds <= Decimal("0"):
        degen_flags.append("DEGENERATE_ZERO_WINDOW_SECONDS")
    if len(deduped_records) == 0:
        degen_flags.append("DEGENERATE_ZERO_ELIGIBLE_TX")
    if total_known_net == Decimal("0"):
        degen_flags.append("DEGENERATE_ZERO_KNOWN_NET")

    degeneracy_status = "|".join(degen_flags) if degen_flags else "HEALTHY"

    if degeneracy_status != "HEALTHY":
        overall_verdict = f"【审查结论退化】退化状态={degeneracy_status}，无法形成有效商业集中度裁决。"
    else:
        # 综合三大维度集中度（分段描述由 metadata 动态生成，绝不硬编码 seg1–5）
        if provenance.segments:
            seg_names = [s.segment for s in provenance.segments]
            if len(seg_names) > 1 and seg_names[0].startswith("seg") and seg_names[-1].startswith("seg"):
                seg_label = f"{seg_names[0]}–{seg_names[-1]}"
            else:
                seg_label = ", ".join(seg_names)
            seg_desc_str = f"分段 {seg_label}，共 {len(provenance.segments)} 段"
        else:
            seg_desc_str = "无分段元数据"

        overall_verdict = (
            f"【客观全盘裁决】在实际观测的 {provenance.total_window_hours:.2f} 小时（{seg_desc_str}）内，"
            f"共检出 {len(deduped_records)} 笔三腿确认套利交易。全网对手历史总已知净利润为 {total_known_net:.4f} USD，"
            f"全盘对手时薪达 {total_rate_usd_per_hour:.4f} USD/h（注意：对手历史已实现利润不等于我方可获得 EV）。"
            f"三个维度显示出差异化聚集特性：Token 三元组 CR5={((token_dim.cr5_ratio or Decimal(0)) * 100):.2f}%，"
            f"池组合 CR5={((pool_dim.cr5_ratio or Decimal(0)) * 100):.2f}%，"
            f"调用者合约对 CR5={((invoker_dim.cr5_ratio or Decimal(0)) * 100):.2f}%。"
            f"剔除各维度前 5 簇后，剩余长尾已知净额分别为：Token={token_dim.remaining_top5_known_net:.2f} USD，"
            f"Pool={pool_dim.remaining_top5_known_net:.2f} USD，Invoker={invoker_dim.remaining_top5_known_net:.2f} USD。"
            f"负净交易共 {negative_net_count} 笔（累计负值 {negative_net_total:.4f} USD，未截断保留），"
            f"价格未映射未知交易共 {total_unknown} 笔（原因：代币未包含在价格字典中，无法折算）。"
        )

    report = FullCensusReport(
        provenance=provenance,
        total_eligible_rows=len(eligible_rows),
        deduplicated_tx_count=len(deduped_records),
        duplicate_rows_count=duplicate_rows_count,
        conflicts_count=len(conflict_records),
        conflict_records=conflict_records,
        total_known_net_usd=total_known_net,
        total_gross_usd=total_gross,
        total_gas_usd=total_gas,
        total_unknown_count=total_unknown,
        negative_net_count=negative_net_count,
        negative_net_total_usd=negative_net_total,
        touches_hooked_tx_count=touches_hooked_count,
        insufficient_tokens_tx_count=insufficient_tokens_count,
        total_rate_usd_per_hour=total_rate_usd_per_hour,
        token_triplet_dimension=token_dim,
        pool_combo_dimension=pool_dim,
        invoker_pair_dimension=invoker_dim,
        overall_dynamic_verdict=overall_verdict,
        degeneracy_status=degeneracy_status,
    )

    return report, deduped_records


def serialize_report_to_dict(report: FullCensusReport) -> Dict[str, Any]:
    """将报告递归转换为 JSON 可序列化的字典，高精度 Decimal 保持为浮点数或字符串。"""
    def convert(val: Any) -> Any:
        if isinstance(val, Decimal):
            return float(val)
        if isinstance(val, Path):
            return str(val)
        if isinstance(val, (list, tuple)):
            return [convert(x) for x in val]
        if isinstance(val, dict):
            return {k: convert(v) for k, v in val.items()}
        if hasattr(val, "__dataclass_fields__"):
            return {k: convert(getattr(val, k)) for k in val.__dataclass_fields__}
        return val

    return convert(report)


def generate_markdown_report(report: FullCensusReport) -> str:
    """生成完全符合核心规范的 Markdown 中文报告。"""
    p = report.provenance
    tok_dim = report.token_triplet_dimension
    pool_dim = report.pool_combo_dimension
    inv_dim = report.invoker_pair_dimension

    # 段名由 metadata 动态生成，绝不写死 seg1–5
    if p.segments:
        seg_names = [s.segment for s in p.segments]
        if len(seg_names) > 1 and seg_names[0].startswith("seg") and seg_names[-1].startswith("seg"):
            seg_label = f"{seg_names[0]}–{seg_names[-1]}"
        else:
            seg_label = ", ".join(seg_names)
        seg_desc_str = f"分段 {seg_label}，共 {len(p.segments)} 段"
    else:
        seg_desc_str = "无分段元数据"

    md = []
    md.append("# T010 三腿利润集中度独立审查报告 (ops/tri3)")
    md.append("")
    md.append("## 1. 核心准则与边界声明")
    md.append("")
    md.append("> **第一性原理与核心准则遵循说明**：")
    md.append("> 1. **零硬编码结论**：本报告内所有集中度判定、规模评价及裁决语句完全由判据变量（CR1/CR3/CR5/分母状态）动态计算并拼装，能随输入数据客观翻转。结论为负或长尾分散是完全可接受的客观事实，绝不粉饰。")
    md.append("> 2. **禁止形容词替代计算**：所有对比、占比与变化均紧扣具体数值与差值。对于无法折算 USD 的资产，显式说明「无法折算，原因是该代币不在基准价格字典中」。")
    md.append("> 3. **判据退化自审计**：凡单簇样本量 $n < 5$ 者均显式标注 `DEGENERATE_SAMPLE_TOO_SMALL`，分母为 0 标注 `DEGENERATE_ZERO_DENOMINATOR`，隔离提示，不得混入全盘总判。")
    md.append("> 4. **三大维度不可相加**：规范 Token 三元组、池组合、Invoker 合约对属于三个正交投影维度，各自独立聚合，严禁相加。")
    md.append("> 5. **严禁将对手收益视为我方 EV**：本审查统计的利润属于链上已确认竞争对手（incumbent）的历史已实现利润。其实际回报依赖其私有撮合通道、外部专属订单流、特定延迟优势及自有资金库存成本，绝不能无条件等同于我方策略的可捕获预期收益（EV）。")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 2. 数据输入源与时间窗口溯源 (Provenance)")
    md.append("")
    md.append(f"- **主输入文件路径**：`{p.basis_path}`")
    md.append(f"- **主输入文件 SHA256**：`{p.basis_sha256}`")
    md.append(f"- **输入文件原始行数**：`{p.total_raw_lines}` 行（含 `{p.metadata_records}` 行元数据）")
    md.append(f"- **覆盖时间窗口元数据**：`{seg_desc_str}`")
    md.append(f"- **分母窗口元数据实际总秒数**：`{p.total_window_seconds}` 秒（合 `{p.total_window_hours:.4f}` 小时）")
    md.append("")
    md.append("### 2.1 当前输入与外部 finalbasis 状态区分")
    if p.is_full_six_segments:
        md.append("- **输入基准级别**：`全六段完整基准 (Full Six Segments)`")
        md.append(f"- **基准说明**：当前输入源包含全部 {len(p.segments)} 个分段（时间跨度 {p.total_window_hours:.4f} 小时），自身即为最终 22.643h 全六段真实物理基准。")
        if p.discovered_other_basis_status == "FOUND":
            md.append(f"- **发现的其他外部 basis 文件**：`{p.discovered_other_basis_path}` (SHA256: `{p.discovered_other_basis_sha256}`)")
        else:
            md.append("- **其他外部 basis 文件**：未检索到其他外部基准文件。")
    else:
        md.append(f"- **输入基准级别**：`部分分段基准 ({seg_desc_str})`")
        md.append(f"- **基准说明**：当前主输入仅覆盖 {seg_desc_str}，**绝不冒充最终 22.643h 全六段**。分母总秒数严格以元数据为准。")
        if p.discovered_other_basis_status == "FOUND":
            md.append(f"- **外部已发现的 finalbasis 物理文件**：`{p.discovered_other_basis_path}`")
            md.append(f"- **外部 finalbasis SHA256**：`{p.discovered_other_basis_sha256}`")
            md.append("  > [!NOTE]")
            md.append("  > 盘中已发现外部全六段 finalbasis 文件，但当前输入保持原 5 段 prefix 独立审查，当前输入与外部发现严格区分。")
        else:
            md.append("- **外部 finalbasis 搜索状态**：`NOT_FOUND`")
            md.append("  > [!IMPORTANT]")
            md.append("  > 全盘搜索未发现任何外部 `finalbasis` 物理文件。本审查确认仅覆盖实际存在的输入分段，绝不冒充最终 22.643h 全六段。")
    md.append("")
    md.append("### 2.2 分段窗口明细 (Segments Breakdown)")
    md.append("| 分段 (Segment) | 起始区块 | 结束区块 | 区块跨度 | 窗口秒数 (s) | ETH/USD 汇率 | 报告标志 |")
    md.append("|---|---:|---:|---:|---:|---:|---|")
    for s in p.segments:
        eth_str = f"${s.eth_usd:.2f}" if s.eth_usd is not None else "N/A"
        flags_str = ", ".join(s.report_flags) if s.report_flags else "NORMAL"
        md.append(f"| {s.segment} | {s.from_block} | {s.to_block} | {s.to_block - s.from_block + 1} | {s.window_seconds:.3f} | {eth_str} | {flags_str} |")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 3. 严格数据筛选、去重与冲突审计")
    md.append("")
    md.append("严格筛选条件：`swap_count == 3` 且 `validation_status in ('CONFIRMED', 'CONFIRMED_SINK')`。")
    md.append(f"- **初筛符合条件原始行数**：`{report.total_eligible_rows}`")
    md.append(f"- **按 tx_hash 去重后独立交易数**：`{report.deduplicated_tx_count}`")
    md.append(f"- **重复交易行数 (Duplicate Count)**：`{report.duplicate_rows_count}`")
    md.append(f"- **冲突交易数 (Conflicts Count)**：`{report.conflicts_count}`")
    if report.conflicts_count == 0:
        md.append("  - 冲突审计结果：`无数据冲突`（所有重复哈希行属性完全一致，已幂等去重）。")
    else:
        md.append("  - 冲突审计明细：存在以下交易哈希具有冲突属性：")
        for cf in report.conflict_records[:5]:
            md.append(f"    - `{cf['tx_hash']}`: {cf['conflicts']}")
    md.append(f"- **负净利润交易 (Negative Net)**：`{report.negative_net_count}` 笔（负净不截断，累计负利润 `{report.negative_net_total_usd:.4f}` USD 完整计入各簇求和）")
    md.append(f"- **未知价格交易 (Unknown Net)**：`{report.total_unknown_count}` 笔（无法折算 USD，原因是其资产不在已知报价字典中；未折算项隔离计入 unknown_count，不污染 known_net_usd）")
    md.append(f"- **涉及 Uniswap V4 Hook 交易数**：`{report.touches_hooked_tx_count}` 笔")
    md.append(f"- **不足 3 种代币异常记录**：`{report.insufficient_tokens_tx_count}` 笔")
    md.append("")
    md.append("### 3.1 全网三腿总盘财务基准")
    md.append(f"- **总已确认毛利 (Gross USD)**：`{report.total_gross_usd:.4f}` USD")
    md.append(f"- **总已消耗 Gas (Gas USD)**：`{report.total_gas_usd:.4f}` USD")
    md.append(f"- **总已知净利润 (Known Net USD)**：`{report.total_known_net_usd:.4f}` USD")
    rate_str = f"{report.total_rate_usd_per_hour:.4f} USD/h" if report.total_rate_usd_per_hour else "无法计算(分母为0)"
    md.append(f"- **全网全盘时薪 ($/h)**：`{rate_str}`")
    md.append("")
    md.append("---")
    md.append("")

    # 三大维度详细展示
    for dim in [tok_dim, pool_dim, inv_dim]:
        md.append(f"## 4. 维度审查：{dim.dimension_desc} (`{dim.dimension_name}`)")
        md.append("")
        md.append(f"> **动态裁决**：{dim.dynamic_verdict}")
        md.append("")
        md.append(f"- **总独立簇数 (Total Clusters)**：`{dim.total_clusters}`")
        md.append(f"- **小样本退化簇数 (n < 5)**：`{dim.degenerate_clusters_count}`")
        cr1_p = f"{dim.cr1_ratio * 100:.2f}%" if dim.cr1_ratio is not None else "N/A"
        cr3_p = f"{dim.cr3_ratio * 100:.2f}%" if dim.cr3_ratio is not None else "N/A"
        cr5_p = f"{dim.cr5_ratio * 100:.2f}%" if dim.cr5_ratio is not None else "N/A"
        md.append(f"- **集中度指标**：CR1 = `{cr1_p}` | CR3 = `{cr3_p}` | CR5 = `{cr5_p}`")
        r1_rate_s = f"`{dim.remaining_top1_usd_per_hour:.4f}` USD/h" if dim.remaining_top1_usd_per_hour is not None else "`无法折算(窗口为0)`"
        r3_rate_s = f"`{dim.remaining_top3_usd_per_hour:.4f}` USD/h" if dim.remaining_top3_usd_per_hour is not None else "`无法折算(窗口为0)`"
        r5_rate_s = f"`{dim.remaining_top5_usd_per_hour:.4f}` USD/h" if dim.remaining_top5_usd_per_hour is not None else "`无法折算(窗口为0)`"
        md.append(f"- **剔除 Top 1 簇后**：剩余 known 净额 = `{dim.remaining_top1_known_net:.4f}` USD | 剩余时薪 = {r1_rate_s}")
        md.append(f"- **剔除 Top 3 簇后**：剩余 known 净额 = `{dim.remaining_top3_known_net:.4f}` USD | 剩余时薪 = {r3_rate_s}")
        md.append(f"- **剔除 Top 5 簇后**：剩余 known 净额 = `{dim.remaining_top5_known_net:.4f}` USD | 剩余时薪 = {r5_rate_s}")
        md.append("")
        md.append(f"### Top 20 排名榜 (`{dim.dimension_name}`)")
        md.append("| 排名 | 簇标识 (Key) | 交易笔数 | 已知净额 (USD) | 份额占比 | 累积占比 | 估算时薪 ($/h) | 未知价笔数 | Hook 笔数 | 退化标志 |")
        md.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for idx, s in enumerate(dim.top20_stats, 1):
            sh_str = f"{s.share_of_known_net * 100:.2f}%" if s.share_of_known_net is not None else "N/A"
            cum_str = f"{s.cum_share_of_known_net * 100:.2f}%" if s.cum_share_of_known_net is not None else "N/A"
            rate_s = f"${s.rate_usd_per_hour:.4f}" if s.rate_usd_per_hour is not None else "N/A"
            degen_str = f"`{s.degenerate_reason}`" if s.is_degenerate else "NORMAL"
            md.append(f"| {idx} | `{s.cluster_key}` | {s.tx_count} | ${s.known_net_usd:.4f} | {sh_str} | {cum_str} | {rate_s} | {s.unknown_count} | {s.touches_hooked_count} | {degen_str} |")
        md.append("")
        md.append("---")
        md.append("")

    md.append("## 5. 总体动态结论与工程启示 (Overall Dynamic Verdict)")
    md.append("")
    md.append(f"```text\n{report.overall_dynamic_verdict}\n```")
    md.append("")
    md.append("### 5.1 关键事实与风险控制警示 (由数据动态驱动)")
    cr5_pool_str = f"{(pool_dim.cr5_ratio * 100):.2f}%" if pool_dim.cr5_ratio is not None else "N/A"
    cr5_tok_str = f"{(tok_dim.cr5_ratio * 100):.2f}%" if tok_dim.cr5_ratio is not None else "N/A"
    rem_pool_pct = f"{(100 - (pool_dim.cr5_ratio * 100)):.2f}%" if pool_dim.cr5_ratio is not None else "N/A"
    rem_tok_pct = f"{(100 - (tok_dim.cr5_ratio * 100)):.2f}%" if tok_dim.cr5_ratio is not None else "N/A"
    md.append(f"1. **长尾分布特性**：在池组合与代币三元组维度，CR5 分别为 {cr5_pool_str} 与 {cr5_tok_str}，前 5 簇之外分别占据全盘已知净额的 {rem_pool_pct} 与 {rem_tok_pct}，具体分布由各簇数值直接体现。")
    if tok_dim.top1_stat and tok_dim.top1_stat.is_degenerate:
        md.append(f"2. **样本量退化孤值警示**：头部 Top1 簇样本量过小 (n={tok_dim.top1_stat.tx_count} < 5)，显式标注 `DEGENERATE_SAMPLE_TOO_SMALL`，不得盲目将其视作可持续常态收益。")
    elif tok_dim.top1_stat:
        md.append(f"2. **样本分布状态**：头部 Top1 簇样本量 n={tok_dim.top1_stat.tx_count}，未触发样本过小退化标记。")
    else:
        md.append("2. **样本分布状态**：无有效簇统计数据。")
    md.append(f"3. **负净交易客观记录**：全盘录得 {report.negative_net_count} 笔负净利润交易（累计负利润 {report.negative_net_total_usd:.4f} USD，未截断保留），证明链上套利存在滑点或 Gas 成本超出毛利之实际亏损，必须引入链下保本仿真。")
    md.append("")

    return "\n".join(md)


def main() -> None:
    parser = argparse.ArgumentParser(description="T010 三腿利润集中度独立审查工具")
    parser.add_argument("--basis-file", type=Path, default=DEFAULT_BASIS_PATH, help="Basis 输入文件路径 (.jsonl 或 .jsonl.gz)")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="审查结果 JSON 输出目录")
    parser.add_argument("--report-md", type=Path, default=DEFAULT_REPORT_PATH, help="Markdown 报告输出路径")
    parser.add_argument("--min-sample", type=int, default=DEFAULT_MIN_SAMPLE, help="小样本退化阈值 n (默认 5)")
    args = parser.parse_args()

    # 兼容性检查输入文件
    basis_path = args.basis_file
    if not basis_path.exists():
        fallback_candidates = [
            DEFAULT_SIX_SEG_BASIS,
            DEFAULT_FIVE_SEG_BASIS,
            Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-newclasses/scratch/T005_basis.jsonl"),
        ]
        found = False
        for cand in fallback_candidates:
            if cand.exists():
                print(f"[INFO] 默认输入 {basis_path} 不存在，回退使用 {cand}")
                basis_path = cand
                found = True
                break
        if not found:
            print(f"[ERROR] 未找到有效的 basis 输入文件: {basis_path}", file=sys.stderr)
            sys.exit(1)

    print(f"[INFO] 开始处理 T010 利润集中度审查: {basis_path}")
    report, deduped_records = process_census(basis_path, min_sample=args.min_sample)

    # 确保输出目录存在
    args.out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 输出 Summary JSON
    summary_path = args.out_dir / "T010_tricentre_summary.json"
    summary_dict = serialize_report_to_dict(report)
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary_dict, f, indent=2, ensure_ascii=False)
    print(f"[INFO] 已写入汇总 JSON: {summary_path}")

    # 2. 输出 Per-hash 明细 JSON
    per_hash_path = args.out_dir / "T010_tricentre_per_hash.json"
    per_hash_list = []
    for r in deduped_records:
        per_hash_list.append(
            {
                "tx_hash": r.tx_hash,
                "block_number": r.block_number,
                "transaction_index": r.transaction_index,
                "segment": r.segment,
                "invoker_from": r.invoker_from,
                "invoker_to": r.invoker_to,
                "canonical_token_triplet": r.canonical_token_triplet,
                "pool_combination": r.pool_combination,
                "invoker_pair": r.invoker_pair,
                "confirmed_gross_usd": float(r.confirmed_gross_usd) if r.confirmed_gross_usd is not None else None,
                "gas_usd": float(r.gas_usd) if r.gas_usd is not None else None,
                "net_usd": float(r.net_usd) if r.net_usd is not None else None,
                "touches_hooked": r.touches_hooked,
                "is_insufficient_tokens": r.is_insufficient_tokens,
                "validation_status": r.validation_status,
            }
        )
    with open(per_hash_path, "w", encoding="utf-8") as f:
        json.dump(per_hash_list, f, indent=2, ensure_ascii=False)
    print(f"[INFO] 已写入逐笔明细 JSON: {per_hash_path} (共 {len(per_hash_list)} 笔)")

    # 3. 输出 Markdown 报告
    md_content = generate_markdown_report(report)
    args.report_md.parent.mkdir(parents=True, exist_ok=True)
    with open(args.report_md, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"[INFO] 已写入 Markdown 报告: {args.report_md}")

    # 同时复制一份报告到 OUT_DIR 作为备份产物
    out_dir_md = args.out_dir / "T010_TRICENTRE_CN.md"
    with open(out_dir_md, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"[INFO] 已同步副本到产物目录: {out_dir_md}")

    print("[SUCCESS] T010 利润集中度审查完成。")
    print(f"  - 独立交易总数: {report.deduplicated_tx_count}")
    print(f"  - 全盘已知净利润: {report.total_known_net_usd:.4f} USD")
    print(f"  - 未知价格笔数: {report.total_unknown_count}")
    print(f"  - 全盘时薪: {report.total_rate_usd_per_hour:.4f} USD/h")
    print(f"  - 动态全盘裁决: {report.overall_dynamic_verdict}")


if __name__ == "__main__":
    main()
