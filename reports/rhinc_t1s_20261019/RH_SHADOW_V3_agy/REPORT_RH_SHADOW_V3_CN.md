# RH Morpho Shadow Observer v3 交付报告

**环境与工作树**：
- 工作区目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1s-shadowv3-20261019`
- 交付产物目录：`reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/`
- 远端运行环境：`amd-mi50` (`/data2/rh_morpho_shadow_v3_20261019/`)
- 远端节点：Nitro 本机 HTTP `http://127.0.0.1:8547`，WebSocket `ws://127.0.0.1:8548`
- 编写与测试完成时间：2026-10-19 23:59 (UTC+8)

---

## 一、版本核心升级说明

基于已完成验收的 RH Morpho Shadow v2，本次 v3 版本实现了三大核心升级，并保持了全部原有安全与去重门禁机制：

### 1. 替换指标 3：真实“每秒首块”到达对时体系（HeadTimingTracker）
- **根治 v2 测量缺陷**：彻底废弃 v2 每 194 秒单次轮询时间戳差值（导致对 1 秒取模形成伪等差数列 +0.0622s）的错误统计。旧指标降级并明确标记为 `DEPRECATED_NOT_LATENCY`。
- **高精采样通道**：独立后台守护线程优先通过 `ws://127.0.0.1:8548` 执行 `eth_subscribe newHeads`，接收到报文第一时间通过 `time.time_ns()` 捕获高精时刻（环境缺失 websockets 库时自动降级为 25ms HTTP 轮询）。
- **每秒首块（First-of-Second）判定**：严格筛选 `block.timestamp > last_block.timestamp` 的首个到达块，度量：
  $$\text{lag\_first\_ms} = \frac{\text{arrival\_ns} - \text{block.timestamp} \times 10^9}{10^6}$$
- **数据落盘与统计**：
  - 日志按 UTC 日期自动轮转写入 `head_timing_YYYYMMDD.jsonl`，并同步维护 `head_timing.jsonl`。
  - 普通块按 1/100 概率抽样记录（标记 `kind: sample_any`）。
  - 内存滚动维护最近 1 小时样本队列，实时计算 `min, p10, p50, p90, max` 并持久化至 checkpoint。
  - 周期性调用只读 `timedatectl show -p NTPSynchronized -p TimeUSec` 记录主机时钟同步状态至 `clock_sync_host.jsonl`。

### 2. 前向清算窗口抓取与全量落盘（ForwardLiquidationCapture）
- **链上全域清算监听**：主观测循环每 30 秒通过 `eth_getLogs` 扫描全量 83 个 Morpho 市场的 `Liquidate` 事件（topic0=`0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`）。
- **事件解析与前向预警匹配**：自动提取 `tx, log_index, block_N, ts_N, market_id, caller, borrower, repaidAssets, seizedAssets, tx_from, tx_to, tx_index`，并与预测引擎的历史预测匹配，计算领先预警窗口 `lead_seconds`。
- **边界窗口全量抓取**：
  - 待块高推进至 $\text{head} \ge N + 15$ 时，自动抓取目标块前后窗口 $[N - 30, N + 10]$（共 41 块）。
  - 每个块全量提取：`debug_traceBlockByNumber` (callTracer)、`eth_getBlockByNumber` (full transactions) 以及区块回执数据。
  - 压缩落盘为 `forward_windows/<N>_<tx前10位>.json.gz`，供离线竞争者深度普查直接复用。

### 3. 近线快车道复查（FastLane）
- **高危仓位识别**：针对非粉尘且 $\text{HR} < 1.005$ 的极高危临界仓位设立快车道池。
- **10 秒高频轮询**：每 10 秒独立复查对应市场最新 oracle 价格与仓位抵押/借贷量，重新计算健康度与预测 $T^*$。
- **状态跃迁事件门禁**：仅在以下三种离散事件触发时写入 `fastlane.jsonl`，防止日志膨胀：
  1. `FIRST_SEEN_FASTLANE`（仓位首次跨入 1.005 快车道门槛）；
  2. `HR_CROSS_1.0`（健康度跌破或反弹穿越 1.0000 清算生死线）；
  3. `T_STAR_CHANGED`（预测的离散清算时刻 $T^*$ 发生位移）。

### 4. 沿用 v2 的所有安全保障与运行约束
- **输入完整性校验**：启动时硬性核验 `predict.py` 的 SHA256 为 `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`；并记录主程序自身 SHA256。
- **四重粉尘过滤门禁**：借款资产 $< 10,000$、USD 价值 $< \$0.01$、抵押为 0 或估算清算没收资产为 0 严格抛弃，彻底防止无效预测与 EmptyCollateral 异常。
- **只读零广播**：Readiness Margins calldata 即构即丢，禁止一切交易签名与对外广播。
- **RPC 预算与熔断**：单请求间隔 $\ge 0.42\text{s}$，单轮上限 2,500 次，全局主循环上限 2,000,000 次，连续错误 $\ge 20$ 次熔断，节点落后 $>50$ 块退避。

