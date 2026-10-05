"""R20-LIVE-SPEED --live-fast-path tests (explicitly approved by the user on 10/2): refuse / live only, default OFF.

What the fast path drops on the real send path: the diagnostic eth_call and eth_estimateGas on the signal block N (and the extra
head reads). What it keeps: the Governor, the four keys, the signer / submitter guard rails, the window margins, and ONE final-gate
eth_call pinned to the highest head seen that must be OK_PROFIT. Fully offline (fake nodes, throw-away keys, simulated clock)."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List

import pytest
from eth_account import Account

from tools.live import _fastpath_golden as G
from tools.live import fast_read as fr
from tools.live import live_runner as lr
from tools.live import test_live_runner as T  # helpers only
from tools.live._live_run_test_support import (
    GAS_PRICE, L2_HEAD, LIMITS_TOML, Env, FakeNode, FakeSend,
)
from tools.live.live_submitter import SimClock, TransportResult

read_jsonl, summary, lag_order, REV = T.read_jsonl, T.summary, T.lag_order, T.REV
N0 = L2_HEAD + 3
EST = 700_000
MAX_FEE = math.ceil(GAS_PRICE * lr.DEFAULT_MAX_FEE_MULTIPLIER)
FAST_URL = "https://rh-mainnet-123.core.chainstack.com/SK9f3a7c1d5e8b2046a1c3e5f7091b2d4"


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def outcomes(r) -> List[Dict[str, Any]]:
    return read_jsonl(r.out_dir / "runner_orders.jsonl")


def fp_runner(env, mode="refuse", node=None, send=None, **over):
    node = node if node is not None else FakeNode()
    send = send if send is not None else FakeSend(node)
    over.setdefault("live_fast_path", True)
    r = env.runner(mode, node, send=send, **over)
    r.node, r.send = node, send
    return r


def live_fp(env, node=None, **over):
    node = node or FakeNode(estimate=600_000)
    node.auto_receipt = True
    over.setdefault("max_rpc_calls", 500)
    return fp_runner(env, "live", node, **over)


def seq_after(node, start):
    """(method, block tag of the call) for every call after `start`; executeArb calls only (the view calls do not occur here)."""
    out = []
    for c in node.calls[start:]:
        tag = c["params"][1] if c["method"] in ("eth_call", "eth_estimateGas") else None
        out.append((c["method"], tag))
    return out


def exec_calls(node):
    return [c for c in node.calls if c["method"] in ("eth_call", "eth_estimateGas") and c["params"][0].get("data", "").startswith("0x5e24f239")]


def capture_submit(r):
    """Records every submitter.submit() call's kwargs (the signing parameters), then forwards."""
    seen: List[Dict[str, Any]] = []
    orig = r.submitter.submit

    def submit(calldata, **kw):
        seen.append(dict(kw, calldata=calldata))
        return orig(calldata, **kw)

    r.submitter.submit = submit
    return seen


# ---------------------------------------------------------------------------
# config / scope
# ---------------------------------------------------------------------------
def test_fast_path_is_off_by_default_and_the_cli_flag_maps_to_the_config():
    base = ["--orders-file", "/x", "--out-dir", "/y", "--tax-cache", "/z"]
    assert lr.config_from_args(lr.build_arg_parser().parse_args(base)).live_fast_path is False
    assert lr.config_from_args(lr.build_arg_parser().parse_args(base + ["--live-fast-path"])).live_fast_path is True
    assert lr.RunnerConfig.__dataclass_fields__["live_fast_path"].default is False


def test_a_non_bool_flag_is_a_config_error(env):
    with pytest.raises(lr.ConfigError, match="live-fast-path"):
        env.runner("refuse", FakeNode(), send=FakeSend(), live_fast_path="yes")


@pytest.mark.parametrize("mode,enabled", [("simulate", False), ("dry_sign", False), ("refuse", True), ("live", True)])
def test_the_fast_path_is_active_only_in_refuse_and_live(env, mode, enabled):
    node = FakeNode(estimate=600_000)
    r = env.runner(mode, node, send=FakeSend(node), live_fast_path=True)
    assert r.fast_path is enabled
    fp = r.summary()["fast_path"]
    assert fp["requested"] is True and fp["enabled"] is enabled


