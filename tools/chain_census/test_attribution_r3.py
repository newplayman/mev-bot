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
    assert inc == [] and st == {"legs_total": 4, "decoded": 2, "dropped_no_meta": 2}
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
    assert a.max_txs == 20000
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
    v = A.validate_incumbent(vinc(), vrec(ts))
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
    assert A.validate_incumbent(vinc(), vrec(small), d, p, 1.0)["status"] == "CONFIRMED"
    assert A.validate_incumbent(vinc(), vrec(big), d, p, 1.0)["status"] == "AMBIGUOUS"
    exact = [tr(X, PA, FROM_, 10_000), tr(OTHER, PA, FROM_, 1_000_000)]              # exactly the dust -> not beyond dust
    assert A.validate_incumbent(vinc(), vrec(exact), d, p, 1.0)["status"] == "CONFIRMED"
    assert A.validate_incumbent(vinc(), vrec(big), d, p, 2.0)["status"] == "CONFIRMED"      # configurable dust
    assert A.validate_incumbent(vinc(), vrec(big), {}, p, 1.0)["status"] == "AMBIGUOUS"     # decimals unknown -> ambiguous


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
    assert A.validate_incumbent(vinc(recipient=RECIP), vrec(ts))["status"] == "CONFIRMED"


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
