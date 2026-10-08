#!/usr/bin/env python3
"""Fetch receipt fee fields for the captured swap; preserve unknown components."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from t003_live_sample import SWAP_TOPIC
from t003_pair_inventory import _endpoint
from t003_pooltogether_census import CensusError, RpcClient, receipt_fee_components


def check(out_dir: Path) -> dict:
    sample_path = out_dir / "base_pair_swap_sample.json"
    sample = json.loads(sample_path.read_text(encoding="utf-8"))
    record = sample["records"][0]
    tx_hash = record["tx_hash"]
    url, alias = _endpoint("base")
    client = RpcClient(url, rps=0.5, call_budget=5000,
                       usage_path=out_dir / "rpc_usage_state.json", provider_alias=alias)
    try:
        receipt = client.call("eth_getTransactionReceipt", [tx_hash])
        if not isinstance(receipt, dict):
            raise CensusError("Receipt missing")
        l2 = int(record["gas_used"]) * int(record["effective_gas_price_wei"])
        fee_data = receipt_fee_components(receipt, l2)
        pair_events = sum(1 for item in receipt.get("logs", [])
                          if item.get("topics") and item["topics"][0].lower() == SWAP_TOPIC)
        record.update(fee_data)
        record["gas_cost_native_wei_subtotal"] = str(l2)
        record["gas_cost_usd"] = None
        record["gas_scope"] = "whole_transaction"
        record["same_tx_liquidation_pair_event_count"] = pair_events
        record["gas_attribution_note"] = "Receipt gas is transaction-wide; do not assign it to each pair event or treat it as pair-specific net profit."
        record["block_timestamp_utc"] = datetime.fromtimestamp(record["timestamp"], timezone.utc).isoformat()
        result = {"provider_alias": alias, "chain_id": 8453, "tx_hash": tx_hash,
                  "gas_used": receipt.get("gasUsed"), "effective_gas_price": receipt.get("effectiveGasPrice"),
                  "fee_fields_present": fee_data["receipt_fee_fields_present"],
                  "fee_fields_raw": fee_data["receipt_fee_fields_raw"],
                  "gas_l2_execution_wei": fee_data["gas_l2_execution_wei"],
                  "gas_l1_fee_wei": fee_data["gas_l1_fee_wei"],
                  "gas_operator_fee_wei": fee_data["gas_operator_fee_wei"],
                  "gas_total_known_wei": fee_data["gas_total_known_wei"],
                  "gas_fee_status": fee_data["gas_fee_status"],
                  "same_tx_pair_swap_events": pair_events, "rpc_calls": client.calls,
                  "calls_total": client.calls_total}
        (out_dir / "base_pair_swap_fee_breakdown.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        sample_path.write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n")
        return result
    finally:
        del client


if __name__ == "__main__":
    try:
        print(json.dumps(check(Path(sys.argv[1])), ensure_ascii=False))
    except CensusError as exc:
        print("fee_check_error=" + str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("fee_check_error_type=" + type(exc).__name__)
        raise SystemExit(2)
