# N009 STRK 第一次验收后唯一修订报告 (REVISION)

## 1. 修订背景与执行声明

- **修订触发**：N009 STRK 第一次交付验收后的唯一离线修订，依据专项修订规格及 N010 最新用户指令执行。
- **执行模型**：`gemini-3.8-flash-high`，单代理纯离线执行，未开启任何子代理或独立评审。
- **总截止时间与缓存**：严格恪守原始总截止时间 `2026-10-09T20:35:44Z`。全流程基于既有外置磁盘离线缓存（`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/run_20261009_corrected/raw`），不延长截止时间、不重新采集、不发起任何网络请求。
- **只读硬线恪守**：不签名发送任何交易、不触碰私钥、不注册付费服务、不调用生产 RH/SSH 节点、不执行任何删除或 git reset 操作；保留原有交付文件与历史缓存目录，独立新增修订目录。
- **验收态度**：本报告仅客观呈现重算事实、修复漏洞与缺口说明，**严禁自行宣称二级验收通过**，交付结果呈请二级审核。

---

## 2. 待修问题对账与会计口径重构

### 2.1 主金额净变动核算修正
- **旧交付漏洞**：原工具直接采用 `sender_gross_strk_rec = sender_received.get(strk, 0)` 作为毛收益主金额，未扣除签名者在交易内的非 gas 支出，将“资产总流入”与“套利顺差”混为一谈。
- **修订后会计口径**：
  1. 准确分离交易支出与 gas fee：向 Sequencer（`0x01176a1bd84444c89232ec27754698e5d2e7e1a7f1539f12027f28b23ec9f3d8`）转账的 STRK 严格记为 gas 手续费，从签名者交易支出中剔除并单独核算。
  2. 计算签名者资产 A（STRK）净变动：
     $$\Delta_A = \text{sender\_received}[A] - \text{sender\_spent\_ex\_fee}[A]$$
  3. 主金额毛收益严格采用：
     $$\text{gross\_profit} = \max(\Delta_A, 0)$$
  4. 净利润核算：
     $$\text{net\_profit} = \text{gross\_profit} - \text{fee\_paid}$$
  5. 明确事实界限：经全量核验，51 笔候选中签名者的 `sender_spent_ex_fee[A]` 均为 0（签名者并未流出本金）。因此在代码与文档中严格明确：**严禁将合约的普通收入、做市分润或合约自身的流出混淆为“签名者先支出了本金 A”**。

### 2.2 严格本金口径 vs 宽松 Flash 借贷路径分列
- **严格签名者自付本金口径（Strict Signer-Direct Principal）**：
  - 定义：要求签名者账户在链上直接转出资产 A（STRK）作为交易本金。
  - 核算事实：在全部 51 笔候选交易中，所有签名者的直出本金均为 0（`sender_direct_spent_fri == 0`）。
  - 核算结果：**入选候选 0 笔，日化上界确凿为 0.00 USD/天**（该 0 值为链上客观技术特征，并非覆盖缺口）。
- **宽松 Flash / 瞬时流动性借贷路径（Loose Flash Loan Path）**：
  - 旧推断漏洞：原交付仅以“包含 $\ge 2$ 个 Swap 事件且签名者收到 STRK”，即推断交易构成了完整的闭环循环套利。
  - 规格纠正：用户及验收规则明确要求——**“不得以两个 Ekubo 事件+收到 STRK 推断闭环。Ekubo 闪借路径须逐笔从 Swap 池资产方向证明 A->...->A；缺证明则 UNKNOWN”**。
  - 事实对账：离线缓存中的 Ekubo Swap 事件仅记录了池子代币对密钥与 delta，现有工具与离线数据缺乏对 Swap 池内部代币置换有向图是否闭合成 `STRK -> Token_X (-> Token_Y) -> STRK` 的逐笔数学证明，无法排除普通跨池拆单兑换、清算分成、做市滑点结余返还等非循环形态。
  - 修订裁决：在缺乏逐笔 Swap 池代币流向证明的前提下，宽松 flash 路径的循环套利闭环判定与真实上界**客观裁决为 UNKNOWN**。
  - 对比基线保留：将旧交付测算值（51 笔候选，毛利 99.91 STRK / $6.62 USD，展开 $518.46 USD/天；扣 fee 净利 67.47 STRK / $4.47 USD，展开 $350.14 USD/天）作为“缺乏闭环证明的历史参考基线（Unverified Baseline）”如实披露，以供缺口对比。

