#!/usr/bin/env python3
"""Read-only Base Chainlink price feed refresh for S1 sender configuration.

Fetches latestRoundData for:
- ETH / USD (0x71041dddad3595F9CEd3DcCFBe3D1F4b0a16Bb70)
- EURC / USD (from ops/c2/gen/p2/config_evidence.json)
- cbBTC / USD (from ops/c2/gen/p2/config_evidence.json)

Validates updatedAt <= 3600s, updates s1_config copy, displays diff,
and writes the new configuration to --out without modifying the input file.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from eth_utils import to_checksum_address

USER_AGENT = "c112-base-liq-refresh-prices/1.0"
CHAINLINK_ROUND_DATA_SELECTOR = "0xfeaf968c"  # latestRoundData()
MAX_FEED_AGE_S = 3600
DEFAULT_RPC = "https://mainnet.base.org"

# Canonical token addresses on Base
BASE_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913".lower()
BASE_WETH = "0x4200000000000000000000000000000000000006".lower()
BASE_EURC = "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42".lower()
BASE_CBBTC = "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf".lower()


class RefreshPriceError(RuntimeError):
    pass


def rpc_eth_call(rpc_url: str, to_address: str, data: str, timeout: float = 15.0) -> str:
    """Execute a single eth_call with User-Agent, stopping immediately on 4xx."""
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_call",
        "params": [{"to": to_address, "data": data}, "latest"]
    }).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            res = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if 400 <= exc.code < 500:
            raise RefreshPriceError(f"RPC HTTP 4xx error {exc.code}: {exc.reason} - stopped immediately") from exc
        raise RefreshPriceError(f"RPC HTTP error {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise RefreshPriceError(f"RPC network failure: {exc}") from exc

    if "error" in res:
        raise RefreshPriceError(f"RPC error response: {res['error']}")
    result = res.get("result")
    if not isinstance(result, str) or not result.startswith("0x"):
        raise RefreshPriceError(f"Malformed eth_call result: {result}")
    return result


def decode_latest_round_data(raw_hex: str, decimals: int = 8, now_ts: float | None = None) -> tuple[float, int]:
    """Decode latestRoundData (roundId, answer, startedAt, updatedAt, answeredInRound).

    Returns:
        (price, updatedAt)
    """
    clean = raw_hex[2:] if raw_hex.startswith("0x") else raw_hex
    try:
        raw_bytes = bytes.fromhex(clean)
    except ValueError as exc:
        raise RefreshPriceError(f"Cannot parse hex: {exc}") from exc

    if len(raw_bytes) < 160:
        raise RefreshPriceError(f"Tuple return length too short: {len(raw_bytes)} bytes < 160")

    answer = int.from_bytes(raw_bytes[32:64], "big", signed=True)
    updated_at = int.from_bytes(raw_bytes[96:128], "big")

    if answer <= 0:
        raise RefreshPriceError(f"Non-positive price in round: {answer}")
    if updated_at <= 0:
        raise RefreshPriceError(f"Invalid timestamp in round: {updated_at}")

    current_ts = time.time() if now_ts is None else now_ts
    age = current_ts - updated_at
    if age < -60:  # Allow slight future clock drift
        raise RefreshPriceError(f"Feed updatedAt is in the future: {updated_at} > now {current_ts}")
    if age > MAX_FEED_AGE_S:
        raise RefreshPriceError(f"Feed observation is stale: age {age:.1f}s > {MAX_FEED_AGE_S}s")

    price = answer / (10 ** decimals)
    if not math.isfinite(price) or price <= 0:
        raise RefreshPriceError(f"Computed price is invalid: {price}")
    return price, updated_at


def load_feed_addresses_from_evidence(evidence_path: Path) -> dict[str, dict[str, Any]]:
    """Extract Chainlink feed info from ops/c2/gen/p2/config_evidence.json."""
    if not evidence_path.exists():
        raise RefreshPriceError(f"config_evidence.json not found: {evidence_path}")
    data = json.loads(evidence_path.read_text(encoding="utf-8"))
    feeds = data.get("chainlink_feeds", {})
    results = {}
    for name, info in feeds.items():
        results[name.strip()] = {
            "feed_address": to_checksum_address(info["feed_address"]),
            "decimals": int(info.get("decimals", 8))
        }
    return results


def refresh_prices(
    config_path: Path,
    evidence_path: Path,
    out_path: Path,
    rpc_url: str = DEFAULT_RPC,
    now_ts: float | None = None,
    caller_fn: Any = None,
) -> dict[str, Any]:
    """Execute serial feed checks and write updated configuration to out_path."""
    # Ensure out_path does not overwrite config_path if accidentally passed same path
    if out_path.resolve() == config_path.resolve():
        raise RefreshPriceError("out_path must not overwrite config_path directly")

    if caller_fn is None:
        caller_fn = lambda addr: rpc_eth_call(rpc_url, addr, CHAINLINK_ROUND_DATA_SELECTOR)

    evidence_feeds = load_feed_addresses_from_evidence(evidence_path)
    # Target feed mapping
    feed_targets = {
        "ETH / USD": {
            "address": "0x71041dddad3595F9CEd3DcCFBe3D1F4b0a16Bb70",
            "decimals": 8,
            "token_addr": BASE_WETH,
        },
        "EURC / USD": {
            "address": evidence_feeds.get("EURC / USD", {}).get("feed_address"),
            "decimals": evidence_feeds.get("EURC / USD", {}).get("decimals", 8),
            "token_addr": BASE_EURC,
        },
        "cbBTC / USD": {
            "address": evidence_feeds.get("cbBTC / USD", {}).get("feed_address"),
            "decimals": evidence_feeds.get("cbBTC / USD", {}).get("decimals", 8),
            "token_addr": BASE_CBBTC,
        },
    }

    for name, target in feed_targets.items():
        if not target.get("address"):
            raise RefreshPriceError(f"Feed address for {name} missing from evidence")

    config = json.loads(config_path.read_text(encoding="utf-8"))
    new_config = copy.deepcopy(config)

    # Track diff
    diff_report: list[dict[str, Any]] = []

    # 1. Fetch serially
    fetched_prices: dict[str, float] = {}
    for name in ["ETH / USD", "EURC / USD", "cbBTC / USD"]:
        meta = feed_targets[name]
        addr = to_checksum_address(meta["address"])
        raw = caller_fn(addr)
        price, updated_at = decode_latest_round_data(raw, decimals=meta["decimals"], now_ts=now_ts)
        fetched_prices[name] = price

    # 2. Update new_config fields
    # eth_usd top-level
    old_eth_usd = config.get("eth_usd")
    new_eth_usd = fetched_prices["ETH / USD"]
    new_config["eth_usd"] = new_eth_usd
    diff_report.append({
        "field": "eth_usd",
        "old": old_eth_usd,
        "new": new_eth_usd,
        "pct_change": ((new_eth_usd - old_eth_usd) / old_eth_usd * 100) if old_eth_usd else 0.0,
    })

    # loan_token_usd_by_address updates
    loan_prices = new_config.setdefault("loan_token_usd_by_address", {})
    token_mapping = {
        BASE_WETH: ("WETH (loan_token_usd ref)", fetched_prices["ETH / USD"]),
        BASE_EURC: ("EURC", fetched_prices["EURC / USD"]),
        BASE_CBBTC: ("cbBTC", fetched_prices["cbBTC / USD"]),
    }

    for token_key in list(loan_prices.keys()):
        token_norm = token_key.lower()
        if token_norm in token_mapping:
            label, new_val = token_mapping[token_norm]
            old_val = loan_prices[token_key]
            loan_prices[token_key] = new_val
            diff_report.append({
                "field": f"loan_token_usd_by_address[{label}] ({token_key})",
                "old": old_val,
                "new": new_val,
                "pct_change": ((new_val - old_val) / old_val * 100) if old_val else 0.0,
            })

    # Ensure out_path does not overwrite config_path if accidentally passed same path
    if out_path.resolve() == config_path.resolve():
        raise RefreshPriceError("out_path must not overwrite config_path directly")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(new_config, indent=2) + "\n", encoding="utf-8")

    return {
        "status": "SUCCESS",
        "out_file": str(out_path),
        "diff": diff_report,
        "fetched_prices": fetched_prices,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh Chainlink price feeds into S1 config.")
    parser.add_argument("--config", default="tools/base_liq/sender/s1_config.live.json", help="Source config file")
    parser.add_argument("--evidence", default="ops/c2/gen/p2/config_evidence.json", help="Evidence JSON for feeds")
    parser.add_argument("--out", required=True, help="Destination config file path")
    parser.add_argument("--rpc", default=DEFAULT_RPC, help="Base RPC endpoint URL")
    args = parser.parse_args()

    cfg_p = Path(args.config)
    evi_p = Path(args.evidence)
    out_p = Path(args.out)

    try:
        result = refresh_prices(cfg_p, evi_p, out_p, rpc_url=args.rpc)
        print("=== Price Refresh Succeeded ===")
        print(f"Output written to: {result['out_file']}")
        print("Diff (old -> new):")
        for item in result["diff"]:
            old_str = f"{item['old']:.6f}" if isinstance(item['old'], (int, float)) else str(item['old'])
            new_str = f"{item['new']:.6f}" if isinstance(item['new'], (int, float)) else str(item['new'])
            pct_str = f"{item['pct_change']:+.4f}%"
            print(f"  {item['field']}: {old_str} -> {new_str} ({pct_str})")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
