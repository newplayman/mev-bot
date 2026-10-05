"""R20-ENGINE v0.1 tests (tools/live/engine.py + the engine-only LiveRunner options).  Fully offline: fake nodes, a fake sequencer,
throw-away keys, a simulated clock.  The engine REUSES LiveRunner, so these tests pin (a) the three engine-only options
(head_provider / balance_cache / nonce_local -- the two user-approved guard-rail changes, 10/2), (b) the glue (mailbox, executor thread,
shutdown, timing), and (c) the ported review witnesses (/ops/review_engine, 99cbe17) showing that the guard rails still hold when the
orders come through the engine.  Default-OFF behaviour of live_runner is pinned by its own tests + the f6acf31 golden.

Test numbering follows the spec (spec_engine_v01.md "新增测试" 1-8); the review witnesses keep their ids (B1a ... m4, T01 ... T31)."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import tools.live.engine as E
import tools.live.fast_read as fast_read
import tools.live.live_runner as lr
import tools.live.live_submitter as ls
from tools.live._live_run_test_support import (
    ETH_USD, EXECUTOR, GAS_PRICE, L2_HEAD, NOW, POOL_A, POOL_B, Env, FakeNode, FakeSend, iso, make_order, tax_cache_at,
)
from tools.live.build_pins import load_build_pins
from tools.live.live_plan import USDG_ADDR, WETH_ADDR
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder

_FIELDS = {f.name for f in dataclasses.fields(ShadowOrder)}
FAST_URL = "https://rh-mainnet-123.core.chainstack.com/SK9f3a7c1d5e8b2046a1c3e5f7091b2d4"
SHADOW_REQ = ["--cu-budget", "1000", "--max-runtime-seconds", "60"]  # + --registry-file / --liquidity-state-file (EE.argv: real, empty files)


def mk_order(idx: int = 1, *, quote: str = "usdg", at: Optional[float] = None, **over: Any) -> ShadowOrder:
    """A distinct (order_id, calldata) per idx; the quote block N is the fake node's head; `at`: the order's `now` (default NOW + 10 idx)."""
    plan = dict(over.pop("plan", {}))
    plan.setdefault("amountIn", 25_000_000 + idx * 1000)
    if quote == "weth":
        plan.setdefault("tokenQuote", WETH_ADDR)
        plan.setdefault("tokenBase", USDG_ADDR)
    over.setdefault("detected_at_block", L2_HEAD)
    d = make_order(NOW + idx * 10.0 if at is None else at, idx, plan=plan, **over)
    return ShadowOrder(**{k: v for k, v in d.items() if k in _FIELDS})


def timing() -> Dict[str, Any]:
    n = time.monotonic_ns()
    return {"t_log_arrival_ns": n, "t_detect": n, "t_order_built": n}


def order_dict(o: ShadowOrder) -> Dict[str, Any]:
    return json.loads(o.to_json_line())


def oid_of(o: ShadowOrder) -> str:
    return lr.order_id_for(order_dict(o))


def read_jsonl(p: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()] if p.exists() else []


def real_sleep(seconds: float) -> None:
    """Real waiting: the live-mode tests patch time.time / monotonic / sleep to the simulated clock (sleep() then returns at once)."""
    threading.Event().wait(seconds)


def wait_for(cond, timeout: float = 8.0, what: str = "condition") -> None:
    t0 = time.perf_counter()
    while not cond():
        if time.perf_counter() - t0 > timeout:
            raise AssertionError(f"timed out waiting for {what}")
        real_sleep(0.005)


class FakePipe:
    """What the engine needs from the shadow pipeline: current_feed_head()."""

    def __init__(self, head: Optional[int] = L2_HEAD) -> None:
        self.head = head

    def current_feed_head(self) -> Optional[int]:
        return self.head


class EE:
    """Engine test environment: the runner env (Env) + a CLI argv builder + engines that are shut down at teardown."""

    def __init__(self, tmp_path: Path, mp: pytest.MonkeyPatch, now: float = NOW) -> None:
        self.tmp, self.mp, self.now = tmp_path, mp, now
        self.env = Env(tmp_path, now=now, mp=mp)
        self.node = FakeNode(estimate=600_000)
        self.send = FakeSend(self.node)
        self.bnode = FakeNode()  # the balance cache's OWN transport
        self.engines: List[E.Engine] = []
        self.registry, self.liquidity = tmp_path / "registry.json", tmp_path / "liquidity.json"
        self.registry.write_text("{}")
        self.liquidity.write_text("{}")

    # ---- argv ----
    def argv(self, mode: str = "refuse", **over: Any) -> List[str]:
        env = self.env
        o: Dict[str, Any] = dict(
            out=str(env.out / "shadow_orders.jsonl"), mode=mode, tax_cache=str(env.tax), limits_file=str(env.limits), eth_usd=ETH_USD,
            kill_file=str(env.kill_file), key_file=str(env.key), pool_whitelist=str(env.pools),
        )
        if mode == "live":
            sd = self.tmp / "state"
            o.update(stage="canary", max_orders=1, executor_address=EXECUTOR, state_dir=str(sd), max_rpc_calls=500,
                     governor_live_trading_config_flag=True, i_understand_this_sends_real_transactions=True,
                     first_run_marker_dir=str(sd.parent / ("markers_" + sd.name)))
            if not (sd / "runner_state.json").exists():
                o["first_run"] = True
        else:
            o.update(stage="window")
        o.update(over)
        out = list(SHADOW_REQ) + ["--registry-file", str(self.registry), "--liquidity-state-file", str(self.liquidity)]
        for k, v in o.items():
            if v is None or v is False:
                continue
            flag = ls.CLI_FLAG if k == "i_understand_this_sends_real_transactions" else "--" + k.replace("_", "-")
            out.append(flag)
            if v is not True:
                out.append(str(v))
        return out

    def parse(self, mode: str = "refuse", **over: Any) -> argparse.Namespace:
        p = E.build_engine_parser()
        return p.parse_args(self.argv(mode, **over))

    # ---- engines ----
    def engine(self, mode: str = "refuse", *, node: Any = None, send: Any = None, bnode: Any = None, pipe: Any = None,
               arm: bool = True, fast: bool = False, **over: Any) -> E.Engine:
        node = node if node is not None else self.node
        if fast:  # every read of the executor goes through the rate-limited fast endpoint (its HTTP part is the fake node)
            self.mp.setenv("FAST_URL_VAR", FAST_URL)
            over["fast_read_endpoint_env"] = "FAST_URL_VAR"
        send = send if send is not None else self.send
        bnode = bnode if bnode is not None else self.bnode
        if node.clock is None:
            node.clock = self.env.clock
        clock = self.env.clock
        if mode == "live":
            if arm:
                self.env.set_live_env()
            self.env.patch_time()
            clock = None
            node.executor, node.owner = EXECUTOR, self.env.signer_address
            node.runtime_code = load_build_pins(version=over.get("executor_version", "v1")).runtime
        eng = E.Engine(self.parse(mode, **over), clock=clock, read_transport=node, send_transport=send, balance_transport=bnode,
                       fast_transport=node if fast else None)
        if pipe is not None:
            eng._pipeline = pipe
        self.engines.append(eng)
        return eng

    def started(self, mode: str = "refuse", **kw: Any) -> E.Engine:
        """startup() done (the engine is ready for orders)."""
        eng = self.engine(mode, **kw)
        eng.runner.startup()
        return eng

    def live(self, stage: str = "canary", **kw: Any) -> E.Engine:
        """A started live engine. window: a REAL canary is run first on the same state dir (the operator's sequence)."""
        if stage == "window":
            self.env.set_live_env()
            self.env.patch_time()
            self.env.complete_canary()
            kw = dict(kw, stage="window", max_orders=kw.pop("max_orders", 3))
        self.node.auto_receipt = kw.pop("auto_receipt", True)
        return self.started("live", **kw)

    def shutdown_all(self) -> None:
        for e in self.engines:
            try:
                e.on_shutdown_begin()
            except Exception:  # noqa: BLE001
                pass


@pytest.fixture
def ee(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    x = EE(tmp_path, monkeypatch)
    yield x
    x.shutdown_all()


def run_one(eng: E.Engine, o: ShadowOrder) -> None:
    """The executor's per-order step (_dispatch: the very code of the executor thread), synchronously."""
    d = order_dict(o)
    d["_engine_timing"] = timing()
    eng._dispatch(d)


def journal(eng: E.Engine) -> List[Dict[str, Any]]:
    return read_jsonl(eng.runner.out_dir / "runner_orders.jsonl")


def outcomes(eng: E.Engine) -> List[str]:
    return [j["outcome"] for j in journal(eng)]


def feed(eng: E.Engine, o: ShadowOrder) -> None:
    """Through the REAL path: on_order -> mailbox -> executor thread; waits until that order is fully processed."""
    n0 = eng.dispatched
    eng.on_order(o, timing())
    wait_for(lambda: eng.dispatched > n0 and eng._cur is None, what="the executor to finish the order")


# ===================================================================================================================
# spec test 1: external order source -- the dict IS the JSONL line
# ===================================================================================================================
def test_1_on_order_dict_is_byte_equivalent_to_the_jsonl_line(ee, tmp_path):
    eng = ee.engine()
    eng._accepting = True
    orders = [
        mk_order(1),
        mk_order(2, quote="weth", gross_profit_usd=1e-07, est_net_profit_usd=12345678901234567.891, run_id="run-ü-☃"),
        mk_order(3, plan={"amountIn": 2**70}),  # a big int must not become a float
    ]
    writer = AtomicRotatingJsonlWriter(tmp_path / "w" / "shadow_orders.jsonl")
    for o in orders:
        writer.write(o)
    writer.close()
    lines = (tmp_path / "w" / "shadow_orders.jsonl").read_text().splitlines()
    assert len(lines) == 3
    for o, line in zip(orders, lines):
        eng.on_order(o, timing())
        got = eng.mailbox.get(0.0)
        assert got is not None and "_engine_timing" in got
        got.pop("_engine_timing")
        assert json.dumps(got, sort_keys=True, separators=(",", ":")) == line  # byte for byte what the writer wrote
        assert got == json.loads(line)  # ... and the same python values (int stays int)
    assert isinstance(json.loads(lines[2])["arb_plan"]["amountIn"], int)


def test_1b_the_runner_takes_the_external_dict_and_has_no_tailer(ee):
    eng = ee.started()
    assert eng.runner.tailer is None and eng.runner.cfg.order_source == "external" and eng.runner.cfg.orders_path is None
    with pytest.raises(RuntimeError, match="external"):
        eng.runner.run()


def test_1c_on_order_does_no_io_and_overwrites_the_slot(ee):
    """T09: the event-loop callback does no RPC and writes no file; a newer order overwrites an older one (superseded)."""
    eng = ee.started()
    eng._accepting = True  # (no executor thread: the slot is not drained)

    def snapshot():
        return {os.path.join(r, f): os.stat(os.path.join(r, f)).st_size for r, _d, fs in os.walk(ee.tmp) for f in fs}

    calls0, files0, bcalls0 = len(ee.node.calls), snapshot(), len(ee.bnode.calls)
    for i in range(5):
        eng.on_order(mk_order(i + 1), timing())
    assert len(ee.node.calls) == calls0 and len(ee.bnode.calls) == bcalls0, "the callback issued RPCs"
    assert snapshot() == files0, "the callback wrote / grew files"
    assert (eng.mailbox.received, eng.mailbox.superseded) == (5, 4)
    last = eng.mailbox.get(0.0)
    assert last is not None and last["signal_log_index"] == 5, "the NEWEST order must survive"
    assert eng.mailbox.get(0.0) is None


def test_1d_not_accepting_orders_are_dropped_and_counted(ee):
    eng = ee.started()
    eng.on_order(mk_order(1), timing())  # the executor was never started
    assert eng.not_accepting_drops == 1 and eng.mailbox.received == 0


# ===================================================================================================================
# spec test 2: head_provider first, RPC fallback
# ===================================================================================================================
def head_calls(node: FakeNode) -> int:
    return node.methods().count("eth_blockNumber")


def anchor(r: Any, head: int = L2_HEAD) -> None:
    """What one head read through the RPC leaves behind for the head provider: the newest RPC-confirmed head, now (without touching the
    highest head seen)."""
    r._rpc_head_seen = (head, r.clock.monotonic())


def provider_runner(ee, provider, *, anchored: bool = True, **over):
    """A refuse-mode runner (fast path) with a head provider, straight on LiveRunner (anchored: the RPC has confirmed the head recently)."""
    over.setdefault("live_fast_path", True)
    r = ee.env.runner("refuse", ee.node, send=ee.send, head_provider=provider, **over)
    r.startup()
    if anchored:
        anchor(r)
    return r


def test_2a_head_provider_answers_without_any_head_rpc_of_the_runner(ee):
    """The runner's own head read (and the head wait) is the provider's; the only eth_blockNumber left is the SUBMITTER's own read."""
    r_off = provider_runner(ee, None)
    n0 = head_calls(ee.node)
    r_off.process_order(order_dict(mk_order(1)))
    off = head_calls(ee.node) - n0
    r_on = provider_runner(ee, lambda: L2_HEAD + 1, out_dir=ee.tmp / "out_on")
    n1 = head_calls(ee.node)
    r_on.process_order(order_dict(mk_order(2)))
    on = head_calls(ee.node) - n1
    assert (off, on) == (2, 1), f"eth_blockNumber per order: provider off {off}, on {on}"
    assert r_on.m.head_provider_used >= 1 and r_on._max_head == L2_HEAD + 1 and r_on.m.would_send == 1


@pytest.mark.parametrize("why,provider", [
    ("none", lambda: None),
    ("raises", lambda: (_ for _ in ()).throw(RuntimeError("feed gone"))),
    ("below_N", lambda: L2_HEAD - 5),
    ("garbage", lambda: "77000050"),
    ("bool", lambda: True),
    ("zero", lambda: 0),
])
def test_2b_provider_without_an_answer_or_below_N_falls_back_to_the_rpc(ee, why, provider):
    r = provider_runner(ee, provider)
    n0 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(1)))
    assert head_calls(ee.node) - n0 == 2, f"{why}: the runner must ask the RPC (its own read + the submitter's)"
    assert r.m.would_send == 1 and r.m.head_provider_used == 0 and r.m.head_provider_fallbacks >= 1
    assert r._max_head == L2_HEAD  # the RPC's head, never the garbage


def test_2c_head_wait_ends_at_once_when_the_provider_has_reached_N(ee):
    """The RPC head lags N by 3 blocks; the provider has N: no polling, no wait (skipped_head_lag would be the RPC-only outcome)."""
    ee.node.block = L2_HEAD - 3
    r = provider_runner(ee, lambda: L2_HEAD, max_head_wait_ms=0)
    r.process_order(order_dict(mk_order(1)))
    assert r.m.skipped_head_lag == 0 and r.m.would_send == 1 and r.m.head_wait_ms == [0.0]


def test_2d_without_a_provider_the_old_head_logic_is_untouched(ee):
    ee.node.block = L2_HEAD - 3
    r = provider_runner(ee, None, max_head_wait_ms=0)
    r.process_order(order_dict(mk_order(1)))
    assert r.m.skipped_head_lag == 1 and r.m.would_send == 0 and r.m.head_provider_used == 0 and r.m.head_provider_fallbacks == 0


def test_2e_the_engine_wires_the_pipelines_feed_head(ee):
    pipe = FakePipe(L2_HEAD + 2)
    eng = ee.engine(pipe=pipe)
    assert eng.runner.head_provider() == L2_HEAD + 2
    pipe.head = None
    assert eng.runner.head_provider() is None
    eng._pipeline = None
    assert eng.runner.head_provider() is None  # before the pipeline exists


# ===================================================================================================================
# spec test 3: balance cache (user-approved change 1)
# ===================================================================================================================
def exec_node_calls(ee, method: str, since: int = 0) -> List[Dict[str, Any]]:
    return [c for c in ee.node.calls[since:] if c["method"] == method]


def test_3a_a_cache_older_than_30s_rejects_the_order_through_the_governor(ee):
    eng = ee.started()
    r = eng.runner
    run_one(eng, mk_order(1))
    assert r.m.would_send == 1 and r.m.skipped_balance_stale == 0
    ee.env.clock.advance(31.0)  # no refresh happened (the poller is a real-time thread): the cache is 31 s old
    run_one(eng, mk_order(2, at=r.clock.utc_epoch()))
    assert r.m.skipped_balance_stale == 1 and r.m.would_send == 1, "an order with an unknown balance must not get to the submitter"
    assert r.m.rej_governor["eoa_balance_floor"] == 1, "fail closed through the Governor (EOA_BALANCE_UNKNOWN)"
    assert "rejected_governor" in outcomes(eng) and r.stopped and r.stop_reason == "governor_stop"
    assert r.summary()["rejections"]["skipped_balance_stale"] == 1


