#!/usr/bin/env python3
"""
M1 Live Collector (FROZEN / BLOCKED in WP0):
High-density address-filtered real-time RPC capture and live dashboard updating
for Robinhood Chain (chain ID 4663).

Safety & Freeze Note (Audit 8 WP0):
- Bypasses Rust governor; cursor advances on RPC error.
- Prohibited from running until WP1 completes.
- Requires ATS_ALLOW_PROTOTYPE_COLLECTOR=1 environment variable to force execution.

Safety:
- Read-only capture (eth_chainId, eth_blockNumber, eth_getLogs).
- Strictly NO transaction signing or broadcasting.
"""

import argparse
import base64
import hashlib
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.m1_quote_pipeline import TARGET_POOLS, run_m1_pipeline
from tools.sync_observation_dashboard import sync_dashboard

USER_AGENT = "rh-ats/1.1"
DEFAULT_CHAIN_ID = 4663
CHAIN_ID_HEX = "0x1237"

PROVIDERS_CONFIG = [
    {
        "id": "robinhood-rpc-primary",
        "name": "PRIMARY_RPC · 主网官方端点",
        "url": "https://rpc.mainnet.chain.robinhood.com",
        "account": "rh-free-quota-1",
        "failure_domain": "rh-rpc-backend-1",
    },
    {
        "id": "robinhood-rpc-secondary",
        "name": "SECONDARY_RPC · PublicNode 备用端点",
        "url": "https://robinhood-rpc.publicnode.com",
        "account": "rh-free-quota-2",
        "failure_domain": "rh-rpc-backend-2",
    },
]

def iso8601_utc():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"

class ProviderState:
    def __init__(self, config):
        self.id = config["id"]
        self.name = config["name"]
        self.url = config["url"]
        self.account = config["account"]
        self.failure_domain = config["failure_domain"]
        self.state = "INITIALIZING"
        self.last_latency_ms = None
        self.consecutive_errors = 0
        self.total_requests = 0
        self.total_errors = 0
        self.retry_after_until = 0.0

    def is_available(self):
        return time.time() >= self.retry_after_until

    def record_success(self, latency_ms):
        self.state = "PROBED_OK"
        self.last_latency_ms = round(latency_ms, 1)
        self.consecutive_errors = 0
        self.total_requests += 1

    def record_error(self, status_code=None, retry_after=None):
        self.total_requests += 1
        self.total_errors += 1
        self.consecutive_errors += 1
        if status_code == 429:
            self.state = "RATE_LIMITED_429"
            cooldown = retry_after if (retry_after and retry_after > 0) else 5.0
            self.retry_after_until = time.time() + cooldown
        else:
            self.state = f"ERROR_{status_code}" if status_code else "NETWORK_ERROR"

    def to_dashboard_dict(self):
        return {
            "id": self.id,
            "account": self.account,
            "role": self.name,
            "state": self.state,
            "last_latency_ms": self.last_latency_ms if self.last_latency_ms is not None else 0,
            "failure_domain": self.failure_domain,
            "quota": "RPC_REQUEST",
        }

