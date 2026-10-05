#!/usr/bin/env python3
"""
tools/live/test_live_runner_v2.py -- Tests for ArbExecutorV2 runner behavior:
1. Final gate & fast-path gate simulate using un-guarded executeArb (0x5e24f239).
2. Live submission transmits guarded calldata (0x38c73b70).
3. simulate.jsonl records keccak8 of both calldatas in v2 mode.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from eth_account.typed_transactions import TypedTransaction
from hexbytes import HexBytes
from eth_utils import keccak

from tools.live import live_runner as lr
from tools.live.arbplan import EXECUTE_ARB_SELECTOR, EXECUTE_ARB_GUARDED_SELECTOR
from tools.live.build_pins import load_build_pins
from tools.live.test_live_runner import read_jsonl, summary
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, POOL_A, POOL_B, make_order,
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


def _v2_guards() -> List[Dict[str, Any]]:
    return [
        {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
    ]


def test_v2_gate_simulates_with_execute_arb_and_submits_guarded(env):
    """Under --executor-version v2, simulate uses executeArb (0x5e24f239),

    while signed submission uses executeArbGuarded (0x38c73b70).
    simulate.jsonl records keccak8 for both calldatas.
    """
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.auto_receipt = True
    node.receipt_profit = 300_000
    send = FakeSend(node)

    r = env.runner("live", node, send=send, max_rpc_calls=500, executor_version="v2")
    env.write_orders(make_order(idx=1, guard_observed=_v2_guards()))
    r.startup()
    r.process_order(make_order(idx=1, guard_observed=_v2_guards()))

    assert r.m.sent == 1
    assert len(send.payloads) == 1

    # Check eth_call during simulation was executeArb (0x5e24f239)
    exec_calls = [
        c for c in node.calls
        if c["method"] == "eth_call"
        and c["params"][0].get("data", "")[:10] not in ("0x8da5cb5b", "0x5c975abb")
        and c["params"][0].get("to", "").lower() == node.executor.lower()
    ]
    assert len(exec_calls) >= 1
    for call in exec_calls:
        call_data = call["params"][0]["data"]
        assert call_data.startswith(EXECUTE_ARB_SELECTOR), (
            f"Expected gate eth_call to use {EXECUTE_ARB_SELECTOR}, got {call_data[:10]}"
        )
        assert not call_data.startswith(EXECUTE_ARB_GUARDED_SELECTOR)

    # Check submitted transaction calldata was executeArbGuarded (0x38c73b70)
    raw_tx = send.payloads[0]["params"][0]
    tt = TypedTransaction.from_bytes(HexBytes(raw_tx))
    tx_data = "0x" + bytes(tt.as_dict()["data"]).hex()
    assert tx_data.startswith(EXECUTE_ARB_GUARDED_SELECTOR), (
        f"Expected submitted tx to use {EXECUTE_ARB_GUARDED_SELECTOR}, got {tx_data[:10]}"
    )

    # Check simulate.jsonl contains both keccak8 values matching actual calldatas
    sim_records = read_jsonl(r.out_dir / "simulate.jsonl")
    assert len(sim_records) >= 1
    rec = sim_records[0]
    assert "calldata_guarded_keccak8" in rec
    assert "calldata_sim_keccak8" in rec
    assert "guarded_calldata_keccak8" in rec
    assert "sim_calldata_keccak8" in rec

    expected_guarded_k8 = bytes(keccak(bytes.fromhex(tx_data[2:]))).hex()[:8]
    expected_sim_k8 = bytes(keccak(bytes.fromhex(exec_calls[-1]["params"][0]["data"][2:]))).hex()[:8]
    assert rec["calldata_guarded_keccak8"] == expected_guarded_k8
    assert rec["calldata_sim_keccak8"] == expected_sim_k8
    assert expected_guarded_k8 != expected_sim_k8


def test_v2_fast_path_gate_simulates_with_execute_arb(env):
    """Under --executor-version v2 --live-fast-path, gate eth_call uses executeArb."""
    pins = load_build_pins(version="v2")
    node = FakeNode(estimate=600_000, runtime_code=pins.runtime)
    node.auto_receipt = True
    node.receipt_profit = 300_000
    send = FakeSend(node)

    r = env.runner(
        "live",
        node,
        send=send,
        max_rpc_calls=500,
        executor_version="v2",
        live_fast_path=True,
    )
    env.write_orders(make_order(idx=1, guard_observed=_v2_guards()))
    r.startup()
    r.process_order(make_order(idx=1, guard_observed=_v2_guards()))

    assert r.m.sent == 1
    assert len(send.payloads) == 1

    exec_calls = [
        c for c in node.calls
        if c["method"] == "eth_call"
        and c["params"][0].get("data", "")[:10] not in ("0x8da5cb5b", "0x5c975abb")
        and c["params"][0].get("to", "").lower() == node.executor.lower()
    ]
    assert len(exec_calls) >= 1
    for call in exec_calls:
        call_data = call["params"][0]["data"]
        assert call_data.startswith(EXECUTE_ARB_SELECTOR)
        assert not call_data.startswith(EXECUTE_ARB_GUARDED_SELECTOR)

    # Check submitted transaction calldata was executeArbGuarded
    raw_tx = send.payloads[0]["params"][0]
    tt = TypedTransaction.from_bytes(HexBytes(raw_tx))
    tx_data = "0x" + bytes(tt.as_dict()["data"]).hex()
    assert tx_data.startswith(EXECUTE_ARB_GUARDED_SELECTOR)
