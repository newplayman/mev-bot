"""Fail-closed schema assertions for C112 observer, quote and registry inputs."""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MARKET_ID_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
RAW_UINT_RE = re.compile(r"^[0-9]+$")

REQUIRED_OBSERVER_FIELDS = frozenset({
    "market_id", "borrower", "first_liq_block_B0", "block_timestamp", "hf_at_b0",
    "borrow_assets_raw", "max_borrow_raw", "b0_censored",
})
REQUIRED_ROUTE_QUOTE_FIELDS = frozenset({
    "market_id", "quote_block", "head_block", "quoted_at_utc", "market_params",
    "quote_status", "route", "amount_in_raw", "amount_in_scope", "amount_out_raw",
    "best_venue", "best_pools", "candidate_quotes", "slipstream_verified",
})
REQUIRED_REGISTRY_FIELDS = frozenset({
    "market_id", "market_params", "collateral_policy", "review_status",
    "s0_shadow_allowed", "s1_eligible", "quote_amount_raw", "quote_amount_source",
    "review_evidence",
})
REQUIRED_REGISTRY_ROOT_FIELDS = frozenset({
    "chain_id", "generated_at_utc", "heartbeat_markets_tracked", "markets",
    "review_status", "runtime_dir", "runtime_market_count", "schema_version",
})
REQUIRED_MARKET_PARAMS = frozenset({
    "loan_token", "collateral_token", "oracle", "irm", "lltv",
    "loan_token_symbol", "loan_token_decimals", "collateral_token_symbol", "collateral_token_decimals",
})
REQUIRED_COLLATERAL_POLICY = frozenset({
    "verified_contract", "fee_on_transfer", "rebasing", "pausable_or_blacklist",
    "upgradeable_proxy", "transfer_hooks", "oracle_type", "tier",
})
REQUIRED_S0_CANDIDATE_FIELDS = frozenset({
    "market_id", "borrower", "signal_block", "signal_fb_index", "nonce", "to", "data",
    "gas", "max_fee_per_gas", "max_priority_fee_per_gas", "base_fee_per_gas",
})


class SchemaValidationError(ValueError):
    pass


def _base_issues(row: Any, required: frozenset[str]) -> list[str]:
    if not isinstance(row, dict):
        return ["row must be an object"]
    return [f"missing field {name}" for name in sorted(required - row.keys())]


def _market_params_issues(params: Any, prefix: str = "market_params") -> list[str]:
    issues = _base_issues(params, REQUIRED_MARKET_PARAMS)
    if not isinstance(params, dict):
        return [f"{prefix}: {issue}" for issue in issues]
    issues = [f"{prefix}.{issue.removeprefix('missing field ')}" for issue in issues]
    for key in ("loan_token", "collateral_token", "oracle", "irm"):
        value = params.get(key)
        if value is not None and (not isinstance(value, str) or not ADDRESS_RE.fullmatch(value)):
            issues.append(f"{prefix}.{key} must be a 20-byte address string")
    if not isinstance(params.get("lltv"), int) or isinstance(params.get("lltv"), bool) or params.get("lltv", 0) <= 0:
        issues.append(f"{prefix}.lltv must be a positive integer")
    for key in ("loan_token_symbol", "collateral_token_symbol"):
        if not isinstance(params.get(key), str) or not params.get(key):
            issues.append(f"{prefix}.{key} must be a non-empty string")
    for key in ("loan_token_decimals", "collateral_token_decimals"):
        value = params.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 36:
            issues.append(f"{prefix}.{key} must be an integer in [0, 36]")
    return issues


def observer_issues(row: Any) -> list[str]:
    issues = _base_issues(row, REQUIRED_OBSERVER_FIELDS)
    if not isinstance(row, dict):
        return issues
    market_id, borrower = row.get("market_id"), row.get("borrower")
    if not isinstance(market_id, str) or not MARKET_ID_RE.fullmatch(market_id):
        issues.append("market_id must be a 32-byte hex id")
    if not isinstance(borrower, str) or not ADDRESS_RE.fullmatch(borrower):
        issues.append("borrower must be a 20-byte address string")
    for key in ("first_liq_block_B0", "block_timestamp"):
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            issues.append(f"{key} must be a positive integer")
    hf = row.get("hf_at_b0")
    if not isinstance(hf, (int, float)) or isinstance(hf, bool) or not math.isfinite(float(hf)) or hf < 0:
        issues.append("hf_at_b0 must be a finite non-negative number")
    for key in ("borrow_assets_raw", "max_borrow_raw"):
        if not isinstance(row.get(key), str) or not RAW_UINT_RE.fullmatch(row.get(key, "")):
            issues.append(f"{key} must be a decimal integer string")
    if not isinstance(row.get("b0_censored"), bool):
        issues.append("b0_censored must be a boolean")
    return issues


