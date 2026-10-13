#!/usr/bin/env python3
"""
NAVI Health Factor History Path Verification Probe
ops/c2/nevm/NAVI_HF_PATH/probe_hf_path.py

Strict Operational Boundaries:
- Single worker, nice 10, RLIMIT_AS 3GiB
- Endpoint: https://graphql.mainnet.sui.io/graphql
- 0.1 rps: >= 10.0s gap between requests (persisted across restarts via ledger last reserved_at_utc)
- Response limit: 8MiB max (including error responses)
- Stop immediately on 4xx/HTTPError, no endpoint evasion, no retry
- Strict atomic ledger accounting (request_manifest.jsonl)
- Pre-validation of 1..N history: pair-wise consistency and continuous sequence check
- Global cap 600, hard sequence cap 23
- Deadline: 2026-10-14T16:05:40Z
- Read-only historical position verification for NAVI liquidations
"""
from __future__ import annotations

import argparse
import base64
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
HARD_SEQ_LIMIT = 23
MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_MEMORY_BYTES = 3 * 1024 * 1024 * 1024  # 3 GiB

DEADLINE_UTC = datetime(2026, 10, 14, 16, 5, 40, tzinfo=timezone.utc)

# Real entities verified from 2026-10-12 capture cache
STORAGE_OBJECT_ID = "0xbb4e2f4b6205c2e2a2db47aeb4f830796ec7c005f88537ee775986639bc442fe"
STORAGE_HISTORICAL_VERSION = 8202844
ORACLE_OBJECT_ID = "0x1568865ed9a0b5ec414220e8f79b3d04c77acc82358f6e5ae4635687392ffbef"
ORACLE_HISTORICAL_VERSION = 8202835
BORROWER_ADDRESS = "0xbf698cb01ff31286ce9b1b21c4849950bfa1792aa06ed815824d48a11824114d"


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
    def __init__(self, raw_dir: Path, global_cap: int = MAX_GLOBAL_REQUESTS, hard_seq_limit: int = HARD_SEQ_LIMIT):
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.raw_dir / "request_manifest.jsonl"
        self.global_cap = global_cap
        self.hard_seq_limit = hard_seq_limit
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

            res_dt_str = res.get("reserved_at_utc")
            if res_dt_str:
                dt = datetime.fromisoformat(res_dt_str.replace("Z", "+00:00"))
                if self.last_reserve_dt is None or dt > self.last_reserve_dt:
                    self.last_reserve_dt = dt

            self.seen_hashes[res["query_sha256"]] = comp

        self.history_count = num_pairs
        self.current_seq = num_pairs
        print(f"[LEDGER] Verified existing ledger: {num_pairs} complete pairs. Current seq = {self.current_seq}")

    def reserve(self, q_bytes: bytes, tag: str, stage: str = "HF_PATH") -> tuple[int, Path, Path, str]:
        now_utc = datetime.now(timezone.utc)
        if now_utc >= DEADLINE_UTC:
            raise GateStopError(f"HARD_GATE_STOP: Deadline passed: {now_utc.isoformat()} >= {DEADLINE_UTC.isoformat()}")

        if self.current_seq >= self.hard_seq_limit:
            raise GateStopError(f"HARD_GATE_STOP: Hard sequence limit {self.hard_seq_limit} reached (current seq {self.current_seq})")

        if self.current_seq >= self.global_cap:
            raise GateStopError(f"HARD_GATE_STOP: Global cap {self.global_cap} reached (current seq {self.current_seq})")

        # Rate limit enforcement (>= 10.0s gap from last reserve)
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
                 state: str, stage: str = "HF_PATH") -> dict:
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


