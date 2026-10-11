from pathlib import Path
import sys,json,time,urllib.request,hashlib
from datetime import datetime,timezone
from decimal import Decimal
sys.path.insert(0,str(Path(__file__).resolve().parents[5]))
from tools.onchain_research import ne_hip4_volume as probe
probe.MAX_ATTEMPTS=1
probe.MAX_REQUESTS=2
out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
r={"observed_utc":probe.utc(),"status":"DATA_BLOCKED","weekly_proxy_usd":None,"method":"current daily BTC market, single YES side hourly close * base volume in last24h; USDC/USD current reference; no YES/NO addition; new market age not extrapolated"}
try:
 count=[0];probe.post(out,"outcomeMeta",{"type":"outcomeMeta"},count);time.sleep(1.1)
 meta=json.loads((out/"outcomeMeta.response").read_bytes())
 markets=[o for o in meta["outcomes"] if o.get("name")=="Recurring" and "underlying:BTC|" in o.get("description","") and "period:1d" in o.get("description","")]
 if len(markets)!=1:raise ValueError("expected exactly one visible BTC daily market")
 market=markets[0];end=int(time.time()*1000);start=end-86400000
 probe.post(out,"candles",{"type":"candleSnapshot","req":{"coin":"#"+str(10*int(market["outcome"])),"interval":"1h","startTime":start,"endTime":end}},count)
 candles=json.loads((out/"candles.response").read_bytes())
 if not isinstance(candles,list):raise ValueError("invalid candle schema")
 rows={int(c["t"]):c for c in candles if start<=int(c["t"])<=end}
 quote=probe.candle_close_notional(list(rows.values()))
 url="https://coins.llama.fi/prices/current/coingecko:usd-coin"
 with urllib.request.urlopen(url,timeout=20) as resp:raw=resp.read(probe.MAX_BYTES+1)
 if len(raw)>probe.MAX_BYTES:raise ValueError("price response oversized")
 (out/"usd_reference.response").write_bytes(raw)
 (out/"usd_reference.request.json").write_text(json.dumps({"url":url,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)}))
 ref=json.loads(raw)["coins"]["coingecko:usd-coin"]
 if abs(time.time()-int(ref["timestamp"]))>7200:raise ValueError("stale USD reference")
 usd=quote*Decimal(str(ref["price"]));week=usd*7
 r.update(status="PROXY_OBSERVED",market=market,window_start_ms=start,window_end_ms=end,candles=len(rows),partial_current_hour=any(int(c["T"])>end for c in rows.values()),quote_notional_approx=str(quote),usd_reference=ref,daily_proxy_usd=str(usd),weekly_proxy_usd=str(week),initial_proxy_decision="ABANDON_PROXY" if week<3000000 else "CANDIDATE_PROXY",requests=3)
except Exception as e:r["error"]=str(e)
(out/"RESULT.json").write_text(json.dumps(r,indent=2)+"\n")
print(json.dumps(r))
