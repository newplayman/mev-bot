#!/usr/bin/env python3
"""Strict, read-only replay of the frozen Sui N012 sample."""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import pathlib
import re
from decimal import Decimal

POPULATION = 377_772
CHECKPOINT_MIN, CHECKPOINT_MAX = 331_737_229, 332_115_000
SUI = "0x" + "0" * 63 + "2::sui::SUI"
USDC = "0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC"
DEX = {
    "0x1eabed72c53feb3805120a081dc15963c204dc8d091542592abaf7a35689b2fb": "Cetus",
    "0xd075338d105482f1527cbfd363d6413558f184dec36d9138a70261e87f486e9c": "Turbos",
    "0x2c8d603bc51326b8c13cef9dd07031a408a48dddb541963357661df5d3204809": "DeepBookV3",
    "0xf48222c4e057fa468baf136bff8e12504209d43850c5778f76159292a96f621e": "DeepBookV3",
    "0xcaf6ba059d539a97646d47f0b9ddf843e138d215e2a12f4585d386f7aec3a": "DeepBookV3",
    "0x4e2df80a5e2fd0392878298c51ce15164222111ccea05504b9291b158f552677": "Aftermath",
    "0x3492c874c1e3b3e2984e8c41b589e642d4d0a5d6459e5a9cfc2d52fd7c89c267": "BluefinSpot",
    "0x70285592c97965e811e0c6f98dccc3a9c2b4ad854b3594faab9597ada267b860": "Momentum",
}
KNOWN = {re.sub(r"^0x0+", "0x", k.lower()): v for k, v in DEX.items()}
KNOWN_DEX_MODULES = {"cetus", "turbos", "deepbookv3", "bluefin", "momentum", "swap_router", "orderbook", "clmm"}


def canon_package(p: str) -> str:
    s = p.lower()
    return "0x" + s[2:].lstrip("0") if s.startswith("0x") else s


def dex_swap(call: dict) -> tuple[str, str, str] | None:
    """Return (venue, input type, output type) only for explicit known primitives."""
    pkg = canon_package(str(call.get("package", "")))
    venue = KNOWN.get(pkg)
    fn, mod = call.get("function"), call.get("module")
    tys = call.get("typeArguments") or []
    if not venue or not isinstance(fn, str):
        return None
    # Package identity and an executable primitive are both mandatory. In particular,
    # flash/repay helpers, quotes, callbacks, and function names on unknown packages fail.
    if venue == "Turbos" and mod == "gateway" and fn == "swap_assets" and len(tys) >= 2:
        return venue, tys[0], tys[1]
    if venue == "Turbos" and mod == "pool" and fn == "swap" and len(tys) >= 2:
        return venue, tys[0], tys[1]
    if venue == "DeepBookV3" and mod in {"deepbookv3", "pool"} and fn in {
        "swap_a2b", "swap_b2a", "swap_a2b_v2", "swap_b2a_v2",
        "swap_exact_base_for_quote", "swap_exact_quote_for_base",
    } and len(tys) >= 2:
        reverse = "b2a" in fn or "quote_for_base" in fn
        return venue, tys[1] if reverse else tys[0], tys[0] if reverse else tys[1]
    if venue == "Cetus" and mod in {"pool", "clmm_pool", "cetus"} and fn in {
        "swap_a2b", "swap_b2a", "swap"
    } and len(tys) >= 2:
        reverse = fn == "swap_b2a"
        return venue, tys[1] if reverse else tys[0], tys[0] if reverse else tys[1]
    if venue == "Aftermath" and mod in {"router", "pool"} and fn in {
        "swap", "swap_exact_in", "swap_exact_input"
    } and len(tys) >= 2:
        return venue, tys[0], tys[1]
    if venue == "BluefinSpot" and mod == "bluefin" and fn in {"swap", "swap_a2b", "swap_b2a"} and len(tys) >= 2:
        reverse = fn == "swap_b2a"
        return venue, tys[1] if reverse else tys[0], tys[0] if reverse else tys[1]
    if venue == "Momentum" and mod in {"momentum", "pool"} and fn in {"swap_x2y", "swap_y2x"} and len(tys) >= 2:
        reverse = fn == "swap_y2x"
        return venue, tys[1] if reverse else tys[0], tys[0] if reverse else tys[1]
    return None


