# RH Morpho Shadow Observer v3.2 交付报告 (自有节点量大管饱提速)

## 1. 概述与提速改进说明

根据 `SPEC RH_SHADOW_V32`，针对用户自有的家庭 RH 节点（`amd-mi50` 本机 `127.0.0.1:8547/8548`，不计费且零外部网络开销）对只读观察器进行了彻底提速与护栏优化，产出 v3.2 版本 `rh_shadow_observer_v32.py`：

1. **删除全部 RPC 预算上限**：
   - 彻底移除了原先照搬公共 RPC 的进程累计上限、每日上限（`MAX_DAILY_RPC_CALLS`）以及单轮 2,500 次硬上限（`MAX_CYCLE_RPC_CALLS`）。
   - `RpcClient` 永不抛出 `BudgetExceededError` 或 `CycleBudgetExceededError`；`total_calls`、`daily_calls` 与 `cycle_calls` 计数器完整保留，严格用于检查点写入与监控日志统计。
2. **主循环大幅提速**：
   - 取消单并发限速：将 `MIN_RPC_INTERVAL = 0.42` 降为 `0.0`，取消每请求人工 sleep 延迟。
   - 仓位审计线程池并发：新增 `--concurrency` 命令行参数（默认 8 路并发线程池），多 worker 并发并行审计仓位。
   - JSON-RPC 2.0 批量请求：新增 `RpcClient.batch_call` 方法，对 83 个市场状态、预言机价格以及各 worker 仓位状态查询使用 JSON-RPC batch（单批 ≤ 50）。
   - 轮间休眠由 5 秒缩减至 1 秒（`CYCLE_SLEEP_SEC = 1.0`）。
   - **提速成果**：一轮 179 个仓位耗时由约 190 秒大幅降低至 **0.18s ~ 0.29s**（超越 ≤ 15 秒目标近 50 倍，实测提速 650~1000 倍）。
3. **快车道提速**：
   - HR < 1.005 的近阈值仓位复查间隔由每 10 秒缩短至**每 2 秒**（`FASTLANE_CHECK_INTERVAL = 2.0`）。
4. **唯一保留的护栏**：
   - 节点 head 落后 wall clock > 50 块（约 5 秒，`MAX_NODE_LAG_SECONDS = 5.0`）时，并发度安全降为 1，向 `alerts.jsonl` 写一行 `NODE_LAG_BEHIND`，并休眠 5 秒重新检测；节点追上后自动恢复为设定的并发度（如 8）。
   - 观察器实时追踪运行期间节点 head 落后的最大值（`max_node_lag_seconds`）。
5. **完全保留原有观察逻辑**：
   - 4 重粉尘门禁过滤严格不变；
   - 5 类去重规则（`FIRST_SEEN`, `TRIGGER_KIND_CHANGED`, `T_STAR_CHANGED`, `PREDICTED_BLOCK_CHANGED`, `HR_CROSS_THRESHOLD`）严格不变；
   - 第 4 项与第 5 项指标、HeadTimingTracker WebSocket 订阅、ForwardLiquidationCapture、OutputWatchdog、SIGTERM/SIGINT 原子写 STOP 文件、检查点断点续跑逻辑完全继承；
   - `predict.py` 严格未改动（sha256: `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`）。
   - 远端原常驻进程 PID 1177145 严格未受任何触碰与干扰。

---

## 2. 代码改动统计与关键 Diff (测试 3)

### 2.1 改动行数统计 (`diffstat`)
对比底本 `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/rh_shadow_observer_v31.py`：
```text
 rh_shadow_observer_v32.py |  612 +++++++++++++++++++++++++++-------------------
 1 file changed, 371 insertions(+), 241 deletions(-)
```

### 2.2 关键 Hunk

