#!/usr/bin/env python3
"""T635 offline preflight and fixture rehearsal. Formal network execution is blocked."""
from __future__ import annotations
import argparse, datetime, fcntl, hashlib, http.client, json, os, socket, sys, time
from pathlib import Path
from urllib.parse import urlsplit
ENDPOINT = "http://192.168.3.111:8547"
HTTP_PATH = "/"
TOTAL_LOGICAL_CAP = 25000
PER_DIAGNOSTIC_CAP = 32
PLANNED_REQUESTS = 5
MAX_RPS = 5
RESPONSE_CAP = 16 * 1024 * 1024
TRACE_RESPONSE_CAP = 128 * 1024
TOTAL_BYTE_CAP = 256 * 1024 * 1024
TIMEOUT_S = 15
N = 90211074
N_HASH = "0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895"
EXPECTED_CHAIN_ID = 4663
DIAGNOSTIC_ID = "T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC"
OLD_ACCOUNTING_SHA256 = "531942dcb1663a501eb3b742da52712892a658a7bb856382ea07ae932f71af57"
OLD_CARRY = {"logical": 6282, "raw_seq": 5659, "payload_bytes": 3571161}
FROZEN_CARRY_SHA = "aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f"
FROZEN_TAIL = "783ab2076d65728dd902881b5827f321a7117dfdc5bcf2ddb583605bea982ec4"
FROZEN_COUNTERS = {"logical":6309,"raw_seq":5686,"payload_bytes":3854582}
ORIGINAL_SHA = "f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434"
ROOT = Path(__file__).resolve().parent
SHARED_LOCK = Path("/data2/liq-research-scope/carry.lock")
SHARED_CARRY = Path("/data2/liq-research-scope/carry.jsonl")
# Actual remote output is a proposal only; no directory is initialized by this program.
PROPOSED_REMOTE_OUTPUT = Path("/data2/liq-t635-source143-custom-trace-PENDING-T1")
INDEX_SHA256 = "80874f910f4860cf0dd6b4e81c5785e024587ac7fcd91fc0cfe0f4a2012a322d"

class Stop(RuntimeError): pass


def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()


def file_sha(p: Path) -> str:
    h=hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda:f.read(1024*1024), b""): h.update(c)
    return h.hexdigest()


def canonical(v) -> bytes: return json.dumps(v, sort_keys=True, separators=(",", ":")).encode()


def write_exclusive(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd=os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())


def append_durable(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd=os.open(path, os.O_WRONLY|os.O_APPEND|os.O_CREAT, 0o600)
    with os.fdopen(fd, "ab") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())


def endpoint_is_pinned() -> None:
    u=urlsplit(ENDPOINT)
    if (u.scheme,u.hostname,u.port,u.path,u.username,u.password,u.query,u.fragment)!=("http","192.168.3.111",8547,"",None,None,"",""):
        raise Stop("endpoint_pin_invalid")


def append_journal(path: Path, row: dict) -> dict:
    # Hash chain makes a partial edit, branch, or duplicate continuation visible.
    prev=row.pop("prev_sha256", None)
    row["prev_sha256"]=prev
    digest=sha(canonical(row))
    row["row_sha256"]=digest
    append_durable(path, canonical(row)+b"\n")
    return row


