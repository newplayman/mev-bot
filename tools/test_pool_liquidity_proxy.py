"""
tools/test_pool_liquidity_proxy.py: Unit tests for R14-LIQRANK
(tools/pool_liquidity_proxy.py).

Zero network. Two kinds of test input, per this project's established
convention (see tools/fixtures/rh_radar/PROVENANCE.md):
- Real-data tests reuse the ALREADY-PROVENANCED fixtures under
  tools/fixtures/rh_radar/ (pool_registry_v3_slice.json +
  segment_v3_cross_pool_sample.jsonl) -- no new fixture files are needed,
  since this module decodes the exact same real Swap event log entries
  that fixture already contains (just for traded amount, not price). Golden
  USD-volume values below were computed by actually running
  decode_v3_swap_amounts()+swap_leg_usd_volume() against that real fixture
  (see comments), not invented.
- Pure decode/pricing-rule unit tests use hand-constructed, ABI-exact
  synthetic log dicts (topics/data hex built from known integers), the same
  established pattern tools/test_rh_radar_hourly.py's own
  _make_synthetic_episode() uses for testing engine mechanics with
  known-by-construction inputs -- never presented as real captured data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.radar_full_scanner import USDG_ADDR, USDC_ADDR, WETH_ADDR, POOL_WETH_USDG
from tools.pool_liquidity_proxy import (
    FALLBACK_ETH_PRICE,
    V2_SWAP_TOPIC,
    V3_SWAP_TOPICS,
    apply_segment_file,
    apply_segment_files,
    decode_v2_swap_amounts,
    decode_v3_swap_amounts,
    get_pool_swap_count,
    get_pool_usd_volume,
    load_resolved_pools,
    load_state,
    min_pool_usd_volume_for_episode,
    new_state,
    save_state,
    swap_leg_usd_volume,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "rh_radar"
FIXTURE_REGISTRY_V3 = FIXTURES_DIR / "pool_registry_v3_slice.json"
FIXTURE_SEGMENT_V3 = FIXTURES_DIR / "segment_v3_cross_pool_sample.jsonl"

POOL_A = "0x5553b85f8450510715adfe03ac1a79b0939588b1"
POOL_B = "0x50136d4174129585ec766eacf2f00cd1856690ca"

# Golden values: computed by actually running decode_v3_swap_amounts() +
# swap_leg_usd_volume() (with eth_price=FALLBACK_ETH_PRICE, since this tiny
# 2-log fixture contains no WETH/USDG main-pool tick) against the REAL log
# entries in segment_v3_cross_pool_sample.jsonl -- both pools trade
# token0=0x0ab8...cfb0 / token1=WETH, so volume is priced off the WETH leg.
# Recorded observations, not invented expectations (see PROVENANCE.md for
# this fixture's own source/extraction details, section 3).
GOLDEN_POOL_A_USD_VOLUME = 5.572396092030506
GOLDEN_POOL_B_USD_VOLUME = 6.115530769995144


# ---------------------------------------------------------------------------
# 1. Amount decoding -- pure, hand-constructed synthetic inputs
# ---------------------------------------------------------------------------


def _v2_swap_log(a0_in: int, a1_in: int, a0_out: int, a1_out: int) -> Dict[str, Any]:
    data_hex = (
        "0x"
        + format(a0_in, "064x")
        + format(a1_in, "064x")
        + format(a0_out, "064x")
        + format(a1_out, "064x")
    )
    return {"topics": [V2_SWAP_TOPIC], "data": data_hex}


def _v3_swap_log(amount0: int, amount1: int) -> Dict[str, Any]:
    def enc_signed(v: int) -> str:
        return format(v & ((1 << 256) - 1), "064x")

    data_hex = "0x" + enc_signed(amount0) + enc_signed(amount1) + "0" * 64  # sqrtPriceX96 unused here
    return {"topics": [V3_SWAP_TOPICS[0]], "data": data_hex}


def test_decode_v2_swap_amounts_synthetic():
    log = _v2_swap_log(a0_in=1_000_000, a1_in=0, a0_out=0, a1_out=500_000)
    assert decode_v2_swap_amounts(log) == (1_000_000, 500_000)


def test_decode_v2_swap_amounts_reverse_direction():
    log = _v2_swap_log(a0_in=0, a1_in=777, a0_out=333, a1_out=0)
    assert decode_v2_swap_amounts(log) == (333, 777)


def test_decode_v2_swap_amounts_too_short_data_returns_none():
    assert decode_v2_swap_amounts({"topics": [V2_SWAP_TOPIC], "data": "0x1234"}) is None


def test_decode_v3_swap_amounts_synthetic_signed():
    log = _v3_swap_log(amount0=123456, amount1=-987654)
    assert decode_v3_swap_amounts(log) == (123456, -987654)


def test_decode_v3_swap_amounts_real_fixture():
    lines = FIXTURE_SEGMENT_V3.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    logs = rec["payload_json"]["result"]
    assert len(logs) == 2
    decoded = [decode_v3_swap_amounts(log) for log in logs]
    assert decoded[0] == (55109975532381054417279, -2026325851647457)
    assert decoded[1] == (55025948332187685294569, -2223829370907325)


# ---------------------------------------------------------------------------
# 2. USD pricing rule: USDG/USDC preferred, then WETH via eth_price, else
#    UNPRICED (never guessed)
# ---------------------------------------------------------------------------


def test_swap_leg_usd_volume_prices_usdg_leg_directly():
    other_token = "0x9999999999999999999999999999999999999999"
    vol = swap_leg_usd_volume(USDG_ADDR, other_token, 5_000_000, 12345, eth_price=None)
    assert vol == pytest.approx(5.0)  # 5,000,000 raw / 1e6 = 5.0 USDG-denominated units


def test_swap_leg_usd_volume_prices_usdc_leg_directly():
    other_token = "0x9999999999999999999999999999999999999999"
    vol = swap_leg_usd_volume(other_token, USDC_ADDR, 12345, 3_000_000, eth_price=None)
    assert vol == pytest.approx(3.0)


def test_swap_leg_usd_volume_prices_weth_leg_via_eth_price():
    other_token = "0x9999999999999999999999999999999999999999"
    vol = swap_leg_usd_volume(WETH_ADDR, other_token, 10**18, 999, eth_price=2000.0)
    assert vol == pytest.approx(2000.0)


def test_swap_leg_usd_volume_neither_side_priceable_returns_none():
    tok_a = "0x1111111111111111111111111111111111111111"
    tok_b = "0x2222222222222222222222222222222222222222"
    assert swap_leg_usd_volume(tok_a, tok_b, 10**18, 10**18, eth_price=2000.0) is None


def test_swap_leg_usd_volume_weth_leg_without_eth_price_is_unpriced():
    other_token = "0x9999999999999999999999999999999999999999"
    assert swap_leg_usd_volume(WETH_ADDR, other_token, 10**18, 999, eth_price=None) is None


# ---------------------------------------------------------------------------
# 3. apply_segment_file() end to end, real fixture
# ---------------------------------------------------------------------------


def test_apply_segment_file_real_fixture_matches_hand_decoded_volume():
    resolved_pools = load_resolved_pools(FIXTURE_REGISTRY_V3)
    state = new_state()
    updates = apply_segment_file(FIXTURE_SEGMENT_V3, resolved_pools, state)

    assert updates == 2
    assert get_pool_usd_volume(state, POOL_A) == pytest.approx(GOLDEN_POOL_A_USD_VOLUME)
    assert get_pool_usd_volume(state, POOL_B) == pytest.approx(GOLDEN_POOL_B_USD_VOLUME)
    assert get_pool_swap_count(state, POOL_A) == 1
    assert get_pool_swap_count(state, POOL_B) == 1
    # No WETH/USDG tick exists in this tiny fixture -> eth_price_last stays
    # None (state records only an ACTUALLY OBSERVED tick; FALLBACK_ETH_PRICE
    # is applied per-swap, transiently, never written back into state as if
    # it were an observed price).
    assert state["eth_price_last"] is None


def test_apply_segment_file_is_idempotent_on_reprocessed_segment():
    resolved_pools = load_resolved_pools(FIXTURE_REGISTRY_V3)
    state = new_state()
    first = apply_segment_file(FIXTURE_SEGMENT_V3, resolved_pools, state)
    assert first == 2
    vol_after_first = get_pool_usd_volume(state, POOL_A)

    second = apply_segment_file(FIXTURE_SEGMENT_V3, resolved_pools, state)
    assert second == 0  # already-processed segment (sha256/size match) is a no-op
    assert get_pool_usd_volume(state, POOL_A) == pytest.approx(vol_after_first)
    assert get_pool_swap_count(state, POOL_A) == 1  # not double-counted


def test_apply_segment_files_summary_and_min_pool_helper():
    resolved_pools = load_resolved_pools(FIXTURE_REGISTRY_V3)
    state = new_state()
    summary = apply_segment_files([FIXTURE_SEGMENT_V3], resolved_pools, state)
    assert summary["files_applied"] == 1
    assert summary["files_already_processed"] == 0
    assert summary["swap_volume_updates"] == 2

    episode = {"pool_a": POOL_A, "pool_b": POOL_B}
    expected_min = min(GOLDEN_POOL_A_USD_VOLUME, GOLDEN_POOL_B_USD_VOLUME)
    assert min_pool_usd_volume_for_episode(state, episode) == pytest.approx(expected_min)

    # Unknown pool (never observed) contributes 0.0, not an error/None.
    unknown_episode = {"pool_a": POOL_A, "pool_b": "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"}
    assert min_pool_usd_volume_for_episode(state, unknown_episode) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 4. eth_price rolling update from a WETH/USDG tick, applied to a LATER
#    WETH-leg swap in the same pass (synthetic: constructs both the
#    POOL_WETH_USDG tick log and a tracked-pool WETH-leg swap log with
#    known, hand-computed sqrtPriceX96 / amounts).
# ---------------------------------------------------------------------------


def test_apply_segment_file_updates_eth_price_from_weth_usdg_tick(tmp_path: Path):
    # sqrt_p chosen so that (sqrt_p/2**96)**2 * 10**12 == 3000.0 exactly.
    raw_ratio = 3000.0 / 10**12
    sqrt_p = int((raw_ratio ** 0.5) * (2**96))

    weth_usdg_log = {
        "address": POOL_WETH_USDG,
        "topics": [V3_SWAP_TOPICS[0]],
        "data": "0x" + "0" * 64 + "0" * 64 + format(sqrt_p, "064x"),
        "blockNumber": "0x1",
        "transactionHash": "0x" + "aa" * 32,
    }
    tracked_pool = "0xcccccccccccccccccccccccccccccccccccccccc"
    other_token = "0x9999999999999999999999999999999999999999"
    tracked_log = _v3_swap_log(amount0=10**18, amount1=-1)  # 1 WETH-side amount
    tracked_log.update({
        "address": tracked_pool,
        "blockNumber": "0x2",
        "transactionHash": "0x" + "bb" * 32,
    })

    seg_path = tmp_path / "segment_000000.jsonl"
    seg_path.write_text(
        json.dumps({
            "method": "eth_getLogs",
            "payload_json": {"result": [weth_usdg_log, tracked_log]},
            "received_utc": "2026-09-25T00:00:00.000Z",
        }) + "\n"
        + "not_eth_getLogs_line_ignored\n",
        encoding="utf-8",
    )

    resolved_pools = {
        POOL_WETH_USDG: {"token0": WETH_ADDR, "token1": USDG_ADDR, "status": "RESOLVED"},
        tracked_pool: {"token0": WETH_ADDR, "token1": other_token, "status": "RESOLVED"},
    }
    state = new_state()
    apply_segment_file(seg_path, resolved_pools, state)

    assert state["eth_price_last"] == pytest.approx(3000.0, rel=1e-6)
    # The tracked pool's WETH leg (amount0=1e18 raw = 1.0 WETH) must be
    # priced with the DERIVED 3000.0, not FALLBACK_ETH_PRICE (2750.0).
    assert get_pool_usd_volume(state, tracked_pool) == pytest.approx(3000.0, rel=1e-6)


# ---------------------------------------------------------------------------
# 5. State persistence round-trip
# ---------------------------------------------------------------------------


def test_load_save_state_roundtrip(tmp_path: Path):
    state_path = tmp_path / "liquidity_state.json"
    state = new_state()
    state["pool_usd_volume"]["0xabc"] = 123.45
    state["pool_swap_count"]["0xabc"] = 7
    state["eth_price_last"] = 2800.0
    save_state(state, state_path)

    reloaded = load_state(state_path)
    assert reloaded["pool_usd_volume"]["0xabc"] == pytest.approx(123.45)
    assert reloaded["pool_swap_count"]["0xabc"] == 7
    assert reloaded["eth_price_last"] == pytest.approx(2800.0)


def test_load_state_missing_file_returns_fresh_state(tmp_path: Path):
    state = load_state(tmp_path / "does_not_exist.json")
    assert state["pool_usd_volume"] == {}
    assert state["processed_segments"] == {}
