import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_followup import build


def test_rows_preserve_observed_swaps_and_unknowns_without_imputation(tmp_path):
    summary = tmp_path / "summary.json"
    gate = tmp_path / "gate.json"
    out = tmp_path / "out"
    tx = {"tx": "0x" + "ab" * 32, "source_block": 10, "source_txIndex": 2,
          "verified_trace": True, "receipt_flows_verified": True, "receipt_status_success": True,
          "full_tx_identity_match": True, "receipt_gas_cost_native_wei": 12,
          "receipt_l1Fee_field_present": False, "v2_swap_events_fresh_receipt": [
              {"pool": "0x" + "11" * 20, "amount0In": 0, "amount1In": 9,
               "amount0Out": 8, "amount1Out": 0, "logIndex": "0x2"}],
          "v4_swap_events_fresh_receipt": [], "erc20_net_flows_raw_by_token": {"0x" + "22" * 20: {"0x" + "33" * 20: 4}},
          "usdg_net_flows": {"0x" + "33" * 20: "4"}}
    summary.write_text(json.dumps({"transactions": [tx]}))
    gate.write_text(json.dumps({"state": "PAUSE", "reason": "REFERENCE_HEAD_UNKNOWN",
                                "reference_read_status": "HTTP_403", "lag_blocks": None,
                                "checked_utc_ns": 123}))
    result = build(summary, gate, out)
    with (out / "lh1-events.csv").open() as f:
        event = next(csv.DictReader(f))
    with (out / "lh1-scenarios.csv").open() as f:
        scenarios = list(csv.DictReader(f))
    assert result["source_transaction_rows"] == 1
    assert result["verified_trace_and_flow_rows"] == 1
    assert result["scenario_rows"] == 18
    assert result["usd_net_sum"] is None and result["daily_net"] is None
    assert event["sell_leg_pool"] == "UNKNOWN"
    assert json.loads(event["observed_pool_event_path_raw"])[0]["pool"] == "0x" + "11" * 20
    assert event["gas_cost_native_wei"] == "12"
    assert event["l1_fee_wei"] == "UNKNOWN"
    assert {s["sample_status"] for s in scenarios} == {"UNKNOWN"}
    assert all("HTTP_403" in s["reason"] for s in scenarios)
    report = (out / "REPORT-LH1-FOLLOWUP.md").read_text()
    assert report.startswith("[BLOCKED]")
    assert "HTTP_403" in report
