#!/usr/bin/env python3
"""Offline manifest validator and bounded runner for the modeled V3->V2 route."""
import argparse
import hashlib
import json
import math
import pathlib
import re
import subprocess
import sys

SUPPORTED_MODEL = "v3-token0-via-v2-token1-back-r1"
SUPPORTED_POOLS = {
    "v3": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "v2": "0x8803c117ccae7b5146297876c2a25df135141c4d",
}
SUPPORTED_TOKENS = {
    "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
    "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
}

class Reject(ValueError):
    pass

def sha256(path):
    h = hashlib.sha256()
    with pathlib.Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def load_json(path):
    return json.loads(pathlib.Path(path).read_text())

def resolve(root, row, key):
    p = (root / row[key]["path"]).resolve()
    if not p.is_file():
        raise Reject(f"MISSING:{key}:{row[key]['path']}")
    got = sha256(p)
    if got.lower() != row[key].get("sha256", "").lower():
        raise Reject(f"SHA_MISMATCH:{key}:{got}")
    return p

def _number(value):
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    raise Reject("NUMBER_UNKNOWN")

def ensure_distinct_ids(rows):
    seen_hash, seen_number = set(), set()
    for i, row in enumerate(rows):
        ident = row.get("identity", {})
        n, h = ident.get("block_number"), ident.get("block_hash", "").lower()
        if not isinstance(n, int) or not h.startswith("0x"):
            raise Reject(f"IDENTITY_UNKNOWN:{i}")
        if h in seen_hash or n in seen_number:
            raise Reject(f"DUPLICATE_BLOCK:{i}:{n}:{h}")
        seen_hash.add(h); seen_number.add(n)
    return len(seen_hash)

def ensure_distinct_events(rows):
    seen=set()
    for i,row in enumerate(rows):
        ident=row.get("identity",{})
        tx=ident.get("trigger_tx_hash","").lower();index=ident.get("trigger_index")
        if not _block_hash(tx) or not _exact_int(index):
            raise Reject(f"EVENT_IDENTITY_UNKNOWN:{i}")
        key=(tx,index)
        if key in seen:
            raise Reject(f"DUPLICATE_EVENT:{i}:{tx}:{index}")
        seen.add(key)
    return len(seen)