### 2.3 价格基准规范与 93 笔缺失披露
- **报价均价属性**：价格源自 Binance 1h Klines 24h 收盘价的简单算术均价（$0.06623296 USD），未结合成交量加权，**严禁写为 VWAP**，统一更正为 `price_hourly_mean_usd`（Simple Hourly Mean）。
- **93 笔缺失交易（89 笔缺失回执 + 4 笔未知布局）**：
  - 占比抽样总交易的 3.29%（93 / 2828）；
  - 修订规范明确：**93 缺失不算零**。受限于 2026-10-09T20:35:44Z 离线采集截止线，不可假定其贡献为 0，其真实闭环状态为 UNKNOWN；
  - 潜在漏计范围：若这 93 笔中存在真实循环套利，则构成抽样外推潜在的漏计不确定性区间（上限不确定度最高为 3.29%）。

### 2.4 最新 N010 指令合规
- **取消 100USD/天 自动关闭与自动终裁**：废止 `PRECISION_REQUIRED` / `UPPER_BOUND_CLOSE` 门控判断，废止 `G1_MET_PRECISION_REQUIRED`。
- **不输出终裁**：不输出“推进”、“放弃”、“低成本待命”等终裁。
- **分类置空**：`classification: null`。
- **成本与可达净利**：
  - “免费读数据不证明免费执行”：公共 RPC 仅能用于离线只读分析，高频生产环境下的节点与执行基础设施月成本未知，`monthly_infra_cost_usd: "UNKNOWN"`；
  - 在位者推断上界并不等于我方可达净利，且闭环未证实，`attainable_monthly_net_usd: "UNKNOWN"`，`attainable_net_day_usd: "UNKNOWN"`，`net_coverage_ratio: "UNKNOWN"`；
  - FOMO 选项：缺少公开历史高频 MEV 看板，`fomo_option: "UNKNOWN"`。

---

## 3. 修订前后核心数据对比总表

| 核算维度 / 指标项 | 第一次交付旧值（DELIVERY_STRK_CN.md） | 本次唯一修订值（REVISION_STRK_CN.md） | 差异与修订说明 |
|---|---|---|---|
| **严格签名者自出本金上界** | 0.00 USD/天（附带口径） | **0.00 USD/天（确凿为 0）** | 51 笔交易签名者均未直接出资本金，确凿为 0 |
| **宽松 Flash 路径闭环状态** | 推断为闭环套利（51 笔） | **UNKNOWN** | 缺 Swap 池 A->...->A 方向证明，依规禁止推断 |
| **宽松 Flash 真实日化上界** | $518.46 USD/天（毛利） / $350.14（净利） | **UNKNOWN** | 闭环未证，上界属于 UNKNOWN |
| **宽松未验证历史参考基线** | - | **$518.46 USD/天（毛） / $350.14（净）** | 作为未证实闭环的历史基线保留披露对比 |
| **主金额计算公式** | `sender_received`（总流入） | **$\max(\text{rec} - \text{spent\_ex\_fee}, 0)$** | 严格扣除交易支出再取正变动 |
| **价格基准标签** | `price_vwap_usd` | **`price_hourly_mean_usd`** | 纠正为小时算术均价，绝非 VWAP |
| **93 笔缺失交易处理** | 直接略过（视为 0） | **UNKNOWN（披露 3.29% 漏计区间）** | 不算零，披露潜在漏计上限不确定度 |
| **100 USD/天 门控状态** | `PRECISION_REQUIRED` | **`NO_FORECLOSURE_PENDING_EVIDENCE`** | 最新 N010 取消 100USD/天 自动判关 |
| **N010 战略归类** | 推进 | **null** | 依规取消推进/放弃/待命终裁，设为 null |
| **基础设施月成本** | 0.0 USD/月（免费公共端点） | **UNKNOWN** | “免费读数据不证明免费执行”，实际成本未知 |
| **可达月净利润** | 10,504.24 USD/月 | **UNKNOWN** | 在位者上界不等于我方可达净利 |
| **净覆盖比率** | `DEGENERATE_DIV_ZERO` | **UNKNOWN** | 成本与净利均未知，覆盖比未知 |
| **FOMO 期权** | UNKNOWN | **UNKNOWN** | Starknet 缺乏高频 MEV 历史看板 |

