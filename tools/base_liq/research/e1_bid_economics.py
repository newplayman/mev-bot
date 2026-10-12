#!/usr/bin/env python3
"""Offline bid-cap economics for C112 using supplied C107/C1/C2 data only."""
from __future__ import annotations
import argparse, json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

XS=(Decimal("0.10"),Decimal("0.25"),Decimal("0.50"))
GWEI=Decimal(10)**9
WEI=Decimal(10)**18


def read_json(path:Path)->Any:
    with path.open(encoding="utf-8") as f:return json.load(f)
def read_jsonl(path:Path)->list[dict[str,Any]]:
    with path.open(encoding="utf-8") as f:return [json.loads(line) for line in f if line.strip()]
def dec(v:Any)->Decimal:
    if v is None:raise ValueError("missing numeric value")
    return Decimal(str(v))
def txkey(row:dict[str,Any],field="txhash")->str:
    return str(row.get(field) or "").lower()
def wei_from_gwei(v:Any)->int:
    # Data stores fee in gwei with up to 9 decimal places (wei precision).
    return int((dec(v)*GWEI).to_integral_value())

def load_crash_events(winners:list[dict],krows:list[dict],a4rows:list[dict])->tuple[list[dict],dict]:
    k_by_hash={txkey(r):r for r in krows if txkey(r)}
    a4_by_hash={txkey(r,"tx_hash"):r for r in a4rows if txkey(r,"tx_hash")}
    events=[]; counts=defaultdict(int); missing_k=missing_fee=excluded_other_k=0
    for w in winners:
        h=txkey(w)
        kr=k_by_hash.get(h)
        if kr is None:
            missing_k+=1
            continue
        try:k=int(kr["k"])
        except (TypeError,ValueError):
            missing_k+=1
            continue
        counts[f"k{k}"]+=1
        if k not in (0,1):
            excluded_other_k+=1
            continue
        # a4 is the more direct per-event k=0 fee/identity audit; winner receipt remains source of gas and gross.
        a4=a4_by_hash.get(h) if k==0 else None
        fee_gwei=(a4.get("priority_fee_gwei") if a4 else w.get("priority_fee_per_gas_gwei"))
        if fee_gwei is None:missing_fee+=1;continue
        gas=int(w.get("gas_used") or 0)
        ethpx=dec(w["eth_price_usd"])
        base_gwei=dec(w["base_fee_per_gas_gwei"])
        l1_usd=dec(w.get("l1_fee_usd") or 0)
        profit=dec(w["gross_bonus_usd"])
        tip_wei=wei_from_gwei(fee_gwei)+1
        tip_usd=Decimal(tip_wei)/WEI*gas*ethpx
        base_usd=base_gwei/GWEI*gas*ethpx
        total_cost=tip_usd+base_usd+l1_usd
        events.append({"event_id":h,"category":"crash","day":"2026-10-08","k":k,"source":"C107 gross bonus + receipt; a4 fee override for k0",
            "profit_usd":profit,"gas_used":gas,"eth_usd":ethpx,"base_fee_gwei":base_gwei,"l1_fee_usd":l1_usd,
            "required_priority_fee_wei":tip_wei,"priority_cost_usd":tip_usd,"total_gas_cost_at_threshold_usd":total_cost,
            "net_at_threshold_usd":profit-total_cost,"actual_priority_fee_gwei":dec(fee_gwei),"liquidator":w.get("liquidator"),
            "estimated_flashblock":w.get("estimated_flashblock")})
    return events,{"c107_rows":len(winners),"a4_k0_fee_rows":len(a4_by_hash),"k0_k1_found":counts.get("k0",0)+counts.get("k1",0),
        "k_counts":dict(counts),"missing_k_rows":missing_k,"excluded_other_k_rows":excluded_other_k,"missing_fee_rows":missing_fee}

