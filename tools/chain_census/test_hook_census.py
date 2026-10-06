import pytest

from tools.chain_census.hook_census import (HOOK_BITS, DYNAMIC_FEE_FLAG, classify, push4_selectors,
                                             selector, trim5, calculate_hook_delta, bytecode_probe, reconcile_receipt, validate_rpc_method, debug_trace_result, debug_trace_probe)


@pytest.mark.parametrize("i,name", list(enumerate(HOOK_BITS)))
def test_each_permission_bit(i, name):
    expected = [8192,4096,2048,1024,512,256,128,64,32,16,8,4,2,1][i]
    expected_name = ["before_initialize","after_initialize","before_add_liquidity","after_add_liquidity",
                     "before_remove_liquidity","after_remove_liquidity","before_swap","after_swap",
                     "before_donate","after_donate","before_swap_returns_delta","after_swap_returns_delta",
                     "after_add_liquidity_returns_delta","after_remove_liquidity_returns_delta"][i]
    assert name == expected_name
    address = "0x" + expected.to_bytes(20, "big").hex()
    assert int(address,16) == expected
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


def test_real_registry_shape_and_list_compatibility(tmp_path):
    import json
    from tools.chain_census.hook_census import load_registry
    row={"hooks":"0x0000000000000000000000000000000000002000","venue":"v4"}
    p=tmp_path/"registry.json"; p.write_text(json.dumps({"pools":{"0xpool":row}}))
    assert load_registry(p)["0xpool"]["pool_id"] == "0xpool"
    p.write_text(json.dumps([{"pool_id":"0xlist",**row}]))
    assert "0xlist" in load_registry(p)
    p.write_text(json.dumps({"pools":{"v2":{"pool_id":"v2","venue":"v2","hooks":row["hooks"]},
                             "v4":{"pool_id":"v4","venue":"v4","hooks":row["hooks"]}}}))
    assert list(load_registry(p)) == ["v4"]
    p.write_text(json.dumps({"pools":{"uv4":{"pool_id":"uv4","venue":"uniswap_v4","hooks":row["hooks"]},
                             "zero":{"pool_id":"zero","venue":"uniswap_v4","hooks":"0x"+"0"*40}}}))
    assert list(load_registry(p)) == ["uv4"]


def test_real_seg1_hook_join_golden():
    import json
    from pathlib import Path
    from tools.chain_census.hook_census import analyze
    fixture=Path(__file__).parent/"fixtures"/"p5_golden"/"seg1_realized_join.json"
    golden=json.loads(fixture.read_text())
    selected=golden["attribution"]
    assert len(selected)==20 and any(tx.get("venue_combo")=="v3+v4-hooked" for tx in selected)
    out=analyze(golden["registry"],[],selected,[],{})
    join=out["realized_join"]
    assert join["attribution"]["count"]==join["ranked_hooks"]["count"]==20
    assert join["difference"]["count"]==0 and join["difference"]["usd"]==pytest.approx(0)
    assert join["flag"] is None


def test_realized_join_gap_has_flag_and_reasons():
    from tools.chain_census.hook_census import analyze
    tx={"tx_hash":"gap","touches_hooked":True,"pools":["missing"],
        "validation":{"status":"CONFIRMED","confirmed_usd":10}}
    join=analyze({},[],[tx],[],{})["realized_join"]
    assert join["flag"]=="JOIN_GAP"
    assert join["difference_reasons"]["POOL_NOT_IN_REGISTRY"]=={"count":1,"usd":10.0}


def test_join_gap_reasons_cover_unpriced_no_hook_and_other():
    from tools.chain_census.hook_census import analyze
    hook="0x0000000000000000000000000000000000002000"
    registry={"h":{"hooks":hook,"venue":"v2"},"z":{"hooks":"0x"+"0"*40,"venue":"v4"}}
    attrs=[
        {"tx_hash":"unpriced","touches_hooked":True,"pools":["h"],"validation":{"status":"CONFIRMED","cycle_token_net":5}},
        {"tx_hash":"nohook","touches_hooked":True,"pools":["z"],"validation":{"status":"CONFIRMED","confirmed_usd":2}},
        {"tx_hash":"other","touches_hooked":True,"pools":["h"],"validation":{"status":"CONFIRMED","confirmed_usd":3}},
    ]
    join=analyze(registry,[],attrs,[],{})["realized_join"]
    assert join["difference_reasons"]=={
        "UNPRICED_CYCLE_TOKEN":{"count":1,"usd":0.0},"NO_HOOK":{"count":1,"usd":2.0},"OTHER":{"count":1,"usd":3.0}}


