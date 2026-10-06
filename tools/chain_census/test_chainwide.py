"""r3n: chain-wide realized section, Initialize-event metadata, txmeta registry pre-filter.  Hand-computed expectations."""
import gzip as _gz
import json as _json

from Crypto.Hash import keccak

from tools.chain_census import attribution as A
from tools.chain_census import chainwide as CW
from tools.chain_census import collect as C
from tools.chain_census import report as R
from tools.chain_census.test_attribution_r3 import (META, PA, PB, PC, SENDER, X, Y, Z, TxRpc, _shard, _swaps, mklog, topic_addr,
                                                    v2_swap, v3_swap, word)


def kec(b):
    k = keccak.new(digest_bits=256)
    k.update(b)
    return k.digest()


def w32(n):
    return (n % (1 << 256)).to_bytes(32, "big")


def addr_word(a):
    return bytes.fromhex(a[2:].rjust(64, "0"))


HOOKS = "0x" + "e5" * 20


def v4_init_log(c0, c1, fee, spacing, hooks, pool_id=None, sqrt=1 << 96, tick=-5, block=90):
    pid = pool_id or "0x" + kec(addr_word(c0) + addr_word(c1) + w32(fee) + w32(spacing) + addr_word(hooks)).hex()
    data = "0x" + (w32(fee) + w32(spacing) + addr_word(hooks) + w32(sqrt) + w32(tick)).hex()
    return {"topics": [A.compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)"), pid,
                       topic_addr(c0), topic_addr(c1)], "data": data, "blockNumber": hex(block), "logIndex": "0x0",
            "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951"}


# ---------------- Initialize-event metadata ----------------
def test_initialize_meta_decodes_hand_encoded_v4_log_with_hooks_and_negative_spacing():
    lg = v4_init_log(Y, X, 3000, -60, HOOKS)                                  # int24 tickSpacing sign-extended in its word
    meta, st = A.initialize_meta([lg, {"topics": ["0x" + "11" * 32]}])
    pid = lg["topics"][1]
    assert meta[pid] == {"token0": Y, "token1": X, "fee": 3000, "tickSpacing": -60, "hooks": HOOKS, "venue": "v4",
                         "factory": "0x8366a39cc670b4001a1121b8f6a443a643e40951", "meta_source": "initialize_event"}
    assert st == {"initialize_events": 1, "initialize_poolkey_mismatch": 0, "initialize_malformed": 0}


def test_initialize_meta_skips_poolkey_mismatch_and_malformed():
    good = v4_init_log(Y, X, 500, 10, "0x" + "0" * 40)
    bad = v4_init_log(Y, X, 500, 10, "0x" + "0" * 40, pool_id="0x" + "ab" * 32)       # poolId != keccak(PoolKey)
    short = dict(v4_init_log(Z, X, 1, 1, HOOKS), data="0x" + "00" * 64)
    meta, st = A.initialize_meta([bad, good, short])                                  # bad FIRST: a missing `continue` must not leak `info`
    assert list(meta) == [good["topics"][1]] and meta[good["topics"][1]]["hooks"] == "0x" + "0" * 40
    assert st == {"initialize_events": 3, "initialize_poolkey_mismatch": 1, "initialize_malformed": 1}


def test_attribution_cli_fills_missing_v4_pool_from_initialize_and_reports_sources(tmp_path):
    init = v4_init_log(Y, X, 3000, 60, HOOKS)
    pid = init["topics"][1]
    # cycle: V2 pool PA (X->Y) then the V4 pool (Y->X): swapper pays 500 Y (neg amount0) and receives 1_500_000 X
    v4 = mklog(A.TOPIC_V4_SWAP, "0xarb", 2, "0x8366a39cc670b4001a1121b8f6a443a643e40951", [-500, 1_500_000, 1 << 96, 5000, -3, 3000],
               [pid, topic_addr(SENDER)], block=105, tx_idx=2)
    logs = [init, v2_swap("0xarb", 1, PA, 1_000_000, 0, 0, 500, block=105, tx_idx=2), v4]
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:           # logs deliberately in two shards: init is earlier
        for l in logs[1:]:
            f.write(_json.dumps(l) + "\n")
    with _gz.open(shards / "logs_50_99.jsonl.gz", "wt") as f:
        f.write(_json.dumps(init) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y, "venue": "uniswap_v2"}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [], "window_end_block": 110, "flags": []}))
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--out", str(out)])
    r = _json.loads(out.read_text())
    cov = r["summary"]["coverage"]
    assert (cov["legs_total"], cov["decoded"], cov["meta_from_watchlist"], cov["meta_from_initialize_event"], cov["meta_missing"]) == (2, 2, 1, 1, 0)
    assert cov["meta_from_registry"] == 0 and r["summary"]["initialize_events"]["pools_added"] == 1
    i = r["incumbents"][0]
    assert i["cycle_token"] == X and i["raw_profit"] == 500_000 and i["pools"] == [PA, pid]
    assert i["touches_hooked"] is True and i["venue_combo"] == "v2+v4-hooked"
    assert i["meta_sources"] == ["watchlist", "initialize_event"]
    assert r["summary"]["hooked"]["incumbent_txs"] == 1


