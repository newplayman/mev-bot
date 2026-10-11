#!/usr/bin/env python3
"""Derive the NE HIP-4 result from preserved raw responses; never fetch or infer missing markets."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

try:
    from tools.onchain_research.ne_hip4_volume import classify_window
except ModuleNotFoundError:
    from ne_hip4_volume import classify_window


def parse_description(description: str) -> dict[str, str]:
    return dict(part.split(":", 1) for part in description.split("|") if ":" in part)


def derive(data_dir: Path) -> dict:
    config = json.loads((data_dir / "CONFIG.json").read_text())
    end = datetime.fromisoformat(config["snapshot_end_utc"].replace("Z", "+00:00"))
    start_all = end - timedelta(days=28)
    meta_path = data_dir / "outcomeMeta.response"
    meta_bytes = meta_path.read_bytes()
    meta = json.loads(meta_bytes)
    req_path = data_dir / "outcomeMeta.request.json"
    request_record = json.loads(req_path.read_text())
    actual_sha = hashlib.sha256(meta_bytes).hexdigest()
    if actual_sha != request_record.get("response_sha256"):
        raise ValueError("outcomeMeta response SHA does not match request record")
    final_raw = sorted(data_dir.glob("*.response"))
    final_bytes = sum(p.stat().st_size for p in final_raw)
    statuses = [json.loads(p.with_name(p.name.removesuffix(".response") + ".request.json").read_text()).get("status")
                for p in final_raw if p.with_name(p.name.removesuffix(".response") + ".request.json").exists()]

    btc_daily = []
    for item in meta.get("outcomes", []):
        fields = parse_description(item.get("description", ""))
        if fields.get("class") == "priceBinary" and fields.get("underlying") == "BTC" and fields.get("period") == "1d":
            expiry_text = fields.get("expiry", "")
            try:
                expiry = datetime.strptime(expiry_text, "%Y%m%d-%H%M").replace(tzinfo=timezone.utc)
            except ValueError:
                expiry = None
            btc_daily.append({"outcome_id": item.get("outcome"), "expiry_utc": expiry.isoformat().replace("+00:00", "Z") if expiry else None,
                              "description": item.get("description"), "side_names": [s.get("name") for s in item.get("sideSpecs", [])],
                              "quote_token": item.get("quoteToken")})

    windows = []
    for index in range(4):
        w_start = start_all + timedelta(days=7 * index)
        w_end = w_start + timedelta(days=7)
        overlaps = []
        for market in btc_daily:
            if market["expiry_utc"]:
                expiry = datetime.fromisoformat(market["expiry_utc"].replace("Z", "+00:00"))
                m_start = expiry - timedelta(days=1)
                if m_start < w_end and expiry > w_start:
                    overlaps.append(market["outcome_id"])
        # Active metadata does not enumerate expired recurring outcomes; no complete archive proof is available.
        windows.append({"start_utc": w_start.isoformat().replace("+00:00", "Z"),
                        "end_utc": w_end.isoformat().replace("+00:00", "Z"),
                        "known_overlapping_market_ids_from_snapshot": overlaps,
                        "daily_id_coverage": "INCOMPLETE" if len(overlaps) < 7 else "UNVERIFIED",
                        "archive_completeness_proven": False,
                        "observed_market_volume_quote": None,
                        "quote_to_usd": "UNKNOWN",
                        "weekly_volume_usd": None,
                        "lower_bound_usd": None,
                        "conservative_upper_bound_usd": None,
                        "decision_code": classify_window(False, None),
                        "reason_codes": ["EXPIRED_DAILY_OUTCOME_ID_ARCHIVE_NOT_EXPOSED_BY_OBSERVED_SCHEMA",
                                         "USDC_USD_CONVERSION_NOT_QUERIED"]})
    return {
        "task": "NE HIP-4 BTC daily binary four rolling 7d windows",
        "snapshot_end_utc": config["snapshot_end_utc"],
        "source_commit": "fcc837ac2c17912cb4fccd8a945264adc12aa7bd",
        "derivation": "offline from preserved raw; no market IDs, prices, or volumes synthesized",
        "raw_data_dir": str(data_dir),
        "collection": {"final_preserved_response_count": len(final_raw), "final_preserved_total_bytes": final_bytes,
                       "final_preserved_max_response_bytes": max((p.stat().st_size for p in final_raw), default=0),
                       "final_preserved_statuses": statuses, "configured_request_cap": config.get("request_cap"),
                       "configured_max_response_bytes": config.get("max_response_bytes"), "configured_attempt_cap": config.get("attempt_cap"),
                       "earlier_probe_raw_gap": "3 earlier response bodies are not in this data_dir; no independent SHA/fields available"},
        "raw_evidence": [{"stem": "outcomeMeta", "request": request_record.get("payload"), "status": request_record.get("status"),
                          "request_utc": request_record.get("request_utc"), "response_utc": request_record.get("response_utc"),
                          "response_bytes": len(meta_bytes), "sha256": actual_sha,
                          "outcome_count": len(meta.get("outcomes", [])), "question_count": len(meta.get("questions", [])),
                          "response_fields": sorted(meta.keys()),
                          "outcome_fields": sorted(meta.get("outcomes", [{}])[0].keys()) if meta.get("outcomes") else [],
                          "question_fields": sorted(meta.get("questions", [{}])[0].keys()) if meta.get("questions") else []},
                         *[{"stem": name, "request": json.loads((data_dir / f"{name}.request.json").read_text()).get("payload"),
                            "status": json.loads((data_dir / f"{name}.request.json").read_text()).get("status"),
                            "request_utc": json.loads((data_dir / f"{name}.request.json").read_text()).get("request_utc"),
                            "response_utc": json.loads((data_dir / f"{name}.request.json").read_text()).get("response_utc"),
                            "response_bytes": (data_dir / f"{name}.response").stat().st_size,
                            "sha256": hashlib.sha256((data_dir / f"{name}.response").read_bytes()).hexdigest(),
                            "response_fields": sorted(json.loads((data_dir / f"{name}.response").read_bytes()).keys()) if isinstance(json.loads((data_dir / f"{name}.response").read_bytes()), dict) else type(json.loads((data_dir / f"{name}.response").read_bytes())).__name__}
                           for name in ("spotMeta", "metaAndAssetCtxs") if (data_dir / f"{name}.response").exists()],
                         *[{"stem": p.name.removesuffix(".response"), "request": json.loads(p.with_name(p.name.removesuffix(".response") + ".request.json").read_text()).get("payload"),
                            "status": json.loads(p.with_name(p.name.removesuffix(".response") + ".request.json").read_text()).get("status"),
                            "request_utc": json.loads(p.with_name(p.name.removesuffix(".response") + ".request.json").read_text()).get("request_utc"),
                            "response_utc": json.loads(p.with_name(p.name.removesuffix(".response") + ".request.json").read_text()).get("response_utc"),
                            "response_bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                            "response_shape": type(json.loads(p.read_bytes())).__name__,
                            "response_fields": sorted(json.loads(p.read_bytes())[0].keys()) if isinstance(json.loads(p.read_bytes()), list) and json.loads(p.read_bytes()) else []}
                           for p in sorted(data_dir.glob("candle_*.response"))],
                         {"stem": "official_schema_review", "kind": "documented-interface-evidence", "status": "N/A", "url": "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint", "fields": ["candleSnapshot supports coin/interval/startTime/endTime and 5000 most-recent candle cap", "no outcome-history or settled-outcome enumeration endpoint documented"]},
                         {"stem": "official_outcome_schema_review", "kind": "documented-interface-evidence", "status": "N/A", "url": "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids", "fields": ["outcome IDs are read from outcomeMeta"]}],
        "identity": {"current_mainnet_metadata_observed": True, "outcome_count": len(meta.get("outcomes", [])),
                     "question_count": len(meta.get("questions", [])), "btc_daily_current_count": len(btc_daily),
                     "btc_daily_current_markets": btc_daily, "settled_named_outcomes_field_present": bool(meta.get("questions") and "settledNamedOutcomes" in meta["questions"][0]),
                     "expired_daily_market_archive": "NOT_EXPOSED_IN_DOCUMENTED_INFO_SCHEMA; COMPLETENESS_UNPROVEN"},
        "windows": windows,
        "decision_variables": {"threshold_usd": "3000000", "complete_week_below_threshold": "ABANDON",
                                "complete_week_at_or_above_threshold": "CANDIDATE",
                                "incomplete_week_lower_bound_at_or_above_threshold": "CANDIDATE_PARTIAL",
                                "incomplete_week_below_or_unknown": "UNKNOWN_OR_PARTIAL_INSUFFICIENT"},
        "overall_decision_code": "UNKNOWN" if all(w["decision_code"] == "UNKNOWN" for w in windows) else "MIXED",
        "scope_coverage": ["live mainnet outcomeMeta response and field inventory", "current BTC daily binary market identity and expiry", "spot/perp metadata raw for asset-family discrimination", "two binary-side 1d candle raw responses retained but not used as weekly volume", "four rolling windows computed from frozen end", "maker/taker fill dedup logic unit-tested", "threshold and missing-coverage logic unit-tested"],
        "not_covered": ["historical BTC daily market IDs for settled outcomes", "complete daily pages/cursors or trade pagination", "complete weekly quote volume", "independent USDC/USD price", "complete weekly USD upper bound"],
        "interpretation": {"negative_result_acceptable": True, "not_a_zero_volume_finding": True,
                           "volume_not_computed_because": "expired daily market ID coverage is incomplete and quote-to-USD conversion is unknown"}
    }


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: derive_ne_hip4_result.py DATA_DIR OUTPUT_JSON", file=sys.stderr)
        return 2
    result = derive(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"output": sys.argv[2], "windows": result["windows"], "overall_decision_code": result["overall_decision_code"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
