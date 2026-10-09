#!/usr/bin/env python3
"""Offline G-009 ERC-20 flow analyzer with strict raw/coverage validation.

The analyzer never performs RPC calls. Raw Transfer quantities remain isolated
by token contract; a cross-token USD ranking is emitted only when every
analyzed transfer has verified token decimals and a verified block-scoped USD
price. Partial scans are reported as samples and cannot be promoted to a full
window ranking.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO_ADDRESS = "0x" + "0" * 40
DEAD_ADDRESS = "0x000000000000000000000000000000000000dead"


def _json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path}:{number}: expected JSON object")
            rows.append(item)
    return rows


def _hex_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field}: bool is not an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    raise ValueError(f"{field}: expected integer or hex string")


def _address_topic(value: Any) -> Optional[str]:
    if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
        return None
    body = value[2:]
    if any(ch not in "0123456789abcdefABCDEF" for ch in body) or body[:24].lower() != "0" * 24:
        return None
    return "0x" + body[-40:].lower()


def _is_transfer(log: Dict[str, Any]) -> bool:
    topics = log.get("topics")
    if log.get("removed") is True or not isinstance(topics, list) or len(topics) != 3:
        return False
    if not isinstance(topics[0], str) or topics[0].lower() != TRANSFER_TOPIC:
        return False
    if _address_topic(topics[1]) is None or _address_topic(topics[2]) is None:
        return False
    token = log.get("address")
    data = log.get("data")
    return (
        isinstance(token, str)
        and len(token) == 42
        and token.startswith("0x")
        and all(c in "0123456789abcdefABCDEF" for c in token[2:])
        and isinstance(data, str)
        and len(data) == 66
        and data.startswith("0x")
        and all(c in "0123456789abcdefABCDEF" for c in data[2:])
    )


def _merge_ranges(ranges: Sequence[Tuple[int, int]]) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
    """Return merged inclusive ranges and uncovered gaps for the supplied set."""
    ordered = sorted(ranges)
    merged: List[Tuple[int, int]] = []
    overlaps: List[Tuple[int, int]] = []
    for start, end in ordered:
        if start > end:
            raise ValueError(f"invalid inclusive range {start}..{end}")
        if not merged or start > merged[-1][1] + 1:
            merged.append((start, end))
        else:
            if start <= merged[-1][1]:
                overlaps.append((start, min(end, merged[-1][1])))
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged, overlaps


def _gaps(start: int, end: int, merged: Sequence[Tuple[int, int]]) -> List[Tuple[int, int]]:
    gaps: List[Tuple[int, int]] = []
    cursor = start
    for left, right in merged:
        if right < start or left > end:
            continue
        left, right = max(left, start), min(right, end)
        if left > cursor:
            gaps.append((cursor, left - 1))
        cursor = max(cursor, right + 1)
    if cursor <= end:
        gaps.append((cursor, end))
    return gaps


def _load_response(raw_path: Path) -> Dict[str, Any]:
    opener = gzip.open if raw_path.suffix == ".gz" else open
    with opener(raw_path, "rt", encoding="utf-8") as f:
        payload = json.load(f)
    if not isinstance(payload, dict):
        raise ValueError(f"{raw_path}: raw payload must be an object")
    return payload


def _verify_header_evidence(chain_dir: Path, window: Dict[str, Any]) -> Dict[str, Any]:
    issues: List[str] = []
    path = chain_dir / "headers.jsonl"
    if not path.is_file():
        return {"ok": False, "issues": ["headers.jsonl missing"], "header_count": 0}
    rows = _jsonl(path)
    by_block: Dict[int, Dict[str, Any]] = {}
    ordered: List[Tuple[int, int]] = []
    for row in rows:
        try:
            block = _hex_int(row.get("block_number"), "header.block_number")
            timestamp = _hex_int(row.get("timestamp"), "header.timestamp")
        except (ValueError, TypeError) as exc:
            issues.append(str(exc))
            continue
        if block in by_block and by_block[block].get("hash") != row.get("hash"):
            issues.append(f"conflicting hashes for header block {block}")
        by_block[block] = row
        ordered.append((block, timestamp))
    ordered.sort()
    if any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(ordered, ordered[1:])):
        issues.append("cached header block/timestamp order is not monotone")
    for block_key, time_key, label in (("start_block", "start_timestamp", "start"), ("head_block", "head_timestamp", "head")):
        try:
            block = _hex_int(window[block_key], f"window.{block_key}")
            timestamp = _hex_int(window[time_key], f"window.{time_key}")
        except (KeyError, ValueError, TypeError) as exc:
            issues.append(f"invalid window {label} boundary: {exc}")
            continue
        header = by_block.get(block)
        if header is None:
            issues.append(f"boundary header missing: {label} block {block}")
        elif _hex_int(header.get("timestamp"), "header.timestamp") != timestamp:
            issues.append(f"boundary timestamp mismatch: {label}")
        if header is not None and (not isinstance(header.get("hash"), str) or not header["hash"].startswith("0x")):
            issues.append(f"boundary header hash missing: {label}")
    boundary_path = chain_dir / "daily_boundaries.json"
    boundary_count = 0
    if not boundary_path.is_file():
        issues.append("daily_boundaries.json missing")
    else:
        data = _json(boundary_path)
        boundaries = data.get("boundaries", []) if isinstance(data, dict) else []
        if not isinstance(boundaries, list):
            issues.append("daily boundaries malformed")
        else:
            boundary_count = len(boundaries)
            expected_targets = []
            start_ts = _hex_int(window["start_timestamp"], "window.start_timestamp")
            end_ts = _hex_int(window["head_timestamp"], "window.head_timestamp")
            first_midnight = (start_ts // 86400 + 1) * 86400
            while first_midnight <= end_ts:
                expected_targets.append(first_midnight)
                first_midnight += 86400
            observed_targets: List[int] = []
            for item in boundaries:
                try:
                    target = _hex_int(item["target_timestamp"], "boundary.target_timestamp")
                    current = _hex_int(item["header_timestamp"], "boundary.header_timestamp")
                    prior = _hex_int(item["previous_header"]["timestamp"], "boundary.previous_header.timestamp")
                    block = _hex_int(item["first_block_at_or_after"], "boundary.block")
                    prev_block = _hex_int(item["previous_header"]["block_number"], "boundary.previous_block")
                    observed_targets.append(target)
                    if not (prior < target <= current and prev_block < block):
                        issues.append(f"UTC boundary bracket invalid at target {target}")
                    previous_cached = by_block.get(prev_block)
                    current_cached = by_block.get(block)
                    if previous_cached is None or current_cached is None:
                        issues.append(f"UTC boundary headers absent from header cache at target {target}")
                    else:
                        if _hex_int(previous_cached.get("timestamp"), "header.timestamp") != prior:
                            issues.append(f"previous UTC boundary header mismatch at target {target}")
                        if _hex_int(current_cached.get("timestamp"), "header.timestamp") != current:
                            issues.append(f"current UTC boundary header mismatch at target {target}")
                except (KeyError, ValueError, TypeError) as exc:
                    issues.append(f"malformed UTC boundary: {exc}")
            if sorted(observed_targets) != expected_targets:
                issues.append("daily UTC boundary target set does not match frozen window")
    return {"ok": not issues, "issues": issues, "header_count": len(rows), "daily_boundary_count": boundary_count}


def _read_metadata(path: Optional[Path]) -> Dict[str, Any]:
    if path is None:
        return {}
    value = _json(path)
    if not isinstance(value, dict) or not isinstance(value.get("tokens", {}), dict):
        raise ValueError("metadata JSON must have a tokens object")
    return {str(k).lower(): v for k, v in value.get("tokens", {}).items()}


def _read_prices(path: Optional[Path]) -> Dict[str, List[Dict[str, Any]]]:
    if path is None:
        return {}
    value = _json(path)
    if not isinstance(value, dict) or not isinstance(value.get("tokens", {}), dict):
        raise ValueError("prices JSON must have a tokens object")
    out: Dict[str, List[Dict[str, Any]]] = {}
    for token, item in value["tokens"].items():
        if not isinstance(item, dict) or not isinstance(item.get("prices", []), list):
            raise ValueError(f"price entries for {token} must contain a prices array")
        out[str(token).lower()] = item["prices"]
    return out


def _price_at(token: str, block: int, prices: Dict[str, List[Dict[str, Any]]]) -> Optional[Decimal]:
    matches = []
    for item in prices.get(token, []):
        try:
            lo, hi = int(item["from_block"]), int(item["to_block"])
            price = Decimal(str(item["usd_price"]))
        except (KeyError, ValueError, TypeError, InvalidOperation):
            continue
        if lo <= block <= hi and item.get("verified") is True and item.get("source") and price > 0:
            matches.append(price)
    return matches[0] if len(matches) == 1 else None


def _format_units(raw: int, decimals: Optional[int]) -> Optional[str]:
    if decimals is None:
        return None
    sign = "-" if raw < 0 else ""
    value = abs(raw)
    if decimals == 0:
        return sign + str(value)
    digits = str(value).rjust(decimals + 1, "0")
    return sign + digits[:-decimals] + "." + digits[-decimals:]


def analyze_chain(
    chain_dir: Path,
    token_metadata: Optional[Dict[str, Any]] = None,
    prices: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    chain_dir = Path(chain_dir)
    window_path, manifest_path = chain_dir / "window.json", chain_dir / "manifest.jsonl"
    if not window_path.is_file() or not manifest_path.is_file():
        raise FileNotFoundError(f"{chain_dir}: window.json and manifest.jsonl are required")
    window = _json(window_path)
    chain_id = int(window["chain_id"])
    start, end = int(window["start_block"]), int(window["head_block"])
    if start > end:
        raise ValueError("window start_block exceeds head_block")
    metadata = {str(k).lower(): v for k, v in (token_metadata or {}).items()}
    price_map = {str(k).lower(): v for k, v in (prices or {}).items()}

    issues: List[str] = []
    successful_ranges: List[Tuple[int, int]] = []
    valid_logs: List[Dict[str, Any]] = []
    bad_rows = 0
    raw_count_mismatch = 0
    response_errors = 0
    malformed_logs = 0
    erc721_shape_count = 0
    dedupe: set[Tuple[str, int]] = set()
    duplicate_logs = 0
    seen_log_total = 0
    raw_evidence: List[Dict[str, Any]] = []
    manifest_rows = _jsonl(manifest_path)
    for row_no, row in enumerate(manifest_rows, 1):
        try:
            lo, hi = int(row["from_block"]), int(row["to_block"])
            if lo < start or hi > end or lo > hi:
                raise ValueError("manifest range outside frozen window or reversed")
            if row.get("ok") is not True or row.get("leaf_success") is not True:
                bad_rows += 1
                issues.append(f"manifest row {row_no} not successful")
                continue
            raw_path = Path(row["raw_path"])
            if not raw_path.is_absolute():
                raw_path = chain_dir / raw_path
            if not raw_path.is_file():
                bad_rows += 1
                issues.append(f"manifest row {row_no} raw missing: {raw_path}")
                continue
            raw_digest = hashlib.sha256(raw_path.read_bytes()).hexdigest()
            payload = _load_response(raw_path)
            if payload.get("method") != "eth_getLogs":
                raise ValueError(f"manifest row {row_no} raw method is not eth_getLogs")
            params = payload.get("params")
            if not isinstance(params, list) or len(params) != 1 or not isinstance(params[0], dict):
                raise ValueError(f"manifest row {row_no} raw params malformed")
            if _hex_int(params[0].get("fromBlock"), "params.fromBlock") != lo or _hex_int(params[0].get("toBlock"), "params.toBlock") != hi:
                raise ValueError(f"manifest row {row_no} raw range mismatch")
            if row.get("endpoint_alias") != payload.get("endpoint_alias"):
                raise ValueError(f"manifest row {row_no} endpoint alias mismatch")
            response = payload.get("response")
            if not isinstance(response, dict) or response.get("error") is not None or not isinstance(response.get("result"), list):
                response_errors += 1
                raise ValueError(f"manifest row {row_no} raw response failed/malformed")
            logs = response["result"]
            raw_evidence.append({"from_block": lo, "to_block": hi, "endpoint_alias": row.get("endpoint_alias"), "raw_path": str(raw_path), "raw_sha256": raw_digest, "response_logs": len(logs)})
            seen_log_total += len(logs)
            if row.get("log_count") is not None and int(row["log_count"]) != len(logs):
                raw_count_mismatch += 1
                raise ValueError(f"manifest row {row_no} log_count does not match raw")
            for log in logs:
                if not isinstance(log, dict):
                    malformed_logs += 1
                    continue
                if not _is_transfer(log):
                    if isinstance(log.get("topics"), list) and len(log["topics"]) == 4 and str(log["topics"][0]).lower() == TRANSFER_TOPIC:
                        erc721_shape_count += 1
                    else:
                        malformed_logs += 1
                    continue
                try:
                    block = _hex_int(log.get("blockNumber"), "log.blockNumber")
                    index = _hex_int(log.get("logIndex"), "log.logIndex")
                    block_hash = str(log.get("blockHash", "")).lower()
                    if block < lo or block > hi or not block_hash.startswith("0x") or len(block_hash) != 66:
                        raise ValueError("log block/hash outside valid shape")
                    key = (block_hash, index)
                    if key in dedupe:
                        duplicate_logs += 1
                        continue
                    dedupe.add(key)
                    valid_logs.append({
                        "token": str(log["address"]).lower(),
                        "src": _address_topic(log["topics"][1]),
                        "dst": _address_topic(log["topics"][2]),
                        "amount": int(log["data"], 16),
                        "block": block,
                        "tx": str(log.get("transactionHash", "")).lower(),
                    })
                except (KeyError, ValueError, TypeError) as exc:
                    malformed_logs += 1
                    issues.append(f"manifest row {row_no} malformed transfer log: {exc}")
            successful_ranges.append((lo, hi))
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            bad_rows += 1
            issues.append(str(exc))

    merged, overlaps = _merge_ranges(successful_ranges)
    gaps = _gaps(start, end, merged)
    covered = sum(max(0, min(b, end) - max(a, start) + 1) for a, b in merged)
    expected = end - start + 1
    coverage_fraction = Decimal(covered) / Decimal(expected)
    header_check = _verify_header_evidence(chain_dir, window)
    if not header_check["ok"]:
        issues.extend(f"header evidence: {item}" for item in header_check["issues"])
    full_window_complete = covered == expected and not gaps and bad_rows == 0 and not overlaps
    full_window_ready = full_window_complete and header_check["ok"]

    # Aggregate both signed legs exactly. Mint/burn zero-address legs are not
    # ranked as entities, but the real recipient/sender leg remains represented.
    per_asset: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    mint_raw: Dict[str, int] = defaultdict(int)
    burn_raw: Dict[str, int] = defaultdict(int)
    asset_transfer_counts: Dict[str, int] = defaultdict(int)
    for log in valid_logs:
        token, src, dst, amount = log["token"], log["src"], log["dst"], log["amount"]
        asset_transfer_counts[token] += 1
        if src == ZERO_ADDRESS:
            mint_raw[token] += amount
        elif src != DEAD_ADDRESS:
            item = per_asset[token].setdefault(src, {"net": 0, "gross_in": 0, "gross_out": 0, "tx_count": 0})
            item["net"] -= amount
            item["gross_out"] += amount
            item["tx_count"] += 1
        if dst == ZERO_ADDRESS:
            burn_raw[token] += amount
        elif dst != DEAD_ADDRESS:
            item = per_asset[token].setdefault(dst, {"net": 0, "gross_in": 0, "gross_out": 0, "tx_count": 0})
            item["net"] += amount
            item["gross_in"] += amount
            item["tx_count"] += 1

    token_reports: List[Dict[str, Any]] = []
    usd_net: Dict[str, Decimal] = defaultdict(Decimal)
    usd_price_complete = True
    missing_price_events = 0
    missing_decimals_tokens = set()
    token_info_out: Dict[str, Dict[str, Any]] = {}
    for token in sorted(asset_transfer_counts):
        meta = metadata.get(token, {})
        decimals: Optional[int] = None
        if isinstance(meta, dict) and meta.get("verified") is True and meta.get("source"):
            try:
                candidate = int(meta["decimals"])
                if not isinstance(meta.get("decimals"), bool) and 0 <= candidate <= 255:
                    decimals = candidate
            except (KeyError, ValueError, TypeError):
                pass
        if decimals is None:
            missing_decimals_tokens.add(token)
        token_info_out[token] = {
            "symbol": meta.get("symbol") if decimals is not None else None,
            "decimals": decimals,
            "metadata_status": "VERIFIED" if decimals is not None else "UNKNOWN",
            "metadata_source": meta.get("source") if decimals is not None else None,
        }
        entries = []
        for address, values in per_asset[token].items():
            row = {
                "address": address,
                "net_inbound_raw": str(values["net"]),
                "gross_inbound_raw": str(values["gross_in"]),
                "gross_outbound_raw": str(values["gross_out"]),
                "net_inbound_units": _format_units(values["net"], decimals),
                "transfer_leg_count": values["tx_count"],
            }
            entries.append(row)
        entries.sort(key=lambda row: (-int(row["net_inbound_raw"]), row["address"]))
        positive = [row for row in entries if int(row["net_inbound_raw"]) > 0]
        token_reports.append({
            "token_address": token,
            **token_info_out[token],
            "transfer_count": asset_transfer_counts[token],
            "mint_raw": str(mint_raw[token]),
            "burn_raw": str(burn_raw[token]),
            "observed_positive_net_entities": positive[:20],
            "ranking_label": "FULL_WINDOW_PER_TOKEN_TOP20" if full_window_ready else "PARTIAL_SAMPLE_PER_TOKEN_OBSERVATIONS_NOT_GLOBAL_TOP20",
        })

    with localcontext() as ctx:
        ctx.prec = 100
        for log in valid_logs:
            token = log["token"]
            decimals = token_info_out[token]["decimals"]
            price = _price_at(token, log["block"], price_map)
            if decimals is None or price is None:
                missing_price_events += 1
                usd_price_complete = False
                continue
            amount_usd = (Decimal(log["amount"]) / (Decimal(10) ** decimals)) * price
            if log["src"] not in (ZERO_ADDRESS, DEAD_ADDRESS):
                usd_net[log["src"]] -= amount_usd
            if log["dst"] not in (ZERO_ADDRESS, DEAD_ADDRESS):
                usd_net[log["dst"]] += amount_usd
    cross_token = []
    if usd_price_complete and valid_logs and full_window_ready:
        for address, value in usd_net.items():
            if value > 0:
                cross_token.append({"address": address, "usd_net_inbound": format(value, "f")})
        cross_token.sort(key=lambda row: (-Decimal(row["usd_net_inbound"]), row["address"]))
        cross_token = cross_token[:20]
    price_status = "VERIFIED_COMPLETE" if usd_price_complete and valid_logs and full_window_ready else "UNKNOWN"
    if usd_price_complete and valid_logs and not full_window_ready:
        price_status = "UNKNOWN_PARTIAL_WINDOW"
    if not valid_logs:
        price_status = "UNKNOWN_NO_VALID_TRANSFER_LOGS"

    return {
        "chain": chain_dir.name,
        "chain_id": chain_id,
        "network_identity": "UNKNOWN: chain identity/mainnet status not asserted by chainId alone",
        "frozen_window": window,
        "coverage": {
            "status": "READY" if full_window_ready else "NOT_READY",
            "full_window_complete": full_window_complete,
            "covered_blocks": covered,
            "expected_blocks": expected,
            "coverage_fraction": format(coverage_fraction, ".12f"),
            "gap_ranges": [[a, b] for a, b in gaps],
            "overlap_ranges": [[a, b] for a, b in overlaps],
            "header_evidence": header_check,
        },
        "raw_validation": {
            "manifest_rows": len(manifest_rows),
            "successful_manifest_rows": len(successful_ranges),
            "invalid_manifest_rows": bad_rows,
            "manifest_raw_log_count_mismatches": raw_count_mismatch,
            "raw_response_errors": response_errors,
            "raw_logs_seen": seen_log_total,
            "valid_standard_transfer_logs_after_dedup": len(valid_logs),
            "duplicate_logs_removed": duplicate_logs,
            "malformed_or_nonstandard_logs_excluded": malformed_logs,
            "erc721_transfer_shape_excluded": erc721_shape_count,
            "erc20_identity_note": "3-topic Transfer shape does not prove compliant ERC-20 identity",
            "raw_files": raw_evidence,
        },
        "token_metadata": token_info_out,
        "per_token_flow_observations": token_reports,
        "cross_token_usd_ranking": {
            "status": price_status,
            "missing_or_unverified_price_events": missing_price_events,
            "top20": cross_token if price_status == "VERIFIED_COMPLETE" else None,
            "policy": "No cross-token raw uint ranking; USD top20 requires verified decimals and a unique verified price interval for every transfer log.",
        },
        "mechanism_classification": "UNKNOWN_PENDING_CONTRACT_AND_EVENT_EVIDENCE",
        "profitability": "UNKNOWN: transfer flow is not PnL; gas, entry costs, internal accounting, and non-Transfer balance changes are not inferred",
        "issues": issues,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Offline G-009 raw/manifest flow analyzer; no RPC calls")
    parser.add_argument("--data-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g009"))
    parser.add_argument("--chain", action="append", help="chain directory name; repeatable, defaults to all directories with window.json")
    parser.add_argument("--metadata", type=Path, help="verified token metadata JSON; see --schema")
    parser.add_argument("--prices", type=Path, help="verified USD block-range prices JSON; see --schema")
    parser.add_argument("--output", type=Path, required=True, help="output JSON path outside the repository")
    parser.add_argument("--schema", action="store_true", help="print optional metadata/price input schema")
    args = parser.parse_args(argv)
    if args.schema:
        print(json.dumps({
            "metadata": {"tokens": {"0xtoken": {"decimals": 6, "symbol": "USDC", "source": "evidence URI or file reference", "verified": True}}},
            "prices": {"tokens": {"0xtoken": {"prices": [{"from_block": 1, "to_block": 100, "usd_price": "1.0", "source": "evidence URI or file reference", "verified": True}]}}},
        }, indent=2))
        return 0
    metadata = _read_metadata(args.metadata)
    prices = _read_prices(args.prices)
    names = args.chain or sorted(p.name for p in args.data_dir.iterdir() if p.is_dir() and (p / "window.json").is_file())
    results = [analyze_chain(args.data_dir / name, metadata, prices) for name in names]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        json.dump({"generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "chains": results}, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps({"output": str(args.output), "chains": [{"chain": r["chain"], "coverage_status": r["coverage"]["status"], "full_window_complete": r["coverage"]["full_window_complete"], "coverage_fraction": r["coverage"]["coverage_fraction"], "transfers": r["raw_validation"]["valid_standard_transfer_logs_after_dedup"], "usd_status": r["cross_token_usd_ranking"]["status"]} for r in results]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
