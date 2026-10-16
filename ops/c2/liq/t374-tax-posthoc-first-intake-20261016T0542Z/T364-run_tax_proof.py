#!/usr/bin/env python3
"""
T364: TAX-PROOF Actual Executor Full-Swap Tax Evidence
Autonomous executor testing full swap execution and extracting token tax evidence.
"""
import os, sys, json, time, datetime, hashlib, base64, urllib.request
from eth_abi import encode, decode
from eth_utils import keccak

sys.path.append("/data2/liq-m3-four-gates-20261016T003232Z")
import rpc_pacer

AMD_ROOT = "/data2/liq-t364-20261016T051623Z"
RPC_RAW_DIR = os.path.join(AMD_ROOT, "rpc_raw")
SCRIPTS_DIR = os.path.join(AMD_ROOT, "scripts")
OUT_DIR = os.path.join(AMD_ROOT, "out")
REQS_LOG = os.path.join(AMD_ROOT, "requests.jsonl")

os.makedirs(RPC_RAW_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)

TARGET_EXECUTOR = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_RUNTIME_SHA = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
RUNTIME_FILE = "/data2/liq-deployed-runtime-adc63869-20261016T023512Z/runtime.bin"
OWNER_EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
UNIVERSE_PATH = "/data2/liq-universe-quality-r2-20261016T035544Z/universe.json"

g_seq = 0

def pad32(n):
    return "0x" + format(n, "064x")

def rpc_call(method, params):
    global g_seq
    g_seq += 1
    seq = g_seq
    rpc_pacer.claim("T364")
    
    t0_mono = time.monotonic()
    t0_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    
    body_dict = {"jsonrpc": "2.0", "id": seq, "method": method, "params": params}
    body_str = json.dumps(body_dict, separators=(",", ":"))
    body_bytes = body_str.encode("utf-8")
    
    req = urllib.request.Request(
        "http://127.0.0.1:8547",
        data=body_bytes,
        headers={"Content-Type": "application/json"}
    )
    raw_resp = b""
    err = None
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw_resp = resp.read()
    except Exception as e:
        err = repr(e)
        
    t1_mono = time.monotonic()
    t1_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    resp_sha = hashlib.sha256(raw_resp).hexdigest()
    resp_b64 = base64.b64encode(raw_resp).decode("ascii")
    
    resp_file = os.path.join(RPC_RAW_DIR, f"{seq:05d}.json")
    with open(resp_file, "wb") as rf:
        rf.write(raw_resp)
        
    log_entry = {
        "seq": seq,
        "pid": os.getpid(),
        "start_utc": t0_utc,
        "start_mono": t0_mono,
        "end_utc": t1_utc,
        "end_mono": t1_mono,
        "duration_sec": t1_mono - t0_mono,
        "method": method,
        "params_summary": str(params)[:200],
        "resp_bytes": len(raw_resp),
        "resp_sha256": resp_sha,
        "resp_b64": resp_b64,
        "http_err": err,
        "resp_file": resp_file
    }
    with open(REQS_LOG, "a", buffering=1) as lf:
        lf.write(json.dumps(log_entry) + "\n")
        
    if raw_resp:
        try:
            return json.loads(raw_resp.decode("utf-8")), resp_sha
        except Exception as e:
            return {"error": f"JSON decode error: {repr(e)}"}, resp_sha
    return {"error": f"Empty response or HTTP error: {err}"}, resp_sha

def decode_err(out_hex):
    try:
        b = bytes.fromhex(out_hex[2:])
        if b[:4] == bytes.fromhex("08c379a0"):
            return decode(["string"], b[4:])[0]
        if b[:4] == bytes.fromhex("4e487b71"):
            return "Panic(%d)" % decode(["uint256"], b[4:])[0]
        return "0x" + b.hex()[:200] if b else "EMPTY_REVERT_DATA(0x)"
    except Exception as e:
        return "undecodable:" + out_hex[:120]

