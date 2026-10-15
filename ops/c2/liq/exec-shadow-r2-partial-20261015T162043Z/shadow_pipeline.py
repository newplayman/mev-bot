"""Production-grade read-only shadow pipeline for Rh liquidations and arbitrage.
Zero signing keys, zero sendRawTransaction methods, zero state override in live.
Strict endpoint whitelist (Ohio internal 172.31.20.134:8547 and local loopback 127.0.0.1).
Rate limited <= 2 rps, response limit <= 8 MiB per response, total <= 32 MiB.
"""
from __future__ import annotations
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Contract deployment constants
CONTRACT_ADDRESS = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe".lower()
FROZEN_EOA = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a".lower()
PM_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
DEPLOYED_RUNTIME_PREFIX = "adc63869"

# Security & White-list
ALLOWED_RPC_HOSTS = {"172.31.20.134:8547", "127.0.0.1:8545", "127.0.0.1:8547", "localhost:8545"}
FORBIDDEN_METHODS = {
    "eth_sendTransaction",
    "eth_sendRawTransaction",
    "eth_sign",
    "eth_signTransaction",
    "personal_sign",
    "personal_sendTransaction",
}
ALLOWED_READONLY_METHODS = {
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getCode",
    "eth_call",
    "eth_estimateGas",
    "debug_traceCall",
}

# ArbExecuted event topic: keccak256("ArbExecuted(address,address,uint8,uint256,uint256,uint256)")
# Or event ArbExecuted(address indexed tokenQuote, address indexed tokenBase, uint8 direction, uint256 amountIn, uint256 minProfit, uint256 realizedProfit)
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb".lower()

class ShadowPipelineError(Exception):
    pass

class RateLimiter:
    """Enforces <= 2 rps (minimum 500 ms between requests)."""
    def __init__(self, min_interval_s: float = 0.5):
        self.min_interval_s = min_interval_s
        self.last_call_time: float = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        elapsed = now - self.last_call_time
        if elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)
        self.last_call_time = time.monotonic()

@dataclass
class RPCBudget:
    max_rpc: int = 80
    max_blocks: int = 3
    max_resp_bytes: int = 8 * 1024 * 1024  # 8 MiB
    max_total_bytes: int = 32 * 1024 * 1024 # 32 MiB
    rpc_count: int = 0
    total_bytes_received: int = 0

    def check_and_add(self, bytes_len: int) -> None:
        if self.rpc_count >= self.max_rpc:
            raise ShadowPipelineError(f"RPC_BUDGET_EXCEEDED: rpc_count {self.rpc_count} >= max {self.max_rpc}")
        if bytes_len > self.max_resp_bytes:
            raise ShadowPipelineError(f"SINGLE_RESPONSE_TOO_LARGE: {bytes_len} > {self.max_resp_bytes}")
        if self.total_bytes_received + bytes_len > self.max_total_bytes:
            raise ShadowPipelineError(f"TOTAL_RPC_BYTES_EXCEEDED: {self.total_bytes_received + bytes_len} > {self.max_total_bytes}")
        self.rpc_count += 1
        self.total_bytes_received += bytes_len

def validate_endpoint(endpoint: str) -> None:
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in ("http", "https"):
        raise ShadowPipelineError(f"INVALID_ENDPOINT_SCHEME: {parsed.scheme}")
    host_port = parsed.netloc
    if host_port not in ALLOWED_RPC_HOSTS:
        raise ShadowPipelineError(f"ENDPOINT_NOT_IN_WHITELIST: {host_port} not in {ALLOWED_RPC_HOSTS}")

def compute_floor(estimate_gas: int, base_fee: int) -> int:
    """floor = (estimateGas * 13 + 9) // 10 * 3 * baseFee + 2e13"""
    if estimate_gas <= 0 or base_fee <= 0:
        raise ShadowPipelineError(f"DEGENERATE_GAS_OR_FEE: gas={estimate_gas}, baseFee={base_fee}")
    gas_component = (estimate_gas * 13 + 9) // 10
    cost = gas_component * 3 * base_fee
    floor_wei = cost + 20_000_000_000_000 # 2e13
    return floor_wei

