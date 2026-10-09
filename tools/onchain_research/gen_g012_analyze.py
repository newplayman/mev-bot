#!/usr/bin/env python3
"""Offline G012 transaction accounting with token-isolated audit.

Strictly offline processing: reads DATA_READY.json, verified inputs, and
canonical provenance metadata. Never performs any network requests. Missing
historical prices, collateral liquidation sales, DEX slippage, flash loan fees,
and position IDs are marked UNKNOWN (null) and never defaulted to zero or
approximated from Transfer flows.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def D(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _price_leg(leg: dict[str, Any]) -> Decimal | None:
    """Calculates USD amount only if raw amount, decimals, and historical USD exist."""
    amount = D(leg.get("amount_raw"))
    decimals = leg.get("decimals")
    price = D(leg.get("historical_usd"))
    if amount is None or not isinstance(decimals, int) or not 0 <= decimals <= 255 or price is None:
        return None
    return amount.scaleb(-decimals) * price


LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"


def _receipt_events(receipts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract Liquidate identities from actual receipt logs."""
    events = []
    for item in receipts:
        tx_hash = str(item.get("tx_hash") or "").lower()
        receipt = item.get("receipt") or {}
        for log in receipt.get("logs", []):
            topics = log.get("topics") or []
            if len(topics) < 4 or str(topics[0]).lower() != LIQUIDATE_TOPIC:
                continue
            def number(value):
                return int(value, 16) if isinstance(value, str) else int(value or 0)
            events.append({
                "tx_hash": str(log.get("transactionHash") or tx_hash).lower(),
                "log_index": number(log.get("logIndex")),
                "market_id": str(topics[1]).lower(),
                "caller": "0x" + str(topics[2])[-40:].lower(),
                "borrower": "0x" + str(topics[3])[-40:].lower(),
                "block_number": number(log.get("blockNumber")),
                "transaction_index": number(log.get("transactionIndex")),
            })
    return events


def _parse_collector_log(log_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"collector_pid": "UNKNOWN", "collector_status": "UNKNOWN", "baseline_events": "UNKNOWN"}
    if not log_path.is_file():
        return info
    text = log_path.read_text(encoding="utf-8", errors="replace")
    pid_m = re.search(r"PID\s+(\d+)", text)
    if pid_m:
        info["collector_pid"] = int(pid_m.group(1))
    base_m = re.search(r"Loaded\s+(\d+)\s+eligible", text)
    if base_m:
        info["baseline_events"] = int(base_m.group(1))
    try:
        json_blocks = re.findall(r"\{[\s\S]*?\}", text)
        if json_blocks:
            last_json = json.loads(json_blocks[-1])
            info["collector_status"] = last_json.get("status", "completed")
            info["receipts_fetched"] = last_json.get("receipts_fetched")
    except Exception:
        pass
    return info


