"""r3o: reconciliation waterfall (old rules -> new rules), hooked-subset concentration.  Hand-computed expectations."""
import pytest

from tools.chain_census import chainwide as CW
from tools.chain_census import reconcile as RC
from tools.chain_census import report as R

X = "0x" + "a1" * 20
DEC, PRC = {X: 6}, {X: 1.0}                                   # old dust $1 = 1_000_000 raw ; new dust $0.01 = 10_000 raw
S1, S2, S3 = "0x" + "51" * 20, "0x" + "52" * 20, "0x" + "53" * 20
FLEET = "0x" + "f7" * 20


def inc(tx, status, raw, gross, frm="0xfrom", to="0xto", recips=None, srcs=("watchlist", "watchlist"), **val):
    v = dict(status=status, **val)
    if recips:
        v["profit_recipients"] = [{"addr": a, "amount": n} for a, n in recips]
    return {"tx_hash": tx, "raw_profit": raw, "cycle_token": X, "invoker_from": frm, "invoker_to": to, "gross_profit_usd": gross,
            "validation": v, "meta_sources": list(srcs), "touches_hooked": False, "pools": ["p0", "p1"], "swap_count": 2}


def dataset():
    R_ = 10_000_000                                                     # $10 of X
    incs = [inc("0xI1", "CONFIRMED", R_, 10.0, confirmed_net_raw=R_, cycle_token_net=R_),
            inc("0xI2", "MAGNITUDE_MISMATCH", R_, 10.0, reason="NET_INFLOW_NE_RAW_PROFIT", net_over_raw=1.07, raw_profit=R_),
            inc("0xI4", "MAGNITUDE_MISMATCH", R_, 10.0, reason="NET_INFLOW_NE_RAW_PROFIT", net_over_raw=1.09, raw_profit=R_)]
    for k in range(4):                                                  # fleet contract: 4 txs, distinct tx.from, SAME tx.to, one sink
        incs.append(inc(f"0xF{k}", "CONFIRMED_SINK_CONTRACT", 8_000_000, 8.0, frm=f"0xf{k}", to=FLEET, recips=[(S1, 8_000_000)]))
    for k in range(3):                                                  # originator: SAME tx.from, distinct tx.to
        incs.append(inc(f"0xG{k}", "CONFIRMED_SINK", 5_000_000, 5.0, frm="0xorig", to=f"0xt{k}", recips=[(S2, 5_000_000)]))
    incs.append(inc("0xW", "UNCONFIRMED", 6_000_000, 6.0, frm="0xw", to="0xwt", recips=[(S3, 6_000_000)], sink_provisional=True))
    incs.append(inc("0xC", "CONFIRMED", 4_000_000, 4.0, srcs=("initialize_event", "watchlist"), confirmed_net_raw=4_000_000, cycle_token_net=4_000_000))
    incs.append(inc("0xAMB", "AMBIGUOUS", 9_000_000, 9.0))
    incs.append(inc("0xUN", "UNCONFIRMED", 9_000_000, 9.0))
    return {"incumbents": incs}


def build(attr=None, **k):
    return RC.build_reconciliation(attr or dataset(), DEC, PRC, **k)


def test_reconciliation_waterfall_hand_computed_step_by_step():
    r = build()
    w = {s["step"]: s for s in r["waterfall"]}
    assert abs(w["old_total"]["total_usd"] - (10 + 10.7 + 10.9 + 32 + 15)) < 1e-9 and w["old_total"]["count"] == 10
    a = w["a_sink_rule_from_or_to_to_from_only"]
    assert abs(a["delta_usd"] + 32.0) < 1e-9 and a["delta_count"] == -4                       # the 4 fleet txs leave the headline ...
    assert abs(a["moved_to_contract_tier_usd"] - 32.0) < 1e-9 and a["moved_to_contract_tier_count"] == 4   # ... and land in the contract tier
    b = w["b_magnitude_tolerance"]
    assert abs(b["delta_usd"] + (10.7 + 10.9)) < 1e-9 and b["delta_count"] == -2               # 7% and 9% off: OK at old (1e6 floor), not at new 5%
    c = w["c_coverage_all_incumbents"]
    assert abs(c["delta_usd"] - 4.0) < 1e-9 and c["delta_count"] == 1                          # the Initialize-event-only incumbent
    assert abs(r["new_total_usd"] - 29.0) < 1e-9 and r["old_total_usd"] > r["new_total_usd"]
    assert r["headline_from_stored_statuses"]["value_usd"] == 29.0 and r["headline_from_stored_statuses"]["count"] == 5
    assert abs(r["residual_vs_stored_usd"]) < 1e-9
    # steps are ordered and the deltas telescope exactly
    assert [s["step"] for s in r["waterfall"]] == ["old_total", "a_sink_rule_from_or_to_to_from_only", "b_magnitude_tolerance", "c_coverage_all_incumbents"]
    assert abs(sum(s["delta_usd"] for s in r["waterfall"][1:]) - (r["new_total_usd"] - r["old_total_usd"])) < 1e-9


