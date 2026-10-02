"""R20-LIVE-RUN tests for tools/live/live_runner.py. Fully offline: fake JSON-RPC node, fake sequencer, throw-away
keys. No test opens a socket."""
from __future__ import annotations

import json
import math
import os
import signal
import stat
import threading
from pathlib import Path
from typing import Any, Dict

import pytest
from eth_account import Account

from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live._live_run_test_support import (
    ETH_USD, EXECUTOR, GAS_PRICE, L2_HEAD, NOW, POOL_A, POOL_B, Env, FakeNode, FakeSend, make_order, tax_cache_at, v3_leg,
)
from tools.live.build_pins import load_build_pins
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import load_algebra_pools

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def read_jsonl(p: Path):
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def summary(r) -> Dict[str, Any]:
    return json.loads((r.out_dir / "runner_summary.json").read_text())


# ---------------------------------------------------------------------------
# simulate classification (R2)
# ---------------------------------------------------------------------------
REV = lambda msg: {"code": 3, "message": "execution reverted: " + msg}  # noqa: E731


@pytest.mark.parametrize(
    "err,expected",
    [
        (None, lr.OK_PROFIT),
        (REV("INSUFFICIENT_PROFIT"), lr.REVERT_MIN_PROFIT),
        (REV("INSUFFICIENT_QUOTE_FOR_REPAY"), lr.REVERT_NO_EDGE),  # R2: "did not earn the principal back", not an encoding bug
        (REV("BLOCK_TOO_HIGH"), lr.REVERT_MAX_BLOCK),
        (REV("EXPIRED"), lr.REVERT_DEADLINE),
        (REV("V2_ZERO_RESERVES"), lr.REVERT_OTHER),
        (REV("LEG_TOKEN_OUT_MISMATCH"), lr.REVERT_OTHER),
        (REV("BASE_BALANCE_DECREASED"), lr.REVERT_OTHER),
        ({"code": -32005, "message": "rate limit exceeded"}, lr.RPC_ERROR),
        ("transport", lr.RPC_ERROR),
    ],
)
def test_simulate_classification(env, err, expected):
    node = FakeNode()
    if err == "transport":
        node.call_transport_error = "ConnectError"
    else:
        node.call_error = err
    r = env.runner("simulate", node)
    env.write_orders(make_order())
    r.startup()
    r.process_order(make_order())
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["class"] == expected
    if expected == lr.OK_PROFIT:
        assert rec["gas_estimate"] == 600_000 and rec["realized_profit_raw"] is None
        assert r.m.would_send == 1
    else:
        assert rec["gas_estimate"] is None
        assert "eth_estimateGas" not in node.methods()  # no estimate for a plan that already reverts
        assert r.m.would_send == 0
    if expected == lr.REVERT_OTHER:
        assert err["message"].split(": ")[1] in rec["reason"]
    r.write_summary()
    assert summary(r)["simulation_classes"][expected] == 1


def test_revert_data_payload_is_classified(env):
    import eth_abi

    node = FakeNode()
    node.call_error = {"code": 3, "message": "execution reverted",
                       "data": "0x08c379a0" + eth_abi.encode(["string"], ["INSUFFICIENT_PROFIT"]).hex()}
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(make_order())
    assert read_jsonl(r.out_dir / "simulate.jsonl")[0]["class"] == lr.REVERT_MIN_PROFIT


def test_state_override_injects_pinned_runtime_and_owner(env):
    node = FakeNode()
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(make_order())
    calls = [c for c in node.calls if c["method"] in ("eth_call", "eth_estimateGas")]
    # one call + one estimate pinned to N, plus the informational call on latest (--also-latest, default on)
    assert [c["method"] for c in calls] == ["eth_call", "eth_estimateGas", "eth_call"]
    pins = load_build_pins()
    for c in calls:
        tx, block, override = c["params"]
        (addr, ov), = override.items()
        assert ov["code"] == "0x" + pins.runtime.hex()  # BUILD_INFO's runtime, nothing hard-coded
        assert ov["stateDiff"]["0x" + "00" * 32] == "0x" + tx["from"][2:].lower().zfill(64)  # slot 0 = owner = sender
        assert ov["stateDiff"]["0x" + "00" * 31 + "01"] == "0x" + "00" * 31 + "01"
        assert tx["to"] == addr
    assert [c["params"][1] for c in calls] == [hex(77_000_000), hex(77_000_000), hex(L2_HEAD)]  # N = detected_at_block of make_order; then the highest head seen (never `latest`)
    assert calls[0]["params"][0]["gas"] == lr.ARB_EXEC_GAS_HEX
    # startup recorded WHY the on-chain checks were skipped
    skipped = {c["check"]: c for c in r.startup_checks if c["skipped"]}
    assert {"executor_code_hash", "owner_is_signer", "not_paused"} <= set(skipped)
    assert "state-override" in skipped["executor_code_hash"]["detail"]
    assert json.loads((r.out_dir / "simulate.jsonl").read_text().splitlines()[0])["state_basis"] == "override"


def test_deployed_mode_has_no_override_and_uses_signer_as_sender(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(), executor_address=EXECUTOR)
    r.startup()
    r.process_order(make_order())
    c = next(c for c in node.calls if c["method"] == "eth_call" and c["params"][0]["data"].startswith("0x5e24f239"))
    assert len(c["params"]) == 2  # no state override against a deployed executor
    assert c["params"][0]["to"] == EXECUTOR and c["params"][0]["from"] == env.signer_address


def test_gas_estimate_failure_and_over_plan_assumption(env):
    node = FakeNode(estimate=2_000_000)  # above the plan's gas_limit_est (1,000,000)
    r = env.runner("dry_sign", node)
    r.startup()
    r.process_order(make_order())
    assert r.m.rej_other["sim_gas_above_plan_assumption"] == 1 and r.m.signed == 0
    node2 = FakeNode()
    node2.estimate_error = {"code": -32000, "message": "gas required exceeds allowance"}
    env2 = Env(env.tmp / "b")
    r2 = env2.runner("dry_sign", node2)
    r2.startup()
    r2.process_order(make_order())
    assert r2.m.rej_other["no_gas_estimate"] == 1 and r2.m.signed == 0


# ---------------------------------------------------------------------------
# freshness, dedup, plan / governor rejections
# ---------------------------------------------------------------------------
def test_stale_orders_are_dropped_and_cost_no_rpc(env):
    node = FakeNode()
    r = env.runner("simulate", node, max_order_age_ms=300)
    r.startup()
    before = len(node.calls)
    r.process_order(make_order(age_s=0.301))
    r.process_order(make_order(idx=2, age_s=5.0))
    assert r.m.dropped_stale == 2 and len(node.calls) == before
    r.process_order(make_order(idx=3, age_s=0.299))  # just inside the limit
    assert r.m.dropped_stale == 2 and r.m.orders_processed == 1
    assert not (r.out_dir / "simulate.jsonl").exists() or len(read_jsonl(r.out_dir / "simulate.jsonl")) == 1


def test_default_max_order_age_is_1500ms_from_detected_at_utc():
    assert lr.DEFAULT_MAX_ORDER_AGE_MS == 1500
    a = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t"])
    assert a.max_order_age_ms == 1500 and a.age_field == "detected_at_utc"
    assert lr.config_from_args(a).max_order_age_ms == 1500


def test_default_age_boundary_is_1500ms(env):
    r = env.runner("simulate", max_order_age_ms=lr.DEFAULT_MAX_ORDER_AGE_MS)
    r.startup()
    r.process_order(make_order(idx=1, age_s=1.499))
    r.process_order(make_order(idx=2, age_s=1.501))
    assert r.m.orders_processed == 1 and r.m.dropped_stale == 1


def test_order_without_usable_timestamp_is_dropped_fail_closed(env):
    r = env.runner("simulate")
    r.startup()
    o = make_order()
    del o["detected_at_utc"]
    r.process_order(o)
    o2 = make_order(idx=2)
    o2["detected_at_utc"] = "yesterday"
    r.process_order(o2)
    assert r.m.dropped_age_unknown == 2 and r.m.orders_processed == 0


def test_duplicate_order_ids_are_processed_once(env):
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order())
    r.process_order(make_order())
    assert r.m.duplicates == 1 and r.m.orders_processed == 1


def test_plan_rejection_reasons_are_counted(env):
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order(idx=1, plan={"amountIn": 10**12}))  # over the $300 cap
    r.process_order(make_order(idx=2, quote_raw_gross_profit_quote_units=10))  # cannot cover gas + target
    r.process_order(make_order(idx=3, plan={"tokenBase": "0x" + "ab" * 20}, pair_token0="0x" + "ab" * 20))  # base token has no tax entry
    assert dict(r.m.rej_plan) == {"PLAN_AMOUNT_EXCEEDS_CAP": 1, "PLAN_MIN_PROFIT_UNREACHABLE": 1, "PLAN_TAX_UNKNOWN": 1}
    assert r.m.would_send == 0


def test_tax_gate_is_wired_stale_and_nonzero(env):
    env.tax.write_text(json.dumps(tax_cache_at(NOW, age=48 * 3600)))
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order())
    assert r.m.rej_plan["PLAN_TAX_STALE"] == 1
    e2 = Env(env.tmp / "n")
    e2.tax.write_text(json.dumps(tax_cache_at(NOW, deficit=30.0)))
    r2 = e2.runner("simulate")
    r2.startup()
    r2.process_order(make_order())
    assert r2.m.rej_plan["PLAN_TAX_NONZERO"] == 1


def test_tax_cache_is_reloaded_when_the_file_changes(env):
    env.tax.write_text(json.dumps(tax_cache_at(NOW, age=48 * 3600)))
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.m.rej_plan["PLAN_TAX_STALE"] == 1
    env.tax.write_text(json.dumps(tax_cache_at(NOW, age=10)) + " ")  # the day's refresh lands (size changes)
    r.process_order(make_order(idx=2))
    assert r.m.would_send == 1


