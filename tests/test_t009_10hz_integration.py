"""
tests/test_t009_10hz_integration.py

Task 3: Integration test running at 10 heads/sec with realistic slow RPC simulation
and multiple active orders, executing for >= 120 seconds continuously.

Strict Rules:
1. Zero hardcoded conclusion sentences: all verdicts dynamically assembled.
2. Zero adjectives without calculations: all comparisons accompanied by deltas.
3. Explicit detection of metric degeneracy (DEGENERATE tags).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Dict, List, Optional
import pytest
from http.server import BaseHTTPRequestHandler, HTTPServer
from websockets.sync.server import serve

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import collections
import uuid

from tools.chain_census.t009_shadowfiller import (
    CHAIN_ID_HEX,
    CHAIN_ID_ROBINHOOD,
    REACTOR_ADDR,
    PERMIT2_ADDR,
    QUOTER_ADDR,
    WETH_ADDR,
    NATIVE_TOKEN_ZERO,
    V3_SELECTORS,
    FACTORY_SELECTOR,
    NONCE_BITMAP_SELECTOR,
    ORDER_ABI,
    COSIGNER_ABI,
    RESOLVED_ABI,
    _typed_order_hash,
    _eth_keccak,
    NodeSupervisor,
    UniswapXApiTransport,
    NodeRpcTransport,
    NodeHeadStream,
    ShadowFillerRuntime,
    CatalogProvider,
    decode_and_verify_api_order,
    compute_exact_required_output,
    get_sqrt_ratio_at_tick,
    _abi_encode,
    _abi_decode,
    normalize_address,
)
import tools.chain_census.t009_shadowfiller as shadowfill_module


def test_10hz_slow_quote_integration_120s(tmp_path, monkeypatch):
    """
    Runs ShadowFillerRuntime under 10 heads/sec stream with slow RPC latency (2ms)
    and at least 2 distinct simultaneously active valid orders (EIP-712 verified),
    executing for >= 120.0 seconds continuously.
    Verifies that consumer lag strictly never exceeds 2.000s and reports single vs multi-active block counts.
    """
    target_duration = 122  # Must run >= 120s
    fixture_path = Path(__file__).parent / "test_t009_shadowfiller_capture.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    order_data = fixture["raw_order"]
    request_rows = {r["label"]: r for r in fixture["capture"]["requests"]}
    captured_head = request_rows["header"]["response"]["result"]
    quoter_selector = request_rows["official_quoter"]["params"][0]["data"][:10]
    quoter_result = request_rows["official_quoter"]["response"]["result"]

    # Block header generation state:
    # Order 1 decay_start_block is 83352229; Order 2 decay_start_block is 83489399.
    # To ensure both authentic public orders are evaluated concurrently in their active decayed phase,
    # select mock block start after both orders decay (83489450 > 83489399 > 83352229) without altering signed payloads.
    start_block = 83489450
    start_time_wall = time.time()
    block_records: Dict[str, Dict[str, Any]] = {}
    block_records_by_num: Dict[int, Dict[str, Any]] = {}

    # Multi-order fixture setup: strictly use authentic publicly signed orders
    fixture2_path = Path(__file__).parent / "test_t009_order2_public_fixture.json"
    fixture2 = json.loads(fixture2_path.read_text(encoding="utf-8"))
    order_data_2 = fixture2["raw_order"]

    order1_hash = str(order_data["orderHash"]).lower()
    order2_hash = str(order_data_2["orderHash"]).lower()

    # Pre-parse authentic Order 1 & 2 decoded fields for Quoter simulation without key generation
    raw_bytes1 = bytes.fromhex(order_data["encodedOrder"][2:])
    decoded1 = _abi_decode([ORDER_ABI], raw_bytes1, strict=True)[0]
    info1, signer1, starting_fee1, base_input1, base_outputs1, cosigner_data1, cosig1 = decoded1
    computed1 = _typed_order_hash(info1, signer1, starting_fee1, base_input1, base_outputs1, cosigner_data1)
    sig1 = bytes.fromhex(order_data["signature"][2:])

    token_in1 = normalize_address(order_data["input"]["token"])
    token_out1 = normalize_address(order_data["outputs"][0]["token"])
    swapper1 = normalize_address(order_data["swapper"])
    start_amt_in1 = int(order_data["input"]["startAmount"])
    start_amt_out1 = int(order_data["outputs"][0]["startAmount"])
    encoded1 = str(order_data["encodedOrder"]).lower()

    raw_bytes2 = bytes.fromhex(order_data_2["encodedOrder"][2:])
    decoded2 = _abi_decode([ORDER_ABI], raw_bytes2, strict=True)[0]
    info2, signer2, starting_fee2, base_input2, base_outputs2, cosigner_data2, cosig2 = decoded2
    computed2 = _typed_order_hash(info2, signer2, starting_fee2, base_input2, base_outputs2, cosigner_data2)
    sig2 = bytes.fromhex(order_data_2["signature"][2:])

    token_in2 = normalize_address(order_data_2["input"]["token"])
    token_out2 = normalize_address(order_data_2["outputs"][0]["token"])
    swapper2 = normalize_address(order_data_2["swapper"])
    start_amt_in2 = int(order_data_2["input"]["startAmount"])
    start_amt_out2 = int(order_data_2["outputs"][0]["startAmount"])
    encoded2 = str(order_data_2["encodedOrder"]).lower()

    # 1. API Server serving both simultaneously active authentic public orders
    api_request_seen = threading.Event()

    class MockApiHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            api_request_seen.set()
            payload = json.dumps({"orders": [order_data, order_data_2]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            return

    api_server = HTTPServer(("127.0.0.1", 0), MockApiHandler)
    threading.Thread(target=api_server.serve_forever, daemon=True).start()

    # 2. Pool definitions: Pool 1 for Order 1 (token_in -> WETH wrapper), Pool 2 for Order 2 (token_in2 -> token_out2)
    pool1_addr = "0x0000000000000000000000000000000000000001"
    token0_p1 = WETH_ADDR
    token1_p1 = normalize_address(order_data["input"]["token"])

    pool2_addr = "0x0000000000000000000000000000000000000002"
    token0_p2 = token_out2
    token1_p2 = token_in2

    factory_addr = "0x00000000000000000000000000000000000000ff"

    catalog_file = tmp_path / "test_catalog.json"
    catalog_file.write_text(json.dumps({
        "pools": [
            {
                "address": pool1_addr,
                "token0": token0_p1,
                "token1": token1_p1,
                "fee": 3000,
                "tickSpacing": 60,
                "factory": factory_addr,
                "is_v3": True,
                "venue": "uniswap_v3"
            },
            {
                "address": pool2_addr,
                "token0": token0_p2,
                "token1": token1_p2,
                "fee": 3000,
                "tickSpacing": 60,
                "factory": factory_addr,
                "is_v3": True,
                "venue": "uniswap_v3"
            }
        ]
    }), encoding="utf-8")
    catalog_provider = CatalogProvider(catalog_file)

    def handle_single_rpc_call(req: Dict[str, Any]) -> Dict[str, Any]:
        method = req.get("method")
        params = req.get("params", [])
        req_id = req.get("id")

        # Simulate realistic slow node RPC round-trip for state queries
        time.sleep(0.002)

        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": req_id, "result": CHAIN_ID_HEX}

        if method == "eth_getBlockByHash":
            b_hash = str(params[0]).lower() if params else ""
            b_info = block_records.get(b_hash)
            if b_info is not None:
                return {"jsonrpc": "2.0", "id": req_id, "result": b_info}
            # Fallback to captured head structure
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "number": hex(start_block),
                "hash": b_hash or "0x" + "00" * 32,
                "parentHash": "0x" + "00" * 32,
                "timestamp": hex(int(start_time_wall)),
                "baseFeePerGas": "0x3b9aca00",
            }}

        if method == "eth_getCode":
            return {"jsonrpc": "2.0", "id": req_id, "result": "0x608060405234801561001057600080fd5b50"}

        if method == "eth_getLogs":
            return {"jsonrpc": "2.0", "id": req_id, "result": []}

        if method == "eth_call":
            call_obj = params[0] if params else {}
            data = call_obj.get("data", "")
            to_addr = str(call_obj.get("to", "")).lower()

            if data.startswith(NONCE_BITMAP_SELECTOR):
                # Nonce is 0 (unused on-chain)
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + "00" * 32}

            if data.startswith(quoter_selector):
                block_param = params[1] if len(params) > 1 and isinstance(params[1], dict) else {}
                b_hash_target = str(block_param.get("blockHash", "")).lower()
                b_info = block_records.get(b_hash_target) or {}
                cur_num = int(b_info.get("number", hex(start_block)), 16)
                cur_base_fee = int(b_info.get("baseFeePerGas", "0x3b9aca00"), 16)

                if encoded2[2:].lower() in data.lower():
                    decay_res2 = compute_exact_required_output(
                        cosigner_data2, base_input2, base_outputs2[0], starting_fee2,
                        cur_num, cur_base_fee, "0x0000000000000000000000000000000000000000"
                    )
                    req_out2 = decay_res2["required_output_raw"]
                    resolved_struct2 = (
                        info2,
                        (token_in2, start_amt_in2, start_amt_in2),
                        [(token_out2, req_out2, swapper2)],
                        sig2,
                        computed2,
                    )
                    return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + _abi_encode([RESOLVED_ABI], [resolved_struct2]).hex()}

                if encoded1[2:].lower() in data.lower():
                    decay_res1 = compute_exact_required_output(
                        cosigner_data1, base_input1, base_outputs1[0], starting_fee1,
                        cur_num, cur_base_fee, "0x0000000000000000000000000000000000000000"
                    )
                    req_out1 = decay_res1["required_output_raw"]
                    resolved_struct1 = (
                        info1,
                        (token_in1, start_amt_in1, start_amt_in1),
                        [(token_out1, req_out1, swapper1)],
                        sig1,
                        computed1,
                    )
                    return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + _abi_encode([RESOLVED_ABI], [resolved_struct1]).hex()}

                return {"jsonrpc": "2.0", "id": req_id, "result": quoter_result}

            if data.startswith(FACTORY_SELECTOR):
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + factory_addr[2:].rjust(64, "0")}

            if data.startswith(V3_SELECTORS["fee"]):
                return {"jsonrpc": "2.0", "id": req_id, "result": f"0x{3000:064x}"}

            if data.startswith(V3_SELECTORS["tickSpacing"]):
                return {"jsonrpc": "2.0", "id": req_id, "result": f"0x{60:064x}"}

            if data.startswith(V3_SELECTORS["token0"]):
                res_token0 = token0_p2 if to_addr == pool2_addr.lower() else token0_p1
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + res_token0[2:].rjust(64, "0")}

            if data.startswith(V3_SELECTORS["token1"]):
                res_token1 = token1_p2 if to_addr == pool2_addr.lower() else token1_p1
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + res_token1[2:].rjust(64, "0")}

            if data.startswith(V3_SELECTORS["slot0"]):
                sqrt_p = get_sqrt_ratio_at_tick(0)
                tick = 0
                w0 = f"{sqrt_p:064x}"
                w1 = f"{tick & ((1 << 256) - 1):064x}"
                w2 = f"{0:064x}"
                w3 = f"{1:064x}"
                w4 = f"{1:064x}"
                w5 = f"{0:064x}"
                w6 = f"{1:064x}"
                return {"jsonrpc": "2.0", "id": req_id, "result": f"0x{w0}{w1}{w2}{w3}{w4}{w5}{w6}"}

            if data.startswith(V3_SELECTORS["liquidity"]):
                # Ample liquidity for accurate, deterministic bounded AMM quotes across both large volume orders
                return {"jsonrpc": "2.0", "id": req_id, "result": f"0x{10**28:064x}"}

            # Default generic 32 bytes word
            return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + "00" * 32}

        return {"jsonrpc": "2.0", "id": req_id, "result": None}

    class MockRpcHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            content_len = int(self.headers.get("Content-Length", 0))
            raw_body = self.rfile.read(content_len).decode("utf-8")
            req_json = json.loads(raw_body)

            if isinstance(req_json, list):
                # Batch request
                resp_list = [handle_single_rpc_call(r) for r in req_json if isinstance(r, dict)]
                payload = json.dumps(resp_list).encode("utf-8")
            else:
                resp_dict = handle_single_rpc_call(req_json)
                payload = json.dumps(resp_dict).encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            return

    rpc_server = HTTPServer(("127.0.0.1", 0), MockRpcHandler)
    threading.Thread(target=rpc_server.serve_forever, daemon=True).start()

    # 3. WebSocket 10 head/s Server
    ws_ready = threading.Event()
    ws_port = {}
    ws_stop_event = threading.Event()

    def ws_handler(conn):
        sub_req = json.loads(conn.recv())
        conn.send(json.dumps({"jsonrpc": "2.0", "id": sub_req["id"], "result": "sub-10hz"}))

        cur_num = start_block
        cur_ts = int(time.time())
        previous_hash = "0x" + "00" * 32
        step_interval = 0.100  # 10 heads / sec = 100ms interval

        while not ws_stop_event.is_set():
            t_block_start = time.time()
            cur_ts = int(t_block_start)
            b_hash = "0x" + f"{cur_num:064x}"
            head = {
                "number": hex(cur_num),
                "hash": b_hash,
                "parentHash": previous_hash,
                "timestamp": hex(cur_ts),
                "baseFeePerGas": "0x3b9aca00",
            }
            block_records[b_hash.lower()] = head
            block_records_by_num[cur_num] = head

            try:
                conn.send(json.dumps({
                    "params": {
                        "subscription": "sub-10hz",
                        "result": head,
                    }
                }))
            except Exception:
                break

            cur_num += 1
            previous_hash = b_hash
            # Maintain strict 10 head/s pacing
            elapsed = time.time() - t_block_start
            sleep_time = max(0.001, step_interval - elapsed)
            time.sleep(sleep_time)

    def ws_serve():
        with serve(ws_handler, "127.0.0.1", 0) as server:
            ws_port["value"] = server.socket.getsockname()[1]
            ws_ready.set()
            server.serve_forever()

    threading.Thread(target=ws_serve, daemon=True).start()
    assert ws_ready.wait(3.0), "WebSocket server failed to start within 3s"

    ws_url = f"ws://127.0.0.1:{ws_port['value']}"
    api_url = f"http://127.0.0.1:{api_server.server_port}/"
    rpc_url = f"http://127.0.0.1:{rpc_server.server_port}/"

    monkeypatch.setattr(shadowfill_module, "DEFAULT_NODE_WS_URL", ws_url)
    monkeypatch.setattr(shadowfill_module, "WINDOW_MIN_DURATION_SECONDS", 120)
    monkeypatch.setattr(shadowfill_module, "HARD_DEADLINE_EPOCH", time.time() + 3600.0)

    # STRICT TEST-ONLY ASSUMPTION (EXPLICIT MOCK FOR STRESS CONCURRENCY TESTING ONLY):
    # Order 1 is an authentic captured Robinhood chain (RH4663, Chain ID 4663, NOT Base8453) order
    # with native token zero output. On production Robinhood (RH4663), native wrapper mapping
    # proof is currently unverified, so production runtime strictly intercepts and marks it Unknown.
    # Furthermore, historical order deadline has expired on-chain.
    # In this integration stress test, we explicitly mock future deadline and mock wrapper mapping
    # solely to evaluate the 10Hz concurrency and throughput processing capacity across dual routes.
    # This mock does NOT represent verified on-chain evidence, does NOT alter the raw signed payload,
    # and does NOT certify production native wrapper coverage or on-chain net profitability.
    orig_resolve = ShadowFillerRuntime._resolve_order
    def resolve_with_test_only_assumptions(self, raw_order, head):
        meta, ev = orig_resolve(self, raw_order, head)
        # Explicit mock test assumption 1: Extend deadline for replay duration
        meta.deadline = int(time.time()) + 7200
        # Explicit mock test assumption 2: Mock wrapper mapping for native token
        # (RH4663 native output has NO verified proof on production; production intercepts as Unknown)
        if meta.output_token == NATIVE_TOKEN_ZERO:
            meta.has_native_wrapper_proof = True
            meta.wrapped_output_token = WETH_ADDR
        return meta, ev
    monkeypatch.setattr(ShadowFillerRuntime, "_resolve_order", resolve_with_test_only_assumptions)

    health_file = tmp_path / "health.json"
    health_tmp = tmp_path / "health.json.tmp"
    p4_marker = tmp_path / "P4_WINDOW"

    def write_health():
        while not ws_stop_event.is_set():
            data = json.dumps({
                "mode": "NODE_ONLY_WITH_LOG_GUARD",
                "healthy": True,
                "fail_closed": False,
                "timestamp_wall": time.time(),
                "feed_relative_lag": None,
                "raw_metrics": {"node_arrival_age_s": 0.02, "disk_usage_ratio": 0.40},
                "log_guard": {"healthy": True},
                "p4_pause_detected": False,
            })
            health_tmp.write_text(data, encoding="utf-8")
            health_tmp.replace(health_file)
            time.sleep(0.05)

    threading.Thread(target=write_health, daemon=True).start()

    out_dir = tmp_path / "runtime_10hz_out"
    runtime = ShadowFillerRuntime(
        api_transport=UniswapXApiTransport(api_url),
        rpc_transport=NodeRpcTransport(rpc_url),
        catalog_provider=catalog_provider,
        supervisor=NodeSupervisor(target_duration_seconds=target_duration, hard_deadline_epoch=time.time() + 3600.0, root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=p4_marker,
        head_stream=NodeHeadStream(ws_url),
    )

    t_start = time.time()
    try:
        verdict = runtime.start()
    finally:
        ws_stop_event.set()
        api_server.shutdown()
        rpc_server.shutdown()

    t_elapsed = time.time() - t_start

    # Empirical Analysis of Execution Results
    evidence_file = out_dir / "runtime_evidence.jsonl"
    evaluations_file = out_dir / "evaluations.jsonl"
    gaps_file = out_dir / "sampling_gaps.jsonl"

    assert evidence_file.exists(), "runtime_evidence.jsonl must exist"
    assert evaluations_file.exists(), "evaluations.jsonl must exist"

    footers: List[Dict[str, Any]] = []
    heads_seen: List[Dict[str, Any]] = []
    with open(evidence_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if obj.get("type") == "block_footer":
                footers.append(obj)
            elif obj.get("type") == "head":
                heads_seen.append(obj)

    gaps = []
    if gaps_file.exists():
        with open(gaps_file, "r", encoding="utf-8") as f:
            gaps = [json.loads(line) for line in f if line.strip()]

    eval_rows = []
    with open(evaluations_file, "r", encoding="utf-8") as f:
        eval_rows = [json.loads(line) for line in f if line.strip()]

    # Criteria calculations
    n_footers = len(footers)
    n_complete_footers = sum(1 for ft in footers if ft.get("complete") is True)
    n_evals = len(eval_rows)
    n_gaps = len(gaps)

    lags = [ft.get("consumer_lag_s", 0.0) for ft in footers if "consumer_lag_s" in ft]
    max_lag = max(lags) if lags else 0.0
    min_lag = min(lags) if lags else 0.0
    mean_lag = sum(lags) / len(lags) if lags else 0.0

    limit_lag = 2.000
    lag_margin = limit_lag - max_lag

    # Continuity check
    block_numbers = [ft.get("block_number") for ft in footers if ft.get("block_number") is not None]
    is_consecutive = all(block_numbers[i] + 1 == block_numbers[i + 1] for i in range(len(block_numbers) - 1))

    # Strict multi-active quote accounting:
    # Requires each distinct order to have actual positive quote output (> 0),
    # verified non-Unknown typed route, and ZERO failure/fallback reasons.
    distinct_seen_orders = set()
    valid_quotes_by_block: Dict[int, Set[str]] = collections.defaultdict(set)
    order_valid_quote_count: Dict[str, int] = collections.defaultdict(int)
    order_routes_used: Dict[str, Set[str]] = collections.defaultdict(set)
    order_failure_counts: Dict[str, Dict[str, int]] = collections.defaultdict(lambda: collections.defaultdict(int))

    for row in eval_rows:
        b_num = row.get("block_number")
        h = str(row.get("order_hash", "")).lower()
        if h:
            distinct_seen_orders.add(h)
        q_out = row.get("best_quote_out_raw")
        route = row.get("route_used")
        fail_reason = row.get("typed_failure_reason") or row.get("missing_quote_reason")

        has_positive_quote = (isinstance(q_out, int) and q_out > 0)
        has_valid_route = (route is not None and route != "UNKNOWN")
        has_no_failure = (fail_reason is None)

        if has_positive_quote and has_valid_route and has_no_failure:
            valid_quotes_by_block[b_num].add(h)
            order_valid_quote_count[h] += 1
            order_routes_used[h].add(route)
        else:
            err_tag = fail_reason or ("ZERO_SENTINEL" if q_out == 0 else "MISSING_ROUTE")
            order_failure_counts[h][err_tag] += 1

    multi_active_blocks = sum(1 for b, orders in valid_quotes_by_block.items() if len(orders) >= 2)
    single_active_blocks = sum(1 for b, orders in valid_quotes_by_block.items() if len(orders) == 1)
    zero_valid_blocks = sum(1 for b in block_numbers if len(valid_quotes_by_block.get(b, set())) == 0)

    order1_valid_quotes = order_valid_quote_count.get(order1_hash, 0)
    order2_valid_quotes = order_valid_quote_count.get(order2_hash, 0)

    # Degeneracy check on denominator & sample dimensions
    degeneracy_status = "NORMAL"
    if n_footers < 5:
        degeneracy_status = "DEGENERATE:INSUFFICIENT_BLOCKS"
    elif len(distinct_seen_orders) < 2:
        degeneracy_status = "DEGENERATE:INSUFFICIENT_DISTINCT_ORDERS"
    elif n_evals == 0:
        degeneracy_status = "DEGENERATE:ZERO_EVALUATIONS"
    assert degeneracy_status == "NORMAL", f"Evaluation sample degenerate: {degeneracy_status}"

    # Assertions with explicit calculated deltas
    # 1. Duration must be >= 120s
    duration_delta = t_elapsed - 120.0
    assert t_elapsed >= 120.0, f"Duration {t_elapsed:.3f}s < 120.0s (delta={duration_delta:+.3f}s)"

    # 2. Block count must be >= 1100 (at 10 blocks/s for 120s)
    blocks_delta = n_footers - 1100
    assert n_footers >= 1100, f"Footers count {n_footers} < 1100 (delta={blocks_delta:+d})"

    # 3. Complete footers must equal total footers (zero incomplete)
    incomplete_delta = n_footers - n_complete_footers
    assert n_complete_footers == n_footers, f"Incomplete footers: {incomplete_delta}"

    # 4. Zero sampling gaps
    assert n_gaps == 0, f"Sampling gaps count: {n_gaps} > 0"

    # 5. Strict consecutive monotonicity
    assert is_consecutive is True, "Block numbers must be strictly consecutive without drop or skip"

    # 6. Consumer lag must strictly never exceed 2.000s
    assert max_lag < limit_lag, f"Max consumer lag {max_lag:.4f}s >= limit {limit_lag:.4f}s (margin={lag_margin:+.4f}s)"

    # 7. Evaluations must contain at least 2 distinct active valid orders
    distinct_orders_delta = len(distinct_seen_orders) - 2
    assert len(distinct_seen_orders) >= 2, f"Distinct active orders {len(distinct_seen_orders)} < 2 (delta={distinct_orders_delta:+d})"

    # 8. Both distinct orders must achieve at least 100 valid non-Unknown quotes
    order1_delta = order1_valid_quotes - 100
    assert order1_valid_quotes >= 100, f"Order 1 valid quotes {order1_valid_quotes} < 100 (delta={order1_delta:+d})"

    order2_delta = order2_valid_quotes - 100
    assert order2_valid_quotes >= 100, f"Order 2 valid quotes {order2_valid_quotes} < 100 (delta={order2_delta:+d})"

    # 9. Multi-active blocks (both orders having actual non-zero valid quotes in same block) must be >= 100
    multi_active_delta = multi_active_blocks - 100
    assert multi_active_blocks >= 100, f"Multi-active valid quote blocks count {multi_active_blocks} < 100 (delta={multi_active_delta:+d})"

    # 10. Zero quote failure fallbacks for both orders
    assert len(order_failure_counts[order1_hash]) == 0, f"Order 1 failures: {dict(order_failure_counts[order1_hash])}"
    assert len(order_failure_counts[order2_hash]) == 0, f"Order 2 failures: {dict(order_failure_counts[order2_hash])}"

    # 11. Supervisor verdict
    assert verdict["supervisor_passed"] is True
    assert verdict["valid_window_seconds"] >= 120.0

    order1_cov = (order1_valid_quotes / n_footers) if n_footers > 0 else 0.0
    order2_cov = (order2_valid_quotes / n_footers) if n_footers > 0 else 0.0
    multi_cov = (multi_active_blocks / n_footers) if n_footers > 0 else 0.0

    print(
        f"\n[10Hz Integration Results] Elapsed: {t_elapsed:.2f}s (delta: {duration_delta:+.2f}s) | "
        f"Blocks: {n_footers} (delta: {blocks_delta:+d}) | Complete: {n_complete_footers} | Total Evaluations: {n_evals} | "
        f"Distinct Orders: {len(distinct_seen_orders)} (delta: {distinct_orders_delta:+d}) | "
        f"Order1 Valid Quotes: {order1_valid_quotes} (cov={order1_cov:.4f}, routes={list(order_routes_used.get(order1_hash, []))}) | "
        f"Order2 Valid Quotes: {order2_valid_quotes} (cov={order2_cov:.4f}, routes={list(order_routes_used.get(order2_hash, []))}) | "
        f"Multi-Active Valid Quote Blocks: {multi_active_blocks} (cov={multi_cov:.4f}, delta={multi_active_delta:+d}) | "
        f"Single-Active Blocks: {single_active_blocks} | Zero-Valid Blocks: {zero_valid_blocks} | "
        f"Consumer Lag: min={min_lag:.4f}s, mean={mean_lag:.4f}s, max={max_lag:.4f}s | "
        f"Margin to 2.0s limit: {lag_margin:+.4f}s | Gaps: {n_gaps} | Consecutive: {is_consecutive} | "
        f"Degeneracy: {degeneracy_status}"
    )



def test_arrival_fresh_but_eval_backlog_triggers_sampling_gap(tmp_path, monkeypatch):
    """
    Counterexample 1: Arrival is fresh (lag < 0.1s), but actual evaluation start is delayed
    (e.g. consumer thread blocked, lag > 2.0s). Runtime must trigger SAMPLING_GAP and stop.
    """
    b_ts = 1000
    b_hash = "0x" + "aa" * 32
    head = {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(b_ts)}

    class MockDelayedStream:
        def __init__(self):
            self.last_received_epoch = float(b_ts) + 0.05  # arrival was 50ms fresh!
        def next_head(self, timeout=1.0):
            return head
        def close(self): pass

    health_file = tmp_path / "health.json"
    def write_fresh_health(t_wall):
        health_file.write_text(json.dumps({
            "mode": "NODE_ONLY_WITH_LOG_GUARD", "healthy": True, "fail_closed": False,
            "timestamp_wall": t_wall, "feed_relative_lag": None,
            "raw_metrics": {"node_arrival_age_s": 0.02, "disk_usage_ratio": 0.40},
            "log_guard": {"healthy": True}, "p4_pause_detected": False,
        }))
    write_fresh_health(float(b_ts) + 0.08)

    # Mock time.time() to simulate evaluation start delay > 2.0s (e.g. 2.05s)
    eval_call_count = 0

    def time_mock():
        nonlocal eval_call_count
        eval_call_count += 1
        # When entering evaluation loop for the block
        if eval_call_count >= 5:
            write_fresh_health(float(b_ts) + 2.03)  # Keep health 20ms fresh!
            return float(b_ts) + 2.050  # consumer_lag = 2.050s > 2.000s!
        return float(b_ts) + 0.100

    monkeypatch.setattr(time, "time", time_mock)
    out_dir = tmp_path / "backlog_out"

    class MockApi:
        def poll_orders(self, timeout=3.0):
            return []
        def get_open_orders(self, chain_id=None, timeout=2.0):
            return []

    runtime = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=NodeRpcTransport("http://127.0.0.1:9/"),
        catalog_provider=CatalogProvider(),
        supervisor=NodeSupervisor(target_duration_seconds=10800, root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4_WINDOW",
        head_stream=MockDelayedStream(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    verdict = runtime.start()

    gaps_file = out_dir / "sampling_gaps.jsonl"
    assert gaps_file.exists()
    gaps = [json.loads(line) for line in gaps_file.read_text().splitlines() if line.strip()]
    assert len(gaps) == 1
    assert "NEWHEAD_CONSUMER_LAG_OUT_OF_RANGE:2.050s:limit=2.000s" in gaps[0]["reason"]
    assert gaps[0]["consumer_lag_s"] == pytest.approx(2.05, abs=1e-4)
    assert gaps[0]["received_epoch"] == float(b_ts) + 0.05  # Recorded authentic arrival
    assert gaps[0]["evaluation_node_epoch"] == pytest.approx(float(b_ts) + 2.050, abs=1e-4)  # Recorded authentic eval start


def test_arrival_before_fill_but_calc_completion_after_fill_rejects_first_profitable(monkeypatch):
    """
    Counterexample 2: Arrival epoch < fill receipt epoch, but true computation completion
    epoch > fill receipt epoch. Order must be marked is_late_evaluation and CANNOT claim first_profitable.
    """
    from tools.chain_census.t009_shadowfiller import ActivePendingOrdersQueue, OrderMetadata, PoolState, WETH_ADDR, NATIVE_TOKEN_ZERO, get_sqrt_ratio_at_tick

    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_slow_quote_late",
        swapper="0xswapper",
        nonce=1,
        deadline=5000,
        input_token="0xUSDC",
        output_token=WETH_ADDR,
        starting_base_fee=1000000000,
        cosigner_data=(0, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 0, 0),
        base_output=(WETH_ADDR, 500, (0, [500]), "0xswapper", 0, 0),
    )
    queue.add_order(order)

    pool = PoolState(
        pool_address="0xpool1", token0="0xUSDC", token1=WETH_ADDR,
        fee_pips=500, tick_spacing=10, sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0, liquidity=100_000_000, unlocked=True,
    )

    # Fill event happened at 100.0s
    fill_time = 100.0
    fill_events = {"0xhash_slow_quote_late": {"block_number": 10, "receipt_node_epoch": fill_time}}
    exact_gas = {"0xhash_slow_quote_late": 100}

    # Head arrived at 99.5s (< fill_time = 100.0s)
    # Simulate calculation taking 0.8s so completed_ts = 99.5 + 0.8 = 100.3s > 100.0s
    t_base = 50.0
    perf_times = [t_base, t_base + 0.8]
    monkeypatch.setattr(time, "perf_counter", lambda: perf_times.pop(0) if perf_times else t_base + 0.8)

    records = queue.evaluate_block(
        block_number=10,
        block_hash="0xblk10",
        block_timestamp=100,
        base_fee=1000000000,
        evaluation_node_epoch=99.5,  # Arrival was before fill!
        pools_catalog={pool.pool_address: pool},
        exact_gas_map=exact_gas,
        effective_gas_price=1,
        fill_events=fill_events,
    )

    assert len(records) == 1
    rec = records[0]
    assert rec.on_chain_fill_detected is True
    # Because quote_completed_timestamp (time.time() ~ 1.7e9) > fill_time (100.0)
    assert rec.quote_completed_timestamp > fill_time
    assert rec.is_late_evaluation is True
    assert rec.first_profitable_claimable is False

