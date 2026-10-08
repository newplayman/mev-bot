# T010W-E1 同 Hash 池状态与 Rust 报价接线模块实施报告

## 1. 任务背景与第一性原理设计

在 MEV 3-Leg 影子重放链路中，必须保证**三池状态来自完全相同的单一 Canonical BlockHash**，且计算必须由真实 Rust exact quote 引擎完成，坚决杜绝在 Python 端伪造报价、毛利或臆造零税零费。

本模块新增在独立工作树 `wt-feed-w3leg-state`（从 `c42b05d2` 起检出，分支 `r20/feed-w3leg-state`），仅新增：
1. `tools/shadow/w3leg_state_reader.py`
2. `tests/test_w3leg_state_reader.py`
3. 自身文档与日志 `ops/t2/feed/T010W-logs/e-state/`

不触碰既有 `tools/shadow/w3leg_node_adapter.py`，保持与 D2 并行开发的完全解耦。

---

## 2. 核心架构与关键实现

### 2.1 EIP-1898 刚性约束与只读 RPC Dispatcher Awaiter
- **EIP-1898 规范**：每个 `eth_call` 的区块参数必须为 `{"blockHash": "0x...", "requireCanonical": True}`。
  - 拒绝 `"latest"`, `"pending"`, 纯十六进制块号；
  - 拒绝全 0 哈希；
  - 拒绝三池之间或多批调用中混合不同 BlockHash。
- **只读 Allowlist 过滤**：仅允许 `eth_call`, `eth_getBlockByHash`, `eth_blockNumber`；严禁所有 `eth_send*`, `debug_*`, 钱包类方法，一旦调用立即抛出 `SecurityDisciplineViolation`。
- **异步无死锁 Awaiter**：`AsyncRpcAwaiter` 仅负责请求打包与创建待决 Future，由外部 Dispatcher/Transport 分发响应，通过 `asyncio.create_task` 与 `asyncio.wait_for` 并发调度，彻底杜绝请求与接收串行死锁。超时时主动 cancel 挂起任务。

### 2.2 标准 V2 `getReserves` 解码与 uint112 边界硬性核验
- 选择器：`0x0902f1ac`；
- 解码字段：`uint112 reserve0`, `uint112 reserve1`, `uint32 blockTimestampLast`；
- 边界检查：严格限制 `reserve0, reserve1 <= (1 << 112) - 1`，发生越界或长度不足 192 字符立即抛出 `AbiDecodeError`。

### 2.3 Factory 白名单、Fee 与 Tax Fail-Closed 闭环
- **Fee 闭合性**：对 V2 池，必须匹配白名单 Factory（如 `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f` 30bps）或显式注册的合法 `fee_bps`；未知 Factory 或未在白名单中立即标记 `UNKNOWN` 并拒绝，绝不臆定为 0 手续费。
- **Token Tax 核验**：从 Tax Cache 中严格读取 `{token}|V2_PAIR|{pool}`。若未 probe、缺少缓存或 `deficit_bps > 0`，立即标记为 `TAX_UNKNOWN` 并拒绝，绝不臆定为 0 税。
- **V3/V4 显式 Unsupported**：当前 E1 阶段 V3 tick/liquidity 与 V4 hooks 显式标记为 `UNSUPPORTED_POOL_ARCHITECTURE`，明确说明缺少状态与 Hooks 未知，不冒充实现。

### 2.4 $q_b \to q_{b+1}$ 状态资格与成交率 `NOT_RUN`
- 连续性核验：校验 $b+1$ 区块的 `parent_hash` 是否严格等于 $b$ 区块的 `canonical_block_hash`；
- Reorg 拦截：一旦断裂即报告 `REORG_DETECTED` 并拒绝；
- **成交率铁律**：真实模拟成交率必须依赖真实节点 live 数据，离线 Mock 环境下刚性标记为 `NOT_RUN`，绝不在 Python 或 Mock 中伪造 live 成交率。

### 2.5 冻结 C5 Release Rust 二进制 (`rh-w3leg-shadow`) 调用与 Exact Quote
- 动态读取并校验冻结二进制：
  - 路径：`/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow`
  - SHA256：`4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9`（源自 `1b418b51`，冻结于 `FINAL_READY.json`）
- 自动无损转换生成真实 Rust CLI 所需的 `watchlist.json`, `tax_cache.json`, `corpus.jsonl`；
- 真实调用 Rust 产生 exact quote 结果：
  - **正收益循环 (A)**：输入 1.0 ETH，经 3 腿不平衡流动性放大，Rust 算出 `gross_profit` = `+6,873,501,828,582,289,463` wei（约 +6.87 ETH），状态 `CONDITIONAL_GROSS_POSITIVE`；
  - **负收益循环 (B)**：均衡流动性，经手续费损耗，Rust 算出 `gross_profit` = `-876,175,546,533,503,640` wei（亏损 -0.876 ETH），状态 `UNPROFITABLE`；
  - **缺税拒绝循环 (C)**：省略 Token1 的 tax cache，Rust 识别出缺少 tax 证据，输出 `REJECTED` 且拒绝原因为 `LEG0_OUT_TAX_TAX_ENTRY_MISSING`。
- **所有毛利与拒绝均由 Rust 引擎真实计算产生，Python 零伪造**。

---

## 3. 严守铁律核查

1. **禁止预先写死结论性句子**：
   所有输出判定与 summary 均由变量组装（例如 `RUST_QUOTE_COMPLETED_n=2_gross_pos=1_unprofit=1_rej=0_state_unavail=0`），数据翻转时结论随之翻转。
2. **禁止用形容词替代计算**：
   - 比较数据强制包含 actual、expected 与 delta 数值；
   - 无法折算时明确写明原因（如 `NOT_RUN: Live node execution scheduled by brain`）。
3. **判据退化自动发现**：
   当样本数 $n=0$ 或分母为 0 时，显式输出 `DEGENERATE_ZERO_SAMPLES` 并排除出通过裁决。
4. **默认关闭与只读安全**：
   `is_sendable_net_qualified` 默认为 False，`three_leg_default_off` 保持 True，不提供任何 live 启动命令。

---

## 4. D2 整合所需最小 API

D2 后续并行整合时，直接导入本模块提供的最小接口集：

```python
from tools.shadow.w3leg_state_reader import (
    AsyncRpcAwaiter,             # 异步只读 RPC awaiter（支持注入 Transport）
    W3LegStateReader,            # 同 Hash 三池状态拉取与税/fee 闭环门禁
    StateQualifierQB1,           # qb -> qb+1 状态过渡资格核验 (成交率 NOT_RUN)
    RustShadowBinaryInvoker,     # 冻结 Rust rh-w3leg-shadow 二进制接线与 exact quote
    validate_eip1898_block_param,# EIP-1898 区块参数硬性校验器
    decode_v2_reserves_abi,      # V2 getReserves ABI 与 uint112 解码器
)
```

---

## 5. 验收测试汇总

测试日志：`ops/t2/feed/T010W-logs/e-state/test_run.stdout.log`
测试结果：
- 10 个用例全部通过（10 passed in 0.19s）；
- 纯 Mac 离线执行，无任何真实网络连接；
- 完整包含同 hash getter、错误 ABI、uint112 溢出、EIP1898、reorg、税未知、缺 fee、只读方法拦截、awaiter 超时、Rust 真实正/负/拒 报价、以及退化判据核验。
