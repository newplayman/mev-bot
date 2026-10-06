#!/usr/bin/env python3
"""
tools/chain_census/onchain_quoter.py: read-only on-chain exact round-trip quote side-channel.

Follows the engine's record-all decisions.jsonl and, for the signal classes the engine cannot price
(hooked V4 pools, non-standard AMMs whose window failed to initialise, unverified fees, search cap hits),
runs an exact two-leg eth_call round trip through contracts/UniversalOpportunityQuoter.sol
(`quoteLeg`, injected by state override at 0x...4663, every call pinned to ONE head block).  Hooks really
execute inside eth_call, so the result is exact.  A control sample of engine-priced signals is quoted too and
compared with the engine (report.py section).

Direction: engine direction is honoured -- leg 1 buys the non-quote token in the CHEAP pool with the quote token,
leg 2 sells it in the EXPENSIVE pool.  quoteRoundtripUniversal is NOT used because it returns only the best of both
directions and would hide the engine-direction result; the two quoteLeg calls are exactly what it does per direction.

Safety: only eth_call (with state override), eth_blockNumber, eth_getBlockByNumber.  No signing, no sending.
Rate limit (token bucket), quiet file, pause file, node-lag auto pause, stop file.  "Quote token" below is the priced
token (WETH / USDG / USDC) the round trip starts and ends in (the spec calls it the base coin).  All amounts are
theoretical values, never extrapolated.
"""

from __future__ import annotations

import argparse
import glob as globmod
import gzip
import hashlib
import json
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.exact_roundtrip import (  # noqa: E402  (reused: state-override address, token constants, selector hash)
    POOL_WETH_USDG, STATE_OVERRIDE_ADDR, USDC_ADDR, USDG_ADDR, WETH_ADDR, calc_selector)
from tools.chain_census.episodes import parse_float  # noqa: E402
from tools.chain_census import health_watch  # noqa: E402
from tools.stock_token_radar_engine import MEDIAN_GAS_USED  # noqa: E402  (engine gas assumption, line 105)

ZERO_ADDR = "0x" + "0" * 40
DECIMALS = {WETH_ADDR: 18, USDG_ADDR: 6, USDC_ADDR: 6}
QUOTE_PRIORITY = (USDG_ADDR, USDC_ADDR, WETH_ADDR)       # when both tokens of a pair are priceable
ALLOWED_METHODS = frozenset({"eth_call", "eth_blockNumber", "eth_getBlockByNumber"})
SEL_SLOT0 = "0x3850c7bd"

CAT_HOOKED = "HOOKED"
CAT_NOT_INIT = "NOT_INIT"
CAT_FEE = "FEE_UNVERIFIED"
CAT_ITER_CAP = "ITER_CAP"
CAT_CONTROL = "CONTROL"
CATEGORIES = (CAT_HOOKED, CAT_NOT_INIT, CAT_FEE, CAT_ITER_CAP, CAT_CONTROL)

ST_QUOTED, ST_ERROR, ST_STALE, ST_UNPRICED = "QUOTED", "ERROR", "STALE", "UNPRICED"
ST_HEAD_BEHIND = "HEAD_BEHIND_SIGNAL"
ST_MISMATCH = "POOLKEY_MISMATCH"
ST_RATE, ST_PAUSED_LAG, ST_PAUSED_FILE, ST_DUP = "RATE_LIMITED", "PAUSED_LAG", "PAUSED_FILE", "DUP"
ROW_STATUSES = (ST_QUOTED, ST_ERROR, ST_STALE, ST_UNPRICED, ST_HEAD_BEHIND)
ALL_STATUSES = (ST_QUOTED, ST_ERROR, ST_STALE, ST_UNPRICED, ST_MISMATCH, ST_RATE, ST_PAUSED_LAG, ST_PAUSED_FILE, ST_DUP)


# ----------------------------------------------------------------------------- selection
def classify_signal(sig: Dict[str, Any]) -> Optional[str]:
    """Non-control category of a signal the engine could not price, else None."""
    wb = sig.get("would_block") or []
    if sig.get("gate_outcome") == "signals_skipped_hooked" or "V4_HOOKS_NONZERO" in wb or sig.get("hook_unmodeled"):
        return CAT_HOOKED
    est = sig.get("estimate")
    if isinstance(est, dict) and est.get("ok") is False:
        reason = str(est.get("reason") or "")
        if reason.startswith("LOCAL_STATE_NOT_INITIALIZED"):
            return CAT_NOT_INIT
        if reason.startswith("UNVERIFIED_V2_FEE") or reason.startswith("V3_ONCHAIN_FEE_"):
            return CAT_FEE
        if reason.startswith("NO_FEASIBLE_SIZE_FOUND") and "ITERATION_CAP" in reason:
            return CAT_ITER_CAP
    return None


def control_sampled(cheap: str, expensive: str, block: int, pct: float) -> bool:
    """Deterministic per-(cheap, expensive, block) sample: first 4 bytes of sha256 mod 10000 < pct*100."""
    if pct <= 0:
        return False
    h = hashlib.sha256(f"{cheap}|{expensive}|{block}".encode()).digest()
    return (int.from_bytes(h[:4], "big") % 10000) < pct * 100.0


def select_signals(rec: Dict[str, Any], control_pct: float) -> List[Tuple[str, Dict[str, Any]]]:
    """[(category, signal)] for one decisions record (no dedup)."""
    b = rec.get("block")
    out = []
    if not isinstance(b, int) or isinstance(b, bool):
        return out
    for sig in rec.get("signals") or []:
        c, e = (sig.get("pool_cheap") or "").lower(), (sig.get("pool_expensive") or "").lower()
        if not c or not e:
            continue
        cat = classify_signal(sig)
        if cat is None:
            est = sig.get("estimate")
            if isinstance(est, dict) and est.get("ok") is True and control_sampled(c, e, b, control_pct):
                cat = CAT_CONTROL
        if cat:
            out.append((cat, sig))
    return out


class Deduper:
    """(pool_cheap, pool_expensive, block) seen-set; entries older than `keep` blocks are pruned."""

    def __init__(self, keep: int = 8):
        self.seen: set = set()
        self.keep = keep
        self.max_block = -1

    def first_time(self, cheap: str, expensive: str, block: int) -> bool:
        k = (cheap, expensive, block)
        if k in self.seen:
            return False
        self.seen.add(k)
        if block > self.max_block:
            self.max_block = block
            lo = block - self.keep
            self.seen = {x for x in self.seen if x[2] >= lo}
        return True


# ----------------------------------------------------------------------------- ABI
def _word(v: int) -> str:
    return format(v, "064x")


def _addr_word(a: str) -> str:
    """ABI `address` word: 12 zero bytes + 20 address bytes.  Anything longer (e.g. a 32-byte V4 pool id) would make
    Solidity's decoder revert with empty data before any inner call, so it is rejected here."""
    h = a.lower().replace("0x", "")
    if len(h) > 40:
        raise ValueError(f"NOT_AN_ADDRESS:{a}")
    return h.zfill(64)


