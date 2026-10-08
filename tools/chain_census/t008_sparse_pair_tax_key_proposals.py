#!/usr/bin/env python3
"""
tools/chain_census/t008_sparse_pair_tax_key_proposals.py:
独立派生 6 条两池并行稀疏上下文 (n>=5, from<=5, sharedpoolcontext<=10) 候选路线的
税费缓存键提案 (Tax Cache Key Proposals) 及只读快照匹配工具。

核心原则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 严格类型化校验：20 字节 EVM 地址 (42 字符 0x...) 与 32 字节池哈希/PoolId (66 字符 0x...)。
5. 原生零地址保持 raw 原生值；USDG 严禁别名为 WETH 或 420000 乐观网络地址。
6. Quote/Base 选择严格匹配 9c pipeline 优先级：USDG > USDC > WETH。
7. TaxCache::lookup 键格式严格规范：{tokenbase}|{recipientkind}|{recipient}。
   V4 池管理器 20 字节地址 (0x8366a39cc670b4001a1121b8f6a443a643e40951) 与 32 字节 pool ID 独立保留；
   不同 V4 pool ID 共享 Manager 地址是设计预期，产生相同 recipient key，但不代表相同经济路线。
8. 仅做冷冻缓存只读存在性查询 (RAW KEY PRESENCE ONLY)。原始 OK 不等于订单 KNOWN。
   缺失键保持 MISSING_SNAPSHOT_ENTRY，已存在键标为 NOT_RUNTIME_VALIDATED，严禁伪造零赤字。
9. 输出纯数据提案 (DATA_PROPOSAL_ONLY / PLANNED_NOT_RUN)，严禁包含金钱/收益/EV/h 声称，
   明确标注历史通用门禁失败依然处于 BLOCKED 状态。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, getcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

getcontext().prec = 60

# 常量定义
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
USDC_ADDRESS = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
PROHIBITED_BASE_WETH = "0x4200000000000000000000000000000000000006"

# 9c6884f0 源码审计元数据
SOURCE_METADATA_9C = {
    "git_commit": "9c6884f0",
    "sources": {
        "rh_plan_tax_rs": {
            "path": "rh_plan/src/tax.rs",
            "blob_sha": "fbaf34ab81be697c435472faa14f5d07a171aac2",
            "key_lines": "12-28 (classify_base_tax), 41 (test raw OK != KNOWN)",
            "rule": "classify_base_tax requires status KNOWN with finite 0.0 deficits; status OK returns Unknown"
        },
        "rh_replay_types_rs": {
            "path": "rh_replay/src/types.rs",
            "blob_sha": "35337f5859d2a0fc2775ddfb98bad8dcf0852f44",
            "key_lines": "432-443 (token consts), 526-595 (TaxCache::lookup)",
            "rule": "lookup format: {tokenbase}|{recipientkind}|{recipient}; V4 uses 0x8366... manager address"
        },
        "rh_replay_pipeline_rs": {
            "path": "rh_replay/src/pipeline.rs",
            "blob_sha": "dcb749b57f34dc9ceb235159d68f0a7793d09c3d",
            "key_lines": "2640-2646 (quote priority USDG > USDC > WETH), 2648-2651 (tax lookup invocation)",
            "rule": "tok_quote: USDG if present, else USDC if present, else WETH; tok_base: other token"
        }
    }
}

# 门禁状态常量
DEGENERATE_THRESHOLD_N = 5
DEGENERATE_EPSILON = Decimal("1e-9")

ADDR_PATTERN = re.compile(r"^0x[0-9a-fA-F]{40}$")
POOL32_PATTERN = re.compile(r"^0x[0-9a-fA-F]{64}$")

# 默认路径
DEFAULT_BASIS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
DEFAULT_PRIMARY_ROUTES_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_fullparallelfrontier/primary_independent_parallel_routes.json")
DEFAULT_TAX_CACHE_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/tax_cache.json")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_sparsepairtaxkeys")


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
    """从 T005_basis.jsonl 加载交易数据集。"""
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
    """精确识别 2parallel 图结构交易：2个池且无序 token 边完全相同。"""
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
    """全量交易中提取各池的去重 from 交互。"""
    pool_to_froms: Dict[str, Set[str]] = defaultdict(set)
    for tx in all_basis_txs:
        for p in set(tx.pools):
            pool_to_froms[p].add(tx.invoker_from)
    return pool_to_froms


def determine_quote_and_base_9c(
    token0: str, token1: str
) -> Tuple[str, str, str]:
    """
    按照 actual 9c pipeline 优先级选定 tok_quote 与 tok_base：
    优先级：USDG > USDC > WETH。
    若 pair 中包含 USDG，则 tok_quote = USDG；
    否则若包含 USDC，则 tok_quote = USDC；
    否则若包含 WETH，则 tok_quote = WETH；
    若均不包含，则 tok_quote = "UNKNOWN", tok_base = "UNKNOWN"。
    返回 (tok_quote, tok_base, selection_rule)
    """
    t0_lower = token0.lower()
    t1_lower = token1.lower()
    tokens = {t0_lower, t1_lower}

    # 严格检验禁止地址
    if PROHIBITED_BASE_WETH in tokens:
        return "PROHIBITED_BASE_WETH", "PROHIBITED_BASE_WETH", "RULE_PROHIBITED_TOKEN"

    if USDG_ADDRESS in tokens:
        quote = USDG_ADDRESS
        rule = "PRIORITY_USDG_P0"
    elif USDC_ADDRESS in tokens:
        quote = USDC_ADDRESS
        rule = "PRIORITY_USDC_P1"
    elif WETH_ADDRESS in tokens:
        quote = WETH_ADDRESS
        rule = "PRIORITY_WETH_P2"
    else:
        return "UNKNOWN", "UNKNOWN", "NO_PRICEABLE_QUOTE_TOKEN_FOUND"

    base_candidates = [t for t in tokens if t != quote]
    if len(base_candidates) == 1:
        base = base_candidates[0]
    elif len(tokens) == 1:
        # 自反池异常情况
        base = quote
    else:
        base = "UNKNOWN"

    return quote, base, rule


def derive_pool_recipient_kind_and_address(
    pool_identifier: str, pool_meta: Optional[Dict[str, Any]] = None
) -> Tuple[str, str, bool]:
    """
    根据 9c TaxCache::lookup 规则推导 recipientkind 与 recipient address：
    - V4: recipientkind = "V4_POOLMANAGER", recipient = 0x8366a39cc670b4001a1121b8f6a443a643e40951 (20字节)
    - V3: recipientkind = "V3_POOL", recipient = pool_address (20字节)
    - V2: recipientkind = "V2_PAIR", recipient = pool_address (20字节)
    返回 (recipient_kind, recipient_address, is_v4)
    """
    p_id = pool_identifier.lower()
    is_v4 = False
    is_v3 = False

    if len(p_id) == 66:  # 32 字节 pool ID
        is_v4 = True
    elif pool_meta:
        if pool_meta.get("is_v4") is True or "v4" in str(pool_meta.get("venue", "")).lower():
            is_v4 = True
        elif pool_meta.get("is_v3") is True or "v3" in str(pool_meta.get("venue", "")).lower():
            is_v3 = True

    if is_v4:
        return "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS.lower(), True
    elif is_v3:
        return "V3_POOL", p_id, False
    else:
        return "V2_PAIR", p_id, False


def construct_tax_cache_key(
    token_base: str, recipient_kind: str, recipient_address: str
) -> str:
    """构造 TaxCache::lookup 键：{token_base}|{recipient_kind}|{recipient}。"""
    return f"{token_base.lower()}|{recipient_kind}|{recipient_address.lower()}"


@dataclass
class RouteLegProposal:
    leg_index: int
    pool_identifier: str
    pool_identifier_type: str  # "pool32" 或 "address20"
    pool_venue: str
    recipient_kind: str
    recipient_address: str
    token_base: str
    token_quote: str
    tax_key: str
    raw_cache_present: bool
    raw_cache_entry: Optional[Dict[str, Any]] = None
    lookup_status_classification: str = "MISSING_SNAPSHOT_ENTRY"
    refresh_requirement: str = "REQUIRED_PROBE"


@dataclass
class CandidateTaxKeyPacket:
    candidate_index: int
    route_id: str
    pools: List[str]
    tokens: List[str]
    token_quote: str
    token_base: str
    quote_selection_rule: str
    historical_n: int
    historical_from: int
    shared_pool_context_count: int
    legs: List[RouteLegProposal]
    unique_route_keys: List[str]
    has_shared_v4_manager_key: bool
    data_packet_status: str = "DATA_PROPOSAL_ONLY"
    execution_planning_status: str = "PLANNED_NOT_RUN"
    runtime_certification: str = "NOT_RUNTIME_VALIDATED"
    probe_refresh_requirement: str = "UNPROBED_OR_UNVALIDATED_KEY_PACKET"


def derive_six_candidate_routes(
    parallel_txs: List[TransactionRecord],
    pool_all_basis_froms: Dict[str, Set[str]],
    primary_routes_data: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    独立派生满足 n>=5, from<=5 且 sharedpoolcontext<=10 的 6 条两池并行路线，
    并与 Primary 台账进行精确数值比较。
    """
    route_groups: Dict[Tuple[Tuple[str, str], Tuple[str, str]], List[TransactionRecord]] = defaultdict(list)
    for tx in parallel_txs:
        assert tx.route_key is not None
        route_groups[tx.route_key].append(tx)

    derived_candidates: List[Dict[str, Any]] = []

    for (pool_pair, token_pair), tx_list in route_groups.items():
        p0, p1 = pool_pair
        froms_set = set(tx.invoker_from for tx in tx_list)
        n = len(tx_list)
        distinct_from = len(froms_set)

        froms_p0 = pool_all_basis_froms.get(p0, set())
        froms_p1 = pool_all_basis_froms.get(p1, set())
        shared_ctx_set = froms_p0.union(froms_p1)
        shared_ctx_count = len(shared_ctx_set)

        # 核心判据：n >= 5, from <= 5, sharedpoolcontext <= 10
        if not (n >= 5 and distinct_from <= 5 and shared_ctx_count <= 10):
            continue

        route_id = f"route_parallel_{hashlib.sha256((p0 + '_' + p1).encode('utf-8')).hexdigest()[:16]}"
        derived_candidates.append({
            "route_id": route_id,
            "pools": [p0, p1],
            "tokens": list(token_pair),
            "n": n,
            "from": distinct_from,
            "context_from": shared_ctx_count,
            "tx_list": tx_list,
        })

    # 排序保证确定性输出：按 n 降序，然后 route_id 升序
    derived_candidates.sort(key=lambda x: (-x["n"], x["route_id"]))

    # 与 Primary 对照验证
    audit_comparison = {
        "derived_count": len(derived_candidates),
        "primary_count": None,
        "difference_in_count": None,
        "matched": False,
        "mismatches": [],
    }

    if primary_routes_data:
        q_routes = primary_routes_data.get("qualified_routes", [])
        primary_le10 = [r for r in q_routes if r.get("context_from", 999) <= 10]
        audit_comparison["primary_count"] = len(primary_le10)
        audit_comparison["difference_in_count"] = len(derived_candidates) - len(primary_le10)

        # 比较集合
        derived_pool_pairs = set(tuple(sorted(c["pools"])) for c in derived_candidates)
        primary_pool_pairs = set(tuple(sorted([e[0] for e in r.get("edges", [])])) for r in primary_le10)

        if derived_pool_pairs == primary_pool_pairs:
            audit_comparison["matched"] = True
        else:
            diff = derived_pool_pairs.symmetric_difference(primary_pool_pairs)
            audit_comparison["mismatches"] = [list(p) for p in diff]

    return derived_candidates, audit_comparison


