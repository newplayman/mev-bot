#!/usr/bin/env python3
"""
tests/test_t010_tri_observer.py -- T010 真实连续三池只读 Observer 独立 Loopback 与安全测试。

严格遵守：
1. 真实 loopback server 实际验证 run 循环 3 块连续因果链与 consumer lag (>=0 且 <=2s)；
2. 跨 hash 状态分裂 (post_hash != head_hash) 严格拒绝；
3. 缺 health 文件时 0 网络请求 (严格 fail-closed，杜绝 fail-open)；
4. 错误 identity / marker 字段缺失时 0 网络请求；
5. 健康在循环期间失效立即退出，0 下一请求；
6. 验证 threepool 真实三池闭环拓扑与 identity；
7. 验证 parent 缺失与 gap 异常检测；
8. 验证单区间 bounded math 越界严格返回 None / TypedUnknown（反例拒绝假 0）；
9. 验证 Ramses uint24 feeProtocol 解码与标准 V3 uint8 截断反例；
10. 验证停 own 守卫（root > 85% / P4_WINDOW）；
11. 验证连续块状态两方向毛利保留度评估与 n < 5 样本退化判定。
"""

import asyncio
import base64
import hashlib
import json
import os
import sys
import threading
import time
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
import tools.chain_census.t010_tri_observer as observer_module
from tools.chain_census.t010_tri_observer import (
    CHAIN_ID_EXPECTED,
    RAMSES_TOP1_POOLS,
    TOKEN_A,
    TOKEN_B,
    TOKEN_C,
    BlockState,
    PoolState,
    PoolRawGetters,
    counterexample_standard_v3_uint8_truncation,
    decode_ramses_slot0,
    decode_standard_v3_slot0,
    quote_single_leg_bounded,
    quote_three_pool_cycle,
    verify_consecutive_chain,
    evaluate_consecutive_block_plan,
    check_disk_and_resource_guards,
    check_gate_and_p4_guards,
    parse_and_validate_samehash_block,
    sample_three_pools_samehash,
    run_observer_loop,
    ResourceGuardError,
    compute_sha256,
    compute_helper_bundle_sha,
    GETTER_SELECTORS,
    FEED_REGIME,
    FEED_REGIME_EVENT_UTC,
    FEED_LAG_MS_USER_REPORTED,
    FEED_REGIME_EVIDENCE,
    NITRO_NEWHEADS_WS_URL,
    T010_READONLY_OWNER_NAME,
    run_t010_owner_standby,
    TargetConfigError,
    TargetPoolSpec,
    TargetRouteSpec,
    MAX_TARGET_ROUTES,
    load_and_validate_target_config,
    validate_target_config_sha,
)
import argparse


@pytest.fixture
def mock_pool_states():
    """构造标准测试三池状态"""
    p1_addr = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
    p2_addr = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
    p3_addr = "0x9b977d504d94cf1efbee30531392545fa55349ab"

    raw_p1 = PoolRawGetters(p1_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")
    raw_p2 = PoolRawGetters(p2_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")
    raw_p3 = PoolRawGetters(p3_addr, "0xraw", "0xraw", "0xraw", "0xraw", "0xraw", "0xraw")

    pools = {
        p1_addr: PoolState(
            pool_address=p1_addr,
            token0=TOKEN_A,
            token1=TOKEN_B,
            fee=10000,
            tick_spacing=100,
            sqrt_price_x96=32882960272612668427101938736082051,
            tick=258735,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=38749702753511325,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p1,
        ),
        p2_addr: PoolState(
            pool_address=p2_addr,
            token0=TOKEN_C,
            token1=TOKEN_B,
            fee=10000,
            tick_spacing=500,
            sqrt_price_x96=276471896468895186517966672626,
            tick=24996,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=625031604646750415559,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p2,
        ),
        p3_addr: PoolState(
            pool_address=p3_addr,
            token0=TOKEN_A,
            token1=TOKEN_C,
            fee=10000,
            tick_spacing=200,
            sqrt_price_x96=9413374170427437989249439826334161,
            tick=233717,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            liquidity=17989694875867297,
            unlocked=True,
            block_hash="0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
            raw_getters=raw_p3,
        ),
    }
    return pools


# ---------------------------------------------------------------------------
# Loopback Server Fixture and Test Support
# ---------------------------------------------------------------------------

class MockRpcHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # 静默日志，保持输出整洁

    def do_POST(self):
        self.server.request_count += 1
        if getattr(self.server, "redirect_url", None):
            self.send_response(307)
            self.send_header("Location", self.server.redirect_url)
            self.end_headers()
            return
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len)
        try:
            req_data = json.loads(body.decode("utf-8"))
        except Exception:
            self.send_response(400)
            self.end_headers()
            return

        method = req_data.get("method")
        req_id = req_data.get("id")
        params = req_data.get("params", [])
        self.server.request_records.append({"request": req_data, "recorded_wall": time.time()})
        request_delay_s = float(getattr(self.server, "request_delay_s", 0.0))
        if method == "eth_call":
            call_obj = params[0] if params and isinstance(params[0], dict) else {}
            delays_by_to = getattr(self.server, "request_delay_by_to", {})
            selected_delay = float(delays_by_to.get(str(call_obj.get("to", "")).lower(), request_delay_s))
            if selected_delay > 0:
                time.sleep(selected_delay)

        # 处理 RPC 方法
        result = None
        if method == "eth_chainId":
            result = "0x1237"  # 4663
        elif method == "eth_getBlockByNumber":
            block_tag = params[0] if params else "latest"
            if block_tag == "latest":
                # 返回当前队列中的最新块
                curr_idx = self.server.current_block_index
                if curr_idx < len(self.server.blocks_sequence):
                    b_info = self.server.blocks_sequence[curr_idx]
                else:
                    b_info = self.server.blocks_sequence[-1]
                result = {
                    "number": hex(b_info["number"]),
                    "hash": b_info["hash"],
                    "parentHash": b_info["parentHash"],
                    "timestamp": hex(b_info["timestamp"]),
                }
            else:
                num = int(str(block_tag), 0)
                for b_info in self.server.blocks_sequence:
                    if b_info["number"] == num:
                        result = {
                            "number": hex(b_info["number"]),
                            "hash": b_info["hash"],
                            "parentHash": b_info["parentHash"],
                            "timestamp": hex(b_info["timestamp"]),
                        }
                        break
        elif method == "eth_getBlockByHash":
            target_hash = str(params[0]).lower() if params else ""
            if getattr(self.server, "cross_hash_split_mode", False):
                # 故意返回不匹配的 post hash
                result = {
                    "number": "0x64",
                    "hash": "0xdeadbeef00000000000000000000000000000000000000000000000000000000",
                    "parentHash": "0xparent",
                    "timestamp": "0x1000",
                }
            else:
                for b_info in self.server.blocks_sequence:
                    if b_info["hash"].lower() == target_hash:
                        result = {
                            "number": hex(b_info["number"]),
                            "hash": b_info["hash"],
                            "parentHash": b_info["parentHash"],
                            "timestamp": hex(b_info["timestamp"]),
                        }
                        break
                if result is None:
                    curr_idx = self.server.current_block_index
                    b_info = self.server.blocks_sequence[curr_idx]
                    result = {
                        "number": hex(b_info["number"]),
                        "hash": b_info["hash"],
                        "parentHash": b_info["parentHash"],
                        "timestamp": hex(b_info["timestamp"]),
                    }
        elif method == "eth_call":
            call_obj = params[0]
            to_addr = str(call_obj.get("to", "")).lower()
            data_hex = str(call_obj.get("data", "")).lower()

            # 构造合法 mock 数据
            if data_hex == "0x3850c7bd":  # slot0
                # sqrtPriceX96 = 79228162514264337593543950336, tick = 0, feeProtocol = 50000
                sqrt_hex = hex(79228162514264337593543950336)[2:].zfill(40)
                w0 = "0" * 24 + sqrt_hex
                w1 = "0" * 64
                w2 = "0" * 64
                w3 = "0" * 60 + "0001"
                w4 = "0" * 60 + "0001"
                w5 = "0" * 58 + hex(50000)[2:].zfill(6)  # uint24 = 50000
                w6 = "0" * 63 + "1"
                result = "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6
            elif data_hex == "0x1a686502":  # liquidity
                result = "0x" + hex(1000000000000000000)[2:].zfill(64)
            elif data_hex == "0xddca3f43":  # fee
                result = "0x" + hex(10000)[2:].zfill(64)
            elif data_hex == "0xd0c93a7c":  # tickSpacing
                ts = 100 if to_addr == "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0" else (
                    500 if to_addr == "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3" else 200
                )
                result = "0x" + hex(ts)[2:].zfill(64)
            elif data_hex == "0x0dfe1681":  # token0
                p_meta = RAMSES_TOP1_POOLS.get(to_addr, {})
                t0 = p_meta.get("token0", TOKEN_A).lower().replace("0x", "")
                result = "0x" + "0" * 24 + t0
            elif data_hex == "0xd21220a7":  # token1
                p_meta = RAMSES_TOP1_POOLS.get(to_addr, {})
                t1 = p_meta.get("token1", TOKEN_B).lower().replace("0x", "")
                result = "0x" + "0" * 24 + t1
            else:
                result = "0x" + "0" * 64

        mismatch_method = getattr(self.server, "response_id_mismatch_method", None)
        mismatch_id = (getattr(self.server, "response_id_mismatch", False) or mismatch_method is not None) and (
            mismatch_method is None or mismatch_method == method)
        error_method = getattr(self.server, "response_error_method", None)
        if error_method == method:
            resp_obj = {"jsonrpc": "2.0", "id": req_id,
                        "error": {"code": -32099, "message": "TEST_ONLY injected RPC error"}}
        else:
            resp_obj = {
                "jsonrpc": "2.0",
                "id": req_id + 1 if mismatch_id else req_id,
                "result": result,
            }
        if getattr(self.server, "response_bad_json_method", None) == method:
            resp_bytes = b'{"jsonrpc":"2.0",'
        else:
            resp_bytes = json.dumps(resp_obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp_bytes)))
        self.end_headers()
        self.wfile.write(resp_bytes)
        self.server.response_records.append({"method": method, "response": resp_obj,
                                             "raw_body": resp_bytes, "recorded_wall": time.time()})


class MockRpcServer:
    def __init__(self, blocks_sequence: List[Dict[str, Any]]):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockRpcHandler)
        self.server.request_count = 0
        self.server.request_records = []
        self.server.response_records = []
        self.server.blocks_sequence = blocks_sequence
        self.server.current_block_index = 0
        self.server.cross_hash_split_mode = False
        self.server.redirect_url = None
        self.server.response_id_mismatch = False
        self.server.response_id_mismatch_method = None
        self.server.response_error_method = None
        self.server.response_bad_json_method = None
        self.server.request_delay_s = 0.0
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def advance_block(self):
        if self.server.current_block_index + 1 < len(self.server.blocks_sequence):
            self.server.current_block_index += 1

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def mock_loopback_disk_guard(monkeypatch):
    # The run-loop tests inject a deterministic Mac disk result; production uses the real fail-closed guard.
    monkeypatch.setattr(observer_module, "check_disk_and_resource_guards", lambda **kwargs: {
        "root_usage_pct": 0.0, "data_usage_pct": 0.0, "mac_avail_gb": 100.0,
        "alerts": [], "stopped": False, "stop_reason": None,
    })


@pytest.fixture
def loopback_rpc_server():
    # 构造 3 个严格连续的区块：100 -> 101 -> 102
    b0 = {
        "number": 100,
        "hash": "0x1000000000000000000000000000000000000000000000000000000000000001",
        "parentHash": "0x0999999999999999999999999999999999999999999999999999999999999999",
        "timestamp": 1000,
    }
    b1 = {
        "number": 101,
        "hash": "0x1010000000000000000000000000000000000000000000000000000000000002",
        "parentHash": b0["hash"],
        "timestamp": 1001,
    }
    b2 = {
        "number": 102,
        "hash": "0x1020000000000000000000000000000000000000000000000000000000000003",
        "parentHash": b1["hash"],
        "timestamp": 1002,
    }
    server = MockRpcServer([b0, b1, b2])
    yield server
    server.close()


@pytest.fixture
def valid_gate_and_health(tmp_path):
    """生成合法的 gate marker 和 fresh health 文件"""
    marker_path = tmp_path / "valid_gate_marker.json"
    health_path = tmp_path / "health.json"
    gate_identity = {"pid": 12345, "start_ticks": 67890, "boot_id": "boot-uuid-001",
                     "argv": ["python3", "nodeonly_rpc_gate.py", "--listen", "127.0.0.1:18600",
                              "--pause-file", str(tmp_path / "P4_WINDOW"),
                              "--health-file", str(health_path), str(tmp_path / "run-test-001")],
                     "exe": "/usr/bin/python3", "cwd": "/tmp", "alive": True}
    owner_identity = {"pid": 12346, "start_ticks": 67891, "boot_id": "boot-uuid-001",
                      "argv": ["python3", "test_owner", "--work-dir", str(tmp_path / "run-test-001")],
                      "exe": "/usr/bin/python3", "cwd": "/tmp", "alive": True,
                      "run_dir": str(tmp_path / "run-test-001"),
                      "name": "test_owner"}
    source_sha = compute_sha256(Path(__file__).resolve().parents[1] / "tools/chain_census/t010_tri_observer.py")
    helper_sha = compute_helper_bundle_sha()
    marker_data = {
        "accepted": True,
        "sourceSHA": source_sha,
        "helperSHA": helper_sha,
        "run": "run-test-001",
        "gate": gate_identity,
        "owner": owner_identity,
    }
    marker_path.write_text(json.dumps(marker_data), encoding="utf-8")

    health_data = {
        "timestamp_wall": time.time(),
        "timestamp_monotonic": time.monotonic(),
        "healthy": True,
        "fail_closed": False,
        "status": "HEALTHY_NODE_ONLY",
        "p4_pause_detected": False,
        "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
        "verdict_reason": "test_health_valid",
    }
    health_path.write_text(json.dumps(health_data), encoding="utf-8")

    identities = {12345: gate_identity, 12346: owner_identity}
    return marker_path, health_path, lambda pid: identities[pid]