def revert_data_from_error(msg: str) -> Optional[bytes]:
    """Revert payload out of an RPC error string (HttpRpcClient embeds the JSON error object): the "data" hex.
    A bare 'execution reverted' without data -> b"" ; anything else (transport error) -> None."""
    import re
    m = re.search(r'"data"\s*:\s*"(0x[0-9a-fA-F]*)"', msg)
    if m:
        return bytes.fromhex(m.group(1)[2:] if len(m.group(1)) % 2 == 0 else "0" + m.group(1)[2:])
    if "revert" in msg.lower():
        return b""
    return None


SEL_WRAPPED_ERROR = "90bfb865"              # PoolManager WrappedError(address target, bytes4 selector, bytes reason, bytes details)
HOOK_SELECTOR_NAMES = {"575e24b4": "beforeSwap"}     # keccak("beforeSwap(address,(address,address,uint24,int24,address),(bool,int256,uint160),bytes)")


def classify_revert(data: bytes) -> Dict[str, Any]:
    """HOOK_REVERT (WrappedError: a hook rejected the call) / REVERT_EMPTY / REVERT_<selector>."""
    if len(data) == 0:
        return {"status": "REVERT_EMPTY"}
    if len(data) < 4:
        return {"status": "REVERT_SHORT"}
    sel = data[:4].hex()
    if sel == SEL_WRAPPED_ERROR and len(data) >= 4 + 128:
        body = data[4:]
        try:
            target = "0x" + body[12:32].hex()
            hook_sel = body[32:36].hex()
            off = int.from_bytes(body[64:96], "big")
            ln = int.from_bytes(body[off:off + 32], "big")
            inner = body[off + 32:off + 32 + min(ln, 4)].hex()
            return {"status": "HOOK_REVERT", "hook_address": target, "hook_selector": "0x" + hook_sel,
                    "hook_function": HOOK_SELECTOR_NAMES.get(hook_sel), "inner_reason_selector": ("0x" + inner) if inner else None,
                    "inner_reason_len": ln}
        except Exception:
            pass
    return {"status": "REVERT_" + sel}


def encode_pool_key(meta: Dict[str, Any], v2_fee_bps_default: int) -> Tuple[bytes, Dict[str, Any]]:
    """poolKeyBytes of UniversalOpportunityQuoter.quoteLeg: V4 -> abi.encode(PoolKey) (160 B), V2 -> abi.encode(uint24
    feeBps) (32 B), V3-like (incl. Algebra/Pancake/Ramses) -> empty.  Returns (bytes, info)."""
    pool = str(meta.get("pool") or "")
    is_v4 = bool(meta.get("is_v4")) or (len(pool) == 66)
    if is_v4:
        t0 = meta.get("token0") or ZERO_ADDR          # zero address = native ETH; kept as-is (it is part of the pool id)
        t1 = meta.get("token1") or ZERO_ADDR
        hooks = meta.get("hooks") or ZERO_ADDR
        # census watchlist uses "tick_spacing", registry uses "tickSpacing": accept both, never default to 0
        ts = meta.get("tickSpacing") if meta.get("tickSpacing") is not None else meta.get("tick_spacing")
        if ts is None or meta.get("fee") is None:
            raise ValueError("V4_META_INCOMPLETE:" + ("tickSpacing" if ts is None else "fee"))
        words = _addr_word(t0) + _addr_word(t1) + _word(int(meta["fee"])) + \
            _word(int(ts) & ((1 << 256) - 1)) + _addr_word(hooks)
        hooked = str(hooks).lower() not in ("", ZERO_ADDR, "0x")
        return bytes.fromhex(words), {"venue": "v4", "hooked": hooked}
    if meta.get("is_v3") or str(meta.get("venue", "")).find("v3") >= 0 or meta.get("kind") in ("v3", "algebra"):
        return b"", {"venue": "v3", "hooked": False}
    # V2: fee in bps of 10000 (quoteV2: amountIn * (10000 - feeBps)); registry `fee` is 0 for unknown
    fee = meta.get("fee")
    assumed = True
    bps = v2_fee_bps_default
    if isinstance(fee, int) and 0 < fee < 10000:
        bps, assumed = fee, False
    return bytes.fromhex(_word(bps)), {"venue": "v2", "hooked": False, "v2_fee_bps": bps, "v2_fee_assumed": assumed}


def keccak_hex(data: bytes) -> str:
    from Crypto.Hash import keccak
    k = keccak.new(digest_bits=256)
    k.update(data)
    return "0x" + k.hexdigest()


def _pool_arg(pool: str, info: Dict[str, Any]) -> str:
    """quoteLeg ignores `pool` on the V4 branch (it decodes the PoolKey) and the ABI `address` word cannot hold a
    32-byte pool id, so V4 legs pass the zero address."""
    return ZERO_ADDR if info.get("venue") == "v4" else pool


def encode_quote_leg(pool: str, pool_key: bytes, token_in: str, amount_in: int) -> str:
    """quoteLeg(address pool, bytes poolKeyBytes, address tokenIn, uint256 amountIn)."""
    sel = calc_selector("quoteLeg(address,bytes,address,uint256)")
    padded = pool_key + b"\x00" * ((-len(pool_key)) % 32)
    return (sel + _addr_word(pool) + _word(0x80) + _addr_word(token_in) + _word(amount_in)
            + _word(len(pool_key)) + padded.hex())


def decode_quote_leg(result_hex: Any) -> Optional[Tuple[int, int]]:
    """(amountOut, modelFamily) of quoteLeg, None when malformed."""
    if not isinstance(result_hex, str) or len(result_hex) < 2 + 128:
        return None
    raw = bytes.fromhex(result_hex[2:2 + 128])
    return int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:64], "big")


def sqrt_to_eth_usd(slot0_hex: str) -> Optional[float]:
    """WETH(18)/USDG(6) pool 0x52e65b17..: price = sqrtP^2 / 2^192 * 10^12 (same as tools/exact_roundtrip.py)."""
    if not isinstance(slot0_hex, str) or len(slot0_hex) < 66:
        return None
    sq = int(slot0_hex[2:66], 16)
    if sq == 0:
        return None
    return (sq * sq) / (2 ** 192) * 10 ** 12


# ----------------------------------------------------------------------------- tokens / USD
def norm_token(t: str) -> str:
    t = (t or "").lower()
    return WETH_ADDR if t == ZERO_ADDR else t


