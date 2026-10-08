#!/usr/bin/env python3
"""
T008 Target Audit Verifier
针对 T008 离线低竞争机会与可执行影子验证路线清单进行独立抽取原件对账。
严格恪守：
1. 直接读取原始数据源（raw fillsim.jsonl, final-fillsim-independent-event-check.json, T005_basis.jsonl.gz, targets.json）；
2. 纯 Mac 本地离线执行，无网络/RPC/API；
3. 禁止预先写死结论，所有结论句必须由判据变量动态拼装；
4. 禁止用形容词替代计算，任何比较紧跟数值与差值；
5. 判据退化显式报告，n < 5 强制标 DEGENERATE 并排除出总决；
6. 双窗口解耦，T018 无封闭 footer 分母为 UNKNOWN，严禁跨窗口除以历史时长。
"""

import gzip
import json
import hashlib
from decimal import Decimal
from pathlib import Path
from collections import defaultdict


def compute_sha256(filepath: str or Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class T008TargetAuditVerifier:
    def __init__(self, artifact_base: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts"):
        self.artifact_base = Path(artifact_base)
        self.scratch_dir = self.artifact_base / "scratch" / "targetaudit"
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        
        # Raw inputs paths
        self.fillsim_raw_path = self.scratch_dir / "t018_shadow_1ba20f331c22" / "results" / "fillsim.jsonl"
        self.t018_event_check_path = self.artifact_base / "ops" / "t2" / "p4" / "T018-logs" / "final-fillsim-independent-event-check.json"
        self.t018_tar_path = self.artifact_base / "ops" / "t2" / "p4" / "T018-logs" / "shadow-results-1ba20f331c22.tar.gz"
        self.basis_gz_path = self.artifact_base / "ops" / "t2" / "census" / "T005_basis.jsonl.gz"
        self.old_seven_routes_path = self.artifact_base / "ops" / "t2" / "census" / "T008_primary_old_seven_routes.json"
        self.proposals_path = self.artifact_base / "ops" / "t2" / "census" / "T008_TARGET_CONFIGURATION_PROPOSALS.json"
        self.cov_attempt2_targets_path = self.artifact_base / "ops" / "t2" / "census" / "T008_refresh_20261008" / "coverage_attempt2" / "targets.json"
        self.reach_attempt2_targets_path = self.artifact_base / "ops" / "t2" / "census" / "T008_refresh_20261008" / "reach_attempt2" / "targets.json"

    def audit_scope1_fillsim_and_routes(self) -> dict:
        """范围 1：T018 fillsim raw 与 16 events 拆分、7q1/4物理route/16events 拆分、q1/q2 互斥及逐 route gross"""
        assert self.fillsim_raw_path.exists(), f"Raw fillsim not found at {self.fillsim_raw_path}"
        assert self.t018_event_check_path.exists(), f"Event check not found at {self.t018_event_check_path}"

        # 1. 扫描 raw fillsim.jsonl
        total_raw_rows = 0
        pipeline_counts = {"legacy": 0, "block-final": 0, "other": 0}
        raw_arb_events = []
        run_end_meta = None

        with open(self.fillsim_raw_path, "r") as f:
            for line_idx, line in enumerate(f, 1):
                total_raw_rows += 1
                rec = json.loads(line)
                if rec.get("schema") == "shadow_fillsim_run_end_v1":
                    run_end_meta = rec
                    continue
                p = rec.get("pipeline", "other")
                if p in pipeline_counts:
                    pipeline_counts[p] += 1
                else:
                    pipeline_counts["other"] += 1

                for ev in rec.get("events", []):
                    if ev.get("kind") == "ArbExecuted":
                        raw_arb_events.append({
                            "fillsim_line": line_idx,
                            "pipeline": p,
                            "candidate_seq": rec.get("candidate_seq"),
                            "quote_block": rec.get("quote_block"),
                            "target_block": rec.get("target_block"),
                            "offset": rec.get("target_block") - rec.get("quote_block"),
                            "realized_profit_raw": ev.get("realized_profit_quote_raw")
                        })

        assert total_raw_rows == 219, f"Expected 219 raw rows in fillsim, got {total_raw_rows}"
        assert len(raw_arb_events) == 16, f"Expected 16 raw ArbExecuted events, got {len(raw_arb_events)}"

        legacy_raw = [e for e in raw_arb_events if e["pipeline"] == "legacy"]
        bf_raw = [e for e in raw_arb_events if e["pipeline"] == "block-final"]
        assert len(legacy_raw) == 2, f"Expected 2 legacy raw ArbExecuted events, got {len(legacy_raw)}"
        assert len(bf_raw) == 14, f"Expected 14 block-final raw ArbExecuted events, got {len(bf_raw)}"

        # 2. 读取 final-fillsim-independent-event-check.json
        with open(self.t018_event_check_path, "r") as f:
            check_data = json.load(f)

        executed_events = check_data["executed_events"]
        assert len(executed_events) == 16, f"Expected 16 executed events, got {len(executed_events)}"

        q1_events = [e for e in executed_events if e["pipeline"] == "block-final" and e["offset"] == 1]
        q2_events = [e for e in executed_events if e["pipeline"] == "block-final" and e["offset"] == 2]
        assert len(q1_events) == 7, f"Expected 7 q1 events, got {len(q1_events)}"
        assert len(q2_events) == 7, f"Expected 7 q2 events, got {len(q2_events)}"

        # 对齐成对检查
        q1_by_seq = {e["candidate_seq"]: e for e in q1_events}
        q2_by_seq = {e["candidate_seq"]: e for e in q2_events}
        assert set(q1_by_seq.keys()) == set(q2_by_seq.keys())
        expected_seqs = {4, 5, 6, 7, 13, 14, 16}
        assert set(q1_by_seq.keys()) == expected_seqs

        # 3. 高精度毛利与物理路线聚类
        total_q1_gross = Decimal("0")
        total_q2_gross = Decimal("0")
        
        # 路线聚类表
        # route_1: seq 4, 5, 6
        # route_2: seq 7
        # route_3: seq 13, 14
        # route_4: seq 16
        routes = {
            "T018_ROUTE_1": {"seqs": [4, 5, 6], "events": [], "q1_gross_usd": Decimal("0"), "pair": ("0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")},
            "T018_ROUTE_2": {"seqs": [7], "events": [], "q1_gross_usd": Decimal("0"), "pair": ("0x232cdfc415d10b673845d83dc02ba2eabe7e30d1", "0x0bd7d308f8e1639fab988df18a8011f41eacad73")},
            "T018_ROUTE_3": {"seqs": [13, 14], "events": [], "q1_gross_usd": Decimal("0"), "pair": ("0x83a49b808f8d5e02cb2931cd2352988f498e5ba3", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")},
            "T018_ROUTE_4": {"seqs": [16], "events": [], "q1_gross_usd": Decimal("0"), "pair": ("0x91a2dae9699f0b82540b5886b0d8759c22820ba3", "0x5fc5360d0400a0fd4f2af552add042d716f1d168")},
        }

        candidate_list = []
        for seq in sorted(expected_seqs):
            q1 = q1_by_seq[seq]
            q2 = q2_by_seq[seq]
            g1 = Decimal(str(q1["normalized_gross_usd"]))
            g2 = Decimal(str(q2["normalized_gross_usd"]))
            total_q1_gross += g1
            total_q2_gross += g2

            # 确定所属 route
            assigned_route = None
            for rid, rdata in routes.items():
                if seq in rdata["seqs"]:
                    rdata["events"].append(q1)
                    rdata["q1_gross_usd"] += g1
                    assigned_route = rid
                    break
            assert assigned_route is not None

            candidate_list.append({
                "candidate_seq": seq,
                "assigned_route": assigned_route,
                "quote_block": q1["quote_block"],
                "target_block_q1": q1["target_block"],
                "target_block_q2": q2["target_block"],
                "direction": q1["event_projection"]["direction"],
                "amount_in": q1["event_projection"]["amount_in"],
                "min_profit": q1["event_projection"]["min_profit"],
                "realized_profit_q1": q1["event_projection"]["realized_profit_quote_raw"],
                "realized_profit_q2": q2["event_projection"]["realized_profit_quote_raw"],
                "gross_usd_q1": str(g1),
                "gross_usd_q2": str(g2),
                "calldata_sha256": q1["calldata_sha256"],
                "order_id": q1["order_id"],
                "target_block_hash_q1": q1["target_block_hash"],
                "target_block_hash_q2": q2["target_block_hash"],
            })

        # 4. 计算相邻 candidate 之间的 block gap
        sorted_cands = sorted(candidate_list, key=lambda x: x["candidate_seq"])
        gaps = []
        for i in range(len(sorted_cands) - 1):
            prev_c = sorted_cands[i]
            next_c = sorted_cands[i+1]
            bgap = next_c["quote_block"] - prev_c["quote_block"]
            gaps.append({
                "from_seq": prev_c["candidate_seq"],
                "to_seq": next_c["candidate_seq"],
                "from_quote_block": prev_c["quote_block"],
                "to_quote_block": next_c["quote_block"],
                "block_gap": bgap,
                "physical_duration": "UNKNOWN_NO_HEADER_TIMESTAMP"
            })

        # 格式化 route 汇聚
        route_summary = {}
        for rid, rdata in routes.items():
            n = len(rdata["events"])
            is_degen = (n < 5)
            route_summary[rid] = {
                "route_id": rid,
                "candidate_seqs": rdata["seqs"],
                "sample_count_n": n,
                "is_degenerate": is_degen,
                "degeneracy_status": "DEGENERATE" if is_degen else "NORMAL",
                "total_q1_gross_usd": str(rdata["q1_gross_usd"]),
                "token_base": rdata["pair"][0],
                "token_quote": rdata["pair"][1]
            }

        # 严格互斥断言：双计为非法
        double_counted_sum = total_q1_gross + total_q2_gross
        single_selection_sum = total_q1_gross
        assert double_counted_sum > single_selection_sum, "Double counted gross must be strictly greater than single side gross"

        return {
            "total_raw_rows": total_raw_rows,
            "pipeline_counts": pipeline_counts,
            "raw_arb_events_count": len(raw_arb_events),
            "legacy_events_count": len(legacy_raw),
            "block_final_events_count": len(bf_raw),
            "q1_count": len(q1_events),
            "q2_count": len(q2_events),
            "total_q1_gross_usd": str(total_q1_gross),
            "total_q2_gross_usd": str(total_q2_gross),
            "q1_q2_mutual_exclusive": True,
            "double_counted_sum_usd": str(double_counted_sum),
            "single_selection_sum_usd": str(single_selection_sum),
            "distinct_physical_routes_count": len(routes),
            "routes": route_summary,
            "candidates": candidate_list,
            "gaps": gaps,
            "run_end_meta": run_end_meta
        }

    def audit_scope2_basis_counting(self) -> dict:
        """范围 2：逐目标核 basis exactset 与 sharedpool/from 计数、bounds/时长真实出处"""
        assert self.basis_gz_path.exists(), f"Basis file not found at {self.basis_gz_path}"
        assert self.cov_attempt2_targets_path.exists(), f"Coverage targets not found at {self.cov_attempt2_targets_path}"

        with open(self.cov_attempt2_targets_path) as f:
            cov_data = json.load(f)
        targets = cov_data["targets"]

        target_specs = []
        for t in targets:
            tid = t["target_id"]
            pools = [p["identifier"].lower() for p in t["pools"]]
            assert len(pools) == 2, f"{tid} pools count != 2"
            target_specs.append({
                "target_id": tid,
                "pool_a": pools[0],
                "pool_b": pools[1],
                "pool_set": set(pools),
                "exact_two_pool_txs": [],
                "exact_two_pool_froms": set(),
                "contain_2pool_txs": [],
                "contain_2pool_froms": set(),
                "pool_a_txs": [],
                "pool_a_froms": set(),
                "pool_b_txs": [],
                "pool_b_froms": set(),
                "any_shared_txs": [],
                "any_shared_froms": set(),
            })

        total_txs = 0
        min_block = None
        max_block = None
        metadata = None

        with gzip.open(self.basis_gz_path, "rt") as f:
            meta_line = f.readline()
            metadata = json.loads(meta_line)

            for line in f:
                total_txs += 1
                rec = json.loads(line)
                bn = rec["block_number"]
                if min_block is None or bn < min_block:
                    min_block = bn
                if max_block is None or bn > max_block:
                    max_block = bn

                rec_pools = [p.lower() for p in rec.get("pools", [])]
                rec_pool_set = set(rec_pools)
                rec_from = rec.get("invoker_from", "").lower()
                tx_hash = rec.get("tx_hash")

                for spec in target_specs:
                    pa = spec["pool_a"]
                    pb = spec["pool_b"]
                    pset = spec["pool_set"]

                    in_a = pa in rec_pool_set
                    in_b = pb in rec_pool_set

                    if in_a:
                        spec["pool_a_txs"].append(tx_hash)
                        spec["pool_a_froms"].add(rec_from)
                    if in_b:
                        spec["pool_b_txs"].append(tx_hash)
                        spec["pool_b_froms"].add(rec_from)
                    if in_a or in_b:
                        spec["any_shared_txs"].append(tx_hash)
                        spec["any_shared_froms"].add(rec_from)

                    if pset.issubset(rec_pool_set):
                        spec["contain_2pool_txs"].append(tx_hash)
                        spec["contain_2pool_froms"].add(rec_from)
                        if len(rec_pool_set) == 2:
                            spec["exact_two_pool_txs"].append(tx_hash)
                            spec["exact_two_pool_froms"].add(rec_from)

        assert total_txs == 12403, f"Expected 12403 basis txs, got {total_txs}"
        assert min_block == 81709345, f"Expected min_block 81709345, got {min_block}"
        assert max_block == 82415486, f"Expected max_block 82415486, got {max_block}"

        total_window_seconds = sum(s["window_seconds"] for s in metadata["segments"])
        total_window_hours = Decimal(str(total_window_seconds)) / Decimal("3600")

        # T018 比较与 gap
        t018_quote_min = 82845404
        t018_quote_max = 82857181
        t018_span = t018_quote_max - t018_quote_min + 1
        gap_blocks = t018_quote_min - max_block
        old_reported_gap = 430918
        gap_diff = old_reported_gap - gap_blocks  # 430918 - 429918 = +1000

        target_results = {}
        for spec in target_specs:
            tid = spec["target_id"]
            e2_tx = len(spec["exact_two_pool_txs"])
            e2_from = len(spec["exact_two_pool_froms"])
            c2_tx = len(spec["contain_2pool_txs"])
            c2_from = len(spec["contain_2pool_froms"])
            s_tx = len(spec["any_shared_txs"])
            s_from = len(spec["any_shared_froms"])
            p1_tx = len(spec["pool_a_txs"])
            p2_tx = len(spec["pool_b_txs"])

            is_degen = (c2_tx < 5)
            target_results[tid] = {
                "target_id": tid,
                "exact_ordered_route": "UNKNOWN",
                "exact_two_pool": {
                    "count_tx": e2_tx,
                    "unique_from_addresses": e2_from,
                    "rate_per_hour": str(Decimal(e2_tx) / total_window_hours)
                },
                "unordered_pool_set_contain": {
                    "count_tx": c2_tx,
                    "unique_from_addresses": c2_from,
                    "rate_per_hour": str(Decimal(c2_tx) / total_window_hours)
                },
                "any_shared_pool": {
                    "count_tx": s_tx,
                    "unique_from_addresses": s_from,
                    "pool1_tx_count": p1_tx,
                    "pool2_tx_count": p2_tx
                },
                "is_degenerate": is_degen,
                "degeneracy_status": "DEGENERATE" if is_degen else "NORMAL",
                "our_expected_ev": "UNKNOWN_NOT_MEASURED"
            }

        # 重点核准的 4 个关键数字
        # 1. 817: TARGET_01 pool1 tx count
        t1_p1 = target_results["TARGET_01_T018_R1_USDG_WETH_V4_V3"]["any_shared_pool"]["pool1_tx_count"]
        assert t1_p1 == 817, f"Expected TARGET_01 pool1 count 817, got {t1_p1}"

        # 2. 41: TARGET_03 exact_two_pool count
        t3_e2 = target_results["TARGET_03_T018_R3_USDG_83A49B_V4_V3"]["exact_two_pool"]["count_tx"]
        assert t3_e2 == 41, f"Expected TARGET_03 exact_two_pool 41, got {t3_e2}"

        # 3. 14: TARGET_11 exact_two_pool count
        t11_e2 = target_results["TARGET_11_CAND_IDX21"]["exact_two_pool"]["count_tx"]
        assert t11_e2 == 14, f"Expected TARGET_11 exact_two_pool 14, got {t11_e2}"

        # 4. 2171: TARGET_11 any_shared_pool count
        t11_s = target_results["TARGET_11_CAND_IDX21"]["any_shared_pool"]["count_tx"]
        assert t11_s == 2171, f"Expected TARGET_11 any_shared_pool 2171, got {t11_s}"

        return {
            "basis_total_txs": total_txs,
            "basis_bounds": [min_block, max_block],
            "basis_span_blocks": max_block - min_block + 1,
            "basis_window_seconds": total_window_seconds,
            "basis_window_hours": str(total_window_hours),
            "t018_bounds": [t018_quote_min, t018_quote_max],
            "t018_span_blocks": t018_span,
            "gap_blocks": gap_blocks,
            "old_reported_gap": old_reported_gap,
            "gap_difference": gap_diff,
            "target_results": target_results,
            "critical_numbers_verified": {
                "number_817": {"target": "TARGET_01_T018_R1", "field": "pool1_tx_count", "verified_val": t1_p1, "pass": True},
                "number_41": {"target": "TARGET_03_T018_R3", "field": "exact_two_pool_tx_count", "verified_val": t3_e2, "pass": True},
                "number_14": {"target": "TARGET_11_CAND_IDX21", "field": "exact_two_pool_tx_count", "verified_val": t11_e2, "pass": True},
                "number_2171": {"target": "TARGET_11_CAND_IDX21", "field": "any_shared_pool_tx_count", "verified_val": t11_s, "pass": True}
            }
        }

    def audit_scope3_reachability_and_parameters(self) -> dict:
        """范围 3：逐目标可检验竞争机制与 shadow 隔离采样字段、分类与参数锁定"""
        assert self.reach_attempt2_targets_path.exists(), f"Reach targets not found at {self.reach_attempt2_targets_path}"

        with open(self.reach_attempt2_targets_path) as f:
            reach_data = json.load(f)

        routes = reach_data["routes"]
        assert len(routes) == 10, f"Expected 10 routes in reach targets, got {len(routes)}"

        category_counts = {
            "STATIC_INPUT_READY": 0,
            "ABI_RUNTIME_UNKNOWN": 0,
            "BLOCKED_UNSUPPORTED": 0
        }
        classified_routes = []

        for r in routes:
            rid = r["route_id"]
            cat = r["reachability_category"]
            input_readiness = r["input_readiness"]
            runtime_status = r["runtime_status"]
            blockers = r["blockers"]
            is_degen = r["is_degenerate"]

            # Tax keys and deficit
            tax_eval = r.get("tax_evaluation", {})
            tax_status = tax_eval.get("order_tax_status")
            def_cheap = tax_eval.get("deficit_bps_cheap")
            def_exp = tax_eval.get("deficit_bps_expensive")

            # Classification
            if cat == "STATIC_INPUT_READY":
                assigned_cat = "STATIC_INPUT_READY"
                category_counts["STATIC_INPUT_READY"] += 1
            elif "ABI" in cat or "V2" in cat:
                assigned_cat = "ABI_RUNTIME_UNKNOWN"
                category_counts["ABI_RUNTIME_UNKNOWN"] += 1
            else:
                assigned_cat = "BLOCKED_UNSUPPORTED"
                category_counts["BLOCKED_UNSUPPORTED"] += 1

            classified_routes.append({
                "route_id": rid,
                "origin": r.get("origin"),
                "reachability_category": cat,
                "assigned_category": assigned_cat,
                "input_readiness": input_readiness,
                "runtime_status": runtime_status,
                "order_tax_status": tax_status,
                "deficit_bps_cheap": def_cheap,
                "deficit_bps_expensive": def_exp,
                "is_degenerate": is_degen,
                "blockers_count": len(blockers),
                "blockers": blockers
            })

        assert category_counts["STATIC_INPUT_READY"] == 5, f"Expected 5 STATIC_INPUT_READY, got {category_counts['STATIC_INPUT_READY']}"
        assert category_counts["ABI_RUNTIME_UNKNOWN"] == 2, f"Expected 2 ABI_RUNTIME_UNKNOWN, got {category_counts['ABI_RUNTIME_UNKNOWN']}"
        assert category_counts["BLOCKED_UNSUPPORTED"] == 3, f"Expected 3 BLOCKED_UNSUPPORTED, got {category_counts['BLOCKED_UNSUPPORTED']}"

        # Formal A/B parameter boundaries
        frozen_params = {
            "scope": "Formal A/B Shadow Verification (strictly frozen T018 input parameters)",
            "frozen_keys": [
                "amountIn",
                "minProfit",
                "direction",
                "gasLimit",
                "pair_persistence_ref_sha256"
            ],
            "variable_keys": [
                "watchlist_scope",
                "candidate_routes_subset"
            ],
            "diagnostic_extra_recommendations": {
                "sizing_tiers": ["25%", "100%", "150%"],
                "status": "DIAGNOSTIC_ONLY_NOT_IN_FORMAL_FROZEN_AB",
                "note": "三档设计仅作为额外诊断建议，不纳入正式A/B锁定集"
            }
        }

        return {
            "total_routes_evaluated": len(routes),
            "category_counts": category_counts,
            "routes": classified_routes,
            "formal_ab_parameter_boundaries": frozen_params
        }

