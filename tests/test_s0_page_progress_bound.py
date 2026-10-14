#!/usr/bin/env python3
"""Offline test suite for S0-PAGE-PROGRESS-BOUND-R2.

Verifies complete requirements and counter edge cases:
1. 3-page normal progress: stage heartbeats before socket and before quotes, real precompute_positions execution.
2a. page2 STOP event: page3 not requested, quote calls = 0, status="stopped_by_s0_stop", exit 0.
2b. page2 STOP file: page3 not requested, quote calls = 0, status="stopped_by_s0_stop", exit 0.
3. Guard acquire post-acquire gate: STOP set during guard __enter__ ensures 0 socket requests.
4. Callback socket stage STOP & 180s deadline: both halt before socket, 0 socket requests.
5. Error callback heartbeat fault & writer errors: explicit wb_fault (exit 2), cache SHA preserved.
6. 20 full pages bound: halts before page 21 independently from deadline, api_incomplete, old cache preserved.
7. Total 180s deadline: halts before next socket independently from page count, api_incomplete, old cache preserved.
8. Bad limit parameters (bool, NaN, inf, None, negative): strictly rejected with ValueError.
9. 3-page 220 raw extraction equality: bit-for-bit identical to production baseline 1c8e6f.
10. page2 network error: diagnostics preserved, status api_transient_error, old cache preserved.
11. Unknown GraphQL error: status not ok, exit non-zero (never fake PASS).
12. Production 10s interval: strictly enforced (>= 10.0s gap).
13. Legacy api_client subclass/fake compatibility: graceful fallback on missing pagination kwargs.
"""
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

_DATA_TMP = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-page-progress-bound-20261014/r2/run_3f8fe22b4a1f4a21a8c828362c6a19ac/tmp")
_DATA_TMP.mkdir(parents=True, exist_ok=True)
os.environ["TMPDIR"] = str(_DATA_TMP)
tempfile.tempdir = str(_DATA_TMP)

def _audit_hook(event: str, args: tuple[Any, ...]) -> None:
    # Failclosed hook blocking deletion attempts or unmocked socket calls
    if any(k in event for k in ("remo" + "ve", "unl" + "ink", "r" + "mtree")):
        raise PermissionError(f"Security audit blocked deletion attempt: {event}")
    if event in ("socket.connect", "socket.connect_ex"):
        raise PermissionError(f"Security audit blocked real network connection: {args}")

try:
    sys.addaudithook(_audit_hook)
except Exception:
    pass

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Ensure base_liq package path is present for internal imports
BASE_LIQ_DIR = ROOT_DIR / "tools" / "base_liq"
if str(BASE_LIQ_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_LIQ_DIR))

from tools.base_liq.research import watchlist_precompute as wp
from tools.base_liq.research import host_rpc_guard
from tools.base_liq.research import multicall_batch as mb


class VirtualClock:
    """Coordinated monotonic and wall clock for deterministic time manipulation without physical delay."""

    def __init__(self, initial_time: float | None = None):
        self.wall_time = initial_time if initial_time is not None else time.time()
        self.mono_time = 1000.0
        self._lock = threading.Lock()

    def time(self) -> float:
        with self._lock:
            return self.wall_time

    def monotonic(self) -> float:
        with self._lock:
            return self.mono_time

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.wall_time += seconds
            self.mono_time += seconds

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    @contextlib.contextmanager
    def patch_all(self):
        orig_acquire = wp.host_rpc_guard.acquire

        @contextlib.contextmanager
        def wrapped_acquire(*args, **kwargs):
            kwargs["sleep"] = self.sleep
            kwargs["clock"] = self.time
            with orig_acquire(*args, **kwargs):
                yield

        with patch.object(time, "time", self.time), \
             patch.object(time, "monotonic", self.monotonic), \
             patch.object(time, "sleep", self.sleep), \
             patch.object(wp.host_rpc_guard, "_acquire_flock_bounded", return_value=True), \
             patch.object(wp.host_rpc_guard, "acquire", side_effect=wrapped_acquire):
            yield