def test_3b_the_age_limit_is_30s_inclusive(ee):
    eng = ee.started()
    r = eng.runner
    ee.env.clock.advance(30.0)
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert r.m.skipped_balance_stale == 0 and r.m.would_send == 1, "exactly 30 s old is still fresh"
    ee.env.clock.advance(0.5)
    run_one(eng, mk_order(2, at=r.clock.utc_epoch()))
    assert r.m.skipped_balance_stale == 1 and r.m.would_send == 1


def test_3c_a_failed_refresh_never_re_arms_the_timestamp(ee):
    """T16: value and timestamp stay as they were (fail closed once the last good read is 30 s old)."""
    clock = ls.SimClock(1000.0, NOW)
    bc = lr.BalanceCache(ls.Reader(ee.bnode), ee.env.signer_address, clock=clock)
    assert bc.get_balance() is None and bc.is_stale() and bc.age_s() is None, "never read = unknown"
    assert bc.refresh() == 10**16 and bc.get_balance() == 10**16 and not bc.is_stale()

    class Down:
        def post(self, payload):
            return ls.TransportResult(None, None, "ConnectError")

    clock.advance(20.0)
    bc.reader = ls.Reader(Down())
    assert bc.refresh() is None
    assert bc.age_s() == 20.0 and bc.get_balance() == 10**16, "the failed read left value AND timestamp alone"
    clock.advance(11.0)
    assert bc.refresh() is None and bc.is_stale() and bc.get_balance() is None
    assert (bc.refresh_ok, bc.refresh_failed, bc.last_error) == (1, 2, "RpcError")


def test_3d_a_garbage_balance_answer_is_a_failed_refresh(ee):
    class Garbage:
        def post(self, payload):
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": "not-hex"}, None)

    bc = lr.BalanceCache(ls.Reader(Garbage()), ee.env.signer_address, clock=ls.SimClock(1000.0, NOW))
    assert bc.refresh() is None and bc.get_balance() is None and bc.refresh_failed == 1


def test_3e_the_balance_is_refreshed_right_after_each_receipt_and_never_read_per_order(ee):
    """T06 + the point of the change: the executor transport makes NO eth_getBalance per order; the cache's own transport does the
    post-receipt refresh."""
    eng = ee.live("window")
    r = eng.runner
    n_exec = len(exec_node_calls(ee, "eth_getBalance"))
    ee.node.on_receipt_poll = lambda h: setattr(ee.bnode, "balance", 7 * 10**17)
    run_one(eng, mk_order(1))
    assert r.m.sent == 1 and r.m.settled
    assert r._balance_cache.get_balance() == 7 * 10**17, "the post-receipt refresh must have read the new balance"
    assert len(exec_node_calls(ee, "eth_getBalance")) == n_exec, "the executor's transport read the balance per order"
    # the order itself saw the cached (pre-receipt) balance, not an RPC answer
    assert ee.bnode.methods().count("eth_getBalance") >= 2  # priming + the post-receipt refresh


def test_3f_the_cache_uses_its_own_transport_instance_on_the_public_rpc(ee, monkeypatch):
    eng = ee.started()
    cache = eng.runner._balance_cache
    assert cache.reader.transport is ee.bnode and cache.reader.transport is not ee.node
    assert cache.reader.transport is not eng.runner.budget and cache.reader.transport is not eng.runner.chain.reader.transport
    # production path (nothing injected): its own HttpTransport on the PUBLIC read endpoint, never the executor's transport
    e2 = E.Engine(ee.parse("refuse", out_dir=ee.tmp / "o2"), clock=ee.env.clock, read_transport=ee.node, send_transport=ee.send)
    ee.engines.append(e2)
    t2 = e2.runner._balance_cache.reader.transport
    assert isinstance(t2, ls.HttpTransport) and t2 is not e2.runner.budget.inner and t2.url == ls.READ_RPC_URL == "https://rpc.mainnet.chain.robinhood.com"
    # WITH the paid fast read endpoint configured the cache still reads the public RPC (not a second fast transport, not the executor's limiter)
    monkeypatch.setenv("FAST_URL_VAR", FAST_URL)
    e3 = E.Engine(ee.parse("refuse", fast_read_endpoint_env="FAST_URL_VAR", out_dir=ee.tmp / "o3"), clock=ee.env.clock, read_transport=ee.node,
                  send_transport=ee.send, fast_transport=ee.node)
    ee.engines.append(e3)
    t3 = e3.runner._balance_cache.reader.transport
    assert e3.runner.fast_limiter is not None, "precondition: the executor itself reads through the fast endpoint"
    assert type(t3) is ls.HttpTransport and t3.url == ls.READ_RPC_URL and not isinstance(t3, fast_read.FastHttpTransport)
    assert t3 is not e3.runner.fast_limiter and getattr(t3, "inner", None) is None


def test_3g_startup_fails_without_a_first_balance_read(ee):
    class Down:
        def post(self, payload):
            return ls.TransportResult(None, None, "ConnectError")

    eng = ee.engine(bnode=Down())
    with pytest.raises(lr.StartupCheckFailed, match="balance_cache_primed"):
        eng.runner.startup()


def test_3h_the_background_poller_refreshes_and_stops():
    node = FakeNode()
    bc = lr.BalanceCache(ls.Reader(node), "0x" + "11" * 20, refresh_interval_s=0.02)
    assert bc.refresh() == 10**16
    bc.start()
    wait_for(lambda: bc.refresh_ok >= 4, what="background refreshes")
    node.balance = 5
    wait_for(lambda: bc.get_balance() == 5, what="the poller to pick the new balance up")
    bc.close()
    n = len(node.calls)
    real_sleep(0.12)
    assert len(node.calls) == n and not bc._thread.is_alive(), "the poller must stop at close()"


def test_3i_the_runner_starts_the_poller_at_startup_and_finish_stops_it(ee):
    eng = ee.engine()
    cache = eng.runner._balance_cache
    assert cache._thread is None
    eng.runner.startup()
    assert cache._thread is not None and cache._thread.is_alive()
    eng.on_shutdown_begin()
    assert not cache._thread.is_alive()
    assert (eng.runner.out_dir / "runner_summary.json").is_file()


def test_3j_the_cache_is_off_unless_asked_and_only_in_refuse_live(ee):
    r = ee.env.runner("refuse", ee.node, send=ee.send)
    assert r._balance_cache is None and r.cfg.balance_cache is False
    with pytest.raises(lr.ConfigError, match="balance_cache"):
        ee.env.runner("simulate", ee.node, send=ee.send, balance_cache=True)
    with pytest.raises(lr.ConfigError, match="bool"):
        ee.env.runner("refuse", ee.node, send=ee.send, balance_cache="yes")


# ===================================================================================================================
# spec test 4: nonce_local (user-approved change 2)
# ===================================================================================================================
def nonce_reads(node: FakeNode, since: int = 0) -> List[str]:
    return [c["params"][1] for c in node.calls[since:] if c["method"] == "eth_getTransactionCount"]


def test_4a_no_nonce_read_per_order(ee):
    """The default runner reads the pending nonce for every order (the submitter reconciles); the engine's local nonce does not."""
    eng = ee.started()
    n0 = len(ee.node.calls)
    run_one(eng, mk_order(1))
    run_one(eng, mk_order(2))
    assert eng.runner.m.would_send == 2 and nonce_reads(ee.node, n0) == [], "the engine read the nonce per order"
    ctl = FakeNode(estimate=600_000)
    r = ee.env.runner("refuse", ctl, send=FakeSend(ctl), live_fast_path=True, out_dir=ee.tmp / "ctl")
    r.startup()
    n1 = len(ctl.calls)
    r.process_order(order_dict(mk_order(1)))
    assert nonce_reads(ctl, n1) == ["pending"], "control: the default path reconciles against `pending` once per order"


def test_4b_local_nonce_counts_up_and_is_verified_once_per_receipt(ee):
    """T03."""
    eng = ee.live("window")
    r = eng.runner
    n0 = ee.node.nonce
    assert r._nonce == n0
    n_calls = len(ee.node.calls)
    run_one(eng, mk_order(1))
    assert r.m.sent == 1 and r._nonce == n0 + 1 and ee.node.nonce == n0 + 1
    assert nonce_reads(ee.node, n_calls) == ["latest"], "exactly ONE nonce read per order: `latest`, after the receipt"
    assert (r.m.nonce_checks_ok, r.m.nonce_halts) == (1, 0) and eng.runner.submitter.halted is None
    run_one(eng, mk_order(2))
    assert r.m.sent == 2 and r._nonce == n0 + 2 and r.m.nonce_checks_ok == 2 and not r.stopped
    assert nonce_reads(ee.node, n_calls) == ["latest", "latest"]


def test_4c_a_nonce_mismatch_after_the_receipt_halts_and_nothing_is_sent_afterwards(ee):
    """T04 + the spec: halt (persisted), stop taking orders, no further tx."""
    eng = ee.live("window")
    r = eng.runner
    bumped: List[int] = []

    def external_tx(_h):
        if not bumped:
            bumped.append(1)
            ee.node.nonce += 1  # somebody else used a nonce of this EOA

    ee.node.on_receipt_poll = external_tx
    n_calls = len(ee.node.calls)
    run_one(eng, mk_order(1))
    assert r.submitter.halted and r.submitter.halted.startswith("nonce_mismatch") and "> local" in r.submitter.halted
    assert r.stopped and r.stop_reason == "nonce_mismatch_halt" and r.exit_code == lr.EXIT_FAULT
    assert (r.m.nonce_halts, r.m.nonce_checks_ok, r.m.nonce_check_retries) == (1, 0, 0)
    assert nonce_reads(ee.node, n_calls) == ["latest"], "a count ABOVE the local nonce halts at once: exactly one read, no retry window"
    assert any(e["kind"] == "nonce_halt" for e in read_jsonl(r.out_dir / "runner_events.jsonl"))
    state = json.loads(Path(r.submitter.state_path).read_text())
    assert str(state.get("halted", "")).startswith("nonce_mismatch"), "the halt is persisted: a restart needs a human"
    n_payloads = len(ee.send.payloads)
    run_one(eng, mk_order(2))
    assert len(ee.send.payloads) == n_payloads, "an order was sent after a nonce-mismatch halt"
    assert outcomes(eng)[-1] == "halted"


@pytest.mark.parametrize("exc", [
    ls.RpcError("boom", kind="transport"), ls.RpcError("http 502", kind="http"), ls.RpcError("bad id", kind="malformed"),
    ls.RpcError("method refused", kind="refused"), OSError("timed out"), ValueError("garbage"),
    fast_read.FastRateLimited("429 back-off exhausted"),
], ids=lambda e: f"{type(e).__name__}-{getattr(e, 'kind', '')}")
def test_4d_an_unreadable_nonce_after_the_receipt_halts_fail_closed(ee, exc):
    """M1 + 'read failed / timeout => halt': there is no fail-open path."""
    eng = ee.live("window")
    r = eng.runner
    real = r.chain.reader.call

    def flaky(method, params=None):
        if method == "eth_getTransactionCount" and params and params[1] == "latest":
            raise exc
        return real(method, params)

    reads: List[float] = []
    real_flaky = flaky
    flaky = lambda m, p=None: (reads.append(r.clock.monotonic()) if m == "eth_getTransactionCount" and p and p[1] == "latest" else None, real_flaky(m, p))[1]  # noqa: E731
    r.chain.reader.call = flaky
    run_one(eng, mk_order(1))
    assert r.m.sent == 1 and r.submitter.halted and r.submitter.halted.startswith("nonce_check_failed") and "still failing" in r.submitter.halted
    assert r.stopped and r.stop_reason == "nonce_mismatch_halt" and r.m.nonce_halts == 1
    assert 10 <= len(reads) <= 12 and 2.7 <= reads[-1] - reads[0] <= 3.4, (len(reads), reads[-1] - reads[0])  # re-read every 0.3 s for 3 s
    n = len(ee.send.payloads)
    run_one(eng, mk_order(2))
    assert len(ee.send.payloads) == n


def test_4f_the_check_happens_after_the_receipt_is_booked(ee):
    """Order inside _await_receipt: settle (ledger) -> balance refresh -> nonce read -> only then process_order returns (T05)."""
    eng = ee.live("window")
    r = eng.runner
    seen: List[str] = []
    real_settle = r.ledger.settle_from_receipt
    r.ledger.settle_from_receipt = lambda *a, **k: (seen.append("settle"), real_settle(*a, **k))[1]
    real_refresh = r._balance_cache.refresh
    r._balance_cache.refresh = lambda: (seen.append("balance_refresh"), real_refresh())[1]
    real_call = r.chain.reader.call
    r.chain.reader.call = lambda m, p=None: (seen.append("nonce_read") if m == "eth_getTransactionCount" else None, real_call(m, p))[1]
    run_one(eng, mk_order(1))
    assert seen == ["settle", "balance_refresh", "nonce_read"], seen
    assert r.submitter.in_flight is None and r.ledger.in_flight() == []


def test_4g_a_conditional_rejection_consumes_no_nonce(ee):
    """T17."""
    eng = ee.live("window", conditional_ttl_s=5)
    r = eng.runner
    n0 = r._nonce
    ee.send.error = {"code": -32000, "message": "condition check failed: timestampMax exceeded"}
    run_one(eng, mk_order(1))
    assert r.m.rej_other["conditional_rejected"] == 1 and r.m.sent == 0
    assert r._nonce == n0 and r.submitter.in_flight is None and not r.stopped
    assert r.governor.state.pending_orders == {} and r.ledger.in_flight() == []
    assert nonce_reads(ee.node, len(ee.node.calls) - 1) == [] and r.m.nonce_checks_ok == 0, "no receipt, no nonce check"
    ee.send.error = None
    run_one(eng, mk_order(2))
    assert r.m.sent == 1 and r._nonce == n0 + 1 and r.m.nonce_checks_ok == 1


def test_4h_the_halt_survives_a_restart(ee):
    eng = ee.live("window")
    ee.node.on_receipt_poll = lambda h: setattr(ee.node, "nonce", ee.node.nonce + 7)
    run_one(eng, mk_order(1))
    assert eng.runner.submitter.halted
    eng.on_shutdown_begin()
    ee.node.on_receipt_poll = None
    eng2 = ee.engine("live", stage="window", max_orders=3, first_run=None)
    with pytest.raises(lr.StartupCheckFailed, match="submitter_not_halted"):
        eng2.runner.startup()


def test_4i_with_a_local_nonce_the_pre_charge_margin_check_still_runs(ee):
    """The guard that re-checks the block / deadline margin strictly before the charge used to fire on the submitter's nonce read.
    With a local nonce there is none: it must fire after the submitter's head read instead (a gap there eats the deadline slack)."""
    eng = ee.started()
    r = eng.runner
    real_post = ee.node.post
    state = {"armed": False}

    def post(payload):
        res = real_post(payload)
        if payload["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
            ee.env.clock.advance(2.0)  # the submitter's own head read took 2 s: plan slack_seconds is 3, the minimum margin 1.5
            state["armed"] = True
        return res

    ee.node.post = post
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert state["armed"] and r.m.skipped_window_margin == 1 and r.m.refused_at_send_raw == 0
    assert journal(eng)[-1]["outcome"] == "skipped_window_margin" and journal(eng)[-1]["stage"] == "before_charge"
    assert ee.send.payloads == [] and r.submitter.in_flight is None
    # control: the old guard (default runner, `pending` nonce read) still fires too
    ctl = FakeNode(estimate=600_000)
    real_ctl = ctl.post

    def post_ctl(payload):
        res = real_ctl(payload)
        if payload["method"] == "eth_getTransactionCount" and rc._pre_charge._limits is not None:
            ee.env.clock.advance(2.0)
        return res

    ctl.post = post_ctl
    rc = ee.env.runner("refuse", ctl, send=FakeSend(ctl), live_fast_path=True, out_dir=ee.tmp / "ctl")
    rc.startup()
    rc.process_order(order_dict(mk_order(2, at=rc.clock.utc_epoch())))
    assert rc.m.skipped_window_margin == 1


def test_4j_nonce_local_is_off_by_default_and_refuse_live_only(ee):
    r = ee.env.runner("refuse", ee.node, send=ee.send, out_dir=ee.tmp / "plain")
    assert r.cfg.nonce_local is False and r.submitter._sub.nonce_source == "rpc"
    with pytest.raises(lr.ConfigError, match="nonce_local"):
        ee.env.runner("dry_sign", ee.node, send=ee.send, nonce_local=True)
    assert ee.engine(out_dir=ee.tmp / "eng").runner.submitter._sub.nonce_source == "local"


# ===================================================================================================================
# spec test 5 / 6: end to end, from a fake WS log through the REAL shadow pipeline
# ===================================================================================================================
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
QUOTE_BLOCK = L2_HEAD - 10  # the block the fake WS log (and so the shadow quote) is at; the fake node's head is L2_HEAD


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str) -> Dict[str, Any]:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block_number), "transactionHash": tx_hash,
            "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


