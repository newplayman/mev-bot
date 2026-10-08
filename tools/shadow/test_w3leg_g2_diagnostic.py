import hashlib
import json
import sys
import asyncio
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w3leg_g2_candidate_builder import POOL_RUNTIME_SHA256
from w3leg_g2_diagnostic import AMOUNTS, ROUTES, TARGET_POOLS, TouchWindowTracker, build_window_cases
from w3leg_node_adapter import HeadLagGuardrail, HostGuardrail, NitroWSShadowCollector, decode_g2_exact_ring_result, parse_args
from w3leg_segment_collector import SegmentSafetyError, build_g2_module_prelude, run_segment_collection


def test_runtime_copy_matches_g1_pinned_hash():
    runtime = (Path(__file__).resolve().parents[2] / "config" / "ExactRingSim.runtime.hex").read_text().strip()
    assert hashlib.sha256(bytes.fromhex(runtime)).hexdigest() == "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15"
    assert len(POOL_RUNTIME_SHA256) == 64


def test_head_lag_defaults_continuity_and_invalidates_active_window():
    args = parse_args([])
    assert args.max_head_lag_s == 2.0
    assert args.continuous_mismatch_s == 30.0
    configured = parse_args(["--max-head-lag-s", "2.0", "--continuous-mismatch-s", "30"])
    assert configured.max_head_lag_s == 2.0
    assert configured.continuous_mismatch_s == 30.0
    guard = HeadLagGuardrail()
    assert guard.max_head_lag_s == 2.0
    assert guard.continuous_mismatch_threshold_s == 30.0
    assert guard.check_head_lag(97.9, current_time_s=100.0)[:3] == (False, pytest.approx(2.1), False)
    assert guard.check_head_lag(127.899, current_time_s=129.999)[2] is False
    assert guard.check_head_lag(127.9, current_time_s=130.0)[2] is True

    collector = NitroWSShadowCollector(
        is_mock_fixture=True, stream_to_stdout=False,
        pool_address_whitelist=sorted(TARGET_POOLS), segment_id="seg-health-boundary",
        g2_diagnostic_compare=True,
    )
    h = "0x" + "a" * 64
    plan = collector.g2_tracker.on_touch(
        {"address": sorted(TARGET_POOLS)[0], "block_number": "0x7b", "block_hash": h, "mono_ns": 1},
        {123: h}, "seg-health-boundary",
    )
    collector.g2_tracker.active["expected_case_ids"] = [c["candidate_id"] for c in plan["cases"]]
    events = []
    collector.emit_jsonl = events.append
    collector._record_health_observation(
        healthy=False, source="NEW_HEAD", lag_s=2.1, mono_ns=2, block_number=124,
        block_hash="0x" + "b" * 64,
    )
    invalidate = next(e for e in events if e["type"] == "G2_DIAGNOSTIC_HEALTH_INVALIDATE")
    assert invalidate["invalidated_case_ids"] == collector.g2_tracker.active["expected_case_ids"]
    assert collector.g2_tracker.active["health_invalidated"] is True
    assert collector.g2_tracker.on_touch(
        {"address": sorted(TARGET_POOLS)[1], "block_number": "0x7d", "block_hash": "0x" + "c" * 64, "mono_ns": 3},
        {125: "0x" + "c" * 64}, "seg-health-boundary", health_healthy=False,
    ) is None
    assert collector.g2_tracker.drop_counts["health_unhealthy"] == 1

    async def phase_crossing():
        h = "0x" + "d" * 64
        plan = build_window_cases(123, h, segment_id="seg-phase-health")
        phase_collector = NitroWSShadowCollector(
            is_mock_fixture=True, stream_to_stdout=False,
            pool_address_whitelist=sorted(TARGET_POOLS), segment_id="seg-phase-health",
            g2_diagnostic_compare=True,
        )
        phase_collector.g2_tracker.active = {
            "block_number": 123, "block_hash": h, "cases": [],
            "next_head_terminal": None,
            "expected_case_ids": [c["candidate_id"] for c in plan["cases"]],
        }
        phase_events = []
        phase_collector.emit_jsonl = phase_events.append

        class BoundaryWS:
            async def send(self, raw):
                request = json.loads(raw)
                assert request["method"] == "eth_getBlockByNumber"
                phase_collector.pending_rpc[request["id"]].set_result({"hash": h})
                phase_collector._record_health_observation(
                    healthy=False, source="NEW_HEAD", lag_s=2.1, mono_ns=4,
                    block_number=124, block_hash="0x" + "e" * 64,
                )

        candidate = dict(plan["cases"][0]["candidate"])
        candidate["candidate_id"] = plan["cases"][0]["candidate_id"]
        row = await phase_collector._execute_g2_case(BoundaryWS(), candidate, "qb", 123, h)
        closed = phase_collector.g2_tracker.close_window(5)
        closed["health_valid"] = not bool(closed.get("health_invalidated"))
        assert row["status"] == "INVALIDATED_HEALTH_BOUNDARY"
        assert row["health_valid"] is False
        assert closed["health_valid"] is False
        assert closed["cases"][0]["case_id"] == plan["cases"][0]["candidate_id"]
        assert not any(e.get("method") == "eth_getCode" for e in phase_events)

    asyncio.run(phase_crossing())


