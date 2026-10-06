import gzip
import hashlib
import json

from tools.chain_census import report as R
from tools.chain_census.episodes import build_episodes, build_episodes_anypos, parse_float

C = "0x" + "c1" * 20
E_ = "0x" + "e1" * 20
X = "0x" + "99" * 20
F = "0x" + "fa" * 20


def hx(v):
    return float(v).hex()


def sig(cheap=C, exp=E_, net=0.5, ok=True, **extra):
    est = {"ok": True, "expected_net_profit_usd": hx(net), "tax_status": "KNOWN"} if ok else {"ok": False, "reason": "MISSING_ETH_PRICE"}
    d = {"pool_cheap": cheap, "pool_expensive": exp, "gate_outcome": "PAIR_PERSISTENCE_LOW", "would_block": [],
         "estimate": est}
    d.update(extra)
    return d


def rec(block, pool=None, signals=(), applied=True, li=0, **extra):
    d = {"block": block, "logIndex": li, "applied": applied, "signals": list(signals)}
    if pool is not None:
        d["pool"] = pool
    d.update(extra)
    return d


def test_parse_float_hex_and_failures():
    assert parse_float("0x1.8000000000000p+1") == 3.0
    assert parse_float("-0x1.0000000000000p-1") == -0.5
    assert parse_float(None) is None and parse_float("abc") is None


def test_episode_lifecycle_close_same_block_and_continue():
    recs = [
        rec(10, C, [sig(net=0.5)]),
        rec(11, X),                                  # unrelated pool changed: episode continues
        rec(12, C, [sig(net=1.5), sig(cheap=X, exp=C, net=-1.0)]),
        rec(13, E_),                                 # pool of the key changed, no positive signal -> close AT 13
        rec(14, X, [sig(net=0.25)]),                 # re-opens (new episode)
    ]
    eps, _ = build_episodes(recs)
    assert len(eps) == 2
    e1, e2 = eps
    assert (e1["open_block"], e1["close_block"], e1["status"], e1["duration_blocks"]) == (10, 13, "CLOSED", 3)
    assert e1["peak_net_usd"] == 1.5 and e1["peak_block"] == 12 and e1["positive_blocks"] == 2
    assert (e2["open_block"], e2["close_block"], e2["status"], e2["duration_blocks"]) == (14, None, "RIGHT_CENSORED", None)


def test_block_end_last_touch_decides_unapplied_never_closes():
    recs = [rec(10, C, [sig(net=0.5)]),
            rec(11, E_, applied=False),                 # not applied: no close
            rec(12, E_, [sig(net=0.7)], li=0),          # positive early in block 12 ...
            rec(12, C, li=1)]                           # ... but the LAST touching log has no signal for K -> closed at 12
    eps, _ = build_episodes(recs)
    assert len(eps) == 1 and (eps[0]["status"], eps[0]["close_block"], eps[0]["positive_blocks"]) == ("CLOSED", 12, 1)
    anyp, _ = build_episodes_anypos(recs)                 # secondary diagnostic keeps the old any-positive-in-block reading
    assert len(anyp) == 1 and anyp[0]["status"] == "RIGHT_CENSORED" and anyp[0]["positive_blocks"] == 2


def test_close_when_pool_change_precedes_positive_signal_in_later_line_of_same_block_is_not_close():
    recs = [rec(10, C, [sig(net=0.5)]),
            rec(11, E_, li=0),                          # pool touched first ...
            rec(11, X, [sig(net=0.6)], li=1)]           # ... positive signal later in the same block
    eps, _ = build_episodes(recs)
    assert len(eps) == 1 and eps[0]["status"] == "RIGHT_CENSORED"


def test_non_positive_and_not_ok_do_not_open():
    eps, _ = build_episodes([rec(10, C, [sig(net=0.0), sig(ok=False), sig(net=-3.0)])])
    assert eps == []


def test_missing_pool_field_marks_unknown_close_and_warns():
    msgs = []
    eps, _ = build_episodes([rec(10, None, [sig(net=0.5)]), rec(11, None), rec(12, None, [sig(net=0.4)])], warn=msgs.append)
    assert len(eps) == 1 and eps[0]["status"] == "UNKNOWN_CLOSE" and eps[0]["close_block"] is None
    assert msgs and msgs[0].startswith("WARNING")


def mk(n, dur=None):
    return [{"status": "CLOSED", "duration_blocks": (dur[i] if dur else 1), "peak_net_usd": 1.0} for i in range(n)]


def test_degenerate_boundary_19_20():
    m19, m20 = R.episode_metrics(mk(19)), R.episode_metrics(mk(20))
    assert m19["degenerate"] is True and m19["conclusion"].startswith("DEGENERATE")
    assert m20["degenerate"] is False and not m20["conclusion"].startswith("DEGENERATE")


def test_percentiles_and_le1_ratio_hand_computed():
    eps = mk(20, list(range(1, 21)))                     # durations 1..20
    m = R.episode_metrics(eps)
    assert m["duration_blocks_p50"] == 10.5              # (10+11)/2
    assert abs(m["duration_blocks_p90"] - 18.1) < 1e-12  # idx 17.1 -> 18 + .1*(19-18)
    assert m["closed_le1_block_ratio"] == 1 / 20
    assert m["peak_net_usd_sum"] == 20.0


def test_censored_excluded_from_duration_stats():
    eps = mk(3, [2, 4, 6]) + [{"status": "RIGHT_CENSORED", "duration_blocks": None, "peak_net_usd": 2.0}]
    m = R.episode_metrics(eps)
    assert m["n_episodes"] == 4 and m["n_closed"] == 3 and m["duration_blocks_p50"] == 4.0
    assert m["peak_net_usd_sum"] == 5.0


def fe(wb, net, order=False, capped=False):
    return {"peak_net_usd": net, "peak_signal": {"would_block": wb}, "would_order": order, "record_all_capped": capped}


def test_funnel_independent_marginals_and_only_x():
    eps = [fe(["A", "B"], 10.0), fe(["A"], 1.0), fe(["B"], 2.0), fe([], 4.0, order=True), fe(["A"], 8.0, capped=True)]
    f = R.funnel(eps)
    a, b = f["gates"]["A"], f["gates"]["B"]
    assert (a["blocked_episodes"], a["blocked_positive_net_usd"]) == (3, 19.0)       # E1,E2,E5 (counted independently)
    assert (b["blocked_episodes"], b["blocked_positive_net_usd"]) == (2, 12.0)       # E1,E3
    assert (a["only_this_gate_episodes"], a["only_this_gate_net_usd"]) == (2, 9.0)   # E2,E5
    assert (b["only_this_gate_episodes"], b["only_this_gate_net_usd"]) == (1, 2.0)   # E3
    assert f["would_order_episodes"] == 1 and f["would_order_net_usd"] == 4.0
    assert f["record_all_capped_episodes"] == 1 and f["no_blocking_gate_episodes"] == 1


def gate_result(v2="VERIFIED", v3="STATE_UNVERIFIED"):
    return {"status": "OK", "venues": {
        "v2": {"status": v2, "by_factory": {F: {"status": v2}}},
        "v3": {"status": v3, "by_factory": {F: {"status": v3}}}}}


def write_verdicts(dirpath, verdicts):
    with gzip.open(dirpath / "gate_pools.jsonl.gz", "wt") as f:
        for k, v in verdicts.items():
            f.write(json.dumps({"pool": k, "verdict": v}) + "\n")


def test_gate_exclusion_per_episode_fail_closed():
    ok = {"status": "OK"}
    ep = {"pool_cheap": "a", "pool_expensive": "b"}
    vd = {"a": "VERIFIED", "b": "VERIFIED", "c": "TICK_NET_MISMATCH", "d": "NO_ENGINE_STATE"}
    r = R.gate_exclusion_reason
    assert r(ep, ok, vd) is None
    assert r({"pool_cheap": "a", "pool_expensive": "c"}, ok, vd) == "TICK_NET_MISMATCH"       # one bad leg excludes the episode
    assert r({"pool_cheap": "d", "pool_expensive": "a"}, ok, vd) == "NO_ENGINE_STATE"
    assert r({"pool_cheap": "a", "pool_expensive": "zz"}, ok, vd) == "NOT_IN_GATE"           # missing from the gate
    assert r(ep, None, vd) == "GATE_NOT_RUN" and r(ep, {"status": "GATE_NOT_RUN"}, vd) == "GATE_NOT_RUN"
    assert r(ep, {"status": "REFUSED"}, vd) == "GATE_NOT_RUN"
    assert r(ep, ok, None) == "NO_POOL_VERDICTS"
    # venue-level health must not matter: a 100%-rate venue does not rescue an unverified pool
    assert r({"pool_cheap": "a", "pool_expensive": "c"}, {"status": "OK", "venues": {"v2": {"status": "VERIFIED"}}}, vd) == "TICK_NET_MISMATCH"


def test_attribution_section_hand_computed():
    eps = [{"episode_id": f"e{i}"} for i in range(5)]
    mk_ = lambda i, lag, idx, to, usd: {"episode_id": f"e{i}", "taken_by_incumbent": True, "incumbent_validation": "CONFIRMED", "lag_blocks": lag, "tx_index": idx,
                                        "incumbent_to": to, "incumbent_gross_profit": {"token": "T", "raw_amount": 10, "usd": usd}}
    attr = {"episodes": [mk_(0, 1, 0, "r1", 1.5), mk_(1, 1, 2, "r1", None), mk_(2, 2, 2, "r2", 2.0),
                         mk_(3, 3, 5, "r1", 0.5), {"episode_id": "e4", "taken_by_incumbent": False}]}
    s = R.attribution_section(eps, attr)
    assert s["taken_episodes"] == 4 and s["lag_blocks_p50"] == 1.5 and s["lag1_ratio"] == 0.5
    assert s["tx_index_distribution"] == {0: 1, 2: 2, 5: 1}
    assert s["incumbent_gross_profit_usd_sum"] == 4.0 and s["incumbent_gross_profit_usd_null_count"] == 1
    assert s["top10_incumbent_to"][0] == {"to": "r1", "count": 3}
    assert s["incumbent_gross_profit_raw_by_token"] == {"T": 40}


def write_dec(path, rows):
    with gzip.open(path, "wt") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_end_to_end_report_coverage_and_hashes(tmp_path):
    rows = [rec(10, C, [sig(net=0.5, would_block=["A"])], recv_ns=1_000_000_000),
            rec(11, X, [sig(ok=False)], skip_reason="unknown_pool", recv_ns=3_000_000_000),
            rec(12, X, skip_reason="unknown_pool"),
            rec(13, X, skip_reason="window_missing")]
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, rows)
    fs = tmp_path / "fs.json.gz"
    with gzip.open(fs, "wt") as f:
        json.dump({"last_applied_block": 13, "pools": {C: {"venue": "v2", "factory": F}, E_: {"venue": "v2", "factory": F}}}, f)
    g = tmp_path / "g.json"
    g.write_text(json.dumps(gate_result()))
    write_verdicts(tmp_path, {C: "VERIFIED", E_: "VERIFIED"})
    oj, om = tmp_path / "r.json", tmp_path / "r.md"
    assert R.main(["--decisions", str(d), "--gate-result", str(g), "--final-state", str(fs),
                   "--out-json", str(oj), "--out-md", str(om)]) == 0
    rep = json.loads(oj.read_text())
    assert (rep["from_block"], rep["to_block"], rep["blocks"]) == (10, 13, 4)
    assert rep["window_seconds"] == 2.0
    cov = rep["coverage"]
    assert cov["unknown_pool_lines"] == 2 and cov["unknown_pool_ratio"] == 0.5 and cov["window_missing_lines"] == 1
    assert cov["estimate_not_ok_reason_counts"] == {"MISSING_ETH_PRICE": 1}
    assert rep["overall"]["n_episodes"] == 1 and rep["episodes_excluded_state_unverified"] == 0
    assert rep["by_venue_combo"]["v2->v2"]["n_episodes"] == 1
    assert rep["funnel"]["gates"]["A"]["blocked_episodes"] == 1
    assert rep["inputs_sha256"][str(d)] == hashlib.sha256(d.read_bytes()).hexdigest()
    assert "未外推" in om.read_text()


def test_without_gate_everything_excluded(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [sig(net=0.5)])])
    rep = R.build_report(d, None, None, {})
    assert rep["episodes_included"] == 0 and rep["episodes_excluded_state_unverified"] == 1
    assert rep["gate_status"] == "GATE_NOT_RUN"


def test_gate_outcome_order_without_order_field_is_not_would_trade():
    only_flag = sig(net=0.5, gate_outcome="order")                          # no `order` field: min-effective-excess drop
    real = sig(cheap=X, exp=E_, net=0.7, gate_outcome="order", order={"amount_in": "1"})
    eps, _ = build_episodes([rec(10, C, [only_flag, real])])
    by = {e["pool_cheap"]: e for e in eps}
    assert by[C]["would_order"] is False
    assert by[C]["peak_signal"]["would_block"] == ["MIN_EFFECTIVE_EXCESS"]
    assert by[X]["would_order"] is True and by[X]["peak_signal"]["would_block"] == []
    f = R.funnel(eps)
    assert f["would_order_episodes"] == 1 and f["would_order_net_usd"] == 0.7
    assert f["gates"]["MIN_EFFECTIVE_EXCESS"]["blocked_episodes"] == 1


def pos(net=0.5, **k):
    return sig(net=net, **k)


def test_close_semantics_a_nonpositive_estimate_closes():
    recs = [rec(10, C, [pos()]), rec(11, E_, [sig(net=-0.2)])]
    eps, _ = build_episodes(recs)
    assert (eps[0]["status"], eps[0]["close_block"], eps[0]["close_uncertain"]) == ("CLOSED", 11, False)


def test_close_semantics_b_no_signal_at_all_closes():
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(11, E_, [sig(cheap=X, exp=E_, net=3.0)])])  # other key only
    e = [x for x in eps if x["pool_cheap"] == C][0]
    assert (e["status"], e["close_block"], e["uncertain_blocks"]) == ("CLOSED", 11, 0)


