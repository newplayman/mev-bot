from tools.chain_census import attribution as A
from tools.chain_census.attribution import IncumbentTx, extract_incumbent_arbitrages, match_incumbents, parse_swap_leg

X = "0x" + "a1" * 20   # 6-decimals token
Y = "0x" + "b2" * 20
Z = "0x" + "c3" * 20
W = "0x" + "d4" * 20
PA = "0x" + "01" * 20
PB = "0x" + "02" * 20
PC = "0x" + "03" * 20
POOL_V4 = "0x" + "77" * 32
SENDER = "0x" + "5e" * 20


def word(n):
    return (n % (1 << 256)).to_bytes(32, "big").hex()


def topic_addr(a):
    return "0x" + a[2:].rjust(64, "0")


def mklog(topic, tx, log_idx, address, data_words, extra_topics=(), block=100, tx_idx=3):
    return {"topics": [topic, *extra_topics], "data": "0x" + "".join(word(w) for w in data_words),
            "transactionHash": tx, "blockNumber": hex(block), "transactionIndex": hex(tx_idx),
            "logIndex": hex(log_idx), "address": address}


def v2_swap(tx, li, pool, a0in, a1in, a0out, a1out, **k):
    return mklog(A.TOPIC_V2_SWAP, tx, li, pool, [a0in, a1in, a0out, a1out],
                 [topic_addr(SENDER), topic_addr(SENDER)], **k)


def v3_swap(tx, li, pool, a0, a1, **k):
    return mklog(A.TOPIC_V3_SWAP, tx, li, pool, [a0, a1, 1 << 96, 1000, -1, 5],
                 [topic_addr(SENDER), topic_addr(SENDER)], **k)


META = {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}, PC: {"token0": Y, "token1": Z},
        POOL_V4: {"token0": X, "token1": Y}}


def test_v4_swap_decoding_real_abi_six_words_negative_int128():
    # hand-encoded: amount0=-1000 (swapper pays X), amount1=+2500, sqrt=2**96, liq=5000, tick=-100, fee=3000
    lg = mklog(A.TOPIC_V4_SWAP, "0xt1", 7, "0x" + "99" * 20, [-1000, 2500, 1 << 96, 5000, -100, 3000],
               [POOL_V4, topic_addr(SENDER)])
    leg = parse_swap_leg(lg, META)
    assert leg["venue"] == "V4" and leg["pool"] == POOL_V4
    assert (leg["token_in"], leg["amount_in"]) == (X, 1000)
    assert (leg["token_out"], leg["amount_out"]) == (Y, 2500)
    assert leg["invoker_from"] == SENDER      # sender comes from topics[2], not data
    lg2 = mklog(A.TOPIC_V4_SWAP, "0xt1", 8, "0x" + "99" * 20, [3000, -777, 1 << 96, 5000, 55, 3000],
                [POOL_V4, topic_addr(SENDER)])
    leg2 = parse_swap_leg(lg2, META)
    assert (leg2["token_in"], leg2["amount_in"], leg2["token_out"], leg2["amount_out"]) == (Y, 777, X, 3000)


def test_v4_swap_with_five_words_rejected():
    lg = mklog(A.TOPIC_V4_SWAP, "0xt1", 7, "0x1", [-1000, 2500, 1 << 96, 5000, -100], [POOL_V4, topic_addr(SENDER)])
    assert parse_swap_leg(lg, META) is None


def test_v2_and_v3_leg_decoding():
    leg = parse_swap_leg(v2_swap("0xt", 1, PA, 1_000_000, 0, 0, 500), META)
    assert (leg["token_in"], leg["amount_in"], leg["token_out"], leg["amount_out"]) == (X, 1_000_000, Y, 500)
    leg = parse_swap_leg(v3_swap("0xt", 2, PB, -1_500_000, 500), META)   # pool pays X out, receives Y
    assert (leg["token_in"], leg["amount_in"], leg["token_out"], leg["amount_out"]) == (Y, 500, X, 1_500_000)


def cycle_logs(tx="0xarb", block=105, tx_idx=2):
    return [v2_swap(tx, 1, PA, 1_000_000, 0, 0, 500, block=block, tx_idx=tx_idx),
            v3_swap(tx, 2, PB, -1_500_000, 500, block=block, tx_idx=tx_idx)]


def test_cycle_detected_with_6_decimals_usd():
    inc = extract_incumbent_arbitrages(cycle_logs(), META, token_decimals={X: 6}, token_prices={X: 1.0})
    assert len(inc) == 1
    i = inc[0]
    assert i.raw_profit == 500_000                       # 1_500_000 - 1_000_000
    assert i.gross_profit_info == {"token": X, "raw_amount": 500_000, "usd": 0.5}   # 0.5 USDC, not 5e-13
    assert i.pools == [PA, PB] and i.tokens == [X, Y]


def test_decimals_unknown_gives_null_never_18():
    inc = extract_incumbent_arbitrages(cycle_logs(), META, token_decimals={}, token_prices={X: 1.0})
    assert inc[0].gross_profit_info["usd"] is None


def test_single_swap_not_arbitrage():
    assert extract_incumbent_arbitrages(cycle_logs()[:1], META) == []
    # degenerate pool with token0 == token1: a lone swap trivially "closes" and is profitable; still not an arb
    meta = {PA: {"token0": X, "token1": X}}
    assert extract_incumbent_arbitrages([v2_swap("0xs", 1, PA, 1_000, 0, 0, 5_000)], meta) == []


def test_non_cyclic_multihop_and_mixed_ending_rejected():
    # X -> Y (PA) , Y -> Z (PC): continuous but ends in Z != X
    logs = [v2_swap("0xm", 1, PA, 1_000_000, 0, 0, 500), v2_swap("0xm", 2, PC, 500, 0, 0, 9_000_000)]   # Z out > X in: only the closure rule rejects it
    assert extract_incumbent_arbitrages(logs, META) == []
    # discontinuous: X -> Y (PA) then X -> Y again (PB) : out Y != in X
    logs = [v2_swap("0xd", 1, PA, 1_000_000, 0, 0, 5_000_000), v2_swap("0xd", 2, PB, 1_000_000, 0, 0, 5_000_000)]   # amounts alone look profitable
    assert extract_incumbent_arbitrages(logs, META) == []


def test_gap_in_middle_with_closed_ends_rejected():
    # X->Y (PA), Z->Y (PC: a1in=Z, a0out=Y), Y->X (PB): ends close (X..X) but leg1 out Y != leg2 in Z
    logs = [v2_swap("0xg", 1, PA, 1_000_000, 0, 0, 500), v2_swap("0xg", 2, PC, 0, 700, 400, 0),
            v2_swap("0xg", 3, PB, 0, 400, 3_000_000, 0)]
    assert extract_incumbent_arbitrages(logs, META) == []


def test_unprofitable_cycle_rejected():
    logs = [v2_swap("0xl", 1, PA, 1_000_000, 0, 0, 500), v3_swap("0xl", 2, PB, -900_000, 500)]
    assert extract_incumbent_arbitrages(logs, META) == []


# ---------------- matching ----------------

def inc(tx, block, idx, pools=(PA, PB), tokens=(X, Y)):
    return IncumbentTx(tx_hash=tx, block_number=block, transaction_index=idx, invoker_from="0xfrom",
                       invoker_to="0xto", swap_count=2, pools=list(pools), tokens=list(tokens), cycle_token=tokens[0],
                       raw_profit=10, gross_profit_usd=None, gross_profit_info={"token": tokens[0], "raw_amount": 10, "usd": None})


def ep(open_b=100, close_b=103, **k):
    d = {"pool_cheap": PA, "pool_expensive": PB, "open_block": open_b, "close_block": close_b, "asset_token": Y}
    d.update(k)
    return d


def test_match_window_bounds_lag0_and_close_inclusive():
    res, _ = match_incumbents([ep()], [inc("0x0", 100, 0)])
    assert res[0]["taken_by_incumbent"] is False          # lag 0 never matches
    res, _ = match_incumbents([ep()], [inc("0x1", 101, 4)])
    assert res[0]["taken_by_incumbent"] and res[0]["lag_blocks"] == 1 and res[0]["tx_index"] == 4
    res, _ = match_incumbents([ep()], [inc("0x3", 103, 0)])
    assert res[0]["taken_by_incumbent"] and res[0]["lag_blocks"] == 3     # close_block inclusive
    res, _ = match_incumbents([ep()], [inc("0x4", 104, 0)])
    assert res[0]["taken_by_incumbent"] is False          # beyond close_block


def test_one_incumbent_matches_only_earliest_episode():
    eps = [ep(open_b=101, close_b=110), ep(open_b=100, close_b=110)]
    res, s = match_incumbents(eps, [inc("0xonly", 105, 1)])
    assert [r["taken_by_incumbent"] for r in res] == [False, True]   # earlier open (100) wins; output keeps input order
    assert s["matched_episodes"] == 1 and s["unique_incumbents_matched"] == 1


def test_second_incumbent_goes_to_second_episode():
    eps = [ep(open_b=100, close_b=110), ep(open_b=101, close_b=110)]
    res, _ = match_incumbents(eps, [inc("0xa", 105, 1), inc("0xb", 106, 1)])
    assert [r["incumbent_tx_hash"] for r in res] == ["0xa", "0xb"]


def test_reverse_direction_and_other_pair_not_matched():
    # incumbent buys Y at PB first (X->Y at PB), sells at PA: opposite of cheap=PA/expensive=PB for asset Y
    res, _ = match_incumbents([ep()], [inc("0xr", 102, 0, pools=(PB, PA), tokens=(X, Y))])
    assert res[0]["taken_by_incumbent"] is False
    res, _ = match_incumbents([ep()], [inc("0xo", 102, 0, pools=(PA, PC), tokens=(X, Y))])
    assert res[0]["taken_by_incumbent"] is False
    # cycle token Y: Y->X at PB (sells Y expensive) then X->Y at PA (buys Y cheap) = same direction
    res, _ = match_incumbents([ep()], [inc("0xs", 102, 0, pools=(PB, PA), tokens=(Y, X))])
    assert res[0]["taken_by_incumbent"] and res[0]["direction_verified"] is True


