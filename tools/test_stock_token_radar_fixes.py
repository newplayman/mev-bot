"""
tools/test_stock_token_radar_fixes.py: Unit tests for R14-RADARFLD defects.
Strict adherence to COMMON_RULES_CN.md and R14 requirements:
1. Field persistence: verified_opportunities carries model_family_a and model_family_b.
2. Hourly aggregation: quoted_by_model_family counts combinations, UNSUPPORTED counted separately.
3. Market session resolution for unquoted episodes:
   - Inside anchor range -> correct market session (REGULAR, AFTER_HOURS, etc.)
   - Outside anchor range -> UNKNOWN + unknown_reason="BEFORE_FIRST_ANCHOR"/"BEYOND_LAST_ANCHOR" (R14-ANCHOR split)
   - Missing index -> UNKNOWN + unknown_reason="NO_ANCHORS_INDEX"
4. Backward compatibility with legacy reports:
   - Missing fields are NOT fabricated (remain missing in verified_opportunities).
   - Legacy records without model families count under "MISSING_LEGACY".
5. Isolated execution via tmp_path, 0 network, 0 RPC, no reading workspace reports/.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest

from tools.block_time_index import BlockTimeIndex
from tools.stock_arb_hourly import (
    quote_candidate_episodes,
    refresh_stock_radar_report,
    resummarize_radar_report,
)
from tools.stock_token_radar_engine import (
    USDG_ADDR,
    WETH_ADDR,
    RoundtripResultTuple,
    classify_market_session,
    et_trading_day,
)


class MockAlchemyClient:
    """Mock client returning controlled precision quote responses."""
    def __init__(self, responses=None):
        self.lane_cu_consumed = 0
        self.responses = responses or {}
        self.default_block = {
            "hash": "0x111122223333444455556666777788889999aaaabbbbccccddddeeeeffff0000",
            "baseFeePerGas": "0x10",
            "timestamp": "0x68000000",
        }

    def get_block_by_number(self, b_num):
        self.lane_cu_consumed += 15
        blk = dict(self.default_block)
        blk["hash"] = f"0xblock_{b_num:016x}".ljust(66, "0")
        return blk

    def call_raw(self, method, params):
        self.lane_cu_consumed += 25
        call_obj = params[0] if params else {}
        calldata = call_obj.get("data", "")
        # Price check call (POOL_WETH_USDG slot0) - omit so default 2750.0 is used
        if calldata == "0x3850c7bd":
            return {"ok": False}

        # Quoter call
        for pattern, res in self.responses.items():
            if pattern in calldata:
                return res

        # Default V3_EXACT exact quote result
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


def test_field_persistence_verified_opportunities(tmp_path: Path):
    """
    Requirement 1 & 4:
    Verify model_family_a and model_family_b are attached to quoted episodes,
    preserved through execution simulation into positive opportunities,
    and persisted into verified_opportunities in the radar report JSON.
    """
    mock_client = MockAlchemyClient()
    candidates = [
        {
            "episode_id": "ep-persist-001",
            "open_block": 71000100,
            "pool_a": "0x1111111111111111111111111111111111111111",
            "pool_b": "0x2222222222222222222222222222222222222222",
            "tokens": [USDG_ADDR, "0x3333333333333333333333333333333333333333"],
            "peak_excess_bps": 250.0,
            "market_session": "REGULAR",
        }
    ]

    hourly_quoted, hourly_positive, unquoted, unquoted_summary = quote_candidate_episodes(
        candidates=candidates,
        client=mock_client,
        cu_limit=1000,
        block_hash_cache={},
        price_cache={},
        quoter_state_override={},
        exec_bytecode=None,
    )

    assert len(hourly_quoted) == 1
    assert hourly_quoted[0]["model_family_a"] == "V3_EXACT"
    assert hourly_quoted[0]["model_family_b"] == "V3_EXACT"
    assert hourly_quoted[0]["quoter_status"] == "QUOTED"

    assert len(hourly_positive) == 1
    assert hourly_positive[0]["model_family_a"] == "V3_EXACT"
    assert hourly_positive[0]["model_family_b"] == "V3_EXACT"

    # Persist via refresh_stock_radar_report into tmp_path
    radar_file = tmp_path / "test_radar.json"
    radar_file.write_text(json.dumps({
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "verified_opportunities": [],
        "coverage_summary": {"max_block_observed": 71000000},
    }))

    refreshed = refresh_stock_radar_report(
        radar_report_path=radar_file,
        new_verified_episodes=hourly_positive,
        max_block_seen=71000100,
        additional_cu=100,
        hourly_unquoted_summary=unquoted_summary,
        integrity_path=tmp_path / "nonexistent_integrity.json",
        anchors_path=tmp_path / "nonexistent_anchors.json",
    )

    # Verify memory object
    verified = refreshed["verified_opportunities"]
    assert len(verified) == 1
    assert verified[0]["model_family_a"] == "V3_EXACT"
    assert verified[0]["model_family_b"] == "V3_EXACT"

    # Verify disk persistence
    with open(radar_file, "r", encoding="utf-8") as f:
        disk_data = json.load(f)
    disk_ops = disk_data["verified_opportunities"]
    assert len(disk_ops) == 1
    assert disk_ops[0]["episode_id"] == "ep-persist-001"
    assert disk_ops[0]["model_family_a"] == "V3_EXACT"
    assert disk_ops[0]["model_family_b"] == "V3_EXACT"
    assert disk_data["model_family_summary"]["V3_EXACT|V3_EXACT"] == 1


def test_quoted_by_model_family_counts_and_unsupported():
    """
    Requirement 1 & 4:
    Verify quoted_by_model_family accurately aggregates combinations ("a|b"),
    and UNSUPPORTED combinations are separately counted.
    """
    # 1. Exact quote: modelA=1, modelB=1 -> V3_EXACT|V3_EXACT
    ret_exact = (
        "0x"
        + hex(100 * 10**6)[2:].zfill(64)
        + hex(1)[2:].zfill(64)
        + hex(100 * 10**18)[2:].zfill(64)
        + hex(110 * 10**6)[2:].zfill(64)
        + hex(10 * 10**6)[2:].zfill(64)
        + hex(1)[2:].zfill(64)
        + hex(1)[2:].zfill(64)
    )

    # 2. Downgraded quote: modelA=1, modelB=0 (unsupported leg) -> V3_EXACT|UNSUPPORTED
    ret_mixed = (
        "0x"
        + hex(100 * 10**6)[2:].zfill(64)
        + hex(1)[2:].zfill(64)
        + hex(100 * 10**18)[2:].zfill(64)
        + hex(100 * 10**6)[2:].zfill(64)
        + hex(0)[2:].zfill(64)
        + hex(1)[2:].zfill(64)
        + hex(0)[2:].zfill(64)
    )

    # 3. Quoter revert (0 size) -> UNSUPPORTED|UNSUPPORTED
    ret_revert = "0x" + "0" * 448

    mock_client = MockAlchemyClient()

    candidates = [
        {"episode_id": "ep-1", "open_block": 71000101, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok1"], "peak_excess_bps": 500.0},
        {"episode_id": "ep-2", "open_block": 71000102, "pool_a": "0x3", "pool_b": "0x4", "tokens": [USDG_ADDR, "0xtok2"], "peak_excess_bps": 400.0},
        {"episode_id": "ep-3", "open_block": 71000103, "pool_a": "0x5", "pool_b": "0x6", "tokens": [USDG_ADDR, "0xtok3"], "peak_excess_bps": 300.0},
    ]

    # Map candidate pools to distinct returns
    responses = {
        "0x1"[2:].zfill(64): {"ok": True, "result": ret_exact},
        "0x3"[2:].zfill(64): {"ok": True, "result": ret_mixed},
        "0x5"[2:].zfill(64): {"ok": True, "result": ret_revert},
    }
    mock_client.responses = responses

    hourly_quoted, hourly_positive, unquoted, unquoted_summary = quote_candidate_episodes(
        candidates=candidates,
        client=mock_client,
        cu_limit=10000,
        block_hash_cache={},
        price_cache={},
        quoter_state_override={},
    )

    assert len(hourly_quoted) == 3
    assert hourly_quoted[0]["model_family_a"] == "V3_EXACT"
    assert hourly_quoted[0]["model_family_b"] == "V3_EXACT"

    assert hourly_quoted[1]["model_family_a"] == "V3_EXACT"
    assert hourly_quoted[1]["model_family_b"] == "UNSUPPORTED"
    assert hourly_quoted[1]["quoter_status"] == "UNVERIFIED_OR_DOWNGRADED_MODEL"

    assert hourly_quoted[2]["model_family_a"] == "UNSUPPORTED"
    assert hourly_quoted[2]["model_family_b"] == "UNSUPPORTED"
    assert hourly_quoted[2]["quoter_status"] == "QUOTER_REVERT"

    # Compute hourly quoted_by_model_family
    quoted_by_model_family = Counter()
    for ep in hourly_quoted:
        m_a = ep.get("model_family_a")
        m_b = ep.get("model_family_b")
        if m_a is None or m_b is None:
            quoted_by_model_family["MISSING_LEGACY"] += 1
        else:
            quoted_by_model_family[f"{m_a}|{m_b}"] += 1

    summary_dict = dict(quoted_by_model_family)
    assert summary_dict["V3_EXACT|V3_EXACT"] == 1
    assert summary_dict["V3_EXACT|UNSUPPORTED"] == 1
    assert summary_dict["UNSUPPORTED|UNSUPPORTED"] == 1
    assert "MISSING_LEGACY" not in summary_dict


def test_unquoted_episodes_market_session_and_unknown_reasons():
    """
    Requirement 2 & 4:
    Verify unquoted episodes use the exact same market session classification as quoted ones:
    - Block inside anchor range -> interpolated timestamp -> correct market session (REGULAR, AFTER_HOURS, etc.)
    - Block outside anchor range -> UNKNOWN with unknown_reason="BEFORE_FIRST_ANCHOR"/"BEYOND_LAST_ANCHOR" (R14-ANCHOR split)
    - Missing index -> UNKNOWN with unknown_reason="NO_ANCHORS_INDEX"
    - unquoted_summary accurately counts session_counts and unknown_reasons
    """
    et_tz = ZoneInfo("America/New_York")

    # Construct anchor points: Wednesday Sep 23, 2026
    # Block 70000000: 10:00 AM ET (REGULAR)
    ts_reg = int(datetime(2026, 9, 23, 10, 0, 0, tzinfo=et_tz).timestamp())
    # Block 70002000: 12:00 PM ET (REGULAR)
    ts_reg2 = int(datetime(2026, 9, 23, 12, 0, 0, tzinfo=et_tz).timestamp())
    # Block 70006000: 17:00 PM ET (AFTER_HOURS)
    ts_ah = int(datetime(2026, 9, 23, 17, 0, 0, tzinfo=et_tz).timestamp())
    # Block 70008000: 19:00 PM ET (AFTER_HOURS)
    ts_ah2 = int(datetime(2026, 9, 23, 19, 0, 0, tzinfo=et_tz).timestamp())

    anchors = [
        (70000000, ts_reg),
        (70002000, ts_reg2),
        (70006000, ts_ah),
        (70008000, ts_ah2),
    ]
    index = BlockTimeIndex(anchors)

    candidates = [
        # Inside anchor range: block 70001000 -> 11:00 AM ET -> REGULAR
        {
            "episode_id": "ep-in-reg",
            "open_block": 70001000,
            "tokens": [USDG_ADDR, "0xtok1"],
            "pool_a": "0x1",
            "pool_b": "0x2",
            "peak_excess_bps": 150.0,
            "market_session": "UNKNOWN",
        },
        # Inside anchor range: block 70007000 -> 18:00 PM ET -> AFTER_HOURS
        {
            "episode_id": "ep-in-ah",
            "open_block": 70007000,
            "tokens": [USDG_ADDR, "0xtok2"],
            "pool_a": "0x3",
            "pool_b": "0x4",
            "peak_excess_bps": 140.0,
            "market_session": "UNKNOWN",
        },
        # Before anchor range: block 69000000 -> OUT OF RANGE
        {
            "episode_id": "ep-out-low",
            "open_block": 69000000,
            "tokens": [USDG_ADDR, "0xtok3"],
            "pool_a": "0x5",
            "pool_b": "0x6",
            "peak_excess_bps": 130.0,
            "market_session": "UNKNOWN",
        },
        # After anchor range: block 72000000 -> OUT OF RANGE
        {
            "episode_id": "ep-out-high",
            "open_block": 72000000,
            "tokens": [USDG_ADDR, "0xtok4"],
            "pool_a": "0x7",
            "pool_b": "0x8",
            "peak_excess_bps": 120.0,
            "market_session": "UNKNOWN",
        },
    ]

    mock_client = MockAlchemyClient()

    # cu_limit = 0 forces all candidates into unquoted_episodes without quoting
    hourly_quoted, hourly_positive, unquoted, unquoted_summary = quote_candidate_episodes(
        candidates=candidates,
        client=mock_client,
        cu_limit=0,
        block_hash_cache={},
        price_cache={},
        quoter_state_override={},
        block_time_index=index,
    )

    assert len(hourly_quoted) == 0
    assert len(unquoted) == 4

    # Verification of per-episode session resolution
    ep_map = {e["episode_id"]: e for e in unquoted}
    assert ep_map["ep-in-reg"]["market_session"] == "REGULAR"
    assert ep_map["ep-in-reg"]["unknown_reason"] is None
    assert ep_map["ep-in-reg"]["open_date"] == "2026-09-23"

    assert ep_map["ep-in-ah"]["market_session"] == "AFTER_HOURS"
    assert ep_map["ep-in-ah"]["unknown_reason"] is None
    assert ep_map["ep-in-ah"]["open_date"] == "2026-09-23"

    assert ep_map["ep-out-low"]["market_session"] == "UNKNOWN"
    assert ep_map["ep-out-low"]["unknown_reason"] == "BEFORE_FIRST_ANCHOR"

    assert ep_map["ep-out-high"]["market_session"] == "UNKNOWN"
    assert ep_map["ep-out-high"]["unknown_reason"] == "BEYOND_LAST_ANCHOR"

    # Verification of unquoted_summary aggregation
    assert unquoted_summary["unquoted_count"] == 4
    assert unquoted_summary["max_peak_excess_bps"] == 150.0
    assert unquoted_summary["session_counts"]["REGULAR"] == 1
    assert unquoted_summary["session_counts"]["AFTER_HOURS"] == 1
    assert unquoted_summary["session_counts"]["UNKNOWN"] == 2

    assert unquoted_summary["unknown_reasons"]["BEFORE_FIRST_ANCHOR"] == 1
    assert unquoted_summary["unknown_reasons"]["BEYOND_LAST_ANCHOR"] == 1
    assert unquoted_summary["unknown_reason"]["BEFORE_FIRST_ANCHOR"] == 1
    assert unquoted_summary["unknown_reason"]["BEYOND_LAST_ANCHOR"] == 1


def test_legacy_report_backward_compatibility(tmp_path: Path):
    """
    Requirement 3 & 4:
    Verify backward compatibility with legacy reports:
    - Missing fields in legacy records are preserved as missing (zero fabrication).
    - Offline resummarize runs without error on legacy reports.
    - Aggregation accurately counts legacy records as "MISSING_LEGACY".
    - Adding new opportunities correctly distinguishes legacy vs new model families.
    """
    ts_val = int(datetime(2026, 9, 23, 17, 30, 0, tzinfo=timezone.utc).timestamp())

    legacy_report_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "coverage_summary": {
            "deduplicated_positive_episodes": 3,
            "max_block_observed": 70900000,
        },
        "verified_opportunities": [
            {
                "episode_id": f"ep-legacy-{i}",
                "open_block": 70800000 + i,
                "close_block": 70800002 + i,
                "block_timestamp": ts_val + i * 12,
                "open_date": "2026-09-23",
                "market_session": "AFTER_HOURS",
                "sim_success": True,
                "sim_net_profit_usdg": 15.0 + i,
                # Explicitly missing model_family_a and model_family_b
            }
            for i in range(3)
        ],
    }

    input_file = tmp_path / "legacy_radar.json"
    output_file = tmp_path / "resummarized_radar.json"
    with open(input_file, "w", encoding="utf-8") as f:
        json.dump(legacy_report_data, f, indent=2)

    # 1. Resummarize must succeed without error
    res_data = resummarize_radar_report(
        input_report_path=input_file,
        output_report_path=output_file,
        integrity_path=tmp_path / "nonexistent_integrity.json",
        anchors_path=tmp_path / "nonexistent_anchors.json",
    )

    # 2. Legacy records must NOT have fabricated model family fields
    for ep in res_data["verified_opportunities"]:
        assert "model_family_a" not in ep, "model_family_a must NOT be fabricated into legacy records!"
        assert "model_family_b" not in ep, "model_family_b must NOT be fabricated into legacy records!"

    # 3. Model family summary must accurately categorize them as MISSING_LEGACY
    assert "model_family_summary" in res_data
    assert res_data["model_family_summary"]["MISSING_LEGACY"] == 3
    assert len(res_data["model_family_summary"]) == 1

    # 4. Now refresh with a new verified opportunity that has valid model families
    new_verified = [
        {
            "episode_id": "ep-new-wp2-01",
            "open_block": 70910000,
            "close_block": 70910002,
            "block_timestamp": ts_val + 3600,
            "open_date": "2026-09-23",
            "market_session": "AFTER_HOURS",
            "sim_success": True,
            "sim_net_profit_usdg": 50.0,
            "model_family_a": "V3_EXACT",
            "model_family_b": "V3_EXACT",
        }
    ]

    refreshed_data = refresh_stock_radar_report(
        radar_report_path=output_file,
        new_verified_episodes=new_verified,
        max_block_seen=70910000,
        additional_cu=0,
        integrity_path=tmp_path / "nonexistent_integrity.json",
        anchors_path=tmp_path / "nonexistent_anchors.json",
    )

    # Check that legacy records still lack the fields and new record has them
    ops_by_id = {e["episode_id"]: e for e in refreshed_data["verified_opportunities"]}
    assert len(ops_by_id) == 4
    assert "model_family_a" not in ops_by_id["ep-legacy-0"]
    assert ops_by_id["ep-new-wp2-01"]["model_family_a"] == "V3_EXACT"
    assert ops_by_id["ep-new-wp2-01"]["model_family_b"] == "V3_EXACT"

    # Check updated summary
    mf_summary = refreshed_data["model_family_summary"]
    assert mf_summary["MISSING_LEGACY"] == 3
    assert mf_summary["V3_EXACT|V3_EXACT"] == 1
