#!/usr/bin/env python3
"""tools/live/test_guard_gate.py -- Tests for execution-side speed-up features:
F1: --v2-guard-replaces-gate {off, on}
F2: --submitter-head-source {rpc, provider}
F3: --gas-price-cache {sync, background}
"""
from __future__ import annotations

import ast
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest
from eth_account.typed_transactions import TypedTransaction
from eth_utils import keccak
from hexbytes import HexBytes

from tools.live import live_runner as lr
from tools.live.arbplan import (
    EXECUTE_ARB_SELECTOR,
    EXECUTE_ARB_GUARDED_SELECTOR,
    LegSpec,
    PoolGuard,
    encode_execute_arb_guarded,
)
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.build_pins import load_build_pins
from tools.live.live_runner import ConfigError, PreChargeSkip, SimOutcome, LiveRunner
from tools.live.live_submitter import SubmitterHalted, TransportResult, RpcError
from tools.live.test_live_runner import read_jsonl, summary
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, POOL_A, POOL_B, make_order,
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


class GuardGateFakeNode(FakeNode):
    """FakeNode extended with handlers for kind1 (getReserves), kind2 (slot0), and kind3 (extsload)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.v2_reserves: Dict[str, Tuple[int, int]] = {}  # pool -> (res0, res1)
        self.v3_slot0: Dict[str, int] = {}  # pool -> sqrtPriceX96
        self.v4_extsload: Dict[str, int] = {}  # slot_hex -> value
        self.pool_call_counts: Dict[str, int] = {}
        self.short_data_pools: set = set()
        self.failing_pools: set = set()

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        m, params = payload["method"], payload.get("params") or []
        if m == "eth_call":
            tx = params[0]
            to = tx.get("to", "").lower()
            data = tx.get("data", "")
            self.pool_call_counts[data[:10]] = self.pool_call_counts.get(data[:10], 0) + 1

            if to in self.failing_pools:
                return self._err(payload, {"code": -32000, "message": "pool call failed"})

            # kind 1: getReserves() -> 0x0902f1ac
            if data[:10] == "0x0902f1ac":
                if to in self.short_data_pools:
                    return self._ok(payload, "0x1234")
                res = self.v2_reserves.get(to, (10**18, 2 * 10**18))
                r0_b = res[0].to_bytes(32, "big")
                r1_b = res[1].to_bytes(32, "big")
                ts_b = (12345).to_bytes(32, "big")
                return self._ok(payload, "0x" + (r0_b + r1_b + ts_b).hex())

            # kind 2: slot0() -> 0x3850c7bd
            if data[:10] == "0x3850c7bd":
                if to in self.short_data_pools:
                    return self._ok(payload, "0x12")
                val = self.v3_slot0.get(to, 10**18)
                val_b = (val & ((1 << 160) - 1)).to_bytes(32, "big")
                return self._ok(payload, "0x" + val_b.hex())

            # kind 3: extsload(bytes32) -> 0x1e2eaeaf
            if data[:10] == "0x1e2eaeaf":
                if to in self.short_data_pools:
                    return self._ok(payload, "0x")
                slot = data[10:]
                val = self.v4_extsload.get(slot.lower(), 10**18)
                val_b = (val & ((1 << 160) - 1)).to_bytes(32, "big")
                return self._ok(payload, "0x" + val_b.hex())

        return super().post(payload)


def _make_v2_order(guards: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    if guards is None:
        guards = [
            {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
            {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
        ]
    return make_order(idx=1, guard_observed=guards)


# ==============================================================================
# F1: --v2-guard-replaces-gate Tests
# ==============================================================================

def test_f1_config_validation(env, tmp_path):
    """v1 + v2_guard_replaces_gate -> ConfigError.
    live_fast_path=False + v2_guard_replaces_gate -> ConfigError."""
    pins = load_build_pins(version="v1")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    # 1. executor_version v1 + v2_guard_replaces_gate=True -> ConfigError
    with pytest.raises(ConfigError, match="requires --executor-version v2"):
        env.runner("live", node, send=send, executor_version="v1", live_fast_path=True, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_v1")

    # 2. executor_version v2 + fast_path=False + v2_guard_replaces_gate=True -> ConfigError
    pins_v2 = load_build_pins(version="v2")
    node_v2 = FakeNode(estimate=600_000, runtime_code=pins_v2.runtime)
    with pytest.raises(ConfigError, match="requires live_fast_path"):
        env.runner("live", node_v2, send=send, executor_version="v2", live_fast_path=False, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_nofp")


def test_f1_switch_off_gate_decides_send(env, tmp_path):
    """When v2_guard_replaces_gate is off (default), non-OK gate rejects the order."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.call_error = {"code": 3, "message": "execution reverted"}
    send = FakeSend(node)

    r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=False,
                   state_dir=tmp_path / "st_off")
    try:
        env.write_orders(_make_v2_order())
        r.startup()
        r.process_order(_make_v2_order())

        assert r.m.sent == 0
        assert r.m.skipped_dead_at_latest == 1
        assert len(send.payloads) == 0
    finally:
        r.finish()


def test_f1_live_mode_skips_gate_eth_call_and_submits(env, tmp_path):
    """In live mode with v2_guard_replaces_gate=True:
    1. Zero eth_call to the final gate (sim_calldata).
    2. Zero pool guard staticcalls executed in live mode.
    3. Order is submitted to send.
    4. simulate.jsonl records GATE_SKIPPED_V2_GUARD with None sim fields.
    5. Counter v2_gate_skipped is incremented."""
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.auto_receipt = True
    node.receipt_profit = 300_000
    send = FakeSend(node)

    r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_live")
    try:
        env.write_orders(_make_v2_order())
        r.startup()

        # Clear calls from startup
        calls_before = len(node.calls)
        r.process_order(_make_v2_order())

        # Verify no gate eth_call to the executor
        exec_calls = [
            c for c in node.calls[calls_before:]
            if c["method"] == "eth_call"
            and c["params"][0].get("to", "").lower() == node.executor.lower()
            and c["params"][0].get("data", "").startswith(EXECUTE_ARB_SELECTOR)
        ]
        assert len(exec_calls) == 0, f"Expected 0 gate eth_calls, got {len(exec_calls)}"

        # Verify no pool state staticcalls were made in live mode
        assert node.pool_call_counts.get("0x0902f1ac", 0) == 0
        assert node.pool_call_counts.get("0x3850c7bd", 0) == 0
        assert node.pool_call_counts.get("0x1e2eaeaf", 0) == 0

        assert r.m.sent == 1
        assert r.m.v2_gate_skipped == 1
        assert len(send.payloads) == 1

        # Check simulate.jsonl
        sim_records = read_jsonl(r.out_dir / "simulate.jsonl")
        assert len(sim_records) >= 1
        rec = sim_records[-1]
        assert rec["class"] == "GATE_SKIPPED_V2_GUARD"
        assert rec["reason"] == "gate skipped (v2 guard replaces gate)"
        assert rec["sim_block"] is None
        assert rec["sim_at_latest"] is None
        assert rec["gas_estimate"] is None
    finally:
        r.finish()


def test_f1_missing_guard_calldata_rejects_without_skipping_gate(env, tmp_path):
    """If pr.sim_calldata is missing or pr.calldata == pr.sim_calldata,
    v2_guard_replaces_gate does NOT skip gate and rejects with v2_guard_calldata_missing."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_miss")
    try:
        r.startup()

        # Monkeypatch _build_plan to return a plan without guarded calldata difference
        orig_build = r._build_plan
        def fake_build(*args, **kwargs):
            pr = orig_build(*args, **kwargs)
            # make calldata identical to sim_calldata
            pr.calldata = pr.sim_calldata
            return pr
        r._build_plan = fake_build

        r.process_order(_make_v2_order())

        assert r.m.sent == 0
        assert r.m.v2_gate_skipped == 0
        assert r.m.rej_plan["v2_guard_calldata_missing"] == 1
        assert len(send.payloads) == 0
    finally:
        r.finish()


def test_f1_refuse_mode_decision_identical_and_evaluates_guards(env, tmp_path):
    """In refuse mode with v2_guard_replaces_gate=True:
    1. Sending decision is identical to live (does not reject even if gate is dead/reverting).
    2. Runs gate eth_call for measurement on sim_calldata.
    3. Evaluates all 3 kinds of guards against pinned block.
    4. Records 2x2 shadow table counters and writes guard_eval to simulate.jsonl."""
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    # Configure gate call to revert
    node.call_error = {"code": 3, "message": "execution reverted"}

    # Setup pool states:
    # kind 2 (V3)
    node.v3_slot0[POOL_A.lower()] = 10**18  # within [10**18, 10**18] -> pass
    node.v3_slot0[POOL_B.lower()] = 2 * 10**18  # within [2*10**18, 2*10**18] -> pass

    send = FakeSend(node)
    r = env.runner("refuse", node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_refuse")
    try:
        env.write_orders(_make_v2_order())
        r.startup()
        r.process_order(_make_v2_order())

        # Decision identical to live: proceeds through margins to _submit, counted as fp_submitted
        assert r.m.fp_submitted == 1
        assert r.m.v2_gate_skipped == 1
        # Gate was evaluated and failed, guards passed -> guard_pass_gate_fail
        assert r.m.v2_shadow_table["guard_pass_gate_fail"] == 1
        assert r.m.v2_shadow_table["guard_pass_gate_ok"] == 0

        # Verify simulate.jsonl wrote extra guard_eval
        sim_records = read_jsonl(r.out_dir / "simulate.jsonl")
        assert len(sim_records) >= 1
        rec = sim_records[-1]
        assert rec["guard_all_pass"] is True
        assert len(rec["guard_eval"]) == 2
        assert rec["guard_eval"][0]["pass"] is True
        assert rec["guard_eval"][0]["observed_now"] == 10**18
    finally:
        r.finish()


from tools.live.governor import USDG_ADDR, WETH_ADDR


def test_f1_guard_eval_kind1_kind2_kind3_and_errors(env, tmp_path):
    """Test kind1, kind2, kind3 evaluation and guard_eval_error on short data."""
    pins = load_build_pins(version="v2")
    node = GuardGateFakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    # Test kind 1 (getReserves which=0 and which=1)
    node.v2_reserves[POOL_A.lower()] = (100, 200)
    # Test kind 2 (slot0)
    node.v3_slot0[POOL_B.lower()] = 300
    # Test kind 3 (extsload)
    from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
    pid = "0x" + "aa" * 32
    slot = bytes(keccak(bytes.fromhex("aa" * 32) + (6).to_bytes(32, "big"))).hex()
    node.v4_extsload[slot.lower()] = 400

    r = env.runner("refuse", node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=True,
                   state_dir=tmp_path / "st_eval")
    try:
        # Construct plan with kind1, kind2, kind3
        from tools.live.arbplan import ArbPlan, PoolGuard
        from tools.live.live_plan import LivePlanResult
        plan = ArbPlan(
            leg_a=LegSpec(kind="v2", pool=POOL_A, fee_bps=30).encode(),
            leg_b=LegSpec(kind="v3", pool=POOL_B).encode(),
            token_quote=USDG_ADDR,
            token_base=WETH_ADDR,
            direction=1,
            amount_in=1000,
            min_profit=1,
            deadline=int(env.clock.utc_epoch() + 100),
            max_block_number=77_000_100,
        )
        guards = [
            PoolGuard(kind=1, target=POOL_A, which=0, lo=100, hi=100),
            PoolGuard(kind=2, target=POOL_B, which=0, lo=300, hi=300),
            PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, which=0, lo=400, hi=400, pool_id=pid),
        ]

        sim_cd = "0x5e24f239" + "00" * 32
        guarded_cd = encode_execute_arb_guarded(plan, guards)
        pr = LivePlanResult(ok=True, plan=plan, calldata=guarded_cd, sim_calldata=sim_cd, min_profit_raw=1)

        # Evaluate against node
        eval_list, all_pass, err = r._eval_v2_guards(pr, 77000050)
        assert not err
        assert all_pass
        assert len(eval_list) == 3
        assert eval_list[0]["pass"] is True and eval_list[0]["observed_now"] == 100
        assert eval_list[1]["pass"] is True and eval_list[1]["observed_now"] == 300
        assert eval_list[2]["pass"] is True and eval_list[2]["observed_now"] == 400

        # Test kind 1 which=1
        guards_w1 = [PoolGuard(kind=1, target=POOL_A, which=1, lo=200, hi=200)]
        guarded_cd_w1 = encode_execute_arb_guarded(plan, guards_w1)
        pr_w1 = LivePlanResult(ok=True, plan=plan, calldata=guarded_cd_w1, sim_calldata=sim_cd, min_profit_raw=1)
        eval_list_w1, all_pass_w1, err_w1 = r._eval_v2_guards(pr_w1, 77000050)
        assert not err_w1 and all_pass_w1
        assert eval_list_w1[0]["observed_now"] == 200

        # Now make POOL_A return short data -> eval_error
        node.short_data_pools.add(POOL_A.lower())
        eval_list_err, all_pass_err, err_flag = r._eval_v2_guards(pr, 77000050)
        assert err_flag is True
        assert all_pass_err is False
    finally:
        r.finish()


# ==============================================================================
# F2: --submitter-head-source Tests
# ==============================================================================

def test_f2_config_validation(env, tmp_path):
    """submitter_head_source='provider' without head_provider -> ConfigError."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    with pytest.raises(ConfigError, match="requires head_provider"):
        env.runner("live", node, send=send, executor_version="v2", submitter_head_source="provider",
                   state_dir=tmp_path / "st_hp_val")


