import hashlib
from tools.onchain_research.nd_hl_passive import chunks, conclusions, score


def test_block_chunks_are_bounded_and_cover_exact_range():
    got = list(chunks(15, 2114, 1000))
    assert got == [(15, 1014), (1015, 2014), (2015, 2114)]
    assert all(hi - lo + 1 <= 1000 for lo, hi in got)


def test_degenerate_samples_are_excluded_from_total_judgment():
    result = score([{"net_bps": 1.0}], min_n=100)
    assert result["status"] == "DEGENERATE"
    assert result["eligible_for_total_judgment"] is False
    assert "DEGENERATE" in conclusions(result)


def test_sample_criteria_can_flip_without_hardcoded_verdict():
    from tools.onchain_research.nd_hl_passive import actor_concentration
    persistence = [{"persistent_one_second_blocks": 2, "net_positive_on_each_block": True} for _ in range(100)]
    dispersed = actor_concentration([{"from": f"0x{i:040x}"} for i in range(100)])
    concentrated = actor_concentration([{"from": "0x"+"11"*20} for _ in range(100)])
    failing = score([{"net_bps": -1.0} for _ in range(100)], persistence_evidence=persistence, actor_evidence=[dispersed])
    passing = score([{"net_bps": 1.0} for _ in range(100)], persistence_evidence=persistence, actor_evidence=[dispersed])
    assert failing["status"] == "FAIL"
    assert passing["status"] == "PASS"
    concentrated_result = score([{"net_bps": 1.0} for _ in range(100)], persistence_evidence=persistence, actor_evidence=[concentrated])
    assert concentrated_result["status"] == "FAIL"
    assert "未通过" in conclusions(failing)
    assert "通过" in conclusions(passing)


def test_sha256_is_standard_digest():
    assert hashlib.sha256(b"abc").hexdigest() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_daily_report_handles_degenerate_data_and_writes_machine_and_human_outputs(tmp_path):
    from tools.onchain_research.nd_hl_passive import write_daily
    report = write_daily([{"markets": [{"core_market": "A/B", "net_bps": "UNKNOWN"}]}], tmp_path, 1, {})
    assert report["metrics"]["status"] == "DEGENERATE"
    assert report["metrics"]["n_total"] == 1
    payload = __import__("json").loads(__import__("pathlib").Path(report["json"]).read_text())
    markdown = __import__("pathlib").Path(report["markdown"]).read_text()
    assert payload["criteria"]["denominator_status"] == "DEGENERATE"
    assert "结论：" + payload["conclusion"] in markdown


def test_v3_quoter_builds_readonly_exact_input_call_and_decodes_output_words():
    from tools.onchain_research.nd_hl_passive import quote_v3
    class FakeClient:
        def post(self, url, payload, kind, **kwargs):
            self.payload = payload
            words = [123, 456, 7, 890]
            return {"result": "0x" + "".join(f"{word:064x}" for word in words)}
    client = FakeClient()
    pool = {"address": "0x" + "11" * 20, "quoter_v2": "0x" + "22" * 20}
    got = quote_v3(client, pool, "0x" + "33" * 20, "0x" + "44" * 20, 500, 200_000_000)
    call = client.payload["params"][0]
    assert call["to"] == pool["quoter_v2"]
    assert call["data"].startswith("0xbd21704a")
    assert got["amount_out_raw"] == "123"
    assert got["quoter_gas_estimate"] == 890


def test_overlap_requires_official_contract_addresses_and_keeps_decimal_metadata():
    meta = {
        "tokens": [
            {"name": "A", "weiDecimals": 18, "evmContract": {"address": "0x" + "11"*20, "evm_extra_wei_decimals": 0}},
            {"name": "USD", "weiDecimals": 6, "evmContract": {"address": "0x" + "22"*20, "evm_extra_wei_decimals": 0}},
            {"name": "NOADDR", "weiDecimals": 8, "evmContract": None},
        ],
        "universe": [{"name": "A/USD", "index": 7, "tokens": [0, 1]}, {"name": "NOADDR/USD", "index": 8, "tokens": [2, 1]}],
    }
    from tools.onchain_research.nd_hl_passive import pair_overlaps
    pairs = pair_overlaps(meta)
    assert len(pairs) == 1
    assert pairs[0]["base"]["wei_decimals"] == 18
    assert pairs[0]["mapping_provenance"].startswith("Hyperliquid public spotMeta")


def test_fixed_usd_depth_walks_levels_to_exact_notional():
    from tools.onchain_research.nd_hl_passive import l2_depth
    book = {"levels": [[{"px": "10", "sz": "10"}, {"px": "9", "sz": "20"}], [{"px": "11", "sz": "10"}, {"px": "12", "sz": "20"}]]}
    got = l2_depth(book)
    assert got["asks"]["fixed_quote_unit_executions"]["200"]["full_depth"] is True
    assert got["asks"]["fixed_quote_unit_executions"]["200"]["filled_quote_units"] == 200
    assert got["asks"]["fixed_quote_unit_executions"]["300"]["filled_quote_units"] == 300
    assert got["bids"]["fixed_quote_unit_executions"]["200"]["vwap_quote_units_per_base"] < 10