def test_algebra_pools_are_known_to_the_plan_config(env):
    r = env.runner("simulate")
    assert r.plan_cfg.algebra_pools == load_algebra_pools() and len(r.plan_cfg.algebra_pools) > 0
    algebra_pool = sorted(r.plan_cfg.algebra_pools)[0]
    r.startup()
    r.process_order(make_order(plan={"legA": v3_leg(algebra_pool)}))
    assert r.m.rej_plan["PLAN_POOL_TYPE_ALGEBRA"] == 1


def test_governor_rejection_reasons_are_counted_and_kill_file_stops(env):
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order(idx=1, plan={"amountIn": 25_000_000}))
    assert r.m.would_send == 1
    # a tiny gas cap makes the Governor refuse (placeholder-style limits tightened in the file)
    tight = env.limits.read_text().replace("max_gas_wei_per_trade = 2000000000000000", "max_gas_wei_per_trade = 1")
    env.limits.write_text(tight)
    e2 = env
    r2 = e2.runner("simulate", out_dir=env.tmp / "o2")
    r2.startup()
    r2.process_order(make_order(idx=2))
    assert r2.m.rej_governor["max_gas_per_trade"] == 1 and r2.m.would_send == 0
    assert (r2.out_dir / "simulate.jsonl").exists() is False  # rejected before any simulation


def test_eth_price_drift_and_missing_price(env):
    r = env.runner("simulate")
    r.startup()
    r.process_order(make_order(idx=1, eth_price_usd_used=ETH_USD * 1.5))
    o = make_order(idx=2)
    del o["eth_price_usd_used"]
    r.process_order(o)
    assert r.m.rej_other["eth_price_drift"] == 1 and r.m.rej_other["eth_price_missing"] == 1


# ---------------------------------------------------------------------------
# limits wiring: stage, eth_usd source, tax cache required
# ---------------------------------------------------------------------------
def test_stage_is_passed_to_the_limits_loader(env):
    assert env.runner("simulate", stage="canary").governor.config.max_orders_total == 1
    assert Env(env.tmp / "w").runner("simulate", stage="window").governor.config.max_orders_total == 20
    with pytest.raises(lr.ConfigError, match="stage"):
        Env(env.tmp / "x").runner("simulate", stage=None)  # the file defines stages: one must be chosen


def test_eth_usd_converts_the_usd_cap_at_load_time_cli_source(env):
    r = env.runner("simulate", eth_usd=3000.0)
    assert r.governor.config.max_borrow_wei_per_trade_by_asset[WETH_ADDR] == int(300 / 3000 * 10**18)
    assert r.eth_usd_source == "cli" and r.summary()["eth_usd_source"] == "cli"
    # the signer's per-token amountIn cap comes from the SAME conversion (nothing hard-coded)
    assert r.limits.plan.max_amount_in_by_asset[WETH_ADDR] == int(300 / 3000 * 10**18)


def test_eth_usd_falls_back_to_the_newest_price_in_the_orders_file(env):
    env.write_orders(make_order(idx=1, eth_price_usd_used=2500.0), make_order(idx=2, eth_price_usd_used=2600.0))
    r = env.runner("simulate", eth_usd=None)
    assert r.eth_usd_start == 2600.0 and r.eth_usd_source == "shadow_orders_tail"
    with pytest.raises(lr.ConfigError, match="ETH/USD"):
        Env(env.tmp / "e").runner("simulate", eth_usd=None)  # empty orders file and no --eth-usd


def test_tax_cache_flag_is_required_in_every_mode():
    p = lr.build_arg_parser()
    with pytest.raises(SystemExit) as e:
        p.parse_args(["--session-dir", "x", "--out-dir", "o"])
    assert e.value.code == 2


def test_missing_or_empty_tax_cache_fails_startup(env):
    env.tax.unlink()
    r = env.runner("simulate")
    assert r.run() == lr.EXIT_STARTUP and "tax_cache_present" in r.stop_reason
    assert not (r.out_dir / "simulate.jsonl").exists()
    env.tax.write_text(json.dumps({"schema_version": "ats-tax-probe-cache/1.0", "slots": {}, "tax_results": {}, "meta": {}}))
    r2 = env.runner("simulate", out_dir=env.tmp / "o2")
    assert r2.run() == lr.EXIT_STARTUP


# ---------------------------------------------------------------------------
# RPC budget
# ---------------------------------------------------------------------------
def test_budgeted_transport_never_exceeds_its_cap():
    node = FakeNode()
    from tools.live.live_rpc import BudgetedTransport

    b = BudgetedTransport(node, 3)
    res = [b.post({"jsonrpc": "2.0", "id": i, "method": "eth_blockNumber", "params": []}) for i in range(10)]
    assert len(node.calls) == 3 and b.calls == 3 and b.refused == 7
    assert [r.error for r in res[:3]] == [None] * 3 and all(r.error == "RpcBudgetExhausted" for r in res[3:])


def test_max_rpc_calls_is_a_hard_cap_across_the_whole_run(env):
    node = FakeNode()
    r = env.runner("simulate", node, max_rpc_calls=14, max_runtime_s=5.0)
    env.write_orders(*[make_order(idx=i) for i in range(1, 30)])
    code = r.run()
    assert code == lr.EXIT_OK and r.stop_reason == "rpc_budget_exhausted"
    assert len(node.calls) <= 14 and r.budget.calls <= 14
    s = summary(r)
    assert s["rpc"]["used"] <= 14 and s["rpc"]["max_calls"] == 14
    assert s["rejections"]["skipped_rpc_budget"] == 1 and s["orders_processed"] < 29
    assert sum(s["rpc"]["by_method"].values()) == s["rpc"]["used"]


def test_default_rpc_cap_is_50():
    assert lr.DEFAULT_MAX_RPC_CALLS == 50
    assert lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t"]).max_rpc_calls == 50


def test_read_endpoint_must_be_on_the_host_allow_list(env, monkeypatch):
    for bad in ("https://example-chainstack.invalid", "http://rpc.mainnet.chain.robinhood.com", "https://evil.com@rpc.mainnet.chain.robinhood.com"):
        with pytest.raises(ls.SendRefused):
            lr.LiveRunner(env.cfg("simulate", read_rpc_url=bad), clock=env.clock)
    monkeypatch.setattr(ls.HttpTransport, "post", lambda self, payload: (_ for _ in ()).throw(AssertionError("network!")))
    r = lr.LiveRunner(env.cfg("simulate"), clock=env.clock)  # default endpoint constructs without touching the network
    assert isinstance(r.budget.inner, ls.HttpTransport)


def test_runner_reads_only_through_the_reader_allow_list(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(), executor_address=EXECUTOR)
    r.startup()
    for _ in range(3):
        r.process_order(make_order(idx=_ + 1))
    assert set(node.methods()) <= ls.READ_ONLY_METHODS


# ---------------------------------------------------------------------------
# dry_sign (R3) / refuse
# ---------------------------------------------------------------------------
def test_dry_sign_writes_a_signed_tx_never_sends(env):
    node = FakeNode()
    send = FakeSend()
    r = env.runner("dry_sign", node, send=send)
    r.startup()
    r.process_order(make_order(idx=1))
    r.process_order(make_order(idx=2, plan={"direction": 2}))  # real S4r orders: 27% are direction 2
    assert r.m.signed == 2 and send.payloads == []
    sub = r.out_dir / "submitter"
    files = sorted(sub.glob("signed_*.json"))
    assert len(files) == 2
    assert stat.S_IMODE(os.stat(sub).st_mode) == 0o700
    for f in files:
        assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
        rec = json.loads(f.read_text())
        assert rec["NOT_BROADCAST"] is True
        assert Account.recover_transaction(rec["raw_tx"]) == env.signer_address
        assert rec["to"] == r.signer.executor_address and rec["max_priority_fee_per_gas"] == 0
    assert "eth_sendRawTransaction" not in node.methods()
    assert r.m.observe_to_sign_ms and r.summary()["latency_ms"]["observe_to_sign"]["n"] == 2


def test_dry_sign_signs_only_ok_profit_plans(env):
    node = FakeNode()
    node.call_error = REV("INSUFFICIENT_PROFIT")
    r = env.runner("dry_sign", node)
    r.startup()
    r.process_order(make_order())
    assert r.m.signed == 0 and not list((r.out_dir / "submitter").glob("signed_*"))


def test_signer_refusals_are_counted_not_fatal(env):
    env.pools.write_text(json.dumps([POOL_A]))  # POOL_B not whitelisted in the signer
    r = env.runner("dry_sign")
    r.startup()
    r.process_order(make_order())
    assert r.m.signed == 0 and r.m.rej_other["sign_refused"] == 1 and r.exit_code == lr.EXIT_OK


def test_refuse_mode_is_refused_at_send_raw_and_sends_nothing(env):
    node = FakeNode()
    send = FakeSend(node)
    r = env.runner("refuse", node, send=send)
    r.startup()
    r.process_order(make_order())
    assert r.m.refused_at_send_raw == 1 and send.payloads == [] and r.m.sent == 0
    assert r.submitter.halted is None and r.submitter.in_flight is None
    assert "eth_getTransactionCount" in node.methods()  # the whole flow ran (nonce reconcile), refusal came last


# ---------------------------------------------------------------------------
# live
# ---------------------------------------------------------------------------
def live(env, node=None, **over):
    node = node or FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500, **over)
    return r, node, send


def test_live_happy_path_sends_books_and_exits_at_max_orders(env):
    r, node, send = live(env)
    node.receipt_profit = 400_000  # 0.4 USDG realised
    env.write_orders(make_order(idx=1), make_order(idx=2))
    code = r.run()
    assert code == lr.EXIT_OK and r.stop_reason == "max_orders_reached"
    assert len(send.payloads) == 1 and send.payloads[0]["method"] == "eth_sendRawTransaction"
    assert r.m.sent == 1 and r.m.orders_processed == 1  # the second order is never even started
    assert r.m.settled["success"] == 1
    gas_wei = node.receipt_gas_used * GAS_PRICE
    assert r.governor.state.daily_gas_wei_used == gas_wei and r.governor.state.pending_orders == {}
    assert r.ledger.in_flight() == []
    s = summary(r)
    assert s["sent"] == 1 and s["unresolved_orders"] == [] and s["exit_code"] == 0
    # profit was priced from the ArbExecuted event: pnl = 0.4 USDG - gas
    entry = r.ledger.get(read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["order_id"])
    assert entry["settlement"]["gross_realized_raw"] == 400_000 and entry["settlement"]["status"] == 1


