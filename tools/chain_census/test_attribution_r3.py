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