def test_simulate_and_dry_sign_are_not_affected_by_the_flag_byte_for_byte(tmp_path, monkeypatch):
    golden = json.loads(G.GOLDEN_PATH.read_text())
    got = G.collect(tmp_path, monkeypatch, extra_cfg={"live_fast_path": True}, only=("simulate", "dry_sign"))
    assert set(got) == {"simulate", "dry_sign"}
    for name in got:
        assert got[name] == golden[name], name  # RPC calls, journal, sim records, signed files, governor, summary: all identical
    assert any(c[0] == "eth_estimateGas" for c in got["dry_sign"]["rpc_calls"])  # the normal path still estimates gas there


def test_in_simulate_and_dry_sign_the_summary_shows_no_fast_path_activity(env):
    for mode in ("simulate", "dry_sign"):
        node = FakeNode(estimate=600_000)
        r = env.runner(mode, node, send=FakeSend(node), live_fast_path=True, out_dir=env.tmp / ("o_" + mode))
        r.startup()
        r.process_order(lag_order(n=L2_HEAD))
        fp = r.summary()["fast_path"]
        assert fp["enabled"] is False and fp["orders"] == 0 and fp["reads_per_order"]["n"] == 0 and fp["observe_to_sign_ms"]["n"] == 0
        assert [c["method"] for c in node.calls].count("eth_estimateGas") >= 1
        assert r.fast_limiter is None


# ---------------------------------------------------------------------------
# flag OFF == f6acf31, byte for byte
# ---------------------------------------------------------------------------
def test_with_the_flag_off_everything_observable_is_identical_to_f6acf31(tmp_path, monkeypatch):
    golden = json.loads(G.GOLDEN_PATH.read_text())
    got = G.collect(tmp_path, monkeypatch)
    assert set(got) == set(golden)
    for name in golden:
        for key in golden[name]:
            assert got[name][key] == golden[name][key], f"{name}.{key}"
    assert json.dumps(got, sort_keys=True) == json.dumps(golden, sort_keys=True)


def test_the_golden_really_is_an_f6acf31_run_that_estimates_gas_and_calls_on_n():
    golden = json.loads(G.GOLDEN_PATH.read_text())
    calls = golden["live"]["rpc_calls"]
    arb = [c for c in calls if c[0] in ("eth_call", "eth_estimateGas") and c[1][0].get("data", "").startswith("0x5e24f239")]
    assert [c[0] for c in arb].count("eth_estimateGas") == 1 and [c[0] for c in arb].count("eth_call") == 3  # N, informational, gate
    assert "fast_path" not in golden["live"]["summary"]


# ---------------------------------------------------------------------------
# read calls: order and count
# ---------------------------------------------------------------------------
def test_refuse_first_order_reads_head_gasprice_gate_then_the_submitters_head_and_nonce(env):
    r = fp_runner(env, "refuse")
    r.startup()
    before = len(r.node.calls)
    calls0 = r.budget.calls
    r.process_order(lag_order(n=L2_HEAD))
    assert seq_after(r.node, before) == [
        ("eth_blockNumber", None), ("eth_gasPrice", None),
        ("eth_call", hex(L2_HEAD)),  # the ONE gate, pinned to the highest head seen
        ("eth_blockNumber", None), ("eth_getTransactionCount", None),  # the submitter's own reads
    ]
    assert r.budget.calls - calls0 == 5 and r.m.refused_at_send_raw == 1
    assert "eth_estimateGas" not in r.node.methods() and len(exec_calls(r.node)) == 1


