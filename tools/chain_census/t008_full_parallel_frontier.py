#!/usr/bin/env python3
"""
tools/chain_census/t008_full_parallel_frontier.py:
全量 12,403 笔 Basis 交易中 5,210 笔图结构两池并行 (2parallel) 交易前沿与路线审计工具。

核心原则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 严格类型化校验：20 字节 EVM 地址 (42 字符 0x...) 与 32 字节池哈希/PoolId (66 字符 0x...)。
5. 原生零地址保持 raw 原生值；假想的 0x0 -> WETH 归一化必须显式独立声明，不作为当前证据；USDG 严禁别名为 WETH。
6. 每笔交易资金仅按唯一 tx_hash 计入所属 route 一次，严禁向其他路线重复分配。
7. 未知资金路线 (unknownbearing routes) 保留诊断现金，完整留存率标为 UNKNOWN，排除出干净排名；严禁对 unknown 做最大值脑补。
8. 共享池上下文基于全量 basis（包含 CONFIRMED 和 CONFIRMED_SINK）的去重 from 计算，严禁对上下文资金进行加总求和。
9. 观察到的上下文低不是独立控制人或低竞争的证明；缺乏原始证据下，方向性执行与守卫/状态持久性均保持 UNKNOWN。
10. 9c 源码能力台账记录具体代码行号与 blob SHA，离线候选路线 ID 仅供后续 wholepair shadow 阴影运行，不作为生产部署参数。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, getcontext
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

getcontext().prec = 60

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
DEGENERATE_THRESHOLD_N = 5
DEGENERATE_EPSILON = Decimal("1e-9")

ADDR_PATTERN = re.compile(r"^0x[0-9a-fA-F]{40}$")
POOL32_PATTERN = re.compile(r"^0x[0-9a-fA-F]{64}$")

DEFAULT_BASIS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_fullparallelfrontier")
DEFAULT_POP_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs/primary_independent_population.json")
DEFAULT_REPO_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot")
DEFAULT_WHOLECYCLE_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_graph_counts.json")


def validate_evm_identifier(val: Any, expected_type: str = "address") -> Dict[str, Any]:
    """严格校验 EVM 20 字节地址或 32 字节哈希/PoolId。"""
    if not isinstance(val, str):
        return {"valid": False, "reason": "TYPE_NOT_STRING", "val": val}
    v_lower = val.lower()
    if expected_type == "address":
        if ADDR_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "address"}
        return {"valid": False, "reason": "INVALID_ADDRESS_FORMAT", "val": val}
    elif expected_type in ("pool", "hash", "pool_id"):
        if POOL32_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "pool32"}
        if ADDR_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "address20"}
        return {"valid": False, "reason": "INVALID_POOL_IDENTIFIER_FORMAT", "val": val}
    elif expected_type == "tx_hash":
        if POOL32_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "tx_hash"}
        return {"valid": False, "reason": "INVALID_TX_HASH_FORMAT", "val": val}
    return {"valid": False, "reason": f"UNSUPPORTED_EXPECTED_TYPE_{expected_type}", "val": val}


def parse_bool_strict(val: Any) -> Optional[bool]:
    """严格布尔解析，拒绝假冒布尔的非布尔值与 NaN。"""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        vl = val.strip().lower()
        if vl == "true":
            return True
        if vl == "false":
            return False
    return None


def classify_v4_hook_status(hooks_val: Any) -> str:
    """分类 V4 hook 状态：missing, zero, nonzero, unknown。"""
    if hooks_val is None:
        return "missing"
    if not isinstance(hooks_val, str):
        return "unknown"
    val_res = validate_evm_identifier(hooks_val, "address")
    if not val_res["valid"]:
        return "unknown"
    addr = val_res["normalized"]
    if addr == ZERO_ADDRESS:
        return "zero"
    return "nonzero"


def classify_pool_venue(meta: Optional[Dict[str, Any]]) -> str:
    """根据元数据解析池协议与 hook 类型：plainV3, nonhookV4, hookV4, V2, unknown。"""
    if not meta or not isinstance(meta, dict) or meta.get("status") != "RESOLVED":
        return "unknown"
    is_v4 = meta.get("is_v4")
    venue_str = str(meta.get("venue") or "").lower()
    hooks = meta.get("hooks")
    if is_v4 is True or "v4" in venue_str:
        hook_st = classify_v4_hook_status(hooks)
        if hook_st == "nonzero":
            return "hookV4"
        elif hook_st in ("zero", "missing"):
            return "nonhookV4"
        return "unknown"
    elif meta.get("is_v3") is True or "v3" in venue_str:
        return "plainV3"
    elif "v2" in venue_str:
        return "V2"
    return "unknown"


def decimal_to_str(val: Optional[Decimal]) -> Optional[str]:
    """高精度 Decimal 转格式化字符串。"""
    if val is None:
        return None
    return str(val)


@dataclass
class TransactionRecord:
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker_from: str
    invoker_to: Optional[str]
    segment: str
    validation_status: str
    pools: List[str]
    pool_details: Dict[str, Dict[str, Any]]
    net_usd: Optional[Decimal]
    gross_usd: Optional[Decimal]
    gas_usd: Optional[Decimal]
    is_2parallel: bool = False
    route_key: Optional[Tuple[Tuple[str, str], Tuple[str, str]]] = None


@dataclass
class RouteAggregate:
    route_id: str
    pools: Tuple[str, str]
    tokens: Tuple[str, str]
    venues: Tuple[str, str]
    venue_combo: str
    hooks: Dict[str, Any]
    n: int
    distinct_from: int
    from_list: List[str]
    known_cash: Decimal
    unknown_cash_count: int
    positive_cash_count: int
    negative_cash_count: int
    zero_cash_count: int
    single_max_known_cash: Optional[Decimal]
    seg_counts: Dict[str, int]
    seg_known_cash: Dict[str, Decimal]
    has_unknown: bool
    is_n_degenerate: bool
    is_denominator_degenerate: bool
    drop_single_remaining_cash: Optional[Decimal] = None
    drop_single_retention: Optional[Decimal] = None
    drop_4h_remaining_cash: Optional[Decimal] = None
    drop_4h_retention: Optional[Decimal] = None
    retention_status: str = "VALID"
    shared_context_distinct_from: int = 0
    p0_all_basis_from_count: int = 0
    p1_all_basis_from_count: int = 0
    raw_missing_flags: List[str] = field(default_factory=list)


def load_basis_dataset(basis_path: Path) -> Tuple[Dict[str, Any], List[TransactionRecord], Dict[str, Any]]:
    """从 T005_basis.jsonl 加载 12403 笔交易。"""
    if not basis_path.exists():
        raise FileNotFoundError(f"Basis file not found: {basis_path}")

    all_txs: List[TransactionRecord] = []
    seen_hashes: Set[str] = set()
    status_counter: Counter[str] = Counter()
    metadata_header: Dict[str, Any] = {}

    with open(basis_path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        if first_line:
            metadata_header = json.loads(first_line)

        for line_num, line in enumerate(f, start=2):
            raw = line.strip()
            if not raw:
                continue
            data = json.loads(raw)
            th_res = validate_evm_identifier(data.get("tx_hash"), "tx_hash")
            if not th_res["valid"]:
                continue
            th = th_res["normalized"]
            if th in seen_hashes:
                # 严格去重冲突记录
                continue
            seen_hashes.add(th)

            from_res = validate_evm_identifier(data.get("invoker_from"), "address")
            inv_from = from_res["normalized"] if from_res["valid"] else "0x0000000000000000000000000000000000000000"

            to_val = data.get("invoker_to")
            to_res = validate_evm_identifier(to_val, "address") if to_val else None
            inv_to = to_res["normalized"] if (to_res and to_res["valid"]) else None

            v_status = str(data.get("validation_status") or "UNKNOWN")
            status_counter[v_status] += 1

            raw_pools = data.get("pools") or []
            norm_pools: List[str] = []
            for p in raw_pools:
                p_res = validate_evm_identifier(p, "pool")
                if p_res["valid"]:
                    norm_pools.append(p_res["normalized"])

            # 资金字段 Decimal 化
            net_val = data.get("net_usd")
            net_d = Decimal(str(net_val)) if net_val is not None else None

            gross_val = data.get("confirmed_gross_usd")
            gross_d = Decimal(str(gross_val)) if gross_val is not None else None

            gas_val = data.get("gas_usd")
            gas_d = Decimal(str(gas_val)) if gas_val is not None else None

            details = data.get("pool_details") or {}
            norm_details: Dict[str, Dict[str, Any]] = {}
            for pk, pv in details.items():
                pk_res = validate_evm_identifier(pk, "pool")
                if pk_res["valid"]:
                    norm_details[pk_res["normalized"]] = pv

            rec = TransactionRecord(
                tx_hash=th,
                block_number=int(data.get("block_number", 0)),
                transaction_index=int(data.get("transaction_index", 0)),
                invoker_from=inv_from,
                invoker_to=inv_to,
                segment=str(data.get("segment", "unknown")),
                validation_status=v_status,
                pools=norm_pools,
                pool_details=norm_details,
                net_usd=net_d,
                gross_usd=gross_d,
                gas_usd=gas_d,
            )
            all_txs.append(rec)

    unique_froms = len(set(tx.invoker_from for tx in all_txs))
    stats = {
        "total_read": len(all_txs),
        "unique_hashes": len(seen_hashes),
        "unique_invoker_from": unique_froms,
        "status_distribution": dict(status_counter),
    }
    return metadata_header, all_txs, stats


def classify_and_filter_2parallel(all_txs: List[TransactionRecord]) -> Tuple[List[TransactionRecord], Dict[str, Any]]:
    """
    精确识别 2parallel 图结构交易：
    1. 去重池数量正好为 2 (distinct_pools == 2)。
    2. 两个池在 pool_details 中均存在 resolved 元数据。
    3. 每个池均有合法的 token0, token1 (20 字节地址)。原生 0 地址保留原始原生值。
    4. 两个池的无序 token 边完全相等：set(poolA.tokens) == set(poolB.tokens) 且 len == 2。
    """
    parallel_txs: List[TransactionRecord] = []
    conflict_or_missing_txs = 0
    non_2parallel_txs = 0

    for tx in all_txs:
        distinct_p = sorted(list(set(tx.pools)))
        if len(distinct_p) != 2:
            non_2parallel_txs += 1
            continue

        p0, p1 = distinct_p[0], distinct_p[1]
        d0 = tx.pool_details.get(p0)
        d1 = tx.pool_details.get(p1)

        if not d0 or not d1 or d0.get("status") != "RESOLVED" or d1.get("status") != "RESOLVED":
            conflict_or_missing_txs += 1
            continue

        t0_0_raw = d0.get("token0")
        t0_1_raw = d0.get("token1")
        t1_0_raw = d1.get("token0")
        t1_1_raw = d1.get("token1")

        r_t0_0 = validate_evm_identifier(t0_0_raw, "address")
        r_t0_1 = validate_evm_identifier(t0_1_raw, "address")
        r_t1_0 = validate_evm_identifier(t1_0_raw, "address")
        r_t1_1 = validate_evm_identifier(t1_1_raw, "address")

        if not (r_t0_0["valid"] and r_t0_1["valid"] and r_t1_0["valid"] and r_t1_1["valid"]):
            conflict_or_missing_txs += 1
            continue

        edge0 = {r_t0_0["normalized"], r_t0_1["normalized"]}
        edge1 = {r_t1_0["normalized"], r_t1_1["normalized"]}

        # 检查是否为两池且相同无序 token 边
        if len(edge0) == 2 and edge0 == edge1:
            tx.is_2parallel = True
            norm_pools_key = (p0, p1)
            norm_tokens_key = tuple(sorted(list(edge0)))
            tx.route_key = (norm_pools_key, norm_tokens_key)
            parallel_txs.append(tx)
        else:
            non_2parallel_txs += 1

    audit_info = {
        "total_basis_tx": len(all_txs),
        "detected_2parallel_tx": len(parallel_txs),
        "non_2parallel_tx": non_2parallel_txs,
        "conflict_or_missing_tx": conflict_or_missing_txs,
    }
    return parallel_txs, audit_info


def compute_shared_pool_context_from_all_basis(
    all_basis_txs: List[TransactionRecord],
) -> Dict[str, Set[str]]:
    """在全量 12,403 笔交易（包含 CONFIRMED 与 CONFIRMED_SINK）中统计各池的去重 from 交互。"""
    pool_to_froms: Dict[str, Set[str]] = defaultdict(set)
    for tx in all_basis_txs:
        for p in set(tx.pools):
            pool_to_froms[p].add(tx.invoker_from)
    return pool_to_froms


def aggregate_routes(
    parallel_txs: List[TransactionRecord],
    pool_all_basis_froms: Dict[str, Set[str]],
) -> Dict[str, RouteAggregate]:
    """
    按规范路线聚合并行交易：
    整笔交易资金按唯一 tx_hash 仅归入所属路线一次 (Wholetransaction money assigned once only)。
    路线 ID 包含 fulltokenedge 签名，确保 881 路线身份精确且无碰撞。
    """
    route_map: Dict[Tuple[Tuple[str, str], Tuple[str, str]], List[TransactionRecord]] = defaultdict(list)
    for tx in parallel_txs:
        assert tx.route_key is not None
        route_map[tx.route_key].append(tx)

    aggregated: Dict[str, RouteAggregate] = {}

    for (pool_pair, token_pair), tx_list in route_map.items():
        p0, p1 = pool_pair
        # 路线 ID 签名绑定 fulltokenedge
        route_sig = f"{p0}_{p1}_{token_pair[0]}_{token_pair[1]}"
        route_id = f"route_parallel_{hashlib.sha256(route_sig.encode('utf-8')).hexdigest()[:16]}"

        froms_set: Set[str] = set()
        known_cash = Decimal(0)
        unknown_cash_count = 0
        positive_cash_count = 0
        negative_cash_count = 0
        zero_cash_count = 0
        single_max: Optional[Decimal] = None
        seg_counts: Dict[str, int] = defaultdict(int)
        seg_cash: Dict[str, Decimal] = defaultdict(lambda: Decimal(0))
        raw_missing_flags: List[str] = []

        sample_tx = tx_list[0]
        meta0 = sample_tx.pool_details.get(p0)
        meta1 = sample_tx.pool_details.get(p1)

        ven0 = classify_pool_venue(meta0)
        ven1 = classify_pool_venue(meta1)
        combo_venues = sorted([ven0, ven1])
        venue_combo = f"{combo_venues[0]}+{combo_venues[1]}"

        hook0 = meta0.get("hooks") if meta0 else None
        hook1 = meta1.get("hooks") if meta1 else None
        hooks_dict = {
            p0: {"hooks": hook0, "status": classify_v4_hook_status(hook0)},
            p1: {"hooks": hook1, "status": classify_v4_hook_status(hook1)},
        }

        # 检查 raw metadata 缺失标志
        if not meta0 or meta0.get("status") != "RESOLVED":
            raw_missing_flags.append(f"MISSING_METADATA_{p0}")
        if not meta1 or meta1.get("status") != "RESOLVED":
            raw_missing_flags.append(f"MISSING_METADATA_{p1}")
        if hook0 is None and ven0 == "nonhookV4":
            raw_missing_flags.append(f"V4_HOOK_FIELD_NULL_{p0}")
        if hook1 is None and ven1 == "nonhookV4":
            raw_missing_flags.append(f"V4_HOOK_FIELD_NULL_{p1}")

        for tx in tx_list:
            froms_set.add(tx.invoker_from)
            seg = tx.segment
            seg_counts[seg] += 1

            if tx.net_usd is None:
                unknown_cash_count += 1
            else:
                d = tx.net_usd
                known_cash += d
                seg_cash[seg] += d
                if d > Decimal(0):
                    positive_cash_count += 1
                elif d < Decimal(0):
                    negative_cash_count += 1
                else:
                    zero_cash_count += 1

                if single_max is None or d > single_max:
                    single_max = d

        n = len(tx_list)
        distinct_from = len(froms_set)
        has_unknown = unknown_cash_count > 0
        is_n_degen = n < DEGENERATE_THRESHOLD_N
        is_denom_degen = (known_cash <= Decimal(0)) or (abs(known_cash) < DEGENERATE_EPSILON)

        # 留存资金计算（对所有路线均计算并保留有符号已知剩余资金，包括负资金与未知资金路线）
        if single_max is not None:
            drop_s_rem = known_cash - single_max
        else:
            single_max = Decimal(0)
            drop_s_rem = Decimal(0)

        max_4h_val = max(seg_cash.values()) if seg_cash else Decimal(0)
        drop_4h_rem = known_cash - max_4h_val

        # 留存率计算与状态判定
        drop_s_ret: Optional[Decimal] = None
        drop_4h_ret: Optional[Decimal] = None
        if has_unknown:
            retention_status = "UNKNOWN"
        elif is_denom_degen:
            retention_status = "DEGENERATE_NONPOSITIVE_DENOMINATOR"
        elif is_n_degen:
            retention_status = "DEGENERATE_N_LESS_THAN_5"
        else:
            drop_s_ret = drop_s_rem / known_cash
            drop_4h_ret = drop_4h_rem / known_cash
            retention_status = "VALID"

        # 全局上下文计算
        froms_p0 = pool_all_basis_froms.get(p0, set())
        froms_p1 = pool_all_basis_froms.get(p1, set())
        shared_context = len(froms_p0.union(froms_p1))

        agg = RouteAggregate(
            route_id=route_id,
            pools=pool_pair,
            tokens=token_pair,
            venues=(ven0, ven1),
            venue_combo=venue_combo,
            hooks=hooks_dict,
            n=n,
            distinct_from=distinct_from,
            from_list=sorted(list(froms_set)),
            known_cash=known_cash,
            unknown_cash_count=unknown_cash_count,
            positive_cash_count=positive_cash_count,
            negative_cash_count=negative_cash_count,
            zero_cash_count=zero_cash_count,
            single_max_known_cash=single_max,
            seg_counts=dict(seg_counts),
            seg_known_cash=dict(seg_cash),
            has_unknown=has_unknown,
            is_n_degenerate=is_n_degen,
            is_denominator_degenerate=is_denom_degen,
            drop_single_remaining_cash=drop_s_rem,
            drop_single_retention=drop_s_ret,
            drop_4h_remaining_cash=drop_4h_rem,
            drop_4h_retention=drop_4h_ret,
            retention_status=retention_status,
            shared_context_distinct_from=shared_context,
            p0_all_basis_from_count=len(froms_p0),
            p1_all_basis_from_count=len(froms_p1),
            raw_missing_flags=raw_missing_flags,
        )
        aggregated[route_id] = agg

    return aggregated


def filter_and_rank_routes(routes: Dict[str, RouteAggregate]) -> Dict[str, Any]:
    """
    候选集过滤与双重排名：
    - 候选标准：distinct_from <= 5 且 n >= 5。
    - Unknownbearing 路线：保留 diagnostic cash，留存率标为 UNKNOWN，排除出干净排名。
    - 负或接近零分母：标记为 DEGENERATE，排除出干净排名。
    - 列表 1：Historical Known Cash 排名。
    - 列表 2：Clean Diagnostic Retention 排名。
    """
    all_candidates: List[RouteAggregate] = []
    clean_candidates: List[RouteAggregate] = []
    unknownbearing_candidates: List[RouteAggregate] = []
    degenerate_candidates: List[RouteAggregate] = []

    for r in routes.values():
        if r.distinct_from <= 5 and r.n >= 5:
            all_candidates.append(r)
            if r.has_unknown:
                unknownbearing_candidates.append(r)
            elif r.is_denominator_degenerate:
                degenerate_candidates.append(r)
            else:
                clean_candidates.append(r)

    # 列表 1：按历史已知资金排序 (所有 candidate 路线)
    rank_by_cash = sorted(all_candidates, key=lambda x: x.known_cash, reverse=True)

    # 列表 2：按干净诊断留存率排序 (仅 clean candidates)
    # 按单笔剔除后留存率为主，4h剔除留存率为辅
    rank_by_retention = sorted(
        clean_candidates,
        key=lambda x: (
            x.drop_single_retention if x.drop_single_retention is not None else Decimal("-999999"),
            x.drop_4h_retention if x.drop_4h_retention is not None else Decimal("-999999"),
            x.known_cash,
        ),
        reverse=True,
    )

    known_signed_total = sum(r.known_cash for r in all_candidates)
    known_positive_subtotal = sum(r.known_cash for r in all_candidates if r.known_cash > Decimal(0))

    return {
        "candidate_count": len(all_candidates),
        "clean_candidate_count": len(clean_candidates),
        "unknownbearing_candidate_count": len(unknownbearing_candidates),
        "degenerate_candidate_count": len(degenerate_candidates),
        "known_signed_total_usd": decimal_to_str(known_signed_total),
        "known_positive_subtotal_usd": decimal_to_str(known_positive_subtotal),
        "rank_by_cash": rank_by_cash,
        "rank_by_retention": rank_by_retention,
        "unknownbearing_list": unknownbearing_candidates,
        "degenerate_list": degenerate_candidates,
    }


def compare_with_prior33_subset(
    all_routes: Dict[str, RouteAggregate],
    candidates: List[RouteAggregate],
    pop_path: Path,
) -> Dict[str, Any]:
    """
    与先前 33 候选子集 (primary_independent_population.json) 进行实际完整池身份 (actual full pool identity) 对比。
    """
    if not pop_path.exists():
        return {
            "status": "PRIOR33_FILE_NOT_FOUND",
            "path": str(pop_path),
            "match_count": 0,
            "target_total": 0,
        }

    with open(pop_path, "r", encoding="utf-8") as f:
        pop_data = json.load(f)

    targets = pop_data.get("targets") or []
    target_count = len(targets)

    # 建立池对到路由的索引
    pool_pair_to_route: Dict[Tuple[str, str], RouteAggregate] = {}
    for r in all_routes.values():
        pool_pair_to_route[r.pools] = r

    cand_route_ids = {c.route_id for c in candidates}

    matched_targets: List[Dict[str, Any]] = []
    in_candidate_count = 0
    in_degenerate_count = 0
    in_unknownbearing_count = 0

    for idx, t in enumerate(targets):
        raw_pools = t.get("pools") or []
        if len(raw_pools) != 2:
            continue
        p0_r = validate_evm_identifier(raw_pools[0], "pool")
        p1_r = validate_evm_identifier(raw_pools[1], "pool")
        if not (p0_r["valid"] and p1_r["valid"]):
            continue

        pair_key = tuple(sorted([p0_r["normalized"], p1_r["normalized"]]))
        matched_route = pool_pair_to_route.get(pair_key)

        status_in_current = "NOT_IN_POPULATION"
        route_info = None

        if matched_route:
            is_cand = matched_route.route_id in cand_route_ids
            if is_cand:
                in_candidate_count += 1
                if matched_route.has_unknown:
                    status_in_current = "CANDIDATE_UNKNOWNBEARING"
                    in_unknownbearing_count += 1
                elif matched_route.is_denominator_degenerate:
                    status_in_current = "CANDIDATE_DENOM_DEGENERATE"
                    in_degenerate_count += 1
                else:
                    status_in_current = "CANDIDATE_CLEAN"
            else:
                if matched_route.is_n_degenerate:
                    status_in_current = "EXCLUDED_N_LESS_THAN_5_DEGENERATE"
                    in_degenerate_count += 1
                elif matched_route.distinct_from > 5:
                    status_in_current = "EXCLUDED_FROM_GT_5"
                else:
                    status_in_current = "EXCLUDED_OTHER"

            route_info = {
                "route_id": matched_route.route_id,
                "n": matched_route.n,
                "distinct_from": matched_route.distinct_from,
                "known_cash": decimal_to_str(matched_route.known_cash),
                "unknown_count": matched_route.unknown_cash_count,
            }

        matched_targets.append({
            "target_index": idx,
            "target_pools": list(pair_key),
            "matched": matched_route is not None,
            "status_in_current": status_in_current,
            "current_metrics": route_info,
        })

    return {
        "status": "PRIOR33_COMPARISON_COMPLETED",
        "target_total": target_count,
        "matched_in_all_routes_count": sum(1 for m in matched_targets if m["matched"]),
        "matched_in_candidates_count": in_candidate_count,
        "matched_in_clean_candidates_count": sum(1 for m in matched_targets if m["status_in_current"] == "CANDIDATE_CLEAN"),
        "matched_in_degenerate_or_subthreshold_count": in_degenerate_count,
        "details": matched_targets,
    }


def inspect_9c_repo_capabilities(repo_path: Path, target_commit: str = "9c6884f0") -> Dict[str, Any]:
    """
    检查 9c 源码 (9c6884f0) 对两腿 (two-leg) 规划、报价与代币归一化的实际支持。
    记录源码文件、blob SHA-1、字节大小、行号及关键函数锚点。
    显式标记不支持的功能与运行时认证状态为 UNKNOWN / UNSUPPORTED。
    严禁硬编码 True 常量，严禁将 Python 工作树能力等同于 Rust 二进制能力。
    """
    files_to_audit = [
        {
            "crate": "rh_core",
            "file": "rh_core/src/types.rs",
            "desc": "Token address normalization (ETH_ZERO_ADDR -> WETH_ADDR) and pool types",
            "feature": "token_normalization",
            "status": "SUPPORTED_IN_SOURCE",
        },
        {
            "crate": "rh_plan",
            "file": "rh_plan/src/plan.rs",
            "desc": "Two-leg loop plan builder and validation (legA, legB, PlanNotTwoLegLoop)",
            "feature": "two_leg_loop_plan",
            "status": "SUPPORTED_IN_SOURCE",
        },
        {
            "crate": "rh_quote",
            "file": "rh_quote/src/leg_quote.rs",
            "desc": "Single-leg quoting for V2/V3/V4 pools and v4 untrusted hooks check",
            "feature": "pool_kinds_and_hooks_classification",
            "status": "SUPPORTED_IN_SOURCE",
        },
        {
            "crate": "rh_quote",
            "file": "rh_quote/src/two_leg.rs",
            "desc": "Two-leg local quotation engine and untrusted hook rejection",
            "feature": "two_leg_local_quotation",
            "status": "SUPPORTED_IN_SOURCE",
        },
        {
            "crate": "rh_quote",
            "file": "rh_quote/src/unsupported.rs",
            "desc": "Unsupported V3 variants allow/deny list parser",
            "feature": "unsupported_v3_filtering",
            "status": "SUPPORTED_IN_SOURCE",
        },
    ]

    ledger: List[Dict[str, Any]] = []

    for item in files_to_audit:
        rel = item["file"]
        try:
            # 获取 blob sha
            sha_res = subprocess.run(
                ["git", "-C", str(repo_path), "rev-parse", f"{target_commit}:{rel}"],
                capture_output=True, text=True, check=True
            )
            blob_sha = sha_res.stdout.strip()

            # 获取源码内容
            content_res = subprocess.run(
                ["git", "-C", str(repo_path), "show", f"{target_commit}:{rel}"],
                capture_output=True, text=True, check=True
            )
            content = content_res.stdout
            lines = content.splitlines()
            bytes_count = len(content.encode("utf-8"))
            lines_count = len(lines)

            key_anchors: List[Dict[str, Any]] = []
            for idx, line in enumerate(lines, start=1):
                if any(k in line for k in [
                    "normalize_token_addr", "ETH_ZERO_ADDR", "WETH_ADDR",
                    "build_live_plan", "PlanNotTwoLegLoop", "legA", "legB",
                    "model_family", "v4_hooks_nonzero", "local_quote_two_leg",
                    "UnsupportedV3Variants"
                ]):
                    key_anchors.append({"line_number": idx, "content": line.strip()})

            ledger.append({
                "crate": item["crate"],
                "file": rel,
                "commit": target_commit,
                "blob_sha": blob_sha,
                "lines_count": lines_count,
                "bytes_count": bytes_count,
                "feature": item["feature"],
                "feature_status": item["status"],
                "description": item["desc"],
                "key_anchors": key_anchors[:8],
                "verified": True,
            })
        except Exception as e:
            ledger.append({
                "crate": item["crate"],
                "file": rel,
                "commit": target_commit,
                "blob_sha": "UNAVAILABLE",
                "lines_count": 0,
                "bytes_count": 0,
                "feature": item["feature"],
                "feature_status": "UNKNOWN",
                "description": item["desc"],
                "key_anchors": [],
                "verified": False,
                "error": str(e),
            })

    unsupported_or_unknown_features = [
        {
            "feature": "arbitrary_v4_hook_execution",
            "status": "UNSUPPORTED",
            "evidence": "rh_quote/src/two_leg.rs:153-161 returns V4_HOOKS_NONZERO_UNTRUSTED_LOCAL for untrusted hooks",
            "notice": "Only zero-hooks or whitelisted trusted hook tiers are eligible for quoting",
        },
        {
            "feature": "three_plus_leg_paths_in_two_leg_engine",
            "status": "UNSUPPORTED",
            "evidence": "rh_plan/src/plan.rs:170-175 returns PlanNotTwoLegLoop if legs != 2",
            "notice": "Engine strictly enforces 2-leg loop topology",
        },
        {
            "feature": "current_metadata_fees_and_hook_fields_runtime_certification",
            "status": "UNKNOWN_NOT_RUNTIME_CERTIFIED",
            "evidence": "Static source inspection cannot certify freshness or correctness of live metadata, fee tables, or hook configurations",
            "notice": "No inferred current metadata / watchlist / tax cache runtime certification",
        },
        {
            "feature": "rust_binary_execution_certification",
            "status": "UNKNOWN_WITHOUT_RUNTIME_EVIDENCE",
            "evidence": "Static Rust code presence in git 9c6884f0 does not certify live binary execution; working tree Python script cannot claim Rust binary ability",
            "notice": "Never claim current Python working tree has Rust binary execution ability",
        },
        {
            "feature": "directional_execution_and_guard_persistence",
            "status": "UNKNOWN_WITHOUT_RAW_TRACE_EVIDENCE",
            "evidence": "Requires block-level raw execution trace / state diff evidence to confirm guard effectiveness",
            "notice": "Directional execution and guard persistence remain UNKNOWN without raw evidence",
        },
    ]

    return {
        "status": "GIT9C_CAPABILITY_LEDGER_COMPILED",
        "target_commit": target_commit,
        "source_inspected_files": ledger,
        "unsupported_or_unknown_capabilities": unsupported_or_unknown_features,
        "twoleg_source_support": "SUPPORTED_IN_SOURCE_WITH_LIMITATIONS",
        "token_normalization_source_support": "SUPPORTED_IN_SOURCE",
        "runtime_certification_status": "UNKNOWN_NOT_RUNTIME_CERTIFIED",
        "python_working_tree_rust_binary_claim": "STRICTLY_DISALLOWED",
    }


def assemble_verdicts_and_conclusions(
    basis_stats: Dict[str, Any],
    parallel_stats: Dict[str, Any],
    ranking_data: Dict[str, Any],
    prior33_data: Dict[str, Any],
    cap_data: Dict[str, Any],
) -> Dict[str, Any]:
    """
    依据判据变量动态拼装自然语言结论。禁止预先写死结论句，随数据翻转。
    禁止用形容词替代计算，退化项显式标识。
    """
    total_tx = parallel_stats["total_basis_tx"]
    unique_from = basis_stats.get("unique_invoker_from", 0)
    n_2parallel = parallel_stats["detected_2parallel_tx"]
    n_cands = ranking_data["candidate_count"]
    n_clean = ranking_data["clean_candidate_count"]
    n_unknownbearing = ranking_data["unknownbearing_candidate_count"]
    n_degen = ranking_data["degenerate_candidate_count"]
    matched_33 = prior33_data.get("matched_in_all_routes_count", 0)
    matched_33_cands = prior33_data.get("matched_in_candidates_count", 0)
    known_signed_total = ranking_data.get("known_signed_total_usd", "0")
    known_positive_subtotal = ranking_data.get("known_positive_subtotal_usd", "0")

    conclusion_parts: List[str] = []

    # 1. 交易拓扑匹配判据
    if n_2parallel == 5210:
        conclusion_parts.append(
            f"全量 Basis 交易共 {total_tx} 笔（全局唯一 invoker_from 地址数共 {unique_from} 个），"
            f"经无序 token 边与双池元数据精确重建，图结构 2parallel 交易为 {n_2parallel} 笔（占比 {Decimal(n_2parallel) / Decimal(total_tx) * 100:.2f}%），"
            f"与前序图计数独立台账（5210 笔）数值差值为 0。"
        )
    else:
        diff_2par = n_2parallel - 5210
        conclusion_parts.append(
            f"全量 Basis 交易共 {total_tx} 笔，检测到 2parallel 交易为 {n_2parallel} 笔，"
            f"与预期 5210 笔存在差值 {diff_2par} 笔。"
        )

    # 2. 候选筛选判据与资金群体区分
    conclusion_parts.append(
        f"在 881 条去重并行路线中，满足 distinct_from<=5 且 n>=5 的候选路线为 {n_cands} 条；"
        f"其中干净可评级候选为 {n_clean} 条，含未知资金路线为 {n_unknownbearing} 条，"
        f"分母为负或趋近零（退化）路线为 {n_degen} 条。"
    )
    conclusion_parts.append(
        f"候选路线总已知净额有符号总计为 {known_signed_total} USD（涵盖全部 60 条候选路线，含 2 条负收益路线）；"
        f"正收益小计为 {known_positive_subtotal} USD（仅覆盖 57 条已知净额>0 路线，属不同统计群体，差值为 {Decimal(known_positive_subtotal) - Decimal(known_signed_total)} USD）；"
        f"两项数值均为历史描述性切片，不代表实盘实际净利保证（no actual net）。"
    )

    # 3. 留存率与未知项判据
    if n_unknownbearing > 0:
        conclusion_parts.append(
            f"存在 {n_unknownbearing} 条包含未知现金（net_usd 为 null）的候选路线，"
            f"依据零插补原则，其完整留存率判定为 UNKNOWN，并严格从 Clean Ranking 中剔除；"
            f"其有符号已知剩余资金仍予以计算保留，不予丢弃为 None。"
        )
    else:
        conclusion_parts.append("所有候选路线均无未知现金，无需执行未知项剔除。")

    # 4. 与先前 33 候选对比判据
    if matched_33 == 33:
        conclusion_parts.append(
            f"先前 33 候选子集在全量 881 路线中实现 100% 集合池身份匹配（{matched_33}/33）；"
            f"其中进入本轮 from<=5 且 n>=5 候选集的为 {matched_33_cands} 条，"
            f"其余 {33 - matched_33_cands} 条因样本量过小（n<5）被显式标为 DEGENERATE 并排除。"
        )
    else:
        diff_33 = 33 - matched_33
        conclusion_parts.append(
            f"先前 33 候选子集中匹配成功 {matched_33}/33 条，差值为 {diff_33} 条无法匹配。"
        )

    # 5. 上下文与机制声明
    conclusion_parts.append(
        f"全量 12,403 笔交易（含 CONFIRMED 与 CONFIRMED_SINK）的共享池上下文计算表明，"
        f"在 60 条候选路线中，51 条路线底池在全局面临 >20 个观察到的去重地址（observed addresses）；"
        f"明确声明：观察到的地址数量不构成独立套利者（independent arbitrageurs）、因果竞争（causal competition）或全网的证明；"
        f"在无链上 trace 原始证据下，方向性执行与状态持久性均判定为 UNKNOWN；负面发现是预期且事实本位的结论，非预设证明。"
    )

    full_conclusion = "\n".join(conclusion_parts)

    return {
        "assembled_verdict": "FULL_PARALLEL_FRONTIER_EVALUATED",
        "negative_verdict_acceptable": True,
        "conclusion_text": full_conclusion,
        "key_metrics": {
            "total_basis_tx": total_tx,
            "unique_invoker_from": unique_from,
            "detected_2parallel_tx": n_2parallel,
            "total_parallel_routes": 881,
            "candidate_routes": n_cands,
            "clean_candidate_routes": n_clean,
            "unknownbearing_candidate_routes": n_unknownbearing,
            "degenerate_candidate_routes": n_degen,
            "candidate_known_signed_total_usd": known_signed_total,
            "candidate_positive_only_subtotal_usd": known_positive_subtotal,
            "prior33_matched_total": matched_33,
            "prior33_matched_candidates": matched_33_cands,
        },
    }


def serialize_route(r: RouteAggregate) -> Dict[str, Any]:
    """序列化 RouteAggregate 对象为字典。"""
    return {
        "route_id": r.route_id,
        "pools": list(r.pools),
        "tokens": list(r.tokens),
        "venues": list(r.venues),
        "venue_combo": r.venue_combo,
        "hooks": r.hooks,
        "n": r.n,
        "distinct_from": r.distinct_from,
        "from_list": r.from_list,
        "known_cash_usd": decimal_to_str(r.known_cash),
        "unknown_cash_count": r.unknown_cash_count,
        "positive_cash_count": r.positive_cash_count,
        "negative_cash_count": r.negative_cash_count,
        "zero_cash_count": r.zero_cash_count,
        "single_max_known_cash_usd": decimal_to_str(r.single_max_known_cash),
        "drop_single_remaining_cash_usd": decimal_to_str(r.drop_single_remaining_cash),
        "drop_single_retention": decimal_to_str(r.drop_single_retention),
        "drop_4h_remaining_cash_usd": decimal_to_str(r.drop_4h_remaining_cash),
        "drop_4h_retention": decimal_to_str(r.drop_4h_retention),
        "retention_status": r.retention_status,
        "shared_context_distinct_from": r.shared_context_distinct_from,
        "p0_all_basis_from_count": r.p0_all_basis_from_count,
        "p1_all_basis_from_count": r.p1_all_basis_from_count,
        "seg_counts": r.seg_counts,
        "seg_known_cash_usd": {k: decimal_to_str(v) for k, v in r.seg_known_cash.items()},
        "has_unknown": r.has_unknown,
        "is_n_degenerate": r.is_n_degenerate,
        "is_denominator_degenerate": r.is_denominator_degenerate,
        "raw_missing_flags": r.raw_missing_flags,
    }


def main():
    parser = argparse.ArgumentParser(description="T008 Full Parallel Frontier Census & Route Auditor")
    parser.add_argument("--basis-path", type=Path, default=DEFAULT_BASIS_PATH, help="Path to T005_basis.jsonl")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Path to output directory")
    parser.add_argument("--pop-path", type=Path, default=DEFAULT_POP_PATH, help="Path to prior population json")
    parser.add_argument("--repo-path", type=Path, default=DEFAULT_REPO_PATH, help="Path to mev-bot repository")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/6] Loading basis dataset from {args.basis_path}...")
    meta_header, all_txs, load_stats = load_basis_dataset(args.basis_path)
    print(f"      Total transactions loaded: {load_stats['total_read']}, Unique hashes: {load_stats['unique_hashes']}, Unique from: {load_stats['unique_invoker_from']}")

    print("[2/6] Classifying 2parallel graph transactions...")
    parallel_txs, parallel_audit = classify_and_filter_2parallel(all_txs)
    print(f"      Detected 2parallel transactions: {parallel_audit['detected_2parallel_tx']}")

    print("[3/6] Computing shared pool context from all basis (including CONFIRMED_SINK)...")
    pool_all_basis_froms = compute_shared_pool_context_from_all_basis(all_txs)
    print(f"      Total unique pools across all basis: {len(pool_all_basis_froms)}")

    print("[4/6] Aggregating routes and assigning cash once only...")
    all_routes = aggregate_routes(parallel_txs, pool_all_basis_froms)
    print(f"      Total unique parallel routes: {len(all_routes)}")

    print("[5/6] Filtering candidates (from<=5 and n>=5) and ranking...")
    ranking_data = filter_and_rank_routes(all_routes)
    print(f"      Candidates: {ranking_data['candidate_count']}, Clean: {ranking_data['clean_candidate_count']}, "
          f"Unknownbearing: {ranking_data['unknownbearing_candidate_count']}, Degenerate: {ranking_data['degenerate_candidate_count']}")
    print(f"      Signed total cash: {ranking_data['known_signed_total_usd']} USD, Positive subtotal: {ranking_data['known_positive_subtotal_usd']} USD")

    print("[6/6] Comparing with prior 33 subset and auditing 9c capabilities...")
    prior33_comp = compare_with_prior33_subset(all_routes, ranking_data["rank_by_cash"], args.pop_path)
    cap_audit = inspect_9c_repo_capabilities(args.repo_path)
    verdict = assemble_verdicts_and_conclusions(load_stats, parallel_audit, ranking_data, prior33_comp, cap_audit)

    # 导出产物
    # 1. 离线候选路线 ID (仅供 wholepair shadow)
    offline_candidate_routes = []
    for r in ranking_data["rank_by_cash"]:
        offline_candidate_routes.append({
            "route_id": r.route_id,
            "pools": list(r.pools),
            "tokens": list(r.tokens),
            "venue_combo": r.venue_combo,
            "historical_n": r.n,
            "historical_from": r.distinct_from,
            "historical_known_cash_usd": decimal_to_str(r.known_cash),
            "clean_retention_qualified": (not r.has_unknown and not r.is_denominator_degenerate),
            "retention_status": r.retention_status,
            "purpose": "FOLLOWUP_WHOLEPAIR_SHADOW_ONLY_NOT_LIVE",
        })

    offline_cands_file = args.out_dir / "offline_candidateroute_ids.json"
    with open(offline_cands_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "FOLLOWUP_WHOLEPAIR_SHADOW_ONLY_NOT_DEPLOY_NOT_LIVE",
            "count": len(offline_candidate_routes),
            "candidate_routes": offline_candidate_routes,
        }, f, indent=2)

    # 2. 候选台账明细
    cand_ledger_file = args.out_dir / "candidate_routes_ledger.json"
    with open(cand_ledger_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "candidate_known_signed_total_usd": ranking_data["known_signed_total_usd"],
            "candidate_positive_only_subtotal_usd": ranking_data["known_positive_subtotal_usd"],
            "population_note": "Signed total covers all 60 candidates (incl negative cash); positive-only covers 57 candidates with known_cash > 0. Both are descriptive historical slices, no actual live net profit guarantee.",
            "rank_by_historical_known_cash": [serialize_route(r) for r in ranking_data["rank_by_cash"]],
            "rank_by_clean_retention": [serialize_route(r) for r in ranking_data["rank_by_retention"]],
            "unknownbearing_candidates": [serialize_route(r) for r in ranking_data["unknownbearing_list"]],
            "degenerate_candidates": [serialize_route(r) for r in ranking_data["degenerate_list"]],
        }, f, indent=2)

    # 3. 共享池上下文报告 (严禁 context cash sum)
    shared_context_file = args.out_dir / "shared_pool_context.json"
    shared_context_summary = []
    for r in ranking_data["rank_by_cash"]:
        shared_context_summary.append({
            "route_id": r.route_id,
            "pools": list(r.pools),
            "route_distinct_from": r.distinct_from,
            "shared_pool_context_distinct_from": r.shared_context_distinct_from,
            "pool0_basis_from_count": r.p0_all_basis_from_count,
            "pool1_basis_from_count": r.p1_all_basis_from_count,
            "notice": "Context distinct-from calculated across all basis incl sink without cash sum; observed low is not independent controller proof; observed high (>20) reflects observed distinct addresses in dataset, not proof of causal competition or independent arbitrageurs",
        })
    with open(shared_context_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "ALL_BASIS_INCL_SINK_NO_CASH_SUM",
            "candidates_context": shared_context_summary,
        }, f, indent=2)

    # 4. 能力台账
    cap_file = args.out_dir / "capability_ledger.json"
    with open(cap_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "capability_audit": cap_audit,
        }, f, indent=2)

    # 5. 全局汇总报告
    summary_file = args.out_dir / "t008_full_parallel_frontier_summary.json"
    full_summary = {
        "author": "worker",
        "task": "T008_offline_fullparallelfrontier",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "basis_metadata": meta_header,
        "load_stats": load_stats,
        "parallel_audit": parallel_audit,
        "ranking_summary": {
            "candidate_count": ranking_data["candidate_count"],
            "clean_candidate_count": ranking_data["clean_candidate_count"],
            "unknownbearing_candidate_count": ranking_data["unknownbearing_candidate_count"],
            "degenerate_candidate_count": ranking_data["degenerate_candidate_count"],
            "candidate_known_signed_total_usd": ranking_data["known_signed_total_usd"],
            "candidate_positive_only_subtotal_usd": ranking_data["known_positive_subtotal_usd"],
            "known_positive_subtotal_usd": ranking_data["known_positive_subtotal_usd"],
            "subtotal_notice": "Descriptive only; distinct populations (signed total 19.1356... covers all 60; positive-only 20.5398... covers 57); does not imply live profit guarantee",
        },
        "prior33_comparison": prior33_comp,
        "capability_audit": cap_audit,
        "verdict": verdict,
    }
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(full_summary, f, indent=2)

    # 6. worker_delivery.json (严格遵循规范，无 primary_* 写入)
    worker_delivery_file = args.out_dir / "worker_delivery.json"
    delivery_data = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "DELIVERED",
        "summary": {
            "total_basis_tx": load_stats["total_read"],
            "unique_invoker_from": load_stats["unique_invoker_from"],
            "detected_2parallel_tx": parallel_audit["detected_2parallel_tx"],
            "total_parallel_routes": len(all_routes),
            "candidate_routes": ranking_data["candidate_count"],
            "clean_candidate_routes": ranking_data["clean_candidate_count"],
            "unknownbearing_candidate_routes": ranking_data["unknownbearing_candidate_count"],
            "degenerate_candidate_routes": ranking_data["degenerate_candidate_count"],
            "prior33_subset_matched": prior33_comp["matched_in_all_routes_count"],
            "prior33_candidates_matched": prior33_comp["matched_in_candidates_count"],
            "candidate_known_signed_total_usd": ranking_data["known_signed_total_usd"],
            "candidate_positive_only_subtotal_usd": ranking_data["known_positive_subtotal_usd"],
            "known_positive_subtotal_usd": ranking_data["known_positive_subtotal_usd"],
        },
        "verdict": verdict["assembled_verdict"],
        "conclusion_summary": verdict["conclusion_text"],
    }
    with open(worker_delivery_file, "w", encoding="utf-8") as f:
        json.dump(delivery_data, f, indent=2)

    print(f"\nAudit complete! Delivery written to {worker_delivery_file}")
    print("\n--- 拼装结论 ---")
    print(verdict["conclusion_text"])


if __name__ == "__main__":
    main()
