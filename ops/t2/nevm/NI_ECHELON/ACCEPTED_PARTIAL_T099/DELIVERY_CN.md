# N-I Aptos Echelon 清算普查交付

## 结果

`RESULT.json` 的布尔结论由 `coverage_complete`、`event_count`、`liquidator_count`、`top1_event_share` 四个判据变量生成。当前 REST 仅证实 Aptos mainnet（chain_id=1）当前包 `0xc6bc…621ba` 的模块 ABI；官方公共 GraphQL introspection 只暴露 account/user transaction 查询，未暴露事件表。普通交易分页无法证明 protocol event 完整性，因此状态为 `DATA_BLOCKED_PARTIAL`，`event_count`、成功交易数、清算人数量、top1、各资产principal/seized/reward及reward median均为 UNKNOWN。已观测事件行数 0 仅是 lower bound，分母未知，不代表窗口内无事件。

当前 ABI 的 `lending::LiquidateEvent` 字段含 `liquidator_addr`、`borrower_addr`、`repay_amount`、`seize_shares`、`liquidator_shares`、`liquidation_fee_coins` 等。`repay_amount` 是本金偿还字段，不当作奖励；没有历史 event payload、市场 share 转换及资产关联，不能换算实际 seized/reward vectors。交易 sender 不被默认视为清算人；真实角色未验证。

当前模块接口 `lending::liquidate<T>`、`liquidate_fa` 及 `scripts::liquidate<T>`、`liquidate_fa` 来自当前包响应。部署升级世代未覆盖；当前状态响应不能证明30日历史部署。两条官方文档 markdown 直连均为 Cloudflare 403；未尝试绕过。

## 采集与证据

快照窗口 `[2026-09-11T11:23:28.735056Z, 2026-10-11T11:23:28.735056Z)`。raw 位于外置盘 `.../20261011T112328Z/`，8 次请求、总响应 171383 bytes，单响应最大 157225 bytes，远小于 8 MiB；请求速率：REST间隔≥2.6s、index间隔≥5.2s、docs间隔≥10s；无重试、无密钥、无付费注册。

可独立核验的响应：

| 请求/字段 | HTTP | 响应 SHA-256 |
|---|---:|---|
| GET Aptos REST `/v1/`：`chain_id`,`ledger_version`,`ledger_timestamp` | 200 | `66b9d9545d1a2f26b57ad5c72abfc779565af458e347f2feb47c07f50ddd86b1` |
| GET REST `/accounts/{package}/modules?limit=100`：4模块及 ABI/事件字段 | 200 | `e4094fe29cffa2c2dc08aed2d6de218f0ec5d224dc7483d0dcc0264a386d5b5e` |
| POST 官方 GraphQL `__schema`：`query_root` 名称 | 200 | `b96221f4b5c85638dc3ccc528e80752cb8831bbd6dc5b63e81097d8e25aa81b0` |
| POST GraphQL `query_root.fields`：`account_transactions`,`user_transactions`，无 events field | 200 | `6041e30844633f8e0371a08d6968250f6fb4fa7e7f3b1237d7f02df4afa664f8` |
| POST GraphQL `user_transactions` / `account_transactions` fields | 200 | `28b98df25b1d9340eac94efdd984610d5a7b937df2ac53b658f4083abb3d5f35` |
| GET Echelon liquidator docs `.md` | 403 Cloudflare 1010 | `21fce1a1123229d124e19364ff3022a67b73c73869f1c4dc8ef6bf2e9214bcbf` |

GraphQL `events` 表尝试也返回 HTTP 400，错误为 `Request for Deprecated Resource: events`，raw SHA `73745403ac441a0ee557a22bdc5d07a3fa3139da2339f5cd9d5c5994dea8d026`，见 `request_ledger_0004.json`。完整请求正文/时间/status/bytes/SHA 见外置 raw `request_ledger*.json`；逐文件最终 manifest 为 `raw_manifest_v2.json`（8响应）。raw没有超预算或大响应。

## 判定与重启条件

谓词结果为 DATA_BLOCKED_PARTIAL：完整覆盖为 false，其余关键计数/占比未知；该状态不等于完整窗口下的 ABANDON。仅在找到免费的、能证明覆盖30日所有 generation 的完整 protocol event 索引，并能验证成功状态、`(txDigest,eventSequence)` 去重及连续分页后重启；候选仍需事件数>0、至少3个有证据的真实清算人、top1事件份额<0.60。近零分母/小样本的 DEGENERATE 当前 NOT_TESTED；分母未知，不能转换为可交易性结论。

## 复现

- 源提交：`272d44c643d1d6ddf00eabc4217453a380cf4b52`；分支：`nevm/ni-echelon`。
- 请求命令：`python3 -B tools/onchain_research/ni_echelon_census.py --capture '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ni_echelon/20261011T112328Z'`；实际输出记录8请求（第1–5项见命令回显；其余为后续带速schema/事件探测），状态分别含 REST 200×2、GraphQL 200×3、docs 403×2。
- 离线测试命令：`python3 -B tools/onchain_research/ni_echelon_census.py --selftest`。
- 实际测试输出：`test_pages_complete_chain: PASS`; `test_pages_duplicate_cannot_pass_complete: PASS`; `test_pages_missing_cannot_pass_complete: PASS`; `test_actor_identity_evidence: PASS`; `test_principal_distinct_from_reward: PASS`; `test_threshold_flips_at_0_60: PASS`。
- 实际任务提交：`785d73722dcfca6ce2bcf51091aed0982c012990`（研究交付）；随后本执行器误改了旧 `REPORT-T081.md`，需恢复该非任务文件后以新的独立任务报告收尾。未推送。