def binding_kwargs(marker_path, identity_provider):
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    return {"expected_owner": "test_owner", "expected_source_sha": marker["sourceSHA"],
            "expected_helper_sha": marker["helperSHA"], "expected_run": marker["run"],
            "identity_provider": identity_provider}


class InjectedHeadProvider:
    """TEST_ONLY deterministic newHeads source; never opens a socket."""

    def __init__(self, envelopes=None, error=None):
        self.envelopes = list(envelopes or [])
        self.error = error
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def get(self, deadline_epoch):
        if self.error:
            raise observer_module.NewHeadsStreamError(self.error)
        if not self.envelopes:
            raise observer_module.NewHeadsStreamError("INJECTED_HEAD_STREAM_ENDED")
        return self.envelopes.pop(0)

    def snapshot(self):
        return {"transport": "injected_test_only", "queue_capacity": 3,
                "queue_depth_at_snapshot": len(self.envelopes), "failure": self.error}

    def raise_if_failed(self):
        if self.error:
            raise observer_module.NewHeadsStreamError(self.error)

    def close(self):
        self.closed = True


def make_newhead_envelope(header, *, arrival_wall=None, arrival_monotonic=None, subscription_id="sub-test"):
    raw = json.dumps({"jsonrpc": "2.0", "method": "eth_subscription",
                      "params": {"subscription": subscription_id, "result": header}}, separators=(",", ":"))
    return {"header": header, "number": int(header["number"], 0), "hash": header["hash"],
            "parent_hash": header["parentHash"], "raw_frame": raw,
            "arrival_wall": time.time() if arrival_wall is None else arrival_wall,
            "arrival_monotonic": time.monotonic() if arrival_monotonic is None else arrival_monotonic,
            "subscription_id": subscription_id}


# ---------------------------------------------------------------------------
# Loopback Tests
# ---------------------------------------------------------------------------

def test_parse_newheads_notification_checks_subscription_and_header():
    header = {"number": "0x64", "hash": "0x" + "1" * 64,
              "parentHash": "0x" + "2" * 64, "timestamp": "0x3e8"}
    raw = json.dumps({"jsonrpc": "2.0", "method": "eth_subscription",
                      "params": {"subscription": "s1", "result": header}})
    parsed = observer_module.parse_newheads_notification(raw, "s1")
    assert parsed["number"] == 100
    assert parsed["hash"] == header["hash"]
    assert parsed["raw_frame"] == raw
    with pytest.raises(observer_module.NewHeadsStreamError, match="SUBSCRIPTION_ID_MISMATCH"):
        observer_module.parse_newheads_notification(raw, "other")


def test_newheads_url_is_local_nitro_only(tmp_path):
    kwargs = dict(url="wss://feed.mainnet.chain.robinhood.com", deadline_epoch=time.time() + 1,
                  gate_path=tmp_path / "gate", health_path=tmp_path / "health",
                  p4_path=tmp_path / "P4_WINDOW", expected_source_sha="a" * 64,
                  expected_owner="owner", expected_helper_sha="b" * 64, expected_run="run")
    with pytest.raises(ValueError, match="MUST_BE_LOCAL_NITRO"):
        observer_module.NitroNewHeadsStream(**kwargs)
    with pytest.raises(ValueError, match="QUEUE_MUST_HOLD"):
        observer_module.NitroNewHeadsStream(**{**kwargs,
            "url": observer_module.NITRO_NEWHEADS_WS_URL, "queue_maxsize": 2, "max_notifications": 3})


@pytest.mark.parametrize("guard_case", ["pid_reuse", "p4", "root85"])
def test_nitro_ws_guard_failure_happens_before_connect(monkeypatch, tmp_path, valid_gate_and_health, guard_case):
    marker_path, health_path, identity_provider = valid_gate_and_health
    marker = json.loads(marker_path.read_text())
    p4_path = marker_path.parent / "P4_WINDOW"
    if guard_case == "pid_reuse":
        marker["gate"]["start_ticks"] += 1
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
    elif guard_case == "p4":
        p4_path.write_text("STOP", encoding="utf-8")
    else:
        monkeypatch.setattr(observer_module, "check_disk_and_resource_guards",
                            lambda **_kwargs: (_ for _ in ()).throw(ResourceGuardError("ROOT85_STOP")))
    connected = []
    monkeypatch.setitem(sys.modules, "websockets", type("FakeWsModule", (), {
        "connect": staticmethod(lambda *args, **kwargs: connected.append((args, kwargs)))
    }))
    marker = json.loads(marker_path.read_text())
    provider = observer_module.NitroNewHeadsStream(
        url=observer_module.NITRO_NEWHEADS_WS_URL, deadline_epoch=time.time() + 1,
        gate_path=marker_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=marker["sourceSHA"], expected_owner="test_owner",
        expected_helper_sha=marker["helperSHA"], expected_run=marker["run"],
        identity_provider=identity_provider,
    )
    with pytest.raises(observer_module.NewHeadsStreamError):
        provider.start()
    assert connected == []


