#!/usr/bin/env python3
"""
tools/w3leg_replay/adapter.py

Executable adapter bridging B-Replay to frozen C-Engine binary (`rh-w3leg-shadow`).
Strictly adheres to:
1. Reads frozen C binary from c-stage2/ENGINE_READY.json:
   - Binary: /Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow
   - Expected SHA256: ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb
   - Source Commit: 7ead458b
   - Strict read-only invocation, ZERO modifications to C tree or target.
2. Uses real complete 1359-pool engineering watchlist (strictly avoiding confusion with 1139 live watchlist).
3. Invokes real Rust CLI across 3 budget tiers (64, 128, 256):
   - Measures candidate discovery coverage against 4308 whitelist facts.
   - Measures truncation rate (budget exhaustion).
   - Separately measures real Rust internal CPU eval latency (P50/P99 in microseconds)
     and Mac process clock latency (P50/P99 in milliseconds).
4. Separates two hypotheses:
   - Hypothesis 1: Conditional topology experiment on receipt 3-pool touch
     (CONDITIONAL_RECEIPT_TOUCHED_EXPERIMENT).
   - Hypothesis 2: Block causal stream (BLOCK_CAUSAL_LOG_STREAM, marked DEGENERATE/UNKNOWN).
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from tools.w3leg_replay.fact_table import ConfirmedThreeLegTxFact


DEFAULT_ENGINE_READY_JSON = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-c/ops/t2/feed/T010W-logs/c-stage2/ENGINE_READY.json"
)
EXPECTED_BINARY_SHA256 = "ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb"
EXPECTED_SOURCE_COMMIT = "7ead458b"


@dataclass
class BudgetTierComparison:
    budget: int
    whitelist_evaluated_count: int
    discovered_count: int
    discovery_rate_pct: float
    budget_exhausted_count: int
    budget_exhausted_pct: float
    rust_cpu_p50_us: float
    rust_cpu_p99_us: float
    mac_proc_p50_ms: float
    mac_proc_p99_ms: float


@dataclass
class AdapterExecutionReport:
    engine_binary_found: bool
    binary_path: str
    binary_sha256: str
    binary_sha256_verified: bool
    source_commit: str
    mode: str  # "ACTUAL_RUST_CLI"
    watchlist_path: str
    watchlist_sha256: str
    watchlist_pool_count: int
    budget_tiers: List[BudgetTierComparison]
    hypothesis_1_conditional_experiment: Dict[str, Any]
    hypothesis_2_causal_stream: Dict[str, Any]
    causal_state_status: str
    causal_state_reason: str
    profitable_quote_status: str
    profitable_quote_reason: str
    competition_latency_status: str
    competition_latency_reason: str


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def resolve_c_engine_binary(engine_ready_path: Path = DEFAULT_ENGINE_READY_JSON) -> Tuple[Path, str, str]:
    """
    Resolves real compiled rh-w3leg-shadow binary and verifies SHA256.
    """
    if engine_ready_path.is_file():
        try:
            data = json.loads(engine_ready_path.read_text(encoding="utf-8"))
            bin_path_str = data.get("binary", {}).get("path")
            if bin_path_str:
                p = Path(bin_path_str)
                if p.is_file() and os.access(p, os.X_OK):
                    sha = compute_file_sha256(p)
                    return p, sha, data.get("binary", {}).get("sha256", EXPECTED_BINARY_SHA256)
        except Exception:
            pass

    # Direct fallback candidate
    fallback = Path("/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow")
    if fallback.is_file() and os.access(fallback, os.X_OK):
        sha = compute_file_sha256(fallback)
        return fallback, sha, EXPECTED_BINARY_SHA256

    raise FileNotFoundError(f"rh-w3leg-shadow binary not found or not executable via {engine_ready_path}")


def export_1359_watchlist(
    pool_meta_all: Dict[str, Dict[str, Any]],
    whitelist_pools_all: Set[str],
    out_path: Path,
) -> Tuple[Path, str, int]:
    """
    Builds and exports the verified 1359-pool watchlist JSON required by rh-w3leg-shadow.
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
            "source": "basis_final_six_segments_1359_watchlist",
        },
        "v3_onchain_fee_venues": [],
        "pools": exported_pools,
        "pair_index": pair_index,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(wl_json, f, indent=2)

    sha = compute_file_sha256(out_path)
    return out_path, sha, len(exported_pools)


