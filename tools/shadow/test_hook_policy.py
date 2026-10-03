#!/usr/bin/env python3
"""
Unit tests for tools/shadow/hook_policy.py and related shadow-side hooked V4 filtering.
Covers validations V2, V3, V4, and V8 from RH_HOOKS_V4_PLAN_20261003 §3.4.
"""
import json
from pathlib import Path
from typing import Optional
import pytest

from tools.shadow.hook_policy import (
    EMPTY,
    HookEntry,
    HookPolicy,
    HookPolicyError,
    load_hook_policy,
)
from tools.shadow.pipeline import _hooks_field_is_hook_risk, _hooks_field_nonzero
from tools.shadow.local_state import v4_hooks_nonzero

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = ROOT / "config" / "v4_hook_allowlist.toml"
FIXTURE_136 = ROOT / "tools" / "shadow" / "testdata" / "hooked136.json"


def test_v2_classification_and_trusts_17():
    """V2: Check that policy loaded from config trusts exactly 17 pools in hooked136.json."""
    assert CONFIG_PATH.is_file(), f"Config file not found at {CONFIG_PATH}"
    assert FIXTURE_136.is_file(), f"Fixture file not found at {FIXTURE_136}"

    policy = load_hook_policy(CONFIG_PATH)
    assert len(policy.hooks) == 5
    assert len(policy.deny_pools) == 2

    raw_data = json.loads(FIXTURE_136.read_text())
    pools = raw_data if isinstance(raw_data, list) else raw_data.get("pools", [])

    trusted = []
    denied = []
    for p in pools:
        meta = {
            "protocol": "uniswap_v4",
            "key": {
                "hooks": p.get("hook") or p.get("hooks"),
                "fee": p.get("fee", 0),
            },
            "pool": p.get("pool") or p.get("id"),
        }
        if policy.trusts(meta):
            trusted.append(p)
        else:
            denied.append(p)

    # Exactly 17 pools trusted: 4 tier1 (A) + 12 tier2 (c52fc526) + 1 tier2 (f4f48bf7)
    assert len(trusted) == 17, f"Expected 17 trusted pools, got {len(trusted)}"

    # Specific deny_pools must be False
    e2d4 = "0xe2d4da4e49130414b9d731308ba3a013458a0651365b6f0405a138eff0a0cdd4"
    p_5e22 = "0x5e22474a4138e421def449b0568dd0821578904f2f3497e7df54b35559e2a26f"
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xc52fc52698479e42f0da9a8a75296ec3871454c0", "fee": 500}, "id": e2d4})
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xc52fc52698479e42f0da9a8a75296ec3871454c0", "fee": 500}, "id": p_5e22})

    # Case-insensitivity check
    assert policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xD405E0DFF2D0CC7EAA48B3AEC2E3F2456C072000", "fee": 500}, "id": "0x1234"})
    assert policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 500}, "id": "0x1234"})


def test_v4_truth_table():
    """V4: Truth table for hook policy trusts() evaluation."""
    policy = load_hook_policy(CONFIG_PATH)

    # 1. Non-v4 pool -> False
    assert not policy.trusts({"protocol": "uniswap_v3", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 500}, "id": "0x1"})

    # 2. hooks is ZERO_ADDRESS -> False
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0x0000000000000000000000000000000000000000", "fee": 500}, "id": "0x1"})
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": 0, "fee": 500}, "id": "0x1"})

    # 3. Dynamic fee 0x800000 -> False even if hook is allowlisted
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 0x800000}, "id": "0x1"})
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": "0x800000"}, "id": "0x1"})

    # 4. In deny_pools -> False
    e2d4 = "0xe2d4da4e49130414b9d731308ba3a013458a0651365b6f0405a138eff0a0cdd4"
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xc52fc52698479e42f0da9a8a75296ec3871454c0", "fee": 500}, "id": e2d4})

    # 5. Not in allowlist -> False
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0x1111111111111111111111111111111111111111", "fee": 500}, "id": "0x1"})

    # 6. Allowed hook, static fee, not in deny_pools -> True
    assert policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 500}, "id": "0x1"})

    # 7. EMPTY policy -> always False
    assert not EMPTY.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 500}, "id": "0x1"})


