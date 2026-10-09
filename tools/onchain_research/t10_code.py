#!/usr/bin/env python3
"""T10: fetch oracle bytecode, extract PUSH4 selectors, resolve via 4byte-ish known list + try price()/eth_call. usage: t10_code.py <rpc> addr..."""
import sys,os,json,re,hashlib
sys.path.insert(0,os.path.dirname(__file__))
from t5_rpc import R, sel
r=R(sys.argv[1],2.5)
KNOWN="price() pair() getReserves() index() treasury() SCALE_FACTOR() BASE_FEED_1() BASE_FEED_2() QUOTE_FEED_1() QUOTE_FEED_2() BASE_VAULT() QUOTE_VAULT() primaryPrice() backupOracle() deviationThreshold() challenge() heal() isChallenged() isPrimary() latestRoundData() latestAnswer() decimals() description() update() lastUpdate() owner() oracle() twap() getPrice() getRate() convertToAssets(uint256) totalAssets() maturity() expiry() PT() YT() SY() market() asset() feed() aggregator() latestTimestamp() updatedAt() heartbeat() maxAge() staleness() paused() setPrice(uint256) updatePrice() rate() exchangeRate() pricePerShare() navPerShare() nav() getNav() timeSinceUpdate() consult(address,uint256) observe(uint32[]) slot0() latestRound() currentPrice() stalePeriod() BACKING() backingPerToken() wsToSNet() sNet() wsNet() twapWindow() windowSize() MIN_PERIOD() PERIOD() period() getRoundData(uint80) fundamental() exchangeRateCurrent() getExchangeRate() lastPrice() lastUpdated() lastUpdateTime() validUntil() epoch() currentEpoch() nextEpoch() isMarketOpen() marketOpen() maxDeviation() minPrice() maxPrice() collateralToken() loanToken() baseToken() quoteToken() vault() token() underlying() target()".split()
K={sel(s):s for s in KNOWN}
for a in sys.argv[2:]:
    code=r.call("eth_getCode",[a,"latest"]).get("result","0x")
    b=bytes.fromhex(code[2:])
    # proxy 1167
    impl=None
    if len(b)==45 and b[:10]==bytes.fromhex("363d3d373d3d3d363d73"): impl="0x"+b[10:30].hex(); code2=r.call("eth_getCode",[impl,"latest"]).get("result","0x"); b=bytes.fromhex(code2[2:])
    sels=sorted({"0x"+b[i+1:i+5].hex() for i in range(len(b)-5) if b[i]==0x63 and b[i+5] in (0x14,0x81,0x80,0x1a,0x11)} )
    res=[K.get(s,s) for s in sels]
    pr=r.ec(a,"0xa035b1fe")
    print(a,"len",len(b),"impl",impl,"codehash",hashlib.sha256(b).hexdigest()[:10],"price",pr if isinstance(pr,str) else pr,flush=True)
    print("   ",[x for x in res if not x.startswith('0x')],"unk",len([x for x in res if x.startswith('0x')]),flush=True)
