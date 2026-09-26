#!/usr/bin/env python3
"""
tools/test_shadow_r17_block_ref.py -- R17-SHADOW-403-FIX unit/integration
tests. Root cause (see R17_SHADOW_403_RCA_CN.md): tools.shadow.quote.quote_signal
pinned every eth_call to {"blockHash": block_hash}; the free-tier Chainstack
endpoint the live shadow runner talks to rejects ANY blockHash-referenced
eth_call as an archive/debug/trace request (HTTP 403, JSON-RPC code -32002),
confirmed by direct probe from the Ohio VPS -- independent of state-override
presence, payload size, or JSON-RPC batching (all separately ruled out).
{"blockNumber": hex(n)} for n within Chainstack's free-tier recent-block
window (empirically ~100-150 blocks) succeeds.

These tests cover:
  1. build_eth_call_block_ref()'s pure mode-selection logic.
  2. quote_signal() actually sends the block-ref shape the mode implies.
  3. PipelineConfig's new quote_block_ref_mode field validates and defaults
     to "hash" (byte-for-byte unaffected unless a caller opts in), and
     SignalPipeline forwards it (+ signal.block_number) into quote_signal.
  4. tools.shadow.local_state's error-reason propagation (R17 defect 2):
     TICKSPACING_CALL_FAILED / SLOT0_CALL_FAILED / V4_SLOT0_EXTSLOAD_FAILED
     now carry the underlying RPC error string instead of discarding it.

No real network access anywhere in this file.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_state import LocalStateStore
from tools.shadow.pipeline import PipelineConfig, QUOTE_BLOCK_REF_MODES, SignalPipeline
from tools.shadow.quote import build_eth_call_block_ref, quote_signal
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

FAKE_HASH = "0x" + "ab" * 32
FAKE_BLOCK_NUMBER = 72_881_272


# ---------------------------------------------------------------------------
# 1. build_eth_call_block_ref -- pure function, no I/O
# ---------------------------------------------------------------------------

def test_block_ref_default_mode_is_hash():
    ref = build_eth_call_block_ref(FAKE_HASH, FAKE_BLOCK_NUMBER, "hash")
    assert ref == {"blockHash": FAKE_HASH}


def test_block_ref_number_mode_uses_hex_block_number():
    ref = build_eth_call_block_ref(FAKE_HASH, FAKE_BLOCK_NUMBER, "number")
    assert ref == {"blockNumber": hex(FAKE_BLOCK_NUMBER)}


def test_block_ref_number_mode_falls_back_to_hash_when_block_number_missing():
    # If a caller opts into "number" mode without actually threading a
    # block_number through (e.g. an older call site), fail safe to the
    # historically-correct blockHash shape rather than sending a malformed
    # eth_call -- never silently drop the block pin entirely.
    ref = build_eth_call_block_ref(FAKE_HASH, None, "number")
    assert ref == {"blockHash": FAKE_HASH}


# ---------------------------------------------------------------------------
# 2. quote_signal actually sends the block-ref shape the mode implies
# ---------------------------------------------------------------------------

class _CapturingClient:
    """Captures the eth_call params quote_signal() sends; returns an
    all-zero (but well-formed) roundtrip result so decode_roundtrip_result
    takes the QUOTER_REVERT_OR_ZERO_SIZE path rather than raising -- this
    test is about the REQUEST shape, not the (irrelevant, dummy) response."""

    def __init__(self):
        self.calls = []

    def call_raw(self, method, params):
        self.calls.append((method, params))
        assert method == "eth_call"
        return {"ok": True, "result": "0x" + (0).to_bytes(32 * 5, "big").hex()}


def _make_signal(block_number: int) -> MispriceSignal:
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    return MispriceSignal(
        pool_cheap=pool_cheap, pool_expensive=pool_exp, pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=2000.0, price_expensive=2100.0, gap_bps=500.0, hurdle_bps=10.0, excess_bps=490.0,
        fee_cheap_bps=30.0, fee_expensive_bps=30.0, usd_volume_cheap=1_000_000.0, usd_volume_expensive=1_000_000.0,
        block_number=block_number, detected_local_monotonic_ns=0,
    )


def _v2_meta(pool: str) -> dict:
    return {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
            "is_v3": False, "is_v4": False}


@pytest.fixture(autouse=True)
def _stub_quoter_bytecode(monkeypatch):
    # Avoid a real solc invocation / precompiled-bytecode-file dependency in
    # this unit test -- quote_signal's request-shape logic does not depend
    # on the bytecode's actual content, only that get_quoter_bytecode()
    # returns SOME 0x-prefixed hex string.
    monkeypatch.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")


def test_quote_signal_default_mode_sends_blockhash():
    client = _CapturingClient()
    signal = _make_signal(FAKE_BLOCK_NUMBER)
    quote_signal(
        client=client, signal=signal,
        pool_meta_cheap=_v2_meta(signal.pool_cheap), pool_meta_expensive=_v2_meta(signal.pool_expensive),
        fee_bps_cheap=30, fee_bps_expensive=30, eth_price_usd=None,
        block_hash=FAKE_HASH, flashloan_cap_wei_by_asset={},
    )
    assert len(client.calls) == 1
    _, params = client.calls[0]
    assert params[1] == {"blockHash": FAKE_HASH}


def test_quote_signal_number_mode_sends_blocknumber():
    client = _CapturingClient()
    signal = _make_signal(FAKE_BLOCK_NUMBER)
    quote_signal(
        client=client, signal=signal,
        pool_meta_cheap=_v2_meta(signal.pool_cheap), pool_meta_expensive=_v2_meta(signal.pool_expensive),
        fee_bps_cheap=30, fee_bps_expensive=30, eth_price_usd=None,
        block_hash=FAKE_HASH, flashloan_cap_wei_by_asset={},
        block_number=signal.block_number, block_ref_mode="number",
    )
    assert len(client.calls) == 1
    _, params = client.calls[0]
    assert params[1] == {"blockNumber": hex(FAKE_BLOCK_NUMBER)}


# ---------------------------------------------------------------------------
# 3. PipelineConfig / SignalPipeline wiring
# ---------------------------------------------------------------------------

def test_quote_block_ref_modes_are_hash_and_number():
    assert set(QUOTE_BLOCK_REF_MODES) == {"hash", "number"}


def test_pipeline_config_defaults_to_hash_mode():
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000)
    assert config.quote_block_ref_mode == "hash"


def test_pipeline_config_rejects_invalid_block_ref_mode(tmp_path):
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, quote_block_ref_mode="bogus")
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    with pytest.raises(ValueError, match="quote_block_ref_mode"):
        SignalPipeline(watchlist={}, client=_CapturingClient(), writer=writer, config=config)
    writer.close()


def test_pipeline_forwards_number_mode_and_block_number_to_quote_signal(tmp_path):
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    watchlist = {
        pool_cheap: {"pool": pool_cheap, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                     "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        pool_exp: {"pool": pool_exp, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                   "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_block_ref_mode="number", min_net_profit_usd=-1e18,
    )
    client = _CapturingClient()
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    v2_sync_topic = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

    def sync_log(pool, block_number, reserve0, reserve1, tx_hash):
        data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
        return {"address": pool, "topics": [v2_sync_topic], "data": data,
                "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": "0x0",
                "blockHash": FAKE_HASH}

    pipeline.handle_log(sync_log(pool_cheap, FAKE_BLOCK_NUMBER, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 1)
    pipeline.handle_log(sync_log(pool_exp, FAKE_BLOCK_NUMBER, 10_000 * 10**18, 21_000_000 * 10**6, "0xb"), 2)
    writer.close()

    assert pipeline.stats.quotes_attempted == 1
    assert len(client.calls) == 1, f"expected exactly one eth_call, got {client.calls}"
    _, params = client.calls[0]
    assert params[1] == {"blockNumber": hex(FAKE_BLOCK_NUMBER)}, (
        "PipelineConfig.quote_block_ref_mode='number' must make it all the way "
        "to the eth_call this pipeline sends"
    )


# ---------------------------------------------------------------------------
# 4. local_state.py error-reason propagation (R17 defect 2)
# ---------------------------------------------------------------------------

class _FailingRpcClient:
    """Every eth_call fails with a fixed, distinctive error string -- proves
    init_v3_window/init_v4_window now surface it instead of discarding it."""

    def __init__(self, error="HTTP 403"):
        self.error = error

    def call_raw(self, method, params):
        return {"ok": False, "error": self.error}


def test_init_v3_window_tickspacing_failure_carries_error_reason():
    store = LocalStateStore()
    win = store.init_v3_window(_FailingRpcClient("HTTP 403"), "0x" + "11" * 20, None, fee_pips=3000, block_ref="latest")
    assert win.initialized is False
    assert win.init_reason.startswith("TICKSPACING_CALL_FAILED")
    assert "HTTP 403" in win.init_reason


def test_init_v3_window_slot0_failure_carries_error_reason():
    store = LocalStateStore()
    win = store.init_v3_window(
        _FailingRpcClient("connection error (TimeoutError)"), "0x" + "11" * 20,
        tick_spacing=200, fee_pips=3000, block_ref="latest",
    )
    assert win.initialized is False
    assert win.init_reason.startswith("SLOT0_CALL_FAILED")
    assert "connection error" in win.init_reason


def test_init_v4_window_slot0_extsload_failure_carries_error_reason():
    store = LocalStateStore()
    win = store.init_v4_window(
        _FailingRpcClient("HTTP 403"), pool_id_hex="0x" + "22" * 32,
        pool_manager_addr="0x" + "33" * 20, tick_spacing=60, fee_pips=3000, block_ref="latest",
    )
    assert win.initialized is False
    assert win.init_reason.startswith("V4_SLOT0_EXTSLOAD_FAILED")
    assert "HTTP 403" in win.init_reason


def test_eth_call_success_with_empty_result_is_not_treated_as_an_error():
    # A call that succeeds but returns "0x" (e.g. a non-contract address) is
    # "no data", not an RPC error -- must NOT get an ": None" suffix appended.
    class _EmptyResultClient:
        def call_raw(self, method, params):
            return {"ok": True, "result": "0x"}

    store = LocalStateStore()
    win = store.init_v3_window(_EmptyResultClient(), "0x" + "11" * 20, None, fee_pips=3000, block_ref="latest")
    assert win.init_reason == "TICKSPACING_CALL_FAILED"  # no ": None" suffix
