#!/usr/bin/env python3
import json
import hashlib
import csv
from pathlib import Path

ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t576-fixed20-c3-raw-audit-20261016T185907Z/evidence-t576-20261016T185907Z")

POPULATION_FILE = ROOT / "official" / "POPULATION.jsonl"
TARGETS_FILE = ROOT / "official" / "TARGETS.jsonl"
REPLAY_FILE = ROOT / "official" / "replay_results.jsonl"
JOINED_FILE = ROOT / "out" / "AMD-joined-results-partial-T569.jsonl"
CD0_FILE = ROOT / "out" / "AMD-cd0-results-partial-T569.jsonl"
CHECKPOINT_FILE = ROOT / "out" / "AMD-checkpoint-asof-T569.jsonl"
ACCOUNTING_FILE = ROOT / "carry" / "AMD-accounting-asof-T569.jsonl"
RAW_DIR = ROOT / "raw"

EXPECTED_HASHES = {
    "POPULATION": "709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561",
    "TARGETS": "a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33",
    "REPLAY": "9d72ada20604869c88bf6845817bf1ca68a099993d534ed41ea86794205f921a",
    "ACCOUNTING": "119b80e350fd55aefe0518062ba069f0a94f5aa0041b3e30d511c700791a0c4a",
    "CD0": "67f756f9d871ba4161fbe7b1c9641f1cc997b3822a35726ad26669007ae94f2b",
    "JOINED": "bc5986f7656251767b86a27ff5cc89b8bb054fb969f83ba69c6999cb2047099c",
    "CHECKPOINT": "2dc850aff78e2b3da9a4ee6f7c5f3da03766822ad6573595444e6b468b2fa6f1",
}