def test_no_asset_token_matches_pair_but_flags_unverified_direction():
    e = ep()
    del e["asset_token"]
    res, _ = match_incumbents([e], [inc("0xu", 102, 0)])
    assert res[0]["taken_by_incumbent"] and res[0]["direction_verified"] is False


def test_right_censored_uses_window_end_and_txmeta():
    e = ep(close_b=None)
    res, _ = match_incumbents([e], [inc("0xc", 109, 0)])
    assert res[0]["taken_by_incumbent"] is False
    res, _ = match_incumbents([e], [inc("0xc", 109, 0)], txmeta={"0xc": {"from": "0xbot", "to": "0xrouter"}},
                              window_end_block=110)
    assert res[0]["incumbent_from"] == "0xbot" and res[0]["incumbent_to"] == "0xrouter"
    assert res[0]["incumbent_gross_profit"] == {"token": X, "raw_amount": 10, "usd": None}


def test_load_decimals_ignores_missing(tmp_path):
    import json
    p = tmp_path / "d.json"
    p.write_text(json.dumps({X.upper(): {"decimals": 6}, Y: {"symbol": "Y"}, Z: 8, W: {"decimals": None}}))
    assert A.load_decimals(p) == {X: 6, Z: 8}


def test_builtin_prices_and_usd_from_prices():
    from tools.stock_token_radar_engine import USDC_ADDR, USDG_ADDR, WETH_ADDR
    p = A.builtin_prices(2000.0)
    assert p == {USDG_ADDR: 1.0, USDC_ADDR: 1.0, WETH_ADDR: 2000.0}
    assert WETH_ADDR not in A.builtin_prices(None)          # no default ETH price
    # 6-decimal USDG cycle: raw profit 2_500_000 = 2.5 USDG -> usd 2.5
    meta = {PA: {"token0": USDG_ADDR, "token1": Y}, PB: {"token0": USDG_ADDR, "token1": Y}}
    logs = [v2_swap("0xu", 1, PA, 10_000_000, 0, 0, 500), v3_swap("0xu", 2, PB, -12_500_000, 500)]
    i = extract_incumbent_arbitrages(logs, meta, token_decimals={USDG_ADDR: 6}, token_prices=p)[0]
    assert i.gross_profit_info == {"token": USDG_ADDR, "raw_amount": 2_500_000, "usd": 2.5}
    # 18-decimal WETH cycle: 3e15 wei = 0.003 WETH * 2000 = 6.0
    meta = {PA: {"token0": WETH_ADDR, "token1": Y}, PB: {"token0": WETH_ADDR, "token1": Y}}
    logs = [v2_swap("0xw", 1, PA, 10**18, 0, 0, 500), v3_swap("0xw", 2, PB, -(10**18 + 3 * 10**15), 500)]
    i = extract_incumbent_arbitrages(logs, meta, token_decimals={WETH_ADDR: 18}, token_prices=p)[0]
    assert i.gross_profit_info["usd"] == 6.0
    # WETH without --eth-usd: price absent -> null, never defaulted
    i = extract_incumbent_arbitrages(logs, meta, token_decimals={WETH_ADDR: 18}, token_prices=A.builtin_prices(None))[0]
    assert i.gross_profit_info["usd"] is None


def test_load_prices_file_overrides_and_ignores_bad(tmp_path):
    import json
    from tools.stock_token_radar_engine import USDG_ADDR
    f = tmp_path / "p.json"
    f.write_text(json.dumps({X.upper(): 0.25, USDG_ADDR: 0.99, Y: "n/a", Z: -1, W: True}))
    p = A.load_prices(f, None)
    assert p[X] == 0.25 and p[USDG_ADDR] == 0.99
    assert Y not in p and Z not in p and W not in p


def test_cli_accepts_price_flags():
    a = A.parse_args(["--episodes", "e", "--shards-dir", "s", "--universe", "u", "--token-prices", "p.json", "--eth-usd", "1800.5"])
    assert a.eth_usd == 1800.5 and str(a.token_prices) == "p.json"


# ---------------- r3e ----------------
import gzip as _gz
import json as _json


def test_load_pool_meta_priority_and_formats(tmp_path):
    wl, rg, un = tmp_path / "wl.json", tmp_path / "rg.json", tmp_path / "un.json"
    wl.write_text(_json.dumps({"pools": {PA.upper(): {"token0": X.upper(), "token1": Y, "venue": "v3"}, "0xbad": {"token0": X}}}))
    rg.write_text(_json.dumps({"pools": {PA: {"token0": Z, "token1": W}, PB: {"token0": X, "token1": Y}}}))
    un.write_text(_json.dumps({"universe": {PC: {"token0": Y, "token1": Z}, PB: {"token0": W, "token1": W}}}))
    m = A.load_pool_meta(wl, rg, un)
    assert m[PA]["token0"] == X and m[PA]["meta_source"] == "watchlist"        # watchlist beats registry
    assert m[PB]["token1"] == Y and m[PB]["meta_source"] == "registry"        # registry beats universe
    assert m[PC]["meta_source"] == "universe" and "0xbad" not in m             # incomplete entry skipped
    assert A.load_pool_meta() == {}


def test_extraction_coverage_stats_dropped_no_meta_and_flag():
    meta = {PA: {"token0": X, "token1": Y}}                                     # PB has no metadata
    logs = [v2_swap("0xa", 1, PA, 1_000_000, 0, 0, 500), v3_swap("0xa", 2, PB, -1_500_000, 500),
            v2_swap("0xb", 1, PA, 5, 0, 0, 3),
            {"topics": [A.TOPIC_V4_SWAP, POOL_V4, topic_addr(SENDER)], "data": "0x" + "00" * 100, "transactionHash": "0xc"},  # short -> other
            {"topics": ["0x" + "11" * 32], "address": PA}]                      # not a swap: not counted
    st = {}
    inc = extract_incumbent_arbitrages(logs, meta, stats=st)
    ml = st.pop("missing_legs")
    assert inc == [] and st == {"legs_total": 4, "decoded": 2, "dropped_no_meta": 2, "meta_from_unknown": 2, "meta_missing": 2}
    assert ml["total"] == 2 and ml["by_reason"] == {"dropped_no_meta": 2} and ml["by_kind"] == {"V3": 1, "V4": 1}
    cs = A.coverage_summary(st, 0.9)
    assert cs["coverage"]["decoded_ratio"] == 0.5 and cs["flags"] == ["ATTRIBUTION_LOW_COVERAGE"]
    ok = A.coverage_summary({"legs_total": 10, "decoded": 9}, 0.9)
    assert ok["flags"] == [] and ok["coverage"]["decoded_ratio"] == 0.9            # boundary: 0.9 is enough
    assert A.coverage_summary({}, 0.9)["flags"] == ["ATTRIBUTION_LOW_COVERAGE"]    # nothing seen -> flagged


def test_same_block_later_tx_counted_not_matched():
    e = ep(open_b=100, close_b=103, open_tx_index=5)
    incs = [inc("0xearly", 100, 3), inc("0xsame", 100, 5), inc("0xlate1", 100, 6), inc("0xlate2", 100, 9),
            inc("0xother", 100, 8, pools=(PA, PC)), inc("0xreverse", 100, 7, pools=(PB, PA), tokens=(X, Y))]
    res, summ = match_incumbents([e], incs)
    assert res[0]["same_block_later_tx"] == 2 and res[0]["taken_by_incumbent"] is False
    assert summ["same_block_later_tx_episodes"] == 1
    res, _ = match_incumbents([ep(open_b=100, close_b=103)], incs)             # no open_tx_index -> unknown
    assert res[0]["same_block_later_tx"] is None


# --- review gaps N20/N22/N24/N28 ---
def test_incumbent_min_tx_index_chosen_within_block():
    incs = [inc("0xhi", 101, 40), inc("0xlo", 101, 2), inc("0xmid", 101, 17)]
    res, _ = match_incumbents([ep()], incs)
    assert res[0]["incumbent_tx_hash"] == "0xlo" and res[0]["tx_index"] == 2


def test_three_leg_incumbent_never_matches_two_pool_episode():
    three = inc("0x3leg", 101, 0, pools=(PA, PB, PC), tokens=(X, Y, Z))
    res, _ = match_incumbents([ep()], [three])
    assert res[0]["taken_by_incumbent"] is False


def test_v3_leg_token_direction_both_signs():
    pos0 = parse_swap_leg(v3_swap("0xt", 1, PA, 700, -300), META)      # pool receives token0, pays token1
    assert (pos0["token_in"], pos0["amount_in"], pos0["token_out"], pos0["amount_out"]) == (X, 700, Y, 300)
    neg0 = parse_swap_leg(v3_swap("0xt", 2, PA, -700, 300), META)
    assert (neg0["token_in"], neg0["amount_in"], neg0["token_out"], neg0["amount_out"]) == (Y, 300, X, 700)
    assert parse_swap_leg(v3_swap("0xt", 3, PA, 700, 300), META) is None     # both positive: not a swap
    assert parse_swap_leg(v3_swap("0xt", 4, PA, 0, 300), META) is None