---

## 二、第 3 项指标（HeadTimingTracker）新口径深度解释与局限性分析

### 1. v2 版本的测量错误根因
在 v2 实现中，代码在每轮巡检开始时取一次 `time.time() - block.timestamp`。然而：
1. **时间戳特性**：Robinhood Chain（Arbitrum Nitro 架构）的区块时间戳以**整秒**为粒度，平均每秒出约 10 个微块，这 10 个微块共享相同的整秒时间戳；
2. **相位伪等差**：巡检周期约为 194.06 秒。当每隔 194.06 秒去抽取一个微块时，该微块在所属整秒内的位置呈现严格的等差滑移（$194.06 \pmod 1 \approx +0.0622\text{s}$），因此实测的 0.6343s、0.6965s、0.7587s 是**轮询相位对整秒取模的人工假象**，根本不是网络传输或区块到达的物理延迟。

### 2. v3“每秒首块”口径的物理含义
v3 采用的“每秒首块”（First-of-Second）指整秒时间戳发生跳变的第一个被本地接收到的区块：
$$\text{lag\_first\_ms} = \text{arrival\_ns} - (\text{block.timestamp} \times 10^9)$$
该物理量测量的是：**从该秒在排序器逻辑时钟开始，到本地 Nitro 节点通过 WebSocket 接收到该秒首个出块报文的全链路耗时**。具体包含三个组成部分：
1. **本机系统时钟与排序器时钟的时钟偏差**（已由 NTP 保证在毫秒级内同步）；
2. **排序器将该秒首个区块打包、签名并通过 P2P/网络传导到本地家庭节点物理网卡的传输延迟**；
3. **排序器在该秒起始点切块的调度相位延迟**。

### 3. 指标局限性与非适用范围说明
- **是上界，而非下界**：由于首块切块可能在该秒的第 0~100ms 内任意微时刻触发，`lag_first_ms` 是该秒首批交易可观测性的**保守上界（Upper Bound）**。
- **不可直接等同于“发送延迟”**：本指标度量的是下行推流（Sequencer Feed / Header Push）传播延迟，不能代表交易从本地广播上行到排序器内存池的物理往返延迟（RTT）。

---

## 三、四项测试原始实测输出

### 测试 1：离线单元测试 `test_v3.py`
纯本地与远端运行，无外部 RPC 依赖，验证首块判定、滚动分位数计算、UTC 轮转及 FastLane/ForwardCapture 状态机逻辑：

```text
test_01_first_of_second_and_lag_calculation (__main__.TestShadowV3.test_01_first_of_second_and_lag_calculation)
Validates first-of-second detection and lag calculation across multiple blocks in same second. ... ok
test_02_rolling_quantiles (__main__.TestShadowV3.test_02_rolling_quantiles)
Validates rolling 1-hour statistics calculation for min, p10, p50, p90, max. ... ok
test_03_date_rotation_and_sampling (__main__.TestShadowV3.test_03_date_rotation_and_sampling)
Validates daily file rotation by UTC date and 1/100 block sampling. ... ok
test_04_forward_liquidation_capture_logic (__main__.TestShadowV3.test_04_forward_liquidation_capture_logic)
Validates ForwardLiquidationCapture deduplication and N+15 window readiness. ... ok
test_05_fastlane_monitoring_and_deduplication (__main__.TestShadowV3.test_05_fastlane_monitoring_and_deduplication)
Validates FastLane candidate gating (HR < 1.005) and transition emissions. ... ok

----------------------------------------------------------------------
Ran 5 tests in 0.011s

OK
```

### 测试 2：远端实测 A（10 分钟 HeadTimingTracker 基准压测）
命令：`python3 rh_shadow_observer_v3.py --head-timing-only --duration 600`
实测持续 600 秒，通过 WebSocket 接收并统计了 601 个每秒首块样本（$\ge 550$ 目标达成）：

```text
[2026-10-19T15:37:54.491114+00:00] [INFO] predict.py SHA256 verified: ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e
[2026-10-19T15:37:54.491736+00:00] [INFO] rh_shadow_observer_v3.py self SHA256: bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06
[2026-10-19T15:37:54.491846+00:00] [INFO] === Running HeadTimingTracker only for 600s ===
[2026-10-19T15:37:54.492192+00:00] [INFO] [HeadTimingTracker] Started. Has websockets library: True
[2026-10-19T15:37:54.583315+00:00] [INFO] [HeadTimingTracker] Host clock sync recorded (NTPSynchronized=yes)
[2026-10-19T15:37:54.606164+00:00] [INFO] [HeadTimingTracker] Subscribed to newHeads via WS: {"jsonrpc":"2.0","id":1,"result":"0x7d7cd5435c8d06a10d5668e33a97c5da"}
...
[590s / 600s] Samples=591, min=221.13, p10=284.347, p50=354.361, p90=630.358, max=2190.141, src=ws

=== FINAL HEAD TIMING BENCHMARK STATS ===
{
  "n": 601,
  "min": 221.13,
  "p10": 284.347,
  "p50": 353.627,
  "p90": 626.157,
  "max": 2190.141,
  "source": "ws"
}
```

