"""Node-only Nitro log guard; primary-owned read-only Nitro log summary.

No raw log is stored or transmitted.
Periodically queries docker logs or reads authorization log channel for Nitro.
Checks for behind, backlog, lagging, source errors, and P4 pause.
Outputs atomic JSON summary flags.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Any, List

STOPPED = False


def sig_handler(signum: int, frame: Any) -> None:
    global STOPPED
    STOPPED = True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Node-only Nitro log health summary guard")
    parser.add_argument("out_file", type=str, help="Output summary flag file path")
    parser.add_argument("duration_s", type=float, help="Maximum execution duration in seconds")
    parser.add_argument("--docker-container", type=str, default=None, help="Explicit docker container name to inspect (cannot be empty default)")
    parser.add_argument("--authorized-reader-file", type=str, default=None, help="Authorized log reader file channel")
    parser.add_argument("--test-mode", action="store_true", help="Explicit flag required when running in test mode with mock inputs")
    parser.add_argument("--p4-path", type=str, default="/data/census_work/P4_WINDOW", help="P4 window flag path")
    parser.add_argument("--sample-interval-s", type=float, default=5.0, help="Log sampling interval seconds")
    parser.add_argument("--sample-tail-lines", type=int, default=1000, help="Log tail lines")
    parser.add_argument("--sample-since-s", type=str, default="20s", help="Docker log since duration")
    parser.add_argument("--mock-log-input", type=str, default=None, help="Optional mock log file for testing (requires --test-mode)")
    parser.add_argument("--disk-check-path", type=str, default="/", help="Path to check filesystem statistics")
    parser.add_argument("--disk-min-avail-ratio", type=float, default=0.15, help="Minimum available ratio (default 0.15)")
    return parser.parse_args()


def check_root_disk_available(path: str = "/", min_ratio: float = 0.15) -> bool:
    try:
        st = os.statvfs(path)
        avail_ratio = st.f_bavail / st.f_blocks if st.f_blocks > 0 else 0.0
        return avail_ratio > min_ratio
    except Exception:
        return False


def main() -> int:
    signal.signal(signal.SIGTERM, sig_handler)
    signal.signal(signal.SIGINT, sig_handler)

    args = parse_args()

    # Source closure validation
    if args.mock_log_input is not None and not args.test_mode:
        sys.stderr.write(
            "REFUSE_TO_START_MOCK_IN_PRODUCTION: --mock-log-input is strictly forbidden in production mode; explicit --test-mode required\n"
        )
        return 71

    if args.mock_log_input is None and not args.docker_container and not args.authorized_reader_file:
        sys.stderr.write(
            "REFUSE_TO_START_NO_LOG_SOURCE: Must provide explicit --docker-container or --authorized-reader-file. Unverified default nitro container rejected.\n"
        )
        return 72

    out = Path(args.out_file)
    p4_path = Path(args.p4_path)

    start_mono = time.monotonic()
    deadline_mono = start_mono + args.duration_s

    # Ensure output parent dir exists
    out.parent.mkdir(parents=True, exist_ok=True)

    exit_reason = "NORMAL_COMPLETION"

    while time.monotonic() < deadline_mono and not STOPPED:
        if p4_path.exists():
            p4_seen = out.parent / "P4_SEEN"
            p4_seen.write_text("P4_WINDOW observed; no restart\n", encoding="utf-8")
            exit_reason = "P4_WINDOW_DETECTED"
            break

        if not check_root_disk_available(path=args.disk_check_path, min_ratio=args.disk_min_avail_ratio):
            exit_reason = "ROOT_DISK_USAGE_EXCEEDED_85_PERCENT"
            payload_data = {
                "matched_lines": 0,
                "source_error": True,
                "disk_error": True,
                "disk_usage_exceeded": True,
                "sampled_lines": 0,
                "observed_epoch": time.time(),
                "reason": exit_reason,
            }
            tmp = out.with_suffix(".next")
            tmp.write_text(f"disk_error {json.dumps(payload_data)}\n", encoding="utf-8")
            tmp.replace(out)
            break

        lines: List[str] = []
        source_error = False
        source_detail = "OK"

        if args.mock_log_input:
            mock_p = Path(args.mock_log_input)
            if mock_p.exists():
                try:
                    lines = mock_p.read_text(encoding="utf-8", errors="replace").splitlines()
                except Exception as ex:
                    source_error = True
                    source_detail = f"mock_read_failed_{type(ex).__name__}"
            else:
                source_error = True
                source_detail = "mock_file_not_found"
        elif args.authorized_reader_file:
            reader_p = Path(args.authorized_reader_file)
            if reader_p.exists():
                try:
                    content = reader_p.read_text(encoding="utf-8", errors="replace").strip()
                    lines = content.splitlines()
                except Exception as ex:
                    source_error = True
                    source_detail = f"authorized_reader_read_failed_{type(ex).__name__}"
            else:
                source_error = True
                source_detail = "authorized_reader_file_not_found"
        else:
            try:
                p = subprocess.run(
                    [
                        "docker",
                        "logs",
                        "--since",
                        args.sample_since_s,
                        "--tail",
                        str(args.sample_tail_lines),
                        str(args.docker_container),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                lines = p.stdout.splitlines() + p.stderr.splitlines()
                source_error = (p.returncode != 0)
                if source_error:
                    source_detail = f"docker_exit_{p.returncode}"
            except subprocess.TimeoutExpired:
                source_error = True
                source_detail = "docker_timeout_8s"
            except FileNotFoundError:
                source_error = True
                source_detail = "docker_binary_not_found"
            except Exception as ex:
                source_error = True
                source_detail = f"docker_exec_exception_{type(ex).__name__}"

        matches = sum(
            bool(re.search(r"\b(behind|backlog|lagging)\b", line, re.I))
            and not re.search(r"\b(?:behind|backlog)[=: ]+0\b", line, re.I)
            for line in lines
        )

        has_issue = source_error or (matches > 0)
        prefix = "behind backlog " if has_issue else "OK "
        status_word = "ERROR" if has_issue else "OK"
        verdict_reason = (
            f"source_error={source_error}_{source_detail}, matches={matches}"
            if has_issue
            else f"matches=0, sampled_lines={len(lines)}"
        )

        payload_data = {
            "status": status_word,
            "matched_lines": matches,
            "source_error": source_error,
            "source_detail": source_detail,
            "sampled_lines": len(lines),
            "observed_epoch": time.time(),
            "verdict_reason": verdict_reason,
        }
        payload = f"{prefix}{json.dumps(payload_data)}\n"

        tmp = out.with_suffix(".next")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(out)

        # Sleep in small slices to respond promptly to stop / p4
        steps = int(args.sample_interval_s / 0.25)
        for _ in range(max(1, steps)):
            if STOPPED or p4_path.exists():
                break
            time.sleep(0.25)

    return 0


if __name__ == "__main__":
    sys.exit(main())
