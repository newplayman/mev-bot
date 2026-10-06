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
                 "tick": -7, "liquidity": "5000"} for x in (a, b, c)}
    s0 = w(1 << 96) + w(-7) + w(0) * 5
    st = {(a, SEL_S0): s0, (a, SEL_LQ): w(5000),
          (b, SEL_GS): s0, (b, SEL_LQ): w(5000),      # b: slot0 fails, globalState ok
          (c, SEL_LQ): w(5000)}                       # c: both fail
    res = gate.run_gate(write_fs(tmp_path, L, pools), Chain(1000, {L: st}), None)
    assert res["venues"]["v3"]["verified"] == 2
    assert res["fail_reasons"] == {"UNSUPPORTED_ABI": 1}


def test_v4_extsload_and_mismatch(tmp_path):
    L = 950
    pm = addr(0xAAAA)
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
        pid1: {"venue": "v4", "is_v4": True, "factory": pm, "sqrt_price_x96": str(sqrt), "tick": -5, "liquidity": "777"},
        pid2: {"venue": "v4", "is_v4": True, "factory": pm, "sqrt_price_x96": str(sqrt), "tick": -4, "liquidity": "888"},
    }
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