def validate_route_meta(meta, packet, row, root):
    if meta.get("model_id") != SUPPORTED_MODEL:
        raise Reject("UNSUPPORTED_ROUTE_MODEL")
    legs = meta.get("legs")
    if not isinstance(legs, list) or len(legs) != 2:
        raise Reject("UNSUPPORTED_LEG_COUNT")
    expected = [
        ("v3", SUPPORTED_POOLS["v3"], SUPPORTED_TOKENS["token0"], SUPPORTED_TOKENS["token1"], 100, [0, 4]),
        ("v2", SUPPORTED_POOLS["v2"], SUPPORTED_TOKENS["token1"], SUPPORTED_TOKENS["token0"], 30, [8]),
    ]
    for i, (leg, exp) in enumerate(zip(legs, expected)):
        venue, pool, token_in, token_out, fee, slots = exp
        if (leg.get("venue"), leg.get("pool_address", "").lower(), leg.get("token_in", "").lower(), leg.get("token_out", "").lower(), leg.get("fee_parameter"), leg.get("storage_slots")) != exp:
            raise Reject(f"ROUTE_MODEL_FIELD_UNKNOWN_OR_UNSUPPORTED:{i}")
        if leg.get("layout_status") != "PROVEN" or not leg.get("runtime_code_sha256"):
            raise Reject(f"LAYOUT_OR_RUNTIME_UNKNOWN:{i}")
        proof = leg.get("layout_proof", {})
        proof_path = (root / proof.get("path", "")).resolve()
        if not proof_path.is_file() or sha256(proof_path) != proof.get("sha256"):
            raise Reject(f"LAYOUT_PROOF_SHA_UNKNOWN:{i}")
        proof_data = load_json(proof_path)
        if not all(proof_data.get("layout_getter_checks", {}).values()):
            raise Reject(f"LAYOUT_CHECK_FAILED:{i}")
        source_key = "v3" if venue == "v3" else "v2"
        if proof_data.get("runtime_hashes_sha256", {}).get(source_key) != leg["runtime_code_sha256"]:
            raise Reject(f"RUNTIME_PROOF_MISMATCH:{i}")
        trace_array = packet.get("prestate_raw")
        ci = row.get("competitor_index")
        if not isinstance(trace_array, list) or ci >= len(trace_array):
            raise Reject("COMPETITOR_PRESTATE_MISSING")
        accounts = trace_array[ci].get("result", {})
        account = next((v for a, v in accounts.items() if a.lower() == pool), None)
        code = account.get("code") if isinstance(account, dict) else None
        if not isinstance(code, str) or not code.startswith("0x"):
            raise Reject(f"POOL_RUNTIME_CODE_UNKNOWN:{i}")
        code_bytes = bytes.fromhex(code[2:])
        if hashlib.sha256(code_bytes).hexdigest() != leg["runtime_code_sha256"]:
            raise Reject(f"POOL_RUNTIME_CODE_HASH_DIFF:{i}")
    if meta.get("v3_tick_spacing") != 1 or meta.get("v3_fee_pips") != 100:
        raise Reject("V3_FEE_OR_SPACING_UNKNOWN")
    fee_ref = meta.get("v2_fee_source", {})
    fee_path = (root / fee_ref.get("path", "")).resolve()
    if not fee_path.is_file() or sha256(fee_path) != fee_ref.get("sha256"):
        raise Reject("V2_FEE_SOURCE_SHA_UNKNOWN")
    if meta.get("v2_fee_numerator") != 30 or meta.get("v2_fee_denominator") != 10000 or meta.get("v2_fee_verified") is not True:
        raise Reject("V2_FEE_UNKNOWN_OR_UNVERIFIED")
    fee_text = fee_path.read_text()
    factory = meta.get("v2_factory", "").lower()
    section = re.search(r'\[factories\."' + re.escape(factory) + r'"\](.*?)(?=\n\[|\Z)', fee_text, re.S | re.I)
    if not section or not re.search(r"fee_numerator\s*=\s*30\b", section.group(1)) or not re.search(r"fee_denominator\s*=\s*10000\b", section.group(1)) or not re.search(r"verified\s*=\s*true\b", section.group(1)):
        raise Reject("V2_FEE_TABLE_CONTENT_UNVERIFIED")
    return True

