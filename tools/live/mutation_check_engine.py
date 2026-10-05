#!/usr/bin/env python3
"""R20-ENGINE v0.1: mutation experiments for the in-process engine (tools/live/engine.py) and the engine-only options it switches on in
LiveRunner / LiveSubmitter / the pre-charge guard (head_provider, balance_cache, nonce_local, the t_send_raw probe, the external order source).

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (the working tree is NEVER modified), applies ONE mutation to the copy and
runs tools/live/test_engine.py against it; the run must FAIL (= the mutant is KILLED). A pattern that does not occur exactly once is INVALID
(never a kill). Exit code 0 only if the unmutated control passes and every mutant is killed.

    python3 -m tools.live.mutation_check_engine [--only E01,E07] [--jobs 8]

The "X.." ids are the review's mutants (ops/review_engine/mutate_engine_review.py, written against the v0 engine) translated to the new
architecture where the guarded behaviour still exists; the v0-only ones have no counterpart (see the task report): X03 (receipt thread),
X30 (NonceManager), X31 (startup pending != latest), X26/X28/X29/X39 (shared submitter / Governor code: killed by their own mutation scripts).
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
ENG = "tools/live/engine.py"
RUN = "tools/live/live_runner.py"
SUB = "tools/live/live_submitter.py"
SIG = "tools/live/executor_signer.py"
PIPE = "tools/shadow/pipeline.py"
TESTS = ["tools/live/test_engine.py"]

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ---- head_provider (not a guard-rail change: where the head comes from) ----
    ("E01", RUN, "            if need is None or ph >= need:\n                self.m.head_provider_used += 1", "            if True:\n                self.m.head_provider_used += 1",
     "head provider: a block BELOW the needed one is trusted (no RPC fallback)"),
    ("E02", RUN, "        ph = self._provider_head()\n        if ph is not None:\n            if need is None", "        ph = self._provider_head() or self._max_head\n        if ph is not None:\n            if need is None",
     "head provider: no answer (None) is trusted as 'the head we know': no RPC fallback"),
    ("E03", RUN, "            if ph is not None and self._max_head >= quote_block:", "            if ph is not None:",
     "head wait: any provider answer ends the wait, even one below the quote block"),
    ("E04", RUN, "        except Exception:  # noqa: BLE001\n            h = None\n        if isinstance(h, bool)", "        except ZeroDivisionError:  # noqa: BLE001\n            h = None\n        if isinstance(h, bool)",
     "head provider: an exception of the provider escapes (no fallback to the RPC)"),
    ("E05", RUN, "        if isinstance(h, bool) or not isinstance(h, int) or h <= 0:", "        if h is None:", "head provider: garbage (str / bool / 0) is accepted as a block number"),
    ("E06", ENG, "        return None if p is None else p.current_feed_head()", "        return None", "engine: the pipeline's feed head is not wired to the head provider"),
    # ---- balance cache (user-approved change 1) ----
    ("E07", RUN, "            if self._stamp is None or self.clock.monotonic() - self._stamp > self.stale_ttl_s:\n                return None",
     "            if self._stamp is None:\n                return None", "balance cache: a value older than 30 s is still served (stale balance never rejected)"),
    ("E08", RUN, "self.clock.monotonic() - self._stamp > self.stale_ttl_s:\n                return None\n            return self._balance",
     "self.clock.monotonic() - self._stamp >= self.stale_ttl_s:\n                return None\n            return self._balance", "balance cache: the age limit is exclusive (30.0 s counts as stale)"),
    ("E09", RUN, "                    self.refresh_failed += 1\n                    self.last_error = type(exc).__name__\n",
     "                    self.refresh_failed += 1\n                    self.last_error = type(exc).__name__\n                    self._stamp = self.clock.monotonic()\n",
     "balance cache: a FAILED refresh re-arms the freshness timestamp"),
    ("E10", RUN, 'self._check("balance_cache_primed", primed is not None,', 'self._check("balance_cache_primed", True,', "startup: a failed first balance read is not refused"),
    ("E11", RUN, "        if self._balance_cache is not None:\n            self._balance_cache.refresh()  # a failed read", "        if False:\n            self._balance_cache.refresh()  # a failed read",
     "balance cache: no refresh after the receipt"),
    ("E12", RUN, "            if bal is None:\n                m.skipped_balance_stale += 1", "            if bal is None:\n                pass", "balance cache: an unknown balance is not counted (skipped_balance_stale)"),
    ("E14", RUN, "            bal = self._balance_cache.get_balance()\n            if bal is None:", "            bal = self.chain.balance(self.eoa_address)\n            if bal is None:",
     "balance cache: the per-order eth_getBalance RPC is back"),
    # ---- local nonce (user-approved change 2) ----
    ("E15", RUN, "        if self.cfg.nonce_local:\n            self._verify_local_nonce(oid)", "        if False:\n            self._verify_local_nonce(oid)", "nonce: no verification after the receipt"),
    ("E19", RUN, '            self.submitter.halt(reason)  # FIRST: the (persisted) halt is what matters; the event below is observability\n', '            pass\n',
     "nonce: the submitter is not halted (a later order is still signed and sent)"),
    ("E20", RUN, "            self.submitter.halt(reason)  # FIRST:", "            self.submitter._sub.halted = reason  # FIRST:", "nonce: the halt is not persisted (a restart would trade on)"),
    ("E21", RUN, '        self._fault("nonce_mismatch_halt")', "        pass", "nonce: the runner does not stop taking orders after the halt"),
    ("E22", RUN, "        self._nonce = nonce + 1\n        self._journal(oid, \"sent\"", "        self._journal(oid, \"sent\"", "nonce: no local increment after an accepted send"),
    ("E23", RUN, '                self._nonce = self.chain.nonce(self.signer.address, "pending")', "                self._nonce = 0", "nonce: the startup bootstrap is skipped (nonce 0)"),
    ("E24", RUN, "            if self.runner.cfg.nonce_local:\n                self._recheck_margins()", "            if False:\n                self._recheck_margins()",
     "pre-charge guard: with a local nonce the margin re-check never fires"),
    ("E25", RUN, "        if blocks_left < r.cfg.min_block_margin or secs_left < r.cfg.min_deadline_margin_s:\n            raise PreChargeSkip({\"block_margin\": blocks_left",
     "        if blocks_left < r.cfg.min_block_margin:\n            raise PreChargeSkip({\"block_margin\": blocks_left", "pre-charge guard (local nonce): the deadline margin is not re-checked"),
    ("E26", RUN, '            self.ledger.bind_tx(oid, out.tx_hash, nonce)\n        except', "            pass\n        except", "a sent order is not bound to its tx (receipts would never book)"),
    # ---- mailbox / on_order / executor ----
    ("E27", ENG, "            self._slot = item\n            self._cond.notify()", "            self._slot = self._slot if self._slot is not None else item\n            self._cond.notify()", "mailbox: a newer order does not overwrite the older one"),
    ("E28", ENG, "            if self._slot is not None:\n                self.superseded += 1", "            if self._slot is not None:\n                pass", "mailbox: overwrites are not counted"),
    ("E29", ENG, "        self.mailbox.put(d)\n\n    def on_started", "        self.runner.chain.block_number()\n        self.mailbox.put(d)\n\n    def on_started", "on_order performs an RPC (blocking I/O on the event loop)"),
    ("E30", ENG, '        d["_engine_timing"] = dict(timing)\n        self.mailbox.put(d)', '        d["_engine_timing"] = dict(timing)\n        open(self.runner.out_dir / "cb.log", "a").write("x")\n        self.mailbox.put(d)',
     "on_order writes a file (disk I/O on the event loop)"),
    ("E31", ENG, "        d = json.loads(order.to_json_line())", "        d = dataclasses.asdict(order)", "on_order: the dict is not the shadow writer's JSONL line"),
    ("E32", ENG, "        if not self._accepting:\n            self.not_accepting_drops += 1", "        if False:\n            self.not_accepting_drops += 1", "on_order queues while the engine does not accept"),
    ("E33", ENG, '        timing = d.pop("_engine_timing", None) or {}', '        timing = d.get("_engine_timing") or {}', "the runner is handed the order dict WITH the engine's timing key"),
    ("E34", ENG, '            r._fault(f"internal_error:{type(exc).__name__}")\n        finally:\n            self._cur = None', '            pass\n        finally:\n            self._cur = None',
     "an unexpected exception in process_order does not stop the engine"),
    ("E35", ENG, "            while not self._stop.is_set() and not r.stopped:", "            while not self._stop.is_set():", "the executor keeps taking orders after the runner stopped (halt / cap / fault)"),
    ("E37", ENG, "        self._accepting = False\n        self._stop.set()\n        self.mailbox.close()", "        self._stop.set()\n        self.mailbox.close()", "shutdown does not stop accepting orders"),
    # ---- shutdown ----
    ("E38", ENG, "            t.join(self._shutdown_wait_s())\n            if t.is_alive():", "            if t.is_alive():", "shutdown does not wait for the order in flight (aborts its receipt wait)"),
    ("E39", ENG, "        self._accepting = False\n        self._stop.set()\n        self.mailbox.close()\n        t = self._thread\n",
     '        self.runner.request_stop("shutdown")\n        self._accepting = False\n        self._stop.set()\n        self.mailbox.close()\n        t = self._thread\n',
     "shutdown stops the RUNNER first (the receipt wait of the in-flight order is aborted)"),
    ("E40", ENG, "            self._finished = True\n            self.runner.finish()", "            self._finished = True", "shutdown never calls runner.finish()"),
    ("E41", RUN, "        try:\n            self.write_summary()\n        finally:\n            if self.tailer is not None:", "        try:\n            pass\n        finally:\n            if self.tailer is not None:", "finish() does not write the summary"),
    ("E42", ENG, "        if self._thread is None and not self._stop.is_set():\n            self._accepting = True", "        if self._thread is None and not self._stop.is_set():\n            self.runner.submitter._sub.install_signal_handlers()\n            self._accepting = True",
     "the engine installs LiveSubmitter's SIGTERM / SIGINT handlers"),
    # ---- startup / external source ----
    ("E43", ENG, "    if reason is not None:  # the shadow session is NOT started", "    if False:  # the shadow session is NOT started", "a failed startup still starts the shadow session"),
    ("E44", RUN, "        self._event(\"startup_failed\", error=reason[:300])\n        self.finish()", "        self._event(\"startup_failed\", error=reason[:300])", "a failed startup leaves the runner unfinished (no summary, submitter lock held)"),
    ("E45", RUN, 'None if cfg.order_source == "external" else (tailer or OrderTailer(cfg.orders_path))  # type: ignore[arg-type]',
     "(tailer or OrderTailer(cfg.orders_path or Path(os.devnull)))  # type: ignore[arg-type]", "an external-source runner builds an order tailer"),
    ("E46", RUN, '        if self.tailer is None:\n            raise RuntimeError("run() needs an order tailer', '        if False:\n            raise RuntimeError("run() needs an order tailer', "run() is usable with an external order source"),
    ("E47", ENG, "cfg, orders_path=None, order_source=\"external\", live_fast_path=True,", "cfg, orders_path=None, order_source=\"external\", live_fast_path=False,", "the engine does not force --live-fast-path"),
    ("E48", ENG, "head_provider=self._feed_head, balance_cache=True,\n            nonce_local=True,", "head_provider=self._feed_head, balance_cache=False,\n            nonce_local=True,", "the engine does not switch the balance cache on"),
    ("E49", ENG, "            nonce_local=True, on_before_send_raw", "            nonce_local=False, on_before_send_raw", "the engine does not switch the local nonce on"),
    # ---- the t_send_raw probe ----
    ("E50", SUB, "        self._check_caps_and_charge(order_id, signed, calldata_hash, live)\n        if self.on_before_send_raw is not None:  # the probe never changes what is sent: its failure is ignored\n            try:\n                self.on_before_send_raw(order_id, signed)\n            except Exception:  # noqa: BLE001\n                pass\n",
     "        if self.on_before_send_raw is not None:  # the probe never changes what is sent: its failure is ignored\n            try:\n                self.on_before_send_raw(order_id, signed)\n            except Exception:  # noqa: BLE001\n                pass\n        self._check_caps_and_charge(order_id, signed, calldata_hash, live)\n",
     "t_send_raw is stamped BEFORE the charge"),
    ("E51", SUB, "        if self.on_before_send_raw is not None:  # the probe never changes what is sent: its failure is ignored\n            try:\n                self.on_before_send_raw(order_id, signed)\n            except Exception:  # noqa: BLE001\n                pass\n        try:\n            outcome = self._send_raw(signed, options)\n",
     "        try:\n            outcome = self._send_raw(signed, options)\n",
     "t_send_raw is never stamped"),
    ("E52", SUB, "            except Exception:  # noqa: BLE001\n                pass\n        try:\n            outcome = self._send_raw(signed, options)", "            except KeyError:  # noqa: BLE001\n                pass\n        try:\n            outcome = self._send_raw(signed, options)",
     "a failing t_send_raw probe changes what is sent (the exception escapes after the charge)"),
    # ---- rate limiter / refuse / separate transports ----
    ("E53", RUN, "        lim.patient = False\n        self._awaiting_receipt = False\n        try:\n            self._process_order(", "        lim.patient = True\n        self._awaiting_receipt = False\n        try:\n            self._process_order(",
     "patient is not turned off on the hot path (a 429 is retried instead of skipping the order)"),
    ("E54", SUB, "        if self.cfg.mode != \"live\":\n            reasons.append(f\"mode is {self.cfg.mode!r}, not 'live'\")", "        if False:\n            reasons.append(f\"mode is {self.cfg.mode!r}, not 'live'\")",
     "refuse mode broadcasts (the only thing that keeps it from sending once every other key is turned)"),
    # ---- review round: head-provider plausibility, guard / nonce / finish robustness, main() pre-checks ----
    ("E65", RUN, "        if h > anchor[0] + PROVIDER_MAX_LEAD_BLOCKS + (now - anchor[1]) * PROVIDER_MAX_BLOCKS_PER_S:", "        if False:", "head provider: an implausibly high head is trusted (no lead limit)"),
    ("E66", RUN, "        if anchor is None or now - anchor[1] > PROVIDER_ANCHOR_MAX_AGE_S:", "        if anchor is None:", "head provider: the RPC anchor never expires (a stale yardstick)"),
    ("E67", RUN, "        if self.head_provider is not None and not from_provider:", "        if self.head_provider is not None:", "head provider: its own answers move the anchor (judged against itself)"),
    ("E68", RUN, "PROVIDER_MAX_LEAD_BLOCKS + (now - anchor[1]) * PROVIDER_MAX_BLOCKS_PER_S:", "PROVIDER_MAX_LEAD_BLOCKS + 0 * PROVIDER_MAX_BLOCKS_PER_S:", "head provider: no growth allowance since the anchor"),
    ("E69", RUN, "BALANCE_REFRESH_S = 10.0\n", "BALANCE_REFRESH_S = 1e9\n", "balance cache: the background refresh interval is effectively never"),
    ("E70", RUN, "BALANCE_MAX_AGE_S = 30.0\n", "BALANCE_MAX_AGE_S = 300.0\n", "balance cache: the age limit is 300 s instead of 30 s"),
    ("E72", RUN, "        if blocks_left < r.cfg.min_block_margin or secs_left < r.cfg.min_deadline_margin_s:\n            raise PreChargeSkip({\"block_margin\": blocks_left",
     "        if secs_left < r.cfg.min_deadline_margin_s:\n            raise PreChargeSkip({\"block_margin\": blocks_left", "pre-charge guard (local nonce): the block margin is not re-checked"),
    ("E73", RUN, "        blocks_left = self._limits[0] - r._max_head\n", "        blocks_left = self._limits[0] - 0\n", "pre-charge guard (local nonce): the margin is measured from head 0"),
    ("E74", RUN, '            self.submitter.halt(reason)  # FIRST: the (persisted) halt is what matters; the event below is observability\n            self._event("nonce_halt", order_id=oid, reason=reason[:200])\n',
     '            self._event("nonce_halt", order_id=oid, reason=reason[:200])\n            self.submitter.halt(reason)  # FIRST: the (persisted) halt is what matters; the event below is observability\n',
     "nonce: the halt comes AFTER the event write (a failing write skips the halt)"),
    ("E75", RUN, '        finally:\n            self._fault("nonce_mismatch_halt")  # whatever failed above', '        except KeyError:\n            self._fault("nonce_mismatch_halt")  # whatever failed above',
     "nonce: the fault / stop is not guaranteed when the halt or its event fails"),
    ("E76", RUN, "            try:\n                self._balance_cache.close()\n            except Exception:  # noqa: BLE001", "            try:\n                self._balance_cache.close()\n            except KeyError:  # noqa: BLE001",
     "finish(): a failing balance-cache close skips the summary and the submitter's state lock release"),
    ("E77", ENG, "        return json.loads(text)  # the scrubbed copy", "        return s  # the scrubbed copy", "engine: summary() returns the UNscrubbed dict (it goes into the shadow's run_summary.json)"),
    ("E78", ENG, "    if missing:\n        print(f\"[engine] config error: shadow input", "    if False:\n        print(f\"[engine] config error: shadow input", "main(): the shadow inputs are not checked before the runner (and a first-run marker) is built"),
    ("E79", ENG, "    finally:\n        engine.on_shutdown_begin()  # idempotent safety net", "    except KeyError:\n        pass  # idempotent safety net", "main(): no finish() safety net when run_session exits (SystemExit)"),
    ("E80", ENG, "        return max(SHUTDOWN_WAIT_S, self.runner.cfg.receipt_timeout_s + SHUTDOWN_RECEIPT_MARGIN_S)", "        return SHUTDOWN_WAIT_S", "shutdown: the wait ignores a long --receipt-timeout-s"),
    # ---- coordinator round 2: nonce retry window, public-RPC balance cache with an hourly cap, the runner stopping ends the process ----
    ("E13", RUN, "return BalanceCache(ls.Reader(balance_transport), self.eoa_address, max_per_hour=cfg.balance_refresh_max_per_hour, clock=self.clock)",
     "return BalanceCache(ls.Reader(self.budget), self.eoa_address, max_per_hour=cfg.balance_refresh_max_per_hour, clock=self.clock)",
     "balance cache: reads through the EXECUTOR's transport (shared connection, counted in its budget)"),
    ("E16", RUN, "                if onchain == self._nonce:\n                    self.m.nonce_checks_ok += 1", "                if True:\n                    self.m.nonce_checks_ok += 1", "nonce: any answer is accepted"),
    ("E17", RUN, "                if onchain == self._nonce:\n                    self.m.nonce_checks_ok += 1", "                if onchain == self._nonce - 1:\n                    self.m.nonce_checks_ok += 1",
     "nonce: the check is off by one (false halt after every trade)"),
    ("E18", RUN, '                last = f"nonce_check_failed: {type(exc).__name__} (still failing after {NONCE_CHECK_WINDOW_S:g} s)"\n', "                return\n", "nonce: an unreadable nonce is fail-OPEN (no halt)"),
    ("E36", ENG, "            self._accepting = False\n            if r.stopped and not self._stop.is_set():", "            if r.stopped and not self._stop.is_set():", "an executor that exited (or crashed) still 'accepts' orders"),
    ("E71", RUN, "                if onchain == self._nonce:\n                    self.m.nonce_checks_ok += 1", "                if onchain <= self._nonce:\n                    self.m.nonce_checks_ok += 1", "nonce: a chain count BEHIND the local nonce (a hole) is accepted"),
    ("N01", RUN, "                if onchain > self._nonce:\n                    reason = ", "                if False:\n                    reason = ", "nonce: a count ABOVE the local nonce (a foreign tx) is retried instead of halting at once"),
    ("N02", RUN, "NONCE_CHECK_WINDOW_S = 3.0\n", "NONCE_CHECK_WINDOW_S = 0.0\n", "nonce: no retry window (a node that is behind halts at once)"),
    ("N03", RUN, "NONCE_CHECK_WINDOW_S = 3.0\n", "NONCE_CHECK_WINDOW_S = 30.0\n", "nonce: the retry window is 30 s instead of 3 s"),
    ("N04", RUN, "NONCE_CHECK_POLL_S = 0.3\n", "NONCE_CHECK_POLL_S = 1.0\n", "nonce: re-read every 1 s instead of 300 ms"),
    ("N05", RUN, "            if left <= 0:\n                reason = last\n                break", "            if left <= 0:\n                self.m.nonce_checks_ok += 1\n                return",
     "nonce: when the window is used up and the chain is still behind / failing the check PASSES (fail-open at timeout)"),
    ("N06", RUN, "            self.m.nonce_check_retries += 1\n", "", "nonce: retries are not counted"),
    ("N07", RUN, "                if onchain > self._nonce:\n                    reason = ", "                if onchain != self._nonce:\n                    reason = ", "nonce: a node that is BEHIND halts at once (no retry window for it)"),
    ("N08", RUN, '                last = f"nonce_check_failed: {type(exc).__name__} (still failing after {NONCE_CHECK_WINDOW_S:g} s)"\n',
     '                reason = "nonce_check_failed"\n                break\n', "nonce: a failing read halts at once (no retry window for it)"),
    ("C01", RUN, "                if len(self._attempts) >= self.max_per_hour:", "                if False:", "balance cap: no limit"),
    ("C02", RUN, "                if len(self._attempts) >= self.max_per_hour:", "                if len(self._attempts) > self.max_per_hour:", "balance cap: off by one (max + 1 reads per hour)"),
    ("C03", RUN, "                self._attempts.append(now)\n            try:\n                bal = ls._hex_int(self.reader.call(\"eth_getBalance\", [self.address, \"latest\"]))\n",
     "            try:\n                bal = ls._hex_int(self.reader.call(\"eth_getBalance\", [self.address, \"latest\"]))\n                self._attempts.append(now)\n", "balance cap: failed reads do not count"),
    ("C04", RUN, "                while self._attempts and now - self._attempts[0] >= BALANCE_CAP_WINDOW_S:", "                while False:", "balance cap: the window never rolls (a lifetime cap)"),
    ("C05", RUN, "                while self._attempts and now - self._attempts[0] >= BALANCE_CAP_WINDOW_S:", "                while self._attempts and now - self._attempts[0] > BALANCE_CAP_WINDOW_S:", "balance cap: the window edge is off by one tick"),
    ("C06", RUN, "balance_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)", "balance_transport = ls.HttpTransport(ls.SEQUENCER_URL, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)",
     "balance cache: reads a host that is not the public read RPC"),
    ("C07", RUN, "max_per_hour=cfg.balance_refresh_max_per_hour, clock=self.clock)\n\n    def _provider_head", "max_per_hour=BALANCE_REFRESH_MAX_PER_HOUR, clock=self.clock)\n\n    def _provider_head", "balance cap: the configured value is ignored"),
    ("C08", ENG, "balance_refresh_max_per_hour=args.balance_refresh_max_per_hour)", "balance_refresh_max_per_hour=720)", "engine: --balance-refresh-max-per-hour is ignored"),
    ("C09", RUN, "    if type(cfg.balance_refresh_max_per_hour) is not int or cfg.balance_refresh_max_per_hour < 1:", "    if False:", "balance cap: 0 / negative values are accepted"),
    ("C10", RUN, "BALANCE_REFRESH_MAX_PER_HOUR = 720\n", "BALANCE_REFRESH_MAX_PER_HOUR = 7200\n", "balance cap: the default is 7200 instead of 720"),
    ("S01", ENG, "            if r.stopped and not self._stop.is_set():  # (an engine shutdown is already under way: never a second signal)\n                self._request_session_stop()",
     "            if False:  # (an engine shutdown is already under way: never a second signal)\n                self._request_session_stop()", "a runner that stopped by itself does not end the process"),
    ("S02", ENG, "            if r.stopped and not self._stop.is_set():  # (an engine shutdown is already under way: never a second signal)\n                self._request_session_stop()",
     "            if r.stopped:  # (an engine shutdown is already under way: never a second signal)\n                self._request_session_stop()", "a SECOND SIGTERM is sent while the engine shutdown is already under way (the shadow would exit non-gracefully)"),
    ("S03", ENG, "        if self._loop is None or self.session_stop_requests:", "        if self.session_stop_requests:", "SIGTERM is sent without a running shadow session"),
    ("S04", ENG, "        if not callable(h):  # SIG_DFL / SIG_IGN / None: not the shadow's handler", "        if False:  # SIG_DFL / SIG_IGN / None: not the shadow's handler", "SIGTERM is sent although the shadow's handler is not installed (default action: kills the process)"),
    ("S05", ENG, "        if self._loop is None or self.session_stop_requests:", "        if self._loop is None:", "the session stop is requested more than once"),
    ("S06", ENG, "                    r.exit_code = EXIT_FAULT  # a Governor stop is never a clean exit", "                    pass  # a Governor stop is never a clean exit", "a Governor stop exits with 0"),
    ("S07", ENG, "    def on_started(self, pipeline: Any, loop: Any) -> None:\n        self._pipeline = pipeline\n        self._loop = loop\n", "    def on_started(self, pipeline: Any, loop: Any) -> None:\n        self._pipeline = pipeline\n",
     "the engine never learns that a shadow session is running (no session stop is ever requested)"),
    # ---- observability / loop guards / exit code ----
    ("E55", ENG, '{"n": 0, "status": "DEGENERATE", "reason": "n=0",', '{"n": 0, "status": "OK", "reason": "n=0",', "timing: an empty distribution is not flagged DEGENERATE"),
    ("E56", ENG, "    elif n < MIN_N:\n", "    elif n < 0:\n", "timing: a distribution with n < 20 is not flagged DEGENERATE"),
    ("E57", ENG, 'rd(_pct(values, 99)) if n >= MIN_N_P99 else None', 'rd(_pct(values, 99)) if n >= 1 else None', "timing: a p99 is reported from a handful of samples"),
    ("E58", ENG, 'self._seg["dequeued_to_send_raw"].append((t_send - t_deq) / 1e6)', 'self._seg["dequeued_to_send_raw"].append((t_deq - t_send) / 1e6)', "timing: dequeued -> send_raw is measured backwards"),
    ("E59", RUN, "        elif kill_file_present(self.cfg.kill_file):\n            self.request_stop(\"kill_file_present\")\n        return self._stop", "        elif False:\n            self.request_stop(\"kill_file_present\")\n        return self._stop",
     "the executor's idle loop ignores the kill file"),
    ("E60", RUN, "self.clock.monotonic() - self._started_mono >= self.cfg.max_runtime_s:\n            self.request_stop(\"max_runtime_reached\")\n        elif", "self.clock.monotonic() - self._started_mono >= self.cfg.max_runtime_s * 1000:\n            self.request_stop(\"max_runtime_reached\")\n        elif",
     "the executor's loop ignores --max-runtime-s"),
    ("E61", ENG, "    if code == EXIT_OK and r.exit_code != EXIT_OK:\n        code = r.exit_code", "    if False:\n        code = r.exit_code", "a runner fault does not change the process exit code"),
    ("E62", RUN, "    def close(self) -> None:\n        self._stop.set()\n        t = self._thread", "    def close(self) -> None:\n        t = self._thread", "balance cache: close() does not stop the background poller"),
    ("E63", ENG, '"version": ENGINE_VERSION, "live_fast_path": True,', '"version": ENGINE_VERSION, "live_fast_path": False,', "the engine summary does not record that the fast path is forced on"),
    # ---- the review's mutants (X..), translated ----
    ("X01", RUN, "        if not inf:\n            return False\n        self.unresolved.append({\"order_id\": oid, \"tx_hash\": inf.get(\"tx_hash\"), \"state\": \"in_flight_at_halt\"})",
     "        if True:\n            return False\n        self.unresolved.append({\"order_id\": oid, \"tx_hash\": inf.get(\"tx_hash\"), \"state\": \"in_flight_at_halt\"})",
     "review X01: an ambiguous send is treated as 'not sent' (reservation released, not listed as unresolved)"),
    ("X04", RUN, "        if self.submitter is not None and self.submitter.in_flight is not None:\n            self._journal(oid, \"in_flight_unresolved\")", "        if False:\n            self._journal(oid, \"in_flight_unresolved\")",
     "review X04: the runner's in-flight check ignores the submitter's persisted in_flight"),
    ("X06", RUN, "        if gate.cls != OK_PROFIT:\n            m.skipped_dead_at_latest += 1\n            self._journal(oid, \"skipped_dead_at_latest\", cls=gate.cls, reason=gate.reason[:160], head=send_head, fast_path=True)",
     "        if gate.cls not in (OK_PROFIT, RPC_ERROR):\n            m.skipped_dead_at_latest += 1\n            self._journal(oid, \"skipped_dead_at_latest\", cls=gate.cls, reason=gate.reason[:160], head=send_head, fast_path=True)",
     "review X06: the final gate counts an eth_call transport / RPC error as OK"),
    ("X07", RUN, "        self.unresolved.append({\"order_id\": oid, \"tx_hash\": tx_hash, \"state\": \"submitted\"})\n        self._journal(oid, \"unresolved\", tx_hash=tx_hash)",
     "        self.unresolved.append({\"order_id\": oid, \"tx_hash\": tx_hash, \"state\": \"submitted\"})\n        self.submitter._sub.in_flight = None\n        self._journal(oid, \"unresolved\", tx_hash=tx_hash)",
     "review X07: an unresolved receipt frees the in-flight slot (the engine would keep sending)"),
    ("X40", ENG, "            self._cur = None\n            self._record(timing, t_deq, cur[\"t_send_raw\"])", "            self._cur = None\n            self.runner._nonce = (self.runner._nonce or 0) + 1\n            self._record(timing, t_deq, cur[\"t_send_raw\"])",
     "review X40: every processed order bumps the local nonce (nonce + 1 for orders that were never sent)"),
    ("X12", RUN, "(0 < cfg.conditional_ttl_s <= ls.DEFAULT_MAX_CONDITIONAL_HORIZON_S)", "(0 < cfg.conditional_ttl_s)", "review X12: the conditional ttl range is not enforced"),
    ("X13", RUN, "        if cfg.mode == \"live\" and cfg.first_run:\n            self._check_first_run_marker(executor)", "        if False:\n            self._check_first_run_marker(executor)", "review X13: the first-run marker check is skipped"),
    ("X14", RUN, "        if decision.stop:\n            self._event(\"governor_stop\"", "        if False:\n            self._event(\"governor_stop\"", "review X14: a Governor stop decision does not stop the engine"),
    ("X15", PIPE, "                try:\n                    self.on_order(order, timing)\n                except Exception:\n                    self.stats.on_order_errors += 1", "                try:\n                    self.on_order(order, timing)\n                except ZeroDivisionError:\n                    self.stats.on_order_errors += 1",
     "review X15 (shadow): an exception of on_order bubbles into the pipeline"),
    ("X16", RUN, "        if out.kind == adapter.CONDITIONAL_REJECTED:\n            # free rejection: not sent, nonce unchanged, does not use up --max-orders (m.sent is untouched)\n",
     "        if out.kind == adapter.CONDITIONAL_REJECTED:\n            self._nonce = nonce + 1\n            # free rejection: not sent, nonce unchanged, does not use up --max-orders (m.sent is untouched)\n",
     "review X16: a free conditional rejection consumes a nonce"),
    ("X20", RUN, "                self.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block)", "                pass",
     "review X20: no ledger / Governor pre-reservation before the broadcast"),
    ("X21", RUN, "        gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)\n        if gate.head_unavailable:\n            self._skip_gate_head_unavailable(oid, gate, \"latest_gate\")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record",
     "        gate = self._simulate(pr.sim_calldata or pr.calldata, \"latest\", estimate=False)\n        if gate.head_unavailable:\n            self._skip_gate_head_unavailable(oid, gate, \"latest_gate\")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record",
     "review X21: the final gate is not pinned to the highest head seen"),
    ("V201", RUN, "        gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)\n        if gate.head_unavailable:\n            self._skip_gate_head_unavailable(oid, gate, \"latest_gate\")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record",
     "        gate = self._simulate(pr.calldata, hex(self._max_head), estimate=False)\n        if gate.head_unavailable:\n            self._skip_gate_head_unavailable(oid, gate, \"latest_gate\")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record",
     "v2: the engine's final gate (fast tail) simulates the GUARDED calldata instead of the un-guarded sim_calldata"),
    ("V202", RUN, "                sim_calldata=sim_cd,\n", "                sim_calldata=None,\n", "v2: the submit call drops sim_calldata"),
    ("X22", RUN, "            self.m.header_not_found_retries += 1\n            self.clock.sleep(self.cfg.head_poll_ms / 1000.0)\n            return fn()", "            self.m.header_not_found_retries += 1\n            raise",
     "review X22: no retry of a gate call on header-not-found"),
    ("X23", RUN, "                min_profit_floor=pr.min_profit_raw,  # gas + tax + target-net floor", "                min_profit_floor=None,  # gas + tax + target-net floor", "review X23b: submit() drops min_profit_floor"),
    ("X24", RUN, "pr.calldata, order_id=oid, nonce=nonce, gas_limit=gas_limit, max_fee_per_gas=max_fee,", "pr.calldata, order_id=oid, nonce=nonce, gas_limit=gas_limit, max_fee_per_gas=max_fee * 2,",
     "review X24: signed maxFee = 2x what the Governor evaluated"),
    ("X25", SIG, "            raise SignRefused(\"legA pool is not whitelisted\")", "            pass", "review X25: the signer's pool whitelist is not applied to leg A"),
    ("X32", RUN, "            self._check(\"eoa_balance_above_floor\", bal > floor if floor > 0 else True,", "            self._check(\"eoa_balance_above_floor\", True,", "review X32: the startup EOA floor check is removed"),
    ("X36", RUN, "        if age_ms > cfg.max_order_age_ms:", "        if age_ms > cfg.max_order_age_ms * 1000:", "review X36: the stale-order threshold is 1000x too lax"),
    ("X37", RUN, "        if kill_file_present(cfg.kill_file):\n            self._journal(oid, \"kill_file\")", "        if False:\n            self._journal(oid, \"kill_file\")", "review X37: the per-order kill-file check is removed"),
    # ---- stale dequeue drop (r20/stale-dequeue) ----
    ("SD01", ENG, "                if lag_blocks > self.max_dequeue_quote_lag_blocks:",
     "                if lag_blocks >= self.max_dequeue_quote_lag_blocks:",
     "dequeue stale drop: comparison > mutated to >= (boundary block dropped)"),
    ("SD02", ENG, "                lag_blocks = head - quote_block",
     "                lag_blocks = quote_block - head",
     "dequeue stale drop: lag direction inverted (quote_block - head)"),
    ("SD03", ENG, "                if not head_is_valid or quote_block is None or head - quote_block <= -2:",
     "                if False:",
     "dequeue stale drop: head_unknown / stale block clock allowed through"),
    ("SD04", ENG, "                    r._journal(cur[\"oid\"], \"dropped_stale_at_dequeue\", quote_block=quote_block, head=head, lag_blocks=lag_blocks, queued_ms=queued_ms)\n                    return",
     "                    r._journal(cur[\"oid\"], \"dropped_stale_at_dequeue\", quote_block=quote_block, head=head, lag_blocks=lag_blocks, queued_ms=queued_ms)\n                    pass",
     "dequeue stale drop: process_order still called after stale drop"),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS], cwd=work,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutengine_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutengine_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=8)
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
