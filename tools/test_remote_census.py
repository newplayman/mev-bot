#!/usr/bin/env python3
"""
tools/test_remote_census.py: hermetic tests for Remote Census (R20-RCENSUS fix2).

Everything is offline.  Fixtures model the REAL capture shape: one eth_getLogs record per request window
(params_summary "[fromBlock=0x.., toBlock=0x..]"), sparse block numbers (blocks without a Swap emit no
log), overlapping runs, V2 Swap-only capture.  Covers REVIEW_CN.txt W1-W15 and REVIEW_ROUND2_CN.txt W20-W30
as positive assertions, plus the mutation-killing cases listed in the fix2 hand-off.
"""

from __future__ import annotations

import gzip
import json
import math
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import pytest

from tools.remote_census import (
    ALL_SEGMENTS,
    RAWGAP_SEGMENT,
    UNISWAP_V3_FACTORY,
    MAINSTREAM_WETH,
    MAINSTREAM_USDG,
    CoverageSet,
    classify_episode,
    classify_single_leg,
    compute_percentile,
    estimate_trade_and_profit,
    estimate_triangle_upper_bound,
    extract_closer_info_from_tx,
    get_current_rss_mb,
    is_stock_market_hours,
    load_tax_status_from_file,
    load_tax_tokens_from_file,
    percentile_from_counter,
    solve_v2_optimal_profit,
    RemoteCensusScanner,
)
from tools.radar_full_scanner import WETH_ADDR, USDG_ADDR

V3SW = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
V4SW = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V2SW = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V2SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
S0 = 2**96
COMP = "0x2b833798b5f8988583bd3aff2aa1a88cbe9206bf"
PA = "0x" + "aa" * 20
PB = "0x" + "bb" * 20
PC = "0x" + "cc" * 20
PD = "0x" + "dd" * 20
X_TOK = "0x" + "77" * 20  # sorts above WETH and USDG
LOW_TOK = "0x" + "0f" * 20  # sorts below WETH and USDG


def w(x: int) -> str:
    return (x & ((1 << 256) - 1)).to_bytes(32, "big").hex()


def topic_addr(a: str) -> str:
    return "0x" + "0" * 24 + a[2:].lower()


def sq(price: float) -> int:
    return int(math.sqrt(price) * S0)


def v3_log(pool: str, blk: int, tx: str, sqrtp: int, liq: int = 10**18, sender: str = "0x" + "a1" * 20,
           recip: str = "0x" + "b2" * 20, idx: int = 0, ts: int = 0) -> Dict[str, Any]:
    d = {
        "address": pool,
        "blockNumber": hex(blk),
        "transactionHash": tx,
        "logIndex": hex(idx),
        "topics": [V3SW, topic_addr(sender), topic_addr(recip)],
        "data": "0x" + w(0) + w(0) + w(sqrtp) + w(liq) + w(0),
    }
    if ts:
        d["blockTimestamp"] = hex(ts)
    return d


def v4_log(pid: str, blk: int, tx: str, sqrtp: int, liq: int = 10**18, fee_pips: int = 500, idx: int = 0) -> Dict[str, Any]:
    return {
        "address": "0x" + "44" * 20,
        "blockNumber": hex(blk),
        "transactionHash": tx,
        "logIndex": hex(idx),
        "topics": [V4SW, pid, topic_addr("0x" + "c3" * 20)],
        "data": "0x" + w(0) + w(0) + w(sqrtp) + w(liq) + w(0) + w(fee_pips),
    }


def v2_swap_log(pool: str, blk: int, tx: str, a0in: int, a1in: int, a0out: int, a1out: int, idx: int = 0) -> Dict[str, Any]:
    return {
        "address": pool, "blockNumber": hex(blk), "transactionHash": tx, "logIndex": hex(idx),
        "topics": [V2SW, topic_addr("0x" + "a1" * 20), topic_addr("0x" + "b2" * 20)],
        "data": "0x" + w(a0in) + w(a1in) + w(a0out) + w(a1out),
    }


def v2_sync_log(pool: str, blk: int, r0: int, r1: int, tx: str, idx: int = 0) -> Dict[str, Any]:
    return {
        "address": pool, "blockNumber": hex(blk), "transactionHash": tx, "logIndex": hex(idx),
        "topics": [V2SYNC], "data": "0x" + w(r0) + w(r1),
    }


def rec(utc: str, logs: List[Dict[str, Any]], lo: Optional[int] = None, hi: Optional[int] = None) -> Dict[str, Any]:
    """One eth_getLogs response for the request window [lo, hi] (default: span of the returned logs)."""
    blocks = [int(lg["blockNumber"], 16) for lg in logs]
    lo = (min(blocks) if blocks else 0) if lo is None else lo
    hi = (max(blocks) if blocks else 0) if hi is None else hi
    ordered = sorted(logs, key=lambda lg: (int(lg["blockNumber"], 16), int(lg["logIndex"], 16)))
    return {
        "received_utc": utc,
        "method": "eth_getLogs",
        "params_summary": f"[fromBlock={hex(lo)}, toBlock={hex(hi)}]",
        "payload_json": {"result": ordered},
    }


def v3pool(tok0: str, tok1: str, fee: int = 500, factory: str = UNISWAP_V3_FACTORY, venue: str = "uniswap_v3") -> Dict[str, Any]:
    return {"token0": tok0, "token1": tok1, "fee": fee, "factory": factory, "is_v3": True, "venue": venue, "status": "RESOLVED"}


def v2pool(tok0: str, tok1: str, factory: str, fee: int = 0) -> Dict[str, Any]:
    return {"token0": tok0, "token1": tok1, "fee": fee, "factory": factory, "is_v3": False, "venue": "other_v2_factory_" + factory[:10], "status": "RESOLVED"}


def v4pool(fee: int, hooks: str = "0x" + "00" * 20, tok0: str = WETH_ADDR, tok1: str = USDG_ADDR) -> Dict[str, Any]:
    return {"token0": tok0, "token1": tok1, "fee": fee, "hooks": hooks, "venue": "uniswap_v4", "is_v4": True, "status": "RESOLVED"}


def run_census_test(tmp_path: Path, pools: Dict[str, Any], records: Union[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]],
                    name: str = "t", **kw: Any) -> Tuple[RemoteCensusScanner, Dict[str, Any], List[Dict[str, Any]], str]:
    runs = records if isinstance(records, dict) else {"run_01": records}
    root = tmp_path / ("raw_" + name)
    for run_name, recs in runs.items():
        d = root / run_name
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "segment_000000.jsonl", "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
    regp = tmp_path / ("reg_" + name + ".json")
    regp.write_text(json.dumps({"pools": pools}))
    out = tmp_path / ("out_" + name)
    sc = RemoteCensusScanner(regp, root, out, **kw)
    summ = sc.run_census()
    eps = [json.loads(line) for line in gzip.open(out / "episodes.jsonl.gz", "rt")]
    rep = (out / "REPORT_CN.md").read_text()
    return sc, summ, eps, rep


UTC = "2026-09-23T12:00:00Z"
POOLS_AB = {PA: v3pool(WETH_ADDR, USDG_ADDR, 500), PB: v3pool(WETH_ADDR, USDG_ADDR, 500)}


def seed(blk: int = 90) -> List[Dict[str, Any]]:
    """Both pools observed at the same price one block range before any spread (not left-censored)."""
    return [v3_log(PA, blk, f"0xs{blk}a", sq(1.0)), v3_log(PB, blk, f"0xs{blk}b", sq(1.0), idx=1)]


# ===========================================================================
# Unit tests
# ===========================================================================

def test_percentile_computation():
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert compute_percentile(vals, 50) == 30.0
    assert compute_percentile(vals, 90) == 46.0
    assert compute_percentile([], 50) is None
    assert compute_percentile([42.0], 50) == 42.0
    # histogram version is identical to the list version
    hist = {1: 3, 4: 2, 10: 1}
    flat = [1, 1, 1, 4, 4, 10]
    for q in (0, 25, 50, 90, 100):
        assert percentile_from_counter(hist, q) == compute_percentile(flat, q)
    assert percentile_from_counter({}, 50) is None


def test_stock_token_market_hours():
    assert is_stock_market_hours(datetime(2026, 9, 23, 14, 30, tzinfo=timezone.utc)) is True   # Wed 10:30 EDT
    assert is_stock_market_hours(datetime(2026, 9, 23, 21, 0, tzinfo=timezone.utc)) is False   # 17:00 EDT
    assert is_stock_market_hours(datetime(2026, 9, 26, 14, 30, tzinfo=timezone.utc)) is False  # Saturday
    assert is_stock_market_hours(datetime(2026, 9, 27, 14, 30, tzinfo=timezone.utc)) is False  # Sunday
    # DST: 09:30 EST in January is 14:30 UTC, in July 09:30 EDT is 13:30 UTC
    assert is_stock_market_hours(datetime(2026, 1, 14, 14, 29, tzinfo=timezone.utc)) is False
    assert is_stock_market_hours(datetime(2026, 1, 14, 14, 30, tzinfo=timezone.utc)) is True
    assert is_stock_market_hours(datetime(2026, 7, 15, 13, 29, tzinfo=timezone.utc)) is False
    assert is_stock_market_hours(datetime(2026, 7, 15, 13, 30, tzinfo=timezone.utc)) is True
    # close 16:00 ET exclusive
    assert is_stock_market_hours(datetime(2026, 9, 23, 19, 59, tzinfo=timezone.utc)) is True
    assert is_stock_market_hours(datetime(2026, 9, 23, 20, 0, tzinfo=timezone.utc)) is False


def test_coverage_set_merge_and_holes():
    c = CoverageSet()
    c.add(100, 200)
    c.add(201, 300)       # adjacent -> merged
    c.add(500, 600)
    c.add(150, 160)       # contained
    assert (c.starts, c.ends) == ([100, 500], [300, 600])
    assert c.holes(100, 600) == [(301, 499)]
    assert c.holes(50, 650) == [(50, 99), (301, 499), (601, 650)]
    c.add(300, 499)
    assert c.holes(100, 600) == [] and (c.starts, c.ends) == ([100], [600])   # right-adjacent interval merged too
    c.prune_through(250)
    assert c.starts[0] == 251


def test_classification_stock_token_priority_and_hours():
    stock_tok = "0x" + "11" * 20
    pool_meta = {
        "0xp1": {"venue": "uniswap_v3", "token0": stock_tok, "token1": MAINSTREAM_USDG},
        "0xp2": {"venue": "uniswap_v2", "token0": stock_tok, "token1": MAINSTREAM_USDG},
    }
    base = {"tokens": [stock_tok, MAINSTREAM_USDG], "pool_a": "0xp1", "pool_b": "0xp2"}
    # STOCK takes priority over TAX; block time wins over received_utc
    ep_m = dict(base, open_utc="2026-09-23T22:00:00Z", open_block_time="2026-09-23T14:30:00+00:00")
    assert classify_episode(ep_m, pool_meta, {stock_tok}, {stock_tok}) == "STOCK_TOKEN_MARKET_HOURS"
    ep_o = dict(base, open_utc="2026-09-23T14:30:00Z", open_block_time="2026-09-23T22:00:00+00:00")
    assert classify_episode(ep_o, pool_meta, {stock_tok}, set()) == "STOCK_TOKEN_OFF_HOURS"
    ep_f = dict(base, open_utc="2026-09-23T14:30:00Z")  # fallback to received_utc
    assert classify_episode(ep_f, pool_meta, {stock_tok}, set()) == "STOCK_TOKEN_MARKET_HOURS"


def test_classification_tax_and_tax_unknown_priority():
    t_tax, t_unk = "0x" + "22" * 20, "0x" + "33" * 20
    meta = {"0xp1": v3pool(t_tax, MAINSTREAM_USDG), "0xp2": v3pool(t_tax, MAINSTREAM_USDG)}
    ep = {"tokens": [t_tax, MAINSTREAM_USDG], "pool_a": "0xp1", "pool_b": "0xp2", "open_utc": UTC}
    assert classify_episode(ep, meta, set(), {t_tax}, {t_unk}) == "TAX_TOKEN"
    ep_u = {"tokens": [t_unk, MAINSTREAM_USDG], "pool_a": "0xp1", "pool_b": "0xp2", "open_utc": UTC}
    assert classify_episode(ep_u, meta, set(), {t_tax}, {t_unk}) == "TAX_UNKNOWN"
    assert classify_episode(ep_u, meta, set(), {t_tax}, None) != "TAX_UNKNOWN"


def test_tax_cache_loader_statuses_and_fail_closed(tmp_path: Path):
    tax_tok, failed_tok, clean_tok, mixed_tok = ("0x" + c * 20 for c in ("22", "33", "44", "55"))
    cache = tmp_path / "tax_cache.json"
    cache.write_text(json.dumps({
        "tax_results": {
            f"{tax_tok}|V3_POOL|0xabc": {"status": "SUCCESS", "deficit_bps": 50.0},
            f"{failed_tok}|V3_POOL|0xabc": {"status": "TAX_PROBE_FAILED", "deficit_bps": None},
            f"{clean_tok}|V3_POOL|0xabc": {"status": "SUCCESS", "deficit_bps": 0.5},
            f"{mixed_tok}|V3_POOL|0xabc": {"status": "TAX_PROBE_FAILED", "deficit_bps": None},
            f"{mixed_tok}|EOA|0xdef": {"status": "SUCCESS", "deficit_bps": 0.0},
        }
    }))
    st = load_tax_status_from_file(cache)
    assert st["tax"] == {tax_tok}
    assert st["unknown"] == {failed_tok}   # TAX_PROBE_FAILED never counted as tax
    assert st["clean"] == {clean_tok, mixed_tok}
    assert load_tax_tokens_from_file(cache) == {tax_tok}
    assert load_tax_tokens_from_file(None) == set()

    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ValueError):
        load_tax_status_from_file(bad)
    arr = tmp_path / "arr.json"
    arr.write_text("[1,2]")
    with pytest.raises(ValueError):
        load_tax_status_from_file(arr)
    badres = tmp_path / "badres.json"
    badres.write_text(json.dumps({"tax_results": [1]}))
    with pytest.raises(ValueError):
        load_tax_status_from_file(badres)
    with pytest.raises(FileNotFoundError):
        load_tax_status_from_file(tmp_path / "missing.json")
    # the scanner refuses to start with a corrupt cache (W14)
    regp = tmp_path / "reg.json"
    regp.write_text(json.dumps({"pools": POOLS_AB}))
    with pytest.raises(ValueError):
        RemoteCensusScanner(regp, tmp_path, tmp_path / "o", tax_cache_file=bad)


