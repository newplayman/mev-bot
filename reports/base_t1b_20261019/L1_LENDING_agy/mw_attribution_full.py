#!/usr/bin/env python3
"""
mw_attribution_full.py
Base 链 Moonwell 30 天清算全量逐笔归因（B1 四分类 + 金额）。
- 复用 l1_lending.py 的解码/判定/二分/常量，沿用 run_attribution.attribute_moonwell 的流程；
- 对 data/moonwell_logs_raw.json 的全部清算（按 (tx_hash, logIndex) 去重）逐笔归因；
- 补充上一版 Moonwell 分支缺失的部分：SAME_BLOCK_PUSH / IN_BLOCK_UNEXPLAINED 的真实判定、
  金额改用 Moonwell 自身预言机在块 L 的价格 + 抵押 mToken exchangeRate（不再 hardcode 1.05 / ETH=2600 / 2400）；
- RPC 纪律见 mw_rpc 部分：仅免费公共端点、每端点 <=2 rps/<=2 并发、429/5xx 指数退避 30s->10min、
  403/Cloudflare/额度报错永久剔除、UA=mev-research-l1mw/1.0、逐请求落 rpc_log_mw.jsonl、总预算 30000；
- 断点续跑：mw_rows_progress.jsonl（追加写）；--mode finalize 生成 l1_rows_moonwell_full.jsonl / l1_rows_merged.jsonl；
- 只读研究：不签名、不发送、不部署。
用法: python3 -u mw_attribution_full.py --mode run [--workers 8] [--limit N] [--only txprefix,...]
      python3 -u mw_attribution_full.py --mode finalize
      python3 -u mw_attribution_full.py --mode spot --spot tx1,tx2,tx3
"""
# ---------------- RPC 池（硬性纪律实现） ----------------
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
                        if ("revert" in msg or code == 3 or "execution" in msg or "invalid opcode" in msg or "out of gas" in msg
                                or "invalid params" in msg or "invalid argument" in msg or code == -32602):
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

# =====================================================================
# 以下为 Moonwell 全量归因主逻辑（复用 l1_lending.py 的解码/判定/二分/金额函数）
# =====================================================================
import argparse
import random
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from l1_lending import (
    decode_moonwell_liquidate_borrow,
    parse_moonwell_liquidity,
    determine_trigger_class,
    bisection_find_window,
    pad32_addr,
    PRICE_UPDATE_TOPICS,
    ATLAS_ADDRESS,
    TOPIC_TRANSFER,
    SEL_GET_ACCOUNT_LIQUIDITY,
    SEL_GET_UNDERLYING_PRICE,
)

COMPTROLLER = "0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"
ORACLE = "0xec942be8a8114bfd0396a5052c36027f2ca6a9d0"  # Comptroller.oracle()，经 4 个采样块核验全窗恒定
MWETH = "0x628ff693426583d9a7fb391e54366292f509d457"
SEL_EXCHANGE_RATE_STORED = "0x182df0f5"
SEL_GET_ASSETS_IN = "0xabfceffc"
PROTOCOL_SEIZE_SHARE = 3e16 / 1e18  # mToken.protocolSeizeShareMantissa() = 0.03（实测）
BURST_DAYS = {"2026-10-08", "2026-10-15"}
WORK_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_LOGS = os.path.join(WORK_DIR, "data", "moonwell_logs_raw.json")
PROGRESS = os.path.join(WORK_DIR, "mw_rows_progress.jsonl")
RPC_LOG = os.path.join(WORK_DIR, "rpc_log_mw.jsonl")
PREV_ROWS = os.path.join(WORK_DIR, "l1_rows_prev_final_0424.jsonl")
OUT_FULL = os.path.join(WORK_DIR, "l1_rows_moonwell_full.jsonl")
OUT_MERGED = os.path.join(WORK_DIR, "l1_rows_merged.jsonl")
SAMPLES_DIR = os.path.join(WORK_DIR, "raw_rpc_samples_mw")

