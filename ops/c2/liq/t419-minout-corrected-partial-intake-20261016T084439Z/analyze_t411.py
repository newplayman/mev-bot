#!/usr/bin/env python3
import csv
import hashlib
import json
import math
import pathlib
import statistics
import sys
from collections import Counter, defaultdict

POP_PATH = pathlib.Path("/data2/liq-v31c-stop-evidence-20261016T074419Z/run/nodestate-events.jsonl")
TRACE_DIR = pathlib.Path("/data2/liq-minout-root-sample-20261016T080259Z")
SOURCE_ROOT = pathlib.Path("/data2/liq-g2-stagec-v31-universe-20261016T0324Z/src-copy/worktree")
EXECUTOR = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
TOKEN_TAX = "0x378a50eac56f45fb74e4ce7f1962dbca33515c14"
PREFIX_LINE_BOUNDARY = 3029
EXPECTED_POP_SHA = "af84f1af32ba2bd2a4cecec15d1b8da3687f522ae939bd7580a285396efc6025"
TRACE_SPECS = [
    {"stem": "004", "block": 89901027, "request_sha256": "9c88d382360158d5f5fb9a7605612d3d185faf3ac99d93bb0a1d246c7d3233cb", "response_sha256": "fee128ce2f4fc6e95139649b187d0373e7952a157b4c1ea8edc73f746a28d5a8"},
    {"stem": "005", "block": 89901083, "request_sha256": "834b59d41ba3337fe56fc6d443e797dfb876a7ae6ed64b46dab68f9a16225b28", "response_sha256": "c789abdd720349d1f87a4ef2de9d7e0bf66f7fac038d74204be5728bdc47c88d"},
    {"stem": "006", "block": 89901213, "request_sha256": "f87c09aad61b87c682c16f5c6a932c235eeed131972361caff4d519daa0cbf2f", "response_sha256": "b7e6c5280706bc17bb6ce844ae4c0ca51b483d01eb2951eb6bcc73cf1e25ee76"},
]
FROZEN_SOURCE_LOCKS = {
    "rh_discovery/src/graph.rs": "bca7e388fa5c562a618fd599a23a380417159fd273e1e9668885558809e7d8d9",
    "rh_core/src/v2_math.rs": "126221765d641e086724c9c8d1f9f935131745d6400e90c601a7cf13b4f54fed",
    "rh_quote/src/leg_quote.rs": "dd615cd71be3e33218ce6e97f8ad78f7ad1ab84ce722513280c2196240a91ba4",
    "config/v2_fee_table.toml": "5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65",
}
SOURCE_LINE_REFS = {
    "rh_discovery/src/graph.rs": "93: fee_pips = meta.fee.unwrap_or(0)",
    "rh_core/src/v2_math.rs": "162-169: registry fee bps uses denominator 10000; 191-194: integer amountOut formula",
    "rh_quote/src/leg_quote.rs": "316-331: PoolQuoteMeta fee passed to V2 fee resolver",
    "config/v2_fee_table.toml": "frozen factory fee context; factory binding absent from these trace inputs",
}
EXPECTED_TRACE_INDEX_SHA = "8cf0d437ad18a82ac90b2e6ea4d6c850028a042f4e0527d5b89a6c76c0cfc3fd"
RAW_SHA_INDEX_PATH = TRACE_DIR / "SUMMARY.json"
class EvidenceError(Exception):
    pass

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()

def sha256_file(path):
    return sha256_bytes(path.read_bytes())

def write_json_new(path, value):
    with pathlib.Path(path).open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")

def write_csv_new(path, rows, columns):
    with pathlib.Path(path).open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

def fail_if_hash_mismatch(label, actual, expected):
    if actual != expected:
        raise EvidenceError(f"{label}_SHA256_MISMATCH:{actual}:{expected}")

def validate_source_anchor(raw_bytes, expected_file_sha, line_number, expected_line_sha, expected_block, expected_reason):
    fail_if_hash_mismatch("population_source", sha256_bytes(raw_bytes), expected_file_sha)
    lines = raw_bytes.splitlines(keepends=True)
    if line_number < 1 or line_number > len(lines):
        raise EvidenceError("SOURCE_LINE_OUT_OF_RANGE")
    line = lines[line_number - 1]
    fail_if_hash_mismatch("source_line", sha256_bytes(line), expected_line_sha)
    row = json.loads(line)
    if row.get("block") != expected_block or row.get("reason") != expected_reason or not row.get("cycle_found"):
        raise EvidenceError("SOURCE_LINE_IDENTITY_MISMATCH")
    return row

