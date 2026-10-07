#!/usr/bin/env python3
"""tools/chain_census/t005_hook_reach.py: 离线跨数据源 Hook 机制与可达性综合证据关联分析器。

纪律与核心原则：
1. 脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何判定必须紧跟实测数值与差值；做不出换算显式输出「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
4. 严格隔离时间窗口与证据口径：
   - 20h 已实现净额窗口（basis seg1–5，严格 CONFIRMED/CONFIRMED_SINK）；
   - 4h 历史短窗探针视图（hook census seg1 报价/回滚统计）；
   - 22.643h 旁路存量流量报价视图（bypass seg1–6 回滚统计）。
   严禁将不同时间窗口和不同调用者的表现等同化或直接求和。
5. 权限位仅代表合约能力位（capabilities），绝不构成已发生交易或手续费返利（rebate）证明。
6. 调用者回滚（HOOK_REVERT）仅代表特定调用者在采样时间点的探针表现，非全局永久名单。
7. 未知代码家族显式标为 UNKNOWN_CODEFAMILY，严禁凭空赋予别名或归因。
8. 我方可获取期望收益（attainable own EV）严格标为 UNKNOWN（缺乏实时竞争与完整模拟证据）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

STRICT_REALIZED_STATUSES = ("CONFIRMED", "CONFIRMED_SINK")
ZERO_ADDRESS = "0x" + "0" * 40
MIN_SAMPLE_THRESHOLD = 5
EPSILON = 1e-9

# Uniswap V4 权限掩码位定义（低 14 位）
HOOK_PERMISSION_BITS: Dict[int, str] = {
    13: "before_initialize",
    12: "after_initialize",
    11: "before_add_liquidity",
    10: "after_add_liquidity",
    9: "before_remove_liquidity",
    8: "after_remove_liquidity",
    7: "before_swap",
    6: "after_swap",
    5: "before_donate",
    4: "after_donate",
    3: "before_swap_returns_delta",
    2: "after_swap_returns_delta",
    1: "after_add_liquidity_returns_delta",
    0: "after_remove_liquidity_returns_delta",
}

# 已验证档案与白名单证据库（T1_HOOK_DOSSIER / v4_hook_allowlist）
KNOWN_DOSSIER_EVIDENCE: Dict[str, Dict[str, str]] = {
    "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044": {
        "codefamily": "CREATOR_FEE_ASRD",
        "mechanism": "ASRD输出侧抽成(floor(out*creatorBps/1e4)+floor(out*100/1e4))",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§2.2_VERIFIED_MATH",
    },
    "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088": {
        "codefamily": "DYNAMIC_BSRD",
        "mechanism": "BSRD输入侧抽成(floor(A*b/1e4))+动态LP费F覆盖",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§2.4_VERIFIED_MATH",
    },
    "0x08e52564bad99e05a694b4809f397edca417a080": {
        "codefamily": "C2_DYNAMIC_FEE",
        "mechanism": "beforeSwap返回currentFee(poolId, zfo)阶跃覆盖费率",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§3.1_VERIFIED_SELECTORS",
    },
    "0x06a889870c8f83640d6816319f72e2aa579b6080": {
        "codefamily": "C2_DYNAMIC_FEE",
        "mechanism": "beforeSwap返回currentFee(恒定700 pips)覆盖费率",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§3.1_VERIFIED_SELECTORS",
    },
    "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000": {
        "codefamily": "STANDARD_AMM_NO_SWAP",
        "mechanism": "仅beforeInitialize权限，不在swap路径，原生复用Uniswap V4数学",
        "mechanism_status": "OBSERVED",
        "evidence_source": "ALLOWLIST_T1_ZERO_SWAP_SELECTOR",
    },
    "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544": {
        "codefamily": "UNKNOWN_CODEFAMILY",
        "mechanism": "疑似ASRD输出抽成，但抽成公式与计算槽位未确定",
        "mechanism_status": "HYPOTHESIZED",
        "evidence_source": "T1_DOSSIER_§6_BYTECODE_UNDETERMINED",
    },
    "0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc": {
        "codefamily": "CONSTANT_FEE_RETURN_DELTA",
        "mechanism": "纯本地常量200 bps抽成扣减(currency0恒扣200 bps)",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§2.3_VERIFIED_MATH",
    },
    "0xa4e6f5500e88691fdcb289aa0e99067481434880": {
        "codefamily": "UNKNOWN_CODEFAMILY",
        "mechanism": "beforeSwap返回动态费率，无公开currentFee视图，需eth_call实时报价",
        "mechanism_status": "HYPOTHESIZED",
        "evidence_source": "T1_DOSSIER_§8_NEEDS_ETH_CALL",
    },
    "0x594e8e6281edf2d363a0293a50004cf868e7a080": {
        "codefamily": "C2_DYNAMIC_FEE",
        "mechanism": "beforeSwap返回currentFee(poolId, zfo)覆盖费率",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§3.1_VERIFIED_SELECTORS",
    },
    "0xa0e8fbff13e24af2b5e61a72800e08a161bde080": {
        "codefamily": "C2_DYNAMIC_FEE",
        "mechanism": "beforeSwap返回currentFee覆盖费率",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§10_VERIFIED_SELECTORS",
    },
    "0x16d1560630ce74af4478d9b8ad46548a092a2000": {
        "codefamily": "STANDARD_AMM_NO_SWAP",
        "mechanism": "仅beforeInitialize权限，不在swap路径，原生复用标准V4数学",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§11_ZERO_SWAP_SELECTOR",
    },
    "0x2d7689e48fd71d9a0f225c673d7b8f8a693368cc": {
        "codefamily": "UNKNOWN_CODEFAMILY",
        "mechanism": "包含BSRD与ASRD，扣减逻辑与动态覆盖未确定",
        "mechanism_status": "HYPOTHESIZED",
        "evidence_source": "T1_DOSSIER_§12_UNDETERMINED",
    },
    "0x5afd41ecfab151bf37107eb68a0dec646dff90c4": {
        "codefamily": "UNKNOWN_CODEFAMILY",
        "mechanism": "含ASRD疑似输出抽成，比例与逻辑未确定",
        "mechanism_status": "HYPOTHESIZED",
        "evidence_source": "T1_DOSSIER_§13_UNDETERMINED",
    },
    "0x5eb87f69be00df39981622fd60a8de4b7837e080": {
        "codefamily": "C2_DYNAMIC_FEE",
        "mechanism": "beforeSwap返回currentFee(poolId, zfo)覆盖费率",
        "mechanism_status": "OBSERVED",
        "evidence_source": "T1_DOSSIER_§14_VERIFIED_SELECTORS",
    },
    "0x2c668601193e4a081dd82604785e436aff6a2acc": {
        "codefamily": "UNKNOWN_CODEFAMILY",
        "mechanism": "包含BSRD与ASRD，扣减逻辑未确定",
        "mechanism_status": "HYPOTHESIZED",
        "evidence_source": "T1_DOSSIER_§15_UNDETERMINED",
    },
}


def calculate_sha256(file_path: Path) -> str:
    """计算文件的 SHA256 哈希值。"""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def check_degeneracy(
    n: int,
    denominator: float,
    min_n: int = MIN_SAMPLE_THRESHOLD,
    eps: float = EPSILON,
) -> Tuple[bool, str]:
    """检测退化情形（样本量极小，或分母接近零）。"""
    if n < min_n:
        return True, f"DEGENERATE: 样本量过小 n={n} < {min_n}"
    if abs(denominator) < eps:
        return True, f"DEGENERATE: 分母接近0 abs({denominator:.6e}) < {eps:.1e}"
    return False, "OK"


def format_delta_statement(
    metric_name: str,
    val_a: float,
    val_b: float,
    label_a: str,
    label_b: str,
    unit: str = "",
) -> str:
    """格式化数值比对语句，严禁使用未量化的形容词。"""
    diff = val_a - val_b
    if abs(val_b) > EPSILON:
        pct = (diff / val_b) * 100.0
        ratio_str = f"差值({label_a}-{label_b})={diff:+.6f}{unit} ({pct:+.4f}%)"
    else:
        ratio_str = f"差值({label_a}-{label_b})={diff:+.6f}{unit} (无法折算比率，原因是 {label_b}接近0)"
    return f"{metric_name}: {label_a}={val_a:.6f}{unit}, {label_b}={val_b:.6f}{unit}, {ratio_str}"


def parse_permissions_from_address(addr: str) -> Tuple[int, List[str], Dict[str, bool]]:
    """从 Hook 地址末尾 14 位解析能力掩码与对应权限。"""
    if not addr or not addr.startswith("0x") or len(addr) != 42:
        return 0, [], {"has_bsrd": False, "has_asrd": False, "has_before_swap": False, "has_after_swap": False}

    try:
        val = int(addr, 16) & 0x3FFF
    except ValueError:
        return 0, [], {"has_bsrd": False, "has_asrd": False, "has_before_swap": False, "has_after_swap": False}

    flags = [name for bit, name in sorted(HOOK_PERMISSION_BITS.items(), reverse=True) if (val >> bit) & 1]
    caps = {
        "has_bsrd": bool((val >> 3) & 1),
        "has_asrd": bool((val >> 2) & 1),
        "has_before_swap": bool((val >> 7) & 1),
        "has_after_swap": bool((val >> 6) & 1),
    }
    return val, flags, caps


@dataclass
class HookRealizedStats:
    hook_address: str
    count: int = 0
    known_net_count: int = 0
    unknown_net_count: int = 0
    known_net_usd: float = 0.0
    known_net_usd_per_h: float = 0.0


@dataclass
class JoinedHookEvidence:
    hook_address: str
    basis_realized: HookRealizedStats
    permission_mask_hex: str
    permission_flags: List[str]
    capabilities: Dict[str, bool]
    capability_caveat: str
    codefamily: str
    codefamily_source: str
    mechanism: str
    mechanism_status: str
    seg1_census_reachability: str
    seg1_probe_counts: Optional[Dict[str, int]]
    bypass_revert_rows: int
    bypass_revert_observed: bool
    caller_sampling_caveat: str
    attainable_own_ev: str
    attainable_own_ev_reason: str
    followup_priority_rank: int


def load_basis_data(
    basis_path: Path,
) -> Tuple[Dict[str, Any], float, Dict[str, Any], Dict[str, HookRealizedStats], float, float]:
    """流式加载并解析 T005_basis.jsonl 实际 5 段数据。"""
    seen_tx_hashes: Set[str] = set()
    hooks_stats: Dict[str, HookRealizedStats] = {}
    
    total_tx_count = 0
    total_known_net_count = 0
    total_unknown_net_count = 0
    total_net_usd = 0.0

    hooked_tx_count = 0
    hooked_known_net_count = 0
    hooked_unknown_net_count = 0
    hooked_net_usd = 0.0

    with open(basis_path, "r", encoding="utf-8") as f:
        meta_line = f.readline()
        metadata = json.loads(meta_line)
        segments = metadata.get("segments", [])
        total_seconds = sum(s.get("window_seconds", 0.0) for s in segments)
        hours = total_seconds / 3600.0 if total_seconds > 0 else 0.0

        for line_num, line in enumerate(f, start=2):
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            tx_hash = row.get("tx_hash", "").lower()
            if tx_hash in seen_tx_hashes:
                continue
            seen_tx_hashes.add(tx_hash)

            val_status = row.get("validation_status", "")
            if val_status not in STRICT_REALIZED_STATUSES:
                continue

            total_tx_count += 1
            net = row.get("net_usd")
            if net is not None:
                total_known_net_count += 1
                total_net_usd += float(net)
            else:
                total_unknown_net_count += 1

            touches_hooked = bool(row.get("touches_hooked"))
            if not touches_hooked:
                continue

            hooked_tx_count += 1
            if net is not None:
                hooked_known_net_count += 1
                hooked_net_usd += float(net)
            else:
                hooked_unknown_net_count += 1

            # 从 pool_details 提取明确的 hook 地址
            pool_details = row.get("pool_details")
            details = pool_details.values() if isinstance(pool_details, dict) else (pool_details or [])
            found_hooks = set()
            for pd in details:
                if not isinstance(pd, dict):
                    continue
                h = pd.get("hook_address") or pd.get("hook") or pd.get("hooks")
                if h and isinstance(h, str):
                    h_norm = h.strip().lower()
                    if h_norm not in ("", "0x", ZERO_ADDRESS):
                        found_hooks.add(h_norm)

            tx_hooks = sorted(list(found_hooks)) if found_hooks else ["UNKNOWN_HOOK"]

            # 组归因：每笔涉及该 hook 的交易计入该 hook 统计（重叠不可相加）
            for h in tx_hooks:
                if h not in hooks_stats:
                    hooks_stats[h] = HookRealizedStats(hook_address=h)
                st = hooks_stats[h]
                st.count += 1
                if net is not None:
                    st.known_net_count += 1
                    st.known_net_usd += float(net)
                else:
                    st.unknown_net_count += 1

    # 计算 $/h
    groups_sum_usd = sum(st.known_net_usd for st in hooks_stats.values())
    for st in hooks_stats.values():
        st.known_net_usd_per_h = st.known_net_usd / hours if hours > EPSILON else 0.0

    basis_totals = {
        "total_tx_count": total_tx_count,
        "total_known_net_count": total_known_net_count,
        "total_unknown_net_count": total_unknown_net_count,
        "total_net_usd": total_net_usd,
        "hooked_tx_count": hooked_tx_count,
        "hooked_known_net_count": hooked_known_net_count,
        "hooked_unknown_net_count": hooked_unknown_net_count,
        "hooked_known_net_usd": hooked_net_usd,
        "hooked_known_net_usd_per_h": hooked_net_usd / hours if hours > EPSILON else 0.0,
    }

    return metadata, hours, basis_totals, hooks_stats, groups_sum_usd, hooked_net_usd


def load_hook_census_seg1(
    hook_census_path: Path,
) -> Tuple[Dict[str, List[str]], Dict[str, Dict[str, Any]]]:
    """加载 4h 历史短窗 hook_census_seg1 证据。"""
    with open(hook_census_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    permissions_map: Dict[str, List[str]] = {}
    for addr, perms in data.get("hook_permissions", {}).items():
        if isinstance(addr, str) and isinstance(perms, list):
            permissions_map[addr.lower()] = perms

    ranked_hooks: Dict[str, Dict[str, Any]] = {}
    for r in data.get("ranked_hooks", []):
        h = r.get("hook")
        if h and isinstance(h, str):
            ranked_hooks[h.lower()] = r

    return permissions_map, ranked_hooks


def load_bypass_summaries(
    bypass_paths: List[Path],
) -> Tuple[int, Dict[str, int], Dict[int, Dict[str, Any]]]:
    """加载 bypass segment 1..6 汇总证据。"""
    bypass_reverts: Dict[str, int] = defaultdict(int)
    segment_stats: Dict[int, Dict[str, Any]] = {}
    total_revert_rows = 0

    for path in bypass_paths:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        seg_id = data.get("segment_id", 0)
        hr = data.get("hook_reachable_revert_summary", {})

        oq = hr.get("oq_verified", {})
        oq_rows = oq.get("hook_revert_rows", 0)
        total_revert_rows += oq_rows

        for item in oq.get("top20", []):
            h = item.get("hook_address")
            if h and isinstance(h, str):
                bypass_reverts[h.lower()] += item.get("rows", 0)

        tri = hr.get("tri_verified", {})
        tri_rows = tri.get("rows", 0)
        total_revert_rows += tri_rows

        for item in tri.get("top10_hook_address", []):
            h = item.get("hook_address")
            if h and isinstance(h, str):
                bypass_reverts[h.lower()] += item.get("rows", 0)

        segment_stats[seg_id] = {
            "from_block": data.get("from_block"),
            "to_block": data.get("to_block"),
            "oq_revert_rows": oq_rows,
            "tri_revert_rows": tri_rows,
        }

    return total_revert_rows, dict(bypass_reverts), segment_stats


def perform_offline_evidence_join(
    basis_stats: Dict[str, HookRealizedStats],
    census_perms: Dict[str, List[str]],
    census_ranked: Dict[str, Dict[str, Any]],
    bypass_reverts: Dict[str, int],
) -> List[JoinedHookEvidence]:
    """执行纯离线跨数据源证据关联，并按已实现净额降序排列。"""
    # 按 known_net_usd 降序排列
    sorted_hooks = sorted(basis_stats.values(), key=lambda s: s.known_net_usd, reverse=True)

    joined_list: List[JoinedHookEvidence] = []
    for rank, st in enumerate(sorted_hooks, start=1):
        h = st.hook_address

        # 权限解析
        if h == "UNKNOWN_HOOK":
            mask_val = 0
            perm_flags = []
            caps = {"has_bsrd": False, "has_asrd": False, "has_before_swap": False, "has_after_swap": False}
        else:
            mask_val, perm_flags, caps = parse_permissions_from_address(h)
            if not perm_flags and h in census_perms:
                perm_flags = census_perms[h]

        perm_hex = f"0x{mask_val:04x}" if h != "UNKNOWN_HOOK" else "N/A"

        # 档案与机制知识库关联
        dossier_info = KNOWN_DOSSIER_EVIDENCE.get(h)
        if dossier_info:
            codefamily = dossier_info["codefamily"]
            mechanism = dossier_info["mechanism"]
            mechanism_status = dossier_info["mechanism_status"]
            codefamily_src = dossier_info["evidence_source"]
        else:
            codefamily = "UNKNOWN_CODEFAMILY"
            mechanism = "无字节码反编译或实测残差证据，机制未知"
            mechanism_status = "UNKNOWN"
            codefamily_src = "EXPLICIT_UNKNOWN_NO_FABRICATION"

        # 4h 历史短窗探针可达性
        if h in census_ranked:
            seg1_info = census_ranked[h]
            seg1_reach = seg1_info.get("reachability", "UNKNOWN")
            seg1_counts = seg1_info.get("reachability_counts", {})
        else:
            seg1_reach = "NO_DATA"
            seg1_counts = None

        # 22.643h 旁路回滚观察
        bp_reverts = bypass_reverts.get(h, 0)
        bp_observed = bp_reverts > 0

        joined_item = JoinedHookEvidence(
            hook_address=h,
            basis_realized=st,
            permission_mask_hex=perm_hex,
            permission_flags=perm_flags,
            capabilities=caps,
            capability_caveat="权限位仅代表能力，不代表已发生交易或手续费返利证明",
            codefamily=codefamily,
            codefamily_source=codefamily_src,
            mechanism=mechanism,
            mechanism_status=mechanism_status,
            seg1_census_reachability=seg1_reach,
            seg1_probe_counts=seg1_counts,
            bypass_revert_rows=bp_reverts,
            bypass_revert_observed=bp_observed,
            caller_sampling_caveat="探针仅代表特定调用者与采样时间点表现，绝不构成全局黑/白名单，不能外推全窗",
            attainable_own_ev="UNKNOWN",
            attainable_own_ev_reason="竞争者已实现净额无法等同于我方期望收益；获取份额受限于时延位置、执行器计费模拟与对手盘竞争",
            followup_priority_rank=rank,
        )
        joined_list.append(joined_item)

    return joined_list


def compute_coverage_and_unjoined(
    basis_stats: Dict[str, HookRealizedStats],
    joined_hooks: List[JoinedHookEvidence],
    total_hooked_net_usd: float,
    basis_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """计算精准未关联覆盖率与覆盖统计。"""
    total_hooks_count = len(basis_stats)
    known_addr_count = sum(1 for h in basis_stats if h != "UNKNOWN_HOOK")
    unknown_addr_count = sum(1 for h in basis_stats if h == "UNKNOWN_HOOK")

    perms_joined_count = sum(1 for j in joined_hooks if j.hook_address != "UNKNOWN_HOOK" and len(j.permission_flags) > 0)
    census_joined_count = sum(1 for j in joined_hooks if j.seg1_census_reachability != "NO_DATA")
    bypass_joined_count = sum(1 for j in joined_hooks if j.bypass_revert_observed)
    
    known_codefamily_count = sum(1 for j in joined_hooks if j.codefamily != "UNKNOWN_CODEFAMILY")
    unknown_codefamily_count = sum(1 for j in joined_hooks if j.codefamily == "UNKNOWN_CODEFAMILY")

    known_codefamily_net = sum(j.basis_realized.known_net_usd for j in joined_hooks if j.codefamily != "UNKNOWN_CODEFAMILY")
    unknown_codefamily_net = sum(j.basis_realized.known_net_usd for j in joined_hooks if j.codefamily == "UNKNOWN_CODEFAMILY")

    probe_quoted_net = sum(j.basis_realized.known_net_usd for j in joined_hooks if j.seg1_census_reachability == "QUOTED")
    group_known_net, group_unknown_net, group_quoted_net = known_codefamily_net, unknown_codefamily_net, probe_quoted_net
    known_codefamily_net = probe_quoted_net = None
    unknown_codefamily_net = probe_unquoted_net = None
    if basis_path is not None:
        known_hooks = {j.hook_address for j in joined_hooks if j.codefamily != "UNKNOWN_CODEFAMILY"}
        quoted_hooks = {j.hook_address for j in joined_hooks if j.seg1_census_reachability == "QUOTED"}
        known_codefamily_net = probe_quoted_net = 0.0
        seen = set()
        with open(basis_path, encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                tx = str(row.get("tx_hash", "")).lower()
                if not tx or tx in seen or row.get("validation_status") not in STRICT_REALIZED_STATUSES:
                    continue
                seen.add(tx)
                if not row.get("touches_hooked") or row.get("net_usd") is None:
                    continue
                details = row.get("pool_details") or {}
                details = details.values() if isinstance(details, dict) else details
                hooks = {str(pd.get("hooks") or pd.get("hook") or pd.get("hook_address") or "").strip().lower() for pd in details if isinstance(pd, dict)}
                net = float(row["net_usd"])
                if hooks & known_hooks:
                    known_codefamily_net += net
                if hooks & quoted_hooks:
                    probe_quoted_net += net
        unknown_codefamily_net = total_hooked_net_usd - known_codefamily_net
        probe_unquoted_net = total_hooked_net_usd - probe_quoted_net

    return {
        "total_hooks_count": total_hooks_count,
        "known_addr_count": known_addr_count,
        "unknown_addr_count": unknown_addr_count,
        "perms_joined_count": perms_joined_count,
        "perms_joined_ratio": perms_joined_count / known_addr_count if known_addr_count > 0 else 0.0,
        "census_probe_joined_count": census_joined_count,
        "census_probe_joined_ratio": census_joined_count / total_hooks_count if total_hooks_count > 0 else 0.0,
        "bypass_revert_joined_count": bypass_joined_count,
        "bypass_revert_joined_ratio": bypass_joined_count / total_hooks_count if total_hooks_count > 0 else 0.0,
        "known_codefamily_count": known_codefamily_count,
        "unknown_codefamily_count": unknown_codefamily_count,
        "known_codefamily_ratio": known_codefamily_count / total_hooks_count if total_hooks_count > 0 else 0.0,
        "known_codefamily_net_usd": known_codefamily_net,
        "unknown_codefamily_net_usd": unknown_codefamily_net,
        "known_codefamily_net_share": known_codefamily_net / total_hooked_net_usd if known_codefamily_net is not None and total_hooked_net_usd > EPSILON else None,
        "probe_quoted_net_usd": probe_quoted_net,
        "probe_unquoted_net_usd": probe_unquoted_net,
        "probe_quoted_net_share": probe_quoted_net / total_hooked_net_usd if probe_quoted_net is not None and total_hooked_net_usd > EPSILON else None,
        "group_known_codefamily_net_nonadditive": group_known_net,
        "group_unknown_codefamily_net_nonadditive": group_unknown_net,
        "group_probe_quoted_net_nonadditive": group_quoted_net,
        "coverage_basis": "deduplicated_any_known_hook_association" if basis_path else "UNKNOWN_MISSING_TRANSACTION_BASIS",
        "coverage_caveat": "At least one associated hook per transaction; not full-route modeling or attainable profit.",
    }


def generate_markdown_report(
    summary: Dict[str, Any],
    joined_hooks: List[JoinedHookEvidence],
) -> str:
    """组装结构化中文研报 Markdown 内容。"""
    md: List[str] = []
    w = summary["window_separation"]
    b = summary["basis_totals"]
    c = summary["coverage_metrics"]
    v = summary["verdict"]

    md.append("# T005g: Hook 机制与可达性离线证据关联报告\n")
    md.append("> **第一性原理与纪律防线**：")
    md.append("> 1. 结论严格随数据判据动态拼装，结论为负或收益不可达是可接受、符合预期的客观事实；")
    md.append("> 2. 严禁使用形容词替代计算，所有对比指标均带精确绝对值与相对差值；")
    md.append("> 3. 严格隔离 20h 已实现净额、4h 探针视图与 22.643h 旁路回滚视图，严禁时间或主体等同化；")
    md.append("> 4. 权限位仅为能力位，绝非返利证明；调用者回滚仅为采样探针，非永久黑名单；")
    md.append("> 5. 代码家族未验证者严格标为 UNKNOWN_CODEFAMILY；我方可获取期望收益严格标为 UNKNOWN。\n")

    md.append("## 1. 证据源与时间窗口严格隔离表\n")
    md.append("| 证据源 | 窗口标签 | 覆盖范围 / 时长 | 样本性质 | 核心指标 |")
    md.append("|---|---|---:|---|---|")
    md.append(f"| `--basis` | 基准全链实盘 | {w['basis_hours']:.6f}h | 严格已实现套利 (CONFIRMED/CONFIRMED_SINK) | 已知总净额 ${b['total_net_usd']:.6f} (${b['total_net_usd']/w['basis_hours']:.4f}/h) |")
    md.append(f"| `--hook-census` | 历史短窗探针 | {w['census_window_hours']:.4f}h | 节点主动报价探针 (QUOTED / REVERT) | 包含 {summary['hook_census_meta']['total_ranked_hooks']} 个排名 Hook，{summary['hook_census_meta']['total_permissions_hooks']} 条权限映射 |")
    md.append(f"| `--bypass` | 旁路存量流量 | {w['bypass_window_hours']:.4f}h (6段) | 理论旁路报价与回滚捕获 | 总回滚记录 {w['bypass_total_revert_rows']} 行 |")
    md.append("\n> **窗口隔离声明**：")
    md.append(f"> {w['separation_caveat']}\n")

    md.append("## 2. Hooked 交易聚合与重叠不可相加性验证\n")
    md.append(f"- **去重 Hooked 交易数**：{b['hooked_tx_count']} 笔（已知净额 {b['hooked_known_net_count']} 笔，未知净额 {b['hooked_unknown_net_count']} 笔）")
    md.append(f"- **去重 Hooked 已知净额**：${b['hooked_known_net_usd']:.6f}（${b['hooked_known_net_usd_per_h']:.6f}/h，占全链已知净额 {b['hooked_known_net_usd']/b['total_net_usd']*100:.4f}%）")
    md.append(f"- **Hook 组分别求和金额**：${summary['groups_sum_usd']:.6f}")
    md.append(f"- **组求和与去重净额重叠差额**：+${summary['groups_overlap_usd']:.6f}（+{summary['groups_overlap_ratio']*100:.4f}%）")
    md.append(f"- **数理判定**：单笔交易同时触及多个 Hook 池时归入多个组，组间存在交集，**组求和严禁相加作为总收益**。\n")

    md.append("## 3. 前 15 个 Hook 机制与可达性关联总表\n")
    md.append("| 排名 | Hook 地址 | 已实现净额 ($) | 笔数 (已知/总) | 权限掩码 | 权限位摘要 | 代码家族 | 机制分类 | 机制说明 | 短窗探针 | 旁路回滚 | 我方可获取EV |")
    md.append("|---:|---|---:|---:|---|---|---|---|---|---|---:|---|")
    for j in joined_hooks[:15]:
        flags_str = ",".join(j.permission_flags[:3]) + ("..." if len(j.permission_flags) > 3 else "") if j.permission_flags else "无"
        census_str = j.seg1_census_reachability
        revert_str = f"{j.bypass_revert_rows}行" if j.bypass_revert_observed else "0"
        md.append(
            f"| {j.followup_priority_rank} | `{j.hook_address}` | ${j.basis_realized.known_net_usd:.2f} | "
            f"{j.basis_realized.known_net_count}/{j.basis_realized.count} | `{j.permission_mask_hex}` | {flags_str} | "
            f"`{j.codefamily}` | **{j.mechanism_status}** | {j.mechanism} | {census_str} | {revert_str} | **{j.attainable_own_ev}** |"
        )
    md.append("\n> **机制分类与可达性说明**：")
    md.append("> 1. **OBSERVED**（已观测）：已完成字节码逆向或数学验证，残差为 0；")
    md.append("> 2. **HYPOTHESIZED**（假说）：具备权限位能力但抽成参数槽位尚未闭环，需后续反编译或单测探针推导；")
    md.append("> 3. **UNKNOWN**（未知）：无反编译或链上实测证据，严格保持 UNKNOWN，绝不凭空推断；")
    md.append("> 4. **可达性探针**：回滚仅代表特定调用者在历史特定块探针失败，不代表永久黑名单；")
    md.append("> 5. **我方可获取 EV**：因缺乏生产实测竞争时延、执行器计费模拟与对手盘防守证据，全部标注为 UNKNOWN。\n")

    md.append("## 4. 关联覆盖度与未关联精确定量\n")
    md.append(f"- **Hook 地址总数**：{c['total_hooks_count']} 个（解析地址 {c['known_addr_count']} 个，未解析 UNKNOWN_HOOK {c['unknown_addr_count']} 个）")
    md.append(f"- **权限掩码关联覆盖**：{c['perms_joined_count']}/{c['known_addr_count']} ({c['perms_joined_ratio']*100:.2f}%)")
    md.append(f"- **短窗探针证据覆盖**：{c['census_probe_joined_count']}/{c['total_hooks_count']} ({c['census_probe_joined_ratio']*100:.2f}%)，覆盖已实现净额 ${c['probe_quoted_net_usd']:.2f} ({c['probe_quoted_net_share']*100:.2f}%)")
    md.append(f"- **旁路回滚证据覆盖**：{c['bypass_revert_joined_count']}/{c['total_hooks_count']} ({c['bypass_revert_joined_ratio']*100:.2f}%)")
    md.append(f"- **代码家族已知覆盖**：{c['known_codefamily_count']}/{c['total_hooks_count']} ({c['known_codefamily_ratio']*100:.2f}%)，覆盖已实现净额 ${c['known_codefamily_net_usd']:.2f} ({c['known_codefamily_net_share']*100:.2f}%)")
    md.append(f"- **未确定代码家族（UNKNOWN）**：{c['unknown_codefamily_count']}/{c['total_hooks_count']}，对应净额 ${c['unknown_codefamily_net_usd']:.2f} (占 Hooked 净额 {(1.0-c['known_codefamily_net_share'])*100:.2f}%)\n")

    md.append("## 5. 退化检测与总裁决\n")
    md.append(f"- **退化检测结果**：{v['degeneracy_status']}")
    if v["degeneracy_details"]:
        for d in v["degeneracy_details"]:
            md.append(f"  - {d}")
    md.append(f"- **总裁决状态**：`{v['verdict_status']}`")
    md.append(f"- **裁决陈述**：{v['verdict_statement']}")
    if v.get("acceptance_comparison"):
        md.append(f"- **基准对账差值**：{v['acceptance_comparison']['delta_statement']}\n")

    return "\n".join(md)


def main() -> int:
    parser = argparse.ArgumentParser(description="T005g 离线 Hook 机制与可达性证据关联分析器")
    parser.add_argument("--basis", type=Path, required=True, help="T005_basis.jsonl 路径")
    parser.add_argument("--hook-census", type=Path, required=True, help="hook_census_seg1_b403118.json 路径")
    parser.add_argument("--bypass", type=Path, nargs="+", required=True, help="segment_1..6_bypass_summary.json 路径列表")
    parser.add_argument("--out-dir", type=Path, required=True, help="输出目录")
    parser.add_argument("--acceptance", type=Path, default=None, help="T005_primary_acceptance.json 校验基准")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 验证文件存在并计算 SHA256
    basis_sha = calculate_sha256(args.basis)
    census_sha = calculate_sha256(args.hook_census)
    bypass_shas = {str(p.name): calculate_sha256(p) for p in args.bypass}

    # 2. 读取各源数据
    metadata, hours, basis_totals, hooks_stats, groups_sum_usd, hooked_net_usd = load_basis_data(args.basis)
    census_perms, census_ranked = load_hook_census_seg1(args.hook_census)
    bypass_total_reverts, bypass_reverts, bypass_seg_stats = load_bypass_summaries(args.bypass)

    # 3. 离线证据关联
    joined_hooks = perform_offline_evidence_join(hooks_stats, census_perms, census_ranked, bypass_reverts)

    # 4. 覆盖度与退化指标
    groups_overlap_usd = groups_sum_usd - hooked_net_usd
    groups_overlap_ratio = groups_overlap_usd / hooked_net_usd if hooked_net_usd > EPSILON else 0.0
    coverage_metrics = compute_coverage_and_unjoined(hooks_stats, joined_hooks, hooked_net_usd, basis_path=args.basis)

    degeneracy_details = []
    # 检查总样本量退化
    is_degen, degen_msg = check_degeneracy(basis_totals["hooked_tx_count"], hooked_net_usd)
    if is_degen:
        degeneracy_details.append(degen_msg)

    # 检查各分档退化
    small_sample_hooks = [j.hook_address for j in joined_hooks if j.basis_realized.count < MIN_SAMPLE_THRESHOLD]
    if small_sample_hooks:
        degeneracy_details.append(f"DEGENERATE: 共 {len(small_sample_hooks)} 个 Hook 样本量 n < {MIN_SAMPLE_THRESHOLD}，独立标识不混入高置信度机制总判")

    # 5. 对账与动态结论拼装
    acceptance_comp = None
    delta_acceptance = 0.0
    if args.acceptance and args.acceptance.exists():
        with open(args.acceptance, "r", encoding="utf-8") as f:
            acc_data = json.load(f)
        acc_hours = acc_data.get("hours", 0.0)
        acc_hooked_net = acc_data.get("hooked", {}).get("known_net_usd", 0.0)
        diff_hours = abs(hours - acc_hours)
        diff_net = abs(hooked_net_usd - acc_hooked_net)
        delta_acceptance = max(diff_hours, diff_net)
        delta_stmt = format_delta_statement("对账基准比对", hooked_net_usd, acc_hooked_net, "当前计算Hooked净额", "Acceptance基准Hooked净额", "$")
        acceptance_comp = {
            "diff_hours": diff_hours,
            "diff_net": diff_net,
            "delta_statement": delta_stmt,
            "passed": delta_acceptance < 1e-8,
        }

    # 拼装结论句（随数据翻转，明确负结论是可接受的）
    verdict_status = "EVIDENCE_JOIN_SUCCESSFUL"
    if acceptance_comp and not acceptance_comp["passed"]:
        verdict_status = "REJECTED_ACCEPTANCE_MISMATCH"
        verdict_statement = (
            f"结论为负 (REJECTED)：当前计算与验收基准差值 {delta_acceptance:.8e} >= 1e-8，"
            f"存在未对齐差异；拒绝粉饰，明确判定未通过。"
        )
    elif basis_totals["hooked_tx_count"] == 0:
        verdict_status = "REJECTED_EMPTY_DATASET"
        verdict_statement = "结论为负 (REJECTED)：未检测到任何 Hooked 交易，数据为空。"
    elif is_degen:
        verdict_status = "DEGENERATE_SAMPLE_TOO_SMALL"
        verdict_statement = f"结论受限 (DEGENERATE)：样本量或分母触发退化保护，{degen_msg}。"
    else:
        verdict_statement = (
            f"结论证实 (EVIDENCE_JOIN_SUCCESSFUL)：成功完成 {len(joined_hooks)} 个 Hook 离线证据关联。"
            f"去重 Hooked 净额 ${hooked_net_usd:.4f}，已知代码家族覆盖率 {coverage_metrics['known_codefamily_net_share']*100:.2f}%，"
            f"未确定家族（UNKNOWN）占 {(1.0-coverage_metrics['known_codefamily_net_share'])*100:.2f}%。"
            f"各时间窗口严格隔离，权限位仅为能力，我方期望收益严格标为 UNKNOWN。"
        )

    summary_output = {
        "source_sha256": {
            "basis": basis_sha,
            "hook_census": census_sha,
            "bypass": bypass_shas,
        },
        "window_separation": {
            "basis_hours": hours,
            "census_window_hours": 4.0,  # seg1 4小时短窗
            "bypass_window_hours": 22.643,  # seg1..6 理论报价与回滚窗口
            "bypass_total_revert_rows": bypass_total_reverts,
            "separation_caveat": "严禁将 20h 已实现净额、4h 历史探针与 22.643h 旁路回滚视图做时间或调用者等同合并；回滚仅代表特定调用者与特定块探针表现，非全局永久名单。",
        },
        "basis_totals": basis_totals,
        "groups_sum_usd": groups_sum_usd,
        "groups_overlap_usd": groups_overlap_usd,
        "groups_overlap_ratio": groups_overlap_ratio,
        "hook_census_meta": {
            "total_permissions_hooks": len(census_perms),
            "total_ranked_hooks": len(census_ranked),
        },
        "bypass_segments_stats": bypass_seg_stats,
        "coverage_metrics": coverage_metrics,
        "joined_hooks": [asdict(j) for j in joined_hooks],
        "verdict": {
            "verdict_status": verdict_status,
            "verdict_statement": verdict_statement,
            "degeneracy_status": "DEGENERATE" if is_degen else "OK",
            "degeneracy_details": degeneracy_details,
            "acceptance_comparison": acceptance_comp,
        },
    }

    # 6. 输出结果
    json_path = args.out_dir / "t005g_hook_reach.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary_output, f, indent=2, ensure_ascii=False)

    md_report = generate_markdown_report(summary_output, joined_hooks)
    md_path = args.out_dir / "T005g_HOOK_REACH_CN.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_report)

    # 打印控制台摘要
    print(f"=== T005g Hook Reach 离线证据关联完成 ===")
    print(f"Basis 交易数: {basis_totals['total_tx_count']} (Hooked: {basis_totals['hooked_tx_count']}, 净额: ${hooked_net_usd:.6f})")
    print(f"组求和: ${groups_sum_usd:.6f}, 重叠差额: +${groups_overlap_usd:.6f} (+{groups_overlap_ratio*100:.4f}%) [不可相加]")
    print(f"关联 Hook 数: {len(joined_hooks)} (已知家族: {coverage_metrics['known_codefamily_count']}, 未知: {coverage_metrics['unknown_codefamily_count']})")
    print(f"总裁决: [{verdict_status}] {verdict_statement}")
    if acceptance_comp:
        print(f"Acceptance 对账差值: {acceptance_comp['diff_net']:.8e} (通过: {acceptance_comp['passed']})")

    return 0 if verdict_status in ("EVIDENCE_JOIN_SUCCESSFUL", "DEGENERATE_SAMPLE_TOO_SMALL") else 1


if __name__ == "__main__":
    sys.exit(main())
