#!/usr/bin/env python3
"""c2-liq: build timed-rotate live config from the accepted trigger-pack template (correct route mapping).
Reads no key file. Fetches fresh Coinbase ETH-USD spot (raw saved + sha). Output dir = argv[1]."""
import hashlib, json, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=False)
T = Path("/home/ubuntu/ohio_research/r046-feedguard-6ea9f29a-20261011T1900Z/trigger-pack/r028-live-config.template.json")
cfg = json.loads(T.read_text())
EXPECT = {"eira_az3": "send-use2-az3.eiranodes.dev", "blockrazor_us": "robinhood.blockrazor.io", "rh_official": "rpc.mainnet.chain.robinhood.com"}
for n, h in EXPECT.items():
    assert cfg["routes"][n]["endpoint"].split("/")[2] == h, f"route/host mismatch {n}"
# canonical = Alchemy key3 via bearer_file (tier-1 C005 #2: canonical host must differ from send routes; key never in config/argv/logs)
KEY3 = "/home/ubuntu/rh/secrets/alchemy_key3.bearer"
cfg["canonical_rpc"] = {"endpoint": "https://robinhood-mainnet.g.alchemy.com/v2", "auth": {"type": "bearer_file", "path": KEY3}}
def post(url, body):
    h = {"Content-Type": "application/json", "User-Agent": "rh-probe/1.0", "Authorization": "Bearer " + open(KEY3).read().strip()}
    r = urllib.request.Request(url, json.dumps(body).encode(), h)
    return json.load(urllib.request.urlopen(r, timeout=10))
raw = urllib.request.urlopen(urllib.request.Request("https://api.coinbase.com/v2/prices/ETH-USD/spot", headers={"User-Agent": "rh-probe/1.0"}), timeout=10).read()
asof = datetime.now(timezone.utc).isoformat()
(OUT / "eth-usd-coinbase.raw.json").write_bytes(raw); px = float(json.loads(raw)["data"]["amount"])
nonce = int(post(cfg["canonical_rpc"]["endpoint"], {"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionCount", "params": [cfg["eoa"], "pending"]})["result"], 16)
cfg.update(eth_usd=f"{px}", eth_usd_upper_bound=f"{round(px * 1.1, 4)}", eth_usd_sha256=hashlib.sha256(raw).hexdigest(),
           eth_usd_asof_utc=asof, usd_source="Coinbase ETH-USD spot; raw evidence: eth-usd-coinbase.raw.json",
           starting_nonce=nonce, trigger_source="timed", timed_lead_mode="rotate", timed_leads_ms=[0, 50, 100, 200],
           timed_min_lead_s=3.0, route_arms=["eira_az3"],
           timed_schedule_path="/home/ubuntu/ohio_research/c109/predicted_times.jsonl")
(OUT / "r028-live-config.json").write_text(json.dumps(cfg, indent=2) + "\n")
print(json.dumps({"out": str(OUT), "eth_usd": px, "starting_nonce": nonce, "canonical": cfg["canonical_rpc"]["endpoint"],
                  "routes": {n: r["endpoint"] for n, r in cfg["routes"].items()}, "config_sha256": hashlib.sha256((OUT / "r028-live-config.json").read_bytes()).hexdigest()}, indent=1))
