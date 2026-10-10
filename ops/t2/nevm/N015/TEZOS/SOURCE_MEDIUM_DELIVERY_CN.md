# N015-TEZOS 普查交付报告

## 1. 任务概况与执行环境
- **网络**: Tezos 主网 (Michelson 虚拟机，FA1.2 / FA2 代币标准，原生 XTZ)
- **分支**: `nevm/n015-tezos`
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-tezos`
- **缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TEZOS/20261010T215007Z` (容量 < 10MB，严格 <= 2GB 限制)
- **公共端点**:
  - TzKT REST API: `https://api.tzkt.io/v1` (免鉴权，速率限制 <= 5rps，实际调用加延迟与重试退避)
  - TzKT RPC: `https://rpc.tzkt.io/mainnet/chains/main/blocks/head/header`

## 2. 冻结窗口与覆盖率
- **时间范围**: UTC 2026-10-10T20:45:00Z 至 2026-10-10T21:45:00Z (整 1 小时 / 3600 秒)
- **区块范围**: Level 15317376 至 15317963 (共 588 个区块)
- **采样策略**: 100% 全量普查 (无需概率抽样，分母即总体)
- **交易总量**: 989 笔交易 (共 247 个 operation groups)
- **代币转账**: 239 笔 FA1.2 / FA2 转账
- **DEX 调用操作组筛选**: 51 个包含 swap / cashToToken / tokenToToken 等 DEX 交互的 operation groups

## 3. 严格循环套利判据与结果
- **严格循环判据**:
  1. 状态为 `applied` (成功上链生效)；
  2. 签名发起者 (Initiator) 对资产 A 存在明确流出 (`outflow > 0`) 且最终收回流入 (`inflow > 0`)，毛利 `net A = inflow - outflow > 0`；
  3. 包含 `>= 2` 笔实际 DEX 兑换调用 (非单纯普通转账、质押或转入池子)；
  4. 中间非 A 资产的净差额严格处于 dust 范围 (<= 1 最小代币单位或为 0)；
  5. 明确分列手续费 (bakerFee / storageFee / allocationFee / gasUsed)。
- **严格套利发现**:
  - 检出严格循环套利组: **14** 笔
  - 判定套利主体: **tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK** (别名: Johnny Sins) 占 13 笔 (92.86% 垄断份额)
  - 涉及 DEX: QuipuSwap (Dex Core 2.0 / TokenToToken / Stableswap), Plenty Network (Stable Swap), FlatYouves (uUSD/USDT)
  - 典型跳数: 3 跳与 4 跳严格循环 (如 USDt -> kUSD -> USDC.e -> USDt)

## 4. 三笔已核实候选 (Candidate Proofs)
三笔候选交易均附带 TzKT 浏览器链接、原始响应 SHA256 校验和以及独立金额/签名者复核：

1. **Hash: `ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ`** (3 跳)
   - 浏览器: [https://tzkt.io/ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ](https://tzkt.io/ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ)
   - 原始响应 SHA256: `534c9e86bb3b485d65c8e82885f31fcf623e2b2b74eef4a86c868fbd9906fa88`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: QuipuSwap kUSD/USDt Stableswap -> kUSD/USDC.e Plenty -> USDt/USDC.e Plenty
   - 资产流: USDt 出 1,696,305 raw -> 进 1,700,964 raw (毛利: +4,659 raw = +$0.004659)
   - 成本: Gas 48,794, BakerFee 10,109 mutez ($0.003021, XTZ=$0.298815)
   - 净利: +$0.001638 USD

2. **Hash: `onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9`** (4 跳)
   - 浏览器: [https://tzkt.io/onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9](https://tzkt.io/onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9)
   - 原始响应 SHA256: `c22e47dfdfa1c41e5916d6317cd9d79856f6205d388e59e90d1cdfbe26988e2b`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: FlatYouves -> Alien's Exchange -> Plenty kUSD/USDC.e -> Plenty USDt/USDC.e
   - 资产流: USDt 出 778,593 raw -> 进 781,695 raw (毛利: +3,102 raw = +$0.003102)
   - 成本: Gas 60,248, BakerFee 9,308 mutez ($0.002781)
   - 净利: +$0.000321 USD

3. **Hash: `oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW`** (4 跳)
   - 浏览器: [https://tzkt.io/oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW](https://tzkt.io/oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW)
   - 原始响应 SHA256: `d72fb42173307390db1d1cf3605d68ce297883e9b381f5161180b102855775ca`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: Plenty kUSD/USDt -> Plenty kUSD/USDC.e -> Plenty USDtz/USDC.e -> Plenty USDtz/USDT
   - 资产流: USDt 出 472,685 raw -> 进 475,077 raw (毛利: +2,392 raw = +$0.002392)
   - 成本: Gas 59,385, BakerFee 7,862 mutez ($0.002349)
   - 净利: +$0.000043 USD

## 5. 会计、失败笔数与日化换算
- **同签名者失败成本**: 窗口内该套利者失败笔数为 0 (成功率 100%)；全窗口内所有交易失败笔数仅 1 笔 (非套利者)。
- **日化换算公式**:
  $$\text{Daily Extrapolated USD} = \frac{\text{Window Net USD}}{\text{Window Seconds} / 86400} \times \frac{1}{\text{Sampling Rate}}$$
- **可直接折算部分 (3 笔 USDt 套利)**:
  - 窗口净利: +$0.002002 USD / 3600 秒
  - 年化/日化推算: $\$0.002002 \times 24 = \$0.048048$ USD/天
- **未定价代币说明**: 其余套利循环涉及 tzBTC、uBTC、uUSD、TKEY，缺乏官方冻结窗口内的权威现货折算对，按规则标为 `UNKNOWN`，不作虚构或主观估算。

## 6. 裁决建议与设施成本
- **最终裁决建议**: **待一级裁决**
- **核心理由**:
  1. 尽管严格循环套利证明成立 (14 笔循环证明 Tezos 上存在可履行的 3/4 跳套利生态)，但单笔净利极微薄 (净利润普遍在 $0.00004 至 $0.0016 之间)；
  2. 市场处于单一机器人 (`tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`) 的高度垄断下 (92.86%)；
  3. 公共端点免费并不等同于总生产环境运行成本为 0 (需自建 Tezos 节点与资金沉淀)，在当前窗口日化仅约 $0.05 USD 的水平下，投入产出比需更高层级业务裁决。