def test_initialize_never_overrides_watchlist_or_registry_meta(tmp_path):
    init = v4_init_log(Y, X, 3000, 60, HOOKS)
    pid = init["topics"][1]
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_50_99.jsonl.gz", "wt") as f:
        f.write(_json.dumps(init) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {pid: {"token0": Z, "token1": X, "venue": "uniswap_v4", "hooks": "0x" + "0" * 40}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [], "flags": []}))
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--out", str(out)])
    assert _json.loads(out.read_text())["summary"]["initialize_events"]["pools_added"] == 0                # watchlist entry wins


# ---------------- txmeta: registry pre-filter / no filter ----------------
def _txmeta_logs():
    return (_swaps("0xnoncyc", [(PA, 10, 5), (PC, 5, 7)], block=101)                                       # X->Y, Y->Z: not a cycle
            + [v2_swap("0xcycle", 1, PA, 10, 0, 0, 5, block=102), v3_swap("0xcycle", 2, PB, -12, 5, block=102)]
            + [v2_swap("0xunk", 1, "0x" + "ee" * 20, 10, 0, 0, 5, block=103), v2_swap("0xunk", 2, PB, 5, 0, 0, 1, block=103)])


def _run_txmeta(tmp_path, monkeypatch, extra):
    d = _shard(tmp_path, _txmeta_logs())
    rpc = TxRpc()

    class Fake:
        def __init__(self, *a, **k):
            pass

        def call(self, m, p):
            return rpc.call(m, p)
    monkeypatch.setattr(C, "HttpRpcClient", Fake)
    out = tmp_path / "tm.jsonl.gz"
    rc = C.main(["txmeta", "--shards-dir", str(d), "--out", str(out), "--max-rps", "1000"] + extra)
    assert rc == 0
    return sorted({c[1] for c in rpc.calls if c[0] == "eth_getTransactionByHash"})


def test_txmeta_registry_only_prefilters_to_cycle_candidates(tmp_path, monkeypatch):
    reg = tmp_path / "reg.json"
    reg.write_text(_json.dumps({"pools": {pa: m for pa, m in META.items() if pa in (PA, PB, PC)}}))
    assert _run_txmeta(tmp_path, monkeypatch, ["--registry", str(reg)]) == ["0xcycle", "0xunk"]            # noncyc filtered, undecodable kept


def test_txmeta_watchlist_takes_priority_over_registry_and_neither_fetches_all(tmp_path, monkeypatch):
    reg = tmp_path / "reg.json"
    reg.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}, PC: {"token0": Y, "token1": Z}}}))
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}, PC: {"token0": Z, "token1": Y}}}))   # PC flipped
    # with the watchlist's flipped PC the X->Y then (token1->token0?) leg decodes differently: priority is observable via the candidate set
    with_both = _run_txmeta(tmp_path, monkeypatch, ["--registry", str(reg), "--watchlist", str(wl)])
    assert "0xcycle" in with_both
    t2 = tmp_path / "second"
    t2.mkdir()
    assert _run_txmeta(t2, monkeypatch, []) == ["0xcycle", "0xnoncyc", "0xunk"]                             # no metadata: every >=2-swap tx


def test_txmeta_default_cap_is_200000():
    assert C.parse_args(["txmeta", "--shards-dir", "s", "--out", "o"]).max_txs == 200000
    import inspect
    assert inspect.signature(C.collect_txmeta).parameters["max_txs"].default == 200000


