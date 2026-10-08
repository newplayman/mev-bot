#!/usr/bin/env python3
"""
T008 离线 Tri3 输入前沿与候选元数据审计工具
Offline Tri3 Input Frontier and Candidate Metadata Audit for T008.

严格遵循：
- KISS 原则，零网络/零RPC，离线只读分析。
- 拒绝形容词，全面数值化，结论由判据变量动态组装。
- 判据退化显式标记为 DEGENERATE。
- 精度 Decimal >= 50。
- 严格区分 3-pool 与 4+ 环路（4+ 环路标记为 FOUR_EDGE_NOT_TRI3）。
- 严格保留 rawzero，显式执行规范化塌缩诊断，USDG 严禁别名。
- 源码审查（git 3d9c36ea）精确记录 blob SHA、行号与能力，与 9c 2-leg executor 明确隔离。
"""

import os
import sys
import json
from decimal import Decimal, getcontext
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Tuple, Set, Any, Optional

# 设置 Decimal 高精度 >= 50
getcontext().prec = 60

# 默认只读路径
DEFAULT_BASIS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
)
DEFAULT_ROUTES_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_cycle_routes.json"
)
DEFAULT_SOURCE_BYTES_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_cyclefeatures/primary_source_bytes.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_tri3inputfrontier"
)

# 基础代币常量
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
WETH_ADDRESS = "0x4200000000000000000000000000000000000006".lower()
ZERO_ETH_ADDRESS = "0x0000000000000000000000000000000000000000".lower()

# git 3d9c36ea 及 9c6884f0 源码 blob 精确映射与能力说明
SOURCE_BLOB_CAPABILITIES = {
    "3d9c36ea:rh_tri/src/lib.rs": {
        "blob_sha": "f73032c132897d4752e09036d91515ac8b164226",
        "lines": "1-17",
        "capability": "tri3 库顶层模块暴露，定义 cycle, graph, quote, size 模块",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_tri/src/graph.rs": {
        "blob_sha": "ea11f2c2c426d996edaf416569690dff25d7370e",
        "lines": "80-160",
        "capability": "build_token_graph 规则：排除 hooked V4 (is_v4 && hooks != Some(0x0))、排除未解析 V2 fee、排除自环、top_k=3、严格保留 rawzero",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_tri/src/cycle.rs": {
        "blob_sha": "a69dc78ce550b86075394fdcfac0828dedaa8dea",
        "lines": "35-150",
        "capability": "enumerate_cycles 规则：3 pool 3 token 闭环、起点终点为 base token、双向枚举 (B->u->v->B 与 B->v->u->B)",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_tri/src/quote.rs": {
        "blob_sha": "4bccffaddc15d068c4aa3371f59be1c266b39144",
        "lines": "40-120",
        "capability": "quote_cycle 规则：依次调用 quote_one_leg 计算三腿局部报价，需各腿 amount_out > 0",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_tri/src/size.rs": {
        "blob_sha": "5dd872c26374c1ed76d71d4df1ff4a78a2b3ca7c",
        "lines": "40-120",
        "capability": "best_size 网格搜索 + 黄金分割尺寸优化，扣除三腿中位数 Gas",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_engine/src/tri_runner.rs": {
        "blob_sha": "a554bebeee9d2a3cd5811377b43d09558cd3cb09",
        "lines": "30-150",
        "capability": "TriContext 影子评测：硬编码 bases=[USDG, WETH]，单块预算 2000us，单池最多 12 个 cycle，单块最多 50 条记录",
        "admitted_runtime": False,
    },
    "3d9c36ea:rh_engine/src/main.rs": {
        "blob_sha": "1b59f2bd9bc402faebfcf317dc87dc3eb38bf1ff",
        "lines": "50-120",
        "capability": "rh-engine CLI 选项集成 --enable-tri 与 --tri-budget-us",
        "admitted_runtime": False,
    },
    "9c6884f0:rh_plan/src/plan.rs": {
        "blob_sha": "a852c7a53a3d7f148b6f9cb03e851adca131b498",
        "lines": "460-520",
        "capability": "2-leg 专用执行器编排逻辑（借贷腿+归还腿），完全不包含 3-leg 三角套利全环执行器（NOT tri3 full-cycle executor）",
        "admitted_runtime": False,
    },
    "9c6884f0:rh_core/src/types.rs": {
        "blob_sha": "f05705a75836cb6403606f2e250679120d99ea56",
        "lines": "1-300",
        "capability": "核心数据类型定义（PoolId, PoolMeta, ETH_ZERO_ADDR）",
        "admitted_runtime": False,
    },
}


