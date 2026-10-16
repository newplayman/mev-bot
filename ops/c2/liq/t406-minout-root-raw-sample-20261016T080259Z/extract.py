from pathlib import Path
import json,hashlib
p=Path("/data2/liq-minout-root-sample-20261016T080259Z");ex="0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe";tok="0x378a50eac56f45fb74e4ce7f1962dbca33515c14";pool="0xc2ab809642fc8bcb6e1efc9f9721a3c3f84b37f3"
records=[]
for f in sorted(p.glob("*-debug_traceCall-response.json")):
 req=json.loads(f.with_name(f.name.replace("response","request")).read_text());z=json.loads(f.read_text())["result"];calls=[]
 def walk(c):
  calls.append(c)
  for x in c.get("calls",[]):walk(x)
 walk(z)
 transfer=next(c for c in calls if c.get("type")=="CALL" and c.get("from","").lower()==pool and c.get("to","").lower()==tok and c.get("input","")[:10]=="0xa9059cbb" and c["input"][34:74]==ex[2:])
 gross=int(transfer["input"][74:138],16)
 balances=[int(c["output"],16)for c in calls if c.get("type")=="STATICCALL" and c.get("from","").lower()==ex and c.get("to","").lower()==tok and c.get("input","")[:10]=="0x70a08231" and c["input"][34:74]==ex[2:] and c.get("output")]
 assert len(balances)==2
 net=balances[1]-balances[0];loss=gross-net
 records.append({"block":int(req["params"][1],16),"response_sha256":hashlib.sha256(f.read_bytes()).hexdigest(),"source":str(f),"top_error":z.get("error"),"top_revertReason":z.get("revertReason"),"pool":pool,"token":tok,"gross_transfer_argument":gross,"recipient_balance_before":balances[0],"recipient_balance_after":balances[1],"net_within_reverted_trace":net,"withheld":loss,"withheld_bps":loss/gross*10000,"exact_floor_3_percent":loss==gross*3//100,"final_WETH_realized":"UNKNOWN_REVERTED_CALL"})
rows=[]
for line in Path("/data2/liq-v31c-stop-evidence-20261016T074419Z/run/nodestate-events.jsonl").open():
 z=json.loads(line)
 if z.get("cycle_found"):rows.append(z)
mins=[z for z in rows if "MIN_OUT"in z.get("reason","")]
cnt=sum(any(tok in [l.get("token_in","").lower(),l.get("token_out","").lower()]for l in z.get("discovery",{}).get("legs",[]))for z in mins)
print(json.dumps({"trace_sample":records,"population":{"candidates":len(rows),"MIN_OUT":len(mins),"MIN_OUT_routes_containing_token":cnt},"scope":"3 diagnostic rebuilt calls, not original calldata exact reproduction; minOut=0 changed; reverted trace only, not profit","new_rpc":6},indent=2))