def validate_event(root, row):
    if row.get("schema") != "m4_g1_prepared_trigger_fixture_v1":
        raise Reject("FIXTURE_SCHEMA_UNKNOWN")
    packet_path = resolve(root, row, "packet")
    parent_path = resolve(root, row, "parent_bundle")
    registry_path = resolve(root, row, "registry")
    fee_path = resolve(root, row, "fee_table")
    raw_path = resolve(root, row, "trigger_raw")
    route_path = resolve(root, row, "route_meta")
    packet = load_json(packet_path); parent = load_json(parent_path); registry = load_json(registry_path); meta = load_json(route_path)
    n = _number(packet.get("block_number")); h = packet.get("block_hash", "").lower()
    block = packet.get("block_raw", {})
    if n != _number(block.get("number")) or h != block.get("hash", "").lower():
        raise Reject("PACKET_HEADER_IDENTITY_DIFF")
    if n != row["identity"].get("block_number") or h != row["identity"].get("block_hash", "").lower():
        raise Reject("MANIFEST_PACKET_IDENTITY_DIFF")
    target = parent.get("target_block", {})
    if _number(target.get("number")) != n or target.get("hash", "").lower() != h:
        raise Reject("PARENT_BUNDLE_TARGET_DIFF")
    parent_hash = block.get("parentHash", "").lower()
    parent_closure = parent.get("parent_block", {})
    if target.get("parent_hash", "").lower() != parent_hash or parent_closure.get("rpc_header1_hash", "").lower() != parent_hash or parent_closure.get("rpc_header2_closure_hash", "").lower() != parent_hash or parent_closure.get("header_matches_target_parenthash") is not True:
        raise Reject("PARENT_HEADER_CLOSURE_UNKNOWN")
    ti, ci = row.get("trigger_index"), row.get("competitor_index")
    txs, traces = block.get("transactions", []), packet.get("prestate_raw", [])
    if not isinstance(ti, int) or not isinstance(ci, int) or ti < 0 or ci <= ti or ci >= len(txs):
        raise Reject("TRIGGER_OR_ROUTE_INDEX_INVALID")
    trigger, route_tx = txs[ti], txs[ci]
    if row["identity"].get("trigger_index") != ti or row["identity"].get("trigger_tx_hash", "").lower() != trigger.get("hash", "").lower():
        raise Reject("MANIFEST_TRIGGER_IDENTITY_DIFF")
    if _number(trigger.get("type")) not in (0, 2):
        raise Reject("TRIGGER_TYPE_UNSUPPORTED")
    if len(traces) <= ci or traces[ti].get("txHash", "").lower() != trigger.get("hash", "").lower() or traces[ci].get("txHash", "").lower() != route_tx.get("hash", "").lower():
        raise Reject("TRACE_IDENTITY_UNKNOWN")
    raw_hex = raw_path.read_text().strip().removeprefix("0x")
    raw_bytes = bytes.fromhex(raw_hex)
    if hashlib.sha256(raw_bytes).hexdigest() != row["trigger_raw"].get("bytes_sha256"):
        raise Reject("TRIGGER_RAW_SHA_DIFF")
    # The Rust runner performs EIP-2718 decode and Keccak comparison against the tx hash.
    if len(raw_bytes) == 0:
        raise Reject("TRIGGER_RAW_EMPTY")
    if row["trigger_raw"].get("source") != "typed_rpc_fields_reencoded":
        raise Reject("TRIGGER_RAW_PROVENANCE_UNKNOWN")
    registry_row = next((r for r in registry.get("routes", []) if r.get("candidate_id_tx_hash", "").lower() == route_tx.get("hash", "").lower()), None)
    if not registry_row or registry_row.get("block_number") != n or registry_row.get("transaction_index") != ci:
        raise Reject("REGISTRY_ROUTE_IDENTITY_DIFF")
    parent_storage = packet.get("parent_pool_storage", [])
    bundle_pools = parent.get("pools_parent_storage", {})
    flattened = {p.get("address", "").lower(): {int(s.get("slot", -1)): s.get("parent_val") for s in p.get("slots", [])} for p in parent_storage}
    for key, expected_slots in (("v3_pool", {0, 4}), ("v2_pool", {8})):
        pool = bundle_pools.get(key, {}); address = pool.get("address", "").lower()
        vals = {int(s.get("slot", -1)): s.get("parent_val") for s in pool.get("slots", [])}
        if set(vals) != expected_slots or flattened.get(address) != vals:
            raise Reject(f"PARENT_POOL_STORAGE_BINDING_UNKNOWN:{key}")
    cache = packet.get("prepared_cache", {})
    first_touch = cache.get("first_touch_field_proofs") if isinstance(cache, dict) else None
    if not isinstance(first_touch, dict) or not first_touch:
        raise Reject("PREPARED_CACHE_PROVENANCE_MISSING")
    cache_field_status = {}
    for address in (SUPPORTED_POOLS["v3"], SUPPORTED_POOLS["v2"]):
        item = next((v for a, v in first_touch.items() if a.lower() == address), None)
        if item is None:
            cache_field_status[address] = {"status":"UNKNOWN_NOT_IN_PARENT_FIRST_TOUCH","code":"UNKNOWN","nonce":"UNKNOWN","balance":"UNKNOWN"}
        else:
            proof = item.get("provenance", {})
            if _number(proof.get("parent_block", -1)) != n - 1 or proof.get("parent_hash", "").lower() != parent_hash:
                raise Reject(f"POOL_ACCOUNT_FIELDS_WRONG_PARENT:{address}")
            values = item.get("values", {})
            cache_field_status[address] = {"status":"PRESENT_PARENT_PROOF","code":"KNOWN" if "code" in values else "UNKNOWN","nonce":"KNOWN" if "nonce" in values else "UNKNOWN","balance":"KNOWN" if "balance" in values else "UNKNOWN"}
    validate_route_meta(meta, packet, row, root)
    return {"packet_path":packet_path,"registry_path":registry_path,"fee_path":fee_path,"raw_path":raw_path,"identity":{"block_number":n,"block_hash":h,"trigger_tx_hash":trigger["hash"],"trigger_index":ti,"competitor_tx_hash":route_tx["hash"],"competitor_index":ci},"packet":packet,"meta":meta,"raw_bytes":len(raw_bytes),"cache_field_status":cache_field_status,"cache_fields_complete":all(v["status"]=="PRESENT_PARENT_PROOF" and v["code"]=="KNOWN" and v["nonce"]=="KNOWN" and v["balance"]=="KNOWN" for v in cache_field_status.values())}

