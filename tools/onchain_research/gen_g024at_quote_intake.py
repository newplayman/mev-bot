#!/usr/bin/env python3
"""Offline index of raw quote-like cells. It never fetches or verifies quotes."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import pathlib
import re
from datetime import datetime

UNKNOWN = "UNKNOWN"
PRIMARY_OUTPUTS = ("quote_cells.json", "quote_cells.csv", "candidate_pairs.json")
QUOTE_KEYS = {
    "price", "price_usd", "quote", "quote_price", "bid", "ask",
    "amount_out", "amountin", "amountout", "mid", "mid_price", "token_price",
}
SOURCE_FIELDS = ("source", "venue", "provider", "exchange", "kind", "quote_type")


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def pointer(parts):
    """Encode RFC 6901 tokens; the JSON root is the empty string."""
    if not parts:
        return ""
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def resolve_pointer(document, ptr):
    if ptr == "":
        return document
    if not ptr.startswith("/"):
        return UNKNOWN
    current = document
    try:
        for token in ptr[1:].split("/"):
            if re.search(r"~(?![01])", token):
                return UNKNOWN
            token = token.replace("~1", "/").replace("~0", "~")
            if isinstance(current, list):
                if not token.isdigit() or (len(token) > 1 and token[0] == "0"):
                    return UNKNOWN
                current = current[int(token)]
            elif isinstance(current, dict):
                current = current[token]
            else:
                return UNKNOWN
        return current
    except (KeyError, IndexError, TypeError, ValueError):
        return UNKNOWN


def walk(document, parts=()):
    yield parts, document
    if isinstance(document, dict):
        for key, value in document.items():
            yield from walk(value, parts + (key,))
    elif isinstance(document, list):
        for index, value in enumerate(document):
            yield from walk(value, parts + (index,))


def load_cells(path: pathlib.Path):
    raw = path.read_bytes()
    if not raw.strip():
        return [], "missing_or_empty_body"
    try:
        if path.suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="strict"), newline=""))
            headers = reader.fieldnames or []
            cells = []
            # Data rows are 1-based after the header; header row is explicitly 1.
            for row_number, row in enumerate(reader, start=2):
                cells.append((None, row, {
                    "locator_type": "csv_row_columns",
                    "row_number": row_number,
                    "row_numbering": "1-based; header is row 1",
                    "header_row": 1,
                    "columns": {key: {"header": key, "value": value} for key, value in row.items()},
                }))
            return cells, None
        document = json.loads(raw)
        return [(parts, cell, {"locator_type": "json_pointer", "json_pointer": pointer(parts)})
                for parts, cell in walk(document)], None
    except Exception as exc:
        return [], "parse_error:" + type(exc).__name__


def first(mapping, names):
    lower = {str(key).lower(): value for key, value in mapping.items()}
    for name in names:
        value = lower.get(name.lower())
        if value not in (None, ""):
            return value
    return UNKNOWN


def is_quote_like(cell):
    return isinstance(cell, dict) and bool({str(key).lower() for key in cell} & QUOTE_KEYS)


def source_marker_class(source):
    marker = str(source).lower()
    if any(word in marker for word in ("cex", "coingecko", "coinmarketcap", "price site", "reference")):
        return "reference_or_cex_marker"
    if any(word in marker for word in ("dex", "pool", "onchain", "quoter", "router")):
        return "dex_pool_onchain_marker_only"
    return "unknown_or_unclassified_source"


def timestamp_observation(value):
    """Only offset-qualified ISO text is parsed; naive ISO and numeric units stay unknown."""
    if value in (None, "", UNKNOWN):
        return None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.timestamp()
    except (ValueError, OverflowError):
        return None


def _quote_evidence(cell):
    endpoint = first(cell, ("quote_endpoint", "endpoint", "url"))
    intent = first(cell, ("request_intent", "intent", "operation"))
    direction = first(cell, ("quote_direction", "direction", "side"))
    amount_in = first(cell, ("amount_in", "amountin", "input_amount"))
    amount_out = first(cell, ("amount_out", "amountout", "output_amount"))
    input_asset = first(cell, ("input_asset_id", "input_token_address", "token_in_address"))
    output_asset = first(cell, ("output_asset_id", "output_token_address", "token_out_address"))
    input_currency = first(cell, ("input_currency", "currency_in"))
    output_currency = first(cell, ("output_currency", "currency_out"))
    requirements = {
        "endpoint": endpoint, "request_intent": intent, "quote_direction": direction,
        "amount_in": amount_in, "amount_out": amount_out,
        "input_asset_identity": input_asset, "output_asset_identity": output_asset,
        "input_currency": input_currency, "output_currency": output_currency,
    }
    return requirements, all(value != UNKNOWN for value in requirements.values())


def extract(root, expected_sha=None):
    root = pathlib.Path(root)
    records = []
    paths = sorted(path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in (".json", ".csv", ".raw"))
    for path in paths:
        digest = sha256(path)
        cells, error = load_cells(path)
        if expected_sha and path.name in expected_sha and digest.lower() != expected_sha[path.name].lower():
            error = "raw_sha_mismatch"
        if error:
            records.append({"raw_path": str(path), "raw_sha256": digest, "locator": {"locator_type": "unknown"},
                            "cell_type": "UNKNOWN", "status": error, "quote_eligible": False})
            continue
        for parts, cell, locator in cells:
            if not is_quote_like(cell):
                continue
            source = first(cell, SOURCE_FIELDS)
            marker_class = source_marker_class(source)
            chain_hint, address_hint = UNKNOWN, UNKNOWN
            if parts and isinstance(parts[-1], str) and ":" in parts[-1]:
                candidate_chain, candidate_address = parts[-1].split(":", 1)
                if candidate_address.startswith("0x"):
                    chain_hint, address_hint = candidate_chain, candidate_address
            evidence, evidence_complete = _quote_evidence(cell)
            actual = True if evidence_complete and marker_class == "dex_pool_onchain_marker_only" else UNKNOWN
            if marker_class == "reference_or_cex_marker":
                actual = False
                reason = "reference/CEX marker; no actual DEX quote asserted"
            elif actual == UNKNOWN:
                missing = [key for key, value in evidence.items() if value == UNKNOWN]
                reason = "DEX-like source is marker only; missing evidence: " + ", ".join(missing)
            else:
                reason = "required local fields present; endpoint/request authenticity and asset identity still need independent verification"
                actual = UNKNOWN
            row = {
                "raw_path": str(path), "raw_sha256": digest, "locator": locator,
                "cell_type": "quote_like_raw_cell", "status": "indexed",
                "original_cell": cell,
                "pair": first(cell, ("pair", "symbol", "token_pair", "market")),
                "token": first(cell, ("token", "asset", "base_token", "base", "token_address")) if first(cell, ("token", "asset", "base_token", "base", "token_address")) != UNKNOWN else address_hint,
                "chain": first(cell, ("chain", "chain_id", "network")) if first(cell, ("chain", "chain_id", "network")) != UNKNOWN else chain_hint,
                "source": source, "source_marker_class": marker_class,
                "price": first(cell, ("price", "price_usd", "quote_price", "mid", "mid_price", "token_price")),
                "currency_unit": first(cell, ("currency", "quote_currency", "unit", "denomination")),
                "side": first(cell, ("side", "action", "quote_direction")),
                "bid": first(cell, ("bid", "best_bid")), "ask": first(cell, ("ask", "best_ask")),
                "amount": first(cell, ("amount", "amount_in", "amount_out", "size")),
                "exchange_event_time": first(cell, ("exchange_event_timestamp", "exchange_event_time", "event_timestamp")),
                "source_timestamp": first(cell, ("timestamp", "time")),
                "source_time_unit": UNKNOWN, "source_time_semantics": UNKNOWN,
                "block_time": first(cell, ("block_timestamp", "block_time")),
                "collector_receive_time": first(cell, ("collector_receive_timestamp", "received_at", "collector_recv")),
                "http_request_utc": first(cell, ("http_request_utc", "request_utc", "request_started_at")),
                "actual_quote_evidence": evidence,
                "actual_dex_quote": actual,
                "crosschain_identity": UNKNOWN,
                "fx_verified": False, "usd_conversion": UNKNOWN,
                "candidate_reason": reason,
            }
            records.append(row)

    pairs = []
    # These are diagnostic leads only; string equality never proves asset identity.
    candidates = [record for record in records if record.get("status") == "indexed"
                  and record.get("source_marker_class") == "dex_pool_onchain_marker_only"
                  and record.get("chain") != UNKNOWN]
    for index, left in enumerate(candidates):
        for right in candidates[index + 1:]:
            if str(left["chain"]).lower() == str(right["chain"]).lower():
                continue
            a = left.get("token", UNKNOWN)
            b = right.get("token", UNKNOWN)
            if a == UNKNOWN or b == UNKNOWN or str(a).lower() != str(b).lower():
                # Symbol/pair matches are also diagnostic candidates, never identity proof.
                a = left.get("pair", UNKNOWN)
                b = right.get("pair", UNKNOWN)
                if a == UNKNOWN or b == UNKNOWN or str(a).lower() != str(b).lower():
                    continue
            lt = left.get("block_time", UNKNOWN)
            rt = right.get("block_time", UNKNOWN)
            left_epoch, right_epoch = timestamp_observation(lt), timestamp_observation(rt)
            delta = abs(left_epoch - right_epoch) if left_epoch is not None and right_epoch is not None else UNKNOWN
            timestamp_equal = lt == rt if lt != UNKNOWN and rt != UNKNOWN else UNKNOWN
            timestamp_differs = delta != UNKNOWN and delta > 0
            pairs.append({
                "left_locator": left["locator"], "right_locator": right["locator"],
                "left_raw_path": left["raw_path"], "right_raw_path": right["raw_path"],
                "left_raw_sha256": left["raw_sha256"], "right_raw_sha256": right["raw_sha256"],
                "left_chain": left["chain"], "right_chain": right["chain"],
                "candidate_asset_label": a, "crosschain_identity": UNKNOWN,
                "actual_quote_pair": UNKNOWN,
                "left_event_time": left.get("exchange_event_time", UNKNOWN),
                "right_event_time": right.get("exchange_event_time", UNKNOWN),
                "left_block_time": lt, "right_block_time": rt,
                "left_receive_time": left.get("collector_receive_time", UNKNOWN),
                "right_receive_time": right.get("collector_receive_time", UNKNOWN),
                "left_http_request_utc": left.get("http_request_utc", UNKNOWN),
                "right_http_request_utc": right.get("http_request_utc", UNKNOWN),
                "timestamp_equal_observation": timestamp_equal,
                "block_time_delta_seconds": delta,
                "same_snapshot": False if timestamp_differs else UNKNOWN,
                "asynchronous": UNKNOWN,
                "temporal_eligibility": "false" if timestamp_differs else "UNKNOWN",
                "reason": "candidate labels and timestamp equality do not bind requests, blocks, clocks, or cross-chain asset identity",
                "net_spread_reachability": UNKNOWN, "fee_units_consistent": UNKNOWN,
                "bridge_or_fill_verified": False,
            })
    return records, pairs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--expected-sha-json")
    args = parser.parse_args()
    root, out = pathlib.Path(args.input), pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    expected = json.loads(pathlib.Path(args.expected_sha_json).read_text()) if args.expected_sha_json else None
    rows, pairs = extract(root, expected)
    (out / "quote_cells.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    (out / "candidate_pairs.json").write_text(json.dumps(pairs, indent=2, ensure_ascii=False) + "\n")
    with (out / "quote_cells.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = sorted({key for row in rows for key in row})
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    manifest = {
        "inputs": [{"path": str(path), "sha256": sha256(path)} for path in sorted(root.rglob("*"))
                   if path.is_file() and path.suffix.lower() in (".json", ".csv", ".raw")],
        "outputs": {name: sha256(out / name) for name in PRIMARY_OUTPUTS},
    }
    (out / "sha256_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({
        "input": str(root), "cell_records": len(rows), "candidate_pairs": len(pairs),
        "actual_dex_true": sum(row.get("actual_dex_quote") is True for row in rows),
        "actual_dex_unknown": sum(row.get("actual_dex_quote") == UNKNOWN for row in rows),
        "output_sha256": {**manifest["outputs"], "sha256_manifest.json": sha256(out / "sha256_manifest.json")},
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
