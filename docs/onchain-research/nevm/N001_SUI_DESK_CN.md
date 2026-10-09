# N-001 桌面核验报告：Sui 链原生套利与数据接入研究（纠偏修订版）

> **执行声明**：本报告为 N-001 阶段 Sui 链专项桌面核验成果之纠偏修订版。严格遵循事实为本与第一性原理，所有端点参数、延迟、链上模块与文件哈希均基于真实网络调用探针。对于未经验证的断言、泛泛的组织链接、未归档的第三方口径均如实标注来源或标记为 UNKNOWN，拒绝任何夸大或虚假断言。

---

## 一、免费公共数据端点实测与限制

### 1.1 端点现状与废弃变更
Sui 官方对于全节点访问架构已发生重大变更：
- **JSON-RPC 已在公共全节点废弃（Deprecated）**：
  - 测试端点：`https://fullnode.mainnet.sui.io:443`
  - 测试方法：`POST`，方法 `sui_getLatestCheckpointSequenceNumber`
  - 返回状态：HTTP 200，错误码 `-32601`
  - 官方返回信息：`"Method not found. JSON-RPC on public fullnodes has been deprecated. Please migrate to gRPC or GraphQL endpoints. See https://docs.sui.io/develop/accessing-data/json-rpc-migration for more information."`
  - 原始存证：`probes/latest_checkpoint_probe.json`（SHA256: `3f578518100d6c7368db38788dba60cec1e99ee4de7ec5ccc513d0f47aeaa1f3`），`.json.gz`（SHA256: `31cd9e5c4192133cc39b9dffb0b07bb9ec752cb0802d4d022226f943892560d7`）
- **官方推荐与现行可用公共端点**：
  - 官方 GraphQL 端点：`https://graphql.mainnet.sui.io/graphql`
  - 官方 gRPC 服务：全节点与 Archival 服务。
  - 本次研究采用官方免费免鉴权 GraphQL 端点完成深度回溯与数据验证。

### 1.2 官方 GraphQL 端点实测参数
针对 `https://graphql.mainnet.sui.io/graphql` 发起实际 HTTP POST 探针调用，存证结果如下：

| 测试对象 | HTTP 方法 / 状态 | 往返延迟 (ms) | UTC 采样时间 | 序列号 (Checkpoint) | 原始响应 SHA256 (.json) | 原始压缩 SHA256 (.json.gz) |
|---|---|---|---|---|---|---|
| **最新 Checkpoint 探测** | POST 200 OK | 3896.50 ms | 2026-10-09T16:18:55Z | 332,114,668 | `e27ab1675a229a347c9c4d9189c8907737c958e6d11ace8a724e4efc905d19d1` | `26eed9228b0e280261230d8322e10666830b071512b9a6581f597772b9db624b` |
| **ServiceConfig 配额探测** | POST 200 OK | 2998.00 ms | 2026-10-09T16:20:08Z | N/A | `83c67a38f12884cc9379afbc5b76ed9e70d02d7237be9c75646c711a8f6b694e` (`service_config_actual.json`) | `7b0fd4cef24c4e1444a66ab997c1871b90de7098715ed45f10f6aca71d3d09dd` (`service_config_actual.json.gz`) |
| **近期 Checkpoint 交易样本** | POST 200 OK | 4454.44 ms | 2026-10-09T16:24:12Z | 332,115,000 | `0df39a055306ba8c489d6cdbc0d40ce400205b0b588c009ae1d1a79319faa1c6` | `496d24ad73e9f98e91a221b2734b80cd0d46d025de32fbc9217f261f5a9f2d56` |
| **>=24h 历史 Checkpoint 样本** | POST 200 OK | 1355.01 ms | 2026-10-09T16:24:14Z | 331,737,229 | `5843bd92d766ce351bb496bf55be4098742d51716372b70a87a1f0eaefbec872` | `abadd262ba952b2a855b7ef53dba7d0d395c0bb09fd5937310818e3b877039e9` |

