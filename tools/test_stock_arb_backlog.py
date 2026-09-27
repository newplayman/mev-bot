# TEST_FIXTURE_ONLY
"""
tools/test_stock_arb_backlog.py: Unit tests for R14-STOCKBL backlog quoting tool.

Strict conformance to CONSTRAINTS & COMMON_RULES_CN.md:
1. Backlog set = scanned candidates − already quoted set (verified_opportunities and hourly products).
2. CU budget truncation (tracks remaining unquoted count and max_peak_excess_bps; enforces 150,000 hard cap).
3. --merge writes .bak backup and never overwrites existing records; default leaves radar report untouched.
4. Field parity with hourly radar: model_family_a/b, market_session, open_date/et_trading_day, gas_cost_usdg/gas, net_profit_usdg/net_profit.
5. Coverage-aware trading day summary: DEGENERATE when trading days < 3, no daily scaling extrapolation.
6. 0 network, 0 RPC, isolated via tmp_path, never reads workspace reports/ live files.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from zoneinfo import ZoneInfo
import pytest

from tools.block_time_index import BlockTimeIndex
from tools.stock_arb_backlog import (
    DEFAULT_CU_LIMIT,
    HARD_CU_CAP,
    get_episode_dedup_key,
    load_already_quoted_keys,
    run_stock_arb_backlog,
)
from tools.stock_token_radar_engine import USDG_ADDR
from tools.conftest import requires_solc


class MockAlchemyClient:
    """Mock client returning controlled precision quote responses."""

    def __init__(self, cu_per_block: int = 15, cu_per_call: int = 25):
        self.lane_cu_consumed = 0
        self.cu_per_block = cu_per_block
        self.cu_per_call = cu_per_call
        self.default_block = {
            "hash": "0x111122223333444455556666777788889999aaaabbbbccccddddeeeeffff0000",
            "baseFeePerGas": "0x10",
            "timestamp": "0x68000000",
        }

    def get_block_by_number(self, b_num: int):
        self.lane_cu_consumed += self.cu_per_block
        blk = dict(self.default_block)
        blk["hash"] = f"0xblock_{b_num:016x}".ljust(66, "0")
        # Ensure timestamp is set deterministically
        blk["timestamp"] = hex(1790195400 + (b_num % 1000) * 12)
        return blk

    def call_raw(self, method: str, params: Any):
        self.lane_cu_consumed += self.cu_per_call
        call_obj = params[0] if params else {}
        calldata = call_obj.get("data", "")

        # Price check call (POOL_WETH_USDG slot0) - fail so default 2750.0 is used
        if calldata == "0x3850c7bd":
            return {"ok": False}

        # Standard V3_EXACT exact quote result
        amt_in = 100 * 10**6
        direction = 1
        leg1_out = 100 * 10**18
        leg2_out = 110 * 10**6
        gross_profit = 10 * 10**6
        model_a = 1  # V3_EXACT
        model_b = 1  # V3_EXACT
        raw_ret = (
            "0x"
            + hex(amt_in)[2:].zfill(64)
            + hex(direction)[2:].zfill(64)
            + hex(leg1_out)[2:].zfill(64)
            + hex(leg2_out)[2:].zfill(64)
            + hex(gross_profit)[2:].zfill(64)
            + hex(model_a)[2:].zfill(64)
            + hex(model_b)[2:].zfill(64)
        )
        return {"ok": True, "result": raw_ret}


def create_mock_environment(tmp_path: Path):
    """Creates isolated directories, registries, and segment files for testing."""
    raw_dir = tmp_path / "raw_runs"
    raw_dir.mkdir(parents=True, exist_ok=True)

    tok0 = USDG_ADDR.lower()
    tok1 = "0x2222222222222222222222222222222222222222".lower()
    pool_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".lower()
    pool_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".lower()

    # Registries
    reg_file = tmp_path / "pool_registry.json"
    reg_file.write_text(
        json.dumps({
            "pools": {
                pool_a: {
                    "status": "RESOLVED",
                    "venue": "uniswap_v3",
                    "token0": tok0,
                    "token1": tok1,
                    "fee": 500,
                    "is_v3": True,
                },
                pool_b: {
                    "status": "RESOLVED",
                    "venue": "uniswap_v3",
                    "token0": tok0,
                    "token1": tok1,
                    "fee": 500,
                    "is_v3": True,
                },
            }
        })
    )

    stock_file = tmp_path / "stock_tokens.json"
    stock_file.write_text(json.dumps({tok0: {"symbol": "USDG"}}))

    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    def make_log_line(pool_addr: str, b_num: int, price_val: float, r_utc: str):
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": pool_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": f"0xtx_{b_num}",
                }]
            },
        }) + "\n"

    # Segment 1: block 70002, price 1.0 vs 1.05 -> excess ~ 490 bps
    run1 = raw_dir / "overnight-w0001"
    run1.mkdir()
    s1 = run1 / "segment_000000.jsonl"
    s1.write_text(
        make_log_line(pool_a, 70001, 1.0, "2026-09-23T20:30:00Z")
        + make_log_line(pool_b, 70002, 1.05, "2026-09-23T20:30:01Z")
    )
    (run1 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 2: block 70102, price 1.0 vs 1.10 -> excess ~ 990 bps
    run2 = raw_dir / "overnight-w0002"
    run2.mkdir()
    s2 = run2 / "segment_000000.jsonl"
    s2.write_text(
        make_log_line(pool_a, 70101, 1.0, "2026-09-23T21:00:00Z")
        + make_log_line(pool_b, 70102, 1.10, "2026-09-23T21:00:01Z")
    )
    (run2 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 3: block 70202, price 1.0 vs 1.02 -> excess ~ 190 bps
    run3 = raw_dir / "overnight-w0003"
    run3.mkdir()
    s3 = run3 / "segment_000000.jsonl"
    s3.write_text(
        make_log_line(pool_a, 70201, 1.0, "2026-09-23T22:00:00Z")
        + make_log_line(pool_b, 70202, 1.02, "2026-09-23T22:00:01Z")
    )
    (run3 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Anchors for block timestamp index
    et_tz = ZoneInfo("America/New_York")
    ts_base = int(datetime(2026, 9, 23, 16, 30, 0, tzinfo=et_tz).timestamp())
    anchors = [
        (70000, ts_base),
        (70300, ts_base + 3600),
    ]
    b_idx = BlockTimeIndex(anchors)

    return {
        "raw_dir": raw_dir,
        "reg_file": reg_file,
        "stock_file": stock_file,
        "block_time_idx": b_idx,
        "pool_a": pool_a,
        "pool_b": pool_b,
    }


@requires_solc
def test_backlog_set_equals_scanned_minus_quoted(tmp_path: Path):
    """
    Requirement 1 & 5:
    Backlog candidate set = Scanned Candidates − Already Quoted Set.
    Verifies deduplication, subtraction of existing verified_opportunities,
    and descending sort order by peak_excess_bps.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "mock_radar.json"
    hourly_dir = tmp_path / "hourly"
    hourly_dir.mkdir()
    out_file = tmp_path / "backlog_out.json"

    # Suppose block 70102 (highest excess ~ 990 bps) is ALREADY in radar verified_opportunities
    radar_file.write_text(
        json.dumps({
            "schema_version": "ats-stock-token-arb-radar/1.0",
            "status": "COMPLETED",
            "coverage_summary": {"max_block_observed": 70102},
            "verified_opportunities": [
                {
                    "episode_id": "ep-already-quoted-70102",
                    "open_block": 70102,
                    "pool_a": env["pool_a"],
                    "pool_b": env["pool_b"],
                    "peak_excess_bps": 990.0,
                    "sim_success": True,
                    "sim_net_profit_usdg": 8.0,
                }
            ],
        })
    )

    mock_client = MockAlchemyClient()

    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=hourly_dir,
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=50000,
        merge=False,
    )

    # Scanned: 3 candidate episodes (70002 ~490bps, 70102 ~990bps, 70202 ~190bps)
    # Already quoted: 1 (70102)
    # Backlog set: 2 episodes (70002 and 70202)
    assert result["summary"]["total_backlog_episodes"] == 2
    assert result["summary"]["quoted_count"] == 2

    quoted_blocks = [e["open_block"] for e in result["quoted_episodes"]]
    # Must NOT contain 70102
    assert 70102 not in quoted_blocks
    # Must be sorted descending by peak_excess_bps: 70002 (~490 bps) before 70202 (~190 bps)
    assert quoted_blocks == [70002, 70202]
    assert result["quoted_episodes"][0]["peak_excess_bps"] > result["quoted_episodes"][1]["peak_excess_bps"]

    # Verify out_file on disk
    assert out_file.exists()
    disk_data = json.loads(out_file.read_text(encoding="utf-8"))
    assert disk_data["summary"]["total_backlog_episodes"] == 2