class _FakeQuoter:
    """The pipeline's RPC client: eth_call always returns a clearly profitable round trip (1 USDG in, 5 USDG gross profit)."""

    def call_raw(self, method, params):
        if method != "eth_call":
            raise AssertionError(f"unexpected RPC call of the pipeline: {method}")
        fields = [1_000_000, 1, 10**18, 1_000_000, 5_000_000, 1, 1]
        return {"ok": True, "result": "0x" + "".join(f.to_bytes(32, "big").hex() for f in fields)}


class PipelineRig:
    """A real SignalPipeline (the class the shadow runner uses) fed with fake WS logs; its on_order is the engine's."""

    def __init__(self, ee: EE) -> None:
        """Writes the tax cache / pool whitelist the runner will load (so: BEFORE the engine is built), builds the pipeline."""
        from tools.radar_full_scanner import USDG_ADDR as Q, WETH_ADDR as W
        from tools.shadow.pipeline import PipelineConfig, SignalPipeline
        ee.mp.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")
        self.cheap, self.exp = "0x" + "c1" * 20, "0x" + "e1" * 20
        factory = "0x" + "f1" * 20
        meta = lambda pool: {"pool": pool, "token0": W, "token1": Q, "fee": 30, "factory": factory, "is_v3": False, "is_v4": False,  # noqa: E731
                             "usd_volume": 1_000_000.0}
        probe = {"status": "OK", "deficit_bps": 0.0, "sent": 10**18, "received": 10**18, "rule_version": 1, "probed_at_utc": iso(ee.now - 100)}
        cache = tax_cache_at(ee.now)
        for tok in (WETH_ADDR, USDG_ADDR):  # the live plan gate: zero tax on the two V2 pairs the pipeline trades
            for pool in (self.cheap, self.exp):
                cache["tax_results"][f"{tok.lower()}|V2_PAIR|{pool}"] = dict(probe)
        ee.env.tax.write_text(json.dumps(cache))
        ee.env.pools.write_text(json.dumps([self.cheap, self.exp]))
        cfg = PipelineConfig(eth_price_usd=ETH_USD, base_fee_wei=1, run_mode="live", run_id="e2e", min_net_profit_usd=0.0,
                             v2_fee_table={factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}},
                             tax_probe_cache={"schema_version": "ats-tax-probe-cache/1.0", "slots": {}, "meta": {}, "tax_results": {
                                 f"{W.lower()}|V2_PAIR|{p}": {"status": "OK", "sent": 10**6, "received": 999_500, "deficit_bps": 5.0,
                                                              "rule_version": 1, "probed_at_utc": iso(ee.now)} for p in (self.cheap, self.exp)}},
                             fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0)
        self.writer = AtomicRotatingJsonlWriter(ee.tmp / "pipe" / "shadow_orders.jsonl")
        self.pipeline = SignalPipeline(watchlist={self.cheap: meta(self.cheap), self.exp: meta(self.exp)}, client=_FakeQuoter(),
                                       writer=self.writer, config=cfg, on_order=lambda o, t: self.sink(o, t))
        self.sink = lambda o, t: None

    def attach(self, eng: E.Engine) -> "PipelineRig":
        self.sink = eng.on_order
        eng.on_started(self.pipeline, None)  # what run_session does: hands the pipeline over, starts the executor thread
        return self

    def signal(self, block: int = QUOTE_BLOCK) -> List[ShadowOrder]:
        ns = time.monotonic_ns()
        self.pipeline.handle_log(_sync_log(self.cheap, block, 10 * 10**18, 20_000 * 10**6, "0xa1"), ns)
        return self.pipeline.handle_log(_sync_log(self.exp, block, 10 * 10**18, 20_200 * 10**6, "0xb1"), ns)


@pytest.fixture
def ee_now(tmp_path, monkeypatch):
    """Like ee, but the simulated clock starts at the real wall clock (the pipeline stamps detected_at_utc with time.time())."""
    x = EE(tmp_path, monkeypatch, now=float(int(time.time())))
    yield x
    x.shutdown_all()


def test_5_end_to_end_log_to_pipeline_to_executor_to_settlement(ee_now):
    ee = ee_now
    ee.node.auto_receipt = True
    rig = PipelineRig(ee)
    eng = ee.started("live")
    rig.attach(eng)
    r = eng.runner
    anchor(r)  # (the first order of a real run re-anchors through one head RPC: test_2g)
    orders = rig.signal()
    assert len(orders) == 1, "the fake logs must make the real pipeline emit exactly one order"
    wait_for(lambda: eng.dispatched >= 1 and eng._cur is None, what="the executor to process the pipeline's order")
    assert eng.mailbox.received == 1 and eng.mailbox.superseded == 0
    # sent, receipt chased, booked: Governor / ledger / submitter state
    assert r.m.sent == 1 and sum(r.m.settled.values()) == 1, (outcomes(eng), r.m.rej_plan, r.m.rej_other)
    assert outcomes(eng)[-2:] == ["sent", "settled"]
    assert r.ledger.in_flight() == [] and r.submitter.in_flight is None and r.governor.state.pending_orders == {}
    assert r.governor.state.daily_gas_wei_used > 0 and r.governor.state.orders_total == 1
    assert len(ee.send.payloads) == 1 and ee.send.payloads[0]["method"] == "eth_sendRawTransaction"
    # the head came from the pipeline (no head RPC of the runner), the guard rails of the new options were exercised
    assert r.m.head_provider_used >= 1 and r._max_head >= QUOTE_BLOCK
    assert (r.m.nonce_checks_ok, r.m.nonce_halts) == (1, 0) and r._balance_cache.refresh_ok >= 2
    assert r.stopped and r.stop_reason == "max_orders_reached"  # --max-orders 1: the executor leaves its loop by itself
    wait_for(lambda: not eng._thread.is_alive(), what="the executor thread to stop")
    # later orders are dropped and counted, never queued
    eng.on_order(mk_order(9, at=r.clock.utc_epoch()), timing())
    assert eng.not_accepting_drops == 1 and eng.mailbox.received == 1 and len(ee.send.payloads) == 1
    eng.on_shutdown_begin()
    # engine_summary: runner summary (flat) + the engine section
    summ = json.loads((r.out_dir / "engine_summary.json").read_text())
    assert summ["sent"] == 1 and summ["settled"] and summ["engine"]["live_fast_path"] is True
    assert summ["fast_path"]["requested"] is True and summ["fast_path"]["enabled"] is True and summ["fast_path"]["gate_ok"] == 1
    assert summ["engine"]["timing_ms"]["dequeued_to_send_raw"]["n"] == 1
    assert summ["engine"]["timing_ms"]["log_arrival_to_order_built"]["n"] == 1
    assert summ["engine"]["mailbox"]["received"] == 1 and summ["engine_options"]["nonce_local"]["checks_ok"] == 1
    assert (r.out_dir / "runner_summary.json").is_file() and r.unresolved == []


def test_6_refuse_end_to_end_never_broadcasts(ee_now):
    """The whole path in refuse mode: dry-sign runs (the full LiveSubmitter flow) and the broadcast is refused AT _send_raw, which never
    reaches the transport; nothing reaches the sequencer."""
    ee = ee_now
    rig = PipelineRig(ee)
    eng = ee.started("refuse")
    raw_calls: List[str] = []
    real = ls.LiveSubmitter._send_raw

    def spy(self, signed, options=None):
        try:
            return real(self, signed, options)
        except ls.SendRefused as exc:
            raw_calls.append(str(exc))
            raise

    ee.mp.setattr(ls.LiveSubmitter, "_send_raw", spy)
    rig.attach(eng)
    anchor(eng.runner)
    assert len(rig.signal()) == 1
    wait_for(lambda: eng.dispatched >= 1 and eng._cur is None, what="the executor")
    r = eng.runner
    assert r.m.would_send == 1 and r.m.refused_at_send_raw == 1 and r.m.sent == 0 and r.m.signed == 0
    assert len(raw_calls) == 1 and "refuse" in raw_calls[0], "_send_raw must refuse (and only refuse)"
    assert ee.send.payloads == [] and outcomes(eng)[-1] == "refused_at_send_raw"
    assert r.submitter.in_flight is None and r.governor.state.orders_total == 0 and r._nonce == ee.node.nonce
    assert r.m.head_provider_used >= 1
    t = ee.engines[-1].summary()["engine"]["timing_ms"]
    assert t["dequeued_to_send_raw"]["n"] == 1, "t_send_raw is stamped in refuse mode too (the probe sits before _send_raw)"


# ===================================================================================================================
# spec test 7: shutdown waits for the in-flight receipt
# ===================================================================================================================
class ReceiptGate:
    """Blocks the executor thread INSIDE its receipt wait (a real wait: the live tests patch time.sleep) until released, then lets the
    receipt appear."""

    def __init__(self, node: FakeNode, at_poll: int = 2) -> None:
        self.node, self.at_poll = node, at_poll
        self.in_wait, self.release = threading.Event(), threading.Event()
        self.polls: List[str] = []
        node.auto_receipt = False
        node.on_receipt_poll = self._on_poll

    def _on_poll(self, h: str) -> None:
        self.polls.append(h)
        if len(self.polls) == self.at_poll:
            self.in_wait.set()
            self.release.wait(15)
            self.node.receipts[h] = self.node.build_receipt(h)


def start_shutdown(eng: E.Engine) -> threading.Thread:
    t = threading.Thread(target=eng.on_shutdown_begin, daemon=True)
    t.start()
    return t


def test_7_shutdown_waits_for_the_inflight_receipt(ee):
    eng = ee.live("window", max_orders=1, auto_receipt=False)
    gate = ReceiptGate(ee.node)
    r = eng.runner
    eng.start_executor()
    eng.on_order(mk_order(1), timing())
    assert gate.in_wait.wait(10), "the order never reached its receipt wait"
    eng.on_order(mk_order(2), timing())  # arrives while a tx is in flight: waits in the slot, is overwritten by the next
    eng.on_order(mk_order(3), timing())
    assert eng.mailbox.superseded == 1
    t = start_shutdown(eng)
    real_sleep(0.3)
    assert t.is_alive(), "on_shutdown_begin returned while an order was still inside its receipt wait"
    eng.on_order(mk_order(4), timing())  # the shutdown has begun: not accepted (dropped at the door, counted), not queued
    assert eng.not_accepting_drops == 1 and eng.mailbox.received == 3
    assert not r.stopped and r.stop_reason is None, "the runner was told to stop before the executor was done (receipt wait aborted)"
    assert not (r.out_dir / "engine_summary.json").exists()
    gate.release.set()
    t.join(10)
    assert not t.is_alive()
    assert r.m.sent == 1 and sum(r.m.settled.values()) == 1 and r.unresolved == [], (r.unresolved, outcomes(eng))
    assert r.ledger.in_flight() == [] and r.submitter.in_flight is None
    assert len(ee.send.payloads) == 1, "an order was started after the shutdown began"
    assert r.stop_reason == "max_orders_reached"  # --max-orders 1 was reached first; `shutdown` only fills in when nothing else did
    assert (r.out_dir / "runner_summary.json").is_file() and (r.out_dir / "engine_summary.json").is_file()
    assert not eng._thread.is_alive()


def test_7b_the_shutdown_wait_is_bounded(ee, monkeypatch):
    """A receipt wait that never ends is not waited for forever: the runner is told to stop (the wait ends at its next poll) and the
    shutdown goes on after the grace period."""
    monkeypatch.setattr(E.Engine, "_shutdown_wait_s", lambda self: 0.2)
    monkeypatch.setattr(E, "SHUTDOWN_GRACE_S", 0.3)
    eng = ee.live("window", max_orders=1, auto_receipt=False)
    gate = ReceiptGate(ee.node)
    eng.start_executor()
    eng.on_order(mk_order(1), timing())
    assert gate.in_wait.wait(10)
    t0 = time.perf_counter()
    eng.on_shutdown_begin()  # the executor is stuck inside its poll: the join times out twice
    waited = time.perf_counter() - t0
    assert 0.45 <= waited < 3.0, f"waited {waited:.2f}s: must be SHUTDOWN_WAIT_S + SHUTDOWN_GRACE_S = 0.5 s here"
    assert eng.runner.stop_reason == "shutdown_wait_timeout"
    assert (eng.runner.out_dir / "runner_summary.json").is_file()
    assert eng.runner.unresolved and eng.runner.unresolved[0]["state"] in ("submitted", "sent")
    gate.release.set()
    wait_for(lambda: not eng._thread.is_alive(), what="the stuck executor to leave")


def test_7c_shutdown_is_idempotent_and_never_installs_signal_handlers(ee):
    import signal
    before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
    eng = ee.started()
    eng.start_executor()
    eng.on_shutdown_begin()
    eng.on_shutdown_begin()
    after = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
    assert before == after, "the engine replaced the process signal handlers (the shadow runner owns them)"  # T28
    assert eng.runner.stop_reason == "shutdown" and not eng._thread.is_alive()


def test_7d_the_mailbox_is_reentrant_for_the_signal_handler(ee):
    """The shadow's SIGTERM handler runs on the thread that may be inside put(): close() must not deadlock on the held lock."""
    mb = E.OneSlotMailbox()
    done: List[int] = []

    def inside_put():
        with mb._cond:  # the handler interrupts put() here
            mb.close()
            done.append(1)

    t = threading.Thread(target=inside_put, daemon=True)
    t.start()
    t.join(3)
    assert done == [1], "close() deadlocked against a lock held by its own thread"
    mb.put({"x": 1})
    assert mb.received == 0 and mb.get(0.0) is None, "a closed mailbox takes nothing"


# ===================================================================================================================
# spec test 8: with the engine options OFF the runner is the old one
# ===================================================================================================================
BASE_LIVE_OPTIONS = sorted([
    "--also-latest", "--no-also-latest", "--age-field", "--conditional-ttl-s", "--eth-usd", "--eth-usd-drift-max", "--executor-address", "--executor-version",
    "--fast-read-endpoint-env", "--fast-read-host", "--fast-read-max-rps", "--fast-read-secrets-file", "--first-run",
    "--first-run-marker-dir", "--gas-limit-est", "--gas-limit-multiplier", "--gas-price-cache", "--gas-price-refresh-max-per-hour", "--gas-price-refresh-s",
    "--governor-live-trading-config-flag", "--head-poll-ms",
    "--i-understand-this-sends-real-transactions", "--key-file", "--kill-file", "--latency-trace", "--limits-file", "--live-fast-path", "--max-clock-ahead-s",
    "--max-clock-behind-s", "--max-fee-multiplier", "--max-head-wait-ms", "--max-order-age-ms", "--max-orders", "--max-rpc-calls",
    "--max-runtime-s", "--max-spend-wei", "--min-block-margin", "--min-deadline-margin-s", "--mode", "--orders-file", "--out-dir",
    "--owner-address", "--poll-interval-ms", "--pool-whitelist", "--queue-policy", "--read-rpc-url", "--receipt-timeout-s",
    "--session-dir", "--stage", "--state-dir", "--submitter-head-source", "--tax-cache", "--v2-guard-replaces-gate",
    "--v2-guard-band", "--v2-guard-adverse-frac", "--v2-guard-favorable-bps", "--v2-guard-band-max-excess-bps",
    "--send-idle-reconnect-s", "--send-keepalive", "--send-keepalive-interval-s", "--send-keepalive-max-per-hour", "--send-uncertain-receipt-check-s",
    "--head-anchor-refresh", "--head-anchor-refresh-s", "--dedupe-reserve-fsync", "--await-head-mode", "--receipt-poll-interval-s", "--async-post-settlement",
    "--allow-modeled-hook-dynfee", "--v4-hook-models",
    "--gas-price-stale-ok-s",
    "--spend-cap-settle-actual",
    "--effective-fee-hurdle", "--min-effective-excess-bps", "--v2-guard-residual-cap",
    "--v2-guard-residual-gas",
    "--presend-durability",
    "--node-read-http", "--node-read-ws", "--node-read-allow-host", "--ru-limit-mode", "--node-max-lag-blocks",
])  # build_arg_parser() with r20/guard-gate, r20/send-fix, r20/range-guard, r20/hook-allowlist, r20/latency-instr, r20/latency-guardrails, r20/hook-models, r20/latency2, r20/spend-settle, r20/effective-fee, r20/presend-journal and r20/node-provider options included, every option string, -h excluded



def test_8a_live_runner_cli_is_unchanged():
    opts = sorted(o for a in lr.build_arg_parser()._actions for o in a.option_strings if o not in ("-h", "--help"))
    assert opts == BASE_LIVE_OPTIONS, set(opts) ^ set(BASE_LIVE_OPTIONS)
    p = lr.build_arg_parser()
    a = p.parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z"])
    assert (a.mode, a.max_spend_wei, a.live_fast_path, a.queue_policy, a.receipt_timeout_s) == ("simulate", 10**15, False, "newest", 30.0)
    with pytest.raises(SystemExit):
        p.parse_args(["--out-dir", "/y", "--tax-cache", "/z"])  # a source is still required
    cfg = lr.config_from_args(a)
    assert (cfg.order_source, cfg.head_provider, cfg.balance_cache, cfg.nonce_local, cfg.on_before_send_raw) == ("file", None, False, False, None)


