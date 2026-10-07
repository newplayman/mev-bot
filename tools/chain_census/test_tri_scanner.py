"""Offline tests for tools/chain_census/tri_scanner.py (+ the tri sections of onchain_stock_flow.py / report.py).
No network.  Expectations are hand-computed from the world below, never taken from the code under test.

World (USDG 6 decimals, X / Y 18 decimals, ETH_USD = 2000 from the WETH/USDG slot0 mock):
  leg A  USDG -> X : x = u * 10**12 // 2                     (1 USDG buys 0.5 X)
  leg P  X -> Y    : y = x * 3 // 2                          (1 X buys 1.5 Y)
  leg B  Y -> USDG : u' = y * 14 // 10 // 10**12 - y*y // K  with K = 1.125e34
  for an input of S USDG (u = S * 10**6):  y = S * 7.5e17,  linear leg-B output S * 1.05e6,  slippage 50 * S**2 (raw USDG)
  so out(S) = 1_050_000 S - 50 S**2 and profit(S) = 50_000 S - 50 S**2 (raw):
     S=30   profit   1_455_000 - 0 ... = 1_500_000 - 45_000      = 1_455_000     out  31_455_000
     S=100  profit   5_000_000 - 500_000                         = 4_500_000     out 104_500_000
     S=300  profit  15_000_000 - 4_500_000                       = 10_500_000    out 310_500_000   <- best, gross 10.5 USD
     S=1000 profit  50_000_000 - 50_000_000                      = 0             out 1_000_000_000
     S=3000 profit 150_000_000 - 450_000_000                     = -300_000_000  out 2_700_000_000
  gas: 300_000 units * 10 gwei = 0.003 ETH = 6 USD  ->  net of the best size = 4.5 USD.
"""
import gzip
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from tools.chain_census import onchain_quoter as O
from tools.chain_census import onchain_stock_flow as SF
from tools.chain_census import report as R
from tools.chain_census import tri_scanner as T
from tools.chain_census.test_onchain_quoter import (FakeClock, ListFollower, REAL_ID, REAL_V4, SLOT0, aw, kecc, w)

USDG, WETH = O.USDG_ADDR, O.WETH_ADDR
X, Y, Z = "0x" + "aa" * 20, "0x" + "bb" * 20, "0x" + "cc" * 20


def addr(n):
    return "0x" + format(n, "040x")


A, A2, A3, A4 = addr(0xA1), addr(0xA4), addr(0xA5), addr(0xA6)     # USDG/X v3 (volumes 100 / 50 / 10 / 5)
P = addr(0xA2)                                                      # X/Y v3, the only pool of its pair
B = addr(0xA3)                                                      # Y/USDG v2 fee 30
C, D = addr(0xC1), addr(0xC2)                                       # X/Z, Z/USDG v3
E, F = addr(0xE1), addr(0xF1)                                       # X/WETH, WETH/USDG v3
K = 11250000000000000000000000000000000
BASE_FEE = 10 ** 10
GAS_UNITS = 300_000
SIZES = [30.0, 100.0, 300.0, 1000.0, 3000.0]
OUTS = [31_455_000, 104_500_000, 310_500_000, 1_000_000_000, 2_700_000_000]
INS = [30_000_000, 100_000_000, 300_000_000, 1_000_000_000, 3_000_000_000]


def m(pool, t0, t1, vol, kind="v3", fee=500, **kw):
    d = {"pool": pool, "token0": t0, "token1": t1, "status": "RESOLVED", "usd_volume": vol, "fee": fee}
    if kind == "v3":
        d.update(is_v3=True, venue="uniswap_v3")
    elif kind == "v2":
        d.update(is_v3=False, venue="other_v2_factory_0x8bceaa40")
    d.update(kw)
    return d


def world_meta():
    ms = [m(A, USDG, X, 100), m(A2, USDG, X, 50), m(A3, USDG, X, 10), m(A4, USDG, X, 5), m(P, X, Y, 20),
          m(B, Y, USDG, 70, kind="v2", fee=30), m(C, X, Z, 30), m(D, Z, USDG, 40), m(E, X, WETH, 10), m(F, WETH, USDG, 500)]
    return {x["pool"]: x for x in ms}


def graph(meta=None, cap=3, v2=0):
    return T.build_graph(meta or world_meta(), cap, v2)


# ---------------------------------------------------------------------------------------------- strict mock RPC
class Revert(Exception):
    def __init__(self, data=b""):
        self.data = data


def rpc_error(data):
    if data is None:
        return RuntimeError("RPC error response: execution reverted")
    return RuntimeError('RPC error response: {"code": 3, "message": "execution reverted", "data": "0x%s"}' % data.hex())


def build_wrapped_error(target, hook_sel_hex, inner_sel_hex):
    """PoolManager WrappedError(address target, bytes4 selector, bytes reason, bytes details), hand-laid-out words."""
    reason = bytes.fromhex(inner_sel_hex)
    return (bytes.fromhex("90bfb865") + bytes.fromhex(aw(target)) + bytes.fromhex(hook_sel_hex) + b"\x00" * 28
            + bytes.fromhex(w(0x80) + w(0xC0) + w(len(reason))) + reason + b"\x00" * 28 + bytes.fromhex(w(0)))


def build_leg_failed(leg, pool, reason):
    sel = kecc("LegQuoteFailed(uint8,address,bytes)")
    pad = reason + b"\x00" * ((-len(reason)) % 32)
    return bytes.fromhex(sel + w(leg) + aw(pool) + w(0x60) + w(len(reason))) + pad


class TriRpc:
    """Contract-faithful fake node.  eth_call to the state-override address is decoded STRICTLY like Solidity would:
    selector check, every address word must have 12 zero high bytes (else revert with EMPTY data), offsets are followed.
    The quoteTriangular semantics (per-size loop, first-failure bookkeeping, LegQuoteFailed / ZeroLegOutput /
    NoValidQuotes selection, best = max gross, strict >) mirror contracts/TriangularQuoter.sol."""

    def __init__(self, head=110, base_fee=BASE_FEE, wall=None):
        self.head, self.base_fee, self.wall, self.lag = head, base_fee, wall, 0.0
        self.log = []
        self.k = K
        self.legs = {A: self.leg_a, A2: self.leg_a, A3: self.leg_a, P: self.leg_p, B: self.leg_b}
        self.force = "unset"            # None -> empty revert, bytes -> that revert data, Exception -> raised
        self.seen_tri = []              # decoded (pool words, keys, tokens, amounts, block)

    # leg models
    def leg_a(self, tin, amt):
        if tin == USDG:
            return amt * 10 ** 12 // 2
        assert tin == X
        return amt * 2 // 10 ** 12                                  # reverse direction (loss-making, only for completeness)

    def leg_p(self, tin, amt):
        if tin == X:
            return amt * 3 // 2
        assert tin == Y
        return amt * 2 // 3

    def leg_b(self, tin, amt):
        if tin == USDG:
            return amt * 10 ** 12 * 10 // 14
        assert tin == Y
        out = amt * 14 // 10 // 10 ** 12 - amt * amt // self.k
        if out <= 0:
            raise Revert(b"")
        return out

    def call(self, method, params):
        self.log.append((method, params))
        if method == "eth_blockNumber":
            return {"result": hex(self.head)}
        if method == "eth_getBlockByNumber":
            ts = int((self.wall() if self.wall else 0) - self.lag)
            return {"result": {"baseFeePerGas": hex(self.base_fee), "timestamp": hex(ts), "number": params[0]}}
        assert method == "eth_call"
        tx = params[0]
        if tx["to"] == O.POOL_WETH_USDG:
            return {"result": SLOT0}
        assert tx["to"] == O.STATE_OVERRIDE_ADDR and list(params[2]) == [O.STATE_OVERRIDE_ADDR]
        if self.force != "unset":
            if isinstance(self.force, Exception):
                raise self.force
            raise rpc_error(self.force)
        return self.tri(tx["data"], params[1])

    def quoter_calls(self):
        return [p for mth, p in self.log if mth == "eth_call" and p[0]["to"] == O.STATE_OVERRIDE_ADDR]

    def tri(self, data, block):
        assert data.startswith("0x" + kecc("quoteTriangular(address[3],bytes[3],address[3],uint256[])"))
        body = bytes.fromhex(data[10:])
        word = lambda i: body[32 * i:32 * i + 32]
        for i in (0, 1, 2, 4, 5, 6):                       # address[3] pools and address[3] tokens
            if word(i)[:12] != b"\x00" * 12:
                raise rpc_error(None)                       # ABI decoder revert: empty data
        pools = ["0x" + word(i)[12:].hex() for i in range(3)]
        tokens = ["0x" + word(i)[12:].hex() for i in range(4, 7)]
        koff = int.from_bytes(word(3), "big")
        assert koff == 0x100
        kb = body[koff:]
        keys = []
        for j in range(3):
            o = int.from_bytes(kb[32 * j:32 * j + 32], "big")
            ln = int.from_bytes(kb[o:o + 32], "big")
            keys.append(kb[o + 32:o + 32 + ln])
        aoff = int.from_bytes(word(7), "big")
        n = int.from_bytes(body[aoff:aoff + 32], "big")
        amounts = [int.from_bytes(body[aoff + 32 + 32 * i:aoff + 64 + 32 * i], "big") for i in range(n)]
        self.seen_tri.append((pools, keys, tokens, amounts, block))
        outs, best, has_valid, failed, zero = [], None, False, None, None
        for amt in amounts:
            cur, ok = amt, True
            for leg in range(3):
                key = keys[leg]
                pid = ("0x" + O.keccak_hex(key)[2:]) if len(key) >= 160 else pools[leg]
                try:
                    out = self.legs[pid](tokens[leg], cur)
                except Revert as r:
                    failed = (leg, pools[leg], r.data)
                    ok = False
                    break
                if out == 0:
                    zero = (leg, pools[leg])
                    ok = False
                    break
                cur = out
            if not ok:
                outs.append(0)
                continue
            outs.append(cur)
            gp = cur - amt
            if best is None or gp > best[2]:
                best = (amt, cur, gp)
        if best is None:
            if failed:
                raise rpc_error(build_leg_failed(*failed))
            if zero:
                raise rpc_error(bytes.fromhex(kecc("ZeroLegOutput(uint8,address)") + w(zero[0]) + aw(zero[1])))
            raise rpc_error(bytes.fromhex(kecc("NoValidQuotes()")))
        gross = best[2] & ((1 << 256) - 1)
        res = w(0x80) + w(best[0]) + w(best[1]) + w(gross) + w(len(outs)) + "".join(w(o) for o in outs)
        return {"result": "0x" + res}