# 端点：blastapi / tenderly / onfinality 全方法；1rpc 仅 eth_call（getTransactionReceipt 返回 HTTP 410）；
# llamarpc 探测 HTTP 525（Cloudflare）-> 剔除。
USE_URLS = [CANDIDATE_URLS[0], CANDIDATE_URLS[1], CANDIDATE_URLS[2], CANDIDATE_URLS[4]]
ALLOWED = {CANDIDATE_URLS[4]: {"eth_call"}}


def now_s():
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


class MWAttrib:
    def __init__(self, pool):
        self.pool = pool
        self.plock = threading.Lock()
        self.price_cache = {}
        self.write_lock = threading.Lock()
        self.done = set()
        if os.path.exists(PROGRESS):
            with open(PROGRESS, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        try:
                            d = json.loads(line)
                            self.done.add((d["tx_hash"], d["log_index"]))
                        except Exception:
                            pass

    # ---------- 基础 RPC 封装 ----------
    def ecall(self, to, data, block):
        return self.pool.call("eth_call", [{"to": to, "data": data}, hex(block)])

    def get_receipt(self, tx):
        for _ in range(4):
            rc = self.pool.call("eth_getTransactionReceipt", [tx])
            if isinstance(rc, dict):
                return rc
            time.sleep(1.0)
        raise RpcFail(f"receipt None for {tx}")

    def price(self, mtoken, block):
        k = (mtoken, block)
        with self.plock:
            if k in self.price_cache:
                return self.price_cache[k]
        r = self.ecall(ORACLE, "0x" + SEL_GET_UNDERLYING_PRICE + pad32_addr(mtoken), block)
        v = int(r, 16) if isinstance(r, str) and len(r) >= 66 else None
        with self.plock:
            self.price_cache[k] = v
        return v

    def assets_in(self, borrower, block):
        r = self.ecall(COMPTROLLER, SEL_GET_ASSETS_IN + pad32_addr(borrower), block)
        if not isinstance(r, str) or len(r) < 2 + 128:
            return []
        d = r[2:]
        off = int(d[0:64], 16) * 2
        n = int(d[off:off + 64], 16)
        out = []
        for i in range(min(n, 64)):
            w = d[off + 64 + i * 64: off + 128 + i * 64]
            out.append("0x" + w[-40:])
        return out

    # ---------- 单笔归因 ----------
    def attribute(self, log, events_in_tx):
        tx = log["transactionHash"]
        L = int(log["blockNumber"], 16)
        liq_idx = int(log["transactionIndex"], 16)
        log_idx = int(log["logIndex"], 16)
        ts = int(log.get("blockTimestamp", "0x0"), 16)
        day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        dec = decode_moonwell_liquidate_borrow(log)
        borrower = dec["borrower"]
        liquidator = dec["liquidator"]
        borrowed_m = dec["borrowed_ctoken"]
        coll_m = dec["collateral_ctoken"]

        rc = self.get_receipt(tx)
        tx_from = (rc.get("from") or "").lower()
        tx_to = (rc.get("to") or "").lower()
        gas_used = int(rc.get("gasUsed", "0x0"), 16)
        eff_price = int(rc.get("effectiveGasPrice", "0x0"), 16)
        l1_fee = int(rc.get("l1Fee", "0x0") or "0x0", 16)

        # --- SELF_UPDATE 证据：同 tx 清算日志之前的价格更新日志 ---
        has_prior_price_topic = False
        self_emitters = []
        liq_tokens_from_transfer = None
        best_tr_idx = -1
        for l in rc.get("logs", []):
            cur = int(l.get("logIndex", "0x0"), 16)
            if cur >= log_idx:
                continue
            t = [x.lower() for x in l.get("topics", [])]
            if t and t[0] in PRICE_UPDATE_TOPICS:
                has_prior_price_topic = True
                self_emitters.append({"address": l.get("address", "").lower(), "topic0": t[0], "log_index": cur})
            # 清算人实际收到的抵押 mToken 数量：borrower -> liquidator 的 Transfer（取最近一条）
            if (t and t[0] == TOPIC_TRANSFER and l.get("address", "").lower() == coll_m and len(t) >= 3
                    and t[1][-40:] == borrower[-40:] and t[2][-40:] == liquidator[-40:] and cur > best_tr_idx):
                best_tr_idx = cur
                liq_tokens_from_transfer = int(l.get("data", "0x0"), 16)

        # --- L-1 / L 的账户流动性 ---
        cd = "0x" + SEL_GET_ACCOUNT_LIQUIDITY + pad32_addr(borrower)
        call_failed = False
        fail_note = ""
        try:
            raw1 = self.ecall(COMPTROLLER, cd, L - 1)
        except RpcRevert as e:
            raw1 = None
            call_failed = True
            fail_note = f"getAccountLiquidity(L-1) reverted: {str(e)[:80]}"
        err1, liq1, sf1, is_liq1 = parse_moonwell_liquidity(raw1 if isinstance(raw1, str) else "")
        try:
            raw2 = self.ecall(COMPTROLLER, cd, L)
        except RpcRevert:
            raw2 = None
        err2, liq2, sf2, is_liq2 = parse_moonwell_liquidity(raw2 if isinstance(raw2, str) else "")
        if isinstance(raw1, str) and err1 != 0:
            call_failed = True
            fail_note = f"getAccountLiquidity(L-1) returned error code {err1}"

        # --- SAME_BLOCK_PUSH / 价格是否在 L 内变化（仅 L-1 健康且非 SELF_UPDATE 时需要） ---
        push_info = {}
        same_block_push_hit = False
        price_changed_in_l = False
        n_push_before = 0
        changed_assets = []
        is_self = (tx_to == ATLAS_ADDRESS) or has_prior_price_topic
        if (not call_failed) and (not is_self) and (not is_liq1):
            pl = self.pool.call("eth_getLogs", [{"fromBlock": hex(L), "toBlock": hex(L), "topics": [sorted(PRICE_UPDATE_TOPICS)]}])
            before = []
            if isinstance(pl, list):
                for x in pl:
                    pi = int(x.get("transactionIndex", "0x0"), 16)
                    if pi < liq_idx:
                        before.append(x)
            n_push_before = len(before)
            rel = set(self.assets_in(borrower, L - 1)) | {borrowed_m, coll_m}
            for m in sorted(rel):
                try:
                    p1 = self.price(m, L - 1)
                    p2 = self.price(m, L)
                except RpcRevert:
                    continue
                if p1 is not None and p2 is not None and p1 != p2:
                    price_changed_in_l = True
                    changed_assets.append(m)
            if before and price_changed_in_l:
                same_block_push_hit = True
                b = max(before, key=lambda x: (int(x["transactionIndex"], 16), int(x["logIndex"], 16)))
                bi = int(b["transactionIndex"], 16)
                ptx = self.pool.call("eth_getTransactionByHash", [b["transactionHash"]])
                push_info = {
                    "push_tx_hash": b["transactionHash"],
                    "push_tx_index": bi,
                    "gap": liq_idx - bi,
                    "push_emitter": b.get("address", "").lower(),
                    "push_topic0": (b.get("topics") or [""])[0],
                    "push_tx_to": ((ptx or {}).get("to") or "").lower() if isinstance(ptx, dict) else None,
                    "push_selector": ((ptx or {}).get("input") or "0x")[:10] if isinstance(ptx, dict) else None,
                    "n_push_logs_before": len(before),
                }

        cls, reason = determine_trigger_class(
            tx_to=tx_to,
            has_prior_oracle_logs=False,
            has_prior_price_topic=has_prior_price_topic,
            pre_block_liquidatable=is_liq1,
            same_block_push_hit=same_block_push_hit,
            price_changed_in_l=price_changed_in_l,
            is_call_failed=call_failed,
        )
        if call_failed:
            reason = f"{reason}: {fail_note}"
        elif cls == "SAME_BLOCK_PUSH":
            reason += f" (gap={push_info.get('gap')} tx, push_tx_to={push_info.get('push_tx_to')}, sel={push_info.get('push_selector')})"
        elif cls == "IN_BLOCK_UNEXPLAINED":
            reason += f" (oracle price of {len(changed_assets)} account asset(s) changed L-1->L; {n_push_before} price-log(s) before liq tx)"
        elif cls == "HEALTHY_PRICE_UNCHANGED":
            reason += f" (shortfall_L>0={is_liq2}; price-logs before liq tx={n_push_before}; likely interest accrual/borrower-side change)"

        # --- PRE_BLOCK：二分找首个可清算块 ---
        window_blocks = winner_lag = F = None
        non_mono = False
        if cls == "PRE_BLOCK":
            def check(b):
                try:
                    r = self.ecall(COMPTROLLER, cd, b)
                except RpcRevert:
                    r = None
                _, _, _, liq = parse_moonwell_liquidity(r if isinstance(r, str) else "")
                return liq
            F, window_blocks, winner_lag, non_mono, _ = bisection_find_window(L, check)

        # --- 金额（Moonwell 自身预言机在块 L 的价格） ---
        fin = {"fin_method": "oracle@L"}
        try:
            pB = self.price(borrowed_m, L)
            pC = self.price(coll_m, L)
            pE = self.price(MWETH, L)
            exr = int(self.ecall(coll_m, SEL_EXCHANGE_RATE_STORED, L), 16)
            if not (pB and pC and pE and exr):
                raise ValueError("zero price/exchange rate")
            repay_usd = dec["repay_amount"] * pB / 1e36
            seized_usd = dec["seize_tokens"] * exr / 1e18 * pC / 1e36
            if liq_tokens_from_transfer is None:
                liq_tokens = int(dec["seize_tokens"] * (1 - PROTOCOL_SEIZE_SHARE))
                fin["liq_tokens_src"] = "fallback_share"
            else:
                liq_tokens = liq_tokens_from_transfer
                fin["liq_tokens_src"] = "transfer_log"
            liq_seized_usd = liq_tokens * exr / 1e18 * pC / 1e36
            eth_usd = pE / 1e18
            tx_gas_usd = (gas_used * eff_price + l1_fee) / 1e18 * eth_usd
            gas_usd = tx_gas_usd / max(1, events_in_tx)
            gross = max(0.0, seized_usd - repay_usd)
            gross_liq = liq_seized_usd - repay_usd
            fin.update({
                "repay_usd": round(repay_usd, 6),
                "seized_usd": round(seized_usd, 6),
                "liq_seized_usd": round(liq_seized_usd, 6),
                "incentive_ratio": round(seized_usd / repay_usd, 5) if repay_usd > 0 else None,
                "eth_usd": round(eth_usd, 2),
                "tx_gas_usd": round(tx_gas_usd, 6),
                "gross_bonus_usd": round(gross, 4),
                "gas_usd": round(gas_usd, 4),
                "net_est_usd": round(gross - gas_usd, 4),
                "gross_bonus_liq_usd": round(gross_liq, 4),
                "net_liq_usd": round(gross_liq - gas_usd, 4),
            })
        except RpcRevert as e:
            fin = {"fin_method": f"FAILED price/exchange revert: {str(e)[:80]}", "gross_bonus_usd": None, "gas_usd": None, "net_est_usd": None,
                   "gross_bonus_liq_usd": None, "net_liq_usd": None}
        except ValueError as e:
            fin = {"fin_method": f"FAILED {e}", "gross_bonus_usd": None, "gas_usd": None, "net_est_usd": None,
                   "gross_bonus_liq_usd": None, "net_liq_usd": None}

        row = {
            "protocol": "Moonwell",
            "tx_hash": tx,
            "block_number": L,
            "day_utc": day,
            "is_burst": day in BURST_DAYS,
            "tx_index": liq_idx,
            "log_index": log_idx,
            "tx_from": tx_from,
            "tx_to": tx_to,
            "liquidator": liquidator,
            "borrower": borrower,
            "collateral_asset": coll_m,
            "debt_asset": borrowed_m,
            "debt_to_cover": dec["repay_amount"],
            "collateral_amount": dec["seize_tokens"],
            "trigger_class": cls,
            "trigger_reason": reason,
            "shortfall_l_minus_1": sf1,
            "is_liq_l_minus_1": is_liq1,
            "shortfall_l": sf2,
            "is_liq_l": is_liq2,
            "first_liquidatable_block": F,
            "window_blocks": window_blocks,
            "winner_lag_blocks": winner_lag,
            "non_monotonic": non_mono,
            "push_info": push_info,
            "self_update_emitters": self_emitters[:5],
            "price_changed_in_l": price_changed_in_l,
            "events_in_tx": events_in_tx,
            "sample_path": None,
        }
        row.update(fin)
        return row

    def append(self, row):
        with self.write_lock:
            with open(PROGRESS, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
                f.flush()
            self.done.add((row["tx_hash"], row["log_index"]))


def load_events():
    logs = json.load(open(DATA_LOGS))
    seen = {}
    for l in logs:
        k = (l["transactionHash"], int(l["logIndex"], 16))
        if k not in seen:
            seen[k] = l
    ev = sorted(seen.values(), key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    per_tx = {}
    for l in ev:
        per_tx[l["transactionHash"]] = per_tx.get(l["transactionHash"], 0) + 1
    return ev, per_tx, len(logs)


def run(args):
    pool = Pool(USE_URLS, RPC_LOG, budget=TOTAL_BUDGET, allowed=ALLOWED)
    mw = MWAttrib(pool)
    ev, per_tx, n_raw = load_events()
    print(f"[{now_s()}] 原始日志 {n_raw} 条 -> 按 (tx_hash, logIndex) 去重 {len(ev)} 笔（涉及 {len(per_tx)} 个 tx）；"
          f"已完成 {len(mw.done)}；已用 RPC 预算 {pool.used}/{pool.budget}", flush=True)
    todo = [l for l in ev if (l["transactionHash"], int(l["logIndex"], 16)) not in mw.done]
    if args.only:
        wanted = set(args.only.split(","))
        todo = [l for l in todo if l["transactionHash"] in wanted or l["transactionHash"][:12] in wanted]
    if args.limit:
        todo = todo[: args.limit]
    print(f"[{now_s()}] 本次待处理 {len(todo)} 笔，worker={args.workers}", flush=True)
    failed = []
    n_done = 0
    t0 = time.time()
    for rnd in range(2):  # 第二轮重试首轮失败的
        if rnd == 1:
            if not failed:
                break
            print(f"[{now_s()}] 第 2 轮：重试 {len(failed)} 笔失败项（先等 60s）", flush=True)
            time.sleep(60)
            todo, failed = failed, []
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(mw.attribute, l, per_tx[l["transactionHash"]]): l for l in todo}
            for fu in as_completed(futs):
                l = futs[fu]
                try:
                    row = fu.result()
                    mw.append(row)
                    n_done += 1
                    if n_done % 10 == 0:
                        print(f"[{now_s()}] 进度 {n_done} 笔 | 预算 {pool.used}/{pool.budget} | 耗时 {time.time()-t0:.0f}s | 失败待重试 {len(failed)}", flush=True)
                except RpcFail as e:
                    print(f"[{now_s()}] RpcFail {l['transactionHash'][:12]}: {str(e)[:120]}", flush=True)
                    failed.append(l)
                    if "BUDGET_EXCEEDED" in str(e):
                        print("预算耗尽，停止", flush=True)
                except Exception as e:
                    print(f"[{now_s()}] ERROR {l['transactionHash'][:12]} {type(e).__name__}: {str(e)[:160]}", flush=True)
                    failed.append(l)
    print(f"[{now_s()}] 完成 {n_done} 笔；失败 {len(failed)}；预算 {pool.used}/{pool.budget}", flush=True)
    print("端点统计:", json.dumps(pool.summary(), indent=1), flush=True)
    if failed:
        json.dump([(l["transactionHash"], int(l["logIndex"], 16)) for l in failed], open(os.path.join(WORK_DIR, "mw_failed.json"), "w"))
    pool.close()


def finalize(args):
    ev, per_tx, n_raw = load_events()
    rows = {}
    with open(PROGRESS, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                rows[(d["tx_hash"], d["log_index"])] = d
    allk = {(l["transactionHash"], int(l["logIndex"], 16)) for l in ev}
    missing = sorted(allk - set(rows))
    full = sorted(rows.values(), key=lambda r: (r["block_number"], r["log_index"]))
    print(f"去重事件 {len(ev)} | 已有行 {len(full)} | 缺失 {len(missing)}")
    with open(OUT_FULL, "w", encoding="utf-8") as f:
        for r in full:
            f.write(json.dumps(r) + "\n")
    prev = [json.loads(l) for l in open(PREV_ROWS) if l.strip()]
    non_mw = [r for r in prev if r["protocol"] != "Moonwell"]
    old_mw = {(r["tx_hash"], r["log_index"]): r for r in prev if r["protocol"] == "Moonwell"}
    with open(OUT_MERGED, "w", encoding="utf-8") as f:
        for r in non_mw + full:
            f.write(json.dumps(r) + "\n")
    print(f"merged = 非 Moonwell {len(non_mw)} + Moonwell {len(full)} = {len(non_mw)+len(full)}")
    # 校验：各类之和
    import collections
    c = collections.Counter(r["trigger_class"] for r in full)
    print("四分类计数:", dict(c), "总和", sum(c.values()))
    # 与旧 58 行对比
    diff = []
    same = 0
    for k, o in old_mw.items():
        n = rows.get(k)
        if not n:
            continue
        if n["trigger_class"] == o["trigger_class"]:
            same += 1
        else:
            diff.append((k[0][:12], o["trigger_class"], n["trigger_class"], o.get("window_blocks"), n.get("window_blocks")))
    print(f"旧 58 行对比: 一致 {same}/{len(old_mw)}; 不一致 {len(diff)}")
    for d in diff:
        print("  ", d)
    rnd = random.Random(20261020)
    for k in rnd.sample(sorted(old_mw), 5):
        o, n = old_mw[k], rows.get(k)
        print("  抽查", k[0][:12], "旧", o["trigger_class"], o.get("window_blocks"), "新", n["trigger_class"] if n else None, n.get("window_blocks") if n else None)


def spot(args):
    """对指定 tx 重新抓取原始 RPC 响应并落盘（独立于主流程，做抽查证据）。"""
    pool = Pool(USE_URLS, RPC_LOG, budget=TOTAL_BUDGET, allowed=ALLOWED)
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    full = {(r["tx_hash"]): r for r in (json.loads(l) for l in open(OUT_FULL) if l.strip())}
    for t in args.spot.split(","):
        r = full[t] if t in full else next(v for k, v in full.items() if k.startswith(t))
        L = r["block_number"]
        borrower = r["borrower"]
        cd = "0x" + SEL_GET_ACCOUNT_LIQUIDITY + pad32_addr(borrower)
        reqs = [
            ("eth_getTransactionReceipt", [r["tx_hash"]]),
            ("eth_call(getAccountLiquidity)@L-1", ("eth_call", [{"to": COMPTROLLER, "data": cd}, hex(L - 1)])),
            ("eth_call(getAccountLiquidity)@L", ("eth_call", [{"to": COMPTROLLER, "data": cd}, hex(L)])),
            ("eth_call(oracle.getUnderlyingPrice(debt))@L", ("eth_call", [{"to": ORACLE, "data": "0x" + SEL_GET_UNDERLYING_PRICE + pad32_addr(r["debt_asset"])}, hex(L)])),
            ("eth_call(oracle.getUnderlyingPrice(collateral))@L", ("eth_call", [{"to": ORACLE, "data": "0x" + SEL_GET_UNDERLYING_PRICE + pad32_addr(r["collateral_asset"])}, hex(L)])),
            ("eth_call(collateral.exchangeRateStored)@L", ("eth_call", [{"to": r["collateral_asset"], "data": SEL_EXCHANGE_RATE_STORED}, hex(L)])),
        ]
        if r["trigger_class"] == "PRE_BLOCK" and r.get("first_liquidatable_block"):
            F = r["first_liquidatable_block"]
            reqs.append((f"eth_call(getAccountLiquidity)@F={F}", ("eth_call", [{"to": COMPTROLLER, "data": cd}, hex(F)])))
            if F - 1 >= L - 1800:
                reqs.append((f"eth_call(getAccountLiquidity)@F-1={F-1}", ("eth_call", [{"to": COMPTROLLER, "data": cd}, hex(F - 1)])))
        if r["trigger_class"] in ("SAME_BLOCK_PUSH", "IN_BLOCK_UNEXPLAINED", "HEALTHY_PRICE_UNCHANGED"):
            reqs.append((f"eth_getLogs(block L={L}, price-update topics)", ("eth_getLogs", [{"fromBlock": hex(L), "toBlock": hex(L), "topics": [sorted(PRICE_UPDATE_TOPICS)]}])))
            for nm, m in (("debt", r["debt_asset"]), ("collateral", r["collateral_asset"])):
                reqs.append((f"eth_call(oracle.getUnderlyingPrice({nm}))@L-1", ("eth_call", [{"to": ORACLE, "data": "0x" + SEL_GET_UNDERLYING_PRICE + pad32_addr(m)}, hex(L - 1)])))
            if r.get("push_info", {}).get("push_tx_hash"):
                reqs.append(("eth_getTransactionByHash(push tx)", ("eth_getTransactionByHash", [r["push_info"]["push_tx_hash"]])))
        out = {"tx_hash": r["tx_hash"], "row": r, "raw": []}
        for name, rq in reqs:
            if isinstance(rq, tuple):
                method, params = rq
            else:
                method, params = name, rq
            try:
                res, raw, host = pool.call(method, params, want_raw=True)
                out["raw"].append({"name": name, "method": method, "params": params, "endpoint": host, "response": raw})
            except RpcRevert as e:
                out["raw"].append({"name": name, "method": method, "params": params, "revert": str(e)})
        p = os.path.join(SAMPLES_DIR, f"{r['trigger_class']}_{r['tx_hash'][:12]}.json")
        with open(p, "w") as f:
            json.dump(out, f, indent=1)
        print("saved", p)
    pool.close()


def probe(args):
    pool = Pool(CANDIDATE_URLS, RPC_LOG, budget=TOTAL_BUDGET)
    data = "0x" + SEL_GET_ACCOUNT_LIQUIDITY + pad32_addr("0x06fd8cfc02980d08ca47ba721422f7e74597e59a")
    for ep in pool.eps:
        try:
            v = pool.call("eth_call", [{"to": COMPTROLLER, "data": data}, hex(51543002)], restrict=[ep], max_attempts=1)
            ok = isinstance(v, str) and int(v[2 + 128:2 + 192], 16) == 103000917009101088207
        except Exception as e:
            ok = f"ERR {str(e)[:80]}"
        print(ep.host, "historical eth_call ok:", ok)
    pool.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="run", choices=["run", "finalize", "spot", "probe"])
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--spot", default="")
    a = ap.parse_args()
    {"run": run, "finalize": finalize, "spot": spot, "probe": probe}[a.mode](a)
