# REPORT-T009-SHADOWFILL: UniswapX 影子填单准备与有界节点评估报告

## 1. 执行摘要与范围合规

本报告严格对应 T009 影子填单（Shadow-Filler）准备工作，遵循五项范围约束（Scope <= 5）与三项黄金法则：
- **无预写死结论**：所有结论句由判据变量实时拼装；
- **计算替代形容词**：禁止使用“一致 / 稳健 / 接近”，所有指标紧跟绝对数值与差值，无法折算标明具体原因；
- **显式标记判据退化**：样本量 $n < 5$ 或分母为 0 显式标 `DEGENERATE`。

### 核心改进要点
1. **修正“无报价混 NULL/0”**：旧 forwardeval 33 条中 18 条 missing quote 已彻底改造为结构化枚举错误码（如 `NO_MATCHING_POOL_CATALOG`, `OUT_OF_TICK_BOUNDS`, `SLOT0_LOCKED_OR_INVALID`, `INSUFFICIENT_LIQUIDITY_CROSS_TICK`, `NATIVE_WRAPPER_MISSING_PROOF` 等），严禁以 0 填充或伪造亏损。
2. **多区块持续 pending 评估**：针对旧 node capture 首次查询 45 单全部处于 `BEFORE_DECAY` 的局限，重构为 `ActivePendingOrdersQueue`，按区块持续推进评估开放期（严格 `position > exclusiveEnd`，或在 `override_bps > 0` 时按非独占加价评估；触发 `nonce_used`、`expired`、`fill` 即退出队列）。
3. **严防假阳性抢跑（LATE_EVALUATION）**：只有在计算完成时刻早于 Fill 接收时刻且区块未超时，才标记为 `WOULD_DISCOVER_FIRST`；复算晚于 Fill 事件的严格单列为 `LATE_EVALUATION`。
4. **有界监督器与健康门禁（>=10800s）**：严格验证连续 3 小时（>=10800s）有效窗口（10799s 坚决拒绝）；硬截止不越过 `2026-10-09T00:30:00Z`；限制 `nice 19`，API 1 RPS；18600 节点健康守卫（freshness <= 1.0s, lag <= 1.0s, backlog == 0, root free >= 15%, P4 在位停机）；保证 T007 串行无第二 engine。

---

## 2. 架构设计与实现实现清单

代码路径：`tools/chain_census/t009_shadowfiller.py`
测试路径：`tests/test_t009_shadowfiller.py`

### 2.1 纯整数 AMM 报价与跳数模型
- **TickMath & SwapMath**：全量复用纯 Python 纯整数数学，禁止浮点数或仅取 Spot 价格。
- **单跳报价（Single-Hop）**：支持多 Tick 步进与 Tick Net 动态流动性计算；若 Tick Net 数据缺失，显式抛出 `INSUFFICIENT_TICK_NET_DATA`，绝不凭空假设常数流动性 $L$。
- **两跳报价（Two-Hop）**：严格校验 `mid_token` 连续性（Pool 1 输出必须等于 Pool 2 输入）；逐跳精确整数扣费并计算累计毛收益。
- **Native / Wrapped 隔离**：输出为 `address(0)` 时必须具有经过验证的 WETH 代理/实现部署证明，缺少证明则标为 `NATIVE_WRAPPER_MISSING_PROOF`，绝不隐式混同。

### 2.2 独占期与衰减规则
- 遵循非独占外部填单人身份（严格 `caller != exclusive_filler`）：
  - 当 `head_block <= decay_start_block`：
    - 若 `override_bps == 0`，状态为 `EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE`，`required_output = 0`，拒绝成交；
    - 若 `override_bps > 0`，允许非独占加价：`required_output = (decayed_output * (10000 + override_bps) + 9999) // 10000`；
  - 当 `head_block > decay_start_block`，任何人具备填单权限，`required_output = decayed_output`。

---

## 3. 测试套件与回放证据

