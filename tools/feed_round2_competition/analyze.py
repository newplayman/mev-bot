#!/usr/bin/env python3
"""Offline T006 round-two competition adapter; missing evidence remains null."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import statistics
from pathlib import Path

_GA_SPEC = importlib.util.spec_from_file_location("t006_guard_attribution", Path(__file__).with_name("guard_attribution.py"))
guard_attribution = importlib.util.module_from_spec(_GA_SPEC)
_GA_SPEC.loader.exec_module(guard_attribution)

MAX_INPUT_BYTES = 256 * 1024 * 1024
MAX_HISTORY_SCAN_BYTES = 20 * 1024 * 1024 * 1024
MAX_HISTORY_RETAINED_BYTES = 32 * 1024 * 1024
SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
}


def read_jsonl(path):
    rows = []
    try:
        with path.open(encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    obj["_source_line"] = n
                    rows.append(obj)
    except OSError:
        pass
    return rows


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def as_int(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
    except (TypeError, ValueError):
        return None


def first(row, *keys):
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def mono(row, *keys):
    return as_int(first(row, *keys))


def index_of(x):
    return as_int(first(x, "transactionIndex", "index_zero_based", "index", "tx_index"))


def decode_guard_pools(calldata):
    """Decode only static PoolGuard[] fields from executeArbGuarded ABI calldata."""
    if not isinstance(calldata, str) or not calldata.lower().startswith("0x38c73b70"):
        return []
    try:
        data = bytes.fromhex(calldata[10:])
        if len(data) < 64:
            return []
        guards_offset = int.from_bytes(data[32:64], "big")
        if guards_offset + 32 > len(data):
            return []
        count = int.from_bytes(data[guards_offset:guards_offset+32], "big")
        if count > 32 or guards_offset + 32 + count*192 > len(data):
            return []
        pools = {}
        for i in range(count):
            p = guards_offset + 32 + i*192
            kind = int.from_bytes(data[p:p+32], "big")
            target = "0x" + data[p+44:p+64].hex()
            pool_id = "0x" + data[p+64:p+96].hex()
            if kind in (1, 2):
                pools["address:" + target.lower()] = {"kind": kind, "address": target.lower(), "pool_id": None}
            elif kind == 3:
                pools["pool_id:" + pool_id.lower()] = {"kind": kind, "address": target.lower(), "pool_id": pool_id.lower()}
        return list(pools.values())
    except (ValueError, IndexError):
        return []


def tx_hash(x):
    if not isinstance(x, dict):
        return None
    return str(first(x, "tx_hash", "transactionHash", "hash") or "").lower() or None


def event_type(row):
    msg = row.get("message") or row.get("msg")
    if isinstance(msg, str):
        try:
            msg = json.loads(msg)
        except ValueError:
            msg = {}
    if not isinstance(msg, dict):
        msg = {}
    nested = msg.get("event_type") or msg.get("type")
    outer = row.get("event_type") or row.get("tag")
    return (nested if nested and nested not in ("diag", "event") else outer or row.get("kind") or nested, msg)


def stage_from_path(path):
    parts = Path(path).parts
    for stage in ("canary", "window"):
        if stage in parts:
            return stage
    return None


def history_sources(root):
    snapshots = root.parent
    if snapshots.name != "snapshots":
        return []
    current = root.resolve()
    result = []
    for snapshot in sorted((p for p in snapshots.iterdir() if p.is_dir() and p.resolve() != current and p.name < root.name), key=lambda p: p.name):
        files_root = snapshot / "files" / "run"
        if not files_root.is_dir():
            continue
        allowed = {"events.jsonl", "engine_diag.jsonl", "blockfinal_timing.jsonl"}
        for path in sorted(files_root.rglob("*.jsonl")):
            stage = stage_from_path(path.relative_to(snapshot / "files"))
            if stage and path.is_file() and path.name in allowed:
                result.append((snapshot.name, path, stage))
    return result


def scan_history(root, orders, diag, batch_evals, log_arrivals):
    """Two-pass, bounded recovery from sibling snapshots; never reads ledger or engine.log."""
    sources = history_sources(root)
    total_source_bytes = sum(path.stat().st_size for _, path, _ in sources)
    planned_scan = total_source_bytes * 2
    if planned_scan > MAX_HISTORY_SCAN_BYTES:
        raise ValueError(f"history scan budget exceeded: planned {planned_scan} > {MAX_HISTORY_SCAN_BYTES} bytes")
    target_pipeline, target_log = set(), set()
    for row in list(orders.values()) + list(diag.values()):
        p = mono(row, "t_pipeline_done", "t_pipeline_done_mono_ns")
        l = mono(row, "t_log_recv", "t_log_recv_mono_ns")
        if p is not None:
            target_pipeline.add(p)
        if l is not None:
            target_log.add(l)
    retained = {}
    retained_size = 0
    file_hashes = {}
    actual_scanned = 0

    def iter_file(snapshot, path, hash_updates=False):
        nonlocal actual_scanned
        digest = hashlib.sha256() if hash_updates else None
        with path.open("rb") as stream:
            for line_no, raw in enumerate(stream, 1):
                actual_scanned += len(raw)
                if actual_scanned > MAX_HISTORY_SCAN_BYTES:
                    raise ValueError(f"history scan budget exceeded while reading: {actual_scanned} > {MAX_HISTORY_SCAN_BYTES} bytes")
                if digest:
                    digest.update(raw)
                try:
                    row = json.loads(raw)
                except (UnicodeDecodeError, ValueError):
                    continue
                if isinstance(row, dict):
                    row["_source_line"] = line_no
                    row["_source_path"] = str(path)
                    row["_stage"] = stage_from_path(path.relative_to(root.parent / snapshot / "files"))
                    yield row
        if digest:
            file_hashes[str(path)] = digest.hexdigest()

    # Pass one: retain only stage/order event and timing rows and collect exact join keys.
    for snapshot, path, stage in sources:
        for row in iter_file(snapshot, path, True):
            typ, msg = event_type(row)
            oid = first(row, "order_id") or first(msg, "order_id")
            if not oid:
                continue
            if typ in ("order_sent", "order_outcome"):
                key = (stage, str(oid), str(typ))
                picked = {**msg, **row, "order_id": str(oid), "stage": stage, "_source_path": row["_source_path"]}
            elif "order_timing" in str(typ) or any(k in row or k in msg for k in ("t_log_recv", "t_send_raw_returned")):
                key = (stage, str(oid), "order_timing")
                picked = {**msg, **row, "order_id": str(oid), "stage": stage, "_source_path": row["_source_path"]}
                for candidate in ("t_pipeline_done", "t_log_recv", "t_eval_start", "eval_start_ns"):
                    value = mono(picked, candidate)
                    if candidate == "t_pipeline_done" and value is not None:
                        target_pipeline.add(value)
                    if candidate == "t_log_recv" and value is not None:
                        target_log.add(value)
            else:
                continue
            encoded_size = len(json.dumps(picked, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            previous = retained.get(key)
            if previous:
                retained_size -= previous[1]
            retained[key] = (picked, encoded_size)
            retained_size += encoded_size
            if retained_size > MAX_HISTORY_RETAINED_BYTES:
                raise ValueError(f"history retention budget exceeded: {retained_size} > {MAX_HISTORY_RETAINED_BYTES} bytes")
    # Pass two: recover only exact matching eval and node-log records.
    recovered_eval, recovered_logs = {}, {}
    for snapshot, path, stage in sources:
        for row in iter_file(snapshot, path, False):
            if row.get("record") == "canonical_batch_eval":
                end_ns = mono(row, "eval_end_ns")
                if end_ns in target_pipeline:
                    key = (stage, end_ns)
                    recovered_eval[key] = row
            elif row.get("record") == "node_ws_log_arrival":
                recv_ns = mono(row, "recv_ns")
                if recv_ns in target_log:
                    key = (stage, recv_ns)
                    recovered_logs[key] = row
    # Merge latest snapshots per stage/order/key; don't read or count ledger rows.
    for (stage, oid, typ), (row, _) in retained.items():
        target_key = oid if oid not in orders or orders.get(oid, {}).get("stage") == stage else f"{stage}:{oid}"
        if typ == "order_timing":
            diag[target_key] = {**row, **diag.get(target_key, {})}
        else:
            orders[target_key] = {**row, **orders.get(target_key, {})}
    for (stage, end_ns), row in recovered_eval.items():
        block = as_int(row.get("block"))
        if block is not None:
            batch_evals.setdefault(block, row)
    known_arrivals = {(mono(x, "recv_ns"), tx_hash(x), x.get("_stage")) for x in log_arrivals}
    for row in recovered_logs.values():
        key = (mono(row, "recv_ns"), tx_hash(row), row.get("_stage"))
        if key not in known_arrivals:
            log_arrivals.append(row)
            known_arrivals.add(key)
    recovered_size = sum(len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) for row in list(recovered_eval.values()) + list(recovered_logs.values()))
    if retained_size + recovered_size > MAX_HISTORY_RETAINED_BYTES:
        raise ValueError(f"history retention budget exceeded: {retained_size + recovered_size} > {MAX_HISTORY_RETAINED_BYTES} bytes")
    used_paths = {row.get("_source_path") for row, _ in retained.values()}
    used_paths.update(row.get("_source_path") for row in recovered_eval.values())
    used_paths.update(row.get("_source_path") for row in recovered_logs.values())
    evidence = [{"path": path, "sha256": file_hashes.get(path), "recovered_records": sum(1 for row, _ in retained.values() if row.get("_source_path") == path) + sum(1 for row in list(recovered_eval.values()) + list(recovered_logs.values()) if row.get("_source_path") == path)} for path in sorted(p for p in used_paths if p)]
    return {"snapshot_count": len({s for s, _, _ in sources}), "source_file_count": len(sources),
            "planned_scan_bytes": planned_scan, "actual_scan_bytes": actual_scanned,
            "retained_bytes": retained_size + recovered_size, "recovered_order_records": len(retained),
            "recovered_eval_records": len(recovered_eval), "recovered_log_arrivals": len(recovered_logs),
            "evidence": evidence}


def build_guard_rpc_evidence(tx_hash_value, quote_block, landing_block, guards, coverage_record, rpc_records, receipt):
    """Verify per-order RPC calls and return selected logs, full blocks, and coverage proof."""
    unknown = {"complete": False, "reason": "per_order_rpc_evidence_missing"}
    if not tx_hash_value or not isinstance(coverage_record, dict):
        return [], {"blocks": {}}, unknown, []
    expected_blocks = list(range(quote_block, landing_block + 1)) if quote_block is not None and landing_block is not None and 0 <= landing_block - quote_block <= 512 else []
    cov_blocks = [as_int(x) for x in coverage_record.get("queried_blocks", [])]
    guard_keys = {str(g.get("pool_key", "")).lower() for g in guards}
    own_candidates = {str(x).lower() for x in coverage_record.get("own_pool_candidates", [])}
    calls = [r for r in rpc_records if str(r.get("order_tx_hash", "")).lower() == tx_hash_value.lower()]
    proof = {"complete": False, "requested_status": coverage_record.get("coverage_status"),
             "queried_blocks": cov_blocks, "expected_blocks": expected_blocks,
             "clipped": coverage_record.get("clipped"), "pool_keys": sorted(guard_keys),
             "own_pool_candidates": sorted(own_candidates), "rpc_record_count": len(calls),
             "conditions": {}}
    errors = [r for r in calls if r.get("error") is not None or r.get("error_type") is not None]
    receipt_rpc_ok = any(r.get("method") == "eth_getTransactionReceipt" and isinstance(r.get("result"), dict)
                         and as_int(r["result"].get("status")) == 1 for r in calls)
    own_tx_rpc_ok = any(r.get("method") == "eth_getTransactionByHash" and isinstance(r.get("result"), dict)
                        and tx_hash(r["result"]) == tx_hash_value.lower() for r in calls)
    proof["conditions"]["no_rpc_errors"] = not errors
    proof["conditions"]["coverage_record_error_free"] = coverage_record.get("error") is None and coverage_record.get("error_type") is None
    proof["conditions"]["receipt_status_success"] = as_int((receipt or {}).get("status")) == 1 and receipt_rpc_ok
    proof["conditions"]["own_transaction_returned"] = own_tx_rpc_ok
    proof["conditions"]["range_complete"] = bool(expected_blocks and set(expected_blocks).issubset(set(cov_blocks)) and coverage_record.get("clipped") is False)
    proof["conditions"]["coverage_order_matches"] = (str(coverage_record.get("order_tx_hash", "")).lower() == tx_hash_value.lower()
        and as_int(coverage_record.get("quote_block")) == quote_block
        and as_int(coverage_record.get("landing_block")) == landing_block)
    proof["conditions"]["guard_pools_listed"] = bool(guard_keys) and guard_keys.issubset(own_candidates)
    if errors:
        proof["reason"] = "related_rpc_error"
        proof["rpc_errors"] = [{"method": r.get("method"), "error": r.get("error"), "error_type": r.get("error_type")} for r in errors]
    selected_logs, block_results = [], {}
    block_calls = {}
    for index, call in enumerate(calls):
        if call.get("method") != "eth_getBlockByNumber":
            continue
        params = call.get("params") or []
        bn = as_int(params[0]) if params else None
        result = call.get("result")
        if bn is not None and len(params) > 1 and params[1] is True:
            block_calls[index] = bn
            if isinstance(result, dict) and as_int(result.get("number")) == bn and isinstance(result.get("transactions"), list):
                block_results[bn] = {"transactions": result["transactions"]}
    families = set()
    if any(g.get("kind") in (1, 2) for g in guards):
        families.add("address")
    if any(g.get("kind") == 3 for g in guards):
        families.add("v4_pool_id")
    call_proofs = []
    for block_position, (call_index, bn) in enumerate(block_calls.items()):
        end_index = list(block_calls)[block_position + 1] if block_position + 1 < len(block_calls) else len(calls)
        expected_families = set(families)
        found_families = []
        block_log_calls = [r for r in calls[call_index + 1:end_index] if r.get("method") == "eth_getLogs"]
        for log_call in block_log_calls:
            if log_call.get("method") != "eth_getLogs":
                continue
            params = log_call.get("params") or []
            flt = params[0] if params and isinstance(params[0], dict) else {}
            from_block, to_block = as_int(flt.get("fromBlock")), as_int(flt.get("toBlock"))
            if from_block != bn or to_block != bn or not isinstance(log_call.get("result"), list):
                continue
            address_filter = flt.get("address")
            addresses = {str(x).lower() for x in (address_filter if isinstance(address_filter, list) else [address_filter]) if x}
            topics = flt.get("topics") or []
            topic0 = topics[0] if topics else None
            topic0_set = {str(x).lower() for x in (topic0 if isinstance(topic0, list) else [topic0]) if x}
            wanted_addresses = {g["target"].lower() for g in guards if g.get("kind") in (1, 2)}
            address_swap_topics = set(SWAP_TOPICS) - {guard_attribution.V4_SWAP_TOPIC}
            if "address" in expected_families and wanted_addresses.issubset(addresses) and address_swap_topics.issubset(topic0_set):
                found_families.append("address")
                selected_logs.extend({**x, "_source_path": log_call.get("_source_path")} for x in log_call["result"] if isinstance(x, dict))
            if "v4_pool_id" in expected_families and guard_attribution.V4_POOL_MANAGER in addresses:
                topic1 = topics[1] if len(topics) > 1 else None
                topic1_set = {str(x).lower() for x in (topic1 if isinstance(topic1, list) else [topic1]) if x}
                wanted_ids = {g["pool_key"] for g in guards if g.get("kind") == 3}
                if wanted_ids.issubset(topic1_set) and guard_attribution.V4_SWAP_TOPIC in topic0_set:
                    found_families.append("v4_pool_id")
                    selected_logs.extend({**x, "_source_path": log_call.get("_source_path")} for x in log_call["result"] if isinstance(x, dict))
        call_proofs.append({"block": bn, "block_return_ok": bn in block_results,
                            "log_call_count": len(block_log_calls),
                            "expected_families": sorted(expected_families), "successful_log_families": sorted(found_families)})
    proof["block_proofs"] = call_proofs
    proof["conditions"]["fullblocks_returned"] = all(x["block_return_ok"] for x in call_proofs) and {x["block"] for x in call_proofs}.issuperset(set(expected_blocks))
    proof["conditions"]["log_families_per_block"] = all(set(x["successful_log_families"]) == families and len(x["successful_log_families"]) == len(families) and x["log_call_count"] == len(families) for x in call_proofs) and {x["block"] for x in call_proofs}.issuperset(set(expected_blocks))
    proof["complete"] = all(proof["conditions"].values())
    if proof["complete"]:
        proof["reason"] = "per_order_rpc_queries_verified"
    elif "reason" not in proof:
        proof["reason"] = "per_order_rpc_coverage_incomplete"
    return selected_logs, {"blocks": block_results, "coverage": {"no_rpc_error": proof["conditions"]["no_rpc_errors"],
            "empty_blocks_are_successfully_queried": proof["complete"], "successful_queries": sum(len(x["successful_log_families"]) for x in call_proofs),
            "queried_blocks": cov_blocks, "pool_keys": sorted(own_candidates)}}, proof, calls


def load_inputs(root):
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".json", ".jsonl", ".log", ".txt"))
    total_bytes = sum(p.stat().st_size for p in files)
    if total_bytes > MAX_INPUT_BYTES:
        raise ValueError(f"input budget exceeded: {total_bytes} > {MAX_INPUT_BYTES} bytes")
    provenance = [{"path": str(p), "sha256": sha256(p), "bytes": p.stat().st_size} for p in files]
    clock_offsets = []
    jsonl = []
    for p in files:
        if p.suffix != ".jsonl":
            continue
        source_rows = read_jsonl(p)
        rows = []
        for envelope in source_rows:
            if (envelope.get("kind", "").endswith("_snapshot") or envelope.get("kind") in ("sample", "file_snapshot")) and isinstance(envelope.get("lines"), list):
                wall_anchor, mono_anchor = as_int(envelope.get("wall_ns")), as_int(envelope.get("mono_ns"))
                if wall_anchor is not None and mono_anchor is not None:
                    clock_offsets.append(wall_anchor-mono_anchor)
                remote_path = envelope.get("path") or str(p)
                stage = "window" if "/window/" in str(remote_path) else "canary" if "/canary/" in str(remote_path) else None
                for line_no, raw in enumerate(envelope["lines"], 1):
                    try:
                        item = json.loads(raw) if isinstance(raw, str) else raw
                    except (TypeError, ValueError):
                        continue
                    if isinstance(item, dict):
                        item["_source_line"] = line_no
                        item["_source_path"] = f"{p}::{remote_path}"
                        item["_stage"] = envelope.get("stage") or stage or stage_from_path(p)
                        rows.append(item)
            elif "decoded_feed" in p.name and isinstance(envelope.get("transactions"), list):
                for item in envelope["transactions"]:
                    if isinstance(item, dict) and tx_hash(item):
                        rows.append({**envelope, **item, "kind": "feed_tx",
                                     "frame_mono_ns": first(envelope, "mono_ns", "frame_mono_ns"),
                                     "frame_wall_ns": first(envelope, "wall_ns", "frame_wall_ns"),
                                     "_source_path": str(p)})
            else:
                envelope["_source_path"] = str(p)
                envelope["_stage"] = envelope.get("_stage") or stage_from_path(p)
                rows.append(envelope)
        jsonl.append((p, rows))
    orders = {}
    diag = {}
    feed = []
    rpc_receipts = {}
    rpc_records_by_order = {}
    rpc_coverages_by_order = {}
    blocks = {}
    block_transactions = {}
    pool_logs = []
    batch_evals = {}
    log_arrivals = []
    competitor_rows = {}
    coverage = None
    for path, rows in jsonl:
        low = str(path).lower()
        for r in rows:
            rpc_order_hash = str(r.get("order_tx_hash") or "").lower()
            if rpc_order_hash and r.get("type") == "node_rpc_record":
                rpc_records_by_order.setdefault(rpc_order_hash, []).append({**r, "_source_path": r.get("_source_path", str(path))})
            elif rpc_order_hash and r.get("type") == "node_rpc_coverage":
                rpc_coverages_by_order[rpc_order_hash] = {**r, "_source_path": r.get("_source_path", str(path))}
            h = tx_hash(r)
            typ, msg = event_type(r)
            oid = first(r, "order_id") or first(msg, "order_id")
            if oid and typ in ("order_sent", "order_outcome"):
                orders.setdefault(str(oid), {}).update({**msg, **r, "stage": r.get("_stage", r.get("stage")), "_source_path": r.get("_source_path", str(path))})
            if oid and ("order_timing" in str(typ) or any(k in r for k in ("t_log_recv", "t_send_raw_returned"))):
                diag[str(oid)] = {**msg, **r, "_source_path": r.get("_source_path", str(path))}
            if r.get("record") == "canonical_batch_eval":
                bn = as_int(r.get("block"))
                if bn is not None:
                    batch_evals[bn] = {**r, "_source_path": r.get("_source_path", str(path))}
            if r.get("record") == "node_ws_log_arrival":
                log_arrivals.append({**r, "_source_path": r.get("_source_path", str(path))})
            if h and (r.get("kind") in ("feed_tx", "decoded_feed_tx", "feed_transaction") or r.get("source_kind") == "official_feed_decoded"):
                feed.append({**r, "_source_path": r.get("_source_path", str(path))})
            rpc_result = r.get("result")
            if not isinstance(rpc_result, (dict, list)) and isinstance(r.get("response"), dict):
                rpc_result = r["response"].get("result")
            if h is None and isinstance(rpc_result, dict):
                h = tx_hash(rpc_result)
            if h is None and r.get("method") == "eth_getTransactionReceipt" and isinstance(r.get("params"), list) and r["params"]:
                h = str(r["params"][0]).lower()
            if h is None and rpc_order_hash:
                h = rpc_order_hash
            if r.get("method") == "eth_getTransactionReceipt" and h and isinstance(rpc_result, dict) and rpc_result.get("logs") is not None:
                rpc_receipts[h] = {**rpc_result, "_source_path": r.get("_source_path", str(path))}
            if "receipt" in low and h and (r.get("logs") is not None or isinstance(rpc_result, dict) and rpc_result.get("logs") is not None):
                obj = rpc_result if isinstance(rpc_result, dict) else r
                if isinstance(obj, dict) and obj.get("logs") is not None:
                    rpc_receipts[h] = {**obj, "_source_path": r.get("_source_path", str(path))}
            if isinstance(rpc_result, list) and ("log" in low or r.get("method") == "eth_getLogs"):
                for log in rpc_result:
                    if isinstance(log, dict) and tx_hash(log):
                        pool_logs.append({**log, "_source_path": r.get("_source_path", str(path))})
            if "log" in low and r.get("address") and r.get("topics") and tx_hash(r):
                pool_logs.append({**r, "_source_path": r.get("_source_path", str(path))})
            block_obj = rpc_result if isinstance(rpc_result, dict) and rpc_result.get("transactions") is not None else r
            if r.get("method") == "eth_getBlockByNumber" and isinstance(rpc_result, dict) and isinstance(rpc_result.get("transactions"), list):
                bn = as_int(first(rpc_result, "number", "blockNumber"))
                if bn is not None:
                    blocks[bn] = {**rpc_result, "_source_path": r.get("_source_path", str(path))}
                    for tx_index, tx_obj in enumerate(rpc_result["transactions"]):
                        if isinstance(tx_obj, dict) and tx_hash(tx_obj):
                            block_transactions[tx_hash(tx_obj)] = {**tx_obj, "blockNumber": bn,
                                "transactionIndex": tx_obj.get("transactionIndex", tx_index),
                                "_source_path": r.get("_source_path", str(path))}
            if "block" in low and block_obj.get("transactions") is not None:
                bn = as_int(first(block_obj, "number", "blockNumber"))
                if bn is None:
                    bn = as_int(first(r, "block_number"))
                if bn is not None:
                    blocks[bn] = {**block_obj, "_source_path": r.get("_source_path", str(path))}
                    for tx_index, tx_obj in enumerate(block_obj.get("transactions", [])):
                        if isinstance(tx_obj, dict) and tx_hash(tx_obj):
                            block_transactions[tx_hash(tx_obj)] = {**tx_obj, "blockNumber": bn,
                                "transactionIndex": tx_obj.get("transactionIndex", tx_index),
                                "_source_path": r.get("_source_path", str(path))}
            if "competitor" in low or "guard_and_competitor" in low:
                if isinstance(r.get("orders"), list):
                    for x in r["orders"]:
                        if x.get("order_id"):
                            competitor_rows[str(x["order_id"])] = {**x, "_source_path": str(path)}
    for p in files:
        if p.name == "rpc-query-coverage.json":
            try:
                candidate = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(candidate, dict):
                    coverage = {**candidate, "_source_path": str(p)}
            except (OSError, ValueError):
                pass
    for p in files:
        if p.suffix == ".json" and ("competitor" in p.name or "guard_and_competitor" in p.name):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for x in data.get("orders", []):
                if x.get("order_id"):
                    competitor_rows[str(x["order_id"])] = {**x, "_source_path": str(p)}
    # T009 exports one-row-per-order summaries rather than events.
    for p in files:
        if p.name == "per_order.jsonl":
            for r in read_jsonl(p):
                oid = r.get("order_id")
                if oid:
                    orders.setdefault(str(oid), {}).update({**r, "_source_path": str(p)})
    history_evidence = scan_history(root, orders, diag, batch_evals, log_arrivals)
    for item in history_evidence.get("evidence", []):
        provenance.append({"path": item["path"], "sha256": item["sha256"], "bytes": Path(item["path"]).stat().st_size,
                           "history_recovered_records": item["recovered_records"]})
    clock_map = {"anchor_count": len(clock_offsets), "median_wall_minus_mono_ns": int(statistics.median(clock_offsets)) if clock_offsets else None,
                 "min_wall_minus_mono_ns": min(clock_offsets) if clock_offsets else None,
                 "max_wall_minus_mono_ns": max(clock_offsets) if clock_offsets else None,
                 "source": "snapshot envelope wall_ns minus mono_ns calibration; not an event timestamp"}
    return files, provenance, orders, diag, feed, rpc_receipts, blocks, competitor_rows, batch_evals, log_arrivals, block_transactions, pool_logs, clock_map, coverage, history_evidence, rpc_records_by_order, rpc_coverages_by_order


def matching_feed(feed, h):
    if not h:
        return None
    target = str(h).lower()
    found = [f for f in feed if tx_hash(f) == target]
    return min(found, key=lambda x: mono(x, "mono_ns", "received_mono_ns", "arrival_mono_ns", "recv_mono_ns") or 2**63) if found else None


def normalize(oid, order, timing, feed, receipts, blocks, comps, batch_evals=None, log_arrivals=None, clock_map=None, block_transactions=None, pool_logs=None, coverage=None, rpc_records_by_order=None, rpc_coverages_by_order=None):
    batch_evals = batch_evals or {}
    log_arrivals = log_arrivals or []
    clock_map = clock_map or {}
    block_transactions = block_transactions or {}
    pool_logs = pool_logs or []
    rpc_records_by_order = rpc_records_by_order or {}
    rpc_coverages_by_order = rpc_coverages_by_order or {}
    time_source = {**order, **timing}
    tx = tx_hash(order) or tx_hash(timing)
    rc = receipts.get(tx) if tx else None
    sent = mono(time_source, "t_send_raw_returned", "t_send_raw_returned_mono_ns", "t_send_returned_mono_ns")
    log_recv = mono(time_source, "t_log_recv", "t_log_recv_mono_ns")
    qb = as_int(first(order, "quote_block", "qb"))
    eval_source = "order_timing" if any(k in time_source for k in ("eval_start_ns", "eval_start_mono_ns", "t_eval_start")) else None
    eval_row = batch_evals.get(qb) if qb is not None else None
    eval_start = mono(time_source, "t_eval_start", "t_evalstart", "eval_start_mono_ns", "t_eval_start_mono_ns", "eval_start_ns")
    if eval_start is None and eval_row:
        eval_start = mono(eval_row, "eval_start_ns")
        eval_source = "same_qb_canonical_batch_eval"
    trigger_hash = first(time_source, "trigger_tx_hash", "trigger_hash", "trigger_tx")
    node_log = None
    engine_log_ns = mono(time_source, "t_log_recv", "t_log_recv_mono_ns")
    if trigger_hash is None and engine_log_ns is not None:
        exact = [x for x in log_arrivals if mono(x, "recv_ns") == engine_log_ns]
        exact_hashes = {tx_hash(x) for x in exact if tx_hash(x)}
        if len(exact_hashes) == 1:
            trigger_hash = next(iter(exact_hashes))
            node_log = exact[0]
    eval_block = as_int(node_log.get("block")) if node_log else qb
    if node_log and eval_block != qb and eval_block in batch_evals:
        eval_row = batch_evals[eval_block]
        eval_start = mono(eval_row, "eval_start_ns")
        eval_source = "exact_node_log_block_canonical_batch_eval"
    pipeline_done = mono(time_source, "t_pipeline_done", "t_pipeline_done_mono_ns")
    eval_end = mono(eval_row or {}, "eval_end_ns")
    eval_end_proof = {"eval_end_mono_ns": eval_end, "pipeline_done_mono_ns": pipeline_done,
                      "difference_ns": eval_end-pipeline_done if eval_end is not None and pipeline_done is not None else None,
                      "exact_match": eval_end == pipeline_done if eval_end is not None and pipeline_done is not None else None,
                      "basis": "same canonical_batch_eval block and order_timing monotonic value" if eval_end is not None and pipeline_done is not None else None}
    feedrow = matching_feed(feed, trigger_hash)
    feed_ns = mono(feedrow or {}, "mono_ns", "frame_mono_ns", "feed_mono_ns", "received_mono_ns", "arrival_mono_ns", "recv_mono_ns")
    own_feedrow = matching_feed(feed, tx)
    own_feed_ns = mono(own_feedrow or {}, "mono_ns", "frame_mono_ns", "feed_mono_ns", "received_mono_ns", "arrival_mono_ns", "recv_mono_ns")
    landing = as_int(first(rc or {}, "blockNumber", "landed_block"))
    idx = index_of(rc or {})
    block = blocks.get(landing) if landing is not None else None
    count = len(block.get("transactions", [])) if block and isinstance(block.get("transactions"), list) else as_int(first(order, "block_txs", "transaction_count"))
    pos = comps.get(oid, {})
    competitors = pos.get("swap_positions") or []
    trigger_hash = str(trigger_hash or "").lower()
    trigger_position = next((index_of(c) for c in competitors if trigger_hash and tx_hash(c) == trigger_hash), None)
    ownblock_comp = []
    for c in competitors:
        cb = as_int(c.get("block"))
        if cb is None or landing is None or cb < qb or cb > landing:
            continue
            ownblock_comp.append({"block": cb, "qb_offset": cb-qb if qb is not None else None,
                              "tx_hash": tx_hash(c), "from": c.get("from"), "to": c.get("to"),
                              "index": index_of(c), "block_count": as_int(c.get("block_txs")),
                              "relative_to_trigger": (index_of(c)-trigger_position if index_of(c) is not None and trigger_position is not None and cb == qb else None),
                              "source": pos.get("_source_path")})
    per_order_rpc = rpc_records_by_order.get(tx, []) if tx else []
    own_tx = block_transactions.get(tx, {}) if tx else {}
    if not own_tx:
        own_tx = next((r.get("result") for r in per_order_rpc if r.get("method") == "eth_getTransactionByHash" and isinstance(r.get("result"), dict)), {})
    pool_descriptors = decode_guard_pools(first(own_tx, "input", "data"))
    rpc_coverage_record = rpc_coverages_by_order.get(tx, {}) if tx else {}
    rpc_selected_logs, rpc_blocktx, rpc_coverage_proof, rpc_source_records = build_guard_rpc_evidence(
        tx, qb, landing, guard_attribution.decode_static_pool_guards(first(own_tx, "input", "data")),
        rpc_coverage_record, per_order_rpc, rc)
    attribution_logs = []
    attribution_seen = set()
    for log in list(rpc_selected_logs) + list(pool_logs):
        if not isinstance(log, dict) or not log.get("data"):
            continue
        log_key = (as_int(first(log, "blockNumber", "block_number")),
                   str(tx_hash(log) or "").lower(), str(first(log, "logIndex", "log_index") or "").lower(),
                   str(log.get("address", "")).lower(), str((log.get("topics") or [None, None])[1] if len(log.get("topics") or []) > 1 else "").lower())
        if log_key not in attribution_seen:
            attribution_seen.add(log_key)
            attribution_logs.append(log)
    attribution_block_map = {"blocks": dict(rpc_blocktx.get("blocks", {}))}
    for bn, b in blocks.items():
        if "transactions" in b:
            attribution_block_map["blocks"].setdefault(bn, b)
    verified_attribution_coverage = {"no_rpc_error": rpc_coverage_proof.get("complete") is True,
        "empty_blocks_are_successfully_queried": rpc_coverage_proof.get("complete") is True,
        "successful_queries": sum(len(x.get("successful_log_families", [])) for x in rpc_coverage_proof.get("block_proofs", [])),
        "queried_blocks": rpc_coverage_proof.get("queried_blocks", []), "pool_keys": rpc_coverage_proof.get("own_pool_candidates", [])}
    attribution_block_map["coverage"] = verified_attribution_coverage
    guard_attribution_result = guard_attribution.attribute_guard_skip(
        own_tx, rc or {}, qb, {"logs": attribution_logs, "coverage": verified_attribution_coverage}, attribution_block_map)
    expected_pool_keys = {("pool_id:" + p["pool_id"]) if p["kind"] == 3 else ("address:" + p["address"]) for p in pool_descriptors}
    selected_pool_logs = []
    for log in pool_logs:
        address = str(log.get("address", "")).lower()
        topics = [str(x).lower() for x in log.get("topics", [])]
        if not topics or topics[0] not in SWAP_TOPICS:
            continue
        if any((p["kind"] in (1, 2) and address == p["address"]) or
               (p["kind"] == 3 and address == p["address"] and len(topics) > 1 and topics[1] == p["pool_id"])
               for p in pool_descriptors):
            selected_pool_logs.append(log)
    def log_identity(log):
        topics = log.get("topics") or []
        return (as_int(first(log, "blockNumber", "block_number")),
                str(tx_hash(log) or "").lower(), str(first(log, "logIndex", "log_index") or "").lower(),
                str(log.get("address", "")).lower(),
                str(topics[1] if len(topics) > 1 else "").lower())
    deduplicated_logs = {}
    for log in selected_pool_logs:
        key = log_identity(log)
        if key[1]:
            deduplicated_logs.setdefault(key, log)
    selected_unique_logs = list(deduplicated_logs.values())
    pool_hits = {}
    for log in selected_unique_logs:
        txh = tx_hash(log)
        if not txh:
            continue
        address = str(log.get("address", "")).lower()
        topics = [str(x).lower() for x in log.get("topics", [])]
        if not topics or topics[0] not in SWAP_TOPICS:
            continue
        hit_keys = pool_hits.setdefault(txh, set())
        for pool in pool_descriptors:
            if pool["kind"] in (1, 2) and address == pool["address"]:
                hit_keys.add("address:" + address)
            elif pool["kind"] == 3 and address == pool["address"] and len(topics) > 1 and topics[1] == pool["pool_id"]:
                hit_keys.add("pool_id:" + pool["pool_id"])
    observed_log_blocks = sorted({as_int(first(lg, "blockNumber", "block_number")) for lg in pool_logs
                                  if as_int(first(lg, "blockNumber", "block_number")) is not None and qb is not None and landing is not None
                                  and qb <= as_int(first(lg, "blockNumber", "block_number")) <= landing})
    expected_block_numbers = list(range(qb, landing+1)) if qb is not None and landing is not None and 0 <= landing-qb <= 100 else []
    unobserved_block_numbers = [bn for bn in expected_block_numbers if bn not in observed_log_blocks]
    coverage_from = as_int(first(coverage or {}, "from_block", "fromBlock"))
    coverage_to = as_int(first(coverage or {}, "to_block", "toBlock"))
    coverage_ok = bool(coverage and coverage.get("exit") == 0 and coverage.get("no_rpc_error") is True
                       and coverage.get("empty_blocks_are_successfully_queried") is True
                       and coverage_from is not None and coverage_to is not None)
    covered_blocks = [bn for bn in expected_block_numbers if coverage_ok and coverage_from <= bn <= coverage_to]
    uncovered_blocks = [bn for bn in expected_block_numbers if bn not in covered_blocks]
    competitor_single = []
    competitor_both = []
    if len(expected_pool_keys) >= 1:
        for candidate_hash, touched in pool_hits.items():
            if candidate_hash in (tx, trigger_hash) or not touched:
                continue
            tx_obj = block_transactions.get(candidate_hash, {})
            cb = as_int(first(tx_obj, "blockNumber"))
            if cb is None or qb is None or landing is None or not (qb <= cb <= landing):
                continue
            cidx = index_of(tx_obj)
            row = {"block": cb, "qb_offset": cb-qb, "tx_hash": candidate_hash,
                "from": tx_obj.get("from"), "to": tx_obj.get("to"), "index": cidx,
                "block_count": len(blocks.get(cb, {}).get("transactions", [])) or None,
                "relative_to_trigger": None, "relative_block_to_trigger": None, "touched_pool_count": len(touched),
                "touched_pool_keys": sorted(touched),
                "source": sorted({x.get("_source_path") for x in selected_unique_logs if tx_hash(x) == candidate_hash and x.get("_source_path")}),
                "evidence": "raw swap logs touch selected guard pool(s); profit not established"}
            (competitor_both if expected_pool_keys.issubset(touched) else competitor_single).append(row)
    trigger_tx_obj = block_transactions.get(str(trigger_hash).lower()) if trigger_hash else None
    for c in competitor_single + competitor_both:
        if trigger_hash and eval_block is not None:
            c["relative_block_to_trigger"] = c["block"] - eval_block
        if trigger_tx_obj:
            if c.get("block") == as_int(first(trigger_tx_obj, "blockNumber")) and c.get("index") is not None and index_of(trigger_tx_obj) is not None:
                c["relative_to_trigger"] = c["index"]-index_of(trigger_tx_obj)
                c["relative_block_to_trigger"] = c["block"]-as_int(first(trigger_tx_obj, "blockNumber"))
    exec_topic = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
    skip_topic = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
    executed, skipped, gross, guard_index = [], [], None, None
    # Parent acceptance: outcome events must originate at the receipt's executor.
    executor_address = str((rc or {}).get("to") or (block_transactions.get(tx, {}) if block_transactions else {}).get("to") or "").lower()
    for log in (rc or {}).get("logs", []) or []:
        if as_int((rc or {}).get("status")) != 1 or not executor_address or str(log.get("address", "")).lower() != executor_address:
            continue
        topics = [str(t).lower() for t in log.get("topics", [])]
        data = str(log.get("data", "0x"))[2:]
        if topics and topics[0] == exec_topic:
            try:
                vals = bytes.fromhex(data)
                if len(vals) == 128:
                    executed.append(int.from_bytes(vals[96:128], "big"))
            except ValueError:
                pass
        elif topics and topics[0] == skip_topic:
            try:
                vals = bytes.fromhex(data)
                if len(vals) == 64:
                    skipped.append(int.from_bytes(vals[:32], "big"))
            except ValueError:
                pass
    if len(executed) == 1 and not skipped:
        gross = executed[0]
    if len(skipped) == 1 and not executed:
        guard_index = skipped[0]
    if guard_index is None:
        guard_index = as_int(first(order, "arbskip_guard_index", "skip_guard_index"))
    summary_result = first(order, "result", "trace_result")
    timing_points = {"feed_trigger_mono_ns": feed_ns, "log_recv_mono_ns": log_recv,
                     "engine_feed_arrival_mono_ns": mono(time_source, "t_feed_arrival"),
                     "eval_start_mono_ns": eval_start, "send_raw_returned_mono_ns": sent,
                     "own_tx_feed_mono_ns": own_feed_ns}
    def utc_from_ns(value):
        if value is None:
            return None
        try:
            return datetime.fromtimestamp(value / 1e9, tz=timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return None
    wall_ns = {
        "feed_trigger": mono(feedrow or {}, "wall_ns", "received_wall_ns", "arrival_wall_ns", "recv_wall_ns"),
        "log_recv": mono(time_source, "t_log_recv_wall_ns", "log_recv_wall_ns"),
        "eval_start": mono(time_source, "t_eval_start_wall_ns", "eval_start_wall_ns"),
        "send_raw_returned": as_int(first(order, "send_wall_estimate_ns", "t_send_raw_returned_wall_ns")),
        "own_tx_feed": mono(own_feedrow or {}, "wall_ns", "frame_wall_ns", "received_wall_ns"),
    }
    offset = wall_ns["feed_trigger"] - feed_ns if wall_ns["feed_trigger"] is not None and feed_ns is not None else clock_map.get("median_wall_minus_mono_ns")
    mono_points = {"feed_trigger": feed_ns, "log_recv": log_recv, "eval_start": eval_start,
                   "send_raw_returned": sent, "own_tx_feed": own_feed_ns}
    utc_values, utc_sources = {}, {}
    for name, event_wall in wall_ns.items():
        event_mono = mono_points.get(name)
        if event_wall is not None:
            utc_values[name] = utc_from_ns(event_wall)
            utc_sources[name] = "direct_wall_ns"
        elif offset is not None and event_mono is not None:
            utc_values[name] = utc_from_ns(event_mono + offset)
            utc_sources[name] = "estimated_from_same_node_wall_mono_calibration"
        else:
            utc_values[name] = None
            utc_sources[name] = None
    intervals = {
        "feed_to_log_ms": (log_recv-feed_ns)/1e6 if feed_ns is not None and log_recv is not None else None,
        "log_to_eval_ms": (eval_start-log_recv)/1e6 if eval_start is not None and log_recv is not None else None,
        "eval_to_send_ms": (sent-eval_start)/1e6 if sent is not None and eval_start is not None else None,
        "send_to_own_feed_ms": (own_feed_ns-sent)/1e6 if own_feed_ns is not None and sent is not None else None,
        "log_to_send_ms": (sent-log_recv)/1e6 if sent is not None and log_recv is not None else None,
    }
    return {
        "order_id": oid, "stage": first(order, "stage", "run_stage"), "tx_hash": tx,
        "trigger_tx_hash": trigger_hash, "quote_block": qb, "eval_block": eval_block, "eval_start_source": eval_source,
        "eval_end_alignment": eval_end_proof,
        "node_log_join": {"tx_hash": tx_hash(node_log), "recv_ns": mono(node_log or {}, "recv_ns"), "source": (node_log or {}).get("_source_path")},
        "times": timing_points, "times_utc": utc_values, "times_utc_source": utc_sources,
        "time_basis": {"feed": "collector monotonic if present", "engine": "engine monotonic ns", "cross_source_comparable": "only if same CLOCK_MONOTONIC host/source contract is evidenced"},
        "durations_ms": intervals,
        "landing": {"block": landing, "qb_plus_n": landing-qb if landing is not None and qb is not None else None,
                     "own_tx_feed_block": as_int(first(own_feedrow or {}, "block", "block_number", "seq", "sequence_number", "sequenceNumber")),
                     "own_tx_feed_index": index_of(own_feedrow or {}),
                     "index_zero_based": idx, "block_tx_count": count,
                     "position_source": (rc or {}).get("_source_path") or order.get("_source_path")},
        "competitors_single_pool_touch": competitor_single or None,
        "competitors_same_pool_pair": competitor_both or None,
        "competitor_search": {"guard_pool_keys_n": len(expected_pool_keys), "all_pool_log_rows_in_range": sum(1 for lg in pool_logs if qb is not None and landing is not None and qb <= (as_int(first(lg, "blockNumber", "block_number")) or -1) <= landing),
                              "pool_log_rows_by_source": {source: sum(1 for lg in selected_pool_logs if lg.get("_source_path") == source and qb is not None and landing is not None and qb <= (as_int(first(lg, "blockNumber", "block_number")) or -1) <= landing) for source in sorted({lg.get("_source_path") for lg in selected_pool_logs if lg.get("_source_path")})},
                              "selected_pool_log_rows_in_range_raw": sum(1 for lg in selected_pool_logs if qb is not None and landing is not None and qb <= (as_int(first(lg, "blockNumber", "block_number")) or -1) <= landing),
                              "selected_pool_log_rows_in_range_deduplicated": sum(1 for lg in selected_unique_logs if qb is not None and landing is not None and qb <= (as_int(first(lg, "blockNumber", "block_number")) or -1) <= landing),
                              "observed_log_blocks": observed_log_blocks, "expected_blocks_qb_through_landing": expected_block_numbers,
                              "blocks_without_observed_pool_log": unobserved_block_numbers,
                              "covered_blocks": covered_blocks, "uncovered_blocks": uncovered_blocks,
                              "coverage_source": (coverage or {}).get("_source_path"),
                              "coverage_assertion": "successful selected-pool Swap queries cover the listed blocks; zero matching Swap logs in a block is an observed zero for these filters" if coverage_ok else "UNKNOWN; no successful query-range evidence",
                              "zero_both_pool_touch_transactions_in_covered_range": len(competitor_both) == 0 if coverage_ok and not uncovered_blocks else None,
                              "completeness": "SELECTED_FILTERS_COVERED" if coverage_ok and not uncovered_blocks else "PARTIAL_OR_UNKNOWN"},
        "decoded_own_guard_pools": pool_descriptors or None,
        "competitor_evidence_source": pos.get("_source_path"),
        "result": {"arb_executed_gross_raw": gross, "arb_skipped_guard_index": guard_index,
                   "receipt_status": as_int(first(rc or {}, "status")),
                   "summary_result": summary_result,
                   "evidence": "receipt_log_topics" if gross is not None or skipped else "per_order_summary" if guard_index is not None or summary_result else "UNKNOWN"},
        "skip_attribution": {"class": guard_attribution_result.get("classification", "UNKNOWN"),
                             "evidence": guard_attribution_result.get("classified_evidence"),
                             "fact": {"evidence_label": guard_attribution_result.get("evidence_label"),
                                      "price_states": guard_attribution_result.get("price_states", []),
                                      "receipt_observed": guard_attribution_result.get("receipt_observed"),
                                      "price_source_transactions": sorted({s.get("source_tx") for s in guard_attribution_result.get("price_states", []) if s.get("source_tx")})},
                             "reason": guard_attribution_result.get("reason"),
                             "coverage": rpc_coverage_proof, "root_cause_established": False,
                             "tool_schema": guard_attribution_result.get("schema")},
        "source_paths": sorted(set(x for x in [order.get("_source_path"), timing.get("_source_path"), pos.get("_source_path"),
                             (eval_row or {}).get("_source_path"), (node_log or {}).get("_source_path"),
                             (feedrow or {}).get("_source_path"), (own_feedrow or {}).get("_source_path"), (rc or {}).get("_source_path"),
                             *[s for c in ownblock_comp for s in (c.get("source") if isinstance(c.get("source"), list) else [c.get("source")])],
                             *[lg.get("_source_path") for lg in selected_unique_logs],
                             *[r.get("_source_path") for r in rpc_source_records],
                             rpc_coverage_record.get("_source_path"),
                             *[lg.get("_source_path") for lg in attribution_logs],
                             (coverage or {}).get("_source_path"),
                             (block or {}).get("_source_path")] if x)),
        "raw_order": {k:v for k,v in order.items() if not k.startswith("_")},
        "raw_timing": {k:v for k,v in timing.items() if not k.startswith("_")},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("snapshot", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    _, provenance, orders, diag, feed, receipts, blocks, comps, batch_evals, log_arrivals, block_transactions, pool_logs, clock_map, coverage, history_evidence, rpc_records_by_order, rpc_coverages_by_order = load_inputs(args.snapshot)
    rows = [normalize(str(first(o, "order_id") or oid), o, diag.get(oid, diag.get(str(first(o, "order_id") or oid), {})), feed, receipts, blocks, comps, batch_evals, log_arrivals, clock_map, block_transactions, pool_logs, coverage, rpc_records_by_order, rpc_coverages_by_order) for oid, o in sorted(orders.items())]
    hashes = {x["path"]: x["sha256"] for x in provenance}
    for row in rows:
        row_hashes = {}
        for source_path in row["source_paths"]:
            actual = source_path if source_path in hashes else next((p for p in hashes if source_path.startswith(p + "::")), None)
            if actual:
                row_hashes[source_path] = hashes[actual]
        row["source_sha256"] = row_hashes
    payload = {"schema": "t006-analysis-v1", "snapshot_root": str(args.snapshot.resolve()), "clock_calibration": clock_map,
               "history_recovery": history_evidence,
               "orders": rows, "order_count": len(rows), "provenance": provenance}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"orders": len(rows), "feed_rows": len(feed), "receipts": len(receipts), "pool_logs": len(pool_logs),
                      "blocks": len(blocks), "competitor_orders": len(comps),
                      "history_recovered_order_records": history_evidence.get("recovered_order_records", 0),
                      "output": str(args.out), "source_files": len(provenance)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