def mk_tq(rpc, g=None, sizes=SIZES, gas=GAS_UNITS, hook_extra=0, max_lag=20, clock=None, rate=1e6):
    ck = clock or FakeClock()
    bucket = O.TokenBucket(rate, clock=ck, sleep=ck.sleep)
    cl = O.MeteredClient(rpc, bucket)
    tq = T.TriQuoter(cl, g or graph(), "0x6001", sizes, gas, hook_extra, max_lag, head_refresh_s=0.0, clock=ck)
    return tq, cl, bucket, ck


CYC = T.Cycle((USDG, X, Y), (A, P, B))


# ---------------------------------------------------------------------------------------------- pool graph
def test_graph_includes_single_pool_pairs_and_caps_by_volume():
    g = graph()
    assert g.pair_pools[frozenset((X, Y))] == [P]                          # single-pool pair is kept
    assert g.pair_pools[frozenset((USDG, X))] == [A, A2, A3]               # top-3 by usd_volume 100/50/10, A4 (5) dropped
    assert A4 not in g.pools and g.excluded["PAIR_CAP"] == 1
    assert g.nbrs[X] == {USDG, Y, Z, WETH} and g.nbrs[USDG] == {X, Y, Z, WETH}
    assert g.stats()["by_venue"] == {"v3": 8, "v2": 1} and g.stats()["single_pool_pairs"] == 6


def test_graph_cap_one_keeps_best_volume_only():
    assert graph(cap=1).pair_pools[frozenset((USDG, X))] == [A]


def test_graph_filters_status_fee_and_venue():
    meta = world_meta()
    meta[addr(0x91)] = m(addr(0x91), USDG, Z, 1, status="V4_UNRESOLVED")        # not RESOLVED
    meta[addr(0x92)] = m(addr(0x92), USDG, Z, 1, kind="v2", fee=0)              # V2 fee unknown
    meta[addr(0x93)] = {"pool": addr(0x93), "token0": USDG, "token1": Z, "status": "RESOLVED", "fee": 30}   # venue unknown
    meta[addr(0x94)] = m(addr(0x94), USDG, Z, 1, fee=None)                      # V3 fee unknown
    meta[addr(0x95)] = {k: v for k, v in m(addr(0x95), USDG, Z, 1).items() if k != "status"}   # no status at all
    g = graph(meta)
    assert not ({addr(0x91), addr(0x92), addr(0x93), addr(0x94), addr(0x95)} & set(g.pools))
    assert g.excluded["NOT_RESOLVED"] == 2 and g.excluded["V2_FEE_UNKNOWN"] == 1
    assert g.excluded["UNKNOWN_VENUE"] == 1 and g.excluded["FEE_UNKNOWN"] == 1


def test_graph_v2_fee_assumed_only_when_flag_given():
    meta = world_meta()
    meta[addr(0x92)] = m(addr(0x92), USDG, Z, 1, kind="v2", fee=0)
    g = graph(meta, v2=25)
    rec = g.pools[addr(0x92)]
    assert rec.info["v2_fee_assumed"] is True and rec.info["v2_fee_bps"] == 25 and rec.key == bytes.fromhex(w(25))
    assert g.pools[B].info["v2_fee_assumed"] is False and g.pools[B].key == bytes.fromhex(w(30))   # registry fee wins


def test_graph_v4_keccak_check_alias_and_native_eth():
    meta = dict(world_meta())
    real = dict(REAL_V4, status="RESOLVED", venue="uniswap_v4", usd_volume=9.0)      # watchlist style: tick_spacing alias
    meta[REAL_ID] = real
    bad = dict(real, pool="0x" + "12" * 32, tick_spacing=201)                       # key hash != pool id
    meta[bad["pool"]] = bad
    g = graph(meta)
    assert REAL_ID in g.pools and bad["pool"] not in g.pools and g.excluded["POOLKEY_MISMATCH"] == 1
    rec = g.pools[REAL_ID]
    assert rec.t0 == WETH and rec.hooked is True and rec.venue == "v4"             # native ETH (0x0) -> WETH
    assert len(rec.key) == 160 and int.from_bytes(rec.key[96:128], "big") == 200    # tickSpacing word = 200, not 0
    meta2 = {REAL_ID: {k: v for k, v in real.items() if k != "tick_spacing"}}
    assert graph(meta2).excluded["V4_META_INCOMPLETE"] == 1                          # never defaults to 0


def test_load_graph_meta_merges_watchlist_over_registry(tmp_path):
    reg = tmp_path / "reg.json"
    wl = tmp_path / "wl.json"
    reg.write_text(json.dumps({"pools": {A.upper(): {"token0": USDG, "token1": X, "status": "RESOLVED", "fee": 500,
                                                       "is_v3": True, "venue": "uniswap_v3"}}}))
    wl.write_text(json.dumps({"pools": {A: {"token0": USDG, "token1": X, "usd_volume": 77.0, "fee": None}}}))
    meta = T.load_graph_meta(wl, reg)
    assert meta[A]["status"] == "RESOLVED" and meta[A]["usd_volume"] == 77.0 and meta[A]["fee"] == 500
    assert graph(meta).pools[A].volume == 77.0


# ---------------------------------------------------------------------------------------------- enumeration
def key_of(c):
    return (c.tokens, c.pools)


def test_enumerate_middle_pool_trigger_both_directions_and_pool_choices():
    cs = T.enumerate_cycles(graph(), P, [USDG, WETH], 5, 12)
    # base USDG, P (X/Y) in the middle: USDG->X->Y->USDG (A|A2|A3, P, B) and USDG->Y->X->USDG (B, P, A|A2|A3); WETH has no Y pool
    assert [key_of(c) for c in cs] == [
        ((USDG, X, Y), (A, P, B)), ((USDG, Y, X), (B, P, A)),
        ((USDG, X, Y), (A2, P, B)), ((USDG, Y, X), (B, P, A2)),
        ((USDG, X, Y), (A3, P, B)), ((USDG, Y, X), (B, P, A3))]


def test_enumerate_total_cap_keeps_best_ranked():
    cs = T.enumerate_cycles(graph(), P, [USDG, WETH], 5, 4)
    assert [key_of(c) for c in cs] == [
        ((USDG, X, Y), (A, P, B)), ((USDG, Y, X), (B, P, A)), ((USDG, X, Y), (A2, P, B)), ((USDG, Y, X), (B, P, A2))]


def test_enumerate_base_in_pool_uses_z_by_liquidity_and_both_orientations():
    # trigger A (USDG/X); z candidates = tokens with pools to both X and USDG: WETH (10+500), Y (20+70), Z (30+40)
    cs = T.enumerate_cycles(graph(), A, [USDG, WETH], 2, 12)           # max_z = 2 -> WETH, Y (Z cut)
    got = [key_of(c) for c in cs]
    assert got == [
        ((USDG, X, WETH), (A, E, F)), ((USDG, WETH, X), (F, E, A)),   # base USDG, z = WETH: P first / P last
        ((WETH, USDG, X), (F, A, E)), ((WETH, X, USDG), (E, A, F)),   # base WETH is not in A: A is the middle leg
        ((USDG, X, Y), (A, P, B)), ((USDG, Y, X), (B, P, A))]         # z = Y
    assert not any(Z in c.tokens for c in cs)                          # Z cut by max_z


def test_enumerate_max_z_one_and_pool_unknown():
    cs = T.enumerate_cycles(graph(), A, [USDG, WETH], 1, 12)
    assert [key_of(c) for c in cs] == [((USDG, X, WETH), (A, E, F)), ((USDG, WETH, X), (F, E, A)),
                                       ((WETH, USDG, X), (F, A, E)), ((WETH, X, USDG), (E, A, F))]
    assert T.enumerate_cycles(graph(), addr(0xDEAD), [USDG], 5, 12) == []


def test_enumerate_cycles_are_valid_triangles_and_unique():
    g = graph()
    for trig in (A, P, B, C, E, F):
        cs = T.enumerate_cycles(g, trig, [USDG, WETH], 5, 12)
        assert len(cs) <= 12 and len({c.key for c in cs}) == len(cs)
        for c in cs:
            assert len(set(c.tokens)) == 3 and len(set(c.pools)) == 3 and c.tokens[0] in (USDG, WETH) and trig in c.pools
            for i in range(3):          # leg i swaps tokens[i] -> tokens[i+1] in pools[i]
                rec = g.pools[c.pools[i]]
                assert {rec.t0, rec.t1} == {c.tokens[i], c.tokens[(i + 1) % 3]}


# ---------------------------------------------------------------------------------------------- ABI encoding
def calldata_words(data):
    body = bytes.fromhex(data[10:])
    return [body[i:i + 32] for i in range(0, len(body), 32)]


