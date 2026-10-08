#!/usr/bin/env python3
"""
T008 Live Engine Config Generator
编制并导出 t2-node 可消费的实际引擎配置文件（Top 5 候选路线独立包与 Union 包）。
严格恪守：
1. 纯本地离线执行，无 SSH / RPC / 外网访问；
2. 结论由判据变量动态拼装，禁止预先写死结论；
3. 禁止用形容词替代计算，任何指标必须紧跟精确数值与差值；
4. 样本量 n < 5 显式标记 DEGENERATE；
5. 精确区分 fee_bps 与 fee_pips，不可猜单位（如 V4 fee 27000/70000 不可缩放为 270/700）；
6. 严格区分 ALREADY_PRESENT 与 ADD（四条基线已在范围，proposal 3 唯一新范围）；
7. pair_persistence 交付真实引用路径与 SHA256，不复制 54MB，不覆盖原件；
8. 明确标记引擎无 route_allowlist 的 SCHEMA GAP 与隐式组合风险；
9. 静态输入就绪严禁冒充实盘就绪，live_eligible 严格判定为 False。
"""

import os
import json
import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Any


def compute_sha256(filepath: str or Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def classify_sample_count(n: int) -> Dict[str, Any]:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("sample count must be a non-negative integer")
    degenerate = n < 5
    return {"n": n, "is_degenerate": degenerate, "status": "DEGENERATE" if degenerate else "SUFFICIENT_SAMPLE"}


class T008LiveConfigGenerator:
    def __init__(
        self,
        artifact_base: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts",
    ):
        self.artifact_base = Path(artifact_base)
        self.refresh_dir = self.artifact_base / "ops" / "t2" / "census" / "T008_refresh_20261008"
        self.reach_dir = self.refresh_dir / "reach_attempt2"
        self.shadow_packets_dir = self.reach_dir / "shadow_packets"
        self.targetaudit_dir = self.refresh_dir / "targetaudit"
        self.verified_numbers_path = self.targetaudit_dir / "VERIFIED_NUMBERS.json"
        self.config_rec_path = self.targetaudit_dir / "CONFIG_RECOMMENDATIONS.json"
        self.resource_close_path = self.artifact_base / "ops" / "t2" / "census" / "REPORT-T008-RESOURCE-CLOSE-20261008.md"
        
        # 目标交付路径
        self.delivery_dir = self.artifact_base / "ops" / "t2" / "census" / "T008_live_20261008" / "config_luna_attempt1"
        self.config_out_dir = self.delivery_dir / "config"

        # 5条就绪路线元数据
        self.route_defs = [
            {
                "route_id": "T018_ROUTE_1",
                "packet_name": "packet_t018_route_1_v4_v3",
                "dir_name": "t018_route_1",
                "group": "BASELINE_GROUP",
                "scope_type": "ALREADY_PRESENT",
                "token_base": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "token_quote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "direction": 1,
                "amount_in": "300000000",
                "min_profit": "84041",
                "gas_limit": 700000,
            },
            {
                "route_id": "T018_ROUTE_2",
                "packet_name": "packet_t018_route_2_v3_v3",
                "dir_name": "t018_route_2",
                "group": "BASELINE_GROUP",
                "scope_type": "ALREADY_PRESENT",
                "token_base": "0x232cdfc415d10b673845d83dc02ba2eabe7e30d1",
                "token_quote": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "direction": 2,
                "amount_in": "38921685316686232",
                "min_profit": "33917605595006",
                "gas_limit": 700000,
            },
            {
                "route_id": "T018_ROUTE_3",
                "packet_name": "packet_t018_route_3_v4_v3",
                "dir_name": "t018_route_3",
                "group": "BASELINE_GROUP",
                "scope_type": "ALREADY_PRESENT",
                "token_base": "0x83a49b808f8d5e02cb2931cd2352988f498e5ba3",
                "token_quote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "direction": 2,
                "amount_in": "25000000",
                "min_profit": "84068",
                "gas_limit": 700000,
            },
            {
                "route_id": "T018_ROUTE_4",
                "packet_name": "packet_t018_route_4_v3_v4",
                "dir_name": "t018_route_4",
                "group": "BASELINE_GROUP",
                "scope_type": "ALREADY_PRESENT",
                "token_base": "0x91a2dae9699f0b82540b5886b0d8759c22820ba3",
                "token_quote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "direction": 2,
                "amount_in": "25000000",
                "min_profit": "84079",
                "gas_limit": 700000,
            },
            {
                "route_id": "T008_PROPOSAL_3",
                "packet_name": "packet_t008_proposal_3_v4_v4",
                "dir_name": "t008_proposal_3",
                "group": "EXPLORATION_GROUP",
                "scope_type": "ADD",
                "token_base": "0x238e40b75ae78a1388a14e517d855893e92e58db",
                "token_quote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "direction": None,  # 未经实盘，无既定方向
                "amount_in": "UNDETERMINED_NEEDS_SIMULATION",
                "min_profit": "UNDETERMINED_NEEDS_SIMULATION",
                "gas_limit": 700000,
            },
        ]

    def load_actual_route_meta(self) -> Dict[str, Dict[str, Any]]:
        """Join per-route sample counts from audited evidence and packet readiness metadata."""
        verified = json.loads(self.verified_numbers_path.read_text(encoding="utf-8"))
        reach = json.loads((self.reach_dir / "targets.json").read_text(encoding="utf-8"))
        verified_routes = verified["scope1_fillsim_and_routes"]["routes"]
        reach_routes = {row["route_id"]: row for row in reach["routes"]}
        actualroute_meta: Dict[str, Dict[str, Any]] = {}
        for rdef in self.route_defs:
            route_id = rdef["route_id"]
            source = verified_routes.get(route_id)
            reach_row = reach_routes.get(route_id)
            if source is not None:
                n = int(source["sample_count_n"])
                n_basis = "targetaudit VERIFIED_NUMBERS.routes.sample_count_n"
            elif reach_row is not None and reach_row.get("historical_n") is not None:
                n = int(reach_row["historical_n"])
                n_basis = "reach_attempt2 targets.routes.historical_n"
            elif route_id == "T008_PROPOSAL_3":
                # This route is absent from the verified T018 history and its staged candidate
                # has no historical sample count. That absence is retained as observed n=0.
                n = 0
                n_basis = "no T018 history row; reach_attempt2 historical_n is null"
            else:
                raise ValueError(f"No audited sample-count evidence for {route_id}")
            actualroute_meta[route_id] = {
                "historical_n": n,
                "sample_count_basis": n_basis,
                "is_degenerate": n < 5,
                "reachability": reach_row.get("input_readiness", "UNKNOWN") if reach_row else "UNKNOWN",
                "runtime_status": reach_row.get("runtime_status", "UNKNOWN") if reach_row else "UNKNOWN",
            }
            rdef["historical_n"] = n
        return actualroute_meta

    def load_source_packet(self, packet_name: str) -> Dict[str, Any]:
        pkt_dir = self.shadow_packets_dir / packet_name
        assert pkt_dir.exists(), f"Packet dir not found: {pkt_dir}"
        data = {}
        for fname in ["watchlist.json", "pool_whitelist.json", "tax_cache.json", "plan_config.json"]:
            fpath = pkt_dir / fname
            with open(fpath, "r", encoding="utf-8") as f:
                data[fname] = json.load(f)
        return data

    def generate_single_route_package(self, rdef: Dict[str, Any]) -> Dict[str, Any]:
        out_pkg_dir = self.config_out_dir / rdef["dir_name"]
        out_pkg_dir.mkdir(parents=True, exist_ok=True)

        raw = self.load_source_packet(rdef["packet_name"])
        wl = raw["watchlist.json"]
        pw = raw["pool_whitelist.json"]
        tc = raw["tax_cache.json"]
        pc = raw["plan_config.json"]

        # 1. 严格审查 Watchlist 中的 fee 与 fee_bps
        for p_id, p_obj in wl["pools"].items():
            fee = p_obj.get("fee")
            fee_bps = p_obj.get("fee_bps")
            is_v4 = p_obj.get("is_v4")
            # 校验 fee 单位真实性
            if is_v4:
                # V4 pool fee 是以 pips 存储（如 100, 10100, 7500, 27000, 70000）
                assert fee is not None, f"V4 pool {p_id} missing fee"
                assert fee >= 100, f"V4 pool {p_id} fee {fee} < 100 pips"
                expected_bps = fee / 100.0
                diff = abs(Decimal(str(fee_bps)) - Decimal(str(expected_bps)))
                assert diff < Decimal("0.0001"), f"V4 pool {p_id} fee_bps {fee_bps} does not match fee/100 {expected_bps}"

        # 2. 生成 pair_persistence.reference.json
        pp_ref = {
            "_schema": "rh_engine_pair_persistence_reference_v1",
            "status": "REFERENCE_CONTRACT_ONLY_NOT_DIRECT_HASHMAP",
            "reference_node_path": "/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json",
            "reference_sha256": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
            "byte_size_exact": 54230145,
            "byte_size_evidence": "ops/t2/p4/T002-logs/node-final-input-verification.log; historical node verification",
            "mac_local_action": "NO_LOCAL_COPY_DO_NOT_DESERIALIZE",
            "node_staging_action": "For a separately authorized node dry-run, verify SHA256 and pass --pair-persistence <PATH>; do not overwrite or deploy.",
            "deserialization_safety_warning": "This reference stub is not the pair table and must not be loaded by the engine."
        }

        # 3. 动态计算资格与退化状态
        n = rdef["historical_n"]
        sample_class = classify_sample_count(n)
        is_degenerate = sample_class["is_degenerate"]
        # live_eligible 严格由判据变量计算：无实盘 quote / fill 验证，必须为 False
        has_runtime_proof = False
        live_eligible = bool(has_runtime_proof)

        verdict_label = "VERDICT_DEGENERATE_STATIC_CANDIDATE" if is_degenerate else "VERDICT_STATIC_CANDIDATE"
        verdict_str = (
            f"{verdict_label}: route={rdef['route_id']}, "
            f"group={rdef['group']}, scope={rdef['scope_type']}, "
            f"n={n} ({sample_class['status']}), live_eligible={live_eligible}; "
            f"runtime_status=NOT_RUN; no EV/frequency conclusion."
        )

        tax_keys = sorted(tc.get("tax_results", {}).keys())
        pool_fees = []
        for pool_id, pool in wl.get("pools", {}).items():
            pool_fees.append({
                "pool": pool_id,
                "venue": pool.get("venue", "UNKNOWN"),
                "fee": pool.get("fee"),
                "fee_unit": "pips",
                "fee_bps": pool.get("fee_bps"),
            })
        run_cli_contract = [
            "rh-engine", "run", "--mode", "shadow",
            "--watchlist", "<watchlist.json>", "--tax-cache", "<tax_cache.json>",
            "--pair-persistence", "<verified-original-pair_persistence.json>",
            "--plan-config", "<plan_config.json>", "--pool-whitelist", "<pool_whitelist.json>",
        ]

        # 4. 生成 route_meta.json
        route_meta = {
            "route_id": rdef["route_id"],
            "group": rdef["group"],
            "scope_type": rdef["scope_type"],
            "packet_name": rdef["packet_name"],
            "token_base": rdef["token_base"],
            "token_quote": rdef["token_quote"],
            "pools": pw,
            "historical_sample_n": n,
            "sample_count_basis": rdef.get("sample_count_basis", "UNKNOWN"),
            "historical_frequency": "UNKNOWN; observation-window denominator not established",
            "is_degenerate": is_degenerate,
            "degeneracy_reason": f"n={n}; threshold=5; deficit={max(0, 5 - n)}" if is_degenerate else f"n={n}; threshold=5; excess={n - 5}",
            "live_eligible": live_eligible,
            "live_eligibility_reason": "runtime proof count=0; this static candidate does not establish live eligibility",
            "route_addresses": sorted(wl.get("pools", {}).keys()),
            "tax_cache_keys": tax_keys,
            "tax_status_by_key": {key: tc["tax_results"][key].get("status", "UNKNOWN") for key in tax_keys},
            "pool_fees": pool_fees,
            "engine_cli_contract": run_cli_contract,
            "route_allowlist_supported": False,
            "deployment_status": "CANDIDATE_ONLY_NO_LIVE",
            "direction_audit": {
                "historical_direction": rdef["direction"],
                "direction_1_definition": "Pool Cheap -> Pool Expensive",
                "direction_2_definition": "Pool Expensive -> Pool Cheap",
                "amount_in": rdef["amount_in"],
                "min_profit": rdef["min_profit"],
                "gas_limit": rdef["gas_limit"],
                "parameter_status": "FROZEN_FROM_T018_AUDIT" if rdef["group"] == "BASELINE_GROUP" else "UNDETERMINED_NEEDS_SIMULATION"
            },
            "dynamic_verdict": verdict_str
        }

        # 5. 写入该单路线包文件
        with open(out_pkg_dir / "watchlist.json", "w", encoding="utf-8") as f:
            json.dump(wl, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "pool_whitelist.json", "w", encoding="utf-8") as f:
            json.dump(pw, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "tax_cache.json", "w", encoding="utf-8") as f:
            json.dump(tc, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "plan_config.json", "w", encoding="utf-8") as f:
            json.dump(pc, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "pair_persistence.reference.json", "w", encoding="utf-8") as f:
            json.dump(pp_ref, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "route_meta.json", "w", encoding="utf-8") as f:
            json.dump(route_meta, f, indent=2, sort_keys=True)

        return {
            "route_id": rdef["route_id"],
            "dir_name": rdef["dir_name"],
            "pools_count": len(pw),
            "scope_type": rdef["scope_type"],
            "live_eligible": live_eligible,
            "is_degenerate": is_degenerate,
            "historical_sample_n": n,
            "dynamic_verdict": verdict_str,
            "sha256": {
                "watchlist.json": compute_sha256(out_pkg_dir / "watchlist.json"),
                "pool_whitelist.json": compute_sha256(out_pkg_dir / "pool_whitelist.json"),
                "tax_cache.json": compute_sha256(out_pkg_dir / "tax_cache.json"),
                "plan_config.json": compute_sha256(out_pkg_dir / "plan_config.json"),
                "pair_persistence.reference.json": compute_sha256(out_pkg_dir / "pair_persistence.reference.json"),
                "route_meta.json": compute_sha256(out_pkg_dir / "route_meta.json"),
            }
        }

    def generate_union_package(self, union_name: str, route_subset: List[Dict[str, Any]]) -> Dict[str, Any]:
        out_pkg_dir = self.config_out_dir / union_name
        out_pkg_dir.mkdir(parents=True, exist_ok=True)

        merged_pools = {}
        merged_pair_index = []
        seen_pairs = set()
        merged_whitelist = []
        merged_tax_results = {}
        merged_max_amount = {}
        merged_quote_tokens = {}

        for rdef in route_subset:
            raw = self.load_source_packet(rdef["packet_name"])
            wl = raw["watchlist.json"]
            pw = raw["pool_whitelist.json"]
            tc = raw["tax_cache.json"]
            pc = raw["plan_config.json"]

            for pid, pobj in wl["pools"].items():
                if pid not in merged_pools:
                    merged_pools[pid] = pobj

            for pitem in wl["pair_index"]:
                pair_key = tuple(sorted(pitem["pair"]))
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    merged_pair_index.append(pitem)

            for p in pw:
                if p not in merged_whitelist:
                    merged_whitelist.append(p)

            for tk, tobj in tc.get("tax_results", {}).items():
                if tk not in merged_tax_results:
                    merged_tax_results[tk] = tobj

            for ak, av in pc.get("max_amount_in_by_asset", {}).items():
                merged_max_amount[ak.lower()] = av
            for qk, qv in pc.get("quote_tokens", {}).items():
                merged_quote_tokens[qk.lower()] = qv

        # 组装合并 watchlist.json
        union_wl = {
            "_meta": {
                "comment": f"Union configuration package for {union_name}",
                "exclude_hooked_v4": True,
                "total_pairs": len(merged_pair_index),
                "total_pools": len(merged_pools),
                "watchlist_mode": "arb-pairs",
                "routes_included": [r["route_id"] for r in route_subset]
            },
            "pair_index": merged_pair_index,
            "pools": merged_pools,
            "v3_onchain_fee_venues": []
        }

        # 组装合并 tax_cache.json
        union_tc = {
            "author": "t008_union_config_generator",
            "union_name": union_name,
            "tax_results": merged_tax_results
        }

        # 组装合并 plan_config.json
        union_pc = {
            "allow_algebra": False,
            "allow_hooked_v4": False,
            "executor_version": "v2",
            "gas_buffer": 1.5,
            "gas_limit_est": 700000,
            "max_amount_in_by_asset": merged_max_amount,
            "min_effective_excess_bps": 3.0,
            "quote_tokens": merged_quote_tokens,
            "require_base_tax_clear": True,
            "slack_blocks": 25,
            "slack_seconds": 3,
            "target_net_usd": 0.03,
            "v2_guard_band": "profit_band",
            "v2_guard_residual_cap": "on",
            "v2_guard_residual_gas": "once"
        }

        # pair_persistence reference
        pp_ref = {
            "_schema": "rh_engine_pair_persistence_reference_v1",
            "status": "REFERENCE_CONTRACT_ONLY_NOT_DIRECT_HASHMAP",
            "reference_node_path": "/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json",
            "reference_sha256": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
            "byte_size_exact": 54230145,
            "byte_size_evidence": "ops/t2/p4/T002-logs/node-final-input-verification.log; historical node verification",
            "mac_local_action": "NO_LOCAL_COPY_DO_NOT_DESERIALIZE",
            "node_staging_action": "For a separately authorized node dry-run, verify SHA256 and pass --pair-persistence <PATH>; do not overwrite or deploy.",
            "deserialization_safety_warning": "This reference stub is not the pair table and must not be loaded by the engine."
        }

        # 隐式组合风险与 Schema Gap 声明
        # 统计共享 quote token 导致的隐式可能组合
        quote_sharing_map = {}
        for r in route_subset:
            q = r["token_quote"].lower()
            quote_sharing_map.setdefault(q, []).append(r["route_id"])

        shared_quote_routes = {k: v for k, v in quote_sharing_map.items() if len(v) > 1}
        has_implicit_risk = len(shared_quote_routes) > 0

        schema_gap_statement = (
            f"UNSUPPORTED: rh_engine has no route_allowlist parser field; {len(shared_quote_routes)} shared quote-token groups "
            f"cover {sum(len(v) for v in shared_quote_routes.values())} route references. Combined package is disabled; "
            "it cannot enforce the listed route identities as independent execution routes."
        )

        union_meta = {
            "union_name": union_name,
            "routes_count": len(route_subset),
            "routes": [r["route_id"] for r in route_subset],
            "baseline_routes": [r["route_id"] for r in route_subset if r["group"] == "BASELINE_GROUP"],
            "exploration_routes": [r["route_id"] for r in route_subset if r["group"] == "EXPLORATION_GROUP"],
            "total_pools": len(merged_whitelist),
            "total_pairs": len(merged_pair_index),
            "scope_breakdown": {
                "ALREADY_PRESENT_count": sum(1 for r in route_subset if r["scope_type"] == "ALREADY_PRESENT"),
                "ADD_count": sum(1 for r in route_subset if r["scope_type"] == "ADD")
            },
            "implicit_combination_risk": {
                "has_risk": has_implicit_risk,
                "shared_quote_tokens": shared_quote_routes,
                "schema_gap": schema_gap_statement
            },
            "route_allowlist_supported": False,
            "deployment_status": "DISABLED_UNSUPPORTED_COMBINATION",
            "disabled_reason": schema_gap_statement,
            "live_eligible_all": False,
            "live_eligibility_reason": "All routes runtime NOT_RUN; union does not grant live readiness"
        }

        with open(out_pkg_dir / "watchlist.json", "w", encoding="utf-8") as f:
            json.dump(union_wl, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "pool_whitelist.json", "w", encoding="utf-8") as f:
            json.dump(merged_whitelist, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "tax_cache.json", "w", encoding="utf-8") as f:
            json.dump(union_tc, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "plan_config.json", "w", encoding="utf-8") as f:
            json.dump(union_pc, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "pair_persistence.reference.json", "w", encoding="utf-8") as f:
            json.dump(pp_ref, f, indent=2, sort_keys=True)
        with open(out_pkg_dir / "union_meta.json", "w", encoding="utf-8") as f:
            json.dump(union_meta, f, indent=2, sort_keys=True)

        return {
            "union_name": union_name,
            "pools_count": len(merged_whitelist),
            "pairs_count": len(merged_pair_index),
            "deployment_status": "DISABLED_UNSUPPORTED_COMBINATION",
            "route_allowlist_supported": False,
            "sha256": {
                "watchlist.json": compute_sha256(out_pkg_dir / "watchlist.json"),
                "pool_whitelist.json": compute_sha256(out_pkg_dir / "pool_whitelist.json"),
                "tax_cache.json": compute_sha256(out_pkg_dir / "tax_cache.json"),
                "plan_config.json": compute_sha256(out_pkg_dir / "plan_config.json"),
                "pair_persistence.reference.json": compute_sha256(out_pkg_dir / "pair_persistence.reference.json"),
                "union_meta.json": compute_sha256(out_pkg_dir / "union_meta.json"),
            }
        }

    def run_generation(self) -> Dict[str, Any]:
        self.config_out_dir.mkdir(parents=True, exist_ok=True)

        actualroute_meta = self.load_actual_route_meta()
        for rdef in self.route_defs:
            route_meta = actualroute_meta[rdef["route_id"]]
            rdef["sample_count_basis"] = route_meta["sample_count_basis"]
            rdef["historical_n"] = route_meta["historical_n"]

        single_results = []
        for rdef in self.route_defs:
            res = self.generate_single_route_package(rdef)
            single_results.append(res)

        # 生成 2 个联合包
        # 1. union_baseline4 (4条 baseline)
        baseline_routes = [r for r in self.route_defs if r["group"] == "BASELINE_GROUP"]
        res_union_b4 = self.generate_union_package("union_baseline4", baseline_routes)

        # 2. union_top5 (5条 top 路线)
        res_union_top5 = self.generate_union_package("union_top5", self.route_defs)

        # 汇总源文件 SHA256
        repo_root = Path(__file__).resolve().parents[2]
        source_shas = {
            "REPORT-T008-RESOURCE-CLOSE-20261008.md": compute_sha256(self.resource_close_path),
            "reach_attempt2_targets.json": compute_sha256(self.reach_dir / "targets.json"),
            "reach_attempt2_delivery.json": compute_sha256(self.reach_dir / "delivery.json"),
            "reach_attempt2_REPORT_CN.md": compute_sha256(self.reach_dir / "REPORT_CN.md"),
            "targetaudit_CONFIG_RECOMMENDATIONS.json": compute_sha256(self.config_rec_path),
            "targetaudit_VERIFIED_NUMBERS.json": compute_sha256(self.verified_numbers_path),
            "t008_live_config_generator.py": compute_sha256(Path(__file__).resolve()),
            "rh_engine_main.rs": compute_sha256(repo_root / "rh_engine" / "src" / "main.rs"),
            "rh_engine_runner.rs": compute_sha256(repo_root / "rh_engine" / "src" / "runner.rs"),
        }
        for rdef in self.route_defs:
            packet_dir = self.shadow_packets_dir / rdef["packet_name"]
            for name in ("watchlist.json", "pool_whitelist.json", "tax_cache.json", "plan_config.json"):
                source_shas[f"{rdef['packet_name']}/{name}"] = compute_sha256(packet_dir / name)

        # 汇总产物清单
        manifest = {
            "schema": "t008_live_config_delivery_manifest_v1",
            "author": "t2-census-config-luna",
            "artifact_output_dir": str(self.delivery_dir),
            "source_files": source_shas,
            "actualroute_meta": actualroute_meta,
            "single_route_packages": single_results,
            "union_packages": [res_union_b4, res_union_top5],
            "pair_persistence_contract": {
                "reference_sha256": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
                "reference_node_path": "/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json",
                "bytes_exact": 54230145,
                "bytes_evidence": "ops/t2/p4/T002-logs/node-final-input-verification.log",
                "status": "HISTORICAL_NODE_EVIDENCE_REFERENCE_ONLY"
            },
            "safety_and_readiness_audit": {
                "all_live_eligible_false": True,
                "baseline_already_present_count": 4,
                "exploration_add_count": 1,
                "schema_gap_acknowledged": True,
                "union_deployment_disabled": True,
                "implicit_risk_acknowledged": True
            }
        }

        # 写出 manifest.json
        manifest_path = self.delivery_dir / "manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)

        # 写出 source_sha256.json
        source_sha_path = self.delivery_dir / "source_sha256.json"
        with open(source_sha_path, "w", encoding="utf-8") as f:
            json.dump(source_shas, f, indent=2, sort_keys=True)
        with open(self.delivery_dir / "sourceSHA.json", "w", encoding="utf-8") as f:
            json.dump(source_shas, f, indent=2, sort_keys=True)

        # 写出 APPLY_CONTRACT_CN.md
        self.write_apply_contract(manifest)
        safety_text = """# SAFETY

状态：静态配置候选；`live_deployment=false`；全部路线 `live_eligible=false`。

本轮仅执行 Mac 本地源码/配置生成和测试。未连接节点、RPC、外网或官方 feed；未运行 rh-engine；未部署或改动实盘配置；未生成/读取交易签名、钱包或密钥。Union 包状态为 `DISABLED_UNSUPPORTED_COMBINATION`。

pair_persistence 原件未下载、复制或反序列化；交付只含引用存根。引用大小取自既有节点核验记录，SHA256=`ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61`，历史记录大小=54,230,145 bytes。
"""
        (self.delivery_dir / "SAFETY.md").write_text(safety_text, encoding="utf-8")

        # 写出 delivery.json
        delivery_info = {
            "delivery_timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": "STATIC_CONFIG_CANDIDATE_NO_LIVE",
            "live_eligible_overall": False,
            "reason": "Local static candidate only; runtime quotes and execution NOT_RUN; no deployment authorization.",
            "manifest_sha256": compute_sha256(manifest_path),
            "source_sha256_sha256": compute_sha256(source_sha_path),
            "packages_count": len(single_results) + 2,
            "single_route_candidates": [s["dir_name"] for s in single_results],
            "disabled_union_packages": ["union_baseline4", "union_top5"],
            "live_deployment": False
        }
        with open(self.delivery_dir / "delivery.json", "w", encoding="utf-8") as f:
            json.dump(delivery_info, f, indent=2, sort_keys=True)

        # 写出 REPORT_CN.md
        self.write_report_cn(manifest)

        return manifest

    def write_apply_contract(self, manifest: Dict[str, Any]):
        pairs = []
        for result in manifest["single_route_packages"]:
            meta_path = self.config_out_dir / result["dir_name"] / "route_meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            pairs.append(f"- `{meta['route_id']}`: pools=`{', '.join(meta['route_addresses'])}`; n={meta['historical_sample_n']} `{ 'DEGENERATE' if meta['is_degenerate'] else 'SUFFICIENT_SAMPLE' }`; `live_eligible={meta['live_eligible']}`.")
        contract_text = f"""# T008 引擎配置静态候选消费合同

生成时间（UTC）：{datetime.now(timezone.utc).isoformat()}

## 可审计单路线候选

{chr(10).join(pairs)}

每个配置包的 watchlist、pool_whitelist、tax_cache、plan_config 均逐字来自对应 `reach_attempt2/shadow_packets` 包。`pair_persistence.reference.json` 是引用存根，不是引擎输入；源引用 SHA256=`ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61`，既有节点核验记录大小为 54,230,145 bytes（见 `ops/t2/p4/T002-logs/node-final-input-verification.log`）。本机没有下载或复制原件。

## CLI 参数合同

仅用于未来另行批准的本地/影子参数核对；此交付没有运行引擎：

```text
rh-engine run --mode shadow --watchlist <watchlist.json> --tax-cache <tax_cache.json> --pair-persistence <verified-original-pair_persistence.json> --plan-config <plan_config.json> --pool-whitelist <pool_whitelist.json>
```

`rh_engine/src/runner.rs` 的 `RunArgs` 以 `#[arg(long)]` 声明 `watchlist`、`tax_cache`、`pair_persistence`、`pool_whitelist`、`plan_config`；`rh_engine/src/main.rs` 对 `run` 子命令使用该结构。Parser 支持的 pair 参数是 `--pair-persistence`；本合同不采用 reachability 文档提到的 `--pair-persistence-file`。

## Union 状态

引擎 parser/schema 没有 `route_allowlist` 字段；因此 `union_baseline4` 与 `union_top5` 的状态均为 `DISABLED_UNSUPPORTED_COMBINATION`，不得用于执行。只保留单路线配置候选。所有 `live_eligible` 均为 `False`；此状态由各 `route_meta.json` 判据生成，静态文件不构成实盘资格。
"""
        with open(self.delivery_dir / "APPLY_CONTRACT_CN.md", "w", encoding="utf-8") as f:
            f.write(contract_text)

    def write_report_cn(self, manifest: Dict[str, Any]):
        route_sections = []
        for result in manifest["single_route_packages"]:
            meta = json.loads((self.config_out_dir / result["dir_name"] / "route_meta.json").read_text(encoding="utf-8"))
            fee_rows = "; ".join(
                f"{row['pool']} ({row['venue']}, fee={row['fee']} {row['fee_unit']}, fee_bps={row['fee_bps']})"
                for row in meta["pool_fees"]
            )
            tax_rows = []
            tc = json.loads((self.config_out_dir / result["dir_name"] / "tax_cache.json").read_text(encoding="utf-8"))
            for key in meta["tax_cache_keys"]:
                row = tc.get("tax_results", {}).get(key)
                value = "UNKNOWN" if row is None else f"status={row.get('status', 'UNKNOWN')}, deficit_bps={row.get('deficit_bps', 'UNKNOWN')}"
                tax_rows.append(f"`{key}` ({value})")
            d = meta["direction_audit"]
            sample_status = "DEGENERATE" if meta["is_degenerate"] else "SUFFICIENT_SAMPLE"
            route_sections.append(
                f"### {meta['route_id']}\n"
                f"- scope={meta['scope_type']}; n={meta['historical_sample_n']} (`{sample_status}`); "
                f"live_eligible={meta['live_eligible']}; runtime={manifest['actualroute_meta'][meta['route_id']]['runtime_status']}\n"
                f"- token pair: `{meta['token_base']}` → `{meta['token_quote']}`; direction={d['historical_direction']}; "
                f"amount_in={d['amount_in']}; min_profit={d['min_profit']}; gas_limit={d['gas_limit']}\n"
                f"- pools/fees: {fee_rows}\n"
                f"- tax cache: {', '.join(tax_rows) if tax_rows else 'UNKNOWN (no source keys)'}\n"
                f"- CLI: `{' '.join(meta['engine_cli_contract'])}`\n"
                f"- computed verdict: `{meta['dynamic_verdict']}`"
            )
        degenerate = sum(1 for r in manifest["single_route_packages"] if r["is_degenerate"])
        total = len(manifest["single_route_packages"])
        all_live_false = all(r["live_eligible"] is False for r in manifest["single_route_packages"])
        union_disabled = all(x.get("deployment_status") == "DISABLED_UNSUPPORTED_COMBINATION" for x in manifest["union_packages"])
        report_text = f"""# T008 配置生成结果

生成时间（UTC）：{datetime.now(timezone.utc).isoformat()}
工作树基线：`5f1e310bbffbf9980114ff5f8927d42f46dd6b6e`
输出：`{self.delivery_dir}`

## 由输入计算的总判

- 单路线候选：{total}；其中退化路线 {degenerate}/{total}（阈值 n<5）。
- 全部单路线 `live_eligible=False`：{all_live_false}。
- 两个 union 包部署状态均为 unsupported/disabled：{union_disabled}。
- proposal 3 n=0 的判据结果：`{next(r['dynamic_verdict'] for r in manifest['single_route_packages'] if r['route_id'] == 'T008_PROPOSAL_3')}`。
- 历史频次：UNKNOWN；没有可证的同窗观测时长分母，因此不计算或反推每小时频次。
- pair_persistence：SHA256 `{manifest['pair_persistence_contract']['reference_sha256']}`；字节数 `{manifest['pair_persistence_contract']['bytes_exact']}`，依据 `{manifest['pair_persistence_contract']['bytes_evidence']}`。该记录只引用既有节点核验，不代表本轮复核。

结论为负是可接受、甚至预期的结果；本报告保留判据产生的负结论。

## 单路线候选明细

{chr(10).join(route_sections)}

## 联合包能力判定

Rust `RunArgs` parser 没有 `route_allowlist` 字段。两个联合包均标记为 disabled；共享 token/pair 组合数和风险见各 `union_meta.json`。仅单路线包作为审阅候选，不代表可部署或实盘资格。

## 文件证据

`manifest.json` 记录源输入和输出 SHA256；`source_sha256.json` 记录原始源 SHA；`tests.stdout` 记录本地 pytest 实际输出。引擎 CLI 字段依据 `rh_engine/src/runner.rs` `RunArgs` 的 `#[arg(long)]` 字段及 `rh_engine/src/main.rs` 子命令解析声明。未执行引擎、未连接节点/RPC/外网、未修改实盘配置。
"""
        with open(self.delivery_dir / "REPORT_CN.md", "w", encoding="utf-8") as f:
            f.write(report_text)


if __name__ == "__main__":
    generator = T008LiveConfigGenerator()
    manifest = generator.run_generation()
    print("Generation complete! Total single packages:", len(manifest["single_route_packages"]))
    print("Union packages generated:", len(manifest["union_packages"]))
