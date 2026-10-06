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


def run(tmp: Path, extra=("--max-siblings-per-pair", "0")):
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
    wl, k = run(tmp_path, ["--no-include-hooked", "--max-siblings-per-pair", "0"])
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
    wl, k = run(tmp_path, ["--min-pool-usd-volume", "6000", "--max-siblings-per-pair", "0"])
    # every pool with a recorded volume is 5000 < 6000; the missing-volume pool (0.0) is below too
    assert wl["pools"] == {}
    assert wl["_meta"]["census"]["dropped_below_min_volume"] >= 3


# ---------------- F4: same-pair siblings ----------------

def sib_fixture(tmp: Path, n_siblings=5):
    """pair T1/WETH: active pool A; silent registry siblings S0..S{n-1} with volumes 100..;
    pair T2/WETH: active pool C only (+ silent sibling D); unresolved silent sibling U."""
    a, c, d, u = "0x" + "a1" * 20, "0x" + "c1" * 20, "0x" + "d1" * 20, "0x" + "e1" * 20
    sibs = [f"0x{i:02x}" + "5" * 38 for i in range(n_siblings)]
    pools = {a: v2(a, T(1), WETH), c: v2(c, T(2), WETH), d: v2(d, T(2), WETH),
             u: {**v2(u, T(1), WETH), "status": "UNRESOLVED"}}
    vols = {a: 10.0, c: 10.0, d: 50.0}
    for i, sp in enumerate(sibs):
        pools[sp] = v2(sp, T(1), WETH)
        vols[sp] = 100.0 + i          # S{n-1} has the highest volume
    reg, liq, act = tmp / "r.json", tmp / "l.json", tmp / "a.json"
    reg.write_text(json.dumps({"pools": pools}))
    liq.write_text(json.dumps({"pool_usd_volume": vols}))
    act.write_text(json.dumps({"v2sync": [a, c]}))
    return reg, liq, act, a, c, d, sibs


def run_sib(tmp: Path, extra):
    reg, liq, act, *rest = sib_fixture(tmp)
    out = tmp / "o.json"
    assert ecw.main(["--registry-file", str(reg), "--liquidity-state-file", str(liq),
                     "--active-pools", str(act), "--out", str(out), *extra]) == 0
    return json.loads(out.read_text()), rest


def test_silent_second_pool_of_active_pair_is_kept(tmp_path):
    wl, (a, c, d, sibs) = run_sib(tmp_path, [])
    pools = set(wl["pools"])
    # C was active but its pair had no active partner: silent sibling D makes the pair two-legged
    assert {c, d} <= pools
    assert a in pools and set(sibs) <= pools
    assert "0x" + "e1" * 20 not in pools          # UNRESOLVED sibling never added
    cs = wl["_meta"]["census"]
    assert cs["active_in"] == 2 and cs["active_in_registry"] == 2
    assert cs["siblings_added"] == 6              # 5 for T1 + D
    assert cs["siblings_capped_per_pair"] == 0 and cs["siblings_capped_global"] == 0
    assert cs["final_pools"] == 8 and cs["final_pairs"] == 2


def test_per_pair_cap_keeps_highest_volume_siblings(tmp_path):
    wl, (a, c, d, sibs) = run_sib(tmp_path, ["--max-siblings-per-pair", "2"])
    pools = set(wl["pools"])
    assert {a, c, d} <= pools
    kept_sibs = pools & set(sibs)
    assert kept_sibs == {sibs[4], sibs[3]}        # volumes 104, 103
    cs = wl["_meta"]["census"]
    assert cs["siblings_capped_per_pair"] == 3 and cs["siblings_added"] == 3  # 2 + D
    assert cs["siblings_capped_global"] == 0


def test_global_cap_drops_lowest_volume_siblings_never_active(tmp_path):
    wl, (a, c, d, sibs) = run_sib(tmp_path, ["--max-pools", "4"])
    pools = set(wl["pools"])
    cs = wl["_meta"]["census"]
    # room for 2 siblings besides the 2 active pools: the two highest-volume ones (104, 103) win over D (50)
    assert cs["siblings_added"] == 2 and cs["siblings_capped_global"] == 4
    assert a in pools and sibs[4] in pools and sibs[3] in pools
    assert d not in pools and sibs[0] not in pools and sibs[1] not in pools and sibs[2] not in pools
    # the cap itself never removed an active pool: C is absent only because its pair lost its sibling D
    # and the unchanged arb-pairs pruning then dropped it as a single-pool pair
    assert c not in pools and cs["dropped_single_pool_pair"] >= 1
    assert cs["active_in_registry"] == 2


def test_global_cap_below_active_count_keeps_all_active(tmp_path):
    wl, (a, c, d, sibs) = run_sib(tmp_path, ["--max-pools", "1"])
    cs = wl["_meta"]["census"]
    assert cs["siblings_added"] == 0
    # active pools survive the cap even though they exceed it; C's pair lost its only partner and A's too,
    # so the normal arb-pairs pruning (not the cap) empties the output
    assert cs["active_in_registry"] == 2
    assert cs["dropped_single_pool_pair"] >= 2
