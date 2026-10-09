#!/usr/bin/env python3
"""Bounded direct Uniswap V3 spot-route probes for at most three T008 markets."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.base.rpc_pool import RpcPool

LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl")
OUT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-008/R018/quotes")
QUOTER = "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
FACTORY = "0x33128a8fC17869897dcE68Ed026d694621f6FDfD"
TIERS = (500, 3000, 10000)
MAX_BEGINS = 400
MAX_BYTES = 100 * 1024 * 1024
VALIDATION_MANIFEST = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-008/R018/market_input_validation.json")

MARKETS = [
    {"marketId": "0x669b68ae003954dde5b2be025fa373bfc6b6134fc3180ea746c31e892243ae81", "collateral": "0xa6F0A4D18B6f6DdD408936e81b7b3A8BEFA18e77", "collateral_symbol": "PT-USR-25SEP2025", "collateral_decimals": 18, "loan": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "loan_symbol": "USDC", "loan_decimals": 6},
    {"marketId": "0x1478d70d1fde3fd5b8eb5766e82b03aa56a1df72a54fc8cd33aad666b0bd5008", "collateral": "0xC31389794Ffac23331E0D9F611b7953f90AA5fDC", "collateral_symbol": "RLP", "collateral_decimals": 18, "loan": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "loan_symbol": "USDC", "loan_decimals": 6},
    {"marketId": "0x5b347b3dcfed096f09040cd30a174ae354ecc0a35c996493b8fa490d6d3e79d7", "collateral": "0x5fede9d65714907381a76aa9bf949219dd1c5023", "collateral_symbol": "sAMM-USDC/cUSDO", "collateral_decimals": 18, "loan": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "loan_symbol": "USDC", "loan_decimals": 6},
]


def begins() -> set[str]:
    ids = set()
    try:
        with LEDGER.open(encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("outcome") == "begin" and row.get("request_id"):
                    ids.add(str(row["request_id"]))
    except OSError:
        pass
    return ids


def durable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def get_pool_data(token_in: str, token_out: str, fee: int) -> str:
    return "0x" + (keccak(text="getPool(address,address,uint24)")[:4] + encode(["address", "address", "uint24"], [token_in, token_out, fee])).hex()


def quote_data(token_in: str, token_out: str, amount: int, fee: int) -> str:
    signature = "quoteExactInputSingle((address,address,uint256,uint24,uint160))"
    return "0x" + (keccak(text=signature)[:4] + encode(["(address,address,uint256,uint24,uint160)"], [(token_in, token_out, amount, fee, 0)])).hex()


def count_bytes() -> int:
    return sum(p.stat().st_size for p in OUT.glob("raw/*.json")) if OUT.exists() else 0


def request(pool: RpcPool, baseline: set[str], label: str, params: list) -> dict:
    public_n = sum(1 for e in pool.endpoints if e.chain == "base" and e.transport_kind == "rpc_http" and not e.alias.startswith("alchemy_") and not e.disabled_reason)
    max_attempts = max(3, public_n + 1)
    if len(begins() - baseline) + 2 * max_attempts > MAX_BEGINS:
        raise RuntimeError("physical_begin_budget_reached")
    if count_bytes() >= MAX_BYTES:
        raise RuntimeError("raw_byte_budget_reached")
    params_hash = hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    meta = {"label": label, "method": "eth_call", "params_sha256": params_hash, "started_utc": datetime.now(timezone.utc).isoformat()}
    try:
        response = pool.call_with_meta("base", "eth_call", params, timeout=20)
        meta.update({"status": "success", "provider": response.get("provider"), "request_id": response.get("request_id"), "attempt_id": response.get("attempt_id")})
        raw_path = OUT / "raw" / f"{meta['request_id']}.json"
        raw_text = json.dumps(response.get("result"), separators=(",", ":")) + "\n"
        if count_bytes() + len(raw_text.encode()) > MAX_BYTES:
            raise RuntimeError("raw_byte_budget_reached")
        durable(raw_path, raw_text)
        meta.update({"raw_path": str(raw_path), "raw_bytes": raw_path.stat().st_size, "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()})
    except Exception as exc:
        # Keep endpoint/key strings out of the artifact; response IDs from pool are still saved on success.
        meta.update({"status": "error", "error_type": type(exc).__name__})
    meta["saved_utc"] = datetime.now(timezone.utc).isoformat()
    safe = {k: v for k, v in meta.items() if k not in {"result"}}
    safe_path = OUT / "meta" / f"{meta.get('request_id') or hashlib.sha256(label.encode()).hexdigest()[:24]}.json"
    durable(safe_path, json.dumps(safe, sort_keys=True, indent=2) + "\n")
    return {**meta, "meta_path": str(safe_path)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", action="append", choices=[m["marketId"] for m in MARKETS])
    args = ap.parse_args()
    selected = [m for m in MARKETS if not args.market or m["marketId"] in args.market]
    if len(selected) > 3:
        raise SystemExit("market cap exceeded")
    manifest = json.loads(VALIDATION_MANIFEST.read_text())
    validated = {row["marketId"].lower(): row for row in manifest["markets"] if row.get("status") == "verified" and row.get("api_collateral", "").lower() == row.get("chain_collateral", "").lower()}
    for market in selected:
        row = validated.get(market["marketId"].lower())
        if not row or row["chain_collateral"].lower() != market["collateral"].lower():
            raise SystemExit(f"market collateral input not validated: {market["marketId"]}")
    OUT.mkdir(parents=True, exist_ok=True)
    baseline = begins()
    pool = RpcPool.from_env(start_rps=0.5)
    results = []
    failure_streak = 0
    stop_reason = None
    interrupted = False
    def on_sigint(_signum, _frame):
        nonlocal interrupted
        interrupted = True
    signal.signal(signal.SIGINT, on_sigint)
    try:
        for market in selected:
            amount_in = 10 ** int(market["collateral_decimals"])
            market_result = {"marketId": market["marketId"], "pair": f"{market['collateral_symbol']}→{market['loan_symbol']}", "amount_in_raw": str(amount_in), "fee_checks": []}
            results.append(market_result)
            for fee in TIERS:
                pool_call = request(pool, baseline, f"pool:{market['marketId']}:{fee}", [{"to": FACTORY, "data": get_pool_data(market["collateral"], market["loan"], fee)}, "latest"])
                failure_streak = 0 if pool_call["status"] == "success" else failure_streak + 1
                if failure_streak >= 3:
                    stop_reason = "three_consecutive_rpc_failures"
                    market_result["fee_checks"].append({"fee": fee, "pool_request": pool_call, "pool_address": None, "quote": None})
                    break
                fee_row = {"fee": fee, "pool_request": pool_call, "pool_address": None, "quote": None}
                if interrupted:
                    stop_reason = "sigint_after_persisting_current_response"
                    market_result["fee_checks"].append(fee_row)
                    durable(OUT / "market_results" / f"{market['marketId']}.json", json.dumps(market_result, indent=2) + "\n")
                    break
                if pool_call["status"] == "success":
                    raw = json.loads(Path(pool_call["raw_path"]).read_text())
                    if isinstance(raw, str) and len(raw) >= 66 and int(raw[-40:], 16):
                        fee_row["pool_address"] = "0x" + raw[-40:]
                        q = request(pool, baseline, f"quote:{market['marketId']}:{fee}", [{"to": QUOTER, "data": quote_data(market["collateral"], market["loan"], amount_in, fee)}, "latest"])
                        failure_streak = 0 if q["status"] == "success" else failure_streak + 1
                        fee_row["quote"] = q
                        if q["status"] == "success":
                            decoded = decode(["uint256", "uint160", "uint32", "uint256"], bytes.fromhex(json.loads(Path(q["raw_path"]).read_text())[2:]))
                            fee_row["amount_out_raw"] = str(decoded[0])
                            fee_row["quoter_gas_estimate"] = str(decoded[3])
                        if failure_streak >= 3:
                            stop_reason = "three_consecutive_rpc_failures"
                market_result["fee_checks"].append(fee_row)
                durable(OUT / "market_results" / f"{market['marketId']}.json", json.dumps(market_result, indent=2) + "\n")
                time.sleep(0.01)
                if interrupted:
                    stop_reason = "sigint_after_persisting_current_response"
                if stop_reason:
                    break
            durable(OUT / "market_results" / f"{market['marketId']}.json", json.dumps(market_result, indent=2) + "\n")
            if stop_reason:
                break
    finally:
        pool.close()
        result = {"created_utc": datetime.now(timezone.utc).isoformat(), "block_tag": "latest per eth_call; calls may span changing heads", "scope": "direct Uniswap V3 only; no route search, no redemption/unwrap path; 1 whole collateral token in each quote", "stop_reason": stop_reason or ("incomplete_exception_or_interrupt" if len(results) < len(selected) else None), "markets": results, "unique_rpc_begins_upper_bound": len(begins() - baseline), "raw_bytes": count_bytes()}
        durable(OUT / "summary.json", json.dumps(result, indent=2) + "\n")
    print(f"markets={len(selected)} rpc_begins_upper_bound={result['unique_rpc_begins_upper_bound']} raw_bytes={result['raw_bytes']}")
    for market in results:
        pools = [(x["fee"], x["pool_address"], x.get("amount_out_raw")) for x in market["fee_checks"]]
        print(f"market={market['marketId']} pair={market['pair']} amount_in_raw={market['amount_in_raw']} pool_quotes={pools}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