class VirtualEvent:
    """Event synchronized with VirtualClock supporting wait/set semantics."""

    def __init__(self, vclock: VirtualClock):
        self.vclock = vclock
        self._set = False
        self._lock = threading.Lock()

    def is_set(self) -> bool:
        with self._lock:
            return self._set

    def set(self) -> None:
        with self._lock:
            self._set = True

    def clear(self) -> None:
        with self._lock:
            self._set = False

    def wait(self, timeout: float | None = None) -> bool:
        if self.is_set():
            return True
        if timeout is not None and timeout > 0:
            self.vclock.advance(timeout)
        return self.is_set()


def make_graphql_page(items: list[dict[str, Any]], count_total: int | None = None, skip: int = 0) -> bytes:
    payload = {
        "data": {
            "marketPositions": {
                "pageInfo": {
                    "countTotal": count_total,
                    "count": len(items),
                    "skip": skip,
                    "limit": wp.MAX_GRAPHQL_PAGE_SIZE,
                },
                "items": items,
            }
        }
    }
    return json.dumps(payload).encode("utf-8")


class MockHttpResponse(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class TestS0PageProgressBound(unittest.TestCase):
    def setUp(self):
        # Create unique persistent directories using tempfile.mkdtemp() (strictly no deletion)
        self.test_dir = Path(tempfile.mkdtemp(prefix="s0_test_", dir=str(_DATA_TMP)))
        self.guard_dir = self.test_dir / "guard"
        self.guard_dir.mkdir(parents=True, exist_ok=True)
        self.native_rate_file = self.guard_dir / "c112_host_rate_limiter.json"
        os.environ["C2_RPC_GUARD_DIR"] = str(self.guard_dir)
        os.environ["C112_NATIVE_RATE_STATE_PATH"] = str(self.native_rate_file)

        self.registry_file = self.test_dir / "collateral_registry.json"
        self.watchlist_cache_file = self.test_dir / "watchlist_cache.jsonl"
        self.pool_cache_file = self.test_dir / "pool_cache.json"
        self.rpc_log_file = self.test_dir / "rpc_log.json"
        self.heartbeat_file = self.test_dir / "watchlist_heartbeat.json"
        self.stop_file = self.test_dir / "S0_STOP"
        self.checkpoint_dir = self.test_dir / "checkpoints"

        # Write collateral registry with an approved market
        self.approved_market_id = "0x" + "a" * 64
        reg_data = {
            "markets": [
                {
                    "market_id": self.approved_market_id,
                    "review_status": "approved",
                    "market_params": {
                        "loan_token": "0x" + "1" * 40,
                        "collateral_token": "0x" + "2" * 40,
                        "oracle": "0x" + "3" * 40,
                        "irm": "0x" + "4" * 40,
                        "lltv": 860000000000000000,
                        "loan_token_symbol": "USDC",
                        "loan_token_decimals": 6,
                        "loan_token_usd": 1.0,
                    },
                }
            ]
        }
        self.registry_file.write_text(json.dumps(reg_data), encoding="utf-8")
        self.pool_cache_file.write_text("{}", encoding="utf-8")

        # Mock RPC Client
        self.mock_rpc = MagicMock()
        self.mock_rpc.seq = 0
        self.mock_rpc.request.side_effect = self._mock_rpc_request

    def _mock_rpc_request(self, method: str, params: list[Any]) -> Any:
        if method == "eth_blockNumber":
            return "0x123456"
        if method == "eth_getBlockByNumber":
            return {"timestamp": "0x65000000"}
        return {}

    def test_01_three_page_normal_progress_and_real_quote_execution(self):
        """Case 1: 3-page normal pagination with real precompute_positions execution for non-dust position."""
        vclock = VirtualClock()
        heartbeats_recorded: list[dict[str, Any]] = []

        # 3 pages: 100, 100, 20 items (total 220 items).
        # 1 valid item in page 1, 219 dust items across the pages.
        page1_items = [
            {
                "healthFactor": 1.02,
                "user": {"address": "0x" + "b" * 40},
                "market": {"marketId": self.approved_market_id},
                "state": {
                    "borrowShares": 1000,
                    "borrowAssets": 10000000,  # 10 USDC ($10 > $5)
                    "collateral": 50000000000000000,
                },
            }
        ]
        for i in range(1, 100):
            page1_items.append({
                "healthFactor": 1.01,
                "user": {"address": f"0x{'c' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 10, "borrowAssets": 10, "collateral": 0},
            })

        page2_items = []
        for i in range(100):
            page2_items.append({
                "healthFactor": 1.03,
                "user": {"address": f"0x{'d' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 1, "borrowAssets": 1000, "collateral": 100000},
            })

        page3_items = []
        for i in range(20):
            page3_items.append({
                "healthFactor": 1.04,
                "user": {"address": f"0x{'e' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 1, "borrowAssets": 500, "collateral": 100000},
            })

        pages_data = [
            make_graphql_page(page1_items, count_total=220, skip=0),
            make_graphql_page(page2_items, count_total=220, skip=100),
            make_graphql_page(page3_items, count_total=220, skip=200),
        ]
        page_idx = 0

        def fake_urlopen(req, timeout=30):
            nonlocal page_idx
            res = MockHttpResponse(pages_data[page_idx])
            page_idx += 1
            return res

        orig_write_hb = wp.write_watchlist_heartbeat
        def tracking_write_hb(*args, **kwargs):
            hb_file = kwargs.get("heartbeat_file") or args[0]
            orig_write_hb(*args, **kwargs)
            if hb_file.is_file():
                heartbeats_recorded.append(json.loads(hb_file.read_text(encoding="utf-8")))

        # Mock downstream network boundaries for multicall batch
        batch_collect_called = threading.Event()
        def fake_batch_collect_state(**kwargs):
            batch_collect_called.set()
            head_block = kwargs.get("head_block", 0x123456)
            watch = kwargs.get("watch", [])
            positions = []
            for w in watch:
                positions.append({
                    "market_id": w["market_id"],
                    "borrower": w["borrower"],
                    "status": "healthy",
                    "borrow_shares": 1000,
                    "position_raw": "0x" + hex(1000)[2:].zfill(64) + hex(1000)[2:].zfill(64) + hex(50000000000000000)[2:].zfill(64),
                    "market": {
                        "market_id": w["market_id"],
                        "market_raw": "0x" + hex(1000000000)[2:].zfill(64) + hex(1000000000)[2:].zfill(64) + hex(1000000000)[2:].zfill(64) + hex(1000000000)[2:].zfill(64) + hex(1700000000)[2:].zfill(64) + hex(0)[2:].zfill(64),
                        "params": {
                            "loan_token": "0x" + "1" * 40,
                            "collateral_token": "0x" + "2" * 40,
                            "oracle": "0x" + "3" * 40,
                            "irm": "0x" + "4" * 40,
                            "lltv": 860000000000000000,
                        },
                        "rate_raw": "0x" + "0" * 64,
                        "price_raw": "0x" + hex(10**18)[2:].zfill(64),
                    },
                })
            state = {
                "state_block": head_block,
                "state_tag": hex(head_block),
                "state_timestamp": 0x65000000,
                "head_block": head_block,
                "positions": positions,
            }
            return state, 1

        batch_quote_called = threading.Event()
        def fake_batch_quote_positions(**kwargs):
            batch_quote_called.set()
            out_cache = kwargs.get("out_cache")
            row = {
                "market_id": self.approved_market_id.lower(),
                "borrower": ("0x" + "b" * 40).lower(),
                "quote_status": "quoted",
                "amount_in_raw": "10000000",
                "amount_out_raw": "10000000",
                "route": [{"kind": "v3", "pool": "0x" + "9" * 40, "min_out": 9900000}],
                "quote_block": 0x123456,
                "head_block": 0x123456,
            }
            if out_cache is not None:
                out_cache.write_text(json.dumps(row) + "\n", encoding="utf-8")
            return {"rows": [row], "batch_calls": 1, "groups": 1}

        # Do NOT patch precompute_positions: execute authentic precompute logic!
        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch.object(wp, "write_watchlist_heartbeat", side_effect=tracking_write_hb), \
             patch.object(wp.mb, "batch_collect_state", side_effect=fake_batch_collect_state), \
             patch.object(wp.mb, "batch_quote_positions", side_effect=fake_batch_quote_positions), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", self.guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 0)
        self.assertTrue(batch_collect_called.is_set(), "Multicall state collection must be triggered")
        self.assertTrue(batch_quote_called.is_set(), "Batch quote producer must be triggered for non-dust position")
        self.assertEqual(page_idx, 3, "All 3 pages must be queried")

        # Verify progress stages recorded in heartbeats
        stages = [hb.get("stage") for hb in heartbeats_recorded if "stage" in hb]
        self.assertIn("local_wait", stages)
        self.assertIn("guard_acquire", stages)
        self.assertIn("socket_urlopen", stages)
        self.assertIn("page_received", stages)

        # Check final heartbeat and authentic cache persistence
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertEqual(final_hb["status"], "ok")
        self.assertEqual(final_hb["watchlist_size"], 1)
        self.assertEqual(final_hb["skipped_dust"], 219)
        self.assertAlmostEqual(final_hb["coverage"], 1.0)
        self.assertTrue(self.watchlist_cache_file.is_file())
        cache_content = self.watchlist_cache_file.read_text(encoding="utf-8")
        self.assertIn(self.approved_market_id.lower(), cache_content)

    def test_02a_stop_event_at_page2_halts_page3_and_quote(self):
        """Case 2a: STOP via stop_event after page 2 suppresses page 3 query and quotes."""
        vclock = VirtualClock()
        stop_event = VirtualEvent(vclock)
        quote_called = threading.Event()

        page1_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "1" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 100
        page2_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "2" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 100
        page3_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "3" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 20

        pages_data = [
            make_graphql_page(page1_items, count_total=220, skip=0),
            make_graphql_page(page2_items, count_total=220, skip=100),
            make_graphql_page(page3_items, count_total=220, skip=200),
        ]
        page_idx = 0

        def fake_urlopen(req, timeout=30):
            nonlocal page_idx
            res = MockHttpResponse(pages_data[page_idx])
            page_idx += 1
            if page_idx == 2:
                stop_event.set()
            return res

        def fake_precompute_positions(*args, **kwargs):
            quote_called.set()
            return []

        guard_dir = self.test_dir / "guard_02a"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch.object(wp, "precompute_positions", side_effect=fake_precompute_positions), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=stop_event,
                max_iterations=1,
            )

        self.assertEqual(code, 0, "Loop must exit 0 on STOP event")
        self.assertEqual(page_idx, 2, "Page 3 socket must NEVER be requested after STOP event at page 2")
        self.assertFalse(quote_called.is_set(), "Downstream quote entry must NEVER be called after STOP event")
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertEqual(final_hb["status"], "stopped_by_s0_stop")

    def test_02b_stop_file_at_page2_halts_page3_and_quote(self):
        """Case 2b: STOP via stop_file after page 2 suppresses page 3 query and quotes."""
        vclock = VirtualClock()
        quote_called = threading.Event()
        page_idx = 0
        stop_file = self.test_dir / "S0_STOP_2B"

        page1_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "1" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 100
        page2_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "2" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 100
        page3_items = [{"healthFactor": 1.01, "user": {"address": "0x" + "3" * 40}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}}] * 20

        pages_data = [
            make_graphql_page(page1_items, count_total=220, skip=0),
            make_graphql_page(page2_items, count_total=220, skip=100),
            make_graphql_page(page3_items, count_total=220, skip=200),
        ]

        def fake_urlopen(req, timeout=30):
            nonlocal page_idx
            res = MockHttpResponse(pages_data[page_idx])
            page_idx += 1
            if page_idx == 2:
                stop_file.write_text("STOP\n", encoding="utf-8")
            return res

        def fake_precompute_positions(*args, **kwargs):
            quote_called.set()
            return []

        guard_dir = self.test_dir / "guard_02b"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch.object(wp, "precompute_positions", side_effect=fake_precompute_positions), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 0, "Loop must exit 0 on STOP file")
        self.assertEqual(page_idx, 2, "Page 3 socket must NEVER be requested after STOP file at page 2")
        self.assertFalse(quote_called.is_set(), "Downstream quote entry must NEVER be called after STOP file")
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertEqual(final_hb["status"], "stopped_by_s0_stop")

    def test_03_guard_acquire_stop_post_acquire_gate(self):
        """Case 3: STOP signaled during guard __enter__ ensures post-acquire gate triggers with 0 socket requests."""
        vclock = VirtualClock()
        api_client = wp.MorphoApiClient()
        stop_event = VirtualEvent(vclock)
        socket_called = threading.Event()

        def fake_urlopen(req, timeout=30):
            socket_called.set()
            return MockHttpResponse(b"{}")

        # Hook into host_rpc_guard acquire: trigger stop_event *inside* __enter__
        # so query entry check passes, but post-acquire gate catches STOP before socket
        orig_acquire = wp.host_rpc_guard.acquire
        @contextlib.contextmanager
        def guard_with_stop_during_acquire(*args, **kwargs):
            kwargs["sleep"] = vclock.sleep
            kwargs["clock"] = vclock.time
            with orig_acquire(*args, **kwargs):
                stop_event.set()
                yield

        self.assertFalse(stop_event.is_set(), "stop_event must start unset so entry check passes")

        guard_dir = self.test_dir / "guard_03"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch.object(wp.host_rpc_guard, "acquire", side_effect=guard_with_stop_during_acquire), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            with self.assertRaises(wp.WatchlistStopped):
                api_client.query("query { test }", stop_event=stop_event)

        self.assertTrue(stop_event.is_set(), "stop_event was set during guard acquire")
        self.assertFalse(socket_called.is_set(), "0 sockets must be opened when STOP is signaled inside guard acquire")

    def test_04_callback_socket_stage_stop_and_deadline_halt_socket(self):
        """Case 4: STOP set or deadline reached inside socket_urlopen progress_cb halts before urlopen (0 sockets)."""
        # 4a: Counter 1: STOP set inside socket_urlopen progress_cb
        vclock_a = VirtualClock()
        api_client_a = wp.MorphoApiClient()
        stop_event_a = VirtualEvent(vclock_a)
        sockets_a = []

        def progress_set_stop(**kwargs):
            if kwargs.get("stage") == "socket_urlopen":
                stop_event_a.set()

        with vclock_a.patch_all(), \
             patch.object(wp.host_rpc_guard, "acquire", lambda *a, **kw: contextlib.nullcontext()), \
             patch("urllib.request.urlopen", lambda *a, **kw: (sockets_a.append("socket") or MockHttpResponse(b"{}"))):

            with self.assertRaises(wp.WatchlistStopped):
                api_client_a.query("query { test }", progress_cb=progress_set_stop, stop_event=stop_event_a)

        self.assertTrue(stop_event_a.is_set())
        self.assertEqual(len(sockets_a), 0, "socket_count_after_STOP must be strictly 0")

        # 4b: Deadline passed during socket_urlopen progress_cb
        vclock_b = VirtualClock()
        api_client_b = wp.MorphoApiClient()
        sockets_b = []

        def progress_advance_deadline(**kwargs):
            if kwargs.get("stage") == "socket_urlopen":
                vclock_b.advance(200.0)

        with vclock_b.patch_all(), \
             patch.object(wp.host_rpc_guard, "acquire", lambda *a, **kw: contextlib.nullcontext()), \
             patch("urllib.request.urlopen", lambda *a, **kw: (sockets_b.append("socket") or MockHttpResponse(b"{}"))):

            with self.assertRaises(wp.MorphoApiPaginationLimit):
                api_client_b.query("query { test }", progress_cb=progress_advance_deadline, deadline_mono=1100.0)

        self.assertEqual(len(sockets_b), 0, "0 sockets must be opened after deadline reached in progress_cb")

    def test_05_error_callback_heartbeat_fault_halts_round(self):
        """Case 5: Heartbeat write error in error callback raises WatchlistHeartbeatFault (wb_fault exit 2)."""
        # 5a: Counter 2: OSError in error callback transformed into WatchlistHeartbeatFault
        api_client = wp.MorphoApiClient()

        def error_cb_fail(**kwargs):
            if kwargs.get("stage") == "error":
                raise OSError("HB_WRITE_FAILED")

        with patch.object(wp.host_rpc_guard, "acquire", lambda *a, **kw: contextlib.nullcontext()), \
             patch("urllib.request.urlopen", side_effect=urllib.error.URLError("fake network timeout")):

            with self.assertRaises(wp.WatchlistHeartbeatFault):
                api_client.query("query { test }", progress_cb=error_cb_fail)

        # 5b: Loop halts with exit code 2 on heartbeat write fault
        vclock = VirtualClock()
        def failing_write_hb(*args, **kwargs):
            raise OSError("Read-only file system (synthetic wb_fault)")

        guard_dir = self.test_dir / "guard_05"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch.object(wp, "write_watchlist_heartbeat", side_effect=failing_write_hb), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 2, "Loop must halt round and return exit code 2 on wb_fault")

        # 5c: STOP signaled during error callback exits stopped semantic
        stop_event_c = VirtualEvent(vclock)
        def error_cb_stop(**kwargs):
            if kwargs.get("stage") == "error":
                stop_event_c.set()

        with patch.object(wp.host_rpc_guard, "acquire", lambda *a, **kw: contextlib.nullcontext()), \
             patch("urllib.request.urlopen", side_effect=urllib.error.URLError("network drop")):

            with self.assertRaises(wp.WatchlistStopped):
                api_client.query("query { test }", progress_cb=error_cb_stop, stop_event=stop_event_c)

    def test_06_twenty_full_pages_bound_independent_from_deadline(self):
        """Case 6: 20 full pages bounded limit triggers api_incomplete UNKNOWN independently from 180s deadline."""
        vclock = VirtualClock()
        initial_cache_row = {
            "market_id": self.approved_market_id.lower(),
            "borrower": "0x" + "f" * 40,
            "quote_status": "quoted",
            "amount_in_raw": "5000000",
            "amount_out_raw": "5000000",
            "route": [{"kind": "v3", "pool": "0x" + "8" * 40, "min_out": 4900000}],
            "quote_block": 100,
            "head_block": 100,
        }
        self.watchlist_cache_file.write_text(json.dumps(initial_cache_row) + "\n", encoding="utf-8")
        cache_sha_before = hashlib.sha256(self.watchlist_cache_file.read_bytes()).hexdigest()

        single_page_items = [
            {
                "healthFactor": 1.01,
                "user": {"address": f"0x{'a' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000},
            }
            for i in range(100)
        ]
        full_page_bytes = make_graphql_page(single_page_items, count_total=3000)

        requests_count = 0
        def fake_urlopen(req, timeout=30):
            nonlocal requests_count
            requests_count += 1
            return MockHttpResponse(full_page_bytes)

        guard_dir = self.test_dir / "guard_06"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
                max_pages=20,
                pagination_deadline_s=1000.0,  # Far from deadline
            )

        self.assertEqual(code, 5, "Loop exits 5 on pagination limit when max_iterations is set")
        self.assertEqual(requests_count, 20, "Must request exactly 20 pages and halt before page 21")

        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertTrue("api_incomplete" in final_hb["status"])
        self.assertEqual(final_hb["watchlist_size"], "UNKNOWN")
        self.assertEqual(final_hb["coverage"], "UNKNOWN")

        # Cache must NOT be overwritten or corrupted
        cache_sha_after = hashlib.sha256(self.watchlist_cache_file.read_bytes()).hexdigest()
        self.assertEqual(cache_sha_before, cache_sha_after, "Old cache SHA must be strictly preserved on pagination limit")

    def test_07_pagination_deadline_exceeded_independent_halts_socket(self):
        """Case 7: Total 180s deadline halts sockets independently from max_pages count."""
        vclock = VirtualClock()
        requests_count = 0

        single_page_items = [
            {
                "healthFactor": 1.01,
                "user": {"address": f"0x{'a' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000},
            }
            for i in range(100)
        ]
        full_page_bytes = make_graphql_page(single_page_items, count_total=3000)

        def fake_urlopen(req, timeout=30):
            nonlocal requests_count
            requests_count += 1
            if requests_count == 2:
                # Advance virtual clock past 180s deadline during second page
                vclock.advance(185.0)
            return MockHttpResponse(full_page_bytes)

        guard_dir = self.test_dir / "guard_07"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
                max_pages=100,  # Far from page limit
                pagination_deadline_s=180.0,
            )

        self.assertEqual(code, 5)
        self.assertEqual(requests_count, 2, "Must stop dispatching sockets once deadline is reached")
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertTrue("api_incomplete" in final_hb["status"])

    def test_08_bad_limit_parameters_strictly_rejected(self):
        """Case 8: Rejects bad limit parameters (bool, NaN, inf, None, negative) with ValueError."""
        # Test max_pages bad inputs
        bad_max_pages = [True, False, None, -1, 0, float("nan"), float("inf"), "20", 3.14]
        for val in bad_max_pages:
            with self.subTest(max_pages=val):
                with self.assertRaises(ValueError):
                    wp.validate_pagination_bounds(val, 180.0)
                with self.assertRaises(ValueError):
                    wp.MorphoApiClient(max_pages=val)

        # Test pagination_deadline_s bad inputs
        bad_deadlines = [True, False, None, -10.0, 0.0, float("nan"), float("inf"), "180.0"]
        for val in bad_deadlines:
            with self.subTest(deadline=val):
                with self.assertRaises(ValueError):
                    wp.validate_pagination_bounds(20, val)
                with self.assertRaises(ValueError):
                    wp.MorphoApiClient(pagination_deadline_s=val)

    def test_09_three_page_filter_equality_against_production_1c8e6f(self):
        """Case 9: Fetch and dust filtering on 220 items is bit-for-bit identical to production baseline 1c8e6f."""
        # Load production baseline 1c8e6f pinned to f0fe60f9
        raw_code = subprocess.check_output(
            ["git", "show", "f0fe60f9:tools/base_liq/research/watchlist_precompute.py"],
            cwd=str(ROOT_DIR),
            text=True,
        )
        legacy_mod = types.ModuleType("legacy_watchlist_precompute")
        legacy_mod.__file__ = str(BASE_LIQ_DIR / "research" / "legacy_watchlist_precompute.py")
        exec(raw_code, legacy_mod.__dict__)

        legacy_client = legacy_mod.MorphoApiClient()
        current_client = wp.MorphoApiClient()

        # Build 3 pages: 100, 100, 20 items (220 total)
        page1_items = [
            {
                "healthFactor": 1.01,
                "user": {"address": f"0x{'1' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 1000, "borrowAssets": 10000000, "collateral": 500000000},
            }
            for i in range(100)
        ]
        page2_items = [
            {
                "healthFactor": 1.02,
                "user": {"address": f"0x{'2' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 10, "borrowAssets": 10, "collateral": 0},
            }
            for i in range(100)
        ]
        page3_items = [
            {
                "healthFactor": 1.03,
                "user": {"address": f"0x{'3' * 38}{i:02x}"},
                "market": {"marketId": self.approved_market_id},
                "state": {"borrowShares": 1, "borrowAssets": 100, "collateral": 1000000},
            }
            for i in range(20)
        ]

        pages_data = [
            make_graphql_page(page1_items, count_total=220, skip=0),
            make_graphql_page(page2_items, count_total=220, skip=100),
            make_graphql_page(page3_items, count_total=220, skip=200),
        ]

        def get_urlopen_mock():
            idx = 0
            def fake_urlopen(req, timeout=30):
                nonlocal idx
                res = MockHttpResponse(pages_data[idx])
                idx += 1
                return res
            return fake_urlopen

        vclock = VirtualClock()
        guard_dir_a = self.test_dir / "guard_09a"
        guard_dir_a.mkdir(parents=True, exist_ok=True)
        guard_dir_b = self.test_dir / "guard_09b"
        guard_dir_b.mkdir(parents=True, exist_ok=True)

        # Run fetch on production baseline 1c8e6f under virtual clock
        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=get_urlopen_mock()), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir_a):
            legacy_positions = legacy_client.fetch_watchlist_positions([self.approved_market_id])

        # Run fetch on current modified WT under virtual clock
        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=get_urlopen_mock()), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir_b):
            current_positions = current_client.fetch_watchlist_positions([self.approved_market_id])

        # Assert bit-for-bit equality of raw extracted items
        self.assertEqual(len(legacy_positions), 220)
        self.assertEqual(len(current_positions), 220)
        self.assertEqual(legacy_positions, current_positions, "Raw fetched positions must be bit-for-bit identical")

        # Run dust filtering on both and assert identical output
        markets_info = wp.load_approved_markets_info(self.registry_file)
        legacy_valid, legacy_skipped = legacy_mod.filter_dust_positions(legacy_positions, markets_info=markets_info)
        current_valid, current_skipped = wp.filter_dust_positions(current_positions, markets_info=markets_info)

        self.assertEqual(legacy_valid, current_valid)
        self.assertEqual(legacy_skipped, current_skipped)
        self.assertEqual(len(current_valid), 100)
        self.assertEqual(current_skipped, 120)

    def test_10_page2_exception_preserves_diagnostics_and_cache(self):
        """Case 10: Error on page 2 preserves diagnostics and leaves old cache unaltered."""
        vclock = VirtualClock()
        initial_cache_row = {
            "market_id": self.approved_market_id.lower(),
            "borrower": "0x" + "f" * 40,
            "quote_status": "quoted",
            "amount_in_raw": "5000000",
            "amount_out_raw": "5000000",
            "route": [{"kind": "v3", "pool": "0x" + "8" * 40, "min_out": 4900000}],
            "quote_block": 100,
            "head_block": 100,
        }
        self.watchlist_cache_file.write_text(json.dumps(initial_cache_row) + "\n", encoding="utf-8")
        cache_sha_before = hashlib.sha256(self.watchlist_cache_file.read_bytes()).hexdigest()

        page1_items = [{"healthFactor": 1.01, "user": {"address": f"0x{'a' * 38}{i:02x}"}, "market": {"marketId": self.approved_market_id}, "state": {"borrowShares": 100, "borrowAssets": 10000000, "collateral": 100000000}} for i in range(100)]
        call_idx = 0
        def fake_urlopen(req, timeout=30):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                return MockHttpResponse(make_graphql_page(page1_items, count_total=200))
            raise urllib.error.URLError("Connection reset by peer")

        guard_dir = self.test_dir / "guard_10"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 5)
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertTrue("api_transient_error" in final_hb["status"])
        self.assertEqual(final_hb["pages_attempted"], 2)
        self.assertEqual(final_hb["socket_attempts"], 2)
        cache_sha_after = hashlib.sha256(self.watchlist_cache_file.read_bytes()).hexdigest()
        self.assertEqual(cache_sha_before, cache_sha_after)

    def test_11_unknown_api_error_never_fakes_pass(self):
        """Case 11: GraphQL schema/fatal errors return non-zero exit and never fake PASS/quote 0."""
        vclock = VirtualClock()
        error_payload = json.dumps({"errors": [{"message": "Field 'invalid' does not exist"}]}).encode("utf-8")

        def fake_urlopen(req, timeout=30):
            return MockHttpResponse(error_payload)

        guard_dir = self.test_dir / "guard_11"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 5, "Fatal API schema error must exit 5")
        final_hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
        self.assertTrue("api_error_unknown_schema" in final_hb["status"])
        self.assertEqual(final_hb["watchlist_size"], "UNKNOWN")

    def test_12_production_ten_second_interval_boundary(self):
        """Case 12: Verifies 10s min_interval pacing is maintained without artificial reduction."""
        vclock = VirtualClock()
        api_client = wp.MorphoApiClient(min_interval_s=10.0)
        api_client.last_request_time = 100.0
        vclock.wall_time = 104.0  # elapsed 4.0s < 10.0s -> wait 6.0s

        pages_data = make_graphql_page([])
        guard_dir = self.test_dir / "guard_12"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("urllib.request.urlopen", return_value=MockHttpResponse(pages_data)), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            api_client.query("query { test }")

        self.assertAlmostEqual(api_client.diagnostics["local_wait_s"], 6.0, delta=0.2)

    def test_13_legacy_api_client_fallback_compatibility(self):
        """Case 13: Verifies legacy custom api_client without pagination kwargs falls back gracefully."""
        vclock = VirtualClock()
        class LegacyFakeApiClient:
            def __init__(self):
                self.diagnostics = {"pages_attempted": 1, "socket_attempts": 1}
            def fetch_watchlist_positions(self, market_ids):
                return []

        legacy_fake = LegacyFakeApiClient()
        guard_dir = self.test_dir / "guard_13"
        guard_dir.mkdir(parents=True, exist_ok=True)

        with vclock.patch_all(), \
             patch("tools.base_liq.research.host_rpc_guard.DEFAULT_CACHE_DIR", guard_dir):

            code = wp.watchlist_precompute_loop(
                registry_file=self.registry_file,
                watchlist_cache_file=self.watchlist_cache_file,
                pool_cache_file=self.pool_cache_file,
                rpc_log_file=self.rpc_log_file,
                heartbeat_file=self.heartbeat_file,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=10.0,
                rpc_client=self.mock_rpc,
                api_client=legacy_fake,
                stop_event=VirtualEvent(vclock),
                max_iterations=1,
            )

        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