def test_join_gap_counts_missing_rows_even_when_usd_difference_is_zero():
    from tools.chain_census.hook_census import analyze
    tx={"tx_hash":"zero","touches_hooked":True,"pools":["absent"],"validation":{"status":"CONFIRMED","confirmed_usd":0}}
    join=analyze({},[],[tx],[],{})["realized_join"]
    assert join["difference"]["count"]==1 and join["flag"]=="JOIN_GAP"


def test_analyze_rechecks_hook_address_before_allocating(monkeypatch):
    import tools.chain_census.hook_census as h
    hook="0x0000000000000000000000000000000000002000"
    tx={"tx_hash":"zero-hook","touches_hooked":True,"pools":["p"],"validation":{"status":"CONFIRMED","confirmed_usd":1}}
    checks=[]
    def address(meta):
        checks.append(meta)
        return int(hook,16) if len(checks)==1 else 0
    monkeypatch.setattr(h,"_hook_address",address)
    out=h.analyze({"p":{"hooks":hook,"venue":"v4"}},[],[tx],[],{})
    assert not out["ranked_hooks"]
    assert out["realized_join"]["difference_reasons"]["NO_HOOK"]["count"]==1


def test_join_target_requires_touches_hooked():
    from tools.chain_census.hook_census import analyze
    hook="0x0000000000000000000000000000000000002000"
    tx={"tx_hash":"ordinary","touches_hooked":False,"pools":["p"],"validation":{"status":"CONFIRMED","confirmed_usd":5}}
    join=analyze({"p":{"hooks":hook,"venue":"v4"}},[],[tx],[],{})["realized_join"]
    assert join["attribution"]=={"count":0,"usd":0}


def test_duplicate_attribution_tx_is_counted_once_and_top_pools_aggregate():
    from tools.chain_census.hook_census import analyze
    hook="0x0000000000000000000000000000000000002000"
    reg={"p1":{"pool_id":"p1","hooks":hook,"fee":0,"venue":"v4"}}
    tx={"tx_hash":"0xtx","pools":["p1"],"validation":{"status":"CONFIRMED","confirmed_usd":10}}
    out=analyze(reg,[],[tx,dict(tx)],[],{})
    assert out["ranked_hooks"][0]["count"] == 1 and out["ranked_hooks"][0]["usd"] == 10
    assert out["top20_pools"] == [{"pool_id":"p1","hook":hook,"usd":10.0,"tx_count":1,"evidence_grade":"链上已实现"}]


def test_revert_hook_address_only_gates_actual_hook_and_permissions_are_literal():
    from tools.chain_census.hook_census import analyze
    h1="0x0000000000000000000000000000000000002080"
    h2="0x0000000000000000000000000000000000002040"
    reg={"cheap":{"hooks":h1,"fee":0},"exp":{"hooks":h2,"fee":0}}
    q=[{"status":"HOOK_REVERT","pool_cheap":"cheap","pool_expensive":"exp","revert":{"hook_address":h1}}]
    tx={"tx_hash":"t","pools":["cheap","exp"],"validation":{"status":"CONFIRMED","confirmed_usd":1}}
    out=analyze(reg,[],[tx],q,{})
    by_hook={r["hook"]:r for r in out["ranked_hooks"]}
    assert by_hook[h1]["permissions"] == ["before_initialize","before_swap"]
    assert "SWAP_GATED" in by_hook[h1]["tags"]
    assert "SWAP_GATED" not in by_hook[h2]["tags"]
    nested=analyze(reg,[],[tx],[{"status":"HOOK_REVERT","pool_cheap":"cheap","pool_expensive":"exp",
                                 "inner":{"revert":{"hook_address":h1}}}],{})
    nested_by={r["hook"]:r for r in nested["ranked_hooks"]}
    assert "SWAP_GATED" in nested_by[h1]["tags"] and "SWAP_GATED" not in nested_by[h2]["tags"]


