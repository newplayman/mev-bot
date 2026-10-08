#!/usr/bin/env python3
"""
T-007 采集器适配器 (Collector Adapter)。
负责从 debug_traceCall 返回结果与候选/块上下文中提取 root gasUsed、错误信息与费用参数。
严格遵循：
1. 提取 root call 的 gasUsed，绝不与子调用累加，绝不混淆为 cumulative gas；
2. 反事实模拟绝不命名为 receipt_gas / receiptgas（未广播上链无 receipt）；
3. 严格分表：Actual vs Synthetic；
4. 无法获取 gasPrice/baseFee 时显式为 None/UNKNOWN，禁止估算常数（如 9.3e-7 ETH）；
5. 18600 端口 allowlist 规范说明与无网络 local fixture 原则。
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Final

# 18600 节点研究端口规范：需要 debug 命名空间白名单，绝不能在生产 8547 裸调用
PORT_18600_REQUIRED_METHODS: Final[tuple[str, ...]] = (
    "debug_traceCall",
    "eth_call",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
)

ARB_SKIPPED: Final[str] = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
ARB_EXECUTED: Final[str] = "0x77c44e9768686e08b1a55ebdc539744155b3858c2791e846067b458b90e6685f"


def parse_non_negative_int(value: Any) -> int | None:
    """解析十六进制或十进制整数，拒绝负数、布尔值及非法格式。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, str):
            val_str = value.strip()
            if val_str.startswith("0x") or val_str.startswith("0X"):
                parsed = int(val_str, 16)
            else:
                parsed = int(val_str, 10)
        elif isinstance(value, int):
            parsed = value
        else:
            return None
        return parsed if parsed >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def extract_trace_root_gas(trace_result: Any) -> int | None:
    """
    仅提取 debug_traceCall (callTracer) 根调用的 gasUsed。
    严禁与子调用(calls)的 gasUsed 累加或混淆。
    """
    if not isinstance(trace_result, dict):
        return None
    # 仅从 root 字典获取 gasUsed，绝不递归遍历 calls
    raw_gas = trace_result.get("gasUsed")
    return parse_non_negative_int(raw_gas)


def walk_trace_logs(trace: Any):
    """递归遍历 trace 中的 logs。"""
    if not isinstance(trace, dict):
        return
    for log in trace.get("logs") or []:
        if isinstance(log, dict):
            yield log
    for child in trace.get("calls") or []:
        yield from walk_trace_logs(child)


def nested_errors(trace: Any, is_root: bool = True) -> list[str]:
    """递归提取嵌套调用中的错误。"""
    if not isinstance(trace, dict):
        return []
    found: list[str] = []
    if not is_root and trace.get("error"):
        found.append(str(trace["error"]))
    for child in trace.get("calls") or []:
        found.extend(nested_errors(child, False))
    return found


