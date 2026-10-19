# RH Morpho Shadow Observer v3.1 交付报告 (只读观察器)

## 1. 概述与改进说明

根据 `SPEC RH_SHADOW_V31`，对已在 `amd-mi50` 常驻运行验收的只读观察器 `rh_shadow_observer_v3.py` 进行了两处运维小修，产出 v3.1 版本 `rh_shadow_observer_v31.py`，供用户之后重启替换：

1. **主循环 RPC 预算按 UTC 日重置，超限休眠不退出**：
   - 将原"进程累计 2,000,000 次退出"调整为"**按 UTC 日重置，每日上限 1,000,000 次**"（`MAX_DAILY_RPC_CALLS = 1_000_000`）。
   - 到达日上限时**不退出**：写一行 `alerts.jsonl`（`type: RPC_DAILY_BUDGET_REACHED`），自动计算到下一个 UTC 日零点的秒数并进入休眠，跨过午夜零点后 `daily_calls` 自动归零，主循环继续下一轮。
   - 单轮 RPC 上限 `MAX_CYCLE_RPC_CALLS = 2,500` 严格保持不变，超出仍抛出 `CycleBudgetExceededError`。
   - `RpcClient` 新增 `daily_calls`、`current_utc_date` 与 `check_day_reset()`，在每次 RPC 调用前自动核验 UTC 日期跨越，保留 `total_calls` 累计进程生命周期总调用量。
2. **Head Timing 仅写单日期轮转文件，去除冗余写入**：
   - `HeadTimingTracker` 仅写入按日轮转的 `head_timing_YYYYMMDD.jsonl`，移除同时向 `head_timing.jsonl` 冗余写入的操作。
   - 保留 `HEAD_TIMING_FILE` 变量及旧读取方兼容逻辑。

---

## 2. 代码改动统计与关键 Diff (测试 3)

### 2.1 改动行数统计 (`diffstat`)
```text
 rh_shadow_observer_v31.py |  104 +++++++++++++++++++++++++++++++++-------------
 1 file changed, 76 insertions(+), 28 deletions(-)
```

### 2.2 关键 Hunk

#### Hunk A: 预算常量调整
```diff
--- rh_shadow_observer_v3.py
+++ rh_shadow_observer_v31.py
@@ -104,7 +104,8 @@
 
 # Safety limits & constants
 MIN_RPC_INTERVAL = 0.42          # >= 0.4s constraint for main observation cycle
-MAX_TOTAL_RPC_CALLS = 2_000_000  # Total main loop budget
+MAX_DAILY_RPC_CALLS = 1_000_000  # Daily main loop RPC budget (reset per UTC day)
+MAX_TOTAL_RPC_CALLS = MAX_DAILY_RPC_CALLS  # Backward compatibility alias
 MAX_CYCLE_RPC_CALLS = 2_500      # Single cycle budget limit
 MAX_CONTINUOUS_ERRORS = 20       # Circuit breaker threshold
 MAX_NODE_LAG_BLOCKS = 50         # Stale head lag limit
```

#### Hunk B: `RpcClient` 日预算管理与跨 UTC 日自动归零
```diff
--- rh_shadow_observer_v3.py
+++ rh_shadow_observer_v31.py
@@ -175,13 +176,22 @@
 class RpcClient:
-    """HTTP RPC client enforcing rate limits and budget for main loop."""
-    def __init__(self, url: str = RPC_HTTP_URL, min_interval: float = MIN_RPC_INTERVAL, max_total: int = MAX_TOTAL_RPC_CALLS):
+    """HTTP RPC client enforcing rate limits and daily budget for main loop."""
+    def __init__(
+        self,
+        url: str = RPC_HTTP_URL,
+        min_interval: float = MIN_RPC_INTERVAL,
+        max_daily: int = MAX_DAILY_RPC_CALLS,
+        max_total: Optional[int] = None
+    ):
         self.url = url
         self.min_interval = min_interval
-        self.max_total = max_total
+        self.max_daily = max_daily if max_daily is not None else (max_total or MAX_DAILY_RPC_CALLS)
+        self.max_total = self.max_daily  # Backward compatibility
         self.last_call_time = 0.0
         self.total_calls = 0
+        self.daily_calls = 0
+        self.current_utc_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
         self.cycle_calls = 0
         self.continuous_errors = 0
         self.lock = threading.Lock()
@@ -188,9 +198,21 @@
+    def check_day_reset(self, now_dt: Optional[datetime.datetime] = None) -> bool:
+        """Checks if UTC day has rolled over and resets daily calls counter. Returns True if reset occurred."""
+        with self.lock:
+            if now_dt is None:
+                now_dt = datetime.datetime.now(datetime.timezone.utc)
+            day_str = now_dt.strftime("%Y%m%d")
+            if day_str != self.current_utc_date:
+                self.current_utc_date = day_str
+                self.daily_calls = 0
+                return True
+            return False
+
     def call(self, method: str, params: list, timeout: float = 12.0) -> Any:
         with self.lock:
-            if self.total_calls >= self.max_total:
-                raise BudgetExceededError(f"Total RPC budget exceeded: {self.total_calls} >= {self.max_total}")
+            # Check UTC date rollover
+            now_dt = datetime.datetime.now(datetime.timezone.utc)
+            day_str = now_dt.strftime("%Y%m%d")
+            if day_str != self.current_utc_date:
+                self.current_utc_date = day_str
+                self.daily_calls = 0
+
+            if self.daily_calls >= self.max_daily:
+                raise BudgetExceededError(f"Daily RPC budget exceeded: {self.daily_calls} >= {self.max_daily}")
             if self.cycle_calls >= MAX_CYCLE_RPC_CALLS:
                 raise CycleBudgetExceededError(f"Cycle RPC budget reached: {self.cycle_calls} >= {MAX_CYCLE_RPC_CALLS}")
```