def _exact_int(value, minimum=0):
    return type(value) is int and value >= minimum

def _hex_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None

def _block_hash(value):
    return isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", value) is not None

def _norm_hex(value):
    if not isinstance(value, str) or not value.startswith("0x"):
        return None
    body=value[2:].lower().lstrip("0")
    return body or "0"

def _rlp_one(data, pos=0):
    if pos >= len(data):
        raise ValueError("RLP_TRUNCATED")
    prefix=data[pos]
    if prefix <= 0x7f:
        return data[pos:pos+1],pos+1
    if prefix <= 0xb7:
        length=prefix-0x80;start=pos+1;end=start+length
        if end>len(data): raise ValueError("RLP_TRUNCATED_STRING")
        return data[start:end],end
    if prefix <= 0xbf:
        ll=prefix-0xb7;start=pos+1;endlen=start+ll
        if endlen>len(data): raise ValueError("RLP_TRUNCATED_STRING_LENGTH")
        length=int.from_bytes(data[start:endlen],"big");end=endlen+length
        if end>len(data): raise ValueError("RLP_TRUNCATED_LONG_STRING")
        return data[endlen:end],end
    if prefix <= 0xf7:
        length=prefix-0xc0;start=pos+1;end=start+length
    else:
        ll=prefix-0xf7;start=pos+1;endlen=start+ll
        if endlen>len(data): raise ValueError("RLP_TRUNCATED_LIST_LENGTH")
        length=int.from_bytes(data[start:endlen],"big");start=endlen;end=start+length
    if end>len(data): raise ValueError("RLP_TRUNCATED_LIST")
    values=[];cursor=start
    while cursor<end:
        value,cursor=_rlp_one(data,cursor);values.append(value)
    if cursor!=end: raise ValueError("RLP_LIST_BOUNDARY")
    return values,end

def _int_bytes(value):
    if not isinstance(value,bytes): raise ValueError("RLP_INTEGER_TYPE")
    return int.from_bytes(value,"big")

