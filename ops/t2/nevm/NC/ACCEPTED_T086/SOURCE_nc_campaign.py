"""N-C only offline accounting for windows and cached census results.

All figures are evidence-backed lower/upper bounds. Missing fee components and
incomplete receipt coverage remain UNKNOWN; this module performs no networking.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import argparse
from pathlib import Path


def fee_wei(receipt: dict, require_l1: bool = False) -> int | None:
    """Fee observable from receipt; None means at least one required field is absent."""
    if not all(k in receipt and receipt[k] is not None for k in ("gasUsed", "effectiveGasPrice")):
        return None
    l1 = receipt.get("l1Fee")
    if require_l1 and l1 is None:
        return None
    return int(receipt["gasUsed"], 16) * int(receipt["effectiveGasPrice"], 16) + int(l1 or "0x0", 16)


def failure_fees(receipts: list[dict], actors: set[str], require_l1: bool = False,
                 scan_complete: bool = False, other_fee_complete: bool = False) -> dict:
    selected = [r for r in receipts if (r.get("from") or "").lower() in actors and
                str(r.get("status", "")).lower() in ("0x0", "0", "false")]
    vals = [fee_wei(r, require_l1) for r in selected]
    known = sum(v for v in vals if v is not None)
    return {"failed_count": len(selected), "known_fee_wei": known,
            "unknown_fee_count": sum(v is None for v in vals),
            "complete": scan_complete and other_fee_complete and all(v is not None for v in vals),
            "coverage": "COMPLETE" if scan_complete and other_fee_complete and all(v is not None for v in vals) else "PARTIAL_OR_NO_FAILURE_EVIDENCE"}


def window_net(success_rows: list[dict], receipts: list[dict], native_usd: float | None,
               require_l1: bool = False) -> dict:
    actors = {str(r.get("from", "")).lower() for r in success_rows}
    fees = failure_fees(receipts, actors, require_l1)
    success = sum(float(r["net_usd"]) for r in success_rows if r.get("net_usd") is not None)
    fee_usd = fees["known_fee_wei"] / 1e18 * native_usd if native_usd is not None else None
    return {"success_net_usd": success, "failed_fee_usd_known": fee_usd,
            "actor_set": sorted(actors), "failure_coverage": fees["coverage"],
            "unknown_failed_fee_count": fees["unknown_fee_count"],
            "partial_net_upper_usd": success - fee_usd if fee_usd is not None else None,
            "net_usd": success - fee_usd if fees["complete"] and fee_usd is not None else None}


def trimmed_day(success_rows: list[dict], receipts: list[dict], native_usd: float | None,
                require_l1: bool = False, scan_complete: bool = False,
                other_fee_complete: bool = False) -> dict:
    """One global daily trim, then subtract same-window failures for all observed actors."""
    rows = [r for r in success_rows if r.get("net_usd") is not None]
    ranked = sorted(rows, key=lambda r: float(r["net_usd"]), reverse=True)
    kept = ranked[3:]
    actors = {str(r.get("from", "")).lower() for r in rows}
    actors.update(str(r.get("from", "")).lower() for r in receipts if r.get("from"))
    fees = failure_fees(receipts, actors, require_l1, scan_complete, other_fee_complete)
    success_net = sum(float(r["net_usd"]) for r in kept)
    fee_usd = fees["known_fee_wei"] / 1e18 * native_usd if native_usd is not None else None
    signer_net = collections.Counter()
    for r in rows:
        signer_net[str(r.get("from", "UNKNOWN")).lower()] += float(r["net_usd"])
    fee_by_signer = collections.Counter()
    for receipt in receipts:
        actor = str(receipt.get("from", "")).lower()
        if actor in actors and str(receipt.get("status", "")).lower() in ("0x0", "0", "false"):
            f = fee_wei(receipt, require_l1)
            if f is not None and native_usd is not None:
                fee_by_signer[actor] += f / 1e18 * native_usd
    signer_rank = sorted(((actor, amount-fee_by_signer[actor]) for actor, amount in signer_net.items()), key=lambda x: -x[1])
    return {"success_tx_count": len(rows), "trimmed_tx_count": len(kept),
            "globally_trimmed_success_net_usd": success_net,
            "all_actor_failed_fee_usd_known": fee_usd,
            "trimmed_net_usd": success_net - fee_usd if fees["complete"] and fee_usd is not None else None,
            "partial_trimmed_net_upper_usd": success_net - fee_usd if fee_usd is not None and other_fee_complete else None,
            "observed_known_cost_adjusted_partial_usd": success_net - fee_usd if fee_usd is not None else None,
            "failure_coverage": fees["coverage"], "unknown_failed_fee_count": fees["unknown_fee_count"],
            "top3_tx": [r.get("tx") for r in ranked[:3]],
            "top1_signer_share": _top1_signer_share(rows),
            "signer_net_ranking_after_failed_fee": signer_rank}


def _top1_signer_share(rows: list[dict]) -> float | None:
    totals = collections.Counter()
    for r in rows:
        totals[str(r.get("from", "UNKNOWN")).lower()] += max(float(r.get("gross_usd") or 0), 0)
    denom = sum(totals.values())
    return max(totals.values()) / denom if denom > 0 else None


def dedupe_day_rows(window_rows: list[list[dict]]) -> list[dict]:
    seen=set(); out=[]
    for rows in window_rows:
        for row in rows:
            tx=row.get("tx")
            if not tx or tx in seen:continue
            seen.add(tx);out.append(row)
    return out


def record_request(ledger_path: Path, limit: int) -> int:
    """Durably charge one attempted request before it is sent; return updated total."""
    try: state=json.loads(ledger_path.read_text())
    except (OSError,ValueError): state={"requests_used":0}
    used=int(state.get("requests_used",0))
    if used>=limit: raise RuntimeError("request_budget_exhausted")
    state["requests_used"]=used+1
    ledger_path.parent.mkdir(parents=True,exist_ok=True)
    tmp=ledger_path.with_suffix(ledger_path.suffix+".part")
    tmp.write_text(json.dumps(state)+"\n");tmp.replace(ledger_path)
    return used+1


def window_budget_allows(now_epoch: float, deadline_epoch: float, requests_used: int,
                         request_limit: int, bytes_used: int, byte_limit: int) -> bool:
    return now_epoch < deadline_epoch and requests_used < request_limit and bytes_used < byte_limit


def evaluate_registered_window(kind: str, observed_hours: float, expected_hours: float,
                               rows: list[dict], failure_coverage: str,
                               value_coverage: str, trimmed_net_usd: float | None,
                               top1_share: float | None) -> dict:
    """Judge only observed/pre-registered coverage. Short valid strata aren't 24h proof."""
    n = len(rows)
    reasons = []
    if observed_hours <= 0: reasons.append("nonpositive_observed_hours")
    if n < 20: reasons.append("DEGENERATE:priced_n<20")
    gross = sum(float(r.get("gross_usd") or 0) for r in rows)
    if gross <= 1e-9: reasons.append("DEGENERATE:gross_denominator<=1e-9")
    if top1_share is None: reasons.append("DEGENERATE:top1_denominator<=0")
    if reasons:
        return {"status": "DEGENERATE", "excluded_from_total": True, "reasons": reasons}
    if value_coverage != "COMPLETE" or failure_coverage != "COMPLETE" or trimmed_net_usd is None:
        return {"status": "UNKNOWN_PARTIAL", "excluded_from_total": True,
                "reasons": ["value_or_failure_coverage_incomplete"]}
    hourly = trimmed_net_usd / observed_hours
    daily = hourly * 24
    if hourly <= 6.6 or top1_share >= .60:
        return {"status": "STOP", "excluded_from_total": False,
                "trimmed_hourly_net_usd": hourly, "top1_signer_share": top1_share,
                "reasons": [x for x, yes in (("trimmed_hourly_net<=6.6", hourly <= 6.6),
                          ("top1_signer_share>=0.60", top1_share >= .60)) if yes]}
    if kind == "gnosis_utc_day" and observed_hours >= 24 and expected_hours >= 24 and daily >= 500:
        return {"status": "PASS", "excluded_from_total": False,
                "trimmed_daily_net_usd": daily, "top1_signer_share": top1_share,
                "reasons": ["registered_complete_day_thresholds_met"]}
    if kind == "base_six_strata":
        return {"status": "SAMPLED_STRATA", "excluded_from_total": True,
                "projected_daily_net_usd": daily,
                "projection_range_usd": [daily * .5, daily * 1.5],
                "reasons": ["six_preregistered_hours_are_not_full_day_coverage"]}
    if kind == "arc_six_hours":
        return {"status": "OBSERVED_6H", "excluded_from_total": True,
                "projected_daily_net_usd": daily,
                "reasons": ["six_hour_observation_is_not_full_day_coverage"]}
    return {"status": "INDETERMINATE", "excluded_from_total": True,
            "reasons": ["registered_window_does_not_support_full_day_gate"]}


