#!/usr/bin/env python3
"""
tools/feed_stage0_capture_local.py -- Local Wrapper for Stage 0 Node Capture.

Runs on Mac local machine. Starts SSH connection to node, pipes node capture script
via stdin, streams stdout to external gzip file, tracks stderr progress, and enforces
strict safety rules:
1. No node filesystem writes or long unattended network captures by worker.
2. Hard byte cap (default 20GB); immediate graceful shutdown if cap exceeded.
3. No deletion of any output or external files.
4. Unique timestamped output filenames for gzip data and stderr logs.
5. Computes dynamic 2h volume projections and capacity margin from pilot run.
6. Strictly follows anti-falsification rules:
   - No pre-written conclusion sentences; all verdicts assembled dynamically from metrics.
   - No adjectives substituting for computation; explicit values and differences.
   - Self-detects and reports DEGENERATE criteria when sample count or time is near zero.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import signal
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_EXTERNAL_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture"
)
DEFAULT_LOGS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-logs"
)
DEFAULT_HARD_BYTE_CAP = 20_000_000_000  # 20 GB hard cap


def resolve_capture_dir(custom_path: Optional[str] = None) -> Path:
    if custom_path:
        p = Path(custom_path).resolve()
        if not str(p).startswith("/Volumes/My Passport/"):
            raise ValueError("capture destination must be external disk")
        p.mkdir(parents=True, exist_ok=True)
        return p
    if DEFAULT_EXTERNAL_DIR.exists():
        return DEFAULT_EXTERNAL_DIR
    DEFAULT_EXTERNAL_DIR.mkdir(parents=True, exist_ok=True)
    return DEFAULT_EXTERNAL_DIR


def compute_volume_projection(
    raw_bytes: int,
    gz_bytes: int,
    elapsed_s: float,
    max_cap_bytes: int = DEFAULT_HARD_BYTE_CAP,
    target_hours_s: float = 7200.0,
) -> Dict[str, Any]:
    """
    Computes volume projection for 2 hours (7200s).
    Strictly follows anti-falsification rules:
    - If elapsed_s <= 0 or counts are 0, marks as DEGENERATE.
    - Assembles verdicts dynamically from metrics with exact numeric differences.
    """
    if elapsed_s <= 0.5 or raw_bytes <= 0:
        return {
            "status": "DEGENERATE",
            "reason": f"elapsed_s={elapsed_s:.3f}s <= 0.5s or raw_bytes={raw_bytes} <= 0",
            "raw_rate_bps": None,
            "gz_rate_bps": None,
            "est_2h_raw_bytes": None,
            "est_2h_gz_bytes": None,
            "est_2h_gz_gib": None,
            "cap_diff_gib": None,
            "verdict": "DEGENERATE_SAMPLE_TOO_SMALL",
        }

    raw_rate_bps = raw_bytes / elapsed_s
    gz_rate_bps = gz_bytes / elapsed_s
    compression_ratio = raw_bytes / max(1, gz_bytes)

    est_2h_raw_bytes = raw_rate_bps * target_hours_s
    est_2h_gz_bytes = gz_rate_bps * target_hours_s
    est_2h_gz_gib = est_2h_gz_bytes / (1024.0 ** 3)
    cap_gib = max_cap_bytes / (1024.0 ** 3)
    diff_gib = cap_gib - est_2h_gz_gib

    is_within_cap = est_2h_gz_bytes <= max_cap_bytes
    verdict_code = "CAP_WITHIN_BUDGET" if is_within_cap else "CAP_EXCEEDED"

    # Assemble dynamic verdict sentence without static adjectives
    verdict_detail = (
        f"projected 2h compressed {est_2h_gz_gib:.4f} GiB vs cap {cap_gib:.4f} GiB "
        f"(diff: {diff_gib:+.4f} GiB, compression ratio: {compression_ratio:.2f}x)"
    )

    return {
        "status": "OK",
        "sample_elapsed_s": elapsed_s,
        "sample_raw_bytes": raw_bytes,
        "sample_gz_bytes": gz_bytes,
        "raw_rate_bps": raw_rate_bps,
        "gz_rate_bps": gz_rate_bps,
        "compression_ratio": compression_ratio,
        "est_2h_raw_bytes": est_2h_raw_bytes,
        "est_2h_gz_bytes": est_2h_gz_bytes,
        "est_2h_gz_gib": est_2h_gz_gib,
        "cap_bytes": max_cap_bytes,
        "cap_gib": cap_gib,
        "cap_diff_gib": diff_gib,
        "is_within_cap": is_within_cap,
        "verdict": verdict_code,
        "verdict_detail": verdict_detail,
    }


class LocalCaptureRunner:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.mode = args.mode
        self.duration = float(args.duration)
        self.max_bytes = int(args.max_bytes)
        self.out_dir = resolve_capture_dir(args.out_dir)

        timestamp = time.strftime("%Y%m%d_%H%M%S") + "_" + str(time.time_ns() % 1000000000)
        self.prefix = f"feed_stage0_{self.mode}_{timestamp}"
        self.data_path = self.out_dir / f"{self.prefix}.jsonl.gz"
        self.stderr_path = self.out_dir / f"{self.prefix}.stderr"
        self.summary_path = self.out_dir / f"{self.prefix}.summary.json"

        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.raw_bytes_received = 0
        self.gz_bytes_written = 0
        self.node_pid: Optional[int] = None
        self.start_wall = time.time()
        self.counts: Dict[str, int] = {}
        self.final_status = "INITIALIZING"

    def build_node_command(self) -> List[str]:
        node_script_args = [
            f"--duration={self.duration}",
            f"--inputs-dir={self.args.inputs_dir}",
            f"--p4-window-path={self.args.p4_window_path}",
            f"--max-rps={self.args.max_rps}",
            f"--sample-target={self.args.sample_target}",
            f"--sample-skip-heads={self.args.sample_skip_heads}",
        ]
        if self.args.pool_whitelist_file:
            node_script_args.append(f"--pool-whitelist-file={self.args.pool_whitelist_file}")
        if self.args.watchlist_file:
            node_script_args.append(f"--watchlist-file={self.args.watchlist_file}")

        escaped_args = " ".join(shlex.quote(a) for a in node_script_args)
        remote_cmd = f"python3 -u - {escaped_args}"

        if self.args.offline_mock:
            # Run locally against mock for offline verification
            return [sys.executable, "-u", "-"] + node_script_args

        ssh_host = self.args.node_host
        return ["ssh", "-T", "-C", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4", "-i", os.path.expanduser("~/.ssh/aws-rh.pem"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh_host, remote_cmd]

    def run(self) -> int:
        capture_script_path = Path(__file__).resolve().parent / "feed_stage0_capture.py"
        if not capture_script_path.exists():
            raise FileNotFoundError(f"Missing capture script: {capture_script_path}")

        script_payload = capture_script_path.read_bytes()
        cmd = self.build_node_command()

        sys.stderr.write(f"[LocalWrapper] Starting capture mode={self.mode} duration={self.duration}s\n")
        sys.stderr.write(f"[LocalWrapper] Data destination: {self.data_path}\n")
        sys.stderr.write(f"[LocalWrapper] Command: {' '.join(cmd)}\n")
        sys.stderr.flush()

        stderr_file = open(self.stderr_path, "wb")
        gz_out = gzip.GzipFile(filename=str(self.data_path), mode="wb", compresslevel=6)

        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                bufsize=0,
            )

            # Send the script payload into remote stdin then close stdin
            assert self.proc.stdin is not None
            self.proc.stdin.write(script_payload)
            self.proc.stdin.flush()
            self.proc.stdin.close()

            last_progress_time = time.time()
            buf = bytearray()

            assert self.proc.stdout is not None
            while True:
                chunk = self.proc.stdout.read(65536)
                if not chunk:
                    break

                self.raw_bytes_received += len(chunk)
                gz_out.write(chunk)
                gz_out.flush()

                # Check compressed size against hard cap
                current_gz_size = self.data_path.stat().st_size if self.data_path.exists() else 0
                self.gz_bytes_written = current_gz_size
                if current_gz_size >= self.max_bytes:
                    sys.stderr.write(
                        f"\n[ALERT] Reached hard byte cap ({current_gz_size} >= {self.max_bytes} bytes). Stopping gracefully.\n"
                    )
                    self.final_status = "STOPPED_BYTE_CAP"
                    self.proc.terminate()
                    break

                # Parse lines for progress tracking
                buf.extend(chunk)
                while b"\n" in buf:
                    line_bytes, _, buf = buf.partition(b"\n")
                    try:
                        obj = json.loads(line_bytes.decode("utf-8", errors="ignore"))
                        kind = obj.get("kind")
                        if kind:
                            self.counts[kind] = self.counts.get(kind, 0) + 1
                        if kind == "start":
                            self.node_pid = obj.get("pid")
                        elif kind == "progress":
                            p_counts = obj.get("counts")
                            if isinstance(p_counts, dict):
                                self.node_counts = p_counts
                        elif kind == "end":
                            self.final_status = obj.get("status", "COMPLETED")
                        elif kind == "guard_trip":
                            self.final_status = "GUARD_TRIP_P4_WINDOW"
                    except Exception:
                        pass

                now = time.time()
                if now - last_progress_time >= 5.0:
                    elapsed = now - self.start_wall
                    mb_raw = self.raw_bytes_received / (1024 * 1024)
                    mb_gz = self.gz_bytes_written / (1024 * 1024)
                    sys.stderr.write(
                        f"\r[Progress] Elapsed: {elapsed:.1f}s | Raw: {mb_raw:.2f} MB | Gz: {mb_gz:.2f} MB | "
                        f"Counts: {self.counts} | Node PID: {self.node_pid}"
                    )
                    sys.stderr.flush()
                    last_progress_time = now

            self.proc.wait()
            return_code = self.proc.returncode
            if self.final_status in ("INITIALIZING", ""):
                self.final_status = f"MISSING_END_EXIT_CODE_{return_code}"

            if return_code != 0 and self.final_status == "COMPLETED":
                self.final_status = f"EXIT_CODE_{return_code}"

        except KeyboardInterrupt:
            sys.stderr.write("\n[INTERRUPT] Received SIGINT, terminating remote session...\n")
            self.final_status = "USER_INTERRUPTED"
            if self.proc:
                self.proc.terminate()
                self.proc.wait(timeout=3.0)
        finally:
            gz_out.close()
            stderr_file.close()

        total_elapsed = time.time() - self.start_wall
        if self.data_path.exists():
            self.gz_bytes_written = self.data_path.stat().st_size

        # Compute volume projections and capacity safety
        proj = compute_volume_projection(
            raw_bytes=self.raw_bytes_received,
            gz_bytes=self.gz_bytes_written,
            elapsed_s=total_elapsed,
            max_cap_bytes=self.max_bytes,
        )

        summary = {
            "mode": self.mode,
            "target_duration_s": self.duration,
            "total_elapsed_s": total_elapsed,
            "final_status": self.final_status,
            "node_pid": self.node_pid,
            "data_file": str(self.data_path),
            "stderr_file": str(self.stderr_path),
            "raw_bytes_received": self.raw_bytes_received,
            "gz_bytes_written": self.gz_bytes_written,
            "counts": self.counts,
            "volume_projection_2h": proj,
        }

        with open(self.summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

        sys.stderr.write(f"\n[Done] Capture session finished. Final status: {self.final_status}\n")
        sys.stderr.write(f"[Summary] Raw: {self.raw_bytes_received} bytes, Compressed: {self.gz_bytes_written} bytes\n")
        sys.stderr.write(f"[Summary] Verdict: {proj.get('verdict')} - {proj.get('verdict_detail')}\n")
        sys.stderr.write(f"[Artifact] Summary saved to: {self.summary_path}\n")
        sys.stderr.flush()

        return 0 if self.final_status in ("COMPLETED", "CAP_SAFE") else 1


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local wrapper for feed stage 0 capture")
    parser.add_argument(
        "--mode",
        choices=["pilot60", "full7210"],
        default="pilot60",
        help="Capture mode (pilot60 = 60s pilot test; full7210 = full 2h capture)",
    )
    parser.add_argument("--duration", type=float, default=None, help="Override duration in seconds")
    parser.add_argument("--node-host", type=str, default="ubuntu@18.191.158.48", help="SSH host alias for node")
    parser.add_argument("--inputs-dir", type=str, default="/home/ubuntu/rhlive/inputs", help="Inputs dir on node")
    parser.add_argument("--pool-whitelist-file", type=str, default="", help="Path to pool_whitelist.json")
    parser.add_argument("--watchlist-file", type=str, default="", help="Path to watchlist.json")
    parser.add_argument("--p4-window-path", type=str, default="/data/census_work/P4_WINDOW", help="P4 guard path on node")
    parser.add_argument("--max-rps", type=float, default=1.0, help="Max requests per second")
    parser.add_argument("--sample-target", type=int, default=220, help="Target fullblock samples")
    parser.add_argument("--sample-skip-heads", type=int, default=5, help="Number of heads to skip before sampling")
    parser.add_argument("--out-dir", type=str, default="", help="External storage directory for outputs")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_HARD_BYTE_CAP, help="Hard byte cap (bytes)")
    parser.add_argument("--offline-mock", action="store_true", help="Run locally against mock instead of SSH")

    args = parser.parse_args(argv)

    if args.duration is None:
        args.duration = 60.0 if args.mode == "pilot60" else 7210.0

    return args


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    runner = LocalCaptureRunner(args)
    return runner.run()


if __name__ == "__main__":
    sys.exit(main())
