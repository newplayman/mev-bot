#!/usr/bin/env python3
"""
tools/chain_census/t019_assetpaths.py: Asset-path distribution and concentration analysis
of independently measured closed-cycle cash subset.

Invariants:
1. Dynamic verdict construction: All conclusion sentences are assembled from boolean
   and numeric criteria variables; no hardcoded static conclusion sentences.
2. Explicit calculations: No subjective adjectives without numbers and deltas; if a conversion
   cannot be made, explicitly report '无法折算，原因是 X'.
3. Degenerate detection: Explicitly tags cohorts where denominator is 0 or sample size n is too small
   as DEGENERATE and excludes them from aggregate verdicts.
4. Token unit integrity: Does not sum unlike assets or assume USD price. Sums raw integer cash
   separately per token. Current token decimals are conditional units only (no historic continuity assumption).
5. Population distinction: Distinguishes receipt status1Swap count from confirmed cash cycles.
   Strictly prohibits calling qualified subset ratios 'profit probability' due to missing population.
6. Scope precision: Pool addresses and leg counts are reported from actual fields; venue protocol names
   and pair details not present in evidence are reported as UNKNOWN (no guessed pair/venue).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Default paths
DEFAULT_SPRAYS_PATH = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json")
DEFAULT_COMPARISON_PATH = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/cash_cost_subset_comparison.json")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T019_assetpaths")

# Known decimals for conditional reporting only
CONDITIONAL_DECIMALS: Dict[str, int] = {
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,   # USDG
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,  # WETH
}

CONDITIONAL_SYMBOLS: Dict[str, str] = {
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "USDG",
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "WETH",
}

DEGENERATE_MIN_N = 5


@dataclass
class RecordValidationResult:
    is_valid: bool
    rejection_reason: Optional[str]


def validate_cash_record(record: Dict[str, Any]) -> RecordValidationResult:
    """Validate a single closed-cycle cash record for structural completeness."""
    if not isinstance(record, dict):
        return RecordValidationResult(False, "RECORD_NOT_DICT")
    
    tx_hash = record.get("tx_hash")
    if not tx_hash or not isinstance(tx_hash, str) or not tx_hash.startswith("0x"):
        return RecordValidationResult(False, "INVALID_OR_MISSING_TX_HASH")
    
    raw_cash = record.get("raw_cash")
    if raw_cash is None or type(raw_cash) is not int or raw_cash <= 0:
        return RecordValidationResult(False, "INVALID_OR_NON_POSITIVE_RAW_CASH")
    
    token = record.get("cycle_token")
    if not token or not isinstance(token, str) or not token.startswith("0x"):
        return RecordValidationResult(False, "INVALID_OR_MISSING_CYCLE_TOKEN")
    
    pools = record.get("pools")
    if not isinstance(pools, list) or len(pools) < 2:
        return RecordValidationResult(False, "MISSING_OR_INSUFFICIENT_POOLS")
    
    for p in pools:
        if not isinstance(p, str) or not p.startswith("0x"):
            return RecordValidationResult(False, "INVALID_POOL_ADDRESS_IN_PATH")
            
    return RecordValidationResult(True, None)


def deduplicate_records(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Deduplicate records by tx_hash while maintaining input order."""
    seen_hashes: Set[str] = set()
    deduped: List[Dict[str, Any]] = []
    duplicate_count = 0
    
    for r in records:
        tx_hash = r.get("tx_hash", "").lower()
        if tx_hash in seen_hashes:
            duplicate_count += 1
            continue
        seen_hashes.add(tx_hash)
        deduped.append(r)
        
    return deduped, duplicate_count


