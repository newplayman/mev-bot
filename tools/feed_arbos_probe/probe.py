#!/usr/bin/env python3
"""Read-only, max-three-block ArbOS internal-tx state-diff probe.

This file does not start transports, observers, SSH, or background work when imported.
Run only after the parent removes P4_WINDOW and a C observer channels_ready event
is handed to stdin by the outer supervisor. All output is JSONL on stdout.
"""
from __future__ import annotations
import argparse
import os
import hashlib
import json
import select
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Protocol

SYSTEM_ADDRESS = "0x00000000000000000000000000000000000a4b05"
START_BLOCK_SELECTOR = "6bf6a42d"
EXPECTED_CHAIN_ID = 4663
EXPECTED_FEED_HOST = "feed.mainnet.chain.robinhood.com"
TRACE_CONFIG = {"tracer": "prestateTracer", "tracerConfig": {"diffMode": True}}
MAX_BLOCKS = 3
MAX_RUNTIME_S = 30.0
RPC_TIMEOUT_S = 2.0
MAX_RPC_RESPONSE_BYTES = 8 * 1024 * 1024
# debug_traceBlockByHash is listed for audit visibility but intentionally not
# issued: its standard semantics trace a whole block, beyond the tx0 budget.
RPC_ALLOWLIST = frozenset({
    "web3_clientVersion", "eth_chainId", "eth_getBlockByNumber",
    "eth_getBlockByHash", "eth_getTransactionReceipt",
    "debug_traceTransaction", "debug_traceBlockByHash",
})


class RpcTransport(Protocol):
    def call(self, method: str, params: list[Any], timeout_s: float) -> Any: ...


class ProbeStop(RuntimeError):
    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        super().__init__(reason if detail is None else f"{reason}: {detail}")


@dataclass(frozen=True)
class ProbeConfig:
    rpc_url: str = "http://127.0.0.1:8547"
    p4_window_path: str = "/data/census_work/P4_WINDOW"
    runtime_s: float = MAX_RUNTIME_S
    per_request_timeout_s: float = RPC_TIMEOUT_S
    max_blocks: int = MAX_BLOCKS
    max_response_bytes: int = MAX_RPC_RESPONSE_BYTES
    disk_limit_percent: float = 85.0


class HttpJsonRpc:
    """Single-call HTTP JSON-RPC transport; no retries or credentials."""
    def __init__(self, url: str, max_bytes: int = MAX_RPC_RESPONSE_BYTES):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost", "::1"} or parts.port != 8547 or parts.path not in {"", "/"} or parts.username or parts.password:
            raise ValueError("RPC URL must be unauthenticated loopback HTTP on port 8547")
        self.url = url
        self.max_bytes = max_bytes
        self.next_id = 1

    def call(self, method: str, params: list[Any], timeout_s: float) -> Any:
        if method not in RPC_ALLOWLIST or method == "debug_traceBlockByHash":
            raise ProbeStop("RPC_METHOD_BLOCKED", method)
        request_id = self.next_id
        self.next_id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, separators=(",", ":")).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as response:
                raw = response.read(self.max_bytes + 1)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProbeStop("RPC_TRANSPORT_ERROR", f"{method}: {type(exc).__name__}") from exc
        if len(raw) > self.max_bytes:
            raise ProbeStop("RPC_RESPONSE_LIMIT", method)
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProbeStop("RPC_JSON_INVALID", method) from exc
        if payload.get("id") != request_id:
            raise ProbeStop("RPC_ID_MISMATCH", method)
        if payload.get("error") is not None:
            raise ProbeStop("RPC_ERROR", f"{method}: {payload['error']}")
        if "result" not in payload:
            raise ProbeStop("RPC_RESULT_MISSING", method)
        return payload["result"]