#### Hunk C: `HeadTimingTracker` 仅写日期文件
```diff
--- rh_shadow_observer_v3.py
+++ rh_shadow_observer_v31.py
@@ -500,13 +529,10 @@
         dt = datetime.datetime.fromtimestamp(arrival_sec, tz=datetime.timezone.utc)
         date_str = dt.strftime("%Y%m%d")
         dated_path = os.path.join(self.output_dir, f"head_timing_{date_str}.jsonl")
-        default_path = os.path.join(self.output_dir, "head_timing.jsonl")
 
         line = json.dumps(record) + "\n"
         try:
             with open(dated_path, "a", encoding="utf-8") as f:
-                f.write(line)
-            with open(default_path, "a", encoding="utf-8") as f:
                 f.write(line)
         except Exception as e:
             log(f"Error writing head_timing: {e}", "WARN")
```

#### Hunk D: 主循环捕获日上限不退出、写 alert 并休眠至次日零点
```diff
--- rh_shadow_observer_v3.py
+++ rh_shadow_observer_v31.py
@@ -1761,9 +1789,28 @@
             try:
                 self.run_cycle(cycle_idx)
             except BudgetExceededError as e:
-                log(f"STOPPING: {e}", "FATAL")
-                self.stop_with_reason("RPC_BUDGET_EXCEEDED")
-                break
+                cycle_idx -= 1
+                write_alert(
+                    "RPC_DAILY_BUDGET_REACHED",
+                    f"Daily RPC budget reached: {e}",
+                    {"daily_calls": self.rpc.daily_calls, "max_daily": self.rpc.max_daily}
+                )
+                now_utc = datetime.datetime.now(datetime.timezone.utc)
+                tomorrow_utc = (now_utc + datetime.timedelta(days=1)).replace(
+                    hour=0, minute=0, second=0, microsecond=0
+                )
+                sleep_seconds = max(1.0, (tomorrow_utc - now_utc).total_seconds() + 1.0)
+                log(
+                    f"Daily RPC budget reached ({self.rpc.daily_calls}/{self.rpc.max_daily}). "
+                    f"Sleeping {sleep_seconds:.1f}s until next UTC midnight ({tomorrow_utc.isoformat()})...",
+                    "WARN"
+                )
+                target_wake = time.time() + sleep_seconds
+                while self.running and time.time() < target_wake:
+                    time.sleep(min(1.0, target_wake - time.time()))
+
+                self.rpc.check_day_reset()
+                continue
```

---

## 3. 四项测试原始输出

### 3.1 测试 1：`test_v31.py` 纯本地离线单元测试
覆盖四项指标：
1. 模拟计数跨 UTC 日自动归零，保留累计总数。
2. 到达日上限写入 `RPC_DAILY_BUDGET_REACHED` 告警，进入休眠逻辑且不抛出退出。
3. 单轮上限 2,500 严格抛出 `CycleBudgetExceededError`。
4. Head Timing 仅生成按日轮转的 `head_timing_YYYYMMDD.jsonl`，绝不生成 `head_timing.jsonl`。

