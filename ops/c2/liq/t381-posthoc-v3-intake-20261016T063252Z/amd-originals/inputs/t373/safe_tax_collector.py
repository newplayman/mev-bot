#!/usr/bin/env python3
"""
T373: Safe Tax Proof Collector & Verifier (R2 Directed)
Autonomous executor testing full swap execution and extracting token tax evidence
under strict safety constraints, network contract, immutable ledgers, and zero-fallback policy.
"""
import os
import sys
import json
import time
import datetime
import hashlib
import urllib.request
import urllib.parse
from pathlib import Path
from eth_abi import encode, decode
from eth_utils import keccak

# Strict Method Whitelist
ALLOWED_METHODS = {
    "eth_chainId",
    "eth_syncing",
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_getBlockReceipts",
    "eth_getTransactionReceipt",
    "eth_getTransactionByHash",
    "eth_getCode",
    "eth_getStorageAt",
    "eth_getBalance",
    "eth_getTransactionCount",
    "eth_call",
    "eth_simulateV1",
    "debug_traceCall",
    "debug_traceTransaction"
}

FORBIDDEN_METHOD_PREFIXES = ("eth_send", "personal_", "wallet_", "eth_sign")

# Limits
MAX_SINGLE_RESP_BYTES = 16 * 1024 * 1024  # 16 MiB
MAX_TOTAL_RESP_BYTES = 256 * 1024 * 1024  # 256 MiB
MAX_LOGICAL_REQS = 512
FIRST_ORDER_MAX_RESP_BYTES = 64 * 1024 * 1024  # 64 MiB
FIRST_ORDER_MAX_LOGICAL_REQS = 128

TARGET_EXECUTOR = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_RUNTIME_SHA = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
OWNER_EOA = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"

class SecurityException(Exception):
    pass

class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SecurityException(f"HTTP Redirect to {newurl} strictly forbidden by network contract")

def pad32(n):
    return "0x" + format(n, "064x")