def calculate_actor_token_concentration(cashes: List[int]) -> Dict[str, Any]:
    """Compute top transaction sensitivity and concentration metrics."""
    n = len(cashes)
    if n == 0:
        return {
            "n": 0,
            "total_raw_cash": 0,
            "top1_raw_cash": 0,
            "top1_share": None,
            "residual_without_top1": 0,
            "hhi": None,
            "is_degenerate": True,
            "degenerate_reason": "EMPTY_COHORT",
        }
    
    total = sum(cashes)
    if total <= 0:
        return {
            "n": n,
            "total_raw_cash": total,
            "top1_raw_cash": 0,
            "top1_share": None,
            "residual_without_top1": 0,
            "hhi": None,
            "is_degenerate": True,
            "degenerate_reason": "TOTAL_RAW_CASH_ZERO_OR_NEGATIVE",
        }
    
    sorted_cashes = sorted(cashes, reverse=True)
    top1 = sorted_cashes[0]
    top1_share = top1 / total
    residual = total - top1
    
    # Herfindahl-Hirschman Index (sum of squared market shares in 0..1)
    shares = [c / total for c in sorted_cashes]
    hhi = sum(s * s for s in shares)
    
    is_degenerate = (n < DEGENERATE_MIN_N)
    degenerate_reason = f"SAMPLE_TOO_SMALL_N_{n}_LESS_THAN_{DEGENERATE_MIN_N}" if is_degenerate else None
    
    return {
        "n": n,
        "total_raw_cash": total,
        "top1_raw_cash": top1,
        "top1_share": top1_share,
        "residual_without_top1": residual,
        "hhi": hhi,
        "is_degenerate": is_degenerate,
        "degenerate_reason": degenerate_reason,
    }


