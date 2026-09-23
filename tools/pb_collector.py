#!/usr/bin/env python3
"""
P-B Market Data Collector: tools/pb_collector.py
Project: RH_NONATOMIC_RADAR
Mode: READONLY_RESEARCH (No trading, no keys, no signing, no broadcast)

Responsibilities:
1. Periodically collect mark/index/funding/basis for common stock perps from Hyperliquid HIP-3 and Lighter.
2. Read P-A chain-derived DEX prices from shared_exports/rh/.
3. Collect US equity delayed reference prices from public delayed行情.
4. Collect bridge fee/time quotes every 10 minutes (Across, Relay, Stargate probe).
5. Store immutable raw records under data/raw/<source>/<date>/*.jsonl with timestamp, latency, sha256.
6. Record anomalies, timeouts, and 429s in data/gaps.jsonl.
7. Stop immediately when disk free space is below 20 GB.
8. Enforce rate limits and exponential backoff on HTTP 429 without switching IPs or sources.
"""

import argparse
import datetime
import hashlib
import json
import logging
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import tomllib
import requests

ROOT = Path(__file__).resolve().parent.parent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("pb_collector")


class RateLimiter:
    """Simple rate limiter to enforce max requests per second."""

    def __init__(self, max_rps: float):
        self.min_interval = 1.0 / max_rps if max_rps > 0 else 0.0
        self.last_call = 0.0

    def wait(self):
        if self.min_interval <= 0:
            return
        now = time.monotonic()
        elapsed = now - self.last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self.last_call = time.monotonic()