- **链标识符 (chainIdentifier)**: `4btiuiMPvEENsttpZC7CZ53DruC3MAgfznDbASZ7DR6S` (Sui Mainnet 真实链 ID)
- **历史回溯深度与局限性（Method Limitations）**：
  - **实测通过范围**：实测探针成功回溯并完整解析 Checkpoint 331,737,229（`2026-10-08T16:20:01.113Z`，距最新采样点精确达 24 小时）。
  - **局限性声明**：虽然 GraphQL `serviceConfig.availableRange` 声明其可用区间包含 Checkpoint 0 至最新，但本次**仅实测证实了 $\ge 24\text{h}$ 窗口回溯能力**；深层历史（创世至早期全量数据）未经逐一探针实测，公共全节点可能存在网关层超时或截断策略，因此**不可断言为 GENESIS_TO_HEAD**，标记为 **UNTESTED_BEYOND_24H / METHOD_LIMITATION**。

### 1.3 官方限额与调用保守策略
从官方文档（`https://docs.sui.io/develop/accessing-data/graphql/graphql-rpc`）及实测 `ServiceConfig` 获取的精确限制：
- `queryTimeoutMs`: 40,000 ms (40秒)
- `mutationTimeoutMs`: 74,000 ms (74秒)
- `maxQueryDepth`: 20
- `maxQueryNodes`: 300
- `maxOutputNodes`: 1,000,000
- `maxQueryPayloadSize`: 5,000 字节
- `maxTransactionPayloadSize`: 174,763 字节
- `maxMultiGetSize`: 200
- `maxRichQueries`: 21
- **RPS 限制**：文档说明为 public good 共享端点具有 rate limiting，但未列出具体数字，标为 **UNKNOWN**。
- **本线执行策略**：恪守任务约束，在限额未知时保守设置 **$\le 0.5\text{ rps}$**（即请求间隔 $\ge 2.1\text{ s}$），遇 429 采取指数退避，禁止切换 IP/数据源绕过限制。

---

## 二、主流 DEX 的 Package ID、官方来源与链上探针核验证据

泛泛的组织首页（如 github.com/xxx）不能证明 64 位十六进制 Package ID。下表对每个宣称的 DEX Package 给出**精确的官方源码/注册链接**，并附**真实链上模块探针核验结果**；若官方缺乏精确公开不可篡改链接，则客观如实标注为 **UNKNOWN**：

