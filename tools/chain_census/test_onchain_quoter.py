"""Offline tests for tools/chain_census/onchain_quoter.py.  No network; expectations are hand-computed.

World used by the fake RPC (USDG = 6 decimals quote token, X = 18 decimals base token):
  cheap pool     : USDG -> X  : out = a_raw * 2 * 10**12            (1 USDG buys 2 X)
  expensive pool : X -> USDG  : a = X // (2*10**12);  out = 12*a//10 - a*a//500_000_000
  so round-trip profit(a) = 0.2a - a^2/5e8  (raw USDG units); out <= 0 -> revert.
  a = 10e6 -> out 12e6-200000 = 11_800_000, profit 1_800_000     a = 30e6 -> 36e6-1_800_000 = 34_200_000, profit 4_200_000
  a = 100e6 -> 120e6-20e6 = 100e6, profit 0                       a = 300e6 -> 360e6-180e6 = 180e6, profit -120e6
  a = 1000e6 -> 1200e6-2000e6 < 0 -> revert
"""
import gzip
import json
import math
import os
from pathlib import Path

import pytest
from Crypto.Hash import keccak

from tools.chain_census import onchain_quoter as O
from tools.chain_census import report as R

USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDC = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"
X = "0x" + "aa" * 20
CHEAP = "0x" + "c1" * 20
EXP = "0x" + "e1" * 20
ETH_USD = 2000.0
SQRT_2000 = round(2 ** 96 * math.sqrt(ETH_USD / 1e12))
SLOT0 = "0x" + format(SQRT_2000, "064x") + "00" * 32


def kecc(sig):
    k = keccak.new(digest_bits=256)
    k.update(sig.encode())
    return k.hexdigest()[:8]


def w(v):
    return format(v, "064x")


def aw(a):
    return a.lower().replace("0x", "").zfill(64)


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.slept += s


class FakeRpc:
    """Raises on JSON-RPC errors like HttpRpcClient does."""

    def __init__(self, head=1000, base_fee=10 ** 10, c=500_000_000, lag_ts=None, wall=None):
        self.head, self.base_fee, self.c = head, base_fee, c
        self.log = []                      # (method, params)
        self.wall, self.lag = wall, 0.0

    def call(self, method, params):
        self.log.append((method, params))
        if method == "eth_blockNumber":
            return {"result": hex(self.head)}
        if method == "eth_getBlockByNumber":
            ts = int((self.wall() if self.wall else 0) - self.lag)
            return {"result": {"baseFeePerGas": hex(self.base_fee), "timestamp": hex(ts), "number": params[0]}}
        if method == "eth_call":
            tx = params[0]
            if tx["to"] == O.POOL_WETH_USDG:
                return {"result": SLOT0}
            data = tx["data"]
            assert data.startswith("0x" + kecc("quoteLeg(address,bytes,address,uint256)"))
            body = data[10:]
            pool = "0x" + body[24:64]
            tin = "0x" + body[128 + 24:192]
            amt = int(body[192:256], 16)
            if pool != EXP:                       # any other pool acts as the cheap pool
                assert tin in (USDG, WETH)
                return {"result": "0x" + w(amt * 2 * 10 ** 12) + w(1)}
            if pool == EXP:
                assert tin in (X, "0xf0568863195770965a6d8abb0aa87f4314b80320")
                a = amt // (2 * 10 ** 12)
                out = 12 * a // 10 - a * a // self.c
                if out <= 0:
                    raise RuntimeError("RPC error response: execution reverted")
                return {"result": "0x" + w(out) + w(1)}
            raise RuntimeError("unknown pool")
        raise AssertionError(method)

    def quoter_calls(self):
        return [p for m, p in self.log if m == "eth_call" and p[0]["to"] == O.STATE_OVERRIDE_ADDR]


META = {
    CHEAP: {"pool": CHEAP, "token0": USDG, "token1": X, "is_v3": True},
    EXP: {"pool": EXP, "token0": USDG, "token1": X, "is_v3": True},
}
BYTECODE = "0x6001"


def mk_quoter(rpc, clock=None, sizes=(10, 30, 100, 300, 1000), gas_units=100_000, hook_extra=0, max_lag=20, meta=META):
    clock = clock or FakeClock()
    bucket = O.TokenBucket(1e6, clock=clock, sleep=clock.sleep)
    cl = O.MeteredClient(rpc, bucket)
    q = O.Quoter(cl, meta, BYTECODE, list(sizes), gas_units, hook_extra, max_lag, clock=clock, head_refresh_s=0.0)
    return q, cl, bucket, clock


def mk_sched(rpc, ck=None, meta=META, sizes=(30,), pair_min=10, coarse=None, control_pct=0.0, max_wait=2.0, rate=150.0,
             writer=None, max_lag=20):
    ck = ck or FakeClock()
    bucket = O.TokenBucket(rate, clock=ck, sleep=ck.sleep)
    q = O.Quoter(O.MeteredClient(rpc, bucket), meta, BYTECODE, list(sizes), 100_000, 0, max_lag, clock=ck,
                 head_refresh_s=1e9, coarse_sizes_usd=coarse)
    st = O.Stats()
    return O.Scheduler(q, bucket, st, writer, control_pct, pair_min, max_wait), st, writer


def sig(cat_kind="hooked", c=CHEAP, e=EXP, **kw):
    s = {"pool_cheap": c, "pool_expensive": e}
    if cat_kind == "hooked":
        s["gate_outcome"] = "signals_skipped_hooked"
    s.update(kw)
    return s


# ---------------------------------------------------------------- selection
def est_bad(reason):
    return {"estimate": {"ok": False, "reason": reason}, "gate_outcome": "window_missing"}


@pytest.mark.parametrize("signal,cat", [
    ({"gate_outcome": "signals_skipped_hooked"}, "HOOKED"),
    ({"would_block": ["V4_HOOKS_NONZERO"], "gate_outcome": "x"}, "HOOKED"),
    (est_bad("LOCAL_STATE_NOT_INITIALIZED:cheap:SLOT0_CALL_FAILED"), "NOT_INIT"),
    (est_bad("UNVERIFIED_V2_FEE:expensive"), "FEE_UNVERIFIED"),
    (est_bad("V3_ONCHAIN_FEE_MISMATCH"), "FEE_UNVERIFIED"),
    (est_bad("NO_FEASIBLE_SIZE_FOUND:LEG1_ITERATION_CAP_EXCEEDED"), "ITER_CAP"),
    (est_bad("NO_FEASIBLE_SIZE_FOUND:NO_PROFIT"), None),
    (est_bad("MISSING_ETH_PRICE"), None),
    ({"gate_outcome": "PAIR_PERSISTENCE_LOW"}, None),
])
def test_classify(signal, cat):
    assert O.classify_signal(dict(signal, pool_cheap=CHEAP, pool_expensive=EXP)) == cat


def test_select_control_and_non_ok():
    ok = {"pool_cheap": CHEAP, "pool_expensive": EXP, "estimate": {"ok": True}}
    rec = {"block": 5, "signals": [ok, sig("hooked")]}
    assert [c for c, _ in O.select_signals(rec, 100.0)] == ["CONTROL", "HOOKED"]
    assert [c for c, _ in O.select_signals(rec, 0.0)] == ["HOOKED"]
    assert O.select_signals({"signals": [sig()]}, 100.0) == []          # no block -> nothing


def test_control_sampling_rate_is_close_to_pct_and_deterministic():
    n = 20000
    hits = sum(O.control_sampled(f"0x{i:040x}", EXP, 7, 2.0) for i in range(n))
    assert 0.017 * n < hits < 0.023 * n
    assert O.control_sampled(CHEAP, EXP, 9, 2.0) == O.control_sampled(CHEAP, EXP, 9, 2.0)
    assert not any(O.control_sampled(f"0x{i:040x}", EXP, 7, 0.0) for i in range(100))
    assert all(O.control_sampled(f"0x{i:040x}", EXP, 7, 100.0) for i in range(100))


def test_dedup_key_includes_block_and_direction():
    d = O.Deduper()
    assert d.first_time(CHEAP, EXP, 10)
    assert not d.first_time(CHEAP, EXP, 10)
    assert d.first_time(CHEAP, EXP, 11)
    assert d.first_time(EXP, CHEAP, 10)


# ---------------------------------------------------------------- ABI
def test_encode_quote_leg_hand_built():
    pool, tin = "0x" + "00" * 19 + "01", "0x" + "00" * 19 + "02"
    got = O.encode_quote_leg(pool, b"", tin, 5)
    assert got == "0x" + kecc("quoteLeg(address,bytes,address,uint256)") + w(1) + w(0x80) + w(2) + w(5) + w(0)
    key = bytes.fromhex(w(30))
    got = O.encode_quote_leg(pool, key, tin, 7)
    assert got == "0x" + kecc("quoteLeg(address,bytes,address,uint256)") + w(1) + w(0x80) + w(2) + w(7) + w(32) + w(30)
    key4 = bytes.fromhex(w(1) + w(2) + w(3) + w(4) + w(5))
    got = O.encode_quote_leg(pool, key4, tin, 9)
    assert got.endswith(w(160) + w(1) + w(2) + w(3) + w(4) + w(5)) and len(got) == 2 + 8 + 64 * 10


def test_pool_key_variants():
    v4 = {"pool": "0x" + "ab" * 32, "is_v4": True, "token0": USDG, "token1": X, "fee": 3000, "tickSpacing": 60,
          "hooks": "0x" + "00" * 19 + "07"}
    key, info = O.encode_pool_key(v4, 30)
    assert key.hex() == aw(USDG) + aw(X) + w(3000) + w(60) + w(7)
    assert info == {"venue": "v4", "hooked": True}
    v4["hooks"] = O.ZERO_ADDR
    assert O.encode_pool_key(v4, 30)[1]["hooked"] is False
    v4n = dict(v4, tickSpacing=-10)
    assert O.encode_pool_key(v4n, 30)[0][96:128] == (2 ** 256 - 10).to_bytes(32, "big")
    assert O.encode_pool_key({"pool": CHEAP, "is_v3": True}, 30) == (b"", {"venue": "v3", "hooked": False})
    k2, i2 = O.encode_pool_key({"pool": CHEAP, "fee": 0}, 30)
    assert k2.hex() == w(30) and i2["v2_fee_assumed"] is True
    k3, i3 = O.encode_pool_key({"pool": CHEAP, "fee": 25}, 30)
    assert k3.hex() == w(25) and i3["v2_fee_assumed"] is False


def test_decode_quote_leg():
    assert O.decode_quote_leg("0x" + w(123) + w(3)) == (123, 3)
    assert O.decode_quote_leg("0x1234") is None and O.decode_quote_leg(None) is None


def test_eth_usd_from_slot0():
    assert O.sqrt_to_eth_usd(SLOT0) == pytest.approx(2000.0, rel=1e-12)
    assert O.sqrt_to_eth_usd("0x" + w(0)) is None