def choose_quote_token(meta_a: Dict[str, Any], meta_b: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], bool]:
    """(quote_token, base_token, ambiguous).  quote = priceable token shared by both pools (priority USDG, USDC, WETH);
    ambiguous when more than one shared token is priceable."""
    ta = {norm_token(meta_a.get("token0")), norm_token(meta_a.get("token1"))}
    tb = {norm_token(meta_b.get("token0")), norm_token(meta_b.get("token1"))}
    shared = ta & tb
    priced = [t for t in QUOTE_PRIORITY if t in shared]
    if not priced:
        return None, None, False
    q = priced[0]
    others = [t for t in ta if t != q]
    if len(others) != 1:
        return None, None, False
    return q, others[0], len(priced) > 1


def usd_to_raw(usd: float, token: str, eth_usd: float) -> int:
    from decimal import Decimal
    dec = DECIMALS[token]
    price = eth_usd if token == WETH_ADDR else 1.0
    return int(Decimal(repr(float(usd))) * Decimal(10 ** dec) / Decimal(repr(float(price))))   # no float rounding loss


def raw_to_usd(raw: int, token: str, eth_usd: float) -> float:
    price = eth_usd if token == WETH_ADDR else 1.0
    return raw / 10 ** DECIMALS[token] * price


# ----------------------------------------------------------------------------- rate limiting / pacing
class TokenBucket:
    """Thread-safe token bucket shared by all workers, rate changeable at runtime; clock/sleep injectable.
    Burst = one second of rate.  take() reserves under the lock and sleeps outside it."""

    def __init__(self, rate: float, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate = max(0.1, float(rate))
        self.clock, self.sleep = clock, sleep
        self.tokens = self.rate
        self.last = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.rate, self.tokens + (now - self.last) * self.rate)
        self.last = now

    def set_rate(self, rate: float) -> None:
        with self._lock:
            self._refill()
            self.rate = max(0.1, float(rate))
            self.tokens = min(self.tokens, self.rate)

    def wait_time(self, n: float) -> float:
        with self._lock:
            self._refill()
            return max(0.0, (n - self.tokens) / self.rate)

    def take(self, n: float = 1.0) -> None:
        with self._lock:
            self._refill()
            self.tokens -= n
            wait = (-self.tokens / self.rate) if self.tokens < 0 else 0.0
        if wait > 0:
            self.sleep(wait)


class BucketLimiter:
    """RateLimiter-compatible adapter (HttpRpcClient calls .wait() before EVERY HTTP attempt, retries included) that
    draws from the global token bucket, so retries cannot exceed --max-rps."""

    def __init__(self, bucket: TokenBucket):
        self.bucket = bucket

    def wait(self) -> None:
        self.bucket.take(1)


class MeteredClient:
    """Wraps an RPC client (call(method, params) -> {"result": ...}); read-only method whitelist, token-bucket rate limit,
    per-method counters."""

    def __init__(self, inner: Any, bucket: TokenBucket, take: bool = True):
        """take=False: the inner client already draws one token per HTTP ATTEMPT (retries included) from `bucket`
        through BucketLimiter, so this wrapper must not take a second one."""
        self.inner, self.bucket, self.take = inner, bucket, take
        self.calls: Counter = Counter()
        self._lock = threading.Lock()

    def retry_stats(self) -> Dict[str, Any]:
        """Per-method HTTP attempts/retries/errors of the inner HttpRpcClient (empty for mocks)."""
        st = getattr(self.inner, "stats", None)
        snap = st.snapshot() if st is not None and hasattr(st, "snapshot") else {}
        return {"by_method": snap, "attempts": int(sum(m["calls"] for m in snap.values())),
                "retries": int(sum(m["retries"] for m in snap.values())),
                "errors": int(sum(m["errors"] for m in snap.values()))}

    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        if method not in ALLOWED_METHODS:
            raise PermissionError(f"RPC method not allowed (read-only quoter): {method}")
        if self.take:
            self.bucket.take(1)
        with self._lock:
            self.calls[method] += 1
        return self.inner.call(method, params)

    def total(self) -> int:
        return sum(self.calls.values())


class _HealthAdapter:
    """health_watch.sample() also asks eth_syncing; answer it locally so no non-whitelisted RPC is ever sent."""

    def __init__(self, client: MeteredClient):
        self.client = client

    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        if method == "eth_syncing":
            return {"result": False}
        return self.client.call(method, params)


class Pacer:
    """quiet file -> quiet rate; pause file -> pause; node-lag hysteresis -> auto pause.  Files checked every
    `file_check_s` (1 s), head lag every `health_interval_s` (10 s) via health_watch.sample/is_breach."""

    def __init__(self, bucket: TokenBucket, client: MeteredClient, max_rps: float, quiet_rps: float,
                 quiet_file: Optional[Path], pause_file: Optional[Path], pause_lag_s: float, health_interval_s: float,
                 consecutive: int = 3, file_check_s: float = 1.0, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.bucket, self.max_rps, self.quiet_rps = bucket, max_rps, quiet_rps
        self.quiet_file = Path(quiet_file) if quiet_file else None
        self.pause_file = Path(pause_file) if pause_file else None
        self.pause_lag_s, self.health_interval_s, self.consecutive = pause_lag_s, health_interval_s, consecutive
        self.file_check_s, self.clock, self.wall = file_check_s, clock, wall
        self.adapter = _HealthAdapter(client)
        self.quiet = False
        self.file_paused = False
        self.lag_paused = False
        self.breach_streak = 0
        self.ok_streak = 0
        self.events: List[Dict[str, Any]] = []
        self.last_lag_s: Optional[float] = None
        self._t_file = -1e18
        self._t_health = -1e18

    def _event(self, kind: str, **kw: Any) -> None:
        self.events.append(dict(kind=kind, ts_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.wall())), **kw))

    def tick(self) -> str:
        now = self.clock()
        if now - self._t_file >= self.file_check_s:
            self._t_file = now
            q = bool(self.quiet_file and self.quiet_file.exists())
            p = bool(self.pause_file and self.pause_file.exists())
            if q != self.quiet:
                self.quiet = q
                self.bucket.set_rate(self.quiet_rps if q else self.max_rps)
                self._event("QUIET_ON" if q else "QUIET_OFF", rps=self.bucket.rate)
            if p != self.file_paused:
                self.file_paused = p
                self._event("PAUSE_FILE_ON" if p else "PAUSE_FILE_OFF")
        if now - self._t_health >= self.health_interval_s and not self.file_paused:
            self._t_health = now
            row = health_watch.sample(self.adapter, self.wall())
            self.last_lag_s = row["lag_s"]
            if health_watch.is_breach(row, self.pause_lag_s):
                self.breach_streak += 1
                self.ok_streak = 0
                if not self.lag_paused and self.breach_streak >= self.consecutive:
                    self.lag_paused = True
                    self._event("PAUSE_LAG", lag_s=row["lag_s"], error=row["error"])
            else:
                self.ok_streak += 1
                self.breach_streak = 0
                if self.lag_paused and self.ok_streak >= self.consecutive:
                    self.lag_paused = False
                    self._event("RESUME_LAG", lag_s=row["lag_s"])
        if self.file_paused:
            return ST_PAUSED_FILE
        if self.lag_paused:
            return ST_PAUSED_LAG
        return "RUN"


