"""Cache adapter for verified offline evidence and route registry extraction.
Enforces 3 full SHA256 checks + 107 raw response SHA256 checks.
Filters strictly cls=EXECUTABLE (9 items, 66-char txhash) and extracts real call parameters from request bodies.
"""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Pre-declared golden hashes
GOLDEN_FILES = {
    "final_rows.json": "0dd7b6a36950e8cac9db7b5c2494e668abcf4f58da5c01dda9fce6015e444dec",
    "requests.jsonl": "a36c732a09b8199f2357e824a9cb56d250e7e8bdfc7a7c513602a087b584a053",
    "stageB_runall.json": "b5ec92e14630290aa530e81482d8c81f2569b7d8c3512654f2d667f6e11e9eb1",
}

TX_REGEX = re.compile(r"^0x[0-9a-fA-F]{64}$")

class CacheVerificationError(Exception):
    pass

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def verify_accepted_cache(cache_dir: Path) -> Dict[str, Any]:
    """Verify 3 full files and 107 raw responses. Returns verification metrics."""
    # 1. Verify 3 full files
    file_hashes: Dict[str, str] = {}
    for filename, expected_hash in GOLDEN_FILES.items():
        fp = cache_dir / filename
        if not fp.exists():
            raise CacheVerificationError(f"MISSING_CACHE_FILE: {filename}")
        actual_hash = sha256_file(fp)
        if actual_hash != expected_hash:
            raise CacheVerificationError(
                f"FILE_SHA_MISMATCH: {filename} expected {expected_hash} got {actual_hash}"
            )
        file_hashes[filename] = actual_hash

    # 2. Verify 107 raw response files against RAW-SELECTION.json
    raw_sel_file = cache_dir / "RAW-SELECTION.json"
    if not raw_sel_file.exists():
        raise CacheVerificationError("MISSING_RAW_SELECTION_FILE")
    raw_sel = json.loads(raw_sel_file.read_text())
    
    seqs = raw_sel.get("seq", [])
    expected_sha_map = raw_sel.get("expected_sha256", {})
    if len(seqs) != 107:
        raise CacheVerificationError(f"RAW_SELECTION_COUNT_MISMATCH: expected 107, got {len(seqs)}")

    raw_dir = cache_dir / "accepted-raw-responses"
    raw_mismatches: List[Dict[str, Any]] = []
    verified_raw_count = 0
    for seq in seqs:
        seq_str = str(seq)
        exp_h = expected_sha_map.get(seq_str)
        if not exp_h:
            raw_mismatches.append({"seq": seq, "reason": "NO_EXPECTED_SHA"})
            continue
        rf = raw_dir / f"{seq:05d}.json"
        if not rf.exists():
            raw_mismatches.append({"seq": seq, "reason": "FILE_NOT_FOUND"})
            continue
        act_h = sha256_file(rf)
        if act_h != exp_h:
            raw_mismatches.append({"seq": seq, "reason": "SHA_MISMATCH", "expected": exp_h, "actual": act_h})
            continue
        verified_raw_count += 1

    if raw_mismatches:
        raise CacheVerificationError(f"RAW_RESPONSE_SHA_MISMATCHES: {raw_mismatches[:5]}")

    return {
        "status": "PASS",
        "full_files_verified": len(file_hashes),
        "raw_responses_verified": verified_raw_count,
        "golden_files": file_hashes,
    }

def extract_executable_registry(cache_dir: Path) -> List[Dict[str, Any]]:
    """Strictly filter final_rows.json for cls == 'EXECUTABLE', parse ABI/calldata from requests.jsonl,
    and generate the 9-item executable registry."""
    final_rows_path = cache_dir / "final_rows.json"
    requests_path = cache_dir / "requests.jsonl"
    stageb_path = cache_dir / "stageB_runall.json"

    final_rows = json.loads(final_rows_path.read_text())
    stageb_rows = json.loads(stageb_path.read_text())

    # Index requests by seq
    requests_map: Dict[int, Dict[str, Any]] = {}
    with open(requests_path, "r") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            requests_map[r["seq"]] = r

    # Index stageb by tx
    stageb_map = {row["tx"]: row for row in stageb_rows}

    # Filter cls == EXECUTABLE
    executable_rows = [r for r in final_rows if r.get("cls") == "EXECUTABLE"]
    if len(executable_rows) != 9:
        raise CacheVerificationError(f"EXECUTABLE_COUNT_MISMATCH: expected 9, got {len(executable_rows)}")

    registry: List[Dict[str, Any]] = []
    for item in executable_rows:
        tx = item.get("tx", "")
        if not TX_REGEX.match(tx):
            raise CacheVerificationError(f"INVALID_TX_FORMAT: {tx}")

        n_block = item.get("N")
        protos = item.get("protos", [])
        sim = item.get("sim", {})
        
        sb_item = stageb_map.get(tx, {})
        route_path = sb_item.get("path", [])
        ring_seed_amount = sb_item.get("ring_seed_amountIn")

        # Collect simulation specs for N-1 and N-2
        sim_data: Dict[str, Any] = {}
        calldata_template: str | None = None
        selector: str | None = None
        associated_seqs: List[int] = []

        for at_key in ["N-1", "N-2"]:
            sim_block_info = sim.get(at_key)
            if not sim_block_info:
                continue
            trace_seqs = sim_block_info.get("trace_seqs", [])
            associated_seqs.extend(trace_seqs)

            # Look up calldata from trace_seqs
            for s in trace_seqs:
                if s in requests_map:
                    body = json.loads(requests_map[s]["request_body"])
                    params = body.get("params", [])
                    if params and isinstance(params[0], dict) and "data" in params[0]:
                        cd = params[0]["data"]
                        if not calldata_template and len(cd) > 10:
                            calldata_template = cd
                            selector = cd[:10]

            sim_data[at_key] = {
                "gross_raw": sim_block_info.get("gross_raw"),
                "floor_wei": sim_block_info.get("floor_wei"),
                "reasons": sim_block_info.get("reasons"),
                "trace_seqs": trace_seqs,
                "quote_token": sim_block_info.get("quote_token"),
            }

        # Look for confirm_minProfit_eq seq in stageB if available
        sb_sims = sb_item.get("sims", [])
        for sim_entry in sb_sims:
            eq_info = sim_entry.get("confirm_minProfit_eq", {})
            if eq_info.get("seq"):
                s = eq_info["seq"]
                associated_seqs.append(s)
                if s in requests_map:
                    body = json.loads(requests_map[s]["request_body"])
                    params = body.get("params", [])
                    if params and isinstance(params[0], dict) and "data" in params[0]:
                        calldata_template = params[0]["data"]
                        selector = calldata_template[:10]

        entry = {
            "tx": tx,
            "N": n_block,
            "cls": "EXECUTABLE",
            "protos": protos,
            "path": route_path,
            "legs_count": len(route_path),
            "ring_seed_amountIn": ring_seed_amount,
            "selector": selector or "0xac832dd5",
            "calldata_template": calldata_template,
            "sim": sim_data,
            "associated_seqs": sorted(list(set(associated_seqs))),
        }
        registry.append(entry)

    return registry

if __name__ == "__main__":
    cache_dir = Path("/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/post-create-prep-20261015T154811Z")
    ver = verify_accepted_cache(cache_dir)
    print("Verification result:", json.dumps(ver, indent=2))
    reg = extract_executable_registry(cache_dir)
    print(f"Extracted {len(reg)} executable items.")
    for r in reg:
        print(f"  tx: {r['tx']} legs: {r['legs_count']} protos: {r['protos']} selector: {r['selector']}")
