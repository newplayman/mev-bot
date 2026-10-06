import pytest

from tools.chain_census.hook_census import (HOOK_BITS, DYNAMIC_FEE_FLAG, classify, push4_selectors,
                                             selector, trim5, calculate_hook_delta, bytecode_probe, reconcile_receipt, validate_rpc_method, debug_trace_result, debug_trace_probe)


@pytest.mark.parametrize("i,name", list(enumerate(HOOK_BITS)))
def test_each_permission_bit(i, name):
    address = "0x" + (1 << (13-i)).to_bytes(20, "big").hex()
    from tools.chain_census.hook_census import classify
    tags, _ = classify(address, 0, set(), [])
    if "returns_delta" in name: assert "RETURN_DELTA" in tags
    if name in {"before_swap", "after_swap"}: assert "LIQUIDITY_ONLY" not in tags


def test_dynamic_fee_flag_and_primary_priority():
    assert DYNAMIC_FEE_FLAG == int("800000", 16)
    addr = "0x" + ((1 << 13) | (1 << 7) | (1 << 3) | (1 << 2)).to_bytes(20, "big").hex()
    tags, primary = classify(addr, DYNAMIC_FEE_FLAG, {"limit_order"}, ["HOOK_REVERT"])
    assert primary == "DYNAMIC_FEE" and {"RETURN_DELTA", "SWAP_GATED", "LIMIT_ORDER"} <= set(tags)


def test_push4_scanner_skips_push_data():
    sig = selector("observe(uint32[])").hex()
    assert sig in push4_selectors("0x63" + sig + "00")
    payload = "63" + sig + "00" * 27
    assert sig not in push4_selectors("0x7f" + payload + "00")


def test_trim_top_five_and_concentration():
    rows = [{"usd":float(x),"entity":str(i)} for i,x in enumerate((10,9,8,7,6,5,4))]
    r = trim5(rows)
    assert r["usd"] == 49 and r["usd_ex_top5"] == 9 and r["count_ex_top5"] == 2
    assert r["top1_entity_share"] == pytest.approx(10/49)


def test_hook_delta_single_leg():
    r = calculate_hook_delta([{"currency0":"a","currency1":"b","amount0":-5,"amount1":5}],
                             [{"token":"a","amount":-5},{"token":"b","amount":5}])
    assert r["status"] == "DECOMPOSED" and r["hook_delta_by_token"] == {"a":0,"b":0}


def test_hook_delta_two_legs_and_ambiguous_same_currency():
    r = calculate_hook_delta([{"currency0":"a","currency1":"b","amount0":-5,"amount1":5},
                              {"currency0":"b","currency1":"c","amount0":-5,"amount1":5}],
                             [{"token":"a","amount":-5},{"token":"b","amount":0},{"token":"c","amount":5}])
    assert r["hook_delta_by_token"]["b"] == 0
    a = calculate_hook_delta([{"currency0":"a","currency1":"b","amount0":-5,"amount1":5},
                              {"currency0":"a","currency1":"c","amount0":-2,"amount1":2}], [])
    assert a["status"] == "AMBIGUOUS"


def test_rpc_write_method_denied_before_call(tmp_path):
    with pytest.raises(ValueError, match="denied"):
        validate_rpc_method("eth_sendRawTransaction")


def test_debug_trace_degradation_is_explicit():
    from tools.chain_census.hook_census import parse_args
    a = parse_args(["--registry","r","--attribution","a","--trace-sample","3","--out","o"])
    assert a.trace_sample == 3
    assert debug_trace_result(a.trace_sample)["status"] == "DEBUG_UNAVAILABLE"
    r = debug_trace_probe("mock", ["tx"], 1, call=lambda *_: (_ for _ in ()).throw(RuntimeError("method unavailable")))
    assert r["status"] == "DEBUG_UNAVAILABLE" and r["sampled"] == 0
    with pytest.raises(ValueError, match="max-rps"):
        debug_trace_probe("mock", [], 1, max_rps=3)


def test_reconcile_pm_transfer_signed_hand_calculation():
    r = reconcile_receipt([{"currency0":"a","currency1":"b","amount0":-8,"amount1":8}],
                          [{"address":"a","from":"user","to":"manager","value":"9"},
                           {"address":"b","from":"manager","to":"user","value":"8"}],"manager")
    assert r["hook_delta_by_token"] == {"a":-1,"b":0}


def test_primary_priority_return_delta_precedes_other_tags():
    tags, primary = classify("0x" + ((1 << 3) | (1 << 7)).to_bytes(20,"big").hex(), 0, set(), ["HOOK_REVERT"])
    assert primary == "RETURN_DELTA" and "SWAP_GATED" in tags
