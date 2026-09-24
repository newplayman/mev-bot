# TEST_FIXTURE_ONLY
"""
tools/test_block_time_anchor_refresh.py: Unit tests for R14-ANCHOR (hourly radar
block-time anchor index refresh).

Background: BlockTimeIndex.block_to_ts() never extrapolates -- once the newly
sealed segments' blocks pass the anchor index's last anchor, every new episode
in the hour resolves to market_session=UNKNOWN. R14-ANCHOR adds a per-run
refresh: after Phase 1, if the newly sealed segments' max block exceeds the
index's current max_block, fetch exactly one eth_getBlockByNumber anchor via
the shared AlchemyAuditClient (same CU budget as --cu-limit), rebuild the
index, and atomically persist the merged anchors back to disk.

Covered here (0 network, 0 RPC; all clients are hermetic mocks):
a) classify_anchor_out_of_range_reason() splits BEFORE_FIRST_ANCHOR /
   BEYOND_LAST_ANCHOR / INTERPOLATION_FAILED (no-index fallback) instead of
   collapsing them into one bucket.
b) refresh_block_time_anchors() is a no-op (status=NOT_NEEDED, zero client
   calls) when the new segments' max block is already covered.
c) On success, the previously out-of-range block becomes interpolable and the
   returned anchor_refresh dict carries the real block/ts/before/after counts.
d) RPC failure (exception, or a falsy/None response) does not raise; the
   caller's index is returned unchanged, status=RPC_FAILED, and the affected
   block still classifies as BEYOND_LAST_ANCHOR (never crashes the run).
e) The atomic write bootstraps a brand-new anchors file when none exists, and
   -- when one already exists -- preserves every pre-existing anchor on disk
   (no anchor is lost, no stray .tmp file survives).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from tools.block_time_index import (
    BlockTimeIndex,
    load_anchors_from_file,
    save_anchors_file,
)
from tools.stock_arb_hourly import (
    classify_anchor_out_of_range_reason,
    refresh_block_time_anchors,
    scan_sealed_segments,
)


class MockAnchorRpcClient:
    """
    Hermetic mock of AlchemyAuditClient's get_block_by_number surface.
    - mode="ok": returns {"timestamp": hex(ts)} for the requested block.
    - mode="raise": raises RuntimeError (simulates LANE_CU_HARD_CAP_EXCEEDED /
      network exception bubbling out of AlchemyAuditClient.call_raw()).
    - mode="none": returns None (simulates AlchemyAuditClient swallowing an
      HTTP/JSON-RPC error and returning None, as get_block_by_number() does
      when res["ok"] is False).
    - mode="no_timestamp": returns a block dict missing the "timestamp" key.
    """

    def __init__(self, mode: str = "ok", ts_by_block: Optional[Dict[int, int]] = None):
        self.mode = mode
        self.ts_by_block = ts_by_block or {}
        self.calls: List[int] = []
        self.lane_cu_consumed = 0

    def get_block_by_number(self, block_num: int) -> Optional[Dict[str, Any]]:
        self.calls.append(block_num)
        self.lane_cu_consumed += 20
        if self.mode == "raise":
            raise RuntimeError("simulated RPC/CU-cap failure")
        if self.mode == "none":
            return None
        if self.mode == "no_timestamp":
            return {"hash": "0x" + "ab" * 32}
        ts = self.ts_by_block.get(block_num, 1_700_000_000 + block_num)
        return {"hash": "0x" + "cd" * 32, "timestamp": hex(ts)}


# -------------------------------------------------------------------------
# a) classify_anchor_out_of_range_reason: BEFORE / BEYOND / no-index fallback
# -------------------------------------------------------------------------
def test_classify_anchor_out_of_range_reason_splits_before_and_beyond():
    idx = BlockTimeIndex([(1000, 100.0), (2000, 200.0), (3000, 300.0)])

    assert classify_anchor_out_of_range_reason(idx, 500) == "BEFORE_FIRST_ANCHOR"
    assert classify_anchor_out_of_range_reason(idx, 3500) == "BEYOND_LAST_ANCHOR"
    # A block inside [min_block, max_block] should never reach this classifier
    # in practice (block_to_ts would have interpolated it), but the fallback
    # must still resolve to a named, non-crashing reason.
    assert classify_anchor_out_of_range_reason(None, 1500) == "INTERPOLATION_FAILED"

    empty_idx = BlockTimeIndex([])
    assert classify_anchor_out_of_range_reason(empty_idx, 1500) == "INTERPOLATION_FAILED"


# -------------------------------------------------------------------------
# b) No refresh needed -> zero RPC calls, status=NOT_NEEDED
# -------------------------------------------------------------------------
def test_refresh_not_needed_when_new_block_within_existing_range(tmp_path: Path):
    idx = BlockTimeIndex([(1000, 1_700_000_000.0), (2000, 1_700_000_120.0)])
    client = MockAnchorRpcClient(mode="ok")
    anchors_path = tmp_path / "block_time_anchors.json"

    new_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=idx,
        new_segments_max_block=1500,  # already <= current max_block (2000)
        anchors_path=anchors_path,
    )

    assert client.calls == []  # 0 CU spent: no RPC call was needed
    assert anchor_refresh["status"] == "NOT_NEEDED"
    assert anchor_refresh["block"] is None
    assert anchor_refresh["ts"] is None
    assert anchor_refresh["anchors_before"] == 2
    assert anchor_refresh["anchors_after"] == 2
    assert new_idx is idx  # unchanged index object
    assert not anchors_path.exists()  # nothing was written


# -------------------------------------------------------------------------
# c) Successful refresh: previously out-of-range block becomes interpolable
# -------------------------------------------------------------------------
def test_refresh_extends_index_and_resolves_previously_beyond_range_block(tmp_path: Path):
    idx = BlockTimeIndex([(1000, 1_700_000_000.0), (2000, 1_700_000_120.0)])
    assert idx.block_to_ts(2500) is None  # beyond last anchor, pre-refresh

    new_block_ts = 1_700_000_180  # consistent with the ~12s/100-block slope above
    client = MockAnchorRpcClient(mode="ok", ts_by_block={3000: new_block_ts})
    anchors_path = tmp_path / "block_time_anchors.json"

    new_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=idx,
        new_segments_max_block=3000,
        anchors_path=anchors_path,
    )

    assert client.calls == [3000]  # exactly one RPC call, for the max block only
    assert anchor_refresh == {
        "status": "REFRESHED",
        "block": 3000,
        "ts": new_block_ts,
        "anchors_before": 2,
        "anchors_after": 3,
    }
    assert new_idx.max_block == 3000
    # The block that was previously beyond the last anchor now interpolates.
    resolved_ts = new_idx.block_to_ts(2500)
    assert resolved_ts is not None
    assert resolved_ts == pytest.approx(1_700_000_150.0)  # midpoint of 2000->3000

    # And it was actually persisted to disk (not just held in memory).
    assert anchors_path.exists()
    on_disk = load_anchors_from_file(anchors_path)
    assert on_disk == [(1000, 1_700_000_000), (2000, 1_700_000_120), (3000, new_block_ts)]


# -------------------------------------------------------------------------
# d) RPC failure paths never crash and leave the caller able to report
#    unknown_reason=BEYOND_LAST_ANCHOR for the affected block.
# -------------------------------------------------------------------------
@pytest.mark.parametrize("failure_mode", ["raise", "none", "no_timestamp"])
def test_refresh_rpc_failure_does_not_crash_and_stays_beyond_last_anchor(tmp_path: Path, failure_mode: str):
    idx = BlockTimeIndex([(1000, 1_700_000_000.0), (2000, 1_700_000_120.0)])
    client = MockAnchorRpcClient(mode=failure_mode)
    anchors_path = tmp_path / "block_time_anchors.json"

    # Must not raise.
    new_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=idx,
        new_segments_max_block=3000,
        anchors_path=anchors_path,
    )

    assert anchor_refresh["status"] == "RPC_FAILED"
    assert anchor_refresh["block"] == 3000
    assert anchor_refresh["ts"] is None
    assert anchor_refresh["anchors_before"] == 2
    assert anchor_refresh["anchors_after"] == 2
    assert new_idx is idx  # index left untouched on failure
    assert not anchors_path.exists()  # nothing was written on failure

    # The affected block still classifies to a concrete, non-crashing reason.
    assert classify_anchor_out_of_range_reason(new_idx, 3000) == "BEYOND_LAST_ANCHOR"


# -------------------------------------------------------------------------
# e) Atomic write: bootstraps from nothing, and preserves existing anchors
# -------------------------------------------------------------------------
def test_refresh_bootstraps_anchors_file_when_none_exists(tmp_path: Path):
    anchors_path = tmp_path / "does" / "not" / "exist" / "block_time_anchors.json"
    assert not anchors_path.exists()

    client = MockAnchorRpcClient(mode="ok", ts_by_block={5000: 1_800_000_000})
    new_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=None,  # no index at all yet
        new_segments_max_block=5000,
        anchors_path=anchors_path,
    )

    assert anchor_refresh["status"] == "REFRESHED"
    assert anchor_refresh["anchors_before"] == 0
    assert anchor_refresh["anchors_after"] == 1
    assert anchors_path.exists()
    assert load_anchors_from_file(anchors_path) == [(5000, 1_800_000_000)]


def test_refresh_atomic_write_preserves_existing_anchors_on_disk(tmp_path: Path):
    anchors_path = tmp_path / "block_time_anchors.json"
    pre_existing = [(1000, 1_700_000_000), (2000, 1_700_000_120), (2500, 1_700_000_180)]
    save_anchors_file(anchors_path, pre_existing)
    assert load_anchors_from_file(anchors_path) == pre_existing

    idx = BlockTimeIndex(pre_existing)
    client = MockAnchorRpcClient(mode="ok", ts_by_block={4000: 1_700_001_000})
    new_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=idx,
        new_segments_max_block=4000,
        anchors_path=anchors_path,
    )

    assert anchor_refresh["status"] == "REFRESHED"
    on_disk = load_anchors_from_file(anchors_path)
    # All 3 pre-existing anchors are still present, plus the new one; ascending, deduped.
    assert on_disk == pre_existing + [(4000, 1_700_001_000)]
    # No leftover temp file from the atomic write.
    assert not (anchors_path.parent / (anchors_path.stem + ".tmp")).exists()
    assert list(anchors_path.parent.glob("*.tmp")) == []


# -------------------------------------------------------------------------
# Phase-1 scan-level check: scan_sealed_segments also emits the split reasons
# -------------------------------------------------------------------------
def test_scan_sealed_segments_reports_no_anchors_index_and_beyond_last_anchor(tmp_path: Path):
    """
    R14-ANCHOR item 2: Phase 1's own inline interpolation attempt (scan_sealed_segments)
    must emit the same split unknown_reason vocabulary as the post-quote retry pass.
    """
    pool_a = "0x" + "11" * 20
    pool_b = "0x" + "22" * 20
    pair = ("token0", "token1")
    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    sqrt_p_a = hex(int(1.0 * (2**96)))[2:].zfill(64)
    data_a = "0x" + "0" * 128 + sqrt_p_a
    sqrt_p_b = hex(int(1.10 * (2**96)))[2:].zfill(64)
    data_b = "0x" + "0" * 128 + sqrt_p_b

    # No blockTimestamp on either log -> forces interpolation-path resolution.
    seg_file = tmp_path / "segment_000000.jsonl"
    line1 = json.dumps({
        "method": "eth_getLogs",
        "payload_json": {"result": [{
            "address": pool_a, "topics": [swap_topic], "data": data_a,
            "blockNumber": hex(90000000), "transactionHash": "0xabc1",
        }]},
    })
    line2 = json.dumps({
        "method": "eth_getLogs",
        "payload_json": {"result": [{
            "address": pool_b, "topics": [swap_topic], "data": data_b,
            "blockNumber": hex(90000001), "transactionHash": "0xabc2",
        }]},
    })
    seg_file.write_text(line1 + "\n" + line2 + "\n")

    sealed_segments = [(90000001, seg_file, "rel/segment_000000.jsonl", {"byte_size": seg_file.stat().st_size})]
    monitored = {pool_a, pool_b}
    pool_to_p = {pool_a: pair, pool_b: pair}
    pair_to_p = {pair: [pool_a, pool_b]}
    fees = {pool_a: 5.0, pool_b: 5.0}

    # Case 1: no index at all -> NO_ANCHORS_INDEX.
    _, candidates_no_index, _, _ = scan_sealed_segments(
        sealed_segments=sealed_segments, monitored_pools=monitored,
        pool_to_pair=pool_to_p, pair_to_pools=pair_to_p, pool_fees=fees,
        stock_tokens={}, resolved_pools={}, initial_max_block=0,
        block_hash_cache={}, block_time_index=None,
    )
    assert len(candidates_no_index) == 1
    assert candidates_no_index[0]["market_session"] == "UNKNOWN"
    assert candidates_no_index[0]["unknown_reason"] == "NO_ANCHORS_INDEX"

    # Case 2: index exists but block 90000001 is beyond its last anchor -> BEYOND_LAST_ANCHOR.
    idx = BlockTimeIndex([(80000000, 1_700_000_000.0), (85000000, 1_700_060_000.0)])
    _, candidates_beyond, _, _ = scan_sealed_segments(
        sealed_segments=sealed_segments, monitored_pools=monitored,
        pool_to_pair=pool_to_p, pair_to_pools=pair_to_p, pool_fees=fees,
        stock_tokens={}, resolved_pools={}, initial_max_block=0,
        block_hash_cache={}, block_time_index=idx,
    )
    assert len(candidates_beyond) == 1
    assert candidates_beyond[0]["market_session"] == "UNKNOWN"
    assert candidates_beyond[0]["unknown_reason"] == "BEYOND_LAST_ANCHOR"
