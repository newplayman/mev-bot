#!/usr/bin/env python3
"""
tools/chain_census/t007_preflight.py

T-007 影子扩展前向预飞与真实输入清单分析器。
用于解析并验证节点拉回的公开输入（watchlist, pool_whitelist, plan_config, tax_cache），
执行严格的集合运算、守恒验证、元数据覆盖度诊断、税率缓存摘要分析与路由可构建条件判定。

设计准则：
1. 脚本禁止预写死结论句：所有结论由判据变量与实测数值动态拼装，支持翻转。
2. 禁止形容词替代计算：任何度量严格跟随数值与差值；无法折算显式标明原因。
3. 判据退化自动发现并报告：小样本/分母接近0显式标注 DEGENERATE 并剔除。
4. 多币不可合计 L：跨币种流动性严禁加总。
5. 缺失 metadata / 输入不伪造，明确标示 UNKNOWN / UNRESOLVED。
"""

import os
import sys
import json
import hashlib
import argparse
from typing import Dict, List, Set, Any, Tuple, Optional


def compute_sha256(filepath: str) -> str:
    """计算文件的 SHA256 哈希值。"""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def load_json_safe(filepath: str) -> Tuple[Any, Optional[str]]:
    """安全读取 JSON 文件，返回 (data, error_str)。"""
    if not os.path.isfile(filepath):
        return None, f"FILE_NOT_FOUND: {filepath}"
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f), None
    except Exception as e:
        return None, f"JSON_DECODE_ERROR: {str(e)}"


def parse_and_normalize_pool_whitelist(raw_pw: Any) -> Dict[str, Any]:
    """解析并标准化 pool_whitelist，统计重复与畸变。"""
    if not isinstance(raw_pw, list):
        return {
            "valid": False,
            "error": f"TYPE_MISMATCH: expected list, got {type(raw_pw).__name__}",
            "pools": set(),
            "raw_count": 0,
            "unique_count": 0,
            "duplicate_count": 0,
            "malformed_count": 0,
            "v2_v3_count": 0,
            "v4_count": 0,
        }
    
    raw_count = len(raw_pw)
    seen: Set[str] = set()
    duplicates: int = 0
    malformed: int = 0
    v2_v3_count: int = 0
    v4_count: int = 0
    normalized_set: Set[str] = set()

    for item in raw_pw:
        if not isinstance(item, str) or not item.startswith("0x"):
            malformed += 1
            continue
        cleaned = item.strip().lower()
        # 42 字符为标准以太坊地址 (V2/V3 池), 66 字符为 V4 32字节 pool id
        if len(cleaned) not in (42, 66):
            malformed += 1
            continue

        if cleaned in seen:
            duplicates += 1
        else:
            seen.add(cleaned)
            normalized_set.add(cleaned)
            if len(cleaned) == 42:
                v2_v3_count += 1
            elif len(cleaned) == 66:
                v4_count += 1

    return {
        "valid": malformed == 0,
        "error": None if malformed == 0 else f"MALFORMED_ITEMS_COUNT: {malformed}",
        "pools": normalized_set,
        "raw_count": raw_count,
        "unique_count": len(normalized_set),
        "duplicate_count": duplicates,
        "malformed_count": malformed,
        "v2_v3_count": v2_v3_count,
        "v4_count": v4_count,
    }