def test_attribution_section_degenerate_boundary():
    from tools.chain_census import report as R
    mk_ = lambda i: {"episode_id": f"e{i}", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0, "incumbent_to": "r",
                     "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 1.0}}
    for n, deg in ((19, True), (20, False)):
        eps = [{"episode_id": f"e{i}"} for i in range(n)]
        s = R.attribution_section(eps, {"episodes": [mk_(i) for i in range(n)]})
        assert s["degenerate"] is deg and s["conclusion"].startswith("DEGENERATE") == deg


# --- txmeta (N31 + r3e) ---
def _shard(tmp_path, logs):
    d = tmp_path / "s"
    d.mkdir(exist_ok=True)
    with _gz.open(d / "logs_100_199.jsonl.gz", "wt") as f:
        for l in logs:
            f.write(_json.dumps(l) + "\n")
    return d


class TxRpc:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def call(self, method, params):
        self.calls.append((method, params[0]))
        if params[0] in self.fail and method == "eth_getTransactionByHash":
            raise RuntimeError("boom")
        if method == "eth_getTransactionByHash":
            return {"result": {"from": "0xAA", "to": "0xBB", "nonce": "0x1"}}
        return {"result": {"gasUsed": "0x5", "status": "0x1", "transactionIndex": "0x0", "blockNumber": "0x64"}}


def _swaps(tx, pools_amounts, block=100):
    out = []
    for i, (pool, a_in, a_out) in enumerate(pools_amounts):
        l = v2_swap(tx, i + 1, pool, a_in, 0, 0, a_out, block=block)
        out.append(l)
    return out


def test_txmeta_cycle_prefilter_cap_stopfile_and_error_resume(tmp_path):
    from tools.chain_census import collect as C
    meta = {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}, PC: {"token0": Y, "token1": Z}}
    logs = (_swaps("0xnoncyc", [(PA, 10, 5), (PC, 5, 7)], block=101)                 # X->Y, Y->Z : ends in Z != X : filtered
            + [v2_swap("0xcycle", 1, PA, 10, 0, 0, 5, block=102), v3_swap("0xcycle", 2, PB, -12, 5, block=102)]   # X->Y, Y->X : cycle
            + [v2_swap("0xunk", 1, "0x" + "ee" * 20, 10, 0, 0, 5, block=103), v2_swap("0xunk", 2, PB, 5, 0, 0, 1, block=103)])  # undecodable leg: kept
    d = _shard(tmp_path, logs)
    assert C.find_multi_swap_txs(d, meta) == ["0xcycle", "0xunk"]
    cands = C.find_multi_swap_txs(d, meta)
    assert "0xnoncyc" not in cands and "0xcycle" in cands and "0xunk" in cands
    assert "0xnoncyc" in C.find_multi_swap_txs(d, None)                     # no metadata -> no filtering
    # cap
    r = C.collect_txmeta(TxRpc(), d, tmp_path / "t1.jsonl.gz", pool_meta=meta, max_txs=1)
    assert r["candidates"] == 1 and r["truncated_by_max_txs"] == len(cands) - 1
    # stop-file honoured before any fetch (N31)
    stop = tmp_path / "STOP"
    stop.touch()
    rpc = TxRpc()
    r = C.collect_txmeta(rpc, d, tmp_path / "t2.jsonl.gz", pool_meta=meta, stop_file=stop)
    assert r["stopped"] is True and r["fetched"] == 0 and rpc.calls == []
    # per-tx error recorded, others continue, flushed; resume retries the errored tx only
    out = tmp_path / "t3.jsonl.gz"
    rpc = TxRpc(fail={"0xcycle"})
    r = C.collect_txmeta(rpc, d, out, pool_meta=meta)
    recs = {x["hash"]: x for x in map(_json.loads, _gz.open(out, "rt"))}
    assert r["errors"] == 1 and "error" in recs["0xcycle"] and recs["0xunk"]["from"] == "0xaa"
    rpc2 = TxRpc()
    r2 = C.collect_txmeta(rpc2, d, out, pool_meta=meta)
    assert [c[1] for c in rpc2.calls if c[0] == "eth_getTransactionByHash"] == ["0xcycle"]
    recs = {x["hash"]: x for x in map(_json.loads, _gz.open(out, "rt"))}
    assert "error" not in recs["0xcycle"]


def test_txmeta_flushes_on_unexpected_exception(tmp_path):
    from tools.chain_census import collect as C
    d = _shard(tmp_path, _swaps("0xa", [(PA, 10, 5), (PB, 5, 9)], block=100) + _swaps("0xb", [(PA, 10, 5), (PB, 5, 9)], block=101))

    class Kill(TxRpc):
        def call(self, method, params):
            if params[0] == "0xb":
                raise KeyboardInterrupt()
            return super().call(method, params)
    out = tmp_path / "t.jsonl.gz"
    try:
        C.collect_txmeta(Kill(), d, out)
    except KeyboardInterrupt:
        pass
    assert [x["hash"] for x in map(_json.loads, _gz.open(out, "rt"))] == ["0xa"]


def test_txmeta_cli_has_cap_and_meta_flags():
    from tools.chain_census import collect as C
    a = C.parse_args(["txmeta", "--shards-dir", "s", "--out", "o"])
    assert a.max_txs == 200000
    a = C.parse_args(["txmeta", "--shards-dir", "s", "--out", "o", "--max-txs", "5", "--watchlist", "w.json"])
    assert a.max_txs == 5 and str(a.watchlist) == "w.json"


def test_window_end_block_defaults_from_episodes_json(tmp_path):
    # RIGHT_CENSORED episode (close_block None) opened at 100; incumbent at 109; window_end_block=110 in episodes.json
    shards = tmp_path / "s"
    shards.mkdir()
    logs = [v2_swap("0xarb", 1, PA, 1_000_000, 0, 0, 500, block=109, tx_idx=4),
            v3_swap("0xarb", 2, PB, -1_500_000, 500, block=109, tx_idx=4)]
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in logs:
            f.write(_json.dumps(l) + "\n")
    epf = tmp_path / "ep.json"
    e = {"episode_id": "e1", "pool_cheap": PA, "pool_expensive": PB, "open_block": 100, "close_block": None,
         "status": "RIGHT_CENSORED", "asset_token": Y}
    epf.write_text(_json.dumps({"episodes": [e], "window_end_block": 110, "flags": []}))
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["summary"]["window_end_block_used"] == 110 and r["episodes"][0]["taken_by_incumbent"] is True
    assert r["summary"]["coverage"]["decoded"] == 2 and r["summary"]["flags"] == []
    # explicit flag overrides; and an unfiltered episodes.json is flagged
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--window-end-block", "105", "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["episodes"][0]["taken_by_incumbent"] is False and r["summary"]["window_end_block_used"] == 105
    epf.write_text(_json.dumps({"episodes": [e], "window_end_block": 110, "flags": ["SHARDS_NOT_GIVEN"], "touch_filter": False}))
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--out", str(out)])
    assert "EPISODES_UNFILTERED" in _json.loads(out.read_text())["summary"]["flags"]


def test_hooked_incumbent_stats_count_and_usd():
    HK = "0x" + "9a" * 20
    meta = {PA: {"token0": X, "token1": Y, "hooks": "0x" + "0" * 40}, PB: {"token0": X, "token1": Y, "hooks": HK},
            PC: {"token0": Y, "token1": Z}}
    hooked = A.hooked_pools_of(meta)
    assert hooked == {PB}
    mk = lambda tx, pools, usd: IncumbentTx(tx_hash=tx, block_number=1, transaction_index=0, invoker_from="f", invoker_to="t",
                                           swap_count=len(pools), pools=list(pools), tokens=[X] * len(pools), cycle_token=X,
                                           raw_profit=1, gross_profit_usd=usd, gross_profit_info={})
    st = A.hooked_incumbent_stats([mk("0x1", (PA, PB), 2.5), mk("0x2", (PA, PC), 9.0), mk("0x3", (PB, PA), None), mk("0x4", (PB, PB), 1.5)], hooked)
    base = {k: st[k] for k in ("hooked_pools_known", "incumbent_txs", "gross_usd_sum", "gross_usd_null_count", "incumbent_txs_total")}
    assert base == {"hooked_pools_known": 1, "incumbent_txs": 3, "gross_usd_sum": 4.0, "gross_usd_null_count": 1, "incumbent_txs_total": 4}
    assert st["by_status"]["UNKNOWN"]["count"] == 3 and st["confirmed_txs"] == 0 and st["confirmed_gross_usd_sum"] == 0


# ---------------- r3h: receipt net-flow validation ----------------
FROM_ = "0x455cf4c4" + "00" * 16
TO_ = "0x" + "7a" * 20
OTHER = "0x5173d4" + "00" * 17
T6 = "0x" + "66" * 20          # a 6-decimals cycle token (USDC-like)
RECIP = "0x" + "9b" * 20


def vinc(cycle=X, recipient=None, raw=1_000_000):
    return IncumbentTx(tx_hash="0xv", block_number=1, transaction_index=0, invoker_from=FROM_, invoker_to=TO_, swap_count=2,
                       pools=[PA, PB], tokens=[cycle, Y], cycle_token=cycle, raw_profit=raw, gross_profit_usd=1.0,
                       gross_profit_info={}, last_recipient=recipient)


def tr(token, frm, to, v):
    return {"address": token, "from": frm, "to": to, "value": str(v)}


def vrec(transfers, **k):
    d = {"hash": "0xv", "from": FROM_, "to": TO_}
    if transfers is not None:
        d["transfers"] = transfers
    d.update(k)
    return d


def test_validation_confirmed_when_only_cycle_token_net_inflow():
    ts = [tr(X, PA, TO_, 1_500_000), tr(X, TO_, PB, 1_000_000), tr(X, PB, FROM_, 400_000),     # net into {from,to}: +900k
          tr(Y, PB, PA, 55)]                                                                   # pools shuffle Y among themselves
    v = A.validate_incumbent(vinc(raw=900_000), vrec(ts))
    assert v["status"] == "CONFIRMED" and v["cycle_token_net"] == 900_000


def test_validation_ambiguous_other_token_net_acquired_real_evidence_shape():
    # tx 0x2b9c9ef5.. from 0x455cf4c4: net-acquired 7.04e18 of token 0x5173d4.. -> AMBIGUOUS (unpriced -> any raw > 0)
    ts = [tr(X, PA, FROM_, 10_000), tr(OTHER, PA, FROM_, 7_040_000_000_000_000_000)]
    v = A.validate_incumbent(vinc(), vrec(ts))
    assert v["status"] == "AMBIGUOUS" and v["reason"] == "OTHER_TOKEN_NET_ACQUIRED_UNPRICED"
    assert v["other_net_acquired"][OTHER]["raw"] == 7_040_000_000_000_000_000


