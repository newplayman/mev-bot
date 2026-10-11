import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_followup_state import build, decide, identify_sell_legs


def test_data_driven_verdict_flips_with_net_returns():
    positive = [{"sample_status": "MODELED", "capital_usd": 1000, "net_return_usd": 2} for _ in range(5)]
    negative = [{"sample_status": "MODELED", "capital_usd": 1000, "net_return_usd": -2} for _ in range(5)]
    assert decide(positive)["verdict"] == "POSITIVE"
    assert decide(negative)["verdict"] == "NEGATIVE"
    zero = [{"sample_status": "MODELED", "capital_usd": 1000, "net_return_usd": 0} for _ in range(5)]
    assert decide(zero)["verdict"] == "ZERO_WITHIN_EPSILON"


def test_small_sample_and_near_zero_denominator_are_degenerate_excluded():
    rows = [{"sample_status": "MODELED", "capital_usd": 1000, "net_return_usd": 1},
            {"sample_status": "MODELED", "capital_usd": 0, "net_return_usd": 99},
            {"sample_status": "UNKNOWN", "capital_usd": 1000, "net_return_usd": "UNKNOWN"}]
    result = decide(rows)
    assert result["verdict"] == "DEGENERATE"
    assert result["eligible_n"] == 1 and result["degenerate_n"] == 1
    assert result["excluded_unknown_n"] == 1 and result["median_net_usd"] is None


def test_zero_valid_rows_are_degenerate_and_never_enter_total_metrics():
    result = decide([{"sample_status": "UNKNOWN", "capital_usd": 1000,
                      "net_return_usd": "UNKNOWN"} for _ in range(28)])
    assert result["verdict"] == "DEGENERATE"
    assert result["eligible_n"] == 0 and result["excluded_unknown_n"] == 28
    assert result["median_net_usd"] is None and result["sum_net_usd"] is None


def test_sell_leg_uses_bound_currency_and_positive_pool_delta():
    wsnet = "0x" + "11" * 20
    other = "0x" + "22" * 20
    pool_id = "0x" + "33" * 32
    manager = "0x" + "44" * 20
    tx = {"v4_swap_events_fresh_receipt": [{"pool": manager, "pool_id": pool_id,
                                               "amount0": 123, "amount1": -456, "logIndex": "0x7"}],
          "v2_swap_events_fresh_receipt": []}
    init = {pool_id: {"currency0": wsnet, "currency1": other, "fee_raw": 3000,
                      "tick_spacing": 10, "hooks": "0x" + "00" * 20,
                      "transaction_hash": "0x" + "55" * 32, "block_number": 1,
                      "emitter": manager}}
    legs = identify_sell_legs(tx, {}, init, wsnet)
    assert len(legs) == 1 and legs[0]["amount_raw"] == 123
    tx["v4_swap_events_fresh_receipt"][0]["amount0"] = -123
    assert identify_sell_legs(tx, {}, init, wsnet) == []


def test_report_build_marks_unverified_model_bins_degenerate_and_keeps_totals_unknown(tmp_path):
    tx_hash = "0x" + "11" * 32
    block_hash = "0x" + "22" * 32
    summary = tmp_path / "summary.json"
    state = tmp_path / "state.jsonl"
    initialize = tmp_path / "init.jsonl"
    out = tmp_path / "out"
    tx = {"tx": tx_hash, "source_block": 10, "source_txIndex": 0, "block_hash": block_hash,
          "verified_trace": True, "receipt_flows_verified": True, "receipt_status_success": True,
          "full_tx_identity_match": True, "receipt_gas_cost_native_wei": 1,
          "receipt_l1Fee_field_present": False, "erc20_net_flows_raw_by_token": {},
          "v2_swap_events_fresh_receipt": [], "v4_swap_events_fresh_receipt": []}
    header = {"number": "0xa", "hash": block_hash, "timestamp": "0x64", "transactions": [tx_hash]}
    summary.write_text(json.dumps({"transactions": [tx]}))
    state.write_text(json.dumps({"tx": tx_hash, "block": 10, "block_hash": block_hash,
                                 "source_block_hash": block_hash,
                                 "state_values": {"liquidation_block:header": header,
                                                  "tminus60_approx_b528:header": {"timestamp": "0x2e"},
                                                  "post_liquidation_10min_approx_b6000:header": {"timestamp": "0x2bc"}}}) + "\n")
    initialize.write_text("")
    result = build(summary, state, initialize, None, out, "0x" + "33" * 20)
    assert result["scope_verified_rows"] == 1
    assert result["scenario_rows"] == 18
    assert result["total_verdict"] == "INCOMPLETE"
    assert result["degenerate_group_count"] == 18
    assert result["usd_net_sum"] is None and result["daily_net_usd"] is None
    assert (out / "REPORT-LH1-FOLLOWUP.md").read_text().startswith("[BLOCKED]")