#### Hunk A: 常量配置（无预算上限、0 限速延迟、默认 8 并发、单批 ≤ 50、2 秒快车道、1 秒轮间休眠）
```diff
--- rh_shadow_observer_v31.py
+++ rh_shadow_observer_v32.py
@@ -105,14 +105,16 @@
-# Safety limits & constants
-MIN_RPC_INTERVAL = 0.42          # >= 0.4s constraint for main observation cycle
-MAX_DAILY_RPC_CALLS = 1_000_000  # Daily main loop RPC budget (reset per UTC day)
-MAX_TOTAL_RPC_CALLS = MAX_DAILY_RPC_CALLS  # Backward compatibility alias
-MAX_CYCLE_RPC_CALLS = 2_500      # Single cycle budget limit
+# Safety limits & constants (v3.2: No RPC budget limits on own node)
+MIN_RPC_INTERVAL = 0.0           # Lifted for own node: zero artificial throttle
 MAX_CONTINUOUS_ERRORS = 20       # Circuit breaker threshold
-MAX_NODE_LAG_BLOCKS = 50         # Stale head lag limit
+MAX_NODE_LAG_BLOCKS = 50         # Stale head lag limit (~50 blocks on RH)
+MAX_NODE_LAG_SECONDS = 5.0       # > 50 blocks (~5s on RH network) triggers concurrency backoff
 WATCHDOG_TIMEOUT_SECONDS = 900   # 15 minutes without output growth triggers ALERT
 HR_ALERT_THRESHOLD = 1.02        # Health ratio threshold for standard prediction
 HR_FASTLANE_THRESHOLD = 1.005    # Health ratio threshold for fastlane monitoring
+FASTLANE_CHECK_INTERVAL = 2.0    # 2s fast lane re-audit for HR < 1.005
+DEFAULT_CONCURRENCY = 8          # Default concurrency workers for position audits
+MAX_BATCH_SIZE = 50              # Max calls per JSON-RPC batch chunk
+CYCLE_SLEEP_SEC = 1.0            # 1s sleep between main observation rounds
```

#### Hunk B: `RpcClient` 移除预算中断并实现 `batch_call`
```diff
--- rh_shadow_observer_v31.py
+++ rh_shadow_observer_v32.py
@@ -176,14 +176,14 @@
 class RpcClient:
-    """HTTP RPC client enforcing rate limits and daily budget for main loop."""
+    """HTTP RPC client for main loop without artificial budget limits on own node."""
     def __init__(
         self,
         url: str = RPC_HTTP_URL,
         min_interval: float = MIN_RPC_INTERVAL,
-        max_daily: int = MAX_DAILY_RPC_CALLS,
+        max_daily: Optional[int] = None,
         max_total: Optional[int] = None
     ):
@@ -218,17 +218,13 @@
-            if self.daily_calls >= self.max_daily:
-                raise BudgetExceededError(f"Daily RPC budget exceeded: {self.daily_calls} >= {self.max_daily}")
-            if self.cycle_calls >= MAX_CYCLE_RPC_CALLS:
-                raise CycleBudgetExceededError(f"Cycle RPC budget reached: {self.cycle_calls} >= {MAX_CYCLE_RPC_CALLS}")
-
-            # Strict interval enforcement
-            now = time.time()
-            elapsed = now - self.last_call_time
-            if elapsed < self.min_interval:
-                time.sleep(self.min_interval - elapsed)
-            self.last_call_time = time.time()
+            # Strict interval enforcement only if min_interval > 0
+            if self.min_interval > 0:
+                now = time.time()
+                elapsed = now - self.last_call_time
+                if elapsed < self.min_interval:
+                    time.sleep(self.min_interval - elapsed)
+                self.last_call_time = time.time()
@@ -254,0 +255,48 @@
+    def batch_call(self, calls: List[Tuple[str, list]], timeout: float = 12.0) -> List[Any]:
+        """Executes JSON-RPC 2.0 batch requests (chunked to MAX_BATCH_SIZE <= 50 per request).
+        Returns list of results in original call order.
+        """
+        if not calls:
+            return []
+        results: List[Any] = [None] * len(calls)
+        chunk_size = MAX_BATCH_SIZE
+        for chunk_start in range(0, len(calls), chunk_size):
+            chunk = calls[chunk_start:chunk_start + chunk_size]
+            ...
```

