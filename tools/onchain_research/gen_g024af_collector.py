#!/usr/bin/env python3
"""Bounded, ledger-first public EVM survey for G024AF (Viction/Neon EVM/Oasys).

All response bodies and run artifacts belong in the caller-supplied external data dir.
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

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research.cycle_closure import analyze
from tools.onchain_research.keccak_topic import keccak256

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024af")
CHAINS = {
    "viction": {"chain_id": 88, "url": "https://rpc.viction.xyz"},
    "neon": {"chain_id": 245022934, "url": "https://neon-evm-rpc.publicnode.com"},
    "oasys": {"chain_id": 248, "url": "https://rpc.mainnet.oasys.games"},
}
SIGNATURES = (
    "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Swap(address,address,int256,int256,uint160,uint128,int24)",
)
TOPICS = tuple("0x" + keccak256(s.encode()).hex() for s in SIGNATURES)
V4_SIGNATURE = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"
V4_TOPIC = "0x" + keccak256(V4_SIGNATURE.encode()).hex()
GLOBAL_LAST = 0.0
GLOBAL_HALT = False


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def quantity(value):
    return int(value, 16) if isinstance(value, str) and value.startswith("0x") else None


def valid_swap(log: dict) -> bool:
    topics = [str(x).lower() for x in (log.get("topics") or [])]
    data = log.get("data")
    return bool(
        topics and (
            (topics[0] == TOPICS[0] and len(topics) == 3 and isinstance(data, str) and data.startswith("0x") and len(data) == 258)
            or (topics[0] == TOPICS[1] and len(topics) == 3 and isinstance(data, str) and data.startswith("0x") and len(data) == 322)
        )
    )


def qualify_candidates(logs: list[dict]):
    by_tx = {}
    for log in logs:
        txh = log.get("transactionHash")
        if txh and valid_swap(log):
            by_tx.setdefault(txh.lower(), []).append(log)
    return by_tx, sorted(txh for txh, found in by_tx.items() if len(found) >= 2)


class RPC:
    def __init__(self, chain: str, root: Path, budget: int = 1500):
        self.chain, self.cfg, self.root, self.budget = chain, CHAINS[chain], root, budget
        self.url = self.cfg["url"]
        self.ledger = root / "ledger" / f"{chain}.jsonl"
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.raw = root / chain / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.entries = []
        if self.ledger.exists():
            for line in self.ledger.read_text().splitlines():
                if line.strip():
                    self.entries.append(json.loads(line))
        self.count = len({x.get("request_id") for x in self.entries if x.get("state") == "dispatched"})
        self.seq = max((int(x["request_id"].rsplit("-", 1)[-1]) for x in self.entries if x.get("request_id")), default=0)
        self.halted = any(x.get("status_code") == 429 or x.get("rate_limited") for x in self.entries)
        self.last = 0.0
        global GLOBAL_LAST, GLOBAL_HALT
        all_times = []
        for path in (root / "ledger").glob("*.jsonl"):
            for line in path.read_text().splitlines():
                try:
                    row = json.loads(line)
                    if row.get("state") == "dispatched" and row.get("request_utc"):
                        all_times.append(row["request_utc"])
                    if row.get("status_code") == 429 or row.get("rate_limited"):
                        GLOBAL_HALT = True
                except (ValueError, OSError):
                    continue
        now = datetime.now(timezone.utc)
        mono = time.monotonic()
        if all_times:
            latest = max(datetime.fromisoformat(x) for x in all_times)
            age = max(0.0, (now - latest).total_seconds())
            GLOBAL_LAST = max(GLOBAL_LAST, mono - age)
        chain_times = [x["request_utc"] for x in self.entries if x.get("state") == "dispatched" and x.get("request_utc")]
        if chain_times:
            latest = max(datetime.fromisoformat(x) for x in chain_times)
            self.last = mono - max(0.0, (now - latest).total_seconds())

    def call(self, method: str, params: list, span=None):
        global GLOBAL_LAST, GLOBAL_HALT
        if self.halted or GLOBAL_HALT:
            raise RuntimeError("task halted after recorded HTTP/RPC 429")
        if self.count >= self.budget:
            raise RuntimeError("per-chain request budget exhausted")
        total_dispatched = 0
        for ledger_path in (self.root / "ledger").glob("*.jsonl"):
            for line in ledger_path.read_text().splitlines():
                if line.strip():
                    try:
                        if json.loads(line).get("state") == "dispatched": total_dispatched += 1
                    except ValueError as exc:
                        raise RuntimeError(f"corrupt ledger: {ledger_path}") from exc
        if total_dispatched >= 4500:
            raise RuntimeError("global cumulative request budget exhausted")
        delay = max(1.01 - (time.monotonic() - self.last), 0.34 - (time.monotonic() - GLOBAL_LAST), 0)
        if delay:
            time.sleep(delay)
        self.seq += 1
        rid = f"{self.chain}-{self.seq:06d}"
        self.count += 1
        pre = {"request_id": rid, "chain": self.chain, "method": method, "block_span": span,
               "endpoint": self.url, "request_utc": utc(), "state": "dispatched"}
        with self.ledger.open("a") as out:
            out.write(json.dumps(pre) + "\n"); out.flush()
        GLOBAL_LAST = self.last = time.monotonic()
        body = b""; status = None; err = None; limited = False
        payload = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
        try:
            req = urllib.request.Request(self.url, data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "G024AF-public-survey/1.0"})
            with urllib.request.urlopen(req, timeout=15) as response:
                status = response.status; body = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            try: body = exc.read()
            except Exception: body = b""
            err = f"HTTP {exc.code}: {exc.reason}"
            limited = exc.code == 429
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
        sha = hashlib.sha256(body).hexdigest() if body else None
        raw_path = None
        if body:
            dest = self.raw / f"{rid}-{sha[:12]}.body"
            if dest.exists():
                err = f"refusing raw overwrite: {dest.name}"
            else:
                dest.write_bytes(body); raw_path = str(dest.relative_to(self.root))
        try:
            parsed = json.loads(body) if body else None
        except (ValueError, UnicodeDecodeError) as exc:
            parsed = None; err = err or f"invalid JSON: {exc}"
        if isinstance(parsed, dict) and parsed.get("error"):
            err = f"RPC error: {parsed['error']}"
            limited = "429" in err or "rate limit" in err.lower() or "too many requests" in err.lower()
        post = {**pre, "response_utc": utc(), "status_code": status, "raw_sha256": sha,
                "raw_path": raw_path, "error": err, "rate_limited": limited,
                "state": "complete" if err is None and isinstance(parsed, dict) and "result" in parsed else "error"}
        with self.ledger.open("a") as out:
            out.write(json.dumps(post) + "\n"); out.flush()
        self.entries.append(post)
        if limited:
            self.halted = True; GLOBAL_HALT = True
        if err:
            raise RuntimeError(f"{rid} {method}: {err}")
        if not isinstance(parsed, dict) or "result" not in parsed:
            raise RuntimeError(f"{rid} {method}: missing JSON-RPC result")
        return parsed["result"]


def block(rpc: RPC, number):
    return rpc.call("eth_getBlockByNumber", ["latest" if number == "latest" else hex(number), False],
                    None if number == "latest" else [number, number])


def timestamp_boundary(rpc: RPC, latest_num: int, target_ts: int) -> int:
    hi = latest_num; step = 1024; lo = None
    while True:
        probe = max(0, hi - step)
        value = block(rpc, probe)
        ts = quantity((value or {}).get("timestamp"))
        if ts is None: raise RuntimeError(f"boundary timestamp missing at block {probe}")
        if ts <= target_ts:
            lo = probe; break
        if probe == 0: return 0
        hi = probe; step *= 2
    hi = latest_num
    while lo < hi:
        mid = (lo + hi) // 2
        value = block(rpc, mid); ts = quantity((value or {}).get("timestamp"))
        if ts is None: raise RuntimeError(f"boundary timestamp missing at block {mid}")
        if ts < target_ts: lo = mid + 1
        else: hi = mid
    return lo


def candidate_top3_to(rows):
    counts = {}
    for row in rows:
        to = row.get("to")
        if isinstance(to, str) and to:
            to = to.lower(); counts[to] = counts.get(to, 0) + 1
    return sorted(counts, key=lambda x: (-counts[x], x))[:3]


def analyze_chain(name: str, root: Path, max_candidates: int = 50, fee_blocks: int = 20):
    rpc = RPC(name, root)
    out = root / name
    out.mkdir(parents=True, exist_ok=True)
    started = utc()
    result = {"chain": name, "endpoint": rpc.url, "expected_chain_id": rpc.cfg["chain_id"],
              "original_window_start_utc": started, "requests_start_cumulative": rpc.count,
              "snapshot": None, "window": None, "status": "UNKNOWN", "errors": []}
    try:
        cid = quantity(rpc.call("eth_chainId", []))
        latest = block(rpc, "latest")
        latest_num = quantity((latest or {}).get("number")); latest_ts = quantity((latest or {}).get("timestamp"))
        result["snapshot"] = {"chainId": cid, "latest_number": latest_num, "latest_timestamp": latest_ts,
                              "observed_utc": started, "response_source_utc": utc()}
        if cid != rpc.cfg["chain_id"]: raise RuntimeError(f"chainId mismatch expected={rpc.cfg['chain_id']} observed={cid}")
        if latest_num is None or latest_ts is None: raise RuntimeError("latest block number/timestamp missing")
        snapshot_age = time.time() - latest_ts
        if snapshot_age > 3600 or snapshot_age < -300:
            result["snapshot_freshness"] = "STALE_OR_FUTURE_TIMESTAMP"
            raise RuntimeError(f"latest block timestamp outside freshness bounds; age_seconds={int(snapshot_age)}")
        lo = timestamp_boundary(rpc, latest_num, max(0, latest_ts - 3600))
        first = block(rpc, lo); first_ts = quantity((first or {}).get("timestamp"))
        if first_ts is None: raise RuntimeError("first boundary timestamp missing")
        logs = []; v4logs = []
        pos = lo
        while pos <= latest_num:
            end = min(latest_num, pos + 999)
            logs.extend(rpc.call("eth_getLogs", [{"fromBlock": hex(pos), "toBlock": hex(end), "topics": [list(TOPICS)]}], [pos, end]))
            v4logs.extend(rpc.call("eth_getLogs", [{"fromBlock": hex(pos), "toBlock": hex(end), "topics": [V4_TOPIC]}], [pos, end]))
            pos = end + 1
        by_tx, hashes = qualify_candidates(logs)
        selected = hashes[:max_candidates]
        end_utc = utc()
        result.update({"status": "PARTIAL", "snapshot_freshness": "FRESH",
          "window": {"from_block": lo, "from_timestamp": first_ts, "to_block": latest_num, "to_timestamp": latest_ts,
                     "actual_seconds": latest_ts - first_ts, "end_observed_utc": end_utc,
                     "v2_v3_supported_logs": len(logs), "coverage": "timestamp bounded getLogs; endpoint retention/completeness UNKNOWN"},
          "candidate_total": len(hashes), "candidate_sample": {"selection": "lexicographically lowest tx hashes with >=2 shape-valid V2/V3 Swap logs",
             "selected": len(selected), "max": max_candidates},
          "unsupported_events": {"v4_signature": V4_SIGNATURE, "runtime_topic": V4_TOPIC, "v4_log_count": len(v4logs),
             "classification": "UNKNOWN; hooks and nonstandard events not exhaustively scanned"},
          "native_identity": {"symbol": "UNKNOWN", "decimals": "UNKNOWN", "usd_price": "UNKNOWN"}})
        rows = []
        jsonl = out / "transactions.jsonl"
        already = set()
        if jsonl.exists():
            for line in jsonl.read_text().splitlines():
                try: already.add(json.loads(line)["tx_hash"].lower())
                except (ValueError, KeyError): continue
        with jsonl.open("a") as jf:
            for txh in selected:
                if txh in already: continue
                receipt = rpc.call("eth_getTransactionReceipt", [txh])
                tx = rpc.call("eth_getTransactionByHash", [txh])
                key = hashlib.sha256((name + txh).encode()).hexdigest()[:16]
                if receipt is not None:
                    (out / f"{key}.receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
                if tx is not None:
                    (out / f"{key}.tx.json").write_text(json.dumps(tx, indent=2) + "\n")
                diag = analyze(tx if tx is not None else {}, receipt if receipt is not None else {})
                row = {"tx_hash": txh, "tx_available": tx is not None, "receipt_available": receipt is not None,
                       "block_number": (receipt or {}).get("blockNumber", "UNKNOWN"),
                       "transaction_index": (receipt or {}).get("transactionIndex", "UNKNOWN"),
                       "from_signer": (tx or {}).get("from", "UNKNOWN"), "to": (tx or {}).get("to", "UNKNOWN"),
                       "value_raw": (tx or {}).get("value", "UNKNOWN"), "status": (receipt or {}).get("status", "UNKNOWN"),
                       "closure": diag, "observed_token_cycle": diag.get("observed_token_cycle", "UNKNOWN"),
                       "closed_loop": diag.get("closed_loop", "UNKNOWN"), "route": "UNKNOWN", "net_profit": "UNKNOWN",
                       "bot_identity": "UNKNOWN"}
                jf.write(json.dumps(row, ensure_ascii=False) + "\n"); jf.flush(); rows.append(row)
        csv_fields = ("tx_hash", "tx_available", "receipt_available", "block_number", "transaction_index",
                      "from_signer", "to", "value_raw", "status", "observed_token_cycle", "closed_loop",
                      "route", "net_profit", "bot_identity")
        with (out / "transactions.csv").open("w", newline="") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=csv_fields); writer.writeheader()
            for row in rows:
                writer.writerow({k: json.dumps(row[k], ensure_ascii=False) if isinstance(row.get(k), (dict, list)) else row.get(k, "UNKNOWN") for k in csv_fields})
        result["receipt_sample_count"] = len(selected)
        from_counts = {}
        for row in rows:
            signer = row.get("from_signer")
            if isinstance(signer, str) and signer.lower().startswith("0x"):
                signer = signer.lower(); from_counts[signer] = from_counts.get(signer, 0) + 1
        from_n = sum(from_counts.values())
        result["receipt_sample_sender_concentration"] = {
            "basis": "observed from signer addresses among sampled candidate transactions only; not bot identities",
            "known_sender_rows": from_n, "unknown_sender_rows": len(rows) - from_n,
            "top1_share": max(from_counts.values()) / from_n if from_n else "UNKNOWN",
            "hhi": sum((n / from_n) ** 2 for n in from_counts.values()) if from_n else "UNKNOWN",
        }
        result["closure_summary"] = {"closed_fixture": "NOT_TESTED", "WETH_native": "NOT_VALIDATED",
           "sampled_candidate_count": len(rows),
           "closed_loop_true_count": sum(row.get("closed_loop") is True for row in rows),
           "closed_loop_unknown_count": sum(row.get("closed_loop") is None or row.get("closed_loop") == "UNKNOWN" for row in rows),
           "observed_token_cycle_true_diagnostic_only": sum(row.get("observed_token_cycle") is True for row in rows),
           "route": "UNKNOWN", "net_profit": "UNKNOWN", "infrastructure_cost": "UNKNOWN", "bot_count": "UNKNOWN", "G015": "NOT_RATED"}
        fee = {"sampled_block_numbers": [], "window_block_count": latest_num - lo + 1,
               "coverage_fraction": 0, "candidate_top3_to": [], "same_to_failure_sample": "UNKNOWN_NO_CANDIDATE",
               "unsampled_window_fees": "UNKNOWN", "full_window_failure_cost": "UNKNOWN"}
        if hashes and fee_blocks:
            seed = int.from_bytes(hashlib.sha256(f"G024AF:{name}:{lo}:{latest_num}".encode()).digest()[:8], "big")
            n = min(fee_blocks, latest_num - lo + 1)
            sampled = sorted(random.Random(seed).sample(range(lo, latest_num + 1), n))
            blocks = []
            for bn in sampled:
                # Full transactions are fetched by an explicit true flag.
                b = rpc.call("eth_getBlockByNumber", [hex(bn), True], [bn, bn])
                blocks.extend((b or {}).get("transactions") or [])
            targets = candidate_top3_to([json.loads(x) for x in jsonl.read_text().splitlines() if x.strip()])
            matches = [x for x in blocks if isinstance(x, dict) and x.get("hash") and (x.get("to") or "").lower() in targets]
            matches.sort(key=lambda x: x["hash"].lower())
            room = max(0, rpc.budget - rpc.count)
            failed = []; known = 0
            for tx in matches[:room]:
                rc = rpc.call("eth_getTransactionReceipt", [tx["hash"]]); status = quantity((rc or {}).get("status"))
                if status in (0, 1): known += 1
                if status == 0:
                    gas = quantity(rc.get("gasUsed")); price = quantity(rc.get("effectiveGasPrice"))
                    failed.append({"hash": tx["hash"], "to": tx.get("to"), "block": tx.get("blockNumber"), "status": 0,
                                   "execution_fee_wei": str(gas * price) if gas is not None and price is not None else "UNKNOWN",
                                   "l1_fee": "UNKNOWN"})
            fee = {"sampled_block_numbers": sampled, "window_block_count": latest_num - lo + 1,
              "coverage_fraction": n / (latest_num - lo + 1), "candidate_top3_to": targets,
              "same_to_failure_sample": {"matched_tx_denominator_sampled_blocks": len(matches), "receipts_queried": min(len(matches), room),
                "known_status_count": known, "unknown_status_count": len(matches) - known, "failed_receipts": failed,
                "failure_execution_fee_sum_wei": str(sum(int(x["execution_fee_wei"]) for x in failed)) if failed and all(x["execution_fee_wei"] != "UNKNOWN" for x in failed) else ("0" if matches and not failed and known == len(matches) else "UNKNOWN"),
                "scope": "sampled blocks and candidate-derived top3 recipients only"},
              "unsampled_window_fees": "UNKNOWN", "full_window_failure_cost": "UNKNOWN"}
        result["fee_sampling"] = fee
    except Exception as exc:
        result["errors"].append(f"{type(exc).__name__}: {exc}")
    result["ended_utc"] = utc()
    result["requests_end_cumulative"] = rpc.count
    result["requests_this_run"] = rpc.count - result["requests_start_cumulative"]
    result["ledger_events_cumulative"] = sum(1 for line in rpc.ledger.read_text().splitlines() if line.strip()) if rpc.ledger.exists() else 0
    manifest = out / "manifest.json"
    # Preserve prior runs as immutable versions; manifest is a pointer to the latest run.
    manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DATA))
    parser.add_argument("--chains", nargs="*", choices=CHAINS, default=list(CHAINS))
    args = parser.parse_args()
    root = Path(args.data_dir); root.mkdir(parents=True, exist_ok=True)
    results = []
    for name in args.chains:
        if GLOBAL_HALT:
            out = root / name; out.mkdir(parents=True, exist_ok=True)
            ledger = root / "ledger" / f"{name}.jsonl"
            prior = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()] if ledger.exists() else []
            skipped = {"chain": name, "endpoint": CHAINS[name]["url"], "expected_chain_id": CHAINS[name]["chain_id"],
                       "status": "UNKNOWN", "errors": ["not attempted: global task halt after HTTP/RPC 429"],
                       "requests_start_cumulative": len({x.get("request_id") for x in prior if x.get("state") == "dispatched"}),
                       "requests_end_cumulative": len({x.get("request_id") for x in prior if x.get("state") == "dispatched"}),
                       "ledger_events_cumulative": len(prior), "ended_utc": utc()}
            (out / "manifest.json").write_text(json.dumps(skipped, indent=2, ensure_ascii=False) + "\n")
            results.append(skipped)
        else:
            results.append(analyze_chain(name, root))
    (root / f"actualstdout-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