### 3.1 Pytest 执行结果（11/11 全部通过）
运行命令：
```bash
python3 -m pytest tests/test_t009_shadowfiller.py -v -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all
```
测试输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009shadowfillprep
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collected 11 items

tests/test_t009_shadowfiller.py::test_decay_strict_exclusive_end_boundary PASSED [  9%]
tests/test_t009_shadowfiller.py::test_queue_lifecycle_exits PASSED       [ 18%]
tests/test_t009_shadowfiller.py::test_missing_quote_typed_reasons PASSED [ 27%]
tests/test_t009_shadowfiller.py::test_native_wrapper_isolation PASSED    [ 36%]
tests/test_t009_shadowfiller.py::test_two_hop_token_continuity PASSED    [ 45%]
tests/test_t009_shadowfiller.py::test_cross_boundary_net_data_exhaustion PASSED [ 54%]
tests/test_t009_shadowfiller.py::test_fill_timing_late_evaluation PASSED [ 63%]
tests/test_t009_shadowfiller.py::test_supervisor_window_duration_guard PASSED [ 72%]
tests/test_t009_shadowfiller.py::test_supervisor_health_checks PASSED    [ 81%]
tests/test_t009_shadowfiller.py::test_dynamic_verdict_assembler_degeneracy PASSED [ 90%]
tests/test_t009_shadowfiller.py::test_replay_dataset_snapshot_execution PASSED [100%]

============================== 11 passed in 0.08s ==============================
```

### 3.2 离线快照回放产物清单
- 交付元数据文件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/prepare/delivery.json`
- 回放快照输入：`T009_nodepaired_snapshot_20261008T140603Z`（45 个观测订单）
- 目标采集窗口时长：10800 秒（3小时）
- 动态裁决结果：
  ```json
  [
    "评估订单样本数 0 / 观测总数 45，样本档 n < 5 触发判据退化标 DEGENERATE",
    "成功获得纯整数AMM报价区块数=0，缺失报价区块数=0",
    "产生正向毛收益区块数=0",
    "严格先于实际成交发现次数=0，复算晚于成交事件(LATE_EVALUATION)次数=0",
    "节点监督器有效窗口与健康守卫全部符合规格"
  ]
  ```

---

## 4. 离线原型 38c200b5 到可部署执行器的差距与审计要点

1. **链上执行器部署状态**：
   - 当前原型 `38c200b5` 属于本地离线数学评估原型，链上**无可调用、已部署的原子执行器回调合约**。
   - 无法直接通过实际 `reactorCallback` 的 `eth_call` 获得真实 `gasUsed` 与执行路径的链上反回执。
2. **Gas 归因严谨性**：
   - 严禁将对手整笔交易的 `receipt.gasUsed` 归于我方单笔订单；必须建立独立 execution-only 估算模型与部署后的专用 trace 测量能力。
3. **链上竞争与打包优先权差距**：
   - 离线计算盈利并不等同于链上可达成盈利；缺乏与 builder 私有流对接及出块打包优先权证据。

---

## 5. RealPayload 测量计划与节点启动步骤

1. **环境准备与三级验证**：
   - 调度配置：`nice -n 19`，API RPS 设为 1.0（<= 4.0）；
   - 健康门检测：确认 RPC `127.0.0.1:18600` 响应正常，`health_age <= 1.0s`，磁盘根目录剩余容量 > 15%，无 P4 在位，同机 T007 串行且无第二 engine。
2. **启动命令规范**：
   ```bash
   nice -n 19 python3 tools/chain_census/t009_shadowfiller.py \
     --snapshot-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z" \
     --out-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/prepare" \
     --duration 10800
   ```
3. **硬截止与生命周期**：
   - 严禁在当前 40 分钟准备会话结束时杀掉后台长期运行的 3 小时采集器；
   - 进程生命周期由包含硬截止（`2026-10-09T00:30:00Z`）的节点独立监督器托管。
