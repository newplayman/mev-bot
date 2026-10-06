"""Offline tests for gate.py.  The mock chain parses aggregate3 calldata and builds the ABI return
with its OWN independent encoder/decoder (not the production codecs)."""
import gzip
import json

import pytest
from Crypto.Hash import keccak

from tools.chain_census import gate

MC = "0xca11bde05977b3631167028862be2a173976ca11"
SEL_RES = "0902f1ac"      # getReserves()
SEL_S0 = "3850c7bd"       # slot0()
SEL_LQ = "1a686502"       # liquidity()
SEL_GS = "e76c01e4"       # globalState()
SEL_XS = "1e2eaeaf"       # extsload(bytes32)
SEL_AGG3 = "82ad56cb"
SEL_TB = "5339c296"       # tickBitmap(int16)
SEL_TK = "f30dba93"       # ticks(int24)


def w(n):
    return (n % (1 << 256)).to_bytes(32, "big")


def addr(i):
    return "0x" + f"{i:040x}"


def kec(b):
    k = keccak.new(digest_bits=256)
    k.update(b)
    return k.digest()


def parse_agg3(calldata_hex):
    d = bytes.fromhex(calldata_hex[2:])
    assert d[:4].hex() == SEL_AGG3
    body = d[4:]
    arr = int.from_bytes(body[0:32], "big")
    n = int.from_bytes(body[arr:arr + 32], "big")
    base = arr + 32
    out = []
    for i in range(n):
        off = int.from_bytes(body[base + 32 * i:base + 32 * i + 32], "big")
        t = base + off
        target = "0x" + body[t + 12:t + 32].hex()
        allow = int.from_bytes(body[t + 32:t + 64], "big")
        doff = int.from_bytes(body[t + 64:t + 96], "big")
        ln = int.from_bytes(body[t + doff:t + doff + 32], "big")
        out.append((target, allow, body[t + doff + 32:t + doff + 32 + ln]))
    return out


def enc_results(results):
    """results: list of (success, bytes) -> ABI of Result[]"""
    elems = []
    for ok, data in results:
        pad = data + b"\x00" * (-len(data) % 32)
        elems.append(w(1 if ok else 0) + w(0x40) + w(len(data)) + pad)
    offs, cur = [], 32 * len(elems)
    for e in elems:
        offs.append(cur)
        cur += len(e)
    arr = w(len(elems)) + b"".join(w(o) for o in offs) + b"".join(elems)
    return "0x" + (w(0x20) + arr).hex()


class Chain:
    """state[block][(target, calldata_hex_no0x)] = bytes ; missing key -> sub-call reverts."""

    def __init__(self, head, state, mc_code="0x6080"):
        self.head, self.state, self.mc_code = head, state, mc_code
        self.eth_call_blocks = []
        self.batch_sizes = []
        self.methods = []

    def call(self, method, params):
        self.methods.append(method)
        if method == "eth_blockNumber":
            return {"result": hex(self.head)}
        if method == "eth_getCode":
            return {"result": self.mc_code}
        assert method == "eth_call"
        tx, blk = params
        self.eth_call_blocks.append(blk)
        b = int(blk, 16)
        if b < self.head - 128:
            raise RuntimeError("historical state not available")
        assert tx["to"].lower() == MC
        calls = parse_agg3(tx["data"])
        self.batch_sizes.append(len(calls))
        assert all(c[1] == 1 for c in calls), "allowFailure must be true"
        res = []
        for target, _, cd in calls:
            v = self.state.get(b, {}).get((target.lower(), cd.hex()))
            res.append((v is not None, v if v is not None else b"\x12\x34"))
        return {"result": enc_results(res)}


def write_fs(tmp_path, L, pools, **extra):
    p = tmp_path / "final_state.json.gz"
    with gzip.open(p, "wt") as f:
        json.dump({"last_applied_block": L, "pools": pools, **extra}, f)
    return p


def v2pool(r0, r1, factory="0xfac0"):
    return {"venue": "v2", "is_v4": False, "factory": factory, "reserve0": str(r0), "reserve1": str(r1)}


def v2state(a, r0, r1):
    return {(a, SEL_RES): w(r0) + w(r1) + w(0)}


