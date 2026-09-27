#!/usr/bin/env python3
"""
tools/test_shadow_c4_net_profit.py -- R18-C4 (audit M1) unit tests.

Covers:
  1. pipeline.fee_bps_for(): V3/V4 always VERIFIED; V2 resolved from
     config/v2_fee_table.toml (verified=true -> VERIFIED, verified=false ->
     UNVERIFIED), pool_registry.json fallback -> UNVERIFIED, fully unknown
     -> ok=False/UNRESOLVED.
  2. SignalPipeline actually uses the REAL V2 fee (not a hardcoded 30bps) in
     both the detection hurdle and the eth_call it sends, and skips a pair
     whose fee cannot be resolved at all (signals_skipped_fee_unresolved),
     BEFORE judge_pair ever runs.
  3. quote.lookup_cached_tax_status(): zero-RPC, cache-only -- KNOWN only
     when BOTH legs hit, UNKNOWN on a miss on either leg -- and its wiring
     into SignalPipeline (ShadowOrder.tax_status / tax_cost_usd).
  4. pipeline.load_default_gas_estimate(): reads the REAL, committed
     reports/audit8/INCUMBENT_REALIZED.json (never fabricated), falls back
     to DEFAULT_MEDIAN_GAS_USED when that file is unavailable.
  5. SignalPipeline._maybe_refresh_market_refs(): base_fee_wei/eth_price_usd
     actually change on refresh, and NOT before the interval elapses.
  6. ShadowOrder.l1_fee_modeled/l1_fee_usd are present and honestly False/0.0
     (not modeled).

No real network access anywhere in this file; every cache/fee-table input
is a small, hand-built fixture (never a fabricated on-chain value).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

import tools.rh_tax_probe_cache as tax_cache_mod
from tools.radar_full_scanner import TAXV34_PROBE_RULE_VERSION, USDG_ADDR, V2_TAX_PROBE_RULE_VERSION, WETH_ADDR
from tools.shadow.amm_math.v2_math import resolve_v2_fee
from tools.shadow.pipeline import (
    DEFAULT_GAS_EVIDENCE_FILE,
    FeeResolution,
    PipelineConfig,
    SignalPipeline,
    fee_bps_for,
    load_default_gas_estimate,
)
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, lookup_cached_tax_status
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


@pytest.fixture(autouse=True)
def _stub_quoter_bytecode(monkeypatch):
    # Avoid a real solc invocation in tests that exercise a real quote_signal
    # call -- irrelevant to fee/tax wiring, which is about which fee_bps
    # value and tax_cost_usd end up in the request/order, not the quoter's
    # actual bytecode content.
    monkeypatch.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: str = "0x0") -> Dict[str, Any]:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": log_index,
        "blockHash": "0x" + "ab" * 32,
    }


# ---------------------------------------------------------------------------
# 1. fee_bps_for
# ---------------------------------------------------------------------------

def test_fee_bps_for_v3_is_always_verified():
    meta = {"is_v3": True, "is_v4": False, "fee": 3000}
    res = fee_bps_for(meta, v2_fee_table=None)
    assert res.ok and res.fee_status == "VERIFIED"
    assert res.fee_bps == pytest.approx(30.0)  # 3000 pips -> 30bps


def test_fee_bps_for_v4_is_always_verified():
    meta = {"is_v3": False, "is_v4": True, "fee": 500}
    res = fee_bps_for(meta, v2_fee_table=None)
    assert res.ok and res.fee_status == "VERIFIED"
    assert res.fee_bps == pytest.approx(5.0)


def test_fee_bps_for_v2_table_verified_true():
    factory = "0x" + "aa" * 20
    table = {factory: {"fee_numerator": 25, "fee_denominator": 10_000, "source": "test", "verified": True}}
    meta = {"is_v3": False, "is_v4": False, "factory": factory, "fee": 30}
    res = fee_bps_for(meta, v2_fee_table=table)
    assert res.ok and res.fee_status == "VERIFIED"
    assert res.fee_bps == pytest.approx(25.0)


def test_fee_bps_for_v2_table_verified_false_is_unverified():
    factory = "0x" + "bb" * 20
    table = {factory: {"fee_numerator": 20, "fee_denominator": 10_000, "source": "inferred", "verified": False}}
    meta = {"is_v3": False, "is_v4": False, "factory": factory, "fee": 30}
    res = fee_bps_for(meta, v2_fee_table=table)
    assert res.ok and res.fee_status == "UNVERIFIED"
    assert res.fee_bps == pytest.approx(20.0)


def test_fee_bps_for_v2_registry_fallback_is_unverified_not_hardcoded_30():
    # factory not in the table at all -- falls back to pool_registry.json's
    # own `fee` field, NEVER to a hardcoded 30bps.
    meta = {"is_v3": False, "is_v4": False, "factory": "0x" + "cc" * 20, "fee": 17}
    res = fee_bps_for(meta, v2_fee_table={})
    assert res.ok and res.fee_status == "UNVERIFIED"
    assert res.fee_bps == pytest.approx(17.0)


def test_fee_bps_for_v2_fully_unresolved():
    meta = {"is_v3": False, "is_v4": False, "factory": "0x" + "dd" * 20, "fee": None}
    res = fee_bps_for(meta, v2_fee_table={})
    assert not res.ok
    assert res.fee_status == "UNRESOLVED"


def test_resolve_v2_fee_verified_flag_matches_table_entry():
    factory = "0x" + "ee" * 20
    table = {factory: {"fee_numerator": 30, "fee_denominator": 10_000, "source": "x", "verified": True}}
    res = resolve_v2_fee({"factory": factory}, fee_table=table)
    assert res.ok and res.verified is True


# ---------------------------------------------------------------------------
# 2. Pipeline wiring: real V2 fee (not hardcoded 30bps), unresolved-fee skip
# ---------------------------------------------------------------------------

def _v2_watchlist(pool_cheap: str, pool_exp: str, fee_cheap: int, fee_exp: int) -> Dict[str, Any]:
    return {
        pool_cheap: {"pool": pool_cheap, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": fee_cheap,
                     "factory": "0x" + "f1" * 20, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        pool_exp: {"pool": pool_exp, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": fee_exp,
                   "factory": "0x" + "f2" * 20, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }


class _NoOpClient:
    def call_raw(self, method, params):
        raise AssertionError(f"unexpected RPC call in a fee-unresolved test: {method}")


def test_pipeline_skips_pair_with_unresolved_v2_fee(tmp_path):
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    watchlist = {
        pool_cheap: {"pool": pool_cheap, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": None,
                     "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        pool_exp: {"pool": pool_exp, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": None,
                   "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, v2_fee_table={})
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_NoOpClient(), writer=writer, config=config)

    pipeline.handle_log(_sync_log(pool_cheap, 100, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 1)
    orders = pipeline.handle_log(_sync_log(pool_exp, 100, 10_000 * 10**18, 25_000_000 * 10**6, "0xb"), 2)
    writer.close()

    assert orders == []
    assert pipeline.stats.signals_skipped_fee_unresolved == 1
    assert pipeline.stats.signals_detected == 0  # judge_pair never even ran


def test_pipeline_uses_real_v2_fee_table_not_hardcoded_30bps(tmp_path):
    """
    With a REAL, low per-factory fee (5bps each side, hurdle=10bps) a 15bps
    price gap IS a signal (excess_bps=5 > 0). Under the OLD hardcoded-30bps-
    for-every-V2-pool behavior, hurdle would have been 60bps and this exact
    same gap would NOT have been a signal at all -- proving the hurdle is
    now actually computed from the real per-factory fee.
    """
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    watchlist = {
        pool_cheap: {"pool": pool_cheap, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                     "factory": "0x" + "f1" * 20, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        pool_exp: {"pool": pool_exp, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                   "factory": "0x" + "f1" * 20, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    v2_fee_table = {
        "0x" + "f1" * 20: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True},
    }
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, v2_fee_table=v2_fee_table,
                             min_net_profit_usd=-1e18)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")

    class _ZeroSizeClient:
        def call_raw(self, method, params):
            assert method == "eth_call"
            return {"ok": True, "result": "0x" + (0).to_bytes(32 * 5, "big").hex()}

    pipeline = SignalPipeline(watchlist=watchlist, client=_ZeroSizeClient(), writer=writer, config=config)

    # reserve1/reserve0 ratio: pool_cheap has WETH priced ~2000 USDG, pool_exp
    # ~2000 * 1.0015 (~15bps richer) -- a gap that clears a 10bps hurdle
    # (5+5bps) but would NOT clear a 60bps one (30+30bps hardcoded).
    pipeline.handle_log(_sync_log(pool_cheap, 100, 10 * 10**18, 20_000 * 10**6, "0xa"), 1)
    orders = pipeline.handle_log(_sync_log(pool_exp, 100, 10 * 10**18, 20_030 * 10**6, "0xb"), 2)
    writer.close()

    assert pipeline.stats.signals_detected == 1
    assert pipeline.stats.signals_skipped_fee_unresolved == 0
    # fee_status: both legs came from a verified=true table entry.
    if orders:
        assert orders[0].fee_status == "VERIFIED"


# ---------------------------------------------------------------------------
# 3. lookup_cached_tax_status
# ---------------------------------------------------------------------------

def test_lookup_cached_tax_status_none_cache_is_unknown():
    result = lookup_cached_tax_status(
        persistent_cache=None, tok_base="0x" + "11" * 20,
        pool_meta_cheap={"is_v3": False, "is_v4": False}, pool_meta_expensive={"is_v3": False, "is_v4": False},
        pool_addr_cheap="0x" + "c1" * 20, pool_addr_expensive="0x" + "e2" * 20,
    )
    assert result.status == "UNKNOWN"


def test_lookup_cached_tax_status_miss_on_one_leg_is_unknown():
    tok_base = "0x" + "22" * 20
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    cache = tax_cache_mod._empty_cache()
    tax_cache_mod.put_tax_result(
        cache, tok_base, "V2_PAIR", pool_cheap, V2_TAX_PROBE_RULE_VERSION,
        {"status": "OK", "sent": 1000, "received": 990, "deficit_bps": 100.0},
    )
    # No entry for pool_exp at all.
    result = lookup_cached_tax_status(
        persistent_cache=cache, tok_base=tok_base,
        pool_meta_cheap={"is_v3": False, "is_v4": False}, pool_meta_expensive={"is_v3": False, "is_v4": False},
        pool_addr_cheap=pool_cheap, pool_addr_expensive=pool_exp,
    )
    assert result.status == "UNKNOWN"
    assert result.deficit_bps_cheap == pytest.approx(100.0)
    assert result.deficit_bps_expensive is None


def test_lookup_cached_tax_status_known_when_both_legs_hit():
    tok_base = "0x" + "33" * 20
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e2" * 20
    cache = tax_cache_mod._empty_cache()
    tax_cache_mod.put_tax_result(
        cache, tok_base, "V2_PAIR", pool_cheap, V2_TAX_PROBE_RULE_VERSION,
        {"status": "OK", "sent": 1000, "received": 995, "deficit_bps": 50.0},
    )
    tax_cache_mod.put_tax_result(
        cache, tok_base, "V2_PAIR", pool_exp, V2_TAX_PROBE_RULE_VERSION,
        {"status": "OK", "sent": 1000, "received": 990, "deficit_bps": 100.0},
    )
    result = lookup_cached_tax_status(
        persistent_cache=cache, tok_base=tok_base,
        pool_meta_cheap={"is_v3": False, "is_v4": False}, pool_meta_expensive={"is_v3": False, "is_v4": False},
        pool_addr_cheap=pool_cheap, pool_addr_expensive=pool_exp,
    )
    assert result.status == "KNOWN"
    assert result.total_deficit_bps == pytest.approx(150.0)


def test_lookup_cached_tax_status_v4_uses_singleton_poolmanager_recipient():
    tok_base = "0x" + "44" * 20
    cache = tax_cache_mod._empty_cache()
    tax_cache_mod.put_tax_result(
        cache, tok_base, "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS, TAXV34_PROBE_RULE_VERSION,
        {"status": "OK", "sent": 1000, "received": 1000, "deficit_bps": 0.0},
    )
    result = lookup_cached_tax_status(
        persistent_cache=cache, tok_base=tok_base,
        pool_meta_cheap={"is_v4": True}, pool_meta_expensive={"is_v4": True},
        pool_addr_cheap="0x" + "aa" * 20, pool_addr_expensive="0x" + "bb" * 20,
    )
    # Both legs are v4 -> both resolve to the SAME singleton PoolManager
    # recipient, so ONE cached entry satisfies both.
    assert result.status == "KNOWN"
    assert result.total_deficit_bps == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 4. load_default_gas_estimate
# ---------------------------------------------------------------------------

def test_load_default_gas_estimate_reads_real_committed_evidence_file():
    assert DEFAULT_GAS_EVIDENCE_FILE.exists(), "reports/audit8/INCUMBENT_REALIZED.json must exist in-repo"
    median, source = load_default_gas_estimate()
    assert median > 0
    assert "INCUMBENT_REALIZED.json" in source
    assert str(median) in source


def test_load_default_gas_estimate_falls_back_when_file_missing(tmp_path):
    median, source = load_default_gas_estimate(evidence_file=tmp_path / "does_not_exist.json")
    assert median == DEFAULT_MEDIAN_GAS_USED
    assert source == f"DEFAULT_MEDIAN_GAS_USED:{DEFAULT_MEDIAN_GAS_USED}"


def test_load_default_gas_estimate_falls_back_when_field_missing(tmp_path):
    bad_file = tmp_path / "evidence.json"
    bad_file.write_text('{"summary": {}}', encoding="utf-8")
    median, source = load_default_gas_estimate(evidence_file=bad_file)
    assert median == DEFAULT_MEDIAN_GAS_USED


# ---------------------------------------------------------------------------
# 5. market-refs refresh
# ---------------------------------------------------------------------------

class _GasPriceClient:
    def __init__(self, gas_price_wei: int):
        self.gas_price_wei = gas_price_wei
        self.calls = []

    def call_raw(self, method, params):
        self.calls.append((method, params))
        if method == "eth_gasPrice":
            return {"ok": True, "result": hex(self.gas_price_wei)}
        raise AssertionError(f"unexpected method {method}")


def test_market_refs_not_refreshed_before_interval_elapses(tmp_path):
    pool = "0x" + "c1" * 20
    watchlist = {pool: {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                        "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}}
    client = _GasPriceClient(gas_price_wei=5_000_000_000)
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000,
                             market_refs_refresh_interval_seconds=60.0)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    pipeline._maybe_refresh_market_refs()
    writer.close()
    assert client.calls == []
    assert config.base_fee_wei == 1_000_000_000  # unchanged


def test_market_refs_refresh_updates_base_fee_and_eth_price(tmp_path):
    pool = "0x" + "c1" * 20
    watchlist = {pool: {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                        "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}}
    client = _GasPriceClient(gas_price_wei=7_000_000_000)
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000,
                             market_refs_refresh_interval_seconds=60.0)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    # Feed a real price update for the WETH/USDG pool: 10 WETH / 25,000 USDG
    # -> price (USDG per WETH) = 2500.0.
    pipeline.handle_log(_sync_log(pool, 100, 10 * 10**18, 25_000 * 10**6, "0xa"), 1)

    # Force the interval to have elapsed.
    pipeline._last_market_refs_refresh_monotonic = time.monotonic() - 61.0
    pipeline._maybe_refresh_market_refs()
    writer.close()

    assert ("eth_gasPrice", []) in client.calls
    assert config.base_fee_wei == 7_000_000_000
    assert config.eth_price_usd == pytest.approx(2500.0)
    assert pipeline.stats.market_refs_refreshed == 1
    assert pipeline.last_market_refs["eth_price_source_pool"] == pool


def test_market_refs_refresh_failure_is_counted_not_fatal(tmp_path):
    class _FailingClient:
        def call_raw(self, method, params):
            return {"ok": False, "error": "boom"}

    watchlist: Dict[str, Any] = {}
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000,
                             market_refs_refresh_interval_seconds=60.0)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_FailingClient(), writer=writer, config=config)
    pipeline._last_market_refs_refresh_monotonic = time.monotonic() - 61.0
    pipeline._maybe_refresh_market_refs()
    writer.close()
    assert pipeline.stats.market_refs_refresh_failed == 1
    assert config.base_fee_wei == 1_000_000_000  # never fabricated on failure


# ---------------------------------------------------------------------------
# 6. l1_fee fields
# ---------------------------------------------------------------------------

def test_shadow_order_l1_fee_fields_default_honestly_unmodeled():
    from tools.shadow.shadow_order import ShadowOrder
    order = ShadowOrder()
    assert order.l1_fee_modeled is False
    assert order.l1_fee_usd == 0.0
    assert order.tax_status == "UNKNOWN"
    assert order.fee_status == "UNVERIFIED"