def test_validation_dust_threshold_with_known_price_and_decimals():
    small = [tr(X, PA, FROM_, 10_000), tr(OTHER, PA, FROM_, 500_000)]               # 0.5 USDC-like token at $1.0
    big = [tr(X, PA, FROM_, 10_000), tr(OTHER, PA, FROM_, 1_000_001)]               # just over $1
    d, p = {OTHER: 6}, {OTHER: 1.0}
    assert A.validate_incumbent(vinc(raw=10_000), vrec(small), d, p, 1.0)["status"] == "CONFIRMED"
    assert A.validate_incumbent(vinc(raw=10_000), vrec(big), d, p, 1.0)["status"] == "AMBIGUOUS"
    exact = [tr(X, PA, FROM_, 10_000), tr(OTHER, PA, FROM_, 1_000_000)]              # exactly the dust -> not beyond dust
    assert A.validate_incumbent(vinc(raw=10_000), vrec(exact), d, p, 1.0)["status"] == "CONFIRMED"
    assert A.validate_incumbent(vinc(raw=10_000), vrec(big), d, p, 2.0)["status"] == "CONFIRMED"      # configurable dust
    assert A.validate_incumbent(vinc(raw=10_000), vrec(big), {}, p, 1.0)["status"] == "AMBIGUOUS"     # decimals unknown -> ambiguous


def test_validation_unconfirmed_no_net_inflow_to_from_to():
    # profit went somewhere else (e.g. a third wallet): txs 0xfae85.. / 0xd516c.. show no net inflow to from/to
    ts = [tr(X, PA, "0x" + "ee" * 20, 900_000), tr(X, FROM_, PB, 1_000_000), tr(X, PB, FROM_, 1_000_000)]
    v = A.validate_incumbent(vinc(), vrec(ts))
    assert v["status"] == "UNCONFIRMED" and v["cycle_token_net"] == 0
    assert A.validate_incumbent(vinc(), vrec([tr(X, FROM_, PB, 5)]))["status"] == "UNCONFIRMED"      # net outflow
    assert A.validate_incumbent(vinc(), vrec([]))["status"] == "UNCONFIRMED"                          # no transfers at all


def test_validation_last_leg_recipient_counts_as_actor():
    ts = [tr(X, PB, RECIP, 700)]
    assert A.validate_incumbent(vinc(), vrec(ts))["status"] == "UNCONFIRMED"                          # recipient unknown
    assert A.validate_incumbent(vinc(recipient=RECIP, raw=700), vrec(ts))["status"] == "CONFIRMED"


def test_validation_unknown_without_receipt_transfers_backward_compat():
    assert A.validate_incumbent(vinc(), None)["status"] == "UNKNOWN"
    assert A.validate_incumbent(vinc(), vrec(None))["status"] == "UNKNOWN"             # old txmeta without "transfers"
    assert A.validate_incumbent(vinc(), {"hash": "0xv", "error": "boom"})["status"] == "UNKNOWN"


def test_validation_summary_counts_and_sums():
    mk = lambda st, usd: IncumbentTx(tx_hash="0x", block_number=1, transaction_index=0, invoker_from="f", invoker_to="t", swap_count=2,
                                     pools=[PA, PB], tokens=[X, Y], cycle_token=X, raw_profit=1, gross_profit_usd=usd,
                                     gross_profit_info={}, validation=({"status": st} if st else None))
    s = A.validation_summary([mk("CONFIRMED", 2.0), mk("CONFIRMED", None), mk("AMBIGUOUS", 100.0), mk("UNCONFIRMED", 7.0), mk(None, 3.0)])
    assert s["CONFIRMED"] == {"count": 2, "gross_usd_sum": 2.0, "gross_usd_null_count": 1}
    assert s["AMBIGUOUS"]["gross_usd_sum"] == 100.0 and s["UNCONFIRMED"]["count"] == 1
    assert s["UNKNOWN"] == {"count": 1, "gross_usd_sum": 3.0, "gross_usd_null_count": 0}


def test_leg_recipient_decoded_for_v2_and_v3():
    assert parse_swap_leg(v2_swap("0xt", 1, PA, 10, 0, 0, 5), META)["recipient"] == SENDER
    lg3 = v3_swap("0xt", 2, PA, 10, -5)
    assert parse_swap_leg(lg3, META)["recipient"] == SENDER
    i = extract_incumbent_arbitrages(cycle_logs(), META)[0]
    assert i.last_recipient == SENDER


def test_txmeta_receipt_transfers_stored_and_erc721_skipped():
    from tools.chain_census import collect as C
    t = "0x" + "11" * 20
    pad = lambda a: "0x" + a[2:].rjust(64, "0")
    rc = {"gasUsed": "0x5", "logs": [
        {"address": t.upper().replace("0X", "0x"), "topics": [C.TRANSFER_TOPIC, pad(PA), pad(FROM_)], "data": hex(7_000_000)},
        {"address": t, "topics": [C.TRANSFER_TOPIC, pad(PA), pad(FROM_), "0x" + "00" * 31 + "05"], "data": "0x" + "00" * 31 + "01"},      # ERC721
        {"address": t, "topics": ["0x" + "ab" * 32], "data": "0x"}]}
    rec = C.build_txmeta_record("0xh", {"from": "0xAA", "to": "0xBB"}, rc)
    assert rec["transfers"] == [{"address": t, "from": PA, "to": FROM_, "value": "7000000"}]
    assert "transfers" not in C.build_txmeta_record("0xh", {"from": "0xAA"}, {"gasUsed": "0x5"})        # no logs list -> absent
    assert C.build_txmeta_record("0xh", {"from": "0xAA"}, {"gasUsed": "0x5", "logs": []})["transfers"] == []


def test_matching_carries_validation_status():
    i = inc("0xm", 101, 0)
    i.validation = {"status": "CONFIRMED"}
    res, _ = match_incumbents([ep()], [i])
    assert res[0]["incumbent_validation"] == "CONFIRMED"
    res, _ = match_incumbents([ep()], [inc("0xn", 101, 0)])
    assert res[0]["incumbent_validation"] == "UNKNOWN"


def test_attribution_cli_runs_validation_end_to_end(tmp_path):
    shards = tmp_path / "s"
    shards.mkdir()
    logs = cycle_logs(tx="0xarb", block=105, tx_idx=2)
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in logs:
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [dict(ep(open_b=100, close_b=110), episode_id="e1")], "window_end_block": 110, "flags": []}))
    tm = tmp_path / "tm.jsonl.gz"
    with _gz.open(tm, "wt") as f:
        f.write(_json.dumps({"hash": "0xarb", "from": FROM_, "to": TO_, "transfers": [tr(X, PA, FROM_, 500_000)]}) + "\n")
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--txmeta", str(tm), "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["summary"]["incumbent_validation"]["CONFIRMED"]["count"] == 1
    assert r["episodes"][0]["incumbent_validation"] == "CONFIRMED"


# ---------------- r3i: native cycle token, sink recipients, txmeta join ----------------
POOL_52E6 = "0x52e65b17" + "00" * 16
POOL_F4D0 = "0xf4d0171f" + "00" * 16
SINK = "0xeda7356f" + "00" * 16
A1A4 = "0xa1a4c732" + "00" * 16
PM = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
TOK = "0x" + "70" * 20            # the cycle token of tx 0x3a25a0a6a433


def sink_inc(**k):
    d = dict(cycle=TOK, recipient=PM, raw=40_246)
    d.update(k)
    i = vinc(**d)
    i.invoker_from = i.invoker_to = A1A4
    i.pools = [POOL_52E6, POOL_F4D0]
    return i


def sink_rec(extra=()):
    ts = [tr(TOK, POOL_F4D0, POOL_52E6, 281_993_668), tr(TOK, POOL_F4D0, SINK, 40_246)] + list(extra)
    return {"hash": "0x3a25a0a6a433", "from": A1A4, "to": A1A4, "transfers": ts}


def test_native_eth_cycle_token_is_unknown_native_not_unconfirmed():
    zero = "0x" + "0" * 40
    i = vinc(cycle=zero)
    assert A.validate_incumbent(i, vrec([tr(X, PA, FROM_, 5)]))["status"] == "UNKNOWN_NATIVE"      # transfers present: still unknown
    assert A.validate_incumbent(i, None)["status"] == "UNKNOWN_NATIVE"                              # even without any txmeta
    assert A.validate_incumbent(vinc(cycle=X), vrec([]))["status"] == "UNCONFIRMED"                 # an ERC20 with no inflow is UNCONFIRMED


def test_sink_recipient_real_numbers_confirmed_sink():
    # tx 0x3a25a0a6a433: pool 52e6 +281,993,668, pool f4d0 -282,033,914, sink eda7356f +40,246 == raw_profit
    v = A.validate_incumbent(sink_inc(), sink_rec(), pool_addrs={POOL_52E6, POOL_F4D0})
    assert v["status"] == "CONFIRMED_SINK" and v["cycle_token_net"] == 0
    assert v["profit_recipients"] == [{"addr": SINK, "amount": 40_246}]


def test_sink_pools_known_only_via_watchlist_and_poolmanager_excluded():
    inc_ = sink_inc()
    inc_.pools = ["0x" + "12" * 20, "0x" + "34" * 20]                       # leg pools differ from the transfer pools
    rec_ = sink_rec()
    # without the pool list the two pools count as "recipients": 281,993,668 + 40,246 >= raw -> still sink, but 52e6 is listed
    assert [r["addr"] for r in A.validate_incumbent(inc_, rec_)["profit_recipients"]][0] == POOL_52E6
    v = A.validate_incumbent(inc_, rec_, pool_addrs={POOL_52E6, POOL_F4D0})                           # watchlist addresses
    assert v["profit_recipients"] == [{"addr": SINK, "amount": 40_246}]
    # PoolManager receiving the token is infrastructure, never a profit recipient
    rec2 = {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(TOK, POOL_F4D0, PM, 40_246)]}
    assert A.validate_incumbent(sink_inc(recipient=None), rec2, pool_addrs={POOL_F4D0})["status"] == "UNCONFIRMED"