def test_f2_provider_mode_does_not_call_eth_block_number(env, tmp_path):
    """Under submitter_head_source='provider' with head_provider:
    1. Submitter does NOT call eth_blockNumber.
    2. Submitter head counter submitter_head_from_provider increments.
    3. When provider is None, falls back to RPC and increments submitter_head_rpc_fallback."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.auto_receipt = True
    node.receipt_profit = 300_000
    send = FakeSend(node)

    feed_head = 77_000_050
    def my_head_provider():
        return feed_head

    # 1. Successful provider head
    r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True,
                   head_provider=my_head_provider, submitter_head_source="provider", nonce_local=True,
                   state_dir=tmp_path / "st_head_source1")
    try:
        env.write_orders(_make_v2_order())
        r.startup()
        r._note_head(77_000_050, from_provider=False)

        bn_calls_before = sum(1 for c in node.calls if c["method"] == "eth_blockNumber")
        r.process_order(_make_v2_order())

        bn_calls_after = sum(1 for c in node.calls if c["method"] == "eth_blockNumber")
        assert bn_calls_after == bn_calls_before, f"Expected 0 eth_blockNumber calls, got {bn_calls_after - bn_calls_before}"
        assert r.m.submitter_head_from_provider >= 1
    finally:
        r.finish()

    # 2. Provider returns None -> fallback to RPC
    r2 = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True,
                    head_provider=lambda: None, submitter_head_source="provider", nonce_local=True,
                    state_dir=tmp_path / "st_head_source2")
    try:
        env.write_orders(_make_v2_order())
        r2.startup()
        r2._note_head(77_000_050, from_provider=False)
        r2.process_order(_make_v2_order())
        assert r2.m.submitter_head_rpc_fallback >= 1
    finally:
        r2.finish()


def test_f2_pre_charge_skip_identical_to_rpc_mode(env, tmp_path):
    """When margin is depleted, PreChargeSkip in provider mode has identical results to rpc mode."""
    pins = load_build_pins(version="v2")

    def run_pre_charge_scenario(head_source_mode: str, st_dir: Path):
        node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
        send = FakeSend(node)
        r_ref: List[Any] = []

        def provider():
            if r_ref and r_ref[0]._pre_charge is not None and r_ref[0]._pre_charge._limits is not None:
                return 77_000_080  # submitter is reading head right before charge: margin exhausted!
            return 77_000_050

        hp = provider if head_source_mode == "provider" else None
        r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True,
                       head_provider=hp, submitter_head_source=head_source_mode, nonce_local=True,
                       min_block_margin=10, state_dir=st_dir, out_dir=tmp_path / f"out_{head_source_mode}")
        r_ref.append(r)
        try:
            env.write_orders(_make_v2_order())
            r.startup()
            r._note_head(77_000_050, from_provider=False)

            if head_source_mode == "rpc":
                orig_post = node.post
                def intercept_post(payload):
                    if payload.get("method") == "eth_blockNumber" and r._pre_charge is not None and r._pre_charge._limits is not None:
                        return node._ok(payload, hex(77_000_080))
                    return orig_post(payload)
                node.post = intercept_post

            r.process_order(_make_v2_order())
            sub = r.submitter._sub
            return {
                "sent": r.m.sent,
                "spent": sub.spent_upper,
                "halted": sub.halted,
                "in_flight": sub.in_flight,
                "skipped_window_margin": r.m.skipped_window_margin,
                "journal_skipped_window_margin": len([j for j in read_jsonl(r._journal_path) if j.get("outcome") == "skipped_window_margin"]),
            }
        finally:
            r.finish()

    res_provider = run_pre_charge_scenario("provider", tmp_path / "st_p")
    res_rpc = run_pre_charge_scenario("rpc", tmp_path / "st_r")

    assert res_provider["sent"] == 0
    assert res_provider["spent"] == 0
    assert res_provider["halted"] is None
    assert res_provider["in_flight"] is None
    assert res_provider["skipped_window_margin"] == 1
    assert res_provider["journal_skipped_window_margin"] == 1
    assert res_provider == res_rpc


def test_f2_head_source_exception_halts_submitter(env, tmp_path):
    """When head_source raises a non-PreChargeSkip exception, submitter halts with read_error."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    def broken_head_provider():
        raise RuntimeError("simulated RPC network failure")

    r = env.runner("live", node, send=send, executor_version="v2", live_fast_path=True,
                   head_provider=broken_head_provider, submitter_head_source="provider",
                   state_dir=tmp_path / "st_ex_halt")
    try:
        r.startup()

        # Build a valid calldata to pass signer validation
        order = _make_v2_order()
        pr = r._build_plan(order, 77000000, 77000050, 20000000, 2700.0, 1.0)
        valid_calldata = pr.calldata

        # Submitter calls head_source which raises
        def raising_head():
            raise RpcError("head read failed")
        r.submitter._sub.head_source = raising_head

        with pytest.raises(SubmitterHalted, match="read failed"):
            r.submitter._sub.submit(
                valid_calldata,
                order_id="order1",
                nonce=1,
                gas_limit=100_000,
                max_fee_per_gas=1000,
                max_priority_fee_per_gas=100,
                sim_calldata=pr.sim_calldata,
            )
        assert r.submitter._sub.halted == "read_error"
    finally:
        r.finish()


# ==============================================================================
# F3: --gas-price-cache Tests
# ==============================================================================

def test_f3_sync_mode_starts_no_thread(env):
    """Under --gas-price-cache sync (default), no background thread is started."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    send = FakeSend(node)

    r = env.runner("refuse", node, send=send, executor_version="v2", gas_price_cache="sync")
    r.startup()
    assert r._bg_gas_price_cache is None
    r.finish()


def test_f3_background_fresh_cache_zero_sync_rpc(env):
    """Under --gas-price-cache background, fresh cache serves gasPrice with zero sync RPC."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime, gas_price=33_000_000)
    node.clock = env.clock
    send = FakeSend(node)

    cfg = env.cfg("refuse", executor_version="v2", gas_price_cache="background")
    r = LiveRunner(cfg, read_transport=node, send_transport=send, clock=env.clock, gas_price_transport=node)
    r.node = node
    r.startup()
    try:
        assert r._bg_gas_price_cache is not None

        # Track eth_gasPrice calls on chain transport vs background cache
        calls_before = len([c for c in node.calls if c["method"] == "eth_gasPrice"])
        gp = r._gas_price()
        calls_after = len([c for c in node.calls if c["method"] == "eth_gasPrice"])

        assert gp == 33_000_000
        assert calls_after == calls_before  # 0 sync RPC calls
        assert r.m.gas_price_cache_hits >= 1
    finally:
        r.finish()


def test_f3_background_stale_cache_falls_back(env):
    """If cache age >= 2.0s, _gas_price falls back to sync RPC and records fallback."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime, gas_price=44_000_000)
    node.clock = env.clock
    send = FakeSend(node)

    cfg = env.cfg("refuse", executor_version="v2", gas_price_cache="background")
    r = LiveRunner(cfg, read_transport=node, send_transport=send, clock=env.clock, gas_price_transport=node)
    r.node = node
    r.startup()
    try:
        # Artificially age the cache entry
        cache = r._bg_gas_price_cache
        assert cache is not None
        cache._stamp = r.clock.monotonic() - 2.1  # 2.1s old

        calls_before = len([c for c in node.calls if c["method"] == "eth_gasPrice"])
        gp = r._gas_price()
        calls_after = len([c for c in node.calls if c["method"] == "eth_gasPrice"])

        assert gp == 44_000_000
        assert calls_after > calls_before  # fallback sync RPC called
        assert r.m.gas_price_cache_stale_fallbacks >= 1
    finally:
        r.finish()


def test_f3_max_per_hour_rate_limiting(env):
    """Hourly cap on gasPrice refresh stops reads and increments refresh_capped."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime, gas_price=20_000_000)
    node.clock = env.clock
    send = FakeSend(node)

    cfg = env.cfg("refuse", executor_version="v2", gas_price_cache="background", gas_price_refresh_max_per_hour=3)
    r = LiveRunner(cfg, read_transport=node, send_transport=send, clock=env.clock, gas_price_transport=node)
    cache = r._bg_gas_price_cache
    assert cache is not None
    try:
        # First 3 refreshes succeed
        assert cache.refresh() == 20_000_000
        assert cache.refresh() == 20_000_000
        assert cache.refresh() == 20_000_000
        # 4th refresh is capped
        assert cache.refresh() is None
        assert cache.refresh_capped == 1
    finally:
        r.finish()