def test_no_final_state_is_not_run(tmp_path):
    out = tmp_path / "g.json"
    res = gate.run_gate(tmp_path / "missing.json.gz", Chain(1000, {}), out)
    assert res["status"] == "GATE_NOT_RUN"
    assert all(res["venues"][v]["status"] == "STATE_UNVERIFIED" for v in ("v2", "v3", "v4"))
    assert json.loads(out.read_text())["status"] == "GATE_NOT_RUN"


def test_read_failure_stays_in_denominator(tmp_path):
    L = 950
    pools = {addr(i): v2pool(100 + i, 200 + i) for i in (1, 2, 3)}
    st = {}
    st.update(v2state(addr(1), 101, 201))
    st.update(v2state(addr(2), 102, 202))   # addr(3) missing -> reverts
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    v2 = res["venues"]["v2"]
    assert (v2["verified"], v2["total"]) == (2, 3)
    assert v2["status"] == "STATE_UNVERIFIED"
    assert res["fail_reasons"] == {"ERROR": 1}


def test_allow_failure_subcall_not_decoded_as_zero(tmp_path):
    L = 950
    pools = {addr(1): v2pool(0, 0)}   # engine says 0/0; failing sub-call must NOT match
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: {}}), None)
    assert res["venues"]["v2"]["verified"] == 0
    assert res["failure_samples"][0]["verdict"] == "ERROR"


def test_refuses_when_too_old_and_boundary_ok(tmp_path):
    pools = {addr(1): v2pool(5, 6)}
    ch = Chain(1000, {})
    out = tmp_path / "g.json"
    with pytest.raises(gate.GateRefused):
        gate.run_gate(write_fs(tmp_path, 899, pools), ch, out)   # 899 < 1000-100
    assert "eth_call" not in ch.methods
    assert json.loads(out.read_text())["status"] == "REFUSED"
    L = 900   # == head-100 : allowed
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: v2state(addr(1), 5, 6)}), None)
    assert res["venues"]["v2"]["verified"] == 1


def test_all_reads_pinned_to_L_not_head(tmp_path):
    L, head = 950, 1000
    pools = {addr(1): v2pool(5, 6)}
    # state at head differs from state at L; only L-pinned reads can verify
    ch = Chain(head, {L: v2state(addr(1), 5, 6), head: v2state(addr(1), 7, 8)})
    res = gate.run_gate(write_fs(tmp_path, L, pools), ch, None)
    assert res["venues"]["v2"]["verified"] == 1
    assert set(ch.eth_call_blocks) == {hex(950)}
    assert res["read_blocks"] == [hex(950)]
    assert res["rpc_calls"] == len(ch.methods)


def test_old_block_read_returns_historical_unavailable(tmp_path):
    # L=950, head=1200 would be refused; verify the mock/gate path on historical errors: head-128 rule
    L, head = 950, 1050
    pools = {addr(1): v2pool(5, 6)}
    ch = Chain(head, {L: v2state(addr(1), 5, 6)})
    res = gate.run_gate(write_fs(tmp_path, L, pools), ch, None)
    assert res["venues"]["v2"]["verified"] == 1  # 950 >= 1050-128: readable
    ch2 = Chain(1100, {L: v2state(addr(1), 5, 6)})  # head-L=150 -> refused before any state read
    with pytest.raises(gate.GateRefused):
        gate.run_gate(write_fs(tmp_path, L, pools), ch2, None)


@pytest.mark.parametrize("n_ok,expected", [(100, "VERIFIED"), (99, "VERIFIED"), (98, "STATE_UNVERIFIED"),
                                           (90, "STATE_UNVERIFIED")])
def test_rate_threshold(tmp_path, n_ok, expected):
    L = 950
    pools = {addr(i): v2pool(10 + i, 20 + i) for i in range(1, 101)}
    st = {}
    for i in range(1, 101):
        st.update(v2state(addr(i), 10 + i + (0 if i <= n_ok else 1), 20 + i))
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    assert res["venues"]["v2"]["verified"] == n_ok
    assert res["venues"]["v2"]["status"] == expected