def validate_rpc_pair(request_bytes, response_bytes, expected_response_sha, expected_block):
    fail_if_hash_mismatch("trace_response", sha256_bytes(response_bytes), expected_response_sha)
    req = json.loads(request_bytes)
    response = json.loads(response_bytes)
    if req.get("method") != "debug_traceCall":
        raise EvidenceError("TRACE_REQUEST_METHOD_MISMATCH")
    if req.get("id") != response.get("id") or response.get("jsonrpc") != "2.0":
        raise EvidenceError("TRACE_RPC_ID_MISMATCH")
    params = req.get("params", [])
    if len(params) < 2 or int(params[1], 16) != expected_block:
        raise EvidenceError("TRACE_REQUEST_BLOCK_MISMATCH")
    return req, response

def is_min_out(row):
    return str(row.get("reason", "")).split(":")[-1] == "MIN_OUT"

def layout_name(row):
    legs = row.get("discovery", {}).get("legs", [])
    return ">".join(str(leg.get("venue") or "UNKNOWN") for leg in legs) if legs else "UNKNOWN"

def ratio_record(numerator, denominator):
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": (numerator / denominator) if denominator else None,
        "denominator_definition": "candidate cycle_found records in this named scope",
    }

def summarize_scope(entries):
    n = len(entries)
    m = sum(1 for item in entries if item["min_out"])
    groups = defaultdict(list)
    for item in entries:
        groups[item["layout"]].append(item)
    layout_counts = {}
    for name, group in sorted(groups.items()):
        gn = len(group)
        gm = sum(1 for item in group if item["min_out"])
        layout_counts[name] = {
            "candidate_n": gn,
            "min_out_n": gm,
            "min_out_rate": ratio_record(gm, gn),
        }
    return {
        "candidate_n": n,
        "min_out_n": m,
        "min_out_rate": ratio_record(m, n),
        "layout_groups": layout_counts,
    }

def word_uint(value, index=0):
    raw = str(value or "")
    if not raw.startswith("0x"):
        return None
    raw = raw[2:]
    start = 64 * index
    if len(raw) < start + 64:
        return None
    try:
        return int(raw[start:start + 64], 16)
    except ValueError:
        return None

def word_address(value, index=0):
    number = word_uint(value, index)
    return f"0x{number:040x}" if number is not None else None

def calldata_address(data, word_index=0):
    raw = str(data or "")
    if not raw.startswith("0x"):
        return None
    word = raw[10 + word_index * 64:10 + (word_index + 1) * 64]
    return "0x" + word[-40:].lower() if len(word) == 64 else None

def decode_transfer(frame):
    data = str(frame.get("input", ""))
    if data[:10].lower() != "0xa9059cbb" or len(data) < 138:
        return None
    try:
        amount = int(data[74:138], 16)
    except ValueError:
        return None
    return {"recipient": calldata_address(data, 0), "amount": amount}

def decode_balance_query(frame):
    data = str(frame.get("input", ""))
    if data[:10].lower() != "0x70a08231":
        return None
    return calldata_address(data, 0)

def flatten_frames(root):
    result = []
    def visit(frame, parent_id=None, frame_id="0"):
        row = {
            "index": len(result),
            "frame_id": frame_id,
            "parent_frame_id": parent_id,
            "type": str(frame.get("type", "")).upper(),
            "from": str(frame.get("from", "")).lower(),
            "to": str(frame.get("to", "")).lower(),
            "input": str(frame.get("input", "")),
            "output": frame.get("output"),
            "error": frame.get("error"),
            "revertReason": frame.get("revertReason"),
        }
        row["selector"] = row["input"][:10].lower()
        result.append(row)
        for child_index, child in enumerate(frame.get("calls", []) or []):
            visit(child, frame_id, f"{frame_id}.{child_index}")
    visit(root)
    return result

def descendants(frames, frame_id):
    prefix = frame_id + "."
    return [frame for frame in frames if frame["frame_id"].startswith(prefix)]

def matching_direct(frames, sender, target, selector, before_index=None, after_index=None, frame_type=None):
    found = []
    for frame in frames:
        if frame["from"] != sender or frame["to"] != target or frame["selector"] != selector:
            continue
        if frame_type and frame["type"] != frame_type:
            continue
        if before_index is not None and frame["index"] >= before_index:
            continue
        if after_index is not None and frame["index"] <= after_index:
            continue
        found.append(frame)
    return found

def signed_word(value, index):
    unsigned = word_uint(value, index)
    if unsigned is None:
        return None
    return unsigned - (1 << 256) if unsigned >= (1 << 255) else unsigned

def v2_amount_out(amount_in, reserve_in, reserve_out, fee_numerator, fee_denominator=10000):
    if amount_in is None or reserve_in is None or reserve_out is None or fee_numerator is None:
        return None
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0:
        return None
    if fee_numerator < 0 or fee_numerator >= fee_denominator:
        return None
    amount_in_with_fee = amount_in * (fee_denominator - fee_numerator)
    return (amount_in_with_fee * reserve_out) // (reserve_in * fee_denominator + amount_in_with_fee)

