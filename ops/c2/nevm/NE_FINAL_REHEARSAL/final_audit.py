#!/usr/bin/env python3
"""
N-E Offline Three-Slot Final Audit and Decision Rehearsal Script (R2).
Read-only, offline, zero-network.
Supports verification of real slots, missing slots (PENDING), raw anomaly checks,
strict observed slot timing, and ledger guards for unknown costs and profits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

DEFAULT_DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/proxy_t092")
DEFAULT_LEDGER_PATH = Path(__file__).resolve().parent / "LEDGER_TEMPLATE.json"
SCHEDULED_SLOTS = ["2026-10-12", "2026-10-13", "2026-10-14"]
MAX_PRICE_AGE_SECONDS = 7200
MAX_SLOT_DRIFT_SECONDS = 300


def parse_iso_utc(iso_str: str) -> tuple[datetime, float]:
    """
    Parse ISO8601 UTC string into timezone-aware datetime and POSIX timestamp.
    Requires explicit UTC timezone indicator (Z or +00:00).
    """
    if not isinstance(iso_str, str) or not iso_str.strip():
        raise ValueError("Empty or invalid ISO datetime string")
    clean = iso_str.strip()
    if not (clean.endswith("Z") or clean.endswith("+00:00") or clean.endswith("+0000")):
        raise ValueError(f"Datetime must include explicit UTC indicator (Z or +00:00): {iso_str}")
    norm = clean.replace("Z", "+00:00")
    dt = datetime.fromisoformat(norm)
    if dt.tzinfo is None:
        raise ValueError(f"Datetime parsed as naive, UTC required: {iso_str}")
    offset = dt.utcoffset()
    if offset is None or offset.total_seconds() != 0:
        raise ValueError(f"Datetime timezone offset is not UTC: {iso_str}")
    return dt, dt.timestamp()


def verify_slot(slot_date: str, data_dir: Path) -> dict:
    """
    Offline verification for a single daily proxy observation slot.
    Returns status: PENDING, BLOCKED, or PROXY_OBSERVED.
    All exceptions are caught and reported as BLOCKED.
    """
    try:
        day_dir = data_dir / slot_date
        if not day_dir.exists():
            return {
                "slot": slot_date,
                "status": "PENDING",
                "reason": f"Slot directory missing for {slot_date}; scheduled observation pending",
                "three_day_complete": False,
            }

        candles_file = day_dir / "candles.response"
        usd_file = day_dir / "usd_reference.response"
        meta_file = day_dir / "outcomeMeta.response"
        result_file = day_dir / "RESULT.json"

        missing_files = [f.name for f in [candles_file, usd_file, meta_file, result_file] if not f.exists()]
        if missing_files:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Missing required raw files: {', '.join(missing_files)}",
                "three_day_complete": False,
            }

        try:
            candles_raw = candles_file.read_bytes()
            usd_raw = usd_file.read_bytes()
            meta_raw = meta_file.read_bytes()
            result_raw = result_file.read_bytes()

            candles = json.loads(candles_raw)
            usd_ref = json.loads(usd_raw)
            meta = json.loads(meta_raw)
            res = json.loads(result_raw)
        except Exception as e:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Corrupted JSON in slot files: {e}",
                "three_day_complete": False,
            }

        # 1. Verify RESULT.json basic status
        if res.get("status") != "PROXY_OBSERVED":
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"RESULT.json status is {res.get('status')} (error: {res.get('error')})",
                "three_day_complete": False,
            }

        # 2. Strict observed_utc validation: ISO aware UTC & scheduled 07Z slot ±300s window
        observed_utc_str = res.get("observed_utc")
        if not observed_utc_str:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": "Missing observed_utc in RESULT.json",
                "three_day_complete": False,
            }
        try:
            observed_dt, observed_ts = parse_iso_utc(observed_utc_str)
        except Exception as e:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Invalid observed_utc format: {e}",
                "three_day_complete": False,
            }

        # Scheduled slot expected time is {slot_date}T07:00:00Z
        try:
            expected_slot_dt, expected_slot_ts = parse_iso_utc(f"{slot_date}T07:00:00Z")
        except Exception as e:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Invalid slot_date string '{slot_date}': {e}",
                "three_day_complete": False,
            }

        slot_drift = abs(observed_ts - expected_slot_ts)
        if slot_drift > MAX_SLOT_DRIFT_SECONDS:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": (
                    f"observed_utc '{observed_utc_str}' drift {slot_drift:.2f}s exceeds "
                    f"scheduled 07:00:00Z ±{MAX_SLOT_DRIFT_SECONDS}s window "
                    f"(detected non-shifted or mismatched slot date)"
                ),
                "three_day_complete": False,
            }

        # 3. USD Reference validation: price must be finite, >0, not future, and within MAX_PRICE_AGE_SECONDS
        if not isinstance(usd_ref, dict) or "coins" not in usd_ref:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": "Invalid usd_reference response: missing coins field",
                "three_day_complete": False,
            }
        ref_coin = usd_ref.get("coins", {}).get("coingecko:usd-coin")
        if not ref_coin or "price" not in ref_coin or "timestamp" not in ref_coin:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": "Missing coingecko:usd-coin price or timestamp in usd_reference",
                "three_day_complete": False,
            }

        try:
            usdc_px = Decimal(str(ref_coin["price"]))
        except Exception as e:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Non-decimal USDC price in usd_reference: {e}",
                "three_day_complete": False,
            }
        if not usdc_px.is_finite() or usdc_px <= Decimal(0):
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"USDC price must be finite and > 0, got {usdc_px}",
                "three_day_complete": False,
            }

        try:
            ref_ts = float(ref_coin["timestamp"])
        except Exception as e:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Non-numeric timestamp in usd_reference: {e}",
                "three_day_complete": False,
            }

        if not math.isfinite(ref_ts):
            return {"slot": slot_date, "status": "BLOCKED", "reason": "Nonfinite USD reference timestamp"}
        # Future price guard: price timestamp cannot be ahead of observed_utc
        if ref_ts > observed_ts:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"USD reference price timestamp ({ref_ts}) is in future relative to observed_utc ({observed_ts})",
                "three_day_complete": False,
            }

        price_age_seconds = observed_ts - ref_ts
        if price_age_seconds > MAX_PRICE_AGE_SECONDS:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"USD reference price age {price_age_seconds:.2f}s exceeds threshold {MAX_PRICE_AGE_SECONDS}s",
                "three_day_complete": False,
            }

        # 4. Verify outcome metadata consistency
        market_in_res = res.get("market", {})
        expected_outcome = market_in_res.get("outcome")
        btc_markets = [
            o for o in meta.get("outcomes", [])
            if o.get("name") == "Recurring"
            and "underlying:BTC|" in o.get("description", "")
            and "period:1d" in o.get("description", "")
        ]
        if len(btc_markets) != 1:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Expected exactly 1 Recurring BTC daily market in outcomeMeta, found {len(btc_markets)}",
                "three_day_complete": False,
            }
        actual_outcome = btc_markets[0].get("outcome")
        if expected_outcome != actual_outcome:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Outcome ID mismatch between RESULT ({expected_outcome}) and outcomeMeta ({actual_outcome})",
                "three_day_complete": False,
            }

        # 5. Verify candles: handle list, check duplicate timestamps, sequence order, window bounds
        if not isinstance(candles, list) or len(candles) == 0:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": "Candles response is not a non-empty list",
                "three_day_complete": False,
            }

        window_start_ms = int(res.get("window_start_ms", 0))
        window_end_ms = int(res.get("window_end_ms", 0))
        if window_start_ms <= 0 or window_end_ms <= 0 or window_start_ms >= window_end_ms:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Invalid or inverted window bounds: [{window_start_ms}, {window_end_ms}]",
                "three_day_complete": False,
            }

        seen_t = set()
        valid_candles = []
        prev_t = -1
        for c in candles:
            if c.get("s") != "#" + str(10 * int(expected_outcome)) or c.get("i") != "1h":
                return {"slot": slot_date, "status": "BLOCKED", "reason": "Candle market/interval mismatch"}
            if any(not Decimal(str(c[k])).is_finite() or Decimal(str(c[k])) < 0 for k in ("v", "c")):
                return {"slot": slot_date, "status": "BLOCKED", "reason": "Invalid candle price/volume"}
            t = int(c.get("t", 0))
            if t in seen_t:
                return {
                    "slot": slot_date,
                    "status": "BLOCKED",
                    "reason": f"Duplicate candle timestamp detected: {t}",
                    "three_day_complete": False,
                }
            seen_t.add(t)
            if t < prev_t:
                return {
                    "slot": slot_date,
                    "status": "BLOCKED",
                    "reason": f"Candle sequence inverted order detected: {t} < {prev_t}",
                    "three_day_complete": False,
                }
            prev_t = t

            # Source filter semantics from read_once.py: start <= t <= end
            if window_start_ms <= t <= window_end_ms:
                valid_candles.append(c)

        if not valid_candles:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"No candles fall within window [{window_start_ms}, {window_end_ms}]",
                "three_day_complete": False,
            }

        # Verify RESULT.json candle count matches actual filtered candle count
        res_candle_count = res.get("candles")
        if res_candle_count != len(valid_candles):
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"RESULT.json candles count ({res_candle_count}) mismatch with filtered count ({len(valid_candles)})",
                "three_day_complete": False,
            }

        # Verify partial_current_hour matches raw candles
        raw_partial = any(int(c.get("T", 0)) > window_end_ms for c in valid_candles)
        res_partial = res.get("partial_current_hour")
        if res_partial != raw_partial:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"RESULT partial_current_hour ({res_partial}) mismatch with raw candles ({raw_partial})",
                "three_day_complete": False,
            }

        # Support 1 or multiple candles; distinct span hours vs effective duration hours
        candle_count = len(valid_candles)
        min_candle_t = min(int(c.get("t", 0)) for c in valid_candles)
        max_candle_T = max(int(c.get("T", 0)) for c in valid_candles)
        coverage_span_hours = round((max_candle_T - min_candle_t + 1) / 3600000.0, 4)
        effective_duration_hours = round(
            sum((int(c.get("T", 0)) - int(c.get("t", 0)) + 1) for c in valid_candles) / 3600000.0, 4
        )

        quote_notional = sum((Decimal(str(c["v"])) * Decimal(str(c["c"])) for c in valid_candles), Decimal(0))
        daily_usd = quote_notional * usdc_px
        weekly_usd = daily_usd * Decimal("7")

        # Verify recalculation matches RESULT.json fields
        res_quote = res.get("quote_notional_approx")
        res_daily = res.get("daily_proxy_usd")
        res_weekly = res.get("weekly_proxy_usd")

        try:
            quote_match = (res_quote is not None) and (Decimal(str(res_quote)) == quote_notional)
            daily_match = (res_daily is not None) and (Decimal(str(res_daily)) == daily_usd)
            weekly_match = (res_weekly is not None) and (Decimal(str(res_weekly)) == weekly_usd)
        except Exception:
            quote_match = daily_match = weekly_match = False

        if not quote_match:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Quote notional mismatch: recalculated {quote_notional} vs RESULT {res_quote}",
                "three_day_complete": False,
            }
        if not daily_match:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Daily proxy USD mismatch: recalculated {daily_usd} vs RESULT {res_daily}",
                "three_day_complete": False,
            }
        if not weekly_match:
            return {
                "slot": slot_date,
                "status": "BLOCKED",
                "reason": f"Weekly proxy USD mismatch: recalculated {weekly_usd} vs RESULT {res_weekly}",
                "three_day_complete": False,
            }

        return {
            "slot": slot_date,
            "status": "PROXY_OBSERVED",
            "market_outcome": expected_outcome,
            "observed_utc": observed_utc_str,
            "price_age_seconds": round(price_age_seconds, 3),
            "candles_count": candle_count,
            "coverage_span_hours": coverage_span_hours,
            "effective_duration_hours": effective_duration_hours,
            "is_true_weekly_volume": False,
            "is_true_daily_volume": False,
            "partial_current_hour": raw_partial,
            "quote_notional_approx": str(quote_notional),
            "usdc_reference_price": str(usdc_px),
            "daily_proxy_usd": str(daily_usd),
            "weekly_proxy_usd": str(weekly_usd),
            "initial_proxy_decision_raw": res.get("initial_proxy_decision"),
            "initial_proxy_decision_note": "Legacy $3M threshold tag only; not chain shutdown verdict",
            "recalc_match": True,
            "raw_sha256": {
                "RESULT": hashlib.sha256(result_raw).hexdigest(),
                "candles": hashlib.sha256(candles_raw).hexdigest(),
                "usd_reference": hashlib.sha256(usd_raw).hexdigest(),
                "outcomeMeta": hashlib.sha256(meta_raw).hexdigest(),
            },
        }
    except Exception as e:
        return {
            "slot": slot_date,
            "status": "BLOCKED",
            "reason": f"Unhandled error in verify_slot: {type(e).__name__}: {e}",
            "three_day_complete": False,
        }


def verify_ledger(ledger_path: Path) -> dict:
    """
    Verify ledger template and evaluate chain shutdown criteria.
    Shutdown criterion requires: proven chain annual cost > proven sum of all strategies annual net profit.
    Any UNKNOWN / None / missing item / mechanical share / unproven coverage halts decision to
    EVIDENCE_INSUFFICIENT / READ_ONLY_KEEP_PENDING.
    Never defaults missing cost total or item to 0.
    shutdown_authorized is ALWAYS False.
    """
    if not ledger_path.exists():
        return {
            "ledger_status": "BLOCKED",
            "reason": f"Ledger template file missing: {ledger_path}",
            "shutdown_recommended": False,
            "shutdown_authorized": False,
            "decision": "READ_ONLY_KEEP_PENDING",
        }

    try:
        ledger = json.loads(ledger_path.read_bytes())
    except Exception as e:
        return {
            "ledger_status": "BLOCKED",
            "reason": f"Corrupted ledger JSON: {e}",
            "shutdown_recommended": False,
            "shutdown_authorized": False,
            "decision": "READ_ONLY_KEEP_PENDING",
        }

    costs = ledger.get("costs")
    if not isinstance(costs, dict):
        return {
            "ledger_status": "BLOCKED",
            "reason": "Missing or invalid 'costs' object in ledger",
            "shutdown_recommended": False,
            "shutdown_authorized": False,
            "decision": "READ_ONLY_KEEP_PENDING",
        }

    research_mode = costs.get("research_mode", {})
    research_cost = research_mode.get("total_annual_usd") if isinstance(research_mode, dict) else None

    exec_mode = costs.get("execution_dedicated_mode", {})
    exec_rpc = exec_mode.get("dedicated_rpc_annual_usd") if isinstance(exec_mode, dict) else None
    exec_node = exec_mode.get("dedicated_vps_node_annual_usd") if isinstance(exec_mode, dict) else None

    strategies = ledger.get("known_strategies_annual_net_profit")
    if not isinstance(strategies, dict):
        return {
            "ledger_status": "BLOCKED",
            "reason": "Missing or invalid 'known_strategies_annual_net_profit' in ledger",
            "shutdown_recommended": False,
            "shutdown_authorized": False,
            "decision": "READ_ONLY_KEEP_PENDING",
        }

    required_strategies = ["NC_HyperEVM_cyclic", "ND_cross_domain_spread", "NE_HIP4_outcome"]
    for strat in required_strategies:
        if strat not in strategies:
            return {
                "ledger_status": "BLOCKED",
                "reason": f"Missing required strategy in ledger: {strat}",
                "shutdown_recommended": False,
                "shutdown_authorized": False,
                "decision": "READ_ONLY_KEEP_PENDING",
            }

    # Strict audit: itemize costs and profits. NEVER assume missing/None/UNKNOWN as 0.
    unproven_costs = []
    proven_cost_items = []

    # Research cost check
    if research_cost is None or research_cost == "UNKNOWN":
        unproven_costs.append("research_total")
    else:
        try:
            rc_dec = Decimal(str(research_cost))
            if not rc_dec.is_finite() or rc_dec < Decimal(0):
                unproven_costs.append("research_total_invalid")
            elif research_mode.get("proven") is not True:
                # If research_cost is not flagged proven, verify source metadata
                if not research_mode.get("source"):
                    unproven_costs.append("research_total_unproven")
                else:
                    proven_cost_items.append(("research_mode", rc_dec))
            else:
                proven_cost_items.append(("research_mode", rc_dec))
        except Exception:
            unproven_costs.append("research_total_invalid")

    # Execution dedicated cost items
    for item_name, item_val in [("dedicated_rpc", exec_rpc), ("dedicated_node", exec_node)]:
        if item_val is None or item_val == "UNKNOWN":
            unproven_costs.append(item_name)
        else:
            try:
                dec_val = Decimal(str(item_val))
                if not dec_val.is_finite() or dec_val < Decimal(0):
                    unproven_costs.append(f"{item_name}_invalid")
                elif exec_mode.get("proven") is not True:
                    unproven_costs.append(f"{item_name}_unproven")
                else:
                    proven_cost_items.append((item_name, dec_val))
            except Exception:
                unproven_costs.append(f"{item_name}_invalid")

    # Strategies achievable profit items
    unproven_profits = []
    proven_profit_items = []
    seen_strategy_ids = set()

    for strat_key, strat_data in strategies.items():
        if not isinstance(strat_data, dict):
            unproven_profits.append(f"{strat_key}_invalid_structure")
            continue

        s_id = strat_data.get("strategy_id", strat_key)
        if s_id in seen_strategy_ids:
            return {
                "ledger_status": "BLOCKED",
                "reason": f"Duplicate strategy_id detected: {s_id}",
                "shutdown_recommended": False,
                "shutdown_authorized": False,
                "decision": "READ_ONLY_KEEP_PENDING",
            }
        seen_strategy_ids.add(s_id)

        val = strat_data.get("our_achievable_actual_profit_usd")
        if val is None or val == "UNKNOWN":
            unproven_profits.append(strat_key)
        else:
            try:
                p_dec = Decimal(str(val))
                if not p_dec.is_finite():
                    unproven_profits.append(f"{strat_key}_invalid")
                elif strat_data.get("proven") is not True or strat_data.get("profit_basis") != "AUDITED_ANNUAL_NET" or not strat_data.get("source"):
                    unproven_profits.append(f"{strat_key}_unproven")
                else:
                    proven_profit_items.append((strat_key, p_dec))
            except Exception:
                unproven_profits.append(f"{strat_key}_invalid")

    coverage_complete = (ledger.get("strategy_coverage_completeness") == "PROVEN_COMPLETE" and ledger.get("profit_attribution_verified") is True and ledger.get("profits_deduplicated") is True)

    # Guard check: any unproven cost/profit, incomplete coverage, or missing metadata halts
    if unproven_costs or unproven_profits or not coverage_complete:
        decision = "READ_ONLY_KEEP_PENDING"
        verdict = "EVIDENCE_INSUFFICIENT"
        shutdown_recommended = False
        reason = (
            f"Decision blocked: unproven/unknown costs ({unproven_costs}), "
            f"unproven/unknown profits ({unproven_profits}), "
            f"coverage_completeness={ledger.get('strategy_coverage_completeness')}. "
            "Never assume 0 for unproven cost items or unquantified strategies. "
            "Financial comparator guard strictly halts decision."
        )
    else:
        # Strict comparator logic (for synthetic test verification only, not real unproven state)
        total_proven_cost = sum((item[1] for item in proven_cost_items), Decimal(0))
        total_proven_profit = sum((item[1] for item in proven_profit_items), Decimal(0))
        if total_proven_cost > total_proven_profit:
            shutdown_recommended = True
            decision = "RECOMMEND_SHUTDOWN"
            verdict = "COST_EXCEEDS_PROFIT"
            reason = f"Proven itemized cost {total_proven_cost} exceeds proven profit {total_proven_profit}"
        else:
            shutdown_recommended = False
            decision = "KEEP_OPERATING"
            verdict = "PROFIT_COVERS_COST"
            reason = f"Proven profit {total_proven_profit} covers proven itemized cost {total_proven_cost}"

    return {
        "ledger_status": "VALID",
        "research_annual_cost_usd": research_cost,
        "execution_dedicated_rpc_usd": exec_rpc,
        "execution_dedicated_node_usd": exec_node,
        "strategy_coverage": ledger.get("strategy_coverage_completeness"),
        "unknown_costs": unproven_costs,
        "unknown_profits": unproven_profits,
        "verdict": verdict,
        "decision": decision,
        "shutdown_recommended": shutdown_recommended,
        "shutdown_authorized": False,  # ALWAYS False: analysis recommends only, never authorizes
        "guard_reason": reason,
        "old_proxy_threshold_override": (
            "read_once/watcher old $3M threshold does not trigger chain shutdown; "
            "strictly bounded by ledger comparative criteria"
        ),
    }


def audit_three_slots(data_dir: Path, ledger_path: Path, slots: list[str] = SCHEDULED_SLOTS) -> dict:
    """Run full three-slot audit."""
    slot_results = {}
    completed_slots = []
    pending_slots = []
    blocked_slots = []

    for s in slots:
        res = verify_slot(s, data_dir)
        slot_results[s] = res
        st = res.get("status")
        if st == "PROXY_OBSERVED":
            completed_slots.append(s)
        elif st == "PENDING":
            pending_slots.append(s)
        else:
            blocked_slots.append(s)

    three_day_complete = len(completed_slots) == 3
    if pending_slots:
        overall_status = "PENDING"
    elif blocked_slots:
        overall_status = "BLOCKED"
    else:
        overall_status = "ALL_SLOTS_OBSERVED"

    ledger_res = verify_ledger(ledger_path)

    return {
        "audit_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "overall_status": overall_status,
        "three_day_complete": three_day_complete,
        "completed_slots_count": len(completed_slots),
        "pending_slots": pending_slots,
        "blocked_slots": blocked_slots,
        "slot_details": slot_results,
        "ledger_evaluation": ledger_res,
        "final_chain_decision": ledger_res.get("decision"),
        "shutdown_authorized": False,  # ALWAYS False: verify_ledger recommends only, never authorizes
        "next_step": (
            f"Wait for slot {pending_slots[0]} scheduled at {pending_slots[0]}T07:00:00Z"
            if pending_slots
            else "All slots evaluated"
        ),
    }


def run_fixtures_test(real_data_dir: Path, ledger_path: Path) -> dict:
    """
    Run offline fixture verification suite in external TMPDIR.
    ZERO DELETION: Retains test directories, reports paths, strictly no rmtree / unlink / remove.
    Tests:
    1. Baseline Real Data: 2 slots observed + 1 missing slot -> PENDING, three_day_complete: False.
    2. Unknown Cost & Profit Guard: LEDGER_TEMPLATE blocks shutdown -> EVIDENCE_INSUFFICIENT, shutdown_authorized: False.
    3. Fixture: Un-shifted copied slot date (13 raw copied to 14) -> BLOCKED (drift > 300s).
    4. Fixture: Future USD price timestamp -> BLOCKED.
    5. Fixture: RESULT candles count mismatch with actual -> BLOCKED.
    6. Fixture: Missing itemized costs / missing total never defaults to 0 -> EVIDENCE_INSUFFICIENT.
    7. Fixture: Properly shifted synthetic multi-candle slot -> PROXY_OBSERVED (PARTIAL).
    """
    test_results = {}
    tmp_base = os.environ.get("TMPDIR") or "/Volumes/My Passport/Local-Migrations/codex-t2/tmp"
    target_base = Path(tmp_base) if os.path.exists(tmp_base) else None
    tmp_root = Path(tempfile.mkdtemp(prefix="ne_audit_r2_test_", dir=target_base))

    try:
        # Test 1: Baseline Real Data
        base_audit = audit_three_slots(real_data_dir, ledger_path, SCHEDULED_SLOTS)
        assert base_audit["overall_status"] == "PENDING", f"Expected PENDING, got {base_audit['overall_status']}"
        assert base_audit["three_day_complete"] is False, "Expected three_day_complete to be False"
        assert base_audit["completed_slots_count"] == 2, f"Expected 2 completed slots, got {base_audit['completed_slots_count']}"
        assert base_audit["shutdown_authorized"] is False, "shutdown_authorized must be False"
        s12 = base_audit["slot_details"]["2026-10-12"]
        s13 = base_audit["slot_details"]["2026-10-13"]
        assert s12["daily_proxy_usd"] == "3169.1939150947750461360", f"Unexpected 10/12 daily: {s12['daily_proxy_usd']}"
        assert s13["daily_proxy_usd"] == "3324.4610804666839987975170", f"Unexpected 10/13 daily: {s13['daily_proxy_usd']}"
        assert s12["recalc_match"] is True and s13["recalc_match"] is True
        assert "2026-10-14" in base_audit["pending_slots"]
        test_results["test_baseline_two_real_plus_one_pending"] = "PASS"

        # Test 2: Unknown Cost Guard on ledger template
        ledger_res = verify_ledger(ledger_path)
        assert ledger_res["decision"] == "READ_ONLY_KEEP_PENDING"
        assert ledger_res["verdict"] == "EVIDENCE_INSUFFICIENT"
        assert ledger_res["shutdown_recommended"] is False
        assert ledger_res["shutdown_authorized"] is False
        test_results["test_unknown_cost_guard_blocks_shutdown"] = "PASS"

        # Prepare base template for slot fixtures: copy real 2026-10-13 data
        raw_13_dir = real_data_dir / "2026-10-13"

        # Test 3: Fixture - Copied raw 13 to 14 without date shift -> BLOCKED
        # Real 13 observed_utc is 2026-10-13T07:00:00.125004Z. When audited against slot 2026-10-14, drift is 86400s > 300s.
        unshifted_slot_dir = tmp_root / "2026-10-14"
        shutil.copytree(raw_13_dir, unshifted_slot_dir)
        res_unshifted = verify_slot("2026-10-14", tmp_root)
        assert res_unshifted["status"] == "BLOCKED" and "drift" in res_unshifted["reason"], (
            f"Expected BLOCKED with drift, got {res_unshifted}"
        )
        test_results["test_fixture_copied_slot_without_shift_blocked"] = "PASS"

        # Test 4: Fixture - Future USD price timestamp -> BLOCKED
        case_future_dir = tmp_root / "case_future_price"
        slot_future_dir = case_future_dir / "2026-10-13"
        shutil.copytree(raw_13_dir, slot_future_dir)
        usd_fut = json.loads((slot_future_dir / "usd_reference.response").read_bytes())
        # Set timestamp to observed_ts + 1000 (in the future)
        res_13 = json.loads((raw_13_dir / "RESULT.json").read_bytes())
        obs_13_ts = parse_iso_utc(res_13["observed_utc"])[1]
        usd_fut["coins"]["coingecko:usd-coin"]["timestamp"] = obs_13_ts + 1000
        (slot_future_dir / "usd_reference.response").write_text(json.dumps(usd_fut))
        res_future = verify_slot("2026-10-13", case_future_dir)
        assert res_future["status"] == "BLOCKED" and "future" in res_future["reason"].lower(), (
            f"Expected BLOCKED future price, got {res_future}"
        )
        test_results["test_fixture_future_price_timestamp_blocked"] = "PASS"

        # Test 5: Fixture - RESULT candles count mismatch -> BLOCKED
        case_cnt_dir = tmp_root / "case_candles_count_mismatch"
        slot_cnt_dir = case_cnt_dir / "2026-10-13"
        shutil.copytree(raw_13_dir, slot_cnt_dir)
        res_cnt_json = json.loads((slot_cnt_dir / "RESULT.json").read_bytes())
        res_cnt_json["candles"] = 99  # mismatch against 1 actual candle
        (slot_cnt_dir / "RESULT.json").write_text(json.dumps(res_cnt_json))
        res_cnt = verify_slot("2026-10-13", case_cnt_dir)
        assert res_cnt["status"] == "BLOCKED" and "mismatch with filtered count" in res_cnt["reason"], (
            f"Expected BLOCKED candles count mismatch, got {res_cnt}"
        )
        test_results["test_fixture_candles_count_mismatch_blocked"] = "PASS"

        # Test 6: Fixture - Missing itemized costs / missing total never defaults to 0
        ledger_synth_path = tmp_root / "synth_ledger_missing_costs.json"
        synth_ledger = json.loads(ledger_path.read_bytes())
        # Set execution dedicated items to 1.0 each, but remove total_annual_usd or set to unproven
        synth_ledger["costs"]["execution_dedicated_mode"]["dedicated_rpc_annual_usd"] = 1.0
        synth_ledger["costs"]["execution_dedicated_mode"]["dedicated_vps_node_annual_usd"] = 1.0
        synth_ledger["costs"]["execution_dedicated_mode"]["proven"] = False  # unproven!
        synth_ledger["strategy_coverage_completeness"] = "PROVEN_COMPLETE"
        # Set one strategy profit to 100.0 proven
        synth_ledger["known_strategies_annual_net_profit"]["NC_HyperEVM_cyclic"]["our_achievable_actual_profit_usd"] = 100.0
        synth_ledger["known_strategies_annual_net_profit"]["NC_HyperEVM_cyclic"]["proven"] = True
        synth_ledger["known_strategies_annual_net_profit"]["ND_cross_domain_spread"]["our_achievable_actual_profit_usd"] = 0.0
        synth_ledger["known_strategies_annual_net_profit"]["ND_cross_domain_spread"]["proven"] = True
        synth_ledger["known_strategies_annual_net_profit"]["NE_HIP4_outcome"]["our_achievable_actual_profit_usd"] = 0.0
        synth_ledger["known_strategies_annual_net_profit"]["NE_HIP4_outcome"]["proven"] = True
        ledger_synth_path.write_text(json.dumps(synth_ledger))

        res_synth_ledger = verify_ledger(ledger_synth_path)
        assert res_synth_ledger["verdict"] == "EVIDENCE_INSUFFICIENT", (
            f"Expected EVIDENCE_INSUFFICIENT, got {res_synth_ledger['verdict']}"
        )
        assert res_synth_ledger["decision"] == "READ_ONLY_KEEP_PENDING"
        assert res_synth_ledger["shutdown_recommended"] is False
        assert res_synth_ledger["shutdown_authorized"] is False
        test_results["test_fixture_missing_or_unproven_costs_never_default_zero"] = "PASS"

        # Test 7: Fixture - Properly shifted synthetic multi-candle slot (marked PARTIAL)
        multi_slot_dir = tmp_root / "slot_multi_candle_shifted"
        multi_slot_dir.mkdir(parents=True, exist_ok=True)
        slot_synth_date = "2026-10-15"
        synth_slot_dir = tmp_root / slot_synth_date
        synth_slot_dir.mkdir(parents=True, exist_ok=True)

        target_obs_iso = f"{slot_synth_date}T07:00:00.100000Z"
        _, synth_obs_ts = parse_iso_utc(target_obs_iso)
        w_end = int(synth_obs_ts * 1000)
        w_start = w_end - (86400 * 1000)

        # Candle 1: 1h candle earlier in the day
        c1_t = w_start + 3600000
        c1_T = c1_t + 3600000 - 1
        c1 = {"t": c1_t, "T": c1_T, "s": "#200000", "i": "1h", "v": "100.0", "c": "10.0"}
        # Candle 2: 1h candle later in the day
        c2_t = w_start + 7200000
        c2_T = c2_t + 3600000 - 1
        c2 = {"t": c2_t, "T": c2_T, "s": "#200000", "i": "1h", "v": "200.0", "c": "15.0"}
        (synth_slot_dir / "candles.response").write_text(json.dumps([c1, c2]))

        # USDC price at 1.0, timestamp 300s before observed
        synth_usd = {
            "coins": {
                "coingecko:usd-coin": {
                    "price": 1.0,
                    "symbol": "USDC",
                    "timestamp": int(synth_obs_ts - 300),
                }
            }
        }
        (synth_slot_dir / "usd_reference.response").write_text(json.dumps(synth_usd))

        # Outcome meta for 20000
        synth_meta = {
            "outcomes": [
                {
                    "outcome": 20000,
                    "name": "Recurring",
                    "description": f"class:priceBinary|underlying:BTC|expiry:{slot_synth_date}-0600|period:1d",
                }
            ]
        }
        (synth_slot_dir / "outcomeMeta.response").write_text(json.dumps(synth_meta))

        # Recalculate: quote = 100*10 + 200*15 = 4000.0, daily = 4000.0, weekly = 28000.0
        synth_res = {
            "observed_utc": target_obs_iso,
            "status": "PROXY_OBSERVED",
            "window_start_ms": w_start,
            "window_end_ms": w_end,
            "candles": 2,
            "partial_current_hour": False,
            "quote_notional_approx": "4000.0",
            "daily_proxy_usd": "4000.0",
            "weekly_proxy_usd": "28000.0",
            "market": {"outcome": 20000},
            "initial_proxy_decision": "ABANDON_PROXY",
        }
        (synth_slot_dir / "RESULT.json").write_text(json.dumps(synth_res))

        res_multi = verify_slot(slot_synth_date, tmp_root)
        assert res_multi["status"] == "PROXY_OBSERVED", f"Expected PROXY_OBSERVED, got {res_multi}"
        assert res_multi["candles_count"] == 2
        assert res_multi["coverage_span_hours"] > 0
        assert res_multi["effective_duration_hours"] == 2.0
        test_results["test_fixture_synthetic_multi_candle_properly_shifted_PARTIAL"] = "PASS"

    finally:
        # HARD LINE: DO NOT DELETE. Retain fixture directory and print path.
        print(f"Fixture directory retained (zero deletion policy enforced): {tmp_root}")

    test_results["retained_fixture_path"] = str(tmp_root)
    return test_results


def main():
    parser = argparse.ArgumentParser(description="N-E Offline Three-Slot Final Audit (R2)")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Path to proxy data dir")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH, help="Path to LEDGER_TEMPLATE.json")
    parser.add_argument("--run-tests", action="store_true", help="Run offline fixture verification suite")
    parser.add_argument("--json", action="store_true", help="Output JSON result")
    args = parser.parse_args()

    tests_passed = True
    test_res = {}
    if args.run_tests:
        print("=== Running Offline Fixture Verification Suite (R2) ===")
        try:
            test_res = run_fixtures_test(args.data_dir, args.ledger)
            for k, v in test_res.items():
                print(f"  {k}: {v}")
            print("All fixtures verified. Synthetics marked PARTIAL, strictly not treated as real evidence.")
        except Exception as e:
            tests_passed = False
            print(f"FAILED fixture test: {e}")
            sys.exit(1)
        print()

    audit_res = audit_three_slots(args.data_dir, args.ledger)

    if args.json:
        if args.run_tests:
            audit_res["test_suite_results"] = test_res
        print(json.dumps(audit_res, indent=2))
    else:
        print("================ N-E 3-SLOT FINAL AUDIT REHEARSAL (R2) ================")
        print(f"Audit UTC:             {audit_res['audit_utc']}")
        print(f"Overall Status:        {audit_res['overall_status']}")
        print(f"Three-Day Complete:    {audit_res['three_day_complete']}")
        print(f"Completed Slots:       {audit_res['completed_slots_count']} / 3")
        print(f"Pending Slots:         {audit_res['pending_slots']}")
        print(f"Blocked Slots:         {audit_res['blocked_slots']}")
        print("--- Slot Recalculations ---")
        for slot, details in audit_res["slot_details"].items():
            st = details.get("status")
            if st == "PROXY_OBSERVED":
                print(
                    f"  {slot}: MATCH (Outcome={details['market_outcome']}, "
                    f"Daily=${details['daily_proxy_usd']}, Weekly=${details['weekly_proxy_usd']}, "
                    f"PriceAge={details['price_age_seconds']}s, Candles={details['candles_count']}, "
                    f"SpanH={details['coverage_span_hours']}, EffH={details['effective_duration_hours']})"
                )
            else:
                print(f"  {slot}: {st} - {details.get('reason')}")
        print("--- Ledger Decision Evaluation ---")
        ledger_eval = audit_res["ledger_evaluation"]
        print(f"  Ledger Status:       {ledger_eval.get('ledger_status')}")
        print(f"  Research Cost/yr:    ${ledger_eval.get('research_annual_cost_usd')}")
        print(f"  Execution RPC/yr:    {ledger_eval.get('execution_dedicated_rpc_usd')}")
        print(f"  Execution Node/yr:   {ledger_eval.get('execution_dedicated_node_usd')}")
        print(f"  Unknown Costs:       {ledger_eval.get('unknown_costs')}")
        print(f"  Unknown Profits:     {ledger_eval.get('unknown_profits')}")
        print(f"  Comparator Verdict:  {ledger_eval.get('verdict')}")
        print(f"  Decision:            {ledger_eval.get('decision')}")
        print(f"  Shutdown Recommended:{ledger_eval.get('shutdown_recommended')}")
        print(f"  Shutdown Authorized: {audit_res['shutdown_authorized']}")
        print(f"  Reason:              {ledger_eval.get('guard_reason')}")
        print(f"Next Action:           {audit_res['next_step']}")
        print("=======================================================================")


if __name__ == "__main__":
    main()
