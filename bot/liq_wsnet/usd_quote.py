"""Bounded unauthenticated ETH/USD spot reference reader; never signs or sends transactions."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen
import fcntl
import hashlib
import json
import os
import time

COINBASE_SPOT_URL = "https://api.coinbase.com/v2/prices/ETH-USD/spot"
SOURCE_ID = "coinbase_app_spot:ETH-USD"


class QuoteError(RuntimeError):
    pass


class CoinbaseEthUsdQuoteProvider:
    """Refresh a pinned local quote record from Coinbase's public spot endpoint."""
    def __init__(self, quote_path: Path, *, max_age_s: float = 60.0,
                 refresh_interval_s: float = 35.0, max_deviation_pct: float = 5.0,
                 anchor_price: Decimal | str = "0", opener: Callable[..., Any] = urlopen,
                 clock: Callable[[], float] = time.time, timeout_s: float = 3.0):
        self.path = quote_path
        self.max_age_s = float(max_age_s)
        self.refresh_interval_s = float(refresh_interval_s)
        self.max_deviation_pct = Decimal(str(max_deviation_pct))
        self.anchor_price = Decimal(str(anchor_price))
        self.opener, self.clock, self.timeout_s = opener, clock, timeout_s
        if (not self.path.is_absolute() or not 0 < self.refresh_interval_s <= 45
                or self.refresh_interval_s < 30 or not 0 < self.max_age_s <= 60
                or not Decimal(0) < self.max_deviation_pct <= Decimal(25)):
            raise QuoteError("quote refresh bounds or destination are invalid")

    def _read(self) -> dict[str, Any] | None:
        try:
            raw = self.path.read_bytes()
            row = json.loads(raw)
            stamp = float(row["timestamp"])
            price = Decimal(str(row["price"]))
            body = row["raw_response_body"]
            body_bytes = body.encode("utf-8")
            source = json.loads(body)
            source_data = source.get("data") if isinstance(source, dict) else None
            if not isinstance(source_data, dict):
                return None
            source_price = Decimal(str(source_data["amount"]))
            now = self.clock()
            if (row.get("schema") != "liq-usd-quote-v1" or row.get("source_id") != SOURCE_ID
                    or row.get("basis") != "USD_REFERENCE" or not price.is_finite() or price <= 0
                    or source_data.get("currency") != "USD" or source_price != price
                    or abs(float(row["fetched_at"]) - stamp) > 0.001
                    or len(body_bytes) > 64_000
                    or hashlib.sha256(body_bytes).hexdigest() != row.get("raw_response_sha256")
                    or not 0 <= now - stamp <= self.max_age_s):
                return None
            return {**row, "age_s": now - stamp,
                    "record_sha256": hashlib.sha256(raw).hexdigest()}
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, InvalidOperation):
            return None

    def refresh(self) -> dict[str, Any]:
        fresh = self._read()
        if fresh is not None and self.clock() - float(fresh.get("fetched_at", 0)) < self.refresh_interval_s:
            return fresh
        lock_path = self.path.with_name(self.path.name + ".refresh.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            fresh = self._read()
            if fresh is not None and self.clock() - float(fresh.get("fetched_at", 0)) < self.refresh_interval_s:
                return fresh
            req = Request(COINBASE_SPOT_URL, headers={"Accept": "application/json",
                          "User-Agent": "liq-wsnet-operator/1.0"}, method="GET")
            try:
                with self.opener(req, timeout=self.timeout_s) as response:
                    raw = response.read()
                    status = getattr(response, "status", 200)
                    final_url = response.geturl() if hasattr(response, "geturl") else COINBASE_SPOT_URL
                if status != 200 or final_url != COINBASE_SPOT_URL:
                    raise QuoteError("Coinbase spot endpoint returned non-200 or redirected")
                if len(raw) > 64_000:
                    raise QuoteError("Coinbase spot response exceeded the size limit")
                body = json.loads(raw)
                data = body["data"]
                price = Decimal(str(data["amount"]))
                currency = data["currency"]
            except QuoteError:
                raise
            except Exception as exc:
                raise QuoteError(f"Coinbase spot unavailable ({type(exc).__name__})") from None
            now = self.clock()  # local TLS response-receive time; body has no timestamp field
            if not price.is_finite() or price <= 0 or currency != "USD":
                raise QuoteError("Coinbase ETH-USD spot quote is malformed or has invalid units")
            prior_price = Decimal(str(fresh["price"])) if fresh else self.anchor_price
            if prior_price > 0:
                change_pct = abs(price - prior_price) / prior_price * Decimal(100)
                if change_pct > self.max_deviation_pct:
                    raise QuoteError("Coinbase ETH-USD quote exceeded approved deviation bound")
            row = {"schema": "liq-usd-quote-v1", "source_id": SOURCE_ID,
                   "basis": "USD_REFERENCE", "price": str(price), "timestamp": now,
                   "fetched_at": now, "raw_response_body": raw.decode("utf-8"),
                   "raw_response_sha256": hashlib.sha256(raw).hexdigest()}
            encoded = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.path.with_name(self.path.name + ".pending")
            temp_path.write_bytes(encoded)
            os.replace(temp_path, self.path)
            return {**row, "age_s": 0.0,
                    "record_sha256": hashlib.sha256(encoded).hexdigest()}