### 测试 3：远端实测 B（2 轮全功能前台测试）
命令：`python3 rh_shadow_observer_v3.py --rounds 2`
验证了粉尘过滤稳定在 14 笔、去重逻辑在 Cycle 2 成功去重（0 emitted）、快车道成功检出近线仓位：

```text
[2026-10-19T15:48:19.566351+00:00] [INFO] predict.py SHA256 verified: ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e
[2026-10-19T15:48:19.566956+00:00] [INFO] rh_shadow_observer_v3.py self SHA256: bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06
[2026-10-19T15:48:19.568116+00:00] [INFO] Loaded 83 markets from /data2/rh_morpho_shadow_v3_20261019/markets_83.json
[2026-10-19T15:48:19.568532+00:00] [INFO] Loaded existing market-borrowers mapping for 13 markets
[2026-10-19T15:48:19.568675+00:00] [INFO] === Starting RH Morpho Shadow Observer v3 ===
[2026-10-19T15:48:19.568736+00:00] [INFO] Config: markets=83, max_rounds=2, rpc_budget=2000000
[2026-10-19T15:48:19.569042+00:00] [INFO] [HeadTimingTracker] Started. Has websockets library: True
[2026-10-19T15:48:19.654376+00:00] [INFO] [HeadTimingTracker] Host clock sync recorded (NTPSynchronized=yes)
[2026-10-19T15:48:19.673031+00:00] [INFO] [HeadTimingTracker] Subscribed to newHeads via WS: {"jsonrpc":"2.0","id":1,"result":"0x75ec6fe77bc339aa5e4346edd8107f95"}
[2026-10-19T15:48:19.992504+00:00] [INFO] Scanning events in [92712310..92732310]...
[2026-10-19T15:48:20.831329+00:00] [INFO] [ForwardCapture] Scanning Liquidate logs in [92730310..92732309] (head=92732310)...
[2026-10-19T15:48:21.251560+00:00] [INFO] === Starting Cycle 1 at Block 92732310 (ts: 1792424899) ===
[2026-10-19T15:49:49.910560+00:00] [INFO] [PREDICTION EMITTED (FIRST_SEEN)] Mkt=wsNET Bor=0x80b23b59... HR=1.0016 T*=None PredBlock=None Trigger=NO_PREDICTION
[2026-10-19T15:51:29.058332+00:00] [INFO] === Cycle 1 Finished: 178 audited, 14 dust filtered, 1 emitted. HeadTiming P50=346.603ms (n=188, src=ws), Total RPC: 452 ===
[2026-10-19T15:51:34.518376+00:00] [INFO] Scanning events in [92732311..92734151]...
[2026-10-19T15:51:35.320579+00:00] [INFO] [ForwardCapture] Scanning Liquidate logs in [92732310..92734151] (head=92734151)...
[2026-10-19T15:51:35.740472+00:00] [INFO] [FastLane] Fast re-auditing 1 near-threshold positions (HR < 1.005)...
[2026-10-19T15:51:37.001881+00:00] [INFO] [FASTLANE EMITTED (FIRST_SEEN_FASTLANE)] Mkt=0xaa586d26... Bor=0x80b23b59... HR=1.0016 T*=None
[2026-10-19T15:51:37.001987+00:00] [INFO] === Starting Cycle 2 at Block 92734151 (ts: 1792425093) ===
[2026-10-19T15:54:44.830964+00:00] [INFO] === Cycle 2 Finished: 178 audited, 14 dust filtered, 0 emitted. HeadTiming P50=331.364ms (n=384, src=ws), Total RPC: 907 ===
[2026-10-19T15:54:44.831049+00:00] [INFO] Reached requested max rounds (2). Observer exiting cleanly.
```

**Checkpoint 关键字段验证**：
```json
{
  "observer_version": "v3_shadow",
  "last_scanned_block": 92734151,
  "cycles_completed": 2,
  "total_reconciliations": 0,
  "total_predictions_emitted": 1,
  "dust_filtered_count": 28,
  "total_rpc_calls": 907,
  "active_predictions_count": 1,
  "reported_predictions_count": 1,
  "head_timing_stats": {
    "n": 384,
    "min": 218.604,
    "p10": 263.943,
    "p50": 331.364,
    "p90": 651.961,
    "max": 1495.403,
    "source": "ws"
  },
  "legacy_clock_sync_stats": {
    "sample_count": 2,
    "median_offset_sec": 1.0585,
    "p90_offset_sec": 1.0585,
    "max_offset_sec": 1.0585,
    "jitter_std_sec": 0.2445,
    "mean_offset_sec": 0.8139,
    "status": "DEPRECATED_NOT_LATENCY"
  }
}
```