def test_f3_rejects_non_positive_gas_price(env):
    """Non-positive gasPrice (<= 0) is rejected as invalid and refresh_failed increments."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime, gas_price=0)
    node.clock = env.clock
    send = FakeSend(node)

    cfg = env.cfg("refuse", executor_version="v2", gas_price_cache="background")
    r = LiveRunner(cfg, read_transport=node, send_transport=send, clock=env.clock, gas_price_transport=node)
    cache = r._bg_gas_price_cache
    assert cache is not None
    try:
        res = cache.refresh()
        assert res is None
        assert cache.refresh_failed >= 1
    finally:
        r.finish()


# ===========================================================================================================
# Transplanted from test_guardgate_witnesses.py (findings and mutation killing tests)
# ===========================================================================================================
import os
import random
import sys
from tools.live import _fastpath_golden as G
from tools.live import _live_run_test_support as S
from tools.live import fast_read
from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live.arbplan import ArbPlan, LegSpec, PoolGuard, encode_execute_arb_guarded
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import LivePlanResult
ROOT_TREE = Path(__file__).resolve().parents[2]

from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS  # noqa: E402

GATE_SEL = "0x5e24f239"
SEL_RESERVES, SEL_SLOT0, SEL_EXT = "0x0902f1ac", "0x3850c7bd", "0x1e2eaeaf"
REV = {"code": 3, "message": "execution reverted: INSUFFICIENT_QUOTE_FOR_REPAY"}


# ----------------------------------------------------------------------------------------------------------- fakes / helpers
class GNode(S.FakeNode):
    """FakeNode + pool-state answers (kind 1 getReserves, kind 2 slot0, kind 3 extsload), recording every call incl. its block tag."""

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.reserves: Dict[str, Tuple[int, int]] = {}  # pool -> raw words (may exceed uint112)
        self.slot0: Dict[str, int] = {}  # pool -> first returned word (full 256 bits)
        self.ext: Dict[str, int] = {}  # slot hex (no 0x, lower) -> returned word
        self.pool_err: set = set()
        self.pool_raw: Dict[str, str] = {}  # pool -> raw hex result
        self.pool_calls: List[Tuple[str, str, Any, str]] = []  # (to, selector, block, data)
        self.gate_blocks: List[Any] = []
        self.on_eth_call: Optional[Any] = None

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        if payload["method"] == "eth_call":
            tx, params = payload["params"][0], payload["params"]
            data, to = tx.get("data", ""), tx.get("to", "").lower()
            blk = params[1] if len(params) > 1 else None
            if self.on_eth_call is not None:
                self.on_eth_call(data[:10])
            if data[:10] in (SEL_RESERVES, SEL_SLOT0, SEL_EXT):
                self.calls.append({"method": "eth_call", "params": params})
                self.pool_calls.append((to, data[:10], blk, data))
                if to in self.pool_err:
                    return self._err(payload, {"code": -32000, "message": "pool call failed"})
                if to in self.pool_raw:
                    return self._ok(payload, self.pool_raw[to])
                if data[:10] == SEL_RESERVES:
                    r0, r1 = self.reserves.get(to, (10**18, 2 * 10**18))
                    return self._ok(payload, "0x" + (r0.to_bytes(32, "big") + r1.to_bytes(32, "big") + (12345).to_bytes(32, "big")).hex())
                if data[:10] == SEL_SLOT0:
                    return self._ok(payload, "0x" + self.slot0.get(to, 10**18).to_bytes(32, "big").hex())
                return self._ok(payload, "0x" + self.ext.get(data[10:].lower(), 10**18).to_bytes(32, "big").hex())
            if data[:10] == GATE_SEL:
                self.gate_blocks.append(blk)
        return super().post(payload)

    def gate_calls(self) -> List[Dict[str, Any]]:
        return [c for c in self.calls if c["method"] == "eth_call" and str(c["params"][0].get("data", "")).startswith(GATE_SEL)]

    def n(self, method: str) -> int:
        return sum(1 for c in self.calls if c["method"] == method)


def ncalls(node: Any, method: str) -> int:
    return sum(1 for c in node.calls if c["method"] == method)


def v2leg(pool: str) -> str:
    return "0x" + LegSpec(kind="v2", pool=pool, fee_bps=30).encode().hex()


V3_OBS = [{"pool": S.POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
          {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2}]
MIX_OBS = [{"pool": S.POOL_A, "kind": "v2", "reserve0": 100, "reserve1": 200, "block": 77000000, "log_index": 1},
           {"pool": S.POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2}]


def order(idx: int = 1, *, mix: bool = False, now: float = S.NOW, amount: Optional[int] = None, **over: Any) -> Dict[str, Any]:
    """v2-executor order. mix=True: legA = V2 pair (2 guards: reserve0/1), legB = V3 pool (1 guard) -> 3 guards."""
    plan: Dict[str, Any] = {"legA": v2leg(S.POOL_A), "legB": S.v3_leg(S.POOL_B)} if mix else {}
    if amount is not None:
        plan["amountIn"] = amount
    return G.lag_order(n=S.L2_HEAD, idx=idx, now=now, plan=plan, guard_observed=(MIX_OBS if mix else V3_OBS), **over)


def node_for(mix: bool = False, **k: Any) -> GNode:
    node = GNode(estimate=600_000, **k)
    node.auto_receipt = True
    node.receipt_profit = 300_000
    if mix:
        node.reserves[S.POOL_A.lower()] = (100, 200)
    node.slot0[S.POOL_A.lower()] = 10**18
    node.slot0[S.POOL_B.lower()] = 2 * 10**18
    return node


def mk(runner_env: Any, mode: str, node: Any, *, flag: bool = True, send: Any = None, **over: Any) -> Any:
    send = send if send is not None else S.FakeSend(node)
    r = runner_env.runner(mode, node, send=send, executor_version="v2", live_fast_path=True, v2_guard_replaces_gate=flag, max_rpc_calls=500, **over)
    r.send = send  # type: ignore[attr-defined]
    return r


def outcomes(r: Any) -> List[str]:
    p = r.out_dir / "runner_orders.jsonl"
    return [json.loads(x)["outcome"] for x in p.read_text().splitlines()] if p.exists() else []


def sims(r: Any) -> List[Dict[str, Any]]:
    p = r.out_dir / "simulate.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = S.Env(tmp_path, mp=monkeypatch)
    return e


def guarded_pr(guards: List[PoolGuard]) -> LivePlanResult:
    plan = ArbPlan(leg_a=LegSpec(kind="v2", pool=S.POOL_A, fee_bps=30).encode(), leg_b=LegSpec(kind="v3", pool=S.POOL_B).encode(),
                   token_quote=USDG_ADDR, token_base=WETH_ADDR, direction=1, amount_in=1000, min_profit=1,
                   deadline=int(S.NOW + 100), max_block_number=77_000_100)
    return LivePlanResult(ok=True, plan=plan, calldata=encode_execute_arb_guarded(plan, guards), sim_calldata=GATE_SEL + "00" * 32, min_profit_raw=1)


def rebuild_with_guards(r: Any, make_guards: Any) -> None:
    """Wrap r._build_plan so the guarded calldata carries guards from make_guards(decoded_guards) (the sim calldata is untouched)."""
    orig = r._build_plan

    def build(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        if not pr.ok:
            return pr
        d = decode_execute_arb_guarded_calldata(pr.calldata)
        plan = ArbPlan(leg_a=bytes.fromhex(d["legA"][2:]), leg_b=bytes.fromhex(d["legB"][2:]), token_quote=d["tokenQuote"], token_base=d["tokenBase"],
                       direction=d["direction"], amount_in=d["amountIn"], min_profit=d["minProfit"], deadline=d["deadline"],
                       max_block_number=d["maxBlockNumber"])
        gs = [PoolGuard(kind=g["kind"], target=g["target"], lo=g["lo"], hi=g["hi"], pool_id=g["poolId"], which=g["which"]) for g in d["guards"]]
        pr.calldata = encode_execute_arb_guarded(plan, make_guards(gs))
        return pr

    r._build_plan = build


# ================================================================================================================= findings
def test_finding_F1_live_on_rejects_loose_guards(env):
    """User approval: skip the gate ONLY with exact guards (lo == hi == the quote-time value). A guard [0, 2**255] is no guard at all; the
    runner (and the unchanged signer) accept it, so live+on skips the gate and SENDS. Correct behaviour: the runner refuses before sending."""
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    rebuild_with_guards(r, lambda gs: [PoolGuard(kind=g.kind, target=g.target, lo=0, hi=2**255, pool_id=g.pool_id, which=g.which) for g in gs])
    r.process_order(order(1))
    try:
        assert len(r.send.payloads) == 0, "a loose-guard (lo=0, hi=2**255) tx was signed and broadcast with the final gate skipped"
    finally:
        r.finish()


def test_finding_F1_zero_guards_do_not_count_as_a_skipped_gate(env):
    """Guarded calldata with ZERO guards: the runner's only check is calldata != sim_calldata, so it counts a skipped gate and relies on the
    signer to refuse. Correct behaviour: the runner itself rejects (v2_guard_calldata_missing / plan error) and v2_gate_skipped stays 0."""
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    rebuild_with_guards(r, lambda gs: [])
    r.process_order(order(1))
    try:
        assert r.m.v2_gate_skipped == 0, f"gate counted as skipped with 0 guards (signer later refused: {r.m.rej_other})"
    finally:
        r.finish()


def test_finding_F1_refuse_table_excludes_gate_infrastructure_errors(env):
    """2x2 table, guards pass, the gate eth_call dies on a TRANSPORT error: that is not 'the arb would revert'. It must not land in
    guard_pass_gate_fail (the cell that prices the removed gate)."""
    node = node_for()
    node.call_transport_error = "ConnectionError"
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1))
    try:
        assert r.m.rpc_errors == 1
        assert r.m.v2_shadow_table["guard_pass_gate_fail"] == 0, dict(r.m.v2_shadow_table)
    finally:
        r.finish()


def test_finding_F1_refuse_decision_independent_of_measurement_latency(env):
    """refuse must decide exactly like live. Same slow eth_call (0.6 s each): live+on makes none (sends); refuse+on measures (gate + guards) BEFORE
    the window-margin check, burns the deadline margin and skips (skipped_window_margin) where live would send."""
    results = {}
    for mode in ("refuse", "live"):
        sub = Path(str(env.tmp) + "_" + mode)
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)
        node = node_for()
        node.on_eth_call = lambda sel, e=e: e.clock.sleep(0.6)
        r = mk(e, mode, node)
        r.startup()
        r.process_order(order(1))
        results[mode] = (r.m.fp_submitted, r.m.skipped_window_margin)
        r.finish()
    assert results["refuse"] == results["live"], f"(fp_submitted, skipped_window_margin) refuse={results['refuse']} live={results['live']}"


def test_finding_F1_refuse_gate_rate_limit_does_not_change_decision(env):
    """With the fast read endpoint the limiter is impatient: a rate-limited read skips the whole order (skipped_fast_rate_limited). In refuse+on the
    measurement gate is such a read (FastRateLimited is not caught by _simulate), so refuse skips an order that live+on (no gate read) would send."""
    results = {}
    for mode in ("refuse", "live"):
        sub = Path(str(env.tmp) + "_" + mode)
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)
        fast = node_for()
        fast.clock = e.clock
        orig = fast.post

        def post(p: Dict[str, Any], orig=orig) -> Any:
            if p["method"] == "eth_call" and p["params"][0].get("data", "").startswith(GATE_SEL):
                raise fast_read.FastRateLimited("rate limited (injected on the measurement gate)")
            return orig(p)

        fast.post = post
        url = "https://rh-mainnet-123.core.chainstack.com/SK9f3a7c1d5e8b2046a1c3e5f7091b2d4"  # the fixture's fake endpoint (golden test uses the same string)
        if mode == "live":
            e.mp.setenv("FAST_RH_URL", url)  # live mode reads os.environ itself; the transport behind it is the fake `fast`
        r = mk(e, mode, fast, send=S.FakeSend(fast), fast_transport=fast, fast_read_endpoint_env="FAST_RH_URL",
               **({"env": {"FAST_RH_URL": url}} if mode == "refuse" else {}))
        r.startup()
        r.process_order(order(1))
        results[mode] = (r.m.fp_submitted, r.m.skipped_fast_rate_limited)
        r.finish()
    assert results["refuse"] == results["live"], f"(fp_submitted, skipped_fast_rate_limited) refuse={results['refuse']} live={results['live']}"


def test_finding_F1_calls_needed_covers_refuse_guard_reads(env):
    """The per-order RPC allowance (_calls_needed) is 5 in refuse+fast path, but refuse+on reads 5 + (#guards) = 8 with 3 guards: with exactly
    _calls_needed() left at the start of an order the budget dies inside the order and the SUBMITTER halts (read_error) instead of a clean
    budget stop. Correct behaviour: _calls_needed accounts for the guard reads (or the order is skipped up front)."""
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    r.budget.max_calls = r.budget.calls + r._calls_needed()
    r.process_order(order(1, mix=True))
    try:
        assert r.submitter.halted is None, f"submitter halted={r.submitter.halted} (budget refused {r.budget.refused} calls)"
    finally:
        r.finish()


def _head_fallback_runner(env: Any, src: str, fault: Any) -> Tuple[Any, Any]:
    node = node_for()
    over: Dict[str, Any] = dict(nonce_local=True, head_provider=(lambda: None))  # the feed gives nothing -> the RPC answers
    if src == "provider":
        over["submitter_head_source"] = "provider"
    r = mk(env, "refuse", node, flag=False, **over)
    orig = node.post

    def post(p: Dict[str, Any]) -> Any:
        if p["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
            out = fault()
            if out is not None:
                node.calls.append({"method": "eth_blockNumber", "params": []})
                return out
        return orig(p)

    node.post = post
    r.startup()
    return r, node


def test_finding_F2_fast_rate_limited_in_head_source_is_a_free_skip(env, tmp_path):
    """Old path: FastRateLimited raised by the submitter's head READ propagates out of submit() and _submit() books skipped_fast_rate_limited
    (free, no halt). New path (head_source): `except Exception` turns it into _halt('read_error') + SubmitterHalted -> the runner stops (exit 4)."""
    res = {}
    for src in ("rpc", "provider"):
        sub = tmp_path / src
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)

        def fault() -> Any:
            raise fast_read.FastRateLimited("rate limited (injected)")

        r, _ = _head_fallback_runner(e, src, fault)
        r.process_order(G.lag_order(n=S.L2_HEAD, idx=1, guard_observed=V3_OBS))
        res[src] = (r.submitter.halted, r.m.skipped_fast_rate_limited, r.exit_code)
        r.finish()
    assert res["rpc"] == (None, 1, 0), res
    assert res["provider"] == res["rpc"], f"(halted, skipped_fast_rate_limited, exit_code): rpc={res['rpc']} provider={res['provider']}"


def test_finding_F2_head_source_fallback_keeps_the_read_retries(env, tmp_path):
    """Old path: the submitter's eth_blockNumber read is retried READ_RETRIES(3) times; ONE transient failure is invisible. New path: head_source
    falls back to chain.block_number() with no retry, so the same single failure halts the submitter (persisted in live: needs a human)."""
    res = {}
    for src in ("rpc", "provider"):
        sub = tmp_path / src
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)
        budget = {"n": 1}

        def fault() -> Any:
            if budget["n"] > 0:
                budget["n"] -= 1
                return TransportResult(None, None, "ConnectionError")
            return None

        r, _ = _head_fallback_runner(e, src, fault)
        r.process_order(G.lag_order(n=S.L2_HEAD, idx=1, guard_observed=V3_OBS))
        res[src] = (r.submitter.halted, r.exit_code, outcomes(r))
        r.finish()
    assert res["rpc"][0] is None, res
    assert res["provider"] == res["rpc"], f"(halted, exit_code, outcomes): rpc={res['rpc']} provider={res['provider']}"


def test_finding_F2_prechargeskip_recognised_by_behaviour_not_class_identity(tmp_path):
    """live_submitter.py: `from tools.live.live_runner import PreChargeSkip` + isinstance. A PreChargeSkip defined by the SAME file loaded under another
    module name (e.g. `python -m tools.live.live_runner` => __main__) is not an instance -> halted as read_error. Not reachable from the
    current entry points (engine imports tools.live.live_runner); latent fragility only."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("lr_alias_for_witness", str(ROOT_TREE / "tools" / "live" / "live_runner.py"))
    alias = importlib.util.module_from_spec(spec)
    sys.modules["lr_alias_for_witness"] = alias
    spec.loader.exec_module(alias)  # type: ignore[union-attr]
    assert alias.PreChargeSkip is not lr.PreChargeSkip
    env = S.Env(tmp_path)
    r = env.runner("refuse", S.FakeNode(estimate=600_000), send=S.FakeSend(), live_fast_path=True)
    sub = r.submitter._sub

    def raising() -> int:
        raise alias.PreChargeSkip({"block_margin": 1})

    sub.head_source = raising
    try:
        with pytest.raises(alias.PreChargeSkip):
            sub._submit_locked("0x" + "00" * 8, "oid-1", 1, 1, 1, 0, None, None, None, None, None)
    finally:
        r.finish()


# ======================================================================================================== mutation witnesses
def test_mut_live_never_runs_guard_evaluation_and_off_never_skips(env):
    """spec F1.2: live mode never executes the guard evaluation / the gate; switch off keeps the gate (both modes)."""
    node = node_for()
    r = mk(env, "live", node)

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("guard evaluation reached in live mode")

    r._eval_v2_guards = boom
    r.startup()
    r.process_order(order(1))
    try:
        assert r.m.sent == 1 and node.pool_calls == [] and node.gate_calls() == []
        assert r.m.v2_shadow_table.total() == 0
    finally:
        r.finish()


def test_mut_live_on_window_margin_enforced_and_no_send(env):
    """live+on skips the gate but keeps the window-margin check: the deadline margin is eaten between plan build and the check."""
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    orig = r._build_plan

    def slow(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        env.clock.sleep(2.0)  # plan deadline = now + 3 s, minimum margin 1.5 s -> 1.0 s left
        return pr

    r._build_plan = slow
    r.process_order(order(1))
    try:
        assert outcomes(r) == ["skipped_window_margin"] and r.m.skipped_window_margin == 1
        assert r.m.sent == 0 and len(r.send.payloads) == 0 and r.m.would_send == 0
    finally:
        r.finish()


def test_mut_live_on_ledger_target_block_matches_signed_plan(env):
    """gov_order.target_block must carry the window actually signed: _fast_tail rebuilds the plan from the newest head and re-sets it BEFORE the
    v2 branch. The head moves by 3 blocks between the Governor step and that rebuild, so a stale target_block is visible."""
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    orig = r._build_plan
    calls = {"n": 0}

    def bump_after_second(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        calls["n"] += 1
        if calls["n"] == 2:  # the 3rd build (inside _fast_tail) sees a head 3 blocks higher -> maxBlockNumber + 3
            r._max_head += 3
        return pr

    r._build_plan = bump_after_second
    seen: Dict[str, Any] = {}
    real_register = r.ledger.register_order

    def spy(oid: str, **kw: Any) -> Any:
        seen.update(kw)
        return real_register(oid, **kw)

    r.ledger.register_order = spy
    r.process_order(order(1))
    try:
        assert calls["n"] == 3 and r.m.sent == 1
        signed_max_block = decode_execute_arb_guarded_calldata(_signed_calldata(r))["maxBlockNumber"]
        assert seen["target_block"] == signed_max_block, (seen["target_block"], signed_max_block)
    finally:
        r.finish()


def _signed_calldata(r: Any) -> str:
    """The calldata of the single transaction that was sent (decoded from the raw tx the fake sequencer received)."""
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes

    raw = r.send.payloads[0]["params"][0]
    tx = TypedTransaction.from_bytes(HexBytes(raw)).as_dict()
    return "0x" + bytes(tx["data"]).hex()


def test_mut_refuse_gate_uses_sim_calldata_pinned_head_without_estimate(env):
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1))
    try:
        gates = node.gate_calls()
        assert len(gates) == 1, "refuse+on runs exactly one gate eth_call (the measurement)"
        data = gates[0]["params"][0]["data"]
        assert data[:10] == GATE_SEL, "the gate simulates the UNGUARDED sim_calldata"
        assert gates[0]["params"][1] == hex(r._max_head), "the gate is pinned to the highest head seen, never `latest`"
        assert ncalls(node, "eth_estimateGas") == 0, "the final gate never estimates gas"
    finally:
        r.finish()


def test_mut_refuse_guard_reads_pinned_to_the_gate_block_and_use_contract_calldata(env):
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1, mix=True))
    try:
        blk = hex(r._max_head)
        assert [c[1] for c in node.pool_calls] == [SEL_RESERVES, SEL_RESERVES, SEL_SLOT0], node.pool_calls
        assert {c[2] for c in node.pool_calls} == {blk} == {node.gate_blocks[0]}
        assert node.pool_calls[0][3] == SEL_RESERVES and node.pool_calls[2][3] == SEL_SLOT0, "no extra calldata bytes"
        assert {c[0] for c in node.pool_calls[:2]} == {S.POOL_A.lower()} and node.pool_calls[2][0] == S.POOL_B.lower()
    finally:
        r.finish()


