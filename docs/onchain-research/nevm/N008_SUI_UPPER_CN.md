# SUI N-008 链上已定价资产正向变动宽松上界筛选报告 (Upper Screen)

## 1. 规范口径与执行目标

根据一级最新裁决 `ops/t2/nevm/INBOX.md`（N-008）及执行规格，本报告对 Sui 链执行**第一手独立宽松上界筛选（Fresh Independent Upper Screen）**，不作为 N-007 的复审，不预设任何结论，不粉饰结果。

### 1.1 核心会计规则
1. **正向净变动累加（Positive Clip Only）**：对每笔成功的交易，在签名者（Signer / Sender）确权的前提下，按资产（`coinType`）将所有变动条目先进行数量求和，若最终该资产净变化量 $\Delta > 0$，则计入 $pos = \Delta \times price$；若 $\Delta \le 0$，则忽略（不扣除负腿、不扣除 gas 手续费、不扣除 tip）。
2. **多账户/条目合并优先**：对同一 `coinType` 内部多条 BalanceChange 记录，先在条目间求和得到净数量（`Priceassetquantitysum beforepositiveclip`），严禁在求和前单项 clip。
3. **未定价资产如实隔离**：未定价长尾资产（如 WAL, DEEP, CETUS, MAGMA 等）按 0 USD 计入金额，但独立统计其交易笔数（`unpriced_tx_count`），不作静默假设。
4. **宽口径候选帧（Broad Available Frame）**：不采用严格闭环（closed-loop）、自有程序（owned-program）、$\ge 2$ 次 DEX 交互等窄条件过滤，覆盖 2,500 个冻结 Checkpoint 内全部成功交易，如实反映普通转账与单向交易所导致的指标膨胀。
5. **Horvitz-Thompson PSU 严密扩样**：按抽样概率 $\pi = \frac{n}{N} = \frac{2500}{377772}$ 严密折算为全网 24h 美元/天（包含所有 0 值 PSU）。
6. **判定闸门状态机**：
   - 若扩样日化金额 $< 100.00$ USD/天：状态为 `UPPER_BOUND_CLOSE`（上界判关，该链直接关闭）；
   - 若扩样日化金额 $\ge 100.00$ USD/天：状态为 `PRECISION_REQUIRED`（宽松上界超过关停线，指示保留并进入精修会计阶段）。

---

## 2. 判据变量与数值计算表

所有结论由下列判据变量与数值计算动态推导，不包含任何预先写死的结论句：

| 指标字段 | 观测数值 | 计量口径与说明 |
| :--- | :--- | :--- |
| **观测链** | `SUI` | 主网官方 GraphQL 采集窗口 |
| **观测时间窗口** | `2026-10-08T16:20:22Z` 至 `2026-10-09T16:19:42Z` | 连续 24 小时自然日区间 |
| **总体 Checkpoints ($N$)** | `377,772` | Checkpoints 331737229 至 332115000 |
| **抽样 Checkpoints ($n$)** | `2,500` | 冻结确定性种子抽样（覆盖率 100%，无缺失） |
| **PSU 包含概率 ($\pi$)** | `0.0066177483` | $\pi = 2500 / 377772$ |
| **PSU 扩样权重 ($w$)** | `151.1088` | $w = 1 / \pi = 377772 / 2500$ |
| **总唯一交易 Digest 数** | `65,903` | 已去重交易摘要总数 |
| **成功交易总数** | `61,754` | `effects.status == SUCCESS` |
| **失败交易总数** | `4,149` | `effects.status == FAILURE` |
| **系统交易总数** | `24,932` | 包含 ConsensusCommitPrologue 等无用户 Signer 交易 |
| **正向签名者交易数** | `7,204` | 具有签名者正向资产净变化的成功交易数 |
| **未定价资产正变动交易数** | `645` | 包含未定价资产正向变动的交易数（按 0 计入金额） |
| **缺失字段交易数** | `0` | 无任何静默为 0 的缺失字段 |
| **样本已定价 SUI 正变动** | `3,522,529.7844 SUI` | 对应原始单位 $3,522,529,784,391,950$ MIST（9 位小数） |
| **样本已定价 USDC 正变动** | `2,416,691.66 USDC` | 对应原始单位 $2,416,691,663,780$ units（6 位小数） |
| **样本观测正向总价值** | `$6,123,776.39 USD` | 按对应小时 Binance SUIUSDT 逐小时 K 线 + USDC $1.00 定价 |
| **扩样全网日化金额** | **`$925,356,501.78 USD/天`** | $6,123,776.39 \times 151.1088$ |
| **零值 PSU 数量** | `711` | 占总抽样 PSU 的 $28.44\%$（$711 / 2500$） |
| **判据阈值** | `100.00 USD/天` | N-008 宽松上界判关闸门线 |
| **相对阈值差值** | **`+925,356,401.78 USD/天`** | $925,356,501.78 - 100.00$ |
| **最终判定状态** | **`PRECISION_REQUIRED`** | **数值计算结果：$925,356,501.78 \ge 100.00$** |