def test_encode_multi_size_layout_and_roundtrip_hand_decoded():
    g = graph()
    amounts = [30_000_000, 100_000_000, 300_000_000]
    data = T.encode_cycle_call(g, CYC, amounts)
    assert data.startswith("0x9710c1c0") and data[2:10] == kecc("quoteTriangular(address[3],bytes[3],address[3],uint256[])")
    ws = calldata_words(data)
    assert [x[12:] for x in ws[0:3]] == [bytes.fromhex(A[2:]), bytes.fromhex(P[2:]), bytes.fromhex(B[2:])]
    assert int.from_bytes(ws[3], "big") == 0x100
    assert [x[12:] for x in ws[4:7]] == [bytes.fromhex(USDG[2:]), bytes.fromhex(X[2:]), bytes.fromhex(Y[2:])]
    # keys block: 3 offsets (0x60, 0x80, 0xa0), then (len 0) (len 0) (len 32 + fee word 30); amounts after it
    kstart = 8
    assert [int.from_bytes(x, "big") for x in ws[kstart:kstart + 3]] == [0x60, 0x80, 0xA0]
    assert [int.from_bytes(x, "big") for x in ws[kstart + 3:kstart + 7]] == [0, 0, 32, 30]
    assert int.from_bytes(ws[7], "big") == 0x100 + 0x60 + 32 * 4
    astart = kstart + 7
    assert int.from_bytes(ws[astart], "big") == 3
    assert [int.from_bytes(x, "big") for x in ws[astart + 1:]] == amounts


def test_encode_v4_pool_param_is_zero_address_and_key_carries_identity():
    meta = world_meta()
    real = dict(REAL_V4, status="RESOLVED", venue="uniswap_v4")
    meta[REAL_ID] = real
    meta[addr(0xB1)] = m(addr(0xB1), WETH, USDG, 3)
    g = graph(meta)
    cyc = T.Cycle((USDG, WETH, X), (addr(0xB1), REAL_ID, A))   # token order is irrelevant for the encoder test
    ws = calldata_words(T.encode_cycle_call(g, cyc, [1]))
    assert ws[1] == b"\x00" * 32                              # V4 leg: zero address, never the 32-byte pool id
    assert ws[0][12:] == bytes.fromhex(addr(0xB1)[2:]) and ws[2][12:] == bytes.fromhex(A[2:])
    # the V4 key travels in poolKeys[1]: 5 words = token0(0), token1, fee 0x800000, tickSpacing 200, hooks
    kstart = 8
    off1 = int.from_bytes(ws[kstart + 1], "big") // 32
    assert int.from_bytes(ws[kstart + off1], "big") == 160
    key_words = ws[kstart + off1 + 1:kstart + off1 + 6]
    assert [int.from_bytes(x, "big") for x in key_words] == [0, int(REAL_V4["token1"], 16), 0x800000, 200,
                                                              int(REAL_V4["hooks"], 16)]


def test_strict_mock_rejects_dirty_address_words_like_solidity():
    g = graph()
    good = T.encode_cycle_call(g, CYC, [1])
    rpc = TriRpc()
    dirty = "0x" + good[2:10] + "ab" * 32 + good[10 + 64:]                   # pool 0 word = 32 bytes of data
    with pytest.raises(RuntimeError) as ei:
        rpc.tri(dirty, "0x1")
    assert O.revert_data_from_error(str(ei.value)) == b""
    rpc.tri(good, "0x1")                                                      # the clean encoding is accepted


def test_encode_rejects_non_address_pool_for_non_v4():
    g = graph()
    bad = T.Cycle((USDG, X, Y), ("0x" + "ab" * 32, P, B))
    g.pools["0x" + "ab" * 32] = g.pools[A]
    with pytest.raises(ValueError, match="NOT_AN_ADDRESS"):
        T.encode_cycle_call(g, bad, [1])


# ---------------------------------------------------------------------------------------------- quote (one call, hand numbers)
def test_quote_all_sizes_one_call_pinned_and_hand_computed_profit():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    status, row = tq.quote(CYC, 105, P, "DECISIONS")
    assert status == "QUOTED" and row["status"] == "QUOTED"
    calls = rpc.quoter_calls()
    assert len(calls) == 1 and calls[0][1] == hex(110)                         # ONE eth_call for all sizes, pinned at head
    pools, keys, tokens, amounts, block = rpc.seen_tri[0]
    assert amounts == INS and tokens == [USDG, X, Y] and block == hex(110)
    assert [s["amount_out"] for s in row["sizes"]] == OUTS
    assert [s["profit_raw"] for s in row["sizes"]] == [1_455_000, 4_500_000, 10_500_000, 0, -300_000_000]
    assert row["best"]["amount_in"] == 300_000_000 and row["best"]["amount_out"] == 310_500_000 and row["best"]["size_usd"] == 300.0
    eth = row["eth_usd"]
    assert eth == pytest.approx(2000.0, rel=1e-9)
    assert row["gross_usd"] == pytest.approx(10.5) and row["gas_usd"] == pytest.approx(0.003 * eth)
    assert row["net_usd"] == pytest.approx(10.5 - 0.003 * eth) and row["net_usd"] == pytest.approx(4.5, abs=1e-6)
    assert row["venue_combo"] == "v3+v3+v2" and row["hooked_legs"] == 0 and row["pools"] == [A, P, B]
    assert row["gas_units"] == GAS_UNITS and "ESTIMATE" in row["gas_note"] and row["scope"] == "THEORETICAL"
    assert row["trigger_block"] == 105 and row["trigger_pool"] == P and row["head"] == 110


def test_quote_picks_largest_gross_not_largest_size_and_negative_best_possible():
    rpc = TriRpc()
    tq, _, _, _ = mk_tq(rpc, sizes=[1000.0, 3000.0])                            # profits 0 and -300 USDG
    _, row = tq.quote(CYC, 110, P, "DECISIONS")
    assert row["best"]["amount_in"] == 1_000_000_000 and row["gross_usd"] == 0.0 and row["net_usd"] < 0
    _, row2 = mk_tq(rpc, sizes=[3000.0])[0].quote(CYC, 110, P, "DECISIONS")
    assert row2["gross_usd"] == pytest.approx(-300.0)


def test_usd_conversion_hand_values():
    assert O.usd_to_raw(100.0, WETH, 2000.0) == 50_000_000_000_000_000        # 100 USD / 2000 = 0.05 ETH = 5e16 wei
    assert O.usd_to_raw(100.0, USDG, 2000.0) == 100_000_000
    assert O.raw_to_usd(5 * 10 ** 16, WETH, 2000.0) == pytest.approx(100.0)


def test_quote_partial_size_failure_still_quotes_other_sizes():
    rpc = TriRpc()
    orig = rpc.leg_b

    def leg_b(tin, amt):
        if amt > 2_000_000_000 * 10 ** 12 // 2 * 3 // 2:        # leg-B input for S > 2000 -> revert
            raise Revert(b"")
        return orig(tin, amt)
    rpc.legs[B] = leg_b
    tq, _, _, _ = mk_tq(rpc)
    status, row = tq.quote(CYC, 110, P, "DECISIONS")
    assert status == "QUOTED"
    assert [s["amount_out"] for s in row["sizes"]] == OUTS[:4] + [0] and row["sizes"][4]["profit_usd"] is None
    assert row["best"]["amount_in"] == 300_000_000


def test_hooked_leg_gas_extra_per_hooked_leg_and_flag():
    key_words = (aw(USDG) + aw(Y) + w(3000) + w(60) + aw("0x" + "d4" * 20))
    key = bytes.fromhex(key_words)
    pid = O.keccak_hex(key)
    meta = world_meta()
    del meta[B]
    meta[pid] = {"pool": pid, "token0": USDG, "token1": Y, "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "d4" * 20,
                 "is_v4": True, "status": "RESOLVED", "venue": "uniswap_v4", "usd_volume": 5}
    g = graph(meta)
    cyc = T.Cycle((USDG, X, Y), (A, P, pid))
    rpc = TriRpc()
    rpc.legs[pid] = rpc.leg_b
    tq, _, _, _ = mk_tq(rpc, g, hook_extra=50_000)
    _, row = tq.quote(cyc, 110, P, "DECISIONS")
    assert row["hooked_legs"] == 1 and row["gas_units"] == GAS_UNITS + 50_000 and row["venue_combo"] == "v3+v3+v4"
    assert row["gas_usd"] == pytest.approx(350_000 * BASE_FEE / 1e18 * row["eth_usd"]) and row["hook_gas_not_modeled"] is False
    assert rpc.seen_tri[0][0][2] == "0x" + "00" * 20          # the V4 leg's pool slot was the zero address on the wire
    tq0, _, _, _ = mk_tq(rpc, g, hook_extra=0)
    _, row0 = tq0.quote(cyc, 110, P, "DECISIONS")
    assert row0["gas_units"] == GAS_UNITS and row0["hook_gas_not_modeled"] is True


def test_quote_stale_and_boundary_no_quoter_call():
    rpc = TriRpc(head=120)
    tq, _, _, _ = mk_tq(rpc)
    assert tq.quote(CYC, 100, P, "D")[0] == "QUOTED"                            # head - block == 20 is allowed
    assert tq.quote(CYC, 99, P, "D")[0] == "STALE"                              # 21 is stale
    assert len(rpc.quoter_calls()) == 1


# ---------------------------------------------------------------------------------------------- revert classification
HOOK = "0x" + "44" * 18 + "80c4"


def test_leg_failed_with_wrapped_error_becomes_hook_revert_with_leg_and_pool():
    rpc = TriRpc()
    wrapped = build_wrapped_error(HOOK, "575e24b4", "3b99b53d")
    rpc.legs[P] = lambda tin, amt: (_ for _ in ()).throw(Revert(wrapped))
    tq, _, _, _ = mk_tq(rpc)
    status, row = tq.quote(CYC, 110, P, "DECISIONS")
    assert status == "LegQuoteFailed" and row["status"] == "LegQuoteFailed"
    rv = row["revert"]
    assert rv["leg_index"] == 1 and rv["pool"] == P
    assert rv["inner"]["status"] == "HOOK_REVERT" and rv["inner"]["hook_address"] == HOOK
    assert rv["inner"]["hook_selector"] == "0x575e24b4" and rv["inner"]["hook_function"] == "beforeSwap"
    assert rv["inner"]["inner_reason_selector"] == "0x3b99b53d"
    assert T.hook_revert_of(rv)["hook_address"] == HOOK and T.hook_revert_of({"status": "ZeroLegOutput"}) is None