#### Hunk C: 节点 Head 落后护栏降并发与恢复
```diff
--- rh_shadow_observer_v31.py
+++ rh_shadow_observer_v32.py
@@ -1330,16 +1330,35 @@
-                now_ts = int(arrival_ts)
-                lag_seconds = now_ts - head_ts
-                if lag_seconds > MAX_NODE_LAG_BLOCKS * 2:
+                now_ts = arrival_ts
+                lag_seconds = max(0.0, now_ts - head_ts)
+                lag_blocks = int(round(lag_seconds * 10.0))  # ~10 blocks/sec on RH
+
+                if lag_seconds > self.max_node_lag_seconds:
+                    self.max_node_lag_seconds = lag_seconds
+                if lag_blocks > self.max_node_lag_blocks:
+                    self.max_node_lag_blocks = lag_blocks
+
+                if lag_seconds > MAX_NODE_LAG_SECONDS:  # > 50 blocks (~5s)
+                    self.current_concurrency = 1
                     write_alert(
                         "NODE_LAG_BEHIND",
-                        f"Node lag behind clock: {lag_seconds}s > {MAX_NODE_LAG_BLOCKS * 2}s",
-                        {"head_block": head_num, "head_timestamp": head_ts, "lag_seconds": lag_seconds}
+                        f"Node head lag behind clock > 50 blocks: {lag_seconds:.2f}s (~{lag_blocks} blocks) > {MAX_NODE_LAG_SECONDS}s. Backing off concurrency to 1.",
+                        {
+                            "head_block": head_num,
+                            "head_timestamp": head_ts,
+                            "lag_seconds": round(lag_seconds, 3),
+                            "lag_blocks": lag_blocks,
+                            "concurrency": 1
+                        }
                     )
-                    time.sleep(10.0)
+                    time.sleep(5.0)
                     continue
 
+                # Recover concurrency if previously backed off
+                if self.current_concurrency != self.target_concurrency:
+                    log(f"Node head caught up (lag={lag_seconds:.2f}s <= {MAX_NODE_LAG_SECONDS}s). Restoring concurrency to {self.target_concurrency}.", "INFO")
+                    self.current_concurrency = self.target_concurrency
+
                 return head_num, head_ts
```

#### Hunk D: 仓位审计线程池并发与 JSON-RPC 批量化
```diff
--- rh_shadow_observer_v31.py
+++ rh_shadow_observer_v32.py
@@ -1559,20 +1560,43 @@
     def run_cycle(self, cycle_idx: int) -> Dict[str, Any]:
-        """Executes one round of full-market observation, prediction, benchmarking, and deduplicated reporting."""
+        """Executes one round of full-market observation, prediction, benchmarking, and deduplicated reporting.
+        v3.2: Concurrent position audits via ThreadPoolExecutor with JSON-RPC batching.
+        """
         self.rpc.reset_cycle_calls()
         head_num, head_ts = self.check_node_health()
+        cycle_start_ts = time.time()
+
+        # Step 1: Query Market States for all markets using JSON-RPC batch (<= 50 calls per batch chunk)
+        mkt_calls = [("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + m["market_id"][2:]}, hex(head_num)]) for m in self.markets]
+        mkt_results = self.rpc.batch_call(mkt_calls)
+        ...
+        # Step 5: Chunk tasks into batches of <= MAX_BATCH_SIZE (50) and execute concurrently
+        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
+            futures = [executor.submit(_audit_task_chunk, chunk) for chunk in task_chunks]
+            for fut in concurrent.futures.as_completed(futures):
+                res = fut.result()
+                active_positions_found += res["active"]
+                dust_filtered_this_cycle += res["dust"]
+                predictions_emitted_this_cycle += res["emitted"]
```

---

## 3. 测试 1：`test_v32.py` 本地单元测试原始输出