def test_8b_defaults_are_off_and_the_default_summary_has_no_engine_keys(ee):
    f = {x.name: x.default for x in dataclasses.fields(lr.RunnerConfig)}
    assert (f["order_source"], f["head_provider"], f["balance_cache"], f["nonce_local"], f["on_before_send_raw"], f["live_fast_path"]) \
        == ("file", None, False, False, None, False)
    ee.node.auto_receipt = True
    r = ee.env.runner("refuse", ee.node, send=ee.send, out_dir=ee.tmp / "plain")
    r.startup()
    s = r.summary()
    assert "engine_options" not in s and "skipped_balance_stale" not in s["rejections"]
    assert r.head_provider is None and r._balance_cache is None and r.tailer is not None
    assert r.submitter._sub.nonce_source == "rpc" and r.submitter._sub.on_before_send_raw is None
    before = len(ee.node.calls)
    r.process_order(order_dict(mk_order(1)))
    m = ee.node.methods()[before:]
    assert m.count("eth_getBalance") == 0 and m.count("eth_getTransactionCount") == 1  # refuse: nonce reconcile (rpc), no per-order balance
    assert r.m.head_provider_used == r.m.head_provider_fallbacks == r.m.skipped_balance_stale == r.m.nonce_checks_ok == 0


def test_8c_the_engine_forces_its_options_on_and_records_the_fast_path(ee):
    eng = ee.started()
    c = eng.runner.cfg
    assert (c.order_source, c.live_fast_path, c.balance_cache, c.nonce_local) == ("external", True, True, True) and callable(c.head_provider)
    s = eng.summary()
    assert s["engine"]["live_fast_path"] is True and s["fast_path"]["requested"] is True and s["fast_path"]["enabled"] is True
    assert s["engine_options"]["order_source"] == "external" and s["engine_options"]["nonce_local"]["halts"] == 0


def test_8d_the_engine_cli_is_the_shadow_parser_plus_the_live_group_defined_once(ee):
    live = {o for a in lr.build_arg_parser()._actions for o in a.option_strings}
    eng = E.build_engine_parser()
    opts = [o for a in eng._actions for o in a.option_strings]
    assert len(opts) == len(set(opts)), "an option is defined twice"
    assert (live - {"--session-dir", "--orders-file"}) <= set(opts) and "--orders-file" not in opts and "--session-dir" not in opts
    assert {"--registry-file", "--liquidity-state-file", "--out", "--max-runtime-seconds", "--cu-budget"} <= set(opts)
    src = Path(E.__file__).read_text()
    assert src.count(".add_argument(") == 4 and \
        '.add_argument("--durability-mode"' in src and \
        '.add_argument("--balance-refresh-max-per-hour"' in src and \
        '.add_argument("--gil-switch-interval-s"' in src and \
        '.add_argument("--max-dequeue-quote-lag-blocks"' in src, \
        "the engine defines FOUR options of its own (durability mode, balance cap, gil switch interval, and max dequeue quote lag blocks); every live option comes from live_runner.add_live_runner_args"
    assert "--durability-mode" in opts and "--durability-mode" not in live, "engine-only: live_runner's CLI is unchanged"
    assert "--balance-refresh-max-per-hour" in opts and "--balance-refresh-max-per-hour" not in live, "engine-only: live_runner's CLI is unchanged"
    assert "--gil-switch-interval-s" in opts and "--gil-switch-interval-s" not in live, "engine-only: live_runner's CLI is unchanged"
    assert "--max-dequeue-quote-lag-blocks" in opts and "--max-dequeue-quote-lag-blocks" not in live, "engine-only: live_runner's CLI is unchanged"
    with pytest.raises(SystemExit):
        eng.parse_args(ee.argv("refuse") + ["--orders-file", "/x"])
    with pytest.raises(ValueError, match="must already exist"):
        lr.add_live_runner_args(__import__("argparse").ArgumentParser(), skip=("--governor-live-trading-config-flag",))
    a = ee.parse("refuse")
    assert a.out_dir is None and a.max_runtime_s is None and a.max_spend_wei == 10**15  # the live defaults, untouched


def test_8e_external_source_config_validation(ee):
    with pytest.raises(lr.ConfigError, match="order_source"):
        ee.env.runner("refuse", ee.node, send=ee.send, order_source="bogus")
    with pytest.raises(lr.ConfigError, match="orders_path"):
        ee.env.runner("refuse", ee.node, send=ee.send, orders_path=None)  # "file" needs a path
    with pytest.raises(lr.ConfigError, match="head_provider"):
        ee.env.runner("refuse", ee.node, send=ee.send, head_provider=5)
    r = ee.env.runner("refuse", ee.node, send=ee.send, orders_path=None, order_source="external", out_dir=ee.tmp / "x")
    assert r.tailer is None and r.summary()["bad_order_lines"] == 0
    with pytest.raises(lr.ConfigError, match="ETH/USD"):
        ee.env.runner("refuse", ee.node, send=ee.send, orders_path=None, order_source="external", eth_usd=None, out_dir=ee.tmp / "y")


# ===================================================================================================================
# ported review witnesses (test_witness_defects.py: B1-B5, M1-M5, m1-m4; test_witness_mutants.py: T01-T31), on the new architecture
# ===================================================================================================================
def settle_one(ee, *, status: int = 1, **kw: Any) -> E.Engine:
    ee.node.receipt_status = status
    eng = ee.live("window", **kw)
    run_one(eng, mk_order(1))
    assert eng.runner.m.sent == 1, "precondition: the order must have been sent"
    return eng


# ---- B1: receipts are booked (bind_tx / settle / Governor outcome / in-flight slot) ----
def test_B1a_receipt_is_settled_in_the_ledger(ee):
    eng = settle_one(ee)
    assert eng.runner.ledger.in_flight() == [] and sum(eng.runner.m.settled.values()) == 1
    assert outcomes(eng)[-2:] == ["sent", "settled"]


def test_B1b_a_reverted_tx_books_gas_and_a_consecutive_failure(ee):
    eng = settle_one(ee, status=0)
    g = eng.runner.governor.state
    assert g.pending_orders == {}, f"reservation leaked: {g.pending_orders}"
    assert g.consecutive_failures == 1, "the revert was never booked through Governor.record_outcome"
    assert g.daily_gas_wei_used > 0


def test_B1c_the_submitter_in_flight_slot_is_freed(ee):
    eng = settle_one(ee)
    assert eng.runner.submitter.in_flight is None


def test_B1d_the_engine_can_send_again_after_the_first_order_settled(ee):
    eng = settle_one(ee)
    run_one(eng, mk_order(2))
    assert eng.runner.m.sent == 2, "the engine wedged after ONE trade"


def test_B1e_losses_and_consecutive_failures_stop_the_engine(ee):
    """Governor's loss counters are live: three reverted txs in a row (max_consecutive_failures = 3) stop the engine."""
    ee.node.receipt_status = 0
    eng = ee.live("window", max_orders=10)
    for i in (1, 2, 3):
        run_one(eng, mk_order(i))
    assert eng.runner.governor.state.consecutive_failures == 3 and eng.runner.m.sent == 3
    run_one(eng, mk_order(4))
    assert eng.runner.m.sent == 3 and eng.runner.stopped and eng.runner.stop_reason == "governor_stop"
    assert eng.runner.m.rej_governor["max_consecutive_failures"] >= 1


# ---- B2: --max-orders ----
def test_B2_max_orders_cap_is_enforced(ee):
    eng = ee.live("window", max_orders=1)
    run_one(eng, mk_order(1))
    assert eng.runner.stopped and eng.runner.stop_reason == "max_orders_reached"
    run_one(eng, mk_order(2))
    assert eng.runner.m.sent == 1 and len(ee.send.payloads) == 1, "--max-orders 1 but a second order was sent"


def test_B2b_the_executor_thread_stops_at_the_cap(ee, capsys):
    eng = ee.live("window", max_orders=1)
    eng.start_executor()
    feed(eng, mk_order(1))
    wait_for(lambda: not eng._thread.is_alive(), what="the executor to stop at --max-orders")
    eng.on_order(mk_order(2), timing())
    assert len(ee.send.payloads) == 1 and eng.not_accepting_drops == 1
    assert "executor stopped: runner stop reason 'max_orders_reached'" in capsys.readouterr().err, "the operator must be told"


def test_B2c_the_executor_leaves_at_once_when_the_runner_stops(ee, monkeypatch):
    """Not at the next idle tick: with a 3 s tick the thread must still be gone within 1.5 s of the order that used up --max-orders."""
    monkeypatch.setattr(E, "IDLE_TICK_S", 3.0)
    eng = ee.live("window", max_orders=1)
    eng.start_executor()
    eng.on_order(mk_order(1), timing())
    wait_for(lambda: eng.runner.stopped, what="the runner to hit --max-orders")
    wait_for(lambda: not eng._thread.is_alive(), timeout=1.5, what="the executor to leave at once")


# ---- B3: quote_token_usd ----
@pytest.mark.parametrize("quote,expect", [("usdg", 1.0), ("weth", ETH_USD)])
def test_B3_quote_token_usd_follows_the_plan_quote_token(ee, monkeypatch, quote, expect):
    seen = []
    orig = lr.build_live_plan

    def spy(order, **kw):
        seen.append(kw["quote_token_usd"])
        return orig(order, **kw)

    monkeypatch.setattr(lr, "build_live_plan", spy)
    eng = ee.started()
    run_one(eng, mk_order(1, quote=quote))
    assert seen and set(seen) == {expect}, f"quote_token_usd={seen} for a {quote}-quoted plan (must be {expect})"


# ---- B4: first run / state / stage ----
def test_B4a_live_refuses_a_missing_state_dir_without_first_run(ee):
    with pytest.raises(lr.ConfigError, match="state dir"):
        ee.engine("live", first_run=None)


def test_B4b_live_refuses_the_window_stage_on_a_fresh_state(ee):
    with pytest.raises(lr.ConfigError, match="first-run must start with --stage canary"):
        ee.engine("live", stage="window")
    ee.env.set_live_env()
    (ee.tmp / "state").mkdir(exist_ok=True)
    os.chmod(ee.tmp / "state", 0o700)
    with pytest.raises(lr.ConfigError, match="state file|first-run|state"):
        ee.engine("live", stage="window", first_run=None)


def test_B4c_first_run_is_a_real_cli_flag(ee):
    dests = {a.dest for a in E.build_engine_parser()._actions}
    assert {"first_run", "first_run_marker_dir", "stage", "state_dir", "max_orders", "max_spend_wei", "max_rpc_calls"} <= dests
    a = ee.parse("live")
    assert a.first_run is True and a.stage == "canary" and a.max_orders == 1


def test_B4d_the_first_run_marker_is_written(ee):
    ee.live("canary")
    marker_dir = ee.tmp / "markers_state"
    assert marker_dir.is_dir() and len(list(marker_dir.iterdir())) == 1
    assert (ee.tmp / "state" / "runner_state.json").is_file()


def test_B4e_canary_first_a_window_run_needs_a_settled_canary(ee):
    """The state dir of a first run holds the canary stage: a window run on it is refused until the canary budget is used up and settled."""
    eng = ee.live("canary")
    eng.on_shutdown_begin()
    eng2 = ee.engine("live", stage="window", max_orders=3, first_run=None)
    with pytest.raises(lr.StartupCheckFailed, match="stage_transition"):
        eng2.runner.startup()


def test_T12_a_first_run_marker_forbids_another_first_run(ee):
    lr.write_first_run_marker(ee.tmp / "markers_state", ee.env.signer_address, EXECUTOR, str(ee.tmp / "state"), "sha", NOW)
    with pytest.raises(lr.ConfigError, match=r"first-run refused: .* exists \(a first run for this signer\+executor already created state"):
        ee.engine("live")
    assert list((ee.tmp / "state").iterdir()) == [], "the refusal must come BEFORE the submitter creates any state file"


# ---- B5: the baseline drawdown stop ----
def test_B5_baseline_drawdown_stop_is_active(ee):
    ee.node.balance = ee.bnode.balance = 10**15  # 0.001 ETH = $2.7; baseline 27 USD, total_stop_loss 20 USD -> drawdown 24.3 >= 20
    eng = ee.started()
    run_one(eng, mk_order(1))
    r = eng.runner
    assert r.m.would_send == 0 and r.m.rej_governor["total_stop_loss"] == 1, dict(r.m.rej_governor)
    assert r.stopped and r.stop_reason == "governor_stop"


def test_B5b_the_equity_comes_from_the_cached_balance(ee):
    """equity = cached balance x eth_usd (same formula as live_runner, only the balance source changed)."""
    eng = ee.started()
    seen = []
    real = eng.runner.governor.evaluate
    eng.runner.governor.evaluate = lambda o, oid, **kw: (seen.append(kw), real(o, oid, **kw))[1]
    ee.bnode.balance = 7 * 10**17  # the cache is only refreshed by the poller / a receipt: the order sees the PRIMED value
    run_one(eng, mk_order(1))
    assert seen[0]["eoa_balance_wei"] == 10**16 and seen[0]["eoa_equity_usd"] == pytest.approx(10**16 / 1e18 * ETH_USD)


# ---- M2: a refusal before the charge releases the reservation ----
def test_M2_pre_charge_refusal_releases_the_reservation(ee):
    """T15 too: the submitter's SECOND Governor.evaluate gates the broadcast."""
    eng = ee.live("canary")
    r = eng.runner
    real, n = r.governor.evaluate, [0]

    def second_call_refuses(order, order_id, *, eoa_balance_wei=None, eoa_equity_usd=None):
        n[0] += 1
        d = real(order, order_id, eoa_balance_wei=eoa_balance_wei, eoa_equity_usd=eoa_equity_usd)
        return dataclasses.replace(d, allowed=False) if n[0] >= 2 else d

    r.governor.evaluate = second_call_refuses
    run_one(eng, mk_order(1))
    assert n[0] >= 2, "the submitter never re-evaluated the order"
    assert ee.send.payloads == [] and outcomes(eng)[-1] == "send_refused" and r.m.rej_other["send_refused"] == 1
    assert r.governor.state.pending_orders == {}, f"Governor reservation leaked: {r.governor.state.pending_orders}"
    assert r.governor.state.orders_total == 0, "a refused order still consumes the stage's order budget"
    assert r.ledger.in_flight() == [], f"ledger entry leaked: {r.ledger.in_flight()}"


def test_M2b_conditional_rejection_settles_the_ledger_entry(ee):
    eng = ee.live("window", conditional_ttl_s=5)
    ee.send.error = {"code": -32000, "message": "condition check failed: timestampMax exceeded"}
    run_one(eng, mk_order(1))
    assert eng.runner.m.rej_other["conditional_rejected"] == 1 and eng.runner.ledger.in_flight() == []
    assert eng.runner.m.sent == 0


# ---- M4: window margin / eth_usd drift ----
def test_M4a_the_deadline_margin_is_rechecked_after_the_gate(ee):
    eng = ee.started()
    ee.node.call_hook = lambda tx, blk: (ee.env.clock.advance(2.0), None)[1]  # the gate eats 2.0 s of the plan's 3 s deadline slack
    run_one(eng, mk_order(1, at=eng.runner.clock.utc_epoch()))
    r = eng.runner
    assert r.m.would_send == 0 and r.m.skipped_window_margin == 1, "an order with 1.0 s of deadline left was cleared to send"
    assert outcomes(eng)[-1] == "skipped_window_margin"


def test_M4b_eth_usd_drift_guard(ee):
    eng = ee.started()
    run_one(eng, mk_order(1, eth_price_usd_used=2 * ETH_USD))  # +100 % vs the startup price (limit 20 %)
    assert eng.runner.m.would_send == 0 and eng.runner.m.rej_other["eth_price_drift"] == 1


# ---- M5: the live env gate (the engine has no gate of its own any more: it is LiveRunner's / the Governor's: LIVE_TRADING in 1|true|yes) ----
@pytest.mark.parametrize("flag", ["0", "", "no", "false", "2"])
def test_M5_a_live_trading_env_that_is_not_on_refuses_to_start(ee, flag):
    ee.env.set_live_env({"RH_LIVE_ARMED": "1", "LIVE_TRADING": flag})
    eng = ee.engine("live", arm=False)
    with pytest.raises(lr.StartupCheckFailed, match="live_keys"):
        eng.runner.startup()
    assert ee.send.payloads == []


def test_M5b_the_other_keys_are_checked_too(ee):
    ee.env.set_live_env({"LIVE_TRADING": "1"})  # RH_LIVE_ARMED missing
    eng = ee.engine("live", arm=False)
    with pytest.raises(lr.StartupCheckFailed, match="live_keys"):
        eng.runner.startup()
    with pytest.raises(lr.ConfigError, match="i-understand"):
        ee.engine("live", i_understand_this_sends_real_transactions=None)
    with pytest.raises(lr.ConfigError, match="governor-live-trading-config-flag"):
        ee.engine("live", governor_live_trading_config_flag=None)


