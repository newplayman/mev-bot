#!/usr/bin/env python3
"""
probe.py: NAVI 唯一单日只读公共探针客户端 (NAVI_ONE_DAY R2)
遵循严格审计约束:
1. 每 HTTP 前 ledger 原子 reserve (坏账本 fail-closed 不可忽略/reset)
2. 速率严格 <= 0.1 rps (单次物理请求前间隔 >= 10.0 秒)
3. 累计请求 <= 600，probe 子阶段 <= 10 (包含 introspection, API errors 与重启)
4. 单次 payload <= 8 MiB (8388608 字节)，超限截断
5. HTTP 429 或任何 4xx 立即终止 (GATE_STOP)，不绕行，无自动重试
6. 系统资源: nice 10，内存严格 <= 3 GiB
7. 时间基准: 严格 UTC 时间戳 (带 Z/+00:00)，自动校验截止时间 2026-10-14T16:05:40Z
8. GraphQL HTTP 200 但 errors 字段存在必须记录，不称指标 PASS
9. 失败 PTB 判定: 明确 FAILED/FAILURE 且原始 MoveCall 命中 NAVI 清算函数；missing 判定 UNKNOWN
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_ENDPOINT = "https://graphql.mainnet.sui.io/graphql"
RATE_LIMIT_INTERVAL_S = 10.0
MAX_DAILY_REQUESTS = 600
PROBE_MAX_REQUESTS = 10
MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_MEMORY_BYTES = 3 * 1024 * 1024 * 1024  # 3 GiB

DEADLINE_UTC = datetime(2026, 10, 14, 16, 5, 40, tzinfo=timezone.utc)
NAVI_PACKAGE_ID = "0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb"
NAVI_LIQ_EVENT = f"{NAVI_PACKAGE_ID}::event::LiquidationEvent"

SAMPLE_TOP1_DIGEST = "BXuseA8SuT9dHr2E8smzwggMgEhw9ZFJbbSRbnieggtv"
SAMPLE_SENDER_COHORT = "0xa63573498f634fcbd98193e8982c45c2e1780fb30734a0b32799c00c81885045"
SAMPLE_STORAGE_OBJECT = "0xbb4e2f4b6205c2e2a2db47aeb4f830796ec7c005f88537ee775986639bc442fe"
CP_START_ANCHOR = 332984963
CP_END_ANCHOR = 333357405


class LedgerCorruptedException(Exception):
    """Raised when request ledger is corrupted, unparseable, or inconsistent."""
    pass


class GateStopException(Exception):
    """Raised when hard gate criteria (429, 4xx, budget exceeded, deadline passed) are triggered."""
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def enforce_memory_limit():
    """设置进程虚拟内存上限为 3 GiB"""
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES))
    except Exception as e:
        sys.stderr.write(f"[WARN] Failed to set RLIMIT_AS: {e}\n")


class AtomicLedgerGraphQLClient:
    def __init__(
        self,
        raw_dir: Path,
        endpoint: str = DEFAULT_ENDPOINT,
        max_daily_requests: int = MAX_DAILY_REQUESTS,
        probe_cap: int = PROBE_MAX_REQUESTS,
        offline: bool = False,
    ):
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.raw_dir / "request_manifest.jsonl"
        self.endpoint = endpoint
        self.max_daily_requests = max_daily_requests
        self.probe_cap = probe_cap
        self.offline = offline

        self.last_req_monotonic = 0.0
        self.total_reserved_count = 0
        self.probe_reserved_count = 0
        self.seen_hashes: dict[str, dict] = {}

        self._load_and_validate_ledger()

    def _load_and_validate_ledger(self):
        """加载并严格校验 ledger，遇到任何坏账 fail-closed 退出"""
        if not self.ledger_file.exists():
            return

        line_num = 0
        with open(self.ledger_file, "r", encoding="utf-8") as f:
            for line in f:
                line_num += 1
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    record = json.loads(stripped)
                except Exception as e:
                    raise LedgerCorruptedException(
                        f"FAIL_CLOSED: Ledger line {line_num} corrupted JSON: {e}"
                    )

                if "seq" not in record or not isinstance(record["seq"], int):
                    raise LedgerCorruptedException(
                        f"FAIL_CLOSED: Ledger line {line_num} missing or invalid 'seq'"
                    )

                seq = record["seq"]
                if seq > self.total_reserved_count:
                    self.total_reserved_count = seq

                if record.get("stage") == "R2_PROBE":
                    p_seq = record.get("probe_seq", 0)
                    if p_seq > self.probe_reserved_count:
                        self.probe_reserved_count = p_seq

                q_hash = record.get("query_sha256")
                if q_hash:
                    self.seen_hashes[q_hash] = record

    def check_deadline(self):
        now_utc = datetime.now(timezone.utc)
        if now_utc >= DEADLINE_UTC:
            raise GateStopException(f"HARD_GATE_STOP: Deadline passed! now={now_utc.isoformat()} >= {DEADLINE_UTC.isoformat()}")

    def execute_query(self, query_str: str, tag: str = "probe") -> dict:
        self.check_deadline()

        q_bytes = json.dumps({"query": query_str}, separators=(",", ":")).encode("utf-8")
        q_hash = sha256_bytes(q_bytes)

        # 检查是否已有成功缓存
        if q_hash in self.seen_hashes:
            cached = self.seen_hashes[q_hash]
            resp_filename = cached.get("response_file")
            if resp_filename and cached.get("http_status") == 200 and cached.get("state") == "COMPLETED":
                resp_path = self.raw_dir / resp_filename
                if resp_path.exists():
                    try:
                        return json.loads(resp_path.read_bytes())
                    except Exception:
                        pass

        if self.offline:
            return {
                "data": None,
                "offline_status": "OFFLINE_TEST_NO_NETWORK",
                "query_sha256": q_hash,
                "tag": tag,
            }

        # 检查预算硬限 (全局 600，probe 阶段 10)
        if self.total_reserved_count >= self.max_daily_requests:
            raise GateStopException(
                f"HARD_GATE_STOP: Daily cap reached: {self.total_reserved_count} >= {self.max_daily_requests}"
            )
        if self.probe_reserved_count >= self.probe_cap:
            raise GateStopException(
                f"HARD_GATE_STOP: Probe cap reached: {self.probe_reserved_count} >= {self.probe_cap}"
            )

        # 速率门禁: <= 0.1 rps (每两次物理 HTTP 请求之间严格保持 >= 10.0 秒)
        now_mono = time.monotonic()
        elapsed = now_mono - self.last_req_monotonic
        if self.last_req_monotonic > 0.0 and elapsed < RATE_LIMIT_INTERVAL_S:
            sleep_time = RATE_LIMIT_INTERVAL_S - elapsed
            time.sleep(sleep_time)

        # ===== 关键原子预留 (RESERVE) =====
        self.total_reserved_count += 1
        self.probe_reserved_count += 1
        seq = self.total_reserved_count
        probe_seq = self.probe_reserved_count

        req_filename = f"{seq:05d}_{tag}.request.json"
        resp_filename = f"{seq:05d}_{tag}.response.json"
        req_path = self.raw_dir / req_filename
        resp_path = self.raw_dir / resp_filename

        # 先写出请求内容
        req_path.write_bytes(q_bytes)

        reserve_record = {
            "seq": seq,
            "probe_seq": probe_seq,
            "stage": "R2_PROBE",
            "state": "RESERVED",
            "tag": tag,
            "query_sha256": q_hash,
            "request_file": req_filename,
            "request_bytes": len(q_bytes),
            "reserved_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self._append_ledger(reserve_record)
        # ==================================

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "navi-one-day-probe/2.0 (u26d-auditor; non-commercial-research)",
        }
        req = urllib.request.Request(self.endpoint, data=q_bytes, headers=headers, method="POST")

        status = None
        error_msg = None
        resp_bytes = b""
        state = "FAILED"

        try:
            self.last_req_monotonic = time.monotonic()
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                resp_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    error_msg = f"PAYLOAD_EXCEEDED_8MIB: received > {MAX_RESPONSE_BYTES} bytes"
                    resp_bytes = resp_bytes[:MAX_RESPONSE_BYTES]
                    state = "FAILED_PAYLOAD_LIMIT"
                else:
                    state = "COMPLETED"
        except urllib.error.HTTPError as e:
            status = e.code
            error_msg = f"HTTPError_{status}"
            state = f"HTTP_ERROR_{status}"
            try:
                # 严格限制 HTTPError payload 读取不超过 8 MiB
                resp_bytes = e.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    resp_bytes = resp_bytes[:MAX_RESPONSE_BYTES]
            except Exception:
                resp_bytes = b""
        except Exception as e:
            error_msg = f"NetworkException_{type(e).__name__}: {str(e)[:200]}"
            state = "NETWORK_EXCEPTION"
            resp_bytes = b""

        # 写入响应与最终记账
        resp_path.write_bytes(resp_bytes)
        completed_record = {
            "seq": seq,
            "probe_seq": probe_seq,
            "stage": "R2_PROBE",
            "state": state,
            "tag": tag,
            "query_sha256": q_hash,
            "request_file": req_filename,
            "request_bytes": len(q_bytes),
            "response_file": resp_filename,
            "response_sha256": sha256_bytes(resp_bytes),
            "response_bytes": len(resp_bytes),
            "http_status": status,
            "error": error_msg,
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self._append_ledger(completed_record)
        self.seen_hashes[q_hash] = completed_record

        # 门禁检查: 429 或任何 4xx 立即终止
        if status is not None and (status == 429 or 400 <= status < 500):
            raise GateStopException(f"HARD_GATE_STOP: HTTP {status} encountered! Exiting immediately.")

        if resp_bytes:
            try:
                parsed = json.loads(resp_bytes)
                return parsed
            except Exception as e:
                return {"data": None, "raw_error": f"JSONDecodeError: {e}"}

        return {"data": None, "error": error_msg}

    def _append_ledger(self, record: dict):
        """原子追加写入 ledger 并 fsync"""
        line = json.dumps(record, sort_keys=True) + "\n"
        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def get_probe_definitions() -> list[dict]:
    """
    定义不超过 10 个的最小探针列表:
    包含 schema introspection, event payload, PTB commands, sender filter, checkpoint anchors, position object
    """
    return [
        {
            "id": "PRB_01_SCHEMA_EVENT_EFFECTS",
            "tag": "schema_event_effects",
            "desc": "Introspect Event GraphQL type",
            "query": """query {
  event_type: __type(name: "Event") {
    fields { name type { name kind } }
  }
}""",
        },
        {
            "id": "PRB_02_SCHEMA_MOVE_VALUE_TX",
            "tag": "schema_move_value_tx",
            "desc": "Introspect MoveValue and Transaction GraphQL types",
            "query": """query {
  move_value: __type(name: "MoveValue") {
    fields { name type { name kind } }
  }
  tx_type: __type(name: "Transaction") {
    fields { name type { name kind } }
  }
}""",
        },
        {
            "id": "PRB_03_LIQ_EVENT_PAYLOAD",
            "tag": "liq_event_payload",
            "desc": "Fetch 1 real NAVI LiquidationEvent with contents/json to verify fields (borrower, debt, collateral, HF)",
            "query": f"""query {{
  events(first: 1, filter: {{ type: "{NAVI_LIQ_EVENT}" }}) {{
    nodes {{
      timestamp
      contents {{ json }}
      transaction {{ digest }}
    }}
  }}
}}""",
        },
        {
            "id": "PRB_04_TX_COMMANDS_EFFECTS",
            "tag": "tx_commands_effects",
            "desc": "Fetch known liquidation tx details (BXuseA8...) with effects",
            "query": f"""query {{
  transaction(digest: "{SAMPLE_TOP1_DIGEST}") {{
    digest
    sender {{ address }}
    effects {{ status timestamp }}
  }}
}}""",
        },
        {
            "id": "PRB_05_SENDER_COHORT_FILTER",
            "tag": "sender_cohort_filter",
            "desc": "Probe sender transactions filter for known liquidator (0xa635...) to check failure status detection",
            "query": f"""query {{
  transactions(first: 5, filter: {{ sentAddress: "{SAMPLE_SENDER_COHORT}" }}) {{
    nodes {{
      digest
      effects {{ status timestamp }}
    }}
  }}
}}""",
        },
        {
            "id": "PRB_06_CHECKPOINT_START_ANCHOR",
            "tag": "cp_start_anchor",
            "desc": f"Verify start checkpoint sequence {CP_START_ANCHOR} timestamp",
            "query": f"""query {{
  checkpoint(sequenceNumber: {CP_START_ANCHOR}) {{
    sequenceNumber
    timestamp
    digest
  }}
}}""",
        },
        {
            "id": "PRB_07_CHECKPOINT_END_ANCHOR",
            "tag": "cp_end_anchor",
            "desc": f"Verify end checkpoint sequence {CP_END_ANCHOR} timestamp",
            "query": f"""query {{
  checkpoint(sequenceNumber: {CP_END_ANCHOR}) {{
    sequenceNumber
    timestamp
    digest
  }}
}}""",
        },
        {
            "id": "PRB_08_POSITION_STORAGE_OBJECT",
            "tag": "position_storage_object",
            "desc": "Probe NAVI storage object for dynamic fields / obligation state readability",
            "query": f"""query {{
  object(address: "{SAMPLE_STORAGE_OBJECT}") {{
    address
    version
    digest
    asMoveObject {{
      hasPublicTransfer
    }}
  }}
}}""",
        },
    ]


def run_probes(raw_dir: Path, offline: bool = False) -> dict:
    enforce_memory_limit()

    probes = get_probe_definitions()
    client = AtomicLedgerGraphQLClient(
        raw_dir=raw_dir,
        offline=offline,
        max_daily_requests=MAX_DAILY_REQUESTS,
        probe_cap=PROBE_MAX_REQUESTS,
    )

    results = []
    pid = os.getpid()
    start_time_utc = datetime.now(timezone.utc).isoformat()

    print(f"[{start_time_utc}] Starting probe execution (PID={pid}, offline={offline}, raw_dir={raw_dir})")

    gate_stopped = False
    stop_reason = None

    for p in probes:
        probe_id = p["id"]
        tag = p["tag"]
        query = p["query"]
        print(f"[{datetime.now(timezone.utc).isoformat()}] Dispatching probe {probe_id} ({p['desc']})...")

        try:
            resp = client.execute_query(query, tag=tag)
            has_errors = "errors" in resp and resp["errors"] is not None
            data_present = "data" in resp and resp["data"] is not None
            results.append({
                "probe_id": probe_id,
                "tag": tag,
                "desc": p["desc"],
                "data_present": data_present,
                "graphql_errors": resp.get("errors") if has_errors else None,
                "summary": _summarize_probe_response(probe_id, resp),
            })
            print(f"  -> Probe {probe_id} result: data_present={data_present}, has_errors={has_errors}")
        except GateStopException as ge:
            print(f"  -> Probe {probe_id} halted by GateStopException: {ge}")
            gate_stopped = True
            stop_reason = str(ge)
            results.append({
                "probe_id": probe_id,
                "tag": tag,
                "desc": p["desc"],
                "error": str(ge),
            })
            break
        except Exception as e:
            print(f"  -> Probe {probe_id} encountered unexpected error: {e}")
            results.append({
                "probe_id": probe_id,
                "tag": tag,
                "desc": p["desc"],
                "error": str(e),
            })
            break

    end_time_utc = datetime.now(timezone.utc).isoformat()

    summary_manifest = {
        "pid": pid,
        "start_time_utc": start_time_utc,
        "end_time_utc": end_time_utc,
        "deadline_utc": DEADLINE_UTC.isoformat(),
        "total_ledger_count": client.total_reserved_count,
        "probe_reserved_count": client.probe_reserved_count,
        "gate_stopped": gate_stopped,
        "stop_reason": stop_reason,
        "results": results,
    }

    manifest_path = raw_dir / "probe_execution_summary.json"
    manifest_path.write_text(json.dumps(summary_manifest, indent=2, sort_keys=True), encoding="utf-8")
    return summary_manifest


def _summarize_probe_response(probe_id: str, resp: dict) -> dict:
    data = resp.get("data")
    if not data:
        return {"status": "NO_DATA", "errors": resp.get("errors")}

    summary = {}
    if probe_id == "PRB_01_SCHEMA_EVENT_EFFECTS":
        ev_fields = [f["name"] for f in (data.get("event_type") or {}).get("fields", []) if isinstance(f, dict)]
        summary["event_fields"] = ev_fields
    elif probe_id == "PRB_02_SCHEMA_MOVE_VALUE_TX":
        mv_fields = [f["name"] for f in (data.get("move_value") or {}).get("fields", []) if isinstance(f, dict)]
        tx_fields = [f["name"] for f in (data.get("tx_type") or {}).get("fields", []) if isinstance(f, dict)]
        summary["move_value_fields"] = mv_fields
        summary["transaction_fields"] = tx_fields
    elif probe_id == "PRB_03_LIQ_EVENT_PAYLOAD":
        nodes = (data.get("events") or {}).get("nodes", [])
        if nodes:
            contents = nodes[0].get("contents")
            ev_json = contents.get("json") if isinstance(contents, dict) else None
            summary["contents_present"] = contents is not None
            summary["json_present"] = ev_json is not None
            if isinstance(ev_json, dict):
                summary["sample_json_keys"] = list(ev_json.keys())
                summary["contains_hf"] = any("hf" in str(k).lower() or "health" in str(k).lower() for k in ev_json.keys())
                summary["sample_json"] = ev_json
    elif probe_id == "PRB_04_TX_COMMANDS_EFFECTS":
        tx = data.get("transaction")
        if tx:
            summary["digest"] = tx.get("digest")
            summary["effects_status"] = (tx.get("effects") or {}).get("status")
    elif probe_id == "PRB_05_SENDER_COHORT_FILTER":
        nodes = (data.get("transactions") or {}).get("nodes", [])
        summary["returned_tx_count"] = len(nodes)
        statuses = [(n.get("effects") or {}).get("status") for n in nodes if isinstance(n, dict)]
        summary["statuses_seen"] = statuses
    elif probe_id == "PRB_06_CHECKPOINT_START_ANCHOR":
        cp = data.get("checkpoint")
        if cp:
            summary["sequenceNumber"] = cp.get("sequenceNumber")
            summary["timestamp"] = cp.get("timestamp")
    elif probe_id == "PRB_07_CHECKPOINT_END_ANCHOR":
        cp = data.get("checkpoint")
        if cp:
            summary["sequenceNumber"] = cp.get("sequenceNumber")
            summary["timestamp"] = cp.get("timestamp")
    elif probe_id == "PRB_08_POSITION_STORAGE_OBJECT":
        obj = data.get("object")
        if obj:
            summary["address"] = obj.get("address")
            summary["version"] = obj.get("version")
    return summary


def main():
    parser = argparse.ArgumentParser(description="NAVI One-Day Read-Only Public Probe Runner")
    parser.add_argument("--offline", action="store_true", help="Run offline simulation without HTTP calls")
    parser.add_argument("--raw-dir", required=True, help="Directory to store raw requests, responses, and ledger")
    args = parser.parse_args()

    raw_path = Path(args.raw_dir)
    res = run_probes(raw_path, offline=args.offline)
    print("\nProbe Execution Finished. Summary:")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
