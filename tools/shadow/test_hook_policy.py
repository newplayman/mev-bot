#!/usr/bin/env python3
"""
Unit tests for tools/shadow/hook_policy.py and shadow-side hooked V4 handling.
Covers validations V2, V3, V4, V8 and reviewer witnesses S1-S7, W2.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
import pytest

from tools.shadow.hook_policy import (
    EMPTY,
    HookEntry,
    HookPolicy,
    HookPolicyError,
    load_hook_policy,
)
from tools.shadow.pipeline import _hooks_field_is_hook_risk, _hooks_field_nonzero, pool_venue_label, SignalPipeline, PipelineConfig
from tools.shadow.local_state import v4_hooks_nonzero
from tools.radar_full_scanner import WETH_ADDR, USDG_ADDR

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = ROOT / "config" / "v4_hook_allowlist.toml"
FIXTURE_136 = ROOT / "tools" / "shadow" / "testdata" / "hooked136.json"
SUBSET_REG = ROOT / "tools" / "shadow" / "testdata" / "pool_registry_v4keys_subset.json"
SUBSET_LIQ = ROOT / "tools" / "shadow" / "testdata" / "liquidity_subset.json"

ZERO = "0x" + "0" * 40
C52 = "0xc52fc52698479e42f0da9a8a75296ec3871454c0"
F4F = "0xf4f48bf7c0333ab56d418bdd5118d48674d6d040"
T1A = "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000"
T1B = "0x4423589dd8505135b40597621547d18c5bd12000"
T1C = "0xdf62b0884e37c77f35333bdc2f6eb13d77026800"
ASRD_HOOK = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
UNLISTED = "0x1111111111111111111111111111111111111111"
E2D4 = "0xe2d4da4e49130414b9d731308ba3a013458a0651365b6f0405a138eff0a0cdd4"
P5E22 = "0x5e22474a4138e421def449b0568dd0821578904f2f3497e7df54b35559e2a26f"
B6E4 = "0xb6e49f4c8d5636ba4fd38c5ad5a957e5073321cf866556cb898e0d9307b71486"


def addr_with_flags(flags: int, salt: int = 0x1234) -> str:
    return "0x" + f"{(salt << 14) | flags:040x}"


def _entry(addr: str, tier="T2", extra=1000, gate="true", ev="x") -> str:
    return f'[hooks."{addr}"]\ntier = "{tier}"\nextra_gas = {extra}\ngate = {gate}\nevidence = "{ev}"\n'


def REAL_META(hooks=C52, fee=500, pool="0x" + "ab" * 32, venue="uniswap_v4", is_v4=True):
    return {
        "pool": pool,
        "token0": ZERO,
        "token1": "0x" + "11" * 20,
        "fee": fee,
        "tickSpacing": 60,
        "hooks": hooks,
        "venue": venue,
        "is_v4": is_v4,
        "status": "RESOLVED",
    }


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
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": C52, "fee": 500}, "id": E2D4})
    assert not policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": C52, "fee": 500}, "id": P5E22})

    # Case-insensitivity check
    assert policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xD405E0DFF2D0CC7EAA48B3AEC2E3F2456C072000", "fee": 500}, "id": "0x1234"})
    assert policy.trusts({"protocol": "uniswap_v4", "key": {"hooks": "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000", "fee": 500}, "id": "0x1234"})


def test_v4_truth_table_and_real_meta_shape():
    """V4 & S1/S1b: Truth table with real meta shape (no key wrapper)."""
    policy = load_hook_policy(CONFIG_PATH)

    # 1. Non-v4 pool -> False
    assert not policy.trusts({"protocol": "uniswap_v3", "hooks": T1A, "fee": 500, "id": "0x1"})
    assert not policy.trusts({**REAL_META(C52), "is_v4": False, "venue": "uniswap_v3"})

    # 2. hooks is ZERO_ADDRESS -> False
    assert not policy.trusts(REAL_META(ZERO))
    assert not policy.trusts({"protocol": "uniswap_v4", "hooks": 0, "fee": 500, "id": "0x1"})

    # 3. Dynamic fee 0x800000 -> False even if hook is allowlisted
    assert not policy.trusts(REAL_META(C52, fee=0x800000))
    assert not policy.trusts(REAL_META(C52, fee="0x800000"))
    assert not policy.trusts(REAL_META(C52, fee="8388608"))
    assert not policy.trusts(REAL_META(C52, fee=8388608.0))

    # 4. In deny_pools -> False (via pool, id, pool_id, case-insensitive)
    assert not policy.trusts(REAL_META(C52, pool=E2D4))
    assert not policy.trusts(REAL_META(C52, pool=E2D4.upper().replace("0X", "0x")))
    assert not policy.trusts(REAL_META(C52, pool=P5E22))
    m = REAL_META(C52, pool=E2D4)
    for k in ("pool", "id", "pool_id"):
        mm = {kk: vv for kk, vv in m.items() if kk != "pool"}
        mm[k] = E2D4
        assert not policy.trusts(mm), k

    # 5. Not in allowlist -> False
    assert not policy.trusts(REAL_META(UNLISTED))

    # 6. Allowed hook, static fee, not in deny_pools -> True (whitespace & case insensitive)
    assert policy.trusts(REAL_META(C52))
    assert policy.trusts(REAL_META(C52.upper().replace("0X", "0x")))
    assert policy.trusts(REAL_META(" " + C52 + " "))
    assert policy.trusts(REAL_META(T1A))

    # 7. EMPTY policy -> always False
    assert not EMPTY.trusts(REAL_META(C52))


@pytest.mark.parametrize("fee", [None, "0X800000", "garbage", "", "0x"])
def test_s2_trusts_unknown_fee_fails_closed(fee):
    """S2: trusts() must fail-closed if fee is missing or unparseable."""
    policy = load_hook_policy(CONFIG_PATH)
    m = REAL_META(C52)
    if fee is None:
        m.pop("fee", None)
    else:
        m["fee"] = fee
    assert policy.trusts(m) is False


def test_s2b_trusts_fee_garbage_types_crash():
    """S2b: non-primitive fee types raise TypeError (crash at watchlist build = fail closed)."""
    policy = load_hook_policy(CONFIG_PATH)
    m = REAL_META(C52)
    m["fee"] = [1]
    with pytest.raises(TypeError):
        policy.trusts(m)


def test_s3_loader_negatives_27_cases(tmp_path: Path):
    """S3: Comprehensive 27 negative test cases for shadow allowlist loader."""
    bad = {
        "bsrd_only": _entry(addr_with_flags(0x08 | 0x1000), "T2"),
        "asrd_only": _entry(addr_with_flags(0x04 | 0x1000), "T2"),
        "both": _entry(addr_with_flags(0x0C), "T2"),
        "t1_bit7": _entry(addr_with_flags(0x80), "T1", 0, "false"),
        "t1_bit6": _entry(addr_with_flags(0x40), "T1", 0, "false"),
        "extra_gas_neg": _entry(addr_with_flags(0x1000), "T2", -1),
        "extra_gas_big": _entry(addr_with_flags(0x1000), "T2", 1_000_001),
        "extra_gas_float": _entry(addr_with_flags(0x1000), "T2", "1.5"),
        "extra_gas_bool": _entry(addr_with_flags(0x1000), "T2", "true"),
        "extra_gas_str": _entry(addr_with_flags(0x1000), "T2", '"5"'),
        "gate_str": _entry(addr_with_flags(0x1000), "T2", 5, '"true"'),
        "gate_int": _entry(addr_with_flags(0x1000), "T2", 5, "1"),
        "tier_t3": _entry(addr_with_flags(0x1000), "T3"),
        "unknown_field": _entry(addr_with_flags(0x1000)) + 'mystery = 1\n',
        "unknown_top": "mystery = 1\n" + _entry(addr_with_flags(0x1000)),
        "addr_39": _entry("0x" + "a" * 39),
        "addr_41": _entry("0x" + "a" * 41),
        "addr_nohex": _entry("0x" + "g" * 40),
        "addr_no0x": _entry("a" * 42),
        "deny_short": 'deny_pools = ["0x1234"]\n' + _entry(addr_with_flags(0x1000)),
        "deny_nonstr": 'deny_pools = [1]\n' + _entry(addr_with_flags(0x1000)),
        "deny_not_list": 'deny_pools = "0x"\n' + _entry(addr_with_flags(0x1000)),
        "hooks_not_table": 'hooks = [1]\n',
        "entry_not_table": '[hooks]\n"0x' + "a" * 40 + '" = 5\n',
        "nine": "".join(_entry(addr_with_flags(0x1000, salt=i + 1)) for i in range(9)),
        "dup_case": ('[hooks]\n"' + addr_with_flags(0x1000, 0xABC) + '" = {tier="T2",extra_gas=1,gate=true}\n"'
                     + addr_with_flags(0x1000, 0xABC).upper().replace("0X", "0x") + '" = {tier="T2",extra_gas=1,gate=true}\n'),
        "not_toml": "[[[",
    }
    surv = []
    for name, text in bad.items():
        p = tmp_path / f"{name}.toml"
        p.write_text(text)
        try:
            load_hook_policy(p)
            surv.append(name)
        except HookPolicyError:
            pass
    assert surv == [], f"loader accepted invalid configs: {surv}"


def test_s3b_loader_positives_and_boundaries(tmp_path: Path):
    """S3b: loader accepts valid boundaries and correctly loads shipped config."""
    ok_p = tmp_path / "ok.toml"
    ok_p.write_text(_entry(addr_with_flags(0x1000), "T2", 1_000_000) + _entry(addr_with_flags(0x2000, 7), "T1", 0, "false"))
    pol = load_hook_policy(ok_p)
    assert len(pol.hooks) == 2 and pol.sha256

    eight_p = tmp_path / "eight.toml"
    eight_p.write_text("".join(_entry(addr_with_flags(0x1000, salt=i + 1)) for i in range(8)))
    assert len(load_hook_policy(eight_p).hooks) == 8

    # Shipped config validation
    p = load_hook_policy(CONFIG_PATH)
    assert sorted(p.hooks) == sorted([T1A, T1B, T1C, C52, F4F])
    assert p.deny_pools == frozenset({E2D4, P5E22})
    assert p.hooks[C52].extra_gas == 300000 and p.hooks[C52].gate is True
    assert p.hooks[F4F].extra_gas == 20000 and p.hooks[F4F].gate is True
    assert all(not p.hooks[h].gate and p.hooks[h].extra_gas == 0 for h in (T1A, T1B, T1C))

    for h in p.hooks:
        f = int(h, 16) & 0x3FFF
        assert not (f & 0x0C), f"BSRD/ASRD must be 0 for {h}"
    for h in (T1A, T1B, T1C):
        assert not (int(h, 16) & 0xC0), f"Swap bits must be 0 for T1 {h}"


def test_s3c_zero_address_entry_is_inert(tmp_path: Path):
    """S3c: ZERO address entry in policy is inert."""
    p = tmp_path / "z.toml"
    p.write_text(_entry(ZERO, "T1", 0, "false"))
    pol = load_hook_policy(p)
    assert not pol.trusts(REAL_META(ZERO))


def test_s3d_strict_address_regex_rejects_underscore(tmp_path: Path):
    """S3d & MINOR: addresses with underscores or spaces must be rejected at load time."""
    weird = "0x" + "d405e0dff2d0cc7eaa48b3aec2e3f2456c07_000"[:40]
    p = tmp_path / "w.toml"
    p.write_text(_entry(weird, "T2", 1))
    with pytest.raises(HookPolicyError):
        load_hook_policy(p)


@pytest.mark.parametrize("flags,label", [(0x80, "bit7 only"), (0x40, "bit6 only")])
def test_w2_2_t1_requires_each_swap_bit_clear(tmp_path: Path, flags, label):
    """W2_2 & R44: T1 requires each swap bit to be clear independently."""
    a = addr_with_flags(flags | 0x1000)
    p = tmp_path / f"t1_{flags}.toml"
    p.write_text(f'[hooks."{a}"]\ntier = "T1"\nextra_gas = 0\ngate = false\n')
    with pytest.raises(HookPolicyError):
        load_hook_policy(p)


def test_v3_watchlist_counts():
    """V3 & S4: Verify watchlist count expectations with repo testdata subset (no external dependencies)."""
    from tools.shadow.pool_watchlist import build_runtime_watchlist, is_pricing_reference_pool

    assert SUBSET_REG.is_file(), f"Missing subset registry: {SUBSET_REG}"
    assert SUBSET_LIQ.is_file(), f"Missing subset liquidity: {SUBSET_LIQ}"

    policy = load_hook_policy(CONFIG_PATH)

    # 1. Base run without policy (default)
    wl_base, rep_base = build_runtime_watchlist(
        SUBSET_REG, SUBSET_LIQ,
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
        SUBSET_REG, SUBSET_LIQ,
        min_pool_usd_volume=1000.0,
        watchlist_mode="arb-pairs",
        exclude_hooked_v4=True,
        policy=policy,
    )
    assert len(wl_allow) == 1122
    assert rep_allow["hooked_v4_removed_count"] == 107
    assert rep_allow["hooked_v4_reprune"]["pairs_kept"] == 291
    assert rep_allow["hook_allowlist_kept_count"] == 17
    # Note: pricing_ref_hooked_kept_count is 12 because trust branch precedes pricing-ref branch
    assert rep_allow["pricing_ref_hooked_kept_count"] == 12

    new = set(wl_allow) - set(wl_base)
    assert not (set(wl_base) - set(wl_allow))
    hooked_new = {p for p in new if int(wl_allow[p].get("hooks") or "0x0", 16)}
    assert len(hooked_new) == 15 and len(new) - len(hooked_new) == 2

    # Verify hook_tier tags (kills R26: not every pool is T1)
    tagged = {p: m for p, m in wl_allow.items() if m.get("hook_tier")}
    assert len(tagged) == 16  # 17 allowlisted minus 1 secondary-repruned (c055d81d)
    tiers = {m["hook_tier"] for m in tagged.values() if isinstance(m, dict)}
    assert "T1" in tiers and "T2" in tiers, "Watchlist must carry both T1 and T2 tiers"

    assert B6E4 in tagged and wl_allow[B6E4]["hook_tier"] == "T1"
    assert E2D4 not in wl_allow and P5E22 not in wl_allow

    # exclude_hooked_v4=False => policy has no effect at all (closed-equivalent)
    wl_c1, rep_c1 = build_runtime_watchlist(SUBSET_REG, SUBSET_LIQ, 1000.0, watchlist_mode="arb-pairs", exclude_hooked_v4=False, policy=policy)
    wl_c2, rep_c2 = build_runtime_watchlist(SUBSET_REG, SUBSET_LIQ, 1000.0, watchlist_mode="arb-pairs", exclude_hooked_v4=False)
    assert wl_c1 == wl_c2 and rep_c1 == rep_c2
    assert not any("hook_tier" in m for m in wl_c1.values())


def test_m12_watchlist_reprune_is_executed():
    """M12: Verify secondary prune_watchlist_to_arb_pairs is always executed using subset."""
    from tools.shadow.pool_watchlist import build_runtime_watchlist
    policy = load_hook_policy(CONFIG_PATH)
    wl, rep = build_runtime_watchlist(
        SUBSET_REG, SUBSET_LIQ,
        watchlist_mode="arb-pairs",
        exclude_hooked_v4=True,
        policy=policy,
    )
    assert rep["hooked_v4_reprune"] is not None, "Secondary arb-pairs reprune must be executed"
    assert "pairs_kept" in rep["hooked_v4_reprune"]


def test_v8_eth_price_source_excludes_hooked_pools_real_meta():
    """V8: pipeline ETH price source must exclude all pools with nonzero hooks using REAL meta shape."""
    meta_allowlisted = {
        "protocol": "uniswap_v4",
        "is_v4": True,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "hooks": T1A,
        "fee": 500,
        "hook_tier": "T1",
    }
    # For arbitrage/pricing, hook_tier clears hook risk
    assert not _hooks_field_is_hook_risk(meta_allowlisted)
    assert not v4_hooks_nonzero(meta_allowlisted)
    assert pool_venue_label(meta_allowlisted) == "v4"

    # But for ETH price source reference (C7), raw hooks!=0 check MUST return True (exclude)
    assert _hooks_field_nonzero(meta_allowlisted)

    # Unhooked pool
    meta_unhooked = {
        "protocol": "uniswap_v4",
        "is_v4": True,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "hooks": ZERO,
        "fee": 500,
    }
    assert not _hooks_field_is_hook_risk(meta_unhooked)
    assert not _hooks_field_nonzero(meta_unhooked)
    assert not v4_hooks_nonzero(meta_unhooked)


def test_m11_eth_price_source_excludes_allowlisted_hooked():
    """M11 / C7 / R21: ETH price pool filtering must exclude allowlisted hooked pools with real meta shape."""
    allowlisted_meta = {
        "is_v4": True,
        "protocol": "uniswap_v4",
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "hooks": T1A,
        "fee": 500,
        "hook_tier": "T1",
    }
    unhooked_meta = {
        "is_v4": True,
        "protocol": "uniswap_v4",
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "hooks": ZERO,
        "fee": 500,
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


def test_w2_3_closed_pipeline_stats_no_tier_counter():
    """W2_3 & R34: Closed pipeline stats do not contain signals_hooked_allowlisted_by_tier."""
    for pol in (None, EMPTY):
        pipe = SignalPipeline(
            {},
            client=SimpleNamespace(call=lambda *a, **k: "0x1"),
            writer=SimpleNamespace(write=lambda *a: None, close=lambda: None),
            config=PipelineConfig(quote_mode="rpc", median_gas_used=500_000, gas_source="test", hook_policy=pol),
        )
        try:
            assert "signals_hooked_allowlisted_by_tier" not in pipe.stats_summary()["stats"]
        finally:
            pipe.close()


def _fake_runner_run(monkeypatch, tmp_path, extra_argv=()):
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
        def health(self):
            return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)

    rep = {
        "watchlist_size": 0,
        "after_prune": {"pricing_ref_pools": 1, "watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0},
        "before_prune": {"pricing_ref_pools": 1, "watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0},
    }
    seen = {}

    def fake_build(*a, **kw):
        seen["kw"] = kw
        return {}, dict(rep)

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", fake_build)
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: SimpleNamespace(request_cap=100, request_count=0))
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _SleepyWsFeed)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: runner_mod.tax_cache_mod._empty_cache())

    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "reg.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(tmp_path / "shadow_orders.jsonl"),
        "--max-runtime-seconds", "0.05",
        "--cu-budget", "1000",
        "--shutdown-timeout-seconds", "0.5",
        *extra_argv,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    return runner_mod, seen


def test_m13_run_summary_closed_equivalence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M13 & S6: runner run_summary must omit hook_allowlist when --v4-hook-allowlist is None."""
    runner_mod, seen = _fake_runner_run(monkeypatch, tmp_path)
    runner_mod.main()
    s = json.loads((tmp_path / "run_summary.json").read_text())
    assert "hook_allowlist" not in s