class ReadOnlyProbe:
    def __init__(self, transport: RpcTransport, config: ProbeConfig = ProbeConfig(), *,
                 p4_exists: Callable[[str], bool] | None = None,
                 disk_percent: Callable[[], float] | None = None,
                 mono_ns: Callable[[], int] = time.monotonic_ns,
                 wall_ns: Callable[[], int] = time.time_ns,
                 sleep: Callable[[float], None] = time.sleep,
                 emit: Callable[[dict[str, Any]], None] | None = None):
        if not 0.0 < config.runtime_s <= MAX_RUNTIME_S:
            raise ValueError("runtime_s must be in (0, 30]")
        if not 0.0 < config.per_request_timeout_s <= RPC_TIMEOUT_S:
            raise ValueError("per_request_timeout_s must be in (0, 2]")
        if not 1 <= config.max_blocks <= MAX_BLOCKS:
            raise ValueError("max_blocks must be in [1, 3]")
        self.transport, self.config = transport, config
        self.p4_exists = p4_exists or (lambda p: __import__("os").path.exists(p))
        self.disk_percent = disk_percent or self._disk_percent
        self.mono_ns, self.wall_ns, self.sleep = mono_ns, wall_ns, sleep
        self.emit = emit
        self.deadline = 0.0
        self.records: list[dict[str, Any]] = []
        self._last_rpc_error = False

    def _record(self, record: dict[str, Any]) -> None:
        self.records.append(record)
        if self.emit is not None:
            self.emit(record)

    @staticmethod
    def _disk_percent() -> float:
        usage = os.statvfs("/")
        used = usage.f_blocks - usage.f_bfree
        available = usage.f_bavail
        return 100.0 * used / (used + available) if used + available else 100.0

    def _gate(self, point: str) -> None:
        if self.p4_exists(self.config.p4_window_path):
            raise ProbeStop("P4_WINDOW_PRESENT", point)
        pct = self.disk_percent()
        if pct > self.config.disk_limit_percent:
            raise ProbeStop("ROOT_DISK_LIMIT", f"{pct:.3f}%>{self.config.disk_limit_percent:.3f}% at {point}")
        if time.monotonic() >= self.deadline:
            raise ProbeStop("TOTAL_DEADLINE")

    def _rpc(self, method: str, params: list[Any]) -> tuple[Any, dict[str, Any]]:
        if method not in RPC_ALLOWLIST or method == "debug_traceBlockByHash":
            raise ProbeStop("RPC_METHOD_BLOCKED", method)
        self._gate("before:" + method)
        began_mono = self.mono_ns()
        began_wall = self.wall_ns()
        timeout = min(self.config.per_request_timeout_s, max(0.001, self.deadline - time.monotonic()))
        try:
            result = self.transport.call(method, params, timeout)
        except Exception as exc:
            self._last_rpc_error = True
            raise ProbeStop("RPC_ERROR_NO_RETRY", f"{method}: {type(exc).__name__}: {exc}") from exc
        ended_mono = self.mono_ns()
        ended_wall = self.wall_ns()
        # Stop is checked immediately after response; do not issue another request.
        try:
            self._gate("after:" + method)
        except ProbeStop as exc:
            self._record({"kind":"rpc","method":method,"params":params,"started_mono_ns":began_mono,"ended_mono_ns":ended_mono,"elapsed_ns":max(0,ended_mono-began_mono),"started_wall_ns":began_wall,"ended_wall_ns":ended_wall,"raw_result":result,"post_response_stop":exc.reason})
            raise
        record={"kind":"rpc","method":method,"params":params,"started_mono_ns":began_mono,"ended_mono_ns":ended_mono,"elapsed_ns":max(0,ended_mono-began_mono),"started_wall_ns":began_wall,"ended_wall_ns":ended_wall,"result_sha256":sha_json(result),"raw_result":result}
        self._record(record)
        return result, record

    def run(self, observer_ready_event: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.deadline:
            self.deadline = time.monotonic() + self.config.runtime_s
        candidates: list[dict[str, Any]] = []
        try:
            self._gate("startup")
            validate_observer_ready(observer_ready_event)
            self._record({"kind":"observer_gate","readiness_class":"channels_ready_ack_only","head_health_asserted":False,"event":observer_ready_event,"mono_ns":self.mono_ns(),"wall_ns":self.wall_ns()})
            version, _ = self._rpc("web3_clientVersion", [])
            chain_id_raw, _ = self._rpc("eth_chainId", [])
            chain_id = parse_quantity(chain_id_raw, "eth_chainId")
            if chain_id != EXPECTED_CHAIN_ID:
                raise ProbeStop("CHAIN_ID_MISMATCH", f"observed={chain_id}, expected={EXPECTED_CHAIN_ID}")
            head, _ = self._rpc("eth_getBlockByNumber", ["latest", True])
            validate_block(head, require_transactions=True)
            if not head.get("hash"):
                raise ProbeStop("HEAD_HASH_MISSING")
            chain = [head]
            while len(chain) < self.config.max_blocks + 1:
                parent_hash = chain[-1].get("parentHash")
                if not isinstance(parent_hash, str):
                    raise ProbeStop("PARENT_HASH_MISSING")
                parent, _ = self._rpc("eth_getBlockByHash", [parent_hash, True])
                validate_block(parent, require_transactions=True)
                if parent.get("hash", "").lower() != parent_hash.lower():
                    raise ProbeStop("PARENT_HASH_MISMATCH")
                if parse_quantity(parent.get("number"), "block.number") + 1 != parse_quantity(chain[-1].get("number"), "child.number"):
                    raise ProbeStop("PARENT_NUMBER_GAP")
                if chain[-1].get("parentHash", "").lower() != parent.get("hash", "").lower():
                    raise ProbeStop("PARENT_LINK_MISMATCH")
                chain.append(parent)
            for block in chain[:self.config.max_blocks]:
                number=parse_quantity(block.get("number"),"block.number")
                parent=chain[chain.index(block)+1] if chain.index(block)+1<len(chain) else None
                txs=block.get("transactions") or []
                marker=classify_start_tx0(txs[0] if txs else None, number)
                rec={"kind":"block_candidate","chain_id":chain_id,"client_version":version,"block_number":number,"block_hash":block.get("hash"),"parent_hash":block.get("parentHash"),"parent_number":parse_quantity(parent.get("number"),"parent.number") if parent else None,"parent_hash_from_block":parent.get("hash") if parent else None,"parent_state_root":parent.get("stateRoot") if parent else None,"tx0":marker,"current_hash_before":head.get("hash"),"readiness_class":"posthoc_trace_only","net_early_asserted":False}
                if parent is None or not parent.get("stateRoot"):
                    rec.update(sample_status="PARENT_STATE_ROOT_MISSING",state_delta_status="UNKNOWN")
                    candidates.append(rec);continue
                if not marker.get("eligible_start_block_tx0",False):
                    rec.update(sample_status="TX0_NOT_VERIFIED_STARTBLOCK",state_delta_status="UNKNOWN")
                    candidates.append(rec);continue
                tx_hash=marker["hash"]
                receipt, _ = self._rpc("eth_getTransactionReceipt", [tx_hash])
                receipt_match=isinstance(receipt,dict) and str(receipt.get("transactionHash","")).lower()==tx_hash.lower() and str(receipt.get("blockHash","")).lower()==str(block.get("hash","")).lower() and parse_optional_quantity(receipt.get("blockNumber"))==number and parse_optional_quantity(receipt.get("transactionIndex"))==0
                rec["receipt"]={"status":"RECEIPT_FOUND" if isinstance(receipt,dict) else "RECEIPT_NULL","binding":"MATCHED" if receipt_match else ("MISMATCH" if isinstance(receipt,dict) else "UNKNOWN_NULL"),"result":receipt,"sha256":sha_json(receipt)}
                trace, _ = self._rpc("debug_traceTransaction", [tx_hash, TRACE_CONFIG])
                rec["trace"]={"method":"debug_traceTransaction","tx_hash":tx_hash,"config":TRACE_CONFIG,"result":trace,"sha256":sha_json(trace)}
                trace_summary=summarize_prestate_diff(trace)
                rec.update(trace_summary)
                rec["sample_status"]="TRACE_RETURNED"
                candidates.append(rec)
            # One postflight check at the original head height anchors the entire captured
            # parentHash chain. A changed hash leaves every candidate non-canonical/unknown.
            latest_after, _ = self._rpc("eth_getBlockByNumber", [quantity(parse_quantity(head.get("number"),"head.number")), False])
            validate_block(latest_after, require_transactions=False)
            head_unchanged=str(latest_after.get("hash")).lower()==str(head.get("hash")).lower()
            for rec in candidates:
                rec["canonicality_check_method"]="eth_getBlockByNumber at initial head height"
                rec["canonicality_reference_number"]=parse_quantity(head.get("number"),"head.number")
                rec["current_hash_after"]=latest_after.get("hash")
                rec["reorg_status"]="CANONICAL_ANCESTRY_HASH_STABLE" if head_unchanged else "REORG_OR_ANCESTRY_UNVERIFIED"
                self._record(rec)
            self._record({"kind":"run_summary","schema":"feed_arbos_probe/1","chain_id":chain_id,"chain_id_hex":hex(chain_id),"expected_chain_id":EXPECTED_CHAIN_ID,"feed_host_expected":EXPECTED_FEED_HOST,"client_version":version,"target_blocks":len(candidates),"max_blocks":self.config.max_blocks,"initial_head_hash":head.get("hash"),"postflight_head_hash":latest_after.get("hash"),"head_unchanged":head_unchanged,"readiness_class":"channels_ready_ack_only","head_health_asserted":False,"net_early_asserted":False,"trace_method":"debug_traceTransaction/prestateTracer diffMode","debug_traceBlockByHash_called":False,"mono_ns":self.mono_ns(),"wall_ns":self.wall_ns()})
        except ProbeStop as exc:
            for rec in candidates:
                if rec not in self.records:
                    rec["reorg_status"]="NOT_CHECKED_AFTER_ABORT"
                    rec["current_hash_after"]=None
                    self._record(rec)
            self._record({"kind":"probe_stop","reason":exc.reason,"detail":exc.detail,"mono_ns":self.mono_ns(),"wall_ns":self.wall_ns(),"retry_count":0})
        return self.records


def validate_observer_ready(event: dict[str, Any]) -> None:
    if event.get("schema") != "feed_shadow_live.event.v1" or event.get("kind") != "observed" or event.get("clock_domain") != "host_monotonic":
        raise ProbeStop("OBSERVER_READY_EVENT_INVALID")
    collector=event.get("collector")
    if not isinstance(collector,dict) or collector.get("kind")!="channels_ready" or not isinstance(collector.get("mono_ns"),int):
        raise ProbeStop("OBSERVER_CHANNELS_NOT_READY")
    start=event.get("collector_start")
    feed_host=(start.get("feed_host") if isinstance(start,dict) else collector.get("feed_host"))
    if feed_host != EXPECTED_FEED_HOST:
        raise ProbeStop("OBSERVER_FEED_HOST_UNKNOWN_OR_MISMATCH", str(feed_host))
    if not isinstance(event.get("received_mono_ns"),int):
        raise ProbeStop("OBSERVER_MONO_TIMESTAMP_MISSING")


def classify_start_tx0(tx: Any, block_number: int) -> dict[str, Any]:
    if not isinstance(tx,dict):
        return {"eligible_start_block_tx0":False,"reason":"TX0_MISSING"}
    input_data=tx.get("input",tx.get("data"))
    parsed={k:tx.get(k) for k in ("hash","type","transactionIndex","from","to")}
    checks={
        "type_0x6a":str(tx.get("type","")).lower()=="0x6a",
        "index_zero":parse_optional_quantity(tx.get("transactionIndex"))==0,
        "from_system":str(tx.get("from","")).lower()==SYSTEM_ADDRESS,
        "to_system":str(tx.get("to","")).lower()==SYSTEM_ADDRESS,
        "selector":isinstance(input_data,str) and input_data.startswith("0x") and input_data[2:10].lower()==START_BLOCK_SELECTOR,
        "abi_132_bytes":isinstance(input_data,str) and len(input_data)>=2 and (len(input_data)-2)//2==132 and len(input_data[2:])==264,
    }
    words=[]
    if checks["abi_132_bytes"]:
        payload=input_data[2:]
        try:
            words=[int(payload[i:i+64],16) for i in range(8,264,64)]
        except ValueError:
            words=[]
    checks["four_u64_words"] = len(words)==4 and all(v < 2**64 for v in words[1:])
    checks["l2_block_arg_matches"] = len(words)==4 and words[2]==block_number
    ok=all(checks.values()) and valid_hash(tx.get("hash"))
    parsed.update(input=input_data,abi_words=[hex(v) for v in words] if words else None,checks=checks,eligible_start_block_tx0=ok)
    parsed["reason"]="MATCHED_STARTBLOCK_TX0" if ok else "TX0_FIELDS_NOT_ALL_MATCHED"
    return parsed


def summarize_prestate_diff(trace: Any) -> dict[str, Any]:
    if not isinstance(trace,dict) or not isinstance(trace.get("pre"),dict) or not isinstance(trace.get("post"),dict):
        return {"state_delta_status":"TRACE_GAP","state_delta_available":False,"pre_account_count":None,"post_account_count":None,"changed_account_count":None,"changed_storage_slot_count":None,"trace_shape":type(trace).__name__}
    pre,post=trace["pre"],trace["post"]
    changed_accounts=set(); changed_slots=0
    for address in set(pre)|set(post):
        a,b=pre.get(address,{}),post.get(address,{})
        if not isinstance(a,dict) or not isinstance(b,dict):
            return {"state_delta_status":"TRACE_GAP_MALFORMED_DIFF","state_delta_available":False,"pre_account_count":len(pre),"post_account_count":len(post),"changed_account_count":None,"changed_storage_slot_count":None,"trace_shape":"prestate_diff_malformed_account"}
        keys=set(a)|set(b)
        diffs=[k for k in keys if canonical_json(a.get(k))!=canonical_json(b.get(k))]
        if diffs:
            changed_accounts.add(address)
            for key in diffs:
                if key=="storage":
                    sa,sb=a.get(key,{}) or {},b.get(key,{}) or {}
                    if not isinstance(sa,dict) or not isinstance(sb,dict):
                        return {"state_delta_status":"TRACE_GAP_MALFORMED_DIFF","state_delta_available":False,"pre_account_count":len(pre),"post_account_count":len(post),"changed_account_count":None,"changed_storage_slot_count":None,"trace_shape":"prestate_diff_malformed_storage"}
                    changed_slots+=sum(canonical_json(sa.get(s))!=canonical_json(sb.get(s)) for s in set(sa)|set(sb))
    available=bool(changed_accounts)
    return {"state_delta_status":"DELTA_OBSERVED" if available else "TRACE_GAP_EMPTY_OR_UNSUPPORTED","state_delta_available":available,"pre_account_count":len(pre),"post_account_count":len(post),"changed_account_count":len(changed_accounts),"changed_storage_slot_count":changed_slots,"trace_shape":"prestate_diff"}


def quantity(value: int) -> str:
    return "0x" + format(value, "x")

def canonical_json(value: Any) -> str:
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def sha_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()
def parse_quantity(value: Any, name: str) -> int:
    if not isinstance(value,str) or not value.startswith("0x"):
        raise ProbeStop("RPC_QUANTITY_INVALID",name)
    try:return int(value,16)
    except ValueError as exc:raise ProbeStop("RPC_QUANTITY_INVALID",name) from exc
def parse_optional_quantity(value: Any) -> int | None:
    try:return parse_quantity(value,"transactionIndex")
    except ProbeStop:return None
def valid_hash(value: Any) -> bool:
    if not isinstance(value,str) or not value.startswith("0x") or len(value)!=66:
        return False
    try: int(value[2:],16); return True
    except ValueError: return False

def validate_block(block: Any, *, require_transactions: bool) -> None:
    if not isinstance(block,dict) or not isinstance(block.get("number"),str) or not valid_hash(block.get("hash")) or not valid_hash(block.get("parentHash")):
        raise ProbeStop("BLOCK_HEADER_INVALID")
    if not valid_hash(block.get("stateRoot")):
        raise ProbeStop("BLOCK_STATE_ROOT_INVALID")
    parse_quantity(block["number"],"block.number")
    if require_transactions and not isinstance(block.get("transactions"),list):
        raise ProbeStop("BLOCK_TRANSACTIONS_MISSING")


def read_ready_event(stream: Any, deadline: float) -> dict[str, Any]:
    remaining=max(0.0,deadline-time.monotonic())
    if remaining==0.0 or not select.select([stream],[],[],remaining)[0]:
        raise ProbeStop("OBSERVER_READY_TIMEOUT")
    line=stream.readline()
    if not line: raise ProbeStop("OBSERVER_READY_EOF")
    try:event=json.loads(line)
    except json.JSONDecodeError as exc:raise ProbeStop("OBSERVER_READY_JSON_INVALID") from exc
    if not isinstance(event,dict):raise ProbeStop("OBSERVER_READY_EVENT_INVALID")
    validate_observer_ready(event)
    return event


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-url",default="http://127.0.0.1:8547")
    parser.add_argument("--p4-window-path",default="/data/census_work/P4_WINDOW")
    parser.add_argument("--runtime-s",type=float,default=MAX_RUNTIME_S)
    parser.add_argument("--observer-ready-stdin",action="store_true",help="require one C channels_ready JSONL event on stdin before any RPC")
    args=parser.parse_args(argv)
    if args.p4_window_path != "/data/census_work/P4_WINDOW":
        print(json.dumps({"kind":"probe_stop","reason":"P4_PATH_OVERRIDE_REFUSED","retry_count":0}),flush=True)
        return 2
    if not args.observer_ready_stdin:
        print(json.dumps({"kind":"probe_stop","reason":"OBSERVER_HANDSHAKE_REQUIRED","retry_count":0}),flush=True)
        return 2
    try:
        transport=HttpJsonRpc(args.rpc_url)
        probe=ReadOnlyProbe(transport,ProbeConfig(rpc_url=args.rpc_url,p4_window_path=args.p4_window_path,runtime_s=args.runtime_s),emit=lambda record: print(canonical_json(record),flush=True))
        probe.deadline=time.monotonic()+args.runtime_s
        probe._gate("startup-before-observer-ready")
        ready=read_ready_event(sys.stdin,probe.deadline)
        probe.run(ready)
        return 0 if not probe.records or probe.records[-1].get("kind")!="probe_stop" else 1
    except (ProbeStop,ValueError) as exc:
        reason=exc.reason if isinstance(exc,ProbeStop) else "CONFIG_INVALID"
        print(json.dumps({"kind":"probe_stop","reason":reason,"detail":str(exc),"retry_count":0}),flush=True)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
