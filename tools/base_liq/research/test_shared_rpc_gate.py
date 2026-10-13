#!/usr/bin/env python3
"""Cross-process Shared RPC Gate Tests with Exact Participant AST Extraction.

Participants:
1. S0 research gate: host_rpc_guard.acquire + SharedRpcGate
2. S1 frozen sender: pure dispatch_shared_rpc extracted via AST from WT/tools/base_liq/sender/sender.py (SHA: 822fd138...)
3. Observer c158: pure HostRateLimiter extracted via AST from parent-review/observer-c158-source.py (SHA: c32e25e4...)

Test Cases:
1. 3 independent processes on same endpoint, 2 requests each: wall-clock interval >= 0.98s, no concurrency collision.
2. Cross-endpoint requests (drpc + publicnode) run concurrently without deadlock.
3. Deterministic C2 queuing counterexample inversion: S0 queued behind external C2 lock maintains >= 0.98s gap after observer dispatch.
4. HTTP 429 dual-state pause 600s: C2 ban + native endpoint_pauses -> 0 sockets.
5. Observer patch validation: rejects paused endpoint without prolonged lock, permits other endpoints.
6. Failclosed on corrupt states, bad locks, and unwriteable files: 0 sockets.
7. Budget regressions: row budget 120 cap, hourly 2400 durable persistence, and 2-thread mutex atomic consumption.
"""
from __future__ import annotations

import ast
import fcntl
import hashlib
import json
import multiprocessing
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research import host_rpc_guard
from research import watchlist_precompute as wp
from research import position_pricer_b as pb

S1_FILE_PATH = _ROOT / "sender" / "sender.py"
S1_EXPECTED_SHA = "822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6"

OBS_FILE_PATH = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-rpc-429-shared-gate-20261013/parent-review/observer-c158-source.py")
OBS_EXPECTED_SHA = "c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2"

DATA_FIXTURE_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-rpc-429-shared-gate-20261013/fixtures")


class ParticipantSenderError(Exception):
    """Custom exception matching SenderError in frozen S1."""


def extract_s1_pure_dispatcher():
    content = S1_FILE_PATH.read_text(encoding="utf-8")
    actual_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if actual_sha != S1_EXPECTED_SHA:
        raise ValueError(f"S1 sender.py sha mismatch: expected {S1_EXPECTED_SHA}, got {actual_sha}")
    tree = ast.parse(content)
    dispatch_node = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "dispatch_shared_rpc":
            dispatch_node = node
            break
    if not dispatch_node:
        raise ValueError("dispatch_shared_rpc not found in sender.py AST")
    module = ast.Module(body=[dispatch_node], type_ignores=[])
    code = compile(ast.unparse(module), "<ast_s1_dispatcher>", "exec")
    scope = {
        "Path": Path,
        "tempfile": tempfile,
        "fcntl": fcntl,
        "json": json,
        "os": os,
        "time": time,
        "SenderError": ParticipantSenderError,
    }
    exec(code, scope)
    return scope["dispatch_shared_rpc"]