def test_batches_at_most_200_subcalls(tmp_path):
    L = 950
    n = 450
    pools = {addr(i): v2pool(1, 2) for i in range(1, n + 1)}
    st = {}
    for i in range(1, n + 1):
        st.update(v2state(addr(i), 1, 2))
    ch = Chain(1000, {L: st})
    res = gate.run_gate(write_fs(tmp_path, L, pools), ch, None)
    assert sorted(ch.batch_sizes) == [50, 200, 200]
    assert res["venues"]["v2"]["verified"] == 450


def test_v3_slot0_and_algebra_fallback_and_unsupported(tmp_path):
    L = 950
    a, b, c = addr(1), addr(2), addr(3)
    pools = {x: {"venue": "v3", "factory": "0xf", "sqrt_price_x96": "79228162514264337593543950336",
                 "tick": -7, "liquidity": "5000", "tick_sample": [], "bitmap_sample": {"0": "0"}} for x in (a, b, c)}
    s0 = w(1 << 96) + w(-7) + w(0) * 5
    st = {(a, SEL_S0): s0, (a, SEL_LQ): w(5000),
          (b, SEL_GS): s0, (b, SEL_LQ): w(5000),      # b: slot0 fails, globalState ok
          (c, SEL_LQ): w(5000)}                       # c: both fail
    for x in (a, b, c):
        st[(x, SEL_TB + w(0).hex())] = w(0)
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    assert res["venues"]["v3"]["verified"] == 2
    assert res["fail_reasons"] == {"UNSUPPORTED_ABI": 1}


def test_v4_extsload_and_mismatch(tmp_path):
    L = 950
    pm = gate.V4_POOL_MANAGER
    pid1, pid2 = "0x" + "11" * 32, "0x" + "22" * 32
    def slots(pid):
        base = int.from_bytes(kec(bytes.fromhex(pid[2:]) + w(6)), "big")   # mapping slot 6
        return w(base), w(base + 3)
    sqrt, tick, fee = 12345678901234567890, -5, 3000
    packed = sqrt | ((tick & 0xFFFFFF) << 160) | (fee << 208)
    st = {}
    for pid, liq in ((pid1, 777), (pid2, 888)):
        s0, lq = slots(pid)
        st[(pm, SEL_XS + s0.hex())] = w(packed)
        st[(pm, SEL_XS + lq.hex())] = w(liq)
    pools = {
        pid1: {"venue": "v4", "is_v4": True, "factory": None, "sqrt_price_x96": str(sqrt), "tick": -5, "liquidity": "777",
               "tick_sample": [], "bitmap_sample": {"0": "0"}},
        pid2: {"venue": "v4", "is_v4": True, "factory": None, "sqrt_price_x96": str(sqrt), "tick": -4, "liquidity": "888",
               "tick_sample": [], "bitmap_sample": {"0": "0"}},
    }
    for pid in (pid1, pid2):
        base = int.from_bytes(kec(bytes.fromhex(pid[2:]) + w(6)), "big")
        st[(pm, SEL_XS + kec(w(0) + w(base + 5)).hex())] = w(0)
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    assert res["venues"]["v4"]["verified"] == 1
    s = res["failure_samples"][0]
    assert s["pool"] == pid2 and s["verdict"] == "MISMATCH"
    assert s["first_diff"] == {"field": "tick", "engine": -4, "chain": -5}


def test_flags_and_snapshot_counts_and_unknown_fields(tmp_path):
    L = 950
    pools = {addr(1): dict(v2pool(5, 6), reserve_from_snapshot=True, update_count=3, weird_new_field=1),
             addr(2): dict(v2pool(5, 6), reserve_from_snapshot=False)}
    st = v2state(addr(1), 5, 7)
    st.update(v2state(addr(2), 5, 6))
    fs = write_fs(tmp_path, L, pools, stop_reason="error", last_block_complete=True, extra_top=1)
    res = gate.run_gate(fs, Chain(1000, {L: st}), None)
    assert res["status"] == "ENGINE_STOPPED_ON_ERROR"
    assert res["reserve_from_snapshot_by_verdict"] == {"true": {"MISMATCH": 1}, "false": {"VERIFIED": 1}}
    assert res["failure_samples"][0]["update_count"] == 3


