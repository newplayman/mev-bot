#!/usr/bin/env python3
"""T-007 影子实验扩展池输入生成与集合差校验工具。

严格执行真实集合差计算（不硬编码常数），锁定基线与扩展配置参数一致性，
标明未解析池原因，生成可复审的实验包描述。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_pools_from_watchlist(data: dict[str, Any]) -> tuple[set[str], dict[str, dict[str, Any]]]:
    pools_list = data.get("pools", [])
    pool_set = set()
    pool_map = {}
    for item in pools_list:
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


def audit_inputs(inputs_dir: Path) -> dict[str, Any]:
    """对输入目录进行严格的集合差计算与一致性核验。"""
    baseline_file = inputs_dir / "baseline_watchlist.json"
    extended_file = inputs_dir / "extended_watchlist.json"
    whitelist_file = inputs_dir / "pool_whitelist.json"
    tax_cache_file = inputs_dir / "tax_cache.json"
    pair_persistence_file = inputs_dir / "pair_persistence.json"
    plan_config_file = inputs_dir / "plan_config.json"

    required_files = [
        baseline_file, extended_file, whitelist_file,
        tax_cache_file, pair_persistence_file, plan_config_file
    ]
    for rf in required_files:
        if not rf.exists():
            raise FileNotFoundError(f"缺少输入文件: {rf}")

    file_hashes = {rf.name: compute_sha256(rf) for rf in required_files}

    bw_data = json.loads(baseline_file.read_text(encoding="utf-8"))
    ew_data = json.loads(extended_file.read_text(encoding="utf-8"))
    pw_data = json.loads(whitelist_file.read_text(encoding="utf-8"))

    bw_pools, bw_map = extract_pools_from_watchlist(bw_data)
    ew_pools, ew_map = extract_pools_from_watchlist(ew_data)
    pw_pools = extract_pools_from_whitelist(pw_data)

    # 动态集合差计算
    intersection_bw_pw = bw_pools & pw_pools
    whitelist_not_in_baseline = pw_pools - bw_pools
    baseline_not_in_whitelist = bw_pools - pw_pools
    added_in_extended = ew_pools - bw_pools
    unresolved_pools = whitelist_not_in_baseline - added_in_extended

    # 退化判据检查
    denominator = len(pw_pools)
    diff_count = len(whitelist_not_in_baseline)
    is_degenerate = denominator == 0 or diff_count == 0

    report = {
        "schema": "t007_shadow_expansion_inputs_v1",
        "inputs_dir": str(inputs_dir.resolve()),
        "file_hashes": file_hashes,
        "counts": {
            "baseline_watchlist_pools": len(bw_pools),
            "extended_watchlist_pools": len(ew_pools),
            "pool_whitelist_total": len(pw_pools),
            "intersection_count": len(intersection_bw_pw),
            "whitelist_not_in_baseline_count": diff_count,
            "baseline_not_in_whitelist_count": len(baseline_not_in_whitelist),
            "added_resolved_count": len(added_in_extended),
            "unresolved_missing_count": len(unresolved_pools),
        },
        "set_relations": {
            "is_extended_superset_of_baseline": bw_pools.issubset(ew_pools),
            "added_pools_subset_of_whitelist_diff": added_in_extended.issubset(whitelist_not_in_baseline),
            "exact_added_pool_addresses": sorted(list(added_in_extended)),
            "unresolved_sample_addresses": sorted(list(unresolved_pools))[:20],
        },
        "degeneracy": {
            "is_degenerate": is_degenerate,
            "reason": "分母接近0或差集为空" if is_degenerate else "NON_DEGENERATE",
        },
    }
    return report


def generate_experiment_configs(inputs_dir: Path, out_dir: Path, owner_address: str = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d") -> dict[str, Any]:
    """生成 Phase A (基线) 与 Phase B (扩展并集) 的实验参数包。"""
    audit = audit_inputs(inputs_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 锁定所有共享参数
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
        "tax_cache": str((inputs_dir / "tax_cache.json").resolve()),
        "pair_persistence": str((inputs_dir / "pair_persistence.json").resolve()),
        "pool_whitelist": str((inputs_dir / "pool_whitelist.json").resolve()),
        "plan_config": str((inputs_dir / "plan_config.json").resolve()),
    }

    # 固定的 9c6884f0 系 block-final 二进制信息
    block_final_binary = {
        "binary_sha256": "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab",
        "source_git_sha": "9c6884f0f1c923ffa84c197da8913b9856125939",
        "branch": "r20/rust-p4-blockfinal-t018-broadfilter",
        "node_path": "/home/ubuntu/hotpath/t018_shadow_1ba20f331c22/block-final-binary",
    }

    phases = {
        "phase_a_baseline": {
            "label": "baseline",
            "description": "当前 watchlist 基线组 (3023池)",
            "watchlist": str((inputs_dir / "baseline_watchlist.json").resolve()),
            "watchlist_sha256": audit["file_hashes"]["baseline_watchlist.json"],
            "expected_pools_count": audit["counts"]["baseline_watchlist_pools"],
            "binary": block_final_binary,
            "engine_flags": {**shared_engine_flags, "watchlist": str((inputs_dir / "baseline_watchlist.json").resolve())},
            "required_valid_seconds": 3600,
            "max_wall_seconds": 4800,
        },
        "phase_b_extended": {
            "label": "extended",
            "description": "扩展池基线并集扩大组 (3101池 = 基线3023 + 补充78)",
            "watchlist": str((inputs_dir / "extended_watchlist.json").resolve()),
            "watchlist_sha256": audit["file_hashes"]["extended_watchlist.json"],
            "expected_pools_count": audit["counts"]["extended_watchlist_pools"],
            "binary": block_final_binary,
            "engine_flags": {**shared_engine_flags, "watchlist": str((inputs_dir / "extended_watchlist.json").resolve())},
            "required_valid_seconds": 3600,
            "max_wall_seconds": 4800,
            "complement_pools": audit["set_relations"]["exact_added_pool_addresses"],
        },
    }

    bundle = {
        "schema": "t007_sequential_experiment_bundle_v1",
        "audit": audit,
        "shared_flags": shared_engine_flags,
        "sequential_phases": ["phase_a_baseline", "phase_b_extended"],
        "phases": phases,
    }

    bundle_path = out_dir / "bundle_manifest.json"
    bundle_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 影子实验输入审计与配置生成")
    parser.add_argument("--inputs-dir", type=Path, required=True, help="输入底稿目录")
    parser.add_argument("--out-dir", type=Path, default=None, help="配置包输出目录")
    parser.add_argument("--json", action="store_true", help="打印 JSON 审计结果")
    args = parser.parse_args(argv)

    try:
        if args.out_dir:
            bundle = generate_experiment_configs(args.inputs_dir, args.out_dir)
            if args.json:
                print(json.dumps(bundle, indent=2, ensure_ascii=False))
            else:
                counts = bundle["audit"]["counts"]
                print(f"成功生成实验包至: {args.out_dir}")
                print(f"基线池: {counts['baseline_watchlist_pools']}，白名单: {counts['pool_whitelist_total']}，差集: {counts['whitelist_not_in_baseline_count']}，已支持补充: {counts['added_resolved_count']}，扩展并集池: {counts['extended_watchlist_pools']}")
        else:
            report = audit_inputs(args.inputs_dir)
            if args.json:
                print(json.dumps(report, indent=2, ensure_ascii=False))
            else:
                counts = report["counts"]
                print(f"基线池: {counts['baseline_watchlist_pools']}，白名单: {counts['pool_whitelist_total']}，差集: {counts['whitelist_not_in_baseline_count']}，已支持补充: {counts['added_resolved_count']}，扩展并集池: {counts['extended_watchlist_pools']}")
        return 0
    except Exception as exc:
        print(f"输入处理失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
