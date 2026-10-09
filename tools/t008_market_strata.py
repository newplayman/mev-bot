#!/usr/bin/env python3
"""Offline Morpho market strata from frozen R016 events and R017 delay probes."""
from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_EVENTS = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/official_90d")
DEFAULT_DELAY = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/delay/meta/run_30_20261009T010150Z.json")
DEFAULT_POSITIONS = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018/raw")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-008/R018/offline")


def load_events(root: Path) -> tuple[list[dict], list[Path]]:
    rows, files = [], sorted((root / "raw").glob("page_skip_*_first_*.json"))
    for path in files:
        body = json.loads(path.read_text())
        rows.extend(body["data"]["marketTransactions"]["items"])
    return rows, files


def load_delay(root: Path) -> dict[tuple[str, str], dict]:
    dedup: dict[tuple[str, str], dict] = {}
    paths = [root] if root.is_file() else sorted(root.glob("observations*.json"))
    for path in paths:
        payload = json.loads(path.read_text())
        rows = payload.get("observed_events", []) if isinstance(payload, dict) else payload
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("event"), dict):
                continue
            event = row["event"]
            key = (str(event.get("tx_hash", "")).lower(), str(event.get("log_index", "")))
            dedup[key] = row
    return dedup


def percentile(values: list[int], q: float) -> int | None:
    if not values:
        return None
    values = sorted(values)
    return values[max(0, min(len(values) - 1, round((len(values) - 1) * q)))]


def classify(symbol: str, name: str) -> str:
    s, n = symbol.lower(), name.lower()
    if any(x in s + " " + n for x in (" pendle", "pt-", "pt ", "principal token")):
        return "Pendle PT (symbol/name heuristic)"
    if any(x in s + " " + n for x in ("vault", " share", " lp", "liquidity provider", "pool token")):
        return "vault/LP share possible (symbol/name heuristic)"
    if any(x in s + " " + n for x in ("rebase", "staked", "steth", "wsteth", "cbeth", "jitosol", "reth")):
        return "staking/rebasing wrapper possible (symbol/name heuristic)"
    return "standard/unknown (metadata only; no source classification)"


def summarize(events: list[dict], delays: dict, current_markets: dict | None = None) -> list[dict]:
    if not events:
        raise ValueError("no events loaded")
    cutoff30 = max(int(e["timestamp"]) for e in events) - 30 * 86400
    groups: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        groups[e["market"]["marketId"].lower()].append(e)
    delay_by_market: dict[str, list[dict]] = defaultdict(list)
    for row in delays.values():
        ev = row["event"]
        event_block = int(ev.get("block", 0))
        samples = []
        for snap in row.get("snapshots", []):
            try:
                lag = max(0, event_block - int(snap["block"]))
                debt, max_borrow = int(snap["debt_assets_up_raw"]), int(snap["max_borrow_assets_raw"])
                samples.append({"lag": lag, "status": snap.get("status"), "unhealthy": debt > max_borrow})
            except (KeyError, TypeError, ValueError):
                continue
        samples.sort(key=lambda item: item["lag"])
        # Bracket first healthy -> unhealthy in adjacent sampled states. A single
        # bracket is evidence for that liquidation only, not a market-wide rate.
        brackets = []
        for near, far in zip(samples, samples[1:]):
            if far["lag"] == near["lag"] + 1 and near["status"] == far["status"] == "success" and near["unhealthy"] and not far["unhealthy"]:
                brackets.append({"unhealthyLag": near["lag"], "healthyLag": far["lag"]})
        delay_by_market[str(ev.get("market_id", "")).lower()].append({"status": row.get("status"), "snapshots": samples, "brackets": brackets})
    result = []
    for mid, rows in groups.items():
        first = rows[0]
        liquidators = Counter(str(r.get("data", {}).get("liquidator", "")).lower() for r in rows if r.get("data", {}).get("liquidator"))
        top = liquidators.most_common()
        count30 = sum(int(r["timestamp"]) >= cutoff30 for r in rows)
        sample = delay_by_market.get(mid, [])
        brackets = [b for observation in sample for b in observation["brackets"]]
        long_brackets = [b for b in brackets if b["unhealthyLag"] >= 3]
        # R017 probes are per-event; without adjacent oracle/position states proving a cross-line,
        # only retain mechanically observed lookback as an upper-bound proxy, never as a delay claim.
        metadata = (current_markets or {}).get(mid, {})
        oracle = metadata.get("oracle") or {}
        result.append({
            "marketId": mid,
            "events90d": len(rows), "events30d": count30,
            "liquidators90d": len(liquidators),
            "top1_share": round(top[0][1] / len(rows), 4) if top else None,
            "top3_share": round(sum(n for _, n in top[:3]) / len(rows), 4) if top else None,
            "collateralSymbol": first["market"]["collateralAsset"].get("symbol"),
            "collateralAddress": first["market"]["collateralAsset"].get("address"),
            "collateralName": first["market"]["collateralAsset"].get("name"),
            "collateralType": classify(str(first["market"]["collateralAsset"].get("symbol", "")), str(first["market"]["collateralAsset"].get("name", ""))),
            "loanSymbol": first["market"]["loanAsset"].get("symbol"),
            "loanAddress": first["market"]["loanAsset"].get("address"),
            "LLTV": str(first["market"].get("lltv")),
            "oracleAddress": oracle.get("address"), "oracleType": oracle.get("type") or "unknown; absent from source metadata",
            "oracleMetadataSource": "T-009 current-position snapshot" if oracle else "unknown",
            "marketStateBlock": (metadata.get("state") or {}).get("blockNumber"),
            "delaySampleN": len(sample),
            "delaySampleStates": dict(Counter(observation["status"] for observation in sample)),
            "observedLookbackBlocksMax": max((s["lag"] for o in sample for s in o["snapshots"]), default=None),
            "delayCrossingBrackets": brackets,
            "delayAtLeast3EvidenceN": len(long_brackets),
            "delayConclusion": ("single-sample adjacent healthy→unhealthy bracket; event-specific lag ≥3 blocks, not market-wide" if long_brackets else "no ≥3-block cross-line delay established in available market sample"),
            "liquidatorTop": [{"address": a, "events": n, "share": round(n / len(rows), 4)} for a, n in top[:5]],
            "candidate_low_competitor": len(liquidators) <= 2,
            "candidate_delay": bool(long_brackets),
        })
    return sorted(result, key=lambda x: (-int(x["events90d"]), x["marketId"]))