def test_sink_tolerance_boundary_and_actor_confirmed_kept():
    pools = {POOL_52E6, POOL_F4D0}
    mk = lambda amt: {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(TOK, POOL_F4D0, SINK, amt)]}
    assert A.validate_incumbent(sink_inc(raw=10_000), mk(9_500), pool_addrs=pools)["status"] == "CONFIRMED_SINK"     # exactly -5%
    assert A.validate_incumbent(sink_inc(raw=10_000), mk(9_499), pool_addrs=pools)["status"] == "UNCONFIRMED"       # just under
    assert A.validate_incumbent(sink_inc(raw=10_000), mk(10_000), pool_addrs=pools)["status"] == "CONFIRMED_SINK"
    # the original rule is untouched: actors receiving the token -> CONFIRMED (not SINK)
    rec3 = {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(TOK, POOL_F4D0, A1A4, 40_246)]}
    assert A.validate_incumbent(sink_inc(), rec3, pool_addrs=pools)["status"] == "CONFIRMED"


def test_sink_other_token_check_only_for_actors_and_recipients_not_third_parties():
    pools = {POOL_52E6, POOL_F4D0}
    third = "0x" + "ab" * 20
    # the SINK itself nets another token (unpriced) -> ambiguous
    v = A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, POOL_52E6, SINK, 5_000_000_000_000_000_000)]), pool_addrs=pools)
    assert v["status"] == "AMBIGUOUS" and v["reason"] == "SINK_OTHER_TOKEN_NET_ACQUIRED_UNPRICED"
    # an actor (tx.from) nets another token -> ambiguous too
    v1 = A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, POOL_52E6, A1A4, 5_000_000_000_000_000_000)]), pool_addrs=pools)
    assert v1["status"] == "AMBIGUOUS"
    # an arbitrary third party (e.g. a hook-fee recipient paid by the PoolManager) does NOT make it ambiguous
    v2 = A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, PM, third, 5_000_000_000_000_000_000)]), pool_addrs=pools)
    assert v2["status"] == "CONFIRMED_SINK"
    # priced dust ($0.01) on the sink: 10_000 raw of a 6-decimals $1 token is within dust, 10_001 is beyond
    d, p = {OTHER: 6}, {OTHER: 1.0}
    assert A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, POOL_52E6, SINK, 10_000)]), d, p, 0.01, pools)["status"] == "CONFIRMED_SINK"
    assert A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, POOL_52E6, SINK, 10_001)]), d, p, 0.01, pools)["status"] == "AMBIGUOUS"
    # a pool receiving another token does not matter
    assert A.validate_incumbent(sink_inc(), sink_rec([tr(OTHER, SINK, POOL_52E6, 9)]), pool_addrs=pools)["status"] == "CONFIRMED_SINK"


def test_validation_summary_and_hooked_stats_by_status_confirmed_headline():
    HK = "0x" + "9a" * 20
    mk = lambda tx, st, usd, pools=(PA, HK): IncumbentTx(
        tx_hash=tx, block_number=1, transaction_index=0, invoker_from="f", invoker_to="t", swap_count=2, pools=list(pools),
        tokens=[X, Y], cycle_token=X, raw_profit=1, gross_profit_usd=usd, gross_profit_info={}, validation={"status": st})
    incs = [mk("a", "CONFIRMED", 2.0), mk("b", "CONFIRMED_SINK", 3.0), mk("c", "AMBIGUOUS", 500.0), mk("d", "UNKNOWN_NATIVE", 7.0),
            mk("e", "UNCONFIRMED", 9.0), mk("f", "CONFIRMED", 100.0, pools=(PA, PB))]            # f touches no hooked pool
    vs = A.validation_summary(incs)
    assert vs["CONFIRMED_SINK"] == {"count": 1, "gross_usd_sum": 3.0, "gross_usd_null_count": 0}
    assert vs["UNKNOWN_NATIVE"]["count"] == 1 and vs["CONFIRMED"]["gross_usd_sum"] == 102.0
    h = A.hooked_incumbent_stats(incs, {HK})
    assert h["incumbent_txs"] == 5 and h["confirmed_txs"] == 2 and h["confirmed_gross_usd_sum"] == 5.0     # a + b only
    assert h["by_status"]["AMBIGUOUS"] == {"count": 1, "gross_usd_sum": 500.0, "gross_usd_null_count": 0}
    assert h["by_status"]["UNKNOWN_NATIVE"]["count"] == 1 and h["gross_usd_sum"] == 521.0                  # unvalidated total kept, labelled


def test_report_headline_gross_includes_sink_not_native_or_ambiguous():
    from tools.chain_census import report as R
    eps = [{"episode_id": f"e{i}"} for i in range(5)]
    mk_ = lambda i, st, usd: {"episode_id": f"e{i}", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0, "incumbent_to": "r",
                              "incumbent_validation": st, "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": usd}}
    attr = {"episodes": [mk_(0, "CONFIRMED", 2.0), mk_(1, "CONFIRMED_SINK", 3.0), mk_(2, "AMBIGUOUS", 90.0),
                         mk_(3, "UNKNOWN_NATIVE", 80.0), mk_(4, "UNCONFIRMED", 70.0)]}
    s = R.attribution_section(eps, attr)
    assert s["incumbent_gross_profit_usd_sum"] == 5.0
    v = s["incumbent_validation_taken"]
    assert v["CONFIRMED_SINK"] == {"count": 1, "gross_usd_sum": 3.0} and v["UNKNOWN_NATIVE"] == {"count": 1, "gross_usd_sum": 80.0}
    assert "UNKNOWN_NATIVE 1" in s["conclusion"]
    # actual vs theoretical headline also counts SINK
    e = [dict(mkep_("a", "b", 1.0), episode_id="e1"), dict(mkep_("c", "d", 1.0), episode_id="e3")]
    avt = R.actual_vs_theoretical(e, attr)
    assert avt["confirmed_only"]["matched"] == 1 and avt["confirmed_only"]["actual_sum"] == 3.0


def mkep_(a, b, v):
    return {"episode_id": f"{a}|{b}", "pool_cheap": a, "pool_expensive": b, "open_block": 1, "close_block": 2, "peak_net_usd": v}


def test_txmeta_join_fills_invoker_from_to_by_hash(tmp_path):
    i = inc("0xAbC", 101, 3)
    i.invoker_from, i.invoker_to = "0xsender", "unknown"
    j = inc("0xnone", 101, 4)
    j.invoker_to = "unknown"
    st = A.apply_txmeta_to_incumbents([i, j], {"0xabc": {"hash": "0xabc", "from": "0xREALFROM", "to": "0xREALTO"}})
    assert (i.invoker_from, i.invoker_to) == ("0xrealfrom", "0xrealto")
    assert j.invoker_to == "unknown" and st == {"incumbents": 2, "txmeta_joined": 1, "invoker_to_unknown": 1}
    errs = A.apply_txmeta_to_incumbents([j], {"0xnone": {"hash": "0xnone", "error": "x", "to": "0xshould-not-apply"}})
    assert j.invoker_to == "unknown" and errs["txmeta_joined"] == 0
    res, _ = match_incumbents([ep()], [i], {"0xabc": {"from": "0xrealfrom", "to": "0xrealto"}})
    assert res[0]["incumbent_to"] == "0xrealto" and res[0]["incumbent_from"] == "0xrealfrom"


def test_attribution_cli_writes_real_invoker_to_and_sink_status(tmp_path):
    shards = tmp_path / "s"
    shards.mkdir()
    logs = cycle_logs(tx="0xarb", block=105, tx_idx=2)
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in logs:
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [dict(ep(open_b=100, close_b=110), episode_id="e1")], "window_end_block": 110, "flags": []}))
    tm = tmp_path / "tm.jsonl.gz"
    with _gz.open(tm, "wt") as f:                       # profit (500_000 of X) goes to a third address, not from/to
        f.write(_json.dumps({"hash": "0xarb", "from": FROM_, "to": TO_, "transfers": [tr(X, PA, "0x" + "5c" * 20, 500_000)]}) + "\n")
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--txmeta", str(tm), "--sink-min-repeats", "1",
            "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["episodes"][0]["incumbent_to"] == TO_ and r["episodes"][0]["incumbent_from"] == FROM_
    assert r["incumbents"][0]["invoker_to"] == TO_ and r["summary"]["txmeta_join"]["txmeta_joined"] == 1
    assert r["summary"]["incumbent_validation"]["CONFIRMED_SINK"]["count"] == 1 and r["episodes"][0]["incumbent_validation"] == "CONFIRMED_SINK"


# ---------------- r3j: magnitude check, confirmed net as actual gross, sink recipient audit ----------------
def test_magnitude_mismatch_reviewer_counterexample_1_wei_vs_1000_weth():
    W = 10 ** 18
    i = vinc(raw=1000 * W)
    v = A.validate_incumbent(i, vrec([tr(X, PA, FROM_, 1)]))                         # raw 1000 WETH, net inflow 1 wei
    assert v["status"] == "MAGNITUDE_MISMATCH" and v["net_over_raw"] == 1 / (1000 * W) and v["raw_profit"] == 1000 * W
    assert A.validate_incumbent(i, vrec([tr(X, PA, FROM_, 1000 * W)]))["status"] == "CONFIRMED"
    # too large is just as wrong
    v2 = A.validate_incumbent(vinc(raw=1000), vrec([tr(X, PA, FROM_, 5000)]))
    assert v2["status"] == "MAGNITUDE_MISMATCH" and v2["net_over_raw"] == 5.0