@requires_solc
def test_cu_limit_truncation(tmp_path: Path):
    """
    Requirement 2 & 5:
    CU limit budget stops quoting, accurately tracks remaining unquoted episodes
    and max_peak_excess_bps, and enforces hard cap of 150,000.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "mock_radar.json"
    radar_file.write_text(json.dumps({"verified_opportunities": []}))
    out_file = tmp_path / "backlog_cu_out.json"

    # Quoting checks client.lane_cu_consumed + 60 > cu_limit.
    # Setting cu_limit = 100 allows exactly 1 candidate to be quoted,
    # after which consumed CU + 60 > 100, truncating the remaining 2.
    mock_client = MockAlchemyClient(cu_per_block=15, cu_per_call=25)

    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=100,
        merge=False,
    )

    # Total backlog: 3 candidates
    assert result["summary"]["total_backlog_episodes"] == 3
    # Quoted: 1 candidate (the top one: block 70102 with ~990 bps)
    assert result["summary"]["quoted_count"] == 1
    assert result["quoted_episodes"][0]["open_block"] == 70102

    # Unquoted: 2 candidates remaining (70002 with ~490 bps, 70202 with ~190 bps)
    assert result["summary"]["unquoted_count"] == 2
    assert len(result["unquoted_episodes"]) == 2
    # Max peak excess among remaining unquoted is block 70002 (~490 bps)
    assert result["summary"]["unquoted_max_peak_excess_bps"] is not None
    assert result["summary"]["unquoted_max_peak_excess_bps"] > 400.0

    # Test hard cap rejection: > 150,000 raises ValueError
    with pytest.raises(ValueError, match="exceeds hard cap of 150000"):
        run_stock_arb_backlog(
            raw_dir=env["raw_dir"],
            out_file=out_file,
            client=mock_client,
            cu_limit=150001,
        )


@requires_solc
def test_merge_creates_backup_and_never_overwrites(tmp_path: Path):
    """
    Requirement 3 & 5:
    When --merge is enabled:
    - Writes .bak backup of original STOCK_TOKEN_ARB_RADAR.json.
    - Merges new positive opportunities into verified_opportunities.
    - NEVER overwrites existing records (identical deduplication key preserved).
    - When merge=False (default), radar report is NOT touched and no .bak created.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "STOCK_TOKEN_ARB_RADAR.json"
    bak_file = tmp_path / "STOCK_TOKEN_ARB_RADAR.json.bak"
    out_file = tmp_path / "backlog_out.json"

    # Pre-existing radar report with original record at block 70002
    initial_radar_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "coverage_summary": {"max_block_observed": 70002},
        "verified_opportunities": [
            {
                "episode_id": "ep-original-70002",
                "open_block": 70002,
                "pool_a": env["pool_a"],
                "pool_b": env["pool_b"],
                "open_tx": "0xoriginal_tx_preserved",
                "net_profit_usdg": 7.77,
                "sim_net_profit_usdg": 7.77,
                "sim_success": True,
                "model_family_a": "V3_EXACT",
                "model_family_b": "V3_EXACT",
            }
        ],
    }
    radar_file.write_text(json.dumps(initial_radar_data, indent=2))

    # Case 1: merge=False (default) -> radar_file untouched, no .bak
    mock_client1 = MockAlchemyClient()
    run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client1,
        cu_limit=50000,
        merge=False,
    )

    assert not bak_file.exists(), "No .bak should be created when merge=False"
    current_data = json.loads(radar_file.read_text(encoding="utf-8"))
    assert len(current_data["verified_opportunities"]) == 1
    assert current_data["verified_opportunities"][0]["episode_id"] == "ep-original-70002"

    # Case 2: merge=True -> creates .bak, preserves original record, merges new records (70102 & 70202)
    mock_client2 = MockAlchemyClient()
    run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client2,
        cu_limit=50000,
        merge=True,
    )

    assert bak_file.exists(), ".bak backup MUST be created when merge=True"
    bak_content = json.loads(bak_file.read_text(encoding="utf-8"))
    assert len(bak_content["verified_opportunities"]) == 1
    assert bak_content["verified_opportunities"][0]["open_tx"] == "0xoriginal_tx_preserved"

    # Check merged content
    merged_data = json.loads(radar_file.read_text(encoding="utf-8"))
    ops = merged_data["verified_opportunities"]
    assert len(ops) == 3, f"Expected 3 verified opportunities, got {len(ops)}"

    ops_by_block = {e["open_block"]: e for e in ops}
    # Original record MUST be preserved untouched (NOT overwritten)
    assert ops_by_block[70002]["open_tx"] == "0xoriginal_tx_preserved"
    assert ops_by_block[70002]["episode_id"] == "ep-original-70002"
    assert ops_by_block[70002]["net_profit_usdg"] == 7.77

    # New records merged
    assert 70102 in ops_by_block
    assert 70202 in ops_by_block


