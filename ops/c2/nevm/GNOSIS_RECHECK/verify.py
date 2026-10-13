#!/usr/bin/env python3
"""
Verify script for Gnosis Recheck offline audit.
Reads only specified small files:
- 14 window result.json files (and cyclic_txs.json for gas)
- nc_rpc_pools.json
- manifest.json
- numbers.json
Performs lightweight recalculation and asserts exact match. Exit 0 on success.
"""

import os
import sys
import json
import hashlib
import numpy as np

def verify():
    repo_root = os.getcwd()
    out_dir = os.path.join(repo_root, "ops/c2/nevm/GNOSIS_RECHECK")
    numbers_file = os.path.join(out_dir, "numbers.json")

    if not os.path.exists(numbers_file):
        print(f"FAIL: {numbers_file} does not exist", file=sys.stderr)
        sys.exit(1)

    with open(numbers_file) as f:
        stored = json.load(f)

    base_cache = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/t106_final_20261011T2200Z/main"
    art_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3"

    # 1. Verify file SHAs
    shas = stored["evidence_files_sha256"]
    for fname, exp_sha in shas.items():
        if fname in ("REPORT-NR-RECHECK.md", "REPORT-NC_VERDICTS.md", "REPORT-NC_MIGRATION.md"):
            fp = os.path.join(art_dir, "ops/c2/nevm", fname)
        elif fname == "nc_rpc_pools.json":
            fp = os.path.join(art_dir, "tools/onchain_research", fname)
        elif fname == "manifest.json":
            fp = os.path.join(base_cache, fname)
        else:
            continue
        if os.path.exists(fp):
            with open(fp, "rb") as f:
                cur_sha = hashlib.sha256(f.read()).hexdigest()
            assert cur_sha == exp_sha, f"SHA mismatch for {fname}: {cur_sha} != {exp_sha}"
        else:
            raise AssertionError(f"Missing evidence file {fp}")

    # 2. Verify 14 windows
    hours = [f"gnosis_20261008_h{i:02d}" for i in range(14)]
    recalc_trim_h = []

    for i, h in enumerate(hours):
        res_p = os.path.join(base_cache, h, "result.json")
        assert os.path.exists(res_p), f"Missing {res_p}"
        with open(res_p, "rb") as f:
            content = f.read()
            r_sha = hashlib.sha256(content).hexdigest()
        w_d = json.loads(content.decode("utf-8"))

        entry = stored["windows"][i]
        assert entry["window_id"] == h
        assert entry["sha256"] == r_sha
        assert entry["from_block"] == w_d["window"]["from_block"]
        assert entry["to_block"] == w_d["window"]["to_block"]
        assert entry["cyclic_count"] == w_d["cyclic"]

        # Verify trimmed net per hour
        trim_h = w_d["dust_excluded_trimmed_net_usd_per_hour"]
        assert abs(entry["dust_excluded_trimmed_net_usd_per_hour"] - trim_h) < 1e-9
        recalc_trim_h.append(trim_h)

    # Missing window verification
    h14_res = os.path.join(base_cache, "gnosis_20261008_h14", "result.json")
    assert not os.path.exists(h14_res), "h14 result.json unexpectedly exists"

    # 3. Verify distributions
    calc_med = float(np.median(recalc_trim_h))
    calc_mean = float(np.mean(recalc_trim_h))
    assert abs(stored["distribution"]["all_14h"]["median_usd_per_hour"] - calc_med) < 1e-9
    assert abs(stored["distribution"]["all_14h"]["mean_usd_per_hour"] - calc_mean) < 1e-9

    despiked = [v for j, v in enumerate(recalc_trim_h) if j != 11]
    desp_med = float(np.median(despiked))
    desp_mean = float(np.mean(despiked))
    assert abs(stored["distribution"]["despiked_13h_excl_h11"]["median_usd_per_hour"] - desp_med) < 1e-9
    assert abs(stored["distribution"]["despiked_13h_excl_h11"]["mean_usd_per_hour"] - desp_mean) < 1e-9

    # Recompute cached fee distribution, rather than only scenario self-consistency.
    import statistics
    cached_gas = []
    for h in hours:
        for row in json.load(open(os.path.join(base_cache, h, "cyclic_txs.json"))):
            assert abs(row["gas_native"] - row["gas_wei"] / 10**18) < 1e-16
            cached_gas.append(row["gas_native"])
    assert len(cached_gas) == stored["gas_analysis"]["cyclic_tx_sample_count"]
    for key, value in [("min", min(cached_gas)), ("median", statistics.median(cached_gas)), ("mean", statistics.mean(cached_gas)), ("max", max(cached_gas))]:
        assert abs(value - stored["gas_analysis"]["per_tx_native_xdai"][key]) < 1e-15
    # 4. Verify gas stats
    gas_min = stored["gas_analysis"]["per_tx_native_xdai"]["min"]
    gas_med = stored["gas_analysis"]["per_tx_native_xdai"]["median"]
    gas_max = stored["gas_analysis"]["per_tx_native_xdai"]["max"]
    assert stored["gas_analysis"]["scenarios"]["10_txs_min_xdai"] == 10 * gas_min
    assert stored["gas_analysis"]["scenarios"]["100_txs_max_xdai"] == 100 * gas_max

    # 5. Verify Three Questions Assertions
    tq = stored["three_questions_accounting"]
    assert tq["q1_cost"]["rpc_cost_daily_usd"] == 0.0
    assert tq["q1_cost"]["rpc_cost_monthly_usd"] == 0.0
    assert tq["q1_cost"]["rpc_cost_annual_usd"] == 0.0
    assert tq["q2_inventory_atomic"]["inventory_required_usd"] == "UNKNOWN"
    assert tq["q2_inventory_atomic"]["flashloan_support_on_gnosis"] == "UNKNOWN"
    assert tq["q3_expected_net_and_competition"]["bot_expected_net"] == "UNKNOWN"
    assert tq["q3_expected_net_and_competition"]["observed_market_net_is_bot_profit"] is False

    print("VERIFICATION SUCCESS: All Gnosis recheck numbers, distributions, and strict boundaries validated.")
    print(f"Summary: 14 Windows Median=${calc_med:.4f}/h, Mean=${calc_mean:.4f}/h | De-spiked Median=${desp_med:.4f}/h, Mean=${desp_mean:.4f}/h | Exit 0")
    sys.exit(0)

if __name__ == "__main__":
    verify()
