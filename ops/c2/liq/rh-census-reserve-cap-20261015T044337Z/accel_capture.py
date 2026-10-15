#!/usr/bin/env python3
"""
accel_capture.py - Accelerated RH Census Collector Runner
RH-CENSUS-GETLOGS-ACCEL-CANDIDATE-RECEIPTS-R1

满足以下硬性准则：
1. 独占研究互斥 flock（不使用生产锁）；
2. 进程沙箱限制：RLIMIT_AS 4GiB, nice 10, oom_score_adj 1000, 磁盘 85% 熔断；
3. 绝对研究截止 2026-10-15T05:40:01.846663Z 强熔断；
4. 源码与 manifest SHA256 自检校验；
5. 无损复用已有 census_ledger.db 与 raw_rpc 进度，不覆盖原诊断文件；
6. 20,000 块初始 getLogs 分段 + 先判闭环再取单笔 receipt；
7. 节点 lag > 50 立降 <= 5rps，动态限速 <= 20rps；
8. 严禁使用形容词替代计算，严禁预先写死任何结论，判据退化显式标记 DEGENERATE。
"""

import os
import sys
import time
import json
import hashlib
import signal
import sqlite3
import shutil
import resource
import traceback
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 解析 CLI 参数
parser = argparse.ArgumentParser(description="RH Accelerated Census Runner")
parser.add_argument("--shared-db", type=str, default=None, help="Path to shared census_ledger.db to reuse")
parser.add_argument("--shared-raw", type=str, default=None, help="Path to shared raw_rpc dir to reuse")
parser.add_argument("--run-dir", type=str, default=None, help="Path to new run directory for this accelerated stage")
parser.add_argument("--chunk-size", type=int, default=20000, help="Initial getLogs chunk size (default: 20000)")
parser.add_argument("--target-rps", type=float, default=20.0, help="Target max RPS cap (default: 20.0)")
parser.add_argument("--max-body-bytes", type=int, default=16*1024*1024, help="Max single response bytes (default: 16MiB)")
args, unknown = parser.parse_known_args()

# 确定运行目录 (新子目录，不覆盖旧诊断)
if args.run_dir:
    RUN = Path(args.run_dir)
else:
    RUN = ROOT.parent / "accel_run"
RUN.mkdir(parents=True, exist_ok=True)

# 确定共享 DB 与 raw_rpc
old_run_dir = ROOT.parent / "run"
if args.shared_db:
    shared_db = Path(args.shared_db)
elif (old_run_dir / "census_ledger.db").exists():
    shared_db = old_run_dir / "census_ledger.db"
else:
    shared_db = RUN / "census_ledger.db"

if args.shared_raw:
    shared_raw = Path(args.shared_raw)
elif (old_run_dir / "raw_rpc").exists():
    shared_raw = old_run_dir / "raw_rpc"
else:
    shared_raw = RUN / "raw_rpc"

os.environ["TMPDIR"] = str(RUN / "tmp")
(RUN / "tmp").mkdir(parents=True, exist_ok=True)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

# 1. 源码与 Manifest SHA256 自检
manifest_file = ROOT / "accel-manifest.json"
if manifest_file.exists():
    meta = json.loads(manifest_file.read_text())
    for name, d in meta.get("files", {}).items():
        fpath = ROOT / name
        assert fpath.is_file(), f"MISSING_FROZEN_FILE: {name}"
        if fpath.exists():
            computed_sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
            assert computed_sha == d["sha256"], f"SHA256_MISMATCH: {name}"

# 2. 操作系统与资源限制
mem_info = {}
if Path("/proc/meminfo").exists():
    for r in Path("/proc/meminfo").read_text().splitlines():
        parts = r.split()
        if len(parts) >= 2 and parts[1].isdigit():
            mem_info[parts[0].rstrip(":")] = int(parts[1])
    if "MemAvailable" in mem_info:
        assert mem_info["MemAvailable"] >= 4 * 1024 * 1024, f"MEM_AVAILABLE_TOO_LOW: {mem_info.get('MemAvailable')}"