@requires_solc
def test_quoted_episode_fields_identical_to_hourly_radar(tmp_path: Path):
    """
    Requirement 2 & 4:
    Verify each quoted episode contains identical fields to hourly radar:
    model_family_a, model_family_b, market_session, open_date / et_trading_day,
    gas_cost_usdg / gas, net_profit_usdg / net_profit, optimal_size_usdg,
    direction, quoter_status, sim_success, etc.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "mock_radar.json"
    radar_file.write_text(json.dumps({"verified_opportunities": []}))
    out_file = tmp_path / "backlog_fields_out.json"

    mock_client = MockAlchemyClient()

    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=50000,
        merge=False,
    )

    quoted = result["quoted_episodes"]
    assert len(quoted) > 0

    required_fields = [
        "episode_id",
        "pair",
        "tokens",
        "pool_a",
        "pool_b",
        "open_block",
        "peak_excess_bps",
        "block_hash",
        "block_timestamp",
        "open_time_utc",
        "market_session",
        "open_date",
        "et_trading_day",
        "gas_cost_usdg",
        "gas",
        "net_profit_usdg",
        "net_profit",
        "optimal_size_usdg",
        "direction",
        "quoter_status",
        "evidence_level",
        "model_family_a",
        "model_family_b",
        "is_net_positive",
        "sim_success",
    ]

    for ep in quoted:
        for f in required_fields:
            assert f in ep, f"Missing required field '{f}' in quoted episode: {ep.keys()}"
        assert ep["model_family_a"] == "V3_EXACT"
        assert ep["model_family_b"] == "V3_EXACT"
        assert ep["quoter_status"] == "QUOTED"
        assert ep["market_session"] in ("REGULAR", "AFTER_HOURS", "PRE_MARKET", "OVERNIGHT", "WEEKEND", "UNKNOWN")
        assert ep["et_trading_day"] == ep["open_date"]
        assert ep["gas"] == ep["gas_cost_usdg"]
        assert ep["net_profit"] == ep["net_profit_usdg"]


@requires_solc
def test_coverage_status_degenerate_when_trading_days_less_than_3(tmp_path: Path):
    """
    Requirement 4 & Anti-fabrication 3:
    When observed / eligible trading days < 3, status is DEGENERATE,
    and no daily scaling factor or 24/hours extrapolation is applied.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "mock_radar.json"
    radar_file.write_text(json.dumps({"verified_opportunities": []}))
    out_file = tmp_path / "backlog_cov_out.json"

    mock_client = MockAlchemyClient()

    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=50000,
        merge=False,
    )

    t_summary = result["trading_day_summary"]
    assert t_summary["status"] == "DEGENERATE"
    assert result["summary"]["trading_day_summary_status"] == "DEGENERATE"
    assert t_summary["observed_trading_days_count"] == 1  # All on 2026-09-23
    assert "daily_scaling_factor" not in t_summary

    # Verify dynamic conclusion includes DEGENERATE and actual counts
    conclusion = result["summary"]["conclusion"]
    assert "DEGENERATE" in conclusion
    assert "不做日化外推" in conclusion