def test_a_second_order_reads_no_head_and_no_gas_price_when_the_head_is_already_past_n_and_the_gas_price_is_cached(env):
    r = fp_runner(env, "refuse")
    r.startup()
    r.process_order(lag_order(n=L2_HEAD, idx=1))
    before = len(r.node.calls)
    env.clock.advance(0.5)  # inside the 2 s gas-price cache
    r.process_order(lag_order(n=L2_HEAD, idx=2, plan={"amountIn": 24_000_000}, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert seq_after(r.node, before) == [
        ("eth_call", hex(L2_HEAD)), ("eth_blockNumber", None), ("eth_getTransactionCount", None),  # 3 reads
    ]
    assert r.m.refused_at_send_raw == 2
    fp = r.summary()["fast_path"]
    assert fp["orders"] == 2 and fp["reads_per_order"]["min"] == 3.0 and fp["reads_per_order"]["max"] == 5.0
    assert fp["reads_per_order_histogram"] == {"3": 1, "5": 1}


def test_gas_price_is_read_at_most_once_per_two_seconds(env):
    r = fp_runner(env, "refuse")
    r.startup()
    for i, dt in enumerate((0.0, 1.0, 0.5, 0.6)):  # t = 0, 1, 1.5, 2.1 (relative to the first read)
        env.clock.advance(dt)
        r.process_order(lag_order(n=L2_HEAD, idx=i + 1, plan={"amountIn": 25_000_000 + i}, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.node.methods().count("eth_gasPrice") == 2  # t=0 and t=2.1 (past the TTL)


def test_the_head_is_polled_only_while_it_is_below_n(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD, L2_HEAD + 1, N0]  # trails N by 3, catches up on the 2nd poll
    r = fp_runner(env, "refuse", node)
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=N0))
    assert seq_after(node, before) == [
        ("eth_blockNumber", None), ("eth_gasPrice", None),
        ("eth_blockNumber", None), ("eth_blockNumber", None),  # two polls (75 ms apart) until the head reaches N
        ("eth_call", hex(N0)),  # the gate: pinned to the highest head seen (== N here)
        ("eth_blockNumber", None), ("eth_getTransactionCount", None),
    ]
    assert r.m.refused_at_send_raw == 1


def test_no_head_read_at_all_when_the_highest_head_seen_is_already_at_or_above_n(env):
    r = fp_runner(env, "refuse")
    r.startup()
    r._note_head(N0 + 10)  # (e.g. from an earlier order's submitter read)
    before = len(r.node.calls)
    r.process_order(lag_order(n=N0))
    assert seq_after(r.node, before)[0] == ("eth_gasPrice", None)
    assert ("eth_blockNumber", None) not in seq_after(r.node, before)[:2]
    gate = exec_calls(r.node)[-1]
    assert gate["params"][1] == hex(N0 + 10)


def test_live_order_reads_balance_head_gasprice_gate_head_nonce_and_never_n_or_estimate(env):
    r, node, send = live_fp(env), None, None
    node, send = r.node, r.send
    r.startup()
    before = len(node.calls)
    calls0 = r.budget.calls
    r.process_order(lag_order(n=L2_HEAD))
    seq = seq_after(node, before)
    assert seq[:7] == [
        ("eth_blockNumber", None), ("eth_gasPrice", None), ("eth_getBalance", None),
        ("eth_call", hex(L2_HEAD)), ("eth_blockNumber", None), ("eth_getTransactionCount", None),
        ("eth_getTransactionReceipt", None),  # sent; the receipt wait starts (not a pre-send read)
    ]
    assert r.m.sent == 1 and len(send.payloads) == 1
    assert "eth_estimateGas" not in node.methods() and len(exec_calls(node)) == 1
    fp = r.summary()["fast_path"]
    assert fp["reads_per_order"]["n"] == 1 and fp["reads_per_order"]["max"] == 6.0  # receipt polling is not counted
    assert r.budget.calls - calls0 >= 7


def test_the_fast_path_never_calls_on_n_and_never_on_latest_even_when_n_is_below_the_head(env):
    node = FakeNode()
    node.block = L2_HEAD + 8
    r = fp_runner(env, "refuse", node)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    tags = [c["params"][1] for c in exec_calls(node)]
    assert tags == [hex(L2_HEAD + 8)]  # one call, at the highest head seen: neither N nor "latest"


def test_the_rpc_budget_per_order_is_the_fast_one(env):
    assert lr.CALLS_PER_ORDER_FAST == {"refuse": 5, "live": 6}
    r = fp_runner(env, "refuse")
    assert r._calls_needed() == 5
    r2 = env.runner("refuse", FakeNode(), send=FakeSend(), out_dir=env.tmp / "o2")
    assert r2._calls_needed() == lr.CALLS_PER_ORDER["refuse"] + 1  # unchanged without the flag


# ---------------------------------------------------------------------------
# the gate is the only decision: a failed gate never sends
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("err,cls", [
    (REV("INSUFFICIENT_QUOTE_FOR_REPAY"), lr.REVERT_NO_EDGE), (REV("INSUFFICIENT_PROFIT"), lr.REVERT_MIN_PROFIT),
    (REV("BLOCK_TOO_HIGH"), lr.REVERT_MAX_BLOCK), (REV("EXPIRED"), lr.REVERT_DEADLINE), (REV("whatever"), lr.REVERT_OTHER),
])
def test_a_failed_gate_sends_nothing_reserves_nothing_and_reads_nothing_more_in_live(env, err, cls):
    node = FakeNode(estimate=600_000)
    node.call_error = err
    r = live_fp(env, node)
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD))
    assert r.send.payloads == [] and r.m.sent == 0 and r.m.would_send == 0 and r.m.skipped_dead_at_latest == 1
    assert outcomes(r)[-1]["outcome"] == "skipped_dead_at_latest" and outcomes(r)[-1]["cls"] == cls
    assert "eth_getTransactionCount" not in [c["method"] for c in node.calls[before:]]  # the submitter was never reached
    assert r.governor.state.pending_orders == {} and r.governor.state.orders_total == 0 and r.ledger.in_flight() == []
    assert r.m.latest_gate_classes[cls] == 1 and r.summary()["fast_path"]["gate_ok"] == 0
    assert r.summary()["fast_path"]["submitted"] == 0 and r.exit_code == lr.EXIT_OK