def analyze_rows(rows: list[dict[str, Any]], manifest: dict[str, Any], provenance: dict[str, Any] | None = None,
                 receipts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    txs: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []

    for index, tx in enumerate(rows):
        txid = str(tx.get("tx_hash") or tx.get("transaction_hash") or "")
        if not txid:
            errors.append({"row": str(index), "error": "missing_tx_hash"})
            continue
        if txid in txs:
            errors.append({"row": str(index), "error": "duplicate_tx_hash_deduplicated", "tx_hash": txid})
            continue
        txs[txid] = tx

    # Actual liquidation event identities and the receipt-backed actor fields.
    verified_events = _receipt_events(receipts or [])
    event_keys = {(e["tx_hash"], e["log_index"], e["market_id"]) for e in verified_events}
    events_by_tx: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in verified_events:
        events_by_tx[event["tx_hash"]].append(event)

    # Timing and position analysis. Collector round-time estimates are not anchors.
    timing_missing = 0
    positions: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"txs": set(), "actors": set()})

    estimated_positions_rejected = 0
    for txid, tx in txs.items():
        pos = tx.get("position_id")
        if isinstance(pos, str) and pos and pos != "UNKNOWN":
            positions[pos]["txs"].add(txid)
            positions[pos]["actors"].add(str(tx.get("liquidator") or "UNKNOWN").lower())

        if tx.get("transmit_block_number") is not None or tx.get("transmit_transaction_index") is not None:
            estimated_positions_rejected += 1
        timing_missing += 1

    split_positions = [v for v in positions.values() if len(v["txs"]) > 1]

    # Token-isolated accounting aggregates
    token_debt_repaid: dict[str, Decimal] = defaultdict(Decimal)
    token_debt_repaid_raw: dict[str, int] = defaultdict(int)
    total_l2_gas_wei = 0
    total_l1_gas_wei = 0
    gas_known_tx_count = 0
    gas_missing_tx_count = 0
    gas_l2_known_tx_count = 0
    gas_l1_known_tx_count = 0

    by_actor: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "net_usd": Decimal(0),
        "gross_debt_repaid_usd": Decimal(0),
        "gross_debt_repaid_by_token": defaultdict(Decimal),
        "l2_execution_wei": 0,
        "l1_data_wei": 0,
        "l2_known_transactions": 0,
        "l1_known_transactions": 0,
        "net_complete": True,
        "gross_complete": True,
        "transactions": 0,
        "missing": [],
        "daily_net": defaultdict(Decimal),
        "daily_complete": defaultdict(lambda: True),
        "daily_gross": defaultdict(Decimal),
        "gross_rows": 0,
        "active_days": set(),
    })

    seen_flowids: set[str] = set()
    net_known_txs = 0

    for txid, tx in txs.items():
        actor = str(tx.get("liquidator") or "UNKNOWN").lower()
        agg = by_actor[actor]
        agg["transactions"] += 1

        missing: list[str] = []
        if tx.get("receipt_status") != "success":
            missing.append("receipt_status_not_success")
        if tx.get("realized_evidence") is not True:
            missing.append("realized_receipt_evidence_incomplete")

        timestamp = tx.get("timestamp_utc")
        day = timestamp[:10] if isinstance(timestamp, str) and len(timestamp) >= 10 else None
        if day is None:
            missing.append("timestamp_missing")
        else:
            agg["active_days"].add(day)

        flows = tx.get("cash_flows")
        if not isinstance(flows, list):
            flows = []
            missing.append("cash_flows_missing")

        tx_net = Decimal(0)
        debt_flow_seen = False
        tx_debt_repaid_usd = Decimal(0)
        tx_missing = list(missing)

        # Track gas fees strictly in ETH wei
        fees = tx.get("fees")
        l2_wei = 0
        l1_wei = 0
        has_l2 = has_l1 = False
        if isinstance(fees, dict):
            l2_leg = fees.get("l2_execution")
            if isinstance(l2_leg, dict) and l2_leg.get("amount_raw") is not None:
                try:
                    l2_wei = int(str(l2_leg["amount_raw"]))
                    has_l2 = True
                except ValueError:
                    pass
            l1_leg = fees.get("l1_data")
            if isinstance(l1_leg, dict) and l1_leg.get("amount_raw") is not None:
                try:
                    l1_wei = int(str(l1_leg["amount_raw"]))
                    has_l1 = True
                except ValueError:
                    pass

        agg["l2_execution_wei"] += l2_wei
        agg["l1_data_wei"] += l1_wei
        agg["l2_known_transactions"] += int(has_l2)
        agg["l1_known_transactions"] += int(has_l1)
        total_l2_gas_wei += l2_wei
        total_l1_gas_wei += l1_wei
        if has_l2 and has_l1:
            gas_known_tx_count += 1
        else:
            gas_missing_tx_count += 1
        gas_l2_known_tx_count += int(has_l2)
        gas_l1_known_tx_count += int(has_l1)

        # Gas USD leg check
        l2_usd = _price_leg(fees.get("l2_execution")) if isinstance(fees, dict) and isinstance(fees.get("l2_execution"), dict) else None
        l1_usd = _price_leg(fees.get("l1_data")) if isinstance(fees, dict) and isinstance(fees.get("l1_data"), dict) else None
        if l2_usd is None or l1_usd is None:
            tx_missing.append("gas_fees_historical_usd_missing")
        else:
            tx_net -= (abs(l2_usd) + abs(l1_usd))

        # Flash loan fee check
        flash = tx.get("flash_loan_fee")
        flash_usd = _price_leg(flash) if isinstance(flash, dict) else None
        if flash_usd is None:
            tx_missing.append("flash_loan_fee_missing_or_unpriced")
        else:
            tx_net -= abs(flash_usd)

        # Cash flows verification (strict token isolation)
        for flow in flows:
            if not isinstance(flow, dict):
                tx_missing.append("malformed_cash_flow")
                continue
            if flow.get("evidence_type") != "realized_external_cashflow":
                continue

            fid = str(flow.get("flow_id") or "")
            if not fid:
                tx_missing.append("cash_flow_id_missing")
                continue
            if fid in seen_flowids:
                errors.append({"tx_hash": txid, "error": "duplicate_flow_id_deduplicated", "flow_id": fid})
                tx_missing.append(f"duplicate_flow_id_deduplicated:{fid}")
                continue
            seen_flowids.add(fid)

            kind = flow.get("kind")
            raw_amt = flow.get("amount_raw")
            decimals = flow.get("decimals")
            usd = _price_leg(flow)

            if kind == "debt_repaid":
                debt_flow_seen = True
                symbol = str(tx.get("market_symbol") or "UNKNOWN").split("/")[-1]
                if raw_amt is not None and isinstance(decimals, int):
                    amt_dec = Decimal(str(raw_amt)).scaleb(-decimals)
                    token_debt_repaid[symbol] += abs(amt_dec)
                    token_debt_repaid_raw[symbol] += abs(int(str(raw_amt)))
                    agg["gross_debt_repaid_by_token"][symbol] += abs(amt_dec)
                    if usd is not None:
                        tx_debt_repaid_usd += abs(usd)
                    elif symbol == "USDC":
                        tx_debt_repaid_usd += abs(amt_dec)
                if usd is None:
                    tx_missing.append(f"historical_price_or_precision_missing:{fid}")
                else:
                    # Repaying debt is an external cash outflow
                    tx_net -= abs(usd)
            elif kind in ("collateral_sale_proceeds", "sale_proceeds"):
                if usd is None:
                    tx_missing.append(f"historical_price_or_precision_missing:{fid}")
                else:
                    # Selling collateral is an external cash inflow
                    tx_net += abs(usd)
            else:
                if usd is None:
                    tx_missing.append(f"historical_price_or_precision_missing:{fid}")
                else:
                    tx_net += usd

        if not debt_flow_seen:
            tx_missing.append("debt_repaid_cashflow_missing")
        if tx.get("debt_repaid_complete") is not True:
            tx_missing.append("debt_repaid_reconciliation_not_complete")
        if tx.get("collateral_disposition_complete") is not True:
            tx_missing.append("collateral_sale_or_unsold_inventory_not_reconciled")
        if not tx.get("position_id") or tx.get("position_id") == "UNKNOWN":
            tx_missing.append("position_id_missing_split_attribution_unknown")

        # Net completion decision
        if tx_missing:
            agg["net_complete"] = False
            agg["missing"].extend(tx_missing)
            if day:
                agg["daily_complete"][day] = False
        else:
            agg["net_usd"] += tx_net
            net_known_txs += 1
            if day:
                agg["daily_net"][day] += tx_net

        # Gross liquidation volume (nominal USDC debt repaid)
        if tx_debt_repaid_usd > 0 and tx.get("receipt_status") == "success":
            agg["gross_debt_repaid_usd"] += tx_debt_repaid_usd
            agg["gross_rows"] += 1
            if day:
                agg["daily_gross"][day] += tx_debt_repaid_usd
        else:
            agg["gross_complete"] = False

    # Window parsing
    window_days = None
    window = manifest.get("fixed_window_utc")
    if isinstance(window, list) and len(window) == 2:
        try:
            start = dt.datetime.fromisoformat(window[0].replace("Z", "+00:00"))
            end = dt.datetime.fromisoformat(window[1].replace("Z", "+00:00"))
            secs = (end - start).total_seconds()
            if secs > 0 and secs % 86400 == 0:
                window_days = int(secs / 86400)
        except (TypeError, ValueError):
            pass

    actors = []
    for actor, a in sorted(by_actor.items()):
        active_days = len(a["active_days"])
        calendar_mean = (a["net_usd"] / window_days) if a["net_complete"] and window_days else None
        active_mean = (a["net_usd"] / active_days) if a["net_complete"] and active_days else None
        calendar_gross_mean = (a["gross_debt_repaid_usd"] / window_days) if a["gross_complete"] and window_days else None
        active_gross_mean = (a["gross_debt_repaid_usd"] / active_days) if a["gross_complete"] and active_days else None

        actors.append({
            "liquidator": actor,
            "net_realized_usd": str(a["net_usd"]) if a["net_complete"] else None,
            "net_complete": a["net_complete"],
            "gross_debt_repaid_usd": str(a["gross_debt_repaid_usd"]) if a["gross_rows"] > 0 else None,
            "gross_debt_repaid_by_token": {k: str(v) for k, v in a["gross_debt_repaid_by_token"].items()},
            "gross_complete": a["gross_complete"],
            "gas_l2_execution_eth": str(Decimal(a["l2_execution_wei"]).scaleb(-18)) if a["l2_known_transactions"] == a["transactions"] else None,
            "gas_l1_data_eth": str(Decimal(a["l1_data_wei"]).scaleb(-18)) if a["l1_known_transactions"] == a["transactions"] else None,
            "gas_l2_known_transactions": a["l2_known_transactions"],
            "gas_l1_known_transactions": a["l1_known_transactions"],
            "transactions": a["transactions"],
            "active_days": active_days,
            "net_30d_calendar_day_mean_usd": str(calendar_mean) if calendar_mean is not None and window_days == 30 else None,
            "net_active_day_mean_usd": str(active_mean) if active_mean is not None else None,
            "gross_30d_calendar_day_mean_usd": str(calendar_gross_mean) if calendar_gross_mean is not None and window_days == 30 else None,
            "gross_active_day_mean_usd": str(active_gross_mean) if active_gross_mean is not None else None,
            "priced_gross_transactions": a["gross_rows"],
            "missing_evidence": sorted(set(a["missing"])),
            "daily_net_usd": {d: (str(v) if a["daily_complete"][d] else None) for d, v in sorted(a["daily_net"].items())},
            "daily_gross_usd": {d: str(v) for d, v in sorted(a["daily_gross"].items())},
        })

    # Separate concentration denominators
    gross_known = [a for a in actors if a["gross_debt_repaid_usd"] is not None]
    gross_known.sort(key=lambda x: Decimal(x["gross_debt_repaid_usd"]), reverse=True)
    gross_total = sum((Decimal(a["gross_debt_repaid_usd"]) for a in gross_known), Decimal(0))

    net_known = [a for a in actors if a["net_complete"] and a["net_realized_usd"] is not None]
    net_known.sort(key=lambda x: Decimal(x["net_realized_usd"]), reverse=True)
    net_total = sum((Decimal(a["net_realized_usd"]) for a in net_known), Decimal(0))

    def concentration(pool: list[dict[str, Any]], field: str, total: Decimal) -> dict[str, Any]:
        if not pool or total <= 0:
            return {"top1": None, "top3": None, "denominator_usd": str(total), "status": "unknown_nonpositive_or_empty_denominator"}
        return {
            "top1": str(Decimal(pool[0][field]) / total),
            "top3": str(sum((Decimal(x[field]) for x in pool[:3]), Decimal(0)) / total),
            "denominator_usd": str(total),
            "status": "known_subset_only",
        }

    complete_coverage = manifest.get("coverage_complete") is True and not manifest.get("coverage_gaps")

    token_accounting = {
        "debt_repaid_by_token": {k: {"amount_formatted": str(v), "amount_raw": str(token_debt_repaid_raw[k])} for k, v in token_debt_repaid.items()},
        "fees_by_token": {
            "ETH": {
                "l2_execution_wei": str(total_l2_gas_wei) if gas_l2_known_tx_count == len(txs) else None,
                "l2_execution_eth": str(Decimal(total_l2_gas_wei).scaleb(-18)) if gas_l2_known_tx_count == len(txs) else None,
                "l1_data_wei": str(total_l1_gas_wei) if gas_l1_known_tx_count == len(txs) else None,
                "l1_data_eth": str(Decimal(total_l1_gas_wei).scaleb(-18)) if gas_l1_known_tx_count == len(txs) else None,
                "total_gas_eth": str(Decimal(total_l2_gas_wei + total_l1_gas_wei).scaleb(-18)) if gas_known_tx_count == len(txs) else None,
                "known_gas_subset_transactions": gas_known_tx_count,
                "gas_missing_transactions": gas_missing_tx_count,
                "l2_gas_known_transactions": gas_l2_known_tx_count,
                "l1_gas_known_transactions": gas_l1_known_tx_count,
                "total_gas_eth_status": "known_subset_only" if gas_missing_tx_count else "complete",
                "historical_usd": None,
            }
        },
    }

    return {
        "schema": "g012-net-analysis-v3-receipt-audited",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "fixed_window_utc": manifest.get("fixed_window_utc"),
        "canonical_provenance": provenance or {},
        "coverage": {
            "coverage_complete": complete_coverage,
            "covered_range": manifest.get("covered_range"),
            "gaps": manifest.get("coverage_gaps", []),
            "complete_utc_days": manifest.get("complete_utc_days", []),
        },
        "transaction_counts": {
            "unique_tx_rows": len(txs),
            "total_liquidation_events": len(verified_events),
            "unique_event_keys_count": len(event_keys),
            "debt_repaid_metric_label": "nominal debt principal from transaction rows; not event-level gross profit or net profit",
            "census_reconciliation": {
                "baseline_events": (provenance or {}).get("baseline_events", "UNKNOWN"),
                "receipt_liquidation_logs": len(verified_events),
                "baseline_delta": len(verified_events) - (provenance or {}).get("baseline_events") if isinstance((provenance or {}).get("baseline_events"), int) else None,
                "multiple_liquidation_event_transactions": sum(len(v) > 1 for v in events_by_tx.values()),
                "duplicate_event_keys": len(event_keys) != len(verified_events),
            },
            "net_complete_transactions": net_known_txs,
            "parse_errors": errors,
        },
        "token_isolated_accounting": token_accounting,
        "timing_and_position": {
            "latency_provenance": "UNKNOWN: no verified Chainlink transmit log/receipt anchor; round.updatedAt is time-only",
            "verified_sample_count": 0,
            "estimated_samples_rejected_count": estimated_positions_rejected,
            "latency_sample_count": None,
            "latency_fields_missing_count": timing_missing,
            "transmit_to_liquidation_block_offset_counts": None,
            "same_block_liquidation_after_transmit_count": None,
            "same_block_order_sample_count": None,
            "position_id_sample_count": len(positions),
            "position_id_missing_count": sum(1 for tx in txs.values() if not tx.get("position_id") or tx.get("position_id") == "UNKNOWN"),
            "positions_split_across_multiple_transactions": len(split_positions) if positions else None,
            "split_positions_with_multiple_liquidators": sum(1 for p in split_positions if len(p["actors"]) > 1) if positions else None,
        },
        "liquidators": actors,
        "receipt_liquidation_events": verified_events,
        "actor_evidence": "Liquidate receipt topics: caller=topic2, borrower=topic3; receipt.from is transaction sender and is not used as caller.",
        "concentration": {
            "realized_net_known_set": {
                **concentration(net_known, "net_realized_usd", net_total),
                "actors_count": len(net_known),
                "denominator_complete": complete_coverage and len(net_known) == len(actors),
            },
            "gross_debt_repaid_known_set": {
                **concentration(gross_known, "gross_debt_repaid_usd", gross_total),
                "actors_count": len(gross_known),
                "denominator_complete": complete_coverage and len(gross_known) == len(actors),
            },
            "debt_repaid_known_set": {
                **concentration(gross_known, "gross_debt_repaid_usd", gross_total),
                "metric_label": "nominal debt principal repaid; not profit",
                "actors_count": len(gross_known),
                "denominator_complete": complete_coverage and len(gross_known) == len(actors),
            },
        },
        "daily_threshold": {
            "threshold_usd_per_day": "10",
            "liquidators_30d_calendar_mean_at_least_threshold": sum(1 for a in actors if a["net_30d_calendar_day_mean_usd"] is not None and Decimal(a["net_30d_calendar_day_mean_usd"]) >= 10) if complete_coverage and len(net_known) == len(actors) and window_days == 30 else None,
            "liquidators_active_day_mean_at_least_threshold": sum(1 for a in actors if a["net_active_day_mean_usd"] is not None and Decimal(a["net_active_day_mean_usd"]) >= 10) if complete_coverage and len(net_known) == len(actors) else None,
            "30_day_mean_usd_per_liquidator": {a["liquidator"]: a["net_30d_calendar_day_mean_usd"] for a in actors},
            "active_day_mean_usd_per_liquidator": {a["liquidator"]: a["net_active_day_mean_usd"] for a in actors},
            "complete_coverage_required": True,
        },
        "unresolved": [
            "Historical same/next-block DEX quotes are estimates, never realized proceeds.",
            "Historical collateral disposition/sale prices missing; realized net cashflow UNKNOWN.",
            "HF-missed opportunity count requires complete historical archive state reconstruction.",
            "Execution latency and competitive reachability are UNKNOWN; measured latency and verified oracle-transmit anchors are absent.",
            "Debt repaid is nominal liquidation volume/concentration, not gross profit or net profit.",
            "Receipt gas is counted once per transaction; attribution across multiple liquidation logs is UNKNOWN.",
        ],
    }