def get_token_metadata(token_addr, state_block_hex):
    # Query implementation slot & code
    resp_impl, _ = rpc_call("eth_getStorageAt", [
        token_addr,
        "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc",
        state_block_hex
    ])
    raw_impl = resp_impl.get("result", "0x0")
    impl_addr = token_addr
    if len(raw_impl) >= 66:
        clean = "0x" + raw_impl[-40:]
        if int(clean, 16) != 0:
            impl_addr = clean

    resp_code, _ = rpc_call("eth_getCode", [impl_addr, state_block_hex])
    code_hex = resp_code.get("result", "0x")
    code_bytes = bytes.fromhex(code_hex[2:]) if code_hex.startswith("0x") else b""
    code_sha = hashlib.sha256(code_bytes).hexdigest()
    return impl_addr, code_sha

def main():
    print("=== T364 Starting Tax-Proof Actual Full-Swap Execution ===")
    
    # 1. Health checks
    cid_resp, _ = rpc_call("eth_chainId", [])
    cid = cid_resp.get("result")
    assert cid == "0x1237", f"Chain ID mismatch: expected 0x1237, got {cid}"
    
    sync_resp, _ = rpc_call("eth_syncing", [])
    sync = sync_resp.get("result")
    assert sync is False, f"Node syncing is not False: {sync}"
    
    block_resp, _ = rpc_call("eth_getBlockByNumber", ["latest", False])
    binfo = block_resp.get("result", {})
    bnum = int(binfo.get("number", "0x0"), 16)
    btime = int(binfo.get("timestamp", "0x0"), 16)
    now = time.time()
    headage = now - btime
    assert headage <= 30.0, f"Headage exceeded threshold (<=30s): {headage:.2f}s"
    print(f"Health check PASSED: chainId={cid}, syncing={sync}, latestBlock={bnum}, headage={headage:.2f}s")

    # 2. Verify deployed runtime
    with open(RUNTIME_FILE, "rb") as rf:
        runtime_bytes = rf.read()
    runtime_sha = hashlib.sha256(runtime_bytes).hexdigest()
    assert runtime_sha == EXPECTED_RUNTIME_SHA, f"Runtime SHA mismatch: {runtime_sha} != {EXPECTED_RUNTIME_SHA}"
    runtime_hex = "0x" + runtime_bytes.hex()
    print(f"Runtime verified: length={len(runtime_bytes)} bytes, SHA256={runtime_sha}")

    # Build state overrides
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

    # 3. Load universe denominator
    with open(UNIVERSE_PATH, "r") as uf:
        u_data = json.load(uf)
    supported_pools = u_data["supported_pools"]
    print(f"Loaded universe: {len(supported_pools)} supported pools.")
    
    # 4. Define candidate test cases (full swaps from verified history)
    # Case 1: Pure V3 swap
    # Case 2: V2 + V3 mixed swap with 32-byte poolKey
    # Case 3: Reverse direction V3 swap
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
                {"venue": 2, "pool": "0xd95e8e2Cd04c207625C6F23c974d365a5F3A91D3", "pool_key": encode(["uint24"], [30]), "token_in": "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73", "token_out": "0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31", "zfo": True},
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
    EVT_ARBN = "0x" + keccak(text="ArbExecutedN(uint256,uint256,uint256)").hex()
    EVT_TRANSFER = "0x" + keccak(text="Transfer(address,address,uint256)").hex()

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
        
        # Metadata queries
        tin_impl, tin_codesha = get_token_metadata(tin, sb_hex)
        tmid_impl, tmid_codesha = get_token_metadata(tmid, sb_hex)
        
        # Build plan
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
        min_profit = 0 # Diagnostic mode
        plan = (leg_tuples, tin, amt_in, min_profit, 2**40, max_block)
        calldata = "0x" + (EXEC_SEL + encode([T], [plan])).hex()

        # Build multi-call: Before balances -> Arb -> After balances
        observed_holders = [
            (pool0, tin, "pool0_tin"),
            (pool0, tmid, "pool0_tmid"),
            (pool1, tin, "pool1_tin"),
            (pool1, tmid, "pool1_tmid"),
            (TARGET_EXECUTOR, tin, "exec_tin"),
            (TARGET_EXECUTOR, tmid, "exec_tmid")
        ]
        
        calls = []
        for h, tok, _ in observed_holders:
            calls.append({"from": OWNER_EOA, "to": tok, "data": enc_bal(h)})
            
        calls.append({"from": OWNER_EOA, "to": TARGET_EXECUTOR, "data": calldata, "gas": "0x500000"})
        
        for h, tok, _ in observed_holders:
            calls.append({"from": OWNER_EOA, "to": tok, "data": enc_bal(h)})

        sim_body = {
            "blockStateCalls": [
                {
                    "stateOverrides": ov,
                    "calls": calls
                }
            ]
        }
        
        resp_sim, sim_sha = rpc_call("eth_simulateV1", [sim_body, sb_hex])
        
        # debug_traceCall for full trace logs
        trace_req = [
            {"from": OWNER_EOA, "to": TARGET_EXECUTOR, "data": calldata, "gas": "0x500000"},
            sb_hex,
            {"tracer": "callTracer", "tracerConfig": {"withLog": True}, "stateOverrides": ov}
        ]
        resp_trace, trace_sha = rpc_call("debug_traceCall", trace_req)

        # Parse simulation calls
        sim_res = resp_sim.get("result", [{}])[0].get("calls", [])
        num_obs = len(observed_holders)
        
        case_res = {
            "case_id": cid,
            "N": tc["N"],
            "state_block": sb,
            "state_block_hex": sb_hex,
            "token_in": tin,
            "token_in_impl": tin_impl,
            "token_in_codesha": tin_codesha,
            "token_intermediate": tmid,
            "token_intermediate_impl": tmid_impl,
            "token_intermediate_codesha": tmid_codesha,
            "amount_in": amt_in,
            "legs": [
                {
                    "venue": l["venue"],
                    "pool": l["pool"],
                    "pool_key": "0x" + l["pool_key"].hex(),
                    "token_in": l["token_in"],
                    "token_out": l["token_out"],
                    "zfo": l["zfo"]
                } for l in tc["legs"]
            ],
            "sim_sha256": sim_sha,
            "trace_sha256": trace_sha,
            "lab_override": True,
            "simulation_success": False,
            "revert_reason": None,
            "balances": {},
            "tax_evidence": {}
        }
        
        if len(sim_res) == 2 * num_obs + 1:
            arb_call_res = sim_res[num_obs]
            arb_status = arb_call_res.get("status")
            if arb_status == "0x1":
                case_res["simulation_success"] = True
                
                # Parse balances
                bal_diffs = {}
                for idx, (h, tok, label) in enumerate(observed_holders):
                    before_hex = sim_res[idx].get("returnData", "0x0")
                    after_hex = sim_res[num_obs + 1 + idx].get("returnData", "0x0")
                    bv = decode(["uint256"], bytes.fromhex(before_hex[2:]))[0] if len(before_hex) > 2 else 0
                    av = decode(["uint256"], bytes.fromhex(after_hex[2:]))[0] if len(after_hex) > 2 else 0
                    diff = av - bv
                    bal_diffs[label] = {
                        "before": bv,
                        "after": av,
                        "diff": diff
                    }
                case_res["balances"] = bal_diffs
                
                # Check tax criteria
                # 1. Pool 0 token_in gain vs amount_in
                p0_in_gain = bal_diffs["pool0_tin"]["diff"]
                loss_tin = amt_in - p0_in_gain
                
                # 2. Intermediate token pool 0 loss vs pool 1 gain
                p0_mid_loss = -bal_diffs["pool0_tmid"]["diff"]
                p1_mid_gain = bal_diffs["pool1_tmid"]["diff"]
                loss_mid = p0_mid_loss - p1_mid_gain
                
                # Tax verdicts
                case_res["tax_evidence"][tin] = {
                    "direction": "IN_LEG0",
                    "pool": pool0,
                    "expected_amount": amt_in,
                    "observed_balance_change": p0_in_gain,
                    "loss": loss_tin,
                    "tax_bps": 0 if loss_tin == 0 else (loss_tin * 10000 // amt_in),
                    "verdict": "ZERO_TAX_PROVEN" if loss_tin == 0 else f"NON_ZERO_TAX_LOSS_{loss_tin}"
                }
                
                case_res["tax_evidence"][tmid] = {
                    "direction": "INTERMEDIATE_LEG0_TO_LEG1",
                    "source_pool": pool0,
                    "dest_pool": pool1,
                    "source_out_amount": p0_mid_loss,
                    "dest_in_amount": p1_mid_gain,
                    "loss": loss_mid,
                    "tax_bps": 0 if loss_mid == 0 else (loss_mid * 10000 // p0_mid_loss),
                    "verdict": "ZERO_TAX_PROVEN" if loss_mid == 0 else f"NON_ZERO_TAX_LOSS_{loss_mid}"
                }
            else:
                case_res["simulation_success"] = False
                case_res["revert_reason"] = decode_err(arb_call_res.get("returnData", "0x"))
        else:
            case_res["simulation_success"] = False
            case_res["revert_reason"] = f"UNEXPECTED_SIM_CALLS_LEN_{len(sim_res)}"
            
        results.append(case_res)
        print(f"Executed {cid}: success={case_res['simulation_success']}, revert={case_res['revert_reason']}")

    # 5. Build Token Denominator and Evidence Matrix
    tested_tokens = {}
    total_successful_cases = sum(1 for r in results if r["simulation_success"])
    is_degenerate = (total_successful_cases == 0)

    for r in results:
        if r["simulation_success"]:
            for t_addr, tev in r["tax_evidence"].items():
                t_lower = t_addr.lower()
                if t_lower not in tested_tokens:
                    tested_tokens[t_lower] = []
                tested_tokens[t_lower].append({
                    "case_id": r["case_id"],
                    "state_block": r["state_block"],
                    "direction": tev["direction"],
                    "loss": tev["loss"],
                    "tax_bps": tev["tax_bps"],
                    "verdict": tev["verdict"],
                    "evidence_scope": {
                        "amount": tev.get("expected_amount") or tev.get("source_out_amount"),
                        "pools": [l["pool"] for l in r["legs"]],
                        "sim_sha256": r["sim_sha256"],
                        "trace_sha256": r["trace_sha256"]
                    }
                })

    # Token Matrix for all 139 tokens
    all_tokens_matrix = []
    # Collect all tokens from supported pools
    universe_tokens = set()
    for p in supported_pools:
        universe_tokens.add(p["token0"].lower())
        universe_tokens.add(p["token1"].lower())

    for t in sorted(list(universe_tokens)):
        if t in tested_tokens:
            evs = tested_tokens[t]
            all_zero = all(e["verdict"] == "ZERO_TAX_PROVEN" for e in evs)
            status = "TESTED_ZERO_TAX" if all_zero else "TESTED_NON_ZERO_TAX"
            all_tokens_matrix.append({
                "token": t,
                "production_eligible_recommendation": all_zero, # Only recommendation, does not mutate config
                "status": status,
                "evidence_count": len(evs),
                "evidences": evs
            })
        else:
            all_tokens_matrix.append({
                "token": t,
                "production_eligible_recommendation": False,
                "status": "UNTESTED",
                "evidence_count": 0,
                "reason": "Requires further multi-pool execution under budget"
            })

    # Summary payload
    summary_output = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "task": "T364",
        "executor": TARGET_EXECUTOR,
        "runtime_sha256": runtime_sha,
        "total_universe_pools": len(supported_pools),
        "total_universe_tokens": len(universe_tokens),
        "tested_tokens_count": len(tested_tokens),
        "untested_tokens_count": len(universe_tokens) - len(tested_tokens),
        "cases_tested": len(test_cases),
        "cases_succeeded": total_successful_cases,
        "is_degenerate": is_degenerate,
        "detailed_results": results,
        "token_matrix": all_tokens_matrix
    }

    out_file = os.path.join(OUT_DIR, "tax_proof_summary.json")
    with open(out_file, "w") as of:
        json.dump(summary_output, of, indent=2)

    matrix_file = os.path.join(OUT_DIR, "token_matrix.json")
    with open(matrix_file, "w") as mf:
        json.dump(all_tokens_matrix, mf, indent=2)

    print(f"Tax proof execution complete. Results saved to {out_file}.")
    print(f"Total tokens: {len(universe_tokens)}, Tested: {len(tested_tokens)}, Succeeded: {total_successful_cases}/{len(test_cases)}, Degenerate: {is_degenerate}")

if __name__ == "__main__":
    main()