def test_live_max_orders_is_a_hard_cap_and_nonce_advances(env):
    r, node, send = live(env, stage="window", max_orders=2)
    env.write_orders(*[make_order(idx=i, plan={"amountIn": 25_000_000 + i}) for i in range(1, 6)])
    assert r.run() == lr.EXIT_OK
    assert len(send.payloads) == 2 and r.stop_reason == "max_orders_reached" and r.m.orders_processed == 2
    assert node.nonce == 5 + 2 and r._nonce == 7


def test_live_requires_max_orders_stage_key_and_all_flags(env):
    for missing, field in (("--max-orders", "max_orders"), ("--stage", "stage"), ("--executor-address", "executor_address"),
                           ("--key-file", "key_file"), ("--state-dir", "state_dir")):
        with pytest.raises(lr.ConfigError, match=missing):
            lr.LiveRunner(env.cfg("live", **{field: None}), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="i-understand"):
        lr.LiveRunner(env.cfg("live", i_understand_this_sends_real_transactions=False), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="governor-live-trading-config-flag"):
        lr.LiveRunner(env.cfg("live", governor_live_trading_config_flag=False), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="exceeds the stage"):
        lr.LiveRunner(env.cfg("live", max_orders=2), read_transport=FakeNode())  # canary allows 1


def test_live_requires_absolute_state_and_kill_paths_real_clock_and_real_environ(env):
    with pytest.raises(lr.ConfigError, match="state-dir"):
        lr.LiveRunner(env.cfg("live", state_dir=Path("relative/state")), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="kill-file"):
        lr.LiveRunner(env.cfg("live", kill_file="~/rh/secrets/LIVE_STOP"), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="kill-file"):
        lr.LiveRunner(env.cfg("live", kill_file=str(env.tmp / "no_such_dir" / "STOP")), read_transport=FakeNode())
    with pytest.raises(lr.ConfigError, match="os.environ"):
        lr.LiveRunner(env.cfg("live", env={"RH_LIVE_ARMED": "1"}), read_transport=FakeNode())
    env.set_live_env()
    with pytest.raises(lr.ConfigError, match="real clock"):
        lr.LiveRunner(env.cfg("live"), read_transport=FakeNode(), clock=env.clock)  # a SimClock is refused in live
    # the adapter hands the submitter env=None / clock=None in live mode (it would refuse anything else)
    env.patch_time()
    r = lr.LiveRunner(env.cfg("live"), read_transport=FakeNode(), send_transport=FakeSend())
    assert type(r.clock) is ls.RealClock and r.submitter._sub._env is os.environ
    assert r.submitter._sub.cfg.state_file == str(env.tmp / "state" / "submitter_state.json")


def test_live_second_runner_on_the_same_state_file_is_refused_until_close(env):
    env.set_live_env()
    env.patch_time()
    r1 = lr.LiveRunner(env.cfg("live"), read_transport=FakeNode(), send_transport=FakeSend())
    with pytest.raises(lr.ConfigError, match="state lock"):
        lr.LiveRunner(env.cfg("live", out_dir=env.tmp / "out2"), read_transport=FakeNode(), send_transport=FakeSend())
    r1.submitter.close()
    lr.LiveRunner(env.cfg("live", out_dir=env.tmp / "out3"), read_transport=FakeNode(), send_transport=FakeSend()).submitter.close()


def test_live_refuses_an_unapproved_limits_file(env):
    env.limits.write_text(env.limits.read_text().replace("approved_by_user = true", "approved_by_user = false"))
    with pytest.raises(lr.ConfigError, match="UNAPPROVED"):
        env.runner("live")
    # non-live modes may use an unapproved file (rehearsal)
    env.runner("simulate", out_dir=env.tmp / "o2")


@pytest.mark.parametrize("which", ["armed_env", "live_trading_env"])
def test_live_with_a_missing_key_fails_startup_and_sends_nothing(env, which):
    node = FakeNode()
    node.auto_receipt = True
    send = FakeSend(node)
    e = {"RH_LIVE_ARMED": "1", "LIVE_TRADING": "1"}
    del e["RH_LIVE_ARMED" if which == "armed_env" else "LIVE_TRADING"]
    r = env.runner("live", node, send=send, env=e)
    env.write_orders(make_order())
    assert r.run() == lr.EXIT_STARTUP and "live_keys" in r.stop_reason
    assert send.payloads == [] and "eth_call" not in node.methods()


def test_live_governor_refusal_sends_nothing(env):
    r, node, send = live(env)
    r.governor.state.consecutive_failures = 3  # breaker already tripped
    env.write_orders(make_order())
    r.run()
    assert send.payloads == [] and r.m.rej_governor["max_consecutive_failures"] == 1
    assert r.stop_reason == "governor_stop"


def test_live_revert_receipt_books_a_failure(env):
    node = FakeNode(estimate=600_000)
    node.receipt_status = 0
    r, node, send = live(env, node)
    env.write_orders(make_order())
    r.run()
    assert r.m.settled["revert"] == 1 and r.governor.state.consecutive_failures == 1


def test_live_unresolved_order_when_no_receipt_arrives(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=2.0)
    env.write_orders(make_order())
    assert r.run() == lr.EXIT_OK
    s = summary(r)
    assert len(s["unresolved_orders"]) == 1 and s["unresolved_orders"][0]["state"] == "submitted"
    assert r.ledger.in_flight()[0]["tx_hash"] == s["unresolved_orders"][0]["tx_hash"]
    assert r.submitter.in_flight is not None  # the submitter stays blocked until a human/receipt resolves it


def test_live_second_order_while_one_is_unresolved_is_a_fault(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), stage="window", max_orders=5, max_rpc_calls=500, receipt_timeout_s=1.0,
                   max_order_age_ms=60_000)
    env.write_orders(make_order(idx=1), make_order(idx=2, plan={"amountIn": 25_000_001}))
    assert r.run() == lr.EXIT_FAULT and r.stop_reason == "in_flight_unresolved"
    assert r.m.sent == 1


def test_restart_books_a_receipt_for_an_order_left_in_flight(env):
    node = FakeNode(estimate=600_000)
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=1.0)
    env.write_orders(make_order())
    r.run()
    oid = r.ledger.in_flight()[0]["order_id"]
    txh = r.ledger.in_flight()[0]["tx_hash"]
    # next process: the receipt exists now -> the reconcile books it AND frees the submitter's in-flight slot + start halt
    node2 = FakeNode(estimate=600_000)
    node2.receipts[txh] = node2.build_receipt(txh)
    r2 = env.runner("live", node2, send=FakeSend(node2), max_rpc_calls=500, out_dir=env.out, max_runtime_s=0.5)
    assert r2.run() == lr.EXIT_OK and r2.stop_reason == "max_runtime_reached"
    assert r2.ledger.get(oid)["state"] == "settled"  # booked through the ledger from the receipt
    assert r2.submitter.halted is None and r2.submitter.in_flight is None and r2.unresolved == []
    assert "startup_released_start_halt" in [e["kind"] for e in read_jsonl(r2.out_dir / "runner_events.jsonl")]


# ---------------------------------------------------------------------------
# startup self-check: every item
# ---------------------------------------------------------------------------
def startup_fail(env, mode, node, name, **over):
    r = env.runner(mode, node, send=FakeSend(node), **over)
    assert r.run() == lr.EXIT_STARTUP, r.stop_reason
    assert name in r.stop_reason
    assert not any(c["method"] == "eth_call" and c["params"][0]["data"].startswith("0x5e24f239") for c in node.calls)
    assert not (r.out_dir / "simulate.jsonl").exists()
    return r


def test_startup_kill_file_present(env):
    env.kill_file.write_text("stop")
    startup_fail(env, "simulate", FakeNode(), "kill_file_absent")


def test_startup_wrong_chain_id(env):
    node = FakeNode()
    node.chain_id = 1
    startup_fail(env, "simulate", node, "chain_id")


def test_startup_executor_code_hash_mismatch(env):
    node = FakeNode(executor=EXECUTOR, runtime_code=b"\x60\x00\x60\x00\xfd", owner=env.signer_address)
    startup_fail(env, "refuse", node, "executor_code_hash", executor_address=EXECUTOR)


def test_startup_executor_has_no_code(env):
    node = FakeNode(executor=EXECUTOR, runtime_code=b"", owner=env.signer_address)
    startup_fail(env, "refuse", node, "executor_code_hash", executor_address=EXECUTOR)


def test_startup_owner_is_not_the_signer(env):
    node = FakeNode(executor=EXECUTOR, runtime_code=load_build_pins().runtime, owner=Account.create().address)
    startup_fail(env, "refuse", node, "owner_is_signer", executor_address=EXECUTOR)


def test_startup_paused(env):
    node = FakeNode(executor=EXECUTOR, runtime_code=load_build_pins().runtime, owner=env.signer_address, paused=True)
    startup_fail(env, "refuse", node, "not_paused", executor_address=EXECUTOR)


def test_startup_eoa_balance_below_floor(env):
    node = FakeNode(balance=10**14)  # 0.0001 ETH < 0.0005 floor
    startup_fail(env, "dry_sign", node, "eoa_balance_above_floor")


