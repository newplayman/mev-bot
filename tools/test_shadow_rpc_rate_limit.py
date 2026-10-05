#!/usr/bin/env python3
"""
tools/test_shadow_rpc_rate_limit.py -- R20-RPS: global token-bucket limiter on
tools/shadow/provider.py's JsonRpcHttpClient (Chainstack free tier ~25 RPS).

Token-bucket math runs against an injected fake clock (sleep() advances it);
the multi-thread test uses the real clock at a high rate. No network: client
tests patch the transport (_post_keepalive).
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from tools.shadow import runner as runner_mod
from tools.shadow.pipeline import _BootstrapClient, classify_quote_fail_reason
from tools.shadow.provider import (
    RATE_LIMITED_LOCAL, JsonRpcHttpClient, PriorityClient, ProviderConfig, RpcRateLimiter,
    call_with_priority, is_local_rate_limited,
)
from tools.shadow.quote import QuoteResult  # noqa: F401  (documents the reason shape)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list = []
        self._lock = threading.Lock()

    def now(self) -> float:
        return self.t

    def sleep(self, d: float) -> None:
        with self._lock:
            self.sleeps.append(d)
            self.t += d

    def advance(self, d: float) -> None:
        self.t += d


def _lim(clock: FakeClock, **kw) -> RpcRateLimiter:
    kw.setdefault("max_rps", 22.0)
    kw.setdefault("burst", 5)
    kw.setdefault("bootstrap_max_rps", 4.0)
    kw.setdefault("max_wait_ms", 2000.0)
    return RpcRateLimiter(time_fn=clock.now, sleep_fn=clock.sleep, **kw)


# ---------------------------------------------------------------- bucket math
def test_burst_is_free_then_paced_at_max_rps():
    c = FakeClock()
    lim = _lim(c)
    t0 = c.now()
    for _ in range(5):
        assert lim.acquire("quote")
    assert c.sleeps == []  # burst: no waiting
    assert lim.acquire("quote")
    assert c.sleeps == [pytest.approx(1 / 22)]
    for _ in range(94):
        assert lim.acquire("quote")
    # 100 requests, 5 free: the rest take 95/22 s exactly
    assert c.now() - t0 == pytest.approx(95 / 22)


def test_idle_refill_is_capped_at_burst():
    c = FakeClock()
    lim = _lim(c)
    for _ in range(5):
        lim.acquire("quote")
    c.advance(60.0)  # long idle: must not bank more than `burst` tokens
    for _ in range(5):
        assert lim.acquire("quote")
    assert c.sleeps == []
    assert lim.acquire("quote")
    assert len(c.sleeps) == 1


def test_multithreaded_total_rate_never_exceeds_cap():
    lim = RpcRateLimiter(max_rps=200.0, burst=5, max_wait_ms=30_000.0)
    stamps: list = []
    lock = threading.Lock()

    def worker():
        for _ in range(50):
            assert lim.acquire("quote")
            with lock:
                stamps.append(time.monotonic())

    t0 = time.monotonic()
    ths = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    elapsed = time.monotonic() - t0
    n = len(stamps)
    assert n == 400
    assert elapsed >= (n - 5) / 200.0 * 0.97  # <= 200 RPS sustained (+burst)
    stamps.sort()
    # any 1 s window holds at most rps + burst (+ scheduling jitter allowance) requests
    j = 0
    for i in range(n):
        while stamps[i] - stamps[j] > 1.0:
            j += 1
        assert i - j + 1 <= 200 + 5 + 3


# ------------------------------------------------------- bootstrap share/yield
def test_bootstrap_share_capped_at_bootstrap_max_rps():
    c = FakeClock()
    lim = _lim(c, max_wait_ms=60_000.0)
    t0 = c.now()
    n = 41
    for _ in range(n):
        assert lim.acquire("bootstrap")
    # sub bucket: burst(5) free, then 4 RPS => >= 36/4 = 9 s for 41 requests
    assert c.now() - t0 >= (n - 5) / 4.0 - 1e-6
    assert c.now() - t0 <= (n - 5) / 4.0 + 1.0
    st = lim.stats()["by_priority"]["bootstrap"]
    assert st["requests"] == n and st["wait_ms_total"] > 0


def test_bootstrap_yields_to_quote_when_main_bucket_low():
    c = FakeClock()
    lim = _lim(c, max_wait_ms=0.0)
    for _ in range(4):  # main bucket 5 -> 1 token (< burst/2 = 2.5)
        assert lim.acquire("quote")
    assert lim.acquire("bootstrap") is False  # yields; max_wait 0 -> dropped, nothing sent
    assert lim.stats()["by_priority"]["bootstrap"]["local_dropped"] == 1
    # quote is NOT blocked by that
    assert lim.acquire("quote")

    c2 = FakeClock()
    lim2 = _lim(c2, max_wait_ms=2000.0)
    for _ in range(4):
        lim2.acquire("quote")
    t0 = c2.now()
    assert lim2.acquire("bootstrap")  # waits until main refills to burst/2 = 2.5
    assert c2.now() - t0 == pytest.approx(1.5 / 22)


def test_quote_reserved_slots_make_bootstrap_wait_for_the_queue():
    c = FakeClock()
    lim = _lim(c, max_wait_ms=2000.0)
    for _ in range(5 + 10):  # 10 quote requests queued as debt (each slept)
        lim.acquire("quote")
    assert lim.stats()["by_priority"]["quote"]["requests"] == 15
    # drained to ~0 tokens: bootstrap must wait ~ (2.5 - 0)/22 s, never jump the queue
    t0 = c.now()
    assert lim.acquire("bootstrap")
    assert c.now() - t0 >= 2.4 / 22


# ------------------------------------------------------------ wait timeout
class _FakeTransport:
    def __init__(self, status=200):
        self.status = status
        self.calls = 0

    def __call__(self, body: bytes):
        self.calls += 1
        import json
        if self.status == 200:
            return {"status": 200, "data": json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x1"}).encode()}
        return {"status": self.status, "data": b"{}"}


def _client(lim, transport):
    c = JsonRpcHttpClient(ProviderConfig(http_url="http://127.0.0.1:9/x"), rate_limiter=lim)
    c._post_keepalive = transport  # type: ignore[assignment]
    return c


def test_wait_over_limit_returns_rate_limited_local_without_sending():
    c = FakeClock()
    lim = _lim(c, max_rps=1.0, burst=1, max_wait_ms=100.0)
    tr = _FakeTransport()
    cl = _client(lim, tr)
    assert cl.call_raw("eth_call", []) == {"ok": True, "result": "0x1"}
    r = cl.call_raw("eth_call", [])  # would wait 1 s > 100 ms
    assert r == {"ok": False, "error": "RATE_LIMITED_LOCAL"}
    assert tr.calls == 1  # nothing sent for the dropped one
    assert cl.request_count == 1  # RU follows requests actually sent
    assert c.sleeps == []  # and it did not sleep either
    st = cl.rate_limit_stats()
    assert st["local_dropped"] == 1 and st["by_priority"]["quote"]["local_dropped"] == 1
    assert is_local_rate_limited(r) and not is_local_rate_limited({"ok": False, "error": "HTTP 429"})


def test_reason_classification():
    assert classify_quote_fail_reason("ETH_CALL_FAILED: RATE_LIMITED_LOCAL") == "ETH_CALL_FAILED:RATE_LIMITED_LOCAL"
    # pre-existing reasons are unchanged
    assert classify_quote_fail_reason("ETH_CALL_FAILED: HTTP 429") == "ETH_CALL_FAILED:HTTP_429"
    assert classify_quote_fail_reason("ETH_CALL_FAILED: connection error (X)") == "ETH_CALL_FAILED:CONNECTION_ERROR"
    assert classify_quote_fail_reason("ETH_CALL_FAILED: weird") == "ETH_CALL_FAILED:UNCLASSIFIED"


# ------------------------------------------------------ server 429 backoff
def test_429_backoff_floor_debounce_and_recovery():
    c = FakeClock()
    lim = _lim(c)
    lim.on_server_429("quote")
    assert lim.effective_rps == pytest.approx(22 * 0.8)
    lim.on_server_429("quote")  # same instant: debounced into the same event
    assert lim.effective_rps == pytest.approx(17.6)
    assert lim.stats()["server_429"] == 2 and lim.stats()["backoff_events"] == 1
    for _ in range(20):
        c.advance(1.5)
        lim.on_server_429("quote")
    assert lim.effective_rps == pytest.approx(10.0)  # floor
    last = c.now()
    c.advance(59.0)
    assert lim.effective_rps == pytest.approx(10.0)  # < 60 s quiet: no recovery yet
    c.advance(1.0)  # exactly 60 s without a 429
    assert lim.effective_rps == pytest.approx(11.0)
    c.advance(30.0)
    assert lim.effective_rps == pytest.approx(12.1)
    c.advance(30.0 * 20)  # long quiet: climbs back, never above the configured 22
    assert lim.effective_rps == pytest.approx(22.0)
    c.advance(1000.0)
    assert lim.effective_rps == pytest.approx(22.0)
    assert last < c.now()


def test_new_429_during_recovery_restarts_quiet_period():
    c = FakeClock()
    lim = _lim(c)
    lim.on_server_429("quote")
    c.advance(61.0)
    assert lim.effective_rps == pytest.approx(17.6 * 1.1)
    lim.on_server_429("quote")
    eff = lim.effective_rps
    assert eff == pytest.approx(17.6 * 1.1 * 0.8)
    c.advance(59.0)
    assert lim.effective_rps == pytest.approx(eff)


def test_server_429_triggers_backoff_through_client_and_is_not_retried():
    c = FakeClock()
    lim = _lim(c)
    tr = _FakeTransport(status=429)
    cl = _client(lim, tr)
    assert cl.call_raw("eth_call", [], priority="side") == {"ok": False, "error": "HTTP 429"}
    assert tr.calls == 1  # not retried
    st = cl.rate_limit_stats()
    assert st["server_429"] == 1 and st["effective_rps"] == pytest.approx(17.6)
    assert st["by_priority"]["side"]["server_429"] == 1
    assert cl.request_count == 1


def test_lower_effective_rps_paces_slower():
    c = FakeClock()
    lim = _lim(c, burst=1)
    lim.acquire("quote")
    lim.on_server_429("quote")  # 17.6 RPS
    t0 = c.now()
    for _ in range(10):
        lim.acquire("quote")
    assert c.now() - t0 == pytest.approx(10 / 17.6, rel=1e-6)


# ------------------------------------------------------- event loop no-block
def test_event_loop_thread_never_blocks():
    c = FakeClock()
    lim = _lim(c, burst=1, max_rps=1.0)

    def boom(_d):
        raise AssertionError("must not sleep on the event-loop thread")

    lim._sleep = boom  # type: ignore[assignment]
    lim.acquire("side", block=False)

    async def main():
        for _ in range(10):  # bucket long exhausted: overdraft, no sleep, no drop
            assert lim.acquire("quote") is True
            assert lim.acquire("side") is True

    asyncio.run(main())
    st = lim.stats()
    assert st["overdraft_no_wait"] >= 20 and st["local_dropped"] == 0


def test_side_block_false_never_sleeps_off_loop_either():
    c = FakeClock()
    lim = _lim(c, burst=1, max_rps=1.0)
    for _ in range(5):
        assert lim.acquire("side", block=False)
    assert c.sleeps == []
    assert lim.stats()["overdraft_no_wait"] == 4
    # the debt is bounded (max_wait * rps) so later waiting callers are delayed but not forever
    assert lim.acquire("quote") in (True, False)


def test_ws_feed_event_loop_calls_use_side_no_wait():
    from tools.shadow.ws_feed import WsFeedRunner

    seen = []

    class _C:
        supports_priority = True

        def call_raw(self, method, params, priority="quote", block=True):
            seen.append((method, priority, block))
            return {"ok": True, "result": "0x10"}

    r = WsFeedRunner.__new__(WsFeedRunner)
    r.http_client = _C()
    r.ru_meter = None
    assert r._fetch_latest_block_number() == 16
    ok, _ = r._get_logs_one_filter({"address": [], "topics": []}, 1, 2)
    assert ok
    assert seen == [("eth_blockNumber", "side", False), ("eth_getLogs", "side", False)]


# --------------------------------------------------------------- off / compat
def test_off_mode_client_is_unchanged_and_priority_args_are_harmless():
    tr = _FakeTransport()
    cl = JsonRpcHttpClient(ProviderConfig(http_url="http://127.0.0.1:9/x"))
    cl._post_keepalive = tr  # type: ignore[assignment]
    assert cl.rate_limit_stats() == {"enabled": False}
    for p in ("quote", "bootstrap", "side"):
        assert cl.call_raw("eth_call", [], priority=p, block=False) == {"ok": True, "result": "0x1"}
    assert tr.calls == 3 and cl.request_count == 3
    assert "rate_limit" not in cl.stats() and set(cl.stats()) == {
        "keepalive", "new_connections", "reused", "transport_retries", "threads"}
    # a plain 429 with no limiter is just an error string, exactly as before
    cl._post_keepalive = _FakeTransport(429)  # type: ignore[assignment]
    assert cl.call_raw("eth_call", []) == {"ok": False, "error": "HTTP 429"}


def test_call_with_priority_keeps_plain_signature_for_other_clients():
    class Plain:
        def call_raw(self, method, params):
            return {"ok": True, "result": [method, params]}

    assert call_with_priority(Plain(), "m", [1], "side", block=False) == {"ok": True, "result": ["m", [1]]}
    assert PriorityClient(Plain(), "bootstrap").call_raw("m", [2])["result"] == ["m", [2]]
    # MagicMock-like objects that merely auto-create attributes are NOT treated as priority-aware
    ns = SimpleNamespace(supports_priority="yes", call_raw=lambda m, p: {"ok": True, "result": 1})
    assert call_with_priority(ns, "m", [], "quote")["result"] == 1


def test_bootstrap_proxy_tags_priority_and_refunds_dropped_requests():
    seen = []

    class Inner:
        supports_priority = True

        def __init__(self):
            self.drop = False

        def call_raw(self, method, params, priority="quote", block=True):
            seen.append(priority)
            return {"ok": False, "error": RATE_LIMITED_LOCAL} if self.drop else {"ok": True, "result": "0x"}

    pipe = SimpleNamespace(
        config=SimpleNamespace(local_bootstrap_request_cap=10, local_bootstrap_max_pin_age_blocks=100),
        _bootstrap_lock=threading.Lock(), _bootstrap_issued=0, _current_feed_head=lambda: None,
    )
    inner = Inner()
    px = _BootstrapClient(inner, pipe, pinned=None)
    assert px.call_raw("eth_call", [])["ok"]
    assert (px.calls, pipe._bootstrap_issued) == (1, 1)
    inner.drop = True
    assert is_local_rate_limited(px.call_raw("eth_call", []))
    assert (px.calls, pipe._bootstrap_issued) == (1, 1)  # dropped request: not counted, cap slot returned (no RU)
    assert seen == ["bootstrap", "bootstrap"]


def test_stats_per_priority_p99_and_effective_rps_exposed():
    c = FakeClock()
    lim = _lim(c, max_wait_ms=60_000.0)
    for _ in range(105):
        lim.acquire("quote")
    lim.acquire("side")
    st = lim.stats()
    q = st["by_priority"]["quote"]
    assert q["requests"] == 105 and q["wait_ms_total"] > 0 and q["wait_ms_p99"] >= q["wait_ms_total"] / 105
    assert st["by_priority"]["side"]["requests"] == 1
    assert {"effective_rps", "server_429", "local_dropped", "max_rps"} <= set(st)
    with pytest.raises(ValueError):
        lim.acquire("nope")


def test_runner_cli_defaults():
    req = ["--registry-file", "r", "--liquidity-state-file", "l", "--out", "o",
           "--max-runtime-seconds", "1", "--cu-budget", "1"]
    a = runner_mod.build_parser().parse_args(req)
    assert (a.rpc_rate_limit, a.rpc_max_rps, a.rpc_burst, a.rpc_bootstrap_max_rps, a.rpc_limit_max_wait_ms) == (
        "on", 22.0, 5, 4.0, 2000.0)
    a = runner_mod.build_parser().parse_args(req + ["--rpc-rate-limit", "off", "--rpc-max-rps", "10"])
    assert a.rpc_rate_limit == "off" and a.rpc_max_rps == 10.0
