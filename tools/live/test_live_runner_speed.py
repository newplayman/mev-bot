"""R20-LIVE-SPEED tests: queue policy (newest / fifo), freshness before RPC / during the head wait, the highest-head-seen rule,
the "header not found" retry, and the OPTIONAL fast read endpoint (all reads, host guard, rate limit, URL never shown).
Fully offline: fake JSON-RPC nodes, throw-away keys, no socket (requests.Session.post is monkeypatched where HTTP is exercised)."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.live import fast_read as fr
from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live import test_live_runner as T  # helpers only
from tools.live._live_run_test_support import (
    EXECUTOR, GAS_PRICE, L2_HEAD, NOW, Env, FakeNode, FakeSend, make_order,
)
from tools.live.build_pins import load_build_pins
from tools.live.live_submitter import SimClock, TransportResult

ROOT = Path(__file__).resolve().parent.parent.parent
read_jsonl, summary, lag_order = T.read_jsonl, T.summary, T.lag_order

FAST_KEY = "SK9f3a7c1d5e8b2046a1c3e5f7091b2d4"
FAST_HOST = "rh-mainnet-123.core.chainstack.com"
FAST_URL = f"https://{FAST_HOST}/{FAST_KEY}"
FAST_ENV = "FAST_RH_URL"


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def batch(*ages_s: float, start_idx: int = 1):
    """One order per age (seconds before NOW); idx 1.. in file order. Different amounts -> different order ids."""
    return [lag_order(n=L2_HEAD, idx=start_idx + i, age_s=a, plan={"amountIn": 25_000_000 + i}) for i, a in enumerate(ages_s)]


def oid(order) -> str:
    return lr.order_id_for(order)


def outcomes(r) -> List[Dict[str, Any]]:
    return read_jsonl(r.out_dir / "runner_orders.jsonl")


# ---------------------------------------------------------------------------
# queue policy
# ---------------------------------------------------------------------------
def test_default_policy_is_newest_everywhere():
    assert lr.DEFAULT_QUEUE_POLICY == "newest" and lr.QUEUE_POLICIES == ("fifo", "newest")
    assert lr.RunnerConfig(mode="simulate", orders_path=Path("/x"), out_dir=Path("/y"), tax_cache_path=Path("/z")).queue_policy == "newest"
    args = lr.build_arg_parser().parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z"])
    assert args.queue_policy == "newest" and lr.config_from_args(args).queue_policy == "newest"
    args = lr.build_arg_parser().parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z", "--queue-policy", "fifo"])
    assert lr.config_from_args(args).queue_policy == "fifo"
    with pytest.raises(SystemExit):
        lr.build_arg_parser().parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z", "--queue-policy", "lifo"])


def test_an_unknown_policy_is_a_config_error(env):
    with pytest.raises(lr.ConfigError, match="queue-policy"):
        env.runner("simulate", queue_policy="lifo")


def test_newest_works_only_on_the_newest_order_of_a_batch_and_counts_the_rest(env):
    orders = batch(0.5, 0.4, 0.3, 0.2, 0.1)  # file order = detection order; the last one is the newest
    node = FakeNode()
    r = env.runner("simulate", node, queue_policy="newest")
    env.write_orders(*orders)
    assert r.run() == lr.EXIT_OK
    assert r.m.orders_seen == 5 and r.m.orders_processed == 1 and r.m.skipped_superseded == 4
    rows = outcomes(r)
    assert [x["outcome"] for x in rows].count("skipped_superseded") == 4
    assert {x["order_id"] for x in rows if x["outcome"] == "skipped_superseded"} == {oid(o) for o in orders[:4]}
    assert all(x["superseded_by"] == oid(orders[4]) for x in rows if x["outcome"] == "skipped_superseded")
    assert [x for x in rows if x["outcome"] == "sim_ok"][0]["order_id"] == oid(orders[4])
    s = summary(r)
    assert s["rejections"]["skipped_superseded"] == 4 and s["queue_backlog"]["skipped_superseded"] == 4
    assert s["queue_backlog"]["queue_policy"] == "newest" and s["plan_params"]["queue_policy"] == "newest"
    assert s["queue_backlog"]["superseded_per_pick"]["max"] == 4.0
    # the distribution of the age at which the orders that were REALLY worked on started (the newest one: 100 ms)
    d = s["queue_backlog"]["processed_detect_to_start_ms"]
    assert d["n"] == 1 and d["p50"] == pytest.approx(100.0, abs=1e-3)


def test_superseded_orders_cost_no_rpc_at_all(env):
    node = FakeNode()
    r = env.runner("simulate", node, queue_policy="newest")
    r.startup()
    used, seen = r.budget.calls, len(node.calls)
    recs = batch(5.0, 4.0, 3.0)  # all stale: the newest is dropped as stale, the two older ones are superseded
    picked = r._pick_orders(recs)
    assert [o for o, _ in picked] == [recs[2]] and r.m.skipped_superseded == 2
    assert r.budget.calls == used and len(node.calls) == seen  # picking / superseding never touches the network
    r.process_order(*[picked[0][0]])
    assert r.m.dropped_stale == 1 and r.budget.calls == used and len(node.calls) == seen  # and neither does a stale drop


def test_newest_is_decided_by_the_timestamp_not_by_the_line_order(env):
    r = env.runner("simulate", queue_policy="newest")
    recs = batch(0.1, 0.4, 0.3)  # the FIRST line carries the newest detection time
    picked = r._pick_orders(recs)
    assert [o for o, _ in picked] == [recs[0]] and r.m.skipped_superseded == 2


def test_equal_timestamps_the_later_line_wins(env):
    r = env.runner("simulate", queue_policy="newest")
    recs = batch(0.2, 0.2, 0.2)
    assert [o for o, _ in r._pick_orders(recs)] == [recs[2]]


def test_rows_without_a_timestamp_are_passed_on_not_superseded_and_never_win(env):
    node = FakeNode()
    r = env.runner("simulate", node, queue_policy="newest")
    good_old, good_new = batch(0.4, 0.1)
    broken = lag_order(n=L2_HEAD, idx=9, age_s=0.0)
    broken["detected_at_utc"] = "yesterday"
    picked = r._pick_orders([good_old, broken, good_new])
    assert [o for o, _ in picked] == [broken, good_new] and r.m.skipped_superseded == 1
    for o, b in picked:
        r.process_order(o, backlog=b)
    assert r.m.dropped_age_unknown == 1 and r.m.orders_processed == 1


def test_every_poll_batch_gets_its_own_newest(env):
    r = env.runner("simulate", queue_policy="newest")
    a = batch(0.3, 0.2)
    b = batch(0.15, 0.1, start_idx=10)
    assert [o for o, _ in r._pick_orders(a)] == [a[1]]
    assert [o for o, _ in r._pick_orders(b)] == [b[1]]
    assert r.m.skipped_superseded == 2 and r.m.superseded_per_pick == [1.0, 1.0]


def test_fifo_is_the_old_behaviour_every_order_in_arrival_order(env):
    node = FakeNode()
    r = env.runner("simulate", node, queue_policy="fifo")
    orders = batch(0.5, 0.4, 0.3)
    env.write_orders(*orders)
    assert r.run() == lr.EXIT_OK
    assert r.m.orders_seen == 3 and r.m.orders_processed == 3 and r.m.skipped_superseded == 0
    assert [x["order_id"] for x in outcomes(r) if x["outcome"] == "sim_ok"] == [oid(o) for o in orders]
    assert summary(r)["queue_backlog"]["backlog_rows"] == {"n": 3, "min": 0.0, "p50": 1.0, "p90": 2.0, "max": 2.0}
    picked = r._pick_orders(batch(0.5, 0.4, 0.3, start_idx=50))
    assert [b for _, b in picked] == [2, 1, 0]


def test_newest_does_not_hide_an_unresolved_in_flight_order(env):
    # an order still in flight is unaffected by the queue policy: the next order that IS picked still hits the in-flight fault
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), stage="window", max_orders=5, max_rpc_calls=500, receipt_timeout_s=1.0,
                   max_order_age_ms=60_000, queue_policy="newest")
    env.write_orders(make_order(idx=1))
    assert r.run() == lr.EXIT_OK and r.m.sent == 1 and r.submitter.in_flight is not None
    r.m.skipped_superseded = 0
    r._stop = False
    r.stop_reason = None
    picked = r._pick_orders([make_order(idx=2, plan={"amountIn": 25_000_001}), make_order(idx=3, plan={"amountIn": 25_000_002})])
    assert len(picked) == 1 and r.m.skipped_superseded == 1
    r.process_order(picked[0][0])
    assert r.exit_code == lr.EXIT_FAULT and r.stop_reason == "in_flight_unresolved"


# ---------------------------------------------------------------------------
# freshness first
# ---------------------------------------------------------------------------
def test_a_stale_order_is_dropped_before_any_rpc(env):
    node = FakeNode()
    r = env.runner("simulate", node)
    r.startup()
    calls = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD, age_s=2.0))
    assert r.m.dropped_stale == 1 and len(node.calls) == calls and r.budget.calls == calls


def test_the_head_wait_is_abandoned_the_moment_the_order_ages_out(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD]  # the head never reaches N
    r = env.runner("simulate", node, max_head_wait_ms=1500.0, max_order_age_ms=300.0)
    r.startup()
    t0 = env.clock.monotonic()
    r.process_order(lag_order(n=L2_HEAD + 3, age_s=0.1))
    waited = env.clock.monotonic() - t0
    r.write_summary()
    assert r.m.dropped_stale == 1 and r.m.dropped_stale_head_wait == 1 and r.m.skipped_head_lag == 0
    assert waited < 0.5  # far less than the 1.5 s head-wait limit
    last = outcomes(r)[-1]
    assert last["outcome"] == "dropped_stale" and last["stage"] == "head_wait" and last["age_ms"] > 300.0
    assert r.m.stale_age_ms and summary(r)["queue_backlog"]["dropped_stale_in_head_wait"] == 1
    assert "eth_call" not in [m for m in node.methods()[-3:]]  # nothing was simulated


def test_a_fresh_order_still_waits_for_the_head_to_arrive(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD + 1, L2_HEAD + 3]
    r = env.runner("simulate", node, max_head_wait_ms=1500.0, max_order_age_ms=1500.0)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD + 3, age_s=0.1))
    assert r.m.dropped_stale == 0 and r.m.skipped_head_lag == 0 and r.m.would_send == 1


# ---------------------------------------------------------------------------
# highest head seen / header not found
# ---------------------------------------------------------------------------
def test_the_runner_uses_the_highest_head_it_has_seen(env):
    node = FakeNode()
    node.block_seq = [100, 90, 95, 120, 110, 7]
    r = env.runner("simulate", node)
    assert [r._head() for _ in range(6)] == [100, 100, 100, 120, 120, 120]
    assert r.summary()["fast_read"]["max_head_seen"] == 120


def test_a_lower_head_answer_does_not_stall_the_wait_or_shrink_the_margin(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD + 5, L2_HEAD - 9]  # a load-balanced endpoint: ahead of N once, then a lagging backend
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD + 2))
    assert r.m.skipped_head_lag == 0 and r.m.signed == 1


NQ = L2_HEAD - 2  # a quote block that differs from the head, so N calls and head-pinned calls are told apart by their block tag
HEADTAG = hex(L2_HEAD)


def block_tags(node, method="eth_call"):
    return [c["params"][1] for c in node.calls if c["method"] == method]


def fails_on(node, tag, message="header not found", times=1):
    """eth_call at block `tag` answers `message` the first `times` times, then works."""
    st = {"n": 0}

    def hook(tx, blk):
        if blk == tag:
            st["n"] += 1
            if st["n"] <= times:
                return {"code": -32000, "message": message}
        return None

    node.call_hook = hook
    return st


def test_header_not_found_at_n_is_retried_once(env):
    node = FakeNode()
    fails_on(node, hex(NQ), times=1)
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert block_tags(node).count(hex(NQ)) == 2
    assert r.m.header_not_found_retries == 1 and r.m.would_send == 1


def test_header_not_found_twice_is_a_failed_simulation_not_an_endless_retry(env):
    node = FakeNode()
    fails_on(node, hex(NQ), times=99)
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert block_tags(node).count(hex(NQ)) == 2
    assert r.m.would_send == 0 and r.m.sim_classes_quote_block.get(lr.OK_PROFIT, 0) == 0


def test_the_latest_tag_is_never_retried_on_header_not_found(env):
    node = FakeNode()
    node.call_hook = lambda tx, blk: {"code": -32000, "message": "header not found"} if blk == "latest" else None
    r = env.runner("simulate", node)
    r.startup()
    out = r._simulate("0x5e24f239", "latest", estimate=False)
    assert block_tags(node) == ["latest"] and r.m.header_not_found_retries == 0 and out.head_unavailable is False


# ---------------------------------------------------------------------------
# the reference call and the final gate are pinned to the highest head seen (never `latest`)
# ---------------------------------------------------------------------------
def test_reference_call_and_final_gate_are_pinned_to_the_highest_head_not_latest(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD + 4]  # the pre-send / margin reads see a higher head
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=NQ))
    tags = block_tags(node)
    assert "latest" not in tags and "latest" not in block_tags(node, "eth_estimateGas")
    assert tags == [hex(NQ), hex(L2_HEAD), hex(L2_HEAD + 4)]  # N, reference (max head then), gate (max head after the pre-send read)
    assert r.m.signed == 1


def test_no_quote_block_order_is_simulated_once_at_the_highest_head(env):
    node = FakeNode()
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(make_order(detected_at_block=None))
    assert block_tags(node) == [HEADTAG] and block_tags(node, "eth_estimateGas") == [HEADTAG]


@pytest.mark.parametrize("message", ["header not found", "unknown block", "Unknown Block"])
def test_gate_retries_once_when_the_backend_does_not_have_the_head_block(env, message):
    node = FakeNode()
    calls = {"n": 0}

    def hook(tx, blk):
        calls["n"] += 1  # 1 = N, 2 = reference, 3 = gate (first try), 4 = gate (retry on another request)
        return {"code": -32000, "message": message} if calls["n"] == 3 else None

    node.call_hook = hook
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert calls["n"] == 4 and r.m.signed == 1 and r.m.skipped_gate_head_unavailable == 0
    assert block_tags(node)[2:] == [HEADTAG, HEADTAG] and r.m.header_not_found_retries == 1


@pytest.mark.parametrize("message", ["header not found", "unknown block"])
def test_gate_that_stays_unavailable_skips_the_order_fail_closed(env, message):
    node = FakeNode()
    st = {"n": 0}

    def hook(tx, blk):
        st["n"] += 1
        return {"code": -32000, "message": message} if st["n"] >= 3 else None  # the reference call is fine, the gate never is

    node.call_hook = hook
    send = FakeSend(node)
    r = env.runner("refuse", node, send=send)
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert r.m.skipped_gate_head_unavailable == 1 and r.m.skipped_dead_at_latest == 0
    assert r.m.refused_at_send_raw == 0 and r.m.would_send == 0 and send.payloads == [] and r.submitter.in_flight is None
    last = outcomes(r)[-1]
    assert last["outcome"] == "skipped_gate_head_unavailable" and last["stage"] == "latest_gate" and last["block"] == HEADTAG
    assert block_tags(node).count(HEADTAG) == 3  # reference + gate + ONE retry, no more
    r.write_summary()
    s = summary(r)
    assert s["rejections"]["skipped_gate_head_unavailable"] == 1


def test_a_live_gate_that_stays_unavailable_reserves_and_sends_nothing(env):
    node = FakeNode(estimate=600_000)
    st = {"n": 0}

    def hook(tx, blk):
        st["n"] += 1
        return {"code": -32000, "message": "header not found"} if st["n"] >= 3 else None

    node.call_hook = hook
    node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500)
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert r.m.skipped_gate_head_unavailable == 1 and r.m.sent == 0 and send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []


def test_reference_call_that_stays_unavailable_also_skips_the_order(env):
    node = FakeNode()
    st = {"n": 0}

    def hook(tx, blk):
        st["n"] += 1
        return {"code": -32000, "message": "header not found"} if st["n"] >= 2 else None  # N is fine, every head-pinned call is not

    node.call_hook = hook
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert r.m.skipped_gate_head_unavailable == 1 and r.m.signed == 0
    assert outcomes(r)[-1]["stage"] == "reference_call"
    assert r.m.sim_classes_latest == {} and not (r.out_dir / "simulate.jsonl").exists()  # nothing was decided on a missing state


def test_a_plain_revert_at_the_gate_is_still_skipped_dead_at_latest_not_head_unavailable(env):
    node = FakeNode()
    st = {"n": 0}

    def hook(tx, blk):
        st["n"] += 1
        return T.REV("INSUFFICIENT_QUOTE_FOR_REPAY") if st["n"] >= 3 else None

    node.call_hook = hook
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=NQ))
    assert r.m.skipped_dead_at_latest == 1 and r.m.skipped_gate_head_unavailable == 0


# ---------------------------------------------------------------------------
# fast read endpoint: configuration
# ---------------------------------------------------------------------------
def fast_node(env, **kw) -> FakeNode:
    n = FakeNode(estimate=600_000, **kw)
    n.clock = env.clock
    return n


def fast_runner(tenv, mode="refuse", node=None, fast=None, url=FAST_URL, **over):
    node = node if node is not None else FakeNode()
    fast = fast if fast is not None else fast_node(tenv)
    over.setdefault("env", {FAST_ENV: url})
    over.setdefault("fast_read_endpoint_env", FAST_ENV)
    over.setdefault("send", FakeSend())
    send = over.pop("send")
    r = tenv.runner(mode, node, send=send, fast_transport=fast, **over)
    r.public, r.fast = node, fast
    return r


def test_the_fast_endpoint_is_off_by_default(env):
    node = FakeNode()
    r = env.runner("simulate", node)
    assert r.fast_limiter is None and r.budget.channel == "public" and r.budget.inner is node
    f = summary_fast = r.summary()["fast_read"]
    assert f["enabled"] is False and f["endpoint"] is None and f["calls"] == 0 and f["source"] is None
    args = lr.build_arg_parser().parse_args(["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z"])
    c = lr.config_from_args(args)
    assert c.fast_read_secrets_file is None and c.fast_read_endpoint_env is None and c.fast_read_host is None
    assert c.fast_read_max_rps == 8 == fr.DEFAULT_MAX_RPS


def test_cli_flags_map_to_the_config():
    args = lr.build_arg_parser().parse_args([
        "--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z", "--fast-read-secrets-file", "/s/env",
        "--fast-read-host", FAST_HOST, "--fast-read-max-rps", "4"])
    c = lr.config_from_args(args)
    assert c.fast_read_secrets_file == Path("/s/env") and c.fast_read_host == FAST_HOST and c.fast_read_max_rps == 4.0


@pytest.mark.parametrize("url", [
    f"https://{FAST_HOST}/{FAST_KEY}",
    f"https://rh-mainnet-12345.core.chainstack.com/{FAST_KEY}",
    f"https://NODE-1.CORE.CHAINSTACK.COM/{FAST_KEY}",
    f"https://node-1.core.chainstack.com:443/{FAST_KEY}/",
])
def test_good_chainstack_hosts_are_accepted(url):
    secret, host, shown = fr.validate_fast_endpoint(url)
    assert host == host.lower() and host.endswith(".core.chainstack.com") and shown == f"https://{host}/REDACTED"
    assert FAST_KEY not in shown


@pytest.mark.parametrize("url", [
    "https://evil.example.com/" + FAST_KEY,
    "https://nd-123-456-789.p2pify.com/" + FAST_KEY,  # only *.core.chainstack.com is accepted
    "https://node-1.chainstack.com/" + FAST_KEY,
    "https://core.chainstack.com/" + FAST_KEY,  # the bare domain: no node label in front
    "https://chainstack.com/" + FAST_KEY,
    "https://evilcore.chainstack.com/" + FAST_KEY,  # suffix must start at a label boundary
    "https://node-1.core.chainstack.com.evil.com/" + FAST_KEY,  # the suffix is not at the END of the host
    "https://evil.com/.core.chainstack.com/" + FAST_KEY,  # in the path, not the host
    "https://node-1.core.chainstack.com@evil.com/" + FAST_KEY,  # userinfo trick
    "https://user:pw@node-1.core.chainstack.com/" + FAST_KEY,
    "http://node-1.core.chainstack.com/" + FAST_KEY,
    "wss://node-1.core.chainstack.com/" + FAST_KEY,
    "https://node-1.core.chainstack.com:8443/" + FAST_KEY,
    "https://node-1.core.chainstack.com/" + FAST_KEY + "?apikey=1",
    "https://node-1.core.chainstack.com/" + FAST_KEY + "#frag",
    "https://node-1.core.chainstack.com/../" + FAST_KEY,
    "https://node-1.core.chainstack.com/" + FAST_KEY + "%2f",
    "https://node_1.core.chainstack.com/" + FAST_KEY,
    "https://node-1.core.chainstack.com./" + FAST_KEY,
    "https://rpc.mainnet.chain.robinhood.com/" + FAST_KEY,
    "https://sequencer.mainnet.chain.robinhood.com/" + FAST_KEY,
    " https://node-1.core.chainstack.com/" + FAST_KEY,
    "https://node-1.core.chainstack.com/ " + FAST_KEY,
    "",
    "not a url",
])
def test_bad_hosts_and_urls_are_refused_without_echoing_them(url):
    with pytest.raises(fr.FastEndpointError) as ei:
        fr.validate_fast_endpoint(url)
    assert FAST_KEY not in str(ei.value) and (url.strip() == "" or url not in str(ei.value))


def test_the_optional_host_pin_is_an_exact_match():
    fr.validate_fast_endpoint(FAST_URL, FAST_HOST)
    with pytest.raises(fr.FastEndpointError, match="does not equal"):
        fr.validate_fast_endpoint(FAST_URL, "nd-999.core.chainstack.com")
    with pytest.raises(fr.FastEndpointError):
        fr.validate_fast_endpoint(FAST_URL, "*.core.chainstack.com")
    with pytest.raises(fr.FastEndpointError, match="sequencer"):
        fr.validate_pin_host("sequencer.mainnet.chain.robinhood.com")


@pytest.mark.parametrize("bad", [FAST_URL, "https://x/y", "A B", "1ABC", "", "A" * 70, "FAST-URL"])
def test_the_env_var_option_takes_a_NAME_and_never_echoes_a_pasted_url(bad, env):
    with pytest.raises(fr.FastEndpointError) as ei:
        fr.validate_env_name(bad)
    assert FAST_KEY not in str(ei.value)
    with pytest.raises(lr.ConfigError) as ei2:
        env.runner("simulate", fast_read_endpoint_env=bad, fast_transport=FakeNode())
    assert FAST_KEY not in str(ei2.value) and "https://" not in str(ei2.value)


def test_config_errors_never_carry_the_url(env):
    cases = [
        dict(url="https://evil.example.com/" + FAST_KEY),
        dict(url=f"https://{FAST_HOST}:8443/{FAST_KEY}"),
        dict(url=f"http://{FAST_HOST}/{FAST_KEY}"),
        dict(url=f"https://u:p@{FAST_HOST}/{FAST_KEY}"),
        dict(url=f"https://{FAST_HOST}/{FAST_KEY}?x=1"),
        dict(url=FAST_URL, fast_read_host="nd-999.core.chainstack.com"),
    ]
    for c in cases:
        url = c.pop("url")
        with pytest.raises(lr.ConfigError) as ei:
            fast_runner(env, url=url, **c)
        assert FAST_KEY not in str(ei.value) and FAST_HOST not in str(ei.value) and "evil.example.com" not in str(ei.value)
    with pytest.raises(lr.ConfigError, match="not set or empty"):
        fast_runner(env, env={})


def test_two_sources_or_a_lone_host_or_a_bad_rps_are_config_errors(env, tmp_path):
    f = tmp_path / "s.env"
    f.write_text(f"RH_SHADOW_RPC_HTTP_URL={FAST_URL}\n")
    with pytest.raises(lr.ConfigError, match="alternatives"):
        env.runner("simulate", fast_read_secrets_file=f, fast_read_endpoint_env=FAST_ENV, env={FAST_ENV: FAST_URL}, fast_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="needs --fast-read-secrets-file"):
        env.runner("simulate", fast_read_host=FAST_HOST)
    for rps in (0, -1, 101, True, "6"):
        with pytest.raises(lr.ConfigError, match="max-rps"):
            fast_runner(env, fast_read_max_rps=rps)


def test_the_secrets_file_source_uses_the_shadows_loader(env, tmp_path, monkeypatch):
    monkeypatch.delenv("RH_SHADOW_RPC_HTTP_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_RPC_WS_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_SECRETS_FILE", raising=False)
    f = tmp_path / "shadow.env"
    f.write_text(f"# the shadow's own secrets file\nRH_SHADOW_RPC_HTTP_URL={FAST_URL}\nRH_SHADOW_RPC_WS_URL=wss://{FAST_HOST}/{FAST_KEY}\n")
    r = env.runner("simulate", FakeNode(), fast_read_secrets_file=f, fast_transport=fast_node(env))
    s = r.summary()["fast_read"]
    assert s["enabled"] is True and s["endpoint"] == f"https://{FAST_HOST}/REDACTED" and s["source"] == "secrets_file"
    assert FAST_KEY not in json.dumps(r.summary())
    # a missing file / a file without the key -> a static error, nothing echoed
    for content in (None, "SOMETHING_ELSE=1\n"):
        g = tmp_path / "other.env"
        if content is None:
            g.unlink(missing_ok=True)
        else:
            g.write_text(content)
        with pytest.raises(lr.ConfigError, match="secrets file is unreadable or defines no RH_SHADOW_RPC_HTTP_URL"):
            env.runner("simulate", FakeNode(), fast_read_secrets_file=g, fast_transport=fast_node(env), out_dir=env.tmp / "o2")


def test_live_may_import_shadow_but_shadow_never_imports_the_fast_module():
    for py in (ROOT / "tools" / "shadow").rglob("*.py"):
        assert "fast_read" not in py.read_text(encoding="utf-8"), py


# ---------------------------------------------------------------------------
# fast read endpoint: routing
# ---------------------------------------------------------------------------
def test_every_read_goes_to_the_fast_endpoint_and_none_to_the_public_rpc(env):
    fast = fast_node(env)
    fast.executor, fast.runtime_code, fast.owner = EXECUTOR, load_build_pins().runtime, env.signer_address
    r = fast_runner(env, "dry_sign", fast=fast, executor_address=EXECUTOR)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.signed == 1
    assert r.public.calls == []  # NOTHING went to the public RPC (and nothing fell back to it)
    used = set(fast.methods())
    assert {"eth_chainId", "eth_getBlockByNumber", "eth_getCode", "eth_call", "eth_estimateGas", "eth_blockNumber", "eth_gasPrice",
            "eth_getBalance", "eth_getTransactionCount"} <= used
    assert used <= ls.READ_ONLY_METHODS
    f = r.summary()["fast_read"]
    assert f["enabled"] is True and f["calls"] == len(fast.calls) == r.budget.calls and f["source"] == f"env_var:{FAST_ENV}"
    assert r.summary()["rpc_channel"] == "fast" and f["max_rps"] == 8.0


def test_the_submitters_reads_use_the_same_fast_transport_and_the_send_stays_on_the_sequencer(env):
    fast = fast_node(env)
    send = FakeSend()
    r = fast_runner(env, "refuse", fast=fast, send=send)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.refused_at_send_raw == 1 and send.payloads == [] and r.public.calls == []
    # the submitter's own reader sits on the runner's budgeted (= fast) transport; its send transport is the injected sequencer fake
    assert r.submitter._sub.reader.transport.inner is r.budget and r.budget.inner is r.fast_limiter  # (via the pre-charge guard)
    assert r.submitter._sub._send_transport is send
    assert r.submitter._sub.cfg.sequencer_url == ls.SEQUENCER_URL and ls.LIVE_ALLOWED_SEQUENCER_HOSTS == frozenset({"sequencer.mainnet.chain.robinhood.com"})
    assert fr.FAST_CHANNEL not in str(ls.LIVE_ALLOWED_SEQUENCER_HOSTS)
    assert "eth_getTransactionCount" in fast.methods() and not [m for m in fast.methods() if "send" in m.lower()]


def test_live_mode_receipts_balance_and_nonce_all_come_from_the_fast_endpoint(env, tmp_path, monkeypatch):
    monkeypatch.delenv("RH_SHADOW_RPC_HTTP_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_SECRETS_FILE", raising=False)
    sec = tmp_path / "shadow.env"
    sec.write_text(f"RH_SHADOW_RPC_HTTP_URL={FAST_URL}\n")
    fast = fast_node(env)
    fast.auto_receipt = True
    fast.executor, fast.runtime_code, fast.owner = EXECUTOR, load_build_pins().runtime, env.signer_address
    public = FakeNode()
    send = FakeSend(fast)
    r = env.runner("live", public, send=send, fast_transport=fast, fast_read_secrets_file=sec, max_rpc_calls=500)
    env.write_orders(lag_order(n=L2_HEAD))
    assert r.run() == lr.EXIT_OK
    assert r.m.sent == 1 and r.m.settled["success"] == 1
    assert public.calls == []
    assert {"eth_getTransactionReceipt", "eth_getBalance", "eth_getTransactionCount"} <= set(fast.methods())
    assert len(send.payloads) == 1 and send.payloads[0]["method"] == "eth_sendRawTransaction"
    assert not [c for c in fast.calls if c["method"] == "eth_sendRawTransaction"]
    assert FAST_KEY not in json.dumps(r.summary()) and r.fast_limiter.patient is True


def test_only_read_methods_can_be_sent_through_the_fast_reader(env):
    fast = fast_node(env)
    r = fast_runner(env, "simulate", fast=fast)
    for m in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_accounts", "debug_traceCall", "personal_sign"):
        with pytest.raises(ls.RpcError, match="not allowed"):
            r.chain.reader.call(m, [])
    assert fast.calls == [] and r.budget.calls == 0


def test_there_is_no_fallback_to_the_public_rpc_when_the_fast_endpoint_fails(env):
    fast = fast_node(env)
    fast.call_transport_error = "ConnectionError"
    public = FakeNode()
    r = fast_runner(env, "simulate", node=public, fast=fast)
    r.startup()
    orig = fast.post
    fast.post = lambda p: TransportResult(None, None, "ConnectionError") if p["method"] == "eth_blockNumber" else orig(p)
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.rej_other["rpc_error_inputs"] == 1 and r.m.would_send == 0
    assert public.calls == []


def test_fast_calls_count_in_the_one_rpc_budget_and_the_cap_holds(env):
    fast = fast_node(env)
    r = fast_runner(env, "simulate", fast=fast, max_rpc_calls=6)
    r.startup()
    for i in range(5):
        r.process_order(lag_order(n=L2_HEAD, idx=i + 1, plan={"amountIn": 25_000_000 + i}))
    assert r.budget.calls == len(fast.calls) <= 6 and r.budget.refused >= 0
    assert r.m.skipped_rpc_budget >= 1 and r.stop_reason == "rpc_budget_exhausted"


# ---------------------------------------------------------------------------
# fast read endpoint: transport guard rails
# ---------------------------------------------------------------------------
class _Resp:
    def __init__(self, status=200, body=None, headers=None, json_error=False):
        self.status_code, self._body, self.headers, self._json_error = status, body, headers or {}, json_error

    def json(self):
        if self._json_error:
            raise ValueError("no json")
        return self._body


def _capture(monkeypatch, resp):
    import requests

    calls = []

    def fake_post(self, url, **kw):
        calls.append((self, url, kw))
        if isinstance(resp, Exception):
            raise resp
        return resp

    monkeypatch.setattr(requests.Session, "post", fake_post)
    return calls


def test_the_fast_transport_never_follows_redirects_and_ignores_the_proxy_environment(monkeypatch):
    calls = _capture(monkeypatch, _Resp(200, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    monkeypatch.setenv("HTTPS_PROXY", "http://evil.example:3128")
    t = fr.FastHttpTransport(FAST_URL, FAST_HOST, timeout=3.0)
    res = t.post({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []})
    assert res.http_status == 200 and res.body["result"] == "0x1"
    session, url, kw = calls[0]
    assert kw["allow_redirects"] is False and kw["timeout"] == 3.0 and "proxies" not in kw and "verify" not in kw
    assert session.trust_env is False and session.verify is True
    assert url == FAST_URL  # the secret URL is used for the request only
    assert t.url == f"https://{FAST_HOST}/REDACTED" and FAST_KEY not in repr(t) and FAST_KEY not in t.url


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_a_failure_not_followed(monkeypatch, status):
    calls = _capture(monkeypatch, _Resp(status, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    t = fr.FastHttpTransport(FAST_URL)
    with pytest.raises(ls.RpcError, match="http status"):
        ls.Reader(t).call("eth_blockNumber")
    assert all(kw["allow_redirects"] is False for _, _, kw in calls)


def test_transport_failures_report_the_exception_class_only(monkeypatch):
    _capture(monkeypatch, RuntimeError(f"HTTPSConnectionPool(host='{FAST_HOST}'): max retries exceeded with url: /{FAST_KEY}"))
    t = fr.FastHttpTransport(FAST_URL)
    res = t.post({"id": 1})
    assert res.error == "RuntimeError" and res.http_status is None
    with pytest.raises(ls.RpcError) as ei:
        ls.Reader(t).call("eth_blockNumber")
    assert FAST_KEY not in str(ei.value) and FAST_HOST not in str(ei.value)


# ---------------------------------------------------------------------------
# fast read endpoint: the URL never shows up anywhere
# ---------------------------------------------------------------------------
def scan_tree(root: Path, needles) -> List[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            for n in needles:
                if n.encode() in data:
                    hits.append(f"{p}: {n}")
    return hits


def test_the_url_appears_in_no_summary_file_log_repr_or_exception(env, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    fast = fast_node(env)
    r = fast_runner(env, "refuse", fast=fast)
    env.write_orders(*batch(0.2, 0.1))
    assert r.run() == lr.EXIT_OK
    needles = [FAST_KEY, FAST_URL]
    text = json.dumps(r.summary(), default=str) + (r.out_dir / "runner_summary.json").read_text()
    assert not [n for n in needles if n in text] and f"https://{FAST_HOST}/REDACTED" in text
    assert scan_tree(env.tmp, needles) == []
    out = capsys.readouterr()
    assert FAST_KEY not in out.out + out.err and FAST_KEY not in caplog.text
    for obj in (r.cfg, r.fast_limiter, r.budget, r.chain, r.chain.reader, r.m):
        assert FAST_KEY not in repr(obj) and FAST_KEY not in str(obj)


def test_an_exception_that_carries_the_url_is_scrubbed_from_every_file(env):
    class Boom(FakeNode):
        def post(self, payload):
            if payload["method"] == "eth_gasPrice":
                raise RuntimeError(f"surprise: GET {FAST_URL} failed")
            return super().post(payload)

    fast = Boom(estimate=600_000)
    fast.clock = env.clock
    r = fast_runner(env, "simulate", fast=fast)
    env.write_orders(lag_order(n=L2_HEAD, age_s=0.1))
    assert r.run() == lr.EXIT_FAULT and r.stop_reason.startswith("internal_error")
    assert scan_tree(env.tmp, [FAST_KEY, FAST_URL]) == []
    ev = [e for e in read_jsonl(r.out_dir / "runner_events.jsonl") if e["kind"] == "internal_error"][0]
    assert "REDACTED" in ev["error"]


def test_main_scrubs_the_stop_reason_and_every_stderr_line(env, capsys, monkeypatch):
    monkeypatch.setenv(FAST_ENV, FAST_URL)
    argv = ["--orders-file", str(env.orders), "--out-dir", str(env.out), "--tax-cache", str(env.tax), "--limits-file", str(env.limits),
            "--stage", "window", "--eth-usd", "2700", "--kill-file", str(env.kill_file), "--fast-read-endpoint-env", FAST_ENV]

    def fake_run(self):
        self.stop_reason = f"internal_error:RuntimeError: GET {FAST_URL} failed ({FAST_KEY})"
        return 4

    monkeypatch.setattr(lr.LiveRunner, "run", fake_run)
    assert lr.main(argv) == 4
    cap = capsys.readouterr()
    assert FAST_KEY not in cap.out + cap.err and "REDACTED" in cap.out

    def boom(self):
        raise RuntimeError(f"connection to {FAST_URL} failed")

    monkeypatch.setattr(lr.LiveRunner, "run", boom)
    assert lr.main(argv) == lr.EXIT_FAULT
    cap = capsys.readouterr()
    assert FAST_KEY not in cap.out + cap.err and "fatal RuntimeError" in cap.err


def test_scrub_text_redacts_any_chainstack_url_and_known_secrets_but_not_other_text():
    t = lr.scrub_text(f"a https://x.core.chainstack.com/{FAST_KEY} b https://rpc.mainnet.chain.robinhood.com c {FAST_KEY}", [FAST_KEY])
    assert FAST_KEY not in t and "https://x.core.chainstack.com/REDACTED" in t and "https://rpc.mainnet.chain.robinhood.com" in t
    # with NO known secret the URL pattern alone still catches a Chainstack URL
    u = lr.scrub_text(f"boom https://x.core.chainstack.com/{FAST_KEY} end")
    assert FAST_KEY not in u and u == "boom https://x.core.chainstack.com/REDACTED end"


def test_main_never_prints_a_pasted_url(env, capsys):
    rc = lr.main(["--orders-file", str(env.orders), "--out-dir", str(env.out), "--tax-cache", str(env.tax),
                  "--fast-read-endpoint-env", FAST_URL])
    cap = capsys.readouterr()
    assert rc == lr.EXIT_CONFIG and FAST_KEY not in cap.out + cap.err and "https://" not in cap.out + cap.err


# ---------------------------------------------------------------------------
# fast read endpoint: rate limit / 429
# ---------------------------------------------------------------------------
class CountNode:
    """Minimal inner transport for the limiter tests: answers eth_blockNumber, 429 when told to."""

    def __init__(self):
        self.calls = 0
        self.statuses: List[int] = []
        self.last_retry_after: Optional[float] = None

    def post(self, payload):
        self.calls += 1
        code = self.statuses.pop(0) if self.statuses else 200
        return TransportResult(code, {"jsonrpc": "2.0", "id": payload["id"], "result": "0x1"}, None)


def limiter(max_rps=6, **kw):
    clock = SimClock()
    inner = CountNode()
    return fr.RateLimitedTransport(inner, max_rps, clock), inner, clock


def test_default_rate_limit_is_eight_per_second():
    assert fr.DEFAULT_MAX_RPS == 8.0
    lim, inner, clock = limiter(fr.DEFAULT_MAX_RPS)
    assert lim.limit == 8


def test_calls_beyond_the_rate_wait_for_a_slot_and_never_exceed_it_even_while_an_order_is_evaluated():
    lim, inner, clock = limiter(6)
    lim.patient = False  # an order is being evaluated: a local slot is still only waited for, never refused
    t0 = clock.monotonic()
    for _ in range(7):
        lim.post({"id": 1})
    assert inner.calls == 7 and lim.refused == 0 and clock.monotonic() - t0 == pytest.approx(1.0, abs=1e-6)
    # at no instant are there more than 6 requests inside one second
    lim2, inner2, clock2 = limiter(6)
    stamps = []
    orig = inner2.post
    inner2.post = lambda p: (stamps.append(clock2.monotonic()), orig(p))[1]
    for _ in range(40):
        lim2.post({"id": 1})
    assert all(stamps[i + 6] - stamps[i] >= 1.0 - 1e-9 for i in range(len(stamps) - 6))


def test_a_patient_limiter_waits_for_the_slot():
    lim, inner, clock = limiter(2)
    for _ in range(2):
        lim.post({"id": 1})
    t0 = clock.monotonic()
    lim.post({"id": 1})
    assert clock.monotonic() - t0 == pytest.approx(1.0, abs=1e-6) and inner.calls == 3 and lim.slot_waits >= 1


def test_http_429_backs_off_and_an_impatient_call_during_the_backoff_is_refused():
    lim, inner, clock = limiter()
    lim.patient = False
    inner.statuses = [429]
    with pytest.raises(fr.FastRateLimited):
        lim.post({"id": 1})
    assert lim.http_429 == 1 and inner.calls == 1
    with pytest.raises(fr.FastRateLimited):  # still inside the 0.5 s back-off: no network call
        lim.post({"id": 1})
    assert inner.calls == 1
    clock.advance(fr.BACKOFF_BASE_S + 0.01)
    assert lim.post({"id": 1}).http_status == 200 and inner.calls == 2


def test_consecutive_429s_double_the_backoff_up_to_the_cap_and_retry_after_is_honoured():
    lim, inner, clock = limiter()
    lim.patient = False
    waits = []
    for _ in range(6):
        inner.statuses = [429]
        t0 = lim._backoff_until
        with pytest.raises(fr.FastRateLimited):
            lim.post({"id": 1})
        waits.append(round(lim._backoff_until - clock.monotonic(), 3))
        clock.advance(10)
    assert waits == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0]
    lim2, inner2, clock2 = limiter()
    lim2.patient = False
    inner2.statuses, inner2.last_retry_after = [429], 3.0
    with pytest.raises(fr.FastRateLimited):
        lim2.post({"id": 1})
    assert lim2._backoff_until - clock2.monotonic() == pytest.approx(3.0, abs=1e-6)


def test_a_patient_limiter_retries_a_429_then_gives_up():
    lim, inner, clock = limiter()
    inner.statuses = [429, 429]
    t0 = clock.monotonic()
    assert lim.post({"id": 1}).http_status == 200 and inner.calls == 3 and clock.monotonic() - t0 >= 1.5
    inner.statuses = [429] * 20
    with pytest.raises(fr.FastRateLimited):
        lim.post({"id": 1})
    assert lim.http_requests <= 3 + fr.PATIENT_MAX_ATTEMPTS


def test_a_success_resets_the_backoff_streak():
    lim, inner, clock = limiter()
    inner.statuses = [429, 200]
    lim.post({"id": 1})
    assert lim._streak == 0


def test_an_order_that_is_rate_limited_is_skipped_and_never_goes_to_the_public_rpc(env):
    fast = fast_node(env)
    public = FakeNode()
    r = fast_runner(env, "simulate", node=public, fast=fast)
    r.startup()
    env.clock.advance(1.5)  # (the startup burst has left the limiter window)
    orig = fast.post
    fast.post = lambda p: TransportResult(429, {"jsonrpc": "2.0", "id": p["id"], "error": {"message": "too many"}}, None) \
        if p["method"] == "eth_blockNumber" else orig(p)
    o = lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1)
    r.process_order(o)
    assert r.m.skipped_fast_rate_limited == 1 and r.m.would_send == 0 and r.exit_code == lr.EXIT_OK
    assert outcomes(r)[-1]["outcome"] == "skipped_fast_rate_limited" and outcomes(r)[-1]["order_id"] == oid(o)
    assert r.fast_limiter.patient is True  # restored for the next phase
    assert public.calls == []
    s = r.summary()
    assert s["rejections"]["skipped_fast_rate_limited"] == 1 and s["fast_read"]["skipped_fast_rate_limited"] == 1
    assert s["fast_read"]["http_429"] == 1


def live_fast(env, tmp_path, monkeypatch, **over):
    monkeypatch.delenv("RH_SHADOW_RPC_HTTP_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_SECRETS_FILE", raising=False)
    sec = tmp_path / "shadow.env"
    sec.write_text(f"RH_SHADOW_RPC_HTTP_URL={FAST_URL}\n")
    fast = fast_node(env)
    fast.auto_receipt = True
    fast.executor, fast.runtime_code, fast.owner = EXECUTOR, load_build_pins().runtime, env.signer_address
    send = FakeSend(fast)
    r = env.runner("live", FakeNode(), send=send, fast_transport=fast, fast_read_secrets_file=sec, max_rpc_calls=500, **over)
    r.fast, r.send = fast, send
    return r


def after_startup_429(r, env, methods, times=None):
    """After startup: the fast endpoint answers 429 to `methods` (`times` times, None = always)."""
    fast = r.fast
    orig, hits = fast.post, []

    def post(p):
        if p["method"] in methods and (times is None or len(hits) < times):
            hits.append(1)
            return TransportResult(429, None, None)
        return orig(p)

    r.startup()
    env.clock.advance(1.5)  # (the startup burst has left the limiter window)
    fast.post = post
    return hits


def test_a_429_before_the_charge_skips_the_order_for_free_in_refuse_mode(env):
    fast = fast_node(env)
    r = fast_runner(env, "refuse", fast=fast)
    orig = fast.post
    r.startup()
    env.clock.advance(1.5)
    fast.post = lambda p: TransportResult(429, None, None) if p["method"] == "eth_getTransactionCount" else orig(p)
    r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.m.skipped_fast_rate_limited == 1 and r.m.refused_at_send_raw == 0
    assert r.submitter.in_flight is None and r.submitter.halted is None and r.fast_limiter.patient is True
    j = outcomes(r)[-1]
    assert j["outcome"] == "skipped_fast_rate_limited" and j["stage"] == "before_charge"
    assert r.public.calls == []


def test_a_429_before_the_charge_in_live_mode_releases_the_reservation_and_sends_nothing(env, tmp_path, monkeypatch):
    r = live_fast(env, tmp_path, monkeypatch)
    after_startup_429(r, env, {"eth_getTransactionCount"})
    r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.m.skipped_fast_rate_limited == 1 and r.m.sent == 0 and r.send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []
    assert r.submitter.in_flight is None and r.stop_reason is None and r.exit_code == lr.EXIT_OK


def test_the_receipt_wait_is_patient_a_429_there_is_waited_out(env, tmp_path, monkeypatch):
    r = live_fast(env, tmp_path, monkeypatch)
    hits = after_startup_429(r, env, {"eth_getTransactionReceipt"}, times=2)
    r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert len(hits) == 2 and r.m.sent == 1 and r.m.settled["success"] == 1 and r.m.skipped_fast_rate_limited == 0
    assert r.fast_limiter.patient is True and r.fast_limiter.http_429 == 2


def test_a_429_that_never_ends_during_the_receipt_wait_is_never_swallowed_as_a_skip(env, tmp_path, monkeypatch):
    r = live_fast(env, tmp_path, monkeypatch)
    after_startup_429(r, env, {"eth_getTransactionReceipt"})
    with pytest.raises(fr.FastRateLimited):
        r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.m.sent == 1 and r.m.skipped_fast_rate_limited == 0 and r._awaiting_receipt is False
    assert r.ledger.in_flight()  # the tx stays an unresolved in-flight order (a human / the next start settles it)
    assert r.fast_limiter.patient is True


def test_through_run_a_receipt_429_storm_stops_fail_closed(env, tmp_path, monkeypatch):
    r = live_fast(env, tmp_path, monkeypatch)
    fast = r.fast
    orig = fast.post
    state = {"armed": False}
    real_startup = r.startup
    r.startup = lambda: (real_startup(), state.update(armed=True), env.clock.advance(1.5))[0]
    fast.post = lambda p: TransportResult(429, None, None) if (state["armed"] and p["method"] == "eth_getTransactionReceipt") else orig(p)
    env.write_orders(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() + 1.4))
    r.tailer = lr.OrderTailer(env.orders, start_at_end=False)
    assert r.run() == lr.EXIT_FAULT and r.stop_reason.startswith("internal_error") and r.m.sent == 1


# ---------------------------------------------------------------------------
# the margins are re-checked right before the charge (after the submitter's own reads)
# ---------------------------------------------------------------------------
def test_deadline_margin_is_rechecked_before_the_charge(env):
    node = FakeNode()
    send = FakeSend(node)
    r = env.runner("refuse", node, send=send)
    r.startup()
    orig = node.post

    def slow_nonce(p):
        if p["method"] == "eth_getTransactionCount":
            env.clock.advance(1.6)  # the submitter's nonce read takes 1.6 s: 3.0 - 1.6 = 1.4 s left < 1.5
        return orig(p)

    node.post = slow_nonce
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and r.m.refused_at_send_raw == 0 and send.payloads == []
    j = outcomes(r)[-1]
    assert j["outcome"] == "skipped_window_margin" and j["stage"] == "before_charge" and j["deadline_margin_s"] == pytest.approx(1.4, abs=1e-3)
    assert r.submitter.in_flight is None and r.submitter.halted is None and r.submitter.seen_order_ids == []


def test_exactly_the_minimum_deadline_margin_before_the_charge_is_enough(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(node))
    r.startup()
    orig = node.post
    node.post = lambda p: (env.clock.advance(1.5), orig(p))[1] if p["method"] == "eth_getTransactionCount" else orig(p)
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.refused_at_send_raw == 1 and r.m.skipped_window_margin == 0


def test_block_margin_is_rechecked_against_the_submitters_own_fresher_head(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD, L2_HEAD, L2_HEAD + 20]  # runner head, pre-send, margin head, then the SUBMITTER's own read: +20
    send = FakeSend(node)
    r = env.runner("refuse", node, send=send)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and send.payloads == [] and r.submitter.in_flight is None
    j = outcomes(r)[-1]
    assert j["stage"] == "before_charge" and j["block_margin"] == 5 and j["min_block_margin"] == 15
    assert r._max_head == L2_HEAD + 20


def test_a_live_margin_skip_before_the_charge_reserves_nothing(env):
    node = FakeNode(estimate=600_000)
    node.block_seq = [L2_HEAD, L2_HEAD, L2_HEAD, L2_HEAD + 20]
    node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and r.m.sent == 0 and send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []


def test_a_rate_limited_startup_is_a_startup_failure_not_a_crash(env):
    fast = fast_node(env)
    r = fast_runner(env, "simulate", fast=fast)
    fast.post = lambda p: TransportResult(429, None, None)
    assert r.run() == lr.EXIT_STARTUP and "rate limited" in r.stop_reason


def test_startup_is_patient_even_with_a_tiny_rate_limit(env):
    fast = fast_node(env)
    fast.executor, fast.runtime_code, fast.owner = EXECUTOR, load_build_pins().runtime, env.signer_address
    r = fast_runner(env, "dry_sign", fast=fast, executor_address=EXECUTOR, fast_read_max_rps=2)
    t0 = env.clock.monotonic()
    r.startup()  # ~8 reads at 2 per second: waits for slots instead of failing
    assert env.clock.monotonic() - t0 >= 2.0 and r.stop_reason is None


# ---------------------------------------------------------------------------
# safety: the module holds no key / send tokens
# ---------------------------------------------------------------------------
def test_the_fast_module_has_no_send_or_signing_tokens():
    text = (Path(fr.__file__)).read_text(encoding="utf-8").lower()
    for tok in ("eth_send" + "rawtransaction", "eth_send" + "transaction", "private" + "_key", "sign_" + "transaction", "eth_" + "account"):
        assert tok not in text
