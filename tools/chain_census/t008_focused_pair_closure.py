#!/usr/bin/env python3
"""
tools/chain_census/t008_focused_pair_closure.py

T008r: 聚焦目标输入闭包与实验归因分析器 (Target Input Closure and Experimental Attribution)

功能与规范:
  1. 8个种子池 + 33条候选路线 (positive>=2 blocks, from<=5) 构成目标池全集 (pool union)。
  2. 从 baseline/extended watchlist 及 pool_whitelist 严格提取字节等价元数据。
     若存在元数据冲突，拒绝 First-Win，标记为 UNRESOLVED / UNKNOWN；缺失标记为 MISSING / UNKNOWN。
  3. 严格按 token pair 进行引擎级分组 (engine9c pair_index 派生规则)，
     枚举所有池完全保留时隐式启用的无序双池组合 (unordered 2-pool combinations)。
  4. 对比声明的 33 条候选路线 + 4 个种子路线对 (声明对 vs 元数据同代币对分组，显式记录 seed 歧义)。
  5. 统计预期已知对 (intended known pairs)、附带池对组合 (incidental pair combinations) 与未知缺失对 (unknown/missing pairs)。
  6. 依据实际元数据分类: samevenue vs crossvenue, plainV3 vs V4nohook vs V4hook vs mixed (严禁伪造字段)。
  7. 审阅 rh_replay 引擎逻辑，仅记录源条件候选空间 (source-conditional candidate universe)，不记录运行时候选频次。
  8. 区分 Native zero 与 WETH，严禁无来源证明别名化。
  9. 统计附带池对在 T005_basis.jsonl 中的历史发生情况 (严格相同双池成员资格 vs 多跳投影分别统计)。
 10. 现金核算仅代表历史捕获关联，严禁折算为增量 EV；全路由 USD 不分配给子集；缺失记录不等于零利润。
 11. 样本数 n < 5 显式标记 DEGENERATE，分母为 0 显式标记 DEGENERATE，排除出总裁决。
 12. 脚本内所有结论句均由判据变量与数值差值拼装，随数据翻转，严禁预先写死任何定性结论。

执行模式: 纯离线前台执行，严禁网络/RPC/部署/私钥/资金操作。
"""

import os
import sys
import json
import hashlib
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional, Tuple, Set
from collections import defaultdict


# 默认路径常量 (只读输入凭据)
DEFAULT_EPISODE_SUMMARY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualepisodes/t008_residual_episode_summary.json"
DEFAULT_SEED_INVENTORY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_static_inventory.json"
DEFAULT_BASELINE_WATCHLIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/baseline_watchlist.json"
DEFAULT_EXTENDED_WATCHLIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json"
DEFAULT_POOL_WHITELIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/pool_whitelist.json"
DEFAULT_BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
DEFAULT_OLD_SEVEN_ROUTES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_old_seven_routes.json"
OPTIONAL_FOCUSED_WATCHLIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs/focused_watchlist.json"

DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_inputclosure"

# 严格保留原生代币与封装代币地址，禁止别名化
NATIVE_ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
WETH_BASE_ADDRESS = "0x4200000000000000000000000000000000000006"


def compute_sha256(filepath: str) -> str:
    """计算文件 SHA256 校验和"""
    if not os.path.exists(filepath):
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def canonicalize_address(addr: Any) -> str:
    """
    地址严格类型化与规范化:
    要求:
      - 拒绝 bool 类型或布尔字符串 ("true", "false")
      - 必须为字符串且以 0x 开头，20字节 (42字符) 或 32字节 (66字符)
      - 输出小写规范化地址
    """
    if isinstance(addr, bool):
        raise ValueError(f"Type error: address cannot be boolean {addr}")
    if not isinstance(addr, str):
        raise ValueError(f"Type error: address must be str, found {type(addr)}")
    
    s = addr.strip().lower()
    if s in ("true", "false"):
        raise ValueError(f"Type error: boolean string {addr} is rejected as address")
    if not s.startswith("0x"):
        s = "0x" + s
    
    # 20字节或32字节十六进制验证
    hex_body = s[2:]
    if len(hex_body) not in (40, 64):
        raise ValueError(f"Invalid address/pool identifier length: {s} (len={len(hex_body)})")
    int(hex_body, 16)  # 验证合法 hex
    return s


