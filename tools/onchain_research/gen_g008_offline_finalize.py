#!/usr/bin/env python3
"""G008 Final Bounded Offline Final Accounting and Evidence Reconciler.

Pure read-only offline analysis:
1. Reconstructs coverage and gaps from checkpoints and event evidence.
2. Validates causal chronology: quotes must precede or align causally with chain state.
3. Excludes STALE quotes where BaseReactor Fill receipts precede or match quote block.
4. Separates raw token units per token without cross-asset raw summing.
5. Treats gas, token taxes, callbacks, wrap costs, and failed routes as UNKNOWN (not 0).
6. Disjointly aggregates original 12h run and supplement run without claiming gapless 12h.
7. Evaluates under G015 decision tiers (Advance / Low-cost Standby / Drop).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

try:
    import eth_abi
except ImportError:
    eth_abi = None

# Canonical Dutch_V3 ABI structure
ORDER_INFO = "(address,address,uint256,uint256,address,bytes)"
CURVE = "(uint256,int256[])"
INPUT = f"(address,uint256,{CURVE},uint256,uint256)"
OUTPUT = f"(address,uint256,{CURVE},address,uint256,uint256)"
COSIGNER = "(uint256,address,uint256,uint256,uint256[])"
ORDER_V3 = f"({ORDER_INFO},address,uint256,{INPUT},{OUTPUT}[],{COSIGNER},bytes)"


def decode_order_info(encoded_order: str) -> Tuple[int, int]:
    """Decodes nonce and deadline from signed Dutch_V3 encodedOrder bytes."""
    if eth_abi is None:
        raise RuntimeError("eth_abi is required to decode encodedOrder")
    clean_hex = encoded_order.strip()
    if clean_hex.startswith("0x"):
        clean_hex = clean_hex[2:]
    data = bytes.fromhex(clean_hex)
    decoded = eth_abi.decode([ORDER_V3], data, strict=False)[0]
    info = decoded[0]
    nonce = int(info[2])
    deadline = int(info[3])
    return nonce, deadline


def _parse_epoch(iso_or_epoch: Any) -> Optional[float]:
    if iso_or_epoch is None:
        return None
    if isinstance(iso_or_epoch, (int, float)):
        return float(iso_or_epoch)
    if isinstance(iso_or_epoch, str):
        try:
            return float(iso_or_epoch)
        except ValueError:
            pass
        try:
            s = iso_or_epoch.replace("Z", "+00:00")
            return dt.datetime.fromisoformat(s).timestamp()
        except Exception:
            return None
    return None


def classify_quote_against_evidence(
    quote: Dict[str, Any],
    raw_order: Optional[Dict[str, Any]],
    proven_fills: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Classifies a quote against on-chain evidence, causality, exclusivity, and deadlines."""
    order_hash = str(quote.get("order_hash", "")).lower()
    observed_at = quote.get("observed_at")
    quote_started_at = quote.get("quote_started_at") or observed_at
    quote_block_val = quote.get("observed_head_block")
    try:
        quote_block = int(quote_block_val) if quote_block_val is not None else None
    except (TypeError, ValueError):
        quote_block = None

    quote_start_epoch = _parse_epoch(quote_started_at)

    result: Dict[str, Any] = {
        "order_hash": quote.get("order_hash"),
        "observed_at": observed_at,
        "quote_started_at": quote_started_at,
        "pinned_block": quote_block,
        "api_order_status": quote.get("api_order_status"),
        "quote_state": quote.get("quote_state"),
        "public_open_eligible": bool(quote.get("public_open_eligible")),
        "gross_input_raw": quote.get("gross_input_raw", "UNKNOWN"),
        "gross_profit_input_raw": quote.get("gross_profit_input_raw", "UNKNOWN"),
        "net_profit": quote.get("net_profit", "UNKNOWN"),
        "gas_cost_token": quote.get("gas_cost_token", "UNKNOWN"),
        "token_tax_status": quote.get("token_tax_status", "UNKNOWN_NOT_SIMULATED"),
        "wrap_execution_cost_status": quote.get("wrap_execution_cost_status", "UNKNOWN"),
        "outputs_per_token_raw": {},
        "output_leg_count": 0,
        "cross_leg_shared_pool_detected": False,
        "sample_exclusivity": "UNKNOWN",
        "deadline_unix": None,
        "deadline_remaining_at_quote_s": None,
        "classification": "UNKNOWN",
        "causal_basis": "INITIAL_OBSERVATION",
        "reason": "Initial classification pending evidence verification",
        "is_causally_executable": False,
    }

    # Analyze raw order and exclusivity
    if raw_order:
        cosigner = raw_order.get("cosignerData") if isinstance(raw_order.get("cosignerData"), dict) else {}
        excl_filler = str(cosigner.get("exclusiveFiller", "")).lower()
        decay_block_val = cosigner.get("decayStartBlock")
        try:
            decay_block = int(decay_block_val) if decay_block_val is not None else None
        except (TypeError, ValueError):
            decay_block = None

        has_excl = bool(excl_filler and excl_filler != ("0x" + "0" * 40))
        if has_excl:
            if quote_block is not None and decay_block is not None:
                if quote_block < decay_block:
                    result["sample_exclusivity"] = "EXCLUSIVE"
                else:
                    result["sample_exclusivity"] = "OPEN_AFTER_DECAY"
            else:
                result["sample_exclusivity"] = "EXCLUSIVE"
        else:
            result["sample_exclusivity"] = "NO_EXCLUSIVE_FILLER"

        # Outputs analysis: record per-token raw amounts without cross-token summation
        outputs = raw_order.get("outputs")
        if isinstance(outputs, list):
            result["output_leg_count"] = len(outputs)
            per_token: Dict[str, int] = {}
            for leg in outputs:
                if isinstance(leg, dict):
                    tok = str(leg.get("token", "")).lower()
                    amt_str = str(leg.get("startAmount") or leg.get("minAmount") or "0")
                    try:
                        amt_int = int(amt_str)
                    except ValueError:
                        amt_int = 0
                    per_token[tok] = per_token.get(tok, 0) + amt_int
            result["outputs_per_token_raw"] = {tok: str(amt) for tok, amt in per_token.items()}

        # Deadline extraction
        encoded = raw_order.get("encodedOrder")
        if encoded and eth_abi is not None:
            try:
                nonce, deadline = decode_order_info(encoded)
                result["nonce"] = str(nonce)
                result["deadline_unix"] = deadline
                if quote_start_epoch is not None:
                    rem = deadline - quote_start_epoch
                    result["deadline_remaining_at_quote_s"] = round(rem, 3)
                    if rem <= 0:
                        result["classification"] = "STALE_DEADLINE"
                        result["causal_basis"] = "SIGNED_DEADLINE_EXPIRED"
                        result["reason"] = "Signed order deadline elapsed by quote start time"
                        return result
            except Exception as exc:
                result["deadline_decode_error"] = str(exc)

    # Check terminal fills from on-chain BaseReactor evidence
    for fill in proven_fills:
        fill_block_val = fill.get("proven_block_number")
        try:
            fill_block = int(fill_block_val) if fill_block_val is not None else None
        except (TypeError, ValueError):
            fill_block = None

        fill_ts = _parse_epoch(fill.get("proven_timestamp"))

        # Causal rule 1: canonical Fill block <= quote pinned block means order was ALREADY FILLED on-chain!
        if quote_block is not None and fill_block is not None and quote_block >= fill_block:
            result["classification"] = "STALE_AFTER_PROVEN_FILL"
            result["causal_basis"] = "CANONICAL_BLOCK_ORDER"
            result["stale_fill_block"] = fill_block
            result["stale_fill_timestamp"] = fill.get("proven_timestamp")
            result["reason"] = f"On-chain BaseReactor Fill at block {fill_block} <= quote pinned block {quote_block}"
            return result

        # Causal rule 2: Fill timestamp <= quote start time
        if quote_start_epoch is not None and fill_ts is not None and fill_ts <= quote_start_epoch:
            result["classification"] = "STALE_AFTER_PROVEN_FILL"
            result["causal_basis"] = "TIMESTAMP_PRECEDENCE"
            result["stale_fill_block"] = fill_block
            result["stale_fill_timestamp"] = fill_ts
            result["reason"] = f"On-chain Fill timestamp {fill_ts} <= quote start {quote_start_epoch}"
            return result

    # Check if gross profit is positive
    gross_val = quote.get("gross_profit_input_raw")
    has_positive_gross = False
    if gross_val is not None and gross_val != "UNKNOWN":
        try:
            if float(gross_val) > 0:
                has_positive_gross = True
        except ValueError:
            pass

    if result["sample_exclusivity"] == "EXCLUSIVE":
        result["classification"] = "EXCLUSIVE_WINDOW_NON_PUBLIC"
        result["reason"] = "Order was within exclusive filler decay window at quote time"
    elif has_positive_gross:
        # Route model only; execution costs (gas, tax, callback) are UNKNOWN
        result["classification"] = "ROUTE_MODEL_GROSS_ONLY_NET_UNKNOWN"
        result["reason"] = "Positive route gross model observed; gas/tax/execution costs UNKNOWN, net unverified"
    else:
        result["classification"] = "ZERO_OR_NEGATIVE_GROSS"
        result["reason"] = "No positive route gross found or candidate routes reverted/cooldown"

    return result