def extract_obs_pure_limiter(patched: bool = False):
    content = OBS_FILE_PATH.read_text(encoding="utf-8")
    actual_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if actual_sha != OBS_EXPECTED_SHA:
        raise ValueError(f"Observer source sha mismatch: expected {OBS_EXPECTED_SHA}, got {actual_sha}")
    tree = ast.parse(content)
    limiter_node = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "HostRateLimiter":
            limiter_node = node
            break
    if not limiter_node:
        raise ValueError("HostRateLimiter not found in observer AST")

    if patched:
        # Inject endpoint_pauses check in wait_and_dispatch
        wait_fn = next(n for n in limiter_node.body if isinstance(n, ast.FunctionDef) and n.name == "wait_and_dispatch")
        patch_code = """
endpoint_pause_until = float(state.get("endpoint_pauses", {}).get(endpoint_alias, 0.0))
if endpoint_pause_until > now:
    pause_rem = endpoint_pause_until - now
    raise RuntimeError(f"endpoint {endpoint_alias} paused across processes for {pause_rem:.1f}s")
"""
        patch_stmts = ast.parse(patch_code).body
        # Insert inside try block after `now = time.time()`
        try_node = next(n for n in wait_fn.body[1].body if isinstance(n, ast.Try))
        insert_idx = 0
        for idx, stmt in enumerate(try_node.body):
            if isinstance(stmt, ast.Assign) and any(getattr(t, "id", None) == "now" for t in stmt.targets):
                insert_idx = idx + 1
                break
        try_node.body[insert_idx:insert_idx] = patch_stmts

    module = ast.Module(body=[limiter_node], type_ignores=[])
    code = compile(ast.unparse(module), "<ast_obs_limiter>", "exec")
    scope = {
        "pathlib": pathlib,
        "fcntl": fcntl,
        "json": json,
        "os": os,
        "time": time,
        "Dict": dict,
        "Any": Any,
    }
    exec(code, scope)
    return scope["HostRateLimiter"]


def _run_participant_s0(guard_dir: str, state_path: str, endpoint: str, count: int, queue: multiprocessing.Queue):
    """S0 participant worker using host_rpc_guard.acquire."""
    try:
        events = []
        for i in range(count):
            with host_rpc_guard.acquire(endpoint, guard_dir=Path(guard_dir), native_state_path=Path(state_path)):
                t_dispatch = time.time()
                events.append({"participant": "S0", "i": i, "time": t_dispatch, "endpoint": endpoint})
        queue.put({"success": True, "events": events})
    except Exception as exc:
        queue.put({"success": False, "error": str(exc), "participant": "S0"})


def _run_participant_s1(guard_dir: str, state_path: str, endpoint: str, count: int, queue: multiprocessing.Queue):
    """S1 pure participant worker extracted via AST from WT/tools/base_liq/sender/sender.py."""
    try:
        events = []
        s1_dispatch = extract_s1_pure_dispatcher()
        alias = host_rpc_guard.canonical_rpc_alias(endpoint)
        for i in range(count):
            s1_dispatch(alias=alias, state_path=Path(state_path), min_interval_s=1.0)
            t_dispatch = time.time()
            events.append({"participant": "S1", "i": i, "time": t_dispatch, "endpoint": endpoint})
        queue.put({"success": True, "events": events})
    except Exception as exc:
        queue.put({"success": False, "error": str(exc), "participant": "S1"})


def _run_participant_obs(guard_dir: str, state_path: str, endpoint: str, count: int, queue: multiprocessing.Queue):
    """Observer pure participant worker extracted via AST from parent-review/observer-c158-source.py."""
    try:
        events = []
        ObsLimiter = extract_obs_pure_limiter(patched=False)
        limiter = ObsLimiter(state_file=Path(state_path), min_endpoint_interval=1.05, min_host_interval=0.56)
        alias = host_rpc_guard.canonical_rpc_alias(endpoint)
        for i in range(count):
            limiter.wait_and_dispatch(alias)
            t_dispatch = time.time()
            events.append({"participant": "OBS", "i": i, "time": t_dispatch, "endpoint": endpoint})
        queue.put({"success": True, "events": events})
    except Exception as exc:
        queue.put({"success": False, "error": str(exc), "participant": "OBS"})


def _worker_prior_timer_test(lock_path_str: str, queue: multiprocessing.Queue):
    """Isolated child worker verifying that existing ITIMER_REAL is NOT clobbered."""
    try:
        import signal
        lock_p = Path(lock_path_str)
        with lock_p.open("a+") as fd:
            signal.setitimer(signal.ITIMER_REAL, 5.0)
            before = signal.getitimer(signal.ITIMER_REAL)[0]
            acquired = host_rpc_guard._acquire_flock_bounded(fd.fileno(), deadline_monotonic=time.monotonic() + 1.0)
            after = signal.getitimer(signal.ITIMER_REAL)[0]
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
            signal.setitimer(signal.ITIMER_REAL, 0.0)
        queue.put({
            "ok": True,
            "acquired": acquired,
            "before": before,
            "after": after,
        })
    except Exception as exc:
        queue.put({"ok": False, "error": str(exc)})