class RpcClientPool:
    def __init__(self, configs=PROVIDERS_CONFIG):
        self.providers = [ProviderState(c) for c in configs]
        self.http_429_count = 0

    def probe_all(self):
        print("[M1-Live] Probing all RPC providers for latency...")
        for p in self.providers:
            try:
                t0 = time.perf_counter()
                req_data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}).encode("utf-8")
                req = urllib.request.Request(
                    p.url,
                    data=req_data,
                    headers={"Content-Type": "application/json", "User-Agent": USER_AGENT}
                )
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    resp_body = resp.read()
                    lat_ms = (time.perf_counter() - t0) * 1000.0
                    parsed = json.loads(resp_body)
                    chain_id_res = parsed.get("result")
                    p.record_success(lat_ms)
                    print(f"  * {p.id}: {p.state} ({p.last_latency_ms} ms, chainId={chain_id_res})")
            except urllib.error.HTTPError as e:
                p.record_error(status_code=e.code)
                print(f"  * {p.id}: HTTP Error {e.code}")
            except Exception as e:
                p.record_error()
                print(f"  * {p.id}: Error: {e}")

    def call_rpc(self, method, params, request_id):
        # Try primary first if available, else secondary
        selected_order = [p for p in self.providers if p.is_available()]
        if not selected_order:
            # All cooling down, pick provider with earliest cooldown
            selected_order = sorted(self.providers, key=lambda p: p.retry_after_until)

        last_error = None
        for p in selected_order:
            payload_dict = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            payload_bytes = json.dumps(payload_dict).encode("utf-8")
            req = urllib.request.Request(
                p.url,
                data=payload_bytes,
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT}
            )

            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    raw_bytes = resp.read()
                    lat_ms = (time.perf_counter() - t0) * 1000.0
                    p.record_success(lat_ms)
                    return {
                        "provider": p,
                        "http_status": resp.status,
                        "raw_bytes": raw_bytes,
                        "latency_ms": lat_ms,
                        "error": None,
                    }
            except urllib.error.HTTPError as e:
                lat_ms = (time.perf_counter() - t0) * 1000.0
                retry_after = None
                if e.code == 429:
                    self.http_429_count += 1
                    ra_hdr = e.headers.get("Retry-After")
                    if ra_hdr:
                        try:
                            retry_after = float(ra_hdr)
                        except ValueError:
                            pass
                p.record_error(status_code=e.code, retry_after=retry_after)
                last_error = f"HTTP {e.code}: {e.reason}"
                print(f"[M1-Live] RPC {p.id} returned HTTP {e.code}, failing over...")
            except Exception as e:
                lat_ms = (time.perf_counter() - t0) * 1000.0
                p.record_error()
                last_error = str(e)
                print(f"[M1-Live] RPC {p.id} network exception ({e}), failing over...")

        raise RuntimeError(f"All RPC providers failed. Last error: {last_error}")