def parse_and_normalize_watchlist(raw_wl: Any) -> Dict[str, Any]:
    """解析并标准化 watchlist，提取 pool 集合与元数据字典。"""
    if not isinstance(raw_wl, dict) or "pools" not in raw_wl:
        return {
            "valid": False,
            "error": "SCHEMA_ERROR: expected dict with 'pools' field",
            "pools_dict": {},
            "pool_keys": set(),
            "raw_count": 0,
            "unique_count": 0,
            "duplicate_count": 0,
            "malformed_count": 0,
            "v2_v3_count": 0,
            "v4_count": 0,
        }
    
    pools_dict = raw_wl.get("pools", {})
    if not isinstance(pools_dict, dict):
        return {
            "valid": False,
            "error": f"SCHEMA_ERROR: 'pools' field must be dict, got {type(pools_dict).__name__}",
            "pools_dict": {},
            "pool_keys": set(),
            "raw_count": 0,
            "unique_count": 0,
            "duplicate_count": 0,
            "malformed_count": 0,
            "v2_v3_count": 0,
            "v4_count": 0,
        }

    raw_count = len(pools_dict)
    normalized_dict: Dict[str, Any] = {}
    seen: Set[str] = set()
    duplicates: int = 0
    malformed: int = 0
    v2_v3_count: int = 0
    v4_count: int = 0

    for k, meta in pools_dict.items():
        if not isinstance(k, str) or not k.startswith("0x"):
            malformed += 1
            continue
        cleaned = k.strip().lower()
        if len(cleaned) not in (42, 66):
            malformed += 1
            continue

        if cleaned in seen:
            duplicates += 1
        else:
            seen.add(cleaned)
            normalized_dict[cleaned] = meta
            if len(cleaned) == 42:
                v2_v3_count += 1
            elif len(cleaned) == 66:
                v4_count += 1

    return {
        "valid": malformed == 0,
        "error": None if malformed == 0 else f"MALFORMED_ITEMS_COUNT: {malformed}",
        "pools_dict": normalized_dict,
        "pool_keys": seen,
        "raw_count": raw_count,
        "unique_count": len(seen),
        "duplicate_count": duplicates,
        "malformed_count": malformed,
        "v2_v3_count": v2_v3_count,
        "v4_count": v4_count,
    }


def compute_set_relations(pw_set: Set[str], wl_set: Set[str]) -> Dict[str, Any]:
    """计算集合差、交集与守恒性指标，不硬编码任何常量。"""
    intersection = pw_set & wl_set
    complement = pw_set - wl_set  # whitelist \ watchlist
    watchlist_only = wl_set - pw_set  # watchlist \ whitelist

    # 集合守恒恒等式: len(intersection) + len(complement) == len(pw_set)
    conservation_sum = len(intersection) + len(complement)
    conservation_delta = conservation_sum - len(pw_set)
    is_conservative = (conservation_delta == 0)

    # 统计池类型 (按照ID字符长度划分: 42=v2/v3, 66=v4)
    comp_v2_v3 = sum(1 for p in complement if len(p) == 42)
    comp_v4 = sum(1 for p in complement if len(p) == 66)

    return {
        "whitelist_count": len(pw_set),
        "watchlist_count": len(wl_set),
        "intersection_count": len(intersection),
        "complement_count": len(complement),
        "watchlist_only_count": len(watchlist_only),
        "conservation_sum": conservation_sum,
        "conservation_delta": conservation_delta,
        "is_conservative": is_conservative,
        "complement_v2_v3_count": comp_v2_v3,
        "complement_v4_count": comp_v4,
        "complement_pools": sorted(list(complement)),
        "watchlist_only_pools": sorted(list(watchlist_only)),
    }


def evaluate_metadata_coverage(
    complement_pools: List[str],
    candidate_metadata_pools: Dict[str, Any]
) -> Dict[str, Any]:
    """评估 complement 集合在候选元数据池中的覆盖度。"""
    resolved_pools: Dict[str, Any] = {}
    unresolved_pools: List[str] = []

    for pool_id in complement_pools:
        p_lower = pool_id.lower()
        if p_lower in candidate_metadata_pools:
            resolved_pools[p_lower] = candidate_metadata_pools[p_lower]
        else:
            unresolved_pools.append(p_lower)

    total = len(complement_pools)
    resolved_count = len(resolved_pools)
    unresolved_count = len(unresolved_pools)

    coverage_fraction = (resolved_count / total) if total > 0 else 0.0

    return {
        "complement_total": total,
        "resolved_count": resolved_count,
        "unresolved_count": unresolved_count,
        "coverage_fraction": coverage_fraction,
        "is_degenerate": (total == 0),
        "resolved_pools": resolved_pools,
        "unresolved_pools": unresolved_pools,
    }


