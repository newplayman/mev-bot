# N-008 XRPL 独立一手粗筛上界核算报告

- **标的链**：XRPL (XRP Ledger 主网)
- **审查性质**：N-008 一级最新裁决一手粗筛上界（Upper Screen），非 N-007 独立复审循环
- **冻结窗口**：2026-10-08 16:27:42 UTC 至 2026-10-09 16:27:42 UTC（严格 24 小时 / 86,400 秒）
- **账本范围**：`107520192` 至 `107542549`（总体账本数 $N = 22,358$ 个）
- **抽样设计**：均匀随机抽取 1,200 个 PSU 账本（种子 `20261010`，纳入概率 $\pi = 1,200 / 22,358 \approx 0.05367206$，权重 $w = 22,358 / 1,200 \approx 18.63166667$）
- **分析工具**：`tools/onchain_research/nevm_xrpl_upper_n008.py`（完全离线可复现，无在线轮询）
- **外部数据产物**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/n008_upper_20261009T195652Z/`

---

## 1. 价格体系与时间窗口校验

依据 N-008 事实审查纪律，对前序 `n006_accounting_20261009T193705Z/prices` 归档进行逐根 K 线时间戳与成交量核验：
1. **时间戳范围与超界 K 线剔除**：
   - 币安 `binance_xrpusdt_1h_window.json.gz` 共含 24 根 1 小时 K 线；
   - 第 24 根 K 线（索引 23）开始于 1791561600000（16:00:00Z），结束于 1791565199999（16:59:59.999Z），其收盘时间超过窗口终点（16:27:42Z，1791563262000）；
   - 依据一级指令，仅采用完全落入窗口内的 23 根 K 线（索引 0 至 22，完全落在 16:27:42Z 至 16:27:42Z 之间）。
2. **真实成交量加权均价 (VWAP)**：
   - 23 根有效 K 线总成交额（Sum Quote）：$155,553,216.51511000 USD
   - 23 根有效 K 线总成交量（Sum Base）：112,848,534.80000000 XRP
   - 真实 VWAP 价格代理：**$1.37842478 USD / XRP**
   - 与前序 manifest 算术均价（$1.38549200 USD）数值差值：-$0.00706722 USD（偏差比例 -0.5101%）。
3. **数据哈希校验**：
   - 解压后原始字节 SHA256：`a508d06d7d19b6d162f2b5745e96f338dfeee382bc70c56931af4a05d0afe09a`
   - Gzip 压缩归档 SHA256：`5c411a6b57a1f26134f51648976abfeced27a2a9209fd62b0d2a61eda17a46d6`
4. **验证主要稳定币价格代理**（各取 $1.00 USD）：
   - `RLUSD`（发行方 `rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De`，Ripple 官方）：$1.00 USD
   - `USDC`（发行方 `rGm7WCVp9gb4jZHWTEtGUr4dd74z2XuWhE`，GateHub）：$1.00 USD
   - `USD`（发行方 `rhub8VRN55s94qWKDv6jmDy1pUykJzF3wq`，GateHub）：$1.00 USD
   - `USD`（发行方 `rvYAfWj5gh67oV6fW32ZzP3Aw4Eubs59B`，Bitstamp）：$1.00 USD
   - `USD`（发行方 `rKiCet8SdvWxPXnAgYarFUXMh1zCPz432Y`，网关 USD）：$1.00 USD

---

## 2. N-008 上界口径核算逻辑与退化检查

### 2.1 统计口径
1. **交易覆盖范围**：对 1,200 个 PSU 中包含的全部 125,863 笔交易进行扫描，纳入全部成功交易（`TransactionResult == "tesSUCCESS"` 共 78,990 笔），不设 DEX 撮合次数、自有合约闭环、非原生态等先验过滤。
2. **签名者净资产增量求和**：
   - 提取签名者（`tx.Account`）；
   - 对签名者在交易内触碰的所有同 mint / 币种账户差分预先求和（先累加再截断）；
   - 仅对已定价资产取正向净变化（$\max(\Delta, 0) \times \text{Price}$）；
   - 严格忽略负资产腿（如卖出的代币、换出的 XRP）、手续费及小费；
   - 未定价资产价值计为 0，独立统计交易笔数；
   - 包含全部 1,200 个 PSU（含零值账本）。
3. **退化检查 (Degeneracy Check)**：
   - 抽样账本数 $n = 1200 > 0$，无除零退化；
   - 成功交易数 $n_{\text{succ}} = 78990 > 0$，无样本空集退化；
   - 综合退化标志：`is_degenerate = false`。

### 2.2 覆盖度与未知字段报告
- **全网未支持字段**：3 笔交易触碰了 `MPToken` / `MPTokenIssuance` 节点类型且涉及签名者账户。依据纪律显式计数为 `missing_field_tx_count = 3`，不隐瞒、不静默置零。

---

## 3. 核算数值与分项拆解

### 3.1 资产维度正向增量拆解（样本观察值）

| 资产类别 | 资产代码 / 发行方 | 正向变动交易笔数 | 样本内累积正向增量 | 定价标准 (USD) | 样本已定价总额 (USD) |
|---|---|---|---|---|---|
| **原生币** | `XRP` (Native) | 2,186 | 186,651.421243 XRP | $1.37842478 / XRP | **$257,284.94** |
| **稳定币** | `RLUSD` (`rMxCKbED...`) | 549 | 187,650.220436 RLUSD | $1.00 / RLUSD | **$187,650.22** |
| **稳定币** | `USDC` (`rGm7WCVp...`) | 47 | 2,101.460279 USDC | $1.00 / USDC | **$2,101.46** |
| **稳定币** | `USD` (`rhub8VRN...`) | 6 | 1,149.156897 USD | $1.00 / USD | **$1,149.16** |
| **稳定币** | `USD` (`rKiCet8S...`) | 9 | 397.945279 USD | $1.00 / USD | **$397.95** |
| **稳定币** | `USD` (`rvYAfWj5...`) | 1 | 6.949254 USD | $1.00 / USD | **$6.95** |
| **稳定币小计** | 5 种验证稳定币 | 612 | 191,305.732145 | $1.00 | **$191,305.73** |
| **总计 (主口径)** | **XRP + 验证稳定币** | **2,798** | — | — | **$448,590.68** |

### 3.2 总体折算日均上界与阈值判定

| 核算口径 | 样本观测总额 (1200 PSU) | 抽样权重 ($w = 22358 / 1200$) | 总体折算日均值 (USD/天) | 未定价交易笔数 | G1 阈值 ($100/天) 对比与差值 | 判定状态 |
|---|---|---|---|---|---|---|
| **主口径 (XRP + 验证稳定币)** | **$448,590.68 USD** | 18.63166667 | **$8,357,991.95 USD/天** | 4,125 笔 | 高于阈值 +$8,357,891.95 USD/天 | **`PRECISION_REQUIRED`** |
| **基线口径 (仅 XRP 原生币)** | **$257,284.94 USD** | 18.63166667 | **$4,793,647.31 USD/天** | 4,737 笔 | 高于阈值 +$4,793,547.31 USD/天 | **`PRECISION_REQUIRED`** |

> [!IMPORTANT]
> **操作性粗筛上界性质严正声明**：
> 1. 本指标是依据用户 N-008 指令执行的**操作性粗筛上界（Operational Screen）**，绝非数学上严格的总体套利真实界限，亦非未来套利收益预测；
> 2. 由于 N-008 规则明确**忽略负向资产变动（不扣换出腿）、不扣除成本**，普通单向买卖（如用户挂单卖出代币换取 XRP、或通过跨币种支付换取 USD）、做市商常规撮合等行为的全部买入流入额均被无差别视作“正向增量”，从而将该上界数值极度拉高至数百万美元/天；
> 3. **该数值绝非已实现的真实套利净利润**。

---

## 4. 三笔 N-007 历史样本在 N-008 口径下的实测核验

使用 `tools/onchain_research/nevm_xrpl_upper_n008.py --verify-samples` 对 N-007 修订中留存的 3 笔样例执行全资产差分与 N-008 正向截断计算：

| 样例编号 | 交易 Hash | 账本序号 | 签名者 (Account) | 交易类型 / 费用 | 资产净变动 (全腿) | N-008 正向已定价成分 | N-008 单笔已定价上界 (USD) |
|---|---|---|---|---|---|---|---|
| **#1** | `015B2DB5...` | 107520388 | `r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5` | Payment / 13 drops | XRP: -22.100502 XRP<br>USD: +29.981166 USD | XRP: $0.00 (负腿忽略)<br>USD: +29.981166 | **$29.98 USD** |
| **#2** | `FD15D0F2...` | 107520242 | `r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5` | Payment / 15 drops | XRP: +2.496514 XRP<br>RLUSD: -3.380625 RLUSD | XRP: +2.496514 XRP<br>RLUSD: $0.00 (负腿忽略) | **$3.44 USD** ($2.496514 \times 1.378425$) |
| **#3** | `5052F523...` | 107522083 | `r3wKiNh21bQ4rw4LNHLm85WFNsK5kfnVrj` | OfferCreate / 30 drops | XRP: +0.000533 XRP (533 drops)<br>SOL: -0.000007 SOL | XRP: +0.000533 XRP<br>SOL: $0.00 (未定价且负) | **$0.000735 USD** ($0.000533 \times 1.378425$) |

实测命令与输出：
```bash
python3 tools/onchain_research/nevm_xrpl_upper_n008.py --verify-samples
```
输出片段：
```
================== VERIFYING 3 N007 SAMPLES ==================
[PASS] Fixture #1: 015B2DB5BA0A7C59E6958F4C1C41B256123C217CF39C0721B76D88220F471BD4
       Ledger: 107520388 | gz SHA: 5132180dccd556dc... | raw SHA: db2616ab24e68d70...
       Signer: r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5 | Type: Payment | Result: tesSUCCESS
       Fee: 13 drops
       XRP delta: -22100502 drops (-22.100502 XRP) | Positive clip: +0.000000 XRP
       IOU deltas: {('USD', 'rKiCet8SdvWxPXnAgYarFUXMh1zCPz432Y'): Decimal('29.98116568785788')}
       N008 Positive components: XRP=+0.000000, IOUs=['USD: +29.98116568785788']