def test_magnitude_tolerance_relative_first_5pct_with_cent_dust_floor():
    base = lambda n, raw=100_000, **k: A.validate_incumbent(vinc(raw=raw), vrec([tr(X, PA, FROM_, n)]), **k)["status"]
    assert base(100_000) == "CONFIRMED" and base(105_000) == "CONFIRMED" and base(95_000) == "CONFIRMED"      # exactly 5%
    assert base(105_001) == "MAGNITUDE_MISMATCH" and base(94_999) == "MAGNITUDE_MISMATCH"
    # $0.01 dust floor only matters for tiny profits: X priced $1 with 6 decimals -> dust_raw = 10_000
    d, p = {X: 6}, {X: 1.0}
    assert A.validate_incumbent(vinc(raw=100_000), vrec([tr(X, PA, FROM_, 110_000)]), d, p, 0.01)["status"] == "CONFIRMED"           # |10_000| <= floor
    assert A.validate_incumbent(vinc(raw=100_000), vrec([tr(X, PA, FROM_, 110_001)]), d, p, 0.01)["status"] == "MAGNITUDE_MISMATCH"
    assert A.validate_incumbent(vinc(raw=100_000), vrec([tr(X, PA, FROM_, 110_000)]))["status"] == "MAGNITUDE_MISMATCH"                # no price -> no floor
    # the old $1 absolute floor is gone: a $0.03 profit cannot be "confirmed" by a $0.95 unrelated inflow
    assert A.validate_incumbent(vinc(raw=30_000), vrec([tr(X, PA, FROM_, 950_000)]), d, p, 0.01)["status"] == "MAGNITUDE_MISMATCH"
    assert A.validate_incumbent(vinc(raw=30_000), vrec([tr(X, PA, FROM_, 950_000)]), d, p, 1.0)["status"] == "CONFIRMED"               # (floor $1 would have)


def test_sink_magnitude_1000x_not_confirmed_sink_and_ratio_recorded():
    pools = {POOL_52E6, POOL_F4D0}
    mk = lambda amt: {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(TOK, POOL_F4D0, SINK, amt)]}
    v = A.validate_incumbent(sink_inc(), mk(40_246 * 1000), pool_addrs=pools)
    assert v["status"] == "MAGNITUDE_MISMATCH" and v["reason"] == "SINK_NET_GT_RAW_PROFIT" and v["net_over_raw"] == 1000.0
    assert v["profit_recipients"][0]["addr"] == SINK
    ok = A.validate_incumbent(sink_inc(), mk(40_246), pool_addrs=pools)
    assert ok["status"] == "CONFIRMED_SINK" and ok["net_over_raw"] == 1.0 and ok["confirmed_net_raw"] == 40_246
    assert A.validate_incumbent(sink_inc(raw=10_000), mk(10_500), pool_addrs=pools)["status"] == "CONFIRMED_SINK"     # +5%
    assert A.validate_incumbent(sink_inc(raw=10_000), mk(10_501), pool_addrs=pools)["status"] == "MAGNITUDE_MISMATCH"


def test_actual_gross_is_confirmed_net_usd_not_raw_profit():
    i = vinc(raw=1_000_000)                                              # decoded raw profit 1.0 token (6 decimals)
    i.gross_profit_usd, i.gross_profit_info = 1.0, {"token": X, "raw_amount": 1_000_000, "usd": 1.0}
    i.validation = A.validate_incumbent(i, vrec([tr(X, PA, FROM_, 1_005_000)]), {X: 6}, {X: 2.0})       # net 1.005 tokens at $2
    assert i.validation["status"] == "CONFIRMED" and i.validation["confirmed_usd"] == 2.01
    A.apply_confirmed_net(i, {X: 6}, {X: 2.0})
    assert i.gross_profit_usd == 2.01 and i.gross_profit_info["usd"] == 2.01
    assert i.gross_profit_info["confirmed_net_raw"] == 1_005_000 and i.gross_profit_info["decoded_raw_profit"] == 1_000_000
    j = vinc(raw=1_000_000)
    j.gross_profit_usd, j.gross_profit_info = 5.0, {"usd": 5.0}
    j.validation = {"status": "MAGNITUDE_MISMATCH"}
    A.apply_confirmed_net(j, {}, {})
    assert j.gross_profit_usd == 5.0                                      # untouched for non-confirmed statuses
    k = vinc(raw=1_000_000)
    k.validation = A.validate_incumbent(k, vrec([tr(X, PA, FROM_, 1_000_000)]))                         # no price -> confirmed_usd None
    A.apply_confirmed_net(k, {}, {})
    assert k.gross_profit_usd is None and k.validation["status"] == "CONFIRMED"


def test_sink_recipient_top_by_count_and_amount_and_status_labels():
    S1, S2, S3 = "0x" + "51" * 20, "0x" + "52" * 20, "0x" + "53" * 20
    mk = lambda recips, st="CONFIRMED_SINK": IncumbentTx(
        tx_hash="0x", block_number=1, transaction_index=0, invoker_from="f", invoker_to="t", swap_count=2, pools=[PA, PB],
        tokens=[X, Y], cycle_token=X, raw_profit=1, gross_profit_usd=None, gross_profit_info={},
        validation={"status": st, "profit_recipients": [{"addr": a, "amount": v} for a, v in recips]})
    incs = [mk([(S1, 1_000_000)]), mk([(S1, 2_000_000)]), mk([(S2, 50_000_000)]), mk([(S2, 1), (S3, 7)], "MAGNITUDE_MISMATCH"),
            IncumbentTx(tx_hash="0y", block_number=1, transaction_index=0, invoker_from="f", invoker_to="t", swap_count=2, pools=[PA, PB],
                        tokens=[X, Y], cycle_token=X, raw_profit=1, gross_profit_usd=None, gross_profit_info={}, validation={"status": "CONFIRMED"})]
    t = A.sink_recipient_top(incs, {X: 6}, {X: 1.0}, n=2)
    assert t["distinct_recipients"] == 3
    assert [r["addr"] for r in t["by_count"]] == [S2, S1]                  # S2: 2 txs (tie with S1 broken by usd), S1: 2 txs
    assert t["by_count"][0]["count"] == 2 and t["by_count"][0]["usd_sum"] == 50.000001
    assert [r["addr"] for r in t["by_amount"]] == [S2, S1] and t["by_amount"][1]["usd_sum"] == 3.0
    assert t["by_count"][0]["statuses"] == {"CONFIRMED_SINK": 1, "MAGNITUDE_MISMATCH": 1}
    unk = A.sink_recipient_top(incs, {}, {})["by_amount"][0]               # no price: usd_sum 0, unknown counted
    assert unk["usd_sum"] == 0.0 and unk["usd_unknown_count"] >= 1
    assert len(A.sink_recipient_top(incs, {X: 6}, {X: 1.0}, n=1)["by_count"]) == 1


def test_attribution_cli_outputs_sink_top_and_confirmed_usd(tmp_path):
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in cycle_logs(tx="0xarb", block=105, tx_idx=2):
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [dict(ep(open_b=100, close_b=110), episode_id="e1")], "window_end_block": 110, "flags": []}))
    dec = tmp_path / "dec.json"
    dec.write_text(_json.dumps({X: 6}))
    pr = tmp_path / "pr.json"
    pr.write_text(_json.dumps({X: 2.0}))
    tm = tmp_path / "tm.jsonl.gz"
    with _gz.open(tm, "wt") as f:                       # decoded raw profit is 500_000; receipt shows 505_000 to a third address
        f.write(_json.dumps({"hash": "0xarb", "from": FROM_, "to": TO_, "transfers": [tr(X, PA, "0x" + "5c" * 20, 505_000)]}) + "\n")
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--txmeta", str(tm), "--decimals", str(dec),
            "--token-prices", str(pr), "--sink-min-repeats", "1", "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["episodes"][0]["incumbent_validation"] == "CONFIRMED_SINK"
    assert r["episodes"][0]["incumbent_gross_profit"]["usd"] == 1.01 and r["episodes"][0]["incumbent_gross_profit"]["confirmed_net_raw"] == 505_000
    top = r["summary"]["sink_recipient_top"]
    assert top["distinct_recipients"] == 1 and top["by_count"][0]["addr"] == "0x" + "5c" * 20


# ---------------- r3k: unwrapped native (WETH burn to the zero address) ----------------
WETH_ = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
ZERO_A = "0x" + "0" * 40
DEAD_A = "0x000000000000000000000000000000000000dead"


def weth_inc(raw=1_000_000_000_000_000_000):
    i = vinc(cycle=WETH_, raw=raw)
    i.invoker_from = i.invoker_to = A1A4
    i.pools = [POOL_52E6, POOL_F4D0]
    return i


def test_weth_transfer_to_zero_address_is_unwrapped_native_not_sink():
    W = 10 ** 18
    rec_ = {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(WETH_, POOL_F4D0, ZERO_A, W)]}
    v = A.validate_incumbent(weth_inc(W), rec_, pool_addrs={POOL_52E6, POOL_F4D0})
    assert v["status"] == "UNWRAPPED_NATIVE" and v["unwrapped_raw"] == W and v["unwrapped"] == [{"addr": ZERO_A, "amount": W}]
    assert "profit_recipients" not in v and "UNWRAPPED_NATIVE" not in A.CONFIRMED_STATUSES
    v2 = A.validate_incumbent(weth_inc(W), {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(WETH_, POOL_F4D0, DEAD_A, W)]},
                              pool_addrs={POOL_F4D0})
    assert v2["status"] == "UNWRAPPED_NATIVE" and v2["unwrapped"][0]["addr"] == DEAD_A
    # priced: confirmed USD is reported for the unwrapped amount (separately, not headline)
    v3 = A.validate_incumbent(weth_inc(W), rec_, {WETH_: 18}, {WETH_: 3000.0}, 1.0, {POOL_F4D0})
    assert v3["unwrapped_usd"] == 3000.0