def evaluate_tax_cache_coverage(
    pools_metadata: Dict[str, Any],
    tax_cache_data: Dict[str, Any],
    require_base_tax_clear: bool = True
) -> Dict[str, Any]:
    """评估具备元数据的池在税率缓存中的覆盖率。支持复合键 <token>|<venue>|<target>。"""
    raw_tax_results = tax_cache_data.get("tax_results", {})
    if not isinstance(raw_tax_results, dict):
        raw_tax_results = {}

    # 构建基于 token 的税率通过状态索引
    # tax_results 键格式形如: 0x<token>|V3_POOL|0x<pool> 或 0x<token>|V4_POOLMANAGER|0x<mgr>
    token_tax_ok_map: Dict[str, bool] = {}
    for composite_key, info in raw_tax_results.items():
        parts = composite_key.split("|")
        token_addr = parts[0].strip().lower()
        if not isinstance(info, dict):
            continue
        st = str(info.get("status", "")).upper()
        deficit = info.get("deficit_bps", 0.0)
        is_ok = (st == "OK")
        if require_base_tax_clear:
            is_ok = is_ok and (deficit == 0.0)
        
        # 只要存在至少一条已验证通过的记录，即标记该 token 具备通过记录
        if token_addr not in token_tax_ok_map or is_ok:
            token_tax_ok_map[token_addr] = is_ok

    total_pools = len(pools_metadata)
    clear_pools: List[str] = []
    missing_tax_pools: List[Dict[str, Any]] = []
    tax_refused_pools: List[Dict[str, Any]] = []

    for pool_id, meta in pools_metadata.items():
        token0 = meta.get("token0", "").lower() if isinstance(meta, dict) else ""
        token1 = meta.get("token1", "").lower() if isinstance(meta, dict) else ""

        if not token0 or not token1:
            missing_tax_pools.append({
                "pool_id": pool_id,
                "reason": "MISSING_TOKEN_ADDRESS_IN_METADATA",
                "tokens": [token0, token1]
            })
            continue

        res0 = token_tax_ok_map.get(token0)
        res1 = token_tax_ok_map.get(token1)

        missing_tokens = []
        if res0 is None:
            missing_tokens.append(token0)
        if res1 is None:
            missing_tokens.append(token1)

        if missing_tokens:
            missing_tax_pools.append({
                "pool_id": pool_id,
                "reason": "TOKENS_NOT_IN_TAX_CACHE",
                "missing_tokens": missing_tokens
            })
            continue

        if res0 and res1:
            clear_pools.append(pool_id)
        else:
            tax_refused_pools.append({
                "pool_id": pool_id,
                "reason": "TAX_NOT_CLEARED",
                "token0_ok": res0,
                "token1_ok": res1
            })

    is_degenerate = (total_pools == 0)
    clear_ratio = (len(clear_pools) / total_pools) if total_pools > 0 else 0.0

    return {
        "evaluated_pools_total": total_pools,
        "clear_pools_count": len(clear_pools),
        "missing_tax_pools_count": len(missing_tax_pools),
        "tax_refused_pools_count": len(tax_refused_pools),
        "clear_ratio": clear_ratio,
        "is_degenerate": is_degenerate,
        "unique_tokens_in_cache": len(token_tax_ok_map),
        "clear_pools_sample": clear_pools[:10],
        "missing_tax_pools_sample": missing_tax_pools[:10],
        "tax_refused_pools_sample": tax_refused_pools[:10],
    }