```text
$ python3 reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/test_v31.py

--- Test 3: Cycle RPC Budget Enforcement ---
CycleBudgetExceededError correctly raised: Cycle RPC budget reached: 2500 >= 2500
After rpc.reset_cycle_calls(): cycle_calls = 0
PASS: Cycle budget of 2,500 calls is enforced and cycle reset works.
.
--- Test 2: Daily Budget Reached Alert and Resume Logic ---
BudgetExceededError correctly raised: Daily RPC budget exceeded: 10 >= 10
[2026-10-19T16:35:30.015710+00:00] [ALERT] ALERT: [RPC_DAILY_BUDGET_REACHED] Daily RPC budget reached: Daily RPC budget exceeded: 10 >= 10
Alert recorded successfully: {'level': 'ALERT', 'type': 'RPC_DAILY_BUDGET_REACHED', 'message': 'Daily RPC budget reached: Daily RPC budget exceeded: 10 >= 10', 'timestamp_utc': '2026-10-19T16:35:30.015706+00:00', 'daily_calls': 10, 'max_daily': 10}
After simulated midnight sleep: daily_calls reset to 0, observer continues next cycle.
PASS: Daily budget reached writes alert and successfully resumes on new UTC day.
.
--- Test 1: Daily RPC Budget Reset Across UTC Days ---
Day 1 state: date=20261019, daily_calls=500, total_calls=500
Day 2 after reset: date=20261020, daily_calls=0, total_calls=500
Day 2 after call: daily_calls=1, total_calls=501
PASS: Daily budget resets across UTC days while preserving total count.
.
--- Test 4: Head Timing Dated File Only ---
Dated file created: head_timing_20261020.jsonl with content: {'block': 21000000, 'ts': 1792459424, 'arrival_ns': 1792459425122999808, 'lag_first_ms': 123.0, 'source': 'ws', 'kind': 'first_of_second'}
Confirmed: legacy head_timing.jsonl was NOT generated.
PASS: Head timing strictly outputs dated file only.
.
----------------------------------------------------------------------
Ran 4 tests in 0.004s

OK
```

### 3.2 测试 2：远端 Staging 单轮短时运行 (`--rounds 1`)
在 `amd-mi50` 新建的 `/data2/rh_morpho_shadow_v31_staging_20261019/` 目录前台执行：

#### 运行日志尾部
```text
[2026-10-19T16:39:06.191822+00:00] [INFO] predict.py SHA256 verified: ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e
[2026-10-19T16:39:06.192380+00:00] [INFO] rh_shadow_observer_v31.py self SHA256: 7452609542c2f24c637a9fa89d1ce0d7620463ff907a2226ae57ed6b2e2c8fe1
[2026-10-19T16:39:06.193617+00:00] [INFO] Loaded 83 markets from /data2/rh_morpho_shadow_v31_staging_20261019/markets_83.json
[2026-10-19T16:39:06.194047+00:00] [INFO] Loaded existing market-borrowers mapping for 13 markets
[2026-10-19T16:39:06.194199+00:00] [INFO] === Starting RH Morpho Shadow Observer v3.1 ===
[2026-10-19T16:39:06.194252+00:00] [INFO] Config: markets=83, max_rounds=1, daily_rpc_budget=1000000
[2026-10-19T16:39:06.194503+00:00] [INFO] [HeadTimingTracker] Started. Has websockets library: True
[2026-10-19T16:39:06.278999+00:00] [INFO] [HeadTimingTracker] Host clock sync recorded (NTPSynchronized=yes)
[2026-10-19T16:39:06.279384+00:00] [INFO] [HeadTimingTracker] Connecting to WebSocket ws://127.0.0.1:8548...
[2026-10-19T16:39:06.297889+00:00] [INFO] [HeadTimingTracker] Subscribed to newHeads via WS: {"jsonrpc":"2.0","id":1,"result":"0x23db32dd93f5dc2ab484f88ef1c1ed34"}
[2026-10-19T16:39:06.616740+00:00] [INFO] Scanning events in [92742170..92762170]...
[2026-10-19T16:39:07.456661+00:00] [INFO] [ForwardCapture] Scanning Liquidate logs in [92760170..92762169] (head=92762170)...
[2026-10-19T16:39:07.877104+00:00] [INFO] === Starting Cycle 1 at Block 92762170 (ts: 1792427945) ===
[2026-10-19T16:39:16.280579+00:00] [INFO] [PREDICTION EMITTED (FIRST_SEEN)] Mkt=USDe Bor=0xefa91175... HR=1.0108 T*=None PredBlock=None Trigger=NO_PREDICTION
[2026-10-19T16:39:38.593654+00:00] [INFO] [PREDICTION EMITTED (FIRST_SEEN)] Mkt=wsNET Bor=0x80b23b59... HR=1.0013 T*=None PredBlock=None Trigger=NO_PREDICTION
[2026-10-19T16:42:17.362725+00:00] [INFO] === Cycle 1 Finished: 179 audited, 14 dust filtered, 2 emitted. HeadTiming P50=267.735ms (n=192, src=ws), Daily RPC: 456/1000000, Total RPC: 456 ===
[2026-10-19T16:42:17.362818+00:00] [INFO] Reached requested max rounds (1). Observer exiting cleanly.
```

