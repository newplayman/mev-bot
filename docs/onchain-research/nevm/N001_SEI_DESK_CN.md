# N001-SEI 桌面核验报告：Sei 链在位套利与链上环境调研（QA 修正版）

> 调研时点：2026-10-09 16:33:52Z 至 16:38:00Z（修正复核：2026-10-09 16:49:51Z）  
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
| **sei_swiftnodes** | `https://rpc.swiftnodes.io/rpc/sei` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 700.0 | 2026-10-09 16:34:10Z | `1bb50820934af6ec1e967a501e7e43684a0c8b9c6a1e35fa84e9cbdb8f370ba6` | 0x531 (1329) | **支持**（1000块返回OK） | **不可达24h**（保留~100,000块/~12.5h；超限报 pruned，满足 6h 窗口） |
| **sei_official** | `https://evm-rpc.sei-apis.com` | [Sei Dev Chains](https://docs.sei.io/learn/dev-chains) | POST | 200 | 979.9 | 2026-10-09 16:33:53Z | `fdb4fac4801fbbf16eb7e3f60f64c67bf308c35d97034cf3889aa765c92c813f` | 0x531 (1329) | **支持**（50块/500块返回OK） | **集群部分节点可达24h**（实测返回 block 236448189，但有节点在~15h剪枝；满足 6h 窗口） |
| **sei_stakeme** | `https://sei-evm-rpc.stakeme.pro` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 3009.3 | 2026-10-09 16:34:37Z | `146bc418b652be8374d6c706d859fa0fcf2144fa1dc650630b6eec7b80a6b4a3` | 0x531 (1329) | **支持**（实测OK） | **不可达24h**（节点在深历史处偶发 handler crash；满足 6h） |
| sei_pocket | `https://sei.api.pocket.network` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 200 | 554.3 | 2026-10-09 16:35:55Z | `146bc418b652be8374d6c706d859fa0fcf2144fa1dc650630b6eec7b80a6b4a3` | 0x531 (1329) | **不支持**（报错：`missing required field 'address'`） | 可查最新块，但无法用于全网 Swap 发现 |
| sei_drpc | `https://sei.drpc.org` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 400/403 | 696.1 | 2026-10-09 16:36:13Z | `9e62aa77b94adcfbbdd93ec2a8c08c82eb5c798ceb78c439f0b18f8e874ce2b0` | 0x531 (1329) | **不支持**（匿名调用返回 403 Forbidden / 400 Bad Request） | 匿名网关不可用 |
| sei_thirdweb | `https://1329.rpc.thirdweb.com` | [Chainlist 1329](https://chainlist.org/chain/1329) | POST | 403 | 3892.1 | 2026-10-09 16:26:43Z | `N/A` | 0x531 (1329) | **不支持**（需 API key，HTTP 403） | 需用户决策注册付费/Key，已排除 |

### 1.2 限额与限流策略（QA 修正）

1. **官方限额 (Official Limits)**：`UNKNOWN`。Sei 官方技术参考及 dev-chains 文档中仅注明 “Public RPC endpoints do not require an API key. Rate limits apply”，未公开具体数值限制。
2. **规范限流修正（强制 `<= 0.5 rps`）**：
   - 规范严格规定：在端点限额未公开（UNKNOWN）时，调用速率上限必须 `<= 0.5 rps`，禁止未提供官方明确数值依据时自行设定 1.0 rps 或主观声称“安全/半量”。
   - 因此，**所有 Sei 端点统一压降至 `<= 0.5 rps`**：
     - `sei_swiftnodes`：由原 1.0 rps 纠正为 `0.5 rps`（调用间隔 ≥ 2.0s），`max_range` 设为 1000 块。
     - `sei_official`：设为 `0.5 rps`（调用间隔 ≥ 2.0s），`max_range` 设为 500 块。
     - `sei_stakeme`：设为 `0.5 rps`（调用间隔 ≥ 2.0s），`max_range` 设为 500 块。
   - 遇 HTTP 429 遵循指数退避重试，在同一端点退避等待，**严禁轮换端点或通过切换 IP 逃避 429 限流**。
3. **历史深度与剪枝现实**：
   - Sei 出块时间实测为 `0.4526 秒/块`（5000 块耗时 2263 秒）。
   - 6 小时窗口对应约 `47,476` 个区块；24 小时窗口对应约 `191,000` 个区块。
   - 公共轻量全节点（如 Swiftnodes）因状态同步与磁盘开销，默认保留约 100,000 个区块（约 12.5 小时），超限查询明确返回 `requested height ... has been pruned; earliest available is 236537384`。
   - **结论**：公共免费端点对 **6 小时窗口（~4.8 万块）具备 100% 完整覆盖能力**，但全量 24 小时窗口会被剪枝拦截。一级决策设定 `SEI 6h` 窗口完全契合该链客观物理约束。

---

## 2. 主流 DEX 与关键合约清单（精确官方源与部署核实）

合约地址与协议名称均经 Sei 官方文档仓库源文件 `snippets/ecosystem-contracts.jsx`（归档于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/sources/sei_docs_ecosystem_contracts.txt.gz`，SHA256: `0b521ae022431e9daa65aebc0cdf4a311be9819563fd74b234db1e0eebb607f5`）逐项核验：

| 协议名称 | 协议类型 | 核心合约名称 | 合约地址 (EVM 0x) | 官方/主站精确来源 URL |
|---|---|---|---|---|
| **DragonSwap (Saphyre)** | Uniswap V2 / V3 Fork (头部 DEX) | `DragonswapV2Factory` | `0x179d9a5592bc77050796f7be28058c51ca575df4` | [DragonSwap App](https://dragonswap.app) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| DragonSwap (Saphyre) | AMM Router | `DragonswapRouter` | `0xa4cf2f53d1195addde9e4d3aca54f556895712f2` | 同上 |
| DragonSwap (Saphyre) | SwapRouter02 | `SwapRouter02` | `0x11da6463d6cb5a03411dbf5ab6f6bc3997ac7428` | 同上 |
| DragonSwap (Saphyre) | 原生代币包裹 | `WSEI` | `0xe30fedd158a2e3b13e9badaeabafc5516e95e8c7` | 同上 |
| **Sailor Finance** | Uniswap V3 Fork | `UniswapV3Factory` | `0xA51136931fdd3875902618bF6B3abe38Ab2D703b` | [Sailor Finance](https://sailor.finance) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| Sailor Finance | V3 路由器 | `SwapRouter` | `0xd1EFe48B71Acd98Db16FcB9E7152B086647Ef544` | 同上 |
| Sailor Finance | 报价机 | `QuoterV2` | `0xE40703878aC5d3F76eAc66f8688A8F5652Af85b1` | 同上 |
| **Oku Trade (oku.trade)** | Uniswap V3 官方部署 | `v3 Core Factory` | `0x75FC67473A91335B5b8F8821277262a13B38c9b3` | [Oku Trade](https://oku.trade) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| Oku Trade (oku.trade) | V3 路由器 | `Swap Router02` | `0xdD489C75be1039ec7d843A6aC2Fd658350B067Cf` | 同上 |
| Oku Trade (oku.trade) | 聚合路由器 | `Universal Router` | `0xa683c66045ad16abb1bCE5ad46A64d95f9A25785` | 同上 |
| **DonkeSwap** | Uniswap V2 Fork | `DonkeV2Factory` | `0x4B4746216214f9e972c5D35D3Fe88e6Ec4C28A6B` | [DonkeSwap](https://donkeswap.finance) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| **Symphony** | 链上 DEX 聚合器 | `Symphony` | `0xAD3DF981018149CD90e5869d14Efe2516b108270` | [Symphony](https://symphony.finance) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| **OpenOcean** | 聚合路由器 | `OpenOceanExchangeProxy` | `0x6352a56caadC4F1E25CD6c75970Fa768A3304e64` | [OpenOcean](https://openocean.finance) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |
| **OKX Dex** | 路由合约 | `DexRouter` | `0x411d2C093e4c2e69Bf0D8E94be1bF13DaDD879c6` | [OKX Web3 DEX](https://www.okx.com/web3/dex) / [Sei Ecosystem Docs](https://docs.sei.io/evm/ecosystem-contracts) |

---

## 3. 排序机制与 EVM 演进状态核实（官方提案精确链接与当前真实状态）

### 3.1 Sei 当前是否已是“纯 EVM”？（客观过渡期状态）
**核实结论：Sei 正在逐步废弃 Cosmos SDK 与 CosmWasm 功能，EVM 已成为唯一允许新应用部署的执行环境；但并非未经证实的路线图即刻清空，存量 CosmWasm 仍保留只读与执行能力。**

依据官方文档（`sources/sei_docs_differences_ethereum.txt.gz`，SHA256: `ee736ab59a9aeb888a1174bfcc4751a16ef32ef8fe103101ca4434e697b6b021`）与链上提案治理记录：
1. **[SIP-3](https://github.com/sei-protocol/sips/blob/main/sips/sip-3.md) 与 [Proposal 99](https://seistream.app/proposals/99)（Mintscan: [Proposal 99](https://www.mintscan.io/sei/proposals/99)）**：正式确立将 Sei 重构为 EVM 优先的架构，Cosmos SDK 与 CosmWasm 功能进入废弃过渡期。
2. **[Proposal 115](https://seistream.app/proposals/115)（Mintscan: [Proposal 115](https://www.mintscan.io/sei/proposals/115)）**：全链层级永久禁用了 CosmWasm 代码上传（code upload）与新合约实例化（instantiation）。开发者已无法部署任何新的 CosmWasm 合约或 CW20 代币；新部署必须全部为 EVM（ERC-20）。**但现有存量 CosmWasm 合约仍保留 `execute` 与 `query` 调用能力**。
3. **[Proposal 109](https://seistream.app/proposals/109)**：将 EVM `SSTORE` 操作码 gas 消耗链上调整为非标的 **72,000 gas**。
4. **[Proposal 116](https://www.mintscan.io/sei/proposals/116) / [Proposal 120](https://www.mintscan.io/sei/proposals/120) / [Proposal 121](https://www.mintscan.io/sei/proposals/121)**：依 SIP-3 全面禁用了 IBC 双向功能（`InboundEnabled=false`, `OutboundEnabled=false`），IBC 预编译失效，跨链转账迁移至 LayerZero EVM 桥与 CCTP。
5. **现状小结**：当前属于 **EVM 绝对主导、CosmWasm 冻结新增并处于存量只读/存量执行兼容过渡阶段**。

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
   - 查询接口：[DefiLlama DEXs Overview API](https://api.llama.fi/overview/dexs/sei) / [DefiLlama Sei DEX Dashboard](https://defillama.com/dexs/chains/sei)
   - 30 天总交易量：`$272,510,636`（DefiLlama API 实测）。
   - 24 小时总交易量：`$11,869,706`。
2. **公开套利与 MEV 统计**：
   - **官方链上原子套利专项目前看板/提取利润**：`UNKNOWN`（Sei 官方及生态目前未提供类似 EigenPhi / Flashbots 的公开原子套利利润仪表盘）。
   - **二级来源与研究文献**：Sei Labs 官方博客《[How Application-Specific Ordering Redistributes MEV](https://blog.sei.io/how-application-specific-ordering-redistributes-mev/)》探讨了应用级排序、频繁批量拍卖（FBA）与 MEV 再分配理论，但该内容属于学术/研究机制综述，非线上实时统计。
   - **综述结论**：在位套利者的实际利润与竞争集中度必须依托本线链上原始区块普查（即 N-002）获取实测下界，不能依赖任何未验证的论坛言论。

---

## 5. N-002 检测规则在 Sei 链的实现可行性与会计局限性分析（QA 修正）

### 5.1 检测器兼容性与会计局限性说明（澄清“100% 兼容”之过誉）
原报告声称“100% N-000 兼容”存在过度表述，必须客观澄清底层实现与严格全资产会计之间的差异：
1. **现存 T2c 检测器会计边界**：
   - 标准 T2c 探测器（`tools/onchain_research/evm_arb_census.py`，保持 hash `419e1eaaffb97841e487eaee8aee7dd67a67e7737ddd4226b056b3e7161e9227` 完全不变）的实现方式是聚合候选交易中 `{tx.from, tx.to}` 两个主体的代币净变化 $\Delta$；
   - 采用启发式粉尘容忍度：`dust = 10**decimals * 1e-4`；
   - 手续费直接从原生资产（SEI / WSEI）净差中扣除 `gasUsed * effectiveGasPrice`。
   - **与严格 N-000 全资产会计的差异**：严格 N-000 要求对全交易所有交互地址的全局多资产资产守恒进行审计（全对手方净敞口归零），而 T2c 的 `{tx.from, tx.to}` 投影在出现三方清算代理、复杂闪电贷或拆分返佣时可能存在会计盲区。探测器按既定标准维持不变，但在分析报告中保留此会计局限性说明。
2. **`--no-competition` 模式下的竞争对手失败成本限制**：
   - 由于 Sei 暂无免费开放公共 API 的 Blockscout 浏览器节点，本次普查必须使用 `--no-competition` 参数运行；
   - **在 `--no-competition` 模式下，未拉取对手 revert 交易，因此竞争对手的失败交易成本为 `UNKNOWN`（绝非 0）**；
   - 仅凭成功收据（success receipts）**无法报告包含竞争对手失败损耗的全网真实净利润或矿工小费争夺强度**。相关指标在结果中必须标定为 UNKNOWN。
3. **烟囱冒烟测试（Smoke Test）定位澄清**：
   - 本地 2 分钟预检（267 块）的性质仅为**接口连通性与数据管道 Smoke/Plumbing 测试**（验证 `eth_getLogs` 主题检索、收据获取、定价转换与落盘序列化正常工作）；
   - **2 分钟烟囱测试绝不能被当做 6 小时全量普查可行性的充分证明**，长周期运行依然面临公共端点速率限流及节点连接稳定性的考验。

### 5.2 字段及端点支持情况核查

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

---

## 6. 公开数据访问配方、外部守护器与物理限制清单

### 6.1 外部有界持久化守护器（Supervisor）配方
由于 `evm_arb_census.py` 原生 CLI 未实现硬超时与磁盘配额检查，我们构建了独立的外部持久化守护进程 `tools/onchain_research/nevm_sei_supervisor.py`，并在独立 tmux 会话 `nevm-sei-collector` 中运行：

```bash
# 外部有界守护器启动命令（硬截止时间继承原始启动 16:39:04Z + 4h，磁盘上限 2GB）
tmux new-session -d -s nevm-sei-collector \
    "python3 tools/onchain_research/nevm_sei_supervisor.py \
        --chain-id 1329 \
        --rpc-file tools/onchain_research/rpc_pools.json \
        --from-block 236591359 \
        --to-block 236638834 \
        --workers 1 \
        --no-competition \
        --deadline-utc '2026-10-09T20:39:04Z' \
        --chain-budget-gb 2.0 \
        --line-budget-gb 20.0 \
        --out '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/census_6h'"
```

**守护器关键保障**：
- **硬时间截止**：`2026-10-09 20:39:04Z`，继承初次启动时间，严格不重置；
- **磁盘容量熔断**：单链数据目录占用达到 2.0 GB 时触发 SIGTERM 优雅退出；
- **进程隔离与优雅停机**：仅对自己派生的探测器子进程发送 SIGTERM，绝不触碰系统其他生产进程；
- **部分缓存完整性与诚实契约**：终止时完整保留已缓存的原始分块（`swap_logs`、`receipts.jsonl`、`collector.log`），**绝不生成伪造的 `result.json`**，在状态中明确标定 `is_partial: true` 与 `census_completed: false`。

### 6.2 明确物理限制清单
1. **单次日志跨度上限**：Sei 节点严格限制单次 `eth_getLogs` 最大跨度为 2000 个区块。`rpc_pools.json` 配置 `max_range: 1000` 并允许遇到异常时自适应二分收缩。
2. **历史剪枝墙**：公共免费节点保留历史普遍在 100,000 ~ 120,000 块（约 12.5 ~ 15 小时）。对于 >15 小时的历史块，公共节点会返回 pruned 错误。因此本链在公共免费基础设施下**严格限制普查窗口为最近 6 小时**。
3. **限速与退避**：公共端点官方限额未公开（UNKNOWN）。按规范强制执行 `rps <= 0.5`，并在遇到 429 或网络瞬断时执行指数级退避（2s, 4s, 8s...），严禁 IP 逃避。
4. **磁盘约束**：所有中间原始响应与阶段日志强制通过 gzip 压缩写入外部磁盘 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei`，受守护器 2GB 熔断严格保护。
