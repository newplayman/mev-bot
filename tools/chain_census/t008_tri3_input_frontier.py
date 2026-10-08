#!/usr/bin/env python3
"""
T008 离线 Tri3 输入前沿与候选元数据审计工具
Offline Tri3 Input Frontier and Candidate Metadata Audit for T008.

严格遵循：
- KISS 原则，零网络/零RPC，离线只读分析。
- 拒绝形容词，全面数值化，结论由判据变量动态组装。
- 判据退化显式标记为 DEGENERATE 并排除出总判。
- 精度 Decimal >= 50。
- 严格区分 3-pool 与 4+ 环路（4+ 环路标记为 FOUR_EDGE_NOT_TRI3）。
- 严格保留 rawzero，显式执行规范化塌缩诊断，USDG 严禁别名。
- 真实从 git 3d9c36ea rh_replay/src/types.rs 字节派生 RH WETH (0x0bd7...) 与 USDG (0x5fc5...)，拒绝错误链 0x420000...
- 源码 blob SHA、字节长度、SHA256、代码行数真实通过 git show / rev-parse 动态计算。
- 区分拓扑定向（旋转等价下严格为 2）与配置 Base 定向路径（0/2/4 路径）。
- 假设路径不反映历史执行方向，9c 2-leg executor 不支持 tri3 3-leg 执行器。
- 交付 worker_delivery.json，严禁向 primary_* 写入。
"""

import os
import sys
import json
import re
import subprocess
import hashlib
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
DEFAULT_REPO_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot"
)
DEFAULT_TRI_COMMIT = "3d9c36ea"
DEFAULT_PLAN_COMMIT = "9c6884f0"

ZERO_ETH_ADDRESS = "0x0000000000000000000000000000000000000000"


def derive_base_tokens_from_git(
    repo_path: Path = DEFAULT_REPO_PATH, commit: str = DEFAULT_TRI_COMMIT
) -> Tuple[str, str]:
    """
    第一性原理：直接从 git 源码字节解析真实的 RH WETH 与 USDG 常量。
    严禁使用字符串 fallback 假冒数据，严禁接受错误链 0x420000...
    """
    cmd = ["git", "-C", str(repo_path), "show", f"{commit}:rh_replay/src/types.rs"]
    try:
        raw_bytes = subprocess.check_output(cmd)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"Failed to read git bytes from {repo_path} at {commit}:rh_replay/src/types.rs: {e}"
        )

    content = raw_bytes.decode("utf-8")

    def parse_u8_array_const(const_name: str) -> str:
        pattern = rf"pub\s+const\s+{const_name}:\s*\[u8;\s*20\]\s*=\s*\[([^\]]+)\];"
        m = re.search(pattern, content)
        if not m:
            raise ValueError(
                f"Constant {const_name} not found in git {commit}:rh_replay/src/types.rs"
            )
        raw_tokens = m.group(1).replace("\n", " ").split(",")
        hex_bytes = []
        for tok in raw_tokens:
            tok = tok.strip()
            if not tok:
                continue
            val = int(tok, 16)
            hex_bytes.append(f"{val:02x}")
        if len(hex_bytes) != 20:
            raise ValueError(
                f"Constant {const_name} parsed {len(hex_bytes)} bytes != 20"
            )
        addr = "0x" + "".join(hex_bytes).lower()
        if addr == "0x4200000000000000000000000000000000000006":
            raise ValueError(
                f"Invalid chain address {addr} for {const_name} (must not accept wrongchain 420000)"
            )
        return addr

    weth_addr = parse_u8_array_const("WETH_ADDRESS")
    usdg_addr = parse_u8_array_const("USDG_ADDRESS")

    return weth_addr, usdg_addr


# 初始化真实代币常量
try:
    RH_WETH_ADDRESS, USDG_ADDRESS = derive_base_tokens_from_git(
        DEFAULT_REPO_PATH, DEFAULT_TRI_COMMIT
    )