def test_contract_tier_shown_next_to_headline_never_additive():
    r = build()
    c = r["contract_tier"]
    assert (c["count"], c["value_usd"]) == (4, 32.0) and c["additive_to_headline"] is False
    assert c["sentence"] == "可与头条相加：否（不同证据档）" and RC.NOTE_NOT_ADDITIVE in R_md(r)
    assert [t["value_usd"] for t in c["top_txs"]] == [8.0] * 4 and "车队合约档" in c["label"]
    assert abs(r["new_total_usd"] - 29.0) < 1e-9                                           # headline excludes the 32.0


def R_md(r):
    return "\n".join(RC.render_md(r))


def test_old_rule_either_from_or_to_counts_new_rule_only_from():
    cands = dataset()["incumbents"]
    old = RC.total_under(cands, 0.05, 0.01, "from_or_to", 3, DEC, PRC)
    new = RC.total_under(cands, 0.05, 0.01, "from_only", 3, DEC, PRC)
    assert old["status"]["0xF0"] == "CONFIRMED_SINK" and new["status"]["0xF0"] == "CONFIRMED_SINK_CONTRACT"       # to-repeats: old yes / new contract tier
    assert old["status"]["0xG0"] == new["status"]["0xG0"] == "CONFIRMED_SINK"                                    # from-repeats: both
    assert old["status"]["0xW"] == new["status"]["0xW"] == "UNCONFIRMED"                                          # no repeats at all
    assert abs(old["total"]["value_usd"] - new["total"]["value_usd"] - 32.0) < 1e-9
    assert old["contract_tier"]["count"] == 0 and new["contract_tier"]["count"] == 4
    # contract tier needs exclusivity: a router spreading over several sinks is NOT a dedicated contract
    router = [inc(f"0xR{k}", "CONFIRMED_SINK_CONTRACT", 8_000_000, 8.0, frm=f"0xr{k}", to="0xrouter", recips=[(f"0x{k % 4 + 1:040x}", 8_000_000)])
              for k in range(8)]
    t = RC.total_under(router, 0.05, 0.01, "from_only", 3, DEC, PRC)
    assert set(t["status"].values()) == {"UNCONFIRMED"} and t["contract_tier"]["count"] == 0


