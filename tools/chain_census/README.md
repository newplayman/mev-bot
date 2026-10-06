# Robinhood 链全链套利机会普查 P1 离线/只读研究工具

本项目为 Robinhood 链（Chain ID: 4663）全链套利机会普查工具集，通过自建全节点（无 RU 限制）拉取全链池子与全部 Swap/Sync 事件，量化可做机会全集。
**纯研究工具：只读、不签名、不发交易、不改动任何生产实盘代码。**

---

## 模块架构

- `tools.chain_census.collect`：按块分批 `eth_getLogs` 拉取 V2 Sync/Swap、V3 Swap、V4 Swap/Initialize/ModifyLiquidity 及各工厂事件，写入分片压缩 JSONL（`.jsonl.gz`），支持断点续拉、速率限制与低调度优先级。
- `tools.chain_census.universe`：从工厂事件和 Swap 事件构建全链池子全集，并与现网生产注册表对比覆盖率。
- `tools.chain_census.replay`：按块回放事件维护池子储备与集中流动性状态，在每块末使用 `local_quote` 精确报价求两腿与三腿最大理论净利润。
- `tools.chain_census.attribution`：识别区间内链上对手（车队）循环套利交易，与回放机会做归因匹配（吃掉比例、滞后块数、块内 idx）。
- `tools.chain_census.report`：按 32 种分段组合输出多维度量化指标、现网过滤拦截漏斗及 Markdown/JSON 报告（严格执行 $n<20$ 标 DEGENERATE 纪律）。

---

## 节点机运行指南

节点机（172.31.19.150，8核，实盘同机运行）上建议使用最低 CPU 与 I/O 优先级运行：

### 1. 分批采集事件日志 (Resumable Collection)
```bash
nice -n 19 ionice -c3 python3 -m tools.chain_census.collect \
  --rpc http://172.31.19.150:8547 \
  --from-block 78600000 \
  --to-block 78650000 \
  --out /home/ubuntu/census/shards \
  --batch-blocks 50 \
  --shard-blocks 1000 \
  --max-rps 50
```

### 2. 全链池子全集与覆盖对比 (Universe Construction)
```bash
python3 -m tools.chain_census.universe \
  --shards-dir /home/ubuntu/census/shards \
  --registry data/pool_registry.json \
  --out reports/census/universe_coverage.json
```

### 3. 按块状态回放与两腿/三腿机会量化 (Replay & Opportunity Search)
```bash
python3 -m tools.chain_census.replay \
  --shards-dir /home/ubuntu/census/shards \
  --registry data/pool_registry.json \
  --tax-cache data/rh_tax_probe_cache.json \
  --out reports/census/opportunities.json \
  --top-n 20 \
  --min-excess-bps 3.0 \
  --max-close-le1-frac 0.10
```

### 4. 对手循环套利归因匹配 (Attribution)
```bash
python3 -m tools.chain_census.attribution \
  --shards-dir /home/ubuntu/census/shards \
  --episodes reports/census/opportunities.json \
  --out reports/census/attributed.json
```

### 5. 生成分段分析与漏斗报告 (Reporting)
```bash
python3 -m tools.chain_census.report \
  --episodes reports/census/attributed.json \
  --out-json reports/census/census_report.json \
  --out-md reports/census/census_report.md
```

---

## 资源消耗预估 (按测试数据外推，严格注明为估算)

> **注**：以下指标基于测试环境模拟数据与 RH 链历史日志密度外推，仅供运维资源规划参考。实际消耗受链上瞬时拥堵与交易活跃度影响。

| 资源维度 | 每 1 万块估算值 | 估算依据与说明 |
| :--- | :--- | :--- |
| **RPC 调用次数** | **约 200 次** | `--batch-blocks 50` 时，10,000 块对应 200 次 `eth_getLogs` 请求。以 `--max-rps 50` 速率耗时约 4~10 秒。 |
| **磁盘占用 (Gzip)** | **约 2.0 ~ 8.0 MB** | RH 链平均每块 1~3 笔相关 Swap/Sync 事件，1 万块约 10,000~30,000 条日志；每条 Gzip 后约 150~250 字节。 |
| **内存峰值 (RAM)** | **约 120 ~ 250 MB** | 维护全链活跃池子状态（约 500~1,500 个池子）及 Top N 代币三元环拓扑，内存开销极低。 |
| **CPU 时间 (Collect)** | **约 1.5 ~ 3.0 秒** | 主要是网络 I/O 等待与 Gzip 流式压缩，单核 CPU 占用率 < 5%。 |
| **CPU 时间 (Replay)** | **约 6.0 ~ 15.0 秒** | 本地 `local_quote` 纯整数运算及三腿网格搜索，单核轻量级计算。 |
| **实盘同机干扰** | **接近 0** | 内置 `os.nice(19)` + 外置 `ionice -c3`（Idle 模式），仅在系统空闲时消耗 CPU 与磁盘 I/O，不抢占实盘低延迟引擎资源。 |

---

## 反虚构与数据纪律

1. **DEGENERATE 规则**：样本数 $n < 20$ 的任何分段，一律标记为 `DEGENERATE`，不作为横向策略优劣对比依据。
2. **禁止 24h 虚构外推**：利润统计严格为所采集块区间的真实合计值，严禁线性外推 24 小时理论值。
3. **对手毛利真实性**：对手循环套利毛利严格基于链上日志真实金额推导；非标准或不可推导金额一律记录为 `null`。