def event_qualified(result):
    """Validate one actual CLI row's internal evidence; caller still binds process/source/manifest."""
    try:
        if not isinstance(result, dict) or result.get("schema") != "m4_g1_trigger_prefix_replay_r3":
            return False
        n=result.get("block_number"); block_hash=result.get("block_hash")
        if not _exact_int(n, 1) or not _block_hash(block_hash):
            return False
        trigger=result.get("trigger"); competitor=result.get("competitor")
        if not isinstance(trigger, dict) or not isinstance(competitor, dict):
            return False
        ti=trigger.get("index"); ci=competitor.get("index")
        if not _exact_int(ti) or not _exact_int(ci) or ci <= ti:
            return False
        if trigger.get("type") not in ("0x0", "0x2") or trigger.get("matches_rpc_hash") is not True:
            return False
        if trigger.get("hash") != trigger.get("typed_raw_keccak256") or not _block_hash(trigger.get("hash")):
            return False
        if not _exact_int(trigger.get("typed_raw_bytes"), 1) or not _hex_digest(trigger.get("typed_raw_sha256")):
            return False
        if competitor.get("prestate_identity_matches") is not True or competitor.get("route_registry_identity_ok") is not True:
            return False
        p=result.get("prefix")
        if not isinstance(p, dict):
            return False
        if p.get("revm_verdict") != "Qualified" or p.get("revm_is_qualified") is not True or p.get("status") != "QUALIFIED":
            return False
        if not _exact_int(p.get("receipt_status_diff_n")) or p.get("receipt_status_diff_n") != 0 or p.get("cache_miss") is not False or not _exact_int(p.get("cache_miss_count")) or p.get("cache_miss_count") != 0:
            return False
        if p.get("cache_fields_complete") is not True:
            return False
        if p.get("slot_match_n") != 3 or p.get("slot_diff_n") != 0 or p.get("slot_unknown_n") != 0:
            return False
        slots=p.get("slots")
        if not isinstance(slots, list) or len(slots) != 3:
            return False
        if any(s.get("status") != "MATCH" or _norm_hex(s.get("expected_index2_prestate")) != _norm_hex(s.get("revm_prefix_poststate")) or _norm_hex(s.get("expected_index2_prestate")) is None for s in slots):
            return False
        if p.get("executed_indices") != list(range(ti + 1)) or p.get("trigger_index") != ti:
            return False
        span=result.get("continuous_span")
        if not isinstance(span, dict) or span.get("monotonic_valid") is not True or span.get("n_event") != 1:
            return False
        total=span.get("same_event_monotonic_total_ns")
        if not _exact_int(total, 1) or span.get("recovery_is_included_in_sign_and_total") is not True:
            return False
        stages=[span.get("decode_ns"),span.get("apply_ns"),span.get("quote_ns"),span.get("abi_ns"),span.get("sign_ns_including_recovery")]
        if any(not _exact_int(v) for v in stages):
            return False
        if any(v == 0 for v in stages) or span.get("timing_stage_order") != ["decode","apply","quote","abi","sign"]:
            return False
        stage_sum=sum(stages)
        if stage_sum > total or span.get("measured_segment_sum_ns") != stage_sum:
            return False
        tail=span.get("result")
        if not isinstance(tail, dict) or tail.get("status") != "QUOTED" or tail.get("slot_match_n") != 3:
            return False
        for outer,inner in (("quote_ns","quote_ns"),("abi_ns","abi_ns"),("sign_ns_including_recovery","sign_ns_including_recovery")):
            if not _exact_int(tail.get(inner)) or span.get(outer) != tail.get(inner):
                return False
        if tail.get("fee_v2_verified") is not True or tail.get("candidate_for_send") is not False:
            return False
        if not _exact_int(tail.get("ticks_crossed")) or tail.get("ticks_crossed") != 0:
            return False
        sign=tail.get("sign")
        if not isinstance(sign, dict) or sign.get("status") != "TEST_ONLY_BENCH_SIGNATURE_RECOVERED" or sign.get("recover_matches") is not True:
            return False
        if sign.get("isolated_chain_id") != 0 or sign.get("to") != "INERT_TO" or sign.get("broadcast") is not False:
            return False
        quote_sha=tail.get("calldata_sha256"); signed_sha=sign.get("calldata_sha256")
        calldata_hex=sign.get("calldata_hex")
        if not _hex_digest(quote_sha) or signed_sha != quote_sha or not isinstance(calldata_hex, str) or not calldata_hex.startswith("0x"):
            return False
        calldata=bytes.fromhex(calldata_hex[2:])
        if hashlib.sha256(calldata).hexdigest() != quote_sha.lower() or len(calldata) != tail.get("calldata_bytes") or len(calldata) != sign.get("calldata_bytes"):
            return False
        signed_hex=sign.get("signed_envelope_hex")
        if not isinstance(signed_hex, str) or not signed_hex.startswith("0x"):
            return False
        signed=bytes.fromhex(signed_hex[2:])
        if not _hex_digest(sign.get("signed_envelope_sha256")) or hashlib.sha256(signed).hexdigest() != sign["signed_envelope_sha256"].lower() or len(signed) != sign.get("signed_envelope_bytes"):
            return False
        if not signed.startswith(b"\x02"):
            return False
        decoded,end=_rlp_one(signed,1)
        if end != len(signed) or not isinstance(decoded,list) or len(decoded)!=12:
            return False
        if _int_bytes(decoded[0])!=0 or decoded[5] != bytes.fromhex("11"*20) or _int_bytes(decoded[6])!=0 or decoded[7] != calldata or decoded[8] != []:
            return False
        outer_sign=result.get("payload_and_sign")
        if not isinstance(outer_sign, dict) or outer_sign.get("calldata_sha256") != quote_sha or outer_sign.get("signed_envelope_sha256") != sign.get("signed_envelope_sha256") or outer_sign.get("recover_matches") is not True:
            return False
        policy=result.get("policy")
        if not isinstance(policy, dict) or policy.get("live") is not False or policy.get("wallet_key_access") is not False or policy.get("broadcast") is not False:
            return False
        return True
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False

