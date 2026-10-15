#!/usr/bin/env python3
"""
safe_rpc_client.py - Hardened, Audit-Grade JSON-RPC Client for RH Census
实现严格满足以下准则的客户端：
1. 16MiB 流式硬帽（分块读取，超限立即断开，杜绝内存撑爆）；
2. NoRedirect（禁止重定向）与 No Proxy（禁止代理穿透）；
3. 固定 Loopback family 端点白名单（http://127.0.0.1:8547 或安全 mock 端口）；
4. 只读 method 白名单校验；
5. Response ID 与 Schema 强校验；
6. 每次请求持久 pre/post 记录 + 原始 request/response body 真实落盘（含 SHA256/bytes/耗时/错误）；
7. 预算持久化预留与决算，跨进程重启不 reset；超时/未知按保守 16MiB reserve；
8. 8GiB 与 72000 调用总硬帽（严格 carry-in pilot 6 调用 / 1,901,475B，剩 71,994 调用）；
9. 绝对研究截止 2026-10-15T05:40:01.846663Z 强熔断；
10. 致命错误（预算耗尽/timeout/auth 4xx）强停止，绝不当作空区间吞掉。
"""

import os
import sys
import json
import time
import hashlib
import sqlite3
import urllib.request
import urllib.error
from urllib.parse import urlparse
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any

# 硬性常量定义
MAX_SINGLE_RESPONSE_BYTES = 16 * 1024 * 1024  # 16 MiB 流式单响应上限
MAX_TOTAL_LOGICAL_RPCS = 72000               # 总逻辑 RPC 上限
MAX_TOTAL_RECV_BYTES = 8 * 1024 * 1024 * 1024 # 8 GiB 总体量上限
ABSOLUTE_DEADLINE_TS = 1792042801.846663     # 2026-10-15T05:40:01.846663Z
CHUNK_SIZE = 64 * 1024                       # 64 KiB 流式分块

ALLOWED_READONLY_METHODS = {
    "eth_chainId",
    "eth_syncing",
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getLogs",
    "eth_getBlockReceipts",
    "eth_getTransactionReceipt",
    "eth_call"
}

class SecurityException(Exception):
    pass

class BudgetExhaustedException(Exception):
    pass

class DeadlineExceededException(Exception):
    pass

class ResponseBodyLimitExceeded(Exception):
    pass

class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SecurityException(f"HTTP Redirect Forbidden: {code} to {newurl}")