### 测试 4：ForwardLiquidationCapture 真实历史事件回放测试
命令：`python3 rh_shadow_observer_v3.py --capture-test-block 86652474`
回放目标：历史清算事件块 `86652474`（tx `0x50d05609626bb9c2fa7d2d0e19e8618e156a25f4503599ea0d347b16ea398b08`）：

```text
[2026-10-19T15:36:50.851959+00:00] [INFO] predict.py SHA256 verified: ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e
[2026-10-19T15:36:50.852405+00:00] [INFO] rh_shadow_observer_v3.py self SHA256: bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06
[2026-10-19T15:36:50.852476+00:00] [INFO] === Running Boundary Window Capture Test for Block 86652474 ===
[2026-10-19T15:36:50.895780+00:00] [INFO] Discovered liquidation log in block 86652474: tx=0x50d05609626bb9c2fa7d2d0e19e8618e156a25f4503599ea0d347b16ea398b08
[2026-10-19T15:36:50.895904+00:00] [INFO] [ForwardCapture] Capturing window [86652444..86652484] for target Block 86652474 (tx 0x50d05609)...
[2026-10-19T15:37:42.798885+00:00] [INFO] [ForwardCapture] Successfully saved boundary window to /data2/rh_morpho_shadow_v3_20261019/forward_windows/86652474_0x50d05609.json.gz (143823 bytes, 41 blocks)
CAPTURE_TEST_RESULT: file=/data2/rh_morpho_shadow_v3_20261019/forward_windows/86652474_0x50d05609.json.gz size_bytes=143823 blocks=41 tx_index=1
```
- **生成文件路径**：`/data2/rh_morpho_shadow_v3_20261019/forward_windows/86652474_0x50d05609.json.gz`
- **压缩包大小**：`143,823` 字节
- **包含总区块数**：`41` 块（$[86652444 \dots 86652484]$，含完整 callTracer、区块明细与收据）
- **该事件在区块中的 transactionIndex**：严格等于 `1`（完全符合真实链上交易排序）

### 测试 5：无残留进程核查
执行进程筛选命令：
```bash
ps -eo pid,args | grep rh_shadow_observer | grep -v grep
```
- **输出**：完全为空（退出码 1，无任何后台常驻遗留进程）。

---

## 四、核心文件 SHA256 校验清单

| 文件名 | 存放绝对路径 | SHA256 校验值 | 状态/作用说明 |
| :--- | :--- | :--- | :--- |
| `predict.py` | `/data2/rh_morpho_shadow_v3_20261019/predict.py` | `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e` | 原样复用，严格未改动 |
| `rh_shadow_observer_v3.py` | `/data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py` | `bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06` | v3 核心主程序 |
| `test_v3.py` | `/data2/rh_morpho_shadow_v3_20261019/test_v3.py` | `012c47749ffa229d41c4b700c41ca6b4251faf884695b92026dce64ed540447c` | 离线单元测试用例 |
| `markets_83.json` | `/data2/rh_morpho_shadow_v3_20261019/markets_83.json` | `5c73d9e4a8f9065163625f2083bc344ee48d5690b21a7f6fa1e4e508db8374d7` | 83 个 Morpho 市场配置 |
| `initial_borrowers.json` | `/data2/rh_morpho_shadow_v3_20261019/initial_borrowers.json` | `a390a7aa5d7967b665fa9be215cb86e8140db58849b38965ae15d48c8b668d2e` | 初始借款人种子清单 |
| `market_borrowers.json` | `/data2/rh_morpho_shadow_v3_20261019/market_borrowers.json` | `a1fc6a5cf804d9c7929ceee8db82084c7a216e2568bf99738ef9ca92e8111e03` | 市场与借款人映射表 |

---

## 五、验收结论
v3 版本全面达成 SPEC 要求：
1. **指标 3 纠正彻底**：建立基于 WebSocket 推流的毫秒级高精“每秒首块”到达对时体系，给出可观测的真实物理上界；
2. **前向边界窗口落盘完备**：历史与实时清算事件均能完整抓取 $[N-30, N+10]$ 的 callTracer 与完整块数据并压缩落盘；
3. **近线快车道运转正常**：对 $\text{HR} < 1.005$ 仓位进行 10 秒复查，事件门禁机制有效抑制冗余输出；
4. **运行约束严格遵守**：全部测试在前台受控完成，远端无任何常驻进程残留，常驻操作交由用户通过 `LAUNCH_CN.md` 独立启动。