def test_multicall_not_deployed_refuses(tmp_path):
    pools = {addr(1): v2pool(5, 6)}
    with pytest.raises(gate.GateRefused):
        gate.run_gate(write_fs(tmp_path, 950, pools), Chain(1000, {}, mc_code="0x"), None)


def test_partial_block_touched_pools_unverified_but_in_denominator(tmp_path):
    L = 950
    a, b, c = addr(1), addr(2), addr(3)
    pools = {a: v2pool(5, 6), b: dict(v2pool(5, 6), touched_in_partial_block=True), c: v2pool(5, 6)}
    st = {}
    for x in (a, b, c):                    # chain state equals engine state for ALL, incl. b: still must not verify b
        st.update(v2state(x, 5, 6))
    fs = write_fs(tmp_path, L, pools, last_block_complete=False, partial_block_touched_pools=[c.upper()])
    ch = Chain(1000, {L: st})
    res = gate.run_gate(fs, ch, None)
    v2 = res["venues"]["v2"]
    assert (v2["verified"], v2["total"]) == (1, 3)                    # only a verified; b and c in denominator
    assert res["fail_reasons"] == {"PARTIAL_BLOCK_TOUCHED": 2}
    assert res["partial_block_touched_count"] == 2
    assert sorted(s["pool"] for s in res["failure_samples"]) == [b, c]
    assert "LAST_BLOCK_INCOMPLETE" in res["flags"]
    assert ch.batch_sizes == [1]                                       # partial pools are not even read


# ---------------- tick-table sample check ----------------
V3P = addr(0x31)
V4PM = gate.V4_POOL_MANAGER
V4ID = "0x" + "44" * 32
SQRT = 1 << 96


def v3_pool(ticks, words, **k):
    d = {"venue": "v3", "factory": "0xf", "sqrt_price_x96": str(SQRT), "tick": -7, "liquidity": "5000",
         "tick_sample": [{"tick": t, "liquidity_net": str(n)} for t, n in ticks],
         "bitmap_sample": {str(a): str(b) for a, b in words}}
    d.update(k)
    return d


def v3_chain(pool, ticks, words, liq=5000, sqrt=SQRT, tick=-7):
    st = {(pool, SEL_S0): w(sqrt) + w(tick) + w(0) * 5, (pool, SEL_LQ): w(liq)}
    for t, net in ticks:       # ticks(int24): liquidityGross, liquidityNet(int128, sign-extended in ABI return), ...
        st[(pool, SEL_TK + w(t).hex())] = w(abs(net) + 1) + w(net) + w(0) * 4
    for wd, val in words:
        st[(pool, SEL_TB + w(wd).hex())] = w(val)
    return st


def run_v3(tmp_path, pool_dict, st, head=1000, L=950):
    ch = Chain(head, {L: st})
    return gate.run_gate(write_fs(tmp_path, L, {V3P: pool_dict}), ch, None), ch


def test_v3_ticks_and_bitmap_verified_with_negative_net_and_ticks(tmp_path):
    ticks = [(-60, -5000), (-120, 123456789), (60, -1)]       # negative ticks and negative liquidityNet
    words = [(-1, (1 << 255) | 1), (0, 2**200 + 5)]
    res, ch = run_v3(tmp_path, v3_pool(ticks, words), v3_chain(V3P, ticks, words))
    assert res["venues"]["v3"]["verified"] == 1
    tc = res["tick_check"]
    assert (tc["pools_checked"], tc["ticks_checked"], tc["words_checked"], tc["extra_rpc_calls"]) == (1, 3, 2, 1)
    assert tc["verdict_counts"] == {"VERIFIED": 1}
    assert res["verified_bitmap_words"] == {V3P: [-1, 0]}
    assert set(ch.eth_call_blocks) == {hex(950)}


def test_v3_tick_net_mismatch_reports_first_diff(tmp_path):
    ticks = [(-60, -5000), (60, 700)]
    words = [(0, 9)]
    st = v3_chain(V3P, [(-60, -5000), (60, -700)], words)       # sign differs on tick 60
    res, _ = run_v3(tmp_path, v3_pool(ticks, words), st)
    assert res["venues"]["v3"]["verified"] == 0
    s = res["failure_samples"][0]
    assert s["verdict"] == "TICK_NET_MISMATCH" and s["first_diff"] == {"tick": 60, "engine": 700, "chain": -700}