class SafeRpcClient:
    def __init__(self,
                 rpc_url: str = "http://127.0.0.1:8547",
                 out_dir: Path = Path("."),
                 max_rps: float = 6.0,
                 carry_pilot_rpcs: int = 6,
                 carry_pilot_bytes: int = 1901475,
                 deadline_ts: float = ABSOLUTE_DEADLINE_TS,
                 allow_mock_port: bool = False):
        self.rpc_url = rpc_url
        self.out_dir = Path(out_dir)
        self.raw_dir = self.out_dir / "raw_rpc"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.out_dir / "census_ledger.db"
        self.max_rps = max_rps
        self.min_gap = 1.0 / max_rps if max_rps > 0 else 0.0
        self.last_ts = 0.0
        self.deadline_ts = deadline_ts
        self.allow_mock_port = allow_mock_port

        # 校验端点合法性
        self._validate_endpoint(self.rpc_url)

        # 初始化 HTTP Opener (NoRedirect + No Proxy)
        self.opener = urllib.request.build_opener(
            NoRedirectHandler(),
            urllib.request.ProxyHandler({})
        )

        # 初始化数据库及预算状态恢复
        self.init_db(carry_pilot_rpcs, carry_pilot_bytes)

    def _validate_endpoint(self, url: str):
        parsed = urlparse(url)
        if parsed.scheme != "http":
            raise SecurityException(f"Invalid RPC scheme: {parsed.scheme}, must be http")
        if parsed.hostname != "127.0.0.1":
            raise SecurityException(f"Invalid RPC hostname: {parsed.hostname}, must be loopback 127.0.0.1")
        if not self.allow_mock_port and parsed.port != 8547:
            raise SecurityException(f"Invalid RPC port: {parsed.port}, must be 8547 for safe collector")

    def init_db(self, carry_pilot_rpcs: int, carry_pilot_bytes: int):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS rpc_ledger (
                rpc_id INTEGER PRIMARY KEY,
                method TEXT NOT NULL,
                params_json TEXT,
                req_sha256 TEXT NOT NULL,
                req_bytes INTEGER NOT NULL,
                resp_sha256 TEXT,
                resp_bytes INTEGER,
                reserved_bytes INTEGER,
                duration_sec REAL,
                status_code INTEGER,
                has_error INTEGER,
                error_detail TEXT,
                sent_ts REAL NOT NULL,
                recv_ts REAL,
                raw_req_path TEXT,
                raw_resp_path TEXT,
                is_pilot INTEGER DEFAULT 0
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS budget_summary (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                total_rpcs INTEGER NOT NULL,
                total_bytes INTEGER NOT NULL,
                last_updated_ts REAL NOT NULL
            )
        """)

        # 检查是否已有预算记录
        cur.execute("SELECT total_rpcs, total_bytes FROM budget_summary WHERE id = 1")
        row = cur.fetchone()
        if not row:
            # 初始化记录并 carry-in pilot
            cur.execute("""
                INSERT INTO budget_summary (id, total_rpcs, total_bytes, last_updated_ts)
                VALUES (1, ?, ?, ?)
            """, (carry_pilot_rpcs, carry_pilot_bytes, time.time()))

            # 若尚未记录 pilot 占位，写入 pilot 元数据占位 (无 raw 文件，标明历史 pilot 摘要)
            cur.execute("SELECT COUNT(*) FROM rpc_ledger WHERE is_pilot = 1")
            p_cnt = cur.fetchone()[0]
            if p_cnt == 0 and carry_pilot_rpcs > 0:
                cur.execute("""
                    INSERT OR REPLACE INTO rpc_ledger (
                        rpc_id, method, params_json, req_sha256, req_bytes,
                        resp_sha256, resp_bytes, reserved_bytes, duration_sec, status_code,
                        has_error, error_detail, sent_ts, recv_ts, raw_req_path, raw_resp_path, is_pilot
                    ) VALUES (
                        0, 'PILOT_AGGREGATE_CARRY_IN', '[]', 'PILOT_CARRIED', 0,
                        'PILOT_CARRIED', ?, 0, 2.043, 200,
                        0, 'RAW_NOT_RETAINED_IN_PILOT_PHASE', ?, ?, 'UNKNOWN', 'UNKNOWN', 1
                    )
                """, (carry_pilot_bytes, time.time(), time.time()))
            conn.commit()
        conn.close()

    def get_budget_state(self) -> Tuple[int, int]:
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT total_rpcs, total_bytes FROM budget_summary WHERE id = 1")
        row = cur.fetchone()
        conn.close()
        if row:
            return row[0], row[1]
        return 0, 0

    def call(self, method: str, params: list, timeout: int = 45) -> Any:
        # 1. 绝对截止时间检查
        now_ts = time.time()
        if now_ts >= self.deadline_ts:
            raise DeadlineExceededException(
                f"ABSOLUTE_DEADLINE_REACHED: current {now_ts} >= deadline {self.deadline_ts} (2026-10-15T05:40:01Z)"
            )

        # 2. 只读白名单校验
        if method not in ALLOWED_READONLY_METHODS:
            raise SecurityException(f"Method '{method}' is NOT in read-only whitelist {ALLOWED_READONLY_METHODS}")

        # 3. 预算检查与 16MiB 预留
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT total_rpcs, total_bytes FROM budget_summary WHERE id = 1")
        row = cur.fetchone()
        total_rpcs, total_bytes = row[0], row[1]

        if total_rpcs >= MAX_TOTAL_LOGICAL_RPCS:
            conn.close()
            raise BudgetExhaustedException(
                f"MAX_LOGICAL_RPCS_REACHED: {total_rpcs} >= {MAX_TOTAL_LOGICAL_RPCS}"
            )

        # 保守预留：假设该次请求可能消耗 16MiB
        if total_bytes + MAX_SINGLE_RESPONSE_BYTES > MAX_TOTAL_RECV_BYTES:
            conn.close()
            raise BudgetExhaustedException(
                f"TOTAL_BYTES_BUDGET_EXHAUSTED: {total_bytes} + {MAX_SINGLE_RESPONSE_BYTES} > {MAX_TOTAL_RECV_BYTES}"
            )

        # 计算下一个 rpc_id
        cur.execute("SELECT COALESCE(MAX(rpc_id), 0) FROM rpc_ledger")
        next_rpc_id = cur.fetchone()[0] + 1
        req_id = next_rpc_id

        # 4. 编码 Request 并计算 SHA256
        payload_dict = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "id": req_id
        }
        payload_bytes = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        req_sha256 = hashlib.sha256(payload_bytes).hexdigest()
        req_len = len(payload_bytes)

        # 落盘 raw request
        raw_req_path = self.raw_dir / f"{req_id:06d}_{method}_req.json"
        with open(raw_req_path, "wb") as f:
            f.write(payload_bytes)

        # 写入 Pre-record (reserved_bytes = 16MiB)
        sent_ts = time.time()
        cur.execute("""
            INSERT INTO rpc_ledger (
                rpc_id, method, params_json, req_sha256, req_bytes,
                reserved_bytes, sent_ts, raw_req_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (next_rpc_id, method, json.dumps(params), req_sha256, req_len,
              MAX_SINGLE_RESPONSE_BYTES, sent_ts, str(raw_req_path)))
        # 更新预算（先预加计数与预留，保证并发/崩溃时预算永不低估）
        cur.execute("""
            UPDATE budget_summary
            SET total_rpcs = total_rpcs + 1,
                total_bytes = total_bytes + ?,
                last_updated_ts = ?
            WHERE id = 1
        """, (MAX_SINGLE_RESPONSE_BYTES, sent_ts))
        conn.commit()
        conn.close()

        # 5. 限速控制 (<= max_rps)
        elapsed = time.time() - self.last_ts
        if elapsed < self.min_gap:
            time.sleep(self.min_gap - elapsed)

        # 6. 发起 HTTP 请求
        req = urllib.request.Request(
            self.rpc_url,
            data=payload_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "RH-Census-Safe-R2/1.0"}
        )

        t0 = time.time()
        resp_buffer = bytearray()
        http_status = 0
        error_detail = None
        has_error = 0

        try:
            with self.opener.open(req, timeout=timeout) as resp:
                self.last_ts = time.time()
                http_status = getattr(resp, "status", 200)

                # 7. 16MiB 流式分块硬帽读取
                while True:
                    # ROOT mechanical fix: never read beyond the charged per-response ceiling.
                    remaining = MAX_SINGLE_RESPONSE_BYTES - len(resp_buffer)
                    if remaining <= 0:
                        raise ResponseBodyLimitExceeded('RESPONSE_AT_HARD_CEILING')
                    chunk = resp.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    resp_buffer.extend(chunk)
                    if len(resp_buffer) > MAX_SINGLE_RESPONSE_BYTES:
                        raise ResponseBodyLimitExceeded(
                            f"RESPONSE_TOO_LARGE: received {len(resp_buffer)} > {MAX_SINGLE_RESPONSE_BYTES}"
                        )

            recv_ts = time.time()
            dur = recv_ts - t0
            resp_bytes = bytes(resp_buffer)
            resp_sha256 = hashlib.sha256(resp_bytes).hexdigest()
            raw_resp_path = self.raw_dir / f"{req_id:06d}_{method}_resp.json"
            with open(raw_resp_path, "wb") as f:
                f.write(resp_bytes)

            # 8. JSON 解析与 Schema 校验
            try:
                data = json.loads(resp_bytes.decode("utf-8"))
            except Exception as e:
                raise ValueError(f"RPC_RESPONSE_INVALID_JSON: {e}")

            if not isinstance(data, dict):
                raise ValueError("RPC_RESPONSE_NOT_OBJECT")

            if data.get("jsonrpc") != "2.0":
                raise ValueError(f"RPC_RESPONSE_BAD_VERSION: {data.get('jsonrpc')}")

            if data.get("id") != req_id:
                raise ValueError(f"RPC_RESPONSE_ID_MISMATCH: expected {req_id}, got {data.get('id')}")

            if "error" in data and data["error"] is not None:
                has_error = 1
                error_detail = json.dumps(data["error"])
                self._finalize_ledger(
                    req_id, resp_sha256, len(resp_bytes), dur, http_status,
                    has_error, error_detail, recv_ts, str(raw_resp_path), success=False
                )
                raise RuntimeError(f"RPC_ERROR_RETURNED: {error_detail}")

            # 成功返回：决算实际消耗 (从预留 16MiB 中恢复差额，只计实际字节数)
            self._finalize_ledger(
                req_id, resp_sha256, len(resp_bytes), dur, http_status,
                0, None, recv_ts, str(raw_resp_path), success=True
            )
            return data.get("result")

        except urllib.error.HTTPError as e:
            self.last_ts = time.time()
            recv_ts = time.time()
            dur = recv_ts - t0
            http_status = e.code
            has_error = 1
            # 流式读错误信息
            err_buf = bytearray()
            while True:
                c = e.read(CHUNK_SIZE)
                if not c:
                    break
                err_buf.extend(c)
                if len(err_buf) > 1024 * 1024:  # 错误体最多 1MB
                    break
            err_bytes = bytes(err_buf)
            resp_sha256 = hashlib.sha256(err_bytes).hexdigest()
            error_detail = f"HTTP_{http_status}: {err_bytes.decode('utf-8', errors='replace')}"
            raw_resp_path = self.raw_dir / f"{req_id:06d}_{method}_err.txt"
            with open(raw_resp_path, "wb") as f:
                f.write(err_bytes)

            # 超时/错误：保守扣除 16MiB，绝不退还！
            self._finalize_ledger(
                req_id, resp_sha256, len(err_bytes), dur, http_status,
                1, error_detail, recv_ts, str(raw_resp_path), success=False
            )
            # 4xx 鉴权/禁止类错误必须抛出
            raise RuntimeError(f"HTTP_FATAL_ERROR: {error_detail}")

        except Exception as e:
            self.last_ts = time.time()
            recv_ts = time.time()
            dur = recv_ts - t0
            has_error = 1
            error_detail = f"EXCEPTION: {type(e).__name__}: {str(e)}"
            # 超时/网络断开：保守扣除 16MiB，绝不退还
            self._finalize_ledger(
                req_id, "NONE", 0, dur, http_status or 599,
                1, error_detail, recv_ts, "NONE", success=False
            )
            raise

    def _finalize_ledger(self, rpc_id: int, resp_sha: str, actual_bytes: int,
                          dur: float, status_code: int, has_error: int,
                          error_detail: Optional[str], recv_ts: float,
                          raw_resp_path: str, success: bool):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            UPDATE rpc_ledger
            SET resp_sha256 = ?,
                resp_bytes = ?,
                duration_sec = ?,
                status_code = ?,
                has_error = ?,
                error_detail = ?,
                recv_ts = ?,
                raw_resp_path = ?
            WHERE rpc_id = ?
        """, (resp_sha, actual_bytes, dur, status_code, has_error, error_detail, recv_ts, raw_resp_path, rpc_id))

        if success:
            # 成功：实际扣费 = actual_bytes。此前预加了 MAX_SINGLE_RESPONSE_BYTES，
            # 因此调减 (MAX_SINGLE_RESPONSE_BYTES - actual_bytes)
            adjustment = MAX_SINGLE_RESPONSE_BYTES - actual_bytes
            cur.execute("""
                UPDATE budget_summary
                SET total_bytes = total_bytes - ?,
                    last_updated_ts = ?
                WHERE id = 1
            """, (adjustment, recv_ts))
        else:
            # 失败/超时/超限：保守 16MiB 预留不退还！
            cur.execute("""
                UPDATE budget_summary
                SET last_updated_ts = ?
                WHERE id = 1
            """, (recv_ts,))

        conn.commit()
        conn.close()