def read_carry(path: Path) -> dict:
    if not path.is_file(): raise Stop("shared_carry_missing_genesis_review_required")
    raw=path.read_bytes()
    if not raw.endswith(b"\n"): raise Stop("shared_carry_partial_tail")
    rows=[]
    for i,line in enumerate(raw.splitlines(),1):
        try: r=json.loads(line)
        except Exception as e: raise Stop("shared_carry_invalid_json_line_"+str(i)) from e
        claimed=r.pop("row_sha256",None)
        if claimed!=sha(canonical(r)): raise Stop("shared_carry_hash_mismatch_line_"+str(i))
        r["row_sha256"]=claimed
        rows.append(r)
    if not rows or rows[0].get("kind")!="genesis": raise Stop("shared_carry_genesis_missing")
    previous=None; state=None; pending=None; diagnostic_attempts=0
    for r in rows:
        if r.get("prev_sha256")!=previous: raise Stop("shared_carry_chain_break")
        previous=r["row_sha256"]
        kind=r.get("kind")
        if kind=="genesis":
            if state is not None or r.get("source_accounting_sha256")!=OLD_ACCOUNTING_SHA256 or r.get("counters")!=OLD_CARRY:
                raise Stop("genesis_reference_or_counter_mismatch")
            state=dict(OLD_CARRY)
        elif kind=="attempt":
            if pending is not None: raise Stop("shared_carry_unclosed_attempt")
            reqn=r.get("request_bytes")
            if not isinstance(reqn,int) or reqn<0: raise Stop("request_byte_count_invalid")
            expected={"logical":state["logical"]+1,"raw_seq":state["raw_seq"]+1,"payload_bytes":state["payload_bytes"]+reqn}
            if r.get("diagnostic_id")==DIAGNOSTIC_ID: diagnostic_attempts+=1
            if r.get("before")!=state or r.get("after")!=expected: raise Stop("attempt_counter_chain_mismatch")
            if expected["payload_bytes"]>TOTAL_BYTE_CAP: raise Stop("shared_byte_cap_exceeded_on_request")
            state=expected; pending=r.get("attempt_key")
        elif kind=="response":
            if pending is None or r.get("attempt_key")!=pending: raise Stop("orphan_response_record")
            n=r.get("response_bytes")
            if not isinstance(n,int) or n<0: raise Stop("response_byte_count_invalid")
            state["payload_bytes"]+=n
            if state["payload_bytes"]>TOTAL_BYTE_CAP: raise Stop("shared_byte_cap_exceeded")
            if r.get("cumulative_payload_bytes")!=state["payload_bytes"]: raise Stop("shared_response_byte_chain_mismatch")
            pending=None
        else: raise Stop("unknown_shared_carry_record")
    if pending is not None: raise Stop("shared_carry_last_attempt_incomplete_no_retry")
    return {"counters":state,"last_sha256":previous,"rows":len(rows),"diagnostic_attempts":diagnostic_attempts}


class TransportReadError(Exception):
    def __init__(self,status,partial,reason="read_error"):
        self.status=status; self.partial=bytes(partial); self.reason=reason


def response_valid(status: int, raw: bytes, request_id: int) -> dict:
    if len(raw)>RESPONSE_CAP: raise Stop("response_over_16MiB")
    if status!=200: raise Stop("http_status_"+str(status))
    try: obj=json.loads(raw)
    except Exception as e: raise Stop("response_json_invalid") from e
    if not isinstance(obj,dict) or obj.get("jsonrpc")!="2.0" or obj.get("id")!=request_id: raise Stop("response_id_or_envelope_invalid")
    if "error" in obj: raise Stop("rpc_error_response")
    if "result" not in obj: raise Stop("response_result_missing")
    return obj


def block_num(v):
    try: return int(v,16)
    except Exception as e: raise Stop("block_number_invalid") from e


def read_bounded_response(r, max_response_bytes):
    declared=r.length
    if declared is not None and declared>max_response_bytes:
        raise TransportReadError(r.status,b"","declared_response_exceeds_remaining_budget")
    data=bytearray()
    try:
        while len(data)<max_response_bytes:
            chunk=r.read1(min(65536,max_response_bytes-len(data)))
            if not chunk:
                if declared is not None and len(data)!=declared:
                    raise TransportReadError(r.status,bytes(data),"content_length_eof_mismatch")
                return r.status,bytes(data),True
            data.extend(chunk)
    except (OSError,TimeoutError,socket.timeout,http.client.HTTPException,EOFError) as e:
        raise TransportReadError(r.status,bytes(data),type(e).__name__) from e
    # At the hard cap no additional byte is read to prove EOF.
    if not r.chunked and declared is not None and len(data)==declared:
        return r.status,bytes(data),True
    if declared is not None and len(data)!=declared:
        raise TransportReadError(r.status,bytes(data),"content_length_eof_mismatch")
    raise TransportReadError(r.status,bytes(data),"hard_cap_reached_completion_unknown")