# ---- m1 / m2 ----
def test_m1_refuse_without_a_key_is_a_clean_config_error(ee):
    with pytest.raises(lr.ConfigError, match="--key-file is required"):
        ee.engine("refuse", key_file=None)


def test_m2_an_ambiguous_send_halts_and_is_visible_in_the_summary(ee):
    eng = ee.live("window")
    ee.send.transport_error = "ReadTimeout"
    run_one(eng, mk_order(1))
    r = eng.runner
    assert r.submitter.halted == "transport_error" and r.stopped and r.stop_reason == "submitter_halted" and r.exit_code == lr.EXIT_FAULT
    j = journal(eng)[-1]
    assert j["outcome"] == "halted" and "transport_error" in j["error"]
    summ = eng.summary()
    assert summ["exit_code"] == lr.EXIT_FAULT and summ["stop_reason"] == "submitter_halted"
    assert [u["state"] for u in summ["unresolved_orders"]] == ["in_flight_at_halt"]


@pytest.mark.xfail(strict=True, reason="m4 (review witness) still reproduces on the SHARED runner/submitter path: LiveRunner._submit computes "
                   "timestampMax before submit(); a stall >= the ttl inside the charge makes _send_raw refuse AFTER the charge -> the "
                   "submitter halts (fail closed, needs a human). Not an engine change: default-path code, left untouched; see the report.")
def test_m4_ttl_stall_must_not_brick_the_submitter(ee):
    eng = ee.live("canary", conditional_ttl_s=2)
    real_reserve, n = eng.runner.governor.reserve, [0]

    def slow_reserve(*a, **k):
        n[0] += 1
        if n[0] >= 2:  # the SUBMITTER's reserve (the runner's own pre-reservation came first and is covered by the pre-charge guard)
            ee.env.clock.advance(2.1)  # e.g. a 2.1 s fsync / GC stall inside the charge step
        return real_reserve(*a, **k)

    eng.runner.governor.reserve = slow_reserve
    run_one(eng, mk_order(1))
    assert eng.runner.submitter.halted is None, f"submitter halted permanently ({eng.runner.submitter.halted}) by a pre-broadcast stall"


# ---- spend cap / rpc budget ----
def test_spend_cap_default_is_1e15_and_is_enforced(ee):
    assert ee.parse("live").max_spend_wei == 10**15 and ee.engine().runner.cfg.max_spend_wei == 10**15
    eng = ee.live("window", max_spend_wei=3 * 10**13)  # one order's worst case: 910_000 gas x 40_000_000 wei = 3.64e13
    run_one(eng, mk_order(1))
    r = eng.runner
    assert r.m.sent == 0 and ee.send.payloads == [] and outcomes(eng)[-1] == "send_refused", outcomes(eng)
    assert r.governor.state.pending_orders == {} and r.ledger.in_flight() == []


def test_rpc_budget_is_enforced_and_counts_the_executors_reads(ee):
    eng = ee.started(max_rpc_calls=30)
    r = eng.runner
    assert r.budget.max_calls == 30
    n = 0
    while not r.stopped and n < 20:
        n += 1
        run_one(eng, mk_order(n, at=r.clock.utc_epoch()))
    assert r.stop_reason == "rpc_budget_exhausted" and r.m.skipped_rpc_budget == 1 and r.budget.calls <= 30
    assert r.budget.calls == len([c for c in ee.node.calls]), "every read of the executor goes through the ONE budget"


# ---- t_send_raw: where the probe sits ----
def test_t_send_raw_is_stamped_after_the_charge_and_before_the_broadcast(ee):
    eng = ee.live("window")
    r = eng.runner
    snap: List[Any] = []
    sub = r.submitter._sub
    real_probe = sub.on_before_send_raw

    def probe(order_id, signed):
        snap.append((len(ee.send.payloads), sub.in_flight is not None, r.ledger.get(order_id) is not None, bool(r.governor.state.pending_orders)))
        real_probe(order_id, signed)
        snap.append(eng._cur["t_send_raw"])

    sub.on_before_send_raw = probe
    t_wire: List[int] = []
    ee.send.on_send = lambda raw: t_wire.append(time.monotonic_ns())
    run_one(eng, mk_order(1))
    assert snap[0] == (0, True, True, True), f"(payloads sent, in_flight booked, ledger entry, Governor reservation) at probe time: {snap[0]}"
    t_probe = snap[1]
    assert isinstance(t_probe, int) and t_wire and 0 <= t_wire[0] - t_probe < 200_000_000, "stamped just before the wire (<200 ms here)"
    seg = eng.summary()["engine"]["timing_ms"]
    assert seg["dequeued_to_send_raw"]["n"] == 1 and seg["order_built_to_dequeued"]["n"] == 1 and seg["log_arrival_to_send_raw"]["n"] == 1


def test_t_send_raw_probe_failure_never_changes_what_is_sent(ee):
    eng = ee.live("window")
    eng.runner.submitter._sub.on_before_send_raw = lambda oid, signed: 1 / 0
    run_one(eng, mk_order(1))
    assert eng.runner.m.sent == 1 and len(ee.send.payloads) == 1


def test_t_send_raw_is_stamped_in_refuse_mode_too(ee):
    eng = ee.started()
    run_one(eng, mk_order(1))
    assert eng.summary()["engine"]["timing_ms"]["dequeued_to_send_raw"]["n"] == 1 and ee.send.payloads == []


def test_timing_distribution_is_flagged_when_degenerate():
    assert E.dist_ms([]) == {"n": 0, "status": "DEGENERATE", "reason": "n=0", "p50": None, "p90": None, "p99": None, "max": None}
    d = E.dist_ms([1.0, 2.0, 3.0])
    assert (d["n"], d["status"], d["reason"], d["p99"], d["max"]) == (3, "DEGENERATE", "n=3 < 20", None, 3.0)
    d = E.dist_ms([float(i) for i in range(1, 51)])
    assert (d["n"], d["status"], d["p50"], d["p90"], d["p99"], d["max"]) == (50, "OK", 25.0, 45.0, None, 50.0)
    d = E.dist_ms([float(i) for i in range(1, 201)])
    assert (d["status"], d["p50"], d["p90"], d["p99"], d["max"]) == ("OK", 100.0, 180.0, 198.0, 200.0)
    d = E.dist_ms([float(i) for i in range(1, 30)] + [-0.5])
    assert d["status"] == "SUSPECT_NEGATIVE" and d["negative"] == 1


def test_record_builds_the_segments_from_the_timestamps(ee):
    eng = ee.started()
    eng._record({"t_log_arrival_ns": 1_000_000_000, "t_order_built": 1_005_000_000}, 1_007_000_000, 1_012_500_000)
    eng._record({"t_log_arrival_ns": None, "t_order_built": 2_000_000_000}, 2_001_000_000, None)  # no log arrival stamp, never sent
    eng._record({}, 3_000_000_000, 3_001_000_000)  # a pipeline path without stamps
    seg = {k: v for k, v in eng._seg.items()}
    assert seg["log_arrival_to_order_built"] == [5.0]
    assert seg["order_built_to_dequeued"] == [2.0, 1.0]
    assert seg["dequeued_to_send_raw"] == [5.5, 1.0] and seg["log_arrival_to_send_raw"] == [12.5]


# ---- T-series ----
def test_T01_an_ambiguous_send_blocks_further_sends_through_the_real_thread(ee):
    eng = ee.live("window")
    r = eng.runner
    n0 = r._nonce
    ee.send.transport_error = "ReadTimeout"
    eng.start_executor()
    feed(eng, mk_order(1))
    assert len(ee.send.payloads) == 1
    ee.send.transport_error = None
    wait_for(lambda: not eng._thread.is_alive(), what="the executor to stop after the halt")
    eng.on_order(mk_order(2), timing())
    assert len(ee.send.payloads) == 1, "a second broadcast happened after an ambiguous send (nonce reuse risk)"
    assert r._nonce == n0 and r.submitter.in_flight is not None and r.submitter.halted and eng.not_accepting_drops == 1


def test_T02_an_unresolved_receipt_stops_sending(ee):
    eng = ee.live("window", auto_receipt=False)
    r = eng.runner
    ee.node.on_receipt_poll = lambda h: ee.env.clock.advance(5.0)  # 7 polls -> 30 s of simulated time
    run_one(eng, mk_order(1))
    assert len(r.unresolved) == 1 and r.unresolved[0]["state"] == "submitted" and outcomes(eng)[-1] == "unresolved"
    ee.node.on_receipt_poll = None
    run_one(eng, mk_order(2, at=r.clock.utc_epoch()))
    assert len(ee.send.payloads) == 1, "the engine kept sending after an unresolved order"
    assert outcomes(eng)[-1] == "in_flight_unresolved" and r.stopped and r.exit_code == lr.EXIT_FAULT


def test_T07_ledger_and_reservation_exist_before_the_broadcast_leaves_the_process(ee):
    eng = ee.live("canary")
    o = mk_order(1)
    snap = []
    ee.send.on_send = lambda raw: snap.append((eng.runner.ledger.get(oid_of(o)) is not None, bool(eng.runner.governor.state.pending_orders),
                                               eng.runner.submitter.in_flight is not None))
    run_one(eng, o)
    assert snap == [(True, True, True)], snap


def test_T08_refuse_mode_never_reaches_the_sequencer(ee):
    eng = ee.started()
    run_one(eng, mk_order(1))
    assert ee.send.payloads == [] and eng.runner.m.would_send == 1 and eng.runner.m.sent == 0 and eng.runner.m.refused_at_send_raw == 1


@pytest.mark.parametrize("kind", ["transport", "revert"])
def test_T10_any_gate_failure_blocks_the_order(ee, kind):
    eng = ee.started()
    if kind == "transport":
        ee.node.call_transport_error = "ReadTimeout"
    else:
        ee.node.call_error = {"code": 3, "message": "execution reverted: DEAD"}
    run_one(eng, mk_order(1))
    assert eng.runner.m.would_send == 0 and eng.runner.m.skipped_dead_at_latest == 1 and ee.send.payloads == []


@pytest.mark.parametrize("ttl", [61, 0, -1])
def test_T11_conditional_ttl_outside_the_runners_range_is_refused(ee, ttl):
    """(The v0 engine's own 1..10 s range is gone with its code: the ttl is live_runner's, (0, DEFAULT_MAX_CONDITIONAL_HORIZON_S = 60].)"""
    with pytest.raises(lr.ConfigError, match="conditional-ttl-s"):
        ee.engine("refuse", conditional_ttl_s=ttl)


def test_T13_a_tripped_governor_does_not_trade_after_a_restart(ee):
    eng = ee.live("canary")
    eng.runner.governor.state.consecutive_failures = 3
    eng.runner.governor._persist_state()
    eng.on_shutdown_begin()
    eng2 = ee.engine("live", first_run=None)
    eng2.runner.startup()
    run_one(eng2, mk_order(1))
    assert eng2.runner.m.sent == 0 and eng2.runner.m.rej_governor["max_consecutive_failures"] == 1 and eng2.runner.stop_reason == "governor_stop"


def test_T14_the_pool_whitelist_applies_to_the_orders_legs(ee):
    from tools.live._live_run_test_support import v3_leg
    pool_c = "0x" + "33" * 20  # fine for the tax gate (zero tax), NOT in the signer's whitelist (POOL_A / POOL_B only)
    cache = tax_cache_at(ee.now)
    for tok in (WETH_ADDR, USDG_ADDR):
        cache["tax_results"][f"{tok.lower()}|V3_POOL|{pool_c}"] = dict(cache["tax_results"][f"{tok.lower()}|V3_POOL|{POOL_A.lower()}"])
    ee.env.tax.write_text(json.dumps(cache))
    eng = ee.started()
    run_one(eng, mk_order(1, plan={"legA": v3_leg(pool_c)}))
    assert eng.runner.m.rej_other["sign_refused"] == 1 and ee.send.payloads == [], (outcomes(eng), dict(eng.runner.m.rej_plan))
    assert "not whitelisted" in journal(eng)[-1]["error"]


def test_T18_a_stale_order_is_dropped_before_any_rpc(ee):
    eng = ee.started(max_order_age_ms=10.0)
    calls0 = len(ee.node.calls)
    run_one(eng, mk_order(1, at=eng.runner.clock.utc_epoch() + 0.0, age_s=0.5))
    assert eng.runner.m.dropped_stale == 1 and len(ee.node.calls) == calls0


def test_T19_a_kill_file_created_after_the_gate_still_stops_the_broadcast(ee):
    eng = ee.live("canary")
    ee.node.call_hook = lambda tx, blk: (ee.env.kill_file.write_text("x"), None)[1]
    run_one(eng, mk_order(1))
    assert ee.send.payloads == [] and eng.runner.m.sent == 0


def test_T24_the_gate_is_pinned_to_the_highest_head_seen_with_one_retry(ee):
    eng = ee.started()
    seen: List[Any] = []
    ee.node.call_hook = lambda tx, blk: (seen.append(blk), None)[1]
    run_one(eng, mk_order(1))
    assert seen == [hex(L2_HEAD)], seen  # pinned, never `latest`
    seen.clear()
    hdr = {"code": -32000, "message": "header not found"}
    calls = [hdr]
    ee.node.call_hook = lambda tx, blk: (seen.append(blk), calls.pop(0) if calls else None)[1]
    run_one(eng, mk_order(2))
    assert seen == [hex(L2_HEAD)] * 2 and eng.runner.m.would_send == 2 and eng.runner.m.header_not_found_retries == 1
    seen.clear()
    ee.node.call_hook = lambda tx, blk: (seen.append(blk), hdr)[1]
    run_one(eng, mk_order(3))
    assert len(seen) == 2 and eng.runner.m.skipped_gate_head_unavailable == 1 and eng.runner.m.would_send == 2


def test_T26_the_min_profit_floor_reaches_the_signer_and_governor_sees_the_gas_that_can_burn(ee, monkeypatch):
    from tools.live.executor_signer import ExecutorSigner
    eng = ee.live("canary")
    kws = []
    orig = ExecutorSigner.sign_execute_arb

    def spy(self, calldata, **kw):
        kws.append(kw)
        return orig(self, calldata, **kw)

    monkeypatch.setattr(ExecutorSigner, "sign_execute_arb", spy)
    seen = []
    real = eng.runner.governor.evaluate
    eng.runner.governor.evaluate = lambda order, oid, **kw: (seen.append(order), real(order, oid, **kw))[1]
    run_one(eng, mk_order(1))
    assert len(kws) == 1 and isinstance(kws[0]["min_profit_floor"], int) and kws[0]["min_profit_floor"] > 0
    assert kws[0]["gas_limit"] * kws[0]["max_fee_per_gas"] == seen[0].gas_estimate_units * seen[0].gas_price_wei


def test_T27_after_the_shutdown_began_no_order_is_taken(ee):
    eng = ee.started()
    eng.start_executor()
    eng.on_shutdown_begin()
    eng.on_order(mk_order(1), timing())
    real_sleep(0.3)
    assert eng.dispatched == 0 and eng.runner.m.orders_seen == 0 and eng.not_accepting_drops == 1
    assert (eng.runner.out_dir / "engine_summary.json").is_file()


def test_T29_startup_refuses_a_balance_below_the_governor_floor(ee):
    ee.node.balance = ee.bnode.balance = 100
    eng = ee.engine()
    with pytest.raises(lr.StartupCheckFailed, match="eoa_balance_above_floor"):
        eng.runner.startup()


def test_T30_a_restart_with_an_unresolved_in_flight_tx_is_refused(ee):
    eng = ee.live("window", auto_receipt=False)
    ee.node.on_receipt_poll = lambda h: ee.env.clock.advance(40.0)  # the receipt wait gives up at once -> unresolved
    run_one(eng, mk_order(1))
    assert eng.runner.m.sent == 1 and eng.runner.unresolved
    eng.on_shutdown_begin()
    ee.node.on_receipt_poll = None
    eng2 = ee.engine("live", stage="window", max_orders=3, first_run=None)
    with pytest.raises(lr.StartupCheckFailed, match="in_flight|halted|unresolved"):
        eng2.runner.startup()


def test_T31_a_restart_after_a_halt_is_refused(ee):
    eng = ee.live("window")
    ee.send.transport_error = "ReadTimeout"
    run_one(eng, mk_order(1))
    assert eng.runner.submitter.halted
    eng.on_shutdown_begin()
    ee.send.transport_error = None
    eng2 = ee.engine("live", stage="window", max_orders=3, first_run=None)
    with pytest.raises(lr.StartupCheckFailed, match="halted"):
        eng2.runner.startup()


