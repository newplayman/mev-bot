#!/usr/bin/env python3
"""External bounded persistent supervisor for Sei EVM arbitrage census.

Enforces:
- Hard wall-time deadline (default 2026-10-09T20:39:04Z from initial start, not reset)
- Strict disk storage budget (chain directory <= 2.0 GB, line directory <= 20.0 GB)
- Graceful termination of ONLY the owned census child process (no production processes affected)
- Preservation of raw swap_logs, receipts, txs, and logs upon exit
- Atomic status reporting with accurate progress and partial cache notation (no fictitious result on abort)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_DEADLINE_UTC = "2026-10-09T20:39:04Z"
DEFAULT_CHAIN_STORAGE_BUDGET_GB = 2.0
DEFAULT_LINE_STORAGE_BUDGET_GB = 20.0
FROZEN_FROM_BLOCK = 236591359
FROZEN_TO_BLOCK = 236638834
FROZEN_BLOCKS = FROZEN_TO_BLOCK - FROZEN_FROM_BLOCK + 1  # 47476


def parse_utc(ts_str: str) -> dt.datetime:
    ts_str = ts_str.strip().replace(" ", "T")
    if ts_str.endswith("Z"):
        ts_str = ts_str[:-1] + "+00:00"
    return dt.datetime.fromisoformat(ts_str)


def utc_now_str() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def inspect_progress(raw_dir: Path) -> dict:
    swap_logs_dir = raw_dir / "swap_logs"
    chunks_cached = 0
    total_swap_logs = 0
    if swap_logs_dir.exists():
        chunk_files = list(swap_logs_dir.glob("*.json.gz"))
        chunks_cached = len(chunk_files)

    receipts_count = 0
    receipts_file = raw_dir / "receipts.jsonl"
    if receipts_file.exists():
        try:
            with receipts_file.open("r", encoding="utf-8") as f:
                receipts_count = sum(1 for _ in f)
        except OSError:
            pass

    txs_count = 0
    txs_file = raw_dir / "txs.jsonl"
    if txs_file.exists():
        try:
            with txs_file.open("r", encoding="utf-8") as f:
                txs_count = sum(1 for _ in f)
        except OSError:
            pass

    return {
        "stage1_chunks_cached": chunks_cached,
        "stage1_total_chunks": 12,
        "receipts_cached": receipts_count,
        "txs_cached": txs_count,
    }


def write_status(status_file: Path, status_data: dict) -> None:
    tmp_file = status_file.with_suffix(".tmp")
    try:
        tmp_file.write_text(json.dumps(status_data, indent=2, ensure_ascii=False))
        tmp_file.replace(status_file)
    except Exception as e:
        print(f"[!] Warning: failed to write status file: {e}", file=sys.stderr)


class SeiSupervisor:
    def __init__(
        self,
        chain_id: int,
        rpc_file: Path,
        from_block: int,
        to_block: int,
        out_dir: Path,
        raw_dir: Path,
        deadline_utc: dt.datetime,
        chain_budget_gb: float,
        line_budget_gb: float,
        poll_interval: float = 5.0,
        workers: int = 1,
        no_competition: bool = True,
    ):
        self.chain_id = chain_id
        self.rpc_file = rpc_file
        self.from_block = from_block
        self.to_block = to_block
        self.out_dir = out_dir
        self.raw_dir = raw_dir
        self.deadline_utc = deadline_utc
        self.chain_budget_bytes = int(chain_budget_gb * 1024 * 1024 * 1024)
        self.line_budget_bytes = int(line_budget_gb * 1024 * 1024 * 1024)
        self.poll_interval = poll_interval
        self.workers = workers
        self.no_competition = no_competition

        self.supervisor_pid = os.getpid()
        self.child_proc: subprocess.Popen | None = None
        self.status_file = self.out_dir / "supervisor_status.json"
        self.log_file = self.out_dir / "collector.log"
        self.shutdown_reason: str | None = None
        self._stopping = False

    def setup_signal_handlers(self) -> None:
        def _handler(signum, frame):
            sig_name = signal.Signals(signum).name
            print(f"[*] Supervisor received {sig_name}, terminating child process...", flush=True)
            self.shutdown_reason = f"SIGNAL_{sig_name}"
            self.terminate_child()

        signal.signal(signal.SIGTERM, _handler)
        signal.signal(signal.SIGINT, _handler)
        signal.signal(signal.SIGHUP, _handler)

    def terminate_child(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self.child_proc and self.child_proc.poll() is None:
            child_pid = self.child_proc.pid
            print(f"[*] Sending SIGTERM to child census PID {child_pid}...", flush=True)
            try:
                self.child_proc.terminate()
                # wait up to 10 seconds for graceful exit
                for _ in range(20):
                    if self.child_proc.poll() is not None:
                        break
                    time.sleep(0.5)
                if self.child_proc.poll() is None:
                    print(f"[!] Child PID {child_pid} did not exit after 10s, sending SIGKILL...", flush=True)
                    self.child_proc.kill()
                    self.child_proc.wait(timeout=5)
            except ProcessLookupError:
                pass
            except Exception as e:
                print(f"[!] Error while terminating child process: {e}", file=sys.stderr, flush=True)

    def run(self) -> int:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.setup_signal_handlers()

        cmd = [
            sys.executable,
            "tools/onchain_research/evm_arb_census.py",
            "--chain-id", str(self.chain_id),
            "--rpc-file", str(self.rpc_file),
            "--from-block", str(self.from_block),
            "--to-block", str(self.to_block),
            "--workers", str(self.workers),
            "--out", str(self.out_dir),
            "--raw-dir", str(self.raw_dir),
        ]
        if self.no_competition:
            cmd.append("--no-competition")

        cmd_str = " ".join(cmd)
        started_utc = utc_now_str()
        print(f"[*] Supervisor PID {self.supervisor_pid} starting census child process...", flush=True)
        print(f"    Command: {cmd_str}", flush=True)
        print(f"    Deadline UTC: {self.deadline_utc.isoformat()}", flush=True)
        print(f"    Chain disk budget: {self.chain_budget_bytes / (1024**2):.1f} MB", flush=True)

        with self.log_file.open("a", encoding="utf-8") as log_f:
            log_f.write(f"\n--- [SUPERVISOR LAUNCH] UTC: {started_utc} Supervisor PID: {self.supervisor_pid} ---\n")
            log_f.write(f"--- Command: {cmd_str} ---\n")
            log_f.flush()

            self.child_proc = subprocess.Popen(
                cmd,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                cwd=str(Path.cwd()),
                text=True,
            )

        child_pid = self.child_proc.pid
        print(f"[*] Child census process spawned with PID {child_pid}", flush=True)

        status_record = {
            "supervisor_pid": self.supervisor_pid,
            "child_pid": child_pid,
            "command": cmd_str,
            "started_utc": started_utc,
            "deadline_utc": self.deadline_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "window": {
                "from_block": self.from_block,
                "to_block": self.to_block,
                "blocks": self.to_block - self.from_block + 1,
            },
            "status": "RUNNING",
            "is_partial": True,
            "census_completed": False,
            "last_heartbeat_utc": utc_now_str(),
            "progress": inspect_progress(self.raw_dir),
        }
        write_status(self.status_file, status_record)

        exit_code = 0
        try:
            while True:
                # 1. Check child process status
                ret = self.child_proc.poll()
                now_utc = dt.datetime.now(dt.timezone.utc)
                now_str = utc_now_str()

                # Progress & disk usage
                progress = inspect_progress(self.raw_dir)
                chain_dir_size = get_dir_size_bytes(self.out_dir.parent)
                line_dir = self.out_dir.parent.parent
                line_dir_size = get_dir_size_bytes(line_dir) if line_dir.exists() else chain_dir_size

                status_record.update({
                    "last_heartbeat_utc": now_str,
                    "progress": progress,
                    "chain_disk_bytes": chain_dir_size,
                    "chain_disk_mb": round(chain_dir_size / (1024 * 1024), 2),
                    "chain_disk_budget_mb": round(self.chain_budget_bytes / (1024 * 1024), 2),
                })

                if ret is not None:
                    # Child process exited on its own
                    print(f"[*] Child census process exited with return code {ret}", flush=True)
                    has_result = (self.out_dir / "result.json").exists()
                    status_record["child_exit_code"] = ret
                    if ret == 0 and has_result:
                        status_record["status"] = "COMPLETED"
                        status_record["is_partial"] = False
                        status_record["census_completed"] = True
                    else:
                        status_record["status"] = "ABORTED_CHILD_EXIT"
                        status_record["is_partial"] = True
                        status_record["census_completed"] = False
                    write_status(self.status_file, status_record)
                    exit_code = ret
                    break

                # 2. Check hard deadline
                if now_utc >= self.deadline_utc:
                    print(f"[!] Deadline reached ({self.deadline_utc.isoformat()}). Terminating child...", flush=True)
                    self.shutdown_reason = "DEADLINE_EXCEEDED"
                    self.terminate_child()
                    status_record["status"] = "STOPPED_DEADLINE_EXCEEDED"
                    status_record["reason"] = f"Wall time deadline {self.deadline_utc.isoformat()} reached"
                    status_record["is_partial"] = True
                    status_record["census_completed"] = False
                    status_record["note"] = "Partial cache preserved; not a completed census; no fictitious result created."
                    write_status(self.status_file, status_record)
                    exit_code = 124
                    break

                # 3. Check chain storage budget (<= 2 GB)
                if chain_dir_size >= self.chain_budget_bytes:
                    print(f"[!] Chain storage budget exceeded ({chain_dir_size} >= {self.chain_budget_bytes} bytes). Terminating child...", flush=True)
                    self.shutdown_reason = "DISK_BUDGET_EXCEEDED"
                    self.terminate_child()
                    status_record["status"] = "STOPPED_DISK_BUDGET_EXCEEDED"
                    status_record["reason"] = f"Chain directory size {chain_dir_size} exceeds budget {self.chain_budget_bytes}"
                    status_record["is_partial"] = True
                    status_record["census_completed"] = False
                    status_record["note"] = "Partial cache preserved; not a completed census; no fictitious result created."
                    write_status(self.status_file, status_record)
                    exit_code = 125
                    break

                # 4. Check line storage budget (<= 20 GB)
                if line_dir_size >= self.line_budget_bytes:
                    print(f"[!] Line storage budget exceeded ({line_dir_size} >= {self.line_budget_bytes} bytes). Terminating child...", flush=True)
                    self.shutdown_reason = "LINE_DISK_BUDGET_EXCEEDED"
                    self.terminate_child()
                    status_record["status"] = "STOPPED_LINE_DISK_BUDGET_EXCEEDED"
                    status_record["reason"] = f"Line directory size {line_dir_size} exceeds budget {self.line_budget_bytes}"
                    status_record["is_partial"] = True
                    status_record["census_completed"] = False
                    status_record["note"] = "Partial cache preserved; not a completed census; no fictitious result created."
                    write_status(self.status_file, status_record)
                    exit_code = 126
                    break

                write_status(self.status_file, status_record)
                time.sleep(self.poll_interval)

        except KeyboardInterrupt:
            print("\n[*] KeyboardInterrupt in supervisor, terminating child process...", flush=True)
            self.shutdown_reason = "KEYBOARD_INTERRUPT"
            self.terminate_child()
            status_record["status"] = "STOPPED_INTERRUPT"
            status_record["is_partial"] = True
            status_record["census_completed"] = False
            write_status(self.status_file, status_record)
            exit_code = 130

        return exit_code


def main() -> None:
    parser = argparse.ArgumentParser(description="External supervisor for Sei EVM arb census")
    parser.add_argument("--chain-id", type=int, default=1329)
    parser.add_argument("--rpc-file", type=str, default="tools/onchain_research/rpc_pools.json")
    parser.add_argument("--from-block", type=int, default=FROZEN_FROM_BLOCK)
    parser.add_argument("--to-block", type=int, default=FROZEN_TO_BLOCK)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--no-competition", action="store_true", default=True)
    parser.add_argument("--out", type=str, default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/census_6h")
    parser.add_argument("--raw-dir", type=str, default=None)
    parser.add_argument("--deadline-utc", type=str, default=DEFAULT_DEADLINE_UTC)
    parser.add_argument("--chain-budget-gb", type=float, default=DEFAULT_CHAIN_STORAGE_BUDGET_GB)
    parser.add_argument("--line-budget-gb", type=float, default=DEFAULT_LINE_STORAGE_BUDGET_GB)
    parser.add_argument("--poll-interval", type=float, default=5.0)

    args = parser.parse_args()

    out_path = Path(args.out).resolve()
    raw_path = Path(args.raw_dir).resolve() if args.raw_dir else out_path / "raw"
    rpc_path = Path(args.rpc_file).resolve()
    deadline = parse_utc(args.deadline_utc)

    supervisor = SeiSupervisor(
        chain_id=args.chain_id,
        rpc_file=rpc_path,
        from_block=args.from_block,
        to_block=args.to_block,
        out_dir=out_path,
        raw_dir=raw_path,
        deadline_utc=deadline,
        chain_budget_gb=args.chain_budget_gb,
        line_budget_gb=args.line_budget_gb,
        poll_interval=args.poll_interval,
        workers=args.workers,
        no_competition=args.no_competition,
    )
    code = supervisor.run()
    sys.exit(code)


if __name__ == "__main__":
    main()