class PBCollector:
    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.config = self._load_config(config_path)
        self.running = True

        # Limits & paths
        self.sampling_cfg = self.config.get("sampling", {})
        self.sources_cfg = self.config.get("sources", {})
        self.safety_cfg = self.config.get("safety", {})

        self.interval = float(self.sampling_cfg.get("interval_seconds", 60))
        self.bridge_interval = float(self.sampling_cfg.get("bridge_interval_seconds", 600))
        self.min_disk_free_gb = float(self.sampling_cfg.get("min_disk_free_gb", 20.0))
        self.raw_dir = ROOT / self.sampling_cfg.get("raw_storage_dir", "data/raw")
        self.gaps_file = ROOT / self.sampling_cfg.get("gaps_file", "data/gaps.jsonl")
        self.shared_exports_dir = Path(self.sources_cfg.get("shared_exports_dir", "/home/u00/Documents/ChatGPT/work/shared_exports/rh"))

        # Rate limiters
        hl_rps = float(self.safety_cfg.get("hyperliquid_max_rps", 0.2))
        li_rps = float(self.safety_cfg.get("lighter_max_rps", 0.1))
        bridge_rps = float(self.safety_cfg.get("bridge_max_rps", 0.05))

        self.limiter_hl = RateLimiter(hl_rps)
        self.limiter_li = RateLimiter(li_rps)
        self.limiter_bridge = RateLimiter(bridge_rps)

        # 429 Exponential backoff tracking: source -> current_backoff_seconds
        self.backoff_state: Dict[str, float] = {}

        # Last time bridge was queried
        self.last_bridge_time = 0.0

        # Monitored stock symbols for comparison and delayed equity quote
        self.primary_symbols = ["AAPL", "AMZN", "BABA", "COIN", "GOOGL", "HOOD", "META", "MSFT", "MSTR", "NVDA", "PLTR", "TSLA"]

        # Ensure directory structures
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.gaps_file.parent.mkdir(parents=True, exist_ok=True)

        # Request session
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "RH_NONATOMIC_RADAR_COLLECTOR/1.0"})

        # Signal handlers
        signal.signal(signal.SIGINT, self._handle_exit)
        signal.signal(signal.SIGTERM, self._handle_exit)

    def _handle_exit(self, signum, frame):
        logger.info(f"Received exit signal ({signum}). Initiating graceful shutdown...")
        self.running = False

    def _load_config(self, path: Path) -> dict:
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
        # Safety invariant assertion
        safety = cfg.get("safety", {})
        if safety.get("trading_enabled", False) or safety.get("signing_enabled", False) or safety.get("broadcast_enabled", False):
            raise RuntimeError("CRITICAL SAFETY VIOLATION: Trading, signing, or broadcast is enabled in config!")
        return cfg

    def check_disk_space(self) -> bool:
        """Returns True if sufficient disk space, False if below threshold."""
        try:
            usage = shutil.disk_usage(ROOT)
            free_gb = usage.free / (1024**3)
            if free_gb < self.min_disk_free_gb:
                msg = f"Disk free space ({free_gb:.2f} GB) is below minimum threshold ({self.min_disk_free_gb:.2f} GB). Halting."
                logger.error(msg)
                self.record_gap("system", "disk_space", "CRITICAL_LOW_DISK", {"free_gb": free_gb, "min_required_gb": self.min_disk_free_gb})
                return False
            return True
        except Exception as e:
            logger.error(f"Error checking disk space: {e}")
            return True

    def record_gap(self, source: str, target: str, error_type: str, details: Any):
        """Append error or missing data event to data/gaps.jsonl."""
        record = {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "source": source,
            "target": target,
            "error_type": error_type,
            "details": details,
        }
        try:
            with open(self.gaps_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.error(f"Failed to write to gaps log: {e}")

    def write_raw_record(self, source: str, endpoint: str, status_code: Optional[int], latency_ms: float, raw_text: str, parsed_data: Any):
        """Write raw record to data/raw/<source>/<date>/*.jsonl."""
        now = datetime.datetime.now(datetime.timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        source_dir = self.raw_dir / source / date_str
        source_dir.mkdir(parents=True, exist_ok=True)
        file_path = source_dir / f"{source}_snapshot.jsonl"

        resp_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        record = {
            "timestamp": now.isoformat(),
            "source": source,
            "endpoint": endpoint,
            "status_code": status_code,
            "latency_ms": round(latency_ms, 2),
            "sha256": resp_hash,
            "data": parsed_data,
        }
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return file_path

    def _apply_backoff(self, source: str):
        current = self.backoff_state.get(source, 5.0)
        logger.warning(f"[{source}] HTTP 429 encountered. Backing off for {current:.1f}s without changing IP or source...")
        time.sleep(current)
        self.backoff_state[source] = min(current * 2.0, 120.0)

    def _reset_backoff(self, source: str):
        if source in self.backoff_state:
            del self.backoff_state[source]

    def fetch_hyperliquid(self) -> Optional[dict]:
        """Fetch Hyperliquid HIP-3 perp metadata and contexts for xyz dex."""
        url = self.sources_cfg.get("hyperliquid_info_url", "https://api.hyperliquid.xyz/info")
        dex = self.sources_cfg.get("hyperliquid_dex", "xyz")
        payload = {"type": "metaAndAssetCtxs", "dex": dex}

        self.limiter_hl.wait()
        t0 = time.monotonic()
        try:
            res = self.session.post(url, json=payload, timeout=10)
            latency = (time.monotonic() - t0) * 1000.0

            if res.status_code == 429:
                self.record_gap("hyperliquid", dex, "RATE_LIMIT_429", {"status": 429, "url": url})
                self._apply_backoff("hyperliquid")
                return None

            if res.status_code != 200:
                self.record_gap("hyperliquid", dex, "HTTP_ERROR", {"status": res.status_code, "text": res.text[:200]})
                return None

            self._reset_backoff("hyperliquid")
            parsed = res.json()
            self.write_raw_record("hyperliquid", url, res.status_code, latency, res.text, parsed)
            return parsed
        except Exception as e:
            latency = (time.monotonic() - t0) * 1000.0
            self.record_gap("hyperliquid", dex, "NETWORK_EXCEPTION", {"error": str(e), "latency_ms": latency})
            logger.error(f"Hyperliquid request failed: {e}")
            return None

    def fetch_lighter(self) -> Optional[dict]:
        """Fetch Lighter orderBookDetails and funding-rates."""
        ob_url = self.sources_cfg.get("lighter_orderbook_url", "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails")
        fr_url = self.sources_cfg.get("lighter_funding_url", "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates")

        self.limiter_li.wait()
        t0 = time.monotonic()
        try:
            res_ob = self.session.get(ob_url, timeout=10)
            latency_ob = (time.monotonic() - t0) * 1000.0

            if res_ob.status_code == 429:
                self.record_gap("lighter", "orderBookDetails", "RATE_LIMIT_429", {"status": 429, "url": ob_url})
                self._apply_backoff("lighter")
                return None

            if res_ob.status_code != 200:
                self.record_gap("lighter", "orderBookDetails", "HTTP_ERROR", {"status": res_ob.status_code, "text": res_ob.text[:200]})
                return None

            self.limiter_li.wait()
            t1 = time.monotonic()
            res_fr = self.session.get(fr_url, timeout=10)
            latency_fr = (time.monotonic() - t1) * 1000.0

            self._reset_backoff("lighter")
            parsed_ob = res_ob.json()
            parsed_fr = res_fr.json() if res_fr.status_code == 200 else {}

            combined = {"order_book": parsed_ob, "funding_rates": parsed_fr}
            self.write_raw_record("lighter", ob_url, res_ob.status_code, latency_ob + latency_fr, res_ob.text + res_fr.text, combined)
            return combined
        except Exception as e:
            latency = (time.monotonic() - t0) * 1000.0
            self.record_gap("lighter", "endpoints", "NETWORK_EXCEPTION", {"error": str(e), "latency_ms": latency})
            logger.error(f"Lighter request failed: {e}")
            return None

    def fetch_yahoo_quotes(self) -> Dict[str, dict]:
        """Fetch US equity delayed reference prices from public chart endpoint."""
        quotes = {}
        for s in self.primary_symbols:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval=1m&range=1d"
            t0 = time.monotonic()
            try:
                res = self.session.get(url, timeout=5)
                latency = (time.monotonic() - t0) * 1000.0
                if res.status_code == 200:
                    meta = res.json().get("chart", {}).get("result", [{}])[0].get("meta", {})
                    quotes[s] = {
                        "regularMarketPrice": meta.get("regularMarketPrice"),
                        "exchangeDataDelayedBy": meta.get("exchangeDataDelayedBy", 15),
                        "timezone": meta.get("exchangeTimezoneName"),
                        "timestamp": meta.get("regularMarketTime"),
                    }
                    self.write_raw_record("yahoo_equity", url, res.status_code, latency, res.text, quotes[s])
                else:
                    self.record_gap("yahoo_equity", s, "HTTP_ERROR", {"status": res.status_code})
            except Exception as e:
                self.record_gap("yahoo_equity", s, "NETWORK_EXCEPTION", {"error": str(e)})
        return quotes

    def fetch_bridge_quotes(self):
        """Fetch Across, Relay, and Stargate quotes once every 10 minutes."""
        now = time.monotonic()
        if now - self.last_bridge_time < self.bridge_interval and self.last_bridge_time > 0:
            return

        logger.info("Triggering 10-minute bridge quote collection...")
        self.last_bridge_time = now

        # 1. Across
        across_url = self.sources_cfg.get(
            "across_suggested_fees_url",
            "https://across.to/api/suggested-fees?inputToken=0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2&outputToken=0x82aF49447D8a07e3bd95BD0d56f35241523fBab1&originChainId=1&destinationChainId=42161&amount=1000000000000000000",
        )
        if "?" not in across_url:
            across_url += "?inputToken=0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2&outputToken=0x82aF49447D8a07e3bd95BD0d56f35241523fBab1&originChainId=1&destinationChainId=42161&amount=1000000000000000000"
        self.limiter_bridge.wait()
        t0 = time.monotonic()
        try:
            res_ac = self.session.get(across_url, timeout=10)
            latency_ac = (time.monotonic() - t0) * 1000.0
            if res_ac.status_code == 200:
                self.write_raw_record("bridge_across", across_url, res_ac.status_code, latency_ac, res_ac.text, res_ac.json())
            else:
                self.record_gap("bridge_across", "Eth->Arb", "HTTP_ERROR", {"status": res_ac.status_code})
        except Exception as e:
            self.record_gap("bridge_across", "Eth->Arb", "NETWORK_EXCEPTION", {"error": str(e)})

        # 2. Relay
        relay_url = self.sources_cfg.get("relay_quote_url", "https://api.relay.link/quote")
        relay_payload = {
            "user": "0x0000000000000000000000000000000000000001",
            "originChainId": 1,
            "destinationChainId": 42161,
            "originCurrency": "0x0000000000000000000000000000000000000000",
            "destinationCurrency": "0x0000000000000000000000000000000000000000",
            "amount": "100000000000000000",
            "tradeType": "EXACT_INPUT",
        }
        self.limiter_bridge.wait()
        t0 = time.monotonic()
        try:
            res_re = self.session.post(relay_url, json=relay_payload, timeout=10)
            latency_re = (time.monotonic() - t0) * 1000.0
            if res_re.status_code == 200:
                self.write_raw_record("bridge_relay", relay_url, res_re.status_code, latency_re, res_re.text, res_re.json())
            else:
                self.record_gap("bridge_relay", "Eth->Arb", "HTTP_ERROR", {"status": res_re.status_code})
        except Exception as e:
            self.record_gap("bridge_relay", "Eth->Arb", "NETWORK_EXCEPTION", {"error": str(e)})

        # 3. Stargate Probe
        sg_url = self.sources_cfg.get("stargate_quote_url", "https://api.stargate.finance/v1/quote")
        self.limiter_bridge.wait()
        t0 = time.monotonic()
        try:
            res_sg = self.session.get(sg_url, timeout=5)
            latency_sg = (time.monotonic() - t0) * 1000.0
            self.write_raw_record("bridge_stargate", sg_url, res_sg.status_code, latency_sg, res_sg.text, {"status": res_sg.status_code})
        except Exception as e:
            self.record_gap("bridge_stargate", "probe", "CONNECTION_ERROR", {"error": str(e)})

    def read_pa_shared_exports(self) -> dict:
        """Read P-A shared export files without touching chain RPC."""
        manifest_path = self.shared_exports_dir / "EXPORT_MANIFEST.json"
        pools_path = self.shared_exports_dir / "pool_prices.jsonl"
        stocks_path = self.shared_exports_dir / "stock_tokens.jsonl"

        result = {"manifest": None, "pools_count": 0, "stocks_count": 0, "data": []}
        if manifest_path.exists():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                result["manifest"] = manifest_data
            except Exception as e:
                self.record_gap("pa_shared_exports", "EXPORT_MANIFEST.json", "READ_ERROR", {"error": str(e)})

        if stocks_path.exists():
            try:
                lines = [line.strip() for line in stocks_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                result["stocks_count"] = len(lines)
            except Exception as e:
                self.record_gap("pa_shared_exports", "stock_tokens.jsonl", "READ_ERROR", {"error": str(e)})

        if pools_path.exists():
            try:
                lines = [line.strip() for line in pools_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                result["pools_count"] = len(lines)
            except Exception as e:
                self.record_gap("pa_shared_exports", "pool_prices.jsonl", "READ_ERROR", {"error": str(e)})

        # Log gap if shared exports are empty
        if result["stocks_count"] == 0 and result["pools_count"] == 0:
            self.record_gap(
                "pa_shared_exports",
                "shared_exports/rh",
                "NO_OBSERVED_DATA",
                {"reason": "P-A export files exist but contain 0 records currently"},
            )

        self.write_raw_record("pa_shared_exports", str(self.shared_exports_dir), 200, 0.0, json.dumps(result), result)
        return result

    def collect_cycle(self) -> dict:
        """Run a single end-to-end collection cycle."""
        if not self.check_disk_space():
            self.running = False
            return {"status": "HALTED_LOW_DISK"}

        cycle_summary = {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "hyperliquid": None,
            "lighter": None,
            "yahoo_equity": None,
            "pa_shared_exports": None,
        }

        # 1. Fetch Hyperliquid
        hl_raw = self.fetch_hyperliquid()
        # 2. Fetch Lighter
        li_raw = self.fetch_lighter()
        # 3. Read P-A Exports
        pa_data = self.read_pa_shared_exports()
        if pa_data:
            cycle_summary["pa_shared_exports"] = {"stocks_count": pa_data.get("stocks_count", 0), "pools_count": pa_data.get("pools_count", 0)}
        else:
            cycle_summary["pa_shared_exports"] = {"status": "NO_OBSERVED_DATA"}
        # 4. Fetch US Equity Quotes
        yahoo_quotes = self.fetch_yahoo_quotes()
        cycle_summary["yahoo_equity"] = {"symbols_count": len(yahoo_quotes)}
        # 5. Fetch Bridge Quotes (every 10m)
        self.fetch_bridge_quotes()

        # Parse and match common pairs
        matched_pairs = []
        if hl_raw and li_raw:
            try:
                hl_universe = hl_raw[0].get("universe", [])
                hl_ctxs = hl_raw[1] if len(hl_raw) > 1 else []
                hl_map = {}
                for u, c in zip(hl_universe, hl_ctxs):
                    # coin format xyz:TICKER
                    sym = u["name"].split(":", 1)[1] if ":" in u["name"] else u["name"]
                    hl_map[sym] = {"u": u, "c": c}

                li_books = li_raw.get("order_book", {}).get("order_book_details", [])
                li_map = {b["symbol"]: b for b in li_books if b.get("status") == "active"}

                for s in self.primary_symbols:
                    if s in hl_map and s in li_map:
                        hl_item = hl_map[s]
                        li_item = li_map[s]

                        hl_mark = float(hl_item["c"].get("markPx", 0.0) or 0.0)
                        hl_oracle = float(hl_item["c"].get("oraclePx", 0.0) or 0.0)
                        hl_funding = float(hl_item["c"].get("funding", 0.0) or 0.0)

                        li_mark = float(li_item.get("mark_price", 0.0) or 0.0)
                        li_oracle = float(li_item.get("index_price", 0.0) or 0.0)
                        li_funding = float(li_item.get("base_interest_rate", 0.0) or 0.0)

                        # Basis = mark - index
                        hl_basis = hl_mark - hl_oracle if hl_oracle > 0 else 0.0
                        li_basis = li_mark - li_oracle if li_oracle > 0 else 0.0

                        matched_pairs.append({
                            "symbol": s,
                            "hl_mark": hl_mark,
                            "hl_index": hl_oracle,
                            "hl_funding": hl_funding,
                            "hl_basis": hl_basis,
                            "li_mark": li_mark,
                            "li_index": li_oracle,
                            "li_funding": li_funding,
                            "li_basis": li_basis,
                            "funding_spread": hl_funding - li_funding,
                            "mark_spread": hl_mark - li_mark,
                            "yahoo_ref_px": yahoo_quotes.get(s, {}).get("regularMarketPrice"),
                        })
            except Exception as e:
                logger.error(f"Error parsing matched pairs: {e}")
                self.record_gap("matcher", "pairs", "PARSE_ERROR", {"error": str(e)})

        cycle_summary["matched_pairs_count"] = len(matched_pairs)
        cycle_summary["matched_pairs"] = matched_pairs

        # Record combined snapshot
        now = datetime.datetime.now(datetime.timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        combo_dir = self.raw_dir / "matched_snapshots" / date_str
        combo_dir.mkdir(parents=True, exist_ok=True)
        with open(combo_dir / "snapshots.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(cycle_summary, ensure_ascii=False) + "\n")

        logger.info(f"Cycle completed at {cycle_summary['timestamp']} with {len(matched_pairs)} matched pairs.")
        return cycle_summary

    def run(self, max_duration: Optional[float] = None, run_once: bool = False):
        """Main collection loop."""
        logger.info(f"Starting PBCollector (interval={self.interval}s, max_duration={max_duration}s, run_once={run_once})...")
        start_time = time.monotonic()

        while self.running:
            self.collect_cycle()

            if run_once:
                break

            if max_duration is not None:
                elapsed = time.monotonic() - start_time
                if elapsed >= max_duration:
                    logger.info(f"Target duration {max_duration}s reached. Stopping collector.")
                    break

            # Sleep in 1-second chunks to respond quickly to signals
            target_wake = time.monotonic() + self.interval
            while self.running and time.monotonic() < target_wake:
                time.sleep(1.0)

        logger.info("PBCollector exited cleanly.")


def main():
    parser = argparse.ArgumentParser(description="P-B Market Data Collector")
    parser.add_argument("--config", type=str, default="config/non_atomic.toml", help="Path to config file")
    parser.add_argument("--interval", type=float, default=None, help="Sampling interval in seconds")
    parser.add_argument("--duration", type=float, default=None, help="Stop after N seconds")
    parser.add_argument("--run-once", action="store_true", help="Execute single collection cycle and exit")
    args = parser.parse_args()

    cfg_file = ROOT / args.config
    collector = PBCollector(cfg_file)
    if args.interval is not None:
        collector.interval = args.interval

    collector.run(max_duration=args.duration, run_once=args.run_once)


if __name__ == "__main__":
    main()
