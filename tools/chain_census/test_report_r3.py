import gzip
import hashlib
import json

from tools.chain_census import report as R
from tools.chain_census.episodes import build_episodes, parse_float

C = "0x" + "c1" * 20
E_ = "0x" + "e1" * 20
X = "0x" + "99" * 20
F = "0x" + "fa" * 20


def hx(v):
    return float(v).hex()


def sig(cheap=C, exp=E_, net=0.5, ok=True, **extra):
    est = {"ok": True, "expected_net_profit_usd": hx(net)} if ok else {"ok": False, "reason": "MISSING_ETH_PRICE"}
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


def test_same_block_positive_signal_prevents_close_and_unapplied_does_not_close():
    recs = [rec(10, C, [sig(net=0.5)]),
            rec(11, E_, applied=False),                 # not applied: no close
            rec(12, E_, [sig(net=0.7)], li=0),          # applied pool change but positive signal present in block
            rec(12, C, li=1)]
    eps, _ = build_episodes(recs)
    assert len(eps) == 1 and eps[0]["status"] == "RIGHT_CENSORED" and eps[0]["positive_blocks"] == 2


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


def test_gate_exclusion_fail_closed():
    venues = {"a": ("v2", F), "b": ("v2", F), "c": ("v3", F)}
    ep_ok = {"pool_cheap": "a", "pool_expensive": "b"}
    ep_bad = {"pool_cheap": "a", "pool_expensive": "c"}
    g = gate_result()
    assert R.gate_excludes(ep_ok, g, venues) is False
    assert R.gate_excludes(ep_bad, g, venues) is True
    assert R.gate_excludes(ep_ok, None, venues) is True                                     # no gate result
    assert R.gate_excludes(ep_ok, {"status": "GATE_NOT_RUN", "venues": {}}, venues) is True
    # unknown venue for a pool: excluded while any group is unverified, included only if all verified
    assert R.gate_excludes({"pool_cheap": "a", "pool_expensive": "zz"}, g, venues) is True
    assert R.gate_excludes({"pool_cheap": "a", "pool_expensive": "zz"}, gate_result(v3="VERIFIED"), venues) is False
    # venue verified but factory group unverified
    g2 = gate_result()
    g2["venues"]["v2"]["by_factory"][F]["status"] = "STATE_UNVERIFIED"
    assert R.gate_excludes(ep_ok, g2, venues) is True


def test_attribution_section_hand_computed():
    eps = [{"episode_id": f"e{i}"} for i in range(5)]
    mk_ = lambda i, lag, idx, to, usd: {"episode_id": f"e{i}", "taken_by_incumbent": True, "lag_blocks": lag, "tx_index": idx,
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