@requires_solc
def test_block_range_filtering(tmp_path: Path):
    """
    Requirement 2:
    Verifies --block-from and --block-to accurately filter candidates.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "mock_radar.json"
    radar_file.write_text(json.dumps({"verified_opportunities": []}))
    out_file = tmp_path / "backlog_range_out.json"

    mock_client = MockAlchemyClient()

    # Segments have blocks 70002, 70102, 70202
    # Filter only 70050 to 70150 -> only 70102 should be included
    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        block_from=70050,
        block_to=70150,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=50000,
        merge=False,
    )

    assert result["summary"]["total_backlog_episodes"] == 1
    assert result["summary"]["quoted_count"] == 1
    assert result["quoted_episodes"][0]["open_block"] == 70102


@requires_solc
def test_global_descending_quoting_order_across_segments(tmp_path: Path):
    """
    R14-STOCKBL Round 2 Requirement 1 & 4:
    Construct multiple sealed segments with candidates whose excess_bps cross and interleave across segments.
    Verify that quoting occurs strictly in global descending order of peak_excess_bps.
    """
    env = create_mock_environment(tmp_path)
    raw_dir = tmp_path / "cross_seg_runs"
    raw_dir.mkdir(parents=True, exist_ok=True)

    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    def make_log_line(pool_addr: str, b_num: int, price_val: float, r_utc: str):
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": pool_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": f"0xtx_{b_num}",
                }]
            },
        }) + "\n"

    # Segment 1: Block 71002, excess ~ 290 bps
    run1 = raw_dir / "overnight-w0101"
    run1.mkdir()
    (run1 / "segment_000000.jsonl").write_text(
        make_log_line(env["pool_a"], 71001, 1.0, "2026-09-23T20:00:00Z")
        + make_log_line(env["pool_b"], 71002, 1.03, "2026-09-23T20:00:01Z")
    )
    (run1 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 2: Block 71102, excess ~ 1490 bps
    run2 = raw_dir / "overnight-w0102"
    run2.mkdir()
    (run2 / "segment_000000.jsonl").write_text(
        make_log_line(env["pool_a"], 71101, 1.0, "2026-09-23T21:00:00Z")
        + make_log_line(env["pool_b"], 71102, 1.15, "2026-09-23T21:00:01Z")
    )
    (run2 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 3: Block 71202, excess ~ 590 bps
    run3 = raw_dir / "overnight-w0103"
    run3.mkdir()
    (run3 / "segment_000000.jsonl").write_text(
        make_log_line(env["pool_a"], 71201, 1.0, "2026-09-23T22:00:00Z")
        + make_log_line(env["pool_b"], 71202, 1.06, "2026-09-23T22:00:01Z")
    )
    (run3 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 4: Block 71302, excess ~ 990 bps
    run4 = raw_dir / "overnight-w0104"
    run4.mkdir()
    (run4 / "segment_000000.jsonl").write_text(
        make_log_line(env["pool_a"], 71301, 1.0, "2026-09-23T23:00:00Z")
        + make_log_line(env["pool_b"], 71302, 1.10, "2026-09-23T23:00:01Z")
    )
    (run4 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    out_file = tmp_path / "global_descending_out.json"
    mock_client = MockAlchemyClient()

    result = run_stock_arb_backlog(
        raw_dir=raw_dir,
        out_file=out_file,
        radar_report_file=None,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        block_time_index=env["block_time_idx"],
        client=mock_client,
        cu_limit=50000,
        merge=False,
    )

    quoted = result["quoted_episodes"]
    assert len(quoted) == 4
    quoted_excesses = [ep["peak_excess_bps"] for ep in quoted]
    quoted_blocks = [ep["open_block"] for ep in quoted]

    # Must be strictly sorted descending by peak_excess_bps across segments
    assert quoted_excesses == sorted(quoted_excesses, reverse=True)
    # Expected block sequence by excess: 71102 (~1490), 71302 (~990), 71202 (~590), 71002 (~290)
    assert quoted_blocks == [71102, 71302, 71202, 71002]


@requires_solc
def test_cu_truncation_max_excess_le_min_quoted_excess_and_skipped_separation(tmp_path: Path):
    """
    R14-STOCKBL Round 2 Requirement 1 & 4:
    - Verifies separation of skipped_not_attempted (non-USDG pairs) from CU-truncated unquoted candidates.
    - Asserts that remaining unquoted max excess <= minimum quoted excess on the CU-truncated set.
    """
    raw_dir = tmp_path / "mixed_runs"
    raw_dir.mkdir(parents=True, exist_ok=True)

    tok0 = USDG_ADDR.lower()
    tok1 = "0x2222222222222222222222222222222222222222".lower()
    tok_weth = "0x4200000000000000000000000000000000000006".lower()

    pool_usdg_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".lower()
    pool_usdg_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".lower()
    pool_weth_a = "0xcccccccccccccccccccccccccccccccccccccccc".lower()
    pool_weth_b = "0xdddddddddddddddddddddddddddddddddddddddd".lower()

    reg_file = tmp_path / "mixed_pool_reg.json"
    reg_file.write_text(
        json.dumps({
            "pools": {
                pool_usdg_a: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok0, "token1": tok1, "fee": 500, "is_v3": True},
                pool_usdg_b: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok0, "token1": tok1, "fee": 500, "is_v3": True},
                pool_weth_a: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok_weth, "token1": tok1, "fee": 500, "is_v3": True},
                pool_weth_b: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok_weth, "token1": tok1, "fee": 500, "is_v3": True},
            }
        })
    )

    stock_file = tmp_path / "stock_tokens.json"
    stock_file.write_text(json.dumps({tok1: {"symbol": "TEST_STOCK"}}))

    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    def make_log_line(pool_addr: str, b_num: int, price_val: float, r_utc: str):
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": pool_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": f"0xtx_{b_num}",
                }]
            },
        }) + "\n"

    # Segment 1: Non-USDG pair at block 80002 with huge excess ~ 2490 bps (simulating 1147.32 bps in production)
    run1 = raw_dir / "overnight-w0301"
    run1.mkdir()
    (run1 / "segment_000000.jsonl").write_text(
        make_log_line(pool_weth_a, 80001, 1.0, "2026-09-23T20:00:00Z")
        + make_log_line(pool_weth_b, 80002, 1.25, "2026-09-23T20:00:01Z")
    )
    (run1 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 2: USDG pair at block 80102, excess ~ 990 bps
    run2 = raw_dir / "overnight-w0302"
    run2.mkdir()
    (run2 / "segment_000000.jsonl").write_text(
        make_log_line(pool_usdg_a, 80101, 1.0, "2026-09-23T20:10:00Z")
        + make_log_line(pool_usdg_b, 80102, 1.10, "2026-09-23T20:10:01Z")
    )
    (run2 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 3: USDG pair at block 80202, excess ~ 690 bps
    run3 = raw_dir / "overnight-w0303"
    run3.mkdir()
    (run3 / "segment_000000.jsonl").write_text(
        make_log_line(pool_usdg_a, 80201, 1.0, "2026-09-23T20:20:00Z")
        + make_log_line(pool_usdg_b, 80202, 1.07, "2026-09-23T20:20:01Z")
    )
    (run3 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 4: USDG pair at block 80302, excess ~ 390 bps
    run4 = raw_dir / "overnight-w0304"
    run4.mkdir()
    (run4 / "segment_000000.jsonl").write_text(
        make_log_line(pool_usdg_a, 80301, 1.0, "2026-09-23T20:30:00Z")
        + make_log_line(pool_usdg_b, 80302, 1.04, "2026-09-23T20:30:01Z")
    )
    (run4 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    # Segment 5: USDG pair at block 80402, excess ~ 90 bps
    run5 = raw_dir / "overnight-w0305"
    run5.mkdir()
    (run5 / "segment_000000.jsonl").write_text(
        make_log_line(pool_usdg_a, 80401, 1.0, "2026-09-23T20:40:00Z")
        + make_log_line(pool_usdg_b, 80402, 1.01, "2026-09-23T20:40:01Z")
    )
    (run5 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    b_idx = BlockTimeIndex([(80000, 1790195400), (80500, 1790195400 + 3600)])
    out_file = tmp_path / "mixed_cu_truncation_out.json"

    # Set cu_limit to allow exactly 2 USDG candidates to be quoted (consumed ~755 CU; next candidate requires 755 + 60 > 800)
    mock_client = MockAlchemyClient(cu_per_block=15, cu_per_call=25)

    result = run_stock_arb_backlog(
        raw_dir=raw_dir,
        out_file=out_file,
        radar_report_file=None,
        hourly_dir=tmp_path / "hourly",
        registry_file=reg_file,
        stock_registry_file=stock_file,
        block_time_index=b_idx,
        client=mock_client,
        cu_limit=800,
        merge=False,
    )

    # 1. Total backlog = 5 episodes (1 non-USDG + 4 USDG)
    assert result["summary"]["total_backlog_episodes"] == 5
    assert result["summary"]["quotable_candidates_count"] == 4

    # 2. Skipped not attempted: 1 non-USDG candidate (the ~2490 bps one)
    assert result["summary"]["skipped_not_attempted_count"] == 1
    assert result["summary"]["skipped_not_attempted_reasons"] == {"UNSUPPORTED_QUOTE_TOKEN": 1}
    assert result["skipped_not_attempted"]["count"] == 1
    skipped_ep = result["skipped_not_attempted"]["episodes"][0]
    assert skipped_ep["open_block"] == 80002
    assert skipped_ep["skipped_reason"] == "UNSUPPORTED_QUOTE_TOKEN"
    assert skipped_ep["peak_excess_bps"] > 2000.0

    # 3. Quoted count = 2 (blocks 80102 ~990 bps and 80202 ~690 bps)
    assert result["summary"]["quoted_count"] == 2
    quoted_blocks = [ep["open_block"] for ep in result["quoted_episodes"]]
    assert quoted_blocks == [80102, 80202]
    min_quoted_excess = min(ep["peak_excess_bps"] for ep in result["quoted_episodes"])

    # 4. CU-truncated unquoted count = 2 (blocks 80302 ~390 bps and 80402 ~90 bps)
    assert result["summary"]["unquoted_count"] == 2
    assert len(result["unquoted_episodes"]) == 2
    unquoted_max_excess = result["summary"]["unquoted_max_peak_excess_bps"]

    # 5. Core invariant assertion: CU 截断后剩余最大超额 ≤ 已报价最小超额
    assert unquoted_max_excess is not None
    assert unquoted_max_excess <= min_quoted_excess, (
        f"Invariant violated: unquoted_max_excess ({unquoted_max_excess}) > min_quoted_excess ({min_quoted_excess})"
    )
    # Specifically, ~390 bps <= ~690 bps
    assert unquoted_max_excess < 450.0
    assert min_quoted_excess > 650.0


@requires_solc
def test_anchor_fallback_when_anchors_file_missing(tmp_path: Path):
    """
    R14-STOCKBL Round 2 Requirement 2 & 4:
    When data/block_time_anchors.json is missing, fall back to anchors in STOCK_TOKEN_ARB_RADAR.json.
    Verifies that unquoted/quoted episodes do NOT produce unknown_reasons={"NO_ANCHORS_INDEX": ...}.
    """
    env = create_mock_environment(tmp_path)
    radar_file = tmp_path / "STOCK_TOKEN_ARB_RADAR.json"
    missing_anchors_file = tmp_path / "nonexistent" / "block_time_anchors.json"
    out_file = tmp_path / "anchor_fallback_out.json"

    # Populate radar_file with verified_opportunities containing valid anchors
    radar_file.write_text(
        json.dumps({
            "schema_version": "ats-stock-token-arb-radar/1.0",
            "status": "COMPLETED",
            "coverage_summary": {"max_block_observed": 70250},
            "verified_opportunities": [
                {
                    "episode_id": "ep-anchor-1",
                    "open_block": 69990,
                    "block_timestamp": 1790195000,
                    "pool_a": "0x1111111111111111111111111111111111111111",
                    "pool_b": "0x2222222222222222222222222222222222222222",
                },
                {
                    "episode_id": "ep-anchor-2",
                    "open_block": 70300,
                    "block_timestamp": 1790198720,
                    "pool_a": "0x1111111111111111111111111111111111111111",
                    "pool_b": "0x2222222222222222222222222222222222222222",
                },
            ],
        })
    )

    mock_client = MockAlchemyClient(cu_per_block=15, cu_per_call=25)

    # cu_limit = 100 quotes 1 episode (70102) and truncates remaining 2 (70002 and 70202)
    result = run_stock_arb_backlog(
        raw_dir=env["raw_dir"],
        out_file=out_file,
        radar_report_file=radar_file,
        hourly_dir=tmp_path / "hourly",
        registry_file=env["reg_file"],
        stock_registry_file=env["stock_file"],
        anchors_file=missing_anchors_file,
        block_time_index=None,  # Forces fallback to radar_report_file
        client=mock_client,
        cu_limit=100,
        merge=False,
    )

    # Assert anchors file was missing
    assert not missing_anchors_file.exists()

    # Assert remaining unquoted episodes do NOT have NO_ANCHORS_INDEX
    unquoted_summary = result["unquoted_summary"]
    assert unquoted_summary["unquoted_count"] == 2
    assert "NO_ANCHORS_INDEX" not in unquoted_summary.get("unknown_reasons", {})

    # Sessions of unquoted episodes must be properly classified (not UNKNOWN with NO_ANCHORS_INDEX)
    assert unquoted_summary["session_counts"]["UNKNOWN"] == 0
    for ep in result["unquoted_episodes"]:
        assert ep.get("unknown_reason") is None
        assert ep.get("market_session") in ("REGULAR", "AFTER_HOURS", "PRE_MARKET", "OVERNIGHT", "WEEKEND")
        assert ep.get("block_timestamp") is not None


@requires_solc
def test_resume_from_does_not_repeat_quoted_episodes(tmp_path: Path):
    """
    R14-STOCKBL Round 2 Requirement 3 & 4:
    Verifies --resume-from skips already-quoted episodes and continues with remaining backlog,
    preventing duplicate quotes across budget top-ups.
    """
    raw_dir = tmp_path / "resume_runs"
    raw_dir.mkdir(parents=True, exist_ok=True)

    tok0 = USDG_ADDR.lower()
    tok1 = "0x2222222222222222222222222222222222222222".lower()
    pool_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".lower()
    pool_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".lower()

    reg_file = tmp_path / "pool_registry.json"
    reg_file.write_text(
        json.dumps({
            "pools": {
                pool_a: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok0, "token1": tok1, "fee": 500, "is_v3": True},
                pool_b: {"status": "RESOLVED", "venue": "uniswap_v3", "token0": tok0, "token1": tok1, "fee": 500, "is_v3": True},
            }
        })
    )

    stock_file = tmp_path / "stock_tokens.json"
    stock_file.write_text(json.dumps({tok0: {"symbol": "USDG"}}))

    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    def make_log_line(pool_addr: str, b_num: int, price_val: float, r_utc: str):
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": pool_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": f"0xtx_{b_num}",
                }]
            },
        }) + "\n"

    # 4 distinct segments with descending excesses:
    # 90002: excess ~ 990 bps
    # 90102: excess ~ 690 bps
    # 90202: excess ~ 390 bps
    # 90302: excess ~ 190 bps
    run1 = raw_dir / "overnight-w0401"
    run1.mkdir()
    (run1 / "segment_000000.jsonl").write_text(
        make_log_line(pool_a, 90001, 1.0, "2026-09-23T20:00:00Z")
        + make_log_line(pool_b, 90002, 1.10, "2026-09-23T20:00:01Z")
    )
    (run1 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    run2 = raw_dir / "overnight-w0402"
    run2.mkdir()
    (run2 / "segment_000000.jsonl").write_text(
        make_log_line(pool_a, 90101, 1.0, "2026-09-23T20:10:00Z")
        + make_log_line(pool_b, 90102, 1.07, "2026-09-23T20:10:01Z")
    )
    (run2 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    run3 = raw_dir / "overnight-w0403"
    run3.mkdir()
    (run3 / "segment_000000.jsonl").write_text(
        make_log_line(pool_a, 90201, 1.0, "2026-09-23T20:20:00Z")
        + make_log_line(pool_b, 90202, 1.04, "2026-09-23T20:20:01Z")
    )
    (run3 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    run4 = raw_dir / "overnight-w0404"
    run4.mkdir()
    (run4 / "segment_000000.jsonl").write_text(
        make_log_line(pool_a, 90301, 1.0, "2026-09-23T20:30:00Z")
        + make_log_line(pool_b, 90302, 1.02, "2026-09-23T20:30:01Z")
    )
    (run4 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')

    b_idx = BlockTimeIndex([(90000, 1790195400), (90400, 1790195400 + 3600)])
    out1_file = tmp_path / "resume_run1_out.json"
    out2_file = tmp_path / "resume_run2_out.json"

    # Step 1: Run 1 with limited CU (cu_limit=800) quotes first 2 episodes (90002 and 90102)
    client1 = MockAlchemyClient(cu_per_block=15, cu_per_call=25)
    res1 = run_stock_arb_backlog(
        raw_dir=raw_dir,
        out_file=out1_file,
        radar_report_file=None,
        hourly_dir=tmp_path / "hourly",
        registry_file=reg_file,
        stock_registry_file=stock_file,
        block_time_index=b_idx,
        client=client1,
        cu_limit=800,
        merge=False,
    )

    assert res1["summary"]["quoted_count"] == 2
    run1_quoted_blocks = [ep["open_block"] for ep in res1["quoted_episodes"]]
    assert run1_quoted_blocks == [90002, 90102]
    assert res1["summary"]["unquoted_count"] == 2
    assert out1_file.exists()

    # Step 2: Run 2 with --resume-from out1_file and additional budget (cu_limit=800)
    # Must skip 90002 and 90102, quoting the remaining 90006 and 90008
    client2 = MockAlchemyClient(cu_per_block=15, cu_per_call=25)
    res2 = run_stock_arb_backlog(
        raw_dir=raw_dir,
        out_file=out2_file,
        resume_from=out1_file,
        radar_report_file=None,
        hourly_dir=tmp_path / "hourly",
        registry_file=reg_file,
        stock_registry_file=stock_file,
        block_time_index=b_idx,
        client=client2,
        cu_limit=800,
        merge=False,
    )

    assert res2["summary"]["quoted_count"] == 2
    run2_quoted_blocks = [ep["open_block"] for ep in res2["quoted_episodes"]]
    assert run2_quoted_blocks == [90202, 90302]

    # Non-duplication assertion: Run 1 and Run 2 quoted episodes are completely disjoint
    assert set(run1_quoted_blocks).isdisjoint(set(run2_quoted_blocks)), (
        f"Duplicate quotes detected across runs: {set(run1_quoted_blocks) & set(run2_quoted_blocks)}"
    )

    # In Run 2, quoting order was still strictly descending: 90202 (~390 bps) before 90302 (~190 bps)
    assert res2["quoted_episodes"][0]["peak_excess_bps"] > res2["quoted_episodes"][1]["peak_excess_bps"]