def test_zero_permission_hook_is_not_liquidity_only_and_fee_needs_exact_flag():
    from tools.chain_census.hook_census import analyze
    tags,_=classify("0x0000000000000000000000000000000000000000",0,set(),[])
    assert "NO_PERMISSIONS" in tags and "LIQUIDITY_ONLY" not in tags
    assert "DYNAMIC_FEE" not in classify("0x0000000000000000000000000000000000000000",DYNAMIC_FEE_FLAG+1,set(),[])[0]
    assert "DYNAMIC_FEE" not in classify("0x0000000000000000000000000000000000002000",1,set(),[])[0]


def test_rollup_and_reachability_use_unique_tx_and_explicit_evidence():
    from tools.chain_census.hook_census import analyze
    h="0x0000000000000000000000000000000000002000"
    reg={"p":{"hooks":h,"fee":0}}
    t={"tx_hash":"x","pools":["p"],"validation":{"status":"CONFIRMED","confirmed_usd":3}}
    out=analyze(reg,[],[t,dict(t)],[],{})
    row=out["ranked_hooks"][0]
    assert row["evidence_grade"]=="链上已实现" and row["count"]==1
    assert row["reachability"]=="UNKNOWN" and out["ranked_types"][0]["tx_count"]==1
    assert "CALLER_DEPENDENT" in out["reachability_criteria"]
    quote_only="0x0000000000000000000000000000000000000040"
    q=analyze({},[],[],[{"hook":quote_only,"status":"QUOTED"}],{})["ranked_hooks"][0]
    assert q["evidence_grade"]=="精确报价" and q["reachability"]=="QUOTED"


def test_ranking_hooked_pool_split_order_revert_ratio_and_v4_filter():
    from tools.chain_census.hook_census import analyze
    high="0x0000000000000000000000000000000000002000"
    low="0x0000000000000000000000000000000000001000"
    reg={"a":{"hooks":high,"fee":0,"venue":"v4"},"b":{"hooks":low,"fee":0,"venue":"v4"},
         "notv4":{"hooks":high,"fee":0,"venue":"v2"}}
    tx1={"tx_hash":"high","pools":["a","b"],"validation":{"status":"CONFIRMED","confirmed_usd":100}}
    tx2={"tx_hash":"low","pools":["b"],"validation":{"status":"CONFIRMED","confirmed_usd":20}}
    quotes=[{"hook":high,"status":"QUOTED"},{"hook":high,"status":"HOOK_REVERT"},{"hook":high,"status":"HOOK_REVERT"}]
    out=analyze(reg,[],[tx1,tx2],quotes,{})
    by={r["hook"]:r for r in out["ranked_hooks"]}
    assert by[high]["usd"]==50 and by[low]["usd"]==70
    assert by[high]["hook_revert_ratio"]==pytest.approx(2/3) and by[high]["quoted_ratio"]==pytest.approx(1/3)
    assert out["ranked_hooks"][0]["hook"]==low
    assert "notv4" not in out["top20_pools"]


def test_receipt_filters_nonhooked_and_native_and_deduplicates_transfer_logs():
    swaps=[{"currency0":"a","currency1":"b","amount0":-8,"amount1":8}]
    transfers=[{"address":"a","from":"user","to":"manager","value":"8","logIndex":"1"},
               {"address":"a","from":"user","to":"manager","value":"8","logIndex":"1"},
               {"address":"b","from":"manager","to":"user","value":"8","logIndex":"2"},
               {"address":"other","from":"user","to":"manager","value":"999","logIndex":"3"},
               {"from":"user","to":"manager","value":"123"}]
    assert reconcile_receipt(swaps,transfers,"manager")["hook_delta_by_token"] == {"a":0,"b":0}
    native="0x"+"0"*40
    n=reconcile_receipt([{"currency0":"a","currency1":native,"amount0":-4,"amount1":4}],
                        [{"address":"a","from":"user","to":"manager","value":"4","logIndex":"4"}],"manager")
    assert n["hook_delta_by_token"] == {"a":0}
    native_swap=calculate_hook_delta([{"currency0":"a","currency1":"native","amount0":-4,"amount1":4}],[])
    assert "native" not in native_swap["hook_delta_by_token"]