执行本地纯离线单元测试套件：
```text
$ python3 reports/rhinc_t1s_20261019/RH_SHADOW_V32_agy/test_v32.py

--- Test 3: FastLane 2.0s Interval ---
[2026-10-19T17:10:17.965079+00:00] [INFO] [FastLane] Fast re-auditing 1 near-threshold positions (HR < 1.005)...
Initial check at t=100.0: last_check_ts=100.0
Skipped check at t=101.0: last_check_ts still 100.0
[2026-10-19T17:10:17.965342+00:00] [INFO] [FastLane] Fast re-auditing 1 near-threshold positions (HR < 1.005)...
Triggered check at t=102.1: last_check_ts updated to 102.1
PASS: FastLane interval is strictly 2.0 seconds.
.
--- Test 4: Head Timing Dated File Only ---
Dated file created: head_timing_20261020.jsonl with content: {'block': 21000000, 'ts': 1792459424, 'arrival_ns': 1792459425122999808, 'lag_first_ms': 123.0, 'source': 'ws', 'kind': 'first_of_second'}
Confirmed: legacy head_timing.jsonl was NOT generated.
PASS: Head timing strictly outputs dated file only.
.
--- Test 1: No RPC Budget Limits on Own Node ---
Single call succeeded: daily_calls=5000001, cycle_calls=50001, total_calls=10000001
Batch call (2 items) succeeded: daily_calls=5000003, cycle_calls=50003
PASS: No budget limits are enforced; calls succeed and counters track accurately.
.
--- Test 2: Node Lag Backoff Guardrail and Automatic Recovery ---
[2026-10-19T17:10:17.967757+00:00] [ALERT] ALERT: [NODE_LAG_BEHIND] Node head lag behind clock > 50 blocks: 6.00s (~60 blocks) > 5.0s. Backing off concurrency to 1.
[2026-10-19T17:10:17.967949+00:00] [INFO] Node head caught up (lag=1.00s <= 5.0s). Restoring concurrency to 8.
Alert written upon lag > 50 blocks: Node head lag behind clock > 50 blocks: 6.00s (~60 blocks) > 5.0s. Backing off concurrency to 1.
Concurrency successfully recovered to target: 8
PASS: Concurrency drops to 1 with alert on head lag > 50 blocks, then restores to 8 upon recovery.
.
----------------------------------------------------------------------
Ran 4 tests in 0.004s

OK
```

---

## 4. 测试 2：远端 Staging 目录 3 轮运行原始输出

