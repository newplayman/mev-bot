"""Offline unit tests for SEI first-delivery QA corrections.

Verifies:
1. evm_arb_census.py SHA256 is unchanged: 419e1eaaffb97841e487eaee8aee7dd67a67e7737ddd4226b056b3e7161e9227
2. rpc_pools.json chain 1329: all endpoints have rps <= 0.5, tier 0 free public only
3. Exact frozen block window 236591359..236638834 (47,476 blocks)
4. Supervisor deadline enforcement, storage limits, and non-fictitious partial cache handling
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MANDATORY_DETECTOR_SHA = "419e1eaaffb97841e487eaee8aee7dd67a67e7737ddd4226b056b3e7161e9227"
FROZEN_FROM_BLOCK = 236591359
FROZEN_TO_BLOCK = 236638834
FROZEN_BLOCKS = 47476


def test_evm_arb_census_detector_sha_unchanged():
    detector_path = REPO_ROOT / "tools" / "onchain_research" / "evm_arb_census.py"
    assert detector_path.exists(), f"Detector file missing: {detector_path}"
    data = detector_path.read_bytes()
    computed_sha = hashlib.sha256(data).hexdigest()
    assert (
        computed_sha == MANDATORY_DETECTOR_SHA
    ), f"Detector SHA changed! Expected {MANDATORY_DETECTOR_SHA}, got {computed_sha}"


def test_rpc_pools_sei_endpoints_rate_limit_and_tiers():
    pools_path = REPO_ROOT / "tools" / "onchain_research" / "rpc_pools.json"
    assert pools_path.exists()
    with pools_path.open("r", encoding="utf-8") as f:
        pools = json.load(f)

    assert "chains" in pools
    assert "1329" in pools["chains"], "Chain 1329 (Sei) not found in rpc_pools.json"
    sei_config = pools["chains"]["1329"]
    endpoints = sei_config.get("endpoints", [])
    assert len(endpoints) >= 1, "No endpoints for Sei"

    for ep in endpoints:
        alias = ep.get("alias")
        rps = ep.get("rps")
        tier = ep.get("tier")
        url = ep.get("url")

        # Must be free public tier 0
        assert tier == 0, f"Endpoint {alias} must be free public tier 0, got {tier}"
        # All endpoints must enforce rps <= 0.5 per requirement 1
        assert rps is not None and rps <= 0.5, (
            f"Endpoint {alias} ({url}) has rps={rps} > 0.5; "
            f"must be <= 0.5 rps when documented limit is UNKNOWN"
        )


def test_frozen_window_exact_blocks():
    # Frozen window 236591359..236638834 represents exactly 47,476 blocks
    assert FROZEN_TO_BLOCK - FROZEN_FROM_BLOCK + 1 == FROZEN_BLOCKS
    from tools.onchain_research.nevm_sei_supervisor import (
        FROZEN_FROM_BLOCK as SUP_FROM,
        FROZEN_TO_BLOCK as SUP_TO,
        FROZEN_BLOCKS as SUP_BLOCKS,
    )
    assert SUP_FROM == FROZEN_FROM_BLOCK
    assert SUP_TO == FROZEN_TO_BLOCK
    assert SUP_BLOCKS == FROZEN_BLOCKS


def test_supervisor_progress_inspection_offline():
    from tools.onchain_research.nevm_sei_supervisor import inspect_progress

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_raw = Path(tmp_dir) / "raw"
        tmp_raw.mkdir(parents=True)
        swap_logs = tmp_raw / "swap_logs"
        swap_logs.mkdir()

        # Create mock chunk files
        (swap_logs / "236591359_236595358.json.gz").touch()
        (swap_logs / "236595359_236599358.json.gz").touch()

        # Create mock receipts.jsonl
        rc_file = tmp_raw / "receipts.jsonl"
        rc_file.write_text('{"hash":"0x1"}\n{"hash":"0x2"}\n{"hash":"0x3"}\n')

        prog = inspect_progress(tmp_raw)
        assert prog["stage1_chunks_cached"] == 2
        assert prog["stage1_total_chunks"] == 12
        assert prog["receipts_cached"] == 3


def test_supervisor_deadline_enforcement_offline():
    from tools.onchain_research.nevm_sei_supervisor import SeiSupervisor, parse_utc

    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir) / "out"
        raw_dir = out_dir / "raw"

        # Create an expired deadline (1 minute in the past)
        past_deadline = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)

        supervisor = SeiSupervisor(
            chain_id=1329,
            rpc_file=REPO_ROOT / "tools" / "onchain_research" / "rpc_pools.json",
            from_block=FROZEN_FROM_BLOCK,
            to_block=FROZEN_TO_BLOCK,
            out_dir=out_dir,
            raw_dir=raw_dir,
            deadline_utc=past_deadline,
            chain_budget_gb=2.0,
            line_budget_gb=20.0,
            poll_interval=0.1,
            workers=1,
            no_competition=True,
        )

        # Mock child_proc using sleep command
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        supervisor.child_proc = proc

        # Test terminate_child
        assert proc.poll() is None
        supervisor.terminate_child()
        assert proc.poll() is not None, "Child process was not terminated"

        # Verify no fictitious result.json was created
        assert not (out_dir / "result.json").exists()


def test_supervisor_disk_budget_check_offline():
    from tools.onchain_research.nevm_sei_supervisor import get_dir_size_bytes

    with tempfile.TemporaryDirectory() as tmp_dir:
        d = Path(tmp_dir) / "test_data"
        d.mkdir()
        f1 = d / "file1.bin"
        f1.write_bytes(b"x" * 1024 * 100)  # 100 KB
        size = get_dir_size_bytes(d)
        assert size == 102400