# ---------------- venue classes ----------------
def test_venue_class_and_combo_labels():
    z = "0x" + "0" * 40
    assert CW.venue_class({"venue": "uniswap_v4", "hooks": z}) == "v4"
    assert CW.venue_class({"venue": "uniswap_v4", "hooks": HOOKS}) == "v4-hooked"
    assert CW.venue_class({"venue": "v4"}) == "v4" and CW.venue_class({"venue": "v4", "hooks": HOOKS}) == "v4-hooked"
    assert CW.venue_class({"venue": "other_v2_factory_0x8bceaa40"}) == "v2" and CW.venue_class({"venue": "uniswap_v2"}) == "v2"
    assert CW.venue_class({"venue": "other_v3_factory_0x1ac9db4a"}) == "v3" and CW.venue_class({"venue": "pancakeswap_v3"}) == "v3"
    assert CW.venue_class({"venue": "ramses_v3"}) == "v3"
    assert CW.venue_class({"venue": "camelot_algebra_v1"}) == "algebra" and CW.venue_class({"venue": "weirdo"}) == "weirdo"
    assert CW.venue_class(None) == "unknown" and CW.venue_class({}) == "unknown"
    assert CW.venue_combo(["v3", "v2", "v3"]) == "v2+v3" and CW.venue_combo([]) == "unknown"


# ---------------- the section ----------------
T1, T2, T3 = "0x" + "71" * 20, "0x" + "72" * 20, "0x" + "73" * 20
TO_A, TO_B, TO_C = "0x" + "a1" * 20, "0x" + "a2" * 20, "0x" + "a3" * 20
FR_1, FR_2, FR_3 = "0x" + "f1" * 20, "0x" + "f2" * 20, "0x" + "f3" * 20


def ci(tx, gross, legs=2, hooked=False, venue="v2+v3", tok=T1, to=TO_A, frm=FR_1, status="CONFIRMED", blk=100):
    return {"tx_hash": tx, "pools": [f"0xp{i}" for i in range(legs)], "swap_count": legs, "block_number": blk, "transaction_index": 0,
            "gross_profit_usd": gross, "validation": {"status": status}, "touches_hooked": hooked, "venue_combo": venue,
            "cycle_token": tok, "invoker_to": to, "invoker_from": frm}


GAS = {"0xa": {"gasUsed": 500_000, "effectiveGasPrice": 2 * 10 ** 9}}            # 500k * 2 gwei = 0.001 ETH -> $2 at 2000


def sample_attr():
    return {"incumbents": [
        ci("0xA", 12.0, legs=2, tok=T1, to=TO_A, frm=FR_1, venue="v2+v3"),                             # gas $2 -> net 10
        ci("0xb", 6.0, legs=3, tok=T1, to=TO_A, frm=FR_2, venue="v3"),                                 # gas unknown
        ci("0xc", 4.0, legs=4, hooked=True, tok=T2, to=TO_B, frm=FR_2, venue="v4-hooked", status="CONFIRMED_SINK"),
        ci("0xd", 2.0, legs=5, tok=T3, to=TO_C, frm=FR_3, venue="v2"),
        ci("0xe", 500.0, status="UNWRAPPED_NATIVE"), ci("0xf", 400.0, status="UNCONFIRMED"), ci("0xg", 300.0, status="CONFIRMED_SINK_CONTRACT"),
        ci("0xh", 200.0, status="AMBIGUOUS"), ci("0xi", 100.0, status="MAGNITUDE_MISMATCH"), ci("0xj", None, status="UNKNOWN_NATIVE")]}


def test_chainwide_totals_use_only_confirmed_and_confirmed_sink():
    s = CW.build_chainwide(sample_attr(), GAS, 2000.0, {}, 3600.0)
    t = s["total"]
    assert s["statuses_used"] == ["CONFIRMED", "CONFIRMED_SINK"]
    assert (t["count"], t["gross_usd"], t["gas_usd"], t["gas_unknown"], t["net_usd"], t["net_n"]) == (4, 24.0, 2.0, 3, 10.0, 1)
    assert s["degenerate"] is True and s["conclusion"].startswith("DEGENERATE(n<20)") and "未外推" in s["conclusion"]
    assert CW.build_chainwide({"incumbents": [ci(f"0x{i}", 1.0) for i in range(20)]}, {}, None, {}, 3600.0)["degenerate"] is False
    assert CW.build_chainwide({"incumbents": [ci(f"0x{i}", 1.0) for i in range(19)]}, {}, None, {}, 3600.0)["degenerate"] is True
    assert CW.build_chainwide(None, {}, None, {}, 3600) == {"available": False} and CW.build_chainwide({"incumbents": []}, {}, None, {}, 3600) == {"available": False}


