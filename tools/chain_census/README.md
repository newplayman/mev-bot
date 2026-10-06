# Robinhood 链全链套利机会普查 P1 离线/只读研究工具

本项目为 Robinhood 链（Chain ID: 4663）全链套利机会普查工具集，通过只读 RPC 拉取全链池子与全部流动性/交易事件，量化可做机会全集并与对手交易归因对比。
**纯研究工具：只读、不签名、不发交易、不改动任何生产实盘代码。**

---

## 模块架构

- `tools.chain_census.collect`：按块分批 `eth_getLogs` 拉取窗口日志（V2 Sync/Swap、V3 Swap/Initialize/Mint/Burn、V4 Swap/Initialize/ModifyLiquidity）以及范围内池子的创世流动性事件；提供 `snapshot` 子命令对当前块（$B \ge \text{head}-100$）拍链上状态快照作为正确性验证闸门。支持断点续拉（原子 rename 与校验）、inclusive 二分重试、线程安全限速器（默认 30 rps）与 low-priority 调度。**禁止多实例并行采集**。
- `tools.chain_census.universe`：从工厂事件构建全链池子全集，严格按真实 ABI 解析 V4 Initialize 并校验 poolId，按 `config/v2_fee_table.toml` 映射 V2 费率；与 `data/pool_registry.json` 及现网白名单比对真实覆盖率（`V4_UNRESOLVED` 视为未覆盖，格式错误报错拒绝静默）；分片按块号数值严格排序。
- `tools.chain_census.state_rebuild`：创世流动性事件回放与状态重建（V2 向后查找最后 Sync；V3/V4 从创世回放 Initialize/Mint/Burn 维护真实完整 tick 表）；在窗口结束块与链上快照逐池完全相等比对（闸门验证通过率要求 $\ge 99\%$，未验证池子剔除并计数）。
- `tools.chain_census.replay`：离线机会量化；复用现网 `local_quote_two_leg`、`search_optimal_size`、`quote_leg_v2`、`quote_leg_v3_v4`；实现数学精确边际剪枝（凹收益边际判定）；按 verified 路径真实中价计算代币美元估值与严格 decimals（禁止默认 18）；各现网过滤条件独立判定（不短路）。
- `tools.chain_census.attribution`：识别对手（车队）循环套利交易；用池元数据推导代币流向并强制首尾衔接环路与同币闭环；输出 `{token, raw_amount, usd|null}`（禁止默认 /1e18）；按滞后块数 $\ge 1$、池/代币/方向一致性及块内最小 tx_index 严格一对一归因。
- `tools.chain_census.crosscheck`：与现网实盘 `shadow_orders.jsonl` 交叉复算，输出决策一致率、相对差分布（p50/p90）及差异原因；$n < 20$ 标 DEGENERATE，结论句由数值变量动态合成。
- `tools.chain_census.report`：分段组合量化指标与现网过滤漏斗（各过滤行为独立边际计数、非累加；理论净利为峰值之上界；缺失字段计入 missing_field 不默认填值；未归因输出 null；报告输出 from/to block 范围；$n < 20$ 标 DEGENERATE）。

---

## 运行流程（标准三步法）

为了避免占用节点机（172.31.19.150，实盘同机）的 CPU 资源，计算密集型任务（回放与报告）必须离线转移到 Mac 或 U26D 进行。

### 步骤 1：节点机采集日志与创世事件（低调度优先级、限速 30 RPS）
```bash
nice -n 19 ionice -c3 python3 -m tools.chain_census.collect \
  --rpc http://172.31.19.150:8547 \
  --from-block 78600000 \
  --to-block 78650000 \
  --out /home/ubuntu/census/shards \
  --batch-blocks 50 \
  --shard-blocks 1000 \
  --max-rps 30
```
> **注意**：限速器受锁保护，请勿同时启动多个 collect 实例并行运行。

### 步骤 2：节点机快照闸门（窗口结束块 B 紧随拍下快照）
```bash
# 要求 B >= head - 100，否则拒绝执行以防历史 state 被节点 prune 掉
nice -n 19 ionice -c3 python3 -m tools.chain_census.collect snapshot \
  --rpc http://172.31.19.150:8547 \
  --block 78650000 \
  --universe /home/ubuntu/census/universe.json \
  --out /home/ubuntu/census/snapshot_78650000.json
```

