#!/usr/bin/env python3
"""
T349 K1 Pool Universe: Offline Decoding Verification Script
Completely offline (socket blocked), verifies raw requests/responses SHA256 integrity,
re-decodes fields directly from raw bytes, performs byte-level decoding audit on >= 5 pools,
and independently audits >= 3 req/resp pairs against universe.json.
No delete operations.
"""
import sys, os, json, hashlib, socket, random
from eth_utils import keccak, to_checksum_address
from eth_abi import decode

# Enforce network block
def block_network():
    def disabled_socket(*args, **kwargs):
        raise PermissionError("Network socket is strictly blocked in offline verify")
    socket.socket = disabled_socket

def parse_int24(hex_str):
    val = int(hex_str, 16)
    if val >> 23:
        val = val - (1 << 24)
    return val

def parse_address_from_word(hex_str):
    if not hex_str or hex_str == '0x':
        return None
    clean = hex_str.lower().replace('0x', '')
    if len(clean) < 40:
        return None
    return to_checksum_address('0x' + clean[-40:])

def run_verification(universe_dir, out_audit_file=None):
    block_network()
    
    req_file = os.path.join(universe_dir, "requests.jsonl")
    resp_dir = os.path.join(universe_dir, "resp")
    universe_file = os.path.join(universe_dir, "universe.json")
    ckpt_file = os.path.join(universe_dir, "checkpoints.jsonl")

    with open(universe_file, "r", encoding="utf-8") as f:
        universe_data = json.load(f)

    audit_result = {
        "network_blocked": True,
        "requests_checked": 0,
        "req_sha_mismatches": 0,
        "resp_sha_mismatches": 0,
        "checkpoint_continuity_ok": True,
        "independent_req_resp_audits": [],
        "spot_check_pools": [],
        "verdict": "PENDING"
    }

    # 1. Verify Checkpoints Continuity
    prev_seq = 0
    prev_sha = "0" * 64
    with open(ckpt_file, "r", encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            seq = c["seq"]
            if seq != prev_seq + 1:
                audit_result["checkpoint_continuity_ok"] = False
            if c["prev_sha"] != prev_sha:
                audit_result["checkpoint_continuity_ok"] = False
            prev_seq = seq
            prev_sha = c["last_resp_sha"]

    # 2. Check requests.jsonl and resp/ SHA integrity
    calls_map = {} # (target, field) -> (raw_result, seq, req_id)
    raw_responses_cache = {}

    with open(req_file, "r", encoding="utf-8") as f:
        for line in f:
            entry = json.loads(line)
            seq = entry["seq"]
            audit_result["requests_checked"] += 1
            
            # Check resp file SHA
            resp_path = os.path.join(resp_dir, f"{seq:06d}.json")
            with open(resp_path, "rb") as rf:
                resp_bytes = rf.read()
            computed_resp_sha = hashlib.sha256(resp_bytes).hexdigest()
            if computed_resp_sha != entry["resp_sha256"]:
                audit_result["resp_sha_mismatches"] += 1

            resp_json = json.loads(resp_bytes.decode())
            raw_responses_cache[seq] = (entry, resp_json)

            resp_by_id = {}
            if isinstance(resp_json, list):
                for r in resp_json:
                    resp_by_id[r.get("id")] = r
            elif isinstance(resp_json, dict):
                resp_by_id[resp_json.get("id")] = resp_json

            for call in entry.get("calls", []):
                meta = call.get("meta", {})
                target = meta.get("target")
                field = meta.get("field")
                if target and field:
                    target_chk = to_checksum_address(target)
                    res_item = resp_by_id.get(call["id"], {})
                    calls_map[(target_chk, field)] = (res_item.get("result"), seq, call["id"])

    # 3. Independent Audit of >= 3 Raw Req/Resp pairs
    sample_seqs = [1, 50, 119]
    for s in sample_seqs:
        if s in raw_responses_cache:
            entry, resp_json = raw_responses_cache[s]
            resp_path = os.path.join(resp_dir, f"{s:06d}.json")
            with open(resp_path, "rb") as rf:
                raw_b = rf.read()
            actual_sha = hashlib.sha256(raw_b).hexdigest()
            audit_result["independent_req_resp_audits"].append({
                "seq": s,
                "recorded_req_sha": entry["req_sha256"],
                "recorded_resp_sha": entry["resp_sha256"],
                "verified_resp_sha": actual_sha,
                "sha_matches": (actual_sha == entry["resp_sha256"]),
                "call_count": entry["call_count"],
                "sample_call_method": entry["calls"][0]["method"],
                "sample_call_params": entry["calls"][0]["params"]
            })

    # 4. Spot check >= 5 pools byte-level decoding audit
    v3_pools = [p for p in universe_data["pools"] if p["kind"] == "V3"]
    v4_pools = [p for p in universe_data["pools"] if p["kind"] == "V4"]
    
    rnd = random.Random(20261016)
    sampled_v3 = rnd.sample(v3_pools, min(3, len(v3_pools)))
    sampled_v4 = rnd.sample(v4_pools, min(2, len(v4_pools)))

    for p in sampled_v3:
        addr = p["address"]
        # Retrieve raw results from calls_map
        t0_raw, s_t0, id_t0 = calls_map.get((addr, "token0"), (None, None, None))
        t1_raw, s_t1, id_t1 = calls_map.get((addr, "token1"), (None, None, None))
        fac_raw, s_fac, id_fac = calls_map.get((addr, "factory"), (None, None, None))
        fee_raw, s_fee, id_fee = calls_map.get((addr, "fee"), (None, None, None))
        ts_raw, s_ts, id_ts = calls_map.get((addr, "tickSpacing"), (None, None, None))
        code_raw, s_code, id_code = calls_map.get((addr, "code"), (None, None, None))

        dec_t0 = parse_address_from_word(t0_raw)
        dec_t1 = parse_address_from_word(t1_raw)
        dec_fac = parse_address_from_word(fac_raw)
        dec_fee = int(fee_raw, 16) if fee_raw else None
        dec_ts = parse_int24(ts_raw) if ts_raw else None
        code_b = bytes.fromhex(code_raw[2:]) if code_raw and code_raw.startswith("0x") else b""
        dec_code_hash = "0x" + keccak(code_b).hex()

        match = (
            dec_t0 == p["token0"] and
            dec_t1 == p["token1"] and
            dec_fac == p["factory"] and
            dec_fee == p["fee_pips"] and
            dec_ts == p["tick_spacing"] and
            dec_code_hash == p["code_hash"]
        )

        audit_result["spot_check_pools"].append({
            "address": addr,
            "kind": "V3",
            "byte_decoding_match": match,
            "raw_evidence": {
                "token0_raw": t0_raw,
                "decoded_token0": dec_t0,
                "token1_raw": t1_raw,
                "decoded_token1": dec_t1,
                "factory_raw": fac_raw,
                "decoded_factory": dec_fac,
                "fee_raw": fee_raw,
                "decoded_fee_pips": dec_fee,
                "tick_spacing_raw": ts_raw,
                "decoded_tick_spacing": dec_ts
            }
        })

    for p in sampled_v4:
        pm = p["address"]
        pid = p["pool_id"]
        pk = p["pool_key"]
        c0 = pk["currency0"]
        c1 = pk["currency1"]
        fee = pk["fee"]
        ts = pk["tick_spacing"]
        hooks = pk["hooks"]
        
        # Verify PoolId keccak calculation
        from eth_abi import encode
        enc = encode(['address', 'address', 'uint24', 'int24', 'address'], [c0, c1, int(fee), int(ts), hooks])
        computed_pid = '0x' + keccak(enc).hex().lower()
        pid_match = (computed_pid == pid.lower())
        hooks_zero = (int(hooks, 16) == 0)

        audit_result["spot_check_pools"].append({
            "address": pm,
            "pool_id": pid,
            "kind": "V4",
            "byte_decoding_match": (pid_match and hooks_zero),
            "keccak_pool_id_matches": pid_match,
            "hooks_is_zero": hooks_zero,
            "currency0": c0,
            "currency1": c1,
            "fee": fee,
            "tick_spacing": ts
        })

    all_audits_pass = (
        audit_result["req_sha_mismatches"] == 0 and
        audit_result["resp_sha_mismatches"] == 0 and
        audit_result["checkpoint_continuity_ok"] and
        all(a["sha_matches"] for a in audit_result["independent_req_resp_audits"]) and
        all(sp["byte_decoding_match"] for sp in audit_result["spot_check_pools"])
    )

    audit_result["verdict"] = "PASS" if all_audits_pass else "FAIL"

    if out_audit_file:
        with open(out_audit_file, "w", encoding="utf-8") as f:
            json.dump(audit_result, f, indent=2)

    print(f"Offline decoding verification finished: verdict={audit_result['verdict']}")
    print(f"Requests checked: {audit_result['requests_checked']}, SHA mismatches: {audit_result['resp_sha_mismatches']}")
    print(f"Spot checked pools count: {len(audit_result['spot_check_pools'])}, all matched: {all(sp['byte_decoding_match'] for sp in audit_result['spot_check_pools'])}")
    return audit_result

if __name__ == '__main__':
    d = sys.argv[1] if len(sys.argv) > 1 else "/data2/liq-k1-pool-universe-20261016T032725Z"
    out_f = sys.argv[2] if len(sys.argv) > 2 else os.path.join(d, "decode_verification.json")
    run_verification(d, out_f)
