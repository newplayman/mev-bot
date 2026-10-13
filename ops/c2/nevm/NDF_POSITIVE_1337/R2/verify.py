#!/usr/bin/env python3
"""
Verification script for ND-F Positive Sample R2 High Audit (Block 48435936 / 13:37:39Z).
Validates SHA256 provenances, exact arithmetic, dual ages (prequote vs publish),
source code block-tag pinning chain, Q1-Q3 parameters, and layered verdict state.
Exit 0 on success.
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

    # 1. SHA256 Provenance Verification
    sum_info = nums["input_provenance"]["summary_json"]
    snap_info = nums["input_provenance"]["seg2_samples_initial_stat_prefix_jsonl"]

    assert os.path.exists(sum_info["path"]), f"Missing SUMMARY.json: {sum_info['path']}"
    assert os.path.exists(snap_info["path"]), f"Missing snapshot: {snap_info['path']}"

    assert sha256_file(sum_info["path"]) == sum_info["sha256"], "SUMMARY.json sha256 mismatch!"
    assert sha256_file(snap_info["path"]) == snap_info["sha256"], "seg2 snapshot sha256 mismatch!"

    # Also verify local copy of source script matches remote sha256
    local_src = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/tools/onchain_research/nd_hl_passive_f.py"
    assert os.path.exists(local_src), "Source missing; cannot claim source pin verification"
    if os.path.exists(local_src):
        assert sha256_file(local_src) == nums["input_provenance"]["source_script"]["sha256"], "Source script sha256 mismatch!"
    print("[PASS] SHA256 integrity check passed.")

    # 2. Sample Data Verification from SUMMARY.json
    with open(sum_info["path"]) as f:
        sum_data = json.load(f)
    pos_samples = sum_data.get("positive_net_bps_examples", [])
    assert len(pos_samples) == 1, f"Expected 1 positive sample, found {len(pos_samples)}"
    s = pos_samples[0]
    assert s["block"] == 48435936
    assert s["asset_id"] == "@207"
    assert abs(s["net_bps"] - 19.413680236940394) < 1e-9

    rm = s["raw_market"]
    assert abs(rm["age_ms"] - 753.142578125) < 1e-6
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

    nom_net_diff = gross_diff - (core_quote_cost * 0.0007) - calc_gas_quote
    assert abs(nom_net_diff - 0.3894272718420178) < 1e-8
    print("[PASS] Arithmetic verification (gross 26.454 bps, net 19.414 bps, nominal diff 0.389427 quote units) passed.")

    # 4. Temporal Alignment and Dual Ages
    # Block timestamp: 13:36:17Z
    # Core book timestamp: 13:36:18.347Z -> 1.347s difference
    core_ts_sec = rm["response_time_ms"] / 1000.0
    block_ts_sec = datetime.fromisoformat(nums["sample_identification"]["block_timestamp_utc"]).timestamp()
    core_block_delta = core_ts_sec - block_ts_sec
    assert abs(core_block_delta - 1.347) < 1e-3, f"Unexpected core-block delta: {core_block_delta}"

    # Prequote age (computed at line 750 before quote)
    prequote_age_ms = rm["age_ms"]
    assert abs(prequote_age_ms - 753.142578125) < 1e-4

    # Publish age (from core book to capture_utc)
    quoter_cap_dt = datetime.fromisoformat(rm["capture_utc"])
    core_ts_dt = datetime.fromtimestamp(core_ts_sec, timezone.utc)
    publish_skew_sec = (quoter_cap_dt - core_ts_dt).total_seconds()
    assert abs(publish_skew_sec - 80.7303071) < 1e-2
    print(f"[PASS] Temporal alignment confirmed: Core vs Block delta = {core_block_delta:.3f}s; prequote_age = {prequote_age_ms:.1f}ms; publish_age = {publish_skew_sec:.3f}s.")

    # 5. Source Code Block-Tag Pinning Chain Verification
    if os.path.exists(local_src):
        with open(local_src) as f:
            lines = f.readlines()
        # line 750: age_ms calculated before quotes
        assert "age_ms=(time.time()*1000-float(book[\"time\"]))" in lines[749]
        # line 753: hex(block) passed to pool_slot0
        assert "pool_slot0(c,pool[\"address\"],hex(block))" in lines[752]
        # line 754: hex(block) passed to executable_pool_quotes
        assert "executable_pool_quotes(c,pair,pair.get(\"v3_pools\",[]),book,hex(block))" in lines[753]
        # line 315: block_tag passed to evm_call
        assert "evm_call(client,pool.get(\"quoter_v2\",V3_QUOTER_V2),data,\"v3_executable_quote\",block_tag)" in lines[314]
        # line 188-189: evm_call formats eth_call with block_tag
        assert "rpc(client,\"eth_call\",[{\"to\":to,\"data\":data},block_tag],tag)" in lines[188]
        print("[PASS] Source code block-tag pinning verified (lines 188-189, 315, 750, 753-754).")

    # 6. Section 1 Three Questions Parameter Validation
    q1 = nums["section1_three_questions"]["q1_extra_fixed_cost_annual_usd"]
    assert q1 == 0.0

    q2 = nums["section1_three_questions"]["q2_prefunded_capital_requirements"]
    core_total = q2["core_l1_quote_units"]
    assert abs(core_total - 200.7346706941191) < 1e-8
    assert abs(q2["evm_base_units"] - 2.46578720256441856) < 1e-12
    assert abs(q2["evm_gas_hype"] - 0.000009963534736868) < 1e-12
    assert q2["capital_authorization"] == "NONE"
    assert "0.01" not in str(q2.get("evm_gas_hype"))

    q3 = nums["section1_three_questions"]["q3_sensitivity_and_atomicity"]
    assert q3["evm_flashloan_core_relief"] == "UNKNOWN"
    assert q3["cross_domain_joint_rollback"] == "UNKNOWN"
    print("[PASS] Section 1 three questions parameters strictly verified (Q1=0, Q2=200.73467 quote units, Q3=UNKNOWN).")

    # 7. Layered Verdicts Validation
    verdicts = nums["verdict_layers"]
    assert verdicts["measurement_arithmetic"] == "PASS"
    assert verdicts["historical_observation"] == "PASS_OR_UNKNOWN"
    assert verdicts["realtime_capturability"] == "UNKNOWN"
    assert verdicts["continuous_reproducibility"] == "UNKNOWN"
    assert verdicts["route_action"] == "READ_ONLY_CONTINUE"
    print("[PASS] Layered verdicts validated (no fabricated causal FAIL).")

    # 8. Sequence Check (5 samples)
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

    print("\nALL R2 HIGH VERIFICATIONS PASSED SUCCESSFULLY.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
