# T010W-A4 只读前向 Node-Shadow 数据闸门规范说明书 (SPEC)

> **版本**：v1.0-stage4-frozen  
> **状态**：REVIEWABLE / PENDING_SCHEDULING（待主脑评审与排程，本批不执行）  
> **数据源**：仅本地 Nitro 8548 单 WebSocket（`ws://127.0.0.1:8548`）  
> **安全基线**：只读模式，无私钥，不签名，不广播，零外部/官方 Feed 连接，P4 避让，nice 19，root 盘 <= 85%

---

## 1. 架构总览与第一性原理定位

### 1.1 核心定位与原则
本规范定义了 **3-leg（三腿环路）只读前向节点影子（Node-Shadow）系统** 的数据准入闸门、状态采集路径与健康护栏。
1. **真实数据流约束**：本地 Nitro 8548 WebSocket 接口**绝不提供**自动的账户或合约状态存储差异（Storage Diff）。它仅提供标准以太坊订阅接口：`eth_subscribe("newHeads")` 与 `eth_subscribe("logs")`。
2. **状态采集第一性原理**：三腿环路评估所需的价格（sqrtPriceX96）、流动性（liquidity）、储备量（reserves）及离散 Tick 数据，必须由受控的只读 **PoolGetter** 模块主动通过批量只读 RPC（如聚合 Multicall 合约或只读 `eth_call`）进行拉取。
3. **因果隔离与防未来函数**：候选环路触发时（区块 $b$ 内）的状态快照记为 $q_b$。候选的末态模拟成交与价格检验必须严格绑定在下一个 Canonical 区块 $b+1$ 的全量执行终态 $q_{b+1}$。记录严格的单调时钟时间戳与因果链，杜绝任何未来数据偷窥。

```
 [Nitro 8548 WebSocket]
         │
         ├───> newHeads ──────> Canonical Block Tree ───> Reorg / Fork 校验
         │
         └───> logs (Swap/Sync) ─> Touched Pools Filter ─> PoolGetter 只读批量调度
                                                                  │ (eth_call / multicall)
                                                                  ▼
                                                       [Pool State Snapshot Store]
                                                                  │
                                      ┌───────────────────────────┴───────────────────────────┐
                                      ▼                                                       ▼
                       [ThreePoolConsistencyGate]                             [DynamicTickRangeGate]
                       - 必须属于同一 Canonical Hash                           - 根据输入 size 动态计算
                       - 父状态带继承深度与时间戳                              - 覆盖必要滑点范围即可通过
                                      │                                                       │
                                      └───────────────────────────┬───────────────────────────┘
                                                                  ▼
                                                      [3-Leg Shadow Evaluator]
                                                      - 记录 q_b 触发证据与时间戳
                                                      - 等待 b+1 区块终态验证 q_{b+1}
```

---

## 2. 真实采集路径与 PoolGetter 规范

### 2.1 拒绝虚假假设
**禁止声明或假设 Nitro 8548 WS 自动推送 Storage Diff**。
8548 WS 仅投递：
- 区块头（Block Header: number, hash, parentHash, timestamp 等）；
- 关注池子的事件日志（V3: `Swap(address,address,int256,int256,uint160,int24,uint128)`, V2: `Sync(uint112,uint112)`）。

### 2.2 PoolGetter 只读采集路径
PoolGetter 采用只读 RPC 批量拉取池实时状态：
1. **V2 池**：读取 `getReserves()` (slot 0 紧凑布局)，每次批量聚合打包；
2. **V3 池**：
   - 槽位状态：读取 `slot0()` (`sqrtPriceX96`, `tick`) 与 `liquidity()`；
   - Tick 稀疏数据：仅当输入规模超出当前 tick 内部深度时，按需批量查询 `ticks(int24)` 或 `tickBitmap(int16)`。
3. **只读聚合方式**：通过链上已部署的标准 Multicall 合约或一次性无状态合约只读调用，严禁单池单次 RPC 散发。