def directional_unverified_swap(call: dict) -> tuple[str, str] | None:
    """A direction-shaped primitive whose package ID is not established by N001."""
    mod, fn = call.get("module"), call.get("function")
    tys = call.get("typeArguments") or []
    if mod not in KNOWN_DEX_MODULES or not isinstance(fn, str) or len(tys) < 2:
        return None
    if mod in {"swap_router", "router"} and fn == "swap_exact_input":
        return tys[0], tys[1]
    directions = {
        "swap_a2b": False, "swap_b2a": True, "swap_x2y": False, "swap_y2x": True,
        "swap_exact_x_to_y": False, "swap_exact_y_to_x": True,
        "swap_exact_base_for_quote": False, "swap_exact_quote_for_base": True,
        "swap_exact_base_for_quote_deepless_w2": False,
        "swap_exact_quote_for_base_deepless_w2": True,
    }
    if fn not in directions:
        return None
    reverse = directions[fn]
    return (tys[1], tys[0]) if reverse else (tys[0], tys[1])


def txs_in_file(path: pathlib.Path):
    with gzip.open(path, "rb") as f:
        raw = f.read()
    doc = json.loads(raw)
    cp = doc.get("data", {}).get("checkpoint", {})
    sn = int(cp.get("sequenceNumber", -1))
    txs = cp.get("transactions", {}).get("nodes")
    if not isinstance(txs, list):
        raise ValueError(f"missing transaction nodes in {path}")
    return sn, txs, cp, hashlib.sha256(raw).hexdigest()