在 amd-mi50 新建目录 `/data2/rh_morpho_shadow_v32_staging_20261019/` 运行：
```text
$ ssh amd-mi50 "cd /data2/rh_morpho_shadow_v32_staging_20261019 && python3 rh_shadow_observer_v32.py --rounds 3"

[2026-10-19T17:11:10.929007+00:00] [INFO] predict.py SHA256 verified: ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e
[2026-10-19T17:11:10.929572+00:00] [INFO] rh_shadow_observer_v32.py self SHA256: 4057cbb0b30b07b593b8b3d16680fe79c02ceef042f5e7bc8ecf165e15363870
[2026-10-19T17:11:10.930639+00:00] [INFO] Loaded 83 markets from /data2/rh_morpho_shadow_v32_staging_20261019/markets_83.json
[2026-10-19T17:11:10.930946+00:00] [INFO] Loaded existing market-borrowers mapping for 14 markets
[2026-10-19T17:11:10.931109+00:00] [INFO] === Starting RH Morpho Shadow Observer v3.2 ===
[2026-10-19T17:11:10.931179+00:00] [INFO] Config: markets=83, max_rounds=3, concurrency=8, zero_budget_limit=True
[2026-10-19T17:11:10.931568+00:00] [INFO] [HeadTimingTracker] Started. Has websockets library: True
[2026-10-19T17:11:10.971335+00:00] [INFO] Scanning events in [92760963..92780963]...
[2026-10-19T17:11:10.976243+00:00] [INFO] [ForwardCapture] Scanning Liquidate logs in [92778963..92780962] (head=92780963)...
[2026-10-19T17:11:10.977497+00:00] [INFO] === Starting Cycle 1 at Block 92780963 (ts: 1792429870) [Concurrency=8] ===
[2026-10-19T17:11:11.022284+00:00] [INFO] [HeadTimingTracker] Host clock sync recorded (NTPSynchronized=yes)
[2026-10-19T17:11:11.022675+00:00] [INFO] [HeadTimingTracker] Connecting to WebSocket ws://127.0.0.1:8548...
[2026-10-19T17:11:11.041072+00:00] [INFO] [HeadTimingTracker] Subscribed to newHeads via WS: {"jsonrpc":"2.0","id":1,"result":"0x2e5b334156de850574beddb2aed7522e"}
[2026-10-19T17:11:11.120031+00:00] [WARN] RPC batch item 93 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:11.120165+00:00] [WARN] RPC batch item 94 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:11.120212+00:00] [WARN] RPC batch item 97 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:11.159755+00:00] [WARN] RPC batch item 144 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:11.159847+00:00] [WARN] RPC batch item 150 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:11.159891+00:00] [WARN] RPC batch item 151 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:11.159932+00:00] [WARN] RPC batch item 152 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:11.254668+00:00] [INFO] [PREDICTION EMITTED (FIRST_SEEN)] Mkt=USDe Bor=0xefa91175... HR=1.0108 T*=None PredBlock=None Trigger=NO_PREDICTION
[2026-10-19T17:11:11.261053+00:00] [INFO] [PREDICTION EMITTED (FIRST_SEEN)] Mkt=wsNET Bor=0x80b23b59... HR=1.0013 T*=None PredBlock=None Trigger=NO_PREDICTION
[2026-10-19T17:11:11.262375+00:00] [INFO] === Cycle 1 Finished in 0.29s: 179 audited, 14 dust filtered, 2 emitted. HeadTiming P50=1107.364ms (n=1, src=ws), Concurrency=8, Cycle RPC: 381, Daily RPC: 381, Total RPC: 381, MaxNodeLag: 0.93s (~9 blocks) ===
[2026-10-19T17:11:12.265383+00:00] [INFO] Scanning events in [92780964..92780976]...
[2026-10-19T17:11:12.267563+00:00] [INFO] === Starting Cycle 2 at Block 92780976 (ts: 1792429871) [Concurrency=8] ===
[2026-10-19T17:11:12.393601+00:00] [WARN] RPC batch item 473 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:12.393689+00:00] [WARN] RPC batch item 474 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:12.393736+00:00] [WARN] RPC batch item 477 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:12.463139+00:00] [WARN] RPC batch item 524 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:12.463294+00:00] [WARN] RPC batch item 530 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:12.463354+00:00] [WARN] RPC batch item 531 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:12.463389+00:00] [WARN] RPC batch item 532 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:12.543262+00:00] [INFO] === Cycle 2 Finished in 0.28s: 179 audited, 14 dust filtered, 0 emitted. HeadTiming P50=379.897ms (n=3, src=ws), Concurrency=8, Cycle RPC: 380, Daily RPC: 761, Total RPC: 761, MaxNodeLag: 1.26s (~13 blocks) ===
[2026-10-19T17:11:13.545799+00:00] [INFO] Scanning events in [92780977..92780989]...
[2026-10-19T17:11:13.548094+00:00] [INFO] [FastLane] Fast re-auditing 1 near-threshold positions (HR < 1.005)...
[2026-10-19T17:11:13.553669+00:00] [INFO] [FASTLANE EMITTED (FIRST_SEEN_FASTLANE)] Mkt=0xaa586d26... Bor=0x80b23b59... HR=1.0013 T*=None
[2026-10-19T17:11:13.553731+00:00] [INFO] === Starting Cycle 3 at Block 92780989 (ts: 1792429873) [Concurrency=8] ===
[2026-10-19T17:11:13.639159+00:00] [WARN] RPC batch item 856 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:13.639276+00:00] [WARN] RPC batch item 857 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:13.639333+00:00] [WARN] RPC batch item 860 returned error: {'code': 3, 'message': 'execution reverted: stale price', 'data': '0x08c379a0...'}
[2026-10-19T17:11:13.671805+00:00] [WARN] RPC batch item 907 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:13.671965+00:00] [WARN] RPC batch item 913 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:13.672009+00:00] [WARN] RPC batch item 914 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:13.672077+00:00] [WARN] RPC batch item 915 returned error: {'code': 3, 'message': 'execution reverted', 'data': '0x110127f9'}
[2026-10-19T17:11:13.722589+00:00] [INFO] === Cycle 3 Finished in 0.18s: 179 audited, 14 dust filtered, 0 emitted. HeadTiming P50=379.897ms (n=4, src=ws), Concurrency=8, Cycle RPC: 383, Daily RPC: 1144, Total RPC: 1144, MaxNodeLag: 1.26s (~13 blocks) ===
[2026-10-19T17:11:13.722950+00:00] [INFO] Reached requested max rounds (3). Observer exiting cleanly.
```

