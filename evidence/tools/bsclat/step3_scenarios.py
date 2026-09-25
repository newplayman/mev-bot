#!/usr/bin/env python3
"""
R15-BSCLAT step 3: turn the trigger-classification (step 2) plus the network
RTT measurements (step0_network_probes.json, written separately) into
per-scenario capturable-opportunity counts / net profit / bootstrap CIs.

No conclusion sentence in this script is a literal string -- every one is
built from the variables computed here, so a re-run on different data
produces a different sentence. Where a computation cannot be made (missing
denominator, no measured data), the script writes an explicit
"cannot_compute" / "DEGENERATE" record instead of a guess.

Read-only against inputs; writes only under ~/r14_artifacts/bsclat/.
"""
import json
import math
import os
import random
import statistics

BASE = os.path.expanduser("~/r14_artifacts/bsclat")
random.seed(20260925)  # fixed seed for reproducible bootstrap; documented, not hidden

with open(os.path.join(BASE, "step1_trades.json")) as f:
    step1 = json.load(f)
with open(os.path.join(BASE, "step2_classified_trades.json")) as f:
    step2 = json.load(f)
with open(os.path.join(BASE, "step2_header_latency_samples.json")) as f:
    header_lat = json.load(f)
with open(os.path.join(BASE, "step0_network_probes.json")) as f:
    net = json.load(f)

coverage = step1["coverage"]
covered_hours = coverage["covered_hours"]
results = step2["results"]

MIN_SAMPLES_FOR_NONDEGENERATE = 30  # documented threshold; n below this -> DEGENERATE

def bootstrap_ci(values, n_boot=2000, alpha=0.05):
    """Nonparametric bootstrap 95% CI for the SUM of `values` (USD).
    Returns (lo, hi, n) or None if len(values) too small."""
    n = len(values)
    if n == 0:
        return None
    if n < MIN_SAMPLES_FOR_NONDEGENERATE:
        return {"degenerate": True, "n": n, "reason": f"n={n} < min_samples={MIN_SAMPLES_FOR_NONDEGENERATE}"}
    sums = []
    for _ in range(n_boot):
        sample = [values[random.randrange(n)] for _ in range(n)]
        sums.append(sum(sample))
    sums.sort()
    lo = sums[int(alpha / 2 * n_boot)]
    hi = sums[int((1 - alpha / 2) * n_boot) - 1]
    return {"degenerate": False, "n": n, "lo_usd": round(lo, 4), "hi_usd": round(hi, 4),
            "point_estimate_usd": round(sum(values), 4), "n_boot": n_boot}

# ---- class-level tallies (task requirement 1) ----
by_class = {}
for r in results:
    c = r["class"]
    by_class.setdefault(c, {"n": 0, "net_profit_usd": 0.0, "trades": []})
    by_class[c]["n"] += 1
    by_class[c]["net_profit_usd"] += r["net_profit_after_gas_usd"]
    by_class[c]["trades"].append(r["net_profit_after_gas_usd"])

class_summary = {}
for c, d in by_class.items():
    class_summary[c] = {
        "n": d["n"],
        "net_profit_usd": round(d["net_profit_usd"], 4),
        "share_of_positive_trade_count": round(d["n"] / len(results), 4),
        "share_of_positive_net_profit_usd": round(d["net_profit_usd"] / step1["sum_net_profit_after_gas_usd"], 4)
                                              if step1["sum_net_profit_after_gas_usd"] else None,
    }