def test_v3_bitmap_mismatch_and_matched_words_listed(tmp_path):
    ticks = [(-60, -5)]
    words = [(-1, 8), (0, 9)]
    st = v3_chain(V3P, ticks, [(-1, 8), (0, 10)])               # word 0 differs
    res, _ = run_v3(tmp_path, v3_pool(ticks, words), st)
    s = res["failure_samples"][0]
    assert s["verdict"] == "BITMAP_MISMATCH" and s["first_diff"] == {"word": 0, "engine": 9, "chain": 10}
    assert res["verified_bitmap_words"][V3P] == [-1]


def test_no_tick_sample_is_unverified_but_in_denominator(tmp_path):
    p = v3_pool([], [])
    del p["tick_sample"]
    res, ch = run_v3(tmp_path, p, v3_chain(V3P, [], []))
    assert (res["venues"]["v3"]["verified"], res["venues"]["v3"]["total"]) == (0, 1)
    assert res["fail_reasons"] == {"NO_TICK_SAMPLE": 1}
    assert res["tick_check"]["pools_checked"] == 0


def test_tick_read_failure_is_error_not_verified(tmp_path):
    ticks = [(-60, -5)]
    st = v3_chain(V3P, [], [(0, 1)])                            # ticks() call reverts
    res, _ = run_v3(tmp_path, v3_pool(ticks, [(0, 1)]), st)
    assert res["fail_reasons"] == {"ERROR": 1}


def test_price_mismatch_pool_not_tick_read(tmp_path):
    ticks = [(-60, -5)]
    st = v3_chain(V3P, ticks, [(0, 1)], liq=4999)
    res, ch = run_v3(tmp_path, v3_pool(ticks, [(0, 1)]), st)
    assert res["fail_reasons"] == {"MISMATCH": 1} and res["tick_check"]["extra_rpc_calls"] == 0


def v4_chain(ticks, words, liq=777, tick=-5):
    base = int.from_bytes(kec(bytes.fromhex(V4ID[2:]) + w(6)), "big")
    packed = SQRT | ((tick & 0xFFFFFF) << 160)
    st = {(V4PM, SEL_XS + w(base).hex()): w(packed), (V4PM, SEL_XS + w(base + 3).hex()): w(liq)}
    for t, net in ticks:       # TickInfo slot: low 128 = liquidityGross, high 128 = liquidityNet (two's complement)
        slot = kec(w(t) + w(base + 4))
        st[(V4PM, SEL_XS + slot.hex())] = w(((net % (1 << 128)) << 128) | (abs(net) + 1))
    for wd, val in words:
        st[(V4PM, SEL_XS + kec(w(wd) + w(base + 5)).hex())] = w(val)
    return st


def v4_pool(ticks, words):
    return {"venue": "v4", "is_v4": True, "factory": None, "sqrt_price_x96": str(SQRT), "tick": -5, "liquidity": "777",
            "tick_sample": [{"tick": t, "liquidity_net": str(n)} for t, n in ticks],
            "bitmap_sample": {str(a): str(b) for a, b in words}}


def test_v4_ticks_and_bitmap_via_extsload(tmp_path):
    ticks = [(-90, -42), (180, 31337)]
    words = [(-1, 3), (0, 1 << 100), (1, 0)]
    ok = gate.run_gate(write_fs(tmp_path, 950, {V4ID: v4_pool(ticks, words)}), Chain(1000, {950: v4_chain(ticks, words)}), None)
    assert ok["venues"]["v4"]["verified"] == 1 and ok["tick_check"]["extra_rpc_calls"] == 1
    assert ok["verified_bitmap_words"][V4ID] == [-1, 0, 1]
    bad = gate.run_gate(write_fs(tmp_path, 950, {V4ID: v4_pool(ticks, words)}),
                        Chain(1000, {950: v4_chain([(-90, 42), (180, 31337)], words)}), None)
    assert bad["failure_samples"][0]["first_diff"] == {"tick": -90, "engine": -42, "chain": 42}
    badw = gate.run_gate(write_fs(tmp_path, 950, {V4ID: v4_pool(ticks, words)}),
                         Chain(1000, {950: v4_chain(ticks, [(-1, 3), (0, 1 << 101), (1, 0)])}), None)
    assert badw["failure_samples"][0]["verdict"] == "BITMAP_MISMATCH" and badw["failure_samples"][0]["first_diff"]["word"] == 0