def test_classification_v4_dynamic_fee_precedence_over_hooks():
    both = {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x11", "fee": 0x800064}
    hooks = {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x11", "fee": 100}
    plain = {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x00", "fee": 100}
    main = {MAINSTREAM_WETH, MAINSTREAM_USDG}
    assert classify_single_leg(both, main)[1] == "V4_DYNAMIC_FEE"
    assert classify_single_leg(hooks, main)[1] == "V4_HOOKS"
    assert classify_single_leg(plain, main)[1] == "V4_PLAIN"
    # the 0x800000 bit specifically (not 0x400000)
    assert classify_single_leg({"venue": "uniswap_v4", "is_v4": True, "hooks": "0x00", "fee": 0x400000}, main)[1] == "V4_PLAIN"


def test_classification_leg_ranking_and_uniswap_longtail():
    official = {"venue": "uniswap_v3", "is_v3": True, "factory": UNISWAP_V3_FACTORY}
    fork = {"venue": "pancakeswap_v3", "is_v3": True, "factory": "0x" + "77" * 20}
    dynfork = {"venue": "x", "is_v3": True, "factory": "0x5481864ddd46a2d798df0925c23b7846e776e5e3"}
    algebra = {"venue": "x", "is_v3": True, "factory": "0x16494a80e08bcb9285d87b67149d7b01774d82f8"}
    main = {MAINSTREAM_WETH, MAINSTREAM_USDG}
    assert classify_single_leg(official, main)[1] == "MAINSTREAM"
    assert classify_single_leg(official, {"0xa", "0xb"})[1] == "LONGTAIL_OTHER"
    assert classify_single_leg(fork, {"0xa", "0xb"})[1] == "NICHE_V3_FORK"
    assert classify_single_leg(dynfork, main)[1] == "DYNFEE_V3_FORK"
    assert classify_single_leg(algebra, main)[1] == "ALGEBRA_OR_NONSTD_V3"
    # DYNFEE (7) outranks ALGEBRA (6) when both legs appear in one episode
    meta = {"0xp1": dynfork, "0xp2": algebra}
    ep = {"tokens": ["0xa", "0xb"], "pool_a": "0xp1", "pool_b": "0xp2", "open_utc": UTC}
    assert classify_episode(ep, meta, set(), set()) == "DYNFEE_V3_FORK"
    ep["pool_a"], ep["pool_b"] = "0xp2", "0xp1"
    assert classify_episode(ep, meta, set(), set()) == "DYNFEE_V3_FORK"
    v2 = {"venue": "other_v2", "is_v3": False, "factory": "0x" + "ee" * 20}
    assert classify_single_leg(v2, main)[1] == "OTHER_V2"


def test_extract_closer_info_sender_and_recipient_all_dexes():
    """W7: competitor found as sender or recipient/to across V2/V3/V4 and via sibling logs of the tx."""
    other_pool = "0x" + "55" * 20
    comps = {COMP}
    v2_log = {"topics": [V2SW, topic_addr(COMP), topic_addr(other_pool)]}
    v3_log_ = {"topics": [V3SW, topic_addr(COMP), topic_addr(other_pool)]}
    v3_rcpt = {"topics": [V3SW, topic_addr(other_pool), topic_addr(COMP)]}
    v2_to = {"topics": [V2SW, topic_addr(other_pool), topic_addr(COMP)]}
    v4_sender = {"topics": [V4SW, "0x" + "ab" * 32, topic_addr(COMP)]}
    v4_other = {"topics": [V4SW, topic_addr(COMP), topic_addr(other_pool)]}  # competitor in the id slot is NOT a sender
    for lg in (v2_log, v3_log_, v3_rcpt, v2_to, v4_sender):
        addr, is_comp = extract_closer_info_from_tx("0xtx", {"0xtx": [lg]}, comps, other_pool)
        assert (addr, is_comp) == (COMP, True)
    addr, is_comp = extract_closer_info_from_tx("0xtx", {"0xtx": [v4_other]}, comps, "0xfallback")
    assert is_comp is False and addr == other_pool
    # sync-only tx falls back to pool; a sibling Swap log resolves the closer
    sync = {"topics": [V2SYNC]}
    assert extract_closer_info_from_tx("0xtx", {"0xtx": [sync]}, comps, "0xFALLBACK") == ("0xfallback", False)
    assert extract_closer_info_from_tx("0xtx", {"0xtx": [sync, v2_log]}, comps, "x") == (COMP, True)
    assert extract_closer_info_from_tx("0xmissing", {}, comps, "0xPool") == ("0xpool", False)


# --- profit math --------------------------------------------------------------------------------

def test_v2_closed_form_profit_independent_math():
    x_a, y_a, x_b, y_b = 1_000_000, 2_000_000, 1_000_000, 1_000_000
    dx_opt, gross = solve_v2_optimal_profit(x_a, y_a, x_b, y_b, fee_bps_a=30.0, fee_bps_b=30.0)
    assert math.isclose(dx_opt, 137342.8624, rel_tol=1e-4)
    # independent brute force over the trade size
    g = 0.997

    def profit(dx: float) -> float:
        dy = g * y_a * dx / (x_a + g * dx)
        return g * x_b * dy / (y_b + g * dy) - dx

    best = max(range(1, 400000, 100), key=profit)
    assert abs(best - dx_opt) < 200
    assert math.isclose(gross, profit(dx_opt), rel_tol=1e-6)
    # the other direction (A low, B high) yields no profit
    assert solve_v2_optimal_profit(x_b, y_b, x_a, y_a, 30.0, 30.0) == (0.0, 0.0)
    assert solve_v2_optimal_profit(0, 1, 1, 1) == (None, None)


def test_v2_estimate_orients_high_low_pools_and_uses_fee_default():
    """W6c / M21: the result must not depend on which pool is passed as pool_a."""
    p_a, p_b = "0x" + "aa" * 20, "0x" + "bb" * 20
    meta = {p_a: v2pool(MAINSTREAM_USDG, MAINSTREAM_WETH, "0x" + "e1" * 20), p_b: v2pool(MAINSTREAM_USDG, MAINSTREAM_WETH, "0x" + "e2" * 20)}
    # reserve0 = USDG (6 dec), reserve1 = WETH (18 dec); pool B pays more WETH per USDG
    snapshot = {p_a: {"reserve0": 10**12, "reserve1": 2 * 10**21}, p_b: {"reserve0": 10**12, "reserve1": 3 * 10**21}}
    pair = sorted([MAINSTREAM_USDG, MAINSTREAM_WETH])  # (WETH, USDG)
    out1 = estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": pair, "excess_bps": 100.0}, meta, snapshot, 2600.0, 0.003)
    out2 = estimate_trade_and_profit({"pool_a": p_b, "pool_b": p_a, "tokens": pair, "excess_bps": 100.0}, meta, snapshot, 2600.0, 0.003)
    assert out1 == out2
    trade, gross, net = out1
    assert trade > 0 and gross > 0 and math.isclose(net, gross - 0.003, abs_tol=1e-3)
    # independent: X = WETH (pair[0]); high pool = larger USDG per WETH = pool with LESS WETH per USDG = A
    xa, ya = 2 * 10**21, 10**12   # x=WETH, y=USDG in pool A
    xb, yb = 3 * 10**21, 10**12
    dx, prof = solve_v2_optimal_profit(xa, ya, xb, yb, 30.0, 30.0)
    assert math.isclose(gross, prof / 1e18 * 2600.0, rel_tol=1e-3)
    # gas is deducted
    _, g2, n2 = estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": pair, "excess_bps": 100.0}, meta, snapshot, 2600.0, 5.0)
    assert math.isclose(g2 - n2, 5.0, abs_tol=1e-3)


def _cl_profit_numeric(l_a: float, l_b: float, s: float, eps: float, cap: float) -> Tuple[float, float]:
    """Independent numeric integration of the two-pool constant-liquidity model (price gap vs notional)."""
    steps = 200000
    n_max = cap
    dn = n_max / steps
    gap = eps
    profit = 0.0
    n = 0.0
    for _ in range(steps):
        if gap <= 0:
            break
        profit += gap * dn
        n += dn
        gap = eps - (2.0 * n / s) * (1.0 / l_a + 1.0 / l_b)
    return n, profit


def test_usdg_6_decimals_and_constant_liquidity_model():
    """W5: USDG has 6 decimals; V3 size/profit match an independent numeric integration."""
    p_a, p_b = "0x" + "aa" * 20, "0x" + "bb" * 20
    meta = {p_a: v3pool(LOW_TOK, USDG_ADDR), p_b: v3pool(LOW_TOK, USDG_ADDR)}
    L = 10**13
    st = {p_a: {"liquidity": L, "sqrtPriceX96": sq(1.0)}, p_b: {"liquidity": L, "sqrtPriceX96": sq(1.0)}}
    eps_bps = 100.0
    trade, gross, net = estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [LOW_TOK, USDG_ADDR]}, meta, st, 2600.0, 0.003, excess_bps=eps_bps)
    l_eff = L / 2.0
    n_star = 0.01 * 1.0 * l_eff / 2.0           # raw USDG units
    assert math.isclose(trade, n_star / 1e6, rel_tol=1e-3)  # ~$25,000 (not 1e12x off)
    n_num, p_num = _cl_profit_numeric(L, L, 1.0, 0.01, cap=L * 0.0049876)
    assert math.isclose(trade, n_num / 1e6, rel_tol=2e-2)
    assert math.isclose(gross, p_num / 1e6, rel_tol=2e-2)
    assert math.isclose(net, gross - 0.003, abs_tol=1e-3)
    # +-1% depth cap binds for a large spread
    t_big, g_big, _ = estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [LOW_TOK, USDG_ADDR]}, meta, st, 2600.0, 0.003, excess_bps=5000.0)
    assert math.isclose(t_big, L * 0.0049876 / 1e6, rel_tol=1e-3)
    n_num2, p_num2 = _cl_profit_numeric(L, L, 1.0, 0.5, cap=L * 0.0049876)
    assert math.isclose(g_big, p_num2 / 1e6, rel_tol=2e-2)
    # excess <= 0 -> no profit but priced
    assert estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [LOW_TOK, USDG_ADDR]}, meta, st, 2600.0, 0.003, excess_bps=-5.0) == (0.0, 0.0, -0.003)


def test_constant_liquidity_model_asymmetric_legs_and_cap_uses_thinner_leg():
    """M63/M64: unequal liquidity: L_eff = LaLb/(La+Lb); the +-1% cap is that of the THINNER leg."""
    p_a, p_b = "0x" + "aa" * 20, "0x" + "bb" * 20
    meta = {p_a: v3pool(LOW_TOK, USDG_ADDR), p_b: v3pool(LOW_TOK, USDG_ADDR)}
    la, lb = 10**13, 4 * 10**13
    st = {p_a: {"liquidity": la, "sqrtPriceX96": sq(1.0)}, p_b: {"liquidity": lb, "sqrtPriceX96": sq(1.0)}}
    ep = {"pool_a": p_a, "pool_b": p_b, "tokens": [LOW_TOK, USDG_ADDR]}
    cap = la * 0.0049876                      # thinner leg (A)
    trade, gross, _ = estimate_trade_and_profit(ep, meta, st, None, 0.0, excess_bps=50.0)    # 0.5%: below the cap
    n_num, p_num = _cl_profit_numeric(la, lb, 1.0, 0.005, cap=cap)
    assert math.isclose(trade, n_num / 1e6, rel_tol=2e-2) and math.isclose(gross, p_num / 1e6, rel_tol=2e-2)
    trade2, gross2, _ = estimate_trade_and_profit(ep, meta, st, None, 0.0, excess_bps=3000.0)  # cap binds
    n_num2, p_num2 = _cl_profit_numeric(la, lb, 1.0, 0.3, cap=cap)
    assert math.isclose(trade2, cap / 1e6, rel_tol=1e-3)
    assert math.isclose(gross2, p_num2 / 1e6, rel_tol=2e-2)
    # swapping the legs does not change the answer
    ep_sw = {"pool_a": p_b, "pool_b": p_a, "tokens": [LOW_TOK, USDG_ADDR]}
    assert estimate_trade_and_profit(ep_sw, meta, st, None, 0.0, excess_bps=3000.0) == (trade2, gross2, round(gross2, 4))
    # a V2 leg against a V3 leg uses L = sqrt(xy), sqrtP = sqrt(y/x)
    p_v2 = "0x" + "cc" * 20
    meta_m = {p_a: v3pool(LOW_TOK, USDG_ADDR), p_v2: v2pool(LOW_TOK, USDG_ADDR, "0x" + "e1" * 20)}
    st_m = {p_a: {"liquidity": 10**13, "sqrtPriceX96": sq(1.0)}, p_v2: {"reserve0": 10**13, "reserve1": 10**13}}
    ep_m = {"pool_a": p_a, "pool_b": p_v2, "tokens": [LOW_TOK, USDG_ADDR]}
    t_m, g_m, _ = estimate_trade_and_profit(ep_m, meta_m, st_m, None, 0.0, excess_bps=100.0)
    t_eq, g_eq, _ = estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [LOW_TOK, USDG_ADDR]}, meta,
                                              {p_a: st_m[p_a], p_b: {"liquidity": 10**13, "sqrtPriceX96": sq(1.0)}}, None, 0.0, excess_bps=100.0)
    assert (t_m, g_m) == (t_eq, g_eq)


def test_unpriceable_tokens_returns_none_never_zero():
    """W13: unknown tokens -> (None, None, None), never $0."""
    p_a, p_b = "0x" + "aa" * 20, "0x" + "bb" * 20
    t1, t2 = "0x" + "71" * 20, "0x" + "72" * 20
    meta = {p_a: v3pool(t1, t2), p_b: v3pool(t1, t2)}
    st = {p_a: {"liquidity": 10**18, "sqrtPriceX96": sq(1.0)}, p_b: {"liquidity": 10**18, "sqrtPriceX96": sq(1.0)}}
    assert estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [t1, t2], "excess_bps": 100.0}, meta, st) == (None, None, None)
    # missing state -> None; WETH leg without a WETH/USD anchor -> None
    assert estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [t1, t2], "excess_bps": 100.0}, meta, {}) == (None, None, None)
    meta_w = {p_a: v3pool(WETH_ADDR, t2), p_b: v3pool(WETH_ADDR, t2)}
    st_w = {p_a: {"liquidity": 10**18, "sqrtPriceX96": sq(1.0)}, p_b: {"liquidity": 10**18, "sqrtPriceX96": sq(1.0)}}
    assert estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [WETH_ADDR, t2], "excess_bps": 100.0}, meta_w, st_w, None)[2] is None
    assert estimate_trade_and_profit({"pool_a": p_a, "pool_b": p_b, "tokens": [WETH_ADDR, t2], "excess_bps": 100.0}, meta_w, st_w, 2600.0)[2] is not None


def test_triangle_upper_bound_needs_states_for_all_legs():
    p1, p2, p3 = "0x" + "a1" * 20, "0x" + "a2" * 20, "0x" + "a3" * 20
    meta = {p1: v3pool(LOW_TOK, USDG_ADDR), p2: v3pool(LOW_TOK, USDG_ADDR), p3: v3pool(LOW_TOK, USDG_ADDR)}
    st = {p: {"liquidity": 10**13, "sqrtPriceX96": sq(1.0)} for p in (p1, p2, p3)}
    ep = {"pool_a": p1, "pool_b": p2, "pool_c": p3, "excess_bps": 100.0}
    size, gross, net = estimate_triangle_upper_bound(ep, meta, st, None, 0.003)
    assert math.isclose(size, 10**13 * 0.0049876 / 1e6, rel_tol=1e-3)
    assert math.isclose(gross, size * 0.01, rel_tol=1e-4)
    assert math.isclose(net, gross - 0.003, abs_tol=1e-3)
    st_missing = dict(st)
    del st_missing[p3]
    assert estimate_triangle_upper_bound(ep, meta, st_missing, None, 0.003) == (None, None, None)


