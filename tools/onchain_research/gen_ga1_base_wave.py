#!/usr/bin/env python3
"""Fail-closed Base Morpho historical state pilot.

The collector keeps source pointers and request evidence. It never treats
current GraphQL prices as historical oracle prices and never estimates a win
without state at the trigger block.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import fcntl
import hashlib
import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

SOURCE = pathlib.Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/gen/ga_morpho_wave/out")
DEFAULT_OUT = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga1_base_wave/out")
PRIOR_LEDGER = DEFAULT_OUT / "rpc_request_ledger.jsonl"
MORPHO_BASE = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
CHAIN_ID = 8453
START = 1791471600  # 2026-10-08T15:00:00Z
END = 1791482400    # 2026-10-08T18:00:00Z
MAX_HTTP = 1500
RATE = 0.25
FALLBACK_RPC = "https://base-rpc.publicnode.com"
KEY2_JOURNAL = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl")
KEY2_LIMIT_CU = 800_000
CU_COST = {"eth_call": 26, "eth_getLogs": 75, "eth_getBlockByNumber": 16,
           "eth_chainId": 1000, "eth_getCode": 1000, "eth_getTransactionReceipt": 1000}
PRIOR_HTTP_COUNT = 15  # immutable first-delivery ledger, including 12 unverifiable wrappers
WAD = 10**18
ORACLE_PRICE_SCALE = 10**36
LIQUIDATION_TOPICS = {
    "liquidate": "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41",
    "borrow": "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43",
    "repay": "0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09",
}


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_source(source: pathlib.Path = SOURCE) -> tuple[list[dict], dict]:
    manifest = json.loads((source / "manifest.json").read_text())
    expected = {x["path"]: x["sha256"] for x in manifest["files"]}
    for name in ("events_rawall.jsonl", "request_ledger.jsonl"):
        if sha256(source / name) != expected.get(name):
            raise ValueError(f"source SHA mismatch: {name}")
    with (source / "events_rawall.jsonl").open() as f:
        rows = [json.loads(line) for line in f]
    raw_pages = {}
    for name, digest in expected.items():
        if name.startswith("raw_") and name.endswith(".json"):
            path = source / name
            if sha256(path) != digest:
                raise ValueError(f"source SHA mismatch: {name}")
            raw_pages[name] = json.loads(path.read_text())
    return rows, {"manifest": manifest, "expected": expected, "raw_pages": raw_pages}


def select_stratified(rows: list[dict], n: int = 30) -> list[dict]:
    """Six time strata x five amount quantiles, deterministic, market-aware."""
    base = [r for r in rows if int(r.get("chain_id", -1)) == CHAIN_ID and START <= int(r["timestamp"]) < END]
    if len(base) != 1369:
        raise ValueError(f"expected denominator 1369; found {len(base)}")
    base.sort(key=lambda r: (int(r["timestamp"]), r["txhash"].lower(), int(r["event_id"])))
    chosen = []
    for band in range(6):
        lo, hi = band * len(base) // 6, (band + 1) * len(base) // 6
        bucket = sorted(base[lo:hi], key=lambda r: (int(r["repaid_raw"]), r["market_id"], r["txhash"].lower(), int(r["event_id"])))
        used_markets: set[str] = set()
        for q in (0.05, 0.275, 0.5, 0.725, 0.95):
            ix = round(q * (len(bucket) - 1))
            candidates = sorted(enumerate(bucket), key=lambda pair: (abs(pair[0] - ix), pair[1]["txhash"].lower(), int(pair[1]["event_id"])))
            pick = next((r for _, r in candidates if r["market_id"] not in used_markets and r not in chosen), None)
            if pick is None:
                pick = next(r for _, r in candidates if r not in chosen)
            chosen.append(pick)
            used_markets.add(pick["market_id"])
    if len(chosen) != n:
        raise ValueError("stratified sample size mismatch")
    return sorted(chosen, key=lambda r: (int(r["timestamp"]), r["txhash"].lower(), int(r["event_id"])))


def verify_raw_pointer(event: dict, raw_pages: dict[str, dict], expected: dict[str, str], source: pathlib.Path = SOURCE) -> dict:
    filename = event["source_raw_file"]
    if sha256(source / filename) != expected.get(filename):
        raise ValueError(f"raw pointer SHA mismatch: {filename}")
    items = raw_pages[filename]["data"]["marketTransactions"]["items"]
    matches = [x for x in items if x.get("txHash", "").lower() == event["txhash"].lower()
               and int(x.get("logIndex", -1)) == int(event["event_id"])]
    if len(matches) != 1:
        raise ValueError(f"raw pointer cardinality {len(matches)} for {event['dedup_key']}")
    x = matches[0]
    checks = {"market_id": x.get("market", {}).get("marketId") == event.get("market_id"),
              "borrower": x.get("user", {}).get("address", "").lower() == event.get("borrower", "").lower(),
              "block": int(x.get("blockNumber", -1)) == int(event.get("block", -2)),
              "timestamp": int(x.get("timestamp", -1)) == int(event.get("timestamp", -2)),
              "tx_index": int(x.get("txIndex", -1)) == int(event.get("tx_index", -2))}
    if not all(checks.values()):
        raise ValueError(f"raw event field mismatch: {checks}")
    return {"raw_file": filename, "raw_sha256": expected[filename], "raw_index": items.index(x),
            "raw_txhash": x["txHash"], "raw_log_index": x["logIndex"], "raw_tx_index": x["txIndex"],
            "market_id": x["market"]["marketId"], "borrower": x["user"]["address"],
            "collateral_asset": x["market"]["collateralAsset"]["address"],
            "collateral_decimals": x["market"]["collateralAsset"]["decimals"],
            "loan_asset": x["market"]["loanAsset"]["address"],
            "loan_decimals": x["market"]["loanAsset"]["decimals"],
            "repaid_raw": str(x["data"]["repaidAssets"]), "seized_raw": str(x["data"]["seizedAssets"])}


def mul_div_down(a: int, b: int, denominator: int) -> int:
    if denominator <= 0 or a < 0 or b < 0:
        raise ValueError("invalid unsigned mulDiv operands")
    return a * b // denominator


def to_shares_down(assets: int, total_assets: int, total_shares: int, virtual_assets: int = 1, virtual_shares: int = 10**6) -> int:
    return mul_div_down(assets, total_shares + virtual_shares, total_assets + virtual_assets)


def from_shares_down(shares: int, total_assets: int, total_shares: int, virtual_assets: int = 1, virtual_shares: int = 10**6) -> int:
    return mul_div_down(shares, total_assets + virtual_assets, total_shares + virtual_shares)


def to_assets_up(shares: int, total_assets: int, total_shares: int, virtual_assets: int = 1, virtual_shares: int = 10**6) -> int:
    numerator = shares * (total_assets + virtual_assets)
    denominator = total_shares + virtual_shares
    return (numerator + denominator - 1) // denominator


def taylor_compounded(rate_wad: int, elapsed: int) -> int:
    first = rate_wad * elapsed
    second = first * first // (2 * WAD)
    third = second * first // (3 * WAD)
    return first + second + third


def accrued_market_totals(market: list[int], borrow_rate_wad: int, timestamp: int) -> tuple[int, int]:
    if len(market) < 6 or timestamp < market[4]:
        raise ValueError("invalid market state/timestamp")
    elapsed = timestamp - market[4]
    interest = market[2] * taylor_compounded(borrow_rate_wad, elapsed) // WAD if elapsed and market[2] else 0
    return market[2] + interest, market[0] + interest


def health_factor_wad(collateral: int, oracle_price: int, lltv_wad: int, borrow_shares: int,
                      total_borrow_assets: int, total_borrow_shares: int) -> tuple[int, int, int]:
    borrow_assets = to_assets_up(borrow_shares, total_borrow_assets, total_borrow_shares)
    max_borrow = (collateral * oracle_price // ORACLE_PRICE_SCALE) * lltv_wad // WAD
    return (max_borrow * WAD // borrow_assets if borrow_assets else 2**256 - 1, borrow_assets, max_borrow)


def format_wad(value: int) -> str:
    whole, fraction = divmod(value, WAD)
    return f"{whole}.{fraction:018d}".rstrip("0").rstrip(".")


def borrower_log_deltas(logs: list[dict], market_id: str, borrower: str) -> list[dict]:
    """Decode Morpho Borrow/Repay/Liquidate logs for one position in chain order."""
    mid = market_id.lower()
    borrower_topic = "0x" + borrower.lower().removeprefix("0x").rjust(64, "0")
    deltas = []
    for log in logs:
        topics = [str(x).lower() for x in log.get("topics", [])]
        if len(topics) < 4 or topics[1] != mid:
            continue
        kind = next((k for k, topic in LIQUIDATION_TOPICS.items() if topics[0] == topic), None)
        if kind is None or topics[3] != borrower_topic:
            continue
        data = decode_words(log.get("data"))
        repaid_shares = bad_debt_shares = 0
        if kind == "borrow" and len(data) >= 2:
            share_delta = data[1]
        elif kind == "repay" and len(data) >= 2:
            share_delta = -data[1]
        elif kind == "liquidate" and len(data) >= 5:
            repaid_shares, bad_debt_shares = data[1], data[4]
            share_delta = -(repaid_shares + bad_debt_shares)
        else:
            continue
        deltas.append({"kind": kind, "share_delta": share_delta, "repaid_shares": repaid_shares,
                       "bad_debt_shares": bad_debt_shares,
                       "log_index": int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else int(log.get("logIndex", 0)),
                       "tx_index": int(log.get("transactionIndex", "0x0"), 16) if isinstance(log.get("transactionIndex"), str) else int(log.get("transactionIndex", 0)),
                       "tx_hash": log.get("transactionHash"), "topics": topics, "data": [str(x) for x in data]})
    return sorted(deltas, key=lambda x: (x["tx_index"], x["log_index"]))


def classify_history_gate(records: list[dict]) -> dict:
    valid = [x for x in records if x.get("method") == "eth_call" and x.get("historical_verified")]
    if valid:
        return {"status": "VERIFIED", "proof_calls": len(valid), "endpoints": sorted({x.get("endpoint") for x in valid})}
    bad = [x for x in records if x.get("method") == "eth_call" and x.get("http_status") in (401, 403)]
    return {"status": "BLOCKED_HISTORY" if bad else "UNVERIFIED",
            "reason": "free public endpoint denied old-state calls; this proves access blocking, not archive absence" if bad else "no successful old-block state proof",
            "denied_attempts": len(bad), "endpoints": sorted({x.get("endpoint") for x in bad})}


class RpcClient:
    """Budgeted JSON-RPC; no retry and stop globally on rate limiting."""
    def __init__(self, endpoint: str, out: pathlib.Path, max_http: int = MAX_HTTP, prior_count: int = PRIOR_HTTP_COUNT,
                 key2: bool = False, journal: pathlib.Path = KEY2_JOURNAL, secret: str = ""):
        self.endpoint, self.ledger, self.max_http = endpoint, out / "rpc_request_ledger.jsonl", max_http
        self.key2, self.journal, self.secret = key2, journal, secret
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        rows = [json.loads(x) for x in self.ledger.read_text().splitlines()] if self.ledger.exists() else []
        legacy_rows = [json.loads(x) for x in PRIOR_LEDGER.read_text().splitlines()] if PRIOR_LEDGER.exists() else []
        if self.key2:
            self.count = max([0, *(int(x.get("cumulative_seq", x.get("seq", 0))) for x in rows)])
        else:
            self.count = max([prior_count, len(legacy_rows), *(int(x.get("cumulative_seq", x.get("seq", 0))) for x in rows)])
        self.unique_attempt = max([0, *(int(x.get("unique_attempt", 0)) for x in rows)])
        if self.key2 and self.journal.exists():
            journal_rows = [json.loads(x) for x in self.journal.read_text().splitlines() if x.strip()]
            shared_seq = max([len(journal_rows), *(int(str(x.get("request_id", "")).rsplit("-", 1)[-1])
                            for x in journal_rows if str(x.get("request_id", "")).rsplit("-", 1)[-1].isdigit())])
            self.unique_attempt = max(self.unique_attempt, shared_seq)
        posts = [x.get("post_utc") for x in rows + legacy_rows if x.get("post_utc")]
        self.last_dispatch = 0.0
        if posts:
            last = dt.datetime.fromisoformat(max(posts).replace("Z", "+00:00"))
            age = max(0.0, (datetime.now(timezone.utc) - last).total_seconds())
            self.last_dispatch = time.monotonic() - age

    def call(self, method: str, params: list[Any]) -> tuple[Any, dict]:
        if method not in CU_COST:
            raise RuntimeError("METHOD_NOT_ALLOWLISTED")
        if method == "eth_getLogs":
            p = params[0]
            lo, hi = int(p["fromBlock"], 16), int(p["toBlock"], 16)
            if hi - lo + 1 > 10:
                raise RuntimeError("LOG_RANGE_EXCEEDS_10_BLOCKS")
        if self.count >= self.max_http:
            raise RuntimeError("HTTP_BUDGET_EXHAUSTED")
        cu = CU_COST[method]
        if self.key2:
            with self.journal.open("a+") as jf:
                fcntl.flock(jf.fileno(), fcntl.LOCK_EX)
                jf.seek(0); prior = [json.loads(line) for line in jf if line.strip()]
                reserved = sum(int(x.get("cu_reserved", 0)) for x in prior)
                if reserved + cu > KEY2_LIMIT_CU:
                    raise RuntimeError("KEY2_CU_BUDGET_EXHAUSTED")
                stamps = [x.get("dispatch_utc") or x.get("utc") for x in prior]
                if stamps:
                    try:
                        previous = datetime.fromisoformat(stamps[-1].replace("Z", "+00:00"))
                        wait = RATE - (datetime.now(timezone.utc) - previous).total_seconds()
                        if wait > 0: time.sleep(wait)
                    except (ValueError, TypeError):
                        pass
                reservation = {"utc": datetime.now(timezone.utc).isoformat(), "run": "ga1-key2-continuation",
                               "dispatch_utc": datetime.now(timezone.utc).isoformat(),
                               "request_id": f"ga1-r1-{self.unique_attempt + 1:04d}", "method": method,
                               "cu_reserved": cu, "cumulative_cu_reserved": reserved + cu}
                jf.seek(0, os.SEEK_END); jf.write(json.dumps(reservation) + "\n"); jf.flush(); os.fsync(jf.fileno())
                fcntl.flock(jf.fileno(), fcntl.LOCK_UN)
            self.cumulative_cu_reserved = reserved + cu
        delay = RATE - (time.monotonic() - self.last_dispatch)
        if delay > 0:
            time.sleep(delay)
        self.count += 1
        self.unique_attempt += 1
        rid = f"ga1-r1-{self.unique_attempt:04d}"
        payload = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, separators=(",", ":")).encode()
        pre = datetime.now(timezone.utc).isoformat()
        status, err, body, response_id, obj = None, None, b"", None, None
        self.last_dispatch = time.monotonic()
        try:
            req = urllib.request.Request(self.endpoint, data=payload, headers={"content-type": "application/json", "User-Agent": "ge-g013-crossing/2.0"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as response:
                status, body = response.status, response.read()
            obj = json.loads(body)
            response_id = obj.get("id")
            if obj.get("id") != rid:
                err = {"type": "WRONG_RESPONSE_ID", "expected": rid, "actual": obj.get("id")}
            else:
                err = obj.get("error")
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read()
            err = {"type": "HTTPError", "code": e.code, "message": "HTTP request failed"}
        except Exception as e:
            err = {"type": type(e).__name__, "message": "request failed"}
        secret_in_body = bool(self.secret and self.secret.encode() in body)
        if secret_in_body:
            body = b""
        post = datetime.now(timezone.utc).isoformat()
        rec = {"seq": self.count, "cumulative_seq": self.count, "unique_attempt": self.unique_attempt,
               "request_id": rid, "response_id": response_id, "endpoint": self.endpoint,
               "method": method, "params": params, "http_status": status, "pre_utc": pre, "post_utc": post,
               "request_body": payload.decode(), "response_body_b64": base64.b64encode(body).decode(),
               "request_body_sha256": hashlib.sha256(payload).hexdigest(),
               "response_body_sha256": hashlib.sha256(body).hexdigest(), "error": err,
               "response_body": body.decode(errors="replace") if body else None,
               "response_body_redacted_unverifiable": secret_in_body, "cu_reserved": cu}
        rec["endpoint"] = public_endpoint(self.endpoint)
        if self.secret:
            rec = redact_obj(rec, self.secret)
        with self.ledger.open("a") as f:
            f.write(json.dumps(rec) + "\n"); f.flush(); os.fsync(f.fileno())
        if status == 429 or "rate limit" in str(err).lower() or "too many requests" in str(err).lower() or (obj and "rate limit" in json.dumps(obj).lower()):
            raise RuntimeError("RATE_LIMIT_STOP")
        if secret_in_body:
            raise RuntimeError("SECRET_IN_RESPONSE_STOP_UNVERIFIABLE")
        if err:
            return None, rec
        return obj.get("result"), rec


def redact_obj(value: Any, secret: str) -> Any:
    if isinstance(value, str): return value.replace(secret, "***")
    if isinstance(value, list): return [redact_obj(x, secret) for x in value]
    if isinstance(value, dict): return {k: redact_obj(v, secret) for k, v in value.items()}
    return value


def public_endpoint(endpoint: str) -> str:
    parsed = urllib.parse.urlsplit(endpoint)
    safe_authority = parsed.netloc.rsplit("@", 1)[-1]
    origin = f"{parsed.scheme}://{safe_authority}"
    if parsed.path.startswith("/v2/"):
        return origin + "/v2/***"
    return origin + "/***"


def endpoint_from_env() -> tuple[str, str]:
    raw = os.environ.get("STATE_RPC_URL", "")
    if not raw:
        raise RuntimeError("STATE_RPC_URL_MISSING")
    secret = raw.rstrip("/").rsplit("/", 1)[-1]
    network = os.environ.get("GA_RPC_NETWORK", "base").lower()
    provider = os.environ.get("GA_RPC_PROVIDER", "alchemy").lower()
    if provider == "alchemy":
        if network not in ("base", "eth"):
            raise RuntimeError("RPC_NETWORK_NOT_ALLOWED")
        host = "base-mainnet.g.alchemy.com" if network == "base" else "eth-mainnet.g.alchemy.com"
        return f"https://{host}/v2/{secret}", secret
    if provider == "custom":
        endpoint = os.environ.get("GA_RPC_ENDPOINT", "")
        if not endpoint.startswith(("http://", "https://")):
            raise RuntimeError("CUSTOM_RPC_ENDPOINT_MISSING")
        return endpoint, secret
    raise RuntimeError("RPC_PROVIDER_NOT_ALLOWED")


def word(value: int | str) -> str:
    if isinstance(value, str):
        value = int(value, 16) if value.startswith("0x") else int(value)
    return f"{value:064x}"


def decode_words(value: str | None) -> list[int]:
    if not value or value == "0x":
        return []
    raw = value.removeprefix("0x")
    if len(raw) % 64:
        return []
    return [int(raw[i:i + 64], 16) for i in range(0, len(raw), 64)]


def rpc_with_endpoint_fallback(client: RpcClient, method: str, params: list[Any], fallback: str) -> tuple[Any, dict]:
    value, rec = client.call(method, params)
    if rec.get("http_status") == 429 or "RATE_LIMIT_STOP" in str(rec.get("error")):
        raise RuntimeError("RATE_LIMIT_STOP")
    if client.key2:
        return value, rec
    access_failure = rec.get("http_status") in (401, 403) or rec.get("http_status") is None
    if value is None and access_failure and client.endpoint != fallback:
        client.endpoint = fallback
        value, rec = client.call(method, params)
    return value, rec


def build(out: pathlib.Path = DEFAULT_OUT, source: pathlib.Path = SOURCE, do_rpc: bool = True, smoke_only: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    events, evidence = load_source(source)
    selected = select_stratified(events)
    prior_audit = {"path": str(PRIOR_LEDGER), "status": "MISSING"}
    if PRIOR_LEDGER.exists():
        old_lines = PRIOR_LEDGER.read_text().splitlines()
        old_rows = [json.loads(line) for line in old_lines]
        wrapper_rows = [x for x in old_rows if x.get("http_status") is None and x.get("error", {}).get("type") == "HTTPError"]
        prior_audit = {"path": str(PRIOR_LEDGER), "sha256": sha256(PRIOR_LEDGER), "rows": len(old_rows),
                       "cumulative_counted": PRIOR_HTTP_COUNT, "unverifiable_http_error_wrappers": len(wrapper_rows),
                       "raw_http_bodies_verifiable": False,
                       "diagnosis": "legacy exception wrappers are retained as supplied and are not evidence of HTTP status/body"}
    (out / "prior_ledger_audit.json").write_text(json.dumps(prior_audit, indent=2))
    records = []
    for event in selected:
        raw = verify_raw_pointer(event, evidence["raw_pages"], evidence["expected"], source)
        records.append({"event": event, "source_pointer": raw,
                        "delta": {str(d): {"state": "NOT_RUN", "remaining_borrow_shares": "UNKNOWN", "remaining_collateral_raw": "UNKNOWN", "hf": "UNKNOWN", "reachable_upper_bound": "UNKNOWN", "captured_shares": "UNKNOWN", "quote": "UNKNOWN"} for d in (1, 2, 3)}})
    gate = {"status": "NOT_RUN", "chain_id_expected": CHAIN_ID, "morpho": MORPHO_BASE}
    if do_rpc:
        endpoint0, secret = endpoint_from_env()
        client = RpcClient(endpoint0, out, max_http=2000, prior_count=0, key2=True, secret=secret)
        chain_id, chain_rec = rpc_with_endpoint_fallback(client, "eth_chainId", [], FALLBACK_RPC)
        code, code_rec = rpc_with_endpoint_fallback(client, "eth_getCode", [MORPHO_BASE, "latest"], FALLBACK_RPC)
        chain_ok, code_ok = chain_id == hex(CHAIN_ID), bool(code and code != "0x")
        calls, gate_ok = [], chain_ok and code_ok
        if gate_ok:
            smoke_events = (selected[0],) if smoke_only else (selected[0], selected[len(selected) // 2], selected[-1])
            for event in smoke_events:
                mid, block = event["market_id"], int(event["block"])
                sample_source = next(x["source_pointer"] for x in records if x["event"]["dedup_key"] == event["dedup_key"])
                selectors = (("market", "0x5c60e39a" + mid[2:]),
                             ("position", "0x93c52062" + mid[2:] + word(event["borrower"])),
                             ("params", "0x2c3c9157" + mid[2:]))
                decoded, old_records = {}, []
                for label, data in selectors:
                    old, oldrec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": MORPHO_BASE, "data": data}, hex(block)], FALLBACK_RPC)
                    latest, latestrec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": MORPHO_BASE, "data": data}, "latest"], FALLBACK_RPC)
                    old_words, latest_words = decode_words(old), decode_words(latest)
                    expected_words = {"market": 6, "position": 3, "params": 5}[label]
                    good = len(old_words) == expected_words and len(latest_words) == expected_words
                    decoded[label] = old_words
                    old_records.append((oldrec, good))
                    calls.append({"event": event["dedup_key"], "label": label, "block": hex(block), "old": old, "latest": latest,
                                  "old_seq": oldrec["cumulative_seq"], "latest_seq": latestrec["cumulative_seq"],
                                  "verified": good, "old_error": oldrec["error"], "latest_error": latestrec["error"]})
                block_obj, brec = rpc_with_endpoint_fallback(client, "eth_getBlockByNumber", [hex(block), False], FALLBACK_RPC)
                has_hash = isinstance(block_obj, dict) and bool(block_obj.get("hash"))
                timestamp = int(block_obj["timestamp"], 16) if has_hash and block_obj.get("timestamp") else None
                receipt, receipt_rec = rpc_with_endpoint_fallback(client, "eth_getTransactionReceipt", [event["txhash"]], FALLBACK_RPC)
                receipt_ok = (has_hash and isinstance(receipt, dict) and receipt.get("blockHash") == block_obj.get("hash")
                              and int(receipt.get("blockNumber") or "0x0", 16) == block
                              and str(receipt.get("transactionHash", "")).lower() == event["txhash"].lower()
                              and int(receipt.get("transactionIndex") or "0x0", 16) == int(event["tx_index"]))
                receipt_log_ok = False
                if receipt_ok:
                    receipt_log_ok = any(str(log.get("address", "")).lower() == MORPHO_BASE.lower()
                        and len(log.get("topics", [])) >= 4
                        and str(log["topics"][0]).lower() == LIQUIDATION_TOPICS["liquidate"]
                        and str(log["topics"][1]).lower() == mid.lower()
                        and str(log["topics"][3]).lower() == ("0x" + word(event["borrower"])[-64:]).lower()
                        and int(log.get("logIndex", "0x0"), 16) == int(event["event_id"])
                        for log in receipt.get("logs", []))
                pre, prerec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": MORPHO_BASE,
                    "data": "0x93c52062" + mid[2:] + word(event["borrower"])}, hex(block - 1)], FALLBACK_RPC)
                pre_words = decode_words(pre)
                raw_logs, logsrec = rpc_with_endpoint_fallback(client, "eth_getLogs", [{"address": MORPHO_BASE,
                    "fromBlock": hex(block), "toBlock": hex(block), "topics": [None, mid]}], FALLBACK_RPC)
                block_deltas = borrower_log_deltas(raw_logs or [], mid, event["borrower"]) if isinstance(raw_logs, list) else []
                reconstructed = pre_words[1] if len(pre_words) >= 3 else None
                if reconstructed is not None:
                    for item in block_deltas:
                        reconstructed += item["share_delta"]
                reconstruct_ok = reconstructed is not None and len(decoded.get("position", [])) == 3 and reconstructed == decoded["position"][1]
                params = decoded.get("params", [])
                params_ok = (len(params) == 5 and "0x" + word(params[0])[-40:] == sample_source["loan_asset"].lower()
                             and "0x" + word(params[1])[-40:] == sample_source["collateral_asset"].lower())
                market = decoded.get("market", [])
                market_ok = (len(market) == 6 and timestamp is not None and 0 < market[4] <= timestamp
                             and timestamp == int(event["timestamp"]))
                checks = {"block_hash": has_hash, "receipt_block_tx_order": receipt_ok, "receipt_log_matches_source": receipt_log_ok,
                          "market_last_update_valid": market_ok, "market_params_match_source_tokens": params_ok,
                          "position_reconstructed_from_block_logs": reconstruct_ok}
                sample_ok = all(good for _, good in old_records) and all(checks.values())
                gate_ok = gate_ok and sample_ok
                for oldrec, _ in old_records:
                    oldrec["historical_verified"] = sample_ok
                calls.append({"event": event["dedup_key"], "label": "block_hash", "block": hex(block),
                              "hash": block_obj.get("hash") if has_hash else None, "timestamp": timestamp,
                              "record_seq": brec["cumulative_seq"], "checks": checks, "sample_verified": sample_ok,
                              "reconstructed_block_end_borrow_shares": str(reconstructed) if reconstructed is not None else "UNKNOWN",
                              "block_log_count_for_position": len(block_deltas), "receipt_record_seq": receipt_rec["cumulative_seq"],
                              "pre_position_record_seq": prerec["cumulative_seq"], "block_logs_record_seq": logsrec["cumulative_seq"]})
        else:
            calls.append({"label": "history_state_smoke", "skipped": True,
                          "reason": "chainId 8453 and deployed Morpho code must both be verified before historical eth_call"})
        gate = {"status": "VERIFIED" if gate_ok else "BLOCKED_HISTORY", "endpoint_initial": public_endpoint(endpoint0),
                "endpoint_final": public_endpoint(client.endpoint), "chain_id": chain_id, "chain_id_ok": chain_ok,
                "morpho_code_bytes": (len(code) - 2) // 2 if code else None, "morpho_code_present": code_ok,
                "chain_record_seq": chain_rec["cumulative_seq"], "code_record_seq": code_rec["cumulative_seq"],
                "calls": calls, "total_http_including_prior": client.count,
                "unique_attempts_this_repair": client.unique_attempt}
        if gate_ok and not smoke_only:
            for row in records:
                event = row["event"]
                mid, borrower, block = event["market_id"], event["borrower"], int(event["block"])
                position_call = "0x93c52062" + mid[2:] + word(borrower)
                pre, prerec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": MORPHO_BASE, "data": position_call}, hex(block - 1)], FALLBACK_RPC)
                pre_words = decode_words(pre)
                event_log_index = int(event["event_id"])
                for delta in (1, 2, 3):
                    target_block = block + delta
                    tag, values = hex(target_block), {}
                    for label, data in (("market", "0x5c60e39a" + mid[2:]), ("position", position_call),
                                        ("params", "0x2c3c9157" + mid[2:])):
                        value, rec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": MORPHO_BASE, "data": data}, tag], FALLBACK_RPC)
                        values[label] = {"raw": value, "words": decode_words(value), "record_seq": rec["cumulative_seq"], "error": rec["error"]}
                    block_obj, blockrec = rpc_with_endpoint_fallback(client, "eth_getBlockByNumber", [tag, False], FALLBACK_RPC)
                    timestamp = int(block_obj["timestamp"], 16) if isinstance(block_obj, dict) and block_obj.get("timestamp") else None
                    params_words = values["params"]["words"]
                    pos, market = values["position"]["words"], values["market"]["words"]
                    valid = len(pos) >= 3 and len(market) >= 6 and len(params_words) >= 5 and timestamp is not None
                    rate_raw = None
                    raterec = None
                    price_raw = None
                    pricerec = None
                    rate = None
                    price = None
                    if valid:
                        oracle_addr = "0x" + word(params_words[2])[-40:]
                        irm_addr = "0x" + word(params_words[3])[-40:]
                        lltv = params_words[4]
                        price_raw, pricerec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, tag], FALLBACK_RPC)
                        price_words = decode_words(price_raw)
                        price = price_words[0] if price_words else None
                        if int(irm_addr, 16) == 0:
                            rate = 0
                        else:
                            irm_data = "0x8c00bf6b" + "".join(word(x) for x in params_words[:5] + market[:6])
                            rate_raw, raterec = rpc_with_endpoint_fallback(client, "eth_call", [{"to": irm_addr, "data": irm_data}, tag], FALLBACK_RPC)
                            rate_words = decode_words(rate_raw)
                            rate = rate_words[0] if rate_words else None
                        values["oracle_price"] = {"raw": price_raw, "words": price_words, "record_seq": pricerec["cumulative_seq"], "error": pricerec["error"]}
                        values["borrow_rate_wad"] = {"raw": rate_raw, "value": str(rate) if rate is not None else "UNKNOWN",
                            "record_seq": raterec["cumulative_seq"] if raterec else None,
                            "error": raterec["error"] if raterec else None}
                    log_params = [{"address": MORPHO_BASE, "fromBlock": hex(block), "toBlock": tag,
                                   "topics": [None, mid]}]
                    logs, logsrec = rpc_with_endpoint_fallback(client, "eth_getLogs", log_params, FALLBACK_RPC)
                    deltas = borrower_log_deltas(logs or [], mid, borrower) if isinstance(logs, list) else []
                    selected_log = next((x for x in deltas if x["log_index"] == event_log_index), None)
                    pre_shares = pre_words[1] if len(pre_words) >= 3 else None
                    before_shares, after_selected, event_pre_shares, others_after, bad_debt_after = pre_shares, False, None, 0, 0
                    for item in deltas:
                        is_selected = item["log_index"] == event_log_index and item["tx_hash"] and item["tx_hash"].lower() == event["txhash"].lower()
                        if not after_selected and is_selected:
                            event_pre_shares = before_shares
                            after_selected = True
                            continue
                        if not after_selected:
                            before_shares = max(0, before_shares + item["share_delta"]) if before_shares is not None else None
                        elif item["kind"] == "liquidate":
                            others_after += item["repaid_shares"]
                            bad_debt_after += item["bad_debt_shares"]
                    event_matches = (selected_log is not None and selected_log["tx_hash"]
                                     and selected_log["tx_hash"].lower() == event["txhash"].lower()
                                     and selected_log["tx_index"] == int(event["tx_index"]))
                    borrow_assets = hf = max_borrow = interest = None
                    if valid and rate is not None and price is not None:
                        borrow_assets_total, _ = accrued_market_totals(market, rate, timestamp)
                        interest = borrow_assets_total - market[2]
                        hf, borrow_assets, max_borrow = health_factor_wad(pos[2], price, lltv, pos[1], borrow_assets_total, market[3])
                    row["delta"][str(delta)] = {"state": "READ" if valid else "UNKNOWN", "block": tag,
                        "position": values["position"], "market": values["market"],
                        "remaining_borrow_shares": str(pos[1]) if valid else "UNKNOWN",
                        "remaining_collateral_raw": str(pos[2]) if valid else "UNKNOWN",
                        "market_last_update": market[4] if valid else "UNKNOWN", "block_timestamp": timestamp,
                        "market_params": values["params"], "oracle_price": values.get("oracle_price", {"value": "UNKNOWN"}),
                        "borrow_rate_wad": values.get("borrow_rate_wad", {"value": "UNKNOWN"}),
                        "interest_accrued_raw": str(interest) if interest is not None else "UNKNOWN",
                        "remaining_borrow_assets_raw": str(borrow_assets) if borrow_assets is not None else "UNKNOWN",
                        "max_borrow_raw": str(max_borrow) if max_borrow is not None else "UNKNOWN",
                        "hf_wad": str(hf) if hf is not None else "UNKNOWN", "hf": "UNKNOWN" if hf is None else format_wad(hf),
                        "pre_event_borrow_shares": str(event_pre_shares) if event_pre_shares is not None else "UNKNOWN",
                        "selected_event_repaid_shares": str(selected_log["repaid_shares"]) if event_matches else "UNKNOWN",
                        "selected_event_bad_debt_shares": str(selected_log["bad_debt_shares"]) if event_matches else "UNKNOWN",
                        "selected_log_verified": bool(event_matches), "same_block_and_later_position_logs": deltas,
                        "other_liquidated_shares_after_event": str(others_after) if event_matches else "UNKNOWN",
                        "other_bad_debt_shares_after_event": str(bad_debt_after) if event_matches else "UNKNOWN",
                        "debt_share_ceiling": str(pos[1]) if valid else "UNKNOWN",
                        "reachable_upper_bound": "UNKNOWN", "captured_shares": "UNKNOWN", "quote": "UNKNOWN",
                        "pre_event_position_record_seq": prerec["cumulative_seq"], "log_query_record_seq": logsrec["cumulative_seq"],
                        "block_record_seq": blockrec["cumulative_seq"],
                        "reason": "remaining position/HF use historical state and Morpho integer math; executable reachability, historical route quote, and our captured shares require separate evidence"}
            gate["total_http_including_prior"] = client.count
            gate["unique_attempts_this_repair"] = client.unique_attempt
        else:
            for row in records:
                for state in row["delta"].values():
                    state["state"] = "BLOCKED_HISTORY"
                    state["reason"] = "historical state gate failed; no delta inference"
        (out / "history_smoke.json").write_text(json.dumps({"calls": calls, "gate": gate}, indent=2))
    else:
        gate = {"status": "NOT_RUN", "chain_id": "UNKNOWN", "morpho_code_present": "UNKNOWN",
                "reason": "offline mode cannot establish chain identity or code presence"}
    sample_doc = {"window_utc": ["2026-10-08T15:00:00Z", "2026-10-08T18:00:00Z"],
                  "population_n": sum(1 for r in events if r.get("chain_id") == CHAIN_ID and START <= int(r["timestamp"]) < END),
                  "sample_n": len(records), "sampling": "six chronological strata; five raw repayment-amount quantile targets per stratum; market-diverse deterministic nearest-rank picks; sorted by timestamp/tx/log",
                  "amount_strata_are_economic": False, "records": records}
    (out / "pilot_30x3.json").write_text(json.dumps(sample_doc, indent=2))
    (out / "history_gate.json").write_text(json.dumps(gate, indent=2))
    key2_rows = [json.loads(x) for x in KEY2_JOURNAL.read_text().splitlines()] if KEY2_JOURNAL.exists() else []
    rpc_rows = [json.loads(x) for x in (out / "rpc_request_ledger.jsonl").read_text().splitlines()] if (out / "rpc_request_ledger.jsonl").exists() else []
    status_counts = {state: sum(1 for row in records for item in row["delta"].values() if item.get("state") == state)
                     for state in sorted({item.get("state", "UNKNOWN") for row in records for item in row["delta"].values()})}
    (out / "source_manifest.json").write_text(json.dumps({"input_manifest_sha256": sha256(source / "manifest.json"),
        "events_rawall_sha256": sha256(source / "events_rawall.jsonl"), "request_ledger_sha256": sha256(source / "request_ledger.jsonl"),
        "source_manifest_files": evidence["expected"],
        "sample_sha256": sha256(out / "pilot_30x3.json"),
        "history_gate_sha256": sha256(out / "history_gate.json"),
        "history_smoke_sha256": sha256(out / "history_smoke.json") if (out / "history_smoke.json").exists() else None,
        "rpc_ledger_sha256": sha256(out / "rpc_request_ledger.jsonl") if (out / "rpc_request_ledger.jsonl").exists() else None,
        "prior_ledger_audit_sha256": sha256(out / "prior_ledger_audit.json"), "stdout_path": "stdout.log",
        "sample_n": len(records), "delta_targets": 90, "delta_states": status_counts,
        "key2_request_count_this_output": len(rpc_rows), "key2_cu_reserved_shared": sum(int(x.get("cu_reserved", 0)) for x in key2_rows),
        "key2_request_count_shared": len(key2_rows),
        "key2_journal_sha256": sha256(KEY2_JOURNAL) if KEY2_JOURNAL.exists() else None,
        "rpc_status_counts": {str(status): sum(1 for x in rpc_rows if str(x.get("http_status")) == status)
                               for status in sorted({str(x.get("http_status")) for x in rpc_rows})},
        "rows": len(events)}, indent=2))
    if do_rpc:
        gate = redact_obj(gate, secret)
    return gate


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument("--source", type=pathlib.Path, default=SOURCE)
    parser.add_argument("--no-rpc", action="store_true")
    parser.add_argument("--smoke-only", action="store_true")
    args = parser.parse_args()
    gate = build(args.out, args.source, not args.no_rpc, args.smoke_only)
    pilot = json.loads((args.out / "pilot_30x3.json").read_text())
    deltas = [item for row in pilot["records"] for item in row["delta"].values()]
    journal = [json.loads(x) for x in KEY2_JOURNAL.read_text().splitlines()] if KEY2_JOURNAL.exists() else []
    ledger = [json.loads(x) for x in (args.out / "rpc_request_ledger.jsonl").read_text().splitlines()] if (args.out / "rpc_request_ledger.jsonl").exists() else []
    summary = {"gate": gate.get("status"), "actual_events": len(pilot["records"]), "delta_targets": len(deltas),
               "delta_status_counts": {s: sum(1 for x in deltas if x.get("state") == s) for s in sorted({x.get("state") for x in deltas})},
               "key2_requests_in_output": len(ledger), "key2_cu_reserved_shared": sum(int(x.get("cu_reserved", 0)) for x in journal),
               "key2_requests_reserved_shared": len(journal),
               "key2_cu_remaining": KEY2_LIMIT_CU - sum(int(x.get("cu_reserved", 0)) for x in journal),
               "remaining_gaps": ["historical execution quote/net remain UNKNOWN without proven historical route and FX/L1 evidence",
                                  "captured shares and executable reachability remain UNKNOWN"],
               "output": str(args.out)}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
