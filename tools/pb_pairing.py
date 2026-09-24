#!/usr/bin/env python3
"""
Shared pairing and funding rate join logic for P-B Collector and Analyzer.
Project: RH_NONATOMIC_RADAR
Mode: READONLY_RESEARCH (Pure deterministic functions, zero network I/O)
"""

import datetime
import json
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger("pb_pairing")

PRIMARY_SYMBOLS = [
    "AAPL",
    "AMZN",
    "BABA",
    "COIN",
    "GOOGL",
    "HOOD",
    "META",
    "MSFT",
    "MSTR",
    "NVDA",
    "PLTR",
    "TSLA",
]


def parse_price(val: Any) -> Optional[float]:
    """
    Parse mark/oracle/bid/ask price strictly.
    Missing, None, empty, NaN, or <= 0 values MUST remain None (never `or 0.0`).
    """
    if val is None or val == "" or val == "None" or isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f) or f <= 0.0:
            return None
        return f
    except (ValueError, TypeError):
        return None


def parse_optional_float(val: Any) -> Optional[float]:
    """
    Parse optional numeric value (such as funding rate, which can be negative, zero, or positive).
    Missing, None, empty, or NaN values return None.
    """
    if val is None or val == "" or val == "None" or isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (ValueError, TypeError):
        return None


def join_lighter_funding(li_item: dict, funding_rates_raw: Any) -> Tuple[Optional[float], Optional[dict], str]:
    """
    Join captured Lighter funding rates response with order book market by market_id and symbol.
    NOTE: base_interest_rate in order_book_details is NOT funding rate (audit F4); never fallback to base_interest_rate.
    If market_id is missing, unconditionally returns (None, None, "UNKNOWN_MISSING_MARKET_ID").
    Only matches records where exchange == "lighter" (or when exchange tag is absent).
    """
    if isinstance(funding_rates_raw, dict):
        records = funding_rates_raw.get("funding_rates", [])
    elif isinstance(funding_rates_raw, list):
        records = funding_rates_raw
    else:
        records = []

    mid = li_item.get("market_id")
    sym = li_item.get("symbol")

    if mid is None:
        return None, None, "UNKNOWN_MISSING_MARKET_ID"

    if not records:
        return None, None, "UNKNOWN_MISSING_FUNDING"

    matching = []
    for r in records:
        if not isinstance(r, dict):
            continue
        r_mid = r.get("market_id")
        r_sym = r.get("symbol")
        r_exch = r.get("exchange")
        # Only consider Lighter venue's own funding rates if exchange is tagged
        if r_exch is not None and r_exch != "lighter":
            continue
        if r_mid == mid and r_sym == sym:
            matching.append(r)
        elif r_sym == sym and r_mid != mid:
            logger.warning(f"Same symbol different contract rejected for {sym}: orderbook mid={mid}, funding mid={r_mid}")

    if matching:
        rate = parse_optional_float(matching[0].get("rate"))
        if rate is not None:
            return rate, matching[0], "JOINED_OK"
        return None, matching[0], "UNKNOWN_NULL_RATE"

    return None, None, "UNKNOWN_NO_MATCH"