def test_receipt_same_pair_two_legs_is_decomposed_but_unknown_token_is_ambiguous():
    legs=[{"currency0":"a","currency1":"b","amount0":-5,"amount1":5},
          {"currency0":"b","currency1":"a","amount0":-5,"amount1":5}]
    assert calculate_hook_delta(legs,[{"token":"a","amount":0},{"token":"b","amount":0}])["status"]=="DECOMPOSED"
    assert calculate_hook_delta(legs,[{"token":"outside","amount":1}])["status"]=="AMBIGUOUS"


def test_receipt_reconciliation_reports_ambiguous_ratio_for_missing_settlement():
    from tools.chain_census.hook_census import V4_SWAP_TOPIC, receipt_reconciliation
    def word(n): return (n % (1<<256)).to_bytes(32,"big").hex()
    def log(pool, index, a0, a1):
        return {"topics":[V4_SWAP_TOPIC,pool],"transactionHash":"tx","logIndex":index,
                "data":"0x"+word(a0)+word(a1)}
    pools={"p1":{"currency0":"a","currency1":"b"},"p2":{"currency0":"b","currency1":"c"}}
    shards=[log("p1","1",-5,5),log("p2","2",-5,5)]
    attr=[{"tx_hash":"tx","pools":["p1","p2"],"validation":{"status":"CONFIRMED","confirmed_usd":1}}]
    txmeta=[{"hash":"tx","transfers":[{"address":"a","from":"user","to":"manager","value":"5","logIndex":"3"}]}]
    result=receipt_reconciliation(shards,txmeta,attr,pools,"manager")
    assert result["transactions"][0]["classification"]=="AMBIGUOUS"
    assert result["ambiguous_count"]==1 and result["ambiguous_ratio"]==1.0


def test_real_mixed_hooked_and_ordinary_transaction_is_ambiguous():
    import json
    from pathlib import Path
    from tools.chain_census.hook_census import receipt_reconciliation, V4_SWAP_TOPIC
    fixture=Path(__file__).parent/"fixtures"/"p5_golden"/"mixed_hooked_ordinary.json"
    golden=json.loads(fixture.read_text()); attr=golden["attribution"]; tx=golden["txmeta"]
    hooked=attr["pools"][0]; t0,t1=attr["tokens"]
    word=lambda n:(n%(1<<256)).to_bytes(32,"big").hex()
    shard={"topics":[V4_SWAP_TOPIC,hooked],"transactionHash":attr["tx_hash"],"logIndex":"1",
           "data":"0x"+word(-64993921)+word(23917027275174852)}
    result=receipt_reconciliation([shard],[tx],[{"tx_hash":attr["tx_hash"],"pools":attr["pools"],
        "validation":{"status":"CONFIRMED","confirmed_usd":attr["validation"]["confirmed_usd"]}}],
        {hooked:{"currency0":t0,"currency1":t1}},"0x8366a39cc670b4001a1121b8f6a443a643e40951")
    row=result["transactions"][0]
    assert len(attr["pools"])==2 and row["status"]=="AMBIGUOUS"
    assert row["hook_delta_by_token"]=={} and row["hook_delta_usd_by_token"]=={} and row["hook_delta_usd"] is None


