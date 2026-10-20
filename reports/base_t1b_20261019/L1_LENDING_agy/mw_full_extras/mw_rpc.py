#!/usr/bin/env python3
"""
mw_rpc.py（内联进 mw_attribution_full.py 的同一份实现，探索阶段单独使用）：
只用 Base 免费公共端点的限速 RPC 池。
纪律（硬性）：
- 每端点 <=2 请求/秒、<=2 并发；
- 429/5xx/超时 -> 指数退避 30s -> 10min；
- 403 / Cloudflare / 额度报错 -> 本次永久剔除该端点；
- 显式 User-Agent: mev-research-l1mw/1.0；
- 每个请求（含失败）记一行 rpc_log_mw.jsonl；
- 总预算 <=30000 次（跨重启累计，按 rpc_log_mw.jsonl 行数计）。
- 禁用端点: mainnet.base.org / base.api.pocket.network / base.drpc.org；不使用任何带 key 的端点。
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = "mev-research-l1mw/1.0"
TOTAL_BUDGET = 30000

CANDIDATE_URLS = [
    "https://base-mainnet.public.blastapi.io",
    "https://base.gateway.tenderly.co",
    "https://base.api.onfinality.io/public",
    "https://base.llamarpc.com",
    "https://1rpc.io/base",
]
FORBIDDEN_HOSTS = {"mainnet.base.org", "base.api.pocket.network", "base.drpc.org"}

MAX_RPS = 2
MAX_CONC = 2
MIN_INTERVAL = 1.0 / MAX_RPS + 0.08  # 0.58s -> <=1.72 req/s，留余量

HIST_ERR_MARKERS = (
    "missing trie node", "not available", "historical", "pruned", "header not found",
    "block not found", "not archive", "no state", "state is not", "unknown block",
    "block is out of range", "too old", "old data", "beyond", "does not have state",
    "distance to latest",
)
RATE_ERR_MARKERS = ("rate limit", "rate-limit", "ratelimit", "too many", "throttl", "capacity", "try again", "request limit", "slow down")
QUOTA_ERR_MARKERS = ("quota", "exceeded your", "compute unit", "monthly", "upgrade your plan", "api key", "unauthorized", "forbidden", "payment")


class RpcFail(Exception):
    pass


class RpcRevert(Exception):
    """确定性的合约执行错误（revert 等），不应换端点重试。"""

    def __init__(self, err):
        super().__init__(str(err))
        self.err = err


class Endpoint:
    def __init__(self, url, allowed_methods=None):
        host = urllib.parse.urlparse(url).netloc
        if host in FORBIDDEN_HOSTS:
            raise ValueError(f"forbidden endpoint {host}")
        self.url = url
        self.host = host
        self.allowed_methods = allowed_methods  # None=全部；否则仅这些方法
        self.lock = threading.Lock()
        self.sem = threading.Semaphore(MAX_CONC)
        self.next_slot = 0.0
        self.backoff_until = 0.0
        self.cur_backoff = 30.0
        self.banned = False
        self.ban_reason = None
        self.hist_fail_streak = 0
        self.stats = dict(req=0, ok=0, n429=0, n5xx=0, n403=0, nerr=0, nrpcerr=0, nhist=0)

    def available(self, now):
        return (not self.banned) and now >= self.backoff_until

    def reserve(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next_slot)
            self.next_slot = t + MIN_INTERVAL
            return t - now

    def peek_slot(self):
        with self.lock:
            return max(time.monotonic(), self.next_slot)

    def set_backoff(self):
        with self.lock:
            self.backoff_until = time.monotonic() + self.cur_backoff
            self.cur_backoff = min(600.0, self.cur_backoff * 2)

    def reset_backoff(self):
        with self.lock:
            self.cur_backoff = 30.0

    def ban(self, reason):
        with self.lock:
            self.banned = True
            self.ban_reason = reason


class Pool:
    def __init__(self, urls, log_path, budget=TOTAL_BUDGET, allowed=None):
        allowed = allowed or {}
        self.eps = [Endpoint(u, allowed.get(u)) for u in urls]
        self.log_path = log_path
        self.budget = budget
        self.lock = threading.Lock()
        self.log_lock = threading.Lock()
        self.used = 0
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8") as f:
                self.used = sum(1 for _ in f)
        self.log_fp = open(log_path, "a", encoding="utf-8")
        self.rid = 0

    def close(self):
        try:
            self.log_fp.close()
        except Exception:
            pass

    def _log(self, ep, method, status, dur_ms, note=""):
        row = {"ts": datetime.now(timezone.utc).isoformat(), "endpoint": ep.host, "method": method,
               "status": status, "duration_ms": round(dur_ms, 1)}
        if note:
            row["note"] = note[:160]
        with self.log_lock:
            self.log_fp.write(json.dumps(row) + "\n")
            self.log_fp.flush()

    def _take_budget(self):
        with self.lock:
            if self.used >= self.budget:
                raise RpcFail(f"BUDGET_EXCEEDED used={self.used}")
            self.used += 1
            self.rid += 1
            return self.rid

    def _pick(self, restrict=None, method=None):
        """选当前可用且最早能发请求的端点；全部在退避中则返回 (None, 等待秒数)。"""
        now = time.monotonic()
        cands = [e for e in self.eps if (restrict is None or e in restrict) and not e.banned
                 and (e.allowed_methods is None or method in e.allowed_methods)]
        if not cands:
            return None, -1
        avail = [e for e in cands if e.available(now)]
        if avail:
            return min(avail, key=lambda e: e.peek_slot()), 0
        wait = min(e.backoff_until for e in cands) - now
        return None, max(0.5, wait)

    def call(self, method, params, timeout=25, restrict=None, max_attempts=14, want_raw=False):
        """成功返回 result；确定性执行错误抛 RpcRevert；用尽抛 RpcFail。want_raw 则返回 (result, raw_response_dict, endpoint_host)。"""
        last = None
        attempt = 0
        slept = 0.0
        while attempt < max_attempts:
            ep, wait = self._pick(restrict, method)
            if ep is None:
                if wait < 0:
                    raise RpcFail("no endpoints available (all banned)")
                if slept > 1800:
                    raise RpcFail("waited >1800s for backoff to clear")
                time.sleep(min(wait, 60))
                slept += min(wait, 60)
                continue
            attempt += 1
            rid = self._take_budget()
            ep.sem.acquire()
            try:
                w = ep.reserve()
                if w > 0:
                    time.sleep(w)
                payload = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
                req = urllib.request.Request(ep.url, payload, headers={"User-Agent": UA, "Content-Type": "application/json"})
                t0 = time.time()
                ep.stats["req"] += 1
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        body = resp.read()
                        status = resp.status
                    dur = (time.time() - t0) * 1000
                    try:
                        res = json.loads(body)
                    except Exception:
                        self._log(ep, method, status, dur, "bad json")
                        ep.stats["nerr"] += 1
                        last = "bad json"
                        ep.set_backoff()
                        continue
                    if isinstance(res, dict) and "error" in res and res["error"] is not None:
                        err = res["error"]
                        msg = (str(err.get("message", "")) + " " + str(err.get("data", ""))).lower() if isinstance(err, dict) else str(err).lower()
                        code = err.get("code") if isinstance(err, dict) else None
                        ep.stats["nrpcerr"] += 1
                        if any(m in msg for m in QUOTA_ERR_MARKERS):
                            self._log(ep, method, status, dur, "QUOTA " + msg)
                            ep.ban("quota/auth error: " + msg[:100])
                            last = msg
                            continue
                        if any(m in msg for m in RATE_ERR_MARKERS) or code in (-32005, 429):
                            self._log(ep, method, status, dur, "RATE " + msg)
                            ep.stats["n429"] += 1
                            ep.set_backoff()
                            last = msg
                            continue
                        if any(m in msg for m in HIST_ERR_MARKERS):
                            self._log(ep, method, status, dur, "HIST " + msg)
                            ep.stats["nhist"] += 1
                            ep.hist_fail_streak += 1
                            if ep.hist_fail_streak >= 5:
                                ep.ban("historical state unavailable x5: " + msg[:100])
                            last = msg
                            continue
                        self._log(ep, method, status, dur, "RPCERR " + msg)
                        if "revert" in msg or code == 3 or "execution" in msg or "invalid opcode" in msg or "out of gas" in msg:
                            raise RpcRevert(err)
                        last = msg
                        continue
                    if "result" in res:
                        ep.stats["ok"] += 1
                        ep.hist_fail_streak = 0
                        ep.reset_backoff()
                        self._log(ep, method, status, dur)
                        if want_raw:
                            return res["result"], res, ep.host
                        return res["result"]
                    self._log(ep, method, status, dur, "no result/error")
                    last = "no result"
                except urllib.error.HTTPError as e:
                    dur = (time.time() - t0) * 1000
                    self._log(ep, method, e.code, dur)
                    body = ""
                    try:
                        body = e.read().decode("utf-8", "ignore")[:200].lower()
                    except Exception:
                        pass
                    last = f"HTTP {e.code}"
                    if e.code == 429:
                        ep.stats["n429"] += 1
                        ep.set_backoff()
                    elif e.code >= 500:
                        ep.stats["n5xx"] += 1
                        ep.set_backoff()
                    elif e.code in (401, 403, 402) or "cloudflare" in body or "quota" in body:
                        ep.stats["n403"] += 1
                        ep.ban(f"HTTP {e.code} {body[:80]}")
                    else:
                        ep.stats["nerr"] += 1
                        ep.set_backoff()
                except RpcRevert:
                    raise
                except Exception as e:  # 超时/连接错误
                    dur = (time.time() - t0) * 1000
                    self._log(ep, method, 0, dur, type(e).__name__)
                    ep.stats["nerr"] += 1
                    last = type(e).__name__
                    ep.set_backoff()
            finally:
                ep.sem.release()
        raise RpcFail(f"{method} failed after {attempt} attempts: {last}")

    def summary(self):
        out = {}
        for e in self.eps:
            out[e.host] = dict(e.stats, banned=e.banned, ban_reason=e.ban_reason)
        return out