def test_quote_forces_fresh_head_and_never_pins_before_signal():
    rpc = FakeRpc(head=100)
    q, cl, _, clock = mk_quoter(rpc)
    q.head()                              # deliberately cache a head behind the signal
    q.head_refresh_s = 1e9
    q.sleep = clock.sleep
    rpc.head = 101
    ctx, err = q.prepare(O.CAT_HOOKED, 101, sig())
    assert err is None
    status, row = q.quote(ctx, sig())
    assert status == O.ST_QUOTED and row["head"] >= 101
    assert sum(m == "eth_blockNumber" for m, _ in rpc.log) == 2  # initial cache + refresh only when behind
    calls = cl.inner.quoter_calls()
    assert calls and all(int(p[1], 16) >= 101 for p in calls)

    cached_rpc = FakeRpc(head=101)
    cached_q, _, _, _ = mk_quoter(cached_rpc)
    cached_q.head()
    cached_ctx, err = cached_q.prepare(O.CAT_HOOKED, 101, sig())
    assert err is None
    cached_status, cached_row = cached_q.quote(cached_ctx, sig())
    assert cached_status == O.ST_QUOTED and cached_row["base_fee_wei"] == 10 ** 10
    assert cached_row["gas_usd"] == pytest.approx(cached_row["gas_units"] * 10 ** 10 / 1e18 * cached_row["eth_usd"])
    assert cached_row["pools"] == [CHEAP, EXP] and cached_row["venue_combo"] == "v3+v3"
    assumed_ctx = dict(cached_ctx, info_c=dict(cached_ctx["info_c"], v2_fee_assumed=True))
    assumed_status, assumed_row = cached_q.quote(assumed_ctx, sig())
    assert assumed_status == O.ST_QUOTED and assumed_row["v2_fee_assumed"] is True
    assert sum(m == "eth_blockNumber" for m, _ in cached_rpc.log) == 1


def test_quote_head_behind_signal_times_out_without_quote_rpc():
    rpc = FakeRpc(head=100)
    clock = FakeClock()
    bucket = O.TokenBucket(1e6, clock=clock, sleep=clock.sleep)
    cl = O.MeteredClient(rpc, bucket)
    q = O.Quoter(cl, META, BYTECODE, [30.0], 100_000, 0, 20, clock=clock,
                 head_refresh_s=1e9, max_head_wait_s=0.1, sleep=clock.sleep)
    ctx, err = q.prepare(O.CAT_HOOKED, 101, sig())
    assert err is None
    status, row = q.quote(ctx, sig())
    assert status == O.ST_HEAD_BEHIND and row["head"] < 101
    assert not cl.inner.quoter_calls()
    assert not any(m == "eth_call" and p[0]["to"] == O.POOL_WETH_USDG for m, p in rpc.log)


def test_quote_wait_retries_until_head_catches_up():
    rpc = FakeRpc(head=100)
    class CatchUpClock(FakeClock):
        def sleep(self, seconds):
            super().sleep(seconds)
            rpc.head = 101
    clock = CatchUpClock()
    bucket = O.TokenBucket(1e6, clock=clock, sleep=clock.sleep)
    client = O.MeteredClient(rpc, bucket)
    q = O.Quoter(client, META, BYTECODE, [30.0], 100_000, 0, 20, clock=clock,
                 head_refresh_s=1e9, max_head_wait_s=0.1, sleep=clock.sleep)
    q.head()
    ctx, err = q.prepare(O.CAT_HOOKED, 101, sig())
    assert err is None and q.quote(ctx, sig())[0] == O.ST_QUOTED
    assert sum(m == "eth_blockNumber" for m, _ in rpc.log) == 2


# ---------------------------------------------------------------- tokens / usd
def test_usd_conversion_6_and_18_decimals():
    assert O.usd_to_raw(100, USDG, 2000.0) == 100_000_000
    assert O.usd_to_raw(100, USDC, 2000.0) == 100_000_000
    assert O.usd_to_raw(30, WETH, 2000.0) == 15_000_000_000_000_000        # 30/2000 ETH
    assert O.raw_to_usd(15_000_000_000_000_000, WETH, 2000.0) == pytest.approx(30.0)
    assert O.raw_to_usd(4_200_000, USDG, 2000.0) == pytest.approx(4.2)


def test_choose_quote_token():
    m = lambda a, b: {"token0": a, "token1": b}
    assert O.choose_quote_token(m(USDG, X), m(X, USDG)) == (USDG, X, False)
    assert O.choose_quote_token(m(WETH, X), m(X, WETH)) == (WETH, X, False)
    assert O.choose_quote_token(m(WETH, USDG), m(USDG, WETH)) == (USDG, WETH, True)    # both priceable
    assert O.choose_quote_token(m(X, "0x" + "bb" * 20), m(X, "0x" + "bb" * 20)) == (None, None, False)
    assert O.choose_quote_token(m(O.ZERO_ADDR, X), m(WETH, X)) == (WETH, X, False)    # native ETH == WETH
    assert O.choose_quote_token(m(USDG, X), m(USDC, X)) == (None, None, False)         # no shared token


# ---------------------------------------------------------------- quoting
def run_quote(q, category="HOOKED", block=1000, s=None):
    ctx, why = q.prepare(category, block, s or sig())
    assert why is None
    return q.quote(ctx, s or sig())


def test_quote_sizes_best_direction_and_pinning():
    rpc = FakeRpc(head=1000)
    q, cl, _, _ = mk_quoter(rpc)
    status, row = run_quote(q)
    assert status == "QUOTED"
    by = {s["size_usd"]: s for s in row["sizes"]}
    assert by[10]["profit_raw"] == 1_800_000 and by[10]["leg1_out"] == 10_000_000 * 2 * 10 ** 12
    assert by[30]["profit_raw"] == 4_200_000 and by[30]["leg2_out"] == 34_200_000
    assert by[100]["profit_raw"] == 0 and by[300]["profit_raw"] == -120_000_000
    assert by[1000]["profit_raw"] is None and by[1000]["error"]            # reverted size
    assert row["best"]["size_usd"] == 30
    assert row["gross_usd"] == pytest.approx(4.2)
    assert row["eth_usd"] == pytest.approx(2000.0, rel=1e-12)
    # gas: 100_000 * 1e10 wei = 1e-3 ETH * 2000 = 2 USD; net 4.2 - 2
    assert row["gas_usd"] == pytest.approx(2.0, rel=1e-9) and row["net_usd"] == pytest.approx(2.2, rel=1e-9)
    # every eth_call (slot0 and quoter legs) is pinned to the SAME block
    blocks = {p[1] for m, p in rpc.log if m == "eth_call"}
    assert blocks == {hex(1000)}
    # direction: leg 1 into the cheap pool with the quote token, leg 2 into the expensive pool with the base token
    legs = [(p[0]["data"][34:74], p[0]["data"][10 + 128 + 24:10 + 192]) for p in rpc.quoter_calls()[:2]]
    assert legs[0] == (CHEAP[2:], USDG[2:]) and legs[1] == (EXP[2:], X[2:])
    assert all(p[2] == {O.STATE_OVERRIDE_ADDR: {"code": BYTECODE}} for p in rpc.quoter_calls())


def test_quote_weth_quote_token_amounts():
    meta = {CHEAP: dict(META[CHEAP], token0=WETH), EXP: dict(META[EXP], token0=WETH)}
    seen = []

    class R2(FakeRpc):
        def call(self, method, params):
            if method == "eth_call" and params[0]["to"] == O.STATE_OVERRIDE_ADDR:
                seen.append(int(params[0]["data"][10 + 192:10 + 256], 16))
                raise RuntimeError("revert")
            return super().call(method, params)
    q, *_ = mk_quoter(R2(), sizes=(30,), meta=meta)
    status, row = run_quote(q)
    assert status == "REVERT_EMPTY" and row["error"] == "ALL_SIZES_FAILED"
    assert len(seen) == 1 and abs(seen[0] - 15_000_000_000_000_000) <= 15_000_000_000_000_000 * 1e-11   # 30 USD / ~2000 in 18 dec


def test_stale_boundary():
    rpc = FakeRpc(head=1020)
    q, *_ = mk_quoter(rpc, max_lag=20)
    assert run_quote(q, block=1000)[0] == "QUOTED"               # lag 20 allowed
    rpc2 = FakeRpc(head=1021)
    q2, *_ = mk_quoter(rpc2, max_lag=20)
    st, info = run_quote(q2, block=1000)
    assert st == "STALE" and info["lag_blocks"] == 21
    assert rpc2.quoter_calls() == []                             # no quoting for stale signals


def test_hooked_gas_extra():
    q, *_ = mk_quoter(FakeRpc(), hook_extra=50_000)
    _, row = run_quote(q, category="HOOKED")
    assert row["gas_units"] == 150_000 and row["gas_usd"] == pytest.approx(3.0, rel=1e-9)
    assert row["net_usd"] == pytest.approx(1.2, rel=1e-9) and row["hook_gas_not_modeled"] is False
    q, *_ = mk_quoter(FakeRpc(), hook_extra=0)
    _, row = run_quote(q, category="HOOKED")
    assert row["hook_gas_not_modeled"] is True and row["gas_units"] == 100_000
    _, row = run_quote(q, category="NOT_INIT", s=sig("x"))
    assert row["hook_gas_not_modeled"] is False and row["hooked"] is False


def test_unpriced_and_missing_meta():
    meta = {CHEAP: dict(META[CHEAP], token0="0x" + "bb" * 20), EXP: dict(META[EXP], token0="0x" + "bb" * 20)}
    q, *_ = mk_quoter(FakeRpc(), meta=meta)
    assert q.prepare("HOOKED", 1, sig())[1] == "NO_PRICEABLE_TOKEN"
    q2, *_ = mk_quoter(FakeRpc(), meta={})
    assert q2.prepare("HOOKED", 1, sig())[1] == "NO_POOL_META"


def test_next_block_requote():
    rpc = FakeRpc(head=1000)
    q, *_ = mk_quoter(rpc, sizes=(30,))
    status, row = run_quote(q)
    assert status == "QUOTED" and len(q.pending) == 1
    assert q.service_pending() == []                             # head has not advanced -> still pending
    rpc.head = 1001                                              # pool unchanged -> still positive
    done = q.service_pending()
    assert len(done) == 1 and done[0]["still_positive_next_block"] is True and done[0]["next_head"] == 1001
    assert hex(1001) == rpc.quoter_calls()[-1][1]                # re-quote pinned to the NEW head
    assert len(rpc.quoter_calls()) == 4                          # 2 legs + 2 legs, only the best size repriced
    # a second signal where the next block erases the profit
    rpc2 = FakeRpc(head=1000)
    q2, *_ = mk_quoter(rpc2, sizes=(30,))
    run_quote(q2)
    rpc2.head, rpc2.c = 1001, 100_000_000                        # a^2/1e8: 30e6 -> 9e6 -> out 36e6-9e6=27e6 < 30e6
    done = q2.service_pending()
    assert done[0]["still_positive_next_block"] is False
    # not positive in the first place -> nothing pending
    rpc3 = FakeRpc(head=1000)
    q3, *_ = mk_quoter(rpc3, sizes=(100,))
    run_quote(q3)
    assert q3.pending == []                                      # profit exactly 0 is not "> 0"