def build_matched_pairs_from_payloads(
    hl_raw: Any,
    li_raw: Any,
    hl_timestamp: str,
    li_timestamp: str,
    hl_source: str = "hyperliquid",
    li_source: str = "lighter",
    symbols: Optional[List[str]] = None,
    yahoo_quotes: Optional[Dict[str, dict]] = None,
) -> List[Dict[str, Any]]:
    """
    Build matched symbol pairs from a Hyperliquid raw payload and a Lighter raw payload.
    Preserves None for any missing prices/rates/spreads and separates mark spread from executable bid/ask spread.
    """
    target_symbols = symbols if symbols is not None else PRIMARY_SYMBOLS
    yahoo_map = yahoo_quotes or {}
    matched_pairs: List[Dict[str, Any]] = []

    if not isinstance(hl_raw, list) or len(hl_raw) < 2 or not isinstance(li_raw, dict):
        return matched_pairs

    hl_meta = hl_raw[0] if isinstance(hl_raw[0], dict) else {}
    hl_universe = hl_meta.get("universe", [])
    hl_ctxs = hl_raw[1] if isinstance(hl_raw[1], list) else []

    hl_map: Dict[str, Dict[str, Any]] = {}
    for u, c in zip(hl_universe, hl_ctxs):
        if not isinstance(u, dict) or not isinstance(c, dict):
            continue
        name = u.get("name", "")
        sym = name.split(":", 1)[1] if ":" in name else name
        if sym:
            hl_map[sym] = {"u": u, "c": c}

    li_books = li_raw.get("order_book", {}).get("order_book_details", [])
    li_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(li_books, list):
        for b in li_books:
            if isinstance(b, dict) and b.get("status") == "active" and b.get("symbol"):
                li_map[b["symbol"]] = b

    li_funding_data = li_raw.get("funding_rates", {})

    for s in target_symbols:
        if s in hl_map and s in li_map:
            hl_item = hl_map[s]
            li_item = li_map[s]

            # Hyperliquid prices & funding (strictly None when missing or <= 0)
            hl_mark = parse_price(hl_item["c"].get("markPx"))
            hl_oracle = parse_price(hl_item["c"].get("oraclePx"))
            hl_funding = parse_optional_float(hl_item["c"].get("funding"))

            # Executable bid/ask on Hyperliquid (from impactPxs)
            impact_pxs = hl_item["c"].get("impactPxs", [])
            hl_bid = parse_price(impact_pxs[0]) if (isinstance(impact_pxs, list) and len(impact_pxs) >= 1) else None
            hl_ask = parse_price(impact_pxs[1]) if (isinstance(impact_pxs, list) and len(impact_pxs) >= 2) else None

            # Lighter prices & funding join (strictly None when missing or <= 0)
            li_mark = parse_price(li_item.get("mark_price"))
            li_oracle = parse_price(li_item.get("index_price"))
            li_bid = parse_price(li_item.get("bid_price"))
            li_ask = parse_price(li_item.get("ask_price"))

            # Join captured funding response by market_id & symbol (never base_interest_rate)
            li_funding, _fr_record, join_status = join_lighter_funding(li_item, li_funding_data)

            # Basis = mark - index (None if either mark or oracle is missing)
            hl_basis = (hl_mark - hl_oracle) if (hl_mark is not None and hl_oracle is not None) else None
            li_basis = (li_mark - li_oracle) if (li_mark is not None and li_oracle is not None) else None

            # Funding spread (None if either funding rate is missing)
            funding_spread = (hl_funding - li_funding) if (hl_funding is not None and li_funding is not None) else None

            # Mark price spread vs executable bid/ask spreads (strictly separated fields, None if input missing)
            mark_spread = (hl_mark - li_mark) if (hl_mark is not None and li_mark is not None) else None
            hl_bid_ask_spread = (hl_ask - hl_bid) if (hl_ask is not None and hl_bid is not None) else None
            exec_bid_ask_spread = (hl_bid - li_ask) if (hl_bid is not None and li_ask is not None) else None

            matched_pairs.append({
                "symbol": s,
                "hl_source": hl_source,
                "hl_timestamp": hl_timestamp,
                "hl_mark": hl_mark,
                "hl_index": hl_oracle,
                "hl_bid": hl_bid,
                "hl_ask": hl_ask,
                "hl_funding": hl_funding,
                "hl_basis": hl_basis,
                "hl_funding_interval": "UNKNOWN",
                "hl_funding_mode": "UNKNOWN",
                "li_source": li_source,
                "li_timestamp": li_timestamp,
                "li_market_id": li_item.get("market_id"),
                "li_mark": li_mark,
                "li_index": li_oracle,
                "li_bid": li_bid,
                "li_ask": li_ask,
                "li_funding": li_funding,
                "li_basis": li_basis,
                "li_funding_interval": "UNKNOWN",
                "li_funding_mode": "UNKNOWN",
                "funding_spread": funding_spread,
                "funding_comparison_status": "VALID" if funding_spread is not None else "UNKNOWN",
                "funding_join_status": join_status,
                "mark_spread": mark_spread,
                "hl_bid_ask_spread": hl_bid_ask_spread,
                "exec_bid_ask_spread": exec_bid_ask_spread,
                "yahoo_ref_px": yahoo_map.get(s, {}).get("regularMarketPrice"),
            })

    return matched_pairs


