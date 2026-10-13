#!/usr/bin/env python3
"""
navi_daily_trigger.py: NAVI daily liquidation cashflow valuation trigger script.
Strictly read-only, throttled <= 0.5 rps, <= 1 concurrency, standard library only.
RSS memory < 300 MB.
Exit code 0 on normal evaluation (TRIGGERED / NOT_TRIGGERED).
Exit code 3 on gate stop (429/4xx or rate/time budget limit reached).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

SUI_GRAPHQL_ENDPOINT = "https://graphql.mainnet.sui.io/graphql"
INTERVAL_S = 2.1  # strictly <= 0.5 rps
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

NAVI_LIQ_EVENT_TYPE = (
    "0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb::event::LiquidationEvent"
)

# Historical anchor checkpoints for quick interpolation search
HISTORICAL_ANCHORS = [
    (310000000, datetime.fromisoformat("2026-07-13T00:00:00+00:00")),
    (315000000, datetime.fromisoformat("2026-08-01T00:00:00+00:00")),
    (320000000, datetime.fromisoformat("2026-08-20T00:00:00+00:00")),
    (325000000, datetime.fromisoformat("2026-09-10T00:00:00+00:00")),
    (330000000, datetime.fromisoformat("2026-10-01T00:00:00+00:00")),
    (330355000, datetime.fromisoformat("2026-10-05T00:00:00+00:00")),
    (330720000, datetime.fromisoformat("2026-10-06T00:00:00+00:00")),
    (331490000, datetime.fromisoformat("2026-10-08T00:00:00+00:00")),
    (331860000, datetime.fromisoformat("2026-10-09T00:00:00+00:00")),
    (332114452, datetime.fromisoformat("2026-10-09T16:18:03+00:00")),
    (332439417, datetime.fromisoformat("2026-10-10T13:11:34+00:00")),
    (332894629, datetime.fromisoformat("2026-10-11T18:10:23+00:00")),
]


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def normalize_coin(coin: str) -> str:
    if "::" not in coin:
        return coin
    address, rest = coin.split("::", 1)
    try:
        return "0x" + format(int(address, 16), "064x") + "::" + rest
    except ValueError:
        return coin


def quantile(data: list[Decimal], q: float) -> Decimal:
    if not data:
        return Decimal(0)
    s = sorted(data)
    idx = (len(s) - 1) * q
    low = int(idx)
    high = low + 1
    if high < len(s):
        return s[low] + (s[high] - s[low]) * Decimal(str(idx - low))
    return s[low]


def parse_json_maybe(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return None
    return value


class GateStopException(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ThrottledLedgerClient:
    def __init__(
        self,
        raw_dir: Path,
        max_requests: int = 400,
        max_seconds: int = 3600,
        interval_s: float = INTERVAL_S,
    ):
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.raw_dir / "request_manifest.jsonl"
        self.max_requests = max_requests
        self.max_seconds = max_seconds
        self.interval_s = interval_s
        self.start_time = time.monotonic()
        self.request_count = 0
        self.last_req_time = 0.0
        self.seen_hashes: dict[str, dict] = {}

        if self.ledger_file.exists():
            for line in self.ledger_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    item = json.loads(line)
                    self.seen_hashes[item["query_sha256"]] = item
                    self.request_count = max(self.request_count, item.get("seq", 0))

    def fetch_url(
        self,
        url: str,
        post_data: bytes | None = None,
        headers: dict | None = None,
        tag: str = "req",
    ) -> dict | bytes:
        q_bytes = post_data if post_data is not None else url.encode("utf-8")
        q_hash = sha256_bytes(q_bytes)

        if q_hash in self.seen_hashes:
            cached_meta = self.seen_hashes[q_hash]
            resp_p = self.raw_dir / cached_meta["response_file"]
            if resp_p.exists() and cached_meta.get("http_status") == 200:
                body = resp_p.read_bytes()
                try:
                    return json.loads(body)
                except Exception:
                    return body

        if self.request_count >= self.max_requests:
            raise GateStopException(f"MAX_REQUESTS_EXCEEDED_{self.max_requests}")

        if time.monotonic() - self.start_time > self.max_seconds:
            raise GateStopException("MAX_TIME_EXCEEDED")

        now = time.monotonic()
        elapsed = now - self.last_req_time
        if elapsed < self.interval_s:
            time.sleep(self.interval_s - elapsed)

        self.request_count += 1
        seq = self.request_count
        ext = "json" if (post_data or "json" in url) else "bin"
        req_filename = f"{seq:05d}_{tag}.request.{ext}"
        resp_filename = f"{seq:05d}_{tag}.response.{ext}"
        req_path = self.raw_dir / req_filename
        resp_path = self.raw_dir / resp_filename

        req_path.write_bytes(q_bytes)

        req_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        if headers:
            req_headers.update(headers)

        req = urllib.request.Request(
            url,
            data=post_data,
            headers=req_headers,
            method="POST" if post_data else "GET",
        )

        resp_bytes = b""
        status = None
        error_msg = None

        try:
            self.last_req_time = time.monotonic()
            with urllib.request.urlopen(req, timeout=35) as resp:
                status = resp.status
                resp_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    error_msg = "response exceeded MAX_RESPONSE_BYTES"
                    resp_bytes = b""
        except urllib.error.HTTPError as e:
            status = e.code
            error_msg = f"HTTPError {status}"
            # Record failed request into ledger and raw response before raising
            resp_bytes = getattr(e, "read", lambda: b"")()
            resp_path.write_bytes(resp_bytes)
            meta = {
                "seq": seq,
                "tag": tag,
                "url": url,
                "query_sha256": q_hash,
                "request_file": req_filename,
                "request_bytes": len(q_bytes),
                "response_file": resp_filename,
                "response_sha256": sha256_bytes(resp_bytes),
                "response_bytes": len(resp_bytes),
                "http_status": status,
                "error": error_msg,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            with open(self.ledger_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(meta, sort_keys=True) + "\n")
            self.seen_hashes[q_hash] = meta
            self.update_sha256sums()

            # Immediate stop on 429 or 4xx without retry
            if status == 429 or (400 <= status < 500):
                raise GateStopException(f"HTTP_{status}")
            raise
        except Exception as e:
            error_msg = f"Exception {e}"
            resp_path.write_bytes(b"")
            meta = {
                "seq": seq,
                "tag": tag,
                "url": url,
                "query_sha256": q_hash,
                "request_file": req_filename,
                "request_bytes": len(q_bytes),
                "response_file": resp_filename,
                "response_sha256": sha256_bytes(b""),
                "response_bytes": 0,
                "http_status": status,
                "error": error_msg,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            with open(self.ledger_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(meta, sort_keys=True) + "\n")
            self.seen_hashes[q_hash] = meta
            self.update_sha256sums()
            raise GateStopException(f"NETWORK_EXCEPTION_{type(e).__name__}")

        resp_path.write_bytes(resp_bytes)
        resp_hash = sha256_bytes(resp_bytes)

        meta = {
            "seq": seq,
            "tag": tag,
            "url": url,
            "query_sha256": q_hash,
            "request_file": req_filename,
            "request_bytes": len(q_bytes),
            "response_file": resp_filename,
            "response_sha256": resp_hash,
            "response_bytes": len(resp_bytes),
            "http_status": status,
            "error": error_msg,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(meta, sort_keys=True) + "\n")
        self.seen_hashes[q_hash] = meta

        if resp_bytes:
            try:
                return json.loads(resp_bytes)
            except Exception:
                return resp_bytes
        return {"data": None, "error": error_msg}

    def query_sui_graphql(self, query_str: str, tag: str = "graphql") -> dict:
        q_bytes = json.dumps({"query": query_str}, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        res = self.fetch_url(SUI_GRAPHQL_ENDPOINT, post_data=q_bytes, headers=headers, tag=tag)
        if isinstance(res, dict):
            return res
        return {"data": None, "error": "non-json response"}

    def update_sha256sums(self):
        sums_file = self.raw_dir / "SHA256SUMS.txt"
        lines = []
        for p in sorted(self.raw_dir.glob("*.json")):
            lines.append(f"{sha256_file(p)}  {p.name}")
        for p in sorted(self.raw_dir.glob("*.bin")):
            lines.append(f"{sha256_file(p)}  {p.name}")
        if self.ledger_file.exists():
            lines.append(f"{sha256_file(self.ledger_file)}  {self.ledger_file.name}")
        sums_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_cached_coin_decimals(cache_dir: Path | None = None) -> dict[str, int]:
    out = {}
    if cache_dir and cache_dir.exists():
        for p in cache_dir.glob("*.bin"):
            try:
                data = json.loads(p.read_bytes())
                if isinstance(data, dict):
                    query = data.get("query", "")
                    # handle if request stored query
                    if "coinMetadata" in query:
                        pass
            except Exception:
                pass
    # Builtin known decimals for standard tokens on Sui
    standard = {
        normalize_coin("0x2::sui::SUI"): 9,
        normalize_coin("0x5d4b302506645c37ff133b98c4b50a5ae14841659738d6d733d59d0d217a93bf::coin::COIN"): 6,  # wUSDC
        normalize_coin("0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC"): 6,  # native USDC
        normalize_coin("0xc060006111016b8a020ad5b33834984a437aaa7d3c74c18e09a95d48aceab08c::coin::COIN"): 6,  # USDT
        normalize_coin("0x549e8b69270defbfafd4f94e17ec44cdbdd99820b33bda2278dea3b9a32d3f55::cert::CERT"): 9,  # vSUI
        normalize_coin("0xa99b8952d4f7d947ea77fe0ecdcc9e5fc0bcab2841d6e2a5aa00c3044e5544b5::navx::NAVX"): 9,
        normalize_coin("0x356a26eb9e012a68958082340d4c4116e7f55615cf27affcff209cf0ae544f59::wal::WAL"): 9,
        normalize_coin("0x960b531667636f39e85867775f52f6b1f220a058c4de786905bdf761e06a56bb::usdy::USDY"): 6,
        normalize_coin("0xdeeb7a4662eec9f2f3def03fb937a663dddaa2e215b8078a284d026b7946c270::deep::DEEP"): 6,
        normalize_coin("0x068e877e629f6b30d56c00f63b60384a2b918b958e5c14995f269a84d43e5954::cetus::CETUS"): 9,
        normalize_coin("0xbde4ba4c2e274a60ce15c1cfff9e5c42e41654ac8b6d906a57efa4bd3c29f47d::hasui::HASUI"): 9,
    }
    out.update(standard)
    return out


def checkpoint_at(client: ThrottledLedgerClient, seq: int) -> tuple[int, datetime]:
    q = f"query {{ checkpoint(sequenceNumber: {seq}) {{ sequenceNumber timestamp }} }}"
    res = client.query_sui_graphql(q, tag=f"cp_{seq}")
    data = ((res.get("data") or {}).get("checkpoint")) or {}
    ts_str = data.get("timestamp")
    if not ts_str:
        raise RuntimeError(f"Failed to query checkpoint at sequence {seq}")
    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    return int(data["sequenceNumber"]), dt


def find_checkpoint(
    client: ThrottledLedgerClient,
    target_dt: datetime,
    head_seq: int,
    head_dt: datetime,
    anchors: list[tuple[int, datetime]],
) -> int:
    known = list(anchors)
    known.append((head_seq, head_dt))
    known.sort(key=lambda x: x[0])

    lower = max((x for x in known if x[1] <= target_dt), default=known[0], key=lambda x: x[1])
    upper = min((x for x in known if x[1] > target_dt), default=(head_seq, head_dt), key=lambda x: x[1])

    lo, hi = lower[0], upper[0]
    while lo < hi:
        if hi - lo <= 1:
            return lo
        lts, uts = lower[1], upper[1]
        span = (uts - lts).total_seconds()
        ratio = (target_dt - lts).total_seconds() / span if span > 0 else 0.5
        ratio = max(0.01, min(0.99, ratio))
        mid = max(lo + 1, min(hi - 1, lo + int((hi - lo) * ratio)))
        seq, ts = checkpoint_at(client, mid)
        if ts <= target_dt:
            lo = seq
            lower = (seq, ts)
        else:
            hi = seq
            upper = (seq, ts)
    return lo


def fetch_liquidations_for_date(
    client: ThrottledLedgerClient,
    date_str: str,
) -> list[str]:
    """Find start/end checkpoints and collect all NAVI LiquidationEvent digests for the UTC day."""
    start_dt = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
    end_dt = start_dt + timedelta(days=1)

    # 1. Fetch head checkpoint
    head_res = client.query_sui_graphql("query { checkpoint { sequenceNumber timestamp } }", tag="head_cp")
    head_data = (head_res.get("data") or {}).get("checkpoint") or {}
    if not head_data.get("sequenceNumber"):
        raise RuntimeError("Failed to fetch head checkpoint")
    head_seq = int(head_data["sequenceNumber"])
    head_dt = datetime.fromisoformat(head_data["timestamp"].replace("Z", "+00:00"))

    # 2. Find start and end checkpoints
    start_cp = find_checkpoint(client, start_dt, head_seq, head_dt, HISTORICAL_ANCHORS)
    end_cp = find_checkpoint(client, end_dt, head_seq, head_dt, HISTORICAL_ANCHORS)

    # Broaden slightly by 10 checkpoints on each end to guarantee zero missing edge events
    query_start_cp = max(0, start_cp - 10)
    query_end_cp = min(head_seq + 1, end_cp + 10)

    # 3. Paginate events between query_start_cp and query_end_cp
    digests_ordered = []
    seen_digests = set()
    cursor = None
    page = 0

    while True:
        page += 1
        after_param = f', after: "{cursor}"' if cursor else ""
        gql = f"""query {{
  events(first: 50{after_param}, filter: {{
    afterCheckpoint: {query_start_cp},
    beforeCheckpoint: {query_end_cp},
    type: "{NAVI_LIQ_EVENT_TYPE}"
  }}) {{
    pageInfo {{
      hasNextPage
      endCursor
    }}
    nodes {{
      timestamp
      transaction {{
        digest
      }}
    }}
  }}
}}"""
        resp = client.query_sui_graphql(gql, tag=f"events_{date_str.replace('-', '')}_p{page:02d}")
        ev_data = (resp.get("data") or {}).get("events") or {}
        nodes = ev_data.get("nodes") or []
        page_info = ev_data.get("pageInfo") or {}

        for n in nodes:
            ts_str = n.get("timestamp")
            dig = (n.get("transaction") or {}).get("digest")
            if ts_str and dig:
                ev_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if start_dt <= ev_dt < end_dt:
                    if dig not in seen_digests:
                        seen_digests.add(dig)
                        digests_ordered.append(dig)

        if not page_info.get("hasNextPage") or not nodes:
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break

    return digests_ordered


def build_tx_query(digests: list[str]) -> str:
    fields = """digest
