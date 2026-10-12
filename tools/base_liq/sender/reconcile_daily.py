#!/usr/bin/env python3
"""Read-only daily S1 ledger reconciliation against receipts and current balances."""
from __future__ import annotations
import argparse,datetime,json,sys,urllib.error,urllib.parse,urllib.request,ipaddress
from pathlib import Path
from s1_gates import S1GateError,SerializedEndpointGate,realized_profit_from_receipt

UA="c112-s1-reconcile/1.0"
def rpc(url,method,params,timeout=15):
    body=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode()
    req=urllib.request.Request(url,body,{"Content-Type":"application/json","User-Agent":UA})
    with urllib.request.urlopen(req,timeout=timeout) as response: data=json.loads(response.read())
    if "error" in data:raise RuntimeError(f"RPC {method} returned error")
    return data["result"]
def token_balance(raw:str)->int:return int(raw,16)
def gated(gate,fn):
    # Retry transient errors with the gate's capped exponential delay; 4xx is terminal.
    for attempt in range(6):
        try:return gate.call(fn)
        except S1GateError:raise
        except Exception:
            if attempt==5:raise
def reconcile_rows(results:list[dict],fees:list[dict],day:str,contract:str,decimals:dict[str,int],prices:dict[str,float],eth_usd:float=0,
                   window_id:str|None=None)->dict:
    fee_map={x["tx_hash"].lower():x for x in fees}; rows=[];unknown=[]
    for row in results:
        if window_id:
            if row.get("crash_tier_window_id")!=window_id:continue
        elif row.get("utc_day")!=day:continue
        fee=fee_map.get(row["tx_hash"].lower())
        receipt=row.get("receipt")
        if fee is None or not receipt:unknown.append(row["tx_hash"]);continue
        token=str(row.get("loan_token","" )).lower()
        if int(row.get("status",1))!=0 and (token not in decimals or token not in prices):
            unknown.append(row["tx_hash"]);continue
        profit=0.0 if int(row.get("status",1))==0 else realized_profit_from_receipt(
            row.get("receipt",{}),contract,decimals.get(token,18),prices.get(token,0))
        if profit is None:unknown.append(row["tx_hash"]);continue
        fee_cost=float(fee["cost_usd"]);chain_cost=None
        if all(k in receipt for k in ("gasUsed","effectiveGasPrice")):
            gas=int(receipt["gasUsed"],16);effective=int(receipt["effectiveGasPrice"],16)
            l1=int(receipt.get("l1Fee","0x0"),16)
            if eth_usd>0:chain_cost=(gas*effective+l1)/1e18*eth_usd
        rows.append({"tx_hash":row["tx_hash"],"status":int(row["status"]),"profit_usd":profit,
                     "gas_cost_usd":chain_cost if chain_cost is not None else fee_cost,
                     "fee_ledger_delta_usd":None if chain_cost is None else fee_cost-chain_cost,
                     "net_usd":profit-(chain_cost if chain_cost is not None else fee_cost)})
    result={"utc_day":day,"transactions":rows,"unknown":unknown,
            "net_pnl_usd":sum(x["net_usd"] for x in rows) if not unknown else None,
            "reconciled":not unknown}
    if window_id:result["crash_window_id"]=window_id
    return result
def main()->int:
    ap=argparse.ArgumentParser();ap.add_argument("--config",type=Path,required=True);ap.add_argument("--work-dir",type=Path,required=True)
    ap.add_argument("--day",default=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    ap.add_argument("--window",help="reconcile only crash-tier transactions from this authorized window ID");a=ap.parse_args()
    cfg=json.loads(a.config.read_text());url=cfg["rpc_endpoints"][0];gate=SerializedEndpointGate()
    rpc_timeout=600 if cfg.get("anvil_rehearsal") is True else 15
    def rpc_request(method,params):return rpc(url,method,params,timeout=rpc_timeout)
    parsed=urllib.parse.urlparse(url)
    if cfg.get("anvil_rehearsal") is True:
        try: is_loopback=parsed.hostname is not None and ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError: is_loopback=parsed.hostname=="localhost"
        if parsed.scheme!="http" or not is_loopback or parsed.hostname not in {x.lower() for x in cfg["live_endpoint_hosts"]}:
            raise RuntimeError("Anvil rehearsal RPC must be allowlisted loopback HTTP")
    elif parsed.scheme!="https" or parsed.hostname not in {x.lower() for x in cfg["live_endpoint_hosts"]}:raise RuntimeError("RPC HTTPS/host gate failed")
    if int(gated(gate,lambda:rpc_request("eth_chainId",[])),16)!=8453:raise RuntimeError("RPC chain is not Base")
    result_path=a.work_dir/"results.jsonl";fee_path=a.work_dir/"fees.jsonl"
    results=[json.loads(x) for x in result_path.read_text().splitlines() if x.strip()] if result_path.exists() else []
    fees=[json.loads(x) for x in fee_path.read_text().splitlines() if x.strip()] if fee_path.exists() else []
    for row in results:
        selected=(row.get("crash_tier_window_id")==a.window) if a.window else row.get("utc_day")==a.day
        if selected and row.get("tx_hash"):
            row["receipt"]=gated(gate,lambda h=row["tx_hash"]:rpc_request("eth_getTransactionReceipt",[h])) or {}
    out=reconcile_rows(results,fees,a.day,cfg["contract_address"],cfg["loan_token_decimals_by_address"],cfg["loan_token_usd_by_address"],float(cfg["eth_usd"]),a.window)
    wallet=cfg.get("wallet_address") or cfg.get("hot_wallet")
    out["wallet_eth_wei"]=str(int(gated(gate,lambda:rpc_request("eth_getBalance",[wallet,"latest"])),16)) if wallet else None
    token_balances={}
    for address in [cfg["contract_address"],wallet] if wallet else [cfg["contract_address"]]:
        token_balances[address]={}
        for token in cfg["loan_token_addresses"]:
            token_call={"to":token,"data":"0x70a08231"+"0"*24+address.lower().removeprefix("0x")}
            raw=gated(gate,lambda c=token_call:rpc_request("eth_call",[c,"latest"]))
            token_balances[address][token]=str(token_balance(raw))
    out["token_balances_raw"]=token_balances
    baseline=a.work_dir/f"opening_balances-{a.day}.json"
    out["opening_balances"]=json.loads(baseline.read_text()) if baseline.exists() else None
    if out["opening_balances"]:
        opening=out["opening_balances"]
        deltas={"wallet_eth_wei":str(int(out["wallet_eth_wei"])-int(opening["wallet_eth_wei"]))}
        old=opening.get("token_balances_raw",{});new=token_balances
        for who,current in new.items():
            deltas[who]={token:str(int(value)-int(old.get(who,{}).get(token,"0"))) for token,value in current.items()}
        out["balance_deltas_raw"]=deltas;out["balance_delta_status"]="available"
    else:out["balance_delta_status"]="UNKNOWN: opening balance snapshot missing"
    print(json.dumps(out,sort_keys=True));return 0 if out["reconciled"] else 2
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as exc:print(json.dumps({"status":"stopped","reason":f"{type(exc).__name__}: {exc}"}),file=sys.stderr);raise SystemExit(1)
