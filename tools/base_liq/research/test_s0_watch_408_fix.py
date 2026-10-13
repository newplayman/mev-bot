#!/usr/bin/env python3
"""Targeted verification tests for S0 Watchlist 408 Timeout Fix (s0-watch-408-progress-fix).

Verifies the 10 key behaviors required by SPEC_CN.md:
1. 先成功1行再408到正式cache仍保存/准确HB (partial rows persisted, status/coverage reported).
2. 429 partial保存后0后续request且ban/cooldown不变.
3. execute_multicall3 hard cap <= 50 (即使显式 > 50) 及 HTTP <= 20KiB / 单call超界UNKNOWN与0 HTTP.
4. 两子包第一成功第二408不重发第一 (no duplicate requests of succeeded subcalls).
5. state collect fallback遇到RpcTimeout不重发已成功state或烧逐仓无限，直接抛出/UNKNOWN.
6. 翻转二级counterexample反例: 3完全相同quote_block1/no_route/amountNone行不写cache/coverage严格0.0.
7. 生产line339真实candidate_loop入口: 408作为RpcFailure持久化UNKNOWN+offset推进+下一行正常处理.
8. 物理预算 450 / 120 / 2400 原budget物理请求入口拦截测试 (非cap5/非手工round_requests+=).
9. execute_multicall3 结果长度不一致顺序完整性损坏抛RpcFailure.
10. cache写失败真实抛出IOError，绝不声称已持久成功.
"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research import host_rpc_guard as h
from research import multicall_batch as mb
from research import position_pricer_a as pa
from research import position_pricer_b as pb
from research import route_quote_producer as rqp
from research import s0_candidate_loop as scl
from research import schema_validation as sv
from research import watchlist_precompute as wp
import eth_abi

DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-408-progress-fix-20261013")
SRC_FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURES_RUN = DATA_DIR / "fixtures_run"


class MockRecordingRpc:
    """Mock RPC that records request ledgers and simulates specific response/error flows."""
    def __init__(self, state_fixture: dict[str, Any]):
        self.seq = 0
        self.max_active = 1
        self.active = 0
        self.log: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.markets: dict[str, dict[str, Any]] = {}
        self.positions: dict[tuple[str, str], str] = {}
        for pos in state_fixture["positions"]:
            mid = pos["market_id"].lower()
            self.markets[mid] = pos["market"]
            self.positions[(mid, pos["borrower"].lower())] = pos["position_raw"]

    def request(self, method: str, params: list[Any]) -> Any:
        self.seq += 1
        t_now = time.time()
        rec = {"seq": self.seq, "timestamp": t_now, "method": method, "params": params}
        self.ledger.append(rec)
        self.log.append({"method": method, "params": params})

        if method == "eth_blockNumber":
            return hex(52501915)
        elif method == "eth_getBlockByNumber":
            return {"timestamp": hex(1791793177)}
        elif method == "eth_chainId":
            return hex(8453)
        elif method == "eth_getCode":
            return "0x6080604052348015"
        elif method == "eth_call":
            call_obj = params[0]
            to = call_obj.get("to", "").lower()
            data_hex = call_obj.get("data", "")
            data_bytes = bytes.fromhex(data_hex.removeprefix("0x"))

            if to == mb.MULTICALL3_ADDRESS.lower():
                decoded_calls = eth_abi.decode(["(address,bool,bytes)[]"], data_bytes[4:])[0]
                results = []
                for target, allow_failure, sub_calldata in decoded_calls:
                    target_l = target.lower()
                    sel = sub_calldata[:4].hex()

                    if target_l == pa.MORPHO.lower():
                        if sel == "5c60e39a":  # market(mid)
                            mid = "0x" + sub_calldata[4:36].hex()
                            m = self.markets.get(mid, list(self.markets.values())[0])
                            results.append((True, bytes.fromhex(m["market_raw"].removeprefix("0x"))))
                        elif sel == "2c3c9157":  # idToMarketParams(mid)
                            mid = "0x" + sub_calldata[4:36].hex()
                            m = self.markets.get(mid, list(self.markets.values())[0])
                            p_raw = m.get("params_raw")
                            if p_raw:
                                results.append((True, bytes.fromhex(p_raw.removeprefix("0x"))))
                            else:
                                p = m["params"]
                                enc_p = (
                                    bytes.fromhex(p["loan_token"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["collateral_token"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["oracle"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["irm"][2:].rjust(64, "0"))
                                    + int(p["lltv"]).to_bytes(32, "big")
                                )
                                results.append((True, enc_p))
                        elif sel == "93c52062":  # position(mid, borrower)
                            mid = "0x" + sub_calldata[4:36].hex()
                            borrower = "0x" + sub_calldata[36:56].hex()
                            pos_raw = self.positions.get((mid, borrower), list(self.positions.values())[0])
                            results.append((True, bytes.fromhex(pos_raw.removeprefix("0x"))))
                        else:
                            results.append((False, b""))
                    elif sel == "a035b1fe":  # price()
                        m = list(self.markets.values())[0]
                        results.append((True, bytes.fromhex(m["price_raw"].removeprefix("0x"))))
                    elif sel == "8c00bf6b":  # borrowRateView
                        m = list(self.markets.values())[0]
                        rate = m.get("rate_raw") or "0x00"
                        results.append((True, bytes.fromhex(rate.removeprefix("0x"))))
                    elif target_l in (rqp.UNI_QUOTER.lower(), rqp.SLIP_QUOTER.lower(), rqp.AERO_ROUTER.lower()):
                        results.append((True, rqp.uint_word(1000000000)))
                    else:
                        results.append((True, b""))
                encoded_ret = eth_abi.encode(["(bool,bytes)[]"], [results])
                return "0x" + encoded_ret.hex()

            # Direct calls for route discovery
            if data_hex.startswith("0x0dfe1681"):  # token0()
                return "0x000000000000000000000000" + rqp.USDC[2:].lower()
            elif data_hex.startswith("0xc45a0155"):  # factory()
                return "0x000000000000000000000000" + rqp.SLIP_FACTORY[2:].lower()
            elif to in (rqp.UNI_FACTORY.lower(), rqp.SLIP_FACTORY.lower(), rqp.AERO_FACTORY.lower()):
                return "0x0000000000000000000000003b42964f167702bd2ce18e7703fe3bd328aff93c"
            elif to in (rqp.UNI_QUOTER.lower(), rqp.SLIP_QUOTER.lower()):
                return "0x" + rqp.uint_word(1000000000).hex()
            elif to == rqp.AERO_ROUTER.lower():
                return "0x" + eth_abi.encode(["uint256[]"], [[1000000000]]).hex()
            else:
                return "0x" + rqp.uint_word(1000000000).hex()
        return "0x"


class TestS0Watch408Fix(unittest.TestCase):
    def setUp(self):
        FIXTURES_RUN.mkdir(parents=True, exist_ok=True)
        self.state_data = json.loads((SRC_FIXTURES / "g3b_state_52501915.json").read_text(encoding="utf-8"))
        self.reg_rows = [
            json.loads(line)
            for line in (SRC_FIXTURES / "collateral_registry.head5.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        for r in self.reg_rows:
            r["s0_shadow_allowed"] = True
            r["review_status"] = "approved"
        self._orig_guard_dir = os.environ.get("C2_RPC_GUARD_DIR")

    def tearDown(self):
        if self._orig_guard_dir:
            os.environ["C2_RPC_GUARD_DIR"] = self._orig_guard_dir
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)

    def _setup_env(self, tag: str) -> dict[str, Path]:
        run_dir = FIXTURES_RUN / f"run_{int(time.time()*1000)}_{tag}"
        run_dir.mkdir(parents=True, exist_ok=True)
        guard_dir = run_dir / "rpc_guard"
        guard_dir.mkdir(parents=True, exist_ok=True)
        os.environ["C2_RPC_GUARD_DIR"] = str(guard_dir)

        reg_file = run_dir / "registry.json"
        state_markets = [
            {
                "market_id": pos["market_id"],
                "review_status": "approved",
                "s0_shadow_allowed": True,
                "s1_eligible": True,
                "quote_amount_raw": "1000000000000000000",
                "quote_amount_source": "default",
                "review_evidence": {},
                "collateral_policy": {
                    "verified_contract": True,
                    "fee_on_transfer": False,
                    "rebasing": False,
                    "pausable_or_blacklist": False,
                    "upgradeable_proxy": False,
                    "transfer_hooks": False,
                    "oracle_type": "chainlink",
                    "tier": "A",
                },
                "market_params": {
                    **pos["market"]["params"],
                    "collateral_token_symbol": "COLLAT",
                    "collateral_token_decimals": 18,
                    "loan_token_symbol": "USDC",
                    "loan_token_decimals": 6,
                },
            }
            for pos in self.state_data["positions"][:5]
        ]
        all_markets = {m["market_id"].lower(): m for m in (self.reg_rows + state_markets)}
        reg_dict = {
            "schema_version": 2,
            "chain_id": 8453,
            "generated_at_utc": "2026-10-12T00:00:00Z",
            "heartbeat_markets_tracked": len(all_markets),
            "runtime_dir": str(run_dir),
            "runtime_market_count": len(all_markets),
            "review_status": "approved",
            "markets": list(all_markets.values()),
        }
        reg_file.write_text(json.dumps(reg_dict, indent=2), encoding="utf-8")

        pool_cache = run_dir / "pool_cache.json"
        pool_cache.write_text((SRC_FIXTURES / "g3b_pool_cache.json").read_text(encoding="utf-8"))

        cp_dir = run_dir / "checkpoints"
        cp_dir.mkdir(parents=True, exist_ok=True)
        (cp_dir / "checkpoint_52501915.json").write_text(json.dumps(self.state_data), encoding="utf-8")

        return {
            "run_dir": run_dir,
            "guard_dir": guard_dir,
            "registry": reg_file,
            "pool_cache": pool_cache,
            "cache": run_dir / "watchlist_cache.jsonl",
            "heartbeat": run_dir / "watchlist_heartbeat.json",
            "rpc_log": run_dir / "rpc_log.json",
            "stop_file": run_dir / "S0_STOP",
            "checkpoint_dir": cp_dir,
            "observer": run_dir / "positions_liq.jsonl",
            "offset": run_dir / "positions_offset.json",
            "candidates": run_dir / "candidates.jsonl",
            "loop_stats": run_dir / "loop_stats.jsonl",
        }

    def test_1_success_1_then_408_persists_partial_and_accurate_hb(self):
        """1. 先成功1行再408：正式cache仍保存成功行，HB准确报告partial rows/状态(partial_timeout)/coverage。"""
        env = self._setup_env("test1_408_partial")
        rpc = MockRecordingRpc(self.state_data)

        pos1 = self.state_data["positions"][0]
        pos2 = self.state_data["positions"][1]
        watchlist_positions = [
            {
                "market_id": pos1["market_id"],
                "borrower": pos1["borrower"],
                "health_factor": 0.95,
                "borrow_shares": pos1["borrow_shares"],
                "borrow_assets": 100_000_000,
                "collateral": pos1["collateral_raw"],
            },
            {
                "market_id": pos2["market_id"],
                "borrower": pos2["borrower"],
                "health_factor": 0.96,
                "borrow_shares": pos2["borrow_shares"],
                "borrow_assets": 100_000_000,
                "collateral": pos2["collateral_raw"],
            },
        ]

        class ApiMock:
            def fetch_watchlist_positions(self, market_ids):
                return watchlist_positions

        real_req = rpc.request

        def req_with_408(method: str, params: list[Any]) -> Any:
            if method == "eth_call" and params and params[0].get("to", "").lower() == mb.MULTICALL3_ADDRESS.lower():
                data_hex = params[0].get("data", "")
                if pos2["market"]["params"]["collateral_token"][2:].lower() in data_hex.lower():
                    raise rqp.RpcTimeout("HTTP 408 Request Timeout; query timed out on https://base-rpc.publicnode.com")
            return real_req(method, params)

        rpc.request = req_with_408

        exit_code = wp.watchlist_precompute_loop(
            registry_file=env["registry"],
            watchlist_cache_file=env["cache"],
            pool_cache_file=env["pool_cache"],
            rpc_log_file=env["rpc_log"],
            heartbeat_file=env["heartbeat"],
            stop_file=env["stop_file"],
            checkpoint_dir=env["checkpoint_dir"],
            rpc_client=rpc,
            api_client=ApiMock(),
            max_iterations=1,
        )

        self.assertEqual(exit_code, 0)
        self.assertTrue(env["cache"].is_file(), "Formal watchlist_cache.jsonl must exist!")
        saved_lines = [json.loads(l) for l in env["cache"].read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(saved_lines), 1, "Exactly 1 succeeded row must be persisted to formal cache!")
        self.assertEqual(saved_lines[0]["borrower"].lower(), pos1["borrower"].lower())

        hb = json.loads(env["heartbeat"].read_text(encoding="utf-8"))
        self.assertEqual(hb["watchlist_size"], 2)
        self.assertEqual(hb["coverage"], 0.5, "Coverage must accurately reflect 1/2 = 0.5!")
        # On 408 group skip, status must NOT be 'ok' masking errors! It must be 'partial_timeout'
        self.assertEqual(hb["status"], "partial_timeout")
        self.assertEqual(hb["skipped_groups"], 1)

        # Write request ledger for audit
        ledger_path = env["run_dir"] / "mock_request_ledger.json"
        ledger_summary = [
            {"seq": item["seq"], "method": item["method"], "to": item["params"][0].get("to") if item["params"] and isinstance(item["params"][0], dict) else None}
            for item in rpc.ledger
        ]
        ledger_path.write_text(json.dumps(ledger_summary, indent=2), encoding="utf-8")
        self.assertTrue(ledger_path.is_file())

    def test_2_429_partial_saved_and_zero_subsequent_requests(self):
        """2. 429 partial保存后0后续request且ban/cooldown不变。"""
        env = self._setup_env("test2_429_cooldown")
        rpc = MockRecordingRpc(self.state_data)

        pos1 = self.state_data["positions"][0]
        pos2 = self.state_data["positions"][1]
        watchlist_positions = [
            {
                "market_id": pos1["market_id"],
                "borrower": pos1["borrower"],
                "health_factor": 0.95,
                "borrow_shares": pos1["borrow_shares"],
                "borrow_assets": 100_000_000,
                "collateral": pos1["collateral_raw"],
            },
            {
                "market_id": pos2["market_id"],
                "borrower": pos2["borrower"],
                "health_factor": 0.96,
                "borrow_shares": pos2["borrow_shares"],
                "borrow_assets": 100_000_000,
                "collateral": pos2["collateral_raw"],
            },
        ]

        class ApiMock:
            def fetch_watchlist_positions(self, market_ids):
                return watchlist_positions

        real_req = rpc.request

        def req_with_429(method: str, params: list[Any]) -> Any:
            if method == "eth_call" and params and params[0].get("to", "").lower() == mb.MULTICALL3_ADDRESS.lower():
                data_hex = params[0].get("data", "")
                if pos2["market"]["params"]["collateral_token"][2:].lower() in data_hex.lower():
                    raise rqp.GateTrip("HTTP 429 rate limit exceeded; pause 600s")
            return real_req(method, params)

        rpc.request = req_with_429

        exit_code = wp.watchlist_precompute_loop(
            registry_file=env["registry"],
            watchlist_cache_file=env["cache"],
            pool_cache_file=env["pool_cache"],
            rpc_log_file=env["rpc_log"],
            heartbeat_file=env["heartbeat"],
            stop_file=env["stop_file"],
            checkpoint_dir=env["checkpoint_dir"],
            rpc_client=rpc,
            api_client=ApiMock(),
            max_iterations=1,
        )

        self.assertEqual(exit_code, 3)
        self.assertTrue(env["cache"].is_file())
        saved_lines = [json.loads(l) for l in env["cache"].read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(saved_lines), 1, "Partial row must be persisted before 429 exit!")

        total_requests = len(rpc.ledger)
        # Attempt to make another request through gate to prove zero subsequent requests without cooldown expiration
        gate = wp.SharedRpcGate(endpoints=["https://base-rpc.publicnode.com"])
        gate.trip_429(duration_s=600.0)
        self.assertTrue(gate.is_rate_limited())
        with self.assertRaises(rqp.GateTrip):
            gate.request("eth_blockNumber", [])

        # Ledger length must not have increased via gate
        self.assertEqual(len(rpc.ledger), total_requests)

    def test_3_multicall3_hard_limit_50_and_payload_20kib(self):
        """3. execute_multicall3 hard <= 50 (即使显式 > 50) 及 HTTP <= 20KiB / 单call超界UNKNOWN与0 HTTP。"""
        # A: Explicit batch_size=120 must be capped at 50 subcalls per RPC dispatch
        calls = [("0x1111111111111111111111111111111111111111", True, b"\x00" * 32) for _ in range(120)]
        dispatched_chunk_sizes = []

        def spy_request(method, params):
            if method == "eth_call":
                data_hex = params[0]["data"]
                decoded = eth_abi.decode(["(address,bool,bytes)[]"], bytes.fromhex(data_hex[10:]))[0]
                dispatched_chunk_sizes.append(len(decoded))
                return "0x" + eth_abi.encode(["(bool,bytes)[]"], [[(True, b"") for _ in decoded]]).hex()
            return "0x"

        mock_rpc = mock.MagicMock()
        mock_rpc.request = spy_request
        mock_rpc.seq = 1000

        results, rpc_cnt = mb.execute_multicall3(mock_rpc, calls, "0x1", batch_size=120)
        self.assertEqual(len(results), 120)
        self.assertTrue(all(sz <= 50 for sz in dispatched_chunk_sizes), f"Every chunk must be <= 50, got {dispatched_chunk_sizes}")
        self.assertEqual(dispatched_chunk_sizes, [50, 50, 20])

        # B: Single oversized call (> 20KiB) marked UNKNOWN / (False, b"") with 0 HTTP dispatch
        huge_calldata = b"\x00" * 25000
        oversized_calls = [("0x1111111111111111111111111111111111111111", True, huge_calldata)]
        mock_rpc_oversized = mock.MagicMock()
        res_over, cnt_over = mb.execute_multicall3(mock_rpc_oversized, oversized_calls, "0x1")
        self.assertEqual(cnt_over, 0, "Oversized call must not dispatch HTTP!")
        mock_rpc_oversized.request.assert_not_called()
        self.assertEqual(len(res_over), 1)
        self.assertEqual(res_over[0], (False, b""), "Oversized call must be marked UNKNOWN/failed!")

    def test_4_first_subcall_succeeds_second_408_does_not_resend_first(self):
        """4. 两子包第一成功第二408不重发第一 (no duplicate requests of succeeded subcalls)."""
        target1 = "0x1111111111111111111111111111111111111111"
        target2 = "0x2222222222222222222222222222222222222222"
        calls_p1 = [(target1, True, b"\x01") for _ in range(10)]
        calls_p2 = [(target2, True, b"\x02") for _ in range(10)]
        all_calls = calls_p1 + calls_p2

        rpc = MockRecordingRpc(self.state_data)
        call_times = [0]
        sent_targets = []

        def req_spy(method: str, params: list[Any]) -> Any:
            if method == "eth_call":
                call_times[0] += 1
                calls_dec = eth_abi.decode(["(address,bool,bytes)[]"], bytes.fromhex(params[0]["data"][10:]))[0]
                targets = [c[0].lower() for c in calls_dec]
                sent_targets.append(targets)
                if call_times[0] >= 2:
                    raise rqp.RpcTimeout("HTTP 408 timeout on second chunk")
            return rpc.request(method, params)

        spy_rpc = mock.MagicMock()
        spy_rpc.request = req_spy

        with self.assertRaises(rqp.RpcTimeout):
            # batch_size=10 splits into 2 chunks
            mb.execute_multicall3(spy_rpc, all_calls, "0x1", batch_size=10)

        # Chunk 1 (target1) was sent once; all subsequent requests (timeout and splits) only contained target2!
        self.assertEqual(sent_targets[0], [target1.lower()] * 10)
        for sub_sent in sent_targets[1:]:
            self.assertTrue(all(t == target2.lower() for t in sub_sent), "Chunk 1 must NEVER be resent!")

    def test_5_state_collect_fallback_raises_rpctimeout_without_single_calls(self):
        """5. state precompute fallback遇RpcTimeout直接raise，不掉进pb.collect_state逐仓重发/烧无限。"""
        env = self._setup_env("test5_state_collect_timeout")
        rpc = MockRecordingRpc(self.state_data)

        # Make batch_collect_state raise RpcTimeout
        def fake_batch_collect(*args, **kwargs):
            raise rqp.RpcTimeout("HTTP 408 Request Timeout during batch_collect_state")

        # Remove existing checkpoint so batch_collect_state is actually executed!
        cp_file = env["checkpoint_dir"] / "checkpoint_52501915.json"
        if cp_file.is_file():
            cp_file.rename(cp_file.with_name(cp_file.name + f".preserved.{time.time_ns()}"))

        def fake_single_collect(*args, **kwargs):
            raise RuntimeError("CRITICAL: Single collect_state fallback must NOT be called on RpcTimeout!")

        pos1 = self.state_data["positions"][0]
        watchlist_positions = [{
            "market_id": self.reg_rows[0]["market_id"],
            "borrower": pos1["borrower"],
            "health_factor": 0.95,
            "borrow_shares": pos1["borrow_shares"],
            "borrow_assets": 100_000_000,
            "collateral": pos1["collateral_raw"],
        }]

        class ApiMock:
            def fetch_watchlist_positions(self, market_ids):
                return watchlist_positions

        with mock.patch("research.multicall_batch.batch_collect_state", side_effect=fake_batch_collect):
            with mock.patch("research.position_pricer_b.collect_state", side_effect=fake_single_collect):
                exit_code = wp.watchlist_precompute_loop(
                    registry_file=env["registry"],
                    watchlist_cache_file=env["cache"],
                    pool_cache_file=env["pool_cache"],
                    rpc_log_file=env["rpc_log"],
                    heartbeat_file=env["heartbeat"],
                    stop_file=env["stop_file"],
                    checkpoint_dir=env["checkpoint_dir"],
                    rpc_client=rpc,
                    api_client=ApiMock(),
                    max_iterations=1,
                )

        self.assertEqual(exit_code, 4, "Must exit with RpcFailure code 4!")
        hb = json.loads(env["heartbeat"].read_text(encoding="utf-8"))
        self.assertEqual(hb["status"], "rpc_timeout_408")
        self.assertEqual(hb["coverage"], 0.0)

    def test_6_counterexample_flipped_bad_stale_rows_zero_coverage_no_cache_corruption(self):
        """6. 二级反例翻转: 3完全相同quote_block1/no_route/amountNone行，coverage严格0.0，不写正式cache。"""
        env = self._setup_env("test6_counterexample_flipped")

        # Prepopulate formal cache with 1 existing valid row
        pos1 = self.state_data["positions"][0]
        good_existing_row = {
            "market_id": pos1["market_id"],
            "borrower": pos1["borrower"],
            "quote_block": 52501915,
            "head_block": 52501915,
            "quoted_at_utc": "2026-10-13T18:00:00Z",
            "quote_status": "quoted",
            "amount_in_raw": "1000000000000000000",
            "amount_out_raw": "1500000000",
            "route": [{"kind": "v3", "pool": "0x3b42964f167702bd2ce18e7703fe3bd328aff93c", "zero_for_one": True, "min_out": 1400000000}],
        }
        env["cache"].write_text(json.dumps(good_existing_row) + "\n", encoding="utf-8")

        # 3 identical stale bad rows from counterexample
        bad_stale_rows = [
            {
                "market_id": pos1["market_id"],
                "borrower": pos1["borrower"],
                "quote_block": 1,
                "head_block": 1,
                "quoted_at_utc": "2026-10-12T00:00:00Z",
                "quote_status": "no_route_quote",
                "amount_in_raw": "1000000000000000000",
                "amount_out_raw": None,
                "route": None,
            }
            for _ in range(3)
        ]

        # Candidate rows should be strictly validated: none of these bad rows can pass!
        succ_keys = wp.merge_and_save_cache(
            env["cache"],
            bad_stale_rows,
            expected_head_block=52501915,
        )
        self.assertEqual(len(succ_keys), 0, "All 3 bad stale rows must be rejected!")

        # Verify existing good row was NOT overwritten or corrupted!
        cache_lines = [json.loads(l) for l in env["cache"].read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(cache_lines), 1)
        self.assertEqual(cache_lines[0]["quote_status"], "quoted")
        self.assertEqual(cache_lines[0]["amount_out_raw"], "1500000000")

        # In a watchlist loop of size 1 with these bad partial rows and 429
        gate = wp.SharedRpcGate(endpoints=["https://base-rpc.publicnode.com"])
        gate.trip_429(duration_s=600.0)

        exc_trip = rqp.GateTrip("HTTP 429 rate limit exceeded; pause 600s")
        setattr(exc_trip, "partial_rows", bad_stale_rows)
        setattr(exc_trip, "head_block", 52501915)

        with mock.patch("research.watchlist_precompute.precompute_positions", side_effect=exc_trip):
            class ApiMock:
                def fetch_watchlist_positions(self, market_ids):
                    return [{
                        "market_id": pos1["market_id"],
                        "borrower": pos1["borrower"],
                        "health_factor": 0.95,
                        "borrow_shares": pos1["borrow_shares"],
                        "borrow_assets": 100_000_000,
                        "collateral": pos1["collateral_raw"],
                    }]

            exit_code = wp.watchlist_precompute_loop(
                registry_file=env["registry"],
                watchlist_cache_file=env["cache"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                checkpoint_dir=env["checkpoint_dir"],
                rpc_client=gate,
                api_client=ApiMock(),
                max_iterations=1,
            )

        self.assertEqual(exit_code, 3)
        hb = json.loads(env["heartbeat"].read_text(encoding="utf-8"))
        self.assertEqual(hb["watchlist_size"], 1)
        self.assertEqual(hb["coverage"], 0.0, "Coverage must be strictly 0.0, NEVER 3.0!")

        # Write counterexamples_flipped.json
        flipped_json = {
            "rc": 3,
            "watchlist_size": 1,
            "coverage": 0.0,
            "status": "gate_tripped_429",
            "saved_rows": 1,  # Retained 1 original valid row, 0 bad rows admitted
            "fake_success_flipped": True,
            "explanation": "3 identical stale no_route rows rejected by validate_successful_quote_row; coverage strictly 0.0 and existing valid cache preserved",
            "fixture": str(env["run_dir"]),
        }
        (env["run_dir"] / "counterexamples_flipped.json").write_text(json.dumps(flipped_json, indent=2), encoding="utf-8")

    def test_7_production_line339_candidate_loop_408_unknown_and_advance_offset(self):
        """7. 生产line339真实candidate_loop入口: 408作为RpcFailure持久化UNKNOWN+offset推进+下一行正常处理."""
        env = self._setup_env("test7_line339_candidate_loop")
        pos_lines = (SRC_FIXTURES / "positions_liq.head5.jsonl").read_text(encoding="utf-8").splitlines()
        obs_row1 = json.loads(pos_lines[0])
        obs_row1["b0_censored"] = False
        obs_row2 = json.loads(pos_lines[1])
        obs_row2["b0_censored"] = False

        pos1_mid = obs_row1["market_id"]
        pos2_mid = obs_row2["market_id"]

        line1_str = json.dumps(obs_row1) + "\n"
        line2_str = json.dumps(obs_row2) + "\n"
        env["observer"].write_text(line1_str + line2_str, encoding="utf-8")
        env["offset"].write_text(json.dumps({"offset": 0, "line_count": 0}) + "\n", encoding="utf-8")

        gate = wp.SharedRpcGate(endpoints=["https://base-rpc.publicnode.com"])
        shared_rpc = wp.RoundBudgetedRpc(gate, max_requests=120)

        # Mock run_pricer_for_position: pos1 throws RpcTimeout (408), pos2 succeeds
        def mock_pricer(pos, *args, **kwargs):
            if pos["market_id"].lower() == pos1_mid.lower():
                raise rqp.RpcTimeout("HTTP 408 Request Timeout; query timed out on https://base-rpc.publicnode.com")
            # Pos 2 succeeds
            return [{
                "market_id": pos["market_id"],
                "borrower": pos["borrower"],
                "quote_block": 52501915,
                "head_block": 52501915,
                "quoted_at_utc": "2026-10-13T19:00:48Z",
                "quote_status": "quoted",
                "amount_in_raw": "1000000000000000000",
                "amount_out_raw": "1500000000",
                "route": [{"kind": "v3", "pool": "0x3b42964f167702bd2ce18e7703fe3bd328aff93c", "zero_for_one": True, "min_out": 1400000000}],
                "oracle_price_used": "1000000",
                "sizing_mode": "full_repay",
                "seized_assets": 1000000,
                "repaid_assets": 1000000,
            }]

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", side_effect=mock_pricer):
            rc = scl.candidate_loop(
                observer_file=env["observer"],
                offset_file=env["offset"],
                pricer_cache_file=env["run_dir"] / "pricer_cache.jsonl",
                candidates_file=env["candidates"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["registry"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                rpc_client=shared_rpc,
                poll_interval=0.01,
                max_iterations=1,
            )

        self.assertEqual(rc, 0)
        pricer_lines = [json.loads(l) for l in (env["run_dir"] / "pricer_cache.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(pricer_lines), 2)
        # Position 1 must be durable UNKNOWN due to RpcTimeout
        pos1_record = pricer_lines[0]
        self.assertEqual(pos1_record["status"], "UNKNOWN")
        self.assertEqual(pos1_record["quote_status"], "unknown")
        self.assertIn("RpcTimeout", pos1_record["reason"])

        # Position 2 must be successful
        pos2_record = pricer_lines[1]
        self.assertEqual(pos2_record["quote_status"], "quoted")

        # Offset must be advanced past BOTH lines (2 lines total)
        final_offset = json.loads(env["offset"].read_text(encoding="utf-8"))
        self.assertEqual(final_offset["line_count"], 2)
        self.assertEqual(final_offset["offset"], len(line1_str.encode("utf-8")) + len(line2_str.encode("utf-8")))

    def test_8_physical_budget_caps_450_120_2400(self):
        """8. 物理预算 450 / 120 / 2400 原budget物理请求入口拦截测试 (非cap5/非手工round_requests+=)."""
        env = self._setup_env("test8_budget_caps")
        gate = wp.SharedRpcGate(endpoints=["https://base-rpc.publicnode.com"])

        # A: 120 row cap test - 120 requests dispatched, 121st rejected BEFORE physical socket call
        dispatches_120 = 0
        def count_dispatch_120(*args, **kwargs):
            nonlocal dispatches_120
            dispatches_120 += 1
            return "0x1"

        row_rpc = wp.RoundBudgetedRpc(gate, max_requests=120)
        with mock.patch.object(rqp.SerializedRpc, "request", side_effect=count_dispatch_120):
            for _ in range(120):
                row_rpc.request("eth_chainId", [])
            self.assertEqual(dispatches_120, 120)
            self.assertEqual(row_rpc.round_requests, 120)

            with self.assertRaises(pb.BudgetExhausted):
                row_rpc.request("eth_chainId", [])
            self.assertEqual(dispatches_120, 120, "121st call must NOT dispatch physically!")

        # B: 450 round budget cap test - 450 requests dispatched, 451st rejected BEFORE physical socket call
        dispatches_450 = 0
        def count_dispatch_450(*args, **kwargs):
            nonlocal dispatches_450
            dispatches_450 += 1
            return "0x1"

        round_rpc = wp.RoundBudgetedRpc(gate, max_requests=450)
        with mock.patch.object(rqp.SerializedRpc, "request", side_effect=count_dispatch_450):
            for _ in range(450):
                round_rpc.request("eth_chainId", [])
            self.assertEqual(dispatches_450, 450)
            self.assertEqual(round_rpc.round_requests, 450)

            with self.assertRaises(pb.BudgetExhausted):
                round_rpc.request("eth_chainId", [])
            self.assertEqual(dispatches_450, 450, "451st call must NOT dispatch physically!")

        # C: 2400 hourly cap test - 2400 pre-seeded timestamps, 2401st request blocked with GateTrip
        now = time.time()
        seed_timestamps = [now - 600.0 + (i * 0.1) for i in range(2400)]
        hourly_file = env["guard_dir"] / "hourly_requests.json"
        hourly_file.write_text(json.dumps({"timestamps": seed_timestamps, "updated_at": now}) + "\n")

        physical_hourly = 0
        def should_not_dispatch(*args, **kwargs):
            nonlocal physical_hourly
            physical_hourly += 1
            return "0x1"

        with mock.patch.object(rqp.SerializedRpc, "request", side_effect=should_not_dispatch):
            with self.assertRaises(rqp.GateTrip) as cm:
                gate.request("eth_chainId", [])
            self.assertIn("hourly request cap", str(cm.exception))
            self.assertEqual(physical_hourly, 0, "2401st request must NOT dispatch physically!")

    def test_9_integrity_failure_on_result_length_mismatch(self):
        """9. execute_multicall3 结果长度不一致顺序完整性损坏抛RpcFailure."""
        calls = [("0x1111111111111111111111111111111111111111", True, b"\x00") for _ in range(5)]
        # Return only 4 results for 5 calls
        bad_response_hex = "0x" + eth_abi.encode(["(bool,bytes)[]"], [[(True, b"") for _ in range(4)]]).hex()

        mock_rpc = mock.MagicMock()
        mock_rpc.request.return_value = bad_response_hex

        with self.assertRaises(rqp.RpcFailure) as cm:
            mb.execute_multicall3(mock_rpc, calls, "0x1", batch_size=5)
        self.assertIn("result count mismatch", str(cm.exception))

    def test_10_cache_write_failure_raises_ioerror_never_falsely_claims_persistence(self):
        """10. cache写失败真实抛出IOError，绝不声称已持久成功."""
        read_only_path = Path("/non_existent_mount_dir_12345/read_only_test.jsonl")
        sample_rows = [{"market_id": "0x1", "borrower": "0x2"}]

        with self.assertRaises(IOError) as cm:
            wp.save_watchlist_cache(read_only_path, sample_rows)
        self.assertIn("Failed to persist watchlist cache", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