def load_quiet_events(kresults:list[dict],exitnet:list[dict],crash_events:list[dict])->tuple[list[dict],dict]:
    # For quiet events the supplied receipt rows do not contain baseFee/priorityFee split.
    # Use empirical C107 winner fee thresholds by k as a transparent fee-rank proxy.
    fee_samples=defaultdict(list)
    for e in crash_events:fee_samples[e["k"]].append(e["required_priority_fee_wei"])
    k_by_hash={txkey(r):r for r in kresults if txkey(r)}
    events=[]; matched=0; filtered=defaultdict(int); seen=set()
    for x in exitnet:
        h=txkey(x)
        kr=k_by_hash.get(h)
        if not kr:continue
        matched+=1
        k=kr.get("k")
        day=str(x.get("day") or "UNKNOWN")
        if k not in (0,1):filtered["k_not_0_or_1"]+=1;continue
        if day=="2026-10-08":filtered["crash_date_excluded_from_quiet"]+=1;continue
        if h in seen:filtered["duplicate_txhash"]+=1;continue
        seen.add(h)
        # k=0 quiet exitnet observations are absent in the supplied data; don't fabricate a fee sample.
        samples=fee_samples.get(int(k),[])
        if not samples:filtered["no_same_k_fee_reference"]+=1;continue
        if x.get("exit_pre_gas_usd") is None or x.get("gas_used") is None or x.get("eth_px_usd") is None:
            filtered["missing_profit_gas_or_eth_price"]+=1;continue
        ethpx=dec(x["eth_px_usd"]); gas=int(x["gas_used"]); pre=dec(x["exit_pre_gas_usd"])
        # gas_usd is the historical full fee (base+tip+L1). Subtract it as a conservative
        # baseline, then subtract candidate tip cost. This may double-count the historical tip.
        historical_gas=dec(x.get("gas_usd") or 0)
        for j,fee_wei in enumerate(samples):
            tip=Decimal(fee_wei)/WEI*gas*ethpx
            events.append({"event_id":f"{h}:fee_sample_{j}","candidate_id":h,"category":"quiet","day":day,"k":int(k),
                "source":"C1/C2 candidate profit + empirical C107 same-k threshold sample",
                "profit_usd":pre,"gas_used":gas,"eth_usd":ethpx,"baseline_historical_gas_usd":historical_gas,
                "required_priority_fee_wei":fee_wei,"priority_cost_usd":tip,
                "total_gas_cost_at_threshold_usd":historical_gas+tip,
                "net_at_threshold_usd":pre-historical_gas-tip,"fee_sample_n":len(samples),
                "net_is_conservative_lower_bound":True})
    return events,{"c1_rows":len(kresults),"exitnet_rows":len(exitnet),"matched_by_txhash":matched,
        "quiet_candidate_fee_draw_rows":len(events),"unique_quiet_candidates":len(seen),"filtered":dict(filtered),
        "same_k_fee_sample_n":{str(k):len(v) for k,v in fee_samples.items()}}

def summarize(events:list[dict],observation_days:int)->dict[str,Any]:
    if observation_days<1:raise ValueError("observation_days must be positive")
    span_factor=Decimal(30)/Decimal(observation_days)
    out={}
    def scenario(group:list[dict],category:str,x:Decimal)->dict[str,Any]:
        if category=="quiet":
            by_candidate=defaultdict(list)
            for e in group:by_candidate[e["candidate_id"]].append(e)
            net_sum=Decimal(0); win_expected=Decimal(0)
            for draws in by_candidate.values():
                affordable=[e for e in draws if e["priority_cost_usd"]<=e["profit_usd"]*x]
                prob=Decimal(len(affordable))/Decimal(len(draws)) if draws else Decimal(0)
                win_expected+=prob
                if affordable:net_sum+=sum((e["net_at_threshold_usd"] for e in affordable),Decimal(0))/Decimal(len(draws))
            n_events=len(by_candidate)
        else:
            n_events=len(group);affordable=[e for e in group if e["priority_cost_usd"]<=e["profit_usd"]*x]
            win_expected=Decimal(len(affordable));net_sum=sum((e["net_at_threshold_usd"] for e in affordable),Decimal(0))
        return {"candidate_events":n_events,"wins_expected_or_observed":float(win_expected),
            "sample_net_usd":float(net_sum),"sample_frequency_monthly_net_usd":float(net_sum*span_factor),
            "observation_days":observation_days,"monthly_scale_factor":float(span_factor),
            "win_definition":"required priority fee cost <= x * pre-gas profit"}
    for category in ("quiet","crash"):
        group=[e for e in events if e["category"]==category]
        cat={}
        for x in XS:
            cat[f"x_{int(x*100)}"]=scenario(group,category,x)
        cat["by_k"]={}
        for k in (0,1):
            kgroup=[e for e in group if int(e["k"])==k]
            cat["by_k"][f"k{k}"]={f"x_{int(x*100)}":scenario(kgroup,category,x) for x in XS}
        out[category]=cat
    return out