def stamp(stage):
    """Client function-boundary samples, not kernel wire timestamps."""
    mono = time.monotonic_ns()
    utc_ns = time.time_ns()
    return {"stage": stage, "monotonic_ns": mono, "utc_ns": utc_ns,
            "utc": datetime.datetime.fromtimestamp(utc_ns / 1e9, datetime.timezone.utc).isoformat(),
            "meaning": "CLIENT_FUNCTION_BOUNDARY_NOT_WIRE"}


def perform_http_exchange(connection, body, max_response_bytes, timing):
    """Shared exact call sites; tests supply an in-memory connection, never HTTPTransport."""
    if not isinstance(max_response_bytes, int) or not 1 <= max_response_bytes <= RESPONSE_CAP:
        raise Stop("invalid_transport_response_budget")
    timing.append(stamp("send_attempt"))
    try:
        connection.request("POST", HTTP_PATH, body=body, headers={
            "Content-Type": "application/json", "User-Agent": "t600-source143-trace-diagnostic/1.0",
            "Accept-Encoding": "identity"})
        timing.append(stamp("request_complete"))
        response = connection.getresponse()
        timing.append(stamp("headers_complete"))
        result = read_bounded_response(response, max_response_bytes)
        timing.append(stamp("body_complete"))
        return result
    except Exception as exc:
        item = stamp("error")
        item["error_type"] = type(exc).__name__
        item["reason"] = str(getattr(exc, "reason", type(exc).__name__))[:160]
        timing.append(item)
        raise
    finally:
        primary_error = sys.exc_info()[1]
        try:
            connection.close()
        except Exception as exc:
            item = stamp("error")
            item["error_type"] = type(exc).__name__
            item["reason"] = "connection_close_error"
            timing.append(item)
            if primary_error is None:
                # Preserve a completely received body even if closing fails.
                raise TransportReadError(result[0], result[1], "connection_close_error") from exc


class HTTPTransport:
    """Pinned transport retained for review; CLI --run cannot reach it."""
    def __init__(self, timeout=TIMEOUT_S):
        if timeout != TIMEOUT_S: raise Stop("timeout_must_remain_15s")
        self.timeout = timeout
        self.timing = []

    def __call__(self, body, max_response_bytes):
        self.timing = []
        connection = http.client.HTTPConnection("192.168.3.111", 8547, timeout=self.timeout)
        return perform_http_exchange(connection, body, max_response_bytes, self.timing)


def check_timing(timing):
    stages = [x.get("stage") for x in timing]
    if stages != ["send_attempt", "request_complete", "headers_complete", "body_complete"]:
        raise Stop("timing_incomplete_or_error")
    previous = None
    for row in timing:
        mono, utc = row.get("monotonic_ns"), row.get("utc_ns")
        if type(mono) is not int or type(utc) is not int or mono < 0:
            raise Stop("timing_clock_missing")
        if previous and (mono < previous[0] or utc < previous[1]):
            raise Stop("timing_clock_rollback")
        previous = (mono, utc)
    return {"client_elapsed_ns": timing[-1]["monotonic_ns"] - timing[0]["monotonic_ns"],
            "meaning": "HOME_CLIENT_DIAGNOSTIC_ONLY_NO_OHIO_300MS_CLAIM"}


