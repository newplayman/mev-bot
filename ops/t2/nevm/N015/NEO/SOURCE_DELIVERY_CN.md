# N015-NEO 普查交付报告

## 1. 任务概况与执行环境
- **网络**: Neo N3 主网 (NeoVM 虚拟机，NEP-17 代币标准，双代币 NEO / GAS 模型)
- **分支**: `nevm/n015-neo`
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-neo`
- **唯一缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z`
- **公共官方端点**: `http://seed1.neo.org:10332` (免鉴权，严格执行 <= 0.5rps 限速并退避)

## 2. 冻结窗口与覆盖率
- **时间范围**: UTC 2026-10-10T21:07:17.297Z 至 2026-10-10T22:07:14.738Z (3597.441 秒)
- **区块高度范围**: 13947191 至 13948340 (共 1150 个区块)
- **抽样策略**: 确定性均匀抽样 (Seed=42, 样本数=75, 分母=1150, 覆盖率=6.52%)
- **筛选交易总数**: 42 笔交易 (逐笔获取 applicationlog 并验证 vmstate 与 notifications)

## 3. 严格循环套利判据与结果
- **判据定义**: 状态为 HALT，同一发起者资产 A 实际先付出又收回且毛利 gross_in - gross_out > 0，>=2 实际 DEX swap 调用，中间资产净变动 <= 1 dust。
- **检出严格套利笔数**: 0 笔
- **判据退化声明**: strict_empty_set_degenerate=True (窗口抽样内未发现 >=2 跳严格同代币闭合正收益套利循环，普通兑换均为单向资产置换)
- **动态结论**: STRICT_CANDIDATE_SET_EMPTY: Screened 42 transactions across 75 sampled blocks in frozen window; 0 strict same-asset cycles proven; observed token events are unidirectional transfers/swaps/oracle calls; arbitrage yield is DEGENERATE/UNKNOWN.

## 4. 核实候选与排除样本 (Candidate Proofs)
### Tx: `0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e` (高度: 13947326)
- Dora 浏览器: [https://dora.coz.io/transaction/neo3/mainnet/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e](https://dora.coz.io/transaction/neo3/mainnet/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e)
- Neotube 浏览器: [https://neotube.io/transaction/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e](https://neotube.io/transaction/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e)
- 原始 ApplicationLog 路径: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z/applog_0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e.json`
- 原始响应 SHA256: `4b259523ee37344e88fa87cfa29104c7d192aee9a7e86110b9707e639e25ca05`
- 发起者 (Sender): `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d`
- 执行状态: `HALT` | 消耗 GAS: 0.023130 GAS (SysFee=0.023130, NetFee=0.000388)
- 排除或入选断言: `THIRD_PARTY_INTERNAL_TRANSFER (Internal NEP-11/17 transfer; sender gross outflow/inflow is 0)`

### Tx: `0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f` (高度: 13947380)
- Dora 浏览器: [https://dora.coz.io/transaction/neo3/mainnet/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f](https://dora.coz.io/transaction/neo3/mainnet/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f)
- Neotube 浏览器: [https://neotube.io/transaction/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f](https://neotube.io/transaction/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f)
- 原始 ApplicationLog 路径: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z/applog_0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f.json`
- 原始响应 SHA256: `9eee67093a74631367929f0cd3d811178eccde503821b3db4d3bdf5bd431f875`
- 发起者 (Sender): `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d`
- 执行状态: `HALT` | 消耗 GAS: 0.023130 GAS (SysFee=0.023130, NetFee=0.000388)
- 排除或入选断言: `THIRD_PARTY_INTERNAL_TRANSFER (Internal NEP-11/17 transfer; sender gross outflow/inflow is 0)`

### Tx: `0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e` (高度: 13947969)
- Dora 浏览器: [https://dora.coz.io/transaction/neo3/mainnet/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e](https://dora.coz.io/transaction/neo3/mainnet/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e)
- Neotube 浏览器: [https://neotube.io/transaction/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e](https://neotube.io/transaction/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e)
- 原始 ApplicationLog 路径: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z/applog_0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e.json`
- 原始响应 SHA256: `c41078f23c8fe2131b689189f7051fcd901fd6191237c06825bda1ed79416d00`
- 发起者 (Sender): `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d`
- 执行状态: `HALT` | 消耗 GAS: 0.023130 GAS (SysFee=0.023130, NetFee=0.000388)
- 排除或入选断言: `THIRD_PARTY_INTERNAL_TRANSFER (Internal NEP-11/17 transfer; sender gross outflow/inflow is 0)`

## 5. 会计与日化推算公式
- **日化推算公式**: `Daily Extrapolated USD = (Window Net USD / (Window Seconds / 86400)) * (1 / Sampling Rate)`
- **数值评估**: 由于检出严格循环集合为空，未建立定价映射，毛利、GAS与净利保持 `UNKNOWN`，不粉饰或主观推断 0。

## 6. 裁决建议
- **建议**: **待一级裁决**
- **理由**: 官方 RPC 免鉴权可用且 ApplicationLogs 插件完备；当前时间段链上交易密度较低，样本内均为普通转账或单向兑换；待进一步扩大窗口观测或评估专属节点部署可行性。
