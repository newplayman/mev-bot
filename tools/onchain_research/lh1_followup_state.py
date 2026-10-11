#!/usr/bin/env python3
"""Join verified receipt events to historical V4 bindings/state without imputing returns."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import statistics
from pathlib import Path

CAPITALS_USD = (1000, 5000, 20000)
BANDS = (0.01, 0.02, 0.05)
DIRECTIONS = ("USDG", "wsNET")
MIN_BIN_N = 5
DENOMINATOR_EPSILON_USD = 1e-9
RETURN_ZERO_EPSILON_USD = 1e-9
STATE_LIBRARY_SOURCE = "https://github.com/Uniswap/v4-core/blob/main/src/libraries/StateLibrary.sol"
POOL_MANAGER_SOURCE = "https://github.com/Uniswap/v4-core/blob/main/src/interfaces/IPoolManager.sol"


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def initialize_scan_stats(path):
    ranges, lo, hi = 0, None, None
    if not path or not Path(path).is_file():
        return {"ranges": 0, "min_block": None, "max_block": None}
    for line in Path(path).open():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") == "getLogs":
            ranges += 1
            lo = row["from"] if lo is None else min(lo, row["from"])
            hi = row["to"] if hi is None else max(hi, row["to"])
    return {"ranges": ranges, "min_block": lo, "max_block": hi}


def _parse_int(v):
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        return int(v, 16) if v.startswith("0x") else int(v)
    raise ValueError("not integer")


def _event_pool_binding(tx, state, event, protocol, init_map):
    if protocol == "v4":
        pool_id = str(event.get("pool_id", "")).lower()
        binding = init_map.get(pool_id)
        if not binding or binding.get("emitter") != str(event.get("pool", "")).lower():
            return None
        return {"protocol": "v4", "pool": event.get("pool"), "pool_id": pool_id,
                "currency0": binding["currency0"], "currency1": binding["currency1"],
                "fee_raw": binding["fee_raw"], "tick_spacing": binding["tick_spacing"],
                "hooks": binding["hooks"], "init_tx": binding["transaction_hash"],
                "init_block": binding["block_number"]}
    pool = str(event.get("pool", "")).lower()
    values = (state or {}).get("state_values", {})
    key = "tminus60_approx_b528:v2_token0:" + pool
    key1 = "tminus60_approx_b528:v2_token1:" + pool
    a, b = values.get(key), values.get(key1)
    if not isinstance(a, str) or not isinstance(b, str) or len(a) != 66 or len(b) != 66:
        return None
    return {"protocol": "v2", "pool": pool, "token0": "0x" + a[-40:].lower(),
            "token1": "0x" + b[-40:].lower()}


def identify_sell_legs(tx, state, init_map, wsnet_address):
    wsnet = wsnet_address.lower()
    legs = []
    events = []
    for protocol, key in (("v2", "v2_swap_events_fresh_receipt"),
                          ("v4", "v4_swap_events_fresh_receipt")):
        for event in tx.get(key, []) or []:
            events.append((protocol, event))
    events.sort(key=lambda pair: _parse_int(pair[1].get("logIndex", 1 << 62)))
    for protocol, event in events:
        binding = _event_pool_binding(tx, state, event, protocol, init_map)
        if not binding:
            continue
        if protocol == "v4":
            if binding["currency0"] == wsnet:
                amount = _parse_int(event.get("amount0"))
                token_side = "currency0"
            elif binding["currency1"] == wsnet:
                amount = _parse_int(event.get("amount1"))
                token_side = "currency1"
            else:
                continue
            if amount > 0:
                legs.append({"protocol": "v4", "pool": binding["pool"], "pool_id": binding["pool_id"],
                             "sold_asset": wsnet, "amount_raw": amount, "token_side": token_side,
                             "log_index": _parse_int(event.get("logIndex")), "binding": binding,
                             "fee_raw": event.get("fee"), "event": event})
        else:
            if binding["token0"] == wsnet:
                amount = _parse_int(event.get("amount0In", 0))
            elif binding["token1"] == wsnet:
                amount = _parse_int(event.get("amount1In", 0))
            else:
                continue
            if amount > 0:
                legs.append({"protocol": "v2", "pool": binding["pool"], "pool_id": None,
                             "sold_asset": wsnet, "amount_raw": amount,
                             "log_index": _parse_int(event.get("logIndex")), "binding": binding,
                             "fee_raw": None, "event": event})
    return legs


def single_side_orientation(leg, direction, wsnet_address, tick_state):
    if not leg or leg.get("protocol") != "v4":
        return "NOT_APPLICABLE"
    binding = leg["binding"]
    if direction == "wsNET":
        asset = wsnet_address.lower()
    else:
        metadata = (tick_state or {}).get("token_metadata", {})
        matches = [value.get("address", "").lower() for value in metadata.values()
                   if value.get("symbol") == "USDG"]
        asset = matches[0] if len(set(matches)) == 1 else None
    if not asset:
        return "UNKNOWN_TOKEN_IDENTITY"
    if asset == binding["currency1"]:
        return "VALID_TOKEN1_AT_UPPER_BOUNDARY"
    if asset == binding["currency0"]:
        return "INVALID_TOKEN0_AT_UPPER_BOUNDARY"
    return "TOKEN_NOT_IN_POOL"


def decide(rows, *, min_n=MIN_BIN_N, epsilon=DENOMINATOR_EPSILON_USD):
    eligible, degenerate = [], 0
    epsilon_d = Decimal(str(epsilon))
    for row in rows:
        if row.get("sample_status") == "DEGENERATE":
            degenerate += 1
            continue
        if row.get("sample_status") != "MODELED":
            continue
        try:
            capital = Decimal(str(row.get("capital_usd") or 0))
        except (InvalidOperation, ValueError):
            capital = Decimal("NaN")
        if not capital.is_finite() or abs(capital) <= epsilon_d:
            degenerate += 1
            continue
        try:
            net = Decimal(str(row["net_return_usd"]))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if net.is_finite():
            eligible.append((net, capital))
    if len(eligible) < min_n:
        verdict = "DEGENERATE"
        med = total = win = roi = None
    else:
        nets = [x[0] for x in eligible]
        med, total = statistics.median(nets), sum(nets)
        win = Decimal(sum(x > 0 for x in nets)) / Decimal(len(nets))
        roi = statistics.median(x[0] / x[1] for x in eligible)
        if med > Decimal(str(RETURN_ZERO_EPSILON_USD)):
            verdict = "POSITIVE"
        elif med < -Decimal(str(RETURN_ZERO_EPSILON_USD)):
            verdict = "NEGATIVE"
        else:
            verdict = "ZERO_WITHIN_EPSILON"
    return {"verdict": verdict, "eligible_n": len(eligible), "degenerate_n": degenerate,
            "excluded_unknown_n": len(rows) - len(eligible) - degenerate,
            "median_net_usd": str(med) if med is not None else None,
            "sum_net_usd": str(total) if total is not None else None,
            "win_rate": str(win) if win is not None else None,
            "median_roi": str(roi) if roi is not None else None,
            "min_bin_n": min_n, "denominator_epsilon_usd": str(epsilon_d),
            "return_zero_epsilon_usd": RETURN_ZERO_EPSILON_USD}


def build(summary_path, state_path, initialize_path, tick_path, output_dir, wsnet_address,
          raw_ledgers=(), audit_path=None, initialize_ledger=None):
    summary = json.loads(Path(summary_path).read_text())
    txs = [tx for tx in summary.get("transactions", [])
           if tx.get("verified_trace") and tx.get("receipt_flows_verified") and
           tx.get("receipt_status_success") and tx.get("full_tx_identity_match")]
    if len(txs) > 28:
        raise ValueError("verified input exceeds the authorized 28-transaction wsNET scope")
    state_rows = [json.loads(s) for s in Path(state_path).read_text().splitlines()]
    state_by_tx, state_conflicts = {}, set()
    for row in state_rows:
        key = row["tx"].lower()
        if key in state_by_tx and state_by_tx[key] != row:
            state_conflicts.add(key)
        else:
            state_by_tx[key] = row
    init_rows = [json.loads(s) for s in Path(initialize_path).read_text().splitlines()]
    init_map = {row["pool_id"].lower(): row for row in init_rows
                if row.get("canonical_status") == "VERIFIED"}
    event_v4_pool_ids = sorted({str(event.get("pool_id", "")).lower()
                                for tx in txs for event in (tx.get("v4_swap_events_fresh_receipt", []) or [])
                                if isinstance(event.get("pool_id"), str)})
    bound_event_pool_ids = sorted(set(event_v4_pool_ids) & set(init_map))
    unbound_event_pool_ids = sorted(set(event_v4_pool_ids) - set(init_map))
    tick_rows = [json.loads(s) for s in Path(tick_path).read_text().splitlines()] if tick_path and Path(tick_path).exists() else []
    tick_pool_ids = sorted({row.get("pool_id", "").lower() for row in tick_rows if row.get("pool_id")})
    tick_by_key = {(row.get("tx", "").lower(), row.get("pool_id", "").lower(), row.get("snapshot")): row
                   for row in tick_rows}
    events_out, scenarios = [], []
    total_swaps = 0
    for tx in txs:
        tx_hash = tx["tx"].lower()
        state = state_by_tx.get(tx_hash)
        state_values = (state or {}).get("state_values", {})
        source_header = state_values.get("liquidation_block:header")
        source_header_hash = str(source_header.get("hash", "")).lower() if isinstance(source_header, dict) else ""
        try:
            source_header_number = _parse_int(source_header.get("number")) if isinstance(source_header, dict) else None
        except (TypeError, ValueError):
            source_header_number = None
        tx_hashes = source_header.get("transactions", []) if isinstance(source_header, dict) else []
        try:
            tx_index = int(tx.get("source_txIndex", -1))
        except (TypeError, ValueError):
            tx_index = -1
        indexed_hash = tx_hashes[tx_index] if isinstance(tx_hashes, list) and 0 <= tx_index < len(tx_hashes) else None
        if isinstance(indexed_hash, dict):
            indexed_hash = indexed_hash.get("hash")
        block_hash_match = bool(state and str(state.get("source_block_hash", "")).lower() == str(tx.get("block_hash", "")).lower()
                                and source_header_hash == str(tx.get("block_hash", "")).lower())
        block_number_match = bool(source_header_number == int(tx.get("source_block", -1)))
        tx_membership_match = bool(isinstance(indexed_hash, str) and indexed_hash.lower() == tx_hash)
        state_identity = (block_hash_match and block_number_match and tx_membership_match
                          and tx_hash not in state_conflicts)
        if not state_identity:
            state = None
            state_values = {}
        tminus_header = state_values.get("tminus60_approx_b528:header")
        post_header = state_values.get("post_liquidation_10min_approx_b6000:header")
        try:
            source_ts = _parse_int(source_header.get("timestamp")) if state_identity else None
            tminus_delta_s = source_ts - _parse_int(tminus_header.get("timestamp")) if source_ts is not None and isinstance(tminus_header, dict) else None
            post_delta_s = _parse_int(post_header.get("timestamp")) - source_ts if source_ts is not None and isinstance(post_header, dict) else None
        except (TypeError, ValueError):
            source_ts = tminus_delta_s = post_delta_s = None
        legs = identify_sell_legs(tx, state, init_map, wsnet_address)
        raw_events = []
        for protocol, key in (("v2", "v2_swap_events_fresh_receipt"),
                              ("v4", "v4_swap_events_fresh_receipt")):
            raw_events.extend({"protocol": protocol, **event} for event in tx.get(key, []) or [])
        raw_events.sort(key=lambda event: _parse_int(event.get("logIndex", 1 << 62)))
        total_swaps += len(raw_events)
        source_flows = (tx.get("erc20_net_flows_raw_by_token", {}) or {}).get(wsnet_address.lower(), {})
        gas_native = tx.get("receipt_gas_cost_native_wei")
        events_out.append({"tx_hash": tx_hash, "block": tx.get("source_block"),
                           "block_hash": tx.get("block_hash"), "tx_index": tx.get("source_txIndex"),
                           "receipt_status": tx.get("receipt_status"), "trace_verified": True,
                           "state_source_block_hash_match": block_hash_match,
                           "state_source_block_number_match": block_number_match,
                           "state_tx_index_membership_match": tx_membership_match,
                           "tminus60_actual_seconds": tminus_delta_s if tminus_delta_s is not None else "UNKNOWN",
                           "post10min_actual_seconds": post_delta_s if post_delta_s is not None else "UNKNOWN",
                           "observed_swap_event_count": len(raw_events),
                           "swap_event_path_raw": json.dumps(raw_events, sort_keys=True, separators=(",", ":")),
                           "sell_leg_count": len(legs),
                           "sell_legs_raw": json.dumps([{k: v for k, v in leg.items() if k != "event"}
                                                         for leg in legs], sort_keys=True, default=str),
                           "wsnet_net_recipient_flows_raw": json.dumps(source_flows, sort_keys=True),
                           "gas_cost_native_wei": gas_native if gas_native is not None else "UNKNOWN",
                           "l1_fee_wei": tx.get("receipt_l1Fee_wei") if tx.get("receipt_l1Fee_field_present") else "UNKNOWN"})
        for band in BANDS:
            for capital in CAPITALS_USD:
                for direction in DIRECTIONS:
                    model_legs = [leg for leg in legs if leg["protocol"] == "v4" and leg["binding"]["hooks"] == "0x" + "00" * 20]
                    hook_legs = [leg for leg in legs if leg["protocol"] == "v4" and leg["binding"]["hooks"] != "0x" + "00" * 20]
                    v2_legs = [leg for leg in legs if leg["protocol"] == "v2"]
                    if model_legs:
                        leg = model_legs[0]
                        state_tminus = tick_by_key.get((tx_hash, leg["pool_id"], "tminus60_approx_b528"))
                        state_pre = tick_by_key.get((tx_hash, leg["pool_id"], "liquidation_preblock"))
                        orientation = single_side_orientation(leg, direction, wsnet_address, state_tminus)
                        state_post = state_by_tx.get(tx_hash, {})
                        post_values = state_post.get("state_values", {}) or {}
                        post_header = post_values.get("post_liquidation_10min_approx_b6000:header")
                        post_pool_slot = post_values.get("post_liquidation_10min_approx_b6000:v4_slot0:" + leg["pool_id"])
                        try:
                            post_delta = (_parse_int(post_header.get("timestamp")) - _parse_int(source_header.get("timestamp"))) if post_header and source_header else None
                        except (TypeError, ValueError):
                            post_delta = None
                        if not state_identity:
                            status, reason = "UNKNOWN", "source block hash/number/txIndex identity mismatch"
                        elif orientation == "INVALID_TOKEN0_AT_UPPER_BOUNDARY":
                            status, reason = "DEGENERATE", "token0-only capital is invalid at P upper boundary for [P*(1-x),P]"
                        elif orientation == "UNKNOWN_TOKEN_IDENTITY":
                            status, reason = "UNKNOWN", "USDG address not identified from Initialize/token metadata"
                        elif orientation != "VALID_TOKEN1_AT_UPPER_BOUNDARY":
                            status, reason = "UNKNOWN", "requested single-sided asset does not bind to pool currency"
                        elif not state_tminus or state_tminus.get("state") != "COLLECTED" or not state_pre or state_pre.get("state") != "COLLECTED":
                            status, reason = "UNKNOWN", "T-60/preblock initialized ticks or liquidityNet unavailable"
                        elif not post_header:
                            status, reason = "UNKNOWN", "post-liquidation +6000-block price/time header unavailable"
                        elif not isinstance(post_pool_slot, str) or len(post_pool_slot) != 66:
                            status, reason = "UNKNOWN", "post-liquidation same-pool slot0 price unavailable"
                        elif post_delta is None or not 570 <= post_delta <= 630:
                            status, reason = "UNKNOWN", f"B+6000 measured timestamp delta={post_delta}; outside 570..630 seconds"
                        else:
                            status, reason = "UNKNOWN", "validated historical USD price and path-specific pro-rata replay unavailable"
                    elif hook_legs:
                        leg = hook_legs[0]
                        status, reason = "RECORD_ONLY_HOOK", "hook pool excluded from model by scope"
                    elif v2_legs:
                        leg = v2_legs[0]
                        status, reason = "UNSUPPORTED_V2", "V2 reserves recorded; concentrated single-range model is not applicable"
                    elif not legs:
                        leg = None
                        status, reason = "UNKNOWN", "no wsNET input leg bound from receipt swap events and pool identity"
                        orientation = "UNKNOWN"
                    else:
                        leg = legs[0]
                        status, reason = "UNKNOWN", "sell-leg protocol or state not modelled"
                        orientation = "NOT_APPLICABLE"
                    if not model_legs and (hook_legs or v2_legs):
                        orientation = "NOT_APPLICABLE"
                    scenarios.append({"tx_hash": tx_hash, "source_block": tx.get("source_block"),
                                      "pool_id": leg.get("pool_id") if leg else "UNKNOWN",
                                      "pool": leg.get("pool") if leg else "UNKNOWN",
                                      "protocol": leg.get("protocol") if leg else "UNKNOWN",
                                      "band_fraction": band, "capital_usd": capital,
                                      "single_sided_asset": direction,
                                      "orientation_status": orientation,
                                      "sell_amount_raw": leg.get("amount_raw") if leg else "UNKNOWN",
                                      "tick_tminus60_state": "COLLECTED" if leg and (tick_by_key.get((tx_hash, leg.get("pool_id", "").lower(), "tminus60_approx_b528")) or {}).get("state") == "COLLECTED" else "UNKNOWN",
                                      "tick_preblock_state": "COLLECTED" if leg and (tick_by_key.get((tx_hash, leg.get("pool_id", "").lower(), "liquidation_preblock")) or {}).get("state") == "COLLECTED" else "UNKNOWN",
                                      "post10min_header": "COLLECTED" if post_header else "UNKNOWN",
                                      "post10min_pool_price_state": "COLLECTED" if leg and leg.get("protocol") == "v4" and isinstance((state_by_tx.get(tx_hash, {}).get("state_values", {}) or {}).get("post_liquidation_10min_approx_b6000:v4_slot0:" + str(leg.get("pool_id"))), str) else "UNKNOWN",
                                      "modeled_fill_raw": "UNKNOWN", "fee_income_raw": "UNKNOWN",
                                      "protocol_fee_raw": "UNKNOWN", "gas_cost_native_wei": gas_native if gas_native is not None else "UNKNOWN",
                                      "adverse_inventory_cost_raw": "UNKNOWN", "residual_inventory_value_raw": "UNKNOWN",
                                      "net_return_usd": "UNKNOWN", "sample_status": status, "reason": reason})
    tminus_seconds = [int(r["tminus60_actual_seconds"]) for r in events_out
                      if str(r["tminus60_actual_seconds"]).isdigit()]
    post_seconds = [int(r["post10min_actual_seconds"]) for r in events_out
                    if str(r["post10min_actual_seconds"]).isdigit()]
    groups = {}
    for row in scenarios:
        key = (row["band_fraction"], row["capital_usd"], row["single_sided_asset"])
        groups.setdefault(key, []).append(row)
    group_verdicts = {"|".join(map(str, key)): decide(rows) for key, rows in sorted(groups.items())}
    for row in scenarios:
        key = "|".join(map(str, (row["band_fraction"], row["capital_usd"], row["single_sided_asset"])))
        group = group_verdicts[key]
        row["bin_verdict"] = group["verdict"]
        row["bin_eligible_n"] = group["eligible_n"]
        row["bin_min_n"] = group["min_bin_n"]
        row["bin_excluded_from_total"] = group["verdict"] == "DEGENERATE"
    group_labels = [v["verdict"] for v in group_verdicts.values()]
    if not group_labels or any(v not in ("POSITIVE", "NEGATIVE") for v in group_labels):
        overall_verdict = "INCOMPLETE"
    elif all(v == "POSITIVE" for v in group_labels):
        overall_verdict = "POSITIVE"
    elif all(v == "NEGATIVE" for v in group_labels):
        overall_verdict = "NEGATIVE"
    else:
        overall_verdict = "MIXED"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    event_path, scenario_path = output_dir / "lh1-events.csv", output_dir / "lh1-scenarios.csv"
    for path, rows in ((event_path, events_out), (scenario_path, scenarios)):
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["tx_hash"])
            writer.writeheader()
            writer.writerows(rows)
    manifest = {str(Path(p)): sha256(p) for p in (summary_path, state_path, initialize_path)}
    for name in ("q1_events_rev.json", "q3_receipts.json", "partial-trace-raw-20261011.jsonl",
                 "partial-trace-20261011.jsonl", "pool-state-3-raw-20261011.jsonl"):
        candidate = Path(summary_path).parent / name
        if candidate.is_file():
            manifest[str(candidate)] = sha256(candidate)
    for path in raw_ledgers:
        if Path(path).is_file():
            manifest[str(Path(path))] = sha256(path)
    audit = json.loads(Path(audit_path).read_text()) if audit_path and Path(audit_path).is_file() else {}
    if audit_path and Path(audit_path).is_file():
        manifest[str(Path(audit_path))] = sha256(audit_path)
    if tick_path and Path(tick_path).is_file():
        manifest[str(Path(tick_path))] = sha256(tick_path)
    code_dir = Path(__file__).resolve().parent
    for name in ("lh1_followup_state.py", "lh1_v3_model.py", "lh1_v4_ticks.py",
                 "lh1_collect_state.py", "lh1_verify_initialize.py", "lh1_rebuild_initialize.py",
                 "lh1_head_gate.py"):
        candidate = code_dir / name
        if candidate.is_file():
            manifest["code/" + name] = sha256(candidate)
    manifest_path = output_dir / "lh1-source-sha256.json"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    command_bundle = next((str(Path(p)) for p in raw_ledgers
                          if Path(p).name == "repro-commands.txt" and Path(p).is_file()), None)
    result = {"expected_scope_rows": 28, "scope_verified_rows": len(txs),
              "scope_missing_rows": 28 - len(txs), "swap_event_count": total_swaps,
              "v4_initialize_candidate_rows": len(init_rows),
              "v4_initialize_verified_rows": sum(r.get("canonical_status") == "VERIFIED" for r in init_rows),
              "v4_event_pool_ids": event_v4_pool_ids,
              "v4_event_pool_ids_with_verified_initialize": bound_event_pool_ids,
              "v4_event_pool_ids_missing_initialize": unbound_event_pool_ids,
              "state_snapshot_rows": len(state_rows), "state_conflict_tx_count": len(state_conflicts),
              "tick_snapshot_rows": len(tick_rows), "tick_pool_ids": tick_pool_ids,
              "initialize_search": initialize_scan_stats(initialize_ledger),
              "scenario_rows": len(scenarios), "sell_leg_rows": sum(len(json.loads(r["sell_legs_raw"])) for r in events_out),
              "tminus60_actual_seconds_minmax": [min(tminus_seconds), max(tminus_seconds)] if tminus_seconds else None,
              "post10min_actual_seconds_minmax": [min(post_seconds), max(post_seconds)] if post_seconds else None,
              "status_counts": {k: sum(r["sample_status"] == k for r in scenarios)
                                for k in sorted({r["sample_status"] for r in scenarios})},
              "orientation_counts": {k: sum(r["orientation_status"] == k for r in scenarios)
                                     for k in sorted({r["orientation_status"] for r in scenarios})},
              "degenerate_group_count": sum(v["verdict"] == "DEGENERATE" for v in group_verdicts.values()),
              "total_verdict": overall_verdict, "group_verdicts": group_verdicts,
              "usd_net_sum": None,
              "usd_net_median": None, "win_rate": None,
              "last_30d_frequency": None, "daily_net_usd": None,
              "source_hashes": manifest}
    summary_path_out = output_dir / "lh1-summary.json"
    summary_path_out.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    sample = ",".join(row["tx_hash"] for row in events_out[:3])
    proof_lines = []
    for row in audit.get("samples", [])[:3]:
        methods = row.get("methods", {})
        proof_lines.append("- raw sample=" + str(row.get("tx")) +
                           "; block=" + str(row.get("source_block")) +
                           "; txIndex=" + str(row.get("source_tx_index")) +
                           "; blockHash=" + str(methods.get("eth_getBlockByNumber", {}).get("block_hash")) +
                           "; blockResponseSHA=" + str(methods.get("eth_getBlockByNumber", {}).get("raw_response_sha256")) +
                           "; receiptResponseSHA=" + str(methods.get("eth_getTransactionReceipt", {}).get("raw_response_sha256")) +
                           "; traceResponseSHA=" + str(methods.get("debug_traceTransaction", {}).get("raw_response_sha256")))
    gate_verdict = overall_verdict
    report_tag = "[DONE]" if gate_verdict in ("POSITIVE", "NEGATIVE", "MIXED") else "[BLOCKED]"
    report_lines = [
        f"{report_tag} L-H1 follow-up result generated from source metrics",
        f"- scope verified rows={len(txs)}/28; missing rows={28-len(txs)}; R033 additional 11 excluded; raw swap events={total_swaps}; V4 event poolIds={len(event_v4_pool_ids)}, source-bound Initialize={len(bound_event_pool_ids)}, missing={json.dumps(unbound_event_pool_ids)}; state rows={len(state_rows)}/28; state conflict tx={len(state_conflicts)}.",
        f"- input SHA256: {json.dumps(manifest, sort_keys=True)}",
        f"- exact remote commands bundle={command_bundle or 'UNKNOWN'}; sha256={manifest.get(command_bundle) if command_bundle else 'UNKNOWN'}.",
        f"- Initialize ranges={result['initialize_search']['ranges']}; searched blocks=[{result['initialize_search']['min_block']},{result['initialize_search']['max_block']}].",
        f"- three canonical sample tx identities={sample}",
        f"- sell legs source-bound={result['sell_leg_rows']}; scenario rows={len(scenarios)}; counts={json.dumps(result['status_counts'], sort_keys=True)}.",
        f"- single-side orientation counts={json.dumps(result['orientation_counts'], sort_keys=True)}; formula band=[P*(1-x),P], x=1/2/5%; invalid token0 rows={result['orientation_counts'].get('INVALID_TOKEN0_AT_UPPER_BOUNDARY', 0)}.",
        f"- B−528 measured timestamp delta seconds min/max={result['tminus60_actual_seconds_minmax']}; B+6000 min/max={result['post10min_actual_seconds_minmax']} (only 570..630 sec accepted as the 10-min mark).",
        f"- aggregate verdict={gate_verdict}; DEGENERATE groups={result['degenerate_group_count']}/{len(group_verdicts)} excluded; min-bin n={MIN_BIN_N}; zero epsilon USD={RETURN_ZERO_EPSILON_USD}; groups separate by band/capital/direction.",
        f"- pooled median/sum/win rate=NOT COMPUTED across unlike parameter bins; daily net=UNKNOWN (30-day denominator not supplied).",
        f"- 1/2/5% × USD 1k/5k/20k × USDG/wsNET rows; USDG/USD quote not assumed; capital conversion required before net return.",
        f"- V2 unsupported rows={result['status_counts'].get('UNSUPPORTED_V2', 0)}; hook record-only rows={result['status_counts'].get('RECORD_ONLY_HOOK', 0)}; verified tick snapshots={result['tick_snapshot_rows']}; tick poolIds={json.dumps(tick_pool_ids)}.",
        "- UNKNOWN costs, post-mark, fees, residual inventory or conversion stay UNKNOWN and are excluded from the aggregate decision.",
        "- NEGATIVE is an allowed and potentially expected outcome; it is reported from the measured criterion without embellishment.",
        f"- feasibility conclusion={'NOT DETERMINED' if overall_verdict == 'INCOMPLETE' else 'outside this replay criterion'}; deployment actions=0.",
        f"- V4 ticks read via PoolManager.extsload (StateLibrary slots 6/offsets 4-5); source: {STATE_LIBRARY_SOURCE}; StateView address call not used.",
        f"- V4 Initialize ABI source: {POOL_MANAGER_SOURCE}",
    ]
    report_lines.extend(proof_lines)
    (output_dir / "REPORT-LH1-FOLLOWUP.md").write_text("\n".join(report_lines) + "\n")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary", type=Path, required=True)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--initialize", type=Path, required=True)
    p.add_argument("--ticks", type=Path)
    p.add_argument("--wsnet-address", required=True)
    p.add_argument("--raw-ledger", action="append", default=[])
    p.add_argument("--audit", type=Path)
    p.add_argument("--initialize-ledger", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    result = build(a.summary, a.state, a.initialize, a.ticks, a.out, a.wsnet_address,
                   a.raw_ledger, a.audit, a.initialize_ledger)
    print(json.dumps({k: result[k] for k in ("scope_verified_rows", "swap_event_count", "sell_leg_rows",
                                              "status_counts", "total_verdict", "degenerate_group_count")}, sort_keys=True))


if __name__ == "__main__":
    main()