def test_corewriter_raw_action_decodes_sender_version_action_without_transfer_aliasing():
    from tools.onchain_research.nd_hl_passive import CORE_RAW_ACTION_TOPIC, decode_log
    payload = "01000006" + "00" * 32
    data = "0x" + f"{32:064x}" + f"{len(payload)//2:064x}" + payload.ljust(64, "0")
    log = {"address": "0x" + "33"*20, "topics": [CORE_RAW_ACTION_TOPIC, "0x" + "00"*12 + "11"*20], "data": data, "blockNumber": "0x10", "transactionHash": "0xabc", "logIndex": "0x0"}
    parsed = decode_log(log, "corewriter")
    assert parsed["sender"] == "0x" + "11"*20
    assert parsed["action_id"] == 6
    assert parsed["action_name"] == "spot_send"
    assert parsed["event_type"] == "RawAction"


def test_liquidation_abis_keep_raw_unit_fields_and_protocol_event_names():
    from tools.onchain_research.nd_hl_passive import MORPHO_LIQUIDATE_TOPIC, FELIX_LIQUIDATION_TOPIC, decode_log
    common = {"address": "0x" + "44"*20, "blockNumber": "0x10", "transactionHash": "0xabc", "logIndex": "0x0"}
    morpho = {**common, "topics": [MORPHO_LIQUIDATE_TOPIC, "0x"+"ab"*32, "0x"+"00"*12+"11"*20, "0x"+"00"*12+"22"*20], "data": "0x"+"0"*63+"1"+"0"*63+"2"+"0"*63+"3"+"0"*63+"4"+"0"*63+"5"}
    parsed = decode_log(morpho, "morpho")
    assert parsed["event_type"] == "Liquidate"
    assert parsed["repaid_assets_raw"] == "1"
    felix = {**common, "topics": [FELIX_LIQUIDATION_TOPIC], "data": "0x"+"0"*64*10}
    assert decode_log(felix, "felix")["event_type"] == "Liquidation"


def test_raw_action_below_preregistered_denominator_is_degenerate():
    sample = {"net_bps": 4, "persistent_one_second_blocks": 2, "top1_share": .5, "actor_evidence_count": 20}
    result = score([sample] * 99)
    assert result["status"] == "DEGENERATE"
    assert result["denominator_status"] == "DEGENERATE"


def test_uniswap_swap_event_decodes_indexed_actors_and_signed_amounts():
    from tools.onchain_research.nd_hl_passive import V3_SWAP_TOPIC, decode_log
    words = [f"{(1<<256)-5:064x}", f"{7:064x}", f"{9:064x}", f"{10:064x}", f"{(1<<256)-2:064x}"]
    log = {"address":"0x"+"33"*20,"topics":[V3_SWAP_TOPIC,"0x"+"00"*12+"11"*20,"0x"+"00"*12+"22"*20],"data":"0x"+"".join(words),"blockNumber":"0x1","transactionHash":"0xabc","logIndex":"0x0"}
    parsed=decode_log(log,"uniswap_v3")
    assert parsed["sender"]=="0x"+"11"*20
    assert parsed["recipient"]=="0x"+"22"*20
    assert parsed["amount0_raw"]=="-5"
    assert parsed["tick"]==-2


def test_hyperlend_liquidation_event_keeps_asset_and_liquidator_fields():
    from tools.onchain_research.nd_hl_passive import AAVE_LIQUIDATION_TOPIC, decode_log
    log={"address":"0x"+"33"*20,"topics":[AAVE_LIQUIDATION_TOPIC,"0x"+"00"*12+"11"*20,"0x"+"00"*12+"22"*20,"0x"+"00"*12+"33"*20],"data":"0x"+f"{5:064x}"+f"{6:064x}"+"00"*12+"44"*20+f"{1:064x}","blockNumber":"0x1","transactionHash":"0xabc","logIndex":"0x0"}
    parsed=decode_log(log,"hyperlend")
    assert parsed["event_type"]=="LiquidationCall"
    assert parsed["debt_to_cover_raw"]=="5"
    assert parsed["liquidator"]=="0x"+"44"*20
    assert parsed["receive_atoken"] is True


def test_spot_meta_wire_shape_and_core_usdc_system_contract_exclusion():
    from tools.onchain_research.nd_hl_passive import pair_overlaps, CORE_USDC_SYSTEM
    tokens=[
        {"name":"STHYPE","weiDecimals":8,"evmContract":{"address":"0x"+"11"*20,"evm_extra_wei_decimals":10}},
        {"name":"USDH","weiDecimals":8,"evmContract":{"address":"0x"+"22"*20,"evm_extra_wei_decimals":-2}},
        {"name":"PURR","weiDecimals":5,"evmContract":{"address":"0x"+"33"*20,"evm_extra_wei_decimals":13}},
        {"name":"USDC","weiDecimals":8,"evmContract":{"address":CORE_USDC_SYSTEM,"evm_extra_wei_decimals":-2}},
    ]
    wire=[{"universe":[{"tokens":[0,1],"name":"STHYPE/USDH"},{"tokens":[2,3],"name":"PURR/USDC"}],"tokens":tokens},[]]
    got=pair_overlaps(wire)
    assert [x["core_market"] for x in got]==["STHYPE/USDH"]