def settled_output_fields(top_level_reverted, requested_out, interim_received):
    return {
        "settled": False if top_level_reverted else None,
        "actual_out": None,
        "interim_received_unsettled": interim_received if top_level_reverted else None,
        "unsettled_requested_out_diagnostic": requested_out if top_level_reverted else None,
    }

def tax_delta(gross, net):
    if gross is None or net is None or gross <= 0:
        return None
    withheld = gross - net
    return {
        "gross_transfer_argument": gross,
        "net_balance_delta": net,
        "withheld_integer": withheld,
        "withheld_bps_computed": (withheld * 10000 / gross),
        "transfer_equals_balance_delta": gross == net,
        "floor_3pct_integer_check": withheld == (gross * 3 // 100),
    }

def quantile_linear(values, q):
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    if len(vals) == 1:
        return None
    position = (len(vals) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return vals[lower]
    weight = position - lower
    return vals[lower] * (1 - weight) + vals[upper] * weight

def sample_distribution(values):
    n = len(values)
    if n <= 1:
        return {
            "status": "DEGENERATE",
            "n": n,
            "p50": None,
            "p90": None,
            "sample_values": values,
            "denominator_definition": "individually evaluable trace legs only",
        }
    return {
        "status": "SAMPLE_ONLY",
        "n": n,
        "p50": quantile_linear(values, 0.50),
        "p90": quantile_linear(values, 0.90),
        "sample_values": values,
        "quantile_method": "linear interpolation at (n-1)*q",
        "denominator_definition": "individually evaluable trace legs only",
    }

def required_write_status(write_ok, integrity_ok, tests_ok, limitations):
    if not write_ok:
        return "FAIL_WRITE"
    if not integrity_ok:
        return "REJECTED_INTEGRITY"
    if not tests_ok:
        return "FAIL_TEST"
    return "PARTIAL" if limitations else "COMPLETE"

def choose_candidate_by_block(candidates, block):
    found = [item for item in candidates if item["row"].get("block") == block]
    return found[0] if len(found) == 1 else None

def trace_state_before(frames, pool, executor, swap_frame):
    state_calls = {}
    selectors = {
        "token0": "0x0dfe1681",
        "token1": "0xd21220a7",
        "reserves": "0x0902f1ac",
    }
    for name, selector in selectors.items():
        calls = matching_direct(frames, executor, pool, selector, before_index=swap_frame["index"], frame_type="STATICCALL")
        if calls:
            state_calls[name] = max(calls, key=lambda item: item["index"])
    token0 = word_address(state_calls["token0"].get("output")) if "token0" in state_calls else None
    token1 = word_address(state_calls["token1"].get("output")) if "token1" in state_calls else None
    r0 = word_uint(state_calls["reserves"].get("output"), 0) if "reserves" in state_calls else None
    r1 = word_uint(state_calls["reserves"].get("output"), 1) if "reserves" in state_calls else None
    return {
        "token0": token0,
        "token1": token1,
        "reserve0": r0,
        "reserve1": r1,
        "getter_frame_ids": {name: frame["frame_id"] for name, frame in state_calls.items()},
    }

def build_trace_leg(trace_record, source_candidate):
    frames = trace_record["frames"]
    root = trace_record["root"]
    top_reverted = trace_record["top_level_reverted"]
    req = trace_record["request"]
    event = source_candidate["row"]
    route_legs = event.get("discovery", {}).get("legs", [])
    used_swap_frames = set()
    leg_rows = []
    executor = EXECUTOR.lower()
    for leg_index, route_leg in enumerate(route_legs, 1):
        venue = str(route_leg.get("venue", "UNKNOWN")).upper()
        pool = str(route_leg.get("pool", "")).lower()
        token_in = str(route_leg.get("token_in", "")).lower()
        token_out = str(route_leg.get("token_out", "")).lower()
        swap_selector = "0x128acb08" if venue == "V3" else ("0x022c0d9f" if venue == "V2" else None)
        swap_candidates = [
            f for f in frames
            if f["type"] == "CALL" and f["to"] == pool and f["selector"] == swap_selector
            and f["frame_id"] not in used_swap_frames
        ] if swap_selector else []
        swap_frame = swap_candidates[0] if swap_candidates else None
        if swap_frame:
            used_swap_frames.add(swap_frame["frame_id"])
        leg_desc = descendants(frames, swap_frame["frame_id"]) if swap_frame else []
        transfer_frames = []
        for f in frames:
            if f["type"] != "CALL" or f["selector"] != "0xa9059cbb":
                continue
            decoded = decode_transfer(f)
            if decoded:
                transfer_frames.append((f, decoded))
        input_transfers = [
            (f, d) for f, d in transfer_frames
            if f["from"] == executor and f["to"] == token_in and d["recipient"] == pool
            and (swap_frame is None or f["index"] < swap_frame["index"])
        ]
        input_transfer = max(input_transfers, key=lambda pair: pair[0]["index"]) if input_transfers else None
        pool_output_transfers = [
            (f, d) for f, d in transfer_frames
            if f["from"] == pool and f["to"] == token_out and d["recipient"] == executor
            and (swap_frame is None or f in leg_desc)
        ]
        pool_output_transfer = pool_output_transfers[0] if pool_output_transfers else None
        exec_balance_calls = []
        for f in frames:
            if f["type"] != "STATICCALL" or f["from"] != executor or f["to"] != token_out or f["selector"] != "0x70a08231":
                continue
            if decode_balance_query(f) == executor and word_uint(f.get("output")) is not None:
                exec_balance_calls.append((f, word_uint(f.get("output"))))
        exec_balance_before = None
        exec_balance_after = None
        if swap_frame:
            before = [(f, v) for f, v in exec_balance_calls if f["index"] < swap_frame["index"]]
            after = [(f, v) for f, v in exec_balance_calls if f["index"] > swap_frame["index"]]
            if before:
                exec_balance_before = max(before, key=lambda pair: pair[0]["index"])[1]
            if after:
                exec_balance_after = min(after, key=lambda pair: pair[0]["index"])[1]
        exec_delta = None
        if exec_balance_before is not None and exec_balance_after is not None:
            exec_delta = exec_balance_after - exec_balance_before
        requested_out = pool_output_transfer[1]["amount"] if pool_output_transfer else None
        state = trace_state_before(frames, pool, executor, swap_frame) if venue == "V2" and swap_frame else {}
        pool_balances_after = {}
        if swap_frame:
            for f in leg_desc:
                if f["type"] != "STATICCALL" or f["from"] != pool or f["selector"] != "0x70a08231":
                    continue
                queried = decode_balance_query(f)
                if queried == pool and f["to"] in {state.get("token0"), state.get("token1")}:
                    value = word_uint(f.get("output"))
                    if value is not None:
                        pool_balances_after[f["to"]] = value
        reserve_by_token = {}
        if state.get("token0") and state.get("reserve0") is not None:
            reserve_by_token[state["token0"]] = state["reserve0"]
        if state.get("token1") and state.get("reserve1") is not None:
            reserve_by_token[state["token1"]] = state["reserve1"]
        actual_pool_input_delta = None
        pool_outflow_from_reserve = None
        local_quote = None
        fee_numerator = route_leg.get("fee_pips") if venue == "V2" else None
        fee_denominator = 10000 if venue == "V2" else None
        if venue == "V2" and token_in in pool_balances_after and token_in in reserve_by_token:
            actual_pool_input_delta = pool_balances_after[token_in] - reserve_by_token[token_in]
        if venue == "V2" and token_out in pool_balances_after and token_out in reserve_by_token:
            pool_outflow_from_reserve = reserve_by_token[token_out] - pool_balances_after[token_out]
        if venue == "V2" and actual_pool_input_delta is not None:
            local_quote = v2_amount_out(
                actual_pool_input_delta,
                reserve_by_token.get(token_in),
                reserve_by_token.get(token_out),
                fee_numerator,
                fee_denominator,
            )
        v3_delta0 = signed_word(swap_frame.get("output"), 0) if venue == "V3" and swap_frame else None
        v3_delta1 = signed_word(swap_frame.get("output"), 1) if venue == "V3" and swap_frame else None
        v3_out_delta = None
        if venue == "V3" and swap_frame:
            v3_out_delta = -v3_delta1 if route_leg.get("zero_for_one") else -v3_delta0
            if v3_out_delta is not None and v3_out_delta <= 0:
                v3_out_delta = None
        if venue == "V3":
            interim_received = v3_out_delta if swap_frame and not swap_frame.get("error") else None
            local_quote_status = "UNKNOWN_NO_RECORDED_PER_LEG_PREFIX_QUOTE"
        elif venue == "V2":
            interim_received = exec_delta if swap_frame and not swap_frame.get("error") and exec_delta is not None else None
            local_quote_status = "COMPUTED_FROM_TRACE" if local_quote is not None else "UNKNOWN_MISSING_TRACE_INPUT"
        else:
            interim_received = None
            local_quote_status = "UNKNOWN_UNSUPPORTED_VENUE"
        output_fields = settled_output_fields(top_reverted, requested_out, interim_received)
        gross_net_tax = tax_delta(requested_out, exec_delta) if token_out == TOKEN_TAX and requested_out is not None and exec_delta is not None else None
        input_transfer_arg = input_transfer[1]["amount"] if input_transfer else None
        input_pool_receipt_diff = input_transfer_arg - actual_pool_input_delta if input_transfer_arg is not None and actual_pool_input_delta is not None else None
        requested_quote_delta = requested_out - local_quote if requested_out is not None and local_quote is not None else None
        quote_error_pct = None
        if local_quote and local_quote > 0 and interim_received is not None:
            quote_error_pct = abs(interim_received - local_quote) * 100.0 / local_quote
        leg_rows.append({
            "trace_stem": trace_record["stem"],
            "trace_block": trace_record["block"],
            "trace_response_sha256": trace_record["response_sha256"],
            "trace_request_sha256": trace_record["request_sha256"],
            "source_file_sha256": source_candidate["source_file_sha256"],
            "source_line": source_candidate["line_number"],
            "source_line_sha256": source_candidate["line_sha256"],
            "candidate_reason": event.get("reason"),
            "candidate_layout": source_candidate["layout"],
            "leg_index_1based": leg_index,
            "venue": venue,
            "pool": pool,
            "swap_frame_id": swap_frame["frame_id"] if swap_frame else None,
            "swap_frame_type": swap_frame["type"] if swap_frame else None,
            "swap_frame_success": bool(swap_frame and not swap_frame.get("error")),
            "swap_frame_error": swap_frame.get("error") if swap_frame else "UNKNOWN_NO_MATCHING_CALL",
            "delegatecall_descendants_n": sum(1 for f in leg_desc if f["type"] == "DELEGATECALL"),
            "token_in": token_in,
            "token_out": token_out,
            "fee_pips_recorded": route_leg.get("fee_pips"),
            "fee_numerator_used": fee_numerator,
            "fee_denominator_used": fee_denominator,
            "fee_context_basis": "same hashed population route leg; graph.rs meta.fee; v2_math uses fee bps / 10000; factory binding not present in trace request",
            "token0_from_trace": state.get("token0"),
            "token1_from_trace": state.get("token1"),
            "reserve0_from_trace": state.get("reserve0"),
            "reserve1_from_trace": state.get("reserve1"),
            "pool_input_transfer_argument": input_transfer_arg,
            "pool_input_transfer_frame_id": input_transfer[0]["frame_id"] if input_transfer else None,
            "pool_input_balance_minus_reserve": actual_pool_input_delta,
            "pool_input_transfer_minus_pool_receipt": input_pool_receipt_diff,
            "pool_output_transfer_argument": requested_out,
            "pool_output_transfer_frame_id": pool_output_transfer[0]["frame_id"] if pool_output_transfer else None,
            "pool_output_transfer_recipient": pool_output_transfer[1]["recipient"] if pool_output_transfer else None,
            "pool_output_debit_from_reserve": pool_outflow_from_reserve,
            "exec_balance_before": exec_balance_before,
            "exec_balance_after": exec_balance_after,
            "exec_balance_delta": exec_delta,
            "transfer_argument_vs_exec_delta": gross_net_tax,
            "v2_local_quote_gross": local_quote,
            "v2_requested_out_minus_local_quote_diagnostic": requested_quote_delta,
            "v2_interim_net_vs_local_quote_abs_error_pct": quote_error_pct,
            "v2_quote_status": local_quote_status,
            "v3_swap_delta0_signed": v3_delta0,
            "v3_swap_delta1_signed": v3_delta1,
            "v3_interim_out_delta_unsettled": v3_out_delta if top_reverted else None,
            "v3_local_quote": None,
            "top_level_reverted": top_reverted,
            "top_level_revert_reason": root.get("revertReason"),
            **output_fields,
        })
    return leg_rows

def collect_population(raw_bytes, file_sha):
    lines = raw_bytes.splitlines(keepends=True)
    candidates = []
    for line_number, line in enumerate(lines, 1):
        row = json.loads(line)
        if not row.get("cycle_found"):
            continue
        line_sha = sha256_bytes(line)
        validate_source_anchor(raw_bytes, file_sha, line_number, line_sha, row.get("block"), row.get("reason"))
        candidates.append({
            "row": row,
            "line_number": line_number,
            "line_sha256": line_sha,
            "source_file_sha256": file_sha,
            "layout": layout_name(row),
            "min_out": is_min_out(row),
        })
    return lines, candidates

def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: analyze.py NEW_OUTPUT_DIR")
    out_dir = pathlib.Path(sys.argv[1])
    if not out_dir.is_dir():
        raise EvidenceError("OUTPUT_DIR_MISSING")
    population_bytes = POP_PATH.read_bytes()
    population_sha = sha256_bytes(population_bytes)
    fail_if_hash_mismatch("population_source", population_sha, EXPECTED_POP_SHA)
    source_lines, candidates = collect_population(population_bytes, population_sha)
    prefix = [item for item in candidates if item["line_number"] <= PREFIX_LINE_BOUNDARY]
    candidate_rows = []
    for item in candidates:
        row = item["row"]
        legs = row.get("discovery", {}).get("legs", [])
        candidate_rows.append({
            "source_file": str(POP_PATH),
            "source_file_sha256": item["source_file_sha256"],
            "source_line": item["line_number"],
            "source_line_sha256": item["line_sha256"],
            "block": row.get("block"),
            "reason": row.get("reason"),
            "is_min_out": item["min_out"],
            "layout": item["layout"],
            "leg_count": len(legs),
            "venues": ">".join(str(leg.get("venue", "UNKNOWN")) for leg in legs),
            "pools": ">".join(str(leg.get("pool", "UNKNOWN")) for leg in legs),
            "fee_pips_by_leg": ">".join(str(leg.get("fee_pips", "UNKNOWN")) for leg in legs),
            "final_discovery_amount_in_wei": row.get("discovery", {}).get("amount_in_wei"),
            "final_discovery_amount_out_wei": row.get("discovery", {}).get("amount_out_wei"),
            "original_per_leg_localquote": "UNKNOWN_NOT_RECORDED",
            "original_min_out_leg": "UNKNOWN_NOT_RECORDED",
        })
    population_summary = {
        "source_file": str(POP_PATH),
        "source_file_sha256": population_sha,
        "source_line_count": len(source_lines),
        "candidate_scope": "cycle_found == true",
        "full_window": summarize_scope(candidates),
        "first_batch_prefix": {
            "source_line_boundary_inclusive": PREFIX_LINE_BOUNDARY,
            "boundary_reference": "ops/t2/cliq/REPORT-T398.md records node_events=3029 and MIN_OUT=151",
            **summarize_scope(prefix),
        },
        "historical_count_check": {
            "observed_first_batch_candidate_n": len(prefix),
            "reference_first_batch_candidate_n": 153,
            "observed_first_batch_min_out_n": sum(1 for x in prefix if x["min_out"]),
            "reference_first_batch_min_out_n": 151,
            "observed_full_candidate_n": len(candidates),
            "user_supplied_full_candidate_n": 322,
            "observed_full_min_out_n": sum(1 for x in candidates if x["min_out"]),
            "user_supplied_full_min_out_n": 320,
        },
        "population_and_trace_samples_separate": True,
    }
    hash_index_bytes = RAW_SHA_INDEX_PATH.read_bytes()
    fail_if_hash_mismatch("trace_summary", sha256_bytes(hash_index_bytes), EXPECTED_TRACE_INDEX_SHA)
    hash_index = json.loads(hash_index_bytes)
    source_candidates = []
    for item in candidates:
        source_candidates.append(item)
    trace_records = []
    trace_legs = []
    raw_sha_records = []
    candidate_blocks = defaultdict(list)
    for item in candidates:
        candidate_blocks[item["row"].get("block")].append(item)
    for spec in TRACE_SPECS:
        request_path = TRACE_DIR / f"{spec['stem']}-debug_traceCall-request.json"
        response_path = TRACE_DIR / f"{spec['stem']}-debug_traceCall-response.json"
        request_bytes = request_path.read_bytes()
        fail_if_hash_mismatch("trace_request", sha256_bytes(request_bytes), spec["request_sha256"])
        response_bytes = response_path.read_bytes()
        request, response = validate_rpc_pair(request_bytes, response_bytes, spec["response_sha256"], spec["block"])
        indexed = [
            rec for rec in hash_index.get("records", [])
            if rec.get("method") == "debug_traceCall"
            and rec.get("response_sha256") == spec["response_sha256"]
        ]
        if len(indexed) != 1:
            raise EvidenceError(f"TRACE_INDEX_ENTRY_COUNT_MISMATCH:{spec['stem']}")
        if indexed[0].get("request_sha256") != sha256_bytes(request_bytes):
            raise EvidenceError(f"TRACE_REQUEST_SHA_MISMATCH:{spec['stem']}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise EvidenceError(f"TRACE_RESULT_MISSING:{spec['stem']}")
        matched = candidate_blocks.get(spec["block"], [])
        candidate = matched[0] if len(matched) == 1 else None
        frames = flatten_frames(result)
        record = {
            "stem": spec["stem"],
            "block": spec["block"],
            "response_sha256": sha256_bytes(response_bytes),
            "request_sha256": sha256_bytes(request_bytes),
            "request": request,
            "root": result,
            "frames": frames,
            "top_level_reverted": bool(result.get("error") or result.get("revertReason")),
            "candidate_match_count_at_block": len(matched),
            "candidate": candidate,
        }
        trace_records.append(record)
        raw_sha_records.append({
            "request_path": str(request_path),
            "request_sha256": record["request_sha256"],
            "response_path": str(response_path),
            "response_sha256": record["response_sha256"],
            "response_bytes": len(response_bytes),
            "request_id": request.get("id"),
            "response_id": response.get("id"),
            "block": spec["block"],
            "top_level_error": result.get("error"),
            "top_level_revert_reason": result.get("revertReason"),
        })
        if candidate:
            per_trace_legs = build_trace_leg(record, candidate)
            trace_legs.extend(per_trace_legs)
    per_trace_summary = []
    for record in trace_records:
        per_trace_summary.append({
            "trace_stem": record["stem"],
            "block": record["block"],
            "response_sha256": record["response_sha256"],
            "request_sha256": record["request_sha256"],
            "top_level_reverted": record["top_level_reverted"],
            "top_level_error": record["root"].get("error"),
            "top_level_revert_reason": record["root"].get("revertReason"),
            "candidate_match_count_at_block": record["candidate_match_count_at_block"],
            "call_frame_n": sum(1 for frame in record["frames"] if frame["type"] == "CALL"),
            "delegatecall_frame_n": sum(1 for frame in record["frames"] if frame["type"] == "DELEGATECALL"),
            "leg_call_frame_n": sum(1 for frame in record["frames"] if frame["type"] == "CALL" and frame["selector"] in {"0x022c0d9f", "0x128acb08"}),
        })
    errors_by_key = defaultdict(list)
    for row in trace_legs:
        if row["v2_interim_net_vs_local_quote_abs_error_pct"] is not None:
            key = f"{row['venue']}|{row['pool']}|{row['token_in']}|{row['token_out']}"
            errors_by_key[key].append(row["v2_interim_net_vs_local_quote_abs_error_pct"])
    sample_errors = {
        key: sample_distribution(values)
        for key, values in sorted(errors_by_key.items())
    }
    limitations = []
    if len(trace_records) < 8:
        limitations.append("only three of the previous eight samples have preserved raw request/response bodies; five are absent")
    if any(row["original_per_leg_localquote"] == "UNKNOWN_NOT_RECORDED" for row in candidate_rows):
        limitations.append("population rows do not record original per-leg localquote or exact min_out_leg")
    if any(row["actual_out"] is None for row in trace_legs):
        limitations.append("all debug_traceCall traces are top-level reverted; no settled per-leg output exists")
    integrity = {
        "population_source_hash_valid": population_sha == EXPECTED_POP_SHA,
        "trace_response_hashes_valid": all(row["response_sha256"] == spec["response_sha256"] for row, spec in zip(trace_records, TRACE_SPECS)),
        "trace_rpc_ids_valid": all(row["request"].get("id") is not None for row in trace_records),
        "trace_candidate_blocks_unique": all(row["candidate_match_count_at_block"] == 1 for row in trace_records),
        "frozen_source_hashes": {},
        "raw_summary_sha256": sha256_bytes(hash_index_bytes),
    }
    for relative, expected in FROZEN_SOURCE_LOCKS.items():
        actual = sha256_file(SOURCE_ROOT / relative)
        integrity["frozen_source_hashes"][relative] = {"actual": actual, "expected": expected, "valid": actual == expected}
    integrity_ok = (
        integrity["population_source_hash_valid"]
        and integrity["trace_response_hashes_valid"]
        and integrity["trace_rpc_ids_valid"]
        and integrity["trace_candidate_blocks_unique"]
        and all(item["valid"] for item in integrity["frozen_source_hashes"].values())
    )
    test_rc_path = out_dir / "test.rc"
    tests_ok = test_rc_path.is_file() and test_rc_path.read_text().strip() == "0"
    if not tests_ok:
        limitations.append("same-path test command did not record rc=0")
    candidate_columns = [
        "source_file", "source_file_sha256", "source_line", "source_line_sha256", "block", "reason",
        "is_min_out", "layout", "leg_count", "venues", "pools", "fee_pips_by_leg",
        "final_discovery_amount_in_wei", "final_discovery_amount_out_wei",
        "original_per_leg_localquote", "original_min_out_leg",
    ]
    layout_rows = []
    for scope_name, items in (("first_batch_prefix", prefix), ("full_window", candidates)):
        summary = summarize_scope(items)
        for layout, counts in summary["layout_groups"].items():
            layout_rows.append({
                "scope": scope_name,
                "layout": layout,
                "candidate_n": counts["candidate_n"],
                "min_out_n": counts["min_out_n"],
                "min_out_rate_numerator": counts["min_out_rate"]["numerator"],
                "min_out_rate_denominator": counts["min_out_rate"]["denominator"],
                "min_out_rate": counts["min_out_rate"]["rate"],
                "denominator_definition": counts["min_out_rate"]["denominator_definition"],
                "source_file_sha256": population_sha,
                "prefix_line_boundary": PREFIX_LINE_BOUNDARY if scope_name == "first_batch_prefix" else "",
            })
    trace_columns = list(trace_legs[0].keys()) if trace_legs else []
    summary_out = {
        "analysis_status": None,
        "scope": "offline reconstruction from preserved source lines and three existing debug_traceCall raw response bodies",
        "new_rpc": 0,
        "population": population_summary,
        "trace_summaries": per_trace_summary,
        "trace_raw_sha": raw_sha_records,
        "sample_error_distributions": sample_errors,
        "limitations": limitations,
        "integrity": integrity,
        "tax_check_definition": "withheld = gross transfer argument decoded from calldata - EXEC balanceOf(after)-balanceOf(before); bps computed from byte-derived integer delta; floor 3% checked as withheld == gross*3//100",
        "trace_settlement_rule": "a top-level revert sets settled=false and actual_out=null for every leg; a successful nested call is only interim_received_unsettled",
        "local_quote_rule": "V2 uses trace getReserves, pair balance after swap minus reserve as actual input, per-leg recorded fee_pips as fee numerator and 10000 denominator; V3 records only signed swap deltas, no fabricated localquote",
        "original_prefix_fields": {
            "per_leg_localquote": "UNKNOWN_NOT_RECORDED",
            "min_out_leg": "UNKNOWN_NOT_RECORDED",
            "final_discovery_amount_out_wei_is_per_route_only": True,
        },
    }
    # Each file is created once. Any write exception exits nonzero before the status line.
    write_csv_new(out_dir / "population_candidates.csv", candidate_rows, candidate_columns)
    write_csv_new(out_dir / "population_layouts.csv", layout_rows, [
        "scope", "layout", "candidate_n", "min_out_n", "min_out_rate_numerator",
        "min_out_rate_denominator", "min_out_rate", "denominator_definition",
        "source_file_sha256", "prefix_line_boundary",
    ])
    write_json_new(out_dir / "population_summary.json", population_summary)
    write_csv_new(out_dir / "trace_legs.csv", trace_legs, trace_columns)
    write_json_new(out_dir / "trace_legs.json", trace_legs)
    write_json_new(out_dir / "sample_error_distributions.json", sample_errors)
    primary_outputs = [
        "population_candidates.csv", "population_layouts.csv", "population_summary.json",
        "trace_legs.csv", "trace_legs.json", "sample_error_distributions.json",
    ]
    write_gate = all((out_dir / name).is_file() and (out_dir / name).stat().st_size > 0 for name in primary_outputs)
    status = required_write_status(write_gate, integrity_ok, tests_ok, limitations)
    summary_out["analysis_status"] = status
    manifest = {
        "analysis_script_sha256": sha256_file(pathlib.Path(__file__)),
        "test_script_sha256": sha256_file(pathlib.Path(__file__).with_name("test_t411.py")),
        "test_command": {
            "rc": test_rc_path.read_text().strip() if test_rc_path.is_file() else None,
            "stdout_sha256": sha256_file(out_dir / "test.stdout") if (out_dir / "test.stdout").is_file() else None,
            "stderr_sha256": sha256_file(out_dir / "test.stderr") if (out_dir / "test.stderr").is_file() else None,
        },
        "input_population_sha256": population_sha,
        "input_trace_request_response_sha256": raw_sha_records,
        "frozen_source_sha256": integrity["frozen_source_hashes"],
        "generated_files": {},
        "analysis_status": status,
        "command": "nice -n 10 python3 analyze_t411.py <new-run-directory>",
        "resource_limits": {"nice": 10, "virtual_memory_cap_kib": 4194304, "parallel_processes": 1},
    }
    for name in [
        "population_candidates.csv", "population_layouts.csv", "population_summary.json",
        "trace_legs.csv", "trace_legs.json", "sample_error_distributions.json",
    ]:
        manifest["generated_files"][name] = {"sha256": sha256_file(out_dir / name), "bytes": (out_dir / name).stat().st_size}
    write_json_new(out_dir / "analysis.json", summary_out)
    manifest["generated_files"]["analysis.json"] = {"sha256": sha256_file(out_dir / "analysis.json"), "bytes": (out_dir / "analysis.json").stat().st_size}
    write_json_new(out_dir / "manifest.json", manifest)
    print(json.dumps({
        "analysis_status": status,
        "population_source_sha256": population_sha,
        "source_lines": len(source_lines),
        "candidate_n": len(candidates),
        "min_out_n": sum(1 for item in candidates if item["min_out"]),
        "first_batch_candidate_n": len(prefix),
        "first_batch_min_out_n": sum(1 for item in prefix if item["min_out"]),
        "trace_response_sha256": [row["response_sha256"] for row in raw_sha_records],
        "trace_leg_n": len(trace_legs),
        "v2_interim_error_distribution_groups": sample_errors,
        "limitations": limitations,
        "new_rpc": 0,
    }, ensure_ascii=False, sort_keys=True))

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ANALYSIS_FAILED:{type(exc).__name__}:{exc}", file=sys.stderr)
        raise