def test_close_semantics_c_unusable_estimate_keeps_open_and_flags():
    capped = {"pool_cheap": C, "pool_expensive": E_, "gate_outcome": "x", "would_block": [], "record_all_capped": True}
    recs = [rec(10, C, [pos()]),
            rec(11, E_, [capped]),                    # capped: no estimate
            rec(12, C, [sig(ok=False)]),              # ok:false MISSING_ETH_PRICE
            rec(13, E_, [sig(net=0.0)])]              # estimate ok net<=0 -> close here
    eps, _ = build_episodes(recs)
    e = eps[0]
    assert (e["status"], e["close_block"], e["duration_blocks"]) == ("CLOSED", 13, 3)
    assert e["uncertain_blocks"] == 2 and e["close_uncertain"] is True
    assert e["uncertain_reasons"] == {"record_all_capped": 1, "est_not_ok:MISSING_ETH_PRICE": 1}


def test_close_semantics_c_right_censored_when_only_uncertain():
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(11, E_, [sig(ok=False)])])
    assert eps[0]["status"] == "RIGHT_CENSORED" and eps[0]["close_uncertain"] is True and eps[0]["uncertain_blocks"] == 1


def test_close_semantics_unparsable_net_is_uncertain_and_mixed_prefers_close():
    bad = sig(net=1.0)
    bad["estimate"]["expected_net_profit_usd"] = "garbage"
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(11, E_, [bad])])
    assert eps[0]["status"] == "RIGHT_CENSORED" and eps[0]["uncertain_reasons"] == {"unparsable_net": 1}
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(11, E_, [sig(ok=False), sig(net=-1.0)])])   # rule (a) wins
    assert eps[0]["status"] == "CLOSED" and eps[0]["close_block"] == 11


def test_close_uncertain_counted_in_metrics():
    m = R.episode_metrics([{"status": "CLOSED", "duration_blocks": 1, "peak_net_usd": 1.0, "close_uncertain": True},
                           {"status": "CLOSED", "duration_blocks": 1, "peak_net_usd": 1.0, "close_uncertain": False}])
    assert m["close_uncertain_episodes"] == 1


def test_funnel_union_vs_peak_signal():
    recs = [rec(10, C, [pos(net=0.5, would_block=["A"])]),
            rec(11, C, [pos(net=2.0, would_block=["B"])]),          # peak signal blocked only by B
            rec(12, C, [pos(net=1.0, would_block=["A", "C"])])]
    eps, _ = build_episodes(recs)
    e = eps[0]
    assert e["peak_signal"]["would_block"] == ["B"] and e["would_block_union"] == ["A", "B", "C"]
    g = R.funnel(eps)["gates"]
    assert g["B"]["blocked_episodes"] == 1 and g["B"]["union_blocked_episodes"] == 1
    assert "blocked_episodes" in g["A"] and g["A"]["blocked_episodes"] == 0           # not in peak set
    assert g["A"]["union_blocked_episodes"] == 1 and g["A"]["union_blocked_positive_net_usd"] == 2.0
    assert g["C"]["union_blocked_positive_episodes"] == 1


def bad(cause=None, reason="LOCAL_STATE_NOT_INITIALIZED:cheap", wb=("A",), **k):
    d = {"pool_cheap": X, "pool_expensive": E_, "gate_outcome": "A", "would_block": list(wb),
         "estimate": {"ok": False, "reason": reason}}
    if cause:
        d["ra_window_cause"] = cause
    d.update(k)
    return d


def test_window_missing_attribution_by_class_and_label(tmp_path):
    sigs = [bad("NEVER_REQUESTED"), bad("NEVER_REQUESTED"), bad("BOOTSTRAP_FAILED"), bad("REFRESH_SUPPRESSED"),
            bad("IN_FLIGHT"), bad("IN_FLIGHT"), bad("IN_FLIGHT"),
            bad(None),                                              # live-path window_missing (no cause)
            bad(None, reason="MISSING_ETH_PRICE")]                  # not a window problem
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, sigs)])
    rep = R.build_report(d, None, None, {})
    t = rep["coverage"]["window_missing_attribution"]
    cnt = {k: v["count"] for k, v in t["rows"].items()}
    assert cnt == {"NEVER_REQUESTED": 2, "BOOTSTRAP_FAILED": 1, "REFRESH_SUPPRESSED": 1, "IN_FLIGHT": 3,
                   "LIVE_PATH_WINDOW_MISSING": 1}
    assert t["other_not_ok"] == 1
    assert t["rows"]["BOOTSTRAP_FAILED"]["label"] == "真池失效"
    assert all(t["rows"][c]["label"] == "普查口径伪影" for c in ("NEVER_REQUESTED", "REFRESH_SUPPRESSED", "IN_FLIGHT"))
    md = R.render_md(rep)
    assert "window_missing 归因" in md and "IN_FLIGHT: 3" in md


def test_funnel_signal_level_priced_vs_unpriced_split():
    from tools.chain_census.episodes import build_episodes as be
    recs = [rec(10, C, [
        sig(net=2.0, would_block=["A"]),                          # priced positive, blocker A
        sig(cheap=X, exp=E_, net=-1.0, would_block=["A", "B"]),   # priced non-positive
        bad("NEVER_REQUESTED", wb=("A",)),
        bad("BOOTSTRAP_FAILED", wb=("A", "B")),
        bad(None, wb=("B",)),                                     # unpriced, no cause
        sig(cheap=X, exp=C, net=0.5, gate_outcome="order"),       # order w/o order field -> MIN_EFFECTIVE_EXCESS, priced
    ])]
    eps, cov = be(recs)
    sl = R.funnel(eps, cov["gate_signals"])["signal_level"]
    a, b, m = sl["A"], sl["B"], sl["MIN_EFFECTIVE_EXCESS"]
    assert (a["blocked_signals"], a["priced_signals"], a["priced_positive_signals"], a["priced_positive_net_usd"]) == (4, 2, 1, 2.0)
    assert (a["unpriced_signals"], a["unpriced_by_cause"], a["unpriced_share"]) == (2, {"NEVER_REQUESTED": 1, "BOOTSTRAP_FAILED": 1}, 0.5)
    assert (b["blocked_signals"], b["priced_signals"], b["unpriced_signals"]) == (3, 1, 2)
    assert b["unpriced_by_cause"] == {"BOOTSTRAP_FAILED": 1, "NO_CAUSE": 1}
    assert abs(b["unpriced_share"] - 2 / 3) < 1e-12
    assert (m["blocked_signals"], m["priced_positive_net_usd"], m["unpriced_signals"]) == (1, 0.5, 0)


def test_engine_flags_provenance(tmp_path):
    def mj(args):
        p = tmp_path / "m.json"
        p.write_text(json.dumps({"args": args} if args is not None else {"other": 1}))
        return p
    assert R.engine_flags(None)["census_eager_hooked"] == "unknown"
    assert R.engine_flags(tmp_path / "nope.json")["census_eager_hooked"] == "unknown"
    assert R.engine_flags(mj(None))["census_eager_hooked"] == "unknown"
    assert R.engine_flags(mj(["--record-all", "--census-eager-hooked"]))["census_eager_hooked"] is True
    assert R.engine_flags(mj(["--record-all", "--no-tape"]))["census_eager_hooked"] is False
    assert R.engine_flags(mj("shadow --record-all --census-eager-hooked"))["census_eager_hooked"] is True
    assert R.engine_flags(mj({"census_eager_hooked": True}))["census_eager_hooked"] is True
    assert R.engine_flags(mj({"census_eager_hooked": False}))["census_eager_hooked"] is False
    assert "只用于排序" in R.engine_flags(None)["note"]


def test_header_states_eager_hooked(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos()])])
    m = tmp_path / "m.json"
    m.write_text(json.dumps({"args": ["--census-eager-hooked"]}))
    oj, om = tmp_path / "r.json", tmp_path / "r.md"
    R.main(["--decisions", str(d), "--engine-metrics", str(m), "--out-json", str(oj), "--out-md", str(om)])
    assert json.loads(oj.read_text())["engine_flags"]["census_eager_hooked"] is True
    assert "--census-eager-hooked: True" in om.read_text() and str(m) in json.loads(oj.read_text())["inputs_sha256"]


def test_load_whitelist_formats(tmp_path):
    def w(obj):
        p = tmp_path / "w.json"
        p.write_text(json.dumps(obj))
        return R.load_whitelist(p)
    assert w([C.upper(), {"pool": E_}, "junk", 5]) == {C, E_}
    assert w({"pools": [C], "meta": {"x": 1}, "v4": [{"pool_id": X}]}) == {C, X}
    assert w({C.upper(): 1, E_: {"a": 1}, "version": 2}) == {C, E_}
    assert R.load_whitelist(None) is None


def test_whitelist_row_and_both_in_whitelist(tmp_path):
    P3 = "0x" + "33" * 20
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos(net=1.0),
                              sig(cheap=C, exp=P3, net=2.0)])])
    # make both signals tax-known so only whitelist drives the row
    eps, _ = build_episodes(iter_dec(d))
    for e in eps:
        e["peak_signal"]["estimate"]["tax_status"] = "KNOWN"
    R.annotate_episodes(eps, {C, E_})
    by = {e["pool_expensive"]: e for e in eps}
    assert by[E_]["both_in_whitelist"] is True and by[P3]["both_in_whitelist"] is False
    f = R.funnel(eps)["gates"]
    assert f["NOT_IN_WHITELIST"]["blocked_episodes"] == 1 and f["NOT_IN_WHITELIST"]["blocked_positive_net_usd"] == 2.0
    assert f["NOT_IN_WHITELIST"]["only_this_gate_episodes"] == 1
    # no whitelist -> no row, None flag
    eps2, _ = build_episodes(iter_dec(d))
    for e in eps2:
        e["peak_signal"]["estimate"]["tax_status"] = "KNOWN"
    R.annotate_episodes(eps2, None)
    assert all(e["both_in_whitelist"] is None for e in eps2) and "NOT_IN_WHITELIST" not in R.funnel(eps2)["gates"]


def iter_dec(path):
    from tools.chain_census.episodes import iter_decisions
    return iter_decisions(path)


def test_tax_unknown_row_independent_marginal():
    def ep(status, wb):
        est = {"ok": True} if status is None else {"ok": True, "tax_status": status}
        return {"pool_cheap": C, "pool_expensive": E_, "peak_net_usd": 3.0, "would_block": wb,
                "peak_signal": {"would_block": list(wb), "estimate": est}, "would_block_union": list(wb)}
    eps = [ep("KNOWN", ["A"]), ep("UNKNOWN", ["A"]), ep(None, []), ep("PARTIAL", ["B"])]
    R.annotate_episodes(eps, None)
    g = R.funnel(eps)["gates"]
    assert g["TAX_UNKNOWN"]["blocked_episodes"] == 3 and g["TAX_UNKNOWN"]["blocked_positive_net_usd"] == 9.0
    assert g["TAX_UNKNOWN"]["only_this_gate_episodes"] == 1       # the ep with no other blocker
    assert g["A"]["blocked_episodes"] == 2                         # A counted independently of TAX_UNKNOWN
    assert [e["tax_known"] for e in eps] == [True, False, False, False]


def test_unknown_pool_breakdown_by_registry(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"pools": {
        "0xaa": {"venue": "other_v3_factory_0x1ac9db4a", "status": "RESOLVED", "factory": "0xfac1"},
        "0xbb": {"venue": "other_v3_factory_0x1ac9db4a", "status": "RESOLVED", "factory": "0xfac1"},
        "0xcc": {"venue": "uniswap_v4", "status": "UNRESOLVED_FEE"},
    }}))
    pools = {"0xaa": 5, "0xbb": 2, "0xcc": 4, "0xdd": 3, "0xee": 1}
    b = R.unknown_pool_breakdown(pools, 7, reg)
    assert b["lines_without_pool_field"] == 7
    assert b["classes"] == {
        "IN_REGISTRY:other_v3_factory_0x1ac9db4a:RESOLVED": {"logs": 7, "distinct_pools": 2},
        "IN_REGISTRY:uniswap_v4:UNRESOLVED_FEE": {"logs": 4, "distinct_pools": 1},
        "NOT_IN_REGISTRY": {"logs": 4, "distinct_pools": 2}}
    assert b["top20_registry_factories"][0] == {"factory": "0xfac1", "logs": 7, "distinct_pools": 2}
    assert R.unknown_pool_breakdown(pools, 0, None)["classes"] == {}


def test_unknown_pool_end_to_end_from_decisions(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, "0xAA", skip_reason="unknown_pool", applied=False), rec(10, "0xaa", skip_reason="unknown_pool", applied=False),
                  rec(11, "0xdd", skip_reason="unknown_pool", applied=False), rec(12, None, skip_reason="unknown_pool", applied=False)])
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"pools": {"0xaa": {"venue": "uniswap_v3", "status": "RESOLVED", "factory": "0xf"}}}))
    rep = R.build_report(d, None, None, {}, registry_path=reg)
    b = rep["coverage"]["unknown_pool_breakdown"]
    assert b["classes"]["IN_REGISTRY:uniswap_v3:RESOLVED"] == {"logs": 2, "distinct_pools": 1}
    assert b["classes"]["NOT_IN_REGISTRY"] == {"logs": 1, "distinct_pools": 1} and b["lines_without_pool_field"] == 1


def test_cli_whitelist_registry_flags_and_report_counts(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos(net=1.0)])])
    wl = tmp_path / "wl.json"
    wl.write_text(json.dumps([C]))                                 # E_ missing
    fs = tmp_path / "fs.json.gz"
    with gzip.open(fs, "wt") as f:
        json.dump({"last_applied_block": 10, "pools": {C: {"venue": "v2", "factory": F}, E_: {"venue": "v2", "factory": F}}}, f)
    g = tmp_path / "g.json"
    g.write_text(json.dumps(gate_result()))
    write_verdicts(tmp_path, {C: "VERIFIED", E_: "VERIFIED"})
    oj, om = tmp_path / "r.json", tmp_path / "r.md"
    assert R.main(["--decisions", str(d), "--pool-whitelist", str(wl), "--gate-result", str(g), "--final-state", str(fs),
                   "--out-json", str(oj), "--out-md", str(om)]) == 0
    r = json.loads(oj.read_text())
    assert r["episodes_included"] == 1 and r["whitelist_given"] is True and r["episodes_both_in_whitelist"] == 0
    gt = r["funnel"]["gates"]["NOT_IN_WHITELIST"]
    assert gt["blocked_episodes"] == 1 and gt["union_blocked_episodes"] == 1 and gt["blocked_positive_net_usd"] == 1.0
    assert r["episodes_tax_unknown"] == 0                          # sig() is tax-KNOWN by default (unknown ones are excluded earlier)
    assert "unknown_pool 分类" in om.read_text()


