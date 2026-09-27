#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_resume_checkpoint.py: Zero-network coverage for the interaction between
R14-SCANGUARD's checkpoint/resume mechanism and R14-V2's new statuses/tallies.

This closes a gap the R14-V2 <-> R14-SCANGUARD rebase merge introduced a real risk for:
execute_precision_quotes's `resumed_lookup` fast-path (restoring a candidate's counters
from a previously-written checkpoint record instead of re-quoting it) predates the R14-V2
statuses (UNSUPPORTED_V2_LOW_LIQUIDITY, UNSUPPORTED_V2_DEPTH_UNPRICED) and the
verified/inferred split (evidence_level == "V2_FEE_INFERRED" vs everything else). Without
explicit restoration logic for these, resuming a partial run would either undercount the
new V2 exclusion stats, or worse, silently fold an unverified-fee V2 quote's net profit
into the verified-only headline tally on resume even though a from-scratch run would have
kept it isolated. This test asserts neither happens, and that resuming spends exactly
zero RPC calls (in particular: no getReserves() call is re-issued for a resumed V2 leg).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from tools.radar_full_scanner import execute_precision_quotes
from tools.conftest import requires_solc


class ZeroRpcMockClient:
    """A client that must never be called: any eth_call/call_raw/get_block_by_number
    invocation is a test failure, proving the resumed_lookup fast-path truly short-
    circuits before any RPC — including the R14-V2 depth-gate getReserves() call."""

    def __init__(self):
        self.call_history: List[Tuple[str, str, Any]] = []
        self.lane_cu_consumed = 0

    @property
    def call_count(self) -> int:
        return len(self.call_history)

    def get_block_by_number(self, block_num: int) -> Optional[Dict[str, Any]]:
        raise AssertionError(
            f"get_block_by_number({block_num}) must not be called for a fully-resumed batch"
        )

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        raise AssertionError(f"eth_call to {to_addr} must not be called for a fully-resumed batch")

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        raise AssertionError(f"call_raw({method}) must not be called for a fully-resumed batch")


@requires_solc
def test_resume_restores_v2_counters_without_any_rpc():
    resumed_lookup = {
        # A previously-quoted V2 leg with an unverified (inferred) fee: must be restored
        # into the ISOLATED v2_fee_inferred_quoted_count / *_incl_v2_inferred tallies,
        # and NOT into valid_quoted_count / net_positive_count.
        "ep-v2-inferred": {
            "episode_id": "ep-v2-inferred",
            "status": "QUOTED",
            "evidence_level": "V2_FEE_INFERRED",
            "fee_verified": False,
            "net_profit_usdg": 500.0,
        },
        # A previously-excluded low-liquidity V2 leg.
        "ep-v2-lowliq": {
            "episode_id": "ep-v2-lowliq",
            "status": "UNSUPPORTED_V2_LOW_LIQUIDITY",
            "gross_profit_usdg": None,
            "net_profit_usdg": None,
        },
        # A previously-excluded depth-unpriced V2 leg.
        "ep-v2-unpriced": {
            "episode_id": "ep-v2-unpriced",
            "status": "UNSUPPORTED_V2_DEPTH_UNPRICED",
            "gross_profit_usdg": None,
            "net_profit_usdg": None,
        },
        # A previously-quoted ordinary V3-exact candidate: must land in the main
        # verified-only tally (as before R14-V2 existed).
        "ep-v3-exact": {
            "episode_id": "ep-v3-exact",
            "status": "QUOTED",
            "evidence_level": "V3_EXACT",
            "net_profit_usdg": 10.0,
        },
        # A previously-quoted V2 leg with a VERIFIED fee: must land in the main
        # verified-only tally too (verified V2 is as trustworthy as V3/V4 exact).
        "ep-v2-verified": {
            "episode_id": "ep-v2-verified",
            "status": "QUOTED",
            "evidence_level": "V2_FEE_VERIFIED",
            "fee_verified": True,
            "net_profit_usdg": -3.0,
        },
    }

    # Minimal candidate dicts: the resumed_lookup fast-path only reads episode_id before
    # short-circuiting, so no pool/token/block fields are needed to prove the point.
    candidates = [{"episode_id": ep_id} for ep_id in resumed_lookup]

    client = ZeroRpcMockClient()
    results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools={},
        resumed_lookup=resumed_lookup,
    )

    assert client.call_count == 0
    assert len(results) == 5
    assert stats["resumed_count"] == 5
    assert stats["newly_quoted_count"] == 0

    # Verified-only headline tally: the V3-exact (+10.0) and verified-V2 (-3.0) quotes
    # only. Net = 10.0 + (-3.0) = 7.0; one of the two (+10.0) is positive.
    assert stats["valid_quoted"] == 2
    assert stats["net_positive_count"] == 1
    assert stats["net_profit_distribution"]["min"] == -3.0
    assert stats["net_profit_distribution"]["max"] == 10.0

    # V2-specific exclusion counters restored from resumed statuses.
    assert stats["v2_low_liquidity_exclusions"] == 1
    assert stats["v2_depth_unpriced_exclusions"] == 1

    # V2_FEE_INFERRED isolated from the verified-only tally...
    assert stats["v2_fee_inferred_quoted_count"] == 1
    # ...but present in the "including V2-inferred" superset tally, together with the
    # two verified-only quotes: 10.0 + (-3.0) + 500.0 = 507.0, with 2 of the 3 positive.
    assert stats["valid_quoted_incl_v2_inferred"] == 3
    assert stats["net_positive_count_incl_v2_inferred"] == 2
    assert stats["net_profit_distribution_incl_v2_inferred"]["max"] == 500.0
    assert stats["net_profit_distribution_incl_v2_inferred"]["min"] == -3.0