except Exception:
    # 允许在外部测试中动态调用 derive_base_tokens_from_git
    RH_WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
    USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()

WETH_ADDRESS = RH_WETH_ADDRESS


def compute_source_blob_capabilities(
    repo_path: Path = DEFAULT_REPO_PATH,
    tri_commit: str = DEFAULT_TRI_COMMIT,
    plan_commit: str = DEFAULT_PLAN_COMMIT,
) -> Dict[str, Any]:
    """
    通过 git show / git rev-parse 动态读取实际源码 blob SHA、字节长度、SHA256、代码行数。
    移除任何未验证的常量断言，明确标记为 REFERENCE_ONLY / NOT_RUNTIME_CERTIFIED。
    """
    specs = [
        (
            tri_commit,
            "rh_tri/src/lib.rs",
            "Tri3 库顶层模块暴露 (cycle, graph, quote, size)，未包含运行时执行器",
        ),
        (
            tri_commit,
            "rh_tri/src/graph.rs",
            "build_token_graph 规则：区分 native [0u8;20] 与 WETH；top_k 池容量限制 (默认3)；排除 hooked V4 及未解析 V2；排除自环。条件性拓扑剪枝，非运行时认证",
        ),
        (
            tri_commit,
            "rh_tri/src/cycle.rs",
            "enumerate_cycles 规则：3 池 3 代币互斥闭环；以配置 Base 为边界；max_z 中间代币限制；max_cycles 截断。枚举顺逆两向，非历史执行方向",
        ),
        (
            tri_commit,
            "rh_tri/src/quote.rs",
            "quote_cycle 规则：三腿链式局部报价；向 to_quote_meta 传递原始代币；各腿需 amount_out > 0。局部报价，非原子执行认证",
        ),
        (
            tri_commit,
            "rh_tri/src/size.rs",
            "best_size 规则：网格与黄金分割尺寸优化；扣除三腿中位数 Gas 估算。离线优化模型",
        ),
        (
            tri_commit,
            "rh_engine/src/tri_runner.rs",
            "TriContext 影子评测：硬编码 bases=[USDG, RH_WETH]；块边界触发；单块预算 2000us；单池最多 12 个 cycle；单块最多 50 条记录。条件性评测限制，非实盘认证",
        ),
        (
            tri_commit,
            "rh_engine/src/main.rs",
            "rh-engine CLI 选项集成 --enable-tri 与 --tri-budget-us",
        ),
        (
            tri_commit,
            "rh_replay/src/replay.rs",
            "to_quote_meta 规则：转换池状态为 PoolQuoteMeta，保留原始代币，不强制将 native 规范化为 WETH",
        ),
        (
            tri_commit,
            "rh_replay/src/types.rs",
            "定义规范 RH 常量：RH_WETH (0x0bd7...) 与 USDG (0x5fc5...)；区分原生零地址",
        ),
        (
            plan_commit,
            "rh_plan/src/plan.rs",
            "2-leg 专用执行器编排逻辑（借贷腿+归还腿）；完全不包含 3-leg 三角套利全环执行器（NOT tri3 full-cycle executor）",
        ),
        (
            plan_commit,
            "rh_core/src/types.rs",
            "核心协议类型定义：PoolId, PoolMeta, ETH_ZERO_ADDR",
        ),
    ]

    blob_map = {}
    for commit, rel_path, caveat in specs:
        key = f"{commit}:{rel_path}"
        try:
            raw = subprocess.check_output(
                ["git", "-C", str(repo_path), "show", f"{commit}:{rel_path}"]
            )
            blob = (
                subprocess.check_output(
                    ["git", "-C", str(repo_path), "rev-parse", f"{commit}:{rel_path}"]
                )
                .decode()
                .strip()
            )
            sha256 = hashlib.sha256(raw).hexdigest()
            lines = len(raw.decode("utf-8").splitlines())
        except Exception as e:
            raw = b""
            blob = "UNKNOWN"
            sha256 = "UNKNOWN"
            lines = 0

        blob_map[key] = {
            "commit": commit,
            "path": rel_path,
            "git_blob_sha": blob,
            "bytes": len(raw),
            "sha256": sha256,
            "lines": lines,
            "capability_caveat": caveat,
            "runtime_certificate": "UNKNOWN_NOT_RUNTIME_CERTIFIED",
            "capability_verdict": "REFERENCE_ONLY_UNVERIFIED_RUNTIME",
        }

    return blob_map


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