# ===================================================================================================================
# the glue: executor loop, error handling, rate limiter, summaries, main()
# ===================================================================================================================
def test_G1_an_unexpected_exception_in_process_order_stops_the_engine_fail_closed(ee):
    """Exactly run()'s handler: internal_error event + fault + stop taking orders (T01-style: never keep going after one)."""
    eng = ee.started()
    r = eng.runner
    n0 = r._nonce

    def boom(*a, **k):
        raise RuntimeError("kaboom")

    r._process_order_limited = boom
    eng.start_executor()
    eng.on_order(mk_order(1), timing())
    wait_for(lambda: eng.dispatched >= 1 and not eng._thread.is_alive(), what="the executor to stop")
    assert r.stopped and r.exit_code == lr.EXIT_FAULT and r.stop_reason == "internal_error:RuntimeError"
    ev = [e for e in read_jsonl(r.out_dir / "runner_events.jsonl") if e["kind"] == "internal_error"]
    assert len(ev) == 1 and "kaboom" in ev[0]["error"]
    eng.on_order(mk_order(2), timing())
    assert eng.dispatched == 1 and eng.not_accepting_drops == 1, "an order was taken after the engine faulted"
    assert r._nonce == n0, "an order that never reached the sequencer must not consume a local nonce"
    assert eng.summary()["engine"]["executor"] == {"alive": False, "crash": None, "session_stop_requests": 0}  # (no session: no signal)


def test_G2_a_crash_of_the_executor_thread_itself_is_recorded_and_fails_closed(ee):
    eng = ee.started()
    eng.mailbox.get = lambda timeout: (_ for _ in ()).throw(MemoryError("out of memory"))
    eng.start_executor()
    wait_for(lambda: not eng._thread.is_alive(), what="the executor to die")
    assert eng.executor_crash and "MemoryError" in eng.executor_crash and eng.runner.stopped and eng.runner.exit_code == lr.EXIT_FAULT
    assert eng._accepting is False
    eng.on_order(mk_order(1), timing())
    assert eng.not_accepting_drops == 1
    assert eng.summary()["engine"]["executor"]["crash"].startswith("MemoryError")


class FastNode(FakeNode):
    """The HTTP part of the fast endpoint: records the limiter's `patient` flag at every call; can answer 429 for a method."""

    def __init__(self, ee: "EE", **kw: Any) -> None:
        super().__init__(**kw)
        self.ee = ee
        self.patient_at: Dict[str, List[bool]] = {}
        self.limiter: Any = None
        self.http_429_for: Optional[str] = None
        self.http_429_hits = 0

    def post(self, payload):
        m = payload["method"]
        if self.limiter is not None:
            self.patient_at.setdefault(m, []).append(self.limiter.patient)
        if self.http_429_for == m:
            self.http_429_hits += 1
            return ls.TransportResult(429, None, None)
        return super().post(payload)


def test_G3_the_hot_path_is_impatient_the_receipt_wait_is_patient(ee):
    """patient=False for the whole order up to the charge (a rate-limited read skips the order: nothing is charged), patient=True while a
    SENT tx's receipt (and the nonce check after it) is awaited, and again afterwards."""
    node = FastNode(ee, estimate=600_000)
    node.auto_receipt = True
    eng = ee.engine("live", node=node, fast=True)  # (canary, first run)
    node.limiter = eng.runner.fast_limiter
    assert node.limiter is not None and node.limiter.burst == 6, "the engine's fast path gets the token bucket"
    eng.runner.startup()
    run_one(eng, mk_order(1))
    p = node.patient_at
    assert eng.runner.m.sent == 1
    for m in ("eth_gasPrice", "eth_call", "eth_blockNumber"):
        assert p[m] and not any(p[m][-1:]), f"{m} must be called impatiently (patient=False): {p[m]}"
    assert p["eth_getTransactionReceipt"] and all(p["eth_getTransactionReceipt"]), "the receipt wait must be patient"
    assert p["eth_getTransactionCount"][-1] is True, "the nonce check after the receipt is patient too"
    assert node.limiter.patient is True


def test_G3b_a_rate_limited_read_skips_the_order_without_retrying(ee):
    node = FastNode(ee, estimate=600_000)
    eng = ee.engine("refuse", node=node, fast=True)
    node.limiter = eng.runner.fast_limiter
    eng.runner.startup()
    node.http_429_for = "eth_gasPrice"
    run_one(eng, mk_order(1, at=eng.runner.clock.utc_epoch()))
    r = eng.runner
    assert r.m.skipped_fast_rate_limited == 1 and r.m.would_send == 0 and not r.stopped and ee.send.payloads == []
    assert node.http_429_hits == 1, "an impatient limiter must not retry the 429 (patient would retry up to 5 times)"
    assert node.limiter.patient is True  # restored for the next order's startup-style reads


def test_G4_the_summary_never_carries_the_fast_endpoint_url(ee):
    node = FastNode(ee, estimate=600_000)
    eng = ee.engine("refuse", node=node, fast=True)
    node.limiter = eng.runner.fast_limiter
    eng.runner.startup()
    run_one(eng, mk_order(1))
    eng.on_shutdown_begin()
    texts = [(eng.runner.out_dir / f).read_text() for f in ("engine_summary.json", "runner_summary.json")]
    for t in texts:
        assert "SK9f3a7c1d5e8b2046a1c3e5f7091b2d4" not in t and "rh-mainnet-123.core.chainstack.com/REDACTED" in t
    assert json.loads(texts[0])["fast_read"]["enabled"] is True


def test_G5_the_executor_refreshes_the_summary_files_while_idle(ee, monkeypatch):
    monkeypatch.setattr(E, "SUMMARY_EVERY_S", 0.0)
    monkeypatch.setattr(E, "IDLE_TICK_S", 0.01)
    eng = ee.started()
    eng.start_executor()
    assert not (eng.runner.out_dir / "engine_summary.json").exists()
    feed(eng, mk_order(1))
    wait_for(lambda: (eng.runner.out_dir / "engine_summary.json").is_file() and (eng.runner.out_dir / "runner_summary.json").is_file(),
             what="the idle summary")
    assert json.loads((eng.runner.out_dir / "engine_summary.json").read_text())["orders_seen"] == 1


def test_G6_the_executor_honours_the_kill_file_and_max_runtime(ee, monkeypatch):
    monkeypatch.setattr(E, "IDLE_TICK_S", 0.01)
    eng = ee.started()
    eng.start_executor()
    ee.env.kill_file.write_text("x")
    wait_for(lambda: not eng._thread.is_alive(), what="the executor to see the kill file")
    assert eng.runner.stop_reason == "kill_file_present"
    ee.env.kill_file.unlink()
    eng2 = ee.started(max_runtime_s=1.0, out_dir=ee.tmp / "o2")
    eng2.start_executor()
    ee.env.clock.advance(2.0)
    wait_for(lambda: not eng2._thread.is_alive(), what="the executor to see --max-runtime-s")
    assert eng2.runner.stop_reason == "max_runtime_reached"


def test_G7_the_default_out_dir_is_the_shadow_output_dir_and_eth_usd_is_required(ee):
    eng = ee.engine()
    assert eng.runner.out_dir == ee.env.out and eng.args.out_dir == ee.env.out
    eng2 = ee.engine(out_dir=ee.tmp / "elsewhere")
    assert eng2.runner.out_dir == ee.tmp / "elsewhere"
    with pytest.raises(lr.ConfigError, match="ETH/USD"):
        ee.engine(eth_usd=None, out_dir=ee.tmp / "o3")
    for mode in ("simulate", "dry_sign"):
        with pytest.raises(lr.ConfigError, match="the engine runs --mode refuse or --mode live"):
            ee.engine(mode, out_dir=ee.tmp / ("o_" + mode))


def _main_with_fakes(ee, monkeypatch, argv, run_session):
    real = E.Engine

    def factory(args):
        eng = real(args, clock=ee.env.clock, read_transport=ee.node, send_transport=ee.send, balance_transport=ee.bnode)
        ee.engines.append(eng)
        return eng

    monkeypatch.setattr(E, "Engine", factory)
    monkeypatch.setattr(E, "run_session", run_session)
    return E.main(argv)


def test_G8_startup_failure_exits_3_and_never_starts_the_shadow_session(ee, monkeypatch, capsys):
    started: List[int] = []
    ee.node.chain_id = 1  # not the RH chain: startup() refuses
    code = _main_with_fakes(ee, monkeypatch, ee.argv("refuse"), lambda args, hooks: started.append(1) or 0)
    assert code == lr.EXIT_STARTUP and started == [], "the shadow session must not start when the executor's startup failed"
    err = capsys.readouterr().err
    assert "startup check failed" in err and "chain_id" in err
    assert (ee.env.out / "runner_summary.json").is_file()
    assert any(e["kind"] == "startup_failed" for e in read_jsonl(ee.env.out / "runner_events.jsonl"))
    assert json.loads((ee.env.out / "runner_summary.json").read_text())["stop_reason"].startswith("startup_check_failed")


def test_G8b_a_config_error_exits_2_before_anything_starts(ee, monkeypatch, capsys):
    started: List[int] = []
    code = _main_with_fakes(ee, monkeypatch, ee.argv("refuse", conditional_ttl_s=61), lambda args, hooks: started.append(1) or 0)
    assert code == lr.EXIT_CONFIG and started == [] and "config error" in capsys.readouterr().err


def test_G9_main_runs_the_session_with_the_engine_hooks(ee, monkeypatch, capsys):
    seen: Dict[str, Any] = {}

    def fake_session(args, hooks):
        seen["hooks"] = hooks
        assert hooks.on_order and hooks.on_started and hooks.on_shutdown_begin and hooks.extra_summary
        hooks.on_started(FakePipe(), None)
        hooks.on_order(mk_order(1), timing())
        wait_for(lambda: ee.engines[-1].dispatched >= 1 and ee.engines[-1]._cur is None, what="the executor")
        hooks.on_shutdown_begin()
        seen["summary"] = hooks.extra_summary()
        return 0

    code = _main_with_fakes(ee, monkeypatch, ee.argv("refuse"), fake_session)
    assert code == 0
    assert seen["summary"]["engine"]["mailbox"]["dispatched"] == 1 and seen["summary"]["would_send"] == 1
    assert "[engine] exit 0" in capsys.readouterr().out


def test_G9b_a_runner_fault_turns_a_clean_shadow_exit_into_the_fault_exit_code(ee, monkeypatch):
    def fake_session(args, hooks):
        eng = ee.engines[-1]
        eng.runner._process_order_limited = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
        hooks.on_started(FakePipe(), None)
        hooks.on_order(mk_order(1), timing())
        wait_for(lambda: eng.runner.stopped, what="the runner to fault")
        hooks.on_shutdown_begin()
        return 0

    assert _main_with_fakes(ee, monkeypatch, ee.argv("refuse"), fake_session) == lr.EXIT_FAULT


def test_G10_finish_writes_the_runner_summary_and_closes_everything(ee):
    eng = ee.started()
    run_one(eng, mk_order(1))
    assert not (eng.runner.out_dir / "runner_summary.json").exists()
    eng.on_shutdown_begin()
    s = json.loads((eng.runner.out_dir / "runner_summary.json").read_text())
    assert s["orders_seen"] == 1 and s["engine_options"]["nonce_local"] is not None and s["stop_reason"] == "shutdown"
    assert eng.runner._balance_cache._stop.is_set() and eng.runner.submitter._sub._lock_fd == -1, "state lock released at finish()"


# ===================================================================================================================
# additions: the order dict the runner sees, the head wait, refuse with every other key turned, the pipeline's on_order guard,
# the per-order kill file, the hot-path I/O inventory
# ===================================================================================================================
def test_1e_the_runner_is_handed_exactly_the_jsonl_dict(ee):
    """The engine's timing key never reaches LiveRunner: process_order() gets the writer's dict, byte for byte."""
    eng = ee.started()
    got: List[Dict[str, Any]] = []
    real = eng.runner.process_order
    eng.runner.process_order = lambda d, **kw: (got.append(json.loads(json.dumps(d))), real(d, **kw))[1]
    o = mk_order(1)
    eng.start_executor()
    feed(eng, o)
    assert got == [json.loads(o.to_json_line())] and "_engine_timing" not in got[0]


def test_2f_a_provider_below_N_does_not_end_the_head_wait(ee):
    """The RPC head lags N by 3, the provider lags too (N - 1): the wait runs (RPC polls) and the order is skipped_head_lag."""
    ee.node.block = L2_HEAD - 3
    r = provider_runner(ee, lambda: L2_HEAD - 1, max_head_wait_ms=200, head_poll_ms=50)
    n0 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(1)))
    assert r.m.skipped_head_lag == 1 and r.m.would_send == 0 and head_calls(ee.node) - n0 >= 2, "the head wait must poll the RPC"


def test_6b_refuse_never_broadcasts_even_with_every_other_key_turned(ee):
    """The refuse mode's only guard once RH_LIVE_ARMED, LIVE_TRADING, the CLI flag and the Governor flag are all on: the mode itself."""
    ee.env.set_live_env()  # RH_LIVE_ARMED=1, LIVE_TRADING=1 in the process environment (the engine reads os.environ)
    eng = ee.started("refuse", i_understand_this_sends_real_transactions=True, governor_live_trading_config_flag=True)
    assert eng.runner.submitter._sub._refusal_reasons() == ["mode is 'refuse', not 'live'"], eng.runner.submitter._sub._refusal_reasons()
    run_one(eng, mk_order(1))
    r = eng.runner
    assert r.m.would_send == 1 and r.m.refused_at_send_raw == 1 and r.m.sent == 0 and ee.send.payloads == []
    assert "mode is 'refuse'" in journal(eng)[-1]["reason"]


def test_pipeline_survives_an_exception_of_on_order(ee):
    """The shadow pipeline wraps on_order: an exception of the engine's callback costs one counter, never the pipeline."""
    rig = PipelineRig(ee)
    eng = ee.started("refuse")
    rig.sink = lambda o, t: (_ for _ in ()).throw(RuntimeError("engine callback bug"))
    orders = rig.signal()
    assert len(orders) == 1, "the order must still be produced (and written) by the pipeline"
    assert rig.pipeline.stats.on_order_errors == 1
    assert (ee.tmp / "pipe" / "shadow_orders.jsonl").read_text().count("\n") == 1


def test_X37_the_per_order_kill_file_check_stops_before_any_rpc(ee):
    eng = ee.started()
    ee.env.kill_file.write_text("x")
    calls0 = len(ee.node.calls)
    run_one(eng, mk_order(1))
    r = eng.runner
    assert outcomes(eng)[-1] == "kill_file" and r.stopped and r.stop_reason == "kill_file_present"
    assert len(ee.node.calls) == calls0 and ee.send.payloads == []


def test_hot_path_io_inventory(ee, monkeypatch, capsys):
    """Inventory of what the engine's hot path does BEFORE the broadcast leaves the process (live, window stage): RPCs by method, fsyncs,
    file opens, measured on the real code with fakes. The numbers are printed (-s); the assertions pin the RPC set the change is about."""
    import builtins
    eng = ee.live("window")
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    r = eng.runner
    rows = []
    for k in (1, 2):
        marks: Dict[str, Any] = {}
        fsyncs: List[float] = []
        opens: List[str] = []
        real_fsync, real_open = os.fsync, builtins.open

        def cnt_fsync(fd, _f=fsyncs, _r=real_fsync):
            _f.append(time.perf_counter())
            return _r(fd)

        def cnt_open(file, mode="r", *a, _o=opens, _r=real_open, **kw):
            _o.append(os.path.basename(str(file)))
            return _r(file, mode, *a, **kw)

        n_rpc, n_bal = len(ee.node.calls), len(ee.bnode.calls)
        monkeypatch.setattr(os, "fsync", cnt_fsync)
        monkeypatch.setattr(builtins, "open", cnt_open)
        ee.send.on_send = lambda raw, _m=marks, _f=fsyncs, _o=opens, _nb=n_bal: _m.update(
            fsync=len(_f), opens=len(_o), bal=len(ee.bnode.calls) - _nb,
            rpc=[c["method"] + (":" + str(c["params"][1]) if c["method"] == "eth_getTransactionCount" else "") for c in ee.node.calls[n_rpc:]])
        run_one(eng, mk_order(k, at=r.clock.utc_epoch()))
        monkeypatch.undo()
        assert r.m.sent == k and "rpc" in marks, "precondition: the order must have been sent"
        rows.append((k, marks["rpc"], marks["fsync"], marks["opens"], marks["bal"]))
        ee.env.set_live_env()
        ee.env.patch_time()
    with capsys.disabled():
        print("\n=== engine hot path before the broadcast (live, fast path, head from the pipeline, local nonce, cached balance) ===")
        for k, rpc, fs, op, nb in rows:
            print(f"order {k}: RPCs before send = {len(rpc)} {rpc}; fsyncs before send = {fs}; file opens before send = {op}; "
                  f"balance-cache transport calls before the send = {nb}")
    allowed = {"eth_gasPrice", "eth_call", "eth_blockNumber"}
    for k, rpc, fs, op, nb in rows:
        assert set(m.split(":")[0] for m in rpc) <= allowed, f"order {k}: unexpected RPC before the send: {rpc}"
        assert not any(m.startswith(("eth_getBalance", "eth_getTransactionCount")) for m in rpc), "no balance / nonce read per order"
        assert rpc.count("eth_call") == 1, "the final gate is ONE eth_call (kept)"
        assert nb == 0, "the cache's transport is not used on the way to the send (the post-receipt refresh comes after it)"
    assert rows[1][1].count("eth_gasPrice") == 0, "the second order within 2 s uses the cached gas price"


