#!/usr/bin/env python3
"""Build source-bound L-H1 event/scenario rows without imputing missing state."""
import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path


CAPITALS_USD = (1000, 5000, 20000)
BANDS = (0.01, 0.02, 0.05)
ASSET_DIRECTIONS = ("USDG", "wsNET")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _index(value):
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    return 1 << 62


def build(summary_path: Path, gate_path: Path, output_dir: Path):
    source_hash = sha256(summary_path)
    data = json.loads(summary_path.read_text())
    gate = json.loads(gate_path.read_text())
    source_manifest = {summary_path.name: source_hash}
    for name in ("q1_events_rev.json", "q3_receipts.json", "partial-trace-raw-20261011.jsonl",
                 "pool-state-3-raw-20261011.jsonl"):
        candidate = summary_path.parent / name
        if candidate.is_file():
            source_manifest[name] = sha256(candidate)
    data_gap_reason = (f"gate={gate.get('state', 'UNKNOWN')}/{gate.get('reason', 'UNKNOWN')}, "
                       f"reference={gate.get('reference_read_status', 'UNKNOWN')}; causal pool state and USD marks not collected")
    txs = data.get("transactions", [])
    source_rows = []
    scenario_rows = []
    unique_pools = set()
    swap_count = 0
    valid_count = 0
    gas_values = []

    for tx in txs:
        verified = bool(tx.get("verified_trace") and tx.get("receipt_flows_verified")
                        and tx.get("receipt_status_success") and tx.get("full_tx_identity_match"))
        valid_count += int(verified)
        events = []
        for event_type, key in (("v2", "v2_swap_events_fresh_receipt"),
                                ("v4", "v4_swap_events_fresh_receipt")):
            for event in tx.get(key, []) or []:
                item = {"protocol": event_type, **event}
                item["logIndex"] = _index(item.get("logIndex"))
                events.append(item)
                if isinstance(event.get("pool"), str):
                    unique_pools.add(event["pool"].lower())
        events.sort(key=lambda item: item["logIndex"])
        swap_count += len(events)
        gas = tx.get("receipt_gas_cost_native_wei")
        if isinstance(gas, int):
            gas_values.append(gas)
        event_record = {
            "tx_hash": tx.get("tx", ""),
            "block": tx.get("source_block"),
            "tx_index": tx.get("source_txIndex"),
            "trace_verified": verified,
            "actual_swap_event_count": len(events),
            "observed_pool_event_path_raw": json.dumps(events, sort_keys=True, separators=(",", ":")),
            "erc20_net_flows_raw_by_token": json.dumps(tx.get("erc20_net_flows_raw_by_token", {}),
                                                       sort_keys=True, separators=(",", ":")),
            "usdg_net_flows_raw": json.dumps(tx.get("usdg_net_flows", {}), sort_keys=True, separators=(",", ":")),
            "gas_cost_native_wei": gas if isinstance(gas, int) else "UNKNOWN",
            "l1_fee_wei": tx.get("receipt_l1Fee_wei") if tx.get("receipt_l1Fee_field_present") else "UNKNOWN",
            "sell_leg_asset": "UNKNOWN",
            "sell_leg_pool": "UNKNOWN",
            "sell_leg_amount_raw": "UNKNOWN",
            "pool_binding_status": "UNKNOWN",
            "sell_leg_reason": "token0/token1, decimals, protocol pool and wsNET asset binding absent",
        }
        source_rows.append(event_record)

        for band in BANDS:
            for capital in CAPITALS_USD:
                for asset in ASSET_DIRECTIONS:
                    scenario_rows.append({
                        "tx_hash": tx.get("tx", ""),
                        "source_block": tx.get("source_block"),
                        "band_fraction": band,
                        "capital_usd": capital,
                        "single_sided_asset": asset,
                        "twap_jump_tminus60_state": "UNKNOWN",
                        "liquidation_preblock_tick_state": "UNKNOWN",
                        "post_liquidation_10min_price": "UNKNOWN",
                        "actual_sell_amount": "UNKNOWN",
                        "modeled_fill": "UNKNOWN",
                        "fee_income": "UNKNOWN",
                        "gas_cost": "UNKNOWN",
                        "adverse_inventory_cost": "UNKNOWN",
                        "net_return": "UNKNOWN",
                        "roi": "UNKNOWN",
                        "sample_status": "UNKNOWN",
                        "reason": data_gap_reason,
                    })

    output_dir.mkdir(parents=True, exist_ok=True)
    event_path = output_dir / "lh1-events.csv"
    scenario_path = output_dir / "lh1-scenarios.csv"
    with event_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(source_rows[0]) if source_rows else ["tx_hash"])
        writer.writeheader(); writer.writerows(source_rows)
    with scenario_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(scenario_rows[0]) if scenario_rows else ["tx_hash"])
        writer.writeheader(); writer.writerows(scenario_rows)

    valid_bins = [r for r in scenario_rows if r["sample_status"] == "MODELED"]
    summary = {
        "source_summary_sha256": source_hash,
        "source_transaction_rows": len(txs),
        "verified_trace_and_flow_rows": valid_count,
        "observed_swap_event_count": swap_count,
        "observed_pool_address_count": len(unique_pools),
        "event_rows": len(source_rows),
        "scenario_rows": len(scenario_rows),
        "modeled_scenario_rows": len(valid_bins),
        "degenerate_scenario_rows": sum(r["sample_status"] == "DEGENERATE" for r in scenario_rows),
        "excluded_from_aggregate_verdict": len(scenario_rows) - len(valid_bins),
        "native_gas_wei_rows": len(gas_values),
        "native_gas_wei_median": str(statistics.median(gas_values)) if gas_values else None,
        "native_gas_wei_sum": str(sum(gas_values)) if gas_values else None,
        "usd_net_median": None,
        "usd_net_sum": None,
        "win_rate": None,
        "last_30d_frequency": None,
        "daily_net": None,
        "gate": gate,
        "overall_state": "INCOMPLETE" if gate.get("state") != "PASS" or len(valid_bins) == 0 else "REVIEW_REQUIRED",
    }
    summary_path = output_dir / "lh1-summary.json"
    summary_path.write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    manifest_path = output_dir / "lh1-source-sha256.json"
    manifest_path.write_text(json.dumps(source_manifest, sort_keys=True, indent=2) + "\n")
    manifest_hash = sha256(manifest_path)
    gate_state = gate.get("state", "UNKNOWN")
    gate_reason = gate.get("reason", "UNKNOWN")
    gate_detail = gate.get("reference_read_status", "UNKNOWN")
    cause = (f"独立参考头状态={gate_detail}; 未采集历史池状态"
             if gate_state != "PASS" else "RPC闸门已通过；历史池状态未提供")
    report_tag = "[BLOCKED]" if gate_state != "PASS" else "[PARTIAL]"
    sample_hashes = ",".join(row["tx_hash"] for row in source_rows[:3]) or "NONE"
    report_path = output_dir / "REPORT-LH1-FOLLOWUP.md"
    report_path.write_text("\n".join([
        f"{report_tag} L-H1 follow-up：由输入数据生成的状态记录",
        f"- gate_state={gate_state}; gate_reason={gate_reason}; lag_blocks={gate.get('lag_blocks')}; checked_utc_ns={gate.get('checked_utc_ns')}",
        f"- 输入摘要 SHA256={source_hash}; source rows={len(txs)}; verified trace+flow rows={valid_count}; 28笔范围之外未纳入。",
        f"- 源文件 SHA 清单={manifest_path.name}:{manifest_hash}; 前3笔抽样 tx={sample_hashes}。",
        f"- 原始 Swap 事件={swap_count}; 观测 pool 地址={len(unique_pools)}; 每笔按 logIndex 保留 V2/V4 原始事件顺序。",
        f"- sell-leg资产/池/数量绑定 UNKNOWN={sum(r['sell_leg_asset']=='UNKNOWN' for r in source_rows)}/{len(source_rows)}；token mapping/decimals 缺失。",
        f"- 情景行={len(scenario_rows)}（3档带宽×3档资本×2资产方向×{len(txs)}笔）；已建模={len(valid_bins)}；DEGENERATE={summary['degenerate_scenario_rows']}；未进入汇总判定={summary['excluded_from_aggregate_verdict']}。",
        f"- 数据缺口：{cause}。",
        "- 情景单位：capital为USD请求值；未假设USDG=USD。缺历史美元换算、T−60/清算前tick与liquidityNet、10分钟池价时，折算结果保留UNKNOWN。",
        "- net定义：fee收入 + 经验证的剩余库存10分钟估值 − 库存成本 − 协议费 − gas；本表各分项保持UNKNOWN，不把UNKNOWN当0。",
        "- 近30日频率、median/sum/winrate/daily net 均UNKNOWN；完整30日清算分母与可计价净收益分子均缺失。",
        "- 负向或 UNKNOWN 结果可接受；不将28笔当频率样本，也不以触价事件把成交量全部分给本LP。",
        "- 可复算命令：python3 lh1_followup.py --summary summary-repaired-high-v4-20261011.json --gate gate-result.json --out <versioned-output-dir>",
        "- 单区间V3数学是恒定liquidity单段公式；未跨越tick路径；hook池与V2池不适用该模型。",
    ]) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--gate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.summary, args.gate, args.out)
    print(json.dumps({k: result[k] for k in ("source_transaction_rows", "verified_trace_and_flow_rows",
                                             "observed_swap_event_count", "scenario_rows", "modeled_scenario_rows",
                                             "excluded_from_aggregate_verdict", "overall_state")}, sort_keys=True))


if __name__ == "__main__":
    main()