# ===========================================================================
# Engine: sparse blocks, coverage, gaps  (BLOCKER-1 / W20 / W20b / W27)
# ===========================================================================

def test_w20_sparse_blocks_episode_survives_empty_blocks(tmp_path: Path):
    """Real captures are sparse: logs only at 90/100/150/160. The spread lives 60 blocks, uncensored."""
    logs = seed(90) + [
        v3_log(PB, 100, "0xopen", sq(1.02)),
        v3_log(PC, 150, "0xunrelated", sq(1.0)),          # not part of the pair
        v3_log(PA, 160, "0xclose", sq(1.02), sender=COMP, recip=COMP),
    ]
    pools = dict(POOLS_AB, **{PC: v3pool(WETH_ADDR, X_TOK)})
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=80, hi=200)], name="w20")
    assert summ["integrity"]["data_gaps_count"] == 0
    assert len(eps) == 1
    e = eps[0]
    assert (e["open_block"], e["close_block"], e["duration_blocks"]) == (100, 160, 60)
    assert e["censored"] is False and e["alive_at_plus_3"] is True and e["close_tx"] == "0xclose"
    assert e["is_competitor_close"] is True and e["left_censored"] is False
    # +3 value = last evaluation <= open+3 (the opening evaluation at block 100) with its block recorded
    assert e["excess_at_plus3_block"] == 100 and math.isclose(e["excess_bps_at_plus_3"], 190.0, abs_tol=0.1)


def test_w20b_forty_sparse_episodes_all_measured(tmp_path: Path):
    logs: List[Dict[str, Any]] = seed(900)
    b = 1000
    for i in range(40):
        logs.append(v3_log(PB, b, f"0xo{i}", sq(1.02)))
        logs.append(v3_log(PA, b + 20, f"0xk{i}", sq(1.02)))   # PA catches up -> closes 20 blocks later (blocks b+1.. empty)
        logs.append(v3_log(PA, b + 30, f"0xr{i}", sq(1.0)))    # reset
        logs.append(v3_log(PB, b + 30, f"0xq{i}", sq(1.0), idx=1))
        b += 100
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=800, hi=b + 50)], name="w20b")
    s = summ["segments"]["MAINSTREAM"]
    assert (s["episode_count"], s["uncensored_count"], s["censored_count"]) == (40, 40, 0)
    assert s["duration_p50"] == 20.0 and s["duration_p90"] == 20.0
    assert s["alive_at_plus_3_count"] == 40 and s["alive_at_plus_3_ratio_pct"] == 100.0
    assert summ["integrity"]["data_gaps_count"] == 0


def test_true_coverage_gap_truncates_and_forgets_prices(tmp_path: Path):
    """A hole between request windows truncates (censored, alive through the last covered block) and clears prices."""
    first = rec(UTC, seed(90) + [v3_log(PB, 100, "0xopen", sq(1.02))], lo=80, hi=110)
    # window 2 starts 90 blocks later; PB (1.02 before the hole) is not observed again, its price is unknown now:
    # PA trading at 1.0 must NOT be compared with the stale 1.02 (that would be a phantom episode)
    second = rec(UTC, [v3_log(PA, 205, "0xlate", sq(1.0))], lo=200, hi=220)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [first, second], name="gap")
    assert summ["integrity"]["data_gaps_count"] == 1
    assert summ["integrity"]["gap_blocks_total"] == 89
    assert summ["integrity"]["data_gaps"][0]["start_block"] == 110
    assert len(eps) == 1
    e = eps[0]
    assert e["censored"] is True and e["censor_reason"] == "coverage_gap" and e["right_censored"] is False
    assert e["observed_until_block"] == 110 and e["duration_blocks"] == 11 and e["close_block"] is None
    assert e["alive_at_plus_3"] is True and e["known_alive_censored"] is True   # alive through open+3 -> known alive
    s = summ["segments"]["MAINSTREAM"]
    assert s["censored_count"] == 1 and s["alive_known_count"] == 1 and s["alive_at_plus_3_count"] == 1
    assert s["duration_p50"] is None                   # no uncensored sample
    assert s["duration_p50_incl_censored_lower_bound"] == 11.0
    # no phantom episode from the stale PB price after the hole
    assert not any(x["open_block"] >= 200 for x in eps)


def test_record_without_request_window_infers_coverage_from_log_span(tmp_path: Path):
    """No params_summary: coverage = [first log block, last log block] of that response (sound), and disclosed."""
    r = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 140, "0xc", sq(1.02))])
    r.pop("params_summary")
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [r], name="infer")
    assert summ["integrity"]["coverage_inferred_records"] == 1 and summ["integrity"]["data_gaps_count"] == 0
    assert len(eps) == 1 and eps[0]["close_block"] == 140 and eps[0]["censored"] is False
    # a second windowless response far away is a real hole (nothing proves the blocks in between were scanned)
    r2 = rec(UTC, [v3_log(PA, 500, "0xz", sq(1.0))])
    r2.pop("params_summary")
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [r, r2], name="infer2")
    assert summ["integrity"]["data_gaps_count"] == 1 and summ["integrity"]["coverage_inferred_records"] == 2
    # declared window that does not contain the returned logs is untrusted: counted, span used instead
    bad = rec(UTC, seed(90), lo=0, hi=10)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [bad], name="mismatch")
    assert summ["integrity"]["interval_mismatch_records"] == 1
    assert summ["coverage"]["effective_block_range"] == [90, 90]       # log span, NOT the untrusted [0,10] window
    # an empty response with no window carries no coverage information
    empty = rec(UTC, [])
    empty.pop("params_summary")
    from tools.remote_census import scan_segment_index
    seg = tmp_path / "empty_seg.jsonl"
    seg.write_text(json.dumps(empty) + "\n")
    ent = scan_segment_index(seg, "run_x")
    assert ent["counts"]["records_without_coverage"] == 1 and ent["intervals"] == []


def test_contiguous_windows_do_not_create_gap_but_adjacent_overlap_merges(tmp_path: Path):
    r1 = rec(UTC, seed(90) + [v3_log(PB, 100, "0xopen", sq(1.02))], lo=80, hi=120)
    r2 = rec(UTC, [], lo=121, hi=160)                                   # empty window, adjacent
    r3 = rec(UTC, [v3_log(PA, 170, "0xclose", sq(1.02))], lo=150, hi=200)  # overlapping
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [r1, r2, r3], name="adj")
    assert summ["integrity"]["data_gaps_count"] == 0
    assert len(eps) == 1 and eps[0]["duration_blocks"] == 70 and eps[0]["censored"] is False


def test_w27_overlapping_runs_merge_and_dedup(tmp_path: Path):
    """Run A misses block 180 which run B has: merged in block order, duplicates ignored, no abort."""
    run_a = [rec(UTC, seed(100) + [v3_log(PA, 200, "0xa200", sq(1.02))], lo=100, hi=200)]
    shared = v3_log(PB, 150, "0xb150", sq(1.0))
    run_b = [rec("2026-09-23T12:01:00Z", [shared, v3_log(PB, 180, "0xb180", sq(1.02)), v3_log(PA, 250, "0xb250", sq(1.0))], lo=150, hi=300)]
    run_a[0]["payload_json"]["result"].append(shared)   # same log also present in A -> duplicate
    run_a[0]["payload_json"]["result"].sort(key=lambda lg: (int(lg["blockNumber"], 16), int(lg["logIndex"], 16)))
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"run_a": run_a, "run_b": run_b}, name="w27")
    assert summ["integrity"]["duplicate_logs_ignored"] >= 1
    assert summ["integrity"]["max_open_segments_used"] == 2 and summ["integrity"]["data_gaps_count"] == 0
    e = [x for x in eps if x["open_block"] == 180]
    assert len(e) == 1 and e[0]["close_block"] == 200 and e[0]["close_tx"] == "0xa200"   # PA(A) closes B's spread


def test_overlapping_runs_conflicting_evidence_other_order(tmp_path: Path):
    """Same data, run directories named in the opposite order: identical result."""
    run_a = [rec(UTC, seed(100) + [v3_log(PA, 200, "0xa200", sq(1.02))], lo=100, hi=200)]
    run_b = [rec(UTC, [v3_log(PB, 180, "0xb180", sq(1.02))], lo=150, hi=300)]
    _, summ1, eps1, _ = run_census_test(tmp_path, POOLS_AB, {"z_run": run_a, "a_run": run_b}, name="ord1")
    _, summ2, eps2, _ = run_census_test(tmp_path, POOLS_AB, {"a_run": run_a, "z_run": run_b}, name="ord2")
    assert [(e["open_block"], e["close_block"]) for e in eps1] == [(e["open_block"], e["close_block"]) for e in eps2] == [(180, 200)]


def test_backwards_blocks_inside_one_response_fail_closed(tmp_path: Path):
    r = rec(UTC, [], lo=0, hi=300)
    r["payload_json"]["result"] = [v3_log(PA, 200, "0xa", sq(1.0)), v3_log(PA, 150, "0xb", sq(1.0))]   # unsorted response
    with pytest.raises(RuntimeError, match="backwards"):
        run_census_test(tmp_path, POOLS_AB, [r], name="back")


def _write_runs(tmp_path: Path, name: str, runs: Dict[str, List[Dict[str, Any]]], pools: Dict[str, Any] = POOLS_AB) -> Tuple[Path, Path]:
    root = tmp_path / ("raw_" + name)
    for run_name, recs in runs.items():
        d = root / run_name
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "segment_000000.jsonl", "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
    regp = tmp_path / ("reg_" + name + ".json")
    regp.write_text(json.dumps({"pools": pools}))
    return root, regp


def test_real_world_shape_gapfill_old_blocks_with_new_received_utc_and_reversed_dir_names(tmp_path: Path):
    """received_utc != block time: a gapfill captured TODAY holds OLD blocks, an overnight run captured days ago holds
    NEW blocks, and directory order is the opposite of block order.  The merge is by block, not by capture order."""
    # old blocks 100..200 (gapfill, captured 2026-10-02): seed + spread opens at 150
    gap = [rec("2026-10-02T16:00:00Z", seed(100) + [v3_log(PB, 150, "0xgf_open", sq(1.02))], lo=100, hi=200)]
    # blocks 201..400 (overnight, captured 2026-09-24 = earlier than the gapfill): PA catches up at 300
    night = [rec("2026-09-24T00:00:00Z", [v3_log(PA, 300, "0xon_close", sq(1.02), sender=COMP, recip=COMP)], lo=201, hi=400)]
    tail = [rec("2026-09-30T00:00:00Z", [v3_log(PA, 420, "0xz", sq(1.02))], lo=401, hi=450)]       # newest blocks, alphabetically FIRST run
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"audit8-x": tail, "overnight-w0001": night, "gapfill-0001": gap}, name="realshape")
    assert [(e["open_block"], e["close_block"], e["duration_blocks"], e["censored"]) for e in eps] == [(150, 300, 150, False)]
    assert eps[0]["close_tx"] == "0xon_close" and eps[0]["is_competitor_close"] is True
    assert summ["integrity"]["data_gaps_count"] == 0                      # windows 100-200 / 201-400 are adjacent
    bt = summ["coverage"]["by_run_type"]
    assert bt["gapfill"]["blocks_covered"] == 101 and bt["overnight"]["blocks_covered"] == 200 and bt["other"]["blocks_covered"] == 50
    assert bt["gapfill"]["blocks_exclusive"] == 101 and bt["overnight"]["blocks_exclusive"] == 200
    assert "gapfill" in rep and "overnight" in rep and "按 run 类型的贡献" in rep


def test_crossing_run_intervals_merge_in_block_order(tmp_path: Path):
    """Three runs whose block ranges cross each other; the result equals a single run holding all the logs."""
    logs = seed(100) + [v3_log(PB, 120, "0xo1", sq(1.02)), v3_log(PA, 140, "0xc1", sq(1.02)),
                        v3_log(PA, 160, "0xo2", sq(1.0)), v3_log(PB, 180, "0xc2", sq(1.0)), v3_log(PB, 190, "0xo3", sq(1.03))]
    single = [rec(UTC, logs, lo=100, hi=200)]
    r1 = [rec("2026-09-30T00:00:00Z", [lg for lg in logs if int(lg["blockNumber"], 16) <= 140], lo=100, hi=150)]
    r2 = [rec("2026-09-25T00:00:00Z", [lg for lg in logs if 130 <= int(lg["blockNumber"], 16) <= 180], lo=130, hi=185)]
    r3 = [rec("2026-10-02T00:00:00Z", [lg for lg in logs if int(lg["blockNumber"], 16) >= 170], lo=170, hi=200)]
    _, s_one, e_one, _ = run_census_test(tmp_path, POOLS_AB, single, name="cross_one")
    sc, s_x, e_x, _ = run_census_test(tmp_path, POOLS_AB, {"r_z": r1, "r_a": r2, "r_m": r3}, name="cross_three")
    key = lambda e: (e["open_block"], e["close_block"], e["close_tx"], e["open_tx"], e["censored"])  # noqa: E731
    assert [key(e) for e in e_x] == [key(e) for e in e_one] and len(e_one) == 3
    assert s_x["integrity"]["data_gaps_count"] == 0 and s_x["integrity"]["duplicate_logs_ignored"] > 0
    assert s_x["integrity"]["max_open_segments_used"] >= 2