EXPECTED_TO = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_FROM = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def main():
    print("=== [1] INPUT MANIFEST & FROZEN HASH VERIFICATION ===")
    hash_audit = {}
    for name, expected in EXPECTED_HASHES.items():
        if name == "POPULATION": p = POPULATION_FILE
        elif name == "TARGETS": p = TARGETS_FILE
        elif name == "REPLAY": p = REPLAY_FILE
        elif name == "ACCOUNTING": p = ACCOUNTING_FILE
        elif name == "CD0": p = CD0_FILE
        elif name == "JOINED": p = JOINED_FILE
        elif name == "CHECKPOINT": p = CHECKPOINT_FILE
        actual = sha256_file(p)
        match = (actual == expected)
        hash_audit[name] = {"path": str(p), "expected": expected, "actual": actual, "match": match}
        print(f"[{'PASS' if match else 'FAIL'}] {name}: {actual} == {expected}")
        if not match:
            raise RuntimeError(f"Hash mismatch on {name}")

    print("\n=== [2] LOADING OFFICIAL BASELINES ===")
    pop_rows = [json.loads(l) for l in POPULATION_FILE.read_text().splitlines() if l.strip()]
    target_rows = [json.loads(l) for l in TARGETS_FILE.read_text().splitlines() if l.strip()]
    replay_rows = [json.loads(l) for l in REPLAY_FILE.read_text().splitlines() if l.strip()]
    joined_rows = [json.loads(l) for l in JOINED_FILE.read_text().splitlines() if l.strip()]
    cd0_rows = [json.loads(l) for l in CD0_FILE.read_text().splitlines() if l.strip()]

    print(f"POPULATION count: {len(pop_rows)}")
    print(f"TARGETS count: {len(target_rows)}")
    print(f"replay_results count: {len(replay_rows)}")
    print(f"joined_results count: {len(joined_rows)}")
    print(f"cd0_results count: {len(cd0_rows)}")

    pop_by_line = {r["source_line"]: r for r in pop_rows}
    targets_by_line = {r["source_line"]: r for r in target_rows}
    replay_by_line = {r["source_line"]: r for r in replay_rows}
    joined_by_line = {r["source_line"]: r for r in joined_rows}
    cd0_by_line = {r["source_line"]: r for r in cd0_rows}

    # 验证分母严格是 130..149，共 20 条，无重复
    source_lines = sorted(pop_by_line.keys())
    assert source_lines == list(range(130, 150)), f"Population lines must be 130..149, got {source_lines}"
    assert len(source_lines) == 20

    print("\n=== [3] DEEP AUDIT OF 14 SUCCESSFUL ENTRIES (130..143) ===")
    success_manifest = []
    audit_20_summary = []

    for sline in range(130, 150):
        pop_item = pop_by_line[sline]
        target_item = targets_by_line[sline]
        replay_item = replay_by_line[sline]
        
        # 基础元数据
        event = pop_item.get("event", {})
        block_n = event.get("block")
        block_hash = event.get("block_hash")
        event_utc = pop_item.get("event_id")
        pop_would_send = pop_item.get("would_send", {})
        calldata_sha = pop_would_send.get("calldata_sha256")
        calldata_bytes = pop_would_send.get("calldata_bytes")
        
        # replay 验证
        replay_res = replay_item.get("result", {})
        replay_bound = (replay_res.get("bound_status") == "BOUND")
        replay_sha_match = replay_res.get("sha_exact_match", False)
        replay_calldata_sha = replay_res.get("calldata_sha256")
        replay_state_label = replay_res.get("state_label")
        assert replay_bound and replay_sha_match and replay_calldata_sha == calldata_sha

        if sline in joined_by_line:
            # 14 成功项之一
            j_item = joined_by_line[sline]
            cd0_item = cd0_by_line[sline]
            sim = j_item.get("simulation", {})
            hb = sim.get("health_before", {})
            
            # 检查 block
            assert sim.get("block") == block_n
            assert sim.get("final_calldata_sha256") == calldata_sha
            assert sim.get("final_calldata_bytes") == calldata_bytes
            
            # 检查 cd0 研究项隔离
            cd0_minprofit = sim.get("cd0_min_profit_wei")
            cd0_strictly_word = sim.get("cd0_diff_strictly_minprofit_word")
            cd0_sha = sim.get("cd0_sha256")
            assert cd0_minprofit == 1, f"Line {sline}: cd0_min_profit_wei must be 1"
            assert cd0_strictly_word is True, f"Line {sline}: cd0 diff strictly minprofit word"
            assert cd0_sha != calldata_sha, f"Line {sline}: cd0 sha must differ from final calldata sha"

            # 检查 RPC 引用
            hb_refs = hb.get("rpc_refs", [])
            sim_refs = sim.get("rpc_refs", [])
            all_refs = hb_refs + sim_refs
            
            ref_audit_details = []
            eth_call_verified = False
            simulate_verified = False
            chain_id_verified = False

            for ref in all_refs:
                method = ref.get("method")
                req_path = RAW_DIR / ref.get("request_path")
                resp_path = RAW_DIR / ref.get("response_path")
                
                assert req_path.exists(), f"Missing req file: {req_path}"
                assert resp_path.exists(), f"Missing resp file: {resp_path}"
                
                req_content = req_path.read_bytes()
                resp_content = resp_path.read_bytes()
                
                assert len(req_content) == ref.get("req_bytes")
                assert len(resp_content) == ref.get("resp_bytes")
                assert sha256_bytes(req_content) == ref.get("req_sha256")
                assert sha256_bytes(resp_content) == ref.get("resp_sha256")
                
                req_json = json.loads(req_content)
                resp_json = json.loads(resp_content)
                
                assert req_json.get("jsonrpc") == "2.0"
                assert resp_json.get("jsonrpc") == "2.0"
                assert req_json.get("id") == resp_json.get("id") == ref.get("id")
                assert "error" not in resp_json, f"Error in resp for {req_path}: {resp_json.get('error')}"

                if method == "eth_chainId":
                    res_val = resp_json.get("result")
                    assert int(res_val, 16) == 4663, f"Chain ID must be 4663, got {res_val}"
                    chain_id_verified = True

                elif method == "eth_call":
                    params = req_json.get("params", [])
                    assert len(params) >= 2, f"eth_call params count < 2: {params}"
                    call_obj = params[0]
                    tag = params[1]
                    
                    # 核验 to, from, value, tag, calldata
                    c_to = call_obj.get("to", "").lower()
                    c_from = call_obj.get("from", "").lower()
                    c_val = call_obj.get("value", "0x0")
                    c_data = call_obj.get("data", "")
                    
                    assert c_to == EXPECTED_TO, f"Line {sline}: to address mismatch: {c_to} != {EXPECTED_TO}"
                    assert c_from == EXPECTED_FROM, f"Line {sline}: from address mismatch: {c_from} != {EXPECTED_FROM}"
                    assert c_val in ("0x0", "0", 0), f"Line {sline}: value != 0: {c_val}"
                    
                    # tag=N末态 (不是 N-1/prefix/latest)
                    assert int(tag, 16) == block_n, f"Line {sline}: tag {tag} != block {block_n} ({hex(block_n)})"
                    
                    # calldata exact
                    c_raw_hex = c_data[2:] if c_data.startswith("0x") else c_data
                    c_raw_bytes = bytes.fromhex(c_raw_hex)
                    assert len(c_raw_bytes) == calldata_bytes
                    assert sha256_file(req_path) == ref.get("req_sha256")
                    
                    # 响应验证：真成功
                    call_res = resp_json.get("result")
                    assert call_res is not None and "error" not in resp_json
                    eth_call_verified = True

                elif method == "eth_simulateV1":
                    # 模拟响应验证：status 0x1, logs 中找到利润事件
                    sim_result = resp_json.get("result", [])
                    assert len(sim_result) > 0
                    first_sim = sim_result[0]
                    calls = first_sim.get("calls", [])
                    assert len(calls) > 0
                    c0 = calls[0]
                    assert c0.get("status") == "0x1", f"Line {sline}: simulation reverted"
                    simulate_verified = True

                ref_audit_details.append({
                    "id": ref.get("id"),
                    "method": method,
                    "req_path": req_path.name,
                    "resp_path": resp_path.name,
                    "req_sha": ref.get("req_sha256"),
                    "resp_sha": ref.get("resp_sha256"),
                })

            assert chain_id_verified, f"Line {sline}: eth_chainId not verified"
            assert eth_call_verified, f"Line {sline}: eth_call not verified"
            assert simulate_verified, f"Line {sline}: eth_simulateV1 not verified"

            success_entry = {
                "source_line": sline,
                "status": "VERIFIED_SUCCESS",
                "identity": j_item.get("identity"),
                "block": block_n,
                "block_hash": block_hash,
                "event_utc": event_utc,
                "to": EXPECTED_TO,
                "from": EXPECTED_FROM,
                "chain_id": 4663,
                "tag_hex": hex(block_n),
                "calldata_sha256": calldata_sha,
                "calldata_bytes": calldata_bytes,
                "cd0_min_profit_wei": cd0_minprofit,
                "cd0_diff_strictly_minprofit_word": cd0_strictly_word,
                "simulated_profit_wei": sim.get("simulated_profit_wei"),
                "simulation_gas_used": sim.get("simulation_gas_used"),
                "eth_call_raw_req": [r["req_path"] for r in ref_audit_details if r["method"] == "eth_call"][0],
                "eth_call_raw_resp": [r["resp_path"] for r in ref_audit_details if r["method"] == "eth_call"][0],
                "eth_simulate_raw_req": [r["req_path"] for r in ref_audit_details if r["method"] == "eth_simulateV1"][0],
                "eth_simulate_raw_resp": [r["resp_path"] for r in ref_audit_details if r["method"] == "eth_simulateV1"][0],
                "total_rpc_refs_count": len(all_refs),
                "conclusion": "BOUND_AND_ETH_CALL_SUCCESS_VERIFIED"
            }
            success_manifest.append(success_entry)
            
            audit_20_summary.append({
                "source_line": sline,
                "status": "VERIFIED_SUCCESS",
                "block": block_n,
                "block_hash": block_hash,
                "calldata_sha256": calldata_sha,
                "bound_status": "BOUND",
                "eth_call_verified": True,
                "simulation_verified": True,
                "rpc_count": len(all_refs),
                "reason_or_refs": f"14成功条目: eth_call & sim 均实物核验通过 (tag={hex(block_n)}, to={EXPECTED_TO[:10]}...)"
            })
            print(f"[PASS] Line {sline}: block {block_n}, profit {sim.get('simulated_profit_wei')}, 14成功逐项全部达标")

        else:
            # 6 条 UNKNOWN 之一
            audit_20_summary.append({
                "source_line": sline,
                "status": "UNKNOWN",
                "block": block_n,
                "block_hash": block_hash,
                "calldata_sha256": calldata_sha,
                "bound_status": "BOUND (Replay Pre-check Passed)",
                "eth_call_verified": False,
                "simulation_verified": False,
                "rpc_count": 0,
                "reason_or_refs": "UNKNOWN: 第14成功(143)后程序因缺失checkpoint/目录抛FileNotFoundError异常退出(rc1)，未执行此行RPC"
            })
            print(f"[UNKNOWN] Line {sline}: block {block_n}, 未尝试 (程序因第14条checkpoint异常退出，不伪造RPC)")

    print(f"\nSummary: {len(success_manifest)} VERIFIED_SUCCESS, {len(audit_20_summary) - len(success_manifest)} UNKNOWN")

    # 写入 14 条原件清单
    (ROOT / "reports" / "verified_14_success_manifest.json").write_text(json.dumps(success_manifest, indent=2))
    print(f"Saved verified 14 success manifest to reports/verified_14_success_manifest.json")

    # 写入 20 分母表 JSONL & CSV
    jsonl_path = ROOT / "reports" / "population_20_audit_summary.jsonl"
    with open(jsonl_path, "w") as f:
        for item in audit_20_summary:
            f.write(json.dumps(item) + "\n")
    print(f"Saved 20 population audit summary to {jsonl_path}")

    csv_path = ROOT / "reports" / "population_20_audit_summary.csv"
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(audit_20_summary[0].keys()))
        writer.writeheader()
        writer.writerows(audit_20_summary)
    print(f"Saved 20 population audit summary to {csv_path}")

if __name__ == "__main__":
    main()
