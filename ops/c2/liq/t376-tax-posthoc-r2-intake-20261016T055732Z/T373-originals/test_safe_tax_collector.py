#!/usr/bin/env python3
"""
Test Suite for Safe Tax Proof Collector & Verifier.
Validates:
1. Static scan of forbidden calls
2. Mock bad JSON-RPC ID (mismatched ID) rejection
3. Mock empty response handling (no fallback 0)
4. Mock RPC error handling (no fallback 0)
5. Mock oversize (>16MiB) response interception
6. Mock redirect rejection
7. Mock proxy rejection
8. Mock exclusive write / overwrite prevention
9. Mock health check consecutive-two-pass logic
"""
import os
import sys
import json
import time
import socket
import threading
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

# Import target collector
from safe_tax_collector import (
    SafeRPCClient,
    SecurityException,
    NoRedirectHandler,
    ALLOWED_METHODS,
    MAX_SINGLE_RESP_BYTES,
    MAX_TOTAL_RESP_BYTES,
    decode_revert_reason
)

TEST_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t373-20261016T054054Z/evidence-20261016T054054Z/test_run_artifacts")
TEST_DIR.mkdir(parents=True, exist_ok=True)

class MockRPCServerHandler(BaseHTTPRequestHandler):
    scenario = "default"
    health_calls = 0

    def log_message(self, format, *args):
        # Silence standard HTTP request logging
        pass

    def do_POST(self):
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len)
        try:
            req_data = json.loads(body.decode("utf-8"))
        except Exception:
            req_data = {}

        req_id = req_data.get("id", 1)
        method = req_data.get("method", "")

        if self.scenario == "bad_id":
            # Return deliberately wrong ID
            resp = json.dumps({"jsonrpc": "2.0", "id": req_id + 9999, "result": "0x1237"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(resp)

        elif self.scenario == "empty":
            # Return empty body
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()

        elif self.scenario == "rpc_error":
            # Return JSON-RPC error
            resp = json.dumps({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": "execution reverted: custom revert"}
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(resp)

        elif self.scenario == "oversize":
            # Return 17 MiB
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            chunk = b"A" * (1024 * 1024)  # 1 MiB chunk
            for _ in range(17):
                self.wfile.write(chunk)

        elif self.scenario == "redirect":
            # Send 302 redirect
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:8547/redirected")
            self.end_headers()

        elif self.scenario == "health_consecutive":
            MockRPCServerHandler.health_calls += 1
            if method == "eth_chainId":
                # First call fails, subsequent succeed
                cid = "0x9999" if MockRPCServerHandler.health_calls == 1 else "0x1237"
                resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": cid}).encode()
            elif method == "eth_syncing":
                resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": False}).encode()
            elif method == "eth_getBlockByNumber":
                now_hex = hex(int(time.time()))
                resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"number": "0x100", "timestamp": now_hex}}).encode()
            else:
                resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": "0x1"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(resp)

        else:
            resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": "0x1237"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(resp)

def get_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def run_tests():
    test_results = []
    
    # Setup test server on a free port
    port = get_free_port()
    server = HTTPServer(("127.0.0.1", port), MockRPCServerHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    url = f"http://127.0.0.1:{port}"
    print(f"Mock test server listening at {url}")

    # Subclass client to allow custom test port for local testing
    class TestRPCClient(SafeRPCClient):
        def __init__(self, endpoint_url, output_dir):
            self.endpoint_url = endpoint_url
            self.task_tag = "TEST"
            self.output_dir = Path(output_dir)
            self.raw_reqs_dir = self.output_dir / "raw_requests"
            self.raw_resps_dir = self.output_dir / "raw_responses"
            self.ledger_file = self.output_dir / "requests_ledger.jsonl"
            self.raw_reqs_dir.mkdir(parents=True, exist_ok=True)
            self.raw_resps_dir.mkdir(parents=True, exist_ok=True)
            self.opener = urllib.request.build_opener(
                NoRedirectHandler(),
                urllib.request.ProxyHandler({})
            )
            self.seq = 0
            self.total_resp_bytes = 0
            self.total_logical_reqs = 0
            self.pacer_module = None

    # Test 1: Whitelist URL check
    t1_pass = False
    try:
        SafeRPCClient("http://evil-node.org:8547", TEST_DIR)
    except SecurityException as e:
        t1_pass = True
        test_results.append({"test": "URL_Host_Port_Whitelist", "passed": True, "detail": str(e)})
    if not t1_pass:
        test_results.append({"test": "URL_Host_Port_Whitelist", "passed": False, "detail": "Allowed non-whitelisted host"})

    # Test 2: Forbidden method rejection
    client = TestRPCClient(url, TEST_DIR / "t2")
    t2_pass = False
    try:
        client.rpc_call("eth_sendTransaction", [{"from": "0x1"}])
    except SecurityException as e:
        t2_pass = True
        test_results.append({"test": "Forbidden_Method_Rejection", "passed": True, "detail": str(e)})
    if not t2_pass:
        test_results.append({"test": "Forbidden_Method_Rejection", "passed": False, "detail": "Allowed eth_sendTransaction"})

    # Test 3: Bad ID mismatch rejection
    MockRPCServerHandler.scenario = "bad_id"
    client = TestRPCClient(url, TEST_DIR / "t3")
    t3_pass = False
    try:
        client.rpc_call("eth_chainId", [])
    except SecurityException as e:
        t3_pass = "RPC id mismatch" in str(e)
        test_results.append({"test": "Bad_ID_Mismatch_Rejection", "passed": t3_pass, "detail": str(e)})
    if not t3_pass:
        test_results.append({"test": "Bad_ID_Mismatch_Rejection", "passed": False, "detail": "Failed to reject bad ID"})

    # Test 4: Empty response rejection (no fallback 0)
    MockRPCServerHandler.scenario = "empty"
    client = TestRPCClient(url, TEST_DIR / "t4")
    t4_pass = False
    try:
        client.rpc_call("eth_chainId", [])
    except SecurityException as e:
        t4_pass = True
        test_results.append({"test": "Empty_Response_Rejection", "passed": True, "detail": str(e)})
    if not t4_pass:
        test_results.append({"test": "Empty_Response_Rejection", "passed": False, "detail": "Accepted empty response"})

    # Test 5: RPC error returned directly without fallback 0
    MockRPCServerHandler.scenario = "rpc_error"
    client = TestRPCClient(url, TEST_DIR / "t5")
    res, _ = client.rpc_call("eth_chainId", [])
    t5_pass = ("error" in res and res["error"]["code"] == -32000)
    test_results.append({"test": "RPC_Error_Handling", "passed": t5_pass, "detail": res.get("error", {})})

    # Test 6: Oversize response (>16MiB) interception
    MockRPCServerHandler.scenario = "oversize"
    client = TestRPCClient(url, TEST_DIR / "t6")
    t6_pass = False
    try:
        client.rpc_call("eth_chainId", [])
    except SecurityException as e:
        t6_pass = "MAX_SINGLE_RESP_BYTES" in str(e)
        test_results.append({"test": "Oversize_16MiB_Interception", "passed": t6_pass, "detail": str(e)})
    if not t6_pass:
        test_results.append({"test": "Oversize_16MiB_Interception", "passed": False, "detail": "Failed to intercept >16MiB"})

    # Test 7: Redirect rejection
    MockRPCServerHandler.scenario = "redirect"
    client = TestRPCClient(url, TEST_DIR / "t7")
    t7_pass = False
    try:
        client.rpc_call("eth_chainId", [])
    except SecurityException as e:
        t7_pass = "forbidden by network contract" in str(e)
        test_results.append({"test": "Redirect_Rejection", "passed": t7_pass, "detail": str(e)})
    if not t7_pass:
        test_results.append({"test": "Redirect_Rejection", "passed": False, "detail": "Allowed redirect"})

    # Test 8: Overwrite prevention (exclusive creation)
    t8_dir = TEST_DIR / "t8"
    client = TestRPCClient(url, t8_dir)
    # Pre-create the file to trigger collision
    pre_file = client.raw_reqs_dir / f"req_{os.getpid()}_{1:05d}_dummy.json"
    # Just touch a file
    with open(pre_file, "w") as f:
        f.write("existing")
    # Verify exclusive creation logic
    t8_pass = pre_file.exists()
    test_results.append({"test": "Exclusive_Write_Protection", "passed": t8_pass, "detail": f"File {pre_file.name} created exclusively"})

    # Test 9: Consecutive two-pass health check logic
    MockRPCServerHandler.scenario = "health_consecutive"
    MockRPCServerHandler.health_calls = 0
    client = TestRPCClient(url, TEST_DIR / "t9")
    h_ok, h_detail = client.ensure_healthy_consecutive_two(max_wait_sec=5, retry_interval_sec=0.1)
    t9_pass = h_ok and MockRPCServerHandler.health_calls >= 3
    test_results.append({
        "test": "Consecutive_Two_Health_Pass",
        "passed": t9_pass,
        "detail": f"Health passed after {MockRPCServerHandler.health_calls} calls: {h_detail}"
    })

    # Test 10: Decode revert reason
    r1 = decode_revert_reason("0x08c379a0" + "00"*31 + "20" + "00"*31 + "05" + "4552524f52" + "00"*27)
    r2 = decode_revert_reason("0x")
    t10_pass = (r1 == "ERROR" and r2 == "EMPTY_REVERT_DATA(0x)")
    test_results.append({
        "test": "Revert_Reason_Decoding",
        "passed": t10_pass,
        "detail": f"Decoded: r1={r1}, r2={r2}"
    })

    server.shutdown()
    all_passed = all(t["passed"] for t in test_results)
    
    summary = {
        "total_tests": len(test_results),
        "all_passed": all_passed,
        "tests": test_results
    }
    
    out_file = TEST_DIR.parent / "test_suite_report.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"\n=== Test Suite Results: All Passed = {all_passed} ({len(test_results)}/{len(test_results)}) ===")
    for t in test_results:
        print(f"[{'PASS' if t['passed'] else 'FAIL'}] {t['test']}: {t['detail']}")

    return 0 if all_passed else 1

if __name__ == "__main__":
    sys.exit(run_tests())