def test_startup_code_hash_check_reads_the_pin_from_build_info_not_a_constant(env, tmp_path):
    # a rebuilt contract (new BUILD_INFO.json + hex) is accepted without touching any code
    import shutil

    bd = tmp_path / "build2"
    shutil.copytree(ROOT / "contracts" / "build", bd)
    new_runtime = b"\x60\x01\x60\x00\xf3"
    import hashlib

    (bd / "ArbExecutorV1.runtime.hex").write_text("0x" + new_runtime.hex() + "\n")
    info = json.loads((bd / "BUILD_INFO.json").read_text())
    info["runtime"].update({
        "bytes": len(new_runtime), "sha256_of_bytes": hashlib.sha256(new_runtime).hexdigest(),
        "sha256_of_file": hashlib.sha256((bd / "ArbExecutorV1.runtime.hex").read_bytes()).hexdigest(),
    })
    (bd / "BUILD_INFO.json").write_text(json.dumps(info))
    node = FakeNode(executor=EXECUTOR, runtime_code=new_runtime, owner=env.signer_address)
    r = env.runner("refuse", node, send=FakeSend(node), executor_address=EXECUTOR, build_dir=bd)
    r.startup()
    assert next(c for c in r.startup_checks if c["check"] == "executor_code_hash")["ok"]


def test_startup_submitter_halted_from_a_corrupt_state_file(env):
    node = FakeNode(executor=EXECUTOR, runtime_code=load_build_pins().runtime, owner=env.signer_address)
    sub = env.out / "submitter"
    sub.mkdir(parents=True, mode=0o700)
    os.chmod(env.out, 0o700)
    (sub / "state.json").write_text("{not json")
    startup_fail(env, "refuse", node, "submitter_not_halted", executor_address=EXECUTOR)


def test_startup_all_checks_pass_in_the_happy_deployed_case(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(node), executor_address=EXECUTOR)
    r.startup()
    names = [c["check"] for c in r.startup_checks]
    for n in ("kill_file_absent", "tax_cache_present", "signer_loaded", "chain_id", "executor_code_hash", "owner_is_signer",
              "not_paused", "eoa_balance_above_floor", "nonce"):
        assert n in names
    assert all(c["ok"] and not c["skipped"] for c in r.startup_checks)


# ---------------------------------------------------------------------------
# tail -f
# ---------------------------------------------------------------------------
def test_tailer_returns_only_lines_appended_after_start(tmp_path):
    p = tmp_path / "o.jsonl"
    p.write_text(json.dumps({"old": 1}) + "\n")
    t = lr.OrderTailer(p)
    assert t.poll() == []
    with open(p, "a") as f:
        f.write(json.dumps({"new": 1}) + "\n")
        f.write('{"par')
    assert t.poll() == [{"new": 1}]
    with open(p, "a") as f:
        f.write('tial": 2}\nnot json\n[1]\n')
    assert t.poll() == [{"partial": 2}] and t.bad_lines == 2


def test_tailer_follows_rotation_and_truncation_and_late_creation(tmp_path):
    p = tmp_path / "o.jsonl"
    t = lr.OrderTailer(p)  # file does not exist yet
    assert t.poll() == []
    p.write_text(json.dumps({"a": 1}) + "\n")
    assert t.poll() == [{"a": 1}]  # created after start => read from its first byte
    p.rename(tmp_path / "o.jsonl.1")
    p.write_text(json.dumps({"b": 1}) + "\n")
    assert t.poll() == [{"b": 1}]  # rotation: new inode read from the start
    with open(p, "w") as f:  # truncate in place (same inode) and rewrite something shorter than before
        f.write('{"c":1}\n')
    assert t.poll() == [{"c": 1}]


def test_orders_appended_between_construction_and_first_poll_are_processed(env):
    r = env.runner("simulate", max_runtime_s=0.2)
    env.write_orders(make_order())
    r.run()
    assert r.m.would_send == 1


# ---------------------------------------------------------------------------
# signals / summary
# ---------------------------------------------------------------------------
def test_sigterm_flushes_the_summary_and_exits_cleanly(env):
    from tools.live.live_submitter import RealClock

    now = __import__("time").time()
    env.tax.write_text(json.dumps(tax_cache_at(now)))
    r = lr.LiveRunner(env.cfg("simulate", poll_interval_s=0.005), read_transport=FakeNode(), clock=RealClock())
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    lr.install_signal_handlers(r)
    try:
        env.write_orders(make_order(now=now, idx=1))
        threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        code = r.run()
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    assert code == lr.EXIT_OK and r.stop_reason == "signal:SIGTERM"
    s = summary(r)
    assert s["stop_reason"] == "signal:SIGTERM" and s["orders_processed"] == 1 and s["simulation_classes"]["OK_PROFIT"] == 1