def route_quote_issues(row: Any) -> list[str]:
    issues = _base_issues(row, REQUIRED_ROUTE_QUOTE_FIELDS)
    if not isinstance(row, dict):
        return issues
    market_id = row.get("market_id")
    if not isinstance(market_id, str) or not MARKET_ID_RE.fullmatch(market_id):
        issues.append("market_id must be a 32-byte hex id")
    for key in ("quote_block", "head_block"):
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            issues.append(f"{key} must be a non-negative integer")
    if not isinstance(row.get("quoted_at_utc"), str) or not row.get("quoted_at_utc"):
        issues.append("quoted_at_utc must be a non-empty string")
    issues.extend(_market_params_issues(row.get("market_params")))
    status = row.get("quote_status")
    if not isinstance(status, str) or status not in {"quoted", "no_route_quote"}:
        issues.append("quote_status must be quoted or no_route_quote")
    amount_in = row.get("amount_in_raw")
    if not isinstance(amount_in, str) or not RAW_UINT_RE.fullmatch(amount_in):
        issues.append("amount_in_raw must be a decimal integer string")
    if not isinstance(row.get("amount_in_scope"), str) or not row.get("amount_in_scope"):
        issues.append("amount_in_scope must be a non-empty string")
    out_amount = row.get("amount_out_raw")
    if status == "quoted" and (not isinstance(out_amount, str) or not RAW_UINT_RE.fullmatch(out_amount)):
        issues.append("amount_out_raw must be a decimal integer string when quoted")
    if status == "no_route_quote" and out_amount is not None:
        issues.append("amount_out_raw must be null without a route")
    route = row.get("route")
    if status == "quoted":
        if not isinstance(route, list) or not route:
            issues.append("route must be a non-empty list when quoted")
        else:
            for index, hop in enumerate(route, 1):
                prefix = f"route[{index}]"
                if not isinstance(hop, dict):
                    issues.append(f"{prefix} must be an object")
                    continue
                for key in ("kind", "pool", "zero_for_one", "min_out"):
                    if key not in hop:
                        issues.append(f"{prefix}.{key} is missing")
                if not isinstance(hop.get("kind"), str) or not hop.get("kind"):
                    issues.append(f"{prefix}.kind must be a non-empty string")
                if not isinstance(hop.get("pool"), str) or not ADDRESS_RE.fullmatch(hop.get("pool", "")):
                    issues.append(f"{prefix}.pool must be an address string")
                if not isinstance(hop.get("zero_for_one"), bool):
                    issues.append(f"{prefix}.zero_for_one must be a boolean")
                if not isinstance(hop.get("min_out"), int) or isinstance(hop.get("min_out"), bool) or hop.get("min_out", 0) <= 0:
                    issues.append(f"{prefix}.min_out must be a positive integer")
    elif route is not None and not isinstance(route, list):
        issues.append("route must be null or a list without a route")
    for key in ("best_pools", "candidate_quotes"):
        if not isinstance(row.get(key), list):
            issues.append(f"{key} must be a list")
    if row.get("best_venue") is not None and not isinstance(row.get("best_venue"), str):
        issues.append("best_venue must be a string or null")
    if not isinstance(row.get("slipstream_verified"), bool):
        issues.append("slipstream_verified must be a boolean")
    return issues


def registry_row_issues(row: Any) -> list[str]:
    issues = _base_issues(row, REQUIRED_REGISTRY_FIELDS)
    if not isinstance(row, dict):
        return issues
    market_id = row.get("market_id")
    if not isinstance(market_id, str) or not MARKET_ID_RE.fullmatch(market_id):
        issues.append("market_id must be a 32-byte hex id")
    issues.extend(_market_params_issues(row.get("market_params")))
    policy = row.get("collateral_policy")
    policy_issues = _base_issues(policy, REQUIRED_COLLATERAL_POLICY)
    if not isinstance(policy, dict):
        issues.extend(f"collateral_policy: {item}" for item in policy_issues)
    else:
        issues.extend(f"collateral_policy.{item.removeprefix('missing field ')}" for item in policy_issues)
        for key in ("verified_contract", "fee_on_transfer", "rebasing", "pausable_or_blacklist",
                    "upgradeable_proxy", "transfer_hooks"):
            if policy.get(key) is not None and not isinstance(policy.get(key), bool):
                issues.append(f"collateral_policy.{key} must be boolean or null")
        for key in ("oracle_type", "tier"):
            if policy.get(key) is not None and not isinstance(policy.get(key), str):
                issues.append(f"collateral_policy.{key} must be string or null")
    if not isinstance(row.get("review_status"), str) or not row.get("review_status"):
        issues.append("review_status must be a non-empty string")
    for key in ("s0_shadow_allowed", "s1_eligible"):
        if not isinstance(row.get(key), bool):
            issues.append(f"{key} must be a boolean")
    quote_amount = row.get("quote_amount_raw")
    if not isinstance(quote_amount, str) or not RAW_UINT_RE.fullmatch(quote_amount):
        issues.append("quote_amount_raw must be a decimal integer string")
    if not isinstance(row.get("quote_amount_source"), str) or not row.get("quote_amount_source"):
        issues.append("quote_amount_source must be a non-empty string")
    if not isinstance(row.get("review_evidence"), dict):
        issues.append("review_evidence must be an object")
    return issues


