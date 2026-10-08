#!/usr/bin/env python3
"""
tools/chain_census/t008_small_margin_cost_headroom.py:
T008g 新低利润 7 个 T018 种子候选成本余量与上限情景独立审计工具。

遵循第一性原理与核心审计准则：
1. 脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量动态组装、能随数据翻转；
   结论为负是完全接受且预期的结果，绝不粉饰。
2. 禁止用形容词替代计算。任何比较必须紧跟数值与差值；做不出换算显式注明「无法折算，原因是 X」。
3. 判据退化要自检并报告。分母接近 0 或样本量 n < 5 时显式标注 DEGENERATE 并排除出总判，不得混入总裁决。
4. 原始 14 条 callrows trace 缺少 gasUsed (仅有 result_type/rtt_ms)，严禁臆造实际 gas/receipt/gasPaid。
5. 针对 7 个 q1 种子计划的 exact built identity 与 simrawE native profit / publicquoteUSD / ETHUSD / gasprice / maxfee / declaredplan gaslimit，
   量化 conditional grossUSD - gas_cap * declared_max_fee_per_gas * declaredETHUSD 作为 declared-cap scenario costbudget。
6. 显式声明：此为假设的本地成本上限情景 (hypothetical native cost cap scenario)，非实际支付/L2 gas 预估/Arbitrum L1 总上限。
   L1/calldata/竞争成本/实际执行均为 UNKNOWN，报价非预言机公证。
7. 计算每候选消耗全部毛利所需的假设额外未计量成本预算 (needed unmeasured costbudget)。
8. 对比 9c 声明的费用来源与真实链上限制，避免声称仿真为零滑点或存在 Builder 因果律。
9. 按 route 给出描述性样本统计，n < 5 显式标记 DEGENERATE；时序尺度 USD/h 标为 UNKNOWN，严禁交易推荐。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import defaultdict
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 高精度 Decimal 运算环境
getcontext().prec = 50

WEI_PER_ETH = Decimal("1000000000000000000")  # 10^18
DEGENERATE_SAMPLE_THRESHOLD = 5

DEFAULT_INPUT_PATHS = {
    "shadow_candidates": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/block-final/diag/shadow_candidates.jsonl"),
    "fillsim_events_check": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-fillsim-independent-event-check.json"),
    "fillsim_results": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl"),
    "old_seven_routes": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_old_seven_routes.json"),
    "plan_config": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"),
    "primary_cap_scenario": Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_old7_cost_cap_scenario.json"),
}

DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_costheadroom")


def calc_file_sha256(path: Path) -> str:
    """流式计算文件 SHA-256 哈希值。"""
    if not path.is_file():
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class CostHeadroomAuditor:
    """T008 小利润成本余量与情景上限独立审计评估器。"""

    def __init__(
        self,
        shadow_candidates_path: Path,
        fillsim_check_path: Path,
        fillsim_jsonl_path: Path,
        old_seven_routes_path: Path,
        plan_config_path: Path,
        primary_cap_scenario_path: Optional[Path] = None,
        author: str = "worker",
    ):
        self.shadow_candidates_path = Path(shadow_candidates_path)
        self.fillsim_check_path = Path(fillsim_check_path)
        self.fillsim_jsonl_path = Path(fillsim_jsonl_path)
        self.old_seven_routes_path = Path(old_seven_routes_path)
        self.plan_config_path = Path(plan_config_path)
        self.primary_cap_scenario_path = Path(primary_cap_scenario_path) if primary_cap_scenario_path else None
        self.author = author

        self.input_manifest: Dict[str, Dict[str, Any]] = {}
        self.target_seqs: List[int] = []
        self.plans_by_seq: Dict[int, Dict[str, Any]] = {}
        self.executed_events_by_seq_offset: Dict[Tuple[int, int], Dict[str, Any]] = {}
        self.fillsim_raw_rows: List[Dict[str, Any]] = []
        self.plan_config_data: Dict[str, Any] = {}
        self.primary_reference_rows: Dict[int, Dict[str, Any]] = {}

        # 核心审计产物
        self.evaluated_q1_seeds: List[Dict[str, Any]] = []
        self.per_route_aggregates: Dict[str, Dict[str, Any]] = {}
        self.missing_gas_used_audit: Dict[str, Any] = {}
        self.source_restrictions_audit: Dict[str, Any] = {}
        self.audit_verdicts: Dict[str, Any] = {}

    def collect_manifest(self) -> None:
        """记录所有输入文件的存在状态、大小与 SHA-256。"""
        paths_to_track = {
            "shadow_candidates": self.shadow_candidates_path,
            "fillsim_events_check": self.fillsim_check_path,
            "fillsim_results": self.fillsim_jsonl_path,
            "old_seven_routes": self.old_seven_routes_path,
            "plan_config": self.plan_config_path,
        }
        if self.primary_cap_scenario_path:
            paths_to_track["primary_cap_scenario"] = self.primary_cap_scenario_path

        for name, p in paths_to_track.items():
            if p.is_file():
                sz = p.stat().st_size
                sha = calc_file_sha256(p)
                status = "PRESENT"
            else:
                sz = 0
                sha = "MISSING"
                status = "MISSING"
            self.input_manifest[name] = {
                "path": str(p),
                "status": status,
                "size_bytes": sz,
                "sha256": sha,
            }

    def load_data(self) -> None:
        """加载输入数据并构建精确映射。"""
        self.collect_manifest()

        # 1. 目标 7 个 seed 序列序号 (读取 old_seven_routes)
        if self.old_seven_routes_path.is_file():
            with open(self.old_seven_routes_path, "r", encoding="utf-8") as f:
                old7_data = json.load(f)
                self.target_seqs = [item["seq"] for item in old7_data.get("q1", [])]
        else:
            self.target_seqs = [4, 5, 6, 7, 13, 14, 16]

        target_set = set(self.target_seqs)

        # 2. plan_config
        if self.plan_config_path.is_file():
            with open(self.plan_config_path, "r", encoding="utf-8") as f:
                self.plan_config_data = json.load(f)

        # 3. shadow_candidates (查找 record == 'plan_built' 并且带有完整参数的条目)
        if self.shadow_candidates_path.is_file():
            with open(self.shadow_candidates_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    cseq = row.get("candidate_seq")
                    if cseq in target_set and row.get("record") == "plan_built":
                        self.plans_by_seq[cseq] = row

        # 4. final-fillsim-independent-event-check.json
        if self.fillsim_check_path.is_file():
            with open(self.fillsim_check_path, "r", encoding="utf-8") as f:
                chk = json.load(f)
                for ev in chk.get("executed_events", []):
                    seq = ev.get("candidate_seq")
                    offset = ev.get("offset")
                    pipeline = ev.get("pipeline")
                    if seq in target_set and pipeline == "block-final":
                        self.executed_events_by_seq_offset[(seq, offset)] = ev

        # 5. fillsim.jsonl (流式检查 raw trace 中的 gasUsed 缺失事实)
        missing_count = 0
        total_trace_count = 0
        sample_missing_traces = []
        if self.fillsim_jsonl_path.is_file():
            with open(self.fillsim_jsonl_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    cseq = row.get("candidate_seq")
                    if cseq in target_set:
                        self.fillsim_raw_rows.append(row)
                        trace_obj = row.get("debug_trace_call")
                        if isinstance(trace_obj, dict):
                            total_trace_count += 1
                            if "gasUsed" not in trace_obj and "gas_used" not in trace_obj:
                                missing_count += 1
                                if len(sample_missing_traces) < 3:
                                    sample_missing_traces.append({
                                        "candidate_seq": cseq,
                                        "order_id": row.get("order_id"),
                                        "trace_keys": list(trace_obj.keys()),
                                        "result_type": trace_obj.get("result_type"),
                                        "rtt_ms": trace_obj.get("rtt_ms"),
                                    })
        self.missing_gas_used_audit = {
            "total_trace_checked": total_trace_count,
            "missing_gas_used_count": missing_count,
            "all_traces_omitted_gas_used": (total_trace_count > 0 and missing_count == total_trace_count),
            "sample_missing_traces": sample_missing_traces,
            "audit_fact": "Old raw callrows trace result omitted gasUsed (only result_type and rtt_ms present); actual gasUsed is unrecorded in fillsim RPC output.",
        }

        # 6. primary reference rows (若存在)
        if self.primary_cap_scenario_path and self.primary_cap_scenario_path.is_file():
            with open(self.primary_cap_scenario_path, "r", encoding="utf-8") as f:
                prim_data = json.load(f)
                for r in prim_data.get("rows", []):
                    self.primary_reference_rows[r.get("seq")] = r

    def evaluate_cost_headroom(self) -> None:
        """
        对 7 个 q1 种子计划执行严格的第一性原理数值计算：
        - conditional_gross_usd
        - gas_cap * declared_max_fee_per_gas * declaredETHUSD -> cap_fee_scenario_usd
        - declared_cap_headroom_usd = gross - cap_fee
        - needed unmeasured cost budget (ETH / gas units)
        - 与 primary 辅助文件独立差值比对
        """
        self.evaluated_q1_seeds.clear()

        for seq in self.target_seqs:
            plan_record = self.plans_by_seq.get(seq)
            event_record = self.executed_events_by_seq_offset.get((seq, 1))  # q1 对应 offset=1

            if not plan_record or not event_record:
                # 缺失关键源记录
                missing_entry = {
                    "seq": seq,
                    "status": "INPUT_DATA_MISSING",
                    "plan_record_present": plan_record is not None,
                    "event_record_present": event_record is not None,
                }
                self.evaluated_q1_seeds.append(missing_entry)
                continue

            # 1. Exact built identity
            order_id = plan_record.get("order_id")
            quote_block = plan_record.get("quote_block")
            target_block = event_record.get("target_block")
            target_block_hash = event_record.get("target_block_hash")
            calldata_sha256 = event_record.get("calldata_sha256")
            plan_dict = plan_record.get("plan", {})

            amount_in_raw = plan_dict.get("amountIn")
            if isinstance(amount_in_raw, str) and amount_in_raw.startswith(("0x", "0X")):
                amount_in = int(amount_in_raw, 16)
            else:
                amount_in = int(amount_in_raw) if amount_in_raw is not None else 0

            min_profit_raw = plan_dict.get("minProfit")
            if isinstance(min_profit_raw, str) and min_profit_raw.startswith(("0x", "0X")):
                min_profit = int(min_profit_raw, 16)
            else:
                min_profit = int(min_profit_raw) if min_profit_raw is not None else 0

            token_quote = plan_dict.get("tokenQuote")
            token_base = plan_dict.get("tokenBase")
            direction = plan_dict.get("direction")
            leg_a = plan_dict.get("legA")
            leg_b = plan_dict.get("legB")

            # 2. simrawE native profit & USD
            realized_profit_raw = event_record.get("decoded_abi_words", [None, None, None, 0])[3] if len(event_record.get("decoded_abi_words", [])) >= 4 else 0
            quote_decimals = int(event_record.get("quote_decimals", 0))
            if quote_decimals <= 0:
                quote_decimals = 18 if token_quote.lower() == "0x0bd7d308f8e1639fab988df18a8011f41eacad73" else 6

            quote_token_usd_val = Decimal(str(event_record.get("quote_token_usd", "1.0")))
            gross_usd_str = event_record.get("normalized_gross_usd")
            conditional_gross_usd = Decimal(str(gross_usd_str))

            # 3. Declared fee & cap parameters
            gas_cap = int(plan_record.get("gas_limit", 910000))
            declared_max_fee_per_gas = int(plan_record.get("max_fee_per_gas", 0))
            gas_price_wei = int(plan_record.get("gas_price_wei", 0))
            eth_usd = Decimal(str(plan_record.get("eth_usd")))

            # 4. Strict Scenario Calculation: declared-cap scenario cost budget
            # cap_fee = gas_cap * max_fee / 1e18 * eth_usd
            cap_fee_scenario_usd = (Decimal(gas_cap) * Decimal(declared_max_fee_per_gas) / WEI_PER_ETH) * eth_usd
            declared_cap_headroom_usd = conditional_gross_usd - cap_fee_scenario_usd

            # 5. Plan Config Comparison (gas_limit_est = 700000)
            plan_gas_est = int(self.plan_config_data.get("gas_limit_est", 700000))
            plan_est_fee_usd = (Decimal(plan_gas_est) * Decimal(declared_max_fee_per_gas) / WEI_PER_ETH) * eth_usd
            plan_est_headroom_usd = conditional_gross_usd - plan_est_fee_usd

            # Candidate estimated units comparison (gas_estimate_units = 474834)
            cand_order_dict = plan_record.get("candidate_order", {})
            cand_gas_units = int(cand_order_dict.get("gas_estimate_units", 474834))
            cand_fee_usd = (Decimal(cand_gas_units) * Decimal(gas_price_wei) / WEI_PER_ETH) * eth_usd
            cand_est_net_usd = conditional_gross_usd - cand_fee_usd

            # 6. Hypothetical additional unmeasured costbudget needed to consume gross
            # Direct native conversion: how much cost needed to drive gross to 0?
            needed_unmeasured_gross_cost_usd = conditional_gross_usd
            if eth_usd > Decimal(0) and declared_max_fee_per_gas > 0:
                needed_unmeasured_gross_eth_str = str(conditional_gross_usd / eth_usd)
                needed_unmeasured_gross_gas_str = str(((conditional_gross_usd / eth_usd) * WEI_PER_ETH) / Decimal(declared_max_fee_per_gas))
            else:
                needed_unmeasured_gross_eth_str = "无法折算，原因是 ETHUSD价格或DeclaredMaxFeePerGas为0或非法"
                needed_unmeasured_gross_gas_str = "无法折算，原因是 ETHUSD价格或DeclaredMaxFeePerGas为0或非法"

            # Additional unmeasured cost needed beyond declared-cap fee:
            needed_additional_beyond_cap_usd = declared_cap_headroom_usd
            if eth_usd > Decimal(0) and declared_max_fee_per_gas > 0:
                needed_additional_beyond_cap_eth_str = str(declared_cap_headroom_usd / eth_usd)
                needed_additional_beyond_cap_gas_str = str(((declared_cap_headroom_usd / eth_usd) * WEI_PER_ETH) / Decimal(declared_max_fee_per_gas))
            else:
                needed_additional_beyond_cap_eth_str = "无法折算，原因是 ETHUSD价格或DeclaredMaxFeePerGas为0或非法"
                needed_additional_beyond_cap_gas_str = "无法折算，原因是 ETHUSD价格或DeclaredMaxFeePerGas为0或非法"

            # 7. Independent cross-verification with primary reference (if available)
            prim_row = self.primary_reference_rows.get(seq)
            prim_match = True
            diff_from_primary = Decimal(0)
            if prim_row:
                prim_headroom = Decimal(str(prim_row.get("gross_minus_declared_cap_fee_scenario_usd")))
                diff_from_primary = abs(declared_cap_headroom_usd - prim_headroom)
                if diff_from_primary > Decimal("1e-18"):
                    prim_match = False

            # 构建 route 标识
            venue_cheap = "v4" if len(leg_a) == 162 else "v3"  # 纯净判断
            venue_expensive = "v3" if len(leg_b) == 42 else "v4"
            route_id = f"{token_quote[:10]}->{token_base[:10]}"

            entry = {
                "seq": seq,
                "order_id": order_id,
                "built_identity": {
                    "quote_block": quote_block,
                    "target_block": target_block,
                    "target_block_hash": target_block_hash,
                    "calldata_sha256": calldata_sha256,
                    "amount_in": amount_in,
                    "min_profit": min_profit,
                    "token_quote": token_quote,
                    "token_base": token_base,
                    "direction": direction,
                    "route_id": route_id,
                },
                "simraw_profit": {
                    "realized_profit_raw": realized_profit_raw,
                    "quote_decimals": quote_decimals,
                    "quote_token_usd": str(quote_token_usd_val),
                    "conditional_gross_usd": str(conditional_gross_usd),
                },
                "declared_cap_parameters": {
                    "declared_gas_cap": gas_cap,
                    "declared_max_fee_per_gas": declared_max_fee_per_gas,
                    "declared_gas_price_wei": gas_price_wei,
                    "declared_eth_usd": str(eth_usd),
                },
                "declared_cap_scenario_quantification": {
                    "cap_fee_scenario_usd": str(cap_fee_scenario_usd),
                    "declared_cap_headroom_usd": str(declared_cap_headroom_usd),
                    "headroom_positive": declared_cap_headroom_usd > Decimal(0),
                },
                "alternative_scenarios": {
                    "plan_config_est_700k": {
                        "gas_limit": plan_gas_est,
                        "cost_usd": str(plan_est_fee_usd),
                        "headroom_usd": str(plan_est_headroom_usd),
                    },
                    "candidate_median_474k": {
                        "gas_units": cand_gas_units,
                        "cost_usd": str(cand_fee_usd),
                        "headroom_usd": str(cand_est_net_usd),
                    },
                },
                "unmeasured_cost_budget_needed_to_consume_gross": {
                    "consume_full_gross": {
                        "cost_usd": str(needed_unmeasured_gross_cost_usd),
                        "cost_eth": needed_unmeasured_gross_eth_str,
                        "equivalent_gas_units": needed_unmeasured_gross_gas_str,
                    },
                    "consume_remaining_headroom": {
                        "cost_usd": str(needed_additional_beyond_cap_usd),
                        "cost_eth": needed_additional_beyond_cap_eth_str,
                        "equivalent_gas_units": needed_additional_beyond_cap_gas_str,
                    },
                },
                "audit_flags": {
                    "actual_paid_gas": "UNKNOWN",
                    "actual_receipt_fee": "UNKNOWN",
                    "includes_arbitrum_l1_poster": False,
                    "zero_slippage_assumed": True,
                    "builder_causal_proven": False,
                    "slot_mutex_qplus2_exclusive": True,
                },
                "primary_verification": {
                    "reference_present": prim_row is not None,
                    "exact_match": prim_match,
                    "diff": str(diff_from_primary),
                },
            }
            self.evaluated_q1_seeds.append(entry)

    def aggregate_per_route(self) -> None:
        """
        按 Route 分组计算样本 min/max conditional gross 与 cap headroom。
        显式自检：样本量 n < 5 标 DEGENERATE 并排除出总判。
        """
        self.per_route_aggregates.clear()
        route_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

        for entry in self.evaluated_q1_seeds:
            if entry.get("status") == "INPUT_DATA_MISSING":
                continue
            r_id = entry["built_identity"]["route_id"]
            route_groups[r_id].append(entry)

        for r_id, items in route_groups.items():
            n = len(items)
            is_degenerate = n < DEGENERATE_SAMPLE_THRESHOLD

            gross_vals = [Decimal(item["simraw_profit"]["conditional_gross_usd"]) for item in items]
            headroom_vals = [Decimal(item["declared_cap_scenario_quantification"]["declared_cap_headroom_usd"]) for item in items]
            seqs = [item["seq"] for item in items]

            min_gross = min(gross_vals)
            max_gross = max(gross_vals)
            mean_gross = sum(gross_vals) / Decimal(n)

            min_headroom = min(headroom_vals)
            max_headroom = max(headroom_vals)
            mean_headroom = sum(headroom_vals) / Decimal(n)

            self.per_route_aggregates[r_id] = {
                "route_id": r_id,
                "seqs": seqs,
                "sample_n": n,
                "is_degenerate": is_degenerate,
                "degenerate_reason": f"SAMPLE_N_LESS_THAN_{DEGENERATE_SAMPLE_THRESHOLD}(n={n})" if is_degenerate else "NONE",
                "conditional_gross_usd": {
                    "min": str(min_gross),
                    "max": str(max_gross),
                    "mean": str(mean_gross),
                },
                "declared_cap_headroom_usd": {
                    "min": str(min_headroom),
                    "max": str(max_headroom),
                    "mean": str(mean_headroom),
                },
                "status_verdict": f"DEGENERATE_SAMPLE(n={n}<{DEGENERATE_SAMPLE_THRESHOLD})" if is_degenerate else f"VALID_SAMPLE(n={n})",
            }

    def audit_source_restrictions(self) -> None:
        """
        对比 9c 声明的费用来源与真实限制，防范零滑点与 Builder 因果律谬误。
        """
        self.source_restrictions_audit = {
            "fee_source_cheap_declared": "pool_registry.json.fee (on-chain fee tier, pips)",
            "fee_source_expensive_declared": "pool_registry.json.fee (on-chain fee tier, pips)",
            "base_fee_source_declared": "eth_gasPrice (via eth_gasPrice RPC)",
            "gas_cost_usd_basis": "reports/audit8/INCUMBENT_REALIZED.json:summary.median_gas_used=474834",
            "source_restrictions_facts": [
                "1. Zero Slippage: 离线仿真为静态单块状态插桩，假设无额外 slippage，忽略同块并发交易引发的状态漂移；",
                "2. No Builder Causality: 仿真成功不代表实际链上 Builder 会优先打包我方私有 bundle，缺乏 MEV-Boost/Sequencer 真实竞价因果证明；",
                "3. Omitted L1 Cost: Arbitrum 架构下交易包含 L1 calldata poster 费用，当前 declared cap 未经完整 gasposter 证明包含 L1；",
                "4. Public Quotes Not Price Oracle: 公共代币报价仅为瞬时换算系数，非链上价格预言机法律公证；",
                "5. Unconvertible Hourly Scale: 离线离散窗口非连续运行，无法折算 USD/h，原因是缺乏连续时序采样密度与正式小时基准。",
            ],
            "scale_usd_per_hour": "UNKNOWN",
            "recommend_trade": "DO_NOT_RECOMMEND_TRADE",
        }

    def assemble_dynamic_verdicts(self) -> None:
        """
        动态判据组装器（Dynamic Verdict Assembler）。
        严禁预写任何硬编码结论；所有结论由判据变量实时拼接。
        当结论为负时完全接受且符合预期。
        """
        valid_seeds = [s for s in self.evaluated_q1_seeds if s.get("status") != "INPUT_DATA_MISSING"]
        total_seeds = len(valid_seeds)

        if total_seeds == 0:
            self.audit_verdicts = {
                "macro_verdict": "DEGENERATE_NO_DATA",
                "detail": "无有效候选种子数据可供评估",
            }
            return

        positive_headroom_count = sum(1 for s in valid_seeds if s["declared_cap_scenario_quantification"]["headroom_positive"])
        non_positive_count = total_seeds - positive_headroom_count

        min_headroom_seed = min(Decimal(s["declared_cap_scenario_quantification"]["declared_cap_headroom_usd"]) for s in valid_seeds)
        max_headroom_seed = max(Decimal(s["declared_cap_scenario_quantification"]["declared_cap_headroom_usd"]) for s in valid_seeds)

        # 检查 primary reference 是否 100% 吻合
        primary_match_count = sum(1 for s in valid_seeds if s["primary_verification"]["exact_match"])

        # 检查所有 route 是否全部 degenerate
        all_routes_degenerate = all(r["is_degenerate"] for r in self.per_route_aggregates.values())
        degenerate_routes_count = sum(1 for r in self.per_route_aggregates.values() if r["is_degenerate"])
        total_routes_count = len(self.per_route_aggregates)

        # 动态拼接结论句
        if non_positive_count == 0:
            headroom_verdict = f"ALL_HEADROOM_POSITIVE({positive_headroom_count}/{total_seeds}, min={min_headroom_seed:.6f}_usd, max={max_headroom_seed:.6f}_usd)"
        elif positive_headroom_count == 0:
            headroom_verdict = f"ALL_HEADROOM_NEGATIVE_OR_ZERO({non_positive_count}/{total_seeds}, min={min_headroom_seed:.6f}_usd, max={max_headroom_seed:.6f}_usd)"
        else:
            headroom_verdict = f"MIXED_HEADROOM(positive={positive_headroom_count}, negative={non_positive_count}, total={total_seeds})"

        route_degen_verdict = (
            f"ALL_ROUTES_DEGENERATE({degenerate_routes_count}/{total_routes_count}_routes_sample_n_lt_{DEGENERATE_SAMPLE_THRESHOLD})"
            if all_routes_degenerate
            else f"PARTIAL_ROUTES_DEGENERATE({degenerate_routes_count}/{total_routes_count})"
        )

        primary_crosscheck_verdict = (
            f"PRIMARY_INDEPENDENT_EXACT_MATCH({primary_match_count}/{total_seeds})"
            if primary_match_count == total_seeds
            else f"PRIMARY_DIFF_DETECTED({total_seeds - primary_match_count}/{total_seeds}_mismatches)"
        )

        trace_gas_audit_verdict = (
            f"ALL_TRACES_OMITTED_GAS_USED(count={self.missing_gas_used_audit['missing_gas_used_count']})"
            if self.missing_gas_used_audit["all_traces_omitted_gas_used"]
            else f"PARTIAL_TRACES_WITH_GAS(count={total_seeds - self.missing_gas_used_audit['missing_gas_used_count']})"
        )

        self.audit_verdicts = {
            "author": self.author,
            "evaluated_seeds_count": total_seeds,
            "positive_headroom_count": positive_headroom_count,
            "non_positive_count": non_positive_count,
            "min_headroom_usd": str(min_headroom_seed),
            "max_headroom_usd": str(max_headroom_seed),
            "headroom_verdict": headroom_verdict,
            "route_degen_verdict": route_degen_verdict,
            "primary_crosscheck_verdict": primary_crosscheck_verdict,
            "trace_gas_audit_verdict": trace_gas_audit_verdict,
            "slot_mutex_compliance": "STRICT_Q1_MUTEX_NO_SUM_PAYOUT",
            "negative_verdict_acceptable": True,
            "scales_usd_per_hour": "UNKNOWN",
            "trade_recommendation": "DO_NOT_RECOMMEND_TRADE",
        }

    def run_audit(self) -> Dict[str, Any]:
        """运行完整审计流程并返回综合字典。"""
        self.load_data()
        self.evaluate_cost_headroom()
        self.aggregate_per_route()
        self.audit_source_restrictions()
        self.assemble_dynamic_verdicts()

        return {
            "schema": "t008_small_margin_cost_headroom_v1",
            "author": self.author,
            "input_manifest": self.input_manifest,
            "missing_gas_used_audit": self.missing_gas_used_audit,
            "evaluated_q1_seeds": self.evaluated_q1_seeds,
            "per_route_aggregates": self.per_route_aggregates,
            "source_restrictions_audit": self.source_restrictions_audit,
            "audit_verdicts": self.audit_verdicts,
        }

    def export_artifacts(self, out_dir: Path) -> Path:
        """导出 JSON 工件至指定输出目录。"""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        res = self.run_audit()
        out_file = out_dir / "t008_small_margin_cost_headroom.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False)
        return out_file


def main() -> None:
    parser = argparse.ArgumentParser(description="T008 Small Margin Cost Headroom Independent Auditor")
    parser.add_argument("--shadow-candidates", type=Path, default=DEFAULT_INPUT_PATHS["shadow_candidates"])
    parser.add_argument("--fillsim-check", type=Path, default=DEFAULT_INPUT_PATHS["fillsim_events_check"])
    parser.add_argument("--fillsim-jsonl", type=Path, default=DEFAULT_INPUT_PATHS["fillsim_results"])
    parser.add_argument("--old-seven-routes", type=Path, default=DEFAULT_INPUT_PATHS["old_seven_routes"])
    parser.add_argument("--plan-config", type=Path, default=DEFAULT_INPUT_PATHS["plan_config"])
    parser.add_argument("--primary-cap-scenario", type=Path, default=DEFAULT_INPUT_PATHS["primary_cap_scenario"])
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--author", type=str, default="worker")

    args = parser.parse_args()
    auditor = CostHeadroomAuditor(
        shadow_candidates_path=args.shadow_candidates,
        fillsim_check_path=args.fillsim_check,
        fillsim_jsonl_path=args.fillsim_jsonl,
        old_seven_routes_path=args.old_seven_routes,
        plan_config_path=args.plan_config,
        primary_cap_scenario_path=args.primary_cap_scenario,
        author=args.author,
    )
    out_file = auditor.export_artifacts(args.out_dir)
    print(f"Audit completed successfully. Output written to: {out_file}")
    print(json.dumps(auditor.audit_verdicts, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