def modify_calldata(
    raw_calldata_hex: str,
    *,
    min_profit: Optional[int] = None,
    deadline: Optional[int] = None,
    max_block: Optional[int] = None,
    amount_in: Optional[int] = None,
) -> str:
    """Strictly modifies the specified fields in executeArb calldata.
    Layout:
      4 bytes selector (0xac832dd5)
      32 bytes struct head pointer
      field 0 (32B): route offset
      field 1 (32B): tokenQuote
      field 2 (32B): amountIn (offset 100..132 bytes)
      field 3 (32B): minProfit (offset 132..164 bytes)
      field 4 (32B): deadline (offset 164..196 bytes)
      field 5 (32B): maxBlockNumber (offset 196..228 bytes)
    """
    raw = raw_calldata_hex.lower()
    if raw.startswith("0x"):
        raw = raw[2:]
    raw_b = bytearray.fromhex(raw)
    if len(raw_b) < 228:
        raise ShadowPipelineError(f"CALLDATA_TOO_SHORT: {len(raw_b)} bytes < 228")

    if amount_in is not None:
        raw_b[100:132] = amount_in.to_bytes(32, "big")
    if min_profit is not None:
        raw_b[132:164] = min_profit.to_bytes(32, "big")
    if deadline is not None:
        raw_b[164:196] = deadline.to_bytes(32, "big")
    if max_block is not None:
        raw_b[196:228] = max_block.to_bytes(32, "big")

    return "0x" + raw_b.hex()

def extract_trace_profit(trace_result: Dict[str, Any]) -> Tuple[int, str]:
    """Extract realizedProfit from ArbExecuted event logs in debug_traceCall result."""
    logs = trace_result.get("logs")
    if not isinstance(logs, list):
        # Look in calls recursively if needed
        return 0, "NO_LOGS_IN_TRACE"

    for log in logs:
        topics = log.get("topics", [])
        if topics and topics[0].lower() == ARB_EXECUTED_TOPIC:
            # Data contains: [0:32] direction/venues, [32:64] amountIn, [64:96] realizedProfit
            data_hex = log.get("data", "")
            if data_hex.startswith("0x"):
                data_hex = data_hex[2:]
            if len(data_hex) >= 192:
                # 3 words
                profit_hex = data_hex[128:192]
                profit = int(profit_hex, 16)
                return profit, "OK"
            elif len(data_hex) >= 64:
                # 1 or 2 words depending on indexed args
                profit_hex = data_hex[-64:]
                profit = int(profit_hex, 16)
                return profit, "OK"

    return 0, "EVENT_ARB_EXECUTED_NOT_FOUND"

@dataclass
class ShadowExecutionRecord:
    source_tx: str
    hash: str
    N_current: int
    route_pools: List[str]
    legs_count: int
    gross: int
    gas: int
    base_fee: int
    floor: int
    min_profit: int
    proof_seq: int
    raw_resp_sha256: str
    mono_ms: float
    block_age_s: float
    evidence_domain: str
    would_send: bool
    status: str
    revert_reason: Optional[str] = None
    degenerate_flag: Optional[str] = None