def test_single_hooked_leg_can_be_decomposed():
    from tools.chain_census.hook_census import receipt_reconciliation, V4_SWAP_TOPIC
    pool="0x"+"1"*64; txh="0xsingle"
    word=lambda n:(n%(1<<256)).to_bytes(32,"big").hex()
    shard={"topics":[V4_SWAP_TOPIC,pool],"transactionHash":txh,"logIndex":"1",
           "data":"0x"+word(-5)+word(5)}
    result=receipt_reconciliation([shard],[{"hash":txh,"transfers":[
        {"address":"a","from":"user","to":"manager","value":"5"},
        {"address":"b","from":"manager","to":"user","value":"5"}]}],
        [{"tx_hash":txh,"pools":[pool],"validation":{"status":"CONFIRMED"}}],
        {pool:{"currency0":"a","currency1":"b"}},"manager")
    assert result["transactions"][0]["status"]=="DECOMPOSED"


def test_receipt_reconciliation_deduplicates_swap_logs_and_excludes_native():
    from tools.chain_census.hook_census import receipt_reconciliation, V4_SWAP_TOPIC
    pool="0x"+"2"*64; txh="0xdup"; word=lambda n:(n%(1<<256)).to_bytes(32,"big").hex()
    log={"topics":[V4_SWAP_TOPIC,pool],"transactionHash":txh,"logIndex":"7","data":"0x"+word(-5)+word(5)}
    result=receipt_reconciliation([log,dict(log)],[{"hash":txh,"transfers":[
        {"address":"a","from":"user","to":"manager","value":"5"},
        {"address":"b","from":"manager","to":"user","value":"5"},
        {"from":"user","to":"manager","value":"999"}]}],
        [{"tx_hash":txh,"pools":[pool],"validation":{"status":"CONFIRMED"}}],
        {pool:{"currency0":"a","currency1":"b"}},"manager")
    row=result["transactions"][0]
    assert row["status"]=="DECOMPOSED" and row["hook_delta_by_token"]=={"a":0,"b":0}


def test_bytecode_probe_enforces_cap_gate_and_preserves_pause_path(tmp_path):
    import json
    from tools.chain_census.hook_census import bytecode_probe, make_hook_pacer
    with pytest.raises(ValueError,match="max-rps"):
        bytecode_probe("mock",set(),tmp_path/"cache",max_rps=2500)
    seen=[]
    bytecode_probe("mock",{"0x1"},tmp_path/"cache",call=lambda *_:"0x",gate=lambda:seen.append("gate"))
    assert seen==["gate"]
    pause=tmp_path/"PAUSE"; pause.touch(); mono=[0.0]; wall=[1000.0]; called=[]
    class Rpc:
        def call(self,method,params):
            called.append(method)
            return {"result":"0x1" if method=="eth_blockNumber" else {"timestamp":"0x3e8"}}
    paused_observations=[]
    def sleep(seconds):
        mono[0]+=seconds
        paused_observations.append(len(called))
        if mono[0]>=0.3 and pause.exists(): pause.unlink()
    client,gate=make_hook_pacer("mock",5,pause_file=pause,client=Rpc(),sleep=sleep,
                                wall=lambda:wall[0],clock=lambda:mono[0])
    gate()
    assert paused_observations and paused_observations[0]==0 and called and client is not None


def test_gate_times_out_when_health_node_is_unreachable():
    from tools.chain_census.hook_census import make_hook_pacer
    now=[0.0]
    class OfflineRpc:
        def call(self,*_): raise OSError("node unavailable")
    def sleep(seconds): now[0]+=seconds
    _,gate=make_hook_pacer("mock",5,client=OfflineRpc(),sleep=sleep,wall=lambda:1000+now[0],
                           clock=lambda:now[0],timeout_s=1.0)
    with pytest.raises(TimeoutError,match="timed out"):
        gate()


def test_trace_bucket_is_independent_and_fixed_at_two_rps(monkeypatch):
    import tools.chain_census.hook_census as h
    rates=[]; takes=[]; now=[0.0]
    class Bucket:
        def __init__(self,rate,**_): self.rate=rate; rates.append(rate); self.tokens=rate
        def take(self,n=1):
            takes.append(self.rate)
            if self.tokens<n:
                now[0]+=(n-self.tokens)/self.rate; self.tokens=n
            self.tokens-=n
    monkeypatch.setattr(h,"TokenBucket",Bucket)
    result=h.debug_trace_probe("mock",["a","b","c"],3,call=lambda *_:{"result":{}},max_rps=25)
    assert result["sampled"]==3 and 2.0 in rates and takes.count(2.0)==3


