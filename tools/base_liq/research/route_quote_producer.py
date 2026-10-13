#!/usr/bin/env python3
"""Read-only periodic C112 route quotes over the C112c2r2 venue/route set."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eth_utils import keccak
try:
    from research.runtime_market_registry import ADDRESS_RE, load_runtime_markets
    from research import host_rpc_guard
except ModuleNotFoundError:  # Allow direct execution from this directory as well as via runner.
    from runtime_market_registry import ADDRESS_RE, load_runtime_markets
    import host_rpc_guard

CHAIN_ID = 8453
UNI_FACTORY = "0x33128a8fC17869897dcE68Ed026d694621f6FDfD"
UNI_QUOTER = "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
SLIP_FACTORY = "0x5e7BB104d84c7CB9B682AaC2F3d509f5F406809A"
SLIP_QUOTER = "0x254cF9E1E6e233aa1AC962CB9B05b2cfeAaE15b0"
AERO_ROUTER = "0xcF77a3Ba9A5CA399B7c97c74d54e5b1Beb874E43"
AERO_FACTORY = "0x420DD381b31aEf6683db6B902084cB0FFECe40Da"
WETH = "0x4200000000000000000000000000000000000006"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
UNI_FEES = (100, 500, 3000, 10000)
SLIP_TICK_SPACINGS = (1, 50, 100, 200, 2000)
INTERMEDIATES = (("WETH", WETH), ("USDC", USDC))
HTTP_UA = "c112-opportunity-quoter/1.0"
ZERO = "0x" + "00" * 20
ID_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")

try:
    from research.host_rpc_guard import GateTrip
except ImportError:
    try:
        from host_rpc_guard import GateTrip
    except ImportError:
        class GateTrip(RuntimeError):
            """Permanent stop required by the external connection gate."""


class RpcFailure(RuntimeError):
    pass


class RpcTimeout(RpcFailure):
    """Diagnosed RPC request timeout (e.g. HTTP 408) allowing bounded chunk split or group skip."""
    pass


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def addr_word(address: str) -> bytes:
    if not ADDRESS_RE.fullmatch(str(address)):
        raise ValueError(f"invalid EVM address: {address}")
    return bytes(12) + bytes.fromhex(address[2:])


def uint_word(value: int) -> bytes:
    if value < 0 or value >= 2**256:
        raise ValueError("ABI uint256 out of range")
    return value.to_bytes(32, "big")


def hex_data(data: bytes) -> str:
    return "0x" + data.hex()


def word(data: bytes, index: int) -> int:
    start = index * 32
    if len(data) < start + 32:
        raise ValueError("ABI return data is truncated")
    return int.from_bytes(data[start:start + 32], "big")


def decode_address(value: str) -> str | None:
    raw = bytes.fromhex(value.removeprefix("0x"))
    if len(raw) < 32:
        raise ValueError("short address response")
    address = "0x" + raw[-20:].hex()
    return None if address.lower() == ZERO else address


def decode_uint(value: str) -> int:
    return word(bytes.fromhex(value.removeprefix("0x")), 0)


def decode_array(value: str) -> list[int]:
    raw = bytes.fromhex(value.removeprefix("0x"))
    offset = word(raw, 0)
    size = word(raw, offset // 32)
    if size < 1 or len(raw) < offset + 32 * (size + 1):
        raise ValueError("bad uint256[] return data")
    return [int.from_bytes(raw[offset + 32 * (i + 1):offset + 32 * (i + 2)], "big") for i in range(size)]


def decode_symbol(value: str) -> str:
    raw = bytes.fromhex(value.removeprefix("0x"))
    if len(raw) < 32:
        raise ValueError("short symbol response")
    offset = int.from_bytes(raw[:32], "big")
    if offset % 32 == 0 and offset + 32 <= len(raw):
        length = int.from_bytes(raw[offset:offset + 32], "big")
        if 0 < length <= len(raw) - offset - 32:
            return raw[offset + 32:offset + 32 + length].decode("utf-8").strip("\x00 ")
    return raw[:32].rstrip(b"\x00").decode("utf-8").strip()


def encode_uni_single(token_in: str, token_out: str, amount: int, fee: int) -> bytes:
    sig = selector("quoteExactInputSingle((address,address,uint256,uint24,uint160))")
    return sig + addr_word(token_in) + addr_word(token_out) + uint_word(amount) + uint_word(fee) + uint_word(0)


def encode_slip_single(token_in: str, token_out: str, amount: int, spacing: int) -> bytes:
    sig = selector("quoteExactInputSingle((address,address,uint256,int24,uint160))")
    return sig + addr_word(token_in) + addr_word(token_out) + uint_word(amount) + uint_word(spacing) + uint_word(0)


def encode_path_quote(signature: str, token_path: list[str], params: list[int], amount: int) -> bytes:
    # V3-compatible path: token(20) + fee/tickSpacing(3) + token(20) ...
    path = bytearray.fromhex(token_path[0][2:])
    for param, token in zip(params, token_path[1:]):
        path.extend(int(param).to_bytes(3, "big"))
        path.extend(bytes.fromhex(token[2:]))
    return selector(signature) + uint_word(64) + uint_word(amount) + uint_word(len(path)) + bytes(path) + bytes((-len(path)) % 32)


def encode_aero_routes(routes: list[tuple[str, str, bool, str]], amount: int) -> bytes:
    body = b"".join(addr_word(a) + addr_word(b) + uint_word(int(stable)) + addr_word(factory)
                    for a, b, stable, factory in routes)
    return selector("getAmountsOut(uint256,(address,address,bool,address)[])") + uint_word(amount) + uint_word(64) + uint_word(len(routes)) + body


class SerializedRpc:
    def __init__(self, url: str, max_rps: float = 3.0, timeout_s: float = 12.0):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("RPC URL must be HTTPS without embedded credentials")
        if not 0 < max_rps <= 3:
            raise ValueError("max_rps must be in (0, 3]")
        self.url = url
        # Small guard margin avoids a fourth request landing at a sliding-window edge.
        self.min_gap = 1.0 / max_rps + 0.005
        self.timeout_s = timeout_s
        self.lock = threading.Lock()
        self.last_start = 0.0
        self.active = 0
        self.max_active = 0
        self.seq = 0

    def request(self, method: str, params: list[Any]) -> Any:
        with self.lock:
            wait = self.min_gap - (time.monotonic() - self.last_start)
            if wait > 0:
                time.sleep(wait)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            if self.active > 1:
                self.active -= 1
                raise GateTrip("connection gate concurrency exceeded one")
            self.last_start = time.monotonic()
            self.seq += 1
            payload = json.dumps({"jsonrpc": "2.0", "id": self.seq,
                                  "method": method, "params": params}).encode()
            request = urllib.request.Request(self.url, payload,
                {"Content-Type": "application/json", "User-Agent": HTTP_UA})
            try:
                with host_rpc_guard.acquire(self.url):
                    with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                        result = json.loads(response.read())
            except host_rpc_guard.HostBanned as exc:
                raise GateTrip(f"Host banned: {exc}") from exc
            except urllib.error.HTTPError as exc:
                if host_rpc_guard.is_rate_limit_error(exc):
                    host_rpc_guard.report_rate_limit(self.url, reason=f"HTTP {exc.code} rate limit")
                if exc.code == 403:
                    raise RpcFailure(f"HTTP 403 Forbidden; archive query rejected by {self.url}")
                if exc.code == 408:
                    raise RpcTimeout(f"HTTP 408 Request Timeout; query timed out on {self.url}")
                if 400 <= exc.code < 500:
                    raise GateTrip(f"HTTP {exc.code}; stopped without retry") from None
                raise RpcFailure(f"HTTP {exc.code}; request stopped") from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise RpcFailure(f"transport failure: {type(exc).__name__}") from None
            finally:
                self.active -= 1
        if not isinstance(result, dict):
            raise RpcFailure("non-object JSON-RPC response")
        if "error" in result:
            error = result["error"]
            message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
            lowered = message.lower()
            if host_rpc_guard.is_rate_limit_error(error) or any(term in lowered for term in ("429", "rate limit", "too many requests", "throttl")):
                host_rpc_guard.report_rate_limit(self.url, reason=f"RPC rate limit: {message[:100]}")
                raise GateTrip("RPC provider rate limit; stopped without retry")
            if "408" in lowered or "request timeout" in lowered or "query timed out" in lowered:
                raise RpcTimeout(f"JSON-RPC 408 timeout for {method}: {message[:180]}")
            safe_message = message.replace(self.url, "<RPC_URL>")
            raise RpcFailure(f"JSON-RPC error for {method}: {safe_message[:180]}")
        return result.get("result")


class QuoteProducer:
    def __init__(self, rpc: SerializedRpc, runtime_dir: Path, registry_out: Path,
                 quotes_out: Path, pool_cache_path: Path, amount_raw_override: int | None = None,
                 pool_ttl_s: int = 86400):
        self.rpc, self.runtime_dir = rpc, runtime_dir
        self.registry_out, self.quotes_out, self.pool_cache_path = registry_out, quotes_out, pool_cache_path
        self.amount_raw_override, self.pool_ttl_s = amount_raw_override, pool_ttl_s
        self.pool_cache: dict[str, dict[str, Any]] = {}
        try:
            cached = json.loads(pool_cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                self.pool_cache = cached
        except FileNotFoundError:
            pass
        self.code_cache: dict[str, bool] = {}
        self.symbol_cache: dict[str, str] = {}
        self.decimals_cache: dict[str, int] = {}
        self.slip_verified: bool | None = None

    def call(self, to: str, data: bytes, block_tag: str, context: str) -> tuple[int | None, str | None]:
        try:
            raw = self.rpc.request("eth_call", [{"to": to, "data": hex_data(data)}, block_tag])
            if not isinstance(raw, str) or not raw.startswith("0x"):
                return None, "bad_return"
            return decode_uint(raw), None
        except GateTrip:
            raise
        except RpcFailure as exc:
            message = str(exc)
            if "JSON-RPC error" in message:
                return None, f"revert:{message[:160]}"
            raise
        except (ValueError, OverflowError) as exc:
            return None, f"decode:{type(exc).__name__}"

    def rpc_required(self, method: str, params: list[Any]) -> Any:
        return self.rpc.request(method, params)

    def has_code(self, address: str) -> bool:
        key = address.lower()
        if key not in self.code_cache:
            value = self.rpc_required("eth_getCode", [address, "latest"])
            self.code_cache[key] = isinstance(value, str) and len(value) > 2
        return self.code_cache[key]

    def token_symbol(self, token: str, block_tag: str) -> str:
        key = token.lower()
        if key not in self.symbol_cache:
            raw = self.rpc_required("eth_call", [{"to": token, "data": hex_data(selector("symbol()"))}, block_tag])
            self.symbol_cache[key] = decode_symbol(raw)
        return self.symbol_cache[key]

    def token_decimals(self, token: str, block_tag: str) -> int:
        key = token.lower()
        if key not in self.decimals_cache:
            raw = self.rpc_required("eth_call", [{"to": token, "data": hex_data(selector("decimals()"))}, block_tag])
            decimals = decode_uint(raw)
            if not 0 <= decimals <= 36:
                raise RpcFailure(f"token decimals outside supported range for {token}")
            self.decimals_cache[key] = decimals
        return self.decimals_cache[key]

    def get_pool(self, venue: str, token_a: str, token_b: str, param: int, block_tag: str) -> str | None:
        a, b = sorted((token_a.lower(), token_b.lower()))
        key = f"{venue}:{a}:{b}:{param}"
        now = time.time()
        cached = self.pool_cache.get(key)
        if cached and now - float(cached.get("checked_at", 0)) < self.pool_ttl_s:
            return cached.get("pool")
        if venue == "uni":
            factory, signature, words = UNI_FACTORY, "getPool(address,address,uint24)", addr_word(a) + addr_word(b) + uint_word(param)
        elif venue == "slip":
            factory, signature, words = SLIP_FACTORY, "getPool(address,address,int24)", addr_word(a) + addr_word(b) + uint_word(param)
        else:
            factory, signature, words = AERO_FACTORY, "getPool(address,address,bool)", addr_word(a) + addr_word(b) + uint_word(param)
        try:
            raw = self.rpc_required("eth_call", [{"to": factory,
                "data": hex_data(selector(signature) + words)}, block_tag])
            pool = decode_address(raw)
        except GateTrip:
            raise
        except RpcFailure as exc:
            if "JSON-RPC error" not in str(exc):
                raise
            pool = None
        except ValueError:
            pool = None
        self.pool_cache[key] = {"pool": pool, "checked_at": now}
        return pool

    def pool_token0(self, pool: str, block_tag: str) -> str:
        raw = self.rpc_required("eth_call", [{"to": pool,
            "data": hex_data(selector("token0()"))}, block_tag])
        value = decode_address(raw)
        if value is None:
            raise RpcFailure("pool token0() returned zero")
        return value

    def quote_uni_single(self, token_in: str, token_out: str, amount: int, fee: int,
                         block_tag: str) -> int | None:
        out, _ = self.call(UNI_QUOTER, encode_uni_single(token_in, token_out, amount, fee), block_tag, "uni_single")
        return out if out and out > 0 else None

    def quote_slip_single(self, token_in: str, token_out: str, amount: int, spacing: int,
                          block_tag: str) -> int | None:
        out, _ = self.call(SLIP_QUOTER, encode_slip_single(token_in, token_out, amount, spacing), block_tag, "slip_single")
        return out if out and out > 0 else None

    def quote_path(self, quoter: str, signature: str, tokens: list[str], params: list[int],
                   amount: int, block_tag: str) -> int | None:
        call_data = encode_path_quote(signature, tokens, params, amount)
        try:
            raw = self.rpc_required("eth_call", [{"to": quoter, "data": hex_data(call_data)}, block_tag])
            value = decode_uint(raw)
            return value if value > 0 else None
        except GateTrip:
            raise
        except RpcFailure as exc:
            if "JSON-RPC error" not in str(exc):
                raise
            return None
        except ValueError:
            return None

    def quote_aero(self, routes: list[tuple[str, str, bool, str]], amount: int,
                   block_tag: str) -> list[int] | None:
        try:
            raw = self.rpc_required("eth_call", [{"to": AERO_ROUTER,
                "data": hex_data(encode_aero_routes(routes, amount))}, block_tag])
            values = decode_array(raw)
            return values if values and values[-1] > 0 else None
        except GateTrip:
            raise
        except RpcFailure as exc:
            if "JSON-RPC error" not in str(exc):
                raise
            return None
        except ValueError:
            return None

    def verify_slipstream(self, block_tag: str) -> tuple[bool, str | None]:
        if self.slip_verified is not None:
            return self.slip_verified, None if self.slip_verified else "quoter/factory verification failed"
        try:
            if not self.has_code(SLIP_FACTORY) or not self.has_code(SLIP_QUOTER):
                self.slip_verified = False
                return False, "empty code at CLFactory or QuoterV2"
            found = False
            for spacing in SLIP_TICK_SPACINGS:
                pool = self.get_pool("slip", WETH, USDC, spacing, block_tag)
                if pool and self.quote_slip_single(WETH, USDC, 10**18, spacing, block_tag):
                    found = True
                    break
            if not found:
                self.slip_verified = False
                return False, "no quotable WETH/USDC Slipstream pool"
            try:
                factory_return = self.rpc_required("eth_call", [{"to": SLIP_QUOTER,
                    "data": hex_data(selector("factory()"))}, block_tag])
                qfactory = decode_address(factory_return)
                if qfactory and qfactory.lower() != SLIP_FACTORY.lower():
                    self.slip_verified = False
                    return False, "Slipstream QuoterV2.factory mismatch"
            except GateTrip:
                raise
            except (RpcFailure, ValueError):
                pass  # Some deployed QuoterV2 variants omit factory().
            self.slip_verified = True
            return True, None
        except GateTrip:
            raise
        except RpcFailure as exc:
            if "JSON-RPC error" not in str(exc):
                raise
            self.slip_verified = False
            return False, str(exc)[:180]

    def discover_registry(self, block_tag: str) -> tuple[dict[str, Any], dict[str, int]]:
        runtime_markets, heartbeat_count = load_runtime_markets(self.runtime_dir)
        entries: list[dict[str, Any]] = []
        counters = {"runtime_markets": len(runtime_markets), "whitelisted_loan_markets": 0,
                    "unknown_loan_symbol": 0, "metadata_errors": 0,
                    "heartbeat_markets_tracked": heartbeat_count or 0}
        for market_id, raw in sorted(runtime_markets.items()):
            loan_token = str(raw["loan_token"])
            collateral_token = str(raw["collateral_token"])
            try:
                loan_symbol = self.token_symbol(loan_token, block_tag)
                if loan_symbol.lower() not in {"usdc", "weth", "eurc", "cbbtc"}:
                    continue
                collateral_symbol = self.token_symbol(collateral_token, block_tag)
                collateral_decimals = self.token_decimals(collateral_token, block_tag)
                loan_decimals = self.token_decimals(loan_token, block_tag)
                if self.amount_raw_override is not None:
                    quote_amount = self.amount_raw_override
                    quote_source = "CLI --quote-amount-raw override"
                else:
                    quote_amount = 10**collateral_decimals
                    quote_source = "one whole collateral token reference size; not liquidation sizing"
                params = {**raw, "loan_token_symbol": loan_symbol, "loan_token_decimals": loan_decimals,
                          "collateral_token_symbol": collateral_symbol, "collateral_token_decimals": collateral_decimals}
                entries.append({"market_id": market_id, "market_params": params,
                    "collateral_policy": {"verified_contract": None, "fee_on_transfer": None,
                        "rebasing": None, "pausable_or_blacklist": None, "upgradeable_proxy": None,
                        "transfer_hooks": None, "oracle_type": None, "tier": None},
                    "review_status": "pending", "s0_shadow_allowed": True, "s1_eligible": False,
                    "quote_amount_raw": str(quote_amount), "quote_amount_source": quote_source,
                    "review_evidence": {}})
                counters["whitelisted_loan_markets"] += 1
            except GateTrip:
                raise
            except RpcFailure as exc:
                if "JSON-RPC error" not in str(exc):
                    raise
                counters["metadata_errors"] += 1
                if loan_token.lower() not in self.symbol_cache:
                    counters["unknown_loan_symbol"] += 1
            except (ValueError, UnicodeDecodeError):
                counters["metadata_errors"] += 1
                if loan_token.lower() not in self.symbol_cache:
                    counters["unknown_loan_symbol"] += 1
        if not entries:
            raise ValueError("runtime scan found no markets with a readable whitelisted loan-token symbol")
        registry = {"schema_version": 2, "chain_id": CHAIN_ID, "review_status": "pending",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "runtime_dir": str(self.runtime_dir), "runtime_market_count": len(runtime_markets),
            "heartbeat_markets_tracked": heartbeat_count, "markets": entries}
        return registry, counters

    def _route(self, kind: str, pool: str, token_in: str, token_out: str,
               amount_out: int) -> dict[str, Any]:
        token0 = self.pool_token0(pool, self.current_block_tag)
        return {"kind": kind, "pool": pool, "zero_for_one": token_in.lower() == token0.lower(),
                "min_out": amount_out}

    def quote_pair(self, market: dict[str, Any], block_tag: str) -> dict[str, Any]:
        mp = market["market_params"]
        token_in, token_out = mp["collateral_token"], mp["loan_token"]
        amount = int(market["quote_amount_raw"])
        candidates: list[dict[str, Any]] = []

        def add(venue: str, path: list[str], pools: list[str], hop_outputs: list[int] | None,
                params: list[int] | None = None) -> None:
            if not hop_outputs or len(hop_outputs) != len(pools) or any(value <= 0 for value in hop_outputs):
                return
            out = hop_outputs[-1]
            if venue == "aero_v2":
                kind = "AERO_V2"
            else:
                kind = "UNIV3_ABI"
            candidates.append({"venue": venue, "amount_out_raw": str(out),
                "pool_addresses": pools, "pool_parameters": params or [],
                "_token_path": path, "_hop_outputs": hop_outputs, "_kind": kind})

        # Uniswap V3: direct and every existing fee-pair route via WETH and USDC.
        if self.has_code(UNI_FACTORY) and self.has_code(UNI_QUOTER):
            for fee in UNI_FEES:
                pool = self.get_pool("uni", token_in, token_out, fee, block_tag)
                if pool:
                    out = self.quote_uni_single(token_in, token_out, amount, fee, block_tag)
                    add("univ3", [token_in, token_out], [pool], [out] if out else None, [fee])
            for _name, middle in INTERMEDIATES:
                if middle.lower() in (token_in.lower(), token_out.lower()):
                    continue
                first = {fee: self.get_pool("uni", token_in, middle, fee, block_tag) for fee in UNI_FEES}
                second = {fee: self.get_pool("uni", middle, token_out, fee, block_tag) for fee in UNI_FEES}
                for f1 in UNI_FEES:
                    for f2 in UNI_FEES:
                        if first[f1] and second[f2]:
                            out = self.quote_path(UNI_QUOTER,
                                "quoteExactInput(bytes,uint256)", [token_in, middle, token_out], [f1, f2], amount, block_tag)
                            first_out = self.quote_uni_single(token_in, middle, amount, f1, block_tag)
                            add("univ3", [token_in, middle, token_out], [first[f1], second[f2]],
                                [first_out, out] if first_out and out else None, [f1, f2])

        # Aerodrome Slipstream CL: verify deployed QuoterV2 + CLFactory before use.
        slip_ok, _reason = self.verify_slipstream(block_tag)
        if slip_ok:
            for spacing in SLIP_TICK_SPACINGS:
                pool = self.get_pool("slip", token_in, token_out, spacing, block_tag)
                if pool:
                    out = self.quote_slip_single(token_in, token_out, amount, spacing, block_tag)
                    add("slipstream", [token_in, token_out], [pool], [out] if out else None, [spacing])
            for _name, middle in INTERMEDIATES:
                if middle.lower() in (token_in.lower(), token_out.lower()):
                    continue
                first = {ts: self.get_pool("slip", token_in, middle, ts, block_tag) for ts in SLIP_TICK_SPACINGS}
                second = {ts: self.get_pool("slip", middle, token_out, ts, block_tag) for ts in SLIP_TICK_SPACINGS}
                for t1 in SLIP_TICK_SPACINGS:
                    for t2 in SLIP_TICK_SPACINGS:
                        if first[t1] and second[t2]:
                            out = self.quote_path(SLIP_QUOTER,
                                "quoteExactInput(bytes,uint256)", [token_in, middle, token_out], [t1, t2], amount, block_tag)
                            first_out = self.quote_slip_single(token_in, middle, amount, t1, block_tag)
                            add("slipstream", [token_in, middle, token_out], [first[t1], second[t2]],
                                [first_out, out] if first_out and out else None, [t1, t2])

        # Aerodrome V2: direct and all stable/volatile combinations over one or two hops.
        if self.has_code(AERO_ROUTER) and self.has_code(AERO_FACTORY):
            for stable in (False, True):
                pool = self.get_pool("aero", token_in, token_out, int(stable), block_tag)
                if pool:
                    routes = [(token_in, token_out, stable, AERO_FACTORY)]
                    amounts = self.quote_aero(routes, amount, block_tag)
                    add("aero_v2", [token_in, token_out], [pool], amounts[1:] if amounts else None, [int(stable)])
            for _name, middle in INTERMEDIATES:
                if middle.lower() in (token_in.lower(), token_out.lower()):
                    continue
                first = {s: self.get_pool("aero", token_in, middle, s, block_tag) for s in (0, 1)}
                second = {s: self.get_pool("aero", middle, token_out, s, block_tag) for s in (0, 1)}
                for s1 in (0, 1):
                    for s2 in (0, 1):
                        if first[s1] and second[s2]:
                            routes = [(token_in, middle, bool(s1), AERO_FACTORY),
                                      (middle, token_out, bool(s2), AERO_FACTORY)]
                            amounts = self.quote_aero(routes, amount, block_tag)
                            add("aero_v2", [token_in, middle, token_out], [first[s1], second[s2]],
                                amounts[1:] if amounts else None, [s1, s2])

        best = max(candidates, key=lambda row: int(row["amount_out_raw"])) if candidates else None
        best_route = None
        if best:
            best_route = [self._route(best["_kind"], pool, best["_token_path"][i],
                best["_token_path"][i + 1], best["_hop_outputs"][i])
                for i, pool in enumerate(best["pool_addresses"])]
        for candidate in candidates:
            for key in ("_token_path", "_hop_outputs", "_kind"):
                candidate.pop(key, None)
        return {"market_id": market["market_id"], "market_params": mp,
            "quote_block": self.current_block_number, "head_block": self.current_block_number,
            "quoted_at_utc": datetime.now(timezone.utc).isoformat(),
            "amount_in_raw": str(amount), "amount_in_scope": market["quote_amount_source"],
            "amount_out_raw": best["amount_out_raw"] if best else None,
            "route": best_route,
            "best_venue": best["venue"] if best else None,
            "best_pools": best["pool_addresses"] if best else [],
            "candidate_quotes": candidates,
            "quote_status": "quoted" if best else "no_route_quote",
            "slipstream_verified": bool(slip_ok)}

    def cycle(self) -> dict[str, Any]:
        chain = self.rpc_required("eth_chainId", [])
        if int(chain, 16) != CHAIN_ID:
            raise RpcFailure("configured RPC is not Base chain_id 8453")
        self.current_block_number = int(self.rpc_required("eth_blockNumber", []), 16)
        self.current_block_tag = hex(self.current_block_number)
        registry, counters = self.discover_registry(self.current_block_tag)
        self.registry_out.parent.mkdir(parents=True, exist_ok=True)
        self.registry_out.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rows: list[dict[str, Any]] = []
        errors = 0
        pair_quotes: dict[tuple[str, str, str], dict[str, Any]] = {}
        for market in registry["markets"]:
            try:
                mp = market["market_params"]
                pair_key = (mp["collateral_token"].lower(), mp["loan_token"].lower(),
                            str(market["quote_amount_raw"]))
                if pair_key not in pair_quotes:
                    pair_quotes[pair_key] = self.quote_pair(market, self.current_block_tag)
                row = dict(pair_quotes[pair_key])
                row["market_id"] = market["market_id"]
                row["market_params"] = mp
                rows.append(row)
                errors += int(row["quote_status"] != "quoted")
            except GateTrip:
                raise
            except RpcFailure:
                raise
            except Exception as exc:
                rows.append({"market_id": market["market_id"], "quote_block": self.current_block_number,
                    "quote_status": "error", "error_type": type(exc).__name__})
                errors += 1
        self.quotes_out.parent.mkdir(parents=True, exist_ok=True)
        with self.quotes_out.open("a", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        self.pool_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.pool_cache_path.write_text(json.dumps(self.pool_cache, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
        return {"status": "complete", **counters, "quote_rows": len(rows),
            "quoted_rows": sum(1 for row in rows if row.get("quote_status") == "quoted"),
            "unquoted_rows": errors, "block": self.current_block_number,
            "registry_out": str(self.registry_out), "quotes_out": str(self.quotes_out),
            "gate_max_concurrency": self.rpc.max_active, "gate_max_rps": round(1 / self.rpc.min_gap, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-dir", type=Path,
        default=Path.home() / "base/c112/run_7d/runtime")
    parser.add_argument("--registry-output", type=Path,
        default=Path.home() / "base/c112/opportunities/collateral_registry.json")
    parser.add_argument("--quotes-output", type=Path,
        default=Path.home() / "base/c112/route_quotes.jsonl")
    parser.add_argument("--pool-cache", type=Path,
        default=Path.home() / "base/c112/opportunities/pool_cache.json")
    parser.add_argument("--interval-s", type=int, default=1800)
    parser.add_argument("--max-rps", type=float, default=3.0)
    parser.add_argument("--quote-amount-raw", type=int, default=None,
        help="optional identical raw collateral amount for every market; default is one whole collateral token")
    parser.add_argument("--once", action="store_true", help="run one refresh cycle then exit")
    args = parser.parse_args()
    url = os.environ.get("C112_PUBLIC_RPC_URL", "")
    if not url:
        print(json.dumps({"status": "blocked", "reason": "C112_PUBLIC_RPC_URL is required", "network_access": False}))
        return 2
    if args.interval_s < 60:
        parser.error("--interval-s must be at least 60 seconds")
    producer = QuoteProducer(SerializedRpc(url, args.max_rps), args.runtime_dir,
        args.registry_output, args.quotes_output, args.pool_cache, args.quote_amount_raw)
    while True:
        started = time.monotonic()
        try:
            result = producer.cycle()
        except GateTrip as exc:
            print(json.dumps({"status": "stopped_connection_gate", "reason": str(exc),
                              "no_retry": True, "network_access": True}), flush=True)
            return 3
        except (FileNotFoundError, ValueError, RpcFailure) as exc:
            print(json.dumps({"status": "stopped_error", "reason": str(exc)[:240],
                              "no_fallback": True}, sort_keys=True), flush=True)
            return 4
        print(json.dumps(result, sort_keys=True), flush=True)
        if args.once:
            return 0
        time.sleep(max(0.0, args.interval_s - (time.monotonic() - started)))


if __name__ == "__main__":
    raise SystemExit(main())
