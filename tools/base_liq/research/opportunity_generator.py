#!/usr/bin/env python3
"""Offline C112 opportunity template builder; reads files only and never connects to RPC."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from research.schema_validation import (REQUIRED_OBSERVER_FIELDS, SchemaValidationError,
    observer_issues, read_registry, read_validated_jsonl, route_quote_issues)
from collateral_policy import (is_explicit_issuer_proxy_allowlisted, pausable_allowed,
                               upgradeable_proxy_allowed)

BORROW_WHITELIST = {"usdc", "weth", "eurc", "cbbtc"}
ALLOWED_ORACLES = {"chainlink", "morpho_official_adapter", "morpho_chainlink_v2"}
HARD_FALSE_FLAGS = (
    "fee_on_transfer", "rebasing", "transfer_hooks"
)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return read_validated_jsonl(path, observer_issues)


def _key(row: dict[str, Any]) -> tuple[str, str]:
    return str(row.get("market_id", "")).lower(), str(row.get("borrower", "")).lower()


def _positive(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be finite and positive")
    return number


def _optional_positive(value: Any, label: str) -> float | None:
    if value is None:
        return None
    return _positive(value, label)


def _registry_markets(registry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    markets = registry.get("markets")
    if not isinstance(markets, list):
        raise ValueError("registry.markets must be a list")
    result: dict[str, dict[str, Any]] = {}
    for row in markets:
        market_id = str(row.get("market_id", "")).lower()
        if not market_id or market_id in result:
            raise ValueError("registry market_id missing or duplicated")
        result[market_id] = row
    return result


def _policy_result(registry_row: dict[str, Any], params: dict[str, Any]) -> tuple[bool, list[str]]:
    policy = registry_row.get("collateral_policy") or {}
    reasons: list[str] = []
    if registry_row.get("review_status") != "approved":
        reasons.append("collateral registry has not passed manual review")
    if registry_row.get("s1_eligible") is not True:
        reasons.append("market registry S1 eligibility has not been manually enabled")
    if policy.get("verified_contract") is not True:
        reasons.append("collateral contract verification is not confirmed")
    for flag in HARD_FALSE_FLAGS:
        if policy.get(flag) is not False:
            reasons.append(f"collateral hard-filter evidence missing or rejected: {flag}")
    collateral_address = (registry_row.get("market_params") or {}).get("collateral_token")
    if not upgradeable_proxy_allowed(policy, collateral_address):
        reasons.append("upgradeable collateral proxy is not on the explicit issuer address allowlist")
    if not pausable_allowed(policy, collateral_address):
        reasons.append("pausable_or_blacklist evidence is not allowed for this collateral address")
    oracle = str(policy.get("oracle_type", "")).lower()
    observed_oracle_type = str(params.get("oracle_type", oracle)).lower()
    if oracle not in ALLOWED_ORACLES or oracle != observed_oracle_type:
        reasons.append("oracle must be Chainlink, Morpho official adapter, or morpho_chainlink_v2")
    return not reasons, reasons


def _registry_params_match(reviewed: Any, quoted: dict[str, Any]) -> bool:
    if not isinstance(reviewed, dict) or not reviewed:
        return False
    keys = ("loan_token", "loan_token_symbol", "collateral_token", "oracle", "irm", "lltv")
    return all(str(reviewed.get(key, "")).lower() == str(quoted.get(key, "")).lower()
               for key in keys)


def build_templates(
    positions: list[dict[str, Any]],
    quotes: list[dict[str, Any]],
    registry: dict[str, Any],
    max_quote_age_blocks: int = 2,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Join observer positions, per-position route quotes, and market registry rows.

    Route snapshots may be market-level (one whole collateral-token reference amount) or
    position-level. S1 economics remain fail-closed unless repay/depth/profit/price values
    are present for the exact candidate.
    """
    if max_quote_age_blocks < 0:
        raise ValueError("max_quote_age_blocks must be non-negative")
    markets = _registry_markets(registry)
    quote_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    quote_by_market: dict[str, dict[str, Any]] = {}
    for quote in quotes:
        market_id, borrower = _key(quote)
        if not market_id:
            raise ValueError("route quote has missing market_id")
        if borrower:
            ident = (market_id, borrower)
            previous = quote_by_key.get(ident)
            if previous is None or int(quote.get("quote_block", -1)) >= int(previous.get("quote_block", -1)):
                quote_by_key[ident] = quote
        else:
            previous = quote_by_market.get(market_id)
            if previous is None or int(quote.get("quote_block", -1)) >= int(previous.get("quote_block", -1)):
                quote_by_market[market_id] = quote

    output: list[dict[str, Any]] = []
    counts = {"positions": len(positions), "emitted": 0, "missing_registry": 0,
              "missing_quote": 0, "filtered": 0, "censored_skipped": 0,
              "s0_only_pending_review": 0, "s0_reference_only": 0}
    seen: set[tuple[str, str]] = set()
    for position in positions:
        if position.get("b0_censored") is True:
            counts["censored_skipped"] += 1
            continue
        ident = _key(position)
        if not all(ident) or ident in seen:
            counts["filtered"] += 1
            continue
        seen.add(ident)
        registry_row = markets.get(ident[0])
        if registry_row is None:
            counts["missing_registry"] += 1
            continue
        if registry_row.get("s0_shadow_allowed") is not True:
            counts["filtered"] += 1
            continue
        quote = quote_by_key.get(ident) or quote_by_market.get(ident[0])
        if quote is None:
            counts["missing_quote"] += 1
            continue

        params = quote.get("market_params") or registry_row.get("market_params") or {}
        route = quote.get("route")
        if not isinstance(params, dict) or not isinstance(route, list) or not route:
            counts["filtered"] += 1
            continue
        symbol = str(params.get("loan_token_symbol", "")).lower()
        if symbol not in BORROW_WHITELIST:
            counts["filtered"] += 1
            continue
        reasons: list[str] = []
        repay_usd = _optional_positive(quote.get("repay_usd", position.get("repay_usd")), "repay_usd")
        depth_usd = _optional_positive(quote.get("route_depth_usd", position.get("route_depth_usd")), "route_depth_usd")
        profit_usd = _optional_positive(quote.get("est_profit_usd", position.get("est_profit_usd")), "est_profit_usd")
        loan_usd = _optional_positive(quote.get("loan_token_usd", position.get("loan_token_usd")), "loan_token_usd")
        tier = str((registry_row.get("collateral_policy") or {}).get("tier", "secondary")).lower()
        cap = 500.0 if tier == "mainstream" else 200.0
        if repay_usd is not None and repay_usd > cap:
            counts["filtered"] += 1
            continue
        if depth_usd is not None and repay_usd is not None and depth_usd + 1e-9 < 2 * repay_usd:
            counts["filtered"] += 1
            continue
        if repay_usd is None: reasons.append("candidate repay USD is unavailable")
        if depth_usd is None: reasons.append("exact candidate route depth USD is unavailable")
        if profit_usd is None: reasons.append("candidate expected profit USD is unavailable")
        if loan_usd is None: reasons.append("loan-token USD price is unavailable")
        quote_block = int(quote.get("quote_block", -1))
        head_block = int(quote.get("head_block", quote_block))
        if quote_block < 0 or head_block < quote_block or head_block - quote_block > max_quote_age_blocks:
            counts["filtered"] += 1
            continue
        collateral_policy = registry_row.get("collateral_policy") or {}
        # An affirmative hard-filter violation blocks even shadow output. Unknown evidence
        # remains shadow-visible while S1 is closed until the human-reviewed registry is complete.
        collateral_address = (registry_row.get("market_params") or {}).get("collateral_token")
        if (any(collateral_policy.get(flag) is True for flag in HARD_FALSE_FLAGS)
                or (collateral_policy.get("upgradeable_proxy") is True
                    and not is_explicit_issuer_proxy_allowlisted(collateral_address))
                or (collateral_policy.get("pausable_or_blacklist") is True
                    and not pausable_allowed(collateral_policy, collateral_address))):
            counts["filtered"] += 1
            continue
        # JSON null means "not yet reviewed" (unknown), not the string "none": only a known,
        # non-allowed oracle type filters the candidate here (G3b fix; was str(None) -> "none").
        oracle_type = collateral_policy.get("oracle_type")
        known_oracle = "" if oracle_type is None else str(oracle_type).lower()
        if known_oracle and known_oracle not in ALLOWED_ORACLES:
            counts["filtered"] += 1
            continue
        s1_ok, registry_reasons = _policy_result(registry_row, params)
        reasons.extend(registry_reasons)
        if registry_row.get("review_status") == "approved" and not _registry_params_match(
                registry_row.get("market_params"), params):
            s1_ok = False
            reasons.append("quoted market parameters do not match manually reviewed registry")
        if not s1_ok:
            counts["s0_only_pending_review"] += 1
        result = dict(quote)
        seized_assets_value = position.get("seized_assets_raw", position.get("seized_assets",
            quote.get("seized_assets", quote.get("amount_in_raw"))))
        if seized_assets_value is None:
            s1_ok = False
            reasons.append("seized collateral amount is unavailable")
        if any(value is None for value in (repay_usd, depth_usd, profit_usd, loan_usd)):
            s1_ok = False
        s0_envelope_fields = ("signal", "nonce", "to", "data", "gas", "max_fee_per_gas",
                              "max_priority_fee_per_gas", "base_fee_per_gas")
        s0_signable = all(key in quote for key in s0_envelope_fields)
        if quote.get("amount_in_scope", "").startswith("one whole collateral token reference"):
            s0_signable = False
            counts["s0_reference_only"] += 1
        result.update({
            "market_id": ident[0], "borrower": ident[1],
            "market_params": params, "route": route,
            "collateral_policy": collateral_policy,
            "repay_usd": repay_usd, "route_depth_usd": depth_usd,
            "est_profit_usd": profit_usd, "loan_token_usd": loan_usd,
            "seized_assets": int(seized_assets_value) if seized_assets_value is not None else None,
            "observer_position": position,
            "registry_review_status": registry_row.get("review_status", "pending"),
            "s0_eligible": True,
            "s0_signable": s0_signable,
            "s1_eligible": s1_ok,
            "s1_rejection_reasons": reasons,
            "template_only": True,
        })
        output.append(result)
    counts["emitted"] = len(output)
    counts["s1_eligible"] = sum(1 for row in output if row["s1_eligible"])
    return output, counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--positions", type=Path, required=True)
    parser.add_argument("--quotes", type=Path, required=True)
    parser.add_argument("--registry", type=Path, default=Path(__file__).with_name("collateral_registry.initial.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-quote-age-blocks", type=int, default=2)
    args = parser.parse_args()
    try:
        positions = read_jsonl(args.positions)
        quotes = read_validated_jsonl(args.quotes, route_quote_issues)
        registry = read_registry(args.registry)
        rows, counts = build_templates(positions, quotes, registry, args.max_quote_age_blocks)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        print(json.dumps({"status": "complete", **counts, "output": str(args.output),
                          "registry_s1_ready": registry.get("review_status") == "approved",
                          "network_access": False}, sort_keys=True))
        return 0
    except SchemaValidationError as exc:
        print(json.dumps({"status": "stopped_schema_validation", "reason": str(exc),
                          "network_access": False}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