def test_block_range_selects_segments_and_filters_logs(tmp_path: Path):
    old = [rec(UTC, seed(100) + [v3_log(PB, 150, "0xold", sq(1.02))], lo=100, hi=200)]       # outside the target range
    mid = [rec(UTC, seed(1000) + [v3_log(PB, 1010, "0xo", sq(1.02)), v3_log(PA, 1030, "0xc", sq(1.02)),
                                  v3_log(PA, 1900, "0xafter", sq(1.0))], lo=1000, hi=2000)]
    root, regp = _write_runs(tmp_path, "brange", {"run_old": old, "run_mid": mid})
    sc = RemoteCensusScanner(regp, root, tmp_path / "out_brange", start_block=1005, end_block=1500)
    summ = sc.run_census()
    assert summ["coverage"]["segments_selected"] == 1 and summ["coverage"]["segments_total_in_index"] == 2
    assert summ["coverage"]["effective_block_range"] == [1005, 1500] and summ["coverage"]["covered_pct"] == 100.0
    assert summ["integrity"]["total_segments_scanned"] == 1
    assert summ["integrity"]["out_of_range_logs_skipped"] == 3        # seed x2 (block 1000) + block 1900
    eps = [json.loads(l) for l in gzip.open(tmp_path / "out_brange" / "episodes.jsonl.gz", "rt")]
    # the seed at block 1000 is outside the range: PB's opening log (1010) is the first observation of PB -> left-censored
    assert len(eps) == 0 or eps[0]["left_censored"] is True
    sc2 = RemoteCensusScanner(regp, root, tmp_path / "out_brange2", start_block=1000, end_block=1500)
    s2 = sc2.run_census()
    e2 = [json.loads(l) for l in gzip.open(tmp_path / "out_brange2" / "episodes.jsonl.gz", "rt")]
    assert len(e2) == 1 and e2[0]["left_censored"] is False and (e2[0]["open_block"], e2[0]["close_block"]) == (1010, 1030)
    # boundaries are inclusive
    sc3 = RemoteCensusScanner(regp, root, tmp_path / "out_brange3", start_block=1000, end_block=1010)
    s3 = sc3.run_census()
    e3 = [json.loads(l) for l in gzip.open(tmp_path / "out_brange3" / "episodes.jsonl.gz", "rt")]
    assert len(e3) == 1 and e3[0]["censored"] is True and e3[0]["observed_until_block"] == 1010
    # a range that touches nothing
    sc4 = RemoteCensusScanner(regp, root, tmp_path / "out_brange4", start_block=5000, end_block=6000)
    s4 = sc4.run_census()
    assert s4["coverage"]["covered_blocks"] == 0 and s4["overall_stats"]["total_episodes"] == 0


def test_utc_bounds_convert_to_blocks_with_anchors_and_never_use_received_utc(tmp_path: Path):
    t0 = int(datetime(2026, 10, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    anchors = tmp_path / "anchors.json"
    # 0.1 s/block: block 1000 at t0, block 2000 at t0+100
    anchors.write_text(json.dumps({"anchors": [[1000 + 100 * i, t0 + 10 * i] for i in range(11)]}))
    mid = [rec("2026-01-01T00:00:00Z", seed(1000) + [v3_log(PB, 1100, "0xo", sq(1.02)), v3_log(PA, 1300, "0xc", sq(1.02))], lo=1000, hi=2000)]
    root, regp = _write_runs(tmp_path, "utc", {"run_mid": mid})
    sc = RemoteCensusScanner(regp, root, tmp_path / "out_utc", start_utc="2026-10-02T00:00:05Z", end_utc="2026-10-02T00:01:00Z",
                             block_time_anchors_file=anchors)
    assert (sc.start_block, sc.end_block) == (1050, 1600)
    summ = sc.run_census()
    conv = summ["run_window"]["utc_conversion"]
    assert conv["start_block"] == 1050 and conv["end_block"] == 1600 and conv["anchors"] == 11
    assert conv["loocv_max_error_seconds"] is not None and conv["seconds_per_block"] == 0.1
    rep = (tmp_path / "out_utc" / "REPORT_CN.md").read_text()
    assert "UTC → 块号换算" in rep and "留一法最大误差" in rep and "不用于过滤" in rep
    # received_utc (2026-01-01) is irrelevant: the segment is selected by block range
    assert summ["coverage"]["segments_selected"] == 1
    # without anchors a UTC bound is refused (fail-closed), outside the anchors too
    with pytest.raises(ValueError, match="block-time-anchors"):
        RemoteCensusScanner(regp, root, tmp_path / "o2", start_utc="2026-10-02T00:00:05Z")
    with pytest.raises(ValueError, match="outside the block-time anchor range"):
        RemoteCensusScanner(regp, root, tmp_path / "o3", start_utc="2026-10-05T00:00:00Z", block_time_anchors_file=anchors)
    with pytest.raises(ValueError, match="either a UTC bound or a block bound"):
        RemoteCensusScanner(regp, root, tmp_path / "o4", start_utc="2026-10-02T00:00:05Z", start_block=5, block_time_anchors_file=anchors)


def test_index_is_cached_reused_and_rescans_changed_segments(tmp_path: Path):
    recs = [rec(UTC, seed(100) + [v3_log(PB, 110, "0xo", sq(1.02)), v3_log(PA, 130, "0xc", sq(1.02))], lo=100, hi=200)]
    root, regp = _write_runs(tmp_path, "idx", {"run_a": recs, "run_b": [rec(UTC, [v3_log(PA, 500, "0xz", sq(1.0))], lo=400, hi=600)]})
    idx = tmp_path / "my_index.json"
    s1 = RemoteCensusScanner(regp, root, tmp_path / "o1", index_file=idx).run_census()
    assert idx.exists() and s1["coverage"]["index"] == {"reused": 0, "scanned": 2, "files_total": 2}
    s2 = RemoteCensusScanner(regp, root, tmp_path / "o2", index_file=idx).run_census()
    assert s2["coverage"]["index"] == {"reused": 2, "scanned": 0, "files_total": 2}
    assert s2["segments"]["MAINSTREAM"]["episode_count"] == s1["segments"]["MAINSTREAM"]["episode_count"] == 1
    # default location is <out-dir>/index.json and is reused too
    RemoteCensusScanner(regp, root, tmp_path / "o3").run_census()
    s4 = RemoteCensusScanner(regp, root, tmp_path / "o3").run_census()
    assert (tmp_path / "o3" / "index.json").exists() and s4["coverage"]["index"]["scanned"] == 0
    # a changed segment (size differs) is rescanned, the other one reused
    seg = root / "run_b" / "segment_000000.jsonl"
    seg.write_text(json.dumps(rec(UTC, [v3_log(PA, 500, "0xz", sq(1.0)), v3_log(PB, 520, "0xy", sq(1.0))], lo=400, hi=700)) + "\n")
    s5 = RemoteCensusScanner(regp, root, tmp_path / "o5", index_file=idx).run_census()
    assert s5["coverage"]["index"] == {"reused": 1, "scanned": 1, "files_total": 2}
    assert s5["coverage"]["effective_block_range"][1] == 700
    # a corrupt index file is refused, not ignored
    idx.write_text("{broken")
    with pytest.raises(ValueError, match="index file unreadable"):
        RemoteCensusScanner(regp, root, tmp_path / "o6", index_file=idx).run_census()


def test_coverage_statistics_holes_and_run_type_contribution(tmp_path: Path):
    runs = {
        "overnight-w0001": [rec(UTC, [], lo=100, hi=299), rec(UTC, [], lo=300, hi=399)],        # 100..399
        "overnight-w0002": [rec(UTC, [], lo=350, hi=449)],                                      # 350..449 overlaps the first
        "gapfill-0001": [rec(UTC, [v3_log(PA, 700, "0xg", sq(1.0))], lo=600, hi=799)],          # 600..799 (hole 450..599)
        "smoke-test": [rec(UTC, [], lo=380, hi=389)],                                           # fully inside the overnight blocks
    }
    root, regp = _write_runs(tmp_path, "covstat", runs)
    sc = RemoteCensusScanner(regp, root, tmp_path / "o", start_block=50, end_block=900, index_only=True)
    out = sc.run_census()
    cov = out["coverage"]
    assert cov["covered_blocks"] == 350 + 200 and cov["target_blocks"] == 851
    assert cov["covered_pct"] == round(550 / 851 * 100, 4)
    assert cov["holes_count"] == 1 and cov["max_hole_blocks"] == 150 and cov["holes_top"][0] == [450, 599, 150]
    assert cov["leading_uncovered_blocks"] == 50 and cov["trailing_uncovered_blocks"] == 101
    bt = cov["by_run_type"]
    assert bt["overnight"] == {"segments": 2, "blocks_covered": 350, "blocks_exclusive": 340}   # 10 blocks shared with "other"
    assert bt["gapfill"] == {"segments": 1, "blocks_covered": 200, "blocks_exclusive": 200}
    assert bt["other"] == {"segments": 1, "blocks_covered": 10, "blocks_exclusive": 0}
    assert cov["other_run_prefixes"] == {"smoke": 1}
    # --index-only: coverage artifacts only, no episodes
    assert (tmp_path / "o" / "coverage.json").exists() and (tmp_path / "o" / "COVERAGE_CN.md").exists()
    assert not (tmp_path / "o" / "episodes.jsonl.gz").exists() and not (tmp_path / "o" / "REPORT_CN.md").exists()
    assert "最大空洞 150 块" in (tmp_path / "o" / "COVERAGE_CN.md").read_text()
    # index-only needs no registry at all
    RemoteCensusScanner(None, root, tmp_path / "o_noreg", index_only=True).run_census()
    with pytest.raises(ValueError, match="registry_file is required"):
        RemoteCensusScanner(None, root, tmp_path / "o_noreg2")


def test_unordered_segment_is_buffered_sorted_and_counted(tmp_path: Path):
    """A segment whose requests come in reverse block order is buffered/sorted (disclosed), result unchanged."""
    first = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))], lo=80, hi=120)
    second = rec(UTC, [v3_log(PA, 140, "0xc", sq(1.02))], lo=121, hi=160)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [second, first], name="unord")      # reversed file order
    assert summ["integrity"]["buffered_unordered_segments"] == 1 and summ["integrity"]["buffered_unordered_logs"] == 4
    assert [(e["open_block"], e["close_block"]) for e in eps] == [(100, 140)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [first, second], name="ord")
    assert summ["integrity"]["buffered_unordered_segments"] == 0


def test_stale_index_ordered_segment_that_regresses_fails_closed(tmp_path: Path):
    from tools.remote_census import INDEX_SCHEMA
    first = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))], lo=80, hi=120)
    second = rec(UTC, [v3_log(PA, 140, "0xc", sq(1.02))], lo=121, hi=160)
    root, regp = _write_runs(tmp_path, "stale", {"run_a": [second, first]})
    idx = tmp_path / "stale_index.json"
    RemoteCensusScanner(regp, root, tmp_path / "o1", index_file=idx).run_census()
    data = json.loads(idx.read_text())
    assert [e["ordered"] for e in data["files"].values()] == [False]
    for e in data["files"].values():
        e["ordered"] = True                       # lie: claims the segment is ordered
    idx.write_text(json.dumps(data))
    with pytest.raises(RuntimeError, match="out of order"):
        RemoteCensusScanner(regp, root, tmp_path / "o2", index_file=idx).run_census()
    # an index whose coverage disagrees with the logs is refused as well (log inside a hole)
    data["files"][next(iter(data["files"]))].update(ordered=False, intervals=[[80, 95], [105, 160]])
    idx.write_text(json.dumps(data))
    with pytest.raises(RuntimeError, match="inside coverage hole"):
        RemoteCensusScanner(regp, root, tmp_path / "o3", index_file=idx).run_census()


def test_max_open_segments_is_enforced_fail_closed(tmp_path: Path):
    runs = {f"run_{i}": [rec(UTC, [v3_log(PA, 100 + i, f"0xa{i}", sq(1.0)), v3_log(PA, 200 + i, f"0xb{i}", sq(1.0))], lo=100, hi=300)]
            for i in range(3)}
    root, regp = _write_runs(tmp_path, "maxopen", runs)
    with pytest.raises(RuntimeError, match="max-open-segments"):
        RemoteCensusScanner(regp, root, tmp_path / "o1", max_open_segments=2).run_census()
    summ = RemoteCensusScanner(regp, root, tmp_path / "o2", max_open_segments=3).run_census()
    assert summ["integrity"]["max_open_segments_used"] == 3
    # non-overlapping segments never hold more than one open file, however many there are
    runs2 = {f"run_{i:02d}": [rec(UTC, [v3_log(PA, 1000 * i + 5, f"0xs{i}", sq(1.0))], lo=1000 * i, hi=1000 * i + 99)] for i in range(40)}
    root2, regp2 = _write_runs(tmp_path, "maxopen2", runs2)
    s2 = RemoteCensusScanner(regp2, root2, tmp_path / "o3", max_open_segments=1).run_census()
    assert s2["integrity"]["max_open_segments_used"] == 1 and s2["integrity"]["total_segments_scanned"] == 40
    assert s2["integrity"]["data_gaps_count"] == 39


def test_merge_orders_equal_blocks_by_logindex_across_segments(tmp_path: Path):
    """Two segments contribute logs to the SAME block; logIndex (not segment order) decides the replay order."""
    a = [rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PB, 101, "0xtx2", sq(1.0005), idx=1)], lo=80, hi=130)]
    b = [rec(UTC, [v3_log(PB, 101, "0xtx1", sq(1.0), idx=0)], lo=101, hi=101)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"run_a": a, "run_b": b}, name="eqblock")
    assert len(eps) == 1 and eps[0]["close_block"] == 101 and eps[0]["close_tx"] == "0xtx1"


def test_gz_and_plain_segments_both_readable(tmp_path: Path):
    root = tmp_path / "gz_tree"
    (root / "run_plain").mkdir(parents=True)
    (root / "run_gz").mkdir(parents=True)
    plain = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))], lo=80, hi=120)
    zipped = rec(UTC, [v3_log(PA, 130, "0xc", sq(1.02))], lo=121, hi=140)
    (root / "run_plain" / "segment_000000.jsonl").write_text(json.dumps(plain) + "\n")
    with gzip.open(root / "run_gz" / "segment_000000.jsonl.gz", "wt") as f:
        f.write(json.dumps(zipped) + "\n")
    regp = tmp_path / "reg.json"
    regp.write_text(json.dumps({"pools": POOLS_AB}))
    summ = RemoteCensusScanner(regp, root, tmp_path / "out_gz").run_census()
    assert summ["integrity"]["total_segments_scanned"] == 2
    assert summ["segments"]["MAINSTREAM"]["uncensored_count"] == 1


# ===========================================================================
# Engine: block-end semantics, closers, durability
# ===========================================================================

def test_w1_report_has_no_hardcoded_text_on_zero_episodes(tmp_path: Path):
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, [])], name="w1")
    assert len(eps) == 0
    for bad in ("极高粘性", "部分价差存续达到 3 块", "胜率为零", "证实了干净市场利润空间极度有限的前验结论", "可作为深挖候选", "表现出相对存活"):
        assert bad not in rep
    assert "未检测到满足条件的跨池或三角价差" in rep


def test_w2_split_route_phantom_episode_eliminated(tmp_path: Path):
    """Same-tx split routing ending at identical block-end prices creates no episode."""
    logs = seed(10) + [v3_log(PA, 20, "0xsplit", sq(1.02), idx=0), v3_log(PB, 20, "0xsplit", sq(1.02), idx=1)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=5, hi=30)], name="w2")
    assert eps == []


def test_w2c_arb_tx_closes_on_first_leg_touched_count_is_two(tmp_path: Path):
    logs = seed(10) + [
        v3_log(PB, 11, "0xopen", sq(1.0100)),
        v3_log(PA, 12, "0xarb", sq(1.0098), sender=COMP, recip=COMP, idx=0),   # first leg already closes the gap
        v3_log(PB, 12, "0xarb", sq(1.0098), sender=COMP, recip=COMP, idx=1),
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=5, hi=30)], name="w2c", competitors=[COMP])
    assert len(eps) == 1
    e = eps[0]
    assert e["close_block"] == 12 and e["close_tx"] == "0xarb"
    assert e["touched_pools_in_tx"] == 2 and e["is_arbitrage_close"] is True
    assert e["is_competitor_close"] is True and e["closer_address"] == COMP
    d = summ["segments"]["MAINSTREAM"]["closer_distribution"]
    assert d == {"competitor": 1, "other_arbitrage": 0, "normal_swap": 0}


