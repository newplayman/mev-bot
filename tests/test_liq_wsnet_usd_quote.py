import json
from decimal import Decimal

import pytest

from bot.liq_wsnet.usd_quote import CoinbaseEthUsdQuoteProvider, QuoteError, COINBASE_SPOT_URL


class Response:
    status = 200
    def __init__(self, body, final_url=COINBASE_SPOT_URL):
        self.body = body
        self.final_url = final_url
    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def read(self): return json.dumps(self.body, separators=(",", ":")).encode()
    def geturl(self): return self.final_url


def _spot(price="3000", currency="USD"):
    # Coinbase documented response shape; intentionally no undocumented data.base field.
    return {"data":{"amount":price,"currency":currency}}


def test_coinbase_spot_refresh_is_pinned_usd_and_persisted_by_raw_hash(tmp_path):
    now=[1_800_000_000.0]; requests=[]
    def opener(request,timeout):
        requests.append((request.full_url,request.get_method(),request.header_items(),timeout))
        return Response(_spot())
    provider=CoinbaseEthUsdQuoteProvider((tmp_path/"quote.json").resolve(),
        max_age_s=60,refresh_interval_s=35,max_deviation_pct=5,
        opener=opener,clock=lambda:now[0])
    quote=provider.refresh()
    assert quote["basis"]=="USD_REFERENCE" and Decimal(quote["price"])==Decimal("3000")
    assert quote["source_id"]=="coinbase_app_spot:ETH-USD"
    assert quote["timestamp"]==now[0]  # local receipt time; response has no timestamp
    assert len(quote["raw_response_sha256"])==64 and len(quote["record_sha256"])==64
    assert requests[0][0]==COINBASE_SPOT_URL and requests[0][1]=="GET" and requests[0][3]<=3
    assert not any(name.lower()=="authorization" for name,_ in requests[0][2])
    provider.refresh()
    assert len(requests)==1
    now[0]+=36
    provider.refresh()
    assert len(requests)==2


def test_coinbase_spot_rejects_bad_units_deviation_redirect_and_tampered_cache(tmp_path):
    now=[1_800_000_000.0]
    def provider(name, body, **kwargs):
        return CoinbaseEthUsdQuoteProvider((tmp_path/name).resolve(), max_age_s=60,
            refresh_interval_s=35,max_deviation_pct=5,clock=lambda:now[0],
            opener=lambda *_a,**_k:Response(body, kwargs.get("final_url",COINBASE_SPOT_URL)),
            anchor_price=kwargs.get("anchor_price","0"))
    with pytest.raises(QuoteError,match="invalid units"):
        provider("bad-unit",_spot(currency="ETH")).refresh()
    with pytest.raises(QuoteError,match="deviation"):
        provider("deviation",_spot("4000"),anchor_price="3000").refresh()
    with pytest.raises(QuoteError,match="redirected"):
        provider("redirect",_spot(),final_url="https://attacker.invalid/spot").refresh()
    provider("tamper",_spot()).refresh()
    path=tmp_path/"tamper"
    row=json.loads(path.read_text()); row["price"]="3001"; path.write_text(json.dumps(row))
    assert CoinbaseEthUsdQuoteProvider(path.resolve(),clock=lambda:now[0])._read() is None


def test_coinbase_spot_rejects_stale_cached_quote_and_malformed_source(tmp_path):
    now=[1_800_000_000.0]
    path=(tmp_path/"quote.json").resolve()
    prov=CoinbaseEthUsdQuoteProvider(path,max_age_s=60,refresh_interval_s=35,
        max_deviation_pct=5,clock=lambda:now[0],opener=lambda *_a,**_k:Response(_spot()))
    prov.refresh(); now[0]+=61
    assert prov._read() is None
    bad=CoinbaseEthUsdQuoteProvider((tmp_path/"bad").resolve(),clock=lambda:now[0],
       opener=lambda *_a,**_k:Response({"data":{"amount":"NaN","currency":"USD"}}))
    with pytest.raises(QuoteError,match="malformed"):
        bad.refresh()
