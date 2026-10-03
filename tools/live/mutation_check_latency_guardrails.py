#!/usr/bin/env python3
"""R20-LATENCY-GUARDRAILS: mutation experiments for latency guardrails.

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (working tree is NEVER modified),
applies ONE mutation to the copy and runs tools/live/test_latency_guardrails.py against it;
the run must FAIL (= the mutant is KILLED).

    python3 -m tools.live.mutation_check_latency_guardrails [--only LG01,LG02] [--jobs 6]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
RUN = "tools/live/live_runner.py"
SUB = "tools/live/live_submitter.py"
GOV = "tools/live/governor.py"
TESTS = ["tools/live/test_latency_guardrails.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "LG01",
        RUN,
        "head_anchor_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
        'head_anchor_transport = ls.HttpTransport("https://paid.fast.robinhood.com", frozenset({"paid.fast.robinhood.com"}))',
        "head anchor background refresh uses paid/fast endpoint instead of public RPC",
    ),
    (
        "LG02",
        RUN,
        "if anchor is None or now - anchor[1] > PROVIDER_ANCHOR_MAX_AGE_S:",
        "if anchor is None:  # LG02: omit 30s max age check",
        "head anchor max age check omitted in hot path _provider_head",
    ),
    (
        "LG03",
        RUN,
        "self.m.head_anchor_fallback_sync += 1  # sync fallback for stale anchor",
        "pass  # LG03: omit fallback count",
        "stale head anchor does not count or record fallback to sync",
    ),
    (
        "LG04",
        RUN,
        'self._bg_anchor_refresher: Optional[HeadAnchorRefresher] = self._make_head_anchor_refresher(head_anchor_transport) if cfg.head_anchor_refresh == "background" else None',
        "self._bg_anchor_refresher: Optional[HeadAnchorRefresher] = self._make_head_anchor_refresher(head_anchor_transport)  # LG04: start even if off",
        "head anchor refresh thread starts even when mode is off",
    ),
    (
        "LG05",
        SUB,
        '                    if prev_gas == new_gas and prev.get("target_block") == target and prev_loss == req_loss:\n                        g.reserve(order_id, new_gas, target, persist=False, **kw)',
        '                    if prev.get("target_block") == target and prev_loss == req_loss:  # LG05: omit amount check\n                        g.reserve(order_id, new_gas, target, persist=False, **kw)',
        "dedupe reserve fsync skips write even when reserved amount changed",
    ),
    (
        "LG06",
        SUB,
        '                if self.cfg.dedupe_reserve_fsync == "on" and bool(prev) and _accepts_kw(g.reserve, "persist"):',
        '                if True and bool(prev) and _accepts_kw(g.reserve, "persist"):  # LG06: dedupe even when dedupe_reserve_fsync is off',
        "dedupe reserve fsync skips write even when flag is off",
    ),
    (
        "LG07",
        RUN,
        "return self._max_head, (self.clock.monotonic() - t0) * 1000.0, False",
        "return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True  # LG07: return reached=True on timeout",
        "await head event mode returns reached=True on timeout",
    ),
    (
        "LG08",
        RUN,
        'if self.cfg.await_head_mode == "event" and self.cfg.v2_guard_replaces_gate:',
        'if self.cfg.await_head_mode == "event":  # LG08: affect non-v2 path',
        "await head event mode affects non-v2 guard paths",
    ),
    (
        "LG09",
        RUN,
        "if not (isinstance(cfg.receipt_poll_interval_s, (int, float)) and not isinstance(cfg.receipt_poll_interval_s, bool) and 0.1 <= cfg.receipt_poll_interval_s <= 1.0):",
        "if not (isinstance(cfg.receipt_poll_interval_s, (int, float)) and not isinstance(cfg.receipt_poll_interval_s, bool) and cfg.receipt_poll_interval_s <= 1.0):  # LG09: omit lower bound check",
        "receipt poll interval lower bound validation omitted",
    ),
    (
        "LG10",
        RUN,
        "        m, cfg = self.m, self.cfg\n        self._await_post_settlement()",
        "        m, cfg = self.m, self.cfg\n        pass  # LG10: do not await post settlement",
        "async post settlement does not await completion before next send",
    ),
    (
        "LG11",
        RUN,
        '        try:\n            self.submitter.halt(reason)  # FIRST: the (persisted) halt is what matters; the event below is observability\n            self._event("nonce_halt", order_id=oid, reason=reason[:200])\n        finally:\n            self._fault("nonce_mismatch_halt")',
        "        pass  # LG11: nonce mismatch fails to halt runner or submitter",
        "failed post settlement verification does not halt next send",
    ),
    (
        "LG12",
        RUN,
        '                if self.cfg.async_post_settlement == "on":\n                    self._start_async_post_settlement(oid)\n                else:\n                    self._after_settlement(oid)',
        "                if True:  # LG12: always run async\n                    self._start_async_post_settlement(oid)\n                else:\n                    self._after_settlement(oid)",
        "post settlement runs asynchronously even when flag is off",
    ),
    (
        "LG13",
        RUN,
        "            raise err\n",
        "            pass  # M01\n",
        "async: an exception of the post-settlement worker is swallowed in _await_post_settlement -> next send goes out",
    ),
    (
        "LG14",
        RUN,
        "            except Exception as exc:  # noqa: BLE001\n                self._post_settlement_error = exc",
        "            except Exception as exc:  # noqa: BLE001\n                pass  # M02",
        "async: the worker swallows its own exception (check could not run) -> next send goes out",
    ),
    (
        "LG15",
        RUN,
        "head_anchor_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
        "head_anchor_transport = self.fast_limiter if self.fast_limiter is not None else ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)  # M06",
        "anchor thread reads through the PAID fast endpoint when one is configured",
    ),
    (
        "LG16",
        RUN,
        "(not self._bg_anchor_refresher.is_alive() or self._bg_anchor_refresher.has_error)",
        "(self._bg_anchor_refresher.has_error)",
        "a DEAD anchor thread is not noticed (only an error flag is)",
    ),
    (
        "LG17",
        RUN,
        "            t0 = self.clock.monotonic()\n            limit_s = self.cfg.max_head_wait_ms / 1000.0\n            with self._head_cond:",
        "            t0 = self.clock.monotonic()\n            limit_s = 2 * self.cfg.max_head_wait_ms / 1000.0  # M09\n            with self._head_cond:",
        "event mode: timeout limit doubled (2x max_head_wait_ms)",
    ),
    (
        "LG18",
        SUB,
        "self.clock.sleep(self.cfg.receipt_poll_interval_s)\n",
        "self.clock.sleep(0.5)  # M10\n",
        "poll_receipt ignores --receipt-poll-interval-s (always 0.5)",
    ),
    (
        "LG19",
        RUN,
        "            if bn > self._max_head:\n                self._max_head = bn\n        self.notify_head(bn)",
        "            self._max_head = bn  # M18\n        self.notify_head(bn)",
        "anchor thread overwrites _max_head with the (possibly older / lower) RPC head instead of raising it",
    ),
    (
        "LG20",
        SUB,
        "RECEIPT_MIN_INTERVAL = 0.1",
        "RECEIPT_MIN_INTERVAL = 0.0  # M11",
        "the <=10 receipt reads/s floor is removed",
    ),
    (
        "LG21",
        RUN,
        "            balance = fresh_bal\n",
        "            pass  # N01\n",
        "N01: async next order keeps the balance read BEFORE the wait (re-read result dropped)",
    ),
    (
        "LG22",
        "tools/live/engine.py",
        "            pipeline.on_new_head = _hooked_on_new_head\n",
        "            pass  # N05\n",
        "N05: F1 wiring: the engine does not hook the pipeline's on_new_head -> nobody notifies",
    ),
    (
        "LG23",
        RUN,
        '                    self._fault("post_settlement_failed")\n',
        "                    pass  # N06\n",
        "N06: m1: a BaseException of the worker does not stop the runner (no _fault in the worker)",
    ),
    (
        "LG24",
        RUN,
        "            err = self._post_settlement_error\n            raise err",
        "            err = self._post_settlement_error\n            self._post_settlement_error = None  # N07\n            raise err",
        "N07: m1: the latched worker error is cleared when raised (consumed by the first raise)",
    ),
    (
        "LG25",
        GOV,
        '        created_at = (previous["created_at_utc"] if (not persist and previous is not None and "created_at_utc" in previous) else time.time())',
        "        created_at = time.time()  # N08",
        "N08: m4: persist=False refreshes created_at_utc in memory only (disk keeps the old one)",
    ),
    (
        "LG26",
        "tools/live/live_rpc.py",
        '        with getattr(self, "_lock", threading.Lock()):\n            if self.calls >= self.max_calls:',
        "        with threading.Lock():  # N10 (fresh lock per call = no serialisation)\n            if self.calls >= self.max_calls:",
        "N10: m2: BudgetedTransport.post no longer serialised",
    ),
    (
        "LG27",
        RUN,
        '        except BaseException as exc:  # noqa: BLE001\n            self.exit_code = EXIT_FAULT\n            self._fault("post_settlement_failed_at_finish")\n',
        "        except BaseException as exc:  # noqa: BLE001\n            pass  # N14\n",
        "N14: m1: finish() swallows a worker failure again",
    ),
    (
        "LG28",
        RUN,
        '        self._stop = True\n        if self.stop_reason is None or self.stop_reason in ("max_orders_reached", "signal", "orders_exhausted", "clean_shutdown"):\n            self.stop_reason = reason\n',
        "        self.request_stop(reason)  # N15\n",
        "N15: m3: _fault does not override a clean stop reason (nonce halt after max_orders reports max_orders_reached)",
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutlatguard_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        imp = subprocess.run(
            [sys.executable, "-c", "import tools.live.live_runner, tools.live.live_submitter, tools.live.governor, tools.live.engine"],
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
        if imp.returncode != 0:
            return mid, "INVALID", f"import check failed: {imp.stdout[-200:]}"
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutlatguard_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