---

## 3. 判据退化检测报告 (Degeneracy Audit)

根据铁律 3，执行显式退化检查：
- **分母零值检测**：总体 Checkpoint 数 $N = 377,772 \ne 0$，样本数 $n = 2,500 \ne 0$。分母非零。
- **样本容量阈值检测**：样本 $n = 2,500 \ge 10$，不存在小样本退化（未低于安全阈值 10）。
- **包含概率有效性**：$\pi = 0.00661775 > 0$，非退化。
- **退化标志结论**：`is_degenerate = false`，退化原因列表为空 `reasons: []`。总判据有效，无需排除。

---

## 4. 上界膨胀诚实说明 (Inflation Honesty Disclosure)

该宽松上界统计包含了样本内全部 7,204 笔具有签名者净资产正变化的成功交易：
1. **转账与提现推高**：包含普通个人转账、中心化交易所热钱包提现入账、以及各类合约资金划转（如单一 SUI 入账即高达 352 万枚，USDC 达 241 万枚）。
2. **非套利兑换**：包含普通用户的单向 DEX 现货兑换（例如卖出 A 获得 B），因 N-008 明确不扣除负腿（卖出 A 的成本），买入入账的 B 被全额计为正向变动。
3. **指标本质**：该上界数值为**粗筛上限（Upper Screen Metric）**，严重高估真实套利空间，**绝非已实现套利净利（Not Realized Profit）**。由于该粗筛上限远大于 $100/天，Sui 链不能在上界阶段直接判关，必须进入精确套利会计与归因分析。

---

## 5. 定价资产清单与 SHA256 溯源

| 资产类型 | 资产标识符 (coinType) | 精度 | 定价方式 | 价格源与密码学哈希 |
| :--- | :--- | :--- | :--- | :--- |
| **SUI** | `0x0...02::sui::SUI` | 9 | Binance 逐小时收盘价 (均价 $1.0539 USD) | 原始响应哈希: `7bb565abecbc95299efb1b0bb8ecdad049c051a28558a8dcb5a6cbe59093fef3`<br>Gzip哈希: `72bff86b46831adeaeb15640f9e896cdc0413bedc794533e4caeaadcd77fe1ab` |
| **Native USDC** | `0xdba...00e7::usdc::USDC` | 6 | 固定 $1.00 USD | Circle 官方发行原生稳定币锚定 |
| **Wormhole USDC** | `0x5d4...93bf::coin::COIN` | 6 | 固定 $1.00 USD | 跨链主流稳定币锚定 |
| **未定价长尾代币** | `DEEP, WAL, CETUS, MAGMA, STSUI` 等 | 各种 | 记为 $0.00 USD（独立计数 645 笔） | 无无需 key 权威公开定价源，诚实归零并计数 |

---

## 6. 三笔代表性样本独立脱机密码学验真

由独立生成的验证脚本 `verify_samples.py` 重新解压原始 gzip 块并执行密码学哈希比对与字段解析，结果 3/3 全部通过：