### 2.3 PoolGetter 只读预算与健康护栏
为了防止对本地节点 Nitro 造成负载冲击并保证低延迟，设立刚性预算护栏：

| 护栏维度 | 刚性限额 | 违规动作 / 降级策略 |
| :--- | :--- | :--- |
| **单区块 Multicall 次数** | $\le 2$ 次 / block | 超限则截断本区块剩余池拉取，未拉取池标记 `STATE_UNAVAILABLE` |
| **单批拉取池数量上限** | $\le 64$ pools / batch | 超过 64 池按活跃度或白名单优先级排序，低优先级移入下块 |
| **全局只读 RPC QPS** | $\le 10$ req/s | 令牌桶限流，无令牌时排队或丢弃非核心观测池 |
| **单次 RPC 调用超时** | $200$ ms | 连续 3 次超时触发 1 秒熔断退避，标记 `NODE_LATENCY_SPIKE` |
| **WS 连接心跳超时** | $3.0$ s | 超过 3 秒未收到 newHead 视为 WS 掉线，触发指数退避重连（0 RPC 模式） |
| **进程 RSS 内存上限** | $1.5$ GB | 达到 1.2GB 触发 LRU 状态修剪，达到 1.5GB 进程安全平滑退出 |

---

## 3. 三池同 Hash 状态一致性闸门

在 3-leg 三角套利环路中，候选由三个有序池组成：$(P_1, P_2, P_3)$。

### 3.1 同 Hash 刚性判据
对于任意待评估候选环路，其三腿池状态必须满足：
$$\text{state}(P_1).\text{block\_hash} == \text{state}(P_2).\text{block\_hash} == \text{state}(P_3).\text{block\_hash} == H_{\text{canonical}}$$
- **违规处理**：若任何一腿池状态的 `block_hash` 与当前 canonical block hash 不符，闸门判定为 `INCONSISTENT_BLOCK_HASH`，直接拦截丢弃，严禁进入报价与候选生成。
- **严禁跨块拼凑**：严禁使用块 $b$ 的池 1 状态与块 $b-1$ 的池 2 状态合成 3-leg 候选。

### 3.2 Canonical 区块树与 Reorg 探测
1. 接收到新区块头 $B_{curr}$ 时，检查其 $B_{curr}.\text{parentHash} == B_{prev}.\text{hash}$；
2. 若 parentHash 不匹配，表明发生分叉重组（Reorg）：
   - 沿区块树回溯至最近公共祖先；
   - 撤销处于孤块高度的所有 $q_b$ 候选；
   - 记录 `REORG_DETECTED` 事件，包含孤块 hash 与新 canonical hash；
   - 处于重组窗口的候选一律标记为 `REORG_EXCLUDED`，不计入有效统计分母。

---

## 4. 动态必要 Tick 有效范围模型（替代死板 >=120 Tick）

### 4.1 传统硬编码 >=120 Tick 的缺陷
传统方案机械性要求每个 V3 池必须至少同步 120 个 tick。然而：
- 小额套利（例如 0.1 ~ 5 WBNB）在主流大流动性池中，单笔交易仅引起几个 tick 的微小波动；
- 强行同步 120 个 tick 带来大量无意义的 RPC 开销与内存膨胀，拉高端到端延迟；
- 面对极端大单时，120 个 tick 反而可能不足。

### 4.2 基于输入规模的必要 Tick 动态判定模型
对于输入金额 $\Delta x = \text{amount\_in}$，当前流动性 $L$，当前价格 $\sqrt{P}$，在零滑点近似与一阶泰勒展开下，该笔交易引起的价差冲击上界为：
$$\Delta \sqrt{P}_{\max} \approx \frac{\Delta x}{L}$$
根据 Uniswap V3 公式 $\sqrt{P}(i) = 1.0001^{i/2}$，两端 tick 变动量的解析估算为：
$$\Delta i_{\text{req}} = \left\lceil \frac{2 \cdot \Delta x}{L \cdot \sqrt{P} \cdot \ln(1.0001)} \right\rceil \times \text{SafetyMargin}(1.5)$$

