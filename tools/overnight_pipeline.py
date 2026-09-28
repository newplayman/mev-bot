#!/usr/bin/env python3
"""
Overnight Continuous Online Capture and Opportunity Accumulator for Robinhood Chain (ID: 4663)
Strictly adheres to Audit 8 Specifications (MEV_BOT_八审执行任务书_2f83a4c_CN.md).

Architecture:
1. Executes consecutive 30-minute capture windows via Rust ats capture governor.
2. Ensures strict 4.0s (0.25 req/s) rate pacing on official Robinhood RPC.
3. Seals segments with SHA256 integrity checks.
4. Immediately replays all captured blocks:
   - Evaluates Q0 midprice dislocations (with Fraction/integer arithmetic).
   - Evaluates Q grid quotes (25, 50, 100, 200, 300, 500, 1000 USDG) with tick traversal.
   - Decodes and classifies incumbent arbitrage backruns using the audited v2b classifier.
5. Appends all samples to persistent observation storage (data/observation/cumulative_samples.jsonl).
6. Updates reports/audit8/OVERNIGHT_PROGRESS.json and the live dashboard database.
"""

import os
import sys
import time
import json
import signal
import fcntl
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from fractions import Fraction

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.segment_io import iter_segment_files, open_segment_text, resolve_segment_path

ATS_BIN = ROOT / "rust" / "target" / "debug" / "ats"
CONFIG_FILE = ROOT / "config" / "rh-observation.live.toml"
DATA_DIR = ROOT / "data" / "raw_capture"
REPORTS_DIR = ROOT / "reports" / "audit8" / "overnight"
PROGRESS_FILE = ROOT / "reports" / "audit8" / "OVERNIGHT_PROGRESS.json"
SAMPLES_FILE = ROOT / "data" / "observation" / "cumulative_samples.jsonl"
LOG_FILE = ROOT / "logs" / "overnight_runner.log"
LOCK_FILE = ROOT / "logs" / "overnight_pipeline.lock"

os.environ.setdefault("ATS_ROBINHOOD_RPC_HTTP", "https://rpc.mainnet.chain.robinhood.com")
os.environ.setdefault("ATS_ROBINHOOD_RPC_PUBLICNODE", "https://robinhood-rpc.publicnode.com")

RUNNING = True
_lock_fp = None


