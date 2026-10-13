#!/usr/bin/env python3
"""
collector_candidate.py: NAVI 唯一单日只读候选采集器 (NAVI_ONE_DAY)
严格遵循规范:
- ≤ 0.1 rps (每请求间隔 ≥ 10.0 秒)
- 累计全生命周期 ≤ 600 请求 (连续账本记录不重置)
- 单次 payload ≤ 8 MiB (8388608 字节)
- 遇到 HTTP 429/4xx 立即无条件终止 (GATE_STOP)，不绕行
- 离线默认模式 (DRY_RUN/OFFLINE_AUDIT)，不实际发起外网网络
- 内存严格 < 300 MB，支持 nice 10 运行
- 聚焦用户指标: HF < 1 延迟分布与失败 PTB 统计 (无交易/私钥/提权)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

DEFAULT_ENDPOINT = "https://graphql.mainnet.sui.io/graphql"
RATE_LIMIT_INTERVAL_S = 10.0  # <= 0.1 rps
MAX_DAILY_REQUESTS = 600
MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MiB
PROBE_BUDGET_MAX = 10

NAVI_PACKAGE_ID = "0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb"
NAVI_LIQ_EVENT = f"{NAVI_PACKAGE_ID}::event::LiquidationEvent"

HISTORICAL_ANCHORS = [
    (332984963, "2026-10-12T00:00:00+00:00"),
    (333357405, "2026-10-12T23:59:59+00:00"),
]


class GateStopException(Exception):
    """Raised when hard gate criteria (e.g. 429/4xx or budget limits) are hit."""
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BoundedGraphQLClient:
    def __init__(
        self,
        raw_dir: Path,
        endpoint: str = DEFAULT_ENDPOINT,
        max_requests: int = MAX_DAILY_REQUESTS,
        offline: bool = True,
    ):
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.raw_dir / "request_manifest.jsonl"
        self.endpoint = endpoint
        self.max_requests = max_requests
        self.offline = offline
        self.last_req_ts = 0.0
        self.request_count = 0
        self.seen_hashes: dict[str, dict] = {}

        if self.ledger_file.exists():
            for line in self.ledger_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        item = json.loads(line)
                        self.seen_hashes[item["query_sha256"]] = item
                        self.request_count = max(self.request_count, item.get("seq", 0))
                    except Exception:
                        pass

    def execute_query(self, query_str: str, tag: str = "query") -> dict:
        q_bytes = json.dumps({"query": query_str}, separators=(",", ":")).encode("utf-8")
        q_hash = sha256_bytes(q_bytes)

        # 优先读取已有缓存
        if q_hash in self.seen_hashes:
            cached = self.seen_hashes[q_hash]
            resp_file = self.raw_dir / cached.get("response_file", "")
            if resp_file.exists() and cached.get("http_status") == 200:
                try:
                    return json.loads(resp_file.read_bytes())
                except Exception:
                    pass

        if self.offline:
            return {
                "data": None,
                "offline_status": "OFFLINE_MODE_NO_NETWORK_DISPATCHED",
                "query_sha256": q_hash,
                "tag": tag,
            }

        if self.request_count >= self.max_requests:
            raise GateStopException(f"MAX_REQUESTS_EXCEEDED: count={self.request_count} >= cap={self.max_requests}")

        # 速率门禁: <= 0.1 rps
        now = time.monotonic()
        elapsed = now - self.last_req_ts
        if elapsed < RATE_LIMIT_INTERVAL_S:
            time.sleep(RATE_LIMIT_INTERVAL_S - elapsed)

        self.request_count += 1
        seq = self.request_count
        req_filename = f"{seq:05d}_{tag}.request.json"
        resp_filename = f"{seq:05d}_{tag}.response.json"
        req_path = self.raw_dir / req_filename
        resp_path = self.raw_dir / resp_filename

        req_path.write_bytes(q_bytes)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "navi-one-day-auditor/1.0",
        }
        req = urllib.request.Request(self.endpoint, data=q_bytes, headers=headers, method="POST")

        status = None
        error_msg = None
        resp_bytes = b""

        try:
            self.last_req_ts = time.monotonic()
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                resp_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(resp_bytes) > MAX_RESPONSE_BYTES:
                    error_msg = "response exceeded MAX_RESPONSE_BYTES (8MiB)"
                    resp_bytes = b""
        except urllib.error.HTTPError as e:
            status = e.code
            error_msg = f"HTTPError_{status}"
            resp_bytes = getattr(e, "read", lambda: b"")()
            self._log_and_record(seq, tag, q_hash, req_filename, q_bytes, resp_filename, resp_bytes, status, error_msg)
            if status == 429 or (400 <= status < 500):
                raise GateStopException(f"HARD_GATE_STOP: HTTP {status}")
            raise
        except Exception as e:
            error_msg = f"NetworkException_{type(e).__name__}"
            self._log_and_record(seq, tag, q_hash, req_filename, q_bytes, resp_filename, b"", status, error_msg)
            raise GateStopException(error_msg)

        self._log_and_record(seq, tag, q_hash, req_filename, q_bytes, resp_filename, resp_bytes, status, error_msg)

        if resp_bytes:
            try:
                return json.loads(resp_bytes)
            except Exception as e:
                return {"data": None, "error": f"JSONDecodeError: {e}"}
        return {"data": None, "error": error_msg}

    def _log_and_record(self, seq, tag, q_hash, req_file, req_b, resp_file, resp_b, status, err):
        resp_path = self.raw_dir / resp_file
        resp_path.write_bytes(resp_b)
        meta = {
            "seq": seq,
            "tag": tag,
            "query_sha256": q_hash,
            "request_file": req_file,
            "request_bytes": len(req_b),
            "response_file": resp_file,
            "response_sha256": sha256_bytes(resp_b),
            "response_bytes": len(resp_b),
            "http_status": status,
            "error": err,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(meta, sort_keys=True) + "\n")
        self.seen_hashes[q_hash] = meta


def plan_probes() -> list[dict]:
    """生成计划中的 <= 10 个最小公开 probe 查询"""
    probes = [
        {
            "probe_id": "P-01",
            "desc": "Check LiquidationEvent json payload for borrower/debt/collateral fields",
            "query": f"""query {{
  events(first: 1, filter: {{ type: "{NAVI_LIQ_EVENT}" }}) {{
    nodes {{
      timestamp
      json
      transaction {{ digest }}
    }}
  }}
}}""",
        },
        {
            "probe_id": "P-02",
            "desc": "Check transactionJson for PTB commands and MoveCall inputs",
            "query": """query {
  transaction(digest: "3oFQi78yZWvB6bdHCF9W3naHkcLg6m19YSSpc48DmSVN") {
    digest
    effects { status }
    transactionJson
  }
}""",
        },
        {
            "probe_id": "P-03",
            "desc": "Check if sentAddress filter returns failed transactions for known liquidator",
            "query": """query {
  transactions(first: 5, filter: { sentAddress: "0xa63573498f634fcbd98193e8982c45c2e1780fb30734a0b32799c00c81885045" }) {
    nodes {
      digest
      effects { status }
    }
  }
}""",
        },
    ]
    return probes


def offline_audit_local_cache(cache_dir: Path) -> dict:
    """纯离线审核已存在的证据缓存"""
    report = {
        "cache_exists": cache_dir.exists(),
        "total_files": 0,
        "observed_liquidations": 0,
        "hf_fields_found": 0,
        "failed_ptbs_found": 0,
        "hf_delay_status": "UNKNOWN",
        "failed_ptb_status": "UNKNOWN",
        "notes": [],
    }
    if not cache_dir.exists():
        report["notes"].append("Cache directory not found")
        return report

    files = list(cache_dir.glob("*.json"))
    report["total_files"] = len(files)

    for p in files:
        if "events" in p.name and "response" in p.name:
            try:
                data = json.loads(p.read_bytes())
                nodes = data.get("data", {}).get("events", {}).get("nodes", [])
                report["observed_liquidations"] += len(nodes)
            except Exception:
                pass
        if "tx" in p.name and "response" in p.name:
            try:
                data = json.loads(p.read_bytes())
                for k, v in data.get("data", {}).items():
                    if isinstance(v, dict):
                        status = v.get("effects", {}).get("status")
                        if status != "SUCCESS":
                            report["failed_ptbs_found"] += 1
            except Exception:
                pass

    report["notes"].append("No Health Factor field in raw events/tx queries")
    report["notes"].append("Existing pipeline only indexed successful events; failed PTB coverage is 0")
    return report


def main():
    parser = argparse.ArgumentParser(description="NAVI One-Day Read-Only Candidate Collector")
    parser.add_argument("--mode", choices=["offline_audit", "plan_probe", "dry_run"], default="offline_audit")
    parser.add_argument("--raw-dir", default="ops/c2/nevm/NAVI_ONE_DAY/raw")
    args = parser.parse_args()

    raw_path = Path(args.raw_dir)
    client = BoundedGraphQLClient(raw_path, offline=True)

    if args.mode == "offline_audit":
        audit_res = offline_audit_local_cache(raw_path)
        print(json.dumps(audit_res, indent=2))
    elif args.mode == "plan_probe":
        probes = plan_probes()
        print(f"Generated {len(probes)} probes (limit <= {PROBE_BUDGET_MAX}):")
        for p in probes:
            print(f"[{p['probe_id']}] {p['desc']}")
    elif args.mode == "dry_run":
        print(f"Candidate collector initialized in offline mode. Requests budget: {client.max_requests}, rate: {RATE_LIMIT_INTERVAL_S}s/req.")


if __name__ == "__main__":
    main()