def test_mut_refuse_reads_are_budgeted_and_counted(env):
    """spec F1.2: the guard reads go through the budgeted chain (count against --max-rpc-calls)."""
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    c0 = r.budget.calls
    r.process_order(order(1, mix=True))
    try:
        assert len(node.pool_calls) == 3
        assert r.budget.calls - c0 >= len(node.pool_calls) + 1, "gate + 3 guard reads are all budgeted"
        assert r.m.fp_reads_per_order and r.m.fp_reads_per_order[-1] >= len(node.pool_calls) + 1
    finally:
        r.finish()


def test_mut_eval_all_guards_each_with_its_own_verdict(env):
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    try:
        g = [PoolGuard(kind=1, target=S.POOL_A, which=0, lo=100, hi=100), PoolGuard(kind=1, target=S.POOL_A, which=1, lo=200, hi=200),
             PoolGuard(kind=2, target=S.POOL_B, lo=2 * 10**18, hi=2 * 10**18)]
        ev, ok, err = r._eval_v2_guards(guarded_pr(g), 77_000_050)
        assert (ok, err) == (True, False) and [e["pass"] for e in ev] == [True, True, True]
        # the LAST guard fails -> all_pass False, the first two still reported as passing (all guards are evaluated, per-guard verdicts kept)
        node.slot0[S.POOL_B.lower()] = 5
        ev, ok, err = r._eval_v2_guards(guarded_pr(g), 77_000_050)
        assert (ok, err) == (False, False) and [e["pass"] for e in ev] == [True, True, False] and ev[2]["observed_now"] == 5
        # first guard fails
        node.slot0[S.POOL_B.lower()] = 2 * 10**18
        node.reserves[S.POOL_A.lower()] = (101, 200)
        ev, ok, err = r._eval_v2_guards(guarded_pr(g), 77_000_050)
        assert (ok, err) == (False, False) and [e["pass"] for e in ev] == [False, True, True]
        # kind 3 (V4 extsload) verdicts: match passes, any other value fails
        pid = "0x" + "bb" * 32
        slot = bytes(keccak(bytes.fromhex("bb" * 32) + (6).to_bytes(32, "big"))).hex()
        g3 = [PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, lo=777, hi=777, pool_id=pid)]
        node.ext[slot] = 777
        assert r._eval_v2_guards(guarded_pr(g3), 1)[1] is True
        node.ext[slot] = 778
        ev3, ok3, err3 = r._eval_v2_guards(guarded_pr(g3), 1)
        assert (ok3, err3) == (False, False) and ev3[0]["pass"] is False and ev3[0]["observed_now"] == 778
        node.slot0[S.POOL_B.lower()] = 2 * 10**18
        # a window [lo, hi] is inclusive on both ends and rejects outside
        w = [PoolGuard(kind=2, target=S.POOL_B, lo=90, hi=110)]
        for val, want in ((89, False), (90, True), (100, True), (110, True), (111, False)):
            node.slot0[S.POOL_B.lower()] = val
            _, ok, _ = r._eval_v2_guards(guarded_pr(w), 1)
            assert ok is want, (val, want)
    finally:
        r.finish()


def test_mut_eval_kind1_value_above_uint112_is_a_failure(env):
    """ArbExecutorV2.sol:662-664 (m8): observed > type(uint112).max => unsatisfied, even when lo <= observed <= hi."""
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    try:
        big = (1 << 112)
        node.reserves[S.POOL_A.lower()] = (big, 200)
        ev, ok, err = r._eval_v2_guards(guarded_pr([PoolGuard(kind=1, target=S.POOL_A, which=0, lo=big, hi=big)]), 1)
        assert ok is False and err is False and ev[0]["pass"] is False
        node.reserves[S.POOL_A.lower()] = ((1 << 112) - 1, 200)  # the maximum itself is fine
        _, ok, _ = r._eval_v2_guards(guarded_pr([PoolGuard(kind=1, target=S.POOL_A, which=0, lo=(1 << 112) - 1, hi=(1 << 112) - 1)]), 1)
        assert ok is True
    finally:
        r.finish()


def test_mut_eval_kind2_kind3_take_the_low_160_bits_of_the_first_word(env):
    """ArbExecutorV2.sol:677-681 / 697-701: observed := mload(ptr) & (2**160 - 1). slot0()/extsload words carry other fields in the high bits."""
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    try:
        sqrt = 79228162514264337593543950336  # 2**96, a plausible sqrtPriceX96
        junk = (0xABCDEF << 200) | sqrt
        node.slot0[S.POOL_B.lower()] = junk
        ev, ok, _ = r._eval_v2_guards(guarded_pr([PoolGuard(kind=2, target=S.POOL_B, lo=sqrt, hi=sqrt)]), 1)
        assert ok is True and ev[0]["observed_now"] == sqrt
        pid = "0x" + "aa" * 32
        slot = bytes(keccak(bytes.fromhex("aa" * 32) + (6).to_bytes(32, "big"))).hex()
        node.ext[slot] = junk
        g3 = PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, lo=sqrt, hi=sqrt, pool_id=pid)
        ev, ok, _ = r._eval_v2_guards(guarded_pr([g3]), 1)
        assert ok is True and ev[0]["observed_now"] == sqrt
        # contract:687-691: slot = keccak256(abi.encode(poolId, 6)); calldata = 0x1e2eaeaf ++ slot, sent to the guard's target (PoolManager)
        c = [x for x in node.pool_calls if x[1] == SEL_EXT][-1]
        assert c[0] == V4_POOL_MANAGER_ADDRESS.lower() and c[3] == SEL_EXT + slot
    finally:
        r.finish()


def test_mut_eval_rpc_error_and_short_data_are_eval_errors_not_passes_or_fails(env):
    node = node_for(mix=True)
    r = mk(env, "refuse", node)
    r.startup()
    try:
        g = [PoolGuard(kind=1, target=S.POOL_A, which=0, lo=100, hi=100)]
        node.pool_err.add(S.POOL_A.lower())
        ev, ok, err = r._eval_v2_guards(guarded_pr(g), 1)
        assert (ok, err) == (False, True) and ev[0]["observed_now"] is None and ev[0]["pass"] is False
        node.pool_err.clear()
        for raw in ("0x", "0x" + "00" * 95):  # < 96 bytes for kind 1
            node.pool_raw[S.POOL_A.lower()] = raw
            _, ok, err = r._eval_v2_guards(guarded_pr(g), 1)
            assert (ok, err) == (False, True), raw
        node.pool_raw[S.POOL_B.lower()] = "0x" + "00" * 31  # < 32 bytes for kind 2
        _, ok, err = r._eval_v2_guards(guarded_pr([PoolGuard(kind=2, target=S.POOL_B, lo=0, hi=0)]), 1)
        assert (ok, err) == (False, True)
    finally:
        r.finish()


@pytest.mark.parametrize("guards_pass,gate_ok,cell", [
    (True, True, "guard_pass_gate_ok"), (True, False, "guard_pass_gate_fail"),
    (False, True, "guard_fail_gate_ok"), (False, False, "guard_fail_gate_fail"),
])
def test_mut_refuse_2x2_each_cell_and_decision_is_the_same_in_every_cell(env, guards_pass, gate_ok, cell):
    node = node_for(mix=True)
    if not guards_pass:
        node.reserves[S.POOL_A.lower()] = (999, 200)
    if not gate_ok:
        node.call_hook = lambda tx, blk: REV
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1, mix=True))
    try:
        assert {k: v for k, v in r.m.v2_shadow_table.items() if v} == {cell: 1}, dict(r.m.v2_shadow_table)
        # refuse decides like live: always into _submit (refused at send_raw), whatever the gate / the guards say
        assert outcomes(r) == ["refused_at_send_raw"] and r.m.fp_submitted == 1 and r.m.would_send == 1
        rec = sims(r)[-1]
        assert rec["guard_all_pass"] is guards_pass and len(rec["guard_eval"]) == 3
        assert rec["class"] == ("OK_PROFIT" if gate_ok else rec["class"]) and (rec["class"] == "OK_PROFIT") is gate_ok
        for e in rec["guard_eval"]:
            assert set(e) == {"kind", "target", "lo", "hi", "observed_now", "pass"}
    finally:
        r.finish()


def test_mut_refuse_eval_error_cell(env):
    node = node_for(mix=True)
    node.pool_err.add(S.POOL_B.lower())
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1, mix=True))
    try:
        assert {k: v for k, v in r.m.v2_shadow_table.items() if v} == {"guard_eval_error": 1}
        assert outcomes(r) == ["refused_at_send_raw"]
        assert sims(r)[-1]["guard_all_pass"] is False
    finally:
        r.finish()