V3A = "0x" + "a3" * 20
V3B = "0x" + "b3" * 20


def span(pool, ws, we, **k):
    d = {"pool": pool, "tick_start": ws * 256 * 60, "tick_end": we * 256 * 60, "tick_spacing": 60,
         "word_start": ws, "word_end": we}
    d.update(k)
    return d


def tep(spans, net=1.0):
    est = {"ok": True, "expected_net_profit_usd": hx(net)}
    if spans is not None:
        est["leg_tick_spans"] = spans
    return {"pool_cheap": V3A, "pool_expensive": V3B, "peak_net_usd": net, "peak_signal": {"estimate": est}}


V = {V3A: ("v3", "f"), V3B: ("v4", "p"), C: ("v2", "f")}
G = {"verified_bitmap_words": {V3A: [-2, -1, 0], V3B: [5, 6, 7]}}


def test_tick_span_inside_sample_incl_negative_words_and_reversed_order():
    f, crossed = R.tick_span_status(tep([span(V3A, -1, -2), span(V3B, 5, 5)]), G, V)    # word_start > word_end allowed
    assert f is None and crossed == [2, 1]
    f, crossed = R.tick_span_status(tep([span(V3A, 0, 0), span(V3B, 7, 6)]), G, V)
    assert f is None and crossed == [1, 2]


def test_tick_span_beyond_sample_flagged_incl_negative_side():
    f, _ = R.tick_span_status(tep([span(V3A, -3, -1), span(V3B, 5, 5)]), G, V)          # -3 not verified
    assert f == "TICKS_BEYOND_SAMPLE"
    f, crossed = R.tick_span_status(tep([span(V3A, 0, 0), span(V3B, 7, 8)]), G, V)      # 8 not verified
    assert f == "TICKS_BEYOND_SAMPLE" and crossed == [1, 2]
    f, _ = R.tick_span_status(tep([span(V3A, 0, 0), span(V3B, 5, 5)]), {"verified_bitmap_words": {V3A: [0]}}, V)
    assert f == "TICKS_BEYOND_SAMPLE"                                                    # pool absent from gate words


def test_span_word_derivation_floor_for_negative_ticks():
    assert R.tick_to_word(-1, 60) == -1            # compressed floor(-1/60) = -1 -> word -1 (truncation would give 0)
    assert R.tick_to_word(-15360, 60) == -1        # compressed -256 -> word -1
    assert R.tick_to_word(-15361, 60) == -2        # compressed -257 (floor) -> word -2
    assert R.tick_to_word(59, 60) == 0 and R.tick_to_word(15360, 60) == 1
    ok = tep([span(V3A, -1, -1, tick_start=-1, tick_end=-1), span(V3B, 5, 5)])
    assert R.tick_span_status(ok, G, V)[0] is None
    wrong = tep([span(V3A, 0, 0, tick_start=-1, tick_end=-1), span(V3B, 5, 5)])     # engine word inconsistent with its ticks
    assert R.tick_span_status(wrong, G, V)[0] == "TICK_SPAN_UNKNOWN"


def test_tick_span_unknown_cases_and_v2_exempt():
    assert R.tick_span_status(tep(None), G, V)[0] == "TICK_SPAN_UNKNOWN"                # no leg_tick_spans
    assert R.tick_span_status(tep([span(V3A, 0, 0)]), G, V)[0] == "TICK_SPAN_UNKNOWN"   # one V3/V4 leg missing
    assert R.tick_span_status(tep([dict(span(V3A, 0, 0), word_end=None), span(V3B, 5, 5)]), G, V)[0] == "TICK_SPAN_UNKNOWN"
    assert R.tick_span_status(tep([span(V3A.upper(), 0, 0), span(V3B, 5, 5)]), G, V)[0] is None   # case-insensitive pool
    v2ep = {"pool_cheap": C, "pool_expensive": C, "peak_signal": {"estimate": {"ok": True}}}
    assert R.tick_span_status(v2ep, G, V) == (None, [])                                  # V2 legs need no span
    assert R.tick_span_status(tep(None), G, {})[0] == "TICK_SPAN_UNKNOWN"                # unknown venue: fail-closed


def test_tick_span_section_hand_computed():
    mk = lambda flag, net, wc: {"tick_flag": flag, "peak_net_usd": net, "legs_words_crossed": wc}
    sec = R.tick_span_section([mk(None, 1.0, [1, 1]), mk("TICKS_BEYOND_SAMPLE", 4.0, [3, 5]),
                               mk("TICKS_BEYOND_SAMPLE", 2.5, [2]), mk("TICK_SPAN_UNKNOWN", 7.0, [])])
    assert sec["episodes_checked"] == 4
    assert sec["ticks_beyond_sample"] == {"count": 2, "share": 0.5, "peak_net_usd_sum": 6.5}
    assert sec["tick_span_unknown"] == {"count": 1, "share": 0.25, "peak_net_usd_sum": 7.0}
    wc = sec["words_crossed_legs"]
    assert (wc["n_legs"], wc["p50"], wc["max"]) == (5, 2.0, 5) and abs(wc["p90"] - 4.2) < 1e-12   # sorted 1,1,2,3,5: idx3.6 -> 3+.6*2


def test_beyond_sample_not_counted_as_verified_in_overall(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    x = sig(cheap=V3A, exp=V3B, net=3.0)
    x["estimate"]["leg_tick_spans"] = [span(V3A, -9, -9), span(V3B, 5, 5)]       # -9 outside verified
    y = sig(cheap=V3B, exp=V3A, net=1.0)
    y["estimate"]["leg_tick_spans"] = [span(V3A, 0, 0), span(V3B, 6, 6)]          # inside
    z = sig(cheap=V3A, exp=C, net=5.0)                                            # V3 leg without leg_tick_spans
    write_dec(d, [rec(10, V3A, [x, y, z])])
    gate = {"status": "OK", "verified_bitmap_words": G["verified_bitmap_words"],
            "venues": {"v3": {"status": "VERIFIED", "by_factory": {"f": {"status": "VERIFIED"}}},
                       "v4": {"status": "VERIFIED", "by_factory": {"p": {"status": "VERIFIED"}}},
                       "v2": {"status": "VERIFIED", "by_factory": {"f": {"status": "VERIFIED"}}}}}
    rep = R.build_report(d, gate, None, V, pool_verdicts={V3A: "VERIFIED", V3B: "VERIFIED", C: "VERIFIED"})
    assert rep["overall"]["n_episodes"] == 1 and rep["overall"]["peak_net_usd_sum"] == 1.0
    assert rep["tick_span"]["ticks_beyond_sample"] == {"count": 1, "share": 1 / 3, "peak_net_usd_sum": 3.0}
    assert rep["tick_span"]["tick_span_unknown"] == {"count": 1, "share": 1 / 3, "peak_net_usd_sum": 5.0}
    assert rep["tick_unverified_metrics"]["n_episodes"] == 2
    assert "TICKS_BEYOND_SAMPLE 1 个" in R.render_md(rep)


def vol_eps():
    mk = lambda a, b: {"pool_cheap": a, "pool_expensive": b, "peak_net_usd": 2.0,
                       "peak_signal": {"would_block": [], "estimate": {"tax_status": "KNOWN"}}, "would_block_union": []}
    return [mk("0xa1", "0xa2"), mk("0xa1", "0xb1"), mk("0xa1", "0xc1"), mk("0xa1", "0xd1")]


def test_low_pool_volume_threshold_missing_and_boundary(tmp_path):
    wl = tmp_path / "wl.json"
    wl.write_text(json.dumps({"_meta": {"liquidity_snapshot_date": "2026-10-05"}, "pools": {
        "0xA1": {"usd_volume": 5000.0}, "0xa2": {"usd_volume": 1000.0},        # exactly at threshold -> NOT low
        "0xb1": {"usd_volume": 999.99},                                        # below -> low
        "0xc1": {"other": 1}}}))                                               # usd_volume missing; 0xd1 absent
    w = R.load_watchlist_volumes(wl)
    assert w["liquidity_snapshot"] == "2026-10-05" and w["volumes"]["0xa1"] == 5000.0 and w["volumes"]["0xc1"] is None
    eps = vol_eps()
    R.annotate_volume(eps, w, 1000.0)
    assert [e["low_pool_volume"] for e in eps] == [False, True, True, True]
    assert [e["usd_volume_missing"] for e in eps] == [False, False, True, True]
    f = R.funnel(eps)["gates"]["LOW_POOL_VOLUME"]
    assert (f["blocked_episodes"], f["union_blocked_episodes"], f["blocked_positive_net_usd"]) == (3, 3, 6.0)
    assert f["only_this_gate_episodes"] == 3
    eps2 = vol_eps()
    R.annotate_volume(eps2, w, 5000.0)                                          # a1==5000 not low; a2 1000 low
    assert [e["low_pool_volume"] for e in eps2] == [True, True, True, True]
    R.annotate_volume(eps2, None, 1000.0)
    assert all(e["low_pool_volume"] is None for e in eps2)


def test_low_volume_cli_and_header(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos(net=1.0)])])
    wl = tmp_path / "wl.json"
    wl.write_text(json.dumps({"pools": {C: {"usd_volume": 50.0}, E_: {"usd_volume": 5000.0}}, "_meta": {"snapshot_date": "d1"}}))
    fs = tmp_path / "fs.json.gz"
    with gzip.open(fs, "wt") as f:
        json.dump({"pools": {C: {"venue": "v2", "factory": F}, E_: {"venue": "v2", "factory": F}}}, f)
    g = tmp_path / "g.json"
    g.write_text(json.dumps(gate_result()))
    write_verdicts(tmp_path, {C: "VERIFIED", E_: "VERIFIED"})
    oj, om = tmp_path / "r.json", tmp_path / "r.md"
    args = ["--decisions", str(d), "--watchlist", str(wl), "--gate-result", str(g), "--final-state", str(fs),
            "--out-json", str(oj), "--out-md", str(om)]
    assert R.main(args) == 0
    r = json.loads(oj.read_text())
    assert r["volume_filter"]["episodes_low_pool_volume"] == 1 and r["volume_filter"]["liquidity_snapshot"] == "d1"
    assert r["funnel"]["gates"]["LOW_POOL_VOLUME"]["union_blocked_episodes"] == 1
    assert "watchlist usd_volume" in om.read_text()
    assert R.main(args + ["--live-min-pool-usd-volume", "10"]) == 0
    assert json.loads(oj.read_text())["volume_filter"]["episodes_low_pool_volume"] == 0


# ---------------- r3e: M3 topic join ----------------
from tools.chain_census import collect as COL
from tools.chain_census import episodes as EP

T_SWAP = COL.TOPIC_V3_SWAP
T_SYNC = COL.TOPIC_V2_SYNC
T_MINT = COL.TOPIC_V3_MINT
T_FEE = "0x" + "fe" * 32


def lookup_of(table):
    return lambda b, li: table.get((b, li))


def test_liquidity_and_fee_logs_do_not_close_but_swap_and_sync_do():
    table = {(10, 0): T_SWAP, (11, 0): T_MINT, (12, 0): T_FEE, (13, 0): T_SWAP, (20, 0): T_SYNC}
    recs = [rec(10, C, [pos()]), rec(11, E_, li=0), rec(12, C, li=0), rec(13, E_, li=0)]
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table))
    e = eps[0]
    assert (e["status"], e["close_block"], e["duration_blocks"]) == ("CLOSED", 13, 3)    # mint@11, fee@12 ignored; swap@13 closes
    assert cov["ignored_non_touch_lines"] == 2 and cov["join_misses"] == 0
    # V2 Sync also closes
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(20, C, li=0)], topic_lookup=lookup_of(table))
    assert eps[0]["close_block"] == 20
    # without the join the mint at 11 WOULD close (the old false-close behaviour)
    eps, _ = build_episodes([rec(10, C, [pos()]), rec(11, E_, li=0)])
    assert eps[0]["close_block"] == 11


def test_join_miss_is_uncertain_and_counted():
    recs = [rec(10, C, [pos()]), rec(11, E_, li=5), rec(12, E_, li=1)]
    eps, cov = build_episodes(recs, topic_lookup=lookup_of({(10, 0): T_SWAP, (12, 1): T_MINT}))
    e = eps[0]
    assert e["status"] == "RIGHT_CENSORED" and e["uncertain_reasons"] == {"JOIN_MISS": 1}
    assert e["uncertain_blocks"] == 1 and e["close_uncertain"] is True and cov["join_misses"] == 1


def test_swap_touch_beats_join_miss_in_same_block():
    recs = [rec(10, C, [pos()]), rec(11, E_, li=1), rec(11, E_, li=2)]
    eps, cov = build_episodes(recs, topic_lookup=lookup_of({(10, 0): T_SWAP, (11, 2): T_SWAP}))
    assert eps[0]["status"] == "CLOSED" and eps[0]["close_block"] == 11 and cov["join_misses"] == 1


def test_open_tx_index_recorded_from_first_positive_log():
    r1 = rec(10, C, [pos()], tx_index=7)
    eps, _ = build_episodes([r1])
    assert eps[0]["open_tx_index"] == 7


def test_coverage_gaps_hand_computed():
    assert EP.coverage_gaps([(100, 199), (200, 299)], 100, 299) == []
    assert EP.coverage_gaps([(100, 199), (250, 299)], 100, 299) == [(200, 249)]
    assert EP.coverage_gaps([(120, 199)], 100, 199) == [(100, 119)]
    assert EP.coverage_gaps([(100, 150)], 100, 199) == [(151, 199)]
    assert EP.coverage_gaps([], 100, 110) == [(100, 110)]
    assert EP.coverage_gaps([(100, 150)], None, None) == []