def test_words_and_ticks_outside_engine_window_not_compared(tmp_path):
    # spacing 60: word -1 covers ticks [-15360, -60], word 0 covers [0, 15300]; window = [-15360, -60]
    eng_ticks = [(-60, -5), (60, 700)]                  # tick 60 is outside the window
    eng_words = [(-1, 8), (0, 9)]                       # word 0 is outside the window (derived, incomplete)
    pool = v3_pool(eng_ticks, eng_words, tick_spacing=60, window_tick_lo=-15360, window_tick_hi=-60, bitmap_derived=True)
    st = v3_chain(V3P, [(-60, -5), (60, -999)], [(-1, 8), (0, 12345)])   # chain differs on the out-of-window items
    res, ch = run_v3(tmp_path, pool, st)
    assert res["venues"]["v3"]["verified"] == 1                              # nothing in-window differs
    tc = res["tick_check"]
    assert (tc["ticks_checked"], tc["words_checked"], tc["words_not_in_window"], tc["ticks_not_in_window"]) == (1, 1, 1, 1)
    assert tc["extra_rpc_calls"] == 1 and ch.batch_sizes[-1] == 2           # only tick -60 and word -1 were read
    assert res["verified_bitmap_words"][V3P] == [-1]                        # word 0 excluded from the verified set


def test_in_window_word_mismatch_still_detected(tmp_path):
    pool = v3_pool([(-60, -5)], [(-1, 8), (0, 9)], tick_spacing=60, window_tick_lo=-15360, window_tick_hi=15300, bitmap_derived=True)
    st = v3_chain(V3P, [(-60, -5)], [(-1, 8), (0, 10)])
    res, _ = run_v3(tmp_path, pool, st)
    assert res["failure_samples"][0]["verdict"] == "BITMAP_MISMATCH"
    assert res["tick_check"]["words_not_in_window"] == 0


def test_word_partially_inside_window_is_excluded(tmp_path):
    pool = v3_pool([], [(0, 9)], tick_spacing=60, window_tick_lo=0, window_tick_hi=15299, bitmap_derived=True)   # word 0 needs hi>=15300
    res, _ = run_v3(tmp_path, pool, v3_chain(V3P, [], [(0, 10)]))
    assert res["venues"]["v3"]["verified"] == 1 and res["verified_bitmap_words"][V3P] == []
    assert res["tick_check"]["words_not_in_window"] == 1


def test_derived_without_window_bounds_is_fail_closed_but_non_derived_compares_all(tmp_path):
    pool = v3_pool([], [(0, 9)], tick_spacing=60, bitmap_derived=True)
    res, _ = run_v3(tmp_path, pool, v3_chain(V3P, [], [(0, 9)]))
    assert res["verified_bitmap_words"][V3P] == [] and res["tick_check"]["words_not_in_window"] == 1
    pool = v3_pool([], [(0, 9)])                                             # not derived, no bounds: compare everything
    res, _ = run_v3(tmp_path, pool, v3_chain(V3P, [], [(0, 9)]))
    assert res["verified_bitmap_words"][V3P] == [0]


def test_v4_pool_manager_constant_equals_engine_constant_bytes():
    engine = bytes([0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00, 0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43,
                    0xa6, 0x43, 0xe4, 0x09, 0x51])        # rh_replay/src/replay.rs:23 (d791b7f)
    assert gate.V4_POOL_MANAGER == "0x" + engine.hex()


def test_v4_factory_field_ignored_even_when_bogus(tmp_path):
    ticks, words = [(-90, -42)], [(0, 7)]
    pool = dict(v4_pool(ticks, words), factory="0x" + "bb" * 20)      # wrong factory must not be used as PoolManager
    ok = gate.run_gate(write_fs(tmp_path, 950, {V4ID: pool}), Chain(1000, {950: v4_chain(ticks, words)}), None)
    assert ok["venues"]["v4"]["verified"] == 1
    assert list(ok["venues"]["v4"]["by_factory"]) == ["v4pm"]


