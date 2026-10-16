import hashlib
import json
import socket
import sys
from pathlib import Path

sys.dont_write_bytecode = True
OUT = Path(__file__).resolve().parent
SRC = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t595-20261016T195445Z/candidate-final-r3/src")

def deny_network(*args, **kwargs):
    raise RuntimeError("NETWORK_DISABLED_BY_T607_PROBE")

socket.socket.connect = deny_network
socket.create_connection = deny_network
sys.path.insert(0, str(SRC))

import arb_runtime_adapter as rt
import r7_batch
import tax_scope

def write_exclusive(path, raw):
    with path.open("x", encoding="utf-8") as f:
        f.write(raw)

def emit(doc):
    print(json.dumps(doc, sort_keys=True, separators=(",", ":")))

# Synthetic, retained point proof for record A; the actual frozen loader is
# asked to resolve a future candidate record B.
record_a = "a" * 64
record_b = "b" * 64
scope_doc = OUT / "synthetic-scope-record-a.json"
scope_raw = json.dumps(
    {"context": {"source_record_sha256": record_a}},
    sort_keys=True,
    separators=(",", ":"),
)
write_exclusive(scope_doc, scope_raw)
scope_ref = {
    "path": str(scope_doc),
    "sha256": hashlib.sha256(scope_raw.encode()).hexdigest(),
}
inputs = {
    "qualification_path": OUT / "synthetic-qualification.json",
    "qualification": {"candidate_tax_scope_proofs": [scope_ref]},
}
try:
    tax_scope.load_point(inputs, {"source_record_sha256": record_b}, None)
    load_point_code = "RETURNED"
except rt.GateFailure as exc:
    load_point_code = exc.code
emit({
    "probe": "load_point_future_record",
    "synthetic": True,
    "existing_source_record_sha256": record_a,
    "requested_source_record_sha256": record_b,
    "actual_candidate_function": "tax_scope.load_point",
    "exception_code": load_point_code,
    "computed_status": "REJECT" if load_point_code == "TAX_SCOPE_POINT_MISSING_OR_AMBIGUOUS" else "UNKNOWN",
})

# Minimal documented-result-shaped synthetic response omits review/eligibility
# metadata. Exercise the candidate's actual JSON pointer implementation.
native_shape = {
    "jsonrpc": "2.0",
    "id": 1,
    "result": [{"blockNumber": "0x55c7f9b", "timestamp": "0x1", "calls": []}],
}
try:
    tax_scope.pointer(native_shape, "/result/0/evidence_kind")
    pointer_code = "RETURNED"
except rt.GateFailure as exc:
    pointer_code = exc.code
emit({
    "probe": "documented_native_shape_metadata_pointer",
    "synthetic": True,
    "actual_candidate_function": "tax_scope.pointer",
    "requested_pointer": "/result/0/evidence_kind",
    "exception_code": pointer_code,
    "computed_status": "REJECT" if pointer_code == "TAX_SCOPE_RAW_FACT_POINTER_MISSING" else "UNKNOWN",
})

# Exercise actual verify_execution with N as the request parent and N+1 as
# the generated result block. Other metadata is deliberately synthetic and
# fully present so the observed failure isolates the block-anchor mismatch.
n = 90211074
block_hash = "0x" + "1" * 64
owner = "0x" + "2" * 40
executor = "0x" + "3" * 40
calldata = "0x1234"
call = {"from": owner, "to": executor, "value": "0x0", "data": calldata}
metadata = {
    "execution_state_hash": block_hash,
    "execution_timestamp_s": 100,
    "expires_at_epoch": 150,
    "evidence_kind": tax_scope.KIND,
    "production_eligible": True,
    "execution_status": 1,
    "transaction_scope": call,
    "transfers": [],
    "loan": {},
    "leg_amounts": [],
}
result_row = {"blockNumber": hex(n + 1), "metadata": metadata}
response = {"jsonrpc": "2.0", "id": 1, "result": [result_row]}
request = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "eth_simulateV1",
    "params": [{"blockStateCalls": [{"calls": [call]}]}, hex(n)],
}
tax_scope.exchange = lambda base, ref, method, params=None: ("synthetic-exchange", request, response)
facts = {
    "execution_state_block": n,
    **metadata,
    "raw_execution": {},
    "raw_bindings": {
        "execution_state_block": "/result/0/blockNumber",
        **{key: "/result/0/metadata/" + key for key in metadata},
    },
}
expected = {
    "block_number": n,
    "block_hash": block_hash,
    "source_head_ts_s": 100,
    "deadline": 200,
    "owner": owner,
    "executor": executor,
    "tightened_final_calldata": calldata,
    "legs": [],
    "amount_in_wei": "1",
    "min_profit_wei": "0",
}
try:
    tax_scope.verify_execution(OUT / "synthetic-exchange-reference.json", facts, expected)
    anchor_code = "RETURNED"