@pytest.mark.parametrize("order", [[PA, PB], [PB, PA]])
def test_w21_close_tx_is_the_tx_that_closed_the_spread_in_both_registry_orders(tmp_path: Path, order: List[str]):
    pools = {k: POOLS_AB[k] for k in order}
    logs = seed(9) + [
        v3_log(PA, 10, "0xa1", sq(1.0)),                        # PA (cheap) last touched at block 10 by 0xa1
        v3_log(PB, 10, "0xb1", sq(1.02), idx=1),                # spread opens (PB expensive)
        v3_log(PB, 11, "0xclose", sq(1.0), sender=COMP, recip=COMP),   # PB falls back: the closer
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=30)], name="w21_" + ("ab" if order[0] == PA else "ba"))
    assert len(eps) == 1
    assert eps[0]["close_tx"] == "0xclose" and eps[0]["is_competitor_close"] is True


def test_close_tx_is_the_last_transition_into_closed_state_within_a_block(tmp_path: Path):
    """Partial closes, a dip-and-reopen and a trailing touch inside one block: the closer is the tx after which
    the spread stays <= hurdle until block end; later logs that keep it closed do not take the blame."""
    logs = seed(9) + [v3_log(PB, 10, "0xopen", sq(1.02))] + [
        v3_log(PB, 11, "0xt1", sq(1.00), idx=0),    # closes
        v3_log(PB, 11, "0xt2", sq(1.03), idx=1),    # reopens (and widens)
        v3_log(PB, 11, "0xt3", sq(1.001), idx=2),   # closes again  <- true closer
        v3_log(PA, 11, "0xt4", sq(1.0), idx=3),     # touches a leg afterwards, still closed
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=1, hi=30)], name="lasttrans")
    assert len(eps) == 1 and eps[0]["close_tx"] == "0xt3" and eps[0]["close_block"] == 11
    # two partial moves: only the second reaches the hurdle
    logs2 = seed(9) + [v3_log(PB, 10, "0xopen", sq(1.02))] + [
        v3_log(PB, 11, "0xp1", sq(1.012), idx=0),   # excess still > 0
        v3_log(PB, 11, "0xp2", sq(1.0005), idx=1),  # gap 5 bps < hurdle 10 -> closes
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs2, lo=1, hi=30)], name="partial")
    assert eps[0]["close_tx"] == "0xp2"


def test_open_tx_is_the_tx_that_opened_the_spread_for_good(tmp_path: Path):
    """The opener is the tx after which the spread stays above the hurdle until block end (not just the last log)."""
    logs = seed(90) + [
        v3_log(PB, 100, "0xp1", sq(1.012), idx=0),    # gap 120 bps > 10  -> opens ...
        v3_log(PB, 100, "0xp2", sq(1.0), idx=1),      # ... closes again
        v3_log(PB, 100, "0xp3", sq(1.02), idx=2),     # opens for good  <- opener
        v3_log(PB, 100, "0xp4", sq(1.03), idx=3),     # widens
        v3_log(PA, 110, "0xc", sq(1.03)),
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=130)], name="opentx")
    assert len(eps) == 1 and eps[0]["open_block"] == 100 and eps[0]["open_tx"] == "0xp3"
    # two partial moves: the spread only exceeds the hurdle after the second
    logs2 = seed(90) + [v3_log(PB, 100, "0xq1", sq(1.0005), idx=0), v3_log(PB, 100, "0xq2", sq(1.02), idx=1), v3_log(PA, 110, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs2, lo=80, hi=130)], name="opentx2")
    assert eps[0]["open_tx"] == "0xq2"


def test_equal_price_closes_episode_and_records_nonpositive_plus3_value(tmp_path: Path):
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 103, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=130)], name="eq")
    e = eps[0]
    assert (e["open_block"], e["close_block"], e["duration_blocks"]) == (100, 103, 3)
    assert e["alive_end_of_plus3"] is False and e["alive_at_plus_3"] is False
    assert e["excess_at_plus3_block"] == 103 and e["excess_bps_at_plus_3"] <= 0       # closing evaluation, hurdle only


def test_w12_alive_end_of_plus3_definition_on_sparse_blocks(tmp_path: Path):
    def run(close_blk: int, name: str):
        logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, close_blk, "0xc", sq(1.02))]
        return run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=130)], name=name)

    _, s103, e103, _ = run(103, "w12_103")
    _, s104, e104, _ = run(104, "w12_104")
    assert e103[0]["alive_end_of_plus3"] is False and e103[0]["duration_blocks"] == 3
    assert e104[0]["alive_end_of_plus3"] is True and e104[0]["duration_blocks"] == 4
    assert e104[0]["excess_at_plus3_block"] == 100 and math.isclose(e104[0]["excess_bps_at_plus_3"], 190.0, abs_tol=0.1)
    assert s103["segments"]["MAINSTREAM"]["alive_at_plus_3_count"] == 0
    assert s104["segments"]["MAINSTREAM"]["alive_at_plus_3_count"] == 1
    assert s104["segments"]["MAINSTREAM"]["duration_p50"] == 4.0


def test_w26_plus3_value_is_last_evaluation_when_pair_idle_at_open_plus_3(tmp_path: Path):
    pools = dict(POOLS_AB, **{PC: v3pool(WETH_ADDR, X_TOK)})
    logs = seed(90) + [
        v3_log(PB, 100, "0xo", sq(1.02)),
        v3_log(PA, 101, "0xmid", sq(1.012)),                 # evaluated: still open (gap ~79 bps, excess ~69)
    ] + [v3_log(PC, b, f"0xf{b}", sq(1.0)) for b in range(102, 111)] + [v3_log(PA, 111, "0xcl", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=80, hi=130)], name="w26")
    e = [x for x in eps if x["pair"].startswith("WETH/USDG")][0]
    assert e["alive_end_of_plus3"] is True and e["duration_blocks"] == 11
    assert e["excess_at_plus3_block"] == 101               # last evaluation <= open+3, though nothing happened at block 103
    assert e["excess_bps_at_plus_3"] is not None and 65.0 < e["excess_bps_at_plus_3"] < 75.0


def test_w25_eof_right_censored_known_alive_counts_in_denominator(tmp_path: Path):
    """Observed alive for 10 blocks then the capture ends: known-alive (+3), not excluded from the denominator."""
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=110)], name="w25")
    e = eps[0]
    assert e["censored"] is True and e["right_censored"] is True and e["censor_reason"] == "eof"
    assert e["observed_until_block"] == 110 and e["duration_blocks"] == 11 and e["duration_is_lower_bound"] is True
    assert e["alive_at_plus_3"] is True
    s = summ["segments"]["MAINSTREAM"]
    assert s["alive_known_count"] == 1 and s["alive_at_plus_3_count"] == 1 and s["alive_at_plus_3_ratio_pct"] == 100.0
    assert s["uncensored_count"] == 0 and s["right_censored_count"] == 1


def test_w3b_eof_with_short_observation_is_undecided_and_excluded(tmp_path: Path):
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=102)], name="w3b")
    e = eps[0]
    assert e["censored"] is True and e["right_censored"] is True and e["alive_at_plus_3"] is None
    s = summ["segments"]["MAINSTREAM"]
    assert s["alive_known_count"] == 0 and s["alive_at_plus_3_ratio_pct"] is None
    # observed through exactly open+3 => alive at the end of open+3 is known
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=103)], name="w3b2")
    assert eps[0]["alive_at_plus_3"] is True
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=102)], name="w3b3")
    assert eps[0]["alive_at_plus_3"] is None


def test_left_censored_episodes_are_listed_separately_and_never_counted(tmp_path: Path):
    """M-1: an episode whose opening block is a leg's first observation has an unknown true opening: it is written
    out and counted in its own column, but is not part of n, the +3 denominator, durations or profit."""
    logs = [v3_log(PA, 100, "0xa", sq(1.0)), v3_log(PB, 100, "0xb", sq(1.02), idx=1), v3_log(PA, 120, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=90, hi=140)], name="left")
    assert len(eps) == 1 and eps[0]["left_censored"] is True and eps[0]["segment"] == "MAINSTREAM"
    s = summ["segments"]["MAINSTREAM"]
    assert (s["episode_count"], s["uncensored_count"], s["alive_known_count"], s["alive_at_plus_3_count"]) == (0, 0, 0, 0)
    assert s["duration_p50"] is None and s["total_net_profit_approx_usd"] is None and s["closed_count"] == 0
    assert s["left_censored_count"] == 1 and s["left_censored"]["closed_count"] == 1 and s["left_censored"]["alive_at_plus_3_count"] == 1
    assert summ["overall_stats"]["total_episodes"] == 0 and summ["overall_stats"]["total_left_censored"] == 1
    assert summ["overall_stats"]["left_censored_share_pct"] == 100.0
    assert "左截尾（单列）" in rep and "不计入" in rep and "| 1 (+3已知存活 1/1) |" in rep


def test_w31_standing_spread_in_many_coverage_islands_is_not_counted_per_island(tmp_path: Path):
    """The same standing spread re-observed in 30 coverage islands gives 30 left-censored episodes, zero counted."""
    recs = []
    for k in range(30):
        b0 = 1000 + k * 500
        recs.append(rec(UTC, [v3_log(PA, b0, f"0xa{k}", sq(1.0)), v3_log(PB, b0, f"0xb{k}", sq(1.02), idx=1)], lo=b0, hi=b0 + 20))
        recs.append(rec(UTC, [v3_log(PA, b0 + 15, f"0xc{k}", sq(1.0))], lo=b0 + 21, hi=b0 + 40))
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, recs, name="w31")
    s = summ["segments"]["MAINSTREAM"]
    assert len(eps) == 30 and all(e["left_censored"] for e in eps)
    assert s["episode_count"] == 0 and s["alive_known_count"] == 0 and s["alive_and_profitable_count"] == 0
    assert s["left_censored_count"] == 30 and summ["integrity"]["data_gaps_count"] == 29


def test_gap_forgets_first_observation_so_next_block_is_left_censored(tmp_path: Path):
    """M07d: after a coverage hole both pools are first-observed again; a spread appearing there is left-censored."""
    first = rec(UTC, seed(90), lo=80, hi=100)
    second = rec(UTC, [v3_log(PA, 205, "0xa", sq(1.0)), v3_log(PB, 205, "0xb", sq(1.02), idx=1), v3_log(PA, 230, "0xc", sq(1.02))], lo=200, hi=260)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [first, second], name="gapleft")
    assert summ["integrity"]["data_gaps_count"] == 1
    assert len(eps) == 1 and eps[0]["open_block"] == 205 and eps[0]["left_censored"] is True
    # same data without the hole: PA/PB were observed before -> NOT left-censored
    one = rec(UTC, seed(90) + [v3_log(PA, 205, "0xa", sq(1.0)), v3_log(PB, 205, "0xb", sq(1.02), idx=1), v3_log(PA, 230, "0xc", sq(1.02))], lo=80, hi=260)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [one], name="nogapleft")
    assert eps[0]["left_censored"] is False and summ["segments"]["MAINSTREAM"]["episode_count"] == 1


def test_gaps_are_judged_on_the_union_of_all_runs_not_per_run(tmp_path: Path):
    """C: run A has a hole (201-299) that run B covers (with no logs): no gap, the episode survives it."""
    run_a = [rec(UTC, seed(100) + [v3_log(PB, 150, "0xo", sq(1.02))], lo=100, hi=200),
             rec(UTC, [v3_log(PA, 350, "0xc", sq(1.02))], lo=300, hi=400)]
    run_b = [rec("2026-01-01T00:00:00Z", [], lo=201, hi=299)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"run_a": run_a, "run_b": run_b}, name="union")
    assert summ["integrity"]["data_gaps_count"] == 0 and summ["coverage"]["holes_count"] == 0
    assert len(eps) == 1 and (eps[0]["open_block"], eps[0]["close_block"], eps[0]["censored"]) == (150, 350, False)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"run_a": run_a}, name="union_missing")
    assert summ["integrity"]["data_gaps_count"] == 1 and eps[0]["censored"] is True and eps[0]["observed_until_block"] == 200


def test_two_segments_starting_on_the_same_block_are_ordered_by_logindex(tmp_path: Path):
    """Both segments activate together with first logs on block 100 (idx 1 in run_x, idx 0 in run_y)."""
    base = [rec(UTC, seed(90) + [v3_log(PB, 95, "0xopen", sq(1.02))], lo=80, hi=99)]
    x = [rec(UTC, [v3_log(PB, 100, "0xtx2", sq(1.0005), idx=1)], lo=100, hi=100)]
    y = [rec(UTC, [v3_log(PB, 100, "0xtx1", sq(1.0), idx=0)], lo=100, hi=130)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, {"run_0": base, "run_x": x, "run_y": y}, name="samestart")
    assert len(eps) == 1 and eps[0]["close_block"] == 100 and eps[0]["close_tx"] == "0xtx1"


def test_hole_after_the_last_log_still_truncates_before_eof(tmp_path: Path):
    """Coverage [80,120] then an EMPTY window [200,260]: the episode is cut by the hole (alive through 120), not by EOF."""
    first = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))], lo=80, hi=120)
    tail = rec(UTC, [], lo=200, hi=260)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [first, tail], name="tailhole")
    e = eps[0]
    assert e["censored"] and e["censor_reason"] == "coverage_gap" and e["right_censored"] is False and e["observed_until_block"] == 120
    assert summ["coverage"]["holes_count"] == 1 and summ["integrity"]["data_gaps_count"] == 1


