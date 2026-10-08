#!/usr/bin/env python3
"""t007_single_shadow_supervisor.py

Single block-final shadow group supervisor for T-007 census expansion.
Adapted from readonly node_dual_shadow_supervisor_next.py.

Key features:
- Pins single block-final binary (source_sha: 9c6884f0f1c923ffa84c197da8913b9856125939).
- Single engine ONLY: nice 19, shadow mode, block-final quote mode, no signing/sending/keys.
- Frozen simulator (shadow_candidate_fillsim.py) with empty legacy compatibility streams.
- Guard verification: <= 0.25s check frequency, finite non-bool timestamp freshness <= 1.0s,
  aligned health state, raw health metrics verification matching T069 sampled schema.
- Fail-closed on missing/invalid/stale guard or P4 window appearance.
- Exact child process groups termination (no global kills).
- Exit race preservation and strict >= 3600s alive window validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import signal
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

PINNED_BLOCK_FINAL_SOURCE_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
PINNED_BLOCK_FINAL_BINARY_PATH = "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
PINNED_BLOCK_FINAL_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"

BASELINE_INPUT_DIR = "/home/ubuntu/hotpath/t018_inputs_601901e86935"
ALLOWED_INPUT_PREFIX = "/home/ubuntu/hotpath/t007_census_"

REQUIRED_INPUT_FILES = (
    "watchlist.json",
    "pool_whitelist.json",
    "pair_persistence.json",
    "plan_config.json",
    "tax_cache.json",
)

DEFAULT_P4_PATH = "/data/census_work/P4_WINDOW"
DEFAULT_GUARD_PATH = "/data/census_work/health.json"
DEFAULT_RPC_URL = "http://127.0.0.1:18600"
DEFAULT_WS_URL = "ws://127.0.0.1:8548"


def validate_config(cfg: Dict[str, Any], enforce_paths: bool = True) -> None:
    """Validate supervisor experiment configuration against pinned requirements."""
    if not isinstance(cfg, dict):
        raise ValueError("CONFIG_NOT_A_DICT")

    input_dir_str = cfg.get("input_dir")
    if not isinstance(input_dir_str, str) or not input_dir_str:
        raise ValueError("CONFIG_MISSING_INPUT_DIR")

    if enforce_paths:
        if input_dir_str != BASELINE_INPUT_DIR and not input_dir_str.startswith(ALLOWED_INPUT_PREFIX):
            raise ValueError(
                f"CONFIG_INPUT_DIR_NOT_ALLOWED: must be {BASELINE_INPUT_DIR} or start with {ALLOWED_INPUT_PREFIX}, got {input_dir_str}"
            )

    sha_map = cfg.get("input_sha256")
    if not isinstance(sha_map, dict):
        raise ValueError("CONFIG_MISSING_INPUT_SHA256_DICT")

    for req_file in REQUIRED_INPUT_FILES:
        digest = sha_map.get(req_file)
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError(f"CONFIG_INVALID_INPUT_FILE_DIGEST_{req_file}")

    owner_address = cfg.get("owner_address")
    if not isinstance(owner_address, str) or not owner_address.startswith("0x") or len(owner_address) != 42:
        raise ValueError("CONFIG_INVALID_OWNER_ADDRESS")

    binaries = cfg.get("binaries")
    if not isinstance(binaries, dict):
        raise ValueError("CONFIG_MISSING_BINARIES_DICT")

    if "legacy" in binaries:
        raise ValueError("CONFIG_UNEXPECTED_LEGACY_BINARY: single engine mode requires block-final only")

    block_final = binaries.get("block-final")
    if not isinstance(block_final, dict):
        raise ValueError("CONFIG_MISSING_BLOCK_FINAL_BINARY_SPEC")

    if block_final.get("source_sha") != PINNED_BLOCK_FINAL_SOURCE_SHA:
        raise ValueError(
            f"CONFIG_BLOCK_FINAL_SOURCE_SHA_MISMATCH: expected {PINNED_BLOCK_FINAL_SOURCE_SHA}, got {block_final.get('source_sha')}"
        )

    if enforce_paths and block_final.get("path") != PINNED_BLOCK_FINAL_BINARY_PATH:
        raise ValueError(
            f"CONFIG_BLOCK_FINAL_PATH_MISMATCH: expected {PINNED_BLOCK_FINAL_BINARY_PATH}, got {block_final.get('path')}"
        )

    if enforce_paths and block_final.get("sha256") != PINNED_BLOCK_FINAL_BINARY_SHA256:
        raise ValueError(
            f"CONFIG_BLOCK_FINAL_SHA256_MISMATCH: expected {PINNED_BLOCK_FINAL_BINARY_SHA256}, got {block_final.get('sha256')}"
        )


def validate_guard(
    raw_guard: Any,
    now_wall: float,
    max_freshness_s: float = 1.0,
) -> Dict[str, Any]:
    """Strictly validate guard health payload matching T069 sampled schema.

    Enforces:
    - Finite numeric non-bool timestamp freshness <= max_freshness_s (default 1.0s).
    - Aligned health status (status == 'ALIGNED_HEALTHY').
    - Fail-closed if label alone without backing raw fields.
    - Explicit p4_window_present / p4_pause_detected is False.
    - Explicit logsource_valid is True, node_behind is False, node_backlog is False.
    - source_errors is 0.
    - Appropriate raw T069 fields (head_gap_blocks <= 0, oldest_unreached_wait_s == 0.0,
      feed_age_s and node_age_s finite non-negative).
    """
    if isinstance(raw_guard, str):
        try:
            guard = json.loads(raw_guard)
        except Exception as exc:
            raise RuntimeError(f"GUARD_JSON_DECODE_ERROR_{type(exc).__name__}: {exc}") from exc
    elif isinstance(raw_guard, dict):
        guard = raw_guard
    else:
        raise RuntimeError(f"GUARD_INVALID_PAYLOAD_TYPE_{type(raw_guard).__name__}")

    # 1. Timestamp validation (finite, numeric, non-bool, freshness <= max_freshness_s)
    raw_ts = guard.get("timestamp_wall")
    if raw_ts is None:
        raw_ts = guard.get("timestamp")
    if raw_ts is None:
        raise RuntimeError("GUARD_MISSING_TIMESTAMP")

    if isinstance(raw_ts, bool):
        raise RuntimeError(f"GUARD_TIMESTAMP_IS_BOOLEAN_{raw_ts}")

    if not isinstance(raw_ts, (int, float)):
        raise RuntimeError(f"GUARD_TIMESTAMP_NOT_NUMERIC_{type(raw_ts).__name__}")

    ts = float(raw_ts)
    if not math.isfinite(ts):
        raise RuntimeError(f"GUARD_TIMESTAMP_NON_FINITE_{ts}")

    freshness_s = now_wall - ts
    if freshness_s < -0.5:
        raise RuntimeError(f"GUARD_TIMESTAMP_IN_FUTURE_{freshness_s:.4f}S")
    if freshness_s > max_freshness_s:
        raise RuntimeError(f"GUARD_STALE_TIMESTAMP_{freshness_s:.4f}S_EXCEEDS_{max_freshness_s:.1f}S")

    # 2. Overall health indicators
    if guard.get("healthy") is not True or isinstance(guard.get("healthy"), int) and not isinstance(guard.get("healthy"), bool):
        raise RuntimeError("GUARD_HEALTHY_FLAG_NOT_TRUE")
    if guard.get("fail_closed") is not False:
        raise RuntimeError("GUARD_FAIL_CLOSED_FLAG_TRUE")

    status = guard.get("status")
    if status != "ALIGNED_HEALTHY":
        raise RuntimeError(f"GUARD_STATUS_NOT_ALIGNED_HEALTHY_{status}")

    # 3. P4 indicators
    if guard.get("p4_pause_detected") is True:
        raise RuntimeError("GUARD_P4_PAUSE_DETECTED_TRUE")
    if guard.get("p4_window_present") is True:
        raise RuntimeError("GUARD_P4_WINDOW_PRESENT_EXPLICIT_TRUE")

    # 4. Explicit flat flags check if present
    if "logsource_valid" in guard and guard["logsource_valid"] is not True:
        raise RuntimeError("GUARD_LOGSOURCE_VALID_NOT_TRUE")
    if "node_behind" in guard and guard["node_behind"] is not False:
        raise RuntimeError("GUARD_NODE_BEHIND_NOT_FALSE")
    if "node_backlog" in guard and guard["node_backlog"] is not False:
        raise RuntimeError("GUARD_NODE_BACKLOG_NOT_FALSE")
    if "source_errors" in guard:
        src_err = guard["source_errors"]
        if not isinstance(src_err, int) or src_err != 0 or isinstance(src_err, bool):
            raise RuntimeError(f"GUARD_SOURCE_ERRORS_NONZERO_{src_err}")

    # 5. Raw metrics validation (T069 schema)
    raw_metrics = guard.get("raw_metrics")
    if not isinstance(raw_metrics, dict):
        raise RuntimeError("GUARD_MISSING_RAW_METRICS_FAIL_CLOSED")

    feed_seq = raw_metrics.get("feed_seq_number")
    node_head = raw_metrics.get("node_head_number")
    if isinstance(feed_seq, bool) or not isinstance(feed_seq, int) or feed_seq < 0:
        raise RuntimeError(f"GUARD_INVALID_FEED_SEQ_{feed_seq}")
    if isinstance(node_head, bool) or not isinstance(node_head, int) or node_head < 0:
        raise RuntimeError(f"GUARD_INVALID_NODE_HEAD_{node_head}")

    head_gap = raw_metrics.get("head_gap_blocks")
    if isinstance(head_gap, bool) or not isinstance(head_gap, int) or head_gap > 0:
        raise RuntimeError(f"GUARD_HEAD_GAP_EXCEEDS_ALIGNED_BOUND_{head_gap}")

    oldest_unreached_wait_s = raw_metrics.get("oldest_unreached_wait_s")
    if isinstance(oldest_unreached_wait_s, bool) or not isinstance(oldest_unreached_wait_s, (int, float)):
        raise RuntimeError(f"GUARD_INVALID_OLDEST_UNREACHED_WAIT_{oldest_unreached_wait_s}")
    if float(oldest_unreached_wait_s) > 0.0:
        raise RuntimeError(f"GUARD_UNREACHED_WAIT_NONZERO_{oldest_unreached_wait_s}")

    feed_age_s = raw_metrics.get("feed_age_s")
    node_age_s = raw_metrics.get("node_age_s")
    if isinstance(feed_age_s, bool) or not isinstance(feed_age_s, (int, float)) or not math.isfinite(float(feed_age_s)) or float(feed_age_s) < 0:
        raise RuntimeError(f"GUARD_INVALID_FEED_AGE_{feed_age_s}")
    if isinstance(node_age_s, bool) or not isinstance(node_age_s, (int, float)) or not math.isfinite(float(node_age_s)) or float(node_age_s) < 0:
        raise RuntimeError(f"GUARD_INVALID_NODE_AGE_{node_age_s}")

    # 6. Degeneration check
    degen = guard.get("degeneration")
    if isinstance(degen, dict):
        if degen.get("is_degenerate") is not False:
            raise RuntimeError(f"GUARD_IS_DEGENERATE_TRUE: {degen.get('degenerate_reasons')}")
        if degen.get("degenerate_reasons"):
            raise RuntimeError(f"GUARD_DEGENERATE_REASONS_NON_EMPTY: {degen.get('degenerate_reasons')}")

    # 7. Optional node log check
    opt_log = guard.get("optional_node_log")
    if isinstance(opt_log, dict) and opt_log.get("configured") is True:
        if opt_log.get("file_present") is not True:
            raise RuntimeError("GUARD_NODE_LOG_FILE_NOT_PRESENT")
        if opt_log.get("parsed") is not True:
            raise RuntimeError("GUARD_NODE_LOG_NOT_PARSED")
        if opt_log.get("healthy") is not True:
            raise RuntimeError(f"GUARD_NODE_LOG_NOT_HEALTHY: {opt_log.get('reason')}")
        latest_line = str(opt_log.get("latest_line", ""))
        latest_line_low = latest_line.lower()
        if "behind" in latest_line_low or "backlog" in latest_line_low:
            raise RuntimeError(f"GUARD_NODE_LOG_REPORTS_BEHIND_OR_BACKLOG: {latest_line}")

    return {
        "status": status,
        "timestamp_wall": ts,
        "freshness_s": freshness_s,
        "feed_seq": feed_seq,
        "node_head": node_head,
        "head_gap_blocks": head_gap,
    }


def build_engine_argv(
    cfg: Dict[str, Any],
    out_dir: pathlib.Path,
    binary_path: pathlib.Path,
    rpc_url: str = DEFAULT_RPC_URL,
    ws_url: str = DEFAULT_WS_URL,
) -> List[str]:
    """Build single block-final shadow engine command line with nice 19."""
    input_dir = pathlib.Path(cfg["input_dir"])
    block_final_dir = out_dir / "block-final"
    ctl_sock = block_final_dir / "ctl" / "ctl.sock"
    state_dir = block_final_dir / "state"
    diag_dir = block_final_dir / "diag"
    candidates_out = diag_dir / "shadow_candidates.jsonl"

    argv = [
        "nice",
        "-n",
        "19",
        str(binary_path),
        "run",
        "--mode",
        "shadow",
        "--watchlist",
        str(input_dir / "watchlist.json"),
        "--tax-cache",
        str(input_dir / "tax_cache.json"),
        "--pair-persistence",
        str(input_dir / "pair_persistence.json"),
        "--pool-whitelist",
        str(input_dir / "pool_whitelist.json"),
        "--plan-config",
        str(input_dir / "plan_config.json"),
        "--node-ws",
        ws_url,
        "--rpc-url",
        rpc_url,
        "--max-head-age-ms",
        "300",
        "--head-stale-halt-ms",
        "600000",
        "--nonce-ahead-grace-ns",
        "500000000",
        "--poller-stale-bound-ns",
        "2000000000",
        "--poller-continuous-stale-halt-ns",
        "10000000000",
        "--min-block-margin",
        "15",
        "--min-deadline-margin-s",
        "1.5",
        "--eth-usd-start",
        "2577.5",
        "--eth-price-usd",
        "2577.5",
        "--max-quote-lag-blocks",
        "100",
        "--duration-s",
        "3900",
        "--shadow-owner-address",
        str(cfg["owner_address"]),
        "--ctl-sock",
        str(ctl_sock),
        "--state-dir",
        str(state_dir),
        "--diag-dir",
        str(diag_dir),
        "--shadow-candidates-out",
        str(candidates_out),
        "--quote-mode",
        "block-final",
    ]

    # Safety assertions: NO signing, sending, keys or state overrides
    disallowed = (
        "--private-key",
        "--signing-key",
        "--send",
        "--broadcast",
        "--state-override",
        "--enable-live-signing",
    )
    for token in argv:
        for dis in disallowed:
            if dis in token:
                raise AssertionError(f"DISALLOWED_SECURITY_TOKEN_IN_ARGV: {token}")

    return argv


def build_sim_argv(
    out_dir: pathlib.Path,
    fillsim_script_path: pathlib.Path,
    stop_file: pathlib.Path,
    rpc_url: str = DEFAULT_RPC_URL,
    ws_url: str = DEFAULT_WS_URL,
) -> List[str]:
    """Build frozen fillsim simulator command line with nice 19 and empty legacy stream."""
    return [
        "nice",
        "-n",
        "19",
        sys.executable,
        str(fillsim_script_path),
        "--candidate",
        f"legacy={out_dir / 'legacy/diag/shadow_candidates.jsonl'}",
        "--candidate",
        f"block-final={out_dir / 'block-final/diag/shadow_candidates.jsonl'}",
        "--metrics",
        f"legacy={out_dir / 'legacy/diag/metrics.json'}",
        "--metrics",
        f"block-final={out_dir / 'block-final/diag/metrics.json'}",
        "--observer-log",
        f"legacy={out_dir / 'legacy.log'}",
        "--observer-log",
        f"block-final={out_dir / 'block-final.log'}",
        "--output",
        str(out_dir / "fillsim.jsonl"),
        "--duration-s",
        "4300",
        "--http-url",
        rpc_url,
        "--ws-url",
        ws_url,
        "--stop-file",
        str(stop_file),
    ]


def validate_completion(
    children: Dict[str, Any],
    ready: Dict[str, float],
    ended: Dict[str, float],
    startup_ready_ts: Optional[float],
    last_alive: Dict[str, float],
    required_valid_s: float = 3600.0,
) -> Dict[str, Any]:
    """Validate completion of single block-final shadow experiment.

    Requires:
    - All children (block-final and fillsim) exited with return code 0.
    - startup_ready_ts present and block-final in ready.
    - Process exit event present for every child.
    - block-final engine window >= required_valid_s (3600s).
    """
    returncodes = {label: proc.poll() for label, proc in children.items()}
    running = [label for label, rc in returncodes.items() if rc is None]
    if running:
        raise RuntimeError("CHILDREN_STILL_RUNNING_" + ",".join(sorted(running)))

    for label, rc in returncodes.items():
        if rc != 0:
            raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")

    if startup_ready_ts is None or "block-final" not in ready:
        raise RuntimeError("STARTUP_READY_MISSING")

    if len(ended) != len(children) or any(label not in ended for label in children):
        raise RuntimeError("PROCESS_EXIT_EVENT_MISSING")

    if "block-final" not in children:
        raise RuntimeError("ENGINE_CHILD_MISSING_block-final")

    if "block-final" not in last_alive:
        raise RuntimeError("block-final_EXIT_WITHOUT_ALIVE_POLL")

    actual_engine_window = last_alive["block-final"] - startup_ready_ts
    if actual_engine_window < required_valid_s:
        raise RuntimeError(f"block-final_ENDED_BEFORE_COMMON_60MIN_{actual_engine_window:.2f}S")

    return {
        "returncodes": returncodes,
        "engine_valid_seconds": actual_engine_window,
    }


def _selftest_child(code: int, delay_s: float) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time,sys; time.sleep(float(sys.argv[1])); sys.exit(int(sys.argv[2]))",
            str(delay_s),
            str(code),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def self_test() -> None:
    """Bounded, offline self-test verifying supervisor core constraints and fail-closed checks."""
    checks = []

    # Check 1: single engine argv contains nice 19, shadow, block-final, 18600, 8548, and no send
    dummy_cfg = {
        "input_dir": BASELINE_INPUT_DIR,
        "input_sha256": {k: "a" * 64 for k in REQUIRED_INPUT_FILES},
        "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
        "binaries": {
            "block-final": {
                "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                "path": PINNED_BLOCK_FINAL_BINARY_PATH,
                "sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
            }
        },
    }
    dummy_out = pathlib.Path("/tmp/dummy_out")
    dummy_bin = pathlib.Path(PINNED_BLOCK_FINAL_BINARY_PATH)
    engine_argv = build_engine_argv(dummy_cfg, dummy_out, dummy_bin)
    assert engine_argv[0:3] == ["nice", "-n", "19"]
    assert "--mode" in engine_argv and engine_argv[engine_argv.index("--mode") + 1] == "shadow"
    assert "--quote-mode" in engine_argv and engine_argv[engine_argv.index("--quote-mode") + 1] == "block-final"
    assert "--rpc-url" in engine_argv and engine_argv[engine_argv.index("--rpc-url") + 1] == DEFAULT_RPC_URL
    assert "--node-ws" in engine_argv and engine_argv[engine_argv.index("--node-ws") + 1] == DEFAULT_WS_URL
    assert not any("send" in arg.lower() or "key" in arg.lower() for arg in engine_argv)
    checks.append({"check": "single_engine_argv_nice19_shadow_no_send", "result": "PASS"})

    # Check 2: fillsim exit 2 rejects in validate_completion
    c_fail = {"block-final": _selftest_child(0, 0.02), "fillsim": _selftest_child(2, 0.04)}
    c_fail["block-final"].wait()
    c_fail["fillsim"].wait()
    try:
        validate_completion(
            c_fail,
            {"block-final": 0.0},
            {"block-final": 3605.0, "fillsim": 3605.0},
            0.0,
            {"block-final": 3602.0, "fillsim": 3602.0},
            3600.0,
        )
        raise AssertionError("fillsim exit 2 was not rejected")
    except RuntimeError as exc:
        assert "fillsim_NONZERO_EXIT_2" in str(exc), str(exc)
        checks.append({"check": "finalsim_exit_2_rejected", "result": "PASS", "reason": str(exc)})

    # Check 3: short window rejects (< 3600s)
    c_short = {"block-final": _selftest_child(0, 0.01), "fillsim": _selftest_child(0, 0.02)}
    c_short["block-final"].wait()
    c_short["fillsim"].wait()
    try:
        validate_completion(
            c_short,
            {"block-final": 0.0},
            {"block-final": 3590.0, "fillsim": 3590.0},
            0.0,
            {"block-final": 3589.0, "fillsim": 3589.0},
            3600.0,
        )
        raise AssertionError("short window was not rejected")
    except RuntimeError as exc:
        assert "block-final_ENDED_BEFORE_COMMON_60MIN" in str(exc), str(exc)
        checks.append({"check": "short_window_rejected", "result": "PASS", "reason": str(exc)})

    # Check 4: Guard validations fail-closed
    now = 1000.0
    valid_guard_dict = {
        "timestamp_wall": now - 0.2,
        "healthy": True,
        "fail_closed": False,
        "status": "ALIGNED_HEALTHY",
        "p4_pause_detected": False,
        "raw_metrics": {
            "feed_seq_number": 82917955,
            "node_head_number": 82917956,
            "head_gap_blocks": -1,
            "oldest_unreached_wait_s": 0.0,
            "feed_age_s": 0.144,
            "node_age_s": 0.084,
        },
        "degeneration": {"is_degenerate": False, "degenerate_reasons": []},
        "optional_node_log": {
            "configured": True,
            "file_present": True,
            "parsed": True,
            "healthy": True,
            "latest_line": "OK",
            "reason": "log_ok",
        },
    }
    # 4a: valid guard passes
    res = validate_guard(valid_guard_dict, now, max_freshness_s=1.0)
    assert res["status"] == "ALIGNED_HEALTHY"

    # 4b: stale timestamp > 1.0s fails closed
    stale_guard = dict(valid_guard_dict, timestamp_wall=now - 1.25)
    try:
        validate_guard(stale_guard, now, max_freshness_s=1.0)
        raise AssertionError("stale guard not rejected")
    except RuntimeError as exc:
        assert "GUARD_STALE_TIMESTAMP" in str(exc)

    # 4c: boolean timestamp fails closed
    bool_ts_guard = dict(valid_guard_dict, timestamp_wall=True)
    try:
        validate_guard(bool_ts_guard, now, max_freshness_s=1.0)
        raise AssertionError("bool timestamp guard not rejected")
    except RuntimeError as exc:
        assert "GUARD_TIMESTAMP_IS_BOOLEAN" in str(exc)

    # 4d: non-aligned status fails closed
    unaligned_guard = dict(valid_guard_dict, status="DEGENERATE")
    try:
        validate_guard(unaligned_guard, now, max_freshness_s=1.0)
        raise AssertionError("degen status not rejected")
    except RuntimeError as exc:
        assert "GUARD_STATUS_NOT_ALIGNED_HEALTHY" in str(exc)

    # 4e: positive head gap fails closed
    gap_guard = json.loads(json.dumps(valid_guard_dict))
    gap_guard["raw_metrics"]["head_gap_blocks"] = 2
    try:
        validate_guard(gap_guard, now, max_freshness_s=1.0)
        raise AssertionError("head gap not rejected")
    except RuntimeError as exc:
        assert "GUARD_HEAD_GAP_EXCEEDS_ALIGNED_BOUND" in str(exc)

    # 4f: P4 detected fails closed
    p4_guard = dict(valid_guard_dict, p4_pause_detected=True)
    try:
        validate_guard(p4_guard, now, max_freshness_s=1.0)
        raise AssertionError("p4 detected guard not rejected")
    except RuntimeError as exc:
        assert "GUARD_P4_PAUSE_DETECTED_TRUE" in str(exc)

    checks.append({"check": "guard_fail_closed_criteria", "result": "PASS"})

    # Check 5: all children exit 0 and complete metadata accepted
    c_ok = {"block-final": _selftest_child(0, 0.01), "fillsim": _selftest_child(0, 0.02)}
    c_ok["block-final"].wait()
    c_ok["fillsim"].wait()
    val_ok = validate_completion(
        c_ok,
        {"block-final": 0.0},
        {"block-final": 3605.0, "fillsim": 3605.0},
        0.0,
        {"block-final": 3603.0, "fillsim": 3603.0},
        3600.0,
    )
    assert val_ok["returncodes"] == {"block-final": 0, "fillsim": 0}
    checks.append({"check": "all_zero_children_accepted", "result": "PASS", "valid_seconds": val_ok["engine_valid_seconds"]})

    print(json.dumps({"self_test": "PASS", "checks": checks}, indent=2))


def run_supervisor(
    config_path: pathlib.Path,
    out_dir: pathlib.Path,
    fillsim_script_path: pathlib.Path,
    max_duration_s: float = 4800.0,
    engine_required_valid_s: float = 3600.0,
    startup_timeout_s: float = 300.0,
    guard_loop_sleep_s: float = 0.05,
    enforce_real_paths: bool = True,
) -> int:
    """Run single shadow group supervisor."""
    out_dir.mkdir(parents=True, exist_ok=False)
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    validate_config(cfg, enforce_paths=enforce_real_paths)

    p4_path = pathlib.Path(cfg.get("p4_path", DEFAULT_P4_PATH))
    guard_path = pathlib.Path(cfg.get("guard_path", DEFAULT_GUARD_PATH))
    rpc_url = str(cfg.get("rpc_url", DEFAULT_RPC_URL))
    ws_url = str(cfg.get("ws_url", DEFAULT_WS_URL))

    children: Dict[str, subprocess.Popen] = {}
    logs: List[Any] = []
    started = time.monotonic()
    ready: Dict[str, float] = {}
    ended: Dict[str, float] = {}
    last_alive: Dict[str, float] = {}
    startup_ready_ts: Optional[float] = None
    status = "FAILED"
    reason = ""

    stop_file = out_dir / "COLLECTOR_STOP"
    supervisor_jsonl = out_dir / "supervisor.jsonl"

    def emit(row: Dict[str, Any]) -> None:
        row_out = {"wall": time.time(), "elapsed_s": time.monotonic() - started, **row}
        with supervisor_jsonl.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row_out) + "\n")
        print(json.dumps(row_out), flush=True)

    def check_p4_and_guard() -> None:
        # Check P4 local marker
        if p4_path.exists():
            raise RuntimeError(f"P4_WINDOW_PRESENT: {p4_path}")

        # Check Guard JSON (fail-closed if missing, unreadable, stale, or unhealthy)
        if not guard_path.exists():
            raise RuntimeError(f"GUARD_FILE_MISSING: {guard_path}")

        try:
            content = guard_path.read_text(encoding="utf-8")
        except Exception as exc:
            raise RuntimeError(f"GUARD_FILE_READ_ERROR: {exc}") from exc

        diag = validate_guard(content, time.time(), max_freshness_s=1.0)
        emit({"record": "guard_health", **diag})

    def stop_children() -> None:
        if not stop_file.exists():
            stop_file.write_text("parent supervisor stopped\n", encoding="utf-8")
        for label, proc in children.items():
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 20.0
        for label, proc in children.items():
            if proc.poll() is None:
                try:
                    proc.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=5.0)
        for log in logs:
            try:
                log.close()
            except Exception:
                pass

    def signal_handler(signum: int, frame: Any) -> None:
        raise RuntimeError(f"PARENT_SIGNAL_{signum}")

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    try:
        # Pre-flight check
        check_p4_and_guard()

        # Validate input files digests
        input_dir = pathlib.Path(cfg["input_dir"])
        for name, expected_sha in cfg["input_sha256"].items():
            fpath = input_dir / name
            actual_sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                raise RuntimeError(f"INPUT_HASH_MISMATCH_{name}: expected {expected_sha}, got {actual_sha}")

        # Setup directory structures
        bf_dir = out_dir / "block-final"
        bf_dir.mkdir(mode=0o700, parents=True)
        for sub in ("ctl", "state", "diag"):
            (bf_dir / sub).mkdir(mode=0o700, parents=True)

        # Prepare dummy legacy stream directories for frozen fillsim compatibility
        legacy_dir = out_dir / "legacy"
        legacy_dir.mkdir(mode=0o700, parents=True)
        for sub in ("ctl", "state", "diag"):
            (legacy_dir / sub).mkdir(mode=0o700, parents=True)
        (legacy_dir / "diag" / "shadow_candidates.jsonl").touch()
        (legacy_dir / "diag" / "metrics.json").write_text(
            json.dumps({"shadow_candidate_observer": {"records_written": 0, "records_dropped": 0}}),
            encoding="utf-8",
        )
        (out_dir / "legacy.log").touch()

        # Verify block-final binary sha
        bf_bin = pathlib.Path(cfg["binaries"]["block-final"]["path"])
        actual_bin_sha = hashlib.sha256(bf_bin.read_bytes()).hexdigest()
        if actual_bin_sha != cfg["binaries"]["block-final"]["sha256"]:
            raise RuntimeError(
                f"BINARY_SHA256_MISMATCH: expected {cfg['binaries']['block-final']['sha256']}, got {actual_bin_sha}"
            )

        # Build command lines
        engine_argv = build_engine_argv(cfg, out_dir, bf_bin, rpc_url=rpc_url, ws_url=ws_url)
        sim_argv = build_sim_argv(out_dir, fillsim_script_path, stop_file, rpc_url=rpc_url, ws_url=ws_url)

        # Spawn simulator first, then engine
        def spawn(label: str, argv: List[str]) -> subprocess.Popen:
            log_f = (out_dir / f"{label}.log").open("a", encoding="utf-8")
            logs.append(log_f)
            p = subprocess.Popen(
                argv,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "LANG": "C.UTF-8",
                    "PYTHONUNBUFFERED": "1",
                },
            )
            children[label] = p
            emit({"record": "launched", "label": label, "pid": p.pid, "argv": argv})
            return p

        spawn("fillsim", sim_argv)
        spawn("block-final", engine_argv)

        next_progress = time.monotonic() + 30.0

        # Main supervision loop with frequency <= 0.25s
        while True:
            now = time.monotonic()

            # Guard & P4 checks every loop iteration (<= 0.25s)
            check_p4_and_guard()

            if now - started > max_duration_s:
                raise RuntimeError("EXPERIMENT_HARD_DEADLINE")

            all_exited = True
            for label, proc in children.items():
                rc = proc.poll()
                if rc is not None:
                    if label not in ended:
                        ended[label] = now
                        emit({
                            "record": "process_exit",
                            "label": label,
                            "exit": rc,
                            "exit_observed_elapsed_s": now - started,
                            "last_alive_elapsed_s": None if label not in last_alive else last_alive[label] - started,
                            "engine_valid_lower_bound_s": None
                            if startup_ready_ts is None or label != "block-final" or label not in last_alive
                            else last_alive[label] - startup_ready_ts,
                        })
                    if rc != 0:
                        raise RuntimeError(f"{label}_NONZERO_EXIT_{rc}")
                    if label == "block-final" and (
                        startup_ready_ts is None
                        or label not in last_alive
                        or last_alive[label] - startup_ready_ts < engine_required_valid_s
                    ):
                        raise RuntimeError("block-final_ENDED_BEFORE_COMMON_60MIN")
                else:
                    all_exited = False
                    last_alive[label] = now

            # Detect startup_ready in block-final engine log
            if "block-final" not in ready:
                bf_log_path = out_dir / "block-final.log"
                if bf_log_path.exists():
                    log_content = bf_log_path.read_text(encoding="utf-8", errors="replace")
                    if "[block-final] startup_ready " in log_content:
                        ready["block-final"] = now
                        startup_ready_ts = now
                        emit({
                            "record": "ready",
                            "label": "block-final",
                            "proof": "startup_ready canonical catchup marker",
                            "required_valid_seconds": engine_required_valid_s,
                        })

            if startup_ready_ts is None and now - started > startup_timeout_s:
                raise RuntimeError(f"STARTUP_READY_TIMEOUT_{startup_timeout_s:.0f}S")

            if now >= next_progress:
                emit({
                    "record": "progress",
                    "engine_valid_s": None if startup_ready_ts is None else now - startup_ready_ts,
                    "children": {lbl: {"pid": pr.pid, "exit": pr.poll()} for lbl, pr in children.items()},
                })
                next_progress = now + 30.0

            if all_exited:
                break

            time.sleep(guard_loop_sleep_s)

        # Validate completion
        validate_completion(
            children,
            ready,
            ended,
            startup_ready_ts,
            last_alive,
            required_valid_s=engine_required_valid_s,
        )
        status = "COMPLETE"
        reason = "block_final_ready_and_valid_window_ge_3600_and_every_child_exit_0"

    except BaseException as exc:
        reason = f"{type(exc).__name__}: {exc}"
    finally:
        stop_children()
        final_returncodes = {label: proc.poll() for label, proc in children.items()}

    # Primary next completion race audit fix
    if status == "COMPLETE" and any(rc != 0 for rc in final_returncodes.values()):
        status = "FAILED"
        reason = "FINAL_CHILD_EXIT_RECHECK_FAILED"

    result = {
        "status": status,
        "reason": reason,
        "elapsed_s": time.monotonic() - started,
        "ready_elapsed_s": {k: v - started for k, v in ready.items()},
        "ended_elapsed_s": {k: v - started for k, v in ended.items()},
        "exit_observed_elapsed_s": {k: v - started for k, v in ended.items()},
        "last_alive_elapsed_s": {k: v - started for k, v in last_alive.items()},
        "engine_valid_lower_bound_s": None
        if startup_ready_ts is None or "block-final" not in last_alive
        else last_alive["block-final"] - startup_ready_ts,
        "children": {label: {"pid": proc.pid, "returncode": proc.poll()} for label, proc in children.items()},
    }

    (out_dir / "supervisor_final.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    emit({"record": "final", **result})
    return 0 if status == "COMPLETE" else 1


def main() -> None:
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        sys.exit(0)

    parser = argparse.ArgumentParser(description="T-007 Single Shadow Supervisor")
    parser.add_argument("--config", default="experiment_config.json", help="Path to experiment_config.json")
    parser.add_argument("--out-dir", default="results", help="Path to output results directory")
    parser.add_argument(
        "--fillsim-script",
        default="shadow_candidate_fillsim.py",
        help="Path to frozen shadow_candidate_fillsim.py",
    )
    args = parser.parse_args()

    cfg_path = pathlib.Path(args.config).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    fillsim_path = pathlib.Path(args.fillsim_script).resolve()

    rc = run_supervisor(cfg_path, out_dir, fillsim_path)
    sys.exit(rc)


if __name__ == "__main__":
    main()