def nearest_rank(values, percentile):
    if not values:
        raise Reject("QUANTILE_EMPTY_DENOMINATOR")
    ordered=sorted(values)
    rank=max(1, math.ceil(percentile * len(ordered)))
    return ordered[rank-1]

def _record_is_qualified(r):
    if not isinstance(r, dict) or r.get("qualified") is not True or r.get("pipeline_qualified") is not True or r.get("identity_ok") is not True or r.get("cache_fields_complete") is not True or not _exact_int(r.get("exit")) or r.get("exit") != 0 or r.get("event_qualified") is not True or r.get("span_valid") is not True:
        return False
    ident=r.get("identity")
    if not isinstance(ident, dict) or not _exact_int(ident.get("block_number"), 1) or not _block_hash(ident.get("block_hash")) or not _block_hash(ident.get("trigger_tx_hash")) or not _exact_int(ident.get("trigger_index")) or not _block_hash(ident.get("competitor_tx_hash")) or not _exact_int(ident.get("competitor_index")) or ident["competitor_index"] <= ident["trigger_index"]:
        return False
    if not _exact_int(r.get("span_ns"), 1) or not _hex_digest(r.get("result_sha256")) or not all(_hex_digest(r.get(k)) for k in ("manifest_sha256","binary_sha256","cli_source_sha256","blockpack_source_sha256")):
        return False
    return True

def summarize(records, min_n=20, threshold_ns=5_000_000):
    if not _exact_int(min_n, 1) or not _exact_int(threshold_ns, 1):
        raise Reject("SUMMARY_POLICY_INVALID")
    qualified=[r for r in records if _record_is_qualified(r)]
    identities=[{"identity":{"block_number":r["identity"]["block_number"],"block_hash":r["identity"]["block_hash"]}} for r in qualified]
    if identities:
        ensure_distinct_ids(identities)
        ensure_distinct_events([{"identity":r["identity"]} for r in qualified])
    n=len(qualified)
    if n < min_n:
        return {"qualified_n":n,"required_n":min_n,"rejected_record_n":len(records)-n,"sample_status":"DEGENERATE","quantiles":None,"verdict":"NOT_EVALUATED"}
    vals=[r["span_ns"] for r in qualified]
    p50=nearest_rank(vals,.50); p90=nearest_rank(vals,.90)
    verdict="G1计时PASS(保守上界，非i4i实测)" if p50<=threshold_ns else "OVER_LIMIT_STOP"
    return {"qualified_n":n,"required_n":min_n,"rejected_record_n":len(records)-n,"sample_status":"COMPUTABLE","quantile_method":"nearest-rank ceil(p*n)","p50_ns":p50,"p90_ns":p90,"threshold_ns":threshold_ns,"verdict":verdict}

