#!/usr/bin/env python3
"""
tools/test_shadow_order.py -- R16-SHADOW0 requirement 7: zero-network unit
tests for ShadowOrder + AtomicRotatingJsonlWriter (atomic append, size-based
rotation via os.replace, and round-trip read-back).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder, read_shadow_orders


def _order(i: int) -> ShadowOrder:
    return ShadowOrder(
        detected_at_utc=1000.0 + i, detected_at_block=100 + i, target_block=101 + i,
        pool_cheap=f"0xcheap{i}", pool_expensive=f"0xexp{i}", est_net_profit_usd=1.23 + i,
        exec_sim_arb_v4_calldata="0xdeadbeef", run_mode="replay", run_id="test",
    )


def test_write_and_read_round_trip(tmp_path: Path):
    out = tmp_path / "shadow_orders.jsonl"
    writer = AtomicRotatingJsonlWriter(out, max_bytes=10 * 1024 * 1024)
    for i in range(5):
        writer.write(_order(i))
    writer.close()

    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 5
    for line in lines:
        rec = json.loads(line)  # every line is valid, independently-parseable JSON (atomicity)
        assert rec["schema_version"] == "r16-shadow0/1.0"

    records = read_shadow_orders(out)
    assert len(records) == 5
    assert records[0]["pool_cheap"] == "0xcheap0"
    assert records[4]["est_net_profit_usd"] == 1.23 + 4


def test_rotation_moves_out_old_file_atomically(tmp_path: Path):
    out = tmp_path / "shadow_orders.jsonl"
    # Force rotation after every single write by using a tiny max_bytes.
    writer = AtomicRotatingJsonlWriter(out, max_bytes=1)
    writer.write(_order(0))
    assert writer.rotations == 0  # rotation check happens BEFORE the write, first write never rotates
    writer.write(_order(1))
    assert writer.rotations == 1
    writer.close()

    rotated = sorted(tmp_path.glob("shadow_orders.jsonl.*.jsonl"))
    assert len(rotated) == 1
    # The rotated-out file holds exactly the first write; the still-open base file holds the second.
    rotated_records = [json.loads(l) for l in rotated[0].read_text(encoding="utf-8").strip().splitlines()]
    assert len(rotated_records) == 1
    assert rotated_records[0]["pool_cheap"] == "0xcheap0"

    current_records = [json.loads(l) for l in out.read_text(encoding="utf-8").strip().splitlines()]
    assert len(current_records) == 1
    assert current_records[0]["pool_cheap"] == "0xcheap1"

    # read_shadow_orders() reassembles the full history across rotated siblings.
    all_records = read_shadow_orders(out)
    assert len(all_records) == 2


def test_writer_creates_parent_directories(tmp_path: Path):
    out = tmp_path / "nested" / "dir" / "shadow_orders.jsonl"
    writer = AtomicRotatingJsonlWriter(out)
    writer.write(_order(0))
    writer.close()
    assert out.exists()
