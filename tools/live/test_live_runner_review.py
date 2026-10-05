"""Final safety review (REQUEST_CHANGES @61d78f8): tests for the runner-side fixes -- MAJOR-1 (window), MAJOR-2 (state dir /
stage), MAJOR-3 (approved limits, spend cap), the m4-m11 minors and the surviving-mutant gaps. Offline, like the rest."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live import test_live_runner as T  # helpers only (no test function is imported by name)
from tools.live._live_run_test_support import (
    EXECUTOR, GAS_PRICE, L2_HEAD, NOW, Env, FakeNode, FakeSend, make_order, tax_cache_at,
)
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata

ROOT = Path(__file__).resolve().parent.parent.parent
read_jsonl, summary, lag_order, REV = T.read_jsonl, T.summary, T.lag_order, T.REV


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def spy_submit(r):
    seen = {}
    real = r.submitter.submit

    def spy(calldata, **kw):
        seen["calldata"], seen["kw"] = calldata, kw
        return real(calldata, **kw)

    r.submitter.submit = spy
    return seen


def advance_on_latest_call(env, node, nth, seconds):
    """Advances the simulated clock during the nth head-pinned eth_call (1 = the informational one, 2 = the pre-send gate;
    the call at the quote block N, which always comes first, is not counted)."""
    st = {"n": 0}

    def hook(tx, blk):
        st["n"] += 1
        if st["n"] == nth + 1:
            env.clock.advance(seconds)
        return None

    node.call_hook = hook


# ---------------------------------------------------------------------------
# MAJOR-1: the window that is SIGNED
# ---------------------------------------------------------------------------
def test_the_signed_plan_is_rebuilt_from_the_presend_head_and_the_signing_time(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD + 7]  # first read, then (pre-send + margin reads) 7 blocks later
    advance_on_latest_call(env, node, 1, 1.0)  # a second passes before the pre-send rebuild
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    seen = spy_submit(r)
    r.process_order(lag_order(n=L2_HEAD))
    d = decode_execute_arb_calldata(seen["calldata"])
    assert d["maxBlockNumber"] == (L2_HEAD + 7) + 25  # max(N, newest head) + slack_blocks; NOT first head + 25
    assert d["deadline"] == int(NOW + 1.0) + 3  # signing-time clock + slack_seconds; NOT the earlier plan's NOW + 3
    assert seen["kw"]["current_block"] == L2_HEAD + 7 and r.m.signed == 1


def test_window_margin_is_measured_at_signing_time_and_summarised(env):
    node = FakeNode()
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    r.write_summary()
    w = summary(r)["window_margin"]
    assert w["block_margin"]["n"] == 1 and w["block_margin"]["p50"] == 25.0
    assert w["deadline_margin_s"]["p50"] == pytest.approx(3.0)
    assert w["min_block_margin"] == 15 and w["min_deadline_margin_s"] == 1.5 and w["skipped_window_margin"] == 0


def test_too_few_blocks_left_at_signing_time_is_skipped_window_margin(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD, L2_HEAD + 20]  # the margin head read has run ahead: 25 - 20 = 5 blocks left
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and r.m.signed == 0
    j = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert j["outcome"] == "skipped_window_margin" and j["block_margin"] == 5 and j["min_block_margin"] == 15
    r.write_summary()
    s = summary(r)
    assert s["rejections"]["skipped_window_margin"] == 1 and s["window_margin"]["block_margin"]["min"] == 5.0


def test_exactly_the_minimum_block_margin_is_enough(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD, L2_HEAD + 10]  # 25 - 10 = 15 left == the minimum
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.signed == 1 and r.m.skipped_window_margin == 0


def test_too_little_deadline_left_at_signing_time_is_skipped_window_margin(env):
    node = FakeNode()
    advance_on_latest_call(env, node, 2, 1.6)  # the pre-send gate call takes 1.6 s: 3.0 - 1.6 = 1.4 s left < 1.5
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and r.m.signed == 0
    j = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert j["outcome"] == "skipped_window_margin" and j["deadline_margin_s"] == pytest.approx(1.4, abs=1e-3)


def test_exactly_the_minimum_deadline_margin_is_enough(env):
    node = FakeNode()
    advance_on_latest_call(env, node, 2, 1.5)  # 3.0 - 1.5 = exactly 1.5 s left
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.signed == 1 and r.m.skipped_window_margin == 0


def test_a_margin_skip_in_live_reserves_nothing_and_keeps_the_order_budget(env):
    node = FakeNode(estimate=600_000)
    r, node, send = T.live(env, node)
    r.startup()
    node.block_seq = [L2_HEAD, L2_HEAD, L2_HEAD + 20]
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_window_margin == 1 and send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []


def test_the_reservation_carries_the_target_block_of_the_signed_window(env):
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    r, node, send = T.live(env, node)
    r.startup()
    seen = {}
    send.on_send = lambda raw: seen.update(r.governor.state.pending_orders[next(iter(r.governor.state.pending_orders))])
    node.block_seq = [L2_HEAD, L2_HEAD + 3]
    r.process_order(lag_order(n=L2_HEAD))
    assert seen["target_block"] == (L2_HEAD + 3) + 25  # the window actually signed, not the first plan's


def test_plan_slack_must_exceed_the_presend_margins(env):
    with pytest.raises(lr.ConfigError, match="skipped_window_margin"):
        env.runner("dry_sign", FakeNode(), min_block_margin=25)  # slack_blocks is 25 (slack must stay > margin)
    with pytest.raises(lr.ConfigError, match="skipped_window_margin"):
        env.runner("dry_sign", FakeNode(), min_deadline_margin_s=3.0)  # slack_seconds is 3
    env.runner("simulate", FakeNode(), min_block_margin=100)  # simulate signs nothing: no constraint


def test_margin_options_are_validated_and_exposed():
    a = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t", "--min-block-margin", "12",
                                          "--min-deadline-margin-s", "2"])
    c = lr.config_from_args(a)
    assert c.min_block_margin == 12 and c.min_deadline_margin_s == 2.0
    d = lr.config_from_args(lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t"]))
    assert d.min_block_margin == 15 and d.min_deadline_margin_s == 1.5


# ---------------------------------------------------------------------------
# MAJOR-2: --state-dir, stage persisted, first-run flag
# ---------------------------------------------------------------------------
def mk(env, node=None, mode="live", **over):
    node = node or FakeNode(estimate=600_000)
    node.auto_receipt = True
    over.setdefault("max_rpc_calls", 500)
    over.setdefault("max_runtime_s", 0.5)
    return env.runner(mode, node, send=FakeSend(node), **over)


def test_state_dir_is_required_absolute_and_hosts_every_state_file(env):
    r = mk(env)
    root = env.tmp / "state"
    assert r.state_root == root and (root / "runner_state.json").is_file()
    assert (root / "governor" / "governor_state.json").is_file() and (root / "submitter_state.json").is_file()
    assert json.loads((root / "runner_state.json").read_text())["stage"] == "canary"
    assert r.cfg.out_dir != root and not (env.out / "governor").exists() and not (env.out / "ledger").exists()  # out-dir: reports only
    r.submitter.close()


def test_a_missing_state_dir_is_refused_without_first_run(env):
    with pytest.raises(lr.ConfigError, match="does not exist"):
        mk(env, first_run=False)
    assert not (env.tmp / "state").exists()  # nothing was created behind the operator's back


def test_first_run_refuses_a_non_empty_state_dir_and_a_window_start(env):
    r = mk(env)
    r.submitter.close()
    with pytest.raises(lr.ConfigError, match="not a first run"):
        mk(env, first_run=True, out_dir=env.tmp / "o2")
    with pytest.raises(lr.ConfigError, match="--stage canary"):
        mk(env, state_dir=env.tmp / "fresh", first_run=True, stage="window", out_dir=env.tmp / "o3")


@pytest.mark.parametrize("victim", ["runner_state.json", "governor/governor_state.json", "submitter_state.json"])
def test_a_deleted_state_file_is_never_silently_recreated(env, victim):
    r = mk(env)
    r.submitter.close()
    (env.tmp / "state" / victim).unlink()
    with pytest.raises(lr.ConfigError, match="state file.*missing") as ei:
        mk(env, first_run=False, out_dir=env.tmp / "o2")
    assert victim.split("/")[-1] in str(ei.value)
    assert not (env.tmp / "state" / victim).exists()  # still gone: counters were not reset


def test_a_second_run_reuses_the_same_state_with_a_fresh_out_dir(env):
    r = mk(env)
    r.submitter.close()
    r2 = mk(env, first_run=False, out_dir=env.tmp / "o_new")
    assert r2.state_root == r.state_root and r2.out_dir != r.out_dir
    r2.submitter.close()


def run_canary_with_one_order(env):
    node = FakeNode(estimate=600_000)
    r = mk(env, node, stage="canary", max_orders=1, out_dir=env.tmp / "canary_out")
    r.startup()
    r.process_order(make_order(idx=900, plan={"amountIn": 24_000_000}))
    assert r.m.sent == 1 and r.m.settled
    r.submitter.close()
    return r


def test_window_is_refused_until_the_canary_budget_is_used_and_settled(env):
    r = mk(env)  # first-ever run: canary, no order sent
    r.submitter.close()
    rw = mk(env, first_run=False, stage="window", max_orders=5, out_dir=env.tmp / "ow")
    assert rw.run() == lr.EXIT_STARTUP and "stage_transition" in rw.stop_reason
    assert json.loads((env.tmp / "state" / "runner_state.json").read_text())["stage"] == "canary"  # not promoted


def test_window_after_a_used_canary_is_promoted_and_cannot_go_back(env):
    mk(env).submitter.close()
    run_canary_with_one_order(env)
    rw = mk(env, first_run=False, stage="window", max_orders=5, out_dir=env.tmp / "ow")
    assert rw.run() == lr.EXIT_OK
    st = json.loads((env.tmp / "state" / "runner_state.json").read_text())
    assert st["stage"] == "window" and [h["stage"] for h in st["history"]] == ["canary", "window"]
    rc = mk(env, first_run=False, stage="canary", max_orders=1, out_dir=env.tmp / "oc")
    assert rc.run() == lr.EXIT_STARTUP and "no rollback" in rc.stop_reason


def test_the_window_budget_accumulates_on_top_of_the_canary_not_reset(env):
    mk(env).submitter.close()
    run_canary_with_one_order(env)
    node = FakeNode(estimate=600_000)
    rw = mk(env, node, first_run=False, stage="window", max_orders=5, out_dir=env.tmp / "ow")
    rw.startup()
    assert rw.governor.state.orders_total == 1 and rw.submitter.n_sent == 1  # the canary's order is still counted
    rw.process_order(make_order(idx=2))
    assert rw.governor.state.orders_total == 2  # cumulative: 1 (canary) + 1, not reset to 1
    rw.submitter.close()


def test_the_submitter_cannot_have_sent_more_than_the_governor_booked(env):
    mk(env).submitter.close()
    run_canary_with_one_order(env)
    gp = env.tmp / "state" / "governor" / "governor_state.json"
    d = json.loads(gp.read_text())
    d["orders_total"] = 0  # a restored-from-backup / edited Governor state
    gp.write_text(json.dumps(d))
    r = mk(env, first_run=False, stage="window", max_orders=5, out_dir=env.tmp / "ow")
    assert r.run() == lr.EXIT_STARTUP and "submitter_sent_le_governor_orders" in r.stop_reason


def test_summary_records_state_dir_stage_and_the_limits_file_hash(env):
    r = mk(env)
    r.write_summary()
    s = summary(r)
    assert s["limits_sha256"] == hashlib.sha256(env.limits.read_bytes()).hexdigest() and s["limits_approved"] is True
    assert s["state_dir"] == str(env.tmp / "state") and s["stage_state"] == "canary"
    r.submitter.close()


# ---------------------------------------------------------------------------
# MAJOR-3: approved limits are strict; the spend cap
# ---------------------------------------------------------------------------
def test_live_refuses_an_approved_file_with_a_zero_baseline(env):
    text = env.limits.read_text().replace("stop_loss_baseline_usd = 27.0", "stop_loss_baseline_usd = 0.0")
    env.limits.write_text(text)
    with pytest.raises(lr.ConfigError, match="stop_loss_baseline_usd"):
        mk(env)


def test_default_max_spend_is_1e15_and_may_not_exceed_the_startup_balance(env):
    assert lr.RunnerConfig(mode="simulate", orders_path=Path("x"), out_dir=Path("o"), tax_cache_path=Path("t")).max_spend_wei == 10**15
    assert lr.build_arg_parser().get_default("max_spend_wei") == 10**15
    node = FakeNode(estimate=600_000, balance=8 * 10**14)  # above the 5e14 floor, below the 1e15 default spend cap
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    assert r.run() == lr.EXIT_STARTUP and "max_spend_within_balance" in r.stop_reason
    node2 = FakeNode(estimate=600_000, balance=8 * 10**14)
    r2 = env.runner("live", node2, send=FakeSend(node2), max_rpc_calls=500, max_spend_wei=7 * 10**14, out_dir=env.tmp / "o2",
                    state_dir=env.tmp / "st2", max_runtime_s=0.5)
    assert r2.run() == lr.EXIT_OK


# ---------------------------------------------------------------------------
# m4: receipt timeout vs the reservation TTL; reconcile BEFORE the TTL expiry
# ---------------------------------------------------------------------------
def test_receipt_timeout_must_be_shorter_than_the_reservation_ttl(env):
    with pytest.raises(lr.ConfigError, match="reservation TTL"):
        mk(env, receipt_timeout_s=120.0)  # the fixture's TTL is 120 s
    mk(env, receipt_timeout_s=119.0, state_dir=env.tmp / "ok").submitter.close()


def test_startup_reconciles_a_receipt_before_the_governor_expires_the_stale_reservation(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=1.0)  # no receipt arrives
    env.write_orders(make_order())
    r.run()
    inflight = r.ledger.in_flight()[0]
    txh = inflight["tx_hash"]
    r.submitter.close()
    env.clock.advance(10_000)  # far beyond the reservation TTL while the process was down
    node2 = FakeNode(estimate=600_000)
    node2.receipts[txh] = node2.build_receipt(txh)
    r2 = env.runner("live", node2, send=FakeSend(node2), max_rpc_calls=500, out_dir=env.tmp / "o2", max_runtime_s=0.5)
    r2.startup()
    g = r2.governor.state
    assert g.expired_unknown_count == 0, "the reservation was booked as expired-unknown BEFORE the receipt was reconciled"
    assert g.daily_gas_wei_used == node2.receipt_gas_used * GAS_PRICE and g.pending_orders == {}
    assert r2.ledger.get(inflight["order_id"])["state"] == "settled"
    r2.submitter.close()


def test_the_governor_ttl_is_restored_after_the_reconcile(env):
    r = mk(env)
    r.startup()
    assert r.governor.config.reservation_ttl_seconds == 120.0
    r.submitter.close()


# ---------------------------------------------------------------------------
# m5: the submitter's own in_flight record is recovered; an uncharged reservation is freed; the rest needs a human
# ---------------------------------------------------------------------------
def test_a_crash_after_the_broadcast_is_recovered_from_the_submitters_state(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    real_bind = r.ledger.bind_tx

    def boom(*a, **k):
        raise lr.LedgerError("disk full (test)")

    r.ledger.bind_tx = boom  # the process "dies" between the broadcast and the ledger binding
    env.write_orders(make_order())
    r.run()
    assert r.submitter.in_flight is not None and r.ledger.in_flight()[0]["state"] == "reserved"  # unbound in the ledger
    oid, txh = r.submitter.in_flight["order_id"], r.submitter.in_flight["tx_hash"]
    r.submitter.close()
    node2 = FakeNode(estimate=600_000)
    node2.receipts[txh] = node2.build_receipt(txh)
    r2 = env.runner("live", node2, send=FakeSend(node2), max_rpc_calls=500, out_dir=env.tmp / "o2", max_runtime_s=0.5)
    assert r2.run() == lr.EXIT_OK
    assert r2.ledger.get(oid)["state"] == "settled" and r2.ledger.get(oid)["tx_hash"] == txh
    assert r2.submitter.in_flight is None and r2.submitter.halted is None and r2.unresolved == []
    assert r2.governor.state.pending_orders == {}
    del real_bind


def test_without_a_receipt_the_submitters_in_flight_blocks_startup_for_a_human(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=1.0)
    env.write_orders(make_order())
    r.run()
    r.submitter.close()
    r2 = env.runner("live", FakeNode(estimate=600_000), send=FakeSend(), max_rpc_calls=500, out_dir=env.tmp / "o2")
    assert r2.run() == lr.EXIT_STARTUP and "no_unresolved_in_flight" in r2.stop_reason
    assert r2.unresolved and r2.submitter.in_flight is not None  # untouched: nothing guessed


def test_an_uncharged_reservation_left_by_a_crash_is_released_at_startup(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    r.ledger.register_order("lr-crash-1", gas_wei_estimate=10**13, worst_loss_usd=0.05, target_block=L2_HEAD + 25)
    assert "lr-crash-1" in r.governor.state.pending_orders  # runner reserved, then died before submit()
    r.submitter.close()
    r2 = env.runner("live", FakeNode(estimate=600_000), send=FakeSend(), max_rpc_calls=500, out_dir=env.tmp / "o2", max_runtime_s=0.5)
    assert r2.run() == lr.EXIT_OK
    assert r2.governor.state.pending_orders == {} and r2.governor.state.orders_total == 0  # nothing on chain: budget returned
    assert "startup_released_uncharged_reservation" in [e["kind"] for e in read_jsonl(r2.out_dir / "runner_events.jsonl")]


# ---------------------------------------------------------------------------
# m6 / m7 / m9 / m10 / m11
# ---------------------------------------------------------------------------
def test_the_governor_uses_the_shared_fail_closed_kill_check(env):
    r = env.runner("simulate", FakeNode())
    assert r.governor.config.kill_switch_fail_closed is True
    import shutil

    shutil.rmtree(env.kill_file.parent)  # the kill file's directory vanishes: fail closed in the runner AND the Governor
    from tools.live._live_run_test_support import Env as _E  # noqa: F401

    d = r.governor.evaluate(lr.GovOrder(flashloan_amount_wei=1, flashloan_asset=USDG_ADDR.lower(), gas_estimate_units=1,
                                       gas_price_wei=1, gas_cost_usd=0.0), "k1")
    assert d.checks["kill_switch"] is False
    assert lr.kill_file_present(env.kill_file) is True


def test_in_flight_worst_loss_is_priced_from_the_gas_limit_that_is_signed(env):
    node = FakeNode(estimate=500_000)
    r, node, send = T.live(env, node)
    r.startup()
    seen = {}
    real = r.ledger.register_order

    def spy(oid, **kw):
        seen.update(kw)
        return real(oid, **kw)

    r.ledger.register_order = spy
    r.process_order(make_order(idx=1))
    gas_limit = -(-500_000 * 13 // 10)  # ceil(estimate x 1.3)
    max_fee = 2 * GAS_PRICE
    assert seen["gas_wei_estimate"] == gas_limit * max_fee != 700_000 * max_fee
    assert seen["worst_loss_usd"] == pytest.approx(gas_limit * max_fee / 1e18 * 2700.0)


def test_the_signer_whitelist_only_gets_tokens_with_a_fresh_zero_tax_entry(env):
    other_ok, other_taxed, other_stale = ("0x" + c * 40 for c in "abc")
    cache = tax_cache_at(NOW, tokens=[WETH_ADDR, USDG_ADDR, other_ok])
    cache["tax_results"].update(tax_cache_at(NOW, tokens=[other_taxed], deficit=25.0)["tax_results"])
    cache["tax_results"].update(tax_cache_at(NOW, tokens=[other_stale], age=10 * 24 * 3600)["tax_results"])
    env.tax.write_text(json.dumps(cache))
    r = env.runner("dry_sign", FakeNode(), send=FakeSend())
    toks = r.signer._tokens
    assert other_ok in toks and other_taxed not in toks and other_stale not in toks
    assert WETH_ADDR.lower() in toks and USDG_ADDR.lower() in toks


def test_a_token_with_a_measured_tax_on_any_leg_is_excluded_even_if_another_leg_is_clean(env):
    tok = "0x" + "d" * 40
    cache = tax_cache_at(NOW, tokens=[WETH_ADDR, USDG_ADDR, tok])
    key = next(k for k in cache["tax_results"] if k.startswith(tok) and "V2_PAIR" in k)
    cache["tax_results"][key]["deficit_bps"] = 12.0
    env.tax.write_text(json.dumps(cache))
    assert tok not in env.runner("dry_sign", FakeNode(), send=FakeSend()).signer._tokens


def test_startup_clock_check_is_asymmetric_1s_behind_5s_ahead(env):
    # delta = chain time minus local time (seconds): > 0 means the local clock is BEHIND the chain
    for i, (delta, ok) in enumerate(((0, True), (1, True), (4, False), (-4, True), (-6, False))):
        node = FakeNode()
        node.block_ts = int(env.clock.utc_epoch()) + delta  # (the simulated clock moves between runs)
        r = env.runner("dry_sign", node, send=FakeSend(), out_dir=env.tmp / f"o{i}", max_runtime_s=0.2)
        code = r.run()
        if ok:
            assert "clock_skew" not in (r.stop_reason or ""), (delta, r.stop_reason)
        else:
            assert code == lr.EXIT_STARTUP and "clock_skew" in r.stop_reason, delta


def test_clock_thresholds_are_cli_options_validated_and_in_the_summary(env):
    a = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t"])
    assert a.max_clock_behind_s == 1.0 and a.max_clock_ahead_s == 5.0
    b = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t", "--max-clock-behind-s", "0.5",
                                          "--max-clock-ahead-s", "9"])
    c = lr.config_from_args(b)
    assert c.max_clock_behind_s == 0.5 and c.max_clock_ahead_s == 9.0
    for bad in (-1.0, float("nan"), float("inf"), 4000):
        with pytest.raises(lr.ConfigError, match="max-clock"):
            lr.validate_config(env.cfg("simulate", max_clock_behind_s=bad))
        with pytest.raises(lr.ConfigError, match="max-clock"):
            lr.validate_config(env.cfg("simulate", max_clock_ahead_s=bad))
    # the thresholds really are the configured ones: 3 s behind passes with --max-clock-behind-s 4, 1.5 s behind fails with 1.0
    node = FakeNode()
    node.block_ts = int(env.clock.utc_epoch()) + 3
    r = env.runner("dry_sign", node, send=FakeSend(), max_clock_behind_s=4.0, max_runtime_s=0.2)
    r.run()
    assert "clock_skew" not in (r.stop_reason or "")
    r.write_summary()
    pp = summary(r)["plan_params"]
    assert pp["max_clock_behind_s"] == 4.0 and pp["max_clock_ahead_s"] == 5.0
    node2 = FakeNode()
    node2.block_ts = int(env.clock.utc_epoch()) + 2
    r2 = env.runner("dry_sign", node2, send=FakeSend(), out_dir=env.tmp / "o2", max_runtime_s=0.2)
    assert r2.run() == lr.EXIT_STARTUP and "clock_skew" in r2.stop_reason
    node3 = FakeNode()
    node3.block_ts = int(env.clock.utc_epoch()) - 7
    r3 = env.runner("dry_sign", node3, send=FakeSend(), out_dir=env.tmp / "o3", max_clock_ahead_s=8.0, max_runtime_s=0.2)
    r3.run()
    assert "clock_skew" not in (r3.stop_reason or "")


def test_clock_skew_is_not_checked_when_nothing_can_be_signed_and_the_method_is_read_only(env):
    node = FakeNode()
    node.block_ts = int(NOW) + 3600
    r = env.runner("simulate", node)
    assert r.run() == lr.EXIT_OK and "eth_getBlockByNumber" not in node.methods()
    assert "eth_getBlockByNumber" in ls.READ_ONLY_METHODS


@pytest.mark.parametrize("bad", [0.99, 0.0, float("nan"), -2.0])
def test_fee_and_gas_multipliers_below_one_are_refused(env, bad):
    for field in ("max_fee_multiplier", "gas_limit_multiplier"):
        with pytest.raises(lr.ConfigError, match="multiplier"):
            lr.validate_config(env.cfg("simulate", **{field: bad}))


# ---------------------------------------------------------------------------
# m8: RUNBOOK == code
# ---------------------------------------------------------------------------
def test_runbook_matches_the_state_dir_and_rpc_numbers_of_the_code():
    text = (ROOT / "tools" / "live" / "RUNBOOK_MICROLIVE_CN.md").read_text(encoding="utf-8")
    assert "--state-file" not in text and "--state-dir" in text and "--first-run" in text and "STATE=" in text
    per_order = lr.CALLS_PER_ORDER["live"] + 1 + lr.LIVE_RECEIPT_CALL_ALLOWANCE  # also_latest on
    assert f"{per_order} 次" in text
    win = re.search(r"--max-orders 20 --max-rpc-calls (\d+)", text)
    assert win and int(win.group(1)) >= per_order * 20 + 30  # 20 orders x the per-order reservation, plus startup


# ---------------------------------------------------------------------------
# surviving mutants of the review: R06, A01, A02, B13, R09, R14, B16, B10, B11
# ---------------------------------------------------------------------------
from tools.live import live_submit_adapter as adapter  # noqa: E402


def test_the_governor_gets_the_eoa_equity_in_usd_for_the_baseline_drawdown_R06(env):
    r, node, send = T.live(env, FakeNode(estimate=600_000, balance=10**16))
    r.startup()
    seen = {}
    real = r.governor.evaluate

    def spy(order, oid, **kw):
        seen.update(kw)
        return real(order, oid, **kw)

    r.governor.evaluate = spy
    r.process_order(make_order(idx=1))
    assert seen["eoa_balance_wei"] == 10**16
    assert seen["eoa_equity_usd"] == pytest.approx(10**16 / 1e18 * 2700.0)  # 27.0 USD, not a unit slip


def test_a_halt_after_the_broadcast_keeps_the_in_flight_tx_and_its_reservation_A01(env):
    node = FakeNode(estimate=600_000)
    send = FakeSend(node)
    send.transport_error = "ConnectError"  # the broadcast outcome is AMBIGUOUS: the tx may be on chain
    r = env.runner("live", node, send=send, max_rpc_calls=500)
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.exit_code == lr.EXIT_FAULT and r.stop_reason == "submitter_halted"
    assert r.submitter.halted and r.submitter.in_flight is not None
    assert len(r.unresolved) == 1 and r.unresolved[0]["state"] == "in_flight_at_halt"
    entry = r.ledger.in_flight()[0]
    assert entry["state"] == "submitted" and entry["tx_hash"] == r.submitter.in_flight["tx_hash"]  # bound, NOT released
    assert r.governor.state.pending_orders  # the Governor still holds the reservation


def test_a_refusal_inside_send_raw_after_the_charge_is_halted_after_charge_not_free_A02(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    r.startup()

    def refuse(signed, options=None):
        raise ls.SendRefused("refused at the broadcast point (test)")

    r.submitter._sub._send_raw = refuse
    r.process_order(make_order(idx=1))
    assert read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["outcome"] == adapter.HALTED_AFTER_CHARGE
    assert r.exit_code == lr.EXIT_FAULT and r.stop_reason == "send_refused_after_charge"
    assert r.submitter.halted == "send_refused_after_charge" and r.submitter.in_flight is not None
    assert r.governor.state.pending_orders and len(r.unresolved) == 1  # the charge is booked: a human must look


def test_a_halt_before_any_charge_releases_the_runners_prereservation_B13(env, monkeypatch):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    r.startup()
    monkeypatch.setattr(r.submitter, "submit", lambda *a, **k: adapter.AdapterOutcome(adapter.HALTED, error="read failed", in_flight=None))
    r.process_order(make_order(idx=1))
    assert r.exit_code == lr.EXIT_FAULT and r.stop_reason == "submitter_halted"
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0  # nothing was charged: released
    assert r.ledger.in_flight() == [] and r.unresolved == []


def test_the_receipt_wait_never_polls_an_exhausted_budget_R14(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=5.0)
    r.startup()
    real = r.submitter.submit

    def submit_then_exhaust(calldata, **kw):
        out = real(calldata, **kw)
        r.budget.calls = r.budget.max_calls  # the cap is used up by the time the receipt wait starts
        return out

    r.submitter.submit = submit_then_exhaust
    r.process_order(make_order(idx=1))
    assert r.m.sent == 1 and r.unresolved and r.unresolved[0]["state"] == "submitted"
    assert "eth_getTransactionReceipt" not in node.methods() and r.budget.refused == 0
    assert r.exit_code == lr.EXIT_OK  # a clean "unresolved", not a fault from a refused read


def test_the_receipt_wait_honours_the_stop_flag_B16(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=20.0)
    r.startup()
    node.on_receipt_poll = lambda h: r.request_stop("signal:SIGTERM")  # SIGTERM arrives during the first receipt poll
    r.process_order(make_order(idx=1))
    polls = node.methods().count("eth_getTransactionReceipt")
    assert 1 <= polls <= 3  # ONE bounded poll_receipt call (it may read a few times inside), then the wait ends
    assert r.unresolved and r.unresolved[0]["state"] == "submitted"


def test_the_per_order_budget_precheck_includes_the_receipt_allowance_B10(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=20)  # startup leaves ~15: below the 31 a live order reserves
    r.startup()
    assert r._calls_needed() == lr.CALLS_PER_ORDER["live"] + 1 + lr.LIVE_RECEIPT_CALL_ALLOWANCE == 31
    r.process_order(make_order(idx=1))
    assert r.m.skipped_rpc_budget == 1 and r.stop_reason == "rpc_budget_exhausted" and r.m.sent == 0
    assert read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["outcome"] == "skipped_rpc_budget"


def test_the_live_order_really_uses_what_calls_per_order_says_B11(env):
    """If the table under-reserved, the budget cap would be overrun mid-order."""
    node = FakeNode(estimate=600_000)
    r, node, send = T.live(env, node)
    r.startup()
    before = len([c for c in node.calls if c["method"] != "eth_getTransactionReceipt"])
    r.process_order(make_order(idx=1))
    used = len([c for c in node.calls if c["method"] != "eth_getTransactionReceipt"]) - before
    assert used == lr.CALLS_PER_ORDER["live"] + 1  # + the --also-latest call


def test_a_stale_reservation_nobody_owns_is_expired_at_startup_after_the_reconcile(env):
    r = mk(env)
    r.governor.reserve("ghost-order", 10**13, 1, worst_loss_usd=0.05)  # a reservation the ledger knows nothing about
    r.submitter.close()
    env.clock.advance(10_000)  # past the 120 s TTL
    r2 = mk(env, first_run=False, out_dir=env.tmp / "o2")
    r2.startup()
    g = r2.governor.state
    assert g.expired_unknown_count == 1 and "ghost-order" not in g.pending_orders and g.daily_gas_wei_reserved == 0
    r2.submitter.close()


@pytest.mark.parametrize("how", ["parent_missing", "dangling_symlink", "present"])
def test_the_startup_kill_check_is_fail_closed_not_a_plain_exists(env, how):
    kf = str(env.kill_file)
    if how == "parent_missing":
        kf = str(env.tmp / "gone" / "STOP")
    elif how == "dangling_symlink":
        os.symlink(env.tmp / "nowhere", env.kill_file)
    else:
        env.kill_file.write_text("stop")
    r = env.runner("simulate", FakeNode(), kill_file=kf)
    assert r.run() == lr.EXIT_STARTUP and "kill_file_absent" in r.stop_reason


# ---------------------------------------------------------------------------
# MINOR-1: the external first-run marker
# ---------------------------------------------------------------------------
def marker_files(env):
    return sorted((env.tmp / "markers_state").glob("live_first_run_*.json"))


def test_a_successful_first_run_writes_the_marker_outside_the_state_dir(env):
    r = mk(env)
    (m,) = marker_files(env)
    assert env.tmp / "state" not in m.parents and m.name == f"live_first_run_{env.signer_address.lower()}_{EXECUTOR.lower()}.json"
    rec = json.loads(m.read_text())
    assert rec["state_dir"] == str(env.tmp / "state") and rec["limits_sha256"] == hashlib.sha256(env.limits.read_bytes()).hexdigest()
    assert rec["created_at_utc"] > 0 and rec["signer"] == env.signer_address and rec["executor"] == EXECUTOR
    import stat as _st

    assert _st.S_IMODE(os.stat(m).st_mode) == 0o600
    r.submitter.close()


def test_a_second_first_run_for_the_same_signer_and_executor_is_always_refused(env):
    mk(env).submitter.close()
    # even with a brand-new (or deleted and re-created) state dir
    import shutil

    shutil.rmtree(env.tmp / "state")
    with pytest.raises(lr.ConfigError, match="first run for this signer\\+executor already created state"):
        mk(env, first_run=True, out_dir=env.tmp / "o2", first_run_marker_dir=env.tmp / "markers_state")
    assert not (env.tmp / "state" / "submitter_state.json").exists()  # refused BEFORE any state file was created
    with pytest.raises(lr.ConfigError, match="first run for this signer"):
        mk(env, first_run=True, state_dir=env.tmp / "other_state", out_dir=env.tmp / "o3", first_run_marker_dir=env.tmp / "markers_state")
    assert len(marker_files(env)) == 1  # never removed, never rewritten


def test_the_marker_dir_option_overrides_the_default_and_must_be_absolute(env):
    elsewhere = env.tmp / "elsewhere"
    mk(env, first_run_marker_dir=elsewhere).submitter.close()
    assert list(elsewhere.glob("live_first_run_*.json")) and not marker_files(env)
    with pytest.raises(lr.ConfigError, match="first-run-marker-dir"):
        lr.validate_config(env.cfg("simulate", first_run_marker_dir=Path("relative/markers")))
    a = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t", "--first-run-marker-dir", "/abs/m"])
    assert lr.config_from_args(a).first_run_marker_dir == Path("/abs/m")


def test_the_default_marker_location_is_home_rh_secrets(env, monkeypatch):
    monkeypatch.setenv("HOME", str(env.tmp / "fakehome"))
    r = env.runner("live", FakeNode(estimate=600_000), send=FakeSend(), max_rpc_calls=500, first_run_marker_dir=None)
    m = env.tmp / "fakehome" / "rh" / "secrets" / f"live_first_run_{env.signer_address.lower()}_{EXECUTOR.lower()}.json"
    assert m.is_file() and json.loads(m.read_text())["state_dir"] == str(env.tmp / "state")
    r.submitter.close()


def test_a_failed_first_run_leaves_no_marker_and_the_error_points_to_the_runbook(env, monkeypatch):
    def boom(self):
        raise OSError("disk full (test)")

    monkeypatch.setattr(lr.Governor, "_persist_state", boom)  # the first run dies while creating the state files
    with pytest.raises(OSError):
        mk(env)
    assert marker_files(env) == []  # the marker is only written after the state was created
    monkeypatch.undo()
    with pytest.raises(lr.ConfigError, match="RUNBOOK.*first run failed"):
        mk(env, first_run=True, out_dir=env.tmp / "o2")  # a partial state dir is explained, not silently reused
    assert "first run failed / state lost" in (ROOT / "tools" / "live" / "RUNBOOK_MICROLIVE_CN.md").read_text(encoding="utf-8")
    with pytest.raises(lr.ConfigError, match="RUNBOOK.*first run failed"):
        mk(env, first_run=False, out_dir=env.tmp / "o3")  # missing files without --first-run: same pointer


# ---------------------------------------------------------------------------
# MINOR-4 (V07): an uncharged-looking reservation whose order id the submitter HAS seen must not be released
# ---------------------------------------------------------------------------
def test_a_reservation_whose_order_id_the_submitter_has_seen_is_never_released_V07(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    r.ledger.register_order("lr-seen-1", gas_wei_estimate=10**13, worst_loss_usd=0.05, target_block=L2_HEAD + 25)  # no tx hash bound
    sub = r.submitter._sub
    sub.seen_order_ids.append("lr-seen-1")  # the submitter's replay marks say this id WAS submitted (hash unknown to the ledger)
    sub._write_state()
    assert sub.in_flight is None
    r.submitter.close()
    r2 = env.runner("live", FakeNode(estimate=600_000), send=FakeSend(), max_rpc_calls=500, out_dir=env.tmp / "o2")
    assert r2.run() == lr.EXIT_STARTUP and "no_unresolved_in_flight" in r2.stop_reason
    assert "lr-seen-1" in r2.governor.state.pending_orders  # NOT released: it may be on chain
    assert r2.ledger.get("lr-seen-1")["state"] == "reserved"
    kinds = [e["kind"] for e in read_jsonl(r2.out_dir / "runner_events.jsonl")]
    assert "startup_released_uncharged_reservation" not in kinds
    assert [u["order_id"] for u in r2.unresolved] == ["lr-seen-1"]


def test_runbook_says_the_deploy_is_done_once_in_one_fixed_out_dir():
    text = (ROOT / "tools" / "live" / "RUNBOOK_MICROLIVE_CN.md").read_text(encoding="utf-8")
    assert "部署只在一个固定的 `--out-dir` 里做一次" in text and "换一个 out-dir 就等于绕开了这道保险" in text
    assert "live_first_run_<signer>_<executor>.json" in text and "--max-clock-behind-s" in text and "--max-clock-ahead-s" in text
