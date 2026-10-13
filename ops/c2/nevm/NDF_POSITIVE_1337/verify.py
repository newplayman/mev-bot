#!/usr/bin/env python3
"""
Verification script for ND-F Positive Sample at 13:37:39Z (Block 48435936).
Checks arithmetic, causal consistency, continuity status, and sha256 integrity.
"""
import os
import sys
import json
import hashlib
from datetime import datetime, timezone

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    numbers_file = os.path.join(base_dir, "numbers.json")
    with open(numbers_file) as f:
        nums = json.load(f)

    # 1. SHA256 Verification of Inputs
    sum_info = nums["input_provenance"]["summary_json"]
    snap_info = nums["input_provenance"]["seg2_samples_initial_stat_prefix_jsonl"]

    assert os.path.exists(sum_info["path"]), f"Missing {sum_info['path']}"
    assert os.path.exists(snap_info["path"]), f"Missing {snap_info['path']}"

    assert sha256_file(sum_info["path"]) == sum_info["sha256"], "SUMMARY.json sha256 mismatch!"
    assert sha256_file(snap_info["path"]) == snap_info["sha256"], "seg2 snapshot sha256 mismatch!"
    print("[PASS] SHA256 integrity check passed.")

    # 2. Verify Sample from SUMMARY.json
    with open(sum_info["path"]) as f:
        sum_data = json.load(f)
    pos_samples = sum_data.get("positive_net_bps_examples", [])
    assert len(pos_samples) == 1, f"Expected 1 positive sample, found {len(pos_samples)}"
    s = pos_samples[0]
    assert s["block"] == 48435936
    assert s["asset_id"] == "@207"
    assert s["net_bps"] == 19.413680236940394

    rm = s["raw_market"]
    assert rm["age_ms"] == 753.142578125
    assert rm["response_time_ms"] == 1791898578347
    assert rm["continuity_burst"]["status"] == "UNKNOWN"
    assert abs(rm["continuity_burst"]["first_core_book_age_ms"] - 80732.62451171875) < 1e-4
    print("[PASS] SUMMARY.json sample fields verified.")

    # 3. Arithmetic Verification
    edge = [e for e in rm["executable_edges"] if e["target_quote_units"] == 200 and e["side"] == "sell_base"][0]
    pq = [q for q in rm["pool_quote"]["quotes"] if q["target_core_quote_units"] == 200 and q["side"] == "sell_base"][0]

    # Amount in / out
    amount_in_base = int(pq["amount_in_raw"]) / 10**pq["token_in_decimals"]
    amount_out_quote = int(pq["amount_out_raw"]) / 10**pq["amount_out_decimals"]
    assert abs(amount_in_base - 2.46578720256441856) < 1e-12
    assert abs(amount_out_quote - 201.124907) < 1e-6

    # Core buy cost
    core_quote_cost = edge["core_depth"]["quote_units"]
    assert abs(core_quote_cost - 200.59425471581804) < 1e-8

    # Gross diff & bps
    gross_diff = amount_out_quote - core_quote_cost
    assert abs(gross_diff - 0.53065228418196) < 1e-8
    calc_gross_bps = (gross_diff / core_quote_cost) * 10000.0
    assert abs(calc_gross_bps - edge["gross_bps"]) < 1e-8
    assert abs(calc_gross_bps - 26.454012101879183) < 1e-8

    # Gas cost
    gas_est = edge["gas_estimate"]
    gas_price_wei = edge["gas_price_wei"]
    native_px = edge["native_quote_price"]
    calc_gas_quote = gas_est * (gas_price_wei * 1e-18) * native_px
    assert abs(calc_gas_quote - edge["gas_cost_quote_units"]) < 1e-12
    assert abs(calc_gas_quote - 0.0008090340388695611) < 1e-12

    gas_bps = (calc_gas_quote / core_quote_cost) * 10000.0
    calc_net_bps = calc_gross_bps - edge["core_fee_bps_reference"] - gas_bps
    assert abs(calc_net_bps - edge["net_bps"]) < 1e-8
    assert abs(calc_net_bps - 19.413680236940394) < 1e-8
    print("[PASS] Arithmetic verification (gross 26.45 bps, net 19.41 bps, denom 200.59) passed.")

    # 4. Causal Inconsistency Verification
    core_ts_dt = datetime.fromtimestamp(rm["response_time_ms"] / 1000.0, timezone.utc)
    quoter_cap_dt = datetime.fromisoformat(rm["capture_utc"])
    skew_sec = (quoter_cap_dt - core_ts_dt).total_seconds()
    assert abs(skew_sec - 80.7303071) < 1e-2
    assert skew_sec > 80.0, "Core timestamp and Quoter timestamp must show >80s gap!"
    print(f"[PASS] Causal skew confirmed: {skew_sec:.3f} seconds between Core book and DEX quote.")

    # 5. Sequence Check (5 samples)
    with open(snap_info["path"]) as f:
        lines = f.readlines()
    records = [json.loads(l) for l in lines]
    target_idx = [i for i, r in enumerate(records) if r.get("block") == 48435936][0]
    assert target_idx == 2503

    seq = records[target_idx - 2 : target_idx + 3]
    net_bps_list = [s["markets"][0]["net_bps"] for s in seq]
    assert net_bps_list[0] < 0 and net_bps_list[1] < 0
    assert net_bps_list[2] > 0
    assert net_bps_list[3] < 0 and net_bps_list[4] < 0
    print("[PASS] 5-sample continuity confirmed (isolated positive among 4 negative samples).")

    print("\nALL VERIFICATIONS PASSED SUCCESSFULLY.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