# ===================================================================================================================
# review round (after the first commit): head-provider plausibility, guard / nonce / finish robustness, main() pre-checks
# ===================================================================================================================
def test_2g_the_first_order_anchors_through_one_head_rpc_then_the_provider_answers(ee):
    """No RPC-confirmed head yet (or older than 30 s): the provider is not even asked, one head read through the RPC re-anchors."""
    asked: List[int] = []
    prov = {"v": L2_HEAD + 1}
    r = provider_runner(ee, lambda: (asked.append(1), prov["v"])[1], anchored=False)
    n0 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(1)))  # quote block N = L2_HEAD
    assert asked == [] and head_calls(ee.node) - n0 == 2 and r._rpc_head_seen[0] == L2_HEAD, "first order: RPC (runner's read + submitter's)"
    n1 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(2, detected_at_block=L2_HEAD + 1)))  # a newer quote block: the head is asked again
    assert asked and head_calls(ee.node) - n1 == 1 and r.m.head_provider_used == 1, "second order: the provider answers (anchor fresh)"
    ee.env.clock.advance(31.0)
    asked.clear()
    ee.node.block, prov["v"] = L2_HEAD + 2, L2_HEAD + 2
    n2 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(3, at=r.clock.utc_epoch(), detected_at_block=L2_HEAD + 2)))
    assert asked == [] and head_calls(ee.node) - n2 == 2 and r.m.would_send == 3, "anchor older than 30 s: back to the RPC (which re-anchors)"


def test_2h_a_provider_head_far_ahead_of_the_rpc_head_is_not_trusted(ee):
    r = provider_runner(ee, lambda: 0)
    head = {"v": L2_HEAD + 100}
    r.head_provider = lambda: head["v"]
    assert r._provider_head() == L2_HEAD + 100 and r._max_head == L2_HEAD + 100, "exactly the allowed lead (100 blocks) is trusted"
    head["v"] = L2_HEAD + 101
    assert r._provider_head() is None and r.m.head_provider_rejected == 1, "one block more is not"
    assert r._max_head == L2_HEAD + 100, "a rejected head must not enter the highest-head-seen"
    ee.env.clock.advance(10.0)  # the chain may have grown by up to 10 blocks / s since the anchor: +100
    head["v"] = L2_HEAD + 200
    assert r._provider_head() == L2_HEAD + 200
    head["v"] = L2_HEAD + 201
    assert r._provider_head() is None and r.m.head_provider_rejected == 2


def test_2i_provider_heads_never_move_the_anchor_only_rpc_reads_do(ee):
    r = provider_runner(ee, lambda: 0)
    head = {"v": L2_HEAD + 90}
    r.head_provider = lambda: head["v"]
    assert r._provider_head() == L2_HEAD + 90
    head["v"] = L2_HEAD + 180  # 90 ahead of the previous provider head, 180 ahead of the RPC-confirmed one
    assert r._provider_head() is None, "the provider must not be judged against its own earlier answer"
    assert r._rpc_head_seen[0] == L2_HEAD
    r._note_head(L2_HEAD + 120)  # an RPC-sourced head (a head read / the submitter's) re-anchors
    assert r._rpc_head_seen[0] == L2_HEAD + 120 and r._provider_head() == L2_HEAD + 180


def test_2j_an_implausible_provider_head_in_an_order_falls_back_to_the_rpc(ee):
    r = provider_runner(ee, lambda: L2_HEAD + 5000)
    n0 = head_calls(ee.node)
    r.process_order(order_dict(mk_order(1)))
    assert r.m.head_provider_rejected >= 1 and r.m.head_provider_used == 0 and r._max_head == L2_HEAD
    assert head_calls(ee.node) - n0 == 2 and r.m.would_send == 1
    assert r.summary()["engine_options"]["head_provider"]["rejected_implausible"] >= 1


def test_3k_the_balance_cache_constants_are_10s_and_30s(ee):
    assert (lr.BALANCE_REFRESH_S, lr.BALANCE_MAX_AGE_S, lr.BALANCE_REFRESH_MAX_PER_HOUR) == (10.0, 30.0, 720)
    assert (lr.PROVIDER_MAX_LEAD_BLOCKS, lr.PROVIDER_ANCHOR_MAX_AGE_S) == (100, 30.0)
    bc = lr.BalanceCache(ls.Reader(ee.bnode), ee.env.signer_address)
    assert (bc.refresh_interval_s, bc.stale_ttl_s, bc.max_per_hour) == (10.0, 30.0, 720)
    c = ee.engine().runner._balance_cache
    assert (c.refresh_interval_s, c.stale_ttl_s, c.max_per_hour) == (10.0, 30.0, 720)


def nonce_script(eng: E.Engine, script: List[Any]) -> List[float]:
    """The post-receipt `latest` nonce reads answer from `script` in order (the last entry repeats): an int OFFSET from the local nonce (-1: a node
    that has not seen our block yet), None = the real answer, an Exception = a failing read. Returns the list of read times (simulated clock)."""
    r = eng.runner
    real = r.chain.reader.call
    times: List[float] = []

    def call(method, params=None):
        if method == "eth_getTransactionCount" and params and params[1] == "latest":
            times.append(r.clock.monotonic())
            step = script[min(len(times), len(script)) - 1]
            if isinstance(step, Exception):
                raise step
            if step is not None:
                return hex(r._nonce + step)
        return real(method, params)

    r.chain.reader.call = call
    return times


def test_4k_a_chain_BEHIND_the_local_nonce_halts_only_if_it_stays_behind_for_3_seconds(ee):
    eng = ee.live("window")
    r = eng.runner
    times = nonce_script(eng, [-1])  # forever one behind
    run_one(eng, mk_order(1))
    assert r.submitter.halted and r.submitter.halted.startswith("nonce_mismatch") and "< local" in r.submitter.halted and "still behind" in r.submitter.halted
    assert r.stopped and r.m.nonce_halts == 1 and r.m.nonce_checks_ok == 0 and r.m.nonce_check_retries == len(times) - 1
    assert 10 <= len(times) <= 12 and 2.7 <= times[-1] - times[0] <= 3.4, (len(times), times[-1] - times[0])
    gaps = [round(b - a, 2) for a, b in zip(times, times[1:])]
    assert all(abs(g - 0.3) < 0.021 for g in gaps[:-1]), f"re-read every 300 ms: {gaps}"


def test_4n_a_node_that_catches_up_inside_the_window_passes(ee):
    eng = ee.live("window")
    r = eng.runner
    times = nonce_script(eng, [-1, -1, -1, None])  # three reads behind, the fourth right
    run_one(eng, mk_order(1))
    assert r.submitter.halted is None and not r.stopped and r.m.nonce_halts == 0
    assert (r.m.nonce_checks_ok, r.m.nonce_check_retries) == (1, 3) and len(times) == 4 and 0.85 <= times[-1] - times[0] <= 1.0
    run_one(eng, mk_order(2))  # and the engine goes on trading
    assert r.m.sent == 2 and r.m.nonce_checks_ok == 2


def test_4o_a_count_above_the_local_nonce_halts_at_once_even_in_the_middle_of_a_retry(ee):
    eng = ee.live("window")
    r = eng.runner
    times = nonce_script(eng, [-1, -1, +1])  # behind, behind, then somebody else's tx shows up
    run_one(eng, mk_order(1))
    assert len(times) == 3 and r.m.nonce_check_retries == 2 and r.submitter.halted and "> local" in r.submitter.halted
    assert times[-1] - times[0] < 0.7, "halted at the read that showed the foreign tx, did not wait out the window"


@pytest.mark.parametrize("script,reads", [
    ([ls.RpcError("boom", kind="transport"), ls.RpcError("http 502", kind="http"), None], 3),
    ([fast_read.FastRateLimited("429"), -1, None], 3),
    ([OSError("timeout"), None], 2),
])
def test_4p_failed_reads_inside_the_window_are_retried(ee, script, reads):
    eng = ee.live("window")
    r = eng.runner
    times = nonce_script(eng, script)
    run_one(eng, mk_order(1))
    assert len(times) == reads and r.submitter.halted is None and r.m.nonce_checks_ok == 1 and r.m.nonce_check_retries == reads - 1


def test_4q_the_retry_window_ends_at_3_seconds_even_when_every_read_is_slow(ee):
    """A read that itself takes 1.2 s (a slow public RPC): the window is on the clock, not a count of attempts."""
    eng = ee.live("window")
    r = eng.runner
    real = r.chain.reader.call
    times: List[float] = []

    def slow(method, params=None):
        if method == "eth_getTransactionCount" and params and params[1] == "latest":
            times.append(r.clock.monotonic())
            ee.env.clock.advance(1.2)
            raise ls.RpcError("slow", kind="transport")
        return real(method, params)

    r.chain.reader.call = slow
    run_one(eng, mk_order(1))
    assert r.submitter.halted and r.submitter.halted.startswith("nonce_check_failed") and 3 <= len(times) <= 4
    assert times[-1] - times[0] < 4.5