def test_no_engine_state_not_in_denominator_and_counted(tmp_path):
    L = 950
    a, b, c, d = addr(1), addr(2), addr(3), addr(4)
    pools = {a: v2pool(5, 6), b: {"venue": "v2", "factory": "0xfac0", "last_applied_block": None},
             c: {"venue": "v2", "factory": "0xfac0"},                                  # no state fields at all
             d: dict(v3_pool([], [(0, 0)]), window_initialized=False)}                 # V3 with price but no window
    st = v2state(a, 5, 6)
    st.update(v3_chain(d, [], []))
    ch = Chain(1000, {L: st})
    res = gate.run_gate(write_fs(tmp_path, L, pools), ch, tmp_path / "g.json")
    v2 = res["venues"]["v2"]
    assert (v2["verified"], v2["total"], v2["no_engine_state"], v2["rate"]) == (1, 1, 2, 1.0)
    assert res["venues"]["v3"]["total"] == 0 and res["venues"]["v3"]["no_engine_state"] == 1
    assert res["no_engine_state_counts"] == {"NO_ENGINE_STATE": 2, "NO_ENGINE_STATE_NO_WINDOW": 1}
    assert ch.batch_sizes == [1]                                                       # no-state pools not read
    v = {r["pool"]: r["verdict"] for r in map(json.loads, gzip.open(tmp_path / "gate_pools.jsonl.gz", "rt"))}
    assert v == {a: "VERIFIED", b: "NO_ENGINE_STATE", c: "NO_ENGINE_STATE", d: "NO_ENGINE_STATE_NO_WINDOW"}
    assert res["pool_verdicts_file"].endswith("gate_pools.jsonl.gz")


def test_per_pool_verdict_file_has_every_pool_and_mismatch_reason(tmp_path):
    L = 950
    pools = {addr(1): v2pool(5, 6), addr(2): v2pool(5, 6), addr(3): v2pool(5, 6)}
    st = v2state(addr(1), 5, 6)
    st.update(v2state(addr(2), 5, 7))                                                  # mismatch; addr(3) read fails
    gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), tmp_path / "g.json")
    rows = {r["pool"]: r for r in map(json.loads, gzip.open(tmp_path / "gate_pools.jsonl.gz", "rt"))}
    assert {k: r["verdict"] for k, r in rows.items()} == {addr(1): "VERIFIED", addr(2): "MISMATCH", addr(3): "ERROR"}
    assert rows[addr(2)]["first_diff"] == {"field": "reserve1", "engine": 6, "chain": 7}


# --- review gaps N2b / N4 / N9 ---
def test_liquidity_alone_mismatch_fails_v3_and_v4(tmp_path):
    ticks, words = [(-60, -5)], [(0, 1)]
    st = v3_chain(V3P, ticks, words, liq=4999)                                          # only liquidity differs
    res, _ = run_v3(tmp_path, v3_pool(ticks, words), st)
    assert res["failure_samples"][0]["first_diff"] == {"field": "liquidity", "engine": 5000, "chain": 4999}
    t4, w4 = [(-90, -42)], [(0, 7)]
    res4 = gate.run_gate(write_fs(tmp_path, 950, {V4ID: v4_pool(t4, w4)}),
                         Chain(1000, {950: v4_chain(t4, w4, liq=778)}), None)
    assert res4["failure_samples"][0]["first_diff"] == {"field": "liquidity", "engine": 777, "chain": 778}


def test_whole_batch_failure_is_error_not_zero(tmp_path):
    class Boom(Chain):
        def call(self, method, params):
            if method == "eth_call":
                raise RuntimeError("rpc down")
            return super().call(method, params)
    pools = {addr(1): v2pool(0, 0)}                                                     # engine 0/0 must not "match" a failure
    res = gate.run_gate(write_fs(tmp_path, 950, pools), Boom(1000, {}), None)
    assert res["venues"]["v2"]["verified"] == 0 and res["fail_reasons"] == {"ERROR": 1}
    assert res["failure_samples"][0]["first_diff"]["error"].startswith("BATCH_ERROR")