def test_estimate_direction_native_eth_v4_leg_equals_v3_leg(tmp_path: Path):
    """N11 / W35: a V4 leg with native ETH as token0 (reversed vs the sorted pair) estimates exactly like the V3 leg."""
    X = "0x" + "01" * 20
    assert X < WETH_ADDR
    p3a, p3b, p4 = "0x" + "c1" * 20, "0x" + "c2" * 20, "0x" + "42" * 32
    meta3 = v3pool(X, WETH_ADDR)
    meta4 = {"token0": "0x" + "00" * 20, "token1": X, "fee": 500, "hooks": "0x" + "00" * 20, "venue": "uniswap_v4", "is_v4": True, "status": "RESOLVED"}
    L, p = 10**20, 1e-3                                      # pair price: WETH per X (raw)
    st_a = {"liquidity": L, "sqrtPriceX96": sq(p)}
    st_b = {"liquidity": L, "sqrtPriceX96": sq(p * 1.02)}
    st_4 = {"liquidity": L, "sqrtPriceX96": sq(1 / p)}               # token1/token0 = X per ETH: inverse orientation of the pair price
    ep = {"pool_a": p3a, "pool_b": p3b, "tokens": [X, WETH_ADDR]}
    same = estimate_trade_and_profit(ep, {p3a: meta3, p3b: meta3}, {p3a: st_a, p3b: st_b}, 2600.0, 0.003, 100.0)
    # the reversed V4 leg is the CHEAP leg (pool_a): its sqrtP scales the whole model, so a wrong orientation changes the result
    rev = estimate_trade_and_profit(dict(ep, pool_a=p4), {p4: meta4, p3b: meta3}, {p4: st_4, p3b: st_b}, 2600.0, 0.003, 100.0)
    assert same[0] is not None and same == rev
    # ... and as the thin leg that sets the +-1% cap (large excess)
    st_thin = {"liquidity": L // 10, "sqrtPriceX96": sq(1 / (p * 1.02))}
    thin_v3 = {"liquidity": L // 10, "sqrtPriceX96": sq(p * 1.02)}
    cap_same = estimate_trade_and_profit(ep, {p3a: meta3, p3b: meta3}, {p3a: st_a, p3b: thin_v3}, 2600.0, 0.003, 3000.0)
    cap_rev = estimate_trade_and_profit(dict(ep, pool_b=p4), {p3a: meta3, p4: meta4}, {p3a: st_a, p4: st_thin}, 2600.0, 0.003, 3000.0)
    assert cap_same[0] is not None and cap_same == cap_rev


def test_overall_duration_percentiles_are_asserted_on_a_mixed_distribution(tmp_path: Path):
    """N19: nine episodes lasting 5 blocks and one lasting 50: overall p50 = 5, p90 = 9.5 (linear interpolation)."""
    logs = seed(50)
    b = 100
    for i, dur in enumerate([5] * 9 + [50]):
        logs += [v3_log(PB, b, f"0xo{i}", sq(1.02)), v3_log(PB, b + dur, f"0xc{i}", sq(1.0))]
        b += 100
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=40, hi=b + 50)], name="pctl")
    s = summ["segments"]["MAINSTREAM"]
    assert s["episode_count"] == 10 and s["duration_p50"] == 5.0 and math.isclose(s["duration_p90"], 9.5)
    assert summ["overall_stats"]["duration_p50"] == 5.0 and math.isclose(summ["overall_stats"]["duration_p90"], 9.5)


def test_w4_w6b_v2_swap_only_capture_is_excluded_and_disclosed(tmp_path: Path):
    f1, f2 = "0x" + "aa" * 20, "0x" + "bb" * 20
    pools = {PA: v2pool(WETH_ADDR, USDG_ADDR, f1), PB: v2pool(WETH_ADDR, USDG_ADDR, f2), PC: v2pool(WETH_ADDR, X_TOK, f1)}
    logs = [v2_swap_log(PA, 10, "0xt1", 10**6, 0, 0, 996000), v2_swap_log(PB, 10, "0xt2", 0, 1004010, 10**6, 0, idx=1)]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=30)], name="w4")
    assert eps == []
    assert sc.pool_price_unreliable == {PA, PB}
    ex = summ["exclusions"]
    assert (ex["v2_pools_in_registry"], ex["v2_pools_with_sync_observed"], ex["v2_pools_swap_only_excluded"], ex["v2_pools_unobserved"]) == (3, 0, 2, 1)
    assert summ["segments"]["OTHER_V2"]["observable"] is False
    assert "不可观测" in rep and "OTHER_V2" in rep and "只有 Swap 无 Sync" in rep


def test_v2_sync_reserves_episode_with_state_open_estimate(tmp_path: Path):
    f1, f2 = "0x" + "aa" * 20, "0x" + "bb" * 20
    # registry tokens address-sorted like real V2: token0 = WETH (lower address)
    pools = {PA: v2pool(WETH_ADDR, USDG_ADDR, f1), PB: v2pool(WETH_ADDR, USDG_ADDR, f2)}
    # reserve0 = WETH (1e21 = 1000 ETH), reserve1 = USDG raw (6 dec)
    logs = [
        v2_sync_log(PA, 10, 10**21, 2_600_000 * 10**6, "0xs1"), v2_sync_log(PB, 10, 10**21, 2_600_000 * 10**6, "0xs2", idx=1),
        v2_sync_log(PB, 20, 10**21 - 10**20, 3_000_000 * 10**6, "0xopen"),     # B pays more USDG per WETH
        v2_sync_log(PB, 30, 10**21, 2_600_000 * 10**6, "0xclose"),
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=60)], name="v2sync")
    assert len(eps) == 1
    e = eps[0]
    assert e["segment"] == "OTHER_V2"
    assert e["pool_a"] == PA and e["pool_b"] == PB      # A is cheap
    assert e["state_open"][PB]["reserve1"] == 3_000_000 * 10**6   # open snapshot, not the post-close reserves
    assert e["est_net_profit_approx_usd"] is not None and e["est_net_profit_approx_usd"] > 0
    assert summ["exclusions"]["v2_pools_with_sync_observed"] == 2
    assert summ["segments"][e["segment"]]["observable"] is True


def test_w8_single_segment_stream_keeps_one_source_open_and_nothing_buffered(tmp_path: Path):
    logs = [v3_log(PA, 1000 + i, f"0xtx{i}", sq(1.0)) for i in range(600)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=1000, hi=1600)], name="w8")
    assert sc.max_active_sources == 1 and sc._blocks_flushed == 600 and sc.buffered_segments == 0
    assert sc.active_episodes == {} and sc.last_block_processed == 1599


def test_dedup_removed_and_conflicting_hash(tmp_path: Path):
    """M33/M34: duplicates and removed logs are ignored; the same block with two blockHashes is flagged."""
    open_log = v3_log(PB, 100, "0xo", sq(1.02))
    removed = dict(v3_log(PA, 105, "0xrm", sq(1.02)), removed=True)
    dup = dict(open_log)
    recs = [rec(UTC, seed(90) + [open_log, dup, removed], lo=80, hi=130)]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, recs, name="dedup")
    assert summ["integrity"]["duplicate_logs_ignored"] == 1 and summ["integrity"]["removed_logs_ignored"] == 1
    assert len(eps) == 1 and eps[0]["censored"] is True            # removed PA log did not close it
    # two blockHashes for one block number: counted as bad data -> fail-closed
    a = dict(v3_log(PA, 100, "0xa", sq(1.0)), blockHash="0x" + "11" * 32)
    b = dict(v3_log(PB, 100, "0xb", sq(1.0), idx=1), blockHash="0x" + "22" * 32)
    with pytest.raises(RuntimeError, match="conflicting"):
        run_census_test(tmp_path, POOLS_AB, [rec(UTC, [a, b], lo=90, hi=110)], name="conflict")


def test_corrupt_log_thresholds_apply_to_small_samples_too(tmp_path: Path):
    """W9/W28/M36: one bad log of three aborts; one bad of 5000 passes and is reported; 10 bad abort at any ratio."""
    bad = {"address": PA, "blockNumber": "0xZZ", "transactionHash": "0xbad", "logIndex": "0x0", "topics": [V3SW], "data": "0x" + "00" * 32}
    small = [rec(UTC, [v3_log(PA, 10, "0xi1", sq(1.0)), v3_log(PB, 10, "0xi2", sq(1.02), idx=1)], lo=1, hi=30)]
    small[0]["payload_json"]["result"].insert(1, bad)
    with pytest.raises(RuntimeError, match="Bad data"):
        run_census_test(tmp_path, POOLS_AB, small, name="bad_small")
    big_logs = [v3_log(PA, 1000 + i, f"0xt{i}", sq(1.0)) for i in range(5000)]
    r_big = rec(UTC, big_logs, lo=1000, hi=7000)
    r_big["payload_json"]["result"].append(bad)       # corrupt entry at the end of the response
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [r_big], name="bad_big")
    assert summ["integrity"]["corrupt_logs_count"] == 1 and summ["integrity"]["total_logs_processed"] == 5001
    assert "坏 log 1 条" in rep
    many = rec(UTC, [], lo=1, hi=5)
    many["payload_json"]["result"] = big_logs[:200000] and [v3_log(PA, 1000 + i, f"0xu{i}", sq(1.0)) for i in range(100000)]
    many["params_summary"] = "[fromBlock=0x3e8, toBlock=0x30d40]"
    many["payload_json"]["result"] += [dict(bad) for _ in range(10)]
    with pytest.raises(RuntimeError, match="Bad data"):
        run_census_test(tmp_path, POOLS_AB, [many], name="bad_many")
    # unparsable JSON record next to a good one (counted by the index pre-scan, applies to the selected segments)
    root = tmp_path / "raw_badjson" / "run_01"
    root.mkdir(parents=True)
    (root / "segment_000000.jsonl").write_text(json.dumps(rec(UTC, seed(90), lo=80, hi=100)) + "\n" + '{"method": "eth_getLogs", broken\n')
    regp = tmp_path / "reg_badjson.json"
    regp.write_text(json.dumps({"pools": POOLS_AB}))
    with pytest.raises(RuntimeError, match="Bad data"):
        RemoteCensusScanner(regp, root.parent, tmp_path / "o_badjson").run_census()


def test_blockhash_conflicts_are_judged_by_ratio_not_absolute_count(tmp_path: Path):
    """B: the absolute limit (10) applies to parse failures only; 12 conflicting hashes among 20,000 logs pass."""
    logs = [dict(v3_log(PA, 1000 + i, f"0xt{i}", sq(1.0)), blockHash="0x" + "11" * 32) for i in range(20000)]
    for i in range(12):
        logs.append(dict(v3_log(PA, 1000 + i, f"0xconf{i}", sq(1.0), idx=5), blockHash="0x" + "22" * 32))
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=1000, hi=21100)], name="conf_ratio")
    assert summ["integrity"]["conflicting_blockhash_logs"] == 12
    # ... but 12 parse failures abort at any ratio, and a high conflict ratio aborts too
    many = [v3_log(PA, 1000 + i, f"0xu{i}", sq(1.0)) for i in range(20000)]
    r = rec(UTC, many, lo=1000, hi=21100)
    r["payload_json"]["result"] += [{"address": PA, "blockNumber": "0xZZ", "topics": [], "data": "0x"} for _ in range(10)]
    with pytest.raises(RuntimeError, match="Bad data"):
        run_census_test(tmp_path, POOLS_AB, [r], name="conf_abs")


def test_memory_limit_is_enforced_fail_closed(tmp_path: Path):
    """M24: --max-rss-mb is checked per segment (peak RSS)."""
    with pytest.raises(MemoryError):
        run_census_test(tmp_path, POOLS_AB, [rec(UTC, seed(90))], name="mem", max_rss_mb=0.001)
    run_census_test(tmp_path, POOLS_AB, [rec(UTC, seed(90))], name="mem_ok", max_rss_mb=10**9)


def test_w15_token_orientation_and_price_inversion(tmp_path: Path):
    pools = {PA: v3pool(WETH_ADDR, USDG_ADDR), PD: v3pool(USDG_ADDR, WETH_ADDR)}
    logs_a = [v3_log(PA, 10, "0xa", sq(2.0)), v3_log(PD, 10, "0xb", sq(0.5), idx=1)]
    _, _, eps_a, _ = run_census_test(tmp_path, pools, [rec(UTC, logs_a, lo=1, hi=20)], name="w15a")
    assert eps_a == []                                          # identical economic price
    logs_b = [v3_log(PA, 10, "0xa", sq(2.0)), v3_log(PD, 10, "0xb", sq(0.5 * 0.95), idx=1)]
    _, _, eps_b, _ = run_census_test(tmp_path, pools, [rec(UTC, logs_b, lo=1, hi=20)], name="w15b")
    assert len(eps_b) == 1 and eps_b[0]["pool_a"] == PA and eps_b[0]["gap_bps"] > 500.0


# ===========================================================================
# V4 dynamic fee: RAWGAP statistic, hurdles, fee observed from events
# ===========================================================================

def test_w11_hurdles_static_dynamic_and_v3(tmp_path: Path):
    p_static, p_dyn, p_3000 = "0x" + "41" * 32, "0x" + "42" * 32, "0x" + "43" * 32
    pools = {p_static: v4pool(0, "0x" + "11" * 20), p_dyn: v4pool(0x800000), p_3000: v4pool(3000), PA: v3pool(WETH_ADDR, USDG_ADDR, 500)}
    regp = tmp_path / "reg_w11.json"
    regp.write_text(json.dumps({"pools": pools}))
    sc = RemoteCensusScanner(regp, tmp_path, tmp_path / "out_w11")
    assert sc.pool_fees[p_static] == 0.0
    assert sc.pool_fees[p_3000] == 30.0
    assert sc.pool_fees[PA] == 5.0
    assert p_dyn in sc.dyn_v4_pools and sc.pool_fees[p_dyn] == 0.0     # NOT 83886 bps: no silent masking
    assert sc.pool_unreliable_reasons[p_static] == ["V4_HOOKS_MAY_ALTER_FEE"]


def test_w23_dynamic_fee_v4_goes_to_rawgap_with_unknown_hurdle(tmp_path: Path):
    p4 = "0x" + "42" * 32
    pools = {p4: v4pool(0x800000, "0x" + "11" * 20), PA: v3pool(WETH_ADDR, USDG_ADDR)}
    logs = [v3_log(PA, 9, "0xseed", sq(1.0)), v4_log(p4, 9, "0xv4seed", sq(1.0), fee_pips=500, idx=1),
            v4_log(p4, 10, "0xv4", sq(1.5), fee_pips=500),                       # 50% raw gap
            v3_log(PA, 40, "0xa2", sq(1.5))]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=60)], name="w23")
    assert len(eps) == 1
    e = eps[0]
    assert e["segment"] == RAWGAP_SEGMENT and e["hurdle_bps"] is None and e["hurdle_status"] == "UNKNOWN"
    assert e["hurdle_unreliable"] is True and e["est_net_profit_approx_usd"] is None and e["est_basis"] == "HURDLE_UNKNOWN_NOT_ESTIMATED"
    assert e["observed_event_fee_bps_a"] is None or e["observed_event_fee_bps_b"] == 5.0 or e["observed_event_fee_bps_a"] == 5.0
    fee_obs = [e["observed_event_fee_bps_a"], e["observed_event_fee_bps_b"]]
    assert 5.0 in fee_obs                                                        # V4 Swap fee pips 500 -> 5.0 bps
    assert (e["open_block"], e["close_block"], e["duration_blocks"]) == (10, 40, 30)
    assert e["rawgap_underlying_segment"] == "V4_DYNAMIC_FEE"
    r = summ["segments"][RAWGAP_SEGMENT]
    assert r["episode_count"] == 1 and r["is_hurdle_unknown"] is True and r["total_net_profit_approx_usd"] is None
    assert r["alive_and_profitable_count"] == 0
    # regular segments see nothing; the regular V4_DYNAMIC_FEE segment is unobservable, not "no opportunity"
    assert summ["segments"]["V4_DYNAMIC_FEE"]["episode_count"] == 0 and summ["segments"]["V4_DYNAMIC_FEE"]["observable"] is False
    assert summ["overall_stats"]["total_episodes"] == 0 and summ["overall_stats"]["rawgap_episodes"] == 1
    assert summ["exclusions"]["v4_dynamic_fee_pools_in_registry"] == 1 and summ["exclusions"]["v4_dynamic_fee_pools_observed"] == 1
    assert "V4_DYNAMIC_FEE_RAWGAP" in rep and "不可观测" in rep and "hurdle 与利润均 UNKNOWN" in rep
    # below the floor nothing opens
    logs_small = [v3_log(PA, 9, "0xseed", sq(1.0)), v4_log(p4, 9, "0xv4seed", sq(1.0), idx=1), v4_log(p4, 10, "0xv4", sq(1.0005))]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs_small, lo=1, hi=60)], name="w23b")
    assert eps == []


