#!/usr/bin/env python3
"""
rh_census_engine.py - RH-CENSUS-GETLOGS-ACCEL-CANDIDATE-RECEIPTS-R1
Robinhood Orbit Chain (4663) 24h Competitor Arbitrage Accelerated Census Engine

关键优化与准则：
1. 完整 getLogs 区间覆盖全窗，初始 chunk 20,000 块，自适应降至 5,000 块；
2. 候选按 2-4 Swap 聚合；在发起 receipt 前，先基于 logs 判别有向连续性与首尾闭环；
3. 仅对确证首尾同币闭环的候选 tx 单独调用 eth_getTransactionReceipt；
4. 代币 token0/token1 严格按唯一池全局持久化缓存，严禁每笔 tx 重复查询；
5. Uniswap V4 PoolManager 未知 poolId 标记 UNKNOWN_POOL_MAPPING，保留在分母，绝不静默 drop；
6. 未知 metadata 不取 receipt，分母未知单列；
7. 节点 lag 动态监控（每 60s）：lag > 50 立降 <= 5rps，健康观测后递增至 <= 20rps；
8. 预算与逻辑进度无损继承，复用已扫描区间并集与 holes，不重复扫；
9. 严禁使用形容词替代计算；严禁预先写死结论；自动检测判据退化 (DEGENERATE)；
10. 严格只读，不覆盖旧脚本与 raw/结果文件，产物仅追加。
"""

import sys
import os
import json
import time
import math
import fcntl
import signal
import shutil
import sqlite3
import hashlib
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any, Set

from abi_codec import (
    decode_v2_swap_data,
    decode_v3_swap_data,
    decode_v4_swap_data,
    decode_address,
    encode_address,
    SELECTOR_TOKEN0,
    SELECTOR_TOKEN1
)
from safe_rpc_client import (
    SafeRpcClient,
    SecurityException,
    BudgetExhaustedException,
    DeadlineExceededException,
    ResponseBodyLimitExceeded,
    DEFAULT_MAX_SINGLE_RESPONSE_BYTES,
    MAX_TOTAL_LOGICAL_RPCS,
    MAX_TOTAL_RECV_BYTES,
    ABSOLUTE_DEADLINE_TS
)

# 链相关常量
CHAIN_ID_EXPECTED = 4663
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
ZERO_ADDR = "0x0000000000000000000000000000000000000000"
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()

TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower()
TOPIC_V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822".lower()
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()
TOPIC_PANCAKE_V3_SWAP = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83".lower()

ALL_SWAP_TOPICS = [TOPIC_V3_SWAP, TOPIC_V2_SWAP, TOPIC_V4_SWAP, TOPIC_PANCAKE_V3_SWAP]

DISK_MAX_USAGE_RATIO = 0.85
RAM_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB

def norm_addr(a) -> str:
    if a is None:
        return ""
    if not isinstance(a, str):
        a = str(a)
    a = a.lower().strip()
    if not a.startswith("0x"):
        a = "0x" + a
    return a

