#!/usr/bin/env python3
"""Refresh official RH account data, compare the approved canonical RPC, and update R046 price/nonce."""
from __future__ import annotations
import argparse
import datetime as dt
import decimal
import hashlib
import json
import urllib.request
from pathlib import Path

OFFICIAL_RPC = "https://rpc.mainnet.chain.robinhood.com"
COINBASE = "https://api.coinbase.com/v2/prices/ETH-USD/spot"
EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"


def rpc_read(url: str, source: str, method: str, params: list, evidence_dir: Path) -> dict:
    request_doc = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    request = urllib.request.Request(url, data=json.dumps(request_doc, separators=(",", ":")).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "r046-readonly-preflight/1"})
    raw = urllib.request.urlopen(request, timeout=12).read()
    suffix = f"-{params[1]}" if method == "eth_getTransactionCount" and len(params) > 1 else ""
    (evidence_dir / f"{source}-{method}{suffix}.raw.json").write_bytes(raw + b"\n")
    doc = json.loads(raw)
    if doc.get("error") or "result" not in doc:
        raise ValueError(f"{source}_{method}_unknown")
    return doc


def read_account(url: str, source: str, evidence_dir: Path) -> dict:
    calls = [("eth_chainId", []), ("eth_getTransactionCount", [EOA, "latest"]),
             ("eth_getTransactionCount", [EOA, "pending"]), ("eth_getBalance", [EOA, "latest"])]
    docs = {}
    for method, params in calls:
        suffix = {"eth_chainId": "chainId", "eth_getBalance": "balance"}.get(method)
        if suffix is None:
            suffix = "nonce_latest" if params[1] == "latest" else "nonce_pending"
        docs[suffix] = rpc_read(url, source, method, params, evidence_dir)
    return {name: int(doc["result"], 16) for name, doc in docs.items()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    config = json.loads(args.config.read_text())
    canonical = config.get("canonical_rpc")
    if (not isinstance(canonical, dict) or canonical.get("auth") != {"type": "none"}
            or not isinstance(canonical.get("endpoint"), str) or not canonical["endpoint"].startswith("https://")):
        raise SystemExit("approved_canonical_endpoint_or_auth_invalid")
    canonical_ref = (canonical["endpoint"], json.dumps(canonical["auth"], sort_keys=True))

    official = read_account(OFFICIAL_RPC, "official", args.evidence_dir)
    canonical_values = read_account(canonical["endpoint"], "canonical", args.evidence_dir)
    fee_doc = rpc_read(OFFICIAL_RPC, "official", "eth_gasPrice", [], args.evidence_dir)
    block_doc = rpc_read(OFFICIAL_RPC, "official", "eth_getBlockByNumber", ["latest", False], args.evidence_dir)
    gas_price = int(fee_doc["result"], 16)
    base_fee = int(block_doc["result"]["baseFeePerGas"], 16)

    coin_req = urllib.request.Request(COINBASE, headers={"User-Agent": "r046-readonly-preflight/1"})
    coin_raw = urllib.request.urlopen(coin_req, timeout=12).read()
    coin = json.loads(coin_raw)
    (args.evidence_dir / "eth-usd-coinbase.raw.json").write_bytes(coin_raw + b"\n")
    price = decimal.Decimal(coin["data"]["amount"])
    upper = price * decimal.Decimal("1.1")
    coin_sha = hashlib.sha256(coin_raw + b"\n").hexdigest()
    observed = dt.datetime.now(dt.timezone.utc).isoformat()
    (args.evidence_dir / "eth-usd-coinbase.json").write_text(json.dumps({
        "source": "Coinbase ETH-USD spot", "asof_utc": observed, "amount": str(price),
        "currency": coin["data"]["currency"], "raw_sha256": coin_sha}, indent=2) + "\n")

    differences = {key: {"official": official[key], "canonical": canonical_values[key],
                         "delta": official[key] - canonical_values[key]}
                   for key in official if official[key] != canonical_values[key]}
    if (official["chainId"] != 4663 or official["nonce_latest"] != official["nonce_pending"]
            or differences or canonical_ref != (config["canonical_rpc"]["endpoint"],
                                               json.dumps(config["canonical_rpc"]["auth"], sort_keys=True))):
        result = {"status": "UNKNOWN", "official": official, "canonical": canonical_values,
                  "differences": differences, "key_opened": False, "observed_utc": observed}
        (args.evidence_dir / "source-comparison.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, sort_keys=True))
        return 2

    config["starting_nonce"] = official["nonce_pending"]
    config["eth_usd"] = str(price)
    config["eth_usd_upper_bound"] = str(upper)
    config["eth_usd_asof_utc"] = observed
    config["eth_usd_max_age_seconds"] = 3600
    config["eth_usd_sha256"] = coin_sha
    args.config.write_text(json.dumps(config, indent=2) + "\n")
    (args.evidence_dir / "canonical-readonly-evidence.json").write_text(json.dumps({
        "endpoint": canonical["endpoint"], **canonical_values, "observed_utc": observed,
        "key_opened": False}, indent=2) + "\n")
    result = {"status": "PASS", "official_endpoint": OFFICIAL_RPC,
              "canonical_endpoint": canonical["endpoint"], "official": official,
              "canonical": canonical_values, "differences": {}, "gas_price_wei": gas_price,
              "base_fee_wei": base_fee, "coinbase_eth_usd": str(price),
              "eth_usd_upper_1_1": str(upper), "observed_utc": observed,
              "coinbase_raw_sha256": coin_sha, "key_opened": False}
    (args.evidence_dir / "official-readonly-evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    (args.evidence_dir / "source-comparison.json").write_text(json.dumps({
        "status": "PASS", "differences": {}, "official": official,
        "canonical": canonical_values, "observed_utc": observed}, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