**动态闸门判定准则**：
1. 计算候选输入规模所需的必要 tick 跨度：$[i_c - \Delta i_{\text{req}}, i_c + \Delta i_{\text{req}}]$（其中 $i_c$ 为当前活跃 tick）；
2. 检查本地 PoolGetter 缓存的有效已初始化 Tick 集合 $\mathcal{T}_{\text{cached}}$；
3. **判定通过条件**：若 $\mathcal{T}_{\text{cached}}$ 在必要区间 $[i_c - \Delta i_{\text{req}}, i_c + \Delta i_{\text{req}}]$ 内不存在未探测的空洞盲区，则判定为 `TICK_RANGE_VALID`，准予进入报价；
4. **不足处理**：若必要区间内存在未拉取的 tick，则标记为 `INSUFFICIENT_TICKS` 并安全拦截，记录差值与缺失范围，严禁使用截断数据假冒完整报价。

---

## 5. 父状态继承与因果证据链 ($q_b \to q_{b+1}$)

### 5.1 父状态继承规范
- 当 canonical 区块 $B$ 到达时，若监控列表中的某池 $P$ 在块 $B$ 内没有任何 Swap/Sync 日志事件，则该池在块 $B$ 的状态直接从父区块 $B-1$ 继承：
  $$\text{state}(P, B) = \text{state}(P, B-1)$$
- 继承元数据记录：
  - `inherited_from_parent`: `true`
  - `inheritance_depth`: 上次实测更新至今经过的区块数
  - `last_updated_block`: 产生最后一次实际事件的区块高度
- **保鲜护栏**：若 `inheritance_depth` 超过 500 个区块（约 25 分钟无任何交易），该池标记为 `STALE_INHERITANCE`，暂停参与 3-leg 环路枚举，直至下一次日志触发或周期探测刷新。

### 5.2 $q_b \to q_{b+1}$ 因果证据链
每个生成的有效候选必须附带防篡改的因果证据结构体：
1. **$q_b$ 证据（触发点）**：
   - 触发日志的 tx_hash、log_index 与接收纳秒时间戳 $t_{\text{ws\_receive}}$；
   - 触发时三个池的状态哈希指纹与区块高度 $b$；
   - 本地报价计算得到的预期毛利润 $\text{gross\_profit}(q_b)$；
2. **$q_{b+1}$ 证据（下一块终态）**：
   - 监听到的下一 canonical 区块 $b+1$ 的区块头与终态状态快照；
   - 以 $q_{b+1}$ 终态作为初始状态重新模拟执行该候选环路；
   - 若在 $q_{b+1}$ 下仍可成交且 $\text{gross\_profit}(q_{b+1}) > 0$，判定为 `SIMULATED_FILL_WIN`；
   - 若滑点击穿或储备不足导致无法成交，判定为 `SIMULATED_FILL_LOST`；
   - 记录 $b+1$ 的到达纳秒时间戳 $t_{\text{qb1\_eval}}$ 与时差。

---

## 6. 系统级与主机安全护栏

Node-Shadow 仅允许作为只读前向影子进程由主脑受控排程，严格遵循以下环境红线：
1. **调度优先级**：必须以 `nice -n 19` 启动，严禁占用节点生产或验证核心算力；
2. **根盘存储护栏**：启动前及运行中每 10 秒检测根盘 `df -P /`。若根盘使用率 $\ge 85\%$，立即触发紧急停机（Exit Code 85），严禁继续写入日志或临时文件；
3. **磁盘隔离**：所有大体积日志、抓包数据与候选记录必须写入外置持久卷（`jobs2` 或指定挂载路径），严禁在 `/tmp` 或主系统盘产生未经管理的堆积；
4. **P4 窗口避让**：接收主脑发出的 P4 窗口信号，进入 P4 高负载阶段时自动休眠或降采样，不与核心套利抢夺本地 IPC 与网络带宽；
5. **绝对只读禁令**：无私钥加载，无交易组装与发送，无部署权限，绝不向任何节点发起写入交易。
