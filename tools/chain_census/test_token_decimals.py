"""Offline tests: the mock chain decodes aggregate3 calldata with test_gate's independent parser and answers with
independently hand-encoded return data."""
import json

import pytest

from tools.chain_census import token_decimals as TD
from tools.chain_census.test_gate import enc_results, parse_agg3, w

MC = "0xca11bde05977b3631167028862be2a173976ca11"


def tok(i):
    return "0x" + f"{i:040x}"


class Node:
    def __init__(self, returns, head=777, code="0x6080"):
        self.returns, self.head, self.code = returns, head, code
        self.calls, self.blocks, self.sizes = [], [], []

    def call(self, method, params):
        self.calls.append(method)
        if method == "eth_blockNumber":
            return {"result": hex(self.head)}
        if method == "eth_getCode":
            return {"result": self.code}
        tx, blk = params
        self.blocks.append(blk)
        subs = parse_agg3(tx["data"])
        self.sizes.append(len(subs))
        out = []
        for target, allow, cd in subs:
            assert allow == 1 and cd.hex() == "313ce567" and tx["to"].lower() == MC
            r = self.returns.get(target)
            out.append((r is not None, r if r is not None else b"\x08\xc3\x79\xa0"))   # revert data on failure
        return {"result": enc_results(out)}


def test_selector_is_decimals():
    assert TD.SEL_DECIMALS == "0x313ce567"


def test_reads_6_and_18_decimals_and_omits_failures():
    ret = {tok(1): w(18), tok(2): w(6), tok(3): b"",                 # empty return -> failed
           tok(4): w(256), tok(5): w(255)}                            # 256 undecodable; 255 is the max accepted
    n = Node(ret, head=777)                                           # tok(6) reverts
    out = TD.read_decimals(n, [tok(i) for i in range(1, 7)])
    meta = out.pop("_meta")
    assert out == {tok(1): 18, tok(2): 6, tok(5): 255}
    assert meta["block"] == 777 and (meta["tokens_total"], meta["ok"], meta["failed"]) == (6, 3, 3)
    reasons = {f["token"]: f["reason"] for f in meta["failed_tokens"]}
    assert reasons == {tok(3): "EMPTY_RETURN", tok(4): "UNDECODABLE:256", tok(6): "CALL_FAILED"}
    assert set(n.blocks) == {hex(777)}                                # all reads pinned at one block


def test_batches_of_at_most_200_and_pinned_block_override():
    toks = [tok(i) for i in range(1, 451)]
    n = Node({t: w(18) for t in toks}, head=999)
    out = TD.read_decimals(n, toks, block=500)
    assert n.sizes == [200, 200, 50] and set(n.blocks) == {hex(500)}
    assert out["_meta"]["block"] == 500 and out["_meta"]["ok"] == 450 and "eth_blockNumber" not in n.calls


def test_batch_rpc_error_marks_all_failed_not_zero():
    class Boom(Node):
        def call(self, method, params):
            if method == "eth_call":
                raise RuntimeError("down")
            return super().call(method, params)
    out = TD.read_decimals(Boom({}), [tok(1), tok(2)], block=5)
    assert list(out) == ["_meta"] and out["_meta"]["failed"] == 2
    assert out["_meta"]["failed_tokens"][0]["reason"].startswith("BATCH_ERROR")


def test_multicall_missing_raises():
    with pytest.raises(RuntimeError):
        TD.read_decimals(Node({}, code="0x"), [tok(1)], block=5)


def test_tokens_from_watchlist_dedupes_lowercases_and_skips_junk(tmp_path):
    p = tmp_path / "wl.json"
    p.write_text(json.dumps({"pools": {"a": {"token0": tok(2).upper().replace("0X", "0x"), "token1": tok(1)},
                                       "b": {"token0": tok(1), "token1": "junk"}, "c": "x"}}))
    assert TD.tokens_from_watchlist(p) == [tok(1), tok(2)]


def test_output_loads_into_attribution_load_decimals(tmp_path):
    from tools.chain_census.attribution import load_decimals
    n = Node({tok(1): w(6), tok(2): w(18)})
    out = TD.read_decimals(n, [tok(1), tok(2), tok(3)], block=9)
    p = tmp_path / "d.json"
    p.write_text(json.dumps(out))
    assert load_decimals(p) == {tok(1): 6, tok(2): 18}             # _meta ignored, failed token absent (usd stays null)


def test_cli_parse_and_main(tmp_path, monkeypatch):
    from tools.chain_census import collect as C
    wl = tmp_path / "wl.json"
    wl.write_text(json.dumps({"pools": {"p": {"token0": tok(1), "token1": tok(2)}}}))
    node = Node({tok(1): w(6), tok(2): w(18)})
    monkeypatch.setattr(C, "HttpRpcClient", lambda url, rl=None, **k: node)
    out = tmp_path / "o.json"
    assert TD.main(["--watchlist", str(wl), "--out", str(out), "--max-rps", "1000"]) == 0
    j = json.loads(out.read_text())
    assert j[tok(1)] == 6 and j[tok(2)] == 18 and j["_meta"]["block"] == 777