def write_shard(dirp, a, b, logs):
    with gzip.open(dirp / f"logs_{a}_{b}.jsonl.gz", "wt") as f:
        for lg in logs:
            f.write(json.dumps(lg) + "\n")


def lg(b, li, topic):
    return {"blockNumber": hex(b), "logIndex": hex(li), "topics": [topic], "transactionHash": f"0x{b}{li}"}


def test_report_with_shards_join_flags_gap_and_dedup(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos()], li=0), rec(11, E_, li=1), rec(14, E_, li=2)])
    sh = tmp_path / "sh"
    sh.mkdir()
    write_shard(sh, 10, 12, [lg(10, 0, T_SWAP), lg(11, 1, T_MINT)])      # block 13..14 not covered -> gap; (14,2) join miss
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert "SHARDS_COVERAGE_GAP" in rep["report_flags"] and rep["shards_coverage"]["gaps"] == [(13, 14)]
    assert rep["shards_coverage"]["join_misses"] == 1 and rep["shards_coverage"]["ignored_non_touch_lines"] == 1
    assert rep["overall"]["status_counts"] == {"RIGHT_CENSORED": 1}                      # mint ignored, miss uncertain
    rep2 = R.build_report(d, {"status": "OK"}, None, {}, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"})
    assert "SHARDS_NOT_GIVEN" in rep2["report_flags"]
    assert "声明" in R.render_md(rep) and any("fee untrusted" in c for c in rep["caveats"])


# ---------------- r3e: M2 per-episode exclusion ----------------
P1_, P2_, P3_ = "0x" + "01" * 20, "0x" + "02" * 20, "0x" + "03" * 20
V2ALL = {k: ("v2", "f") for k in (C, E_, P1_, P2_, P3_)}


def test_episode_excluded_when_any_leg_not_verified_with_reasons(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    P1, P2, P3 = "0x" + "01" * 20, "0x" + "02" * 20, "0x" + "03" * 20
    write_dec(d, [rec(10, C, [sig(cheap=C, exp=E_, net=1.0), sig(cheap=C, exp=P1, net=2.0), sig(cheap=C, exp=P2, net=3.0),
                              sig(cheap=C, exp=P3, net=4.0)])])
    vd = {C: "VERIFIED", E_: "VERIFIED", P1: "TICK_NET_MISMATCH", P2: "NO_ENGINE_STATE"}      # P3 missing from gate
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts=vd)
    assert rep["episodes_included"] == 1 and rep["overall"]["peak_net_usd_sum"] == 1.0
    assert rep["episodes_excluded_by_reason"] == {"TICK_NET_MISMATCH": 1, "NO_ENGINE_STATE": 1, "NOT_IN_GATE": 1}


def test_hook_unmodeled_excluded_from_overall_and_listed(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [sig(cheap=C, exp=E_, net=1.0), sig(cheap=E_, exp=C, net=5.0, hook_unmodeled=True)])])
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"})
    assert rep["overall"]["peak_net_usd_sum"] == 1.0 and rep["episodes_included"] == 1
    assert rep["hook_unmodeled_excluded"]["n_episodes"] == 1 and rep["hook_unmodeled_excluded"]["peak_net_usd_sum"] == 5.0


# ---------------- r3e: minors ----------------
def test_degenerate_uses_n_closed_and_shows_censored_share():
    eps = mk(19) + [{"status": "RIGHT_CENSORED", "duration_blocks": None, "peak_net_usd": 1.0} for _ in range(30)]
    m = R.episode_metrics(eps)                       # 49 episodes but only 19 closed
    assert m["degenerate"] is True and m["conclusion"].startswith("DEGENERATE(n_closed<20)")
    assert abs(m["right_censored_share"] - 30 / 49) < 1e-12 and "61.2%" in m["conclusion"]
    assert R.episode_metrics(mk(20))["degenerate"] is False


def test_parse_float_rejects_non_finite():
    for v in ("nan", "inf", "-inf", "Infinity", float("inf"), float("nan"), "0x1.0p+1024"):
        assert parse_float(v) is None
    assert parse_float("2.5") == 2.5 and parse_float(3) == 3.0


def test_schema_missing_block_counted():
    eps, cov = build_episodes([{"logIndex": 0, "applied": True, "signals": []}, {"block": "x"}, rec(5, C)])
    assert cov["schema_missing_block"] == 2 and cov["lines"] == 3


def test_iter_logs_dedupes_partial_and_full_shards(tmp_path):
    from tools.chain_census.universe import iter_logs_from_shards
    write_shard(tmp_path, 1000, 1002, [lg(1000, 0, T_SWAP), lg(1001, 0, T_SWAP), lg(1002, 3, T_SWAP)])      # partial
    write_shard(tmp_path, 1000, 1999, [lg(1000, 0, T_SWAP), lg(1001, 0, T_SWAP), lg(1002, 3, T_SWAP), lg(1500, 1, T_SWAP)])
    write_shard(tmp_path, 2000, 2001, [{"topics": [T_SWAP], "no_key": 1}, {"topics": [T_SWAP], "no_key": 1}])  # key-less logs kept
    keys = [(l.get("blockNumber"), l.get("logIndex")) for l in iter_logs_from_shards(tmp_path)]
    assert keys == [("0x3e8", "0x0"), ("0x3e9", "0x0"), ("0x3ea", "0x3"), ("0x5dc", "0x1"), (None, None), (None, None)]


# --- review gaps N12 / N34 ---
def test_episode_key_keeps_direction():
    recs = [rec(10, C, [sig(cheap=C, exp=E_, net=1.0)]), rec(11, E_, [sig(cheap=E_, exp=C, net=2.0)])]
    eps, _ = build_episodes(recs)
    keys = {(e["pool_cheap"], e["pool_expensive"]) for e in eps}
    assert keys == {(C, E_), (E_, C)} and len(eps) == 2        # A->B and B->A are different episodes


def test_no_extrapolation_statement_present_in_json_and_md(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos()])])
    rep = R.build_report(d, None, None, {})
    assert "未外推" in rep["no_extrapolation"] and "24" in rep["no_extrapolation"]
    assert rep["no_extrapolation"] in R.render_md(rep)


# ---------------- r3f ----------------
def f1_scenario(tmp_path):
    """review F1: same pool pair positive@10, Mint@11, positive@12, Swap@13 (no positive signal)."""
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [pos(net=1.0)], li=0), rec(11, E_, li=0), rec(12, C, [pos(net=2.0)], li=0), rec(13, E_, li=0)])
    sh = tmp_path / "sh"
    sh.mkdir()
    write_shard(sh, 10, 13, [lg(10, 0, T_SWAP), lg(11, 0, T_MINT), lg(12, 0, T_SWAP), lg(13, 0, T_SWAP)])
    return d, sh


def test_episodes_cli_and_report_produce_identical_episodes(tmp_path):
    d, sh = f1_scenario(tmp_path)
    out = tmp_path / "eps.json"
    assert EP.main(["--decisions", str(d), "--shards-dir", str(sh), "--out", str(out)]) == 0
    cli = json.loads(out.read_text())
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert len(cli["episodes"]) == 1 and cli["touch_filter"] is True and cli["flags"] == []
    cli_e, rep_e = cli["episodes"][0], rep["_episodes"][0]
    for k in ("episode_id", "open_block", "close_block", "status", "duration_blocks", "positive_blocks", "peak_net_usd"):
        assert cli_e[k] == rep_e[k], k
    assert (cli_e["open_block"], cli_e["close_block"], cli_e["positive_blocks"]) == (10, 13, 2)   # Mint@11 did not close
    assert cli["window_end_block"] == 13


def test_episodes_cli_refuses_without_shards_unless_flagged(tmp_path, capsys):
    d, sh = f1_scenario(tmp_path)
    out = tmp_path / "eps.json"
    assert EP.main(["--decisions", str(d), "--out", str(out)]) == 2 and not out.exists()
    assert EP.main(["--decisions", str(d), "--no-touch-filter", "--out", str(out)]) == 0
    j = json.loads(out.read_text())
    assert j["touch_filter"] is False and "SHARDS_NOT_GIVEN" in j["flags"]
    assert j["episodes"][0]["close_block"] == 11 and len(j["episodes"]) == 2         # the old false close, flagged


def test_episode_id_mismatch_reported_not_silently_not_eaten(tmp_path):
    d, sh = f1_scenario(tmp_path)
    attr = {"summary": {}, "episodes": [{"episode_id": "stale|id|1", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0}]}
    rep = R.build_report(d, {"status": "OK"}, attr, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert rep["attribution"]["episode_id_mismatch"] == 1 and "EPISODE_ID_MISMATCH" in rep["report_flags"]
    assert "EPISODE_ID_MISMATCH" in rep["attribution"]["flags"]
    eid = rep["_episodes"][0]["episode_id"]
    attr_ok = {"summary": {}, "episodes": [{"episode_id": eid, "taken_by_incumbent": False}]}
    rep = R.build_report(d, {"status": "OK"}, attr_ok, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert rep["attribution"]["episode_id_mismatch"] == 0 and "EPISODE_ID_MISMATCH" not in rep["report_flags"]


def test_venue_unhealthy_flag_is_health_only_and_shards_warning(tmp_path):
    d, sh = f1_scenario(tmp_path)
    gate = {"status": "OK", "venues": {"v2": {"status": "STATE_UNVERIFIED", "rate": 0.7, "total": 10, "verified": 7},
                                       "v3": {"status": "NO_POOLS", "rate": 0.0, "total": 0}}}
    vd = {C: "VERIFIED", E_: "VERIFIED"}
    rep = R.build_report(d, gate, None, V2ALL, pool_verdicts=vd, shards_dir=sh)
    assert "VENUE_UNHEALTHY" in rep["report_flags"]
    assert rep["episodes_included"] == 1 and rep["episodes_excluded_state_unverified"] == 0     # N24: no venue-level exclusion
    ok = R.build_report(d, {"status": "OK", "venues": {"v2": {"rate": 0.99, "total": 100}}}, None, V2ALL, pool_verdicts=vd, shards_dir=sh)
    assert "VENUE_UNHEALTHY" not in ok["report_flags"]                                           # 0.99 is healthy
    md = R.render_md(R.build_report(d, gate, None, V2ALL, pool_verdicts=vd))                      # no shards
    assert "SHARDS_NOT_GIVEN" in md and "警告：未提供 --shards-dir" in md and "VENUE_UNHEALTHY" in md
    assert "警告：未提供 --shards-dir" not in R.render_md(rep)


def test_700_state_300_no_state_report_level_regression(tmp_path):
    """review N24: engine state exists for 700 pools only; episodes among verified pools must survive."""
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [sig(cheap=C, exp=E_, net=1.0), sig(cheap=C, exp=P1_, net=2.0)])])
    vd = {C: "VERIFIED", E_: "VERIFIED", P1_: "NO_ENGINE_STATE"}
    gate = {"status": "OK", "venues": {"v2": {"status": "STATE_UNVERIFIED", "rate": 0.7, "total": 1000, "verified": 700}}}
    rep = R.build_report(d, gate, None, V2ALL, pool_verdicts=vd, shards_dir=None, warn=lambda m: None)
    assert rep["episodes_included"] == 1 and rep["episodes_excluded_by_reason"] == {"NO_ENGINE_STATE": 1}


# --- review mutants P1 / P3 / P4 / P11 / P13 / P15 / P19 ---
def test_touch_topics_include_all_price_changing_swaps_and_sync():
    for t in (COL.TOPIC_V2_SYNC, COL.TOPIC_V2_SWAP, COL.TOPIC_V3_SWAP, COL.TOPIC_PANCAKE_V3_SWAP, COL.TOPIC_V4_SWAP):
        assert t in EP.TOUCH_TOPICS, t
    for t in (COL.TOPIC_V3_MINT, COL.TOPIC_V3_BURN, COL.TOPIC_V4_MODIFY_LIQUIDITY, COL.TOPIC_V4_INITIALIZE):
        assert t not in EP.TOUCH_TOPICS, t
    for t in (COL.TOPIC_V4_SWAP, COL.TOPIC_PANCAKE_V3_SWAP, COL.TOPIC_V2_SWAP):          # behaviourally closes
        eps, _ = build_episodes([rec(10, C, [pos()], li=0), rec(11, E_, li=0)], topic_lookup=lookup_of({(10, 0): COL.TOPIC_V3_SWAP, (11, 0): t}))
        assert eps[0]["close_block"] == 11, t


def test_shard_topics_lowercased_and_plain_jsonl_ranges_counted(tmp_path):
    upper = "0x" + T_SWAP[2:].upper()
    (tmp_path / "logs_100_199.jsonl").write_text(json.dumps(lg(100, 0, upper)) + "\n")      # plain jsonl, upper-case topic
    idx, ranges = EP.build_topic_index(tmp_path)
    assert idx[(100, 0)] == T_SWAP and idx[(100, 0)] in EP.TOUCH_TOPICS
    assert ranges == [(100, 199)] and EP.coverage_gaps(ranges, 100, 199) == []


def test_gate_pools_verdict_keys_lowercased(tmp_path):
    with gzip.open(tmp_path / "gate_pools.jsonl.gz", "wt") as f:
        f.write(json.dumps({"pool": "0xABCDEF", "verdict": "VERIFIED"}) + "\n")
    assert R.load_pool_verdicts(tmp_path / "gate_pools.jsonl.gz") == {"0xabcdef": "VERIFIED"}
    assert R.load_pool_verdicts(tmp_path / "nope.gz") is None


def test_open_tx_index_is_the_block_end_deciding_log():
    recs = [rec(10, C, [pos(net=1.0)], li=0, tx_index=3), rec(10, E_, [pos(net=9.0)], li=1, tx_index=9)]
    eps, _ = build_episodes(recs)
    assert len(eps) == 1 and eps[0]["open_tx_index"] == 9 and eps[0]["open_log_index"] == 1 and eps[0]["peak_net_usd"] == 9.0
    # the any-positive diagnostic keeps the FIRST positive log (old semantics)
    anyp, _ = build_episodes_anypos(recs)
    assert anyp[0]["open_tx_index"] == 3