---

## 4. 关键产物与完整 SHA256 清单

| 产物文件 | 绝对路径 | SHA256 校验和 |
|---|---|---|
| **自有 N009 修订工具** | `tools/onchain_research/nevm_strk_cycle_upper_n009.py` | `0ea8e68e9b3472df06b3db49ec3a5f9079ad78f92495a0012fec8b2510b94322` |
| **价格基准元数据** | `.../prices/price_metadata.json` | `83e01556f17e094e3b1d8181880e2444fd34d10908d98a8457b725d464d366f1` |
| **修订逐笔账本 (pertx)** | `.../n009_cycle_upper_revision_20261009T203302Z/pertx.json` | `8d87f6ecc07f54b46eaa4d2a6f93fad972da0c1e3265683f70f7633188ee309b` |
| **修订区块记录 (psu)** | `.../n009_cycle_upper_revision_20261009T203302Z/psu.json` | `80a48621997b5c3530a82546935db280395758f7b64f2a2e0c3cb3057e8b4cf3` |
| **修订汇总表 (summary)** | `.../n009_cycle_upper_revision_20261009T203302Z/summary.json` | `d5843c210727560e35b432845b0a72814fc2301e20106cd9e40c9394803637cc` |
| **三样本验证脚本** | `.../n009_cycle_upper_revision_20261009T203302Z/verify_samples.py` | `69a983a2c7079f85b7eb2f78d330e209856124387d31895acc5989d9450b65f0` |
| **样本 1 原始回执** | `.../raw/receipt_0x67c8dcb78b6d29.json.gz` | `d608ef472bed374431a582c689fa1de62a7311d85c83dbc1cb05ee3e29c60a62` |
| **样本 2 原始回执** | `.../raw/receipt_0x17078e2bcb7b84.json.gz` | `710d53a4d9ce37acf7b760d22979c64bca89e6ed2fbfd26132a11d089eb332d5` |
| **样本 3 原始回执** | `.../raw/receipt_0x6977d6f5092408.json.gz` | `9b574cf4179bdb097bb960600a75c717c7d642a2953173873f5da476119c6341` |

---

## 5. 三原始样本精确 Assert 验证报告

运行修订后的验证命令，重新读取磁盘原始 gzip 文件并执行强断言：
```bash
python3 tools/onchain_research/nevm_strk_cycle_upper_n009.py --verify-samples
```

### 5.1 精确断言项说明
1. **回执完整性**：原始 gzip 文件 SHA256 校验和必须与磁盘记录完全一致。
2. **主金额净变动**：精确断言 $\max(\text{rec} - \text{direct\_spent}, 0) == \text{gross\_strk\_fri}$。
3. **严格本金归零**：精确断言 $\text{sender\_direct\_spent\_fri} == 0$（确凿证明无签名者直出本金）。
4. **闭环方向未证断言**：精确断言 `is_cycle_direction_proven is False` 且 `direction_proof_status == 'UNKNOWN_PROOF_MISSING'`。
5. **中间资产归零**：精确断言非 STRK 资产的净变动严格为 0。

### 5.2 实际终端验证输出记录