def load_result(path: Path) -> dict:
    return json.loads(path.read_text())


def write_campaign_result(data_dir: Path, output: Path) -> dict:
    """Compile completed window metadata without converting missing values to zero."""
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.exists():
        result = {"status": "UNKNOWN", "reason": "manifest_missing"}
    else:
        manifest = load_result(manifest_path)
        rows = []; loaded=[]
        for w in manifest.get("completed", []):
            rp = w.get("result")
            if not rp or not Path(rp).exists():
                rows.append({"id": w.get("id"), "status": "UNKNOWN", "reason": "result_missing"})
                continue
            r = load_result(Path(rp))
            loaded.append((w,r))
            rows.append({"id": w.get("id"), "chain_id": w.get("chain_id"),
                         "window": r.get("window"), "success_net_usd": (r.get("headline_priced_excl_suspect") or {}).get("net_usd"),
                         "failed_fee_usd": r.get("top3_bot_failed_candidate_gas_usd"),
                         "failure_coverage": r.get("failed_gas_coverage", "UNKNOWN"),
                         "value_coverage": r.get("value_coverage", "UNKNOWN"),
                         "status": "PARTIAL_UPPER_BOUND"})
        chain_rollups=[]
        by_chain=collections.defaultdict(list)
        for w,r in loaded:by_chain[str(w.get("chain_id"))].append((w,r))
        for chain_id, pairs in sorted(by_chain.items()):
            kind={"100":"gnosis_utc_day","8453":"base_six_strata","5042":"arc_six_hours"}.get(chain_id,"registered_windows")
            groups=collections.defaultdict(list)
            for w,r in pairs:
                start=(r.get("window") or {}).get("from_utc")
                day=start[:10] if start else "UNKNOWN_DAY"
                groups[day].append((w,r))
            for day, group in sorted(groups.items()):
                success=[]; receipts=[]; window_txrows=[]; hours=0.; value_complete=True; failure_complete=True
                gross_incl=0.; gross_excl=0.
                for w,r in group:
                    rp=Path(w["result"]); base=rp.parent
                    try: txrows=load_result(base/"cyclic_txs.json")
                    except (OSError,ValueError): txrows=[]; value_complete=False
                    window_txrows.append(txrows)
                    value_complete &= r.get("value_coverage")=="COMPLETE"
                    failure_complete &= r.get("m10_failure_coverage")=="COMPLETE"
                    hours += float((r.get("window") or {}).get("seconds",0))/3600
                    cache=base/"raw/actor_failure_receipts.jsonl"
                    if cache.exists():
                        for line in cache.read_text().splitlines():
                            try:
                                rr=json.loads(line)
                                if rr.get("transactionHash") not in {x.get("transactionHash") for x in receipts}:receipts.append(rr)
                            except ValueError:failure_complete=False
                for tx in dedupe_day_rows(window_txrows):
                    if tx.get("priced") and not tx.get("suspect"):
                        gross_incl+=float(tx.get("gross_usd") or 0)
                        if not tx.get("dust"):gross_excl+=float(tx.get("gross_usd") or 0);success.append(tx)
                require_l1=chain_id=="8453"
                nat=next((r.get("native_price_usd") for _,r in group if r.get("native_price_usd") is not None),None)
                other_fee_complete=all(not r.get("m10_missing_required_fee_fields",True) for _,r in group)
                metrics=trimmed_day(success,receipts,nat,require_l1,failure_complete,other_fee_complete)
                if not failure_complete or not other_fee_complete:metrics["failure_coverage"]="PARTIAL"
                eval_kind=kind if chain_id!="100" else "gnosis_utc_day"
                gate=evaluate_registered_window(eval_kind,hours,24. if chain_id=="100" else hours,success,
                      metrics["failure_coverage"],"COMPLETE" if value_complete else "PARTIAL",
                      metrics["trimmed_net_usd"],metrics["top1_signer_share"])
                chain_rollups.append({"chain_id":int(chain_id),"day_utc":day,"window_count":len(group),"observed_hours":hours,
                     "priced_success_txs_deduplicated":len(success),"gross_usd_including_dust":gross_incl,
                     "gross_usd_excluding_dust":gross_excl,"trimmed_after_failed_fee":metrics,
                     "value_coverage":"COMPLETE" if value_complete else "PARTIAL",
                     "failure_coverage":metrics["failure_coverage"],"gate":gate,
                     "windows":[w.get("id") for w,_ in group]})
        overalls=[]
        for chain_id in sorted({str(x["chain_id"]) for x in chain_rollups}):
            days=[x for x in chain_rollups if str(x["chain_id"])==chain_id]
            vals=[x["trimmed_after_failed_fee"].get("trimmed_net_usd") for x in days]
            overalls.append({"chain_id":int(chain_id),"observed_day_rows":len(days),
                "observed_hours":sum(float(x["observed_hours"]) for x in days),
                "sum_of_per_day_globally_trimmed_net_usd":sum(vals) if vals and all(v is not None for v in vals) else None,
                "daily_failure_coverage_all_complete":bool(days) and all(x["failure_coverage"]=="COMPLETE" for x in days),
                "pooled_top1_signer_share":"UNKNOWN_NOT_RECONSTRUCTED",
                "note":"Gnosis overall sums per-UTC-day global trims; pooled signer share requires full day rows and is not inferred from daily shares"})
        result = {"status": manifest.get("status", "UNKNOWN"), "data_dir": str(data_dir),
                  "requests_used": manifest.get("requests_used"), "bytes_used": manifest.get("bytes_used"),
                  "completed_windows": rows, "chain_day_rollups":chain_rollups,"chain_overall_rollups":overalls,
                  "pending_windows": manifest.get("pending", []),"attempts":manifest.get("attempts", [])}
    smokes=[]
    smoke_root=data_dir/"smoke"
    if smoke_root.exists():
        for folder in sorted(smoke_root.glob("high_*")):
            rp=folder/"result.json"
            if rp.exists():
                raw=load_result(rp)
                source=raw.get("price_source") or ("LEGACY_DEFAULT_EXTERNAL_HISTORICAL_PRICE_LOOKUP" if raw.get("prices_used") else "UNKNOWN")
                price_cov=raw.get("price_coverage") or ("PARTIAL" if raw.get("cyclic_unpriced",0) or not raw.get("cyclic_priced") else "PRICEABLE_IDENTIFIED_ROWS_ONLY")
                event_cov=raw.get("event_coverage") or ("PARTIAL: singleton V4 manager filter only" if raw.get("chain_id")==5042 else "PARTIAL: 11 recognized Swap signatures only")
                value_cov="COMPLETE" if raw.get("value_coverage")=="COMPLETE" and event_cov.startswith("COMPLETE") else "PARTIAL"
                failure_cov=raw.get("m10_failure_coverage")
                if not raw.get("m10_fee_component_coverage",{}).get("other_fee_attribution")=="COMPLETE":failure_cov="PARTIAL_OTHER_FEE_OR_ATTRIBUTION_UNKNOWN"
                smokes.append({"id":folder.name,"status":"OBSERVED_SHORT_SMOKE",
                    "chain_id":raw.get("chain_id"),"window":raw.get("window"),
                    "swap_logs":raw.get("swap_logs"),"candidates":raw.get("candidates"),
                    "cyclic":raw.get("cyclic"),"cyclic_priced":raw.get("cyclic_priced"),
                    "gross_usd":(raw.get("headline_priced_excl_suspect") or {}).get("gross_usd"),
                    "success_fee_usd":(raw.get("headline_priced_excl_suspect") or {}).get("gas_usd"),
                    "value_coverage":value_cov,"failure_coverage":failure_cov,
                    "price_coverage":price_cov,"address_coverage":raw.get("address_coverage") or ("PARTIAL_ADDRESS_SUBSET_ONLY" if raw.get("chain_id")==5042 else "ALL_ADDRESS_FILTERS_UNFILTERED_QUERY"),
                    "event_coverage":event_cov,
                    "price_source":source,
                    "judgment":raw.get("judgment"),"result_sha256":__import__("hashlib").sha256(rp.read_bytes()).hexdigest()})
            else:
                logs=0
                for gz in (folder/"raw/swap_logs").glob("*.json.gz"):
                    try:logs+=len(json.loads(__import__("gzip").open(gz,"rt").read()))
                    except (OSError,ValueError):pass
                smokes.append({"id":folder.name,"status":"PARTIAL_NO_RESULT","swap_logs_cached":logs,
                               "reason":"bounded process ended before analysis; cached rows are not a window result"})
    result["smoke_runs"]=smokes
    if result.get("reason")=="manifest_missing" and smokes:
        result["status"]="PARTIAL_SMOKE_ONLY"
    result["campaign_execution"]="NOT_STARTED: complete Gnosis/Base/Arc windows remain for level-2 launch"
    result["price_policy"]="collector passes --no-external-price; USD valuation remains UNKNOWN until local price evidence is authorized/provided"
    result["network_scope_deviation"]=[x["id"] for x in smokes if x.get("price_source") not in (None,"UNKNOWN_EXTERNAL_LOOKUP_DISABLED")]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir",required=True);p.add_argument("--out",required=True)
    a=p.parse_args();r=write_campaign_result(Path(a.data_dir),Path(a.out))
    print(json.dumps({"status":r.get("status"),"requests_used":r.get("requests_used"),
                      "completed_windows":len(r.get("completed_windows",[])),
                      "chain_day_rollups":r.get("chain_day_rollups",[])},indent=2))


if __name__=="__main__":main()