def raw_sha(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def analyze(root: pathlib.Path, output: pathlib.Path, price_meta: pathlib.Path) -> dict:
    pages = sorted((root / "raw_pages").glob("*.json.gz"))
    by_cp: dict[int, list[tuple[pathlib.Path, bool]]] = collections.defaultdict(list)
    for p in pages:
        m = re.fullmatch(r"checkpoint_(\d+)_page_(\d+)\.json\.gz", p.name)
        if not m:
            raise ValueError(f"unexpected cache filename {p.name}")
        by_cp[int(m.group(1))].append((p, False))
    expected = set(json.loads((root / "collection_state.json").read_text())["completed_sns"])
    missing, extra = expected - set(by_cp), set(by_cp) - expected
    if len(expected) != 2500 or extra:
        raise ValueError(f"frozen frame mismatch: state={len(expected)}, cache={len(by_cp)}, missing={len(missing)}, extra={len(extra)}")
    if min(expected) < CHECKPOINT_MIN or max(expected) > CHECKPOINT_MAX:
        raise ValueError("checkpoint outside frozen range")
    manifest = [json.loads(line) for line in (root / "pages_manifest.jsonl").read_text().splitlines() if line.strip()]
    if len(manifest) != len(pages) + len(missing):
        raise ValueError(f"manifest/page count mismatch {len(manifest)} vs {len(pages)}")
    m_by_file = {}
    for row in manifest:
        fn = f"checkpoint_{row['checkpoint_sn']}_page_{row['page_index']}.json.gz"
        m_by_file[fn] = row
    reused, manifest_errors = 0, []
    old_root = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/raw_checkpoints")
    for sn in sorted(missing):
        rows = [r for r in manifest if r["checkpoint_sn"] == sn]
        if len(rows) != 1 or rows[0].get("page_index") != 0 or not rows[0].get("reused_from_old_raw") or rows[0].get("has_next_page"):
            manifest_errors.append(f"old_fallback_manifest_invalid:{sn}")
            continue
        p = old_root / f"checkpoint_{sn}.json.gz"
        if not p.is_file():
            manifest_errors.append(f"old_fallback_missing:{sn}")
            continue
        raw_sn, raw_txs, _, body_sha = txs_in_file(p)
        if raw_sn != sn or len(raw_txs) != rows[0].get("tx_count") or body_sha != rows[0].get("body_sha256"):
            manifest_errors.append(f"old_fallback_mismatch:{sn}")
            continue
        by_cp[sn].append((p, True))
        reused += 1
    prices = json.loads(price_meta.read_text()).get("hourly_prices", {})
    # User permits a close-based proxy only if it is named accurately; all SUI amounts
    # are divided by 1e9. USDC is treated as $1 only when exact coin type is observed.
    records, seen_digests, cp_tx_counts = [], set(), collections.Counter()
    counters = collections.Counter()
    signer_cluster, package_cluster = collections.Counter(), collections.Counter()
    negative_helper_fixtures = []
    unverified_primitive_counts = collections.Counter()
    unverified_route_records = []
    strict_flash_records = []
    gas_net_sum_mist = Decimal(0)
    for sn, file_rows in sorted(by_cp.items()):
        cp_nodes = None
        for p, is_reused in sorted(file_rows, key=lambda x: int(x[0].name.rsplit("_page_", 1)[1].split(".")[0]) if "_page_" in x[0].name else 0):
            row = m_by_file.get(p.name)
            if is_reused:
                row = next((r for r in manifest if r["checkpoint_sn"] == sn), None)
            if row is None:
                if not is_reused:
                    manifest_errors.append(f"unindexed:{p.name}")
            else:
                if row.get("status") != 200:
                    manifest_errors.append(f"status:{p.name}:{row.get('status')}")
                if row.get("reused_from_old_raw"):
                    if not CHECKPOINT_MIN <= sn <= CHECKPOINT_MAX:
                        manifest_errors.append(f"reused_out_of_range:{p.name}")
            _, txs, cp, body_sha = txs_in_file(p)
            if row and row.get("body_sha256") and body_sha != row["body_sha256"]:
                manifest_errors.append(f"body_sha_mismatch:{p.name}")
            actual_sha = raw_sha(p)
            cp_nodes = cp
            counters["raw_pages"] += 1
            for tx in txs:
                dg = tx.get("digest")
                if dg in seen_digests:
                    counters["duplicate_digest"] += 1
                    continue
                seen_digests.add(dg)
                cp_tx_counts[sn] += 1
                if cp.get("timestamp") is None:
                    counters["missing_timestamp"] += 1
                    continue
                counter = tx.get("transactionJson")
                tx_kind = (counter or {}).get("kind", {}).get("kind")
                ptx = (counter or {}).get("kind", {}).get("programmableTransaction", {})
                commands = ptx.get("commands")
                if tx_kind != "PROGRAMMABLE_TRANSACTION":
                    counters["non_programmable_transaction_kind"] += 1
                elif not isinstance(commands, list):
                    counters["programmable_transaction_commands_missing"] += 1
                sender_obj = tx.get("sender")
                sender = sender_obj.get("address") if isinstance(sender_obj, dict) else None
                effects = tx.get("effects") or {}
                changes = effects.get("balanceChangesJson")
                gas_payment = (tx.get("transactionJson", {}).get("gasPayment") or {})
                gas_owner = gas_payment.get("owner")
                gas_summary = ((effects.get("gasEffects") or {}).get("gasSummary") or {})
                if gas_owner is None:
                    counters["gas_owner_missing"] += 1
                else:
                    counters["gas_owner_present"] += 1
                    if sender_obj and gas_owner != sender:
                        counters["gas_owner_differs_from_sender"] += 1
                if not gas_summary:
                    counters["gas_summary_missing"] += 1
                else:
                    try:
                        computation = Decimal(str(gas_summary["computationCost"]))
                        storage = Decimal(str(gas_summary["storageCost"]))
                        rebate = Decimal(str(gas_summary["storageRebate"]))
                        gas_net_sum_mist += computation + storage - rebate
                    except (KeyError, ValueError, ArithmeticError):
                        counters["gas_summary_partial"] += 1
                if not sender:
                    counters["sender_missing"] += 1
                if not isinstance(commands, list):
                    counters["commands_missing_or_not_list"] += 1
                if not isinstance(changes, list):
                    counters["balance_changes_missing_or_not_list"] += 1
                if not isinstance(commands, list) or not sender or not isinstance(changes, list):
                    counters["missing_actor_or_effect_or_commands"] += 1
                    continue
                # Owner=sender only. Third-party, pool, router, sponsor, and gas-owner
                # balance changes never become principal evidence.
                deltas: dict[str, int] = collections.defaultdict(int)
                for bc in changes:
                    if bc.get("address") == sender:
                        try:
                            deltas[bc["coinType"]] += int(bc["amount"])
                        except (KeyError, TypeError, ValueError):
                            counters["malformed_sender_balance_change"] += 1
                calls = []
                unverified_calls = []
                all_named_swap = []
                for index, command in enumerate(commands):
                    call = command.get("moveCall")
                    if not isinstance(call, dict):
                        continue
                    func = str(call.get("function", ""))
                    pkg = canon_package(str(call.get("package", "")))
                    if "swap" in func.lower():
                        all_named_swap.append((index, call))
                    proof = dex_swap(call)
                    if proof:
                        venue, asset_in, asset_out = proof
                        calls.append({"command_index": index, "package": call["package"], "module": call.get("module"),
                                      "function": func, "type_arguments": call.get("typeArguments", []),
                                      "venue": venue, "input_type": asset_in, "output_type": asset_out})
                    else:
                        maybe = directional_unverified_swap(call)
                        if maybe:
                            asset_in, asset_out = maybe
                            unverified_calls.append({"command_index": index, "package": call["package"], "module": call.get("module"),
                                                     "function": func, "type_arguments": call.get("typeArguments", []),
                                                     "input_type": asset_in, "output_type": asset_out})
                            unverified_primitive_counts[(canon_package(str(call.get("package", ""))), call.get("module"), func)] += 1
                    if not proof and ("repay" in func.lower() or "flash" in func.lower() or func in {"swap_pay_amount", "confirm_swap", "new_swap_context"}):
                        if len(negative_helper_fixtures) < 12:
                            negative_helper_fixtures.append({"digest": dg, "sender": sender, "command_index": index,
                                                             "package": call.get("package"), "module": call.get("module"),
                                                             "function": func, "counted_as_dex": False})
                counters["txs"] += 1
                counters["explicit_known_dex_swap_calls"] += len(calls)
                if calls:
                    for call in calls:
                        package_cluster[canon_package(call["package"])] += 1
                    signer_cluster[sender] += 1
                if len(deltas) == 0:
                    counters["no_sender_changes"] += 1
                    continue
                if len(calls) < 2 or not sender:
                    # Unknown package IDs can expose a direction-shaped primitive,
                    # but remain an UNKNOWN coverage bucket; they never qualify.
                    route_calls = calls + unverified_calls
                else:
                    route_calls = calls + unverified_calls
                # Find a directed closed route A -> ... -> A through consecutive
                # primitive calls. A must also have a negative sender delta before
                # any positive endpoint can qualify. Net intermediate legs are exact-zero.
                route = None
                for start, first in enumerate(route_calls):
                    a = first["input_type"]
                    if deltas.get(a, 0) <= 0:  # same coin must net positive after cycle
                        continue
                    path = [first]
                    current = first["output_type"]
                    for nxt in route_calls[start + 1:]:
                        if nxt["input_type"] != current:
                            continue
                        path.append(nxt)
                        current = nxt["output_type"]
                        if current == a and len(path) >= 2:
                            intermediates = {z["output_type"] for z in path[:-1]}
                            intermediates -= {a}
                            if all(deltas.get(t, 0) == 0 for t in intermediates):
                                route = {"asset_a": a, "calls": path, "intermediate_types": sorted(intermediates),
                                         "all_calls_verified": all(c in calls for c in path)}
                                break
                    if route:
                        break
                if not route:
                    continue
                funding_helpers = [str((c.get("moveCall") or {}).get("function", "")) for c in commands
                                   if any(token in str((c.get("moveCall") or {}).get("function", "")).lower()
                                          for token in ("borrow", "flash", "loan", "repay", "return_base", "return_quote"))]
                if not route["all_calls_verified"]:
                    counters["unverified_route_cycles"] += 1
                    a = route["asset_a"]
                    funding = "UNKNOWN_BORROW_OR_FLASH_PATH" if funding_helpers else "NO_EXPLICIT_BORROW_OR_FLASH_CALL"
                    if funding_helpers:
                        counters["unverified_borrow_or_flash_routes"] += 1
                    else:
                        counters["unverified_direct_routes"] += 1
                    unresolved = {"digest": dg, "checkpoint": sn, "timestamp": cp["timestamp"],
                        "sender": sender, "asset_a": a, "asset_a_sender_net_raw": str(deltas[a]),
                        "sender_deltas_raw": {k: str(v) for k, v in sorted(deltas.items())},
                        "intermediate_types": route["intermediate_types"], "route_calls": route["calls"],
                        "funding_classification": funding, "funding_helper_names": funding_helpers,
                        "reason_unknown": "directional primitives form a closed path, but package identity lacks source-backed confirmation in N001; borrow/flash path also requires separate principal proof when present",
                        "raw_page": p.name, "raw_gzip_sha256": actual_sha,
                        "suiscan_url": f"https://suiscan.xyz/mainnet/tx/{dg}"}
                    if a == SUI:
                        close = prices.get(cp["timestamp"][:13])
                        if close is None:
                            unresolved["a_usd"] = None
                            unresolved["price_status"] = "UNKNOWN_HOURLY_PRICE"
                        else:
                            unresolved["a_usd"] = float(Decimal(deltas[a]) / Decimal(1_000_000_000) * Decimal(str(close)))
                            unresolved["price_usd"] = float(close)
                            unresolved["price_status"] = "hourly_close_proxy"
                    elif a == USDC:
                        unresolved["a_usd"] = float(Decimal(deltas[a]) / Decimal(1_000_000))
                        unresolved["price_usd"] = 1.0
                        unresolved["price_status"] = "USDC_par_proxy"
                    else:
                        unresolved["a_usd"] = None
                        unresolved["price_status"] = "UNKNOWN_ASSET_PRICE_AND_DECIMALS"
                    unverified_route_records.append(unresolved)
                    continue
                counters["strict_cycle_candidates"] += 1
                a = route["asset_a"]
                amount = deltas[a]
                record = {"digest": dg, "checkpoint": sn, "timestamp": cp["timestamp"], "sender": sender,
                          "asset_a": a, "asset_a_sender_net_raw": str(amount), "sender_deltas_raw": {k: str(v) for k,v in sorted(deltas.items())},
                          "intermediates": route["intermediate_types"], "route_calls": route["calls"], "fee_owner": gas_owner,
                          "gas_summary": gas_summary,
                          "gas_price": (tx.get("gasInput") or {}).get("gasPrice"), "reference_gas_price": cp.get("epoch",{}).get("referenceGasPrice"),
                          "raw_page": p.name, "raw_gzip_sha256": actual_sha}
                if funding_helpers:
                    counters["strict_flash_cycle_candidates"] += 1
                    record["funding_classification"] = "FLASH_OR_BORROW_PATH_SEPARATE"
                    record["funding_helper_names"] = funding_helpers
                    strict_flash_records.append(record)
                    counters["strict_cycle_candidates"] -= 1
                    continue
                # Price A only for precisely identified SUI or USDC. Unknown decimals
                # and unknown prices stay UNKNOWN; amount remains visible in raw units.
                if a == SUI:
                    dt = Decimal(amount) / Decimal(1_000_000_000)
                    hour = cp["timestamp"][:13]
                    price = prices.get(hour)
                    if price is None:
                        record.update(price_usd=None, a_usd=None, price_status="UNKNOWN_HOURLY_PRICE")
                        counters["unpriced_a"] += 1
                    else:
                        record.update(price_usd=float(price), a_usd=float(dt * Decimal(str(price))), price_status="hourly_close_proxy")
                elif a == USDC:
                    record.update(price_usd=1.0, a_usd=float(Decimal(amount) / Decimal(1_000_000)), price_status="USDC_par_proxy")
                else:
                    record.update(price_usd=None, a_usd=None, price_status="UNKNOWN_ASSET_PRICE_AND_DECIMALS")
                    counters["unpriced_a"] += 1
                records.append(record)
    # Input manifest cross-check against filesystem (including exact page names).
    if {k for k in m_by_file if not any(r.get("reused_from_old_raw") and k == f"checkpoint_{r['checkpoint_sn']}_page_{r['page_index']}.json.gz" for r in manifest)} != {p.name for p in pages}:
        manifest_errors.append("manifest_filesystem_set_mismatch")
    checkpoint_n = len(expected)
    tx_total = len(seen_digests)
    # Observed USD can be reported only for priced A values; missing prices remain UNKNOWN.
    observed = sum(Decimal(str(r["a_usd"])) for r in records if r.get("a_usd") is not None and Decimal(r["asset_a_sender_net_raw"]) > 0)
    pi = Decimal(checkpoint_n) / Decimal(POPULATION)
    expansion = Decimal(POPULATION) / Decimal(checkpoint_n)
    # One uniform checkpoint sample is the frozen PSU design. 24h duration is 1 day.
    estimated_day = observed * expansion
    unresolved_priced_usd = sum(Decimal(str(r["a_usd"])) for r in unverified_route_records if r.get("a_usd") is not None)
    ranked = sorted(records, key=lambda r: (Decimal(str(r.get("a_usd") or 0)), r["digest"]), reverse=True)
    drop_n = (len(ranked) + 99) // 100 if ranked else 0  # ceil(1% of candidate transactions)
    trimmed = sum(Decimal(str(r["a_usd"])) for r in ranked[drop_n:] if r.get("a_usd") is not None)
    summary = {"schema": "n012-sui-strict-v1", "window_utc": "2026-10-08T16:20:22Z..2026-10-09T16:19:42Z",
               "frozen_range": [CHECKPOINT_MIN, CHECKPOINT_MAX], "population_checkpoints": POPULATION,
               "sampled_checkpoints": checkpoint_n, "pi": float(pi), "expansion_factor": float(expansion),
               "unique_transactions": tx_total, "raw_page_files": len(pages) + reused, "raw_page_manifest_rows": len(manifest),
               "duplicate_transaction_digests": counters["duplicate_digest"], "reused_old_page_count": reused,
               "manifest_errors": manifest_errors, "coverage_status": "COMPLETE_CHECKPOINT_FRAME" if not manifest_errors and reused == len(missing) else "UNKNOWN",
               "known_dex_swap_calls_counted": counters["explicit_known_dex_swap_calls"],
               "strict_cycle_candidate_count": counters["strict_cycle_candidates"], "unpriced_a_count": counters["unpriced_a"],
               "strict_flash_cycle_candidate_count": counters["strict_flash_cycle_candidates"],
               "strict_flash_cycle_records": strict_flash_records[:20],
               "unverified_directional_primitive_calls": sum(unverified_primitive_counts.values()),
               "unverified_directional_primitive_top20": [(list(k), v) for k, v in unverified_primitive_counts.most_common(20)],
               "unverified_route_cycle_count": counters["unverified_route_cycles"],
               "unverified_route_cycle_examples": unverified_route_records[:20],
               "unverified_route_subset_observed_a_usd_not_total": float(unresolved_priced_usd),
               "unverified_route_subset_expanded_usd_day_not_upper": float(unresolved_priced_usd * expansion),
               "priced_observed_a_usd": float(observed), "priced_expanded_usd_day": float(estimated_day),
               "drop_top_ceil_1pct_candidate_count": drop_n, "drop_top_1pct_observed_a_usd": float(trimmed),
               "drop_top_1pct_expanded_usd_day": float(trimmed * expansion),
               "hourly_close_prices_are_proxy_not_vwap": True,
               "gas_fee_policy": "Sui sender balanceChanges are net of effects; gas owner is separately counted, gasSummary net MIST is aggregated as computation+storage-storageRebate for audit only; upper bound does not subtract fee/tips and no fee gross-up is added without qualifying candidate-level sponsor/ownership evidence",
               "gas_summary_known_net_total_mist_audit_only": str(gas_net_sum_mist),
               "sender_cluster_count_with_known_dex_calls": len(signer_cluster),
               "known_package_cluster_count": len(package_cluster),
               "known_package_call_top20": package_cluster.most_common(20),
               "cluster_top1_amount_and_tx_count": "UNKNOWN; strict cycle candidates have not yet been reconciled to ownership/package attribution",
               "helper_negative_controls": negative_helper_fixtures,
               "counter_values": dict(counters),
               "source_collection_state_sha256": raw_sha(root / "collection_state.json"),
               "source_pages_manifest_sha256": raw_sha(root / "pages_manifest.jsonl"),
               "price_metadata_sha256": raw_sha(price_meta),
               "records": records,
               "candidate_records_top20": ranked[:20]}
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    with gzip.open(output / "strict_candidates.jsonl.gz", "wt", encoding="utf-8") as f:
        for row in records:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with gzip.open(output / "all_nontrivial_cycles.jsonl.gz", "wt", encoding="utf-8") as f:
        for row in records:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=pathlib.Path, required=True)
    ap.add_argument("--output", type=pathlib.Path, required=True)
    ap.add_argument("--price-metadata", type=pathlib.Path, required=True)
    args = ap.parse_args()
    result = analyze(args.root, args.output, args.price_metadata)
    print(json.dumps({k: result[k] for k in ["sampled_checkpoints", "unique_transactions", "raw_page_files", "reused_old_page_count", "manifest_errors", "known_dex_swap_calls_counted", "strict_cycle_candidate_count", "priced_observed_a_usd", "priced_expanded_usd_day", "drop_top_1pct_expanded_usd_day", "unpriced_a_count"]}, indent=2))


if __name__ == "__main__":
    main()