def get_file_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def get_process_meta() -> Dict[str, Any]:
    pid = os.getpid()
    boot_id = "unknown"
    try:
        if os.path.exists("/proc/sys/kernel/random/boot_id"):
            with open("/proc/sys/kernel/random/boot_id") as f:
                boot_id = f.read().strip()
    except Exception:
        pass

    uptime_sec = 0.0
    try:
        if os.path.exists("/proc/uptime"):
            with open("/proc/uptime") as f:
                uptime_sec = float(f.read().split()[0])
        else:
            uptime_sec = time.time()
    except Exception:
        uptime_sec = time.time()

    return {
        "actual_pid": pid,
        "boot_id": boot_id,
        "start_uptime_sec": uptime_sec,
        "start_time_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    }

class SafeCensusEngine:
    def __init__(self,
                 out_dir: str,
                 shared_db_path: Optional[str] = None,
                 shared_raw_dir: Optional[str] = None,
                 rpc_url: str = "http://127.0.0.1:8547",
                 max_rps: float = 6.0,
                 target_rps: float = 20.0,
                 carry_pilot_rpcs: int = 6,
                 carry_pilot_bytes: int = 1901475,
                 registry_file: Optional[str] = None,
                 allow_mock_port: bool = False,
                 max_single_response_bytes: int = DEFAULT_MAX_SINGLE_RESPONSE_BYTES):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(shared_db_path) if shared_db_path else self.out_dir / "census_ledger.db"
        self.raw_dir = Path(shared_raw_dir) if shared_raw_dir else self.out_dir / "raw_rpc"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.out_dir / "census_accel_engine.lock"
        self.lock_file = None

        # 1. 独占研究 flock 互斥锁定
        self._acquire_flock()

        # 2. 初始化 SafeRpcClient
        self.rpc = SafeRpcClient(
            rpc_url=rpc_url,
            out_dir=self.out_dir,
            raw_dir=self.raw_dir,
            db_path=self.db_path,
            max_rps=max_rps,
            target_rps=target_rps,
            carry_pilot_rpcs=carry_pilot_rpcs,
            carry_pilot_bytes=carry_pilot_bytes,
            deadline_ts=ABSOLUTE_DEADLINE_TS,
            allow_mock_port=allow_mock_port,
            max_single_response_bytes=max_single_response_bytes
        )

        # 3. 记录环境与启动元数据
        self.proc_meta = get_process_meta()
        self.init_db()

        # 4. 加载 Pool Registry 与动态 Pool 缓存
        self.pool_registry: Dict[str, Dict[str, Any]] = {}
        if registry_file and os.path.exists(registry_file):
            try:
                with open(registry_file) as f:
                    reg_data = json.load(f)
                    self.pool_registry = reg_data.get("pools", {})
            except Exception as e:
                print(f"[Warning] Failed to load registry {registry_file}: {e}")

        self.pool_cache: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        self._load_cached_pools()

        # 区块头内存缓存
        self.block_headers_cache: Dict[int, Dict[str, Any]] = {}

        # 5. 注册信号处理与快照时间追踪
        self.last_snapshot_ts = time.time()
        self.last_lag_check_time = 0.0
        self.stop_requested = False
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

    def _acquire_flock(self):
        try:
            self.lock_file = open(self.lock_path, "w")
            fcntl.flock(self.lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.lock_file.write(f"PID: {os.getpid()}\nSTART_TIME: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n")
            self.lock_file.flush()
        except (IOError, BlockingIOError):
            raise RuntimeError(f"ENGINE_LOCK_ACQUISITION_FAILED: Another census instance is running in {self.out_dir}")

    def _handle_signal(self, signum, frame):
        print(f"\n[Engine] Signal {signum} received. Safe stopping and generating snapshot...")
        self.stop_requested = True

    def init_db(self):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS run_metadata (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actual_pid INTEGER NOT NULL,
                boot_id TEXT NOT NULL,
                start_uptime_sec REAL NOT NULL,
                start_time_iso TEXT NOT NULL,
                engine_sha256 TEXT NOT NULL,
                rpc_client_sha256 TEXT NOT NULL,
                abi_codec_sha256 TEXT NOT NULL,
                status TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS scan_window_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                chain_id INTEGER NOT NULL,
                head_block INTEGER NOT NULL,
                end_block INTEGER NOT NULL,
                end_ts INTEGER NOT NULL,
                target_start_ts INTEGER NOT NULL,
                start_block INTEGER NOT NULL,
                start_ts INTEGER NOT NULL,
                prev_block INTEGER NOT NULL,
                prev_ts INTEGER NOT NULL,
                span_blocks INTEGER NOT NULL,
                duration_hours REAL NOT NULL,
                locked_ts REAL NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS scanned_ranges (
                start_block INTEGER,
                end_block INTEGER,
                status TEXT,
                log_count INTEGER,
                fetched_ts REAL,
                duration_s REAL,
                PRIMARY KEY (start_block, end_block)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS swap_logs (
                block_number INTEGER,
                block_hash TEXT,
                tx_hash TEXT,
                tx_index INTEGER,
                log_index INTEGER,
                address TEXT,
                topic0 TEXT,
                topic1 TEXT,
                data TEXT,
                PRIMARY KEY (tx_hash, log_index)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dynamic_pool_cache (
                pool_address TEXT PRIMARY KEY,
                token0 TEXT NOT NULL,
                token1 TEXT NOT NULL,
                source TEXT NOT NULL,
                queried_block INTEGER,
                updated_ts REAL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS candidates (
                tx_hash TEXT PRIMARY KEY,
                block_number INTEGER,
                tx_index INTEGER,
                swap_count INTEGER,
                status TEXT DEFAULT 'PENDING'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS arbitrage_events (
                tx_hash TEXT PRIMARY KEY,
                block_number INTEGER,
                tx_index INTEGER,
                route_str TEXT,
                legs_count INTEGER,
                start_token TEXT,
                token_deltas_json TEXT,
                gross_profit_raw TEXT,
                actual_gas_wei TEXT,
                is_raw_idx_0 INTEGER,
                is_first_standard_user INTEGER,
                has_prior_touch INTEGER,
                prior_touch_count INTEGER,
                prior_swap_count INTEGER,
                is_weth INTEGER,
                threshold_wei TEXT,
                threshold_exceeded INTEGER,
                net_weth_minus_threshold TEXT,
                utc_day TEXT,
                status TEXT
            )
        """)

        this_file = os.path.abspath(__file__)
        rpc_file = os.path.join(os.path.dirname(this_file), "safe_rpc_client.py")
        abi_file = os.path.join(os.path.dirname(this_file), "abi_codec.py")

        engine_sha = get_file_sha256(this_file) if os.path.exists(this_file) else "UNKNOWN"
        rpc_sha = get_file_sha256(rpc_file) if os.path.exists(rpc_file) else "UNKNOWN"
        abi_sha = get_file_sha256(abi_file) if os.path.exists(abi_file) else "UNKNOWN"

        cur.execute("""
            INSERT INTO run_metadata (
                actual_pid, boot_id, start_uptime_sec, start_time_iso,
                engine_sha256, rpc_client_sha256, abi_codec_sha256, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING')
        """, (
            self.proc_meta["actual_pid"],
            self.proc_meta["boot_id"],
            self.proc_meta["start_uptime_sec"],
            self.proc_meta["start_time_iso"],
            engine_sha, rpc_sha, abi_sha
        ))
        conn.commit()
        conn.close()

    def _load_cached_pools(self):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT pool_address, token0, token1 FROM dynamic_pool_cache")
        for p, t0, t1 in cur.fetchall():
            self.pool_cache[norm_addr(p)] = (norm_addr(t0), norm_addr(t1))
        conn.close()

    def check_safety_fuses(self):
        total, used, free = shutil.disk_usage(self.out_dir)
        usage_ratio = used / total
        if usage_ratio >= DISK_MAX_USAGE_RATIO:
            raise RuntimeError(f"DISK_SPACE_SAFETY_STOP: usage {usage_ratio:.4f} >= {DISK_MAX_USAGE_RATIO}")

        if self.stop_requested:
            raise RuntimeError("SAFE_STOP_REQUESTED_BY_SIGNAL")

    def locate_window(self, target_hours: float = 24.0) -> Tuple[int, int, int, int]:
        """
        严谨 24h 窗口定位：
        若 DB 已有 scan_window_meta，直接复用已锁定的固定窗口。
        """
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT start_block, end_block, start_ts, end_ts FROM scan_window_meta WHERE id = 1")
        row = cur.fetchone()
        if row:
            conn.close()
            print(f"[Engine] Reusing existing locked scan window: #{row[0]}..#{row[1]} (ts: {row[2]}..{row[3]})")
            return row[0], row[1], row[2], row[3]

        print("[Engine] Locating 24h scan window on chain 4663...")
        c_id_raw = self.rpc.call("eth_chainId", [])
        c_id = int(c_id_raw, 16) if isinstance(c_id_raw, str) else int(c_id_raw)
        if c_id != CHAIN_ID_EXPECTED:
            raise RuntimeError(f"CHAIN_ID_MISMATCH: expected {CHAIN_ID_EXPECTED}, got {c_id}")

        head_block_raw = self.rpc.call("eth_blockNumber", [])
        head_block = int(head_block_raw, 16) if isinstance(head_block_raw, str) else int(head_block_raw)

        end_block = head_block - 100
        end_blk_info = self.rpc.call("eth_getBlockByNumber", [hex(end_block), False])
        end_ts = int(end_blk_info["timestamp"], 16)

        target_start_ts = end_ts - int(target_hours * 3600)

        # 估算起始区块
        low = end_block - int(target_hours * 3600 / 0.25 * 1.5)
        high = end_block

        while low < high:
            mid = (low + high) // 2
            mid_info = self.rpc.call("eth_getBlockByNumber", [hex(mid), False])
            mid_ts = int(mid_info["timestamp"], 16)
            if mid_ts < target_start_ts:
                low = mid + 1
            else:
                high = mid

        start_block = low
        start_blk_info = self.rpc.call("eth_getBlockByNumber", [hex(start_block), False])
        start_ts = int(start_blk_info["timestamp"], 16)

        prev_block = start_block - 1
        prev_blk_info = self.rpc.call("eth_getBlockByNumber", [hex(prev_block), False])
        prev_ts = int(prev_blk_info["timestamp"], 16)

        span_blocks = end_block - start_block + 1
        dur_hours = (end_ts - start_ts) / 3600.0

        cur.execute("""
            INSERT OR REPLACE INTO scan_window_meta (
                id, chain_id, head_block, end_block, end_ts,
                target_start_ts, start_block, start_ts, prev_block, prev_ts,
                span_blocks, duration_hours, locked_ts
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            CHAIN_ID_EXPECTED, head_block, end_block, end_ts,
            target_start_ts, start_block, start_ts, prev_block, prev_ts,
            span_blocks, dur_hours, time.time()
        ))
        conn.commit()
        conn.close()

        return start_block, end_block, start_ts, end_ts

    def find_scan_holes(self, win_start: int, win_end: int) -> List[Tuple[int, int]]:
        """计算当前尚未 COMPLETE 的所有区块空洞区间集合（并集补集）"""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            SELECT start_block, end_block 
            FROM scanned_ranges 
            WHERE status = 'COMPLETE' 
              AND end_block >= ? 
              AND start_block <= ?
            ORDER BY start_block ASC
        """, (win_start, win_end))
        completed_ranges = cur.fetchall()
        conn.close()

        if not completed_ranges:
            return [(win_start, win_end)]

        merged: List[Tuple[int, int]] = []
        for s, e in completed_ranges:
            s_clamp = max(win_start, s)
            e_clamp = min(win_end, e)
            if not merged:
                merged.append((s_clamp, e_clamp))
            else:
                prev_s, prev_e = merged[-1]
                if s_clamp <= prev_e + 1:
                    merged[-1] = (prev_s, max(prev_e, e_clamp))
                else:
                    merged.append((s_clamp, e_clamp))

        holes: List[Tuple[int, int]] = []
        curr = win_start
        for s, e in merged:
            if curr < s:
                holes.append((curr, s - 1))
            curr = max(curr, e + 1)
        if curr <= win_end:
            holes.append((curr, win_end))

        return holes

    def scan_logs(self, win_start: int, win_end: int, initial_chunk_size: int = 20000):
        """
        提速 getLogs 扫描：
        1. 初始 chunk_size=20,000 块，大幅降低 RPC 轮次；
        2. 若单响应超限或节点报错，自适应半拆重试（下探至 10,000 / 5,000）；
        3. 每 60s 进行一次 lag 监测与动态限速；
        4. 严格扫描所有 holes，记录并集。
        """
        holes = self.find_scan_holes(win_start, win_end)
        total_hole_blocks = sum(e - s + 1 for s, e in holes)
        print(f"[Engine] Starting Accelerated Swap logs scan across {len(holes)} holes ({total_hole_blocks} uncompleted blocks)...")

        chunk_size = initial_chunk_size

        for h_idx, (hole_start, hole_end) in enumerate(holes, 1):
            curr_b = hole_start
            print(f"[Engine] Processing hole {h_idx}/{len(holes)}: #{hole_start}..#{hole_end} ({hole_end - hole_start + 1} blocks)")

            while curr_b <= hole_end:
                self.check_safety_fuses()
                self._maybe_emit_snapshot()

                # 每 60 秒检查节点 lag
                now = time.time()
                if now - self.last_lag_check_time >= 60.0:
                    lag_rep = self.rpc.check_node_lag()
                    print(f"  [Lag Check] mode={lag_rep.get('mode')}, eff_lag={lag_rep.get('effective_lag')}, action={lag_rep.get('rps_action')}")
                    self.last_lag_check_time = now

                step = min(chunk_size, hole_end - curr_b + 1)
                chunk_end = curr_b + step - 1

                t0 = time.time()
                try:
                    filter_params = {
                        "fromBlock": hex(curr_b),
                        "toBlock": hex(chunk_end),
                        "topics": [ALL_SWAP_TOPICS]
                    }
                    logs = self.rpc.call("eth_getLogs", [filter_params])
                    dur = time.time() - t0

                    conn = sqlite3.connect(self.db_path)
                    cur = conn.cursor()
                    inserted_logs = 0

                    if logs and isinstance(logs, list):
                        for l in logs:
                            blk_num = int(l.get("blockNumber", "0x0"), 16)
                            blk_hash = l.get("blockHash", "")
                            tx_h = norm_addr(l.get("transactionHash", ""))
                            tx_idx = int(l.get("transactionIndex", "0x0"), 16)
                            log_idx = int(l.get("logIndex", "0x0"), 16)
                            addr = norm_addr(l.get("address", ""))
                            topics = l.get("topics", [])
                            top0 = topics[0].lower() if topics else ""
                            top1 = topics[1].lower() if len(topics) > 1 else ""
                            data = l.get("data", "")

                            cur.execute("""
                                INSERT OR IGNORE INTO swap_logs 
                                (block_number, block_hash, tx_hash, tx_index, log_index, address, topic0, topic1, data)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (blk_num, blk_hash, tx_h, tx_idx, log_idx, addr, top0, top1, data))
                            inserted_logs += 1

                    cur.execute("""
                        INSERT OR REPLACE INTO scanned_ranges
                        (start_block, end_block, status, log_count, fetched_ts, duration_s)
                        VALUES (?, ?, 'COMPLETE', ?, ?, ?)
                    """, (curr_b, chunk_end, inserted_logs, time.time(), dur))
                    conn.commit()
                    conn.close()

                    print(f"  [Logs] Blocks [{curr_b}..{chunk_end}]: {inserted_logs} logs in {dur:.2f}s (chunk_size={step})")
                    curr_b = chunk_end + 1

                except (BudgetExhaustedException, DeadlineExceededException) as e:
                    print(f"[Engine Fatal] Safe stop triggered: {e}")
                    raise

                except ResponseBodyLimitExceeded as e:
                    print(f"  [Logs Warning] Response body exceeded limit on [{curr_b}..{chunk_end}]: {e}")
                    if step > 500:
                        chunk_size = max(500, step // 2)
                        print(f"  [Logs] Halving chunk size to {chunk_size} and retrying...")
                    else:
                        conn = sqlite3.connect(self.db_path)
                        cur = conn.cursor()
                        cur.execute("""
                            INSERT OR REPLACE INTO scanned_ranges
                            (start_block, end_block, status, log_count, fetched_ts, duration_s)
                            VALUES (?, ?, 'ERROR_OVERSIZED', 0, ?, 0)
                        """, (curr_b, chunk_end, time.time()))
                        conn.commit()
                        conn.close()
                        curr_b = chunk_end + 1

                except Exception as e:
                    err_msg = str(e).lower()
                    is_oversized_err = any(k in err_msg for k in [
                        "block range too large", "exceeds max block range",
                        "response size exceeded", "query returned more than", "limit exceeded"
                    ])
                    if is_oversized_err and step > 500:
                        chunk_size = max(500, step // 2)
                        print(f"  [Logs] Node reported range limit. Reducing chunk size to {chunk_size} and retrying...")
                    else:
                        conn = sqlite3.connect(self.db_path)
                        cur = conn.cursor()
                        cur.execute("""
                            INSERT OR REPLACE INTO scanned_ranges
                            (start_block, end_block, status, log_count, fetched_ts, duration_s)
                            VALUES (?, ?, 'ERROR', 0, ?, 0)
                        """, (curr_b, chunk_end, time.time()))
                        conn.commit()
                        conn.close()
                        print(f"  [Logs Error] Non-recoverable error on [{curr_b}..{chunk_end}]: {e}")
                        curr_b = chunk_end + 1

    def aggregate_candidates(self) -> int:
        """从 swap_logs 聚合每个 tx 的 Swap 数量，筛选 2-4 腿候选"""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        print("[Engine] Aggregating Swap logs into 2-4 leg candidates...")
        cur.execute("""
            INSERT OR IGNORE INTO candidates (tx_hash, block_number, tx_index, swap_count, status)
            SELECT tx_hash, block_number, tx_index, COUNT(*) as cnt, 'PENDING'
            FROM swap_logs
            GROUP BY tx_hash
            HAVING cnt >= 2 AND cnt <= 4
        """)
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM candidates")
        total_candidates = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM candidates WHERE status = 'PENDING'")
        pending_candidates = cur.fetchone()[0]
        conn.close()
        print(f"[Engine] Total candidates: {total_candidates}, Pending verification: {pending_candidates}")
        return total_candidates

    def resolve_pool_tokens(self, pool_addr: str, block_num: int) -> Tuple[Optional[str], Optional[str]]:
        """
        解析 Pool 的 token0 / token1：
        1. 查本地内存缓存与静态 registry；
        2. 若未知，发起只读 eth_call 查询 token0() 与 token1()，高度锚定在 block_num；
        3. 写入内存与 DB 缓存，杜绝每笔 tx 重复查询；
        4. 若失败，返回 (None, None)，上层保留在候选分母中，标记 UNKNOWN_POOL_MAPPING，绝不静默 drop！
        """
        p = norm_addr(pool_addr)
        if p in self.pool_cache:
            return self.pool_cache[p]

        if p in self.pool_registry:
            meta = self.pool_registry[p]
            t0 = norm_addr(meta.get("token0") or meta.get("currency0"))
            t1 = norm_addr(meta.get("token1") or meta.get("currency1"))
            if t0 and t1:
                self.pool_cache[p] = (t0, t1)
                return t0, t1

        try:
            call0_params = [{"to": p, "data": SELECTOR_TOKEN0}, hex(block_num)]
            res0 = self.rpc.call("eth_call", call0_params)
            call1_params = [{"to": p, "data": SELECTOR_TOKEN1}, hex(block_num)]
            res1 = self.rpc.call("eth_call", call1_params)

            if res0 and res1 and isinstance(res0, str) and isinstance(res1, str):
                b0 = bytes.fromhex(res0[2:] if res0.startswith("0x") else res0)
                b1 = bytes.fromhex(res1[2:] if res1.startswith("0x") else res1)
                t0 = decode_address(b0)
                t1 = decode_address(b1)

                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute("""
                    INSERT OR REPLACE INTO dynamic_pool_cache
                    (pool_address, token0, token1, source, queried_block, updated_ts)
                    VALUES (?, ?, ?, 'ETH_CALL', ?, ?)
                """, (p, t0, t1, block_num, time.time()))
                conn.commit()
                conn.close()

                self.pool_cache[p] = (t0, t1)
                return t0, t1
        except Exception:
            pass

        self.pool_cache[p] = (None, None)
        return None, None

    def decode_swap_leg(self, log_row: Tuple, block_num: int) -> Optional[Dict[str, Any]]:
        blk_num, tx_h, log_idx, addr, top0, top1, data_hex = log_row
        if data_hex.startswith("0x"):
            data_hex = data_hex[2:]

        raw_b = bytes.fromhex(data_hex) if data_hex else b""

        # 确定池身份
        if addr == V4_POOL_MANAGER and top1:
            pool_id = top1
            venue = "uniswap_v4"
        else:
            pool_id = addr
            venue = "unknown"

        # 解析代币
        if venue == "uniswap_v4":
            meta = self.pool_registry.get(pool_id)
            if not meta:
                # PM8366 未知 poolId 则 UNKNOWN，不假冒 Ramses，不静默 drop
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": None, "token_out": None, "amt_in": 0, "amt_out": 0,
                    "status": "UNKNOWN_POOL_MAPPING"
                }
            t0 = norm_addr(meta.get("currency0") or meta.get("token0"))
            t1 = norm_addr(meta.get("currency1") or meta.get("token1"))
        else:
            t0, t1 = self.resolve_pool_tokens(addr, block_num)

        if not t0 or not t1:
            return {
                "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                "token_in": None, "token_out": None, "amt_in": 0, "amt_out": 0,
                "status": "UNKNOWN_POOL_MAPPING"
            }

        # 1. Uniswap V2
        if top0 == TOPIC_V2_SWAP:
            venue = "uniswap_v2"
            v2_res = decode_v2_swap_data(raw_b)
            if not v2_res:
                return None
            a0in, a1in, a0out, a1out = v2_res
            if a0in > 0 and a1out > 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t0, "token_out": t1, "amt_in": a0in, "amt_out": a1out,
                    "status": "OK"
                }
            elif a1in > 0 and a0out > 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t1, "token_out": t0, "amt_in": a1in, "amt_out": a0out,
                    "status": "OK"
                }
            return None

        # 2. Uniswap V3 / Pancake V3
        elif top0 in (TOPIC_V3_SWAP, TOPIC_PANCAKE_V3_SWAP):
            venue = "uniswap_v3" if top0 == TOPIC_V3_SWAP else "pancake_v3"
            v3_res = decode_v3_swap_data(raw_b)
            if not v3_res:
                return None
            amt0, amt1 = v3_res
            if amt0 > 0 and amt1 < 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t0, "token_out": t1, "amt_in": amt0, "amt_out": -amt1,
                    "status": "OK"
                }
            elif amt1 > 0 and amt0 < 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t1, "token_out": t0, "amt_in": amt1, "amt_out": -amt0,
                    "status": "OK"
                }
            return None

        # 3. Uniswap V4 PoolManager
        elif top0 == TOPIC_V4_SWAP:
            venue = "uniswap_v4"
            v4_res = decode_v4_swap_data(raw_b)
            if not v4_res:
                return None
            amt0, amt1 = v4_res
            if amt0 < 0 and amt1 > 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t0, "token_out": t1, "amt_in": -amt0, "amt_out": amt1,
                    "status": "OK"
                }
            elif amt1 < 0 and amt0 > 0:
                return {
                    "pool_id": pool_id, "venue": venue, "log_idx": log_idx,
                    "token_in": t1, "token_out": t0, "amt_in": -amt1, "amt_out": amt0,
                    "status": "OK"
                }
            return None

        return None

    def evaluate_candidate_pre_receipt(self, tx_hash: str, block_num: int) -> Dict[str, Any]:
        """
        在发起任何 receipt 调用前，先按 logIndex 排序并解码 2-4 腿 Swap，
        严格校验有向连续性与首尾同币闭环。
        非闭环 / 映射未知候选，坚决不取 receipt！
        """
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            SELECT block_number, tx_hash, log_index, address, topic0, topic1, data
            FROM swap_logs
            WHERE tx_hash = ?
            ORDER BY log_index ASC
        """, (tx_hash,))
        logs = cur.fetchall()
        conn.close()

        if len(logs) < 2 or len(logs) > 4:
            return {"status": "INVALID_SWAP_COUNT", "legs_count": len(logs)}

        decoded_legs = []
        for l_row in logs:
            leg = self.decode_swap_leg(l_row, block_num)
            if not leg:
                return {"status": "DECODE_FAILED", "legs_count": len(logs)}
            if leg.get("status") == "UNKNOWN_POOL_MAPPING":
                return {"status": "UNKNOWN_POOL_MAPPING", "legs_count": len(logs)}
            decoded_legs.append(leg)

        # 校验有向连续性
        for i in range(len(decoded_legs) - 1):
            if not decoded_legs[i]["token_out"] or decoded_legs[i]["token_out"] != decoded_legs[i+1]["token_in"]:
                return {"status": "BROKEN_CYCLE_CONTINUITY", "legs_count": len(decoded_legs)}

        # 校验首尾闭环
        start_tok = decoded_legs[0]["token_in"]
        end_tok = decoded_legs[-1]["token_out"]
        if not start_tok or start_tok != end_tok:
            return {"status": "NON_CLOSED_CYCLE", "legs_count": len(decoded_legs)}

        # 计算代币变动向量与毛利
        token_deltas: Dict[str, int] = {}
        for leg in decoded_legs:
            t_in = leg["token_in"]
            t_out = leg["token_out"]
            token_deltas[t_in] = token_deltas.get(t_in, 0) - leg["amt_in"]
            token_deltas[t_out] = token_deltas.get(t_out, 0) + leg["amt_out"]

        start_amt = decoded_legs[0]["amt_in"]
        end_amt = decoded_legs[-1]["amt_out"]
        gross_profit_raw = end_amt - start_amt

        route_pools = [leg["pool_id"] for leg in decoded_legs]
        route_str = " -> ".join(route_pools)

        return {
            "status": "VALID_CLOSED_CYCLE_PRECHECK",
            "start_token": start_tok,
            "legs_count": len(decoded_legs),
            "route_str": route_str,
            "route_pools": route_pools,
            "token_deltas": token_deltas,
            "gross_profit_raw": gross_profit_raw
        }

    def process_closed_candidate_receipt(self, tx_hash: str, block_num: int, tx_idx: int,
                                         pre_eval: Dict[str, Any]) -> Dict[str, Any]:
        """
        仅对确证首尾闭环的候选，获取单笔 receipt 与 block header 进行决算
        """
        # 获取区块头（带内存缓存）
        if block_num not in self.block_headers_cache:
            blk_info = self.rpc.call("eth_getBlockByNumber", [hex(block_num), False])
            self.block_headers_cache[block_num] = blk_info
        else:
            blk_info = self.block_headers_cache[block_num]

        base_fee_raw = blk_info.get("baseFeePerGas") if blk_info else None
        base_fee_wei = int(base_fee_raw, 16) if base_fee_raw is not None else None
        block_ts = int(blk_info.get("timestamp", "0x0"), 16) if blk_info else int(time.time())

        # 单笔获取 receipt
        rcpt = self.rpc.call("eth_getTransactionReceipt", [tx_hash])
        if not rcpt or not isinstance(rcpt, dict):
            return {"status": "MISSING_RECEIPT"}

        # ROOT: bind receipt to independently fetched header and the preselected log identity.
        try:
            assert isinstance(blk_info, dict) and int(blk_info['number'], 16) == block_num
            assert isinstance(blk_info.get('hash'), str) and len(blk_info['hash']) == 66
            assert isinstance(blk_info.get('timestamp'), str) and blk_info['timestamp'].startswith('0x')
            assert rcpt.get('transactionHash', '').lower() == tx_hash.lower()
            assert int(rcpt['blockNumber'], 16) == block_num
            assert rcpt['blockHash'].lower() == blk_info['hash'].lower()
            assert isinstance(rcpt['transactionIndex'], str) and int(rcpt['transactionIndex'], 16) == tx_idx
            for log in rcpt.get('logs', []):
                assert log['blockHash'].lower() == blk_info['hash'].lower()
                assert log['transactionHash'].lower() == tx_hash.lower()
                assert int(log['blockNumber'], 16) == block_num and int(log['transactionIndex'], 16) == tx_idx
        except (KeyError, TypeError, ValueError, AssertionError):
            return {'status': 'UNKNOWN_RECEIPT_OR_HEADER_IDENTITY'}
        st = rcpt.get("status")
        if st not in ("0x1", 1, "1"):
            return {"status": "REVERTED_OR_FAILED"}

        target_tx_idx = rcpt.get("transactionIndex")
        target_tx_idx_int = int(target_tx_idx, 16) if isinstance(target_tx_idx, str) and target_tx_idx.startswith("0x") else int(target_tx_idx or 0)
        is_raw_idx_0 = (target_tx_idx_int == 0)

        # 单笔 receipt 模式下，缺少全块前序交易 receipts，这两项置为 UNKNOWN (-1)
        is_first_standard_user = -1
        has_prior_touch = -1
        prior_touch_count = -1
        prior_swap_count = -1

        # 实付 Gas 计算 (gasUsed * effectiveGasPrice，L1 子集不双加)
        gas_used_raw = rcpt.get("gasUsed")
        eff_gas_price_raw = rcpt.get("effectiveGasPrice")
        if gas_used_raw is not None and eff_gas_price_raw is not None:
            gas_used = int(gas_used_raw, 16) if isinstance(gas_used_raw, str) and gas_used_raw.startswith("0x") else int(gas_used_raw)
            eff_gas_price = int(eff_gas_price_raw, 16) if isinstance(eff_gas_price_raw, str) and eff_gas_price_raw.startswith("0x") else int(eff_gas_price_raw)
            actual_gas_wei = gas_used * eff_gas_price
            actual_gas_wei_str = str(actual_gas_wei)
        else:
            actual_gas_wei_str = "UNKNOWN"

        start_tok = pre_eval["start_token"]
        gross_profit_raw = pre_eval["gross_profit_raw"]
        is_weth = (start_tok in (WETH_ADDR, ZERO_ADDR))

        if is_weth and base_fee_wei is not None:
            threshold_wei = 1000000 * 3 * base_fee_wei + 20000000000000
            threshold_exceeded = (gross_profit_raw > threshold_wei)
            net_minus_threshold = gross_profit_raw - threshold_wei
            threshold_wei_str = str(threshold_wei)
            net_minus_threshold_str = str(net_minus_threshold)
        else:
            threshold_wei_str = "UNKNOWN"
            threshold_exceeded = None
            net_minus_threshold_str = "UNKNOWN"

        utc_day = time.strftime("%Y-%m-%d", time.gmtime(block_ts))

        return {
            "tx_hash": tx_hash,
            "block_number": block_num,
            "tx_index": target_tx_idx_int,
            "route_str": pre_eval["route_str"],
            "legs_count": pre_eval["legs_count"],
            "start_token": start_tok,
            "token_deltas_json": json.dumps(pre_eval["token_deltas"]),
            "gross_profit_raw": str(gross_profit_raw),
            "actual_gas_wei": actual_gas_wei_str,
            "is_raw_idx_0": 1 if is_raw_idx_0 else 0,
            "is_first_standard_user": is_first_standard_user,
            "has_prior_touch": has_prior_touch,
            "prior_touch_count": prior_touch_count,
            "prior_swap_count": prior_swap_count,
            "is_weth": 1 if is_weth else 0,
            "threshold_wei": threshold_wei_str,
            "threshold_exceeded": 1 if threshold_exceeded is True else (0 if threshold_exceeded is False else -1),
            "net_weth_minus_threshold": net_minus_threshold_str,
            "utc_day": utc_day,
            "status": "VALID_CLOSED_CYCLE"
        }

    def verify_candidates_accelerated(self) -> int:
        """
        提速候选核验：
        1. 先执行本地闭环与连续性预审；
        2. 仅对预审通过的闭环候选，单独调用 eth_getTransactionReceipt；
        3. 状态与事件写入 DB。
        """
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            SELECT tx_hash, block_number, tx_index 
            FROM candidates 
            WHERE status = 'PENDING'
            ORDER BY block_number ASC, tx_index ASC
        """)
        pending = cur.fetchall()
        conn.close()

        print(f"[Engine] Accelerated verification on {len(pending)} pending candidate transactions...")
        if not pending:
            return 0

        verified_valid_count = 0
        precheck_rejected_count = 0

        for tx_h, b_num, tx_idx in pending:
            self.check_safety_fuses()
            self._maybe_emit_snapshot()

            now = time.time()
            if now - self.last_lag_check_time >= 60.0:
                lag_rep = self.rpc.check_node_lag()
                print(f"  [Lag Check] mode={lag_rep.get('mode')}, eff_lag={lag_rep.get('effective_lag')}, action={lag_rep.get('rps_action')}")
                self.last_lag_check_time = now

            pre_eval = self.evaluate_candidate_pre_receipt(tx_h, b_num)
            pre_st = pre_eval.get("status")

            conn = sqlite3.connect(self.db_path)
            cur = conn.cursor()

            if pre_st != "VALID_CLOSED_CYCLE_PRECHECK":
                cur.execute("UPDATE candidates SET status = ? WHERE tx_hash = ?", (pre_st, tx_h))
                conn.commit()
                conn.close()
                precheck_rejected_count += 1
                continue

            # 闭环预审通过：提取单笔 receipt
            try:
                res = self.process_closed_candidate_receipt(tx_h, b_num, tx_idx, pre_eval)
                fin_st = res.get("status")

                cur.execute("UPDATE candidates SET status = ? WHERE tx_hash = ?", (fin_st, tx_h))

                if fin_st == "VALID_CLOSED_CYCLE":
                    cur.execute("""
                        INSERT OR REPLACE INTO arbitrage_events (
                            tx_hash, block_number, tx_index, route_str, legs_count, start_token,
                            token_deltas_json, gross_profit_raw, actual_gas_wei, is_raw_idx_0,
                            is_first_standard_user, has_prior_touch, prior_touch_count, prior_swap_count,
                            is_weth, threshold_wei, threshold_exceeded, net_weth_minus_threshold,
                            utc_day, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        res["tx_hash"], res["block_number"], res["tx_index"], res["route_str"],
                        res["legs_count"], res["start_token"], res["token_deltas_json"],
                        res["gross_profit_raw"], res["actual_gas_wei"], res["is_raw_idx_0"],
                        res["is_first_standard_user"], res["has_prior_touch"], res["prior_touch_count"],
                        res["prior_swap_count"], res["is_weth"], res["threshold_wei"],
                        res["threshold_exceeded"], res["net_weth_minus_threshold"],
                        res["utc_day"], res["status"]
                    ))
                    verified_valid_count += 1

                conn.commit()
                conn.close()

            except (BudgetExhaustedException, DeadlineExceededException) as e:
                conn.close()
                print(f"[Engine Fatal] Safe stop during receipt verification: {e}")
                raise
            except Exception as e:
                cur.execute("UPDATE candidates SET status = 'RECEIPT_ERROR' WHERE tx_hash = ?", (tx_h,))
                conn.commit()
                conn.close()
                print(f"  [Receipt Error] tx={tx_h}: {e}")

        print(f"[Engine] Verification finished. Precheck rejected: {precheck_rejected_count}, Valid closed: {verified_valid_count}")
        return verified_valid_count

    def _maybe_emit_snapshot(self):
        now = time.time()
        if now - self.last_snapshot_ts >= 600:
            self.emit_snapshot()
            self.last_snapshot_ts = now

    def emit_snapshot(self) -> Dict[str, Any]:
        """每 10 分钟或停机时生成带时间戳的新名 partial 快照"""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        cur.execute("SELECT MIN(start_block), MAX(end_block), SUM(log_count), COUNT(*) FROM scanned_ranges WHERE status = 'COMPLETE'")
        r_row = cur.fetchone()
        min_b = r_row[0]
        max_b = r_row[1]
        total_logs = r_row[2] or 0
        comp_chunks = r_row[3] or 0

        cur.execute("SELECT status, COUNT(*) FROM candidates GROUP BY status")
        cand_status_counts = dict(cur.fetchall())
        total_candidates = sum(cand_status_counts.values())

        cur.execute("""
            SELECT COUNT(*), SUM(is_weth), 
                   SUM(CASE WHEN is_weth=1 AND threshold_exceeded=1 THEN 1 ELSE 0 END)
            FROM arbitrage_events
            WHERE status = 'VALID_CLOSED_CYCLE'
        """)
        arb_row = cur.fetchone()
        valid_cycles = arb_row[0] or 0
        weth_cycles = arb_row[1] or 0
        over_thresh = arb_row[2] or 0

        cur.execute("SELECT total_rpcs, total_bytes FROM budget_summary WHERE id = 1")
        b_row = cur.fetchone()
        tot_rpcs = b_row[0] if b_row else 0
        tot_bytes = b_row[1] if b_row else 0

        conn.close()

        # 检查判据退化状态
        is_degenerate = (total_candidates < 10)
        snapshot = {
            "snapshot_ts": time.time(),
            "snapshot_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "scan_progress": {
                "min_block": min_b,
                "max_block": max_b,
                "completed_chunks": comp_chunks,
                "total_swap_logs": total_logs
            },
            "candidate_census": {
                "total_candidates": total_candidates,
                "status_breakdown": cand_status_counts,
                "valid_closed_cycles": valid_cycles,
                "weth_cycles": weth_cycles,
                "over_threshold_cycles": over_thresh,
                "degenerate_flag": "DEGENERATE" if is_degenerate else "VALID_SAMPLE",
                "degenerate_reason": f"n={total_candidates} < 10" if is_degenerate else None
            },
            "budget_spent": {
                "logical_rpcs": tot_rpcs,
                "logical_rpcs_limit": MAX_TOTAL_LOGICAL_RPCS,
                "logical_rpcs_remaining": MAX_TOTAL_LOGICAL_RPCS - tot_rpcs,
                "total_bytes": tot_bytes,
                "total_bytes_limit": MAX_TOTAL_RECV_BYTES,
                "total_bytes_remaining": MAX_TOTAL_RECV_BYTES - tot_bytes
            }
        }

        snap_filename = f"snapshot_{int(time.time())}.json"
        snap_path = self.out_dir / snap_filename
        with open(snap_path, "w") as f:
            json.dump(snapshot, f, indent=2)

        latest_path = self.out_dir / "snapshot_latest.json"
        with open(latest_path, "w") as f:
            json.dump(snapshot, f, indent=2)

        return snapshot

    def close(self):
        if self.lock_file:
            try:
                fcntl.flock(self.lock_file.fileno(), fcntl.LOCK_UN)
                self.lock_file.close()
            except Exception:
                pass