def test_a_failed_gate_sends_nothing_in_refuse_either(env):
    node = FakeNode()
    node.call_error = REV("INSUFFICIENT_QUOTE_FOR_REPAY")
    r = fp_runner(env, "refuse", node)
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.refused_at_send_raw == 0 and r.m.skipped_dead_at_latest == 1 and r.send.payloads == []
    assert r.submitter.in_flight is None and "eth_getTransactionCount" not in [c["method"] for c in node.calls[before:]]


def test_a_gate_that_cannot_be_called_is_not_a_go(env):
    node = FakeNode(estimate=600_000)
    node.call_transport_error = "ConnectionError"
    r = live_fp(env, node)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.send.payloads == [] and r.m.sent == 0 and outcomes(r)[-1]["outcome"] == "skipped_dead_at_latest"
    assert outcomes(r)[-1]["cls"] == lr.RPC_ERROR and r.ledger.in_flight() == []


@pytest.mark.parametrize("message", ["header not found", "unknown block"])
def test_a_gate_whose_head_block_stays_unavailable_skips_the_order_fail_closed(env, message):
    node = FakeNode(estimate=600_000)
    node.call_error = {"code": -32000, "message": message}
    r = live_fp(env, node)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.send.payloads == [] and r.m.skipped_gate_head_unavailable == 1 and r.m.header_not_found_retries == 1
    assert outcomes(r)[-1]["outcome"] == "skipped_gate_head_unavailable" and r.ledger.in_flight() == []
    assert len(exec_calls(node)) == 2  # one retry, then fail closed


def test_the_gate_is_pinned_to_the_highest_head_seen_not_to_a_lower_later_answer(env):
    node = FakeNode()
    node.block_seq = [L2_HEAD + 5, L2_HEAD + 2]  # the 2nd answer (the submitter's read) is LOWER
    r = fp_runner(env, "refuse", node)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert [c["params"][1] for c in exec_calls(node)] == [hex(L2_HEAD + 5)]
    assert r._max_head == L2_HEAD + 5


def test_the_signing_plan_is_built_from_max_of_n_and_the_highest_head_seen(env):
    node = FakeNode(estimate=600_000)
    node.block = L2_HEAD + 7
    r = live_fp(env, node)
    seen = capture_submit(r)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert len(seen) == 1
    slack = r.plan_cfg.slack_blocks
    assert seen[0]["gov_order"].target_block == L2_HEAD + 7 + slack  # base = max(N, head) = head
    assert seen[0]["current_block"] == L2_HEAD + 7
    # a head that trails N: the wait brings it to N, the plan base is then N (>= every head seen)
    node2 = FakeNode(estimate=600_000)
    node2.block_seq = [L2_HEAD, L2_HEAD + 1, N0]
    r2 = live_fp(env, node2, out_dir=env.tmp / "o2", state_dir=env.tmp / "st2")
    seen2 = capture_submit(r2)
    r2.startup()
    r2.process_order(lag_order(n=N0, idx=5))
    assert len(seen2) == 1 and seen2[0]["gov_order"].target_block == N0 + slack and seen2[0]["current_block"] == N0