def test_v8_eth_price_source_excludes_hooked_pools():
    """V8: pipeline ETH price source must exclude all pools with nonzero hooks, even allowlisted ones."""
    # Pool with hook_tier attached
    meta_allowlisted = {
        "protocol": "uniswap_v4",
        "key": {"hooks": "0xb6e49f4c8d5636ba4fd38c5ad5a957e5073321cf866556cb898e0d9307b71486"},
        "hook_tier": "tier1",
    }
    # For arbitrage/pricing, hook_tier clears hook risk
    assert not _hooks_field_is_hook_risk(meta_allowlisted)
    assert not v4_hooks_nonzero(meta_allowlisted)

    # But for ETH price source reference (C7), raw hooks!=0 check MUST return True (exclude)
    assert _hooks_field_nonzero(meta_allowlisted)

    # Unhooked pool
    meta_unhooked = {
        "protocol": "uniswap_v4",
        "key": {"hooks": "0x0000000000000000000000000000000000000000"},
    }
    assert not _hooks_field_is_hook_risk(meta_unhooked)
    assert not _hooks_field_nonzero(meta_unhooked)
    assert not v4_hooks_nonzero(meta_unhooked)


def _find_artifacts_dir() -> Optional[Path]:
    cur = ROOT.resolve()
    for _ in range(5):
        cand = cur / "mev-bot-artifacts"
        if cand.is_dir():
            return cand
        cur = cur.parent
    home_cand = Path.home() / "work" / "mev-bot-artifacts"
    if home_cand.is_dir():
        return home_cand
    return None


def test_v3_watchlist_counts():
    """V3: Verify watchlist count expectations with full dataset if present."""
    from tools.shadow.pool_watchlist import build_runtime_watchlist, load_json

    art = _find_artifacts_dir()
    dirs = []
    if art:
        dirs.extend([
            art / "analysis" / "RH_HOOKS_V4_PLAN_20261003_files" / "data",
            art / "ops" / "registry_refresh_20261003" / "evidence" / "ohio_inputs",
        ])

    reg_file = None
    liq_file = None
    for d in dirs:
        rf = d / "pool_registry_v4keys.json"
        lf = d / "liquidity_20260926T170707Z.json"
        if rf.is_file() and lf.is_file():
            reg_file = rf
            liq_file = lf
            break

    if not reg_file or not liq_file:
        pytest.skip("Full registry/liquidity fixtures not available; skipping V3 full scale test")

    policy = load_hook_policy(CONFIG_PATH)

    # 1. Base run without policy (default)
    wl_base, rep_base = build_runtime_watchlist(
        reg_file, liq_file,
        min_pool_usd_volume=1000.0,
        watchlist_mode="arb-pairs",
        exclude_hooked_v4=True,
        policy=EMPTY,
    )
    assert len(wl_base) == 1105
    assert rep_base["hooked_v4_removed_count"] == 123
    assert rep_base["hooked_v4_reprune"]["pairs_kept"] == 288
    assert rep_base["pricing_ref_hooked_kept_count"] == 13

    # 2. Run with allowlist policy
    wl_allow, rep_allow = build_runtime_watchlist(
        reg_file, liq_file,
        min_pool_usd_volume=1000.0,
        watchlist_mode="arb-pairs",
        exclude_hooked_v4=True,
        policy=policy,
    )
    assert len(wl_allow) == 1122
    assert rep_allow["hooked_v4_removed_count"] == 107
    assert rep_allow["hooked_v4_reprune"]["pairs_kept"] == 291
    assert rep_allow["hook_allowlist_kept_count"] == 17
    assert rep_allow["pricing_ref_hooked_kept_count"] == 12


def test_m2_policy_load_rejects_asrd(tmp_path: Path):
    """M2 / C3: HookPolicy must reject hooks with bit 2 (ASRD) set."""
    # 0xe5e702641ea86f4ae6cc3cdaed2b886f976be044 has ASRD (bit 2) set
    hook_asrd = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
    bad_toml = tmp_path / "bad_hook.toml"
    bad_toml.write_text(f"""
[hooks."{hook_asrd}"]
tier = "T2"
evidence = "test"
gate = true
extra_gas = 1000
""")
    with pytest.raises(HookPolicyError, match="ASRD"):
        load_hook_policy(bad_toml)


