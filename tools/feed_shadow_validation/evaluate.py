#!/usr/bin/env python3
"""Offline evaluator for feed-shadow state predictions.

Input is JSONL with one record per (feed transaction, pool). No RPC or writes
outside the requested output path. A record is eligible for state accuracy
only when both states are present and a real simulation ran. Timing is reported
only for same-clock, full-pipeline pairs.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

FIELDS = {
    "V2": ("reserve0", "reserve1"),
    "V3": ("sqrtPriceX96", "tick", "liquidity"),
    "V4": ("sqrtPriceX96", "tick", "liquidity"),
}
CAUSAL_GATES = ("parent_anchor", "prefix_complete", "environment_complete",
                "chain_id_matches", "l1_context_complete", "arbos_semantics_supported")


def _number(v: Any) -> int | float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return int(v, 0) if v.lower().startswith("0x") else int(v)
        except ValueError:
            return None
    return None


def compare_states(pool_type: str, predicted: Any, actual: Any) -> tuple[bool | None, list[str]]:
    fields = FIELDS.get(str(pool_type).upper())
    if fields is None or not isinstance(predicted, dict) or not isinstance(actual, dict):
        return None, list(fields or ())
    missing = [k for k in fields if k not in predicted or k not in actual]
    if missing:
        return None, missing
    values = []
    for key in fields:
        p, a = _number(predicted[key]), _number(actual[key])
        if p is None or a is None:
            missing.append(key)
        else:
            values.append(p == a)
    if missing:
        return None, sorted(set(missing))
    return all(values), []


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] if lo == hi else ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def event_identity(row: dict[str, Any]) -> str | None:
    tx = row.get("tx_hash", row.get("txHash"))
    pool = row.get("pool_id", row.get("pool_key", row.get("poolKey")))
    if not tx or not pool:
        return None
    block = row.get("block_hash", row.get("blockHash"))
    ordinal = row.get("pool_event_ordinal", row.get("event_ordinal"))
    parts = [str(block).lower() if block else "no-block-hash", str(tx).lower(),
             str(pool).lower(), str(ordinal) if ordinal is not None else "no-event-ordinal"]
    return "|".join(parts)


def _event_fingerprint(row: dict[str, Any]) -> str:
    q = row.get("qualification") if isinstance(row.get("qualification"), dict) else {}
    material = {k: row.get(k) for k in ("pool_type", "simulation_status", "prediction_source",
                "predicted_state", "actual_state", "actual_state_source")}
    material["actual_source"] = q.get("actual_source", row.get("actual_source"))
    material["gates"] = q.get("gates")
    return json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)


def deduplicate_events(records: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    groups: dict[str, dict[str, Any]] = {}
    unkeyed: list[dict[str, Any]] = []
    stats = Counter()
    for row in records:
        key = event_identity(row)
        if key is None:
            copy = dict(row)
            copy["identity_valid"] = False
            copy["identity_conflict"] = False
            copy["identity_error"] = "tx_hash_or_pool_id_missing"
            unkeyed.append(copy)
            stats["identity_missing"] += 1
            continue
        fp = _event_fingerprint(row)
        if key not in groups:
            copy = dict(row)
            copy["unique_event_key"] = key
            copy["identity_valid"] = True
            copy["identity_conflict"] = False
            copy["duplicate_observations"] = 1
            groups[key] = {"row": copy, "fingerprint": fp}
        elif groups[key]["fingerprint"] == fp and not groups[key]["row"]["identity_conflict"]:
            groups[key]["row"]["duplicate_observations"] += 1
            stats["exact_duplicates_removed"] += 1
        else:
            if not groups[key]["row"]["identity_conflict"]:
                stats["conflicting_event_keys"] += 1
            groups[key]["row"]["identity_conflict"] = True
            groups[key]["row"]["identity_conflict_reason"] = "same_event_key_has_conflicting_material_fields"
            groups[key]["row"]["state_match"] = None
            groups[key]["row"]["predicted_state"] = None
            groups[key]["row"]["actual_state"] = None
    unique = list(unkeyed)
    unique.extend(g["row"] for g in groups.values())
    return unique, dict(stats)


def evaluate(records: Iterable[dict[str, Any]], minimum_n: int = 30) -> dict[str, Any]:
    unique_records, dedup_stats = deduplicate_events(records)
    by_type: dict[str, Counter[str]] = defaultdict(Counter)
    timings: dict[str, list[float]] = defaultdict(list)
    timing_unknown: Counter[str] = Counter()
    total = Counter()
    diagnostics = Counter()
    row_results = []
    for row in unique_records:
        typ = str(row.get("pool_type", "UNKNOWN")).upper()
        total[typ] += 1
        simulated = row.get("simulation_status") == "simulated"
        pred, actual = row.get("predicted_state"), row.get("actual_state")
        identity_valid = row.get("identity_valid") is True
        identity_conflict = row.get("identity_conflict") is True
        state_status, missing = compare_states(typ, pred, actual)
        if identity_conflict:
            state_status, missing = None, list(FIELDS.get(typ, ()))
        qualification = row.get("qualification") if isinstance(row.get("qualification"), dict) else {}
        gates = qualification.get("gates") if isinstance(qualification.get("gates"), dict) else {}
        failed_gates = [g for g in CAUSAL_GATES if gates.get(g) is not True]
        actual_source = qualification.get("actual_source", row.get("actual_source"))
        source_ok = actual_source in ("forward_same_host", "replay_causal")
        prediction_source_ok = row.get("prediction_source") == "FEED_REVM_SEQUENTIAL"
        causal_eligible = source_ok and prediction_source_ok and not failed_gates and identity_valid and not identity_conflict
        eligibility_reasons = list(failed_gates)
        if not source_ok:
            eligibility_reasons.append("actual_source_not_causal")
        if not prediction_source_ok:
            eligibility_reasons.append("prediction_source_not_feed_revm_sequential")
        if not identity_valid:
            eligibility_reasons.append("tx_hash_or_pool_id_missing")
        if identity_conflict:
            eligibility_reasons.append("duplicate_event_conflict")
        if state_status is not None and (not causal_eligible or not simulated):
            diagnostics[typ] += 1
        if causal_eligible:
            by_type[typ]["eligible_attempts"] += 1
            if not simulated:
                by_type[typ]["simulation_failed_or_not_run"] += 1
            elif not isinstance(actual, dict):
                by_type[typ]["actual_missing"] += 1
            if not simulated:
                by_type[typ]["state_missing"] += 1
            elif state_status is True:
                by_type[typ]["compared"] += 1
                by_type[typ]["matched"] += 1
            elif state_status is False:
                by_type[typ]["compared"] += 1
                by_type[typ]["mismatched"] += 1
            else:
                by_type[typ]["state_missing"] += 1
        elif not simulated:
            by_type[typ]["not_simulated"] += 1
        if identity_conflict:
            by_type[typ]["identity_conflicts"] += 1
        if not identity_valid:
            by_type[typ]["identity_missing"] += 1

        feed_ns = _number(row.get("feed_recv_mono_ns"))
        done_ns = _number(row.get("prediction_done_mono_ns"))
        log_ns = _number(row.get("actual_log_mono_ns"))
        clock = row.get("clock_domain_id")
        stage_keys = ("decode_started_mono_ns", "decode_done_mono_ns",
                      "maintenance_done_mono_ns", "queue_enter_mono_ns",
                      "simulation_started_mono_ns")
        stage_times = [_number(row.get(k)) for k in stage_keys]
        stages_valid = all(v is not None for v in stage_times)
        if stages_valid:
            pipeline_order = [feed_ns, *stage_times, done_ns]
            stages_valid = all(v is not None for v in pipeline_order) and all(
                pipeline_order[i] <= pipeline_order[i + 1] for i in range(len(pipeline_order) - 1))
        timing_ok = (causal_eligible and actual_source == "forward_same_host" and simulated and row.get("pipeline_components_complete") is True and
                     bool(clock) and row.get("actual_log_clock_domain_id") == clock and
                     feed_ns is not None and done_ns is not None and log_ns is not None and
                     done_ns >= feed_ns and stages_valid)
        if timing_ok:
            timings[typ].append((log_ns - done_ns) / 1e6)
        else:
            timing_unknown[typ] += 1
        row_results.append({"tx_hash": row.get("tx_hash"), "pool_id": row.get("pool_id"),
                            "pool_type": typ, "state_match": state_status,
                            "unique_event_key": row.get("unique_event_key"),
                            "identity_valid": identity_valid,
                            "identity_conflict": identity_conflict,
                            "duplicate_observations": row.get("duplicate_observations", 1),
                            "causal_eligible": causal_eligible,
                            "failed_causal_gates": failed_gates,
                            "eligibility_reasons": eligibility_reasons,
                            "actual_source": actual_source,
                            "prediction_source": row.get("prediction_source"),
                            "claimed_qualified": qualification.get("qualified"),
                            "causal_gates_pass": causal_eligible,
                            "claim_conflicts_with_gates": qualification.get("qualified") is True and not causal_eligible,
                            "qualification_reasons": qualification.get("reasons", []),
                            "diagnostic_match_only": state_status is True and (not causal_eligible or not simulated),
                            "missing_state_fields": missing,
                            "net_lead_ms": (log_ns - done_ns) / 1e6 if timing_ok else None,
                            "feed_to_prediction_ms": (done_ns - feed_ns) / 1e6 if timing_ok else None,
                            "timing_unknown_reason": None if timing_ok else _timing_reason(row)})

    summaries = {}
    all_qualified = True
    for typ in sorted(set(total) | set(by_type)):
        c = by_type[typ]
        eligible_denom, matched = c["eligible_attempts"], c["matched"]
        operational_denom = total[typ]
        operational_rate = matched / operational_denom if operational_denom and c["compared"] else None
        conditional_denom = c["compared"]
        conditional_rate = matched / conditional_denom if conditional_denom else None
        if conditional_denom < minimum_n:
            status = "DEGENERATE"
            all_qualified = False
        elif operational_rate is not None and operational_rate >= .99:
            status = "QUALIFIED"
        else:
            status = "BELOW_THRESHOLD"
            all_qualified = False
        t = timings[typ]
        summaries[typ] = {
            "total_trigger_records": total[typ], "operational_trigger_denominator": operational_denom,
            "causally_eligible_attempt_denominator": eligible_denom,
            "trigger_coverage": eligible_denom / operational_denom if operational_denom else None,
            "matched": matched, "mismatched": c["mismatched"],
            "operational_accuracy": operational_rate,
            "conditional_compared_denominator": conditional_denom,
            "conditional_accuracy": conditional_rate,
            "diagnostic_matches_excluded": diagnostics[typ], "required_operational_accuracy": .99,
            "minimum_denominator": minimum_n, "qualification": status,
            "not_simulated_ineligible": c["not_simulated"],
            "simulation_failed_or_not_run_eligible": c["simulation_failed_or_not_run"],
            "identity_missing": c["identity_missing"], "identity_conflicts": c["identity_conflicts"],
            "actual_missing": c["actual_missing"],
            "state_missing": c["state_missing"],
            "timing_valid_n": len(t), "timing_unknown_n": timing_unknown[typ],
            "timing_status": "DEGENERATE" if len(t) < minimum_n else "COMPUTED",
            "net_lead_ms": {"p50": _quantile(t, .50), "p90": _quantile(t, .90),
                            "p99": _quantile(t, .99), "max": max(t) if t else None},
        }
    verdict = "QUALIFIED" if summaries and all_qualified else "NOT_QUALIFIED_OR_INSUFFICIENT"
    return {"schema": "feed-shadow-evaluation/v1", "verdict": verdict,
            "deduplication": dedup_stats,
            "minimum_denominator": minimum_n, "by_pool_type": summaries,
            "rows": row_results}


def _timing_reason(row: dict[str, Any]) -> str:
    qualification = row.get("qualification") if isinstance(row.get("qualification"), dict) else {}
    if qualification.get("actual_source") != "forward_same_host":
        return "not_forward_same_host_actual_source"
    if row.get("pipeline_components_complete") is not True:
        return "pipeline_components_incomplete"
    if not row.get("clock_domain_id") or row.get("actual_log_clock_domain_id") != row.get("clock_domain_id"):
        return "clock_domain_mismatch_or_missing"
    if any(_number(row.get(k)) is None for k in
           ("feed_recv_mono_ns", "prediction_done_mono_ns", "actual_log_mono_ns")):
        return "monotonic_timestamp_missing"
    if any(_number(row.get(k)) is None for k in
           ("decode_started_mono_ns", "decode_done_mono_ns", "maintenance_done_mono_ns",
            "queue_enter_mono_ns", "simulation_started_mono_ns")):
        return "pipeline_stage_timestamp_missing"
    return "invalid_monotonic_order"


def read_jsonl(path: Path):
    with path.open("r", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{n}: invalid JSONL: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{n}: each line must be an object")
            yield row


def expand_records(records: Iterable[dict[str, Any]]):
    """Flatten block -> tx -> pool rows while inheriting shared evidence fields."""
    for record in records:
        blocks = record.get("block_results")
        if isinstance(blocks, list):
            base = {k: v for k, v in record.items() if k != "block_results"}
            yield from expand_records({**base, **block} for block in blocks if isinstance(block, dict))
            continue
        pools = record.get("pool_rows")
        if isinstance(pools, list):
            base = {k: v for k, v in record.items() if k != "pool_rows"}
            yield from ({**base, **pool} for pool in pools if isinstance(pool, dict))
            continue
        txs = record.get("tx_results")
        if isinstance(txs, list):
            base = {k: v for k, v in record.items() if k != "tx_results"}
            yield from expand_records({**base, **tx} for tx in txs if isinstance(tx, dict))
            continue
        yield record


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--minimum-n", type=int, default=30)
    args = ap.parse_args()
    max_bytes = 256 * 1024 * 1024
    if args.predictions.stat().st_size > max_bytes:
        raise ValueError(f"input size exceeds bounded audit cap of {max_bytes} bytes")
    if args.output.resolve() == args.predictions.resolve():
        raise ValueError("output path must not overwrite prediction input")
    result = evaluate(expand_records(read_jsonl(args.predictions)), args.minimum_n)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "verdict": result["verdict"],
            "pool_types": {k: {"n": v["conditional_compared_denominator"],
                                         "accuracy": v["operational_accuracy"], "status": v["qualification"]}
                                     for k, v in result["by_pool_type"].items()}}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