def test_s6_runner_policy_passthrough_and_run_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """S6/S6b & R9: Verify runner passes policy and writes summary."""
    runner_mod, seen = _fake_runner_run(monkeypatch, tmp_path, ["--v4-hook-allowlist", str(CONFIG_PATH), "--exclude-hooked-v4"])
    runner_mod.main()
    s = json.loads((tmp_path / "run_summary.json").read_text())
    assert s["hook_allowlist"]["entries"] == 5
    assert s["hook_allowlist"]["sha256"] == load_hook_policy(CONFIG_PATH).sha256
    assert seen["kw"]["policy"].hooks.keys() == load_hook_policy(CONFIG_PATH).hooks.keys()


def test_s6b_runner_warns_when_exclude_hooked_not_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture):
    """Verify warning when --v4-hook-allowlist is given without --exclude-hooked-v4."""
    runner_mod, seen = _fake_runner_run(monkeypatch, tmp_path, ["--v4-hook-allowlist", str(CONFIG_PATH)])
    runner_mod.main()
    err = capsys.readouterr().err
    assert "WARNING" in err and "--exclude-hooked-v4" in err
    s = json.loads((tmp_path / "run_summary.json").read_text())
    assert s["hook_allowlist"]["warning"] == "exclude_hooked_v4_disabled"


