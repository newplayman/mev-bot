#!/usr/bin/env python3
"""R028 gated single-feed/RPC capture launcher. Live capture is opt-in and fail-closed."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from tools import feed_recorder

FEED_HOST = "feed.mainnet.chain.robinhood.com"
LOCK_PATH = feed_recorder.DEFAULT_LOCK_FILE
ROOT = Path(__file__).resolve().parents[2]


def contains_feed_4xx(text: str) -> bool:
    return bool(re.search(r"\b(?:HTTP/1\.[01]\s+)?4\d\d\b|http_4xx=True", text))


def tree_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def connection_has_feed_peer(ss_output: str, ips: set[str]) -> bool:
    for line in ss_output.splitlines():
        fields = line.split()
        if len(fields) >= 5:
            peer = fields[4].rsplit(":", 1)[0].strip("[]")
            if peer in ips:
                return True
    return False


def hash_outputs(out_dir: Path) -> tuple[list[dict], int]:
    rows, total = [], 0
    for root, _, files in os.walk(out_dir):
        for name in sorted(files):
            path = Path(root) / name
            if path.name == "capture-manifest.json":
                continue
            digest = hashlib.sha256()
            size = 0
            with path.open("rb") as f:
                while chunk := f.read(1024 * 1024):
                    size += len(chunk)
                    digest.update(chunk)
            rows.append({"path": str(path.relative_to(out_dir)), "bytes": size, "sha256": digest.hexdigest()})
            total += size
    return rows, total


def acquire_phase2_feed_lock() -> int:
    try:
        return feed_recorder.acquire_feed_lock(LOCK_PATH)
    except Exception:
        raise RuntimeError("shared feed lock held; no capture started") from None


def notify_feed_4xx(run_id: str) -> None:
    notify = Path(os.environ.get(
        "T2_NOTIFY", "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify"))
    if not notify.is_file():
        return
    payload = json.dumps({"type": "alert", "cwd": str(ROOT),
                          "msg": f"[ALERT] feed 4xx [ESCALATE] R028 stopped immediately; run_id={run_id}"})
    subprocess.run([str(notify), payload], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def _read_gate(path: Path, role: str) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raise RuntimeError(f"{role} manifest unreadable") from None
    if not isinstance(doc, dict):
        raise RuntimeError(f"{role} manifest malformed")
    return doc


def validate_gates(phase1: dict, r018: dict) -> None:
    if phase1.get("status") != "PASS" or not re.fullmatch(r"[0-9a-f]{64}", str(phase1.get("accepted_sha256", ""))):
        raise RuntimeError("phase1 acceptance missing; no capture started")
    if (r018.get("status") != "EXITED" or r018.get("ten_min_pass") is not True
            or type(r018.get("validation_duration_seconds")) not in (int, float)
            or r018.get("validation_duration_seconds", 0) < 600
            or r018.get("feed_processes") != 0
            or r018.get("feed_connections") != 0 or r018.get("tests_status") != "PASS"
            or not re.fullmatch(r"[0-9a-f]{64}", str(r018.get("accepted_sha256", "")))):
        raise RuntimeError("R018 exit/SHA/tests/zero-connection gate missing; no capture started")
    source_path = Path(str(r018.get("source_path", "")))
    if not source_path.is_file():
        raise RuntimeError("R018 source file missing; no capture started")
    digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    if digest != r018.get("accepted_sha256"):
        raise RuntimeError("R018 source SHA mismatch; no capture started")
    test_path = Path(str(r018.get("tests_stdout_path", "")))
    if not test_path.is_file():
        raise RuntimeError("R018 test stdout missing; no capture started")
    test_digest = hashlib.sha256(test_path.read_bytes()).hexdigest()
    if (test_digest != r018.get("tests_stdout_sha256")
            or not re.search(rb"\bpassed\b|\bOK\b", test_path.read_bytes(), re.IGNORECASE)):
        raise RuntimeError("R018 test stdout SHA/result mismatch; no capture started")


def assert_no_existing_feed_connection() -> None:
    ips = {x[4][0] for x in socket.getaddrinfo(FEED_HOST, 443, type=socket.SOCK_STREAM)}
    if not shutil.which("ss"):
        raise RuntimeError("ss unavailable; cannot exclude existing feed connection")
    result = subprocess.run(["ss", "-Htn", "state", "established"], check=False,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if result.returncode != 0:
        raise RuntimeError("ss connection inventory failed")
    if connection_has_feed_peer(result.stdout, ips):
        raise RuntimeError("existing feed connection detected; no capture started")


def run_capture(run_id: str, out_dir: Path) -> int:
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", run_id):
        raise RuntimeError("run id must be UTC YYYYMMDDTHHMMSSZ")
    if out_dir.exists():
        raise RuntimeError("output directory exists; refusing overwrite")
    out_dir.mkdir(parents=True, mode=0o700)
    usage = shutil.disk_usage(out_dir.parent)
    if usage.total and usage.used / usage.total >= 0.90:
        raise RuntimeError("Ohio output filesystem at or above 90% used")
    raw_dir = out_dir / "feed_raw"
    summary = out_dir / "feed_summary.jsonl"
    mapping = out_dir / "feed_mapping.json"
    rpc_raw = out_dir / "rpc_raw"
    rpc_raw.mkdir(mode=0o700)
    feed_log = out_dir / "feed.stdout.log"
    rpc_log = out_dir / "rpc.stdout.log"
    feed_cmd = [sys.executable, str(ROOT / "tools" / "r028_feed_capture.py"),
                "--raw-dir", str(raw_dir), "--summary-file", str(summary),
                "--mapping-report", str(mapping), "--duration-seconds", "1800"]
    rpc_cmd = [sys.executable, str(ROOT / "tools" / "onchain_research" / "r028_rpc_capture.py"),
               "--main-file", "/home/ubuntu/rh/secrets.env",
               "--shadow-file", "/home/ubuntu/rh/rh_shadow_secrets.env",
               "--alchemy-file", "/home/ubuntu/rh/secrets/rpc_bench.env",
               "--raw-dir", str(rpc_raw), "--duration-seconds", "1800"]
    start = datetime.now(timezone.utc).isoformat()
    with feed_log.open("x", encoding="utf-8") as ffeed, rpc_log.open("x", encoding="utf-8") as frpc:
        rpc = subprocess.Popen(rpc_cmd, cwd=ROOT, stdout=frpc, stderr=subprocess.STDOUT,
                               start_new_session=True)
        feed = subprocess.Popen(feed_cmd, cwd=ROOT, stdout=ffeed, stderr=subprocess.STDOUT,
                                start_new_session=True)
        capture_deadline = time.monotonic() + 1800.0
        feed_stop_sent = False
        cap_hit = False
        status4xx = False
        while feed.poll() is None or rpc.poll() is None:
            if time.monotonic() >= capture_deadline and feed.poll() is None and not feed_stop_sent:
                os.killpg(feed.pid, 2)
                feed_stop_sent = True
            if tree_bytes(out_dir) > 450 * 1024 * 1024:
                cap_hit = True
                if feed.poll() is None:
                    os.killpg(feed.pid, 2)
                if rpc.poll() is None:
                    os.killpg(rpc.pid, 15)
                break
            if feed.poll() is not None:
                try:
                    status4xx = contains_feed_4xx(feed_log.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    status4xx = False
                if status4xx and rpc.poll() is None:
                    os.killpg(rpc.pid, 15)
            time.sleep(1.0)
        feed_rc = feed.wait()
    feed_text = feed_log.read_text(encoding="utf-8", errors="replace")
    status4xx = status4xx or contains_feed_4xx(feed_text) or feed_rc == 2
    if status4xx and rpc.poll() is None:
        os.killpg(rpc.pid, 15)
    rpc_rc = rpc.wait()
    alignment_path = out_dir / "feed_rpc_alignment.json"
    alignment_rc = 1
    required_rpc = [rpc_raw / f"{source}.jsonl" for source in
                    ("official", "chainstack_main", "chainstack_shadow", "alchemy")]
    if summary.exists() and all(p.exists() for p in required_rpc):
        alignment_cmd = [sys.executable, str(ROOT / "tools" / "r028_align_feed_rpc.py"),
                         "--feed-summary", str(summary), "--rpc-raw-dir", str(rpc_raw),
                         "--output", str(alignment_path)]
        aligned = subprocess.run(alignment_cmd, cwd=ROOT, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, check=False)
        alignment_rc = aligned.returncode
    file_manifest, total_bytes = hash_outputs(out_dir)
    summary_doc = {"run_id": run_id, "started_utc": start, "ended_utc": datetime.now(timezone.utc).isoformat(),
                   "feed_exit": feed_rc, "rpc_exit": rpc_rc,
                   "feed_4xx_detected": status4xx,
                   "uncompressed_output_bytes": tree_bytes(out_dir),
                   "output_cap_bytes": 500 * 1024 * 1024,
                   "output_cap_hit": cap_hit,
                   "artifact_total_bytes_before_manifest": total_bytes,
                   "artifact_files": file_manifest,
                   "feed_summary_sha256": hashlib.sha256(summary.read_bytes()).hexdigest() if summary.exists() else None,
                   "rpc_summary_sha256": hashlib.sha256((rpc_raw / "summary.json").read_bytes()).hexdigest()
                       if (rpc_raw / "summary.json").exists() else None,
                   "alignment_sha256": hashlib.sha256(alignment_path.read_bytes()).hexdigest()
                       if alignment_path.exists() else None,
                   "alignment_exit": alignment_rc,
                   "capture_result": ("STOP_4XX" if status4xx else
                                      "STOP_OUTPUT_CAP" if cap_hit else
                                      "COLLECTED_REQUIRES_OFFLINE_RECONCILIATION")}
    (out_dir / "capture-manifest.json").write_text(json.dumps(summary_doc, indent=2) + "\n", encoding="utf-8")
    if status4xx:
        notify_feed_4xx(run_id)
    return 2 if status4xx or cap_hit else (0 if feed_rc == 0 and rpc_rc == 0 else 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-offline-config", action="store_true",
                        help="derive router/selector and pool evidence from existing local R029 feedraw")
    parser.add_argument("--stage2-feed-raw", type=Path)
    parser.add_argument("--pool-report", type=Path)
    parser.add_argument("--topic-registry", type=Path)
    parser.add_argument("--pool-sample", type=Path)
    parser.add_argument("--config-template", type=Path)
    parser.add_argument("--config-output", type=Path)
    parser.add_argument("--target-pool-evidence-output", type=Path)
    parser.add_argument("--phase1-manifest", type=Path)
    parser.add_argument("--r018-manifest", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--start-capture", action="store_true")
    args = parser.parse_args()
    if args.build_offline_config:
        required = (args.stage2_feed_raw, args.pool_report, args.topic_registry, args.pool_sample,
                    args.config_template, args.config_output, args.target_pool_evidence_output)
        if not all(required):
            raise RuntimeError("offline config requires feedraw, pool/topic evidence, template, and output paths")
        from scripts.liq_wsnet.r028_funds_path import build_pool_evidence, build_stage2_router_config
        candidates = build_pool_evidence(args.pool_report, args.topic_registry, args.pool_sample)
        report = build_stage2_router_config(args.stage2_feed_raw, candidates, args.config_template,
                                            args.config_output, args.target_pool_evidence_output)
        print(json.dumps({"status": report["status"], "target_pool": report.get("target_pool"),
                          "candidate_count": report["candidate_count"],
                          "feed_raw_sha256": report["feed_raw_sha256"],
                          "evidence_path": str(args.target_pool_evidence_output),
                          "config_path": str(args.config_output)}, separators=(",", ":")))
        return 0 if report["status"] == "PASS" else 2
    if not all((args.phase1_manifest, args.r018_manifest, args.run_id, args.out_dir)):
        raise RuntimeError("capture mode requires phase1/R018 manifests, run id, and output directory")
    if not args.start_capture:
        print(json.dumps({"status": "READY_CHECK_ONLY", "network": False, "feed_connection": False,
                          "requires": ["phase1 PASS manifest", "R018 exited + tests PASS + zero connections",
                                       "explicit --start-capture", "shared Ohio feed lock"]}))
        return 0
    validate_gates(_read_gate(args.phase1_manifest, "phase1"), _read_gate(args.r018_manifest, "R018"))
    out_dir = args.out_dir.resolve()
    expected_parent = Path("/home/ubuntu/ohio_research/liq-r028-e2e").resolve()
    if out_dir.parent != expected_parent or not out_dir.name.startswith("run-"):
        raise RuntimeError("output path outside authorized task directory")
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = None
    try:
        try:
            fd = acquire_phase2_feed_lock()
        except Exception:
            raise RuntimeError("shared feed lock held; no capture started") from None
        assert_no_existing_feed_connection()
        print(json.dumps({"status": "GATES_PASS", "feed_lock": "held", "existing_feed_connections": 0}), flush=True)
        if out_dir.name != f"run-{args.run_id}":
            raise RuntimeError("output folder name must match run id")
        return run_capture(args.run_id, out_dir)
    finally:
        if fd is not None:
            feed_recorder.release_feed_lock(fd, LOCK_PATH)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Deliberately report only a safe class, never exception contents (URLs may carry credentials).
        print(json.dumps({"status": "STOP", "error_class": type(exc).__name__, "detail": "gate or capture failed closed"}), file=sys.stderr)
        raise SystemExit(2)