```text
=== STARTING INDEPENDENT RE-VERIFICATION OF 3 RAW STRK N-009 REVISION SAMPLES ===
Target Raw Directory: /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/run_20261009_corrected/raw
Sample Count: 3
---------------------------------------------------------------------------
[PASS] Sample 1 (Tx 0x67c8dcb78b6d29...):
  - Block Number: 16106767
  - Raw Receipt SHA256: d608ef472bed374431a582c689fa1de62a7311d85c83dbc1cb05ee3e29c60a62 (MATCHED)
  - Signer / Actor: 0x5d02a2253c53b5f50de386a08d9b5be3139c40dc326f3ad09f37ea3609d7f58
  - Called Program: 0x6c77f1b24165522c127aa771c3de240bf229933c687c7e286459f54e402daec
  - Verified Swaps: 3 swaps across ['Ekubo']
  - Gross STRK Inflow: 53.924111 STRK ($3.5716 USD)
  - Direct Principal Spent: 0.000000 STRK (PROVEN ZERO)
  - Gas Fee Paid: 13.360836 STRK ($0.8849 USD)
  - Net STRK Gain: 40.563276 STRK ($2.6866 USD)
  - Swap Direction Proof: UNKNOWN (Missing pool-level A->...->A proof; verified by assert)
  - Non-STRK Intermediate Deltas: {} (ALL EXACTLY 0)
---------------------------------------------------------------------------
[PASS] Sample 2 (Tx 0x17078e2bcb7b84...):
  - Block Number: 16118902
  - Raw Receipt SHA256: 710d53a4d9ce37acf7b760d22979c64bca89e6ed2fbfd26132a11d089eb332d5 (MATCHED)
  - Signer / Actor: 0x2d0cea67f49265cba6d8c37b665d70094568ab54b4d956cb222bc7f01115725
  - Called Program: 0x168f8d17a5c5756bc17b6440e9812d45b6385dd31a2306c84eb66e442128e2e
  - Verified Swaps: 3 swaps across ['Ekubo']
  - Gross STRK Inflow: 8.445870 STRK ($0.5594 USD)
  - Direct Principal Spent: 0.000000 STRK (PROVEN ZERO)
  - Gas Fee Paid: 2.524817 STRK ($0.1672 USD)
  - Net STRK Gain: 5.921053 STRK ($0.3922 USD)
  - Swap Direction Proof: UNKNOWN (Missing pool-level A->...->A proof; verified by assert)
  - Non-STRK Intermediate Deltas: {} (ALL EXACTLY 0)
---------------------------------------------------------------------------
[PASS] Sample 3 (Tx 0x6977d6f5092408...):
  - Block Number: 16094389
  - Raw Receipt SHA256: 9b574cf4179bdb097bb960600a75c717c7d642a2953173873f5da476119c6341 (MATCHED)
  - Signer / Actor: 0x74c419c93e6483646cff8ca0d0be1415a4810b87ce1eb860907d42db1432452
  - Called Program: 0x2384b02e542f5d8fdc7c4fc4e622223b4c8cf0c002de1a9abf7695ed2f2a19b
  - Verified Swaps: 3 swaps across ['Ekubo']
  - Gross STRK Inflow: 5.905877 STRK ($0.3912 USD)
  - Direct Principal Spent: 0.000000 STRK (PROVEN ZERO)
  - Gas Fee Paid: 0.714878 STRK ($0.0473 USD)
  - Net STRK Gain: 5.191000 STRK ($0.3438 USD)
  - Swap Direction Proof: UNKNOWN (Missing pool-level A->...->A proof; verified by assert)
  - Non-STRK Intermediate Deltas: {} (ALL EXACTLY 0)
---------------------------------------------------------------------------
=== ALL 3 RAW REVISION SAMPLES INDEPENDENTLY RE-VERIFIED SUCCESSFULLY ===
```

---

## 6. 缺口与局限性全面披露

1. **Swap 池资产方向证明缺口**：
   Ekubo Core 的单例交易机制下，虽然观测到了 Swap 事件与代币对，但现有数据缺少对多跳交易内部代币兑换方向的逐笔定向解析（即证明资金流向确实闭合成 STRK $\to$ Token_X $\to$ STRK）。不能排除被调用合约执行跨池搬砖、清算或普通大额兑换拆单的可能性。宽松 Flash 路径按规则裁定为 UNKNOWN。
2. **93 笔缺失回执与未知布局交易**：
   全量 2,828 笔交易中存在 89 笔缺失回执与 4 笔未知布局，占 3.29%。由于恪守离线截止时间（2026-10-09T20:35:44Z），这 93 笔不可算作零贡献，真实贡献定为 UNKNOWN，构成潜在漏计范围。
3. **基础设施与可达净利界限**：
   虽通过公共 RPC 完成了历史数据离线检索，但这仅证明只读可行，不代表具备低时延链上套利执行环境。高频生产环境下的月基础设施成本以及我方的实际可达净利均属于 UNKNOWN。
4. **审核状态**：
   本次修订严格按照规格纠正了主金额公式、分列了严格与宽松口径、更正了均价属性并披露了缺口。**本代理严禁自我宣称二级验收通过**，成果提交 primary 等待二级审查裁决。