### 步骤 3：数据转移至 Mac/U26D 离线回放与报告
```bash
# 拷贝数据到离线机器
scp -r ubuntu@172.31.19.150:/home/ubuntu/census/shards ./data/census_shards/
scp ubuntu@172.31.19.150:/home/ubuntu/census/snapshot_78650000.json ./data/

# 离线执行 Universe、Replay、Attribution 与 Report
python3 -m tools.chain_census.universe \
  --shards-dir data/census_shards \
  --registry data/pool_registry.json \
  --out reports/universe_coverage.json

python3 -m tools.chain_census.replay \
  --shards-dir data/census_shards \
  --universe reports/universe_coverage.json \
  --snapshot data/snapshot_78650000.json \
  --tax-cache config/rh_tax_probe_cache.json \
  --out reports/episodes.json

python3 -m tools.chain_census.attribution \
  --shards-dir data/census_shards \
  --universe reports/universe_coverage.json \
  --episodes reports/episodes.json \
  --out reports/attributed_episodes.json

python3 -m tools.chain_census.report \
  --episodes reports/attributed_episodes.json \
  --out-json reports/census_report.json \
  --out-md reports/census_report.md
```

---

## 基准测试与资源预估说明 (Benchmarking & Resource Estimates)

### 实机基准测试 (bench)
由于生产节点负载与链上瞬时事件密度存在波动，严禁未经测算宣称"实盘干扰接近 0"。
在正式拉取长周期数据前，必须在**非实盘时段（无订单活跃时）**在节点机上执行 1000 块 bench 实测：
```bash
# 节点机执行 1,000 块基准实测
time nice -n 19 ionice -c3 python3 -m tools.chain_census.collect \
  --rpc http://172.31.19.150:8547 \
  --from-block 78640000 \
  --to-block 78641000 \
  --out /tmp/census_bench \
  --batch-blocks 50 \
  --max-rps 30
```
记录：耗时（秒）、日志条数、生成 `.jsonl.gz` 字节大小、top 命令显示的节点进程 CPU 峰值。再根据这 1000 块的实测数值线性外推目标区间的耗时与磁盘需求。

### 当前阶段资源预估 (ESTIMATE，待节点机 bench 实测修正)

> **注**：以下所有数字均标记为 **ESTIMATE**，来源于模拟日志测试数据与初步外推。

| 资源维度 | 10,000 块估算值 (ESTIMATE) | 说明 |
| :--- | :--- | :--- |
| **RPC 请求数** | 约 200 ~ 350 次 (ESTIMATE) | 包含窗口日志分批与超限二分重试；以 30 RPS 限速约需 7~12 秒。 |
| **磁盘占用 (Gzip)** | 约 3.0 ~ 10.0 MB (ESTIMATE) | 视 RH 链交易活跃度而定，每块约 1~4 条 Swap/Sync/Liquidity 事件。 |
| **内存峰值 (RAM)** | 约 150 ~ 300 MB (ESTIMATE) | 内存占用主要在离线回放端（维护完整 Tick 表与拓扑），节点机仅流式压缩。 |
| **CPU 影响 (节点机)** | 待 bench 测量 (ESTIMATE) | 通过 `nice 19` 降为最低调度优先级，但仍需通过 bench 测定实际上下文切换开销。 |

---

## 反虚构与数据纪律

1. **DEGENERATE 规则**：样本数 $n < 20$ 的任何分段或统计，一律标记为 `DEGENERATE`，报告结论句动态拼装数字，绝不写死主观结论。
2. **禁止 24h 虚构外推**：利润统计严格为所采集块区间的真实合计值，严禁线性外推 24 小时理论值。
3. **真实代币估值**：小数位从真实代币元数据获取，禁止默认 18；无有效美元兑换中价路径者标为 null，禁止以 ETH 价格替代。
4. **状态正确性闸门**：全量比对链上快照，一致率低于 99% 的 venue 整体标为 `STATE_UNVERIFIED` 并剔除统计。
