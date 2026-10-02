"""Witness tests for mutation SURVIVORS found in the r20/v2-integration review (8dfde29).

Every test here PASSES and FAILS under the mutant named in its docstring, i.e. it is the missing test.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from tools.live import deploy_executor as de
from tools.live import live_runner as lr
from tools.live.arbplan import (
    EXECUTE_ARB_SELECTOR, POOL_MANAGER, ArbPlan, LegSpec, build_guards_for_plan, encode_execute_arb,
)
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.build_pins import load_build_pins
from tools.live.governor import USDG_ADDR, WETH_ADDR, GovernorConfig
from tools.live.limits import load_live_limits

REPO = Path(__file__).resolve().parent.parent.parent

POOL_V2 = "0x1111111111111111111111111111111111111111"
POOL_V3 = "0x2222222222222222222222222222222222222222"


def _plan(leg_a: bytes, leg_b: bytes) -> ArbPlan:
    return ArbPlan(leg_a=leg_a, leg_b=leg_b, token_quote=USDG_ADDR, token_base=WETH_ADDR, direction=1, amount_in=10**6,
                   min_profit=1, deadline=2_000_000_000, max_block_number=80_000_000)


def _keccak(b: bytes) -> str:
    from eth_utils import keccak
    return "0x" + keccak(b).hex()


# --- kills B01..B04 (builder accepts lo != hi) and any wrong value/which mapping --------------------------------------
def test_builder_guards_are_exact_state_lo_eq_hi_and_mapped_correctly():
    p = _plan(LegSpec(kind="v2", pool=POOL_V2, fee_bps=30).encode(), LegSpec(kind="v3", pool=POOL_V3).encode())
    g = build_guards_for_plan(p, [{"pool": POOL_V2, "reserve0": 111, "reserve1": 222}, {"pool": POOL_V3, "value": 333}],
                              algebra_pools=frozenset())
    assert [(x.kind, x.target.lower(), x.which, x.lo, x.hi) for x in g] == [
        (1, POOL_V2, 0, 111, 111), (1, POOL_V2, 1, 222, 222), (2, POOL_V3, 0, 333, 333)]
    v4 = LegSpec(kind="v4", token0=WETH_ADDR, token1=USDG_ADDR, fee=3000, tick_spacing=60).encode()
    pid = _keccak(v4)
    g4 = build_guards_for_plan(_plan(LegSpec(kind="v3", pool=POOL_V3).encode(), v4),
                               [{"pool": POOL_V3, "value": 5}, {"pool": pid, "kind": 3, "value": 444}], algebra_pools=frozenset())
    assert [(x.kind, x.lo, x.hi) for x in g4] == [(2, 5, 5), (3, 444, 444)]
    assert g4[1].target.lower() == POOL_MANAGER.lower() and g4[1].pool_id_hex == pid


# --- hardening of the V4 wrong-pool fallback (W01); fails on 8dfde29 as an xfail-documented BUG -------------------------
def test_v4_v4_missing_second_observation_must_return_none():
    la = LegSpec(kind="v4", token0=WETH_ADDR, token1=USDG_ADDR, fee=3000, tick_spacing=60).encode()
    lb = LegSpec(kind="v4", token0=WETH_ADDR, token1=USDG_ADDR, fee=500, tick_spacing=10).encode()
    assert build_guards_for_plan(_plan(la, lb), [{"pool": _keccak(la), "kind": 3, "value": 111}], algebra_pools=frozenset()) is None


# --- kills R04 (runner does not forward sim_calldata to the signer) ---------------------------------------------------
def test_runner_v2_signer_refuses_when_gate_plan_differs_from_signed_plan(tmp_path, monkeypatch):
    from tools.live._live_run_test_support import Env, FakeNode, FakeSend, make_order, POOL_A, POOL_B

    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=600_000, runtime_code=load_build_pins(version="v2").runtime)
    node.auto_receipt, node.receipt_profit = True, 300_000
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500, executor_version="v2")
    guards = [{"pool": POOL_A, "kind": 2, "value": 10**18}, {"pool": POOL_B, "kind": 2, "value": 2 * 10**18}]
    env.write_orders(make_order(idx=1, guard_observed=guards))
    r.startup()
    orig = r._build_plan

    def tampered(*a, **k):
        pr = orig(*a, **k)
        if not pr.ok:
            return pr
        p = pr.plan
        bad = encode_execute_arb(p.leg_a, p.leg_b, p.token_quote, p.token_base, p.direction, p.amount_in, p.min_profit + 1,
                                 p.deadline, p.max_block_number)  # what the gate "saw" != what would be signed
        return dataclasses.replace(pr, sim_calldata=bad)

    monkeypatch.setattr(r, "_build_plan", tampered)
    r.process_order(make_order(idx=1, guard_observed=guards))
    assert r.m.sent == 0 and send.payloads == []


# --- kills R07 (rehearsal path w/o quote block simulates the GUARDED calldata) -----------------------------------------
def test_runner_v2_no_quote_block_rehearsal_simulates_unguarded_calldata(tmp_path, monkeypatch):
    from tools.live._live_run_test_support import Env, FakeNode, make_order, POOL_A, POOL_B

    env = Env(tmp_path, mp=monkeypatch)
    node = FakeNode(estimate=600_000)
    r = env.runner("simulate", node, max_rpc_calls=500, executor_version="v2")
    guards = [{"pool": POOL_A, "kind": 2, "value": 10**18}, {"pool": POOL_B, "kind": 2, "value": 2 * 10**18}]
    o = make_order(idx=1, guard_observed=guards)
    o.pop("detected_at_block", None)
    o.pop("quote_block_number_used", None)
    env.write_orders(o)
    r.startup()
    r.process_order(o)
    sims = [c for c in node.calls if c["method"] in ("eth_call", "eth_estimateGas")
            and c["params"][0].get("data", "").startswith(("0x5e24f239", "0x38c73b70"))]
    assert sims, "no simulation reached the node"
    assert all(c["params"][0]["data"].startswith(EXECUTE_ARB_SELECTOR) for c in sims)


# --- kills G01 / G05 / G06 (skip_counts_as_failure default True is unprotected) -----------------------------------------
def test_skip_counts_as_failure_defaults_true_in_dataclass_and_loader(tmp_path):
    assert {f.name: f.default for f in dataclasses.fields(GovernorConfig)}["skip_counts_as_failure"] is True
    base = (REPO / "config" / "live_limits.conservative.toml").read_text()
    kw = dict(state_dir=tmp_path, allow_unapproved=True, stage="canary", eth_usd=2700.0)
    f0 = tmp_path / "default.toml"; f0.write_text(base)
    assert load_live_limits(f0, **kw).governor.skip_counts_as_failure is True
    for val, want in (("false", False), ("true", True)):
        f = tmp_path / f"{val}.toml"
        f.write_text(base.replace("[governor]\n", f"[governor]\nskip_counts_as_failure = {val}\n", 1))
        assert load_live_limits(f, **kw).governor.skip_counts_as_failure is want


# --- kills T03 (deploy CLI ignores --executor-version) -----------------------------------------------------------------
def test_deploy_cli_passes_executor_version(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(de, "run_deploy", lambda **kw: seen.update(kw) or {"mode": "dry_run"})
    assert de.main(["--key-file", str(tmp_path / "k"), "--out-dir", str(tmp_path / "o"), "--executor-version", "v2"]) == 0
    assert seen["executor_version"] == "v2"
    seen.clear()
    de.main(["--key-file", str(tmp_path / "k"), "--out-dir", str(tmp_path / "o")])
    assert seen["executor_version"] == "v1"


# --- kills R14 / R15 (live_runner CLI wiring + default) ----------------------------------------------------------------
def test_runner_cli_executor_version_flag_and_default(tmp_path):
    base = ["--orders-file", str(tmp_path / "o.jsonl"), "--out-dir", str(tmp_path / "out"), "--tax-cache", str(tmp_path / "t.json")]
    assert lr.config_from_args(lr.build_arg_parser().parse_args(base)).executor_version == "v1"
    assert lr.config_from_args(lr.build_arg_parser().parse_args(base + ["--executor-version", "v2"])).executor_version == "v2"


# --- kills H01 / H02 (shadow guard_observed values wrong / taken from the wrong pool) ----------------------------------
def test_shadow_v2_guard_observed_values_match_each_pools_own_reserves(tmp_path):
    from tools.shadow.pipeline import PipelineConfig, SignalPipeline
    from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
    from tools.test_shadow_arbplan_wiring import (
        POOL_CHEAP, POOL_EXP, REALISTIC_L2_BLOCK, V2_FEE_TABLE, WATCHLIST, ExplodingClient, _sync_log,
    )

    cfg = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", quote_mode="local",
                         v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18, executor_version="v2")
    w = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pl = SignalPipeline(watchlist=WATCHLIST, client=ExplodingClient(), writer=w, config=cfg)
    c0, c1 = 10_000 * 10**18, 20_000_000 * 10**6
    e0, e1 = 10_001 * 10**18, 21_000_000 * 10**6
    pl.handle_log(_sync_log(POOL_CHEAP, REALISTIC_L2_BLOCK, c0, c1, "0xa"), 1)
    (order,) = pl.handle_log(_sync_log(POOL_EXP, REALISTIC_L2_BLOCK, e0, e1, "0xb"), 2)
    w.close()
    by_pool = {o["pool"].lower(): o for o in order.guard_observed}
    assert (by_pool[POOL_CHEAP]["reserve0"], by_pool[POOL_CHEAP]["reserve1"]) == (c0, c1)
    assert (by_pool[POOL_EXP]["reserve0"], by_pool[POOL_EXP]["reserve1"]) == (e0, e1)
    d = decode_execute_arb_guarded_calldata(order.arb_executor_v2_calldata)
    got = sorted((g["target"], g["which"], g["lo"], g["hi"]) for g in d["guards"])
    want = sorted([(POOL_CHEAP, 0, c0, c0), (POOL_CHEAP, 1, c1, c1), (POOL_EXP, 0, e0, e0), (POOL_EXP, 1, e1, e1)])
    assert got == want


# --- kills H07 (shadow CLI default) ------------------------------------------------------------------------------------
def test_shadow_cli_default_executor_version_is_v1():
    from tools.shadow import runner
    p = runner.build_parser()
    act = [a for a in p._actions if "--executor-version" in a.option_strings][0]
    assert act.default == "v1" and list(act.choices) == ["v1", "v2"]


# --- MINOR-12: pin approved V2 bytecode hashes ------------------------------------------------------------------------
def test_pinned_v2_bytecode_hashes_match_approved_values():
    APPROVED_CREATION_SHA256 = "bd08c6e67ba33938cfa981f3c8a76e1196976ad09e117a7b4f6a6f5fb3d69246"
    APPROVED_RUNTIME_SHA256 = "9675976418b9fe141587523699b925b22c4e9eece66894a507439cbf0853b396"

    pins_v2 = load_build_pins(version="v2")
    assert pins_v2.creation_sha256 == APPROVED_CREATION_SHA256
    assert pins_v2.runtime_sha256 == APPROVED_RUNTIME_SHA256

    info_path = REPO / "contracts" / "build" / "BUILD_INFO_V2.json"
    info = json.loads(info_path.read_text())
    assert info["creation"]["sha256_of_bytes"] == APPROVED_CREATION_SHA256
    assert info["runtime"]["sha256_of_bytes"] == APPROVED_RUNTIME_SHA256


# --- MINOR-10: E2E fixtures byte-for-byte drift check -----------------------------------------------------------------
def test_e2e_fixtures_byte_for_byte_drift_check():
    """MINOR-10: Regenerated fixtures must match committed .hex files byte-for-byte."""
    from contracts.foundry.test.fixtures.generate_fixtures import generate_all_fixtures, FIXTURES_DIR

    regenerated = generate_all_fixtures()
    assert len(regenerated) == 5, f"expected 5 fixtures, got {len(regenerated)}"

    for name, calldata in regenerated.items():
        disk_path = FIXTURES_DIR / name
        assert disk_path.exists(), f"fixture file missing on disk: {disk_path}"
        disk_content = disk_path.read_text().strip()
        assert disk_content == calldata, f"fixture drift detected for {name}: re-generated != on-disk"
        assert disk_path.read_bytes() == (calldata + "\n").encode("utf-8"), f"fixture byte drift for {name}"