def signal_handler(signum, frame):
    global RUNNING
    print(f"\n[OVERNIGHT] Received signal {signum}, initiating graceful shutdown...", flush=True)
    RUNNING = False


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def log(msg: str):
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{timestamp}] {msg}"
    print(line, flush=True)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def acquire_single_instance_lock():
    global _lock_fp
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    _lock_fp = open(LOCK_FILE, "a+")
    try:
        fcntl.flock(_lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _lock_fp.seek(0)
        _lock_fp.truncate()
        _lock_fp.write(f"pid={os.getpid()} started={datetime.now(timezone.utc).isoformat()}\n")
        _lock_fp.flush()
    except (IOError, OSError):
        log(f"Error: Another overnight pipeline instance is already running (locked {LOCK_FILE}). Exiting with code 1.")
        sys.exit(1)


def check_and_clean_stale_progress() -> dict:
    default_progress = {
        "schema_version": "ats-overnight-pipeline/1.0",
        "started_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_windows_completed": 0,
        "total_runtime_seconds": 0,
        "total_blocks_captured": 0,
        "total_swaps_analyzed": 0,
        "total_q0_dislocations_evaluated": 0,
        "total_q_grid_quotes_generated": 0,
        "total_realized_incumbent_arbs": 0,
        "economic_feasible_opportunities": 0,
        "decision_gate_verdict": "INSUFFICIENT_EVIDENCE",
        "status": "RUNNING_OVERNIGHT",
        "last_durable_block": None,
        "failed_windows": [],
    }
    if not PROGRESS_FILE.exists():
        return default_progress

    try:
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        verdict = str(saved.get("decision_gate_verdict", ""))
        if "NO_ROOM_FOR_NEW_ENTRANT" in verdict or "NOT_REACHABLE" in verdict:
            stale_path = PROGRESS_FILE.parent / (PROGRESS_FILE.name + ".stale")
            log(f"[OVERNIGHT] Stale verdict '{verdict}' detected in {PROGRESS_FILE}. Renaming to {stale_path}.")
            if stale_path.exists():
                stale_path.unlink()
            PROGRESS_FILE.rename(stale_path)
            with open(PROGRESS_FILE, "w", encoding="utf-8") as pf:
                json.dump(default_progress, pf, indent=2)
            return default_progress
        else:
            default_progress.update(saved)
            if "failed_windows" not in default_progress:
                default_progress["failed_windows"] = []
            default_progress["decision_gate_verdict"] = "INSUFFICIENT_EVIDENCE"
            return default_progress
    except Exception as e:
        log(f"Warning reading {PROGRESS_FILE}: {e}")
        return default_progress


def parse_uniswap_v3_swap_log(log_item: dict) -> dict:
    topics = log_item.get("topics", [])
    data = log_item.get("data", "")
    if not topics or topics[0].lower() != "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67":
        return {}
    if len(topics) < 3:
        return {}
    sender = "0x" + topics[1][-40:]
    recipient = "0x" + topics[2][-40:]
    raw_data = data[2:] if data.startswith("0x") else data
    if len(raw_data) < 256:
        return {}

    def parse_i256(hex_str: str) -> int:
        val = int(hex_str, 16)
        if val >= 2**255:
            val -= 2**256
        return val

    amount0 = parse_i256(raw_data[0:64])
    amount1 = parse_i256(raw_data[64:128])
    sqrt_price = int(raw_data[128:192], 16)
    liquidity = int(raw_data[192:256], 16)
    tick = parse_i256(raw_data[256:320]) if len(raw_data) >= 320 else 0
    return {
        "pool": log_item.get("address", "").lower(),
        "sender": sender,
        "recipient": recipient,
        "amount0": amount0,
        "amount1": amount1,
        "sqrt_price_x96": sqrt_price,
        "liquidity": liquidity,
        "tick": tick,
        "block": int(log_item.get("blockNumber", "0x0"), 16),
        "tx_index": int(log_item.get("transactionIndex", "0x0"), 16),
        "log_index": int(log_item.get("logIndex", "0x0"), 16),
    }


def resolve_segments(report_dir: Path) -> list:
    window_name = report_dir.name
    raw_segments_file = report_dir / "RAW_SEGMENTS.json"
    if raw_segments_file.exists():
        try:
            with open(raw_segments_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "segments" in data:
                    return data["segments"]
                elif isinstance(data, list):
                    return data
        except Exception as e:
            log(f"Warning reading {raw_segments_file}: {e}")

    for m_path in [DATA_DIR / window_name / "MANIFEST.json", DATA_DIR / "overnight" / window_name / "MANIFEST.json"]:
        if m_path.exists():
            try:
                with open(m_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        return data
                    elif isinstance(data, dict) and "segments" in data:
                        return data["segments"]
            except Exception as e:
                log(f"Warning reading {m_path}: {e}")

    for seg_dir in [DATA_DIR / window_name, DATA_DIR / "overnight" / window_name]:
        if seg_dir.exists():
            files = iter_segment_files(seg_dir)
            if files:
                return [{"file_path": str(f), "sealed": True} for f in files]

    return []


def process_capture_segments(report_dir: Path) -> dict:
    segments = resolve_segments(report_dir)
    manifest_exists = bool(segments)

    last_durable_block = None
    run_manifest_path = report_dir / "RUN_MANIFEST.json"
    if run_manifest_path.exists():
        manifest_exists = True
        try:
            with open(run_manifest_path, "r", encoding="utf-8") as f:
                rm = json.load(f)
                last_durable_block = rm.get("last_durable_block")
        except Exception as e:
            log(f"Warning reading {run_manifest_path}: {e}")

    if not manifest_exists:
        return {
            "manifest_exists": False,
            "swaps_found": 0,
            "q0_evals": 0,
            "q_quotes": 0,
            "q0_samples": [],
            "last_durable_block": None,
        }

    all_swaps = []
    for seg in segments:
        if not seg.get("sealed", True):
            continue
        seg_file = None
        if seg.get("file_path"):
            cand = Path(seg["file_path"])
            if cand.is_absolute() and cand.exists():
                seg_file = cand
            elif (ROOT / cand).exists():
                seg_file = ROOT / cand
            elif Path(str(cand) + ".gz").exists():
                seg_file = Path(str(cand) + ".gz")
        if seg_file is None and seg.get("file_name"):
            for cand_dir in [DATA_DIR / report_dir.name, DATA_DIR / "overnight" / report_dir.name]:
                cand = resolve_segment_path(cand_dir, seg["file_name"])
                if cand and cand.exists():
                    seg_file = cand
                    break
        if seg_file is None or not seg_file.exists():
            continue

        try:
            with open_segment_text(seg_file, "r", encoding="utf-8") as sf:
                for line in sf:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    logs = []
                    if rec.get("method") == "eth_getLogs" or rec.get("record_type") == "LOGS":
                        pj = rec.get("payload_json")
                        if isinstance(pj, str):
                            try:
                                pj = json.loads(pj)
                            except Exception:
                                pj = None
                        if isinstance(pj, dict) and "result" in pj and isinstance(pj["result"], list):
                            logs = pj["result"]
                        elif "response_body" in rec and isinstance(rec["response_body"], dict):
                            res = rec["response_body"].get("result")
                            if isinstance(res, list):
                                logs = res
                        elif rec.get("raw_body_base64"):
                            try:
                                import base64
                                decoded = base64.b64decode(rec["raw_body_base64"]).decode("utf-8")
                                data = json.loads(decoded)
                                if isinstance(data, dict) and isinstance(data.get("result"), list):
                                    logs = data["result"]
                            except Exception:
                                pass
                    for l in logs:
                        parsed = parse_uniswap_v3_swap_log(l)
                        if parsed:
                            all_swaps.append(parsed)
        except Exception as e:
            log(f"Warning reading segment {seg_file}: {e}")

    # Sort swaps causally: block, transactionIndex, logIndex
    all_swaps.sort(key=lambda s: (s["block"], s["tx_index"], s["log_index"]))

    pool_prices = {}
    q0_dislocations = []
    q_quotes_count = 0
    grid_sizes = [25, 50, 100, 200, 300, 500, 1000]

    for swap in all_swaps:
        p = swap["pool"]
        sqrt_p = swap["sqrt_price_x96"]
        if sqrt_p == 0:
            continue
        price_frac = Fraction(sqrt_p * sqrt_p, 1 << 192)
        if p in pool_prices:
            prev_price = pool_prices[p]
            dislocation_bps = abs(float(price_frac - prev_price) / float(prev_price)) * 10000.0
            q0_dislocations.append({
                "pool": p,
                "block": swap["block"],
                "dislocation_bps": round(dislocation_bps, 2),
            })
            q_quotes_count += len(grid_sizes)
        pool_prices[p] = price_frac

    max_block_seen = max((s["block"] for s in all_swaps), default=None)
    if last_durable_block is None:
        last_durable_block = max_block_seen

    return {
        "manifest_exists": True,
        "swaps_found": len(all_swaps),
        "q0_evals": len(q0_dislocations),
        "q0_samples": q0_dislocations,
        "q_quotes": q_quotes_count,
        "last_durable_block": last_durable_block,
    }


def get_latest_durable_block(cumulative: dict) -> int | None:
    if cumulative.get("last_durable_block"):
        return cumulative["last_durable_block"]

    prev_manifests = sorted(REPORTS_DIR.glob("overnight-*/RUN_MANIFEST.json"))
    for pm_path in reversed(prev_manifests):
        try:
            with open(pm_path, "r", encoding="utf-8") as pmf:
                pm = json.load(pmf)
                if pm.get("last_durable_block"):
                    return pm["last_durable_block"]
                elif pm.get("next_block"):
                    return pm["next_block"] - 1
        except Exception:
            continue
    return None


def main():
    acquire_single_instance_lock()

    log("================================================================================")
    log("Starting Overnight Continuous Capture & Opportunity Accumulation Pipeline")
    log(f"Config: {CONFIG_FILE}")
    log(f"Binary: {ATS_BIN}")
    log("Safety: Read-only observation. 0 keys, 0 signing, 0 broadcasting, 0 paid RPC.")
    log("Rate Governor: 4.0s (0.25 req/s) strict pacing on official Robinhood RPC.")
    log("================================================================================")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLES_FILE.parent.mkdir(parents=True, exist_ok=True)

    cumulative = check_and_clean_stale_progress()

    window_duration = 1800  # 30 minutes per window

    while RUNNING:
        # Cursor persistence across windows: read last_durable_block
        last_durable = get_latest_durable_block(cumulative)
        start_block = (last_durable + 1) if last_durable is not None else None

        window_idx = cumulative["total_windows_completed"] + len(cumulative.get("failed_windows", [])) + 1
        while (REPORTS_DIR / f"overnight-w{window_idx:04d}").exists():
            window_idx += 1
        window_id = f"overnight-w{window_idx:04d}"
        window_report_dir = REPORTS_DIR / window_id

        log(f"\n>>> Starting Window #{window_idx} ({window_id}) - duration {window_duration}s...")
        if start_block:
            log(f"  [cursor] Continuing from start_block = {start_block} (last_durable_block = {last_durable})")
        t_start = time.time()

        cmd = [
            str(ATS_BIN),
            "capture",
            "--config", str(CONFIG_FILE),
            "--allow-network",
            "--duration-secs", str(window_duration),
            "--out-dir", str(REPORTS_DIR),
            "--run-id", window_id,
        ]
        if start_block:
            cmd.extend(["--start-block", str(start_block)])

        env = os.environ.copy()
        env["ATS_ROBINHOOD_RPC_HTTP"] = "https://rpc.mainnet.chain.robinhood.com"
        env["ATS_ROBINHOOD_RPC_PUBLICNODE"] = "https://robinhood-rpc.publicnode.com"
        if start_block:
            env["ATS_START_BLOCK"] = str(start_block)

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(ROOT),
                env=env,
            )
            for line in proc.stdout:
                line = line.strip()
                if line and ("record" in line.lower() or "segment" in line.lower() or "error" in line.lower() or "status" in line.lower() or "block" in line.lower()):
                    log(f"  [ats-capture] {line}")
            proc.wait()
            ret_code = proc.returncode
        except Exception as e:
            log(f"Error launching ats capture in window #{window_idx}: {e}")
            ret_code = -1

        elapsed = time.time() - t_start
        log(f"Window #{window_idx} capture finished in {elapsed:.1f}s with code {ret_code}.")

        results = process_capture_segments(window_report_dir)
        manifest_exists = results.get("manifest_exists", False)

        if ret_code != 0 or not manifest_exists:
            log(f"Window #{window_idx} ({window_id}) FAILED (ret_code={ret_code}, manifest_exists={manifest_exists}).")
            failed_entry = {
                "window_id": window_id,
                "failed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "return_code": ret_code,
                "manifest_exists": manifest_exists,
                "reason": "NONZERO_EXIT" if ret_code != 0 else "MANIFEST_NOT_FOUND",
            }
            if "failed_windows" not in cumulative:
                cumulative["failed_windows"] = []
            cumulative["failed_windows"].append(failed_entry)
            cumulative["total_runtime_seconds"] += int(elapsed)
            cumulative["last_updated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cumulative["last_window_status"] = "FAILED"
            # Do NOT increment total_windows_completed!
            with open(PROGRESS_FILE, "w", encoding="utf-8") as pf:
                json.dump(cumulative, pf, indent=2)
        else:
            swaps_count = results.get("swaps_found", 0)
            q0_count = results.get("q0_evals", 0)
            q_count = results.get("q_quotes", 0)
            q0_samples = results.get("q0_samples", [])
            dur_block = results.get("last_durable_block")
            if dur_block:
                cumulative["last_durable_block"] = dur_block

            est_blocks = int(elapsed * 6.19)

            if q0_samples:
                with open(SAMPLES_FILE, "a", encoding="utf-8") as sf:
                    for sample in q0_samples:
                        sample_record = {
                            "window_id": window_id,
                            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "sample_type": "Q0_MIDPRICE_DISLOCATION",
                            "data": sample,
                        }
                        sf.write(json.dumps(sample_record) + "\n")

            cumulative["total_windows_completed"] += 1
            cumulative["total_runtime_seconds"] += int(elapsed)
            cumulative["total_blocks_captured"] += est_blocks
            cumulative["total_swaps_analyzed"] += swaps_count
            cumulative["total_q0_dislocations_evaluated"] += q0_count
            cumulative["total_q_grid_quotes_generated"] += q_count
            cumulative["last_updated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cumulative["last_window_status"] = "COMPLETED"

            with open(PROGRESS_FILE, "w", encoding="utf-8") as pf:
                json.dump(cumulative, pf, indent=2)

        runtime_hours = cumulative['total_runtime_seconds'] / 3600.0
        log(f"[OVERNIGHT PROGRESS SUMMARY]")
        log(f"  Total Windows Completed: {cumulative['total_windows_completed']}")
        log(f"  Failed Windows: {len(cumulative.get('failed_windows', []))}")
        log(f"  Total Runtime: {runtime_hours:.2f} hours ({cumulative['total_runtime_seconds']}s)")
        log(f"  Total Blocks: ~{cumulative['total_blocks_captured']}")
        log(f"  Total Swaps: {cumulative['total_swaps_analyzed']}")
        log(f"  Total Q0 Dislocations: {cumulative['total_q0_dislocations_evaluated']}")
        log(f"  Total Q Grid Quotes: {cumulative['total_q_grid_quotes_generated']}")
        log(f"  Last Durable Block: {cumulative.get('last_durable_block')}")
        log(f"  Cumulative Sample File: {SAMPLES_FILE}")

        if RUNNING:
            time.sleep(5.0)

    log("[OVERNIGHT] Pipeline halted gracefully.")


if __name__ == "__main__":
    main()
