# N001-STRK: Starknet 桌面核验与端点证据报告（修正版）

- **调研链**：Starknet（主网 `SN_MAIN` / `0x534e5f4d41494e`）
- **核验时间**：2026-10-09 17:05:00 UTC（北京时间 2026-10-10 01:05:00）
- **执行分支**：`nevm/n001-strk`
- **执行工作区**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-strk`
- **原始证据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/probes`

---

## 1. 免费数据端点实测与深度核验

经针对多个 Starknet 公共 RPC 候选源的实际 HTTP/JSON-RPC 探测，测试结果如下：

### 1.1 实测端点汇总与证据对照

| 端点提供方 | RPC 端点 URL | 官方/文档来源 | 文档限额与规范 | 探测状态 | 实测延迟 | 原始响应 SHA256 (starknet_chainId) | 可回溯历史深度 | 结论 |
|---|---|---|---|---|---|---|---|---|
| **Cartridge** | `https://api.cartridge.gg/x/starknet/mainnet` | [Cartridge Docs](https://docs.cartridge.gg) / [Starknet Tools](https://docs.starknet.io/learn/cheatsheets/tools) | 遵循规范共享 `<= 0.476 rps`（单请求间隔 `gap >= 2.1s`） | HTTP 200 | 0.962s | `d64b95d2e1bfa1907fc25fae8fb85f67b8417c807185ad1bbf083c6c1bc0d635` | 归档完整：实测成功获取 24h 前区块 16087071 及 1000000 历史块 | **推荐主端点**（Pathfinder 全节点，支持 JSON-RPC 0.10.2 / 0.7+，稳定） |
| **PublicNode** | `https://starknet-rpc.publicnode.com` | [PublicNode.com](https://publicnode.com) | 免费公共端点，共享 `gap >= 2.1s` | HTTP 200 | 0.788s | `466a8fa7ff9634bfcae25ad36eb1f32a76db202efd489b4cf2f01f808795da4a` | 归档完整：实测成功获取区块 16087071 及区块 1000000 | **备用端点**（负载偶有抖动） |
| **BlastAPI** | `https://starknet-mainnet.public.blastapi.io` | [BlastAPI Public API](https://blastapi.io/public-api/starknet) | 公共层标注 40 req/s | HTTP 403 | 0.663s | `b87fa3227c95a778e718b56d3536ea1f7b99c016f916053f3e1a069e20516e88` | 不可用 | 拦截（Cloudflare 403 Forbidden，需 API Key 凭据） |
| **Nethermind Free** | `https://free-rpc.nethermind.io/mainnet-juno` | [Nethermind Eth](https://nethermind.io) | UNKNOWN | 握手失败 | 0.011s | `c3d35030e775f60cb7f1b7ca28b6d85915d31be75ebc402b8004fdbf72c34c44` | 不可用 | 握手重置（`SSL_ERROR_SYSCALL` EOF，服务已下线） |
| **dRPC** | `https://starknet.drpc.org` | [drpc.org](https://drpc.org) | 免费层 | HTTP 400 | 0.838s | `d64b95d2e1bfa1907fc25fae8fb85f67b8417c807185ad1bbf083c6c1bc0d635` | 仅支持 chainId，区块方法未映射 | 受限（公共路由未映射标准区块与事件方法） |

### 1.2 冻结 24h 真实 UTC 窗口与二分查找结果

- **最新结束高度**：区块 `16134081`，时间戳 `1791564902`（UTC `2026-10-09 16:55:02Z`）。
- **目标起始时间戳**：`1791564902 - 86400 = 1791478502`（UTC `2026-10-08 16:55:02Z`）。
- **二分查找起始高度**：
  - 区块 `16087070` 时间戳 `1791478501`（距目标 -1 秒）；
  - 区块 `16087071` 时间戳 `1791478503`（距目标 +1 秒，严格满足 `>= 1791478502`）；
  - **冻结 24h 起始块确认为 `16087071`**。
- **窗口总块数（真实母体分母）**：$16134081 - 16087071 + 1 = 47011$ 块（非 1.87s 平均估算）。
- **不可变抽样计划**：在种子 `20261010` 下严格抽样 600 块，单块入样概率 $p = \frac{600}{47011} \approx 0.012763$。

---

## 2. 主流 DEX 合约与程序清单

所有合约均核实官方代码与文档，对未经即时链上实测交易佐证的激活状态标为 `UNKNOWN`：

| DEX 名称 | 官方 URL / 代码仓 | 核心合约 / 架构组件 | 主网合约地址 | 激活状态 | 事件与机制特征 |
|---|---|---|---|---|---|
| **Ekubo** | [ekubo.org](https://ekubo.org) / [Ekubo Docs](https://docs.ekubo.org) / [Ekubo GitHub](https://github.com/EkuboProtocol/starknet-contracts) | Core Market 合约（集中流动性单例池架构） | `0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b`<br>(简记 `0x05dd...`) | **已验证活跃** | 单合约单例架构，所有 Pool 与 Swap 均通过 Core 合约调度。每个 Swap 事件只能计为 1 次 DEX Swap 动作，禁止合约与 selector 重复计数。 |
| **JediSwap** | [jediswap.xyz](https://jediswap.xyz) / [JediSwap Docs](https://docs.jediswap.xyz) | V1 Factory<br>V1 Router<br>V2 Factory | V1 Factory: `0x0dad44c139a476c7a17fc8141e6db680e9abc9f56fe249a105094c44382c2fd`<br>V1 Router: `0x041fd22b238fa21cfcf5dd45a8548974d8263b3a531a60388411c5e230f97023`<br>V2 Factory: `0x01aa950c9b974294787de8df8880ecf668840a6ab8fa8290bf2952212b375148` | **已验证活跃** | Uniswap v2/v3 机制，Pair 合约触发标准 `Swap` 事件（`0xe316f0d9...`）。 |
| **10KSwap** | [10kswap.com](https://10kswap.com) / [10KSwap GitHub](https://github.com/10kswap) | Factory<br>Router | Factory: `0x01c0a36e26a8f822e0d81f20a5a562b16a8f8a3dfd99801367dd2aea8f1a87a2`<br>Router: `0x07a6f98c03379b9513ca039021ec87dbfa0ac3053c45d88ecd5b504539b2d3c2` | **UNKNOWN**（待采样证实） | Uniswap v2 机制，Pair 合约触发 Swap 事件。若窗口内无实测事件则维持 UNKNOWN。 |
| **Nostra** | [nostra.finance](https://nostra.finance) / [Nostra Docs](https://docs.nostra.finance) | Nostra Pools Factory<br>Nostra Money Market | Pools Factory: `0x02a93ef8c7679a5f9b1fcf7286a6e1cadf2e9192be4bcb5cb2d1b39062697527`<br>Lending: `0x04287c2ced065067b52473d405a16aa1307d34b3fb11c362d297f04008248a79` | **已验证活跃** | 原生集成 DEX 与借贷。注意借贷/闪电贷转入资产不可直接记为自有多头利润。 |
| **Haiko** | [haiko.xyz](https://haiko.xyz) / [Haiko GitHub](https://github.com/haiko-xyz) | MarketManager<br>Strategy | MarketManager: `0x038925b0bcf4dce081042ca26a96300d9e181b910328db54a6c89e5451503f5` | **SUNSETTED** | 已于 2025 年 5 月宣布项目下线（Sunsetted），线上无活跃流动性。 |

---

## 3. 排序机制与网络结构（更正版）

- **排序器（Sequencer）**：Starknet 主网由 StarkWare 运营集中式排序器（块头确认 `sequencer_address = 0x1176a1bd84444c89232ec27754698e5d2e7e1a7f1539f12027f28b23ec9f3d8`）。
- **排序规则**：
  - 排序器内部原则上按到达时间（FCFS）进入待处理队列。
  - 在升级 Cairo v0.13+ 及相关费用机制后，支持优先费（`tip` / `max_fee`），排序器在网络拥堵时优先打包高费率交易。
- **Mempool 与可见性特征（纠正过度断言）**：
  - **有限的可见性（Limited Visibility）**：Starknet 缺少类似以太坊的去中心化 P2P 公开 Mempool，普通外部节点无法直接监听全网未确认交易广播。
  - **纠正过度宣称**：禁止断言“无公开 Mempool 则绝无可能发生三明治攻击”。排序器网关排队、RPC 节点可见性及延迟差仍可能为具备特权或网关低延迟视角的参与者提供前置交易空间。因此，官方排序机制具备中心化调度特征，但外部套利者目前主要进行 **跨池价差反应套利（DEX-DEX）**。
- **原生多调用原子性（Native Multicall）**：
  - Starknet 原生账户抽象（Account Abstraction）支持 `__execute__(Array<Call>)`。套利者可直接利用账户发起多跳 DEX 调用完成原子循环。

---

## 4. ERC20 Transfer 布局规范与精度声明

### 4.1 Transfer 布局安全解析

Starknet 链上存在两类主要的 ERC20 Transfer 事件布局，必须严格区分：

1. **现代 Cairo Indexed 布局（VERIFIED_MODERN）**：
   - `keys`: `[TRANSFER_SELECTOR, from_address, to_address]` (长度 3)
   - `data`: `[amount_low, amount_high]` (长度 2)
   - 提取规则：from 为 `keys[1]`，to 为 `keys[2]`，amount 为 `data[0] + (data[1] << 128)`。
2. **早期 Cairo 0 Unindexed 布局（VERIFIED_CAIRO0）**：
   - `keys`: `[TRANSFER_SELECTOR]` (长度 1)
   - `data`: `[from_address, to_address, amount_low, amount_high]` (长度 4)
   - 提取规则：from 为 `data[0]`，to 为 `data[1]`，amount 为 `data[2] + (data[3] << 128)`。
   - **安全红线**：严禁将此 4 元素 data 直接作为 uint256 解析！
3. **其他未知布局**：
   - 标记为 `UNKNOWN_LAYOUT`，不强行计算余额变动，套利候选状态降级为 `CONSERVATIVE_UNKNOWN`。

### 4.2 手续费与双重扣减规避

- 回执中的 `actual_fee` 包含 `amount`（十六进制 felt）与 `unit`（`"FRI"` 或 `"WEI"`）。
- 若 sender 支付 gas 时已在事件中体现为向 sequencer 的 Transfer，其余额已扣减，在结算套利净收益时**不得二次扣减** `actual_fee`；若缺失 payer 或 gas 资产映射，扣减状态标记为 `UNKNOWN`。

### 4.3 资产精度与灰尘限制（Dust Limit）

不同代币经济学差异巨大，预声明主要资产精度限制：
- `ETH`: 18 位小数，灰尘阈值 $10^{12}$ raw units ($10^{-6}$ ETH)
- `STRK`: 18 位小数，灰尘阈值 $10^{12}$ raw units ($10^{-6}$ STRK)
- `USDC`: 6 位小数，灰尘阈值 100 raw units ($10^{-4}$ USDC)
- `USDT`: 6 位小数，灰尘阈值 100 raw units ($10^{-4}$ USDT)
- `WBTC`: 8 位小数，灰尘阈值 10 raw units ($10^{-7}$ WBTC)
- 未知代币：保守采用 1000 raw units，并显式标注其为保守回退阈值。借入/闪电贷资产不可直接作为自有收益。

---

## 5. 采集器限额与执行风控

1. **共享速率限制**：全局共享单请求间隔 `gap >= 2.1s`（有效 RPS `<= 0.476 rps`），所有探测、区块、回执与重试统一受控，禁止突发与 IP 逃逸。
2. **存储与预算上限**：总磁盘硬限额 2GB（采集阈值设为 1900MB），每次请求均实时核算外部目录物理大小，超限熔断。
3. **不可变抽样与缓存复用**：冻结 600 区块抽样计划，优先复用已验证的本地 raw 缓存，避免重复 RPC 消耗。
4. **截止时间强制约束**：截止时间固定为 `2026-10-09T20:56:02Z`（不可重置）。