# ===========================================================================
# Triangles
# ===========================================================================

def test_w30_triangle_has_state_open_and_loose_upper_bound(tmp_path: Path):
    a = 2600e-12                       # raw USDG per WETH => $2600 / ETH
    p1, p2, p3 = "0x" + "a1" * 20, "0x" + "a2" * 20, "0x" + "a3" * 20
    assert WETH_ADDR < USDG_ADDR < X_TOK
    pools = {
        p1: v3pool(WETH_ADDR, USDG_ADDR), p2: v3pool(USDG_ADDR, X_TOK), p3: v3pool(WETH_ADDR, X_TOK),
    }
    L = 10**17
    logs = [
        v3_log(p1, 9, "0xs1", sq(a), liq=L), v3_log(p2, 9, "0xs2", sq(1.0), liq=L, idx=1), v3_log(p3, 9, "0xs3", sq(a), liq=L, idx=2),
        v3_log(p3, 100, "0xopen", sq(a / 1.02), liq=L),          # WETH->USDG->X->WETH yields 2%
        v3_log(p3, 150, "0xclose", sq(a), liq=L),
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=200)], name="tri")
    tri = [e for e in eps if e["type"] == "TRIANGLE"]
    assert len(tri) == 1
    e = tri[0]
    assert e["segment"] == "TRIANGLE" and (e["open_block"], e["close_block"], e["duration_blocks"]) == (100, 150, 50)
    assert set(e["state_open"]) == {p1, p2, p3} and e["state_open"][p3]["sqrtPriceX96"] == sq(a / 1.02)   # block-end open state
    assert e["est_basis"] == "TRIANGLE_LOOSE_UPPER_BOUND"
    assert e["est_net_profit_approx_usd"] is not None and e["est_profit_approx_usd"] > 0
    assert e["est_net_profit_approx_usd_plus3"] is not None        # alive at +3 -> +3 snapshot estimate present
    assert e["close_tx"] == "0xclose" and e["alive_at_plus_3"] is True
    assert not [x for x in eps if x["type"] == "CROSS_POOL"]


# ===========================================================================
# Stock-hours time source, tax segments
# ===========================================================================

def _stock_registry(tmp_path: Path, token: str) -> Path:
    p = tmp_path / "stock_tokens_detail.json"
    p.write_text(json.dumps({token: {"symbol": "TSLA"}}))
    return p


def test_stock_hours_use_block_timestamp_then_anchors_then_received_utc(tmp_path: Path):
    pools = {PA: v3pool(WETH_ADDR, X_TOK), PB: v3pool(WETH_ADDR, X_TOK)}
    stock = _stock_registry(tmp_path, X_TOK)
    wed_1430 = int(datetime(2026, 9, 23, 14, 30, tzinfo=timezone.utc).timestamp())    # market hours
    wed_2200 = int(datetime(2026, 9, 23, 22, 0, tzinfo=timezone.utc).timestamp())     # off hours

    def logs(ts: int, anchored: bool = True):
        return [v3_log(PA, 90, "0xs1", sq(1.0)), v3_log(PB, 90, "0xs2", sq(1.0), idx=1),
                v3_log(PB, 100, "0xo", sq(1.02), ts=ts if anchored else 0), v3_log(PA, 110, "0xc", sq(1.02))]

    # 1) blockTimestamp present: block time (14:30 UTC) wins although received_utc says 22:00
    _, s1, e1, rep1 = run_census_test(tmp_path, pools, [rec("2026-09-23T22:00:00Z", logs(wed_1430))], name="st1", stock_registry_file=stock)
    assert e1[0]["segment"] == "STOCK_TOKEN_MARKET_HOURS" and e1[0]["open_time_source"] == "block_timestamp"
    assert s1["segments"]["STOCK_TOKEN_MARKET_HOURS"]["observable"] is True
    # 2) opposite
    _, s2, e2, _ = run_census_test(tmp_path, pools, [rec("2026-09-23T14:30:00Z", logs(wed_2200))], name="st2", stock_registry_file=stock)
    assert e2[0]["segment"] == "STOCK_TOKEN_OFF_HOURS" and e2[0]["open_time_source"] == "block_timestamp"
    # 3) no block timestamp, anchors file: block 100 -> 14:30 UTC through interpolation
    anchors = tmp_path / "anchors.json"
    # block 100 maps exactly to wed_1430: anchors (50, t-50), (150, t+50), linear interpolation
    anchors.write_text(json.dumps({"anchors": [[50, wed_1430 - 50], [150, wed_1430 + 50]]}))
    _, s3, e3, _ = run_census_test(tmp_path, pools, [rec("2026-09-23T22:00:00Z", logs(0, anchored=False))], name="st3",
                                   stock_registry_file=stock, block_time_anchors_file=anchors)
    assert e3[0]["segment"] == "STOCK_TOKEN_MARKET_HOURS" and e3[0]["open_time_source"] == "anchors"
    # 4) neither: received_utc is NOT a block time -> STOCK_TOKEN_TIME_UNKNOWN, loudly flagged in the report
    _, s4, e4, rep4 = run_census_test(tmp_path, pools, [rec("2026-09-23T14:30:00Z", logs(0, anchored=False))], name="st4", stock_registry_file=stock)
    assert e4[0]["segment"] == "STOCK_TOKEN_TIME_UNKNOWN" and e4[0]["open_time_source"] == "unknown" and e4[0]["open_block_time"] is None
    assert s4["segments"]["STOCK_TOKEN_TIME_UNKNOWN"]["open_time_source_counts"] == {"unknown": 1}
    assert "【警告】STOCK 两段不可靠" in rep4 and "STOCK_TOKEN_TIME_UNKNOWN" in rep4
    assert "block_timestamp 1 笔" in rep1 and "均有出块时间" in rep1 and "【警告】" not in rep1   # block timestamps present -> reliable
    assert "【警告】" not in run_census_test(tmp_path, pools, [rec(UTC, logs(wed_1430))], name="st5", stock_registry_file=stock,
                                          block_time_anchors_file=anchors)[3]


def test_tax_token_and_tax_unknown_segments_end_to_end(tmp_path: Path):
    t_tax, t_unk = "0x" + "78" * 20, "0x" + "79" * 20
    cache = tmp_path / "tax.json"
    cache.write_text(json.dumps({"tax_results": {
        f"{t_tax}|V3_POOL|0x1": {"status": "SUCCESS", "deficit_bps": 120.0},
        f"{t_unk}|V3_POOL|0x1": {"status": "TAX_PROBE_FAILED", "deficit_bps": None},
    }}))
    pools = {PA: v3pool(WETH_ADDR, t_tax), PB: v3pool(WETH_ADDR, t_tax), PC: v3pool(WETH_ADDR, t_unk), PD: v3pool(WETH_ADDR, t_unk)}
    logs = [v3_log(p, 90, f"0xs{p[-2:]}", sq(1.0), idx=i) for i, p in enumerate((PA, PB, PC, PD))] + [
        v3_log(PB, 100, "0xo1", sq(1.02)), v3_log(PA, 110, "0xc1", sq(1.02)),
        v3_log(PD, 100, "0xo2", sq(1.02), idx=1), v3_log(PC, 110, "0xc2", sq(1.02), idx=1),
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=200)], name="tax", tax_cache_file=cache,
                                         stock_registry_file=_stock_registry(tmp_path, "0x" + "ee" * 20))
    segs = sorted(e["segment"] for e in eps)
    assert segs == ["TAX_TOKEN", "TAX_UNKNOWN"]
    ex = summ["exclusions"]
    assert (ex["tax_tokens"], ex["tax_unknown_tokens"], ex["tax_cache_provided"]) == (1, 1, True)
    assert summ["segments"]["TAX_TOKEN"]["observable"] is True and summ["segments"]["TAX_UNKNOWN"]["observable"] is True
    # no cache -> both segments are unobservable (and say so)
    sc2, summ2, _, rep2 = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=200)], name="tax2",
                                          stock_registry_file=_stock_registry(tmp_path, "0x" + "ee" * 20))
    assert summ2["segments"]["TAX_TOKEN"]["observable"] is False and "未提供税缓存" in rep2


# ===========================================================================
# Report conclusions are data driven (W24, M10, M12)
# ===========================================================================

def _short_lived_logs(n: int, pa: str = PA, pb: str = PB) -> List[Dict[str, Any]]:
    logs = [v3_log(pa, 50, "0xs1", sq(1.0)), v3_log(pb, 50, "0xs2", sq(1.0), idx=1)]
    b = 100
    for i in range(n):
        logs.append(v3_log(pb, b, f"0xo{i}", sq(1.02)))
        logs.append(v3_log(pb, b + 1, f"0xc{i}", sq(1.0)))        # closes next block: duration 1
        b += 5
    return logs


def test_w24_short_lived_unprofitable_segment_gets_no_positive_conclusion(tmp_path: Path):
    logs = _short_lived_logs(25)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=40, hi=400)], name="w24")
    s = summ["segments"]["MAINSTREAM"]
    assert (s["episode_count"], s["alive_at_plus_3_count"], s["alive_and_profitable_count"]) == (25, 0, 0)
    assert s["is_degenerate"] is False and s["alive_at_plus_3_ratio_pct"] == 0.0
    for forbidden in ("相对存活", "套利可能", "深挖候选", "重点关注", "精耕细作", "存在存活时长 >3 块"):
        assert forbidden not in rep
    assert "+3 块末存活 0/25" in rep
    assert "没有任何 episode 同时满足" in rep


def test_report_conclusions_differ_between_datasets(tmp_path: Path):
    """M12: two different datasets with n>=20 produce different conclusion sentences, derived from the numbers."""
    # dataset B: long-lived, large-liquidity, priceable (LOW_TOK/USDG) -> alive at +3 and profitable
    pools = {PA: v3pool(LOW_TOK, USDG_ADDR, 500), PB: v3pool(LOW_TOK, USDG_ADDR, 500)}
    L = 10**13
    logs = [v3_log(PA, 50, "0xs1", sq(1.0), liq=L), v3_log(PB, 50, "0xs2", sq(1.0), liq=L, idx=1)]
    b = 100
    for i in range(25):
        logs.append(v3_log(PB, b, f"0xo{i}", sq(1.02), liq=L))        # 200 bps gap
        logs.append(v3_log(PB, b + 10, f"0xc{i}", sq(1.0), liq=L))    # alive 10 blocks
        b += 20
    sc, summ_b, eps_b, rep_b = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=40, hi=800)], name="dyn_b")
    seg = [s for s in summ_b["segments"].values() if s["episode_count"] == 25][0]
    assert seg["alive_at_plus_3_count"] == 25 and seg["alive_and_profitable_count"] == 25
    assert seg["total_net_profit_approx_usd"] > 0
    assert "没有任何 episode 同时满足" not in rep_b
    assert "出现“+3 块末仍存活且估算净利>0”的有" in rep_b and "25 笔" in rep_b
    # dataset A (W24) has the opposite conclusion
    _, _, _, rep_a = run_census_test(tmp_path, POOLS_AB, [rec(UTC, _short_lived_logs(25), lo=40, hi=400)], name="dyn_a")
    assert rep_a != rep_b
    assert "没有任何 episode 同时满足" in rep_a
    # dataset with nothing at all
    _, _, _, rep_0 = run_census_test(tmp_path, POOLS_AB, [rec(UTC, [])], name="dyn_0")
    assert "没有样本数达到 n>=20" in rep_0 and rep_0 != rep_a


def test_degenerate_n_less_than_20_not_ranked_and_excluded_from_summation(tmp_path: Path):
    """M09/M10: n<20 is DEGENERATE and never precedes a valid segment; it does not enter 3.3 / 4."""
    pools = {PA: v3pool(LOW_TOK, USDG_ADDR, 500), PB: v3pool(LOW_TOK, USDG_ADDR, 500),   # 25 long-lived episodes
             PC: v3pool(WETH_ADDR, X_TOK, 500, "0x" + "77" * 20, "pancakeswap_v3"),
             PD: v3pool(WETH_ADDR, X_TOK, 500, "0x" + "77" * 20, "pancakeswap_v3")}   # 3 episodes (NICHE_V3_FORK)
    L = 10**13
    logs = [v3_log(PA, 50, "0xs1", sq(1.0), liq=L), v3_log(PB, 50, "0xs2", sq(1.0), liq=L, idx=1),
            v3_log(PC, 50, "0xs3", sq(1.0), liq=L, idx=2), v3_log(PD, 50, "0xs4", sq(1.0), liq=L, idx=3)]
    b = 100
    for i in range(25):
        logs += [v3_log(PB, b, f"0xo{i}", sq(1.02), liq=L), v3_log(PB, b + 10, f"0xc{i}", sq(1.0), liq=L)]
        b += 20
    for i in range(3):
        logs += [v3_log(PD, b, f"0xdo{i}", sq(1.02), liq=L), v3_log(PD, b + 10, f"0xdc{i}", sq(1.0), liq=L)]
        b += 20
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=40, hi=b + 50)], name="degen")
    degen = [s for s in summ["segments"].values() if s["episode_count"] == 3][0]
    assert degen["is_degenerate"] is True
    table = [l for l in rep.splitlines() if l.startswith("| `")]
    names = [l.split("`")[1] for l in table]
    valid_name = [s["segment_name"] for s in summ["segments"].values() if s["episode_count"] == 25][0]
    assert names.index(valid_name) < names.index(degen["segment_name"])
    assert "`DEGENERATE`" in rep
    section4 = rep.split("## 4.")[1]
    assert degen["segment_name"] in section4 and "不下结论" in section4      # listed only as "no conclusion"
    assert "n=0，只说明窗口内未出现" in section4                              # empty observable segments are not "thin samples"


# ===========================================================================
# RSS / memory through the main path (W22)
# ===========================================================================

class _ProbeScanner(RemoteCensusScanner):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.samples: Dict[int, int] = {}
        self.sample_at = {5000, 29900}

    def _finalize_block(self, b_num: int, *a: Any, **kw: Any) -> None:
        super()._finalize_block(b_num, *a, **kw)
        if b_num - 100 in self.sample_at:
            self.samples[b_num - 100] = tracemalloc.get_traced_memory()[0]