def build_report(winners_path:Path,kdist_path:Path,a4_path:Path,kresults_path:Path,exitnet_path:Path,observation_days:int|None=None)->dict[str,Any]:
    winners=read_json(winners_path); kdist=read_json(kdist_path); a4=read_json(a4_path)
    kr=read_jsonl(kresults_path); ex=read_jsonl(exitnet_path)
    crash,crash_meta=load_crash_events(winners,kdist["per_liquidation"],a4["rows"])
    quiet,quiet_meta=load_quiet_events(kr,ex,crash)
    days=sorted({str(x.get("day")) for x in ex if x.get("day")})
    span=observation_days or ((int(days[-1][-2:])-int(days[0][-2:])+1) if days and days[0][:7]==days[-1][:7] else _calendar_span(days))
    return {"version":1,"method":"E1 bid-cap scenarios","x_values":[10,25,50],"observation_span_days":span,
        "sources":{"c107_winners":str(winners_path),"c107_k_distribution":str(kdist_path),"a4_k0":str(a4_path),"c1_k_results":str(kresults_path),"c2_exitnet":str(exitnet_path)},
        "crash_input":crash_meta,"quiet_input":quiet_meta,"results":summarize(crash+quiet,span),
        "assumptions":["Crash = C107 2026-10-08 wave. Gross bonus is used as pre-gas profit; swap exit slippage is not deducted, so crash profit is optimistic.",
          "Minimum crash bid = observed event priority fee + 1 wei; k0 priority fee is overridden from matching a4 row where present.",
          "Quiet candidates = C1/C2 txhash-matched k=0/1 events outside 2026-10-08; available rows are mostly k=1.",
          "Quiet fee threshold is a bootstrap from same-k C107 observed fees because quiet rows lack baseFee/priorityFee split; expected win counts can be fractional.",
          "Quiet net subtracts historical total gas and simulated priority bid; this is a conservative lower bound and can double-count historical tip.",
          "Monthly value is sample-frequency linearization over the exitnet first-to-last calendar-day span, not a forecast; one crash wave cannot establish crash frequency."]}

def _calendar_span(days:list[str])->int:
    from datetime import date
    return (date.fromisoformat(days[-1])-date.fromisoformat(days[0])).days+1 if days else 1

def main()->int:
    p=argparse.ArgumentParser();p.add_argument("--c107-winners",type=Path,required=True);p.add_argument("--c107-k-distribution",type=Path,required=True)
    p.add_argument("--a4-k0",type=Path,required=True);p.add_argument("--k-results",type=Path,required=True);p.add_argument("--exitnet",type=Path,required=True)
    p.add_argument("--output-dir",type=Path,required=True);p.add_argument("--observation-days",type=int)
    a=p.parse_args();a.output_dir.mkdir(parents=True,exist_ok=True)
    report=build_report(a.c107_winners,a.c107_k_distribution,a.a4_k0,a.k_results,a.exitnet,a.observation_days)
    summary=a.output_dir/"e1_summary.json"; events_path=a.output_dir/"e1_events.jsonl"
    summary.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    # Emit exact crash rows and candidate-level expected quiet outcomes; don't persist source secrets or raw RPC data.
    kdist=read_json(a.c107_k_distribution);crash,_=load_crash_events(read_json(a.c107_winners),kdist["per_liquidation"],read_json(a.a4_k0)["rows"])
    quiet,_=load_quiet_events(read_jsonl(a.k_results),read_jsonl(a.exitnet),crash)
    with events_path.open("w",encoding="utf-8") as f:
        for row in crash+quiet:f.write(json.dumps(row,default=str,sort_keys=True)+"\n")
    print(json.dumps({"status":"complete","crash_events":len(crash),"quiet_fee_draw_rows":len(quiet),"summary":str(summary),"events":str(events_path)},sort_keys=True));return 0
if __name__=="__main__":raise SystemExit(main())