### 样本 1
- **Digest**：`G8Rj9LtCUgPjuDenUBV4BaVAVP6unNEWTGJfbVQ5TC9Q`
- **Checkpoint SN**：`331737320`
- **原始数据文件**：`checkpoint_331737320_page_0.json.gz`
- **原始文件 SHA256**：`c11d23c0d230be66362756d39f7ef9c2104a6a7fd6ec156fa01648101a363f01`
- **签名者 (Signer)**：`0x5e95981b1a4c62082ffb1093b899d642e83238a8aa7822f8de7d3052efd4e6b5`
- **执行状态**：`SUCCESS`
- **资产变动净值**：`0x2::sui::SUI`: `+9,797,330 MIST` ($0.009797 SUI，折合 $0.010041 USD)
- **校验命令输出**：`-> PASS: SHA256 verified. Signer verified. Status verified. Positive net asset changes confirmed.`

### 样本 2
- **Digest**：`2ogY1NxVWXpBRxE48pmVYDosBbQRXq85kM2FrW4qa3vD`
- **Checkpoint SN**：`331737847`
- **原始数据文件**：`checkpoint_331737847_page_0.json.gz`
- **原始文件 SHA256**：`fc12821c8bc663b8dfeaede55eff2fb6a1d16a535b5a7a5e64bd0cf87aeacf37`
- **签名者 (Signer)**：`0xffd4f043057226453aeba59732d41c6093516f54823ebc3a16d17f8a77d2f0ad`
- **执行状态**：`SUCCESS`
- **资产变动净值**：`0x2::sui::SUI`: `+389,972 MIST` ($0.000390 SUI，折合 $0.000399 USD)
- **校验命令输出**：`-> PASS: SHA256 verified. Signer verified. Status verified. Positive net asset changes confirmed.`

### 样本 3
- **Digest**：`HNWoz4PtsHSDnScZia7WSd5JVLRzoRNguUeXbeQ9qYQN`
- **Checkpoint SN**：`331737847`
- **原始数据文件**：`checkpoint_331737847_page_0.json.gz`
- **原始文件 SHA256**：`fc12821c8bc663b8dfeaede55eff2fb6a1d16a535b5a7a5e64bd0cf87aeacf37`
- **签名者 (Signer)**：`0xffd4f043057226453aeba59732d41c6093516f54823ebc3a16d17f8a77d2f0ad`
- **执行状态**：`SUCCESS`
- **资产变动净值**：`0x2::sui::SUI`: `+320,964 MIST` ($0.000321 SUI，折合 $0.000329 USD)
- **校验命令输出**：`-> PASS: SHA256 verified. Signer verified. Status verified. Positive net asset changes confirmed.`

---

## 7. 外部交付物清单与可复现执行

外部数据目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_20261009T195720Z`
（工作区软链接：`externaldata/nevm/sui/n008_upper_20261009T195720Z`）

- `pertx_ledger.jsonl.gz`: 逐笔包含正向变动的交易台账记录（压缩大小约 591 KB）；
- `psu_ledger.json`: 全部 2,500 个 Checkpoint PSU 的正向变动分布记录（大小约 320 KB）；
- `prices/price_metadata.json`: 完整价格源与 K 线数据元数据及 SHA256；
- `summary.json`: 汇总指标与状态机判定；
- `verify_samples.py`: 独立脱机验真脚本。

### 复现命令
```bash
# 1. 运行上界筛选主程序
python3 tools/onchain_research/nevm_sui_upper_n008.py --output-dir "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_20261009T195720Z"

# 2. 运行样本验真脚本
python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_20261009T195720Z/verify_samples.py"
```

## 二级登记边界

源提交c6fd56d356d30cade2935f9262a32b5acbc57055，工作树干净。执行器交付/summary/PSU累计和日化折算已对账，二级按N008阈值直接计算：925356501.78 USD/天≥100，登记PRECISION_REQUIRED，不能上界判关；这不代表G1精确净利通过。价格缓存26小时；逐交易用对应小时close代理，非窗口精确VWAP；稳定币1美元代理；三例金额通过。
SUI原三页样本脚本实际exit0，日志N008/SUI-T2-raw-check.log；旧N006第一次执行器exit3，第二次同级会计仍运行，沿用既有有限任务，不另开重复会计。
