import json
from decimal import Decimal

from tools.onchain_research.gen_ga_morpho_wave import Collector, normalize_event, QUERY


def test_actual_page_shape_normalizes_event_and_price_unknown():
    import os
    raw_path=os.environ.get("GA_MORPHO_RAW_PAGE")
    if raw_path:
        page=json.load(open(raw_path))["data"]["marketTransactions"]["items"]
        x=next(item for item in page if item.get("type")=="Liquidation")
        assert x["data"]["__typename"]=="MarketTransactionLiquidationData"
    else:
        x = {"chain":{"id":8453,"network":"Base"},"txHash":"0xabc","timestamp":"1791471600","blockNumber":"1","txIndex":7,"logIndex":4,"user":{"address":"0xb"},"data":{"__typename":"MarketTransactionLiquidationData","liquidator":"0xl","repaidAssets":"1000000","seizedAssets":"1200000"},"market":{"marketId":"m","lltv":"860000000000000000","loanAsset":{"decimals":6,"price":{"usd":1,"timestamp":"1791700000"}}}}
    out = normalize_event(x)
    assert out["dedup_key"] == f"{x['chain']['id']}:{x['txHash'].lower()}:{x['logIndex']}"
    assert Decimal(out["repaid_tokens"]) > 0
    if x["market"]["loanAsset"].get("price"):
        assert Decimal(out["gross_usd_estimate"]) > 0
    x["market"]["loanAsset"]["price"] = None
    out = normalize_event(x)
    assert out["gross_usd_estimate"] is None
    assert out["price_usd_snapshot"] is None


def test_repeated_page_deduplicates_by_chain_txhash_eventid(tmp_path):
    from tools.onchain_research.gen_ga_morpho_wave import write_derived
    e = {"dedup_key":"1:0x1:0", "chain_id":1,"timestamp":"1791471600","liquidator":"0xa","gross_usd_estimate":"2","tx_index":0}
    write_derived(tmp_path,[e,e], [{"id":1,"network":"Ethereum"}],1791396000,1799173200,{1})
    rows = (tmp_path/"events_rawall.jsonl").read_text().splitlines()
    assert len(rows) == 1


def test_lif_boundary_cap():
    lif_915 = min(Decimal("1.15"), 1/(Decimal("0.3")*Decimal("0.915")+Decimal("0.7")))
    lif_low = min(Decimal("1.15"), 1/(Decimal("0.3")*Decimal("0.1")+Decimal("0.7")))
    assert lif_915 < Decimal("1.15")
    assert lif_low == Decimal("1.15")


def test_http_budget_fails_before_extra_request(tmp_path, monkeypatch):
    c = Collector(tmp_path, 0)
    try:
        c.request("{}", {}, "x")
    except RuntimeError as e:
        assert str(e) == "HTTP_BUDGET_EXHAUSTED"
    else:
        assert False


def test_429_hard_stop_and_ledger(monkeypatch, tmp_path):
    import tools.onchain_research.gen_ga_morpho_wave as m
    class R:
        status = 429
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def read(self): return b'{"error":"rate limit"}'
    monkeypatch.setattr(m, "urlopen", lambda *a,**k:R())
    c=Collector(tmp_path,4); c.last_req=__import__('time').monotonic()
    try: c.request("{}",{},"page")
    except RuntimeError as e: assert str(e)=="HTTP_429_STOP"
    else: assert False
    item=json.loads((tmp_path/"request_ledger.jsonl").read_text())
    assert item["http_code"]==429 and item["raw_body_sha256"]
