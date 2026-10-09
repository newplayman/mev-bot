[DONE] 清算 receipt 阶段核验完成；G002b全链Top20仍进行中。
# G-002b：Morpho 清算 receipt 阶段证据

- 范围：Robinhood Mainnet，2026-10-02 11:05:38Z 至 2026-10-09 11:05:38Z；本报告仅覆盖全窗 61 个 Morpho Liquidate 事件所属的 48 笔交易，不代表全链资产榜。
- 事件日志全窗过滤器覆盖 5,925,985/5,925,985 块；48/48 receipt 成功且 status=1，交易哈希、区块号及 61 个 event 的 logIndex/caller/borrower 均逐笔匹配。
- 原有 5 笔 receipt 与新增 43 笔 raw 合并；新增端点 Pocket 30 笔、dRPC 13 笔。完整逐笔 join：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/receipt_join_complete_20261009T1235Z/all_48_receipt_join.jsonl`，SHA256 `9a8716576da36752b21e9176d98702304cd8d589b7f3d174d6fc77d0e4a22c50`。
- 每笔 receipt 保存 Transfer 腿及 address×token signed raw delta；Liquidate event 金额与 Swap 日志只作机制标签，不重复累计到 Transfer 账本。
- 48 笔清算交易均含 AMM Swap：V2 15 条、V4 39 条、V3-like 17 条、Pancake V3-like 1 条；协议 emitter 地址数分别 1/1/8/1，表示观察到的场所数，不是独立交易者数。
- 观察到 18 个不同 Liquidate caller 地址、45 个 `tx.from` 地址；控制关系/独立 operator 数 UNKNOWN。caller、提交地址与正向 Transfer 净收地址分别保存。
- 使用 71 个 token 地址的 Morphо market snapshot `priceUsd` 与一致 decimals；报价时间随每条腿保留。报价是 2026-10-09 的最新市场状态，不是历史成交价。
- 仅 1 个 receipt 流 token 未有可用报价：`0xb773ec2c326b7f98a5a83fc098825492f020a4c7`；其 raw signed delta 保留。原生币/internal flow 与 gas 的 USD 成本 UNKNOWN。
- 最大同窗地址净收样本 `0x2206a5791be6a9c46fecb3604748aa412ae54a9a`：8 笔相关交易累计 USDG `+12,174,222,232` raw，按 snapshot 约 `$12,172.318674728785560639904`；它不是 Liquidate caller。此数是同 tx 转账观察，不证明因果或利润。
- Liquidate caller 地址同 tx 可定价 Transfer 净变化约 `+$676.385687023615791025636` snapshot；事件金额、Swap 换币腿、负债/本金、gas及资产历史价格不完整，不能解释为收益或 PNL。
- 每日 Liquidate event 数为 17/17/1/8/3/3/11/1（10-02 至 10-09 UTC）；receipt 交易数为 12/12/1/8/3/3/8/1。它只证明机制事件发生，不证明某地址持续获利。
- 样例/Top20 仅限这 48 笔事件 receipt 的同 tx Transfer 现金流，详见同目录 `top20_same_tx_liquidation_snapshot_flow.json`；全链 Transfer 扫描仍不完整，禁止用此替代全链 Top20。
- 全链 Transfer run `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/full7d_all_transfer_20261009T1235Z` 按 frozen window 续采（最新PID见全scope报告）；覆盖和缺口应以其最新 manifest union 重算。冻结 window SHA 前后均为 `40ead38b3bd56d52acad2352ee5cd23a52246565593f351405b654c3f50684b1`。
- 采集 800-block 试验的 48 父窗中 28 个触发 official 9,000-log guard split，故已按批准恢复 500-block 初始窗；旧 800 raw 保留，不再调参。
- 代码提交：`c8c696ee`、`923e626e`、`8e951c6c`、`2664f142`；定向测试最新实际结果 `19 passed`，CLI `--help`、`py_compile`、`git diff --check` 均通过。
- 状态：清算机制样本已逐 receipt 对账；全链排名、全资产估值与净利润结论仍证据不足，需等待全 Transfer 覆盖并保留未定价项。
- 二级独立逐48份原receipt核交易hash/status/block，重算全部participant×token signed delta与join一致；不是仅采信三级布尔结论。
- 两个相关净收地址分别在4/6个UTC日期出现：0x2206…49a为8tx、快照$12,172.318674728785560639904；0xafc9…a43fd为18tx、$1,306.174014134076115365988。仅同清算tx现金流，非因果收益或利润。