def test_4l_with_a_local_nonce_the_pre_charge_BLOCK_margin_is_rechecked(ee):
    """The submitter's own head read finds the chain 12 blocks further (plan slack 25, minimum margin 15 -> 13 left): skipped before the charge."""
    eng = ee.started()
    r = eng.runner
    real_post = ee.node.post

    def post(payload):
        if payload["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
            ee.node.block += 12
        return real_post(payload)

    ee.node.post = post
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    j = journal(eng)[-1]
    assert j["outcome"] == "skipped_window_margin" and j["stage"] == "before_charge" and j["block_margin"] == 13, j
    assert r.m.skipped_window_margin == 1 and ee.send.payloads == [] and r.submitter.in_flight is None


def test_4m_the_halt_is_set_before_its_event_and_a_failing_event_write_cannot_undo_it(ee):
    eng = ee.live("window")
    r = eng.runner
    real_event = r._event

    def event(kind, **kw):
        if kind == "nonce_halt":
            raise OSError("disk full")
        return real_event(kind, **kw)

    r._event = event
    ee.node.on_receipt_poll = lambda h: setattr(ee.node, "nonce", ee.node.nonce + 3)
    run_one(eng, mk_order(1))
    assert r.submitter.halted and r.submitter.halted.startswith("nonce_mismatch"), "the halt must not depend on the event write"
    assert json.loads(Path(r.submitter.state_path).read_text())["halted"].startswith("nonce_mismatch"), "... and is persisted"
    assert r.stopped and r.stop_reason == "nonce_mismatch_halt" and r.exit_code == lr.EXIT_FAULT


def test_G11_finish_survives_a_failing_balance_cache_close(ee):
    eng = ee.started()
    run_one(eng, mk_order(1))
    eng.runner._balance_cache.close = lambda: (_ for _ in ()).throw(OSError("transport close failed"))
    eng.on_shutdown_begin()
    assert (eng.runner.out_dir / "runner_summary.json").is_file() and eng.runner.submitter._sub._lock_fd == -1, "summary written, state lock released"


def test_G12_the_returned_summary_is_scrubbed_like_the_file(ee):
    eng = ee.engine("refuse", fast=True, node=FastNode(ee, estimate=600_000))
    eng.executor_crash = "ConnectError: " + FAST_URL
    s = eng.summary()
    assert "SK9f3a7c1d5e8b2046a1c3e5f7091b2d4" not in json.dumps(s) and "REDACTED" in s["engine"]["executor"]["crash"]
    assert "SK9f3a7c1d5e8b2046a1c3e5f7091b2d4" not in (eng.runner.out_dir / "engine_summary.json").read_text()


def test_G13_main_checks_the_shadow_inputs_before_anything_is_created(ee, monkeypatch, capsys):
    built: List[int] = []
    real = E.Engine
    monkeypatch.setattr(E, "Engine", lambda args: built.append(1) or real(args))
    argv = ee.argv("live", registry_file=ee.tmp / "no_such_registry.json")
    code = E.main(argv)
    assert code == lr.EXIT_CONFIG and built == [] and "not found" in capsys.readouterr().err
    assert not (ee.tmp / "markers_state").exists() and not (ee.tmp / "state").exists(), "a first-run marker / state dir was created for a session that cannot start"


def test_G14_main_finishes_the_runner_even_when_run_session_exits(ee, monkeypatch):
    def fake_session(args, hooks):
        hooks.on_started(FakePipe(), None)
        raise SystemExit(2)  # e.g. an argparse error / sys.exit deep inside the shadow runner; the hook was never called

    with pytest.raises(SystemExit):
        _main_with_fakes(ee, monkeypatch, ee.argv("refuse"), fake_session)
    assert (ee.env.out / "runner_summary.json").is_file() and not ee.engines[-1]._thread.is_alive()


def test_7e_the_shutdown_wait_follows_a_long_receipt_timeout(ee):
    assert ee.engine().runner.cfg.receipt_timeout_s == 30.0 and ee.engine(out_dir=ee.tmp / "o2")._shutdown_wait_s() == 35.0
    assert ee.engine(receipt_timeout_s=60, out_dir=ee.tmp / "o3")._shutdown_wait_s() == 65.0


# ===================================================================================================================
# coordinator round 2: the balance cache is hard-capped per hour (public RPC), the runner stopping ends the whole process
# ===================================================================================================================
def test_3l_the_cache_reads_at_most_max_per_hour_in_any_rolling_hour():
    node = FakeNode()
    clock = ls.SimClock(1000.0, NOW)
    bc = lr.BalanceCache(ls.Reader(node), "0x" + "11" * 20, max_per_hour=5, clock=clock)
    for _ in range(5):
        assert bc.refresh() == 10**16
        clock.advance(10.0)  # t = 50 after the loop
    assert len(node.calls) == 5
    node.balance = 123
    assert bc.refresh() is None and bc.refresh_capped == 1 and len(node.calls) == 5, "over the cap nothing is read"
    assert bc.get_balance() == 10**16 and bc.age_s() == 10.0, "value and timestamp are untouched by a capped refresh"
    clock.advance(25.0)  # last good read is now 35 s old: unknown -> fail closed
    assert bc.get_balance() is None and bc.refresh() is None and bc.refresh_capped == 2
    clock.advance(3599.5 - 75.0)  # t = 3599.5: the first attempt (t=0) is still inside the hour -> still capped
    assert bc.refresh() is None and bc.refresh_capped == 3
    clock.advance(0.5)  # t = 3600.0 -> the t=0 attempt is out of the window, one slot is free again
    assert bc.refresh() == 123 and len(node.calls) == 6
    assert bc.refresh() is None and bc.refresh_capped == 4, "only ONE slot came free"
    st = bc.stats()
    assert (st["max_per_hour"], st["refresh_capped"], st["attempts_last_hour"]) == (5, 4, 5)


def test_3m_failed_attempts_count_against_the_cap_too():
    class Down:
        n = 0

        def post(self, payload):
            Down.n += 1
            return ls.TransportResult(None, None, "ConnectError")

    bc = lr.BalanceCache(ls.Reader(Down()), "0x" + "11" * 20, max_per_hour=3, clock=ls.SimClock(1000.0, NOW))
    for _ in range(6):
        assert bc.refresh() is None
    assert Down.n == 3 and bc.refresh_failed == 3 and bc.refresh_capped == 3, "a failing endpoint is not hammered either"


def test_3n_the_background_poller_honours_the_cap():
    node = FakeNode()
    bc = lr.BalanceCache(ls.Reader(node), "0x" + "11" * 20, refresh_interval_s=0.01, max_per_hour=3)
    bc.start()
    wait_for(lambda: bc.refresh_capped >= 3, what="the poller to hit the cap")
    bc.close()
    assert len(node.calls) == 3 and bc.refresh_ok == 3


def test_3o_the_engine_passes_the_cap_through_and_an_exhausted_cap_fails_closed(ee):
    eng = ee.started(balance_refresh_max_per_hour=3)  # the priming read at startup is attempt 1
    r = eng.runner
    cache = r._balance_cache
    assert cache.max_per_hour == 3 and r.cfg.balance_refresh_max_per_hour == 3
    assert cache.refresh() == 10**16 and cache.refresh() == 10**16 and cache.refresh() is None and cache.refresh_capped == 1
    ee.env.clock.advance(31.0)  # no read is possible any more: the cache ages out
    run_one(eng, mk_order(1, at=r.clock.utc_epoch()))
    assert r.m.skipped_balance_stale == 1 and r.m.would_send == 0 and r.m.rej_governor["eoa_balance_floor"] == 1 and r.stopped
    assert r.summary()["engine_options"]["balance_cache"]["refresh_capped"] >= 1


def test_3p_the_cap_option_defaults_to_720_validates_and_is_engine_only(ee):
    assert ee.parse("refuse").balance_refresh_max_per_hour == 720 == lr.BALANCE_REFRESH_MAX_PER_HOUR
    assert ee.engine().runner._balance_cache.max_per_hour == 720
    assert ee.engine(balance_refresh_max_per_hour=9, out_dir=ee.tmp / "o9").runner._balance_cache.max_per_hour == 9
    for bad in (0, -5):
        with pytest.raises(lr.ConfigError, match="balance-refresh-max-per-hour"):
            ee.engine(balance_refresh_max_per_hour=bad, out_dir=ee.tmp / f"o{bad}")
    assert "balance_refresh_max_per_hour" not in vars(lr.build_arg_parser().parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z"]))


def test_3q_the_per_hour_budget_covers_the_polling_with_room_for_receipts():
    """10 s polling = 360 reads / hour: a default of 720 leaves 360 for the post-receipt refreshes (one per settled order)."""
    assert 3600 / lr.BALANCE_REFRESH_S == 360 and lr.BALANCE_REFRESH_MAX_PER_HOUR - 3600 / lr.BALANCE_REFRESH_S == 360


class SigRecorder:
    """Replaces the process's SIGTERM handler (the shadow's, in a real run) and records every call: (is it the main thread?)."""

    def __init__(self) -> None:
        self.calls: List[bool] = []
        self.got = threading.Event()

    def __call__(self, signum, frame) -> None:
        self.calls.append(threading.current_thread() is threading.main_thread())
        self.got.set()


@pytest.fixture
def sigterm():
    import signal
    rec = SigRecorder()
    old = signal.signal(signal.SIGTERM, rec)
    yield rec
    signal.signal(signal.SIGTERM, old)


def pump_signals(rec: SigRecorder, timeout: float = 5.0) -> bool:
    """Python-level signal handlers run on the main thread between bytecodes: keep the main thread busy until it ran."""
    t0 = time.perf_counter()
    while not rec.got.is_set() and time.perf_counter() - t0 < timeout:
        real_sleep(0.005)
    return rec.got.is_set()


def test_S1_a_runner_that_stops_by_itself_asks_the_shadow_session_to_shut_down(ee, sigterm):
    """--max-orders used up -> the engine sends the process the SIGTERM the shadow's own handler listens to, to the MAIN thread."""
    eng = ee.live("window", max_orders=1)
    eng.on_started(FakePipe(), object())  # a (dummy) event loop: a shadow session is running
    eng.on_order(mk_order(1), timing())
    assert pump_signals(sigterm), "no shutdown was requested after the runner stopped"
    wait_for(lambda: not eng._thread.is_alive())
    assert sigterm.calls == [True], "exactly ONE SIGTERM, handled on the main thread (a second one would make the shadow exit non-gracefully)"
    assert eng.runner.stop_reason == "max_orders_reached" and eng.runner.exit_code == lr.EXIT_OK and eng.session_stop_requests == 1
    assert eng.summary()["engine"]["executor"]["session_stop_requests"] == 1


@pytest.mark.parametrize("how", ["governor_stop", "nonce_halt", "internal_error", "kill_file"])
def test_S2_every_way_the_runner_can_stop_ends_the_process_with_the_right_exit_code(ee, sigterm, how):
    """Governor stop -> 4 (live_runner has no non-zero scenario for it), halt / internal error -> 4 (fault), kill file -> 0 (operator action)."""
    if how == "governor_stop":
        eng = ee.started()
        ee.env.clock.advance(31.0)  # balance cache aged out: Governor EOA_BALANCE_UNKNOWN -> stop
        order = mk_order(1, at=eng.runner.clock.utc_epoch())
        want_code, want_reason = lr.EXIT_FAULT, "governor_stop"
    elif how == "nonce_halt":
        eng = ee.live("window")
        ee.node.on_receipt_poll = lambda h: setattr(ee.node, "nonce", ee.node.nonce + 2)
        order, want_code, want_reason = mk_order(1), lr.EXIT_FAULT, "nonce_mismatch_halt"
    elif how == "internal_error":
        eng = ee.started()
        eng.runner._process_order_limited = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        order, want_code, want_reason = mk_order(1), lr.EXIT_FAULT, "internal_error:RuntimeError"
    else:
        eng = ee.started()
        order, want_code, want_reason = mk_order(1), lr.EXIT_OK, "kill_file_present"
        ee.env.kill_file.write_text("x")
    eng.on_started(FakePipe(), object())
    eng.on_order(order, timing())
    assert pump_signals(sigterm)
    wait_for(lambda: not eng._thread.is_alive())
    r = eng.runner
    assert (r.stop_reason, r.exit_code) == (want_reason, want_code) and sigterm.calls == [True]
    assert r.summary()["exit_code"] == want_code, "the summary says what the process will exit with"


def test_S3_no_signal_without_a_running_shadow_session_or_without_its_handler(ee, sigterm):
    import signal
    eng = ee.live("window", max_orders=1)
    eng.on_started(FakePipe(), None)  # no event loop: standalone / tests
    eng.on_order(mk_order(1), timing())
    wait_for(lambda: not eng._thread.is_alive())
    real_sleep(0.1)
    assert sigterm.calls == [] and eng.session_stop_requests == 0
    # a loop but NO handler of the shadow's (SIG_IGN here: if the guard were missing the signal would still be harmless in this test)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    eng2 = ee.started(out_dir=ee.tmp / "o2")
    eng2.on_started(FakePipe(), object())
    ee.env.kill_file.write_text("x")  # the idle executor sees it and the runner stops
    wait_for(lambda: not eng2._thread.is_alive())
    assert eng2.runner.stopped and eng2.session_stop_requests == 0, "a SIGTERM must never be sent when the shadow's handler is not installed"


def test_S4_an_engine_shutdown_in_progress_never_triggers_a_second_signal(ee, sigterm):
    """The shadow's handler calls on_shutdown_begin on the first SIGTERM; the executor then ends because of THAT, not by itself: a SIGTERM now
    would be the second one and make the shadow exit non-gracefully."""
    eng = ee.live("window", max_orders=1, auto_receipt=False)
    gate = ReceiptGate(ee.node)
    eng.on_started(FakePipe(), object())
    eng.on_order(mk_order(1), timing())
    assert gate.in_wait.wait(10)
    t = start_shutdown(eng)
    real_sleep(0.2)
    gate.release.set()  # the receipt arrives; --max-orders is used up while the shutdown waits
    t.join(10)
    assert not t.is_alive() and eng.runner.m.sent == 1
    real_sleep(0.1)
    assert sigterm.calls == [] and eng.session_stop_requests == 0


def test_S5_the_session_stop_is_requested_once(ee, sigterm):
    eng = ee.started()
    eng.on_started(FakePipe(), object())
    eng.runner.request_stop("x")
    assert eng._request_session_stop() is True and eng._request_session_stop() is False
    assert pump_signals(sigterm) and sigterm.calls == [True]


def test_S6_main_exits_with_the_runners_code_after_the_runner_ended_the_session(ee, monkeypatch):
    """The shadow session returns 0 after the graceful shutdown the engine asked for; main() must still exit non-zero for a Governor stop."""
    def fake_session(args, hooks):
        eng = ee.engines[-1]
        ee.env.clock.advance(31.0)
        hooks.on_started(FakePipe(), None)
        hooks.on_order(mk_order(1, at=eng.runner.clock.utc_epoch()), timing())
        wait_for(lambda: eng.runner.stopped and not eng._thread.is_alive())
        hooks.on_shutdown_begin()  # what the shadow's SIGTERM handler would do
        return 0

    assert _main_with_fakes(ee, monkeypatch, ee.argv("refuse"), fake_session) == lr.EXIT_FAULT


# ===================================================================================================================
# r20/v2-integration (ArbExecutorV2) through the engine
# ===================================================================================================================
def test_V2a_executor_version_is_one_value_for_the_shadow_and_the_runner(ee):
    a = ee.parse("refuse")
    assert a.executor_version == "v1" and ee.engine(out_dir=ee.tmp / "v1").runner.cfg.executor_version == "v1"
    a2 = ee.parse("refuse", executor_version="v2")
    assert a2.executor_version == "v2", "the shadow parser's --executor-version is the one the runner reads"
    assert ee.engine(executor_version="v2", out_dir=ee.tmp / "v2").runner.cfg.executor_version == "v2"
    with pytest.raises(SystemExit):
        E.build_engine_parser().parse_args(ee.argv("refuse", executor_version="v3"))
    opts = [o for ac in E.build_engine_parser()._actions for o in ac.option_strings]
    assert opts.count("--executor-version") == 1


def test_V2b_the_engine_gates_unguarded_and_sends_guarded_under_v2(ee):
    """The v2int contract (test_live_runner_v2.py) through the engine's options: head provider, cached balance, local nonce, fast path."""
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes
    from tools.live.arbplan import EXECUTE_ARB_GUARDED_SELECTOR, EXECUTE_ARB_SELECTOR
    guards = [{"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
              {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2}]
    eng = ee.live("window", executor_version="v2")
    eng._pipeline = FakePipe()
    r = eng.runner
    anchor(r)
    assert r.cfg.executor_version == "v2" and r.fast_path and r.cfg.nonce_local and r._balance_cache is not None
    run_one(eng, mk_order(1, guard_observed=guards))
    assert r.m.sent == 1 and len(ee.send.payloads) == 1 and (r.m.nonce_checks_ok, r.m.nonce_halts) == (1, 0)
    gate_calls = [c["params"][0]["data"] for c in ee.node.calls
                  if c["method"] == "eth_call" and c["params"][0].get("to", "").lower() == ee.node.executor.lower()
                  and c["params"][0].get("data", "")[:10] not in ("0x8da5cb5b", "0x5c975abb")]
    assert len(gate_calls) == 1 and gate_calls[0].startswith(EXECUTE_ARB_SELECTOR), "the final gate simulates the UNGUARDED executeArb"
    tx = TypedTransaction.from_bytes(HexBytes(ee.send.payloads[0]["params"][0]))
    assert ("0x" + bytes(tx.as_dict()["data"]).hex()).startswith(EXECUTE_ARB_GUARDED_SELECTOR), "the transaction that is signed carries the guards"
    sim = read_jsonl(r.out_dir / "simulate.jsonl")[-1]
    assert sim["calldata_guarded_keccak8"] != sim["calldata_sim_keccak8"] and r.m.head_provider_used >= 1


def test_engine_main_persistence_args_validation(ee):
    """Mutant N25 killer: engine.main MUST call validate_persistence_args and enforce persistence constraints."""
    # 1. Negative p50 -> must trigger parser.error (SystemExit)
    with pytest.raises(SystemExit):
        E.main(ee.argv("refuse") + ["--min-pair-persist-p50-blocks", "-1"])

    # 2. Non-default threshold without pair_persistence_file -> must trigger parser.error (SystemExit)
    with pytest.raises(SystemExit):
        E.main(ee.argv("refuse") + ["--min-pair-persist-p50-blocks", "5"])

    # 3. File provided without active threshold (MINOR-B) -> must trigger parser.error (SystemExit)
    dummy_file = ee.tmp / "empty_table.json"
    dummy_file.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        E.main(ee.argv("refuse") + ["--pair-persistence-file", str(dummy_file)])


# ===================================================================================================================
# r20/stale-dequeue: --max-dequeue-quote-lag-blocks
# ===================================================================================================================
def test_stale_dequeue_lag_le_n_processed_normally(ee):
    """lag <= N is processed normally (sent when in live mode)."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=1)
    pipe = FakePipe(L2_HEAD + 1)
    eng._pipeline = pipe
    anchor(eng.runner, L2_HEAD + 1)
    run_one(eng, mk_order(1, detected_at_block=L2_HEAD))  # lag = (L2_HEAD + 1) - L2_HEAD = 1 <= 1
    assert eng.runner.m.sent == 1
    assert "sent" in outcomes(eng)
    assert eng.dropped_stale_at_dequeue == 0


def test_stale_dequeue_lag_gt_n_dropped_and_state_untouched(ee):
    """lag > N is dropped before process_order: no Governor reserve, nonce untouched, no send, runner_orders recorded."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=1)
    pipe = FakePipe(L2_HEAD + 5)
    eng._pipeline = pipe
    anchor(eng.runner, L2_HEAD + 5)

    r = eng.runner
    nonce_before = r._nonce
    res_before = len(r.governor.ledger.open_reservations()) if hasattr(r.governor, "ledger") else 0
    payloads_before = len(ee.send.payloads)

    o = mk_order(1, detected_at_block=L2_HEAD)  # lag = (L2_HEAD + 5) - L2_HEAD = 5 > 1
    run_one(eng, o)

    # 验证丢弃和状态不变
    assert r.m.sent == 0
    assert r.m.orders_seen == 0
    assert len(ee.send.payloads) == payloads_before
    assert r._nonce == nonce_before
    if hasattr(r.governor, "ledger"):
        assert len(r.governor.ledger.open_reservations()) == res_before

    recs = journal(eng)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["outcome"] == "dropped_stale_at_dequeue"
    assert rec["order_id"] == oid_of(o)
    assert rec["quote_block"] == L2_HEAD
    assert rec["head"] == L2_HEAD + 5
    assert rec["lag_blocks"] == 5
    assert isinstance(rec["queued_ms"], (int, float))
    assert "reason" not in rec
    assert eng.dropped_stale_at_dequeue == 1

    summary = eng.summary()
    assert summary["engine"]["dropped_stale_at_dequeue"] == 1
    assert summary["dropped_stale_at_dequeue"] == 1
    assert summary["engine"]["max_dequeue_quote_lag_blocks"] == 1


def test_stale_dequeue_head_none_dropped(ee):
    """head is None: dropped fail-closed with reason=head_unknown."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=1)
    eng._pipeline = FakePipe(head=None)
    run_one(eng, mk_order(1, detected_at_block=L2_HEAD))
    assert outcomes(eng) == ["dropped_stale_at_dequeue"]
    j = journal(eng)[0]
    assert j["reason"] == "head_unknown"
    assert j["head"] is None
    assert eng.dropped_stale_at_dequeue == 1


def test_stale_dequeue_quote_block_none_dropped(ee):
    """quote_block is None: dropped fail-closed with reason=head_unknown."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=1)
    eng._pipeline = FakePipe(head=L2_HEAD)
    o = mk_order(1)
    d = order_dict(o)
    d.pop("quote_block_number_used", None)
    d.pop("detected_at_block", None)
    d["_engine_timing"] = timing()
    eng._dispatch(d)
    assert outcomes(eng) == ["dropped_stale_at_dequeue"]
    j = journal(eng)[0]
    assert j["reason"] == "head_unknown"
    assert j["quote_block"] is None
    assert eng.dropped_stale_at_dequeue == 1


def test_stale_dequeue_clock_stalled_dropped(ee):
    """feed head stalled behind quote_block (head - quote_block <= -2): dropped fail-closed with reason=head_unknown."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=1)
    eng._pipeline = FakePipe(head=L2_HEAD - 2)
    run_one(eng, mk_order(1, detected_at_block=L2_HEAD))
    assert outcomes(eng) == ["dropped_stale_at_dequeue"]
    j = journal(eng)[0]
    assert j["reason"] == "head_unknown"
    assert eng.dropped_stale_at_dequeue == 1


def test_stale_dequeue_disabled_by_default_preserves_baseline(ee):
    """When disabled (default None), orders with large lag are processed normally without dropping."""
    eng = ee.live("window")  # max_dequeue_quote_lag_blocks default None
    pipe = FakePipe(L2_HEAD + 100)
    eng._pipeline = pipe
    anchor(eng.runner, L2_HEAD + 100)
    run_one(eng, mk_order(1, detected_at_block=L2_HEAD))  # lag = 100
    assert eng.runner.m.sent == 1
    assert "sent" in outcomes(eng)
    assert eng.dropped_stale_at_dequeue == 0
    s = eng.summary()
    assert "dropped_stale_at_dequeue" not in s["engine"]
    assert "max_dequeue_quote_lag_blocks" not in s["engine"]


def test_stale_dequeue_n0_boundary(ee):
    """N=0 boundary: lag=0 processed normally, lag=1 dropped."""
    eng = ee.live("window", max_dequeue_quote_lag_blocks=0)
    pipe = FakePipe(L2_HEAD)
    eng._pipeline = pipe
    anchor(eng.runner, L2_HEAD)

    # lag = 0 <= 0 -> 正常处理
    run_one(eng, mk_order(1, detected_at_block=L2_HEAD))
    assert eng.runner.m.sent == 1
    assert "sent" in outcomes(eng)
    assert eng.dropped_stale_at_dequeue == 0

    # 链头前进到 L2_HEAD + 1, lag = 1 > 0 -> 丢弃
    pipe.head = L2_HEAD + 1
    anchor(eng.runner, L2_HEAD + 1)
    run_one(eng, mk_order(2, detected_at_block=L2_HEAD))
    assert outcomes(eng)[-1] == "dropped_stale_at_dequeue"
    assert eng.dropped_stale_at_dequeue == 1

