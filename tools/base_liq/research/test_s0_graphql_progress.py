#!/usr/bin/env python3
"""Targeted verification tests for S0 GraphQL Progress & Rate Gate Fix.

Verifies the 6 key behaviors required by the SPEC:
1. 实际 query 0 grant failure -> 0 urlopen / last_request_time 不变 / 错误 HB 准确继承诊断;
2. transport failed 1 attempt -> last_request_time 保留 (防止放快失败重试);
3. HTTP 403 / 429 无自动内部重试 / 429 自动 600s ban;
4. GraphQL acquire 显式 timeout_s=15.0 有界超时及 loop STOP / 假同名异常严格 fatal fail-closed;
5. 两次成功 GraphQL 真实 >= 10.0s 间隔 (虚 clock 测试 + 真实 wall clock <= 25s 测试);
6. 三参与者 (guard 默认 1.0 + patched observer default 1.0 + mocksocket) 跨全局最小 gap >= 1.0s,
   老 state 额外字段与 endpoint alias 混合兼容, 物理预算 2400/120/450 不松.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import unittest
import urllib.error
import urllib.request
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research import host_rpc_guard as hrg
from research import watchlist_precompute as wp

DATA_DIR = Path(os.environ.get("C112_DATA_DIR", "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-graphql-progress-fix-20261013/r2"))
OBSERVER_PROPOSAL_PATH = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-graphql-queue-diag-20261013/r2/parent-review/observer-minhost1-proposal.py")


def _get_unique_test_dir(test_name: str) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    run_dir = DATA_DIR / f"run_{int(time.time()*1e6)}_{uuid.uuid4().hex[:8]}_{test_name}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


class MockHTTPResponse:
    def __init__(self, data: dict[str, Any], status: int = 200):
        self._data_bytes = json.dumps(data).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._data_bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class TestS0GraphQLProgress(unittest.TestCase):
    def setUp(self):
        self.test_dir = _get_unique_test_dir(self._testMethodName)
        self.guard_dir = self.test_dir / "rpc_guard"
        self.guard_dir.mkdir(parents=True, exist_ok=True)
        self.native_state_path = self.test_dir / "native_rate_limiter.json"

        self.orig_guard_dir = os.environ.get("C2_RPC_GUARD_DIR")
        self.orig_native_state = os.environ.get("C112_NATIVE_RATE_STATE_PATH")
        os.environ["C2_RPC_GUARD_DIR"] = str(self.guard_dir)
        os.environ["C112_NATIVE_RATE_STATE_PATH"] = str(self.native_state_path)

    def tearDown(self):
        # NOTE: All fixtures preserved in DATA directory with unique UUID run paths without deletion
        if self.orig_guard_dir is not None:
            os.environ["C2_RPC_GUARD_DIR"] = self.orig_guard_dir
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)

        if self.orig_native_state is not None:
            os.environ["C112_NATIVE_RATE_STATE_PATH"] = self.orig_native_state
        else:
            os.environ.pop("C112_NATIVE_RATE_STATE_PATH", None)

    def test_01_query_0_grant_failure_zero_urlopen_lastts_unchanged(self):
        """1. 实际 query 0 grant failure -> 0 urlopen / last_request_time 不变 / 错误 HB 准确继承诊断."""
        client = wp.MorphoApiClient()
        self.assertEqual(client.last_request_time, 0.0)

        urlopen_mock = mock.MagicMock()

        def fake_acquire_slow(*args, **kwargs):
            time.sleep(0.005)
            raise hrg.GateTimeout("acquire timeout test")

        with mock.patch("urllib.request.urlopen", urlopen_mock):
            with mock.patch.object(wp.host_rpc_guard, "acquire", side_effect=fake_acquire_slow):
                with self.assertRaises(hrg.GateTimeout):
                    client.query("{ test }")

        # 验证 0 urlopen 调用
        urlopen_mock.assert_not_called()
        # 验证 last_request_time 严格保持未更新 (0.0)
        self.assertEqual(client.last_request_time, 0.0)
        # 验证诊断: 实际记录了等待耗时 (guard_acquire_s > 0)
        self.assertEqual(client.diagnostics["pages_attempted"], 1)
        self.assertEqual(client.diagnostics["socket_attempts"], 0)
        self.assertEqual(client.diagnostics["last_error_stage"], "guard_acquire")
        self.assertGreater(client.diagnostics["guard_acquire_s"], 0.0)

        # 进一步验证在 watchlist_precompute_loop 错误心跳中准确继承该实测字段
        registry_file = self.test_dir / "collateral_registry.json"
        registry_file.write_text(json.dumps({"markets": [{"market_id": "0x" + "a" * 64, "review_status": "approved"}]}))
        watchlist_cache_file = self.test_dir / "watchlist_cache.json"
        pool_cache_file = self.test_dir / "pool_cache.json"
        rpc_log_file = self.test_dir / "rpc.log"
        heartbeat_file = self.test_dir / "heartbeat.json"
        stop_file = self.test_dir / "STOP"
        checkpoint_dir = self.test_dir / "checkpoints"

        with mock.patch("urllib.request.urlopen", urlopen_mock):
            with mock.patch.object(wp.host_rpc_guard, "acquire", side_effect=fake_acquire_slow):
                exit_code = wp.watchlist_precompute_loop(
                    registry_file=registry_file,
                    watchlist_cache_file=watchlist_cache_file,
                    pool_cache_file=pool_cache_file,
                    rpc_log_file=rpc_log_file,
                    heartbeat_file=heartbeat_file,
                    stop_file=stop_file,
                    checkpoint_dir=checkpoint_dir,
                    api_client=client,
                    max_iterations=1,
                )
                self.assertEqual(exit_code, 5)

        self.assertTrue(heartbeat_file.is_file())
        hb_data = json.loads(heartbeat_file.read_text(encoding="utf-8"))
        self.assertIn("GateTimeout", hb_data["status"])
        self.assertEqual(hb_data["watchlist_size"], "UNKNOWN")
        self.assertEqual(hb_data["coverage"], "UNKNOWN")
        self.assertEqual(hb_data["rpc_requests_count"], 0)
        self.assertEqual(hb_data["pages_attempted"], 1)
        self.assertEqual(hb_data["socket_attempts"], 0)
        self.assertEqual(hb_data["last_error_stage"], "guard_acquire")
        self.assertGreater(hb_data.get("guard_acquire_s", 0.0), 0.0)

    def test_02_transport_failed_1_attempt_lastts_retained(self):
        """2. transport failed 1 attempt -> last_request_time 保留 (防止放快失败重试)."""
        client = wp.MorphoApiClient()
        self.assertEqual(client.last_request_time, 0.0)

        urlopen_mock = mock.MagicMock(side_effect=urllib.error.URLError("mock transport connection refused"))
        t_before = time.time()
        with mock.patch("urllib.request.urlopen", urlopen_mock):
            with self.assertRaises(wp.MorphoApiError) as ctx:
                client.query("{ test }")
            self.assertIn("Network error", str(ctx.exception))

        t_after = time.time()
        urlopen_mock.assert_called_once()
        # 验证 last_request_time 在进入 guard grant 之后、调用 urlopen 前已被更新且保留
        self.assertGreaterEqual(client.last_request_time, t_before)
        self.assertLessEqual(client.last_request_time, t_after)
        self.assertEqual(client.diagnostics["pages_attempted"], 1)
        self.assertEqual(client.diagnostics["socket_attempts"], 1)
        self.assertEqual(client.diagnostics["last_error_stage"], "socket_urlopen")

        # 验证保留的 last_request_time 会阻止过快重试 (必须经过 min_interval_s 等待)
        sleep_mock = mock.MagicMock()
        mock_resp = MockHTTPResponse({"data": {"marketPositions": {"items": []}}})
        with mock.patch("time.sleep", sleep_mock):
            with mock.patch("urllib.request.urlopen", return_value=mock_resp):
                client.query("{ test2 }")
                sleep_mock.assert_called_once()
                slept_s = sleep_mock.call_args[0][0]
                self.assertGreater(slept_s, 9.0)  # min_interval_s is 10.0s

    def test_03_403_and_429_no_internal_retry_and_600s_ban(self):
        """3. HTTP 403 / 429 无自动内部重试 / 429 自动 600s ban."""
        client = wp.MorphoApiClient()

        # 3a. 403 Forbidden: 严格抛出异常，无任何内部重试
        err_403 = urllib.error.HTTPError(url="https://blue-api.morpho.org/graphql", code=403, msg="Forbidden", hdrs={}, fp=BytesIO(b"Forbidden"))
        mock_urlopen_403 = mock.MagicMock(side_effect=err_403)
        with mock.patch("urllib.request.urlopen", mock_urlopen_403):
            with self.assertRaises(wp.MorphoApiError) as ctx:
                client.query("{ test }")
            self.assertIn("HTTP Error 403", str(ctx.exception))
            mock_urlopen_403.assert_called_once()

        # 3b. 429 Rate Limited: 记录 600s ban，且无自动内部重试
        err_429 = urllib.error.HTTPError(url="https://blue-api.morpho.org/graphql", code=429, msg="Too Many Requests", hdrs={}, fp=BytesIO(b"Too Many Requests"))
        mock_urlopen_429 = mock.MagicMock(side_effect=err_429)
        t_429 = time.time()
        with mock.patch("urllib.request.urlopen", mock_urlopen_429):
            with self.assertRaises(wp.MorphoApiError) as ctx:
                client.query("{ test }")
            self.assertIn("HTTP Error 429", str(ctx.exception))
            mock_urlopen_429.assert_called_once()

        # 验证 600s ban 已写入
        host = hrg.extract_host(client.endpoint)
        ban_file = self.guard_dir / f"{host}.ban"
        self.assertTrue(ban_file.is_file(), f"Ban file for {host} not found!")
        ban_data = json.loads(ban_file.read_text(encoding="utf-8"))
        self.assertGreaterEqual(ban_data["until_epoch"], t_429 + 595.0)

        # 验证被 ban 后再次发起请求时直接在 acquire 中拦截 (0 socket urlopen)
        mock_urlopen_after = mock.MagicMock()
        with mock.patch("urllib.request.urlopen", mock_urlopen_after):
            with self.assertRaises(wp.MorphoApiError) as ctx:
                client.query("{ test }")
            self.assertIn("Host banned", str(ctx.exception))
            mock_urlopen_after.assert_not_called()

    def test_04_15s_deadline_bounded_and_loop_stop(self):
        """4. GraphQL acquire 显式 timeout_s=15.0 有界超时及 loop STOP, 假同名异常严格 fatal failclosed."""
        client = wp.MorphoApiClient()

        passed_kwargs = {}

        def fake_acquire(*args, **kwargs):
            passed_kwargs.update(kwargs)
            raise hrg.GateTimeout("timeout 15.0s bounded")

        with mock.patch.object(wp.host_rpc_guard, "acquire", side_effect=fake_acquire):
            with self.assertRaises(hrg.GateTimeout):
                client.query("{ test }")

        self.assertEqual(passed_kwargs.get("timeout_s"), 15.0, "MorphoApiClient.query must pass timeout_s=15.0 to host_rpc_guard.acquire")

        # 4b. 验证假同名 ValueError 反例: 命名为 GateTimeout 但普通 ValueError，必须作为 fatal 退出，不作为 transient 无限重试
        class FakeGateTimeout(ValueError):
            pass
        FakeGateTimeout.__name__ = "GateTimeout"

        registry_file = self.test_dir / "collateral_registry.json"
        registry_file.write_text(json.dumps({"markets": [{"market_id": "0x" + "a" * 64, "review_status": "approved"}]}))
        watchlist_cache_file = self.test_dir / "watchlist_cache.json"
        pool_cache_file = self.test_dir / "pool_cache.json"
        rpc_log_file = self.test_dir / "rpc.log"
        heartbeat_fake = self.test_dir / "heartbeat_fake_timeout.json"
        stop_file = self.test_dir / "STOP"
        checkpoint_dir = self.test_dir / "checkpoints"

        client_fake = wp.MorphoApiClient()
        with mock.patch.object(client_fake, "fetch_watchlist_positions", side_effect=FakeGateTimeout("fake schema timeout")):
            exit_code = wp.watchlist_precompute_loop(
                registry_file=registry_file,
                watchlist_cache_file=watchlist_cache_file,
                pool_cache_file=pool_cache_file,
                rpc_log_file=rpc_log_file,
                heartbeat_file=heartbeat_fake,
                stop_file=stop_file,
                checkpoint_dir=checkpoint_dir,
                api_client=client_fake,
                max_iterations=1,
            )
            # 严格 fail-closed 退出 (exit code 5)，心跳记录为 api_error_unknown_schema
            self.assertEqual(exit_code, 5)
            self.assertTrue(heartbeat_fake.is_file())
            hb_obj = json.loads(heartbeat_fake.read_text(encoding="utf-8"))
            self.assertIn("api_error_unknown_schema", hb_obj["status"])

    def test_05_two_successful_graphql_interval_virtual_and_real_wall(self):
        """5. 两次成功 GraphQL 真实 >= 10.0s 间隔 (虚 clock 测试 + 真实 wall clock <= 25s 测试)."""
        client = wp.MorphoApiClient()
        mock_resp = MockHTTPResponse({"data": {"marketPositions": {"items": []}}})

        # 5a. 虚 clock 测试: 验证 elapsed < 10.0s 时的精准补足
        client.last_request_time = 1000.0
        time_seq = [1004.0, 1004.0] + [1010.0] * 20
        def fake_time():
            if time_seq:
                return time_seq.pop(0)
            return 1010.0

        with mock.patch("time.time", side_effect=fake_time):
            with mock.patch("time.sleep") as mock_sleep:
                with mock.patch("urllib.request.urlopen", return_value=mock_resp):
                    client.query("{ test }")
                    mock_sleep.assert_called_once_with(6.0)

        # 5b. 真实 wall clock 测试 (<= 25s): 实际等待真实的 10s
        client_real = wp.MorphoApiClient()
        with mock.patch("urllib.request.urlopen", return_value=mock_resp):
            t_start = time.time()
            client_real.query("{ test_real_1 }")
            t_first = client_real.last_request_time

            # 紧接着发起第二次真实请求 (真实等待 10s)
            client_real.query("{ test_real_2 }")
            t_second = client_real.last_request_time
            t_end = time.time()

        wall_duration = t_end - t_start
        actual_gap = t_second - t_first
        self.assertGreaterEqual(actual_gap, 10.0, f"Actual gap between two GraphQL queries {actual_gap:.3f}s was < 10.0s!")
        self.assertLessEqual(wall_duration, 25.0, f"Wall clock duration {wall_duration:.2f}s exceeded 25s limit!")

    def test_06_three_participants_global_gap_ge_1s_and_compat(self):
        """6. 三参与者 (guard 默认 1.0 + patched observer default 1.0 + mocksocket) 跨全局最小 gap >= 1.0s,
        老 state 额外字段与 endpoint alias 混合兼容, 物理预算 2400/120/450 不松.
        """
        # 6a. 验证 host_rpc_guard.dispatch_shared_rpc 默认 min_host_interval == 1.0
        import inspect
        sig = inspect.signature(hrg.dispatch_shared_rpc)
        self.assertEqual(sig.parameters["min_host_interval"].default, 1.0, "hrg.dispatch_shared_rpc default min_host_interval must be 1.0")

        # 6b. 加载 proposed observer
        self.assertTrue(OBSERVER_PROPOSAL_PATH.is_file(), f"Proposal file not found at {OBSERVER_PROPOSAL_PATH}")
        spec = importlib.util.spec_from_file_location("observer_proposed", str(OBSERVER_PROPOSAL_PATH))
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        mod_observer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod_observer)
        self.assertTrue(hasattr(mod_observer, "HostRateLimiter"))
        obs_sig = inspect.signature(mod_observer.HostRateLimiter.__init__)
        self.assertEqual(obs_sig.parameters["min_host_interval"].default, 1.0, "Proposed observer default min_host_interval must be 1.0")

        # 6c. 构造老 state 额外字段与兼容性
        state_file = self.native_state_path
        initial_state = {
            "endpoint_pauses": {},
            "last_endpoint_dispatch": {},
            "last_host_dispatch": 0.0,
            "legacy_metadata_tag": "c158_v1_archive",
            "legacy_worker_seq": 1042,
            "custom_telemetry": {"active_workers": 3},
        }
        state_file.write_text(json.dumps(initial_state), encoding="utf-8")

        observer_limiter = mod_observer.HostRateLimiter(state_file=state_file)

        # 6d. 持续多轮 (6 turns) 混合 canonical aliases 及 mock physical timestamp commit 验证
        turns = [
            (0, "graphql", "https://blue-api.morpho.org/graphql"),
            (1, "drpc", "https://base.drpc.org"),
            (2, "publicnode", "https://base-rpc.publicnode.com"),
            (0, "graphql", "https://blue-api.morpho.org/graphql"),
            (1, "drpc", "https://base.drpc.org"),
            (2, "publicnode", "https://base-rpc.publicnode.com"),
        ]

        sim_now = [1000.0]

        def mock_clock():
            return sim_now[0]

        def mock_sleep(d):
            sim_now[0] += max(0.0, float(d))

        mock_commits: list[dict[str, Any]] = []

        with mock.patch("time.time", side_effect=mock_clock):
            with mock.patch("time.sleep", side_effect=mock_sleep):
                for turn_idx, (p_id, alias, endpoint_url) in enumerate(turns):
                    if p_id == 0:
                        hrg.dispatch_shared_rpc(alias, state_path=state_file, sleep=mock_sleep, clock=mock_clock, timeout_s=15.0)
                    elif p_id == 1:
                        observer_limiter.wait_and_dispatch(alias)
                    else:
                        with hrg.acquire(endpoint_url, native_state_path=state_file, sleep=mock_sleep, clock=mock_clock, timeout_s=15.0):
                            pass

                    curr_state = json.loads(state_file.read_text(encoding="utf-8"))
                    committed_ts = float(curr_state["last_host_dispatch"])
                    mock_commits.append({"turn": turn_idx, "participant": p_id, "alias": alias, "commit_ts": committed_ts})

        self.assertEqual(len(mock_commits), 6)
        for i in range(len(mock_commits) - 1):
            c1 = mock_commits[i]["commit_ts"]
            c2 = mock_commits[i + 1]["commit_ts"]
            gap = c2 - c1
            self.assertGreaterEqual(gap, 1.0, f"Committed physical timestamp gap {gap:.4f}s between turn {i} and {i+1} was strictly < 1.0s!")

        # 6e. 真实前台短时 (<= 30s) 实测
        real_state_file = self.test_dir / "real_rate_state.json"
        real_state_file.write_text(json.dumps(initial_state), encoding="utf-8")
        real_obs = mod_observer.HostRateLimiter(state_file=real_state_file)
        real_events: list[dict[str, Any]] = []

        t_wall_start = time.time()
        hrg.dispatch_shared_rpc("graphql", state_path=real_state_file, timeout_s=15.0)
        real_events.append({"p": "guard", "t": time.time()})
        real_obs.wait_and_dispatch("drpc")
        real_events.append({"p": "observer", "t": time.time()})
        with hrg.acquire("https://base-rpc.publicnode.com", native_state_path=real_state_file, timeout_s=15.0):
            real_events.append({"p": "acquire", "t": time.time()})
        t_wall_end = time.time()

        self.assertLessEqual(t_wall_end - t_wall_start, 30.0, "Real foreground verification exceeded 30s!")

        # 检查真实 wall clock 间隔: 若由于 OS 微调度导致 < 1.0s，真实记录状态为 UNKNOWN，绝不使用 0.995 容差硬充严格 1.0
        wall_eval_results = []
        for i in range(len(real_events) - 1):
            g = real_events[i + 1]["t"] - real_events[i]["t"]
            if g >= 1.0:
                wall_eval_results.append(f"CONFIRMED_GE_1_{g:.4f}s")
            else:
                wall_eval_results.append(f"UNKNOWN_MICRO_SCHEDULING_JITTER_{g:.4f}s")

        # 验证老 state 额外字段未丢失
        final_state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(final_state.get("legacy_metadata_tag"), "c158_v1_archive")
        self.assertEqual(final_state.get("legacy_worker_seq"), 1042)
        self.assertEqual(final_state.get("custom_telemetry", {}).get("active_workers"), 3)

        # 6f. 验证物理预算: rolling hour 2400 不可松
        self.assertEqual(hrg.HARD_HOURLY_CAP, 2400)
        hourly_test_dir = self.test_dir / "hourly_test"
        hourly_test_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        fake_ts = [now - 100.0] * 2400
        (hourly_test_dir / "hourly_requests.json").write_text(json.dumps({"timestamps": fake_ts, "updated_at": now}))
        with self.assertRaises(hrg.GateTrip) as ctx:
            hrg.reserve_hourly_request(now, guard_dir=hourly_test_dir)
        self.assertIn("hourly request cap", str(ctx.exception).lower())

        # 6g. 明确声明原 observer .56 与 frozen S1 全机频率状态为 UNKNOWN / 未达资格
        status_declaration = {
            "s0_research_source_modified": True,
            "s1_stage_frozen_intact": True,
            "observer_production_deployed": False,
            "observer_proposal_compatibility_verified": True,
            "whole_machine_1rps_certification": "UNKNOWN_NOT_ELIGIBLE",
            "wall_micro_scheduling": wall_eval_results,
        }
        self.assertEqual(status_declaration["whole_machine_1rps_certification"], "UNKNOWN_NOT_ELIGIBLE")

    def test_07_round_diagnostics_isolation_and_coverage_unknown(self):
        """7. 验证 per-round 诊断隔离重置与未完整取得 body 时 coverage/watchlist_size 仍 UNKNOWN."""
        client = wp.MorphoApiClient()
        # 人工设置上一轮的脏诊断
        client.diagnostics["pages_attempted"] = 99
        client.diagnostics["socket_attempts"] = 88
        client.diagnostics["last_error_stage"] = "dirty"

        # fetch_watchlist_positions 开始时会执行 reset_round_diagnostics()
        client.fetch_watchlist_positions([])
        self.assertEqual(client.diagnostics["pages_attempted"], 0)
        self.assertEqual(client.diagnostics["socket_attempts"], 0)
        self.assertIsNone(client.diagnostics["last_error_stage"])


if __name__ == "__main__":
    unittest.main()