def s0_candidate_issues(row: Any) -> list[str]:
    issues = _base_issues(row, REQUIRED_S0_CANDIDATE_FIELDS)
    if not isinstance(row, dict):
        return issues
    for key in ("market_id",):
        if not isinstance(row.get(key), str) or not MARKET_ID_RE.fullmatch(row.get(key, "")):
            issues.append(f"{key} must be a 32-byte hex id")
    if not isinstance(row.get("borrower"), str) or not ADDRESS_RE.fullmatch(row.get("borrower", "")):
        issues.append("borrower must be a 20-byte address string")
    for key in ("signal_block", "signal_fb_index", "nonce", "gas", "max_fee_per_gas",
                "max_priority_fee_per_gas", "base_fee_per_gas"):
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            issues.append(f"{key} must be a non-negative integer")
    if not isinstance(row.get("to"), str) or not ADDRESS_RE.fullmatch(row.get("to", "")):
        issues.append("to must be a 20-byte address string")
    data = row.get("data")
    if not isinstance(data, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", data):
        issues.append("data must be a hex byte string")
    return issues


def emit_schema_alert(source: Path | str, line_no: int, issues: list[str], alert_path: Path | None = None) -> None:
    source_path = Path(source)
    destination = alert_path or source_path.with_name(source_path.name + ".schema_alerts.jsonl")
    event = {"kind": "schema_validation_error", "source": str(source_path), "line_no": line_no,
             "issues": issues, "utc": datetime.now(timezone.utc).isoformat()}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
    message = json.dumps(event, ensure_ascii=False, sort_keys=True)
    print(message, file=sys.stderr, flush=True)


def validate_or_alert(row: Any, validator, source: Path | str, line_no: int,
                      alert_path: Path | None = None) -> dict[str, Any]:
    issues = validator(row)
    if issues:
        emit_schema_alert(source, line_no, issues, alert_path)
        raise SchemaValidationError(f"{source}:{line_no}: schema validation failed: {'; '.join(issues)}")
    return row


def read_validated_jsonl(path: Path, validator, *, allow_missing: bool = False) -> list[dict[str, Any]]:
    if not path.is_file():
        if allow_missing:
            return []
        validate_or_alert(None, lambda _row: ["input file is missing"], path, 0)
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                validate_or_alert(None, lambda _row: [f"invalid JSON: {exc.msg}"], path, line_no)
            rows.append(validate_or_alert(row, validator, path, line_no))
    return rows


def read_registry(path: Path) -> dict[str, Any]:
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        validate_or_alert(None, lambda _row: ["registry file is missing"], path, 0)
    except json.JSONDecodeError as exc:
        validate_or_alert(None, lambda _row: [f"invalid registry JSON: {exc.msg}"], path, exc.lineno)
    if not isinstance(registry, dict):
        validate_or_alert(registry, lambda _row: ["registry must be an object"], path, 1)
    missing = sorted(REQUIRED_REGISTRY_ROOT_FIELDS - registry.keys())
    if missing:
        validate_or_alert(registry, lambda _row: [f"missing field {key}" for key in missing], path, 1)
    root_issues = []
    for key in ("schema_version", "chain_id", "heartbeat_markets_tracked", "runtime_market_count"):
        if not isinstance(registry.get(key), int) or isinstance(registry.get(key), bool):
            root_issues.append(f"{key} must be an integer")
    if not isinstance(registry.get("review_status"), str) or not registry.get("review_status"):
        root_issues.append("review_status must be a non-empty string")
    if not isinstance(registry.get("generated_at_utc"), str) or not registry.get("generated_at_utc"):
        root_issues.append("generated_at_utc must be a non-empty string")
    if not isinstance(registry.get("runtime_dir"), str) or not registry.get("runtime_dir"):
        root_issues.append("runtime_dir must be a non-empty string")
    if not isinstance(registry.get("markets"), list):
        root_issues.append("markets must be a list")
    if root_issues:
        validate_or_alert(registry, lambda _row: root_issues, path, 1)
    seen: set[str] = set()
    for row_no, row in enumerate(registry["markets"], 1):
        validate_or_alert(row, registry_row_issues, path, row_no)
        market_id = row["market_id"].lower()
        if market_id in seen:
            validate_or_alert(row, lambda _row: ["duplicate market_id"], path, row_no)
        seen.add(market_id)
    return registry