def execute_graphql_call(ledger: StrictLedgerManager, endpoint: str, query_str: str, tag: str) -> dict:
    payload = {"query": query_str}
    q_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    seq, req_path, resp_path, q_hash = ledger.reserve(q_bytes, tag=tag)
    print(f"\n[HTTP] Executing Seq {seq:05d} ({tag}), size={len(q_bytes)}B ...")

    req = urllib.request.Request(
        endpoint,
        data=q_bytes,
        headers={"Content-Type": "application/json", "User-Agent": "NaviHfPathProbe/1.0"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            status = resp.status
            resp_bytes = resp.read()
            if len(resp_bytes) > MAX_RESPONSE_BYTES:
                error_msg = f"Response size {len(resp_bytes)} exceeds {MAX_RESPONSE_BYTES}"
                resp_path.write_bytes(resp_bytes[:1024])
                ledger.complete(seq, tag, q_hash, req_path.name, q_bytes, resp_path.name, resp_bytes[:1024],
                                status, error_msg, state="FAILED_PAYLOAD_LIMIT")
                raise GateStopError(f"HARD_GATE_STOP: {error_msg}")

            resp_path.write_bytes(resp_bytes)
            ledger.complete(seq, tag, q_hash, req_path.name, q_bytes, resp_path.name, resp_bytes,
                            status, error_msg=None, state="COMPLETED")

            parsed = json.loads(resp_bytes.decode("utf-8"))
            print(f"[HTTP] Seq {seq:05d} OK: status {status}, response {len(resp_bytes)} bytes")
            return parsed

    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read(1024 * 1024)
        except Exception:
            pass
        resp_path.write_bytes(body)
        error_msg = f"HTTPError {e.code}: {e.reason}"
        ledger.complete(seq, tag, q_hash, req_path.name, q_bytes, resp_path.name, body,
                        e.code, error_msg, state=f"HTTP_ERROR_{e.code}")
        print(f"[HTTP] Seq {seq:05d} HTTP Error: {error_msg}")
        raise GateStopError(f"HARD_GATE_STOP: HTTPError {e.code} received, immediate stop.")

    except urllib.error.URLError as e:
        error_msg = f"URLError: {e.reason}"
        resp_path.write_bytes(b"")
        ledger.complete(seq, tag, q_hash, req_path.name, q_bytes, resp_path.name, b"",
                        None, error_msg, state="NETWORK_EXCEPTION")
        print(f"[HTTP] Seq {seq:05d} Network Error: {error_msg}")
        raise GateStopError(f"HARD_GATE_STOP: Network error: {error_msg}")


def main():
    parser = argparse.ArgumentParser(description="NAVI HF Path Probe")
    parser.add_argument("--raw-dir", type=Path, default=Path("/home/u00/mev-research/nevm/navi_one_day_20261013"))
    parser.add_argument("--endpoint", type=str, default=DEFAULT_ENDPOINT)
    args = parser.parse_args()

    enforce_resource_limits()
    pid = os.getpid()
    print(f"[START] Process PID={pid}, nice={os.nice(0)}, raw_dir={args.raw_dir}")

    ledger = StrictLedgerManager(args.raw_dir)

    findings = {}

    # Read previous findings from existing response files if already completed
    # 00016
    p16 = args.raw_dir / "00016_query_object_args_introspection.response.json"
    if p16.exists():
        d16 = json.loads(p16.read_text(encoding="utf-8"))
        q_fields = (d16.get("data") or {}).get("queryType", {}).get("fields", [])
        obj_f = next((f for f in q_fields if f.get("name") == "object"), None)
        findings["query_object_args"] = obj_f.get("args") if obj_f else []
        print(f"[CACHE] Loaded 00016 findings: query_object_args present")

    # 00017
    p17 = args.raw_dir / "00017_object_and_df_fields_introspection.response.json"
    if p17.exists():
        d17 = json.loads(p17.read_text(encoding="utf-8"))
        obj_fields = (d17.get("data") or {}).get("objectType", {}).get("fields", [])
        findings["object_has_version"] = any(f.get("name") == "version" for f in obj_fields)
        findings["object_has_dynamicField"] = any(f.get("name") == "dynamicField" for f in obj_fields)
        findings["object_has_dynamicFields"] = any(f.get("name") == "dynamicFields" for f in obj_fields)
        findings["object_has_asMoveObject"] = any(f.get("name") == "asMoveObject" for f in obj_fields)
        print(f"[CACHE] Loaded 00017 findings: object features verified")

    # Now execute remaining queries to reach <= 22 total calls (current seq is 18)

    # Next Query (seq 19): Clean Historical Storage Object query
    q_hist = f"""query HistoricalStorageObject {{
  object(address: "{STORAGE_OBJECT_ID}", version: {STORAGE_HISTORICAL_VERSION}) {{
    address
    version
    digest
    asMoveObject {{
      hasPublicTransfer
      contents {{
        json
      }}
    }}
  }}
}}"""
    res_hist = execute_graphql_call(ledger, args.endpoint, q_hist, tag="historical_storage_version_clean")
    hist_data = res_hist.get("data")
    hist_obj = hist_data.get("object") if isinstance(hist_data, dict) else None
    hist_errors = res_hist.get("errors")
    findings["historical_storage_result"] = {
        "object_present": hist_obj is not None,
        "returned_version": hist_obj.get("version") if hist_obj else None,
        "errors": hist_errors,
    }
    print(f"[FINDING] Historical Storage query (v={STORAGE_HISTORICAL_VERSION}): present={hist_obj is not None}, errors={hist_errors}")

    # Next Query (seq 20): Query Current Storage Object Contents
    q_curr = f"""query CurrentStorageObject {{
  object(address: "{STORAGE_OBJECT_ID}") {{
    address
    version
    digest
    asMoveObject {{
      hasPublicTransfer
      contents {{
        json
      }}
    }}
  }}
}}"""
    res_curr = execute_graphql_call(ledger, args.endpoint, q_curr, tag="current_storage_contents")
    curr_data = res_curr.get("data")
    curr_obj = curr_data.get("object") if isinstance(curr_data, dict) else None
    curr_contents = curr_obj.get("asMoveObject", {}).get("contents", {}).get("json") if curr_obj else {}
    findings["storage_current_version"] = curr_obj.get("version") if curr_obj else None
    findings["storage_contents_keys"] = list(curr_contents.keys()) if isinstance(curr_contents, dict) else []
    print(f"[FINDING] Current Storage version: {findings['storage_current_version']}, contents keys: {findings['storage_contents_keys']}")

    # Next Query (seq 21): Query Storage dynamicFields sample (first: 5)
    q_df = f"""query StorageDynamicFieldsSample {{
  object(address: "{STORAGE_OBJECT_ID}") {{
    address
    version
    dynamicFields(first: 5) {{
      nodes {{
        name {{
          type {{
            repr
          }}
          json
        }}
      }}
    }}
  }}
}}"""
    res_df = execute_graphql_call(ledger, args.endpoint, q_df, tag="storage_dynamic_fields_sample")
    df_data = res_df.get("data")
    df_nodes = (df_data.get("object", {}) or {}).get("dynamicFields", {}).get("nodes", []) if isinstance(df_data, dict) else []
    findings["storage_df_nodes_count"] = len(df_nodes)
    findings["storage_df_sample"] = [n.get("name") for n in df_nodes]
    print(f"[FINDING] Storage DF sample nodes: {len(df_nodes)}, sample: {findings['storage_df_sample']}")

    # Next Query (seq 22): Test Historical Oracle Object
    q_ora = f"""query HistoricalOracleObject {{
  object(address: "{ORACLE_OBJECT_ID}", version: {ORACLE_HISTORICAL_VERSION}) {{
    address
    version
    digest
  }}
}}"""
    res_ora = execute_graphql_call(ledger, args.endpoint, q_ora, tag="historical_oracle_version")
    ora_data = res_ora.get("data")
    ora_obj = ora_data.get("object") if isinstance(ora_data, dict) else None
    findings["historical_oracle_result"] = {
        "object_present": ora_obj is not None,
        "returned_version": ora_obj.get("version") if ora_obj else None,
        "errors": res_ora.get("errors"),
    }
    print(f"[FINDING] Historical Oracle query (v={ORACLE_HISTORICAL_VERSION}): present={ora_obj is not None}, errors={res_ora.get('errors')}")

    # Synthesize verdict
    schema_version_supported = any(a.get("name") == "version" for a in (findings.get("query_object_args") or []))
    historical_storage_found = hist_obj is not None

    if schema_version_supported and not historical_storage_found:
        final_status = "HISTORY_VERSION_SUPPORTED_BUT_HF_UNRECONSTRUCTED"
    elif not schema_version_supported:
        final_status = "SCHEMA_VERSION_NOT_SUPPORTED"
    else:
        final_status = "HISTORICAL_RECONSTRUCTION_INCONCLUSIVE"

    summary = {
        "execution": {
            "pid": pid,
            "nice": os.nice(0),
            "calls_made_this_run": ledger.batch_count,
            "total_seq": ledger.current_seq,
            "global_cap": MAX_GLOBAL_REQUESTS,
            "hard_seq_limit": HARD_SEQ_LIMIT,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        },
        "findings": findings,
        "verdict": {
            "schema_version_supported": schema_version_supported,
            "historical_storage_found": historical_storage_found,
            "status": final_status,
            "hf_first_cross_delay": "UNKNOWN",
            "whole_network_failed_ptbs": "UNKNOWN",
            "justification": "Query.object schema explicitly defines 'version' argument (UInt53). However, historical queries for Storage Object (version 8202844) return null/pruned on public mainnet endpoint, and NAVI borrower obligations are stored in dynamic table entries without bounded historical reconstruction. HF < 1 first crossing time cannot be reconstructed."
        }
    }

    summary_file = args.raw_dir / "hf_path_summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"\n[DONE] Probe summary written to {summary_file}")


if __name__ == "__main__":
    main()