def test_mut_missing_sim_calldata_is_rejected_without_skipping_the_gate(env):
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    orig = r._build_plan

    def no_sim(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        pr.sim_calldata = None
        return pr

    r._build_plan = no_sim
    r.process_order(order(1))
    try:
        assert r.m.rej_plan["v2_guard_calldata_missing"] == 1 and r.m.v2_gate_skipped == 0 and r.m.sent == 0 and len(r.send.payloads) == 0
        assert outcomes(r) == ["rejected_plan"]
    finally:
        r.finish()


def test_mut_equal_calldata_is_rejected_in_refuse_too(env):
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    orig = r._build_plan

    def same(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        pr.calldata = pr.sim_calldata
        return pr

    r._build_plan = same
    r.process_order(order(1))
    try:
        assert r.m.rej_plan["v2_guard_calldata_missing"] == 1 and node.gate_calls() == [] and node.pool_calls == []
    finally:
        r.finish()


def test_mut_head_source_is_exactly_runner_head_semantics(tmp_path, monkeypatch):
    """Differential property: LiveRunner._submitter_head() == LiveRunner._head(None) (value, highest head seen, RPC anchor) over 2500 random
    worlds: feed answers None / bool / 0 / negative / str / float / low / plausible / implausibly far, RPC head jumps back and forth, the anchor ages
    across the 30 s limit."""
    boxes = [[None], [None]]
    rs = []
    for i in (0, 1):
        sub = tmp_path / f"r{i}"
        sub.mkdir()
        e = S.Env(sub, mp=monkeypatch)
        node = S.FakeNode(estimate=600_000)
        r = e.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True, max_rpc_calls=10**6, head_provider=lambda i=i: boxes[i][0])
        r.startup()
        rs.append((e, node, r))
    rng = random.Random(20261003)
    for step in range(2500):
        rpc = S.L2_HEAD + rng.randint(-3, 400)
        dt = rng.choice([0, 0.1, 1, 5, 29, 31, 60])
        pv = rng.choice([None, True, 0, -5, "x", 3.5, S.L2_HEAD + rng.randint(-50, 300), rs[0][2]._max_head + rng.randint(-5, 150)])
        for i in (0, 1):
            rs[i][1].block = rpc
            rs[i][0].clock.sleep(dt)
            boxes[i][0] = pv
        a = rs[0][2]._head()
        b = rs[1][2]._submitter_head()
        assert (a, rs[0][2]._max_head, rs[0][2]._rpc_head_seen) == (b, rs[1][2]._max_head, rs[1][2]._rpc_head_seen), (step, pv, rpc, dt)


def test_mut_head_source_rpc_fallback_notes_the_rpc_head_and_returns_the_max(tmp_path, monkeypatch):
    e = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(estimate=600_000)
    r = e.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True, max_rpc_calls=1000, head_provider=lambda: None)
    r.startup()
    node.block = r._max_head + 9
    assert r._submitter_head() == node.block == r._max_head and r.m.submitter_head_rpc_fallback == 1 and r.m.submitter_head_from_provider == 0
    # a provider below what was already seen must not lower the answer
    r.head_provider = lambda: r._max_head - 1
    top = r._max_head
    assert r._submitter_head() == top and r.m.submitter_head_from_provider == 1 and r.m.submitter_head_rpc_fallback == 1


def test_mut_head_source_nonce_rpc_margin_is_checked_at_the_nonce_read(tmp_path, monkeypatch):
    """nonce_local False: the original recheck is the one at the eth_getTransactionCount read (after the head read); the new head_source must NOT
    recheck earlier (so the nonce read still happens), and must give the same journal as the rpc source."""
    res = {}
    for src in ("rpc", "provider"):
        sub = tmp_path / src
        sub.mkdir()
        e = S.Env(sub, mp=monkeypatch)
        node = node_for()
        ref: List[Any] = []
        hp = lambda: (S.L2_HEAD + 12) if (ref and ref[0]._pre_charge._limits is not None) else (S.L2_HEAD + 1)  # noqa: E731
        over: Dict[str, Any] = dict(nonce_local=False, head_provider=hp, min_block_margin=15)
        if src == "provider":
            over["submitter_head_source"] = "provider"
        r = mk(e, "refuse", node, flag=False, **over)
        ref.append(r)
        orig = node.post

        def post(p: Dict[str, Any], orig=orig, node=node, r=r) -> Any:
            if p["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
                node.block = S.L2_HEAD + 12
            return orig(p)

        node.post = post
        r.startup()
        n0 = ncalls(node, "eth_getTransactionCount")
        r.process_order(G.lag_order(n=S.L2_HEAD, idx=1, guard_observed=V3_OBS))
        res[src] = dict(out=outcomes(r), nonce_reads=ncalls(node, "eth_getTransactionCount") - n0, gov=sorted(r.governor.state.pending_orders),
                        halted=r.submitter.halted, swm=r.m.skipped_window_margin, journal=[json.loads(x) for x in (r.out_dir / "runner_orders.jsonl").read_text().splitlines()])
        r.finish()
    for v in res.values():
        for j in v["journal"]:
            j.pop("ts", None)
    assert res["rpc"]["out"] == ["skipped_window_margin"] and res["rpc"]["nonce_reads"] == 1
    assert res["provider"] == res["rpc"]


def test_mut_head_source_prechargeskip_full_identity_nonce_local(tmp_path, monkeypatch):
    """PreChargeSkip raised through head_source: journal record, counters, governor reservation, submitter state, ledger, budget semantic all
    equal to the eth_blockNumber path (only one eth_blockNumber fewer)."""
    snaps = {}
    for mode in ("refuse", "live"):
        for src in ("rpc", "provider"):
            sub = tmp_path / f"{mode}_{src}"
            sub.mkdir()
            e = S.Env(sub, mp=monkeypatch)
            node = node_for()
            ref: List[Any] = []
            hp = lambda: (S.L2_HEAD + 12) if (ref and ref[0]._pre_charge._limits is not None) else (S.L2_HEAD + 1)  # noqa: E731
            over: Dict[str, Any] = dict(nonce_local=True, head_provider=hp, min_block_margin=15)
            if src == "provider":
                over["submitter_head_source"] = "provider"
            r = mk(e, mode, node, flag=False, **over)
            ref.append(r)
            orig = node.post

            def post(p: Dict[str, Any], orig=orig, node=node, r=r) -> Any:
                if p["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
                    node.block = S.L2_HEAD + 12
                return orig(p)

            node.post = post
            r.startup()
            r.process_order(G.lag_order(n=S.L2_HEAD, idx=1, guard_observed=V3_OBS))
            sb = r.submitter._sub
            j = [json.loads(x) for x in (r.out_dir / "runner_orders.jsonl").read_text().splitlines()]
            for x in j:
                x.pop("ts", None)
            snaps[(mode, src)] = dict(
                journal=j, gov=dict(total=r.governor.state.orders_total, pending=sorted(r.governor.state.pending_orders),
                                    reserved=r.governor.state.daily_gas_wei_reserved, used=r.governor.state.daily_gas_wei_used),
                sub=dict(halted=sb.halted, in_flight=sb.in_flight, spent=sb.spent_upper, n_sent=sb.n_sent, ids=list(sb.seen_order_ids)),
                m=(r.m.sent, r.m.skipped_window_margin, r.m.would_send, r.m.fp_submitted, r.m.signed, r.m.refused_at_send_raw),
                payloads=len(r.send.payloads), stop=(r.stop_reason, r.exit_code), unresolved=r.unresolved, max_head=r._max_head,
                eth_bn=ncalls(node, "eth_blockNumber"))
            r.finish()
    for mode in ("refuse", "live"):
        a, b = dict(snaps[(mode, "rpc")]), dict(snaps[(mode, "provider")])
        assert a.pop("eth_bn") == b.pop("eth_bn") + 1, "provider mode must read one eth_blockNumber fewer (the submitter's)"
        assert a == b, mode
        assert a["journal"][0]["outcome"] == "skipped_window_margin" and a["journal"][0]["stage"] == "before_charge"
        assert a["gov"]["pending"] == [] and a["sub"]["spent"] == 0 and a["sub"]["in_flight"] is None


def test_mut_submitter_head_source_never_lowers_current_block(env):
    """LiveSubmitter: current_block = max(head_source(), caller's block) -- a (lagging) head_source must not lower the window the signer checks."""
    node = S.FakeNode(estimate=600_000)
    r = env.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True, head_provider=lambda: None, submitter_head_source="provider")
    sub = r.submitter._sub
    seen: Dict[str, Any] = {}

    class Stop(Exception):
        pass

    class SpySigner:
        def sign_execute_arb(self, *a: Any, **k: Any) -> Any:
            seen["current_block"] = k.get("current_block")
            raise Stop()

    sub.signer = SpySigner()  # the real ExecutorSigner is frozen; the stub only records the window the signer would be asked to check
    sub.head_source = lambda: 100
    try:
        with pytest.raises(Stop):
            sub.submit("0x" + "00" * 8, order_id="oid-hb", nonce=1, gas_limit=1, max_fee_per_gas=1, max_priority_fee_per_gas=0, current_block=200)
        assert seen["current_block"] == 200
        sub.head_source = lambda: 300
        with pytest.raises(Stop):
            sub.submit("0x" + "01" * 8, order_id="oid-hb2", nonce=1, gas_limit=1, max_fee_per_gas=1, max_priority_fee_per_gas=0, current_block=200)
        assert seen["current_block"] == 300
    finally:
        r.finish()


def test_mut_default_head_source_is_none_and_no_threads_when_off(env):
    """All three switches off => no head_source on the submitter, no gas-price cache object, no cache thread (30fed25 behaviour)."""
    node = S.FakeNode(estimate=600_000)
    r = env.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True, executor_version="v2")
    try:
        assert r.submitter._sub.head_source is None and r._bg_gas_price_cache is None
        r.startup()
        assert not [t for t in threading.enumerate() if t.name == "gas-price-cache"]
        assert r.cfg.v2_guard_replaces_gate is False and r.cfg.submitter_head_source == "rpc" and r.cfg.gas_price_cache == "sync"
    finally:
        r.finish()


def test_mut_provider_mode_wires_the_runner_method_into_the_submitter(tmp_path, monkeypatch):
    e = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(estimate=600_000)
    r = e.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True, head_provider=lambda: None, submitter_head_source="provider")
    try:
        assert r.submitter._sub.head_source == r._submitter_head
    finally:
        r.finish()


# ------------------------------------------------------------------------------------------------------------------- F3 cache
def _cache(**kw: Any) -> Tuple[lr.GasPriceCache, Any, S.FakeNode]:
    node = S.FakeNode(gas_price=33_000_000)
    clock = ls.SimClock(mono=1000.0)
    c = lr.GasPriceCache(ls.Reader(node), clock=clock, **kw)
    return c, clock, node


def test_mut_gas_cache_ttl_is_strictly_below_two_seconds(env):
    node = S.FakeNode(estimate=600_000, gas_price=44_000_000)
    r = env.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True)
    try:
        c = lr.GasPriceCache(ls.Reader(S.FakeNode(gas_price=33_000_000)), clock=r.clock)
        c.refresh()
        r._bg_gas_price_cache = c
        r.cfg.gas_price_cache = "background"
        n0 = ncalls(node, "eth_gasPrice")
        env.clock.sleep(1.999)
        assert r._gas_price() == 33_000_000 and ncalls(node, "eth_gasPrice") == n0 and r.m.gas_price_cache_hits == 1
        env.clock.sleep(0.001)  # age is now exactly 2.000 (>= GAS_PRICE_TTL_S): the cached value must NOT be used
        assert r._gas_price() == 44_000_000 and ncalls(node, "eth_gasPrice") == n0 + 1 and r.m.gas_price_cache_stale_fallbacks == 1
    finally:
        r.cfg.gas_price_cache = "sync"
        r.finish()


def test_mut_gas_cache_unprimed_and_nonpositive_values_fall_back(env):
    node = S.FakeNode(estimate=600_000, gas_price=44_000_000)
    r = env.runner("refuse", node, send=S.FakeSend(node), live_fast_path=True)
    try:
        c = lr.GasPriceCache(ls.Reader(S.FakeNode(gas_price=33_000_000)), clock=r.clock)
        r._bg_gas_price_cache = c
        r.cfg.gas_price_cache = "background"
        assert c.get_gas_price_with_age() == (None, None)
        assert r._gas_price() == 44_000_000 and r.m.gas_price_cache_stale_fallbacks == 1 and r.m.gas_price_cache_hits == 0
        env.clock.sleep(5)  # also age out the sync cache
        c._gas_price, c._stamp = 0, r.clock.monotonic()  # a (corrupted) fresh non-positive value must be treated as 'no value'
        assert r._gas_price() == 44_000_000 and r.m.gas_price_cache_hits == 0
    finally:
        r.cfg.gas_price_cache = "sync"
        r.finish()


def test_mut_gas_cache_failed_refresh_does_not_renew_the_stamp():
    c, clock, node = _cache()
    assert c.refresh() == 33_000_000
    clock.sleep(1.5)
    node.gas_price = 0  # next answers are non-positive -> refresh fails
    assert c.refresh() is None and c.refresh_failed == 1
    val, age = c.get_gas_price_with_age()
    assert val == 33_000_000 and age == pytest.approx(1.5), "a failed refresh must leave value AND stamp alone (the cache simply ages)"
    clock.sleep(1.0)
    assert c.get_gas_price_with_age()[1] == pytest.approx(2.5)


def test_mut_gas_cache_cap_is_rolling_and_counts_failed_attempts_too():
    c, clock, node = _cache(max_per_hour=3)
    node.gas_price = 0
    assert [c.refresh() for _ in range(3)] == [None, None, None] and c.refresh_failed == 3 and ncalls(node, "eth_gasPrice") == 3
    node.gas_price = 5
    assert c.refresh() is None and c.refresh_capped == 1 and ncalls(node, "eth_gasPrice") == 3, "failed attempts count against the hourly cap"
    clock.sleep(3599.0)
    assert c.refresh() is None and c.refresh_capped == 2
    clock.sleep(1.0)  # the oldest attempts are now 3600 s old: the window rolled
    assert c.refresh() == 5 and ncalls(node, "eth_gasPrice") == 4


