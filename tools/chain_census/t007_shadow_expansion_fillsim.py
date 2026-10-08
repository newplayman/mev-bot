#!/usr/bin/env python3
"""T-007 影子候选 q+1/q+2 模拟采集器。

基于 T-018 真实采集器演进 (最小 fork/adapter)：
源文件 SHA256: 0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8
(原路径: B/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py)

核心特性与守门：
1. 真实读取候选流、等待 qb+1/qb+2、只读模拟 (eth_call + debug_traceCall) 与 final footer 退出审计。
2. 强制使用 18600 只读研究网关 (默认 http://127.0.0.1:18600)，绝不连接生产 8547 (裸 8547 显式拒绝)。
3. 白名单方法严格限制：eth_getBlockByNumber, eth_call, debug_traceCall, eth_blockNumber；绝无交易发送方法。
4. 深度接入 netmetrics adapter (提取 root gasUsed、计算真实 baseFee/effectiveGasPrice)，严禁常数伪造。
5. 支持识别候选路径是否涉及补充扩展池 (involves_complement_pool)。
6. 严格守门：P4_WINDOW 存在停、父级 stop_file 停、响应字节超限 (>8MB) 截断、磁盘 >85% 告警。
7. 绝对不签名、不发送、不读取私钥、不武装真实账户。
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# 导入 netmetrics 适配器
try:
    from tools.chain_census.t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas
except ImportError:
    try:
        from t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas
    except ImportError:
        _here = Path(__file__).resolve().parent
        if str(_here) not in sys.path:
            sys.path.insert(0, str(_here))
        from t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas

try:
    import websocket
except ImportError as exc:  # pragma: no cover
    raise SystemExit("缺少 websocket-client；请在采集环境安装后运行") from exc

T018_SOURCE_SHA256 = "0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8"
ARB_EXECUTED = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
P4_WINDOW = Path("/data/census_work/P4_WINDOW")
RPC_PAUSE = Path("/home/u00/tri3/RPC_PAUSE")
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
READONLY_METHODS = {"eth_getBlockByNumber", "eth_call", "debug_traceCall", "eth_blockNumber"}
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_PENDING = 16_384
MAX_HEAD_HASHES = 4096


def check_disk_usage_pct(path: str = "/") -> float:
    env_mock = os.environ.get("MOCK_DISK_USAGE_PCT")
    if env_mock is not None:
        try:
            return float(env_mock)
        except ValueError:
            pass
    try:
        usage = shutil.disk_usage(path)
        return (usage.used / usage.total) * 100.0
    except Exception:
        return 0.0


class Rpc:
    """受护栏约束的只读 JSON-RPC 客户端。"""

    def __init__(self, url: str, timeout_s: float):
        self.url = url
        self.timeout_s = timeout_s
        self.lock = threading.Lock()
        self.seq = 1
        self.stop_file: Path | None = None

    def stop_reason(self) -> str | None:
        if P4_WINDOW.exists():
            return "P4_WINDOW_PRESENT"
        if RPC_PAUSE.exists():
            return "RPC_PAUSE_PRESENT"
        if self.stop_file is not None and self.stop_file.exists():
            return "PARENT_STOP_FILE_PRESENT"
        if check_disk_usage_pct("/") > 85.0:
            return "ROOT_DISK_USAGE_GT_85"
        return None

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in READONLY_METHODS:
            return {"ok": False, "error_kind": "METHOD_NOT_ALLOWLISTED", "error": method, "rtt_ms": 0.0}
        reason = self.stop_reason()
        if reason is not None:
            return {"ok": False, "error_kind": reason, "error": reason, "rtt_ms": 0.0}

        with self.lock:
            req_id = self.seq
            self.seq += 1
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        start = time.monotonic_ns()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            elapsed_ms = (time.monotonic_ns() - start) / 1_000_000.0
            if len(raw) > MAX_RESPONSE_BYTES:
                return {
                    "ok": False,
                    "error_kind": "RESPONSE_TOO_LARGE",
                    "error": f"response exceeds {MAX_RESPONSE_BYTES} bytes",
                    "rtt_ms": elapsed_ms,
                }
            payload = json.loads(raw)
            if "error" in payload:
                return {"ok": False, "error_kind": "JSON_RPC_ERROR", "error": payload["error"], "rtt_ms": elapsed_ms}
            return {"ok": True, "result": payload.get("result"), "rtt_ms": elapsed_ms}
        except Exception as exc:
            elapsed_ms = (time.monotonic_ns() - start) / 1_000_000.0
            return {
                "ok": False,
                "error_kind": "TRANSPORT_ERROR",
                "error": {"type": type(exc).__name__, "message": str(exc)},
                "rtt_ms": elapsed_ms,
            }


def walk_trace_logs(node: Any):
    if isinstance(node, dict):
        if node.get("error") or node.get("revertReason"):
            return
        for log in node.get("logs", []) if isinstance(node.get("logs"), list) else []:
            if isinstance(log, dict):
                yield log
        calls = node.get("calls", [])
        if isinstance(calls, list):
            for child in calls:
                yield from walk_trace_logs(child)


def word_int(data: str, index: int) -> int:
    clean = data.removeprefix("0x")
    start = index * 64
    if len(clean) < start + 64:
        raise ValueError("event data word missing")
    return int(clean[start:start + 64], 16)


def classify_trace(trace: Any, executor: str) -> dict[str, Any]:
    if isinstance(trace, dict) and trace.get("error"):
        return {
            "outcome": "CHAIN_REVERT",
            "events": [],
            "trace_error": trace.get("error"),
            "trace_revert_reason": trace.get("revertReason"),
        }
    executor = executor.lower()
    events: list[dict[str, Any]] = []

    def nested_errors(node: Any, is_root: bool = True) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if not isinstance(node, dict):
            return found
        if not is_root and (node.get("error") or node.get("revertReason")):
            found.append({"to": node.get("to"), "error": node.get("error"), "revert_reason": node.get("revertReason")})
        for child in node.get("calls", []) if isinstance(node.get("calls"), list) else []:
            found.extend(nested_errors(child, False))
        return found

    call_errors = nested_errors(trace)
    for log in walk_trace_logs(trace):
        if str(log.get("address", "")).lower() != executor:
            continue
        topics = log.get("topics") or []
        topic0 = str(topics[0]).lower() if topics else ""
        data = str(log.get("data", "0x"))
        try:
            if topic0 == ARB_SKIPPED and len(topics) == 1:
                if len(data.removeprefix("0x")) != 128:
                    raise ValueError("ArbSkipped data length mismatch")
                events.append({
                    "kind": "ArbSkipped",
                    "guard_index": word_int(data, 0),
                    "observed": str(word_int(data, 1)),
                    "raw": log,
                })
            elif topic0 == ARB_EXECUTED and len(topics) == 3:
                if len(data.removeprefix("0x")) != 256:
                    raise ValueError("ArbExecuted data length mismatch")
                events.append({
                    "kind": "ArbExecuted",
                    "token_quote": "0x" + str(topics[1])[-40:],
                    "token_base": "0x" + str(topics[2])[-40:],
                    "direction": word_int(data, 0),
                    "amount_in": str(word_int(data, 1)),
                    "min_profit": str(word_int(data, 2)),
                    "realized_profit_quote_raw": str(word_int(data, 3)),
                    "raw": log,
                })
        except (ValueError, TypeError) as exc:
            events.append({"kind": "UNKNOWN_SCHEMA", "error": str(exc), "raw": log})

    if len(events) == 1 and events[0]["kind"] in ("ArbExecuted", "ArbSkipped"):
        outcome = events[0]["kind"]
    elif events:
        outcome = "UNKNOWN_MULTIPLE_OR_SCHEMA"
    else:
        outcome = "UNKNOWN_NESTED_CALL_REVERT" if call_errors else "UNKNOWN_NO_EXECUTOR_EVENT"
    return {
        "outcome": outcome,
        "events": events,
        "nested_call_errors": call_errors,
        "trace_error": trace.get("error") if isinstance(trace, dict) else None,
        "trace_revert_reason": trace.get("revertReason") if isinstance(trace, dict) else None,
    }


def load_context(row: dict[str, Any]) -> dict[str, Any]:
    context = row.get("run_context")
    return context if isinstance(context, dict) else {}


def rpc_summary(response: dict[str, Any]) -> dict[str, Any]:
    summary = {key: response[key] for key in ("ok", "rtt_ms", "error_kind", "error") if key in response}
    if response.get("ok"):
        result = response.get("result")
        summary["result_type"] = type(result).__name__
        if isinstance(result, str):
            summary["result_bytes"] = max(0, (len(result.removeprefix("0x")) + 1) // 2)
    return summary


def parse_observer_footer(path: Path) -> dict[str, Any] | None:
    pattern = re.compile(
        r"\[shadow-candidates\]\s+records_written=(\d+)\s+records_dropped=(\d+)\s+incomplete=(true|false)\s*$"
    )
    try:
        matches = []
        with path.open("r", encoding="utf-8", errors="replace") as source:
            for line in source:
                match = pattern.search(line.rstrip("\r\n"))
                if match:
                    matches.append({
                        "records_written": int(match.group(1)),
                        "records_dropped": int(match.group(2)),
                        "incomplete": match.group(3) == "true",
                    })
        return matches[0] if len(matches) == 1 else None
    except OSError:
        return None


def read_observer_summary(metrics_path: Path, log_path: Path | None) -> tuple[dict[str, Any] | None, str]:
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        stats = metrics.get("shadow_candidate_observer")
        if isinstance(stats, dict) and "records_written" in stats and "records_dropped" in stats:
            return {
                "records_written": int(stats["records_written"]),
                "records_dropped": int(stats["records_dropped"]),
                "incomplete": None,
            }, "metrics_json"
    except (OSError, ValueError, TypeError):
        pass
    if log_path is not None:
        footer = parse_observer_footer(log_path)
        if footer is not None:
            return footer, "stderr_footer"
    return None, "unknown"


def parse_newheads_ack(message: Any) -> str:
    if not isinstance(message, dict) or "error" in message:
        raise ValueError(f"eth_subscribe failed: {message!r}")
    if message.get("id") != 1 or not isinstance(message.get("result"), str) or not message["result"]:
        raise ValueError("invalid newHeads subscription acknowledgement")
    return message["result"]


def parse_newheads_notification(message: Any, subscription_id: str) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise ValueError("websocket message is not an object")
    params = message.get("params")
    if message.get("method") != "eth_subscription" or not isinstance(params, dict):
        raise ValueError("unexpected websocket method; expected eth_subscription")
    if params.get("subscription") != subscription_id:
        raise ValueError("unexpected newHeads subscription id")
    result = params.get("result")
    if not isinstance(result, dict):
        raise ValueError("invalid newHeads notification result")
    number_text = result.get("number")
    block_hash = result.get("hash")
    if not (
        isinstance(number_text, str)
        and number_text.startswith("0x")
        and isinstance(block_hash, str)
        and len(block_hash) == 66
        and block_hash.startswith("0x")
    ):
        raise ValueError("newHeads notification missing valid number/hash")
    result["t018_received_monotonic_ns"] = time.monotonic_ns()
    return result


def extract_involved_pools(candidate_row: dict[str, Any]) -> set[str]:
    """提取候选涉及的池地址集合（规范为小写）。"""
    order = candidate_row.get("candidate_order")
    if not isinstance(order, dict):
        return set()
    plan = order.get("arb_plan")
    if not isinstance(plan, dict):
        return set()
    pools = set()
    for key in ("pool0", "pool1", "pool2", "pool"):
        val = plan.get(key)
        if isinstance(val, str) and val.startswith("0x"):
            pools.add(val.lower())
    legs = plan.get("legs")
    if isinstance(legs, list):
        for leg in legs:
            if isinstance(leg, dict) and "pool" in leg:
                val = str(leg["pool"]).lower()
                pools.add(val)
    return pools


def simulate_one(
    rpc: Rpc,
    row: dict[str, Any],
    target_number: int,
    block: dict[str, Any],
    gas_cap: int,
    max_lateness_ms: float,
    verified_owners: set[tuple[str, str, str]],
    complement_pools: set[str] | None = None,
    is_synthetic: bool = False,
) -> dict[str, Any]:
    context = load_context(row)
    executor = context.get("executor_address") or context.get("executor")
    owner = context.get("owner_address") or context.get("owner")
    calldata = row.get("calldata")
    if not (
        isinstance(executor, str)
        and isinstance(owner, str)
        and isinstance(calldata, str)
        and calldata.startswith("0x")
    ):
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "INCOMPLETE_CANDIDATE_IDENTITY",
            "required": ["executor_address", "owner_address", "calldata"],
        }
    executor = executor.lower()
    owner = owner.lower()
    if executor != KNOWN_EXECUTOR:
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "UNKNOWN_EXECUTOR_IDENTITY",
            "executor": executor,
            "expected_executor": KNOWN_EXECUTOR,
        }
    if len(owner) != 42 or not owner.startswith("0x") or any(ch not in "0123456789abcdef" for ch in owner[2:]):
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "UNKNOWN_OWNER_IDENTITY",
            "owner": owner,
        }
    gas = row.get("gas_limit")
    try:
        gas_int = int(gas)
    except (TypeError, ValueError):
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "INCOMPLETE_GAS_LIMIT",
        }
    if gas_int <= 0 or gas_int > gas_cap:
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "GAS_LIMIT_OUT_OF_POLICY",
            "gas_limit": gas_int,
            "gas_cap": gas_cap,
        }
    block_hash = block.get("hash")
    if not isinstance(block_hash, str):
        return {
            "candidate_seq": row.get("candidate_seq"),
            "target_block": target_number,
            "outcome": "INCOMPLETE_BLOCK_HASH",
        }
    call = {"from": owner, "to": executor, "data": calldata, "gas": hex(gas_int), "value": "0x0"}
    block_ref = {"blockHash": block_hash, "requireCanonical": True}
    owner_key = (executor, owner, block_hash.lower())
    head_received_ns = block.get("head_received_monotonic_ns")

    def state_deadline(stage: str) -> dict[str, Any] | None:
        stop_check = getattr(rpc, "stop_reason", None)
        stop_outcome = stop_check() if callable(stop_check) else None
        if stop_outcome is not None:
            return {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "outcome": stop_outcome,
                "collector_stop": True,
                "stop_stage": stage,
            }
        if not isinstance(head_received_ns, int):
            return {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "outcome": "LATE_STATE",
                "late_stage": stage,
                "head_received_monotonic_ns": None,
            }
        age_ms = (time.monotonic_ns() - head_received_ns) / 1_000_000.0
        if age_ms > max_lateness_ms:
            return {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "outcome": "LATE_STATE",
                "late_stage": stage,
                "head_received_monotonic_ns": head_received_ns,
                "head_to_rpc_stage_ms": age_ms,
            }
        return None

    expired = state_deadline("before_owner_lookup")
    if expired is not None:
        return expired

    if owner_key not in verified_owners:
        owner_issued_ns = time.monotonic_ns()
        owner_call = rpc.call(
            "eth_call",
            [{"from": owner, "to": executor, "data": "0x8da5cb5b", "gas": "0x186a0", "value": "0x0"}, block_ref],
        )
        owner_completed_ns = time.monotonic_ns()
        if owner_call.get("error_kind") in (
            "P4_WINDOW_PRESENT",
            "RPC_PAUSE_PRESENT",
            "PARENT_STOP_FILE_PRESENT",
            "ROOT_DISK_USAGE_GT_85",
        ):
            return {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "outcome": owner_call["error_kind"],
                "head_received_monotonic_ns": block.get("head_received_monotonic_ns"),
                "owner_lookup_issued_monotonic_ns": owner_issued_ns,
                "owner_lookup_completed_monotonic_ns": owner_completed_ns,
                "collector_stop": True,
                "owner_call": owner_call,
            }
        expired = state_deadline("after_owner_lookup")
        if expired is not None:
            expired["owner_call"] = rpc_summary(owner_call)
            expired["owner_lookup_issued_monotonic_ns"] = owner_issued_ns
            expired["owner_lookup_completed_monotonic_ns"] = owner_completed_ns
            return expired
        owner_observed = None
        if owner_call["ok"] and isinstance(owner_call.get("result"), str):
            clean_owner = owner_call["result"].removeprefix("0x")
            if len(clean_owner) == 64:
                owner_observed = "0x" + clean_owner[-40:].lower()
        if owner_observed is None:
            return {
                "schema": "shadow_fillsim_result_v1",
                "pipeline": row.get("pipeline"),
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "target_block_hash": block_hash,
                "outcome": "OWNER_LOOKUP_ERROR",
                "head_received_monotonic_ns": block.get("head_received_monotonic_ns"),
                "owner_lookup_issued_monotonic_ns": owner_issued_ns,
                "owner_lookup_completed_monotonic_ns": owner_completed_ns,
                "owner_call": owner_call,
            }
        if owner_observed != owner:
            return {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": row.get("candidate_seq"),
                "order_id": row.get("order_id"),
                "quote_block": row.get("quote_block"),
                "target_block": target_number,
                "target_block_hash": block_hash,
                "outcome": "OWNER_MISMATCH",
                "owner_context": owner,
                "owner_observed": owner_observed,
                "head_received_monotonic_ns": block.get("head_received_monotonic_ns"),
                "owner_lookup_issued_monotonic_ns": owner_issued_ns,
                "owner_lookup_completed_monotonic_ns": owner_completed_ns,
                "owner_call": owner_call,
            }
        verified_owners.add(owner_key)
        if len(verified_owners) > MAX_HEAD_HASHES * 2:
            verified_owners.pop()

    issued_ns = time.monotonic_ns()
    expired = state_deadline("before_candidate_eth_call")
    if expired is not None:
        return expired

    eth_call = rpc.call("eth_call", [call, block_ref])
    expired = state_deadline("before_debug_trace_call")
    if expired is not None:
        expired["eth_call"] = rpc_summary(eth_call)
        expired["simulation_issued_monotonic_ns"] = issued_ns
        expired["simulation_completed_monotonic_ns"] = time.monotonic_ns()
        return expired

    trace = rpc.call(
        "debug_traceCall",
        [call, block_ref, {"tracer": "callTracer", "tracerConfig": {"withLog": True}}],
    )
    completed_ns = time.monotonic_ns()

    if not trace["ok"]:
        classification = {
            "outcome": "TRACE_TRANSPORT_ERROR" if trace.get("error_kind") == "TRANSPORT_ERROR" else "TRACE_RPC_ERROR",
            "events": [],
            "trace_error": trace.get("error"),
        }
    else:
        classification = classify_trace(trace["result"], executor)

    if not eth_call["ok"]:
        eth_error_text = json.dumps(eth_call.get("error", ""), ensure_ascii=False).lower()
        eth_is_revert = "revert" in eth_error_text or "execution reverted" in eth_error_text
        eth_kind = "CHAIN_REVERT" if eth_is_revert else eth_call.get("error_kind", "JSON_RPC_ERROR")
        classification["eth_call_outcome"] = eth_kind
        classification["eth_call_error"] = eth_call.get("error")
        if trace.get("ok") and (classification.get("events") or classification.get("outcome") not in ("CHAIN_REVERT",)):
            classification["outcome"] = "UNKNOWN_RPC_STATE_MISMATCH"
            classification["consistency"] = "eth_call_error_vs_trace_success_or_events"
    else:
        classification["eth_call_outcome"] = "RETURNED"
        classification["eth_call_return"] = eth_call.get("result")
        if classification.get("outcome") == "CHAIN_REVERT":
            classification["underlying_outcome"] = "CHAIN_REVERT"
            classification["outcome"] = "UNKNOWN_RPC_STATE_MISMATCH"
            classification["consistency"] = "trace_reverted_vs_eth_call_returned"

    for response in (eth_call, trace):
        if response.get("error_kind") in (
            "P4_WINDOW_PRESENT",
            "RPC_PAUSE_PRESENT",
            "PARENT_STOP_FILE_PRESENT",
            "ROOT_DISK_USAGE_GT_85",
        ):
            classification["outcome"] = response["error_kind"]
            classification["collector_stop"] = True
            break

    head_to_issue_ms = (issued_ns - head_received_ns) / 1_000_000.0 if isinstance(head_received_ns, int) else None
    head_to_complete_ms = (
        (completed_ns - head_received_ns) / 1_000_000.0 if isinstance(head_received_ns, int) else None
    )
    if not classification.get("collector_stop") and (
        head_to_issue_ms is None or head_to_issue_ms > max_lateness_ms or head_to_complete_ms > max_lateness_ms
    ):
        classification["underlying_outcome"] = classification.get("outcome")
        classification["outcome"] = "LATE_STATE"

    # 调用 netmetrics 适配器提取 root gas 与 fee context
    adapter_data = adapt_fillsim_trace(
        trace_rpc_response=trace,
        executor_address=executor,
        candidate_row=row,
        block_header=block,
        is_synthetic=is_synthetic,
    )

    # 识别是否涉及补充池
    involves_comp = False
    if complement_pools:
        involved_pools = extract_involved_pools(row)
        involves_comp = any(p in complement_pools for p in involved_pools)

    return {
        "schema": "shadow_fillsim_result_v1",
        "candidate_seq": row.get("candidate_seq"),
        "order_id": row.get("order_id"),
        "quote_block": row.get("quote_block"),
        "target_block": target_number,
        "target_block_hash": block_hash,
        "head_received_monotonic_ns": head_received_ns,
        "simulation_issued_monotonic_ns": issued_ns,
        "simulation_completed_monotonic_ns": completed_ns,
        "head_to_simulation_issue_ms": head_to_issue_ms,
        "head_to_simulation_complete_ms": head_to_complete_ms,
        "owner_verified": True,
        "quote_mode": context.get("quote_mode"),
        "config_sha256": context.get("config_sha256"),
        "executor": executor,
        "from": owner,
        "to": executor,
        "gas": hex(gas_int),
        "value": "0x0",
        "calldata": calldata,
        "eth_call": rpc_summary(eth_call),
        "debug_trace_call": rpc_summary(trace),
        "trace_root_gas_used": adapter_data["trace_root_gas_used"],
        "has_root_gas_used": adapter_data["has_root_gas_used"],
        "fee_context": adapter_data["fee_context"],
        "table_partition": adapter_data["table_partition"],
        "involves_complement_pool": involves_comp,
        **classification,
    }


def validate_rpc_url_not_bare_8547(url: str) -> None:
    """守门护栏：拒绝裸 8547 生产端口，必须经由 18600 研究只读网关。"""
    parsed = urllib.parse.urlparse(url)
    port = parsed.port
    if port == 8547:
        raise ValueError(
            f"BARE_PORT_8547_REFUSED: 拒绝直接连接生产节点端口 8547 ({url})！"
            "生产节点端口未配置 callTracer/只读白名单保护，必须使用 18600 只读研究网关 (http://127.0.0.1:18600)。"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate",
        action="append",
        required=True,
        metavar="LABEL=PATH",
        help="候选流路径，例如: phase_a=/data/run/shadow_candidates.jsonl",
    )
    parser.add_argument(
        "--metrics",
        action="append",
        metavar="LABEL=PATH",
        help="引擎最终 metrics.json 路径用于 reconciliation",
    )
    parser.add_argument(
        "--observer-log",
        action="append",
        metavar="LABEL=PATH",
        help="引擎 stderr 日志 (metrics.json 不可用时作为备选)",
    )
    parser.add_argument(
        "--tail-drain-s",
        type=float,
        default=30.0,
        help="模拟停止后收集尾部候选的最长等待秒数",
    )
    parser.add_argument("--output", required=True, type=Path, help="新建的结果 JSONL 路径")
    parser.add_argument(
        "--http-url",
        default="http://127.0.0.1:18600",
        help="18600 只读研究网关 HTTP 地址 (默认 http://127.0.0.1:18600，严禁裸 8547)",
    )
    parser.add_argument(
        "--rpc-url",
        default=None,
        help="--http-url 别名",
    )
    parser.add_argument("--ws-url", default="ws://127.0.0.1:8548", help="节点 newHeads WebSocket 地址")
    parser.add_argument("--timeout-s", type=float, default=2.0)
    parser.add_argument("--gas-cap", type=int, default=2_000_000)
    parser.add_argument("--max-lateness-ms", type=float, default=3000.0)
    parser.add_argument("--duration-s", type=float, default=3900.0, help="采集持续秒数 (>=3600s)")
    parser.add_argument("--stop-file", type=Path, help="外部停止文件")
    parser.add_argument("--complement-pools", type=Path, default=None, help="扩展补充池 JSON 清单")
    parser.add_argument("--synthetic", action="store_true", help="标记为合成测试运行 (分区写入 synthetic 表)")

    args = parser.parse_args(argv)

    if P4_WINDOW.exists():
        parser.error(f"P4_WINDOW present, refusing RPC calls: {P4_WINDOW}")
    if args.output.exists():
        parser.error(f"output already exists; refusing overwrite: {args.output}")

    # 确定 RPC URL 并严格守门
    rpc_url = args.rpc_url if args.rpc_url is not None else args.http_url
    try:
        validate_rpc_url_not_bare_8547(rpc_url)
    except ValueError as exc:
        parser.error(str(exc))

    sources: list[tuple[str, Path]] = []
    for item in args.candidate:
        if "=" not in item:
            parser.error(f"--candidate must be LABEL=PATH: {item}")
        label, raw_path = item.split("=", 1)
        path = Path(raw_path)
        if not label or any(existing == label for existing, _ in sources):
            parser.error(f"candidate labels must be nonempty and unique: {label}")
        sources.append((label, path))

    metrics_paths: dict[str, Path] = {label: path.parent / "metrics.json" for label, path in sources}
    observer_logs: dict[str, Path] = {}
    for item in args.metrics or []:
        if "=" not in item:
            parser.error(f"--metrics must be LABEL=PATH: {item}")
        label, raw_path = item.split("=", 1)
        if label not in metrics_paths:
            parser.error(f"metrics label has no corresponding candidate stream: {label}")
        metrics_paths[label] = Path(raw_path)

    for item in args.observer_log or []:
        if "=" not in item:
            parser.error(f"--observer-log must be LABEL=PATH: {item}")
        label, raw_path = item.split("=", 1)
        if label not in metrics_paths:
            parser.error(f"--observer-log label has no corresponding candidate stream: {label}")
        observer_logs[label] = Path(raw_path)

    if not (0 < args.timeout_s <= 2.0):
        parser.error("--timeout-s must be > 0 and <= 2 seconds")
    if not (0 < args.max_lateness_ms <= 3000.0):
        parser.error("--max-lateness-ms must be > 0 and <= 3000 ms")
    if not (0 < args.gas_cap <= 2_000_000):
        parser.error("--gas-cap must be > 0 and <= 2000000")
    if args.duration_s < 3600 and not args.synthetic:
        parser.error("--duration-s must cover at least 60 minutes (3600s); use --synthetic for short test runs")
    if not (0 < args.tail_drain_s <= 120):
        parser.error("--tail-drain-s must be > 0 and <= 120 seconds")

    complement_pool_set: set[str] = set()
    if args.complement_pools is not None and args.complement_pools.exists():
        try:
            comp_data = json.loads(args.complement_pools.read_text(encoding="utf-8"))
            if isinstance(comp_data, list):
                for item in comp_data:
                    if isinstance(item, str) and item.startswith("0x"):
                        complement_pool_set.add(item.lower())
                    elif isinstance(item, dict) and "pool_id" in item:
                        complement_pool_set.add(str(item["pool_id"]).lower())
            elif isinstance(comp_data, dict):
                for k in comp_data.keys():
                    if k.startswith("0x"):
                        complement_pool_set.add(k.lower())
        except Exception:
            pass

    args.output.parent.mkdir(parents=True, exist_ok=True)
    rpc = Rpc(rpc_url, args.timeout_s)
    rpc.stop_file = args.stop_file

    heads: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=4096)
    candidates: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=8192)
    stop = threading.Event()
    tail_stop = threading.Event()
    errors: queue.Queue[str] = queue.Queue()

    def read_heads() -> None:
        try:
            ws = websocket.create_connection(args.ws_url, timeout=args.timeout_s)
            ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))
            ack_raw = ws.recv()
            ack_size = len(ack_raw.encode("utf-8")) if isinstance(ack_raw, str) else len(ack_raw)
            if ack_size > MAX_RESPONSE_BYTES:
                raise RuntimeError("newHeads acknowledgement exceeds response size cap")
            subscription_id = parse_newheads_ack(json.loads(ack_raw))
            while not stop.is_set():
                try:
                    raw_message = ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                raw_bytes = raw_message.encode("utf-8") if isinstance(raw_message, str) else raw_message
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    errors.put("newHeads websocket message exceeds response size cap")
                    stop.set()
                    break
                message = json.loads(raw_message)
                try:
                    result = parse_newheads_notification(message, subscription_id)
                except ValueError as exc:
                    errors.put(str(exc))
                    stop.set()
                    break
                try:
                    heads.put_nowait(result)
                except queue.Full:
                    errors.put("newHeads queue full")
                    stop.set()
            ws.close()
        except Exception as exc:
            errors.put(f"newHeads subscription error: {type(exc).__name__}: {exc}")
            stop.set()

    threading.Thread(target=read_heads, name="t007-newheads", daemon=True).start()

    def tail_candidate(label: str, path: Path) -> None:
        try:
            while not tail_stop.is_set() and not path.is_file():
                time.sleep(0.1)
            if tail_stop.is_set():
                return
            with path.open("r", encoding="utf-8") as source:
                while not tail_stop.is_set():
                    line_start = source.tell()
                    line = source.readline()
                    if not line:
                        time.sleep(0.02)
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        source.seek(line_start)
                        time.sleep(0.02)
                        continue
                    candidates.put((label, row), timeout=args.timeout_s)
        except Exception as exc:
            errors.put(f"candidate tail error ({label}): {type(exc).__name__}: {exc}")
            stop.set()

    tail_threads = [
        threading.Thread(target=tail_candidate, args=(label, path), name=f"t007-tail-{label}", daemon=True)
        for label, path in sources
    ]
    for thread in tail_threads:
        thread.start()

    pending: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    candidate_inventory: dict[tuple[str, int], dict[str, Any]] = {}
    observer_rows_read = {label: 0 for label, _ in sources}
    lifecycle_counts = {
        label: {
            "candidate_seen": 0,
            "plan_built": 0,
            "plan_rejected": 0,
            "gate_result": 0,
            "other_records": 0,
        }
        for label, _ in sources
    }
    offset_accounting = {
        label: {
            "plan_built_candidates": 0,
            "plan_built_expected_offsets": 0,
            "plan_built_offset_rows": 0,
            "plan_rejected_candidates": 0,
            "plan_rejected_offset_rows": 0,
            "preplan_unknown_offset_rows": 0,
        }
        for label, _ in sources
    }
    current_head = 0
    head_hashes: dict[int, tuple[str, int]] = {}
    verified_owners: set[tuple[str, str, str]] = set()
    started = time.monotonic()
    stop_reason = ""
    records_written = 0
    incomplete_count = 0
    collector_error_count = 0
    fatal_status = 0

    def accept_candidate_event(label: str, row: dict[str, Any]) -> None:
        nonlocal incomplete_count, records_written
        observer_rows_read[label] += 1
        record = row.get("record")
        if record not in ("candidate_seen", "plan_built", "plan_rejected", "gate_result", "submit_mode_result"):
            lifecycle_counts[label]["other_records"] += 1
            return
        try:
            candidate_seq = int(row["candidate_seq"])
        except (KeyError, TypeError, ValueError):
            output.write(
                json.dumps(
                    {
                        "schema": "shadow_fillsim_result_v1",
                        "pipeline": label,
                        "outcome": "INCOMPLETE_CANDIDATE_SEQUENCE",
                        "record": record,
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )
            records_written += 1
            incomplete_count += 1
            return
        state = candidate_inventory.setdefault(
            (label, candidate_seq),
            {"records": [], "plan_built": None, "plan_rejected": None, "gate_result": None},
        )
        state["records"].append(row)
        if record == "candidate_seen":
            lifecycle_counts[label][record] += 1
            state["candidate_seen"] = row
        elif record == "plan_built":
            lifecycle_counts[label][record] += 1
            offset_accounting[label]["plan_built_candidates"] += 1
            offset_accounting[label]["plan_built_expected_offsets"] += 2
            state["plan_built"] = row
            try:
                quote_block = int(row["quote_block"])
            except (KeyError, TypeError, ValueError):
                state["plan_identity_error"] = True
                return
            seen_row = state.get("candidate_seen")
            if seen_row is not None and any(
                seen_row.get(field) is not None
                and row.get(field) is not None
                and seen_row.get(field) != row.get(field)
                for field in ("order_id", "quote_block", "head_block")
            ):
                state["identity_mismatch"] = True
                return
            for target in (quote_block + 1, quote_block + 2):
                pending.setdefault(target, []).append((label, row))
        elif record == "plan_rejected":
            lifecycle_counts[label][record] += 1
            offset_accounting[label]["plan_rejected_candidates"] += 1
            state["plan_rejected"] = row
            seen_row = state.get("candidate_seen")
            if seen_row is not None and any(
                seen_row.get(field) is not None
                and row.get(field) is not None
                and seen_row.get(field) != row.get(field)
                for field in ("order_id", "quote_block", "head_block")
            ):
                state["identity_mismatch"] = True
        elif record == "gate_result":
            lifecycle_counts[label][record] += 1
            state["gate_result"] = row
        else:
            lifecycle_counts[label]["other_records"] += 1

    with args.output.open("x", encoding="utf-8") as output:
        try:
            while not stop.is_set():
                if P4_WINDOW.exists():
                    stop_reason = "P4_WINDOW_PRESENT"
                    fatal_status = 2
                    stop.set()
                    break
                if args.stop_file is not None and args.stop_file.exists():
                    stop_reason = "parent_stop_file"
                    fatal_status = 2
                    stop.set()
                    break
                if args.duration_s > 0 and time.monotonic() - started >= args.duration_s:
                    stop_reason = "duration_reached"
                    stop.set()
                    break

                try:
                    label, row = candidates.get(timeout=0.02)
                    accept_candidate_event(label, row)
                    output.flush()
                    if sum(len(rows) for rows in pending.values()) > MAX_PENDING:
                        errors.put(f"pending target queue exceeds {MAX_PENDING}")
                        stop.set()
                        break
                except queue.Empty:
                    pass

                try:
                    head = heads.get_nowait()
                    head_number = int(head["number"], 16)
                    current_head = max(current_head, head_number)
                    if isinstance(head.get("hash"), str):
                        head_hashes[head_number] = (head["hash"], head["t018_received_monotonic_ns"])
                        if len(head_hashes) > MAX_HEAD_HASHES:
                            head_hashes.pop(next(iter(head_hashes)))
                except (queue.Empty, KeyError, TypeError, ValueError):
                    pass

                while not errors.empty():
                    output.write(
                        json.dumps({"schema": "shadow_fillsim_error_v1", "error": errors.get()}, separators=(",", ":"))
                        + "\n"
                    )
                    output.flush()
                    collector_error_count += 1
                    fatal_status = 2

                for target in sorted(t for t in pending if t <= current_head):
                    head_record = head_hashes.get(target)
                    if head_record is None:
                        block_result = rpc.call("eth_getBlockByNumber", [hex(target), False])
                        if not block_result["ok"] or not isinstance(block_result["result"], dict):
                            for label, row in pending.pop(target):
                                output.write(
                                    json.dumps(
                                        {
                                            "schema": "shadow_fillsim_result_v1",
                                            "pipeline": label,
                                            "candidate_seq": row.get("candidate_seq"),
                                            "order_id": row.get("order_id"),
                                            "quote_block": row.get("quote_block"),
                                            "target_block": target,
                                            "outcome": "UNKNOWN_BLOCK_LOOKUP",
                                            "block_lookup": block_result,
                                        },
                                        separators=(",", ":"),
                                        ensure_ascii=False,
                                    )
                                    + "\n"
                                )
                                records_written += 1
                                incomplete_count += 1
                                offset_accounting[label]["plan_built_offset_rows"] += 1
                            output.flush()
                            continue
                        block = block_result["result"]
                        block["head_received_monotonic_ns"] = None
                    else:
                        block_hash, head_received_ns = head_record
                        block = {
                            "number": hex(target),
                            "hash": block_hash,
                            "head_received_monotonic_ns": head_received_ns,
                        }

                    for label, row in pending.pop(target):
                        if stop.is_set():
                            stop_outcome = stop_reason or "COLLECTOR_STOPPED"
                            result = {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": row.get("candidate_seq"),
                                "order_id": row.get("order_id"),
                                "quote_block": row.get("quote_block"),
                                "target_block": target,
                                "outcome": "NO_RPC_COLLECTOR_STOP",
                                "stop_reason": stop_outcome,
                            }
                            output.write(json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n")
                            output.flush()
                            records_written += 1
                            incomplete_count += 1
                            offset_accounting[label]["plan_built_offset_rows"] += 1
                            continue

                        row["pipeline"] = label
                        state = candidate_inventory.get((label, int(row.get("candidate_seq", -1))), {})
                        if state.get("gate_result"):
                            row["gate_result"] = state["gate_result"]

                        result = simulate_one(
                            rpc=rpc,
                            row=row,
                            target_number=target,
                            block=block,
                            gas_cap=args.gas_cap,
                            max_lateness_ms=args.max_lateness_ms,
                            verified_owners=verified_owners,
                            complement_pools=complement_pool_set,
                            is_synthetic=args.synthetic,
                        )
                        result["pipeline"] = label
                        output.write(json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n")
                        output.flush()
                        records_written += 1
                        offset_accounting[label]["plan_built_offset_rows"] += 1

                        if result.get("outcome") in (
                            "LATE_STATE",
                            "UNKNOWN_BLOCK_LOOKUP",
                            "UNKNOWN_OWNER_IDENTITY",
                            "UNKNOWN_EXECUTOR_IDENTITY",
                            "OWNER_LOOKUP_ERROR",
                            "OWNER_MISMATCH",
                            "TRACE_TRANSPORT_ERROR",
                            "TRACE_RPC_ERROR",
                            "UNKNOWN_NO_EXECUTOR_EVENT",
                            "UNKNOWN_MULTIPLE_OR_SCHEMA",
                            "UNKNOWN_RPC_STATE_MISMATCH",
                            "RESPONSE_TOO_LARGE",
                            "GAS_LIMIT_OUT_OF_POLICY",
                            "INCOMPLETE_CANDIDATE_IDENTITY",
                            "INCOMPLETE_GAS_LIMIT",
                            "INCOMPLETE_BLOCK_HASH",
                        ):
                            incomplete_count += 1
                        if result.get("outcome") in (
                            "P4_WINDOW_PRESENT",
                            "RPC_PAUSE_PRESENT",
                            "PARENT_STOP_FILE_PRESENT",
                            "ROOT_DISK_USAGE_GT_85",
                        ):
                            stop_reason = result["outcome"]
                            stop.set()
                            fatal_status = 2
                    if stop.is_set():
                        break
        except KeyboardInterrupt:
            stop.set()
            stop_reason = "keyboard_interrupt"
            fatal_status = 2

        drain_deadline = time.monotonic() + args.tail_drain_s
        stable_since: float | None = None
        previous_sizes: dict[str, int | None] = {}
        while time.monotonic() < drain_deadline:
            try:
                label, row = candidates.get(timeout=0.05)
                accept_candidate_event(label, row)
            except queue.Empty:
                pass
            source_counts_match = True
            for label, _ in sources:
                summary, _ = read_observer_summary(metrics_paths[label], observer_logs.get(label))
                if summary is None or summary["records_written"] != observer_rows_read[label]:
                    source_counts_match = False
                if summary is not None and (summary["records_dropped"] != 0 or summary["incomplete"] is True):
                    source_counts_match = False
            sizes = {label: (path.stat().st_size if path.exists() else None) for label, path in sources}
            if source_counts_match and candidates.empty() and sizes == previous_sizes:
                if stable_since is None:
                    stable_since = time.monotonic()
                elif time.monotonic() - stable_since >= 0.5:
                    break
            else:
                stable_since = None
            previous_sizes = sizes

        tail_stop.set()
        for thread in tail_threads:
            thread.join(timeout=2.0)
        if any(thread.is_alive() for thread in tail_threads):
            errors.put("candidate tail thread did not stop before drain completion")
            collector_error_count += 1
            fatal_status = 2

        while True:
            try:
                label, row = candidates.get_nowait()
            except queue.Empty:
                break
            accept_candidate_event(label, row)
        output.flush()

        for (label, candidate_seq), state in candidate_inventory.items():
            if state.get("identity_mismatch"):
                identity_row = state.get("plan_built") or state.get("plan_rejected") or state.get("candidate_seen")
                try:
                    quote_block = int(identity_row["quote_block"])
                except (TypeError, KeyError, ValueError):
                    incomplete_count += 1
                    continue
                for offset in (1, 2):
                    output.write(
                        json.dumps(
                            {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": candidate_seq,
                                "quote_block": quote_block,
                                "target_block": quote_block + offset,
                                "outcome": "UNKNOWN_CANDIDATE_IDENTITY_MISMATCH",
                            },
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
                    records_written += 1
                    incomplete_count += 1
                    if state.get("plan_built") is not None:
                        offset_accounting[label]["plan_built_offset_rows"] += 1
                    elif state.get("plan_rejected") is not None:
                        offset_accounting[label]["plan_rejected_offset_rows"] += 1
                continue
            if state.get("plan_rejected") is not None:
                rejected = state["plan_rejected"]
                try:
                    quote_block = int(rejected["quote_block"])
                except (KeyError, TypeError, ValueError):
                    incomplete_count += 1
                    continue
                for offset in (1, 2):
                    output.write(
                        json.dumps(
                            {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": candidate_seq,
                                "order_id": rejected.get("order_id"),
                                "quote_block": quote_block,
                                "target_block": quote_block + offset,
                                "outcome": "NOT_SIMULATABLE_PLAN_REJECTED",
                                "plan_rejection": {"code": rejected.get("code"), "detail": rejected.get("detail")},
                            },
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    records_written += 1
                    offset_accounting[label]["plan_rejected_offset_rows"] += 1
                if state.get("plan_built") is not None:
                    incomplete_count += 1
            elif state.get("candidate_seen") is not None and state.get("plan_built") is None:
                seen_row = state["candidate_seen"]
                try:
                    quote_block = int(seen_row["quote_block"])
                except (KeyError, TypeError, ValueError):
                    incomplete_count += 1
                    continue
                for offset in (1, 2):
                    output.write(
                        json.dumps(
                            {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": candidate_seq,
                                "order_id": seen_row.get("order_id"),
                                "quote_block": quote_block,
                                "target_block": quote_block + offset,
                                "outcome": "UNKNOWN_PREPLAN_TERMINAL",
                                "lifecycle_records": [row.get("record") for row in state["records"]],
                            },
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    records_written += 1
                    incomplete_count += 1
                    offset_accounting[label]["preplan_unknown_offset_rows"] += 1
            elif state.get("plan_built") is not None and state.get("candidate_seen") is None:
                built = state["plan_built"]
                try:
                    quote_block = int(built["quote_block"])
                except (KeyError, TypeError, ValueError):
                    incomplete_count += 1
                    continue
                for offset in (1, 2):
                    output.write(
                        json.dumps(
                            {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": candidate_seq,
                                "order_id": built.get("order_id"),
                                "quote_block": quote_block,
                                "target_block": quote_block + offset,
                                "outcome": "UNKNOWN_MISSING_CANDIDATE_SEEN",
                            },
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    records_written += 1
                    incomplete_count += 1
                    offset_accounting[label]["plan_built_offset_rows"] += 1
            elif state.get("plan_identity_error"):
                seen_row = state.get("candidate_seen") or state["plan_built"]
                try:
                    quote_block = int(seen_row["quote_block"])
                except (KeyError, TypeError, ValueError):
                    incomplete_count += 1
                    continue
                for offset in (1, 2):
                    output.write(
                        json.dumps(
                            {
                                "schema": "shadow_fillsim_result_v1",
                                "pipeline": label,
                                "candidate_seq": candidate_seq,
                                "order_id": seen_row.get("order_id"),
                                "quote_block": quote_block,
                                "target_block": quote_block + offset,
                                "outcome": "UNKNOWN_PLAN_BUILT_IDENTITY",
                            },
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    records_written += 1
                    incomplete_count += 1
                    offset_accounting[label]["plan_built_offset_rows"] += 1

        metrics_reconciliation: dict[str, Any] = {}
        for label, metrics_path in metrics_paths.items():
            summary, summary_source = read_observer_summary(metrics_path, observer_logs.get(label))
            if summary is not None:
                written = summary["records_written"]
                dropped = summary["records_dropped"]
                matched = written == observer_rows_read[label]
                metrics_reconciliation[label] = {
                    "source": summary_source,
                    "path": str(metrics_path) if summary_source == "metrics_json" else str(observer_logs.get(label)),
                    "records_written": written,
                    "records_dropped": dropped,
                    "incomplete": summary["incomplete"],
                    "tail_rows_read": observer_rows_read[label],
                    "counts_match": matched,
                }
                if dropped != 0 or summary["incomplete"] is True or not matched:
                    incomplete_count += 1
            else:
                metrics_reconciliation[label] = {
                    "source": "unknown",
                    "metrics_path": str(metrics_path),
                    "observer_log": str(observer_logs.get(label)) if label in observer_logs else None,
                    "error": "final observer footer unavailable; counts are UNKNOWN",
                }
                incomplete_count += 1

        for label, counts in offset_accounting.items():
            if counts["plan_built_offset_rows"] != counts["plan_built_expected_offsets"]:
                incomplete_count += 1
            if counts["plan_rejected_offset_rows"] != counts["plan_rejected_candidates"] * 2:
                incomplete_count += 1

        while not errors.empty():
            output.write(
                json.dumps({"schema": "shadow_fillsim_error_v1", "error": errors.get()}, separators=(",", ":")) + "\n"
            )
            collector_error_count += 1
            fatal_status = 2

        for target, rows in sorted(pending.items()):
            for label, row in rows:
                output.write(
                    json.dumps(
                        {
                            "schema": "shadow_fillsim_result_v1",
                            "pipeline": label,
                            "candidate_seq": row.get("candidate_seq"),
                            "quote_block": row.get("quote_block"),
                            "target_block": target,
                            "outcome": "UNREACHED_TARGET_AT_STOP",
                            "stop_reason": stop_reason or "collector_stopped",
                        },
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                records_written += 1
                incomplete_count += 1
                offset_accounting[label]["plan_built_offset_rows"] += 1

        pending_target_count = sum(len(rows) for rows in pending.values())
        complete = (
            stop_reason == "duration_reached"
            and pending_target_count == 0
            and incomplete_count == 0
            and collector_error_count == 0
        )
        output.write(
            json.dumps(
                {
                    "schema": "shadow_fillsim_run_end_v1",
                    "stop_reason": stop_reason or "newheads_or_candidate_queue_failure",
                    "elapsed_s": round(time.monotonic() - started, 3),
                    "result_rows": records_written,
                    "pending_targets": pending_target_count,
                    "incomplete_rows": incomplete_count,
                    "collector_errors": collector_error_count,
                    "lifecycle_counts": lifecycle_counts,
                    "offset_accounting": offset_accounting,
                    "observer_metrics": metrics_reconciliation,
                    "complete": complete,
                },
                separators=(",", ":"),
            )
            + "\n"
        )
        output.flush()

    return 0 if complete else (fatal_status or 2)


if __name__ == "__main__":
    sys.exit(main())