def expected_requests():
    raw = (ROOT / "inputs/original-request.json").read_bytes()
    if sha(raw) != ORIGINAL_SHA: raise Stop("original_request_sha_mismatch")
    original = json.loads(raw)
    tracer = (ROOT / "token_storage_tracer.js").read_text()
    # Keep original transaction's byte substring as well as its dictionary.
    start = raw.index(b'[{') + 1
    end = raw.index(b'},', start) + 1
    tx_raw = raw[start:end]
    tx = json.loads(tx_raw)
    if tx != original["params"][0]: raise Stop("inner_tx_byte_extraction_mismatch")
    if set(tx) != {"from", "to", "value", "data"}: raise Stop("inner_tx_fields_changed")
    bodies = []
    definitions = [("eth_chainId", [], "chain_health"),
                   ("eth_getBlockByNumber", ["latest", False], "latest_health_only"),
                   ("eth_syncing", [], "sync_health"),
                   ("debug_traceCall", None, "source143_exact_hash_custom_trace"),
                   ("eth_getBlockByNumber", [hex(N), False], "N_header_after")]
    for order, (method, params, role) in enumerate(definitions, 1):
        request_id = 6309 + order
        if order == 4:
            # Only the tracer configuration and selected same-N hash anchor differ.
            tail = canonical([{"blockHash": N_HASH}, {"tracer": tracer, "timeout": "5s"}])
            params_raw = b"[" + tx_raw + b"," + tail[1:]
            body = b'{"jsonrpc":"2.0","id":6313,"method":"debug_traceCall","params":' + params_raw + b"}"
        else:
            body = canonical({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        bodies.append({"order": order, "id": request_id, "method": method, "role": role,
                       "path": "requests/%d-%s.json" % (request_id, method),
                       "sha256": sha(body), "body_bytes": len(body), "attempts": 1, "body": body})
    return bodies


def load_plan(index_path=None, request_dir=None):
    index_path = ROOT / "REQUEST-INDEX.json" if index_path is None else Path(index_path)
    request_dir = ROOT if request_dir is None else Path(request_dir)
    raw = index_path.read_bytes()
    if sha(raw) != INDEX_SHA256: raise Stop("request_index_sha_mismatch")
    idx = json.loads(raw)
    if idx.get("phase") != "PREPARED_NOT_EXECUTED" or idx.get("endpoint") != ENDPOINT or idx.get("http_target") != HTTP_PATH:
        raise Stop("index_scope_mismatch")
    expected = expected_requests()
    rows = idx.get("requests")
    if not isinstance(rows, list) or len(rows) != 5: raise Stop("request_count_not_5")
    for row, expected_row in zip(rows, expected):
        if row != {k: v for k, v in expected_row.items() if k != "body"}:
            raise Stop("request_role_order_id_or_body_index_mismatch")
        body = (request_dir / row["path"]).read_bytes()
        if body != expected_row["body"]: raise Stop("request_body_not_exact")
    return expected


def require_frozen_start(carry_path):
    # No resume/reset/retry: any earlier attempt changes the required full SHA.
    if file_sha(carry_path) != FROZEN_CARRY_SHA: raise Stop("fresh_frozen27_carry_sha_required_no_resume")
    carry = read_carry(carry_path)
    if (carry["rows"], carry["diagnostic_attempts"], carry["last_sha256"], carry["counters"]) != (55, 27, FROZEN_TAIL, FROZEN_COUNTERS):
        raise Stop("fresh_frozen27_carry_counters_tail_mismatch")
    return carry


def check_budget(carry, added, request_bytes):
    state = carry["counters"]
    if carry["diagnostic_attempts"] + added + 1 > PER_DIAGNOSTIC_CAP:
        raise Stop("per_diagnostic_cap_before_request")
    if state["logical"] + 1 > TOTAL_LOGICAL_CAP: raise Stop("historical_logical_cap_before_request")
    after = {"logical": state["logical"] + 1, "raw_seq": state["raw_seq"] + 1,
             "payload_bytes": state["payload_bytes"] + request_bytes}
    if after["payload_bytes"] >= TOTAL_BYTE_CAP: raise Stop("cumulative_byte_cap_before_request")
    return after


def check_health(responses, now_s):
    # Same T621 predicates, with only the fixed request IDs changed.
    chain = responses[6310].get("result")
    latest = responses[6311].get("result")
    syncing = responses[6312].get("result")
    if not isinstance(chain,str) or not chain.startswith("0x") or len(chain)<=2 or any(c not in "0123456789abcdefABCDEF" for c in chain[2:]):
        raise Stop("health_chain_quantity_invalid")
    chain_value=int(chain[2:],16)
    if chain_value!=EXPECTED_CHAIN_ID: raise Stop("health_chain_not_4663")
    if not isinstance(latest,dict) or not isinstance(latest.get("number"),str) or not isinstance(latest.get("timestamp"),str): raise Stop("health_latest_shape_invalid")
    head=block_num(latest["number"]); age=now_s-block_num(latest["timestamp"])
    if head<N+10: raise Stop("health_head_below_N_plus_10")
    if age<0 or age>30: raise Stop("health_latest_age_outside_0_to_30s")
    if syncing is not False: raise Stop("health_syncing_not_false")
    return {"chain_id":chain,"head":head,"N":N,"head_minus_N":head-N,"age_seconds":age,"syncing":syncing}


def check_incremental_identity(order, response):
    result = response.get("result")
    if order == 4:
        if not isinstance(result, dict) or result.get("version") != "T635_RAW_STORAGE_V1":
            raise Stop("trace_result_unknown_shape")
        if result.get("qualification") != "UNKNOWN" or result.get("truncated") is not False or result.get("errorSeen") is not False or result.get("unknownObserved") is not False or result.get("rootError") != "":
            raise Stop("trace_truncated_error_or_unknown_stop")
        if result.get("rootErrorCapture") != "OBSERVED" or result.get("finalStateCoverage") != "OBSERVED_RETAINED_SLOTS_ONLY":
            raise Stop("trace_final_or_error_capture_unknown_stop")
        if result.get("coverage") != "RAW_OBSERVABLES_ONLY" or not isinstance(result.get("events"), list) or not isinstance(result.get("frames"), list):
            raise Stop("trace_result_unknown_coverage")
    if order == 5:
        if not isinstance(result, dict) or result.get("number") != hex(N) or str(result.get("hash", "")).lower() != N_HASH:
            raise Stop("N_header_after_mismatch_stop")


def execute_fixture(plan, out_root, carry_path, lock_path, transport, now_fn=lambda: int(time.time()), sleep_fn=time.sleep):
    """Offline fixture rehearsal only. Formal CLI never invokes this function."""
    endpoint_is_pinned()
    # Limit this entry point to an externally-disk fixture path; never use research locks here.
    root = Path(os.environ.get("TMPDIR", "")).resolve()
    paths = [Path(x).resolve() for x in (out_root, carry_path, lock_path)]
    if not str(root).startswith("/Volumes/My Passport/") or any(root not in p.parents for p in paths):
        raise Stop("fixture_paths_must_be_under_external_TMPDIR")
    if isinstance(transport, HTTPTransport): raise Stop("fixture_cannot_use_HTTPTransport")
    if plan != expected_requests(): raise Stop("fixture_plan_not_frozen_five")
    if not Path(lock_path).is_file() or Path(lock_path).is_symlink(): raise Stop("fixture_lock_missing")
    fd = os.open(lock_path, os.O_RDWR)
    with os.fdopen(fd, "r+b") as lock:
        try: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc: raise Stop("research_scope_lock_busy_no_request_sent") from exc
        carry = require_frozen_start(Path(carry_path))
        if carry["diagnostic_attempts"] + 5 > PER_DIAGNOSTIC_CAP: raise Stop("per_diagnostic_cap_exceeded")
        if carry["counters"]["logical"] + 5 > TOTAL_LOGICAL_CAP: raise Stop("historical_logical_cap_exceeded")
        responses, refs, previous_send, previous_timing = {}, [], None, None
        for p in plan:
            state = carry["counters"]
            after = check_budget(carry, len(refs), len(p["body"]))
            limit = min(TRACE_RESPONSE_CAP if p["order"] == 4 else RESPONSE_CAP,
                        TOTAL_BYTE_CAP - after["payload_bytes"])
            key = '%s-%s-%s' % (after["raw_seq"], p["id"], p["method"])
            reqpath = Path(out_root) / "raw/requests" / (key + ".json")
            write_exclusive(reqpath, p["body"])
            record = {"kind": "attempt", "diagnostic_id": DIAGNOSTIC_ID, "attempt_key": key,
                      "order": p["order"], "id": p["id"], "method": p["method"],
                      "request_sha256": p["sha256"], "request_bytes": len(p["body"]),
                      "before": dict(state), "after": after, "prev_sha256": carry["last_sha256"]}
            carry["last_sha256"] = append_journal(Path(carry_path), record)["row_sha256"]
            carry["counters"] = after
            if previous_send is not None:
                delay = max(0.0, 1.0 / MAX_RPS - (time.monotonic() - previous_send))
                if delay: sleep_fn(delay)
            previous_send = time.monotonic()
            status, raw, complete, error = None, b"", False, None
            try:
                status, raw, complete = transport(p["body"], limit)
                if not isinstance(raw, bytes): raise TypeError("transport_must_return_bytes")
            except TransportReadError as exc:
                status, raw, error = exc.status, exc.partial, "TransportReadError:" + exc.reason
            except Exception as exc:
                error = type(exc).__name__
            timing = list(getattr(transport, "timing", []))
            # Check before any response write or accounting mutation.
            if len(raw) > limit or len(raw) > RESPONSE_CAP or after["payload_bytes"] + len(raw) > TOTAL_BYTE_CAP:
                write_exclusive(Path(out_root) / (key + "-contract-error.json"), canonical({"timing": timing, "reason": "transport_response_limit_contract_violated_no_raw_write"}))
                raise Stop("transport_response_limit_contract_violated_no_raw_write")
            if status is not None: write_exclusive(Path(out_root) / "raw/responses" / (key + ".json"), raw)
            record = {"kind": "response", "attempt_key": key, "http_status": status,
                      "response_sha256": sha(raw), "response_bytes": len(raw),
                      "cumulative_payload_bytes": after["payload_bytes"] + len(raw),
                      "transport_error": error, "completion_known": complete, "response_limit_bytes": limit,
                      "timing": timing, "prev_sha256": carry["last_sha256"]}
            carry["last_sha256"] = append_journal(Path(carry_path), record)["row_sha256"]
            carry["counters"]["payload_bytes"] += len(raw)
            refs.append(record)
            if error: raise Stop("transport_error:" + error)
            if not complete: raise Stop("response_truncated_or_completion_unknown")
            check_timing(timing)
            if previous_timing is not None and (timing[0]["monotonic_ns"] < previous_timing["monotonic_ns"] or timing[0]["utc_ns"] < previous_timing["utc_ns"]):
                raise Stop("timing_clock_rollback_between_RPCs")
            previous_timing = timing[-1]
            obj = response_valid(status, raw, p["id"])
            responses[p["id"]] = obj
            check_incremental_identity(p["order"], obj)
            if p["order"] == 3: health = check_health(responses, now_fn())
        return {"mode": "OFFLINE_FIXTURE", "health": health, "refs": refs,
                "carry_end": carry, "qualification": "UNKNOWN", "network_used": False}


APPROVAL_SCOPE = "T635_SOURCE143_CUSTOM_TRACE_REMAINING5"


def approval_contract(plan=None):
    """Pure binding data, never an approval. The source fingerprint includes this file."""
    plan = load_plan() if plan is None else plan
    contract = {"scope": APPROVAL_SCOPE, "diagnostic_id": DIAGNOSTIC_ID,
                "endpoint": ENDPOINT, "http_target": HTTP_PATH,
                "request_index_sha256": INDEX_SHA256,
                "tracer_sha256": file_sha(ROOT / "token_storage_tracer.js"),
                "reader_sha256": file_sha(Path(__file__)),
                "original_request_sha256": ORIGINAL_SHA,
                "trace_request_sha256": plan[3]["sha256"],
                "requests": [{k: p[k] for k in ("order", "id", "method", "role", "sha256", "body_bytes")} for p in plan],
                "request_count": 5, "N": N, "N_hash": N_HASH,
                "anchor": "fixed_hash_without_requireCanonical_plus_final_N_header",
                "carry_sha256": FROZEN_CARRY_SHA, "carry_tail": FROZEN_TAIL,
                "carry_counters": FROZEN_COUNTERS, "carry_rows": 55,
                "diagnostic_before": 27, "diagnostic_after_max": 32,
                "shared_carry": str(SHARED_CARRY), "shared_lock": str(SHARED_LOCK),
                "response_cap": RESPONSE_CAP, "trace_response_cap": TRACE_RESPONSE_CAP,
                "total_bytes_cap": TOTAL_BYTE_CAP, "total_logical_cap": TOTAL_LOGICAL_CAP,
                "rps": MAX_RPS, "http_timeout_s": 15, "trace_timeout": "5s",
                "proposed_output": str(PROPOSED_REMOTE_OUTPUT)}
    return contract


def validate_approval_binding(document, plan=None):
    """Validate all exact offline-checkable pins; does not confer approval."""
    expected = approval_contract(plan)
    if document.get("contract") != expected: raise Stop("new_T635_approval_contract_mismatch")
    if document.get("contract_sha256") != sha(canonical(expected)):
        raise Stop("new_T635_approval_fingerprint_mismatch")


def validate_formal_paths(out_root, carry_path, lock_path, approval_path):
    """Lexical remote boundaries only; no remote stat, mkdir, lock, or RPC."""
    paths = [Path(p) for p in (out_root, carry_path, lock_path, approval_path)]
    if any(not p.is_absolute() or ".." in p.parts or "." in p.parts or "fixture" in str(p).lower() for p in paths):
        raise Stop("formal_absolute_nonfixture_paths_required")
    if paths[0] != PROPOSED_REMOTE_OUTPUT: raise Stop("formal_new_output_path_not_pinned")
    if paths[1] != SHARED_CARRY or paths[2] != SHARED_LOCK:
        raise Stop("formal_research_carry_and_same_lock_required")
    if paths[3].parent != Path("/data2/liq-research-scope/approvals") or not paths[3].name.startswith("T635-") or paths[3].suffix != ".json":
        raise Stop("formal_new_T635_approval_path_required")


def validate_approval(path, expected_file_sha256, out_root, carry_path, lock_path, plan=None):
    """Future local validation only; current phase remains blocked before reading it."""
    validate_formal_paths(out_root, carry_path, lock_path, path)
    if not isinstance(expected_file_sha256, str) or len(expected_file_sha256) != 64:
        raise Stop("externally_reviewed_approval_file_sha_required")
    p = Path(path)
    if p.is_symlink() or not p.is_file(): raise Stop("new_T635_approval_regular_file_required")
    raw = p.read_bytes()
    if sha(raw) != expected_file_sha256: raise Stop("new_T635_approval_file_sha_mismatch")
    document = json.loads(raw)
    validate_approval_binding(document, plan)
    if document.get("approved") is not True or document.get("issuer") != "T1" or document.get("scope") != APPROVAL_SCOPE:
        raise Stop("new_T635_approval_not_issued")
    # Host identity, P4-window boundary, old-writer inactivity proof need approved source paths.
    # Those inputs have not been provided. Do not invent a permissive gate here.
    raise Stop("formal_host_P4_inactive_proof_inputs_and_wiring_missing")


def formal_phase_gate():
    raise Stop("FORMAL_RUN_BLOCKED_pending_independent_review_new_T1_approval_and_boundary_implementation")


def preflight():
    plan = load_plan()
    carry = require_frozen_start(ROOT / "inputs/carry.jsonl")
    return {"status": "PREPARED_OFFLINE_ONLY_FORMAL_RUN_BLOCKED", "network_used": False,
            "endpoint": ENDPOINT, "http_target": HTTP_PATH, "request_count": len(plan),
            "index_sha256": INDEX_SHA256, "carry": carry, "diagnostic_end_if_all_attempted": 32,
            "run_authorized": False, "run_implemented": False,
            "blocking_gaps": ["non_author_independent_review_pending", "new_T1_approval_and_fingerprint_not_issued",
                              "approved_host_P4_scope_inactive_proof_inputs_and_formal_runner_wiring_missing",
                              "RH_node_custom_JS_and_hash_anchor_support_UNKNOWN"],
            "state_anchor": "fixed_blockHash_without_requireCanonical_plus_fifth_N_header_pending_T1"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--preflight", action="store_true")
    ap.add_argument("--approval-record", type=Path)
    args = ap.parse_args(argv)
    try:
        if args.run:
            # Deliberately unconditional: a plausible approval JSON must not make an incomplete gate executable.
            formal_phase_gate()
        result = preflight()
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 0
    except (Stop, OSError, ValueError) as exc:
        print(json.dumps({"status": "STOP", "reason": str(exc), "network_used": False}), file=sys.stderr)
        return 2


if __name__ == "__main__": raise SystemExit(main())