# ----------------------------------------------------------------------------- following decisions.jsonl
class DecisionFollower:
    """Tails a growing decisions.jsonl.  `pattern` (glob) -> follow the newest matching file (by mtime, then name);
    when a newer file appears the old one is drained to EOF first, then the new one is read from offset 0.
    Starts at EOF of the initial file unless from_start.  Non-blocking: poll() returns the new records."""

    def __init__(self, pattern: str, from_start: bool = False):
        self.pattern = pattern
        self.from_start = from_start
        self.path: Optional[str] = None
        self.offset = 0
        self.buf = b""
        self.bad_lines = 0
        self.switches = 0

    def _newest(self) -> Optional[str]:
        files = [f for f in globmod.glob(self.pattern) if os.path.isfile(f)]
        if not files:
            return None
        return max(files, key=lambda f: (os.stat(f).st_mtime_ns, f))

    def _drain(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not self.path:
            return out
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            return out
        self.offset += len(data)
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                self.bad_lines += 1
        return out

    def poll(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        newest = self._newest()
        if self.path is None:
            if newest is None:
                return out
            self.path = newest
            self.offset = 0 if self.from_start else os.path.getsize(newest)
            self.buf = b""
        elif newest is not None and newest != self.path:
            out.extend(self._drain())           # finish the old segment
            self.path, self.offset, self.buf = newest, 0, b""
            self.switches += 1
        out.extend(self._drain())
        return out


# ----------------------------------------------------------------------------- quoting
class Quoter:
    def __init__(self, client: MeteredClient, meta: Dict[str, Dict[str, Any]], bytecode: str, sizes_usd: List[float],
                 gas_units: int, hook_gas_extra: int, max_lag_blocks: int, v2_fee_bps_default: int = 30,
                 head_refresh_s: float = 0.2, eth_refresh_s: float = 300.0, next_block_max_wait_blocks: int = 20,
                 clock: Callable[[], float] = time.monotonic, coarse_sizes_usd: Optional[List[float]] = None,
                 max_head_wait_s: float = 2.0, sleep: Callable[[float], None] = time.sleep):
        self.client, self.meta, self.bytecode = client, meta, bytecode
        self.sizes_usd = sorted(float(x) for x in sizes_usd)
        coarse = sorted(set(float(x) for x in (coarse_sizes_usd or [])) & set(self.sizes_usd))
        self.coarse = coarse or list(self.sizes_usd)      # no coarse set -> single phase over every size
        self._lock = threading.RLock()
        self._prep: Dict[Tuple[str, str], Tuple[Any, Any]] = {}
        self.gas_units, self.hook_gas_extra = gas_units, hook_gas_extra
        self.max_lag_blocks, self.v2_fee_default = max_lag_blocks, v2_fee_bps_default
        self.head_refresh_s, self.eth_refresh_s, self.clock = head_refresh_s, eth_refresh_s, clock
        self.next_wait_blocks = next_block_max_wait_blocks
        self.max_head_wait_s, self.sleep = max(0.0, max_head_wait_s), sleep
        self.override = {STATE_OVERRIDE_ADDR: {"code": bytecode}}
        self._head: Optional[int] = None
        self._base_fee = 0
        self._head_t = -1e18
        self._eth_usd: Optional[float] = None
        self._eth_t = -1e18
        self.pending: List[Dict[str, Any]] = []

    # --- chain state
    def head(self) -> Tuple[int, int]:
        with self._lock:
            return self._head_locked()

    def _head_locked(self, force: bool = False) -> Tuple[int, int]:
        now = self.clock()
        if force or self._head is None or now - self._head_t >= self.head_refresh_s:
            h = int(self.client.call("eth_blockNumber", [])["result"], 16)
            self._head_t = now
            if h != self._head:
                blk = self.client.call("eth_getBlockByNumber", [hex(h), False]).get("result") or {}
                self._base_fee = int(blk.get("baseFeePerGas") or "0x0", 16)
                self._head = h
        return self._head, self._base_fee

    def eth_usd(self, head: int) -> Optional[float]:
        with self._lock:
            return self._eth_usd_locked(head)

    def _eth_usd_locked(self, head: int) -> Optional[float]:
        now = self.clock()
        if self._eth_usd is None or now - self._eth_t >= self.eth_refresh_s:
            res = self.client.call("eth_call", [{"to": POOL_WETH_USDG, "data": SEL_SLOT0}, hex(head)])
            v = sqrt_to_eth_usd(res.get("result"))
            if v:
                self._eth_usd, self._eth_t = v, now
        return self._eth_usd

    # --- calls
    def _leg(self, pool: str, key: bytes, token_in: str, amount: int, block_param: str) -> Tuple[int, int]:
        data = encode_quote_leg(pool, key, token_in, amount)
        res = self.client.call("eth_call", [{"to": STATE_OVERRIDE_ADDR, "data": data}, block_param, self.override])
        dec = decode_quote_leg(res.get("result"))
        if dec is None:
            raise ValueError("MALFORMED_QUOTER_RESULT")
        if dec[0] == 0:
            raise ValueError("ZERO_OUT")
        return dec

    def _roundtrip(self, ctx: Dict[str, Any], amount_in: int, block_param: str) -> Dict[str, Any]:
        r: Dict[str, Any] = {"amount_in": amount_in, "leg1_out": None, "leg2_out": None, "profit_raw": None,
                             "error": None}
        try:
            ctx["calls"] = ctx.get("calls", 0) + 1
            o1, m1 = self._leg(_pool_arg(ctx["cheap"], ctx["info_c"]), ctx["key_cheap"], ctx["quote"], amount_in, block_param)
            r["leg1_out"] = o1
            ctx["calls"] += 1
            o2, m2 = self._leg(_pool_arg(ctx["expensive"], ctx["info_e"]), ctx["key_exp"], ctx["base"], o1, block_param)
            r["leg2_out"] = o2
            r["profit_raw"] = o2 - amount_in
            r["models"] = [m1, m2]
        except Exception as e:  # revert / transport error: this size has no quote
            r["error"] = str(e)[:200]
            data = revert_data_from_error(str(e))
            if data is not None:
                r["revert"] = classify_revert(data)
        return r

    # --- one signal
    def prepare(self, category: str, block: int, sig: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Static per-pair part is memoised (meta never changes while running); returns a fresh ctx per signal."""
        c, e = sig["pool_cheap"].lower(), sig["pool_expensive"].lower()
        hit = self._prep.get((c, e))
        if hit is None:
            hit = self._prepare_static(c, e)
            self._prep[(c, e)] = hit
        base, why = hit
        if base is None:
            return None, why
        return dict(base, category=category, block=block, calls=0,
                    hooked=base["hooked"] or category == CAT_HOOKED), None

    def _prepare_static(self, c: str, e: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        ma, mb = self.meta.get(c), self.meta.get(e)
        if not ma or not mb:
            return None, "NO_POOL_META"
        q, b, amb = choose_quote_token(ma, mb)
        if q is None:
            return None, "NO_PRICEABLE_TOKEN"
        try:
            key_c, info_c = encode_pool_key(dict(ma, pool=c), self.v2_fee_default)
            key_e, info_e = encode_pool_key(dict(mb, pool=e), self.v2_fee_default)
        except ValueError as ex:
            return None, str(ex)
        for pool, key, info in ((c, key_c, info_c), (e, key_e, info_e)):
            # V4 pool id == keccak256(abi.encode(PoolKey)); a wrong key would only burn RPC on reverts
            if info["venue"] == "v4" and keccak_hex(key) != pool.lower():
                return None, "POOLKEY_MISMATCH"
        return {"cheap": c, "expensive": e, "quote": q, "base": b,
                "ambiguous": amb, "key_cheap": key_c, "key_exp": key_e, "info_c": info_c, "info_e": info_e,
                "hooked": bool(info_c.get("hooked") or info_e.get("hooked"))}, None

    def quote(self, ctx: Dict[str, Any], sig: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        started = self.clock()
        with self._lock:
            if self._head is not None and self._head >= ctx["block"]:
                head, base_fee = self._head, self._base_fee
            else:
                head, base_fee = self._head_locked()
        while head < ctx["block"] and self.clock() - started < self.max_head_wait_s:
            self.sleep(min(0.05, max(0.0, self.max_head_wait_s - (self.clock() - started))))
            with self._lock:
                head, base_fee = self._head_locked(force=True)
        if head < ctx["block"]:
            return ST_HEAD_BEHIND, {"head": head, "block": ctx["block"], "error": ST_HEAD_BEHIND}
        if head - ctx["block"] > self.max_lag_blocks:
            return ST_STALE, {"head": head, "lag_blocks": head - ctx["block"]}
        eth = self.eth_usd(head)
        if eth is None:
            return ST_ERROR, {"head": head, "error": "ETH_USD_UNAVAILABLE"}
        bp = hex(head)                                   # every eth_call of this signal pins this block
        q = ctx["quote"]
        sizes: List[Dict[str, Any]] = []

        def run_sizes(usds: List[float]) -> None:
            for usd in usds:
                r = self._roundtrip(ctx, usd_to_raw(usd, q, eth), bp)
                r["size_usd"] = usd
                r["profit_usd"] = raw_to_usd(r["profit_raw"], q, eth) if r["profit_raw"] is not None else None
                sizes.append(r)
        run_sizes(self.coarse)
        pos = [s for s in sizes if s["profit_raw"] is not None and s["profit_raw"] > 0]
        if pos:   # refine only the sizes strictly between the best coarse size's coarse neighbours
            bc = max(pos, key=lambda s: (s["profit_usd"], -s["size_usd"]))["size_usd"]
            i = self.coarse.index(bc)
            lo = self.coarse[i - 1] if i > 0 else float("-inf")
            hi = self.coarse[i + 1] if i + 1 < len(self.coarse) else float("inf")
            run_sizes([u for u in self.sizes_usd if u not in self.coarse and lo < u < hi])
            sizes.sort(key=lambda s: s["size_usd"])
        engine = None
        est = sig.get("estimate") if ctx["category"] == CAT_CONTROL else None
        if isinstance(est, dict) and est.get("ok") is True and not ctx["ambiguous"]:
            try:
                e_amt = int(est.get("amount_in"))
                e_gross = int(est.get("expected_gross_profit"))
            except (TypeError, ValueError):
                e_amt = e_gross = None
            if e_amt:
                r = self._roundtrip(ctx, e_amt, bp)
                engine = {"amount_in": e_amt, "engine_gross_raw": e_gross, "quoter_gross_raw": r["profit_raw"],
                          "error": r["error"]}
        good = [s for s in sizes if s["profit_usd"] is not None]
        best = None
        if good:
            best = max(good, key=lambda s: (s["profit_usd"], -s["size_usd"]))
        gas_units = self.gas_units + (self.hook_gas_extra if ctx["hooked"] else 0)
        gas_usd = gas_units * base_fee / 1e18 * eth
        row = {"block": ctx["block"], "head": head, "category": ctx["category"],
               "pool_cheap": ctx["cheap"], "pool_expensive": ctx["expensive"],
               "pools": [ctx["cheap"], ctx["expensive"]],
               "venue_combo": "+".join((ctx["info_c"].get("venue") or "UNKNOWN", ctx["info_e"].get("venue") or "UNKNOWN")),
               "direction": "buy_base_in_cheap_sell_in_expensive", "quote_token": q, "base_token": ctx["base"],
               "quote_choice_ambiguous": ctx["ambiguous"], "venue_cheap": ctx["info_c"], "venue_expensive": ctx["info_e"],
               "v2_fee_assumed": bool(ctx["info_c"].get("v2_fee_assumed") or ctx["info_e"].get("v2_fee_assumed")),
               "hooked": ctx["hooked"], "hook_gas_not_modeled": bool(ctx["hooked"]) and self.hook_gas_extra == 0,
               "sizes": sizes, "best": best, "rpc_calls_quoter": ctx.get("calls", 0), "eth_usd": eth, "base_fee_wei": base_fee, "gas_units": gas_units,
               "gas_usd": gas_usd, "gross_usd": best["profit_usd"] if best else None,
               "net_usd": (best["profit_usd"] - gas_usd) if best else None,
               "still_positive_next_block": None, "engine_compare": engine,
               "error": None if good else "ALL_SIZES_FAILED", "scope": "THEORETICAL"}
        if not good:
            rv = [x["revert"] for x in sizes if x.get("revert")]
            if rv:
                top = Counter(json.dumps(x, sort_keys=True) for x in rv).most_common(1)[0][0]
                row["revert"] = json.loads(top)
                row["revert_sizes"] = len(rv)
                return row["revert"]["status"], row
            return ST_ERROR, row
        if best["profit_usd"] > 0:
            with self._lock:
                self.pending.append({"row": row, "ctx": ctx, "head": head, "amount_in": best["amount_in"]})
            row["_pending"] = True
        return ST_QUOTED, row

    def service_pending(self, final: bool = False) -> List[Dict[str, Any]]:
        """Re-quote positive rows at a later head (>= quoted head + 1).  Returns finished rows."""
        done: List[Dict[str, Any]] = []
        with self._lock:
            if not self.pending:
                return done
        head = None
        if not final:
            head, _ = self.head()
        with self._lock:
            todo, self.pending = self.pending, []
        keep = []
        for p in todo:
            if final or head is None:
                p["row"]["still_positive_next_block"] = None
                p["row"]["next_block_note"] = "UNRESOLVED_AT_SHUTDOWN"
                done.append(p["row"])
            elif head <= p["head"]:
                keep.append(p)
            elif head < p["ctx"]["block"]:
                keep.append(p)
            elif head - p["head"] > self.next_wait_blocks:
                p["row"]["next_block_note"] = "NEXT_BLOCK_TOO_LATE"
                done.append(p["row"])
            else:
                r = self._roundtrip(p["ctx"], p["amount_in"], hex(head))
                p["row"]["next_head"] = head
                if r["profit_raw"] is None:
                    p["row"]["next_block_note"] = "NEXT_BLOCK_QUOTE_FAILED"
                else:
                    p["row"]["still_positive_next_block"] = r["profit_raw"] > 0
                done.append(p["row"])
        if keep:
            with self._lock:
                self.pending.extend(keep)
        for r in done:
            r.pop("_pending", None)
        return done


# ----------------------------------------------------------------------------- driver
HOOK_REVERT_LABEL = "HOOK_REVERT = hook 拒绝我方调用者（可能为白名单/限制交易者），对我方不可达"
ST_SUPERSEDED, ST_THROTTLED, ST_PENDING_END = "SUPERSEDED", "THROTTLED_PAIR", "PENDING_AT_SHUTDOWN"
ALL_STATUSES = ALL_STATUSES + (ST_SUPERSEDED, ST_THROTTLED, ST_PENDING_END)


class Stats:
    """Per-category signal counters and per-pair sets (pair = (pool_cheap, pool_expensive), i.e. one direction)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.eligible: Counter = Counter()
        self.status: Dict[str, Counter] = {c: Counter() for c in CATEGORIES}
        self.pairs: Dict[str, set] = {c: set() for c in CATEGORIES}
        self.quoted_pairs: Dict[str, set] = {c: set() for c in CATEGORIES}
        self.hook_reasons: Counter = Counter()          # (hook_address, hook_selector, inner_reason_selector) -> signals
        self.hook_revert_pairs: set = set()
        self.quoter_calls: Counter = Counter()          # eth_call count of quoter legs, per category (quoted signals)
        self.skip_other: Counter = Counter()
        self.signals_seen = 0
        self.t0 = time.monotonic()

    def to_dict(self, client: MeteredClient, pacer: Pacer, follower: Optional[DecisionFollower], elapsed: float) -> Dict[str, Any]:
        with self.lock:
            cats = {}
            for c in CATEGORIES:
                unique = self.eligible[c] - self.status[c][ST_DUP]
                quoted = self.status[c][ST_QUOTED]
                up, qp = len(self.pairs[c]), len(self.quoted_pairs[c])
                cats[c] = {"eligible": self.eligible[c], "unique_eligible": unique, "quoted": quoted,
                           "coverage": (quoted / unique) if unique > 0 else None,
                           "coverage_signals": (quoted / unique) if unique > 0 else None,
                           "eligible_unique_pairs": up, "quoted_pairs": qp,
                           "coverage_pairs": (qp / up) if up > 0 else None,
                           "calls_per_quoted_pair": (self.quoter_calls[c] / qp) if qp > 0 else None,
                           "by_status": {**{s: self.status[c][s] for s in ALL_STATUSES},
                                         **{k: v for k, v in self.status[c].items() if k not in ALL_STATUSES}}}
            cats[CAT_HOOKED]["hooked_pairs_quoted_ok"] = len(self.quoted_pairs[CAT_HOOKED])
            cats[CAT_HOOKED]["hook_revert_pairs"] = len(self.hook_revert_pairs)
            names = list(ALL_STATUSES) + sorted({k for c in CATEGORIES for k in self.status[c] if k not in ALL_STATUSES})
            tot = {s: sum(self.status[c][s] for c in CATEGORIES) for s in names}
            hook_top = [{"hook_address": k[0], "hook_selector": k[1], "inner_reason_selector": k[2], "signals": v}
                        for k, v in self.hook_reasons.most_common(20)]
            skip = dict(self.skip_other)
            seen, elig = self.signals_seen, sum(self.eligible.values())
        calls = client.total()
        return {"signals_seen": seen, "by_category": cats, "totals_by_status": tot,
                "eligible_total": elig, "quoted_total": tot[ST_QUOTED], "hook_revert_top20": hook_top,
                "hook_revert_label": HOOK_REVERT_LABEL,
                "rpc_calls": dict(client.calls), "rpc_calls_total": calls, "rpc_http": client.retry_stats(), "elapsed_s": elapsed,
                "actual_rps": (calls / elapsed) if elapsed > 0 else None, "skip_other": skip,
                "pause_resume_events": pacer.events, "last_lag_s": pacer.last_lag_s,
                "decisions_bad_lines": follower.bad_lines if follower else 0,
                "decisions_file_switches": follower.switches if follower else 0,
                "note": "金额均为理论值（eth_call 精确往返，未外推）；hook gas 未建模时见各行 hook_gas_not_modeled；"
                        "calls_per_quoted_pair 只含报价腿 eth_call（不含共享的 head/ETH-USD 调用）"}


class RowWriter:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = gzip.open(path, "ab")
        self._lock = threading.Lock()

    def write(self, row: Dict[str, Any]) -> None:
        line = (json.dumps({k: v for k, v in row.items() if not k.startswith("_")}) + "\n").encode()
        with self._lock:
            self.f.write(line)
            self.f.flush()

    def close(self) -> None:
        with self._lock:
            self.f.close()


def write_stats(path: Path, d: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


class Scheduler:
    """Newest-first work queue between the decisions follower (enqueue_record) and the quote workers (work_one).

    enqueue (no RPC except the cached head): DUP -> pause -> per-pair cadence -> STALE -> prepare -> insert; the
    queue holds at most ONE signal per (pool_cheap, pool_expensive): a newer signal SUPERSEDES the older (no RPC).
    work_one: take the newest queued signal, re-check STALE, quote (coarse-to-fine), write the row."""

    def __init__(self, q: Quoter, bucket: TokenBucket, stats: Stats, writer: Optional[RowWriter], control_pct: float,
                 pair_min_interval_blocks: int = 10, max_queue_wait_s: float = 2.0):
        self.q, self.bucket, self.stats, self.writer = q, bucket, stats, writer
        self.control_pct, self.pair_min = control_pct, pair_min_interval_blocks
        self.max_queue_wait_s = max_queue_wait_s
        self.dedup = Deduper()
        self.queue: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.last_quoted: Dict[Tuple[str, str], int] = {}
        self.bad_pairs: set = set()
        self.state = "RUN"
        self.lock = threading.Lock()

    def _count(self, cat: str, status: str) -> None:
        self.stats.status[cat][status] += 1

    def enqueue_record(self, rec: Dict[str, Any], pacer_state: str) -> None:
        self.state = pacer_state
        q, st = self.q, self.stats
        with st.lock:
            st.signals_seen += len(rec.get("signals") or [])
        for cat, sig in select_signals(rec, self.control_pct):
            block = rec["block"]
            c, e = sig["pool_cheap"].lower(), sig["pool_expensive"].lower()
            key = (c, e)
            with st.lock:
                st.eligible[cat] += 1
                st.pairs[cat].add(key)
            if not self.dedup.first_time(c, e, block):
                with st.lock:
                    self._count(cat, ST_DUP)
                continue
            if pacer_state != "RUN":
                with st.lock:
                    self._count(cat, pacer_state)
                continue
            with self.lock:
                last = self.last_quoted.get(key)
            if last is not None and block - last < self.pair_min:
                with st.lock:
                    self._count(cat, ST_THROTTLED)
                continue
            head, _ = q.head()
            if head - block > q.max_lag_blocks:            # (e) stale signals never reach the RPC quoting path
                with st.lock:
                    self._count(cat, ST_STALE)
                continue
            ctx, why = q.prepare(cat, block, sig)
            if ctx is None:
                status = ST_MISMATCH if why == "POOLKEY_MISMATCH" else ST_UNPRICED
                with st.lock:
                    self._count(cat, status)
                    st.skip_other[why] += 1
                if self.writer and key not in self.bad_pairs:
                    self.writer.write({"block": block, "category": cat, "pool_cheap": c, "pool_expensive": e,
                                       "status": status, "error": why})
                self.bad_pairs.add(key)
                continue
            with self.lock:
                old = self.queue.pop(key, None)             # re-insert so dict order == arrival order
                self.queue[key] = {"cat": cat, "block": block, "sig": sig, "ctx": ctx}
            if old is not None:
                with st.lock:
                    self._count(old["cat"], ST_SUPERSEDED)  # (a) newest-first: older pending signal dropped, no RPC

    def pending_count(self) -> int:
        with self.lock:
            return len(self.queue)

    def work_one(self) -> bool:
        """Quote the newest queued signal.  False when nothing was done (empty queue or not in RUN state)."""
        if self.state != "RUN":
            return False
        with self.lock:
            if not self.queue:
                return False
            key = max(self.queue, key=lambda k: self.queue[k]["block"])   # ties -> earliest inserted; fine
            item = self.queue.pop(key)
        cat, block, sig, ctx = item["cat"], item["block"], item["sig"], item["ctx"]
        st = self.stats
        head, _ = self.q.head()
        if head - block > self.q.max_lag_blocks:
            with st.lock:
                self._count(cat, ST_STALE)
            return True
        if self.bucket.wait_time(2 * (len(self.q.coarse) + 1) + 2) > self.max_queue_wait_s:
            with st.lock:
                self._count(cat, ST_RATE)
            return True
        with self.lock:
            self.last_quoted[key] = block
        try:
            status, row = self.q.quote(ctx, sig)
        except Exception as ex:                      # node unreachable etc.: counted, never fatal
            status, row = ST_ERROR, {"error": "QUOTE_EXCEPTION:" + str(ex)[:150]}
        with st.lock:
            self._count(cat, status)
            if status == "HOOK_REVERT" and isinstance(row.get("revert"), dict):
                rv = row["revert"]
                st.hook_reasons[(rv.get("hook_address"), rv.get("hook_selector"), rv.get("inner_reason_selector"))] += 1
                st.hook_revert_pairs.add(key)
            if status == ST_QUOTED:
                st.quoted_pairs[cat].add(key)
                st.quoter_calls[cat] += ctx.get("calls", 0)
        row = dict(row)
        for k, v in (("block", block), ("category", cat), ("pool_cheap", key[0]), ("pool_expensive", key[1])):
            row.setdefault(k, v)
        row["status"] = status
        if row.get("_pending"):
            return True                              # written once next-block repricing resolves it
        if self.writer:
            self.writer.write(row)
        return True

    def drain_leftovers(self) -> None:
        with self.lock:
            left, self.queue = list(self.queue.values()), {}
        with self.stats.lock:
            for it in left:
                self._count(it["cat"], ST_PENDING_END)


def run(cfg: Dict[str, Any], client_inner: Any, follower: DecisionFollower, bytecode: str,
        meta: Dict[str, Dict[str, Any]], out_path: Path, stats_path: Path,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time, max_loops: Optional[int] = None) -> Dict[str, Any]:
    """cfg["workers"] > 0: that many quote threads share the global bucket.  workers == 0: the main loop quotes
    synchronously (deterministic, used by tests)."""
    bucket = TokenBucket(cfg["max_rps"], clock=clock, sleep=sleep)
    if callable(client_inner) and not hasattr(client_inner, "call"):     # factory(bucket) -> inner client
        client = MeteredClient(client_inner(bucket), bucket, take=False)
    else:
        client = MeteredClient(client_inner, bucket)
    pacer = Pacer(bucket, client, cfg["max_rps"], cfg["quiet_rps"], cfg.get("quiet_file"), cfg.get("pause_file"),
                  cfg["pause_lag_s"], cfg["health_interval_s"], clock=clock, wall=wall)
    q = Quoter(client, meta, bytecode, cfg["sizes_usd"], cfg["gas_units"], cfg["hook_gas_extra"], cfg["max_lag_blocks"],
               v2_fee_bps_default=cfg.get("v2_fee_bps", 30), clock=clock, coarse_sizes_usd=cfg.get("coarse_sizes_usd"),
               max_head_wait_s=cfg.get("max_head_wait_s", 2.0), sleep=sleep)
    bytecode_sha256 = hashlib.sha256(bytes.fromhex(bytecode.removeprefix("0x"))).hexdigest()
    stats, writer = Stats(), RowWriter(out_path)
    sched = Scheduler(q, bucket, stats, writer, cfg["control_pct"], cfg.get("pair_min_interval_blocks", 10),
                      cfg["max_queue_wait_s"])
    stop_file = cfg.get("stop_file")
    halt = threading.Event()
    workers = int(cfg.get("workers", 0))

    def worker() -> None:
        while not halt.is_set():
            try:
                did = sched.work_one()
            except Exception:
                with stats.lock:
                    stats.skip_other["WORKER_ERROR"] += 1
                did = False
            if not did:
                time.sleep(0.01)
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
    t_start, t_stats = clock(), clock()
    loops = 0
    stopped = "MAX_LOOPS"
    try:
        while max_loops is None or loops < max_loops:
            loops += 1
            if stop_file and Path(stop_file).exists():
                stopped = "STOP_FILE"
                break
            state = pacer.tick()
            sched.state = state
            recs = follower.poll()
            for rec in recs:
                state = pacer.tick()
                sched.enqueue_record(rec, state)
            if workers == 0:
                while sched.work_one():
                    pass
            if state == "RUN" and q.pending:
                try:
                    for row in q.service_pending():
                        row["status"] = ST_QUOTED
                        writer.write(row)
                except Exception:
                    with stats.lock:
                        stats.skip_other["PENDING_ERROR"] += 1
            if clock() - t_stats >= 10.0:
                t_stats = clock()
                snapshot = stats.to_dict(client, pacer, follower, clock() - t_start)
                snapshot["bytecode_sha256"] = bytecode_sha256
                write_stats(stats_path, snapshot)
            if not recs:
                sleep(cfg.get("idle_sleep_s", 0.05))
        halt.set()
        for t in threads:
            t.join(timeout=5.0)
        sched.drain_leftovers()
        for row in q.service_pending(final=True):
            row["status"] = ST_QUOTED
            writer.write(row)
    finally:
        halt.set()
        writer.close()
    d = stats.to_dict(client, pacer, follower, clock() - t_start)
    d["stopped_by"] = stopped
    write_stats(stats_path, d)
    return d


def load_bytecode(path: Optional[Path], expected_sha256: Optional[str] = None) -> str:
    """Quoter runtime bytecode: --quoter-bytecode-file, else RH_BYTECODE_DIR/UniversalOpportunityQuoter.bin-runtime.hex
    (same mechanism as tools/radar_full_scanner.get_quoter_bytecode), else solc via that function."""
    if path:
        s = Path(path).read_text(encoding="utf-8").strip()
        if not s:
            raise SystemExit(f"empty bytecode file: {path}")
        code = s.removeprefix("0x")
    else:
        from tools.radar_full_scanner import get_quoter_bytecode
        code = get_quoter_bytecode().removeprefix("0x")
    actual = hashlib.sha256(bytes.fromhex(code)).hexdigest()
    if expected_sha256 and actual.lower() != expected_sha256.lower().removeprefix("0x"):
        raise SystemExit(f"quoter bytecode sha256 mismatch: expected={expected_sha256} actual={actual}")
    return "0x" + code


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Read-only on-chain exact round-trip quoter side-channel for the census")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--decisions", type=str, help="decisions.jsonl being written by the engine (tailed)")
    g.add_argument("--follow-glob", type=str, help="glob, e.g. '/data/census_p3as*/eng/decisions.jsonl' (newest wins)")
    p.add_argument("--from-start", action="store_true", help="read the initial file from its beginning (default: tail)")
    p.add_argument("--watchlist", type=Path, default=None)
    p.add_argument("--registry", type=Path, default=None)
    p.add_argument("--rpc", type=str, default="http://127.0.0.1:8547")
    p.add_argument("--max-rps", type=float, default=150.0, help="total RPC calls/s, all methods")
    p.add_argument("--quiet-rps", type=float, default=20.0, help="rate while --quiet-file exists")
    p.add_argument("--quiet-file", type=Path, default=Path("/data/census_work/ONCHAIN_QUIET"))
    p.add_argument("--pause-file", type=Path, default=Path("/data/census_work/ONCHAIN_PAUSE"))
    p.add_argument("--pause-lag-s", type=float, default=2.0, help="head lag above this for 3 polls pauses quoting")
    p.add_argument("--health-interval-s", type=float, default=10.0)
    p.add_argument("--sizes-usd", type=str, default="10,30,100,300,1000,3000")
    p.add_argument("--out", type=Path, required=True, help="onchain_quotes.jsonl.gz (stats go next to it)")
    p.add_argument("--stop-file", type=Path, default=None)
    p.add_argument("--control-sample-pct", type=float, default=2.0)
    p.add_argument("--max-lag-blocks", type=int, default=20)
    p.add_argument("--max-head-wait-s", type=float, default=2.0, help="wait for node head to reach signal block before quoting")
    p.add_argument("--gas-units-two-leg", type=int, default=MEDIAN_GAS_USED,
                   help="default = MEDIAN_GAS_USED of tools/stock_token_radar_engine.py:105")
    p.add_argument("--hook-gas-extra", type=int, default=0, help="extra gas for hooked pools (0 = hook gas NOT modeled)")
    p.add_argument("--v2-fee-bps", type=int, default=30, help="V2 fee (bps) when the registry has none; flagged assumed")
    p.add_argument("--pair-min-interval-blocks", type=int, default=10,
                   help="a (cheap, expensive) pair is quoted at most once per this many blocks (others THROTTLED_PAIR)")
    p.add_argument("--coarse-sizes-usd", type=str, default="30,300,3000",
                   help="first-pass sizes; remaining --sizes-usd are refined only if a coarse size is profitable")
    p.add_argument("--workers", type=int, default=4, help="quote threads sharing the global token bucket")
    p.add_argument("--max-queue-wait-s", type=float, default=2.0, help="skip (RATE_LIMITED) if rate budget needs longer")
    p.add_argument("--quoter-bytecode-file", type=Path, default=None,
                   help="precompiled UniversalOpportunityQuoter runtime hex (else RH_BYTECODE_DIR / solc)")
    p.add_argument("--quoter-bytecode-sha256", type=str, default=None)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    from tools.chain_census.attribution import load_pool_meta
    from tools.chain_census.collect import HttpRpcClient, RateLimiter, set_low_process_priority
    set_low_process_priority(19)
    meta = load_pool_meta(a.watchlist, a.registry, None)
    if not meta:
        raise SystemExit("no pool metadata: give --watchlist and/or --registry")
    cfg = {"max_rps": a.max_rps, "quiet_rps": a.quiet_rps, "quiet_file": a.quiet_file, "pause_file": a.pause_file,
           "pause_lag_s": a.pause_lag_s, "health_interval_s": a.health_interval_s, "max_head_wait_s": a.max_head_wait_s,
           "sizes_usd": [float(x) for x in a.sizes_usd.split(",") if x.strip()], "stop_file": a.stop_file,
           "control_pct": a.control_sample_pct, "max_lag_blocks": a.max_lag_blocks, "gas_units": a.gas_units_two_leg,
           "hook_gas_extra": a.hook_gas_extra, "v2_fee_bps": a.v2_fee_bps, "max_queue_wait_s": a.max_queue_wait_s,
           "pair_min_interval_blocks": a.pair_min_interval_blocks, "workers": a.workers,
           "coarse_sizes_usd": [float(x) for x in a.coarse_sizes_usd.split(",") if x.strip()]}
    def inner(bucket):          # every HTTP attempt, retries included, draws from the global bucket
        return HttpRpcClient(a.rpc, BucketLimiter(bucket), timeout_sec=10.0)
    follower = DecisionFollower(a.follow_glob or a.decisions, from_start=a.from_start)
    stats_path = a.out.with_name("onchain_quoter_stats.json")
    bytecode = load_bytecode(a.quoter_bytecode_file, a.quoter_bytecode_sha256)
    d = run(cfg, inner, follower, bytecode, meta, a.out, stats_path)
    d["bytecode_sha256"] = hashlib.sha256(bytes.fromhex(bytecode.removeprefix("0x"))).hexdigest()
    write_stats(stats_path, d)
    print(f"onchain_quoter stopped by {d['stopped_by']}: quoted={d['quoted_total']} eligible={d['eligible_total']} "
          f"rps={d['actual_rps']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
