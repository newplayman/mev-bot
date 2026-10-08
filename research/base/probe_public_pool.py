"""Small, read-only Base public capability probe. Never probes OP."""
import json, os, time
from datetime import datetime, timezone
from pathlib import Path
from rpc_pool import Endpoint, RpcPool, RpcCallError, READ_METHODS

DATA = Path(os.environ.get("BASE_RESEARCH_DATA", "/Volumes/My Passport/Local-Migrations/base-research-data")) / "T-005"
DATA.mkdir(parents=True, exist_ok=True)
out = {"started_utc":datetime.now(timezone.utc).isoformat(), "scope":"Base only; no OP requests",
       "user_agent":"Mozilla/5.0 base-research/0.1", "probes":[]}
pool=RpcPool.from_env(ledger_path=Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json"),start_rps=.5)
eps=[e for e in pool.endpoints if e.chain=="base" and e.alias in
     {"base_public","base_publicnode","base_developer_access","base_tenderly"}]
# Capability probing explicitly opts into unknown methods; production routes stay conservative.
for ep in eps:
    ep.capabilities=set(READ_METHODS)
    ep.max_log_span=1_000_000 # probe ceiling only; production routing uses measured manifest values
    ep.archive=True # explicit probe-only archive request; success is recorded, not pre-assumed
def call(method, params=None, endpoint=None):
    t=time.monotonic()
    try: value=pool.call("base",method,params or [],timeout=6,retries=0,endpoint_alias=endpoint.alias if endpoint else None); row={"ok":True,"result":value}
    except RpcCallError as exc: row={"ok":False,"error":str(exc)}
    row.update({"method":method,"elapsed_ms":round((time.monotonic()-t)*1000,2)})
    if endpoint is not None: row["provider"]=endpoint.alias
    if method=="eth_getLogs" and params:
        try: row["span"]=int(params[0]["toBlock"],16)-int(params[0]["fromBlock"],16)+1
        except (KeyError,TypeError,ValueError): row["span"]=None
    if method=="eth_call" and params: row["block_tag"]=params[-1]
    out["probes"].append(row); return row.get("result")
factory="0x8557a9a33b573dc4403708c5a8746a52648374ea"
chains={}
for ep in eps:
    chains[ep.alias]=call("eth_chainId",endpoint=ep)
    head=call("eth_blockNumber",endpoint=ep)
    if head:
        h=int(head,16); ep.last_head=h
        ep.last_health_check=time.monotonic() # probe head establishes local gate baseline
        out.setdefault("head_samples",[]).append({"provider":ep.alias,"height":h,"observed_utc":datetime.now(timezone.utc).isoformat()})
        # Sparse bounded logs probe. A failure leaves capability unknown; never call it a limit.
        for span in (1,10,100,1000):
            lo=max(0,h-span+1)
            call("eth_getLogs",[{"address":factory,"fromBlock":hex(lo),"toBlock":hex(h)}],ep)
        call("eth_getTransactionReceipt",["0xbfe2cf67e115eb6596fb8085e83d44ceee2e6ffa970c5958e5423396830dba30"],ep)
        call("eth_call",[{"to":"0x4200000000000000000000000000000000000006","data":"0x313ce567"},hex(max(0,h-100000))],ep)
        call("debug_traceTransaction",["0xbfe2cf67e115eb6596fb8085e83d44ceee2e6ffa970c5958e5423396830dba30",{}],ep)
        call("trace_transaction",["0xbfe2cf67e115eb6596fb8085e83d44ceee2e6ffa970c5958e5423396830dba30"],ep)
out["chain_ids"]=chains
out["head_delta"]=(out["head_samples"][0]["height"]-out["head_samples"][1]["height"]) if len(out.get("head_samples",[]))==2 else None
# Interleaved polling records when each provider first reports a height. Poll interval is the error bound.
polls=[]
for _ in range(4):
    for ep in eps:
        value=call("eth_blockNumber",endpoint=ep)
        if value: polls.append({"provider":ep.alias,"height":int(value,16),"utc":datetime.now(timezone.utc).isoformat()})
out["head_polls"]=polls
by_height={}
for row in polls: by_height.setdefault(row["height"],{}).setdefault(row["provider"],row["utc"])
out["same_height_first_observed"]=[{"height":height,"observed":hits} for height,hits in by_height.items() if len(hits)>1]
intervals={}
for alias in {x["provider"] for x in polls}:
 ts=[datetime.fromisoformat(x["utc"]).timestamp() for x in polls if x["provider"]==alias]
 intervals[alias]=round(max((b-a for a,b in zip(ts,ts[1:])),default=0),3)
out["poll_interval_max_seconds"]=intervals
out["same_block_visibility_note"]="Observed timestamp deltas are polling bounds, not a sequencing guarantee; each endpoint's polling interval is the uncertainty bound."
# Use the shared pool REST path for Blockscout address logs; page only once.
try:
    body=pool.get_address_logs("base",factory,timeout=6)
    out["blockscout"]={"ok":True,"items":len(body.get("items",[])),"has_next_page":bool(body.get("next_page_params"))}
except Exception as exc: out["blockscout"]={"ok":False,"error":str(exc)}
# PublicNode WS is JSON-RPC; send only two read methods. Flashblocks below stays raw-frame only.
for method in ("eth_chainId","eth_blockNumber"):
    try:
        wsresult=pool.websocket_call("base","base_publicnode_ws",method,timeout=5)
        out.setdefault("publicnode_ws",[]).append({"method":method,"ok":True,"provider":wsresult["provider"],"result":wsresult["result"]})
    except Exception as exc:
        out.setdefault("publicnode_ws",[]).append({"method":method,"ok":False,"error":str(exc)})
# Flashblocks is a raw read-only first-frame attempt; no JSON-RPC subscription is sent.
try:
    ws_ep=Endpoint("base_flashblocks_ws","base","wss://mainnet.flashblocks.base.org/ws",rps=.5,monthly_cu_limit=None)
    frame=pool.websocket_first_frame(ws_ep,timeout=3,max_bytes=4096)
    out["flashblocks_ws"]={"ok":True,"first_frame_bytes":len(frame)}
except Exception as exc: out["flashblocks_ws"]={"ok":False,"error":str(exc)}
out["finished_utc"]=datetime.now(timezone.utc).isoformat()
(DATA/"public_probe.json").write_text(json.dumps(out,indent=2)+"\n")
cap_manifest={"generated_utc":out["finished_utc"],"probe_artifact":"/Volumes/My Passport/Local-Migrations/base-research-data/T-005/public_probe.json","chains":{"base":{}}}
for ep in eps:
    rows=[x for x in out["probes"] if x.get("provider")==ep.alias]
    successful={x["method"] for x in rows if x.get("ok")}
    log_spans=sorted({x["span"] for x in rows if x.get("method")=="eth_getLogs" and x.get("ok") and x.get("span")})
    archive_rows=[x for x in rows if x.get("method")=="eth_call"]
    cap_manifest["chains"]["base"][ep.alias]={"chain_id":chains.get(ep.alias),"capabilities":sorted(successful),
        "tested_log_spans":[x.get("span") for x in rows if x.get("method")=="eth_getLogs"],
        "successful_log_spans":log_spans,"max_supported_tested_log_span":max(log_spans) if log_spans else None,
        "archive":bool(archive_rows and archive_rows[-1].get("ok")),
        "archive_max_depth_blocks":100000 if archive_rows and archive_rows[-1].get("ok") else 0,
        "archive_probe_block_tag":archive_rows[-1].get("block_tag") if archive_rows else None,
        "trace_methods":{"debug_traceTransaction":next((x.get("error") or "success" for x in rows if x.get("method")=="debug_traceTransaction"),"not_tested"),
                         "trace_transaction":next((x.get("error") or "success" for x in rows if x.get("method")=="trace_transaction"),"not_tested")},
        "rps_limit":0.5,"evidence_state":"measured_low_rate_sample"}
(Path(__file__).with_name("public_rpc_capability_manifest.json")).write_text(json.dumps(cap_manifest,indent=2)+"\n")
pool.close()
print(json.dumps({"data_file":str(DATA/"public_probe.json"),"chain_ids":chains,"probe_count":len(out["probes"]),
                  "blockscout":out.get("blockscout"),"head_samples":out.get("head_samples"),
                  "visibility_samples":len(out.get("same_height_first_observed",[]))},indent=2))