def test_mut_gas_cache_thread_exits_on_close_and_survives_read_errors():
    class Flaky:
        def __init__(self) -> None:
            self.n = 0
            self.closed = False

        def post(self, payload: Dict[str, Any]) -> Any:
            self.n += 1
            if self.n % 2 == 0:
                raise RuntimeError("boom")  # not an RpcError: must not kill the thread nor leak
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": hex(7)}, None)

        def close(self) -> None:
            self.closed = True

    tr = Flaky()
    c = lr.GasPriceCache(ls.Reader(tr), refresh_interval_s=0.01, max_per_hour=100000)
    c.start()
    t = c._thread
    assert t is not None and t.is_alive() and t.name == "gas-price-cache" and t.daemon
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not (c.refresh_ok >= 3 and c.refresh_failed >= 3):
        time.sleep(0.01)
    assert c.refresh_ok >= 3 and c.refresh_failed >= 3 and t.is_alive(), "read errors must not kill the polling thread"
    t0 = time.monotonic()
    c.close()
    assert not t.is_alive() and time.monotonic() - t0 < 1.5 and tr.closed
    n = tr.n
    time.sleep(0.1)
    assert tr.n == n, "no read after close()"


def test_mut_runner_finish_stops_the_gas_cache_thread_and_uses_its_own_transport(tmp_path, monkeypatch):
    e = S.Env(tmp_path, mp=monkeypatch)
    node = S.FakeNode(estimate=600_000, gas_price=11_000_000)
    gp = S.FakeNode(gas_price=22_000_000)
    cfg = e.cfg("refuse", live_fast_path=True, gas_price_cache="background", gas_price_refresh_s=0.01, max_rpc_calls=500, executor_version="v2")
    r = lr.LiveRunner(cfg, read_transport=node, send_transport=S.FakeSend(node), clock=e.clock, gas_price_transport=gp)
    r.startup()
    t = r._bg_gas_price_cache._thread
    assert t is not None and t.is_alive()
    b0 = r.budget.calls
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and ncalls(gp, "eth_gasPrice") < 3:
        time.sleep(0.01)
    assert ncalls(gp, "eth_gasPrice") >= 3, "the cache refreshes through ITS transport"
    assert ncalls(node, "eth_gasPrice") == 0 and r.budget.calls == b0, "...never through the runner's read transport / budget (spec: not counted in --max-rpc-calls)"
    assert r._gas_price() == 22_000_000
    r.finish()
    assert not t.is_alive(), "finish() must stop the polling thread"
    s = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert s["gas_price_cache_hits"] == 1 and s["gas_price_refresh_ok"] >= 3 and s["gas_price_refresh_failed"] == 0


def test_mut_gas_cache_concurrent_readers_never_see_a_torn_pair():
    """thread-safety smoke: 4 reader threads hammer get_gas_price_with_age() while the poll thread + manual refreshes write; every (value, age)
    pair is (None, None) or (a positive int that was a served answer, a non-negative age)."""
    node = S.FakeNode(gas_price=1)
    served = {1}
    lock = threading.Lock()
    orig = node.post

    def post(p: Dict[str, Any]) -> Any:
        with lock:
            node.gas_price += 1
            served.add(node.gas_price)
        return orig(p)

    node.post = post
    c = lr.GasPriceCache(ls.Reader(node), refresh_interval_s=0.001, max_per_hour=10**6)
    bad: List[Any] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            v, a = c.get_gas_price_with_age()
            if v is None:
                if a is not None:
                    bad.append((v, a))
            elif not (isinstance(v, int) and v > 0 and a is not None and a >= 0 and v in served):
                bad.append((v, a))

    ths = [threading.Thread(target=reader) for _ in range(4)]
    c.start()
    for t in ths:
        t.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and c.refresh_ok <= 5:
        time.sleep(0.01)
    time.sleep(0.1)
    stop.set()
    for t in ths:
        t.join()
    c.close()
    assert c.refresh_ok > 5 and not bad, (c.refresh_ok, bad[:3])


def test_mut_config_validation_of_the_new_options(env):
    node = S.FakeNode(estimate=600_000)
    cases = [
        (dict(gas_price_refresh_s=0.0), "gas-price-refresh-s must be positive"),
        (dict(gas_price_refresh_s=-1.0), "gas-price-refresh-s must be positive"),
        (dict(gas_price_refresh_max_per_hour=0), "gas-price-refresh-max-per-hour"),
        (dict(gas_price_cache="turbo"), "gas-price-cache must be"),
        (dict(submitter_head_source="feed"), "submitter-head-source must be"),
        (dict(submitter_head_source="provider"), "requires head_provider"),
        (dict(v2_guard_replaces_gate=True), "requires --executor-version v2"),
        (dict(v2_guard_replaces_gate=True, executor_version="v2", live_fast_path=False), "requires live_fast_path"),
    ]
    for over, msg in cases:
        with pytest.raises(lr.ConfigError, match=msg):
            env.runner("refuse", node, send=S.FakeSend(node), **over)


def test_mut_cli_flags_parse_into_the_config():
    p = lr.build_arg_parser()
    d = p.parse_args(["--mode", "refuse", "--out-dir", "/x", "--tax-cache", "/x", "--orders-file", "/x"])
    cfg0 = lr.config_from_args(d)
    assert (cfg0.v2_guard_replaces_gate, cfg0.submitter_head_source, cfg0.gas_price_cache, cfg0.gas_price_refresh_s, cfg0.gas_price_refresh_max_per_hour) == \
        (False, "rpc", "sync", 1.0, 3600)
    a = p.parse_args(["--mode", "refuse", "--out-dir", "/x", "--tax-cache", "/x", "--orders-file", "/x", "--v2-guard-replaces-gate", "on", "--submitter-head-source", "provider",
                      "--gas-price-cache", "background", "--gas-price-refresh-s", "0.5", "--gas-price-refresh-max-per-hour", "100"])
    cfg = lr.config_from_args(a)
    assert (cfg.v2_guard_replaces_gate, cfg.submitter_head_source, cfg.gas_price_cache, cfg.gas_price_refresh_s, cfg.gas_price_refresh_max_per_hour) == \
        (True, "provider", "background", 0.5, 100)
    with pytest.raises(SystemExit):
        p.parse_args(["--mode", "refuse", "--out-dir", "/x", "--tax-cache", "/x", "--orders-file", "/x", "--v2-guard-replaces-gate", "maybe"])


def test_mut_summary_counters_only_with_the_switch_on(env):
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1))
    r.finish()
    s = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert s["v2_gate_skipped"] == 1 and set(s["v2_shadow_table"]) == {"guard_pass_gate_ok", "guard_pass_gate_fail", "guard_fail_gate_ok", "guard_fail_gate_fail", "guard_eval_error"}
    assert "submitter_head_from_provider" not in s and "gas_price_cache_hits" not in s
    sub = env.tmp / "off"
    sub.mkdir()
    e2 = S.Env(sub, mp=env.mp)
    n2 = node_for()
    r2 = mk(e2, "refuse", n2, flag=False)
    r2.startup()
    r2.process_order(order(1))
    r2.finish()
    s2 = json.loads((r2.out_dir / "runner_summary.json").read_text())
    assert not ({"v2_gate_skipped", "v2_shadow_table", "submitter_head_from_provider", "gas_price_cache_hits"} & set(s2))


def test_mut_f1_off_keeps_the_gate_in_both_modes(env):
    for mode in ("refuse", "live"):
        sub = Path(str(env.tmp) + "_" + mode)
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)
        node = node_for()
        node.call_hook = lambda tx, blk: REV
        r = mk(e, mode, node, flag=False)
        r.startup()
        r.process_order(order(1))
        try:
            assert len(node.gate_calls()) == 1 and outcomes(r) == ["skipped_dead_at_latest"] and r.m.sent == 0
            assert r.m.v2_gate_skipped == 0 and node.pool_calls == []
        finally:
            r.finish()


def test_mut_engine_summary_carries_the_three_switches(tmp_path, monkeypatch):
    from tools.live.test_engine import EE

    ee = EE(tmp_path, monkeypatch)
    try:
        eng = ee.started("refuse")
        s = eng.summary()
        assert (s["engine"]["v2_guard_replaces_gate"], s["engine"]["submitter_head_source"], s["engine"]["gas_price_cache"]) == (False, "rpc", "sync")
        assert "v2_gate_skipped" not in s
        sub = tmp_path / "on"
        sub.mkdir()
        ee2 = EE(sub, monkeypatch)
        try:
            eng2 = ee2.started("refuse", executor_version="v2", v2_guard_replaces_gate="on", submitter_head_source="provider")
            s2 = eng2.summary()
            assert s2["engine"]["v2_guard_replaces_gate"] is True and s2["engine"]["submitter_head_source"] == "provider"
            assert s2["v2_gate_skipped"] == 0 and "v2_shadow_table" in s2 and s2["submitter_head_from_provider"] == 0
        finally:
            ee2.shutdown_all()
    finally:
        ee.shutdown_all()


# ======================================================================================================== FIX1 WITNESS TESTS (N-series mutants)
from eth_abi import encode as _abi_encode
from types import SimpleNamespace
from tools.live.arbplan import encode_execute_arb_calldata
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.live import fast_read
from tools.live import live_submitter as ls

_validate = lr.LiveRunner._validate_v2_guarded_calldata
_V4_KEY = dict(token0=USDG_ADDR, token1=WETH_ADDR, fee=500, tick_spacing=10)


def _v4_pool_id(hooks: str = "0x" + "00" * 20) -> str:
    raw = _abi_encode(["address", "address", "uint24", "int24", "address"], [USDG_ADDR, WETH_ADDR, 500, 10, hooks])
    return "0x" + bytes(keccak(raw)).hex()


def _mkplan(kind_a: str = "v3", kind_b: str = "v3", **over: Any) -> ArbPlan:
    def leg(kind: str, pool: str) -> bytes:
        if kind == "v2":
            return LegSpec(kind="v2", pool=pool, fee_bps=30).encode()
        if kind == "v3":
            return LegSpec(kind="v3", pool=pool).encode()
        return LegSpec(kind="v4", **_V4_KEY).encode()

    f = dict(leg_a=leg(kind_a, S.POOL_A), leg_b=leg(kind_b, S.POOL_B), token_quote=USDG_ADDR, token_base=WETH_ADDR, direction=1,
             amount_in=25_000_000, min_profit=7, deadline=1_790_000_100, max_block_number=77_000_100)
    f.update(over)
    return ArbPlan(**f)


def _good_guards(kind_a: str = "v3", kind_b: str = "v3") -> List[PoolGuard]:
    gs: List[PoolGuard] = []
    for kind, pool in ((kind_a, S.POOL_A), (kind_b, S.POOL_B)):
        if kind == "v2":
            gs += [PoolGuard(kind=1, target=pool, which=0, lo=111, hi=111), PoolGuard(kind=1, target=pool, which=1, lo=222, hi=222)]
        elif kind == "v3":
            gs.append(PoolGuard(kind=2, target=pool, lo=333, hi=333))
        else:
            gs.append(PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, pool_id=_v4_pool_id(), lo=444, hi=444))
    return gs


def _pr_of(plan: Optional[ArbPlan] = None, guards: Optional[List[PoolGuard]] = None, sim_plan: Optional[ArbPlan] = None,
           kinds: Tuple[str, str] = ("v3", "v3")) -> Any:
    plan = plan or _mkplan(*kinds)
    guards = _good_guards(*kinds) if guards is None else guards
    return SimpleNamespace(calldata=encode_execute_arb_guarded(plan, guards), sim_calldata=encode_execute_arb_calldata(sim_plan or plan), plan=plan)


def _ok(pr: Any) -> Tuple[bool, str]:
    return _validate(None, pr)


def test_fix1_validator_rejects_wrong_selectors():
    pr = _pr_of()
    assert _ok(SimpleNamespace(calldata=pr.sim_calldata, sim_calldata=pr.sim_calldata))[0] is False
    assert _ok(SimpleNamespace(calldata=pr.calldata, sim_calldata=pr.calldata))[0] is False
    assert _ok(SimpleNamespace(calldata=pr.calldata, sim_calldata=None))[0] is False
    assert _ok(SimpleNamespace(calldata=None, sim_calldata=pr.sim_calldata))[0] is False
    assert _ok(SimpleNamespace(calldata="0x38c73b70", sim_calldata=pr.sim_calldata))[0] is False
    assert _ok(SimpleNamespace(calldata=pr.calldata + "00", sim_calldata=pr.sim_calldata))[0] is False
    assert _ok(SimpleNamespace(calldata="0x" + "zz" * 40, sim_calldata=pr.sim_calldata))[0] is False
    assert _ok(SimpleNamespace(calldata=pr.calldata[2:], sim_calldata=pr.sim_calldata))[0] is False


def test_fix1_validator_enforces_one_to_four_guards():
    assert _ok(_pr_of(guards=[]))[0] is False
    five = _good_guards("v2", "v2") + [PoolGuard(kind=2, target=S.POOL_A, lo=1, hi=1)]
    good, why = _ok(_pr_of(guards=five, kinds=("v2", "v2")))
    assert good is False


