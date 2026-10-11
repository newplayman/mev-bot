#!/usr/bin/env python3
"""Bounded, read-only Hyperliquid HIP-4 metadata probe and evidence recorder."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ENDPOINT = "https://api.hyperliquid.xyz/info"
MAX_BYTES = 8 * 1024 * 1024
MAX_REQUESTS = 2000
MAX_ATTEMPTS = 3
WEEK_THRESHOLD_USD = Decimal("3000000")


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def post(out: Path, stem: str, payload: dict, count: list[int]) -> dict:
    if count[0] >= MAX_REQUESTS:
        raise RuntimeError("request cap reached")
    body = json.dumps(payload, separators=(",", ":")).encode()
    record = {"request_utc": utc(), "url": ENDPOINT, "method": "POST", "payload": payload}
    last = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        count[0] += 1
        req = urllib.request.Request(ENDPOINT, data=body, headers={"Content-Type": "application/json"}, method="POST")
        status, raw, headers = None, b"", {}
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status, headers = resp.status, dict(resp.headers.items())
                raw = resp.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            status, headers, raw = e.code, dict(e.headers.items()), e.read(MAX_BYTES + 1)
        except Exception as e:
            last = str(e)
        if len(raw) > MAX_BYTES:
            raw = raw[:MAX_BYTES]
            last = "response exceeded 8 MiB; truncated"
        if status == 429 and attempt < MAX_ATTEMPTS:
            time.sleep(min(2 ** attempt, 8))
            continue
        break
    record.update({"attempts": attempt, "status": status, "response_utc": utc(),
                   "response_bytes": len(raw), "response_sha256": hashlib.sha256(raw).hexdigest(),
                   "response_headers": {k: v for k, v in headers.items() if k.lower() in {"content-type", "retry-after"}},
                   "transport_error": last})
    (out / f"{stem}.response").write_bytes(raw)
    (out / f"{stem}.request.json").write_text(json.dumps(record, indent=2) + "\n")
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = None
    record["parsed_type"] = type(parsed).__name__
    record["preview"] = parsed if isinstance(parsed, (str, int, float, bool, type(None))) else None
    return record


def classify_window(complete: bool, lower_bound_usd: Decimal | None) -> str:
    """Threshold result is data-derived; missing/incomplete inputs stay unknown."""
    if lower_bound_usd is None:
        return "UNKNOWN"
    if complete:
        return "ABANDON" if lower_bound_usd < WEEK_THRESHOLD_USD else "CANDIDATE"
    return "CANDIDATE_PARTIAL" if lower_bound_usd >= WEEK_THRESHOLD_USD else "PARTIAL_INSUFFICIENT"


def candle_close_notional(candles: list[dict]) -> Decimal:
    """Approximate quote notional as reported base volume × actual candle close."""
    return sum((Decimal(c["v"]) * Decimal(c["c"]) for c in candles), Decimal(0))


def unique_fill_notional(rows: list[dict]) -> Decimal:
    """Count a fill once by tid when maker/taker perspectives are both present."""
    by_tid = {}
    for row in rows:
        key = row.get("tid")
        if key is None:
            raise ValueError("fill row lacks tid; cannot deduplicate")
        by_tid.setdefault(str(key), Decimal(str(row["px"])) * Decimal(str(row["sz"])))
    return sum(by_tid.values(), Decimal(0))


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: ne_hip4_volume.py DATA_DIR SNAPSHOT_END_UTC", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    end = sys.argv[2]
    # CONFIG is frozen before the first request and persisted before network I/O.
    config = {"snapshot_end_utc": end, "frozen_utc": utc(), "endpoint": ENDPOINT,
              "scope": "read-only mainnet info API", "request_cap": MAX_REQUESTS,
              "max_response_bytes": MAX_BYTES, "attempt_cap": MAX_ATTEMPTS,
              "historical_windows_utc": "four non-overlapping 7d windows ending at snapshot_end_utc; not queried absent supported market identity/index"}
    (out / "CONFIG.json").write_text(json.dumps(config, indent=2) + "\n")
    count = [0]
    results = []
    for stem, payload in (("outcomeMeta", {"type": "outcomeMeta"}),
                          ("spotMeta", {"type": "spotMeta"}),
                          ("metaAndAssetCtxs", {"type": "metaAndAssetCtxs"})):
        result = post(out, stem, payload, count)
        results.append(result)
        time.sleep(1.05)
    # Query only outcome IDs established by the live mainnet metadata response.
    outcome_meta = json.loads((out / "outcomeMeta.response").read_bytes())
    btc_daily = [o for o in outcome_meta.get("outcomes", [])
                 if o.get("name") == "Recurring" and "underlying:BTC" in o.get("description", "")
                 and "period:1d" in o.get("description", "")]
    end_ms = int(datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp() * 1000)
    start_ms = end_ms - 28 * 24 * 60 * 60 * 1000
    for item in btc_daily:
        outcome_id = int(item["outcome"])
        for side in (0, 1):
            encoding = 10 * outcome_id + side
            stem = f"candle_{outcome_id}_{side}"
            result = post(out, stem, {"type": "candleSnapshot", "req": {
                "coin": f"#{encoding}", "interval": "1d", "startTime": start_ms, "endTime": end_ms}}, count)
            result["outcome"] = outcome_id
            result["side"] = side
            results.append(result)
            time.sleep(1.05)
    (out / "PROBE.json").write_text(json.dumps({"request_count": count[0], "responses": results}, indent=2) + "\n")
    print(json.dumps({"request_count": count[0], "responses": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