def test_trace_urlopen_json_rpc_error_fails(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self,*_): return False
        def read(self): return b'{"error":{"code":-32601,"message":"unsupported"}}'
    monkeypatch.setattr("tools.chain_census.hook_census.urllib.request.urlopen",lambda *_a,**_k:Response())
    with pytest.raises(RuntimeError,match="unsupported"):
        debug_trace_probe("http://mock",["tx"],1)


def test_caller_dependent_reachability_counts_error_subtypes():
    from tools.chain_census.hook_census import analyze
    hook="0x0000000000000000000000000000000000002000"
    out=analyze({"p":{"hooks":hook,"fee":0}},[],[],[
        {"hook":hook,"status":"ERROR"},{"hook":hook,"status":"REVERT_UNKNOWN"},
        {"hook":hook,"status":"HOOK_REVERT"}],{},None)
    row=out["ranked_hooks"][0]
    assert row["reachability_counts"]["CALLER_DEPENDENT"]==2
    assert row["caller_dependent_ratio"]==pytest.approx(2/3)


def test_attribution_arg_accepts_multiple_files(tmp_path):
    import json
    from tools.chain_census.hook_census import main
    from tools.chain_census.hook_census import parse_args
    args=parse_args(["--registry","r","--attribution","a","--attribution","b","--out","o"])
    assert [str(x) for x in args.attribution] == ["a","b"]
    hook="0x0000000000000000000000000000000000002000"
    registry=tmp_path/"registry.json"; registry.write_text(json.dumps({"pools":{"p":{"hooks":hook,"fee":0,"venue":"v4"}}}))
    attrs=[]
    tx={"tx_hash":"same","pools":["p"],"validation":{"status":"CONFIRMED","confirmed_usd":8}}
    for i in range(2):
        path=tmp_path/f"attr{i}.json"; path.write_text(json.dumps([tx])); attrs.extend(["--attribution",str(path)])
    output=tmp_path/"out.json"
    assert main(["--registry",str(registry),*attrs,"--out",str(output)]) == 0
    assert json.loads(output.read_text())["ranked_hooks"][0]["count"] == 1


def test_rpc_write_method_denied_before_call(tmp_path):
    with pytest.raises(ValueError, match="denied"):
        validate_rpc_method("eth_sendRawTransaction")


def test_debug_trace_degradation_is_explicit():
    from tools.chain_census.hook_census import parse_args
    a = parse_args(["--registry","r","--attribution","a","--trace-sample","3","--out","o"])
    assert a.trace_sample == 3
    assert debug_trace_result(a.trace_sample)["status"] == "DEBUG_UNAVAILABLE"
    with pytest.raises(RuntimeError,match="method unavailable"):
        debug_trace_probe("mock", ["tx"], 1, call=lambda *_: (_ for _ in ()).throw(RuntimeError("method unavailable")))
    with pytest.raises(ValueError, match="max-rps"):
        debug_trace_probe("mock", [], 1, max_rps=26)


def test_rpc_json_error_is_not_cached_and_resume_retries(tmp_path):
    import json
    with pytest.raises(RuntimeError,match="method not found"):
        debug_trace_probe("mock", ["tx"], 1,
                          call=lambda *_: {"error":{"code":-32601,"message":"method not found"}})
    cache=tmp_path/"code.json"; addresses={"0x1","0x2"}; seen=[]
    def rpc(method, params):
        seen.append(params[0])
        if params[0] == "0x2": return {"error":{"code":-32000,"message":"denied"}}
        return "0x6000"
    with pytest.raises(RuntimeError,match="denied"):
        bytecode_probe("mock",addresses,cache,call=rpc)
    saved=json.loads(cache.read_text())
    assert "0x2" not in saved and len(saved)==1
    with pytest.raises(RuntimeError,match="denied"):
        bytecode_probe("mock",{"0x2"},cache,call=rpc)
    assert seen.count("0x2")==2