def test_leg_failed_other_inner_reasons():
    rpc = TriRpc()
    rpc.legs[A] = lambda tin, amt: (_ for _ in ()).throw(Revert(bytes.fromhex("08c379a0") + b"\x00" * 4))
    tq, _, _, _ = mk_tq(rpc)
    st, row = tq.quote(CYC, 110, P, "D")
    assert st == "LegQuoteFailed" and row["revert"]["leg_index"] == 0 and row["revert"]["pool"] == A
    assert row["revert"]["inner"] == {"status": "REVERT_08c379a0"}
    rpc2 = TriRpc()
    rpc2.legs[B] = lambda tin, amt: (_ for _ in ()).throw(Revert(b""))          # empty inner reason
    st2, row2 = mk_tq(rpc2)[0].quote(CYC, 110, P, "D")
    assert st2 == "LegQuoteFailed" and row2["revert"]["leg_index"] == 2 and row2["revert"]["inner"] == {"status": "REVERT_EMPTY"}


def test_zero_leg_output_no_valid_quotes_empty_and_transport_error():
    rpc = TriRpc()
    rpc.legs[P] = lambda tin, amt: 0
    st, row = mk_tq(rpc)[0].quote(CYC, 110, P, "D")
    assert st == "ZeroLegOutput" and row["revert"] == {"status": "ZeroLegOutput", "leg_index": 1, "pool": P}
    rpc.force = bytes.fromhex("096ea66a")
    assert mk_tq(rpc)[0].quote(CYC, 110, P, "D")[0] == "NoValidQuotes"
    rpc.force = None
    st, row = mk_tq(rpc)[0].quote(CYC, 110, P, "D")
    assert st == "REVERT_EMPTY" and row["revert"] == {"status": "REVERT_EMPTY"}
    rpc.force = bytes.fromhex("deadbeef00")
    assert mk_tq(rpc)[0].quote(CYC, 110, P, "D")[0] == "REVERT_deadbeef"
    rpc.force = ConnectionError("connection refused")
    st, row = mk_tq(rpc)[0].quote(CYC, 110, P, "D")
    assert st == "ERROR" and "connection refused" in row["error"] and row["gross_usd"] is None


def test_classify_tri_revert_hand_built_bytes_and_selectors():
    # selectors recomputed from the signatures, not copied from the code under test
    assert kecc("LegQuoteFailed(uint8,address,bytes)") == "067010ff"
    assert kecc("ZeroLegOutput(uint8,address)") == "723eae2e" and kecc("NoValidQuotes()") == "096ea66a"
    assert kecc("WrappedError(address,bytes4,bytes,bytes)") == "90bfb865"
    raw = build_leg_failed(2, "0x" + "00" * 20, build_wrapped_error(HOOK, "575e24b4", "3b99b53d"))
    st, rv = T.classify_tri_revert(raw, CYC)
    assert st == "LegQuoteFailed" and rv["pool"] == B and rv["inner"]["hook_address"] == HOOK    # pool from the cycle, not the wire
    assert T.classify_tri_revert(b"", CYC) == ("REVERT_EMPTY", {"status": "REVERT_EMPTY"})


# ---------------------------------------------------------------------------------------------- next-block repricing
def test_next_block_requote_one_call_best_amount_only():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    _, row = tq.quote(CYC, 110, P, "D")
    assert row["_pending"] is True and tq.service_pending() == []              # same head: nothing yet
    rpc.head = 111
    done = tq.service_pending()
    assert len(done) == 1 and done[0] is row
    assert row["still_positive_next_block"] is True and row["next_head"] == 111 and row["rpc_calls_quoter"] == 2
    last = rpc.quoter_calls()[-1]
    assert last[1] == hex(111) and rpc.seen_tri[-1][3] == [300_000_000]       # only the best amount, at the later head
    assert tq.pending == []


def test_next_block_not_positive_when_price_moves():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    _, row = tq.quote(CYC, 110, P, "D")
    rpc.k = K // 10                                                           # slippage x10: S=300 -> out 270e6 < 300e6
    rpc.head = 112
    tq.service_pending()
    assert row["still_positive_next_block"] is False


def test_next_block_net_uses_next_quote_gross_and_current_gas_estimate():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    _, row = tq.quote(CYC, 110, P, "D")
    assert row["net_usd"] > 0
    rpc.k = K // 3  # the next quote still has positive gross (~$1.50) but less than the $6 gas estimate
    rpc.head = 111
    tq.service_pending()
    assert row["next_block_gross_usd"] == pytest.approx(1.5)
    assert row["next_block_net_usd"] == pytest.approx(-4.5)
    assert row["still_positive_next_block"] is False


def test_weth_base_gross_usd_uses_eth_usd(monkeypatch):
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc, sizes=[300.0])
    monkeypatch.setattr(tq, "_call", lambda cyc, amounts, head: {
        "ok": {"amounts_out": [amounts[0] + 10**15], "best_amount_in": amounts[0],
               "best_amount_out": amounts[0] + 10**15}})
    cyc = T.Cycle((WETH, X, Y), (E, P, B))
    _, row = tq.quote(cyc, 110, P, "D")
    assert row["eth_usd"] == pytest.approx(2000.0)
    assert row["gross_usd"] == pytest.approx(2.0)


def test_next_block_exactly_zero_profit_is_not_positive():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    _, row = tq.quote(CYC, 110, P, "D")
    rpc.k = 3_375_000_000_000_000_000_000_000_000_000_000        # y*y/K = 5.0625e40 / 3.375e33 = 15_000_000 exactly
    rpc.head = 111
    tq.service_pending()
    assert rpc.seen_tri[-1][3] == [300_000_000] and row["still_positive_next_block"] is False   # out == in == 300e6: profit 0


def test_next_block_failed_too_late_and_shutdown():
    rpc = TriRpc(head=110)
    tq, _, _, _ = mk_tq(rpc)
    _, r1 = tq.quote(CYC, 110, P, "D")
    rpc.force = None
    rpc.head = 111
    tq.service_pending()
    assert r1["next_block_note"] == "NEXT_BLOCK_QUOTE_FAILED" and r1["still_positive_next_block"] is None
    rpc.force = "unset"
    rpc.head = 110
    tq.chain._head = None                                                   # force fresh fixture head after node rollback
    _, r2 = tq.quote(CYC, 110, P, "D")
    rpc.head = 131                                                             # 21 blocks later
    tq.service_pending()
    assert r2["next_block_note"] == "NEXT_BLOCK_TOO_LATE"
    rpc.head = 130
    _, r3 = tq.quote(CYC, 130, P, "D")
    rpc.head = 150                                                             # exactly 20 later: still repriced
    tq.service_pending()
    assert r3["still_positive_next_block"] is True
    rpc.head = 150
    _, r4 = tq.quote(CYC, 150, P, "D")
    done = tq.service_pending(final=True)
    assert done == [r4] and r4["next_block_note"] == "UNRESOLVED_AT_SHUTDOWN" and r4["still_positive_next_block"] is None


def test_non_positive_rows_are_never_repriced():
    rpc = TriRpc()
    tq, _, _, _ = mk_tq(rpc, sizes=[1000.0, 3000.0])                           # best gross 0.0 (not > 0)
    _, row = tq.quote(CYC, 110, P, "D")
    assert "_pending" not in row and tq.pending == []


# ---------------------------------------------------------------------------------------------- scheduler
def mk_sched(rpc, g=None, cycles=1, cmin=10, max_wait=2.0, rate=1e6, writer=None, max_lag=20, sizes=(300.0,)):
    ck = FakeClock()
    tq, cl, bucket, _ = mk_tq(rpc, g, sizes=list(sizes), clock=ck, rate=rate, max_lag=max_lag)
    st = T.TriStats()
    return T.TriScheduler(tq, bucket, st, writer, [USDG, WETH], 5, cycles, cmin, max_wait), st, tq, ck


def test_throttle_boundary_dup_and_supersede():
    rpc = TriRpc(head=110)
    s, st, tq, _ = mk_sched(rpc)
    s.enqueue_trigger(P, 100, "DECISIONS", "RUN")
    s.enqueue_trigger(P, 100, "DECISIONS", "RUN")                                # same cycle, same block -> DUP
    assert st.status["DUP"] == 1 and s.pending_count() == 1
    assert s.work_one() and st.status["QUOTED"] == 1
    s.enqueue_trigger(P, 109, "DECISIONS", "RUN")                                # 9 blocks later -> throttled
    assert st.status["THROTTLED_CYCLE"] == 1 and s.pending_count() == 0
    s.enqueue_trigger(P, 110, "DECISIONS", "RUN")                                # exactly 10 blocks later -> allowed
    assert s.pending_count() == 1 and s.work_one() and st.status["QUOTED"] == 2
    assert len(rpc.quoter_calls()) == 2


def test_last_quoted_cache_is_bounded_and_refreshes_recent_keys():
    rpc = TriRpc(head=110)
    s, _, _, _ = mk_sched(rpc)
    assert s.last_quoted_limit == 200000
    s.last_quoted_limit = 2
    s._remember_quoted(("a",), 1)
    s._remember_quoted(("b",), 2)
    s._remember_quoted(("a",), 3)
    s._remember_quoted(("c",), 4)
    assert list(s.last_quoted) == [("a",), ("c",)]
    assert s.last_quoted[("a",)] == 3 and len(s.last_quoted) == 2