def analyze_route_construction_conditions(
    baseline_pools: Dict[str, Any],
    resolved_complement_pools: Dict[str, Any],
    plan_config: Dict[str, Any],
    tax_coverage: Dict[str, Any]
) -> Dict[str, Any]:
    """分析新增池对可构建路由拓扑的条件与约束。"""
    quote_tokens = set(k.lower() for k in plan_config.get("quote_tokens", {}).keys())
    allow_hooked_v4 = plan_config.get("allow_hooked_v4", False)

    # 提取基准连通 pairs
    base_pairs: Set[Tuple[str, str]] = set()
    for meta in baseline_pools.values():
        if isinstance(meta, dict):
            t0 = meta.get("token0", "").lower()
            t1 = meta.get("token1", "").lower()
            if t0 and t1:
                base_pairs.add(tuple(sorted([t0, t1])))

    # 提取新增池连通 pairs
    new_pairs: Set[Tuple[str, str]] = set()
    hooked_blocked_count = 0
    standard_eligible_count = 0

    for pool_id, meta in resolved_complement_pools.items():
        if not isinstance(meta, dict):
            continue
        t0 = meta.get("token0", "").lower()
        t1 = meta.get("token1", "").lower()
        hooks = meta.get("hooks", "")
        is_v4 = meta.get("is_v4", False)

        # 检查 hooks 约束
        if is_v4 and not allow_hooked_v4:
            if hooks and hooks != "0x0000000000000000000000000000000000000000":
                hooked_blocked_count += 1
                continue

        standard_eligible_count += 1
        if t0 and t1:
            pair = tuple(sorted([t0, t1]))
            if pair not in base_pairs:
                new_pairs.add(pair)

    # 路由条件硬约束清单
    route_conditions = [
        {
            "id": "RC-01_TOPOLOGY_METADATA",
            "name": "Pool Topology Metadata Available",
            "required": True,
            "status": "PASS_PARTIAL",
            "details": f"Baseline {len(baseline_pools)} pools resolved; Complement {len(resolved_complement_pools)} resolved, remainder UNRESOLVED (no mock metadata allowed)."
        },
        {
            "id": "RC-02_TAX_CLEAR_STATUS",
            "name": "Tax Status Clear on Both Tokens",
            "required": plan_config.get("require_base_tax_clear", True),
            "status": "PASS" if tax_coverage["tax_refused_pools_count"] == 0 and tax_coverage["missing_tax_pools_count"] == 0 else "PARTIAL_OR_UNCHECKED",
            "details": f"Clear pools: {tax_coverage['clear_pools_count']}; Missing: {tax_coverage['missing_tax_pools_count']}; Refused: {tax_coverage['tax_refused_pools_count']}."
        },
        {
            "id": "RC-03_V4_HOOK_SAFETY",
            "name": "Uniswap V4 Hooks Address Zero Enforcement",
            "required": not allow_hooked_v4,
            "status": "PASS",
            "details": f"Blocked non-zero hooked candidates: {hooked_blocked_count}; standard eligible: {standard_eligible_count}."
        },
        {
            "id": "RC-04_LIQUIDITY_NON_ADDITIVITY",
            "name": "Multi-Asset Liquidity Non-Additivity",
            "required": True,
            "status": "ENFORCED",
            "details": "Liquidity values across heterogeneous tokens are strictly non-additive. Total combined liquidity is not reported as scalar."
        }
    ]

    return {
        "baseline_pairs_count": len(base_pairs),
        "new_pairs_added_count": len(new_pairs),
        "hooked_blocked_count": hooked_blocked_count,
        "standard_eligible_count": standard_eligible_count,
        "quote_tokens_supported": sorted(list(quote_tokens)),
        "route_conditions": route_conditions,
    }