def test_bytecode_connection_timeout_and_stop_leave_cache_unpoisoned(tmp_path):
    from tools.chain_census.hook_census import HookStopRequested
    cache=tmp_path/"cache.json"
    for error in (OSError("connection refused"),TimeoutError("request timed out"),HookStopRequested("stop")):
        with pytest.raises(type(error)):
            bytecode_probe("mock",{"0x1"},cache,call=lambda *_:(_ for _ in ()).throw(error))
        assert not cache.exists()
    with pytest.raises(TimeoutError,match="health pause"):
        bytecode_probe("mock",{"0x1"},cache,call=lambda *_:"0x6000",
                       gate=lambda:(_ for _ in ()).throw(TimeoutError("health pause timeout")))
    assert not cache.exists()


def test_bytecode_retries_preexisting_rpc_error_cache_entry(tmp_path):
    import json
    cache=tmp_path/"cache.json"
    cache.write_text(json.dumps({"0x1":{"error":"old timeout","evidence":"RPC_ERROR"}}))
    called=[]
    result=bytecode_probe("mock",{"0x1"},cache,call=lambda *_:(called.append(1) or "0x6000"))
    assert called==[1] and result["0x1"]["code_length"]==2


def test_atomic_cache_replace_failure_preserves_previous_cache(tmp_path, monkeypatch):
    import tools.chain_census.hook_census as h
    cache=tmp_path/"cache.json"; cache.write_text('{"existing": {"code_length": 1}}\n')
    before=cache.read_bytes()
    monkeypatch.setattr(h.os,"replace",lambda *_:(_ for _ in ()).throw(OSError("interrupted before rename")))
    with pytest.raises(OSError,match="interrupted"):
        bytecode_probe("mock",{"0x1"},cache,call=lambda *_:"0x6000")
    assert cache.read_bytes()==before
    assert not list(tmp_path.glob(".cache.json.*.tmp"))


def test_main_defaults_getcode_to_attribution_hooks_and_all_registry_is_explicit(tmp_path, monkeypatch, capsys):
    import json
    import tools.chain_census.hook_census as h
    hook_a="0x0000000000000000000000000000000000002000"
    hook_b="0x0000000000000000000000000000000000002040"
    registry=tmp_path/"registry.json"; registry.write_text(json.dumps({"pools":{"a":{"hooks":hook_a,"venue":"v4"},"b":{"hooks":hook_b,"venue":"v4"}}}))
    attr=tmp_path/"attr.json"; attr.write_text(json.dumps([{"pools":["a"]}]))
    observed=[]
    class Rpc:
        def call(self,*_): raise AssertionError("probe should be stubbed")
    monkeypatch.setattr(h,"make_hook_pacer",lambda *_:(Rpc(),lambda:None))
    def probe(_rpc,hooks,*_args,**_kwargs):
        observed.append(set(hooks)); h.bytecode_probe.last_call_count=len(hooks); return {}
    monkeypatch.setattr(h,"bytecode_probe",probe)
    base=["--registry",str(registry),"--attribution",str(attr),"--rpc","mock","--code-cache",str(tmp_path/"cache"),"--out",str(tmp_path/"out")]
    assert h.main(base)==0 and observed[-1]=={hook_a}
    assert "getCode_calls=1" in capsys.readouterr().out
    assert h.main([*base,"--all-registry-hooks"])==0 and observed[-1]=={hook_a,hook_b}


def test_rpc_rate_cap_and_lag_pacer_pauses_then_resumes(tmp_path):
    from tools.chain_census.hook_census import make_hook_pacer
    with pytest.raises(ValueError, match="max-rps"):
        make_hook_pacer("mock",26)
    now=[1000.0]; mono=[0.0]; sleeps=[]; calls=[]; heads=[996,996,1000]
    class FakeRpc:
        def call(self, method, params):
            calls.append(method)
            if method=="eth_blockNumber": return {"result":"0x1"}
            if method=="eth_getBlockByNumber": return {"result":{"timestamp":hex(heads.pop(0) if heads else 1000)}}
            return {"result":False}
    def sleep(seconds):
        sleeps.append(seconds); mono[0]+=seconds
        if len(sleeps)>=1: now[0]=1000
    # Pacer's health threshold uses the supplied wall clock; first health sample is stale,
    # the next tick observes a fresh head and lets the requested operation proceed.
    client, gate=make_hook_pacer("mock",25,client=FakeRpc(),sleep=sleep,wall=lambda:now[0],clock=lambda:mono[0])
    gate()
    client.call("eth_getCode",["0x1","latest"])
    assert calls.count("eth_getCode")==1
    assert "eth_blockNumber" in calls and sleeps
    assert client is not None


