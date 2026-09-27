#!/usr/bin/env python3
"""
tools/test_bsc_radar_scanner.py: zero-network tests for tools/bsc_radar_scanner.py.

Segment/pool-meta fixtures under tools/fixtures/bscradar/ are byte-for-byte copies of
real collector output (see tools/fixtures/bscradar/PROVENANCE.md for exact source
lines). Precision-quoting tests use a hand-built fake client (duck-typed to
BSCAlchemyClient's call_raw contract) instead of a live BSCAlchemyClient -- no test in
this file performs a real HTTP request.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.bsc_radar_scanner import (
    ROOT,
    classify_pools_into_markets,
    compute_liquidity_proxy_usd,
    fee_bps_from_meta,
    filter_by_liquidity_proxy,
    iter_segment_records,
    load_pool_meta,
    load_quote_tokens,
    scan_episodes,
    build_pool_key_bytes,
    build_conclusion,
)
from tools.conftest import requires_solc

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "bscradar"
REAL_QUOTE_TOKENS_CONFIG = ROOT / "config" / "bsc_quote_tokens.toml"

WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
USDT = "0x55d398326f99059ff775485246999027b3197955"
USDC = "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d"
POOL_A_V3 = "0x46ee2c5f2b9de7c6e08ffe3bde8dd88a46d6f568"
POOL_B_V3 = "0xab5ec7b18d3b184ed85bef7f4277f59c673da1f5"
V4_ADDR = "0x28e2ea090877bf75740558f6bfb36a5ffee9e9df"
V2_ADDR = "0x531febfeb9a61d948c384acfbe6dcc51057aea7e"


@pytest.fixture()
def fixture_segments_dir(tmp_path: Path) -> Path:
    """Copies the fixture .sealed segment into an isolated dir so iter_segment_records'
    glob("*.sealed") only ever sees this one real fixture file, not the whole fixtures
    directory (which also holds pool_meta_fixture.json / PROVENANCE.md)."""
    seg_dir = tmp_path / "segments"
    seg_dir.mkdir()
    src = FIXTURES_DIR / "segment_20260924_fixture_seq0001.jsonl.gz.sealed"
    (seg_dir / src.name).write_bytes(src.read_bytes())
    return seg_dir


@pytest.fixture()
def pool_meta_fixture_path() -> Path:
    return FIXTURES_DIR / "pool_meta_fixture.json"


# --------------------------------------------------------------------------------------
# Config / metadata loaders
# --------------------------------------------------------------------------------------

def test_load_quote_tokens_excludes_unfilled_address():
    result = load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)
    assert "FDUSD" in result["skipped_unfilled"]
    assert WBNB in result["by_address"]
    assert USDT in result["by_address"]
    assert result["by_address"][USDT]["is_anchor_usd"] is True


def test_load_pool_meta_filters_to_ok_v2_v3(pool_meta_fixture_path):
    pool_meta = load_pool_meta(pool_meta_fixture_path)
    assert POOL_A_V3 in pool_meta
    assert POOL_B_V3 in pool_meta
    assert V2_ADDR in pool_meta
    # The real NOT_A_PAIR / UNKNOWN entry must be excluded, not silently coerced.
    assert V4_ADDR not in pool_meta


def test_fee_bps_from_meta_converts_1e6_units_to_bps_of_10000(pool_meta_fixture_path):
    pool_meta = load_pool_meta(pool_meta_fixture_path)
    # Real fee=2 (0.0002%) -> feeBps=0.02; real fee=2500 (0.25%) -> feeBps=25.
    assert fee_bps_from_meta(pool_meta[POOL_A_V3]) == pytest.approx(0.02)
    assert fee_bps_from_meta(pool_meta[V2_ADDR]) == pytest.approx(25.0)


# --------------------------------------------------------------------------------------
# Segment reading (real gzip fixture, including truncation tolerance)
# --------------------------------------------------------------------------------------

def test_iter_segment_records_reads_real_fixture(fixture_segments_dir):
    records, report = iter_segment_records(fixture_segments_dir)
    assert report["segment_count"] == 1
    assert report["any_truncated"] is False
    assert len(records) == 5
    record_types = [r["record_type"] for r in records]
    assert record_types == ["header", "log", "log", "log", "log"]


def test_iter_segment_records_tolerates_truncated_gzip(tmp_path):
    seg_dir = tmp_path / "segments"
    seg_dir.mkdir()
    real = FIXTURES_DIR / "segment_20260924_fixture_seq0001.jsonl.gz.sealed"
    raw = real.read_bytes()
    truncated = seg_dir / "segment_truncated.jsonl.gz.sealed"
    truncated.write_bytes(raw[: len(raw) // 2])
    records, report = iter_segment_records(seg_dir)
    assert report["any_truncated"] is True
    assert report["per_segment"][0]["truncated"] is True
    # Must not raise -- reads whatever was parseable before the truncation point.


# --------------------------------------------------------------------------------------
# Market classification (address-based only -- R14-BSCRADAR anti-spoofing requirement:
# quote-token identity must come ONLY from config/bsc_quote_tokens.toml's addresses,
# never derived from a pool's own token symbol string, since fake "WBNB"/"USDT"-labeled
# tokens exist on BSC)
# --------------------------------------------------------------------------------------

def test_classify_pools_uses_address_not_symbol_for_quote_matching(pool_meta_fixture_path):
    pool_meta = load_pool_meta(pool_meta_fixture_path)
    quote_tokens = load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)["by_address"]
    # Inject a decoy pool whose token1_symbol SAYS "USDT" but whose address is NOT the
    # configured USDT address -- classify_pools_into_markets must not be fooled by the
    # symbol string.
    fake_usdt_addr = "0x000000000000000000000000000000deadbeef"
    pool_meta["0xfeedfeedfeedfeedfeedfeedfeedfeedfeedfeed"] = {
        "token0": "0x1111111111111111111111111111111111aaaa",
        "token1": fake_usdt_addr,
        "version": "V2",
        "fee": 2500,
        "pool_status": "OK",
        "token1_symbol": "USDT",  # spoofed label -- must be ignored for pricing
    }
    result = classify_pools_into_markets(pool_meta, quote_tokens)
    assert "0xfeedfeedfeedfeedfeedfeedfeedfeedfeedfeed" not in result["pool_market"]
    assert "0xfeedfeedfeedfeedfeedfeedfeedfeedfeedfeed" in result["skipped_no_quote_token"]


def test_classify_pools_into_markets_real_v3_pair(pool_meta_fixture_path):
    pool_meta = load_pool_meta(pool_meta_fixture_path)
    quote_tokens = load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)["by_address"]
    result = classify_pools_into_markets(pool_meta, quote_tokens)
    assert result["pool_market"][POOL_A_V3]["base"] == USDC
    assert result["pool_market"][POOL_A_V3]["quote"] == USDT
    assert result["pool_market"][POOL_B_V3]["base"] == USDC
    market_key = (USDC, USDT)
    assert market_key in result["comparable_markets"]
    assert set(result["comparable_markets"][market_key]) == {POOL_A_V3, POOL_B_V3}


# --------------------------------------------------------------------------------------
# Episode scan on the REAL two-pool fixture (see PROVENANCE.md: this exact pair/block
# was independently verified against a full run over the real segment set)
# --------------------------------------------------------------------------------------

def test_scan_episodes_detects_real_two_pool_v3_episode(fixture_segments_dir, pool_meta_fixture_path):
    pool_meta = load_pool_meta(pool_meta_fixture_path)
    quote_tokens = load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)["by_address"]
    classification = classify_pools_into_markets(pool_meta, quote_tokens)
    records, _ = iter_segment_records(fixture_segments_dir)

    result = scan_episodes(
        records, classification["pool_market"], classification["comparable_markets"],
        quote_tokens, WBNB, USDT, max_freshness_blocks=50,
        pool_meta_all_addrs=set(pool_meta.keys()) | {V4_ADDR},
    )
    episodes = result["episodes"]
    assert len(episodes) == 1
    ep = episodes[0]
    assert {ep["pool_a"], ep["pool_b"]} == {POOL_A_V3, POOL_B_V3}
    assert ep["hurdle_bps"] == pytest.approx(0.07)  # fee 2/100 + fee 5/100
    assert ep["peak_excess_bps"] == pytest.approx(0.00031241503333549747, rel=1e-6)
    assert ep["first_block"] == 123718452
    assert ep["last_block"] == 123718452

    # V4 event must be counted, never priced/guessed.
    assert result["v4_poolid_unresolved_count"] == 1
    assert result["v4_swap_events_seen"] == 1


def test_scan_episodes_pool_metadata_missing_count(fixture_segments_dir, pool_meta_fixture_path):
    # Build classification WITHOUT the V2 pool's metadata at all (as if the pool-meta
    # file genuinely never covered it -- the real R14-BSCMETA2 finding this task must
    # report on). pool_meta_all_addrs is consistently missing it too, matching how the
    # real caller derives it (from the SAME pool_meta file's own key set).
    pool_meta_full = load_pool_meta(pool_meta_fixture_path)
    pool_meta_without_v2 = {k: v for k, v in pool_meta_full.items() if k != V2_ADDR}
    quote_tokens = load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)["by_address"]
    classification = classify_pools_into_markets(pool_meta_without_v2, quote_tokens)
    records, _ = iter_segment_records(fixture_segments_dir)

    result = scan_episodes(
        records, classification["pool_market"], classification["comparable_markets"],
        quote_tokens, WBNB, USDT, max_freshness_blocks=50,
        pool_meta_all_addrs=set(pool_meta_without_v2.keys()),
    )
    # The V2 pool's real swap log now has no metadata entry anywhere -> broken chain.
    assert result["pool_metadata_missing_count"] == 1
    assert result["classified_no_market_count"] == 0


def test_scan_episodes_classified_no_market_count(fixture_segments_dir, pool_meta_fixture_path):
    # The V2 pool IS present in pool_meta (real OK/V2 entry) but classify_pools_into_markets
    # excludes it because neither of its tokens (USDT, AAST) is a configured quote token
    # in THIS test's quote_tokens set -- an entirely different cause from "missing
    # metadata", and scan_episodes must count it separately.
    pool_meta_full = load_pool_meta(pool_meta_fixture_path)
    quote_tokens_without_usdt = {
        a: v for a, v in load_quote_tokens(REAL_QUOTE_TOKENS_CONFIG)["by_address"].items() if a != USDT
    }
    classification = classify_pools_into_markets(pool_meta_full, quote_tokens_without_usdt)
    assert V2_ADDR not in classification["pool_market"]  # excluded: no quote token on either side
    records, _ = iter_segment_records(fixture_segments_dir)

    result = scan_episodes(
        records, classification["pool_market"], classification["comparable_markets"],
        quote_tokens_without_usdt, WBNB, None, max_freshness_blocks=50,
        pool_meta_all_addrs=set(pool_meta_full.keys()),
    )
    assert result["pool_metadata_missing_count"] == 0
    assert result["classified_no_market_count"] == 1


# --------------------------------------------------------------------------------------
# Liquidity proxy filter -- DEGENERATE / unpriceable handling
# --------------------------------------------------------------------------------------

def test_compute_liquidity_proxy_usd_returns_none_when_unpriceable():
    pool_market = {"p1": {"quote": "0xnotconfigured", "base": "0xbase"}}
    val = compute_liquidity_proxy_usd("p1", pool_market, {"p1": 10**18}, {}, WBNB, None)
    assert val is None  # never silently 0 -- "could not price" != "measured zero"


def test_filter_by_liquidity_proxy_separates_unpriceable_from_below_threshold():
    episodes = [
        {"pool_a": "p1", "pool_b": "p2"},  # both unpriceable (no quote_tokens entries)
    ]
    pool_market = {
        "p1": {"quote": USDT, "base": "0xbase1"},
        "p2": {"quote": USDT, "base": "0xbase2"},
    }
    quote_tokens = {}  # USDT missing entirely -> unpriceable, not "zero liquidity"
    kept, report = filter_by_liquidity_proxy(episodes, pool_market, {}, quote_tokens, WBNB, None, 200.0)
    assert kept == []
    assert report["excluded_unpriceable_count"] == 1
    assert report["excluded_below_threshold_count"] == 0


# --------------------------------------------------------------------------------------
# Pool key encoding (V3 -> empty bytes -> quoteV3; V2 -> 32-byte feeBps -> quoteV2)
# --------------------------------------------------------------------------------------

def test_build_pool_key_bytes_v3_is_empty():
    assert build_pool_key_bytes("V3", 5.0) == b""


def test_build_pool_key_bytes_v2_encodes_fee_bps_as_uint24():
    key = build_pool_key_bytes("V2", 25.0)
    assert len(key) == 32
    assert int.from_bytes(key, "big") == 25


def test_build_pool_key_bytes_rejects_unknown_version():
    with pytest.raises(ValueError):
        build_pool_key_bytes("V4", 5.0)


# --------------------------------------------------------------------------------------
# Conclusion assembly (anti-fabrication rules 1-3)
# --------------------------------------------------------------------------------------

def test_build_conclusion_is_assembled_from_variables_not_fixed_text():
    stats_a = {"quoted_count": 100, "net_positive_count": 40, "net_profits_usd": [1.0] * 40 + [-1.0] * 60,
               "v2_transfer_tax_excluded_count": 3, "v2_tax_probe_failed_count": 1, "quoter_revert_count": 2}
    stats_b = {"quoted_count": 100, "net_positive_count": 90, "net_profits_usd": [1.0] * 90 + [-1.0] * 10,
               "v2_transfer_tax_excluded_count": 3, "v2_tax_probe_failed_count": 1, "quoter_revert_count": 2}
    text_a = build_conclusion(stats_a, {})
    text_b = build_conclusion(stats_b, {})
    assert "net_positive_count=40" in text_a
    assert "net_positive_count=90" in text_b
    assert text_a != text_b  # the sentence must actually change when the numbers do


def test_build_conclusion_flags_degenerate_small_n():
    stats = {"quoted_count": 5, "net_positive_count": 5, "net_profits_usd": [1.0] * 5,
             "v2_transfer_tax_excluded_count": 0, "v2_tax_probe_failed_count": 0, "quoter_revert_count": 0}
    text = build_conclusion(stats, {})
    assert "DEGENERATE=true" in text


def test_build_conclusion_handles_zero_quoted_without_division_by_zero():
    stats = {"quoted_count": 0, "net_positive_count": 0, "net_profits_usd": [],
             "v2_transfer_tax_excluded_count": 0, "v2_tax_probe_failed_count": 0, "quoter_revert_count": 0}
    text = build_conclusion(stats, {})
    assert "net_positive_rate=N/A" in text


# --------------------------------------------------------------------------------------
# execute_precision_quotes_bsc: full money-path test against a hand-built fake client
# (duck-typed to BSCAlchemyClient's call_raw/eth_call/get_block_by_number contract).
# No network. Protocol encoding (probeTransfer selector 0xd48dba97, balanceOf selector
# 0x70a08231, getReserves() selector) mirrors the REAL selectors used by
# tools/r13h4_exec_sim.py and tools/v2_quote_adapter.py -- imported, not reinvented.
# --------------------------------------------------------------------------------------

from tools.v2_quote_adapter import SELECTOR_GET_RESERVES
from tools.bsc_radar_scanner import execute_precision_quotes_bsc, STATE_OVERRIDE_ADDR


def _u256(v: int) -> str:
    return (v & (2**256 - 1)).to_bytes(32, "big").hex()


def _i256(v: int) -> str:
    return (v % (2**256)).to_bytes(32, "big").hex()


class FakeBscClient:
    """Duck-typed stand-in for BSCAlchemyClient. Answers exactly the RPC shapes
    execute_precision_quotes_bsc / probe_storage_slot / test_transfer_tax issue,
    with no real network access."""

    def __init__(self, block_info, canned_quote_result=None, quote_fails=False,
                 tax_bps_by_token=None, reserves_result=None):
        self.block_info = block_info
        self.canned_quote_result = canned_quote_result
        self.quote_fails = quote_fails
        self.tax_bps_by_token = tax_bps_by_token or {}
        self.reserves_result = reserves_result
        self.run_cu_used = 0
        self.calls: List[Any] = []

    def get_block_by_number(self, b_num):
        return self.block_info.get(b_num)

    def eth_call(self, to_addr, data_hex, block_ref, state_override=None):
        params = [{"to": to_addr.lower(), "data": data_hex}, block_ref]
        if state_override is not None:
            params.append(state_override)
        return self.call_raw("eth_call", params)

    def call_raw(self, method, params):
        self.calls.append((method, params))
        if method != "eth_call":
            return {"ok": False, "result": None, "error": "unsupported method in fake"}
        to = params[0]["to"].lower()
        data = params[0]["data"]
        override = params[2] if len(params) > 2 else {}

        if data.startswith("0x70a08231"):  # balanceOf(address) -- probe_storage_slot
            token_override = override.get(to, {}).get("stateDiff", {})
            if token_override:
                raw_val = list(token_override.values())[0]
                return {"ok": True, "result": raw_val}
            return {"ok": True, "result": "0x" + "0" * 64}

        if data.startswith("0xd48dba97"):  # probeTransfer(address,address,uint256)
            token_addr = "0x" + data[10:74][-40:]
            amount = int(data[138:202], 16)
            tax_bps = self.tax_bps_by_token.get(token_addr.lower(), 0)
            sent = amount
            received = amount * (10000 - tax_bps) // 10000
            return {"ok": True, "result": "0x" + _u256(sent) + _u256(received)}

        if data.startswith(SELECTOR_GET_RESERVES):
            return {"ok": True, "result": self.reserves_result}

        if to == STATE_OVERRIDE_ADDR.lower():
            if self.quote_fails:
                return {"ok": False, "result": None, "error": "execution reverted"}
            return {"ok": True, "result": self.canned_quote_result}

        return {"ok": False, "result": None, "error": f"unhandled fake call: {data[:10]}"}


def _make_block(block_hash: str, base_fee_wei: int, gas_used_total: int, tx_count: int) -> Dict[str, Any]:
    return {
        "hash": block_hash,
        "baseFeePerGas": hex(base_fee_wei),
        "gasUsed": hex(gas_used_total),
        "transactions": ["0x" + f"{i:064x}" for i in range(tx_count)],
    }


def _make_canned_roundtrip_result(size: int, direction: int, leg1_out: int, leg2_out: int,
                                   gross_profit: int, model_a: int, model_b: int) -> str:
    return (
        "0x" + _u256(size) + _u256(direction) + _u256(leg1_out) + _u256(leg2_out)
        + _i256(gross_profit) + _u256(model_a) + _u256(model_b)
    )


ANCHOR_POOL = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
BASE_TAX_TOKEN = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def _base_pool_market():
    return {
        POOL_A_V3: {"base": USDC, "quote": USDT, "version": "V3", "fee_bps": 0.02,
                    "token0": USDT, "token1": USDC},
        POOL_B_V3: {"base": USDC, "quote": USDT, "version": "V3", "fee_bps": 0.05,
                    "token0": USDT, "token1": USDC},
        ANCHOR_POOL: {"base": USDT, "quote": WBNB, "version": "V2", "fee_bps": 25.0,
                      "token0": WBNB, "token1": USDT},
    }


def _base_quote_tokens():
    return {
        USDT: {"symbol": "USDT", "decimals": 18, "is_anchor_usd": True, "price_usd": 1.0},
        WBNB: {"symbol": "WBNB", "decimals": 18, "is_anchor_usd": False, "price_usd": None},
    }


@requires_solc
def test_execute_precision_quotes_bsc_net_positive_v3_v3():
    pool_market = _base_pool_market()
    quote_tokens = _base_quote_tokens()
    ep = {
        "episode_id": "ep1", "pool_a": POOL_A_V3, "pool_b": POOL_B_V3,
        "base_token": USDC, "quote_token": USDT, "open_block": 100,
    }
    # 1000 WBNB / 700,000 USDT reserves -> WBNB/USD = 700.0
    reserves_hex = "0x" + _u256(1000 * 10**18) + _u256(700_000 * 10**18)
    canned = _make_canned_roundtrip_result(
        size=300 * 10**18, direction=1, leg1_out=1, leg2_out=1,
        gross_profit=5 * 10**18, model_a=1, model_b=1,
    )
    block_info = {100: _make_block("0xblockhash1", base_fee_wei=10**9, gas_used_total=40_000_000, tx_count=100)}
    client = FakeBscClient(block_info, canned_quote_result=canned, reserves_result=reserves_hex)

    results, stats = execute_precision_quotes_bsc(
        client, [ep], pool_market, quote_tokens, WBNB, USDT, [25.0, 100.0, 300.0, 1000.0],
    )
    assert stats["quoted_count"] == 1
    assert stats["net_positive_count"] == 1
    res = results[0]
    assert res["status"] == "QUOTED"
    assert res["gross_profit_usd"] == pytest.approx(5.0)
    # gas: 400,000 avg gas/tx * 1 gwei = 0.0004 BNB * $700 = $0.28
    assert res["gas_cost_usd"] == pytest.approx(0.28, abs=1e-9)
    assert res["net_profit_usd"] == pytest.approx(5.0 - 0.28, abs=1e-9)


@requires_solc
def test_execute_precision_quotes_bsc_quoter_revert():
    pool_market = _base_pool_market()
    quote_tokens = _base_quote_tokens()
    ep = {
        "episode_id": "ep2", "pool_a": POOL_A_V3, "pool_b": POOL_B_V3,
        "base_token": USDC, "quote_token": USDT, "open_block": 100,
    }
    reserves_hex = "0x" + _u256(1000 * 10**18) + _u256(700_000 * 10**18)
    block_info = {100: _make_block("0xblockhash1", base_fee_wei=10**9, gas_used_total=40_000_000, tx_count=100)}
    client = FakeBscClient(block_info, quote_fails=True, reserves_result=reserves_hex)

    results, stats = execute_precision_quotes_bsc(
        client, [ep], pool_market, quote_tokens, WBNB, USDT, [25.0, 100.0, 300.0, 1000.0],
    )
    assert stats["quoter_revert_count"] == 1
    assert results[0]["status"] == "QUOTER_REVERT"


@requires_solc
def test_execute_precision_quotes_bsc_v2_transfer_tax_excludes_candidate():
    pool_market = _base_pool_market()
    # Add a V2 leg whose token0 (the taxed token, playing the role of base_token) charges
    # a real 5% transfer tax -- must be excluded, never silently quoted.
    v2_pool = "0xcccccccccccccccccccccccccccccccccccccccc"
    pool_market[v2_pool] = {"base": BASE_TAX_TOKEN, "quote": USDT, "version": "V2",
                             "fee_bps": 25.0, "token0": BASE_TAX_TOKEN, "token1": USDT}
    quote_tokens = _base_quote_tokens()
    ep = {
        "episode_id": "ep3", "pool_a": v2_pool, "pool_b": POOL_A_V3,
        "base_token": BASE_TAX_TOKEN, "quote_token": USDT, "open_block": 100,
    }
    block_info = {100: _make_block("0xblockhash1", base_fee_wei=10**9, gas_used_total=40_000_000, tx_count=100)}
    client = FakeBscClient(block_info, tax_bps_by_token={BASE_TAX_TOKEN: 500})  # 5% tax

    results, stats = execute_precision_quotes_bsc(
        client, [ep], pool_market, quote_tokens, WBNB, USDT, [25.0, 100.0, 300.0, 1000.0],
    )
    assert stats["v2_transfer_tax_excluded_count"] == 1
    assert results[0]["status"] == "UNSUPPORTED_TRANSFER_TAX"
    assert stats["quoted_count"] == 0


@requires_solc
def test_execute_precision_quotes_bsc_block_unavailable():
    pool_market = _base_pool_market()
    quote_tokens = _base_quote_tokens()
    ep = {
        "episode_id": "ep4", "pool_a": POOL_A_V3, "pool_b": POOL_B_V3,
        "base_token": USDC, "quote_token": USDT, "open_block": 999,
    }
    client = FakeBscClient(block_info={})  # no block 999 -> BLOCK_UNAVAILABLE
    results, stats = execute_precision_quotes_bsc(
        client, [ep], pool_market, quote_tokens, WBNB, USDT, [25.0, 100.0, 300.0, 1000.0],
    )
    assert stats["block_unavailable_count"] == 1
    assert results[0]["status"] == "BLOCK_UNAVAILABLE"


# --------------------------------------------------------------------------------------
# R14-BSCSIZE: amount grid is USD notional, converted to quote-token raw units PER
# EPISODE via quote_usd_price -- never treated as already being in quote-token units.
# --------------------------------------------------------------------------------------

from tools.bsc_radar_scanner import usd_grid_to_raw_amounts


def test_usd_grid_to_raw_amounts_wbnb_price_hand_computed():
    # At WBNB/USD = 700.0, $25 USD = 25/700 WBNB = 0.035714285714... WBNB (18 decimals).
    grid = [25.0, 100.0, 300.0, 1000.0]
    price = 700.0
    raw = usd_grid_to_raw_amounts(grid, price, 18)
    expected = [round((usd / price) * 10**18) for usd in grid]
    assert raw == expected
    # Sanity: $25 at $700/WBNB must be far below 1 WBNB (~0.0357 WBNB), not 25 WBNB --
    # this is exactly the defect being fixed (the old code would have produced 25*1e18).
    assert raw[0] == pytest.approx(0.03571428571428571 * 10**18, rel=1e-9)
    assert raw[0] < 10**18  # less than 1 WBNB, not 25 WBNB


def test_usd_grid_to_raw_amounts_usdt_price_is_unchanged_identity():
    # At quote_usd_price=1.0 (a stablecoin), USD amounts ARE quote-token units --
    # the pre-fix behavior for USDT/USDC episodes was already correct by coincidence,
    # and must stay correct after the fix.
    grid = [25.0, 100.0, 300.0, 1000.0, 3000.0]
    raw = usd_grid_to_raw_amounts(grid, 1.0, 18)
    assert raw == [int(usd * 10**18) for usd in grid]


@requires_solc
def test_execute_precision_quotes_bsc_wbnb_episode_sends_usd_converted_amounts():
    """Full integration check: for a WBNB-quoted episode, the calldata actually sent to
    the quoter must carry amounts computed from the USD grid divided by the real
    WBNB/USD price fetched from the anchor pool at that block -- not the raw USD figures
    themselves reinterpreted as WBNB wei (the actual defect the main reviewer found)."""
    pool_market = _base_pool_market()
    other_token = "0xdddddddddddddddddddddddddddddddddddddddd"
    wbnb_pool_a = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    wbnb_pool_b = "0xffffffffffffffffffffffffffffffffffffffff"
    pool_market[wbnb_pool_a] = {"base": other_token, "quote": WBNB, "version": "V3",
                                 "fee_bps": 5.0, "token0": WBNB, "token1": other_token}
    pool_market[wbnb_pool_b] = {"base": other_token, "quote": WBNB, "version": "V3",
                                 "fee_bps": 30.0, "token0": WBNB, "token1": other_token}
    quote_tokens = _base_quote_tokens()
    ep = {
        "episode_id": "ep-wbnb", "pool_a": wbnb_pool_a, "pool_b": wbnb_pool_b,
        "base_token": other_token, "quote_token": WBNB, "open_block": 100,
    }
    # 1000 WBNB / 700,000 USDT reserves -> WBNB/USD = 700.0 (same anchor pool as elsewhere).
    reserves_hex = "0x" + _u256(1000 * 10**18) + _u256(700_000 * 10**18)
    canned = _make_canned_roundtrip_result(
        size=1, direction=1, leg1_out=1, leg2_out=1, gross_profit=0, model_a=1, model_b=1,
    )
    block_info = {100: _make_block("0xblockhash1", base_fee_wei=10**9, gas_used_total=40_000_000, tx_count=100)}
    client = FakeBscClient(block_info, canned_quote_result=canned, reserves_result=reserves_hex)

    amount_grid_usd = [25.0, 100.0]
    execute_precision_quotes_bsc(
        client, [ep], pool_market, quote_tokens, WBNB, USDT, amount_grid_usd,
    )

    expected_raw = usd_grid_to_raw_amounts(amount_grid_usd, 700.0, 18)
    quoter_calls = [c for c in client.calls if c[1][0]["to"] == STATE_OVERRIDE_ADDR.lower()]
    assert len(quoter_calls) == 1
    calldata = quoter_calls[0][1][0]["data"]
    for raw_amt in expected_raw:
        assert _u256(raw_amt) in calldata, f"expected raw amount {raw_amt} not found in quoter calldata"
    # The OLD (buggy) interpretation would have sent 25*1e18 / 100*1e18 WBNB wei directly
    # -- assert those do NOT appear, i.e. the fix actually changed the wire bytes.
    buggy_raw = [int(usd * 10**18) for usd in amount_grid_usd]
    for bad_amt in buggy_raw:
        assert _u256(bad_amt) not in calldata


def test_amount_grid_usd_change_rejects_resume_via_fingerprint():
    from tools.bsc_radar_scanner import compute_sampling_fingerprint
    episodes = [{"episode_id": "e1", "peak_excess_bps": 10.0}]
    base_kwargs = dict(tail_count=1, body_strata_count=0, samples_per_stratum=0,
                        random_seed=42, max_freshness_blocks=50, max_excess_bps=50000.0)
    fp_old = compute_sampling_fingerprint(
        episodes, quote_params={"amount_grid_usd": [25.0, 100.0, 300.0, 1000.0]}, **base_kwargs,
    )
    fp_new = compute_sampling_fingerprint(
        episodes, quote_params={"amount_grid_usd": [25.0, 100.0, 300.0, 1000.0, 3000.0]}, **base_kwargs,
    )
    assert fp_old != fp_new
    assert fp_old["quote_params"] != fp_new["quote_params"]


def test_amount_grid_usd_change_rejects_resume_end_to_end(tmp_path):
    from tools.bsc_radar_scanner import (
        write_sampling_meta, validate_resume_consistency, compute_sampling_fingerprint,
    )
    from tools.radar_full_scanner import ResumeMismatchError as _RME

    episodes = [{"episode_id": "e1", "peak_excess_bps": 10.0}]
    base_kwargs = dict(tail_count=1, body_strata_count=0, samples_per_stratum=0,
                        random_seed=42, max_freshness_blocks=50, max_excess_bps=50000.0)
    checkpoint_path = tmp_path / "run.partial.jsonl"
    prior_fp = compute_sampling_fingerprint(
        episodes, quote_params={"amount_grid_usd": [25.0, 100.0, 300.0, 1000.0]}, **base_kwargs,
    )
    write_sampling_meta(checkpoint_path, prior_fp)

    current_fp_same_grid = compute_sampling_fingerprint(
        episodes, quote_params={"amount_grid_usd": [25.0, 100.0, 300.0, 1000.0]}, **base_kwargs,
    )
    validate_resume_consistency(checkpoint_path, current_fp_same_grid)  # must not raise

    current_fp_new_grid = compute_sampling_fingerprint(
        episodes, quote_params={"amount_grid_usd": [25.0, 100.0, 300.0, 1000.0, 3000.0]}, **base_kwargs,
    )
    with pytest.raises(_RME):
        validate_resume_consistency(checkpoint_path, current_fp_new_grid)
