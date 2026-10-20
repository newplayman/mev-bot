#!/usr/bin/env python3
"""rpclib.py - strict public-RPC client for the launch_redo research (read-only).

Hard rules implemented here (not just documented):
  * only the free public endpoints listed in ENDPOINTS; no key, no env, no secrets files
  * per endpoint: <= 1 request/second (MIN_GAP = 1.05 s between request starts)
  * explicit User-Agent  mev-research-d2launch/1.0
  * 429 / 5xx / network error / rate-limit JSON-RPC error -> exponential backoff 30s -> 10min per endpoint
  * 403 / 401 / 404 / 410 / Cloudflare challenge / quota error -> endpoint is dropped permanently (persisted)
  * one line per request appended to rpc_log.jsonl (method, endpoint, status, code, ms, short params)
  * total budget BUDGET requests, counted from rpc_log.jsonl lines (authoritative across restarts)
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
UA = "mev-research-d2launch/1.0"
RPC_LOG = HERE / "rpc_log.jsonl"
STATE = HERE / "rpc_state.json"
BUDGET = 60000
MIN_GAP = 1.05
LOG_SKIP_ALIASES = {"llama"}  # price API lines are logged too but are not RPC budget

ENDPOINTS = [
    ("base_official", "https://mainnet.base.org"),
    ("base_drpc", "https://base.drpc.org"),
    ("base_publicnode", "https://base-rpc.publicnode.com"),
    ("base_blast", "https://base-mainnet.public.blastapi.io"),
    # not in the suggested list; added because the 4 suggested ones cannot serve wide eth_getLogs (see probe.json):
    ("base_pocket", "https://base.api.pocket.network"),
    # also not in the suggested list; found by a 4-request probe (see probe_extra in run.log / rpc_log.jsonl note "extra-endpoint probe"):
    ("base_tenderly", "https://base.gateway.tenderly.co"),   # public gateway: archive eth_call ok, getLogs <= 1000 blocks
    ("base_nodies", "https://base-pokt.nodies.app"),         # public gateway: archive eth_call ok, getLogs <= 50 blocks
]

QUOTA_HINTS = ("usage limit", "current plan", "upgrade", "quota", "credits", "daily limit", "monthly limit",
               "free tier", "payment required", "exceeded your", "not authorized", "unauthorized", "api key")
RATE_HINTS = ("rate limit", "rate-limit", "ratelimit", "too many requests", "throttl", "slow down", "try again later",
              "timeout", "timed out", "temporar", "overload", "busy", "retry")
RANGE_HINTS = ("block range", "range too", "range is too", "block span", "query returned more", "too many results",
               "response size", "response is too big", "exceeds", "max results", "limit exceeded", "more than 10000",
               "range exceeded", "max block", "ranges over", "too large", "log response size", "max range", "maximum block range")
UNSUPPORTED_HINTS = ("method not found", "does not exist", "unsupported", "not supported", "method not available",
                     "not whitelisted", "not enabled", "is not available on", "disabled")
ARCHIVE_HINTS = ("missing trie node", "state not available", "historical state", "pruned", "no state available",
                 "not archive", "archive", "header not found", "block not found", "state is not available",
                 "state at block", "too old", "unknown block", "distance to target block exceeds", "state for block")


class RpcError(RuntimeError):
    pass


class RpcBudget(RpcError):
    pass


class RangeErr(RpcError):
    pass


class RpcBadParams(RpcError):
    """endpoint rejected the request body (e.g. -32602 Invalid params) - caller may retry with a smaller filter."""


class RpcExec(RpcError):
    """JSON-RPC execution error (e.g. eth_call revert) - returned to caller with raw payload."""

    def __init__(self, code, message, data):
        super().__init__(f"exec error {code}: {message}")
        self.code, self.message, self.data = code, message, data


class EP:
    def __init__(self, alias, url):
        self.alias, self.url = alias, url
        self.host = url.split("//", 1)[1].split("/", 1)[0]
        self.dead = False
        self.dead_reason = ""
        self.cool_until = 0.0
        self.level = 0
        self.next_slot = 0.0
        self.disabled: set[str] = set()
        self.noarch = False
        self.max_range = 2000
        self.consec_fail = 0
        self.lock = threading.Lock()
        self.stats = {"ok": 0, "http429": 0, "errors": 0, "range_errors": 0}


class Rpc:
    def __init__(self, budget: int = BUDGET, aliases: list[str] | None = None):
        self.eps = [EP(a, u) for a, u in ENDPOINTS if (aliases is None or a in aliases)]
        self.lock = threading.Lock()
        self.budget = budget
        self.n = 0
        if RPC_LOG.exists():
            with RPC_LOG.open("r", encoding="utf-8") as fh:
                for ln in fh:
                    if '"alias": "llama"' not in ln and ln.strip():
                        self.n += 1
        self.log_fh = open(RPC_LOG, "a", buffering=1, encoding="utf-8")
        self._load_state()

    # ------------------------------------------------------------- state persistence
    def _load_state(self):
        try:
            st = json.loads(STATE.read_text())
        except (OSError, ValueError):
            return
        for e in self.eps:
            s = st.get(e.alias)
            if not s:
                continue
            e.dead = bool(s.get("dead"))
            e.dead_reason = s.get("dead_reason", "")
            e.disabled = set(s.get("disabled", []))
            e.noarch = bool(s.get("noarch"))
            e.max_range = int(s.get("max_range", 2000))

    def save_state(self):
        st = {e.alias: {"dead": e.dead, "dead_reason": e.dead_reason, "disabled": sorted(e.disabled),
                        "noarch": e.noarch, "max_range": e.max_range, "stats": e.stats} for e in self.eps}
        with self.lock:
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(st, indent=1))
            os.replace(tmp, STATE)

    # ------------------------------------------------------------- logging
    def log(self, alias, host, method, status, code, ms, params=None, note=None):
        row = {"t": dt.datetime.now(dt.timezone.utc).isoformat(), "alias": alias, "host": host, "method": method,
               "status": status, "code": code, "ms": round(ms, 1)}
        if params is not None:
            s = json.dumps(params, separators=(",", ":"))
            row["params"] = s if len(s) <= 220 else s[:217] + "..."
        if note:
            row["note"] = str(note)[:200]
        with self.lock:
            self.log_fh.write(json.dumps(row) + "\n")

    # ------------------------------------------------------------- endpoint selection
    def _pick(self, method, archive, tried, only, min_range=0):
        now = time.time()
        alive = [e for e in self.eps if not e.dead and method not in e.disabled and e.alias not in tried
                 and not (archive and e.noarch) and (only is None or e.alias in only)
                 and (min_range <= 0 or e.max_range >= min_range)]
        if not alive:
            return None, None
        ready = [e for e in alive if e.cool_until <= now]
        if not ready:
            return None, min(e.cool_until for e in alive) - now
        return min(ready, key=lambda e: e.next_slot), 0.0

    def alive_for(self, method, archive=False):
        return [e for e in self.eps if not e.dead and method not in e.disabled and not (archive and e.noarch)]

    def _backoff(self, ep, why):
        ep.level = min(ep.level + 1, 5)
        ep.cool_until = time.time() + min(30 * (2 ** (ep.level - 1)), 600)
        ep.consec_fail += 1
        if ep.consec_fail >= 12:
            ep.dead, ep.dead_reason = True, f"persistent failure ({why})"
            self.save_state()

    # ------------------------------------------------------------- request
    def call(self, method, params, archive=False, only=None, max_attempts=40, min_range=0, nowait=False):
        tried: set[str] = set()
        last = ""
        attempts, spins = 0, 0
        while attempts < max_attempts and spins < 20000:
            spins += 1
            ep, wait = self._pick(method, archive, tried, only, min_range)
            if ep is None:
                if wait is None or nowait:
                    raise RpcError(f"no endpoint available for {method}: {last}")
                time.sleep(min(wait + 0.05, 20))
                continue
            with ep.lock:
                slot = max(time.time(), ep.next_slot)
                ep.next_slot = slot + MIN_GAP
            d = slot - time.time()
            if d > 0:
                time.sleep(d)
            if ep.dead or method in ep.disabled or time.time() < ep.cool_until:
                continue            # endpoint entered cooldown/was dropped while this request waited for its slot
            with self.lock:
                if self.n >= self.budget:
                    raise RpcBudget(f"request budget {self.budget} reached")
                self.n += 1
            attempts += 1
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
            req = urllib.request.Request(ep.url, body, {"Content-Type": "application/json", "User-Agent": UA})
            t0 = time.time()
            http_wrapped = False
            try:
                with urllib.request.urlopen(req, timeout=45) as r:
                    raw = r.read(40 * 1024 * 1024)
                ms = (time.time() - t0) * 1000
                try:
                    resp = json.loads(raw.decode("utf-8"))
                except ValueError:
                    txt = raw[:300].decode("utf-8", "replace").lower()
                    self.log(ep.alias, ep.host, method, "bad_body", 200, ms, params, txt[:120])
                    if "cloudflare" in txt or "just a moment" in txt or "captcha" in txt:
                        ep.dead, ep.dead_reason = True, "cloudflare challenge body"
                        self.save_state()
                    else:
                        self._backoff(ep, "bad json body")
                    tried.add(ep.alias)
                    last = "bad json body"
                    continue
            except urllib.error.HTTPError as e:
                ms = (time.time() - t0) * 1000
                try:
                    eb = e.read(2000).decode("utf-8", "replace")
                except Exception:
                    eb = ""
                last = f"{ep.alias} http {e.code}"
                parsed = None
                try:
                    pj = json.loads(eb)
                    if isinstance(pj, dict) and pj.get("error"):
                        parsed = pj
                except ValueError:
                    pass
                if parsed is None or e.code == 429 or e.code in (401, 403, 404, 410):
                    self.log(ep.alias, ep.host, method, "http_error", e.code, ms, params, eb[:150])   # one line per request
                if e.code == 401 and "only core evm requests" in eb.lower():
                    # method-level restriction (not an auth/quota failure): disable just this method on this endpoint
                    ep.disabled.add(method)
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if e.code in (401, 403, 404, 410):
                    ep.dead, ep.dead_reason = True, f"http {e.code}"
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if parsed is not None and e.code != 429:
                    http_wrapped = True
                    resp = parsed  # HTTP-400 style JSON-RPC error: classify below like a normal rpc error
                elif e.code == 429:
                    ep.stats["http429"] += 1
                    self._backoff(ep, "429")
                    ep.consec_fail -= 1  # 429 alone never kills an endpoint
                    continue
                else:
                    ep.stats["errors"] += 1
                    self._backoff(ep, f"http {e.code}")
                    continue
            except Exception as e:  # network / timeout
                ms = (time.time() - t0) * 1000
                self.log(ep.alias, ep.host, method, "network_error", None, ms, params, repr(e)[:120])
                ep.stats["errors"] += 1
                self._backoff(ep, "network")
                last = f"{ep.alias} net {e!r}"
                continue

            err = resp.get("error")
            if err:
                code = err.get("code")
                msg = str(err.get("message", ""))
                low = msg.lower()
                self.log(ep.alias, ep.host, method, "rpc_error", code, ms, params, ("[http-wrapped] " if http_wrapped else "") + msg[:150])
                last = f"{ep.alias} {code} {msg[:100]}"
                if any(h in low for h in QUOTA_HINTS):
                    ep.dead, ep.dead_reason = True, f"quota/auth: {msg[:80]}"
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if code == 429 or any(h in low for h in ("rate limit", "rate-limit", "ratelimit", "too many requests", "throttl")):
                    ep.stats["http429"] += 1
                    self._backoff(ep, "rate")
                    ep.consec_fail -= 1
                    continue
                if "free plan" in low:
                    ep.disabled.add(method)
                    tried.add(ep.alias)
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if method == "eth_getLogs" and any(h in low for h in RANGE_HINTS):
                    ep.stats["range_errors"] += 1
                    raise RangeErr(f"{ep.alias}: {msg[:120]}")
                if method == "eth_getLogs" and code == -32602 and "invalid" in low:
                    raise RpcBadParams(f"{ep.alias}: {msg[:100]}")
                if code == -32601 or any(h in low for h in UNSUPPORTED_HINTS):
                    ep.disabled.add(method)
                    tried.add(ep.alias)
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if archive and any(h in low for h in ARCHIVE_HINTS):
                    ep.noarch = True
                    tried.add(ep.alias)
                    ep.stats["errors"] += 1
                    self.save_state()
                    continue
                if method == "eth_call" and ("revert" in low or code == 3 or "execution" in low):
                    raise RpcExec(code, msg, err.get("data"))
                if any(h in low for h in RATE_HINTS):
                    self._backoff(ep, "transient:" + msg[:40])
                    ep.consec_fail -= 1
                    continue
                ep.stats["errors"] += 1
                tried.add(ep.alias)
                continue

            ep.stats["ok"] += 1
            ep.level = max(0, ep.level - 1)
            ep.consec_fail = 0
            self.log(ep.alias, ep.host, method, "ok", 200, ms, params)
            return resp.get("result"), ep
        raise RpcError(f"{method}: exhausted attempts; last={last}")

    # ------------------------------------------------------------- getLogs with adaptive chunking
    def get_logs(self, a, b, flt_extra, chunk=2000):
        """flt_extra: dict with 'address' and/or 'topics'. Returns list of logs in [a,b] (inclusive).
        Chunk starts at 2000 blocks; halves on range/size errors (per endpoint) and when only a smaller-range endpoint is ready."""
        out = []
        stack = []
        s = a
        while s <= b:
            stack.append((s, min(s + chunk - 1, b)))
            s += chunk
        stack.reverse()
        requeues = collections.Counter()
        while stack:
            lo, hi = stack.pop()
            size = hi - lo + 1
            while True:
                elig = [e for e in self.eps if not e.dead and "eth_getLogs" not in e.disabled]
                if not elig:
                    raise RpcError("no endpoint can serve eth_getLogs")
                nowt = time.time()
                ready = [e for e in elig if e.cool_until <= nowt]
                if ready:
                    break
                time.sleep(min(max(0.5, min(e.cool_until for e in elig) - nowt), 5))
            mx = max(e.max_range for e in ready)
            if size > mx:
                mid = (lo + hi) // 2
                stack.append((mid + 1, hi))
                stack.append((lo, mid))
                continue
            flt = {"fromBlock": hex(lo), "toBlock": hex(hi)}
            flt.update(flt_extra)
            try:
                res, ep = self.call("eth_getLogs", [flt], min_range=size, max_attempts=1, nowait=True)
            except RangeErr as e:
                alias = str(e).split(":")[0]
                for x in self.eps:
                    if x.alias == alias:
                        x.max_range = max(1, size // 2)
                        self.save_state()
                if size == 1:
                    raise
                mid = (lo + hi) // 2
                stack.append((mid + 1, hi))
                stack.append((lo, mid))
                continue
            except (RpcBudget, RpcBadParams):
                raise
            except RpcError:
                requeues[(lo, hi)] += 1
                if requeues[(lo, hi)] > 12:
                    raise
                stack.append((lo, hi))
                time.sleep(0.3)
                continue
            if len(res) >= 10000 and size > 1:      # likely silently truncated by the endpoint: split
                mid = (lo + hi) // 2
                stack.append((mid + 1, hi))
                stack.append((lo, mid))
                continue
            out.extend(res)
        return out

    def call_nonnull(self, method, params, **kw):
        """like call(), but a null result from one endpoint (lagging/pruned backend) is retried on the other endpoints;
        an endpoint that returns 3 nulls in this run loses this method."""
        excl: set[str] = set()
        for _ in range(len(self.eps) + 1):
            only = {e.alias for e in self.eps if e.alias not in excl and not e.dead and method not in e.disabled}
            if not only:
                break
            res, ep = self.call(method, params, only=only, **kw)
            if res is not None:
                return res, ep
            ep.stats["nulls"] = ep.stats.get("nulls", 0) + 1
            excl.add(ep.alias)
            if ep.stats["nulls"] >= 3:
                ep.disabled.add(method)
                self.save_state()
        raise RpcError(f"null result on every endpoint: {method}")

    def eth_call(self, to, data, block="latest", archive=None):
        if archive is None:
            archive = block != "latest"
        res, ep = self.call("eth_call", [{"to": to, "data": data}, block if isinstance(block, str) else hex(block)],
                            archive=archive)
        return res

    def summary(self):
        return {"requests_total": self.n, "budget": self.budget,
                "endpoints": {e.alias: {"dead": e.dead, "dead_reason": e.dead_reason, "disabled": sorted(e.disabled),
                                        "noarch": e.noarch, "max_range": e.max_range, **e.stats} for e in self.eps}}