def test_rpc_pause_and_stop_files(tmp_path, monkeypatch):
    from tools.chain_census.hook_census import HookStopRequested, make_hook_pacer
    from pathlib import Path
    now=[1000.0]; mono=[0.0]; pause=tmp_path/"PAUSE"; pause.touch(); calls=[]
    class FakeRpc:
        def call(self, method, params):
            calls.append(method)
            if method=="eth_blockNumber": return {"result":"0x1"}
            return {"result":{"timestamp":"0x3e8"}}
    original_exists=Path.exists
    def exists(path):
        if path==pause and mono[0]>=1: return False
        return original_exists(path)
    monkeypatch.setattr(Path,"exists",exists)
    def sleep(seconds): mono[0]+=seconds
    client, gate=make_hook_pacer("mock",5,pause_file=pause,client=FakeRpc(),sleep=sleep,
                                 wall=lambda:now[0],clock=lambda:mono[0])
    gate()
    assert "eth_blockNumber" in calls
    stop=tmp_path/"STOP"; stop.touch()
    _, stopped=make_hook_pacer("mock",5,stop_file=stop,client=FakeRpc(),sleep=sleep,
                               wall=lambda:now[0],clock=lambda:mono[0])
    before=len(calls)
    with pytest.raises(HookStopRequested): stopped()
    assert len(calls)==before


def test_bytecode_rpc_calls_draw_from_shared_token_bucket(monkeypatch):
    from tools.chain_census.hook_census import HookRpcClient
    from tools.chain_census.onchain_quoter import TokenBucket
    slept=[]; now=[0.0]
    def sleep(seconds): slept.append(seconds); now[0]+=seconds
    bucket=TokenBucket(1,clock=lambda:now[0],sleep=sleep)
    class Response:
        def __enter__(self): return self
        def __exit__(self,*_): return False
        def read(self): return b'{"result":"0x"}'
    monkeypatch.setattr("tools.chain_census.hook_census.urllib.request.urlopen",lambda *_a,**_k:Response())
    client=HookRpcClient("http://mock",bucket)
    client.call("eth_getCode",["0x1","latest"])
    client.call("eth_getCode",["0x2","latest"])
    assert slept == [1.0]


def test_no_rpc_main_trace_remains_debug_unavailable(tmp_path):
    import json
    from tools.chain_census.hook_census import main
    reg=tmp_path/"registry.json"; reg.write_text('{"pools":{}}')
    attr=tmp_path/"attr.json"; attr.write_text("[]")
    out=tmp_path/"out.json"
    assert main(["--registry",str(reg),"--attribution",str(attr),"--trace-sample","1","--out",str(out)])==0
    assert json.loads(out.read_text())["debug_trace"]["status"]=="DEBUG_UNAVAILABLE"


def test_reconcile_pm_transfer_signed_hand_calculation():
    r = reconcile_receipt([{"currency0":"a","currency1":"b","amount0":-8,"amount1":8}],
                          [{"address":"a","from":"user","to":"manager","value":"9"},
                           {"address":"b","from":"manager","to":"user","value":"8"}],"manager")
    assert r["hook_delta_by_token"] == {"a":-1,"b":0}


def test_primary_priority_return_delta_precedes_other_tags():
    tags, primary = classify("0x" + ((1 << 3) | (1 << 7)).to_bytes(20,"big").hex(), 0, set(), ["HOOK_REVERT"])
    assert primary == "RETURN_DELTA" and "SWAP_GATED" in tags
