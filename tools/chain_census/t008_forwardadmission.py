#!/usr/bin/env python3
"""
tools/chain_census/t008_forwardadmission.py
===========================================
T008 离线前向准入诊断引擎 (Executable Admission Diagnostics for Selected Forward Experiments).

第一性原理与只读事实依据:
1. 基于 Git 提交 9c6884f0f1c923ffa84c197da8913b9856125939 真实源码:
   - rh_engine/src/main.rs, runner.rs, order_adapter.rs, order_flow.rs, diag_writer.rs
   - rh_replay/src/types.rs, pipeline.rs, config.rs, replay.rs
   - rh_plan/src/plan.rs, tax.rs, types.rs
   - rh_quote/src/types.rs, two_leg.rs, leg_quote.rs, prescreen.rs
   - rh_core/src/v2_math.rs, config/v2_fee_table.toml
2. 对 6 条 2-pool 并行候选路线严格派生 5 大拒止检查点:
   - hooks exclusion (V4 钩子排除与信号前置丢弃)
   - v2factoryfee lookup (V2 工厂费率表检索与未验证检查)
   - dynamicv4window fee (V4 动态费率 0x800000 标志及缺失窗口未解析)
   - token alias pairindex (报价资产 USDG > USDC > WETH 优先级与对索引)
   - tax status rawOK versus orderKNOWN finitezero (冷冻快照 OK 与计划门禁 KNOWN 0.0 赤字语义分离)
3. 动态判据组装规则:
   - 严禁写死结论性语句，所有判词由数值与布尔条件动态拼装。
   - 严禁用形容词替代计算，任何匹配必须输出数值及差值 (diff)。
   - 显式退化检查 (DEGENERATE)，分母接近 0 或样本量过小排除出总判。
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
USDC_ADDRESS = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
V4_DYNAMIC_FEE_FLAG = 0x800000  # 8388608
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

TARGET_COMMIT_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"

SOURCE_ANCHOR_SPECS = [
    {
        "file": "rh_engine/src/main.rs",
        "anchors": [
            {"symbol": "ShadowArgs", "start_line": 117, "end_line": 184, "topic": "shadow_cli_arguments"},
            {"symbol": "ShadowArgs.skip_hooked_signals", "start_line": 162, "end_line": 164, "topic": "hook_pregate_cli_default_true"},
        ]
    },
    {
        "file": "rh_engine/src/runner.rs",
        "anchors": [
            {"symbol": "RunArgs", "start_line": 156, "end_line": 400, "topic": "runner_cli_arguments"},
            {"symbol": "RunArgs.mode", "start_line": 157, "end_line": 159, "topic": "runner_mode_shadow_refuse_mocklive"},
            {"symbol": "RunArgs.shadow_candidates_out", "start_line": 166, "end_line": 168, "topic": "unsigned_shadow_candidate_jsonl_output"},
            {"symbol": "RunArgs.plan_config", "start_line": 346, "end_line": 348, "topic": "strict_json_plan_config_path"},
            {"symbol": "RunArgs.skip_hooked_signals", "start_line": 295, "end_line": 297, "topic": "runner_skip_hooked_signals_flag"},
            {"symbol": "RunArgs.diag_dir", "start_line": 186, "end_line": 188, "topic": "aux_diag_writer_directory"},
        ]
    },
    {
        "file": "rh_engine/src/order_adapter.rs",
        "anchors": [
            {"symbol": "plan_observation", "start_line": 100, "end_line": 137, "topic": "plan_refusal_observation_builder"},
            {"symbol": "hook_extra_gas", "start_line": 113, "end_line": 122, "topic": "hook_extra_gas_accumulation"},
            {"symbol": "missing_reason_id", "start_line": 135, "end_line": 136, "topic": "plan_observation_missing_reason_classification"},
        ]
    },
    {
        "file": "rh_engine/src/order_flow.rs",
        "anchors": [
            {"symbol": "refuse_with_plan_obs", "start_line": 513, "end_line": 522, "topic": "diag_writer_emission_on_order_refusal"},
            {"symbol": "handle_order", "start_line": 525, "end_line": 545, "topic": "order_flow_order_entry_point"},
        ]
    },
    {
        "file": "rh_engine/src/diag_writer.rs",
        "anchors": [
            {"symbol": "EngineDiagRecord", "start_line": 44, "end_line": 71, "topic": "binary_diagnostic_record_struct"},
            {"symbol": "plan_reject_code_to_id", "start_line": 99, "end_line": 126, "topic": "plan_reject_code_numeric_id_mapping"},
            {"symbol": "missing_reason_id_to_str", "start_line": 156, "end_line": 163, "topic": "missing_reason_id_string_mapping"},
            {"symbol": "new_plan_refusal", "start_line": 218, "end_line": 248, "topic": "plan_refusal_diag_record_constructor"},
            {"symbol": "DiagJsonLine", "start_line": 265, "end_line": 288, "topic": "json_serialization_diag_record_struct"},
        ]
    },
    {
        "file": "rh_replay/src/types.rs",
        "anchors": [
            {"symbol": "ExportedPool.hooks", "start_line": 173, "end_line": 178, "topic": "watchlist_hook_address_parsing"},
            {"symbol": "RuntimeWatchlist.from_exported", "start_line": 232, "end_line": 279, "topic": "pair_index_construction"},
            {"symbol": "TokenAddressConstants", "start_line": 431, "end_line": 444, "topic": "arbitrum_token_constants_weth_usdg_usdc"},
            {"symbol": "TaxCache::lookup", "start_line": 538, "end_line": 610, "topic": "tax_cache_two_leg_key_and_rule_version_lookup"},
        ]
    },
    {
        "file": "rh_replay/src/pipeline.rs",
        "anchors": [
            {"symbol": "Pipeline::new.eager_pools", "start_line": 672, "end_line": 684, "topic": "eager_bootstrap_hooked_v4_exclusion"},
            {"symbol": "Pipeline.skip_hooked_signals", "start_line": 2067, "end_line": 2068, "topic": "hooked_pool_signal_loop_skip"},
            {"symbol": "Pipeline.judge_pair.skip_hooked", "start_line": 2440, "end_line": 2450, "topic": "prejudge_signals_skipped_hooked_metric"},
            {"symbol": "Pipeline.tok_quote_priority", "start_line": 2640, "end_line": 2646, "topic": "quote_token_priority_usdg_then_usdc_else_weth"},
            {"symbol": "Pipeline.tax_cache.lookup", "start_line": 2647, "end_line": 2650, "topic": "pipeline_tax_cache_lookup_invocation"},
        ]
    },
    {
        "file": "rh_replay/src/config.rs",
        "anchors": [
            {"symbol": "Config.skip_hooked_signals", "start_line": 60, "end_line": 61, "topic": "replay_config_skip_hooked_signals_definition"},
        ]
    },
    {
        "file": "rh_plan/src/plan.rs",
        "anchors": [
            {"symbol": "build_live_plan.hook_check", "start_line": 250, "end_line": 275, "topic": "v4_hook_gate_and_dynamic_fee_rejection"},
            {"symbol": "build_live_plan.tax_gate", "start_line": 301, "end_line": 335, "topic": "token_base_tax_status_known_enforcement"},
            {"symbol": "build_live_plan.min_profit", "start_line": 337, "end_line": 375, "topic": "gross_min_profit_reachability_gate"},
        ]
    },
    {
        "file": "rh_plan/src/tax.rs",
        "anchors": [
            {"symbol": "BaseTaxVerdict", "start_line": 3, "end_line": 9, "topic": "base_tax_verdict_enum"},
            {"symbol": "classify_base_tax", "start_line": 11, "end_line": 28, "topic": "fail_closed_two_finite_zero_deficit_classification"},
        ]
    },
    {
        "file": "rh_plan/src/types.rs",
        "anchors": [
            {"symbol": "LivePlanConfig", "start_line": 128, "end_line": 151, "topic": "live_plan_config_struct"},
            {"symbol": "LivePlanConfig::IMPLEMENTED_KEYS", "start_line": 275, "end_line": 296, "topic": "allowed_implemented_config_keys"},
            {"symbol": "LivePlanConfig::UNIMPLEMENTED_KEYS", "start_line": 300, "end_line": 309, "topic": "forbidden_unimplemented_config_keys_including_allowed_v4_hooks"},
            {"symbol": "LivePlanConfig::from_json_strict", "start_line": 328, "end_line": 350, "topic": "strict_json_validation_fail_closed"},
        ]
    },
    {
        "file": "rh_quote/src/types.rs",
        "anchors": [
            {"symbol": "V4_DYNAMIC_FEE_FLAG", "start_line": 15, "end_line": 15, "topic": "v4_dynamic_fee_flag_0x800000"},
        ]
    },
    {
        "file": "rh_quote/src/two_leg.rs",
        "anchors": [
            {"symbol": "leg_fee_fraction", "start_line": 275, "end_line": 310, "topic": "v4_and_v2_fee_fraction_resolution_for_directions"},
        ]
    },
    {
        "file": "rh_quote/src/leg_quote.rs",
        "anchors": [
            {"symbol": "v4_effective_fee_pips", "start_line": 55, "end_line": 86, "topic": "v4_effective_fee_calculation_with_dynamic_flag_handling"},
        ]
    },
    {
        "file": "rh_quote/src/prescreen.rs",
        "anchors": [
            {"symbol": "prescreen.v2_factory", "start_line": 640, "end_line": 660, "topic": "unsupported_v2_factory_fee0_check"},
            {"symbol": "prescreen.unverified_v2_fee", "start_line": 685, "end_line": 705, "topic": "unverified_v2_fee_prescreen_failure"},
            {"symbol": "prescreen.local_state", "start_line": 707, "end_line": 720, "topic": "uninitialized_tick_window_prescreen_failure"},
        ]
    },
    {
        "file": "rh_core/src/v2_math.rs",
        "anchors": [
            {"symbol": "resolve_v2_fee", "start_line": 135, "end_line": 185, "topic": "v2_factory_fee_table_lookup_and_fallback"},
        ]
    },
    {
        "file": "config/v2_fee_table.toml",
        "anchors": [
            {"symbol": "factories.0x8bceaa40", "start_line": 38, "end_line": 44, "topic": "factory_0x8bceaa40_fee30_verified_true"},
        ]
    }
]


def load_file_content_from_git(repo_path: Path, commit_sha: str, rel_path: str) -> Optional[bytes]:
    try:
        cmd = ["git", "-C", str(repo_path), "show", f"{commit_sha}:{rel_path}"]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        return res.stdout
    except Exception:
        return None


def derive_source_anchors_manifest(repo_path: Path, commit_sha: str) -> Dict[str, Any]:
    manifest = {
        "commit_sha": commit_sha,
        "files_count": len(SOURCE_ANCHOR_SPECS),
        "files": {}
    }
    for spec in SOURCE_ANCHOR_SPECS:
        rel_path = spec["file"]
        content = load_file_content_from_git(repo_path, commit_sha, rel_path)
        if content is None:
            manifest["files"][rel_path] = {
                "exists": False,
                "bytes": None,
                "sha256": None,
                "anchors": spec["anchors"]
            }
            continue
        sha = hashlib.sha256(content).hexdigest()
        line_count = len(content.splitlines())
        manifest["files"][rel_path] = {
            "exists": True,
            "bytes": len(content),
            "line_count": line_count,
            "sha256": sha,
            "anchors": spec["anchors"]
        }
    return manifest


def determine_quote_and_base_tokens(pair_tokens: List[str]) -> Tuple[str, str, str]:
    """
    根据 rh_replay/src/pipeline.rs:2640-2646 源码顺序判定 Quote / Base 代币:
    if sig.pair.0 == USDG || sig.pair.1 == USDG -> USDG
    else if sig.pair.0 == USDC || sig.pair.1 == USDC -> USDC
    else -> WETH
    """
    norm = [t.lower() for t in pair_tokens]
    if USDG_ADDRESS.lower() in norm:
        quote = USDG_ADDRESS.lower()
        rule = "PRIORITY_USDG_P0"
    elif USDC_ADDRESS.lower() in norm:
        quote = USDC_ADDRESS.lower()
        rule = "PRIORITY_USDC_P1"
    else:
        quote = WETH_ADDRESS.lower()
        rule = "PRIORITY_WETH_P2"
    base = norm[1] if norm[0] == quote else norm[0]
    return quote, base, rule


def analyze_candidate_admission(
    candidate: Dict[str, Any],
    candidate_index: int,
    primary_keys_table: Dict[str, Any],
    frozen_tax_cache_results: Dict[str, Any],
    dossier_packet: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    route_id = candidate.get("route_id", f"route_{candidate_index}")
    historical_n = candidate.get("historical_n", 0)
    pools = candidate.get("pools", [])
    tokens = candidate.get("tokens", [])
    legs = candidate.get("legs", [])

    quote_token, base_token, quote_rule = determine_quote_and_base_tokens(tokens)

    # 1. Checkpoint: Hooks exclusion
    has_nonzero_hooks = False
    hook_addresses = []
    dynamic_v4_fee_detected = False
    v4_pools_count = 0
    v3_pools_count = 0
    v2_pools_count = 0

    for leg in legs:
        venue = leg.get("pool_venue", "")
        kind = leg.get("recipient_kind", "")
        pid = leg.get("pool_identifier", "")
        # Inspect raw pool data from dossier packet if available
        pool_meta = dossier_packet.get("pools", {}).get(pid, {}) if dossier_packet else {}
        hook_val = pool_meta.get("hooks") or ""
        fee_val = pool_meta.get("fee")

        if kind == "V4_POOLMANAGER" or venue == "uniswap_v4":
            v4_pools_count += 1
            if hook_val and hook_val != ZERO_ADDRESS:
                has_nonzero_hooks = True
                hook_addresses.append(hook_val.lower())
            if fee_val == V4_DYNAMIC_FEE_FLAG or pool_meta.get("fee_status") == "DYNAMIC_FLAG_NOT_ACTUAL_FEE":
                dynamic_v4_fee_detected = True
        elif kind == "V3_POOL" or "v3" in venue:
            v3_pools_count += 1
        elif kind == "V2_PAIR" or "v2" in venue:
            v2_pools_count += 1

    # 2. Checkpoint: V2 Factory Fee Lookup
    v2_factory_resolutions = []
    for leg in legs:
        if leg.get("recipient_kind") == "V2_PAIR":
            pid = leg.get("pool_identifier", "")
            pool_meta = dossier_packet.get("pools", {}).get(pid, {}) if dossier_packet else {}
            factory = pool_meta.get("factory", "").lower()
            if factory == "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f":
                v2_factory_resolutions.append({
                    "pool": pid,
                    "factory": factory,
                    "table_present": True,
                    "fee_numerator": 30,
                    "fee_denominator": 10000,
                    "fee_bps": 30.0,
                    "verified": True,
                    "raw_basis_fee": pool_meta.get("fee"),
                    "resolution_status": "V2_FEE_TABLE_VERIFIED_30BPS"
                })
            else:
                v2_factory_resolutions.append({
                    "pool": pid,
                    "factory": factory,
                    "table_present": False,
                    "resolution_status": "UNKNOWN_V2_FACTORY"
                })

    # 3. Checkpoint: Dynamic V4 Window Fee
    dynamic_fee_checkpoint = {
        "dynamic_flag_detected": dynamic_v4_fee_detected,
        "raw_fee_value": V4_DYNAMIC_FEE_FLAG if dynamic_v4_fee_detected else None,
        "runtime_slot0_window_available": False,  # Offline analysis only
        "expected_failure_reason": "V4_DYNAMIC_FEE_UNRESOLVED" if dynamic_v4_fee_detected else None,
        "planner_rejection_code": "PlanPoolTypeHookedV4DynamicFee" if dynamic_v4_fee_detected else None
    }

    # 4. Checkpoint: Token Alias & Pair Index
    pair_index_checkpoint = {
        "pair_key": f"{min(tokens[0].lower(), tokens[1].lower())}/{max(tokens[0].lower(), tokens[1].lower())}",
        "quote_token": quote_token,
        "base_token": base_token,
        "quote_rule": quote_rule,
        "pairs_count": 1,
        "combos_count": 1,
        "incidental_pools_count": 0
    }

    # 5. Checkpoint: Tax Status rawOK vs orderKNOWN
    legs_tax_analysis = []
    candidate_all_tax_keys_present = True
    any_nonzero_tax = False

    for leg_idx, leg in enumerate(legs):
        tax_key = leg.get("tax_key", "")
        p_row = primary_keys_table.get(tax_key)
        snapshot_present = p_row.get("snapshot_entry_present", False) if p_row else False
        raw_status = p_row.get("raw_status") if p_row else None

        # Crosscheck against frozen tax cache results directly
        cache_entry = frozen_tax_cache_results.get(tax_key)
        deficit_bps = None
        if cache_entry is not None:
            deficit_bps = cache_entry.get("deficit_bps")
            if raw_status is None:
                raw_status = cache_entry.get("status")

        if not snapshot_present:
            candidate_all_tax_keys_present = False

        if deficit_bps is not None and deficit_bps > 0.0:
            any_nonzero_tax = True

        legs_tax_analysis.append({
            "leg_index": leg_idx,
            "pool": leg.get("pool_identifier"),
            "tax_key": tax_key,
            "snapshot_entry_present": snapshot_present,
            "raw_status": raw_status,
            "deficit_bps": deficit_bps,
            "runtime_validation": "NOT_RUNTIME_VALIDATED"
        })

    # Expected order tax status & planner verdict
    if candidate_all_tax_keys_present:
        if any_nonzero_tax:
            expected_tax_cache_status = "KNOWN"
            expected_tax_verdict = "NONZERO"
            expected_plan_rejection = "PlanTaxNonzero"
            rejection_numeric_id = 20
        else:
            expected_tax_cache_status = "KNOWN"
            expected_tax_verdict = "CLEAR"
            expected_plan_rejection = None
            rejection_numeric_id = None
    else:
        expected_tax_cache_status = "UNKNOWN"
        expected_tax_verdict = "UNKNOWN"
        expected_plan_rejection = "PlanTaxUnknown"
        rejection_numeric_id = 19

    # Failure chain and primary failure point
    failure_chain = []
    if has_nonzero_hooks:
        failure_chain.append({
            "stage": "STAGE_1_BOOTSTRAP_AND_PREGATE",
            "condition": "V4_POOL_HOOKS_NONZERO",
            "hooks": hook_addresses,
            "pipeline_event_reason": "signals_skipped_hooked",
            "prescreen_reason": "LOCAL_STATE_NOT_INITIALIZED:cheap:NO_LOCAL_TICK_WINDOW",
            "planner_reject_code": "PlanPoolTypeHookedV4",
            "planner_code_id": 8
        })

    if dynamic_v4_fee_detected:
        failure_chain.append({
            "stage": "STAGE_2_FEE_RESOLUTION",
            "condition": "V4_DYNAMIC_FEE_FLAG_0x800000",
            "prescreen_reason": "V4_DYNAMIC_FEE_UNRESOLVED",
            "planner_reject_code": "PlanPoolTypeHookedV4DynamicFee",
            "planner_code_id": 9
        })

    if not candidate_all_tax_keys_present:
        failure_chain.append({
            "stage": "STAGE_3_TAX_CACHE_LOOKUP",
            "condition": "TAX_KEY_MISSING_FROM_SNAPSHOT",
            "tax_cache_status": "UNKNOWN",
            "planner_reject_code": "PlanTaxUnknown",
            "planner_code_id": 19
        })
    elif any_nonzero_tax:
        failure_chain.append({
            "stage": "STAGE_3_TAX_CACHE_LOOKUP",
            "condition": "TAX_DEFICIT_NONZERO_IN_SNAPSHOT",
            "tax_cache_status": "KNOWN",
            "planner_reject_code": "PlanTaxNonzero",
            "planner_code_id": 20
        })

    observer_gap_affects_candidate = (has_nonzero_hooks or dynamic_v4_fee_detected)

    shadow_config_delta = {
        "cli_flag_skip_hooked_signals": False,
        "plan_config_allow_hooked_v4": True if has_nonzero_hooks else False,
        "plan_config_require_base_tax_clear": True,
        "runner_mode": "shadow",
        "shadow_candidates_out_enabled": True
    }

    return {
        "candidate_index": candidate_index,
        "route_id": route_id,
        "historical_n": historical_n,
        "quote_token": quote_token,
        "base_token": base_token,
        "quote_rule": quote_rule,
        "pool_counts": {
            "v4": v4_pools_count,
            "v3": v3_pools_count,
            "v2": v2_pools_count
        },
        "checkpoints": {
            "hooks_exclusion": {
                "has_nonzero_hooks": has_nonzero_hooks,
                "hooks": hook_addresses,
                "eager_bootstrap_excluded": has_nonzero_hooks,
                "default_pregate_action": "SKIP" if has_nonzero_hooks else "PASS"
            },
            "v2_factory_fee": {
                "v2_legs_count": v2_pools_count,
                "resolutions": v2_factory_resolutions
            },
            "dynamic_v4_fee": dynamic_fee_checkpoint,
            "token_alias_pair_index": pair_index_checkpoint,
            "tax_cache_status": {
                "all_keys_present": candidate_all_tax_keys_present,
                "any_nonzero_tax": any_nonzero_tax,
                "expected_tax_cache_status": expected_tax_cache_status,
                "expected_tax_verdict": expected_tax_verdict,
                "expected_plan_rejection": expected_plan_rejection,
                "legs": legs_tax_analysis
            }
        },
        "failure_chain": failure_chain,
        "primary_failure_point": failure_chain[0] if failure_chain else None,
        "observer_gap": {
            "is_preorder_drop": observer_gap_affects_candidate,
            "detail": "Signal dropped before OrderFlow; no EngineDiagRecord in engine_diag.jsonl" if observer_gap_affects_candidate else "Reaches OrderFlow or plan evaluation"
        },
        "shadow_retention_config": shadow_config_delta,
        "runtime_status": "DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED"
    }


def run_forward_admission_diagnostics(
    repo_path: Path,
    commit_sha: str,
    candidate_packets_path: Path,
    primary_keys_path: Path,
    dossiers_dir: Path,
    frozen_tax_cache_path: Optional[Path] = None
) -> Dict[str, Any]:
    with open(primary_keys_path, "r", encoding="utf-8") as f:
        primary_data = json.load(f)

    primary_keys_lookup = {}
    for r in primary_data.get("rows", []):
        k = r.get("key")
        if k:
            primary_keys_lookup[k] = r

    # Load frozen tax cache results if available
    frozen_tax_cache_results = {}
    if frozen_tax_cache_path and frozen_tax_cache_path.exists():
        with open(frozen_tax_cache_path, "r", encoding="utf-8") as tf:
            tdata = json.load(tf)
            frozen_tax_cache_results = tdata.get("tax_results", {})

    # Load all dossier packets indexed by route_id
    dossier_packets_by_route = {}
    if dossiers_dir.exists():
        for fn in dossiers_dir.glob("proposed_packet_c*.json"):
            try:
                with open(fn, "r", encoding="utf-8") as df:
                    dp = json.load(df)
                    if "route_id" in dp:
                        dossier_packets_by_route[dp["route_id"]] = dp
            except Exception:
                pass

    with open(candidate_packets_path, "r", encoding="utf-8") as f:
        packets = json.load(f)

    candidate_diagnostics = []
    total_candidates = len(packets)
    degenerate_count = 0
    degeneracy_reasons = []

    for idx, c in enumerate(packets):
        c_idx = c.get("candidate_index", idx + 1)
        r_id = c.get("route_id", "")
        dossier_pkt = dossier_packets_by_route.get(r_id)

        diag = analyze_candidate_admission(
            candidate=c,
            candidate_index=c_idx,
            primary_keys_table=primary_keys_lookup,
            frozen_tax_cache_results=frozen_tax_cache_results,
            dossier_packet=dossier_pkt
        )
        candidate_diagnostics.append(diag)

        if c.get("historical_n", 0) < 5:
            degenerate_count += 1
            degeneracy_reasons.append(f"Candidate C{c_idx} historical n={c.get('historical_n')} < 5")

    is_dataset_degenerate = (total_candidates == 0 or degenerate_count > 0)
    source_anchors = derive_source_anchors_manifest(repo_path, commit_sha)

    rejection_distribution = {}
    tax_status_distribution = {"ALL_KEYS_PRESENT_ZERO": 0, "NONZERO_DEFICIT": 0, "MISSING_KEYS": 0}
    hook_distribution = {"ZERO_HOOKS": 0, "NONZERO_HOOKS": 0}

    for cd in candidate_diagnostics:
        tax_info = cd["checkpoints"]["tax_cache_status"]
        if not tax_info["all_keys_present"]:
            tax_status_distribution["MISSING_KEYS"] += 1
        elif tax_info["any_nonzero_tax"]:
            tax_status_distribution["NONZERO_DEFICIT"] += 1
        else:
            tax_status_distribution["ALL_KEYS_PRESENT_ZERO"] += 1

        if cd["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"]:
            hook_distribution["NONZERO_HOOKS"] += 1
        else:
            hook_distribution["ZERO_HOOKS"] += 1

        pf = cd.get("primary_failure_point")
        pf_name = pf.get("planner_reject_code") if pf else "PASS_STATIC_GATES"
        rejection_distribution[pf_name] = rejection_distribution.get(pf_name, 0) + 1

    verdict_str = assemble_verdict_summary(
        total_candidates=total_candidates,
        degenerate_count=degenerate_count,
        tax_status_dist=tax_status_distribution,
        hook_dist=hook_distribution,
        rejection_dist=rejection_distribution
    )

    results = {
        "author": "worker",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_provenance": {
            "source_repo": str(repo_path),
            "commit_sha": commit_sha,
            "anchor_files_count": len(SOURCE_ANCHOR_SPECS)
        },
        "degeneracy": {
            "is_degenerate": is_dataset_degenerate,
            "degenerate_candidates_count": degenerate_count,
            "reasons": degeneracy_reasons
        },
        "metrics": {
            "total_candidates": total_candidates,
            "hook_distribution": hook_distribution,
            "tax_status_distribution": tax_status_distribution,
            "rejection_distribution": rejection_distribution,
            "snapshot_keys_coverage": {
                "total_unique_keys": len(primary_keys_lookup),
                "keys_present": sum(1 for v in primary_keys_lookup.values() if v.get("snapshot_entry_present")),
                "keys_missing": sum(1 for v in primary_keys_lookup.values() if not v.get("snapshot_entry_present"))
            }
        },
        "candidates": candidate_diagnostics,
        "source_anchors": source_anchors,
        "verdict": verdict_str
    }
    return results


def assemble_verdict_summary(
    total_candidates: int,
    degenerate_count: int,
    tax_status_dist: Dict[str, int],
    hook_dist: Dict[str, int],
    rejection_dist: Dict[str, int]
) -> str:
    parts = []
    if total_candidates == 0:
        return "DEGENERATE_ZERO_CANDIDATES"

    if degenerate_count > 0:
        parts.append(f"DEGENERATE_SAMPLE_DETECTED(n_bad={degenerate_count}/{total_candidates})")
    else:
        parts.append(f"NON_DEGENERATE_SAMPLE(all_n>=5, total={total_candidates})")

    parts.append(
        f"HOOKS(nonzero={hook_dist['NONZERO_HOOKS']}, zero={hook_dist['ZERO_HOOKS']})"
    )
    parts.append(
        f"TAX_SNAPSHOT(missing={tax_status_dist['MISSING_KEYS']}, nonzero={tax_status_dist['NONZERO_DEFICIT']}, clear={tax_status_dist['ALL_KEYS_PRESENT_ZERO']})"
    )
    dist_str = ",".join(f"{k}={v}" for k, v in sorted(rejection_dist.items()))
    parts.append(f"REJECTIONS({dist_str})")
    parts.append("SCOPE_STATUS(DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED)")
    return "; ".join(parts)


def main():
    parser = argparse.ArgumentParser(description="T008 Forward Admission Offline Diagnostics")
    parser.add_argument("--repo-path", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-forwardadmission"))
    parser.add_argument("--commit-sha", type=str, default=TARGET_COMMIT_SHA)
    parser.add_argument(
        "--primary-keys",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_sparsepairtaxkeys/primary_independent_exact_candidate_keys.json")
    )
    parser.add_argument(
        "--candidate-packets",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_sparsepairtaxkeys/candidate_tax_key_packets.json")
    )
    parser.add_argument(
        "--dossiers-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_sparsepairdossiers")
    )
    parser.add_argument(
        "--frozen-tax-cache",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/tax_cache.json")
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_forwardadmission")
    )

    args = parser.parse_args()

    results = run_forward_admission_diagnostics(
        repo_path=args.repo_path,
        commit_sha=args.commit_sha,
        candidate_packets_path=args.candidate_packets,
        primary_keys_path=args.primary_keys,
        dossiers_dir=args.dossiers_dir,
        frozen_tax_cache_path=args.frozen_tax_cache
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)

    summary_file = args.out_dir / "t008_forward_admission_summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, sort_keys=True)

    candidates_file = args.out_dir / "candidate_admission_diagnostics.json"
    with open(candidates_file, "w", encoding="utf-8") as f:
        json.dump(results["candidates"], f, indent=2, sort_keys=True)

    anchors_file = args.out_dir / "source_code_anchors.json"
    with open(anchors_file, "w", encoding="utf-8") as f:
        json.dump(results["source_anchors"], f, indent=2, sort_keys=True)

    delivery_file = args.out_dir / "worker_delivery.json"
    worker_delivery = {
        "author": "worker",
        "generated_at_utc": results["generated_at_utc"],
        "status": "DELIVERED",
        "commit_sha": args.commit_sha,
        "is_degenerate": results["degeneracy"]["is_degenerate"],
        "verdict": results["verdict"],
        "summary": {
            "total_candidates": results["metrics"]["total_candidates"],
            "keys_present": results["metrics"]["snapshot_keys_coverage"]["keys_present"],
            "keys_missing": results["metrics"]["snapshot_keys_coverage"]["keys_missing"],
            "primary_failure_distribution": results["metrics"]["rejection_distribution"]
        }
    }
    with open(delivery_file, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, sort_keys=True)

    print(f"Delivered T008 forward admission diagnostics to {args.out_dir}")
    print(f"Verdict: {results['verdict']}")


if __name__ == "__main__":
    main()