except rt.GateFailure as exc:
    anchor_code = exc.code + ":" + str(exc.details.get("field", ""))
emit({
    "probe": "simulation_parent_n_generated_block_n_plus_1",
    "synthetic": True,
    "actual_candidate_function": "tax_scope.verify_execution",
    "request_anchor": hex(n),
    "result_block_number": hex(n + 1),
    "expected_execution_state_block": n,
    "exception_code": anchor_code,
    "computed_status": "REJECT" if anchor_code == "TAX_SCOPE_RAW_FACT_METADATA_MISMATCH:execution_state_block" else "UNKNOWN",
})

# Exercise the actual frozen JSONL iterator and freshness function. The first
# eligible candidate is 300ms+1ns old; the second would be fresh if reached.
journal = OUT / "synthetic-stale-then-fresh.jsonl"
now_ns = 2_000_000_000
age_limit = rt.MAX_PRE_SIGN_AGE_NS
rows = [
    {"event": {"outcome": "NODESTATE_WOULD_SEND"}, "synthetic_age_ns": age_limit + 1},
    {"event": {"outcome": "NODESTATE_WOULD_SEND"}, "synthetic_age_ns": 1},
]
write_exclusive(
    journal,
    "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in rows),
)
read_rows = list(r7_batch.iter_complete_jsonl(journal, follow=False))
first_failure = "NONE"
first_end_offset = None
if read_rows:
    first_raw, first_end_offset = read_rows[0]
    first_obj = json.loads(first_raw)
    first_event = r7_batch._record_event(first_obj)
    proof = {
        "producer_constructed_mono_ns": now_ns - first_obj["synthetic_age_ns"],
        "producer_boot_id": "T566-TEST-BOOT",
        "producer_clock_basis": r7_batch.TEST_CLOCK_BASIS,
    }
    if first_event.get("outcome") in ("SHADOW_WOULD_SEND", "NODESTATE_WOULD_SEND"):
        try:
            r7_batch.validate_t551_freshness(
                proof,
                test_fixture=True,
                now_monotonic_ns=now_ns,
            )
        except r7_batch.BatchFailure as exc:
            first_failure = exc.code
second_age = None
if len(read_rows) > 1:
    second_obj = json.loads(read_rows[1][0])
    second_proof = {
        "producer_constructed_mono_ns": now_ns - second_obj["synthetic_age_ns"],
        "producer_boot_id": "T566-TEST-BOOT",
        "producer_clock_basis": r7_batch.TEST_CLOCK_BASIS,
    }
    second_age = r7_batch.validate_t551_freshness(
        second_proof,
        test_fixture=True,
        now_monotonic_ns=now_ns,
    )
emit({
    "probe": "journal_existing_prefix_freshness",
    "synthetic": True,
    "actual_candidate_functions": ["r7_batch.iter_complete_jsonl", "r7_batch.validate_t551_freshness"],
    "rows_read_from_existing_file": len(read_rows),
    "first_row_end_offset": first_end_offset,
    "max_pre_sign_age_ns": age_limit,
    "first_row_age_ns": age_limit + 1,
    "first_row_exception_code": first_failure,
    "second_row_age_if_considered_independently_ns": second_age,
    "formal_live_reader_follow": True,
    "computed_status": "REJECT" if first_failure == "T551_PRODUCER_RECORD_STALE_OR_FUTURE" and second_age == 1 else "UNKNOWN",
})