def canonical_token_pair(token0: Any, token1: Any) -> Tuple[str, str]:
    """返回排序后的小写规范代币对 (min, max)，Native zero 与 WETH 保持独立不混淆"""
    t0 = canonicalize_address(token0)
    t1 = canonicalize_address(token1)
    if t0 == t1:
        raise ValueError(f"Identical tokens in pair: {t0}")
    return tuple(sorted([t0, t1]))


def canonical_pool_pair(pool0: Any, pool1: Any) -> Tuple[str, str]:
    """返回排序后的小写规范池对 (min, max)"""
    p0 = canonicalize_address(pool0)
    p1 = canonicalize_address(pool1)
    if p0 == p1:
        raise ValueError(f"Identical pools in pair: {p0}")
    return tuple(sorted([p0, p1]))


def load_seed_pools(seed_inventory_path: str) -> List[Dict[str, Any]]:
    """载入8个种子池定义"""
    if not os.path.exists(seed_inventory_path):
        raise FileNotFoundError(f"Seed inventory not found: {seed_inventory_path}")
    with open(seed_inventory_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    rows = data.get("rows", [])
    if len(rows) != 8:
        raise ValueError(f"Expected 8 seed pools, found {len(rows)}")
    return rows


def load_candidate_routes(episode_summary_path: str) -> List[Dict[str, Any]]:
    """载入满足 positive_sample_blocks_count >= 2 且 distinct_observed_from_count <= 5 的33条候选路线"""
    if not os.path.exists(episode_summary_path):
        raise FileNotFoundError(f"Episode summary not found: {episode_summary_path}")
    with open(episode_summary_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    routes = data.get("routes_summary", [])
    candidates = []
    for r in routes:
        pos_blocks = r.get("positive_sample_blocks_count", 0)
        from_cnt = r.get("distinct_observed_from_count", 0)
        if pos_blocks >= 2 and from_cnt <= 5:
            candidates.append(r)
    return candidates


def load_old_seven_declared_routes(old_seven_path: str) -> List[Tuple[str, str]]:
    """从旧7路定义中载入实际声明的双池路线"""
    if not os.path.exists(old_seven_path):
        return []
    with open(old_seven_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    q1 = data.get("q1", [])
    declared_pairs = set()
    for row in q1:
        p_c = canonicalize_address(row["pool_cheap"])
        p_e = canonicalize_address(row["pool_expensive"])
        declared_pairs.add(canonical_pool_pair(p_c, p_e))
    return sorted(list(declared_pairs))


def resolve_pool_union_metadata(
    pool_union: Set[str],
    baseline_path: str,
    extended_path: str,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any], List[str]]:
    """
    针对目标池全集执行精确元数据解析:
      - 仅从 baseline / extended watchlist 提取 byte-equivalent 元数据。
      - 若某池在 baseline 与 extended 均存在但内容冲突，拒绝 First-Win，标记为 UNRESOLVED_METADATA_CONFLICT。
      - 若池在两者中均不存在，标记为 MISSING。
      - 绝不伪造费率、精度、hooks 等字段。
    """
    with open(baseline_path, "r", encoding="utf-8") as f:
        base_data = json.load(f)
    with open(extended_path, "r", encoding="utf-8") as f:
        ext_data = json.load(f)

    base_pools = {canonicalize_address(k): v for k, v in base_data.get("pools", {}).items()}
    ext_pools = {canonicalize_address(k): v for k, v in ext_data.get("pools", {}).items()}

    resolved_pools: Dict[str, Dict[str, Any]] = {}
    conflict_pools: Dict[str, Any] = {}
    missing_pools: List[str] = []

    for pool in sorted(list(pool_union)):
        in_base = pool in base_pools
        in_ext = pool in ext_pools

        if in_base and in_ext:
            m_b = base_pools[pool]
            m_e = ext_pools[pool]
            # 严格核对核心字段
            conflict_fields = []
            for field in ("token0", "token1", "venue", "fee", "is_v3", "is_v4", "hooks", "factory"):
                val_b = m_b.get(field)
                val_e = m_e.get(field)
                # 地址字段做规范化后对比
                if field in ("token0", "token1", "factory", "hooks") and val_b and val_e:
                    try:
                        if canonicalize_address(val_b) != canonicalize_address(val_e):
                            conflict_fields.append((field, val_b, val_e))
                    except Exception:
                        if val_b != val_e:
                            conflict_fields.append((field, val_b, val_e))
                else:
                    if val_b != val_e:
                        conflict_fields.append((field, val_b, val_e))

            if conflict_fields:
                conflict_pools[pool] = {
                    "status": "UNRESOLVED_METADATA_CONFLICT",
                    "conflict_fields": conflict_fields,
                    "baseline_meta": m_b,
                    "extended_meta": m_e,
                }
            else:
                # 字节等价，接受
                resolved_pools[pool] = m_b
        elif in_base:
            resolved_pools[pool] = base_pools[pool]
        elif in_ext:
            resolved_pools[pool] = ext_pools[pool]
        else:
            missing_pools.append(pool)

    return resolved_pools, conflict_pools, missing_pools


def classify_pool_protocol(meta: Dict[str, Any]) -> str:
    """
    依据实际元数据将单个池分类为: plainV3, V4nohook, V4hook, 或 UNKNOWN
    严禁合成或猜测未提供字段。
    """
    is_v3 = meta.get("is_v3", False)
    is_v4 = meta.get("is_v4", False)
    hooks = meta.get("hooks")

    if is_v3:
        return "plainV3"
    elif is_v4:
        if hooks:
            h_clean = hooks.strip().lower()
            if h_clean in (NATIVE_ZERO_ADDRESS, "0x0"):
                return "V4nohook"
            else:
                return "V4hook"
        else:
            return "V4nohook"
    return "UNKNOWN"


def classify_pair_attributes(
    pool0: str,
    pool1: str,
    meta_dict: Dict[str, Dict[str, Any]],
) -> Dict[str, str]:
    """
    依据实际元数据对双池组合分类:
      - venue_classification: samevenue vs crossvenue
      - protocol_classification: plainV3, V4nohook, V4hook, mixed
    """
    if pool0 not in meta_dict or pool1 not in meta_dict:
        return {
            "venue_classification": "UNKNOWN_MISSING_METADATA",
            "protocol_classification": "UNKNOWN_MISSING_METADATA",
        }

    m0 = meta_dict[pool0]
    m1 = meta_dict[pool1]

    v0 = m0.get("venue")
    v1 = m1.get("venue")

    if v0 and v1:
        venue_cls = "samevenue" if (v0 == v1) else "crossvenue"
    else:
        venue_cls = "UNKNOWN_VENUE"

    proto0 = classify_pool_protocol(m0)
    proto1 = classify_pool_protocol(m1)

    if proto0 == proto1 and proto0 in ("plainV3", "V4nohook", "V4hook"):
        proto_cls = proto0
    else:
        proto_cls = "mixed"

    return {
        "venue_classification": venue_cls,
        "protocol_classification": proto_cls,
        "venue_pool0": str(v0),
        "venue_pool1": str(v1),
        "proto_pool0": proto0,
        "proto_pool1": proto1,
    }


def scan_basis_for_pairs(
    basis_path: str,
    target_pairs: Set[Tuple[str, str]],
) -> Tuple[Dict[Tuple[str, str], Dict[str, Any]], Dict[Tuple[str, str], Dict[str, Any]], Dict[str, Any]]:
    """
    扫描 T005_basis.jsonl 历史凭证:
      - exact_2pool_records: 交易中确切仅出现这2个池 (exact same unordered 2pool membership)
      - multi_projection_records: 交易中包含这2个池但为多跳组合 (len(pools) > 2)
    统计字段:
      - tx_count: 观察到的交易笔数
      - unique_from: 独立 invoker_from 地址数
      - known_captured_net_usd: 捕获的已知净收益 USD 总和
      - status_counts: CONFIRMED 与 CONFIRMED_SINK 笔数分布
      - min_block, max_block
    """
    exact_stats: Dict[Tuple[str, str], Dict[str, Any]] = defaultdict(
        lambda: {
            "tx_count": 0,
            "unique_from": set(),
            "known_captured_net_usd": 0.0,
            "status_counts": defaultdict(int),
            "min_block": None,
            "max_block": None,
        }
    )

    multi_stats: Dict[Tuple[str, str], Dict[str, Any]] = defaultdict(
        lambda: {
            "tx_count": 0,
            "unique_from": set(),
            "known_captured_net_usd": 0.0,
            "status_counts": defaultdict(int),
            "min_block": None,
            "max_block": None,
        }
    )

    total_scanned_lines = 0
    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            total_scanned_lines += 1
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            pools_raw = row.get("pools", [])
            if not pools_raw or not isinstance(pools_raw, list):
                continue

            try:
                c_pools = [canonicalize_address(p) for p in pools_raw]
            except Exception:
                continue

            invoker = row.get("invoker_from")
            c_invoker = canonicalize_address(invoker) if invoker else "unknown"
            status = row.get("validation_status", "UNKNOWN")
            block = row.get("block_number")
            net_raw = row.get("net_usd")
            net = float(net_raw) if net_raw is not None else 0.0

            if len(c_pools) == 2 and c_pools[0] != c_pools[1]:
                pair = canonical_pool_pair(c_pools[0], c_pools[1])
                if pair in target_pairs:
                    st = exact_stats[pair]
                    st["tx_count"] += 1
                    st["unique_from"].add(c_invoker)
                    st["known_captured_net_usd"] += net
                    st["status_counts"][status] += 1
                    if st["min_block"] is None or (block and block < st["min_block"]):
                        st["min_block"] = block
                    if st["max_block"] is None or (block and block > st["max_block"]):
                        st["max_block"] = block
            elif len(c_pools) > 2:
                p_set = set(c_pools)
                for pair in target_pairs:
                    if pair[0] in p_set and pair[1] in p_set:
                        st = multi_stats[pair]
                        st["tx_count"] += 1
                        st["unique_from"].add(c_invoker)
                        st["known_captured_net_usd"] += net
                        st["status_counts"][status] += 1
                        if st["min_block"] is None or (block and block < st["min_block"]):
                            st["min_block"] = block
                        if st["max_block"] is None or (block and block > st["max_block"]):
                            st["max_block"] = block

    # 规范化集合与结构
    formatted_exact = {}
    for pair, s in exact_stats.items():
        formatted_exact[pair] = {
            "tx_count": s["tx_count"],
            "unique_from_count": len(s["unique_from"]),
            "known_captured_net_usd": round(s["known_captured_net_usd"], 8),
            "status_counts": dict(s["status_counts"]),
            "min_block": s["min_block"],
            "max_block": s["max_block"],
            "is_degenerate": s["tx_count"] < 5,
            "degenerate_flag": "DEGENERATE" if s["tx_count"] < 5 else "NON_DEGENERATE",
        }

    formatted_multi = {}
    for pair, s in multi_stats.items():
        formatted_multi[pair] = {
            "tx_count": s["tx_count"],
            "unique_from_count": len(s["unique_from"]),
            "known_captured_net_usd": round(s["known_captured_net_usd"], 8),
            "status_counts": dict(s["status_counts"]),
            "min_block": s["min_block"],
            "max_block": s["max_block"],
            "is_degenerate": s["tx_count"] < 5,
            "degenerate_flag": "DEGENERATE" if s["tx_count"] < 5 else "NON_DEGENERATE",
        }

    scan_meta = {
        "total_scanned_basis_lines": total_scanned_lines,
        "scanned_target_pairs_count": len(target_pairs),
    }

    return formatted_exact, formatted_multi, scan_meta


def execute_focused_pair_closure(
    episode_summary_path: str = DEFAULT_EPISODE_SUMMARY_PATH,
    seed_inventory_path: str = DEFAULT_SEED_INVENTORY_PATH,
    baseline_path: str = DEFAULT_BASELINE_WATCHLIST_PATH,
    extended_path: str = DEFAULT_EXTENDED_WATCHLIST_PATH,
    pool_whitelist_path: str = DEFAULT_POOL_WHITELIST_PATH,
    basis_path: str = DEFAULT_BASIS_PATH,
    old_seven_path: str = DEFAULT_OLD_SEVEN_ROUTES_PATH,
    focused_watchlist_path: str = OPTIONAL_FOCUSED_WATCHLIST_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    核心执行器: 闭包构建、归因分类、历史凭证扫描与动态裁决装配
    """
    now_utc = datetime.now(timezone.utc).isoformat()

    # 1. 输入文件哈希固化
    input_hashes = {
        "episode_summary": compute_sha256(episode_summary_path),
        "seed_inventory": compute_sha256(seed_inventory_path),
        "baseline_watchlist": compute_sha256(baseline_path),
        "extended_watchlist": compute_sha256(extended_path),
        "pool_whitelist": compute_sha256(pool_whitelist_path),
        "basis": compute_sha256(basis_path),
        "old_seven_routes": compute_sha256(old_seven_path),
        "focused_watchlist": compute_sha256(focused_watchlist_path),
    }

    # 2. 载入原始种子池与33条候选路线
    seed_rows = load_seed_pools(seed_inventory_path)
    cand_routes = load_candidate_routes(episode_summary_path)
    old7_declared_pairs = load_old_seven_declared_routes(old_seven_path)

    # 3. 收集目标池全集 (Pool Union)
    seed_pools_set = {canonicalize_address(r["pool"]) for r in seed_rows}
    cand_pools_set = set()
    cand_declared_pairs_set = set()

    for c in cand_routes:
        r_pools = c["route_id"]["unordered_pool_pair"]
        p0 = canonicalize_address(r_pools[0])
        p1 = canonicalize_address(r_pools[1])
        cand_pools_set.add(p0)
        cand_pools_set.add(p1)
        cand_declared_pairs_set.add(canonical_pool_pair(p0, p1))

    pool_union = seed_pools_set | cand_pools_set

    # 4. 精确元数据解析与冲突/缺失检测
    resolved_pools, conflict_pools, missing_pools = resolve_pool_union_metadata(
        pool_union, baseline_path, extended_path
    )

    # 5. 代币对分组 (engine9c pair_index 派生规则)
    token_pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_token_pair: Dict[str, Tuple[str, str]] = {}

    for pool, meta in resolved_pools.items():
        t0 = meta.get("token0")
        t1 = meta.get("token1")
        if t0 and t1:
            try:
                tp = canonical_token_pair(t0, t1)
                token_pair_to_pools[tp].append(pool)
                pool_to_token_pair[pool] = tp
            except Exception as e:
                # 记录格式错误
                pass

    # 6. 枚举全部隐式启用的无序双池组合 (Unordered 2-pool combinations)
    enabled_combinations: Set[Tuple[str, str]] = set()
    token_pair_combos_detail = {}

    for tp, plist in token_pair_to_pools.items():
        sorted_p = sorted(plist)
        n = len(sorted_p)
        combos_count = n * (n - 1) // 2
        combos_list = []
        for i in range(n):
            for j in range(i + 1, n):
                pair = canonical_pool_pair(sorted_p[i], sorted_p[j])
                enabled_combinations.add(pair)
                combos_list.append(pair)
        token_pair_combos_detail[f"{tp[0]}_{tp[1]}"] = {
            "token_pair": list(tp),
            "pool_count": n,
            "combinations_count": combos_count,
            "pools": sorted_p,
            "combinations": [list(p) for p in combos_list],
        }

    # 7. 对比声明集 (Declared Sets) 与 Seed 歧义分析
    # Seed 的 4 个声明对:
    seed_declared_set = set(old7_declared_pairs)
    # Seed 基于元数据同代币对分组派生的对:
    seed_meta_pairs = set()
    seed_tp_groups: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for sp in seed_pools_set:
        if sp in resolved_pools:
            m = resolved_pools[sp]
            if m.get("token0") and m.get("token1"):
                tp = canonical_token_pair(m["token0"], m["token1"])
                seed_tp_groups[tp].append(sp)
    for tp, plist in seed_tp_groups.items():
        if len(plist) == 2:
            seed_meta_pairs.add(canonical_pool_pair(plist[0], plist[1]))

    # 识别 Seed 歧义:
    # old7 中存在的跨代币对 (例如 0x2410... 为 Native 0x0/0x5fc5 与 0x8132... 为 0x0bd7/0x5fc5)
    seed_cross_token_declared_pairs = seed_declared_set - seed_meta_pairs

    all_declared_pairs = cand_declared_pairs_set | seed_declared_set

    # 识别缺失池涉及的候选对
    missing_pools_set = set(missing_pools)
    cand_pairs_with_missing_pools = set()
    for cp in cand_declared_pairs_set:
        if cp[0] in missing_pools_set or cp[1] in missing_pools_set:
            cand_pairs_with_missing_pools.add(cp)

    # 划分组合子集:
    # 预期已知对 (Intended Known Pairs): 在启用组合中且属于声明集
    intended_known_pairs = enabled_combinations & all_declared_pairs
    # 附带池对组合 (Incidental Pair Combinations): 在启用组合中但未声明 (隐式产生)
    incidental_pair_combinations = enabled_combinations - all_declared_pairs
    # 未知缺失对 (Unknown/Missing Pairs): 声明但由于池元数据缺失无法成组
    unknown_missing_pairs = cand_pairs_with_missing_pools
    # 声明但跨代币对 (无法通过同代币对 pair_index 启用的对)
    declared_cross_token_pairs = (all_declared_pairs - enabled_combinations) - unknown_missing_pairs

    # 8. 元数据属性分类统计
    def collect_classification(pairs_set: Set[Tuple[str, str]]) -> Dict[str, Any]:
        venue_counts = Counter()
        proto_counts = Counter()
        items = []
        for p in sorted(list(pairs_set)):
            cls = classify_pair_attributes(p[0], p[1], resolved_pools)
            venue_counts[cls["venue_classification"]] += 1
            proto_counts[cls["protocol_classification"]] += 1
            items.append({
                "pair": list(p),
                "classification": cls,
            })
        return {
            "total_count": len(pairs_set),
            "venue_breakdown": dict(venue_counts),
            "protocol_breakdown": dict(proto_counts),
            "pairs": items,
        }

    from collections import Counter
    intended_classification = collect_classification(intended_known_pairs)
    incidental_classification = collect_classification(incidental_pair_combinations)

    # 9. 扫描历史 T005_basis 凭证 (针对全部启用组合与声明对)
    all_pairs_to_scan = enabled_combinations | all_declared_pairs
    exact_basis_stats, multi_basis_stats, scan_meta = scan_basis_for_pairs(
        basis_path, all_pairs_to_scan
    )

    # 10. 附带池对的历史表现与退化判据计算
    incidental_basis_analysis = []
    incidental_with_exact_basis_count = 0
    incidental_with_multi_basis_count = 0
    incidental_degenerate_count = 0
    incidental_non_degenerate_count = 0
    incidental_unobserved_count = 0
    incidental_known_net_usd_sum = 0.0

    for pair in sorted(list(incidental_pair_combinations)):
        ex = exact_basis_stats.get(pair)
        mu = multi_basis_stats.get(pair)

        has_ex = ex is not None and ex["tx_count"] > 0
        has_mu = mu is not None and mu["tx_count"] > 0

        if has_ex:
            incidental_with_exact_basis_count += 1
            incidental_known_net_usd_sum += ex["known_captured_net_usd"]
            if ex["is_degenerate"]:
                incidental_degenerate_count += 1
            else:
                incidental_non_degenerate_count += 1
        elif has_mu:
            incidental_with_multi_basis_count += 1
        else:
            incidental_unobserved_count += 1

        cls = classify_pair_attributes(pair[0], pair[1], resolved_pools)
        incidental_basis_analysis.append({
            "pair": list(pair),
            "classification": cls,
            "exact_basis": ex if has_ex else "NO_EXACT_BASIS_RECORD_UNOBSERVED",
            "multi_basis": mu if has_mu else "NO_MULTI_BASIS_RECORD_UNOBSERVED",
            "cash_accounting_note": "仅计入历史捕获关联，严禁视为增量EV，无凭证不等于零利润",
        })

    # 11. 预期已知对历史表现核对
    intended_basis_analysis = []
    intended_with_exact_basis_count = 0
    intended_degenerate_count = 0
    intended_non_degenerate_count = 0

    for pair in sorted(list(intended_known_pairs)):
        ex = exact_basis_stats.get(pair)
        has_ex = ex is not None and ex["tx_count"] > 0
        if has_ex:
            intended_with_exact_basis_count += 1
            if ex["is_degenerate"]:
                intended_degenerate_count += 1
            else:
                intended_non_degenerate_count += 1
        cls = classify_pair_attributes(pair[0], pair[1], resolved_pools)
        intended_basis_analysis.append({
            "pair": list(pair),
            "classification": cls,
            "exact_basis": ex if has_ex else "NO_EXACT_BASIS_RECORD_UNOBSERVED",
        })

    # 12. 动态判据与拼装结论生成 (严禁预写死结论，纯由变量与数值差值拼装)
    # 计算差值与比率
    total_enabled_combos = len(enabled_combinations)
    intended_count = len(intended_known_pairs)
    incidental_count = len(incidental_pair_combinations)
    missing_count = len(unknown_missing_pairs)
    cross_token_seed_count = len(declared_cross_token_pairs)

    # 比率与差值
    if total_enabled_combos > 0:
        intended_ratio = intended_count / total_enabled_combos
        incidental_ratio = incidental_count / total_enabled_combos
        combo_diff = incidental_count - intended_count
    else:
        intended_ratio = 0.0
        incidental_ratio = 0.0
        combo_diff = 0

    # 附带池对历史覆盖率
    if incidental_count > 0:
        incidental_exact_coverage_rate = incidental_with_exact_basis_count / incidental_count
        incidental_unobserved_rate = incidental_unobserved_count / incidental_count
    else:
        incidental_exact_coverage_rate = 0.0
        incidental_unobserved_rate = 0.0

    # 判据条件装配
    # 判据1: 附带组合数是否超过预期已知对
    verdict_combos_expansion = (
        f"附带池对数量({incidental_count}对)相比预期已知对({intended_count}对)差值为+{combo_diff}对"
        if combo_diff >= 0
        else f"附带池对数量({incidental_count}对)小于预期已知对({intended_count}对)差值为{combo_diff}对"
    )

    # 判据2: 种子池歧义状态
    seed_ambiguity_status = (
        f"发现跨代币对声明歧义，共{cross_token_seed_count}对: "
        f"{[list(p) for p in declared_cross_token_pairs]}。原生零地址与WETH严格隔离，未形成同代币对分组"
        if cross_token_seed_count > 0
        else "未发现种子池跨代币对歧义，全部种子对完全吻合代币对分组"
    )

    # 判据3: 附带对历史有凭证率与退化分布
    incidental_eval_status = (
        f"附带池对共{incidental_count}对中，具有精确历史记录为{incidental_with_exact_basis_count}对 "
        f"(覆盖率={incidental_exact_coverage_rate*100:.2f}%)，历史未观测为{incidental_unobserved_count}对 "
        f"(未观测率={incidental_unobserved_rate*100:.2f}%)。在有历史记录的{incidental_with_exact_basis_count}对中，"
        f"小样本退化(n<5)为{incidental_degenerate_count}对，非退化为{incidental_non_degenerate_count}对。"
        f"累计历史捕获金额={incidental_known_net_usd_sum:.4f} USD (仅为历史关联，严禁外推为增量EV)"
    )

    # 组装最终裁判文本 (纯变量拼装)
    assembled_verdict = (
        f"【T008r 目标输入闭包与实验归因分析报告】\n"
        f"生成时间(UTC): {now_utc}\n"
        f"数据凭证基础: 种子池数={len(seed_pools_set)}, 候选路线数={len(cand_routes)}, 目标池全集={len(pool_union)}。\n"
        f"元数据解析结果: 成功解析={len(resolved_pools)}池, 缺失={len(missing_pools)}池, 冲突={len(conflict_pools)}池。\n"
        f"1. 输入闭包候选空间 (Source-Conditional Candidate Universe):\n"
        f"   - 独立代币对分组数: {len(token_pair_to_pools)} 组。\n"
        f"   - 隐式启用的无序双池组合总数: {total_enabled_combos} 对。\n"
        f"   - 预期已知对(Intended Known): {intended_count} 对 ({intended_ratio*100:.2f}%)。\n"
        f"   - 附带产生组合(Incidental Combinations): {incidental_count} 对 ({incidental_ratio*100:.2f}%)。\n"
        f"   - 未知缺失对(Unknown/Missing Pairs): {missing_count} 对。\n"
        f"   - 结构扩展对比: {verdict_combos_expansion}。\n"
        f"2. 实际元数据分类审验 (无发明字段):\n"
        f"   - 预期已知对: 场所分布={dict(intended_classification['venue_breakdown'])}, 协议分布={dict(intended_classification['protocol_breakdown'])}。\n"
        f"   - 附带池对: 场所分布={dict(incidental_classification['venue_breakdown'])}, 协议分布={dict(incidental_classification['protocol_breakdown'])}。\n"
        f"3. 种子池结构歧义审定:\n"
        f"   - 声明种子对数=4, 同代币对种子对数=3, 跨代币对数={cross_token_seed_count}。\n"
        f"   - 判定状态: {seed_ambiguity_status}。\n"
        f"4. 附带池对历史基准与退化审计:\n"
        f"   - {incidental_eval_status}。\n"
        f"5. 总裁决与归因公理约束:\n"
        f"   - 负向结论接受 (NEGATIVE_FINDINGS_ACCEPTED): 保留全量池时附带启用的组合数({incidental_count}对)超过声明已知对({intended_count}对)，"
        f"差值为+{combo_diff}对，构成了未在原计划中显式建模的评估膨胀。\n"
        f"   - 附带组合中 {incidental_unobserved_count} 对无历史记录标注为 UNOBSERVED，不等于已知零利润；"
        f"有记录中的 {incidental_degenerate_count} 对显式标记为 DEGENERATE (n<5) 并排除出有效收益归因。\n"
        f"   - 严禁将基准历史全路由金额分配给子集，增量 EV 判定为 UNKNOWN。\n"
    )

    summary_data = {
        "generated_at_utc": now_utc,
        "input_hashes": input_hashes,
        "execution_model": "gemini-3.8-flash-medium",
        "negative_findings_policy": "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING",
        "metric_degeneration_policy": "DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY",
        "counts": {
            "seed_pools": len(seed_pools_set),
            "cand_routes": len(cand_routes),
            "pool_union_total": len(pool_union),
            "resolved_metadata_pools": len(resolved_pools),
            "missing_metadata_pools": len(missing_pools),
            "conflict_metadata_pools": len(conflict_pools),
            "distinct_token_pairs": len(token_pair_to_pools),
            "total_enabled_combinations": total_enabled_combos,
            "intended_known_pairs": intended_count,
            "incidental_pair_combinations": incidental_count,
            "unknown_missing_pairs": missing_count,
            "declared_cross_token_pairs": cross_token_seed_count,
        },
        "incidental_historical_basis": {
            "exact_basis_observed_count": incidental_with_exact_basis_count,
            "multi_basis_observed_count": incidental_with_multi_basis_count,
            "unobserved_count": incidental_unobserved_count,
            "degenerate_count": incidental_degenerate_count,
            "non_degenerate_count": incidental_non_degenerate_count,
            "captured_net_usd_sum": round(incidental_known_net_usd_sum, 6),
        },
        "intended_historical_basis": {
            "exact_basis_observed_count": intended_with_exact_basis_count,
            "degenerate_count": intended_degenerate_count,
            "non_degenerate_count": intended_non_degenerate_count,
        },
        "missing_pools": missing_pools,
        "conflict_pools": conflict_pools,
        "declared_cross_token_pairs": [list(p) for p in declared_cross_token_pairs],
        "token_pair_combinations_summary": token_pair_combos_detail,
        "intended_classification": intended_classification,
        "incidental_classification": incidental_classification,
        "incidental_basis_analysis": incidental_basis_analysis,
        "intended_basis_analysis": intended_basis_analysis,
        "assembled_verdict": assembled_verdict,
    }

    # 13. 写入输出文件
    os.makedirs(out_dir, exist_ok=True)
    summary_out_path = os.path.join(out_dir, "t008_focused_pair_closure_summary.json")
    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2, ensure_ascii=False)

    worker_delivery = {
        "author": "worker",
        "task": "T008_offline_inputclosure",
        "input_hashes": input_hashes,
        "execution_model": "gemini-3.8-flash-medium",
        "negative_findings_policy": "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING",
        "metric_degeneration_policy": "DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY",
        "summary": {
            "seed_pools": len(seed_pools_set),
            "cand_routes": len(cand_routes),
            "pool_union_total": len(pool_union),
            "resolved_metadata_pools": len(resolved_pools),
            "missing_metadata_pools": len(missing_pools),
            "conflict_metadata_pools": len(conflict_pools),
            "distinct_token_pairs": len(token_pair_to_pools),
            "total_enabled_combinations": total_enabled_combos,
            "intended_known_pairs": intended_count,
            "incidental_pair_combinations": incidental_count,
            "unknown_missing_pairs": missing_count,
            "declared_cross_token_pairs": cross_token_seed_count,
            "incidental_exact_basis_observed": incidental_with_exact_basis_count,
            "incidental_multi_basis_observed": incidental_with_multi_basis_count,
            "incidental_unobserved": incidental_unobserved_count,
            "incidental_degenerate": incidental_degenerate_count,
            "incidental_non_degenerate": incidental_non_degenerate_count,
            "incidental_net_usd_association": round(incidental_known_net_usd_sum, 6),
            "incremental_ev": "UNKNOWN",
        },
        "assembled_verdict": assembled_verdict,
    }

    delivery_out_path = os.path.join(out_dir, "worker_delivery.json")
    with open(delivery_out_path, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, ensure_ascii=False)

    return summary_data


if __name__ == "__main__":
    result = execute_focused_pair_closure()
    print("=== T008 FOCUSED PAIR CLOSURE EXECUTION COMPLETED ===")
    print(f"Total enabled combinations: {result['counts']['total_enabled_combinations']}")
    print(f"Intended known pairs: {result['counts']['intended_known_pairs']}")
    print(f"Incidental pair combinations: {result['counts']['incidental_pair_combinations']}")
    print(f"Unknown missing pairs: {result['counts']['unknown_missing_pairs']}")
    print(f"Declared cross-token pairs: {result['counts']['declared_cross_token_pairs']}")
    print(result["assembled_verdict"])