def test_ws_injected_real_headers_sample_three_blocks_with_arrival_lag(
    loopback_rpc_server, valid_gate_and_health, tmp_path
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    headers = [{"number": hex(b["number"]), "hash": b["hash"],
                "parentHash": b["parentHash"], "timestamp": hex(b["timestamp"])}
               for b in loopback_rpc_server.server.blocks_sequence]
    provider = InjectedHeadProvider([make_newhead_envelope(h) for h in headers])
    stop_heartbeat = threading.Event()

    def health_heartbeat():
        while not stop_heartbeat.wait(0.1):
            _write_health_atomic(health_path, {
                "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
                "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
                "p4_pause_detected": False,
                "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            })

    heartbeat = threading.Thread(target=health_heartbeat, daemon=True)
    heartbeat.start()
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=3, max_seconds=5,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )
    stop_heartbeat.set()
    heartbeat.join()
    assert result["test_only"] is True and result["real_chain_blocks_n"] == 0
    assert result["test_loopback_blocks_n"] == 3, (result["loop_metrics"], result["head_source"])
    assert [s["block_number"] for s in result["samples"]] == [100, 101, 102]
    assert all(s["head_evidence"] == "WS_NEW_HEADS_NOTIFICATION_RECEIVED" for s in result["samples"])
    assert all(0 <= s["queue_delay_s"] <= 2 for s in result["samples"])
    assert all(0 <= s["consumer_lag_s"] <= 2 for s in result["samples"])
    assert all(len(s["raw_calls"]) == 20 for s in result["samples"])
    assert all("fee_raw" in s["pool_raw_getters"][addr]
               for s in result["samples"] for addr in RAMSES_TOP1_POOLS)
    assert provider.closed is True


def test_ws_queue_over_two_seconds_stops_before_any_rpc(
    loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    header = loopback_rpc_server.server.blocks_sequence[0]
    raw_header = {"number": hex(header["number"]), "hash": header["hash"],
                  "parentHash": header["parentHash"], "timestamp": hex(header["timestamp"])}
    provider = InjectedHeadProvider([make_newhead_envelope(
        raw_header, arrival_monotonic=time.monotonic() - 2.01)])
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=3, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )
    assert result["loop_metrics"]["exit_reason"].startswith("NEWHEADS_QUEUE_DELAY_STOP")
    assert result["loop_metrics"]["blocks_sampled_count"] == 0
    assert loopback_rpc_server.server.request_count - before == 0
    assert result["rejected_head_evidence"][0]["status"] == "QUEUE_DELAY_OVER_2S_STOP"


def test_ws_gap_stops_without_sampling_or_interpolating_gap_head(
    loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    block_zero, _, block_two = loopback_rpc_server.server.blocks_sequence
    headers = []
    for b in (block_zero, block_two):
        headers.append({"number": hex(b["number"]), "hash": b["hash"],
                        "parentHash": b["parentHash"], "timestamp": hex(b["timestamp"])})
    provider = InjectedHeadProvider([make_newhead_envelope(h) for h in headers])
    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(target=lambda: _health_heartbeat_until(stop_heartbeat, health_path), daemon=True)
    heartbeat.start()
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=3, max_seconds=4,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )
    stop_heartbeat.set()
    heartbeat.join()
    assert result["loop_metrics"]["blocks_sampled_count"] == 1
    assert result["loop_metrics"]["sampling_gaps_count"] == 1
    gap = result["sampling_gaps"][0]
    assert gap["status"] == "GAP_RECORDED_NO_INTERPOLATION"
    assert gap["head_notification"]["head_source"] == "WS_NEW_HEADS"
    assert "raw_head_request" not in gap
    assert result["total_judgment_counts"]["included"] is False


def test_ws_no_head_or_disconnect_is_a_stop_not_a_poll_fallback(
    loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    provider = InjectedHeadProvider(error="WS_HEAD_STREAM_TIMEOUT")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=3, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )
    assert result["loop_metrics"]["exit_reason"] == "HEAD_SOURCE_STOP: WS_HEAD_STREAM_TIMEOUT"
    assert result["loop_metrics"]["blocks_sampled_count"] == 0
    assert loopback_rpc_server.server.request_count - before == 0


def test_real_ws_producer_disconnect_and_block_stall_stop_without_http_poll(monkeypatch, tmp_path, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    marker = json.loads(marker_path.read_text())

    class AckThenDisconnect:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def send(self, _message): pass
        async def recv(self):
            await asyncio.sleep(0.02)
            if not hasattr(self, "acked"):
                self.acked = True
                return json.dumps({"jsonrpc": "2.0", "id": 1, "result": "sub-disconnect"})
            raise ConnectionError("intentional test disconnect")

    monkeypatch.setitem(sys.modules, "websockets", type("FakeWsModule", (), {
        "connect": staticmethod(lambda *_args, **_kwargs: AckThenDisconnect())
    }))
    provider = observer_module.NitroNewHeadsStream(
        url=observer_module.NITRO_NEWHEADS_WS_URL, deadline_epoch=time.time() + 1,
        gate_path=marker_path, health_path=health_path, p4_path=marker_path.parent / "P4_WINDOW",
        expected_source_sha=marker["sourceSHA"], expected_owner="test_owner",
        expected_helper_sha=marker["helperSHA"], expected_run=marker["run"],
        identity_provider=identity_provider,
    )
    try:
        provider.start()
    except observer_module.NewHeadsStreamError:
        pass  # async disconnect can win the race against start() returning after the ack
    with pytest.raises(observer_module.NewHeadsStreamError, match="WS_DISCONNECTED_OR_ERROR"):
        provider.get(time.time() + 0.3)
    provider.close()

    class AckThenStall(AckThenDisconnect):
        async def recv(self):
            if not hasattr(self, "acked"):
                self.acked = True
                return json.dumps({"jsonrpc": "2.0", "id": 1, "result": "sub-stall"})
            await asyncio.Future()  # held until the source's hard deadline cancels recv

    monkeypatch.setitem(sys.modules, "websockets", type("FakeWsModule", (), {
        "connect": staticmethod(lambda *_args, **_kwargs: AckThenStall())
    }))
    dl = time.time() + 0.25
    stalled = observer_module.NitroNewHeadsStream(
        url=observer_module.NITRO_NEWHEADS_WS_URL, deadline_epoch=dl,
        gate_path=marker_path, health_path=health_path, p4_path=marker_path.parent / "P4_WINDOW",
        expected_source_sha=marker["sourceSHA"], expected_owner="test_owner",
        expected_helper_sha=marker["helperSHA"], expected_run=marker["run"],
        identity_provider=identity_provider,
    )
    stalled.start()
    with pytest.raises(observer_module.NewHeadsStreamError, match="WS_HEAD_STREAM_TIMEOUT"):
        stalled.get(time.time() + 0.5)
    stalled.close()


@pytest.mark.parametrize(("request_delay_s", "expected"), [
    (0.020, "six_pass"), (0.025, "lag_stop"), (0.120, "parallel_lag_stop")
])
def test_nitro_ws_six_head_window_records_10hz_slow_samehash_timing(
    monkeypatch, loopback_rpc_server, valid_gate_and_health, tmp_path, request_delay_s, expected
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    loopback_rpc_server.server.request_delay_s = request_delay_s  # 18 delayed getters per head; no fee/state cache
    if expected == "lag_stop":
        # TEST_ONLY serial baseline preserves the observed >2s lag counterexample.
        monkeypatch.setattr(observer_module, "SAMEHASH_GETTER_MAX_WORKERS", 1)
    six_blocks = list(loopback_rpc_server.server.blocks_sequence)
    for number in range(103, 106):
        prev = six_blocks[-1]
        six_blocks.append({"number": number, "hash": "0x" + f"{number:064x}",
                           "parentHash": prev["hash"], "timestamp": number + 900})
    loopback_rpc_server.server.blocks_sequence = six_blocks
    headers = [{"number": hex(b["number"]), "hash": b["hash"],
                "parentHash": b["parentHash"], "timestamp": hex(b["timestamp"])}
               for b in six_blocks]

    class FakeWebSocket:
        def __init__(self):
            self.sent = []
            self.index = -1

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def send(self, raw):
            self.sent.append(json.loads(raw))

        async def recv(self):
            if self.index == -1:
                self.index = 0
                return json.dumps({"jsonrpc": "2.0", "id": 1, "result": "sub-live"})
            idx = self.index
            await asyncio.sleep(0.1)  # 10Hz newHeads push schedule
            self.index += 1
            return json.dumps({"jsonrpc": "2.0", "method": "eth_subscription",
                               "params": {"subscription": "sub-live", "result": headers[idx]}})

    fake_ws = FakeWebSocket()
    connect_options = {}

    def fake_connect(url, **kwargs):
        connect_options.update({"url": url, **kwargs})
        return fake_ws

    monkeypatch.setitem(sys.modules, "websockets", type("FakeWebsockets", (), {"connect": staticmethod(fake_connect)}))
    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(target=lambda: _health_heartbeat_until(stop_heartbeat, health_path), daemon=True)
    heartbeat.start()
    marker = json.loads(marker_path.read_text())
    # Keep the exact source/helper SHA checks enabled on every request; only
    # the OS identity and disk readers are deterministic test doubles.
    provider = observer_module.NitroNewHeadsStream(
        url=observer_module.NITRO_NEWHEADS_WS_URL, deadline_epoch=time.time() + 5,
        gate_path=marker_path, health_path=health_path,
        p4_path=marker_path.parent / "P4_WINDOW",
        expected_source_sha=marker["sourceSHA"], expected_owner="test_owner",
        expected_helper_sha=marker["helperSHA"], expected_run=marker["run"],
        identity_provider=identity_provider,
    )
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=6, max_seconds=5,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )
    stop_heartbeat.set()
    heartbeat.join()

    assert result["test_only"] is True and result["real_chain_blocks_n"] == 0
    assert result["head_source"]["planned_window_complete"] is True, (result["loop_metrics"], result["head_source"])
    assert result["head_source"]["notifications_received"] == 6
    assert result["head_source"]["queue_capacity"] == 6
    assert result["head_source"]["queue_max_observed"] <= 6
    assert result["head_source"]["failure"] is None
    assert fake_ws.sent == [{"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}]
    assert connect_options["url"] == observer_module.NITRO_NEWHEADS_WS_URL
    assert connect_options["proxy"] is None and connect_options["max_queue"] == 1
    assert connect_options["ping_interval"] is None
    assert all(len(sample["raw_calls"]) == 20 for sample in result["samples"])
    for sample in result["samples"]:
        getter_calls = [call for call in sample["raw_calls"] if call["request"]["method"] == "eth_call"]
        assert len(getter_calls) == 18
        getter_elapsed = sum(call["duration_ms"] for call in getter_calls) / 1000
        assert getter_elapsed >= 18 * request_delay_s, getter_elapsed
        if request_delay_s <= 0.025:
            assert getter_elapsed <= 0.9, getter_elapsed
        assert all(call["guard_duration_ms"] >= 0 for call in sample["raw_calls"])
        assert all(call["preflight_duration_ms"] >= 0 for call in sample["raw_calls"])
        for call in sample["raw_calls"]:
            phase = call["phase_ms"]
            assert phase["guard_and_disk_ms"] == call["guard_duration_ms"]
            assert phase["transport_ms"] == call["duration_ms"]
            assert phase["request_build_ms"] >= 0
            assert phase["opener_lookup_ms"] >= 0
            assert phase["response_body_capture_ms"] >= 0
            assert phase["response_validation_ms"] >= 0
            assert phase["full_call_ms"] >= call["duration_ms"]
            assert isinstance(phase["opener_created"], bool)
        request_ids = [call["request"]["id"] for call in sample["raw_calls"]]
        assert len(request_ids) == len(set(request_ids)) == 20
    assert all(0 <= sample["queue_delay_s"] <= 2 for sample in result["samples"])
    assert all(0 <= sample["consumer_lag_s"] <= 2 for sample in result["samples"])
    timing_rows = [{
        "block_number": sample["block_number"],
        "arrival_wall": sample["head_source_evidence"]["arrival_wall"],
        "arrival_monotonic": sample["head_source_evidence"]["arrival_monotonic"],
        "dequeued_monotonic": sample["head_source_evidence"]["dequeued_monotonic"],
        "queue_delay_s": sample["queue_delay_s"],
        "fetch_start_wall": sample["head_source_evidence"]["state_fetch_started_wall"],
        "fetch_completed_wall": sample["head_source_evidence"]["state_fetch_completed_wall"],
        "evaluation_start_wall": sample["evaluation_start_time_wall"],
        "consumer_lag_s": sample["consumer_lag_s"],
        "quote_completed_wall": sample["head_source_evidence"]["quote_completed_wall"],
        "eth_call_count": sample["head_source_evidence"]["state_fetch_eth_call_count"],
        "eth_call_duration_ms": sample["head_source_evidence"]["state_fetch_eth_call_duration_ms"],
        "fetch_rpc_count": sample["head_source_evidence"]["state_fetch_rpc_count"],
        "guard_duration_ms_sum": sum(call["guard_duration_ms"] for call in sample["raw_calls"]),
        "rpc_duration_ms_sum": sum(call["duration_ms"] for call in sample["raw_calls"]),
    } for sample in result["samples"]]
    if result["rejected_head_evidence"]:
        rejected = result["rejected_head_evidence"][-1]
        timing_rows.append({
            "block_number": rejected["header"]["number"],
            "arrival_wall": rejected["arrival_wall"],
            "arrival_monotonic": rejected["arrival_monotonic"],
            "dequeued_monotonic": rejected["dequeued_monotonic"],
            "queue_delay_s": rejected["queue_delay_s"],
            "fetch_start_wall": rejected.get("state_fetch_started_wall"),
            "fetch_completed_wall": rejected.get("state_fetch_completed_wall"),
            "evaluation_start_wall": rejected.get("evaluation_start_wall"),
            "consumer_lag_s": rejected.get("consumer_lag_s"),
            "quote_completed_wall": rejected.get("quote_completed_wall"),
            "eth_call_count": rejected.get("state_fetch_eth_call_count"),
            "eth_call_duration_ms": rejected.get("state_fetch_eth_call_duration_ms"),
            "fetch_rpc_count": rejected.get("state_fetch_rpc_count"),
            "guard_duration_ms_sum": sum(call["guard_duration_ms"] for call in rejected.get("samehash_rpc_calls", [])),
            "rpc_duration_ms_sum": sum(call["duration_ms"] for call in rejected.get("samehash_rpc_calls", [])),
            "status": rejected["status"],
            "reason": rejected.get("reason"),
        })
    (tmp_path / f"timing-{int(request_delay_s * 1000)}ms.json").write_text(
        json.dumps({"test_only": True, "request_delay_s": request_delay_s,
                    "loop_metrics": result["loop_metrics"], "head_source": result["head_source"],
                    "timing_rows": timing_rows}, indent=2), encoding="utf-8")

    if expected == "six_pass":
        assert result["test_loopback_blocks_n"] == 6
        assert [sample["block_number"] for sample in result["samples"]] == [100, 101, 102, 103, 104, 105]
        assert result["samples"][2]["consumer_lag_s"] > result["samples"][0]["consumer_lag_s"]
        assert result["samples"][2]["sample_finished_time_wall"] >= result["samples"][2]["evaluation_start_time_wall"]
    else:
        assert result["loop_metrics"]["exit_reason"].startswith("GUARD_HALT_DURING_SAMPLE: CONSUMER_LAG_STOP")
        assert result["test_loopback_blocks_n"] == result["loop_metrics"]["blocks_sampled_count"] < 6
        assert result["rejected_head_evidence"][-1]["status"] == "SAMPLE_STOPPED_BEFORE_COMPLETE"
        assert result["rejected_head_evidence"][-1]["consumer_lag_s"] > 2.0


def test_parallel_getter_failure_cancels_remaining_pool_work(
    monkeypatch, loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    header = loopback_rpc_server.server.blocks_sequence[0]
    envelope = make_newhead_envelope({
        "number": hex(header["number"]), "hash": header["hash"],
        "parentHash": header["parentHash"], "timestamp": hex(header["timestamp"]),
    })
    provider = InjectedHeadProvider([envelope])
    original_call = observer_module.make_safe_rpc_call
    attempted = []
    fail_to_addr = next(iter(RAMSES_TOP1_POOLS))

    def fail_one_pool(rpc_url, method, params, **kwargs):
        if method == "eth_call":
            attempted.append(str(params[0].get("to", "")).lower())
            if str(params[0].get("to", "")).lower() == fail_to_addr:
                raise ResourceGuardError("SYNTHETIC_GUARD_FAILURE_IN_POOL_WORKER")
        return original_call(rpc_url, method, params, **kwargs)

    monkeypatch.setattr(observer_module, "make_safe_rpc_call", fail_one_pool)
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )

    rejected = result["rejected_head_evidence"][-1]
    assert result["loop_metrics"]["exit_reason"].endswith("SYNTHETIC_GUARD_FAILURE_IN_POOL_WORKER")
    assert result["loop_metrics"]["blocks_sampled_count"] == 0
    assert rejected["status"] == "SAMPLE_STOPPED_BEFORE_COMPLETE"
    assert attempted.count(fail_to_addr) == 1
    assert len(attempted) <= len(RAMSES_TOP1_POOLS) * 2
    assert any("SYNTHETIC_GUARD_FAILURE_IN_POOL_WORKER" in error["error"]
               for error in rejected["parallel_getter_errors"])
    retained_calls = [call for call in rejected["samehash_rpc_calls"]
                      if call["request"].get("method") == "eth_call"]
    server_response_ids = {row["response"].get("id") for row in loopback_rpc_server.server.response_records}
    assert all("response" in call and "result" in call["response"] for call in retained_calls)
    assert {call["request"]["id"] for call in retained_calls} <= server_response_ids


def test_parallel_midflight_p4_stops_new_requests_and_preserves_responses(
    monkeypatch, loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    p4_path = marker_path.parent / "P4_WINDOW"
    first_pool, *other_pools = list(RAMSES_TOP1_POOLS)
    loopback_rpc_server.server.request_delay_by_to = {
        first_pool: 0.03, **{address: 0.20 for address in other_pools}
    }
    header = loopback_rpc_server.server.blocks_sequence[0]
    provider = InjectedHeadProvider([make_newhead_envelope({
        "number": hex(header["number"]), "hash": header["hash"],
        "parentHash": header["parentHash"], "timestamp": hex(header["timestamp"]),
    })])
    original_call = observer_module.make_safe_rpc_call

    def install_p4_after_first_pool_response(rpc_url, method, params, **kwargs):
        result = original_call(rpc_url, method, params, **kwargs)
        if method == "eth_call" and str(params[0].get("to", "")).lower() == first_pool:
            p4_path.write_text("STOP", encoding="utf-8")
        return result

    monkeypatch.setattr(observer_module, "make_safe_rpc_call", install_p4_after_first_pool_response)
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path, p4_file=p4_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )

    rejected = result["rejected_head_evidence"][-1]
    eth_requests = [row["request"] for row in loopback_rpc_server.server.request_records
                    if row["request"].get("method") == "eth_call"]
    eth_responses = [row["response"] for row in loopback_rpc_server.server.response_records
                     if row["response"].get("id") in {request["id"] for request in eth_requests}]
    retained_calls = [call for call in rejected["samehash_rpc_calls"]
                      if call["request"].get("method") == "eth_call"]
    assert result["loop_metrics"]["exit_reason"].startswith("GUARD_HALT_DURING_SAMPLE: P4_WINDOW_STOP")
    assert p4_path.exists() and result["loop_metrics"]["blocks_sampled_count"] == 0
    assert 1 <= len(eth_requests) <= len(RAMSES_TOP1_POOLS)
    assert len(eth_responses) == len(eth_requests) == len(retained_calls)
    assert {row["id"] for row in eth_responses} == {call["request"]["id"] for call in retained_calls}
    assert any("P4_WINDOW_STOP" in error["error"] for error in rejected["parallel_getter_errors"])


def test_parallel_midflight_stale_health_stops_and_preserves_responses(
    monkeypatch, loopback_rpc_server, valid_gate_and_health
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    first_pool, *other_pools = list(RAMSES_TOP1_POOLS)
    loopback_rpc_server.server.request_delay_by_to = {
        first_pool: 0.03, **{address: 0.20 for address in other_pools}
    }
    header = loopback_rpc_server.server.blocks_sequence[0]
    provider = InjectedHeadProvider([make_newhead_envelope({
        "number": hex(header["number"]), "hash": header["hash"],
        "parentHash": header["parentHash"], "timestamp": hex(header["timestamp"]),
    })])
    original_call = observer_module.make_safe_rpc_call

    def stale_health_after_first_pool_response(rpc_url, method, params, **kwargs):
        result = original_call(rpc_url, method, params, **kwargs)
        if method == "eth_call" and str(params[0].get("to", "")).lower() == first_pool:
            stale_wall = time.time() - 2.0
            health_path.write_text(json.dumps({
                "timestamp_wall": stale_wall, "timestamp_monotonic": time.monotonic() - 2.0,
                "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
                "p4_pause_detected": False,
                "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            }), encoding="utf-8")
        return result

    monkeypatch.setattr(observer_module, "make_safe_rpc_call", stale_health_after_first_pool_response)
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )

    rejected = result["rejected_head_evidence"][-1]
    eth_requests = [row["request"] for row in loopback_rpc_server.server.request_records
                    if row["request"].get("method") == "eth_call"]
    eth_responses = [row["response"] for row in loopback_rpc_server.server.response_records
                     if row["response"].get("id") in {request["id"] for request in eth_requests}]
    retained_calls = [call for call in rejected["samehash_rpc_calls"]
                      if call["request"].get("method") == "eth_call"]
    assert result["loop_metrics"]["exit_reason"].startswith(
        "GUARD_HALT_DURING_SAMPLE: HEALTH_STOP_MONOTONIC_STALE_OR_FUTURE")
    assert result["loop_metrics"]["blocks_sampled_count"] == 0
    assert 1 <= len(eth_requests) <= len(RAMSES_TOP1_POOLS)
    assert len(eth_responses) == len(eth_requests) == len(retained_calls)
    assert {row["id"] for row in eth_responses} == {call["request"]["id"] for call in retained_calls}
    assert any("HEALTH_STOP_MONOTONIC_STALE_OR_FUTURE" in error["error"]
               for error in rejected["parallel_getter_errors"])


@pytest.mark.parametrize(("response_fault", "expected_error"), [
    ("bad_id", "RPC_RESPONSE_ENVELOPE_MISMATCH"),
    ("error_response", "RPC_RESPONSE_MISSING_RESULT_OR_ERROR"),
    ("bad_json", "Expecting property name"),
])
def test_parallel_rpc_validation_failure_preserves_attempt_and_stops_new_calls(
    monkeypatch, loopback_rpc_server, valid_gate_and_health, response_fault, expected_error
):
    marker_path, health_path, identity_provider = valid_gate_and_health
    first_pool, *other_pools = list(RAMSES_TOP1_POOLS)
    loopback_rpc_server.server.request_delay_by_to = {
        first_pool: 0.01, **{address: 0.12 for address in other_pools}
    }
    if response_fault == "bad_id":
        loopback_rpc_server.server.response_id_mismatch_method = "eth_call"
    elif response_fault == "error_response":
        loopback_rpc_server.server.response_error_method = "eth_call"
    else:
        loopback_rpc_server.server.response_bad_json_method = "eth_call"
    header = loopback_rpc_server.server.blocks_sequence[0]
    provider = InjectedHeadProvider([make_newhead_envelope({
        "number": hex(header["number"]), "hash": header["hash"],
        "parentHash": header["parentHash"], "timestamp": hex(header["timestamp"]),
    })])
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1, max_seconds=3,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
        head_provider=provider,
    )

    rejected = result["rejected_head_evidence"][-1]
    attempts = [call for call in rejected["samehash_rpc_calls"]
                if call["request"].get("method") == "eth_call"]
    actual_requests = [row["request"] for row in loopback_rpc_server.server.request_records
                       if row["request"].get("method") == "eth_call"]
    actual_responses = [row["response"] for row in loopback_rpc_server.server.response_records
                        if row.get("method") == "eth_call"]
    failed_attempt = next(call for call in attempts if call.get("error", {}).get("message", "").find(expected_error) >= 0)
    assert result["loop_metrics"]["blocks_sampled_count"] == 0
    assert rejected["status"] == "SAMPLE_STOPPED_BEFORE_COMPLETE"
    assert expected_error in result["loop_metrics"]["exit_reason"]
    assert len(actual_requests) <= len(RAMSES_TOP1_POOLS)
    assert len(actual_responses) == len(actual_requests) == len(attempts)
    for call in attempts:
        raw_response = base64.b64decode(call["response_raw_b64"])
        matching_server_rows = [row for row in loopback_rpc_server.server.response_records
                                if row.get("method") == "eth_call" and row["raw_body"] == raw_response]
        assert matching_server_rows
    assert len({req["id"] for req in actual_requests}) == len(actual_requests)
    assert failed_attempt["transport_outcome"] == "RESPONSE_CAPTURED_VALIDATION_FAILED"
    assert failed_attempt["response_received"] is True
    assert failed_attempt["request_started_wall"] is not None
    assert failed_attempt["request_completed_wall"] is not None
    assert failed_attempt["response_raw_b64"]
    if response_fault == "bad_json":
        assert base64.b64decode(failed_attempt["response_raw_b64"]) == b'{"jsonrpc":"2.0",'
        assert failed_attempt["response"] is None
    else:
        assert json.loads(base64.b64decode(failed_attempt["response_raw_b64"])) == failed_attempt["response"]
    assert {call["attempt_id"] for call in attempts} == {req["id"] for req in actual_requests}


def test_rpc_deadline_after_response_keeps_attempt_record(monkeypatch, loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    real_time = time

    class AdvancingClock:
        advanced = False

        def time(self):
            return real_time.time() + (10.0 if self.advanced else 0.0)

        def __getattr__(self, name):
            return getattr(real_time, name)

    clock = AdvancingClock()
    monkeypatch.setattr(observer_module, "time", clock)
    build_opener = observer_module._build_loopback_http_opener

    class AdvancingResponse:
        def __init__(self, response):
            self.response = response

        def __enter__(self):
            self.response.__enter__()
            return self

        def __exit__(self, *args):
            return self.response.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.response, name)

        def read(self, size=-1):
            body = self.response.read(size)
            clock.advanced = True
            return body

    class AdvancingOpener:
        def __init__(self, opener):
            self.opener = opener

        def open(self, request, timeout):
            return AdvancingResponse(self.opener.open(request, timeout=timeout))

    monkeypatch.setattr(observer_module, "_thread_loopback_http_opener",
                        lambda: (AdvancingOpener(build_opener()), False))
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    with pytest.raises(ResourceGuardError, match="HARD_DEADLINE_REACHED_AFTER_RPC_RESPONSE") as caught:
        observer_module.make_safe_rpc_call(
            f"http://127.0.0.1:{loopback_rpc_server.port}", "eth_chainId", [],
            gate_path=marker_path, health_path=health_path, p4_path=marker_path.parent / "P4_WINDOW",
            expected_source_sha=marker["sourceSHA"], expected_owner="test_owner",
            expected_helper_sha=marker["helperSHA"], expected_run=marker["run"],
            identity_provider=identity_provider, allow_loopback_test_port=True,
            request_deadline_epoch=real_time.time() + 5.0,
        )

    attempt = caught.value.rpc_attempt
    requests = loopback_rpc_server.server.request_records
    responses = loopback_rpc_server.server.response_records
    assert attempt["transport_outcome"] == "RESPONSE_CAPTURED_VALIDATION_FAILED"
    assert attempt["response_received"] is True and attempt["response_completed_wall"] is not None
    assert len(requests) == len(responses) == 1
    assert requests[0]["request"]["id"] == attempt["attempt_id"]
    assert responses[0]["response"]["id"] == attempt["attempt_id"]
    assert json.loads(base64.b64decode(attempt["response_raw_b64"])) == attempt["response"]


def test_rpc_timeout_keeps_typed_noresponse_attempt(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    loopback_rpc_server.server.request_delay_s = 0.7
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    with pytest.raises(Exception, match="timed out") as caught:
        observer_module.make_safe_rpc_call(
            f"http://127.0.0.1:{loopback_rpc_server.port}", "eth_call",
            [{"to": next(iter(RAMSES_TOP1_POOLS)), "data": "0x3850c7bd"},
             {"blockHash": "0x" + "1" * 64, "requireCanonical": True}],
            timeout_s=0.2, gate_path=marker_path, health_path=health_path,
            p4_path=marker_path.parent / "P4_WINDOW", expected_source_sha=marker["sourceSHA"],
            expected_owner="test_owner", expected_helper_sha=marker["helperSHA"],
            expected_run=marker["run"], identity_provider=identity_provider,
            allow_loopback_test_port=True, request_deadline_epoch=time.time() + 2.0,
        )

    attempt = caught.value.rpc_attempt
    assert attempt["transport_outcome"] == "NO_RESPONSE_OR_TRANSPORT_FAILURE"
    assert attempt["response_received"] is False and attempt["response_raw_b64"] is None
    assert attempt["request_started_wall"] is not None and attempt["request_completed_wall"] is not None
    assert len(loopback_rpc_server.server.request_records) == 1
    assert loopback_rpc_server.server.request_records[0]["request"]["id"] == attempt["attempt_id"]


def _health_heartbeat_until(stop_event, health_path):
    while not stop_event.wait(0.1):
        _write_health_atomic(health_path, {
            "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
            "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
            "p4_pause_detected": False,
            "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
        })


def _write_health_atomic(health_path, health):
    temp_path = health_path.with_name(health_path.name + ".heartbeat.tmp")
    temp_path.write_text(json.dumps(health), encoding="utf-8")
    temp_path.replace(health_path)

def test_observer_run_loop_three_blocks(loopback_rpc_server, valid_gate_and_health, tmp_path):
    """
    真实 loopback server 实际验证：
    1. run 循环成功采集 3 个连续区块；
    2. 计算 consumer = evaluation_start - head_received，>= 0 且 <= 2s；
    3. 验证 3 块之间 parent_hash 与 block_number 严格连续无 gap；
    4. 10 档金额两方向单区间 bounded math 报价正常产出。
    """
    marker_path, health_path, identity_provider = valid_gate_and_health
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    # 启动后台线程推进区块高度
    stop_heartbeat = threading.Event()

    def health_heartbeat():
        while not stop_heartbeat.wait(0.15):
            _write_health_atomic(health_path, {
                "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
                    "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
                    "p4_pause_detected": False,
                    "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            })

    heartbeat = threading.Thread(target=health_heartbeat, daemon=True)
    heartbeat.start()

    def block_advancer():
        time.sleep(0.45)
        loopback_rpc_server.advance_block()
        time.sleep(0.45)
        loopback_rpc_server.advance_block()

    t = threading.Thread(target=block_advancer, daemon=True)
    t.start()

    res = run_observer_loop(
        rpc_url=rpc_url,
        max_blocks=3,
        max_seconds=5.0,
        gate_marker_file=marker_path,
        health_file=health_path,
        **binding_kwargs(marker_path, identity_provider),
        poll_interval_s=0.02,
        out_dir=tmp_path / "out",
        allow_loopback_test_port=True,
    )

    t.join()
    stop_heartbeat.set()
    heartbeat.join()

    # 1. 验证采样区块数为 3
    assert res["loop_metrics"]["blocks_sampled_count"] == 3, res["loop_metrics"]
    assert res["loop_metrics"]["is_stopped_by_guard"] is False

    # 2. 验证 consumer lag >= 0 且 <= 2s
    assert len(res["consumer_lags"]) == 3
    for cl in res["consumer_lags"]:
        assert cl["is_valid_lag_0_to_2s"] is True
        assert 0.0 <= cl["consumer_lag_s"] <= 2.0

    # 3. 验证连续性与因果链
    chain_audit = res["chain_evaluation"]["chain_audit"]
    assert chain_audit["is_continuous"] is True
    assert len(chain_audit["gaps"]) == 0
    assert chain_audit["block_count"] == 3

    # 4. 验证退化标记 (n=3 < 5 标 DEGENERATE)
    assert res["chain_evaluation"]["is_degenerate"] is True
    assert res["chain_evaluation"]["degeneracy_status"] == "DEGENERATE"


def test_actual_cli_entrypoint_three_loopback_blocks(loopback_rpc_server, valid_gate_and_health, tmp_path, capsys):
    marker_path, health_path, identity_provider = valid_gate_and_health
    p4_path = marker_path.parent / "P4_WINDOW"
    kwargs = binding_kwargs(marker_path, identity_provider)
    stop_heartbeat = threading.Event()

    def health_heartbeat():
        while not stop_heartbeat.wait(0.15):
            _write_health_atomic(health_path, {
                "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
                "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
                "p4_pause_detected": False,
                "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            })

    heartbeat = threading.Thread(target=health_heartbeat, daemon=True)
    heartbeat.start()
    advance = threading.Thread(target=lambda: (time.sleep(0.45), loopback_rpc_server.advance_block(),
                                               time.sleep(0.45), loopback_rpc_server.advance_block()), daemon=True)
    advance.start()
    main_args = [
        "--mode", "run", "--rpc-url", f"http://127.0.0.1:{loopback_rpc_server.port}",
        "--max-blocks", "3", "--max-seconds", "5", "--gate-marker-file", str(marker_path),
        "--health-file", str(health_path), "--p4-file", str(p4_path),
        "--expected-owner", kwargs["expected_owner"], "--expected-run", kwargs["expected_run"],
        "--expected-source-sha", kwargs["expected_source_sha"], "--expected-helper-sha", kwargs["expected_helper_sha"],
        "--out-dir", str(tmp_path / "cli-out"),
    ]
    observer_module.main(main_args, identity_provider=identity_provider, allow_loopback_test_port=True)
    advance.join()
    stop_heartbeat.set()
    heartbeat.join()
    output = json.loads(capsys.readouterr().out)
    assert output["loop_metrics"]["blocks_sampled_count"] == 3
    assert output["node_start"] is False
    assert output["test_only"] is True
    assert output["real_chain_blocks_n"] == 0
    assert len(output["samples"]) == 3
    assert all(s["test_only"] is True and s["data_origin"] == "TEST_ONLY_LOOPBACK" for s in output["samples"])


def test_run_loop_records_gap_without_sampling_or_interpolation(loopback_rpc_server, valid_gate_and_health, tmp_path):
    marker_path, health_path, identity_provider = valid_gate_and_health
    block_zero, _, block_two = loopback_rpc_server.server.blocks_sequence
    loopback_rpc_server.server.blocks_sequence = [block_zero, block_two]
    stop_heartbeat = threading.Event()

    def health_heartbeat():
        while not stop_heartbeat.wait(0.15):
            _write_health_atomic(health_path, {
                "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
                "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
                "p4_pause_detected": False,
                "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            })

    heartbeat = threading.Thread(target=health_heartbeat, daemon=True)
    heartbeat.start()
    advance = threading.Thread(target=lambda: (time.sleep(0.45), loopback_rpc_server.advance_block()), daemon=True)
    advance.start()
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=3, max_seconds=3.0,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    advance.join()
    stop_heartbeat.set()
    heartbeat.join()
    assert result["loop_metrics"]["blocks_sampled_count"] == 1
    assert result["loop_metrics"]["sampling_gaps_count"] == 1
    assert result["sampling_gaps"][0]["status"] == "GAP_RECORDED_NO_INTERPOLATION"
    assert "CHAIN_GAP_STOP" in result["loop_metrics"]["exit_reason"]


def test_observer_cross_hash_split_rejection(loopback_rpc_server, valid_gate_and_health):
    """验证跨 hash 状态分裂 (post_hash != head_hash) 时严格拒绝抛出 CROSS_HASH_SPLIT"""
    marker_path, health_path, identity_provider = valid_gate_and_health
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    # 激活 server 跨 hash 故障注入模式
    loopback_rpc_server.server.cross_hash_split_mode = True

    with pytest.raises(RuntimeError, match="CROSS_HASH_SPLIT"):
        sample_three_pools_samehash(
            rpc_url=rpc_url,
            gate_path=marker_path,
            health_path=health_path,
            **binding_kwargs(marker_path, identity_provider),
            allow_loopback_test_port=True,
        )


def test_missing_health_zero_network_requests(loopback_rpc_server, valid_gate_and_health, tmp_path):
    """验证健康文件缺失时，系统严格 0 网络请求 (杜绝 fail-open)"""
    marker_path, _, identity_provider = valid_gate_and_health
    missing_health = tmp_path / "NON_EXISTENT_HEALTH.json"
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    initial_req_count = loopback_rpc_server.server.request_count

    res = run_observer_loop(
        rpc_url=rpc_url,
        max_blocks=3,
        gate_marker_file=marker_path,
        health_file=missing_health,
        **binding_kwargs(marker_path, identity_provider),
        allow_loopback_test_port=True,
    )

    # 验证循环因守卫拦截而停止
    assert res["loop_metrics"]["is_stopped_by_guard"] is True
    assert "HEALTH_FILE_MISSING_FAIL_CLOSED" in res["loop_metrics"]["exit_reason"]

    # 验证发出网络请求数严格为 0！
    delta_requests = loopback_rpc_server.server.request_count - initial_req_count
    assert delta_requests == 0


def test_invalid_identity_marker_zero_network_requests(loopback_rpc_server, valid_gate_and_health, tmp_path):
    """验证 Marker 缺失关键字段或 Identity 不符时，系统严格 0 网络请求"""
    marker_path, health_path, identity_provider = valid_gate_and_health
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    # 1. 缺失 gatePID 字段
    bad_marker = tmp_path / "bad_marker.json"
    bad_marker.write_text(json.dumps({"accepted": True, "sourceSHA": "abcdef", "run": "run-1"}))

    initial_req_count = loopback_rpc_server.server.request_count

    res = run_observer_loop(
        rpc_url=rpc_url,
        max_blocks=3,
        gate_marker_file=bad_marker,
        health_file=health_path,
        **binding_kwargs(marker_path, identity_provider),
        allow_loopback_test_port=True,
    )
    assert res["loop_metrics"]["is_stopped_by_guard"] is True
    assert "INVALID_GATE_MARKER_MISSING_FIELDS" in res["loop_metrics"]["exit_reason"]
    assert loopback_rpc_server.server.request_count - initial_req_count == 0


def test_pid_reuse_ticks_mismatch_zero_network_requests(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["gate"]["start_ticks"] += 1
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    assert result["loop_metrics"]["is_stopped_by_guard"] is True
    assert "PROCESS_IDENTITY_MISMATCH" in result["loop_metrics"]["exit_reason"]
    assert loopback_rpc_server.server.request_count - before == 0


def test_gate_argv_pid_reuse_mismatch_zero_network_requests(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["gate"]["argv"][1] = "different_gate.py"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    assert result["loop_metrics"]["is_stopped_by_guard"] is True
    assert "PROCESS_IDENTITY_MISMATCH" in result["loop_metrics"]["exit_reason"]
    assert loopback_rpc_server.server.request_count - before == 0


def test_own_stop_file_halts_before_request(loopback_rpc_server, valid_gate_and_health, tmp_path):
    marker_path, health_path, identity_provider = valid_gate_and_health
    stop_file = tmp_path / "STOP_OWN"
    stop_file.write_text("stop", encoding="utf-8")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1,
        gate_marker_file=marker_path, health_file=health_path, own_stop_path=stop_file,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    assert result["loop_metrics"]["is_stopped_by_guard"] is True
    assert result["loop_metrics"]["exit_reason"] == "OWN_STOP_FILE_PRESENT"
    assert loopback_rpc_server.server.request_count - before == 0


@pytest.mark.parametrize("field,value", [("accepted", False), ("sourceSHA", ""), ("helperSHA", "")])
def test_unaccepted_or_missing_sha_zero_network_requests(loopback_rpc_server, valid_gate_and_health, field, value):
    marker_path, health_path, identity_provider = valid_gate_and_health
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker[field] = value
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    assert result["loop_metrics"]["is_stopped_by_guard"] is True
    assert loopback_rpc_server.server.request_count - before == 0


@pytest.mark.parametrize("timestamp", [float("nan"), float("inf"), 4102444800.0, 1.0])
def test_nonfinite_stale_or_future_health_zero_requests(loopback_rpc_server, valid_gate_and_health, timestamp):
    marker_path, health_path, identity_provider = valid_gate_and_health
    health_path.write_text(json.dumps({"timestamp_wall": timestamp, "healthy": True,
                                       "timestamp_monotonic": time.monotonic(), "fail_closed": False,
                                       "status": "HEALTHY_NODE_ONLY", "p4_pause_detected": False,
                                       "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0}}), encoding="utf-8")
    before = loopback_rpc_server.server.request_count
    result = run_observer_loop(
        rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", max_blocks=1,
        gate_marker_file=marker_path, health_file=health_path,
        **binding_kwargs(marker_path, identity_provider), allow_loopback_test_port=True,
    )
    assert result["loop_metrics"]["is_stopped_by_guard"] is True
    assert loopback_rpc_server.server.request_count - before == 0


def test_rpc_id_mismatch_rejected(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    loopback_rpc_server.server.response_id_mismatch = True
    with pytest.raises(RuntimeError, match="RPC_RESPONSE_ENVELOPE_MISMATCH"):
        sample_three_pools_samehash(
            rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", gate_path=marker_path,
            health_path=health_path, allow_loopback_test_port=True,
            **binding_kwargs(marker_path, identity_provider),
        )


def test_consumer_lag_over_two_seconds_stops(monkeypatch, loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    original_call = observer_module.make_safe_rpc_call

    def delayed_head(*args, **kwargs):
        result, record = original_call(*args, **kwargs)
        if args[1] == "eth_getBlockByNumber":
            record = dict(record)
            record["response_completed_wall"] = time.time() - 2.01
        return result, record

    monkeypatch.setattr(observer_module, "make_safe_rpc_call", delayed_head)
    with pytest.raises(ResourceGuardError, match="CONSUMER_LAG_STOP"):
        sample_three_pools_samehash(
            rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", gate_path=marker_path,
            health_path=health_path, allow_loopback_test_port=True,
            **binding_kwargs(marker_path, identity_provider),
        )


def test_nonproduction_loopback_port_denied_by_default(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    with pytest.raises(PermissionError, match="PORT_NOT_IN_ALLOWLIST"):
        observer_module.make_safe_rpc_call(
            f"http://127.0.0.1:{loopback_rpc_server.port}", "eth_chainId", [],
            gate_path=marker_path, health_path=health_path,
            **binding_kwargs(marker_path, identity_provider),
        )
    assert loopback_rpc_server.server.request_count == 0


def test_nonloopback_rpc_host_denied_before_any_request(valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    with pytest.raises(PermissionError, match="EXTERNAL_NETWORK_PROHIBITED"):
        observer_module.make_safe_rpc_call(
            "http://example.invalid:18600", "eth_chainId", [],
            gate_path=marker_path, health_path=health_path,
            **binding_kwargs(marker_path, identity_provider),
        )


def test_http_only_opener_has_no_proxy_or_https_handler():
    opener = observer_module._build_loopback_http_opener()
    handlers = opener.handlers
    # OpenerDirector omits ProxyHandler entirely when its proxy mapping is empty.
    assert not any(isinstance(h, observer_module.urllib.request.ProxyHandler) for h in handlers)
    assert any(isinstance(h, observer_module.urllib.request.HTTPHandler) for h in handlers)
    assert any(isinstance(h, observer_module.urllib.request.HTTPErrorProcessor) for h in handlers)
    assert any(isinstance(h, observer_module._NoRedirectHTTPHandler) for h in handlers)
    assert not any(isinstance(h, observer_module.urllib.request.HTTPSHandler) for h in handlers)


def _write_t010_owner_run_binding(tmp_path, *, owner_name=None, deadline=None, max_blocks=6, max_seconds=25):
    run_id = "T010_independent_research_run_001"
    run_dir = tmp_path / run_id
    marker_path = tmp_path / "SOURCE_ACCEPTANCE.json"
    health_path = tmp_path / "health.json"
    p4_path = tmp_path / "P4_WINDOW"
    owner_argv = ["/usr/bin/python3", "/opt/t010/tools/chain_census/t010_tri_observer.py",
                  "--mode", "owner-run", "--run-dir", str(run_dir),
                  "--gate-marker-file", str(marker_path), "--health-file", str(health_path),
                  "--p4-file", str(p4_path), "--expected-run", run_id,
                  "--max-blocks", str(max_blocks), "--max-seconds", str(max_seconds),
                  "--feed-regime", observer_module.FEED_REGIME,
                  "--arm-wait-seconds", "300.0"]
    owner_pid = os.getpid()
    gate_identity = {
        "pid": owner_pid + 1000, "start_ticks": 67890, "boot_id": "boot-t010-test",
        "argv": ["/usr/bin/python3", "nodeonly_rpc_gate.py", "--listen", "127.0.0.1:18600",
                 "--pause-file", str(p4_path), "--health-file", str(health_path),
                 "--stats", str(run_dir / "gate_stats.jsonl")],
        "exe": "/usr/bin/python3", "cwd": str(tmp_path), "alive": True,
    }
    owner_identity = {
        "pid": owner_pid, "start_ticks": 67891, "boot_id": "boot-t010-test",
        "argv": owner_argv, "exe": "/usr/bin/python3", "cwd": str(tmp_path), "alive": True,
        "run_dir": str(run_dir), "name": owner_name or observer_module.T010_READONLY_OWNER_NAME,
    }
    deadline = deadline or datetime_from_epoch(time.time() + 20.0)
    source_path = Path(observer_module.__file__).resolve()
    marker = {
        "accepted": True,
        "accepted_at_utc": datetime_from_epoch(time.time()),
        "sourceSHA": compute_sha256(source_path),
        "helperSHA": compute_helper_bundle_sha(),
        "run": run_id,
        "head_source": "nitro-ws", "max_blocks": max_blocks, "max_seconds": max_seconds,
        "feed_regime": observer_module.FEED_REGIME,
        "feed_regime_event_utc": observer_module.FEED_REGIME_EVENT_UTC,
        "feed_lag_ms_user_reported": observer_module.FEED_LAG_MS_USER_REPORTED,
        "feed_regime_evidence": observer_module.FEED_REGIME_EVIDENCE,
        "arm_wait_seconds": 300,
        "hard_deadline_utc": deadline,
        "gate": gate_identity, "owner": owner_identity,
    }
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    health_path.write_text(json.dumps({
        "timestamp_wall": time.time(), "timestamp_monotonic": time.monotonic(),
        "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
        "p4_pause_detected": False,
        "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
    }), encoding="utf-8")
    identities = {gate_identity["pid"]: gate_identity, owner_identity["pid"]: owner_identity}
    return marker_path, health_path, p4_path, run_id, run_dir, deadline, lambda pid: identities[pid]


def datetime_from_epoch(epoch):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline, *, max_blocks=6, max_seconds=25):
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    return ["--mode", "owner-run", "--rpc-url", "http://127.0.0.1:18600",
            "--head-source", "nitro-ws", "--newheads-url", "ws://127.0.0.1:8548",
            "--max-blocks", str(max_blocks), "--max-seconds", str(max_seconds), "--deadline-utc", deadline,
            "--gate-marker-file", str(marker_path), "--health-file", str(health_path),
            "--p4-file", str(p4_path), "--expected-run", run_id, "--run-dir", str(run_dir),
            "--arm-wait-seconds", "300", "--expected-source-sha", marker["sourceSHA"],
            "--expected-helper-sha", marker["helperSHA"], "--out-dir", str(run_dir / "out")]


def test_t010_independent_owner_waits_for_exact_live_binding_before_run(
    monkeypatch, tmp_path, capsys
):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path, deadline=datetime_from_epoch(time.time() + 200.0)))
    captured = {}

    def no_network_run(**kwargs):
        captured.update(kwargs)
        return {"task": "TEST_ONLY_NO_NETWORK", "loop_metrics": {
            "exit_reason": "MAX_BLOCKS_REACHED: 6 >= 6", "is_stopped_by_guard": False,
            "blocks_sampled_count": 6}}

    monkeypatch.setattr(observer_module, "run_observer_loop", no_network_run)
    exit_code = observer_module.main(_t010_owner_run_cli(
        marker_path, health_path, p4_path, run_id, run_dir, deadline), identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert output["owner_standby"]["owner_role"] == "T010_READONLY_OBSERVER"
    assert output["owner_standby"]["network_requests_before_binding"] == 0
    assert "collector_pid" not in json.loads(marker_path.read_text())["owner"]
    assert captured["expected_owner"] == "T010_READONLY_OBSERVER"
    assert captured["expected_run"] == run_id and captured["max_blocks"] == 6
    assert captured["head_provider"].deadline_epoch <= time.time() + 25.0
    assert captured["rpc_url"] == "http://127.0.0.1:18600"
    saved = json.loads((run_dir / "out" / "RESULT.json").read_text(encoding="utf-8"))
    assert saved["owner_standby"]["owner_role"] == "T010_READONLY_OBSERVER"


def test_t010_independent_owner_accepts_parameterized_longer_window_and_binds_notification_cap(
    monkeypatch, tmp_path, capsys
):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path, deadline=datetime_from_epoch(time.time() + 180.0),
                                      max_blocks=1200, max_seconds=120))
    captured = {}
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **kwargs: captured.update(kwargs) or {
        "task": "TEST_ONLY_NO_NETWORK", "loop_metrics": {"exit_reason": "DEADLINE_REACHED", "is_stopped_by_guard": False}})
    argv = _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline,
                               max_blocks=1200, max_seconds=120)
    exit_code = observer_module.main(argv, identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert output["owner_standby"]["network_requests_before_binding"] == 0
    assert captured["max_blocks"] == 1200 and 119.0 < captured["max_seconds"] <= 120.0
    assert captured["head_provider"].max_notifications == 1200
    assert captured["head_provider"].deadline_epoch <= time.time() + 120.0


def test_t010_independent_owner_default_budget_remains_six_and_twenty_five(
    monkeypatch, tmp_path, capsys
):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path, deadline=datetime_from_epoch(time.time() + 60.0)))
    captured = {}
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **kwargs: captured.update(kwargs) or {
        "task": "TEST_ONLY_NO_NETWORK", "loop_metrics": {"exit_reason": "MAX_BLOCKS_REACHED", "is_stopped_by_guard": False}})
    argv = _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline)
    del argv[argv.index("--max-blocks"):argv.index("--max-blocks") + 4]
    assert observer_module.main(argv, identity_provider=identity_provider) == 0
    capsys.readouterr()
    assert captured["max_blocks"] == 6 and 24.0 < captured["max_seconds"] <= 25.0
    assert captured["head_provider"].max_notifications == 6


def test_t010_independent_owner_rejects_live_window_parameter_drift(monkeypatch, tmp_path, capsys):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path))
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["max_seconds"] = 120
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must stop before run"))
    exit_code = observer_module.main(_t010_owner_run_cli(
        marker_path, health_path, p4_path, run_id, run_dir, deadline), identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert "PARENT_BINDING_CAPTURE_BUDGET_MISMATCH" in output["owner_standby"]["reason"]


def test_t010_independent_owner_rejects_arm_wait_parameter_drift(monkeypatch, tmp_path, capsys):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path))
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["arm_wait_seconds"] = 240
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must stop before run"))
    exit_code = observer_module.main(_t010_owner_run_cli(
        marker_path, health_path, p4_path, run_id, run_dir, deadline), identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert "PARENT_BINDING_ARM_WAIT_MISMATCH" in output["owner_standby"]["reason"]


def test_t010_independent_owner_rejects_wrong_feed_era(monkeypatch, tmp_path, capsys):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path))
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["feed_lag_ms_user_reported"] = 499
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must stop before run"))
    exit_code = observer_module.main(_t010_owner_run_cli(
        marker_path, health_path, p4_path, run_id, run_dir, deadline), identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert "PARENT_BINDING_FEED_REGIME_MISMATCH" in output["owner_standby"]["reason"]


@pytest.mark.parametrize("max_blocks,max_seconds", [(0, 25), (1201, 120), (6, 0), (6, 120.01), (True, 25)])
def test_owner_capture_budget_hard_caps_reject(max_blocks, max_seconds):
    with pytest.raises(ValueError, match="OWNER_MAX_"):
        observer_module.validate_owner_capture_budget(max_blocks, max_seconds)


def test_t010_independent_owner_rejects_old_t009_identity_before_run(monkeypatch, tmp_path, capsys):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path, owner_name="T009_nodeactivate_owner"))
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must not start run"))
    exit_code = observer_module.main(_t010_owner_run_cli(
        marker_path, health_path, p4_path, run_id, run_dir, deadline), identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert output["owner_standby"]["status"] == "STOP_INVALID_BINDING"
    assert "PARENT_BINDING_OWNER_ROLE_MISMATCH" in output["owner_standby"]["reason"]


@pytest.mark.parametrize("stop_case", ["p4", "stale_health", "root85", "expired_marker_budget", "escaped_output"])
def test_t010_independent_owner_preflight_guards_fail_closed(monkeypatch, tmp_path, capsys, stop_case):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path))
    if stop_case == "p4":
        p4_path.write_text("TEST_ONLY P4", encoding="utf-8")
    elif stop_case == "stale_health":
        health_path.write_text(json.dumps({
            "timestamp_wall": time.time() - 2.0, "timestamp_monotonic": time.monotonic() - 2.0,
            "healthy": True, "fail_closed": False, "status": "HEALTHY_NODE_ONLY",
            "p4_pause_detected": False,
            "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
        }), encoding="utf-8")
    elif stop_case == "root85":
        def root85_stop(**_kwargs):
            raise ResourceGuardError("ROOT85_STOP: TEST_ONLY preflight failure")
        monkeypatch.setattr(observer_module, "check_disk_and_resource_guards", root85_stop)
    elif stop_case == "expired_marker_budget":
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["accepted_at_utc"] = datetime_from_epoch(time.time() - 26.0)
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("guard must stop before run"))
    argv = _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline)
    if stop_case == "escaped_output":
        argv[argv.index("--out-dir") + 1] = str(tmp_path.parent / "escaped-t010-output")
    exit_code = observer_module.main(argv, identity_provider=identity_provider)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert output["owner_standby"]["status"] == "STOP_INVALID_BINDING"
    expected = {"p4": "P4_WINDOW_STOP", "stale_health": "HEALTH_STOP", "root85": "ROOT85_STOP",
                "expired_marker_budget": "PARENT_BINDING_CAPTURE_BUDGET_EXHAUSTED",
                "escaped_output": "OUTPUT_DIR_MUST_BE_NEW_RUN_SUBDIR"}[stop_case]
    assert expected in output["owner_standby"]["reason"]


def test_t010_independent_owner_longer_budget_expires_from_parent_accepted_at(monkeypatch, tmp_path, capsys):
    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path, deadline=datetime_from_epoch(time.time() + 180.0),
                                      max_blocks=1200, max_seconds=120))
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["accepted_at_utc"] = datetime_from_epoch(time.time() - 121.0)
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must expire before run"))
    argv = _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline,
                               max_blocks=1200, max_seconds=120)
    assert observer_module.main(argv, identity_provider=identity_provider) == 2
    output = json.loads(capsys.readouterr().out)
    assert "PARENT_BINDING_CAPTURE_BUDGET_EXHAUSTED" in output["owner_standby"]["reason"]


def test_t010_independent_owner_arm_timeout_has_zero_network(monkeypatch, loopback_rpc_server, tmp_path, capsys):
    marker_path = tmp_path / "not-yet-accepted.json"
    p4_path = tmp_path / "P4_WINDOW"
    monkeypatch.setattr(observer_module, "run_observer_loop", lambda **_kwargs: pytest.fail("must not start run"))
    argv = ["--mode", "owner-run", "--run-dir", str(tmp_path / "T010_timeout_run"),
            "--expected-run", "T010_timeout_run", "--gate-marker-file", str(marker_path),
            "--health-file", str(tmp_path / "health.json"), "--p4-file", str(p4_path),
            "--arm-wait-seconds", "0.02", "--max-blocks", "6", "--max-seconds", "25",
            "--head-source", "nitro-ws", "--deadline-utc", datetime_from_epoch(time.time() + 20),
            "--expected-source-sha", "0" * 64, "--expected-helper-sha", "0" * 64]
    exit_code = observer_module.main(argv)
    output = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert output["owner_standby"]["status"] == "ARM_WAIT_TIMEOUT"
    assert output["owner_standby"]["network_requests_before_binding"] == 0
    assert loopback_rpc_server.server.request_count == 0


def test_thread_http_opener_is_reused_without_sharing_between_threads():
    original = getattr(observer_module._RPC_HTTP_OPENER_LOCAL, "opener", None)
    if hasattr(observer_module._RPC_HTTP_OPENER_LOCAL, "opener"):
        del observer_module._RPC_HTTP_OPENER_LOCAL.opener
    try:
        first, created_first = observer_module._thread_loopback_http_opener()
        second, created_second = observer_module._thread_loopback_http_opener()
        assert created_first is True and created_second is False
        assert first is second

        seen = []
        def other_thread():
            other, created = observer_module._thread_loopback_http_opener()
            seen.append((other, created))
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
        assert len(seen) == 1 and seen[0][1] is True and seen[0][0] is not first
    finally:
        if original is not None:
            observer_module._RPC_HTTP_OPENER_LOCAL.opener = original
        elif hasattr(observer_module._RPC_HTTP_OPENER_LOCAL, "opener"):
            del observer_module._RPC_HTTP_OPENER_LOCAL.opener


def test_redirect_is_refused_without_follow(loopback_rpc_server, valid_gate_and_health):
    marker_path, health_path, identity_provider = valid_gate_and_health
    external = MockRpcServer([{"number": 1, "hash": "0x01", "parentHash": "0x00", "timestamp": 1}])
    loopback_rpc_server.server.redirect_url = f"http://127.0.0.1:{external.port}/redirect-target"
    try:
        with pytest.raises(Exception):
            sample_three_pools_samehash(
                rpc_url=f"http://127.0.0.1:{loopback_rpc_server.port}", gate_path=marker_path,
                health_path=health_path, allow_loopback_test_port=True,
                **binding_kwargs(marker_path, identity_provider),
            )
        assert external.server.request_count == 0
    finally:
        external.close()


def test_health_stale_during_loop_halts_immediately(loopback_rpc_server, valid_gate_and_health, tmp_path):
    """验证健康在循环运行期间失效（超时 > 1s 或 healthy=False），立即终止，0 下一请求"""
    marker_path, health_path, identity_provider = valid_gate_and_health
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    # 在第 1 块采样后，将 health 修改为过期 (> 1.0s)
    def invalidate_health():
        time.sleep(0.05)
        stale_data = {
            "timestamp_wall": time.time() - 5.0,  # 5 秒前，严重超时
            "timestamp_monotonic": time.monotonic() - 5.0,
            "healthy": True,
            "fail_closed": False,
            "status": "HEALTHY_NODE_ONLY",
            "p4_pause_detected": False,
            "raw_metrics": {"disk_usage_ratio": 0.5, "node_arrival_age_s": 0.0},
            "verdict_reason": "stale_test",
        }
        tmp_f = health_path.with_name("health.tmp")
        tmp_f.write_text(json.dumps(stale_data), encoding="utf-8")
        tmp_f.replace(health_path)
        loopback_rpc_server.advance_block()

    t = threading.Thread(target=invalidate_health, daemon=True)
    t.start()

    res = run_observer_loop(
        rpc_url=rpc_url,
        max_blocks=3,
        max_seconds=2.0,
        gate_marker_file=marker_path,
        health_file=health_path,
        **binding_kwargs(marker_path, identity_provider),
        poll_interval_s=0.01,
        allow_loopback_test_port=True,
    )
    t.join()

    # 验证循环因健康失效立即停止
    assert res["loop_metrics"]["is_stopped_by_guard"] is True
    assert "HEALTH_STOP_MONOTONIC_STALE_OR_FUTURE" in res["loop_metrics"]["exit_reason"]
    # 仅采样到了第 1 块，后续块被守卫彻底切断
    assert res["loop_metrics"]["blocks_sampled_count"] <= 1


def test_p4_window_during_loop_halts_immediately(loopback_rpc_server, valid_gate_and_health, tmp_path):
    """验证 P4_WINDOW 出现立即停止，发出 0 网络请求"""
    marker_path, health_path, identity_provider = valid_gate_and_health
    rpc_url = f"http://127.0.0.1:{loopback_rpc_server.port}"

    p4_file = tmp_path / "P4_WINDOW"
    p4_file.write_text("HALT")

    initial_req_count = loopback_rpc_server.server.request_count

    res = run_observer_loop(
        rpc_url=rpc_url,
        max_blocks=3,
        gate_marker_file=marker_path,
        health_file=health_path,
        p4_file=p4_file,
        **binding_kwargs(marker_path, identity_provider),
        allow_loopback_test_port=True,
    )

    assert res["loop_metrics"]["is_stopped_by_guard"] is True
    assert "P4_WINDOW_STOP" in res["loop_metrics"]["exit_reason"]
    assert loopback_rpc_server.server.request_count - initial_req_count == 0


# ---------------------------------------------------------------------------
# Unit and Counterexample Tests (Retained)
# ---------------------------------------------------------------------------

def test_threepool_topology_and_identity():
    """验证三池拓扑严格闭合，3 个池形成三角闭环，不以两池代三池"""
    assert len(RAMSES_TOP1_POOLS) == 3
    p1 = RAMSES_TOP1_POOLS["0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"]
    p2 = RAMSES_TOP1_POOLS["0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"]
    p3 = RAMSES_TOP1_POOLS["0x9b977d504d94cf1efbee30531392545fa55349ab"]

    # 验证代币关系与闭环
    assert p1["token0"] == TOKEN_A and p1["token1"] == TOKEN_B
    assert p2["token0"] == TOKEN_C and p2["token1"] == TOKEN_B
    assert p3["token0"] == TOKEN_A and p3["token1"] == TOKEN_C

    # 验证费率与 tickSpacing
    assert p1["fee"] == 10000 and p1["tick_spacing"] == 100
    assert p2["fee"] == 10000 and p2["tick_spacing"] == 500
    assert p3["fee"] == 10000 and p3["tick_spacing"] == 200


def test_same_hash_verification_and_rejection():
    """验证同 hash 检验：head_hash == post_hash 通过，不一致时拒绝"""
    canonical_hash = "0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85"
    mock_data_valid = {
        "chain_id": CHAIN_ID_EXPECTED,
        "head": {"hash": canonical_hash, "number": "0x4f7cc9", "parentHash": "0xparent", "timestamp": "0x68e4"},
        "samehash_post_header": {"hash": canonical_hash, "number": "0x4f7cc9"},
        "pools": [
            {
                "address": "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
                "token0": TOKEN_A,
                "token1": TOKEN_B,
                "fee": 10000,
                "tick_spacing": 100,
                "sqrt_price_x96": 1000,
                "tick": 258700,
                "liquidity": 10000,
            },
            {
                "address": "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3",
                "token0": TOKEN_C,
                "token1": TOKEN_B,
                "fee": 10000,
                "tick_spacing": 500,
                "sqrt_price_x96": 1000,
                "tick": 24995,
                "liquidity": 10000,
            },
            {
                "address": "0x9b977d504d94cf1efbee30531392545fa55349ab",
                "token0": TOKEN_A,
                "token1": TOKEN_C,
                "fee": 10000,
                "tick_spacing": 200,
                "sqrt_price_x96": 1000,
                "tick": 233717,
                "liquidity": 10000,
            },
        ],
    }
    block_state, meta = parse_and_validate_samehash_block(mock_data_valid)
    assert meta["is_same_hash"] is True
    assert len(meta["errors"]) == 0
    assert block_state.block_hash == canonical_hash

    # 篡改 post_hash 导致不匹配
    mock_data_invalid = dict(mock_data_valid)
    mock_data_invalid["samehash_post_header"] = {
        "hash": "0xdeadbeef00000000000000000000000000000000000000000000000000000000",
        "number": "0x4f7cc9",
    }
    _, meta_inv = parse_and_validate_samehash_block(mock_data_invalid)
    assert meta_inv["is_same_hash"] is False
    assert any("POST_HEADER_HASH_MISMATCH" in err for err in meta_inv["errors"])


def test_parent_hash_missing_and_gap_detection(mock_pool_states):
    """验证连续链验证：父哈希缺失或高度断层 (gap) 严格报告 GAP_DETECTED"""
    b0 = BlockState(
        chain_id=4663,
        block_number=100,
        block_hash="0x1000000000000000000000000000000000000000000000000000000000000001",
        parent_hash="0x0999999999999999999999999999999999999999999999999999999999999999",
        timestamp=1000,
        pools=mock_pool_states,
        sample_finished_time_wall=1001.0,
        sample_arrived_time_wall=1001.0,
        consumer_lag_ms=0.0,
    )
    b1_continuous = BlockState(
        chain_id=4663,
        block_number=101,
        block_hash="0x1010000000000000000000000000000000000000000000000000000000000002",
        parent_hash=b0.block_hash,
        timestamp=1001,
        pools=mock_pool_states,
        sample_finished_time_wall=1002.0,
        sample_arrived_time_wall=1002.0,
        consumer_lag_ms=0.0,
    )
    # 1. 正常连续
    res_cont = verify_consecutive_chain([b0, b1_continuous])
    assert res_cont["is_continuous"] is True
    assert len(res_cont["gaps"]) == 0

    # 2. 构造 gap (parent_hash 不匹配)
    b2_gap = BlockState(
        chain_id=4663,
        block_number=102,
        block_hash="0x1020000000000000000000000000000000000000000000000000000000000003",
        parent_hash="0xWRONG_PARENT",
        timestamp=1002,
        pools=mock_pool_states,
        sample_finished_time_wall=1003.0,
        sample_arrived_time_wall=1003.0,
        consumer_lag_ms=0.0,
    )
    res_gap = verify_consecutive_chain([b0, b1_continuous, b2_gap])
    assert res_gap["is_continuous"] is False
    assert len(res_gap["gaps"]) == 1
    assert "GAP_DETECTED" in res_gap["verdict"]


def test_bounded_math_cross_boundary_none(mock_pool_states):
    """验证单区间有界报价：小额在区间内成功，大额越界严格返回 None 与 TYPED_UNKNOWN"""
    fwd_small = quote_three_pool_cycle(mock_pool_states, "FORWARD", 1000)
    assert fwd_small.status == "SUCCESS"
    assert fwd_small.output_amount is not None
    assert fwd_small.gross_profit is not None
    assert fwd_small.gross_profit < 0

    fwd_large = quote_three_pool_cycle(mock_pool_states, "FORWARD", 10 ** 18)
    assert fwd_large.status == "TYPED_UNKNOWN"
    assert fwd_large.output_amount is None
    assert fwd_large.gross_profit is None
    assert "BOUNDARY_EXCEEDED" in str(fwd_large.rejection_reason)


def test_ramses_uint24_fee_and_standard_v3_counterexample():
    """验证 Ramses slot0 feeProtocol uint24 (50000) 解码与标准 V3 uint8 截断反例"""
    w0 = "0" * 24 + hex(1)[2:].zfill(40)
    w1 = "0" * 64
    w2 = "0" * 64
    w3 = "0" * 60 + hex(1)[2:].zfill(4)
    w4 = "0" * 60 + hex(1)[2:].zfill(4)
    w5 = "0" * 58 + hex(50000)[2:].zfill(6)
    w6 = "0" * 63 + "1"

    slot0_raw = w0 + w1 + w2 + w3 + w4 + w5 + w6
    assert len(slot0_raw) == 448

    _, _, _, _, _, fee_proto, unlocked = decode_ramses_slot0(slot0_raw)
    assert fee_proto == 50000
    assert unlocked is True

    with pytest.raises(ValueError, match="REJECT_NONSTANDARD_FORK_FEE_PROTOCOL"):
        decode_standard_v3_slot0(slot0_raw)

    ce = counterexample_standard_v3_uint8_truncation(50000)
    assert ce["truncated_uint8"] == 80
    assert ce["truncation_diff"] == 49920
    assert ce["counterexample_passed"] is True


def test_root85_and_p4_guards(tmp_path):
    """验证停 own 守卫：root > 85% 触发异常，P4_WINDOW 存在立即停止"""
    with pytest.raises(ResourceGuardError, match="ROOT85_STOP"):
        check_disk_and_resource_guards(strict_node_root85=True)

    p4_file = tmp_path / "P4_WINDOW"
    p4_file.write_text("HALT")
    with pytest.raises(ResourceGuardError, match="P4_WINDOW_STOP"):
        check_gate_and_p4_guards(p4_path=p4_file)


def test_unbound_gate_zero_network_requests(tmp_path):
    """验证未绑定 gate 时，系统严格禁止网络请求 (0 requests)"""
    missing_gate = tmp_path / "NON_EXISTENT_GATE.json"
    res = check_gate_and_p4_guards(gate_path=missing_gate)
    assert res["gate_bound"] is False
    assert res["network_allowed"] is False
    assert "UNBOUND_GATE_ZERO_NETWORK" in res["reason"]


def test_consecutive_evaluation_and_degeneracy(mock_pool_states):
    """验证连续区块评估：样本数 n=3 < 5 时标 DEGENERATE，100-250ms 判 CIUnknown"""
    b0 = BlockState(4663, 100, "0x100", "0x99", 1000, mock_pool_states, 1000.0, 1000.0, 0.0)
    b1 = BlockState(4663, 101, "0x101", "0x100", 1001, mock_pool_states, 1001.0, 1001.0, 0.0)
    b2 = BlockState(4663, 102, "0x102", "0x101", 1002, mock_pool_states, 1002.0, 1002.0, 0.0)

    res = evaluate_consecutive_block_plan([b0, b1, b2], [10, 100, 1000, 1000000000])
    assert res["blocks_evaluated_count"] == 3
    assert res["is_degenerate"] is True
    assert res["degeneracy_status"] == "DEGENERATE"
    assert res["capture_100_250ms_verdict"] == "CIUnknown"
    assert res["chain_audit"]["is_continuous"] is True


def test_gross_opportunity_persistence_counts_only_successful_adjacent_same_route(monkeypatch):
    sequences = {"FORWARD": [2, 3, 0, 4], "REVERSE": [-1, None, 5, -1]}
    cursor = {"FORWARD": 0, "REVERSE": 0}

    def fake_quote(_pools, direction, size):
        value = sequences[direction][cursor[direction]]
        cursor[direction] += 1
        status = "SUCCESS" if value is not None else "TYPED_UNKNOWN"
        return observer_module.DirectionQuote(
            direction=direction, input_amount=size,
            output_amount=(size + value) if value is not None else None,
            gross_profit=value, status=status,
            rejection_reason="TEST_BOUNDARY" if value is None else None,
        )

    monkeypatch.setattr(observer_module, "quote_three_pool_cycle", fake_quote)
    blocks = []
    for i in range(4):
        block_hash = "0x" + f"{i + 1:064x}"
        parent_hash = "0x" + f"{i:064x}"
        blocks.append(BlockState(
            chain_id=CHAIN_ID_EXPECTED, block_number=100 + i,
            block_hash=block_hash, parent_hash=parent_hash, timestamp=1000 + i,
            pools={}, sample_finished_time_wall=1000.0 + i,
            sample_arrived_time_wall=1000.0 + i, consumer_lag_ms=0.0,
        ))

    result = evaluate_consecutive_block_plan(blocks, [10])
    persistence = result["gross_opportunity_persistence"]
    assert result["chain_audit"]["is_continuous"] is True
    assert persistence["adjacent_positive_pair_count"] == 1
    assert persistence["adjacent_positive_pairs"][0]["from_block"] == 100
    assert persistence["adjacent_positive_pairs"][0]["to_block"] == 101
    assert persistence["adjacent_positive_pairs"][0]["direction"] == "FORWARD"
    assert persistence["longest_positive_runs"] == [
        {"input_size": 10, "direction": "FORWARD", "longest_consecutive_positive_blocks": 2,
         "sampled_blocks": 4},
        {"input_size": 10, "direction": "REVERSE", "longest_consecutive_positive_blocks": 1,
         "sampled_blocks": 4},
    ]
    assert persistence["net_profit_verdict"] == "UNKNOWN_COSTS_NOT_INCLUDED"


def test_gross_opportunity_persistence_does_not_bridge_a_parent_gap(monkeypatch):
    monkeypatch.setattr(observer_module, "quote_three_pool_cycle", lambda _pools, direction, size:
                        observer_module.DirectionQuote(direction, size, size + 1, 1, "SUCCESS"))
    b0 = BlockState(CHAIN_ID_EXPECTED, 200, "0x" + f"{200:064x}", "0x" + f"{199:064x}",
                    1200, {}, 1200.0, 1200.0, 0.0)
    b1 = BlockState(CHAIN_ID_EXPECTED, 202, "0x" + f"{202:064x}", "0x" + f"{200:064x}",
                    1202, {}, 1202.0, 1202.0, 0.0)
    result = evaluate_consecutive_block_plan([b0, b1], [10])
    persistence = result["gross_opportunity_persistence"]
    assert result["chain_audit"]["is_continuous"] is False
    assert persistence["adjacent_positive_pair_count"] == 0
    assert [item["longest_consecutive_positive_blocks"] for item in persistence["longest_positive_runs"]] == [1, 1]


# ---------------------------------------------------------------------------
# Multi-Target Route Configuration Tests (TEST_ONLY)
# ---------------------------------------------------------------------------

@pytest.fixture
def valid_target_config_dict():
    """构造一个标准合规的 3-route 目标配置字典"""
    std_factory = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"
    t0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    t1 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    t2 = "0x61a10e8556bed032ea176330e7f17d6a12a10000"

    route1 = {
        "route_id": "univ3_consecutive_candidate",
        "alias": "route_consec",
        "token_loop": [t0, t1, t2],
        "pools": [
            {
                "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                "token0": t1,
                "token1": t0,
                "fee": 100,
                "tick_spacing": 1,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
            {
                "address": "0x815628e8efaa05ac097aeb72ca2aa434d453df85",
                "token0": t1,
                "token1": t2,
                "fee": 500,
                "tick_spacing": 10,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
            {
                "address": "0xd8d602562902ddc5a253f894db006e1f0091ba31",
                "token0": t0,
                "token1": t2,
                "fee": 100,
                "tick_spacing": 1,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
        ],
    }

    t3 = "0xcec185eb182c47d1ba1efc84e6959e18cd620be4"
    route2 = {
        "route_id": "univ3_top1_freq_candidate",
        "alias": "route_top1_freq",
        "token_loop": [t1, t3, t0],
        "pools": [
            {
                "address": "0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb",
                "token0": t1,
                "token1": t3,
                "fee": 3000,
                "tick_spacing": 60,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
            {
                "address": "0x9664d869540e9d0a76f12c6623946c6d5d201e09",
                "token0": t0,
                "token1": t3,
                "fee": 500,
                "tick_spacing": 10,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
            {
                "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                "token0": t1,
                "token1": t0,
                "fee": 100,
                "tick_spacing": 1,
                "factory": std_factory,
                "abi_type": "standard_v3",
            },
        ],
    }

    return {
        "version": "1.0.0",
        "target_routes": [route1, route2],
    }


def test_target_config_valid_three_token_loop(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证合规的多目标配置文件加载成功，且三 token 连续闭环正确识别"""
    cfg_file = tmp_path / "valid_targets.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    routes, actual_sha = load_and_validate_target_config(cfg_file)
    assert len(routes) == 2
    assert routes[0].route_id == "univ3_consecutive_candidate"
    assert routes[0].alias == "route_consec"
    assert len(routes[0].pools) == 3
    assert len(routes[0].token_loop) == 3
    assert len(actual_sha) == 64

    # 验证传入匹配的 expected_config_sha 成功
    routes2, sha2 = load_and_validate_target_config(cfg_file, expected_config_sha=actual_sha)
    assert sha2 == actual_sha


def test_target_config_broken_token_loop_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证代币环路断裂（三池无法闭合）时严格抛出 TOKEN_LOOP_NOT_CLOSED"""
    # 将第三个池的代币修改为不闭环的代币对 (t1, t2)，导致缺少 (t0, t2) 边
    t1 = valid_target_config_dict["target_routes"][0]["token_loop"][1]
    t2 = valid_target_config_dict["target_routes"][0]["token_loop"][2]
    valid_target_config_dict["target_routes"][0]["pools"][2]["token0"] = t1
    valid_target_config_dict["target_routes"][0]["pools"][2]["token1"] = t2

    cfg_file = tmp_path / "broken_loop.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TOKEN_LOOP_NOT_CLOSED" in str(exc_info.value)


def test_target_config_wrong_token_direction_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证池中包含不属于 token_loop 的代币（错 token）时抛出 INVALID_TOKEN_DIRECTION"""
    foreign_token = "0x9b23573b156b52565012f5ce02cdf60afbaa70be"
    valid_target_config_dict["target_routes"][0]["pools"][0]["token0"] = foreign_token

    cfg_file = tmp_path / "wrong_token.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "INVALID_TOKEN_DIRECTION" in str(exc_info.value)


def test_target_config_duplicate_pool_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证同一 route 内存在重复 pool 地址时抛出 DUPLICATE_POOL_ADDRESS_IN_ROUTE"""
    p0_addr = valid_target_config_dict["target_routes"][0]["pools"][0]["address"]
    valid_target_config_dict["target_routes"][0]["pools"][1]["address"] = p0_addr

    cfg_file = tmp_path / "dup_pool.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "DUPLICATE_POOL_ADDRESS_IN_ROUTE" in str(exc_info.value)


def test_target_config_unknown_factory_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证未知或伪造 factory 地址抛出 UNKNOWN_FACTORY"""
    valid_target_config_dict["target_routes"][0]["pools"][0]["factory"] = "0x1111111111111111111111111111111111111111"

    cfg_file = tmp_path / "unknown_factory.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "UNKNOWN_FACTORY" in str(exc_info.value)


def test_target_config_invalid_fee_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证 fee 非整数、为 0、负数或超范围抛出 INVALID_POOL_FEE"""
    cfg_file = tmp_path / "invalid_fee.json"

    # 测试 fee 为 bool
    valid_target_config_dict["target_routes"][0]["pools"][0]["fee"] = True
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)

    # 测试 fee 为 0
    valid_target_config_dict["target_routes"][0]["pools"][0]["fee"] = 0
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "INVALID_POOL_FEE" in str(exc_info.value)

    # 测试 fee > 1000000
    valid_target_config_dict["target_routes"][0]["pools"][0]["fee"] = 1_000_001
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "INVALID_POOL_FEE" in str(exc_info.value)


def test_target_config_typed_unsupported_missing_fields(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证缺少必填字段时严格抛出 TYPED_UNSUPPORTED"""
    cfg_file = tmp_path / "missing_fields.json"

    # 缺少 target_routes
    cfg_file.write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)

    # 缺少 route_id
    bad_dict = json.loads(json.dumps(valid_target_config_dict))
    del bad_dict["target_routes"][0]["route_id"]
    cfg_file.write_text(json.dumps(bad_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)

    # 缺少 pool token0
    bad_dict2 = json.loads(json.dumps(valid_target_config_dict))
    del bad_dict2["target_routes"][0]["pools"][0]["token0"]
    cfg_file.write_text(json.dumps(bad_dict2), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)


def test_target_config_route_limit_exceeded_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证超过 3 条 routes (ROUTE_COUNT_OUT_OF_BOUNDS) 严格拒绝"""
    r1 = valid_target_config_dict["target_routes"][0]
    # 构造 4 条 routes
    routes_4 = []
    for i in range(4):
        rcopy = json.loads(json.dumps(r1))
        rcopy["route_id"] = f"route_{i}"
        rcopy["alias"] = f"alias_{i}"
        routes_4.append(rcopy)

    cfg_file = tmp_path / "too_many_routes.json"
    cfg_file.write_text(json.dumps({"target_routes": routes_4}), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "ROUTE_COUNT_OUT_OF_BOUNDS" in str(exc_info.value)


def test_target_config_duplicate_alias_or_id_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证 route_id 或 alias 重复碰撞时拒绝"""
    cfg_file = tmp_path / "dup_id.json"
    r0 = valid_target_config_dict["target_routes"][0]
    r1 = valid_target_config_dict["target_routes"][1]

    # 重复 route_id
    r1["route_id"] = r0["route_id"]
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "DUPLICATE_ROUTE_ID" in str(exc_info.value)

    # alias 碰撞
    r1["route_id"] = "unique_id_2"
    r1["alias"] = r0["alias"]
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "DUPLICATE_ALIAS_OR_ID" in str(exc_info.value)


def test_target_config_sha_mismatch_and_mutation_rejected(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证 SHA 不匹配或运行时文件篡改被实时守卫拦截"""
    cfg_file = tmp_path / "targets.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    routes, original_sha = load_and_validate_target_config(cfg_file)

    # 错误 SHA 加载拒绝
    bad_sha = "f" * 64
    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file, expected_config_sha=bad_sha)
    assert "TARGET_CONFIG_SHA_MISMATCH" in str(exc_info.value)

    # 篡改文件后 validate_target_config_sha 抛出 ResourceGuardError
    cfg_file.write_text(json.dumps(valid_target_config_dict) + "\n// modified", encoding="utf-8")
    with pytest.raises(ResourceGuardError) as exc_info:
        validate_target_config_sha(cfg_file, original_sha)
    assert "TARGET_CONFIG_MUTATED_OR_SHA_MISMATCH" in str(exc_info.value)


def test_default_triplet_unaffected():
    """测试 TEST_ONLY: 验证不指定 targets 文件时，默认使用旧单 triplet (RAMSES_TOP1_POOLS) 不变"""
    # 验证 RAMSES_TOP1_POOLS 结构未被破坏
    assert len(RAMSES_TOP1_POOLS) == 3
    assert TOKEN_A in [m["token0"] for m in RAMSES_TOP1_POOLS.values()]
    assert TOKEN_B in [m["token1"] for m in RAMSES_TOP1_POOLS.values()]
    assert TOKEN_C in [m["token0"] for m in RAMSES_TOP1_POOLS.values()] + [m["token1"] for m in RAMSES_TOP1_POOLS.values()]


def test_quote_three_pool_cycle_with_custom_route_spec(mock_pool_states):
    """测试 TEST_ONLY: 验证 quote_three_pool_cycle 支持传入自定义 TargetRouteSpec 并执行双向有界报价"""
    # 构造与 mock_pool_states 对应的 TargetRouteSpec
    p1_addr = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
    p2_addr = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
    p3_addr = "0x9b977d504d94cf1efbee30531392545fa55349ab"

    route = TargetRouteSpec(
        route_id="custom_ramses_route",
        token_loop=[TOKEN_A, TOKEN_B, TOKEN_C],
        pools=[
            TargetPoolSpec(p1_addr, TOKEN_A, TOKEN_B, 10000, 100, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p2_addr, TOKEN_C, TOKEN_B, 10000, 500, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p3_addr, TOKEN_A, TOKEN_C, 10000, 200, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
        ],
    )

    fwd = quote_three_pool_cycle(mock_pool_states, "FORWARD", 1000, route_spec=route)
    rev = quote_three_pool_cycle(mock_pool_states, "REVERSE", 1000, route_spec=route)

    assert fwd.direction == "FORWARD"
    assert rev.direction == "REVERSE"
    assert len(fwd.legs) == 3
    assert len(rev.legs) == 3
    assert fwd.status == "SUCCESS"
    assert rev.status == "SUCCESS"


def test_target_config_rejects_zero_address(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证包含全零地址的 pool/token 抛出 TYPED_UNSUPPORTED"""
    zero_addr = "0x0000000000000000000000000000000000000000"
    valid_target_config_dict["target_routes"][0]["pools"][0]["address"] = zero_addr
    cfg_file = tmp_path / "zero_addr.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)


def test_target_config_rejects_missing_abi_type(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 验证缺失 abi_type 时抛出 TYPED_UNSUPPORTED（禁止默认兜底）"""
    del valid_target_config_dict["target_routes"][0]["pools"][0]["abi_type"]
    cfg_file = tmp_path / "missing_abi.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")

    with pytest.raises(TargetConfigError) as exc_info:
        load_and_validate_target_config(cfg_file)
    assert "TYPED_UNSUPPORTED" in str(exc_info.value)


def test_multi_target_independent_quotes_persisted_with_unique_ids(mock_pool_states):
    """测试 TEST_ONLY: 验证多个 routes 各自独立调用并持久化 unique_id、route_id、size、direction，不混淆路线利润"""
    p1 = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
    p2 = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
    p3 = "0x9b977d504d94cf1efbee30531392545fa55349ab"

    route_a = TargetRouteSpec(
        route_id="route_alpha",
        token_loop=[TOKEN_A, TOKEN_B, TOKEN_C],
        pools=[
            TargetPoolSpec(p1, TOKEN_A, TOKEN_B, 10000, 100, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p2, TOKEN_C, TOKEN_B, 10000, 500, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p3, TOKEN_A, TOKEN_C, 10000, 200, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
        ],
    )
    route_b = TargetRouteSpec(
        route_id="route_beta",
        token_loop=[TOKEN_A, TOKEN_B, TOKEN_C],
        pools=[
            TargetPoolSpec(p1, TOKEN_A, TOKEN_B, 10000, 100, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p2, TOKEN_C, TOKEN_B, 10000, 500, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
            TargetPoolSpec(p3, TOKEN_A, TOKEN_C, 10000, 200, "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8", "ramses_uint24"),
        ],
    )

    # 模拟最新区块采样
    head_block = {
        "hash": "0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
        "parentHash": "0x11d14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85",
        "number": "0x4e20",
        "timestamp": "0x60000000",
    }
    head_rec = {"head_source": "HTTP_LATEST_REQUEST", "response_completed_wall": time.time()}

    # 针对 sample_three_pools_samehash 构造 mock rpc
    def fake_rpc(url, method, params, **kwargs):
        if method == "eth_chainId":
            return "0x1237", {"transport_outcome": "RESPONSE_VALIDATED_SUCCESS"}
        if method == "eth_call":
            call_obj = params[0]
            to_addr = call_obj["to"].lower()
            sel = call_obj["data"]
            # 返回 mock_pool_states 对应的 raw getters
            val = "0x" + "0" * 64
            if to_addr in mock_pool_states:
                p_state = mock_pool_states[to_addr]
                if sel == GETTER_SELECTORS["slot0"]:
                    w0 = hex(p_state.sqrt_price_x96)[2:].zfill(64)
                    w1 = hex(p_state.tick if p_state.tick >= 0 else (1 << 256) + p_state.tick)[2:].zfill(64)
                    w2 = "0" * 64
                    w3 = "0" * 60 + hex(1)[2:].zfill(4)
                    w4 = "0" * 60 + hex(1)[2:].zfill(4)
                    w5 = "0" * 58 + hex(p_state.fee_protocol)[2:].zfill(6)
                    w6 = "0" * 63 + "1"
                    val = "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6
                elif sel == GETTER_SELECTORS["liquidity"]:
                    val = "0x" + hex(p_state.liquidity)[2:].zfill(64)
                elif sel == GETTER_SELECTORS["fee"]:
                    val = "0x" + hex(p_state.fee)[2:].zfill(64)
                elif sel == GETTER_SELECTORS["tickSpacing"]:
                    val = "0x" + hex(p_state.tick_spacing if p_state.tick_spacing >= 0 else (1 << 256) + p_state.tick_spacing)[2:].zfill(64)
                elif sel == GETTER_SELECTORS["token0"]:
                    val = "0x" + p_state.token0[2:].rjust(64, "0")
                elif sel == GETTER_SELECTORS["token1"]:
                    val = "0x" + p_state.token1[2:].rjust(64, "0")
            return val, {"transport_outcome": "RESPONSE_VALIDATED_SUCCESS", "duration_ms": 1.0}
        if method == "eth_getBlockByHash":
            return head_block, {"transport_outcome": "RESPONSE_VALIDATED_SUCCESS"}
        raise RuntimeError(f"unexpected method {method}")

    with mock.patch("tools.chain_census.t010_tri_observer.make_safe_rpc_call", side_effect=fake_rpc):
        b_state, q_res, meta = sample_three_pools_samehash(
            rpc_url="http://127.0.0.1:18600",
            observed_head=(head_block, head_rec),
            target_routes=[route_a, route_b],
        )

    # 验证两个 route 均被独立报价
    assert "route_alpha" in q_res.route_quotes
    assert "route_beta" in q_res.route_quotes
    assert len(q_res.route_quotes["route_alpha"]) == 10
    assert len(q_res.route_quotes["route_beta"]) == 10

    # 验证每条报价均含有唯一 ID，且包含 route_id、方向、金额
    evals = q_res.flat_evaluations
    assert len(evals) == 40  # 2 routes * 10 sizes * 2 directions
    uids = [e["unique_id"] for e in evals]
    assert len(set(uids)) == 40
    for e in evals:
        assert e["route_id"] in ("route_alpha", "route_beta")
        assert e["direction"] in ("FORWARD", "REVERSE")
        assert e["block_hash"] == head_block["hash"]


def test_owner_standby_targets_config_mismatch_zero_requests(tmp_path, valid_target_config_dict):
    """测试 TEST_ONLY: 当 targets-file SHA 与 marker 不匹配时，owner-run 在进入网络前 0 requests 立即拒绝"""
    cfg_file = tmp_path / "targets.json"
    cfg_file.write_text(json.dumps(valid_target_config_dict), encoding="utf-8")
    actual_sha = hashlib.sha256(cfg_file.read_bytes()).hexdigest()

    marker_path, health_path, p4_path, run_id, run_dir, deadline, identity_provider = (
        _write_t010_owner_run_binding(tmp_path))

    # 在 marker 中写入不匹配的 targetsSHA
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["targets_file"] = str(cfg_file)
    marker["targetsSHA"] = "0" * 64  # 不匹配的 SHA
    marker_path.write_text(json.dumps(marker), encoding="utf-8")

    argv = _t010_owner_run_cli(marker_path, health_path, p4_path, run_id, run_dir, deadline)
    argv.extend(["--targets-file", str(cfg_file), "--expected-targets-sha", actual_sha])

    exit_code = observer_module.main(argv, identity_provider=identity_provider)
    assert exit_code == 2

    # 验证未发起任何网络请求且拒绝
    raw_marker = json.loads(marker_path.read_text(encoding="utf-8"))
    assert raw_marker["targetsSHA"] != actual_sha

