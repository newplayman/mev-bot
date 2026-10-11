#!/usr/bin/env python3
"""Refresh official RH account data, compare the approved canonical RPC, and update R046 price/nonce."""
from __future__ import annotations
import argparse
import datetime as dt
import decimal
import fcntl
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path
from contextlib import contextmanager

OFFICIAL_RPC = "https://rpc.mainnet.chain.robinhood.com"
COINBASE = "https://api.coinbase.com/v2/prices/ETH-USD/spot"
EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
LOCAL_RPC = "http://127.0.0.1:8547"
RPC_LEASE = Path.home() / "mev-research/liq/family-node-shared.lock"


@contextmanager
def shared_rpc_lease():
    fd = os.open(RPC_LEASE, os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise
        yield
    finally:
        try: fcntl.flock(fd, fcntl.LOCK_UN)
        finally: os.close(fd)


def local_head_gate(opener=urllib.request.urlopen, now_epoch=None, lease_held=False) -> dict:
    """Require RH chain 4663, eth_syncing false, and a latest block no older than 10s."""
    fixed_now = now_epoch is not None
    now_epoch = time.time() if not fixed_now else float(now_epoch)
    observed = dt.datetime.fromtimestamp(now_epoch, dt.timezone.utc).isoformat()
    try:
        def call(method, params):
            request = urllib.request.Request(endpoint,
                data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params},
                                separators=(",", ":")).encode(),
                headers={"Content-Type":"application/json"})
            with opener(request, timeout=3) as response:
                payload = json.loads(response.read())
            if not isinstance(payload, dict) or payload.get("error") or "result" not in payload:
                raise ValueError("rpc_result_unknown")
            return payload["result"]
        endpoint = LOCAL_RPC
        if lease_held:
            chain_raw = call("eth_chainId", [])
            syncing = call("eth_syncing", [])
            block = call("eth_getBlockByNumber", ["latest", False])
        else:
            with shared_rpc_lease():
                chain_raw = call("eth_chainId", [])
                syncing = call("eth_syncing", [])
                block = call("eth_getBlockByNumber", ["latest", False])
        if not isinstance(chain_raw, str) or not chain_raw.startswith("0x"):
            raise ValueError("chain_id_invalid")
        chain_id = int(chain_raw, 16)
        if chain_id != 4663:
            raise ValueError("wrong_chain")
        if type(syncing) is not bool:
            raise ValueError("syncing_unknown")
        if not isinstance(block, dict) or not isinstance(block.get("number"), str) or not isinstance(block.get("timestamp"), str):
            raise ValueError("latest_block_invalid")
        if not block["number"].startswith("0x") or not block["timestamp"].startswith("0x"):
            raise ValueError("latest_block_hex_invalid")
        block_number, block_timestamp = int(block["number"], 16), int(block["timestamp"], 16)
        checked_now = now_epoch if fixed_now else time.time()
        observed = dt.datetime.fromtimestamp(checked_now, dt.timezone.utc).isoformat()
        age = checked_now - block_timestamp
        base = {"chain_id":chain_id,"syncing":syncing,"block_number":block_number,
                "block_timestamp":block_timestamp,"age_seconds":age,"max_age_seconds":10,
                "observed_utc":observed}
        if age < 0:
            return {"status":"UNKNOWN","reason":"future_block_timestamp",**base}
        if syncing or age > 10:
            return {"status":"PAUSE","reason":"node_syncing" if syncing else "latest_block_stale",**base}
        return {"status":"PASS",**base}
    except BlockingIOError:
        return {"status":"PAUSE","reason":"shared_rpc_lease_busy","chain_id":None,
                "syncing":None,"block_number":None,"block_timestamp":None,
                "age_seconds":None,"max_age_seconds":10,"observed_utc":observed}
    except Exception as exc:
        return {"status":"UNKNOWN","reason":"local_head_gate_error","chain_id":None,
                "syncing":None,"block_number":None,"block_timestamp":None,
                "age_seconds":None,"max_age_seconds":10,"observed_utc":observed,
                "error_type":type(exc).__name__}


def wait_for_local_head_gate(deadline_epoch, *, gate=local_head_gate, clock=time.time,
                             sleep=time.sleep, checkpoint=None) -> dict:
    samples = []
    while True:
        result = gate()
        samples.append(result)
        if checkpoint:
            checkpoint(result, len(samples))
        if result.get("status") == "PASS":
            return {**result, "gate_samples": samples}
        remaining = float(deadline_epoch) - clock()
        if remaining <= 0:
            return {**result, "gate_samples": samples, "deadline_expired": True}
        sleep(min(60.0, remaining))