def _parse_iso_dt(ts_str: str) -> Optional[datetime.datetime]:
    if not ts_str:
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


class RebuildResult(list):
    """
    List of rebuilt snapshots that also exposes summary statistics as attributes and dict keys.
    Compatible with callers expecting either a list of snapshots or a summary dict.
    """

    def __init__(self, snapshots: List[Dict[str, Any]], stats: Dict[str, Any]):
        super().__init__(snapshots)
        self.snapshots = snapshots
        self.stats = stats
        self.paired_count: int = stats.get("paired_count", len(snapshots))
        self.dropped_count: int = stats.get("dropped_count", 0)
        self.dropped_reasons: Dict[str, int] = stats.get("dropped_reasons", {})
        self.funding_join_status_distribution: Dict[str, int] = stats.get("funding_join_status_distribution", {})

    def __getitem__(self, item: Union[int, slice, str]) -> Any:
        if isinstance(item, str):
            if item == "snapshots":
                return self.snapshots
            return self.stats[item]
        return super().__getitem__(item)

    def __contains__(self, item: Any) -> bool:
        if isinstance(item, str):
            return item == "snapshots" or item in self.stats
        return super().__contains__(item)

    def get(self, key: str, default: Any = None) -> Any:
        if key == "snapshots":
            return self.snapshots
        return self.stats.get(key, default)

    def keys(self):
        return ["snapshots"] + list(self.stats.keys())

    def to_dict(self) -> Dict[str, Any]:
        out = dict(self.stats)
        out["snapshots"] = self.snapshots
        return out


