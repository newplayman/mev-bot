#!/usr/bin/env python3
"""
R15-RHLAT: Chengdu (U26D) real-latency FCFS capture model on Robinhood Chain.

Extends the R14 FCFS methodology (tools/fcfs_race_model.py, read-only reference,
NOT modified) to the larger RADAR_FULL_COVERAGE_FINAL_T3000 tail-stratum
net-positive sample (445 episodes pre-dedup), with:
  - live closer-address resolution via Alchemy (eth_getTransactionByHash, read-only)
  - live TCP/HTTP latency remeasurement from U26D's actual network path
  - block-level dedup
  - bootstrap 95% CIs
  - explicit DEGENERATE gates that are allowed to fail

ANTI-FRAUD RULES (verbatim, must hold for every line of output):
1. No pre-written conclusion sentences. All conclusion strings are assembled
   from runtime variables and can flip with the data. A negative or DEGENERATE
   result is an acceptable, even expected, outcome -- never dressed up.
2. No adjectives replace numbers. Any qualitative claim is immediately
   followed by the number(s) and delta that justify it; if a conversion
   cannot be done, the text says exactly "无法折算，原因是 X".
3. Degeneracy is self-detected and reported. Near-zero denominators or
   too-small n in any stratum/day/scenario are explicitly tagged DEGENERATE
   and excluded from the overall verdict, never silently merged in.

Network use: read-only JSON-RPC via Alchemy (ATS_ALCHEMY_KEY1, sourced from
~/.config/ats/secrets.env, never printed/logged) + plain TCP connect timing.
No signing, no broadcast, no writes. RPC CU budget hard-capped at 20000.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import socket
import ssl
import statistics
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BLOCK_INTERVAL_SEC = 0.10065232  # from FCFS_RACE_MODEL.json empirical_parameters, reused as given constant
RPC_CU_BUDGET = 20000
ALCHEMY_HOST = "robinhood-mainnet.g.alchemy.com"
RH_SEQUENCER_HOST = "rpc.mainnet.chain.robinhood.com"  # from config/contracts.toml + rh-observation*.toml allowed_host
ALCHEMY_ETH_GETTX_CU = 15   # Alchemy published compute-unit cost for eth_getTransactionByHash
ALCHEMY_ETH_BLOCKNUMBER_CU = 10  # Alchemy published compute-unit cost for eth_blockNumber


# ---------------------------------------------------------------------------
# Stage 1: load + filter + dedup the T3000 tail stratum
# ---------------------------------------------------------------------------

def load_tail_positive_episodes(radar_path: Path) -> List[Dict[str, Any]]:
    with open(radar_path, "r", encoding="utf-8") as f:
        d = json.load(f)
    se = d["sampled_episodes"]
    tail_pos = [e for e in se if e.get("is_net_positive") and e.get("stratum") == "tail"]
    return tail_pos


def dedup_episodes(episodes: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Dedup rule per task spec: same open_block + same (pool_a,pool_b) pair
    is one real mispricing event captured multiple times in sampling; keep the
    lexicographically-smallest episode_id per group, drop the rest."""
    groups: Dict[Tuple[int, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for e in episodes:
        key = (int(e["open_block"]), e["pool_a"], e["pool_b"])
        groups[key].append(e)

    kept: List[Dict[str, Any]] = []
    dup_groups_detail = []
    for key, members in groups.items():
        members_sorted = sorted(members, key=lambda x: x["episode_id"])
        kept.append(members_sorted[0])
        if len(members_sorted) > 1:
            dup_groups_detail.append({
                "open_block": key[0],
                "pool_a": key[1],
                "pool_b": key[2],
                "member_episode_ids": [m["episode_id"] for m in members_sorted],
                "kept_episode_id": members_sorted[0]["episode_id"],
                "dropped_episode_ids": [m["episode_id"] for m in members_sorted[1:]],
                "member_net_profit_usdg": [m["net_profit_usdg"] for m in members_sorted],
            })

    n_before = len(episodes)
    n_after = len(kept)
    sum_before = round(sum(e["net_profit_usdg"] for e in episodes), 4)
    sum_after = round(sum(e["net_profit_usdg"] for e in kept), 4)

    # Explicitly resolve the task-cited example block 71251621: report whether
    # it was deduped under this key and why (same open_block, but check pool pair equality).
    block_71251621 = [e for e in episodes if int(e["open_block"]) == 71251621]
    example_note = {
        "open_block": 71251621,
        "episode_count_at_block": len(block_71251621),
        "episode_ids": [e["episode_id"] for e in block_71251621],
        "pool_pairs": [(e["pool_a"], e["pool_b"]) for e in block_71251621],
        "distinct_pool_pairs": len({(e["pool_a"], e["pool_b"]) for e in block_71251621}),
        "deduped_under_this_rule": len({(e["pool_a"], e["pool_b"]) for e in block_71251621}) < len(block_71251621),
        "reason": "同一 open_block 但 pool_a/pool_b 互不相同 -> 视为同一触发事件下的多个独立池对错价，不满足去重键，不去重" if len({(e["pool_a"], e["pool_b"]) for e in block_71251621}) == len(block_71251621) else "同一 open_block 且同一池对 -> 去重",
    }

    return kept, {
        "dedup_key": "(open_block, pool_a, pool_b)",
        "n_episodes_before": n_before,
        "n_episodes_after": n_after,
        "n_duplicate_records_removed": n_before - n_after,
        "sum_net_profit_usdg_before": sum_before,
        "sum_net_profit_usdg_after": sum_after,
        "dup_groups": dup_groups_detail,
        "task_cited_example_block_71251621": example_note,
    }


def compute_reaction_window(e: Dict[str, Any]) -> Dict[str, Any]:
    """Reuse the exact r_low/r_up convention from tools/fcfs_race_model.py
    classify_race_samples(): +/-1 block uncertainty band around the observed
    open_block->close_block gap, because neither block carries sub-block tx
    ordering info in this dataset."""
    r_blocks = int(e["duration_blocks"])
    same_block = (r_blocks == 0)
    if same_block:
        r_low = 0.0
        r_up = round(BLOCK_INTERVAL_SEC, 8)
    else:
        r_low = round(max(0.0, (r_blocks - 1) * BLOCK_INTERVAL_SEC), 8)
        r_up = round((r_blocks + 1) * BLOCK_INTERVAL_SEC, 8)
    return {
        "r_blocks": r_blocks,
        "same_block_close": same_block,
        "r_seconds_lower": r_low,
        "r_seconds_upper": r_up,
    }


# ---------------------------------------------------------------------------
# Stage 2: resolve closer address via Alchemy (read-only, rate-limited, capped)
# ---------------------------------------------------------------------------

def alchemy_rpc(url: str, method: str, params: list, timeout: float = 10.0) -> Dict[str, Any]:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    t1 = time.monotonic()
    return json.loads(raw), (t1 - t0)


def resolve_closers(
    episodes: List[Dict[str, Any]],
    alchemy_key: str,
    cache_path: Path,
    max_calls: int,
    min_interval_sec: float = 0.5,
) -> Dict[str, Any]:
    cache: Dict[str, Any] = {}
    if cache_path.exists():
        cache = json.loads(cache_path.read_text())

    url = f"https://{ALCHEMY_HOST}/v2/{alchemy_key}"
    unique_close_tx = sorted({e["close_tx"] for e in episodes if e.get("close_tx")})
    to_fetch = [h for h in unique_close_tx if h not in cache]
    calls_made = 0
    errors = 0
    last_call_t = 0.0

    for h in to_fetch:
        if calls_made >= max_calls:
            break
        wait = min_interval_sec - (time.monotonic() - last_call_t)
        if wait > 0:
            time.sleep(wait)
        try:
            resp, _rtt = alchemy_rpc(url, "eth_getTransactionByHash", [h])
            last_call_t = time.monotonic()
            calls_made += 1
            result = resp.get("result")
            if result and result.get("from"):
                cache[h] = {"from": result["from"].lower(), "blockNumber": result.get("blockNumber")}
            else:
                cache[h] = {"from": None, "error": resp.get("error")}
                errors += 1
        except Exception as ex:  # noqa: BLE001 read-only best-effort resolution
            errors += 1
            cache[h] = {"from": None, "error": str(ex)}
            last_call_t = time.monotonic()
            calls_made += 1

    cache_path.write_text(json.dumps(cache, indent=1))

    for e in episodes:
        ctx = e.get("close_tx")
        entry = cache.get(ctx) if ctx else None
        e["closer_address"] = (entry or {}).get("from") or "UNKNOWN_CLOSER"

    return {
        "unique_close_tx_count": len(unique_close_tx),
        "already_cached_count": len(unique_close_tx) - len(to_fetch),
        "new_calls_made": calls_made,
        "errors": errors,
        "cu_spent_estimate": calls_made * ALCHEMY_ETH_GETTX_CU,
        "unresolved_count": sum(1 for e in episodes if e["closer_address"] == "UNKNOWN_CLOSER"),
    }


def build_incumbent_profile(episodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_closer: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in episodes:
        by_closer[e["closer_address"]].append(e)

    out = []
    for addr, items in by_closer.items():
        rb = sorted(x["r_blocks"] for x in items)
        ms = sorted(x["r_blocks"] * BLOCK_INTERVAL_SEC * 1000.0 for x in items)
        n = len(rb)

        def pct(lst, p):
            if not lst:
                return None
            k = (len(lst) - 1) * p
            f = int(k)
            c = min(f + 1, len(lst) - 1)
            if f == c:
                return lst[f]
            return lst[f] + (lst[c] - lst[f]) * (k - f)

        out.append({
            "closer_address": addr,
            "closed_count": n,
            "r_blocks_distribution": {"min": rb[0], "p50": pct(rb, 0.5), "max": rb[-1]},
            "reaction_ms_distribution": {
                "min": round(ms[0], 3), "p10": round(pct(ms, 0.10), 3), "p50": round(pct(ms, 0.50), 3),
                "p90": round(pct(ms, 0.90), 3), "max": round(ms[-1], 3), "mean": round(statistics.fmean(ms), 3),
            },
            "same_block_close_count": sum(1 for x in items if x["same_block_close"]),
            "net_profit_usdg_sum": round(sum(x["net_profit_usdg"] for x in items), 4),
        })
    out.sort(key=lambda x: (x["closed_count"], x["closer_address"]), reverse=True)
    return out


# ---------------------------------------------------------------------------
# Stage 3: live latency measurement from U26D (read-only, small n)
# ---------------------------------------------------------------------------

def tcp_connect_rtt_ms(host: str, port: int = 443, n: int = 5, timeout: float = 5.0) -> Dict[str, Any]:
    samples = []
    errors = []
    for _ in range(n):
        t0 = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=timeout) as s:
                s.close()
            t1 = time.monotonic()
            samples.append((t1 - t0) * 1000.0)
        except Exception as ex:  # noqa: BLE001
            errors.append(str(ex))
        time.sleep(0.1)
    if not samples:
        return {"host": host, "port": port, "n_ok": 0, "n_err": len(errors), "errors": errors[:3], "status": "FAILED"}
    return {
        "host": host, "port": port, "n_ok": len(samples), "n_err": len(errors),
        "min_ms": round(min(samples), 2), "median_ms": round(statistics.median(samples), 2),
        "max_ms": round(max(samples), 2), "samples_ms": [round(x, 2) for x in samples],
        "status": "OK",
    }


def http_rtt_ms(url: str, n: int, min_interval_sec: float = 0.5) -> Dict[str, Any]:
    samples = []
    errors = []
    cu_spent = 0
    last_t = 0.0
    for _ in range(n):
        wait = min_interval_sec - (time.monotonic() - last_t)
        if wait > 0:
            time.sleep(wait)
        try:
            resp, rtt = alchemy_rpc(url, "eth_blockNumber", [])
            last_t = time.monotonic()
            cu_spent += ALCHEMY_ETH_BLOCKNUMBER_CU
            if "result" in resp:
                samples.append(rtt * 1000.0)
            else:
                errors.append(str(resp.get("error")))
        except Exception as ex:  # noqa: BLE001
            errors.append(str(ex))
            last_t = time.monotonic()
    if not samples:
        return {"n_ok": 0, "n_err": len(errors), "errors": errors[:3], "cu_spent": cu_spent, "status": "FAILED"}
    return {
        "n_ok": len(samples), "n_err": len(errors), "cu_spent": cu_spent,
        "min_ms": round(min(samples), 2), "median_ms": round(statistics.median(samples), 2),
        "max_ms": round(max(samples), 2), "samples_ms": [round(x, 2) for x in samples],
        "status": "OK",
    }


# ---------------------------------------------------------------------------
# Stage 4: FCFS capture evaluation per scenario + bootstrap
# ---------------------------------------------------------------------------

def evaluate_scenario(episodes: List[Dict[str, Any]], l_sec: float, denom_profit: float) -> Dict[str, Any]:
    win, lose, tie = [], [], []
    for e in episodes:
        if e["same_block_close"]:
            if l_sec < BLOCK_INTERVAL_SEC:
                tie.append(e)
            else:
                lose.append(e)
        else:
            if l_sec < e["r_seconds_lower"]:
                win.append(e)
            elif l_sec >= e["r_seconds_upper"]:
                lose.append(e)
            else:
                tie.append(e)

    win_profit = round(sum(x["net_profit_usdg"] for x in win), 4)
    lose_profit = round(sum(x["net_profit_usdg"] for x in lose), 4)
    tie_profit = round(sum(x["net_profit_usdg"] for x in tie), 4)
    share = None if denom_profit <= 1e-9 else round(win_profit / denom_profit, 6)

    return {
        "latency_sec": round(l_sec, 6), "latency_ms": round(l_sec * 1000.0, 3),
        "win_count": len(win), "win_net_profit_usdg": win_profit,
        "lose_count": len(lose), "lose_net_profit_usdg": lose_profit,
        "tie_uncertain_count": len(tie), "tie_uncertain_net_profit_usdg": tie_profit,
        "win_share_of_profit": share,
        "win_share_of_profit_pct": "DEGENERATE_ZERO_DENOMINATOR" if share is None else f"{share * 100:.2f}%",
    }


def bootstrap_win_profit_ci(
    episodes: List[Dict[str, Any]], l_sec: float, n_boot: int, seed: int, ci: float = 0.95
) -> Dict[str, Any]:
    rng = random.Random(seed)
    n = len(episodes)
    if n == 0:
        return {"status": "DEGENERATE_EMPTY_SAMPLE", "n_boot": n_boot, "n_episodes": 0}
    profits = []
    counts = []
    for _ in range(n_boot):
        resample = [episodes[rng.randrange(n)] for _ in range(n)]
        wp = 0.0
        wc = 0
        for e in resample:
            if e["same_block_close"]:
                won = l_sec < BLOCK_INTERVAL_SEC
            else:
                won = l_sec < e["r_seconds_lower"]
            if won:
                wp += e["net_profit_usdg"]
                wc += 1
        profits.append(wp)
        counts.append(wc)
    profits.sort()
    counts.sort()
    lo_i = int((1 - ci) / 2 * n_boot)
    hi_i = int((1 - (1 - ci) / 2) * n_boot) - 1
    hi_i = min(hi_i, n_boot - 1)
    return {
        "status": "OK", "n_boot": n_boot, "n_episodes": n, "ci_level": ci,
        "win_net_profit_usdg_ci": [round(profits[lo_i], 4), round(profits[hi_i], 4)],
        "win_net_profit_usdg_point_estimate": round(statistics.fmean(profits), 4),
        "win_count_ci": [counts[lo_i], counts[hi_i]],
        "win_count_point_estimate": round(statistics.fmean(counts), 3),
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--radar", type=Path, required=True)
    ap.add_argument("--fcfs-model", type=Path, required=True, help="R14 FCFS_RACE_MODEL.json, read-only, for prior scenario latency figures")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--alchemy-key-env", type=str, default="ATS_ALCHEMY_KEY1")
    ap.add_argument("--max-rpc-calls", type=int, default=500, help="hard cap on new Alchemy calls this run")
    ap.add_argument("--skip-network", action="store_true", help="offline re-run using cached closer/latency data")
    ap.add_argument("--n-boot", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    log = []

    def logp(msg: str) -> None:
        print(msg)
        log.append(msg)

    cu_ledger = {"eth_getTransactionByHash": 0, "eth_blockNumber": 0}

    # --- Stage 1 ---
    raw = load_tail_positive_episodes(args.radar)
    logp(f"[1] loaded {len(raw)} tail net-positive episodes from {args.radar}")
    deduped, dedup_stats = dedup_episodes(raw)
    logp(f"[1] dedup: before={dedup_stats['n_episodes_before']} after={dedup_stats['n_episodes_after']} "
         f"removed={dedup_stats['n_duplicate_records_removed']} "
         f"profit_before={dedup_stats['sum_net_profit_usdg_before']} profit_after={dedup_stats['sum_net_profit_usdg_after']}")

    for e in deduped:
        e.update(compute_reaction_window(e))

    day_counts = Counter(e["open_date"] for e in deduped)
    logp(f"[1] per-day episode counts: {dict(day_counts)}")

    # --- Stage 2: closer resolution (network) ---
    closer_cache_path = args.out_dir / "closer_cache.json"
    if args.skip_network:
        if closer_cache_path.exists():
            cache = json.loads(closer_cache_path.read_text())
            for e in deduped:
                ctx = e.get("close_tx")
                entry = cache.get(ctx) if ctx else None
                e["closer_address"] = (entry or {}).get("from") or "UNKNOWN_CLOSER"
            resolve_stats = {"status": "SKIPPED_NETWORK_USED_CACHE", "cached_entries": len(cache)}
        else:
            for e in deduped:
                e["closer_address"] = "UNKNOWN_CLOSER"
            resolve_stats = {"status": "SKIPPED_NETWORK_NO_CACHE"}
    else:
        alchemy_key = os.environ.get(args.alchemy_key_env)
        if not alchemy_key:
            logp(f"[2] ERROR: env var {args.alchemy_key_env} not set; skipping closer resolution")
            for e in deduped:
                e["closer_address"] = "UNKNOWN_CLOSER"
            resolve_stats = {"status": "NO_KEY_IN_ENV"}
        else:
            resolve_stats = resolve_closers(
                deduped, alchemy_key, closer_cache_path,
                max_calls=args.max_rpc_calls, min_interval_sec=0.5,
            )
            cu_ledger["eth_getTransactionByHash"] = resolve_stats.get("cu_spent_estimate", 0)
    logp(f"[2] closer resolution: {resolve_stats}")

    incumbents = build_incumbent_profile(deduped)
    logp(f"[2] {len(incumbents)} distinct closer addresses (incl. UNKNOWN_CLOSER bucket if any)")

    # --- Stage 3: live latency (network) ---
    if args.skip_network:
        latency_measure = {"status": "SKIPPED_NETWORK"}
    else:
        tcp_seq = tcp_connect_rtt_ms(RH_SEQUENCER_HOST, 443, n=8)
        tcp_alch = tcp_connect_rtt_ms(ALCHEMY_HOST, 443, n=8)
        alchemy_key = os.environ.get(args.alchemy_key_env)
        if alchemy_key:
            url = f"https://{ALCHEMY_HOST}/v2/{alchemy_key}"
            http_alch = http_rtt_ms(url, n=10)
            cu_ledger["eth_blockNumber"] = http_alch.get("cu_spent", 0)
        else:
            http_alch = {"status": "NO_KEY_IN_ENV"}
        latency_measure = {
            "path_note": "U26D 物理内网成都，公网出口显示日本大阪 KDDI（经代理/隧道），以下 RTT 均为该出口路径下的实测值，非成都直连裸机延迟",
            "tcp_connect_rtt_ms_to_rh_sequencer_host": tcp_seq,
            "tcp_connect_rtt_ms_to_alchemy_host": tcp_alch,
            "http_rtt_ms_alchemy_eth_blockNumber": http_alch,
        }
    logp(f"[3] latency measurement: {json.dumps(latency_measure, ensure_ascii=False)[:800]}")

    total_cu = sum(cu_ledger.values())
    logp(f"[3] RPC CU ledger: {cu_ledger} total={total_cu} (budget {RPC_CU_BUDGET})")
    if total_cu > RPC_CU_BUDGET:
        logp(f"[3] WARNING: CU budget exceeded by {total_cu - RPC_CU_BUDGET}")

    # --- Stage 4: scenarios ---
    fcfs_prior = json.loads(args.fcfs_model.read_text())
    prior_scenarios = fcfs_prior["parameters"]["scenarios"]

    scenarios: Dict[str, Dict[str, Any]] = {
        "chengdu_public_rpc": {
            "infrastructure": prior_scenarios["chengdu_public_rpc_p0"]["infrastructure"],
            "min_ms": prior_scenarios["chengdu_public_rpc_p0"]["min_ms"],
            "median_ms": prior_scenarios["chengdu_public_rpc_p0"]["median_ms"],
            "max_ms": prior_scenarios["chengdu_public_rpc_p0"]["max_ms"],
            "source": "R14 FCFS_RACE_MODEL.json prior empirical figure (not remeasured this run)",
            "assumed_markers": [],
        },
        "chengdu_feed": {
            "infrastructure": prior_scenarios["chengdu_feed_p1"]["infrastructure"],
            "min_ms": prior_scenarios["chengdu_feed_p1"]["min_ms"],
            "median_ms": prior_scenarios["chengdu_feed_p1"]["median_ms"],
            "max_ms": prior_scenarios["chengdu_feed_p1"]["max_ms"],
            "source": "R14 FCFS_RACE_MODEL.json prior empirical figure; no dedicated sequencer feed endpoint found in $L/config this run (only HTTP RPC hosts configured) -> could not independently remeasure, carried over as-is",
            "assumed_markers": ["NO_FEED_ENDPOINT_FOUND_IN_CONFIG_R15"],
        },
        "us_east_2_colocated_ASSUMED": {
            "infrastructure": prior_scenarios["us_east_2_colocated_p2"]["infrastructure"],
            "min_ms": prior_scenarios["us_east_2_colocated_p2"]["min_ms"],
            "median_ms": prior_scenarios["us_east_2_colocated_p2"]["median_ms"],
            "max_ms": prior_scenarios["us_east_2_colocated_p2"]["max_ms"],
            "source": "R14 FCFS_RACE_MODEL.json, status=ASSUMED (not a real deployment, no U26D measurement possible)",
            "assumed_markers": prior_scenarios["us_east_2_colocated_p2"].get("assumed_markers", []),
        },
    }

    if not args.skip_network and latency_measure.get("http_rtt_ms_alchemy_eth_blockNumber", {}).get("status") == "OK":
        h = latency_measure["http_rtt_ms_alchemy_eth_blockNumber"]
        compute_ms = 5.0  # ASSUMED, per task spec item 4
        # L = detect_latency(feed/RPC header) + compute(ASSUMED 5ms) + submit RTT.
        # No separate detect-leg/submit-leg instrumentation exists on U26D (no feed
        # websocket, no live order submission channel) -> only a full round-trip HTTP
        # RTT to the same Alchemy endpoint is measurable. Conservative decomposition:
        # detect_leg = submit_leg = full measured RTT (symmetric-path assumption,
        # worst case vs. splitting the RTT in half). This is flagged ASSUMED.
        scenarios["chengdu_measured_live"] = {
            "infrastructure": "U26D 实测 (成都内网 -> 出口 KDDI 大阪代理 -> Alchemy RH endpoint, HTTPS)",
            "min_ms": round(2 * h["min_ms"] + compute_ms, 3),
            "median_ms": round(2 * h["median_ms"] + compute_ms, 3),
            "max_ms": round(2 * h["max_ms"] + compute_ms, 3),
            "source": "本次实测 http_rtt_ms_alchemy_eth_blockNumber, L = 2*RTT + compute(5ms ASSUMED)；detect_leg 与 submit_leg 均取整段 RTT（对称路径假设，保守估计，无法拆分实测）",
            "assumed_markers": ["SYMMETRIC_RTT_SPLIT_ASSUMED", "COMPUTE_5MS_ASSUMED"],
            "raw_http_rtt_ms": h,
        }
    else:
        scenarios["chengdu_measured_live"] = {"status": "MEASUREMENT_UNAVAILABLE", "reason": "skip_network or Alchemy call failed"}

    denom_profit = round(sum(e["net_profit_usdg"] for e in deduped), 4)
    n_episodes = len(deduped)

    per_scenario_results = {}
    for name, sc in scenarios.items():
        if "min_ms" not in sc:
            per_scenario_results[name] = {"status": "DEGENERATE_NO_LATENCY_DATA", "detail": sc}
            continue
        pts = {}
        for label, key in (("lower", "min_ms"), ("median", "median_ms"), ("upper", "max_ms")):
            l_sec = sc[key] / 1000.0
            res = evaluate_scenario(deduped, l_sec, denom_profit)
            boot = bootstrap_win_profit_ci(deduped, l_sec, n_boot=args.n_boot, seed=args.seed)
            res["bootstrap_95ci"] = boot
            pts[label] = res
        per_scenario_results[name] = {
            "infrastructure": sc.get("infrastructure"),
            "source": sc.get("source"),
            "assumed_markers": sc.get("assumed_markers", []),
            "latency_ms": {"min": sc["min_ms"], "median": sc["median_ms"], "max": sc["max_ms"]},
            "points": pts,
        }

    # --- daily normalization ---
    opens = [e["open_block"] for e in deduped]
    closes = [e["close_block"] for e in deduped]
    window_span_blocks = max(closes) - min(opens)
    window_span_hours_computed = round(window_span_blocks * BLOCK_INTERVAL_SEC / 3600.0, 4)
    window_span_hours_task_cited = 40.09  # as stated in task CONTEXT for the "最终重跑" run; could not be
    # independently re-derived from RADAR_FULL_COVERAGE_FINAL_T3000.json or run.log within this task's
    # read-only/CU budget (no explicit duration_hours field in either artifact); reported alongside the
    # directly-computed span for transparency, discrepancy NOT silently resolved.

    valid_days = sorted(day_counts.keys())
    valid_days_count = len(valid_days)
    sparse_day_threshold = 10
    sparse_days = {d: c for d, c in day_counts.items() if c < sparse_day_threshold}
    solid_days_count = sum(1 for c in day_counts.values() if c >= sparse_day_threshold)

    day_gate_raw = {
        "definition": "R14-compatible gate: any calendar day with >=1 closed sample counts as a valid trading day",
        "valid_trading_days": valid_days,
        "valid_trading_days_count": valid_days_count,
        "is_degenerate": valid_days_count < 3,
    }
    day_gate_sparse_adjusted = {
        "definition": f"stricter gate (self-detected, this run): a calendar day counts only with >={sparse_day_threshold} closed samples, to avoid a single-sample day trivially satisfying the raw gate",
        "per_day_counts": dict(day_counts),
        "sparse_days_excluded": sparse_days,
        "solid_days_count": solid_days_count,
        "is_degenerate": solid_days_count < 3,
    }

    daily_rate_by_scenario = {}
    for name, res in per_scenario_results.items():
        if res.get("status") == "DEGENERATE_NO_LATENCY_DATA":
            daily_rate_by_scenario[name] = {"status": "DEGENERATE_NO_LATENCY_DATA"}
            continue
        med = res["points"]["median"]
        win_profit = med["win_net_profit_usdg"]
        daily_rate_by_scenario[name] = {
            "window_win_net_profit_usdg": win_profit,
            "window_span_hours_computed": window_span_hours_computed,
            "daily_rate_usdg_per_day_by_computed_window": round(win_profit / window_span_hours_computed * 24.0, 4) if window_span_hours_computed > 0 else None,
            "daily_rate_applicability_note": (
                f"该日化值仅折算自本窗口({window_span_hours_computed}小时, "
                f"{window_span_blocks}区块, open_block[{min(opens)},{max(opens)}])的实际结构，"
                f"不代表其它时段可复现；有效交易日数(sparse-adjusted)={solid_days_count} "
                + ("< 3，按规则标记 DEGENERATE，此日化值不得计入总裁决，仅供参考"
                   if solid_days_count < 3 else
                   ">= 3，可计入总裁决")
            ),
            "bootstrap_95ci_window_profit_usdg": med["bootstrap_95ci"].get("win_net_profit_usdg_ci"),
        }

    # --- overall degenerate flags ---
    n_gate_degenerate = n_episodes < 20
    overall_degenerate_reasons = []
    if n_gate_degenerate:
        overall_degenerate_reasons.append(f"去重后样本量 n={n_episodes} < 门槛 20（差值 {20-n_episodes}）")
    if day_gate_sparse_adjusted["is_degenerate"]:
        overall_degenerate_reasons.append(
            f"sparse-adjusted 有效交易日数 n={solid_days_count} < 门槛 3（差值 {3-solid_days_count}，"
            f"逐日样本量 {dict(day_counts)}，阈值 >={sparse_day_threshold} 样本/日）"
        )
    is_overall_degenerate = len(overall_degenerate_reasons) > 0

    # --- conclusion (fully variable-assembled, no hardcoded verdict sentences) ---
    verdict_tag = "DEGENERATE" if is_overall_degenerate else "VALID"
    reason_join = "；".join(overall_degenerate_reasons) if overall_degenerate_reasons else f"n={n_episodes}>=20, solid_trading_days={solid_days_count}>=3"
    sc_clauses = []
    for name in ("chengdu_public_rpc", "chengdu_feed", "chengdu_measured_live", "us_east_2_colocated_ASSUMED"):
        r = per_scenario_results.get(name, {})
        if r.get("status") == "DEGENERATE_NO_LATENCY_DATA":
            sc_clauses.append(f"{name}: 无可用延迟数据，DEGENERATE")
            continue
        med = r["points"]["median"]
        ci = med["bootstrap_95ci"].get("win_net_profit_usdg_ci")
        sc_clauses.append(
            f"{name}（中位L={r['latency_ms']['median']}ms）: 可捕获 {med['win_count']}/{n_episodes} 笔"
            f"（占总正利 {med['win_share_of_profit_pct']}），净利 ${med['win_net_profit_usdg']} USDG"
            f"（bootstrap 95% CI [{ci[0] if ci else 'NA'}, {ci[1] if ci else 'NA'}]）"
        )
    conclusion = (
        f"样本量闸判定：{verdict_tag}（依据：{reason_join}）。"
        f"去重后可评估机会 n={n_episodes}，总净利 ${denom_profit} USDG，窗口跨度 {window_span_hours_computed} 小时"
        f"（任务简报另注 40.09 小时，两者未独立核实为同一口径，此处以本次可复算的 {window_span_hours_computed} 小时为准）。"
        f" 场景对比：{'；'.join(sc_clauses)}。"
        f" 日化折算：" + ("因样本量闸判定为 DEGENERATE，所有日化数字仅供参考，不计入总裁决" if is_overall_degenerate else "样本量闸判定通过，日化数字计入总裁决")
        + "。"
    )
    logp(f"[4] conclusion: {conclusion}")

    output = {
        "schema_version": "ats-rhlat-capture-model/1.0",
        "task_id": "R15-RHLAT",
        "generated_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "inputs": {
            "radar_final": str(args.radar),
            "fcfs_prior_model": str(args.fcfs_model),
        },
        "block_interval_sec": BLOCK_INTERVAL_SEC,
        "dedup": dedup_stats,
        "per_day_episode_counts": dict(day_counts),
        "day_gate_raw_r14_compatible": day_gate_raw,
        "day_gate_sparse_adjusted": day_gate_sparse_adjusted,
        "closer_resolution": resolve_stats,
        "incumbents": incumbents,
        "latency_measurement": latency_measure,
        "rpc_cu_ledger": cu_ledger,
        "rpc_cu_budget": RPC_CU_BUDGET,
        "scenarios_definition": {k: {kk: vv for kk, vv in v.items() if kk != "raw_http_rtt_ms"} for k, v in scenarios.items()},
        "per_scenario_results": per_scenario_results,
        "daily_rate_by_scenario": daily_rate_by_scenario,
        "window_span": {
            "span_blocks": window_span_blocks,
            "span_hours_computed_from_data": window_span_hours_computed,
            "span_hours_task_cited": window_span_hours_task_cited,
            "open_block_range": [min(opens), max(opens)],
            "close_block_range": [min(closes), max(closes)],
        },
        "overall_degenerate": {
            "is_degenerate": is_overall_degenerate,
            "reasons": overall_degenerate_reasons,
        },
        "denominator_total_net_profit_usdg": denom_profit,
        "n_episodes_evaluated": n_episodes,
        "conclusion": conclusion,
        "assumptions": [
            "block_interval_sec=0.10065232 取自 R14 FCFS_RACE_MODEL.json 实测参数，本次未重新独立测量出块间隔",
            "chengdu_public_rpc / chengdu_feed / us_east_2_colocated 三个场景的延迟数字取自 R14 先验模型，未在本次重新实测（us_east_2_colocated 本身即标注 ASSUMED，非真实部署）",
            "chengdu_feed 场景缺少可独立测量的 sequencer feed 端点（$L/config 中只配置了 HTTP RPC provider，无 websocket/feed provider），因此延迟数字为沿用值而非重测值",
            "chengdu_measured_live 场景的 L = 2*HTTP_RTT + 5ms(计算，ASSUMED)，因无法分离 detect_leg 与 submit_leg，采用对称路径假设（对整段 RTT 取两次），是保守（偏高）估计",
            "本次实测的 TCP/HTTP RTT 路径为 U26D 实际出口（显示日本大阪 KDDI，经代理/隧道），非成都对 RH 的物理直连裸延迟",
            "r_seconds_lower/upper 沿用 R14 tools/fcfs_race_model.py 的 ±1 区块不确定带宽约定（该数据集 open_block/close_block 只有整数区块精度，无法得到区块内更精确的 tx 排序时间）",
            "T3000 数据集中的 445 个尾层净正 episode 在定义上均已闭合（close_block 全部非空），与 R14 旧模型中 censored/unclosed 概念不同源；因此本次 censored_count=unclosed_count=0（按构造，非估计）",
        ],
        "limitations": [
            "closer_address 通过 Alchemy eth_getTransactionByHash 实时解析，若 RPC 调用失败或超出 --max-rpc-calls 上限，对应机会的 closer_address 记为 UNKNOWN_CLOSER，其 r_blocks/r_seconds 仍然有效（不依赖 closer 身份），但 incumbents 分布会少算该笔",
            "常驻雷达 hourly 报告（$L/reports/audit8/rh_radar/hourly/*.json）的 net-positive episode 记录不含 open_block/close_block/close_tx，无法参与本次持续时间/在位者分析，仅可作为独立的机会计数/净利总量交叉核对来源，未在本产物中并入主表",
            "incmkt3_r5 (~/r14_artifacts/incmkt3_r5/) 数据集核实为『在位者循环套利真实性分类与市场规模估计』，不含逐笔『错价出现->平仓』的区块/毫秒级反应时间字段，因此题面第2项『在位者反应时间分布』改为由本次去重后 445(->n_episodes) 个 T3000 尾层机会自身的 r_blocks（open_block->close_block）经 closer_address 聚合得到，口径与原计划不同，已在 incumbents 字段中体现",
        ],
        "run_log_tail": log[-50:],
    }

    out_path = args.out_dir / "RH_LATENCY_CAPTURE_R15.json"
    out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False))
    logp(f"[DONE] wrote {out_path}")


if __name__ == "__main__":
    main()
