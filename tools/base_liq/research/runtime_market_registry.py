#!/usr/bin/env python3
"""Extract all tracked Morpho markets from C112-A runtime snapshots."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MARKET_ID_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

ALIASES = {
    "loan_token": ("loan_token", "loanToken", "loan_asset", "loanAsset"),
    "collateral_token": ("collateral_token", "collateralToken", "collateral_asset", "collateralAsset"),
    "oracle": ("oracle",),
    "irm": ("irm", "interest_rate_model", "interestRateModel"),
    "lltv": ("lltv", "lltv_raw"),
}


def _first(row: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in row:
            return row[name]
    return None


def _params(row: dict[str, Any]) -> dict[str, Any] | None:
    nested = next((row[name] for name in ("market_params", "marketParams", "params")
                   if isinstance(row.get(name), dict)), row)
    result = {key: _first(nested, names) for key, names in ALIASES.items()}
    if not all(result.values()):
        return None
    if not ADDRESS_RE.fullmatch(str(result["loan_token"])) or not ADDRESS_RE.fullmatch(str(result["collateral_token"])):
        return None
    if not ADDRESS_RE.fullmatch(str(result["oracle"])) or not ADDRESS_RE.fullmatch(str(result["irm"])):
        return None
    try:
        result["lltv"] = int(result["lltv"], 0) if isinstance(result["lltv"], str) else int(result["lltv"])
    except (ValueError, TypeError):
        return None
    return result


def extract_markets(value: Any) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    visited: set[int] = set()

    def walk(node: Any, inherited_id: str | None = None) -> None:
        if isinstance(node, dict):
            if id(node) in visited:
                return
            visited.add(id(node))
            raw_id = node.get("market_id", node.get("marketId", node.get("id", inherited_id)))
            market_id = str(raw_id).lower() if isinstance(raw_id, str) and MARKET_ID_RE.fullmatch(raw_id) else inherited_id
            params = _params(node)
            if market_id and params:
                prev = found.get(market_id)
                if prev is not None and prev != params:
                    raise ValueError(f"conflicting runtime params for market {market_id}")
                found[market_id] = params
            for key, child in node.items():
                child_id = key.lower() if isinstance(key, str) and MARKET_ID_RE.fullmatch(key) else market_id
                walk(child, child_id)
        elif isinstance(node, list):
            for child in node:
                walk(child, inherited_id)

    walk(value)
    return found


def load_runtime_markets(runtime_dir: Path) -> tuple[dict[str, dict[str, Any]], int | None]:
    if not runtime_dir.is_dir():
        raise FileNotFoundError(f"observer runtime directory not found: {runtime_dir}")
    files = sorted(p for p in runtime_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".json", ".jsonl"})
    if not files:
        raise ValueError(f"no JSON/JSONL market state found in {runtime_dir}")
    markets: dict[str, dict[str, Any]] = {}
    for path in files:
        if path.stat().st_size > 512 * 1024 * 1024:
            raise ValueError(f"runtime state file exceeds 512 MiB safety limit: {path.name}")
        if path.suffix.lower() == ".jsonl":
            values: list[Any] = []
            with path.open(encoding="utf-8") as stream:
                for line_no, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        values.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"invalid runtime JSONL {path.name}:{line_no}") from exc
        else:
            try:
                values = [json.loads(path.read_text(encoding="utf-8"))]
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid runtime JSON file: {path.name}") from exc
        for value in values:
            for market_id, params in extract_markets(value).items():
                previous = markets.get(market_id)
                if previous is not None and previous != params:
                    raise ValueError(f"conflicting runtime params for market {market_id}")
                markets[market_id] = params

    expected = None
    heartbeat_candidates = (runtime_dir / "heartbeat.json", runtime_dir.parent / "heartbeat.json")
    for path in heartbeat_candidates:
        if path.is_file():
            heartbeat = json.loads(path.read_text(encoding="utf-8"))
            value = heartbeat.get("markets_tracked")
            if isinstance(value, int) and value > 0:
                expected = value
                break
    if not markets:
        raise ValueError("runtime scan found no complete market params; refusing an empty registry")
    if expected is not None and len(markets) < expected:
        raise ValueError(f"runtime scan found {len(markets)} markets, heartbeat reports {expected}; refusing partial registry")
    return markets, expected