def test_attribution_low_coverage_flag_propagates_to_report(tmp_path):
    d, sh = f1_scenario(tmp_path)
    attr = {"summary": {"flags": ["ATTRIBUTION_LOW_COVERAGE"]}, "episodes": []}
    rep = R.build_report(d, {"status": "OK"}, attr, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert "ATTRIBUTION_LOW_COVERAGE" in rep["report_flags"]
    attr2 = {"summary": {"flags": ["EPISODES_UNFILTERED"]}, "episodes": []}
    assert "EPISODES_UNFILTERED" in R.build_report(d, {"status": "OK"}, attr2, V2ALL, shards_dir=sh)["report_flags"]


# ---------------- r3g: block-end semantics, intra-block class, clusters ----------------
D8803 = "0x8803c117" + "00" * 16                     # the dislocated V2 WETH/USDG pool of the real case
P_MAIN = "0x52e65b17" + "00" * 16                    # main V3 counterpart (touched by the arb tx at log 35)
CPS = [P_MAIN] + ["0x" + f"{i:02x}" * 20 for i in range(1, 12)]     # 12 counterpart pools
BLK = 81647823


def tx_lg(b, li, topic, tx):
    d = lg(b, li, topic)
    d["transactionHash"] = tx
    return d


def case_8803(tmp_path):
    """0x8803 / block 81647823: positive at log 5 (tx 2) and log 16 (tx 4) vs ~12 counterparts; the arb tx 7 neutralises it
    at log 32 (D) and log 35 (the V3 counterpart, SAME tx 7)."""
    pos_sigs = [sig(cheap=D8803, exp=cp, net=100.0 + j) for j, cp in enumerate(CPS)]
    pos_sigs2 = [sig(cheap=D8803, exp=cp, net=90.0 + j) for j, cp in enumerate(CPS)]
    neg_sigs = [sig(cheap=D8803, exp=cp, net=-1.0) for cp in CPS[:6]]       # half: negative; other half: no signal at all
    recs = [rec(BLK, D8803, pos_sigs, li=5, tx_index=2), rec(BLK, D8803, pos_sigs2, li=16, tx_index=4),
            rec(BLK, D8803, neg_sigs, li=32, tx_index=7), rec(BLK, P_MAIN, [], li=35, tx_index=7),
            rec(BLK + 1, "0x" + "ab" * 20, [], li=1, tx_index=0)]
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, recs)
    sh = tmp_path / "sh"
    sh.mkdir()
    write_shard(sh, BLK, BLK + 1, [tx_lg(BLK, 5, T_SWAP, "0xtx2"), tx_lg(BLK, 16, T_SWAP, "0xtx4"), tx_lg(BLK, 32, T_SWAP, "0xtx7"),
                                   tx_lg(BLK, 35, T_SWAP, "0xtx7"), tx_lg(BLK + 1, 1, T_SWAP, "0xtx9")])
    return d, sh


def test_0x8803_block_81647823_no_headline_episode_intra_block_dedup_12_to_1(tmp_path):
    d, sh = case_8803(tmp_path)
    allp = {p: "VERIFIED" for p in [D8803, *CPS]}
    venues = {p: ("v2", "f") for p in allp}
    rep = R.build_report(d, {"status": "OK"}, None, venues, pool_verdicts=allp, shards_dir=sh)
    assert rep["episodes_included"] == 0 and rep["clusters"]["n_clusters"] == 0           # nothing capturable at qb+1
    ib = rep["intra_block_only"]
    assert ib["pre_dedup"]["count"] == 12                                                # 12 counterpart pairs ...
    assert ib["post_dedup"]["clusters"] == 1                                              # ... but ONE (pool, block) cluster
    assert ib["post_dedup"]["value_sum_usd"] == 111.0                                     # max counterpart (100 + 11), not the sum
    assert ib["pre_dedup"]["peak_sum_usd"] == sum(100.0 + j for j in range(12))           # 1266 summed per pair (the old overcount)
    assert ib["closed_by_later_tx"] == 12 and ib["closed_by_same_tx"] == 0               # opened by tx 2, neutralised by tx 7
    assert ib["tx_gap_p50"] == 5.0                                                        # 7 - 2
    # the old any-positive semantics (secondary diagnostic) WOULD have created the 12 phantom episodes
    assert rep["any_positive_in_block"]["metrics"]["n_episodes"] == 12
    assert "块内抹平" in R.render_md(rep)


def test_0x8803_intra_records_log_gaps_and_close_ends():
    # direct builder check with the tx lookup (log 35 closes the V3 counterpart, log 32 the others)
    pos_sigs = [sig(cheap=D8803, exp=cp, net=100.0 + j) for j, cp in enumerate(CPS[:2])]
    recs = [rec(BLK, D8803, pos_sigs, li=5, tx_index=2), rec(BLK, D8803, [], li=32, tx_index=7), rec(BLK, P_MAIN, [], li=35, tx_index=7)]
    table = {(BLK, 5): T_SWAP, (BLK, 32): T_SWAP, (BLK, 35): T_SWAP}
    txs = {(BLK, 5): "a", (BLK, 32): "c", (BLK, 35): "c"}
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table), tx_lookup=lambda b, li: txs.get((b, li)))
    assert eps == []
    ib = {r["pool_expensive"]: r for r in cov["intra_block"]}
    r_main, r_other = ib[CPS[0]], ib[CPS[1]]
    assert (r_main["open_log_index"], r_main["close_log_index"], r_main["log_gap"], r_main["tx_gap"], r_main["same_tx"]) == (5, 35, 30, 5, False)
    assert (r_other["close_log_index"], r_other["log_gap"], r_other["same_tx"]) == (32, 27, False)   # key (D, p1): last touch is D's log 32


def test_intra_block_same_tx_flag():
    recs = [rec(10, C, [pos(net=3.0)], li=5, tx_index=4), rec(10, C, [], li=6, tx_index=4)]
    table = {(10, 5): T_SWAP, (10, 6): T_SWAP}
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table), tx_lookup=lambda b, li: "samehash")
    assert eps == [] and len(cov["intra_block"]) == 1 and cov["intra_block"][0]["same_tx"] is True
    assert cov["intra_block"][0]["log_gap"] == 1 and cov["intra_block"][0]["tx_gap"] == 0
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table), tx_lookup=lambda b, li: f"h{li}")
    assert cov["intra_block"][0]["same_tx"] is False
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table))                      # no tx info anywhere but tx_index equal
    assert cov["intra_block"][0]["same_tx"] is None or cov["intra_block"][0]["same_tx"] is True


def test_genuine_block_end_open_then_closed_next_block():
    recs = [rec(10, C, [pos(net=5.0)], li=0, tx_index=1), rec(11, E_, [sig(net=-1.0)], li=0, tx_index=0)]
    eps, cov = build_episodes(recs)
    assert len(eps) == 1 and cov["intra_block"] == []
    e = eps[0]
    assert (e["open_block"], e["close_block"], e["duration_blocks"], e["status"], e["peak_net_usd"]) == (10, 11, 1, "CLOSED", 5.0)


def test_last_touch_negative_beats_earlier_positive_but_later_positive_reopens():
    recs = [rec(10, C, [pos(net=5.0)], li=0), rec(10, C, [sig(net=-2.0)], li=1),     # pos then neg: closed at block end
            rec(11, C, [sig(net=-2.0)], li=0), rec(11, C, [pos(net=7.0)], li=1)]     # neg then pos: OPEN at block end
    eps, cov = build_episodes(recs)
    assert [(e["open_block"], e["peak_net_usd"]) for e in eps] == [(11, 7.0)] and len(cov["intra_block"]) == 1
    assert cov["intra_block"][0]["block"] == 10 and cov["intra_block"][0]["peak_net_usd"] == 5.0


def mkep(a, b, o, c, v, **k):
    d = {"episode_id": f"{a}|{b}|{o}", "pool_cheap": a, "pool_expensive": b, "open_block": o, "close_block": c, "peak_net_usd": v,
         "peak_signal": {"would_block": []}, "would_order": False}
    d.update(k)
    return d


def test_cluster_one_cheap_pool_three_counterparts_value_is_max_not_sum():
    eps = [mkep("d", "p1", 10, 13, 10.0), mkep("d", "p2", 11, 14, 30.0), mkep("d", "p3", 12, 15, 20.0)]
    cl = R.build_clusters(eps, 100)
    assert len(cl) == 1
    c = cl[0]
    assert (c["value_usd"], c["sum_of_pairs_usd"], c["n_pairs"]) == (30.0, 60.0, 3)
    assert (c["open_block"], c["close_block"], c["duration_blocks"]) == (10, 15, 5)
    sec = R.cluster_section(cl, eps)
    assert sec["value_sum"] == 30.0 and sec["pre_dedup_pair_level"]["peak_sum_usd"] == 60.0 and sec["n_clusters"] == 1
    assert sec["pre_dedup_pair_level"]["episodes"] == 3 and sec["post_dedup_cluster_level"]["clusters"] == 1


def test_cluster_requires_pool_sharing_and_interval_overlap():
    # same pool but disjoint intervals [10,12) and [12,14): touching boundaries do NOT overlap
    assert len(R.build_clusters([mkep("d", "p1", 10, 12, 1.0), mkep("d", "p2", 12, 14, 2.0)], 50)) == 2
    # overlapping intervals but no shared pool
    assert len(R.build_clusters([mkep("a", "b", 10, 14, 1.0), mkep("c", "e", 11, 15, 2.0)], 50)) == 2
    # transitive: A~B (share d, overlap), B~C (share p2, overlap), A!~C directly
    cl = R.build_clusters([mkep("d", "p1", 10, 12, 1.0), mkep("d", "p2", 11, 14, 5.0), mkep("x", "p2", 13, 16, 3.0)], 50)
    assert len(cl) == 1 and cl[0]["value_usd"] == 5.0 and (cl[0]["open_block"], cl[0]["close_block"]) == (10, 16)
    # a still-open episode extends to window_end+1 and overlaps a later one
    cl = R.build_clusters([mkep("d", "p1", 10, None, 4.0, status="RIGHT_CENSORED"), mkep("d", "p2", 40, 41, 9.0)], 50)
    assert len(cl) == 1 and cl[0]["status"] == "RIGHT_CENSORED" and cl[0]["close_block"] is None and cl[0]["duration_blocks"] is None


def test_cluster_level_funnel_all_vs_any_and_would_order():
    e1 = mkep("d", "p1", 10, 13, 10.0, peak_signal={"would_block": ["A"]}, would_order=True)
    e2 = mkep("d", "p2", 11, 14, 20.0, peak_signal={"would_block": ["A", "B"]})
    e3 = mkep("q", "r", 10, 11, 5.0, peak_signal={"would_block": ["B"]})
    cl = R.build_clusters([e1, e2, e3], 50)
    sec = R.cluster_section(cl, [e1, e2, e3])
    f = sec["funnel"]
    assert f["A"] == {"all_blocked_clusters": 1, "all_blocked_value_usd": 20.0, "any_blocked_clusters": 1, "any_blocked_value_usd": 20.0}
    assert f["B"]["all_blocked_clusters"] == 1 and f["B"]["all_blocked_value_usd"] == 5.0        # only cluster {q,r}
    assert f["B"]["any_blocked_clusters"] == 2 and f["B"]["any_blocked_value_usd"] == 25.0
    assert (sec["would_order_any"], sec["would_order_all"], sec["would_order_value_any_usd"]) == (1, 0, 20.0)


def test_cluster_section_degenerate_uses_closed_clusters():
    eps = [mkep(f"a{i}", f"b{i}", 10 + 10 * i, 12 + 10 * i, 1.0) for i in range(19)]
    sec = R.cluster_section(R.build_clusters(eps, 500), eps)
    assert sec["degenerate"] is True and sec["conclusion"].startswith("DEGENERATE")
    eps.append(mkep("a99", "b99", 300, 302, 1.0))
    assert R.cluster_section(R.build_clusters(eps, 500), eps)["degenerate"] is False


def test_hook_signal_statistics():
    hk = sig(cheap=C, exp=E_, net=1.0, hook_unmodeled=True)
    hk2 = sig(cheap=C, exp=E_, net=2.0, would_block=["V4_HOOKS_NONZERO"])
    hk3 = sig(cheap=X, exp=E_, net=3.0, hook_unmodeled=True)
    plain = sig(cheap=X, exp=C, net=1.0)
    _, cov = build_episodes([rec(10, C, [hk, hk2, hk3, plain])])
    assert cov["hook_signals"] == 3 and cov["hook_pools"] == 3 and cov["hook_pairs"] == 2


def test_intra_block_dedup_is_per_block_and_headline_in_markdown(tmp_path):
    mk = lambda b, a, c_, v: {"block": b, "pool_cheap": a, "pool_expensive": c_, "peak_net_usd": v, "log_gap": 1, "tx_gap": 1, "same_tx": False}
    sec = R.intra_block_section([mk(10, "d", "p1", 5.0), mk(10, "d", "p2", 9.0), mk(11, "d", "p1", 4.0)])
    assert sec["pre_dedup"]["count"] == 3 and sec["post_dedup"]["clusters"] == 2        # same pool, different block -> separate
    assert sec["post_dedup"]["value_sum_usd"] == 13.0                                    # max(5,9) + 4
    d, sh = f1_scenario(tmp_path)
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    md = R.render_md(rep)
    assert rep["clusters"]["conclusion"] in md and "机会簇" in md and "pair 级" in md


# ---------------- r3h ----------------
BAD = "0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269"
GOOD1, GOOD2 = "0x" + "a1" * 20, "0x" + "a2" * 20
V2G = {k: ("v2", "f") for k in (BAD, GOOD1, GOOD2, C, E_, X)}


def verified(*pools):
    return {p: "VERIFIED" for p in pools}