def test_tri_stats_coverage_uses_eligible_denominator_and_tracks_it():
    rpc = TriRpc()
    tq, client, _, _ = mk_tq(rpc)
    tq.bytecode = "0x6001"
    st = T.TriStats()
    st.cycles_enumerated = 8
    st.cycles_sent = 3
    st.enumerated_eligible = 4
    st.status[T.ST_QUOTED] = 2
    tq.quote_calls = 6
    d = st.to_dict(client, type("Pacer", (), {"events": [], "last_lag_s": None})(), None, tq, graph(), 1.0)
    assert d["enumerated_eligible"] == 4 and d["coverage_cycles"] == pytest.approx(0.5)
    assert d["estimated_rps_for_coverage"]["0.9"] == pytest.approx(8 * 0.9 * 2)
    assert d["bytecode_sha256"] == __import__("hashlib").sha256(bytes.fromhex("6001")).hexdigest()


def test_scheduler_increments_enumerated_eligible():
    rpc = TriRpc()
    s, st, _, _ = mk_sched(rpc, cycles=1)
    s.enqueue_trigger(P, 110, "DECISIONS", "RUN")
    assert st.cycles_enumerated == 1 and st.enumerated_eligible == 1


def test_supersede_keeps_only_newest_trigger_per_cycle():
    rpc = TriRpc(head=110)
    s, st, tq, _ = mk_sched(rpc)
    s.enqueue_trigger(P, 100, "DECISIONS", "RUN")
    s.enqueue_trigger(P, 101, "DECISIONS", "RUN")
    assert st.status["SUPERSEDED"] == 1 and s.pending_count() == 1
    assert s.work_one() and not s.work_one()
    assert len(rpc.quoter_calls()) == 1 and st.status["QUOTED"] == 1
    assert tq.pending[0]["row"]["trigger_block"] == 101                            # the newest trigger was the one quoted


def test_stale_at_enqueue_and_at_work_time_costs_no_quoter_call():
    rpc = TriRpc(head=120)
    s, st, tq, _ = mk_sched(rpc)
    s.enqueue_trigger(P, 99, "DECISIONS", "RUN")                                   # 21 -> STALE before queueing
    assert st.status["STALE"] == 1 and s.pending_count() == 0
    s.enqueue_trigger(P, 100, "DECISIONS", "RUN")                                  # 20 -> queued
    assert s.pending_count() == 1
    rpc.head = 121
    assert s.work_one() and st.status["STALE"] == 2 and rpc.quoter_calls() == []


def test_work_takes_newest_block_first():
    rpc = TriRpc(head=110)
    for pool in (A, B, P, E, F):
        rpc.legs[pool] = lambda tin, amt: amt
    s, st, tq, _ = mk_sched(rpc, cycles=1)
    s.enqueue_trigger(A, 100, "DECISIONS", "RUN")
    s.enqueue_trigger(B, 105, "DECISIONS", "RUN")
    assert s.work_one()
    assert rpc.seen_tri[0][0] == [B, P, A]          # trigger B (block 105) first: USDG->Y->X->USDG
    assert s.work_one()
    assert rpc.seen_tri[1][0] == [A, E, F]          # then trigger A (block 100): USDG->X->WETH->USDG


def test_paused_states_count_triggers_and_do_not_enumerate_or_quote():
    rpc = TriRpc()
    s, st, tq, _ = mk_sched(rpc)
    s.enqueue_trigger(P, 110, "DECISIONS", "PAUSED_LAG")
    s.enqueue_trigger(P, 110, "DECISIONS", "PAUSED_FILE")
    assert st.trigger_status == {"PAUSED_LAG": 1, "PAUSED_FILE": 1} and st.cycles_enumerated == 0 and rpc.log == []
    s.enqueue_trigger(P, 110, "DECISIONS", "RUN")
    s.state = "PAUSED_LAG"
    assert s.work_one() is False and s.pending_count() == 1 and rpc.quoter_calls() == []


def test_unknown_pool_trigger_and_enumeration_counts():
    rpc = TriRpc()
    s, st, tq, _ = mk_sched(rpc, cycles=12)
    s.enqueue_trigger(addr(0xDEAD), 110, "DECISIONS", "RUN")
    assert st.trigger_status["POOL_NOT_IN_GRAPH"] == 1
    s.enqueue_trigger(P, 110, "DECISIONS", "RUN")
    assert st.cycles_enumerated == 6 and s.pending_count() == 6                    # 6 cycles of the P trigger, hand-enumerated


def test_rate_budget_skips_quote_without_rpc():
    rpc = TriRpc()
    s, st, tq, ck = mk_sched(rpc, rate=1.0, max_wait=0.5)
    s.bucket.take(3)                                                                # drain: next token needs >2 s
    s.enqueue_trigger(P, 110, "DECISIONS", "RUN")
    assert s.work_one() and st.status["RATE_LIMITED"] == 1 and rpc.quoter_calls() == []


# ---------------------------------------------------------------------------------------------- run(): rate limit, files, whitelist
def run_cfg(**kw):
    c = {"max_rps": 150.0, "quiet_rps": 10.0, "quiet_file": None, "pause_file": None, "pause_lag_s": 2.0,
         "health_interval_s": 10.0, "sizes_usd": [300.0], "stop_file": None, "max_lag_blocks": 20, "gas_units": GAS_UNITS,
         "hook_gas_extra": 0, "bases": [USDG, WETH], "max_z": 5, "max_cycles_per_trigger": 12,
         "cycle_min_interval_blocks": 10, "sweep_interval_blocks": 0, "sweep_top_k": 50, "workers": 0,
         "max_queue_wait_s": 2.0, "idle_sleep_s": 0.0, "head_refresh_s": 0.0}
    c.update(kw)
    return c


def dec_rec(block, pool, applied=True):
    return {"block": block, "logIndex": 0, "applied": applied, "pool": pool, "signals": []}


def read_rows(p):
    with gzip.open(p, "rt") as f:
        return [json.loads(x) for x in f if x.strip()]


