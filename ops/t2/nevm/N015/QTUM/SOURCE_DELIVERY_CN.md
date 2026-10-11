# N015-QTUM 部分交付

- 当前结论：公开 schema 可读，实时 API 探测未取得 HTTP 状态或链上响应体；样本数 0，候选与覆盖均 UNKNOWN。负结论可接受，不粉饰为收益机会。
- 任务指定截止 01:45Z 已早于本轮起始 02:22:06Z；因此没有声称完成约 1 小时冻结采样。观察区间 02:22:06Z–02:23:25Z。
- Qtum Core 官方仓库说明其采用 UTXO 并支持 EVM 合约；qtuminfo-api README 分列主网与测试网 API，并说明分页上限 100；交易 schema 文档呈现 `refundValue`、`fees`、合约 `sender`、`gasUsed`、QRC20 `decimals` 等字段。字段存在不等于本轮取得了 live raw 证据。
- 实际 HTTP：4 份官方 raw API schema 文档均 status 200；主网/测试网各 `latest` 与 `/info` 共 4 次调用均在 TLS/连接阶段失败、status null，未得到区块、交易或 swap 样本。不得从空检测推出全网 0。
- 端点请求严格分开：`https://qtum.info/api/` 主网，`https://testnet.qtum.info/api/` 测试网。原始响应与 manifest 位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/QTUM/20261011T022157Z/`。
- raw SHA256：`00-block.md.raw` 459de3724f5d77982bb62374c1256c8d9bc1d7b5d99478eb108d933b1d259927；`01-transaction.md.raw` 6b656a6ca8615e279815143cddcb4cf8e84ca0daa4ffd9da4b7102cfa11d05e7；`02-contract.md.raw` 58d1b499cf6a9d03882821e0aa3169894af55f47492e2e0db8d4a72b105b7c5d；`03-blockchain.md.raw` a7d11d17b66820819d90c5a7cc418bf20102f2a7801bc30ce70048f7092a6073。
- 官方来源： https://docs.qtum.site/ ; https://github.com/qtumproject/qtum/ ; https://qtum.info/ ; https://github.com/qtumproject/qtuminfo-api 。
- 未能核实 prevout fee、同 owner gross 往返、DEX 池归属、dust、奖励分类、payer/失败费或净收益；这些全部 UNKNOWN。

- 初始交付 commitSHA：`4cd439c7016e842f1675a5e5f34e3aaf4abb172e`；提交后 `git status --short --branch` 输出 `## nevm/n015-qtum`（clean）。
