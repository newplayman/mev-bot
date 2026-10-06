"""Offline pytest for export_census_watchlist.py (synthetic registry; no network)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import export_census_watchlist as ecw  # noqa: E402

WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
VERIFIED_FACTORY = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"  # in config/v2_fee_table.toml, verified
UNKNOWN_FACTORY = "0x" + "12" * 20
V4_H = "0x" + "c4" * 32
T = lambda n: "0x" + f"{n:040x}"  # noqa: E731


def v2(addr, t0, t1, factory=VERIFIED_FACTORY):
    return {"pool": addr, "token0": t0, "token1": t1, "fee": None, "is_v3": False, "is_v4": False,
            "factory": factory, "status": "RESOLVED", "venue": "uniswap_v2"}


def build_fixture(tmp: Path):
    a, b, c, d, e, f, g, h, i = (f"0x{ch * 40}" for ch in "abcdefghi")
    pools = {
        a: v2(a, T(1), WETH), b: v2(b, T(1), WETH),
        c: {"pool": c, "token0": T(1), "token1": WETH, "fee": 500, "is_v3": True, "is_v4": False,
            "tickSpacing": 10, "factory": None, "status": "RESOLVED", "venue": "uniswap_v3"},
        V4_H: {"pool": V4_H, "token0": T(1), "token1": WETH, "fee": 3000, "is_v3": False, "is_v4": True,
               "tickSpacing": 60, "hooks": "0x" + "00" * 19 + "dd", "status": "RESOLVED"},
        d: v2(d, T(2), WETH),                                   # single-pool pair
        e: v2(e, T(3), WETH, factory=UNKNOWN_FACTORY),          # fee unresolved
        f: v2(f, T(3), WETH),                                   # orphaned once e is dropped
        g: v2(g, T(7), T(8)), h: v2(h, T(7), T(8)),             # unpriceable pair
        i: v2(i, T(1), WETH),                                   # in registry, NOT active
        "0x" + "99" * 20: {**v2("0x" + "99" * 20, T(4), WETH), "status": "UNRESOLVED"},
    }
    volumes = {k: 5000.0 for k in pools}
    del volumes[a]  # active pool with no volume entry must still be kept (floor is 0)
    reg = tmp / "registry.json"
    liq = tmp / "liquidity.json"
    act = tmp / "active.json"
    reg.write_text(json.dumps({"pools": pools}))
    liq.write_text(json.dumps({"pool_usd_volume": volumes}))
    act.write_text(json.dumps({
        "v2sync": [a, b, d, e, f, g, h, "0x" + "77" * 20, "0x" + "99" * 20],
        "v3like": [c.upper()],           # case-insensitive
        "v4swap": [V4_H],
    }))
    return reg, liq, act, dict(a=a, b=b, c=c, d=d, e=e, f=f, g=g, h=h, i=i)


def run(tmp: Path, extra=()):
    reg, liq, act, k = build_fixture(tmp)
    out = tmp / "out.json"
    rc = ecw.main(["--registry-file", str(reg), "--liquidity-state-file", str(liq),
                   "--active-pools", str(act), "--out", str(out), *extra])
    assert rc == 0
    return json.loads(out.read_text()), k


def test_default_keeps_hooked_and_reports_drops(tmp_path):
    wl, k = run(tmp_path)
    pools = set(wl["pools"])
    assert pools == {k["a"], k["b"], k["c"], V4_H}
    assert k["i"] not in pools                      # inactive pool never appears
    assert wl["pools"][V4_H]["is_v4"] is True and wl["pools"][V4_H]["hooks"]
    pair = [p for p in wl["pair_index"] if set(p["pools"]) == pools]
    assert len(pair) == 1
    c = wl["_meta"]["census"]
    assert c["active_pools_total"] == 11
    assert c["dropped_not_in_registry"] == 1
    assert c["dropped_registry_not_resolved"] == 1
    assert c["dropped_hooked_v4"] == 0
    assert c["dropped_single_pool_pair"] >= 1       # d (and later orphan f)
    assert c["dropped_unpriceable_pair"] == 2       # g, h
    assert c["dropped_fee_unresolved"] == 1         # e
    assert c["volume_missing_filled_zero"] == 1     # a
    assert c["kept_pools"] == 4
    assert wl["_meta"]["total_pools"] == 4 and wl["_meta"]["total_pairs"] == 1
    assert wl["pools"][k["a"]]["usd_volume"] == 0.0


def test_exclude_hooked_drops_it_and_counts(tmp_path):
    wl, k = run(tmp_path, ["--no-include-hooked"])
    assert V4_H not in wl["pools"]
    assert set(wl["pools"]) == {k["a"], k["b"], k["c"]}
    assert wl["_meta"]["census"]["dropped_hooked_v4"] == 1


def test_same_format_as_production_export(tmp_path):
    wl, k = run(tmp_path)
    assert set(wl) >= {"_meta", "v3_onchain_fee_venues", "pools", "pair_index"}
    p = wl["pools"][k["b"]]
    for field in ("pool", "token0", "token1", "fee", "is_v3", "is_v4", "tick_spacing", "hooks",
                  "usd_volume", "usd_volume_hex", "factory", "fee_bps", "fee_bps_hex", "fee_ok",
                  "fee_status", "venue"):
        assert field in p, field
    assert p["fee_ok"] is True and p["fee_bps"] == 30.0


def test_volume_floor_applies(tmp_path):
    wl, k = run(tmp_path, ["--min-pool-usd-volume", "6000"])
    # every pool with a recorded volume is 5000 < 6000; the missing-volume pool (0.0) is below too
    assert wl["pools"] == {}
    assert wl["_meta"]["census"]["dropped_below_min_volume"] >= 3