def test_m11_eth_price_source_excludes_allowlisted_hooked():
    """M11 / C7: ETH price pool filtering must use raw nonzero hooks, not policy-aware risk."""
    from tools.shadow.pipeline import SignalPipeline, PipelineConfig
    from tools.radar_full_scanner import WETH_ADDR, USDG_ADDR
    from types import SimpleNamespace

    allowlisted_meta = {
        "is_v4": True,
        "protocol": "uniswap_v4",
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "key": {"hooks": "0xb6e49f4c8d5636ba4fd38c5ad5a957e5073321cf866556cb898e0d9307b71486"},
        "hook_tier": "tier1",
    }
    unhooked_meta = {
        "is_v4": True,
        "protocol": "uniswap_v4",
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "key": {"hooks": "0x0000000000000000000000000000000000000000"},
    }
    wl = {"pool_allowlisted": allowlisted_meta, "pool_unhooked": unhooked_meta}
    cfg = PipelineConfig(
        eth_price_exclude_hooked=True,
        quote_mode="rpc",
        median_gas_used=500_000,
        gas_source="test",
    )
    mock_client = SimpleNamespace(call=lambda *a, **kw: "0x1")
    mock_writer = SimpleNamespace(write=lambda *a: None, close=lambda: None)
    pipe = SignalPipeline(wl, client=mock_client, writer=mock_writer, config=cfg)
    try:
        assert pipe._weth_stable_pools == ["pool_unhooked"], "Allowlisted hooked pool must NOT be in _weth_stable_pools"
    finally:
        pipe.close()


def test_m12_watchlist_reprune_is_executed(tmp_path: Path):
    """M12: Verify secondary prune_watchlist_to_arb_pairs is always executed in arb-pairs mode."""
    from tools.shadow.pool_watchlist import build_runtime_watchlist, load_json
    art = _find_artifacts_dir()
    dirs = [art / "ops" / "registry_refresh_20261003" / "evidence" / "ohio_inputs"] if art else []
    reg_file = None
    liq_file = None
    for d in dirs:
        rf = d / "pool_registry_v4keys.json"
        lf = d / "liquidity_20260926T170707Z.json"
        if rf.is_file() and lf.is_file():
            reg_file = rf
            liq_file = lf
            break
    if not reg_file or not liq_file:
        pytest.skip("Full registry/liquidity files not found for reprune test")

    policy = load_hook_policy(CONFIG_PATH)
    wl, rep = build_runtime_watchlist(
        reg_file, liq_file,
        watchlist_mode="arb-pairs",
        exclude_hooked_v4=True,
        policy=policy,
    )
    assert rep["hooked_v4_reprune"] is not None, "Secondary arb-pairs reprune must be executed"
    assert "pairs_kept" in rep["hooked_v4_reprune"]


def test_m13_run_summary_closed_equivalence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M13: runner run_summary must omit hook_allowlist when --v4-hook-allowlist is None."""
    import sys
    from types import SimpleNamespace
    from tools.shadow import runner as runner_mod

    class _FakeWriter:
        def __init__(self, path):
            self.base_path = path
        def write(self, order): pass
        def close(self): pass

    class _SleepyWsFeed:
        def __init__(self, **kw):
            self.message_counts = {}
        async def run_forever(self, max_runtime_seconds=None): pass
        def health(self): return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {
        "watchlist_size": 0,
        "after_prune": {"pricing_ref_pools": 1, "watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0},
        "before_prune": {"pricing_ref_pools": 1, "watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0},
    }))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: SimpleNamespace(request_cap=100, request_count=0))
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _SleepyWsFeed)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: runner_mod.tax_cache_mod._empty_cache())

    out_file = tmp_path / "shadow_orders.jsonl"
    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "reg.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(out_file),
        "--max-runtime-seconds", "0.05",
        "--cu-budget", "1000",
        "--shutdown-timeout-seconds", "0.5",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    runner_mod.main()

    summary_file = tmp_path / "run_summary.json"
    assert summary_file.exists()
    summary = json.loads(summary_file.read_text(encoding="utf-8"))
    assert "hook_allowlist" not in summary, "run_summary must NOT contain hook_allowlist when closed"

