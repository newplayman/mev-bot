#!/usr/bin/env python3
"""R20-LIVE-SPEED: mutation experiments for the newest queue policy, the freshness-first / head-wait rules, the
highest-head-seen rule, the "header not found" retry and the optional fast read endpoint (tools/live/fast_read.py).

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (the working tree is NEVER modified), applies ONE mutation to
the copy, runs the offline test files against it and requires the run to FAIL. Exit code 0 only if the unmutated control passes
and every mutant is killed (a pattern that does not occur exactly once is INVALID, never a kill).

    python3 -m tools.live.mutation_check_live_speed [--only S01,F03] [--jobs 4]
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
FAST = "tools/live/fast_read.py"
TESTS = [
    "tools/live/test_live_runner_speed.py", "tools/live/test_live_runner.py", "tools/live/test_live_runner_review.py",
    "tools/live/test_live_core_safety.py",
]

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ---- queue policy ----
    ("S01", RUN, "        _best_ts, best_pos = max(valid)  # newest timestamp; equal timestamps -> the later line",
     "        _best_ts, best_pos = min(valid)  # newest timestamp; equal timestamps -> the later line", "newest policy works on the OLDEST order"),
    ("S02", RUN, "            self.m.skipped_superseded += 1\n", "            pass\n", "superseded orders are not counted"),
    ("S03", RUN, 'DEFAULT_QUEUE_POLICY = "newest"', 'DEFAULT_QUEUE_POLICY = "fifo"', "the default policy is fifo again"),
    ("S04", RUN, '        if self.cfg.queue_policy == "fifo":\n            return [(rec, len(recs) - pos - 1)',
     '        if True:\n            return [(rec, len(recs) - pos - 1)', "newest degenerates to fifo (every order is processed)"),
    ("S05", RUN, "        _best_ts, best_pos = max(valid)  # newest timestamp; equal timestamps -> the later line",
     "        _best_ts, best_pos = max(valid, key=lambda t: t[0])  # newest timestamp; equal timestamps -> the later line", "equal timestamps: the EARLIER line wins"),
    ("S06", RUN, "        out: List[Tuple[Dict[str, Any], int]] = [(recs[pos], 0) for ts, pos in stamped if ts is None]",
     "        out: List[Tuple[Dict[str, Any], int]] = []", "rows without a timestamp are silently swallowed instead of dropped as freshness_age_unknown"),
    ("S07", RUN, "            if pos == best_pos:\n                continue\n            loser", "            if False:\n                continue\n            loser",
     "the winner is also counted as superseded"),
    # ---- freshness first ----
    ("F01", RUN, "            if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:\n                self._head_wait_expired = True  # too old",
     "            if False:\n                self._head_wait_expired = True  # too old",
     "the head wait is not abandoned when the order ages out"),
    ("F02", RUN, "        head, wait_ms, reached = self._await_head(quote_block, head, float(raw_ts) + cfg.max_order_age_ms / 1000.0)",
     "        head, wait_ms, reached = self._await_head(quote_block, head)", "the order's expiry time is not passed to the head wait"),
    ("F03", RUN, "            m.dropped_stale_head_wait += 1\n", "            pass\n", "an order that aged out in the head wait is not counted"),
    # ---- highest head seen / header not found ----
    ("H01", RUN, "        if h > self._max_head:\n            self._max_head = h\n",
     "        self._max_head = h\n", "the head may go backwards (last answer instead of the highest seen)"),
    ("H02", RUN, '            if block == "latest" or not self._is_head_unavailable(ex):\n                raise',
     '            raise', "header not found at N is not retried"),
    ("H03", RUN, '            if block == "latest" or not self._is_head_unavailable(ex):',
     '            if getattr(ex, "kind", "rpc") != "rpc" or "header not found" not in str(ex).lower():', "`latest` reads are retried on header not found"),
    # ---- fast read endpoint: routing / config ----
    ("R01", RUN, "            read_transport = self._setup_fast_read(fast_transport)\n", "            self._setup_fast_read(fast_transport)\n",
     "fast endpoint configured but the reads still go to the public RPC"),
    ("R02", RUN, '        problems.append("--fast-read-secrets-file and --fast-read-endpoint-env are alternatives: give only one")', "        pass",
     "two URL sources are accepted at once"),
    ("R03", RUN, "            self._redact_secrets = [x for x in (url, secret, urlparse(secret).path.strip(\"/\")) if len(x) >= 8]",
     "            self._redact_secrets = []", "the file scrubber knows no secret"),
    # ---- fast read endpoint: host / URL guard ----
    ("U01", FAST, "    if not host_is_chainstack(host):", "    if False:", "any host is accepted (no Chainstack domain check)"),
    ("U02", FAST, "    if pin is not None and host != pin:", "    if False:", "the exact --fast-read-host pin is not enforced"),
    ("U03", FAST, "    if u.username is not None or u.password is not None or port not in (None, 443):", "    if False:", "userinfo / custom ports accepted"),
    ("U04", FAST, "    return any(host.endswith(sfx) and len(host) > len(sfx) for sfx in CHAINSTACK_HOST_SUFFIXES)",
     "    return any(sfx.lstrip('.') in host for sfx in CHAINSTACK_HOST_SUFFIXES)", "substring instead of suffix host match"),
    ("U05", FAST, '    if u.scheme != "https" or not _HOST.fullmatch(host):', '    if not _HOST.fullmatch(host):', "http:// URLs accepted"),
    ("U06", FAST, '    if u.params or u.query or u.fragment or ".." in u.path or not _PATH.fullmatch(u.path or ""):', "    if False:", "query / fragment / odd paths accepted"),
    ("U07", FAST, "        self.url = display\n", "        self.url = secret\n", "the transport's public `url` shows the secret URL"),
    ("U08", FAST, '        return f"FastHttpTransport({self.url})"', '        return f"FastHttpTransport({self._secret_url})"', "repr of the transport shows the secret URL"),
    ("U09", FAST, "            resp = self._session.post(self._secret_url, data=json.dumps(payload), timeout=self.timeout, allow_redirects=False)",
     "            resp = self._session.post(self._secret_url, data=json.dumps(payload), timeout=self.timeout)", "the fast transport follows redirects"),
    ("U10", FAST, "        except Exception as ex:  # noqa: BLE001 -- class name only (messages may embed the URL)\n            self._session = None\n            return TransportResult(None, None, type(ex).__name__)",
     "        except Exception as ex:  # noqa: BLE001 -- class name only (messages may embed the URL)\n            self._session = None\n            return TransportResult(None, None, str(ex))",
     "transport errors carry the exception MESSAGE (and so the URL)"),
    ("U11", FAST, "    if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):", "    if not isinstance(name, str):", "a pasted URL is accepted as the env var NAME"),
    # ---- fast read endpoint: rate limit / 429 ----
    ("L01", FAST, "            if len(self._window) >= self.limit:", "            if False:", "no rate limit"),
    ("L02", FAST, "            if now < self._backoff_until:", "            if False:", "no 429 back-off"),
    ("L03", FAST, "                if not self.patient:\n                    self._refuse()\n                self.clock.sleep(wait)",
     "                self.clock.sleep(wait)", "an order being evaluated sleeps through a 429 back-off instead of being skipped"),
    ("L04", FAST, "DEFAULT_MAX_RPS = 8.0", "DEFAULT_MAX_RPS = 25.0", "default rate limit 25 RPS instead of 8"),
    ("L05", FAST, "                self._streak += 1\n", "                pass\n", "the 429 back-off never grows"),
    ("L06", RUN, "            if self._awaiting_receipt:\n                raise  # the tx is out", "            if False:\n                raise  # the tx is out",
     "a rate limit during the receipt wait (tx already sent) is swallowed as a skip"),
    ("L07", RUN, "        if self.fast_limiter is not None:\n            self.fast_limiter.patient = True\n", "        if self.fast_limiter is not None:\n            pass\n",
     "the limiter stays impatient during the receipt wait of a sent tx"),
    ("L08", RUN, "        finally:\n            lim.patient = True\n            self._awaiting_receipt = False", "        finally:\n            self._awaiting_receipt = False",
     "the limiter stays impatient after an order"),
    ("L09", RUN, "            self.m.skipped_fast_rate_limited += 1\n", "            pass\n", "rate-limited skips are not counted"),
    # ---- pinned gate / reference call, narrowed host, pre-charge guard, scrubbed output ----
    ("G01", RUN, "            gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)  # pinned to the highest head seen, not `latest`",
     '            gate = self._simulate(pr.sim_calldata or pr.calldata, "latest", estimate=False)  # pinned to the highest head seen, not `latest`', "the final gate is on `latest` again"),
    ("G02", RUN, "                sim_l = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)", '                sim_l = self._simulate(pr.sim_calldata or pr.calldata, "latest", estimate=False)',
     "the reference call is on `latest` again"),
    ("G03", RUN, "            if gate.head_unavailable:", "            if False:", "an unavailable gate block is not a skip (it is judged as a plain class)"),
    ("G04", RUN, '        return getattr(ex, "kind", "rpc") == "rpc" and ("header not found" in msg or "unknown block" in msg)',
     '        return getattr(ex, "kind", "rpc") == "rpc" and ("header not found" in msg)', "`unknown block` is not recognised as a missing head block"),
    ("G05", RUN, "                if sim_l.head_unavailable:", "                if False:", "an unavailable reference-call block does not skip the order"),
    ("G06", RUN, "        self.m.skipped_gate_head_unavailable += 1\n", "        pass\n", "skipped_gate_head_unavailable is not counted"),
    ("G07", FAST, 'CHAINSTACK_HOST_SUFFIXES = (".core.chainstack.com",)', 'CHAINSTACK_HOST_SUFFIXES = (".core.chainstack.com", ".p2pify.com")', "the host suffix list is widened again"),
    ("C01", RUN, "            if block_margin < r.cfg.min_block_margin or deadline_margin < r.cfg.min_deadline_margin_s:\n                raise PreChargeSkip",
     "            if block_margin < r.cfg.min_block_margin:\n                raise PreChargeSkip", "pre-charge: the deadline margin is not re-checked"),
    ("C02", RUN, "            if block_margin < r.cfg.min_block_margin or deadline_margin < r.cfg.min_deadline_margin_s:\n                raise PreChargeSkip",
     "            if deadline_margin < r.cfg.min_deadline_margin_s:\n                raise PreChargeSkip", "pre-charge: the block margin is not re-checked"),
    ("C03", RUN, "                self.runner._note_head(int(res.body[\"result\"], 16))", "                pass", "pre-charge: the submitter's own head read is not used"),
    ("C04", RUN, "            self._release_pre(oid)\n            return\n        finally:", "            return\n        finally:", "a free pre-charge skip keeps the reservation"),
    ("C05", RUN, "        elif method == \"eth_getTransactionCount\":", "        elif method == \"eth_getTransactionCountX\":", "pre-charge: the guard never fires"),
    ("O01", RUN, "    print(runner._scrub(scrub_text(f\"[live_runner] exit {code}: {runner.stop_reason}; summary at {runner.out_dir / 'runner_summary.json'}\")))",
     "    print(f\"[live_runner] exit {code}: {runner.stop_reason}; summary at {runner.out_dir / 'runner_summary.json'}\")", "main prints the stop reason unscrubbed"),
    ("O02", RUN, "        print(runner._scrub(scrub_text(f\"[live_runner] fatal {type(exc).__name__}: {exc}\")), file=sys.stderr)",
     "        print(f\"[live_runner] fatal {type(exc).__name__}: {exc}\", file=sys.stderr)", "main prints a fatal exception unscrubbed"),
    ("O03", RUN, "        return mo.group(0) if not host.endswith(\".chainstack.com\") else fast_read.redacted_display(host)", "        return mo.group(0)", "scrub_text leaves Chainstack URLs alone"),
]


def _tests(root: Path) -> List[str]:
    return TESTS


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutspd_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][7:100] + "]" if fails else "")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutspd_ctl_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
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