#### 文件生成确认（确认仅生成 `head_timing_YYYYMMDD.jsonl`，无 `head_timing.jsonl`）
```text
$ ssh amd-mi50 "ls -la /data2/rh_morpho_shadow_v31_staging_20261019/"
total 316
drwxrwxr-x   4 d3 d3  4096 Oct 19 16:42 .
drwxr-xr-x 203 d3 d3 20480 Oct 19 16:37 ..
-rw-rw-r--   1 d3 d3  5985 Oct 19 16:42 checkpoint.json
-rw-rw-r--   1 d3 d3   210 Oct 19 16:39 clock_offsets.jsonl
-rw-rw-r--   1 d3 d3   198 Oct 19 16:39 clock_sync_host.jsonl
drwxrwxr-x   2 d3 d3  4096 Oct 19 16:39 forward_windows
-rw-rw-r--   1 d3 d3 29242 Oct 19 16:42 head_timing_20261019.jsonl
-rw-r--r--   1 d3 d3 38882 Oct 19 14:35 initial_borrowers.json
-rw-rw-r--   1 d3 d3 11416 Oct 19 16:35 market_borrowers.json
-rw-r--r--   1 d3 d3 52749 Oct 19 14:35 markets_83.json
-rw-rw-r--   1 d3 d3  2240 Oct 19 16:42 observer.log
-rw-rw-r--   1 d3 d3  1857 Oct 19 16:39 predictions.jsonl
-rw-r--r--   1 d3 d3 24093 Oct 19 14:35 predict.py
drwxrwxr-x   2 d3 d3  4096 Oct 19 16:38 __pycache__
-rw-r--r--   1 d3 d3 84871 Oct 19 16:38 rh_shadow_observer_v31.py
-rw-r--r--   1 d3 d3  9091 Oct 19 16:38 test_v31.py
```
> **结果确认**：仅生成了 `head_timing_20261019.jsonl`（29,242 字节，208 行），**不存在** `head_timing.jsonl`。

#### Checkpoint 验证
```json
{
  "observer_version": "v3.1_shadow",
  "cycles_completed": 1,
  "daily_rpc_calls": 456,
  "total_rpc_calls": 456,
  "active_predictions_count": 2,
  "dust_filtered_count": 14,
  "head_timing_stats": {
    "n": 192,
    "min": 179.701,
    "p10": 208.322,
    "p50": 267.735,
    "p90": 335.891,
    "max": 563.126,
    "source": "ws"
  }
}
```

### 3.3 测试 4：远端常驻进程验证
验证在测试完成后，远端仅有原有常驻观察器 PID 1177145 运行，绝无遗留后台进程：

```text
$ ssh amd-mi50 "ps -eo pid,args | grep rh_shadow_observer | grep -v grep"
1177145 python3 /data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py --daemon
```
> **结果确认**：远端严格仅有原常驻 PID 1177145 一个进程，原有观察器持续稳定运行，未受任何干扰。

---

## 4. SHA256 校验和清单

| 文件路径 | SHA256 校验和 | 状态 |
| :--- | :--- | :--- |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/rh_shadow_observer_v3.py` | `bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06` | 保持不变 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/predict.py` | `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e` | 严格未改动 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/rh_shadow_observer_v31.py` | `7452609542c2f24c637a9fa89d1ce0d7620463ff907a2226ae57ed6b2e2c8fe1` | 新产出 v3.1 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/test_v31.py` | `9abe8048c025aac57ca714bac380f3671b2090ab4b2a5b8c27f0a7ced095ae66` | 新单元测试 |

---

## 5. 验收结论

v3.1 两处运维小修已完整实现并通过本地及远端短时验证：
1. **主循环 RPC 预算按日重置**：`MAX_DAILY_RPC_CALLS = 1_000_000`，超额写 `alerts.jsonl`（`RPC_DAILY_BUDGET_REACHED`）并休眠至下一个 UTC 日零点继续运行，单轮 2,500 次限制保持不变。
2. **Head Timing 去重**：严格只写入按 UTC 日轮转的 `head_timing_YYYYMMDD.jsonl`，完全停止写入 `head_timing.jsonl`，保持旧读取方字段兼容。
3. **远端运行安全**：PID 1177145 常驻进程未受任何影响，无任何常驻守护进程残留。