class ShadowPipelineRunner:
    def __init__(
        self,
        endpoint: str,
        out_jsonl: Path,
        readonly_live: bool = False,
        budget: Optional[RPCBudget] = None,
    ):
        validate_endpoint(endpoint)
        self.endpoint = endpoint
        self.out_jsonl = out_jsonl
        self.readonly_live = readonly_live
        self.budget = budget or RPCBudget()
        self.limiter = RateLimiter(min_interval_s=0.5)

    def rpc_call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        """Perform guarded read-only JSON-RPC call."""
        if method in FORBIDDEN_METHODS:
            raise ShadowPipelineError(f"FORBIDDEN_RPC_METHOD: {method}")
        if method not in ALLOWED_READONLY_METHODS:
            raise ShadowPipelineError(f"UNAUTHORIZED_RPC_METHOD: {method}")

        self.limiter.wait()
        req_obj = {
            "jsonrpc": "2.0",
            "id": self.budget.rpc_count + 1,
            "method": method,
            "params": params,
        }
        req_bytes = json.dumps(req_obj).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=req_bytes,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp_bytes = resp.read()
        except Exception as e:
            raise ShadowPipelineError(f"RPC_HTTP_ERROR: {e}")

        self.budget.check_and_add(len(resp_bytes))
        parsed = json.loads(resp_bytes.decode("utf-8"))
        return parsed

    def verify_onchain_binding(self, block_tag: str = "latest") -> Dict[str, Any]:
        """Bind to current block N, verify deployed contract runtime prefix and owner."""
        # 1. eth_getBlockByNumber
        hdr = self.rpc_call("eth_getBlockByNumber", [block_tag, False]).get("result")
        if not hdr:
            raise ShadowPipelineError("BLOCK_HEADER_EMPTY")
        n_curr = int(hdr["number"], 16)
        base_fee = int(hdr.get("baseFeePerGas", "0x0"), 16)
        block_time = int(hdr.get("timestamp", "0x0"), 16)
        now_ts = int(time.time())
        block_age_s = float(now_ts - block_time)

        if base_fee == 0:
            raise ShadowPipelineError(f"DEGENERATE_BASE_FEE_ZERO: block {n_curr}")

        # 2. eth_getCode
        code_resp = self.rpc_call("eth_getCode", [CONTRACT_ADDRESS, hex(n_curr)]).get("result", "")
        if not code_resp or not code_resp.startswith("0x"):
            raise ShadowPipelineError("CONTRACT_CODE_EMPTY")
        if DEPLOYED_RUNTIME_PREFIX not in code_resp.lower():
            raise ShadowPipelineError(f"RUNTIME_MISMATCH: {DEPLOYED_RUNTIME_PREFIX} not in code")

        # 3. verify owner via eth_call (owner() selector = 0x8da5cb5b)
        owner_call = self.rpc_call("eth_call", [{"to": CONTRACT_ADDRESS, "data": "0x8da5cb5b"}, hex(n_curr)])
        owner_res = owner_call.get("result", "")
        # Check last 40 hex chars
        owner_addr = "0x" + owner_res[-40:].lower()
        if owner_addr != FROZEN_EOA:
            raise ShadowPipelineError(f"OWNER_MISMATCH: expected {FROZEN_EOA}, got {owner_addr}")

        return {
            "N": n_curr,
            "base_fee": base_fee,
            "block_time": block_time,
            "block_age_s": block_age_s,
            "owner": owner_addr,
        }

    def simulate_shadow_route(
        self,
        route_item: Dict[str, Any],
        head_info: Dict[str, Any],
        *,
        evidence_domain: str = "CURRENT_READONLY",
    ) -> ShadowExecutionRecord:
        """Run traceCall, compute floor, and perform final eth_call check."""
        t_start = time.monotonic()
        tx = route_item["tx"]
        n_curr = head_info["N"]
        base_fee = head_info["base_fee"]
        block_age_s = head_info["block_age_s"]
        template = route_item["calldata_template"]
        if not template:
            # Degenerate: no template
            return ShadowExecutionRecord(
                source_tx=tx,
                hash=hashlib.sha256(tx.encode()).hexdigest(),
                N_current=n_curr,
                route_pools=route_item.get("path", []),
                legs_count=route_item.get("legs_count", 0),
                gross=0,
                gas=0,
                base_fee=base_fee,
                floor=0,
                min_profit=0,
                proof_seq=0,
                raw_resp_sha256="",
                mono_ms=0.0,
                block_age_s=block_age_s,
                evidence_domain=evidence_domain,
                would_send=False,
                status="DEGENERATE",
                degenerate_flag="NO_CALLDATA_TEMPLATE",
            )

        # 1. Modify calldata for probing: minProfit = 2e13, deadline = block_time + 60, maxBlock = n_curr + 1
        probe_deadline = head_info["block_time"] + 60
        probe_max_block = n_curr + 1
        initial_min_profit = 20_000_000_000_000 # 2e13
        probe_calldata = modify_calldata(
            template,
            min_profit=initial_min_profit,
            deadline=probe_deadline,
            max_block=probe_max_block,
        )

        # 2. Perform debug_traceCall
        tx_call = {
            "from": FROZEN_EOA,
            "to": CONTRACT_ADDRESS,
            "value": "0x0",
            "data": probe_calldata,
        }
        trace_resp = self.rpc_call("debug_traceCall", [tx_call, hex(n_curr), {"tracer": "callTracer", "tracerConfig": {"withLog": True}}])
        trace_res = trace_resp.get("result", {})
        gross, trace_status = extract_trace_profit(trace_res)

        # 3. Perform eth_estimateGas
        gas_resp = self.rpc_call("eth_estimateGas", [tx_call, hex(n_curr)])
        if "error" in gas_resp or not gas_resp.get("result"):
            gas = 0
            floor = 0
            revert_msg = gas_resp.get("error", {}).get("message", "ESTIMATE_GAS_FAILED")
            mono_ms = (time.monotonic() - t_start) * 1000.0
            return ShadowExecutionRecord(
                source_tx=tx,
                hash=hashlib.sha256(probe_calldata.encode()).hexdigest(),
                N_current=n_curr,
                route_pools=route_item.get("path", []),
                legs_count=route_item.get("legs_count", 0),
                gross=gross,
                gas=0,
                base_fee=base_fee,
                floor=0,
                min_profit=initial_min_profit,
                proof_seq=self.budget.rpc_count,
                raw_resp_sha256=hashlib.sha256(json.dumps(gas_resp).encode()).hexdigest(),
                mono_ms=mono_ms,
                block_age_s=block_age_s,
                evidence_domain=evidence_domain,
                would_send=False,
                status="REVERT",
                revert_reason=revert_msg,
            )

        gas = int(gas_resp["result"], 16)
        floor = compute_floor(gas, base_fee)

        # 4. Check floor condition: gross >= floor
        if gross < floor:
            mono_ms = (time.monotonic() - t_start) * 1000.0
            return ShadowExecutionRecord(
                source_tx=tx,
                hash=hashlib.sha256(probe_calldata.encode()).hexdigest(),
                N_current=n_curr,
                route_pools=route_item.get("path", []),
                legs_count=route_item.get("legs_count", 0),
                gross=gross,
                gas=gas,
                base_fee=base_fee,
                floor=floor,
                min_profit=floor,
                proof_seq=self.budget.rpc_count,
                raw_resp_sha256=hashlib.sha256(json.dumps(gas_resp).encode()).hexdigest(),
                mono_ms=mono_ms,
                block_age_s=block_age_s,
                evidence_domain=evidence_domain,
                would_send=False,
                status="OK_BELOW_FLOOR",
                revert_reason=f"GROSS_{gross}_LESS_THAN_FLOOR_{floor}",
            )

        # 5. Final re-encoding with minProfit = floor and final eth_call
        final_calldata = modify_calldata(
            template,
            min_profit=floor,
            deadline=probe_deadline,
            max_block=probe_max_block,
        )
        final_call_obj = {
            "from": FROZEN_EOA,
            "to": CONTRACT_ADDRESS,
            "value": "0x0",
            "data": final_calldata,
        }
        final_resp = self.rpc_call("eth_call", [final_call_obj, hex(n_curr)])
        mono_ms = (time.monotonic() - t_start) * 1000.0

        if "error" in final_resp:
            return ShadowExecutionRecord(
                source_tx=tx,
                hash=hashlib.sha256(final_calldata.encode()).hexdigest(),
                N_current=n_curr,
                route_pools=route_item.get("path", []),
                legs_count=route_item.get("legs_count", 0),
                gross=gross,
                gas=gas,
                base_fee=base_fee,
                floor=floor,
                min_profit=floor,
                proof_seq=self.budget.rpc_count,
                raw_resp_sha256=hashlib.sha256(json.dumps(final_resp).encode()).hexdigest(),
                mono_ms=mono_ms,
                block_age_s=block_age_s,
                evidence_domain=evidence_domain,
                would_send=False,
                status="REVERT",
                revert_reason=final_resp["error"].get("message", "FINAL_CALL_REVERTED"),
            )

        # Determine would_send:
        # STRICT RULE: mock/domain synthetic or HISTORICAL_REPLAY NEVER outputs would_send=True.
        # Lagging head (> 120s) in live NEVER outputs would_send=True.
        is_would_send = (
            evidence_domain == "CURRENT_READONLY"
            and self.readonly_live
            and block_age_s <= 120.0
            and gross >= floor
        )

        return ShadowExecutionRecord(
            source_tx=tx,
            hash=hashlib.sha256(final_calldata.encode()).hexdigest(),
            N_current=n_curr,
            route_pools=route_item.get("path", []),
            legs_count=route_item.get("legs_count", 0),
            gross=gross,
            gas=gas,
            base_fee=base_fee,
            floor=floor,
            min_profit=floor,
            proof_seq=self.budget.rpc_count,
            raw_resp_sha256=hashlib.sha256(json.dumps(final_resp).encode()).hexdigest(),
            mono_ms=mono_ms,
            block_age_s=block_age_s,
            evidence_domain=evidence_domain,
            would_send=is_would_send,
            status="OK",
        )

    def append_record(self, record: ShadowExecutionRecord) -> None:
        """Exclusively append to the designated JSONL path."""
        with open(self.out_jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
