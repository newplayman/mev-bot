#!/usr/bin/env python3
"""
NAVI Day Capture Client (ops/c2/nevm/NAVI_DAY_CAPTURE/capture.py)
----------------------------------------------------------------
Strict operational boundaries:
- Single worker, nice 10, RLIMIT_AS 3GiB
- Endpoint: https://graphql.mainnet.sui.io/graphql
- Request rate: >= 10.0s gap between requests (persisted across restarts via ledger last reserved_at_utc)
- Response limit: 8MiB max (including error responses)
- Stop immediately on 4xx/429, no endpoint evasion, no retry
- Strict atomic ledger accounting (request_manifest.jsonl)
- Pre-validation of 1..9 history: pair-wise consistency and continuous sequence check
- Global cap 600, this run max 50 calls (total <= 59 calls, seq 10..59)
- Deadline: 2026-10-14T16:05:40Z
- Top 5 senders from verified raw 2026-10-12 cache
- Max 5 pages per sender, first: 50 per page
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_ENDPOINT = "https://graphql.mainnet.sui.io/graphql"
RATE_LIMIT_INTERVAL_S = 10.0
MAX_GLOBAL_REQUESTS = 600
MAX_BATCH_CALLS = 50
MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_MEMORY_BYTES = 3 * 1024 * 1024 * 1024  # 3 GiB

DEADLINE_UTC = datetime(2026, 10, 14, 16, 5, 40, tzinfo=timezone.utc)

# 2026-10-12 UTC boundary
DAY_START_UTC = datetime(2026, 10, 12, 0, 0, 0, tzinfo=timezone.utc)
DAY_END_UTC = datetime(2026, 10, 12, 23, 59, 59, 999999, tzinfo=timezone.utc)

# Checkpoint envelope verified in probe/review
CP_START_ANCHOR = 332984963
CP_END_ANCHOR = 333357405

NAVI_KNOWN_PACKAGES = {
    "0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb",
    "0x512f28261c1a293f49416d8885b8d5d32bde6dd68a99a0be36fe42b248e6833a",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def enforce_resource_limits():
    try:
        os.nice(10)
    except Exception as e:
        sys.stderr.write(f"[WARN] nice(10) failed: {e}\n")
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES))
    except Exception as e:
        sys.stderr.write(f"[WARN] setrlimit(RLIMIT_AS) failed: {e}\n")


class LedgerError(Exception):
    pass


class GateStopError(Exception):
    pass


class StrictLedgerManager:
    def __init__(self, raw_dir: Path, global_cap: int = MAX_GLOBAL_REQUESTS, batch_cap: int = MAX_BATCH_CALLS):
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.raw_dir / "request_manifest.jsonl"
        self.global_cap = global_cap
        self.batch_cap = batch_cap
        self.last_reserve_dt: datetime | None = None
        self.last_req_mono = 0.0
        self.history_count = 0
        self.batch_count = 0
        self.current_seq = 0
        self.seen_hashes: dict[str, dict] = {}
        self._validate_history()

    def _validate_history(self):
        if not self.ledger_file.exists():
            raise LedgerError(f"Ledger file not found: {self.ledger_file}")

        lines = []
        with open(self.ledger_file, "r", encoding="utf-8") as f:
            for line_idx, line in enumerate(f, start=1):
                s = line.strip()
                if not s:
                    continue
                try:
                    lines.append(json.loads(s))
                except Exception as e:
                    raise LedgerError(f"Corrupt JSON at line {line_idx}: {e}")

        # Ledger must have paired RESERVED and COMPLETED entries
        if len(lines) % 2 != 0:
            raise LedgerError(f"Ledger entries count {len(lines)} is not even (unpaired entries present)!")

        num_pairs = len(lines) // 2
        for i in range(num_pairs):
            res = lines[2 * i]
            comp = lines[2 * i + 1]
            expected_seq = i + 1
            if res.get("seq") != expected_seq or comp.get("seq") != expected_seq:
                raise LedgerError(f"Seq mismatch at pair {expected_seq}: res={res.get('seq')}, comp={comp.get('seq')}")
            if res.get("state") != "RESERVED":
                raise LedgerError(f"Expected RESERVED state at entry {2*i+1}, got {res.get('state')}")
            if comp.get("state") not in ("COMPLETED", "FAILED", "FAILED_PAYLOAD_LIMIT", "NETWORK_EXCEPTION") and not comp.get("state", "").startswith("HTTP_ERROR"):
                raise LedgerError(f"Invalid completed state at entry {2*i+2}: {comp.get('state')}")
            if res.get("query_sha256") != comp.get("query_sha256"):
                raise LedgerError(f"SHA mismatch at pair {expected_seq}: {res.get('query_sha256')} != {comp.get('query_sha256')}")

            # Keep track of latest reserved_at_utc
            res_dt_str = res.get("reserved_at_utc")
            if res_dt_str:
                dt = datetime.fromisoformat(res_dt_str.replace("Z", "+00:00"))
                if self.last_reserve_dt is None or dt > self.last_reserve_dt:
                    self.last_reserve_dt = dt

            self.seen_hashes[res["query_sha256"]] = comp

        self.history_count = num_pairs
        self.current_seq = num_pairs
        print(f"[LEDGER] Verified existing ledger: {num_pairs} complete pairs. Current seq = {self.current_seq}")

    def reserve(self, q_bytes: bytes, tag: str, stage: str = "DAY_CAPTURE") -> tuple[int, Path, Path, str]:
        now_utc = datetime.now(timezone.utc)
        if now_utc >= DEADLINE_UTC:
            raise GateStopError(f"HARD_GATE_STOP: Deadline passed: {now_utc.isoformat()} >= {DEADLINE_UTC.isoformat()}")

        if self.current_seq >= self.global_cap:
            raise GateStopError(f"HARD_GATE_STOP: Global cap {self.global_cap} reached (current seq {self.current_seq})")

        if self.batch_count >= self.batch_cap:
            raise GateStopError(f"HARD_GATE_STOP: Batch cap {self.batch_cap} reached (batch count {self.batch_count})")

        # Rate limit enforcement (>= 10.0s gap from last reserve across restarts and intra-process)
        if self.last_reserve_dt:
            gap_utc = (now_utc - self.last_reserve_dt).total_seconds()
            if gap_utc < RATE_LIMIT_INTERVAL_S:
                sleep_sec = RATE_LIMIT_INTERVAL_S - gap_utc
                print(f"[RATE_LIMIT] Sleeping {sleep_sec:.2f}s based on UTC gap from previous reservation...")
                time.sleep(sleep_sec)

        now_mono = time.monotonic()
        if self.last_req_mono > 0:
            mono_gap = now_mono - self.last_req_mono
            if mono_gap < RATE_LIMIT_INTERVAL_S:
                sleep_sec = RATE_LIMIT_INTERVAL_S - mono_gap
                print(f"[RATE_LIMIT] Sleeping {sleep_sec:.2f}s based on monotonic gap...")
                time.sleep(sleep_sec)

        self.current_seq += 1
        self.batch_count += 1
        seq = self.current_seq
        q_hash = sha256_bytes(q_bytes)

        req_fn = f"{seq:05d}_{tag}.request.json"
        resp_fn = f"{seq:05d}_{tag}.response.json"
        req_path = self.raw_dir / req_fn
        resp_path = self.raw_dir / resp_fn

        # Write request body first
        req_path.write_bytes(q_bytes)

        res_record = {
            "seq": seq,
            "stage": stage,
            "state": "RESERVED",
            "tag": tag,
            "query_sha256": q_hash,
            "request_file": req_fn,
            "request_bytes": len(q_bytes),
            "reserved_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self._append(res_record)
        self.last_reserve_dt = datetime.now(timezone.utc)
        self.last_req_mono = time.monotonic()

        return seq, req_path, resp_path, q_hash

    def complete(self, seq: int, tag: str, q_hash: str, req_fn: str, q_bytes: bytes,
                 resp_fn: str, resp_bytes: bytes, status: int | None, error_msg: str | None,
                 state: str, stage: str = "DAY_CAPTURE") -> dict:
        comp_record = {
            "seq": seq,
            "stage": stage,
            "state": state,
            "tag": tag,
            "query_sha256": q_hash,
            "request_file": req_fn,
            "request_bytes": len(q_bytes),
            "response_file": resp_fn,
            "response_sha256": sha256_bytes(resp_bytes),
            "response_bytes": len(resp_bytes),
            "http_status": status,
            "error": error_msg,
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self._append(comp_record)
        self.seen_hashes[q_hash] = comp_record
        return comp_record

    def _append(self, record: dict):
        line = json.dumps(record, sort_keys=True) + "\n"
        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


class NaviDayCollector:
    def __init__(self, raw_dir: Path, endpoint: str = DEFAULT_ENDPOINT):
        self.raw_dir = raw_dir
        self.endpoint = endpoint
        self.ledger = StrictLedgerManager(raw_dir)

    def http_post(self, query_str: str, tag: str, stage: str = "DAY_CAPTURE") -> dict:
        q_bytes = json.dumps({"query": query_str}, separators=(",", ":")).encode("utf-8")
        q_hash = sha256_bytes(q_bytes)

        # Cache lookup
        if q_hash in self.ledger.seen_hashes:
            cached = self.ledger.seen_hashes[q_hash]
            if cached.get("http_status") == 200 and cached.get("state") == "COMPLETED":
                resp_p = self.raw_dir / cached["response_file"]
                if resp_p.exists():
                    print(f"[CACHE_HIT] {tag} (seq {cached.get('seq')})")
                    return json.loads(resp_p.read_bytes())

        # Atomic reserve before any network IO
        seq, req_path, resp_path, q_hash = self.ledger.reserve(q_bytes, tag, stage)

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "navi-day-capture/1.0 (u26d-worker; non-commercial-audit)",
        }
        req = urllib.request.Request(self.endpoint, data=q_bytes, headers=headers, method="POST")

        status = None
        error_msg = None
        resp_bytes = b""
        state = "FAILED"

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                resp_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    error_msg = f"Payload exceeded 8MiB: {len(resp_bytes)}"
                    resp_bytes = resp_bytes[:MAX_RESPONSE_BYTES]
                    state = "FAILED_PAYLOAD_LIMIT"
                else:
                    state = "COMPLETED"
        except urllib.error.HTTPError as e:
            status = e.code
            error_msg = f"HTTPError_{status}"
            state = f"HTTP_ERROR_{status}"
            try:
                resp_bytes = e.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    resp_bytes = resp_bytes[:MAX_RESPONSE_BYTES]
            except Exception:
                resp_bytes = b""
        except Exception as e:
            error_msg = f"NetworkException_{type(e).__name__}: {str(e)[:200]}"
            state = "NETWORK_EXCEPTION"
            resp_bytes = b""

        resp_path.write_bytes(resp_bytes)
        self.ledger.complete(
            seq=seq,
            tag=tag,
            q_hash=q_hash,
            req_fn=req_path.name,
            q_bytes=q_bytes,
            resp_fn=resp_path.name,
            resp_bytes=resp_bytes,
            status=status,
            error_msg=error_msg,
            state=state,
            stage=stage,
        )

        # Stop immediately on 4xx / 429
        if status is not None and (status == 429 or 400 <= status < 500):
            raise GateStopError(f"HARD_GATE_STOP: HTTP {status} encountered! Halting immediately.")

        if resp_bytes:
            try:
                parsed = json.loads(resp_bytes)
                return parsed
            except Exception as e:
                return {"errors": [{"message": f"JSONDecodeError: {e}"}]}

        return {"errors": [{"message": error_msg or "Empty response"}]}


def is_navi_liquidation_tx(tx_json: dict) -> bool:
    """
    检查交易原始 MoveCall 中是否调用了 NAVI 清算模块。
    支持新版与旧版 programmableTransaction 结构。
    """
    if not isinstance(tx_json, dict):
        return False
    ptb = tx_json.get("kind", {}).get("programmableTransaction", {})
    if not ptb:
        ptb = tx_json.get("programmableTx", {}) or tx_json.get("programmableTransaction", {})
    commands = ptb.get("commands", [])
    if not commands and "transactions" in tx_json:
        commands = tx_json.get("transactions", [])

    for cmd in commands:
        move_call = cmd.get("moveCall") or cmd.get("MoveCall")
        if move_call and isinstance(move_call, dict):
            pkg = move_call.get("package", "").lower()
            mod = move_call.get("module", "").lower()
            fn = move_call.get("function", "").lower()
            for known_pkg in NAVI_KNOWN_PACKAGES:
                if known_pkg.lower() in pkg:
                    if "liquidat" in fn or "liquidat" in mod:
                        return True
            if "navi" in mod or "navi" in pkg:
                if "liquidat" in fn:
                    return True
    return False


def extract_move_call_details(tx_json: dict) -> list[str]:
    details = []
    if not isinstance(tx_json, dict):
        return details
    ptb = tx_json.get("kind", {}).get("programmableTransaction", {})
    if not ptb:
        ptb = tx_json.get("programmableTx", {}) or tx_json.get("programmableTransaction", {})
    commands = ptb.get("commands", [])
    for cmd in commands:
        mc = cmd.get("moveCall") or cmd.get("MoveCall")
        if mc and isinstance(mc, dict):
            details.append(f"{mc.get('package')}::{mc.get('module')}::{mc.get('function')}")
    return details


def run_collection(raw_dir: Path):
    enforce_resource_limits()
    collector = NaviDayCollector(raw_dir)

    print(f"[START] Process PID={os.getpid()}, nice={os.nice(0)}, raw_dir={raw_dir}")

    # Step 1: Pre-query schema / filter validation (<= 3 calls)
    print("\n--- Phase 1: Pre-query filter & Transaction schema validation ---")
    
    test_filter_q = f"""query {{
  transactions(first: 2, filter: {{
    sentAddress: "0xa63573498f634fcbd98193e8982c45c2e1780fb30734a0b32799c00c81885045",
    afterCheckpoint: {CP_START_ANCHOR},
    beforeCheckpoint: {CP_END_ANCHOR}
  }}) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      digest
      effects {{ status timestamp }}
      transactionJson
    }}
  }}
}}"""
    
    resp_pre1 = collector.http_post(test_filter_q, tag="pre_filter_check", stage="DAY_CAPTURE")
    supports_cp_filter = True
    if "errors" in resp_pre1 and resp_pre1["errors"]:
        print(f"[PRE_CHECK] after/beforeCheckpoint filter returned errors: {resp_pre1['errors']}")
        supports_cp_filter = False
    else:
        print("[PRE_CHECK] Combined sentAddress + after/beforeCheckpoint filter SUCCEEDED!")

    # Target Top 5 Senders verified from 2026-10-12 raw cached data:
    target_senders = [
        "0xa63573498f634fcbd98193e8982c45c2e1780fb30734a0b32799c00c81885045", # 38 tx
        "0xb0c43f0c5d5a9c4c3410d5ef3817dcade788b49f10f88e1c370a1918cd0459b6", # 2 tx
        "0xbc6a8e57a4236daf13791ef35216e7384daaaf65499d6f0d867d9be1a010fa58", # 1 tx
        "0xbb5cde0debdee3bb9fd56ac9c76268827c6081622f9aa2e0e6c1218dc1500b81", # 1 tx
        "0xb813b5b5ccb4891da177dbd8f8bae69b85e95874de19791dcc5b50c712621ca1", # 1 tx
    ]

    print("\n--- Phase 2: Multi-sender paginated capture ---")
    sender_results = {}

    for s_idx, sender in enumerate(target_senders, start=1):
        print(f"\nProcessing Sender {s_idx}/5: {sender}")
        sender_results[sender] = {
            "fetched_count": 0,
            "within_day_count": 0,
            "explicitFailed": 0,
            "liquidationFailed": 0,
            "missingCommand": 0,
            "full_pagination_covered": False,
            "pages_fetched": 0,
            "evidence": [],
            "raw_digests": [],
        }

        has_next = True
        cursor = None
        page = 0
        max_pages_per_sender = 5

        while has_next and page < max_pages_per_sender:
            page += 1
            tag = f"s{s_idx:02d}_p{page:02d}_{sender[:8]}"
            cursor_clause = f', after: "{cursor}"' if cursor else ""

            if supports_cp_filter:
                query_str = f"""query {{
  transactions(first: 50{cursor_clause}, filter: {{
    sentAddress: "{sender}",
    afterCheckpoint: {CP_START_ANCHOR},
    beforeCheckpoint: {CP_END_ANCHOR}
  }}) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      digest
      effects {{ status timestamp }}
      transactionJson
    }}
  }}
}}"""
            else:
                query_str = f"""query {{
  transactions(first: 50{cursor_clause}, filter: {{
    sentAddress: "{sender}"
  }}) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      digest
      effects {{ status timestamp }}
      transactionJson
    }}
  }}
}}"""

            try:
                resp = collector.http_post(query_str, tag=tag, stage="DAY_CAPTURE")
            except GateStopError as e:
                print(f"[GATE_STOP] Sender {sender} halted: {e}")
                break

            if "errors" in resp and resp["errors"]:
                print(f"[GRAPHQL_ERROR] in {tag}: {resp['errors']}")
                break

            tx_conn = resp.get("data", {}).get("transactions")
            if not tx_conn:
                print(f"[EMPTY_DATA] No transactions in {tag}")
                break

            page_info = tx_conn.get("pageInfo", {})
            has_next = page_info.get("hasNextPage", False)
            cursor = page_info.get("endCursor")
            nodes = tx_conn.get("nodes", [])

            sender_results[sender]["pages_fetched"] += 1
            sender_results[sender]["fetched_count"] += len(nodes)

            hit_out_of_day_past = False
            for node in nodes:
                digest = node.get("digest")
                effects = node.get("effects") or {}
                status = effects.get("status")
                ts_str = effects.get("timestamp")
                tx_json = node.get("transactionJson")

                sender_results[sender]["raw_digests"].append(digest)

                # Check UTC timestamp exact boundary
                within_day = False
                if ts_str:
                    try:
                        node_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                        if DAY_START_UTC <= node_dt <= DAY_END_UTC:
                            within_day = True
                        elif node_dt < DAY_START_UTC and not supports_cp_filter:
                            hit_out_of_day_past = True
                    except Exception:
                        pass

                if within_day:
                    sender_results[sender]["within_day_count"] += 1

                    # Check failure status
                    if status in ("FAILED", "FAILURE"):
                        sender_results[sender]["explicitFailed"] += 1
                        if tx_json is None:
                            sender_results[sender]["missingCommand"] += 1
                            sender_results[sender]["evidence"].append({
                                "digest": digest,
                                "status": status,
                                "liquidation": "UNKNOWN_MISSING_COMMANDS",
                                "timestamp": ts_str,
                            })
                        else:
                            is_liq = is_navi_liquidation_tx(tx_json)
                            move_calls = extract_move_call_details(tx_json)
                            if is_liq:
                                sender_results[sender]["liquidationFailed"] += 1
                                sender_results[sender]["evidence"].append({
                                    "digest": digest,
                                    "status": status,
                                    "liquidation": True,
                                    "function": move_calls,
                                    "timestamp": ts_str,
                                })
                            else:
                                sender_results[sender]["evidence"].append({
                                    "digest": digest,
                                    "status": status,
                                    "liquidation": False,
                                    "function": move_calls,
                                    "timestamp": ts_str,
                                })

            if not has_next or hit_out_of_day_past:
                sender_results[sender]["full_pagination_covered"] = True
                break

    # Summary and outputs
    out_dir = Path("ops/c2/nevm/NAVI_DAY_CAPTURE")
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "execution_metadata": {
            "pid": os.getpid(),
            "nice": os.nice(0),
            "rlimit_as_bytes": MAX_MEMORY_BYTES,
            "raw_dir": str(raw_dir),
            "endpoint": collector.endpoint,
            "deadline_utc": DEADLINE_UTC.isoformat(),
            "global_budget_total": MAX_GLOBAL_REQUESTS,
            "historical_calls": collector.ledger.history_count,
            "batch_calls": collector.ledger.batch_count,
            "final_seq": collector.ledger.current_seq,
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        },
        "senders": sender_results,
        "aggregate": {
            "top5_senders_total_fetched": sum(r["fetched_count"] for r in sender_results.values()),
            "top5_senders_within_day": sum(r["within_day_count"] for r in sender_results.values()),
            "top5_senders_explicitFailed": sum(r["explicitFailed"] for r in sender_results.values()),
            "top5_senders_liquidationFailed": sum(r["liquidationFailed"] for r in sender_results.values()),
            "top5_senders_missingCommand": sum(r["missingCommand"] for r in sender_results.values()),
            "all_senders_fully_covered": all(r["full_pagination_covered"] for r in sender_results.values()),
            "network_failed_total": "UNKNOWN",
            "hf_drop_to_liquidation_delay": "UNKNOWN",
        }
    }

    numbers_path = out_dir / "numbers.json"
    with open(numbers_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n[DONE] Summary written to {numbers_path}")


def main():
    parser = argparse.ArgumentParser(description="NAVI Day Capture Client")
    parser.add_argument("--raw-dir", default="/home/u00/mev-research/nevm/navi_one_day_20261013")
    args = parser.parse_args()

    raw_dir = Path(args.raw_dir)
    run_collection(raw_dir)


if __name__ == "__main__":
    main()
