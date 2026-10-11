#!/usr/bin/env python3
"""Index frozen G027 quote/rate candidates offline; do not assert authenticity."""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import pathlib
from collections import Counter, defaultdict

UNKNOWN = "UNKNOWN"
RATE_KEYS = {"exchange_rate", "exchangerate", "converttoassets", "convert_to_assets", "assets_per_share", "shares_per_asset", "share_price", "rate", "apr", "apy", "yield"}
QUOTE_KEYS = {"price", "price_usd", "quote", "quote_price", "bid", "ask", "amount_out", "amountin", "amountout", "mid", "mid_price", "token_price"}
IDENTITY = {
    "base": ("base", "base_asset", "base_token", "token0"),
    "share": ("share", "share_asset", "share_token", "receipt_token"),
    "underlying": ("underlying", "underlying_asset", "underlying_token", "asset"),
    "currency": ("currency", "quote_currency", "denomination"),
    "unit": ("unit", "units", "unit_name"),
    "decimals": ("decimals", "token_decimals", "precision"),
    "direction": ("direction", "side", "input_output", "from_to"),
}
TERMINAL = {"SUCCESS", "HTTP_ERROR", "STOPPED_429", "FAILED"}


def sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def load_helper():
    path = pathlib.Path(__file__).with_name("gen_g024at_quote_intake.py")
    spec = importlib.util.spec_from_file_location("g024at_readonly", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def first(obj, names):
    low = {str(k).lower(): v for k, v in obj.items()} if isinstance(obj, dict) else {}
    for name in names:
        if low.get(name) not in (None, ""):
            return low[name]
    return UNKNOWN


def json_safe(value):
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)


def attempt_key(row):
    return (str(row.get("caller", UNKNOWN)), str(row.get("call_id", UNKNOWN)), str(row.get("started_at_utc", UNKNOWN)))


