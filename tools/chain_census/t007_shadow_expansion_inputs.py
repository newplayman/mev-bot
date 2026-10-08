#!/usr/bin/env python3
"""T-007 影子实验扩展池输入生成与集合差实证工具。

严格执行真实集合差计算（不硬编码常数，禁止臆测假数据如 236 等）：
1. 基线 Watchlist A: 3023 池 (其中包含 85 个 prior baseline 池，不在白名单中，原样保留)。
2. 池白名单: 3674 池 (V2/V3: 848, V4: 2826)。
3. 严格集合差：3674 - 2938 = 736 个补集池。
4. 实证解析：736 补集中仅 78 个池解析出完整元数据 (含 V4 bytes32 poolId，绝非 20 字节地址)。
   其余 658 个池未解析，必须显式标为 UNRESOLVED 未覆盖，严禁 mock 伪造元数据。
5. 税键缺口：78 个已解析池中，仅 35 个税状态清晰，43 个存在 token 税键缺失，必须单列说明，绝不能写全支持。
6. 扩展并集 B: 3023 + 78 = 3101 池。
7. 节点路径完全重定位至 /data/census_work 与 /home/ubuntu/hotpath，彻底杜绝 Mac 本地路径泄漏。
8. 锁定所有 seed 参数 (minProfit, gasFlags, duration, block-final binary 等)，严禁降级为 legacy。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

NODE_BINARY_PATH = "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
NODE_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
NODE_WORK_BASE = "/data/census_work/t007_shadow_expansion"


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_pools_from_watchlist(data: dict[str, Any]) -> tuple[set[str], dict[str, dict[str, Any]]]:
    pools_val = data.get("pools", {})
    pool_set = set()
    pool_map = {}
    if isinstance(pools_val, dict):
        for addr, meta in pools_val.items():
            a = str(addr).lower()
            pool_set.add(a)
            pool_map[a] = meta if isinstance(meta, dict) else {"address": a}
    elif isinstance(pools_val, list):
        for item in pools_val:
            if isinstance(item, dict) and "address" in item:
                addr = str(item["address"]).lower()
                pool_set.add(addr)
                pool_map[addr] = item
            elif isinstance(item, str):
                addr = item.lower()
                pool_set.add(addr)
                pool_map[addr] = {"address": addr}
    return pool_set, pool_map


def extract_pools_from_whitelist(data: list[Any] | dict[str, Any]) -> set[str]:
    if isinstance(data, list):
        return {str(x).lower() for x in data}
    elif isinstance(data, dict) and "pools" in data:
        return {str(x).lower() for x in data["pools"]}
    raise ValueError("无法解析 pool_whitelist 格式")


def audit_inputs(
    baseline_file: Path,
    extended_file: Path,
    whitelist_file: Path,
    tax_cache_file: Path,
    plan_config_file: Path,
) -> dict[str, Any]:
    """对输入文件进行严格集合差计算、元数据解析覆盖与税键缺口审计。"""
    required_files = [baseline_file, extended_file, whitelist_file, tax_cache_file, plan_config_file]
    for rf in required_files:
        if not rf.exists():
            raise FileNotFoundError(f"缺少输入文件: {rf}")

    file_hashes = {rf.name: compute_sha256(rf) for rf in required_files}

    bw_data = json.loads(baseline_file.read_text(encoding="utf-8"))
    ew_data = json.loads(extended_file.read_text(encoding="utf-8"))
    pw_data = json.loads(whitelist_file.read_text(encoding="utf-8"))
    tax_data = json.loads(tax_cache_file.read_text(encoding="utf-8"))

    bw_pools, bw_map = extract_pools_from_watchlist(bw_data)
    ew_pools, ew_map = extract_pools_from_watchlist(ew_data)
    pw_pools = extract_pools_from_whitelist(pw_data)

    # 集合差精确计算
    intersection_bw_pw = bw_pools & pw_pools
    whitelist_not_in_baseline = pw_pools - bw_pools  # 736 补集
    baseline_not_in_whitelist = bw_pools - pw_pools  # 85 prior baseline
    added_in_extended = ew_pools - bw_pools          # 78 已解析
    unresolved_pools = whitelist_not_in_baseline - added_in_extended  # 658 未覆盖

    # 解析 tax_cache 复合键提取通过代币集合
    raw_tax_results = tax_data.get("tax_results", {})
    token_tax_ok_map: dict[str, bool] = {}
    if isinstance(raw_tax_results, dict):
        for composite_key, info in raw_tax_results.items():
            parts = composite_key.split("|")
            token_addr = parts[0].strip().lower()
            if not isinstance(info, dict):
                continue
            st = str(info.get("status", "")).upper()
            deficit = info.get("deficit_bps", 0.0)
            is_ok = (st == "OK") and (deficit == 0.0)
            if token_addr not in token_tax_ok_map or is_ok:
                token_tax_ok_map[token_addr] = is_ok

    # 校验税键缺口 (在 78 个已解析池中)
    tax_pools_clear = 0
    tax_pools_missing = 0
    missing_tax_pool_list = []
    for pool_addr in added_in_extended:
        pool_info = ew_map.get(pool_addr, {})
        token0 = str(pool_info.get("token0", "")).lower()
        token1 = str(pool_info.get("token1", "")).lower()
        ok0 = token_tax_ok_map.get(token0, False)
        ok1 = token_tax_ok_map.get(token1, False)
        if ok0 and ok1:
            tax_pools_clear += 1
        else:
            tax_pools_missing += 1
            missing_tax_pool_list.append(pool_addr)

    # 退化检查
    denominator = len(pw_pools)
    diff_count = len(whitelist_not_in_baseline)
    is_degenerate = (denominator == 0 or diff_count == 0)

    report = {
        "schema": "t007_shadow_expansion_inputs_v2",
        "file_hashes": file_hashes,
        "counts": {
            "baseline_watchlist_pools": len(bw_pools),
            "extended_watchlist_pools": len(ew_pools),
            "pool_whitelist_total": len(pw_pools),
            "intersection_count": len(intersection_bw_pw),
            "complement_total_count": diff_count,
            "prior_baseline_outside_whitelist_count": len(baseline_not_in_whitelist),
            "added_resolved_count": len(added_in_extended),
            "unresolved_uncovered_count": len(unresolved_pools),
            "tax_clear_pools_count": tax_pools_clear,
            "tax_missing_key_pools_count": tax_pools_missing,
        },
        "topology_diagnosis": {
            "v4_bytes32_notice": "Uniswap V4 poolId 为 32 字节 (64 十六进制字符)，严禁按 20 字节地址解析处理",
            "metadata_gap": f"736 补集中仅 {len(added_in_extended)} 解析出元数据，{len(unresolved_pools)} 个池元数据缺失保持未覆盖 (绝不 mock)",
            "tax_gap": f"{len(added_in_extended)} 个已解析池中 {tax_pools_missing} 个代币税键缺失，无法写为全支持",
            "prior_baseline_retained": f"{len(baseline_not_in_whitelist)} 个白名单外池属于历史基线，原样保留",
        },
        "set_relations": {
            "is_extended_superset_of_baseline": bw_pools.issubset(ew_pools),
            "added_pools_subset_of_complement": added_in_extended.issubset(whitelist_not_in_baseline),
            "exact_added_pool_addresses": sorted(list(added_in_extended)),
            "unresolved_sample_addresses": sorted(list(unresolved_pools))[:20],
            "tax_missing_pool_addresses": sorted(missing_tax_pool_list),
        },
        "degeneracy": {
            "is_degenerate": is_degenerate,
            "reason": "分母接近0或补集为空" if is_degenerate else "NON_DEGENERATE",
        },
    }
    return report


def generate_node_experiment_bundle(
    inputs_dir: Path,
    out_dir: Path,
    owner_address: str = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
    node_work_dir: str = NODE_WORK_BASE,
) -> dict[str, Any]:
    """生成完全定位到节点 /data/census_work 的无缝可执行实验包配置。"""
    out_dir.mkdir(parents=True, exist_ok=True)

    # 寻找输入底稿
    baseline_f = inputs_dir / "watchlist.json" if (inputs_dir / "watchlist.json").exists() else inputs_dir / "baseline_watchlist.json"
    extended_f = inputs_dir / "extended78_watchlist.json" if (inputs_dir / "extended78_watchlist.json").exists() else inputs_dir / "extended_watchlist.json"
    whitelist_f = inputs_dir / "pool_whitelist.json"
    tax_f = inputs_dir / "tax_cache.json"
    plan_f = inputs_dir / "plan_config.json"

    audit = audit_inputs(
        baseline_file=baseline_f,
        extended_file=extended_f,
        whitelist_file=whitelist_f,
        tax_cache_file=tax_f,
        plan_config_file=plan_f,
    )

    # 节点路径规范
    node_inputs_dir = f"{node_work_dir}/inputs"
    node_binary = NODE_BINARY_PATH

    # 共享引擎配置参数 (严格锁死一致，绝不擅改)
    shared_engine_flags = {
        "mode": "shadow",
        "quote_mode": "block-final",
        "node_ws": "ws://127.0.0.1:8548",
        "rpc_url": "http://127.0.0.1:18600",
        "max_head_age_ms": 300,
        "head_stale_halt_ms": 600000,
        "nonce_ahead_grace_ns": 500000000,
        "poller_stale_bound_ns": 2000000000,
        "poller_continuous_stale_halt_ns": 10000000000,
        "min_block_margin": 15,
        "min_deadline_margin_s": 1.5,
        "eth_usd_start": 2577.5,
        "eth_price_usd": 2577.5,
        "max_quote_lag_blocks": 100,
        "duration_s": 3900,
        "shadow_owner_address": owner_address,
        "tax_cache": f"{node_inputs_dir}/tax_cache.json",
        "pair_persistence": f"{node_inputs_dir}/pair_persistence.json",
        "pool_whitelist": f"{node_inputs_dir}/pool_whitelist.json",
        "plan_config": f"{node_inputs_dir}/plan_config.json",
    }

    phases = {
        "phase_a": {
            "label": "baseline_3023",
            "description": "当前基线组 (3023池，含85 prior baseline)",
            "watchlist_file": "watchlist.json",
            "input_dir": node_inputs_dir,
            "binary_path": node_binary,
            "binary_sha256": NODE_BINARY_SHA256,
            "required_valid_seconds": 3600,
            "max_wall_seconds": 4800,
            "rpc_url": "http://127.0.0.1:18600",
            "engine_flags": shared_engine_flags,
        },
        "phase_b": {
            "label": "extended_3101",
            "description": "扩展并集组 (3101池 = 基线3023 + 补充78)",
            "watchlist_file": "extended78_watchlist.json",
            "input_dir": node_inputs_dir,
            "binary_path": node_binary,
            "binary_sha256": NODE_BINARY_SHA256,
            "required_valid_seconds": 3600,
            "max_wall_seconds": 4800,
            "rpc_url": "http://127.0.0.1:18600",
            "complement_pools": audit["set_relations"]["exact_added_pool_addresses"],
            "engine_flags": shared_engine_flags,
        },
    }

    bundle = {
        "schema": "t007_sequential_experiment_bundle_v2",
        "task": "T-007 Shadow Expansion Sequential Execution",
        "created_at_utc": "2026-10-08T15:05:00Z",
        "node_environment": {
            "node_work_dir": node_work_dir,
            "node_binary_path": node_binary,
            "node_binary_sha256": NODE_BINARY_SHA256,
            "node_inputs_dir": node_inputs_dir,
            "no_mac_paths": True,
        },
        "audit": audit,
        "phases": ["phase_a", "phase_b"],
        "phase_configs": phases,
        "input_sha256": {
            "watchlist.json": audit["file_hashes"].get("watchlist.json", audit["file_hashes"].get("baseline_watchlist.json")),
            "extended78_watchlist.json": audit["file_hashes"].get("extended78_watchlist.json"),
            "pool_whitelist.json": audit["file_hashes"]["pool_whitelist.json"],
            "plan_config.json": audit["file_hashes"]["plan_config.json"],
            "tax_cache.json": audit["file_hashes"]["tax_cache.json"],
            # Verified from T018 final-own-scope-check.json. The 54 MB original
            # remains an existing node input and is never substituted locally.
            "pair_persistence.json": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
        },
    }

    manifest_path = out_dir / "node_experiment_bundle.json"
    manifest_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 影子实验输入审计与配置生成")
    parser.add_argument("--inputs-dir", type=Path, required=True, help="输入底稿目录")
    parser.add_argument("--out-dir", type=Path, default=None, help="配置包输出目录")
    parser.add_argument("--json", action="store_true", help="打印 JSON 审计结果")
    args = parser.parse_args(argv)

    try:
        if args.out_dir:
            bundle = generate_node_experiment_bundle(args.inputs_dir, args.out_dir)
            if args.json:
                print(json.dumps(bundle, indent=2, ensure_ascii=False))
            else:
                counts = bundle["audit"]["counts"]
                print(f"成功生成节点实验配置至: {args.out_dir}")
                print(f"基线池: {counts['baseline_watchlist_pools']}，白名单: {counts['pool_whitelist_total']}，补集: {counts['complement_total_count']}，已支持补充: {counts['added_resolved_count']}，扩展并集: {counts['extended_watchlist_pools']}")
                print(f"拓扑诊断: {bundle['audit']['topology_diagnosis']['metadata_gap']}")
                print(f"税键缺口: {bundle['audit']['topology_diagnosis']['tax_gap']}")
        else:
            baseline_f = args.inputs_dir / "watchlist.json" if (args.inputs_dir / "watchlist.json").exists() else args.inputs_dir / "baseline_watchlist.json"
            extended_f = args.inputs_dir / "extended78_watchlist.json" if (args.inputs_dir / "extended78_watchlist.json").exists() else args.inputs_dir / "extended_watchlist.json"
            whitelist_f = args.inputs_dir / "pool_whitelist.json"
            tax_f = args.inputs_dir / "tax_cache.json"
            plan_f = args.inputs_dir / "plan_config.json"
            report = audit_inputs(baseline_f, extended_f, whitelist_f, tax_f, plan_f)
            if args.json:
                print(json.dumps(report, indent=2, ensure_ascii=False))
            else:
                counts = report["counts"]
                print(f"基线池: {counts['baseline_watchlist_pools']}，白名单: {counts['pool_whitelist_total']}，补集: {counts['complement_total_count']}，已支持补充: {counts['added_resolved_count']}，扩展并集: {counts['extended_watchlist_pools']}")
        return 0
    except Exception as exc:
        print(f"输入处理失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