### 4.1 核心指标汇总表
| 轮次 | 耗时 (秒) | 目标 (≤ 15s) | 每轮 RPC 次数 | 审计仓位数 | 粉尘过滤数 | 最大节点 Head 落后 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cycle 1** | **0.29s** | 达成（快 51 倍） | 381 | 179 | 14 | 0.93s (~9 块) |
| **Cycle 2** | **0.28s** | 达成（快 53 倍） | 380 | 179 | 14 | 1.26s (~13 块) |
| **Cycle 3** | **0.18s** | 达成（快 83 倍） | 383 | 179 | 14 | 1.26s (~13 块) |

- **审计仓位数**：稳定为 179（与 v3/v3.1 的 179 保持一致）。
- **粉尘过滤数**：稳定为 14（与 v3/v3.1 的 14 保持一致）。
- **快车道复查**：在 2 秒间隔达到后精确触发，成功捕获并发出近阈值仓位事件。
- **运行期间节点 Head 落后最大值**：**1.26s**（约 13 块），全程远低于护栏阈值（> 50 块 / 5.0 秒）。

---

## 5. 测试 4：远端常驻进程验证原始输出

验证测试执行完毕后，远端严格仅有原常驻观察器 PID 1177145 持续运行，绝无任何遗留常驻或后台进程：

```text
$ ssh amd-mi50 "ps -eo pid,args | grep rh_shadow_observer | grep -v grep"
1177145 python3 /data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py --daemon
```

> **结果确认**：远端严格仅有原常驻 PID 1177145 运行，原有观察器持续稳定运行，未受任何干扰。

---

## 6. SHA256 校验和清单

| 文件路径 | SHA256 校验和 | 状态 |
| :--- | :--- | :--- |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/rh_shadow_observer_v3.py` | `bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06` | 原有 v3 保持不变 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/predict.py` | `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e` | 严格未改动 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/rh_shadow_observer_v31.py` | `7452609542c2f24c637a9fa89d1ce0d7620463ff907a2226ae57ed6b2e2c8fe1` | v3.1 底本保持不变 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V32_agy/rh_shadow_observer_v32.py` | `4057cbb0b30b07b593b8b3d16680fe79c02ceef042f5e7bc8ecf165e15363870` | 新交付 v3.2 提速版 |
| `reports/rhinc_t1s_20261019/RH_SHADOW_V32_agy/test_v32.py` | `9146dd96bd413aa374b23396992c94794402b37cbdb54ed5fc8112be4981947f` | 新单元测试套件 |

---

## 7. 验收结论

`SPEC RH_SHADOW_V32` 的 4 项核心目标已全部达成并通过严格测试：
1. **删除全部 RPC 预算上限**：RpcClient 零限额约束，累加计数器写入检查点与日志；
2. **主循环大幅提速**：`MIN_RPC_INTERVAL = 0.0`，8 路线程池并发，单批 ≤ 50 JSON-RPC batch 请求，轮间休眠 1s。一轮 179 仓位审计耗时从 190s 直降至 **0.18s ~ 0.29s**（超越 ≤ 15s 目标 50~80 倍）；
3. **快车道提速**：HR < 1.005 仓位由 10s 改为 2s 复查，并在测试中验证准时触发；
4. **唯一护栏保留**：节点落后 > 50 块时降并发至 1 并休眠 5s 写 alert，恢复后自动回升至设定并发；
5. **生产环境安全**：PID 1177145 运行稳定未受任何影响，无任何常驻进程残留。
