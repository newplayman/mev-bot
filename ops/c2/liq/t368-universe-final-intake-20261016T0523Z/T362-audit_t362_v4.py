#!/usr/bin/env python3
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from eth_abi import encode
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parent
REMOTE_DIR = "/data2/t362-universe-independent-luna-20261016T045436Z"
REMOTE_SCRIPT = REMOTE_DIR + "/remote_extract.py"
REMOTE_KEYS = REMOTE_DIR + "/supported_keys.json"
REMOTE_RESULT = REMOTE_DIR + "/coverage_public.json"
LOCAL_RESULT = ROOT / "coverage_public.json"
COMMAND_LOG = ROOT / "commands.jsonl"

def sha256_path(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def save_exclusive(path, value, binary=False):
    path = Path(path)
    if binary:
        with path.open("xb") as stream:
            stream.write(value)
        return
    with path.open("x", encoding="utf-8") as stream:
        if isinstance(value, str):
            stream.write(value)
        else:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")

def append_command(name, argv, completed):
    record = {
        "name": name,
        "argv": argv,
        "command": shlex.join(argv),
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "returncode": completed.returncode,
    }
    with COMMAND_LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")

def run_logged(name, argv):
    completed = subprocess.run(argv, capture_output=True, text=True, check=False)
    append_command(name, argv, completed)
    return completed

def load_commands():
    items = []
    with COMMAND_LOG.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                items.append(json.loads(line))
    return items

def get_logged_hash(name):
    found = [item for item in load_commands() if item.get("name") == name]
    if not found:
        return None, None
    item = found[-1]
    parsed = None
    if item["returncode"] == 0:
        fields = item["stdout"].strip().split()
        if fields and len(fields[0]) == 64:
            parsed = fields[0].lower()
    return parsed, item

def normalize_kind(value):
    return str(value or "").upper()

def addr(value):
    return str(value or "").lower()

def v4_pool_id(key):
    if not isinstance(key, dict):
        return None
    fields = ("currency0", "currency1", "fee", "tick_spacing", "hooks")
    if any(key.get(name) is None for name in fields):
        return None
    try:
        packed = encode(
            ["address", "address", "uint24", "int24", "address"],
            [
                to_checksum_address(key["currency0"]),
                to_checksum_address(key["currency1"]),
                int(key["fee"]),
                int(key["tick_spacing"]),
                to_checksum_address(key["hooks"]),
            ],
        )
    except Exception:
        return None
    return "0x" + keccak(packed).hex()

def key_for_leg(leg):
    kind = normalize_kind(leg.get("proto"))
    address = addr(leg.get("pool_manager") if kind == "V4" else leg.get("address"))
    if not address:
        return None, "missing_pool_address"
    if kind == "V4":
        pool_id = v4_pool_id(leg.get("pool_key"))
        if pool_id is None:
            return None, "v4_pool_id_unavailable"
        return (kind, address, pool_id.lower()), None
    return (kind, address, None), None

def supported_registry(universe):
    keys = []
    for item in universe.get("supported_pools", []):
        kind = normalize_kind(item.get("kind"))
        address = addr(item.get("address"))
        pool_id = addr(item.get("pool_id")) if item.get("pool_id") else None
        if kind and address:
            keys.append((kind, address, pool_id))
    return sorted(set(keys))

def excluded_registry(universe):
    result = {}
    for item in universe.get("excluded_pools", []):
        kind = normalize_kind(item.get("kind"))
        address = addr(item.get("address"))
        pool_id = addr(item.get("pool_id")) if item.get("pool_id") else None
        if kind and address:
            result[(kind, address, pool_id)] = item.get("reason") or "excluded_without_reason"
    return result

def analyze_coverage(public_result, supported_keys, excluded_keys):
    supported = set(tuple(x) for x in supported_keys)
    events = []
    daily = defaultdict(Counter)
    overall = Counter()
    leg_counts = Counter()
    for raw_event in public_result.get("event_records", []):
        routes = raw_event.get("routes", [])
        detail = {
            "tx": raw_event.get("tx"),
            "day": raw_event.get("day"),
            "N": raw_event.get("N"),
            "exec_row_sha256": raw_event.get("row_sha256"),
            "competition_source_match": bool(raw_event.get("competition_source_match")),
            "route_match_count": len(routes),
            "routes": [],
        }
        all_leg_status = []
        for route in routes:
            route_detail = {
                "route_row_sha256": route.get("row_sha256"),
                "route_tx_field_match": not route.get("route_tx") or route.get("route_tx") == raw_event.get("tx"),
                "trace_ref": route.get("trace_ref"),
                "receipt_ref": route.get("receipt_ref"),
                "legs": [],
            }
            for leg in route.get("legs", []):
                key, key_error = key_for_leg(leg)
                is_supported = key in supported if key is not None else False
                reason = None
                if key_error:
                    reason = key_error
                elif not is_supported:
                    reason = excluded_keys.get(key, "not_in_supported_registry")
                leg_detail = {
                    "kind": normalize_kind(leg.get("proto")),
                    "address": addr(leg.get("pool_manager") if normalize_kind(leg.get("proto")) == "V4" else leg.get("address")),
                    "pool_id": key[2] if key and key[0] == "V4" else None,
                    "supported": is_supported,
                    "excluded_reason": reason,
                }
                route_detail["legs"].append(leg_detail)
                all_leg_status.append(is_supported)
                leg_counts["supported_legs" if is_supported else "unsupported_legs"] += 1
                if reason:
                    leg_counts["reason:" + reason] += 1
            detail["routes"].append(route_detail)
        if not routes:
            status = "missing"
            reason = "route_missing_for_tx_day" if raw_event.get("day_mismatch_route_count", 0) == 0 else "route_day_mismatch"
        elif len(routes) != 1:
            status = "missing"
            reason = "multiple_route_rows"
        elif not all_leg_status:
            status = "missing"
            reason = "route_has_no_legs"
        elif all(all_leg_status):
            status = "complete"
            reason = None
        elif any(all_leg_status):
            status = "partial"
            reason = "one_or_more_legs_unsupported"
        else:
            status = "missing"
            reason = "no_supported_legs"
        detail["coverage"] = status
        detail["excluded_reason"] = reason
        events.append(detail)
        day = str(detail.get("day") or "UNKNOWN")
        daily[day][status] += 1
        daily[day]["n"] += 1
        overall[status] += 1
        overall["n"] += 1
    daily_rows = []
    nondegenerate_days = set()
    for day in sorted(daily):
        counts = daily[day]
        n = counts["n"]
        degenerate = n < 5
        if not degenerate:
            nondegenerate_days.add(day)
        daily_rows.append({
            "day": day,
            "n": n,
            "complete": counts["complete"],
            "partial": counts["partial"],
            "missing": counts["missing"],
            "coverage_complete_pct": (100.0 * counts["complete"] / n) if n else None,
            "degenerate": degenerate,
            "degenerate_reason": "n_below_5" if degenerate else None,
        })
    nondeg = [e for e in events if str(e.get("day") or "UNKNOWN") in nondegenerate_days]
    nondeg_counts = Counter(e["coverage"] for e in nondeg)
    return {
        "event_count": len(events),
        "all_events": {
            "complete": overall["complete"],
            "partial": overall["partial"],
            "missing": overall["missing"],
            "n": overall["n"],
        },
        "nondegenerate_days": sorted(nondegenerate_days),
        "nondegenerate_total": {
            "complete": nondeg_counts["complete"],
            "partial": nondeg_counts["partial"],
            "missing": nondeg_counts["missing"],
            "n": len(nondeg),
            "coverage_complete_pct": (100.0 * nondeg_counts["complete"] / len(nondeg)) if nondeg else None,
            "status": "DEGENERATE" if len(nondeg) == 0 else "COMPUTED",
        },
        "daily": daily_rows,
        "leg_counts": dict(leg_counts),
        "events": events,
    }

def decode_address(value):
    if not isinstance(value, str) or not value.startswith("0x"):
        return None
    raw = value[2:]
    if len(raw) != 64:
        return None
    try:
        return "0x" + raw[-40:].lower()
    except Exception:
        return None

def decode_word(value):
    if not isinstance(value, str) or not value.startswith("0x") or len(value) != 66:
        return None
    try:
        return int(value[2:], 16)
    except Exception:
        return None

def decode_int24(value):
    n = decode_word(value)
    if n is None:
        return None
    signed = n - (1 << 256) if n >= (1 << 255) else n
    if signed < -(1 << 23) or signed >= (1 << 23):
        return None
    return signed

def result_summary(field, item):
    if not isinstance(item, dict):
        return {"response_item_present": False}
    if "error" in item:
        error = item.get("error")
        error_text = json.dumps(error, sort_keys=True, separators=(",", ":"))
        return {
            "response_item_present": True,
            "error_code": error.get("code") if isinstance(error, dict) else None,
            "error_sha256": hashlib.sha256(error_text.encode()).hexdigest(),
        }
    value = item.get("result")
    value_text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    summary = {
        "response_item_present": True,
        "result_sha256": hashlib.sha256(value_text.encode()).hexdigest(),
        "result_json_bytes": len(value_text.encode()),
    }
    if field in ("token0", "token1", "factory"):
        summary["decoded_address"] = decode_address(value)
    elif field == "fee":
        summary["decoded_uint"] = decode_word(value)
    elif field == "tickSpacing":
        summary["decoded_int24"] = decode_int24(value)
    elif field == "code" and isinstance(value, str) and value.startswith("0x"):
        try:
            code = bytes.fromhex(value[2:])
            summary["code_bytes"] = len(code)
            summary["code_sha256"] = hashlib.sha256(code).hexdigest()
            summary["code_keccak256"] = "0x" + keccak(code).hex()
        except ValueError:
            summary["code_bytes"] = None
    return summary

def params_summary(params):
    encoded = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    result = {"params_sha256": hashlib.sha256(encoded).hexdigest(), "params_count": len(params) if isinstance(params, list) else None}
    if isinstance(params, list) and params:
        first = params[0]
        if isinstance(first, dict):
            result["to"] = first.get("to")
            data = first.get("data")
            result["data_selector"] = data[:10] if isinstance(data, str) and data.startswith("0x") else None
        elif isinstance(first, str):
            result["target"] = first
        if len(params) > 1 and isinstance(params[1], (str, int)):
            result["block_selector"] = params[1]
    return result

def collect_reqresp(candidate, universe):
    req_path = candidate / "requests.jsonl"
    resp_dir = candidate / "resp"
    raw_req_digest = hashlib.sha256()
    responses = {}
    req_entries = []
    calls_by_target_field = {}
    raw_files = []
    global_ids = set()
    duplicate_ids = []
    missing_ids = []
    req_mismatch = []
    resp_mismatch = []
    batch_rows = []
    with req_path.open("rb") as stream:
        for raw in stream:
            raw_req_digest.update(raw)
            if not raw.strip():
                continue
            entry = json.loads(raw)
            req_entries.append(entry)
    raw_files.append({"path": str(req_path), "sha256": raw_req_digest.hexdigest(), "role": "raw_requests"})
    for entry in req_entries:
        seq = int(entry["seq"])
        request_body = [
            {"jsonrpc": "2.0", "method": call["method"], "params": call["params"], "id": call["id"]}
            for call in entry.get("calls", [])
        ]
        reconstructed = hashlib.sha256(json.dumps(request_body).encode()).hexdigest()
        req_ok = reconstructed == entry.get("req_sha256")
        if not req_ok:
            req_mismatch.append(seq)
        response_path = resp_dir / f"{seq:06d}.json"
        if not response_path.exists():
            resp_mismatch.append(seq)
            continue
        response_bytes = response_path.read_bytes()
        response_sha = hashlib.sha256(response_bytes).hexdigest()
        raw_files.append({"path": str(response_path), "sha256": response_sha, "role": "raw_response", "seq": seq})
        resp_ok = response_sha == entry.get("resp_sha256")
        if not resp_ok:
            resp_mismatch.append(seq)
        response = json.loads(response_bytes)
        response_items = response if isinstance(response, list) else [response]
        response_by_id = {}
        for item in response_items:
            if not isinstance(item, dict):
                continue
            rid = item.get("id")
            if rid in response_by_id:
                duplicate_ids.append({"seq": seq, "id": rid, "side": "response"})
            response_by_id[rid] = item
        call_ids = []
        for call in entry.get("calls", []):
            cid = call.get("id")
            call_ids.append(cid)
            if cid in global_ids:
                duplicate_ids.append({"seq": seq, "id": cid, "side": "request"})
            global_ids.add(cid)
            if cid not in response_by_id:
                missing_ids.append({"seq": seq, "id": cid})
                continue
            meta = call.get("meta", {})
            target = meta.get("target")
            field = meta.get("field")
            if target and field:
                target_checksummed = to_checksum_address(target)
                item = response_by_id[cid]
                result_value = item.get("result")
                error_value = item.get("error")
                evidence_record = {
                    "evidence_id": f"{target_checksummed}#{field}#{seq:06d}#{cid}",
                    "target": target_checksummed,
                    "field": field,
                    "seq": seq,
                    "req_id": cid,
                    "req_sha256": entry["req_sha256"],
                    "resp_sha256": entry["resp_sha256"],
                    "resp_file": f"resp/{seq:06d}.json",
                    "raw_result": result_value,
                    "error": error_value,
                    "block_number": universe.get("anchor_block", "0x559c385"),
                }
                evidence_bytes = json.dumps(evidence_record, sort_keys=True).encode()
                evidence_hash = hashlib.sha256(evidence_bytes).hexdigest()
                calls_by_target_field[(target_checksummed.lower(), field)] = {
                    "seq": seq,
                    "call_id": cid,
                    "method": call.get("method"),
                    "target": target_checksummed,
                    "field": field,
                    "req_sha256": entry["req_sha256"],
                    "resp_sha256": entry["resp_sha256"],
                    "params": call.get("params"),
                    "result": result_value,
                    "error": error_value,
                    "evidence_sha256": evidence_hash,
                }
        response_ids = set(response_by_id)
        missing_response_ids = [x for x in call_ids if x not in response_ids]
        extra_response_ids = sorted(response_ids - set(call_ids), key=lambda x: str(x))
        batch_rows.append({
            "seq": seq,
            "calls": len(call_ids),
            "req_expected_sha256": entry.get("req_sha256"),
            "req_reconstructed_sha256": reconstructed,
            "req_sha_matches": req_ok,
            "resp_expected_sha256": entry.get("resp_sha256"),
            "resp_actual_sha256": response_sha,
            "resp_sha_matches": resp_ok,
            "request_response_id_matches": len(call_ids) - len(missing_response_ids),
            "missing_response_ids": len(missing_response_ids),
            "extra_response_ids": len(extra_response_ids),
        })
        responses[seq] = response_by_id
    complete = [x["seq"] for x in batch_rows if x["req_sha_matches"] and x["resp_sha_matches"] and x["missing_response_ids"] == 0]
    chosen = []
    if complete:
        indexes = sorted(set((0, len(complete) // 2, len(complete) - 1)))
        chosen = [complete[i] for i in indexes]
    samples = []
    by_seq = {int(x["seq"]): x for x in req_entries}
    for seq in chosen:
        entry = by_seq[seq]
        response_by_id = responses.get(seq, {})
        calls = []
        for call in entry.get("calls", [])[:8]:
            cid = call.get("id")
            item = response_by_id.get(cid)
            field = call.get("meta", {}).get("field")
            calls.append({
                "id": cid,
                "method": call.get("method"),
                "target": call.get("meta", {}).get("target"),
                "field": field,
                "params": params_summary(call.get("params")),
                "result": result_summary(field, item),
            })
        batch = next(x for x in batch_rows if x["seq"] == seq)
        samples.append({"seq": seq, "batch": batch, "calls": calls})
    evidence_rows = []
    exact_count = 0
    mismatch_count = 0
    absent_count = 0
    for pool in universe.get("supported_pools", []):
        target = addr(pool.get("address"))
        refs = pool.get("evidence_ref") if isinstance(pool.get("evidence_ref"), dict) else {}
        for field, expected in refs.items():
            raw_call = calls_by_target_field.get((target, field))
            actual = raw_call.get("evidence_sha256") if raw_call else None
            status = "exact" if expected and actual == expected else "missing" if not raw_call else "mismatch"
            if status == "exact":
                exact_count += 1
            elif status == "missing":
                absent_count += 1
            else:
                mismatch_count += 1
            if pool.get("address", "").lower() in {
                "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                "0x4f1d6288745f4e6052a2991d945bb3988fc7b1df",
                "0x7b1fb27b472730d6bde5b857393acdb00af72d37",
            }:
                evidence_rows.append({
                    "address": pool.get("address"),
                    "kind": pool.get("kind"),
                    "field": field,
                    "expected_evidence_ref": expected,
                    "recomputed_evidence_ref": actual,
                    "status": status,
                    "origin": ({
                        "seq": raw_call["seq"],
                        "id": raw_call["call_id"],
                        "target": raw_call["target"],
                        "field": raw_call["field"],
                        "req_sha256": raw_call["req_sha256"],
                        "resp_sha256": raw_call["resp_sha256"],
                    } if raw_call else None),
                })
    return {
        "request_batches": len(req_entries),
        "response_batches_found": len(batch_rows),
        "req_sha_mismatches": req_mismatch,
        "resp_sha_mismatches_or_missing": resp_mismatch,
        "duplicate_ids": duplicate_ids,
        "missing_response_ids": missing_ids,
        "batch_rows": batch_rows,
        "selected_independent_samples": samples,
        "evidence_ref_fields": {
            "exact": exact_count,
            "mismatch": mismatch_count,
            "missing": absent_count,
            "sample_pool_fields": evidence_rows,
        },
        "raw_source_files": raw_files,
        "calls_by_target_field": calls_by_target_field,
    }

def decode_pool_samples(universe, fees_doc, call_index, coverage):
    pools = universe.get("supported_pools", [])
    by_address = {p.get("address", "").lower(): p for p in pools}
    fee_factories = {k.lower(): v for k, v in fees_doc.get("factories", {}).items()}
    choices = [
        ("V3_fixture_selector", "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"),
        ("V3_nonfixture_selector", "0x4f1d6288745f4e6052a2991d945bb3988fc7b1df"),
        ("V2_fee0_selector", "0x7b1fb27b472730d6bde5b857393acdb00af72d37"),
    ]
    v2_25 = next((p for p in pools if p.get("kind") == "V2" and p.get("fee_bps") == 25 and (p.get("address", "").lower(), "factory") in call_index), None)
    if v2_25:
        choices.append(("V2_fee25_selector", v2_25["address"].lower()))
    else:
        choices.append(("V2_fee25_selector", None))
    output = []
    for label, address in choices:
        pool = by_address.get(address) if address else None
        fields = {}
        if pool:
            target = to_checksum_address(pool["address"]).lower()
            for field in ("token0", "token1", "factory", "fee", "tickSpacing", "code"):
                call = call_index.get((target, field))
                if call is None:
                    fields[field] = {"status": "not_queried"}
                    continue
                if call.get("error") is not None:
                    item = {"status": "rpc_error"}
                elif field in ("token0", "token1", "factory"):
                    item = {"status": "decoded", "value": decode_address(call.get("result"))}
                elif field == "fee":
                    item = {"status": "decoded", "value": decode_word(call.get("result"))}
                elif field == "tickSpacing":
                    item = {"status": "decoded", "value": decode_int24(call.get("result"))}
                elif field == "code":
                    value = call.get("result")
                    try:
                        code = bytes.fromhex(value[2:]) if isinstance(value, str) and value.startswith("0x") else b""
                        item = {"status": "decoded", "bytes": len(code), "sha256": hashlib.sha256(code).hexdigest(), "keccak256": "0x" + keccak(code).hex()}
                    except ValueError:
                        item = {"status": "invalid_hex"}
                else:
                    item = {"status": "unhandled"}
                item["seq"] = call["seq"]
                item["id"] = call["call_id"]
                item["evidence_ref"] = call["evidence_sha256"]
                item["params"] = params_summary(call["params"])
                fields[field] = item
        entry = {
            "sample": label,
            "address": pool.get("address") if pool else address,
            "kind": pool.get("kind") if pool else None,
            "registry_present": pool is not None,
            "decoded_raw_fields": fields,
        }
        if pool:
            expected = {
                "token0": addr(pool.get("token0")),
                "token1": addr(pool.get("token1")),
                "factory": addr(pool.get("factory")),
                "code_hash": addr(pool.get("code_hash")),
            }
            decoded0 = fields.get("token0", {}).get("value")
            decoded1 = fields.get("token1", {}).get("value")
            decoded_factory = fields.get("factory", {}).get("value")
            actual_code_hash = fields.get("code", {}).get("keccak256")
            entry["registry_comparison"] = {
                "token0_match": expected["token0"] == decoded0,
                "token1_match": expected["token1"] == decoded1,
                "factory_match": expected["factory"] == decoded_factory,
                "code_hash_match": expected["code_hash"] == addr(actual_code_hash),
            }
            if pool.get("kind") == "V3":
                entry["registry_comparison"]["fee_pips_match"] = pool.get("fee_pips") == fields.get("fee", {}).get("value")
                entry["registry_comparison"]["tick_spacing_match"] = pool.get("tick_spacing") == fields.get("tickSpacing", {}).get("value")
            elif pool.get("kind") == "V2":
                factory = decoded_factory
                fee_entry = fee_factories.get(factory or "")
                entry["v2_fee_table_bind"] = {
                    "getter_factory": factory,
                    "table_factory": next((k for k in fees_doc.get("factories", {}) if k.lower() == factory), None) if factory else None,
                    "factory_bind": bool(fee_entry),
                    "verified_flag": fee_entry.get("verified") if fee_entry else None,
                    "fee_numerator": fee_entry.get("fee_numerator") if fee_entry else None,
                    "fee_denominator": fee_entry.get("fee_denominator") if fee_entry else None,
                    "fee_bps": (
                        fee_entry.get("fee_numerator") * 10000 / fee_entry.get("fee_denominator")
                        if fee_entry and fee_entry.get("fee_denominator") else None
                    ),
                    "table_source_class": (
                        str(fee_entry.get("source", "")).split(":", 1)[0]
                        if fee_entry else None
                    ),
                    "evidence_level": "getter_factory_plus_static_table_metadata",
                }
        output.append(entry)
    v4_excluded = [p for p in universe.get("excluded_pools", []) if p.get("kind") == "V4" and p.get("reason") == "missing_initialize_evidence"]
    v4_selected = next((x for x in v4_excluded if isinstance(x.get("pool_key"), dict)), v4_excluded[0] if v4_excluded else None)
    v4_detail = {"sample": "V4_missing_initialize_selector", "found": v4_selected is not None}
    if v4_selected:
        key = v4_selected.get("pool_key")
        recalculated = v4_pool_id(key)
        route_match = None
        for event in coverage.get("events", []):
            for route in event.get("routes", []):
                for leg in route.get("legs", []):
                    if leg.get("kind") == "V4" and leg.get("pool_id") == addr(v4_selected.get("pool_id")):
                        route_match = {
                            "tx": event.get("tx"),
                            "day": event.get("day"),
                            "exec_row_sha256": event.get("exec_row_sha256"),
                            "route_row_sha256": route.get("route_row_sha256"),
                        }
                        break
                if route_match:
                    break
            if route_match:
                break
        v4_detail.update({
            "address": v4_selected.get("address"),
            "pool_id": v4_selected.get("pool_id"),
            "reason": v4_selected.get("reason"),
            "pool_key_fields": sorted(key.keys()) if isinstance(key, dict) else None,
            "recomputed_pool_id": recalculated,
            "pool_id_match": recalculated == v4_selected.get("pool_id"),
            "raw_route_match": route_match,
        })
    output.append(v4_detail)
    return output

def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: audit_t362.py CANDIDATE_EVIDENCE CONTROLLER_DIR")
    candidate = Path(sys.argv[1])
    controller = Path(sys.argv[2])
    manifest_path = candidate / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_inputs = manifest.get("inputs", [])
    expected_outputs = manifest.get("deliverables", [])
    input_results = []
    remote_hash_names = {
        "k1_route_exec_rows": "hash-route",
        "k1_competition_rows": "hash-competition",
        "k1_exec_events": "hash-exec-events",
        "fastline_stage1c": "hash-fastline-stage1c",
        "fastline_stage3": "hash-fastline-stage3",
        "fastline_cand": "hash-fastline-cand",
    }
    local_hash_names = {
        "r5_exec_registry": "hash-r5-local",
        "v2_fee_table": "hash-v2fee-local",
    }
    for item in expected_inputs:
        name = item["name"]
        if name in remote_hash_names:
            actual, record = get_logged_hash(remote_hash_names[name])
            method = "ssh sha256sum stdout"
            command_rc = record.get("returncode") if record else None
        else:
            read_path = str(candidate / "v2_fee_table.toml") if name == "v2_fee_table" else item["path"]
            actual = sha256_path(read_path)
            logged, record = get_logged_hash(local_hash_names.get(name, ""))
            method = "local byte stream sha256; shasum logged"
            command_rc = record.get("returncode") if record else None
            if logged and logged != actual:
                method = "local stream sha256 differs from logged shasum"
            item = dict(item)
            item["actual_read_path"] = read_path
        input_results.append({
            "name": name,
            "path": item["path"],
            "actual_read_path": item.get("actual_read_path", item["path"]),
            "expected_sha256": item["sha256"],
            "actual_sha256": actual,
            "matches_expected": actual == item["sha256"],
            "method": method,
            "command_returncode": command_rc,
        })
    deliverable_results = []
    for item in expected_outputs:
        path = candidate / item["file"]
        actual = sha256_path(path) if path.exists() and path.is_file() else None
        deliverable_results.append({
            "file": item["file"],
            "expected_sha256": item["sha256"],
            "actual_sha256": actual,
            "expected_size_bytes": item.get("size_bytes"),
            "actual_size_bytes": path.stat().st_size if path.exists() and path.is_file() else None,
            "matches_expected": actual == item["sha256"],
        })
    universe_path = candidate / "universe.json"
    universe = json.loads(universe_path.read_text(encoding="utf-8"))
    fees_path = candidate / "v2_fee_table.toml"
    fees_doc = tomllib.loads(fees_path.read_text(encoding="utf-8"))
    r5_path = next(Path(x["path"]) for x in expected_inputs if x["name"] == "r5_exec_registry")
    r5_rows = json.loads(r5_path.read_text(encoding="utf-8"))
    r5_summary = {
        "rows": len(r5_rows) if isinstance(r5_rows, list) else None,
        "exec_class_rows": sum(x.get("cls") == "EXECUTABLE" for x in r5_rows if isinstance(x, dict)) if isinstance(r5_rows, list) else None,
        "legs": sum(len(x.get("legs", [])) for x in r5_rows if isinstance(x, dict)) if isinstance(r5_rows, list) else None,
        "pool_bytes_values_examined": False,
    }
    supported_keys = supported_registry(universe)
    key_rows = [
        {"kind": x[0], "address": x[1], "pool_id": x[2]}
        for x in supported_keys
    ]
    save_exclusive(ROOT / "supported_keys.json", key_rows)
    script_local = ROOT / "remote_extract.py"
    if LOCAL_RESULT.exists():
        raise FileExistsError(str(LOCAL_RESULT))
    if not script_local.exists():
        raise FileNotFoundError(str(script_local))
    if Path(REMOTE_DIR).name == "":
        raise RuntimeError("invalid remote directory")
    remote_check = run_logged("remote-dir-absent-check", [
        "ssh", "-o", "BatchMode=yes", "d3-111-claude",
        "test ! -e " + shlex.quote(REMOTE_DIR),
    ])
    if remote_check.returncode != 0:
        raise RuntimeError("remote task directory is not confirmed absent")
    remote_mkdir = run_logged("remote-mkdir-taskdir", [
        "ssh", "-o", "BatchMode=yes", "d3-111-claude",
        "mkdir -m 700 " + shlex.quote(REMOTE_DIR),
    ])
    if remote_mkdir.returncode != 0:
        raise RuntimeError("remote task directory creation failed")
    for local, target, name in [
        (str(script_local), "d3-111-claude:" + REMOTE_SCRIPT, "scp-remote-script"),
        (str(ROOT / "supported_keys.json"), "d3-111-claude:" + REMOTE_KEYS, "scp-supported-keys"),
    ]:
        completed = run_logged(name, ["scp", "-o", "BatchMode=yes", local, target])
        if completed.returncode != 0:
            raise RuntimeError(name + " failed")
    remote_script_sha = run_logged("hash-remote-script-copy", [
        "ssh", "-o", "BatchMode=yes", "d3-111-claude",
        "nice -n 10 sha256sum -- " + shlex.quote(REMOTE_SCRIPT) + " " + shlex.quote(REMOTE_KEYS),
    ])
    if remote_script_sha.returncode != 0:
        raise RuntimeError("remote copied input hash failed")
    source_map = {x["name"]: x["path"] for x in expected_inputs}
    remote_command = "nice -n 10 python3 -B " + shlex.quote(REMOTE_SCRIPT) + " " + " ".join(
        shlex.quote(source_map[name]) for name in ("k1_exec_events", "k1_competition_rows", "k1_route_exec_rows")
    ) + " " + shlex.quote(REMOTE_RESULT)
    remote_run = run_logged("remote-stream-coverage-extract", [
        "ssh", "-o", "BatchMode=yes", "d3-111-claude", remote_command,
    ])
    if remote_run.returncode != 0:
        raise RuntimeError("remote coverage extraction failed")
    remote_output_sha = run_logged("hash-remote-public-result", [
        "ssh", "-o", "BatchMode=yes", "d3-111-claude",
        "nice -n 10 sha256sum -- " + shlex.quote(REMOTE_RESULT),
    ])
    if remote_output_sha.returncode != 0:
        raise RuntimeError("remote result hash failed")
    copied = run_logged("scp-public-result", [
        "scp", "-o", "BatchMode=yes", "d3-111-claude:" + REMOTE_RESULT, str(LOCAL_RESULT),
    ])
    if copied.returncode != 0:
        raise RuntimeError("public result transfer failed")
    local_public_sha = sha256_path(LOCAL_RESULT)
    parsed_remote_sha = remote_output_sha.stdout.strip().split()[0].lower()
    if local_public_sha != parsed_remote_sha:
        raise RuntimeError("copied public result hash differs from remote bytes")
    public_result = json.loads(LOCAL_RESULT.read_text(encoding="utf-8"))
    route_coverage = analyze_coverage(public_result, key_rows, excluded_registry(universe))
    reqresp = collect_reqresp(candidate, universe)
    pool_samples = decode_pool_samples(universe, fees_doc, reqresp["calls_by_target_field"], route_coverage)
    del reqresp["calls_by_target_field"]
    v4_reasons = Counter(
        x.get("reason") for x in universe.get("excluded_pools", []) if x.get("kind") == "V4"
    )
    supported_kind_counts = Counter(x.get("kind") for x in universe.get("supported_pools", []))
    excluded_kind_counts = Counter(x.get("kind") for x in universe.get("excluded_pools", []))
    production_flags = [
        bool(x.get("production_eligible"))
        for x in universe.get("supported_pools", []) + universe.get("excluded_pools", [])
        if isinstance(x, dict) and "production_eligible" in x
    ]
    analysis = {
        "task": "T362",
        "candidate_universe_sha_expected": "8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e",
        "candidate_manifest_sha256": sha256_path(manifest_path),
        "inputs": input_results,
        "deliverables": deliverable_results,
        "r5_content_read": r5_summary,
        "supported_kind_counts": dict(supported_kind_counts),
        "excluded_kind_counts": dict(excluded_kind_counts),
        "v4_excluded_reason_counts": dict(v4_reasons),
        "supported_count": len(universe.get("supported_pools", [])),
        "excluded_count": len(universe.get("excluded_pools", [])),
        "production_eligible_true": sum(production_flags),
        "production_eligible_false": len(production_flags) - sum(production_flags),
        "production_eligible_field_count": len(production_flags),
        "universe_root_keys": sorted(universe.keys()),
        "legacy_pools_key_present": "pools" in universe,
        "legacy_excluded_key_present": "excluded" in universe,
        "remote_source_records": public_result.get("source_records"),
        "remote_source_record_counts": {
            k: v.get("records") for k, v in public_result.get("source_records", {}).items()
        },
        "route_public_result_sha256": local_public_sha,
        "remote_public_result_sha256_stdout": parsed_remote_sha,
        "coverage": route_coverage,
        "reqresp": reqresp,
        "five_pool_raw_decode": pool_samples,
        "dispatch_sha256": sha256_path(controller / "dispatch.json"),
        "source_hashes_reqresp": reqresp["raw_source_files"],
    }
    dispatch_raw = json.loads((controller / "dispatch.json").read_text(encoding="utf-8"))
    dispatch = {"model": dispatch_raw.get("model"), "actual_pid": dispatch_raw.get("actual_pid")}
    analysis["reviewer_model"] = dispatch.get("model")
    analysis["reviewer_actual_pid"] = dispatch.get("actual_pid")
    analysis["author_actual_pid"] = 73255
    save_exclusive(ROOT / "analysis.json", analysis)

if __name__ == "__main__":
    main()