def test_sink_recomputed_without_burn_addresses_and_magnitude_still_decides():
    W = 10 ** 18
    pools = {POOL_52E6, POOL_F4D0}
    # a real third-party recipient gets the profit while 5 WETH are also burned: the sink (not the burn) decides
    ts = [tr(WETH_, POOL_F4D0, SINK, W), tr(WETH_, POOL_F4D0, ZERO_A, 5 * W)]
    v = A.validate_incumbent(weth_inc(W), {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": ts}, pool_addrs=pools)
    assert v["status"] == "CONFIRMED_SINK" and v["profit_recipients"] == [{"addr": SINK, "amount": W}]       # zero address not a recipient
    # burn alone that does not reach raw_profit - tol -> UNCONFIRMED
    small = {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": [tr(WETH_, POOL_F4D0, ZERO_A, W // 2)]}
    assert A.validate_incumbent(weth_inc(W), small, pool_addrs=pools)["status"] == "UNCONFIRMED"
    # burn is not the MAJOR positive net (sink gets more): sink path owns it (and magnitude says mismatch for the huge sink)
    big_sink = [tr(WETH_, POOL_F4D0, SINK, 10 * W), tr(WETH_, POOL_F4D0, ZERO_A, W)]
    assert A.validate_incumbent(weth_inc(W), {"hash": "0x1", "from": A1A4, "to": A1A4, "transfers": big_sink}, pool_addrs=pools)["status"] == "MAGNITUDE_MISMATCH"
    # zero address never appears in the sink audit table
    i = weth_inc(W)
    i.validation = v
    assert [r["addr"] for r in A.sink_recipient_top([i])["by_count"]] == [SINK]


def test_unwrapped_native_counted_separately_in_summary_and_report():
    i = weth_inc()
    i.gross_profit_usd = 12.5
    i.validation = {"status": "UNWRAPPED_NATIVE"}
    s = A.validation_summary([i])
    assert s["UNWRAPPED_NATIVE"] == {"count": 1, "gross_usd_sum": 12.5, "gross_usd_null_count": 0} and s["CONFIRMED"]["count"] == 0
    from tools.chain_census import report as R
    eps = [{"episode_id": "e0"}]
    attr = {"episodes": [{"episode_id": "e0", "taken_by_incumbent": True, "lag_blocks": 1, "tx_index": 0, "incumbent_to": "r",
                          "incumbent_validation": "UNWRAPPED_NATIVE", "incumbent_gross_profit": {"token": "T", "raw_amount": 1, "usd": 12.5}}]}
    sec = R.attribution_section(eps, attr)
    assert sec["incumbent_gross_profit_usd_sum"] == 0.0 and sec["incumbent_validation_taken"]["UNWRAPPED_NATIVE"] == {"count": 1, "gross_usd_sum": 12.5}
    assert "UNWRAPPED_NATIVE 1" in sec["conclusion"]


# ---------------- r3l: real 0x28c3c789 case + same-entity evidence for CONFIRMED_SINK ----------------
USDG_ = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
FLEET = "0x62fc80823e766e4cc7cce3ca745d6bb39fbcf4ca"
FROM33 = "0x33f938b8" + "00" * 16
POOL_C612 = "0xc612" + "00" * 18
SINK28 = "0x28c3c789" + "00" * 16
HOOKFEE = "0xe5e702641e" + "00" * 15
TOK4A = "0x4a0e65" + "00" * 17


def real28(tx="0xfae852241b", sink=SINK28, frm=FROM33, to=FLEET):
    i = vinc(cycle=USDG_, raw=528_104_079)
    i.tx_hash, i.invoker_from, i.invoker_to, i.pools = tx, frm, to, [POOL_C612, "0x" + "c7" * 20]
    rec_ = {"hash": tx, "from": frm, "to": to, "transfers": [
        tr(USDG_, POOL_C612, to, 4_810_829_801), tr(USDG_, to, PM, 4_282_725_722), tr(USDG_, to, sink, 528_104_079),
        tr(TOK4A, PM, HOOKFEE, 1_016_600_000_000_000_000)]}
    return i, rec_


def test_real_0x28c3c789_case_confirmed_sink_despite_third_party_hook_fee_receipt():
    i, r_ = real28()
    v = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
    assert v["status"] == "CONFIRMED_SINK" and v["profit_recipients"] == [{"addr": SINK28, "amount": 528_104_079}]
    assert v["net_over_raw"] == 1.0 and v["cycle_token_net"] == 0
    assert TOK4A not in v["other_net_acquired"]                                    # the hook-fee recipient is not part of the entity


def fleet_incs(n, same_from=False, to=FLEET, prefix="0xtx", sink=SINK28):
    out = []
    for k in range(n):
        i, r_ = real28(tx=f"{prefix}{k}", frm=(FROM33 if same_from else f"0x{k:040x}"), to=to, sink=sink)
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        out.append(i)
    return out


def test_real_0x28c3c789_same_to_distinct_from_is_contract_entity_only_not_headline():
    incs = fleet_incs(10)                                # 10 txs, 10 distinct tx.from, ALL tx.to = the fleet contract
    ev = A.apply_sink_entity_evidence(incs, 3)
    assert [i.validation["status"] for i in incs] == ["CONFIRMED_SINK_CONTRACT"] * 10
    assert "CONFIRMED_SINK_CONTRACT" not in A.CONFIRMED_STATUSES and "CONFIRMED_SINK_CONTRACT" in A.ALL_STATUSES
    assert ev["confirmed_contract_only"] == 10 and ev["downgraded_no_entity_evidence"] == 0
    assert ev["per_sink"][SINK28]["same_to_max"] == 10 and ev["per_sink"][SINK28]["same_from_max"] == 1
    assert ev["per_contract"][FLEET] == {"sink_candidate_txs": 10, "to_one_sink_share": 1.0}
    assert incs[0].validation["sink_entity_evidence"] == "contract"
    vs = A.validation_summary(incs)
    assert vs["CONFIRMED_SINK_CONTRACT"]["count"] == 10 and vs["CONFIRMED_SINK"]["count"] == 0
    i0, r0 = real28(tx="0xtx0", frm=f"0x{0:040x}")
    i0.validation = A.validate_incumbent(i0, r0, {USDG_: 6}, {USDG_: 1.0}, 0.01, {POOL_C612})
    i0.validation["status"] = "CONFIRMED_SINK_CONTRACT"
    A.apply_confirmed_net(i0, {USDG_: 6}, {USDG_: 1.0})                              # still gets its confirmed net USD for the listing
    assert i0.gross_profit_usd == 528.104079


def test_same_from_three_times_is_headline_confirmed_sink():
    incs = fleet_incs(3, same_from=True, to="0x" + "99" * 20)                     # the originator repeats; to is irrelevant
    ev = A.apply_sink_entity_evidence(incs, 3)
    assert [i.validation["status"] for i in incs] == ["CONFIRMED_SINK"] * 3 and ev["confirmed_contract_only"] == 0
    assert incs[0].validation["sink_entity_evidence"] == "originator"
    two = fleet_incs(2, same_from=True, prefix="0xq", to="0x" + "99" * 20)         # only 2 repeats and different... same to too -> not enough
    ev2 = A.apply_sink_entity_evidence(two, 3)
    assert [i.validation["status"] for i in two] == ["UNCONFIRMED"] * 2 and ev2["downgraded_no_entity_evidence"] == 2
    assert two[0].validation["reason"] == "SINK_NO_ENTITY_EVIDENCE"


def test_public_router_same_to_but_spread_over_many_sinks_is_not_contract_entity():
    ROUTER = "0x" + "aa" * 20
    incs = []
    for k in range(10):                                                           # one router paying out to 5 different sinks (2 each)
        sink = f"0x{k % 5 + 1:040x}"
        i, r_ = real28(tx=f"0xr{k}", frm=f"0x{k:040x}", to=ROUTER, sink=sink)
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs.append(i)
    ev = A.apply_sink_entity_evidence(incs, 3)
    assert all(i.validation["status"] == "UNCONFIRMED" for i in incs) and ev["downgraded_no_entity_evidence"] == 10
    # 8 of 10 to the same sink (80%) qualifies; 7 of 10 (70%) does not
    def mix(n_same, tag):
        out = []
        for k in range(10):
            sink = SINK28 if k < n_same else f"0x{k + 100:040x}"
            i, r_ = real28(tx=f"0x{tag}{k}", frm=f"0x{k:040x}", to=ROUTER, sink=sink)
            i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
            out.append(i)
        return out
    m8, m7 = mix(8, "m"), mix(7, "n")
    A.apply_sink_entity_evidence(m8, 3)
    A.apply_sink_entity_evidence(m7, 3)
    assert m8[0].validation["status"] == "CONFIRMED_SINK_CONTRACT" and m7[0].validation["status"] == "UNCONFIRMED"


def test_sink_entity_evidence_same_from_also_counts_and_min_repeats_configurable():
    incs = []
    for k in range(3):                                   # SAME from, different to
        i, r_ = real28(tx=f"0xtx{k}", to=f"0x{k + 1:040x}")
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs.append(i)
    ev = A.apply_sink_entity_evidence(incs, 3)
    assert ev["downgraded_no_entity_evidence"] == 0 and ev["per_sink"][SINK28]["same_from_max"] == 3
    incs2 = []
    for k in range(3):                                   # nothing in common between the 3 txs
        i, r_ = real28(tx=f"0xu{k}", frm=f"0x{k + 10:040x}", to=f"0x{k + 20:040x}")
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs2.append(i)
    assert A.apply_sink_entity_evidence(incs2, 3)["downgraded_no_entity_evidence"] == 3
    incs3 = []
    for k in range(3):
        i, r_ = real28(tx=f"0xv{k}", frm=f"0x{k + 10:040x}", to=f"0x{k + 20:040x}")
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs3.append(i)
    assert A.apply_sink_entity_evidence(incs3, 1)["downgraded_no_entity_evidence"] == 0               # min_repeats=1


def test_sink_entity_evidence_is_per_sink_and_ignores_dust_recipients_and_other_statuses():
    other_sink = "0x" + "77" * 20
    a, ra = real28(tx="0xa")
    b, rb = real28(tx="0xb", sink=other_sink)                          # same entity, a DIFFERENT sink: separate counters
    for i, r_ in ((a, ra), (b, rb)):
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
    c = vinc()
    c.validation = {"status": "CONFIRMED", "profit_recipients": [{"addr": SINK28, "amount": 1}]}      # not a sink candidate
    ev = A.apply_sink_entity_evidence([a, b, c], 2)
    assert ev["sink_candidates"] == 2 and ev["downgraded_no_entity_evidence"] == 2 and c.validation["status"] == "CONFIRMED"
    # a minor recipient (< 10% of the sink total) without evidence does not block a well-evidenced main sink
    incs = []
    for k in range(3):
        i, r_ = real28(tx=f"0xw{k}")                                                  # SAME tx.from for the main sink
        r_["transfers"].append(tr(USDG_, FLEET, f"0x{k + 1:040x}", 1_000_000))        # a different minor recipient each tx: no evidence
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        assert i.validation["status"] == "CONFIRMED_SINK" and len(i.validation["profit_recipients"]) == 2
        incs.append(i)
    ev3 = A.apply_sink_entity_evidence(incs, 3)
    assert ev3["downgraded_no_entity_evidence"] == 0 and all(i.validation["sink_entity_evidence"] == "originator" for i in incs)
    # ... but a recipient carrying >= 10% needs its own evidence: it appears in only ONE tx -> that tx is downgraded
    incs2 = []
    for k in range(3):
        i, r_ = real28(tx=f"0xz{k}")
        if k == 0:
            i.raw_profit = 588_104_079
            r_["transfers"].append(tr(USDG_, FLEET, "0x" + "ee" * 20, 60_000_000))    # 60M / 588M = 10.2% of the sink total
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs2.append(i)
    A.apply_sink_entity_evidence(incs2, 3)
    assert incs2[0].validation["status"] == "UNCONFIRMED" and incs2[1].validation["status"] == "CONFIRMED_SINK"


def test_cli_sink_min_repeats_default_three_downgrades_a_lone_sink(tmp_path):
    A.parse_args(["--episodes", "e", "--shards-dir", "s", "--watchlist", "w"])
    assert A.parse_args(["--episodes", "e", "--shards-dir", "s", "--watchlist", "w"]).sink_min_repeats == 3
    assert A.parse_args(["--episodes", "e", "--shards-dir", "s", "--watchlist", "w"]).dust_usd == 0.01
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in cycle_logs(tx="0xarb", block=105, tx_idx=2):
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [dict(ep(open_b=100, close_b=110), episode_id="e1")], "window_end_block": 110, "flags": []}))
    tm = tmp_path / "tm.jsonl.gz"
    with _gz.open(tm, "wt") as f:
        f.write(_json.dumps({"hash": "0xarb", "from": FROM_, "to": TO_, "transfers": [tr(X, PA, "0x" + "5c" * 20, 500_000)]}) + "\n")
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--txmeta", str(tm), "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["episodes"][0]["incumbent_validation"] == "UNCONFIRMED"
    assert r["summary"]["sink_entity_evidence"]["downgraded_no_entity_evidence"] == 1
    assert r["summary"]["sink_entity_evidence"]["per_sink"]["0x" + "5c" * 20]["txs"] == 1