class M1LiveCollector:
    def __init__(self, run_id="m1-live", out_dir=None, duration=60, interval=1.0,
                 max_requests=100, start_block_offset=20, sync_dashboard_enabled=True,
                 batch_sync_interval=5.0):
        self.run_id = run_id
        self.duration = duration
        self.interval = interval
        self.max_requests = max_requests
        self.start_block_offset = start_block_offset
        self.sync_dashboard_enabled = sync_dashboard_enabled
        self.batch_sync_interval = batch_sync_interval

        if out_dir is not None:
            self.out_dir = Path(out_dir)
        else:
            self.out_dir = ROOT / f"reports/m0_real_capture/{self.run_id}"
        self.out_dir.mkdir(parents=True, exist_ok=True)

        self.boot_id = str(uuid.uuid4())
        self.pool = RpcClientPool()

        # Target pools for address filtering
        self.target_pools = list(TARGET_POOLS.keys())

        # Persistence state
        self.segment_index = 0
        self.current_segment_records = 0
        self.current_segment_bytes = 0
        self.current_segment_file = None
        self.current_segment_path = None
        self.current_segment_sha256 = hashlib.sha256()

        self.segments_created = []
        self.total_records_captured = 0
        self.total_bytes_captured = 0
        self.total_rpc_requests = 0

        self.start_block = None
        self.last_observed_head = None
        self.last_captured_block = None

        self.stop_requested = False
        self.stop_reason = "RUNNING"
        self.start_monotonic = time.monotonic()
        self.start_utc = iso8601_utc()
        self.last_sync_monotonic = self.start_monotonic

        # Signal handlers
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

    def _handle_signal(self, signum, frame):
        print(f"\n[M1-Live] Received signal {signum}, initiating graceful shutdown...")
        self.stop_requested = True
        self.stop_reason = "STOP_REASON_SIGNAL_INTERRUPT"

    def _open_segment(self):
        seg_id = f"segment_{self.segment_index:06d}"
        seg_name = f"{seg_id}.jsonl"
        self.current_segment_path = self.out_dir / seg_name
        self.current_segment_file = open(self.current_segment_path, "a", encoding="utf-8")
        self.current_segment_bytes = self.current_segment_path.stat().st_size if self.current_segment_path.exists() else 0
        self.current_segment_records = 0
        self.current_segment_sha256 = hashlib.sha256()
        print(f"[M1-Live] Active segment: {seg_name} at {self.current_segment_path}")

    def _rotate_segment_if_needed(self, max_records=5000, max_bytes=15 * 1024 * 1024):
        if self.current_segment_records >= max_records or self.current_segment_bytes >= max_bytes:
            self._close_segment(sealed=True)
            self.segment_index += 1
            self._open_segment()

    def _close_segment(self, sealed=False):
        if self.current_segment_file and not self.current_segment_file.closed:
            self.current_segment_file.flush()
            if sealed:
                self.current_segment_file.close()

        seg_id = f"segment_{self.segment_index:06d}"
        seg_name = f"{seg_id}.jsonl"
        seg_path = self.out_dir / seg_name

        # Compute accurate file sha256
        sha = hashlib.sha256()
        byte_size = 0
        if seg_path.exists():
            with open(seg_path, "rb") as f:
                while chunk := f.read(65536):
                    sha.update(chunk)
            byte_size = seg_path.stat().st_size

        seg_info = {
            "segment_id": seg_id,
            "file_name": seg_name,
            "file_path": str(seg_path),
            "record_count": self.current_segment_records,
            "byte_size": byte_size,
            "sha256": f"0x{sha.hexdigest()}",
            "sealed": sealed
        }
        # Update or append
        for i, existing in enumerate(self.segments_created):
            if existing["segment_id"] == seg_id:
                self.segments_created[i] = seg_info
                return
        self.segments_created.append(seg_info)

    def write_record(self, provider, method, params_summary, raw_bytes, payload_json, http_status, error_code=None):
        offset = self.current_segment_bytes
        byte_len = len(raw_bytes)
        payload_hash = "0x" + hashlib.sha256(raw_bytes).hexdigest()
        self.total_records_captured += 1
        self.current_segment_records += 1

        seg_id = f"segment_{self.segment_index:06d}"
        rec = {
            "run_id": self.run_id,
            "source_id": provider.id,
            "connection_id": f"{provider.id}-conn-1",
            "boot_id": self.boot_id,
            "local_record_seq": self.total_records_captured,
            "received_utc": iso8601_utc(),
            "received_monotonic_ns": time.monotonic_ns(),
            "payload_type": method,
            "byte_length": byte_len,
            "payload_hash": payload_hash,
            "segment_id": seg_id,
            "offset": offset,
            "parse_status": "SUCCESS" if payload_json is not None else "ERROR",
            "payload_json": payload_json,
            "raw_body_base64": base64.b64encode(raw_bytes).decode("ascii"),
            "request_id": self.total_rpc_requests,
            "method": method,
            "params_summary": params_summary,
            "http_status": http_status,
            "error_code": error_code
        }

        line = json.dumps(rec, ensure_ascii=False) + "\n"
        line_bytes = line.encode("utf-8")
        self.current_segment_file.write(line)
        self.current_segment_file.flush()

        self.current_segment_bytes += len(line_bytes)
        self.total_bytes_captured += len(line_bytes)

        self._rotate_segment_if_needed()

    def write_summary_artifacts(self, finished=False):
        self._close_segment(sealed=finished)
        now_utc = iso8601_utc()
        elapsed_secs = int(time.monotonic() - self.start_monotonic)

        last_durable = self.last_captured_block or self.last_observed_head or 0
        backlog = max(0, (self.last_observed_head or 0) - last_durable)

        # 1. CAPTURE_SUMMARY.json
        capture_summary = {
            "run_id": self.run_id,
            "status": self.stop_reason if finished else "ACTIVE_COLLECTING",
            "stop_reason": self.stop_reason if finished else "IN_PROGRESS",
            "records_captured": self.total_records_captured,
            "bytes_captured": self.total_bytes_captured,
            "segments_created": len(self.segments_created),
            "last_segment_id": f"segment_{self.segment_index:06d}",
            "start_block": self.start_block or 0,
            "end_block": self.last_captured_block or 0,
            "last_durable_block": last_durable,
            "last_observed_head": self.last_observed_head or 0,
            "pending_backlog_blocks": backlog,
            "rpc_requests_count": self.total_rpc_requests,
            "http_429_count": self.pool.http_429_count,
            "duration_secs": elapsed_secs,
            "coverage_status": "ADDRESS_FILTERED_M1",
            "message": f"M1 Live Address-Filtered Capture: {self.total_records_captured} records, {self.total_bytes_captured / 1024:.1f} KB, blocks {self.start_block}..{self.last_captured_block} across 4 target pools.",
            "providers": [p.to_dashboard_dict() for p in self.pool.providers],
            "quotas": [
                {
                    "account": p.account,
                    "unit": "RPC_REQUEST",
                    "cap": "1000",
                    "used": str(p.total_requests),
                    "reserved": "0",
                    "fraction": round(min(1.0, p.total_requests / 1000.0), 3),
                    "status": "ACTIVE · 真实主网请求用量" if p.total_requests > 0 else "STANDBY · 备用池就绪"
                }
                for p in self.pool.providers
            ]
        }
        with open(self.out_dir / "CAPTURE_SUMMARY.json", "w", encoding="utf-8") as f:
            json.dump(capture_summary, f, indent=2, ensure_ascii=False)

        # 2. RUN_MANIFEST.json
        run_manifest = {
            "run_id": self.run_id,
            "chain_id": DEFAULT_CHAIN_ID,
            "boot_id": self.boot_id,
            "started_utc": self.start_utc,
            "finished_utc": now_utc if finished else None,
            "duration_secs": elapsed_secs,
            "target_seconds": self.duration,
            "status": self.stop_reason if finished else "ACTIVE_COLLECTING",
            "stop_reason": self.stop_reason if finished else "IN_PROGRESS",
            "total_records": self.total_records_captured,
            "total_bytes": self.total_bytes_captured,
            "segments_count": len(self.segments_created),
            "profile": "READONLY_CAPTURE",
            "requested_start_block": self.start_block,
            "last_durable_block": last_durable,
            "last_observed_head": self.last_observed_head,
            "allow_network": True,
        }
        with open(self.out_dir / "RUN_MANIFEST.json", "w", encoding="utf-8") as f:
            json.dump(run_manifest, f, indent=2, ensure_ascii=False)

        # 3. BUDGET_USAGE.json
        budget_usage = {
            "duration_secs_limit": self.duration,
            "duration_secs_used": elapsed_secs,
            "rpc_requests_limit": self.max_requests,
            "rpc_requests_used": self.total_rpc_requests,
            "raw_bytes_limit": 67108864,
            "raw_bytes_used": self.total_bytes_captured,
            "http_429_count": self.pool.http_429_count,
            "budget_exhausted": self.total_rpc_requests >= self.max_requests or elapsed_secs >= self.duration,
            "stop_condition_met": self.stop_reason if finished else "NONE"
        }
        with open(self.out_dir / "BUDGET_USAGE.json", "w", encoding="utf-8") as f:
            json.dump(budget_usage, f, indent=2, ensure_ascii=False)

        # 4. RAW_SEGMENTS.json
        with open(self.out_dir / "RAW_SEGMENTS.json", "w", encoding="utf-8") as f:
            json.dump(self.segments_created, f, indent=2, ensure_ascii=False)

    def trigger_dashboard_sync(self):
        if not self.sync_dashboard_enabled:
            return
        try:
            # 1. Run M1 quote pipeline on current segments
            m1_report = run_m1_pipeline(run_id=self.run_id, segments_dir=self.out_dir, out_dir=self.out_dir)
            # 2. Sync to demo and observation sqlite DBs
            sync_dashboard(run_id=self.run_id, report_dir=self.out_dir)
            swaps = m1_report.get("total_swaps_decoded", 0) if m1_report else 0
            spreads = m1_report.get("same_block_spread_opportunities_evaluated", 0) if m1_report else 0
            print(f"[M1-Live] Dashboard synced: {swaps} swaps decoded, {spreads} spread evals.")
        except Exception as e:
            print(f"[M1-Live] Dashboard sync warning: {e}")

    def execute_capture(self):
        print("=" * 70)
        print(f"Starting M1 Live Collector on Robinhood Chain (ID: {DEFAULT_CHAIN_ID})")
        print(f"Run ID: {self.run_id}")
        print(f"Output Directory: {self.out_dir}")
        print(f"Duration: {self.duration}s | Poll Interval: {self.interval}s | Max Requests: {self.max_requests}")
        print(f"Address Filtering: Active ({len(self.target_pools)} DEX pools)")
        for p in self.target_pools:
            print(f"  - {p} ({TARGET_POOLS[p]['name']})")
        print("=" * 70)

        self._open_segment()

        # Step 1: Probe providers
        self.pool.probe_all()

        # Step 2: Verify chain ID
        self.total_rpc_requests += 1
        res = self.pool.call_rpc("eth_chainId", [], self.total_rpc_requests)
        cid_json = json.loads(res["raw_bytes"])
        cid_val = int(cid_json.get("result", "0x0"), 16)
        if cid_val != DEFAULT_CHAIN_ID:
            raise RuntimeError(f"Unexpected chain ID {cid_val}, expected {DEFAULT_CHAIN_ID}")
        self.write_record(res["provider"], "eth_chainId", "[]", res["raw_bytes"], cid_json, res["http_status"])
        print(f"[M1-Live] Verified Robinhood Mainnet Chain ID: {cid_val} ({hex(cid_val)})")

        # Step 3: Get initial head block
        self.total_rpc_requests += 1
        res = self.pool.call_rpc("eth_blockNumber", [], self.total_rpc_requests)
        head_json = json.loads(res["raw_bytes"])
        latest_head = int(head_json.get("result", "0x0"), 16)
        self.write_record(res["provider"], "eth_blockNumber", "[]", res["raw_bytes"], head_json, res["http_status"])

        self.last_observed_head = latest_head
        self.start_block = max(0, latest_head - self.start_block_offset)
        self.last_captured_block = self.start_block - 1
        print(f"[M1-Live] Current head: {latest_head}. Starting capture from block {self.start_block} (offset -{self.start_block_offset})")

        # Initial backfill logs query
        max_chunk = 30
        to_block = min(latest_head, self.start_block + max_chunk)
        self._fetch_logs(self.start_block, to_block)
        self.last_captured_block = to_block

        # Initial artifacts & sync
        self.write_summary_artifacts(finished=False)
        self.trigger_dashboard_sync()

        # Step 4: Real-time polling loop
        while not self.stop_requested:
            elapsed = time.monotonic() - self.start_monotonic
            if elapsed >= self.duration:
                self.stop_reason = "STOP_REASON_DURATION_REACHED"
                break
            if self.total_rpc_requests >= self.max_requests:
                self.stop_reason = "STOP_REASON_MAX_REQUESTS_REACHED"
                break

            # Poll latest head
            self.total_rpc_requests += 1
            try:
                res = self.pool.call_rpc("eth_blockNumber", [], self.total_rpc_requests)
                head_json = json.loads(res["raw_bytes"])
                current_head = int(head_json.get("result", "0x0"), 16)
                self.write_record(res["provider"], "eth_blockNumber", "[]", res["raw_bytes"], head_json, res["http_status"])
                self.last_observed_head = current_head
            except Exception as e:
                print(f"[M1-Live] Poll head warning: {e}")
                time.sleep(self.interval)
                continue

            # Check if there are new blocks to capture
            if current_head > self.last_captured_block:
                next_from = self.last_captured_block + 1
                next_to = min(current_head, next_from + max_chunk)
                logs_count = self._fetch_logs(next_from, next_to)
                self.last_captured_block = next_to
                print(f"[M1-Live] Blocks {next_from}..{next_to} (+{next_to - next_from + 1} blocks, head={current_head}): {logs_count} pool logs captured.")

            # Periodic batch sync
            if (time.monotonic() - self.last_sync_monotonic) >= self.batch_sync_interval:
                self.write_summary_artifacts(finished=False)
                self.trigger_dashboard_sync()
                self.last_sync_monotonic = time.monotonic()

            time.sleep(self.interval)

        # Finalization
        if self.stop_reason == "RUNNING":
            self.stop_reason = "STOP_REASON_COMPLETED"
        print(f"\n[M1-Live] Stopping collector. Reason: {self.stop_reason}")
        self.write_summary_artifacts(finished=True)
        self.trigger_dashboard_sync()
        print(f"[M1-Live] Finished. Total records: {self.total_records_captured}, Total bytes: {self.total_bytes_captured}")
        print(f"[M1-Live] Segments and reports located in {self.out_dir}")

    def _fetch_logs(self, from_b, to_b):
        if self.total_rpc_requests >= self.max_requests:
            return 0
        self.total_rpc_requests += 1

        logs_params = [{
            "fromBlock": hex(from_b),
            "toBlock": hex(to_b),
            "address": self.target_pools
        }]
        params_summary = f"[fromBlock={hex(from_b)}, toBlock={hex(to_b)}, address_count={len(self.target_pools)}]"

        res = self.pool.call_rpc("eth_getLogs", logs_params, self.total_rpc_requests)
        logs_json = json.loads(res["raw_bytes"])
        self.write_record(res["provider"], "eth_getLogs", params_summary, res["raw_bytes"], logs_json, res["http_status"])

        logs_list = logs_json.get("result") or []
        return len(logs_list)