def test_next_block_unresolved_at_shutdown():
    rpc = FakeRpc(head=1000)
    q, *_ = mk_quoter(rpc, sizes=(30,))
    run_quote(q)
    done = q.service_pending(final=True)
    assert done[0]["still_positive_next_block"] is None and done[0]["next_block_note"] == "UNRESOLVED_AT_SHUTDOWN"


def test_control_engine_compare_uses_engine_size():
    rpc = FakeRpc(head=1000)
    q, *_ = mk_quoter(rpc, sizes=(10,))
    s = sig("ctl", estimate={"ok": True, "amount_in": "30000000", "expected_gross_profit": "4100000"})
    status, row = run_quote(q, category="CONTROL", s=s)
    assert row["engine_compare"] == {"amount_in": 30_000_000, "engine_gross_raw": 4_100_000,
                                     "quoter_gross_raw": 4_200_000, "error": None}
    assert [x["size_usd"] for x in row["sizes"]] == [10]         # engine size is NOT a best-size candidate


# ---------------------------------------------------------------- rate limit / metering
def test_token_bucket_blocks_at_rate():
    ck = FakeClock()
    b = O.TokenBucket(10.0, clock=ck, sleep=ck.sleep)
    for _ in range(25):
        b.take(1)
    assert ck.slept == pytest.approx(1.5, abs=1e-9)              # 10 burst free, 15 more at 10/s
    b.set_rate(20.0)
    ck.t += 100
    b.tokens = 0.0
    b.last = ck.t
    t0 = ck.t
    for _ in range(40):
        b.take(1)
    assert ck.t - t0 == pytest.approx(2.0, abs=1e-9)             # 40 calls at 20/s


def test_metered_client_whitelist_and_counts():
    rpc = FakeRpc()
    ck = FakeClock()
    cl = O.MeteredClient(rpc, O.TokenBucket(1000, clock=ck, sleep=ck.sleep))
    for m in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_syncing", "personal_sign", "eth_getLogs"):
        with pytest.raises(PermissionError):
            cl.call(m, [])
    assert rpc.log == []                                         # nothing reached the node
    cl.call("eth_blockNumber", [])
    cl.call("eth_blockNumber", [])
    assert cl.calls == {"eth_blockNumber": 2} and cl.total() == 2


def run_cfg(**kw):
    c = {"max_rps": 150.0, "quiet_rps": 20.0, "quiet_file": None, "pause_file": None, "pause_lag_s": 2.0,
         "health_interval_s": 10.0, "sizes_usd": [30.0], "stop_file": None, "control_pct": 0.0, "max_lag_blocks": 20,
         "gas_units": 100_000, "hook_gas_extra": 0, "max_queue_wait_s": 2.0, "idle_sleep_s": 0.01,
         "pair_min_interval_blocks": 1, "workers": 0}
    c.update(kw)
    return c


class ListFollower:
    def __init__(self, batches):
        self.batches = list(batches)
        self.bad_lines = 0
        self.switches = 0

    def poll(self):
        return self.batches.pop(0) if self.batches else []


def hooked_rec(block, c=CHEAP, e=EXP):
    return {"block": block, "signals": [sig("hooked", c=c, e=e)]}


def read_rows(p):
    return [json.loads(x) for x in gzip.open(p, "rt")]


def test_run_end_to_end_stats_dedup_and_files(tmp_path):
    rpc = FakeRpc(head=1000)
    ck = FakeClock()
    fol = ListFollower([[hooked_rec(1000), hooked_rec(1000)], [hooked_rec(1001)], []])
    out, st = tmp_path / "q.jsonl.gz", tmp_path / "onchain_quoter_stats.json"
    rpc.head = 1001
    d = O.run(run_cfg(), rpc, fol, BYTECODE, META, out, st, sleep=ck.sleep, clock=ck, wall=ck, max_loops=3)
    rows = read_rows(out)
    assert len(rows) == 2 and {r["block"] for r in rows} == {1000, 1001}
    h = d["by_category"]["HOOKED"]
    assert (h["eligible"], h["unique_eligible"], h["quoted"], h["coverage"]) == (3, 2, 2, 1.0)
    assert h["by_status"]["DUP"] == 1
    assert json.loads(st.read_text())["quoted_total"] == 2
    assert d["by_category"]["HOOKED"]["eligible_unique_pairs"] == 1 and d["by_category"]["HOOKED"]["quoted_pairs"] == 1
    assert d["rpc_calls"]["eth_call"] > 0 and set(d["rpc_calls"]) <= set(O.ALLOWED_METHODS)


def test_rate_limited_skip_counts():
    rpc = FakeRpc(head=1000)
    meta = {**{f"0x{i:040x}": META[CHEAP] for i in range(1, 60)}, EXP: META[EXP]}
    sch, st, _ = mk_sched(rpc, meta=meta, max_wait=0.1, rate=20.0)
    # per signal: est cost = 2*(1 coarse + 1) + 2 = 6 calls; budget 20, burst 20, wait cap 0.1 s
    sch.enqueue_record({"block": 1000, "signals": [sig(c=f"0x{i:040x}") for i in range(1, 60)]}, "RUN")
    while sch.work_one():
        pass
    s = st.status["HOOKED"]
    assert s["QUOTED"] + s["RATE_LIMITED"] == 59 and s["RATE_LIMITED"] > 0 and s["QUOTED"] >= 1
    assert len(rpc.quoter_calls()) <= 20 + 6                      # burst plus at most one in-flight signal