sender { address }
gasInput { gasSponsor { address } gasBudget gasPrice }
effects {
  timestamp
  status
  balanceChangesJson
  checkpoint {
    sequenceNumber
    epoch {
      epochId
      referenceGasPrice
    }
  }
  gasEffects {
    gasSummary {
      computationCost
      storageCost
      storageRebate
      nonRefundableStorageFee
    }
  }
}"""
    return "query { " + " ".join(f't{i}: transaction(digest: "{d}") {{ {fields} }}' for i, d in enumerate(digests)) + " }"


def fetch_transactions_batch(
    client: ThrottledLedgerClient,
    digests: list[str],
    date_str: str,
) -> dict[str, dict]:
    tx_objects = {}
    tag_prefix = date_str.replace("-", "")
    for start in range(0, len(digests), 10):
        batch = digests[start : start + 10]
        batch_idx = start // 10 + 1
        tag = f"tx_{tag_prefix}_b{batch_idx:03d}"
        q_str = build_tx_query(batch)
        res = client.query_sui_graphql(q_str, tag=tag)
        t_data = res.get("data") or {}
        for item in t_data.values():
            if item and item.get("digest"):
                tx_objects[item["digest"]] = item
    return tx_objects


def fetch_defillama_prices(
    client: ThrottledLedgerClient,
    date_str: str,
    tx_timestamps: list[int],
    coins: list[str],
    cluster_window_s: int = 180,
) -> dict[int, dict[str, dict]]:
    """
    Fetch DefiLlama historical prices clustered within cluster_window_s (default 180s).
    Returns mapping from timestamp to coin price dictionary.
    """
    clustered_ts: list[int] = []
    ts_to_cluster: dict[int, int] = {}

    for ts in sorted(tx_timestamps):
        match = None
        for c in clustered_ts:
            if abs(ts - c) <= cluster_window_s:
                match = c
                break
        if match is None:
            clustered_ts.append(ts)
            ts_to_cluster[ts] = ts
        else:
            ts_to_cluster[ts] = match

    prices_by_cluster: dict[int, dict[str, dict]] = {}
    keys = [(f"sui:{c}", c) for c in sorted(coins)]

    for idx, c_ts in enumerate(clustered_ts):
        prices_for_ts: dict[str, dict] = {}
        for b_start in range(0, len(keys), 50):
            batch = keys[b_start : b_start + 50]
            url = f"https://coins.llama.fi/prices/historical/{c_ts}/" + ",".join(k for k, _ in batch)
            tag = f"defillama_{date_str.replace('-', '')}_ts{c_ts}_b{b_start // 50 + 1:02d}"
            res = client.fetch_url(url, tag=tag)
            if isinstance(res, dict):
                c_dict = res.get("coins", {})
                for k, original_coin in batch:
                    if k in c_dict and c_dict[k].get("price") is not None:
                        prices_for_ts[normalize_coin(original_coin)] = {
                            "price": Decimal(str(c_dict[k]["price"])),
                            "decimals": c_dict[k].get("decimals"),
                            "symbol": c_dict[k].get("symbol"),
                            "timestamp": c_dict[k].get("timestamp"),
                            "confidence": c_dict[k].get("confidence"),
                        }
        prices_by_cluster[c_ts] = prices_for_ts

    out_mapping: dict[int, dict[str, dict]] = {}
    daily_fallback: dict[str, dict] = {}
    for c_ts in clustered_ts:
        for k, v in prices_by_cluster.get(c_ts, {}).items():
            if k not in daily_fallback:
                daily_fallback[k] = v

    for ts in tx_timestamps:
        c_ts = ts_to_cluster.get(ts, clustered_ts[0] if clustered_ts else ts)
        out_mapping[ts] = prices_by_cluster.get(c_ts, {})
    return out_mapping, daily_fallback


def evaluate_daily_liquidations(
    date_str: str,
    out_dir: Path,
    threshold_usd: Decimal = Decimal("5000"),
    max_requests: int = 400,
    dry_run: bool = True,
) -> tuple[dict, bool]:
    day_dir = out_dir / date_str
    raw_dir = day_dir / "raw"
    day_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    client = ThrottledLedgerClient(raw_dir, max_requests=max_requests)

    # Step 1: Collect liquidation transaction digests for date
    digests = fetch_liquidations_for_date(client, date_str)
    tx_count = len(digests)

    # Step 2: Batch fetch transaction effects
    tx_objects = fetch_transactions_batch(client, digests, date_str)

    # Step 3: Coin Decimals & Types
    cached_decimals = read_cached_coin_decimals()
    all_coins = set()
    tx_ts_list = []

    for dig in digests:
        tx_obj = tx_objects.get(dig)
        if not tx_obj:
            continue
        eff = tx_obj.get("effects") or {}
        changes = parse_json_maybe(eff.get("balanceChangesJson")) or []
        for bc in changes:
            c = bc.get("coinType") or bc.get("coin_type")
            if c:
                all_coins.add(c)
        ts_str = eff.get("timestamp")
        if ts_str:
            tx_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            tx_ts_list.append(int(tx_dt.timestamp()))

    # Resolve any missing coin metadata
    missing_coins = [c for c in sorted(all_coins) if normalize_coin(c) not in cached_decimals]
    for norm_c in missing_coins:
        q_meta = f"""query {{
  coinMetadata(coinType: "{norm_c}") {{
    decimals
    symbol
  }}
}}"""
        res_meta = client.query_sui_graphql(q_meta, tag=f"coinmeta_{norm_c.split('::')[-1]}")
        c_data = (res_meta.get("data") or {}).get("coinMetadata")
        if c_data and c_data.get("decimals") is not None:
            cached_decimals[norm_c] = int(c_data["decimals"])

    # Step 4: Fetch DefiLlama historical prices
    prices_by_ts, daily_fallback = fetch_defillama_prices(client, date_str, tx_ts_list, sorted(all_coins))

    # Step 5: Accounting per transaction
    tot_cashflow = Decimal(0)
    pos_tx_count = 0
    gt_100_count = 0
    gt_1000_count = 0
    max_single = Decimal(0)
    tot_gas_usd = Decimal(0)
    unpriced_tx_count = 0

    gas_multiples: list[Decimal] = []
    tx_records: list[dict] = []
    entity_groups = defaultdict(lambda: {
        "tx_count": 0,
        "cashflow_usd": Decimal(0),
        "gas_usd": Decimal(0),
        "gas_multiples": [],
    })

    sui_norm = normalize_coin("0x2::sui::SUI")

    for dig in digests:
        tx_obj = tx_objects.get(dig)
        if not tx_obj:
            continue

        eff = tx_obj.get("effects") or {}
        sender = ((tx_obj.get("sender") or {}).get("address")) or "UNKNOWN"
        gas_input = tx_obj.get("gasInput") or {}
        sponsor = ((gas_input.get("gasSponsor") or {}).get("address")) or "UNKNOWN"

        # Checkpoint & RGP
        cp_obj = eff.get("checkpoint") or {}
        epoch_obj = cp_obj.get("epoch") or {}
        rgp_str = epoch_obj.get("referenceGasPrice", "100")
        rgp = Decimal(rgp_str) if rgp_str else Decimal("100")
        gas_price = Decimal(str(gas_input.get("gasPrice", 100)))
        gas_multiple = gas_price / rgp if rgp > 0 else Decimal(1)
        gas_multiples.append(gas_multiple)

        # Price context for transaction timestamp
        ts_str = eff.get("timestamp") or "UNKNOWN"
        exact_ts = int(datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()) if ts_str != "UNKNOWN" else 0
        tx_prices = prices_by_ts.get(exact_ts, {})

        sui_price_info = tx_prices.get(sui_norm) or daily_fallback.get(sui_norm)
        sui_price_usd = sui_price_info["price"] if sui_price_info else Decimal("1.0942774456985715")

        # Gas USD
        gas_summary = (eff.get("gasEffects") or {}).get("gasSummary") or {}
        comp_cost = Decimal(str(gas_summary.get("computationCost", 0)))
        storage_cost = Decimal(str(gas_summary.get("storageCost", 0)))
        storage_rebate = Decimal(str(gas_summary.get("storageRebate", 0)))
        gas_raw = comp_cost + storage_cost - storage_rebate
        gas_sui = gas_raw / Decimal(10**9)
        gas_usd = gas_sui * sui_price_usd
        tot_gas_usd += gas_usd

        # Balance Changes & Entity Attribution
        changes = parse_json_maybe(eff.get("balanceChangesJson")) or []
        owner_coin = defaultdict(Decimal)
        for bc in changes:
            owner = bc.get("address") or bc.get("owner") or "UNKNOWN"
            if isinstance(owner, dict):
                owner = owner.get("address", "UNKNOWN")
            coin = bc.get("coinType") or bc.get("coin_type") or "UNKNOWN"
            amount = Decimal(str(bc["amount"])) if bc.get("amount") is not None else Decimal(0)
            owner_coin[(owner, coin)] += amount

        recipients = sorted({owner for (owner, _), amount in owner_coin.items() if owner != sender and amount > 0})
        entity = {sender, *recipients}
        if sponsor != "UNKNOWN" and sponsor != sender:
            entity.discard(sponsor)

        actual_entity = recipients[0] if recipients else sender

        net_by_coin = defaultdict(Decimal)
        for (owner, coin), amount in owner_coin.items():
            if owner in entity:
                net_by_coin[coin] += amount

        tx_cashflow_usd = Decimal(0)
        has_unknown_coin = False

        for coin, amount in sorted(net_by_coin.items()):
            norm_c = normalize_coin(coin)
            dec = cached_decimals.get(norm_c)
            mark_info = tx_prices.get(norm_c) or daily_fallback.get(norm_c)

            if mark_info and dec is not None:
                val = (amount / (Decimal(10) ** dec)) * mark_info["price"]
                tx_cashflow_usd += val
            elif mark_info and mark_info.get("decimals") is not None:
                dec = mark_info["decimals"]
                val = (amount / (Decimal(10) ** dec)) * mark_info["price"]
                tx_cashflow_usd += val
            else:
                has_unknown_coin = True

        if has_unknown_coin:
            unpriced_tx_count += 1

        tot_cashflow += tx_cashflow_usd
        if tx_cashflow_usd > Decimal(0):
            pos_tx_count += 1
        if tx_cashflow_usd > Decimal(100):
            gt_100_count += 1
        if tx_cashflow_usd > Decimal(1000):
            gt_1000_count += 1
        if tx_cashflow_usd > max_single:
            max_single = tx_cashflow_usd

        # Record entity group stats
        g = entity_groups[actual_entity]
        g["tx_count"] += 1
        g["cashflow_usd"] += tx_cashflow_usd
        g["gas_usd"] += gas_usd
        g["gas_multiples"].append(gas_multiple)

        tx_records.append({
            "digest": dig,
            "timestamp_utc": ts_str,
            "actual_entity": actual_entity,
            "sender": sender,
            "gas_multiple": gas_multiple,
            "cashflow_usd": tx_cashflow_usd,
            "gas_usd": gas_usd,
            "has_unknown_coin": has_unknown_coin,
        })

    # Step 6: Entity tiering (Top 1-5, Top 6-20, Rest)
    sorted_entities = sorted(entity_groups.items(), key=lambda x: x[1]["cashflow_usd"], reverse=True)
    tier_defs = [
        ("Tier 1 (Top 1-5)", sorted_entities[:5]),
        ("Tier 2 (Top 6-20)", sorted_entities[5:20]),
        ("Tier 3 (Rest)", sorted_entities[20:]),
    ]

    tier_summary = {}
    for t_name, t_items in tier_defs:
        t_tx = sum(item[1]["tx_count"] for item in t_items)
        t_cf = sum(item[1]["cashflow_usd"] for item in t_items)
        t_mults = [m for item in t_items for m in item[1]["gas_multiples"]]
        t_med_mult = statistics.median([float(x) for x in t_mults]) if t_mults else 1.0
        t_share = t_cf / tot_cashflow if tot_cashflow > 0 else Decimal(0)

        tier_summary[t_name] = {
            "entities_count": len(t_items),
            "tx_count": t_tx,
            "cashflow_usd": str(t_cf),
            "share_of_total": float(t_share),
            "median_gas_multiple": round(t_med_mult, 4),
        }

    # Step 7: Gas multiples p50, p90 & distribution
    p50_mult = float(quantile(gas_multiples, 0.5)) if gas_multiples else 1.0
    p90_mult = float(quantile(gas_multiples, 0.9)) if gas_multiples else 1.0

    gas_dist = {
        "count": len(gas_multiples),
        "min": float(min(gas_multiples)) if gas_multiples else 1.0,
        "p10": float(quantile(gas_multiples, 0.1)) if gas_multiples else 1.0,
        "p50": p50_mult,
        "p90": p90_mult,
        "max": float(max(gas_multiples)) if gas_multiples else 1.0,
    }

    # Step 8: Assemble Result
    is_triggered = tot_cashflow > threshold_usd

    result = {
        "date": date_str,
        "threshold_usd": str(threshold_usd),
        "triggered": is_triggered,
        "metrics": {
            "count": tx_count,
            "known_marked_entity_cashflow_usd": str(tot_cashflow),
            "positive_tx": pos_tx_count,
            "gt100": gt_100_count,
            "gt1000": gt_1000_count,
            "max_single_usd": str(max_single),
            "gas_usd": str(tot_gas_usd),
            "unpriced_tx": unpriced_tx_count,
            "gas_multiple_p50": round(p50_mult, 4),
            "gas_multiple_p90": round(p90_mult, 4),
        },
        "entity_tiers": tier_summary,
        "gas_multiple_distribution": gas_dist,
    }

    (day_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    # If triggered, write TRIGGERED.json
    if is_triggered:
        top5_winners = []
        for ent, data in sorted_entities[:5]:
            top5_winners.append({
                "actual_entity": ent,
                "tx_count": data["tx_count"],
                "cashflow_usd": str(data["cashflow_usd"]),
            })

        sorted_txs = sorted(tx_records, key=lambda x: x["cashflow_usd"], reverse=True)
        top3_txs = []
        for tx in sorted_txs[:3]:
            top3_txs.append({
                "digest": tx["digest"],
                "cashflow_usd": str(tx["cashflow_usd"]),
                "gas_multiple": str(tx["gas_multiple"]),
                "timestamp_utc": tx["timestamp_utc"],
            })

        triggered_content = {
            "date": date_str,
            "known_marked_entity_cashflow_usd": str(tot_cashflow),
            "threshold_usd": str(threshold_usd),
            "top5_winners": top5_winners,
            "top3_single_tx": top3_txs,
            "gas_multiple_distribution": gas_dist,
        }
        (day_dir / "TRIGGERED.json").write_text(json.dumps(triggered_content, indent=2) + "\n", encoding="utf-8")

    client.update_sha256sums()
    return result, is_triggered


def parse_args():
    parser = argparse.ArgumentParser(description="NAVI Daily Liquidation Cashflow Trigger")
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    parser.add_argument("--date", default=yesterday, help="Target UTC date YYYY-MM-DD")
    parser.add_argument("--out-dir", default=str(Path(__file__).parent / "out"), help="Output directory")
    parser.add_argument("--threshold-usd", type=float, default=5000.0, help="Cashflow USD trigger threshold")
    parser.add_argument("--max-requests", type=int, default=400, help="Max HTTP requests limit")
    parser.add_argument("--dry-run", action="store_true", help="Dry run mode (do not send notifications)")
    return parser.parse_args()


def main():
    args = parse_args()
    threshold = Decimal(str(args.threshold_usd))
    out_dir = Path(args.out_dir)

    try:
        res, triggered = evaluate_daily_liquidations(
            date_str=args.date,
            out_dir=out_dir,
            threshold_usd=threshold,
            max_requests=args.max_requests,
            dry_run=args.dry_run,
        )
        cf_usd = res["metrics"]["known_marked_entity_cashflow_usd"]
        if triggered:
            print(f"TRIGGERED date={args.date} cashflow_usd={Decimal(cf_usd):.2f}")
        else:
            print(f"NOT_TRIGGERED date={args.date} cashflow_usd={Decimal(cf_usd):.2f}")
        sys.exit(0)
    except GateStopException as e:
        print(f"GATE_STOP reason={e.reason}")
        sys.exit(3)
    except Exception as e:
        print(f"GATE_STOP reason=UNEXPECTED_{type(e).__name__}_{e}")
        sys.exit(3)


if __name__ == "__main__":
    main()