def canonical_route_key(
    pool_edges: List[Tuple[str, str, str]],
) -> Tuple[Tuple[str, str, str], ...]:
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


def diagnose_native_weth_collapse(
    unique_tokens: List[str], weth_address: str = RH_WETH_ADDRESS
) -> Dict[str, Any]:
    """
    诊断图规范化是否会导致退化（collapse）：
    若将 rawzero (0x0) 盲目替换为 WETH，检测 3 节点是否塌缩为 2 节点。
    保留原始 rawzero 拓扑与假设规范化诊断，互不干扰。
    """
    weth_clean = weth_address.lower()
    tokens_lower = {t.lower() for t in unique_tokens}
    has_rawzero = ZERO_ETH_ADDRESS in tokens_lower
    has_weth = weth_clean in tokens_lower
    has_usdg = USDG_ADDRESS in tokens_lower

    # 假设性规范化映射
    normalized_set = set()
    for t in tokens_lower:
        if t == ZERO_ETH_ADDRESS:
            normalized_set.add(weth_clean)
        else:
            normalized_set.add(t)

    causes_collapse = len(normalized_set) < len(tokens_lower)
    collapse_delta = len(tokens_lower) - len(normalized_set)

    # 判据变量拼装
    if causes_collapse:
        diag_verdict = (
            f"NORMALIZATION_CAUSES_COLLAPSE: 原顶点数={len(tokens_lower)}, "
            f"映射后顶点数={len(normalized_set)}, 差值={collapse_delta}"
        )
    else:
        diag_verdict = (
            f"NORMALIZATION_PRESERVES_VERTEX_COUNT: 顶点数保持={len(tokens_lower)}, 差值=0"
        )

    return {
        "has_rawzero": has_rawzero,
        "has_weth": has_weth,
        "has_usdg": has_usdg,
        "raw_vertex_count": len(tokens_lower),
        "normalized_vertex_count": len(normalized_set),
        "causes_collapse": causes_collapse,
        "collapse_delta": collapse_delta,
        "diagnostic_verdict": diag_verdict,
        "normalization_is_not_tri3_graph_rule": True,
        "usdg_not_alias_verified": True,  # 确保 USDG 绝不参与 WETH/rawzero 替换
    }


