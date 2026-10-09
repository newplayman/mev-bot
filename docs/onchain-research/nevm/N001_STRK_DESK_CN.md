# N001-STRK: Starknet 桌面核验与端点证据报告

- **调研链**：Starknet（主网 `SN_MAIN` / `0x534e5f4d41494e`）
- **核验时间**：2026-10-09 16:52:00 UTC（北京时间 2026-10-10 00:52:00）
- **执行分支**：`nevm/n001-strk`
- **执行工作区**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-strk`
- **原始证据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/probes`

---

## 1. 免费数据端点实测与深度核验

经针对多个 Starknet 公共 RPC 候选源的实际 HTTP/JSON-RPC 探测，测试结果如下：

### 1.1 实测端点汇总与证据对照

| 端点提供方 | RPC 端点 URL | 官方/文档来源 | 文档限额 | 探测状态 | 实测延迟 | 原始响应 SHA256 (starknet_chainId) | 可回溯历史深度 | 结论 |
|---|---|---|---|---|---|---|---|---|
| **Cartridge** | `https://api.cartridge.gg/x/starknet/mainnet` | [Cartridge Docs](https://docs.cartridge.gg) / [Starknet Tools](https://docs.starknet.io/learn/cheatsheets/tools) | UNKNOWN（公开免费端点无明确官方限额，保守采用 0.5 rps / 最大 5 rps） | HTTP 200 | 0.962s | `d64b95d2e1bfa1907fc25fae8fb85f67b8417c807185ad1bbf083c6c1bc0d635` | 归档完整：实测成功获取 24h 前区块 16085000 及 1000000 历史块 | **推荐主端点**（Pathfinder 全节点，支持 JSON-RPC 0.10.2 / 0.7+，稳定） |
| **PublicNode** | `https://starknet-rpc.publicnode.com` | [PublicNode.com](https://publicnode.com) | UNKNOWN（免费公共端点，保守 0.5 rps） | HTTP 200 | 0.788s | `466a8fa7ff9634bfcae25ad36eb1f32a76db202efd489b4cf2f01f808795da4a` | 归档完整：实测成功获取区块 16085000（24.7h 前）及区块 1000000 | **备用端点**（负载偶有抖动） |
| **BlastAPI** | `https://starknet-mainnet.public.blastapi.io` | [BlastAPI Public API](https://blastapi.io/public-api/starknet) | 文档注明公共层 40 req/s | HTTP 403 | 0.663s | `b87fa3227c95a778e718b56d3536ea1f7b99c016f916053f3e1a069e20516e88` | 不可用 | 拦截（Cloudflare 403 Forbidden，需 API Key 或特定凭据） |
| **Nethermind Free** | `https://free-rpc.nethermind.io/mainnet-juno` | [Nethermind Eth](https://nethermind.io) | UNKNOWN | 握手失败 | 0.011s | `c3d35030e775f60cb7f1b7ca28b6d85915d31be75ebc402b8004fdbf72c34c44` | 不可用 | 握手被重置（`SSL_ERROR_SYSCALL` EOF 违规，服务已下线或封锁） |
| **dRPC** | `https://starknet.drpc.org` | [drpc.org](https://drpc.org) | 免费层 | HTTP 400 | 0.838s | `d64b95d2e1bfa1907fc25fae8fb85f67b8417c807185ad1bbf083c6c1bc0d635` | 仅支持 chainId，区块方法提示方法不存在 | 受限（公共路由未映射标准 starknet_* 区块与事件方法） |

### 1.2 历史深度与出块速度实测

- **最新高度探测**：区块 16133015，时间戳 `1791562980`（UTC `2026-10-09 16:23:00`）。
- **10000 块前高度**：区块 16123015，时间戳 `1791544284`，时间差 18696 秒，**平均出块间隔 = 1.87 秒**。
- **24 小时历史窗口实测**：
  - 采样历史区块：区块 `16085000`
  - 区块时间戳：`1791473957`（UTC `2026-10-08 15:39:17`）
  - 距最新块时间差：`89023 秒`（`24.73 小时`，完全覆盖 ≥24h 窗口）
  - 状态：HTTP 200，Cartridge 与 PublicNode 均完整返回区块头与交易哈希列表。
- **深度归档验证**：成功拉取区块 `1000000`，证明免费节点保留全历史状态/归档能力。
- **原始响应留存**：所有探测原始响应均已压缩存储于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/probes/`，校验清单位于 `manifest.json`。

---

## 2. 主流 DEX 合约与程序清单

| DEX 名称 | 官方 URL / 代码仓 | 核心合约 / 架构组件 | 主网合约地址 | 事件与机制特征 |
|---|---|---|---|---|
| **Ekubo** | [Ekubo Protocol 官网](https://ekubo.org) / [Ekubo Docs](https://docs.ekubo.org) / [Ekubo GitHub](https://github.com/EkuboProtocol/starknet-contracts) | Core Market 合约（集中流动性单例池架构） | `0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b`<br>(简记 `0x05dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b`) | 单合约单例架构（类似 Uniswap v4），所有 Pool 与 Swap 均通过 Core 合约调度；官方开源套利机器人示范仓 [`atomic-arbitrage-bot`](https://github.com/EkuboProtocol/atomic-arbitrage-bot) |
| **JediSwap** | [JediSwap 官网](https://jediswap.xyz) / [JediSwap Docs](https://docs.jediswap.xyz) | V1 Factory<br>V1 Router<br>V2 Factory | V1 Factory: `0x0dad44c139a476c7a17fc8141e6db680e9abc9f56fe249a105094c44382c2fd`<br>V1 Router: `0x041fd22b238fa21cfcf5dd45a8548974d8263b3a531a60388411c5e230f97023`<br>V2 Factory: `0x01aa950c9b974294787de8df8880ecf668840a6ab8fa8290bf2952212b375148` | Uniswap v2/v3 机制移植 Cairo，Pair 合约触发 `Swap` 事件 |
| **10KSwap** | [10KSwap 官网](https://10kswap.com) / [10KSwap GitHub](https://github.com/10kswap) | Factory<br>Router | Factory: `0x01c0a36e26a8f822e0d81f20a5a562b16a8f8a3dfd99801367dd2aea8f1a87a2`<br>Router: `0x07a6f98c03379b9513ca039021ec87dbfa0ac3053c45d88ecd5b504539b2d3c2` | Uniswap v2 Cairo 实现，Pair 合约触发 `Swap` 事件 |
| **Nostra** | [Nostra Finance 官网](https://nostra.finance) / [Nostra Docs](https://docs.nostra.finance) | Nostra Pools Factory<br>Nostra Money Market | Pools Factory: `0x02a93ef8c7679a5f9b1fcf7286a6e1cadf2e9192be4bcb5cb2d1b39062697527`<br>Lending: `0x04287c2ced065067b52473d405a16aa1307d34b3fb11c362d297f04008248a79` | 原生集成 DEX 与借贷市场，Pair 合约管理流动性并触发 Swap |
| **Haiko** | [Haiko 官网](https://haiko.xyz) / [Haiko GitHub](https://github.com/haiko-xyz) | MarketManager<br>ReplicatingStrategy | MarketManager: `0x038925b0bcf4dce081042ca26a96300d9e181b910328db54a6c89e5451503f5`<br>Strategy: `0x02ffce9d48390d497f7dfafa9dfd22025d9c285135bcc26c955aea8741f081d2` | **状态说明**：DefiLlama 记录其于 2025-05-13 宣布 Project Sunset，当前线上活跃交易极低，仅作历史兼容收录 |

---

## 3. 排序机制与网络结构

- **排序器（Sequencer）**：Starknet 主网当前由 StarkWare 运营集中式排序器（探测块头中确认为 `sequencer_address = 0x1176a1bd84444c89232ec27754698e5d2e7e1a7f1539f12027f28b23ec9f3d8`）。
- **排序规则**：
  - 排序器内部按时间先后（FCFS）进入 pending 队列执行。
  - 在升级 Cairo v0.13+ 及相关费用机制后，引入了优先费市场（`tip` / `max_fee`），排序器在网络拥堵时优先打包高费率交易。
- **Mempool 特征**：
  - Starknet 没有类似以太坊的公开 P2P Mempool。交易由用户/客户端直连 RPC Gateway 或 Feeder Gateway 转发至中心排序器。
  - 普通外部套利者无法在公开 P2P 广播中直接监听未决交易（Pending Transactions），套利以 **跨池价差反应套利（DEX-DEX）** 和 **CEX-DEX 延迟对冲** 为主。
- **原生多调用原子性（Native Multicall）**：
  - Starknet 具备原生账户抽象（Account Abstraction）。所有标准账户（如 OpenZeppelin, ArgentX, Braavos）原生支持 `__execute__` 传入 `Array<Call>`。
  - **套利者无需部署独立智能合约**，可直接利用自身账户地址发起多跳交易（如 Call 1: Ekubo swap, Call 2: JediSwap swap），在单一交易中原子完成循环闭环。

---

## 4. 公开套利与 MEV 统计（二级来源标注）

1. **Flashbots 社区定量研究**（[论坛帖子，二级社区来源](https://collective.flashbots.net/t/maximal-arbitrage-value-in-starknet-nostra-v2-arbitrage-quantification/3792)）：
   - 标题：“Maximal Arbitrage Value in Starknet: Nostra v2 Arbitrage Quantification”
   - 核心发现：Starknet 上的套利机会以 Nostra 与 Ekubo 之间的 DEX-DEX 价差以及与 Binance 等主流 CEX 之间的价差为主。由于集中排序器无公开内存池，无三明治攻击（Sandwiching），主要是原子双向价差套利。
2. **HackerNoon 行业分析**（[媒体文章，二级来源](https://hackernoon.com/understanding-maximal-extractable-value-on-starknet)）：
   - 讨论了 Starknet 架构下的 MEV 边界，明确指出 Ekubo↔Nostra 是最常见的原子闭环交易对。
3. **Ekubo 官方开源套利范式**（[Ekubo GitHub 官方开源库](https://github.com/EkuboProtocol/atomic-arbitrage-bot)）：
   - Ekubo 官方团队开源了 `@ekubo/atomic-arbitrage-bot`，通过其公开 Router API 与 RPC，轮询不同尺度的代币输入进行原子闭环收益搜索。

---

## 5. N-002 数据获取配方与字段可行性核验

### 5.1 字段映射与可用性判定

| N-002 所需字段 | Starknet 字段名称与路径 | 获取方式与 RPC 方法 | 验证状态 |
|---|---|---|---|
| **签名者 / 发送者** | `sender_address` (251-bit felt) | `starknet_getBlockWithTxs` 或 `starknet_getTransactionByHash` | **可用且已实测验证** |
| **资产转移 Δ** | ERC20 `Transfer` 事件：<br>- `from`: `keys[1]`<br>- `to`: `keys[2]`<br>- `amount`: `data[0] + (data[1] << 128)`<br>- `token`: `from_address` | `starknet_getEvents`（selector `0x99cd8bde557814842a3121e8ddfd433a539b8c9f14bf31ebf108d12e6196e9`）或查 Receipt `events` | **可用且已实测验证** |
| **DEX Swap 事件** | - Ekubo Core: `from_address == 0x05dd...` 且包含 Swap 事件<br>- Jedi/Nostra/10K: Pair 地址触发对应 Swap 事件 | Receipt 内的 `events` 数组 | **可用且已实测验证** |
| **交易手续费** | `actual_fee.amount` (hex felt), `actual_fee.unit` ("WEI" 或 "FRI") | `starknet_getTransactionReceipt` | **可用且已实测验证** |
| **失败交易与状态** | `execution_status` ("SUCCEEDED" / "REVERTED") | `starknet_getTransactionReceipt` | **可用且已实测验证**（Reverted 交易仍记费） |

### 5.2 规范数据采集配方（Recipe）

```python
# 1. 查询 24h 高度范围 [block_start, block_end]
# 2. 批量拉取 Transfer 事件 (from_block 到 to_block, keys=[TRANSFER_SELECTOR])
#    TRANSFER_SELECTOR = "0x99cd8bde557814842a3121e8ddfd433a539b8c9f14bf31ebf108d12e6196e9"
# 3. 按 transaction_hash 聚合事件
# 4. 获取对应的交易详情与回执（getTransactionReceipt）
# 5. 校验：
#    - 存在 sender 的资产净变化（Δ）
#    - 涉及 ≥2 个已知 DEX（如 Ekubo, JediSwap, Nostra, 10KSwap）的合约交互/Swap
#    - 满足原子循环套利定义：各资产 Δ >= -dust，且至少一项 > 0
```

### 5.3 限额与风控策略

1. **调用限额**：Cartridge 公共 RPC 保守控制在 `<=0.5 rps` 至 `<=2 rps`，突发不超过 `5 rps`。
2. **退避机制**：遇到 HTTP 429 或 5xx，采用指数退避（初始 2s，乘子 2x，最大 30s）。
3. **只读合规**：绝不发起广播、签名或私钥相关行为，所有测试与采集仅限标准 JSON-RPC 只读方法。
4. **存储与压缩**：所有原始采集响应均采用 gzip 格式直接落盘至外部磁盘 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk`。
