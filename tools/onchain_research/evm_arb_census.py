#!/usr/bin/env python3
"""Read-only census of INCUMBENT atomic arbitrage on any EVM chain over a block window.

Stage 1: eth_getLogs for swap events of common AMMs -> candidate txs (>=2 swap logs).
Stage 2: receipts -> token deltas of {tx.to, tx.from} -> cyclic-arb test, pricing (DefiLlama), gas.
Stage 3: competition signal for top bots (reverted txs via Blockscout, if available).
Output: JSON + markdown. Stdlib only. Never signs/sends anything.

  python3 tools/onchain_research/evm_arb_census.py --chain-id 130 --rpc-file tools/onchain_research/rpc_pools.json \
      --hours 6 --out <dir>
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
    "Mint(address,address,int24,int24,uint128,uint256,uint256)", "Burn(address,int24,int24,uint128,uint256,uint256)",
    "Collect(address,address,int24,int24,uint128,uint128)", "Mint(address,uint256,uint256)", "Burn(address,uint256,uint256,address)",
    "ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)")}



assert topic("Swap(address,uint256,uint256,uint256,uint256,address)") == \
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", "keccak self-test failed"

# ----------------------------------------------------------------------------- event catalogue
SWAP_SIGS = {
    "uniswapv2": "Swap(address,uint256,uint256,uint256,uint256,address)",
    "v3like": "Swap(address,address,int256,int256,uint160,uint128,int24)",  # UniV3, Algebra v1/Integral, Sushi V3 ...
    "v3like_pancake": "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
    "algebra_fee": "Swap(address,address,int256,int256,uint160,uint128,int24,uint24,uint24)",
    "uniswapv4": "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)",
    "solidly": "Swap(address,address,uint256,uint256,uint256,uint256)",  # Velodrome/Aerodrome/Solidly forks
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

ENV_FILE = Path.home() / ".config/mev-research/base_rpc.env"


def read_env_file(path: Path = ENV_FILE) -> dict:
    out = {}
    try:
        for ln in path.read_text().splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def utc(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


# ----------------------------------------------------------------------------- RPC pool
class RpcError(RuntimeError):
    pass


class RangeError(RpcError):
    pass


class ResponseTooLarge(RpcError):
    pass


class Endpoint:
    def __init__(self, spec: dict, url: str):
        self.alias = spec["alias"]
        self.url = url
        self.tier = spec.get("tier", 0)
        self.min_gap = 1.0 / min(float(spec.get("rps", 3)), 3.0)
        self.max_range = int(spec.get("max_range", 1000))
        self.next_slot = 0.0
        self.cool_until = 0.0
        self.strikes = 0
        self.cool_level = 0
        self.disabled_methods: set = set()
        self.last_error: dict | None = None
        self.dead = False
        self.lock = threading.Lock()
        self.usage = collections.Counter()  # calls, ok, http429, errors, range_errors


RANGE_HINTS = ("range", "exceed", "too many", "more than", "response size", "response is too big", "too big", "payload", "limit", "too large", "max results",
               "query returned", "block span")
UNSUPPORTED_HINTS = ("method not found", "the method does not exist")


class RpcPool:
    def __init__(self, cfg: dict, quiet: bool = False):
        self.cfg = cfg
        self.ua = cfg.get("user_agent", "evm-arb-census/0.1")
        # T2 T086: public-only configs do not read any secrets file.
        env = {**(read_env_file() if any(e.get("env") for e in cfg["endpoints"]) else {}), **os.environ}
        self.eps: list[Endpoint] = []
        self.skipped: list[str] = []
        for spec in cfg["endpoints"]:
            if spec.get("env"):
                url = env.get(spec["env"])
                if not url:
                    self.skipped.append(f'{spec["alias"]}: env var not set')
                    continue
            else:
                url = spec["url"]
            self.eps.append(Endpoint(spec, url))
        if not self.eps:
            raise SystemExit("no usable RPC endpoints")
        self.fallbacks: list[dict] = []  # tier>0 usage reasons
        self._fb_seen: set = set()
        self.lock = threading.Lock()
        self.quiet = quiet
        self.max_requests = int(cfg.get("max_requests", 300000))
        self.request_count = 0
        self.max_bytes = int(cfg.get("max_bytes", 8 * 1024**3))
        self.disk_used = 0
        self.disk_lock = threading.Lock()
        self.request_ledger = Path(os.environ["NC_REQUEST_LEDGER"]) if os.environ.get("NC_REQUEST_LEDGER") else None
        self.deadline_epoch = float(os.environ["NC_DEADLINE_EPOCH"]) if os.environ.get("NC_DEADLINE_EPOCH") else None

    def _reserve_request(self):
        with self.lock:
            deadline_epoch = getattr(self, "deadline_epoch", None)
            if deadline_epoch is not None and time.time() >= deadline_epoch:
                raise RpcError("global campaign deadline reached")
            request_ledger = getattr(self, "request_ledger", None)
            if request_ledger:
                request_ledger.parent.mkdir(parents=True, exist_ok=True)
                try:
                    state = json.loads(request_ledger.read_text())
                except (OSError, ValueError):
                    state = {"requests_used": 0}
                used = int(state.get("requests_used", 0))
                if used >= self.max_requests:
                    raise RpcError(f"global request budget reached ({self.max_requests})")
                state["requests_used"] = used + 1
                tmp = request_ledger.with_suffix(request_ledger.suffix + ".part")
                tmp.write_text(json.dumps(state, sort_keys=True) + "\n")
                os.replace(tmp, request_ledger)
            if self.request_count >= self.max_requests:
                raise RpcError(f"request budget reached ({self.max_requests})")
            self.request_count += 1

    def reserve_disk(self, amount: int):
        with self.disk_lock:
            if self.disk_used + amount > self.max_bytes:
                raise RpcError(f"disk byte budget reached ({self.disk_used}+{amount}>{self.max_bytes})")
            self.disk_used += amount

    # -- endpoint selection
    def _pick(self, method: str, exclude: set) -> tuple[Endpoint | None, float]:
        now = time.time()
        alive = [e for e in self.eps if not e.dead and method not in e.disabled_methods and e.alias not in exclude]
        if not alive:
            return None, 0.0
        ready = [e for e in alive if e.cool_until <= now]
        if not ready:
            return None, min(e.cool_until for e in alive) - now
        mt = min(e.tier for e in ready)
        # tier 0 preferred; lower tiers only when all of the better tier are cooling/disabled/excluded
        best = min((e for e in ready if e.tier == mt), key=lambda e: e.next_slot)
        if mt > 0:
            reason = f"all tier<{mt} endpoints unavailable for {method} (cooling/disabled/excluded)"
            key = (best.alias, reason)
            with self.lock:
                if key not in self._fb_seen:
                    self._fb_seen.add(key)
                    self.fallbacks.append({"alias": best.alias, "tier": mt, "reason": reason,
                                           "at": utc(int(now))})
        return best, 0.0

    def _http(self, ep: Endpoint, payload: dict, timeout: float = 40.0):
        with ep.lock:
            slot = max(time.time(), ep.next_slot)
            ep.next_slot = slot + ep.min_gap
        d = slot - time.time()
        if d > 0:
            deadline_epoch = getattr(self, "deadline_epoch", None)
            if deadline_epoch is not None and time.time()+d >= deadline_epoch:
                raise RpcError("global campaign deadline reached before request slot")
            time.sleep(d)
        req = urllib.request.Request(ep.url, json.dumps(payload).encode(),
                                     {"Content-Type": "application/json", "User-Agent": self.ua})
        deadline_epoch = getattr(self, "deadline_epoch", None)
        if deadline_epoch is not None: timeout=min(timeout,max(.1,deadline_epoch-time.time()))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise ResponseTooLarge("response exceeds 8 MiB limit; body truncated and not parsed")
        return json.loads(body)

    def call(self, method: str, params: list, max_attempts: int = 12):
        tried_bad: set = set()
        last_err = ""
        saw_incomplete_read = False
        for attempt in range(max_attempts):
            self._reserve_request()
            ep, wait = self._pick(method, tried_bad)
            if ep is None:
                if last_err and wait == 0:
                    raise RpcError(last_err)
                if wait > 0:
                    sleep_for=min(wait + 0.05, 30)
                    deadline_epoch = getattr(self, "deadline_epoch", None)
                    if deadline_epoch is not None:sleep_for=min(sleep_for,max(0,deadline_epoch-time.time()))
                    if sleep_for<=0:raise RpcError("global campaign deadline reached during endpoint cooldown")
                    time.sleep(sleep_for)
                    continue
                raise RpcError(f"no endpoint can serve {method}")
            ep.usage["calls"] += 1
            try:
                resp = self._http(ep, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            except urllib.error.HTTPError as e:
                code = e.code
                if code == 429:
                    ep.usage["http429"] += 1
                    ep.cool_level = min(ep.cool_level + 1, 6)
                    ep.cool_until = time.time() + min(2 ** ep.cool_level, 60)
                elif code in (400, 401, 403, 404):
                    ep.usage["errors"] += 1
                    ep.strikes += 1
                    if ep.strikes >= 3:
                        ep.dead = True
                else:
                    ep.usage["errors"] += 1
                    ep.cool_level = min(ep.cool_level + 1, 6)
                    ep.cool_until = time.time() + min(2 ** ep.cool_level, 60)
                continue
            except ResponseTooLarge as e:
                ep.usage["errors"] += 1
                ep.last_error = {"type": type(e).__name__, "message": str(e), "truncated": True}
                if method == "eth_getLogs":
                    raise RangeError(f"{ep.alias}: response is too big (>8 MiB)") from None
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError, OSError) as e:
                ep.usage["errors"] += 1
                ep.last_error = {"type": type(e).__name__, "message": str(e)[:240], "truncated": isinstance(e, http.client.IncompleteRead)}
                saw_incomplete_read = saw_incomplete_read or isinstance(e, http.client.IncompleteRead)
                ep.cool_level = min(ep.cool_level + 1, 6)
                ep.cool_until = time.time() + min(2 ** ep.cool_level, 60)
                continue
            if "error" in resp and resp["error"]:
                err = resp["error"]
                msg = str(err.get("message", "")).lower()
                if err.get("code") == -32601 or any(h in msg for h in UNSUPPORTED_HINTS):
                    ep.disabled_methods.add(method)
                    ep.usage["errors"] += 1
                    continue
                if "rate" in msg and ("limit" in msg or "exceeded" in msg) or "too many requests" in msg \
                        or err.get("code") == 429:
                    ep.usage["http429"] += 1
                    ep.cool_level = min(ep.cool_level + 1, 6)
                    ep.cool_until = time.time() + min(2 ** ep.cool_level, 60)
                    continue
                if method == "eth_getLogs" and any(h in msg for h in RANGE_HINTS):
                    ep.usage["range_errors"] += 1
                    raise RangeError(f"{ep.alias}: {msg[:120]}") from None
                ep.usage["errors"] += 1
                if any(h in msg for h in ("usage limit", "upgrade", "quota", "plan")):
                    ep.dead = True  # plan/quota exhausted: stop using this endpoint
                    self.fallbacks.append({"alias": ep.alias, "tier": ep.tier, "reason": "endpoint quota exhausted -> dropped",
                                           "at": utc(int(time.time()))})
                if method == "eth_getLogs":
                    # Non-rate query/data failures can reflect range or pruned history; retry smaller.
                    ep.usage["range_errors"] += 1
                    raise RangeError(f"{ep.alias}: {msg[:120]}") from None
                tried_bad.add(ep.alias)
                last_err = f"{ep.alias} {method}: {str(err)[:160]}"
                continue
            ep.usage["ok"] += 1
            ep.strikes = 0
            ep.cool_level = max(0, ep.cool_level - 1) if ep.cool_until < time.time() else ep.cool_level
            return resp["result"], ep
        if method == "eth_getLogs" and saw_incomplete_read:
            raise RangeError(f"eth_getLogs: IncompleteRead after {max_attempts} bounded attempts")
        raise RpcError(f"{method}: exhausted {max_attempts} attempts")

    def usage_report(self) -> dict:
        return {"_pool": {"requests": self.request_count, "max_requests": self.max_requests}, **{e.alias: {"tier": e.tier, **dict(e.usage), "max_range_learned": e.max_range,
                          "dead": e.dead, "disabled_methods": sorted(e.disabled_methods), "last_error": e.last_error} for e in self.eps}
                }

    # -- getLogs with adaptive range
    def get_logs(self, frm: int, to: int, topics: list, addresses: list[str] | None = None) -> list:
        mt = int(self.cfg.get("max_topics", 0) or 0)
        if mt and len(topics) > mt:
            return [x for i in range(0, len(topics), mt) for x in self.get_logs(frm, to, topics[i:i + mt], addresses)]
        out: list = []
        stack = [(frm, to)]
        while stack:
            a, b = stack.pop()
            ep, _ = self._pick("eth_getLogs", set())
            cap = ep.max_range if ep else 500
            if b - a + 1 > cap:
                mid = (a + b) // 2
                stack.extend([(mid + 1, b), (a, mid)])
                continue
            try:
                flt = {"fromBlock": hex(a), "toBlock": hex(b), "topics": [topics]}
                if addresses: flt["address"] = addresses if len(addresses) > 1 else addresses[0]
                res, ep2 = self.call("eth_getLogs", [flt])
            except RangeError as e:
                # learn smaller cap on the endpoint that complained
                alias = str(e).split(":")[0]
                for x in self.eps:
                    if x.alias == alias:
                        x.max_range = max(1, (b - a + 1) // 2)
                if b == a:
                    raise
                mid = (a + b) // 2
                stack.extend([(mid + 1, b), (a, mid)])
                continue
            out.extend(res)
        return out


# ----------------------------------------------------------------------------- helpers
def hx(x) -> int:
    return int(x, 16) if isinstance(x, str) else int(x or 0)


def addr_of(topic_hex: str) -> str:
    return "0x" + topic_hex[-40:].lower()


def http_json(url: str, timeout=30, ua="Mozilla/5.0 evm-arb-census/0.1", retries=4):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(8 * 1024 * 1024 + 1)
            if len(body) > 8 * 1024 * 1024:
                raise RpcError("response exceeds 8 MiB limit; body truncated and not parsed")
            return json.loads(body)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 ** (i + 1))
                continue
            raise
        except Exception as e:  # noqa
            last = e
            if isinstance(e, http.client.IncompleteRead):
                # Preserve diagnostic metadata; a partial body is never treated as valid JSON.
                last = RpcError(f"IncompleteRead partial_bytes={len(e.partial)} expected={e.expected}")
            time.sleep(2 ** (i + 1))
    raise RpcError(f"http_json failed: {type(last).__name__}")


def find_block_at(pool: RpcPool, target_ts: int, latest: int, latest_ts: int, bt_guess: float) -> int:
    """Block whose timestamp is ~target_ts (secant refinement, <=6 RPC calls; exact block labelled by caller)."""
    def ts_of(n):
        r, _ = pool.call("eth_getBlockByNumber", [hex(n), False])
        return hx(r["timestamp"])
    guess = max(1, latest - int((latest_ts - target_ts) / bt_guess))
    for _ in range(5):
        t = ts_of(guess)
        if abs(t - target_ts) <= max(2 * bt_guess, 2):
            break
        rate = max((latest_ts - t) / max(latest - guess, 1), 0.01) if latest > guess else bt_guess
        guess = max(1, min(latest, guess + int((target_ts - t) / rate)))
    return guess


# ----------------------------------------------------------------------------- stage 1
def stage1(pool: RpcPool, a: int, b: int, rawdir: Path, workers: int, step: int = 4000,
           addresses: list[str] | None = None, address_topics: dict[str, list[str]] | None = None) -> list:
    topics = list(SWAP_TOPICS)
    chunks = [(s, min(s + step - 1, b)) for s in range(a, b + 1, step)]
    cache = rawdir / "swap_logs"
    cache.mkdir(parents=True, exist_ok=True)
    if address_topics:
        by_topic={t:[addr for addr in addresses or [] if t in address_topics.get(addr,[])]
                  for t in sorted({t for addr in addresses or [] for t in address_topics.get(addr,[])})}
        addr_groups=[(t,[g[i:i+100] for i in range(0,len(g),100)]) for t,g in by_topic.items()]
    else:
        addr_groups=[(topics,[addresses[i:i+100] for i in range(0,len(addresses),100)] if addresses else [None])]
    addr_tag = hashlib.sha256(json.dumps({"addresses":addresses or [],"topics":address_topics or {}},sort_keys=True).encode()).hexdigest()[:10]
    logs: list = []

    def work(c):
        suffix = f"_{addr_tag}" if addresses else ""
        f = cache / f"{c[0]}_{c[1]}{suffix}.json.gz"
        if f.exists():
            return json.loads(gzip.open(f, "rt").read())
        res = []
        for topic_list, groups in addr_groups:
            for group in groups:
                res.extend(pool.get_logs(c[0], c[1], topic_list if isinstance(topic_list,list) else [topic_list], group))
        payload = json.dumps(res)
        pool.reserve_disk(len(payload.encode()))
        with gzip.open(f, "wt") as fh:
            fh.write(payload)
        return res

    with cf.ThreadPoolExecutor(workers) as ex:
        for i, res in enumerate(ex.map(work, chunks)):
            logs.extend(res)
            print(f"  stage1 chunk {i + 1}/{len(chunks)} logs so far {len(logs)}", file=sys.stderr, flush=True)
    return logs


# ----------------------------------------------------------------------------- stage 2
def fetch_receipts(pool: RpcPool, by_block: dict, rawdir: Path, workers: int) -> tuple[dict, set[int]]:
    """Return receipts and blocks whose complete receipt sets were fetched."""
    rc_file = rawdir / "receipts.jsonl"
    receipts: dict = {}
    complete_file = rawdir / "block_receipts_complete.json"
    try: bulk_complete_blocks = {int(x) for x in json.loads(complete_file.read_text())}
    except (OSError, ValueError, TypeError): bulk_complete_blocks = set()
    if rc_file.exists():
        for ln in rc_file.open():
            try:
                r = json.loads(ln)
                receipts[r["transactionHash"]] = r
            except Exception:  # noqa
                pass
    lock = threading.Lock()
    fh = rc_file.open("a")
    bulk_ok = [True]

    def save(r):
        line = json.dumps(r) + "\n"
        with lock:
            if r["transactionHash"] in receipts:
                return
            pool.reserve_disk(len(line.encode()))
            receipts[r["transactionHash"]] = r
            fh.write(line)

    def work(item):
        blk, txs = item
        need = [t for t in txs if t not in receipts]
        if not need:
            return
        if len(need) >= 4 and bulk_ok[0]:
            try:
                res, _ = pool.call("eth_getBlockReceipts", [hex(blk)])
                if res:
                    for r in res:
                        save(r)
                    with lock:
                        bulk_complete_blocks.add(blk)
                        complete_file.write_text(json.dumps(sorted(bulk_complete_blocks)))
                    return
            except RpcError:
                bulk_ok[0] = False
        for t in need:
            r, _ = pool.call("eth_getTransactionReceipt", [t])
            if r:
                save(r)

    items = sorted(by_block.items())
    done = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        for _ in ex.map(work, items):
            done += 1
            if done % 100 == 0:
                print(f"  stage2 blocks {done}/{len(items)}", file=sys.stderr, flush=True)
    fh.close()
    return receipts, bulk_complete_blocks


def fetch_actor_failure_receipts(pool: RpcPool, frm: int, to: int, actors: set[str], rawdir: Path,
                                 workers: int = 1) -> tuple[list[dict], set[int], dict]:
    """Scan every block, including no-Swap blocks; validate full-block receipt coverage.

    If eth_getBlockReceipts is unavailable or incomplete, enumerate block tx hashes and
    request receipts individually. Per-block completion is durable and resumable.
    """
    cache = rawdir / "actor_failure_receipts.jsonl"
    complete_path = rawdir / "actor_failure_blocks_complete.jsonl"
    complete=set()
    if complete_path.exists():
        for line in complete_path.read_text().splitlines():
            try:complete.add(int(line))
            except ValueError:continue
    actors = {a.lower() for a in actors}
    found = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            try:
                r = json.loads(line); found[r["transactionHash"].lower()] = r
            except (ValueError, KeyError):
                continue
    unknown_blocks = []
    for block_num in range(frm, to + 1):
        if block_num in complete: continue
        block, _ = pool.call("eth_getBlockByNumber", [hex(block_num), False])
        tx_hashes = [x if isinstance(x, str) else x.get("hash") for x in block.get("transactions", [])]
        tx_hashes = [x for x in tx_hashes if x]
        got = None
        try:
            got, _ = pool.call("eth_getBlockReceipts", [hex(block_num)])
        except RpcError:
            got = None
        if not isinstance(got, list) or {str(r.get("transactionHash", "")).lower() for r in got} != {h.lower() for h in tx_hashes}:
            got = []
            block_ok = True
            for txh in tx_hashes:
                try:
                    receipt, _ = pool.call("eth_getTransactionReceipt", [txh])
                    if not receipt: block_ok = False
                    else: got.append(receipt)
                except RpcError:
                    block_ok = False
                    break
            if not block_ok or len(got) != len(tx_hashes):
                unknown_blocks.append(block_num)
                continue
        if any(not r.get("from") for r in got):
            unknown_blocks.append(block_num)
            for r in got:
                actor=(r.get("from") or "").lower()
                if actor in actors and str(r.get("status", "")).lower() in ("0x0", "0", "false"):
                    txh=str(r.get("transactionHash", "")).lower()
                    if txh and txh not in found:
                        line=json.dumps(r,separators=(",", ":"))+"\n";pool.reserve_disk(len(line.encode()))
                        with cache.open("a") as fh:fh.write(line)
                        found[txh]=r
            continue
        for r in got:
            actor = (r.get("from") or "").lower()
            if actor in actors and str(r.get("status", "")).lower() in ("0x0", "0", "false"):
                txh = str(r.get("transactionHash", "")).lower()
                if txh and txh not in found:
                    line = json.dumps(r, separators=(",", ":")) + "\n"
                    pool.reserve_disk(len(line.encode()))
                    with cache.open("a") as fh: fh.write(line)
                    found[txh] = r
        complete.add(block_num)
        line=f"{block_num}\n";pool.reserve_disk(len(line.encode()))
        with complete_path.open("a") as fh:fh.write(line)
    requested = set(range(frm, to+1))
    meta = {"blocks_requested": len(requested), "blocks_complete": len(requested & complete),
            "blocks_unknown_this_run": unknown_blocks,
            "coverage": "COMPLETE" if requested <= complete else "PARTIAL"}
    return list(found.values()), complete, meta


def fetch_txs(pool: RpcPool, hashes: list, rawdir: Path, workers: int) -> dict:
    """eth_getTransactionByHash for given hashes (cached in raw/txs.jsonl) -> {hash: tx(subset)}."""
    f = rawdir / "txs.jsonl"
    txs: dict = {}
    if f.exists():
        for ln in f.open():
            try:
                r = json.loads(ln)
                txs[r["hash"]] = r
            except Exception:  # noqa
                pass
    need = [h for h in hashes if h not in txs]
    lock = threading.Lock()
    fh = f.open("a")

    def work(h):
        r, _ = pool.call("eth_getTransactionByHash", [h])
        if r:
            sub = {"hash": r["hash"], "value": r.get("value", "0x0"), "from": r["from"], "to": r.get("to"),
                   "input_len": len(r.get("input", "0x")) // 2 - 1}
            line = json.dumps(sub) + "\n"
            with lock:
                if h in txs: return
                pool.reserve_disk(len(line.encode()))
                txs[h] = sub
                fh.write(line)

    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(work, need))
    fh.close()
    return txs


def analyze(rc: dict, swap_logs: list, dust_rel=1e-6) -> dict:
    """Token-delta accounting for A={tx.to, tx.from}. Returns analysis dict (always)."""
    frm = rc["from"].lower()
    to = (rc.get("to") or "").lower()
    A = {frm, to}
    delta: dict = collections.defaultdict(int)
    gross_flow: dict = collections.defaultdict(int)
    native_wrap = 0
    wrapped = set()
    pools = {l["address"].lower() for l in swap_logs}
    venue_flow: dict = collections.defaultdict(int)
    venue_loss: dict = collections.defaultdict(int)  # token -> net amount that left swap venues to non-venues
    for l in rc["logs"]:
        t = l["topics"]
        if not t:
            continue
        tok = l["address"].lower()
        if t[0] == T_TRANSFER and len(t) == 3:
            f, tt = addr_of(t[1]), addr_of(t[2])
            v = hx(l["data"]) if l["data"] and l["data"] != "0x" else 0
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
            v = hx(l["data"])
            wrapped.add(tok)
            if who in A:
                delta[tok] += v
                native_wrap -= v
                gross_flow[tok] += v
        elif t[0] == T_WITHDRAW and len(t) == 2:
            who = addr_of(t[1])
            v = hx(l["data"])
            wrapped.add(tok)
            if who in A:
                delta[tok] -= v  # unwrapped native is assumed spent/forwarded (cannot be traced w/o call traces)
                gross_flow[tok] += v
    # native-equivalent: fold wrap offsets into the (single) wrapped-native token
    wn = None
    if wrapped:
        wn = sorted(wrapped)[0] if len(wrapped) == 1 else max(wrapped, key=lambda w: gross_flow[w])
        delta[wn] += native_wrap  # deposit already +wad WETH, native paid -wad => net 0; withdraw symmetrical
        if wn in delta and delta[wn] == 0:
            pass
    # Uniswap V4 native-currency legs emit no ERC20 Transfer: every V4 swap amount must be explained by a
    # Transfer / wrap amount / another swap's amount, otherwise a native leg is probably hidden.
    known_amts = []
    v4_amts = []
    for l in rc["logs"]:
        t = l["topics"]
        if not t:
            continue
        if t[0] == T_TRANSFER and len(t) == 3 and l["data"] not in ("", "0x"):
            known_amts.append(hx(l["data"]))
        elif t[0] in (T_DEPOSIT, T_WITHDRAW) and len(t) == 2:
            known_amts.append(hx(l["data"]))
        elif SWAP_TOPICS.get(t[0]) == "uniswapv4" and len(l["data"]) >= 130:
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
    # dust-aware sign classification
    neg, pos = {}, {}
    for tok, d in delta.items():
        if d == 0:
            continue
        gf = max(gross_flow.get(tok, 0), 1)
        if d > 0:
            pos[tok] = d
        elif -d > max(1, int(gf * dust_rel)):
            neg[tok] = d
    # a profit must be funded by the swap venues (net outflow of venues >= profit), otherwise it is
    # unrelated income (lending/flash-loan principal, airdrop, mint ...)
    pos_swap = {t: v for t, v in pos.items() if v <= venue_loss.get(t, 0) * 1.01 + 1}
    # closed loop: no token may be net-absorbed by the venues (that would be a one-sided dump / free-token sale)
    venue_unbal = {t: -l for t, l in venue_loss.items() if -l > venue_flow[t] * 1e-3 + 1}
    cyclic = bool(pos_swap) and not neg and len(pos_swap) == len(pos) and not venue_unbal and not v4_unexplained
    return {"cyclic": cyclic, "pos": pos, "pos_swap": pos_swap, "neg": neg, "wrapped_native": wn,
            "native_wrap_net": native_wrap, "venue_unbalanced": venue_unbal, "v4_unexplained": v4_unexplained}


# ----------------------------------------------------------------------------- pricing
def llama_prices(chain_llama: str, tokens: list, ts: int, native_id: str | None) -> dict:
    """returns {token_lower: {price, decimals, symbol}}; native keyed by '__native__'."""
    out: dict = {}
    keys = [(f"{chain_llama}:{t}", t) for t in tokens]
    if native_id:
        keys.append((native_id, "__native__"))
    for i in range(0, len(keys), 60):
        part = keys[i:i + 60]
        url = f"https://coins.llama.fi/prices/historical/{ts}/" + ",".join(k for k, _ in part)
        try:
            res = http_json(url).get("coins", {})
        except Exception as e:  # noqa
            print(f"  llama batch failed: {e}", file=sys.stderr)
            res = {}
        for k, t in part:
            if k in res and res[k].get("price") is not None:
                out[t] = {"price": res[k]["price"], "decimals": res[k].get("decimals"), "symbol": res[k].get("symbol"),
                          "confidence": res[k].get("confidence")}
        time.sleep(1.0)
    return out


# ----------------------------------------------------------------------------- competition (Blockscout)
def bot_revert_stats(bs: dict, bot: str, t0: int, t1: int, native_usd: float | None, max_pages=40) -> dict:
    base = bs["url"]
    q = {}
    if bs.get("apikey_env"):
        k = {**read_env_file(), **os.environ}.get(bs["apikey_env"])
        if k:
            q["apikey"] = k
    total = rev = 0
    rev_fee_wei = 0
    ok_fee_wei = 0
    nxt = None
    pages = 0
    truncated = False
    reached_start = False
    try:
        while pages < max_pages:
            params = dict(q)
            if nxt:
                params.update({k: str(v) for k, v in nxt.items()})
            url = f"{base}/addresses/{bot}/transactions?" + urllib.parse.urlencode(params)
            d = http_json(url)
            pages += 1
            for it in d.get("items", []):
                ts = int(dt.datetime.fromisoformat(it["timestamp"].replace("Z", "+00:00")).timestamp())
                if ts < t0:
                    reached_start = True
                    break
                if ts > t1:
                    continue
                if (it.get("to") or {}).get("hash", "").lower() != bot:
                    continue
                total += 1
                fee = int((it.get("fee") or {}).get("value") or 0)
                if it.get("status") == "error" or it.get("result", "") not in ("success", ""):
                    rev += 1
                    rev_fee_wei += fee
                else:
                    ok_fee_wei += fee
            if reached_start:
                break
            nxt = d.get("next_page_params")
            if not nxt:
                reached_start = True
                break
            time.sleep(0.5)
        if not reached_start:
            truncated = True
    except Exception as e:  # noqa
        return {"status": "UNKNOWN", "error": type(e).__name__ + ": " + str(e)[:100]}
    r = {"status": "OK" if not truncated else "TRUNCATED(lower bound)", "txs_to_bot": total, "reverted": rev,
         "reverted_gas_native": rev_fee_wei / 1e18, "success_gas_native": ok_fee_wei / 1e18, "pages": pages}
    if native_usd:
        r["reverted_gas_usd"] = rev_fee_wei / 1e18 * native_usd
    return r


# ----------------------------------------------------------------------------- main
def share(vals: list, k: int) -> float | None:
    s = sum(vals)
    if s <= 0:
        return None
    return sum(sorted(vals, reverse=True)[:k]) / s


def is_dust(gross_usd: float, gas_usd: float, min_gross_usd: float) -> bool:
    return gross_usd < max(min_gross_usd, gas_usd)


def net_after_observed_failures(success_net_usd: float | None, failed_fee_usd: float | None) -> float | None:
    if success_net_usd is None or failed_fee_usd is None:
        return None
    return success_net_usd - failed_fee_usd


def evaluate_gate(sample_hours: float, n: int, gross_usd: float | None, trimmed_daily_net_usd: float | None,
                  trimmed_hourly_net_usd: float | None, top1_share: float | None, failure_coverage: str,
                  value_coverage: str = "COMPLETE") -> dict:
    degenerate = []
    if sample_hours < 24: degenerate.append("sample_hours<24")
    if n < 20: degenerate.append("priced_n<20")
    if gross_usd is None or gross_usd <= 1e-9: degenerate.append("gross_denominator<=1e-9")
    if top1_share is None: degenerate.append("top1_denominator<=0")
    if degenerate:
        return {"status":"DEGENERATE","excluded_from_total":True,"reasons":degenerate}
    if trimmed_hourly_net_usd is not None and trimmed_hourly_net_usd <= 6.6 and value_coverage == "COMPLETE":
        return {"status":"STOP","excluded_from_total":False,"reasons":["observed_trimmed_hourly_net<=6.6; missing revert fees can only reduce net"]}
    if top1_share >= 0.60 and value_coverage == "COMPLETE":
        return {"status":"STOP","excluded_from_total":False,"reasons":["top1_share>=0.60"]}
    if value_coverage != "COMPLETE":
        return {"status":"UNKNOWN_PARTIAL_COVERAGE","excluded_from_total":True,"reasons":["priced_or_receipt_coverage_incomplete"]}
    if trimmed_daily_net_usd is None or trimmed_hourly_net_usd is None or failure_coverage != "COMPLETE":
        return {"status":"UNKNOWN_PARTIAL_COVERAGE","excluded_from_total":True,
                "reasons":["trimmed_net_or_revert_fee_unknown","failure_coverage_not_complete"]}
    if trimmed_daily_net_usd >= 500 and top1_share < 0.60:
        return {"status":"PASS","excluded_from_total":False,"reasons":["trimmed_daily_net>=500","top1_share<0.60"]}
    if trimmed_hourly_net_usd <= 6.6 or top1_share >= 0.60:
        return {"status":"STOP","excluded_from_total":False,
                "reasons":[x for x,ok in (("trimmed_hourly_net<=6.6",trimmed_hourly_net_usd<=6.6),("top1_share>=0.60",top1_share>=0.60)) if ok]}
    return {"status":"INDETERMINATE","excluded_from_total":True,"reasons":["pass_or_stop_threshold_not_met"]}


def explain(rc, swap_logs, an, chain_cfg):
    print(json.dumps({"tx": rc["transactionHash"], "from": rc["from"], "to": rc["to"], "status": rc["status"],
                      "gasUsed": hx(rc["gasUsed"]), "effectiveGasPrice": hx(rc.get("effectiveGasPrice")),
                      "l1Fee": hx(rc.get("l1Fee")), "analysis": an}, indent=1, default=str))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chain-id", required=True)
    ap.add_argument("--rpc-file", required=True)
    ap.add_argument("--hours", type=float)
    ap.add_argument("--from-block", type=int)
    ap.add_argument("--minutes", type=float, help="alternative to --hours (e.g. 15)")
    ap.add_argument("--to-block", type=int)
    ap.add_argument("--out", required=True)
    ap.add_argument("--raw-dir", help="default <out>/raw")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--top-bots", type=int, default=10)
    ap.add_argument("--no-competition", action="store_true")
    ap.add_argument("--competition-max-pages", type=int, default=25, help="Blockscout pages (50 tx each) per top bot")
    ap.add_argument("--end-offset-blocks", type=int, default=30, help="stay this far behind head")
    ap.add_argument("--outlier-usd", type=float, default=50000.0, help="flag per-tx gross above this as suspect")
    ap.add_argument("--min-gross-usd", type=float, default=0.0, help="dust cutoff; also excludes gross below same-tx gas")
    ap.add_argument("--max-requests", type=int, default=300000)
    ap.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    ap.add_argument("--address-file", help="JSON array of vetted contract addresses for address-filter-only RPCs")
    ap.add_argument("--scan-actor-failures", action="store_true", help="scan complete block receipts across the whole window for all observed signer failures")
    ap.add_argument("--address-topic-map-file", help="JSON address->topic0 arrays for protocol-specific address filters")
    ap.add_argument("--no-external-price", action="store_true", help="do not call price APIs; USD amounts and gates remain UNKNOWN")
    ap.add_argument("--address-coverage-evidence-file", help="manifest proving complete address enumeration for address-filtered scope")
    args = ap.parse_args()
    if not (0 < args.max_requests <= 300000 and 0 < args.max_bytes <= 8 * 1024**3):
        ap.error("budgets must be positive and <=300000 requests / 8 GiB")
    if not (args.hours or args.minutes or args.from_block):
        ap.error("need --hours/--minutes or --from-block")

    cfg_all = json.loads(Path(args.rpc_file).read_text())
    cfg = {**cfg_all["chains"][str(args.chain_id)], "user_agent": cfg_all.get("user_agent")}
    cfg["max_requests"] = args.max_requests
    cfg["max_bytes"] = args.max_bytes
    pool = RpcPool(cfg)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw = Path(args.raw_dir) if args.raw_dir else out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    pool.disk_used = sum(p.stat().st_size for p in out.parent.rglob("*") if p.is_file())

    # window
    latest, _ = pool.call("eth_blockNumber", [])
    latest = hx(latest) - args.end_offset_blocks
    lb, _ = pool.call("eth_getBlockByNumber", [hex(latest), False])
    latest_ts = hx(lb["timestamp"])
    bt = cfg.get("block_time_s", 2.0)
    if args.from_block:
        a = args.from_block
        b = args.to_block or latest
    else:
        dur = int(args.hours * 3600) if args.hours else int(args.minutes * 60)
        a = find_block_at(pool, latest_ts - dur, latest, latest_ts, bt)
        b = latest
    ba, _ = pool.call("eth_getBlockByNumber", [hex(a), False])
    bb, _ = pool.call("eth_getBlockByNumber", [hex(b), False])
    ts_a, ts_b = hx(ba["timestamp"]), hx(bb["timestamp"])
    mid_ts = (ts_a + ts_b) // 2
    print(f"[{cfg['name']}] window blocks {a}..{b} ({b - a + 1}) {utc(ts_a)} -> {utc(ts_b)}", file=sys.stderr)

    # stage 1
    addresses = None
    if args.address_file:
        addresses = json.loads(Path(args.address_file).read_text())
        if not isinstance(addresses, list) or not addresses or any(not isinstance(x,str) or len(x)!=42 or not x.startswith("0x") for x in addresses):
            ap.error("--address-file must contain a nonempty JSON array of 20-byte 0x addresses")
        addresses = list(dict.fromkeys(x.lower() for x in addresses))
    address_topics=None
    if args.address_topic_map_file:
        address_topics=json.loads(Path(args.address_topic_map_file).read_text())
        if not isinstance(address_topics,dict) or not addresses or set(addresses)!=set(k.lower() for k in address_topics):
            ap.error("--address-topic-map-file keys must exactly match --address-file addresses")
        address_topics={k.lower():v for k,v in address_topics.items()}
        if any(not isinstance(v,list) or not v or any(t not in SWAP_TOPICS for t in v) for v in address_topics.values()):
            ap.error("address topic map must contain known nonempty Swap topic0 arrays")
    logs = stage1(pool, a, b, raw, args.workers, addresses=addresses, address_topics=address_topics)
    by_tx: dict = collections.defaultdict(list)
    for l in logs:
        by_tx[l["transactionHash"]].append(l)
    type_counts = collections.Counter(SWAP_TOPICS[l["topics"][0]] for l in logs)
    cands = {h: ls for h, ls in by_tx.items() if len(ls) >= 2}
    print(f"  swap logs {len(logs)} swap-txs {len(by_tx)} candidates {len(cands)}", file=sys.stderr)

    # stage 2
    by_block: dict = collections.defaultdict(set)
    for h, ls in cands.items():
        by_block[hx(ls[0]["blockNumber"])].add(h)
    receipts, bulk_complete_blocks = fetch_receipts(pool, by_block, raw, args.workers)
    missing = [h for h in cands if h not in receipts]

    cyc = []
    failed_candidates = []
    near_miss = collections.Counter()
    for h, ls in cands.items():
        rc = receipts.get(h)
        if not rc:
            continue
        if rc.get("status") not in ("0x1", 1):
            failed_candidates.append({"tx": h, "block": hx(rc.get("blockNumber", "0x0")),
                                      "from": (rc.get("from") or "").lower(), "to": (rc.get("to") or "").lower(),
                                      "gas_wei": hx(rc.get("gasUsed")) * hx(rc.get("effectiveGasPrice")) + hx(rc.get("l1Fee"))})
            continue
        if not rc.get("to"):  # contract creation
            near_miss["contract_creation"] += 1
            continue
        an = analyze(rc, ls)
        if not an["cyclic"]:
            if an["neg"]:
                why = "neg_token"
            elif an["v4_unexplained"]:
                why = "v4_amount_unexplained(hidden native leg?)"
            elif an["venue_unbalanced"]:
                why = "venue_not_balanced(one-sided dump)"
            elif an["pos"]:
                why = "positive_not_funded_by_venues"
            else:
                why = "no_positive"
            near_miss[why] += 1
            continue
        gas_wei = hx(rc["gasUsed"]) * hx(rc.get("effectiveGasPrice")) + hx(rc.get("l1Fee"))
        pools = sorted({(l["address"].lower() + (":" + l["topics"][1] if SWAP_TOPICS[l["topics"][0]] in
                                                  ("uniswapv4", "balancerv2") else "")) for l in ls})
        cyc.append({"tx": h, "block": hx(rc["blockNumber"]), "from": rc["from"].lower(), "to": rc["to"].lower(),
                    "path_len": len(ls), "pools": pools, "types": [SWAP_TOPICS[l["topics"][0]] for l in ls],
                    "pos": {k: str(v) for k, v in an["pos_swap"].items()}, "extra_pos": {k: str(v) for k, v in an["pos"].items() if k not in an["pos_swap"]},
                    "gas_wei": gas_wei})

    # native-in filter: a swap paid with msg.value (native, invisible to ERC20 transfers) looks like a free profit
    txs = fetch_txs(pool, [c["tx"] for c in cyc], raw, args.workers)
    native_in = [c for c in cyc if hx(txs.get(c["tx"], {}).get("value", "0x0")) > 0]
    no_tx = [c for c in cyc if c["tx"] not in txs]
    near_miss["tx_value_native_in(excluded)"] = len(native_in)
    cyc = [c for c in cyc if c not in native_in]

    # pricing
    toks = sorted({t for c in cyc for t in c["pos"]})
    prices = {} if args.no_external_price else llama_prices(cfg["llama"], toks, mid_ts, cfg.get("native_price"))
    nat = prices.get("__native__", {}).get("price")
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
        c["priced"] = priced and nat is not None
        c["unpriced_tokens"] = unp
        c["gas_native"] = c["gas_wei"] / 1e18
        c["gas_usd"] = c["gas_native"] * nat if nat else None
        c["gross_usd"] = gross if c["priced"] else None
        c["net_usd"] = gross - c["gas_usd"] if c["priced"] else None
        c["lp_op"] = any(l.get("topics") and l["topics"][0] in LP_OP_TOPICS for l in receipts.get(c["tx"], {}).get("logs", []))
        c["suspect"] = bool(c["priced"] and (gross > args.outlier_usd or c["lp_op"]))

    P = [c for c in cyc if c["priced"]]
    P_clean = [c for c in P if not c["suspect"]]
    U = [c for c in cyc if not c["priced"]]

    for c in cyc:
        c["dust"] = bool(c["priced"] and is_dust(c["gross_usd"], c["gas_usd"], args.min_gross_usd))
    P_nondust = [c for c in P_clean if not c["dust"]]

    def agg(rows):
        return {"n": len(rows), "gross_usd": sum(c["gross_usd"] for c in rows), "gas_usd": sum(c["gas_usd"] for c in rows),
                "net_usd": sum(c["net_usd"] for c in rows), "net_positive_txs": sum(1 for c in rows if c["net_usd"] > 0)}

    def bot_table(rows):
        d = collections.defaultdict(lambda: {"txs": 0, "gross_usd": 0.0, "gas_usd": 0.0, "net_usd": 0.0, "eoas": set()})
        for c in rows:
            x = d[c["to"]]
            x["txs"] += 1
            x["gross_usd"] += c["gross_usd"]
            x["gas_usd"] += c["gas_usd"]
            x["net_usd"] += c["net_usd"]
            x["eoas"].add(c["from"])
        return d

    bots = bot_table(P_clean)
    cyc_by_bot_all = collections.Counter(c["to"] for c in cyc)
    gross_by_bot = [v["gross_usd"] for v in bots.values()]
    net_by_bot = [max(v["net_usd"], 0.0) for v in bots.values()]
    top = sorted(bots.items(), key=lambda kv: -kv[1]["gross_usd"])[:args.top_bots]
    top3_contracts = {k for k, _ in sorted(bots.items(), key=lambda kv: -kv[1]["gross_usd"])[:3]}
    sparse_failed = [x for x in failed_candidates if x["block"] not in bulk_complete_blocks and x["to"] in top3_contracts]
    bulk_failed = []
    for rc in receipts.values():
        blk = hx(rc.get("blockNumber", "0x0"))
        if blk in bulk_complete_blocks and rc.get("status") not in ("0x1", 1) and (rc.get("to") or "").lower() in top3_contracts:
            bulk_failed.append({"tx": rc.get("transactionHash"), "block": blk,
                                "to": (rc.get("to") or "").lower(),
                                "gas_wei": hx(rc.get("gasUsed")) * hx(rc.get("effectiveGasPrice")) + hx(rc.get("l1Fee"))})
    linked_reverts = sparse_failed + bulk_failed
    revert_gas_native = sum(x["gas_wei"] for x in linked_reverts) / 1e18 if linked_reverts else None
    revert_gas_usd = revert_gas_native * nat if revert_gas_native is not None and nat is not None else None
    success_net_usd = sum(c["net_usd"] for c in P_clean)
    observed_revert_adjusted_net = net_after_observed_failures(success_net_usd, revert_gas_usd)
    nongross = sum(c["gross_usd"] for c in P_nondust)
    nondust_net = sum(c["net_usd"] for c in P_nondust)
    trimmed_rows = sorted(P_nondust, key=lambda c:c["net_usd"], reverse=True)
    trimmed_net = sum(c["net_usd"] for c in trimmed_rows[3:]) if len(trimmed_rows)>3 else 0.0
    all_actor_failure_rows=[]; failure_scan={"coverage":"NOT_RUN","blocks_requested":0,"blocks_complete":0}
    failure_fee_wei=0; failure_fee_fields_complete=True; required_fee_fields=cfg.get("receipt_fee_fields", [])
    if args.scan_actor_failures and cyc:
        all_actor_failure_rows, complete_failure_blocks, failure_scan = fetch_actor_failure_receipts(
            pool, a, b, {c["from"] for c in cyc}, raw, workers=1)
        for fr in all_actor_failure_rows:
            if "gasUsed" not in fr or "effectiveGasPrice" not in fr or any(k not in fr for k in required_fee_fields):
                failure_fee_fields_complete=False; continue
            failure_fee_wei += hx(fr["gasUsed"])*hx(fr["effectiveGasPrice"])+sum(hx(fr.get(k)) for k in required_fee_fields if k=="l1Fee")
    other_fee_complete=bool(cfg.get("other_fee_attribution_complete",False))
    failure_coverage="COMPLETE" if args.scan_actor_failures and failure_scan["coverage"]=="COMPLETE" and failure_fee_fields_complete and other_fee_complete else "PARTIAL"
    failure_fee_usd=(failure_fee_wei/1e18*nat) if nat is not None else None
    trimmed_after_failures=(trimmed_net-failure_fee_usd) if failure_coverage=="COMPLETE" and failure_fee_usd is not None else None
    partial_trimmed_upper=(trimmed_net-failure_fee_usd) if failure_fee_usd is not None and other_fee_complete and failure_fee_fields_complete else None
    observed_known_cost_adjusted_trimmed=(trimmed_net-failure_fee_usd) if failure_fee_usd is not None else None
    top1_contract_nondust = share([sum(c["gross_usd"] for c in P_nondust if c["to"]==bot) for bot in {c["to"] for c in P_nondust}],1)
    top1_signer_nondust = share([sum(c["gross_usd"] for c in P_nondust if c["from"]==signer) for signer in {c["from"] for c in P_nondust}],1)
    window_hours=max((ts_b-ts_a)/3600,0.0)
    price_coverage="COMPLETE" if P and not U and not missing and not no_tx and len(P)==len(P_clean) else "PARTIAL"
    address_coverage="ALL_ADDRESSES_UNFILTERED_QUERY" if not addresses else "PARTIAL_ADDRESS_SUBSET_ONLY"
    if args.address_coverage_evidence_file:
        try:
            ev=json.loads(Path(args.address_coverage_evidence_file).read_text())
            if ev.get("status")=="READY" and ev.get("range_coverage_complete") and ev.get("address_coverage")=="COMPLETE_FOR_ENUMERATED_FACTORY_EVENTS":
                address_coverage=ev["address_coverage"]
        except (OSError,ValueError,AttributeError):pass
    event_coverage="PARTIAL: 11 recognized Swap signatures; unenumerated venues/topics and non-atomic paths remain UNKNOWN"
    if addresses and args.address_coverage_evidence_file and address_coverage=="COMPLETE_FOR_ENUMERATED_FACTORY_EVENTS":
        event_coverage="PARTIAL: complete only for verified Arc Uniswap V3 factory pools and singleton V4 manager; other venues/topics UNKNOWN"
    value_coverage="COMPLETE" if price_coverage=="COMPLETE" and event_coverage.startswith("COMPLETE") else "PARTIAL"
    gate=evaluate_gate(window_hours,len(P_nondust),nongross,
                       trimmed_after_failures/window_hours*24 if trimmed_after_failures is not None and window_hours else None,
                       trimmed_after_failures/window_hours if trimmed_after_failures is not None and window_hours else None,
                       top1_signer_nondust,failure_coverage,value_coverage)
    # fall back to tx-count ranking if nothing priced
    if not top:
        top = [(k, {"txs": n, "gross_usd": None, "gas_usd": None, "net_usd": None, "eoas": set()})
               for k, n in cyc_by_bot_all.most_common(args.top_bots)]
    txshare = [n for n in cyc_by_bot_all.values()]

    comp = {}
    if not args.no_competition and cfg.get("blockscout"):
        for bot, _ in top:
            comp[bot] = bot_revert_stats(cfg["blockscout"], bot, ts_a, ts_b, nat, args.competition_max_pages)
            print(f"  competition {bot[:10]}.. {comp[bot].get('status')}", file=sys.stderr)

    result = {
        "chain": cfg["name"], "chain_id": int(args.chain_id), "tool": "evm_arb_census.py v0.1",
        "generated_utc": utc(int(time.time())),
        "window": {"from_block": a, "to_block": b, "blocks": b - a + 1, "from_utc": utc(ts_a), "to_utc": utc(ts_b),
                   "seconds": ts_b - ts_a, "price_ts": mid_ts, "price_utc": utc(mid_ts)},
        "swap_logs": len(logs), "swap_logs_by_type": dict(type_counts), "swap_txs": len(by_tx),
        "candidates": len(cands), "receipts_missing": len(missing),
        "receipts_failed_or_reverted_skipped": len(cands) - len(missing) - sum(1 for h in cands if h in receipts and receipts[h].get("status") in ("0x1", 1)),
        "cyclic": len(cyc), "cyclic_tx_fetch_missing_kept": len(no_tx), "cyclic_priced": len(P), "cyclic_unpriced": len(U),
        "cyclic_priced_suspect_excluded": len(P) - len(P_clean),
        "cyclic_priced_lp_op_excluded": sum(1 for c in P if c.get("lp_op")),
        "non_cyclic_reasons": dict(near_miss),
        "headline_priced_excl_suspect": agg(P_clean) if P_clean else None,
        "priced_excl_suspect_incl_dust": agg(P_clean) if P_clean else None,
        "priced_excl_suspect_excl_dust": agg(P_nondust) if P_nondust else None,
        "min_gross_usd": args.min_gross_usd, "dust_rule": "gross_usd < max(min_gross_usd, same_tx_gas_usd)",
        "dust_txs": sum(1 for c in P_clean if c["dust"]),
        "failed_swap_candidate_txs": len(failed_candidates),
        "top3_bot_failed_candidate_count": len(linked_reverts),
        "top3_bot_failed_candidate_gas_native": revert_gas_native,
        "top3_bot_failed_candidate_gas_usd": revert_gas_usd,
        "net_after_observed_top3_failed_candidate_gas_usd": observed_revert_adjusted_net,
        "dust_excluded_trimmed_net_usd": trimmed_net,
        "dust_excluded_trimmed_net_usd_per_hour": trimmed_net/window_hours if window_hours else None,
        "dust_excluded_trimmed_daily_net_usd": trimmed_net/window_hours*24 if window_hours else None,
        "top1_share_gross_excl_dust": top1_signer_nondust,
        "top1_signer_share_gross_excl_dust": top1_signer_nondust,
        "top1_contract_share_gross_excl_dust": top1_contract_nondust,
        "judgment": gate,
        "m10_all_actor_window_failure_scan": failure_scan,
        "m10_same_signer_failed_receipt_count": len(all_actor_failure_rows),
        "m10_same_signer_failed_fee_native": failure_fee_wei/1e18 if failure_coverage=="COMPLETE" else None,
        "m10_same_signer_failed_fee_usd": failure_fee_usd if failure_coverage=="COMPLETE" else None,
        "m10_partial_trimmed_net_upper_usd": partial_trimmed_upper,
        "m10_observed_known_cost_adjusted_trimmed_partial_usd": observed_known_cost_adjusted_trimmed,
        "m10_trimmed_net_after_failed_fees_usd": trimmed_after_failures,
        "m10_failure_coverage": failure_coverage,
        "m10_missing_required_fee_fields": (not failure_fee_fields_complete) or (not other_fee_complete),
        "m10_fee_component_coverage": {"native_gas": "KNOWN_FROM_gasUsed_x_effectiveGasPrice",
          "l1_fee_fields": "REQUIRED_FIELDS_VERIFIED" if failure_fee_fields_complete and required_fee_fields else ("NOT_REQUIRED_BY_CHAIN_CONFIG" if not required_fee_fields else "UNKNOWN_MISSING_FIELDS"),
          "other_fee_attribution": "COMPLETE" if other_fee_complete else "UNKNOWN"},
        "m10_other_fee_attribution": "UNKNOWN: receipt exposes native gas and configured L1 fields only; other fee categories are not attributed",
        "value_coverage": value_coverage,
        "price_coverage": price_coverage,
        "address_coverage": address_coverage,
        "event_coverage": event_coverage,
        "eth_getBlockReceipts_complete_candidate_blocks": len(bulk_complete_blocks),
        "candidate_blocks": len(by_block),
        "failed_gas_coverage": failure_coverage if args.scan_actor_failures else "PARTIAL: candidate blocks only; use --scan-actor-failures for whole-window signer scan",
        "priced_incl_suspect": agg(P) if P else None,
        "unpriced_gas_native_total": sum(c["gas_native"] for c in U),
        "unpriced_tokens_top": collections.Counter(t for c in U for t in c["unpriced_tokens"]).most_common(10),
        "native_price_usd": nat, "native_symbol": cfg.get("native_symbol"),
        "price_source": "UNKNOWN_EXTERNAL_LOOKUP_DISABLED" if args.no_external_price else "coins.llama.fi historical public endpoint",
        "distinct_bot_contracts_cyclic": len(cyc_by_bot_all),
        "distinct_eoas_cyclic": len({c["from"] for c in cyc}),
        "distinct_bot_contracts_priced": len(bots),
        "top1_share_gross": share(gross_by_bot, 1), "top3_share_gross": share(gross_by_bot, 3),
        "top1_share_net_pos": share(net_by_bot, 1), "top3_share_net_pos": share(net_by_bot, 3),
        "top1_share_txcount": share(txshare, 1), "top3_share_txcount": share(txshare, 3),
        "path_len_dist": dict(sorted(collections.Counter(c["path_len"] for c in cyc).items())),
        "pool_type_mix_in_cyclic": dict(collections.Counter(t for c in cyc for t in c["types"])),
        "distinct_pools_in_cyclic": len({p for c in cyc for p in c["pools"]}),
        "top_bots": [{"bot": k, "cyclic_txs": v["txs"], "gross_usd": v["gross_usd"], "gas_usd": v["gas_usd"],
                      "net_usd": v["net_usd"], "eoas": len(v["eoas"]), "competition": comp.get(k)} for k, v in top],
        "top_txs_by_gross": [{k: c[k] for k in ("tx", "block", "to", "from", "path_len", "gross_usd", "gas_usd", "net_usd", "suspect")}
                             for c in sorted(P, key=lambda c: -c["gross_usd"])[:10]],
        "prices_used": {k: v for k, v in prices.items()},
        "rpc_usage": pool.usage_report(), "rpc_fallbacks": pool.fallbacks, "rpc_skipped": pool.skipped,
    }
    # cumulative RPC usage across (re)runs sharing this raw dir (cached re-runs make 0 calls)
    cu = raw / "rpc_usage_cumulative.json"
    try:
        cum = json.loads(cu.read_text()) if cu.exists() else {}
    except Exception:  # noqa
        cum = {}
    for alias, u in pool.usage_report().items():
        d = cum.setdefault(alias, {})
        for k in ("calls", "ok", "http429", "errors", "range_errors"):
            d[k] = d.get(k, 0) + u.get(k, 0)
    cu.write_text(json.dumps(cum, indent=1))
    result["rpc_usage_cumulative_this_rawdir"] = cum
    result_text = json.dumps(result, indent=1, default=str)
    cyc_text = json.dumps(cyc, indent=0, default=str)
    summary_text = render_md(result)
    pool.reserve_disk(len(result_text.encode()) + len(cyc_text.encode()) + len(summary_text.encode()))
    (out / "result.json").write_text(result_text)
    (out / "cyclic_txs.json").write_text(cyc_text)
    (out / "summary.md").write_text(summary_text)
    print(json.dumps({k: result[k] for k in ("chain", "window", "swap_logs", "candidates", "cyclic", "cyclic_priced",
                                               "cyclic_unpriced", "headline_priced_excl_suspect",
                                               "distinct_bot_contracts_cyclic", "top1_share_gross")}, indent=1, default=str))


def f(x, p=2):
    return "UNKNOWN" if x is None else (f"{x:,.{p}f}" if isinstance(x, (int, float)) else str(x))


def render_md(r: dict) -> str:
    w = r["window"]
    h = r["headline_priced_excl_suspect"]
    L = [f"# {r['chain']} ({r['chain_id']}) incumbent arb census",
         f"- 窗口: blocks {w['from_block']}..{w['to_block']} ({w['blocks']} 块, {w['seconds']}s) {w['from_utc']} -> {w['to_utc']}; 定价时点 {w['price_utc']}",
         f"- swap logs {r['swap_logs']} | swap txs {r['swap_txs']} | 候选(>=2 swap) {r['candidates']} | 缺回执 {r['receipts_missing']}",
         f"- 循环套利 tx {r['cyclic']} (已定价 {r['cyclic_priced']}, 未定价 {r['cyclic_unpriced']}, 疑似离群剔除 {r['cyclic_priced_suspect_excluded']})",
         f"- 非循环原因: {r['non_cyclic_reasons']}"]
    if h:
        L.append(f"- 已定价子集(剔除离群): gross ${f(h['gross_usd'])} / gas ${f(h['gas_usd'])} / net ${f(h['net_usd'])}; net>0 的 tx {h['net_positive_txs']}/{h['n']}")
    else:
        L.append("- 已定价子集: 无 (UNKNOWN)")
    pi = r["priced_incl_suspect"]
    if pi:
        L.append(f"- 含离群: gross ${f(pi['gross_usd'])} net ${f(pi['net_usd'])}")
    no_dust = r.get("priced_excl_suspect_excl_dust")
    L.append(f"- dust 规则 `{r.get('dust_rule')}` min_gross=${f(r.get('min_gross_usd'))}; 含尘埃 n={(r.get('priced_excl_suspect_incl_dust') or {}).get('n', 0)}，不含尘埃 n={no_dust.get('n', 0) if no_dust else 0}; top1 gross(不含尘埃)={f(r.get('top1_share_gross_excl_dust'))}")
    L.append(f"- 不含尘埃去 top3 tx：net ${f(r.get('dust_excluded_trimmed_net_usd'))} / {f(r.get('dust_excluded_trimmed_net_usd_per_hour'))}/h / {f(r.get('dust_excluded_trimmed_daily_net_usd'))}/日；判据 {r.get('judgment', {}).get('status')}（excluded={r.get('judgment', {}).get('excluded_from_total')}；{r.get('judgment', {}).get('reasons')})")
    L.append(f"- top3 合约观测失败候选数={r.get('top3_bot_failed_candidate_count')}; revert gas USD={f(r.get('top3_bot_failed_candidate_gas_usd'))}; coverage={r.get('failed_gas_coverage')}")
    L += [f"- 未定价 tx 的 gas 合计 {f(r['unpriced_gas_native_total'], 6)} {r['native_symbol']}; 原生币价 ${f(r['native_price_usd'])}",
          f"- 独立 bot 合约 {r['distinct_bot_contracts_cyclic']} / EOA {r['distinct_eoas_cyclic']} (已定价 bot {r['distinct_bot_contracts_priced']})",
          f"- 集中度: gross top1 {f(r['top1_share_gross'])} top3 {f(r['top3_share_gross'])} | net(正) top1 {f(r['top1_share_net_pos'])} top3 {f(r['top3_share_net_pos'])} | tx数 top1 {f(r['top1_share_txcount'])} top3 {f(r['top3_share_txcount'])}",
          f"- 路径长度分布: {r['path_len_dist']}", f"- 池型分布(循环 tx 内 swap log): {r['pool_type_mix_in_cyclic']}",
          f"- 全部 swap log 按型: {r['swap_logs_by_type']}", "", "## Top bots",
          "| bot | cyclic tx | gross $ | gas $ | net $ | EOAs | txs→bot | reverted | revert gas $ | 竞争数据 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for t in r["top_bots"]:
        c = t["competition"] or {}
        L.append(f"| {t['bot']} | {t['cyclic_txs']} | {f(t['gross_usd'])} | {f(t['gas_usd'])} | {f(t['net_usd'])} | {t['eoas']} | "
                 f"{c.get('txs_to_bot', 'UNKNOWN')} | {c.get('reverted', 'UNKNOWN')} | {f(c.get('reverted_gas_usd'))} | {c.get('status', 'UNKNOWN')} |")
    L += ["", "## RPC 用量"]
    for k, v in r["rpc_usage"].items():
        L.append(f"- {k}: {v}")
    L.append(f"- 累计(同 raw 目录多次运行合计): {r.get('rpc_usage_cumulative_this_rawdir')}")
    L.append(f"- fallbacks: {r['rpc_fallbacks']}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