def test_30000_blocks_memory_growth_through_run_census(tmp_path: Path):
    """Main path (run_census): cross-block txs, episodes opening/closing, 30,000 blocks; tracemalloc CURRENT growth < 5 MB."""
    root = tmp_path / "raw_rss" / "run_01"
    root.mkdir(parents=True)
    n_blocks = 30000
    with open(root / "segment_000000.jsonl", "w") as f:
        f.write(json.dumps(rec(UTC, seed(99), lo=90, hi=99)) + "\n")
        for start in range(0, n_blocks, 500):
            logs: List[Dict[str, Any]] = []
            for i in range(start, start + 500):
                blk = 100 + i
                tx = f"0xtx{i // 2}"                       # every tx spans two consecutive blocks
                phase = i % 10
                if phase == 0:
                    logs.append(v3_log(PB, blk, tx, sq(1.02), idx=0))        # opens a spread
                elif phase == 5:
                    logs.append(v3_log(PA, blk, tx, sq(1.02), idx=0))        # closes it
                    logs.append(v3_log(PB, blk, tx, sq(1.02), idx=1))
                elif phase == 6:
                    logs.append(v3_log(PA, blk, tx, sq(1.0), idx=0))
                    logs.append(v3_log(PB, blk, tx, sq(1.0), idx=1))
                else:
                    logs.append(v3_log(PA, blk, tx, sq(1.0 if phase < 5 else 1.0), idx=0))
            f.write(json.dumps(rec(UTC, logs, lo=100 + start, hi=100 + start + 499)) + "\n")
    regp = tmp_path / "reg_rss.json"
    regp.write_text(json.dumps({"pools": POOLS_AB}))
    tracemalloc.start()
    try:
        sc = _ProbeScanner(regp, root.parent, tmp_path / "out_rss")
        summ = sc.run_census()
        growth = sc.samples[29900] - sc.samples[5000]
    finally:
        tracemalloc.stop()
    print(f"\n[tracemalloc current] block 5000: {sc.samples[5000] / 1e6:.2f} MB, block 29900: {sc.samples[29900] / 1e6:.2f} MB, growth {growth / 1e6:.3f} MB")
    assert summ["segments"]["MAINSTREAM"]["episode_count"] >= 2900          # episodes really flowed through the engine
    assert summ["segments"]["MAINSTREAM"]["uncensored_count"] >= 2900
    assert sc.max_active_sources == 1 and sc.buffered_segments == 0
    assert growth < 5 * 1024 * 1024
    assert get_current_rss_mb() > 0


def test_w13_unpriceable_episode_is_null_not_zero_in_summary_and_report(tmp_path: Path):
    t1, t2 = "0x" + "71" * 20, "0x" + "72" * 20
    pools = {PA: v3pool(t1, t2), PB: v3pool(t1, t2)}
    logs = [v3_log(PA, 90, "0xs1", sq(1.0)), v3_log(PB, 90, "0xs2", sq(1.0), idx=1),
            v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 110, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=80, hi=130)], name="w13")
    e = eps[0]
    assert e["est_net_profit_approx_usd"] is None and e["est_net_profit_approx_usd_plus3"] is None
    s = summ["segments"]["LONGTAIL_OTHER"]
    assert (s["alive_at_plus_3_count"], s["alive_priced_count"], s["alive_unpriceable_count"], s["open_unpriceable_count"]) == (1, 0, 1, 1)
    assert s["total_net_profit_approx_usd"] is None and summ["overall_stats"]["total_net_profit_approx_usd"] is None
    assert summ["overall_stats"]["alive_unpriceable_total"] == 1
    assert "$0.0000" not in rep


def test_w22_duplicates_across_many_runs_use_per_block_dedup_only(tmp_path: Path):
    """Three runs hold the same 2000 logs: 4000 duplicates dropped by the per-block set, results identical to one run."""
    logs = [v3_log(PA, 1000 + i, f"0xtx{i}", sq(1.0)) for i in range(2000)]
    runs = {f"run_{k}": [rec(UTC, list(logs), lo=1000, hi=3000)] for k in range(3)}
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, runs, name="w22")
    assert summ["integrity"]["duplicate_logs_ignored"] == 4000 and summ["integrity"]["max_open_segments_used"] == 3
    assert not hasattr(sc, "dedup") and not hasattr(sc, "seen_logs")
    assert sc._blocks_flushed == 2000


def test_dynamic_fee_forks_and_hooks_flag_hurdle_unreliable(tmp_path: Path):
    dyn_factory = "0x5481864ddd46a2d798df0925c23b7846e776e5e3"
    pools = {PA: v3pool(WETH_ADDR, USDG_ADDR, 3000, dyn_factory, "other_v3_factory_0x5481864d"),
             PB: v3pool(WETH_ADDR, USDG_ADDR, 3000, dyn_factory, "other_v3_factory_0x5481864d")}
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 110, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=80, hi=130)], name="dynfork")
    e = eps[0]
    assert e["segment"] == "DYNFEE_V3_FORK" and e["hurdle_unreliable"] is True and e["hurdle_unreliable_reasons"] == ["DYNFEE_V3_FORK"]
    assert e["hurdle_status"] == "REGISTRY" and e["hurdle_bps"] == 60.0
    assert summ["segments"]["DYNFEE_V3_FORK"]["hurdle_unreliable_count"] == 1
    assert "hurdle 不可信" in rep
    # plain Uniswap pools are not flagged
    sc, summ, eps, _ = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=130)], name="plain")
    assert eps[0]["hurdle_unreliable"] is False and eps[0]["hurdle_unreliable_reasons"] == []


def test_v2_swap_execution_price_never_overrides_sync_reserves(tmp_path: Path):
    """M38: a Swap log after the Sync in the same tx must not replace the reserve-based price."""
    f1, f2 = "0x" + "aa" * 20, "0x" + "bb" * 20
    pools = {PA: v2pool(WETH_ADDR, USDG_ADDR, f1), PB: v2pool(WETH_ADDR, USDG_ADDR, f2)}
    r = 2_600_000 * 10**6
    logs = [
        v2_sync_log(PA, 10, 10**21, r, "0xs1"), v2_sync_log(PB, 10, 10**21, r, "0xs2", idx=1),
        v2_sync_log(PB, 20, 10**21, r, "0xt", idx=0),                      # same reserves
        v2_swap_log(PB, 20, "0xt", 0, 10**9, 10**17, 0, idx=1),            # exec price far from the pool price
    ]
    sc, summ, eps, rep = run_census_test(tmp_path, pools, [rec(UTC, logs, lo=1, hi=60)], name="v2swapafter")
    assert eps == []
    assert sc.pool_prices[PB] == sc.pool_prices[PA]


def test_triangles_with_dynamic_fee_v4_leg_are_excluded_and_counted(tmp_path: Path):
    p1, p3 = "0x" + "a1" * 20, "0x" + "a3" * 20
    p_dyn = "0x" + "42" * 32
    pools = {
        p1: v3pool(WETH_ADDR, USDG_ADDR),
        p_dyn: v4pool(0x800000, tok0=USDG_ADDR, tok1=X_TOK),
        p3: v3pool(WETH_ADDR, X_TOK),
    }
    regp = tmp_path / "reg_tri_dyn.json"
    regp.write_text(json.dumps({"pools": pools}))
    sc = RemoteCensusScanner(regp, tmp_path, tmp_path / "o")
    assert sc.triangles_total == 1 and sc.triangles_excluded_dynfee == 1 and sc.triangles == []
    ex = sc._build_exclusions()
    assert (ex["triangles_total"], ex["triangles_excluded_dynamic_fee"]) == (1, 1)
    pools_ok = dict(pools, **{p_dyn: v3pool(USDG_ADDR, X_TOK)})
    regp.write_text(json.dumps({"pools": pools_ok}))
    sc2 = RemoteCensusScanner(regp, tmp_path, tmp_path / "o2")
    assert sc2.triangles_total == 1 and sc2.triangles_excluded_dynfee == 0 and len(sc2.triangles) == 1


def test_same_block_logs_are_replayed_in_logindex_order_not_arrival_order(tmp_path: Path):
    """M62: the closer of a block is decided by logIndex order even when records deliver the logs reversed."""
    first = rec(UTC, seed(90) + [v3_log(PB, 100, "0xo", sq(1.02))], lo=80, hi=100)
    # block 101: idx 1 (tx2) arrives in record 2, idx 0 (tx1) arrives in record 3
    r2 = rec(UTC, [v3_log(PB, 101, "0xtx2", sq(1.0005), idx=1)], lo=101, hi=101)
    r3 = rec(UTC, [v3_log(PB, 101, "0xtx1", sq(1.0), idx=0)], lo=101, hi=130)
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [first, r2, r3], name="idxorder")
    # replay: tx1 (idx0) -> price 1.0 (closed) ; tx2 (idx1) -> 1.0005 (still closed, gap 5 bps < hurdle)
    assert len(eps) == 1 and eps[0]["close_block"] == 101 and eps[0]["close_tx"] == "0xtx1"


def _reference_census(blocks: Dict[int, List[Tuple[int, str, str, float]]], pools_: List[str], hurdle_bps: float, seed_block: int,
                      hi_block: int) -> List[Tuple[str, str, int, Optional[int], Optional[str], Optional[str]]]:
    """Naive dense reference: every block, every ordered pool pair, per-log replay for the opener and the closer."""
    price: Dict[str, float] = {}
    for p_ in pools_:
        price[p_] = (sq(1.0) / S0) ** 2
    active: Dict[Tuple[str, str], Tuple[int, str]] = {}
    out: List[Tuple[str, str, int, Optional[int], Optional[str], Optional[str]]] = []

    def excess(pr: Dict[str, float], c: str, e: str) -> float:
        return (pr[e] - pr[c]) / pr[c] * 10000.0 - hurdle_bps

    for b in sorted(blocks):
        before = dict(price)
        events: List[Tuple[str, str, Dict[str, float]]] = []
        for _idx, p_, tx, sqrtp_price in sorted(blocks[b]):
            price[p_] = (sq(sqrtp_price) / S0) ** 2
            events.append((p_, tx, dict(price)))
        def transition(c: str, e: str, positive: bool) -> str:
            seq = [(tx, excess(snap, c, e)) for p_, tx, snap in events if p_ in (c, e)]
            k = len(seq) - 1
            while k > 0 and ((seq[k - 1][1] > 0) if positive else (seq[k - 1][1] <= 0)):
                k -= 1
            return seq[k][0]

        # close
        for (c, e), (ob, otx) in list(active.items()):
            if excess(price, c, e) <= 0:
                out.append((c, e, ob, b, otx, transition(c, e, False)))
                del active[(c, e)]
        # open
        for i_, p1 in enumerate(pools_):
            for p2 in pools_[i_ + 1:]:
                if price[p1] == price[p2]:
                    continue
                c, e = (p1, p2) if price[p1] < price[p2] else (p2, p1)
                if excess(price, c, e) > 0 and (c, e) not in active:
                    active[(c, e)] = (b, transition(c, e, True))
    for (c, e), (ob, otx) in active.items():
        out.append((c, e, ob, None, otx, None))
    return sorted(out, key=lambda t: (t[2], t[0], t[1]))


@pytest.mark.parametrize("seed_", list(range(12)))
def test_randomized_sparse_blocks_match_dense_reference(tmp_path: Path, seed_: int):
    """Randomised sparse-block streams (3 same-pair pools, several txs per block, price changes that open, close
    and reverse spreads): the engine's episodes and close txs equal a naive dense per-block reference."""
    import random
    rnd = random.Random(seed_)
    pools3 = [PA, PB, PC]
    meta = {p_: v3pool(WETH_ADDR, USDG_ADDR, 500) for p_ in pools3}
    levels = [1.0, 1.0, 1.004, 1.0125, 1.02, 0.985, 1.03]
    blocks: Dict[int, List[Tuple[int, str, str, float]]] = {}
    for b in sorted(rnd.sample(range(100, 400), 90)):
        n = rnd.choice([1, 1, 2, 3])
        blocks[b] = [(i, rnd.choice(pools3), f"0xtx{b}_{i}", rnd.choice(levels)) for i in range(n)]
    logs = [v3_log(p_, 90, f"0xs{k}", sq(1.0), idx=k) for k, p_ in enumerate(pools3)]
    for b, items in blocks.items():
        for idx, p_, tx, lv in items:
            logs.append(v3_log(p_, b, tx, sq(lv), idx=idx))
    sc, summ, eps, rep = run_census_test(tmp_path, meta, [rec(UTC, logs, lo=90, hi=420)], name=f"rand{seed_}")
    got = sorted(
        [(e["pool_a"], e["pool_b"], e["open_block"], None if e["censored"] else e["close_block"], e["open_tx"],
          None if e["censored"] else e["close_tx"])
         for e in eps if e["type"] == "CROSS_POOL"],
        key=lambda t: (t[2], t[0], t[1]),
    )
    ref = _reference_census(blocks, pools3, 10.0, 90, 420)
    assert got == ref
    assert summ["integrity"]["data_gaps_count"] == 0 and len(ref) > 0


def test_cli_main_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import sys
    from tools import remote_census
    raw = tmp_path / "raw" / "run_01"
    raw.mkdir(parents=True)
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 110, "0xc", sq(1.02))]
    (raw / "segment_000000.jsonl").write_text(json.dumps(rec(UTC, logs, lo=80, hi=130)) + "\n")
    regp = tmp_path / "reg.json"
    regp.write_text(json.dumps({"pools": POOLS_AB}))
    out = tmp_path / "out_cli"
    monkeypatch.setattr(sys, "argv", ["remote_census.py", "--raw-root", str(raw.parent), "--registry-file", str(regp),
                                      "--out-dir", str(out), "--start-block", "80", "--end-block", "500", "--max-open-segments", "7", "--rawgap-floor-bps", "15",
                                      "--max-corrupt-logs", "5", "--competitor", COMP])
    remote_census.main()
    summ = json.loads((out / "summary.json").read_text())
    assert summ["segments"]["MAINSTREAM"]["episode_count"] == 1 and summ["integrity"]["max_open_segments_limit"] == 7
    assert summ["coverage"]["requested_block_range"] == [80, 500] and (out / "index.json").exists()
    assert (out / "REPORT_CN.md").read_text().startswith("# Robinhood Chain")


# ===========================================================================
# Misc / key hygiene (W29)
# ===========================================================================

def test_w29_no_dead_or_misleading_fields(tmp_path: Path):
    logs = seed(90) + [v3_log(PB, 100, "0xo", sq(1.02)), v3_log(PA, 120, "0xc", sq(1.02))]
    sc, summ, eps, rep = run_census_test(tmp_path, POOLS_AB, [rec(UTC, logs, lo=80, hi=130)], name="w29")
    keys = set(eps[0])
    assert not any("upper_bound" in k for k in keys)          # alias removed
    assert "inferred_fee_bps" not in keys
    assert not any("upper_bound" in k for k in json.dumps(summ))
    assert "est_net_profit_approx_usd" in keys and "est_net_profit_approx_usd_plus3" in keys
    assert set(ALL_SEGMENTS) == set(summ["segments"])