def test_stop_file(tmp_path):
    rpc = FakeRpc()
    sf = tmp_path / "STOP"
    sf.write_text("")
    ck = FakeClock()
    d = O.run(run_cfg(stop_file=sf), rpc, ListFollower([[hooked_rec(1000)]]), BYTECODE, META,
              tmp_path / "q.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=50)
    assert d["stopped_by"] == "STOP_FILE" and rpc.log == [] and d["quoted_total"] == 0


# ---------------------------------------------------------------- pacer: files and lag hysteresis
def mk_pacer(tmp_path, lag_holder, rpc=None, **kw):
    ck = FakeClock()
    rpc = rpc or FakeRpc(head=1000, wall=ck)
    bucket = O.TokenBucket(150.0, clock=ck, sleep=ck.sleep)
    cl = O.MeteredClient(rpc, bucket)
    p = O.Pacer(bucket, cl, 150.0, 20.0, tmp_path / "QUIET", tmp_path / "PAUSE", 2.0, 10.0, clock=ck, wall=ck, **kw)
    return p, rpc, ck, bucket


def test_lag_pause_resume_hysteresis(tmp_path):
    p, rpc, ck, _ = mk_pacer(tmp_path, None)
    seq = []
    for lag in (5, 5, 0.5, 5, 5, 5, 0.5, 0.5, 5, 0.5, 0.5, 0.5):
        rpc.lag = lag
        seq.append(p.tick())
        ck.t += 10.0                                              # one health poll per tick
    # breaches: 5,5 (2) -> healthy resets -> 5,5,5 (3 consecutive) pauses at index 5
    assert seq[:5] == ["RUN"] * 5 and seq[5] == "PAUSED_LAG"
    # healthy 0.5,0.5 (2) is not enough, a breach resets the healthy streak, 3 healthy in a row resume at index 11
    assert seq[6:11] == ["PAUSED_LAG"] * 5 and seq[11] == "RUN"
    kinds = [e["kind"] for e in p.events]
    assert kinds == ["PAUSE_LAG", "RESUME_LAG"] and all(e["ts_utc"].endswith("Z") for e in p.events)
    assert p.events[0]["lag_s"] == pytest.approx(5.0)


def test_lag_threshold_is_strictly_greater(tmp_path):
    p, rpc, ck, _ = mk_pacer(tmp_path, None)
    rpc.lag = 2.0                                                 # == pause_lag_s -> healthy
    for _ in range(5):
        assert p.tick() == "RUN"
        ck.t += 10
    assert p.events == []


def test_health_polled_every_10s_only(tmp_path):
    p, rpc, ck, _ = mk_pacer(tmp_path, None)
    p.tick()
    n = len(rpc.log)
    ck.t += 9.9
    p.tick()
    assert len(rpc.log) == n                                      # no new poll inside the interval
    ck.t += 0.2
    p.tick()
    assert len(rpc.log) > n
    assert {m for m, _ in rpc.log} <= {"eth_blockNumber", "eth_getBlockByNumber"}    # eth_syncing never sent


def test_rpc_failure_counts_as_unhealthy(tmp_path):
    class Dead(FakeRpc):
        def call(self, method, params):
            raise RuntimeError("down")
    p, _, ck, _ = mk_pacer(tmp_path, None, rpc=Dead())
    out = []
    for _ in range(3):
        out.append(p.tick())
        ck.t += 10
    assert out == ["RUN", "RUN", "PAUSED_LAG"]


def test_quiet_file_changes_rate_and_back(tmp_path):
    p, rpc, ck, bucket = mk_pacer(tmp_path, None)
    p.tick()
    assert bucket.rate == 150.0
    (tmp_path / "QUIET").write_text("")
    p.tick()
    assert bucket.rate == 150.0                                   # file check throttled to once per second
    ck.t += 1.0
    assert p.tick() == "RUN" and bucket.rate == 20.0
    (tmp_path / "QUIET").unlink()
    ck.t += 1.0
    p.tick()
    assert bucket.rate == 150.0
    assert [e["kind"] for e in p.events] == ["QUIET_ON", "QUIET_OFF"]


def test_pause_file_full_pause_and_resume(tmp_path):
    p, rpc, ck, _ = mk_pacer(tmp_path, None)
    assert p.tick() == "RUN"
    (tmp_path / "PAUSE").write_text("")
    ck.t += 1.0
    assert p.tick() == "PAUSED_FILE"
    n = len(rpc.log)
    ck.t += 20.0
    assert p.tick() == "PAUSED_FILE" and len(rpc.log) == n        # no health polling while file-paused
    (tmp_path / "PAUSE").unlink()
    ck.t += 1.0
    assert p.tick() == "RUN"
    assert [e["kind"] for e in p.events] == ["PAUSE_FILE_ON", "PAUSE_FILE_OFF"]


def test_paused_counters_and_no_quoting(tmp_path):
    rpc = FakeRpc(head=1000)
    sch, st, _ = mk_sched(rpc)
    sch.enqueue_record(hooked_rec(1000), "PAUSED_LAG")
    sch.enqueue_record(hooked_rec(1001), "PAUSED_FILE")
    sch.enqueue_record(hooked_rec(1001), "PAUSED_FILE")                     # dup, not paused-count
    h = st.status["HOOKED"]
    assert (h["PAUSED_LAG"], h["PAUSED_FILE"], h["DUP"]) == (1, 1, 1) and rpc.log == [] and sch.pending_count() == 0
    sch.enqueue_record(hooked_rec(1002), "RUN")
    sch.state = "PAUSED_LAG"
    assert sch.work_one() is False and sch.pending_count() == 1 and rpc.quoter_calls() == []   # queued work waits


def test_run_pause_file_skips_everything(tmp_path):
    (tmp_path / "PAUSE").write_text("")
    ck = FakeClock()
    rpc = FakeRpc(head=1000, wall=ck)
    d = O.run(run_cfg(pause_file=tmp_path / "PAUSE"), rpc, ListFollower([[hooked_rec(1000)], []]), BYTECODE, META,
              tmp_path / "q.gz", tmp_path / "s.json", sleep=ck.sleep, clock=ck, wall=ck, max_loops=2)
    assert d["by_category"]["HOOKED"]["by_status"]["PAUSED_FILE"] == 1 and rpc.log == []
    assert [e["kind"] for e in d["pause_resume_events"]] == ["PAUSE_FILE_ON"]


# ---------------------------------------------------------------- following decisions
def append(p, text, mode="a"):
    with open(p, mode) as f:
        f.write(text)


def test_follower_tails_partial_lines_and_bad_json(tmp_path):
    p = tmp_path / "decisions.jsonl"
    append(p, json.dumps({"block": 1}) + "\n", "w")
    f = O.DecisionFollower(str(p))
    assert f.poll() == []                                         # tail: existing content skipped
    append(p, json.dumps({"block": 2}) + "\n" + '{"block": 3')
    assert f.poll() == [{"block": 2}]                             # partial line held back
    append(p, '}\nnot json\n' + json.dumps({"block": 4}) + "\n")
    assert f.poll() == [{"block": 3}, {"block": 4}] and f.bad_lines == 1


def test_follower_from_start_and_missing_file(tmp_path):
    p = tmp_path / "d.jsonl"
    f = O.DecisionFollower(str(p), from_start=True)
    assert f.poll() == []                                         # file not there yet
    append(p, json.dumps({"block": 1}) + "\n", "w")
    assert f.poll() == [{"block": 1}]


def test_follower_glob_switches_to_newest_segment_after_draining(tmp_path):
    a, b = tmp_path / "census_p3as1" / "eng", tmp_path / "census_p3as2" / "eng"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    fa, fb = a / "decisions.jsonl", b / "decisions.jsonl"
    append(fa, json.dumps({"block": 1}) + "\n", "w")
    os.utime(fa, ns=(10 ** 18, 10 ** 18))
    f = O.DecisionFollower(str(tmp_path / "census_p3as*" / "eng" / "decisions.jsonl"))
    assert f.poll() == []
    append(fa, json.dumps({"block": 2}) + "\n")
    os.utime(fa, ns=(10 ** 18, 10 ** 18))
    assert f.poll() == [{"block": 2}]
    append(fa, json.dumps({"block": 3}) + "\n")                   # written just before the switch: must not be lost
    os.utime(fa, ns=(10 ** 18, 10 ** 18))
    append(fb, json.dumps({"block": 10}) + "\n" + json.dumps({"block": 11}) + "\n", "w")
    os.utime(fb, ns=(2 * 10 ** 18, 2 * 10 ** 18))
    assert f.poll() == [{"block": 3}, {"block": 10}, {"block": 11}]   # new segment read from its start
    assert f.switches == 1 and f.path == str(fb)
    append(fa, json.dumps({"block": 4}) + "\n")                   # old segment no longer followed
    assert f.poll() == []
    append(fb, json.dumps({"block": 12}) + "\n")
    assert f.poll() == [{"block": 12}]


# ---------------------------------------------------------------- report section
def qrow(cat, block, c, e, gross, net, nxt=None, status="QUOTED", cmp=None):
    return {"status": status, "category": cat, "block": block, "head": block, "pool_cheap": c, "pool_expensive": e,
            "v2_fee_assumed": False, "gross_usd": gross, "net_usd": net, "still_positive_next_block": nxt, "engine_compare": cmp}


def test_onchain_assumed_fee_is_isolated_and_old_missing_rows_are_explicit():
    p = lambda i: "0x" + format(i, "040x")
    verified = qrow("HOOKED", 100, p(1), p(2), 4.0, 3.0)
    assumed = dict(qrow("HOOKED", 100, p(3), p(4), 20.0, 18.0), venue_cheap={"venue": "v2", "v2_fee_assumed": True})
    legacy_v34 = qrow("HOOKED", 100, p(5), p(6), 40.0, 38.0)
    legacy_v34.pop("v2_fee_assumed")
    legacy_v34.update(venue_cheap={"venue": "v4"}, venue_expensive={"venue": "v3"})
    legacy_v2 = qrow("HOOKED", 100, p(7), p(8), 30.0, 28.0)
    legacy_v2.pop("v2_fee_assumed")
    legacy_v2.update(venue_cheap={"venue": "v2"}, venue_expensive={"venue": "v4"})
    sec = R.onchain_quotes_section([verified, assumed, legacy_v34, legacy_v2], None)
    assert sec["non_control_total"]["quoted"] == 2
    assert sec["non_control_total"]["positive_gross"] == 2
    assert sec["assumed_fee"]["rows"] == 2 and sec["assumed_fee"]["positive_net"] == 2
    assert sec["assumed_fee"]["flow_value_usd"] == 46.0
    assert sec["assumed_fee"]["assumed_field_missing_rows"] == 1
    from tools.chain_census.onchain_stock_flow import assumed_fee_field_missing
    assert not assumed_fee_field_missing(legacy_v34) and assumed_fee_field_missing(legacy_v2)
    sf = SF.stock_flow([legacy_v34], SF.PoolVersions({}, (0, 200)))
    assert sf["positive_quote_rows"] == 1 and sf["stock"]["value_sum_usd"] == 38.0
    assert "ASSUMED_FIELD_MISSING" in sec["conclusion"]
    assert sec["by_category"]["HOOKED"]["assumed_fee"]["rows"] == 2


def test_onchain_assumed_breakdown_uses_oq_pool_and_venue_fields_and_counts_unknowns():
    p = lambda i: "0x" + format(i, "040x")
    assumed = dict(qrow("HOOKED", 100, p(3), p(4), 20.0, 18.0),
                   venue_cheap={"venue": "v2", "v2_fee_assumed": True}, venue_expensive={"venue": "v4"})
    unknown = dict(qrow("HOOKED", 101, None, None, 8.0, 6.0), v2_fee_assumed=True,
                   venue_cheap={"venue": "v2", "v2_fee_assumed": True})
    sec = R.onchain_quotes_section([assumed, unknown], None)
    af = sec["assumed_fee"]
    assert af["breakdown"]["by_pool"] == {p(3): 18.0, p(4): 18.0, "UNKNOWN": 6.0}
    assert af["breakdown"]["by_venue_combo"] == {"UNKNOWN": 6.0, "v2+v4": 18.0}
    assert af["breakdown_unknown_rows"] == {"by_pool": 1, "by_venue_combo": 1}


def test_onchain_coverage_excludes_pre_signal_and_counts_it_separately():
    p = lambda i: "0x" + format(i, "040x")
    valid = qrow("HOOKED", 10, p(1), p(2), 2.0, 1.0)
    pre = dict(qrow("HOOKED", 11, p(3), p(4), 90.0, 80.0), head=10)
    sec = R.onchain_quotes_section([valid, pre], {"by_category": {"HOOKED": {"unique_eligible": 4, "coverage": 0.5}}})
    assert sec["by_category"]["HOOKED"]["quoted"] == 1
    assert sec["by_category"]["HOOKED"]["coverage"] == 0.25
    assert sec["by_category"]["HOOKED"]["pre_signal_rows"] == 1
    assert sec["pre_signal_state"] == {"rows": 1, "reference_net_usd": 80.0}
    assert sec["stats"]["by_category"]["HOOKED"]["quoted"] == 1
    assert sec["stats"]["by_category"]["HOOKED"]["coverage"] == 0.25
    assert sec["stats"]["by_category"]["HOOKED"]["pre_signal_rows"] == 1


def test_onchain_coverage_numerator_includes_assumed_quotes():
    p = lambda i: "0x" + format(i, "040x")
    valid = qrow("HOOKED", 10, p(1), p(2), 2.0, 1.0)
    assumed = dict(qrow("HOOKED", 11, p(3), p(4), 3.0, 2.0), v2_fee_assumed=True)
    sec = R.onchain_quotes_section([valid, assumed], {"by_category": {"HOOKED": {"unique_eligible": 4}}})
    assert sec["by_category"]["HOOKED"]["quoted"] == 2
    assert sec["by_category"]["HOOKED"]["coverage"] == 0.5
    assert sec["by_category"]["HOOKED"]["assumed_fee"]["rows"] == 1


def test_build_report_wires_oq_pre_signal_flag(tmp_path):
    q = tmp_path / "oq.jsonl.gz"
    pre = dict(qrow("HOOKED", 101, "0x1", "0x2", 2.0, 1.0), head=100)
    with gzip.open(q, "wt") as f:
        f.write(json.dumps(pre) + "\n")
    dec = tmp_path / "decisions.jsonl"
    dec.write_text(json.dumps({"block": 1, "logIndex": 0, "applied": True, "pool": "0xa", "signals": []}) + "\n")
    rep = R.build_report(dec, None, None, {}, onchain_quotes=q)
    assert rep["onchain_quotes"]["pre_signal_state"]["rows"] == 1
    assert "ONCHAIN_PRE_SIGNAL_ROWS" in rep["report_flags"]


def test_onchain_report_section_counts_clusters_and_next_block():
    P = lambda i: "0x" + format(i, "040x")
    rows = [
        qrow("HOOKED", 10, P(1), P(2), 5.0, 3.0, True),
        qrow("HOOKED", 10, P(1), P(3), 8.0, 6.0, False),     # shares pool 1 with the row above, same block: ONE cluster, max 6
        qrow("HOOKED", 10, P(7), P(8), 1.0, -1.0, None),      # positive gross, negative net
        qrow("HOOKED", 11, P(1), P(2), 2.0, 1.5, True),       # other block: own cluster
        qrow("HOOKED", 11, P(5), P(6), -1.0, -2.0),
        qrow("NOT_INIT", 10, P(1), P(2), 4.0, 4.0, True),
        qrow("HOOKED", 12, P(9), P(9), None, None, None, status="ERROR"),
    ]
    stats = {"by_category": {"HOOKED": {"unique_eligible": 10, "coverage": 0.5}, "NOT_INIT": {"unique_eligible": 2, "coverage": 0.5}}}
    sec = R.onchain_quotes_section(rows, stats)
    h = sec["by_category"]["HOOKED"]
    assert h["quoted"] == 5 and h["positive_gross"] == 4 and h["positive_net"] == 3
    assert h["clusters"]["clusters"] == 2 and h["clusters"]["value_sum_usd"] == pytest.approx(7.5)      # 6 + 1.5
    assert h["clusters"]["p50_usd"] == pytest.approx(3.75)
    assert h["next_block_known"] == 3 and h["next_block_still_positive_share"] == pytest.approx(2 / 3)
    assert h["eligible_unique"] == 10 and h["coverage"] == 0.5
    t = sec["non_control_total"]
    assert t["quoted"] == 6 and t["clusters"]["clusters"] == 2 and t["clusters"]["value_sum_usd"] == pytest.approx(7.5 + 0.0)
    # cross-category: block 10 rows all share pool 1 -> one cluster max(3,6,4)=6 ; block 11 -> 1.5
    assert "理论值" in sec["conclusion"]


def cmp_row(e, q):
    return qrow("CONTROL", 1, "0xa", "0xb", 1.0, 1.0, cmp={"engine_gross_raw": e, "quoter_gross_raw": q})


def test_onchain_consistency_ok_and_degraded():
    rows = [cmp_row(100, 110), cmp_row(-50, -40), cmp_row(200, 200), cmp_row(10, 10)]
    sec = R.onchain_quotes_section(rows, None)
    c = sec["control_consistency"]
    assert c["n_compared"] == 4 and c["sign_agreement"] == 1.0 and "SHARDS_MISSING" in sec["flags"]
    # rel diffs: 10/100=.1, 10/50=.2, 0, 0 -> sorted [0,0,.1,.2]; p50 = .05, p90 = .1 + .7*.1 = .17
    assert c["rel_diff_p50"] == pytest.approx(0.05) and c["rel_diff_p90"] == pytest.approx(0.17)
    bad = rows + [cmp_row(100, -5)]                               # 4/5 = 80% < 95%
    sec2 = R.onchain_quotes_section(bad, None)
    assert sec2["control_consistency"]["sign_agreement"] == pytest.approx(0.8)
    assert sec2["flags"] == ["ONCHAIN_QUOTER_DISAGREES", "SHARDS_MISSING"] and sec2["degraded"]
    assert sec2["conclusion"].startswith("[降级: ONCHAIN_QUOTER_DISAGREES, SHARDS_MISSING]")
    # exactly 95% passes: 19 agree + 1 disagree
    ok95 = [cmp_row(100, 100)] * 19 + [cmp_row(100, -1)]
    assert R.onchain_quotes_section(ok95, None)["flags"] == ["SHARDS_MISSING"]
    # zero engine value is "not positive" on both sides
    assert R.onchain_quotes_section([cmp_row(0, -3)], None)["control_consistency"]["sign_agreement"] == 1.0
    # no control data -> no verdict, not degraded
    none = R.onchain_quotes_section([qrow("HOOKED", 1, "0xa", "0xb", 1, 1)], None)
    assert none["control_consistency"]["sign_agreement"] is None and none["flags"] == ["SHARDS_MISSING"]


def test_report_build_with_onchain_file_and_md(tmp_path):
    dec = tmp_path / "decisions.jsonl"
    dec.write_text(json.dumps({"block": 1, "logIndex": 0, "applied": True, "pool": "0xa", "signals": []}) + "\n")
    q = tmp_path / "onchain_quotes.jsonl.gz"
    with gzip.open(q, "wt") as f:
        f.write(json.dumps(qrow("HOOKED", 5, "0xa", "0xb", 3.0, 2.0, True)) + "\n")
    (tmp_path / "onchain_quoter_stats.json").write_text(json.dumps({"by_category": {"HOOKED": {"unique_eligible": 4, "coverage": 0.25}}}))
    rep = R.build_report(dec, None, None, {}, onchain_quotes=q)
    assert rep["onchain_quotes"]["by_category"]["HOOKED"]["coverage"] == 0.25
    assert "## 链上精确报价（旁路）" in R.render_md(rep)
    assert "onchain_quotes" not in R.build_report(dec, None, None, {})
    assert R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m", "--onchain-quotes", "q"]).onchain_quotes == Path("q")


# ---------------------------------------------------------------- fix1: V4 pool key (real watchlist entry)
REAL_ID = "0x4e2d19ece3b24abc30ec935a3a5fadd69cc6b976983548a5e53d514b475850a4"
REAL_V4 = {"pool": REAL_ID, "token0": "0x0000000000000000000000000000000000000000",
           "token1": "0xf0568863195770965a6d8abb0aa87f4314b80320", "fee": 8388608, "tick_spacing": 200,
           "hooks": "0xa8a5c4932ba4cc71347dcab30329c2816ba028cc", "is_v4": True}


def test_real_watchlist_entry_poolkey_hashes_to_pool_id():
    key, info = O.encode_pool_key(REAL_V4, 30)
    # independent hand-built abi.encode(PoolKey): native ETH(0), token1, fee 0x800000, tickSpacing 200, hooks
    hand = ("00" * 32 + "000000000000000000000000f0568863195770965a6d8abb0aa87f4314b80320"
            + "0000000000000000000000000000000000000000000000000000000000800000"
            + "00000000000000000000000000000000000000000000000000000000000000c8"
            + "000000000000000000000000a8a5c4932ba4cc71347dcab30329c2816ba028cc")
    assert key.hex() == hand and info == {"venue": "v4", "hooked": True}
    k = keccak.new(digest_bits=256)
    k.update(bytes.fromhex(hand))
    assert "0x" + k.hexdigest() == REAL_ID                     # computed offline: equals the real pool id
    reg = dict(REAL_V4)
    reg["tickSpacing"] = reg.pop("tick_spacing")                # registry spelling gives the same key
    assert O.encode_pool_key(reg, 30)[0] == key


def test_v4_missing_tick_spacing_or_fee_fails_loudly():
    for drop in ("tick_spacing", "fee"):
        m = {k: v for k, v in REAL_V4.items() if k != drop}
        with pytest.raises(ValueError, match="V4_META_INCOMPLETE"):
            O.encode_pool_key(m, 30)


def test_prepare_native_eth_v4_and_mismatch_spends_no_rpc():
    rpc = FakeRpc()
    other = dict(REAL_V4, pool="0x" + "12" * 32)                # same key fields, wrong id
    meta = {REAL_ID: REAL_V4, other["pool"]: other, EXP: dict(META[EXP], token0=WETH)}
    q, *_ = mk_quoter(rpc, meta=meta)
    ctx, why = q.prepare("HOOKED", 1, {"pool_cheap": REAL_ID, "pool_expensive": EXP})
    assert why is None and ctx["quote"] == WETH and ctx["hooked"] is True       # native ETH side is priced as WETH
    assert ctx["key_cheap"].hex().startswith("00" * 32)                        # but the key keeps the zero address
    ctx, why = q.prepare("HOOKED", 1, {"pool_cheap": other["pool"], "pool_expensive": EXP})
    assert ctx is None and why == "POOLKEY_MISMATCH" and rpc.log == []


def test_mismatch_counted_with_own_status():
    ck = FakeClock()
    other = dict(REAL_V4, pool="0x" + "12" * 32)
    meta = {other["pool"]: other, EXP: dict(META[EXP], token0=WETH)}
    rpc = FakeRpc()
    sched, st, _w = mk_sched(rpc, ck, meta=meta)
    sched.enqueue_record({"block": 1000, "signals": [sig(c=other["pool"])]}, "RUN")
    assert st.status["HOOKED"]["POOLKEY_MISMATCH"] == 1 and rpc.quoter_calls() == []


# ---------------------------------------------------------------- fix2: scheduler redesign
class ListWriter:
    def __init__(self):
        self.rows = []

    def write(self, row):
        self.rows.append(row)


def flush(sch, w):
    """Positive rows wait for the next-block re-quote; at 'shutdown' they are emitted (in quoting order)."""
    w.rows.extend(sch.q.service_pending(final=True))


def P(i):
    return "0x" + format(0xb000 + i, "040x")


def meta_n(n):
    m = {EXP: META[EXP]}
    for i in range(1, n + 1):
        m[P(i)] = META[CHEAP]
    return m


def rec_for(block, *pools):
    return {"block": block, "signals": [sig(c=p) for p in pools]}


def test_a_newest_first_supersede_and_order():
    rpc = FakeRpc(head=1003)
    w = ListWriter()
    sch, st, _ = mk_sched(rpc, meta=meta_n(3), writer=w)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    sch.enqueue_record(rec_for(1002, P(2)), "RUN")
    sch.enqueue_record(rec_for(1001, P(3)), "RUN")
    sch.enqueue_record(rec_for(1003, P(1)), "RUN")          # same pair again: the block-1000 signal is superseded
    assert st.status["HOOKED"]["SUPERSEDED"] == 1 and sch.pending_count() == 3 and rpc.quoter_calls() == []
    while sch.work_one():
        pass
    flush(sch, w)
    # newest first: P1@1003, P2@1002, P3@1001 ; the superseded P1@1000 was never quoted
    assert [(r["pool_cheap"], r["block"]) for r in w.rows] == [(P(1), 1003), (P(2), 1002), (P(3), 1001)]
    assert len(rpc.quoter_calls()) == 6                      # 3 pairs x 2 legs (one size)
    assert st.status["HOOKED"]["QUOTED"] == 3


def test_b_pair_cadence_boundary():
    rpc = FakeRpc(head=1010)
    sch, st, _ = mk_sched(rpc, meta=meta_n(2), pair_min=10)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    assert sch.work_one() is True
    for b in (1001, 1005, 1009):
        sch.enqueue_record(rec_for(b, P(1)), "RUN")
    assert st.status["HOOKED"]["THROTTLED_PAIR"] == 3 and sch.pending_count() == 0
    sch.enqueue_record(rec_for(1005, P(2)), "RUN")           # another pair is not affected
    assert sch.pending_count() == 1
    sch.enqueue_record(rec_for(1010, P(1)), "RUN")           # exactly N blocks later: allowed
    assert st.status["HOOKED"]["THROTTLED_PAIR"] == 3 and sch.pending_count() == 2


def test_b_pair_quoted_once_per_interval_calls():
    rpc = FakeRpc(head=1020)
    sch, st, _ = mk_sched(rpc, meta=meta_n(1), pair_min=10)
    for b in range(1000, 1020):                              # 20 consecutive blocks, same pair
        sch.enqueue_record(rec_for(b, P(1)), "RUN")
        while sch.work_one():
            pass
    assert st.status["HOOKED"]["QUOTED"] == 2                # blocks 1000 and 1010 only
    assert st.status["HOOKED"]["THROTTLED_PAIR"] == 18


def test_c_coarse_to_fine_refines_around_best():
    rpc = FakeRpc(head=1000)
    w = ListWriter()
    sch, st, _ = mk_sched(rpc, meta=meta_n(1), sizes=(10, 30, 100, 300, 1000, 3000), coarse=[30, 300, 3000], writer=w)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    sch.work_one()
    flush(sch, w)
    row = w.rows[0]
    # coarse: 30 -> +4.2M, 300 -> -120M, 3000 -> leg 2 reverts. best coarse = 30, neighbours (-inf, 300): refine 10, 100
    assert [s["size_usd"] for s in row["sizes"]] == [10, 30, 100, 300, 3000]
    assert row["best"]["size_usd"] == 30 and row["rpc_calls_quoter"] == 3 * 2 + 2 * 2


def test_c_coarse_best_in_the_middle_refines_both_sides():
    rpc = FakeRpc(head=1000, c=5_000_000_000)                # profit(30)=5.82M, profit(300)=42M, 3000 negative
    w = ListWriter()
    sch, st, _ = mk_sched(rpc, meta=meta_n(1), sizes=(10, 30, 100, 300, 1000, 3000), coarse=[30, 300, 3000], writer=w)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    sch.work_one()
    flush(sch, w)
    row = w.rows[0]
    assert row["best"]["size_usd"] == 300 and row["best"]["profit_raw"] == 42_000_000
    assert [s["size_usd"] for s in row["sizes"]] == [30, 100, 300, 1000, 3000]    # 10 is outside (30, 3000)


def test_c_no_positive_coarse_means_no_refinement():
    rpc = FakeRpc(head=1000, c=100_000_000)                  # profit(30)=6M-9M<0 ; 300 and 3000 negative
    w = ListWriter()
    sch, st, _ = mk_sched(rpc, meta=meta_n(1), sizes=(10, 30, 100, 300, 1000, 3000), coarse=[30, 300, 3000], writer=w)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    sch.work_one()
    row = w.rows[0]
    assert [s["size_usd"] for s in row["sizes"]] == [30, 300, 3000] and row["rpc_calls_quoter"] == 6
    assert row["gross_usd"] < 0 and row["status"] == "QUOTED" and sch.q.pending == []


def test_e_stale_dropped_before_quoting_no_rpc():
    rpc = FakeRpc(head=1100)
    sch, st, _ = mk_sched(rpc, meta=meta_n(1), max_lag=20)
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    assert st.status["HOOKED"]["STALE"] == 1 and sch.pending_count() == 0 and rpc.quoter_calls() == []
    assert {m for m, _ in rpc.log} <= {"eth_blockNumber", "eth_getBlockByNumber"}
    # becomes stale while queued: dropped at dequeue, still no quoter call
    rpc2 = FakeRpc(head=1000)
    sch2, st2, _ = mk_sched(rpc2, meta=meta_n(1), max_lag=20)
    sch2.enqueue_record(rec_for(990, P(1)), "RUN")
    assert sch2.pending_count() == 1
    rpc2.head = 1100
    sch2.q._head_t = -1e18
    assert sch2.work_one() is True and st2.status["HOOKED"]["STALE"] == 1 and rpc2.quoter_calls() == []


def test_stats_pairs_coverage_and_calls_per_pair(tmp_path):
    rpc = FakeRpc(head=1001)
    sch, st, _ = mk_sched(rpc, meta=meta_n(4), writer=ListWriter())
    sch.enqueue_record(rec_for(1000, P(1)), "RUN")
    sch.enqueue_record(rec_for(1001, P(1), P(2), P(3)), "RUN")      # P1@1000 superseded
    sch.enqueue_record({"block": 1001, "signals": [sig(c=P(4), e=EXP, gate_outcome="x")]}, "RUN")   # not eligible
    while sch.work_one():
        pass
    p, *_ = mk_pacer(tmp_path, None)
    d = st.to_dict(sch.q.client, p, None, 1.0)["by_category"]["HOOKED"]
    assert d["eligible"] == 4 and d["eligible_unique_pairs"] == 3 and d["quoted_pairs"] == 3
    assert d["quoted"] == 3 and d["by_status"]["SUPERSEDED"] == 1
    assert d["coverage_pairs"] == 1.0 and d["coverage_signals"] == pytest.approx(3 / 4)
    assert d["calls_per_quoted_pair"] == 2.0                        # one size -> 2 eth_call legs per quoted pair
    # a pair that was only throttled/stale is eligible but not quoted -> pair coverage < 1
    sch.enqueue_record(rec_for(1002, P(1)), "RUN")
    d = st.to_dict(sch.q.client, p, None, 1.0)["by_category"]["HOOKED"]
    assert d["eligible_unique_pairs"] == 3 and d["by_status"]["THROTTLED_PAIR"] == 1
    sch.enqueue_record(rec_for(1002, P(2), P(3)), "RUN")
    # now a brand-new pair that never gets worked
    m = meta_n(5)
    sch2, st2, _ = mk_sched(FakeRpc(head=1000), meta=m)
    sch2.enqueue_record(rec_for(1000, P(1), P(5)), "RUN")
    sch2.work_one()
    d2 = st2.to_dict(sch2.q.client, p, None, 1.0)["by_category"]["HOOKED"]
    assert d2["eligible_unique_pairs"] == 2 and d2["quoted_pairs"] == 1 and d2["coverage_pairs"] == 0.5
    sch2.drain_leftovers()
    assert st2.status["HOOKED"]["PENDING_AT_SHUTDOWN"] == 1


def test_d_workers_share_one_bucket_and_quote_each_pair_once():
    import threading as th
    import time as tm

    class Slow(FakeRpc):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.threads = set()
            self.lk = th.Lock()

        def call(self, method, params):
            if method == "eth_call" and params[0]["to"] == O.STATE_OVERRIDE_ADDR:
                with self.lk:
                    self.threads.add(th.get_ident())
                tm.sleep(0.01)
            with self.lk:
                return super().call(method, params)
    rpc = Slow(head=1000)
    w = ListWriter()
    n = 24
    bucket = O.TokenBucket(1e6)
    q = O.Quoter(O.MeteredClient(rpc, bucket), meta_n(n), BYTECODE, [30.0], 100_000, 0, 20)
    st = O.Stats()
    sch = O.Scheduler(q, bucket, st, w, 0.0, 10, 2.0)
    sch.enqueue_record(rec_for(1000, *[P(i) for i in range(1, n + 1)]), "RUN")
    assert sch.pending_count() == n

    def work():
        while sch.work_one():
            pass
    ts = [th.Thread(target=work) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    flush(sch, w)
    assert sorted(r["pool_cheap"] for r in w.rows) == sorted(P(i) for i in range(1, n + 1))   # each pair exactly once
    assert len(rpc.threads) > 1 and st.status["HOOKED"]["QUOTED"] == n
    assert q.client.total() == len([1 for m, _ in rpc.log]) - 0 and q.client.bucket is bucket


def test_d_run_starts_workers_and_quotes(tmp_path):
    import time as tm
    rpc = FakeRpc(head=1000)
    fol = ListFollower([[hooked_rec(1000)], [hooked_rec(1000, c=P(1))]] + [[]] * 400)
    cfg = run_cfg(workers=3, idle_sleep_s=0.002, pair_min_interval_blocks=10)
    d = O.run(cfg, rpc, fol, BYTECODE, {**META, P(1): META[CHEAP]}, tmp_path / "q.gz", tmp_path / "s.json",
              max_loops=300)
    assert d["by_category"]["HOOKED"]["quoted_pairs"] == 2 and d["by_category"]["HOOKED"]["quoted"] == 2
    assert d["by_category"]["HOOKED"]["by_status"]["PENDING_AT_SHUTDOWN"] == 0


# ---------------------------------------------------------------- fix2: strict ABI, V4 pool word, hook reverts
HOOK = "0x4445520306c9c70952bdfec28f3989f53d9f80c4"
# hand-built PoolManager WrappedError(target=HOOK, selector=0x575e24b4 (beforeSwap), reason=0x3b99b53d, details=0x)
WRAPPED = ("0x90bfb865" + aw(HOOK) + "575e24b4" + "00" * 28 + w(0x80) + w(0xc0)
           + w(4) + "3b99b53d" + "00" * 28 + w(0))


def json_err(data):
    return "RPC error response: " + json.dumps({"code": 3, "message": "execution reverted", "data": data})


def strict_decode(data_hex):
    """Strict ABI check of quoteLeg(address,bytes,address,uint256) calldata (what Solidity's decoder enforces)."""
    assert data_hex.startswith("0x" + kecc("quoteLeg(address,bytes,address,uint256)"))
    body = bytes.fromhex(data_hex[10:])
    assert len(body) % 32 == 0
    words = [body[i:i + 32] for i in range(0, len(body), 32)]
    for i in (0, 2):                                           # the two address words
        if any(words[i][:12]):
            raise RuntimeError("execution reverted")           # ABI decoder revert: empty data, no inner call
    off = int.from_bytes(words[1], "big")
    ln = int.from_bytes(body[off:off + 32], "big")
    assert off == 0x80 and ln % 32 == 0 or ln in (0, 32, 160)
    return "0x" + body[0:32][12:].hex(), "0x" + words[2][12:].hex(), int.from_bytes(words[3], "big"), ln


def test_encode_quote_leg_rejects_non_address_words():
    with pytest.raises(ValueError, match="NOT_AN_ADDRESS"):
        O.encode_quote_leg(REAL_ID, b"", USDG, 1)               # 32-byte V4 pool id in an address word
    with pytest.raises(ValueError, match="NOT_AN_ADDRESS"):
        O.encode_quote_leg(USDG, b"", REAL_ID, 1)
    ok = O.encode_quote_leg(USDG, b"", USDG, 1)
    assert strict_decode(ok)[0] == USDG


class V4Rpc(FakeRpc):
    """Strict ABI decoding like the EVM; V4 legs (poolKey length 160) behave per `v4_mode`."""

    def __init__(self, v4_mode="hook_revert", **kw):
        super().__init__(**kw)
        self.v4_mode = v4_mode

    def call(self, method, params):
        if method == "eth_call" and params[0]["to"] == O.STATE_OVERRIDE_ADDR:
            self.log.append((method, params))
            pool, tin, amt, ln = strict_decode(params[0]["data"])     # raises like the decoder on a bad word
            if ln == 160:                                             # V4 branch ignores `pool`
                assert pool == O.ZERO_ADDR
                if self.v4_mode == "hook_revert":
                    raise RuntimeError(json_err(WRAPPED))
                if self.v4_mode == "empty":
                    raise RuntimeError(json_err("0x"))
                if self.v4_mode == "other":
                    raise RuntimeError(json_err("0x08c379a0" + w(32) + w(3) + "6e6f".ljust(64, "0")))
                return {"result": "0x" + w(amt * 2) + w(3)}
            if self.v4_mode != "ok":                                  # plain pools: simple fixed multipliers
                return {"result": "0x" + w(amt * (3 if pool == EXP else 2)) + w(1)}
            return super().call(method, params)
        return super().call(method, params)


def v4_meta():
    return {REAL_ID: REAL_V4, EXP: dict(META[EXP], token0=WETH, token1=REAL_V4["token1"])}


def test_v4_leg_passes_zero_address_pool_word_and_bubbles_hook_revert():
    rpc = V4Rpc("hook_revert", head=1000)
    q, *_ = mk_quoter(rpc, sizes=(30,), meta=v4_meta())
    status, row = run_quote(q, s={"pool_cheap": REAL_ID, "pool_expensive": EXP, "gate_outcome": "signals_skipped_hooked"})
    assert status == "HOOK_REVERT" and row["error"] == "ALL_SIZES_FAILED"
    assert row["revert"] == {"status": "HOOK_REVERT", "hook_address": HOOK, "hook_selector": "0x575e24b4",
                             "hook_function": "beforeSwap", "inner_reason_selector": "0x3b99b53d", "inner_reason_len": 4}
    assert len(rpc.quoter_calls()) == 1                          # leg 1 reverted -> no leg 2


def test_v4_leg_success_with_strict_decoder():
    rpc = V4Rpc("ok", head=1000)
    q, *_ = mk_quoter(rpc, sizes=(30,), meta=v4_meta())
    ctx, why = q.prepare("HOOKED", 1000, {"pool_cheap": REAL_ID, "pool_expensive": EXP})
    r = q._roundtrip(ctx, 15_000_000_000_000_000, hex(1000))
    assert r["leg1_out"] == 30_000_000_000_000_000           # V4 leg decoded and returned by the strict mock
    first = rpc.quoter_calls()[0][0]["data"]
    assert strict_decode(first)[0] == O.ZERO_ADDR               # V4 leg: pool word is the zero address


def test_revert_classification_exact_bytes():
    c = O.classify_revert(bytes.fromhex(WRAPPED[2:]))
    assert (c["status"], c["hook_address"], c["hook_selector"], c["inner_reason_selector"]) == \
        ("HOOK_REVERT", HOOK, "0x575e24b4", "0x3b99b53d")
    assert O.classify_revert(b"") == {"status": "REVERT_EMPTY"}
    assert O.classify_revert(bytes.fromhex("08c379a0" + "00" * 32)) == {"status": "REVERT_08c379a0"}
    assert O.classify_revert(b"\x01\x02") == {"status": "REVERT_SHORT"}
    assert O.classify_revert(bytes.fromhex("90bfb865" + "00" * 10))["status"] == "REVERT_90bfb865"     # truncated wrapper
    assert O.revert_data_from_error(json_err(WRAPPED)) == bytes.fromhex(WRAPPED[2:])
    assert O.revert_data_from_error(json_err("0x")) == b""
    assert O.revert_data_from_error("RuntimeError: execution reverted") == b""
    assert O.revert_data_from_error("Failed RPC eth_call after 5 attempts: timed out") is None


@pytest.mark.parametrize("mode,status", [("empty", "REVERT_EMPTY"), ("other", "REVERT_08c379a0")])
def test_other_reverts_get_their_own_status(mode, status):
    q, *_ = mk_quoter(V4Rpc(mode, head=1000), sizes=(30,), meta=v4_meta())
    st, row = run_quote(q, s={"pool_cheap": REAL_ID, "pool_expensive": EXP})
    assert st == status


def test_transport_error_stays_plain_error():
    class Down(FakeRpc):
        def call(self, method, params):
            if method == "eth_call" and params[0]["to"] == O.STATE_OVERRIDE_ADDR:
                raise RuntimeError("Failed RPC eth_call after 5 attempts: timed out")
            return super().call(method, params)
    q, *_ = mk_quoter(Down(), sizes=(30,))
    assert run_quote(q)[0] == "ERROR"


def test_hook_revert_stats_top20_and_pairs(tmp_path):
    rpc = V4Rpc("hook_revert", head=1000)
    meta = {**v4_meta(), P(1): {"pool": P(1), "token0": WETH, "token1": REAL_V4["token1"], "is_v3": True}}
    sch, st, _ = mk_sched(rpc, meta=meta, writer=ListWriter())
    sch.enqueue_record({"block": 1000, "signals": [sig(c=REAL_ID), sig(c=P(1))]}, "RUN")
    while sch.work_one():
        pass
    pc, *_ = mk_pacer(tmp_path, None)
    d = st.to_dict(sch.q.client, pc, None, 1.0)
    h = d["by_category"]["HOOKED"]
    assert h["by_status"]["HOOK_REVERT"] == 1 and h["by_status"]["QUOTED"] == 1
    assert h["hook_revert_pairs"] == 1 and h["hooked_pairs_quoted_ok"] == 1
    assert d["hook_revert_top20"] == [{"hook_address": HOOK, "hook_selector": "0x575e24b4",
                                       "inner_reason_selector": "0x3b99b53d", "signals": 1}]
    assert d["totals_by_status"]["HOOK_REVERT"] == 1 and "不可达" in d["hook_revert_label"]


def test_report_hook_revert_breakdown_and_label():
    rv = {"status": "HOOK_REVERT", "hook_address": HOOK, "hook_selector": "0x575e24b4", "inner_reason_selector": "0x3b99b53d"}
    rows = [dict(qrow("HOOKED", 1, "0xa", "0xb", None, None, status="HOOK_REVERT"), revert=rv),
            dict(qrow("HOOKED", 2, "0xa", "0xb", None, None, status="HOOK_REVERT"), revert=rv),
            dict(qrow("HOOKED", 3, "0xc", "0xd", None, None, status="HOOK_REVERT"),
                 revert=dict(rv, inner_reason_selector="0xdeadbeef")),
            qrow("HOOKED", 3, "0xe", "0xf", 1.0, 1.0),
            qrow("HOOKED", 3, "0xe", "0xf", 2.0, 2.0)]
    sec = R.onchain_quotes_section(rows, None)
    hk = sec["hook_revert"]
    assert (hk["hook_revert_rows"], hk["hook_revert_pairs"], hk["hooked_pairs_quoted_ok"]) == (3, 2, 1)
    assert hk["top20"] == [{"hook_address": HOOK, "hook_selector": "0x575e24b4", "inner_reason_selector": "0x3b99b53d", "rows": 2},
                           {"hook_address": HOOK, "hook_selector": "0x575e24b4", "inner_reason_selector": "0xdeadbeef", "rows": 1}]
    assert sec["by_category"]["HOOKED"]["status_counts"] == {"HOOK_REVERT": 3, "QUOTED": 2}
    assert "对我方不可达" in hk["label"]


# ---------------------------------------------------------------- fix3: HTTP retries consume the global bucket
class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_retries_draw_from_global_bucket(monkeypatch):
    import urllib.error
    from tools.chain_census import collect as C
    ok = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x10"}).encode()
    seq = [urllib.error.URLError("x"), urllib.error.URLError("y"), _Resp(ok)]

    def fake_urlopen(req, timeout=None):
        x = seq.pop(0)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    ck = FakeClock()
    bucket = O.TokenBucket(10.0, clock=ck, sleep=ck.sleep)
    inner = C.HttpRpcClient("http://x", O.BucketLimiter(bucket))
    cl = O.MeteredClient(inner, bucket, take=False)
    assert cl.call("eth_blockNumber", [])["result"] == "0x10"
    assert bucket.tokens == pytest.approx(10.0 - 3.0)          # 1 call + 2 retries = 3 HTTP attempts, 3 tokens
    assert cl.calls == {"eth_blockNumber": 1}                  # logical calls
    rs = cl.retry_stats()
    assert (rs["attempts"], rs["retries"], rs["errors"]) == (3, 2, 2)


def test_retries_throttle_when_bucket_empty(monkeypatch):
    import urllib.error
    from tools.chain_census import collect as C
    ok = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x1"}).encode()
    n = {"i": 0}

    def fake_urlopen(req, timeout=None):
        n["i"] += 1
        if n["i"] <= 4:
            raise urllib.error.URLError("x")
        return _Resp(ok)
    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    ck = FakeClock()
    bucket = O.TokenBucket(2.0, clock=ck, sleep=ck.sleep)        # burst 2
    cl = O.MeteredClient(C.HttpRpcClient("http://x", O.BucketLimiter(bucket)), bucket, take=False)
    cl.call("eth_blockNumber", [])                                 # 5 attempts: 2 free, 3 more at 2/s
    assert ck.slept == pytest.approx(1.5)


def test_run_factory_builds_inner_with_bucket_and_reports_http_stats(tmp_path):
    seen = {}

    def factory(bucket):
        seen["b"] = bucket
        return FakeRpc(head=1000)
    d = O.run(run_cfg(), factory, ListFollower([[hooked_rec(1000)], []]), BYTECODE, META,
              tmp_path / "q.gz", tmp_path / "s.json", sleep=lambda s: None, max_loops=2)
    assert "b" in seen and d["rpc_http"]["retries"] == 0 and d["by_category"]["HOOKED"]["quoted"] == 1


# ---------------------------------------------------------------- fix3: stock vs flow (hand-built quotes + shards)
from tools.chain_census import onchain_stock_flow as SF
from tools.chain_census import collect as COL


def lg(addr, topic, block, li, pool_id=None):
    t = [topic] + ([pool_id] if pool_id else [])
    return {"address": addr, "topics": t, "blockNumber": hex(block), "logIndex": hex(li), "data": "0x"}


def sq(c, e, head, net, cat="HOOKED", direction="d", status="QUOTED"):
    return {"status": status, "category": cat, "pool_cheap": c, "pool_expensive": e, "head": head, "block": head - 1,
            "v2_fee_assumed": False, "net_usd": net, "gross_usd": net + 1, "direction": direction, "still_positive_next_block": True}


def A(i):
    return "0x" + format(0xa000 + i, "040x")


PARK, OTH, X_, Y_, Z_, ZW, Z2, ZW2, V4ID, PM = A(1), A(2), A(3), A(4), A(5), A(6), A(7), A(8), "0x" + "9a" * 32, A(99)
V4_PEER = A(10)


def write_shards(tmp_path):
    logs = [
        lg(PARK, COL.TOPIC_V3_INITIALIZE, 50, 0),                      # not a touching topic: PARK stays untouched
        lg(PARK, "0x" + "ee" * 32, 60, 0),                              # random topic: ignored
        lg(OTH, COL.TOPIC_V3_SWAP, 1000, 5), lg(OTH, COL.TOPIC_V2_SYNC, 5000, 2),
        lg(X_, COL.TOPIC_V3_SWAP, 2000, 1), lg(X_, COL.TOPIC_V3_MINT, 2300, 3),
        lg(Y_, COL.TOPIC_V2_SWAP, 1500, 0),
        lg(Z_, COL.TOPIC_V3_BURN, 100, 0), lg(ZW, COL.TOPIC_V3_SWAP, 2900, 1),
        lg(Z2, COL.TOPIC_V3_SWAP, 101, 0), lg(ZW2, COL.TOPIC_V3_SWAP, 2901, 1),   # unique (block, logIndex) per log
        lg(PM, COL.TOPIC_V4_SWAP, 4000, 7, pool_id=V4ID),               # V4: pool identity is topics[1]
        lg(V4_PEER, COL.TOPIC_V3_SWAP, 4050, 0),
    ]
    d = tmp_path / "shards"
    d.mkdir()
    with gzip.open(d / "logs_0_9999.jsonl.gz", "wt") as f:
        for x in logs:
            f.write(json.dumps(x) + "\n")
    return d


def stock_flow_rows():
    rows = [sq(PARK, OTH, 1100 + 10 * i, 100.0 + i) for i in range(50)]            # parked pool re-quoted 50 times
    rows += [sq(PARK, OTH, 1105, -5.0), sq(PARK, OTH, 1106, 1000.0, status="ERROR"),
             sq(PARK, OTH, 1107, 999.0, cat="CONTROL")]                              # never counted
    rows += [sq(X_, Y_, 2100, 5.0), sq(X_, Y_, 2105, 7.0), sq(X_, Y_, 2400, 9.0)]   # X moves between quotes
    rows += [sq(Z_, ZW, 3000, 2.0), sq(Z_, ZW, 3600, 6.0)]                           # span 600 -> stock
    rows += [sq(Z2, ZW2, 3000, 1.0), sq(Z2, ZW2, 3599, 2.5)]                         # span 599 -> flow
    rows += [sq(V4ID, V4_PEER, 4100, 3.0), sq(V4ID, V4_PEER, 4800, 4.5)]             # V4 id, same version 700 blocks
    rows += [sq(X_, Y_, 20000, 50.0)]                                               # beyond shard coverage
    return rows


def test_stock_flow_with_real_shards(tmp_path):
    d = write_shards(tmp_path)
    rows = stock_flow_rows()
    ver = SF.build_pool_versions(d, {p for r in rows for p in (r["pool_cheap"], r["pool_expensive"])})
    assert ver.version_at(PARK, 1100) == (-1, -1) and not ver.has_touch(PARK)       # Initialize / random topic ignored
    assert ver.version_at(V4ID, 4100) == (4000, 7)
    sf = SF.stock_flow(rows, ver, 600)
    st, fl = sf["stock"], sf["flow"]
    # stock: PARK (50 quotes -> ONE item, max 149), Z (span 600; max 6), V4 pool (span 700; max 4.5)
    assert st["items"] == 3 and st["value_sum_usd"] == pytest.approx(149.0 + 6.0 + 4.5)
    assert st["static_quote_rows"] == 50 + 2 + 2 and st["static_groups"] == 3
    assert st["top1_share"] == pytest.approx(149.0 / 159.5) and st["top3_share"] == pytest.approx(1.0)
    assert [p["pool"] for p in st["top10_pools"]] == [PARK, Z_, V4ID]
    # flow: X/Y has two versions of X -> 7 (max of 5 and 7) and 9 ; Z2 (span 599 < 600) -> 2.5
    assert fl["items"] == 3 and fl["value_sum_usd"] == pytest.approx(7.0 + 9.0 + 2.5)
    assert fl["top1_share"] == pytest.approx(16.0 / 18.5) and fl["top3_share"] == pytest.approx(1.0)
    assert [(p["pool"], p["value_usd"], p["items"]) for p in fl["top10_pools"]] == [(Y_, 16.0, 2), (Z2, 2.5, 1)]
    assert sf["uncovered_by_shards_rows"] == 1 and sf["positive_quote_rows"] == 50 + 3 + 2 + 2 + 2 + 1


def test_pre_signal_rows_excluded_and_flagged_with_reference_amount():
    v = SF.PoolVersions({PARK: [(10, 0)], OTH: [(11, 0)]}, (0, 100))
    good = sq(PARK, OTH, 20, 5.0)
    bad = dict(sq(PARK, OTH, 20, 99.0), block=21)
    sf = SF.stock_flow([good, bad], v, 600)
    assert sf["pre_signal_state"] == {"rows": 1, "reference_net_usd": 99.0}
    assert sf["flow"]["value_sum_usd"] == 5.0 and sf["stock"]["value_sum_usd"] == 0
    sec = R.onchain_quotes_section([good, bad], None, v)
    assert sec["pre_signal_state"] == {"rows": 1, "reference_net_usd": 99.0}
    assert "ONCHAIN_PRE_SIGNAL_ROWS" in sec["flags"] and sec["non_control_total"]["quoted"] == 1


def test_stock_flow_static_min_blocks_is_a_parameter(tmp_path):
    d = write_shards(tmp_path)
    rows = stock_flow_rows()
    ver = SF.build_pool_versions(d, {p for r in rows for p in (r["pool_cheap"], r["pool_expensive"])})
    sf = SF.stock_flow(rows, ver, 599)                              # Z2 (span 599) becomes stock too
    assert sf["stock"]["items"] == 4 and sf["flow"]["items"] == 2
    sf = SF.stock_flow(rows, ver, 100000)                           # only never-touched PARK stays stock
    assert sf["stock"]["items"] == 1 and sf["stock"]["value_sum_usd"] == pytest.approx(149.0)


def test_version_at_boundaries_and_direction_key():
    v = SF.PoolVersions({PARK: [(10, 1), (10, 5), (20, 0)], OTH: [(1, 0)]}, (0, 100))
    assert [v.version_at(PARK, h) for h in (9, 10, 19, 20, 99)] == [(-1, -1), (10, 5), (10, 5), (20, 0), (20, 0)]
    assert v.covers(0) and v.covers(100) and not v.covers(101)
    # same versions, opposite direction label -> two separate flow items
    rows = [sq(PARK, OTH, 50, 3.0, direction="d1"), sq(PARK, OTH, 60, 4.0, direction="d2"), sq(PARK, OTH, 70, 2.0, direction="d1")]
    sf = SF.stock_flow(rows, v, 600)
    assert sf["flow"]["items"] == 2 and sf["flow"]["value_sum_usd"] == pytest.approx(7.0) and sf["stock"]["items"] == 0


def test_report_integration_stock_flow_and_no_shards(tmp_path):
    d = write_shards(tmp_path)
    rows = stock_flow_rows()
    q = tmp_path / "onchain_quotes.jsonl.gz"
    with gzip.open(q, "wt") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    dec = tmp_path / "decisions.jsonl"
    dec.write_text(json.dumps({"block": 1, "logIndex": 0, "applied": True, "pool": "0xa", "signals": []}) + "\n")
    rep = R.build_report(dec, None, None, {}, onchain_quotes=q, shards_dir=d, static_min_blocks=600)
    sf = rep["onchain_quotes"]["stock_flow"]
    assert sf["stock"]["items"] == 3 and sf["flow"]["items"] == 3
    assert "STATIC_INVENTORY" in R.render_md(rep) and "存量" in rep["onchain_quotes"]["conclusion"]
    rep2 = R.build_report(dec, None, None, {}, onchain_quotes=q)
    assert rep2["onchain_quotes"]["stock_flow"]["available"] is False
    assert "未区分存量/流量" in rep2["onchain_quotes"]["conclusion"]
    assert R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m"]).static_min_blocks == 600


# ---------------------------------------------------------------- fix4
def test_flow_key_includes_expensive_version():
    # X is the older (deciding) pool and never changes; Y changes between the two quotes -> two flow items (kills M1)
    v = SF.PoolVersions({PARK: [(10, 0)], OTH: [(20, 0), (30, 0)]}, (0, 100))
    sf = SF.stock_flow([sq(PARK, OTH, 25, 3.0), sq(PARK, OTH, 35, 4.0)], v, 600)
    assert sf["flow"]["items"] == 2 and sf["flow"]["value_sum_usd"] == pytest.approx(7.0) and sf["stock"]["items"] == 0


def test_malformed_rows_counted_flagged_and_not_valued(tmp_path):
    v = SF.PoolVersions({PARK: [(10, 0)], OTH: [(20, 0)]}, (0, 100))
    good = sq(PARK, OTH, 25, 3.0)
    no_head = {k: x for k, x in sq(PARK, OTH, 25, 50.0).items() if k != "head"}
    no_net = dict(sq(PARK, OTH, 26, 0.0), net_usd=None)
    str_head = dict(sq(PARK, OTH, 27, 60.0), head="27")
    no_pool = dict(sq(PARK, OTH, 28, 70.0), pool_cheap="")
    bool_head = dict(sq(PARK, OTH, 29, 80.0), head=True)          # bool is an int in Python: must not pass as a head
    sf = SF.stock_flow([good, no_head, no_net, str_head, no_pool, bool_head], v, 600)
    assert sf["malformed_rows"] == {"missing_head": 3, "missing_net_usd": 1, "missing_pool": 1, "total": 5}
    assert sf["positive_quote_rows"] == 1 and sf["flow"]["items"] == 1 and sf["flow"]["value_sum_usd"] == pytest.approx(3.0)
    # through the report: flag raised on the section and on the report; markdown warns
    dec = tmp_path / "d.jsonl"
    dec.write_text(json.dumps({"block": 1, "logIndex": 0, "applied": True, "pool": "0xa", "signals": []}) + "\n")
    sh = tmp_path / "sh"
    sh.mkdir()
    with gzip.open(sh / "logs_0_99.jsonl.gz", "wt") as f:
        f.write(json.dumps(lg(PARK, COL.TOPIC_V3_SWAP, 10, 0)) + "\n")
    q = tmp_path / "q.jsonl.gz"
    with gzip.open(q, "wt") as f:
        f.write(json.dumps(good) + "\n" + json.dumps(no_head) + "\n")
    rep = R.build_report(dec, None, None, {}, onchain_quotes=q, shards_dir=sh)
    assert "ONCHAIN_ROWS_MALFORMED" in rep["onchain_quotes"]["flags"] and "ONCHAIN_ROWS_MALFORMED" in rep["report_flags"]
    assert rep["onchain_quotes"]["conclusion"].startswith("[降级: ONCHAIN_ROWS_MALFORMED]")
    assert "ONCHAIN_ROWS_MALFORMED" in R.render_md(rep)
    clean = R.onchain_quotes_section([good], None, v, 600)
    assert clean["flags"] == [] and clean["stock_flow"]["malformed_rows"]["total"] == 0


def test_stock_split_by_reason_and_named_top_pools(tmp_path):
    d = write_shards(tmp_path)
    rows = stock_flow_rows()
    ver = SF.build_pool_versions(d, {p for r in rows for p in (r["pool_cheap"], r["pool_expensive"])})
    st = SF.stock_flow(rows, ver, 600)["stock"]
    # PARK never touched (149) ; Z span 600 (6) and V4 pool span 700 (4.5)
    assert st["stock_only_because_no_touching_log"] == {"pools": 1, "groups": 1, "value_usd": pytest.approx(149.0)}
    assert st["stock_by_span"] == {"pools": 2, "groups": 2, "value_usd": pytest.approx(10.5)}
    assert st["top_pools_named"] == [
        {"pool": PARK, "deciding_reason": ["NEVER_TOUCHED_IN_WINDOW"], "versions": 1, "quote_rows": 50, "value_usd": 149.0},
        {"pool": Z_, "deciding_reason": ["SPAN_GE_STATIC_MIN_BLOCKS"], "versions": 1, "quote_rows": 2, "value_usd": 6.0},
        {"pool": V4ID, "deciding_reason": ["SPAN_GE_STATIC_MIN_BLOCKS"], "versions": 1, "quote_rows": 2, "value_usd": 4.5}]
    sec = R.onchain_quotes_section([r for r in rows], None, ver, 600)
    assert "流量可能偏低" in sec["caveat"] and "流量可能偏低" in sec["stock_flow"]["caveat"]


def test_m13_weth_base_usd_conversion_hand_computed():
    assert O.usd_to_raw(125, WETH, 2500) == 50_000_000_000_000_000
    assert O.raw_to_usd(50_000_000_000_000_000, WETH, 2500) == pytest.approx(125.0)


def test_m6_bytecode_expected_hash_rejects_mutated_file(tmp_path):
    code = "60016000"
    f = tmp_path / "runtime.hex"
    f.write_text(code)
    digest = __import__("hashlib").sha256(bytes.fromhex(code)).hexdigest()
    assert O.load_bytecode(f, digest) == "0x" + code
    assert O.load_bytecode(f, "0x" + digest) == "0x" + code
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        O.load_bytecode(f, "f" * 64)


def test_oq_bytecode_env_fallback_rejects_wrong_expected_hash(tmp_path, monkeypatch):
    code = "60016000"
    (tmp_path / "UniversalOpportunityQuoter.bin-runtime.hex").write_text(code + "\n")
    monkeypatch.setenv("RH_BYTECODE_DIR", str(tmp_path))
    digest = __import__("hashlib").sha256(bytes.fromhex(code)).hexdigest()
    assert O.load_bytecode(None, "0x" + digest) == "0x" + code
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        O.load_bytecode(None, "0" * 64)