def run_gated_action(action, deadline_epoch, *, gate=local_head_gate,
                     lease=shared_rpc_lease, clock=time.time, sleep=time.sleep,
                     checkpoint=None):
    """Run an RPC batch only under a freshly rechecked lease; release lease between retries."""
    sample_n = 0
    while True:
        first = gate()
        sample_n += 1
        if checkpoint: checkpoint(first, sample_n)
        if first.get("status") == "PASS":
            try:
                lease_context = lease()
                lease_context.__enter__()
            except BlockingIOError:
                first = {"status":"PAUSE","reason":"shared_rpc_lease_busy"}
            except OSError as exc:
                first = {"status":"UNKNOWN","reason":"shared_rpc_lease_unavailable",
                         "error_type":type(exc).__name__}
            else:
                try:
                    fresh = gate(lease_held=True)
                    sample_n += 1
                    if checkpoint: checkpoint(fresh, sample_n)
                    if fresh.get("status") == "PASS":
                        return action(), fresh
                    first = fresh
                finally:
                    lease_context.__exit__(None,None,None)
        remaining = float(deadline_epoch) - clock()
        if remaining <= 0:
            return None, {**first,"deadline_expired":True,"gate_sample_n":sample_n}
        sleep(min(60.0, remaining))


def rpc_read(url: str, source: str, method: str, params: list, evidence_dir: Path,
             deadline_epoch: float) -> dict:
    request_doc = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    request = urllib.request.Request(url, data=json.dumps(request_doc, separators=(",", ":")).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "r046-readonly-preflight/1"})
    if time.time() >= deadline_epoch:
        raise TimeoutError("readonly_rpc_deadline_expired")
    raw = urllib.request.urlopen(request, timeout=min(12, max(0.1, deadline_epoch-time.time()))).read()
    suffix = f"-{params[1]}" if method == "eth_getTransactionCount" and len(params) > 1 else ""
    (evidence_dir / f"{source}-{method}{suffix}.raw.json").write_bytes(raw + b"\n")
    doc = json.loads(raw)
    if doc.get("error") or "result" not in doc:
        raise ValueError(f"{source}_{method}_unknown")
    return doc


def read_account(url: str, source: str, evidence_dir: Path, deadline_epoch: float) -> dict:
    calls = [("eth_chainId", []), ("eth_getTransactionCount", [EOA, "latest"]),
             ("eth_getTransactionCount", [EOA, "pending"]), ("eth_getBalance", [EOA, "latest"])]
    docs = {}
    for method, params in calls:
        suffix = {"eth_chainId": "chainId", "eth_getBalance": "balance"}.get(method)
        if suffix is None:
            suffix = "nonce_latest" if params[1] == "latest" else "nonce_pending"
        docs[suffix] = rpc_read(url, source, method, params, evidence_dir, deadline_epoch)
    return {name: int(doc["result"], 16) for name, doc in docs.items()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--deadline-utc", required=True)
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    deadline = dt.datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00")).timestamp()
    config = json.loads(args.config.read_text())
    canonical = config.get("canonical_rpc")
    if (not isinstance(canonical, dict) or canonical.get("auth") != {"type": "none"}
            or not isinstance(canonical.get("endpoint"), str) or not canonical["endpoint"].startswith("https://")):
        raise SystemExit("approved_canonical_endpoint_or_auth_invalid")
    canonical_ref = (canonical["endpoint"], json.dumps(canonical["auth"], sort_keys=True))

    official = read_account(OFFICIAL_RPC, "official", args.evidence_dir, deadline)
    canonical_values = read_account(canonical["endpoint"], "canonical", args.evidence_dir, deadline)
    fee_doc = rpc_read(OFFICIAL_RPC, "official", "eth_gasPrice", [], args.evidence_dir, deadline)
    block_doc = rpc_read(OFFICIAL_RPC, "official", "eth_getBlockByNumber", ["latest", False], args.evidence_dir, deadline)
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
        **canonical_values, "observed_utc": observed,
        "key_opened": False}, indent=2) + "\n")
    result = {"status": "PASS", "official": official,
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