def test_net_bps_flips_on_cost_inputs_and_unknown_stays_unknown():
    from tools.onchain_research.nd_hl_passive import compute_net_bps
    assert compute_net_bps(20,7,0.01,200)==12.5
    assert compute_net_bps(5,7,0.01,200)<0
    assert compute_net_bps(20,7,None,200)=="UNKNOWN"


def test_one_second_persistence_requires_matched_books_and_linked_blocks():
    from tools.onchain_research.nd_hl_passive import continuous_one_second_blocks
    a={"asset_id":"STHYPE/USDH","block_number":10,"block_hash":"0xaa","parent_hash":"0x99","timestamp":100,"core_book_utc":"t0","pool_quote_utc":"t0"}
    b={"asset_id":"STHYPE/USDH","block_number":11,"block_hash":"0xbb","parent_hash":"0xaa","timestamp":101,"core_book_utc":"t1","pool_quote_utc":"t1"}
    assert continuous_one_second_blocks([a,b])["persistent_one_second_blocks"]==2
    assert continuous_one_second_blocks([a,{**b,"parent_hash":"0xff"}])["persistent_one_second_blocks"]==0


def test_pool_discovery_keeps_a_valid_fee_tier_when_another_tier_reverts(monkeypatch):
    import tools.onchain_research.nd_hl_passive as mod
    pool="0x"+"aa"*20
    def fake_call(client,to,data,tag):
        if to=="factory":
            fee=int(data[-64:],16)
            if fee==500: raise RuntimeError("execution reverted")
            return "0x"+pool[2:].rjust(64,"0") if fee==100 else "0x"+"0"*64
        if data=="0x0dfe1681": return "0x"+"11"*20
        if data=="0xd21220a7": return "0x"+"22"*20
        if data=="0xddca3f43": return "0x"+format(100,"064x")
        raise AssertionError(data)
    monkeypatch.setattr(mod,"evm_call",fake_call)
    monkeypatch.setattr(mod,"rpc",lambda client,method,params,tag=None:"0x60016000" if method=="eth_getCode" else (_ for _ in ()).throw(AssertionError(method)))
    monkeypatch.setattr(mod,"pool_slot0",lambda *_:{"tick":0})
    errors=[]
    venue={"name":"fake","factory":"factory","quoter_v2":"q","source":"fixture"}
    pair={"base":{"address":"0x"+"11"*20},"quote":{"address":"0x"+"22"*20}}
    pools=mod.discover_v3(object(),pair,venue,errors)
    assert [x["address"] for x in pools]==[pool]
    assert errors==[{"fee_units":500,"error":"RuntimeError: execution reverted"}]


def test_request_budget_wait_is_bounded_by_hard_deadline():
    import time
    from tools.onchain_research.nd_hl_passive import Budget
    budget=Budget(rpc_per_min=1)
    budget.take("rpc")
    try:
        budget.take("rpc",deadline=time.monotonic()+0.1)
        assert False,"deadline should bound limiter wait"
    except TimeoutError as e:
        assert "hard deadline" in str(e)


def test_backfill_advances_one_history_rpc_per_quote_cycle(monkeypatch,tmp_path):
    import tools.onchain_research.nd_hl_passive as mod
    calls=[]
    def fake_rpc(client,method,params,tag=None):
        calls.append((method,params))
        return {"timestamp":hex(100 if int(params[0],16)<=1 else 200)}
    monkeypatch.setattr(mod,"rpc",fake_rpc)
    state={"status":"IN_PROGRESS","stage":"boundary","from_timestamp":150,"lo":0,"hi":3,"answer":0}
    mod.backfill_step(object(),state,tmp_path,3)
    assert len(calls)==1 and state["stage"]=="boundary"
    mod.backfill_step(object(),state,tmp_path,3)
    assert len(calls)==2 and state["stage"]=="boundary"


def test_zero_liquidity_pool_does_not_spend_quoter_requests(monkeypatch):
    import tools.onchain_research.nd_hl_passive as mod
    monkeypatch.setattr(mod,"quote_v3",lambda *args: (_ for _ in ()).throw(AssertionError("must skip empty pool")))
    pair={"base":{"address":"0x"+"11"*20,"evm_decimals_chain":18},"quote":{"address":"0x"+"22"*20,"evm_decimals_chain":6}}
    pool={"address":"0x"+"33"*20,"token0":"0x"+"11"*20,"token1":"0x"+"22"*20,"fee_units":100,"active_liquidity_raw":"0"}
    result=mod.executable_pool_quotes(object(),pair,[pool],{"levels":[[{"px":"2","sz":"200"}],[{"px":"2","sz":"200"}]]})
    assert result["status"]=="PARTIAL_OR_UNKNOWN"
    assert result["quotes"][0]["status"]=="NO_ACTIVE_LIQUIDITY"