def test_g1_raw_four_case_signed_gross_decode_matches_abi_and_result():
    fixture_path = Path(__file__).resolve().parent / "testdata" / "g2_g1_signed_gross_regression.json"
    fixture = json.loads(fixture_path.read_text())
    assert fixture["provenance"]["source_raw_file_sha256"] == "3d7e4ee4d0982a857f77f86039c30f9d2db03a497c083f2e3068e6393481a7e0"
    assert fixture["provenance"]["source_runtime_decoded_bytes_sha256"] == "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15"
    assert len(fixture["cases"]) == 4
    for case in fixture["cases"]:
        decoded = decode_g2_exact_ring_result(case["raw_result"], int(case["amount_in_weth"]))
        assert decoded["initial_weth"] == int(case["expected_initial_weth"])
        assert decoded["final_weth"] == int(case["expected_final_weth"])
        assert decoded["gross_delta_wei"] == int(case["expected_signed_gross_delta_wei"])
        assert decoded["gross_delta_wei"] == decoded["final_weth"] - decoded["initial_weth"]
        assert decoded["gross_delta_wei"] < 0


def test_remote_stdin_module_bundle_compiles_and_builds_using_embedded_runtime(tmp_path):
    import subprocess
    import sys

    shadow_dir = Path(__file__).resolve().parent
    builder_source = (shadow_dir / "w3leg_g2_candidate_builder.py").read_text()
    diagnostic_source = (shadow_dir / "w3leg_g2_diagnostic.py").read_text()
    adapter_source = (shadow_dir / "w3leg_node_adapter.py").read_text()
    runtime_hex = (shadow_dir.parents[1] / "config" / "ExactRingSim.runtime.hex").read_text().strip()
    prelude = build_g2_module_prelude(builder_source, diagnostic_source, runtime_hex)
    compile(prelude, "remote_g2_module_prelude.py", "exec")
    isolated_script = prelude + "\n" + f'''import sys, types, hashlib
adapter_mod = types.ModuleType("w3leg_node_adapter")
adapter_mod.__file__ = "w3leg_node_adapter.py"
sys.modules["w3leg_node_adapter"] = adapter_mod
exec(compile({adapter_source!r}, "w3leg_node_adapter.py", "exec"), adapter_mod.__dict__)
remote_builder = sys.modules["w3leg_g2_candidate_builder"]
remote_diag = sys.modules["w3leg_g2_diagnostic"]
assert hashlib.sha256(bytes.fromhex(remote_builder.G2_RUNTIME_HEX)).hexdigest() == "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15"
route = remote_builder.ROUTES["forward"]
candidate = {{
    "schema": "g2-exact-ring-candidate/1", "candidate_id": "bundle-test",
    "chain_id": "0x1237", "caller": "0x" + "1" * 40,
    "head": {{"number": "0x7b", "hash": "0x" + "a" * 64}},
    "route_id": "forward", "pool_path": route["pools"],
    "token_path": route["tokens"], "amount_in_weth": str(10**15),
    "amount_source": "fixed_test_grid",
}}
plan = remote_builder.build_request(candidate)
assert plan["runtime"]["helper_sha256"] == "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15"
assert len(plan["rpc_methods"]) == 6
collector = adapter_mod.NitroWSShadowCollector(
    is_mock_fixture=True, stream_to_stdout=False,
    pool_address_whitelist=sorted(remote_diag.TARGET_POOLS),
    segment_id="stdin-isolated", g2_diagnostic_compare=True,
)
assert collector.g2_diagnostic_compare is True
print("ISOLATED_STDIN_BOOTSTRAP_OK")
'''
    proc = subprocess.run(
        [sys.executable, "-"], input=isolated_script, text=True, capture_output=True,
        cwd=tmp_path, check=True, timeout=10,
    )
    assert "ISOLATED_STDIN_BOOTSTRAP_OK" in proc.stdout