def write_csv(path: Path, rows: list[dict]) -> None:
    fields = ["marketId", "events90d", "events30d", "liquidators90d", "top1_share", "top3_share", "collateralSymbol", "collateralAddress", "collateralName", "collateralType", "loanSymbol", "loanAddress", "LLTV", "oracleAddress", "oracleType", "oracleMetadataSource", "marketStateBlock", "delaySampleN", "delayAtLeast3EvidenceN", "delayConclusion", "candidate_low_competitor", "candidate_delay"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for row in rows: w.writerow({k: json.dumps(row[k], ensure_ascii=False) if isinstance(row[k], (dict, list)) else row[k] for k in fields})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=Path, default=DEFAULT_EVENTS)
    ap.add_argument("--delay", type=Path, default=DEFAULT_DELAY)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--positions", type=Path, default=DEFAULT_POSITIONS)
    args = ap.parse_args()
    events, files = load_events(args.events)
    delay = load_delay(args.delay)
    current_markets = {}
    if args.positions.exists():
        for path in args.positions.glob("positions_unhealthy_page_*.json"):
            try:
                items = json.loads(path.read_text())["data"]["marketPositions"]["items"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            for item in items:
                market = item.get("market", {})
                mid = str(market.get("marketId", "")).lower()
                if mid:
                    current_markets.setdefault(mid, market)
    rows = summarize(events, delay, current_markets)
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "market_matrix.csv", rows)
    (args.out / "market_matrix.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    manifest = {"events": len(events), "uniqueEvents": len({(e.get("txHash", "").lower(), str(e.get("logIndex", ""))) for e in events}), "markets": len(rows), "delayUniqueObservations": len(delay), "currentMarketMetadata": len(current_markets), "inputPageCount": len(files), "inputPages": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size} for p in files], "analysis": "Market strata are offline. Oracle metadata is joined only where T009 has a current-position snapshot; R017 delay brackets are event-specific and do not establish a market-wide delay or net profit."}
    if args.delay.is_file():
        manifest["delayInput"] = {"path": str(args.delay), "sha256": hashlib.sha256(args.delay.read_bytes()).hexdigest(), "bytes": args.delay.stat().st_size}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    few = [r for r in rows if r["candidate_low_competitor"]]
    low_active = [r for r in few if r["events30d"] > 0]
    print(f"events={len(events)} unique={manifest['uniqueEvents']} pages={len(files)} markets={len(rows)} active30d={sum(r['events30d'] > 0 for r in rows)} delay_events={len(delay)} low_competitor_markets={len(few)} low_competitor_active30d={len(low_active)} delay_ge3_event_samples={sum(r['delayAtLeast3EvidenceN'] for r in rows)}")
    print("top30d:")
    for r in sorted(rows, key=lambda x: (-x["events30d"], -x["events90d"]))[:5]:
        print(f"market={r['marketId']} events30d={r['events30d']} events90d={r['events90d']} liquidators={r['liquidators90d']} collateral={r['collateralSymbol']} loan={r['loanSymbol']} delay_n={r['delaySampleN']}")
    print("low_competitor_active30d:")
    for r in sorted(low_active, key=lambda x: (-x["events30d"], -x["events90d"])):
        print(f"candidate market={r['marketId']} events90d={r['events90d']} events30d={r['events30d']} liquidators={r['liquidators90d']} collateral={r['collateralSymbol']} type={r['collateralType']} delay_n={r['delaySampleN']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