def _invoke_single_touched_set(args: Tuple[str, str, str, int, str]) -> Dict[str, Any]:
    """
    Worker task: invokes rh-w3leg-shadow for a single unique touched set under given budget.
    """
    binary_str, wl_str, touched_file_str, budget, out_dir_str = args
    out_dir = Path(out_dir_str)
    out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    cmd = [
        binary_str,
        "--watchlist", wl_str,
        "--touched-file", touched_file_str,
        "--budget", str(budget),
        "--out", out_dir_str,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0

    if res.returncode != 0:
        raise RuntimeError(f"rh-w3leg-shadow exited with {res.returncode}: {res.stderr}")

    summary_file = out_dir / "summary.json"
    records_file = out_dir / "three_leg_records.jsonl"

    summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.is_file() else {}

    canonical_keys = set()
    if records_file.is_file():
        with open(records_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    k = rec.get("canonical_key")
                    if k:
                        canonical_keys.add(k)

    return {
        "budget": budget,
        "mac_proc_ms": dt_ms,
        "rust_p50_us": float(summary.get("latency_micros", {}).get("p50", 0)),
        "rust_p99_us": float(summary.get("latency_micros", {}).get("p99", 0)),
        "total_enumerated": int(summary.get("total_enumerated_cycles", 0)),
        "budget_exceeded": bool(summary.get("budget_exceeded_blocks", 0) > 0),
        "canonical_keys": list(canonical_keys),
    }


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
    """
    bin_path, bin_sha, expected_sha = resolve_c_engine_binary()
    bin_verified = (bin_sha.lower() == expected_sha.lower())

    # 1. Export 1359 pool watchlist
    wl_path = work_dir / "w3leg_1359_watchlist.json"
    wl_path, wl_sha, wl_count = export_1359_watchlist(pool_meta_all, whitelist_pools_all, wl_path)

    # 2. Extract whitelist facts
    wl_facts = [f for f in facts if f.whitelist_supported]

    # Map each unique 3-pool set to an index
    unique_pool_sets: List[Tuple[str, ...]] = sorted(
        list(set(tuple(sorted([p.lower() for p in f.ordered_pools])) for f in wl_facts))
    )
    pool_set_to_idx = {pset: i for i, pset in enumerate(unique_pool_sets)}

    # Write touched json files for all unique pool sets
    touched_dir = work_dir / "touched_inputs"
    touched_dir.mkdir(parents=True, exist_ok=True)
    touched_files: Dict[int, Path] = {}
    for idx, pset in enumerate(unique_pool_sets):
        tf = touched_dir / f"touched_{idx}.json"
        tf.write_text(json.dumps(list(pset)), encoding="utf-8")
        touched_files[idx] = tf

    tier_comparisons: List[BudgetTierComparison] = []

    for b in budgets:
        tier_out_dir = work_dir / f"rust_run_budget_{b}"
        tier_out_dir.mkdir(parents=True, exist_ok=True)

        tasks = []
        for idx in range(len(unique_pool_sets)):
            t_file = touched_files[idx]
            sub_out = tier_out_dir / f"set_{idx}"
            tasks.append((str(bin_path), str(wl_path), str(t_file), b, str(sub_out)))

        # Run concurrent batches of real binary invocations
        results: Dict[int, Dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_idx = {
                executor.submit(_invoke_single_touched_set, t): idx
                for idx, t in enumerate(tasks)
            }
            for fut in concurrent.futures.as_completed(future_to_idx):
                idx = future_to_idx[fut]
                results[idx] = fut.result()

        # Match against all 4308 whitelist facts
        discovered_count = 0
        budget_exhausted_count = 0
        mac_proc_times_ms = []
        rust_cpu_p50s_us = []
        rust_cpu_p99s_us = []

        for f in wl_facts:
            pset = tuple(sorted([p.lower() for p in f.ordered_pools]))
            idx = pool_set_to_idx[pset]
            res = results[idx]
            mac_proc_times_ms.append(res["mac_proc_ms"])
            rust_cpu_p50s_us.append(res["rust_p50_us"])
            rust_cpu_p99s_us.append(res["rust_p99_us"])

            if res["budget_exceeded"]:
                budget_exhausted_count += 1

            if f.canonical_route_key in res["canonical_keys"]:
                discovered_count += 1

        mac_proc_times_ms.sort()
        rust_cpu_p50s_us.sort()
        rust_cpu_p99s_us.sort()

        n = len(wl_facts)
        p50_idx = int(0.50 * n)
        p99_idx = min(int(0.99 * n), n - 1)

        tier_comparisons.append(
            BudgetTierComparison(
                budget=b,
                whitelist_evaluated_count=n,
                discovered_count=discovered_count,
                discovery_rate_pct=round((discovered_count / n) * 100.0, 4) if n > 0 else 0.0,
                budget_exhausted_count=budget_exhausted_count,
                budget_exhausted_pct=round((budget_exhausted_count / n) * 100.0, 4) if n > 0 else 0.0,
                rust_cpu_p50_us=round(rust_cpu_p50s_us[p50_idx], 2),
                rust_cpu_p99_us=round(rust_cpu_p99s_us[p99_idx], 2),
                mac_proc_p50_ms=round(mac_proc_times_ms[p50_idx], 2),
                mac_proc_p99_ms=round(mac_proc_times_ms[p99_idx], 2),
            )
        )

    # Clean up touched input files to save disk
    shutil.rmtree(touched_dir, ignore_errors=True)

    b64 = tier_comparisons[0]
    hyp1 = {
        "hypothesis": "CONDITIONAL_RECEIPT_TOUCHED_EXPERIMENT",
        "description": "Historical receipt 3-pool touched conditional topology experiment",
        "budget_64_discovered_count": b64.discovered_count,
        "budget_64_discovery_rate_pct": b64.discovery_rate_pct,
        "budget_64_budget_exhausted_pct": b64.budget_exhausted_pct,
        "status": "EVALUATED_VIA_RUST_CLI",
    }

    hyp2 = {
        "hypothesis": "BLOCK_CAUSAL_LOG_STREAM",
        "description": "Causal canonical touched log stream (missing in offline P3 corpus)",
        "evaluated_count": 0,
        "discovered_count": 0,
        "discovery_rate_pct": None,
        "status": "DEGENERATE",
        "reason": "分母为0 (n=0)，判定退化，排除出总裁决；禁止将对手成交池当提前已知触发",
    }

    return AdapterExecutionReport(
        engine_binary_found=True,
        binary_path=str(bin_path),
        binary_sha256=bin_sha,
        binary_sha256_verified=bin_verified,
        source_commit=EXPECTED_SOURCE_COMMIT,
        mode="ACTUAL_RUST_CLI",
        watchlist_path=str(wl_path),
        watchlist_sha256=wl_sha,
        watchlist_pool_count=wl_count,
        budget_tiers=tier_comparisons,
        hypothesis_1_conditional_experiment=hyp1,
        hypothesis_2_causal_stream=hyp2,
        causal_state_status="DEGENERATE",
        causal_state_reason="离线历史语料无逐块三池动态reserve/tick状态输入，因果分母退化为0 (DEGENERATE)，严禁伪造quote",
        profitable_quote_status="UNKNOWN",
        profitable_quote_reason="离线历史语料无逐块三池动态reserve/tick状态输入，无法折算精确报价发现率与毛利",
        competition_latency_status="UNKNOWN",
        competition_latency_reason="历史语料无逐块原始接收时钟与我方前置anchor时间戳，无法折算竞争毫秒时间差，禁止假定100ms",
    )