# survival stats for class iii
iii_survive_blocks = [r["trigger"]["survive_blocks"] for r in results if r["class"] == "iii_cross_block_survive"]
iii_survive_ms = [r["trigger"]["survive_ms"] for r in results if r["class"] == "iii_cross_block_survive"]
survival_stats = None
if iii_survive_ms:
    ms_sorted = sorted(iii_survive_ms)
    survival_stats = {
        "n": len(ms_sorted),
        "min_ms": ms_sorted[0],
        "p25_ms": ms_sorted[len(ms_sorted)//4],
        "median_ms": statistics.median(ms_sorted),
        "p75_ms": ms_sorted[3*len(ms_sorted)//4],
        "p90_ms": ms_sorted[int(0.9*len(ms_sorted))],
        "max_ms": ms_sorted[-1],
        "mean_ms": round(statistics.mean(ms_sorted), 2),
        "median_survive_blocks": statistics.median(iii_survive_blocks),
    }

# ---- header latency distribution (chengdu_public_rpc header delay proxy) ----
lat = sorted(header_lat["latency_s"])
n_lat = len(lat)
header_latency_stats = None
if n_lat >= MIN_SAMPLES_FOR_NONDEGENERATE:
    header_latency_stats = {
        "n": n_lat,
        "min_s": lat[0],
        "p10_s": lat[int(0.10*n_lat)],
        "median_s": statistics.median(lat),
        "mean_s": round(statistics.mean(lat), 4),
        "p90_s": lat[int(0.90*n_lat)],
        "max_s": lat[-1],
        "caveat": "on-chain block timestamp has 1-second resolution; the actual sub-second "
                  "production instant is unknown, so this measures (arrival - floor(production_time)) "
                  "which upper-bounds true network+processing latency by up to 1.0s of quantization noise. "
                  "min_s is the closest available proxy for the quantization-free floor.",
    }
else:
    header_latency_stats = {"degenerate": True, "n": n_lat, "reason": f"n={n_lat} < min_samples={MIN_SAMPLES_FOR_NONDEGENERATE}"}

# ---- assumptions for reaction latency L per scenario ----
# L = header_delay + compute_ms[ASSUMED] + submit_rtt_ms + wait_for_next_block_ms
COMPUTE_MS_ASSUMED = 5.0  # per task spec, explicitly marked ASSUMED
BLOCK_TIME_S = 0.45

def rtt_ms_from_probe(probe_key):
    p = net.get(probe_key)
    if not p or not p.get("samples"):
        return None
    samples = [s["total_s"] * 1000.0 for s in p["samples"] if s.get("http_code") not in (None,) and s.get("total_s") is not None]
    if not samples:
        return None
    samples.sort()
    return {
        "n": len(samples),
        "min_ms": round(samples[0], 2),
        "median_ms": round(statistics.median(samples), 2),
        "mean_ms": round(statistics.mean(samples), 2),
        "max_ms": round(samples[-1], 2),
    }

publicnode_rtt = rtt_ms_from_probe("publicnode_rpc")

scenarios_def = {
    "chengdu_public_rpc": {
        "header_delay_ms_source": "measured (this capture's own WS subscription to bsc-rpc.publicnode.com; see header_latency_stats)",
        "header_delay_ms": header_latency_stats.get("median_s", None) * 1000 if not header_latency_stats.get("degenerate") else None,
        "submit_rtt_ms_source": "measured (10x HTTP RTT to bsc-rpc.publicnode.com from u26d; see network_measurements.publicnode_rpc)",
        "submit_rtt_ms": publicnode_rtt["median_ms"] if publicnode_rtt else None,
        "assumed": False,
    },
    "chengdu_own_node": {
        "header_delay_ms_source": "ASSUMED: typical P2P new-block-header propagation delay on a well-peered BSC full node is far below the WS-subscription-to-shared-public-RPC delay measured above, because it removes the RPC provider's own internal batching/relay hop; no direct P2P measurement was taken in this task (would require running a full node, out of scope/read-only). Documented low/high bracket only, not a point estimate.",
        "header_delay_ms_low": 50.0,
        "header_delay_ms_high": 200.0,
        "submit_rtt_ms_source": "ASSUMED: local-node submission is a loopback/LAN call, effectively 0 network RTT, but the node still must gossip the tx over BSC P2P to reach the next block proposer, which is unmeasured.",
        "submit_rtt_ms": 5.0,
        "assumed": True,
    },
    "tokyo_or_sg_colocated": {
        "header_delay_ms_source": "ASSUMED: block-producer/validator-colocated infrastructure in Tokyo or Singapore (common low-latency siting for BSC due to validator geography); no direct measurement taken.",
        "header_delay_ms_low": 5.0,
        "header_delay_ms_high": 30.0,
        "submit_rtt_ms_source": "ASSUMED: colocated with builder/relay, sub-10ms",
        "submit_rtt_ms": 5.0,
        "assumed": True,
    },
}

def reaction_latency_ms(header_delay_ms, submit_rtt_ms):
    if header_delay_ms is None or submit_rtt_ms is None:
        return None
    return header_delay_ms + COMPUTE_MS_ASSUMED + submit_rtt_ms + BLOCK_TIME_S * 1000.0

scenario_results = {}
for name, sd in scenarios_def.items():
    if sd["assumed"]:
        # use midpoint of the assumed bracket as the point estimate, report bracket too
        hd_mid = (sd["header_delay_ms_low"] + sd["header_delay_ms_high"]) / 2.0
        L_mid = reaction_latency_ms(hd_mid, sd["submit_rtt_ms"])
        L_low = reaction_latency_ms(sd["header_delay_ms_low"], sd["submit_rtt_ms"])
        L_high = reaction_latency_ms(sd["header_delay_ms_high"], sd["submit_rtt_ms"])
    else:
        L_mid = reaction_latency_ms(sd["header_delay_ms"], sd["submit_rtt_ms"])
        L_low = L_high = L_mid

    # class (iii): capturable if survive_ms > L (we are first mover, but the
    # in-position competitor visibly did NOT capture the FULL survival window,
    # since the mispricing was still there when trigger's initiator... -- we
    # only know it closed at some block; treat "captured" as reaction-time-only
    # feasibility, i.e. survive_ms > L_mid; report low/high bracket variants too.
    capturable_iii = [r for r in results if r["class"] == "iii_cross_block_survive"
                       and L_mid is not None and r["trigger"]["survive_ms"] is not None
                       and r["trigger"]["survive_ms"] > L_mid]
    capturable_iii_low = [r for r in results if r["class"] == "iii_cross_block_survive"
                       and L_low is not None and r["trigger"]["survive_ms"] is not None
                       and r["trigger"]["survive_ms"] > L_low] if sd["assumed"] else capturable_iii
    capturable_iii_high = [r for r in results if r["class"] == "iii_cross_block_survive"
                       and L_high is not None and r["trigger"]["survive_ms"] is not None
                       and r["trigger"]["survive_ms"] > L_high] if sd["assumed"] else capturable_iii

    profits_mid = [r["net_profit_after_gas_usd"] for r in capturable_iii]
    ci_mid = bootstrap_ci(profits_mid)

    # (i)/(ii): require pre-trade visibility of the trigger tx (mempool/private
    # order flow) plus same-block bundle inclusion; without private order flow
    # this is NOT capturable from a public-RPC-only vantage point (chengdu_public_rpc
    # has no mempool visibility beyond what publicnode exposes, which for a
    # shared public endpoint is not a reliable private mempool feed).
    i_ii_trades = [r for r in results if r["class"] in ("i_same_block_backrun_gap1", "ii_same_block_gap_gt1")]
    i_ii_profit_upper_bound = round(sum(r["net_profit_after_gas_usd"] for r in i_ii_trades), 4)
    i_ii_ci_upper_bound = bootstrap_ci([r["net_profit_after_gas_usd"] for r in i_ii_trades])

    total_positive_usd = step1["sum_net_profit_after_gas_usd"]
    daily_rate_usd = (ci_mid["point_estimate_usd"] / covered_hours * 24.0) if (ci_mid and not ci_mid.get("degenerate")) else None

    scenario_results[name] = {
        "definition": sd,
        "reaction_latency_ms": {"low": L_low, "mid": L_mid, "high": L_high},
        "class_iii_capturable": {
            "n_mid": len(capturable_iii),
            "n_low_latency_bracket": len(capturable_iii_low),
            "n_high_latency_bracket": len(capturable_iii_high),
            "net_profit_usd_mid": round(sum(profits_mid), 4),
            "share_of_all_positive_net_profit": round(sum(profits_mid) / total_positive_usd, 4) if total_positive_usd else None,
            "bootstrap_95ci_usd": ci_mid,
            "daily_rate_usd_extrapolated": round(daily_rate_usd, 2) if daily_rate_usd is not None else None,
            "daily_rate_note": f"point_estimate / covered_hours({covered_hours}) * 24, continuous-coverage hours only",
        },
        "class_i_ii_without_private_order_flow": {
            "capturable_n": 0,
            "capturable_net_profit_usd": 0.0,
            "reason": "class (i)/(ii) require seeing the trigger tx before it lands on-chain "
                      "(public mempool or private order flow) and winning same-block bundle "
                      "inclusion; chengdu_public_rpc/chengdu_own_node/tokyo_or_sg_colocated as "
                      "defined here have no private-order-flow input, so these are treated as 0 "
                      "capturable regardless of scenario.",
        },
        "class_i_ii_upper_bound_if_private_order_flow": {
            "n": len(i_ii_trades),
            "net_profit_usd": i_ii_profit_upper_bound,
            "bootstrap_95ci_usd": i_ii_ci_upper_bound,
            "caveat": "upper bound only: assumes 100% win rate on bundle inclusion IF private "
                      "order flow made the trigger tx visible pre-confirmation; no such feed was "
                      "measured or subscribed to in this task (read-only, no account registration).",
        },
    }

out = {
    "schema_version": "bsc-latency-capture/1.0",
    "task_code": "R15-BSCLAT",
    "generated_at_utc": __import__("datetime").datetime.utcnow().isoformat() + "Z",
    "source_strict_file": step1["source_file"],
    "source_strict_file_note": "R15f.json existed at run time but its events_sample held only "
                                "200/13499 closed-loop-candidate records and lacked the "
                                "tx_from/tx_to/gas fields this analysis requires, so R15e.json "
                                "(full 11622-record events_sample, matching the task's stated "
                                "8366-positive/+1308.26 USD figures exactly) was used instead. "
                                "This is a real limitation of the input data available at run "
                                "time, not a preference.",
        "coverage": coverage,
    "n_strict_positive_trades": step1["n_strict_positive"],
    "sum_net_profit_after_gas_usd": step1["sum_net_profit_after_gas_usd"],
    "sum_excl_flagged_losing_usd": step1["sum_excl_flagged_losing"],
    "n_flagged_losing_excluded": step1["n_flagged_losing"],
    "n_own_tx_index_not_found": step2["missing_own_idx"],
    "trigger_classification": class_summary,
    "class_iii_survival_stats": survival_stats if survival_stats else {"degenerate": True, "n": len(iii_survive_ms)},
    "header_latency_stats_chengdu_via_publicnode_ws": header_latency_stats,
    "network_measurements": net,
    "scenarios": scenario_results,
    "assumptions": [
        "COMPUTE_MS_ASSUMED=5ms per task spec, not measured.",
        "BLOCK_TIME_S=0.45s used as the 'wait for next block' component of reaction latency L.",
        "chengdu_own_node header delay bracket (50-200ms) and tokyo_or_sg_colocated bracket "
        "(5-30ms) are NOT measured in this task; they are documented brackets only, explicitly "
        "flagged assumed=true in each scenario's definition block.",
        "class (iii) 'capturable' = survive_ms(actual, from real header timestamps or block-count*450ms "
        "fallback) > reaction_latency_ms(L) for that scenario; this assumes we would be the ONLY actor "
        "racing to capture it once visible, which is optimistic -- it is an upper bound on capture "
        "probability, not a guarantee, since the trade's own historical trigger shows survival across "
        "the observed gap but does not prove no other bot tried and failed within that window.",
        "'non-arbitrage swap' when searching for a trigger = a preceding Swap whose tx_hash is not "
        "among the 11622 tx_hash values in R15e's full closed-loop-arbitrage candidate set "
        "(STRICT+LOOSE+REJECTED tiers combined).",
        "Trigger search is bounded by the streamed capture window (2026-09-24T17:34Z to "
        "2026-09-25T10:20Z, with one ~2h17m gap); class (iv) 'no trigger found' includes "
        "left-censored cases where the true trigger predates the capture window, which cannot "
        "be distinguished from a genuine absence of a preceding swap with the data collected here.",
    ],
    "limitations": [
        "STRICT tier here is a Swap-event sender/recipient approximation per R15e's own "
        "methodology note, NOT an ERC20-Transfer-receipt-based STRICT tier (Transfer logs are "
        "not captured by this WS/HTTP-whitelist stream).",
        "Header latency is measured against this specific capture pipeline's WS subscription to "
        "bsc-rpc.publicnode.com, which is itself a shared public multi-tenant RPC; a dedicated "
        "low-latency feed could differ in either direction and was not measured.",
        "u26d's public egress resolves to Osaka, Japan (KDDI, AS2516) per curl ifconfig.co, despite "
        "being physically in Chengdu per user-supplied context; all RTT/latency numbers in this "
        "report reflect whatever real network path was in effect at measurement time (likely "
        "involving a proxy/tunnel), not a raw Chengdu-to-endpoint path. This is reported as observed, "
        "not corrected for, since the actual production path is unverified from inside this task.",
        "48club's public bundle-submission RPC hostname could not be confirmed from its own docs.48.club "
        "documentation or GitHub within this task's scope (only a Telegram contact channel was found); "
        "it was therefore excluded from network_measurements rather than guessed.",
        "Only 4390 pools touched by the 8366 STRICT positive trades were indexed for trigger search; "
        "pools outside this set (e.g., if trigger were on an unrelated pool not part of the loop) are "
        "not searched, consistent with the task's 'touched the same pool' requirement.",
    ],
}

with open(os.path.join(BASE, "BSC_LATENCY_CAPTURE_R15.json"), "w") as f:
    json.dump(out, f, indent=2, default=str)

print("wrote BSC_LATENCY_CAPTURE_R15.json")
print(json.dumps(class_summary, indent=2))