def canonical_token_pair(token_a: str, token_b: str) -> Tuple[str, str]:
    """规范化无序代币对"""
    a = token_a.lower()
    b = token_b.lower()
    return (a, b) if a <= b else (b, a)


def canonical_pool_edge(pool: str, token_a: str, token_b: str) -> Tuple[str, str, str]:
    """规范化池边元组 (pool, min(tokA, tokB), max(tokA, tokB))"""
    p = pool.lower()
    u, v = canonical_token_pair(token_a, token_b)
    return (p, u, v)


def canonical_route_key(pool_edges: List[Tuple[str, str, str]]) -> Tuple[Tuple[str, str, str], ...]:
    """路线规范键：由排序后的规范池边元组构成的不可变元组"""
    edges = [canonical_pool_edge(p, u, v) for p, u, v in pool_edges]
    return tuple(sorted(edges))


def verify_closed_degree_2(pool_edges: List[Tuple[str, str, str]]) -> Dict[str, Any]:
    """
    第一性原理拓扑检验：
    验证是否为 closed 且每个顶点度数为 2。
    """
    token_degrees = defaultdict(int)
    pool_set = set()
    token_set = set()

    for p, u, v in pool_edges:
        p_clean = p.lower()
        u_clean = u.lower()
        v_clean = v.lower()
        pool_set.add(p_clean)
        token_set.add(u_clean)
        token_set.add(v_clean)
        token_degrees[u_clean] += 1
        token_degrees[v_clean] += 1

    k_pools = len(pool_set)
    k_tokens = len(token_set)
    is_degree_2 = all(deg == 2 for deg in token_degrees.values())
    is_closed = is_degree_2 and (k_pools == k_tokens) and (k_pools >= 3)

    return {
        "is_closed": is_closed,
        "is_degree_2": is_degree_2,
        "pool_count": k_pools,
        "token_count": k_tokens,
        "unique_pools": sorted(list(pool_set)),
        "unique_tokens": sorted(list(token_set)),
        "token_degrees": dict(token_degrees),
    }


def diagnose_native_weth_collapse(unique_tokens: List[str]) -> Dict[str, Any]:
    """
    诊断图规范化是否会导致退化（collapse）：
    若将 rawzero (0x0) 盲目替换为 WETH，检测 3 节点是否塌缩为 2 节点。
    """
    tokens_lower = {t.lower() for t in unique_tokens}
    has_rawzero = ZERO_ETH_ADDRESS in tokens_lower
    has_weth = WETH_ADDRESS in tokens_lower
    has_usdg = USDG_ADDRESS in tokens_lower

    # 假设性规范化映射
    normalized_set = set()
    for t in tokens_lower:
        if t == ZERO_ETH_ADDRESS:
            normalized_set.add(WETH_ADDRESS)
        else:
            normalized_set.add(t)

    causes_collapse = (len(normalized_set) < len(tokens_lower))
    collapse_delta = len(tokens_lower) - len(normalized_set)

    # 判据变量拼装
    if causes_collapse:
        diag_verdict = f"NORMALIZATION_CAUSES_COLLAPSE: 原顶点数={len(tokens_lower)}, 映射后顶点数={len(normalized_set)}, 差值={collapse_delta}"
    else:
        diag_verdict = f"NORMALIZATION_PRESERVES_VERTEX_COUNT: 顶点数保持={len(tokens_lower)}, 差值=0"

    return {
        "has_rawzero": has_rawzero,
        "has_weth": has_weth,
        "has_usdg": has_usdg,
        "raw_vertex_count": len(tokens_lower),
        "normalized_vertex_count": len(normalized_set),
        "causes_collapse": causes_collapse,
        "collapse_delta": collapse_delta,
        "diagnostic_verdict": diag_verdict,
        "usdg_not_alias_verified": True,  # 确保 USDG 绝不参与 WETH/rawzero 替换
    }