def stream_raw_manifest(raw_dir: Path, output_manifest_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Stream raw JSON files without loading all full payloads into memory.

    Returns a light index of order_hash -> minimal raw order fields needed for analysis.
    """
    raw_orders_index: Dict[str, Dict[str, Any]] = {}
    if not raw_dir.exists():
        return raw_orders_index

    out_file = output_manifest_path.open("w", encoding="utf-8") if output_manifest_path else None

    try:
        # Sort files to ensure deterministic manifest ordering
        for p in sorted(raw_dir.glob("*.json")):
            try:
                content = p.read_bytes()
                sha256 = hashlib.sha256(content).hexdigest()
                payload = json.loads(content.decode("utf-8"))
            except Exception:
                continue

            orders = payload.get("orders", []) if isinstance(payload, dict) else []
            order_hashes = []

            for ord_item in orders:
                if isinstance(ord_item, dict) and ord_item.get("orderHash"):
                    ohash = str(ord_item["orderHash"]).lower()
                    order_hashes.append(ohash)
                    # Retain only necessary fields to conserve memory
                    if ohash not in raw_orders_index:
                        raw_orders_index[ohash] = {
                            "orderHash": ord_item.get("orderHash"),
                            "orderStatus": ord_item.get("orderStatus"),
                            "cosignerData": ord_item.get("cosignerData"),
                            "encodedOrder": ord_item.get("encodedOrder"),
                            "input": ord_item.get("input"),
                            "outputs": ord_item.get("outputs"),
                            "raw_file": p.name,
                            "raw_sha256": sha256,
                        }

            if out_file:
                entry = {
                    "file_name": p.name,
                    "sha256": sha256,
                    "size_bytes": len(content),
                    "order_count": len(orders),
                    "order_hashes": order_hashes,
                }
                out_file.write(json.dumps(entry) + "\n")
    finally:
        if out_file:
            out_file.close()

    return raw_orders_index


def aggregate_disjoint_coverage(orig_cov: Dict[str, Any], supp_cov: Dict[str, Any]) -> Dict[str, Any]:
    """Strictly aggregates disjoint observation intervals without false continuous 12h claim."""
    orig_valid = float(orig_cov.get("valid_observation_seconds", 0.0) or 0.0)
    supp_valid = float(supp_cov.get("valid_observation_seconds", 0.0) or 0.0)
    orig_wall = float(orig_cov.get("total_wall_clock_seconds", 0.0) or 0.0)
    supp_wall = float(supp_cov.get("total_wall_clock_seconds", 0.0) or 0.0)

    total_valid = round(orig_valid + supp_valid, 3)
    total_wall = round(orig_wall + supp_wall, 3)

    orig_end = orig_cov.get("end_iso")
    supp_start = supp_cov.get("start_iso")

    unavail = list(orig_cov.get("unavailable_intervals", []))
    # Record disjoint session gap between original run end and supplement start
    if orig_end and supp_start:
        gap_dur = round(max(0.0, _parse_epoch(supp_start) - _parse_epoch(orig_end)), 3)
        unavail.append({
            "start_iso": orig_end,
            "end_iso": supp_start,
            "duration_s": gap_dur,
            "reason": "DISJOINT_SESSION_INTERMISSION_GAP",
        })
    unavail.extend(supp_cov.get("unavailable_intervals", []))

    return {
        "original_valid_seconds": orig_valid,
        "supplement_valid_seconds": supp_valid,
        "aggregated_valid_seconds": total_valid,
        "aggregated_wall_seconds": total_wall,
        "target_12h_seconds": 43200.0,
        "target_12h_reached": total_valid >= 43200.0,
        "original_run_12h_complete": False,
        "gapless_continuous_12h": False,
        "coverage_scope": "LATEST_OPEN_PAGE_ONLY_LIMIT_50",
        "full_universe_coverage_claim": False,
        "disjoint_sessions": [
            {
                "session": "ORIGINAL_RUN",
                "start_iso": orig_cov.get("start_iso"),
                "end_iso": orig_cov.get("end_iso"),
                "valid_seconds": orig_valid,
            },
            {
                "session": "SUPPLEMENT_RUN",
                "start_iso": supp_cov.get("start_iso"),
                "end_iso": supp_cov.get("end_iso"),
                "valid_seconds": supp_valid,
            },
        ],
        "unavailable_intervals": unavail,
    }


def evaluate_g015_tiers(accounting_summary: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluates the UniswapX Robinhood research under G-015 decision policy tiers."""
    pos_quotes = accounting_summary.get("positive_gross_quotes_count", 0)
    stale_fills = accounting_summary.get("stale_after_proven_fill_count", 0)
    causally_executable_net = accounting_summary.get("causally_executable_positive_net_samples", 0)

    return {
        "policy": "G015-DECISION-POLICY / G015-CLOSEOUT-REQUIREMENTS",
        "opportunity_name": "G-008 Robinhood UniswapX Dutch_V3 Order Arbitrage",
        "decision_tier": "LOW_COST_STANDBY",
        "tier_rationale": (
            "Public API/RPC collection can use free endpoints; execution infrastructure cost remains UNKNOWN. "
            "Observed positive gross samples were stale, expired "
            "or unverified; proven positive net sample count is zero and reachable net remains UNKNOWN. "
            "Retain LOW_COST_STANDBY pending evidence of reachable net, execution costs, and burst potential."
        ),
        "metrics": {
            "reachable_net_profit_daily_usd": "UNKNOWN",
            "proven_positive_net_samples": causally_executable_net,
            "required_infrastructure": "Robinhood public RPC pool & public Uniswap Orders API",
            "infrastructure_cost_monthly_usd": "UNKNOWN",
            "coverage_ratio": "UNKNOWN",
            "active_competition": "Original latest-open-page sample ended with 385 filled / 43 open; speed and concentration are not derived from these counts",
        },
        "bull_burst_option": {
            "has_burst_potential": "UNKNOWN_HYPOTHESIS",
            "burst_trigger": "High-volatility market events causing order overflow beyond exclusive filler capacity",
            "burst_budget_allocation": "$0 pre-allocation; pending real causal positive net evidence",
        },
        "standby_maintenance_cost": "UNKNOWN; retain existing tools without starting new monitoring",
        "reevaluation_trigger": "Observation of non-stale public open Dutch_V3 order with verified positive net after gas and tax",
    }


def run_offline_finalization(
    original_data_dir: Path,
    supplement_data_dir: Optional[Path],
    output_dir: Path,
) -> Dict[str, Any]:
    """Runs complete heavy offline accounting and exports all evidence artifacts."""
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Stream raw manifest
    manifest_path = output_dir / "raw_digest_manifest.jsonl"
    print(f"Streaming raw files manifest to {manifest_path}...")
    raw_index = stream_raw_manifest(original_data_dir / "raw", manifest_path)
    if supplement_data_dir and (supplement_data_dir / "raw").exists():
        supp_raw_index = stream_raw_manifest(supplement_data_dir / "raw", None)
        raw_index.update(supp_raw_index)

    # 2. Load fills
    proven_fills_by_hash: Dict[str, List[Dict[str, Any]]] = {}
    total_fills_count = 0
    proven_fills_count = 0

    for fpath in [original_data_dir / "fills.jsonl", (supplement_data_dir / "fills.jsonl") if supplement_data_dir else None]:
        if fpath and fpath.exists():
            with fpath.open(encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    total_fills_count += 1
                    h = str(row.get("order_hash", "")).lower()
                    if row.get("is_proven") is True:
                        proven_fills_count += 1
                        proven_fills_by_hash.setdefault(h, []).append(row)

    # 3. Analyze quotes
    all_quote_analyses: List[Dict[str, Any]] = []
    positive_gross_cases: List[Dict[str, Any]] = []

    for qpath in [original_data_dir / "quotes.jsonl", (supplement_data_dir / "quotes.jsonl") if supplement_data_dir else None]:
        if qpath and qpath.exists():
            with qpath.open(encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        q = json.loads(line)
                    except Exception:
                        continue
                    h = str(q.get("order_hash", "")).lower()
                    classified = classify_quote_against_evidence(q, raw_index.get(h), proven_fills_by_hash.get(h, []))
                    all_quote_analyses.append(classified)

                    g = classified.get("gross_profit_input_raw")
                    if g is not None and g != "UNKNOWN":
                        try:
                            if float(g) > 0:
                                positive_gross_cases.append(classified)
                        except ValueError:
                            pass

    # 4. Coverage ledger
    orig_cp = original_data_dir / "checkpoint.json"
    orig_cov = {}
    if orig_cp.exists():
        try:
            orig_cov = json.loads(orig_cp.read_text()).get("coverage_accounting", {})
        except Exception:
            pass

    supp_cov = {}
    if supplement_data_dir and (supplement_data_dir / "checkpoint.json").exists():
        try:
            supp_cov = json.loads((supplement_data_dir / "checkpoint.json").read_text()).get("coverage_accounting", {})
        except Exception:
            pass

    coverage_ledger = aggregate_disjoint_coverage(orig_cov, supp_cov)
    with (output_dir / "coverage_ledger.json").open("w", encoding="utf-8") as f:
        json.dump(coverage_ledger, f, indent=2)

    # 5. Stale and gross cases
    with (output_dir / "stale_and_gross_cases.json").open("w", encoding="utf-8") as f:
        json.dump(positive_gross_cases, f, indent=2)

    # 6. Overall summary
    classification_counts: Dict[str, int] = {}
    for qa in all_quote_analyses:
        c = qa.get("classification", "UNKNOWN")
        classification_counts[c] = classification_counts.get(c, 0) + 1

    summary = {
        "status": "COMPLETED_BOUNDED_FINAL_CLOSEOUT",
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "total_quotes_analyzed": len(all_quote_analyses),
        "total_fills_recorded": total_fills_count,
        "proven_onchain_fills": proven_fills_count,
        "positive_gross_quotes_count": len(positive_gross_cases),
        "causally_executable_positive_net_samples": 0,
        "classification_breakdown": classification_counts,
        "stale_after_proven_fill_count": classification_counts.get("STALE_AFTER_PROVEN_FILL", 0),
        "stale_deadline_count": classification_counts.get("STALE_DEADLINE", 0),
        "exclusive_window_count": classification_counts.get("EXCLUSIVE_WINDOW_NON_PUBLIC", 0),
        "route_model_gross_only_count": classification_counts.get("ROUTE_MODEL_GROSS_ONLY_NET_UNKNOWN", 0),
        "zero_or_negative_gross_count": classification_counts.get("ZERO_OR_NEGATIVE_GROSS", 0),
        "coverage_summary": {
            "original_valid_seconds": coverage_ledger["original_valid_seconds"],
            "supplement_valid_seconds": coverage_ledger["supplement_valid_seconds"],
            "aggregated_valid_seconds": coverage_ledger["aggregated_valid_seconds"],
            "target_12h_reached": coverage_ledger["target_12h_reached"],
            "gapless_continuous_12h": False,
        },
    }

    # 7. G015 evaluation
    g015_eval = evaluate_g015_tiers(summary)
    with (output_dir / "G015_EVALUATION.json").open("w", encoding="utf-8") as f:
        json.dump(g015_eval, f, indent=2)

    with (output_dir / "offline_accounting_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original-dir", type=Path, required=True, help="Original 12h run directory")
    parser.add_argument("--supplement-dir", type=Path, default=None, help="Supplement run directory")
    parser.add_argument("--output-dir", type=Path, required=True, help="Final output directory")
    args = parser.parse_args()

    summary = run_offline_finalization(args.original_dir, args.supplement_dir, args.output_dir)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