def read_input(collection: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    ready_path = collection / "DATA_READY.json"
    if not ready_path.is_file():
        raise FileNotFoundError(f"Missing DATA_READY.json at {ready_path}")
    manifest = json.loads(ready_path.read_text(encoding="utf-8"))
    files = manifest.get("analysis_inputs", [])
    rows: list[dict[str, Any]] = []
    receipts: list[dict[str, Any]] = []
    receipt_path = collection / "raw_receipts.jsonl"
    if receipt_path.is_file():
        with receipt_path.open(encoding="utf-8") as f:
            receipts = [json.loads(line) for line in f if line.strip()]
    verified: list[dict[str, str]] = []

    for item in files:
        rel_path = item["path"]
        path = (collection / rel_path).resolve()
        if collection.resolve() not in path.parents:
            raise ValueError(f"analysis input outside collection root: {rel_path}")
        actual = sha256_file(path)
        expected = item.get("sha256")
        verified.append({
            "path": rel_path,
            "sha256": actual,
            "expected_sha256": str(expected or "UNKNOWN"),
            "verified": str(expected == actual).lower(),
        })
        if expected and expected != actual:
            raise ValueError(f"SHA256 mismatch for {rel_path}: expected {expected}, got {actual}")

        if path.suffix == ".jsonl":
            with path.open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rows.append(json.loads(line))
        elif path.suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                rows.extend(data)
            elif isinstance(data, dict) and isinstance(data.get("transactions"), list):
                rows.extend(data["transactions"])
            else:
                raise ValueError(f"unsupported transaction container: {rel_path}")
        else:
            raise ValueError(f"unsupported analysis input extension: {rel_path}")

    log_info = _parse_collector_log(collection / "collector.log")
    provenance = {
        "source_manifest_path": str(ready_path),
        "source_manifest_sha256": sha256_file(ready_path),
        "collector_pid": log_info.get("collector_pid", "UNKNOWN"),
        "collector_status": log_info.get("collector_status", "UNKNOWN"),
        "baseline_events": log_info.get("baseline_events", "UNKNOWN"),
        "analysis_inputs": verified,
        "receipt_file": str(receipt_path) if receipt_path.is_file() else "UNKNOWN",
        "receipt_sha256": sha256_file(receipt_path) if receipt_path.is_file() else "UNKNOWN",
    }

    return manifest, rows, provenance, receipts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("collection", type=Path, help="collector output directory containing DATA_READY.json")
    ap.add_argument("--out", type=Path, required=True, help="external result directory")
    args = ap.parse_args()

    manifest, rows, provenance, receipts = read_input(args.collection)
    result = analyze_rows(rows, manifest, provenance, receipts)

    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / "g012_net_analysis.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_sha = sha256_file(out)

    summary = {
        "output": str(out),
        "sha256": out_sha,
        "transactions": len(rows),
        "coverage_complete": result["coverage"]["coverage_complete"],
        "token_isolated_debt_repaid": result["token_isolated_accounting"]["debt_repaid_by_token"],
        "gas_fees": result["token_isolated_accounting"]["fees_by_token"],
        "net_known_txs": result["transaction_counts"]["net_complete_transactions"],
        "gross_top1": result["concentration"]["gross_debt_repaid_known_set"]["top1"],
        "gross_top3": result["concentration"]["gross_debt_repaid_known_set"]["top3"],
        "network_requests": 0,
        "receipt_count": len(receipts),
        "liquidation_event_count": result["transaction_counts"]["total_liquidation_events"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