def test_load_exclude_pools_formats_and_prior_gate_pools(tmp_path):
    f = tmp_path / "ex.json"
    f.write_text(json.dumps({"pools": [BAD.upper().replace("0X", "0x"), GOOD1], "reasons": {BAD: "ENGINE_TICK_DIVERGENCE"}}))
    m = EP.load_exclude_pools(f)
    assert m == {BAD: "ENGINE_TICK_DIVERGENCE", GOOD1: "KNOWN_BAD_POOL"}
    f.write_text(json.dumps([GOOD2]))
    assert EP.load_exclude_pools(f) == {GOOD2: "KNOWN_BAD_POOL"}
    prior = tmp_path / "gate_pools.jsonl.gz"
    with gzip.open(prior, "wt") as g:
        for pool, v in ((BAD, "TICK_NET_MISMATCH"), (GOOD1, "VERIFIED"), (GOOD2, "BITMAP_MISMATCH"), (C.upper().replace("0X", "0x"), "TICK_NET_MISMATCH")):
            g.write(json.dumps({"pool": pool, "verdict": v}) + "\n")
    prior2 = tmp_path / "p2.jsonl.gz"
    with gzip.open(prior2, "wt") as g:
        g.write(json.dumps({"pool": E_, "verdict": "TICK_NET_MISMATCH"}) + "\n")
    auto = EP.load_exclude_pools(None, [prior, prior2])
    assert auto == {BAD: "PRIOR_TICK_NET_MISMATCH", C: "PRIOR_TICK_NET_MISMATCH", E_: "PRIOR_TICK_NET_MISMATCH"}   # only TICK_NET_MISMATCH
    f.write_text(json.dumps({"pools": [BAD], "reasons": {BAD: "MANUAL"}}))
    assert EP.load_exclude_pools(f, [prior])[BAD] == "MANUAL"                                                       # explicit wins
    assert EP.load_exclude_pools(None) == {}


def test_known_bad_pool_episode_excluded_from_headline_and_listed(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, BAD, [sig(cheap=BAD, exp=GOOD1, net=5.75)], li=0), rec(10, GOOD2, [sig(cheap=GOOD2, exp=GOOD1, net=1.0)], li=1)])
    vd = verified(BAD, GOOD1, GOOD2)
    rep = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=vd, exclude_pools={BAD: "ENGINE_TICK_DIVERGENCE"})
    assert rep["episodes_included"] == 1 and rep["clusters"]["value_sum"] == 1.0           # the $5.75 episode is gone from the headline
    kb = rep["known_bad_pool_excluded"]
    assert kb["episodes"] == 1 and kb["peak_sum_usd"] == 5.75 and kb["by_reason"] == {"ENGINE_TICK_DIVERGENCE": 1}
    assert kb["items"][0]["pools"] == [BAD, GOOD1] and kb["items"][0]["reason"] == "ENGINE_TICK_DIVERGENCE"
    rep0 = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=vd)                  # without the list both count
    assert rep0["episodes_included"] == 2 and rep0["known_bad_pool_excluded"]["episodes"] == 0
    # either leg (cheap OR expensive) triggers it; case-insensitive
    rep2 = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=vd, exclude_pools={GOOD1.upper().replace("0X", "0x"): "X"})
    assert rep2["episodes_included"] == 0 and rep2["known_bad_pool_excluded"]["episodes"] == 2


def test_known_bad_pool_removes_intra_block_and_cli_flags(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, BAD, [sig(cheap=BAD, exp=GOOD1, net=3.0)], li=0, tx_index=1), rec(10, BAD, [], li=1, tx_index=2)])
    rep = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=verified(BAD, GOOD1), exclude_pools={BAD: "BAD"})
    assert rep["intra_block_only"]["pre_dedup"]["count"] == 0
    assert rep["known_bad_pool_excluded"]["intra_block_records"] == 1 and rep["known_bad_pool_excluded"]["intra_block_peak_sum_usd"] == 3.0
    prior = tmp_path / "gp.jsonl.gz"
    with gzip.open(prior, "wt") as g:
        g.write(json.dumps({"pool": BAD, "verdict": "TICK_NET_MISMATCH"}) + "\n")
    a = R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m", "--exclude-pools", "e.json",
                      "--prior-gate-pools", str(prior), "--prior-gate-pools", "p2", "--bucket-seconds", "600"])
    assert str(a.exclude_pools) == "e.json" and len(a.prior_gate_pools) == 2 and a.bucket_seconds == 600
    out = tmp_path / "eps.json"
    ex = tmp_path / "ex.json"
    ex.write_text(json.dumps([BAD]))
    d2 = tmp_path / "d2.jsonl.gz"
    write_dec(d2, [rec(10, BAD, [sig(cheap=BAD, exp=GOOD1, net=3.0)], li=0), rec(10, GOOD2, [sig(cheap=GOOD2, exp=GOOD1, net=1.0)], li=1)])
    assert EP.main(["--decisions", str(d2), "--no-touch-filter", "--exclude-pools", str(ex), "--out", str(out)]) == 0
    got = {e["pool_cheap"]: e["excluded_pool_reason"] for e in json.loads(out.read_text())["episodes"]}
    assert got == {BAD: "KNOWN_BAD_POOL", GOOD2: None}                                    # only the episode touching BAD is annotated


def test_unverified_tax_excluded_from_all_value_metrics(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    unk = sig(cheap=GOOD1, exp=GOOD2, net=23.0)
    unk["estimate"]["tax_status"] = "UNKNOWN"
    other = sig(cheap=C, exp=E_, net=2.0)                                                       # peak KNOWN
    mixed_hi = sig(cheap=X, exp=E_, net=9.0)                                                    # peak signal is tax-KNOWN ...
    mixed_lo = sig(cheap=X, exp=E_, net=1.0)
    mixed_lo["estimate"]["tax_status"] = "UNKNOWN"                                              # ... but another positive one is not -> any
    intra_unk = sig(cheap=BAD, exp=GOOD1, net=8.0)
    intra_unk["estimate"]["tax_status"] = "UNKNOWN"
    write_dec(d, [rec(10, GOOD1, [unk, other, mixed_hi, mixed_lo], li=0), rec(11, GOOD1, [intra_unk], li=0), rec(11, BAD, [], li=1)])
    vd = verified(BAD, GOOD1, GOOD2, C, E_, X)
    rep = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=vd)
    assert rep["episodes_included"] == 1 and rep["clusters"]["value_sum"] == 2.0                 # only the fully-KNOWN one
    tu = rep["tax_unverified"]
    assert tu["label"] == "未核实税，不计入" and tu["episodes"] == 2 and tu["peak_sum_usd"] == 23.0 + 9.0
    assert rep["intra_block_only"]["pre_dedup"]["count"] == 0 and tu["intra_block_records"] == 1 and tu["intra_block_peak_sum_usd"] == 8.0
    assert "TAX_UNKNOWN" not in rep["funnel"]["gates"] or rep["funnel"]["gates"]["TAX_UNKNOWN"]["blocked_episodes"] == 0   # funnel totals exclude them
    assert "未核实税，不计入" in R.render_md(rep)


def test_ex_top5_clusters_hand_computed():
    vals = [100.0, 50.0, 40.0, 30.0, 20.0, 10.0, 8.0, 6.0, 4.0, 2.0]
    eps = [mkep(f"a{i}", f"b{i}", 10 + 10 * i, 12 + 10 * i, v) for i, v in enumerate(vals)]
    sec = R.cluster_section(R.build_clusters(eps, 500), eps)["ex_top5"]
    assert (sec["removed"], sec["count"], sec["value_sum"]) == (5, 5, 30.0)
    assert sec["value_p50"] == 6.0 and abs(sec["value_p90"] - 9.2) < 1e-12              # sorted 2,4,6,8,10: idx 3.6 -> 8+.6*(10-8)
    small = R.cluster_section(R.build_clusters(eps[:3], 500), eps[:3])["ex_top5"]
    assert (small["removed"], small["count"], small["value_sum"]) == (3, 0, 0)


def test_time_series_hourly_buckets_from_recv_ns_median_and_worst(tmp_path):
    HOUR = 3600
    s_ = lambda t: int(t * 1e9)
    d = tmp_path / "d.jsonl.gz"
    recs = [rec(100, C, [sig(cheap=C, exp=E_, net=10.0)], li=0, recv_ns=s_(0)), rec(101, E_, [], li=0, recv_ns=s_(5)),          # hour 0: close after 1
            rec(200, X, [sig(cheap=X, exp=E_, net=4.0)], li=0, recv_ns=s_(HOUR + 10)), rec(201, E_, [], li=0, recv_ns=s_(HOUR + 20)),
            rec(300, GOOD1, [sig(cheap=GOOD1, exp=GOOD2, net=1.0)], li=0, recv_ns=s_(2 * HOUR + 1)),
            rec(301, GOOD2, [], li=0, recv_ns=s_(2 * HOUR + 2)),
            rec(310, GOOD1, [sig(cheap=GOOD1, exp=GOOD2, net=7.0)], li=0, recv_ns=s_(2 * HOUR + 3)), rec(310, GOOD1, [], li=1, recv_ns=s_(2 * HOUR + 3)),   # intra in hour 2
            rec(400, X, [], li=0, recv_ns=s_(3 * HOUR + 600))]                                                      # trailing partial hour (600 s)
    write_dec(d, recs)
    rep = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=verified(C, E_, X, GOOD1, GOOD2))
    ts = rep["time_series"]
    assert ts["available"] and ts["time_source"] == "decisions.recv_ns" and ts["n_buckets"] == 4 and ts["n_full_buckets"] == 3
    assert ts["partial_bucket"]["bucket"] == 3 and ts["partial_bucket"]["partial"] is True and ts["partial_bucket"]["seconds"] == 600.0
    b = {r["bucket"]: r for r in ts["buckets"]}
    assert b[0]["clusters"] == 1 and b[0]["cluster_value_usd"] == 10.0
    assert b[1]["clusters"] == 1 and b[1]["cluster_value_usd"] == 4.0
    assert b[2]["clusters"] == 1 and b[2]["cluster_value_usd"] == 1.0 and b[2]["intra_block_value_usd"] == 7.0 and b[2]["intra_block_clusters"] == 1
    assert ts["worst_bucket"]["bucket"] == 2 and ts["median_bucket"]["bucket"] == 1 and ts["best_bucket"]["bucket"] == 0
    rep2 = R.build_report(d, {"status": "OK"}, None, V2G, pool_verdicts=verified(C, E_, X, GOOD1, GOOD2))
    assert R.build_time_series([], [], [], None, {}, 3600, None) == {"available": False}
    # a configurable bucket: 30-minute buckets split hour 0 vs the rest
    cl = R.build_clusters([mkep("a", "b", 100, 101, 1.0), mkep("c", "d", 200, 201, 2.0)], 500)
    small = R.build_time_series(cl, [], [], None, {100: 0.0, 200: 1000.0}, 600, "x")
    assert [r["bucket"] for r in small["buckets"]] == [0, 1]