def test_fix1_validator_rejects_a_fifth_duplicate_guard():
    four = _good_guards("v2", "v2")
    assert _ok(_pr_of(guards=four, kinds=("v2", "v2"))) == (True, "")
    good, why = _ok(_pr_of(guards=four + [four[0]], kinds=("v2", "v2")))
    assert good is False and "between 1 and 4" in why, why


@pytest.mark.parametrize("field,value", [("amount_in", 24_999_999), ("min_profit", 8), ("deadline", 1_790_000_101), ("max_block_number", 77_000_101),
                                         ("direction", 0), ("token_quote", WETH_ADDR), ("token_base", USDG_ADDR),
                                         ("leg_a", LegSpec(kind="v3", pool=S.POOL_B).encode()), ("leg_b", LegSpec(kind="v3", pool=S.POOL_A).encode())])
def test_fix1_validator_rejects_every_plan_field_that_differs_from_sim_calldata(field, value):
    base = _mkplan()
    altered = _mkplan(**{field: value})
    pr = SimpleNamespace(calldata=encode_execute_arb_guarded(altered, _good_guards()), sim_calldata=encode_execute_arb_calldata(base))
    good, why = _ok(pr)
    assert good is False and ("mismatch" in why or "guard" in why), (field, why)


def test_fix1_validator_requires_per_leg_coverage_and_rejects_extras():
    g = _good_guards()
    assert _ok(_pr_of(guards=g[:1]))[0] is False
    assert _ok(_pr_of(guards=g[1:]))[0] is False
    assert _ok(_pr_of(guards=g + [PoolGuard(kind=2, target="0x" + "99" * 20, lo=1, hi=1)]))[0] is False
    gv2 = _good_guards("v2", "v3")
    assert _ok(_pr_of(guards=gv2[:1] + gv2[2:], kinds=("v2", "v3")))[0] is False
    assert _ok(_pr_of(guards=gv2[1:], kinds=("v2", "v3")))[0] is False
    wrong_kind = [PoolGuard(kind=2, target=S.POOL_A, lo=3, hi=3), PoolGuard(kind=2, target=S.POOL_A, lo=3, hi=3)]
    assert _ok(_pr_of(guards=wrong_kind))[0] is False
    v2_as_v3 = [PoolGuard(kind=2, target=S.POOL_A, lo=3, hi=3), g[1]]
    assert _ok(_pr_of(guards=v2_as_v3, kinds=("v2", "v3")))[0] is False


def test_fix1_validator_v4_legs_need_the_poolmanager_guard_with_the_legs_pool_id():
    kinds = ("v4", "v3")
    assert _ok(_pr_of(kinds=kinds)) == (True, "")
    g = _good_guards(*kinds)
    other_pid = "0x" + "ab" * 32
    bad_pid = [PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, pool_id=other_pid, lo=444, hi=444), g[1]]
    assert _ok(_pr_of(guards=bad_pid, kinds=kinds))[0] is False
    bad_target = [PoolGuard(kind=3, target=S.POOL_A, pool_id=_v4_pool_id(), lo=444, hi=444), g[1]]
    assert _ok(_pr_of(guards=bad_target, kinds=kinds))[0] is False
    as_kind2 = [PoolGuard(kind=2, target=V4_POOL_MANAGER_ADDRESS, lo=444, hi=444), g[1]]
    assert _ok(_pr_of(guards=as_kind2, kinds=kinds))[0] is False


def test_fix1_validator_rejects_a_non_exact_guard_in_any_position():
    for pos in range(2):
        gs = _good_guards()
        gs[pos] = PoolGuard(kind=2, target=gs[pos].target, lo=gs[pos].lo, hi=gs[pos].hi + 1)
        good, why = _ok(_pr_of(guards=gs))
        assert good is False and "lo != hi" in why, (pos, why)
    gs = _good_guards("v2", "v3")
    gs[1] = PoolGuard(kind=1, target=S.POOL_A, which=1, lo=0, hi=2**255)
    assert _ok(_pr_of(guards=gs, kinds=("v2", "v3")))[0] is False


def test_fix1_validator_unknown_leg_kinds_fail_closed():
    weird = _mkplan(leg_a=b"\x01" * 50)
    pr = SimpleNamespace(calldata=encode_execute_arb_guarded(weird, _good_guards()[1:]), sim_calldata=encode_execute_arb_calldata(weird))
    assert _ok(pr)[0] is False
    v2_bad_kind = _mkplan(leg_a=(1).to_bytes(32, "big") + b"\x00" * 64)
    pr = SimpleNamespace(calldata=encode_execute_arb_guarded(v2_bad_kind, _good_guards()[1:]), sim_calldata=encode_execute_arb_calldata(v2_bad_kind))
    assert _ok(pr)[0] is False


def _fix1_fallback_run(tmp_path: Path, monkeypatch: Any, src: str, fault: Any) -> Dict[str, Any]:
    sub = tmp_path / src
    sub.mkdir(parents=True, exist_ok=True)
    e = S.Env(sub, mp=monkeypatch)
    node = node_for()
    over: Dict[str, Any] = dict(nonce_local=True, head_provider=(lambda: None))
    if src == "provider":
        over["submitter_head_source"] = "provider"
    r = mk(e, "refuse", node, flag=False, **over)
    orig = node.post
    state = {"n": 0}

    def post(p: Dict[str, Any]) -> Any:
        if p["method"] == "eth_blockNumber" and r._pre_charge._limits is not None:
            state["n"] += 1
            out = fault(state["n"], p)
            if out is not None:
                return out
        return orig(p)

    node.post = post
    r.startup()
    t0 = e.clock.monotonic()
    r.process_order(G.lag_order(n=S.L2_HEAD, idx=1, guard_observed=V3_OBS))
    res = dict(halted=r.submitter.halted, exit=r.exit_code, out=outcomes(r), attempts=state["n"], slept=round(e.clock.monotonic() - t0, 6),
               fast_skip=r.m.skipped_fast_rate_limited, rpc_errors=r.m.rpc_errors)
    r.finish()
    return res


def _fix1_transport(n_failures: int) -> Any:
    return lambda k, p: TransportResult(None, None, "ConnectionError") if k <= n_failures else None


@pytest.mark.parametrize("n_failures", [0, 1, 2, 3, 4])
def test_fix1_head_read_retries_exactly_like_read(tmp_path, monkeypatch, n_failures):
    a = _fix1_fallback_run(tmp_path, monkeypatch, "rpc", _fix1_transport(n_failures))
    b = _fix1_fallback_run(tmp_path, monkeypatch, "provider", _fix1_transport(n_failures))
    assert a == b, f"rpc={a} provider={b}"
    assert a["attempts"] == min(n_failures + 1, ls.READ_RETRIES + 1)
    if n_failures <= ls.READ_RETRIES:
        assert a["halted"] is None and a["out"] == ["refused_at_send_raw"]
        assert a["slept"] == pytest.approx(n_failures * ls.READ_RETRY_SLEEP_S)
    else:
        assert a["halted"] == "read_error" and a["slept"] == pytest.approx(ls.READ_RETRIES * ls.READ_RETRY_SLEEP_S)


def test_fix1_head_read_http_and_rpc_errors_retry_but_malformed_and_refused_do_not(tmp_path, monkeypatch):
    def http500(k: int, p: Dict[str, Any]) -> Any:
        return TransportResult(500, {"jsonrpc": "2.0", "id": p["id"], "result": "0x1"}, None) if k == 1 else None

    def rpcerr(k: int, p: Dict[str, Any]) -> Any:
        return TransportResult(200, {"jsonrpc": "2.0", "id": p["id"], "error": {"code": -32000, "message": "busy"}}, None) if k == 1 else None

    def bad_id(k: int, p: Dict[str, Any]) -> Any:
        return TransportResult(200, {"jsonrpc": "2.0", "id": p["id"] + 999, "result": "0x1"}, None) if k == 1 else None

    def negative(k: int, p: Dict[str, Any]) -> Any:
        return TransportResult(200, {"jsonrpc": "2.0", "id": p["id"], "result": "0xzz"}, None) if k == 1 else None

    for name, fault, want_attempts, want_halt in (("http500", http500, 2, None), ("rpcerr", rpcerr, 2, None), ("bad_id", bad_id, 1, "read_error"),
                                                  ("bad_hex", negative, 1, "read_error")):
        a = _fix1_fallback_run(tmp_path / name, monkeypatch, "rpc", fault)
        b = _fix1_fallback_run(tmp_path / (name + "_p"), monkeypatch, "provider", fault)
        assert a == b, (name, a, b)
        assert a["attempts"] == want_attempts and a["halted"] == want_halt, (name, a)


def test_fix1_calls_needed_values(tmp_path, monkeypatch):
    got = {}
    for mode in ("refuse", "live"):
        for flag in (False, True):
            sub = tmp_path / f"{mode}{int(flag)}"
            sub.mkdir()
            e = S.Env(sub, mp=monkeypatch)
            node = node_for()
            r = mk(e, mode, node, flag=flag)
            got[(mode, flag)] = r._calls_needed()
            r.finish()
    assert got[("refuse", True)] - got[("refuse", False)] == 4 and got[("live", True)] == got[("live", False)], got


def test_fix1_gas_cache_stamps_the_request_time_not_the_response_time():
    node = S.FakeNode(gas_price=33_000_000)
    clock = ls.SimClock(mono=1000.0)
    orig = node.post

    def slow(p: Dict[str, Any]) -> Any:
        clock.sleep(1.5)
        return orig(p)

    node.post = slow
    c = lr.GasPriceCache(ls.Reader(node), clock=clock)
    assert c.refresh() == 33_000_000
    val, age = c.get_gas_price_with_age()
    assert val == 33_000_000 and age == pytest.approx(1.5), f"age right after a 1.5 s read: {age}"
    clock.sleep(0.499)
    assert c.get_gas_price_with_age()[1] < lr.GAS_PRICE_TTL_S
    clock.sleep(0.001)
    assert c.get_gas_price_with_age()[1] >= lr.GAS_PRICE_TTL_S


def test_fix1_refuse_survives_an_exploding_guard_evaluation(env):
    node = node_for()
    r = mk(env, "refuse", node)

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("bug in the evaluation")

    r._eval_v2_guards = boom
    r.startup()
    r.process_order(order(1))
    try:
        assert outcomes(r) == ["refused_at_send_raw"] and r.m.fp_submitted == 1
        assert {k: v for k, v in r.m.v2_shadow_table.items() if v} == {"guard_eval_error": 1}
    finally:
        r.finish()


def test_fix1_summary_has_gate_skipped_and_rejection_counts_only_where_they_belong(env):
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    r.process_order(order(1))
    rebuild_with_guards(r, lambda gs: [PoolGuard(kind=g.kind, target=g.target, lo=0, hi=2**255, pool_id=g.pool_id, which=g.which) for g in gs])
    r.process_order(order(2, amount=24_000_000))
    r.finish()
    s = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert s["fast_path"]["gate_skipped"] == 1 and s["fast_path"]["gate_ok"] == 0
    assert s["rejections"]["plan"]["v2_guard_check_failed"] == 1 and r.m.v2_guard_check_failed == 1
    assert s["latest_gate_classes"]["OK_PROFIT"] == 1
    sub = Path(str(env.tmp) + "_off")
    sub.mkdir()
    e2 = S.Env(sub, mp=env.mp)
    r2 = mk(e2, "refuse", node_for(), flag=False)
    r2.startup()
    r2.process_order(order(1))
    r2.finish()
    s2 = json.loads((r2.out_dir / "runner_summary.json").read_text())
    assert "gate_skipped" not in s2["fast_path"] and s2["fast_path"]["gate_ok"] == 1


# ======================================================================================================== FIX2 WITNESS TESTS (F-series mutants)

@pytest.mark.parametrize("case", [
    ("calldata selector wrong", "selector"),
    ("sim selector wrong", "selector"),
    ("zero guards", "count"),
    ("five guards", "count"),
    ("lo != hi", "lo_ne_hi"),
    ("leg b uncovered", "leg_coverage"),
    ("extra guard", "extra_guard"),
    ("kind3 wrong target", "v4_target"),
    ("plan field differs", "plan_mismatch"),
    ("truncated calldata", "decode_error"),
    ("trailing byte", "decode_error"),
    ("unknown leg", "leg_coverage"),
    ("v4 wrong pool id", "leg_coverage"),
], ids=lambda c: c[0])
def test_fix2_classifier_maps_validator_messages(case):
    name, want = case
    g = _good_guards()
    pr = _pr_of()
    base = _mkplan()
    alt = _mkplan(amount_in=24_999_999)
    weird = _mkplan(leg_a=b"\x01" * 50)
    gg4 = _good_guards("v4", "v3")
    made: Dict[str, Any] = {
        "calldata selector wrong": SimpleNamespace(calldata=pr.sim_calldata, sim_calldata=pr.sim_calldata),
        "sim selector wrong": SimpleNamespace(calldata=pr.calldata, sim_calldata=pr.calldata),
        "zero guards": _pr_of(guards=[]),
        "five guards": _pr_of(guards=_good_guards("v2", "v2") + [PoolGuard(kind=2, target=S.POOL_A, lo=1, hi=1)], kinds=("v2", "v2")),
        "lo != hi": _pr_of(guards=[PoolGuard(kind=2, target=g[0].target, lo=1, hi=2), g[1]]),
        "leg b uncovered": _pr_of(guards=g[:1]),
        "extra guard": _pr_of(guards=g + [PoolGuard(kind=2, target="0x" + "99" * 20, lo=1, hi=1)]),
        "kind3 wrong target": _pr_of(guards=g + [PoolGuard(kind=3, target=S.POOL_A, pool_id="0x" + "ab" * 32, lo=1, hi=1)]),
        "plan field differs": SimpleNamespace(calldata=encode_execute_arb_guarded(alt, g), sim_calldata=encode_execute_arb_calldata(base)),
        "truncated calldata": SimpleNamespace(calldata=pr.calldata[:10 + 64 * 3], sim_calldata=pr.sim_calldata),
        "trailing byte": SimpleNamespace(calldata=pr.calldata + "00", sim_calldata=pr.sim_calldata),
        "unknown leg": SimpleNamespace(calldata=encode_execute_arb_guarded(weird, g[1:]), sim_calldata=encode_execute_arb_calldata(weird)),
        "v4 wrong pool id": _pr_of(guards=[PoolGuard(kind=3, target=V4_POOL_MANAGER_ADDRESS, pool_id="0x" + "ab" * 32, lo=444, hi=444), gg4[1]],
                                   kinds=("v4", "v3")),
    }
    good, why = _ok(made[name])
    assert good is False, name
    assert lr.LiveRunner._classify_v2_guard_fail_reason(why) == want, (name, want, why)