def validate_build_provenance(root, manifest, binary):
    build=manifest.get("build_provenance")
    if not isinstance(build,dict):
        raise Reject("BUILD_PROVENANCE_MISSING")
    source_expected={
        "runner_source_sha256":(pathlib.Path(__file__).resolve(),build.get("runner_source_sha256")),
        "cli_source_sha256":((root/build.get("cli_source_path","")).resolve(),build.get("cli_source_sha256")),
        "blockpack_source_sha256":((root/build.get("blockpack_source_path","")).resolve(),build.get("blockpack_source_sha256")),
    }
    for field,(path,want) in source_expected.items():
        if not isinstance(want,str) or not _hex_digest(want) or not path.is_file():
            raise Reject(f"SOURCE_PROVENANCE_MISSING:{field}")
        got=sha256(path)
        if got.lower()!=want.lower():
            raise Reject(f"SOURCE_PROVENANCE_SHA_DIFF:{field}:{got}")
    if build.get("status") != "BUILT_RELEASE":
        raise Reject("BUILD_PROVENANCE_NOT_BUILT_RELEASE")
    expected={"binary_sha256":(pathlib.Path(binary).resolve(),build.get("binary_sha256"))}
    for field,(path,want) in expected.items():
        if not isinstance(want,str) or not _hex_digest(want) or not path.is_file():
            raise Reject(f"BUILD_PROVENANCE_MISSING:{field}")
        got=sha256(path)
        if got.lower()!=want.lower():
            raise Reject(f"BUILD_PROVENANCE_SHA_DIFF:{field}:{got}")
    if build.get("profile") != "release":
        raise Reject("BUILD_PROFILE_NOT_RELEASE")
    # Root mechanical fix: validated source hashes live in source_expected, not binary-only expected.
    return {**{k:v[1] for k,v in source_expected.items()}, **{k:v[1] for k,v in expected.items()}}