def test_time_series_prefers_shard_block_timestamps_and_eaten_count(tmp_path):
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(100, C, [sig(cheap=C, exp=E_, net=3.0)], li=0, recv_ns=10**9), rec(101, E_, [], li=0, recv_ns=2 * 10**9)])
    sh = tmp_path / "sh"
    sh.mkdir()
    l0, l1 = tx_lg(100, 0, T_SWAP, "0xa"), tx_lg(101, 0, T_SWAP, "0xb")
    l0["blockTimestamp"], l1["blockTimestamp"] = hex(5000), hex(9000)
    write_shard(sh, 100, 101, [l0, l1])
    eid = f"{C}|{E_}|100"
    attr = {"summary": {}, "episodes": [{"episode_id": eid, "taken_by_incumbent": True, "incumbent_validation": "CONFIRMED",
                                          "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 2.0}}]}
    rep = R.build_report(d, {"status": "OK"}, attr, V2G, pool_verdicts=verified(C, E_), shards_dir=sh, bucket_seconds=1000.0)
    ts = rep["time_series"]
    assert ts["time_source"] == "shards.blockTimestamp" and ts["buckets"][0]["eaten_episodes"] == 1


def test_actual_vs_theoretical_confirmed_only_totals_median_sum():
    eps = [mkep("a", "b", 10, 12, 10.0), mkep("c", "d", 10, 12, 6.0), mkep("e", "f", 10, 12, 4.0), mkep("g", "h", 10, 12, 100.0)]
    row = lambda e, st, usd: {"episode_id": e["episode_id"], "taken_by_incumbent": True, "incumbent_validation": st,
                              "incumbent_gross_profit": {"usd": usd}}
    attr = {"episodes": [row(eps[0], "CONFIRMED", 3.0), row(eps[1], "CONFIRMED", 1.0), row(eps[2], "AMBIGUOUS", 500.0),
                         {"episode_id": eps[3]["episode_id"], "taken_by_incumbent": False}]}
    v = R.actual_vs_theoretical(eps, attr)
    c = v["confirmed_only"]
    assert (c["matched"], c["theoretical_sum"], c["actual_sum"], c["actual_median"], c["theoretical_median"]) == (2, 16.0, 4.0, 2.0, 8.0)
    a = v["all_matched_unvalidated"]
    assert (a["matched"], a["actual_sum"], a["theoretical_sum"]) == (3, 504.0, 20.0)       # ambiguous 500 only in the labelled total
    assert v["by_validation"] == {"CONFIRMED": 2, "AMBIGUOUS": 1} and len(v["rows"]) == 3
    assert R.actual_vs_theoretical(eps, None) == {"available": False}


def test_attribution_section_headline_gross_is_confirmed_only():
    eps = [{"episode_id": f"e{i}"} for i in range(4)]
    mk_ = lambda i, st, usd: {"episode_id": f"e{i}", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0, "incumbent_to": "r",
                              "incumbent_validation": st, "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": usd}}
    attr = {"episodes": [mk_(0, "CONFIRMED", 2.0), mk_(1, "AMBIGUOUS", 340.0), mk_(2, "UNCONFIRMED", 528.0), mk_(3, None, 7.0)]}
    s = R.attribution_section(eps, attr)
    assert s["incumbent_gross_profit_usd_sum"] == 2.0                                          # the big unvalidated ones do not count
    v = s["incumbent_validation_taken"]
    assert v["CONFIRMED"] == {"count": 1, "gross_usd_sum": 2.0} and v["AMBIGUOUS"]["gross_usd_sum"] == 340.0
    assert v["UNCONFIRMED"]["count"] == 1 and v["UNKNOWN"] == {"count": 1, "gross_usd_sum": 7.0}
    assert "CONFIRMED" in s["conclusion"] and "AMBIGUOUS 1" in s["conclusion"]


# ---------------- r3h review items m1-m5, A6, B6 ----------------
def test_logindex_monotonicity_counted_and_flagged(tmp_path):
    recs = [rec(10, C, li=3), rec(10, C, li=7), rec(10, C, li=5), rec(10, C, li=6), rec(10, C, li=2),     # 7>5 and 6>2: 2 inversions
            rec(11, C, li=1), rec(11, C, li=2), rec(12, C, li=0)]                                          # new block resets the order
    _, cov = build_episodes(recs)
    assert cov["logindex_inversions"] == 2
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, recs)
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED"}, warn=lambda m: None)
    assert "LOGINDEX_NOT_MONOTONIC" in rep["report_flags"] and rep["episode_builder"]["logindex_inversions"] == 2
    _, cov = build_episodes([rec(10, C, li=1), rec(10, C, li=1), rec(10, C, li=2)])                        # equal is not an inversion
    assert cov["logindex_inversions"] == 0
    write_dec(d, [rec(10, C, li=1), rec(10, C, li=2)])
    assert "LOGINDEX_NOT_MONOTONIC" not in R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED"}, warn=lambda m: None)["report_flags"]


def test_degradation_prefix_on_conclusions_lists_active_flags(tmp_path):
    d, sh = f1_scenario(tmp_path)
    attr = {"summary": {"flags": ["ATTRIBUTION_LOW_COVERAGE"]}, "episodes": []}
    gate = {"status": "OK", "venues": {"v2": {"rate": 0.5, "total": 10}}}
    rep = R.build_report(d, gate, attr, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    flags = rep["report_flags"]
    assert "ATTRIBUTION_LOW_COVERAGE" in flags and "VENUE_UNHEALTHY" in flags
    pre = f"[降级: {', '.join(flags)}] "
    assert rep["clusters"]["conclusion"].startswith(pre) and rep["attribution"]["conclusion"].startswith(pre)
    assert rep["clusters"]["conclusion"].count("[降级") == 1                                      # not stacked twice
    clean = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert clean["report_flags"] == [] and "降级" not in clean["clusters"]["conclusion"]


def test_cluster_level_attribution_min_lag_and_eaten_ratio():
    e1, e2 = mkep("d", "p1", 10, 14, 5.0), mkep("d", "p2", 11, 15, 6.0)          # one cluster, two eaten episodes
    e5 = mkep("d", "p3", 12, 13, 1.0)                                             # same cluster as e1/e2, NOT eaten
    e3 = mkep("x", "y", 10, 12, 1.0)                                              # cluster 2: not eaten
    e4 = mkep("u", "v", 10, 12, 1.0)                                              # cluster 3: eaten at lag 3
    cl = R.build_clusters([e1, e2, e5, e3, e4], 100)
    row = lambda e, lag: {"episode_id": e["episode_id"], "taken_by_incumbent": True, "lag_blocks": lag}
    attr = {"episodes": [row(e1, 3), row(e2, 1), row(e4, 3), {"episode_id": e3["episode_id"], "taken_by_incumbent": False}]}
    s = R.cluster_attribution(cl, attr)
    assert (s["clusters_total"], s["clusters_eaten"]) == (3, 2) and abs(s["eaten_ratio"] - 2 / 3) < 1e-12
    assert s["lag_distribution"] == {1: 1, 3: 1} and s["lag1_ratio"] == 0.5 and s["lag_p50"] == 2.0   # min lag per cluster: 1 and 3
    assert R.cluster_attribution(cl, None) == {"available": False}


def test_a6_later_unjoinable_log_makes_close_uncertain():
    # K open from block 10; block 11: a Swap with no signal for K (would close) is followed by an UNJOINABLE log on E_
    table = {(10, 0): T_SWAP, (11, 0): T_SWAP}                                    # (11, 1) missing from the shards
    recs = [rec(10, C, [pos()], li=0), rec(11, C, li=0), rec(11, E_, li=1)]
    eps, cov = build_episodes(recs, topic_lookup=lookup_of(table))
    e = eps[0]
    assert e["status"] == "RIGHT_CENSORED" and e["uncertain_reasons"] == {"JOIN_MISS": 1} and cov["join_misses"] == 1
    # same data with the unjoinable log BEFORE the swap: the swap decides -> closed
    recs2 = [rec(10, C, [pos()], li=0), rec(11, E_, li=0), rec(11, C, li=1)]
    eps2, cov2 = build_episodes(recs2, topic_lookup=lookup_of({(10, 0): T_SWAP, (11, 1): T_SWAP}))
    assert eps2[0]["status"] == "CLOSED" and eps2[0]["close_block"] == 11 and cov2["join_misses"] == 1


def test_b6_right_censored_clusters_not_in_le1_denominator():
    eps = [mkep("a1", "b1", 10, 11, 1.0), mkep("a2", "b2", 20, 21, 1.0), mkep("a3", "b3", 30, 33, 1.0),
           mkep("a4", "b4", 40, None, 1.0, status="RIGHT_CENSORED"), mkep("a5", "b5", 50, None, 1.0, status="RIGHT_CENSORED")]
    sec = R.cluster_section(R.build_clusters(eps, 100), eps)
    assert sec["n_clusters"] == 5 and sec["n_closed"] == 3
    assert abs(sec["closed_le1_block_ratio"] - 2 / 3) < 1e-12                       # 2 of the 3 CLOSED clusters, not 2 of 5
    assert abs(sec["right_censored_share"] - 2 / 5) < 1e-12


def test_m4_dropped_unopened_uncertain_counter_and_m5_caveats(tmp_path):
    capped = {"pool_cheap": C, "pool_expensive": E_, "gate_outcome": "x", "would_block": [], "record_all_capped": True}
    eps, cov = build_episodes([rec(10, C, [capped]), rec(11, C, [sig(ok=False)])])
    assert eps == [] and cov["dropped_unopened_uncertain"] == 2
    eps, cov = build_episodes([rec(10, C, [pos()]), rec(11, C, [capped])])                # already open: uncertain, not "dropped"
    assert cov["dropped_unopened_uncertain"] == 0 and eps[0]["uncertain_blocks"] == 1
    d = tmp_path / "d.jsonl.gz"
    write_dec(d, [rec(10, C, [capped])])
    rep = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={C: "VERIFIED"}, warn=lambda m: None)
    assert rep["episode_builder"]["dropped_unopened_uncertain"] == 1
    assert any("dropped_unopened_uncertain" in c for c in rep["caveats"])
    assert any("块内抹平记录未按 hook/tick" in c for c in rep["caveats"])


def test_time_series_emits_empty_buckets_and_partial_excluded_from_stats():
    cl = R.build_clusters([mkep("a", "b", 100, 101, 5.0), mkep("c", "d", 300, 301, 9.0)], 1000)
    bt = {100: 0.0, 200: 1000.0, 300: 2100.0, 400: 2500.0}                       # bucket=1000s: 0,1,2 ; last block at 2500 -> bucket 2 partial (500s)
    ts = R.build_time_series(cl, [], [], None, bt, 1000.0, "x")
    assert [r["bucket"] for r in ts["buckets"]] == [0, 1, 2]
    assert [r["clusters"] for r in ts["buckets"]] == [1, 0, 1] and ts["buckets"][1]["cluster_value_usd"] == 0.0     # empty bucket = zeros
    assert ts["partial_bucket"]["bucket"] == 2 and ts["partial_bucket"]["seconds"] == 500.0
    assert ts["n_full_buckets"] == 2
    assert ts["best_bucket"]["bucket"] == 0 and ts["worst_bucket"]["bucket"] == 1 and ts["median_bucket"]["bucket"] == 1   # 9.0 in the partial bucket is ignored
    # a gap of several empty buckets is fully materialised
    gap = R.build_time_series(R.build_clusters([mkep("a", "b", 1, 2, 1.0), mkep("c", "d", 9, 10, 2.0)], 99), [], [], None,
                              {1: 0.0, 9: 5000.0, 10: 5999.0}, 1000.0, "x")
    assert [r["bucket"] for r in gap["buckets"]] == [0, 1, 2, 3, 4, 5] and gap["partial_bucket"]["bucket"] == 5
    assert [r["clusters"] for r in gap["buckets"]] == [1, 0, 0, 0, 0, 1]
    # exactly-full last bucket (span == bucket_seconds is impossible after floor: span 0 -> a zero-second partial)
    z = R.build_time_series([], [], [], None, {1: 0.0, 2: 2000.0}, 1000.0, "x")
    assert z["partial_bucket"]["seconds"] == 0.0 and z["n_full_buckets"] == 2


def cluster_attr_fixture():
    e1, e2, e3 = mkep("d", "p1", 10, 13, 10.0), mkep("d", "p2", 11, 14, 30.0), mkep("x", "y", 10, 12, 4.0)
    cl = R.build_clusters([e1, e2, e3], 100)
    row = lambda e, tx, st, usd: {"episode_id": e["episode_id"], "taken_by_incumbent": True, "incumbent_tx_hash": tx,
                                  "incumbent_validation": st, "incumbent_gross_profit": {"usd": usd}}
    attr = {"episodes": [row(e1, "0xa", "CONFIRMED", 3.0), row(e2, "0xb", "CONFIRMED_SINK", 4.5), row(e3, "0xc", "AMBIGUOUS", 99.0)]}
    return cl, attr


def test_cluster_level_actual_vs_theoretical_sums_confirmed_and_lists_unconfirmed_separately():
    cl, attr = cluster_attr_fixture()
    v = R.cluster_actual_vs_theoretical(cl, attr)
    assert v["clusters_with_confirmed_incumbent"] == 1
    r = v["rows"][0]
    assert (r["cluster_value_usd"], r["actual_confirmed_usd"], r["confirmed_incumbents"]) == (30.0, 7.5, 2)   # value=max(10,30); actual=3+4.5
    assert (v["theoretical_sum"], v["actual_sum"], v["theoretical_median"], v["actual_median"]) == (30.0, 7.5, 30.0, 7.5)
    n = v["clusters_without_confirmed_incumbent"]
    assert n["count"] == 1 and n["theoretical_sum"] == 4.0                                                    # AMBIGUOUS cluster is listed apart
    assert R.cluster_actual_vs_theoretical(cl, None) == {"available": False}
    # the same incumbent tx matched twice is not double counted
    attr2 = {"episodes": [dict(attr["episodes"][0]), dict(attr["episodes"][1], incumbent_tx_hash="0xa")]}
    assert R.cluster_actual_vs_theoretical(cl, attr2)["rows"][0]["confirmed_incumbents"] == 1


def test_magnitude_mismatch_never_in_headline_gross_or_hooked_confirmed():
    from tools.chain_census import attribution as A2
    eps = [{"episode_id": f"e{i}"} for i in range(3)]
    mk_ = lambda i, st, usd: {"episode_id": f"e{i}", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0, "incumbent_to": "r",
                              "incumbent_validation": st, "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": usd}}
    s = R.attribution_section(eps, {"episodes": [mk_(0, "CONFIRMED", 2.0), mk_(1, "MAGNITUDE_MISMATCH", 50.0), mk_(2, "CONFIRMED_SINK", 3.0)]})
    assert s["incumbent_gross_profit_usd_sum"] == 5.0
    assert s["incumbent_validation_taken"]["MAGNITUDE_MISMATCH"] == {"count": 1, "gross_usd_sum": 50.0}
    assert "MAGNITUDE_MISMATCH" in A2.ALL_STATUSES and "MAGNITUDE_MISMATCH" not in A2.CONFIRMED_STATUSES
    e = [{"episode_id": "e0", "peak_net_usd": 1.0}, {"episode_id": "e1", "peak_net_usd": 1.0}]
    v = R.actual_vs_theoretical(e, {"episodes": [mk_(0, "CONFIRMED", 2.0), mk_(1, "MAGNITUDE_MISMATCH", 50.0)]})
    assert v["confirmed_only"]["actual_sum"] == 2.0 and v["by_validation"] == {"CONFIRMED": 1, "MAGNITUDE_MISMATCH": 1}


# ---------------- r3l: gap waterfall ----------------
HK1, P_A, P_B, P_C, P_D = ("0x" + c * 20 for c in ("a1", "b1", "c1", "d1", "e1"))


def winc(tx, pools=(P_A, P_B), blk=500, idx=5, gross=10.0, status="CONFIRMED", hooked=False, in_wl=True, swaps=None):
    return {"tx_hash": tx, "pools": list(pools), "swap_count": swaps or len(pools), "block_number": blk, "transaction_index": idx,
            "gross_profit_usd": gross, "validation": {"status": status}, "touches_hooked": hooked, "all_legs_in_watchlist": in_wl}


def wf(incs, eps=(), episodes_attr=(), intra=(), txmeta=None, eth=2000.0, hv=7.0, iv=3.0):
    attr = {"incumbents": list(incs), "episodes": list(episodes_attr)}
    return R.gap_waterfall(attr, list(eps), list(intra), txmeta, eth, hv, iv)


def cls_of(w):
    return {c["class"]: c for c in w["classes"]}


