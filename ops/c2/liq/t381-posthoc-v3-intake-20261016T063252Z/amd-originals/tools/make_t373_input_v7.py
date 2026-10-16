#!/usr/bin/env python3
"""Build an immutable T373 diagnostic candidate set from preserved source bytes."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(sys.argv[1]).resolve()
INPUT = ROOT / "inputs" / "t373"
SUMMARY_SHA = "eadf5f6cc851ca1666c09cf0d31557a3b5df20487e0128fdf8c1699e8ea4a8c2"
SAMPLES_SHA = "59d42727cae068a28d842a08243d5ea7d5de1ffd2b30329a8ac489f467867b4a"
CASE_PINS = {
    "CASE_1_V3_V3": {
        "request_sha": "e0508d22700163a5ed6bb3b12fc9eddd85c8ede23f660b35a8ee61376be60fc1",
        "response_sha": "171fc974bad4b186ea8bf3ef906b537e8e26656a4930a4c5357ecedae49dd96d",
        "id": 12,
    },
    "CASE_2_V2_V3": {
        "request_sha": "5a1d0fc9168b36056e8ed6143f4d3a74b6e6a6ff2c68c4b346251f376eda5641",
        "response_sha": "246584a601af99aa69155f21202097e8c3bc6632e15f8c59f6aa06849eb75388",
        "id": 19,
    },
}
EXECUTOR = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"

def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()

def unique_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()


def decode_calldata(data: str) -> dict:
    raw = bytes.fromhex(data[2:])
    # ABI decode is performed by the strict production binder; use it here too.
    import importlib.util
    binder_path = ROOT / "scripts" / "liq_posthoc_binding_v3_t378_final3.py"
    spec = importlib.util.spec_from_file_location("t378_binding", binder_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    decoded = module.decode_execute_arb_n(data)
    return {"amount_in": decoded["amount_in"], "route_tokens": decoded["route_tokens"]}

def source_header_name(samples_obj: dict, block_n: int, input_root: Path, kind: str) -> str:
    # Match a preserved eth_getBlockByNumber raw request/result by its decoded number.
    import glob
    directory = input_root / ("raw_requests" if kind == "request" else "raw_responses")
    for path in sorted(directory.glob("*.json")):
        try:
            value = json.loads(path.read_bytes())
            if kind == "request" and value.get("method") == "eth_getBlockByNumber":
                params = value.get("params", [])
                if params and isinstance(params[0], str) and int(params[0], 16) == block_n:
                    return path.name
            if kind == "response" and isinstance(value.get("result"), dict):
                result = value["result"]
                if int(result.get("number", "0x0"), 16) == block_n:
                    return path.name
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
    raise SystemExit("T373_STATE_HEADER_RAW_NOT_FOUND:" + str(block_n))


summary_path = INPUT / "tax_proof_summary.json"
samples_path = INPUT / "independent_verification_samples.json"
summary_raw = summary_path.read_bytes()
samples_raw = samples_path.read_bytes()
if digest(summary_raw) != SUMMARY_SHA or digest(samples_raw) != SAMPLES_SHA:
    raise SystemExit("T373_SOURCE_PIN_MISMATCH")
summary = json.loads(summary_raw)
samples = json.loads(samples_raw)
sample_by_id = {x.get("req_id"): x for x in samples.get("samples", []) if isinstance(x, dict)}
rows = []
for case_id, pin in CASE_PINS.items():
    source_rows = [x for x in summary.get("detailed_results", []) if x.get("case_id") == case_id]
    if len(source_rows) != 1:
        raise SystemExit("T373_CASE_NOT_UNIQUE:" + case_id)
    source = source_rows[0]
    sample = sample_by_id.get(pin["id"])
    if not isinstance(sample, dict) or sample.get("method") != "eth_simulateV1":
        raise SystemExit("T373_SAMPLE_NOT_FOUND:" + case_id)
    req_path = INPUT / "raw_requests" / Path(sample["req_file"]).name
    resp_path = INPUT / "raw_responses" / Path(sample["resp_file"]).name
    req_raw = req_path.read_bytes()
    resp_raw = resp_path.read_bytes()
    if digest(req_raw) != pin["request_sha"] or digest(resp_raw) != pin["response_sha"]:
        raise SystemExit("T373_RAW_PIN_MISMATCH:" + case_id)
    request = json.loads(req_raw)
    response = json.loads(resp_raw)
    groups = request["params"][0]["blockStateCalls"]
    calls = groups[0]["calls"]
    matches = [i for i, call in enumerate(calls) if isinstance(call, dict)
               and str(call.get("to", "")).lower() == EXECUTOR
               and str(call.get("data", "")).lower().startswith("0xac832dd5")]
    if len(matches) != 1:
        raise SystemExit("T373_EXECUTOR_CALL_NOT_UNIQUE:" + case_id)
    call_index = matches[0]
    call = calls[call_index]
    code = groups[0]["stateOverrides"][EXECUTOR]["code"]
    runtime_sha = digest(bytes.fromhex(code[2:]))
    result_header = response["result"][0]
    sim_call = result_header["calls"][call_index]
    decoded = decode_calldata(call["data"])
    state_req_rel = "inputs/t373/raw_requests/" + Path(source_header_name(samples, source["state_block"], INPUT, "request")).name
    state_resp_rel = "inputs/t373/raw_responses/" + Path(source_header_name(samples, source["state_block"], INPUT, "response")).name
    state_req_sha = digest((ROOT / state_req_rel).read_bytes())
    state_resp_sha = digest((ROOT / state_resp_rel).read_bytes())
    rows.append({
        "candidate_payload": {
            "candidate_kind": "T373_REAL_RPC_DIAGNOSTIC",
            "diagnostic": True,
            "case_id": case_id,
            "state_semantics": "N_POST_BLOCK",
            "state_block_number": source["state_block"],
            "source_block_hash": source["state_block_hash"],
            "block_number": source["target_block"],
            "block_hash": source["state_block_hash"],
            "parent_hash": None,
            "prefix_index": None,
            "trigger_id": None,
            "trigger_index": None,
            "call_index": call_index,
            "calldata": call["data"],
            "call": call,
            "caller": call.get("from"),
            "runtime_sha256": runtime_sha,
            "amount_in": decoded["amount_in"],
            "route_tokens": decoded["route_tokens"],
            "request_sha256": digest(req_raw),
            "response_sha256": digest(resp_raw),
            "block_request_sha256": state_req_sha,
            "block_response_sha256": state_resp_sha,
            "source_sha256": digest(summary_raw),
            "local_quote_ref": None,
            "local_quote_source_path": None,
            "expected_request_id": pin["id"],
            "simulation_status": sim_call.get("status"),
            "simulation_gas_used": sim_call.get("gasUsed"),
            "sample_manifest_sha256": digest(samples_raw),
            "source_path": "inputs/t373/tax_proof_summary.json",
            "sample_manifest_path": "inputs/t373/independent_verification_samples.json",
            "state_header_request_path": state_req_rel,
            "state_header_response_path": state_resp_rel,
        },
        "raw_refs": {
            "request_path": req_path.relative_to(ROOT).as_posix(),
            "response_path": resp_path.relative_to(ROOT).as_posix(),
            "source_path": "inputs/t373/tax_proof_summary.json",
            "sample_manifest_path": "inputs/t373/independent_verification_samples.json",
            "block_request_path": state_req_rel,
            "block_response_path": state_resp_rel,
        },
    })

candidate_raw = b"".join((json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode() for row in rows)
unique_write(ROOT / "inputs" / "t373-diagnostic-candidates-v2.jsonl", candidate_raw)
artifacts = []
for path in sorted((ROOT / "inputs").rglob("*")):
    if path.is_file() and path.name not in ("manifest.json", "manifest-v2.json"):
        raw = path.read_bytes()
        artifacts.append({"path": path.relative_to(ROOT).as_posix(), "bytes": len(raw), "sha256": digest(raw)})
manifest = {"schema": "t378.artifact-manifest.v1", "candidates_path": "inputs/t373-diagnostic-candidates-v2.jsonl",
            "source_task": "T373", "artifacts": artifacts}
unique_write(ROOT / "inputs" / "manifest-v2.json", (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode())
print(json.dumps({"candidate_count": len(rows), "candidate_sha256": digest(candidate_raw),
                  "artifact_count": len(artifacts), "summary_sha256": digest(summary_raw),
                  "sample_manifest_sha256": digest(samples_raw)}, sort_keys=True))

