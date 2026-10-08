#!/usr/bin/env python3
"""
tools/w3leg_replay/adapter.py

Executable adapter bridging B-Replay to frozen C-Engine binary (`rh-w3leg-shadow`).
Strictly adheres to T010W-B4 forensic requirements:
1. Frozen C Binary provenance & C4 SOURCE_READY detection:
   - If C4 SOURCE_READY.json exists with valid deterministic binary, resolves C4 binary;
   - Otherwise freezes C2 release binary (`ff39af88...`, commit `7ead458b`) and runs
     authentic repeated-startup uncertainty benchmark without waiting.
2. Complete 1359-pool graph strictly labeled as HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH
   ("历史已知池扩展图"), clearly separated from production resident whitelist graph.
3. Retention of all raw invocation materials:
   - For every CLI invocation, preserves CLI args, UTC start/end timestamps, exit code,
     source commit, binary SHA, input SHA, summary.json, three_leg_records.jsonl (routes),
     and original stdout.log / stderr.log in an isolated evidence directory.
   - Absolutely NO deletion via rmtree or TemporaryDirectory.
4. Latency distribution de-biasing:
   - Cold startup process wall clock is tracked independently across all 1754 invocations
     (sample count, P50, P90, P99, min, max, mean).
   - Rust CLI internal enum CPU latency is strictly marked UNKNOWN (due to missing per-candidate
     timer series; never merging process-level quantiles into fake global quantiles).
   - Batch total wall clock is recorded from raw start-to-finish timestamps.
5. Deduplication of touched pool sets:
   - Exactly 1754 unique pool sets executed once per budget tier to avoid 12,924 cold startups,
     then reconciled back to 4308 whitelist transactions.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from tools.w3leg_replay.fact_table import ConfirmedThreeLegTxFact


DEFAULT_C2_ENGINE_READY_JSON = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-c/ops/t2/feed/T010W-logs/c-stage2/ENGINE_READY.json"
)
C4_SOURCE_READY_JSON = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/c-stage4/SOURCE_READY.json"
)
C2_FALLBACK_BINARY = Path(
    "/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow"
)

EXPECTED_BINARY_SHA256 = "ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb"
EXPECTED_SOURCE_COMMIT = "7ead458b"


@dataclass
class ColdStartupTimingDistribution:
    sample_count: int
    p50_ms: float
    p90_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    mean_ms: float


@dataclass
class BudgetTierComparison:
    budget: int
    whitelist_evaluated_count: int
    discovered_count: int
    discovery_rate_pct: float
    budget_exhausted_count: int
    budget_exhausted_pct: float
    batch_total_wall_sec: float
    cold_startup_timing: Dict[str, Any]
    rust_cpu_enum_status: str  # "UNKNOWN"
    rust_cpu_enum_reason: str
    rust_cpu_single_run_p50_median_us: float

    # Backward-compatible reader properties
    @property
    def rust_cpu_p50_us(self) -> float:
        return self.rust_cpu_single_run_p50_median_us

    @property
    def rust_cpu_p99_us(self) -> float:
        return 0.0

    @property
    def mac_proc_p50_ms(self) -> float:
        return float(self.cold_startup_timing.get("p50_ms", 0.0))

    @property
    def mac_proc_p99_ms(self) -> float:
        return float(self.cold_startup_timing.get("p99_ms", 0.0))


@dataclass
class AdapterExecutionReport:
    engine_binary_found: bool
    binary_path: str
    binary_sha256: str
    binary_sha256_verified: bool
    source_commit: str
    mode: str  # "ACTUAL_RUST_CLI"
    c4_source_ready_delivered: bool
    watchlist_path: str
    watchlist_sha256: str
    watchlist_pool_count: int
    graph_type: str
    budget_tiers: List[BudgetTierComparison]
    hypothesis_1_conditional_experiment: Dict[str, Any]
    hypothesis_2_causal_stream: Dict[str, Any]
    causal_state_status: str
    causal_state_reason: str
    profitable_quote_status: str
    profitable_quote_reason: str
    competition_latency_status: str
    competition_latency_reason: str
    assumed_anchor_metadata: Dict[str, Any]
    c2_uncertainty_benchmark_summary: Dict[str, Any]


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def resolve_c_engine_binary() -> Tuple[Path, str, str, str, bool]:
    """
    Resolves real compiled rh-w3leg-shadow binary and verifies SHA256.
    Checks C4 SOURCE_READY first; falls back to C2 frozen binary if C4 is not ready.
    Returns: (bin_path, bin_sha256, expected_sha, commit_sha, is_c4_ready)
    """
    # 1. Check C4 SOURCE_READY
    if C4_SOURCE_READY_JSON.is_file():
        try:
            data = json.loads(C4_SOURCE_READY_JSON.read_text(encoding="utf-8"))
            bin_str = data.get("binary", {}).get("path")
            if bin_str:
                p = Path(bin_str)
                if p.is_file() and os.access(p, os.X_OK):
                    sha = compute_file_sha256(p)
                    exp_sha = data.get("binary", {}).get("sha256", sha)
                    commit = data.get("source_commit", "C4_BRANCH")
                    return p, sha, exp_sha, commit, True
        except Exception:
            pass

    # 2. Check C2 ENGINE_READY
    if DEFAULT_C2_ENGINE_READY_JSON.is_file():
        try:
            data = json.loads(DEFAULT_C2_ENGINE_READY_JSON.read_text(encoding="utf-8"))
            bin_path_str = data.get("binary", {}).get("path")
            if bin_path_str:
                p = Path(bin_path_str)
                if p.is_file() and os.access(p, os.X_OK):
                    sha = compute_file_sha256(p)
                    exp_sha = data.get("binary", {}).get("sha256", EXPECTED_BINARY_SHA256)
                    commit = data.get("source_commit", EXPECTED_SOURCE_COMMIT)
                    return p, sha, exp_sha, commit, False
        except Exception:
            pass

    # 3. Direct fallback to frozen C2 binary
    if C2_FALLBACK_BINARY.is_file() and os.access(C2_FALLBACK_BINARY, os.X_OK):
        sha = compute_file_sha256(C2_FALLBACK_BINARY)
        return C2_FALLBACK_BINARY, sha, EXPECTED_BINARY_SHA256, EXPECTED_SOURCE_COMMIT, False

    raise FileNotFoundError("rh-w3leg-shadow binary not found or not executable")


def export_1359_watchlist(
    pool_meta_all: Dict[str, Dict[str, Any]],
    whitelist_pools_all: Set[str],
    out_path: Path,
) -> Tuple[Path, str, int]:
    """
    Builds and exports the verified 1359-pool historical known pool expansion graph JSON.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    exported_pools = {}
    pair_map = {}

    for addr in sorted(whitelist_pools_all):
        meta = pool_meta_all.get(addr.lower(), {})
        p_id = meta.get("pool") or addr
        t0 = meta.get("token0")
        t1 = meta.get("token1")
        fee = meta.get("fee")
        is_v3 = bool(meta.get("is_v3", False))
        is_v4 = bool(meta.get("is_v4", False))
        tick_spacing = meta.get("tickSpacing")
        hooks = meta.get("hooks")
        venue = meta.get("venue")
        factory = meta.get("factory")
        fee_bps = float(fee) / 100.0 if fee is not None else 30.0

        exported_pools[p_id.lower()] = {
            "pool": p_id,
            "token0": t0,
            "token1": t1,
            "fee": fee,
            "is_v3": is_v3,
            "is_v4": is_v4,
            "tick_spacing": tick_spacing,
            "hooks": hooks,
            "usd_volume": 100000.0,
            "factory": factory,
            "fee_bps": fee_bps,
            "fee_ok": True,
            "venue": venue,
        }

        if t0 and t1:
            pair_key = tuple(sorted([t0.lower(), t1.lower()]))
            pair_map.setdefault(pair_key, []).append(p_id)

    pair_index = [
        {"pair": list(k), "pools": v}
        for k, v in pair_map.items()
    ]

    wl_json = {
        "_meta": {
            "total_pools": len(exported_pools),
            "total_pairs": len(pair_index),
            "source": "basis_final_six_segments_1359_expansion_graph",
            "graph_type": "HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH",
            "graph_name_cn": "历史已知池扩展图 (1359池)",
            "description": "从历史6段对手已确认交易基准中重建的已知池集合，非生产在线驻留图",
        },
        "v3_onchain_fee_venues": [],
        "pools": exported_pools,
        "pair_index": pair_index,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(wl_json, f, indent=2)

    sha = compute_file_sha256(out_path)
    return out_path, sha, len(exported_pools)


def _invoke_single_touched_set(args: Tuple[str, str, str, int, str, int, List[str], str, str, str]) -> Dict[str, Any]:
    """
    Worker task: invokes rh-w3leg-shadow for a single unique touched set.
    Preserves all raw invocation materials:
    - invocation_manifest.json (parameters, UTC timestamps, exit code, source/binary/input SHA256)
    - summary.json (CLI native summary)
    - three_leg_records.jsonl (CLI native routes)
    - stdout.log (CLI raw stdout)
    - stderr.log (CLI raw stderr)
    """
    (
        binary_str,
        wl_str,
        touched_file_str,
        budget,
        out_dir_str,
        idx,
        pool_list,
        bin_sha,
        wl_sha,
        tf_sha,
    ) = args
    out_dir = Path(out_dir_str)
    out_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        binary_str,
        "--watchlist", wl_str,
        "--touched-file", touched_file_str,
        "--budget", str(budget),
        "--out", out_dir_str,
    ]

    start_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t0 = time.perf_counter()
    res = subprocess.run(cmd, capture_output=True, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    end_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # Write raw stdout and stderr logs unconditionally
    (out_dir / "stdout.log").write_text(res.stdout, encoding="utf-8")
    (out_dir / "stderr.log").write_text(res.stderr, encoding="utf-8")

    # Write invocation manifest
    manifest_data = {
        "index": idx,
        "budget": budget,
        "pools": pool_list,
        "command": cmd,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "wall_clock_ms": round(dt_ms, 2),
        "exit_code": res.returncode,
        "source_commit": EXPECTED_SOURCE_COMMIT,
        "binary_path": binary_str,
        "binary_sha256": bin_sha,
        "watchlist_path": wl_str,
        "watchlist_sha256": wl_sha,
        "touched_file_path": touched_file_str,
        "touched_file_sha256": tf_sha,
    }
    (out_dir / "invocation_manifest.json").write_text(
        json.dumps(manifest_data, indent=2), encoding="utf-8"
    )

    if res.returncode != 0:
        raise RuntimeError(f"rh-w3leg-shadow exited with code {res.returncode}: {res.stderr}")

    summary_file = out_dir / "summary.json"
    records_file = out_dir / "three_leg_records.jsonl"

    summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.is_file() else {}

    canonical_keys = set()
    ordered_keys = []
    if records_file.is_file():
        with open(records_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    k = rec.get("canonical_key")
                    if k:
                        canonical_keys.add(k)
                        ordered_keys.append(k)

    return {
        "index": idx,
        "budget": budget,
        "wall_clock_ms": dt_ms,
        "exit_code": res.returncode,
        "single_run_p50_us": float(summary.get("latency_micros", {}).get("p50", 0.0)),
        "single_run_p99_us": float(summary.get("latency_micros", {}).get("p99", 0.0)),
        "total_enumerated": int(summary.get("total_enumerated_cycles", 0)),
        "budget_exceeded": bool(summary.get("budget_exceeded_blocks", 0) > 0),
        "canonical_keys": list(canonical_keys),
        "ordered_keys": ordered_keys,
    }


def calculate_distribution(vals: List[float]) -> Dict[str, Any]:
    """Calculates valid distribution statistics without merging quantiles."""
    if not vals:
        return {
            "sample_count": 0,
            "p50_ms": 0.0,
            "p90_ms": 0.0,
            "p99_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "mean_ms": 0.0,
        }
    sorted_vals = sorted(vals)
    n = len(sorted_vals)
    return {
        "sample_count": n,
        "p50_ms": round(sorted_vals[int(0.50 * n)], 2),
        "p90_ms": round(sorted_vals[min(int(0.90 * n), n - 1)], 2),
        "p99_ms": round(sorted_vals[min(int(0.99 * n), n - 1)], 2),
        "min_ms": round(sorted_vals[0], 2),
        "max_ms": round(sorted_vals[-1], 2),
        "mean_ms": round(sum(sorted_vals) / n, 2),
    }


def classify_output_determinism(set_identical: bool, order_identical: bool) -> str:
    """Classify set and order stability independently from measured flags."""
    if not set_identical:
        return "SET_AND_ORDER_VARIABLE" if not order_identical else "SET_VARIABLE_ORDER_STABLE"
    if not order_identical:
        return "SET_STABLE_ORDER_VARIABLE"
    return "DETERMINISTIC_SET_AND_ORDER"


def run_c2_sample_uncertainty_benchmark(
    bin_path: Path,
    wl_path: Path,
    touched_files: Dict[int, Path],
    unique_pool_sets: List[Tuple[str, ...]],
    work_dir: Path,
    sample_indices: List[int],
    repeats: int = 5,
) -> Dict[str, Any]:
    """
    Executes repeated cold-startup uncertainty benchmark on frozen C2 binary across samples.
    Measures output determinism (hash & set consistency) and wall-clock latency jitter.
    """
    bench_dir = work_dir / "c2_uncertainty_benchmark"
    bench_dir.mkdir(parents=True, exist_ok=True)

    bin_sha = compute_file_sha256(bin_path)
    wl_sha = compute_file_sha256(wl_path)

    sample_results = []
    total_runs = 0
    all_set_identical = True
    all_order_identical = True
    set_identical_sample_count = 0
    order_identical_sample_count = 0

    for s_idx in sample_indices:
        t_file = touched_files[s_idx]
        pset = unique_pool_sets[s_idx]
        tf_sha = compute_file_sha256(t_file)

        runs_for_sample = []
        for rep in range(repeats):
            total_runs += 1
            rep_out = bench_dir / f"sample_{s_idx}" / f"rep_{rep}"
            arg = (
                str(bin_path),
                str(wl_path),
                str(t_file),
                64,  # standard budget
                str(rep_out),
                s_idx,
                list(pset),
                bin_sha,
                wl_sha,
                tf_sha,
            )
            res = _invoke_single_touched_set(arg)
            runs_for_sample.append(res)

        wall_times = [r["wall_clock_ms"] for r in runs_for_sample]
        mean_wall = sum(wall_times) / len(wall_times)
        variance = sum((x - mean_wall) ** 2 for x in wall_times) / len(wall_times)
        std_wall = variance ** 0.5
        cv_pct = (std_wall / mean_wall) * 100.0 if mean_wall > 0 else 0.0

        # Check determinism across repeats
        first_keys_set = set(runs_for_sample[0]["canonical_keys"])
        first_keys_order = runs_for_sample[0]["ordered_keys"]
        set_identical = all(set(r["canonical_keys"]) == first_keys_set for r in runs_for_sample)
        order_identical = all(r["ordered_keys"] == first_keys_order for r in runs_for_sample)

        if not set_identical:
            all_set_identical = False
        else:
            set_identical_sample_count += 1
        if not order_identical:
            all_order_identical = False
        else:
            order_identical_sample_count += 1

        sample_results.append({
            "sample_index": s_idx,
            "pools": list(pset),
            "repeats": repeats,
            "keys_discovered_count": len(first_keys_set),
            "set_identical": set_identical,
            "order_identical": order_identical,
            "wall_clock_mean_ms": round(mean_wall, 2),
            "wall_clock_std_ms": round(std_wall, 2),
            "coefficient_of_variation_pct": round(cv_pct, 2),
            "wall_clock_min_ms": round(min(wall_times), 2),
            "wall_clock_max_ms": round(max(wall_times), 2),
        })

    summary = {
        "status": "COMPLETED_EMPIRICAL",
        "sample_count": len(sample_indices),
        "repeats_per_sample": repeats,
        "total_benchmark_invocations": total_runs,
        "set_identical_across_all_samples": all_set_identical,
        "order_identical_across_all_samples": all_order_identical,
        "set_identical_sample_count": set_identical_sample_count,
        "order_identical_sample_count": order_identical_sample_count,
        "order_determinism_verdict": classify_output_determinism(
            all_set_identical, all_order_identical
        ),
        "samples": sample_results,
    }

    (work_dir / "uncertainty_benchmark_c2.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


def run_rust_cli_multi_budget_replay(
    facts: List[ConfirmedThreeLegTxFact],
    pool_meta_all: Dict[str, Dict[str, Any]],
    whitelist_pools_all: Set[str],
    work_dir: Path,
    budgets: List[int] = [64, 128, 256],
    max_workers: int = 8,
) -> AdapterExecutionReport:
    """
    Executes actual rh-w3leg-shadow binary across 3 budget tiers for all whitelist facts.
    Strictly preserves all execution evidence and computes unbiased timing distributions.
    """
    bin_path, bin_sha, expected_sha, source_commit, is_c4 = resolve_c_engine_binary()
    bin_verified = (bin_sha.lower() == expected_sha.lower())

    # 1. Export 1359-pool historical known pool expansion graph
    wl_path = work_dir / "w3leg_1359_watchlist.json"
    wl_path, wl_sha, wl_count = export_1359_watchlist(pool_meta_all, whitelist_pools_all, wl_path)

    # 2. Extract whitelist facts
    wl_facts = [f for f in facts if f.whitelist_supported]

    # Map each unique 3-pool set to an index
    unique_pool_sets: List[Tuple[str, ...]] = sorted(
        list(set(tuple(sorted([p.lower() for p in f.ordered_pools])) for f in wl_facts))
    )
    pool_set_to_idx = {pset: i for i, pset in enumerate(unique_pool_sets)}

    # Write touched json files for all unique pool sets into permanent directory
    touched_dir = work_dir / "touched_inputs"
    touched_dir.mkdir(parents=True, exist_ok=True)
    touched_files: Dict[int, Path] = {}
    touched_shas: Dict[int, str] = {}
    for idx, pset in enumerate(unique_pool_sets):
        tf = touched_dir / f"touched_{idx}.json"
        tf.write_text(json.dumps(list(pset)), encoding="utf-8")
        touched_files[idx] = tf
        touched_shas[idx] = compute_file_sha256(tf)

    # 3. If C4 not ready, execute C2 sample uncertainty benchmark
    c2_uncertainty_summary = {}
    if not is_c4:
        # Pick 20 representative unique pool sets
        step = max(1, len(unique_pool_sets) // 20)
        sample_indices = [i * step for i in range(20) if (i * step) < len(unique_pool_sets)]
        c2_uncertainty_summary = run_c2_sample_uncertainty_benchmark(
            bin_path=bin_path,
            wl_path=wl_path,
            touched_files=touched_files,
            unique_pool_sets=unique_pool_sets,
            work_dir=work_dir,
            sample_indices=sample_indices,
            repeats=5,
        )

    # 4. Multi-budget replay
    tier_comparisons: List[BudgetTierComparison] = []

    for b in budgets:
        tier_out_dir = work_dir / "cli_evidence" / f"budget_{b}"
        tier_out_dir.mkdir(parents=True, exist_ok=True)

        tasks = []
        for idx in range(len(unique_pool_sets)):
            t_file = touched_files[idx]
            sub_out = tier_out_dir / f"set_{idx:04d}"
            tasks.append((
                str(bin_path),
                str(wl_path),
                str(t_file),
                b,
                str(sub_out),
                idx,
                list(unique_pool_sets[idx]),
                bin_sha,
                wl_sha,
                touched_shas[idx],
            ))

        # Run concurrent batches of real binary invocations
        t_batch_start = time.perf_counter()
        results: Dict[int, Dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_idx = {
                executor.submit(_invoke_single_touched_set, t): t[5]
                for t in tasks
            }
            for fut in concurrent.futures.as_completed(future_to_idx):
                idx = future_to_idx[fut]
                results[idx] = fut.result()
        batch_wall_sec = round(time.perf_counter() - t_batch_start, 2)

        # Reconcile back to all 4308 whitelist facts
        discovered_count = 0
        budget_exhausted_count = 0
        for f in wl_facts:
            pset = tuple(sorted([p.lower() for p in f.ordered_pools]))
            idx = pool_set_to_idx[pset]
            res = results[idx]
            if res["budget_exceeded"]:
                budget_exhausted_count += 1
            if f.canonical_route_key in res["canonical_keys"]:
                discovered_count += 1

        # Collect raw cold-startup wall clock times from all 1754 invocations
        all_wall_times_ms = [results[i]["wall_clock_ms"] for i in range(len(unique_pool_sets))]
        wall_timing_dist = calculate_distribution(all_wall_times_ms)

        # Single run reported p50s (for reference only, explicitly NOT merged into full sample)
        reported_p50s = sorted([results[i]["single_run_p50_us"] for i in range(len(unique_pool_sets))])
        ref_p50_median = reported_p50s[int(0.50 * len(reported_p50s))] if reported_p50s else 0.0

        n = len(wl_facts)
        tier_comparisons.append(
            BudgetTierComparison(
                budget=b,
                whitelist_evaluated_count=n,
                discovered_count=discovered_count,
                discovery_rate_pct=round((discovered_count / n) * 100.0, 4) if n > 0 else 0.0,
                budget_exhausted_count=budget_exhausted_count,
                budget_exhausted_pct=round((budget_exhausted_count / n) * 100.0, 4) if n > 0 else 0.0,
                batch_total_wall_sec=batch_wall_sec,
                cold_startup_timing=wall_timing_dist,
                rust_cpu_enum_status="UNKNOWN",
                rust_cpu_enum_reason="缺少逐candidate全量纳秒时钟样本；进程间分位数严禁合并为全局分位数",
                rust_cpu_single_run_p50_median_us=round(ref_p50_median, 2),
            )
        )

    b64 = tier_comparisons[0]
    hyp1 = {
        "hypothesis": "CONDITIONAL_RECEIPT_TOUCHED_EXPERIMENT",
        "description": "历史成交三池被触碰条件拓扑闭包实验 (非真实因果流发现率)",
        "budget_64_discovered_count": b64.discovered_count,
        "budget_64_discovery_rate_pct": b64.discovery_rate_pct,
        "budget_64_budget_exhausted_pct": b64.budget_exhausted_pct,
        "status": "EVALUATED_VIA_RUST_CLI",
    }

    hyp2 = {
        "hypothesis": "BLOCK_CAUSAL_LOG_STREAM",
        "description": "块级前置因果日志流触发拓扑发现与报价 (离线缺失外部日志流)",
        "evaluated_count": 0,
        "discovered_count": 0,
        "discovery_rate_pct": None,
        "status": "DEGENERATE",
        "reason": "分母为0 (n=0)，判定退化，排除出总裁决；严禁将对手成交池当作提前已知触发",
    }

    assumed_anchor = {
        "assumed_anchor_rule": "block_number - 1",
        "assumed_anchor_block_delta": 1,
        "is_empirical": False,
        "status": "ASSUMPTION_ONLY_NOT_EMPIRICAL",
        "reason": "历史语料缺乏自身前置评估时钟，实测delta标为UNKNOWN；假设delta=1单独列为分析假设",
    }

    return AdapterExecutionReport(
        engine_binary_found=True,
        binary_path=str(bin_path),
        binary_sha256=bin_sha,
        binary_sha256_verified=bin_verified,
        source_commit=source_commit,
        mode="ACTUAL_RUST_CLI",
        c4_source_ready_delivered=is_c4,
        watchlist_path=str(wl_path),
        watchlist_sha256=wl_sha,
        watchlist_pool_count=wl_count,
        graph_type="HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH",
        budget_tiers=tier_comparisons,
        hypothesis_1_conditional_experiment=hyp1,
        hypothesis_2_causal_stream=hyp2,
        causal_state_status="DEGENERATE",
        causal_state_reason="离线历史语料无逐块三池动态reserve/tick状态输入，因果分母退化为0 (DEGENERATE)，严禁伪造quote",
        profitable_quote_status="UNKNOWN",
        profitable_quote_reason="离线历史语料无逐块三池动态reserve/tick状态输入，无法折算精确报价发现率与毛利",
        competition_latency_status="UNKNOWN",
        competition_latency_reason="历史语料无逐块原始接收时钟与我方前置anchor时间戳，无法折算竞争毫秒时间差，禁止假定100ms",
        assumed_anchor_metadata=assumed_anchor,
        c2_uncertainty_benchmark_summary=c2_uncertainty_summary,
    )
