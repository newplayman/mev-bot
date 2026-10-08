"""Bounded read-only T-002 probe. Output contains endpoint aliases, never URLs."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.base.rpc_pool import Endpoint, RpcCallError, RpcPool, read_env_file

ENV_PATH = Path.home() / ".config/mev-research/base_rpc.env"
OUT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-002/T002_CAPABILITY_PROBE.json")


def run_one(alias, chain, url):
    expected = 8453 if chain == "base" else 10
    ep = Endpoint(alias, chain, url, rps=0.5,
                  budget_group="alchemy_account" if alias.startswith("alchemy") else None,
                  expected_chain_id=expected)
    pool = RpcPool([ep], start_rps=0.5)
    def call(method, params):
        try:
            return True, pool.call(chain, method, params, timeout=3, retries=0)
        except RpcCallError as exc:
            return False, str(exc)
        except HTTPError as exc:
            return False, f"HTTPError_{exc.code}"
        except Exception as exc:
            return False, type(exc).__name__

    rec = {"chain": chain, "expected_chain_id": expected,
           "endpoint_host": urlsplit(url).hostname,
           "http": {}, "log_spans": {}, "history": {}, "trace": {}, "rps_sample": {}}
    # The OpenRPC call happens before any other probe; do not trust chain labels in env names.
    ep.calls["eth_chainId"] += 1
    try:
        check = pool.transport(url, {"jsonrpc": "2.0", "id": 1,
                                     "method": "eth_chainId", "params": []}, 3)
        chain_id = int(check["result"], 16) if "result" in check else None
        rec["http"]["chain_id"] = chain_id
        if chain_id != expected:
            rec["http"]["chain_status"] = "chain_id_mismatch; remaining probes skipped"
            rec["disabled_reason"] = "chain_id_mismatch"
            rec["calls_by_method"] = dict(ep.calls)
            rec["estimated_cu"] = ep.estimated_cu
            pool.close()
            return alias, rec
        ep.verified_chain_id = chain_id
    except Exception as exc:
        rec["http"]["chain_id"] = None
        rec["http"]["chain_status"] = f"check_failed_{type(exc).__name__}"
        rec["calls_by_method"] = dict(ep.calls)
        rec["estimated_cu"] = ep.estimated_cu
        pool.close()
        return alias, rec
    ok, val = call("eth_blockNumber", [])
    head = int(val, 16) if ok and isinstance(val, str) and val.startswith("0x") else None
    rec["http"]["head"] = val if ok else {"error_type": val}
    if head is not None:
        weth = "0x4200000000000000000000000000000000000006"
        ok, code = call("eth_getCode", [weth, hex(head)])
        rec["http"]["code_nonempty"] = bool(ok and code not in ("0x", "0x0")) if ok else None
        rec["http"]["code_status"] = "ok" if ok else code
        for span in (1, 10, 11, 100, 1000):
            ok, logs = call("eth_getLogs", [{"fromBlock": hex(max(0, head-span+1)),
                                             "toBlock": hex(head), "address": weth}])
            rec["log_spans"][str(span)] = {"ok": ok,
                "returned": len(logs) if ok and isinstance(logs, list) else None,
                "status": "ok" if ok else logs}
        old = max(1, head - 100000)
        ok, result = call("eth_call", [{"to": weth, "data": "0x313ce567"}, hex(old)])
        rec["history"] = {"requested_block_offset": head-old, "eth_call_ok": ok,
                           "status": "ok" if ok else result}
        ok, block = call("eth_getBlockByNumber", ["latest", True])
        txs = block.get("transactions", []) if ok and isinstance(block, dict) else []
        rec["trace"]["sample_txs_in_head"] = len(txs) if ok else None
        if txs:
            txhash = txs[0].get("hash") if isinstance(txs[0], dict) else txs[0]
            ok, result = call("debug_traceTransaction", [txhash, {}])
            rec["trace"]["debug_traceTransaction_ok"] = ok
            rec["trace"]["status"] = "ok" if ok else result
            ok, result = call("trace_transaction", [txhash])
            rec["trace"]["trace_transaction_ok"] = ok
            rec["trace"]["trace_transaction_status"] = "ok" if ok else result
        else:
            rec["trace"]["status"] = "not_tested_no_sample_tx" if ok else "block_lookup_failed"
    started = time.monotonic()
    successes = 0
    for _ in range(3):
        ok, _ = call("eth_blockNumber", [])
        successes += int(ok)
    elapsed = max(time.monotonic() - started, .001)
    rec["rps_sample"] = {"requests": 3, "successes": successes,
        "elapsed_seconds": round(elapsed, 3), "observed_rps": round(successes/elapsed, 3),
        "interpretation": "bounded sample; not a stable capacity claim"}
    rec["calls_by_method"] = dict(ep.calls)
    rec["estimated_cu"] = ep.estimated_cu
    rec["quota_state"] = "known published free monthly cap; account baseline unknown" if alias.startswith("alchemy") else "unknown"
    rec.setdefault("estimated_cu", ep.estimated_cu)
    rec.setdefault("calls_by_method", dict(ep.calls))
    pool.close()
    return alias, rec


def main():
    env = read_env_file(ENV_PATH)
    targets = [("alchemy_base", "base", env.get("RPC_BASE_ALCHEMY_HTTP")),
               ("alchemy_op", "optimism", env.get("RPC_OP_ALCHEMY_HTTP")),
               ("base_public", "base", "https://mainnet.base.org"),
               ("op_public", "optimism", "https://mainnet.optimism.io")]
    targets = [t for t in targets if t[2]]
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        results = dict(pool.map(lambda t: run_one(*t), targets))
    payload = {"started_date_utc": time.strftime("%Y-%m-%d", time.gmtime()),
        "bounds": {"rps_per_endpoint": .5, "max_log_span": 1000,
                   "logs_filter": "single canonical WETH address", "historical_eth_call_offset": 100000,
                   "trace_transactions_per_endpoint": 1, "private_ws": "not probed (WS vars excluded by user scope)"},
        "providers": results}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    summary = {alias: {"chain_id": rec["http"].get("chain_id"), "head": rec["http"].get("head"),
                       "log_spans": rec["log_spans"], "history": rec["history"],
                       "trace": rec["trace"], "rps_sample": rec["rps_sample"],
                       "estimated_cu": rec.get("estimated_cu", 0)} for alias, rec in results.items()}
    print(json.dumps({"saved": str(OUT), "providers": summary}, indent=2))


if __name__ == "__main__":
    main()
