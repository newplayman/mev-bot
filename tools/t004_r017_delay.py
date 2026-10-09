#!/usr/bin/env python3
"""Bounded Morpho Base liquidation delay probes using RpcPool only."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.base.rpc_pool import RpcCallError, RpcPool  # noqa: E402
from tools.t004_r015_health_probe import (  # noqa: E402
    LLTV_SCALE, MORPHO, ORACLE_SCALE, WAD, call_data, to_assets_up,
    w_taylor_compounded,
)

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017")
MANIFEST = DATA / "costs/sample_manifest.json"
OUT = DATA / "delay"
DEADLINE = datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc)
MAX_BEGIN = 2400
MAX_BYTES = 200 * 1024 * 1024
OFFSET_SEQUENCE = (1, 2, 4, 8, 16)
RUN_LEDGER_START = 0


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def ledger_count(path: Path) -> int:
    try:
        return sum(1 for _ in path.open())
    except FileNotFoundError:
        return 0


def ledger_begins_since(path: Path, line_count: int) -> int:
    try:
        with path.open() as stream:
            rows = [json.loads(line) for line in stream.readlines()[line_count:] if line.strip()]
        return sum(1 for row in rows if row.get("outcome") == "begin")
    except (OSError, json.JSONDecodeError):
        return MAX_BEGIN


def task_start_line(ledger: Path) -> int:
    """Conservative R017 cumulative baseline from the first persisted request ID."""
    ids = []
    for path in (OUT / "meta").glob("*.json"):
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                continue
            for q in data.get("queries", []):
                if q.get("request_id"):
                    ids.append(q["request_id"])
        except (OSError, json.JSONDecodeError):
            continue
    if not ids:
        return ledger_count(ledger)
    idset = set(ids)
    try:
        with ledger.open() as stream:
            for i, line in enumerate(stream):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("request_id") in idset and row.get("outcome") == "begin":
                    return i
    except OSError:
        return 0
    return 0


def u256word(value: int) -> bytes:
    return value.to_bytes(32, "big")


def decode_ints(value: str, types: list[str]) -> list[int]:
    from eth_abi import decode
    return [int(x) for x in decode(types, bytes.fromhex(value[2:]))]


def requested_block_tag(method: str, params: list) -> str | None:
    if method == "eth_call" and len(params) > 1 and isinstance(params[-1], str):
        return params[-1]
    if method == "eth_getBlockByNumber" and params and isinstance(params[0], str):
        return params[0]
    return None


def pick_checkpoint_targets(manifest: dict, limit: int) -> list[dict]:
    all_targets = manifest["small_lt_1k_crossline_targets"]
    if limit == 1:
        return all_targets[:1]
    if limit >= len(all_targets):
        return all_targets
    # First checkpoint is deliberately mixed across the two small size bands,
    # choosing the most recent distinct-market positions to test archive access.
    groups = {"lt_100": [], "100_1k": []}
    for item in all_targets:
        groups[item["bucket"]].append(item)
    quota = {"lt_100": math.ceil(limit * 0.6), "100_1k": limit - math.ceil(limit * 0.6)}
    selected = []
    for name in ("lt_100", "100_1k"):
        used_markets = set()
        candidates = sorted(groups.get(name, []), key=lambda x: (-int(x["target_event"]["block_number"]), x["target_event"]["event_key"]))
        for item in candidates:
            market = item["target_event"]["market_id"].lower()
            if market in used_markets:
                continue
            selected.append(item)
            used_markets.add(market)
            if sum(1 for x in selected if x["bucket"] == name) >= quota[name]:
                break
    if len(selected) < limit:
        already = {x["target_event_key"] for x in selected}
        for item in sorted(all_targets, key=lambda x: (-int(x["target_event"]["block_number"]), x["target_event_key"])):
            if item["target_event_key"] not in already:
                selected.append(item)
                already.add(item["target_event_key"])
            if len(selected) >= limit:
                break
    return selected[:limit]


def query_tag(pool, alias: str, label: str, method: str, params: list, block: int | None,
              out_rows: list, *, retries: int = 0):
    if now_utc() >= DEADLINE:
        return None
    if ledger_begins_since(Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl"), RUN_LEDGER_START) >= MAX_BEGIN:
        return None
    try:
        response = pool.call("base", method, params, return_meta=True, retries=retries, endpoint_alias=alias)
        row = {"label": label, "method": method, "block": block, "provider": response.get("provider"),
               "request_id": response.get("request_id"), "attempt_id": response.get("attempt_id"), "status": "success",
               "block_tag_requested": requested_block_tag(method, params),
               "params_sha256": hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
               "result": response["result"]}
    except Exception as exc:
        safe_msg = str(exc)
        safe_reason = re.search(r"(?:rpc_error_code_-?\d+|HTTPError_\d+|URLError|No eligible endpoint for chain base)", safe_msg)
        row = {"label": label, "method": method, "block": block, "provider": alias,
               "status": "error", "error_class": type(exc).__name__,
               "safe_reason": safe_reason.group(0) if safe_reason else "unclassified",
               "block_tag_requested": requested_block_tag(method, params),
               "params_sha256": hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    out_rows.append(row)
    if row["status"] == "success":
        rawdir = OUT / "raw"
        rawdir.mkdir(parents=True, exist_ok=True)
        rawpath = rawdir / f"{row['request_id']}.json"
        rawpath.write_text(json.dumps(row["result"], separators=(",", ":")))
        row["raw_path"] = str(rawpath)
        row["raw_bytes"] = rawpath.stat().st_size
    return row


def configured_aliases(pool) -> tuple[list[str], list[str]]:
    public = [e.alias for e in pool.endpoints if e.chain == "base" and e.transport_kind == "rpc_http" and not e.alias.startswith("alchemy_") and not e.disabled_reason]
    private = [e.alias for e in pool.endpoints if e.chain == "base" and e.transport_kind == "rpc_http" and e.alias.startswith("alchemy_") and not e.disabled_reason]
    return list(dict.fromkeys(public)), list(dict.fromkeys(private))


def exact_block_probe(pool, event: dict, block: int, queries: list, aliases_only: list[str] | None = None) -> tuple[str | None, tuple | None, str | None]:
    market_id = event["market_id"]
    market_bytes = bytes.fromhex(market_id[2:])
    selector_params = call_data("idToMarketParams(bytes32)", ["bytes32"], [market_bytes])
    public_aliases, alchemy_aliases = configured_aliases(pool)
    candidates = public_aliases + alchemy_aliases
    if aliases_only is not None:
        candidates = [a for a in candidates if a in aliases_only]
    for alias in candidates:
        ep = next((e for e in pool.endpoints if e.alias == alias and e.chain == "base"), None)
        if ep is None:
            continue
        original_archive, original_probe = ep.archive, ep.archive_probe_block
        original_caps = set(ep.capabilities) if ep.capabilities is not None else None
        try:
            if ep.capabilities is not None:
                ep.capabilities.add("eth_call")
            ep.archive = True
            ep.archive_probe_block = block
            head = query_tag(pool, alias, f"real_head_{alias}", "eth_blockNumber", [], None, queries)
            if not head or head["status"] != "success":
                continue
            # A real, block-specific position read is the historical-state probe;
            # immutable market parameters alone do not establish archive state.
            position_data = call_data("position(bytes32,address)", ["bytes32", "address"],
                                      [market_bytes, event["borrower"]])
            pos = query_tag(pool, alias, f"position_exact_probe_{alias}_{block}", "eth_call",
                            [{"to": MORPHO, "data": position_data}, hex(block)], block, queries)
            if not pos or pos["status"] != "success" or pos.get("result") in (None, "0x", "0x0"):
                continue
            try:
                decoded_position = decode_ints(pos["result"], ["uint256", "uint128", "uint128"])
            except Exception:
                continue
            # A full, decodable zero position is valid evidence that this
            # borrower had not yet opened a position at this block.
            call = query_tag(pool, alias, f"market_params_exact_probe_{alias}_{block}", "eth_call",
                             [{"to": MORPHO, "data": selector_params}, hex(block)], block, queries)
            if call and call["status"] == "success" and call.get("result") not in (None, "0x", "0x0"):
                try:
                    from eth_abi import decode
                    params = decode(["address", "address", "address", "address", "uint256"], bytes.fromhex(call["result"][2:]))
                    return alias, params, call["result"]
                except Exception:
                    call["decode_error"] = "market_params_decode_failed"
        finally:
            ep.archive = original_archive
            ep.archive_probe_block = original_probe
            if original_caps is not None:
                ep.capabilities.clear()
                ep.capabilities.update(original_caps)
    return None, None, None


def snapshot(pool, alias: str, event: dict, block: int, params_tuple: tuple, query_rows: list) -> dict:
    tag = hex(block)
    market_id = bytes.fromhex(event["market_id"][2:])
    borrower = event["borrower"]
    ep = next(e for e in pool.endpoints if e.alias == alias and e.chain == "base")
    original_archive, original_probe = ep.archive, ep.archive_probe_block
    original_caps = set(ep.capabilities) if ep.capabilities is not None else None
    if ep.capabilities is not None:
        ep.capabilities.add("eth_call")
    ep.archive, ep.archive_probe_block = True, block
    funcs = [
        ("position", "eth_call", [{"to": MORPHO, "data": call_data("position(bytes32,address)", ["bytes32", "address"], [market_id, borrower])}, tag]),
        ("header", "eth_getBlockByNumber", [tag, False]),
        ("market", "eth_call", [{"to": MORPHO, "data": call_data("market(bytes32)", ["bytes32"], [market_id])}, tag]),
        ("oracle", "eth_call", [{"to": params_tuple[2], "data": "0x" + __import__("eth_utils").keccak(text="price()")[:4].hex()}, tag]),
    ]
    values = {}
    requests = []
    try:
        for name, method, rpc_params in funcs:
            row = query_tag(pool, alias, f"{name}_at_{block}", method, rpc_params, block, query_rows)
            requests.append(row)
            if row and row["status"] == "success":
                values[name] = row["result"]
            else:
                return {"block": block, "status": "incomplete", "queries": requests}
    finally:
        ep.archive, ep.archive_probe_block = original_archive, original_probe
        if original_caps is not None:
            ep.capabilities.clear()
            ep.capabilities.update(original_caps)
    market_raw = decode_ints(values["market"], ["uint128"] * 6)
    timestamp = int(values["header"]["timestamp"], 16)
    header_number = int(values["header"]["number"], 16)
    if header_number != block or market_raw[4] > timestamp:
        return {"block": block, "status": "inconsistent_historical_snapshot",
                "header_number": header_number, "header_timestamp": timestamp,
                "market_last_update": market_raw[4], "queries": requests,
                "reason": "header_block_mismatch_or_market_lastUpdate_after_header"}
    if timestamp == market_raw[4]:
        # No elapsed time since market.lastUpdate: _accrueInterest has zero delta.
        rate = 0
    else:
        rate_args = ["(address,address,address,address,uint256)", "(uint128,uint128,uint128,uint128,uint128,uint128)"]
        rate_data = call_data("borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))",
                              rate_args, [params_tuple, tuple(market_raw)])
        # The other state reads above restore the endpoint policy before returning
        # from their scope. Re-establish this exact block permit for the IRM call.
        ep = next(e for e in pool.endpoints if e.alias == alias and e.chain == "base")
        old_archive, old_probe = ep.archive, ep.archive_probe_block
        old_caps = set(ep.capabilities) if ep.capabilities is not None else None
        if ep.capabilities is not None:
            ep.capabilities.add("eth_call")
        ep.archive, ep.archive_probe_block = True, block
        try:
            rate_row = query_tag(pool, alias, f"irm_rate_at_{block}", "eth_call", [{"to": params_tuple[3], "data": rate_data}, tag], block, query_rows)
        finally:
            ep.archive, ep.archive_probe_block = old_archive, old_probe
            if old_caps is not None:
                ep.capabilities.clear()
                ep.capabilities.update(old_caps)
        requests.append(rate_row)
        if not rate_row or rate_row["status"] != "success":
            return {"block": block, "status": "incomplete", "queries": requests}
        rate = int(rate_row["result"], 16)
    pos = decode_ints(values["position"], ["uint256", "uint128", "uint128"])
    oracle_price = int(values["oracle"], 16)
    elapsed = max(0, timestamp - market_raw[4])
    interest = w_taylor_compounded(rate, elapsed)
    accrued_debt_assets = market_raw[2] + market_raw[2] * interest // WAD
    debt_assets_up = to_assets_up(pos[1], accrued_debt_assets, market_raw[3])
    collateral_value = pos[2] * oracle_price // ORACLE_SCALE
    max_borrow = collateral_value * int(params_tuple[4]) // LLTV_SCALE
    return {"block": block, "timestamp": timestamp, "status": "success", "provider": alias,
            "position_supply_shares_raw": str(pos[0]), "position_borrow_shares_raw": str(pos[1]),
            "position_collateral_raw": str(pos[2]), "market_raw": [str(x) for x in market_raw],
            "rate_per_second_wad_raw": str(rate), "interest_elapsed_seconds": elapsed,
            "interest_factor_wad": str(interest), "accrued_borrow_assets_raw": str(accrued_debt_assets),
            "debt_assets_up_raw": str(debt_assets_up), "oracle_price_raw": str(oracle_price),
            "collateral_value_raw": str(collateral_value), "lltv_wad_raw": str(params_tuple[4]),
            "max_borrow_assets_raw": str(max_borrow), "healthy": debt_assets_up <= max_borrow,
            "queries": requests, "snapshot_scope": "block-end state; not transaction-internal prestate"}


def retry_inconsistent_on_other_provider(pool, alias: str, event: dict, block: int, query_rows: list):
    public, alchemy = configured_aliases(pool)
    tried = [alias]
    for other in public + alchemy:
        if other == alias:
            continue
        tried.append(other)
        candidate, params, _ = exact_block_probe(pool, event, block, query_rows, [other])
        if candidate is None or params is None:
            continue
        point = snapshot(pool, candidate, event, block, params, query_rows)
        if point.get("status") == "success":
            point["cross_provider_retry"] = {"after_inconsistent_provider": alias, "providers_tried": tried}
            return candidate, params, point
    return alias, None, {"block": block, "status": "historical_state_unresolved_all_tested_providers",
                         "providers_tried": tried}


def needs_provider_retry(point: dict) -> bool:
    if point.get("status") == "inconsistent_historical_snapshot":
        return True
    return any(q.get("safe_reason") == "No eligible endpoint for chain base"
               for q in point.get("queries", []))


def delay_observation_complete(observation: dict) -> bool:
    points = observation.get("snapshots", [])
    n1 = next((p for p in points if p.get("blocks_before_event") == 1), None)
    if not n1 or n1.get("status") != "success":
        return False
    if n1.get("healthy") is True:
        return True
    valid = {p.get("blocks_before_event"): p for p in points if p.get("status") == "success"}
    for offset, point in valid.items():
        older = valid.get(offset + 1)
        if point.get("healthy") is False and older and older.get("healthy") is True:
            return True
    return all(valid.get(k, {}).get("healthy") is False for k in (1, 2, 4, 8, 16))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5, help="checkpoint limit; use 30 for the complete fixed manifest")
    parser.add_argument("--resume", action="store_true", help="resume unprocessed targets from latest limit-30 checkpoint")
    parser.add_argument("--event-headers", action="store_true", help="read real headers for the fixed 30 target event blocks")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    if manifest.get("chain_id") != 8453 or manifest.get("small_lt_1k_crossline_target_count") != 30:
        raise SystemExit("unexpected R017 manifest")
    targets = pick_checkpoint_targets(manifest, min(args.limit, 30))
    OUT.mkdir(parents=True, exist_ok=True)
    meta_dir = OUT / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    if args.event_headers:
        pool = RpcPool.from_env(start_rps=0.5)
        rows = []
        try:
            for target in targets:
                e = target["target_event"]
                block = int(e["block_number"])
                try:
                    result = pool.call("base", "eth_getBlockByNumber", [hex(block), False], return_meta=True)
                    row = {"event_key": e["event_key"], "block": block, "status": "success",
                           "provider": result.get("provider"), "request_id": result.get("request_id"),
                           "attempt_id": result.get("attempt_id"), "header": result["result"],
                           "manifest_timestamp": int(e["timestamp"])}
                    rawdir = OUT / "raw"
                    rawdir.mkdir(parents=True, exist_ok=True)
                    rawfile = rawdir / f"event_header_{result['request_id']}.json"
                    rawfile.write_text(json.dumps(result["result"], separators=(",", ":")))
                    row["raw_path"] = str(rawfile)
                except Exception as exc:
                    safe_msg = str(exc)
                    reason = re.search(r"(?:rpc_error_code_-?\d+|HTTPError_\d+|URLError|No eligible endpoint for chain base)", safe_msg)
                    row = {"event_key": e["event_key"], "block": block, "status": "error",
                           "error_class": type(exc).__name__, "safe_reason": reason.group(0) if reason else "unclassified"}
                rows.append(row)
                print(json.dumps({"event_key": e["event_key"], "block": block, "status": row["status"],
                                  "provider": row.get("provider"), "request_id": row.get("request_id")}, sort_keys=True))
        finally:
            pool.close()
        suffix = now_utc().strftime("%Y%m%dT%H%M%SZ")
        path = meta_dir / f"event_headers_{suffix}.json"
        path.write_text(json.dumps({"rows": rows, "success_count": sum(r["status"] == "success" for r in rows),
                                    "error_count": sum(r["status"] == "error" for r in rows)}, indent=2))
        print("header_summary", json.dumps({"path": str(path), "success": sum(r["status"] == "success" for r in rows),
                                            "errors": sum(r["status"] == "error" for r in rows)}, sort_keys=True))
        return 0
    ledger = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl")
    previous_observations, previous_queries = [], []
    if args.resume:
        prior = []
        for p in meta_dir.glob("checkpoint_*.json"):
            try:
                d = json.loads(p.read_text())
                if d.get("requested_limit") == 30:
                    prior.append((p.stat().st_mtime, d))
            except (OSError, json.JSONDecodeError):
                continue
        if prior:
            prior_data = max(prior, key=lambda x: x[0])[1]
            previous_observations = [o for o in prior_data.get("observations", [])
                                     if delay_observation_complete(o)]
            previous_queries = prior_data.get("queries", [])
            done = {o.get("event", {}).get("event_key") for o in previous_observations}
            targets = [t for t in targets if t["target_event_key"] not in done]
    cumulative_start_line = task_start_line(ledger)
    start_lines = ledger_count(ledger)
    global RUN_LEDGER_START
    RUN_LEDGER_START = cumulative_start_line
    start = now_utc()
    pool = RpcPool.from_env(start_rps=0.5)
    all_queries, observations = previous_queries[:], previous_observations[:]
    pool_failure_streak = 0
    stop = None
    try:
        for target in targets:
            if now_utc() >= DEADLINE:
                stop = "deadline_06Z"
                break
            e = target["target_event"]
            event = {"event_key": e["event_key"], "tx_hash": e["tx_hash"], "log_index": e["log_index"],
                     "block": int(e["block_number"]), "timestamp": int(e["timestamp"]), "market_id": e["market_id"],
                     "borrower": e["borrower"], "bucket": target["bucket"], "repaid_usd_current_proxy": e.get("repaid_usd_current_proxy")}
            n1 = event["block"] - 1
            alias, market_params, raw_params = exact_block_probe(pool, event, n1, all_queries)
            if alias is None or market_params is None:
                pool_failure_streak += 1
                observations.append({"event": event, "status": "archive_probe_failed", "n1_block": n1,
                                    "pool_failure_streak": pool_failure_streak})
                if pool_failure_streak >= 3:
                    stop = "three_consecutive_pool_failures"
                    break
                continue
            pool_failure_streak = 0
            params_obj = {"loan_token": market_params[0], "collateral_token": market_params[1],
                          "oracle": market_params[2], "irm": market_params[3], "lltv_wad": str(market_params[4])}
            target_result = {"event": event, "status": "params_ok", "provider": alias, "n1_block": n1,
                             "market_params": params_obj, "exact_block_probe": True, "snapshots": []}
            offsets = [1]
            point = snapshot(pool, alias, event, n1, market_params, all_queries)
            if needs_provider_retry(point):
                alias, retry_params, retry_point = retry_inconsistent_on_other_provider(pool, alias, event, n1, all_queries)
                if retry_params is not None:
                    market_params = retry_params
                    point = retry_point
                else:
                    point = retry_point
            point["blocks_before_event"] = 1
            target_result["snapshots"].append(point)
            if point.get("status") == "success" and not point.get("healthy"):
                offsets = list(OFFSET_SEQUENCE[1:])
            else:
                offsets = []
            for offset in offsets:
                block = event["block"] - offset
                if block < 0:
                    break
                point = snapshot(pool, alias, event, block, market_params, all_queries)
                if needs_provider_retry(point):
                    alias, retry_params, retry_point = retry_inconsistent_on_other_provider(pool, alias, event, block, all_queries)
                    if retry_params is not None:
                        market_params = retry_params
                        point = retry_point
                    else:
                        point = retry_point
                point["blocks_before_event"] = offset
                target_result["snapshots"].append(point)
                if point["status"] != "success":
                    break
                if point.get("healthy"):
                    newer_unhealthy = [s for s in target_result["snapshots"]
                                       if s.get("status") == "success" and s.get("healthy") is False
                                       and s.get("blocks_before_event", 0) < offset]
                    if newer_unhealthy:
                        nearest = max(s["blocks_before_event"] for s in newer_unhealthy)
                        # Fill only the local gap between nearest observed
                        # unhealthy and this older healthy state.
                        for gap in range(offset - 1, nearest, -1):
                            gap_block = event["block"] - gap
                            gap_point = snapshot(pool, alias, event, gap_block, market_params, all_queries)
                            gap_point["blocks_before_event"] = gap
                            if needs_provider_retry(gap_point):
                                alias, retry_params, retry_point = retry_inconsistent_on_other_provider(
                                    pool, alias, event, gap_block, all_queries)
                                if retry_params is not None:
                                    market_params = retry_params
                                    gap_point = retry_point
                                    gap_point["blocks_before_event"] = gap
                                else:
                                    gap_point = retry_point
                                    gap_point["blocks_before_event"] = gap
                            target_result["snapshots"].append(gap_point)
                            if gap_point.get("status") != "success":
                                break
                    break
            observations.append(target_result)
            meta = {"started_utc": start.isoformat(), "updated_utc": now_utc().isoformat(),
                    "manifest_path": str(MANIFEST), "manifest_sha256": manifest.get("sha256"),
                    "manifest_selection_seed": manifest["selection"]["seed"], "requested_limit": args.limit,
                    "processed_targets": len(observations), "query_count_success": sum(q["status"] == "success" for q in all_queries),
                    "query_count_error": sum(q["status"] == "error" for q in all_queries), "queries": all_queries,
                    "observations": observations, "stop_reason": stop}
            suffix = start.strftime("%Y%m%dT%H%M%SZ")
            (meta_dir / f"checkpoint_{suffix}.json").write_text(json.dumps(meta, indent=2))
            (meta_dir / f"observations_{suffix}.json").write_text(json.dumps(observations, indent=2))
            print(json.dumps({"processed_targets": len(observations), "event_key": event["event_key"], "provider": alias,
                              "n1_block": n1, "n1_health": target_result["snapshots"][0].get("healthy") if target_result["snapshots"] else None,
                              "successful_queries": sum(q["status"] == "success" for q in all_queries),
                              "error_queries": sum(q["status"] == "error" for q in all_queries), "manifest_bucket": target["bucket"]}, sort_keys=True))
            raw_bytes = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
            current_begin = ledger_begins_since(ledger, cumulative_start_line)
            if current_begin >= MAX_BEGIN:
                stop = "budget_2400_begin"
                break
            if raw_bytes >= MAX_BYTES:
                stop = "data_budget_200mb"
                break
        end_lines = ledger_count(ledger)
        new_queries = all_queries
        errors = [q for q in new_queries if q["status"] == "error"]
        meta = {"started_utc": start.isoformat(), "finished_utc": now_utc().isoformat(),
                "manifest_path": str(MANIFEST), "manifest_sha256_expected": "bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a",
                "manifest_selection_seed": manifest["selection"]["seed"], "requested_limit": args.limit,
                "target_count": min(args.limit, 30), "processed_targets": len(observations),
                "distinct_processed_tx": len({o["event"]["tx_hash"] for o in observations}),
                "observed_events": observations, "queries": all_queries,
                "successful_queries": sum(q["status"] == "success" for q in all_queries),
                "failed_queries": len(errors), "failed_query_classes": {c: sum(q.get("error_class") == c for q in errors) for c in sorted({q.get("error_class") for q in errors})},
                "shared_ledger_rows_delta": max(0, end_lines - start_lines), "current_run_begin_upper_bound": ledger_begins_since(ledger, start_lines),
                "r017_cumulative_begin_upper_bound": ledger_begins_since(ledger, cumulative_start_line),
                "alchemy_success_providers": sorted({q["provider"] for q in all_queries if q.get("status") == "success" and str(q.get("provider", "")).startswith("alchemy_")}),
                "stop_reason": stop or ("target_limit_reached" if len(observations) >= min(args.limit, 30) else "unknown"),
                "method_note": "All reads used RpcPool. Historical state probe temporarily permits only the exact requested block in memory after observing real provider eth_blockNumber; no provider manifest or head was modified. Query result is block-end state, not event-internal transaction prestate."}
        suffix = start.strftime("%Y%m%dT%H%M%SZ")
        (meta_dir / (f"run_30_{suffix}.json" if args.limit >= 30 else f"run_{args.limit}_{suffix}.json")).write_text(json.dumps(meta, indent=2))
        print("run_summary", json.dumps({"requested_limit": args.limit, "processed": len(observations),
            "distinct_tx": meta["distinct_processed_tx"], "success_queries": meta["successful_queries"],
            "failed_queries": meta["failed_queries"], "shared_ledger_rows_delta": meta["shared_ledger_rows_delta"],
            "stop": meta["stop_reason"]}, sort_keys=True))
        return 0
    finally:
        pool.close()


if __name__ == "__main__":
    raise SystemExit(main())