def test_waterfall_each_class_and_exclusive_precedence():
    ep_ = {"episode_id": "e1"}
    intra = [{"block": 500, "pool_cheap": P_C, "pool_expensive": P_D, "open_tx_index": 2, "peak_net_usd": 1.0}]
    incs = [
        winc("0xh", hooked=True),                                              # 1 hooked
        winc("0xh3", pools=(P_A, P_B, P_C), hooked=True),                      # hooked AND 3-leg -> hooked (order)
        winc("0x3leg", pools=(P_A, P_B, P_C)),                                 # 2 3-leg
        winc("0x3gap", pools=(P_A, P_B, P_C), in_wl=False),                    # 3-leg AND gap -> 3-leg
        winc("0xgap", in_wl=False),                                            # 3 coverage gap
        winc("0xgapm", in_wl=False),                                           # gap AND matched -> gap
        winc("0xm"),                                                           # 4 matched 2-leg
        winc("0xi", pools=(P_C, P_A), idx=9),                                  # 5 intra: same block, shares P_C, later tx than open_tx 2
        winc("0xi_early", pools=(P_C, P_A), idx=1),                            # earlier tx than the intra opener -> unknown
        winc("0xi_blk", pools=(P_C, P_A), idx=9, blk=501),                     # other block -> unknown
        winc("0xi_pool", pools=(P_A, P_B), idx=9),                             # no shared pool -> unknown
        winc("0xu"),                                                           # 6 unknown
        winc("0xamb", status="AMBIGUOUS", hooked=True),                        # not confirmed -> not in the waterfall at all
    ]
    w = wf(incs, [ep_, {"episode_id": "e2"}], [{"episode_id": "e1", "taken_by_incumbent": True, "incumbent_tx_hash": "0xM"},
                                              {"episode_id": "e2", "taken_by_incumbent": True, "incumbent_tx_hash": "0xgapm"}], intra)
    c = cls_of(w)
    assert [x["class"] for x in w["classes"]] == R.WATERFALL_ORDER
    assert c["hooked_v4"]["count"] == 2 and c["three_plus_leg"]["count"] == 2 and c["coverage_gap"]["count"] == 2
    assert c["comparable_matched"]["count"] == 1 and c["intra_block_neutralised"]["count"] == 1 and c["unknown"]["count"] == 4
    assert w["total"]["count"] == 12 and sum(x["count"] for x in w["classes"]) == 12                  # exclusive: every incumbent once
    assert w["total"]["gross_usd"] == 120.0 and w["our_headline_net_theoretical_usd"] == 7.0 and w["our_intra_block_value_usd"] == 3.0


def test_waterfall_matched_requires_an_included_episode_and_intra_requires_later_tx():
    incs = [winc("0xm")]
    att = [{"episode_id": "e_excluded", "taken_by_incumbent": True, "incumbent_tx_hash": "0xm"}]
    assert cls_of(wf(incs, [{"episode_id": "e1"}], att))["unknown"]["count"] == 1                        # matched to an episode we excluded
    assert cls_of(wf(incs, [{"episode_id": "e_excluded"}], att))["comparable_matched"]["count"] == 1
    intra = [{"block": 500, "pool_cheap": P_A, "pool_expensive": P_D, "open_tx_index": 5}]
    assert cls_of(wf([winc("0xs", idx=5)], intra=intra))["unknown"]["count"] == 1                        # same tx index: not LATER
    assert cls_of(wf([winc("0xs", idx=6)], intra=intra))["intra_block_neutralised"]["count"] == 1
    assert cls_of(wf([winc("0xs", idx=6)], intra=[dict(intra[0], open_tx_index=None)]))["unknown"]["count"] == 1


def test_waterfall_gas_net_and_unknowns_hand_computed():
    # gas = gasUsed * effectiveGasPrice / 1e18 * eth_usd:  500_000 * 2e9 / 1e18 * 2000 = 2.0 USD
    tm = {"0xa": {"gasUsed": 500_000, "effectiveGasPrice": 2 * 10 ** 9}, "0xb": {"gasUsed": 250_000, "effectiveGasPrice": 4 * 10 ** 9}}
    incs = [winc("0xA", gross=10.0), winc("0xb", gross=5.0), winc("0xc", gross=8.0), winc("0xd", gross=None)]     # c: no txmeta, d: null gross
    u = cls_of(wf(incs, txmeta=tm))["unknown"]
    assert (u["count"], u["gross_usd"], u["gross_null"]) == (4, 23.0, 1)
    assert u["gas_usd"] == 2.0 + 2.0 and u["gas_unknown"] == 2                                              # 0xb: 250k*4e9/1e18*2000 = 2.0
    assert u["net_usd"] == (10.0 - 2.0) + (5.0 - 2.0) and u["net_n"] == 2                                  # only gross+gas known txs
    assert R.gas_usd_of({"gasUsed": 21_000, "effectiveGasPrice": 10 ** 9}, 3000.0) == 21_000 * 10 ** 9 / 1e18 * 3000.0
    assert R.gas_usd_of({"gasUsed": 21_000}, 3000.0) is None and R.gas_usd_of({"gasUsed": 1, "effectiveGasPrice": 1}, None) is None
    assert cls_of(wf(incs, txmeta=tm, eth=None))["unknown"]["gas_unknown"] == 4                              # no ETH price: no gas at all


def test_waterfall_only_confirmed_statuses_and_unavailable_without_incumbents():
    incs = [winc("0x1", status="CONFIRMED"), winc("0x2", status="CONFIRMED_SINK"), winc("0x3", status="UNCONFIRMED"),
            winc("0x4", status="UNWRAPPED_NATIVE"), winc("0x5", status="MAGNITUDE_MISMATCH"), winc("0x6", status="UNKNOWN_NATIVE")]
    assert wf(incs)["total"]["count"] == 2
    assert R.gap_waterfall(None, [], [], None, None, 0, 0) == {"available": False}
    assert R.gap_waterfall({"incumbents": []}, [], [], None, None, 0, 0) == {"available": False}
    assert "未知份额" in wf(incs)["note"] or "未知类不估算份额" in wf(incs)["note"]


def test_waterfall_in_build_report_and_markdown(tmp_path):
    d, sh = f1_scenario(tmp_path)
    eid = f"{C}|{E_}|10"
    inc_ = winc("0xtx1", pools=(C, E_), blk=11, idx=0, gross=9.0)
    attr = {"summary": {}, "episodes": [{"episode_id": eid, "taken_by_incumbent": True, "incumbent_tx_hash": "0xtx1"}], "incumbents": [inc_]}
    rep = R.build_report(d, {"status": "OK"}, attr, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh,
                         txmeta={"0xtx1": {"gasUsed": 100_000, "effectiveGasPrice": 10 ** 9}}, eth_usd=3000.0)
    w = rep["gap_waterfall"]
    assert w["available"] and cls_of(w)["comparable_matched"]["count"] == 1
    assert cls_of(w)["comparable_matched"]["gas_usd"] == 100_000 * 10 ** 9 / 1e18 * 3000.0
    assert w["our_headline_net_theoretical_usd"] == rep["clusters"]["value_sum"] and "差距瀑布" in R.render_md(rep)
    a = R.parse_args(["--decisions", "d", "--out-json", "j", "--out-md", "m", "--eth-usd", "3100", "--txmeta", "t"])
    assert a.eth_usd == 3100.0


# ---------------- r3m ----------------
def test_comparable_denominator_is_classes_4_5_6_and_class4_labelled_alone():
    ep_ = {"episode_id": "e1"}
    intra = [{"block": 500, "pool_cheap": P_C, "pool_expensive": P_D, "open_tx_index": 2}]
    incs = [winc("0xh", hooked=True, gross=100.0), winc("0x3", pools=(P_A, P_B, P_C), gross=50.0), winc("0xg", in_wl=False, gross=25.0),
            winc("0xm", gross=10.0), winc("0xi", pools=(P_C, P_A), idx=9, gross=4.0), winc("0xu", gross=1.0), winc("0xu2", gross=2.0)]
    w = wf(incs, [ep_], [{"episode_id": "e1", "taken_by_incumbent": True, "incumbent_tx_hash": "0xm"}], intra)
    comp = w["comparable_denominator"]
    assert (comp["count"], comp["gross_usd"]) == (4, 10.0 + 4.0 + 1.0 + 2.0) and "类 4+5+6" in comp["label"] and "2 腿" in comp["label"]
    m = w["matched_to_our_block_end_episodes"]
    assert (m["count"], m["gross_usd"]) == (1, 10.0)
    assert w["total"]["gross_usd"] == 192.0 and comp["gross_usd"] + 100.0 + 50.0 + 25.0 == 192.0                 # comparable + hooked + 3-leg + gap
    c = cls_of(w)
    assert c["comparable_matched"]["label_note"] == "匹配到我方块末 episode"


def test_concentration_top_shares_and_originators_hand_computed():
    items = [{"tx": f"0x{i}", "from": f, "value": v, "gas_known": True} for i, (f, v) in enumerate(
        [("A", 50.0), ("A", 20.0), ("B", 10.0), ("C", 8.0), ("D", 6.0), ("E", 4.0), ("F", 2.0)])]
    c = R.concentration(items)
    assert c["n"] == 7 and c["total_usd"] == 100.0
    assert (c["top1_share"], c["top3_share"], c["top5_share"]) == (0.5, 0.8, 0.94)
    assert c["top3_originators"] == [{"from": "A", "value_usd": 70.0}, {"from": "B", "value_usd": 10.0}, {"from": "C", "value_usd": 8.0}]
    assert abs(c["top3_originators_share"] - 0.88) < 1e-12
    empty = R.concentration([])
    assert empty["n"] == 0 and empty["top1_share"] is None and empty["top3_originators_share"] is None


def test_waterfall_concentration_uses_net_where_gas_known_and_hooked_subset():
    tm = {"0xa": {"gasUsed": 500_000, "effectiveGasPrice": 2 * 10 ** 9}}                                  # gas = $2.0 at ETH 2000
    def mk(tx, gross, hooked, frm):
        d = winc(tx, gross=gross, hooked=hooked)
        d["invoker_from"] = frm
        return d
    incs = [mk("0xA", 12.0, True, "0xf1"), mk("0xb", 6.0, True, "0xf2"), mk("0xc", 2.0, False, "0xf1"), winc("0xnull", gross=None, hooked=True)]
    w = wf(incs, txmeta=tm)
    allc, hk = w["concentration_all_confirmed"], w["concentration_hooked_confirmed"]
    assert allc["n"] == 3 and allc["total_usd"] == (12.0 - 2.0) + 6.0 + 2.0 and allc["gas_unknown"] == 2     # null-gross tx excluded
    assert hk["n"] == 2 and hk["total_usd"] == 16.0 and hk["top1_share"] == 10.0 / 16.0
    assert allc["top3_originators"][0] == {"from": "0xf1", "value_usd": 10.0 + 2.0}


def test_non_headline_statuses_listed_separately_and_never_in_any_confirmed_total():
    incs = [winc("0x1", status="CONFIRMED", gross=1.0), winc("0x2", status="CONFIRMED_SINK", gross=2.0),
            winc("0x3", status="CONFIRMED_SINK_CONTRACT", gross=300.0), winc("0x4", status="UNWRAPPED_NATIVE", gross=400.0),
            winc("0x5", status="UNCONFIRMED", gross=500.0), winc("0x6", status="AMBIGUOUS", gross=600.0, hooked=True),
            winc("0x7", status="MAGNITUDE_MISMATCH", gross=700.0), winc("0x8", status="UNKNOWN_NATIVE", gross=None), winc("0x9", status="UNKNOWN", gross=9.0)]
    w = wf(incs)
    assert w["total"]["count"] == 2 and w["total"]["gross_usd"] == 3.0                                         # CONFIRMED + CONFIRMED_SINK only
    ls = w["listed_separately_not_in_totals"]
    assert ls["CONFIRMED_SINK_CONTRACT"] == {"count": 1, "gross_usd": 300.0, "gross_null": 0}
    assert ls["UNWRAPPED_NATIVE"]["gross_usd"] == 400.0 and ls["UNCONFIRMED"]["gross_usd"] == 500.0 and ls["UNKNOWN_NATIVE"] == {"count": 1, "gross_usd": 0, "gross_null": 1}
    assert "CONFIRMED" not in ls and "CONFIRMED_SINK" not in ls
    assert w["concentration_all_confirmed"]["total_usd"] == 3.0 and w["comparable_denominator"]["gross_usd"] == 3.0
    # the other aggregations: attribution headline, actual-vs-theoretical (pair + cluster)
    eps = [{"episode_id": f"e{i}", "peak_net_usd": 1.0} for i in range(3)]
    rows = [{"episode_id": "e0", "taken_by_incumbent": True, "incumbent_tx_hash": "a", "incumbent_validation": "CONFIRMED_SINK", "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 2.0}},
            {"episode_id": "e1", "taken_by_incumbent": True, "incumbent_tx_hash": "b", "incumbent_validation": "CONFIRMED_SINK_CONTRACT", "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 300.0}},
            {"episode_id": "e2", "taken_by_incumbent": True, "incumbent_tx_hash": "c", "incumbent_validation": "UNWRAPPED_NATIVE", "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 400.0}}]
    sec = R.attribution_section(eps, {"episodes": rows})
    assert sec["incumbent_gross_profit_usd_sum"] == 2.0 and sec["incumbent_validation_taken"]["CONFIRMED_SINK_CONTRACT"] == {"count": 1, "gross_usd_sum": 300.0}
    assert "CONFIRMED_SINK_CONTRACT 1" in sec["conclusion"]
    e2 = [dict(mkep(f"a{i}", f"b{i}", 1, 2, 1.0), episode_id=f"e{i}") for i in range(3)]
    v = R.actual_vs_theoretical(e2, {"episodes": rows})
    assert v["confirmed_only"]["actual_sum"] == 2.0 and v["by_validation"]["CONFIRMED_SINK_CONTRACT"] == 1
    cl = R.build_clusters([mkep("a0", "b0", 1, 2, 1.0, episode_id="e0"), mkep("a1", "b1", 1, 2, 1.0, episode_id="e1"),
                           mkep("a2", "b2", 1, 2, 1.0, episode_id="e2")], 10)
    cv = R.cluster_actual_vs_theoretical(cl, {"episodes": rows})
    assert cv["clusters_with_confirmed_incumbent"] == 1 and cv["actual_sum"] == 2.0 and cv["clusters_without_confirmed_incumbent"]["count"] == 2


def test_waterfall_md_contains_comparable_concentration_and_separate_lists(tmp_path):
    d, sh = f1_scenario(tmp_path)
    inc_ = winc("0xtx1", pools=(C, E_), blk=11, idx=0, gross=9.0)
    attr = {"summary": {}, "episodes": [], "incumbents": [inc_, winc("0xz", status="CONFIRMED_SINK_CONTRACT", gross=5.0)]}
    rep = R.build_report(d, {"status": "OK"}, attr, V2ALL, pool_verdicts={C: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh, eth_usd=3000.0)
    md = R.render_md(rep)
    assert "可比分母" in md and "集中度" in md and "单列、不计入确认合计" in md
    assert rep["gap_waterfall"]["listed_separately_not_in_totals"]["CONFIRMED_SINK_CONTRACT"]["count"] == 1
