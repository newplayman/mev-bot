#!/usr/bin/env python3
"""Offline analysis of feed_arbos_probe JSONL; never opens a network connection."""
from __future__ import annotations
import argparse
import gzip
import hashlib
import json
import pathlib
import sys
from typing import Any, Iterable

EXPECTED_CHAIN_ID = 4663
SCHEMA = "feed_arbos_delta_analysis/1"
MAX_INPUT_BYTES = 512 * 1024 * 1024
HEADER_SOURCE = "UNBOUND"


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha_json(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def parse_q(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        try:
            return int(v, 16) if v.startswith("0x") else int(v)
        except ValueError:
            return None
    return None


def is_b256(v: Any) -> bool:
    if not isinstance(v, str) or not v.startswith("0x") or len(v) != 66:
        return False
    try:
        int(v[2:], 16)
        return True
    except ValueError:
        return False


def decode_arbos_header_version(
    header: Any,
    client_version: Any,
    source_lock: dict[str, Any] | None = None,
    source_lock_sha256: str | None = None,
) -> dict[str, Any]:
    source_tag = (source_lock.get("target_client_version") or source_lock.get("nitro_tag")) if isinstance(source_lock, dict) else None
    file_refs = source_lock.get("arbos_header_layout_sources", []) if isinstance(source_lock, dict) else []
    if isinstance(source_lock, dict) and not file_refs:
        file_refs = [entry for entry in source_lock.get("files", [])
                     if isinstance(entry, dict) and "arb_types" in str(entry.get("path", ""))]
    source_ref = file_refs if file_refs else HEADER_SOURCE
    tag_match = isinstance(source_tag, str) and source_tag in str(client_version)
    result = {
        "value": None,
        "status": "HEADER_FIELDS_MISSING_OR_UNSUPPORTED",
        "wire_source": source_ref,
        "source_tag": source_tag,
        "source_lock_sha256": source_lock_sha256,
        "source_tag_match": tag_match,
        "client_version": client_version,
    }
    if not isinstance(header, dict):
        return result
    extra = header.get("extraData")
    mix = header.get("mixHash", header.get("mixDigest"))
    difficulty = parse_q(header.get("difficulty"))
    base_fee = parse_q(header.get("baseFeePerGas"))
    if not isinstance(extra, str) or not extra.startswith("0x") or len(extra[2:]) != 64:
        return result
    if difficulty != 1 or base_fee is None or not isinstance(mix, str) or not mix.startswith("0x") or len(mix[2:]) != 64:
        return result
    try:
        raw = bytes.fromhex(mix[2:])
    except ValueError:
        return result
    result["value"] = int.from_bytes(raw[16:24], "big")
    result["status"] = "DECODED_HEADER_FIELD_SOURCE_BOUND" if result["source_tag_match"] else "DECODED_HEADER_FIELD_SOURCE_NOT_BOUND"
    result["mix_digest_hex"] = mix.lower()
    result["difficulty"] = difficulty
    result["base_fee_present"] = base_fee is not None
    result["extra_data_bytes"] = 32
    return result


def _field_diff(pre: dict[str, Any], post: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for key in sorted((set(pre) | set(post)) - {"storage"}):
        old_present, new_present = key in pre, key in post
        old, new = pre.get(key), post.get(key)
        changed = old_present and new_present and canonical(old) != canonical(new)
        if changed or not (old_present and new_present):
            out.append({
                "field": key,
                "old_present": old_present,
                "new_present": new_present,
                "old": old if old_present else None,
                "new": new if new_present else None,
                "comparable": old_present and new_present,
                "changed": changed if old_present and new_present else None,
                "missing_side_means_zero": False,
            })
    return out


def trace_deltas(trace: Any, address_labels: dict[str, str] | None = None) -> dict[str, Any]:
    labels = {k.lower(): v for k, v in (address_labels or {}).items()}
    if not isinstance(trace, dict) or not isinstance(trace.get("pre"), dict) or not isinstance(trace.get("post"), dict):
        return {"state_delta_status": "TRACE_GAP", "pre_account_count": None, "post_account_count": None,
                "accounts": [], "tracer_coverage": "NOT_ESTABLISHED"}
    pre, post = trace["pre"], trace["post"]
    rows = []
    comparable_changed_fields = 0
    unknown_side_fields = 0
    for address in sorted(set(pre) | set(post), key=str.lower):
        old_entry, new_entry = pre.get(address), post.get(address)
        old_ok, new_ok = isinstance(old_entry, dict), isinstance(new_entry, dict)
        if not old_ok:
            old_entry = {}
        if not new_ok:
            new_entry = {}
        fields = _field_diff(old_entry, new_entry)
        storage_old = old_entry.get("storage") if isinstance(old_entry.get("storage"), dict) else {}
        storage_new = new_entry.get("storage") if isinstance(new_entry.get("storage"), dict) else {}
        storage = []
        for slot in sorted(set(storage_old) | set(storage_new), key=str.lower):
            op, np = slot in storage_old, slot in storage_new
            ov, nv = storage_old.get(slot), storage_new.get(slot)
            comparable = op and np
            changed = comparable and canonical(ov) != canonical(nv)
            if changed or not comparable:
                storage.append({"slot": slot, "old_present": op, "new_present": np,
                                "old": ov if op else None, "new": nv if np else None,
                                "comparable": comparable,
                                "changed": changed if comparable else None,
                                "missing_side_means_zero": False})
        comparable_changed_fields += sum(1 for f in fields if f["changed"] is True)
        comparable_changed_fields += sum(1 for f in storage if f["changed"] is True)
        unknown_side_fields += sum(1 for f in fields if not f["comparable"])
        unknown_side_fields += sum(1 for f in storage if not f["comparable"])
        rows.append({"address": address, "label": labels.get(address.lower(), "UNCLASSIFIED"),
                     "pre_entry_present": old_ok, "post_entry_present": new_ok,
                     "pre_fields": sorted(old_entry), "post_fields": sorted(new_entry),
                     "field_deltas": fields, "storage_deltas": storage})
    if comparable_changed_fields:
        status = "TRACER_REPORTED_COMPARABLE_CHANGES"
    elif unknown_side_fields:
        status = "PARTIAL_FIELDS_WITH_UNKNOWN_SIDE"
    else:
        status = "NO_COMPARABLE_DELTA_REPORTED; ABSENCE_IS_NOT_NO_CHANGE"
    return {"state_delta_status": status, "pre_account_count": len(pre), "post_account_count": len(post),
            "account_union_count": len(rows), "comparable_changed_field_count": comparable_changed_fields,
            "one_sided_field_count": unknown_side_fields, "accounts": rows,
            "tracer_coverage": "NOT_ESTABLISHED", "absence_proves_no_change": False}


def iter_jsonl(path: pathlib.Path) -> Iterable[tuple[int, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    total = 0
    with opener(path, "rt", encoding="utf-8") as source:
        for line_no, line in enumerate(source, 1):
            total += len(line.encode("utf-8"))
            if total > MAX_INPUT_BYTES:
                raise ValueError(f"input decompressed bytes exceed {MAX_INPUT_BYTES}")
            try:
                yield line_no, json.loads(line)
            except json.JSONDecodeError as exc:
                yield line_no, {"_parse_error": str(exc)}


def load_runtime_evidence(path: pathlib.Path | None) -> tuple[dict[str, Any] | None, str | None]:
    if path is None:
        return None, None
    raw = path.read_bytes()
    payload = json.loads(raw)
    responses = payload.get("responses", []) if isinstance(payload, dict) else []
    by_method = {row.get("method"): row for row in responses if isinstance(row, dict)}
    chain = by_method.get("eth_chainId", {}).get("rpc", {}).get("result")
    version = by_method.get("web3_clientVersion", {}).get("rpc", {}).get("result")
    return {"chain_id": parse_q(chain), "client_version": version}, hashlib.sha256(raw).hexdigest()


def analyze_records(
    path: pathlib.Path,
    address_labels: dict[str, str] | None = None,
    source_lock: dict[str, Any] | None = None,
    source_lock_sha256: str | None = None,
    runtime_evidence: dict[str, Any] | None = None,
    runtime_evidence_sha256: str | None = None,
) -> list[dict[str, Any]]:
    blocks: dict[str, dict[str, Any]] = {}
    candidates: list[tuple[int, dict[str, Any]]] = []
    version_observations: list[tuple[int, dict[str, Any]]] = []
    anchored_version_observations: list[tuple[int, dict[str, Any]]] = []
    counts: dict[str, int] = {}
    for line_no, row in iter_jsonl(path):
        if not isinstance(row, dict):
            counts["non_object_rows"] = counts.get("non_object_rows", 0) + 1
            continue
        kind = row.get("kind", "UNKNOWN")
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "bounded_readonly_version":
            version_observations.append((line_no, row))
            for response in row.get("responses", []):
                if not isinstance(response, dict) or not isinstance(response.get("rpc"), dict):
                    continue
                result = response["rpc"].get("result")
                if response.get("method") == "eth_getBlockByNumber" and isinstance(result, dict) and isinstance(result.get("hash"), str):
                    header = {key: result.get(key) for key in (
                        "hash", "number", "parentHash", "stateRoot", "mixHash", "extraData",
                        "difficulty", "baseFeePerGas",
                    )}
                    blocks[result["hash"].lower()] = {"header": header, "line": line_no, "rpc_method": response.get("method")}
        if kind == "anchored_arbos_version_readonly":
            anchored_version_observations.append((line_no, row))
        if kind == "rpc" and isinstance(row.get("raw_result"), dict):
            block = row["raw_result"]
            block_hash = block.get("hash")
            if isinstance(block_hash, str):
                header = {key: block.get(key) for key in (
                    "hash", "number", "parentHash", "stateRoot", "mixHash", "extraData",
                    "difficulty", "baseFeePerGas",
                )}
                blocks[block_hash.lower()] = {"header": header, "line": line_no, "rpc_method": row.get("method")}
        if kind == "block_candidate":
            candidates.append((line_no, row))
            if len(candidates) > 3:
                raise ValueError("probe input contains more than 3 block_candidate records")
    source_hash = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                source_hash.update(chunk)
        source_sha = source_hash.hexdigest()
    except OSError:
        source_sha = None
    output = []
    for line_no, sample in candidates:
        tx0 = sample.get("tx0") if isinstance(sample.get("tx0"), dict) else {}
        trace_obj = sample.get("trace") if isinstance(sample.get("trace"), dict) else {}
        trace = trace_obj.get("result")
        tx_hash = tx0.get("hash")
        block_hash = sample.get("block_hash")
        parent_hash = sample.get("parent_hash")
        receipt = sample.get("receipt") if isinstance(sample.get("receipt"), dict) else {}
        receipt_result = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
        receipt_number = parse_q(receipt_result.get("blockNumber"))
        receipt_index = parse_q(receipt_result.get("transactionIndex"))
        trace_result_sha = sha_json(trace) if trace is not None else None
        checks = {
            "chain_id_4663": sample.get("chain_id") == EXPECTED_CHAIN_ID,
            "tx0_verified_startblock": tx0.get("eligible_start_block_tx0") is True,
            "receipt_bound_to_tx_and_block": receipt.get("binding") == "MATCHED",
            "receipt_result_tx_hash_match": str(receipt_result.get("transactionHash", "")).lower() == str(tx_hash).lower() and isinstance(tx_hash, str),
            "receipt_result_block_hash_match": str(receipt_result.get("blockHash", "")).lower() == str(block_hash).lower() and isinstance(block_hash, str),
            "receipt_result_block_number_match": receipt_number is not None and parse_q(sample.get("block_number")) is not None and receipt_number == parse_q(sample.get("block_number")),
            "receipt_result_index_zero": receipt_index == 0,
            "trace_bound_to_tx": trace_obj.get("tx_hash") == tx_hash and isinstance(tx_hash, str),
            "trace_result_hash_matches": trace_obj.get("sha256") == trace_result_sha and trace_result_sha is not None,
            "tx_hash_shape_valid": is_b256(tx_hash),
            "block_hash_present": is_b256(block_hash),
            "parent_hash_present": is_b256(parent_hash),
            "canonicality_stable": sample.get("reorg_status") == "CANONICAL_ANCESTRY_HASH_STABLE",
        }
        missing = [key for key, value in checks.items() if not value]
        current_header = blocks.get(str(block_hash).lower(), {})
        parent_header = blocks.get(str(parent_hash).lower(), {})
        client_version = sample.get("client_version")
        output.append({
            "schema": SCHEMA,
            "kind": "startblock_delta_analysis",
            "source": {"path": str(path), "sha256": source_sha, "line": line_no,
                       "trace_result_sha256": trace_result_sha,
                       "probe_trace_sha256": trace_obj.get("sha256")},
            "binding": {"block_number": sample.get("block_number"), "block_hash": block_hash,
                        "parent_hash": parent_hash, "tx_hash": tx_hash, "transaction_index": 0,
                        "checks": checks, "missing_checks": missing,
                        "usable_for_tx_bound_observation": not missing},
            "node": {"client_version": client_version,
                     "current_header_source_line": current_header.get("line"),
                     "parent_header_source_line": parent_header.get("line"),
                     "current_header_arbos_format_version": decode_arbos_header_version(current_header.get("header"), client_version, source_lock, source_lock_sha256),
                     "parent_header_arbos_format_version": decode_arbos_header_version(parent_header.get("header"), client_version, source_lock, source_lock_sha256),
                     "current_header_version_semantics": "post-block header metadata; not an independent runtime-state read",
                     "parent_header_version_semantics": "header metadata associated with parent block; source compatibility must be bound"},
            "receipt": {k: receipt.get(k) for k in ("status", "binding", "sha256")},
            "delta": trace_deltas(trace, address_labels),
            "interpretation_limits": {"trace_coverage": "UNKNOWN", "unreported_state_changes": "POSSIBLE",
                                      "empty_or_missing_diff_means_no_change": False,
                                      "balance_changes_are_profit": False,
                                      "address_roles_require_external_source_mapping": True},
        })
    for line_no, evidence in version_observations:
        response_by_method = {r.get("method"): r for r in evidence.get("responses", []) if isinstance(r, dict)}
        chain_result = response_by_method.get("eth_chainId", {}).get("rpc", {}).get("result")
        chain_id = parse_q(chain_result)
        client_version = response_by_method.get("web3_clientVersion", {}).get("rpc", {}).get("result")
        block_response = response_by_method.get("eth_getBlockByNumber", {}).get("rpc", {}).get("result")
        output.append({
            "schema": SCHEMA,
            "kind": "header_version_observation",
            "source": {"path": str(path), "sha256": source_sha, "line": line_no},
            "chain_id": chain_id,
            "chain_id_match_4663": chain_id == EXPECTED_CHAIN_ID,
            "client_version": client_version,
            "block_number": parse_q(block_response.get("number")) if isinstance(block_response, dict) else None,
            "block_hash": block_response.get("hash") if isinstance(block_response, dict) else None,
            "state_root": block_response.get("stateRoot") if isinstance(block_response, dict) else None,
            "header_fields": {key: block_response.get(key) for key in ("extraData", "mixHash", "difficulty", "baseFeePerGas")} if isinstance(block_response, dict) else None,
            "arbos_format_version": decode_arbos_header_version(block_response, client_version, source_lock, source_lock_sha256),
            "trace_state_delta": "NOT_SAMPLED",
        })
    for line_no, evidence in anchored_version_observations:
        responses = evidence.get("responses", [])
        before = next((r for r in responses if isinstance(r, dict) and r.get("method") == "eth_getBlockByNumber" and r.get("params", [None])[0] == "latest"), None)
        call = next((r for r in responses if isinstance(r, dict) and r.get("method") == "eth_call"), None)
        after = next((r for r in responses if isinstance(r, dict) and r.get("method") == "eth_getBlockByNumber" and isinstance(r.get("params"), list) and r["params"][0] != "latest"), None)
        before_block = before.get("rpc", {}).get("result", {}) if isinstance(before, dict) else {}
        after_block = after.get("rpc", {}).get("result", {}) if isinstance(after, dict) else {}
        call_params = call.get("params", []) if isinstance(call, dict) else []
        call_target = str(call_params[0].get("to", "")).lower() if len(call_params) > 0 and isinstance(call_params[0], dict) else ""
        call_data = str(call_params[0].get("data", "")).lower() if len(call_params) > 0 and isinstance(call_params[0], dict) else ""
        block_ref = call_params[1] if len(call_params) > 1 and isinstance(call_params[1], dict) else {}
        raw_result = call.get("rpc", {}).get("result") if isinstance(call, dict) else None
        raw_number = parse_q(raw_result)
        client_version = evidence.get("client_version") or (runtime_evidence or {}).get("client_version")
        source_tag = (source_lock.get("target_client_version") or source_lock.get("nitro_tag")) if isinstance(source_lock, dict) else None
        source_match = isinstance(source_tag, str) and source_tag in str(client_version)
        runtime_chain_id = evidence.get("chain_id")
        if runtime_chain_id is None and runtime_evidence is not None:
            runtime_chain_id = runtime_evidence.get("chain_id")
        anchor_hash = evidence.get("anchor_hash")
        anchored_checks = {
            "chain_id_4663": runtime_chain_id in (4663, "0x1237"),
            "source_version_matches": source_match,
            "call_method_eth_call": isinstance(call, dict) and call.get("method") == "eth_call",
            "target_arb_sys_0x64": call_target in ("0x64", "0x0000000000000000000000000000000000000064"),
            "selector_051038f2": call_data == "0x051038f2",
            "eip1898_anchor_required_canonical": block_ref.get("blockHash") == anchor_hash and block_ref.get("requireCanonical") is True,
            "before_after_anchor_hash_equal": before_block.get("hash") == anchor_hash == after_block.get("hash"),
            "response_says_hash_stable": evidence.get("canonical_hash_same") is True,
            "uint256_result_present": raw_number is not None and raw_number >= 55,
        }
        missing = [key for key, value in anchored_checks.items() if not value]
        output.append({
            "schema": SCHEMA,
            "kind": "anchored_arbos_version_observation",
            "source": {"path": str(path), "sha256": source_sha, "line": line_no,
                       "source_lock_sha256": source_lock_sha256,
                       "runtime_evidence_sha256": runtime_evidence_sha256},
            "node": {"client_version": client_version, "source_tag": source_tag,
                     "nitro_commit": source_lock.get("nitro_commit") if isinstance(source_lock, dict) else None,
                     "geth_submodule_commit": source_lock.get("go_ethereum_submodule_commit") if isinstance(source_lock, dict) else None},
            "anchor": {"hash": anchor_hash, "height": parse_q(before_block.get("number")),
                       "state_root": before_block.get("stateRoot"), "checks": anchored_checks,
                       "missing_checks": missing, "bound_observation": not missing},
            "rpc": {"method": call.get("method") if isinstance(call, dict) else None,
                    "params": call_params, "raw_result": raw_result,
                    "call_elapsed_ns": (call.get("done_mono_ns") - call.get("started_mono_ns")) if isinstance(call, dict) and isinstance(call.get("done_mono_ns"), int) and isinstance(call.get("started_mono_ns"), int) else None},
            "arbos_version": {"precompile_result": raw_number,
                               "internal_version": raw_number - 55 if raw_number is not None and raw_number >= 55 else None,
                               "interpretation_source": "nitro-v3.12.1-precompiles-ArbSys.go:66-69" if source_match else "UNBOUND"},
            "trace_state_delta": "NOT_SAMPLED",
        })
    output.append({"schema": SCHEMA, "kind": "analysis_summary", "source": {"path": str(path), "sha256": source_sha},
                   "input_kind_counts": counts, "candidate_count": len(candidates),
                   "header_version_observation_count": len(version_observations),
                   "anchored_arbos_version_observation_count": len(anchored_version_observations),
                   "trace_candidate_count": sum(1 for _, s in candidates if isinstance(s.get("trace"), dict)),
                   "status": "NO_TRACE_CANDIDATE" if not candidates else "ANALYZED_CANDIDATES",
                   "total_system_state_coverage": "UNKNOWN", "qualified": False})
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=pathlib.Path, help="probe JSONL or .jsonl.gz")
    parser.add_argument("--address-labels", type=pathlib.Path, help="optional JSON map address->evidence label")
    parser.add_argument("--source-lock", type=pathlib.Path, help="optional version/hash/source lock JSON; version binding is not assumed")
    parser.add_argument("--runtime-evidence", type=pathlib.Path, help="optional bounded eth_chainId + web3_clientVersion JSON")
    args = parser.parse_args()
    labels = json.loads(args.address_labels.read_text()) if args.address_labels else None
    source_lock = json.loads(args.source_lock.read_text()) if args.source_lock else None
    source_lock_sha256 = hashlib.sha256(args.source_lock.read_bytes()).hexdigest() if args.source_lock else None
    if isinstance(source_lock, dict) and args.source_lock:
        source_lock["_source_path"] = str(args.source_lock)
    runtime_evidence, runtime_evidence_sha256 = load_runtime_evidence(args.runtime_evidence)
    for row in analyze_records(args.input, labels, source_lock, source_lock_sha256, runtime_evidence, runtime_evidence_sha256):
        print(canonical(row))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"schema": SCHEMA, "kind": "analyzer_error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