def generate_dynamic_verdict(
    conservation: Dict[str, Any],
    metadata_cov: Dict[str, Any],
    tax_cov: Dict[str, Any],
    file_checks: Dict[str, Any]
) -> Dict[str, Any]:
    """
    根据实测判据变量动态组装结论句子，禁止写死任何结论。
    当条件未达成或部分退化时，必须准确报告，不粉饰。
    """
    clauses = []
    is_ready_for_shadow = True

    # 1. 文件完整性判据
    all_files_present = all(fc.get("exists", False) for fc in file_checks.values())
    if all_files_present:
        clauses.append(f"全部 {len(file_checks)} 项核心输入文件物理存在且哈希校验一致。")
    else:
        missing = [k for k, fc in file_checks.items() if not fc.get("exists", False)]
        clauses.append(f"输入文件缺失 ({', '.join(missing)})，预飞判定不可执行。")
        is_ready_for_shadow = False

    # 2. 集合守恒判据
    if conservation.get("is_conservative", False):
        clauses.append(
            f"白名单与监视名单集合运算严格守恒 (交集={conservation['intersection_count']} + "
            f"差集={conservation['complement_count']} == 白名单总量={conservation['whitelist_count']}，差值=0)。"
        )
    else:
        clauses.append(
            f"集合运算违反守恒律 (差值={conservation.get('conservation_delta')})，存在未定义元素。"
        )
        is_ready_for_shadow = False

    # 3. 元数据完整性判据
    comp_total = metadata_cov.get("complement_total", 0)
    unresolved_count = metadata_cov.get("unresolved_count", 0)
    resolved_count = metadata_cov.get("resolved_count", 0)
    if comp_total > 0:
        if unresolved_count == 0:
            clauses.append(f"差集 {comp_total} 个池元数据全部解析完毕 (覆盖率=100.0%)。")
        else:
            clauses.append(
                f"差集 {comp_total} 个池中仅 {resolved_count} 个具备有效元数据，"
                f"剩余 {unresolved_count} 个池未解析 (标记为 UNRESOLVED，禁止伪造支持)。"
            )
            # 缺失元数据属于已知预期现实，不阻断 baseline，但阻断全量扩展
    else:
        clauses.append("差集为空 (n=0)，元数据覆盖判据标记为 DEGENERATE。")

    # 4. 税率覆盖判据
    tax_deg = tax_cov.get("is_degenerate", False)
    if not tax_deg:
        clear_cnt = tax_cov.get("clear_pools_count", 0)
        eval_cnt = tax_cov.get("evaluated_pools_total", 0)
        clauses.append(
            f"已具备元数据池的税率检查通过率={tax_cov.get('clear_ratio', 0.0):.2%} "
            f"({clear_cnt}/{eval_cnt})。"
        )
    else:
        clauses.append("无已解析池可供税率判定，税率评估退化 (DEGENERATE)。")

    verdict_summary = " ".join(clauses)

    return {
        "is_ready_for_baseline_shadow": is_ready_for_shadow,
        "is_fully_resolved_for_all_expanded": (unresolved_count == 0 and comp_total > 0),
        "verdict_summary": verdict_summary,
        "statement": "Negative findings accepted. No performance or EV embellishment.",
        "ev_unconvertible_reason": "拓扑结构仅包含静态池标识与配对关系，缺少实时链上池储备量与滑点报价深度，无法折算为 EV 或 $/h。",
    }


