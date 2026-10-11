# N015-BCH 链上研究交付报告 (DELIVERY_CN)

## 1. 范围、审计与诚实状态 (Scope & Integrity)
- **冻结范围**：高度 `972338` 至 `972347`（10 个区块，3731 秒 ≈ 1.04 小时），总交易 `676` 笔。
- **观测范围局限**：10 个已解析区块为有限局部窗口，不可外推为全网 100% 结论，空检测不代表全网为 0。
- **HTTP 原始字节状态**：标为 `UNKNOWN`，audit_logs 记录 53 条内存 SHA 日志，但磁盘未保留原始二进制文件，不谎称已证。
- **UTXO Satoshi 守恒**：`666/666` (100.0%) 满足 `fee = in - out`；属于 API 解析字段验证，父交易原始完整性标为 `UNKNOWN`。

## 2. DEX 成交与启发式辨析 (DEX Execution & Heuristics)
- **CashTokens 交易**：共 `218` 笔。确证 DEX 撮合成交 `>=2` 笔（样本 2 聚合买入与 Tx `841618f1` 聚合卖出）。
- **启发式候选局限**：Cauldron 159 笔池 sats 净增为 0（1800-1800），实为同一用户 `bitcoincash:qqm3q7al5elfddgx2zm6d96a8wwg5xpyac6udvzg4k` 提取代币的水龙头/释放契约，非 AMM 撮合；Guru 30 笔为状态心跳。
- **代币定价源**：标为 `UNKNOWN`，无法折算，原因是公开免费免Key接口未提供各Category无套利深度公允价，禁猜 1 USD。

## 3. 代表性样本核验 (Representative Samples)
1. **Cauldron 释放契约**：Tx [`04dfab554e...`](https://blockchair.com/bitcoin-cash/transaction/04dfab554e297d11c4b2a02d9f42b19562479b1b885225396c97d8f99868dd56) 用户支出 2800 sats(1000 dust+1800 fee)领 60000000 代币；池 sats 净增 0，非 AMM 买卖。
2. **Guru 3池聚合买入**：Tx [`aec8ab8f76...`](https://blockchair.com/bitcoin-cash/transaction/aec8ab8f76e0cb03914a96a0ac5157519ef360609b96acd9685fd6e6d084ae60) 3 池代币减少 8416，用户输出精确接收 8416；池 sats 增 30000000，用户支出 30002896 sats。
3. **预言机状态心跳**：Tx [`135e0cf1d4...`](https://blockchair.com/bitcoin-cash/transaction/135e0cf1d4cae17f0f2bcf09d7538ccfca11cd8f3dbfb49d0afafce58d3953c3) commitment 时间戳递增 600 秒，Price 指标变动 10，付矿工费 999 sats，0 代币成交。

## 4. 闭环套利与裁决判据 (Arbitrage & Triage)
- **可翻转基准测试**：内置合成闭环测试通过率 `100.0%`（检测输出 1 笔闭环，证明算法真实可翻转）。
- **真实闭环套利**：严格同 owner 同资产 A gross 付出又回收且净正的原子循环为 `0` 笔。
- **判据退化**：样本 `n=0` 触发判据退化，显式标为 `DEGENERATE` 并排除出总判；跨交易策略缺少全局图谱标为 `NOT_TESTED`。
- **裁决建议**：维持 `待命` 观测建议。单池 UTXO 序列化争用严重，现阶段无无风险原子闭环套利空间。
