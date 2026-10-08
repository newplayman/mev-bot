# T-010W B 阶段回放适配器与因果发现中间规格 (REPLAY_ADAPTER_INTERIM.md)

**发布时刻**：2026-10-08 15:52Z  
**执行角色**：B-Replay (宽线 W-3LEG 离线证据/真实发现率回放 @ `wt-feed-w3leg-b`)  
**接收对象**：C-Engine (三腿闭包引擎), Root / 主脑, A-Design (三腿系统架构)  
**输出目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/b-stage2/`  

---

## 1. 第一性原理与分母纠偏声明

1. **拒绝虚假 100% 发现率**：
   - 严禁将对手已确认成交的三池组合直接作为输入喂给引擎后宣称发现率 100.0%；
   - 真实引擎在链上评估时，仅感知到当前区块中被交易触及的白名单池（`canonical_touched`），必须在庞大的真实白名单完整连通图（1,359 个白名单池，283 个代币）上自主展开 3 步环路枚举。
2. **严格四层分母分离**：
   - **Tier 1: 3-swap 总体（$D_{all\_3swap}$）**：对手历史 6 段全量确认的 3-swap 交易共 6,640 笔。
   - **Tier 2: 有效 3 币 3 池严格闭环（$D_{closed}$）**：经拓扑与代币连通校验，满足 3 个互不相同池、3 个互不相同代币且闭合回起点的交易共 6,411 笔；差额 229 笔均因对手交易触及的新池缺失元数据（`MISSING_POOL_DETAILS`），无法确定性证明闭环，全量单笔留证。
   - **Tier 3: 工程白名单可支持子集（$D_{whitelist}$）**：闭环且 3 池均在工程白名单内的交易共 4,308 笔。
   - **Tier 4: Factory 精确报价支持子集（$D_{factory}$）**：区分纯标准 Uniswap V3（155 笔）、标准 Uniswap V3+V4 Clean 子集与含自定义 Factory/Ramses 变体的交易，明确后者不可冒充标准工厂。
3. **因果状态缺口与退化显式报告**：
   - 历史语料仅包含交易 Receipt，无逐块三池动态 Tick/Reserve 状态；
   - 因果状态输入子分母 $n=0$，状态判定为 **`DEGENERATE`**，精确盈利报价发现率严格标为 **`UNKNOWN`**；严禁使用未来态或合成储备伪造报价。
4. **时钟与时间差事实**：
   - 历史语料无区块头高精度时间戳，禁止假设每块 100ms 换算毫秒差；仅记录客观的真实块号差，时间差标为 **`UNKNOWN`**。
   - 枚举延迟基于 Mac 物理时钟实测给出 P50 与 P99。

---

## 2. 真实白名单图与因果 Touched 闭包发现算法

### 2.1 白名单图结构
- **节点（Vertices）**：283 个唯一代币地址。
- **边（Edges）**：1,359 个已解析的工程白名单池。
- **邻接表**：每个代币映射至其所属的所有白名单池及对端代币。

### 2.2 候选发现算法
给定当前区块因果触及的白名单池集合 $P_{touched}$：
1. 遍历 $p_0 \in P_{touched}$，提取代币对 $(T_0, T_1)$ 与 $(T_1, T_0)$；
2. 在邻接表中搜索第 2 步跳跃：$T_1 \xrightarrow{p_1} T_2$（满足 $p_1 \ne p_0 \land T_2 \ne T_0$）；
3. 搜索第 3 步闭合跳跃：$T_2 \xrightarrow{p_2} T_0$（满足 $p_2 \ne p_0 \land p_2 \ne p_1$）；
4. 规范化为同向旋转最小池键 `canonical_key`；
5. 若累积候选达到硬预算 `budget`（默认 64），置位 `budget_exhausted = true` 并立即终止搜索；
6. 检查对手真实三腿环路（含同向旋转与反向匹配）是否在候选集合中。未命中或预算耗尽未覆盖均如实记录。

---

## 3. C-Engine CLI 契约与回放适配实现

### 3.1 对接接口
适配器对接 C-Engine `rh-w3leg-shadow`：
```bash
cargo run --bin rh-w3leg-shadow -- \
  --corpus <CORPUS_PATH> \
  --watchlist <WATCHLIST_JSON> \
  --tax-cache <TAX_CACHE_JSON> \
  --pair-persistence <PAIR_PERSISTENCE_JSON> \
  --out <OUTPUT_DIR> \
  --budget 64 \
  --amount-in 1000000000000000000 \
  --base-token 0x82af49447d8a07e3bd95bd0d56f35241523fbab1
```

### 3.2 运行状态契约
1. **C 编译中 / 未交前**：运行内置的纯拓扑与因果 touched 枚举 Benchmark，不空等，不伪造 quote，准确输出候选发现率与延迟分布；
2. **C 二进制就绪后**：自动桥接调用实际 binary，捕获输出并核验 schema；若返回缺少动态状态则保持 fail-closed。
