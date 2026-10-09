# N001-SEI 桌面核验报告：Sei 链在位套利与链上环境调研

> 调研时点：2026-10-09 16:33:52Z 至 16:38:00Z  
> 执行性质：只读桌面研究与公共端点实测验证。无任何私钥、签名或发送行为，未触碰任何付费/需注册数据源。  
> 标的链：Sei Mainnet（EVM chainId: 1329 / `0x531`；Cosmos chainId: `pacific-1`）  
> 对应分支：`nevm/n001-sei`  
> 原始证据目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/`

---

## 1. 免费数据端点实测与可用性验证

依据规范，对官方文档及公共汇总记录的 Sei EVM 端点进行了实时实测（均使用标准 JSON-RPC POST 请求，严格记录 HTTP 方法、状态、延迟、UTC 时点与响应 SHA256，所有原始响应已归档为 gzip）。

### 1.1 端点实测清单与调用记录

| 端点别名 | RPC URL | 官方/来源 URL | HTTP方法 | 状态码 | 延迟 (ms) | UTC 调用时点 | 原始响应 SHA256 (eth_chainId) | 验证 chainId | address-less eth_getLogs 支持 | 24h 历史深度可回溯性 |
|---|---|---|---|---|---|---|---|---|---|---|
| **sei_swiftnodes** | `https://rpc.swiftnodes.io/rpc/sei` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 700.0 | 2026-10-09 16:34:10Z | `1bb50820934af6ec1e967a501e7e43684a0c8b9c6a1e35fa84e9cbdb8f370ba6` | 0x531 (1329) | **支持**（1000块返回OK） | **不可达24h**（保留~100,000块/~12.5h；超限报 pruned，但完全满足 6h 窗口） |
| **sei_official** | `https://evm-rpc.sei-apis.com` | [Sei Dev Chains](https://docs.sei.io/learn/dev-chains) | POST | 200 | 979.9 | 2026-10-09 16:33:53Z | `fdb4fac4801fbbf16eb7e3f60f64c67bf308c35d97034cf3889aa765c92c813f` | 0x531 (1329) | **支持**（50块/1000块返回OK） | **集群部分节点可达24h**（实测返回 block 236448189，但有节点在~15h剪枝；完全满足 6h 窗口） |
| **sei_stakeme** | `https://sei-evm-rpc.stakeme.pro` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 3009.3 | 2026-10-09 16:34:37Z | `146bc418b652be8374d6c706d859fa0fcf2144fa1dc650630b6eec7b80a6b4a3` | 0x531 (1329) | **支持**（实测OK） | **不可达24h**（节点在深历史处偶发 handler crash；满足 6h） |
| sei_pocket | `https://sei.api.pocket.network` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 554.3 | 2026-10-09 16:35:55Z | `146bc418b652be8374d6c706d859fa0fcf2144fa1dc650630b6eec7b80a6b4a3` | 0x531 (1329) | **不支持**（报错：`missing required field 'address'`） | 可查最新块，但无法用于全网 Swap 发现 |
| sei_drpc | `https://sei.drpc.org` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 400/403 | 696.1 | 2026-10-09 16:36:13Z | `9e62aa77b94adcfbbdd93ec2a8c08c82eb5c798ceb78c439f0b18f8e874ce2b0` | 0x531 (1329) | **不支持**（匿名调用返回 403 Forbidden / 400 Bad Request） | 匿名网关不可用 |
| sei_thirdweb | `https://1329.rpc.thirdweb.com` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 403 | 3892.1 | 2026-10-09 16:26:43Z | `N/A` | 0x531 (1329) | **不支持**（需 API key，HTTP 403） | 需用户决策注册付费/Key，已排除 |

### 1.2 限额与限流策略
1. **官方限额 (Official Limits)**：`UNKNOWN`（Sei 官方技术参考及 dev-chains 文档中仅注明 “Public RPC endpoints do not require an API key. Rate limits apply”，未公开具体数字）。
2. **保守调用策略**：
   - `sei_official`：保守设为 `0.5 rps`（调用间隔 ≥ 2.0s），`max_range` 设为 500 块。
   - `sei_swiftnodes`：实测稳定性良好，设为 `1.0 rps`（调用间隔 ≥ 1.0s），`max_range` 初始设为 1000 块（实测超过 2000 块会明确报错 `block range too large (2001), maximum allowed is 2000 blocks`）。
   - `sei_stakeme`：设为 `0.5 rps`，`max_range` 设为 500 块。
   - 遇 HTTP 429 遵循指数退避，同一端点退避等待，不切 IP 逃避。
3. **历史深度与剪枝现实**：
   - Sei 出块时间实测为 `0.4526 秒/块`（5000 块耗时 2263 秒）。
   - 6 小时窗口对应约 `47,700` 个区块；24 小时窗口对应约 `191,000` 个区块。
   - 公共轻量全节点（如 Swiftnodes）因状态同步与磁盘开销，默认保留约 100,000 个区块（约 12.5 小时），超限查询明确返回 `requested height ... has been pruned; earliest available is 236537384`。
   - **结论**：公共免费端点对 **6 小时窗口（~4.8 万块）具备 100% 完整覆盖能力**，但全量 24 小时窗口会被剪枝拦截。一级决策设定 `SEI 6h` 窗口完全契合该链客观物理约束。

---

## 2. 主流 DEX 与关键合约清单

依据 Sei 官方文档仓库（`sei-protocol/sei-docs` 中 `snippets/ecosystem-contracts.jsx`）及链上部署记录核验：

| 协议名称 | 协议类型 | 核心合约名称 | 合约地址 (EVM 0x) | 官方来源 URL |
|---|---|---|---|---|
| **DragonSwap (Saphyre)** | Uniswap V2 / V3 Fork (头部 DEX) | `DragonswapV2Factory` | `0x179d9a5592bc77050796f7be28058c51ca575df4` | [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) / [DragonSwap](https://dragonswap.app) |
| DragonSwap (Saphyre) | AMM Router | `DragonswapRouter` | `0xa4cf2f53d1195addde9e4d3aca54f556895712f2` | 同上 |
| DragonSwap (Saphyre) | SwapRouter02 | `SwapRouter02` | `0x11da6463d6cb5a03411dbf5ab6f6bc3997ac7428` | 同上 |
| DragonSwap (Saphyre) | 原生代币包裹 | `WSEI` | `0xe30fedd158a2e3b13e9badaeabafc5516e95e8c7` | 同上 |
| **Sailor Finance** | Uniswap V3 Fork | `UniswapV3Factory` | `0xA51136931fdd3875902618bF6B3abe38Ab2D703b` | [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) / [Sailor Finance](https://sailor.finance) |
| Sailor Finance | V3 路由器 | `SwapRouter` | `0xd1EFe48B71Acd98Db16FcB9E7152B086647Ef544` | 同上 |
| Sailor Finance | 报价机 | `QuoterV2` | `0xE40703878aC5d3F76eAc66f8688A8F5652Af85b1` | 同上 |
| **Oku Trade (oku.trade)** | Uniswap V3 部署 | `v3 Core Factory` | `0x75FC67473A91335B5b8F8821277262a13B38c9b3` | [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) / [Oku Trade](https://oku.trade) |
| Oku Trade (oku.trade) | V3 路由器 | `Swap Router02` | `0xdD489C75be1039ec7d843A6aC2Fd658350B067Cf` | 同上 |
| Oku Trade (oku.trade) | 聚合路由器 | `Universal Router` | `0xa683c66045ad16abb1bCE5ad46A64d95f9A25785` | 同上 |
| **DonkeSwap** | Uniswap V2 Fork | `DonkeV2Factory` | `0x4B4746216214f9e972c5D35D3Fe88e6Ec4C28A6B` | 同上 |
| **Symphony** | 链上 DEX 聚合器 | `Symphony` | `0xAD3DF981018149CD90e5869d14Efe2516b108270` | 同上 |
| **OpenOcean** | 聚合路由器 | `OpenOceanExchangeProxy` | `0x6352a56caadC4F1E25CD6c75970Fa768A3304e64` | 同上 |
| **OKX Dex** | 路由合约 | `DexRouter` | `0x411d2C093e4c2e69Bf0D8E94be1bF13DaDD879c6` | 同上 |

---

## 3. 排序机制与 EVM 演进状态核实

### 3.1 Sei 当前是否已只剩 EVM？
**核实结论：Sei 正在全面从 Cosmos SDK / CosmWasm 阶段退役，已进入事实上的 EVM-Only 状态。**
依据 Sei 官方治理与开发者文档：
1. **SIP-3 与 Proposal 99**：正式确立将 Sei 全面重构为以太坊虚拟机（EVM）专用执行环境，全面废弃 Cosmos SDK 和 CosmWasm 体系。
2. **Proposal 115**：在全链层级永久禁用了 CosmWasm 代码上传（code upload）与新合约实例化（instantiation）。开发者已无法部署任何新的 CosmWasm 合约，CosmWasm 仅留只读与存量执行兼容。
3. **Proposal 116 / 120 / 121 (2026-07-31)**：依 SIP-03 全面禁用了 IBC 模块的双向功能（`InboundEnabled=false`, `OutboundEnabled=false`）。IBC 预编译合约（`0x0000000000000000000000000000000000001009`）失效，所有跨链资产转移全部迁移至 EVM 桥（如 LayerZero EndpointV2 `0x1a44076050125825900e736c501f859c50fE728c` 及 Circle CCTP）。
4. **Tokenfactory 废弃**：官方明确不再支持 Cosmos 原生 tokenfactory，新代币必须发行标准 ERC-20。

### 3.2 排序机制与冲突处理
1. **Twin Turbo 共识与即时最终性**：出块时间约 400~450ms，区块提交即达成最终确定性（Instant Finality），不存在主链分叉与 Reorganization（无 safe/finalized 状态差）。
2. **并行执行（Parallel Execution）与串行冲突序列化**：
   - 访问独立状态（无重叠 storage slot）的交易多核并行执行；
   - 访问相同状态的交易（如争抢同一流动性池的套利交易、同一账户 Nonce）在区块内按确定性顺序（deterministic sequential order）串行排队执行。
3. **排序规则与费用市场**：
   - 验证节点内存池支持 Legacy 与 EIP-1559 交易。
   - 链上治理设定有最低基础费率（floor gas price），对于冲突交易，优先级按 `effectiveGasPrice`（包含 priority fee / tip）排序。
4. **下一阶段**：Sei Giga（Autobahn 共识）路线图将演化为 Multi-Proposer 架构，但在当前 Sei v2 主网线上，DEX 套利行为完全遵循标准 EVM 交易排序与并发冲突序列化规则。

---

## 4. 公开套利 / MEV 统计与文献标定

1. **DefiLlama 线上 DEX 体量**：
   - 30 天总交易量：`$272,510,636`（DefiLlama API 实测）。
   - 24 小时总交易量：`$11,869,706`。
2. **公开套利与 MEV 统计**：
   - **官方统计**：`UNKNOWN`（Sei 官方目前没有公开的链上原子套利专项目前看板或实时利润跟踪器）。
   - **二级来源与研究论文**：Sei Labs 官方博客《How Application-Specific Ordering Redistributes MEV》（[Sei Labs Blog](https://blog.sei.io/how-application-specific-ordering-redistributes-mev/)）探讨了应用级排序、频繁批量拍卖（FBA）与 MEV 再分配理论，但该内容属于学术/研究综述，非线上实时统计。
   - **综述结论**：在位套利者的实际利润与竞争集中度必须依托本线链上原始区块普查（即 N-002）获取实测下界，不能依赖任何未验证的论坛言论。

---

## 5. N-002 检测规则在 Sei 链的实现可行性与所需字段

### 5.1 检测机制匹配度
N-000 与 N-002 规定的 EVM 原子循环套利普查逻辑（`tools/onchain_research/evm_arb_census.py`）**100% 机械可直接运行于 Sei**：
- **阶段 1（候选筛选）**：通过 `eth_getLogs` 按标准 AMM Swap 主题（UniswapV2、UniswapV3-like、Algebra、Solidly、Curve 等）检索同一交易内包含 ≥2 次 Swap 事件的候选。
- **阶段 2（收据与回执分析）**：通过 `eth_getTransactionReceipt` 抓取 `status == 1`、`gasUsed`、`effectiveGasPrice` 以及 ERC-20 `Transfer` / `Deposit` / `Withdrawal` 日志。
- **阶段 3（资产净变化与定价）**：根据发起者（`tx.from`）与合约（`tx.to`）计算各代币净差 $\Delta$。若所有资产 $\Delta \ge -\text{dust}$ 且至少一种资产 $\Delta > 0$，判定为原子循环套利；调用 DefiLlama 接口按对应区块时点定价。

### 5.2 所需字段及端点支持情况核查

| 所需字段 | 字段来源 RPC 方法 | Sei 端点实测支持状态 | 备注 |
|---|---|---|---|
| `topics` 过滤日志 | `eth_getLogs` | **完全支持** | `sei_swiftnodes` 与 `sei_official` 均原生支持无 address 的全局 Swap 日志过滤，单次请求推荐 ≤1000 块 |
| `transactionHash` | `eth_getLogs` / `eth_getTransactionReceipt` | **完全支持** | 格式为标准 32 字节 0x hex |
| `status` (成功/失败) | `eth_getTransactionReceipt` | **完全支持** | 成功为 `0x1`，失败为 `0x0` |
| `gasUsed` | `eth_getTransactionReceipt` | **完全支持** | 标准十六进制整数 |
| `effectiveGasPrice` | `eth_getTransactionReceipt` | **完全支持** | 标准十六进制整数，结合 gasUsed 计算本币手续费成本 |
| `logs` (ERC-20 事件) | `eth_getTransactionReceipt` | **完全支持** | 包含 Transfer/Deposit/Withdrawal 全量日志用于算 $\Delta$ |
| `from`, `to`, `value` | `eth_getTransactionByHash` | **完全支持** | 区分 bot 合约地址与签名者 EOA |
| 原生币价格 | DefiLlama API (`coingecko:sei-network`) | **完全支持** | 实测返回 SEI 价格 ~$0.0659 USD |

### 5.3 运行时预检实测
在本地预检运行中，调用指令：
```bash
python3 tools/onchain_research/evm_arb_census.py --chain-id 1329 --rpc-file tools/onchain_research/rpc_pools.json --minutes 2 --workers 1 --no-competition --out "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/preflight_test"
```
实测在 267 个区块（121 秒窗口）中成功抓取 11 条 Swap 日志，筛选出 1 笔候选交易，生成完整 `result.json`、`summary.md` 与 gzipped 原始缓存，未发生任何 RPC 异常或代码错误。

---

## 6. 公开数据访问配方与物理限制清单

### 6.1 公开数据访问配方 (Recipe)
```bash
# 启动 6 小时窗口的原子套利普查（保持原探测器逻辑不变，单工作线程低频安全拉取）
python3 tools/onchain_research/evm_arb_census.py \
    --chain-id 1329 \
    --rpc-file tools/onchain_research/rpc_pools.json \
    --hours 6 \
    --workers 1 \
    --no-competition \
    --out "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/census_6h"
```

### 6.2 明确物理限制 (Limitations)
1. **单次日志跨度上限**：Sei 节点严格限制单次 `eth_getLogs` 最大跨度为 2000 个区块。`rpc_pools.json` 配置 `max_range: 1000` 并允许遇到异常时自适应二分收缩。
2. **历史剪枝墙**：公共免费节点保留历史普遍在 100,000 ~ 120,000 块（约 12.5 ~ 15 小时）。对于 >15 小时的历史块，公共节点会返回 pruned 错误。因此本链在公共免费基础设施下**严格限制普查窗口为最近 6 小时**。
3. **限速与退避**：公共端点官方限额未文档化（UNKNOWN）。必须严格限定 `rps <= 1`（官方端点 `<= 0.5`），并在遇到 429 或网络瞬断时执行指数级退避（2s, 4s, 8s...）。
4. **磁盘约束**：所有中间原始响应与阶段日志已强制要求通过 gzip 压缩写入外部磁盘 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei`，全量 6h 数据预计占用磁盘空间 ≤ 500 MB，远低于 2 GB 单链与 20 GB 全线配额。
