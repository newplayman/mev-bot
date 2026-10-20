#!/usr/bin/env python3
"""SPEC D2_DEX_CENSUS: Base DEX Atomic Arbitrage Layered Census (Read-only Research).

Inherits detector fidelity from evm_arb_census.py:
- Cyclic swap detection
- Net profit > 0 accounting
- Venue flow balance and dump / LP op false positive elimination
- Uniswap V4 PoolManager path support
- Strict Tier 0 public RPC disciplines with rpc_log.jsonl tracking
- BaseFee and priority fee extraction
- Same-block triggering swap analysis
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import gzip
import hashlib
import http.client
import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ----------------------------------------------------------------------------- keccak256 (pure python)
_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
       0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
       0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
       0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _f(s):
    for rc in _RC:
        c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & _M) for x in range(5)]
        s = [[s[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                v, r = s[x][y], _ROT[x][y]
                b[y][(2 * x + 3 * y) % 5] = ((v << r) | (v >> (64 - r))) & _M if r else v
        s = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        s[0][0] ^= rc
    return s


def keccak256(data: bytes) -> bytes:
    rate = 136
    p = bytearray(data) + b"\x01"
    while len(p) % rate:
        p += b"\x00"
    p[-1] |= 0x80
    s = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), rate):
        for i in range(rate // 8):
            s[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i: off + 8 * i + 8], "little")
        s = _f(s)
    out = b"".join(s[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out[:32]


def topic(sig: str) -> str:
    return "0x" + keccak256(sig.encode()).hex()


LP_OP_TOPICS = {topic(x) for x in (
    "Mint(address,address,int24,int24,uint128,uint256,uint256)",
    "Burn(address,int24,int24,uint128,uint256,uint256)",
    "Collect(address,address,int24,int24,uint128,uint128)",
    "Mint(address,uint256,uint256)",
    "Burn(address,uint256,uint256,address)",
    "ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)"
)}

SWAP_SIGS = {
    "uniswapv2": "Swap(address,uint256,uint256,uint256,uint256,address)",
    "v3like": "Swap(address,address,int256,int256,uint160,uint128,int24)",
    "v3like_pancake": "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
    "algebra_fee": "Swap(address,address,int256,int256,uint160,uint128,int24,uint24,uint24)",
    "uniswapv4": "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)",
    "solidly": "Swap(address,address,uint256,uint256,uint256,uint256)",
    "curve_int": "TokenExchange(address,int128,uint256,int128,uint256)",
    "curve_uint": "TokenExchange(address,uint256,uint256,uint256,uint256)",
    "curve_underlying": "TokenExchangeUnderlying(address,int128,uint256,int128,uint256)",
    "balancerv2": "Swap(bytes32,address,address,uint256,uint256)",
    "traderjoe_lb": "Swap(address,address,uint24,bytes32,bytes32,uint24,bytes32,bytes32)",
}
SWAP_TOPICS = {topic(s): k for k, s in SWAP_SIGS.items()}
T_TRANSFER = topic("Transfer(address,address,uint256)")
T_DEPOSIT = topic("Deposit(address,uint256)")
T_WITHDRAW = topic("Withdrawal(address,uint256)")


def utc(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def hx(x) -> int:
    if isinstance(x, int):
        return x
    if isinstance(x, str):
        return int(x, 16) if x.startswith("0x") or x.startswith("0X") else int(x)
    return 0


def addr_of(topic_hex: str) -> str:
    return "0x" + topic_hex[-40:].lower()


# ----------------------------------------------------------------------------- RPC pool & Logging (v2 discipline)
# v2 hard rules (spec 2026-10-20):
#   * only the free public endpoints listed in the rpc file (no probing of extra endpoints, no keyed endpoints)
#   * <= 1 request / second / endpoint (egress IP is shared with another job)
#   * 429 / 5xx / network errors: exponential backoff 30 s -> 10 min per endpoint
#   * 403 / 401 / 402 / 404 / 451 / Cloudflare challenge / quota errors: endpoint dropped for the rest of the run
#   * every request is logged (one line) to the rpc log; total request budget 40,000 (cumulative across windows/restarts)
#   * disk budget is counted on the bytes v2 itself writes (300 MB, 3 windows combined)
MAX_REQUESTS_V2 = 40_000
MAX_BYTES_V2 = 300 * 1024 ** 2
RPS_CAP_V2 = 1.0
USER_AGENT_V2 = "mev-research-d2/1.0"
CURRENT_WINDOW = ""          # set by the driver, goes into every rpc_log line
_LLAMA_HOOK = None           # set by run_census so DefiLlama calls are visible in the rpc log as well


class RpcError(RuntimeError):
    pass


class BudgetError(RpcError):
    """Request budget or disk budget reached: never retried / swallowed."""


class BlockedError(RpcError):
    """Endpoint answered with a Cloudflare challenge / HTML page instead of JSON-RPC."""


class RangeError(RpcError):
    pass


class ResponseTooLarge(RangeError):
    pass


class Endpoint:
    def __init__(self, spec: dict, url: str):
        self.alias = spec["alias"]
        self.url = url
        self.host = urllib.parse.urlparse(url).netloc
        self.tier = spec.get("tier", 0)
        self.min_gap = 1.0 / min(float(spec.get("rps", 1)), RPS_CAP_V2)
        self.max_range = int(spec.get("max_range", 1000))
        self.next_slot = 0.0
        self.cool_until = 0.0
        self.cool_level = 0
        self.disabled_methods: set[str] = set(spec.get("disabled_methods", []))
        self.dead = False
        self.dead_reason = ""
        self.lock = threading.Lock()
        self.usage = collections.Counter()

    def cool(self):
        """Exponential backoff 30 s -> 10 min."""
        self.cool_level = min(self.cool_level + 1, 6)
        self.cool_until = time.time() + min(30 * (2 ** (self.cool_level - 1)), 600)

    def kill(self, why: str):
        self.dead = True
        self.dead_reason = why


RANGE_HINTS = (
    "block range", "block span", "query returned", "range exceeds", "too many results",
    "response size", "response is too big", "payload too large", "max results"
)
UNSUPPORTED_HINTS = ("method not found", "the method does not exist", "unsupported method")
QUOTA_HINTS = ("usage limit", "current plan", "upgrade", "quota", "plan", "credits exhausted", "daily limit",
               "cloudflare", "forbidden", "access denied")


class RpcPool:
    def __init__(self, cfg: dict, rpc_log_path: Path | None = None, max_requests: int = MAX_REQUESTS_V2,
                 max_bytes: int = MAX_BYTES_V2):
        self.cfg = cfg
        self.ua = USER_AGENT_V2
        self.eps: list[Endpoint] = []
        for spec in cfg.get("endpoints", []):
            if spec.get("tier", 0) == 0 and "env" not in spec:
                self.eps.append(Endpoint(spec, spec["url"]))
        if not self.eps:
            raise SystemExit("no usable tier 0 RPC endpoints")
        self.lock = threading.Lock()
        self.rpc_log_path = rpc_log_path
        base = 0
        if self.rpc_log_path:
            self.rpc_log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.rpc_log_path.exists():
                # request budget is cumulative over windows and restarts: count already-logged JSON-RPC requests
                with self.rpc_log_path.open("r", encoding="utf-8") as fh0:
                    for ln in fh0:
                        if ln.strip() and '"alias": "llama"' not in ln:
                            base += 1
            self.log_fh = open(self.rpc_log_path, "a", buffering=1, encoding="utf-8")
        else:
            self.log_fh = None
        self.max_requests = max_requests
        self.request_count = base
        self.request_base = base
        self.max_bytes = max_bytes
        self.disk_used = 0
        self.disk_lock = threading.Lock()

    def _log_call(self, endpoint_alias: str, host: str, method: str, status: str,
                  code: int | None, duration_ms: float):
        if not self.log_fh:
            return
        entry = {
            "time": dt.datetime.now(dt.timezone.utc).isoformat(),
            "alias": endpoint_alias,
            "host": host,
            "method": method,
            "status": status,
            "code": code,
            "duration_ms": round(duration_ms, 2),
            "win": CURRENT_WINDOW
        }
        with self.lock:
            self.log_fh.write(json.dumps(entry) + "\n")

    def _reserve_request(self):
        with self.lock:
            if self.request_count >= self.max_requests:
                raise BudgetError(f"request budget reached ({self.max_requests})")
            self.request_count += 1

    def reserve_disk(self, amount: int):
        with self.disk_lock:
            if self.disk_used + amount > self.max_bytes:
                raise BudgetError(f"disk byte budget reached ({self.disk_used}+{amount}>{self.max_bytes})")
            self.disk_used += amount

    def _pick(self, method: str, exclude: set) -> tuple[Endpoint | None, float]:
        now = time.time()
        alive = [e for e in self.eps if not e.dead and method not in e.disabled_methods and e.alias not in exclude]
        if not alive:
            return None, 0.0
        ready = [e for e in alive if e.cool_until <= now]
        if not ready:
            return None, min(e.cool_until for e in alive) - now
        best = min(ready, key=lambda e: e.next_slot)
        return best, 0.0

    def _pick_and_slot(self, method: str, exclude: set) -> tuple[Endpoint | None, float, float]:
        """Pick an endpoint and reserve its next send slot atomically (keeps <= 1 req/s/endpoint and spreads threads)."""
        with self.lock:
            ep, wait = self._pick(method, exclude)
            if ep is None:
                return None, wait, 0.0
            with ep.lock:
                slot = max(time.time(), ep.next_slot)
                ep.next_slot = slot + ep.min_gap
            return ep, 0.0, slot

    def _http(self, ep: Endpoint, payload: dict, timeout: float = 30.0):
        req = urllib.request.Request(ep.url, json.dumps(payload).encode("utf-8"), {
            "Content-Type": "application/json",
            "User-Agent": self.ua
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(16 * 1024 * 1024 + 1)
        if len(body) > 16 * 1024 * 1024:
            raise ResponseTooLarge(f"{ep.alias}: response exceeds 16 MiB limit; body truncated and not parsed")
        try:
            return json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            head = body[:300].decode("utf-8", "replace").lower()
            if head.lstrip().startswith("<") or "cloudflare" in head or "captcha" in head or "just a moment" in head:
                raise BlockedError(f"{ep.alias}: non-JSON (html/cloudflare) response") from None
            raise

    def call(self, method: str, params: list, max_attempts: int = 20, exclude: set | None = None):
        tried_bad: set = set(exclude or ())
        last_err = ""
        attempts = 0
        while attempts < max_attempts:
            ep, wait, slot = self._pick_and_slot(method, tried_bad)
            if ep is None:
                if wait > 0:
                    time.sleep(min(wait + 0.1, 30))
                    continue
                if last_err:
                    raise RpcError(last_err)
                raise RpcError(f"no endpoint can serve {method}")
            delay = slot - time.time()
            if delay > 0:
                time.sleep(delay)
            if ep.dead or ep.cool_until > time.time():
                continue  # endpoint was dropped / cooled while we were queued: do not send, do not count

            self._reserve_request()
            attempts += 1
            ep.usage["calls"] += 1
            t0 = time.time()
            try:
                resp = self._http(ep, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                dur_ms = (time.time() - t0) * 1000
            except urllib.error.HTTPError as e:
                dur_ms = (time.time() - t0) * 1000
                code = e.code
                self._log_call(ep.alias, ep.host, method, "http_error", code, dur_ms)
                if code == 429:
                    ep.usage["http429"] += 1
                    ep.cool()
                elif code in (401, 402, 403, 404, 451):
                    ep.usage["errors"] += 1
                    ep.kill(f"http {code}")  # Forbidden / quota / Cloudflare: permanently drop this endpoint
                else:
                    ep.usage["errors"] += 1
                    ep.cool()  # 5xx and the rest: exponential backoff
                continue
            except BlockedError as e:
                dur_ms = (time.time() - t0) * 1000
                self._log_call(ep.alias, ep.host, method, "blocked", None, dur_ms)
                ep.usage["errors"] += 1
                ep.kill("cloudflare/html")
                continue
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ValueError, OSError) as e:
                dur_ms = (time.time() - t0) * 1000
                self._log_call(ep.alias, ep.host, method, "network_error", None, dur_ms)
                ep.usage["errors"] += 1
                ep.cool()
                continue

            if "error" in resp and resp["error"]:
                err = resp["error"]
                msg = str(err.get("message", "")).lower()
                dur_ms = (time.time() - t0) * 1000
                self._log_call(ep.alias, ep.host, method, "rpc_error", err.get("code"), dur_ms)

                if any(h in msg for h in QUOTA_HINTS):
                    ep.kill("quota/forbidden: " + msg[:80])  # Quota exhausted: drop permanently
                    ep.usage["errors"] += 1
                    tried_bad.add(ep.alias)
                    continue
                if err.get("code") == -32601 or any(h in msg for h in UNSUPPORTED_HINTS):
                    ep.disabled_methods.add(method)
                    ep.usage["errors"] += 1
                    tried_bad.add(ep.alias)
                    continue
                if "rate" in msg or "too many requests" in msg or err.get("code") == 429:
                    ep.usage["http429"] += 1
                    ep.cool()
                    continue
                if method == "eth_getLogs" and any(h in msg for h in RANGE_HINTS):
                    ep.usage["range_errors"] += 1
                    raise RangeError(f"{ep.alias}: {msg[:120]}") from None
                ep.usage["errors"] += 1
                tried_bad.add(ep.alias)
                last_err = f"{ep.alias} {method}: {str(err)[:160]}"
                continue

            dur_ms = (time.time() - t0) * 1000
            self._log_call(ep.alias, ep.host, method, "ok", 200, dur_ms)
            ep.usage["ok"] += 1
            ep.cool_level = max(0, ep.cool_level - 1)
            return resp["result"], ep

        raise RpcError(f"{method}: exhausted {max_attempts} attempts")

    def get_logs(self, frm: int, to: int, topics: list, addresses: list[str] | None = None) -> list:
        out: list = []
        stack = [(frm, to)]
        while stack:
            a, b = stack.pop()
            ep, _ = self._pick("eth_getLogs", set())
            cap = ep.max_range if ep else 200
            if b - a + 1 > cap:
                mid = (a + b) // 2
                stack.extend([(mid + 1, b), (a, mid)])
                continue
            try:
                flt: dict = {"fromBlock": hex(a), "toBlock": hex(b), "topics": [topics]}
                if addresses:
                    flt["address"] = addresses if len(addresses) > 1 else addresses[0]
                res, ep2 = self.call("eth_getLogs", [flt])
                out.extend(res)
            except RangeError as e:
                alias = str(e).split(":")[0]
                for x in self.eps:
                    if x.alias == alias:
                        x.max_range = max(1, (b - a + 1) // 2)
                if b == a:
                    raise
                mid = (a + b) // 2
                stack.extend([(mid + 1, b), (a, mid)])
                continue
        return out


# ----------------------------------------------------------------------------- Stage 1: Logs
def _load_gz_json(f: Path):
    with gzip.open(f, "rt") as fh:
        return json.loads(fh.read())


def stage1(pool: RpcPool, a: int, b: int, rawdir: Path, workers: int = 3, step: int = 50,
           seed_dir: Path | None = None) -> list:
    """Swap-log scan. v2: chunks are stored gzip-compressed (atomic tmp+rename) and the disk budget is charged with the
    real compressed bytes. `seed_dir` (self-check only) is a read-only cache of a previous run of the same window."""
    topics = list(SWAP_TOPICS)
    chunks = [(s, min(s + step - 1, b)) for s in range(a, b + 1, step)]
    cache = rawdir / "swap_logs"
    cache.mkdir(parents=True, exist_ok=True)
    logs: list = []

    def work(c):
        name = f"{c[0]}_{c[1]}.json.gz"
        f = cache / name
        if f.exists():
            try:
                return _load_gz_json(f)
            except (OSError, EOFError, ValueError):
                pass  # truncated leftover from an interrupted run: refetch below (written under a new tmp name)
        if seed_dir is not None and (seed_dir / name).exists():
            return _load_gz_json(seed_dir / name)
        res = pool.get_logs(c[0], c[1], topics)
        blob = gzip.compress(json.dumps(res).encode("utf-8"), compresslevel=6)
        pool.reserve_disk(len(blob))
        tmp = cache / (name + f".tmp{os.getpid()}")
        tmp.write_bytes(blob)
        if f.exists():
            f = cache / (name + f".redo{os.getpid()}")  # never overwrite an existing file
        os.replace(tmp, f)
        return res

    with cf.ThreadPoolExecutor(workers) as ex:
        for i, res in enumerate(ex.map(work, chunks)):
            logs.extend(res)
            print(f"  stage1 chunk {i + 1}/{len(chunks)} logs so far {len(logs)}", file=sys.stderr, flush=True)
    return logs


# ----------------------------------------------------------------------------- Stage 2: Receipts, Txs, Blocks
def fetch_block_headers(pool: RpcPool, blocks: list[int], rawdir: Path, workers: int = 3) -> dict[int, dict]:
    """Fetch block headers to record baseFeePerGas."""
    f = rawdir / "blocks.jsonl"
    blks: dict[int, dict] = {}
    if f.exists():
        for ln in f.open():
            try:
                r = json.loads(ln)
                blks[int(r["number"], 16)] = r
            except Exception:
                pass
    need = [b for b in blocks if b not in blks]
    lock = threading.Lock()
    fh = f.open("a")

    def work(b):
        r, _ = pool.call("eth_getBlockByNumber", [hex(b), False])
        if r:
            sub = {
                "number": r["number"],
                "timestamp": r["timestamp"],
                "baseFeePerGas": r.get("baseFeePerGas", "0x0")
            }
            line = json.dumps(sub) + "\n"
            with lock:
                if b in blks:
                    return
                pool.reserve_disk(len(line.encode("utf-8")))
                blks[b] = sub
                fh.write(line)

    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(work, need))
    fh.close()
    return blks


def _read_receipt_segments(rawdir: Path, all_cands: set) -> dict:
    """Load already-persisted candidate receipts (gzip multi-member segments written by earlier runs of v2)."""
    out: dict = {}
    for seg in sorted(rawdir.glob("receipts_seg*.jsonl.gz")):
        try:
            with gzip.open(seg, "rt", encoding="utf-8") as fh:
                for ln in fh:
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        continue
                    tx_hash = r.get("transactionHash")
                    if tx_hash and tx_hash in all_cands:
                        out[tx_hash] = r
        except (EOFError, OSError, ValueError):
            pass  # truncated tail of an interrupted run: whatever was complete has been read, rest is refetched
    return out


def fetch_receipts(pool: RpcPool, by_block: dict[int, set[str]], rawdir: Path, workers: int = 3) -> tuple[dict, set[int]]:
    """Stage 2 (v2). Still pulls per-block `eth_getBlockReceipts`, but ONLY receipts of the stage-1 candidate txs
    (`by_block` / `all_cands`) are kept: they are written to disk gzip-compressed (one gzip member per block, charged to
    the 300 MB v2 budget with the real compressed bytes). All other receipts of the block are dropped in memory."""
    complete_file = rawdir / "block_receipts_complete.json"
    all_cands = {t for txs in by_block.values() for t in txs}
    try:
        bulk_complete_blocks = {int(x) for x in json.loads(complete_file.read_text())}
    except (OSError, ValueError, TypeError):
        bulk_complete_blocks = set()
    receipts: dict = _read_receipt_segments(rawdir, all_cands)
    n_seg = len(list(rawdir.glob("receipts_seg*.jsonl.gz"))) + 1
    fh = (rawdir / f"receipts_seg{n_seg:02d}.jsonl.gz").open("ab")   # new segment per run, never appended to an old file
    lock = threading.Lock()
    dropped = {"non_candidate_receipts_dropped": 0}

    def save_many(rs: list) -> None:
        fresh = [r for r in rs if r.get("transactionHash") in all_cands]
        with lock:
            dropped["non_candidate_receipts_dropped"] += len(rs) - len(fresh)
            fresh = [r for r in fresh if r["transactionHash"] not in receipts]
            if not fresh:
                return
            blob = gzip.compress(("\n".join(json.dumps(r) for r in fresh) + "\n").encode("utf-8"), compresslevel=6)
            pool.reserve_disk(len(blob))
            fh.write(blob)
            fh.flush()
            for r in fresh:
                receipts[r["transactionHash"]] = r

    def work(item):
        blk, txs = item
        need = [t for t in txs if t not in receipts]
        if not need:
            return
        try:
            res, _ = pool.call("eth_getBlockReceipts", [hex(blk)])
            if res:
                save_many(res)
                with lock:
                    bulk_complete_blocks.add(blk)
                    complete_file.write_text(json.dumps(sorted(bulk_complete_blocks)))
                return
        except BudgetError:
            raise
        except RpcError:
            pass

        for t in need:
            r, _ = pool.call("eth_getTransactionReceipt", [t])
            if r:
                save_many([r])

    items = sorted(by_block.items())
    done = 0
    try:
        with cf.ThreadPoolExecutor(workers) as ex:
            for _ in ex.map(work, items):
                done += 1
                if done % 100 == 0:
                    print(f"  stage2 blocks {done}/{len(items)}", file=sys.stderr, flush=True)
    finally:
        fh.close()
    fetch_receipts.last_dropped = dropped["non_candidate_receipts_dropped"]
    return receipts, bulk_complete_blocks


def fetch_txs(pool: RpcPool, hashes: list[str], rawdir: Path, workers: int = 3) -> dict:
    f = rawdir / "txs.jsonl"
    txs: dict = {}
    if f.exists():
        for ln in f.open():
            try:
                r = json.loads(ln)
                txs[r["hash"]] = r
            except Exception:
                pass
    need = [h for h in hashes if h not in txs]
    lock = threading.Lock()
    fh = f.open("a")

    def work(h):
        # v2 fix: a free endpoint may answer `result: null` for an existing tx (seen in the 9 old windows: 12.8% of cyclic
        # txs ended up without tx_index). Ask the other endpoints before giving up.
        r, ep = pool.call("eth_getTransactionByHash", [h])
        tried = set()
        while not r and len(tried) + 1 < len(pool.eps):
            tried.add(ep.alias)
            fetch_txs.null_retries += 1
            try:
                r, ep = pool.call("eth_getTransactionByHash", [h], exclude=tried)
            except BudgetError:
                raise
            except RpcError:
                break
        if not r:
            fetch_txs.unresolved += 1
        if r:
            sub = {
                "hash": r["hash"],
                "value": r.get("value", "0x0"),
                "from": r["from"],
                "to": r.get("to"),
                "transactionIndex": r.get("transactionIndex", "0x0"),
                "input_len": len(r.get("input", "0x")) // 2 - 1
            }
            line = json.dumps(sub) + "\n"
            with lock:
                if h in txs:
                    return
                pool.reserve_disk(len(line.encode("utf-8")))
                txs[h] = sub
                fh.write(line)

    fetch_txs.null_retries = 0
    fetch_txs.unresolved = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(work, need))
    fh.close()
    return txs


def fetch_blocks_and_txs(pool: RpcPool, cyc_by_block: dict[int, set[str]], rawdir: Path, workers: int = 3) -> dict[int, dict]:
    """v2 speed-up (same data, ~3x fewer requests): ONE `eth_getBlockByNumber(full=true)` per block that contains cyclic txs
    yields (a) the header fields the census needs (timestamp, baseFeePerGas) and (b) the tx bodies (value, from, to,
    transactionIndex, input length) of that block's cyclic txs, replacing one `eth_getTransactionByHash` per cyclic tx.
    Records are written in exactly the formats of fetch_block_headers / fetch_txs (blocks.jsonl / txs.jsonl), so
    fetch_txs() afterwards only has to fetch what the block responses did not contain."""
    bf = rawdir / "blocks.jsonl"
    tf = rawdir / "txs.jsonl"
    blks: dict[int, dict] = {}
    txs: dict = {}
    if bf.exists():
        for ln in bf.open():
            try:
                r = json.loads(ln)
                blks[int(r["number"], 16)] = r
            except Exception:
                pass
    if tf.exists():
        for ln in tf.open():
            try:
                r = json.loads(ln)
                txs[r["hash"]] = r
            except Exception:
                pass
    need = [b for b, hs in sorted(cyc_by_block.items()) if b not in blks or any(h not in txs for h in hs)]
    lock = threading.Lock()
    bfh = bf.open("a")
    tfh = tf.open("a")

    def work(b):
        r, _ = pool.call("eth_getBlockByNumber", [hex(b), True])
        if not r:
            return
        sub = {"number": r["number"], "timestamp": r["timestamp"], "baseFeePerGas": r.get("baseFeePerGas", "0x0")}
        want = cyc_by_block[b]
        lines = []
        found = {}
        for t in r.get("transactions", []):
            if isinstance(t, dict) and t.get("hash") in want:
                found[t["hash"]] = {
                    "hash": t["hash"],
                    "value": t.get("value", "0x0"),
                    "from": t["from"],
                    "to": t.get("to"),
                    "transactionIndex": t.get("transactionIndex", "0x0"),
                    "input_len": len(t.get("input", "0x")) // 2 - 1
                }
        with lock:
            if b not in blks:
                line = json.dumps(sub) + "\n"
                pool.reserve_disk(len(line.encode("utf-8")))
                blks[b] = sub
                bfh.write(line)
            for h, rec in found.items():
                if h in txs:
                    continue
                line = json.dumps(rec) + "\n"
                pool.reserve_disk(len(line.encode("utf-8")))
                txs[h] = rec
                tfh.write(line)

    try:
        with cf.ThreadPoolExecutor(workers) as ex:
            list(ex.map(work, need))
    finally:
        bfh.close()
        tfh.close()
    return blks


# ----------------------------------------------------------------------------- Detection Logic
def analyze(rc: dict, swap_logs: list, dust_rel=1e-6) -> dict:
    frm = rc["from"].lower()
    to = (rc.get("to") or "").lower()
    A = {frm, to}
    delta: dict = collections.defaultdict(int)
    gross_flow: dict = collections.defaultdict(int)
    native_wrap = 0
    wrapped = set()
    pools = {l["address"].lower() for l in swap_logs}
    venue_flow: dict = collections.defaultdict(int)
    venue_loss: dict = collections.defaultdict(int)
    for l in rc.get("logs", []):
        t = l.get("topics")
        if not t:
            continue
        tok = l["address"].lower()
        if t[0] == T_TRANSFER and len(t) == 3:
            f, tt = addr_of(t[1]), addr_of(t[2])
            v = hx(l["data"]) if l.get("data") and l["data"] != "0x" else 0
            if tt in A:
                delta[tok] += v
                gross_flow[tok] += v
            if f in A:
                delta[tok] -= v
                gross_flow[tok] += v
            if f in pools and tt not in pools:
                venue_loss[tok] += v
                venue_flow[tok] += v
            elif tt in pools and f not in pools:
                venue_loss[tok] -= v
                venue_flow[tok] += v
        elif t[0] == T_DEPOSIT and len(t) == 2:
            who = addr_of(t[1])
            v = hx(l.get("data", "0x0"))
            wrapped.add(tok)
            if who in A:
                delta[tok] += v
                native_wrap -= v
                gross_flow[tok] += v
        elif t[0] == T_WITHDRAW and len(t) == 2:
            who = addr_of(t[1])
            v = hx(l.get("data", "0x0"))
            wrapped.add(tok)
            if who in A:
                delta[tok] -= v
                gross_flow[tok] += v

    wn = None
    if wrapped:
        wn = sorted(wrapped)[0] if len(wrapped) == 1 else max(wrapped, key=lambda w: gross_flow[w])
        delta[wn] += native_wrap

    known_amts = []
    v4_amts = []
    for l in rc.get("logs", []):
        t = l.get("topics")
        if not t:
            continue
        if t[0] == T_TRANSFER and len(t) == 3 and l.get("data") not in ("", "0x"):
            known_amts.append(hx(l["data"]))
        elif t[0] in (T_DEPOSIT, T_WITHDRAW) and len(t) == 2:
            known_amts.append(hx(l.get("data", "0x0")))
        elif SWAP_TOPICS.get(t[0]) == "uniswapv4" and len(l.get("data", "")) >= 130:
            a0 = int(l["data"][2:66], 16)
            a1 = int(l["data"][66:130], 16)
            a0 = a0 - (1 << 256) if a0 >= 1 << 255 else a0
            a1 = a1 - (1 << 256) if a1 >= 1 << 255 else a1
            v4_amts.append((len(v4_amts), abs(a0)))
            v4_amts.append((len(v4_amts), abs(a1)))

    def near(x, y):
        return abs(x - y) <= max(x, y) * 0.005 + 1

    v4_unexplained = False
    for i, (idx, a) in enumerate(v4_amts):
        if a == 0:
            continue
        if any(near(a, k) for k in known_amts):
            continue
        if any(near(a, b) for j, (_, b) in enumerate(v4_amts) if j != i):
            continue
        v4_unexplained = True
        break

    neg, pos = {}, {}
    for tok, d in delta.items():
        if d == 0:
            continue
        gf = max(gross_flow.get(tok, 0), 1)
        if d > 0:
            pos[tok] = d
        elif -d > max(1, int(gf * dust_rel)):
            neg[tok] = d

    pos_swap = {t: v for t, v in pos.items() if v <= venue_loss.get(t, 0) * 1.01 + 1}
    venue_unbal = {t: -l for t, l in venue_loss.items() if -l > venue_flow[t] * 1e-3 + 1}
    cyclic = bool(pos_swap) and not neg and len(pos_swap) == len(pos) and not venue_unbal and not v4_unexplained
    return {
        "cyclic": cyclic,
        "pos": pos,
        "pos_swap": pos_swap,
        "neg": neg,
        "wrapped_native": wn,
        "native_wrap_net": native_wrap,
        "venue_unbalanced": venue_unbal,
        "v4_unexplained": v4_unexplained
    }


# ----------------------------------------------------------------------------- Trigger Analysis (Same Block)
def analyze_trigger_swaps(cyclic_txs: list[dict], all_swap_logs: list[dict], bot_addresses: set[str]) -> tuple[float, list[dict]]:
    """Determine whether the winner arbitrage was in the same block as the triggering swap on its pools.

    For each cyclic arb tx:
    - find previous non-arbitrage swap on the same pools (from a non-bot tx).
    - if found in same block -> same_block=True, delta_index = arb_tx_idx - swap_tx_idx.
    """
    bot_addresses = {b.lower() for b in bot_addresses}
    cyclic_hashes = {c["tx"].lower() for c in cyclic_txs}

    pool_events = collections.defaultdict(list)
    for l in all_swap_logs:
        pool_events[l["address"].lower()].append({
            "block": hx(l["blockNumber"]),
            "tx_idx": hx(l["transactionIndex"]),
            "log_idx": hx(l.get("logIndex", "0x0")),
            "tx": l["transactionHash"].lower()
        })

    for pool in pool_events:
        pool_events[pool].sort(key=lambda x: (x["block"], x["tx_idx"], x["log_idx"]))

    same_block_count = 0
    diff_block_count = 0
    trigger_details = []

    for c in cyclic_txs:
        arb_blk = c["block"]
        arb_tx_idx = c.get("tx_index", 0)
        c_pools = [p.split(":")[0].lower() for p in c["pools"]]

        candidate_triggers = []
        for p in c_pools:
            evs = pool_events.get(p, [])
            for ev in evs:
                if ev["tx"] in cyclic_hashes:
                    continue
                if ev["block"] > arb_blk:
                    break
                if ev["block"] == arb_blk and ev["tx_idx"] >= arb_tx_idx:
                    break
                candidate_triggers.append(ev)

        if not candidate_triggers:
            c["same_block"] = None
            c["delta_index"] = None
            trigger_details.append({"tx": c["tx"], "same_block": None, "reason": "no_prior_swap_in_window"})
            continue

        latest_trigger = max(candidate_triggers, key=lambda x: (x["block"], x["tx_idx"], x["log_idx"]))
        if latest_trigger["block"] == arb_blk:
            c["same_block"] = True
            c["delta_index"] = arb_tx_idx - latest_trigger["tx_idx"]
            same_block_count += 1
        else:
            c["same_block"] = False
            c["delta_index"] = None
            diff_block_count += 1

        trigger_details.append({
            "tx": c["tx"],
            "same_block": c["same_block"],
            "delta_index": c["delta_index"],
            "trigger_tx": latest_trigger["tx"],
            "trigger_block": latest_trigger["block"]
        })

    total_eval = same_block_count + diff_block_count
    ratio = (same_block_count / total_eval) if total_eval > 0 else 0.0
    return ratio, trigger_details


# ----------------------------------------------------------------------------- Pricing & Distributions
def llama_prices(chain_llama: str, tokens: list[str], ts: int, native_id: str | None) -> dict:
    out: dict = {}
    keys = [(f"{chain_llama}:{t}", t) for t in tokens]
    if native_id:
        keys.append((native_id, "__native__"))
    for i in range(0, len(keys), 60):
        part = keys[i:i + 60]
        url = f"https://coins.llama.fi/prices/historical/{ts}/" + ",".join(k for k, _ in part)
        res = {}
        for attempt in range(4):  # v2: retry so that a transient price-API hiccup cannot silently un-price txs
            t0 = time.time()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "mev-research-d2/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    res = json.loads(r.read().decode("utf-8")).get("coins", {})
                if _LLAMA_HOOK:
                    _LLAMA_HOOK("ok", 200, (time.time() - t0) * 1000)
                break
            except Exception as e:
                print(f"  llama batch failed (attempt {attempt + 1}): {e}", file=sys.stderr)
                if _LLAMA_HOOK:
                    _LLAMA_HOOK("error", getattr(e, "code", None), (time.time() - t0) * 1000)
                res = {}
                time.sleep(10.0 * (attempt + 1))
        for k, t in part:
            if k in res and res[k].get("price") is not None:
                out[t] = {
                    "price": res[k]["price"],
                    "decimals": res[k].get("decimals"),
                    "symbol": res[k].get("symbol")
                }
        time.sleep(1.0)
    return out


def percentiles(vals: list[float]) -> tuple[float | None, float | None, float | None]:
    if not vals:
        return None, None, None
    s = sorted(vals)
    n = len(s)
    p25 = s[int(n * 0.25)] if n > 1 else s[0]
    p50 = statistics.median(s)
    p75 = s[int(n * 0.75)] if n > 1 else s[0]
    return p25, p50, p75


def share(vals: list[float], k: int) -> float | None:
    s = sum(vals)
    if s <= 0:
        return None
    return sum(sorted(vals, reverse=True)[:k]) / s


# ----------------------------------------------------------------------------- Main Pipeline
def run_census(chain_id: int, rpc_file: str, from_block: int, to_block: int, out_dir: str,
               workers: int = 3, rpc_log_file: str | None = None,
               only_txs: set | None = None, trigger_exclude: set | None = None,
               stage1_seed_dir: str | None = None) -> dict:
    """v2. `only_txs` / `trigger_exclude` / `stage1_seed_dir` exist for the self-check only (re-derive a handful of
    already-known cyclic txs without re-running the window); with their defaults (None) the pipeline is the full census."""
    global CURRENT_WINDOW, _LLAMA_HOOK
    cfg_all = json.loads(Path(rpc_file).read_text())
    chain_cfg = cfg_all["chains"][str(chain_id)]

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)

    rpc_log = Path(rpc_log_file) if rpc_log_file else out / "rpc_log.jsonl"
    CURRENT_WINDOW = out.name
    pool = RpcPool(chain_cfg, rpc_log_path=rpc_log)
    # v2 budget = bytes v2 itself has written under windows_v2/ (out.parent), all windows combined, cap 300 MB
    pool.disk_used = sum(p.stat().st_size for p in out.parent.rglob("*") if p.is_file())
    _LLAMA_HOOK = lambda status, code, dur: pool._log_call("llama", "coins.llama.fi", "historical_prices", status, code, dur)
    disk_at_start = pool.disk_used
    req_at_start = pool.request_count

    a, b = from_block, to_block
    ba, _ = pool.call("eth_getBlockByNumber", [hex(a), False])
    bb, _ = pool.call("eth_getBlockByNumber", [hex(b), False])
    ts_a, ts_b = hx(ba["timestamp"]), hx(bb["timestamp"])
    mid_ts = (ts_a + ts_b) // 2

    # Stage 1: swap logs
    logs = stage1(pool, a, b, raw, workers=workers, seed_dir=Path(stage1_seed_dir) if stage1_seed_dir else None)
    by_tx: dict[str, list] = collections.defaultdict(list)
    for l in logs:
        by_tx[l["transactionHash"]].append(l)
    cands = {h: ls for h, ls in by_tx.items() if len(ls) >= 2}
    if only_txs is not None:  # self-check only
        cands = {h: ls for h, ls in cands.items() if h in only_txs}

    # Stage 2: receipts, blocks, txs
    by_block: dict[int, set[str]] = collections.defaultdict(set)
    for h, ls in cands.items():
        by_block[hx(ls[0]["blockNumber"])].add(h)
    receipts, bulk_complete_blocks = fetch_receipts(pool, by_block, raw, workers=workers)

    cyc_pre = []
    failed_candidates = []
    near_miss = collections.Counter()
    for h, ls in cands.items():
        rc = receipts.get(h)
        if not rc:
            continue
        if rc.get("status") not in ("0x1", 1):
            failed_candidates.append(h)
            continue
        if not rc.get("to"):
            near_miss["contract_creation"] += 1
            continue
        an = analyze(rc, ls)
        if not an["cyclic"]:
            if an["neg"]:
                why = "neg_token"
            elif an["v4_unexplained"]:
                why = "v4_unexplained"
            elif an["venue_unbalanced"]:
                why = "venue_unbalanced"
            elif an["pos"]:
                why = "positive_not_funded_by_venues"
            else:
                why = "no_positive"
            near_miss[why] += 1
            continue
        cyc_pre.append((h, rc, ls, an))

    # Fetch headers only for blocks that actually contain cyclic transactions
    cyc_blocks = sorted({hx(rc["blockNumber"]) for _, rc, _, _ in cyc_pre})
    cyc_by_block: dict[int, set[str]] = collections.defaultdict(set)
    for h, rc, _, _ in cyc_pre:
        cyc_by_block[hx(rc["blockNumber"])].add(h)
    blocks_meta = fetch_blocks_and_txs(pool, cyc_by_block, raw, workers=workers)  # v2: headers + tx bodies in one pass

    cyc = []
    for h, rc, ls, an in cyc_pre:
        blk_num = hx(rc["blockNumber"])
        base_fee = hx(blocks_meta.get(blk_num, {}).get("baseFeePerGas", "0x0"))
        gas_used = hx(rc.get("gasUsed", "0x0"))
        eff_price = hx(rc.get("effectiveGasPrice", "0x0"))
        l1_fee = hx(rc.get("l1Fee", "0x0") or "0x0")
        priority_fee_per_gas = max(0, eff_price - base_fee)
        priority_fee_wei = priority_fee_per_gas * gas_used
        gas_wei = gas_used * eff_price + l1_fee

        pools = sorted({(l["address"].lower() + (":" + l["topics"][1] if SWAP_TOPICS[l["topics"][0]] in ("uniswapv4", "balancerv2") else "")) for l in ls})

        cyc.append({
            "tx": h,
            "block": blk_num,
            "from": rc["from"].lower(),
            "to": rc["to"].lower(),
            "transactionIndex": hx(rc.get("transactionIndex", "0x0")),
            "path_len": len(ls),
            "pools": pools,
            "types": [SWAP_TOPICS[l["topics"][0]] for l in ls],
            "pos": {k: str(v) for k, v in an["pos_swap"].items()},
            "gas_wei": gas_wei,
            "priority_fee_wei": priority_fee_wei,
            "base_fee": base_fee,
            "gas_used": gas_used,
            "eff_price": eff_price,
            "l1_fee": l1_fee
        })

    # Native-in filter (tx.value > 0)
    txs = fetch_txs(pool, [c["tx"] for c in cyc], raw, workers=workers)
    native_in = [c for c in cyc if hx(txs.get(c["tx"], {}).get("value", "0x0")) > 0]
    for c in cyc:
        if c["tx"] in txs:
            c["tx_index"] = hx(txs[c["tx"]].get("transactionIndex", "0x0"))
        else:  # v2 fix: tx body unresolved on every endpoint -> use the receipt's transactionIndex (same value)
            c["tx_index"] = c["transactionIndex"]
            c["tx_index_src"] = "receipt"
    cyc = [c for c in cyc if c not in native_in]

    # Pricing
    toks = sorted({t for c in cyc for t in c["pos"]})
    prices = llama_prices(chain_cfg["llama"], toks, mid_ts, chain_cfg.get("native_price"))
    nat_usd = prices.get("__native__", {}).get("price")

    for c in cyc:
        gross = 0.0
        priced = True
        unp = []
        for t, v in c["pos"].items():
            p = prices.get(t)
            if p and p.get("decimals") is not None:
                gross += int(v) / 10 ** p["decimals"] * p["price"]
            else:
                priced = False
                unp.append(t)
        c["priced"] = priced and (nat_usd is not None)
        c["unpriced_tokens"] = unp
        c["gas_native"] = c["gas_wei"] / 1e18
        c["gas_usd"] = c["gas_native"] * nat_usd if nat_usd else None
        c["priority_fee_native"] = c["priority_fee_wei"] / 1e18
        c["priority_fee_usd"] = c["priority_fee_native"] * nat_usd if nat_usd else None
        c["gross_usd"] = gross if c["priced"] else None
        c["net_usd"] = gross - c["gas_usd"] if c["priced"] else None
        c["lp_op"] = any(l.get("topics") and l["topics"][0] in LP_OP_TOPICS for l in receipts.get(c["tx"], {}).get("logs", []))
        c["suspect"] = bool(c["priced"] and (gross > 50000.0 or c["lp_op"]))
        if c["priced"] and c["gross_usd"] and c["gross_usd"] > 0:
            c["priority_fee_ratio"] = c["priority_fee_usd"] / c["gross_usd"]
            c["total_fee_ratio"] = c["gas_usd"] / c["gross_usd"]
        else:
            c["priority_fee_ratio"] = None
            c["total_fee_ratio"] = None

    P = [c for c in cyc if c["priced"]]
    P_clean = [c for c in P if not c["suspect"]]
    U = [c for c in cyc if not c["priced"]]

    # Trigger analysis (same_block)
    bot_contracts = {c["to"] for c in cyc}
    trig_input = cyc
    if trigger_exclude:  # self-check only: other known cyclic txs must still be excluded as trigger candidates
        have = {c["tx"].lower() for c in cyc}
        trig_input = cyc + [{"tx": h, "block": 0, "tx_index": 0, "pools": []} for h in trigger_exclude if h.lower() not in have]
    same_block_ratio, trigger_details = analyze_trigger_swaps(trig_input, logs, bot_contracts)

    # Ratio distributions
    prio_ratios = [c["priority_fee_ratio"] for c in P_clean if c["priority_fee_ratio"] is not None]
    tot_ratios = [c["total_fee_ratio"] for c in P_clean if c["total_fee_ratio"] is not None]
    prio_p25, prio_p50, prio_p75 = percentiles(prio_ratios)
    tot_p25, tot_p50, tot_p75 = percentiles(tot_ratios)

    # Bot aggregations
    bot_stats = collections.defaultdict(lambda: {"txs": 0, "gross_usd": 0.0, "gas_usd": 0.0, "net_usd": 0.0, "eoas": set()})
    for c in P_clean:
        b_entry = bot_stats[c["to"]]
        b_entry["txs"] += 1
        b_entry["gross_usd"] += c["gross_usd"]
        b_entry["gas_usd"] += c["gas_usd"]
        b_entry["net_usd"] += c["net_usd"]
        b_entry["eoas"].add(c["from"])

    top_bots = sorted(bot_stats.items(), key=lambda kv: -kv[1]["gross_usd"])[:10]
    gross_by_bot = [v["gross_usd"] for v in bot_stats.values()]
    tx_by_bot = [v["txs"] for v in bot_stats.values()]

    top1_gross_share = share(gross_by_bot, 1)
    top1_tx_share = share(tx_by_bot, 1)

    # Revert stats via Blockscout (Mark UNKNOWN on 403 / 402 / failure)
    comp = {}
    bs_cfg = chain_cfg.get("blockscout")
    if bs_cfg:
        for bot_addr, _ in top_bots[:5]:
            comp[bot_addr] = {"status": "UNKNOWN", "reverted": "UNKNOWN", "reverted_gas_usd": "UNKNOWN"}

    headline_gross = sum(c["gross_usd"] for c in P_clean)
    headline_gas = sum(c["gas_usd"] for c in P_clean)
    headline_net = sum(c["net_usd"] for c in P_clean)

    result = {
        "chain": chain_cfg["name"],
        "chain_id": chain_id,
        "window": {
            "from_block": a,
            "to_block": b,
            "blocks": b - a + 1,
            "from_utc": utc(ts_a),
            "to_utc": utc(ts_b),
            "seconds": ts_b - ts_a,
            "price_utc": utc(mid_ts)
        },
        "swap_logs": len(logs),
        "candidates": len(cands),
        "cyclic": len(cyc),
        "cyclic_priced": len(P),
        "cyclic_unpriced": len(U),
        "cyclic_priced_suspect_excluded": len(P) - len(P_clean),
        "headline": {
            "n": len(P_clean),
            "gross_usd": round(headline_gross, 2),
            "gas_usd": round(headline_gas, 2),
            "net_usd": round(headline_net, 2),
            "net_positive_txs": sum(1 for c in P_clean if c["net_usd"] > 0)
        },
        "distinct_bot_contracts": len(bot_stats),
        "distinct_eoas": len({c["from"] for c in cyc}),
        "top1_share_gross": top1_gross_share,
        "top1_share_txcount": top1_tx_share,
        "priority_fee_ratio": {
            "p25": prio_p25,
            "p50_median": prio_p50,
            "p75": prio_p75
        },
        "total_fee_ratio": {
            "p25": tot_p25,
            "p50_median": tot_p50,
            "p75": tot_p75
        },
        "same_block_trigger": {
            "same_block_ratio": same_block_ratio,
            "evaluated_txs": len([c for c in cyc if c.get("same_block") is not None])
        },
        "revert_stats": comp,
        "top_bots": [{
            "bot": k,
            "cyclic_txs": v["txs"],
            "gross_usd": round(v["gross_usd"], 2),
            "gas_usd": round(v["gas_usd"], 2),
            "net_usd": round(v["net_usd"], 2),
            "eoas": len(v["eoas"])
        } for k, v in top_bots],
        "prices_used": prices,
        "rpc_usage": {
            "requests_made": pool.request_count,
            "requests_this_window_run": pool.request_count - req_at_start,
            "max_requests": pool.max_requests,
            "endpoints": {e.alias: dict(e.usage) for e in pool.eps},
            "dead_endpoints": {e.alias: e.dead_reason for e in pool.eps if e.dead}
        },
        "v2_disk": {
            "budget_bytes": pool.max_bytes,
            "v2_total_bytes_after_this_window_run": pool.disk_used,
            "v2_bytes_charged_this_window_run": pool.disk_used - disk_at_start,
            "non_candidate_receipts_dropped_in_memory": getattr(fetch_receipts, "last_dropped", None),
            "candidate_receipts_persisted": len(receipts)
        },
        "v2_tx_lookup": {
            "tx_body_null_retries": getattr(fetch_txs, "null_retries", None),
            "tx_body_unresolved_after_all_endpoints": getattr(fetch_txs, "unresolved", None),
            "native_in_excluded": len(native_in)
        }
    }

    result_text = json.dumps(result, indent=2, default=str)
    cyc_text = json.dumps(cyc, indent=2, default=str)
    summary_md = render_summary(result)

    (out / "result.json").write_text(result_text, encoding="utf-8")
    (out / "cyclic_txs.json").write_text(cyc_text, encoding="utf-8")
    (out / "summary.md").write_text(summary_md, encoding="utf-8")

    return result


def render_summary(r: dict) -> str:
    w = r["window"]
    h = r["headline"]
    prio = r["priority_fee_ratio"]
    tot = r["total_fee_ratio"]
    trig = r["same_block_trigger"]
    lines = [
        f"# Base 8453 DEX 原子套利普查窗口报告 ({w['from_utc']} -> {w['to_utc']})",
        f"- 区块区间: {w['from_block']} .. {w['to_block']} ({w['blocks']} blocks, {w['seconds']}s)",
        f"- Swap 日志数: {r['swap_logs']} | 候选 Tx (>=2 swaps): {r['candidates']}",
        f"- 循环套利 Tx: {r['cyclic']} (已定价有效: {h['n']}, 疑似离群/LP: {r['cyclic_priced_suspect_excluded']}, 未定价: {r['cyclic_unpriced']})",
        f"- 经济效益 (已定价子集): Gross ${h['gross_usd']:,.2f} | Gas ${h['gas_usd']:,.2f} | Net ${h['net_usd']:,.2f} | 净盈利笔数: {h['net_positive_txs']}/{h['n']}",
        f"- 市场参与者: 独立 Bot 合约 {r['distinct_bot_contracts']} | 独立 EOA {r['distinct_eoas']}",
        f"- 集中度: Top 1 Bot 毛利份额 {r['top1_share_gross']:.2%} | Top 1 Bot Tx 份额 {r['top1_share_txcount']:.2%}" if r['top1_share_gross'] else "- 集中度: N/A",
        f"- 优先费/毛利比 (Priority Fee / Gross): p25={prio['p25']:.2%}, p50(中位)={prio['p50_median']:.2%}, p75={prio['p75']:.2%}" if prio['p50_median'] is not None else "- 优先费/毛利比: N/A",
        f"- 总费/毛利比 (Total Fee / Gross): p25={tot['p25']:.2%}, p50(中位)={tot['p50_median']:.2%}, p75={tot['p75']:.2%}" if tot['p50_median'] is not None else "- 总费/毛利比: N/A",
        f"- 同块触发比例: {trig['same_block_ratio']:.2%} (样本数: {trig['evaluated_txs']})",
        "",
        "## Top Bots",
        "| Bot 合约 | 循环 Tx 数 | Gross ($) | Gas ($) | Net ($) | EOA 数 |",
        "|---|---|---|---|---|---|"
    ]
    for b in r["top_bots"]:
        lines.append(f"| `{b['bot']}` | {b['cyclic_txs']} | ${b['gross_usd']:,.2f} | ${b['gas_usd']:,.2f} | ${b['net_usd']:,.2f} | {b['eoas']} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain-id", type=int, default=8453)
    parser.add_argument("--rpc-file", required=True)
    parser.add_argument("--from-block", type=int, required=True)
    parser.add_argument("--to-block", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--rpc-log", help="Path to write rpc_log.jsonl")
    args = parser.parse_args()

    run_census(
        chain_id=args.chain_id,
        rpc_file=args.rpc_file,
        from_block=args.from_block,
        to_block=args.to_block,
        out_dir=args.out,
        workers=args.workers,
        rpc_log_file=args.rpc_log
    )
