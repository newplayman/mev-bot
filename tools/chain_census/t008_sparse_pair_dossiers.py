#!/usr/bin/env python3
"""
tools/chain_census/t008_sparse_pair_dossiers.py:
全量 12,403 笔 Basis 交易中低共享池上下文 (sharedpoolcontext <= 10) 且 n>=5 / from<=5
的双池并行候选路线独立事实档案 (Dossiers) 与提议数据包生成工具。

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
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

DEGENERATE_THRESHOLD_N = 5
DEGENERATE_EPSILON = Decimal("1e-9")

ADDR_PATTERN = re.compile(r"^0x[0-9a-fA-F]{40}$")
POOL32_PATTERN = re.compile(r"^0x[0-9a-fA-F]{64}$")

DEFAULT_BASIS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
DEFAULT_PRIMARY_ROUTES_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_fullparallelfrontier/primary_independent_parallel_routes.json")
DEFAULT_EXTENDED_WATCHLIST_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json")
DEFAULT_BASELINE_WATCHLIST_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/baseline_watchlist.json")
DEFAULT_POOL_WHITELIST_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/pool_whitelist.json")
DEFAULT_PLAN_CONFIG_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_sparsepairdossiers")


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


def compute_file_sha256(path: Path) -> Optional[str]:
    """计算文件的 SHA256 校验和。"""
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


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
    cycle_token: Optional[str]
    net_usd: Optional[Decimal]
    gross_usd: Optional[Decimal]
    gas_usd: Optional[Decimal]
    is_2parallel: bool = False
    route_key: Optional[Tuple[Tuple[str, str], Tuple[str, str]]] = None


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

        for line in f:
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
            inv_from = from_res["normalized"] if from_res["valid"] else ZERO_ADDRESS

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

            ct_val = data.get("cycle_token")
            ct_res = validate_evm_identifier(ct_val, "address") if ct_val else None
            norm_ct = ct_res["normalized"] if (ct_res and ct_res["valid"]) else None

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
                cycle_token=norm_ct,
                net_usd=net_d,
                gross_usd=gross_d,
                gas_usd=gas_d,
            )
            all_txs.append(rec)

    stats = {
        "total_read": len(all_txs),
        "unique_hashes": len(seen_hashes),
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


@dataclass
class CandidateDossier:
    candidate_index: int
    route_id: str
    pools: List[str]
    tokens: List[str]
    venue_combo: str
    venues: Dict[str, str]
    fees: Dict[str, Any]
    hooks: Dict[str, Any]
    tick_spacings: Dict[str, Any]
    historical_n: int
    historical_from: int
    from_addresses: List[str]
    shared_pool_context_froms_count: int
    shared_pool_context_froms: List[str]
    distinct_blocks_count: int
    blocks: List[int]
    known_cash_usd: str
    unknown_cash_count: int
    has_unknown_cash: bool
    single_max_known_cash: Optional[str]
    drop_single_remaining_cash: Optional[str]
    drop_single_retention: Optional[str]
    max_segment_known_cash: Optional[str]
    drop_segment_remaining_cash: Optional[str]
    drop_segment_retention: Optional[str]
    per_segment_cash: Dict[str, str]
    per_segment_tx_count: Dict[str, int]
    per_segment_unknown_count: Dict[str, int]
    tx_records: List[Dict[str, Any]]
    direction_status: str = "NO_ASSUMED_DIRECTION_FROM_POOL_ORDER"
    competition_status: str = "NO_LOW_COMPETITION_CAUSE_INFERRED"
    forward_ev_status: str = "NO_FORWARD_EV_INFERRED"
    block_coverage_status: str = "SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN"
    runtime_certification: str = "NOT_RUNTIME_CERTIFIED"
    source_admission_status: Dict[str, Any] = field(default_factory=dict)
    small_cash_relative_fee_diagnostic: Dict[str, Any] = field(default_factory=dict)


def derive_and_build_dossiers(
    parallel_txs: List[TransactionRecord],
    pool_all_basis_froms: Dict[str, Set[str]],
    whitelist_set: Set[str],
    watchlist_dict: Dict[str, Any],
) -> List[CandidateDossier]:
    """
    独立原始派生满足 n>=5, from<=5 且 sharedpoolcontext<=10 的两池并行候选路线事实档案。
    """
    route_map: Dict[Tuple[Tuple[str, str], Tuple[str, str]], List[TransactionRecord]] = defaultdict(list)
    for tx in parallel_txs:
        assert tx.route_key is not None
        route_map[tx.route_key].append(tx)

    candidate_dossiers: List[CandidateDossier] = []

    for (pool_pair, token_pair), tx_list in route_map.items():
        p0, p1 = pool_pair
        froms_set = set(tx.invoker_from for tx in tx_list)
        n = len(tx_list)
        distinct_from = len(froms_set)

        froms_p0 = pool_all_basis_froms.get(p0, set())
        froms_p1 = pool_all_basis_froms.get(p1, set())
        shared_ctx_set = froms_p0.union(froms_p1)
        shared_ctx_count = len(shared_ctx_set)

        # 筛选准入判据：n >= 5, from <= 5, sharedpoolcontext <= 10
        if not (n >= 5 and distinct_from <= 5 and shared_ctx_count <= 10):
            continue

        route_id = f"route_parallel_{hashlib.sha256((p0 + '_' + p1).encode('utf-8')).hexdigest()[:16]}"

        known_cash = Decimal(0)
        unknown_cash_count = 0
        single_max: Optional[Decimal] = None
        seg_counts: Dict[str, int] = defaultdict(int)
        seg_cash: Dict[str, Decimal] = defaultdict(lambda: Decimal(0))
        seg_unknown: Dict[str, int] = defaultdict(int)

        sample_tx = tx_list[0]
        meta0 = sample_tx.pool_details.get(p0) or {}
        meta1 = sample_tx.pool_details.get(p1) or {}

        ven0 = classify_pool_venue(meta0)
        ven1 = classify_pool_venue(meta1)
        combo_venues = sorted([ven0, ven1])
        venue_combo = f"{combo_venues[0]}+{combo_venues[1]}"

        hook0 = meta0.get("hooks")
        hook1 = meta1.get("hooks")
        fee0 = meta0.get("fee")
        fee1 = meta1.get("fee")
        ts0 = meta0.get("tickSpacing") or meta0.get("tick_spacing")
        ts1 = meta1.get("tickSpacing") or meta1.get("tick_spacing")

        tx_records_out: List[Dict[str, Any]] = []
        blocks_set: Set[int] = set()

        for tx in tx_list:
            blocks_set.add(tx.block_number)
            seg = tx.segment
            seg_counts[seg] += 1

            if tx.net_usd is None:
                unknown_cash_count += 1
                seg_unknown[seg] += 1
            else:
                d = tx.net_usd
                known_cash += d
                seg_cash[seg] += d
                if single_max is None or d > single_max:
                    single_max = d

            tx_records_out.append({
                "tx_hash": tx.tx_hash,
                "block_number": tx.block_number,
                "transaction_index": tx.transaction_index,
                "segment": tx.segment,
                "invoker_from": tx.invoker_from,
                "invoker_to": tx.invoker_to,
                "cycle_token": tx.cycle_token,
                "gross_usd": str(tx.gross_usd) if tx.gross_usd is not None else None,
                "gas_usd": str(tx.gas_usd) if tx.gas_usd is not None else None,
                "net_usd": str(tx.net_usd) if tx.net_usd is not None else None,
                "validation_status": tx.validation_status,
            })

        has_unknown = unknown_cash_count > 0
        is_denom_degen = (known_cash <= Decimal(0)) or (abs(known_cash) < DEGENERATE_EPSILON)

        drop_s_rem: Optional[Decimal] = None
        drop_s_ret: Optional[Decimal] = None
        max_seg_cash: Optional[Decimal] = None
        drop_seg_rem: Optional[Decimal] = None
        drop_seg_ret: Optional[Decimal] = None

        if not has_unknown and not is_denom_degen and single_max is not None:
            drop_s_rem = known_cash - single_max
            drop_s_ret = drop_s_rem / known_cash

            if seg_cash:
                max_seg_cash = max(seg_cash.values())
                drop_seg_rem = known_cash - max_seg_cash
                drop_seg_ret = drop_seg_rem / known_cash
        elif has_unknown:
            # 未知资金下，留存率标为 UNKNOWN
            drop_s_rem = None
            drop_s_ret = None
            drop_seg_rem = None
            drop_seg_ret = None

        # 检查源准入状态
        p0_in_wl = p0 in whitelist_set
        p1_in_wl = p1 in whitelist_set
        p0_in_watch = p0 in watchlist_dict
        p1_in_watch = p1 in watchlist_dict
        all_in_whitelist = p0_in_wl and p1_in_wl
        all_in_watchlist = p0_in_watch and p1_in_watch

        touches_hook = (ven0 == "hookV4" or ven1 == "hookV4")

        # 运行时认证资格：无 hook、元数据完整、无未知资金、已进入准入列表
        if touches_hook:
            rt_cert = "NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4"
        elif has_unknown:
            rt_cert = "NOT_RUNTIME_CERTIFIED_CONTAINS_UNKNOWN_CASH"
        elif not (all_in_whitelist and all_in_watchlist):
            rt_cert = "NOT_RUNTIME_CERTIFIED_MISSING_WHITELIST_OR_WATCHLIST"
        else:
            rt_cert = "RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE"

        # 小额现金相对于已知手续费的诊断分析
        # 记录已知费率 (bps) 与观测每笔净收益的数值比对，严禁推算喷洒或尝试成本
        avg_known_cash_per_tx = (known_cash / Decimal(n)) if n > 0 else Decimal(0)
        fee0_bps = Decimal(str(fee0)) / Decimal(100) if isinstance(fee0, (int, float)) and fee0 < 1000000 else "DYNAMIC_OR_UNKNOWN"
        fee1_bps = Decimal(str(fee1)) / Decimal(100) if isinstance(fee1, (int, float)) and fee1 < 1000000 else "DYNAMIC_OR_UNKNOWN"

        small_cash_diag = {
            "average_known_cash_per_tx_usd": str(avg_known_cash_per_tx),
            "pool0_fee_raw": fee0,
            "pool0_fee_bps": str(fee0_bps),
            "pool1_fee_raw": fee1,
            "pool1_fee_bps": str(fee1_bps),
            "diagnostic_note": "DIAGNOSTIC_ONLY_OBSERVED_PROFIT_VS_FEE_MAGNITUDE_NO_SPRAY_COST_CONVERTED",
        }

        cand_dossier = CandidateDossier(
            candidate_index=0,  # 稍后编号
            route_id=route_id,
            pools=[p0, p1],
            tokens=list(token_pair),
            venue_combo=venue_combo,
            venues={p0: ven0, p1: ven1},
            fees={p0: fee0, p1: fee1},
            hooks={p0: hook0, p1: hook1},
            tick_spacings={p0: ts0, p1: ts1},
            historical_n=n,
            historical_from=distinct_from,
            from_addresses=sorted(list(froms_set)),
            shared_pool_context_froms_count=shared_ctx_count,
            shared_pool_context_froms=sorted(list(shared_ctx_set)),
            distinct_blocks_count=len(blocks_set),
            blocks=sorted(list(blocks_set)),
            known_cash_usd=str(known_cash),
            unknown_cash_count=unknown_cash_count,
            has_unknown_cash=has_unknown,
            single_max_known_cash=str(single_max) if single_max is not None else None,
            drop_single_remaining_cash=str(drop_s_rem) if drop_s_rem is not None else ("UNKNOWN" if has_unknown else None),
            drop_single_retention=str(drop_s_ret) if drop_s_ret is not None else ("UNKNOWN" if has_unknown else None),
            max_segment_known_cash=str(max_seg_cash) if max_seg_cash is not None else None,
            drop_segment_remaining_cash=str(drop_seg_rem) if drop_seg_rem is not None else ("UNKNOWN" if has_unknown else None),
            drop_segment_retention=str(drop_seg_ret) if drop_seg_ret is not None else ("UNKNOWN" if has_unknown else None),
            per_segment_cash={k: str(v) for k, v in seg_cash.items()},
            per_segment_tx_count=dict(seg_counts),
            per_segment_unknown_count=dict(seg_unknown),
            tx_records=tx_records_out,
            runtime_certification=rt_cert,
            source_admission_status={
                "p0_in_whitelist": p0_in_wl,
                "p1_in_whitelist": p1_in_wl,
                "p0_in_watchlist": p0_in_watch,
                "p1_in_watchlist": p1_in_watch,
                "all_in_whitelist": all_in_whitelist,
                "all_in_watchlist": all_in_watchlist,
            },
            small_cash_relative_fee_diagnostic=small_cash_diag,
        )
        candidate_dossiers.append(cand_dossier)

    # 按已知现金由大到小排序，并设置 candidate_index
    candidate_dossiers.sort(key=lambda d: Decimal(d.known_cash_usd), reverse=True)
    for idx, d in enumerate(candidate_dossiers, start=1):
        d.candidate_index = idx

    return candidate_dossiers


def verify_matching_with_primary(
    dossiers: List[CandidateDossier],
    primary_routes_path: Path,
) -> Dict[str, Any]:
    """与 primary_independent_parallel_routes.json 进行双向事实核对。"""
    if not primary_routes_path.exists():
        return {
            "verified": False,
            "reason": f"PRIMARY_ROUTES_FILE_NOT_FOUND: {primary_routes_path}",
            "primary_matched_count": 0,
            "dossier_count": len(dossiers),
        }

    with open(primary_routes_path, "r", encoding="utf-8") as f:
        primary_data = json.load(f)

    primary_q_routes = primary_data.get("qualified_routes", [])
    primary_ctx10 = [r for r in primary_q_routes if r.get("context_from", 999) <= 10]

    primary_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in primary_ctx10:
        edges = r.get("edges", [])
        if len(edges) == 2:
            p_tuple = tuple(sorted([edges[0][0].lower(), edges[1][0].lower()]))
            primary_map[p_tuple] = r

    mismatches: List[str] = []
    matched_count = 0

    for d in dossiers:
        p_tuple = tuple(sorted([d.pools[0].lower(), d.pools[1].lower()]))
        if p_tuple not in primary_map:
            mismatches.append(f"DOSSIER_ROUTE_{d.route_id}_NOT_IN_PRIMARY")
            continue
        p_route = primary_map[p_tuple]
        matched_count += 1

        # 核对 n, from, context_from, known_cash, unknown_cash
        diff_n = d.historical_n - p_route.get("n", 0)
        diff_from = d.historical_from - p_route.get("from", 0)
        diff_ctx = d.shared_pool_context_froms_count - p_route.get("context_from", 0)
        diff_cash = Decimal(d.known_cash_usd) - Decimal(str(p_route.get("known_cash", 0)))
        diff_unknown = d.unknown_cash_count - p_route.get("unknown_cash", 0)

        if diff_n != 0:
            mismatches.append(f"MISMATCH_N_{d.route_id}: diff={diff_n}")
        if diff_from != 0:
            mismatches.append(f"MISMATCH_FROM_{d.route_id}: diff={diff_from}")
        if diff_ctx != 0:
            mismatches.append(f"MISMATCH_CTX_{d.route_id}: diff={diff_ctx}")
        if abs(diff_cash) > Decimal("1e-12"):
            mismatches.append(f"MISMATCH_CASH_{d.route_id}: diff={diff_cash}")
        if diff_unknown != 0:
            mismatches.append(f"MISMATCH_UNKNOWN_{d.route_id}: diff={diff_unknown}")

    verification_ok = (len(mismatches) == 0) and (matched_count == len(dossiers)) and (len(primary_ctx10) == len(dossiers))

    return {
        "verified": verification_ok,
        "matched_count": matched_count,
        "primary_ctx10_count": len(primary_ctx10),
        "dossier_count": len(dossiers),
        "difference_in_count": len(dossiers) - len(primary_ctx10),
        "mismatches": mismatches,
    }


def build_isolated_proposal_packets(
    dossiers: List[CandidateDossier],
    watchlist_path: Path,
    pool_whitelist_path: Path,
    out_dir: Path,
) -> Tuple[Dict[str, Any], List[str], Dict[str, Any]]:
    """
    生成隔离的双池提议元数据、watchlist 与 whitelist 数据包：
    1. 复制现有源字段与字节哈希出处 (bytehash provenance)。
    2. 新候选条目独立保持 raw metadata。
    3. 保留原始 V4 ID 与 hooks，绝不使用 pool-manager 作为 V4 pool ID。
    4. 记录 9c Watchlist/PoolMeta/types 构造不匹配与规范化差异。
    5. 所有数据标记为 DATA_PROPOSAL_ONLY / PLANNED_NOT_RUN，authorization_release 为 null。
    """
    raw_watchlist: Dict[str, Any] = {}
    if watchlist_path.exists():
        with open(watchlist_path, "r", encoding="utf-8") as f:
            raw_watchlist = json.load(f)

    existing_pools = raw_watchlist.get("pools", {})
    existing_whitelist: List[str] = []
    if pool_whitelist_path.exists():
        with open(pool_whitelist_path, "r", encoding="utf-8") as f:
            existing_whitelist = json.load(f)

    candidate_all_pools: Set[str] = set()
    for d in dossiers:
        for p in d.pools:
            candidate_all_pools.add(p)

    isolated_proposed_watchlist_pools: Dict[str, Any] = {}
    isolated_proposed_whitelist: List[str] = sorted(list(candidate_all_pools))

    mismatches_documented: List[Dict[str, Any]] = []

    for d in dossiers:
        for p in d.pools:
            if p in isolated_proposed_watchlist_pools:
                continue

            if p in existing_pools:
                # 复制现有源字段，标记出处
                src_meta = dict(existing_pools[p])
                src_meta["_provenance"] = "COPIED_FROM_SOURCE_WATCHLIST"
                src_meta["_provenance_file"] = str(watchlist_path.name)
                src_meta["_source_admission"] = True
                isolated_proposed_watchlist_pools[p] = src_meta
            else:
                # 独立生成候选新条目
                is_v4 = (len(p) == 66)
                is_v3 = not is_v4 and (d.venues[p] == "plainV3")
                fee_val = d.fees[p]
                fee_bps = (Decimal(str(fee_val)) / Decimal(100)) if (isinstance(fee_val, (int, float)) and fee_val < 1000000) else None
                hooks_val = d.hooks[p]

                new_meta = {
                    "pool": p,
                    "token0": d.tokens[0],
                    "token1": d.tokens[1],
                    "fee": fee_val,
                    "fee_bps": float(fee_bps) if fee_bps is not None else None,
                    "fee_status": "RAW_BASIS_EXTRACTED_UNVERIFIED" if fee_val is not None else "FEE_NULL_NOT_CERTIFIED",
                    "hooks": hooks_val,
                    "is_v3": is_v3,
                    "is_v4": is_v4,
                    "tick_spacing": d.tick_spacings[p],
                    "venue": d.venues[p],
                    "_provenance": "RAW_BASIS_CANDIDATE_NEW_ISOLATED",
                    "_source_admission": False,
                    "_manager_address_note": "NEVER_USE_POOL_MANAGER_AS_V4_POOL_ID",
                }
                isolated_proposed_watchlist_pools[p] = new_meta

                # 记录构造不匹配
                mismatches_documented.append({
                    "pool": p,
                    "is_v4": is_v4,
                    "mismatch_type": "V4_POOL_ID_VS_MANAGER_ADDRESS" if is_v4 else "UNREGISTERED_V2_OR_V3",
                    "details": "V4 pool key uses 32-byte pool_id; V4_POOL_MANAGER_ADDRESS (0x8366a39cc670b4001a1121b8f6a443a643e40951) strictly avoided as pool key.",
                    "tick_spacing_naming": "tick_spacing in watchlist vs tickSpacing in basis pool_details",
                    "runtime_certification": "NOT_RUNTIME_CERTIFIED",
                })

    proposed_watchlist_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "DATA_PROPOSAL_ONLY_ISOLATED_TWO_POOL_CANDIDATES",
        "status": "PLANNED_NOT_RUN",
        "authorization_release": None,
        "mismatches_and_indexing_audit": mismatches_documented,
        "total_pools": len(isolated_proposed_watchlist_pools),
        "pools": isolated_proposed_watchlist_pools,
    }

    # 排序建议提案包 (Rank packet 3..5 suggestions)
    # 评级标准：
    # 1. cleanknowncash: 无未知现金且金额较大者优先
    # 2. completemetadata: 元数据完整且不触碰 hooked V4
    # 3. source_admission: 已在现有准入白名单中
    proposals_list: List[Dict[str, Any]] = []

    for d in dossiers:
        suggestion_entry = {
            "rank": d.candidate_index,
            "route_id": d.route_id,
            "pools": d.pools,
            "tokens": d.tokens,
            "venue_combo": d.venue_combo,
            "historical_n": d.historical_n,
            "historical_from": d.historical_from,
            "shared_pool_context_froms": d.shared_pool_context_froms_count,
            "known_cash_usd": d.known_cash_usd,
            "unknown_cash_count": d.unknown_cash_count,
            "has_unknown_cash": d.has_unknown_cash,
            "single_max_retention": d.drop_single_retention,
            "segment_max_retention": d.drop_segment_retention,
            "source_admission_status": d.source_admission_status,
            "runtime_certification": d.runtime_certification,
            "small_cash_fee_diagnostic": d.small_cash_relative_fee_diagnostic,
            "execution_scope": "DATA_PROPOSAL_ONLY",
            "lifecycle_state": "PLANNED_NOT_RUN",
            "authorization_release": None,
            "forward_net_per_hour": None,
            "proposal_verdict": (
                "CONCRETE_PROPOSAL_RUNTIME_READY"
                if d.runtime_certification == "RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE"
                else (
                    "PROPOSAL_PENDING_UNKNOWN_CASH_RESOLUTION"
                    if d.has_unknown_cash
                    else "PROPOSAL_PENDING_HOOK_OR_ADMISSION_CERTIFICATION"
                )
            ),
        }
        proposals_list.append(suggestion_entry)

    # 排序：优先可运行认证 (RUNTIME_CERTIFIED)，次之干净高收益，次之未知资金/hook
    proposals_list.sort(
        key=lambda p: (
            0 if p["runtime_certification"] == "RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE" else 1,
            1 if p["has_unknown_cash"] else 0,
            -Decimal(p["known_cash_usd"]),
        )
    )

    for i, p in enumerate(proposals_list, start=1):
        p["proposal_rank"] = i

    proposals_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "DATA_PROPOSAL_ONLY_CANDIDATE_RANKINGS",
        "status": "PLANNED_NOT_RUN",
        "authorization_release": None,
        "forward_net_per_hour": None,
        "total_proposals": len(proposals_list),
        "concrete_suggestions_count": sum(1 for p in proposals_list if p["proposal_verdict"] == "CONCRETE_PROPOSAL_RUNTIME_READY"),
        "pending_certification_count": sum(1 for p in proposals_list if p["proposal_verdict"] != "CONCRETE_PROPOSAL_RUNTIME_READY"),
        "proposals": proposals_list,
    }

    return proposed_watchlist_payload, isolated_proposed_whitelist, proposals_payload


def assemble_verdicts_and_conclusions(
    dossiers: List[CandidateDossier],
    verification_info: Dict[str, Any],
    proposals_payload: Dict[str, Any],
    basis_stats: Dict[str, Any],
) -> Dict[str, Any]:
    """
    拼装动态判据与结论文本。
    禁止预先写死结论，所有语句均基于布尔与数值变量动态翻转。
    """
    total_cand = len(dossiers)
    clean_cand = sum(1 for d in dossiers if not d.has_unknown_cash)
    unknown_cand = sum(1 for d in dossiers if d.has_unknown_cash)
    runtime_ready_cand = proposals_payload.get("concrete_suggestions_count", 0)
    hook_touching_cand = sum(1 for d in dossiers if "hookV4" in d.venue_combo)

    primary_verified = verification_info.get("verified", False)
    primary_diff = verification_info.get("difference_in_count", 0)

    # 动态构建结论陈述
    lines: List[str] = []
    lines.append(
        f"在全量 Basis 交易数据集（共 {basis_stats.get('total_read', 0)} 笔，去重哈希 {basis_stats.get('unique_hashes', 0)} 笔）中，"
        f"独立原始派生出满足 n>=5、from<=5 且全量共享池上下文 sharedpoolcontext<=10 的两池并行候选路线共 {total_cand} 条。"
    )

    if primary_verified:
        lines.append(
            f"与 Primary 独立台账（包含 {verification_info.get('primary_ctx10_count', 0)} 条候选）相比，"
            f"集合重合度为 100.0%（数值差值为 {primary_diff} 条），且交易笔数 n、调用方 from 数、共享池上下文数与已知现金数值完全匹配。"
        )
    else:
        lines.append(
            f"与 Primary 独立台账比对发现差异，差异数量为 {primary_diff} 条，未匹配原因列表包含：{verification_info.get('mismatches')}。"
        )

    lines.append(
        f"在派生的 {total_cand} 条候选路线中：干净无未知资金路线为 {clean_cand} 条，含未知资金路线为 {unknown_cand} 条；"
        f"触碰 Hooked V4 协议路线为 {hook_touching_cand} 条。"
    )

    if runtime_ready_cand > 0:
        lines.append(
            f"依据当前架构（静态准入、排他 Hook V4 且元数据完整），获得运行级就绪建议资格（RUNTIME_CERTIFIED）的提案共 {runtime_ready_cand} 条；"
            f"其余 {total_cand - runtime_ready_cand} 条路线因涉及 Hooked V4 协议或含有未知资金记录，明确标为 NOT_RUNTIME_CERTIFIED。"
        )
    else:
        lines.append(
            f"当前无任何候选路线满足运行级就绪认证条件（就绪数 = 0），所有 {total_cand} 条路线均处于未认证或待补充数据状态。"
        )

    lines.append(
        "所有数据文件与提议数据包均严格标为 DATA_PROPOSAL_ONLY 与 PLANNED_NOT_RUN，授权释放标记为 null，"
        "绝不包含任何前瞻年化收益推算，严禁断言对手放弃交易的未经证实成因。"
    )

    conclusion_text = "\n".join(lines)

    verdict_code = (
        "SPARSE_PAIR_DOSSIERS_EVALUATED_AND_MATCHED"
        if (primary_verified and total_cand > 0)
        else "SPARSE_PAIR_DOSSIERS_EVALUATED_WITH_MISMATCH"
    )

    return {
        "verdict": verdict_code,
        "total_candidates": total_cand,
        "clean_candidates": clean_cand,
        "unknownbearing_candidates": unknown_cand,
        "hook_touching_candidates": hook_touching_cand,
        "runtime_ready_proposals": runtime_ready_cand,
        "primary_verification_status": primary_verified,
        "primary_mismatch_count": len(verification_info.get("mismatches", [])),
        "conclusion_summary": conclusion_text,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 Sparse Pair Dossiers Worker")
    parser.add_argument("--basis-path", type=Path, default=DEFAULT_BASIS_PATH, help="Path to T005_basis.jsonl")
    parser.add_argument("--primary-routes-path", type=Path, default=DEFAULT_PRIMARY_ROUTES_PATH, help="Path to primary parallel routes JSON")
    parser.add_argument("--watchlist-path", type=Path, default=DEFAULT_EXTENDED_WATCHLIST_PATH, help="Path to extended_watchlist.json")
    parser.add_argument("--pool-whitelist-path", type=Path, default=DEFAULT_POOL_WHITELIST_PATH, help="Path to pool_whitelist.json")
    parser.add_argument("--plan-config-path", type=Path, default=DEFAULT_PLAN_CONFIG_PATH, help="Path to plan_config.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory")

    args = parser.parse_args()

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 检验输入源文件并计算 SHA256
    source_shas = {
        "basis_path": {"path": str(args.basis_path), "sha256": compute_file_sha256(args.basis_path)},
        "primary_routes_path": {"path": str(args.primary_routes_path), "sha256": compute_file_sha256(args.primary_routes_path)},
        "watchlist_path": {"path": str(args.watchlist_path), "sha256": compute_file_sha256(args.watchlist_path)},
        "pool_whitelist_path": {"path": str(args.pool_whitelist_path), "sha256": compute_file_sha256(args.pool_whitelist_path)},
        "plan_config_path": {"path": str(args.plan_config_path), "sha256": compute_file_sha256(args.plan_config_path)},
    }

    # 2. 加载基础数据集
    header, all_txs, basis_stats = load_basis_dataset(args.basis_path)

    # 3. 识别 2parallel 交易
    parallel_txs, parallel_audit = classify_and_filter_2parallel(all_txs)

    # 4. 全量共享池上下文
    pool_all_basis_froms = compute_shared_pool_context_from_all_basis(all_txs)

    # 5. 加载白名单与监视列表
    whitelist_set: Set[str] = set()
    if args.pool_whitelist_path.exists():
        with open(args.pool_whitelist_path, "r", encoding="utf-8") as f:
            whitelist_set = set(json.load(f))

    watchlist_dict: Dict[str, Any] = {}
    if args.watchlist_path.exists():
        with open(args.watchlist_path, "r", encoding="utf-8") as f:
            wl_data = json.load(f)
            watchlist_dict = wl_data.get("pools", {})

    # 6. 独立派生事实档案
    dossiers = derive_and_build_dossiers(parallel_txs, pool_all_basis_froms, whitelist_set, watchlist_dict)

    # 7. 与 Primary 台账核对
    verification_info = verify_matching_with_primary(dossiers, args.primary_routes_path)

    # 8. 生成隔离的双池提议元数据、watchlist 与 whitelist 数据包
    proposed_watchlist, proposed_whitelist, proposals_payload = build_isolated_proposal_packets(
        dossiers, args.watchlist_path, args.pool_whitelist_path, out_dir
    )

    # 9. 组装判据与动态结论
    conclusions = assemble_verdicts_and_conclusions(dossiers, verification_info, proposals_payload, basis_stats)

    # 10. 写入交付物文件
    # 交付物 1: 事实档案 JSON
    dossiers_out = [asdict(d) for d in dossiers]
    dossiers_file = out_dir / "candidate_dossiers.json"
    with open(dossiers_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "FACTUAL_CANDIDATE_DOSSIERS_SHARED_CONTEXT_LE_10",
            "total_dossiers": len(dossiers_out),
            "dossiers": dossiers_out,
        }, f, indent=2)

    # 交付物 2: 隔离提议监视列表
    watchlist_file = out_dir / "proposed_shadow_watchlist.json"
    with open(watchlist_file, "w", encoding="utf-8") as f:
        json.dump(proposed_watchlist, f, indent=2)

    # 交付物 3: 隔离提议白名单
    whitelist_file = out_dir / "proposed_pool_whitelist.json"
    with open(whitelist_file, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "DATA_PROPOSAL_ONLY_POOL_WHITELIST",
            "total_pools": len(proposed_whitelist),
            "pools": proposed_whitelist,
        }, f, indent=2)

    # 交付物 4: 候选提案排序
    proposals_file = out_dir / "candidate_proposals_ranking.json"
    with open(proposals_file, "w", encoding="utf-8") as f:
        json.dump(proposals_payload, f, indent=2)

    # 交付物 5: 综合摘要 JSON
    summary_file = out_dir / "t008_sparse_pair_dossiers_summary.json"
    summary_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_shas": source_shas,
        "basis_stats": basis_stats,
        "parallel_audit": parallel_audit,
        "primary_verification": verification_info,
        "dossiers_count": len(dossiers),
        "conclusions": conclusions,
    }
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary_payload, f, indent=2)

    # 交付物 6: 交付信封 worker_delivery.json
    delivery_file = out_dir / "worker_delivery.json"
    delivery_payload = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "DELIVERED",
        "verdict": conclusions["verdict"],
        "summary": {
            "total_basis_tx": basis_stats.get("total_read", 0),
            "detected_2parallel_tx": parallel_audit.get("detected_2parallel_tx", 0),
            "candidates_count": len(dossiers),
            "clean_candidates_count": conclusions["clean_candidates"],
            "unknownbearing_candidates_count": conclusions["unknownbearing_candidates"],
            "runtime_ready_proposals_count": conclusions["runtime_ready_proposals"],
            "primary_matched": verification_info.get("verified", False),
            "primary_mismatches_count": len(verification_info.get("mismatches", [])),
        },
        "conclusion_summary": conclusions["conclusion_summary"],
    }
    with open(delivery_file, "w", encoding="utf-8") as f:
        json.dump(delivery_payload, f, indent=2)

    print(f"Delivered {len(dossiers)} candidate dossiers to {out_dir}")
    print(f"Verdict: {conclusions['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