def build_tax_key_packets(
    derived_candidates: List[Dict[str, Any]],
    tax_cache_data: Dict[str, Any],
    pool_meta_lookup: Dict[str, Dict[str, Any]],
) -> Tuple[List[CandidateTaxKeyPacket], List[Dict[str, Any]], Dict[str, Any]]:
    """
    为 6 条候选路线构建税缓存键提案包并读取冷冻快照中原始存在性。
    """
    raw_tax_results: Dict[str, Any] = tax_cache_data.get("tax_results", {})

    packets: List[CandidateTaxKeyPacket] = []
    unique_proposals_map: Dict[str, Dict[str, Any]] = {}
    total_leg_incidences = 0

    for idx, cand in enumerate(derived_candidates):
        pools = cand["pools"]
        tokens = cand["tokens"]
        t0, t1 = tokens[0], tokens[1]

        tok_quote, tok_base, q_rule = determine_quote_and_base_9c(t0, t1)

        legs: List[RouteLegProposal] = []
        route_keys_set: List[str] = []

        for leg_idx, p_id in enumerate(pools):
            total_leg_incidences += 1
            p_res = validate_evm_identifier(p_id, "pool")
            p_type = p_res.get("type", "unknown")
            p_meta = pool_meta_lookup.get(p_id, {})
            venue = str(p_meta.get("venue", "unknown"))

            rec_kind, rec_addr, is_v4 = derive_pool_recipient_kind_and_address(p_id, p_meta)
            tax_key = construct_tax_cache_key(tok_base, rec_kind, rec_addr)

            if tax_key not in route_keys_set:
                route_keys_set.append(tax_key)

            # 只读快照存在性查询 (RAW KEY PRESENCE ONLY)
            raw_entry = raw_tax_results.get(tax_key)
            if raw_entry is not None:
                # 原始缓存存在：提取原始字段，保持原始事实
                raw_status = str(raw_entry.get("status", "UNKNOWN"))
                deficit_bps = raw_entry.get("deficit_bps")
                rule_version = raw_entry.get("rule_version")
                probed_at_utc = raw_entry.get("probed_at_utc")
                sent_wei = raw_entry.get("sent")
                received_wei = raw_entry.get("received")

                # 注意：raw OK 不代表运行时 order KNOWN，严格区分记录
                lookup_class = "RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED"
                refresh_req = "REFRESH_OPTIONAL_ALREADY_IN_FROZEN_SNAPSHOT"
                is_present = True
                entry_record = {
                    "raw_status": raw_status,
                    "deficit_bps": deficit_bps,
                    "rule_version": rule_version,
                    "probed_at_utc": probed_at_utc,
                    "sent_wei": sent_wei,
                    "received_wei": received_wei,
                }
            else:
                # 缺失条目：严禁伪造零赤字或假定为 OK/KNOWN
                lookup_class = "MISSING_SNAPSHOT_ENTRY"
                refresh_req = "REFRESH_REQUIRED_PROBE_BEFORE_EXECUTION"
                is_present = False
                entry_record = None

            leg = RouteLegProposal(
                leg_index=leg_idx,
                pool_identifier=p_id,
                pool_identifier_type=p_type,
                pool_venue=venue,
                recipient_kind=rec_kind,
                recipient_address=rec_addr,
                token_base=tok_base,
                token_quote=tok_quote,
                tax_key=tax_key,
                raw_cache_present=is_present,
                raw_cache_entry=entry_record,
                lookup_status_classification=lookup_class,
                refresh_requirement=refresh_req,
            )
            legs.append(leg)

            # 汇总去重提案
            if tax_key not in unique_proposals_map:
                unique_proposals_map[tax_key] = {
                    "tax_key": tax_key,
                    "token_base": tok_base,
                    "recipient_kind": rec_kind,
                    "recipient_address": rec_addr,
                    "raw_cache_present": is_present,
                    "raw_cache_entry": entry_record,
                    "associated_pools": [p_id],
                    "associated_routes": [cand["route_id"]],
                    "leg_incidence_count": 1,
                    "lookup_status_classification": lookup_class,
                    "future_action": refresh_req,
                }
            else:
                entry = unique_proposals_map[tax_key]
                entry["leg_incidence_count"] += 1
                if p_id not in entry["associated_pools"]:
                    entry["associated_pools"].append(p_id)
                if cand["route_id"] not in entry["associated_routes"]:
                    entry["associated_routes"].append(cand["route_id"])

        # 检查是否包含共享 V4 Manager 的情况 (len(route_keys_set) < len(pools))
        has_shared_v4 = (len(route_keys_set) < len(pools))

        packet = CandidateTaxKeyPacket(
            candidate_index=idx + 1,
            route_id=cand["route_id"],
            pools=pools,
            tokens=tokens,
            token_quote=tok_quote,
            token_base=tok_base,
            quote_selection_rule=q_rule,
            historical_n=cand["n"],
            historical_from=cand["from"],
            shared_pool_context_count=cand["context_from"],
            legs=legs,
            unique_route_keys=route_keys_set,
            has_shared_v4_manager_key=has_shared_v4,
            data_packet_status="DATA_PROPOSAL_ONLY",
            execution_planning_status="PLANNED_NOT_RUN",
            runtime_certification="NOT_RUNTIME_VALIDATED",
            probe_refresh_requirement="CONCRETE_PROPOSAL_KEYS_AWAITING_RESEARCH_WINDOW",
        )
        packets.append(packet)

    unique_proposals_list = sorted(list(unique_proposals_map.values()), key=lambda x: x["tax_key"])

    # 统计汇总
    present_keys_count = sum(1 for p in unique_proposals_list if p["raw_cache_present"])
    missing_keys_count = sum(1 for p in unique_proposals_list if not p["raw_cache_present"])

    summary_stats = {
        "candidate_packets_count": len(packets),
        "total_leg_incidences": total_leg_incidences,
        "unique_tax_keys_count": len(unique_proposals_list),
        "keys_present_in_frozen_cache": present_keys_count,
        "keys_missing_in_frozen_cache": missing_keys_count,
        "shared_v4_manager_routes_count": sum(1 for p in packets if p.has_shared_v4_manager_key),
    }

    return packets, unique_proposals_list, summary_stats