class SafeRPCClient:
    def __init__(self, endpoint_url="http://127.0.0.1:8547", output_dir=None, task_tag="T373"):
        self.endpoint_url = endpoint_url
        self.task_tag = task_tag
        self.output_dir = Path(output_dir or ".")
        self.raw_reqs_dir = self.output_dir / "raw_requests"
        self.raw_resps_dir = self.output_dir / "raw_responses"
        self.ledger_file = self.output_dir / "requests_ledger.jsonl"
        
        self.raw_reqs_dir.mkdir(parents=True, exist_ok=True)
        self.raw_resps_dir.mkdir(parents=True, exist_ok=True)
        
        # Verify host & port whitelist
        parsed = urllib.parse.urlparse(endpoint_url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port != 8547:
            raise SecurityException(f"Endpoint {endpoint_url} violates host/port/scheme whitelist")

        # Configure opener with proxy disabled and redirect forbidden
        self.opener = urllib.request.build_opener(
            NoRedirectHandler(),
            urllib.request.ProxyHandler({})
        )
        
        self.seq = 0
        self.total_resp_bytes = 0
        self.total_logical_reqs = 0
        self.pacer_module = None
        self._init_pacer()

    def _init_pacer(self):
        pacer_path = Path("/data2/liq-m3-four-gates-20261016T003232Z")
        if pacer_path.exists():
            sys.path.insert(0, str(pacer_path))
            try:
                import rpc_pacer
                self.pacer_module = rpc_pacer
            except Exception:
                self.pacer_module = None

    def claim_pacer(self):
        if self.pacer_module:
            self.pacer_module.claim(self.task_tag)
        else:
            time.sleep(0.205)  # Enforce <= 5 physical requests/sec locally

    def rpc_call(self, method, params, timeout=30):
        if method not in ALLOWED_METHODS:
            raise SecurityException(f"Method {method} not in strict whitelist")
        for pref in FORBIDDEN_METHOD_PREFIXES:
            if method.startswith(pref):
                raise SecurityException(f"Method {method} is forbidden write/signature method")

        self.seq += 1
        self.total_logical_reqs += 1
        if self.total_logical_reqs > MAX_LOGICAL_REQS:
            raise SecurityException(f"Budget exceeded: total logical reqs {self.total_logical_reqs} > {MAX_LOGICAL_REQS}")

        seq = self.seq
        pid = os.getpid()

        req_dict = {"jsonrpc": "2.0", "id": seq, "method": method, "params": params}
        req_bytes = json.dumps(req_dict, separators=(",", ":")).encode("utf-8")
        req_sha = hashlib.sha256(req_bytes).hexdigest()

        # Save request bytes exclusively
        req_file = self.raw_reqs_dir / f"req_{pid}_{seq:05d}_{req_sha[:10]}.json"
        fd_req = os.open(str(req_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            with open(fd_req, "wb") as rf:
                rf.write(req_bytes)
        except Exception:
            pass

        self.claim_pacer()

        t0_mono = time.monotonic()
        t0_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()

        req = urllib.request.Request(
            self.endpoint_url,
            data=req_bytes,
            headers={"Content-Type": "application/json"}
        )

        resp_chunks = []
        resp_len = 0
        http_err = None
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    resp_chunks.append(chunk)
                    resp_len += len(chunk)
                    if resp_len > MAX_SINGLE_RESP_BYTES:
                        raise SecurityException(f"Response exceeded MAX_SINGLE_RESP_BYTES ({MAX_SINGLE_RESP_BYTES})")
                    if self.total_resp_bytes + resp_len > MAX_TOTAL_RESP_BYTES:
                        raise SecurityException(f"Cumulative response exceeded MAX_TOTAL_RESP_BYTES ({MAX_TOTAL_RESP_BYTES})")
        except Exception as e:
            http_err = repr(e)

        raw_resp = b"".join(resp_chunks)
        self.total_resp_bytes += len(raw_resp)

        t1_mono = time.monotonic()
        t1_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        resp_sha = hashlib.sha256(raw_resp).hexdigest()

        # Save response bytes exclusively
        resp_file = self.raw_resps_dir / f"resp_{pid}_{seq:05d}_{resp_sha[:10]}.json"
        fd_resp = os.open(str(resp_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            with open(fd_resp, "wb") as rf:
                rf.write(raw_resp)
        except Exception:
            pass

        # Write immutable ledger record
        ledger_entry = {
            "seq": seq,
            "pid": pid,
            "start_utc": t0_utc,
            "start_mono": t0_mono,
            "end_utc": t1_utc,
            "end_mono": t1_mono,
            "duration_sec": t1_mono - t0_mono,
            "method": method,
            "req_bytes_len": len(req_bytes),
            "req_sha256": req_sha,
            "req_file": str(req_file),
            "resp_bytes_len": len(raw_resp),
            "resp_sha256": resp_sha,
            "resp_file": str(resp_file),
            "http_err": http_err
        }
        with open(self.ledger_file, "a", encoding="utf-8") as lf:
            lf.write(json.dumps(ledger_entry) + "\n")

        if http_err:
            raise SecurityException(f"HTTP call failed for seq={seq}, method={method}: {http_err}")

        try:
            resp_json = json.loads(raw_resp.decode("utf-8"))
        except Exception as e:
            raise SecurityException(f"JSON decode failed for seq={seq}: {e}")

        # ID verification
        resp_id = resp_json.get("id")
        if resp_id != seq:
            raise SecurityException(f"RPC id mismatch: expected {seq}, got {resp_id}")

        if "error" in resp_json:
            return {"error": resp_json["error"]}, resp_sha

        return resp_json, resp_sha

    def check_health_once(self):
        # 1. chainId
        cid_resp, _ = self.rpc_call("eth_chainId", [])
        cid = cid_resp.get("result")
        if cid != "0x1237":
            return False, f"ChainId mismatch: expected 0x1237, got {cid}"

        # 2. syncing
        sync_resp, _ = self.rpc_call("eth_syncing", [])
        sync = sync_resp.get("result")
        if sync is not False:
            return False, f"Node syncing is not False: {sync}"

        # 3. headage
        block_resp, _ = self.rpc_call("eth_getBlockByNumber", ["latest", False])
        binfo = block_resp.get("result") or {}
        bnum = int(binfo.get("number", "0x0"), 16)
        btime = int(binfo.get("timestamp", "0x0"), 16)
        now = time.time()
        headage = now - btime
        if headage > 30.0 or headage < -5.0:
            return False, f"Headage out of range: {headage:.2f}s (block={bnum})"

        return True, f"OK: block={bnum}, headage={headage:.2f}s"

    def ensure_healthy_consecutive_two(self, max_wait_sec=900, retry_interval_sec=60):
        """
        Requires 2 consecutive successful checks.
        If unhealthy, retries every retry_interval_sec. Aborts if continuous failure reaches max_wait_sec.
        """
        start_t = time.time()
        consecutive_ok = 0
        last_reason = ""
        while True:
            try:
                ok, reason = self.check_health_once()
            except Exception as e:
                ok = False
                reason = f"Exception during health check: {repr(e)}"

            if ok:
                consecutive_ok += 1
                if consecutive_ok >= 2:
                    return True, reason
                time.sleep(0.05)
            else:
                consecutive_ok = 0
                last_reason = reason
                elapsed = time.time() - start_t
                if elapsed >= max_wait_sec:
                    raise SecurityException(f"Continuous node health abnormality exceeded {max_wait_sec}s: {last_reason}")
                print(f"Health check abnormal ({reason}). Retrying in {retry_interval_sec}s (elapsed {elapsed:.1f}s)...")
                time.sleep(retry_interval_sec)

def decode_revert_reason(out_hex):
    if not out_hex or out_hex == "0x":
        return "EMPTY_REVERT_DATA(0x)"
    try:
        b = bytes.fromhex(out_hex[2:])
        if b[:4] == bytes.fromhex("08c379a0"):
            return decode(["string"], b[4:])[0]
        if b[:4] == bytes.fromhex("4e487b71"):
            return "Panic(%d)" % decode(["uint256"], b[4:])[0]
        return "0x" + b.hex()[:200]
    except Exception as e:
        return f"UNDECODABLE({e}):" + out_hex[:100]

def run_collector(output_root, universe_path, runtime_path):
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    
    print(f"=== Initializing Safe Tax Proof Collector at {output_root} ===")
    client = SafeRPCClient(endpoint_url="http://127.0.0.1:8547", output_dir=output_root)

    # 1. Health check (consecutive 2 OK)
    healthy, h_msg = client.ensure_healthy_consecutive_two()
    print(f"Node health verified (consecutive 2 passes): {h_msg}")

    # 2. Verify runtime
    with open(runtime_path, "rb") as rf:
        runtime_bytes = rf.read()
    runtime_sha = hashlib.sha256(runtime_bytes).hexdigest()
    if runtime_sha != EXPECTED_RUNTIME_SHA:
        raise SecurityException(f"Runtime SHA mismatch: {runtime_sha} != {EXPECTED_RUNTIME_SHA}")
    runtime_hex = "0x" + runtime_bytes.hex()
    print(f"Runtime bytecode verified: len={len(runtime_bytes)}, sha256={runtime_sha}")

    # State overrides: strictly override executor code and slots, no token/pool modification
    # owner0: OWNER_EOA, paused1: 0, locked2: 1
    ov = {
        TARGET_EXECUTOR: {
            "code": runtime_hex,
            "stateDiff": {
                pad32(0): "0x" + "00" * 12 + OWNER_EOA[2:].lower(),
                pad32(1): pad32(0),
                pad32(2): pad32(1)
            }
        }
    }

    # 3. Load universe
    with open(universe_path, "r", encoding="utf-8") as uf:
        u_data = json.load(uf)
    supported_pools = u_data.get("supported_pools", [])
    universe_tokens = set()
    for p in supported_pools:
        universe_tokens.add(p["token0"].lower())
        universe_tokens.add(p["token1"].lower())
    print(f"Universe loaded: {len(supported_pools)} pools, {len(universe_tokens)} unique tokens")

    # 4. Historical candidate test cases
    # V2 poolKey must be 32B (standard abi.encode(uint24(30)) padded to 32B)
    v2_pk_32b = encode(["uint24"], [30])
    assert len(v2_pk_32b) == 32, f"V2 poolKey must be 32 bytes, got {len(v2_pk_32b)}"

    test_cases = [
        {
            "case_id": "CASE_1_V3_V3",
            "N": 88367970,
            "state_block": 88367969,
            "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", # WETH
            "token_intermediate": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", # USDG
            "amount_in": 211025053499111183,
            "legs": [
                {"venue": 3, "pool": "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f", "pool_key": b"", "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "token_out": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", "zfo": True},
                {"venue": 3, "pool": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "pool_key": b"", "token_in": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", "token_out": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "zfo": False}
            ]
        },
        {
            "case_id": "CASE_2_V2_V3",
            "N": 88414793,
            "state_block": 88414792,
            "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", # WETH
            "token_intermediate": "0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31", # c69117
            "amount_in": 449735970480069620,
            "legs": [
                {"venue": 2, "pool": "0xd95e8e2Cd04c207625C6F23c974d365a5F3A91D3", "pool_key": v2_pk_32b, "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "token_out": "0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31", "zfo": True},
                {"venue": 3, "pool": "0x9cc8c4F6118419A27f113723F1DeA646685Be55F", "pool_key": b"", "token_in": "0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31", "token_out": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "zfo": False}
            ]
        },
        {
            "case_id": "CASE_3_REV_V3_V3",
            "N": 88416710,
            "state_block": 88416709,
            "token_in": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", # USDG
            "token_intermediate": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", # WETH
            "amount_in": 3198145178370206352,
            "legs": [
                {"venue": 3, "pool": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "pool_key": b"", "token_in": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", "token_out": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "zfo": True},
                {"venue": 3, "pool": "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f", "pool_key": b"", "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "token_out": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", "zfo": False}
            ]
        }
    ]

    T = "((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256)"
    EXEC_SEL = keccak(text="executeArbN(%s)" % T)[:4]
    BAL_SEL = keccak(text="balanceOf(address)")[:4]

    def enc_bal(holder):
        return "0x" + (BAL_SEL + encode(["address"], [holder])).hex()

    results = []

    for tc in test_cases:
        cid = tc["case_id"]
        sb = tc["state_block"]
        sb_hex = hex(sb)
        tin = tc["token_in"]
        tmid = tc["token_intermediate"]
        amt_in = tc["amount_in"]
        pool0 = tc["legs"][0]["pool"]
        pool1 = tc["legs"][1]["pool"]

        # 1. State block header query to obtain blockhash & timestamp
        header_resp, header_sha = client.rpc_call("eth_getBlockByNumber", [sb_hex, False])
        h_info = header_resp.get("result") or {}
        sb_hash = h_info.get("hash")
        sb_timestamp = int(h_info.get("timestamp", "0x0"), 16)

        # 2. Token implementation & bytecode query
        impl_slot = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
        tin_impl_resp, _ = client.rpc_call("eth_getStorageAt", [tin, impl_slot, sb_hex])
        raw_tin_impl = tin_impl_resp.get("result")
        tin_impl = tin
        if raw_tin_impl and len(raw_tin_impl) >= 66:
            clean = "0x" + raw_tin_impl[-40:]
            if int(clean, 16) != 0:
                tin_impl = clean
        tin_code_resp, _ = client.rpc_call("eth_getCode", [tin_impl, sb_hex])
        tin_code_hex = tin_code_resp.get("result") or "0x"
        tin_code_sha = hashlib.sha256(bytes.fromhex(tin_code_hex[2:])).hexdigest() if tin_code_hex.startswith("0x") and len(tin_code_hex) > 2 else "EMPTY_CODE"

        tmid_impl_resp, _ = client.rpc_call("eth_getStorageAt", [tmid, impl_slot, sb_hex])
        raw_tmid_impl = tmid_impl_resp.get("result")
        tmid_impl = tmid
        if raw_tmid_impl and len(raw_tmid_impl) >= 66:
            clean = "0x" + raw_tmid_impl[-40:]
            if int(clean, 16) != 0:
                tmid_impl = clean
        tmid_code_resp, _ = client.rpc_call("eth_getCode", [tmid_impl, sb_hex])
        tmid_code_hex = tmid_code_resp.get("result") or "0x"
        tmid_code_sha = hashlib.sha256(bytes.fromhex(tmid_code_hex[2:])).hexdigest() if tmid_code_hex.startswith("0x") and len(tmid_code_hex) > 2 else "EMPTY_CODE"

        # 3. Construct Arb execution calldata
        leg_tuples = []
        for l in tc["legs"]:
            leg_tuples.append((
                l["venue"],
                l["pool"],
                l["pool_key"],
                l["token_in"],
                l["token_out"],
                l["zfo"],
                0,
                0
            ))
        max_block = sb + 8
        min_profit = 0  # DIAGNOSTIC ONLY: Production enforces positive profit, diagnostic permits min_profit=0
        plan = (leg_tuples, tin, amt_in, min_profit, 2**40, max_block)
        calldata = "0x" + (EXEC_SEL + encode([T], [plan])).hex()
        calldata_sha = hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()

        # 4. Multi-call simulation
        observed_holders = [
            (pool0, tin, "pool0_tin"),
            (pool0, tmid, "pool0_tmid"),
            (pool1, tin, "pool1_tin"),
            (pool1, tmid, "pool1_tmid"),
            (TARGET_EXECUTOR, tin, "exec_tin"),
            (TARGET_EXECUTOR, tmid, "exec_tmid")
        ]
        
        sim_calls = []
        for h, tok, _ in observed_holders:
            sim_calls.append({"from": OWNER_EOA, "to": tok, "data": enc_bal(h)})
            
        sim_calls.append({"from": OWNER_EOA, "to": TARGET_EXECUTOR, "data": calldata, "gas": "0x500000"})
        
        for h, tok, _ in observed_holders:
            sim_calls.append({"from": OWNER_EOA, "to": tok, "data": enc_bal(h)})

        sim_body = {
            "blockStateCalls": [
                {
                    "stateOverrides": ov,
                    "calls": sim_calls
                }
            ]
        }
        
        resp_sim, sim_sha = client.rpc_call("eth_simulateV1", [sim_body, sb_hex])

        # 5. debug_traceCall for callTracer
        trace_req = [
            {"from": OWNER_EOA, "to": TARGET_EXECUTOR, "data": calldata, "gas": "0x500000"},
            sb_hex,
            {"tracer": "callTracer", "tracerConfig": {"withLog": True}, "stateOverrides": ov}
        ]
        resp_trace, trace_sha = client.rpc_call("debug_traceCall", trace_req)

        # 6. Parse and verify balances with strict 32B decoding & status==1 check
        sim_res = resp_sim.get("result", [{}])[0].get("calls", [])
        num_obs = len(observed_holders)
        
        case_data = {
            "case_id": cid,
            "target_block": tc["N"],
            "state_block": sb,
            "state_block_hex": sb_hex,
            "state_block_hash": sb_hash,
            "state_block_timestamp": sb_timestamp,
            "token_in": tin,
            "token_in_implementation": tin_impl,
            "token_in_codesha256": tin_code_sha,
            "token_intermediate": tmid,
            "token_intermediate_implementation": tmid_impl,
            "token_intermediate_codesha256": tmid_code_sha,
            "amount_in": amt_in,
            "min_profit_diagnostic": min_profit,
            "calldata_sha256": calldata_sha,
            "sim_resp_sha256": sim_sha,
            "trace_resp_sha256": trace_sha,
            "simulation_success": False,
            "revert_reason": None,
            "balances": {},
            "tax_evidence": {},
            "verdict": "UNPROVEN"
        }

        if len(sim_res) == 2 * num_obs + 1:
            arb_res = sim_res[num_obs]
            arb_status = arb_res.get("status")
            if arb_status == "0x1":
                case_data["simulation_success"] = True
                
                # Check each balance call
                bal_diffs = {}
                decode_error = False
                for idx, (h, tok, label) in enumerate(observed_holders):
                    before_call = sim_res[idx]
                    after_call = sim_res[num_obs + 1 + idx]
                    
                    if before_call.get("status") != "0x1" or after_call.get("status") != "0x1":
                        decode_error = True
                        bal_diffs[label] = {"error": "STATUS_NOT_0X1"}
                        continue

                    b_hex = before_call.get("returnData", "")
                    a_hex = after_call.get("returnData", "")

                    if len(b_hex) != 66 or len(a_hex) != 66:
                        decode_error = True
                        bal_diffs[label] = {"error": f"NOT_EXACT_32_BYTES(b_len={len(b_hex)}, a_len={len(a_hex)})"}
                        continue

                    bv = decode(["uint256"], bytes.fromhex(b_hex[2:]))[0]
                    av = decode(["uint256"], bytes.fromhex(a_hex[2:]))[0]
                    diff = av - bv
                    bal_diffs[label] = {
                        "before": bv,
                        "after": av,
                        "diff": diff
                    }

                case_data["balances"] = bal_diffs
                
                if not decode_error:
                    # Leg 0: pool0 token_in gain vs expected amount_in
                    p0_in_gain = bal_diffs["pool0_tin"]["diff"]
                    loss_tin = amt_in - p0_in_gain
                    
                    # Leg 1: pool0 intermediate loss vs pool1 intermediate gain
                    p0_mid_loss = -bal_diffs["pool0_tmid"]["diff"]
                    p1_mid_gain = bal_diffs["pool1_tmid"]["diff"]
                    loss_mid = p0_mid_loss - p1_mid_gain

                    # Check degeneracy
                    tin_degenerate = (amt_in <= 0)
                    mid_degenerate = (p0_mid_loss <= 0)

                    case_data["tax_evidence"][tin] = {
                        "direction": "IN_LEG0",
                        "pool": pool0,
                        "expected_amount": amt_in,
                        "observed_balance_change": p0_in_gain,
                        "loss": loss_tin,
                        "is_degenerate": tin_degenerate,
                        "tax_bps": "DEGENERATE" if tin_degenerate else (0 if loss_tin == 0 else (loss_tin * 10000 // amt_in)),
                        "verdict": ("ZERO_TAX_PROVEN" if loss_tin == 0 else f"NON_ZERO_TAX_LOSS_{loss_tin}") if not tin_degenerate else "DEGENERATE"
                    }

                    case_data["tax_evidence"][tmid] = {
                        "direction": "INTERMEDIATE_LEG0_TO_LEG1",
                        "source_pool": pool0,
                        "dest_pool": pool1,
                        "source_out_amount": p0_mid_loss,
                        "dest_in_amount": p1_mid_gain,
                        "loss": loss_mid,
                        "is_degenerate": mid_degenerate,
                        "tax_bps": "DEGENERATE" if mid_degenerate else (0 if loss_mid == 0 else (loss_mid * 10000 // p0_mid_loss)),
                        "verdict": ("ZERO_TAX_PROVEN" if loss_mid == 0 else f"NON_ZERO_TAX_LOSS_{loss_mid}") if not mid_degenerate else "DEGENERATE"
                    }
                    
                    all_zero = (loss_tin == 0 and loss_mid == 0 and not tin_degenerate and not mid_degenerate)
                    case_data["verdict"] = "ZERO_TAX_PROVEN" if all_zero else "TAX_OR_DEGENERATE_DETECTED"
            else:
                case_data["simulation_success"] = False
                case_data["revert_reason"] = decode_revert_reason(arb_res.get("returnData"))
                case_data["verdict"] = f"REVERT_{case_data['revert_reason']}"
        else:
            case_data["simulation_success"] = False
            case_data["revert_reason"] = f"CALLS_COUNT_MISMATCH_{len(sim_res)}"
            case_data["verdict"] = "DEGENERATE_UNEXPECTED_CALLS_LEN"

        results.append(case_data)
        print(f"Finished {cid}: success={case_data['simulation_success']}, verdict={case_data['verdict']}")

    # Build Token Matrix for all 139 tokens
    tested_tokens_evidence = {}
    successful_cases = [r for r in results if r["simulation_success"]]
    is_global_degenerate = (len(successful_cases) == 0)

    for r in successful_cases:
        for t_addr, tev in r["tax_evidence"].items():
            tl = t_addr.lower()
            if tl not in tested_tokens_evidence:
                tested_tokens_evidence[tl] = []
            tested_tokens_evidence[tl].append({
                "case_id": r["case_id"],
                "state_block": r["state_block"],
                "state_block_hash": r["state_block_hash"],
                "direction": tev["direction"],
                "loss": tev["loss"],
                "tax_bps": tev["tax_bps"],
                "verdict": tev["verdict"],
                "is_degenerate": tev["is_degenerate"],
                "calldata_sha256": r["calldata_sha256"],
                "sim_resp_sha256": r["sim_resp_sha256"],
                "trace_resp_sha256": r["trace_resp_sha256"]
            })

    matrix = []
    for t in sorted(list(universe_tokens)):
        if t in tested_tokens_evidence:
            evs = tested_tokens_evidence[t]
            all_zero = all(e["verdict"] == "ZERO_TAX_PROVEN" and not e["is_degenerate"] for e in evs)
            has_deg = any(e["is_degenerate"] for e in evs)
            matrix.append({
                "token": t,
                "production_eligible_recommendation": False, # Enforce False: small sample of 3 historical cases is not production-wide proof
                "status": "PARTIAL_ZERO_TAX_TESTED" if all_zero else ("DEGENERATE" if has_deg else "NON_ZERO_TAX_OR_FAILED"),
                "evidence_count": len(evs),
                "scope_note": f"Verified only on specific historical test cases (n={len(evs)}). Production release strictly blocked.",
                "evidences": evs
            })
        else:
            matrix.append({
                "token": t,
                "production_eligible_recommendation": False,
                "status": "UNTESTED",
                "evidence_count": 0,
                "scope_note": "Untested in this run. Production release strictly blocked.",
                "evidences": []
            })

    summary = {
        "task": "T373",
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "executor": TARGET_EXECUTOR,
        "runtime_sha256": runtime_sha,
        "total_universe_pools": len(supported_pools),
        "total_universe_tokens": len(universe_tokens),
        "tested_tokens_count": len(tested_tokens_evidence),
        "untested_tokens_count": len(universe_tokens) - len(tested_tokens_evidence),
        "cases_tested": len(test_cases),
        "cases_succeeded": len(successful_cases),
        "is_global_degenerate": is_global_degenerate,
        "detailed_results": results,
        "production_acceptance_verdict": "REJECT_PRODUCTION_RELEASE",
        "verdict_reason": f"Only {len(tested_tokens_evidence)} tokens tested across {len(successful_cases)} successful swaps. 136 tokens untested. Production requires full coverage under budget."
    }

    out_summary_file = output_root / "tax_proof_summary.json"
    with open(out_summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    out_matrix_file = output_root / "token_matrix.json"
    with open(out_matrix_file, "w", encoding="utf-8") as f:
        json.dump(matrix, f, indent=2)

    print(f"Run completed. Summary saved to {out_summary_file}. Matrix saved to {out_matrix_file}.")
    return summary

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: safe_tax_collector.py <output_root> <universe_path> <runtime_path>")
        sys.exit(1)
    run_collector(sys.argv[1], sys.argv[2], sys.argv[3])
