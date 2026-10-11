#!/usr/bin/env python3
"""Bounded, resumable Morpho GraphQL liquidation census (read-only)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

URL = "https://api.morpho.org/graphql"
CHAINS = ["Ethereum", "Base", "RH", "HyperEVM", "World", "Monad", "Arc", "Katana", "Arbitrum", "Polygon", "Unichain", "OP", "Stable", "Tempo"]
QUERY = """query Liquidations($first:Int!,$skip:Int!,$where:MarketTransactionFilters!){marketTransactions(first:$first,skip:$skip,orderBy:Timestamp,orderDirection:Asc,where:$where){items{chain{id network} txHash timestamp blockNumber txIndex logIndex type user{address} data{__typename ... on MarketTransactionLiquidationData{liquidator repaidAssets seizedAssets}} market{marketId lltv collateralAsset{address symbol name decimals} loanAsset{address symbol name decimals price{usd timestamp}}}} pageInfo{countTotal count limit skip}}}"""
S = Decimal("1e18")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Collector:
    def __init__(self, out: Path, budget: int, timeout: int = 15):
        self.out, self.budget, self.timeout = out, budget, timeout
        self.out.mkdir(parents=True, exist_ok=True)
        self.ledger = self.out / "request_ledger.jsonl"
        self.checkpoint = self.out / "checkpoint.json"
        ledger_rows = self.ledger.read_text().splitlines() if self.ledger.exists() else []
        self.requests = len(ledger_rows)
        self.last_req = 0.0
        if ledger_rows:
            try:
                last_post = json.loads(ledger_rows[-1])["post_utc"]
                elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(last_post)).total_seconds()
                self.last_req = time.monotonic() - max(0.0, elapsed)
            except (KeyError, ValueError, TypeError):
                self.last_req = time.monotonic()
        self.stopped_429 = False

    def request(self, query: str, variables: dict, label: str):
        if self.requests >= self.budget:
            raise RuntimeError("HTTP_BUDGET_EXHAUSTED")
        delay = 1.0 - (time.monotonic() - self.last_req)
        if delay > 0:
            time.sleep(delay)
        rid = str(uuid.uuid4())
        body = json.dumps({"query": query, "variables": variables}, separators=(",", ":")).encode()
        req = Request(URL, data=body, headers={"Content-Type": "application/json", "X-Request-ID": rid}, method="POST")
        pre = datetime.now(timezone.utc).isoformat()
        code, raw, error = None, b"", None
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                code, raw = resp.status, resp.read()
        except HTTPError as e:
            code, raw = e.code, e.read()
        except (URLError, TimeoutError, OSError) as e:
            error = type(e).__name__ + ": " + str(e)
        post = datetime.now(timezone.utc).isoformat()
        self.last_req = time.monotonic()
        self.requests += 1
        raw_name = f"raw_{self.requests:05d}_{label}.json"
        (self.out / raw_name).write_bytes(raw)
        with self.ledger.open("a") as f:
            f.write(json.dumps({"request_id": rid, "label": label, "pre_utc": pre, "post_utc": post,
                                "http_code": code, "raw_file": raw_name, "raw_body_sha256": sha(raw),
                                "query": query, "variables": variables, "error": error}, sort_keys=True)+"\n")
        if code == 429:
            self.stopped_429 = True
            raise RuntimeError("HTTP_429_STOP")
        if code != 200 or error:
            raise RuntimeError(f"HTTP_FAILURE:{code}:{error}")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as e:
            raise RuntimeError("INVALID_JSON") from e
        if payload.get("errors"):
            raise RuntimeError("GRAPHQL_ERRORS:" + json.dumps(payload["errors"])[:500])
        return payload

    def save_checkpoint(self, state):
        tmp = self.checkpoint.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True))
        os.replace(tmp, self.checkpoint)


def normalize_event(x):
    d = x.get("data") or {}
    a = (x.get("market") or {}).get("loanAsset") or {}
    lltv = Decimal(str((x.get("market") or {}).get("lltv") or "0"))
    if lltv > 1:
        lltv /= S
    repaid = Decimal(str(d.get("repaidAssets"))) if d.get("repaidAssets") is not None else None
    decimals = Decimal(str(a.get("decimals"))) if a.get("decimals") is not None else None
    price_obj = a.get("price") or {}
    price = Decimal(str(price_obj.get("usd"))) if price_obj.get("usd") is not None else None
    collateral = (x.get("market") or {}).get("collateralAsset") or {}
    repaid_tokens = repaid / (Decimal(10) ** decimals) if repaid is not None and decimals is not None else None
    gross = None
    if repaid_tokens is not None and price is not None and lltv > 0:
        lif = min(Decimal("1.15"), Decimal(1) / (Decimal("0.3") * lltv + Decimal("0.7")))
        gross = repaid_tokens * price * (lif - 1)
    chain = x.get("chain") or {}
    return {"chain_id": chain.get("id"), "chain_network": chain.get("network"), "txhash": x.get("txHash"),
            "event_id": x.get("logIndex"), "timestamp": x.get("timestamp"), "block": x.get("blockNumber"),
            "tx_index": x.get("txIndex"), "liquidator": d.get("liquidator"), "borrower": (x.get("user") or {}).get("address"),
            "repaid_raw": str(repaid) if repaid is not None else None, "seized_raw": d.get("seizedAssets"),
            "decimals": str(decimals) if decimals is not None else None,
            "price_usd_snapshot": str(price) if price is not None else None, "price_timestamp": price_obj.get("timestamp"), "lltv": str(lltv),
            "market_id": (x.get("market") or {}).get("marketId"), "collateral_asset": collateral.get("address"), "collateral_symbol": collateral.get("symbol"), "collateral_name": collateral.get("name"), "loan_asset": a.get("address"), "loan_symbol": a.get("symbol"), "loan_name": a.get("name"),
            "repaid_tokens": str(repaid_tokens) if repaid_tokens is not None else None,
            "gross_usd_estimate": str(gross) if gross is not None else None,
            "accident_class": "UNKNOWN", "dedup_key": f"{chain.get('id')}:{str(x.get('txHash')).lower()}:{x.get('logIndex')}"}


def write_derived(out: Path, events: list[dict], chains: list[dict], start: int, end: int, covered_ids: set[int]):
    unique = {e["dedup_key"]: e for e in events}
    events = sorted(unique.values(), key=lambda e: (int(e["timestamp"] or 0), int(e["chain_id"] or 0), e["dedup_key"]))
    ledger={}
    if (out/"request_ledger.jsonl").exists():
        ledger={x["raw_file"]:x["raw_body_sha256"] for x in (json.loads(line) for line in (out/"request_ledger.jsonl").read_text().splitlines())}
    raw_index={}
    for raw_name,raw_sha in ledger.items():
        raw_path=out/raw_name
        try: payload=json.loads(raw_path.read_bytes())
        except (OSError,json.JSONDecodeError): continue
        page=(((payload.get("data") or {}).get("marketTransactions") or {}).get("items") or [])
        for item in page:
            chain_id=(item.get("chain") or {}).get("id")
            key=f"{chain_id}:{str(item.get('txHash')).lower()}:{item.get('logIndex')}"
            raw_index[key]={"source_raw_file":raw_name,"source_raw_sha256":raw_sha}
    for e in events:
        e.update(raw_index.get(e["dedup_key"],{"source_raw_file":"UNKNOWN","source_raw_sha256":"UNKNOWN"}))
    (out/"raw_event_index.jsonl").write_text("".join(json.dumps({"dedup_key":e["dedup_key"],"source_raw_file":e["source_raw_file"],"source_raw_sha256":e["source_raw_sha256"]},sort_keys=True)+"\n" for e in events))
    (out / "events_rawall.jsonl").write_text("".join(json.dumps(e, sort_keys=True)+"\n" for e in events))
    # Exclusion view intentionally equals rawall until primary event evidence supports a specific exclusion.
    (out / "events_exclusion_view.jsonl").write_text("".join(json.dumps(e, sort_keys=True)+"\n" for e in events))
    daily = defaultdict(lambda: {"count": 0, "gross": Decimal(0), "gross_known": 0, "gross_unknown": 0, "liquidators": Counter(), "tx_indices": Counter()})
    total_by_day = defaultdict(Decimal)
    for e in events:
        day = datetime.fromtimestamp(int(e["timestamp"]), timezone.utc).strftime("%Y-%m-%d") if e["timestamp"] else "UNKNOWN"
        d = daily[(int(e["chain_id"] or -1), day)]; d["count"] += 1
        if e["gross_usd_estimate"] is not None:
            value = Decimal(e["gross_usd_estimate"]); d["gross"] += value; d["gross_known"] += 1; total_by_day[int(e["chain_id"] or -1)] += value
        else: d["gross_unknown"] += 1
        if e["liquidator"]: d["liquidators"][e["liquidator"].lower()] += 1
        if e["tx_index"] is not None: d["tx_indices"][str(e["tx_index"])] += 1
    with (out / "daily_series.csv").open("w") as f:
        w = csv.writer(f); w.writerow(["chain_id", "chain", "date_utc", "coverage", "events", "gross_usd_estimate", "top3_day_share_of_chain_gross", "liquidator_count", "top1_liquidator_event_share", "top3_liquidator_event_share", "tx_index_distribution_json", "accident_category"])
        known_ids = {int(c["id"]): c.get("network") for c in chains if c.get("id") is not None}
        for cid in sorted(known_ids):
            first_day = datetime.fromtimestamp(start, timezone.utc).date()
            last_day = datetime.fromtimestamp(end, timezone.utc).date()
            days = [(first_day + timedelta(days=i)).isoformat() for i in range((last_day-first_day).days+1)]
            ranked = sorted(((day, daily[(cid, day)]["gross"]) for day in days), key=lambda z:z[1], reverse=True)
            denom = total_by_day[cid]
            chain_unknown = any(k[0] == cid and v["gross_unknown"] for k,v in daily.items())
            top3share = sum((g for _,g in ranked[:3]), Decimal(0)) / denom if denom and not chain_unknown else None
            for day in days:
                d = daily[(cid, day)]; lc = d["liquidators"]; n = sum(lc.values())
                gross_out = str(d["gross"]) if d["count"] == d["gross_known"] and d["count"] else ("0" if d["count"] == 0 and cid in covered_ids else "UNKNOWN")
                day_start=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
                edge=day_start < start or day_start+86400 > end
                coverage=("covered_partial_window_edge" if edge else "covered") if cid in covered_ids else "UNKNOWN"
                w.writerow([cid, known_ids[cid], day, coverage, d["count"], gross_out, str(top3share) if top3share is not None else "UNKNOWN", len(lc), str(max(lc.values())/n) if n else "UNKNOWN", str(sum(sorted(lc.values(),reverse=True)[:3])/n) if n else "UNKNOWN", json.dumps(d["tx_indices"],sort_keys=True), "UNKNOWN"])
    candidates=[]
    for e in events:
        ts=int(e["timestamp"] or 0)
        dt=datetime.fromtimestamp(ts,timezone.utc)
        token_text=" ".join(str(e.get(k) or "") for k in ("collateral_symbol","collateral_name","loan_symbol","loan_name")).lower()
        if e["chain_id"]==8453 and dt.date().isoformat()=="2026-10-09" and (("rss" in token_text and "usdc" in token_text) or "rss" in token_text):
            candidates.append({"candidate":"Base_2026-10-09_RSS_USDC","dedup_key":e["dedup_key"],"collateral_symbol":e.get("collateral_symbol"),"loan_symbol":e.get("loan_symbol"),"market_id":e.get("market_id"),"source_raw_file":e.get("source_raw_file"),"source_raw_sha256":e.get("source_raw_sha256"),"reason":"Original GraphQL event retained; not excluded without independent primary evidence."})
        if e["chain_id"]==1 and dt.date().isoformat()=="2026-08-25" and ("pt" in token_text or "reusd" in token_text):
            candidates.append({"candidate":"Ethereum_2026-08-25_PT_reUSD","dedup_key":e["dedup_key"],"collateral_symbol":e.get("collateral_symbol"),"loan_symbol":e.get("loan_symbol"),"market_id":e.get("market_id"),"source_raw_file":e.get("source_raw_file"),"source_raw_sha256":e.get("source_raw_sha256"),"reason":"Date/token string match only; candidate remains unverified."})
    (out/"anomaly_candidates.json").write_text(json.dumps(candidates,indent=2,sort_keys=True)+"\n")


def write_manifest(out: Path, state: dict):
    files=[]
    for path in sorted(out.iterdir()):
        if path.is_file() and path.name not in {"manifest.json", "checkpoint.tmp", "stdout.log"}:
            data=path.read_bytes()
            files.append({"path":path.name,"bytes":len(data),"sha256":sha(data)})
    manifest={"collector":"tools/onchain_research/gen_ga_morpho_wave.py","endpoint":URL,
              "window_start_utc":state["window_start_utc"],"window_end_utc":state["window_end_utc"],
              "requested_chains":CHAINS,"official_chain_catalog":state.get("all_chains",[]),
              "done_chain_ids":state.get("done_chains",[]),"page_proofs":state.get("page_proofs",{}),
              "unknown_chains":state.get("unknown_chains",[]),"http_requests_total":state.get("http_requests"),
              "status":state.get("status"),"files":files}
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n")


def main():
    p=argparse.ArgumentParser(); p.add_argument("--out", required=True); p.add_argument("--budget", type=int, default=2500); p.add_argument("--page-size",type=int,default=1000); p.add_argument("--resume",action="store_true"); p.add_argument("--refresh",action="store_true",help="refetch same frozen window with current query fields"); p.add_argument("--refresh-schema",action="store_true",help="refresh and persist focused GraphQL introspection"); p.add_argument("--until-utc",help="stop collector after ISO timestamp")
    a=p.parse_args(); out=Path(a.out); c=Collector(out,a.budget)
    now=datetime.now(timezone.utc).replace(microsecond=0); start_dt=now-timedelta(days=90); end=int(now.timestamp()); start=int(start_dt.timestamp())
    state=json.loads(c.checkpoint.read_text()) if a.resume and c.checkpoint.exists() else {"window_start_utc":start_dt.isoformat(),"window_end_utc":now.isoformat(),"window_start_ts":start,"window_end_ts":end,"done_chains":[],"offsets":{},"events":[],"chain_catalog":[],"status":"running","http_requests":0}
    start=int(state["window_start_ts"]); end=int(state["window_end_ts"])
    if a.refresh:
        state["done_chains"]=[]; state["offsets"]={}; state["page_proofs"]={}; state["status"]="running"
    if not state.get("chain_catalog"):
        introspection="{ chains { id network } }"
        catalog=c.request(introspection,{},"chains")["data"]["chains"]
        state["chain_catalog"]=[x for x in catalog if x.get("network") in CHAINS or x.get("network","").lower() in [s.lower() for s in CHAINS]]
        # record all catalog for explicit UNKNOWN mapping; query only exact requested networks.
        state["all_chains"]=catalog
    if a.refresh_schema or not state.get("schema_verified"):
        iq="""{ queryType:__type(name:\"Query\"){name fields{name args{name type{kind name ofType{kind name ofType{kind name}}}}}} filters:__type(name:\"MarketTransactionFilters\"){name inputFields{name type{kind name ofType{kind name ofType{kind name}}}}} cursor:__type(name:\"MarketTransactionCursorInput\"){name inputFields{name type{kind name ofType{kind name ofType{kind name}}}}} transaction:__type(name:\"MarketTransaction\"){name fields{name type{kind name ofType{kind name}}}} liquidation:__type(name:\"MarketTransactionLiquidationData\"){name fields{name type{kind name ofType{kind name}}}} asset:__type(name:\"Asset\"){name fields{name type{kind name ofType{kind name}}}} market:__type(name:\"Market\"){name fields{name type{kind name ofType{kind name}}}} }"""
        state["schema_verified"]=c.request(iq,{},"schema")["data"]
    aliases={"rh":"robinhood chain","world":"world chain","arbitrum":"arbitrum one","op":"op mainnet","tempo":"tempo mainnet"}
    by_name={x["network"].lower():x for x in state.get("all_chains",[])}
    wanted=[]
    unknown=[]
    for name in CHAINS:
        x=by_name.get(aliases.get(name.lower(),name).lower())
        if x: wanted.append(x)
        else: unknown.append({"name":name,"status":"UNKNOWN_NOT_IN_OFFICIAL_CATALOG"})
    state["unknown_chains"]=unknown
    for chain in wanted:
        cid=chain["id"]; key=str(cid)
        if key in state["done_chains"]: continue
        offset=int(state["offsets"].get(key,0))
        while True:
            if a.until_utc and datetime.now(timezone.utc)>=datetime.fromisoformat(a.until_utc.replace("Z","+00:00")):
                state.update(status="time_budget_stop",http_requests=c.requests); c.save_checkpoint(state); break
            where={"chainId_in":[cid],"type_in":["Liquidation"],"timestamp_gte":start,"timestamp_lte":end}
            vars={"first":a.page_size,"skip":offset,"where":where}
            try: payload=c.request(QUERY,vars,f"chain{cid}_offset{offset:09d}")
            except RuntimeError as e:
                state.update(status=str(e),http_requests=c.requests); c.save_checkpoint(state); raise
            page=payload["data"]["marketTransactions"]; items=page["items"]
            state["events"].extend(normalize_event(x) for x in items)
            pi=page["pageInfo"]; offset+=len(items); state["offsets"][key]=offset
            state.setdefault("page_proofs",{})[key]={"count_total":pi["countTotal"],"count_seen":offset,"last_timestamp":items[-1]["timestamp"] if items else None,"last_cursor":{"txHash":items[-1]["txHash"],"logIndex":items[-1]["logIndex"]} if items else None,"terminal":not items or offset>=pi["countTotal"]}
            state["http_requests"]=c.requests; c.save_checkpoint(state)
            if not items or offset>=pi["countTotal"]:
                state["done_chains"].append(key); c.save_checkpoint(state); break
        if state.get("status")=="time_budget_stop": break
    state["status"]="complete" if len(state["done_chains"])==len(wanted) else state.get("status","partial")
    state["http_requests"]=c.requests; c.save_checkpoint(state)
    write_derived(out,[e for e in state["events"]],state.get("all_chains",[]),int(state["window_start_ts"]),int(state["window_end_ts"]),{int(x) for x in state["done_chains"]})
    write_manifest(out,state)
    print(json.dumps({"status":state["status"],"window_start_utc":state["window_start_utc"],"window_end_utc":state["window_end_utc"],"chains_done":len(state["done_chains"]),"chains_requested":len(wanted),"events_dedup":len({e['dedup_key'] for e in state['events']}),"http_requests_total":c.requests,"budget":a.budget,"checkpoint":str(c.checkpoint)},sort_keys=True))

if __name__=="__main__":
    main()
