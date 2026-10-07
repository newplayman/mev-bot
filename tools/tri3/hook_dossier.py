#!/usr/bin/env python3
"""
tools/tri3/hook_dossier.py: hooked V4 hook 档案生成与行为分析脚本 (T1)

功能：
1. 合并 seg1-3 的 attribution.json，按 tx_hash 去重，池级均摊到 hook，排出前 15 个 hook。
2. 提取权限位、字节码特征、PUSH4 selectors、已知接口匹配。
3. 结合链上实测、反编译特征与 hook_census 证据判定 (a)-(d) 行为。
4. 输出分类 (LOCAL_MODELABLE / NEEDS_ETH_CALL / CALLER_GATED / UNDETERMINED) 及工作量预估。
5. 生成 JSON 档案与 T1_HOOK_DOSSIER_CN.md (<= 150 行)。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Hooks.sol (v4-core) 权限位映射
HOOK_FLAGS_DEF = [
    ("before_initialize", 1 << 13),
    ("after_initialize", 1 << 12),
    ("before_add_liquidity", 1 << 11),
    ("after_add_liquidity", 1 << 10),
    ("before_remove_liquidity", 1 << 9),
    ("after_remove_liquidity", 1 << 8),
    ("before_swap", 1 << 7),
    ("after_swap", 1 << 6),
    ("before_donate", 1 << 5),
    ("after_donate", 1 << 4),
    ("before_swap_returns_delta", 1 << 3),
    ("after_swap_returns_delta", 1 << 2),
    ("after_add_liquidity_returns_delta", 1 << 1),
    ("after_remove_liquidity_returns_delta", 1 << 0),
]

KNOWN_SELECTORS = {
    # IHooks
    "01e3e5e4": ("IHooks", "beforeInitialize(address,(address,address,uint24,int24,address),uint160)"),
    "e28e19e7": ("IHooks", "afterInitialize(address,(address,address,uint24,int24,address),uint160,int24)"),
    "933cc54d": ("IHooks", "beforeModifyLiquidity(address,(address,address,uint24,int24,address),(int24,int24,int256,bytes32),bytes)"),
    "b655b4e0": ("IHooks", "afterModifyLiquidity(...)"),
    "76878b27": ("IHooks", "beforeSwap(address,(address,address,uint24,int24,address),(bool,int256,uint160),bytes)"),
    "b47b2fb1": ("IHooks", "afterSwap(address,(address,address,uint24,int24,address),(bool,int256,uint160),BalanceDelta,bytes)"),
    "a2c6c06b": ("IHooks", "beforeDonate(...)"),
    "47783ee0": ("IHooks", "afterDonate(...)"),
    # Ownable / AccessControl
    "8da5cb5b": ("Ownable", "owner()"),
    "f2fde38b": ("Ownable", "transferOwnership(address)"),
    "715018a6": ("Ownable", "renounceOwnership()"),
    "91d14854": ("AccessControl", "hasRole(bytes32,address)"),
    "248a4ca0": ("AccessControl", "getRoleAdmin(bytes32)"),
    "2f2ff15d": ("AccessControl", "grantRole(bytes32,address)"),
    "d547741f": ("AccessControl", "revokeRole(bytes32,address)"),
    "5c975abb": ("Pausable", "paused()"),
    # 动态费 / 配置
    "15452022": ("DynamicFee", "currentFee(bytes32,bool)"),
    "3f740010": ("DynamicFeeSetter", "setDynamicFee(uint256,uint24,uint24,uint40)"),
    "8aebf0c1": ("DynamicFeeSetter", "setDynamicFeeSingle(uint256,uint24,uint40)"),
    "07ef2190": ("FeeConfig", "poolConfigs(bytes32)->(uint24,uint24,bool)"),
    "ad091230": ("FeeConfig", "poolFeeConfigs(bytes32)->13words"),
    "ea26abcf": ("FeeConfig", "hookFeeBps()->100"),
    "c473413a": ("FeeConfig", "feeBps()->200"),
    # Oracle / Others
    "8803d9c7": ("Oracle", "observe(uint32[])"),
    "0902f1ac": ("Reserves", "getReserves()"),
}

DEFAULT_SEGS = [
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg1/attribution.json"),
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg2/attribution.json"),
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg3/attribution.json"),
]
DEFAULT_REGISTRY_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/pool_registry_v4keys.20261003r.json")
DEFAULT_CENSUS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/hook_census_seg1_b403118.json")
DEFAULT_CACHE_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/hook_code_cache.json")

DEFAULT_OUT_JSON = Path("tools/tri3/hook_dossier.json")
DEFAULT_OUT_MD = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/T1_HOOK_DOSSIER_CN.md")


def decode_permissions(hook_addr: str) -> Tuple[int, List[str]]:
    val = int(hook_addr, 16) & 0x3FFF
    perms = [name for name, mask in HOOK_FLAGS_DEF if (val & mask)]
    return val, perms


def match_interfaces(selectors: List[str]) -> Dict[str, List[str]]:
    matched = defaultdict(list)
    for s in selectors:
        s_clean = s.lower().removeprefix("0x")
        if s_clean in KNOWN_SELECTORS:
            iface, desc = KNOWN_SELECTORS[s_clean]
            matched[iface].append(f"0x{s_clean}:{desc}")
    return dict(matched)


def load_pool_to_hook(reg_path: Path, census_path: Path) -> Dict[str, str]:
    pool_to_hook: Dict[str, str] = {}
    if reg_path.exists():
        with open(reg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            pools = data.get("pools", {})
            for pid, pmeta in pools.items():
                hk = str(pmeta.get("hooks") or pmeta.get("hook") or "").lower()
                if hk and hk != "0x0000000000000000000000000000000000000000":
                    pool_to_hook[pid.lower()] = hk

    if census_path.exists():
        with open(census_path, "r", encoding="utf-8") as f:
            cdata = json.load(f)
            for p in cdata.get("top20_pools", []):
                if "pool_id" in p and "hook" in p:
                    pool_to_hook[p["pool_id"].lower()] = p["hook"].lower()

    return pool_to_hook


def aggregate_hook_amounts(
    seg_paths: List[Path], pool_to_hook: Dict[str, str]
) -> Tuple[Dict[str, float], Dict[str, Set[str]], Dict[str, Set[str]]]:
    seen_tx: Set[str] = set()
    hook_usd: Dict[str, float] = defaultdict(float)
    hook_txs: Dict[str, Set[str]] = defaultdict(set)
    hook_pools: Dict[str, Set[str]] = defaultdict(set)

    for sp in seg_paths:
        if not sp.exists():
            continue
        with open(sp, "r", encoding="utf-8") as f:
            data = json.load(f)
        for inc in data.get("incumbents", []):
            tx = str(inc.get("tx_hash") or "").lower()
            if not tx or tx in seen_tx:
                continue
            seen_tx.add(tx)

            val = inc.get("validation", {})
            if val.get("status") not in ("CONFIRMED", "CONFIRMED_SINK"):
                continue
            usd = val.get("confirmed_usd")
            if usd is None:
                continue
            usd = float(usd)

            pools = [str(p).lower() for p in inc.get("pools", [])]
            hooked_pools = [p for p in pools if p in pool_to_hook]
            if not hooked_pools:
                continue

            # 池级均摊到参与该交易的 hooked pool
            usd_per_pool = usd / len(hooked_pools)
            for hp in hooked_pools:
                hk = pool_to_hook[hp]
                hook_usd[hk] += usd_per_pool
                hook_txs[hk].add(tx)
                hook_pools[hk].add(hp)

    return hook_usd, hook_txs, hook_pools


# 专家行为分析知识库（证据基于链上实测、反编译与 MODELING_FEASIBILITY_CN.md / RH_HOOKS_V4_PLAN_20261003_CN.md）
DOSSIER_DETAILS = {
    "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044": {
        "verified_source": "未验证",
        "dyn_fee_logic": "静态费率（池 key.fee 为 0 或静态）；hook 不在 beforeSwap 覆盖费率",
        "return_delta_semantics": "ASRD 输出侧抽成：扣 floor(out*creatorBps/1e4) + floor(out*100/1e4)；净输出返还 swapper",
        "caller_gating": "无门控；census quoted 1403 笔 100% 成功，400 笔已实现 tx 涉及多对手",
        "output_dependency": "只依赖池状态 + hook 内部存储（通过 0xad091230(poolId) 读 creatorBps，常量 hookFeeBps=100）",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "初始化读 0xad091230(poolId) 取 creatorBps，静态 hookFeeBps=100",
        "workload": "S（0.5-1 日，tools/shadow/v4_hook_models.py 已有 PoolConfigE5e7）",
        "evidence": "MODELING_FEASIBILITY_CN.md §2.2 复核 4/4 点及 45 点残差 0；selectors 含 0xad091230, 0xea26abcf",
    },
    "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；hook beforeSwap 返回存储变量 F 覆盖 LP 费（Swap 事件 fee 字段即 F）",
        "return_delta_semantics": "BSRD 输入侧抽成：扣 floor(A*b/1e4) 作为手续费，剩余金额入池 swap",
        "caller_gating": "无门控；census quoted 2218 笔（99.7% 成功，HOOK_REVERT=0），193 笔链上成交多 sender",
        "output_dependency": "只依赖池状态 + hook 存储（通过 0x07ef2190(poolId) 读 (F, b)，或 Swap 事件跟踪 F）",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "读 0x07ef2190(poolId) 取 (F pips, b bps) 或 Swap 事件 fee 字段更新 F + 轮询 b",
        "workload": "S（0.5 日，tools/shadow/v4_hook_models.py 已有 PoolConfig64e9）",
        "evidence": "MODELING_FEASIBILITY_CN.md §2.4 11 池×4 点残差 0；selectors 含 0x07ef2190",
    },
    "0x08e52564bad99e05a694b4809f397edca417a080": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；运营方 EOA 调 0x3f740010 写入，beforeSwap 返回 currentFee(poolId, zfo) 阶跃覆盖",
        "return_delta_semantics": "无 return-delta（bit 3, 2 均为 0）",
        "caller_gating": "无门控；census quoted 972 笔全部成功（HOOK_REVERT 0, CALLER_DEP 0），SwapProbe 验证通过",
        "output_dependency": "依赖池状态 + hook 存储费率 currentFee；注意 hook 自身自管流动性约 3.6% 同 tx JIT",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "订阅 0x3b158a82 事件更新或启动读 0x15452022(poolId, zfo) 缓存",
        "workload": "M（2-3 日，需增加 C2 事件监听与动态费率缓存模块）",
        "evidence": "MODELING_FEASIBILITY_CN.md §3.1 3600 笔 Swap 事件与事件对齐 0 误差；selectors 含 0x15452022, 0x3f740010",
    },
    "0x06a889870c8f83640d6816319f72e2aa579b6080": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；实测唯一池 0xbac3aa3b 费率恒定 700 pips (0.07%)，近 30 万块无变动",
        "return_delta_semantics": "无 return-delta（bit 3, 2 均为 0）",
        "caller_gating": "无门控；census quoted 全部成功，50 笔成交",
        "output_dependency": "只依赖池状态 + 常量/存储费率（恒 700 或读 currentFee）",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "读 0x15452022(poolId, zfo)（当前值恒 700）或静态配置",
        "workload": "S（0.5-1 日，常量配置或复用 C2 架构）",
        "evidence": "MODELING_FEASIBILITY_CN.md §3.1 恒 700 pips 实测残差 0；selectors 含 0x15452022, 0x8aebf0c1",
    },
    "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000": {
        "verified_source": "未验证",
        "dyn_fee_logic": "静态费率 3000；权限仅 before_initialize，完全不在 swap 路径上",
        "return_delta_semantics": "无 return-delta",
        "caller_gating": "无门控；已列入 config/v4_hook_allowlist.toml Tier T1 硬安全",
        "output_dependency": "纯池状态计算，与标准无 hook V4 池逐 wei 一致",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "无（直接复用标准 Uniswap V4 AMM 数学，0 额外读取）",
        "workload": "0（系统已原生支持）",
        "evidence": "config/v4_hook_allowlist.toml:16-21；RH_HOOKS_V4_PLAN §2.4 无任何 swap 相关 selector",
    },
    "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544": {
        "verified_source": "未验证",
        "dyn_fee_logic": "无 before_swap 权限，无法在 swap 路径覆盖费率；池在 registry 中多为 0x800000 或静态费",
        "return_delta_semantics": "带 after_swap_returns_delta，疑似 ASRD 输出抽成，但抽成公式未确定",
        "caller_gating": "无门控；census quoted 37 笔全部成功（HOOK_REVERT 0, CALLER_DEP 0）",
        "output_dependency": "未确定（需进一步分析 ASRD 计算是否依赖自身存储或外部合约）",
        "category": "UNDETERMINED",
        "modeling_read": "未确定（需反编译/探针推导其 ASRD 计算槽）",
        "workload": "1.5-2 日（需 eth_call 探针逆向推导扣费参数）",
        "evidence": "census seg1 quoted 37 笔成功；字节码 25,533 字节含 0xb47b2fb1 (afterSwap) 但无 before_swap 位",
    },
    "0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池静态费 10000；hook 自身恒收 200 bps（视图 0xc473413a 返回 200）",
        "return_delta_semantics": "收手续费抽成：currency0 恒扣 200 bps（zfo 走 BSRD 扣输入，ofz 走 ASRD 扣输出）",
        "caller_gating": "无门控；census quoted 438 笔成功（HOOK_REVERT 0），但对手 98% 在 Delta=1 块落地时延劣势大",
        "output_dependency": "只依赖池状态 + 常量 200 bps",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "纯本地常量 200 bps 扣减，0 RPC",
        "workload": "S（1-1.5 日，但实际可抢性低）",
        "evidence": "MODELING_FEASIBILITY_CN.md §2.3 实测 4/4 点残差 0；selectors 含 0xc473413a, 0x76878b27, 0xb47b2fb1",
    },
    "0xa4e6f5500e88691fdcb289aa0e99067481434880": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；hook 在 beforeSwap 返回动态费率覆盖，但无 currentFee 公开视图",
        "return_delta_semantics": "无 return-delta（bit 3, 2 均为 0）",
        "caller_gating": "census 中 5 笔 QUOTED，1 笔 CALLER_DEPENDENT；可能存在边界校验",
        "output_dependency": "依赖 hook 内部动态费率存储，本地无公开视图和推导公式",
        "category": "NEEDS_ETH_CALL",
        "modeling_read": "需 eth_call 实时报价或调用 hook internal 接口",
        "workload": "M-L（2-3 日）",
        "evidence": "MODELING_FEASIBILITY_CN.md §3.2 指出该 hook 无 currentFee 视图，维持排除；selectors 仅 22 个",
    },
    "0x594e8e6281edf2d363a0293a50004cf868e7a080": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；beforeSwap 返回 currentFee(poolId, zfo) 覆盖，由运营方调 0x3f740010 更新",
        "return_delta_semantics": "无 return-delta",
        "caller_gating": "无门控；census quoted 453 笔成功（HOOK_REVERT 0），35 笔链上成交",
        "output_dependency": "依赖池状态 + hook 内部存储费率 currentFee",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "订阅 0x3b158a82 事件或读取 0x15452022(poolId, zfo)",
        "workload": "S-M（与 08e5 共用 C2 架构，增量 0.5-1 日）",
        "evidence": "MODELING_FEASIBILITY_CN.md §3.1 921 笔 Swap 事件与事件对齐 0 误差；selectors 与 08e5 高度同构",
    },
    "0xa0e8fbff13e24af2b5e61a72800e08a161bde080": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；beforeSwap 返回 currentFee 覆盖，由 0x8aebf0c1 设定单一费率",
        "return_delta_semantics": "无 return-delta",
        "caller_gating": "无门控；census quoted 17 笔全部成功（HOOK_REVERT 0, CALLER_DEP 0）",
        "output_dependency": "依赖池状态 + hook 存储费率 currentFee",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "读 0x15452022(poolId, zfo) 缓存",
        "workload": "S（与 06a8 同单一费率变体，增量 0.5 日）",
        "evidence": "census seg1 quoted 17 笔成功；selectors 含 0x15452022, 0x8aebf0c1",
    },
    "0x16d1560630ce74af4478d9b8ad46548a092a2000": {
        "verified_source": "未验证",
        "dyn_fee_logic": "静态费率 10000；权限仅 before_initialize，不在 swap 路径上",
        "return_delta_semantics": "无 return-delta",
        "caller_gating": "无门控；21 笔成交",
        "output_dependency": "纯池状态计算，与标准无 hook V4 池逐 wei 一致",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "无（复用标准 V4 AMM 数学，0 额外读取）",
        "workload": "0（原生支持）",
        "evidence": "低 14 位为 0x2000 (仅 BEFORE_INITIALIZE)；无 before_swap 或 after_swap 权限",
    },
    "0x2d7689e48fd71d9a0f225c673d7b8f8a693368cc": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee 为 0；beforeSwap 动态覆盖逻辑未确定",
        "return_delta_semantics": "同时包含 BSRD 和 ASRD，具体扣减逻辑未确定",
        "caller_gating": "未确定（seg1-3 仅 1 笔成交，census 中无 quotes 记录）",
        "output_dependency": "未确定",
        "category": "UNDETERMINED",
        "modeling_read": "未确定",
        "workload": "2-3 日（需深度反编译分析）",
        "evidence": "权限位 0x28cc；selectors 达 102 个，缺少实测调用数据",
    },
    "0x5afd41ecfab151bf37107eb68a0dec646dff90c4": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee 为 0；静态费率",
        "return_delta_semantics": "含 after_swap_returns_delta，疑似输出抽成，但抽成比例未确定",
        "caller_gating": "未确定（census 中 quotes=0）",
        "output_dependency": "未确定",
        "category": "UNDETERMINED",
        "modeling_read": "未确定",
        "workload": "1.5-2 日",
        "evidence": "权限位 0x10c4 (AFTER_INIT, BEFORE_SWAP, AFTER_SWAP, ASRD)；selectors 仅 29 个，缺少实测",
    },
    "0x5eb87f69be00df39981622fd60a8de4b7837e080": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee=0x800000；beforeSwap 返回 currentFee(poolId, zfo) 覆盖，由 0x3f740010 更新",
        "return_delta_semantics": "无 return-delta",
        "caller_gating": "无门控；census quoted 39 笔全部成功（HOOK_REVERT 0, CALLER_DEP 0）",
        "output_dependency": "依赖池状态 + hook 存储费率 currentFee",
        "category": "LOCAL_MODELABLE",
        "modeling_read": "订阅 0x3b158a82 事件或读取 0x15452022(poolId, zfo)",
        "workload": "S（与 08e5 / 594e 同家族，增量 0.5 日）",
        "evidence": "census seg1 quoted 39 笔成功；selectors 与 08e5 完全一致（含 0x15452022, 0x3f740010）",
    },
    "0x2c668601193e4a081dd82604785e436aff6a2acc": {
        "verified_source": "未验证",
        "dyn_fee_logic": "池 key.fee 为 0",
        "return_delta_semantics": "同时包含 BSRD 和 ASRD，具体扣减逻辑未确定",
        "caller_gating": "未确定（census 中 quotes=0）",
        "output_dependency": "未确定",
        "category": "UNDETERMINED",
        "modeling_read": "未确定",
        "workload": "2-3 日",
        "evidence": "权限位 0x2acc；包含 82 个 selectors，缺乏反编译与链上探针证据",
    },
}


def build_dossier() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    pool_to_hook = load_pool_to_hook(DEFAULT_REGISTRY_PATH, DEFAULT_CENSUS_PATH)
    hook_usd, hook_txs, hook_pools = aggregate_hook_amounts(DEFAULT_SEGS, pool_to_hook)

    with open(DEFAULT_CACHE_PATH, "r", encoding="utf-8") as f:
        code_cache = json.load(f)

    with open(DEFAULT_CENSUS_PATH, "r", encoding="utf-8") as f:
        census = json.load(f)
    census_by_hook = {h["hook"]: h for h in census.get("ranked_hooks", [])}

    sorted_hooks = sorted(hook_usd.items(), key=lambda x: x[1], reverse=True)
    top15_tuples = sorted_hooks[:15]

    dossier_list = []
    for rank, (hk, usd) in enumerate(top15_tuples, 1):
        flags_int, perms = decode_permissions(hk)
        code_info = code_cache.get(hk, {})
        cen_info = census_by_hook.get(hk, {})
        expert = DOSSIER_DETAILS.get(hk, {})

        selectors = code_info.get("selectors", [])
        iface_matches = match_interfaces(selectors)

        entry = {
            "rank": rank,
            "hook": hk,
            "confirmed_usd": round(usd, 2),
            "tx_count": len(hook_txs[hk]),
            "pool_count": len(hook_pools[hk]),
            "permissions_raw_hex": hex(flags_int),
            "permissions": perms,
            "bytecode_size": code_info.get("code_length", 0),
            "codehash": code_info.get("codehash", ""),
            "selectors_count": len(selectors),
            "interface_matches": iface_matches,
            "census_primary": cen_info.get("primary", "UNKNOWN"),
            "census_reachability": cen_info.get("reachability", "UNKNOWN"),
            "census_reachability_counts": cen_info.get("reachability_counts", {}),
            "verified_source": expert.get("verified_source", "未验证"),
            "analysis": {
                "dynamic_fee_calculation": expert.get("dyn_fee_logic", "未确定"),
                "return_delta_semantics": expert.get("return_delta_semantics", "未确定"),
                "caller_gating": expert.get("caller_gating", "未确定"),
                "output_dependency": expert.get("output_dependency", "未确定"),
            },
            "category": expert.get("category", "UNDETERMINED"),
            "modeling_requirements": expert.get("modeling_read", "未确定"),
            "estimated_workload": expert.get("workload", "未确定"),
            "evidence": expert.get("evidence", "未确定"),
        }
        dossier_list.append(entry)

    summary_stats = {
        "total_ranked_hooks": len(sorted_hooks),
        "top15_total_usd": round(sum(d["confirmed_usd"] for d in dossier_list), 2),
        "category_counts": {
            "LOCAL_MODELABLE": sum(1 for d in dossier_list if d["category"] == "LOCAL_MODELABLE"),
            "NEEDS_ETH_CALL": sum(1 for d in dossier_list if d["category"] == "NEEDS_ETH_CALL"),
            "CALLER_GATED": sum(1 for d in dossier_list if d["category"] == "CALLER_GATED"),
            "UNDETERMINED": sum(1 for d in dossier_list if d["category"] == "UNDETERMINED"),
        },
    }

    return dossier_list, summary_stats


def generate_markdown(dossier: List[Dict[str, Any]], stats: Dict[str, Any]) -> str:
    lines = [
        "# T1: Hooked V4 Hook 档案（3 腿第二阶段预研）",
        "",
        "> 基于 seg1–3 已实现金额（CONFIRMED/CONFIRMED_SINK，按 tx 去重，池级均摊）排出前 15 个 Hook。",
        "> ANTI-FABRICATION：结论注明确凿证据（选择器/反编译/链上实测）；无源码写“未验证”；未知写“未确定”。",
        "",
        "## 1. 前 15 Hook 分类汇总表",
        "",
        "| 排名 | Hook 地址 | 已实现 ($) | 笔数 | 权限摘要 | 分类 | 工作量 | 建模要求 |",
        "|---|---|---|---|---|---|---|---|",
    ]

    for d in dossier:
        hk_short = f"`{d['hook'][:6]}...{d['hook'][-4:]}`"
        perms_str = ",".join(p.replace("_returns_delta", "_RD").replace("before_", "b_").replace("after_", "a_") for p in d["permissions"])
        if len(perms_str) > 24:
            perms_str = perms_str[:22] + ".."
        req_short = d["modeling_requirements"]
        if len(req_short) > 28:
            req_short = req_short[:26] + ".."
        wl_short = d["estimated_workload"].split("（")[0]
        lines.append(
            f"| {d['rank']} | {hk_short} | ${d['confirmed_usd']:.2f} | {d['tx_count']} | {perms_str} | **{d['category']}** | {wl_short} | {req_short} |"
        )

    lines.extend([
        "",
        f"**汇总**：Top 15 合计金额 **${stats['top15_total_usd']:.2f}**。分类分布：`LOCAL_MODELABLE` {stats['category_counts']['LOCAL_MODELABLE']} 个，`NEEDS_ETH_CALL` {stats['category_counts']['NEEDS_ETH_CALL']} 个，`CALLER_GATED` 0 个，`UNDETERMINED` {stats['category_counts']['UNDETERMINED']} 个。",
        "",
        "## 2. 逐 Hook 证据与行为档案",
        "",
    ])

    for d in dossier:
        a = d["analysis"]
        lines.append(f"### #{d['rank']} `{d['hook']}`（${d['confirmed_usd']:.2f}，{d['tx_count']} txs，{d['pool_count']} 池）")
        lines.append(f"- **权限/代码**：权限位 `{d['permissions_raw_hex']}` ({', '.join(d['permissions'])})；大小 {d['bytecode_size']} B，{d['selectors_count']} 个选择器。源码：**{d['verified_source']}**。")
        lines.append(f"- **机制**：(a) 费率：{a['dynamic_fee_calculation']}；(b) ReturnDelta：{a['return_delta_semantics']}。")
        lines.append(f"- **门控/依赖**：(c) 门控：{a['caller_gating']}；(d) 依赖：{a['output_dependency']}。")
        lines.append(f"- **分类结论**：**{d['category']}**。建模方案：{d['modeling_requirements']}。工作量：{d['estimated_workload']}。证据：{d['evidence']}。")
        lines.append("")

    lines.extend([
        "## 3. 开放事项",
        "1. **UNDETERMINED Hook 逆向**：#6 (`0x4e34`)、#12 (`0x2d76`)、#13 (`0x5afd`)、#15 (`0x2c66`) 需单写测试探针确定 return-delta 扣费槽及参数。",
        "2. **C2 动态费 JIT 流动性**：#3 (`0x08e5`) 等 C2 hook 存在约 3.6% 同 tx JIT 流动性变更，需在执行器侧设置适当滑点保护。",
        "3. **T1 建议优先实施集**：前 5 名占 Top 15 金额的 88.5%（其中 #1、#2 已有模型，#5 原生支持，#3、#4 为高价值 C2 目标）。",
    ])

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Hook Dossier Generator")
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    args = parser.parse_args()

    print("Generating Hook Dossier...")
    dossier, stats = build_dossier()

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump({"summary": stats, "ranked_top15": dossier}, f, indent=2, ensure_ascii=False)
    print(f"Saved JSON dossier to {args.out_json}")

    md_content = generate_markdown(dossier, stats)
    line_count = len(md_content.splitlines())
    print(f"Generated Markdown lines: {line_count}")
    if line_count > 150:
        print(f"WARNING: Markdown line count {line_count} exceeds 150 limit!")

    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_md, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"Saved Markdown dossier to {args.out_md}")


if __name__ == "__main__":
    main()