def test_missing_engine_field_partial_state_stays_in_denominator(tmp_path):
    L = 950
    pools = {addr(1): {"venue": "v2", "factory": "0xf", "reserve0": "5"}}              # reserve1 absent but state exists
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: v2state(addr(1), 5, 6)}), None)
    assert (res["venues"]["v2"]["verified"], res["venues"]["v2"]["total"]) == (0, 1)
    assert res["fail_reasons"] == {"MISSING_ENGINE_FIELD": 1}


def test_null_last_applied_block_is_no_engine_state_even_with_fields(tmp_path):
    L = 950
    pools = {addr(1): dict(v2pool(5, 6), last_applied_block=None), addr(2): dict(v2pool(5, 6), last_applied_block=940)}
    st = v2state(addr(1), 5, 6)
    st.update(v2state(addr(2), 5, 6))
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    assert res["no_engine_state_counts"] == {"NO_ENGINE_STATE": 1}
    assert (res["venues"]["v2"]["verified"], res["venues"]["v2"]["total"]) == (1, 1)


# ---------------- benign zero-net stale bitmap bits ----------------
STALE_TICK = 219240            # compressed 3654 (spacing 60) -> word 3654>>8 == 14, bit 70
LIVE_TICK = (3584 + 3) * 60    # word 14, bit 3


def stale_pool(ticks, eng_word, **k):
    return v3_pool(ticks, [(14, eng_word)], tick_spacing=60, **k)


def test_zero_net_stale_extra_bit_is_consistent(tmp_path):
    assert (STALE_TICK // 60) >> 8 == 14 and (STALE_TICK // 60) & 255 == 70
    ticks = [(LIVE_TICK, 777), (STALE_TICK, 0)]
    pool = stale_pool(ticks, (1 << 3) | (1 << 70))
    res, _ = run_v3(tmp_path, pool, v3_chain(V3P, ticks, [(14, 1 << 3)]))
    assert res["venues"]["v3"]["verified"] == 1
    assert res["tick_check"]["zero_net_stale_ticks"] == 1
    assert res["verified_bitmap_words"][V3P] == [14]


def test_extra_bit_with_nonzero_net_or_unknown_tick_still_mismatch(tmp_path):
    nz = [(LIVE_TICK, 777), (STALE_TICK, 5)]                                    # net != 0 on the extra tick
    res, _ = run_v3(tmp_path, stale_pool(nz, (1 << 3) | (1 << 70)), v3_chain(V3P, nz, [(14, 1 << 3)]))
    assert res["failure_samples"][0]["verdict"] == "BITMAP_MISMATCH"
    assert res["failure_samples"][0]["first_diff"]["word"] == 14
    unk = [(LIVE_TICK, 777)]                                                     # extra tick absent from tick_sample
    res, _ = run_v3(tmp_path, stale_pool(unk, (1 << 3) | (1 << 70)), v3_chain(V3P, unk, [(14, 1 << 3)]))
    assert res["failure_samples"][0]["verdict"] == "BITMAP_MISMATCH"
    assert res["tick_check"]["zero_net_stale_ticks"] == 0


def test_missing_bit_stays_mismatch_even_with_stale_extra(tmp_path):
    ticks = [(LIVE_TICK, 777), (STALE_TICK, 0)]
    # engine: bits {70}; chain: bits {3}  -> engine lacks live bit 3 (chain has it) AND has stale bit 70
    res, _ = run_v3(tmp_path, stale_pool(ticks, 1 << 70), v3_chain(V3P, ticks, [(14, 1 << 3)]))
    assert res["failure_samples"][0]["verdict"] == "BITMAP_MISMATCH"


def test_word_consistency_unit_cases():
    eng = {"tick_spacing": 60, "tick_sample": [{"tick": STALE_TICK, "liquidity_net": "0"}]}
    assert gate.word_consistency(eng, 14, 1 << 70, 0) == ("zero_net_stale", 1)
    assert gate.word_consistency(eng, 14, 5, 5) == ("equal", 0)
    assert gate.word_consistency(eng, 14, 1 << 70, None)[0] == "mismatch"
    assert gate.word_consistency(dict(eng, tick_spacing=None), 14, 1 << 70, 0)[0] == "mismatch"
    assert gate.word_consistency(eng, 15, 1 << 70, 0)[0] == "mismatch"          # same bit, other word -> different tick
