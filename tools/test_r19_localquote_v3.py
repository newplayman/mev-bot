#!/usr/bin/env python3
"""
tools/test_r19_localquote_v3.py -- R19-LQ zero-network unit/integration
tests for what makes --quote-mode local+verify actually usable:

  1. tools/shadow/amm_state.py: V3 Swap logs must decode `tick` (int24,
     sign-extended) -- before this fix it stayed None forever, so every
     V3 leg in "local"/"local+verify" mode failed with
     LEG1_MISSING_V3V4_STATE/LEG2_MISSING_V3V4_STATE and fell back to
     eth_call, defeating the whole point of local quoting. Verified
     against a REAL captured V3 Swap log (tools/fixtures/bsc/
     real_swap_logs_slice.json, sample_logs[0]) -- never a fabricated
     chain-data file (see tools/check_no_synthetic.py) -- plus synthetic
     int24 boundary values (+/- 2**23), the same style already used by
     tools/test_shadow_state.py for this module's other coverage.

  2. amm_state.PoolState.logs_in_block: increments across same-block logs
     for the SAME pool, resets to 1 on a new block -- feeds the
     verify_state_basis_mismatch_possible flag below.

  3. tools/shadow/quote.py: quote_signal(fixed_amount_in=...) sends a
     SINGLE eth_call amount (not the AMOUNT_GRID_USDG tier list), and
     never re-applies the flashloan cap to that one caller-chosen size.

  4. tools/shadow/pipeline.py's "local+verify" audit: the verify eth_call
     is pinned to EXACTLY the size local_quote_signal chose
     (quote.size_quote_units), never a different (near-guaranteed-
     mismatched) AMOUNT_GRID_USDG tier; per-order {match, abs_diff,
     rel_diff} is recorded on the ShadowOrder; PipelineStats aggregates
     match rate by (venue_cheap, venue_expensive) pool-type pair; and a
     signal whose pool(s) saw more than one log within the signal's own
     block is flagged verify_state_basis_mismatch_possible=True (local
     reads intra-block state; the verify eth_call reads end-of-block
     state -- see pipeline.py's local+verify block docstring).

local_quote_signal and quote_signal are monkeypatched in section 4 (the
exact pattern tools/test_shadow_pipeline_live_reconcile.py's
test_lag_blocks_recorded_on_shadow_order_at_various_magnitudes already
uses) so these pipeline-level tests need no solc: they are about the
plumbing (which size gets sent, which fields get recorded, which stats get
bucketed), not the on-chain quoter's own bytecode/compilation, which is
already covered elsewhere (and IS solc-dependent, per this environment's
known 63 solc-less failures).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR, encode_quote_roundtrip_universal
from tools.shadow.amm_state import PoolStateStore, V2_SYNC_TOPIC, V3_SWAP_TOPICS
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_quote import LocalQuoteSignalResult
from tools.shadow.quote import QuoteResult, quote_signal
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders

FIXTURE_PATH = ROOT / "tools" / "fixtures" / "bsc" / "real_swap_logs_slice.json"


# ---------------------------------------------------------------------------
# 1. amm_state.py: V3 Swap `tick` decode
# ---------------------------------------------------------------------------

def _real_v3_swap_log() -> dict:
    """sample_logs[0] of the real captured fixture -- topic0 ==
    V3_SWAP_TOPICS[0] (the Uniswap-shaped one). Independently decoded by
    hand (see this task's PR description) to amount0=-4349593555916802899435,
    amount1=12713426216456432979, sqrtPriceX96=4280167163091004422056054085,
    liquidity=27366010148352247352340, tick=-58370 -- and cross-checked:
    tools.shadow.amm_math.tickmath.get_sqrt_ratio_at_tick(-58370) <
    that sqrtPriceX96 < get_sqrt_ratio_at_tick(-58369), i.e. -58370 is
    exactly the tick this sqrtPriceX96 falls in, confirming the decode
    (not just "some int24-shaped number")."""
    data = json.loads(FIXTURE_PATH.read_text())
    log = data["sample_logs"][0]
    assert log["topics"][0] == V3_SWAP_TOPICS[0], "fixture's sample_logs[0] is expected to be the V3 Swap log"
    return log


def _watchlist_for(pool_addr: str, is_v3: bool = True, is_v4: bool = False, tick_spacing: int = 60, hooks: str = None):
    entry = {
        "token0": "0x0000000000000000000000000000000000000001",
        "token1": "0x0000000000000000000000000000000000000002",
        "fee": 3000, "is_v3": is_v3, "is_v4": is_v4, "usd_volume": 5000.0,
    }
    if is_v3:
        entry["tickSpacing"] = tick_spacing
    if is_v4:
        entry["tickSpacing"] = tick_spacing
        entry["hooks"] = hooks or "0x0000000000000000000000000000000000000000"
    return {pool_addr.lower(): entry}


def test_v3_tick_decoded_from_real_captured_swap_log():
    log = _real_v3_swap_log()
    pool_addr = log["address"]
    store = PoolStateStore(pool_meta=_watchlist_for(pool_addr))
    state = store.update_from_log(log)
    assert state is not None
    assert store.skipped_undecodable == 0
    assert state.tick == -58370
    assert state.sqrt_price_x96 == 4280167163091004422056054085
    assert state.liquidity == 27366010148352247352340


def test_v3_tick_negative_sign_extension_min_int24():
    # int24 min = -2**23 = -8388608. Synthetic (not a fixture file) --
    # same style tools/test_shadow_state.py already uses for edge-case
    # coverage this module's own math, not chain data.
    pool_addr = "0x" + "aa" * 20
    tick_value = -8388608
    data = (
        (0).to_bytes(32, "big", signed=True)
        + (0).to_bytes(32, "big", signed=True)
        + (2 ** 96).to_bytes(32, "big")  # sqrtPriceX96 mid-range, arbitrary
        + (10 ** 18).to_bytes(32, "big")
        + tick_value.to_bytes(32, "big", signed=True)
    )
    log = {
        "address": pool_addr, "topics": [V3_SWAP_TOPICS[0]], "data": "0x" + data.hex(),
        "blockNumber": hex(100), "transactionHash": "0x" + "11" * 32, "logIndex": "0x0",
    }
    store = PoolStateStore(pool_meta=_watchlist_for(pool_addr))
    state = store.update_from_log(log)
    assert state is not None
    assert state.tick == tick_value


def test_v3_tick_positive_max_int24():
    pool_addr = "0x" + "bb" * 20
    tick_value = 8388607  # int24 max = 2**23 - 1
    data = (
        (0).to_bytes(32, "big", signed=True)
        + (0).to_bytes(32, "big", signed=True)
        + (2 ** 96).to_bytes(32, "big")
        + (10 ** 18).to_bytes(32, "big")
        + tick_value.to_bytes(32, "big", signed=True)
    )
    log = {
        "address": pool_addr, "topics": [V3_SWAP_TOPICS[0]], "data": "0x" + data.hex(),
        "blockNumber": hex(100), "transactionHash": "0x" + "22" * 32, "logIndex": "0x0",
    }
    store = PoolStateStore(pool_meta=_watchlist_for(pool_addr))
    state = store.update_from_log(log)
    assert state is not None
    assert state.tick == tick_value


def test_v3_short_data_leaves_tick_none_not_a_crash():
    # A log whose data is too short to contain the tick word (e.g. an
    # older/non-standard V3 fork's Swap event) must degrade to tick=None,
    # exactly as it always has for sqrt_price_x96/liquidity when the data
    # is short -- never raise, never fabricate a tick.
    pool_addr = "0x" + "cc" * 20
    data = (
        (0).to_bytes(32, "big", signed=True)
        + (0).to_bytes(32, "big", signed=True)
        + (2 ** 96).to_bytes(32, "big")
        + (10 ** 18).to_bytes(32, "big")
    )  # exactly 256 hex-nibble bytes worth -- no tick word appended
    log = {
        "address": pool_addr, "topics": [V3_SWAP_TOPICS[0]], "data": "0x" + data.hex(),
        "blockNumber": hex(100), "transactionHash": "0x" + "33" * 32, "logIndex": "0x0",
    }
    store = PoolStateStore(pool_meta=_watchlist_for(pool_addr))
    state = store.update_from_log(log)
    assert state is not None
    assert state.tick is None
    assert state.sqrt_price_x96 == 2 ** 96
    assert state.liquidity == 10 ** 18


# ---------------------------------------------------------------------------
# 2. amm_state.py: PoolState.logs_in_block
# ---------------------------------------------------------------------------

def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index)}


def test_logs_in_block_increments_within_block_and_resets_on_new_block():
    pool_addr = "0x" + "dd" * 20
    store = PoolStateStore(pool_meta=_watchlist_for(pool_addr, is_v3=False))
    s1 = store.update_from_log(_sync_log(pool_addr, 100, 1_000, 2_000, 0, "0xa"))
    s2 = store.update_from_log(_sync_log(pool_addr, 100, 1_100, 2_050, 1, "0xb"))
    s3 = store.update_from_log(_sync_log(pool_addr, 100, 1_200, 2_100, 2, "0xc"))
    s4 = store.update_from_log(_sync_log(pool_addr, 101, 1_300, 2_150, 0, "0xd"))
    assert s1.logs_in_block == 1
    assert s2.logs_in_block == 2
    assert s3.logs_in_block == 3
    assert s4.logs_in_block == 1  # new block -- resets


# ---------------------------------------------------------------------------
# 3. quote.py: quote_signal(fixed_amount_in=...)
# ---------------------------------------------------------------------------

FAKE_HASH = "0x" + "ab" * 32
FAKE_BLOCK_NUMBER = 72_881_272


def _make_signal(block_number: int = FAKE_BLOCK_NUMBER) -> MispriceSignal:
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    return MispriceSignal(
        pool_cheap=pool_cheap, pool_expensive=pool_exp, pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=2000.0, price_expensive=2100.0, gap_bps=500.0, hurdle_bps=10.0, excess_bps=490.0,
        fee_cheap_bps=30.0, fee_expensive_bps=30.0, usd_volume_cheap=1_000_000.0, usd_volume_expensive=1_000_000.0,
        block_number=block_number, detected_local_monotonic_ns=0,
    )


def _v2_meta(pool: str) -> dict:
    return {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "is_v3": False, "is_v4": False}


class _CapturingClient:
    def __init__(self):
        self.calls = []

    def call_raw(self, method, params):
        self.calls.append((method, params))
        assert method == "eth_call"
        return {"ok": True, "result": "0x" + (0).to_bytes(32 * 5, "big").hex()}


@pytest.fixture(autouse=True)
def _stub_quoter_bytecode(monkeypatch):
    # Same trick as tools/test_shadow_r17_block_ref.py: avoids a real solc
    # invocation (unavailable in this environment) -- these tests are about
    # the REQUEST shape (which size(s) get offered), not the bytecode.
    monkeypatch.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")


def test_fixed_amount_in_sends_exactly_one_amount():
    client = _CapturingClient()
    signal = _make_signal()
    fixed_size = 123_456_789  # deliberately NOT any AMOUNT_GRID_USDG*10**6 tier
    quote_signal(
        client=client, signal=signal,
        pool_meta_cheap=_v2_meta(signal.pool_cheap), pool_meta_expensive=_v2_meta(signal.pool_expensive),
        fee_bps_cheap=30, fee_bps_expensive=30, eth_price_usd=None,
        block_hash=FAKE_HASH, flashloan_cap_wei_by_asset={"USDG": 1},  # cap far below fixed_size
        fixed_amount_in=fixed_size,
    )
    assert len(client.calls) == 1
    expected_calldata = encode_quote_roundtrip_universal(
        pool_a=signal.pool_cheap, key_bytes_a=int(30).to_bytes(32, "big"),
        pool_b=signal.pool_expensive, key_bytes_b=int(30).to_bytes(32, "big"),
        tok_quote=USDG_ADDR, tok_base=WETH_ADDR, amounts_in=[fixed_size],
    )
    _, params = client.calls[0]
    assert params[0]["data"] == expected_calldata, (
        "fixed_amount_in must produce a ONE-element amounts_in array at exactly that "
        "size, not the AMOUNT_GRID_USDG tier list -- comparing different sizes is "
        "exactly the near-guaranteed-mismatch bug this task fixes"
    )


def test_fixed_amount_in_does_not_reapply_flashloan_cap():
    # local_quote_signal already searched under the same cap -- re-filtering
    # its chosen size here would silently turn the audit into a no-op.
    client = _CapturingClient()
    signal = _make_signal()
    fixed_size = 999_999_999_999  # far above the tiny cap below
    quote_signal(
        client=client, signal=signal,
        pool_meta_cheap=_v2_meta(signal.pool_cheap), pool_meta_expensive=_v2_meta(signal.pool_expensive),
        fee_bps_cheap=30, fee_bps_expensive=30, eth_price_usd=None,
        block_hash=FAKE_HASH, flashloan_cap_wei_by_asset={"USDG": 1},
        fixed_amount_in=fixed_size,
    )
    assert len(client.calls) == 1  # not rejected as FLASHLOAN_CAP_TOO_LOW


def test_fixed_amount_in_non_positive_is_rejected_with_zero_eth_calls():
    client = _CapturingClient()
    signal = _make_signal()
    result = quote_signal(
        client=client, signal=signal,
        pool_meta_cheap=_v2_meta(signal.pool_cheap), pool_meta_expensive=_v2_meta(signal.pool_expensive),
        fee_bps_cheap=30, fee_bps_expensive=30, eth_price_usd=None,
        block_hash=FAKE_HASH, flashloan_cap_wei_by_asset={},
        fixed_amount_in=0,
    )
    assert result.ok is False
    assert result.reason == "FIXED_AMOUNT_IN_NOT_POSITIVE"
    assert client.calls == []


# ---------------------------------------------------------------------------
# 4. pipeline.py: local+verify apples-to-apples audit
# ---------------------------------------------------------------------------

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20

WATCHLIST = {
    POOL_CHEAP: {"pool": POOL_CHEAP, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "factory": "0xf1",
                 "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    POOL_EXP: {"pool": POOL_EXP, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "factory": "0xf1",
               "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
}
V2_FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}

LOCAL_SIZE = 12_345 * 10 ** 6  # USDG units -- deliberately NOT an AMOUNT_GRID_USDG*10**6 tier
LOCAL_LEG1 = 555_000_000
LOCAL_LEG2 = 12_500 * 10 ** 6


def _pipeline_sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index),
            "blockHash": FAKE_HASH}


def _fake_local_quote_signal(**kwargs):
    q = QuoteResult(
        ok=True, reason="OK", size_quote_units=LOCAL_SIZE, direction=1,
        leg1_out=LOCAL_LEG1, leg2_out=LOCAL_LEG2, gross_profit_quote_units=LOCAL_LEG2 - LOCAL_SIZE,
        model_cheap=2, model_expensive=2, tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
    )
    return LocalQuoteSignalResult(quote=q, latency_ms=0.05, search_evals=8, fallback_reason="")


def _make_pipeline(tmp_path, monkeypatch, quote_signal_stub, min_net_profit_usd=-1e18):
    import tools.shadow.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "local_quote_signal", _fake_local_quote_signal)
    monkeypatch.setattr(pipeline_mod, "quote_signal", quote_signal_stub)

    class UnusedClient:
        def call_raw(self, method, params):  # pragma: no cover
            raise AssertionError("both local_quote_signal and quote_signal are stubbed -- no real RPC expected")

    config = pipeline_mod.PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local+verify", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=min_net_profit_usd,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = pipeline_mod.SignalPipeline(watchlist=WATCHLIST, client=UnusedClient(), writer=writer, config=config)
    return pipeline, writer


def _drive_one_signal(pipeline, extra_cheap_logs=0):
    """Feeds pool_cheap's Sync log (optionally repeated `extra_cheap_logs`
    more times in the SAME block, to exercise logs_in_block > 1), then
    pool_exp's Sync log, which creates the gap judge_pair fires a signal
    on. Returns whatever handle_log returns for that final, signal-firing
    log."""
    pipeline.handle_log(_pipeline_sync_log(POOL_CHEAP, 100, 10_000 * 10**18, 20_000_000 * 10**6, 0, "0xa"), 1)
    for i in range(extra_cheap_logs):
        pipeline.handle_log(
            _pipeline_sync_log(POOL_CHEAP, 100, 10_000 * 10**18, (20_000_000 + i + 1) * 10**6, i + 1, f"0xa{i}"), 1,
        )
    return pipeline.handle_log(_pipeline_sync_log(POOL_EXP, 100, 10_000 * 10**18, 21_000_000 * 10**6, 0, "0xb"), 2)


def test_local_verify_pins_eth_call_to_local_chosen_size(tmp_path, monkeypatch):
    captured = []

    def fake_quote_signal(**kwargs):
        captured.append(kwargs)
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=kwargs["fixed_amount_in"], direction=1,
            leg1_out=LOCAL_LEG1, leg2_out=LOCAL_LEG2, gross_profit_quote_units=LOCAL_LEG2 - LOCAL_SIZE,
            tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
        )

    pipeline, writer = _make_pipeline(tmp_path, monkeypatch, fake_quote_signal)
    orders = _drive_one_signal(pipeline)
    writer.close()

    assert len(captured) == 1
    assert captured[0]["fixed_amount_in"] == LOCAL_SIZE
    assert captured[0]["block_number"] == 100
    assert len(orders) == 1
    order = orders[0]
    assert order.size_in_wei == LOCAL_SIZE
    assert order.verify_attempted is True
    assert order.verify_ok is True
    assert order.verify_match is True
    assert order.verify_leg1_abs_diff == 0
    assert order.verify_leg1_rel_diff == 0.0
    assert order.verify_leg2_abs_diff == 0
    assert order.verify_gross_abs_diff == 0
    assert order.verify_state_basis_mismatch_possible is False
    assert pipeline.stats.quotes_local_verify_attempted == 1
    assert pipeline.stats.quotes_local_verify_match == 1
    assert pipeline.stats.quotes_local_verify_mismatch == 0
    assert pipeline.stats.quotes_local_verify_attempted_by_pool_type == {"v2/v2": 1}
    assert pipeline.stats.quotes_local_verify_match_by_pool_type == {"v2/v2": 1}


def test_local_verify_records_mismatch_with_abs_and_rel_diffs(tmp_path, monkeypatch):
    leg1_off = LOCAL_LEG1 + 1000  # deliberately wrong

    def fake_quote_signal(**kwargs):
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=kwargs["fixed_amount_in"], direction=1,
            leg1_out=leg1_off, leg2_out=LOCAL_LEG2, gross_profit_quote_units=LOCAL_LEG2 - LOCAL_SIZE,
            tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
        )

    pipeline, writer = _make_pipeline(tmp_path, monkeypatch, fake_quote_signal)
    orders = _drive_one_signal(pipeline)
    writer.close()

    assert len(orders) == 1
    order = orders[0]
    assert order.verify_attempted is True
    assert order.verify_ok is True
    assert order.verify_match is False
    assert order.verify_leg1_abs_diff == 1000
    assert order.verify_leg1_rel_diff == pytest.approx(1000 / LOCAL_LEG1)
    assert order.verify_leg2_abs_diff == 0
    assert pipeline.stats.quotes_local_verify_attempted == 1
    assert pipeline.stats.quotes_local_verify_match == 0
    assert pipeline.stats.quotes_local_verify_mismatch == 1
    assert pipeline.stats.quotes_local_verify_attempted_by_pool_type == {"v2/v2": 1}
    assert pipeline.stats.quotes_local_verify_match_by_pool_type == {}

    written = read_shadow_orders(tmp_path / "orders.jsonl")
    assert len(written) == 1
    assert written[0]["verify_match"] is False
    assert written[0]["verify_leg1_abs_diff"] == 1000


def test_local_verify_records_verify_eth_call_failure_without_diffs(tmp_path, monkeypatch):
    def fake_quote_signal(**kwargs):
        return QuoteResult(ok=False, reason="ETH_CALL_FAILED: boom")

    pipeline, writer = _make_pipeline(tmp_path, monkeypatch, fake_quote_signal)
    orders = _drive_one_signal(pipeline)
    writer.close()

    assert len(orders) == 1
    order = orders[0]
    assert order.verify_attempted is True
    assert order.verify_ok is False
    assert order.verify_reason == "ETH_CALL_FAILED: boom"
    assert order.verify_match is False
    assert order.verify_leg1_abs_diff is None
    assert order.verify_leg1_rel_diff is None
    assert pipeline.stats.quotes_local_verify_mismatch == 1


def test_local_verify_flags_state_basis_mismatch_when_pool_saw_multiple_logs_in_block(tmp_path, monkeypatch):
    def fake_quote_signal(**kwargs):
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=kwargs["fixed_amount_in"], direction=1,
            leg1_out=LOCAL_LEG1, leg2_out=LOCAL_LEG2, gross_profit_quote_units=LOCAL_LEG2 - LOCAL_SIZE,
            tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
        )

    pipeline, writer = _make_pipeline(tmp_path, monkeypatch, fake_quote_signal)
    # pool_cheap gets TWO Sync logs in block 100 before pool_exp's triggers
    # the signal -- amm_state.PoolState.logs_in_block for pool_cheap's
    # pre-quote snapshot must be 2, flagging the order.
    orders = _drive_one_signal(pipeline, extra_cheap_logs=1)
    writer.close()

    assert len(orders) == 1
    order = orders[0]
    assert order.verify_state_basis_mismatch_possible is True
    assert pipeline.stats.quotes_local_verify_state_basis_mismatch_possible == 1


def test_rpc_and_plain_local_mode_leave_verify_fields_at_neutral_defaults(tmp_path, monkeypatch):
    import tools.shadow.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "local_quote_signal", _fake_local_quote_signal)

    def unreached_quote_signal(**kwargs):  # pragma: no cover
        raise AssertionError("quote_mode='local' must never call the eth_call verify path")

    monkeypatch.setattr(pipeline_mod, "quote_signal", unreached_quote_signal)

    class UnusedClient:
        def call_raw(self, method, params):  # pragma: no cover
            raise AssertionError("local mode (no verify) must make zero RPC calls")

    config = pipeline_mod.PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_local.jsonl")
    pipeline = pipeline_mod.SignalPipeline(watchlist=WATCHLIST, client=UnusedClient(), writer=writer, config=config)
    orders = _drive_one_signal(pipeline)
    writer.close()

    assert len(orders) == 1
    order = orders[0]
    assert order.quote_mode == "local"
    assert order.verify_attempted is False
    assert order.verify_ok is None
    assert order.verify_match is None
    assert order.verify_leg1_abs_diff is None
    assert order.verify_state_basis_mismatch_possible is False
    assert pipeline.stats.quotes_local_verify_attempted == 0