def test_diagnostic_mode_is_explicit_and_requires_1850s_outer_budget(tmp_path):
    assert parse_args(["--g2-diagnostic-compare"]).g2_diagnostic_compare is True
    with pytest.raises(SegmentSafetyError, match="1850S_OUTER_BUDGET"):
        run_segment_collection(
            base_artifact_dir=tmp_path / "artifacts",
            max_duration_s=1849,
            control_file=tmp_path / "missing-control",
            lock_file=tmp_path / "lock",
            g2_diagnostic_compare=True,
        )


def test_builds_four_unsigned_cases_with_pinned_pre_post_and_terminal():
    block_hash = "0x" + "a" * 64
    result = build_window_cases(123, block_hash, segment_id="seg-test")
    assert result["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
    assert result["formal_candidate_qualified"] is False
    assert result["qualification"] == "UNKNOWN"
    assert result["case_count"] == 4
    assert {int(c["candidate"]["amount_in_weth"]) for c in result["cases"]} == set(AMOUNTS)
    assert {c["candidate"]["route_id"] for c in result["cases"]} == set(ROUTES)
    for case in result["cases"]:
        assert case["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
        assert case["formal_candidate_qualified"] is False
        assert case["next_head_terminal"]["required_number"] == "0x7c"
        assert len(case["rpc_methods"]) == 6
        assert case["rpc_methods"][0]["method"] == "eth_getBlockByNumber"
        assert case["rpc_methods"][-1]["method"] == "eth_getBlockByNumber"
        assert sum(x["method"] == "eth_getCode" for x in case["rpc_methods"]) == 3
        call = next(x for x in case["rpc_methods"] if x["method"] == "eth_call")
        assert call["params"][0]["to"].endswith("4663")
        assert call["params"][2]["0x0bd7d308f8e1639fab988df18a8011f41eacad73"]["stateDiff"]


def test_touch_requires_pool_and_canonical_hash_then_dedupes_block():
    tracker = TouchWindowTracker()
    h = "0x" + "b" * 64
    p = sorted(TARGET_POOLS)[0]
    heads = {123: h}
    outside = {"address": "0x" + "f" * 40, "block_number": "0x7b", "block_hash": h}
    assert tracker.on_touch(outside, heads, "seg") is None
    bad = {"address": p, "block_number": "0x7b", "block_hash": "0x" + "c" * 64}
    assert tracker.on_touch(bad, heads, "seg") is None
    touch = {"address": p, "block_number": "0x7b", "block_hash": h, "mono_ns": 10}
    plan = tracker.on_touch(touch, heads, "seg")
    assert plan["case_count"] == 4
    assert tracker.on_touch(touch, heads, "seg") is None
    assert tracker.drop_counts["duplicate_touch"] == 1
    assert tracker.drop_counts["unmatched_pool"] == 1
    assert tracker.drop_counts["invalid_identity"] == 1


def test_terminal_and_late_case_are_explicit():
    tracker = TouchWindowTracker()
    h = "0x" + "d" * 64
    p = sorted(TARGET_POOLS)[0]
    tracker.on_touch({"address": p, "block_number": "0x64", "block_hash": h, "mono_ns": 100}, {100: h}, "seg")
    assert tracker.on_head(101, "0x" + "e" * 64, h, 200)
    row = tracker.record_case(case_id="c0", status="RPC_OK", gross_delta_wei="-1", completed_mono_ns=201, rpc_count=5)
    assert row["late"] is True
    assert row["formal_candidate_qualified"] is False
    closed = tracker.close_window(202)
    assert closed["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
    assert closed["cases_observed"] == 1
    assert closed["late_count"] == 1
    assert closed["cases_expected"] == 8
    assert any(item["reason"] == "late_case" for item in closed["drop_events"])
    assert closed["qualification"] == "UNKNOWN"


def test_no_forged_terminal_or_profit_default():
    tracker = TouchWindowTracker()
    h = "0x" + "1" * 64
    p = sorted(TARGET_POOLS)[0]
    tracker.on_touch({"address": p, "block_number": "0xc8", "block_hash": h}, {200: h}, "seg")
    tracker.record_case(case_id="c0", status="RPC_ERROR", gross_delta_wei=None, completed_mono_ns=500, rpc_count=2, error="fixture")
    closed = tracker.close_window(501)
    assert closed["next_head_terminal"] is None
    assert closed["cases"][0]["terminal_observed"] is False
    assert closed["cases"][0]["gross_delta_wei"] is None
    assert closed["qualification"] == "UNKNOWN"


def test_adapter_uses_supplied_single_ws_and_stops_before_call_on_bad_pool_hash():
    async def scenario():
        pools = sorted(TARGET_POOLS)
        collector = NitroWSShadowCollector(
            guardrail=None, is_mock_fixture=True, stream_to_stdout=False,
            pool_address_whitelist=pools, segment_id="seg-offline",
            g2_diagnostic_compare=True,
        )
        observed = []
        collector.emit_jsonl = observed.append
        pin_hash = "0x" + "a" * 64
        collector.g2_tracker.on_touch(
            {"address": pools[0], "block_number": "0x7b", "block_hash": pin_hash, "mono_ns": 1},
            {123: pin_hash}, "seg-offline",
        )
        calls = []

        async def fake_rpc(ws, method, params, case_id, phase):
            calls.append((ws, method, params))
            if method == "eth_getBlockByNumber":
                return {"hash": pin_hash}
            if method == "eth_getCode":
                return "0x00"  # deterministic negative code-hash gate
            raise AssertionError("eth_call must not run before pool code hash validation")

        collector._g2_rpc = fake_rpc
        supplied_ws = object()
        candidate = build_window_cases(123, pin_hash, segment_id="seg-offline")["cases"][0]["candidate"]
        row = await collector._execute_g2_case(supplied_ws, candidate, "qb", 123, pin_hash)
        assert row["status"] == "RPC_ERROR"
        assert row["gross_delta_wei"] is None
        assert row["error"] == "ValueError:POOL_RUNTIME_SHA256_MISMATCH"
        assert len(calls) == 2
        assert all(call[0] is supplied_ws for call in calls)
        assert [call[1] for call in calls] == ["eth_getBlockByNumber", "eth_getCode"]
        assert observed[0]["type"] == "G2_DIAGNOSTIC_CASE"
        assert observed[0]["formal_candidate_qualified"] is False
    asyncio.run(scenario())


def test_rpc_event_retains_raw_unsigned_call_response_and_request_identity():
    async def scenario():
        collector = NitroWSShadowCollector(
            is_mock_fixture=True, stream_to_stdout=False,
            pool_address_whitelist=sorted(TARGET_POOLS), segment_id="seg-rpc-raw",
            g2_diagnostic_compare=True,
        )
        events = []
        collector.emit_jsonl = events.append

        class WS:
            sent = []
            async def send(self, raw):
                self.sent.append(json.loads(raw))

        ws = WS()
        task = asyncio.create_task(collector._g2_rpc(
            ws, "eth_call", [{"to": "0x" + "4" * 40, "data": "0x12345678"}, "0x7b", {}],
            "seg-rpc-raw:123:forward:1000000000000000", "qb", 123, "0x" + "a" * 64,
        ))
        await asyncio.sleep(0)
        request = ws.sent[0]
        words = [0] * 15
        words[-1] = 999
        raw_result = "0x" + "".join(word.to_bytes(32, "big").hex() for word in words)
        collector.pending_rpc[request["id"]].set_result(raw_result)
        assert await task == raw_result
        row = events[0]
        assert row["type"] == "G2_DIAGNOSTIC_RPC"
        assert row["request_id"] == request["id"]
        assert row["case_id"] == "seg-rpc-raw:123:forward:1000000000000000"
        assert row["phase"] == "qb"
        assert row["phase_block_number"] == 123
        assert row["phase_block_hash"] == "0x" + "a" * 64
        assert row["method"] == "eth_call"
        assert row["response_raw"] == raw_result
        assert row["response_bytes"] > 0
        assert row["response_sha256"] == hashlib.sha256(json.dumps(raw_result, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
        assert row["clock_identity"]["source"] == "node_monotonic"
    asyncio.run(scenario())


def test_live_loop_pumps_diagnostic_rpc_and_qb_plus_1_over_one_fixture_ws(monkeypatch):
    runtime_hex = (Path(__file__).resolve().parents[2] / "config" / "ExactRingSim.runtime.hex").read_text().strip()
    import w3leg_g2_candidate_builder as candidate_builder
    import w3leg_node_adapter as node_adapter
    mock_code_sha = hashlib.sha256(bytes.fromhex(runtime_hex)).hexdigest()
    monkeypatch.setattr(candidate_builder, "POOL_RUNTIME_SHA256", mock_code_sha)
    monkeypatch.setattr(node_adapter, "POOL_RUNTIME_SHA256", mock_code_sha)

    class DuplexFixtureWS:
        def __init__(self, head_hash, next_hash):
            self.queue = asyncio.Queue()
            self.head_hash = head_hash
            self.next_hash = next_hash
            self.code_count = 0
            self.sent = []

        async def send(self, raw):
            msg = json.loads(raw)
            self.sent.append(msg)
            if msg["method"] == "eth_subscribe":
                topic = msg["params"][0]
                result = "nh-sub" if topic == "newHeads" else "logs-sub"
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                if topic == "logs":
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "nh-sub", "result": {
                            "number": "0x7b", "hash": self.head_hash,
                            "parentHash": "0x" + "9" * 64, "timestamp": hex(1700000084),
                        }},
                    })
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "logs-sub", "result": {
                            "address": sorted(TARGET_POOLS)[0], "blockNumber": "0x7b",
                            "blockHash": self.head_hash, "transactionHash": "0x" + "8" * 64,
                            "logIndex": "0x0", "removed": False, "topics": [], "data": "0x",
                        }},
                    })
            elif msg["method"] == "eth_getBlockByNumber":
                result = {"hash": self.next_hash if msg["params"][0] == "0x7c" else self.head_hash}
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            elif msg["method"] == "eth_getCode":
                self.code_count += 1
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": "0x" + runtime_hex})
                if self.code_count == 4:
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "nh-sub", "result": {
                            "number": "0x7c", "hash": self.next_hash,
                            "parentHash": self.head_hash, "timestamp": hex(1700000084),
                            }},
                        })
            elif msg["method"] == "eth_call":
                calldata = msg["params"][0]["data"]
                amount = int(calldata[10:74], 16)
                words = [0] * 15
                words[12] = amount
                words[13] = amount - 100
                words[14] = (1 << 256) - 100
                raw_result = "0x" + "".join(word.to_bytes(32, "big").hex() for word in words)
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": raw_result})
            else:
                raise AssertionError(f"unexpected method: {msg['method']}")

        async def recv(self):
            return json.dumps(await asyncio.wait_for(self.queue.get(), timeout=1.0))

        async def close(self):
            return None

    async def scenario():
        h = "0x" + "a" * 64
        h1 = "0x" + "b" * 64
        ws = DuplexFixtureWS(h, h1)
        events = []
        collector = NitroWSShadowCollector(
            ws_url="ws://fixture.invalid", guardrail=HostGuardrail(
                mock_disk_used_pct=50.0, mock_nice_level=19, p4_window_active=False,
            ), is_mock_fixture=True, stream_to_stdout=False, transport=ws,
            pool_address_whitelist=sorted(TARGET_POOLS), segment_id="seg-pump-test",
            g2_diagnostic_compare=True,
        )
        collector.lag_guard.mock_now_s = 1700000084
        collector.emit_jsonl = events.append
        summary = await collector.run_collector_loop(max_duration_s=6.0)
        assert summary.exit_code == 0
        assert any(e.get("type") == "READY" for e in events)
        diagnostic_config = next(e for e in events if e.get("type") == "G2_DIAGNOSTIC_CONFIG")
        assert diagnostic_config["pending_log_capacity"] == 64
        assert diagnostic_config["pending_log_max_age_ms"] == 250.0
        assert diagnostic_config["max_head_lag_s"] == 2.0
        assert diagnostic_config["continuous_mismatch_threshold_s"] == 30.0
        closeout = [e for e in events if e.get("type") == "G2_DIAGNOSTIC_CLOSEOUT"]
        assert len(closeout) == 1
        assert closeout[0]["terminal_observed"] is True
        assert closeout[0]["cases_expected"] == 8
        assert closeout[0]["cases_observed"] == 8
        assert closeout[0]["health_valid"] is True
        cases = [e for e in events if e.get("type") == "G2_DIAGNOSTIC_CASE"]
        assert {e["phase"] for e in cases} == {"qb", "qb_plus_1"}
        for phase, number, block_hash in (("qb", 123, h), ("qb_plus_1", 124, h1)):
            phase_cases = [e for e in cases if e["phase"] == phase]
            assert len({e["case_id"] for e in phase_cases}) == 4
            assert all(e["phase_block_number"] == number for e in phase_cases)
            assert all(e["phase_block_hash"] == block_hash for e in phase_cases)
        case_ids_by_phase = {
            phase: {e["case_id"] for e in cases if e["phase"] == phase}
            for phase in ("qb", "qb_plus_1")
        }
        assert case_ids_by_phase["qb"] == case_ids_by_phase["qb_plus_1"]
        assert all(e["status"] == "UNSIGNED_ETH_CALL_OK" for e in cases)
        assert all(e["gross_delta_wei"] == "-100" for e in cases)
        assert all(e["error"] is None for e in cases)
        assert sum(e["method"] == "eth_subscribe" for e in ws.sent) == 2
        assert sum(e["method"] == "eth_getBlockByNumber" for e in ws.sent) == 16
        assert sum(e["method"] == "eth_getCode" for e in ws.sent) == 24
        assert sum(e["method"] == "eth_call" for e in ws.sent) == 8
        assert all(e["formal_candidate_qualified"] is False for e in cases)
        rpc_rows = [e for e in events if e.get("type") == "G2_DIAGNOSTIC_RPC"]
        assert len(rpc_rows) == 48
        assert {e["phase"] for e in rpc_rows} == {"qb", "qb_plus_1"}
        assert all(e["case_id"] in case_ids_by_phase[e["phase"]] for e in rpc_rows)
        assert all(e["phase_block_number"] == (123 if e["phase"] == "qb" else 124) for e in rpc_rows)
        assert all(e["phase_block_hash"] == (h if e["phase"] == "qb" else h1) for e in rpc_rows)
        eth_call_rows = [e for e in rpc_rows if e["method"] == "eth_call"]
        assert len(eth_call_rows) == 8
        assert all(e["params"][1] == ("0x7b" if e["phase"] == "qb" else "0x7c") for e in eth_call_rows)
        assert all(isinstance(e["response_raw"], str) and e["response_raw"].startswith("0x") for e in eth_call_rows)
        closed_cases = closeout[0]["cases"]
        assert {e["case_id"] for e in closed_cases if e["phase"] == "qb"} == case_ids_by_phase["qb"]
        assert {e["case_id"] for e in closed_cases if e["phase"] == "qb_plus_1"} == case_ids_by_phase["qb"]
        assert all(e["request_id"] is not None and e["case_id"] for e in rpc_rows)
        code_rows = [e for e in rpc_rows if e["method"] == "eth_getCode"]
        assert len(code_rows) == 24
        assert all(e["response_raw"] == "0x" + runtime_hex for e in code_rows)
        assert all(hashlib.sha256(bytes.fromhex(e["response_raw"][2:])).hexdigest() == mock_code_sha for e in code_rows)
        assert all(e["response_sha256"] and e["response_bytes"] for e in rpc_rows if e["method"] == "eth_getCode")
        assert all(isinstance(e["response_raw"], dict) for e in rpc_rows if e["method"] == "eth_getBlockByNumber")
        assert all(e["clock_identity"]["source"] == "node_monotonic" for e in rpc_rows)
    asyncio.run(scenario())