def test_the_governor_runs_before_anything_is_simulated_and_a_refusal_means_no_gate_call(env):
    env.limits.write_text(LIMITS_TOML.replace("max_gas_wei_per_day = 10000000000000000", "max_gas_wei_per_day = 1"))
    r = live_fp(env)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert r.m.rej_governor["max_gas_per_day"] == 1 and outcomes(r)[-1]["outcome"] == "rejected_governor"
    assert exec_calls(r.node) == [] and r.send.payloads == []


def test_a_window_margin_that_is_gone_when_the_gate_returns_skips_the_order_before_the_submitter(env):
    node = FakeNode(estimate=600_000)

    def slow_gate(tx, blk):
        env.clock.advance(2.0)  # the gate answered 2 s late: 3 s deadline slack - 2 s = 1 s < the 1.5 s minimum
        return None

    node.call_hook = slow_gate
    r = live_fp(env, node)
    r.startup()
    before = len(node.calls)
    r.process_order(lag_order(n=L2_HEAD))
    j = outcomes(r)[-1]
    assert j["outcome"] == "skipped_window_margin" and "stage" not in j  # the runner's own check, not the pre-charge guard
    assert r.send.payloads == [] and r.m.sent == 0 and r.m.skipped_window_margin == 1
    assert "eth_getTransactionCount" not in [c["method"] for c in node.calls[before:]]
    assert r.governor.state.pending_orders == {} and r.ledger.in_flight() == []


# ---------------------------------------------------------------------------
# gas_limit is a FIXED value
# ---------------------------------------------------------------------------
def test_gas_limit_is_ceil_of_gas_limit_est_times_the_multiplier_and_the_estimate_is_never_asked(env):
    node = FakeNode(estimate=123_456)  # irrelevant: eth_estimateGas must not even be called
    r = live_fp(env, node, gas_limit_est=700_001)
    seen = capture_submit(r)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    expected = math.ceil(700_001 * lr.DEFAULT_GAS_LIMIT_MULTIPLIER)
    assert expected == 910_002 != int(700_001 * 1.3)  # a non-integer product: ceil, not floor
    assert seen[0]["gas_limit"] == expected and r.fast_path
    raw = bytes.fromhex(r.send.payloads[0]["params"][0][2:])
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes

    assert TypedTransaction.from_bytes(HexBytes(raw)).as_dict()["gas"] == expected
    assert "eth_estimateGas" not in node.methods()
    assert r.summary()["fast_path"]["gas_limit_fixed"] == expected


def test_the_multiplier_is_honoured(env):
    r = live_fp(env, gas_limit_multiplier=1.7)
    seen = capture_submit(r)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert seen[0]["gas_limit"] == math.ceil(EST * 1.7)


def test_in_flight_worst_case_and_the_governor_both_use_the_fixed_gas_limit(env):
    r = live_fp(env)
    reg: List[Dict[str, Any]] = []
    orig = r.ledger.register_order

    def register(oid, **kw):
        reg.append(kw)
        return orig(oid, **kw)

    r.ledger.register_order = register
    r.startup()
    gov_seen: List[Any] = []
    og = r.governor.evaluate

    def evaluate(order, oid, **kw):
        gov_seen.append(order)
        return og(order, oid, **kw)

    r.governor.evaluate = evaluate
    r.process_order(lag_order(n=L2_HEAD))
    fixed = math.ceil(EST * lr.DEFAULT_GAS_LIMIT_MULTIPLIER)
    assert reg[0]["gas_wei_estimate"] == fixed * MAX_FEE
    assert gov_seen[0].gas_estimate_units == fixed and gov_seen[0].gas_price_wei == MAX_FEE
    assert gov_seen[0].gas_cost_usd == pytest.approx(fixed * MAX_FEE / 1e18 * 2700.0)
    assert reg[0]["worst_loss_usd"] == pytest.approx(fixed * MAX_FEE / 1e18 * 2700.0)