def test_run_end_to_end_only_applied_decisions_trigger_and_files(tmp_path):
    ck = FakeClock()
    rpc = TriRpc(head=110, wall=ck)
    recs = [[dec_rec(105, P, applied=False), {"block": 105, "pool": P}, dec_rec(105, None), dec_rec("x", P),
             dec_rec(105, P)], [dec_rec(105, P)], []]
    d = T.run(run_cfg(cycle_min_interval_blocks=1), rpc, ListFollower(recs), "0x6001", graph(), tmp_path / "tri.gz",
              tmp_path / "tri_stats.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=4)
    assert d["triggers_by_source"] == {"DECISIONS": 2} and d["cycles_enumerated"] == 12
    assert d["by_status"]["DUP"] == 6 and d["by_status"]["QUOTED"] == 6 and d["quoted_total"] == 6      # hand count: 6 cycles, 2nd trigger = DUP
    rows = read_rows(tmp_path / "tri.gz")
    assert len(rows) == 6 and all(r["status"] == "QUOTED" and r["trigger_pool"] == P for r in rows)
    # the 6 cycles' one-call quoting: 6 quoter calls (+ 6 next-block repricings are not done: head never advanced -> final)
    assert d["quote_calls"] == 6 and d["cycles_sent"] == 6 and d["calls_per_cycle"] == pytest.approx(1.0)
    assert json.loads((tmp_path / "tri_stats.json").read_text())["stopped_by"] == "MAX_LOOPS"
    assert d["graph"]["pools"] == 9 and d["gas_units_tri"] == GAS_UNITS
    methods = {mth for mth, _ in rpc.log}
    assert methods <= {"eth_call", "eth_blockNumber", "eth_getBlockByNumber"}
    ab = [r for r in rows if r["pools"] == [A, P, B]][0]
    assert ab["tokens"] == [USDG, X, Y] and ab["still_positive_next_block"] is None
    assert ab["next_block_note"] == "UNRESOLVED_AT_SHUTDOWN"


def test_run_next_block_row_written_once_after_head_advances(tmp_path):
    ck = FakeClock()
    rpc = TriRpc(head=110, wall=ck)

    class Fol(ListFollower):
        def poll(self):
            out = super().poll()
            if not self.batches:
                rpc.head = 111
            return out
    d = T.run(run_cfg(max_cycles_per_trigger=1), rpc, Fol([[dec_rec(110, P)], [], []]), "0x6001", graph(),
              tmp_path / "t.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=3)
    rows = read_rows(tmp_path / "t.gz")
    assert len(rows) == 1 and rows[0]["still_positive_next_block"] is True and rows[0]["next_head"] == 111
    assert d["quote_calls"] == 2 and d["by_status"]["QUOTED"] == 1


def test_run_shared_bucket_charges_every_rpc_call(tmp_path):
    ck = FakeClock()
    rpc = TriRpc(head=110, wall=ck)
    d = T.run(run_cfg(max_rps=10.0, cycle_min_interval_blocks=1), rpc, ListFollower([[dec_rec(110, P)], []]), "0x6001",
              graph(), tmp_path / "t.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=2)
    n = d["rpc_calls_total"]
    assert n == len(rpc.log) and n > 10
    assert ck.slept == pytest.approx((n - 10) / 10.0)          # burst of 10, then 10 tokens/s: every call took a token


def test_metered_client_whitelist_blocks_everything_but_reads():
    ck = FakeClock()
    cl = O.MeteredClient(TriRpc(), O.TokenBucket(100, clock=ck, sleep=ck.sleep))
    for bad in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "personal_sign", "eth_estimateGas",
                "eth_syncing", "debug_traceCall"):
        with pytest.raises(PermissionError):
            cl.call(bad, [])
    assert cl.total() == 0


def test_run_pause_file_and_quiet_file_and_stop_file(tmp_path):
    (tmp_path / "PAUSE").write_text("")
    ck = FakeClock()
    rpc = TriRpc(wall=ck)
    d = T.run(run_cfg(pause_file=tmp_path / "PAUSE"), rpc, ListFollower([[dec_rec(110, P)], []]), "0x6001", graph(),
              tmp_path / "a.gz", tmp_path / "a.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=2)
    assert d["trigger_status"] == {"PAUSED_FILE": 1} and rpc.log == []
    assert [e["kind"] for e in d["pause_resume_events"]] == ["PAUSE_FILE_ON"]
    (tmp_path / "QUIET").write_text("")
    rpc2 = TriRpc(wall=ck)
    d2 = T.run(run_cfg(quiet_file=tmp_path / "QUIET"), rpc2, ListFollower([[], []]), "0x6001", graph(),
               tmp_path / "b.gz", tmp_path / "b.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=2)
    assert [(e["kind"], e["rps"]) for e in d2["pause_resume_events"]] == [("QUIET_ON", 10.0)]
    (tmp_path / "STOP").write_text("")
    rpc3 = TriRpc(wall=ck)
    d3 = T.run(run_cfg(stop_file=tmp_path / "STOP"), rpc3, ListFollower([[dec_rec(110, P)]]), "0x6001", graph(),
               tmp_path / "c.gz", tmp_path / "c.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=5)
    assert d3["stopped_by"] == "STOP_FILE" and rpc3.log == [] and d3["triggers_total"] == 0


def test_run_lag_auto_pause_after_three_breaches(tmp_path):
    ck = FakeClock()
    rpc = TriRpc(head=110, wall=ck)
    rpc.lag = 5.0
    d = T.run(run_cfg(idle_sleep_s=10.0), rpc, ListFollower([[], [], [], [dec_rec(110, P)]]), "0x6001", graph(),
              tmp_path / "t.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=4)
    assert d["trigger_status"] == {"PAUSED_LAG": 1} and rpc.quoter_calls() == []
    assert [e["kind"] for e in d["pause_resume_events"]] == ["PAUSE_LAG"]


def test_run_sweep_top_k_every_interval_blocks(tmp_path):
    ck = FakeClock()
    rpc = TriRpc(head=1000, wall=ck)
    heads = iter([1000, 1299, 1300, 1300])

    class Fol(ListFollower):
        def poll(self):
            rpc.head = next(heads)
            return []
    d = T.run(run_cfg(sweep_interval_blocks=300, sweep_top_k=2, max_cycles_per_trigger=1), rpc, Fol([[], [], [], []]),
              "0x6001", graph(), tmp_path / "t.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=4)
    # sweeps at head 1000 and 1300 only (1299 - 1000 < 300), top-2 by volume = F (500), A (100) each time
    assert d["triggers_by_source"] == {"SWEEP": 4}
    rows = read_rows(tmp_path / "t.gz")
    assert {r["trigger_source"] for r in rows} == {"SWEEP"} and {r["trigger_pool"] for r in rows} <= {F, A}
    assert graph().top_pools(2) == [F, A]


# ---------------------------------------------------------------------------------------------- CLI / bytecode
def test_parse_args_defaults_follow_spec():
    a = T.parse_args(["--follow-glob", "g", "--out", "o.gz"])
    assert (a.max_rps, a.quiet_rps, a.max_pools_per_pair, a.max_z, a.max_cycles_per_trigger) == (50.0, 10.0, 3, 5, 12)
    assert (a.cycle_min_interval_blocks, a.sweep_interval_blocks, a.sweep_top_k, a.max_lag_blocks) == (10, 300, 50, 20)
    assert a.sizes_usd == "30,100,300,1000,3000" and a.bases == "USDG,WETH" and a.hook_gas_extra == 0
    from tools.stock_token_radar_engine import MEDIAN_GAS_USED
    assert a.gas_units_tri == int(MEDIAN_GAS_USED * 1.5) == 712251
    assert T.parse_bases("usdg, weth") == [USDG, WETH]
    with pytest.raises(SystemExit):
        T.parse_bases("DOGE")


def test_load_tri_bytecode_file_and_env(tmp_path, monkeypatch):
    f = tmp_path / "x.hex"
    f.write_text("6080ab\n")
    assert T.load_tri_bytecode(f) == "0x6080ab"
    f.write_text("0x6080ab")
    assert T.load_tri_bytecode(f) == "0x6080ab"
    f.write_text("")
    with pytest.raises(SystemExit):
        T.load_tri_bytecode(f)
    (tmp_path / "TriangularQuoter.bin-runtime.hex").write_text("6001")
    monkeypatch.setenv("RH_BYTECODE_DIR", str(tmp_path))
    assert T.load_tri_bytecode(None) == "0x6001"


PRECOMPILED_DIR = os.environ.get("RH_BYTECODE_DIR")
PRECOMPILED = Path(PRECOMPILED_DIR) / "TriangularQuoter.bin-runtime.hex" if PRECOMPILED_DIR else None


@pytest.mark.skipif(PRECOMPILED is None or not PRECOMPILED.exists(), reason="set RH_BYTECODE_DIR to the precompiled runtime directory")
def test_precompiled_runtime_dispatches_quote_triangular_selector():
    code = T.load_tri_bytecode(PRECOMPILED)
    assert code.startswith("0x6080") and "9710c1c0" in code          # PUSH4 quoteTriangular selector in the dispatcher
    assert len(code) % 2 == 0 and len(code) // 2 - 1 > 5000


# ---------------------------------------------------------------------------------------------- stock / flow for cycles
def trow(pools, head, net, tokens=(USDG, X, Y), combo="v3+v3+v3", hooked=0, status="QUOTED", still=None, revert=None):
    return {"status": status, "pools": list(pools), "tokens": list(tokens), "head": head, "net_usd": net,
            "gross_usd": (net + 1.0) if net is not None else None, "venue_combo": combo, "hooked_legs": hooked,
            "still_positive_next_block": still, "revert": revert}


L, M, N = addr(0x71), addr(0x72), addr(0x73)
G1, G2, G3 = (A, P, B), (C, D, E), (addr(0x81), addr(0x82), addr(0x83))
G4, G5 = (addr(0x84), addr(0x85), addr(0x86)), (L, M, N)


def versions():
    touches = {A: [(10, 0)], P: [(5, 0)], B: [(8, 0)],
               C: [(20, 0), (300, 0)], D: [(30, 0)], E: [(40, 0)],
               G3[0]: [(1, 0)], G3[1]: [(2, 0)], G3[2]: [(3, 0)],
               G4[0]: [(1, 5)], G4[1]: [(2, 5)], G4[2]: [(3, 5)]}
    return SF.PoolVersions(touches, (0, 1000))


def cycle_rows():
    return [
        trow(G1, 100, 4.0), trow(G1, 105, 6.0),                                    # one version set -> one flow item, max 6.0
        trow(G2, 100, 2.0, combo="v3+v3+v3"), trow(G2, 400, 3.0, tokens=(USDG, X, Z), combo="v4+v3+v3", hooked=1),
        trow(G3, 100, 1.0), trow(G3, 700, 5.0),                                    # span 600 >= 600 -> stock (max 5.0)
        trow(G4, 100, 1.5, combo="v3+v3+v2"), trow(G4, 699, 2.5, combo="v3+v3+v2"),    # span 599 -> flow, one item (max 2.5)
        trow(G5, 100, 7.0),                                                        # L, M, N never touched: deciding L, stock
        trow(G1, 100, -1.0, status="QUOTED"), trow(G1, 100, 50.0, status="ERROR"),    # never counted
        trow(G1, 5000, 9.0),                                                       # beyond shard coverage (0..1000)
    ]


def test_stock_flow_cycles_hand_computed():
    sf = SF.stock_flow_cycles(cycle_rows(), versions(), 600)
    assert sf["positive_quote_rows"] == 10 and sf["uncovered_by_shards_rows"] == 1
    fl, sk = sf["flow"], sf["stock"]
    # flow: G1 -> 6.0 ; G2 -> two distinct versions of C (deciding C@20 for 2.0, then D@30 for 3.0) ; G4 -> 2.5
    assert fl["items"] == 4 and fl["value_sum_usd"] == pytest.approx(13.5)
    assert fl["p50_usd"] == pytest.approx(2.75) and fl["p90_usd"] == pytest.approx(5.1)
    assert fl["top1_share"] == pytest.approx(6.0 / 13.5) and fl["top3_share"] == pytest.approx(11.5 / 13.5)
    assert fl["top10_pools"][0] == {"pool": P, "value_usd": 6.0, "items": 1}           # P is the oldest of (A,P,B): deciding
    # stock: G3 (span 600) -> 5.0 ; G5 (never touched, deciding = first leg L on the PRE_WINDOW tie) -> 7.0
    assert sk["items"] == 2 and sk["value_sum_usd"] == pytest.approx(12.0) and sk["static_groups"] == 2
    assert sk["static_quote_rows"] == 3 and {x["pool"] for x in sk["top10_pools"]} == {G3[0], L}
    det = sf["flow_items_detail"]
    assert sorted(d["value"] for d in det) == [2.0, 2.5, 3.0, 6.0] and {d["deciding_pool"] for d in det} == {P, C, D, G4[0]}


def test_tri_quote_head_boundary_refresh_timeout_and_pin():
    rpc = TriRpc(head=100)
    tq, cl, _, ck = mk_tq(rpc)
    tq.head()
    rpc.head = 101
    status, row = tq.quote(T.Cycle((USDG, X, Y), (A, P, B)), 101, A, "TEST")
    assert status == T.ST_QUOTED and row["head"] >= 101
    assert cl.inner.quoter_calls() and all(int(p[1], 16) >= 101 for p in cl.inner.quoter_calls())
    rpc_cached = TriRpc(head=101)
    tq_cached, _, _, _ = mk_tq(rpc_cached)
    tq_cached.head()
    assert tq_cached.quote(T.Cycle((USDG, X, Y), (A, P, B)), 101, A, "TEST")[0] == T.ST_QUOTED
    assert sum(m == "eth_blockNumber" for m, _ in rpc_cached.log) == 1

    rpc2 = TriRpc(head=100)
    bucket = O.TokenBucket(1e6, clock=ck, sleep=ck.sleep)
    cl2 = O.MeteredClient(rpc2, bucket)
    tq2 = T.TriQuoter(cl2, graph(), "0x6001", [30.0], GAS_UNITS, 0, 20, clock=ck,
                      max_head_wait_s=0.1, sleep=ck.sleep)
    status, row = tq2.quote(T.Cycle((USDG, X, Y), (A, P, B)), 101, A, "TEST")
    assert status == T.ST_HEAD_BEHIND and row["head"] < 101
    assert not cl2.inner.quoter_calls()
    assert not any(m == "eth_call" and p[0]["to"] == O.POOL_WETH_USDG for m, p in rpc2.log)

    rpc3 = TriRpc(head=100)
    tq3, cl3, _, ck3 = mk_tq(rpc3)
    tq3.head()                              # cached head is below the trigger
    class CatchUpClock(FakeClock):
        def sleep(self, seconds):
            super().sleep(seconds)
            rpc3.head = 101                    # node catches up during the bounded wait
    ck3 = CatchUpClock()
    tq3.chain.clock, tq3.chain.sleep = ck3, ck3.sleep
    status, row = tq3.quote(T.Cycle((USDG, X, Y), (A, P, B)), 101, A, "TEST")
    assert status == T.ST_QUOTED and row["head"] == 101
    assert sum(m == "eth_blockNumber" for m, _ in rpc3.log) == 3  # initial cache + lag refresh + one retry


def test_stock_flow_cycles_span_boundary_599_vs_600():
    v = SF.PoolVersions({A: [(1, 0)], P: [(2, 0)], B: [(3, 0)]}, (0, 5000))
    r599 = [trow(G1, 100, 1.0), trow(G1, 699, 2.0)]
    r600 = [trow(G1, 100, 1.0), trow(G1, 700, 2.0)]
    assert SF.stock_flow_cycles(r599, v, 600)["flow"]["items"] == 1 and SF.stock_flow_cycles(r599, v, 600)["stock"]["items"] == 0
    s = SF.stock_flow_cycles(r600, v, 600)
    assert s["flow"]["items"] == 0 and s["stock"]["items"] == 1 and s["stock"]["value_sum_usd"] == 2.0


def test_stock_flow_cycles_direction_in_key_and_deciding_is_oldest_of_three():
    v = SF.PoolVersions({A: [(50, 0)], P: [(60, 0)], B: [(10, 0)]}, (0, 5000))      # B is the oldest -> deciding
    rows = [trow(G1, 100, 3.0), trow(G1, 101, 4.0, tokens=(USDG, Y, X))]            # two token orders = two directions
    sf = SF.stock_flow_cycles(rows, v, 600)
    assert sf["flow"]["items"] == 2 and sf["flow"]["top10_pools"][0]["pool"] == B


def test_report_tri_pre_signal_and_assumed_fee_are_separate_from_verified_amounts():
    valid = dict(trow(G1, 100, 6.0), trigger_block=99, v2_fee_assumed=[False, False, False])
    assumed = dict(trow(G2, 100, 8.0), trigger_block=99, v2_fee_assumed=[True, False, False])
    assumed_dup = dict(assumed, net_usd=7.0)
    pre = dict(trow(G4, 100, 50.0), trigger_block=101, v2_fee_assumed=[False, False, False])
    sec = R.tri_quotes_section([valid, assumed, assumed_dup, pre], None, versions(), 600)
    assert sec["pre_signal_state"] == {"rows": 1, "reference_net_usd": 50.0}
    assert sec["assumed_fee"]["rows"] == 2 and sec["assumed_fee"]["positive_profit_rows"] == 2
    assert sec["assumed_fee"]["flow_value_usd"] == 8.0 and sec["assumed_fee"]["top20_cycles"][0]["pools"] == list(G2)
    assert sec["quoted"] == 1 and sec["positive_gross"] == 1 and sec["positive_net"] == 1
    assert sec["stock_flow"]["flow"]["value_sum_usd"] == 6.0
    assert sec["stock_flow"]["stock"]["value_sum_usd"] == 0
    assert "8.0" not in sec["conclusion"]


def test_tri_head_equal_trigger_is_included_and_pre_signal_flag_propagates():
    edge = dict(trow(G1, 100, 3.0), trigger_block=100)
    pre = dict(trow(G2, 100, 99.0), trigger_block=101)
    sec = R.tri_quotes_section([edge, pre], {"enumerated_eligible": 4, "quoted_total": 2, "coverage_cycles": 0.5}, None)
    assert sec["quoted"] == 1 and sec["pre_signal_state"] == {"rows": 1, "reference_net_usd": 99.0}
    assert "ONCHAIN_PRE_SIGNAL_ROWS" in sec["flags"]
    assert sec["stats"]["quoted_total"] == 1 and sec["stats"]["coverage_cycles"] == pytest.approx(0.25)


def test_tri_coverage_counts_assumed_quotes_and_subtracts_pre_signal():
    valid = dict(trow(G1, 100, 6.0), trigger_block=99, v2_fee_assumed=[False, False, False])
    assumed = dict(trow(G2, 100, 8.0), trigger_block=99, v2_fee_assumed=[True, False, False])
    pre = dict(trow(G4, 100, 50.0), trigger_block=101, v2_fee_assumed=[False, False, False])
    sec = R.tri_quotes_section([valid, assumed, pre],
                              {"enumerated_eligible": 4, "quoted_total": 3, "coverage_cycles": 0.75}, None)
    assert sec["stats"]["quoted_total"] == 2
    assert sec["stats"]["coverage_cycles"] == pytest.approx(0.5)


def test_tri_assumed_top20_sorted_and_no_shards_pre_signal_path():
    rows = [dict(trow((A, P, B), 100, value), trigger_block=99, v2_fee_assumed=[True, False, False])
            for value in (2.0, 9.0, 5.0)]
    rows.append(dict(trow((A, P, B), 100, 100.0), trigger_block=101, v2_fee_assumed=[True, False, False]))
    sec = R.tri_quotes_section(rows, None, None)
    assert sec["quoted"] == 0 and sec["positive_net"] == 0
    assert sec["pre_signal_state"] == {"rows": 1, "reference_net_usd": 100.0}
    assert [r["net_usd"] for r in sec["assumed_fee"]["top20_cycles"]] == [9.0, 5.0, 2.0]
    assert sec["assumed_fee"]["positive_profit_rows"] == 3
    assert sec["breakdown"]["by_hooked_legs"] == {} and sec["breakdown"]["by_venue_combo"] == {}


def test_assumed_fee_hook_revert_and_breakdowns_are_separate():
    rv = {"inner": {"status": "HOOK_REVERT", "hook_address": "0xassumed"}}
    v = dict(trow(G2, 100, 7.0), v2_fee_assumed=[True, False, False], hooked_legs=2,
             venue_combo="v2+v3+v4", revert=rv)
    verified = dict(trow(G1, 100, 3.0), hooked_legs=0, venue_combo="v3+v3+v3")
    s = R.tri_quotes_section([v, verified], None, versions(), 600)
    assert s["positive_net"] == 1 and s["stock_flow"]["flow"]["value_sum_usd"] == 3.0
    assert s["assumed_fee"]["breakdown"]["by_hooked_legs"]["2"]["value_sum_usd"] == 7.0
    assert s["hook_revert"]["rows"] == 0 and s["hook_revert"]["assumed_fee"]["rows"] == 1


def test_assumed_and_verified_middle_tokens_exclude_repeated_base():
    valid = dict(trow(G1, 100, 3.0, tokens=(USDG, X, Y, USDG)),
                 trigger_block=99, base=USDG, v2_fee_assumed=[False, False, False])
    assumed = dict(trow(G2, 100, 7.0, tokens=(USDG, X, Y, USDG)),
                   trigger_block=99, base=USDG, v2_fee_assumed=[True, False, False])
    sec = R.tri_quotes_section([valid, assumed], None, None)
    verified_tokens = {x["token"] for x in sec["breakdown"]["middle_tokens_top10"]}
    assumed_tokens = set(sec["assumed_fee"]["breakdown"]["middle_tokens"])
    assert verified_tokens == assumed_tokens == {X, Y}


def test_m18_flow_dedup_key_keeps_full_pool_versions():
    v = SF.PoolVersions({A: [(1, 0), (150, 0)], P: [(2, 0), (150, 0)], B: [(3, 0), (150, 0)]}, (0, 500))
    sf = SF.stock_flow_cycles([trow(G1, 100, 2.0), trow(G1, 200, 3.0)], v, 600)
    assert sf["flow"]["items"] == 2 and sf["flow"]["value_sum_usd"] == 5.0


def test_tri_flow_dedup_key_keeps_every_pool_leg():
    other = (A, P, C)
    v = SF.PoolVersions({A: [(1, 0)], P: [(2, 0)], B: [(3, 0)], C: [(3, 0)]}, (0, 500))
    sf = SF.stock_flow_cycles([trow(G1, 100, 2.0), trow(other, 100, 3.0)], v, 600)
    assert sf["flow"]["items"] == 2 and sf["flow"]["value_sum_usd"] == 5.0


def test_m6_bytecode_hash_validation(tmp_path):
    code = "60016000"
    f = tmp_path / "runtime.hex"
    f.write_text(code)
    digest = __import__("hashlib").sha256(bytes.fromhex(code)).hexdigest()
    assert T.load_tri_bytecode(f, digest) == "0x" + code
    assert T.load_tri_bytecode(f, "0x" + digest) == "0x" + code
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        T.load_tri_bytecode(f, "0" * 64)


def test_m20_positive_profit_uses_net_not_gross():
    gross_only = dict(trow(G1, 100, 9.0), gross_usd=12.0, net_usd=-3.0)
    net_positive = dict(trow(G2, 100, 2.0), gross_usd=4.0, net_usd=2.0)
    sec = R.tri_quotes_section([gross_only, net_positive], None, None)
    assert sec["positive_gross"] == 2 and sec["positive_net"] == 1
    assert sec["breakdown"]["basis"] == "all_positive_net_rows_not_deduped"


# ---------------------------------------------------------------------------------------------- report section
def hook_rv(h):
    return {"status": "LegQuoteFailed", "leg_index": 1, "pool": P, "inner": {"status": "HOOK_REVERT", "hook_address": h}}


def test_report_tri_section_flow_stock_breakdown_and_incumbent_side_by_side():
    rows = cycle_rows() + [trow(G1, 100, None, status="LegQuoteFailed", revert=hook_rv("0xh1")) for _ in range(3)]
    rows += [trow(G1, 100, None, status="LegQuoteFailed", revert=hook_rv("0xh2")), trow(G1, 100, None, status="ZeroLegOutput")]
    for r in rows[:4]:
        r["still_positive_next_block"] = True
    rows[0]["still_positive_next_block"] = False
    wf = {"available": True, "classes": [{"class": "hooked_v4", "count": 1, "gross_usd": 1.0, "net_usd": 1.0, "net_n": 1},
                                         {"class": "three_plus_leg", "count": 345, "gross_usd": 900.0, "net_usd": 250.0, "net_n": 300}]}
    sec = R.tri_quotes_section(rows, {"x": 1}, versions(), 600, wf)
    assert sec["quoted"] == 11 and sec["status_counts"]["LegQuoteFailed"] == 4 and sec["status_counts"]["ZeroLegOutput"] == 1
    assert sec["positive_gross"] == 10 and sec["positive_net"] == 10                 # -1.0 net has gross 0.0: not positive
    assert sec["next_block_known"] == 4 and sec["next_block_still_positive_share"] == pytest.approx(3 / 4)
    sf = sec["stock_flow"]
    assert sf["flow"]["items"] == 4 and sf["flow"]["value_sum_usd"] == pytest.approx(13.5) and sf["stock"]["items"] == 2
    assert "flow_items_detail" not in sf
    bd = sec["breakdown"]
    assert bd["basis"] == "flow"
    assert bd["by_hooked_legs"] == {"0": {"items": 3, "value_sum_usd": pytest.approx(10.5)}, "1": {"items": 1, "value_sum_usd": 3.0}}
    assert bd["by_venue_combo"]["v3+v3+v3"] == {"items": 2, "value_sum_usd": pytest.approx(8.0)}
    assert bd["by_venue_combo"]["v3+v3+v2"] == {"items": 1, "value_sum_usd": 2.5} and bd["by_venue_combo"]["v4+v3+v3"]["items"] == 1
    assert [t["token"] for t in bd["middle_tokens_top10"]] == [X, Y, Z]
    assert bd["middle_tokens_top10"][0] == {"token": X, "items": 4, "value_sum_usd": pytest.approx(13.5)}
    assert bd["middle_tokens_top10"][1]["value_sum_usd"] == pytest.approx(10.5) and bd["middle_tokens_top10"][2]["value_sum_usd"] == 3.0
    inc = sec["incumbent_three_plus_leg"]
    assert inc["count"] == 345 and inc["net_usd"] == 250.0 and "不得相加" in inc["note"]
    assert "263.5" not in sec["conclusion"] and "263.5" not in json.dumps(sec) and sf["flow"]["value_sum_usd"] != 263.5
    assert sec["hook_revert"]["rows"] == 4 and sec["hook_revert"]["top10_hook_address"] == [
        {"hook_address": "0xh1", "rows": 3}, {"hook_address": "0xh2", "rows": 1}]
    assert "流量 4 项" in sec["conclusion"] and "STATIC_INVENTORY" in sec["conclusion"]


def test_report_tri_section_without_shards_and_without_waterfall():
    sec = R.tri_quotes_section(cycle_rows(), None, None, 600, None)
    assert sec["stock_flow"]["available"] is False and sec["incumbent_three_plus_leg"] is None
    assert sec["conclusion"].startswith("[未区分存量/流量")
    assert sec["breakdown"]["basis"] == "all_positive_net_rows_not_deduped"
    assert sec["breakdown"]["by_hooked_legs"]["1"]["items"] == 1
    assert R.tri_quotes_section([], None, None)["quoted"] == 0


def test_report_build_report_wires_tri_files_and_renders(tmp_path):
    shards = tmp_path / "shards"
    shards.mkdir()
    from tools.chain_census import collect as COL
    with gzip.open(shards / "logs_0_1000.jsonl.gz", "wt") as f:
        for pool, blk in ((A, 10), (P, 5), (B, 8)):
            f.write(json.dumps({"address": pool, "topics": [COL.TOPIC_V3_SWAP], "blockNumber": hex(blk), "logIndex": "0x0", "data": "0x"}) + "\n")
    q = tmp_path / "tri_quotes.jsonl.gz"
    with gzip.open(q, "wt") as f:
        pre = dict(trow(G2, 105, 90.0), trigger_block=106)
        f.write("".join(json.dumps(r) + "\n" for r in [trow(G1, 100, 4.0, still=True), trow(G1, 105, 6.0, still=False), pre]))
    (tmp_path / "tri_stats.json").write_text(json.dumps({"cycles_enumerated": 9}))
    dec = tmp_path / "decisions.jsonl"
    dec.write_text(json.dumps({"block": 1, "logIndex": 0, "applied": True, "pool": "0xa", "signals": []}) + "\n")
    rep = R.build_report(dec, None, None, {}, tri_quotes=q, shards_dir=shards, static_min_blocks=600)
    sec = rep["tri_quotes"]
    assert sec["stats"] == {"cycles_enumerated": 9, "pre_signal_rows": 1} and sec["stock_flow"]["flow"]["items"] == 1
    assert "ONCHAIN_PRE_SIGNAL_ROWS" in rep["report_flags"]
    assert sec["stock_flow"]["flow"]["value_sum_usd"] == 6.0 and sec["next_block_still_positive_share"] == 0.5
    md = R.render_md(rep)
    assert "## 三角环路（链上精确报价）" in md and "HOOK_REVERT" in md and "不得相加" in md
    assert "tri_quotes" not in R.build_report(dec, None, None, {})
    ns = R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m", "--tri-quotes", "q", "--tri-stats", "s"])
    assert ns.tri_quotes == Path("q") and ns.tri_stats == Path("s")


def test_report_degrade_prefix_reaches_tri_conclusion():
    sec = R.tri_quotes_section(cycle_rows(), None, versions(), 600, None)
    rep = {"report_flags": ["EPISODES_UNFILTERED"], "tri_quotes": sec}
    R._degrade(rep)
    assert rep["tri_quotes"]["conclusion"].startswith("[降级: EPISODES_UNFILTERED] ")


def test_tri_inferred_fee_override_and_three_report_buckets():
    meta = {A: {"status":"RESOLVED", "token0":USDG, "token1":X, "kind":"v2", "fee":0}}
    graph = T.build_graph(meta, v2_fee_bps=30, v2_fee_table={A:{"fee_bps":25,"status":"CONSISTENT_TIGHT"}})
    assert graph.pools[A].info["v2_fee_bps"] == 25
    assert graph.pools[A].info["v2_fee_source"] == "INFERRED"
    assert graph.pools[A].info["v2_fee_assumed"] is False
    inferred = dict(trow(G1, 100, 4.0), v2_fee_source_legs=["INFERRED", None, None],
                    v2_fee_inferred_legs=[True, False, False], v2_fee_assumed_legs=[False]*3)
    assumed = dict(trow(G2, 100, 8.0), v2_fee_assumed_legs=[True, False, False])
    verified = dict(trow(G3, 100, 3.0), v2_fee_assumed_legs=[False]*3)
    sec = R.tri_quotes_section([inferred, assumed, verified], None)
    assert sec["inferred_fee"]["rows"] == 1 and sec["assumed_fee"]["rows"] == 1
    assert sec["positive_net"] == 1


def test_tri_assumed_fee_reestimate_exact_scaling_and_unresolved():
    from tools.chain_census.tri_assumed_verify import reestimate
    row = {"pools":[A, B], "venues":["v2", "v3"], "v2_fee_assumed_legs":[True, False],
           "gross_usd":10.0, "net_usd":8.0}
    got = reestimate(row, {A.lower():{"fee_bps":25,"status":"CONSISTENT_TIGHT"}})
    expected = 10.0 * (0.9975 / 0.997)
    assert got["gross_usd"] == pytest.approx(expected)
    assert got["net_usd"] == pytest.approx(8 + expected - 10)
    assert reestimate(row, {A.lower():{"fee_bps":25,"status":"UNRESOLVED"}})["classification"] == "无法判定"


def test_tri_fee_inference_adapts_shard_v2_sync_swap_layout(tmp_path):
    import gzip, json
    from tools.chain_census.collect import TOPIC_V2_SYNC, TOPIC_V2_SWAP
    from tools.chain_census.tri_assumed_verify import infer_pool_table
    pool = A.lower()
    # Canonical V2 Swap: amount0In=100, amount1Out=98; Sync carries post-reserves.
    # With pre-reserves 10000/10000 this is feasible at the 20 bps integer fee.
    def word(n): return f"{n:064x}"
    records=[]
    pre0, pre1 = 10000, 10000
    for i in range(5):
        ain=100+i; out=(ain*9970*10000)//(10000*10000+ain*9970)
        post0, post1=pre0+ain, pre1-out
        records += [
            {"address":pool,"topics":[TOPIC_V2_SYNC],"data":"0x"+word(post0)+word(post1),"blockNumber":hex(100+i),"transactionIndex":"0x0","logIndex":"0x0"},
            {"address":pool,"topics":[TOPIC_V2_SWAP],"data":"0x"+word(ain)+word(0)+word(0)+word(out)+word(0)+word(0),"blockNumber":hex(100+i),"transactionIndex":"0x0","logIndex":"0x1"},
        ]
        pre0, pre1 = post0, post1
    with gzip.open(tmp_path/"logs_100_200.jsonl.gz","wt") as f:
        for r in records: f.write(json.dumps(r)+"\n")
    table=infer_pool_table(tmp_path,[pool])
    assert table[pool]["total_swaps"] == 5
    assert table[pool]["status"] in ("CONSISTENT_TIGHT", "UNRESOLVED")