def test_sigint_is_handled_the_same_way(env):
    from tools.live.live_submitter import RealClock

    r = lr.LiveRunner(env.cfg("simulate", poll_interval_s=0.005), read_transport=FakeNode(), clock=RealClock())
    old = signal.getsignal(signal.SIGINT)
    lr.install_signal_handlers(r)
    try:
        threading.Timer(0.2, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
        assert r.run() == lr.EXIT_OK
    finally:
        signal.signal(signal.SIGINT, old)
    assert summary(r)["stop_reason"] == "signal:SIGINT"


def test_sigterm_during_receipt_wait_marks_the_in_flight_order_unresolved(env):
    node = FakeNode(estimate=600_000)
    fired = []

    def on_poll(h):
        if not fired:
            fired.append(h)
            os.kill(os.getpid(), signal.SIGTERM)

    node.on_receipt_poll = on_poll
    r = env.runner("live", node, send=FakeSend(node), max_rpc_calls=500, receipt_timeout_s=30.0)  # time.* simulated
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    lr.install_signal_handlers(r)
    try:
        env.write_orders(make_order(now=env.now, idx=1))
        code = r.run()
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    assert code == lr.EXIT_OK and r.stop_reason == "signal:SIGTERM"
    s = summary(r)
    assert len(s["unresolved_orders"]) == 1 and s["sent"] == 1
    assert r.ledger.in_flight()[0]["state"] == "submitted"  # durable: the next start reconciles it
    assert (r.out_dir / "submitter" / "stop.json").exists()  # LiveSubmitter.install_signal_handlers() ran too


def test_summary_carries_the_requested_metrics(env):
    node = FakeNode()
    r = env.runner("dry_sign", node)
    env.write_orders(*[make_order(idx=i, plan={"amountIn": 25_000_000 + i}) for i in range(1, 5)], make_order(idx=9, age_s=3.0), make_order(idx=10, plan={"amountIn": 10**13}))
    r.cfg.max_runtime_s = 0.3
    r.run()
    s = summary(r)
    for key in ("would_send", "rejections", "simulation_classes", "gas_estimate", "latency_ms", "rpc", "startup_checks", "unresolved_orders"):
        assert key in s
    assert s["would_send"] == 4 and s["signed_dry"] == 4
    assert s["rejections"]["freshness_stale"] == 1 and s["rejections"]["plan"] == {"PLAN_AMOUNT_EXCEEDS_CAP": 1}
    assert s["gas_estimate"]["p50"] == 600_000 and s["gas_estimate"]["n"] == 4
    assert set(s["latency_ms"]["observe_to_sign"]) == {"n", "min", "p50", "p90", "max"} and s["latency_ms"]["observe_to_sign"]["n"] == 4
    assert set(s["simulation_classes"]) == set(lr.SIM_CLASSES)
    assert stat.S_IMODE(os.stat(r.out_dir / "runner_summary.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(r.out_dir).st_mode) == 0o700


def test_percentile_is_nearest_rank():
    assert lr._pct([], 50) is None
    assert lr._pct([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5.0
    assert lr._pct([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90) == 9.0


# ---------------------------------------------------------------------------
# integration regressions found while wiring the pieces
# ---------------------------------------------------------------------------
def test_signer_accepts_direction_2_as_emitted_by_shadow(env):
    r = env.runner("dry_sign")
    r.startup()
    r.process_order(make_order(plan={"direction": 2}))
    assert r.m.signed == 1


def test_submitter_keeps_worst_loss_usd_of_the_callers_reservation(env):
    r, node, send = live(env)
    env.write_orders(make_order())
    r.run()
    oid = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["order_id"]
    # the reservation was settled already; re-run the reserve path directly to check the carried fields
    g = r.governor
    g.reserve("probe-1", 10**13, 99, worst_loss_usd=0.07)
    sub = r.submitter._sub
    prev = g.state.pending_orders["probe-1"]
    g.reserve("probe-1", 2 * 10**13, prev.get("target_block"), worst_loss_usd=prev.get("worst_loss_usd"))
    assert g.state.pending_orders["probe-1"]["worst_loss_usd"] == 0.07 and sub is not None and oid


def test_shadow_package_never_imports_the_runner_family():
    shadow = ROOT / "tools" / "shadow"
    banned = ("live_runner", "live_rpc", "live_submit_adapter", "build_pins", "deploy_executor", "executor_admin",
              "live_submitter", "executor_signer")
    import re

    for py in sorted(shadow.rglob("*.py")):
        text = py.read_text(encoding="utf-8")
        for name in banned:
            assert not re.search(rf"tools\.live\.{name}\b|from tools\.live import [^\n]*\b{name}\b", text), (py, name)


def test_runner_family_has_no_broadcast_or_key_literals():
    for name in ("live_runner", "live_rpc", "live_submit_adapter", "build_pins"):
        text = (ROOT / "tools" / "live" / f"{name}.py").read_text(encoding="utf-8").lower()
        for tok in ("eth_send" + "rawtransaction", "eth_send" + "transaction", "sign_" + "transaction", "eth_" + "account",
                    "account." + "from_key", "private" + "_key"):
            assert tok not in text, (name, tok)


def test_live_max_orders_counts_sent_orders_not_rejected_ones(env):
    r, node, send = live(env)
    bad = make_order(idx=1, plan={"amountIn": 10**13})  # rejected by the plan (over the cap): never sent
    env.write_orders(bad, make_order(idx=2))
    assert r.run() == lr.EXIT_OK
    assert r.m.sent == 1 and len(send.payloads) == 1 and r.m.rej_plan["PLAN_AMOUNT_EXCEEDS_CAP"] == 1


def test_rehearsal_modes_cap_orders_processed(env):
    r = env.runner("simulate", max_orders=2)
    env.write_orders(*[make_order(idx=i) for i in range(1, 6)])
    assert r.run() == lr.EXIT_OK and r.stop_reason == "max_orders_reached" and r.m.orders_processed == 2


def test_duplicate_signed_tx_is_a_refusal_not_a_crash(env):
    r = env.runner("dry_sign")
    r.startup()
    o1 = make_order(idx=1)
    o2 = make_order(idx=2)  # identical plan, same clock, same nonce => byte-identical signed tx
    r.process_order(o1)
    r.process_order(o2)
    assert r.m.signed == 1 and r.m.rej_other["sign_refused"] == 1 and r.exit_code == lr.EXIT_OK


def test_runner_talks_to_the_submitter_only_through_the_adapter():
    import ast

    tree = ast.parse((ROOT / "tools" / "live" / "live_runner.py").read_text())
    idents = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            idents.add(n.id)
        elif isinstance(n, ast.Attribute):
            idents.add(n.attr)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            idents.update(a.name for a in n.names)
    for banned in ("LiveSubmitter", "SubmitterConfig", "SendRefused", "SubmitterHalted", "SignRefused", "_require_keys", "_send_raw"):
        assert banned not in idents, banned
    assert "live_submit_adapter" in idents or "adapter" in idents


def test_one_kill_file_for_runner_submitter_and_governor(env):
    r = env.runner("dry_sign")
    assert r.governor.config.kill_switch_file == Path(str(env.kill_file))
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.m.signed == 1
    env.kill_file.write_text("stop")  # the Governor itself now refuses (and so would the submitter)
    d = r.governor.evaluate(lr.GovOrder(1, USDG_ADDR, 1, 1, 0.0), "probe")
    assert d.stop and d.checks["kill_switch"] is False


def test_non_ok_simulation_is_rejected_by_the_sim_gate_not_by_a_side_effect(env):
    node = FakeNode()
    node.call_error = REV("INSUFFICIENT_PROFIT")
    r = env.runner("dry_sign", node)
    r.startup()
    r.process_order(make_order())
    last = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert last["outcome"] == "sim_revert_min_profit" and not r.m.rej_other and r.m.signed == 0


def test_live_reads_a_fresh_eoa_balance_for_every_order(env):
    r, node, send = live(env, stage="window", max_orders=2)
    env.write_orders(make_order(idx=1), make_order(idx=2, plan={"amountIn": 25_000_001}))
    r.run()
    assert node.methods().count("eth_getBalance") == 1 + 2  # startup + one per order


def test_state_override_slots_match_the_compiler_storage_layout(env):
    """The override may write ONLY owner (slot 0, offset 0), leave paused (slot 0, offset 20) at 0, and set
    _locked (slot 1) to _NOT_ENTERED; the layout file comes from solc --storage-layout of the pinned build."""
    import re

    layout = json.loads((ROOT / "contracts" / "build" / "ArbExecutorV1.storage_layout.json").read_text())
    info = json.loads((ROOT / "contracts" / "build" / "BUILD_INFO.json").read_text())
    # the layout is for the pinned build (a rebuild without regenerating the layout fails here)
    assert layout["runtime_sha256_of_bytes"] == info["runtime"]["sha256_of_bytes"]
    assert layout["source_sha256"] == info["source_sha256"]
    var = {v["label"]: v for v in layout["storage"]}
    assert (var["owner"]["slot"], var["owner"]["offset"], var["owner"]["type"]) == ("0", 0, "t_address")
    assert (var["paused"]["slot"], var["paused"]["offset"], var["paused"]["type"]) == ("0", 20, "t_bool")
    assert (var["_locked"]["slot"], var["_locked"]["offset"], var["_locked"]["type"]) == ("1", 0, "t_uint256")
    src = (ROOT / "contracts" / "ArbExecutorV1.sol").read_text()
    not_entered = int(re.search(r"_NOT_ENTERED\s*=\s*(\d+)", src).group(1))
    r = env.runner("simulate")
    (addr, ov), = r.sim_override.items()
    diff = {int(k, 16): int(v, 16) for k, v in ov["stateDiff"].items()}
    assert set(diff) == {int(var["owner"]["slot"]), int(var["_locked"]["slot"])}  # nothing else is written
    owner_word = diff[int(var["owner"]["slot"])]
    assert owner_word >> (8 * var["paused"]["offset"]) == 0  # paused byte and everything above the owner stay 0
    assert owner_word == int(r.sim_from, 16)  # owner sits in the low 20 bytes (offset 0) and is the sender
    assert diff[int(var["_locked"]["slot"])] == not_entered
    # variables the override does not touch must be fine at their zero default (no ENTERED/in-flight flags)
    assert {v["label"] for v in layout["storage"]} - {"owner", "paused", "_locked"} == {
        "_expectedV3Callback", "_inFlashLoan", "_inV4Unlock", "_expectedV3ZeroForOne", "_expectedV3TokenIn",
        "_expectedV3MaxPay", "_expectedV3Paid", "pendingOwner"}


# ---------------------------------------------------------------------------
# REAL Governor + REAL ledger + new LiveSubmitter API (R20-LIVE-SIGN merge)
# ---------------------------------------------------------------------------
def _gas_usd(node) -> float:
    return node.receipt_gas_used * GAS_PRICE / 1e18 * ETH_USD


def test_full_cycle_reserve_upgrade_receipt_outcome_with_the_real_governor(env):
    r, node, send = live(env)  # stage canary: max_orders_total == 1, so a double-counted pre-reservation would refuse
    node.receipt_profit = 400_000
    seen = {}

    def on_send(raw):
        seen.update(dict(r.governor.state.pending_orders[oid_of(r)]))
        seen["orders_total"] = r.governor.state.orders_total
        seen["reserved"] = r.governor.state.daily_gas_wei_reserved

    send.on_send = on_send
    env.write_orders(make_order(idx=1))
    assert r.run() == lr.EXIT_OK and r.m.sent == 1 and r.m.settled["success"] == 1
    # at send time: ONE reservation (runner's, upgraded by the charge), keeping the runner's worst_loss_usd / target block
    assert seen["orders_total"] == 1 and seen["worst_loss_usd"] > 0 and seen["target_block"] == L2_HEAD + 25
    worst_pre = 700_000 * math.ceil(GAS_PRICE * 2.0)
    assert seen["gas_wei_estimate"] >= worst_pre and seen["reserved"] == seen["gas_wei_estimate"]
    # after the receipt: booked once, reservation gone, daily books exact
    g = r.governor.state
    gas_wei = node.receipt_gas_used * GAS_PRICE
    assert g.daily_gas_wei_used == gas_wei and g.daily_gas_wei_reserved == 0 and g.pending_orders == {}
    assert g.consecutive_failures == 0 and g.daily_loss_usd == 0.0  # 0.4 USDG realised > gas
    oid = oid_of(r)
    entry = r.ledger.get(oid)
    assert entry["state"] == "settled" and entry["settlement"]["source"] == "receipt"
    assert entry["settlement"]["gas_wei"] == gas_wei and abs(entry["settlement"]["pnl_usd"] - (0.4 - _gas_usd(node))) < 1e-9
    assert g.orders_total == 1  # the canary budget is used up


def test_full_cycle_with_a_loss_books_daily_loss_and_failure(env):
    node = FakeNode(estimate=600_000)
    node.receipt_status = 0  # reverted on chain: gas lost, no profit
    r, node, send = live(env, node)
    env.write_orders(make_order(idx=1))
    r.run()
    g = r.governor.state
    assert g.daily_gas_wei_used == node.receipt_gas_used * GAS_PRICE
    assert abs(g.daily_loss_usd - _gas_usd(node)) < 1e-9 and g.consecutive_failures == 1 and g.pending_orders == {}


def oid_of(r):
    return [json.loads(x) for x in (r.out_dir / "runner_orders.jsonl").read_text().splitlines()][-1]["order_id"] \
        if (r.out_dir / "runner_orders.jsonl").exists() else next(iter(r.governor.state.pending_orders))


def test_conditional_rejection_releases_the_reservation_and_does_not_use_the_order_budget(env):
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500, conditional_ttl_s=30)
    r.startup()
    send.error = {"code": -32003, "message": "options check failed: condition not met"}
    r.process_order(make_order(idx=1))
    g = r.governor.state
    assert r.m.sent == 0 and r.m.rej_other["conditional_rejected"] == 1
    assert send.payloads and send.payloads[0]["method"] == "eth_sendRawTransactionConditional"
    assert g.pending_orders == {} and g.daily_gas_wei_reserved == 0 and g.orders_total == 0  # budget slot returned
    assert g.consecutive_failures == 0 and g.daily_loss_usd == 0.0 and g.daily_gas_wei_used == 0
    assert r._nonce == 5 and r.stop_reason is None  # nonce unchanged, runner keeps going
    assert r.submitter.in_flight is None and r.submitter.halted is None
    entry = r.ledger.get(read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["order_id"])
    assert entry["state"] == "settled" and entry["settlement"]["source"] == "governor_settled"
    # the (canary, max 1) order budget is still available: the next order goes out with the SAME nonce
    send.error = None
    r.process_order(make_order(idx=2, plan={"amountIn": 25_000_001}))
    assert r.m.sent == 1 and r.governor.state.orders_total == 1
    assert Account.recover_transaction(bytes.fromhex(send.payloads[-1]["params"][0][2:])) == env.signer_address
    assert json.loads(json.dumps(send.payloads[-1]["params"][1])) == {"timestampMax": int(env.clock.utc_epoch()) + 30}


def test_a_replayed_calldata_is_refused_and_its_prereservation_is_released(env):
    r, node, send = live(env, stage="window", max_orders=5)
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.m.sent == 1 and r.governor.state.orders_total == 2  # the helper canary's order + this one (cumulative)
    r.process_order(make_order(idx=2))  # byte-identical plan => identical calldata, different order id
    assert r.m.sent == 1 and r.m.rej_other["send_refused"] == 1 and len(send.payloads) == 1
    g = r.governor.state
    assert g.pending_orders == {} and g.orders_total == 2 and g.daily_gas_wei_reserved == 0
    last = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert last["outcome"] == "send_refused" and "already submitted" in last["reason"]
    assert r.ledger.get(last["order_id"])["state"] == "settled" and r.submitter.halted is None
    # the very same order line twice is dropped by the runner before it costs anything
    r.process_order(make_order(idx=1))
    assert r.m.duplicates == 1
    # the same order_id re-submitted straight to the submitter is refused as well
    with pytest.raises(ls.SendRefused, match="already submitted"):
        r.submitter._sub.submit(
            "0x" + "00", order_id=read_jsonl(r.out_dir / "runner_orders.jsonl")[0]["order_id"], nonce=6, gas_limit=1,
            max_fee_per_gas=1, max_priority_fee_per_gas=0,
        )


def test_submit_receives_order_floor_and_balance_from_the_runner(env, monkeypatch):
    r, node, send = live(env)
    r.startup()
    seen = {}
    real = r.submitter._sub.submit

    def spy(calldata, **kw):
        seen.update(kw, calldata=calldata)
        return real(calldata, **kw)

    monkeypatch.setattr(r.submitter._sub, "submit", spy)
    r.process_order(make_order(idx=1))
    from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata

    d = decode_execute_arb_calldata(seen["calldata"])
    assert seen["min_profit_floor"] == d["minProfit"] > 0  # gas + tax + target-net floor in tokenQuote units
    assert seen["eoa_balance_wei"] == node.balance and seen["order"].flashloan_amount_wei == d["amountIn"]
    assert seen["order"].flashloan_asset == d["tokenQuote"].lower() and seen["nonce"] == 5
    assert seen["max_priority_fee_per_gas"] == 0


def test_signer_refuses_a_plan_below_the_floor_and_the_runner_releases_the_reservation(env, monkeypatch):
    r, node, send = live(env)
    r.startup()
    real = r.submitter._sub.submit
    monkeypatch.setattr(r.submitter._sub, "submit", lambda cd, **kw: real(cd, **{**kw, "min_profit_floor": kw["min_profit_floor"] + 1}))
    r.process_order(make_order(idx=1))
    assert r.m.sent == 0 and r.m.rej_other["sign_refused"] == 1 and send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0


def test_stop_signal_during_submit_leaves_a_booked_send_in_the_ledger_as_unresolved(env):
    node = FakeNode(estimate=600_000)
    send = FakeSend(node, on_send=lambda raw: os.kill(os.getpid(), signal.SIGTERM))
    r = env.runner("live", node, send=send, max_rpc_calls=500)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    lr.install_signal_handlers(r)
    try:
        env.write_orders(make_order(idx=1))
        assert r.run() == lr.EXIT_OK
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    assert r.stop_reason == "signal:SIGTERM" and len(send.payloads) == 1
    inflight = r.ledger.in_flight()
    assert len(inflight) == 1 and inflight[0]["tx_hash"] and inflight[0]["state"] == "submitted"  # bound to its tx
    assert summary(r)["unresolved_orders"][0]["tx_hash"] == inflight[0]["tx_hash"]
    assert r.governor.state.pending_orders  # the reservation stays until the receipt / TTL settles it


def test_state_dir_is_the_explicit_absolute_path_and_the_submitter_state_is_bound(env):
    r, node, send = live(env)
    r.startup()
    st = json.loads((env.tmp / "state" / "submitter_state.json").read_text())
    assert st["binding"]["address"] == env.signer_address and st["binding"]["chainId"] == 4663 and st["binding"]["executor"] == EXECUTOR
    assert not (r.out_dir / "submitter" / "state.json").exists()  # reports (out-dir) and state (state-dir) are separate
    p = lr.build_arg_parser().parse_args(["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t", "--state-dir", "/abs/state",
                                          "--first-run", "--conditional-ttl-s", "20"])
    c = lr.config_from_args(p)
    assert c.state_dir == Path("/abs/state") and c.first_run is True and c.conditional_ttl_s == 20


def test_runner_closes_the_submitter_lock_on_exit(env):
    r, node, send = live(env)
    r.run()
    from tools.live.live_submitter import LiveSubmitter  # noqa: F401

    env.write_orders()
    r2 = env.runner("live", FakeNode(), send=FakeSend(), out_dir=env.tmp / "out_again")  # same state dir: lock was released
    r2.submitter.close()


# ---------------------------------------------------------------------------
# R2 diagnosis fixes: head wait + eth_call pinned at the quote block (P0-a), maxBlock base (P0-b), records (P0-c)
# ---------------------------------------------------------------------------
from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata  # noqa: E402

N0 = L2_HEAD + 3  # a quote block 3 blocks AHEAD of the (lagging) public RPC head


def lag_order(n: int = N0, idx: int = 1, **over):
    return make_order(idx=idx, quote_block_number_used=n, detected_at_block=n, **over)


def exec_calls(node):
    return [c for c in node.calls if c["method"] in ("eth_call", "eth_estimateGas") and c["params"][0].get("data", "").startswith("0x5e24f239")]


def test_quote_block_of_reads_quote_block_number_used_then_detected_at_block():
    assert lr.quote_block_of({"quote_block_number_used": 5, "detected_at_block": 9}) == 5
    assert lr.quote_block_of({"detected_at_block": 9}) == 9
    assert lr.quote_block_of({"quote_block_number_used": "5", "detected_at_block": True}) is None
    assert lr.quote_block_of({"quote_block_number_used": 0}) is None and lr.quote_block_of({}) is None


def test_plan_base_block_is_the_max_of_quote_block_and_rpc_head():
    assert lr.plan_base_block(100, 97) == 100 and lr.plan_base_block(100, 103) == 103 and lr.plan_base_block(100, 100) == 100
    assert lr.plan_base_block(None, 97) == 97


def test_waits_for_the_rpc_head_then_pins_eth_call_and_estimate_at_the_quote_block(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD + 1, N0]  # head trails the signal block by 3, catches up on the 2nd poll
    r = env.runner("simulate", node)
    r.startup()
    t0 = env.clock.monotonic()
    r.process_order(lag_order())
    assert node.methods().count("eth_blockNumber") == 3  # the first read + 2 polls
    assert round(env.clock.monotonic() - t0, 6) == 0.15  # two polls, 75 ms apart
    ex = exec_calls(node)
    assert [(c["method"], c["params"][1]) for c in ex] == [
        ("eth_call", hex(N0)), ("eth_estimateGas", hex(N0)), ("eth_call", hex(N0)),  # the reference call is pinned to the highest head seen (= N0 now)
    ]
    # ordering: nothing was simulated before the head reached N
    ms = node.methods()
    assert ms.index("eth_call") > max(i for i, m in enumerate(ms) if m == "eth_blockNumber")
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["quote_block"] == N0 and rec["head_at_sim"] == N0 and rec["head_first"] == L2_HEAD
    assert rec["head_lag_blocks"] == 3 and rec["wait_ms"] == 150.0 and rec["sim_block"] == hex(N0)
    assert r.m.would_send == 1 and r.m.skipped_head_lag == 0


def test_head_already_at_or_past_the_quote_block_does_not_wait(env):
    node = FakeNode()  # head L2_HEAD
    r = env.runner("simulate", node)
    r.startup()
    t0 = env.clock.monotonic()
    r.process_order(lag_order(n=L2_HEAD))
    r.process_order(lag_order(n=L2_HEAD - 7, idx=2))
    assert node.methods().count("eth_blockNumber") == 2 and env.clock.monotonic() == t0  # one read per order, no sleep
    recs = read_jsonl(r.out_dir / "simulate.jsonl")
    assert [x["wait_ms"] for x in recs] == [0.0, 0.0] and [x["head_lag_blocks"] for x in recs] == [0, -7]
    assert [c["params"][1] for c in exec_calls(node) if c["method"] == "eth_call"] == [hex(L2_HEAD), hex(L2_HEAD), hex(L2_HEAD - 7), hex(L2_HEAD)]


def test_head_wait_timeout_is_skipped_head_lag_and_nothing_is_simulated(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD]  # never catches up
    r = env.runner("simulate", node, max_head_wait_ms=300.0)
    r.startup()
    t0 = env.clock.monotonic()
    r.process_order(lag_order())
    assert node.methods().count("eth_blockNumber") == 1 + 4 and round(env.clock.monotonic() - t0, 6) == 0.3
    assert exec_calls(node) == []
    assert r.m.skipped_head_lag == 1 and r.m.sim_classes == {} and r.m.would_send == 0
    j = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert j["outcome"] == "skipped_head_lag" and j["quote_block"] == N0 and j["head"] == L2_HEAD and j["wait_ms"] == 300.0
    assert not (r.out_dir / "simulate.jsonl").exists()
    r.write_summary()
    s = summary(r)
    assert s["rejections"]["skipped_head_lag"] == 1 and s["head_lag"]["skipped_head_lag"] == 1


def test_max_head_wait_zero_never_polls(env):
    node = FakeNode()
    r = env.runner("simulate", node, max_head_wait_ms=0)
    r.startup()
    r.process_order(lag_order())
    assert node.methods().count("eth_blockNumber") == 1 and r.m.skipped_head_lag == 1 and exec_calls(node) == []


def test_head_wait_polls_only_spend_the_surplus_of_the_rpc_budget(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD]
    need = 4 + 1  # simulate: head, gas price, eth_call@N, estimate@N + the latest call
    r = env.runner("simulate", node, max_rpc_calls=need + 3 + 1, max_head_wait_ms=1500.0)  # startup uses chain id: +1
    r.startup()
    r.process_order(lag_order())
    # the order keeps what its own simulation would need; polls took only the 3 spare calls
    assert node.methods().count("eth_blockNumber") == 1 + 3 and r.m.skipped_head_lag == 1
    r.write_summary()
    assert summary(r)["rpc"]["refused_after_cap"] == 0 and r.budget.remaining == need - 2  # head read + gas price are in `need` and already spent


def test_also_latest_records_both_results_separately(env):
    node = FakeNode()
    # alive at the quote block, gone on latest
    n2 = L2_HEAD - 2  # N differs from the head, so the head-pinned reference call is told apart by its block
    node.call_hook = lambda tx, blk: REV("INSUFFICIENT_QUOTE_FOR_REPAY") if blk == hex(L2_HEAD) else None
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(lag_order(n=n2))
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["class"] == lr.OK_PROFIT  # the decision follows the quote-block state
    assert rec["sim_at_quote_block"]["class"] == lr.OK_PROFIT and rec["sim_at_quote_block"]["block"] == hex(n2)
    assert rec["sim_at_quote_block"]["gas_estimate"] == 600_000
    assert rec["sim_at_latest"]["class"] == lr.REVERT_NO_EDGE and rec["sim_at_latest"]["block"] == hex(L2_HEAD)
    # and the other way round: reverts at N (the decision), alive on latest
    node2 = FakeNode()
    node2.call_hook = lambda tx, blk: None if blk == hex(L2_HEAD) else REV("INSUFFICIENT_PROFIT")
    r2 = env.runner("simulate", node2, out_dir=env.tmp / "out2")
    r2.startup()
    r2.process_order(lag_order(n=n2))
    rec2 = read_jsonl(r2.out_dir / "simulate.jsonl")[0]
    assert rec2["class"] == lr.REVERT_MIN_PROFIT and rec2["sim_at_quote_block"]["class"] == lr.REVERT_MIN_PROFIT
    assert rec2["sim_at_latest"]["class"] == lr.OK_PROFIT and r2.m.would_send == 0
    r.write_summary()
    r2.write_summary()
    s, s2 = summary(r), summary(r2)
    assert s["simulation_classes_at_quote_block"][lr.OK_PROFIT] == 1 and s["simulation_classes_at_latest"][lr.REVERT_NO_EDGE] == 1
    assert s["simulation_classes_at_latest"][lr.OK_PROFIT] == 0 and s["simulation_classes"][lr.OK_PROFIT] == 1
    assert s2["simulation_classes_at_quote_block"][lr.REVERT_MIN_PROFIT] == 1 and s2["simulation_classes_at_latest"][lr.OK_PROFIT] == 1


def test_no_also_latest_makes_no_second_call(env):
    node = FakeNode()
    r = env.runner("simulate", node, also_latest=False)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert [(c["method"], c["params"][1]) for c in exec_calls(node)] == [("eth_call", hex(L2_HEAD)), ("eth_estimateGas", hex(L2_HEAD))]
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["sim_at_latest"] is None and rec["sim_at_quote_block"]["class"] == lr.OK_PROFIT
    assert r._calls_needed() == lr.CALLS_PER_ORDER["simulate"]
    assert env.runner("simulate", FakeNode(), out_dir=env.tmp / "o2")._calls_needed() == lr.CALLS_PER_ORDER["simulate"] + 1


def test_order_without_a_quote_block_simulates_once_on_latest_in_rehearsal_and_is_refused_live(env):
    node = FakeNode()
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(make_order(detected_at_block=None))
    assert [(c["method"], c["params"][1]) for c in exec_calls(node)] == [("eth_call", hex(L2_HEAD)), ("eth_estimateGas", hex(L2_HEAD))]
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["quote_block"] is None and rec["sim_at_quote_block"] is None and rec["sim_at_latest"]["class"] == lr.OK_PROFIT
    # live fails closed: it cannot prove the RPC state contains the signal
    lnode = FakeNode(estimate=600_000)
    lr_, lnode, send = live(env, lnode, out_dir=env.tmp / "outlive")
    lr_.startup()
    lr_.process_order(make_order(detected_at_block=None))
    assert lr_.m.rej_other["quote_block_unknown"] == 1 and send.payloads == [] and exec_calls(lnode) == []


def test_max_block_is_measured_from_max_of_quote_block_and_rpc_head(env):
    # head BEHIND the quote block when the plan is built: base = N (not the lagging head)
    node = FakeNode()
    node.block_seq = [L2_HEAD, N0]
    r = env.runner("simulate", node)
    r.startup()
    r.process_order(lag_order())
    d = decode_execute_arb_calldata(exec_calls(node)[0]["params"][0]["data"])
    assert d["maxBlockNumber"] == N0 + 25 != L2_HEAD + 25 and d["maxBlockNumber"] == N0 + r.plan_cfg.slack_blocks
    assert d["deadline"] == int(NOW) + 3
    # head AHEAD of the quote block: base = head
    node2 = FakeNode()
    r2 = env.runner("simulate", node2, out_dir=env.tmp / "out2")
    r2.startup()
    r2.process_order(lag_order(n=L2_HEAD - 20))
    d2 = decode_execute_arb_calldata(exec_calls(node2)[0]["params"][0]["data"])
    assert d2["maxBlockNumber"] == L2_HEAD + 25


def test_head_lag_distribution_and_plan_params_are_in_the_summary(env):
    node = FakeNode()
    r = env.runner("simulate", node, max_head_wait_ms=0)  # lagging orders are skipped, but their lag is still measured
    r.startup()
    for i, n in enumerate((L2_HEAD + 1, L2_HEAD + 2, L2_HEAD + 4, L2_HEAD + 6, L2_HEAD - 1), start=1):
        r.process_order(lag_order(n=n, idx=i))
    r.write_summary()
    h = summary(r)["head_lag"]
    assert h["blocks_behind_quote_block"] == {"n": 5, "min": -1.0, "p50": 2.0, "p90": 6.0, "max": 6.0}
    assert h["n_behind"] == 4 and h["skipped_head_lag"] == 4 and h["wait_ms"]["n"] == 5
    pp = summary(r)["plan_params"]
    assert pp["slack_blocks"] == 25 and pp["slack_seconds"] == 3 and pp["gas_limit_est"] == 700_000
    assert pp["max_head_wait_ms"] == 0 and pp["also_latest"] is True


def test_real_measured_gas_fits_the_700k_assumption_and_anything_above_it_is_refused(env):
    for est, ok in ((535_083, True), (685_000, True), (700_000, True), (700_001, False)):  # R2 rerun: p50 520k, p90 625k, max 685k
        node = FakeNode(estimate=est)
        r = env.runner("dry_sign", node, out_dir=env.tmp / f"o{est}", executor_address=EXECUTOR)
        r.startup()
        r.process_order(lag_order(n=L2_HEAD))
        assert (r.m.signed == 1) is ok and r.m.rej_other["sim_gas_above_plan_assumption"] == (0 if ok else 1)
        if ok:
            assert r.m.gas_estimates == [float(est)]
            # the signed gas limit is estimateGas x multiplier (the signer's hard cap sits far above it)
            signed = list((r.out_dir / "submitter").glob("signed_*.json"))
            assert signed and json.loads(signed[0].read_text())["gas_limit"] == math.ceil(est * r.cfg.gas_limit_multiplier)


def regressing_head(r, *vals):
    """Replace the runner's head source by a scripted one (the last value repeats). Returns the list of calls made.
    (R20-LIVE-SPEED: the runner's `_head()` never goes backwards on a lower ENDPOINT answer -- that is what the
    max-head tests cover; this helper exercises the pre-send re-check on its own.)"""
    seq, calls = list(vals), []

    def _head():
        calls.append(1)
        v = seq.pop(0) if len(seq) > 1 else seq[0]
        r._max_head = max(r._max_head, v)  # (the pinned reference call reads the highest head seen)
        return v

    r._head = _head
    return calls


def test_live_rechecks_the_head_right_before_the_send_and_does_not_wait_again(env):
    # the public RPC answers with an OLDER head right before the send: skipped at once (no second head wait), nothing reserved
    node = FakeNode(estimate=600_000)
    r, node, send = live(env, node, max_head_wait_ms=300.0)
    r.startup()
    head_calls = regressing_head(r, L2_HEAD, L2_HEAD - 3)  # 1st read ok (N = L2_HEAD), the pre-send read regresses and stays there
    t0 = env.clock.monotonic()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.skipped_head_lag == 1 and send.payloads == [] and r.governor.state.pending_orders == {}
    assert r.ledger.in_flight() == [] and r.m.sent == 0
    assert len(head_calls) == 2  # first read + the pre-send read: NO polling
    assert env.clock.monotonic() == t0  # and no sleeping
    j = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
    assert j["outcome"] == "skipped_head_lag" and j["stage"] == "before_send" and j["wait_ms"] == 0.0


def test_cli_exposes_the_head_wait_and_also_latest_switches():
    p = lr.build_arg_parser()
    base = ["--session-dir", "x", "--out-dir", "o", "--tax-cache", "t"]
    a = p.parse_args(base)
    assert a.max_head_wait_ms == 1500 and a.also_latest is True and 50 <= a.head_poll_ms <= 100
    b = p.parse_args(base + ["--no-also-latest", "--max-head-wait-ms", "800"])
    assert b.also_latest is False and b.max_head_wait_ms == 800
    cfg = lr.config_from_args(b)
    assert cfg.also_latest is False and cfg.max_head_wait_ms == 800 and cfg.head_poll_ms == a.head_poll_ms


@pytest.mark.parametrize("over", [{"max_head_wait_ms": -1}, {"max_head_wait_ms": float("nan")}, {"head_poll_ms": 0}, {"also_latest": 1}])
def test_head_wait_config_is_validated(env, over):
    with pytest.raises(lr.ConfigError):
        lr.validate_config(env.cfg("simulate", **over))


# ---------------------------------------------------------------------------
# coordinator rulings: pre-send `latest` gate (skipped_dead_at_latest) and the plan rebuild after the head wait
# ---------------------------------------------------------------------------
def dies_on_gate(node):
    """Alive on N and on the informational head-pinned call; dead on the LAST call before signing (the gate). Calls are
    counted per eth_call: 1 = N, 2 = the reference call, 3 = the gate (both of the latter are pinned to the highest head seen)."""
    seen = {"calls": 0}

    def hook(tx, blk):
        seen["calls"] += 1
        if seen["calls"] >= 3:
            return REV("INSUFFICIENT_QUOTE_FOR_REPAY")
        return None

    node.call_hook = hook
    return seen


def test_latest_gate_skips_a_dead_opportunity_in_dry_sign_refuse_and_live(env):
    for mode in ("dry_sign", "refuse"):
        node = FakeNode()
        dies_on_gate(node)
        send = FakeSend(node)
        r = env.runner(mode, node, send=send, out_dir=env.tmp / f"o_{mode}")
        r.startup()
        r.process_order(make_order(idx=1))
        assert r.m.skipped_dead_at_latest == 1 and r.m.signed == 0 and r.m.refused_at_send_raw == 0 and r.m.would_send == 0
        assert send.payloads == [] and not list((r.out_dir / "submitter").glob("signed_*.json"))
        assert r.submitter.in_flight is None and r.submitter.halted is None
        j = read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]
        assert j["outcome"] == "skipped_dead_at_latest" and j["cls"] == lr.REVERT_NO_EDGE
        r.write_summary()
        s = summary(r)
        assert s["rejections"]["skipped_dead_at_latest"] == 1 and s["latest_gate_classes"][lr.REVERT_NO_EDGE] == 1
    # live: nothing reserved, nothing sent, and the order budget (canary: 1) is still there for the next order
    node = FakeNode(estimate=600_000)
    seen = dies_on_gate(node)
    r, node, send = live(env, node, out_dir=env.tmp / "o_live", state_dir=env.tmp / "st_live")
    r.startup()
    r.process_order(make_order(idx=1))
    assert r.m.skipped_dead_at_latest == 1 and r.m.sent == 0 and send.payloads == []
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []
    seen["calls"] = -10  # the opportunity is alive again
    r.process_order(make_order(idx=2, plan={"amountIn": 24_000_000}))
    assert r.m.sent == 1 and r.m.skipped_dead_at_latest == 1 and len(send.payloads) == 1


def test_latest_gate_is_one_fresh_head_read_plus_one_latest_call_right_before_signing(env):
    node = FakeNode()
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD))
    seq = [(c["method"], c["params"][1] if c["method"] in ("eth_call", "eth_estimateGas") else None) for c in node.calls[before:]]
    assert seq == [
        ("eth_blockNumber", None), ("eth_gasPrice", None),
        ("eth_call", hex(L2_HEAD)), ("eth_estimateGas", hex(L2_HEAD)), ("eth_call", hex(L2_HEAD)),  # N, N, informational (pinned to the max head)
        ("eth_blockNumber", None), ("eth_call", hex(L2_HEAD)), ("eth_blockNumber", None),  # the gate (pinned, not `latest`), then the margin head
    ]
    assert r.m.signed == 1 and r.m.skipped_dead_at_latest == 0
    # the gate is not run in simulate mode (nothing is signed there)
    node2 = FakeNode()
    r2 = env.runner("simulate", node2, out_dir=env.tmp / "o_sim")
    r2.startup()
    r2.process_order(lag_order(n=L2_HEAD))
    assert [c["params"][1] for c in node2.calls if c["method"] == "eth_call"] == [hex(L2_HEAD), hex(L2_HEAD)]


def test_latest_gate_fails_closed_on_an_rpc_error_and_on_a_lagging_head(env):
    node = FakeNode()
    state = {"n": 0}

    def hook(tx, blk):
        state["n"] += 1  # 1 = N, 2 = the reference call, 3 = the gate
        if state["n"] >= 3:
            return {"code": -32005, "message": "rate limit exceeded"}
        return None

    node.call_hook = hook
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    r.process_order(make_order())
    assert r.m.skipped_dead_at_latest == 1 and r.m.signed == 0
    assert read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["cls"] == lr.RPC_ERROR
    # a head that regressed below N right before signing: no gate call at all, skipped as head lag
    node2 = FakeNode()
    r2 = env.runner("dry_sign", node2, send=FakeSend(), out_dir=env.tmp / "o2", max_head_wait_ms=150.0)
    r2.startup()
    regressing_head(r2, L2_HEAD, L2_HEAD - 4)
    r2.process_order(lag_order(n=L2_HEAD))
    assert r2.m.skipped_head_lag == 1 and r2.m.signed == 0 and r2.m.skipped_dead_at_latest == 0
    assert [c["params"][1] for c in node2.calls if c["method"] == "eth_call"] == [hex(L2_HEAD), hex(L2_HEAD)]


@pytest.mark.parametrize("mode,extra", [("dry_sign", {}), ("refuse", {}), ("live", {"live": True})])
def test_calls_per_order_covers_what_a_gated_order_really_uses(env, mode, extra):
    node = FakeNode(estimate=600_000)
    if extra:
        r, node, send = live(env, node)
    else:
        r = env.runner(mode, node, send=FakeSend(node))
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD))
    used = len([c for c in node.calls[before:] if c["method"] != "eth_getTransactionReceipt"])  # receipts: own allowance
    receipt_allowance = lr.LIVE_RECEIPT_CALL_ALLOWANCE if mode == "live" else 0
    needed = r._calls_needed() - receipt_allowance
    # exact, so a gate call that is not budgeted (or a stale table) is caught:
    # head, gas price, [balance], call@N, estimate@N, latest(info), head again, latest(gate), margin head, [submitter: head + nonce]
    assert used == needed == {"dry_sign": 8, "refuse": 10, "live": 11}[mode]
    assert lr.CALLS_PER_ORDER == {"simulate": 4, "dry_sign": 7, "refuse": 9, "live": 10}


