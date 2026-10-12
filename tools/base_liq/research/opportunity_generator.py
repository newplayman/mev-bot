#!/usr/bin/env python3
"""Offline C112 opportunity template builder; reads files only and never connects to RPC."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

BORROW_WHITELIST = {"usdc", "weth", "eurc", "cbbtc"}
ALLOWED_ORACLES = {"chainlink", "morpho_official_adapter"}
HARD_FALSE_FLAGS = (
    "fee_on_transfer", "rebasing", "pausable_or_blacklist", "upgradeable_proxy", "transfer_hooks"
)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no}: expected JSON object")
            rows.append(row)
    return rows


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
    oracle = str(policy.get("oracle_type", "")).lower()
    observed_oracle_type = str(params.get("oracle_type", oracle)).lower()
    if oracle not in ALLOWED_ORACLES or oracle != observed_oracle_type:
        reasons.append("oracle must be confirmed as Chainlink or Morpho official adapter")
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

    Quote rows contain market_params, route, quote_block, repay/seized amounts, and USD
    metrics. Any feed-specific signal or tx-envelope keys in a quote are copied through.
    """
    if max_quote_age_blocks < 0:
        raise ValueError("max_quote_age_blocks must be non-negative")
    markets = _registry_markets(registry)
    quote_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for quote in quotes:
        ident = _key(quote)
        if not all(ident) or ident in quote_by_key:
            raise ValueError("route quote has missing or duplicate (market_id, borrower)")
        quote_by_key[ident] = quote

    output: list[dict[str, Any]] = []
    counts = {"positions": len(positions), "emitted": 0, "missing_registry": 0,
              "missing_quote": 0, "filtered": 0, "s0_only_pending_review": 0}
    seen: set[tuple[str, str]] = set()
    for position in positions:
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
        quote = quote_by_key.get(ident)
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
        repay_usd = _positive(quote.get("repay_usd"), "repay_usd")
        depth_usd = _positive(quote.get("route_depth_usd"), "route_depth_usd")
        profit_usd = _positive(quote.get("est_profit_usd"), "est_profit_usd")
        loan_usd = _positive(quote.get("loan_token_usd"), "loan_token_usd")
        tier = str((registry_row.get("collateral_policy") or {}).get("tier", "secondary")).lower()
        cap = 500.0 if tier == "mainstream" else 200.0
        if repay_usd > cap or depth_usd + 1e-9 < 2 * repay_usd:
            counts["filtered"] += 1
            continue
        quote_block = int(quote.get("quote_block", -1))
        head_block = int(quote.get("head_block", quote_block))
        if quote_block < 0 or head_block < quote_block or head_block - quote_block > max_quote_age_blocks:
            counts["filtered"] += 1
            continue
        collateral_policy = registry_row.get("collateral_policy") or {}
        # An affirmative hard-filter violation blocks even shadow output. Unknown evidence
        # remains shadow-visible while S1 is closed until the human-reviewed registry is complete.
        if any(collateral_policy.get(flag) is True for flag in HARD_FALSE_FLAGS):
            counts["filtered"] += 1
            continue
        known_oracle = str(collateral_policy.get("oracle_type", "")).lower()
        if known_oracle and known_oracle not in ALLOWED_ORACLES:
            counts["filtered"] += 1
            continue
        s1_ok, reasons = _policy_result(registry_row, params)
        if registry_row.get("review_status") == "approved" and not _registry_params_match(
                registry_row.get("market_params"), params):
            s1_ok = False
            reasons.append("quoted market parameters do not match manually reviewed registry")
        if not s1_ok:
            counts["s0_only_pending_review"] += 1
        result = dict(quote)
        result.update({
            "market_id": ident[0], "borrower": ident[1],
            "market_params": params, "route": route,
            "collateral_policy": collateral_policy,
            "repay_usd": repay_usd, "route_depth_usd": depth_usd,
            "est_profit_usd": profit_usd, "loan_token_usd": loan_usd,
            "seized_assets": int(quote["seized_assets"]),
            "observer_position": position,
            "registry_review_status": registry_row.get("review_status", "pending"),
            "s0_eligible": True,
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
    positions = read_jsonl(args.positions)
    quotes = read_jsonl(args.quotes)
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    rows, counts = build_templates(positions, quotes, registry, args.max_quote_age_blocks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    print(json.dumps({"status": "complete", **counts, "output": str(args.output),
                      "registry_s1_ready": registry.get("review_status") == "approved",
                      "network_access": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