def test_max_gas_wei_per_trade_is_checked_against_the_fixed_limit_not_the_plan_estimate(env):
    est_wei, fixed_wei = EST * MAX_FEE, math.ceil(EST * 1.3) * MAX_FEE
    cap = (est_wei + fixed_wei) // 2  # the plan estimate fits, the fixed gas limit does not
    env.limits.write_text(LIMITS_TOML.replace("max_gas_wei_per_trade = 2000000000000000", f"max_gas_wei_per_trade = {cap}"))
    r = live_fp(env)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    j = outcomes(r)[-1]
    assert j["outcome"] == "rejected_governor" and "max_gas_per_trade" in j["failed"]
    assert exec_calls(r.node) == [] and r.send.payloads == []
    # ... whereas the normal path (flag off) lets the same order through the Governor (it sees the plan estimate only)
    env2 = Env(env.tmp / "n", mp=env.mp) if (env.tmp / "n").mkdir() is None else None
    env2.limits.write_text(env.limits.read_text())
    node = FakeNode(estimate=600_000)
    node.auto_receipt = True
    r2 = env2.runner("live", node, send=FakeSend(node), max_rpc_calls=500)
    r2.startup()
    r2.process_order(lag_order(n=L2_HEAD))
    assert r2.m.sent == 1


def test_a_fixed_gas_limit_above_the_signers_hard_cap_is_refused_by_the_signer_and_nothing_stays_reserved(env):
    r = live_fp(env, gas_limit_est=2_500_000)  # x1.3 = 3.25 M > the signer's 3 M limit
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert math.ceil(2_500_000 * 1.3) > r.signer.max_gas_limit
    assert r.send.payloads == [] and r.m.sent == 0
    assert outcomes(r)[-1]["outcome"] in ("sign_refused", "rejected_plan", "rejected_governor")
    assert r.governor.state.pending_orders == {} and r.ledger.in_flight() == []


def test_the_fast_path_never_signs_a_gas_limit_other_than_the_fixed_one_even_if_the_node_would_estimate_more(env):
    node = FakeNode(estimate=2_000_000)  # the normal path would refuse (estimate above the plan assumption); the fast path never asks
    r = live_fp(env, node)
    seen = capture_submit(r)
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    assert seen[0]["gas_limit"] == math.ceil(EST * 1.3) and r.m.sent == 1


# ---------------------------------------------------------------------------
# safety nets that stay in place
# ---------------------------------------------------------------------------
def test_the_four_keys_still_gate_a_live_fast_order(env):
    r = live_fp(env)
    env.mp.delenv("RH_LIVE_ARMED", raising=False)
    with pytest.raises(lr.StartupCheckFailed):
        r.startup()
    assert r.send.payloads == []


def test_the_kill_file_still_stops_the_fast_path(env):
    r = live_fp(env)
    r.startup()
    env.kill_file.write_text("stop")
    r.process_order(lag_order(n=L2_HEAD))
    assert r.send.payloads == [] and r.stop_reason == "kill_file_present" and exec_calls(r.node) == []


def test_the_submitters_nonce_check_still_runs_and_a_mismatch_still_halts(env):
    node = FakeNode(estimate=600_000)
    r = live_fp(env, node)
    r.startup()
    node.pending_nonce = 99
    r.process_order(lag_order(n=L2_HEAD))
    assert r.send.payloads == [] and r.m.sent == 0 and r.submitter.halted == "nonce_mismatch" and r.exit_code == lr.EXIT_FAULT


def test_the_pre_charge_margin_guard_still_fires_in_the_fast_path(env):
    node = FakeNode(estimate=600_000)
    r = live_fp(env, node)
    r.startup()
    orig = node.post

    def post(p):
        if p["method"] == "eth_getTransactionCount":
            env.clock.advance(2.0)  # the submitter's reads take long: the deadline margin is gone right before the charge
        return orig(p)

    node.post = post
    r.process_order(lag_order(n=L2_HEAD))
    j = outcomes(r)[-1]
    assert j["outcome"] == "skipped_window_margin" and j["stage"] == "before_charge" and r.send.payloads == []
    assert r.governor.state.pending_orders == {} and r.ledger.in_flight() == []