def parse_rpc_error(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    err = obj.get("error") if isinstance(obj, dict) else None
    if not isinstance(err, dict):
        return None
    return {"code": json_safe(err.get("code", UNKNOWN)), "message": str(err.get("message", UNKNOWN))}


def extract(root, out, max_files=600):
    root, out = pathlib.Path(root), pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    helper = load_helper()
    ledger_path = root / "ledger.jsonl"
    ledger_bytes = ledger_path.read_bytes() if ledger_path.is_file() else b""
    ledger_rows, malformed_ledger_lines = [], []
    for line_no, line in enumerate(ledger_bytes.decode("utf-8", errors="replace").splitlines(), 1):
        try:
            ledger_rows.append((line_no, json.loads(line)))
        except Exception:
            malformed_ledger_lines.append(line_no)
    ledger = [row for _, row in ledger_rows]

    # Only frozen source bodies and root request metadata are in scope. Derived repair outputs/logs are excluded.
    mandatory = [p for p in (ledger_path, root / "dispatch.json", root / "launch.json") if p.is_file()]
    candidates = sorted(
        [p for p in (root / "raw").rglob("*") if p.is_file() and p.suffix.lower() in {".json", ".csv", ".raw", ".bin"}]
        + [p for p in root.iterdir() if p.is_file() and p.name.startswith("samples_24p") and p.suffix.lower() in {".json", ".csv"}],
        key=lambda p: str(p),
    )
    mandatory = list(dict.fromkeys(mandatory))
    room = max(0, max_files - len(mandatory))
    scanned = mandatory + [p for p in candidates if p not in mandatory][:room]
    scanned_set = {p.resolve() for p in scanned}
    unscanned = [p for p in candidates if p.resolve() not in scanned_set]
    manifest_inputs, digest_by_path, bytes_by_path = [], {}, {}
    for path in scanned:
        raw = ledger_bytes if path == ledger_path else path.read_bytes()
        digest = sha_bytes(raw)
        digest_by_path[path.resolve()] = digest
        bytes_by_path[path.resolve()] = raw
        manifest_inputs.append({"path": str(path), "sha256": digest, "role": "request_ledger" if path == ledger_path else ("dispatch_or_launch" if path.name in {"dispatch.json", "launch.json"} else "frozen_source_body_or_metadata")})

    groups = defaultdict(list)
    for line_no, row in ledger_rows:
        groups[attempt_key(row)].append((line_no, row))
    calls_by_id = defaultdict(set)
    for caller, call_id, started in groups:
        calls_by_id[(caller, call_id)].add(started)

    basename_paths = defaultdict(set)
    rawpath_attempts = defaultdict(set)
    for key, entries in groups.items():
        for _, row in entries:
            raw = row.get("raw_path")
            if raw:
                path = pathlib.Path(raw)
                basename_paths[path.name].add(str(path.resolve()))
                rawpath_attempts[str(path.resolve())].add(key)
    basename_conflicts = {name for name, paths in basename_paths.items() if len(paths) > 1}

    attempt_records, exclusions, rpc_errors = [], [], []
    attempt_body = defaultdict(list)
    pair_stats = Counter()
    for key, entries in groups.items():
        loc = lambda n: f"ledger.jsonl:{n}"
        pres = [(n, r) for n, r in entries if r.get("status") == "PENDING"]
        posts = [(n, r) for n, r in entries if r.get("status") in TERMINAL]
        intents = {(json.dumps(r.get("method", UNKNOWN), sort_keys=True), json.dumps(r.get("url", UNKNOWN), sort_keys=True), json.dumps(r.get("params", UNKNOWN), sort_keys=True)) for _, r in entries}
        problems = []
        if len(pres) != 1: problems.append("pre_count_not_one")
        if len(posts) != 1: problems.append("terminal_count_not_one")
        if len(intents) != 1: problems.append("request_intent_conflict")
        if malformed_ledger_lines: pair_stats["malformed_ledger_lines"] = len(malformed_ledger_lines)
        if pres and posts:
            pre, post = pres[0][1], posts[0][1]
            if any(pre.get(k) != post.get(k) for k in ("method", "url", "params")):
                problems.append("pre_post_intent_conflict")
        else:
            pre, post = (pres[0][1] if pres else {}), (posts[0][1] if posts else {})
        raw_value = post.get("raw_path")
        raw_path = pathlib.Path(raw_value) if raw_value else None
        if raw_path and raw_path.name in basename_conflicts: problems.append("raw_basename_conflict")
        if raw_path and len(rawpath_attempts[str(raw_path.resolve())]) > 1: problems.append("body_link_ambiguous_multiple_attempts")
        if not raw_path or not raw_path.is_file():
            pair_stats["missing_body"] += 1
            problems.append("missing_body")
        elif raw_path.resolve() not in scanned_set:
            pair_stats["body_not_scanned_budget"] += 1
            problems.append("body_not_scanned_budget")
        expected = post.get("response_sha256")
        observed = digest_by_path.get(raw_path.resolve()) if raw_path and raw_path.resolve() in digest_by_path else None
        sha_status = "MATCH_LEDGER_DECLARED_EXPECTED" if expected and observed and str(expected).lower() == observed.lower() else ("MISMATCH_LEDGER_DECLARED_EXPECTED" if expected and observed else "NO_INDEPENDENT_EXPECTED_SHA")
        if sha_status == "MISMATCH_LEDGER_DECLARED_EXPECTED":
            pair_stats["bad_sha"] += 1
            problems.append("response_sha_mismatch")
        if sha_status == "NO_INDEPENDENT_EXPECTED_SHA" and raw_path and raw_path.is_file() and raw_path.resolve() in scanned_set:
            pair_stats["no_independent_expected_sha"] += 1
            problems.append("no_independent_expected_sha")
        rpc_err = parse_rpc_error(raw_path) if raw_path and raw_path.is_file() and raw_path.resolve() in scanned_set else None
        if rpc_err:
            rpc_errors.append({"attempt_key": list(key), "body_locator": str(raw_path), "ledger_locators": [loc(n) for n, _ in posts], **rpc_err})
            pair_stats["rpc_error_body"] += 1
            if str(rpc_err["code"]) in {"-32029", "-32005"}:
                pair_stats["rpc_rate_limit_error_body"] += 1
            problems.append("rpc_json_error_body")
        if post.get("status_code") == 429 or post.get("status") == "STOPPED_429": pair_stats["http_429"] += 1
        if "timeout" in str(post.get("error", "")).lower(): pair_stats["timeout"] += 1
        if post.get("status") in TERMINAL:
            pair_stats["terminal_attempts"] += 1
            pair_stats["http_request_attempts"] += 1
            if post.get("is_rpc") is True: pair_stats["rpc_terminal_attempts"] += 1
        record = {
            "source": key[0], "call_id": key[1], "started_at_utc": key[2],
            "pre_locator": loc(pres[0][0]) if len(pres) == 1 else UNKNOWN,
            "post_locator": loc(posts[0][0]) if len(posts) == 1 else UNKNOWN,
            "pair_status": "PAIRED" if not problems else "EXCLUDED",
            "exclusions": sorted(set(problems)), "http_status": post.get("status"), "http_status_code": post.get("status_code", UNKNOWN),
            "url_endpoint_intent_only": post.get("url", UNKNOWN), "method": post.get("method", UNKNOWN), "params": json_safe(post.get("params", UNKNOWN)),
            "is_rpc_from_ledger": post.get("is_rpc", UNKNOWN),
            "request_fields_with_ledger_locators": {
                field: {"value": json_safe(post.get(field, UNKNOWN)), "pre_locator": loc(pres[0][0]) if len(pres) == 1 else UNKNOWN, "post_locator": loc(posts[0][0]) if len(posts) == 1 else UNKNOWN}
                for field in ("caller", "call_id", "started_at_utc", "method", "url", "params", "block_scope", "is_rpc", "http_attempt_num", "rpc_attempt_num")
            },
            "response_fields_with_ledger_locators": {
                field: {"value": json_safe(post.get(field, UNKNOWN)), "post_locator": loc(posts[0][0]) if len(posts) == 1 else UNKNOWN}
                for field in ("status", "status_code", "ended_at_utc", "duration_ms", "response_sha256", "raw_path", "error")
            },
            "raw_path": str(raw_path) if raw_path else UNKNOWN, "raw_sha256_observed": observed or UNKNOWN,
            "response_sha256_expected_from_ledger": expected or UNKNOWN, "sha_binding": sha_status,
            "http_started_at_utc": pre.get("started_at_utc", UNKNOWN), "http_ended_at_utc": post.get("ended_at_utc", UNKNOWN),
            "rpc_error": rpc_err or UNKNOWN,
        }
        attempt_records.append(record)
        if raw_path:
            attempt_body[raw_path.resolve()].append(record)
        if problems: exclusions.append(record)

    cells, parse_errors, file_records = [], [], {}
    for path in scanned:
        if path == ledger_path or path.name in {"dispatch.json", "launch.json"}:
            continue
        if path.suffix.lower() not in {".json", ".csv", ".raw", ".bin"}:
            continue
        try:
            decoded, err = helper.load_cells(path)
        except Exception as exc:
            decoded, err = [], "parse_error:" + type(exc).__name__
        file_records[str(path)] = {"sha256": digest_by_path[path.resolve()], "parse_error": err or UNKNOWN, "cell_count": len(decoded)}
        if err:
            parse_errors.append({"raw_path": str(path), "error": err})
            continue
        linked_attempts = attempt_body.get(path.resolve(), [])
        for parts, value, locator in decoded:
            if not isinstance(value, dict):
                continue
            keys = {str(k).lower() for k, v in value.items() if not isinstance(v, (dict, list))}
            kinds = (["quote-like"] if keys & QUOTE_KEYS else []) + (["protocol-rate-like"] if keys & RATE_KEYS else [])
            if not kinds:
                continue
            source = first(value, ("source", "venue", "provider", "exchange", "kind", "quote_type"))
            timestamps = {name: first(value, names) for name, names in {
                "source_timestamp": ("timestamp", "time", "datetime", "observed_at"),
                "exchange_event": ("exchange_timestamp", "event_timestamp", "trade_time"),
                "block": ("block_timestamp", "block_time", "block_number"),
                "collector_receive": ("received_at", "collector_timestamp", "ingested_at"),
            }.items()}
            time_names = {
                "source_timestamp": ("timestamp", "time", "datetime", "observed_at"),
                "exchange_event": ("exchange_timestamp", "event_timestamp", "trade_time"),
                "block": ("block_timestamp", "block_time", "block_number"),
                "collector_receive": ("received_at", "collector_timestamp", "ingested_at"),
            }
            lower_fields = {str(k).lower(): k for k in value}
            time_locators = {}
            for time_name, aliases in time_names.items():
                actual = next((lower_fields[a] for a in aliases if a in lower_fields), None)
                if actual is None:
                    time_locators[time_name] = UNKNOWN
                elif locator.get("locator_type") == "csv_row_columns":
                    time_locators[time_name] = {"locator_type": "csv_cell", "row_number": locator["row_number"], "header": str(actual)}
                else:
                    time_locators[time_name] = {"locator_type": "json_pointer", "json_pointer": helper.pointer(list(parts) + [actual])}
            attempt = linked_attempts[0] if len(linked_attempts) == 1 else None
            if attempt:
                timestamps["http_request_started_at_utc"] = attempt["http_started_at_utc"]
                timestamps["http_request_ended_at_utc"] = attempt["http_ended_at_utc"]
                time_locators["http_request_started_at_utc"] = attempt["pre_locator"]
                time_locators["http_request_ended_at_utc"] = attempt["post_locator"]
            else:
                timestamps["http_request_started_at_utc"] = UNKNOWN
                timestamps["http_request_ended_at_utc"] = UNKNOWN
                time_locators["http_request_started_at_utc"] = UNKNOWN
                time_locators["http_request_ended_at_utc"] = UNKNOWN
            identity = {name: first(value, names) for name, names in IDENTITY.items()}
            cell = {
                "raw_path": str(path), "raw_sha256": digest_by_path[path.resolve()],
                "locator": locator, "original_value": value, "candidate_kinds": kinds,
                "asset_token_hint": first(value, ("token", "asset", "symbol", "token_address")),
                "identity_hints": identity, "source_marker": source,
                "source_marker_class": helper.source_marker_class(source),
                "currency": identity["currency"], "unit": identity["unit"], "decimals": identity["decimals"],
                "direction_or_input_output_hint": identity["direction"], "times": timestamps,
                "time_field_locators": time_locators, "time_units_status": UNKNOWN,
                "clock_sync_status": UNKNOWN, "actual_quote": UNKNOWN, "actual_rate": UNKNOWN,
                "share_underlying_relation": UNKNOWN, "currency_fx_status": UNKNOWN, "units_status": UNKNOWN,
                "cell_trust": "LEDGER_SHA_BOUND_RESPONSE" if attempt and attempt["pair_status"] == "PAIRED" else ("UNKNOWN_QUARANTINE" if linked_attempts else "UNBOUND_NOT_TRUSTED"),
                "quarantine_reasons": attempt["exclusions"] if attempt else (["multiple_attempt_links"] if linked_attempts else ["no_unique_ledger_binding"]),
                "request_binding": attempt or ([r["attempt_key"] if "attempt_key" in r else {"source": r["source"], "call_id": r["call_id"], "started_at_utc": r["started_at_utc"], "exclusions": r["exclusions"]} for r in linked_attempts] or UNKNOWN),
            }
            cells.append(cell)

    # Request metadata are read as inputs and their presence/counts remain separate from HTTP attempts.
    dispatch_records = {}
    for name in ("dispatch.json", "launch.json"):
        p = root / name
        if p.is_file():
            try:
                obj = json.loads(bytes_by_path[p.resolve()].decode("utf-8"))
                dispatch_records[name] = {"locator": name, "field_names": sorted(obj) if isinstance(obj, dict) else UNKNOWN, "request_count_in_metadata": UNKNOWN}
            except Exception as exc:
                dispatch_records[name] = {"locator": name, "parse_error": type(exc).__name__}

    paired = sum(r["pair_status"] == "PAIRED" for r in attempt_records)
    status_counts = Counter(str(r.get("status", UNKNOWN)) for r in ledger)
    summary = {
        "input_root": str(root), "file_budget_includes_ledger_dispatch_launch_and_bodies": max_files,
        "eligible_body_and_metadata_files": len(candidates) + len(mandatory), "scanned_input_files": len(scanned),
        "not_scanned_count": len(unscanned), "not_scanned_paths": [{"path": str(p), "status": "NOT_SCANNED"} for p in unscanned],
        "ledger_rows": len(ledger), "malformed_ledger_line_count": len(malformed_ledger_lines),
        "ledger_row_locators": {"ledger": "ledger.jsonl", "line_numbering": "1-based"},
        "dispatch_metadata_files_observed": len(dispatch_records), "dispatch_record_count_in_metadata": UNKNOWN, "dispatch_locators": sorted(dispatch_records),
        "dispatch_attempts_observed_in_ledger": len(groups), "prepost_attempt_count": len(groups), "response_attempt_count": pair_stats["terminal_attempts"], "paired_attempt_count": paired,
        "excluded_attempt_count": len(exclusions), "unique_call_id_count_within_caller": len(calls_by_id),
        "restart_reused_call_id_count": sum(len(starts) > 1 for starts in calls_by_id.values()),
        "http_request_attempts": pair_stats["http_request_attempts"], "rpc_terminal_attempts": pair_stats["rpc_terminal_attempts"],
        "terminal_attempts": pair_stats["terminal_attempts"], "row_status_counts": dict(status_counts),
        "body_available_attempts": sum(bool(r.get("raw_path") != UNKNOWN and pathlib.Path(r["raw_path"]).is_file()) for r in attempt_records),
        "ledger_declared_expected_sha_match_attempts": sum(r["sha_binding"] == "MATCH_LEDGER_DECLARED_EXPECTED" for r in attempt_records),
        "pairing_exclusions_and_errors": dict(pair_stats),
    }
    duration = sorted((r["started_at_utc"], (r.get("http_ended_at_utc") or "")) for r in attempt_records if r["started_at_utc"] != UNKNOWN)
    errors = []
    for rec in rpc_errors:
        errors.append({**rec, "kind": "RPC_JSON_ERROR_BODY"})
    for rec in attempt_records:
        if rec["http_status_code"] == 429 or rec["http_status"] == "STOPPED_429":
            errors.append({"kind": "HTTP_429", "ledger_locator": rec["post_locator"], "endpoint_intent": rec["url_endpoint_intent_only"], "status_code": rec["http_status_code"]})
    gaps = {
        "summary": summary, "coverage_claim": "Observed frozen evidence only; no continuity, authenticity, or economic conclusion.",
        "first_and_last_observed_http_request_utc": {"first": duration[0][0] if duration else UNKNOWN, "last": duration[-1][1] if duration else UNKNOWN},
        "errors_by_original_locator": errors, "parse_errors": parse_errors,
        "global_gaps": [
            "observed body SHA is not independent verification when no expected original SHA is present",
            "HTTP success does not override a JSON-RPC error body; endpoint URL proves request intent only, not an actual DEX quote",
            "ABI/params binding is required before exchangeRate or convertToAssets can be an actual rate; missing params are UNKNOWN",
            "base, share, and underlying identities are separate; weETH/eETH equivalence remains UNKNOWN absent direct evidence",
            "currency, unit, decimals, direction, FX, and clock synchronization are UNKNOWN when original evidence does not bind them",
            "two observed points do not establish continuous duration or 24-hour/7-day coverage",
            "no net spread, USD comparison without FX, funding threshold, or G015 status is inferred",
        ],
    }
    (out / "quote_rate_cells.json").write_text(json.dumps(cells, indent=2, ensure_ascii=False) + "\n")
    fields = ["raw_path", "raw_sha256", "locator", "original_value", "candidate_kinds", "asset_token_hint", "identity_hints", "source_marker", "source_marker_class", "currency", "unit", "decimals", "direction_or_input_output_hint", "times", "time_field_locators", "time_units_status", "clock_sync_status", "actual_quote", "actual_rate", "share_underlying_relation", "currency_fx_status", "units_status", "cell_trust", "quarantine_reasons", "request_binding"]
    with (out / "quote_rate_cells.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for cell in cells:
            writer.writerow({k: json.dumps(cell[k], ensure_ascii=False) if isinstance(cell[k], (dict, list)) else cell[k] for k in fields})
    ledger_index = {"summary": summary, "attempts": attempt_records, "excluded_attempts": exclusions, "dispatch_and_launch": dispatch_records, "source_files": file_records, "rpc_error_bodies": rpc_errors}
    (out / "ledger_index.json").write_text(json.dumps(ledger_index, indent=2, ensure_ascii=False) + "\n")
    (out / "coverage_and_unit_gaps.json").write_text(json.dumps(gaps, indent=2, ensure_ascii=False) + "\n")
    output_names = ["quote_rate_cells.json", "quote_rate_cells.csv", "ledger_index.json", "coverage_and_unit_gaps.json"]
    manifest = {"inputs": manifest_inputs, "unscanned_count": len(unscanned), "unscanned_paths": [{"path": str(p), "status": "NOT_SCANNED"} for p in unscanned], "outputs": {n: sha_bytes((out / n).read_bytes()) for n in output_names}}
    (out / "sha256_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    sample_cells = [{"raw_path": c["raw_path"], "raw_sha256": c["raw_sha256"], "locator": c["locator"], "value": c["original_value"], "currency": c["currency"], "unit": c["unit"], "times": c["times"]} for c in cells if c["cell_trust"] == "LEDGER_SHA_BOUND_RESPONSE"][:2]
    print(json.dumps({"scanned_input_files": len(scanned), "not_scanned": len(unscanned), "ledger_rows": len(ledger), "dispatch_attempts_observed_in_ledger": summary["dispatch_attempts_observed_in_ledger"], "response_attempt_count": summary["response_attempt_count"], "prepost_attempts": len(groups), "paired": paired, "excluded": len(exclusions), "unique_call_ids": len(calls_by_id), "reused_call_ids": summary["restart_reused_call_id_count"], "http_request_attempts": summary["http_request_attempts"], "rpc_terminal_attempts": summary["rpc_terminal_attempts"], "body_available": summary["body_available_attempts"], "ledger_declared_expected_sha_matches": summary["ledger_declared_expected_sha_match_attempts"], "cells": len(cells), "sample_original_cells": sample_cells, "outputs": {n: sha_bytes((out / n).read_bytes()) for n in output_names}}, ensure_ascii=False))
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-files", type=int, default=600)
    args = parser.parse_args()
    extract(args.input, args.out, args.max_files)


if __name__ == "__main__":
    main()