def test_plan_is_rebuilt_from_the_newest_head_and_time_after_the_head_wait(env):
    node = FakeNode()
    # the head is 3 behind N, polls for 1.1 s, then jumps WELL past N
    node.block_seq = [L2_HEAD] * 12 + [L2_HEAD + 10]
    r = env.runner("simulate", node, head_poll_ms=100.0)
    r.startup()
    r.process_order(lag_order())
    assert r.m.skipped_head_lag == 0
    d = decode_execute_arb_calldata(exec_calls(node)[0]["params"][0]["data"])
    # first build would have been N + 25 / NOW + 3; the rebuild uses max(N, newest head) and the current time
    assert d["maxBlockNumber"] == (L2_HEAD + 10) + 25 and d["maxBlockNumber"] != N0 + 25
    assert d["deadline"] == int(NOW + 1.2) + 3 == int(NOW) + 4
    # the Governor's target block follows the rebuilt plan too
    rec = read_jsonl(r.out_dir / "simulate.jsonl")[0]
    assert rec["head_at_sim"] == L2_HEAD + 10 and rec["wait_ms"] == 1200.0


def test_a_plan_that_no_longer_builds_after_the_wait_is_rejected_not_simulated(env, monkeypatch):
    import dataclasses

    node = FakeNode()
    node.block_seq = [L2_HEAD, N0]
    r = env.runner("simulate", node)
    r.startup()
    real = r._build_plan
    calls = []

    def flaky(*a, **k):
        res = real(*a, **k)
        calls.append(1)
        return res if len(calls) == 1 else dataclasses.replace(res, ok=False, reject_code="PLAN_TAX_STALE", reject_detail="went stale")

    monkeypatch.setattr(r, "_build_plan", flaky)
    r.process_order(lag_order())
    assert len(calls) == 2 and r.m.rej_plan["PLAN_TAX_STALE"] == 1 and exec_calls(node) == []
    assert read_jsonl(r.out_dir / "runner_orders.jsonl")[-1]["stage"] == "after_head_wait"