def rebuild_pairs_from_raw(
    raw_dir: Union[Path, str],
    max_skew_seconds: float = 120.0,
    symbols: Optional[List[str]] = None,
) -> RebuildResult:
    """
    Offline rebuild matched snapshots from raw Hyperliquid and Lighter JSONL records.
    - Pairs Hyperliquid and Lighter snapshots by closest timestamp per collection cycle.
    - Discards and counts pairs with |t_hl - t_li| > max_skew_seconds (TIME_SKEW_EXCEEDED).
    - Never backfills quotes into earlier decision timestamps (snapshot decision time = max(t_hl, t_li)).
    - Preserves individual timestamp and source per venue.
    """
    raw_path = Path(raw_dir)
    hl_records: List[Dict[str, Any]] = []
    li_records: List[Dict[str, Any]] = []

    if raw_path.exists():
        jsonl_files = [raw_path] if raw_path.is_file() else sorted(raw_path.glob("**/*.jsonl"))
        for jf in jsonl_files:
            if "matched_snapshots" in jf.parts or jf.name == "gaps.jsonl":
                continue
            try:
                with open(jf, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        if not isinstance(rec, dict):
                            continue
                        src = rec.get("source")
                        if not src:
                            if "hyperliquid" in jf.parts:
                                src = "hyperliquid"
                            elif "lighter" in jf.parts:
                                src = "lighter"
                        ts_str = rec.get("timestamp")
                        dt = _parse_iso_dt(ts_str)
                        if dt is None or "data" not in rec:
                            continue
                        entry = {
                            "timestamp": ts_str,
                            "dt": dt,
                            "source": src,
                            "data": rec["data"],
                            "endpoint": rec.get("endpoint"),
                            "status_code": rec.get("status_code"),
                        }
                        if src == "hyperliquid":
                            hl_records.append(entry)
                        elif src == "lighter":
                            li_records.append(entry)
            except Exception as e:
                logger.error(f"Failed reading raw file {jf}: {e}")

    hl_records.sort(key=lambda x: x["dt"])
    li_records.sort(key=lambda x: x["dt"])

    i = 0
    j = 0
    n_hl = len(hl_records)
    n_li = len(li_records)

    snapshots: List[Dict[str, Any]] = []
    dropped_details: List[Dict[str, Any]] = []
    dropped_reasons: Dict[str, int] = {}
    join_status_dist: Dict[str, int] = {}
    total_symbol_pairs = 0

    def _record_drop(reason: str, detail: Dict[str, Any]):
        dropped_reasons[reason] = dropped_reasons.get(reason, 0) + 1
        dropped_details.append({"reason": reason, **detail})

    while i < n_hl and j < n_li:
        h_rec = hl_records[i]
        l_rec = li_records[j]
        t_h = h_rec["dt"]
        t_l = l_rec["dt"]
        dist_curr = abs((t_l - t_h).total_seconds())

        l_next_dist = (
            abs((li_records[j + 1]["dt"] - t_h).total_seconds())
            if (j + 1 < n_li)
            else float("inf")
        )
        h_next_dist = (
            abs((hl_records[i + 1]["dt"] - t_l).total_seconds())
            if (i + 1 < n_hl)
            else float("inf")
        )

        # If next record on one side is strictly closer to current counterpart, current record on that side is an unmatched orphan
        if l_next_dist < dist_curr and l_next_dist <= h_next_dist:
            _record_drop(
                "UNMATCHED_NO_COUNTERPART",
                {"source": "lighter", "timestamp": l_rec["timestamp"], "nearest_skew_seconds": dist_curr},
            )
            j += 1
            continue
        elif h_next_dist < dist_curr:
            _record_drop(
                "UNMATCHED_NO_COUNTERPART",
                {"source": "hyperliquid", "timestamp": h_rec["timestamp"], "nearest_skew_seconds": dist_curr},
            )
            i += 1
            continue

        # (h_rec, l_rec) are mutually closest cycle candidates
        if dist_curr > max_skew_seconds:
            _record_drop(
                "TIME_SKEW_EXCEEDED",
                {
                    "hl_timestamp": h_rec["timestamp"],
                    "li_timestamp": l_rec["timestamp"],
                    "skew_seconds": round(dist_curr, 6),
                    "max_skew_seconds": max_skew_seconds,
                },
            )
            i += 1
            j += 1
            continue

        # Valid cycle pair within max_skew_seconds
        # Decision timestamp is max(t_h, t_l) so later quote never backfills into an earlier decision moment
        decision_dt = max(t_h, t_l)
        decision_ts = decision_dt.isoformat()

        matched_pairs = build_matched_pairs_from_payloads(
            hl_raw=h_rec["data"],
            li_raw=l_rec["data"],
            hl_timestamp=h_rec["timestamp"],
            li_timestamp=l_rec["timestamp"],
            hl_source=h_rec["source"] or "hyperliquid",
            li_source=l_rec["source"] or "lighter",
            symbols=symbols,
        )

        for p in matched_pairs:
            p["skew_seconds"] = round(dist_curr, 6)
            st = p.get("funding_join_status", "UNKNOWN")
            join_status_dist[st] = join_status_dist.get(st, 0) + 1
            total_symbol_pairs += 1

        snapshots.append({
            "timestamp": decision_ts,
            "hl_timestamp": h_rec["timestamp"],
            "li_timestamp": l_rec["timestamp"],
            "skew_seconds": round(dist_curr, 6),
            "matched_pairs_count": len(matched_pairs),
            "matched_pairs": matched_pairs,
        })
        i += 1
        j += 1

    while i < n_hl:
        _record_drop(
            "UNMATCHED_NO_COUNTERPART",
            {"source": "hyperliquid", "timestamp": hl_records[i]["timestamp"]},
        )
        i += 1

    while j < n_li:
        _record_drop(
            "UNMATCHED_NO_COUNTERPART",
            {"source": "lighter", "timestamp": li_records[j]["timestamp"]},
        )
        j += 1

    stats = {
        "raw_dir": str(raw_path),
        "max_skew_seconds": max_skew_seconds,
        "hl_raw_records_count": n_hl,
        "li_raw_records_count": n_li,
        "paired_count": len(snapshots),
        "total_symbol_pairs_count": total_symbol_pairs,
        "dropped_count": sum(dropped_reasons.values()),
        "dropped_reasons": dropped_reasons,
        "dropped_details": dropped_details,
        "funding_join_status_distribution": join_status_dist,
    }

    return RebuildResult(snapshots, stats)
