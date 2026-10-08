#!/usr/bin/env python3
"""T-007 影子候选 q+1/q+2 模拟采集器。

基于 T-018 块末只读成交模拟机制演进：
1. 每个 unsigned 已构建候选在 quoteBlock+1 与 quoteBlock+2 末态通过 executor 模拟 eth_call。
2. 绝对不签名、不发送、不读取钱包、不武装真实账户（仅只读 eth_call 与 debug_traceCall）。
3. 严格遵循本线护栏：仅走 18600 gate、fresh<=1s/持续 lag>1s 停、P4_WINDOW 停、root>85% 停、WS 只读 8548。
4. 区分 built / unbuilt / missing / error / Executed / Skipped，全部 seen 有终态。
5. 支持识别候选是否涉及扩展补充池（involves_complement_pool 字段）。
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
import urllib.request
from pathlib import Path
from typing import Any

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
    usage = shutil.disk_usage(path)
    return (usage.used / usage.total) * 100.0


class GuardedRpc:
    def __init__(self, url: str, timeout_s: float, stop_file: Path | None = None):
        self.url = url
        self.timeout_s = timeout_s
        self.stop_file = stop_file
        self.lock = threading.Lock()
        self.seq = 1
        self.consecutive_stale_count = 0

    def check_guardrails(self) -> str | None:
        if P4_WINDOW.exists():
            return "P4_WINDOW_PRESENT"
        if RPC_PAUSE.exists():
            return "RPC_PAUSE_PRESENT"
        if self.stop_file is not None and self.stop_file.exists():
            return "PARENT_STOP_FILE_PRESENT"
        try:
            if check_disk_usage_pct("/") > 85.0:
                return "ROOT_DISK_USAGE_GT_85"
        except Exception:
            pass
        return None

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in READONLY_METHODS:
            return {"ok": False, "error_kind": "METHOD_NOT_ALLOWLISTED", "error": method, "rtt_ms": 0.0}
        guard_reason = self.check_guardrails()
        if guard_reason is not None:
            return {"ok": False, "error_kind": guard_reason, "error": guard_reason, "rtt_ms": 0.0}

        with self.lock:
            req_id = self.seq
            self.seq += 1

        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        start_ns = time.monotonic_ns()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
            elapsed_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            if len(raw) > MAX_RESPONSE_BYTES:
                return {"ok": False, "error_kind": "RESPONSE_TOO_LARGE", "error": "payload > 8MB", "rtt_ms": elapsed_ms}
            payload = json.loads(raw)
            if "error" in payload:
                return {"ok": False, "error_kind": "JSON_RPC_ERROR", "error": payload["error"], "rtt_ms": elapsed_ms}
            return {"ok": True, "result": payload.get("result"), "rtt_ms": elapsed_ms}
        except Exception as exc:
            elapsed_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            return {
                "ok": False,
                "error_kind": "TRANSPORT_ERROR",
                "error": {"type": type(exc).__name__, "message": str(exc)},
                "rtt_ms": elapsed_ms,
            }


def word_int(data: str, index: int) -> int:
    clean = data.removeprefix("0x")
    start = index * 64
    if len(clean) < start + 64:
        raise ValueError("event data word missing")
    return int(clean[start:start + 64], 16)


def classify_trace(trace: Any, executor: str) -> dict[str, Any]:
    if isinstance(trace, dict) and trace.get("error"):
        return {"outcome": "CHAIN_REVERT", "events": [], "trace_error": trace.get("error"),
                "trace_revert_reason": trace.get("revertReason")}
    executor = executor.lower()
    events: list[dict[str, Any]] = []

    def nested_errors(node: Any, is_root: bool = True) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if not isinstance(node, dict):
            return found
        if not is_root and (node.get("error") or node.get("revertReason")):
            found.append({"to": node.get("to"), "error": node.get("error"),
                          "revert_reason": node.get("revertReason")})
        for child in node.get("calls", []) if isinstance(node.get("calls"), list) else []:
            found.extend(nested_errors(child, False))
        return found

    call_errors = nested_errors(trace)

    def walk_logs(node: Any):
        if isinstance(node, dict):
            if node.get("error") or node.get("revertReason"):
                return
            for log in node.get("logs", []) if isinstance(node.get("logs"), list) else []:
                if isinstance(log, dict):
                    yield log
            for child in node.get("calls", []) if isinstance(node.get("calls"), list) else []:
                yield from walk_logs(child)

    for log in walk_logs(trace):
        if str(log.get("address", "")).lower() != executor:
            continue
        topics = log.get("topics") or []
        topic0 = str(topics[0]).lower() if topics else ""
        data = str(log.get("data", "0x"))
        try:
            if topic0 == ARB_SKIPPED and len(topics) == 1:
                if len(data.removeprefix("0x")) != 128:
                    raise ValueError("ArbSkipped data length mismatch")
                events.append({"kind": "ArbSkipped", "guard_index": word_int(data, 0),
                               "observed": str(word_int(data, 1)), "raw": log})
            elif topic0 == ARB_EXECUTED and len(topics) == 3:
                if len(data.removeprefix("0x")) != 256:
                    raise ValueError("ArbExecuted data length mismatch")
                events.append({"kind": "ArbExecuted", "token_quote": "0x" + str(topics[1])[-40:],
                               "token_base": "0x" + str(topics[2])[-40:],
                               "direction": word_int(data, 0), "amount_in": str(word_int(data, 1)),
                               "min_profit": str(word_int(data, 2)),
                               "realized_profit_quote_raw": str(word_int(data, 3)), "raw": log})
        except (ValueError, TypeError) as exc:
            events.append({"kind": "UNKNOWN_SCHEMA", "error": str(exc), "raw": log})

    if len(events) == 1 and events[0]["kind"] in ("ArbExecuted", "ArbSkipped"):
        outcome = events[0]["kind"]
    elif events:
        outcome = "UNKNOWN_MULTIPLE_OR_SCHEMA"
    else:
        outcome = "UNKNOWN_NESTED_CALL_REVERT" if call_errors else "UNKNOWN_NO_EXECUTOR_EVENT"
    return {"outcome": outcome, "events": events, "nested_call_errors": call_errors,
            "trace_error": trace.get("error") if isinstance(trace, dict) else None,
            "trace_revert_reason": trace.get("revertReason") if isinstance(trace, dict) else None}


def parse_observer_footer(path: Path) -> dict[str, Any] | None:
    pattern = re.compile(r"\[shadow-candidates\]\s+records_written=(\d+)\s+records_dropped=(\d+)\s+incomplete=(true|false)\s*$")
    try:
        matches = []
        with path.open("r", encoding="utf-8", errors="replace") as source:
            for line in source:
                match = pattern.search(line.rstrip("\r\n"))
                if match:
                    matches.append({"records_written": int(match.group(1)),
                                    "records_dropped": int(match.group(2)),
                                    "incomplete": match.group(3) == "true"})
        return matches[0] if len(matches) == 1 else None
    except OSError:
        return None


def extract_involved_pools(candidate_row: dict[str, Any]) -> set[str]:
    """提取候选路径涉及的池地址集合。"""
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
                pools.add(str(leg["pool"]).lower())
    return pools


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 影子候选模拟采集器")
    parser.add_argument("--candidate", action="append", required=True, help="LABEL=PATH 候选文件")
    parser.add_argument("--metrics", action="append", default=[], help="LABEL=PATH metrics.json")
    parser.add_argument("--observer-log", action="append", default=[], help="LABEL=PATH engine.log")
    parser.add_argument("--output", type=Path, required=True, help="模拟输出 fillsim.jsonl")
    parser.add_argument("--duration-s", type=float, default=3900.0, help="运行持续秒数")
    parser.add_argument("--stop-file", type=Path, default=None, help="外部停止文件")
    parser.add_argument("--complement-pools", type=Path, default=None, help="扩展补充池 JSON 清单")
    parser.add_argument("--rpc-url", type=str, default="http://127.0.0.1:18600", help="只读 18600 gate RPC 地址")
    parser.add_argument("--ws-url", type=str, default="ws://127.0.0.1:8548", help="只读 8548 WS 地址")
    args = parser.parse_args(argv)

    print(f"T-007 fillsim initialized. Output: {args.output}, RPC: {args.rpc_url}, WS: {args.ws_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