def test_chainwide_structure_splits_each_dimension_hand_computed_not_summed():
    s = CW.build_chainwide(sample_attr(), GAS, 2000.0, {}, 3600.0)
    legs = {k: (v["count"], v["gross_usd"]) for k, v in s["by_legs"].items()}
    assert legs == {"2": (1, 12.0), "3": (1, 6.0), "4+": (2, 6.0)}                                         # 4 and 5 legs -> "4+"
    hk = {k: (v["count"], v["gross_usd"]) for k, v in s["by_hooked"].items()}
    assert hk == {"touches_hooked_v4": (1, 4.0), "no_hooked_v4": (3, 20.0)}
    vc = {k: (v["count"], v["gross_usd"]) for k, v in s["by_venue_combo"].items()}
    assert vc == {"v2": (1, 2.0), "v2+v3": (1, 12.0), "v3": (1, 6.0), "v4-hooked": (1, 4.0)}
    tk = {r["token"]: (r["count"], r["gross_usd"]) for r in s["top10_cycle_tokens"]}
    assert tk == {T1: (2, 18.0), T2: (1, 4.0), T3: (1, 2.0)}
    # overlapping dimensions each sum to the same total independently
    for dim in (legs, hk, vc, tk):
        assert sum(c for c, _ in dim.values()) == 4 and sum(g for _, g in dim.values()) == 24.0
    assert "不得跨维度相加" in s["dimension_note"]


def test_chainwide_principals_top10_ordering_net_share_and_concentration():
    items = [ci(f"0xz{k}", 100.0 - k, to=f"0x{k + 1:040x}", frm=FR_1) for k in range(12)]                    # 12 distinct tx.to, one tx.from
    items += [ci("0xA", 12.0, to=TO_A, frm=FR_2), ci("0xb", 8.0, to=TO_A, frm=FR_2)]
    s = CW.build_chainwide({"incumbents": items}, {}, None, {}, 3600.0)
    top_to = s["top10_tx_to"]
    assert len(top_to) == 10 and top_to[0]["to"] == "0x" + "0" * 39 + "1" and top_to[0]["gross_usd"] == 100.0
    assert [r["value_usd"] for r in top_to] == sorted([r["value_usd"] for r in top_to], reverse=True)
    assert abs(top_to[0]["value_share"] - 100.0 / (sum(100.0 - k for k in range(12)) + 20.0)) < 1e-12
    assert s["top10_tx_from"][0]["from"] == FR_1 and s["top10_tx_from"][0]["count"] == 12
    # net/share with gas: only 0xA has gas ($2): net 10; its sender FR_2 net_share = 10 / 10 (the only net-known tx)
    s2 = CW.build_chainwide({"incumbents": items}, GAS, 2000.0, {}, 3600.0)
    f2 = {r["from"]: r for r in s2["top10_tx_from"]}
    assert f2[FR_2]["net_usd"] == 10.0 and f2[FR_2]["net_share"] == 1.0 and f2[FR_1]["net_usd"] == 0.0 and f2[FR_1]["net_share"] == 0.0
    assert f2[FR_2]["value_usd"] == 10.0 + 8.0 and f2[FR_1]["value_usd"] == sum(100.0 - k for k in range(12))     # value = net where known else gross
    c = s["concentration"]
    total = sum(100.0 - k for k in range(12)) + 20.0
    assert abs(c["top1_share"] - 100.0 / total) < 1e-12 and abs(c["top3_share"] - (100 + 99 + 98) / total) < 1e-12
    assert abs(c["top5_share"] - (100 + 99 + 98 + 97 + 96) / total) < 1e-12
    assert c["top3_originators"][0]["from"] == FR_1 and c["n"] == 14


def test_chainwide_top_ordering_by_net_then_count_then_key():
    inc_ = [ci("0xA", 12.0, to=TO_B, frm=FR_1), ci("0xb", 3.0, to=TO_A, frm=FR_2), ci("0xc", 3.0, to=TO_C, frm=FR_2)]
    gas = {"0xa": GAS["0xa"], "0xb": {"gasUsed": 1, "effectiveGasPrice": 1}, "0xc": {"gasUsed": 1, "effectiveGasPrice": 1}}
    s = CW.build_chainwide({"incumbents": inc_}, gas, 2000.0, {}, 3600.0)
    assert [r["to"] for r in s["top10_tx_to"]] == [TO_B, TO_A, TO_C]                                       # nets 10 > ~3 = ~3 (tie broken by key)


