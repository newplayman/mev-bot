#!/usr/bin/env python3
"""tools/live/test_guard_gate.py -- Tests for execution-side speed-up features:
F1: --v2-guard-replaces-gate {off, on}
F2: --submitter-head-source {rpc, provider}
F3: --gas-price-cache {sync, background}
"""
from __future__ import annotations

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
from tools.live.live_submitter import SubmitterHalted, TransportResult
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
            raise RuntimeError("head read failed")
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