def test_a_429_in_the_fast_path_before_the_charge_skips_the_order_for_free(env):
    fast = FakeNode()
    fast.clock = env.clock
    send = FakeSend(fast)
    r = env.runner("refuse", FakeNode(), send=send, fast_transport=fast, live_fast_path=True,
                   env={"FAST_RH_URL": FAST_URL}, fast_read_endpoint_env="FAST_RH_URL")
    r.startup()
    env.clock.advance(1.5)
    orig = fast.post
    fast.post = lambda p: TransportResult(429, None, None) if p["method"] == "eth_call" else orig(p)
    r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.m.skipped_fast_rate_limited == 1 and send.payloads == [] and r.submitter.in_flight is None


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
def test_summary_reports_fast_path_counts_read_distribution_and_observe_to_sign(env):
    r = fp_runner(env, "refuse")
    r.startup()
    r.process_order(lag_order(n=L2_HEAD, idx=1))
    r.process_order(lag_order(n=L2_HEAD, idx=2, plan={"amountIn": 24_000_000}))
    r.node.call_error = REV("INSUFFICIENT_QUOTE_FOR_REPAY")
    r.process_order(lag_order(n=L2_HEAD, idx=3, plan={"amountIn": 23_000_000}))
    r.write_summary()
    fp = summary(r)["fast_path"]
    assert fp["requested"] is True and fp["enabled"] is True
    assert fp["orders"] == 3 and fp["gate_ok"] == 2 and fp["submitted"] == 2
    d = fp["reads_per_order"]
    assert d["n"] == 3 and d["min"] is not None and d["max"] is not None and d["p50"] is not None and d["p90"] is not None
    assert sum(fp["reads_per_order_histogram"].values()) == 3
    o = fp["observe_to_sign_ms"]
    assert o["n"] == 2 and o["p50"] is not None and o["max"] is not None  # the two orders that reached the signer
    assert fp["gas_limit_fixed"] == math.ceil(EST * 1.3)
    assert summary(r)["latency_ms"]["observe_to_sign"]["n"] == 2  # the existing block is unchanged


def test_summary_without_the_flag_has_an_empty_fast_path_block(env):
    node = FakeNode()
    r = env.runner("refuse", node, send=FakeSend(node))
    r.startup()
    r.process_order(lag_order(n=L2_HEAD))
    fp = r.summary()["fast_path"]
    assert fp["requested"] is False and fp["enabled"] is False and fp["orders"] == 0 and fp["gas_limit_fixed"] is None
    assert fp["reads_per_order"]["n"] == 0 and fp["observe_to_sign_ms"]["n"] == 0


# ---------------------------------------------------------------------------
# rate limiter: token bucket (capacity 6) with the flag; unchanged sliding window without it
# ---------------------------------------------------------------------------
class CountNode:
    def __init__(self):
        self.n = 0

    def post(self, payload):
        self.n += 1
        return TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": "0x1"}, None)


def bucket(max_rps=15.0, burst=6):
    clock = SimClock(mono=100.0, epoch=1_800_000_000.0)
    return fr.RateLimitedTransport(CountNode(), max_rps, clock, burst=burst), clock


def test_burst_constant_is_six():
    assert fr.FAST_PATH_BURST == 6


def test_the_bucket_lets_six_calls_through_back_to_back_then_paces_at_max_rps():
    lim, clock = bucket(15.0, 6)
    t0 = clock.monotonic()
    for _ in range(6):
        lim.post({"method": "eth_blockNumber"})
    assert clock.monotonic() == t0 and lim.slot_waits == 0  # the burst costs no waiting at all
    lim.post({"method": "eth_blockNumber"})
    assert clock.monotonic() - t0 == pytest.approx(1 / 15.0, abs=1e-6) and lim.slot_waits >= 1
    for _ in range(14):
        lim.post({"method": "eth_blockNumber"})
    assert clock.monotonic() - t0 == pytest.approx(15 / 15.0, abs=1e-3)  # 21 calls: 6 free + 15 at 15 RPS