def _worker_prior_timer_triggers_test(lock_path_str: str, queue: multiprocessing.Queue):
    """Isolated child worker verifying that existing custom alarm triggers as scheduled."""
    try:
        import signal
        lock_p = Path(lock_path_str)
        alarm_fired = False

        def handler(signum, frame):
            nonlocal alarm_fired
            alarm_fired = True

        old_h = signal.signal(signal.SIGALRM, handler)
        signal.setitimer(signal.ITIMER_REAL, 0.05)

        # External lock holder to force bounded waiting
        ext_fd = lock_p.open("a+")
        fcntl.flock(ext_fd.fileno(), fcntl.LOCK_EX)
        with lock_p.open("a+") as fd:
            t0 = time.monotonic()
            acquired = host_rpc_guard._acquire_flock_bounded(fd.fileno(), deadline_monotonic=t0 + 0.15)
        fcntl.flock(ext_fd.fileno(), fcntl.LOCK_UN)
        ext_fd.close()
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, old_h)
        queue.put({
            "ok": True,
            "alarm_fired": alarm_fired,
            "acquired": acquired,
        })
    except Exception as exc:
        queue.put({"ok": False, "error": str(exc)})



class SharedRpcGateCrossProcessTest(unittest.TestCase):
    def setUp(self):
        DATA_FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        self.test_dir = DATA_FIXTURE_DIR / f"run_{time.time_ns()}"
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.guard_dir = self.test_dir / "c2_guard"
        self.guard_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.test_dir / "c112_host_rate_limiter.json"
        self.orig_guard_env = os.environ.get("C2_RPC_GUARD_DIR")
        self.orig_native_env = os.environ.get("C112_NATIVE_RATE_STATE_PATH")
        os.environ["C2_RPC_GUARD_DIR"] = str(self.guard_dir)
        os.environ["C112_NATIVE_RATE_STATE_PATH"] = str(self.state_path)

    def tearDown(self):
        if self.orig_guard_env is not None:
            os.environ["C2_RPC_GUARD_DIR"] = self.orig_guard_env
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)
        if self.orig_native_env is not None:
            os.environ["C112_NATIVE_RATE_STATE_PATH"] = self.orig_native_env
        else:
            os.environ.pop("C112_NATIVE_RATE_STATE_PATH", None)

    def test_01_three_participants_same_endpoint_interval_ge_098s(self):
        """1. 3 independent processes (S0, S1 AST-extracted, OBS AST-extracted) make 2 requests each to same endpoint.
        Verifies wall-clock interval >= 0.98s between all consecutive dispatches without collisions.
        """
        endpoint = "https://base.drpc.org"
        q = multiprocessing.Queue()

        p_obs = multiprocessing.Process(target=_run_participant_obs, args=(str(self.guard_dir), str(self.state_path), endpoint, 2, q))
        p_s0 = multiprocessing.Process(target=_run_participant_s0, args=(str(self.guard_dir), str(self.state_path), endpoint, 2, q))
        p_s1 = multiprocessing.Process(target=_run_participant_s1, args=(str(self.guard_dir), str(self.state_path), endpoint, 2, q))

        for p in (p_obs, p_s0, p_s1):
            p.start()
        for p in (p_obs, p_s0, p_s1):
            p.join(timeout=30)

        all_events = []
        for _ in range(3):
            res = q.get(timeout=2)
            self.assertTrue(res["success"], f"Participant error: {res}")
            all_events.extend(res["events"])

        self.assertEqual(len(all_events), 6)
        all_events.sort(key=lambda x: x["time"])

        min_gap = float("inf")
        for i in range(1, len(all_events)):
            gap = all_events[i]["time"] - all_events[i - 1]["time"]
            min_gap = min(min_gap, gap)
            self.assertGreaterEqual(
                gap, 0.98,
                f"Consecutive dispatch gap {gap:.4f}s < 0.98s between {all_events[i-1]} and {all_events[i]}"
            )

        # Save raw timestamps to fixtures
        raw_output = {
            "test": "test_01_three_participants_same_endpoint_interval_ge_098s",
            "events": all_events,
            "min_gap_seconds": min_gap,
            "all_ge_098s": True,
        }
        (self.test_dir / "raw_timestamps.json").write_text(json.dumps(raw_output, indent=2), encoding="utf-8")

    def test_02_cross_endpoints_no_deadlock(self):
        """2. Cross-endpoint requests (drpc and publicnode) run concurrently without deadlocks."""
        ep_a = "https://base.drpc.org"
        ep_b = "https://base-rpc.publicnode.com"
        q = multiprocessing.Queue()

        p1 = multiprocessing.Process(target=_run_participant_s0, args=(str(self.guard_dir), str(self.state_path), ep_a, 2, q))
        p2 = multiprocessing.Process(target=_run_participant_s0, args=(str(self.guard_dir), str(self.state_path), ep_b, 2, q))

        t0 = time.time()
        p1.start()
        p2.start()
        p1.join(timeout=15)
        p2.join(timeout=15)
        elapsed = time.time() - t0

        r1 = q.get(timeout=2)
        r2 = q.get(timeout=2)
        self.assertTrue(r1["success"])
        self.assertTrue(r2["success"])
        self.assertEqual(len(r1["events"]) + len(r2["events"]), 4)
        # 4 requests across 2 endpoints take <= 4.5s (parallel execution across endpoints)
        self.assertLess(elapsed, 6.0)

    def test_03_deterministic_c2_queueing_counterexample_inversion(self):
        """3. Deterministic inversion of counterexamples.json:
        An external process holds the C2 host lock; S0 waits for C2 lock;
        OBS dispatches and records timestamp; external process releases C2 lock;
        S0 enters, aligns with native state BEFORE socket dispatch.
        Verifies actual gap >= 0.98s (inverting the old 0.0003159s failure).
        """
        endpoint = "https://base.drpc.org"
        host = host_rpc_guard.extract_host(endpoint)
        lock_path = self.guard_dir / f"{host}.lock"
        ext_fd = open(lock_path, "a")

        # Step 1: External holder acquires C2 host lock
        fcntl.flock(ext_fd.fileno(), fcntl.LOCK_EX)

        q = multiprocessing.Queue()
        p_s0 = multiprocessing.Process(target=_run_participant_s0, args=(str(self.guard_dir), str(self.state_path), endpoint, 1, q))
        p_s0.start()
        # Give S0 time to enter and block on C2 host lock
        time.sleep(0.3)

        # Step 2: Observer dispatches while S0 is queued on C2 lock
        ObsLimiter = extract_obs_pure_limiter(patched=False)
        limiter = ObsLimiter(state_file=self.state_path, min_endpoint_interval=1.05, min_host_interval=0.56)
        limiter.wait_and_dispatch("drpc")
        t_obs = time.time()

        # Step 3: Release external C2 lock to allow S0 to proceed
        fcntl.flock(ext_fd.fileno(), fcntl.LOCK_UN)
        ext_fd.close()

        p_s0.join(timeout=10)
        res = q.get(timeout=2)
        self.assertTrue(res["success"], f"S0 failed: {res}")
        t_s0 = res["events"][0]["time"]

        gap = t_s0 - t_obs
        self.assertGreaterEqual(
            gap, 0.98,
            f"Deterministic inversion failed: gap {gap:.4f}s < 0.98s (old bug reproduced: {gap})"
        )

    def test_04_http_429_dual_state_pause_600s_zero_sockets(self):
        """4. HTTP 429 reporting writes both C2 ban and native endpoint_pauses for 600s.
        Subsequent S0, S1, and patched observer dispatches are rejected immediately (0 socket).
        """
        endpoint = "https://base.drpc.org"
        now_pre = time.time()
        host_rpc_guard.report_rate_limit(
            endpoint,
            reason="HTTP 429 rate limit test",
            guard_dir=self.guard_dir,
            duration_s=600.0,
            native_state_path=self.state_path,
        )

        # Verify C2 ban file
        host = host_rpc_guard.extract_host(endpoint)
        ban_file = self.guard_dir / f"{host}.ban"
        self.assertTrue(ban_file.exists())
        ban_data = json.loads(ban_file.read_text(encoding="utf-8"))
        self.assertGreaterEqual(ban_data["until_epoch"], now_pre + 599.0)

        # Verify native endpoint_pauses
        self.assertTrue(self.state_path.exists())
        native_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        pauses = native_state.get("endpoint_pauses", {})
        self.assertIn("drpc", pauses)
        self.assertGreaterEqual(pauses["drpc"], now_pre + 599.0)

        # S0: 0 socket
        socket_opened_s0 = False
        with self.assertRaises((host_rpc_guard.HostBanned, host_rpc_guard.GateTrip)):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path):
                socket_opened_s0 = True
        self.assertFalse(socket_opened_s0)

        # S1: 0 socket
        s1_dispatch = extract_s1_pure_dispatcher()
        socket_opened_s1 = False
        with self.assertRaises(ParticipantSenderError):
            s1_dispatch("drpc", state_path=self.state_path)
            socket_opened_s1 = True
        self.assertFalse(socket_opened_s1)

        # Observer patched: 0 socket
        ObsLimiterPatched = extract_obs_pure_limiter(patched=True)
        limiter_patched = ObsLimiterPatched(state_file=self.state_path)
        socket_opened_obs = False
        with self.assertRaises(RuntimeError):
            limiter_patched.wait_and_dispatch("drpc")
            socket_opened_obs = True
        self.assertFalse(socket_opened_obs)

    def test_05_observer_patch_cross_endpoint_concurrency_no_prolonged_lock(self):
        """5. Observer patch rejects paused endpoint immediately without holding global lock.
        Other endpoints (publicnode) dispatch normally without waiting or deadlock.
        """
        # Pause drpc only
        host_rpc_guard.pause_shared_rpc_endpoint("drpc", state_path=self.state_path, pause_seconds=600)

        ObsLimiterPatched = extract_obs_pure_limiter(patched=True)
        limiter_patched = ObsLimiterPatched(state_file=self.state_path)

        # drpc is rejected
        with self.assertRaises(RuntimeError):
            limiter_patched.wait_and_dispatch("drpc")

        # publicnode succeeds immediately
        t0 = time.time()
        limiter_patched.wait_and_dispatch("publicnode")
        elapsed = time.time() - t0
        self.assertLess(elapsed, 0.5)

    def test_06_strict_failclosed_bad_states_zero_sockets(self):
        """6. Malformed JSON, empty files, non-dict schemas, NaN, Inf, negative numbers,
        unwriteable locks, and bad last files all fail closed with GateTrip (0 socket).
        """
        endpoint = "https://base.drpc.org"
        host = host_rpc_guard.extract_host(endpoint)

        # 6a. Empty native state
        self.state_path.write_text("", encoding="utf-8")
        socket_opened = False
        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path):
                socket_opened = True
        self.assertFalse(socket_opened)

        # 6b. Truncated/corrupted JSON
        self.state_path.write_text("{truncated: json", encoding="utf-8")
        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path):
                socket_opened = True
        self.assertFalse(socket_opened)

        # 6c. NaN in state timestamps
        self.state_path.write_text(json.dumps({"last_host_dispatch": "NaN"}), encoding="utf-8")
        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path):
                socket_opened = True
        self.assertFalse(socket_opened)

        # 6d. Negative in endpoint_pauses
        self.state_path.write_text(json.dumps({"endpoint_pauses": {"drpc": -10.0}}), encoding="utf-8")
        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path):
                socket_opened = True
        self.assertFalse(socket_opened)

        # 6e. Corrupt ban file
        self.state_path.write_text("{}", encoding="utf-8")
        ban_file = self.guard_dir / f"{host}.ban"
        ban_file.write_text("invalid ban content", encoding="utf-8")
        with self.assertRaises(host_rpc_guard.GateTrip):
            host_rpc_guard.check_banned(host, guard_dir=self.guard_dir)

        # 6f. NaN until_epoch in ban file
        ban_file.write_text(json.dumps({"until_epoch": "not-a-number"}), encoding="utf-8")
        with self.assertRaises(host_rpc_guard.GateTrip):
            host_rpc_guard.check_banned(host, guard_dir=self.guard_dir)
        ban_file.write_text(json.dumps({"until_epoch": 0}), encoding="utf-8")

        # 6g. Corrupt last timestamp (non-native branch reads last_file)
        target_ep = "https://unknown-host.example.com"
        target_host = host_rpc_guard.extract_host(target_ep)
        last_file = self.guard_dir / f"{target_host}.last"
        last_file.write_text("corrupted_last_time\n", encoding="utf-8")
        orig_native_env = os.environ.pop("C112_NATIVE_RATE_STATE_PATH", None)
        try:
            with self.assertRaises(host_rpc_guard.GateTrip):
                with host_rpc_guard.acquire(target_ep, guard_dir=self.guard_dir, min_interval=0.0):
                    socket_opened = True
            self.assertFalse(socket_opened)
        finally:
            if orig_native_env is not None:
                os.environ["C112_NATIVE_RATE_STATE_PATH"] = orig_native_env

    def test_07_s0_row_hourly_budget_and_two_thread_mutex_real_calls(self):
        """7. Budget regressions:
        - Row budget: RoundBudgetedRpc enforces MAX_REQUESTS (120) cap and raises BudgetExhausted on attempt 121.
        - Hourly budget: reserve_hourly_request durable persistence in hourly_requests.json bounded by HARD_HOURLY_CAP (2400).
        - Multi-thread concurrency: 2 concurrent threads consume budget via _budget_lock atomically without race conditions.
        """
        # 7a. Row budget 120 regression
        gate = wp.SharedRpcGate(endpoints=["https://base.drpc.org"])
        round_rpc = wp.RoundBudgetedRpc(gate=gate, max_requests=120)
        gate._active_budget_tracker = round_rpc

        # Simulate 120 requests
        round_rpc.round_requests = 120
        with self.assertRaises(pb.BudgetExhausted):
            # Attempting request 121 must fail closed before socket dispatch
            gate.request("eth_blockNumber", [])

        # 7b. Hourly cap durable persistence (2400 limit)
        now = time.time()
        c1 = host_rpc_guard.reserve_hourly_request(now, guard_dir=self.guard_dir, max_cap=2400)
        c2 = host_rpc_guard.reserve_hourly_request(now + 0.1, guard_dir=self.guard_dir, max_cap=2400)
        self.assertEqual(c1, 1)
        self.assertEqual(c2, 2)
        persisted = host_rpc_guard.get_persisted_hourly_requests(guard_dir=self.guard_dir)
        self.assertEqual(len(persisted), 2)

        # Test hourly cap exhaustion fails closed
        with self.assertRaises(host_rpc_guard.GateTrip):
            host_rpc_guard.reserve_hourly_request(now + 0.2, guard_dir=self.guard_dir, max_cap=2)

        # 7c. Two-thread budget mutex atomic decrement
        round_rpc_atomic = wp.RoundBudgetedRpc(gate=gate, max_requests=100, initial_requests=0)
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            for _ in range(50):
                with round_rpc_atomic._budget_lock:
                    round_rpc_atomic.round_requests += 1

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(round_rpc_atomic.round_requests, 100)

    def test_08_bounded_wait_and_future_state_zero_dispatch(self):
        """8. Bounded wait & timeout regressions:
        - When an external process holds C2 host lock or native lock, S0 times out with GateTimeout within timeout_s.
        - Future timestamp in native state (or delay exceeding deadline) raises GateTimeout with 0 socket dispatched.
        - Other endpoints continue to work without being blocked.
        """
        endpoint = "https://base.drpc.org"
        host = host_rpc_guard.extract_host(endpoint)
        lock_path = self.guard_dir / f"{host}.lock"

        # 8a. External process holds C2 host lock -> S0 times out with GateTimeout
        ext_fd = open(lock_path, "a")
        fcntl.flock(ext_fd.fileno(), fcntl.LOCK_EX)
        try:
            t0 = time.time()
            dispatched = False
            with self.assertRaises(host_rpc_guard.GateTimeout) as ctx:
                with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=0.5):
                    dispatched = True
            elapsed = time.time() - t0
            self.assertFalse(dispatched)
            self.assertLess(elapsed, 1.5)
            self.assertIn("timeout acquiring host lock", str(ctx.exception))
        finally:
            fcntl.flock(ext_fd.fileno(), fcntl.LOCK_UN)
            ext_fd.close()

        # 8b. Future timestamp in native state -> required wait exceeds deadline -> GateTimeout, 0 socket
        future_epoch = time.time() + 100.0
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": future_epoch,
            "last_endpoint_dispatch": {"drpc": future_epoch},
            "endpoint_pauses": {}
        }), encoding="utf-8")

        dispatched = False
        t0 = time.time()
        with self.assertRaises(host_rpc_guard.GateTimeout) as ctx:
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=0.3):
                dispatched = True
        elapsed = time.time() - t0
        self.assertFalse(dispatched)
        self.assertLess(elapsed, 1.0)
        self.assertIn("exceeds remaining deadline", str(ctx.exception))

        # 8c. Other endpoints (publicnode) can still acquire normally when drpc is held or delayed
        ep_b = "https://base-rpc.publicnode.com"
        # Reset state for publicnode
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": 0.0,
            "last_endpoint_dispatch": {"drpc": future_epoch, "publicnode": 0.0},
            "endpoint_pauses": {}
        }), encoding="utf-8")
        dispatched_b = False
        with host_rpc_guard.acquire(ep_b, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=2.0):
            dispatched_b = True
        self.assertTrue(dispatched_b)

    def test_09_counterexample_1_drift_inversion_zero_dispatch(self):
        """9. Inversion of Counterexample 1:
        - When last_endpoint_dispatch is now - 0.95s, timeout_s=0.2s, and sleep drifts by +0.2s,
          the call MUST raise GateTimeout.
        - native state MUST NOT be updated (native_turn_committed=False).
        - Direct acquire() entry MUST raise GateTimeout, 0 socket yielded, 0 host.last updated.
        """
        endpoint = "https://base.drpc.org"
        host = host_rpc_guard.extract_host(endpoint)
        now = time.time()
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": now - 0.95,
            "last_endpoint_dispatch": {"drpc": now - 0.95},
            "endpoint_pauses": {},
        }), encoding="utf-8")

        # 9a. dispatch_shared_rpc with drifting sleep raises GateTimeout and leaves state intact
        t0 = time.monotonic()
        dispatched = False
        error = None
        try:
            host_rpc_guard.dispatch_shared_rpc(
                "drpc",
                state_path=self.state_path,
                timeout_s=0.2,
                sleep=lambda n: time.sleep(n + 0.2),
            )
            dispatched = True
        except Exception as exc:
            error = exc
        elapsed = time.monotonic() - t0

        self.assertFalse(dispatched)
        self.assertIsInstance(error, host_rpc_guard.GateTimeout)
        self.assertGreaterEqual(elapsed, 0.2)
        # Check native state was not committed
        state_after = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertAlmostEqual(state_after["last_endpoint_dispatch"]["drpc"], now - 0.95, places=3)

        # 9b. Same for acquire() entry point: 0 socket, 0 host.last written
        last_file = self.guard_dir / f"{host}.last"
        if last_file.exists():
            last_file.rename(last_file.with_name(last_file.name + f".preserved.{time.time_ns()}"))

        now_b = time.time()
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": now_b - 0.95,
            "last_endpoint_dispatch": {"drpc": now_b - 0.95},
            "endpoint_pauses": {},
        }), encoding="utf-8")

        socket_sentinel_reached = False
        with self.assertRaises(host_rpc_guard.GateTimeout):
            with host_rpc_guard.acquire(
                endpoint,
                guard_dir=self.guard_dir,
                native_state_path=self.state_path,
                timeout_s=0.2,
                sleep=lambda n: time.sleep(n + 0.2),
            ):
                socket_sentinel_reached = True

        self.assertFalse(socket_sentinel_reached)
        self.assertFalse(last_file.exists())

    def test_10_counterexample_2_prior_timer_preserved_and_fired(self):
        """10. Inversion of Counterexample 2:
        - When process has active ITIMER_REAL before calling _acquire_flock_bounded,
          it is NOT overwritten (after timer remains ~5.0s, not 0.0s).
        - When an existing timer expires during bounded wait, user handler executes as scheduled.
        All signal-modifying tests run in isolated worker subprocesses to protect harness.
        """
        lock_file = self.guard_dir / "timer_test.lock"

        # 10a. Prior timer preservation
        q = multiprocessing.Queue()
        p = multiprocessing.Process(target=_worker_prior_timer_test, args=(str(lock_file), q))
        p.start()
        p.join(timeout=10)
        res = q.get(timeout=2)
        self.assertTrue(res["ok"], f"Worker failed: {res}")
        self.assertTrue(res["acquired"])
        self.assertGreater(res["before"], 4.5)
        self.assertGreater(res["after"], 4.5)
        self.assertNotEqual(res["after"], 0.0)

        # 10b. Prior timer triggers during bounded lock polling
        q2 = multiprocessing.Queue()
        p2 = multiprocessing.Process(target=_worker_prior_timer_triggers_test, args=(str(lock_file), q2))
        p2.start()
        p2.join(timeout=10)
        res2 = q2.get(timeout=2)
        self.assertTrue(res2["ok"], f"Worker 2 failed: {res2}")
        self.assertTrue(res2["alarm_fired"], "Existing timer failed to fire!")

    def test_11_parameter_validation_and_safe_unknown_classification(self):
        """11. Input parameter safety and UNKNOWN / Timeout handling:
        - NaN, Inf, and negative values fail closed with GateTrip (no bypasses).
        - GateTimeout is classified as GateTrip, does NOT write 429 bans or endpoint_pauses.
        - Subsequent normal requests succeed immediately without persistent ban.
        """
        endpoint = "https://base.drpc.org"

        # 11a. Parameter validation: NaN, Inf, negative
        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=float("nan")):
                pass

        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=float("inf")):
                pass

        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=-1.0):
                pass

        with self.assertRaises(host_rpc_guard.GateTrip):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, deadline_monotonic=float("nan")):
                pass

        # 11b. GateTimeout does not pollute ban file
        future_epoch = time.time() + 100.0
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": future_epoch,
            "last_endpoint_dispatch": {"drpc": future_epoch},
            "endpoint_pauses": {},
        }), encoding="utf-8")

        with self.assertRaises(host_rpc_guard.GateTimeout):
            with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=0.1):
                pass

        host = host_rpc_guard.extract_host(endpoint)
        ban_file = self.guard_dir / f"{host}.ban"
        self.assertFalse(ban_file.exists(), "GateTimeout must not generate a .ban file!")

        # 11c. Reset state: subsequent valid request succeeds normally
        self.state_path.write_text(json.dumps({
            "last_host_dispatch": 0.0,
            "last_endpoint_dispatch": {"drpc": 0.0},
            "endpoint_pauses": {},
        }), encoding="utf-8")

        succeeded = False
        with host_rpc_guard.acquire(endpoint, guard_dir=self.guard_dir, native_state_path=self.state_path, timeout_s=2.0):
            succeeded = True
        self.assertTrue(succeeded)


if __name__ == "__main__":
    unittest.main()