def run(manifest_path, binary, output_dir):
    manifest_path=pathlib.Path(manifest_path).resolve(); root=manifest_path.parent
    manifest=load_json(manifest_path)
    if manifest.get("schema") != "m4_g1_amd20_manifest_v1":
        raise Reject("MANIFEST_SCHEMA_UNKNOWN")
    provenance=validate_build_provenance(root,manifest,binary)
    rows=manifest.get("events")
    if not isinstance(rows,list) or not rows:
        raise Reject("MANIFEST_EVENTS_EMPTY")
    distinct_count=ensure_distinct_ids(rows)
    distinct_event_count=ensure_distinct_events(rows)
    validated=[]; rejected=[]
    for index,row in enumerate(rows):
        try: validated.append((index,row,validate_event(root,row)))
        except Exception as e: rejected.append({"manifest_index":index,"status":"REJECTED","reason":str(e)})
    out=pathlib.Path(output_dir)
    out.mkdir(parents=True,exist_ok=False)
    records=[]; raw_lines=[]
    for index,row,event in validated:
        ident=event["identity"]; basename=f"event-{ident['block_number']}-{ident['block_hash'][2:14]}"
        result_path=out/f"{basename}.json"; stdout_path=out/f"{basename}.stdout";stderr_path=out/f"{basename}.stderr";exit_path=out/f"{basename}.exit"
        if any(p.exists() for p in (result_path,stdout_path,stderr_path,exit_path)):
            raise Reject(f"OUTPUT_PATH_EXISTS:{basename}")
        cmd=[str(pathlib.Path(binary).resolve()),"--packet",str(event["packet_path"]),"--output",str(result_path),"--v2-fees",str(event["fee_path"]),"--registry",str(event["registry_path"]),"--trigger-index",str(ident["trigger_index"]),"--competitor-index",str(ident["competitor_index"]),"--trigger-raw-hex-file",str(event["raw_path"])]
        try:
            with stdout_path.open("x") as outlog,stderr_path.open("x") as errlog:
                proc=subprocess.run(cmd,stdout=outlog,stderr=errlog,timeout=180,check=False,text=True)
            proc_exit=proc.returncode
            exit_path.open("x").write(f"{proc_exit}\n")
        except subprocess.TimeoutExpired:
            proc_exit=None
            exit_path.open("x").write("TIMEOUT_180S\n")
        rowresult=load_json(result_path) if result_path.is_file() else {}
        trigger_row=rowresult.get("trigger",{}); prefix=rowresult.get("prefix",{})
        identity_ok=(rowresult.get("block_number")==ident["block_number"] and rowresult.get("block_hash","").lower()==ident["block_hash"] and trigger_row.get("hash","").lower()==ident["trigger_tx_hash"].lower() and trigger_row.get("index")==ident["trigger_index"] and trigger_row.get("matches_rpc_hash") is True and trigger_row.get("typed_raw_bytes")==event["raw_bytes"] and trigger_row.get("typed_raw_sha256")==row["trigger_raw"].get("bytes_sha256") and trigger_row.get("typed_raw_keccak256","").lower()==ident["trigger_tx_hash"].lower() and rowresult.get("competitor",{}).get("hash","").lower()==ident["competitor_tx_hash"].lower())
        event_ok=event_qualified(rowresult)
        pipeline_qualified=proc_exit==0 and identity_ok and event_ok
        cache_fields_complete=event["cache_fields_complete"] and prefix.get("cache_fields_complete") is True
        qualified=pipeline_qualified and cache_fields_complete
        span=rowresult.get("continuous_span",{}); span_ns=span.get("same_event_monotonic_total_ns")
        span_valid=event_ok and _exact_int(span_ns,1) and span.get("monotonic_valid") is True
        records.append({"manifest_index":index,"identity":ident,"exit":proc_exit,"identity_ok":identity_ok,"event_qualified":event_ok,"pipeline_qualified":pipeline_qualified,"cache_fields_complete":cache_fields_complete,"cache_field_status":event["cache_field_status"],"span_valid":span_valid,"qualified":qualified,"span_ns":span_ns,"revm_verdict":prefix.get("revm_verdict"),"result_path":result_path.name,"stdout_path":stdout_path.name,"stderr_path":stderr_path.name,"exit_path":exit_path.name,"manifest_sha256":sha256(manifest_path),**provenance,"result_sha256":sha256(result_path) if result_path.is_file() else None})
    # Events that pass source/evidence validation but fail execution remain recorded, not zero-filled.
    summary=summarize(records)
    report={"schema":"m4_g1_amd20_result_v2","manifest_sha256":sha256(manifest_path),"build_provenance":provenance,"qualified_events_require_distinct_block_and_full_cli_evidence":True,"declared_distinct_blocks":distinct_count,"declared_distinct_events":distinct_event_count,"manifest_events":len(rows),"preflight_accepted":len(validated),"preflight_rejected":rejected,"events":records,"summary":summary,"rpc_new":0,"live":False,"wallet_key_access":False,"broadcast":False}
    summary_path=out/"summary.json"
    with summary_path.open("x") as f: json.dump(report,f,indent=2);f.write("\n")
    print(json.dumps(report,sort_keys=True))
    return report

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--manifest',required=True);ap.add_argument('--binary',required=True);ap.add_argument('--output-dir',required=True);a=ap.parse_args()
    try: run(a.manifest,a.binary,a.output_dir)
    except Exception as e: print(json.dumps({"status":"REJECTED","reason":str(e)}));return 2
    return 0
if __name__=='__main__': raise SystemExit(main())