[PASS] Fixture #2: FD15D0F23B1EB42E52868EB106EEF4FFF205C683890E9D6D41FC3DD2DA6E8899
       Ledger: 107520242 | gz SHA: 09e3357874ff40aa... | raw SHA: bd533e5d2cfa80d3...
       Signer: r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5 | Type: Payment | Result: tesSUCCESS
       Fee: 15 drops
       XRP delta: 2496514 drops (2.496514 XRP) | Positive clip: +2.496514 XRP
       IOU deltas: {('524C555344000000000000000000000000000000', 'rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De'): Decimal('-3.3806251729251')}
       N008 Positive components: XRP=+2.496514, IOUs=['RLUSD: +0']
[PASS] Fixture #3: 5052F523EEBA722C6340004E24912C5751607129A5C7B345673108FF137A246D
       Ledger: 107522083 | gz SHA: 00842c62c0738182... | raw SHA: 16f8ee1f47df4ca7...
       Signer: r3wKiNh21bQ4rw4LNHLm85WFNsK5kfnVrj | Type: OfferCreate | Result: tesSUCCESS
       Fee: 30 drops
       XRP delta: 533 drops (0.000533 XRP) | Positive clip: +0.000533 XRP
       IOU deltas: {('SOL', 'rfmS3zqrQrka8wVyhXifEeyTwe8AMz2Yhw'): Decimal('-0.0000070479750')}
       N008 Positive components: XRP=+0.000533, IOUs=[]
============================================================
```

---

## 5. 结论与状态提交

依据 N-008 判据逻辑：
$$\text{expanded\_daily\_usd} = \$8,357,991.95 \ge \$100.00/\text{天}$$
- **裁决状态**：**`PRECISION_REQUIRED`**
- **状态解释**：广义正向增量粗筛上界显著超出 $100/天关门闸门（差值 +$8,357,891.95 USD/天）；该数值主要由单向代币兑换、买单成交及路径支付等常规非套利流量膨胀所致。按 N-008 规则，XRPL 链不能被上界判关，但若需评估真实可达原子套利，需进一步引入精密会计。

## 二级登记边界

源提交ef5fa5d659a5a4da8a9039546f2266a05ae66563，工作树干净。执行器交付/summary/PSU累计和日化折算已对账，二级按N008阈值直接计算：8357991.95 USD/天≥100，登记PRECISION_REQUIRED，不能上界判关；这不代表G1精确净利通过。3笔MPToken字段未支持；美元稳定币按1美元代理；仅粗筛终裁。
依一级N008，本次重算即粗筛终裁，不再独立复审，也未再运行原三例复审脚本。原N007精确会计分歧不影响本次极宽正向入账粗筛不能判关的结果。