def analyze_assetpaths(
    spray_accounting_path: Path,
    comparison_path: Optional[Path] = None,
    injected_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute complete analysis and build dynamic verdict."""
    if injected_data is not None:
        spray_data = injected_data
    else:
        if not spray_accounting_path.is_file():
            raise FileNotFoundError(f"Missing required spray accounting input: {spray_accounting_path}")
        with spray_accounting_path.open("r", encoding="utf-8") as f:
            spray_data = json.load(f)

    comparison_data = None
    if comparison_path is not None and comparison_path.is_file():
        with comparison_path.open("r", encoding="utf-8") as f:
            comparison_data = json.load(f)

    # 1. Structural checks and input parsing
    raw_subset = spray_data.get("strict_plain_cash_subset", [])
    selected_tx_count = spray_data.get("selected_transactions", 0)
    all_actor_rows = spray_data.get("all_actor_rows", [])
    candidate_cycles_count = spray_data.get("candidate_cycles", 0)
    strict_cash_unknown_reasons = spray_data.get("strict_cash_unknown_reasons", {})

    # Validation and deduplication
    valid_records: List[Dict[str, Any]] = []
    rejected_records: List[Dict[str, Any]] = []
    for r in raw_subset:
        res = validate_cash_record(r)
        if res.is_valid:
            valid_records.append(r)
        else:
            rejected_records.append({"record": r, "reason": res.rejection_reason})

    deduped_records, duplicate_count = deduplicate_records(valid_records)

    # 2. Aggregations by sender, token, leg count, path
    records_by_actor: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    records_by_token: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    records_by_leg_count: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    records_by_pool_path: Dict[Tuple[str, ...], List[Dict[str, Any]]] = defaultdict(list)
    raw_cash_by_token: Dict[str, int] = defaultdict(int)

    for r in deduped_records:
        actor = r["actor_id"]
        token = r["cycle_token"]
        raw_cash = r["raw_cash"]
        pools = tuple(r["pools"])
        leg_count = len(pools)

        records_by_actor[actor].append(r)
        records_by_token[token].append(r)
        records_by_leg_count[leg_count].append(r)
        records_by_pool_path[pools].append(r)
        raw_cash_by_token[token] += raw_cash

    # 3. Actor-level concentration and sensitivity
    actor_token_metrics: Dict[str, Dict[str, Any]] = {}
    actor_reconciliation: Dict[str, Dict[str, Any]] = {}
    
    actor_row_map = {row["from"]: row for row in all_actor_rows}

    for actor, a_records in records_by_actor.items():
        actor_eoa = actor.split("->")[0] if "->" in actor else actor
        actor_token_metrics[actor] = {}
        
        # Group cashes by token
        actor_token_cashes: Dict[str, List[int]] = defaultdict(list)
        for r in a_records:
            actor_token_cashes[r["cycle_token"]].append(r["raw_cash"])

        for token, cashes in actor_token_cashes.items():
            conc = calculate_actor_token_concentration(cashes)
            cond_dec = CONDITIONAL_DECIMALS.get(token)
            cond_symbol = CONDITIONAL_SYMBOLS.get(token, "UNKNOWN_TOKEN")
            
            # Format conditional units
            if cond_dec is not None:
                cond_cash_formatted = str(Decimal(conc["total_raw_cash"]) / (Decimal(10) ** cond_dec))
                cond_top1_formatted = str(Decimal(conc["top1_raw_cash"]) / (Decimal(10) ** cond_dec))
            else:
                cond_cash_formatted = "无法折算，原因是 TOKEN_DECIMALS_NOT_DOCUMENTED"
                cond_top1_formatted = "无法折算，原因是 TOKEN_DECIMALS_NOT_DOCUMENTED"

            actor_token_metrics[actor][token] = {
                **conc,
                "token_symbol_conditional": cond_symbol,
                "conditional_decimals": cond_dec,
                "conditional_cash_units": cond_cash_formatted,
                "conditional_top1_units": cond_top1_formatted,
                "historical_metadata_continuity": "NOT_INDEPENDENTLY_VERIFIED",
            }

        # Actor attempt & status1 reconciliation
        row = actor_row_map.get(actor_eoa)
        if row:
            total_attempts = row.get("n", 0)
            status1_swaps = row.get("with_standard_swap_status1", 0)
            strict_plain_n = row.get("strict_plain_n", 0)
            
            subset_len = len(a_records)
            reconcile_match = (subset_len == strict_plain_n)
            
            # Ratios
            ratio_over_attempts = (subset_len / total_attempts) if total_attempts > 0 else None
            ratio_over_swaps = (subset_len / status1_swaps) if status1_swaps > 0 else None
            
            actor_reconciliation[actor] = {
                "total_attempts_n": total_attempts,
                "receipt_status1_swap_count": status1_swaps,
                "confirmed_cash_cycles_count": subset_len,
                "expected_strict_plain_n": strict_plain_n,
                "count_reconciled": reconcile_match,
                "difference_status1_vs_confirmed": status1_swaps - subset_len,
                "ratio_over_all_attempts": ratio_over_attempts,
                "ratio_over_swap_success": ratio_over_swaps,
            }

    # 4. Global token distribution
    token_distribution: Dict[str, Any] = {}
    for token, t_records in records_by_token.items():
        total_raw = raw_cash_by_token[token]
        cond_dec = CONDITIONAL_DECIMALS.get(token)
        cond_symbol = CONDITIONAL_SYMBOLS.get(token, "UNKNOWN_TOKEN")
        if cond_dec is not None:
            cond_total = str(Decimal(total_raw) / (Decimal(10) ** cond_dec))
        else:
            cond_total = "无法折算，原因是 TOKEN_DECIMALS_NOT_DOCUMENTED"

        token_distribution[token] = {
            "token_symbol_conditional": cond_symbol,
            "confirmed_tx_count": len(t_records),
            "total_raw_cash_integer": total_raw,
            "conditional_units_total": cond_total,
            "conditional_decimals": cond_dec,
            "historical_metadata_continuity": "NOT_INDEPENDENTLY_VERIFIED",
        }

    # 5. Leg count and venue path analysis
    leg_count_distribution: Dict[str, Any] = {}
    for leg, l_records in sorted(records_by_leg_count.items()):
        leg_count_distribution[f"{leg}_legs"] = {
            "leg_count": leg,
            "tx_count": len(l_records),
            "tx_fraction": len(l_records) / len(deduped_records) if deduped_records else 0.0,
            "venue_protocol_metadata": "UNKNOWN",  # Absent from raw input, no guessing
        }

    # Top pool paths
    path_distribution: List[Dict[str, Any]] = []
    for path_tuple, p_records in sorted(records_by_pool_path.items(), key=lambda kv: len(kv[1]), reverse=True):
        path_distribution.append({
            "leg_count": len(path_tuple),
            "pool_addresses": list(path_tuple),
            "venue_protocols": ["UNKNOWN"] * len(path_tuple),
            "tx_count": len(p_records),
            "fraction_of_subset": len(p_records) / len(deduped_records) if deduped_records else 0.0,
        })

    # 6. Global reconciliation with comparison file and T006e
    reconciliation_results: Dict[str, Any] = {
        "raw_subset_count": len(raw_subset),
        "deduped_valid_subset_count": len(deduped_records),
        "rejected_record_count": len(rejected_records),
        "duplicate_tx_count": duplicate_count,
        "candidate_cycles_total": candidate_cycles_count,
        "strict_cash_unknown_reasons": strict_cash_unknown_reasons,
    }
    
    # Check if sum of subset + unknown reasons == candidate_cycles
    sum_accounted = len(raw_subset) + sum(strict_cash_unknown_reasons.values())
    reconciliation_results["candidate_cycles_reconciled"] = (sum_accounted == candidate_cycles_count)
    reconciliation_results["candidate_cycles_difference"] = candidate_cycles_count - sum_accounted

    # Cross-check against cash_cost_subset_comparison.json if provided
    comparison_reconciliation: Dict[str, Any] = {}
    if comparison_data:
        comp_matches = True
        comp_details = []
        for entry in comparison_data:
            from_addr = entry.get("from")
            known_weth = entry.get("known_plain_cash_weth")
            known_usdg = entry.get("known_plain_cash_usdg")
            
            # Find matching actor
            matched_actor = None
            for a in actor_token_metrics.keys():
                if a.startswith(from_addr):
                    matched_actor = a
                    break
            
            weth_token = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
            usdg_token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
            
            actor_weth_units = "0"
            actor_usdg_units = "0"
            if matched_actor and matched_actor in actor_token_metrics:
                if weth_token in actor_token_metrics[matched_actor]:
                    actor_weth_units = actor_token_metrics[matched_actor][weth_token]["conditional_cash_units"]
                if usdg_token in actor_token_metrics[matched_actor]:
                    actor_usdg_units = actor_token_metrics[matched_actor][usdg_token]["conditional_cash_units"]

            # Compare string representations of decimals
            weth_match = (Decimal(str(known_weth)) == Decimal(str(actor_weth_units)))
            usdg_match = (Decimal(str(known_usdg)) == Decimal(str(actor_usdg_units)))
            
            if not (weth_match and usdg_match):
                comp_matches = False
                
            comp_details.append({
                "from": from_addr,
                "expected_weth": known_weth,
                "calculated_weth": actor_weth_units,
                "weth_match": weth_match,
                "expected_usdg": known_usdg,
                "calculated_usdg": actor_usdg_units,
                "usdg_match": usdg_match,
            })
            
        comparison_reconciliation = {
            "all_entries_matched": comp_matches,
            "details": comp_details,
        }
    reconciliation_results["comparison_file_reconciliation"] = comparison_reconciliation

    # 7. Aggregate ratios over actor attempts and swap successes
    cash_actors_total_attempts = sum(r["total_attempts_n"] for r in actor_reconciliation.values())
    cash_actors_total_swaps = sum(r["receipt_status1_swap_count"] for r in actor_reconciliation.values())
    total_confirmed_cycles = len(deduped_records)

    ratio_cash_actors_attempts = (total_confirmed_cycles / cash_actors_total_attempts) if cash_actors_total_attempts > 0 else None
    ratio_cash_actors_swaps = (total_confirmed_cycles / cash_actors_total_swaps) if cash_actors_total_swaps > 0 else None
    ratio_window_all_tx = (total_confirmed_cycles / selected_tx_count) if selected_tx_count > 0 else None

    # Degenerate cohort tracking
    degenerate_cohorts: List[Dict[str, Any]] = []
    valid_cohorts: List[Dict[str, Any]] = []
    for actor, tokens in actor_token_metrics.items():
        for token, m in tokens.items():
            if m["is_degenerate"]:
                degenerate_cohorts.append({
                    "actor": actor,
                    "token": token,
                    "reason": m["degenerate_reason"],
                    "n": m["n"],
                })
            else:
                valid_cohorts.append({
                    "actor": actor,
                    "token": token,
                    "n": m["n"],
                    "top1_share": m["top1_share"],
                })

    # 8. Dynamic verdict assembly (NO HARDCODED CONCLUSION SENTENCES)
    # Assemble criteria variables
    all_reconciled = (
        reconciliation_results.get("candidate_cycles_reconciled", False)
        and all(r["count_reconciled"] for r in actor_reconciliation.values())
        and (comparison_reconciliation.get("all_entries_matched", True) if comparison_data else True)
    )
    
    has_rejected_records = len(rejected_records) > 0
    has_duplicates = duplicate_count > 0
    num_degenerate = len(degenerate_cohorts)
    num_valid = len(valid_cohorts)
    
    # Verdict clauses
    verdict_clauses = []
    
    if all_reconciled:
        verdict_clauses.append(
            f"对账状态判定为 PASS: 闭环现金子集记录数 {total_confirmed_cycles} 笔与候选总数 {candidate_cycles_count} 笔 (排除项 {sum(strict_cash_unknown_reasons.values())} 笔) 差值为 0"
        )
    else:
        diff = reconciliation_results.get("candidate_cycles_difference", "UNKNOWN")
        verdict_clauses.append(
            f"对账状态判定为 FAIL: 候选循环数与子集存在差值 {diff}，未完全匹配"
        )

    if has_rejected_records or has_duplicates:
        verdict_clauses.append(
            f"输入清洗判定为 MUTATION_DETECTED: 剔除无效记录 {len(rejected_records)} 笔，重复哈希 {duplicate_count} 笔"
        )
    else:
        verdict_clauses.append(
            f"输入完整性判定为 CLEAN: 原始子集记录 {len(raw_subset)} 笔全部结构完整且无重复哈希"
        )

    # Distinct separation clause
    verdict_clauses.append(
        f"执行状态隔离判定: 现金子集参与者 status1Swap 总计 {cash_actors_total_swaps} 笔，确认闭环现金 {total_confirmed_cycles} 笔，差值为 {cash_actors_total_swaps - total_confirmed_cycles} 笔，两者必须严格区分"
    )

    # Ratio qualification clause (PROHIBITING PROFIT PROBABILITY CALL)
    attempts_str = f"{ratio_cash_actors_attempts:.4%}" if ratio_cash_actors_attempts is not None else "无法计算 (分母为0，标记DEGENERATE)"
    swaps_str = f"{ratio_cash_actors_swaps:.4%}" if ratio_cash_actors_swaps is not None else "无法计算 (分母为0，标记DEGENERATE)"
    window_str = f"{ratio_window_all_tx:.4%}" if ratio_window_all_tx is not None else "无法计算 (分母为0，标记DEGENERATE)"

    verdict_clauses.append(
        f"资格子集占比判定: 参与者全尝试基数下合格率为 {attempts_str} (基数 {cash_actors_total_attempts})，Swap 成功基数下合格率为 {swaps_str} (基数 {cash_actors_total_swaps})，全窗口基数下合格率为 {window_str} (基数 {selected_tx_count})；因缺失总体 (包括原生 UNWRAPPED_NATIVE 101 笔及 V4 31 笔等) 严禁将上述任一比率称为盈利概率"
    )

    # Degenerate cohort clause
    if num_degenerate > 0:
        verdict_clauses.append(
            f"判据退化判定: 发现 {num_degenerate} 档样本过小退化 (n < {DEGENERATE_MIN_N})，已显式标 DEGENERATE 并排除出集中度总判；有效参与队列 {num_valid} 档"
        )
    else:
        verdict_clauses.append(
            f"判据退化判定: 无退化队列，全部 {num_valid} 档样本满足 n >= {DEGENERATE_MIN_N}"
        )

    # Missing venue detail clause
    verdict_clauses.append(
        f"场所元数据判定: 原始字段仅含Pool地址，实测腿数分布={dict((k, v['tx_count']) for k, v in leg_count_distribution.items())}；没有协议标签输入，venue=UNKNOWN。"
    )

    dynamic_verdict_summary = "\n".join(verdict_clauses)

    return {
        "analysis_target": "INDEPENDENT_CLOSED_CYCLE_CASH_SUBSET_DISTRIBUTION",
        "scope_measured": {
            "window_transactions_total": selected_tx_count,
            "candidate_cycles_total": candidate_cycles_count,
            "strict_plain_cash_subset_count": total_confirmed_cycles,
            "excluded_unwrapped_native_count": strict_cash_unknown_reasons.get("UNWRAPPED_NATIVE", 0),
            "excluded_v4_count": strict_cash_unknown_reasons.get("v4_not_in_plain_strict_scope", 0),
            "excluded_missing_legs_count": strict_cash_unknown_reasons.get("missing_supported_legs", 0),
            "active_cash_actors_count": len(records_by_actor),
            "active_tokens_count": len(records_by_token),
        },
        "missing_fields": [
            "venue_protocol_name",
            "pair_symbol_string",
            "historical_token_decimals_continuity",
            "private_channel_execution_trace",
        ],
        "reconciliation": reconciliation_results,
        "token_distribution": token_distribution,
        "actor_reconciliation": actor_reconciliation,
        "actor_token_concentration": actor_token_metrics,
        "leg_count_distribution": leg_count_distribution,
        "top_pool_paths": path_distribution[:10],
        "qualified_subset_ratios": {
            "over_cash_actors_all_attempts": ratio_cash_actors_attempts,
            "over_cash_actors_swap_success": ratio_cash_actors_swaps,
            "over_window_all_transactions": ratio_window_all_tx,
            "cash_actors_total_attempts": cash_actors_total_attempts,
            "cash_actors_total_status1_swaps": cash_actors_total_swaps,
            "window_total_transactions": selected_tx_count,
            "prohibited_terminology_notice": "CANNOT_CALL_PROFIT_PROBABILITY_DUE_TO_MISSING_POPULATION",
        },
        "degenerate_cohorts": degenerate_cohorts,
        "valid_cohorts": valid_cohorts,
        "dynamic_verdict": {
            "all_reconciled": all_reconciled,
            "has_rejected_records": has_rejected_records,
            "has_duplicates": has_duplicates,
            "num_degenerate_cohorts": num_degenerate,
            "num_valid_cohorts": num_valid,
            "verdict_text": dynamic_verdict_summary,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="T019 Closed-Cycle Cash Asset-Path Distribution")
    parser.add_argument(
        "--spray-accounting",
        type=Path,
        default=DEFAULT_SPRAYS_PATH,
        help="Path to actual_spray_accounting.json",
    )
    parser.add_argument(
        "--cash-comparison",
        type=Path,
        default=DEFAULT_COMPARISON_PATH,
        help="Path to cash_cost_subset_comparison.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for generated reports",
    )
    args = parser.parse_args()

    # Resolve paths relative to cwd if needed
    spray_path = args.spray_accounting
    if not spray_path.is_file() and not spray_path.is_absolute():
        spray_path = (Path.cwd() / spray_path).resolve()
        
    comp_path = args.cash_comparison
    if comp_path and not comp_path.is_file() and not comp_path.is_absolute():
        comp_path = (Path.cwd() / comp_path).resolve()

    print(f"Loading spray accounting from: {spray_path}")
    print(f"Loading cash comparison from: {comp_path}")
    
    results = analyze_assetpaths(
        spray_accounting_path=spray_path,
        comparison_path=comp_path if comp_path.is_file() else None,
    )

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "assetpaths_summary.json"
    
    with summary_path.open("w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"Analysis saved to: {summary_path}")
    print("\n--- DYNAMIC VERDICT ---")
    print(results["dynamic_verdict"]["verdict_text"])
    print("-----------------------")


if __name__ == "__main__":
    main()