def main():
    if os.environ.get("ATS_ALLOW_PROTOTYPE_COLLECTOR") != "1":
        print("ERROR: bypasses Rust governor; cursor advances on RPC error.", file=sys.stderr)
        print("Prototype collector is blocked until WP1 completes. To force run, set ATS_ALLOW_PROTOTYPE_COLLECTOR=1", file=sys.stderr)
        sys.exit(1)

    parser = argparse.ArgumentParser(description="M1 Live DEX Collector for Robinhood Chain (4663)")
    parser.add_argument("--duration", type=int, default=60, help="Run duration in seconds (default: 60)")
    parser.add_argument("--interval", type=float, default=1.0, help="Polling interval in seconds (default: 1.0)")
    parser.add_argument("--max-requests", type=int, default=100, help="Maximum RPC requests allowed (default: 100)")
    parser.add_argument("--out-dir", type=str, default="reports/m0_real_capture/m1-live", help="Output directory")
    parser.add_argument("--run-id", type=str, default="m1-live", help="Run identifier (default: m1-live)")
    parser.add_argument("--start-block-offset", type=int, default=20, help="Number of blocks prior to latest head to start from (default: 20)")
    parser.add_argument("--sync-dashboard", dest="sync_dashboard", action="store_true", default=True, help="Sync SQLite dashboard after runs (default: True)")
    parser.add_argument("--no-sync-dashboard", dest="sync_dashboard", action="store_false", help="Disable dashboard syncing")
    parser.add_argument("--batch-sync-interval", type=float, default=5.0, help="Interval in seconds between intermediate dashboard syncs (default: 5.0)")

    args = parser.parse_args()

    collector = M1LiveCollector(
        run_id=args.run_id,
        out_dir=args.out_dir,
        duration=args.duration,
        interval=args.interval,
        max_requests=args.max_requests,
        start_block_offset=args.start_block_offset,
        sync_dashboard_enabled=args.sync_dashboard,
        batch_sync_interval=args.batch_sync_interval
    )
    collector.execute_capture()

if __name__ == "__main__":
    main()