assert shutil.disk_usage(RUN).used / shutil.disk_usage(RUN).total < 0.85, "DISK_USAGE_OVER_85_PERCENT"

try:
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
except Exception as e:
    raise RuntimeError('RLIMIT_AS_NOT_ENFORCED') from e

try:
    os.nice(10)
except Exception as e:
    raise RuntimeError('NICE_NOT_ENFORCED') from e

try:
    if Path("/proc/self/oom_score_adj").exists():
        Path("/proc/self/oom_score_adj").write_text("1000")
        assert Path("/proc/self/oom_score_adj").read_text().strip() == "1000"
except Exception as e:
    raise RuntimeError('OOM_GUARD_NOT_ENFORCED') from e

# 3. 记录新身份元数据
start_ticks = "unknown"
boot_id = "unknown"
try:
    if Path("/proc/self/stat").exists():
        start_ticks = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
    if Path("/proc/sys/kernel/random/boot_id").exists():
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
except Exception:
    pass

identity = {
    "pid": os.getpid(),
    "ppid": os.getppid(),
    "startticks": start_ticks,
    "boot_id": boot_id,
    "utc": time.time(),
    "manifest_sha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest() if manifest_file.exists() else "UNKNOWN",
    "shared_db_path": str(shared_db),
    "shared_raw_dir": str(shared_raw),
    "run_dir": str(RUN),
    "chunk_size": args.chunk_size,
    "target_rps": args.target_rps,
    "max_body_bytes": args.max_body_bytes
}
(RUN / "identity.json").write_text(json.dumps(identity, indent=2))

# 4. SQLite PERSIST 模式
_original_connect = sqlite3.connect
def persistent_connect(*c_args, **c_kwargs):
    c = _original_connect(*c_args, **c_kwargs)
    c.execute("PRAGMA journal_mode=PERSIST")
    return c
sqlite3.connect = persistent_connect

import safe_rpc_client as rpcmod
import rh_census_engine as engmod

class CaptureStop(BaseException):
    pass

class RestrictedClient(rpcmod.SafeRpcClient):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.root_actual_raw_bytes = sum(f.stat().st_size for f in self.raw_dir.iterdir() if f.is_file())
        print(json.dumps({'root_actual_raw_bytes_at_resume':self.root_actual_raw_bytes,'conservative_reserved_byte_cap':128*1024**3,'actual_raw_hard_cap':8*1024**3}),flush=True)
    def call(self, method, params, timeout=30):
        if time.time() >= self.deadline_ts:
            raise CaptureStop("ABSOLUTE_DEADLINE")
        du = shutil.disk_usage(RUN)
        if du.used / du.total >= 0.85:
            raise CaptureStop("DISK_85_PERCENT")
        if method not in rpcmod.ALLOWED_READONLY_METHODS:
            raise CaptureStop(f"METHOD_OUTSIDE_ACCEL_STAGE: {method}")
        if self.root_actual_raw_bytes + self.max_single_response_bytes + 65536 > 8*1024**3:
            raise CaptureStop('ACTUAL_RAW_8GIB_HARD_CAP')
        c=sqlite3.connect(self.db_path)
        next_id=c.execute('SELECT COALESCE(MAX(rpc_id),0)+1 FROM rpc_ledger').fetchone()[0]
        c.close()
        try:
            return super().call(method, params, timeout=min(timeout, max(0.1, self.deadline_ts - time.time())))
        except rpcmod.ResponseBodyLimitExceeded:
            raise
        except Exception as e:
            # ROOT: a fully returned deterministic metadata revert is UNKNOWN_POOL_MAPPING,
            # not a transport/auth failure. No retry; engine negative-caches (None, None).
            if method == 'eth_call' and str(e).startswith('RPC_ERROR_RETURNED:') and 'execution reverted' in str(e).lower():
                raise RuntimeError('DETERMINISTIC_METADATA_REVERT_UNKNOWN') from e
            raise CaptureStop(f"{type(e).__name__}:{str(e)}") from e
        finally:
            # Only this writer owns monotonically increasing IDs; include retained partial/error files.
            for suffix in ('req.json','resp.json','err.txt'):
                f=self.raw_dir/f'{next_id:06d}_{method}_{suffix}'
                if f.is_file():self.root_actual_raw_bytes += f.stat().st_size