def extract_fee_context(
    candidate_row: dict[str, Any] | None = None,
    block_header: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    提取真实或模拟运行的费用参数。
    禁止使用 9.3e-7 ETH 等任何写死常数。若不可得，必须为 None / UNKNOWN。
    """
    fee_ctx: dict[str, Any] = {
        "base_fee_per_gas": None,
        "max_fee_per_gas": None,
        "max_priority_fee_per_gas": None,
        "effective_gas_price": None,
        "fee_source": "UNKNOWN",
        "has_exact_gas_price": False,
    }

    if isinstance(block_header, dict):
        base_fee = parse_non_negative_int(block_header.get("baseFeePerGas"))
        if base_fee is not None:
            fee_ctx["base_fee_per_gas"] = base_fee

    if isinstance(candidate_row, dict):
        # 尝试从候选行获取
        max_fee = parse_non_negative_int(candidate_row.get("max_fee_per_gas"))
        max_priority = parse_non_negative_int(candidate_row.get("max_priority_fee_per_gas"))
        if max_fee is not None:
            fee_ctx["max_fee_per_gas"] = max_fee
        if max_priority is not None:
            fee_ctx["max_priority_fee_per_gas"] = max_priority

    base_fee = fee_ctx["base_fee_per_gas"]
    max_fee = fee_ctx["max_fee_per_gas"]
    max_priority = fee_ctx["max_priority_fee_per_gas"]

    if base_fee is not None and max_fee is not None:
        if max_priority is not None:
            effective_price = min(max_fee, base_fee + max_priority)
        else:
            effective_price = base_fee
        fee_ctx["effective_gas_price"] = effective_price
        fee_ctx["fee_source"] = "calculated_from_block_and_candidate"
        fee_ctx["has_exact_gas_price"] = True
    elif base_fee is not None:
        # 仅有 base_fee，无 max_fee 时下界为 base_fee，但无法确认实际 tip
        fee_ctx["effective_gas_price"] = base_fee
        fee_ctx["fee_source"] = "base_fee_only_lower_bound"
        fee_ctx["has_exact_gas_price"] = False
    elif max_fee is not None:
        # 仅有 max_fee
        fee_ctx["effective_gas_price"] = max_fee
        fee_ctx["fee_source"] = "max_fee_upper_bound"
        fee_ctx["has_exact_gas_price"] = False

    return fee_ctx


def adapt_fillsim_trace(
    trace_rpc_response: dict[str, Any],
    executor_address: str,
    candidate_row: dict[str, Any] | None = None,
    block_header: dict[str, Any] | None = None,
    is_synthetic: bool = False,
) -> dict[str, Any]:
    """
    采集适配器核心函数：
    从 debug_traceCall RPC 原始响应或提取结果中，抽取出标准化的执行与费用指标。
    """
    executor = executor_address.lower()
    ok = bool(trace_rpc_response.get("ok", False))
    raw_result = trace_rpc_response.get("result") if ok else None

    # 1. 区分数据来源表：Actual vs Synthetic
    table_partition = "synthetic" if is_synthetic else "actual_recorded"

    # 2. 严格提取 root gasUsed，拒绝命名为 receipt_gas
    root_gas_used: int | None = None
    if isinstance(raw_result, dict):
        root_gas_used = extract_trace_root_gas(raw_result)

    # 3. 错误提取
    trace_err = trace_rpc_response.get("error")
    revert_reason = None
    call_errors: list[str] = []
    events: list[dict[str, Any]] = []

    if isinstance(raw_result, dict):
        if raw_result.get("error"):
            trace_err = raw_result.get("error")
        revert_reason = raw_result.get("revertReason")
        call_errors = nested_errors(raw_result, is_root=True)

        # 遍历 logs
        for log in walk_trace_logs(raw_result):
            if str(log.get("address", "")).lower() != executor:
                continue
            topics = log.get("topics") or []
            topic0 = str(topics[0]).lower() if topics else ""
            data = str(log.get("data", "0x"))
            clean_data = data.removeprefix("0x")
            try:
                if topic0 == ARB_SKIPPED and len(topics) == 1:
                    if len(clean_data) != 128:
                        raise ValueError("ArbSkipped data length mismatch")
                    guard_idx = int(clean_data[:64], 16)
                    observed = str(int(clean_data[64:128], 16))
                    events.append({"kind": "ArbSkipped", "guard_index": guard_idx, "observed": observed, "raw": log})
                elif topic0 == ARB_EXECUTED and len(topics) == 3:
                    if len(clean_data) != 256:
                        raise ValueError("ArbExecuted data length mismatch")
                    token_quote = "0x" + str(topics[1])[-40:].lower()
                    token_base = "0x" + str(topics[2])[-40:].lower()
                    direction = int(clean_data[:64], 16)
                    amount_in = str(int(clean_data[64:128], 16))
                    min_profit = str(int(clean_data[128:192], 16))
                    realized_profit = str(int(clean_data[192:256], 16))
                    events.append({
                        "kind": "ArbExecuted",
                        "token_quote": token_quote,
                        "token_base": token_base,
                        "direction": direction,
                        "amount_in": amount_in,
                        "min_profit": min_profit,
                        "realized_profit_quote_raw": realized_profit,
                        "raw": log,
                    })
            except (ValueError, TypeError, OverflowError) as exc:
                events.append({"kind": "UNKNOWN_SCHEMA", "error": str(exc), "raw": log})

    # 结果状态判断
    if len(events) == 1 and events[0]["kind"] in ("ArbExecuted", "ArbSkipped"):
        outcome = events[0]["kind"]
    elif events:
        outcome = "UNKNOWN_MULTIPLE_OR_SCHEMA"
    elif not ok:
        outcome = "TRACE_RPC_ERROR"
    else:
        outcome = "UNKNOWN_NESTED_CALL_REVERT" if call_errors else "UNKNOWN_NO_EXECUTOR_EVENT"

    # 4. 费用上下文
    fee_ctx = extract_fee_context(candidate_row, block_header)

    # 5. 构建适配后记录
    adapter_record = {
        "table_partition": table_partition,
        "is_synthetic": is_synthetic,
        "trace_ok": ok,
        "outcome": outcome,
        # 绝不使用 receipt_gas 名称，未真实广播不能叫 receiptgas
        "trace_root_gas_used": root_gas_used,
        "has_root_gas_used": root_gas_used is not None,
        "trace_error": str(trace_err) if trace_err is not None else None,
        "trace_revert_reason": str(revert_reason) if revert_reason is not None else None,
        "nested_call_errors": call_errors,
        "events": events,
        "fee_context": fee_ctx,
    }

    return adapter_record