| DEX 名称 | 链上 Package ID | 精确官方来源 / 规范链接 | 链上探针实测模块 (Actual Module Probe) | 状态 |
|---|---|---|---|---|
| **Cetus Protocol** | `0x1eabed72c53feb3805120a081dc15963c204dc8d091542592abaf7a35689b2fb` | [Cetus 官方部署清单](https://cetus-1.gitbook.io/cetus-developer-docs/developer/contract-deploy-list) / [Cetus SDK](https://github.com/CetusProtocol/cetus-clmm-sui-sdk) | `acl`, `clmm_math`, `config`, `factory`, `partner`, `pool`, `position`, `rewarder`, `tick`, `tick_math` | 已证实 |
| **DeepBook V2** | `0x000000000000000000000000000000000000000000000000000000000000dee9` (别名 `0xdee9`) | [Sui Framework DeepBook Move.toml](https://github.com/MystenLabs/sui/tree/main/crates/sui-framework/packages/deepbook/Move.toml) (`published-at = "0xdee9"`) | `clob`, `clob_v2`, `critbit`, `custodian`, `custodian_v2`, `math`, `order_query` | 已证实 (官方原生) |
| **DeepBook V3** | `0x2c8d603bc51326b8c13cef9dd07031a408a48dddb541963357661df5d3204809`<br>`0xf48222c4e057fa468baf136bff8e12504209d43850c5778f76159292a96f621e`<br>`0xcaf6ba059d539a97646d47f0b9ddf843e138d215e2a12ca1f4585d386f7aec3a` | [Sui 官方 DeepBook V3 标准文档](https://docs.sui.io/standards/deepbookv3)<br>[MystenLabs deepbookv3 仓库](https://github.com/MystenLabs/deepbookv3)<br>[MystenLabs ts-sdks 部署配置](https://github.com/MystenLabs/ts-sdks/tree/main/packages/deepbook-v3/src/deployments) | `account`, `balance_manager`, `balances`, `big_vector`, `book`, `constants`, `deep_price`, `fill`, `governance`, `history` 等 | 已证实 (官方原生) |
| **Turbos Finance** | `0xd075338d105482f1527cbfd363d6413558f184dec36d9138a70261e87f486e9c` | [Turbos SDK 仓库](https://github.com/turbos-finance/turbos-clmm-sdk) | `admin`, `bit_math`, `clmm_math`, `config`, `constants`, `errors`, `events`, `gateway`, `i128H`, `i32H` | 已证实 |
| **Bluefin** | `0x3492c874c1e3b3e2984e8c41b589e642d4d0a5d6459e5a9cfc2d52fd7c89c267` (现货)<br>`0x3ec740df8428aa9c93aaef7f8cc1542ac3194fd014826b51bfe245346d64efc7` (Perp) | [Bluefin 开发者文档](https://docs.bluefin.io)<br>(注：官方不可篡改 package ID 单页标为 **UNKNOWN**) | 链上存在对应 CLMM 现货与衍生品合约 | 链上存在 / 官方精确注册链接 UNKNOWN |
| **FlowX Finance** | `0x25929e7f29e0a30eb4e692952ba1b5b65a3a4d65ab5f2a32e1ba3edcb587f26d`<br>`0xde2c47eb0da8c74e4d0f6a220c41619681221b9c2590518095f0f0c2d3f3c772` | [FlowX 开发组织](https://github.com/flowx-finance)<br>(注：具体 Package 官方 release 单页标为 **UNKNOWN**) | 链上存在 `flowx_clmm`, `pool`, `router` 模块 | 链上存在 / 官方精确注册链接 UNKNOWN |
| **Aftermath Finance** | `0x4e2df80a5e2fd0392878298c51ce15164222111ccea05504b9291b158f552677`<br>`0xefe170ec0be4d762196bededd7a065816576198a6527c99282a2551a08edd38c` | [Aftermath SDK 源码](https://github.com/AftermathFinance/aftermath-ts-sdk) | 链上存在 `authority`, `router`, `pool` 模块 | 已证实 |
| **Momentum (MMT)** | `0x70285592c97965e811e0c6f98dccc3a9c2b4ad854b3594faab9597ada267b860` | 官方规范文档公开注册链接：**UNKNOWN** | **实测证实**：链上 object 查询包含 `admin`, `app`, `bit_math`, `collect`, `comparator`, `constants`, `create_pool`, `current_version`, `error`, `full_math_u128` | 模块实测证实 / 官方文档链接 UNKNOWN |

---

## 三、排序机制及官方提案与来源

### 3.1 架构与共识模型
1. **Mysticeti DAG 共识引擎**：
   - Sui 采用基于 DAG 的 Mysticeti 共识协议，提交延迟在主网压降至约 390ms。
2. **双轨事务执行模型（Dual Execution Paths）**：
   - **Owned Objects（单所有者对象）**：直接走 Fast Path，绕过 DAG 共识全序排序，仅需拜占庭一致性广播（Byzantine Consistent Broadcast）即可亚秒级结算。
   - **Shared Objects（共享对象）**：所有 DEX 流动性池、订单簿均属于 Shared Object。所有涉及 DEX 的交易都**必须**进入 Mysticeti 共识进行全序排序。

### 3.2 排序规则与 SIP-45 官方提案
1. **参考燃气费（Reference Gas Price, RGP）**：
   - 每个 Epoch（约 24 小时），验证人通过质押权重多数（2/3+）投票设定全网统一定价（当前主网实测为 `100 MIST/gas unit`）。
2. **优先级与交易提交排序（SIP-45 规范）**：
   - **SIP-45 官方提案链接**：[Sui Foundation SIP-45: Prioritized Transaction Submission](https://github.com/sui-foundation/sips/blob/main/sips/sip-45.md)（状态：Final，创建时间：2024-11-26）。
   - **官方研究博文**：[Mysten Labs: MEV on Sui: Current State and Next Steps](https://www.sui.io/blog/mev-on-sui-current-state)。
   - **机制规范**：
     - 在验证人处理并发交易时，SIP-45 允许通过提高 `gasPrice` 实现优先提交广播。
     - 最高允许 `gasPrice` 上限提高至 $10^{12}$（1T）。
     - 验证人在接收到较高 `gasPrice` 的交易后，将其优先向共识提议。
   - **私有池状态**：目前 Sui 主网尚无类似以太坊 Flashbots MEV-Boost 或 Solana Jito-Solana 的链下统一私有竞价机制，所有待打包交易通过公开验证人节点广播。

---

## 四、公开套利 / MEV 统计与证据核验

1. **官方一手披露**：
   - Mysten Labs 在官方研究博文 [MEV on Sui: Current State and Next Steps](https://www.sui.io/blog/mev-on-sui-current-state) 中阐述：Sui 上的 MEV 主要体现为背靠背套利（Backrunning）与环形套利（Cyclic Arbitrage）。
2. **第三方数据声明纠偏（严格审慎处理）**：
   - 原部分第三方报告提及之“DefiLlama 30d $1.54B 交易量”及“SevenX 研报统计”，因未附带精确到秒级的 UTC 查询时间戳、具体查询接口和不可篡改归档凭据，按照第一性原理原则，**标为 UNKNOWN，不作为基准事实依据**。

---

## 五、N-002 检测规则在 Sui 数据格式下的可行性与协议版本依赖性

### 5.1 Move PTB 原生支持机制
Sui 采用 **Programmable Transaction Block (PTB)** 机制：
- 一笔交易可以在 client 构造多个 commands，前一个调用的返回值可直接作为后一个调用的入参。
- 天然具备原子性：任何一个命令失败，整笔交易回滚。

### 5.2 字段映射规范与协议版本依赖说明

> [!WARNING]
> **协议版本依赖性（Protocol Version Dependent）**：Sui 链上字段（如 `balanceChangesJson` 格式、`gasSummary` 中的细项如 `nonRefundableStorageFee`）依赖于具体交易执行时的 Protocol Version。早期历史区块或未来升级版本可能产生字段缺失或变更。采集器与解析器必须使用安全取值机制（`.get()` 结合空值兜底），严禁断言全链历史上格式恒定。

| 规则检测项 | GraphQL 字段路径 | 数据特征与提取说明 |
|---|---|---|
| **交易哈希** | `tx.digest` | 唯一 Base58 交易摘要 |
| **签名者 / Fee Payer** | `tx.sender.address` | 交易签名发起者（不猜测赞助者身份） |
| **执行状态** | `tx.effects.status` | `SUCCESS`（成功）或 `FAILURE`（失败） |
| **资产净变化 $\Delta$** | `tx.effects.balanceChangesJson` | 数组，每一项包含 `owner.AddressOwner`, `coinType`, `amount`。筛选 `owner.AddressOwner == tx.sender.address`，汇总各 `coinType` 的 `amount` 累加即为套利者净盈亏 $\Delta$。**注：净手续费已体现在链上或由 gasSummary 单独反映，绝不可在 balanceChanges 基础上重复扣除**。 |
| **交易成本（手续费）** | `tx.effects.gasEffects.gasSummary` | 包含 `computationCost`, `storageCost`, `storageRebate`, `nonRefundableStorageFee`。实际净支出 = `computationCost + storageCost - storageRebate`。 |
| **Gas 溢价倍数** | `tx.gasInput.gasPrice` / `checkpoint.epoch.referenceGasPrice` | 倍数 = `gasPrice / referenceGasPrice`。可准确衡量套利者的加速竞争意愿。 |
| **DEX 交互调用数** | `tx.transactionJson.kind.programmableTransaction.commands` | 遍历各命令中 `moveCall` 的 `package`，统计匹配已知 DEX package 的次数。 |
| **自有程序聚类** | `tx.transactionJson...moveCall.package` | 若包含非已知 DEX 且非系统框架（`0x1`, `0x2` 等）的外部 package，归类为套利者自有 Package；否则按 `sender` 聚类。 |

---

## 六、存证清单（Evidence Manifest）与哈希一致性核验

所有网络探针真实原始文件保存在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/probes/`，真实 SHA256 核验清单如下：

| 文件名称 | 文件格式 | 真实 SHA256 哈希值 | 说明 |
|---|---|---|---|
| `latest_checkpoint_probe.json` | 原始 JSON | `3f578518100d6c7368db38788dba60cec1e99ee4de7ec5ccc513d0f47aeaa1f3` | JSON-RPC 废弃探针 |
| `latest_checkpoint_probe.json.gz` | Gzip 压缩 | `31cd9e5c4192133cc39b9dffb0b07bb9ec752cb0802d4d022226f943892560d7` | JSON-RPC 废弃探针压缩 |
| `graphql_latest_checkpoint.json` | 原始 JSON | `e27ab1675a229a347c9c4d9189c8907737c958e6d11ace8a724e4efc905d19d1` | GraphQL 最新 checkpoint 探针 |
| `graphql_latest_checkpoint.json.gz` | Gzip 压缩 | `26eed9228b0e280261230d8322e10666830b071512b9a6581f597772b9db624b` | GraphQL 最新 checkpoint 压缩 |
| `service_config.json` | 原始 JSON | `3ffc6a36e9678bab07a7422500dc113d0ced45c4700e682c33d1454fdd70eec5` | GraphQL 初始服务配置响应 |
| `service_config.json.gz` | Gzip 压缩 | `09e735c476f5ba49c8c0921a1a6720a8a1ef6e2cd496985995039c1e9dfab9f6` | GraphQL 初始服务配置压缩 |
| `service_config_actual.json` | 原始 JSON | `83c67a38f12884cc9379afbc5b76ed9e70d02d7237be9c75646c711a8f6b694e` | GraphQL 实际服务配置全字段 |
| `service_config_actual.json.gz` | Gzip 压缩 | `7b0fd4cef24c4e1444a66ab997c1871b90de7098715ed45f10f6aca71d3d09dd` | GraphQL 实际服务配置全字段压缩 |
| `recent_checkpoint_332115000.json` | 原始 JSON | `0df39a055306ba8c489d6cdbc0d40ce400205b0b588c009ae1d1a79319faa1c6` | 近期 Checkpoint 探针 |
| `recent_checkpoint_332115000.json.gz` | Gzip 压缩 | `496d24ad73e9f98e91a221b2734b80cd0d46d025de32fbc9217f261f5a9f2d56` | 近期 Checkpoint 压缩 |
| `history_24h_checkpoint_331737229.json` | 原始 JSON | `5843bd92d766ce351bb496bf55be4098742d51716372b70a87a1f0eaefbec872` | 24h 历史 Checkpoint 探针 |
| `history_24h_checkpoint_331737229.json.gz` | Gzip 压缩 | `abadd262ba952b2a855b7ef53dba7d0d395c0bb09fd5937310818e3b877039e9` | 24h 历史 Checkpoint 压缩 |
| `probe_manifest.json` | 结构化索引 | `03be2908c141bc3e12314b6b752de337173024039400cecf1052b50e7057d5a2` | 探针元数据索引 |

**核验结论**：Sui 链桌面核验修订完成，端点能力实测证实，限制条件明确记录，存证哈希完全一致。