def test_attribution_cli_dumps_waterfall_flags_per_incumbent(tmp_path):
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in cycle_logs(tx="0xarb", block=105, tx_idx=2):
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    HK = "0x" + "9a" * 20
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y, "hooks": HK}, PB: {"token0": X, "token1": Y}}}))
    reg = tmp_path / "reg.json"
    reg.write_text(_json.dumps({"pools": {PC: {"token0": Y, "token1": Z}}}))        # a registry pool is NOT a watchlist pool
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [], "window_end_block": 110, "flags": []}))
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--registry", str(reg), "--out", str(out)])
    i = _json.loads(out.read_text())["incumbents"][0]
    assert i["touches_hooked"] is True and i["all_legs_in_watchlist"] is True
    logs2 = [v2_swap("0xarb2", 1, PA, 1_000_000, 0, 0, 500, block=109, tx_idx=1), v2_swap("0xarb2", 2, PC, 500, 0, 0, 900, block=109, tx_idx=1)]
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in logs2:
            f.write(_json.dumps(l) + "\n")
    # PC: Y->Z not a cycle; use a PB/PC style 2-leg cycle through a registry-only pool instead
    meta = {PA: {"token0": X, "token1": Y}, PC: {"token0": X, "token1": Y}}
    wl.write_text(_json.dumps({"pools": {PA: meta[PA]}}))
    reg.write_text(_json.dumps({"pools": {PC: meta[PC]}}))
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in [v2_swap("0xarb3", 1, PA, 1_000_000, 0, 0, 500, block=109, tx_idx=1), v3_swap("0xarb3", 2, PC, -1_500_000, 500, block=109, tx_idx=1)]:
            f.write(_json.dumps(l) + "\n")
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--registry", str(reg), "--out", str(out)])
    j = _json.loads(out.read_text())["incumbents"][0]
    assert j["all_legs_in_watchlist"] is False and j["touches_hooked"] is False


def test_entity_evidence_counts_distinct_txs_not_duplicate_records():
    incs = []
    for k in range(2):
        i, r_ = real28(tx=f"0xd{k}", frm=f"0x{k:040x}")
        i.validation = A.validate_incumbent(i, r_, pool_addrs={POOL_C612})
        incs.append(i)
    dup, r_ = real28(tx="0xd0", frm=f"0x{0:040x}")                       # the SAME tx seen twice (e.g. duplicated shard logs)
    dup.validation = A.validate_incumbent(dup, r_, pool_addrs={POOL_C612})
    ev = A.apply_sink_entity_evidence(incs + [dup], 3)
    assert ev["per_sink"][SINK28]["txs"] == 2 and ev["downgraded_no_entity_evidence"] == 3


def test_validate_default_dust_is_one_cent_not_one_dollar():
    d, p = {X: 6}, {X: 1.0}
    v = A.validate_incumbent(vinc(raw=30_000), vrec([tr(X, PA, FROM_, 950_000)]), d, p)          # default dust: $0.01 -> 10_000 raw floor
    assert v["status"] == "MAGNITUDE_MISMATCH"


# ---------------- r3o: missing legs split ----------------
def test_missing_legs_split_by_reason_kind_venue_hooked_and_tx_swap_count():
    HK = "0x" + "9a" * 20
    V4_HOOKED = "0x" + "66" * 32
    V4_NOMETA = "0x" + "55" * 32
    PV2 = "0x" + "e2" * 20
    meta = {PA: {"token0": X, "token1": Y, "venue": "uniswap_v2"}, PV2: {"token0": X, "token1": Y, "venue": "uniswap_v2"},
            V4_HOOKED: {"token0": X, "token1": Y, "venue": "uniswap_v4", "hooks": HK}}
    short = "0x" + "00" * 100
    logs = [
        v2_swap("0xA", 1, PA, 1_000_000, 0, 0, 500),                                     # tx A: decodable V2 leg + V3 leg w/o meta (dropped_no_meta, kind V3)
        v3_swap("0xA", 2, "0x" + "77" * 20, -1_500_000, 500),
        {"topics": [A.TOPIC_V4_SWAP, V4_NOMETA, topic_addr(SENDER)], "data": "0x" + "00" * 192, "transactionHash": "0xb", "blockNumber": "0x1",
         "logIndex": "0x1"},                                                             # tx B: single V4 leg, no meta -> hooked unknown
        v2_swap("0xC", 1, PA, 5, 0, 0, 3), v2_swap("0xC", 2, PA, 7, 0, 0, 2),             # tx C: 2 decodable legs + a hooked V4 leg with short data
        {"topics": [A.TOPIC_V4_SWAP, V4_HOOKED, topic_addr(SENDER)], "data": short, "transactionHash": "0xc", "blockNumber": "0x1", "logIndex": "0x9"},
        v2_swap("0xD", 1, PV2, 0, 0, 0, 0),                                              # tx D: meta present but zero amounts -> dropped_other, V2, not hooked
    ]
    st = {}
    extract_incumbent_arbitrages(logs, meta, stats=st)
    ml = st["missing_legs"]
    assert ml["total"] == 4 and ml["by_reason"] == {"dropped_no_meta": 2, "dropped_other": 2}
    assert ml["by_kind"] == {"V3": 1, "V4": 2, "V2": 1}
    assert ml["by_venue_class"] == {"unknown(meta_missing)": 2, "v4-hooked": 1, "v2": 1}
    assert ml["by_hooked"] == {"false": 2, "unknown": 1, "true": 1}                      # V3 w/o meta: false; V4 w/o meta: unknown
    assert ml["by_tx_swap_count"] == {"2": 1, "1": 2, "3": 1}                            # A: 2 swaps; B: 1; D: 1; C: 3 (2 ok + the dropped V4)
    assert ml["cross_reason_hooked"] == {"dropped_no_meta|hooked=false": 1, "dropped_no_meta|hooked=unknown": 1,
                                         "dropped_other|hooked=true": 1, "dropped_other|hooked=false": 1}
    assert ml["cross_reason_legs"]["dropped_other|legs=3"] == 1 and ml["cross_reason_venue"]["dropped_other|v4-hooked"] == 1
    assert ml["dropped_tx_with_missing_leg_count"] == 4 and ml["dropped_tx_with_missing_leg_and_ge2_swaps"] == 2     # A and C
    cs = A.coverage_summary(st, 0.9)
    assert cs["coverage"]["missing_legs"]["total"] == 4


def test_missing_legs_empty_and_cli_exports_split(tmp_path):
    st = {}
    extract_incumbent_arbitrages([], {}, stats=st)
    assert st["missing_legs"]["total"] == 0 and st["missing_legs"]["dropped_tx_with_missing_leg_count"] == 0
    shards = tmp_path / "s"
    shards.mkdir()
    with _gz.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for l in cycle_logs(tx="0xarb", block=105, tx_idx=2) + [v3_swap("0xarb", 3, "0x" + "88" * 20, -5, 3, block=105)]:
            f.write(_json.dumps(l) + "\n")
    wl = tmp_path / "wl.json"
    wl.write_text(_json.dumps({"pools": {PA: {"token0": X, "token1": Y}, PB: {"token0": X, "token1": Y}}}))
    epf = tmp_path / "ep.json"
    epf.write_text(_json.dumps({"episodes": [], "flags": []}))
    out = tmp_path / "o.json"
    A.main(["--episodes", str(epf), "--shards-dir", str(shards), "--watchlist", str(wl), "--out", str(out)])
    r = _json.loads(out.read_text())
    assert r["summary"]["coverage"]["missing_legs"]["by_tx_swap_count"] == {"3": 1}
    assert r["incumbents"] == [] or r["incumbents"][0]["meta_sources"] == ["watchlist", "watchlist"]