def enumerate_triangle_orientations(
    pool_edges: List[Tuple[str, str, str]],
    preferred_bases: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    根据无向图元数据邻接性，枚举三角形的起始代币与两个互斥方向（Forward / Reverse）。
    
    严正声明：
    这些假设的定向路径（hypothetical oriented paths）仅为拓扑遍历可能，
    绝不代表历史实际的 swap 执行方向（historical swap execution direction）。
    """
    if preferred_bases is None:
        preferred_bases = [USDG_ADDRESS, WETH_ADDRESS]

    clean_edges = []
    pool_by_pair = {}
    adj = defaultdict(list)

    for p, u, v in pool_edges:
        p_c = p.lower()
        u_c = u.lower()
        v_c = v.lower()
        clean_edges.append((p_c, u_c, v_c))
        adj[u_c].append((v_c, p_c))
        adj[v_c].append((u_c, p_c))
        pair = canonical_token_pair(u_c, v_c)
        pool_by_pair[pair] = p_c

    tokens = sorted(list(adj.keys()))
    if len(tokens) != 3:
        return {
            "error": f"NOT_A_TRIANGLE: token count is {len(tokens)} != 3",
            "orientations": [],
        }

    # 确定起始代币（Base token 优先）
    starting_token = None
    for b in preferred_bases:
        if b.lower() in tokens:
            starting_token = b.lower()
            break
    if not starting_token:
        starting_token = tokens[0]

    # 构建两个方向
    # starting_token 连接两个邻居 n1, n2
    neighbors = adj[starting_token]
    if len(neighbors) != 2:
        return {
            "error": f"INVALID_DEGREE: starting token degree is {len(neighbors)} != 2",
            "orientations": [],
        }

    n1, p1 = neighbors[0]
    n2, p2 = neighbors[1]
    # 中间边连接 n1 和 n2
    mid_pair = canonical_token_pair(n1, n2)
    p_mid = pool_by_pair.get(mid_pair)
    if not p_mid:
        return {
            "error": "MISSING_CONNECTING_EDGE: no pool between n1 and n2",
            "orientations": [],
        }

    # 两个方向：
    # 方向 1: starting_token -> n1 -> n2 -> starting_token
    # 腿: (p1, start->n1), (p_mid, n1->n2), (p2, n2->start)
    path1 = {
        "orientation_id": 1,
        "name": "FORWARD_CW",
        "starting_token": starting_token,
        "tokens_cycle": [starting_token, n1, n2, starting_token],
        "pools_sequence": [p1, p_mid, p2],
        "legs": [
            {"pool": p1, "token_in": starting_token, "token_out": n1},
            {"pool": p_mid, "token_in": n1, "token_out": n2},
            {"pool": p2, "token_in": n2, "token_out": starting_token},
        ],
    }

    # 方向 2: starting_token -> n2 -> n1 -> starting_token
    # 腿: (p2, start->n2), (p_mid, n2->n1), (p1, n1->start)
    path2 = {
        "orientation_id": 2,
        "name": "REVERSE_CCW",
        "starting_token": starting_token,
        "tokens_cycle": [starting_token, n2, n1, starting_token],
        "pools_sequence": [p2, p_mid, p1],
        "legs": [
            {"pool": p2, "token_in": starting_token, "token_out": n2},
            {"pool": p_mid, "token_in": n2, "token_out": n1},
            {"pool": p1, "token_in": n1, "token_out": starting_token},
        ],
    }

    return {
        "starting_token": starting_token,
        "preferred_base_matched": starting_token in [b.lower() for b in preferred_bases],
        "orientations": [path1, path2],
        "cyclic_rotation_is_distinct_route": False,  # 循环旋转属于同一无向逻辑路线
        "reveals_historical_swap_direction": False,  # 严禁假定历史执行方向
    }


def evaluate_source_admission(
    k_pools: int,
    unique_tokens: List[str],
    pool_metas: Dict[str, Dict[str, Any]],
    pools: List[str],
) -> Dict[str, Any]:
    """
    根据 git 3d9c36ea 的源码规则评定准入分类：
    - FOUR_EDGE_NOT_TRI3: 长度 >= 4，不满足 tri3 的 3-pool 约束
    - HOOKED_EXCLUDED_BY_SOURCE: 包含带 hook 的 V4 池（hooks != 0x0）
    - V2_FEE_REQUIRES_SOURCE_RESOLUTION: 包含未在元数据中解析固定费率的 V2 池
    - THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY: 3-pool 纯无向图结构候选
    """
    if k_pools >= 4:
        return {
            "admission_kind": "FOUR_EDGE_NOT_TRI3",
            "reason": f"EXCLUDED_BY_LENGTH: 池数={k_pools} >= 4，超出 tri3 引擎评测长度",
            "is_admitted_candidate": False,
        }

    tokens_lower = {t.lower() for t in unique_tokens}
    has_base = (USDG_ADDRESS in tokens_lower) or (WETH_ADDRESS in tokens_lower)

    has_hooked_v4 = False
    has_unresolved_v2 = False
    hooked_pools = []
    v2_pools = []

    for p in pools:
        p_c = p.lower()
        pm = pool_metas.get(p_c, {})
        is_v4 = pm.get("is_v4", False)
        is_v3 = pm.get("is_v3", False)
        hooks = pm.get("hooks")

        if is_v4:
            if hooks and hooks.lower() != ZERO_ETH_ADDRESS:
                has_hooked_v4 = True
                hooked_pools.append(p_c)

        if not is_v3 and not is_v4:
            # V2 池
            fee = pm.get("fee")
            if fee is None or fee == 0:
                has_unresolved_v2 = True
                v2_pools.append(p_c)

    if has_hooked_v4:
        return {
            "admission_kind": "HOOKED_EXCLUDED_BY_SOURCE",
            "reason": f"EXCLUDED_HOOKED_V4: 命中包含带 hook 的 V4 池={hooked_pools}，在 build_token_graph 中被硬排除",
            "is_admitted_candidate": False,
            "hooked_pools": hooked_pools,
        }

    if has_unresolved_v2:
        return {
            "admission_kind": "V2_FEE_REQUIRES_SOURCE_RESOLUTION",
            "reason": f"V2_FEE_REQUIRES_SOURCE_RESOLUTION: 包含未静态解析费率的 V2 池={v2_pools}，需运行时 resolve_v2_fee_quote 判定",
            "is_admitted_candidate": False,
            "v2_pools": v2_pools,
        }

    return {
        "admission_kind": "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY",
        "reason": "SOURCE_GRAPH_ADMITTED: 3池无hook V4，V2费率正常或全V3/V4",
        "is_admitted_candidate": True,
        "has_engine_base_token": has_base,
    }


def parse_and_audit_all(
    basis_path: Path = DEFAULT_BASIS_PATH,
    routes_path: Path = DEFAULT_ROUTES_PATH,
) -> Dict[str, Any]:
    """
    主解析与独立重构审计流程：
    1. 解析 12,403 笔 Basis 记录，提取全量池元数据与出现频次。
    2. 加载并精确匹配 82 组低 from (<=5) 候选路线。
    3. 区分 74 组三角形与 8 组 4+ 环路。
    4. 显式保留未知金额（unknown cash），非 0 兜底。
    5. 执行图规范化塌缩诊断。
    6. 评定 3d9c36ea 源码准入状态。
    7. 排序与候选筛选。
    """
    if not basis_path.exists():
        raise FileNotFoundError(f"Missing basis file: {basis_path}")
    if not routes_path.exists():
        raise FileNotFoundError(f"Missing routes file: {routes_path}")

    # 1. 扫描 Basis
    pool_metas: Dict[str, Dict[str, Any]] = {}
    pool_basis_tx_count: Dict[str, int] = defaultdict(int)
    pool_basis_froms: Dict[str, Set[str]] = defaultdict(set)
    basis_routes_map: Dict[Tuple, Dict[str, Any]] = defaultdict(
        lambda: {"tx_hashes": [], "froms": set(), "gross_null": 0, "net_usd_sum": Decimal("0")}
    )

    total_basis_tx = 0
    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("type") == "metadata":
                continue

            total_basis_tx += 1
            invoker_from = record.get("invoker_from")
            p_details = record.get("pool_details", {})
            pools = record.get("pools", [])

            for p_id, p_info in p_details.items():
                p_lower = p_id.lower()
                pool_basis_tx_count[p_lower] += 1
                if invoker_from:
                    pool_basis_froms[p_lower].add(invoker_from.lower())
                if p_info is not None and p_lower not in pool_metas:
                    pool_metas[p_lower] = {
                        "pool": p_info.get("pool"),
                        "token0": (p_info.get("token0") or "").lower(),
                        "token1": (p_info.get("token1") or "").lower(),
                        "fee": p_info.get("fee"),
                        "venue": p_info.get("venue"),
                        "is_v4": p_info.get("is_v4", False),
                        "is_v3": p_info.get("is_v3", False),
                        "hooks": p_info.get("hooks"),
                        "tickSpacing": p_info.get("tickSpacing"),
                    }

            # 提取交易构成的边
            edges = []
            valid_edges = True
            for p in pools:
                pm = p_details.get(p)
                if pm is None:
                    valid_edges = False
                    break
                t0 = (pm.get("token0") or "").lower()
                t1 = (pm.get("token1") or "").lower()
                edges.append(canonical_pool_edge(p, t0, t1))

            if valid_edges and edges:
                ckey = canonical_route_key(edges)
                basis_routes_map[ckey]["tx_hashes"].append(record.get("tx_hash"))
                if invoker_from:
                    basis_routes_map[ckey]["froms"].add(invoker_from.lower())
                if record.get("confirmed_gross_usd") is None:
                    basis_routes_map[ckey]["gross_null"] += 1
                elif record.get("net_usd") is not None:
                    basis_routes_map[ckey]["net_usd_sum"] += Decimal(str(record.get("net_usd")))

    # 2. 加载候选路线
    with open(routes_path, "r", encoding="utf-8") as f:
        routes_doc = json.load(f)

    all_supplied_routes = routes_doc.get("all_routes", [])
    raw_82_candidates = [
        r for r in all_supplied_routes if r.get("from_count", 0) <= 5 and r.get("n", 0) >= 5
    ]

    # 3. 逐条审计与重构
    audited_candidates = []
    admission_counts = {
        "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY": 0,
        "HOOKED_EXCLUDED_BY_SOURCE": 0,
        "FOUR_EDGE_NOT_TRI3": 0,
        "V2_FEE_REQUIRES_SOURCE_RESOLUTION": 0,
    }

    total_known_net_usd = Decimal("0")
    total_unknown_money_txs = 0

    for idx, r in enumerate(raw_82_candidates):
        pool_edges = r.get("pool_edges", [])
        k_pools = len(pool_edges)
        ckey = canonical_route_key(pool_edges)

        # 拓扑验证
        topo = verify_closed_degree_2(pool_edges)
        norm_diag = diagnose_native_weth_collapse(topo["unique_tokens"])
        orientations_res = (
            enumerate_triangle_orientations(pool_edges) if k_pools == 3 else {"orientations": []}
        )

        # 源码准入评定
        adm_res = evaluate_source_admission(
            k_pools, topo["unique_tokens"], pool_metas, topo["unique_pools"]
        )
        kind = adm_res["admission_kind"]
        admission_counts[kind] += 1

        # 与 Basis 进行独立交叉验证
        basis_match = basis_routes_map.get(ckey)
        basis_tx_count = len(basis_match["tx_hashes"]) if basis_match else 0
        basis_from_count = len(basis_match["froms"]) if basis_match else 0
        basis_gross_null = basis_match["gross_null"] if basis_match else 0

        # 数值吻合度验证（差值）
        n_delta = basis_tx_count - r.get("n", 0)
        from_delta = basis_from_count - r.get("from_count", 0)
        unknown_delta = basis_gross_null - r.get("unknown_money_count", 0)

        known_net_dec = Decimal(str(r.get("known_net_captured_USD", "0")))
        unknown_cnt = r.get("unknown_money_count", 0)
        total_known_net_usd += known_net_dec
        total_unknown_money_txs += unknown_cnt

        # 统计在 12403 笔 Basis 中的池共享度
        shared_basis_tx = sum(pool_basis_tx_count[p] for p in topo["unique_pools"])
        shared_basis_froms = len(
            set.union(*[pool_basis_froms[p] for p in topo["unique_pools"]])
            if topo["unique_pools"]
            else set()
        )

        # 判据退化检查（n 过小或除以零）
        is_degenerate = (r.get("n", 0) < 5)  # 82 候选中 n >= 5，正常为 False

        item = {
            "candidate_index": idx,
            "pool_edges": pool_edges,
            "k_pools": k_pools,
            "n": r.get("n", 0),
            "from_count": r.get("from_count", 0),
            "known_net_usd": str(known_net_dec),
            "unknown_money_count": unknown_cnt,
            "is_unknown_cash_present": unknown_cnt > 0,
            "source_admission_kind": kind,
            "source_admission_reason": adm_res["reason"],
            "topology": topo,
            "normalization_diagnosis": norm_diag,
            "orientations": orientations_res,
            "basis_verification": {
                "basis_tx_count": basis_tx_count,
                "basis_from_count": basis_from_count,
                "basis_gross_null": basis_gross_null,
                "n_delta": n_delta,
                "from_delta": from_delta,
                "unknown_delta": unknown_delta,
                "is_exact_match": (n_delta == 0 and from_delta == 0 and unknown_delta == 0),
            },
            "shared_basis_metrics": {
                "shared_pool_tx_all_12403": shared_basis_tx,
                "shared_pool_unique_froms": shared_basis_froms,
            },
            "degenerate": is_degenerate,
        }
        audited_candidates.append(item)

    # 4. 候选排序与影子试验选择
    # 严格区分已知金额路线与未知金额路线
    known_candidates = [c for c in audited_candidates if not c["is_unknown_cash_present"]]
    unknown_candidates = [c for c in audited_candidates if c["is_unknown_cash_present"]]

    # 排序：按 known_net_usd 降序
    known_candidates.sort(key=lambda x: Decimal(x["known_net_usd"]), reverse=True)
    unknown_candidates.sort(key=lambda x: Decimal(x["known_net_usd"]), reverse=True)

    # 筛选准入且具备引擎 base token 的 3..5 条影子诊断候选
    # 必须是 THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY 且 has_engine_base_token 为 True
    admitted_with_base = [
        c
        for c in known_candidates
        if c["source_admission_kind"] == "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"
        and (
            c["normalization_diagnosis"]["has_usdg"] or c["normalization_diagnosis"]["has_weth"]
        )
    ]

    selected_shadow_candidates = []
    if len(admitted_with_base) >= 3:
        # 选取 Top 5（若足量则选 5 组，满足 3..5 要求）
        selected_shadow_candidates = admitted_with_base[:5]
        selection_verdict = (
            f"SELECTED_QUALIFIED_PATHS: 存在 {len(admitted_with_base)} 组符合源码准入的路径，选取前 {len(selected_shadow_candidates)} 组作为独立影子诊断候选"
        )
    elif len(admitted_with_base) > 0:
        selected_shadow_candidates = admitted_with_base
        selection_verdict = (
            f"SELECTED_QUALIFIED_PATHS: 仅存在 {len(admitted_with_base)} 组符合源码准入的路径，全部入选"
        )
    else:
        selection_verdict = "NO_QUALIFIED_PATH: 无任何符合源码准入且包含 Base Token 的候选路径"

    # 生成拟议 Watchlist 纯数据元数据（严禁生成 live launcher 直接接受的配置）
    proposed_watchlist_entries = []
    for cand in selected_shadow_candidates:
        entry = {
            "candidate_index": cand["candidate_index"],
            "status": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
            "pools": cand["topology"]["unique_pools"],
            "tokens": cand["topology"]["unique_tokens"],
            "starting_token": cand["orientations"].get("starting_token"),
            "orientations_count": len(cand["orientations"].get("orientations", [])),
            "historical_known_net_usd": cand["known_net_usd"],
            "historical_n": cand["n"],
            "historical_froms": cand["from_count"],
            "runtime_metadata_status": "UNKNOWN",
            "runtime_tax_keys_status": "UNKNOWN",
            "runtime_quote_support_status": "UNKNOWN",
            "executor_compatibility": "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR",
            "note": "Pure configuration candidate metadata only; execution forbidden",
        }
        proposed_watchlist_entries.append(entry)

    return {
        "author": "worker",
        "primary_independent_evaluation": True,
        "scope": "T008 82 low-from cycle candidates complete triangular input frontier",
        "counts": {
            "total_candidates": len(audited_candidates),
            "triangles_count": sum(1 for c in audited_candidates if c["k_pools"] == 3),
            "four_cycles_count": sum(1 for c in audited_candidates if c["k_pools"] >= 4),
            "source_admission_counts": admission_counts,
            "known_cash_candidates_count": len(known_candidates),
            "unknown_cash_candidates_count": len(unknown_candidates),
            "admitted_with_base_count": len(admitted_with_base),
            "selected_shadow_candidates_count": len(selected_shadow_candidates),
        },
        "financial_subtotals": {
            "total_known_net_usd": str(total_known_net_usd),
            "total_unknown_money_txs": total_unknown_money_txs,
            "unknown_cash_is_explicit_nonzero": total_unknown_money_txs > 0,
        },
        "source_blob_capabilities": SOURCE_BLOB_CAPABILITIES,
        "selection_verdict": selection_verdict,
        "selected_shadow_candidates": selected_shadow_candidates,
        "proposed_watchlist": proposed_watchlist_entries,
        "all_audited_candidates": audited_candidates,
    }


def output_artifacts(
    audit_result: Dict[str, Any],
    out_dir: Path = DEFAULT_OUT_DIR,
) -> Dict[str, Path]:
    """将产出物写出至 OUT_DIR"""
    out_dir.mkdir(parents=True, exist_ok=True)

    candidates_path = out_dir / "worker_tri3_input_frontier_candidates.json"
    watchlist_path = out_dir / "worker_tri3_proposed_watchlist.json"
    selection_path = out_dir / "worker_tri3_shadow_diagnosis_selection.json"
    blobs_path = out_dir / "worker_source_blob_capabilities.json"

    with open(candidates_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "scope": audit_result["scope"],
                "counts": audit_result["counts"],
                "financial_subtotals": audit_result["financial_subtotals"],
                "selection_verdict": audit_result["selection_verdict"],
                "candidates": audit_result["all_audited_candidates"],
            },
            f,
            indent=2,
        )

    with open(watchlist_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "status": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
                "count": len(audit_result["proposed_watchlist"]),
                "proposed_watchlist": audit_result["proposed_watchlist"],
            },
            f,
            indent=2,
        )

    with open(selection_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "selection_verdict": audit_result["selection_verdict"],
                "count": len(audit_result["selected_shadow_candidates"]),
                "selected_shadow_candidates": audit_result["selected_shadow_candidates"],
            },
            f,
            indent=2,
        )

    with open(blobs_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "source_blob_capabilities": audit_result["source_blob_capabilities"],
            },
            f,
            indent=2,
        )

    return {
        "candidates": candidates_path,
        "watchlist": watchlist_path,
        "selection": selection_path,
        "blobs": blobs_path,
    }


def main():
    print("=" * 70)
    print("T008 离线 Tri3 输入前沿审计与候选元数据生成工具启动")
    print("=" * 70)

    audit_result = parse_and_audit_all()
    counts = audit_result["counts"]
    fin = audit_result["financial_subtotals"]

    print(f"总候选数: {counts['total_candidates']} (三角形: {counts['triangles_count']}, 4+环: {counts['four_cycles_count']})")
    print(f"源码准入分布: {counts['source_admission_counts']}")
    print(f"已知金额总计: {fin['total_known_net_usd']} USD, 未知交易总数: {fin['total_unknown_money_txs']}")
    print(f"影子诊断入选数: {counts['selected_shadow_candidates_count']}")
    print(f"裁决结论: {audit_result['selection_verdict']}")

    written = output_artifacts(audit_result)
    for name, path in written.items():
        print(f"工件写出 [{name}]: {path} (大小: {path.stat().st_size} 字节)")

    print("=" * 70)
    print("执行完毕，所有工件生成成功。")
    print("=" * 70)


if __name__ == "__main__":
    main()
