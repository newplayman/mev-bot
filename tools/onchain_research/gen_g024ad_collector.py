#!/usr/bin/env python3
"""Bounded, read-only public RPC survey for G024AD EVM chains.

All RPC request/response evidence is stored outside the repository. Economic
closure conclusions are delegated exclusively to cycle_closure.analyze.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze

CHAINS = {
    "cronos_zkevm": {"chain_id": 388, "url": "https://mainnet.zkevm.cronos.org"},
    "zetachain": {"chain_id": 7000, "url": "https://zetachain-mainnet.public.blastapi.io"},
    "morph": {"chain_id": 2818, "url": "https://rpc-bgw.morph.network"},
}
SIGS = [
    "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Swap(address,address,int256,int256,uint160,uint128,int24)",
]
TOPICS = ["0x" + keccak256(s.encode()).hex() for s in SIGS]
V4_SIG = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"
V4_TOPIC = "0x" + keccak256(V4_SIG.encode()).hex()
GLOBAL_LAST = [0.0]
GLOBAL_HALT = [False]


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def hx(v: Any) -> int | None:
    return int(v, 16) if isinstance(v, str) and v.startswith("0x") else None


class RPC:
    def __init__(self, chain: str, root: Path, budget: int = 1500):
        self.chain, self.cfg, self.root, self.budget = chain, CHAINS[chain], root, budget
        self.ledger = root / "ledger" / f"{chain}.jsonl"
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.raw = root / "raw" / chain
        self.raw.mkdir(parents=True, exist_ok=True)
        self.rows = [json.loads(s) for s in self.ledger.read_text().splitlines() if s.strip()] if self.ledger.exists() else []
        dispatched = {r["request_id"]: r for r in self.rows if r.get("state") == "pre"}
        self.count = len(dispatched)
        self.seq = max((int(x.rsplit("-", 1)[1]) for x in dispatched), default=0)
        self.last = 0.0
        if any(r.get("status_code") == 429 for r in self.rows):
            GLOBAL_HALT[0] = True
        self._restore_throttle()

    def _restore_throttle(self) -> None:
        this_times = [r.get("request_utc") for r in self.rows if r.get("state") == "pre" and r.get("request_utc")]
        all_times: list[str] = []
        any_429 = False
        for path in (self.root / "ledger").glob("*.jsonl"):
            try:
                for line in path.read_text().splitlines():
                    r = json.loads(line)
                    if r.get("state") == "pre" and r.get("request_utc"):
                        all_times.append(r["request_utc"])
                    any_429 |= r.get("status_code") == 429
            except (OSError, ValueError):
                continue
        if any_429:
            GLOBAL_HALT[0] = True
        mono = time.monotonic()
        now = datetime.now(timezone.utc)
        if this_times:
            age = max(0.0, (now - datetime.fromisoformat(max(this_times))).total_seconds())
            self.last = mono - age
        if all_times:
            age = max(0.0, (now - datetime.fromisoformat(max(all_times))).total_seconds())
            GLOBAL_LAST[0] = max(GLOBAL_LAST[0], mono - age)

    def call(self, method: str, params: list, span=None):
        if GLOBAL_HALT[0]:
            raise RuntimeError("task halted after HTTP/RPC rate-limit evidence")
        if self.count >= self.budget:
            raise RuntimeError("per-chain RPC budget exhausted")
        wait = max(1.01 - (time.monotonic() - self.last), 0.34 - (time.monotonic() - GLOBAL_LAST[0]), 0.0)
        if wait:
            time.sleep(wait)
        self.seq += 1
        rid = f"{self.chain}-{self.seq:06d}"
        self.count += 1
        pre = {"request_id": rid, "chain": self.chain, "method": method, "block_span": span,
               "request_utc": utc(), "state": "pre"}
        with self.ledger.open("a") as f:
            f.write(json.dumps(pre) + "\n"); f.flush()
        GLOBAL_LAST[0] = self.last = time.monotonic()
        body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
        data = b""; status = None; err = None
        req = urllib.request.Request(self.cfg["url"], data=body,
            headers={"Content-Type": "application/json", "User-Agent": "G024AD-public-survey/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                status, data = response.status, response.read()
        except urllib.error.HTTPError as e:
            status, data, err = e.code, e.read(), f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        path = None
        if data:
            path = self.raw / f"{rid}.body"
            if path.exists():
                raise RuntimeError(f"refusing to overwrite raw body {path}")
            path.write_bytes(data)
        sha = hashlib.sha256(data).hexdigest() if data else None
        try:
            parsed = json.loads(data) if data else None
        except Exception as e:
            parsed = None; err = err or f"invalid JSON: {e}"
        if isinstance(parsed, dict) and parsed.get("error"):
            err = f"RPC error: {parsed['error']}"
            msg = str(parsed["error"]).lower()
            if "rate limit" in msg or "too many requests" in msg:
                GLOBAL_HALT[0] = True
        if status == 429:
            GLOBAL_HALT[0] = True
        post = {**pre, "state": "post", "response_utc": utc(), "status_code": status,
                "raw_path": str(path) if path else None, "raw_sha256": sha, "error": err}
        with self.ledger.open("a") as f:
            f.write(json.dumps(post) + "\n"); f.flush()
        self.rows.append(post)
        if err:
            raise RuntimeError(f"{rid} {method}: {err}")
        if not isinstance(parsed, dict) or "result" not in parsed:
            raise RuntimeError(f"{rid} {method}: missing JSON-RPC result")
        return parsed["result"]


def boundary(rpc: RPC, latest_num: int, latest_ts: int, target_ts: int) -> int:
    """Bracket the wall-clock target using observed block timestamps only."""
    hi = latest_num
    hi_ts = latest_ts
    distance = 1
    lo = max(0, latest_num - distance)
    lo_ts = None
    while True:
        block = rpc.call("eth_getBlockByNumber", [hex(lo), False], [lo, lo])
        lo_ts = hx((block or {}).get("timestamp"))
        if lo_ts is None:
            raise RuntimeError(f"timestamp boundary unavailable at block {lo}")
        if lo_ts <= target_ts or lo == 0:
            break
        hi, hi_ts = lo, lo_ts
        distance *= 2
        lo = max(0, latest_num - distance)
    if lo_ts > target_ts:
        return lo
    while lo < hi:
        mid = (lo + hi) // 2
        block = rpc.call("eth_getBlockByNumber", [hex(mid), False], [mid, mid])
        ts = hx((block or {}).get("timestamp"))
        if ts is None:
            raise RuntimeError(f"boundary timestamp UNKNOWN at block {mid}")
        if ts < target_ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


def shape(log: dict) -> bool:
    topics = [str(t).lower() for t in log.get("topics", [])]
    data = log.get("data")
    if len(topics) != 3 or not isinstance(data, str) or not data.startswith("0x"):
        return False
    return (topics[0] == TOPICS[0] and len(data) == 258) or (topics[0] == TOPICS[1] and len(data) == 322)


def v4_shape(log: dict) -> bool:
    topics = [str(t).lower() for t in log.get("topics", [])]
    data = log.get("data")
    return len(topics) == 3 and topics[0] == V4_TOPIC and isinstance(data, str) and data.startswith("0x") and len(data) == 386


def run_chain(chain: str, root: Path, max_candidates: int, fee_blocks: int) -> dict:
    rpc = RPC(chain, root)
    attempt = utc().replace(":", "").replace("+00:00", "Z")
    out = root / "runs" / attempt / chain
    out.mkdir(parents=True, exist_ok=False)
    result = {"chain": chain, "endpoint": rpc.cfg["url"], "started_utc": utc(), "first_snapshot": None,
              "window": None, "candidate_count": "UNKNOWN", "receipt_sample_count": 0,
              "requests_start_cumulative": rpc.count, "errors": []}
    try:
        cid = hx(rpc.call("eth_chainId", []))
        latest = rpc.call("eth_getBlockByNumber", ["latest", False])
        number, latest_ts = hx(latest.get("number")), hx(latest.get("timestamp"))
        result["first_snapshot"] = {"chainId": cid, "latest_number": number, "latest_timestamp": latest_ts,
                                     "observed_utc": result["started_utc"]}
        if cid != rpc.cfg["chain_id"]:
            raise RuntimeError(f"chainId expected {rpc.cfg['chain_id']}, got {cid}")
        if number is None or latest_ts is None:
            raise RuntimeError("latest block number/timestamp UNKNOWN")
        start = boundary(rpc, number, latest_ts, latest_ts - 3600)
        first = rpc.call("eth_getBlockByNumber", [hex(start), False], [start, start])
        start_ts = hx(first.get("timestamp"))
        if start_ts is None:
            raise RuntimeError("window start timestamp UNKNOWN")
        logs, v4logs = [], []
        for lo in range(start, number + 1, 1000):
            hi = min(number, lo + 999)
            logs.extend(rpc.call("eth_getLogs", [{"fromBlock": hex(lo), "toBlock": hex(hi), "topics": [TOPICS]}], [lo, hi]))
            v4logs.extend(rpc.call("eth_getLogs", [{"fromBlock": hex(lo), "toBlock": hex(hi), "topics": [V4_TOPIC]}], [lo, hi]))
        grouped: dict[str, list] = {}
        for log in logs:
            if shape(log) and log.get("transactionHash"):
                grouped.setdefault(log["transactionHash"].lower(), []).append(log)
        candidates = sorted(txh for txh, rows in grouped.items() if len(rows) >= 2)
        result["candidate_count"] = len(candidates)
        result["candidate_sampling"] = {"rule": "lexicographically sorted lowercase tx hash; >=2 correctly shaped V2/V3 Swap logs",
                                        "selected": min(max_candidates, len(candidates)), "limit": max_candidates}
        result["unsupported_event_evidence"] = {"v4_signature": V4_SIG, "v4_topic_runtime_keccak": V4_TOPIC,
            "v4_log_count": len(v4logs), "v4_correct_shape_count": sum(v4_shape(x) for x in v4logs),
            "hook_and_other_nonstandard": "UNKNOWN"}
        result["window"] = {"from_block": start, "from_timestamp": start_ts, "to_block": number,
            "to_timestamp": latest_ts, "actual_seconds": latest_ts - start_ts, "end_observed_utc": utc(),
            "swap_topic_log_count": len(logs), "qualified_candidate_count": len(candidates),
            "coverage": "timestamp bounded public RPC logs; pruning/archive completeness UNKNOWN"}
        txrows = []
        tx_by_hash: dict[str, dict] = {}
        for txh in candidates[:max_candidates]:
            receipt = rpc.call("eth_getTransactionReceipt", [txh])
            if receipt is None:
                raise RuntimeError(f"candidate receipt null: {txh}")
            tx = rpc.call("eth_getTransactionByHash", [txh])
            # Public analyzer receives only authentic transaction fields; absent body stays absent.
            diag = analyze(tx if isinstance(tx, dict) else {"hash": txh}, receipt)
            key = hashlib.sha256((chain + txh).encode()).hexdigest()[:16]
            (out / f"{key}.json").write_text(json.dumps({"tx": tx, "receipt": receipt, "closure": diag}, indent=2) + "\n")
            tx_by_hash[txh.lower()] = tx or {}
            txrows.append({"tx_hash": txh, "block_number": receipt.get("blockNumber", "UNKNOWN"),
                "transaction_index": receipt.get("transactionIndex", "UNKNOWN"), "from_signer": (tx or {}).get("from", "UNKNOWN"),
                "to": (tx or {}).get("to", "UNKNOWN"), "status": receipt.get("status", "UNKNOWN"),
                "value_raw": (tx or {}).get("value", "UNKNOWN"), "swap_count": diag.get("swap_event_count", "UNKNOWN"),
                "observed_token_cycle": diag.get("observed_token_cycle", "UNKNOWN"), "closed_loop": "UNKNOWN",
                "route": "UNKNOWN", "net_profit": "UNKNOWN", "bot_identity": "UNKNOWN",
                "gas_fee_wei": diag.get("gas", {}).get("fee_wei", "UNKNOWN"), "fee_total": "UNKNOWN",
                "unknown_reasons": diag.get("unknown_reasons", [])})
        result["receipt_sample_count"] = len(txrows)
        def sample_concentration(field: str) -> dict:
            counts: dict[str, int] = {}
            for row in txrows:
                value = row.get(field)
                if isinstance(value, str) and value.startswith("0x"):
                    key = value.lower(); counts[key] = counts.get(key, 0) + 1
            n = sum(counts.values())
            shares = [v / n for v in counts.values()] if n else []
            return {"denominator": n, "top1_share": max(shares) if shares else "UNKNOWN",
                    "hhi": sum(x*x for x in shares) if shares else "UNKNOWN", "basis": "receipt-sample addresses only; not bot identity"}
        result["receipt_sample_address_metrics"] = {"from_signer": sample_concentration("from_signer"),
                                                    "to": sample_concentration("to")}
        with (out / "transactions.jsonl").open("w") as f:
            for row in txrows: f.write(json.dumps(row, ensure_ascii=False) + "\n")
        with (out / "transactions.csv").open("w", newline="") as f:
            fields = list(txrows[0]) if txrows else ["tx_hash", "block_number", "transaction_index", "from_signer", "to", "status", "value_raw", "swap_count", "observed_token_cycle", "closed_loop", "route", "net_profit", "bot_identity", "gas_fee_wei", "fee_total", "unknown_reasons"]
            w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
            for row in txrows: w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in row.items()})
        # Fee sample only after candidates exist; full-block txs are joined to receipts by hash.
        sampled = []
        if candidates:
            rng = random.Random(f"G024AD:{chain}:{start}:{number}")
            sampled = sorted(rng.sample(range(start, number + 1), min(fee_blocks, number - start + 1)))
        blocks = []
        for bn in sampled:
            block = rpc.call("eth_getBlockByNumber", [hex(bn), True], [bn, bn])
            blocks.extend(block.get("transactions", []) if isinstance(block, dict) else [])
        targets = {}
        for tx in tx_by_hash.values():
            to = tx.get("to")
            if isinstance(to, str): targets[to.lower()] = targets.get(to.lower(), 0) + 1
        top3 = sorted(targets, key=lambda a: (-targets[a], a))[:3]
        fee_rows = []
        fee_joined = 0
        fee_unknown_status = 0
        for tx in blocks:
            to = tx.get("to")
            if not isinstance(to, str) or to.lower() not in top3: continue
            receipt = rpc.call("eth_getTransactionReceipt", [tx["hash"]])
            status = hx((receipt or {}).get("status"))
            fee_joined += 1
            if status not in (0, 1):
                fee_unknown_status += 1
            if status == 0:
                gas, price = hx(receipt.get("gasUsed")), hx(receipt.get("effectiveGasPrice"))
                fee_rows.append({"tx_hash": tx.get("hash"), "to": to.lower(), "block_number": hx(tx.get("blockNumber")),
                    "execution_fee_wei": str(gas * price) if gas is not None and price is not None else "UNKNOWN", "l1_fee": "UNKNOWN"})
        result["same_to_failure_sample"] = {"sampled_blocks": sampled, "sampled_block_count": len(sampled),
            "window_block_count": number - start + 1, "coverage_fraction": len(sampled) / (number - start + 1),
            "top3_to_from_candidate_receipts": top3, "sampled_top_to_status0_count": len(fee_rows),
            "sampled_top_to_fullblock_match_count": fee_joined, "sampled_top_to_status_unknown_count": fee_unknown_status,
            "sampled_top_to_status0_execution_fee_wei": str(sum(int(x["execution_fee_wei"]) for x in fee_rows if x["execution_fee_wei"] != "UNKNOWN")) if fee_rows and all(x["execution_fee_wei"] != "UNKNOWN" for x in fee_rows) else ("0" if not fee_rows and fee_joined > 0 and fee_unknown_status == 0 else "UNKNOWN"),
            "transactions": fee_rows, "unsampled_window_fees": "UNKNOWN", "native_symbol_decimals": "UNKNOWN", "USD": "UNKNOWN"}
        result["closure_summary"] = {"closed_fixture": "NOT_TESTED", "WETH_native": "NOT_VALIDATED",
            "closed_loop": "UNKNOWN", "route": "UNKNOWN", "net_profit": "UNKNOWN", "infrastructure_cost": "UNKNOWN",
            "bot_count": "UNKNOWN", "G015_tier": "UNKNOWN"}
    except Exception as e:
        result["errors"].append(f"{type(e).__name__}: {e}")
    result["ended_utc"] = utc()
    result["requests_end_cumulative"] = rpc.count
    result["requests_this_run"] = rpc.count - result["requests_start_cumulative"]
    result["ledger_entries_cumulative"] = len(rpc.ledger.read_text().splitlines()) if rpc.ledger.exists() else 0
    (out / "manifest.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", required=True, type=Path)
    p.add_argument("--chains", nargs="*", choices=CHAINS, default=list(CHAINS))
    p.add_argument("--max-candidates", type=int, default=50)
    p.add_argument("--fee-blocks", type=int, default=20)
    args = p.parse_args()
    if not 0 <= args.max_candidates <= 50 or not 0 <= args.fee_blocks <= 20:
        p.error("candidate and sampled-block limits exceed task bounds")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for chain in args.chains:
        if GLOBAL_HALT[0]:
            results.append({"chain": chain, "state": "NOT_RUN_GLOBAL_429_HALT"})
            continue
        try:
            results.append(run_chain(chain, args.data_dir, args.max_candidates, args.fee_blocks))
        except Exception as e:
            results.append({"chain": chain, "state": "FAILED_BEFORE_MANIFEST", "error": f"{type(e).__name__}: {e}"})
    summary = args.data_dir / "actualstdout" / f"run-{utc().replace(':', '').replace('+00:00', 'Z')}.json"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