_FAIL_CASES: List[Tuple[str, Any]] = [
    ("lo_ne_hi", lambda gs: [PoolGuard(kind=g.kind, target=g.target, lo=0, hi=2**255, pool_id=g.pool_id, which=g.which) for g in gs]),
    ("leg_coverage", lambda gs: gs[1:]),
    ("extra_guard", lambda gs: gs + [PoolGuard(kind=2, target="0x" + "99" * 20, lo=1, hi=1)]),
    ("count", lambda gs: gs + [gs[0], gs[0], gs[0]]),
    ("v4_target", lambda gs: gs + [PoolGuard(kind=3, target=S.POOL_A, pool_id="0x" + "ab" * 32, lo=1, hi=1)]),
]


@pytest.mark.parametrize("mode", ["live", "refuse"])
def test_fix2_m1_validator_failures_rejected_counted_and_exported(env, mode):
    node = node_for()
    r = mk(env, mode, node)
    r.startup()
    holder: Dict[str, Any] = {}

    orig = r._build_plan

    def build(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        fn = holder.get("fn")
        if not pr.ok or fn is None:
            return pr
        d = decode_execute_arb_guarded_calldata(pr.calldata)
        plan = ArbPlan(leg_a=bytes.fromhex(d["legA"][2:]), leg_b=bytes.fromhex(d["legB"][2:]), token_quote=d["tokenQuote"], token_base=d["tokenBase"],
                       direction=d["direction"], amount_in=d["amountIn"], min_profit=d["minProfit"], deadline=d["deadline"],
                       max_block_number=d["maxBlockNumber"])
        gs = [PoolGuard(kind=g["kind"], target=g["target"], lo=g["lo"], hi=g["hi"], pool_id=g["poolId"], which=g["which"]) for g in d["guards"]]
        pr.calldata = encode_execute_arb_guarded(plan, fn(gs))
        return pr

    r._build_plan = build

    for i, (_cat, fn) in enumerate(_FAIL_CASES, start=1):
        holder["fn"] = fn
        r.process_order(order(i))
    n = len(_FAIL_CASES)
    try:
        assert outcomes(r) == ["rejected_plan"] * n
        assert r.m.sent == 0 and r.m.signed == 0
        assert r.m.v2_gate_skipped == 0 and sims(r) == []
        assert dict(r.m.v2_guard_check_failed_by_reason) == {c: 1 for c, _ in _FAIL_CASES}
        assert r.m.v2_guard_check_failed == n == r.m.rej_plan["v2_guard_check_failed"] == sum(r.m.v2_guard_check_failed_by_reason.values())
        p_j = r.out_dir / "runner_orders.jsonl"
        rows = [json.loads(x) for x in p_j.read_text().splitlines()]
        assert [x["reason_category"] for x in rows] == [c for c, _ in _FAIL_CASES]
        assert all(x["code"] == "v2_guard_check_failed" and x["stage"] == "fast_path" and x["detail"] for x in rows)
    finally:
        r.finish()
        s = json.loads((r.out_dir / "runner_summary.json").read_text())
    assert s["v2_guard_check_failed"] == n and s["v2_guard_check_failed_by_reason"] == {c: 1 for c, _ in _FAIL_CASES}
    assert s["rejections"]["plan"]["v2_guard_check_failed"] == n and s["v2_gate_skipped"] == 0


def test_fix2_m2_live_on_sim_record_written_before_send(env):
    node = node_for()
    send = S.FakeSend(node)
    r = mk(env, "live", node, send=send)
    seen: Dict[str, Any] = {}

    def on_send(raw: bytes) -> None:
        p = r.out_dir / "simulate.jsonl"
        seen["rows"] = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    send.on_send = on_send
    r.startup()
    r.process_order(order(1))
    try:
        assert r.m.sent == 1 and len(seen.get("rows", [])) == 1
        row = seen["rows"][0]
        assert row["class"] == "GATE_SKIPPED_V2_GUARD" and row["sim_at_latest"] is None and row["sim_block"] is None
        assert len(sims(r)) == 1
    finally:
        r.finish()


def test_fix2_m2_sim_record_exists_when_submit_raises(env):
    node = node_for()
    r = mk(env, "live", node)
    r.startup()

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("submit exploded")

    r._submit = boom
    with pytest.raises(RuntimeError, match="submit exploded"):
        r.process_order(order(1))
    try:
        assert len(sims(r)) == 1 and sims(r)[0]["class"] == "GATE_SKIPPED_V2_GUARD"
        assert len(r.send.payloads) == 0
    finally:
        r.finish()


@pytest.mark.parametrize("mode,expected", [("live", ["write", "submit"]), ("refuse", ["submit", "write"])])
def test_fix2_m2_call_order_live_before_submit_refuse_after(env, mode, expected):
    node = node_for()
    r = mk(env, mode, node)
    r.startup()
    calls: List[str] = []
    ow, os_ = r._write_sim_record, r._submit

    def w(*a: Any, **k: Any) -> Any:
        calls.append("write")
        return ow(*a, **k)

    def s(*a: Any, **k: Any) -> Any:
        calls.append("submit")
        return os_(*a, **k)

    r._write_sim_record, r._submit = w, s
    r.process_order(order(1))
    try:
        assert calls == expected
    finally:
        r.finish()


def test_fix2_m2_minor1_margin_skipped_order_still_has_sim_record(env):
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    orig = r._build_plan

    def slow(*a: Any, **k: Any) -> Any:
        pr = orig(*a, **k)
        env.clock.sleep(2.0)
        return pr

    r._build_plan = slow
    r.process_order(order(1))
    try:
        assert outcomes(r) == ["skipped_window_margin"] and r.m.sent == 0
        assert len(sims(r)) == 1
        assert sims(r)[0]["class"] == "GATE_SKIPPED_V2_GUARD"
    finally:
        r.finish()


def test_fix2_failopen_sim_record_write_error_fails_closed(env):
    node = node_for()
    r = mk(env, "live", node)
    r.startup()

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("disk full")

    r._write_sim_record = boom
    with pytest.raises(OSError):
        r.process_order(order(1))
    try:
        assert len(r.send.payloads) == 0 and r.m.sent == 0 and r.m.signed == 0
        assert r.submitter.in_flight is None and r.submitter.halted is None
        assert r.ledger is not None and r.ledger.in_flight() == []
    finally:
        r.finish()


def _run_test_gate_failure(env: Any, how: str) -> Tuple[Any, Dict[str, Any]]:
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    if how == "transport":
        node.call_transport_error = "ConnectionError"
    else:
        exc = {"runtime": RuntimeError("bug in the gate call"), "ratelimit": fast_read.FastRateLimited("429"),
               "rpcerror": ls.RpcError("rpc down", kind="transport")}[how]

        def raising(*a: Any, **k: Any) -> Any:
            raise exc

        r._simulate = raising
    r.process_order(order(1))
    r.finish()
    s = json.loads((r.out_dir / "runner_summary.json").read_text())
    return r, s


@pytest.mark.parametrize("how", ["transport", "runtime", "ratelimit", "rpcerror"])
def test_fix2_m3_gate_error_counter_exported_no_cell_moves(env, how):
    r, s = _run_test_gate_failure(env, how)
    assert outcomes(r) == ["refused_at_send_raw"]
    assert s["v2_shadow_gate_error"] == 1 and r.m.v2_shadow_gate_error == 1
    assert all(v == 0 for v in s["v2_shadow_table"].values()), s["v2_shadow_table"]
    assert s["v2_guard_check_failed"] == 0 and s["v2_guard_check_failed_by_reason"] == {} and s["v2_gate_skipped"] == 1


def test_fix2_m3_measured_order_lands_in_exactly_one_bucket(env):
    node = node_for()
    r = mk(env, "refuse", node)
    r.startup()
    real = r._simulate
    mode = {"i": 0}

    def sim(*a: Any, **k: Any) -> Any:
        mode["i"] += 1
        if mode["i"] == 2:
            raise RuntimeError("gate bug")
        return real(*a, **k)

    r._simulate = sim
    for i in (1, 2, 3):
        r.process_order(order(i))
    r.finish()
    s = json.loads((r.out_dir / "runner_summary.json").read_text())
    cells = sum(s["v2_shadow_table"].values())
    assert cells + s["v2_shadow_gate_error"] == 3 and s["v2_shadow_gate_error"] == 1


def test_fix2_m3_new_summary_keys_only_when_switch_on(env):
    keys = ("v2_gate_skipped", "v2_guard_check_failed", "v2_guard_check_failed_by_reason", "v2_shadow_gate_error", "v2_shadow_table")
    res = {}
    for flag in (False, True):
        sub = Path(str(env.tmp) + ("_on" if flag else "_off"))
        sub.mkdir()
        e = S.Env(sub, mp=env.mp)
        r = mk(e, "refuse", node_for(), flag=flag)
        r.startup()
        r.process_order(order(1))
        r.finish()
        s = json.loads((r.out_dir / "runner_summary.json").read_text())
        res[flag] = {k: (k in s) for k in keys}
    assert not any(res[False].values())
    assert all(res[True].values())


@pytest.mark.parametrize("how,cls", [("runtime", "GATE_ERROR"), ("ratelimit", "GATE_ERROR"), ("rpcerror", "RPC_ERROR"), ("transport", "RPC_ERROR")])
def test_fix2_m4_failed_gate_never_labelled_gate_skipped(env, how, cls):
    r, _ = _run_test_gate_failure(env, how)
    rec = sims(r)[-1]
    assert rec["class"] == cls
    assert rec["sim_at_latest"] is not None and rec["sim_at_latest"]["class"] == cls
    assert rec["class"] != "GATE_SKIPPED_V2_GUARD"
    assert "guard_eval" in rec and "guard_all_pass" in rec
    if how != "transport":
        assert rec["reason"].startswith("gate call error")


def test_fix2_m4_live_record_of_skipped_gate_keeps_label(env):
    node = node_for()
    r = mk(env, "live", node)
    r.startup()
    r.process_order(order(1))
    try:
        rec = sims(r)[-1]
        assert rec["class"] == "GATE_SKIPPED_V2_GUARD" and rec["sim_at_latest"] is None
        assert "guard_eval" not in rec
    finally:
        r.finish()


def test_fix2_m4_dead_code_and_dangling_sim_record_are_gone():
    tree = ast.parse(Path(lr.__file__).read_text())
    fn = None
    for c in tree.body:
        if isinstance(c, ast.ClassDef) and c.name == "LiveRunner":
            for f in c.body:
                if isinstance(f, ast.FunctionDef) and f.name == "_fast_tail_v2_guard":
                    fn = f
                    break
    assert fn is not None
    assigned = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assert "sim_record" not in assigned
    for n in ast.walk(fn):
        if isinstance(n, ast.If) and isinstance(n.test, ast.BoolOp) and any(isinstance(v, ast.Constant) and v.value is False for v in n.test.values):
            raise AssertionError(f"dead `if False and ...` branch at line {n.lineno}")
    assert "if False and gate.cls" not in Path(lr.__file__).read_text()


def test_fix2_m5_head_source_branch_ast_structure():
    tree = ast.parse(Path(ls.__file__).read_text())
    fn = None
    for c in tree.body:
        if isinstance(c, ast.ClassDef) and c.name == "LiveSubmitter":
            for f in c.body:
                if isinstance(f, ast.FunctionDef) and f.name == "_submit_locked":
                    fn = f
                    break
    assert fn is not None
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try) and any("head_source()" in ast.unparse(x) for x in n.body)]
    assert len(tries) == 1
    t = tries[0]
    assert [ast.unparse(h.type) for h in t.handlers] == ["PassThroughSkip", "RpcError"]
    assert len(t.handlers[0].body) == 1 and isinstance(t.handlers[0].body[0], ast.Raise) and t.handlers[0].body[0].exc is None
    seg = ast.unparse(t)
    assert "import" not in seg and "__module__" not in seg and "isinstance" not in seg