def test_magnitude_variants_actor_and_sink_bounds_in_total_under():
    R_ = 10_000_000
    actor = lambda tx, ratio: inc(tx, "MAGNITUDE_MISMATCH", R_, 10.0, reason="NET_INFLOW_NE_RAW_PROFIT", net_over_raw=ratio, raw_profit=R_)
    st = lambda incs, rel, dust: RC.total_under(incs, rel, dust, "from_only", 3, DEC, PRC)["status"]
    assert st([actor("a", 1.05)], 0.05, 0.01)["a"] == "CONFIRMED" and st([actor("a", 1.0500001)], 0.05, 0.0)["a"] == "MAGNITUDE_MISMATCH"
    assert st([actor("a", 0.95)], 0.05, 0.01)["a"] == "CONFIRMED" and st([actor("a", 0.9499)], 0.05, 0.01)["a"] == "MAGNITUDE_MISMATCH"
    assert st([actor("a", 1.1)], 0.01, 1.0)["a"] == "CONFIRMED"                                    # old $1 floor (1e6 raw) = 10% of $10
    assert st([actor("a", 1.1000001)], 0.01, 1.0)["a"] == "MAGNITUDE_MISMATCH"
    # without price/decimals the dust floor is 0 (limitation)
    assert RC.total_under([actor("a", 1.1)], 0.01, 1.0, "from_only", 3, {}, {})["status"]["a"] == "MAGNITUDE_MISMATCH"
    sinkc = lambda tx, amt: inc(tx, "UNCONFIRMED", R_, 10.0, recips=[(S2, amt)], sink_provisional=True, frm="0xo", to=f"0x{tx}")
    many = [sinkc(f"s{k}", R_) for k in range(3)]
    assert set(RC.total_under(many, 0.05, 0.01, "from_only", 3, DEC, PRC)["status"].values()) == {"CONFIRMED_SINK"}
    big = [sinkc(f"s{k}", R_ * 3) for k in range(3)]                                               # sink 3x the cycle profit
    assert set(RC.total_under(big, 0.05, 0.01, "from_only", 3, DEC, PRC)["status"].values()) == {"MAGNITUDE_MISMATCH"}
    small = [sinkc(f"s{k}", R_ // 2) for k in range(3)]
    assert set(RC.total_under(small, 0.05, 0.01, "from_only", 3, DEC, PRC)["status"].values()) == {"UNCONFIRMED"}


def test_usd_value_scaled_by_net_over_raw_for_newly_confirmed_and_not_for_already_confirmed():
    mis = inc("0xm", "MAGNITUDE_MISMATCH", 10_000_000, 10.0, reason="NET_INFLOW_NE_RAW_PROFIT", net_over_raw=1.04, raw_profit=10_000_000)
    ok = inc("0xo", "CONFIRMED", 10_000_000, 10.4, confirmed_net_raw=10_400_000, cycle_token_net=10_400_000)      # gross already net-based
    t = RC.total_under([mis, ok], 0.05, 0.01, "from_only", 3, DEC, PRC)["total"]
    assert t["count"] == 2 and abs(t["value_usd"] - (10.4 + 10.4)) < 1e-9


def test_non_rederivable_statuses_are_unchanged_and_counted_only_if_confirmed():
    incs = [inc("0xa", "AMBIGUOUS", 1, 100.0), inc("0xb", "UNKNOWN_NATIVE", 1, 100.0), inc("0xc", "UNWRAPPED_NATIVE", 1, 100.0),
            inc("0xd", "UNCONFIRMED", 1, 100.0), inc("0xe", "MAGNITUDE_MISMATCH", 1, 100.0, reason="X")]                # no net_over_raw -> unchanged
    t = RC.total_under(incs, 0.05, 0.01, "from_only", 3, DEC, PRC)
    assert t["total"]["count"] == 0 and t["status"]["0xa"] == "AMBIGUOUS" and t["status"]["0xe"] == "MAGNITUDE_MISMATCH"
    assert "AMBIGUOUS" in " ".join(RC.build_reconciliation({"incumbents": incs})["limitations"])


def test_coverage_step_skipped_without_meta_sources_and_baseline_configurable():
    attr = dataset()
    for x in attr["incumbents"]:
        x.pop("meta_sources")
    r = build(attr)
    c = {s["step"]: s for s in r["waterfall"]}["c_coverage_all_incumbents"]
    assert r["coverage_step_available"] is False and c["delta_usd"] == 0 and c["delta_count"] == 0
    assert any("meta_sources" in l for l in r["limitations"])
    # watchlist-only baseline: the registry-sourced incumbent only enters at step c
    attr2 = dataset()
    attr2["incumbents"].append(inc("0xREG", "CONFIRMED", 3_000_000, 3.0, srcs=("registry", "registry"), confirmed_net_raw=3_000_000, cycle_token_net=3_000_000))
    d_default = {s["step"]: s for s in build(attr2)["waterfall"]}["c_coverage_all_incumbents"]["delta_usd"]
    d_wl = {s["step"]: s for s in build(attr2, baseline_sources=("watchlist",))["waterfall"]}["c_coverage_all_incumbents"]["delta_usd"]
    assert abs(d_default - 4.0) < 1e-9 and abs(d_wl - 7.0) < 1e-9


def test_reconciliation_unavailable_without_incumbents_and_in_report_md_and_cli(tmp_path):
    assert RC.build_reconciliation(None) == {"available": False} and RC.build_reconciliation({"incumbents": []}) == {"available": False}
    from tools.chain_census.test_report_r3 import C as PC_, E_, V2ALL, f1_scenario
    d, sh = f1_scenario(tmp_path)
    rep = R.build_report(d, {"status": "OK"}, dataset(), V2ALL, pool_verdicts={PC_: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh,
                         recon_cfg=dict(decimals=DEC, prices=PRC, old_rel=0.01, old_dust_usd=1.0, min_repeats=3))
    assert rep["reconciliation"]["available"] and abs(rep["reconciliation"]["new_total_usd"] - 29.0) < 1e-9
    md = R.render_md(rep)
    assert "对账：头条已实现对手总额的规则变更瀑布" in md and "可与头条相加：否（不同证据档）" in md
    a = R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m", "--old-rel-tol", "0.02", "--old-dust-usd", "2", "--decimals", "d.json"])
    assert (a.old_rel_tol, a.old_dust_usd, str(a.decimals)) == (0.02, 2.0, "d.json")


# ---------------- hooked subset concentration ----------------
def ci(tx, gross, hooked, frm):
    return {"tx_hash": tx, "pools": ["p0", "p1"], "swap_count": 2, "block_number": 1, "gross_profit_usd": gross,
            "validation": {"status": "CONFIRMED"}, "touches_hooked": hooked, "venue_combo": "v2", "cycle_token": X,
            "invoker_to": "0xto", "invoker_from": frm}


def test_chainwide_hooked_concentration_and_tail_robustness_hand_computed():
    inc_ = [ci("0x1", 50.0, True, "A"), ci("0x2", 20.0, False, "B"), ci("0x3", 10.0, True, "A"), ci("0x4", 8.0, True, "C"),
            ci("0x5", 6.0, False, "B"), ci("0x6", 4.0, True, "D"), ci("0x7", 2.0, False, "E")]
    s = CW.build_chainwide({"incumbents": inc_}, {}, None, {}, 3600.0)
    h, nh, allc = s["concentration_hooked"], s["concentration_non_hooked"], s["concentration"]
    assert (h["n"], h["total_usd"]) == (4, 72.0) and abs(h["top1_share"] - 50 / 72) < 1e-12 and abs(h["top3_share"] - 68 / 72) < 1e-12
    assert abs(h["top5_share"] - 1.0) < 1e-12                                                        # only 4 hooked txs
    assert h["top3_originators"] == [{"from": "a", "value_usd": 60.0}, {"from": "c", "value_usd": 8.0}, {"from": "d", "value_usd": 4.0}]
    assert abs(h["top3_originators_share"] - 1.0) < 1e-12
    assert (nh["n"], nh["total_usd"]) == (3, 28.0) and nh["top3_originators"][0] == {"from": "b", "value_usd": 26.0}
    assert (allc["n"], allc["total_usd"]) == (7, 100.0)
    t = s["tail_robustness"]
    assert t["all"] == {"n": 7, "total_usd": 100.0, "top5_usd": 94.0, "ex_top5_total_usd": 6.0, "ex_top5_share_of_total": 0.06}
    assert t["hooked"]["ex_top5_total_usd"] == 0.0 and t["hooked"]["top5_usd"] == 72.0
    assert (t["top5_overall_hooked_count"], t["top5_overall_n"]) == (3, 5)                          # top5 overall = 50(H),20,10(H),8(H),6
    assert "hooked 子集" in "\n".join(CW.render_md(s)) and "去尾稳健性" in "\n".join(CW.render_md(s))


def test_chainwide_hooked_concentration_empty_subset():
    s = CW.build_chainwide({"incumbents": [ci("0x1", 5.0, False, "A")]}, {}, None, {}, 3600.0)
    assert s["concentration_hooked"]["n"] == 0 and s["concentration_hooked"]["top1_share"] is None
    assert s["tail_robustness"]["hooked"]["total_usd"] == 0 and s["tail_robustness"]["top5_overall_hooked_count"] == 0


def test_contract_exclusivity_in_reconciliation_router_with_repeats_but_diluted():
    # one router, 10 sink-candidate txs: 4 go to sink A (>=3 repeats), 6 are spread over other sinks -> A's share 40% < 80%
    mk = lambda k, sink: inc(f"0xR{k}", "CONFIRMED_SINK_CONTRACT", 8_000_000, 8.0, frm=f"0xr{k}", to="0xrouter", recips=[(sink, 8_000_000)])
    incs = [mk(k, S1) for k in range(4)] + [mk(k + 4, f"0x{k + 100:040x}") for k in range(6)]
    t = RC.total_under(incs, 0.05, 0.01, "from_only", 3, DEC, PRC)
    assert t["contract_tier"]["count"] == 0 and t["status"]["0xR0"] == "UNCONFIRMED"
    dedicated = [mk(k, S1) for k in range(4)] + [mk(k + 4, S1) for k in range(2)]                  # 100% to one sink
    assert RC.total_under(dedicated, 0.05, 0.01, "from_only", 3, DEC, PRC)["contract_tier"]["count"] == 6


def test_residual_is_nonzero_when_stored_status_disagrees_with_recomputation():
    attr = {"incumbents": [inc("0xS", "CONFIRMED", 10_000_000, 10.0, confirmed_net_raw=10_800_000, cycle_token_net=10_800_000)]}   # stored CONFIRMED but 8% off
    r = RC.build_reconciliation(attr, DEC, PRC)
    assert r["headline_from_stored_statuses"]["value_usd"] == 10.0 and r["new_total_usd"] == 0.0 and abs(r["residual_vs_stored_usd"] + 10.0) < 1e-9


def test_missing_legs_dropped_tx_counted_once_per_tx():
    from tools.chain_census.attribution import missing_legs_split
    d = [{"tx": "0xa", "kind": "V3", "reason": "dropped_no_meta", "meta": None}, {"tx": "0xa", "kind": "V2", "reason": "dropped_no_meta", "meta": None},
         {"tx": "0xb", "kind": "V2", "reason": "dropped_no_meta", "meta": None}]
    ml = missing_legs_split(d, {"0xa": 2, "0xb": 1})
    assert ml["total"] == 3 and ml["dropped_tx_with_missing_leg_count"] == 2 and ml["dropped_tx_with_missing_leg_and_ge2_swaps"] == 1
