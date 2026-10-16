#!/usr/bin/env python3
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

def read_jsonl(path, keep):
    digest = hashlib.sha256()
    count = 0
    rows = []
    with open(path, "rb") as stream:
        for raw in stream:
            digest.update(raw)
            if not raw.strip():
                continue
            obj = json.loads(raw)
            count += 1
            value = keep(obj, raw)
            if value is not None:
                rows.append(value)
    return digest.hexdigest(), count, rows

def safe_ref(ref):
    if not isinstance(ref, dict):
        return None
    keys = ("raw_path", "raw_sha256", "seq", "method", "source_root")
    return {key: ref[key] for key in keys if key in ref}

def route_keep(row, raw):
    route = row.get("route")
    if not isinstance(route, dict):
        return None
    legs = []
    for leg in route.get("legs") or []:
        if not isinstance(leg, dict):
            continue
        proto = leg.get("proto")
        item = {
            "proto": proto,
            "address": leg.get("pool"),
            "pool_manager": leg.get("pm"),
            "venue": leg.get("venue"),
        }
        key = leg.get("key")
        if str(proto).upper() == "V4" and isinstance(key, list) and len(key) == 5:
            item["pool_key"] = {
                "currency0": key[0],
                "currency1": key[1],
                "fee": key[2],
                "tick_spacing": key[3],
                "hooks": key[4],
            }
        legs.append(item)
    refs = route.get("refs") if isinstance(route.get("refs"), dict) else {}
    return {
        "tx": str(row.get("tx", "")).lower(),
        "day": str(row.get("utc_day", "")),
        "route_tx": str(route.get("tx", "")).lower(),
        "row_sha256": hashlib.sha256(raw).hexdigest(),
        "legs": legs,
        "trace_ref": safe_ref(refs.get("trace")),
        "receipt_ref": safe_ref(refs.get("receipt")),
    }

def event_keep(row, raw):
    return {
        "tx": str(row.get("tx", "")).lower(),
        "day": str(row.get("day", "")),
        "N": row.get("N"),
        "sim_kind": row.get("sim_kind"),
        "row_sha256": hashlib.sha256(raw).hexdigest(),
    }

def comp_keep(row, raw):
    return {
        "tx": str(row.get("tx", "")).lower(),
        "day": str(row.get("utc_day", "")),
        "row_sha256": hashlib.sha256(raw).hexdigest(),
    }

def main():
    if len(sys.argv) != 5:
        raise SystemExit("usage: remote_extract.py EXEC_EVENTS COMPETITION_ROWS ROUTE_EXEC_ROWS OUTPUT")
    exec_path, comp_path, route_path, out_path = sys.argv[1:]
    exec_sha, exec_count, events = read_jsonl(exec_path, event_keep)
    comp_sha, comp_count, competitions = read_jsonl(comp_path, comp_keep)
    route_sha, route_count, routes = read_jsonl(route_path, route_keep)
    route_by_key = defaultdict(list)
    route_by_tx = defaultdict(list)
    for route in routes:
        route_by_key[(route["tx"], route["day"])].append(route)
        route_by_tx[route["tx"]].append(route)
    comp_keys = {(x["tx"], x["day"]) for x in competitions}
    result_events = []
    for event in events:
        key = (event["tx"], event["day"])
        exact_routes = route_by_key.get(key, [])
        tx_routes = route_by_tx.get(event["tx"], [])
        event_out = dict(event)
        event_out["competition_source_match"] = key in comp_keys
        event_out["route_match_count"] = len(exact_routes)
        event_out["day_mismatch_route_count"] = len(tx_routes) if not exact_routes else 0
        event_out["routes"] = exact_routes
        result_events.append(event_out)
    report = {
        "source_records": {
            "exec_events": {"path": exec_path, "sha256": exec_sha, "records": exec_count},
            "competition_rows": {"path": comp_path, "sha256": comp_sha, "records": comp_count},
            "route_exec_rows": {"path": route_path, "sha256": route_sha, "records": route_count},
        },
        "event_records": result_events,
        "route_rows_with_legs": sum(bool(row["legs"]) for row in routes),
        "route_proto_leg_counts": dict(Counter(str(leg.get("proto")) for row in routes for leg in row["legs"])),
        "event_competition_matches": sum(bool(row["competition_source_match"]) for row in result_events),
        "event_exact_route_matches": sum(bool(row["route_match_count"]) for row in result_events),
        "event_multiple_route_matches": sum(row["route_match_count"] > 1 for row in result_events),
        "event_route_day_mismatches": sum(row["day_mismatch_route_count"] > 0 for row in result_events),
        "route_tx_field_mismatches": sum(bool(row["route_tx"]) and row["route_tx"] != row["tx"] for row in routes),
    }
    with open(out_path, "x", encoding="utf-8") as output:
        json.dump(report, output, sort_keys=True, separators=(",", ":"))
        output.write("\n")
    print(json.dumps({
        "records": report["source_records"],
        "event_count": len(result_events),
        "route_rows_with_legs": report["route_rows_with_legs"],
        "event_exact_route_matches": report["event_exact_route_matches"],
        "event_competition_matches": report["event_competition_matches"],
    }, sort_keys=True))

if __name__ == "__main__":
    main()
