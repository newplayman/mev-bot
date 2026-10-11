#!/usr/bin/env python3
"""Bounded public-RPC G024Y EVM survey for ThunderCore, OKTC, and MAP Protocol.
All network evidence is persisted externally under /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024y.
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

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze

CHAINS = {
    "thundercore": {
        "chain_id": 108,  # 0x6c
        "url": "https://mainnet-rpc.thundercore.com",
        "fallback_urls": ["https://mainnet-rpc.thundercore.io"],
        "symbol": None,
        "decimals": None,
        "chunk_size": 500,
    },
    "oktc": {
        "chain_id": 66,  # 0x42
        "url": "https://exchainrpc.okex.org",
        "fallback_urls": ["https://oktc-mainnet.public.blastapi.io"],
        "symbol": None,
        "decimals": None,
        "chunk_size": 500,
    },
    "map": {
        "chain_id": 22776,  # 0x58f8
        "url": "https://rpc.maplabs.io",
        "fallback_urls": ["https://rpc-nebulas-1.maplabs.io"],
        "symbol": None,
        "decimals": None,
        "chunk_size": 500,
    },
}

SIGNATURES = [
    "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Swap(address,address,int256,int256,uint160,uint128,int24)",
]
TOPICS = ["0x" + keccak256(x.encode()).hex() for x in SIGNATURES]
V4_SIGNATURE = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"
V4_TOPIC = "0x" + keccak256(V4_SIGNATURE.encode()).hex()

USER_AGENT = "G024Y-public-survey/1.0"


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def jint(v: Any) -> int | None:
    return int(v, 16) if isinstance(v, str) and v.startswith("0x") else None


def evaluate_snapshot_freshness(
    latest_timestamp: int | None,
    observed_utc_iso: str | None,
    stale_threshold_seconds: int = 3600,
) -> dict:
    """Assess whether a chain snapshot is fresh or a stale historical endpoint snapshot (>1h = 3600s)."""
    if latest_timestamp is None or not observed_utc_iso:
        return {
            "freshness_state": "MISSING",
            "lag_seconds": None,
            "asof_utc": None,
            "is_historical_diagnostic": False,
        }
    try:
        obs_dt = datetime.fromisoformat(observed_utc_iso)
        blk_dt = datetime.fromtimestamp(latest_timestamp, tz=timezone.utc)
        lag = (obs_dt - blk_dt).total_seconds()
        asof = blk_dt.isoformat()
        if lag > stale_threshold_seconds:
            return {
                "freshness_state": "STALE_ENDPOINT_SNAPSHOT",
                "lag_seconds": lag,
                "asof_utc": asof,
                "is_historical_diagnostic": True,
            }
        return {
            "freshness_state": "FRESH",
            "lag_seconds": lag,
            "asof_utc": asof,
            "is_historical_diagnostic": False,
        }
    except Exception:
        return {
            "freshness_state": "UNKNOWN",
            "lag_seconds": None,
            "asof_utc": None,
            "is_historical_diagnostic": False,
        }


GLOBAL_LAST = [0.0]
GLOBAL_HALT = [False]


class RPC:
    def __init__(self, chain: str, root: Path, budget: int = 1500):
        self.chain = chain
        self.cfg = CHAINS[chain]
        self.root = root
        self.budget = budget
        self.ledger = root / "ledger" / f"{chain}.jsonl"
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.raw = root / chain / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.rows: list[dict] = []
        self.last = 0.0
        self.ledger_entries = 0
        self.active_endpoint = self.cfg["url"]

        if self.ledger.exists():
            for line in self.ledger.read_text().splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    self.rows.append(row)
                except Exception:
                    pass
            self.ledger_entries = len(self.rows)

        # Count unique dispatched request IDs across all records in ledger
        self.dispatched_ids: set[str] = {
            x["request_id"]
            for x in self.rows
            if isinstance(x, dict) and x.get("request_id")
        }
        self.count = len(self.dispatched_ids)

        seq_numbers = [
            int(x["request_id"].split("-")[-1])
            for x in self.rows
            if isinstance(x, dict) and "request_id" in x and "-" in x["request_id"]
        ]
        self.seq = max(seq_numbers or [0])
        self.halted = any(
            x.get("status_code") == 429 or "rate limit" in str(x.get("error", "")).lower()
            for x in self.rows
            if isinstance(x, dict)
        )

        chain_latest = max(
            (x.get("request_utc", "") for x in self.rows if isinstance(x, dict) and x.get("state") == "dispatched"),
            default="",
        )
        all_times: list[str] = []
        any_429 = False

        if (root / "ledger").exists():
            for lp in (root / "ledger").glob("*.jsonl"):
                try:
                    for line in lp.read_text().splitlines():
                        try:
                            row = json.loads(line)
                            if row.get("state") == "dispatched":
                                all_times.append(row.get("request_utc", ""))
                            if row.get("status_code") == 429 or "rate limit" in str(row.get("error", "")).lower():
                                any_429 = True
                        except (ValueError, OSError):
                            pass
                except OSError:
                    pass

        if any_429:
            GLOBAL_HALT[0] = True

        global_latest = max(all_times, default="")
        now = datetime.now(timezone.utc)
        mono = time.monotonic()
        if chain_latest:
            try:
                age = max(0.0, (now - datetime.fromisoformat(chain_latest)).total_seconds())
                self.last = mono - age
            except Exception:
                pass
        if global_latest:
            try:
                age = max(0.0, (now - datetime.fromisoformat(global_latest)).total_seconds())
                GLOBAL_LAST[0] = max(GLOBAL_LAST[0], mono - age)
            except Exception:
                pass

    def call(self, method: str, params: list, span: Any = None, endpoint: str | None = None) -> Any:
        if self.halted or GLOBAL_HALT[0]:
            raise RuntimeError("task halted after prior HTTP 429 rate limit")
        if self.count >= self.budget:
            raise RuntimeError(f"per-chain request budget ({self.budget}) exhausted")

        # Rate limiting: <= 1 req/sec per chain, <= 3 req/sec across all chains
        delay = max(1.01 - (time.monotonic() - self.last), 0.34 - (time.monotonic() - GLOBAL_LAST[0]), 0.0)
        if delay > 0:
            time.sleep(delay)

        self.seq += 1
        rid = f"{self.chain}-{self.seq:06d}"
        self.dispatched_ids.add(rid)
        self.count = len(self.dispatched_ids)
        target_url = endpoint or self.active_endpoint

        entry = {
            "request_id": rid,
            "chain": self.chain,
            "method": method,
            "block_span": span,
            "endpoint": target_url,
            "request_utc": utc(),
            "status_code": None,
            "raw_sha256": None,
            "raw_path": None,
            "error": None,
            "state": "dispatched",
        }
        with self.ledger.open("a") as f:
            f.write(json.dumps(entry) + "\n")
            f.flush()
        self.ledger_entries += 1

        GLOBAL_LAST[0] = self.last = time.monotonic()
        payload = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
        data = b""
        status = None
        err = None

        try:
            req = urllib.request.Request(
                target_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                status = resp.status
                data = resp.read()
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                data = e.read()
            except Exception:
                data = b""
            err = f"HTTP {e.code}: {e.reason}"
            if e.code == 429:
                self.halted = True
                GLOBAL_HALT[0] = True
        except Exception as e:
            err = f"{type(e).__name__}: {e}"

        sha = hashlib.sha256(data).hexdigest() if data else None
        rel = None
        if data:
            path = self.raw / f"{rid}.body"
            if path.exists():
                raise RuntimeError(f"refusing to overwrite raw {path}")
            path.write_bytes(data)
            rel = str(path.relative_to(self.root))

        try:
            parsed = json.loads(data) if data else None
        except Exception as e:
            parsed = None
            err = err or f"invalid JSON: {e}"

        if parsed and parsed.get("error"):
            err = f"RPC error: {parsed['error']}"
            if "rate limit" in err.lower():
                self.halted = True
                GLOBAL_HALT[0] = True

        row = {
            **entry,
            "response_utc": utc(),
            "status_code": status,
            "raw_sha256": sha,
            "raw_path": rel,
            "error": err,
            "state": "complete" if not err else "error",
        }
        with self.ledger.open("a") as f:
            f.write(json.dumps(row) + "\n")
            f.flush()
        self.rows.append(row)
        self.ledger_entries += 1

        if err:
            raise RuntimeError(f"{rid} {method}: {err}")
        if not parsed or "result" not in parsed:
            raise RuntimeError(f"{rid} {method}: missing result")

        return parsed["result"]


def evaluate_budget_coverage(
    tracked_requests: int,
    unlogged_probes_suspected: bool = False,
    budget_limit: int = 4500,
) -> dict:
    """Assess budget coverage and request completeness."""
    if unlogged_probes_suspected:
        return {
            "tracked_requests": tracked_requests,
            "all_task_requests": "UNKNOWN",
            "budget_coverage_status": "UNKNOWN_UNLOGGED_PROBES",
            "budget_proven_compliant": False,
            "rationale": "Unlogged probes detected or suspected; total request count cannot be bounded by ledger.",
        }
    return {
        "tracked_requests": tracked_requests,
        "all_task_requests": tracked_requests,
        "budget_coverage_status": "PROVEN_COMPLIANT" if tracked_requests <= budget_limit else "EXCEEDED",
        "budget_proven_compliant": tracked_requests <= budget_limit,
        "rationale": "All requests accounted for in ledger without unlogged probes.",
    }


def find_boundary(rpc: RPC, latest: dict, target_ts: int) -> int | None:
    """Binary search for the block whose timestamp >= target_ts."""
    hi = jint(latest.get("number"))
    if hi is None:
        return None
    latest_ts = jint(latest.get("timestamp"))
    if latest_ts is None:
        return None

    # Estimate lo by checking block time if latest_ts is available
    lo = max(0, hi - 50000)
    lb = rpc.call("eth_getBlockByNumber", [hex(lo), False], span=[lo, lo])
    if not lb or jint(lb.get("timestamp")) is None:
        return None
    ts_lo = jint(lb["timestamp"])
    if ts_lo is None:
        return None

    if ts_lo > target_ts:
        lo = 0
    else:
        # Interpolate a closer lo if block timestamps show large span
        if latest_ts and latest_ts > ts_lo and (hi - lo) > 2000:
            est_lo = int(hi - (latest_ts - target_ts) * (hi - lo) / (latest_ts - ts_lo))
            est_lo = max(lo, min(hi - 1, est_lo - 100))
            b_est = rpc.call("eth_getBlockByNumber", [hex(est_lo), False], span=[est_lo, est_lo])
            if b_est and jint(b_est.get("timestamp")) is not None:
                if jint(b_est["timestamp"]) <= target_ts:
                    lo = est_lo

    while lo < hi:
        mid = (lo + hi) // 2
        b = rpc.call("eth_getBlockByNumber", [hex(mid), False], span=[mid, mid])
        ts = jint((b or {}).get("timestamp"))
        if ts is None:
            raise RuntimeError("boundary block timestamp missing")
        if ts < target_ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


def candidate_to_targets(candidate_txs: list[dict], limit: int = 3) -> list[str]:
    """Select top recipient addresses only among observed candidate transactions."""
    counts: dict[str, int] = {}
    for tx in candidate_txs:
        to = (tx or {}).get("to")
        if isinstance(to, str) and to:
            key = to.lower()
            counts[key] = counts.get(key, 0) + 1
    return sorted(counts, key=lambda x: (-counts[x], x))[:limit]


def closure_transaction_pair(tx: dict | None, tx_hash: str) -> dict:
    """Never synthesize receipt-derived block coordinates when the tx body is absent."""
    return tx if tx is not None else {"hash": tx_hash}


def same_to_failure_accounting(
    transactions: list[dict], receipts_by_hash: dict[str, dict], target_addresses: list[str]
) -> dict:
    """Account only full-block transactions whose recipient is in candidate target_addresses."""
    targets = {x.lower() for x in target_addresses}
    matched: list[dict] = []
    for tx in transactions:
        if not isinstance(tx, dict) or not tx.get("hash") or (tx.get("to") or "").lower() not in targets:
            continue
        txh = tx["hash"].lower()
        receipt = receipts_by_hash.get(txh)
        status = jint((receipt or {}).get("status"))
        gas = jint((receipt or {}).get("gasUsed"))
        price = jint((receipt or {}).get("effectiveGasPrice"))
        if price is None and receipt is not None:
            price = jint(receipt.get("gasPrice"))
        matched.append({
            "tx_hash": txh,
            "to": tx.get("to", "").lower(),
            "block_number": jint(tx.get("blockNumber")),
            "receipt_state": "KNOWN" if status in (0, 1) else ("MISSING" if receipt is None else "UNKNOWN"),
            "status": status if status in (0, 1) else "UNKNOWN",
            "execution_fee_wei": str(gas * price) if status in (0, 1) and gas is not None and price is not None else "UNKNOWN",
            "gas_used": gas if gas is not None else "UNKNOWN",
            "effective_gas_price_wei": str(price) if price is not None else "UNKNOWN",
            "l1_fee": str(jint(receipt.get("l1Fee"))) if receipt and receipt.get("l1Fee") is not None and jint(receipt.get("l1Fee")) is not None else "UNKNOWN",
        })
    known = [x for x in matched if x["status"] in (0, 1)]
    failed = [x for x in known if x["status"] == 0]
    return {
        "candidate_target_addresses": sorted(targets),
        "matched_transaction_denominator": len(matched),
        "known_status_count": len(known),
        "unknown_or_missing_status_count": len(matched) - len(known) if matched else "UNKNOWN_NO_MATCHED_TRANSACTIONS",
        "known_success_count": sum(x["status"] == 1 for x in known),
        "known_failure_count": len(failed),
        "known_failure_execution_fees_wei": str(sum(int(x["execution_fee_wei"]) for x in failed)) if failed and all(x["execution_fee_wei"] != "UNKNOWN" for x in failed) else ("0" if not failed and known else "UNKNOWN"),
        "known_failure_execution_fee_complete": bool(failed) and all(x["execution_fee_wei"] != "UNKNOWN" for x in failed),
        "l1_fee_total": "UNKNOWN",
        "native_currency": "UNKNOWN",
        "full_window_failure_count": "UNKNOWN",
        "transactions": matched,
    }


def probe_and_select_endpoint(rpc: RPC) -> str | None:
    """Try primary and fallback endpoints strictly through ledger-tracked rpc.call."""
    candidates = [rpc.cfg["url"]] + rpc.cfg.get("fallback_urls", [])
    for url in candidates:
        try:
            cid_hex = rpc.call("eth_chainId", [], endpoint=url)
            cid = jint(cid_hex)
            if cid == rpc.cfg["chain_id"]:
                rpc.active_endpoint = url
                return url
        except Exception:
            continue
    return None


def fetch_logs_with_adaptive_chunking(
    rpc: RPC, lo: int, hi: int, topics_param: list, initial_chunk: int = 500
) -> list[dict]:
    """Fetch logs across [lo, hi], adaptively halving chunk size if RPC complains of range size."""
    all_logs: list[dict] = []
    cur = lo
    chunk = initial_chunk
    while cur <= hi:
        end = min(hi, cur + chunk - 1)
        try:
            logs = rpc.call("eth_getLogs", [{"fromBlock": hex(cur), "toBlock": hex(end), "topics": topics_param}], span=[cur, end])
            all_logs.extend(logs or [])
            cur = end + 1
        except RuntimeError as e:
            err_msg = str(e).lower()
            if ("range" in err_msg or "limit" in err_msg or "query returned more than" in err_msg or "too many" in err_msg) and chunk > 10:
                chunk = max(10, chunk // 2)
            else:
                raise
    return all_logs


def analyze_chain(
    name: str,
    root: Path,
    max_candidates: int = 50,
    fee_blocks: int = 20,
    window_from: int | None = None,
    window_to: int | None = None,
    recovery_of: str | None = None,
    output_version: str | None = None,
) -> dict:
    cfg = CHAINS[name]
    rpc = RPC(name, root)
    outdir = root / name / Path("runs") / Path(output_version) if output_version else root / name
    outdir.mkdir(parents=True, exist_ok=True)
    started = utc()
    result: dict[str, Any] = {
        "chain": name,
        "chain_identity_expected": cfg,
        "started_utc": started,
        "first_snapshot": None,
        "requested_window_override": [window_from, window_to] if window_from is not None or window_to is not None else None,
        "recovery_of_attempt": recovery_of,
        "window": None,
        "candidate_count": None,
        "receipt_sample_count": 0,
        "requests_start_cumulative": rpc.count,
        "errors": [],
    }

    try:
        active_url = probe_and_select_endpoint(rpc)
        if not active_url:
            raise RuntimeError(f"no available public endpoint responding with expected chainId {cfg['chain_id']}")

        cid = jint(rpc.call("eth_chainId", []))
        latest = rpc.call("eth_getBlockByNumber", ["latest", False])
        lnum = jint((latest or {}).get("number"))
        lts = jint((latest or {}).get("timestamp"))
        freshness = evaluate_snapshot_freshness(lts, started)
        result["snapshot_freshness"] = freshness
        result["first_snapshot"] = {
            "chainId": cid,
            "latest_number": lnum,
            "latest_timestamp": lts,
            "utc_observed": started,
            "freshness": freshness,
            "active_endpoint": active_url,
        }
        if freshness.get("is_historical_diagnostic"):
            result["window_diagnostic_type"] = "STALE_ENDPOINT_SNAPSHOT_HISTORICAL"
            result["current_opportunity_status"] = "UNKNOWN"

        if cid != cfg["chain_id"]:
            raise RuntimeError(f"chainId mismatch: expected {cfg['chain_id']}, got {cid}")
        if lnum is None or lts is None:
            raise RuntimeError("latest number or timestamp missing")

        if window_from is not None and window_to is not None:
            if window_from > window_to:
                raise RuntimeError("invalid window bounds: window_from > window_to")
            lo = window_from
            lnum = window_to
            first = rpc.call("eth_getBlockByNumber", [hex(lo), False], span=[lo, lo])
            last_window = rpc.call("eth_getBlockByNumber", [hex(lnum), False], span=[lnum, lnum])
        else:
            lo = find_boundary(rpc, latest, max(0, lts - 3600))
            if lo is None:
                raise RuntimeError("timestamp boundary unavailable")
            first = rpc.call("eth_getBlockByNumber", [hex(lo), False], span=[lo, lo])
            last_window = latest

        firstts = jint((first or {}).get("timestamp"))
        window_end_ts = jint((last_window or {}).get("timestamp"))
        result["timestamp_anchors"] = {
            "from_block": lo,
            "from_timestamp": firstts,
            "to_block": lnum,
            "to_timestamp": window_end_ts,
            "duration_seconds": (window_end_ts - firstts) if firstts is not None and window_end_ts is not None else None,
        }

        # Adaptive getLogs
        chunk_size = cfg.get("chunk_size", 500)
        logs = fetch_logs_with_adaptive_chunking(rpc, lo, lnum, [TOPICS], initial_chunk=chunk_size)
        v4logs = fetch_logs_with_adaptive_chunking(rpc, lo, lnum, [V4_TOPIC], initial_chunk=chunk_size)

        # Runtime topic & shape validation
        tx_logs: dict[str, list[dict]] = {}
        for log in logs:
            th = log.get("transactionHash")
            if not th:
                continue
            topics = [str(t).lower() for t in log.get("topics", [])]
            data = log.get("data") or ""
            # V2: topic0 == TOPICS[0], 3 topics, data 258 hex chars (0x + 256)
            # V3: topic0 == TOPICS[1], 3 topics, data 322 hex chars (0x + 320)
            valid = (
                (topics and topics[0] == TOPICS[0] and len(topics) == 3 and len(data) == 258 and data.startswith("0x"))
                or (topics and topics[0] == TOPICS[1] and len(topics) == 3 and len(data) == 322 and data.startswith("0x"))
            )
            if valid:
                tx_logs.setdefault(th.lower(), []).append(log)

        # Candidates require >= 2 shape-valid V2/V3 Swap logs
        hashes = sorted(th for th, rows in tx_logs.items() if len(rows) >= 2)
        result["topic_log_tx_count"] = len({x.get("transactionHash", "").lower() for x in logs if x.get("transactionHash")})
        result["qualified_candidate_count"] = len(hashes)
        result["unsupported_event_evidence"] = {
            "uniswap_v4_signature": V4_SIGNATURE,
            "runtime_topic0": V4_TOPIC,
            "topic_logs": len(v4logs),
            "correctly_shaped_logs": sum(1 for x in v4logs if len(x.get("topics", [])) == 3 and len(x.get("data") or "") == 386),
            "classification": "UNKNOWN; V4/hook route and economics not analyzed",
            "other_nonstandard_topics": "UNKNOWN; not exhaustively scanned",
        }
        result["window"] = {
            "from_block": lo,
            "from_timestamp": firstts,
            "to_block": lnum,
            "to_timestamp": window_end_ts,
            "actual_seconds": (window_end_ts - firstts) if firstts is not None and window_end_ts is not None else None,
            "end_observed_utc": utc(),
            "log_count": len(logs),
            "candidate_tx_count": len(hashes),
            "getLogs_chunk_size_blocks": chunk_size,
            "recovery_of_attempt": recovery_of,
            "coverage": "timestamp-bounded candidate logs; archive/pruning completeness UNKNOWN",
        }
        result["candidate_count"] = len(hashes)
        result["candidate_sampling"] = {
            "selection": "lexicographically lowest lowercase transaction hashes after requiring >=2 correctly shaped supported V2/V3 Swap logs",
            "limit": max_candidates,
            "selected_count": min(len(hashes), max_candidates),
            "deterministic": True,
        }

        selected = hashes[:max_candidates]
        result["receipt_sample_count"] = len(selected)

        jsonl = outdir / "transactions.jsonl"
        csvpath = outdir / "transactions.csv"
        closure: list[dict] = []
        already: set[str] = set()
        if jsonl.exists():
            for old in jsonl.read_text().splitlines():
                try:
                    prior = json.loads(old)
                    oldtx = prior.get("tx") or {}
                    oldhash = oldtx.get("hash") or (prior.get("summary") or {}).get("tx_hash")
                    if oldhash:
                        already.add(oldhash.lower())
                        if prior.get("summary"):
                            closure.append(prior["summary"])
                except Exception:
                    pass

        with jsonl.open("a") as jf:
            for th in selected:
                if th.lower() in already:
                    continue
                rc = rpc.call("eth_getTransactionReceipt", [th])
                tx = rpc.call("eth_getTransactionByHash", [th])
                key = hashlib.sha256((name + th).encode()).hexdigest()[:12]
                if rc is None:
                    raise RuntimeError(f"receipt missing for candidate {th}")
                (outdir / f"{key}.receipt.json").write_text(json.dumps(rc, indent=2) + "\n")
                if tx is not None:
                    (outdir / f"{key}.tx.json").write_text(json.dumps(tx, indent=2) + "\n")

                pair = closure_transaction_pair(tx, th)
                diag = analyze(pair, rc, chain=name)
                row = {
                    "tx_hash": th,
                    "block_number": rc.get("blockNumber"),
                    "transaction_index": rc.get("transactionIndex"),
                    "from_signer": (tx or {}).get("from"),
                    "to": (tx or {}).get("to"),
                    "status": rc.get("status"),
                    "value_raw": (tx or {}).get("value"),
                    "swap_count": diag["swap_event_count"],
                    "observed_token_cycle": diag["observed_token_cycle"],
                    "closed_loop": diag["closed_loop"],
                    "full_closure": diag["full_closure"],
                    "net_profit": "UNKNOWN",
                    "bot_identity": "UNKNOWN",
                    "gas_fee_wei": diag["gas"]["fee_wei"],
                    "l1_fee_wei": str(jint(rc.get("l1Fee"))) if rc.get("l1Fee") is not None and jint(rc.get("l1Fee")) is not None else "UNKNOWN",
                    "fee_total": "UNKNOWN",
                    "unknown_reasons": diag["unknown_reasons"],
                    "evidence_errors": diag["evidence_errors"],
                }
                jf.write(json.dumps({"tx": tx, "receipt": rc, "closure": diag, "summary": row}) + "\n")
                jf.flush()
                closure.append(row)

        fields = [
            "tx_hash",
            "block_number",
            "transaction_index",
            "from_signer",
            "to",
            "status",
            "value_raw",
            "swap_count",
            "observed_token_cycle",
            "closed_loop",
            "full_closure",
            "net_profit",
            "bot_identity",
            "gas_fee_wei",
            "l1_fee_wei",
            "fee_total",
            "unknown_reasons",
            "evidence_errors",
        ]
        with csvpath.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            for row in closure:
                w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in row.items()})

        # Fee tracking:
        # User constraint: "无候选不额外追空fullblocks"
        if len(hashes) == 0:
            result["fee_sampling"] = {
                "sampled_block_numbers": [],
                "sampled_block_count": 0,
                "window_block_count": lnum - lo + 1 if lnum >= lo else 0,
                "coverage_fraction": 0.0,
                "candidate_top3_to": [],
                "same_to_failure_accounting": {
                    "candidate_target_addresses": [],
                    "matched_transaction_denominator": 0,
                    "known_status_count": 0,
                    "unknown_or_missing_status_count": "UNKNOWN_NO_MATCHED_TRANSACTIONS",
                    "known_success_count": 0,
                    "known_failure_count": 0,
                    "known_failure_execution_fees_wei": "UNKNOWN",
                    "known_failure_execution_fee_complete": False,
                    "l1_fee_total": "UNKNOWN",
                    "native_currency": "UNKNOWN",
                    "full_window_failure_count": "UNKNOWN",
                    "transactions": [],
                },
                "unsampled_window_fees": "UNKNOWN",
                "full_window_failure_cost": "UNKNOWN",
                "basis": "no candidates observed; omitted full block chasing per rule '无候选不额外追空fullblocks'",
            }
        else:
            # Deterministic block fee sample (max fee_blocks, default 20)
            random.seed(f"G024Y:{name}:{lo}:{lnum}")
            n = min(fee_blocks, max(0, lnum - lo + 1))
            sampled = sorted(random.sample(range(lo, lnum + 1), n)) if n else []
            sampled_full_transactions: list[dict] = []
            for bn in sampled:
                block = rpc.call("eth_getBlockByNumber", [hex(bn), True], span=[bn, bn])
                sampled_full_transactions.extend((block or {}).get("transactions", []) or [])

            candidate_txs: list[dict] = []
            for th in selected:
                key = hashlib.sha256((name + th).encode()).hexdigest()[:12]
                tp = outdir / f"{key}.tx.json"
                if tp.exists():
                    try:
                        candidate_txs.append(json.loads(tp.read_text()))
                    except Exception:
                        pass

            targets = candidate_to_targets(candidate_txs)
            receipt_map: dict[str, dict] = {}
            for tx in sampled_full_transactions:
                if not isinstance(tx, dict) or (tx.get("to") or "").lower() not in targets or not tx.get("hash"):
                    continue
                rec = rpc.call("eth_getTransactionReceipt", [tx["hash"]])
                if rec is not None:
                    receipt_map[tx["hash"].lower()] = rec

            same_to = same_to_failure_accounting(sampled_full_transactions, receipt_map, targets)
            result["fee_sampling"] = {
                "sampled_block_numbers": sampled,
                "sampled_block_count": len(sampled),
                "window_block_count": lnum - lo + 1,
                "coverage_fraction": len(sampled) / (lnum - lo + 1) if lnum >= lo else None,
                "candidate_top3_to": targets,
                "same_to_failure_accounting": same_to,
                "unsampled_window_fees": "UNKNOWN",
                "full_window_failure_cost": "UNKNOWN",
                "basis": "recipient targets selected only from observed candidate transactions; all matching sampled full-block transactions joined to receipts",
            }

        result["candidate_closure_summary"] = {
            "rows": len(closure),
            "closed_loop_true": sum(x["closed_loop"] is True for x in closure),
            "observed_token_cycle_true_diagnostic_only": sum(x["observed_token_cycle"] is True for x in closure),
            "closed_fixture": "NOT_TESTED",
            "WETH_native": "NOT_VALIDATED",
            "route": "UNKNOWN",
            "net_profit": "UNKNOWN",
            "infrastructure_cost": "UNKNOWN",
            "bot_count": "UNKNOWN",
        }

    except Exception as e:
        result["errors"].append(f"{type(e).__name__}: {e}")

    result["ended_utc"] = utc()
    result["requests_end_cumulative"] = rpc.count
    result["requests_this_run"] = rpc.count - result["requests_start_cumulative"]
    result["ledger_entries_cumulative"] = rpc.ledger_entries

    (outdir / "manifest.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", required=True)
    p.add_argument("--chains", nargs="*", choices=list(CHAINS), default=list(CHAINS))
    p.add_argument("--max-candidates", type=int, default=50)
    p.add_argument("--fee-blocks", type=int, default=20)
    p.add_argument("--from-block", type=int)
    p.add_argument("--to-block", type=int)
    p.add_argument("--recovery-of")
    p.add_argument("--output-version")
    a = p.parse_args()

    root = Path(a.data_dir)
    root.mkdir(parents=True, exist_ok=True)
    results = []

    if a.output_version and (Path(a.output_version).is_absolute() or len(Path(a.output_version).parts) != 1 or a.output_version in (".", "..")):
        p.error("--output-version must be a single safe path component")

    for chain in a.chains:
        if GLOBAL_HALT[0]:
            break
        results.append(analyze_chain(chain, root, a.max_candidates, a.fee_blocks, a.from_block, a.to_block, a.recovery_of, a.output_version))

    summary = (root / "runs" / a.output_version / "run-summary.json") if a.output_version else root / "run-summary.json"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
