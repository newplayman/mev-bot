# N015 Cardano 链上只读普查交付说明

## 1. 任务背景与执行概要
- **任务编号**：N015-CARDANO
- **目标网络**：Cardano eUTXO 链
- **执行原则**：只读普查、免鉴权公开 API（Koios REST API）、严格 <=0.5rps 请求限额、无写死结论、判据退化显式报告、保留旧未跟踪文件。

## 2. 实际数据覆盖与冻结窗口
- **窗口时间**：UTC `2026-10-10T21:00:19Z` .. `2026-10-10T22:00:13Z`（时长 3,594 秒，约 1 小时）
- **区块范围**：`14,051,743` .. `14,051,922`（共 180 个区块）
- **绝对 Slot**：`200,099,728` .. `200,103,322`
- **全量交易普查**：窗口内全部 180 区块共包含 `5,242` 笔交易，100% 索引
- **均匀随机抽样**：
  - 抽样种子：`20261010`
  - 抽样分母：`5,242` 笔
  - 样本量：`200` 笔
  - 实际覆盖率：`3.8153%`
- **原始数据落盘**：
  - 数据目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/CARDANO/20261010T212613Z-high`
  - `raw_http/` 下落盘 16 份完整原始 HTTP 响应 bytes，包含 manifest.json 记录 URL、HTTP 码、耗时与 SHA256。

## 3. 严格循环检验与退化判定
- **检验标准**：
  1. 单笔交易原子性；
  2. 同一地址 A 基础资产既有转出又有转入；
  3. 扣除手续费后净额大于 0；
  4. 中间代币残差绝对值 <= 1000 raw units（dust 门限）；
  5. >= 2 次真实 DEX pool swap 交互（监控 Minswap v1/v2, SundaeSwap, WingRiders, Spectrum, VyFinance 等官方验证器）。
- **判定结果**：
  - 样本 200 笔中检出严格循环数：`0` 笔
  - 判据退化标记：`DEGENERATE`
  - 总体循环与日化净利：`UNKNOWN`（严格遵循“不把空检测集当总体 0 或上界”原则）。
- **费用统计**：
  - 样本总手续费：`39,488,964` lovelace
  - 样本平均手续费：`197,444.82` lovelace（约 0.1974 ADA，折合约 0.05 USD）
  - Phase-2 质押（collateral）失败笔数：`0` 笔。

## 4. 真实排除例与独立对账
选取 3 笔具有代表性的排除例，经独立金额守恒与排除断言复核通过（`sum_in - sum_out == fee`）：
1. **[tx1](https://cardanoscan.io/transaction/9ee2ac33a087c53611cd098ef060e348b19cd8c84fa935e7f618d4f8f527e950)**（单向标准转账）：
   - UTXO 缓存 SHA256：`85c98c6eb27a3d96d2fb4a2e0301ee9fce534c43296218b133819e50696b7c39`
   - 输入 343,825,771 lovelace，输出 343,658,950 lovelace，差额 166,821 lovelace 等于手续费。发送者净变动 -2,166,821 lovelace，无 DEX 交互，排除。
2. **[tx2](https://cardanoscan.io/transaction/3ada9a1322d00a0c5e7bba28ef634aa3d7038042a2fbcecfa6b132c5b5f32c23)**（多原生资产转移）：
   - UTXO 缓存 SHA256：`85c98c6eb27a3d96d2fb4a2e0301ee9fce534c43296218b133819e50696b7c39`
   - 输入 3,613,682 lovelace，输出 3,443,077 lovelace，差额 170,605 lovelace 等于手续费。发送者净变动 -2,170,605 lovelace，无 DEX 交互，排除。
3. **[tx3](https://cardanoscan.io/transaction/e4707129ea159b37b3581fbf91b7325b0dabc1992d4ae5cf539d433556efb974)**（多输入代币分发）：
   - UTXO 缓存 SHA256：`85c98c6eb27a3d96d2fb4a2e0301ee9fce534c43296218b133819e50696b7c39`
   - 输入 2,791,866,204 lovelace，输出 2,791,658,727 lovelace，差额 207,477 lovelace 等于手续费。主地址净差 +372,000 lovelace，但流出 49,110,555 HOSKY 代币（中间资产净变动非 0），无 DEX 交互，排除。

## 5. 验证测试命令与实际输出
### 5.1 自测命令（包含反事实变异）
```bash
python3 tools/onchain_research/n015_cardano_census.py --self-test
```
实际输出：
```
=== Running N015 Cardano Self-Test ===
Assertion 1 Passed: Simple transfer correctly rejected.
Assertion 2 Passed: Single directional swap correctly rejected (DEX count < 2 and unclosed asset).
Assertion 3 Passed: Counterfactual mutation successfully flipped detector from False to True.
=== All Self-Test Assertions Passed (Exit 0) ===
```

### 5.2 真实样本独立复核命令
```bash
python3 tools/onchain_research/n015_cardano_verify.py
```
实际输出：
```
Loaded 200 tx_utxos and 200 tx_info records from raw cache.
=== Representative Excluded Sample Transactions Verification ===
--- Example 1: Simple Transfer (1 in, 2 out) ---
Assertion Passed: Balance conservation in - out == fee (166821 == 166821)
Assertion Passed: Strictly excluded from cycle arbitrage (DEX swap count < 2; net profit <= 0 or unclosed token)
--- Example 2: Multi-Asset Distribution ---
Assertion Passed: Balance conservation in - out == fee (170605 == 170605)
Assertion Passed: Strictly excluded from cycle arbitrage (DEX swap count < 2; net profit <= 0 or unclosed token)
--- Example 3: Multi-Input Aggregation ---
Assertion Passed: Balance conservation in - out == fee (207477 == 207477)
Assertion Passed: Strictly excluded from cycle arbitrage (DEX swap count < 2; net profit <= 0 or unclosed token)
Saved verified assertions to .../verified_sample_assertions.json
=== All 3 Candidate Excluded Assertions PASSED (Exit 0) ===
```

## 6. 会计与分类建议
- **执行设施成本**：Koios 公开只读端点费用 0 USD/月；但公开端点免费不等于我方实际总执行成本为零（专用节点、网络延迟、质押担保等缺项保持 UNKNOWN）。
- **分类建议**：`低成本待命（建议，待一级裁决）`。不因 100 USD/day 门槛关闭。

## 7. 变更文件与 Git 提交范围
- **Commit SHA**：`68034cc7d3c735b9bb00545ed709aefc125c188a`（分支 `nevm/n015-cardano`）
- **提交文件清单**：
  - `tools/onchain_research/n015_cardano_census.py`
  - `tools/onchain_research/n015_cardano_verify.py`
  - `docs/onchain-research/nevm/N015_CARDANO_CN.md`
  - `ops/t2/nevm/N015/CARDANO/RESULT.json`
  - `ops/t2/nevm/N015/CARDANO/PROPOSED_ROW.json`
  - `ops/t2/nevm/N015/CARDANO/DELIVERY_CN.md`

旧未跟踪文件 `tools/onchain_research/test_yaml.py` 严格保留，不修改任何他线或历史文件。