def test_s6c_runner_aborts_on_bad_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """S6c: bad allowlist file aborts runner before anything runs."""
    bad = tmp_path / "bad.toml"
    bad.write_text(_entry(ASRD_HOOK, "T2"))
    runner_mod, seen = _fake_runner_run(monkeypatch, tmp_path, ["--v4-hook-allowlist", str(bad)])
    with pytest.raises(HookPolicyError):
        runner_mod.main()
    assert "kw" not in seen
    assert not (tmp_path / "run_summary.json").exists()


def test_estimate_subscription_passes_policy(monkeypatch: pytest.MonkeyPatch):
    """R25: estimate_subscription must pass hook_policy to build_runtime_watchlist."""
    from tools.shadow import estimate_subscription as es_mod

    seen = {}
    def fake_build(*a, **kw):
        seen["kw"] = kw
        return {}, {
            "before_prune": {},
            "after_prune": {"v2v3_addresses": 0},
            "prune": {},
        }

    monkeypatch.setattr(es_mod, "build_runtime_watchlist", fake_build)
    pol = load_hook_policy(CONFIG_PATH)
    es_mod.build_estimate(
        registry_file=Path("reg.json"),
        liquidity_state_file=Path("liq.json"),
        min_pool_usd_volume=1000.0,
        watchlist_mode="arb-pairs",
        max_topics_per_filter=100,
        hook_policy=pol,
    )
    assert seen["kw"]["policy"] == pol