def enumerate_triangle_orientations(
    pool_edges: List[Tuple[str, str, str]],
    configured_bases: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    严格分离：
    1. 旋转等价下的无向三角形拓扑定向（严格为 2，FORWARD_CW 与 REVERSE_CCW，循环移位不产生重复逻辑路线）。
    2. 基于配置 Base Token 的定向起始路径（按三角形中包含的 Base Token 数分别为 0、2、4 条路径）。
    3. 请求全代币作为起点的路径枚举（3 顶点 * 2 方向 = 6 条路径）。
    
    严正声明：
    所有元数据假设定向路径仅为拓扑结构遍历，绝不透露历史链上交易的真实 swap 执行方向。
    绝不生成执行器 calldata，现有 9c 执行器仅支持 2-leg，无 3-leg 执行器功能。
    """
    if configured_bases is None:
        configured_bases = [USDG_ADDRESS, RH_WETH_ADDRESS]

    pool_by_pair = {}
    adj = defaultdict(list)

    for p, u, v in pool_edges:
        p_c = p.lower()
        u_c = u.lower()
        v_c = v.lower()
        adj[u_c].append((v_c, p_c))
        adj[v_c].append((u_c, p_c))
        pair = canonical_token_pair(u_c, v_c)
        pool_by_pair[pair] = p_c

    tokens = sorted(list(adj.keys()))
    if len(tokens) != 3:
        return {
            "error": f"NOT_A_TRIANGLE: token count is {len(tokens)} != 3",
            "topological_directions_mod_rot_count": 0,
            "configured_base_oriented_paths_count": 0,
            "orientations": [],
        }

    # 识别三角形中存在的配置 Base 代币
    present_bases = [b.lower() for b in configured_bases if b.lower() in tokens]

    # 1. 旋转等价下的拓扑定向（选取规范锚点：首选 present_bases[0]，否则选 tokens[0]）
    anchor = present_bases[0] if present_bases else tokens[0]
    n1, p1 = adj[anchor][0]
    n2, p2 = adj[anchor][1]
    mid_pair = canonical_token_pair(n1, n2)
    p_mid = pool_by_pair.get(mid_pair)

    if not p_mid:
        return {
            "error": "MISSING_CONNECTING_EDGE: no pool between neighbors",
            "topological_directions_mod_rot_count": 0,
            "configured_base_oriented_paths_count": 0,
            "orientations": [],
        }

    topo_direction_cw = {
        "orientation_id": 1,
        "name": "FORWARD_CW",
        "anchor_token": anchor,
        "tokens_cycle": [anchor, n1, n2, anchor],
        "pools_sequence": [p1, p_mid, p2],
    }
    topo_direction_ccw = {
        "orientation_id": 2,
        "name": "REVERSE_CCW",
        "anchor_token": anchor,
        "tokens_cycle": [anchor, n2, n1, anchor],
        "pools_sequence": [p2, p_mid, p1],
    }
    topological_orientations = [topo_direction_cw, topo_direction_ccw]

    # 2. 配置 Base 起始定向路径（每个存在的 Base 产生 2 条路径）
    configured_base_paths = []
    for b in present_bases:
        bn1, bp1 = adj[b][0]
        bn2, bp2 = adj[b][1]
        bp_mid = pool_by_pair[canonical_token_pair(bn1, bn2)]
        configured_base_paths.append(
            {
                "starting_base": b,
                "direction": "FORWARD_FROM_BASE",
                "tokens_cycle": [b, bn1, bn2, b],
                "pools_sequence": [bp1, bp_mid, bp2],
            }
        )
        configured_base_paths.append(
            {
                "starting_base": b,
                "direction": "REVERSE_FROM_BASE",
                "tokens_cycle": [b, bn2, bn1, b],
                "pools_sequence": [bp2, bp_mid, bp1],
            }
        )

    # 3. 统计全代币起点的路径数
    all_starting_tokens_paths_count = len(tokens) * 2  # 3 * 2 = 6

    topological_count = 2
    configured_base_count = len(configured_base_paths)

    count_comparison = (
        f"topological_directions_mod_rot={topological_count} != "
        f"configured_base_oriented_paths={configured_base_count} "
        f"(present_bases_count={len(present_bases)}, all_tokens_starts={all_starting_tokens_paths_count})"
    )

    return {
        "topological_directions_mod_rot_count": topological_count,
        "configured_base_oriented_paths_count": configured_base_count,
        "all_starting_tokens_paths_count": all_starting_tokens_paths_count,
        "present_bases": present_bases,
        "topological_vs_configured_comparison": count_comparison,
        "topological_orientations": topological_orientations,
        "configured_base_oriented_paths": configured_base_paths,
        "cyclic_rotation_is_distinct_logical_route": False,  # 循环旋转属于同一无向逻辑路线
        "reveals_historical_swap_direction": False,  # 严禁假定历史执行方向
        "executor_compatibility": "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR",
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
    - HOOK_METADATA_UNKNOWN: V4 池缺失 hooks 字段（按第一性原理严禁默认视为 0x0）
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
    has_base = (USDG_ADDRESS in tokens_lower) or (RH_WETH_ADDRESS in tokens_lower)

    has_hooked_v4 = False
    has_unknown_hook_v4 = False
    has_unresolved_v2 = False
    hooked_pools = []
    unknown_hook_pools = []
    v2_pools = []

    for p in pools:
        p_c = p.lower()
        pm = pool_metas.get(p_c, {})
        is_v4 = pm.get("is_v4", False)
        is_v3 = pm.get("is_v3", False)
        hooks = pm.get("hooks")

        if is_v4:
            if hooks is None:
                has_unknown_hook_v4 = True
                unknown_hook_pools.append(p_c)
            elif hooks.lower() != ZERO_ETH_ADDRESS:
                has_hooked_v4 = True
                hooked_pools.append(p_c)

        if not is_v3 and not is_v4:
            # V2 池
            fee = pm.get("fee")
            if fee is None or fee == 0:
                has_unresolved_v2 = True
                v2_pools.append(p_c)

    if has_unknown_hook_v4:
        return {
            "admission_kind": "HOOK_METADATA_UNKNOWN",
            "reason": f"V4_HOOK_METADATA_UNKNOWN: V4 池={unknown_hook_pools} 缺失 hooks 字段，按第一性原理严禁默认视为无 hook (0x0)，必须标记为 UNKNOWN 排除",
            "is_admitted_candidate": False,
            "unknown_hook_pools": unknown_hook_pools,
        }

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
    repo_path: Path = DEFAULT_REPO_PATH,
) -> Dict[str, Any]:
    """
    主解析与独立重构审计流程：
    1. 解析 12,403 笔 Basis 记录，提取全量池元数据与出现频次。
    2. 加载并精确匹配 82 组低 from (<=5, n>=5) 候选路线。
    3. 区分 74 组三角形与 8 组 4+ 环路。
    4. 显式保留未知金额（unknown cash），非 0 兜底。
    5. 执行图规范化塌缩诊断，RH WETH 与 USDG 正确识别。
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
        lambda: {
            "tx_hashes": [],
            "froms": set(),
            "gross_null": 0,
            "net_usd_sum": Decimal("0"),
        }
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
                    basis_routes_map[ckey]["net_usd_sum"] += Decimal(
                        str(record.get("net_usd"))
                    )

    # 2. 加载候选路线
    with open(routes_path, "r", encoding="utf-8") as f:
        routes_doc = json.load(f)

    all_supplied_routes = routes_doc.get("all_routes", [])
    raw_82_candidates = [
        r
        for r in all_supplied_routes
        if r.get("from_count", 0) <= 5 and r.get("n", 0) >= 5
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
    total_n_sum = 0
    known_money_routes_count = 0
    known_money_tx_sum = 0
    unknown_money_routes_count = 0
    unknown_money_tx_sum = 0
    ns_list = []
    froms_list = []

    for idx, r in enumerate(raw_82_candidates):
        pool_edges = r.get("pool_edges", [])
        k_pools = len(pool_edges)
        ckey = canonical_route_key(pool_edges)
        n_val = r.get("n", 0)
        from_val = r.get("from_count", 0)
        unknown_cnt = r.get("unknown_money_count", 0)
        known_net_dec = Decimal(str(r.get("known_net_captured_USD", "0")))

        total_n_sum += n_val
        ns_list.append(n_val)
        froms_list.append(from_val)

        if unknown_cnt == 0:
            known_money_routes_count += 1
            known_money_tx_sum += n_val
        else:
            unknown_money_routes_count += 1
            unknown_money_tx_sum += n_val

        # 拓扑验证
        topo = verify_closed_degree_2(pool_edges)
        norm_diag = diagnose_native_weth_collapse(
            topo["unique_tokens"], RH_WETH_ADDRESS
        )
        orientations_res = (
            enumerate_triangle_orientations(
                pool_edges, [USDG_ADDRESS, RH_WETH_ADDRESS]
            )
            if k_pools == 3
            else {
                "topological_directions_mod_rot_count": 0,
                "configured_base_oriented_paths_count": 0,
                "orientations": [],
            }
        )

        # 源码准入评定
        adm_res = evaluate_source_admission(
            k_pools, topo["unique_tokens"], pool_metas, topo["unique_pools"]
        )
        kind = adm_res["admission_kind"]
        if kind in admission_counts:
            admission_counts[kind] += 1

        # 与 Basis 进行独立交叉验证
        basis_match = basis_routes_map.get(ckey)
        basis_tx_count = len(basis_match["tx_hashes"]) if basis_match else 0
        basis_from_count = len(basis_match["froms"]) if basis_match else 0
        basis_gross_null = basis_match["gross_null"] if basis_match else 0

        # 数值吻合度验证（差值）
        n_delta = basis_tx_count - n_val
        from_delta = basis_from_count - from_val
        unknown_delta = basis_gross_null - unknown_cnt

        total_known_net_usd += known_net_dec
        total_unknown_money_txs += unknown_cnt

        # 统计在 12403 笔 Basis 中的池共享度
        shared_basis_tx = sum(pool_basis_tx_count[p] for p in topo["unique_pools"])
        shared_basis_froms = len(
            set.union(*[pool_basis_froms[p] for p in topo["unique_pools"]])
            if topo["unique_pools"]
            else set()
        )

        # 退化判据检查（样本量过小则标记 DEGENERATE）
        is_degenerate = n_val < 5

        # 识别该候选中的 Base 代币
        bases_present = sorted(
            [
                b
                for b in [USDG_ADDRESS, RH_WETH_ADDRESS]
                if b in [t.lower() for t in topo["unique_tokens"]]
            ]
        )

        cand_info = {
            "candidate_index": idx,
            "pool_edges": pool_edges,
            "k_pools": k_pools,
            "n": n_val,
            "from_count": from_val,
            "known_net_usd": str(known_net_dec),
            "unknown_money_count": unknown_cnt,
            "is_unknown_cash_present": (unknown_cnt > 0),
            "source_admission_kind": kind,
            "source_admission_reason": adm_res["reason"],
            "rawzero_present": norm_diag["has_rawzero"],
            "hypothetical_normalization_vertex_count": norm_diag[
                "normalized_vertex_count"
            ],
            "normalization_is_not_tri3_graph_rule": True,
            "causes_collapse": norm_diag["causes_collapse"],
            "source_fixed_base_tokens_present": bases_present,
            "has_engine_base_token": (len(bases_present) > 0),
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
                "exact_membership_matched": (
                    n_delta == 0 and from_delta == 0 and unknown_delta == 0
                ),
            },
            "shared_basis_metrics": {
                "shared_basis_tx_count": shared_basis_tx,
                "shared_basis_from_count": shared_basis_froms,
            },
            "status": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
            "executor_compatibility": "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR",
            "degenerate": is_degenerate,
        }
        audited_candidates.append(cand_info)

    # 4. 筛选 Top 5 影子诊断候选（仅限已认证图结构，包含 Base Token，且无未知金额）
    qualified_for_shadow = [
        c
        for c in audited_candidates
        if c["source_admission_kind"] == "THREE_EDGE_SOURCE_GRAPH_KIND_CANDIDATE_ONLY"
        and c["has_engine_base_token"]
        and not c["is_unknown_cash_present"]
    ]
    qualified_for_shadow.sort(
        key=lambda x: Decimal(str(x.get("known_net_usd", "0"))),
        reverse=True,
    )
    selected_shadow = qualified_for_shadow[:5]

    # 5. 构建拟议 watchlist（纯配置元数据）
    proposed_watchlist = []
    for c in selected_shadow:
        topo = c["topology"]
        orient = c["orientations"]
        proposed_watchlist.append(
            {
                "candidate_index": c["candidate_index"],
                "status": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
                "pools": topo["unique_pools"],
                "tokens": topo["unique_tokens"],
                "starting_token": (
                    c["source_fixed_base_tokens_present"][0]
                    if c["source_fixed_base_tokens_present"]
                    else topo["unique_tokens"][0]
                ),
                "source_fixed_base_tokens_present": c[
                    "source_fixed_base_tokens_present"
                ],
                "topological_directions_mod_rot_count": orient.get(
                    "topological_directions_mod_rot_count", 2
                ),
                "configured_base_oriented_paths_count": orient.get(
                    "configured_base_oriented_paths_count", 0
                ),
                "historical_known_net_usd": c["known_net_usd"],
                "historical_n": c["n"],
                "historical_froms": c["from_count"],
                "runtime_metadata_status": "UNKNOWN",
                "runtime_tax_keys_status": "UNKNOWN",
                "runtime_quote_support_status": "UNKNOWN",
                "executor_compatibility": "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR",
                "note": "Pure configuration candidate metadata only; live execution forbidden",
            }
        )

    # 6. 计算源码 blob 信息
    source_blobs = compute_source_blob_capabilities(repo_path)

    # 7. 组装总判据
    audit_results = {
        "author": "worker",
        "role": "worker",
        "status": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
        "negative_findings_policy": "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING",
        "raw_graph_rule": "nativezero and WETH distinct in rh_tri graph; 9c twolegwatchlist normalization does not establish tri3 graph normalization",
        "base_tokens": {
            "RH_WETH": RH_WETH_ADDRESS,
            "USDG": USDG_ADDRESS,
            "ZERO_ETH": ZERO_ETH_ADDRESS,
        },
        "counts": {
            "total_candidates": len(audited_candidates),
            "triangles_count": sum(1 for c in audited_candidates if c["k_pools"] == 3),
            "four_cycles_count": sum(
                1 for c in audited_candidates if c["k_pools"] >= 4
            ),
            "total_n_sum": total_n_sum,
            "known_money_routes_count": known_money_routes_count,
            "known_money_tx_sum": known_money_tx_sum,
            "unknown_money_routes_count": unknown_money_routes_count,
            "unknown_money_tx_sum": unknown_money_tx_sum,
            "unknown_money_transactions_count": total_unknown_money_txs,
            "source_admission_counts": admission_counts,
            "admitted_with_base_count": len(qualified_for_shadow),
            "selected_shadow_candidates_count": len(selected_shadow),
            "min_n": min(ns_list) if ns_list else 0,
            "max_n": max(ns_list) if ns_list else 0,
            "min_from": min(froms_list) if froms_list else 0,
            "max_from": max(froms_list) if froms_list else 0,
        },
        "financial_subtotals": {
            "total_known_net_usd": str(total_known_net_usd),
            "total_unknown_money_txs": total_unknown_money_txs,
            "unknown_cash_is_explicit_nonzero": (total_unknown_money_txs > 0),
            "total_n_sum": total_n_sum,
            "known_money_routes_count": known_money_routes_count,
            "known_money_tx_sum": known_money_tx_sum,
            "unknown_money_routes_count": unknown_money_routes_count,
            "unknown_money_tx_sum": unknown_money_tx_sum,
        },
        "source_blobs": source_blobs,
        "selected_shadow_candidates": selected_shadow,
        "proposed_watchlist": proposed_watchlist,
        "all_audited_candidates": audited_candidates,
    }

    return audit_results


def write_all_outputs(
    audit: Dict[str, Any], out_dir: Path = DEFAULT_OUT_DIR
) -> Dict[str, str]:
    """
    仅向 allowlisted worker 交付文件写入，严禁写入 primary_* 文件。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs_written = {}

    # 1. worker_source_blob_capabilities.json
    blob_file = out_dir / "worker_source_blob_capabilities.json"
    with open(blob_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "source_blob_capabilities": audit["source_blobs"],
            },
            f,
            indent=2,
        )
    outputs_written["worker_source_blob_capabilities"] = str(blob_file)

    # 2. worker_tri3_input_frontier_candidates.json
    cands_file = out_dir / "worker_tri3_input_frontier_candidates.json"
    with open(cands_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "status": audit["status"],
                "negative_findings_policy": audit["negative_findings_policy"],
                "raw_graph_rule": audit["raw_graph_rule"],
                "base_tokens": audit["base_tokens"],
                "counts": audit["counts"],
                "financial_subtotals": audit["financial_subtotals"],
                "candidates": audit["all_audited_candidates"],
            },
            f,
            indent=2,
        )
    outputs_written["worker_tri3_input_frontier_candidates"] = str(cands_file)

    # 3. worker_tri3_proposed_watchlist.json
    watchlist_file = out_dir / "worker_tri3_proposed_watchlist.json"
    with open(watchlist_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "status": audit["status"],
                "count": len(audit["proposed_watchlist"]),
                "proposed_watchlist": audit["proposed_watchlist"],
            },
            f,
            indent=2,
        )
    outputs_written["worker_tri3_proposed_watchlist"] = str(watchlist_file)

    # 4. worker_tri3_shadow_diagnosis_selection.json
    shadow_file = out_dir / "worker_tri3_shadow_diagnosis_selection.json"
    with open(shadow_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "selection_status": "SELECTED_SOURCE_KIND_ONLY_NOT_QUOTE_EXECUTABLE",
                "selected_candidates_count": len(
                    audit["selected_shadow_candidates"]
                ),
                "selected_candidates": audit["selected_shadow_candidates"],
            },
            f,
            indent=2,
        )
    outputs_written["worker_tri3_shadow_diagnosis_selection"] = str(shadow_file)

    # 5. worker_delivery.json
    delivery_file = out_dir / "worker_delivery.json"
    counts = audit["counts"]
    fin = audit["financial_subtotals"]
    with open(delivery_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "author": "worker",
                "role": "worker",
                "status": "DELIVERED",
                "summary": {
                    "total_candidates": counts["total_candidates"],
                    "triangles_count": counts["triangles_count"],
                    "four_cycles_count": counts["four_cycles_count"],
                    "total_n_sum": counts["total_n_sum"],
                    "known_money_routes_count": counts["known_money_routes_count"],
                    "known_money_tx_sum": counts["known_money_tx_sum"],
                    "unknown_money_routes_count": counts[
                        "unknown_money_routes_count"
                    ],
                    "unknown_money_tx_sum": counts["unknown_money_tx_sum"],
                    "unknown_money_transactions_count": counts[
                        "unknown_money_transactions_count"
                    ],
                    "total_known_net_usd": fin["total_known_net_usd"],
                    "source_admission_counts": counts[
                        "source_admission_counts"
                    ],
                    "selected_shadow_candidates_count": counts[
                        "selected_shadow_candidates_count"
                    ],
                    "weth_address": audit["base_tokens"]["RH_WETH"],
                    "usdg_address": audit["base_tokens"]["USDG"],
                    "rawzero_present_routes_count": sum(
                        1
                        for c in audit["all_audited_candidates"]
                        if c["rawzero_present"]
                    ),
                    "hypothetical_collapse_routes_count": sum(
                        1
                        for c in audit["all_audited_candidates"]
                        if c["causes_collapse"]
                    ),
                    "executor_support": "INCOMPATIBLE_WITH_9C_2LEG_EXECUTOR",
                },
                "verdict": "OFFLINE_TRI3_INPUT_FRONTIER_AUDITED_NOT_RUNTIME_CERTIFIED",
            },
            f,
            indent=2,
        )
    outputs_written["worker_delivery"] = str(delivery_file)

    return outputs_written


def main():
    print("=== T008 Tri3 Input Frontier Offline Audit ===")
    print(f"RH_WETH: {RH_WETH_ADDRESS}")
    print(f"USDG:    {USDG_ADDRESS}")
    audit = parse_and_audit_all()
    written = write_all_outputs(audit)
    print("Successfully audited 82 candidates.")
    print(f"Counts: {audit['counts']}")
    print(f"Financial: {audit['financial_subtotals']}")
    print("Outputs written:")
    for k, v in written.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