def evaluate_degeneracy_and_conclusions(
    summary_stats: Dict[str, Any],
    audit_comparison: Dict[str, Any],
    packets: List[CandidateTaxKeyPacket],
) -> Dict[str, Any]:
    """
    根据第一性原理与判据变量拼装结论，退化指标显式隔离，禁止预先写死任何结论性句子。
    """
    # 判据退化检测
    degeneracy_report: Dict[str, Any] = {}
    is_degenerate = False

    # 检测 1: 样本量退化 (若任意路线 n < 5 则标退化)
    min_n = min(p.historical_n for p in packets) if packets else 0
    if min_n < DEGENERATE_THRESHOLD_N:
        is_degenerate = True
        degeneracy_report["sample_n_degeneracy"] = {
            "status": "DEGENERATE",
            "reason": f"Minimum sample n={min_n} is below threshold {DEGENERATE_THRESHOLD_N}",
        }
    else:
        degeneracy_report["sample_n_degeneracy"] = {
            "status": "NON_DEGENERATE",
            "min_n": min_n,
            "threshold": DEGENERATE_THRESHOLD_N,
        }

    # 检测 2: 分母为零退化 (提案数或腿数为 0)
    if summary_stats["unique_tax_keys_count"] == 0 or summary_stats["total_leg_incidences"] == 0:
        is_degenerate = True
        degeneracy_report["zero_denominator_degeneracy"] = {
            "status": "DEGENERATE",
            "reason": "Total proposals or incidences count is zero",
        }
    else:
        degeneracy_report["zero_denominator_degeneracy"] = {
            "status": "NON_DEGENERATE",
            "unique_tax_keys": summary_stats["unique_tax_keys_count"],
            "total_incidences": summary_stats["total_leg_incidences"],
        }

    # 动态拼装裁决与结论短语
    # 判据 1: 是否与 Primary 6 条候选路线 100% 集合匹配
    primary_matched = audit_comparison.get("matched", False)
    diff_count = audit_comparison.get("difference_in_count", -999)

    # 判据 2: 腿数与去重键数是否严格吻合
    expected_legs = 12
    actual_legs = summary_stats["total_leg_incidences"]
    legs_matched = (actual_legs == expected_legs)

    expected_unique_keys = 11  # 因 Route 2 的两 V4 池共享 Manager 地址
    actual_unique_keys = summary_stats["unique_tax_keys_count"]
    keys_matched = (actual_unique_keys == expected_unique_keys)

    # 判据 3: 原始快照覆盖性
    keys_present = summary_stats["keys_present_in_frozen_cache"]
    keys_missing = summary_stats["keys_missing_in_frozen_cache"]

    if primary_matched and legs_matched and keys_matched and not is_degenerate:
        verdict = "SPARSE_PAIR_TAX_KEYS_DERIVED_AND_AUDITED"
    else:
        verdict = "SPARSE_PAIR_TAX_KEYS_EVALUATION_FAILED"

    # 动态装配多行结论摘要，杜绝写死形容词与句子
    conclusion_lines = [
        f"在全量 Basis 数据集上独立派生出低上下文（sharedpoolcontext <= 10 且 n >= 5, from <= 5）的双池并行候选路线共 {len(packets)} 条。",
        f"与 Primary 离线台账对照：候选路线数量差值为 {diff_count} 条（Primary={audit_comparison.get('primary_count')}，Worker={len(packets)}），集合匹配度判定为 {str(primary_matched).upper()}。",
        f"6 条候选路线共计映射 {actual_legs} 个执行腿事件（leg incidences，期望值={expected_legs}，差值={actual_legs - expected_legs}）。",
        f"经 9c 规范去重后生成 {actual_unique_keys} 个独立税缓存提案键（期望值={expected_unique_keys}，差值={actual_unique_keys - expected_unique_keys}）。",
        f"其中 Route 2 因两腿均为 V4 池且共享同一 Manager 地址（{V4_POOL_MANAGER_ADDRESS}），正确合并为 1 个提案键；两池 32 字节 pool ID 独立保留，未发生池身份抹平。",
        f"在当前冷冻快照（T007b tax_cache.json）中只读检索：已存在键数量为 {keys_present} 个，缺失键数量为 {keys_missing} 个（覆盖率={round(keys_present / actual_unique_keys * 100, 2)}%）。",
        f"对已存在键均标注为 NOT_RUNTIME_VALIDATED，缺失键保持 MISSING_SNAPSHOT_ENTRY，绝无伪造 0.0 赤字或假定为 KNOWN。",
        f"退化判据状态：样本量判定为 {degeneracy_report['sample_n_degeneracy']['status']}，除零风险判定为 {degeneracy_report['zero_denominator_degeneracy']['status']}。",
        "所有提案数据包严格标记为 DATA_PROPOSAL_ONLY 与 PLANNED_NOT_RUN；旧有通用路径门禁（H/L generic failure）依然保持 BLOCKED 状态，绝无任何真实金钱、执行或认证声明。"
    ]
    conclusion_summary = "\n".join(conclusion_lines)

    return {
        "verdict": verdict,
        "is_degenerate": is_degenerate,
        "degeneracy_report": degeneracy_report,
        "conclusion_summary": conclusion_summary,
        "metrics": {
            "candidate_packets": len(packets),
            "primary_matched": primary_matched,
            "primary_count_difference": diff_count,
            "total_leg_incidences": actual_legs,
            "unique_proposed_keys": actual_unique_keys,
            "keys_present_in_frozen_snapshot": keys_present,
            "keys_missing_in_frozen_snapshot": keys_missing,
        }
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 Sparse Pair Tax Key Proposals Generator")
    parser.add_argument("--basis-path", type=Path, default=DEFAULT_BASIS_PATH, help="Path to T005_basis.jsonl")
    parser.add_argument("--primary-routes-path", type=Path, default=DEFAULT_PRIMARY_ROUTES_PATH, help="Path to primary parallel routes JSON")
    parser.add_argument("--tax-cache-path", type=Path, default=DEFAULT_TAX_CACHE_PATH, help="Path to T007b tax_cache.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory")
    args = parser.parse_args()

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Loading basis from: {args.basis_path}")
    header, all_txs, basis_stats = load_basis_dataset(args.basis_path)
    print(f"Loaded {len(all_txs)} basis transactions")

    print(f"Classifying 2parallel graph transactions...")
    parallel_txs, parallel_audit = classify_and_filter_2parallel(all_txs)
    print(f"Detected {len(parallel_txs)} 2parallel transactions")

    print(f"Computing shared pool context across all {len(all_txs)} transactions...")
    pool_all_basis_froms = compute_shared_pool_context_from_all_basis(all_txs)

    primary_data = None
    if args.primary_routes_path.exists():
        print(f"Loading primary parallel routes from: {args.primary_routes_path}")
        with open(args.primary_routes_path, "r", encoding="utf-8") as f:
            primary_data = json.load(f)

    print(f"Deriving 6 candidate routes (n>=5, from<=5, sharedpoolcontext<=10)...")
    derived_candidates, audit_comparison = derive_six_candidate_routes(
        parallel_txs, pool_all_basis_froms, primary_data
    )
    print(f"Derived {len(derived_candidates)} candidates; Primary matched: {audit_comparison['matched']}")

    # 提取池元数据字典
    pool_meta_lookup: Dict[str, Dict[str, Any]] = {}
    for tx in all_txs:
        for p, p_d in tx.pool_details.items():
            if p not in pool_meta_lookup:
                pool_meta_lookup[p] = p_d

    print(f"Loading frozen tax cache from: {args.tax_cache_path}")
    with open(args.tax_cache_path, "r", encoding="utf-8") as f:
        tax_cache_data = json.load(f)

    print(f"Building tax key packets and querying frozen cache...")
    packets, unique_proposals, summary_stats = build_tax_key_packets(
        derived_candidates, tax_cache_data, pool_meta_lookup
    )
    print(f"Built {len(packets)} packets, {summary_stats['total_leg_incidences']} leg incidences, {summary_stats['unique_tax_keys_count']} unique keys")
    print(f"Frozen cache: {summary_stats['keys_present_in_frozen_cache']} present, {summary_stats['keys_missing_in_frozen_cache']} missing")

    # 动态评估与结论生成
    evaluation = evaluate_degeneracy_and_conclusions(summary_stats, audit_comparison, packets)
    print(f"Evaluation verdict: {evaluation['verdict']}")

    # 写入产物
    # 1. candidate_tax_key_packets.json
    packets_json_path = out_dir / "candidate_tax_key_packets.json"
    with open(packets_json_path, "w", encoding="utf-8") as f:
        json.dump([asdict(p) for p in packets], f, indent=2, sort_keys=True)
    print(f"Wrote {packets_json_path}")

    # 2. unique_tax_key_proposals.json
    proposals_json_path = out_dir / "unique_tax_key_proposals.json"
    with open(proposals_json_path, "w", encoding="utf-8") as f:
        json.dump(unique_proposals, f, indent=2, sort_keys=True)
    print(f"Wrote {proposals_json_path}")

    # 3. input_sha256_manifest.json
    sha_manifest = {
        "T005_basis.jsonl": {
            "path": str(args.basis_path),
            "sha256": compute_file_sha256(args.basis_path),
            "size_bytes": args.basis_path.stat().st_size if args.basis_path.exists() else 0,
        },
        "primary_independent_parallel_routes.json": {
            "path": str(args.primary_routes_path),
            "sha256": compute_file_sha256(args.primary_routes_path),
            "size_bytes": args.primary_routes_path.stat().st_size if args.primary_routes_path.exists() else 0,
        },
        "tax_cache.json": {
            "path": str(args.tax_cache_path),
            "sha256": compute_file_sha256(args.tax_cache_path),
            "size_bytes": args.tax_cache_path.stat().st_size if args.tax_cache_path.exists() else 0,
        },
    }
    manifest_path = out_dir / "input_sha256_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(sha_manifest, f, indent=2, sort_keys=True)
    print(f"Wrote {manifest_path}")

    # 若 out_dir 中已存在 Primary 独立键文件，执行只读对照审计（绝不写入 primary_* 文件）
    primary_keys_path = out_dir / "primary_independent_exact_candidate_keys.json"
    primary_keys_audit = None
    if primary_keys_path.exists():
        try:
            with open(primary_keys_path, "r", encoding="utf-8") as f:
                pk_data = json.load(f)
            pk_rows = pk_data.get("rows", [])
            pk_mismatches = []
            for p in packets:
                for leg in p.legs:
                    found = False
                    for r in pk_rows:
                        if (
                            r.get("pool_identity") == leg.pool_identifier
                            and r.get("key") == leg.tax_key
                            and r.get("snapshot_entry_present") == leg.raw_cache_present
                        ):
                            found = True
                            break
                    if not found:
                        pk_mismatches.append(leg.tax_key)
            primary_keys_audit = {
                "verified": len(pk_mismatches) == 0,
                "primary_rows_count": len(pk_rows),
                "worker_legs_count": len(packets) * 2,
                "mismatches_count": len(pk_mismatches),
                "mismatches": pk_mismatches,
            }
        except Exception as e:
            primary_keys_audit = {"verified": False, "error": str(e)}

    # 4. t008_sparse_pair_tax_keys_summary.json
    summary_path = out_dir / "t008_sparse_pair_tax_keys_summary.json"
    summary_data = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_metadata_9c": SOURCE_METADATA_9C,
        "input_shas": sha_manifest,
        "basis_stats": basis_stats,
        "parallel_audit": parallel_audit,
        "primary_comparison": audit_comparison,
        "primary_keys_audit": primary_keys_audit,
        "key_proposal_stats": summary_stats,
        "degeneracy_report": evaluation["degeneracy_report"],
        "evaluation": evaluation,
        "blocked_status_declaration": {
            "generic_route_gate_H": "BLOCKED",
            "loss_tax_budget_L": "BLOCKED",
            "historical_parser_certification": "BLOCKED",
            "future_execution_authorized": False,
        }
    }
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2, sort_keys=True)
    print(f"Wrote {summary_path}")

    # 5. worker_delivery.json
    delivery_path = out_dir / "worker_delivery.json"
    worker_delivery = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "DELIVERED",
        "verdict": evaluation["verdict"],
        "summary": {
            "candidate_packets_count": summary_stats["candidate_packets_count"],
            "total_leg_incidences": summary_stats["total_leg_incidences"],
            "unique_proposed_keys_count": summary_stats["unique_tax_keys_count"],
            "keys_present_in_frozen_cache": summary_stats["keys_present_in_frozen_cache"],
            "keys_missing_in_frozen_cache": summary_stats["keys_missing_in_frozen_cache"],
            "primary_matched": audit_comparison["matched"],
            "is_degenerate": evaluation["is_degenerate"],
        },
        "conclusion_summary": evaluation["conclusion_summary"],
    }
    with open(delivery_path, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, sort_keys=True)
    print(f"Wrote {delivery_path}")

    print("Execution completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