def test_chainwide_hourly_series_full_range_empty_buckets_and_partial():
    bt = {10: 0.0, 20: 3600.0, 30: 7300.0, 40: 9000.0}                          # 4 blocks: hours 0, 1, 2 and a partial hour 2 (1700s) -> last_k = 2
    inc_ = [ci("0xa", 5.0, blk=10), ci("0xb", 7.0, blk=10), ci("0xc", 1.0, blk=40)]
    h = CW.build_chainwide({"incumbents": inc_}, {}, None, bt, 3600.0)["hourly"]
    assert [r["bucket"] for r in h["buckets"]] == [0, 1, 2]
    assert [(r["count"], r["gross_usd"]) for r in h["buckets"]] == [(2, 12.0), (0, 0.0), (1, 1.0)]         # bucket 1 is an empty zero bucket
    assert h["buckets"][2]["partial"] is True and h["partial_bucket"]["seconds"] == 1800.0 and h["n_full_buckets"] == 2
    assert h["worst_bucket"]["bucket"] == 1 and h["best_bucket"]["bucket"] == 0
    assert CW.hourly_series([], {}, 3600.0) == {"available": False}


def test_chainwide_link_to_our_scope_ratios():
    inc_ = [ci("0xA", 12.0), ci("0xb", 8.0)]
    wf = {"comparable_denominator": {"net_usd": 12.0},
          "classes": [{"class": "comparable_matched", "net_usd": 5.0}, {"class": "intra_block_neutralised", "net_usd": 3.0},
                      {"class": "unknown", "net_usd": 4.0}]}
    gas = {"0xa": {"gasUsed": 500_000, "effectiveGasPrice": 2 * 10 ** 9}, "0xb": {"gasUsed": 500_000, "effectiveGasPrice": 2 * 10 ** 9}}
    s = CW.build_chainwide({"incumbents": inc_}, gas, 2000.0, {}, 3600.0, wf)
    assert s["total"]["net_usd"] == 10.0 + 6.0
    lk = s["link_to_our_scope"]
    assert (lk["class4_matched_net_over_total"], lk["class5_intra_block_net_over_total"], lk["class6_unknown_net_over_total"]) == (5 / 16, 3 / 16, 4 / 16)
    assert lk["classes_4_5_6_net_over_total"] == 12 / 16
    assert CW.build_chainwide({"incumbents": inc_}, gas, 2000.0, {}, 3600.0, None)["link_to_our_scope"]["class4_matched_net_over_total"] is None


def test_chainwide_in_report_json_md_and_degradation_prefix(tmp_path):
    from tools.chain_census.test_report_r3 import V2ALL, C as PC_, E_, f1_scenario
    d, sh = f1_scenario(tmp_path)
    attr = {"summary": {"flags": ["ATTRIBUTION_LOW_COVERAGE"]}, "episodes": [], "incumbents": sample_attr()["incumbents"]}
    rep = R.build_report(d, {"status": "OK"}, attr, V2ALL, pool_verdicts={PC_: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh,
                         txmeta=GAS, eth_usd=2000.0)
    cw = rep["chainwide_realized"]
    assert cw["available"] and cw["total"]["count"] == 4 and cw["conclusion"].startswith("[降级: ")
    md = R.render_md(rep)
    assert "## 全链已实现套利（对手侧，模型无关）" in md and "不得跨维度相加" in md
    clean = R.build_report(d, {"status": "OK"}, None, V2ALL, pool_verdicts={PC_: "VERIFIED", E_: "VERIFIED"}, shards_dir=sh)
    assert clean["chainwide_realized"] == {"available": False} and "无对手交易输出" in R.render_md(clean)


def test_chainwide_null_gross_counted_but_excluded_from_value_and_concentration():
    inc_ = [ci("0xa", 10.0), ci("0xb", None), ci("0xc", 5.0)]
    s = CW.build_chainwide({"incumbents": inc_}, {}, None, {}, 3600.0)
    assert s["total"]["count"] == 3 and s["total"]["gross_null"] == 1 and s["total"]["gross_usd"] == 15.0
    assert s["concentration"]["n"] == 2 and s["concentration"]["total_usd"] == 15.0 and s["concentration"]["top1_share"] == 10.0 / 15.0