def test_the_fresher_pre_send_head_is_what_the_signer_gets_as_current_block(env):
    node = FakeNode()
    r = env.runner("dry_sign", node, send=FakeSend())
    r.startup()
    node.block_seq = [L2_HEAD, L2_HEAD + 2]  # first read, then the pre-send read two blocks later
    seen = {}
    real = r.submitter.submit

    def spy(calldata, **kw):
        seen.update(kw)
        return real(calldata, **kw)

    r.submitter.submit = spy
    r.process_order(lag_order(n=L2_HEAD))
    assert seen["current_block"] == L2_HEAD + 2 and r.m.signed == 1


# ---------------------------------------------------------------------------
# queue_backlog (known limitation: orders are processed strictly one at a time)
# ---------------------------------------------------------------------------
def test_queue_backlog_metrics_show_a_burst_piling_up_behind_the_head_wait(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD]  # the head never reaches N: the order that STARTS burns its head wait (fifo = the legacy strict order)
    r = env.runner("simulate", node, max_head_wait_ms=400.0, max_order_age_ms=450.0, max_runtime_s=3.0, queue_policy="fifo")
    env.write_orders(*(lag_order(idx=i, age_s=0.1) for i in (1, 2, 3)))  # one burst, one poll batch
    assert r.run() == lr.EXIT_OK
    # R20-LIVE-SPEED: #1 ages out WHILE it waits for the head (abandoned at 375 ms, not after the full 400 ms); #2, #3 are stale on start
    assert r.m.skipped_head_lag == 0 and r.m.dropped_stale == 3 and r.m.dropped_stale_head_wait == 1
    s = summary(r)["queue_backlog"]
    assert s["backlog_rows"] == {"n": 3, "min": 0.0, "p50": 1.0, "p90": 2.0, "max": 2.0}  # 2, 1, 0 rows behind
    assert s["detect_to_start_ms"]["n"] == 3 and s["detect_to_start_ms"]["min"] == pytest.approx(100.0, abs=1e-3)
    assert s["detect_to_start_ms"]["max"] == pytest.approx(475.0, abs=1e-3)  # #2/#3 start 0.375 s after #1
    assert s["observe_to_start_ms"]["min"] == 0.0 and s["observe_to_start_ms"]["max"] == pytest.approx(375.0, abs=1e-3)
    assert s["dropped_stale"] == 3 and s["dropped_stale_age_ms"]["n"] == 3
    assert s["dropped_stale_age_ms"]["min"] == pytest.approx(475.0, abs=1e-3)
    assert summary(r)["rejections"]["freshness_stale"] == 3


def test_queue_backlog_is_empty_but_present_when_nothing_was_processed(env):
    r = env.runner("simulate", FakeNode())
    r.write_summary()
    q = summary(r)["queue_backlog"]
    assert q["backlog_rows"]["n"] == 0 and q["dropped_stale"] == 0 and q["dropped_stale_age_ms"]["n"] == 0