engmod.SafeRpcClient = RestrictedClient

end = rpcmod.ABSOLUTE_DEADLINE_TS
def stop_signal(sig, frame):
    raise CaptureStop(f"WALL_OR_EXTERNAL_STOP_SIGNAL_{sig}")

signal.signal(signal.SIGTERM, stop_signal)
signal.signal(signal.SIGINT, stop_signal)
try:
    signal.signal(signal.SIGALRM, stop_signal)
except Exception:
    pass

engine = None
rc = 1
stage = "INIT"
reason = None

try:
    registry_path = ROOT / "native40_registry_subset.json"
    engine = engmod.SafeCensusEngine(
        out_dir=str(RUN),
        shared_db_path=str(shared_db),
        shared_raw_dir=str(shared_raw),
        max_rps=args.target_rps,
        target_rps=args.target_rps,
        registry_file=str(registry_path) if registry_path.exists() else None,
        max_single_response_bytes=args.max_body_bytes
    )

    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    signal.signal(signal.SIGALRM, stop_signal)
    signal.setitimer(signal.ITIMER_REAL, max(0.001, end - time.time()))

    # 阶段 1：24h 窗口锁定与复用
    stage = "LOCATE_24H"
    a, b, st, et = engine.locate_window(24.0)
    db = sqlite3.connect(engine.db_path)
    w = db.execute("SELECT target_start_ts, prev_ts, start_ts FROM scan_window_meta WHERE id = 1").fetchone()
    db.close()
    assert w[1] < w[0] <= w[2], f"WINDOW_BOUNDARY_ASSERT_FAILED: {w}"

    # 阶段 2：加速 Swap 日志扫描 (20k 初始 chunk + holes 补全)
    stage = "LOG_SCAN_ACCEL"
    engine.scan_logs(a, b, initial_chunk_size=args.chunk_size)
    remaining_holes = engine.find_scan_holes(a, b)
    assert not remaining_holes, f"UNSCANNED_HOLES_REMAIN: {remaining_holes}"

    # 阶段 3：候选聚合
    stage = "CANDIDATE_AGGREGATE"
    engine.aggregate_candidates()
    engine.emit_snapshot()

    # 阶段 4：先判闭环预审 + 仅针对闭环调用单笔 receipt
    stage = "PRECHECK_AND_RECEIPT_CAPTURE"
    engine.verify_candidates_accelerated()
    engine.emit_snapshot()

    stage = "ACCEL_STAGE_COMPLETE"
    rc = 0

except BaseException as e:
    reason = f"{type(e).__name__}:{str(e)}"
    traceback.print_exc()
    rc = 2

finally:
    try:
        signal.setitimer(signal.ITIMER_REAL, 0)
    except Exception:
        pass

    if engine:
        try:
            engine.emit_snapshot()
        except Exception:
            traceback.print_exc()
        engine.close()

    final = {
        "stage": stage,
        "returncode": rc,
        "reason": reason,
        "time": time.time(),
        "time_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "accelerated_processing_exit_zero": (rc == 0),
        "complete_census_verdict": "PENDING_INDEPENDENT_OFFLINE_ANALYSIS"
    }
    (RUN / "accel-capture-final.json").write_text(json.dumps(final, indent=2))
    (RUN / "accel-capture.exit").write_text(str(rc) + "\n")
    print(json.dumps(final), flush=True)

sys.exit(rc)