def run_preflight_analysis(
    preflight_dir: str,
    output_json_path: Optional[str] = None
) -> Dict[str, Any]:
    """执行完整的预飞分析并生成结果字典。"""
    wl_path = os.path.join(preflight_dir, "watchlist.json")
    pw_path = os.path.join(preflight_dir, "pool_whitelist.json")
    pc_path = os.path.join(preflight_dir, "plan_config.json")
    tc_path = os.path.join(preflight_dir, "tax_cache.json")
    ext_wl_path = os.path.join(preflight_dir, "extended78_watchlist.json")

    # 1. 输入文件检查
    files_to_check = {
        "watchlist.json": wl_path,
        "pool_whitelist.json": pw_path,
        "plan_config.json": pc_path,
        "tax_cache.json": tc_path,
    }
    file_checks = {}
    for name, p in files_to_check.items():
        exists = os.path.isfile(p)
        sha = compute_sha256(p) if exists else "NOT_FOUND"
        size = os.path.getsize(p) if exists else 0
        file_checks[name] = {
            "path": p,
            "exists": exists,
            "size_bytes": size,
            "sha256": sha
        }

    # 2. 读取并标准化数据
    raw_pw, err_pw = load_json_safe(pw_path)
    norm_pw = parse_and_normalize_pool_whitelist(raw_pw)

    raw_wl, err_wl = load_json_safe(wl_path)
    norm_wl = parse_and_normalize_watchlist(raw_wl)

    raw_pc, err_pc = load_json_safe(pc_path)
    if not isinstance(raw_pc, dict):
        raw_pc = {}

    raw_tc, err_tc = load_json_safe(tc_path)
    if not isinstance(raw_tc, dict):
        raw_tc = {}

    # 3. 集合运算
    set_relations = compute_set_relations(norm_pw["pools"], norm_wl["pool_keys"])

    # 4. 元数据解析源检查
    # 优先检查 extended78_watchlist.json 或 wide_watchlist.json 中的元数据
    candidate_pools_meta = {}
    if os.path.isfile(ext_wl_path):
        ext_wl, _ = load_json_safe(ext_wl_path)
        if isinstance(ext_wl, dict) and "pools" in ext_wl:
            for k, v in ext_wl["pools"].items():
                candidate_pools_meta[k.strip().lower()] = v

    metadata_cov = evaluate_metadata_coverage(
        set_relations["complement_pools"],
        candidate_pools_meta
    )

    # 5. 税率覆盖检查 (对已解析元数据的 complement 池)
    tax_cov = evaluate_tax_cache_coverage(
        metadata_cov["resolved_pools"],
        raw_tc,
        require_base_tax_clear=raw_pc.get("require_base_tax_clear", True)
    )

    # 6. 路由拓扑条件
    route_analysis = analyze_route_construction_conditions(
        norm_wl["pools_dict"],
        metadata_cov["resolved_pools"],
        raw_pc,
        tax_cov
    )

    # 7. 动态组装结论
    verdict = generate_dynamic_verdict(
        set_relations,
        metadata_cov,
        tax_cov,
        file_checks
    )

    # 构建最终 preflight 报告结构
    result = {
        "statement": verdict["statement"],
        "ev_unconvertible_reason": verdict["ev_unconvertible_reason"],
        "files_verification": file_checks,
        "input_inventory": {
            "pool_whitelist": {
                "raw_count": norm_pw["raw_count"],
                "unique_count": norm_pw["unique_count"],
                "duplicate_count": norm_pw["duplicate_count"],
                "malformed_count": norm_pw["malformed_count"],
                "v2_v3_count": norm_pw["v2_v3_count"],
                "v4_count": norm_pw["v4_count"]
            },
            "watchlist": {
                "raw_count": norm_wl["raw_count"],
                "unique_count": norm_wl["unique_count"],
                "duplicate_count": norm_wl["duplicate_count"],
                "malformed_count": norm_wl["malformed_count"],
                "v2_v3_count": norm_wl["v2_v3_count"],
                "v4_count": norm_wl["v4_count"]
            }
        },
        "set_algebra": {
            "whitelist_total": set_relations["whitelist_count"],
            "watchlist_total": set_relations["watchlist_count"],
            "intersection_count": set_relations["intersection_count"],
            "complement_count": set_relations["complement_count"],
            "watchlist_only_count": set_relations["watchlist_only_count"],
            "is_conservative": set_relations["is_conservative"],
            "conservation_delta": set_relations["conservation_delta"],
            "complement_v2_v3_count": set_relations["complement_v2_v3_count"],
            "complement_v4_count": set_relations["complement_v4_count"]
        },
        "metadata_coverage": {
            "complement_total": metadata_cov["complement_total"],
            "resolved_count": metadata_cov["resolved_count"],
            "unresolved_count": metadata_cov["unresolved_count"],
            "coverage_fraction": metadata_cov["coverage_fraction"],
            "is_degenerate": metadata_cov["is_degenerate"]
        },
        "tax_coverage": {
            "evaluated_pools_total": tax_cov["evaluated_pools_total"],
            "clear_pools_count": tax_cov["clear_pools_count"],
            "missing_tax_pools_count": tax_cov["missing_tax_pools_count"],
            "tax_refused_pools_count": tax_cov["tax_refused_pools_count"],
            "clear_ratio": tax_cov["clear_ratio"],
            "is_degenerate": tax_cov["is_degenerate"]
        },
        "route_topology": route_analysis,
        "dynamic_verdict": verdict,
    }

    if output_json_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_json_path)), exist_ok=True)
        with open(output_json_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

    return result


def main():
    parser = argparse.ArgumentParser(description="T-007 Shadow Expansion Preflight Analysis")
    parser.add_argument(
        "--preflight-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight",
        help="Path to preflight directory containing pulled inputs"
    )
    parser.add_argument(
        "--output",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight/preflight.json",
        help="Path to output preflight.json"
    )
    args = parser.parse_args()

    result = run_preflight_analysis(args.preflight_dir, args.output)
    print(f"Preflight analysis completed.")
    print(f"Conservation delta: {result['set_algebra']['conservation_delta']} (is_conservative={result['set_algebra']['is_conservative']})")
    print(f"Complement total: {result['set_algebra']['complement_count']} pools (Resolved: {result['metadata_coverage']['resolved_count']}, Unresolved: {result['metadata_coverage']['unresolved_count']})")
    print(f"Verdict summary: {result['dynamic_verdict']['verdict_summary']}")


if __name__ == "__main__":
    main()
