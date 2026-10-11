# N015-BCH 链上研究交付报告 (DELIVERY_CN)

## 1. 范围与数据源 (Scope & Sources)
- **网络与执行模型**：Bitcoin Cash 主网 (BCH Mainnet)，UTXO 原生 CashTokens (CHIP-2022-02) + P2SH32 契约 (Covenants)
- **冻结区块范围**：高度 `972338` 至 `972347`（共 10 个区块，涵盖时间 3731 秒 ≈ 1.036 小时）
- **审计分母与采样率**：总交易数 `676` 笔，采样率 `100.0%` 全账本确定性审计（无概率采样偏差）
- **真实免Key接口**：
  - `https://api.haskoin.com` (Haskoin Store REST API, 延迟 500-1100ms)
  - `https://bch.mempool.space` (Mempool Space API, 延迟 300-800ms)
  - `https://api.blockchair.com` (Blockchair Stats, 430 限额退避记入审计)
  - 所有 HTTP 请求字节数、SHA256、UTC 时间戳、状态码落盘至 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/BCH/20261010T234844Z/audit_logs.json`

## 2. 账本守恒与 CashTokens 结构 (Ledger Conservation & CashTokens)
- **UTXO Satoshi 守恒**：`666/666` (100.0%)，严格满足 `fee = sum(inputs.sats) - sum(outputs.sats)`。
- **CashTokens 交易总数**：`218` 笔。
  - **Cauldron AMM 池交易**：`159` 笔（Category `c7f827fcab44fc25094a5cf9ba9089ce8c1073fa64730d504380c321ed861f82`）。
  - **BCH Guru AMM 多池聚合交易**：`5` 笔（Category `4425a0e2ca5109d0261ec0a95d1cd6ffa3c389fb4ac0b5b50cb1a4afc5ac6924`）。
  - **Oracle 状态心跳交易**：`6` 笔（Category `886c30d7ddc282ea0fada037b36e258224ce03d25bb8341da4cde824830d0dbe`）。
- **Token 价值与定价**：标注为 `UNKNOWN`，原因是公开免Key接口无链上实时撮合深度对USD公允折算源，禁止臆测 1 USD 汇率。

## 3. 真实样本逐项断言 (Representative Samples)
1. **Cauldron AMM 单跳兑换**：Tx [`04dfab554e297d11c4b2a02d9f42b19562479b1b885225396c97d8f99868dd56`](https://blockchair.com/bitcoin-cash/transaction/04dfab554e297d11c4b2a02d9f42b19562479b1b885225396c97d8f99868dd56)
   - 支出: 用户消耗 2,800 sats (1,000 dust + 1,800 fee)；
   - 回收: 获得 60,000,000 代币；池储备精确减少 60,000,000；代币未花费，非闭环套利。
2. **BCH Guru AMM 3池聚合兑换**：Tx [`aec8ab8f76e0cb03914a96a0ac5157519ef360609b96acd9685fd6e6d084ae60`](https://blockchair.com/bitcoin-cash/transaction/aec8ab8f76e0cb03914a96a0ac5157519ef360609b96acd9685fd6e6d084ae60)
   - 支出: 用户支出 30,002,896 sats，3 个流动性池对应增加 30,000,000 sats，手续费 1,004 sats，粉尘 1,892 sats；
   - 回收: 3 池代币减少量合计 8,416，用户输出 3 精确接收 8,416 代币；单向买入，非闭环套利。
3. **Oracle 预言机时间戳/价格递增**：Tx [`135e0cf1d4cae17f0f2bcf09d7538ccfca11cd8f3dbfb49d0afafce58d3953c3`](https://blockchair.com/bitcoin-cash/transaction/135e0cf1d4cae17f0f2bcf09d7538ccfca11cd8f3dbfb49d0afafce58d3953c3)
   - 契约提交状态: 时间戳递增 600s，Price V0 增 10，V1 降 25；手续费 999 sats；状态维护非交易兑换。

## 4. 判据退化与建议裁决 (Triage & Degradation)
- **原子循环判据**：闭环套利样本 `n=0`，触碰样本量下限，显式标为 `DEGENERATE` 并排除出总判。
- **建议档位**：`待命`。
- **判据变量组装论据**：在1小时冻结窗口（高度972338-972347，676笔交易）内，检测到164笔DEX池交互（Cauldron AMM 159笔，BCH Guru AMM 5笔），覆盖率达100%账本审计；但严格原子闭环套利样本n=0（标为DEGENERATE）。UTXO原生DEX具备P2SH32契约与CashTokens内省能力，但单池UTXO序列化导致回转交易高频争用。建议维持待命观测。