def test_the_bucket_capacity_caps_the_burst_after_a_long_idle_time():
    lim, clock = bucket(15.0, 6)
    for _ in range(6):
        lim.post({})
    clock.advance(60.0)  # a long pause refills only up to the capacity
    t0 = clock.monotonic()
    for _ in range(6):
        lim.post({})
    assert clock.monotonic() == t0
    lim.post({})
    assert clock.monotonic() > t0  # the 7th waits


def test_the_bucket_refills_gradually():
    lim, clock = bucket(10.0, 6)
    for _ in range(6):
        lim.post({})
    clock.advance(0.3)  # 3 tokens
    t0 = clock.monotonic()
    for _ in range(3):
        lim.post({})
    assert clock.monotonic() == t0
    lim.post({})
    assert clock.monotonic() > t0


def test_the_bucket_still_backs_off_on_429_and_refuses_an_impatient_call():
    lim, clock = bucket(15.0, 6)
    inner = lim.inner
    inner.post = lambda p: TransportResult(429, None, None)
    lim.patient = False
    with pytest.raises(fr.FastRateLimited):
        lim.post({})
    with pytest.raises(fr.FastRateLimited):
        lim.post({})  # still inside the back-off
    assert lim.http_429 == 1 and lim.refused == 2


def test_a_bad_burst_is_refused():
    for bad in (0, -1, 1.5, True, 1001, "6"):
        with pytest.raises(ValueError):
            fr.RateLimitedTransport(CountNode(), 8.0, SimClock(mono=1.0, epoch=1.0), burst=bad)


def test_without_a_burst_the_limiter_is_the_old_sliding_window():
    clock = SimClock(mono=100.0, epoch=1_800_000_000.0)
    lim = fr.RateLimitedTransport(CountNode(), 8.0, clock)
    assert lim.burst is None
    t0 = clock.monotonic()
    for _ in range(8):
        lim.post({})
    assert clock.monotonic() == t0
    lim.post({})
    assert clock.monotonic() - t0 == pytest.approx(1.0, abs=1e-6)  # the 9th call waits for the window


def test_the_runner_wires_the_bucket_only_with_the_fast_path(env):
    kw = dict(fast_read_endpoint_env="FAST_RH_URL", env={"FAST_RH_URL": FAST_URL})
    fast = FakeNode()
    r_on = env.runner("refuse", FakeNode(), send=FakeSend(), fast_transport=fast, live_fast_path=True, fast_read_max_rps=15, **kw)
    assert r_on.fast_limiter.burst == 6 and r_on.fast_limiter.max_rps == 15
    r_off = env.runner("refuse", FakeNode(), send=FakeSend(), fast_transport=fast, out_dir=env.tmp / "o2", **kw)
    assert r_off.fast_limiter.burst is None
    r_sim = env.runner("simulate", FakeNode(), fast_transport=fast, live_fast_path=True, out_dir=env.tmp / "o3", **kw)
    assert r_sim.fast_limiter.burst is None  # the flag does nothing in simulate mode, not even on the limiter


def test_a_fast_order_through_the_fast_endpoint_needs_no_waiting_with_15_rps(env):
    fast = FakeNode()
    fast.clock = env.clock
    send = FakeSend(fast)
    r = env.runner("refuse", FakeNode(), send=send, fast_transport=fast, live_fast_path=True, fast_read_max_rps=15,
                   env={"FAST_RH_URL": FAST_URL}, fast_read_endpoint_env="FAST_RH_URL")
    r.startup()
    env.clock.advance(1.0)  # the startup burst has refilled the bucket
    w0, t0 = r.fast_limiter.slot_waits, env.clock.monotonic()
    r.process_order(lag_order(n=L2_HEAD, detected_at_utc=env.clock.utc_epoch() - 0.1))
    assert r.m.refused_at_send_raw == 1 and r.fast_limiter.slot_waits == w0 and env.clock.monotonic() == t0
    assert r.fast_limiter.burst == 6


# ---------------------------------------------------------------------------
# RUNBOOK
# ---------------------------------------------------------------------------
def test_the_runbook_documents_the_flag_the_window_parameters_and_the_users_approval():
    text = (Path(__file__).resolve().parent / "RUNBOOK_MICROLIVE_CN.md").read_text()
    assert "--live-fast-path --fast-read-max-rps 15" in text
    assert "live-fast-path 由用户于 10/2 明确批准" in text