def test_report_denominator_uses_observed_pool_ids_not_only_found_initializations(tmp_path):
    tx_hash = "0x" + "11" * 32
    block_hash = "0x" + "22" * 32
    pool_id = "0x" + "33" * 32
    manager = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
    summary, state, initialize, out = (tmp_path / "summary.json", tmp_path / "state.jsonl",
                                      tmp_path / "init.jsonl", tmp_path / "out")
    tx = {"tx": tx_hash, "source_block": 10, "source_txIndex": 0, "block_hash": block_hash,
          "verified_trace": True, "receipt_flows_verified": True, "receipt_status_success": True,
          "full_tx_identity_match": True, "receipt_gas_cost_native_wei": 1,
          "receipt_l1Fee_field_present": False, "erc20_net_flows_raw_by_token": {},
          "v2_swap_events_fresh_receipt": [], "v4_swap_events_fresh_receipt": [
              {"pool": manager, "pool_id": pool_id, "amount0": 1, "amount1": -1, "logIndex": "0x1"}]}
    summary.write_text(json.dumps({"transactions": [tx]}))
    header = {"number": "0xa", "hash": block_hash, "timestamp": "0x64", "transactions": [tx_hash]}
    state.write_text(json.dumps({"tx": tx_hash, "block": 10, "source_block_hash": block_hash,
                                 "state_values": {"liquidation_block:header": header}}) + "\n")
    initialize.write_text("")
    result = build(summary, state, initialize, None, out, "0x" + "44" * 20)
    report = (out / "REPORT-LH1-FOLLOWUP.md").read_text()
    assert result["v4_event_pool_ids"] == [pool_id]
    assert result["v4_event_pool_ids_with_verified_initialize"] == []
    assert result["v4_event_pool_ids_missing_initialize"] == [pool_id]
    assert "V4 event poolIds=1, source-bound Initialize=0" in report
    assert pool_id in report


def test_real_bound_sell_event_stays_unknown_without_ticks_or_canonical_state(tmp_path):
    tx_hash = "0x" + "11" * 32
    block_hash = "0x" + "22" * 32
    manager = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
    pool_id = "0x" + "44" * 32
    wsnet, other = "0x" + "33" * 20, "0x" + "55" * 20
    summary, state, initialize = (tmp_path / "summary.json", tmp_path / "state.jsonl", tmp_path / "init.jsonl")
    out = tmp_path / "out"
    tx = {"tx": tx_hash, "source_block": 10, "source_txIndex": 0, "block_hash": block_hash,
          "verified_trace": True, "receipt_flows_verified": True, "receipt_status_success": True,
          "full_tx_identity_match": True, "receipt_gas_cost_native_wei": 1,
          "receipt_l1Fee_field_present": False, "erc20_net_flows_raw_by_token": {},
          "v2_swap_events_fresh_receipt": [], "v4_swap_events_fresh_receipt": [
              {"pool": manager, "pool_id": pool_id, "amount0": -9, "amount1": 8,
               "sqrtPriceX96": 1 << 96, "liquidity": 100, "tick": 0, "fee": 3000, "logIndex": "0x1"}]}
    header = {"number": "0xa", "hash": block_hash, "timestamp": "0x64", "transactions": [tx_hash]}
    state.write_text(json.dumps({"tx": tx_hash, "block": 10, "source_block_hash": block_hash,
                                 "state_values": {"liquidation_block:header": header,
                                                  "tminus60_approx_b528:header": {"timestamp": "0x2e"}}}) + "\n")
    initialize.write_text(json.dumps({"pool_id": pool_id, "currency0": other, "currency1": wsnet,
                                      "fee_raw": 3000, "tick_spacing": 10,
                                      "hooks": "0x" + "00" * 20, "transaction_hash": "0x" + "66" * 32,
                                      "block_number": 1, "emitter": manager,
                                      "canonical_status": "VERIFIED"}) + "\n")
    summary.write_text(json.dumps({"transactions": [tx]}))
    result = build(summary, state, initialize, None, out, wsnet)
    with (out / "lh1-events.csv").open() as f:
        event = next(csv.DictReader(f))
    with (out / "lh1-scenarios.csv").open() as f:
        scenarios = list(csv.DictReader(f))
    scenario = next(row for row in scenarios if row["single_sided_asset"] == "wsNET")
    assert event["sell_leg_count"] == "1"
    assert event["state_tx_index_membership_match"] == "True"
    assert scenario["sample_status"] == "UNKNOWN"
    assert "ticks or liquidityNet unavailable" in scenario["reason"]
    assert scenario["net_return_usd"] == "UNKNOWN"
    assert result["total_verdict"] == "INCOMPLETE"
    broken_state = json.loads(state.read_text())
    broken_state["state_values"]["liquidation_block:header"]["hash"] = "0x" + "77" * 32
    state.write_text(json.dumps(broken_state) + "\n")
    out2 = tmp_path / "identity-mismatch"
    build(summary, state, initialize, None, out2, wsnet)
    with (out2 / "lh1-events.csv").open() as f:
        mismatched = next(csv.DictReader(f))
    assert mismatched["state_source_block_hash_match"] == "False"
    with (out2 / "lh1-scenarios.csv").open() as f:
        mismatched_scenario = next(csv.DictReader(f))
    assert mismatched_scenario["net_return_usd"] == "UNKNOWN"
