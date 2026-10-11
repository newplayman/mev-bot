# NI_THALA 交付

- 本轮：30 天函数筛选返回 HTTP 408；1 天筛选先返回 HTTP 429（匿名 IP 5 分钟算力限额），退避 323 秒后单次重试返回 HTTP 408（上游 10 秒超时）。未取得真实清算交易；不据此声称所有免费源均不存在。
- 官方 ThalaLabs `thala-sdk` 树含 swap math/router 包，无 CDP 清算事件索引实现；`manager-interface` 与 `redemption` 树也未出现清算索引器。Aptos 官方文档确认 REST 可按已知事件句柄读事件；该路由仍需完整 position 资源目录。
- 当前 `ThalaProtocol` 包 upgrade_number=19，source_digest=`AB8DD2DA0A62D19784F3717F5227D983F08AB14ABF58BCF23CA4AE02DE1462DD`。旧 `modules?limit=5` 只有 5 个模块；本轮 `modules?limit=100` 实测返回 22 个 ABI 模块，含 `vault_scripts::open_vault`、`vault_scripts::liquidate`。历史部署世代区间 UNKNOWN。
- 当前 ABI 的真实 raw 字段示例：`LiquidationEvent<T>.vault_address: address`、`vault_collateral: u64`、`vault_liability: u64`、`liquidator_bonus: u64`、`liquidation_fee: u64`、`collateral_penalty: u64`。`vault_address` 是仓位，不作为执行者。
- 结果窗口 `[2026-09-11T11:23:28.735056Z, 2026-10-11T11:23:28.735056Z)`：事件全集与成功交易数、actor、top1、principal/reward、gross reward median均 UNKNOWN/null，不是 0；RESULT 记录覆盖不足和阈值。
- 脚本按 `success=true`、`tx_digest + event_sequence` 去重；借款人不推定为清算执行者。top1 门槛 0.60、执行者门槛 3；actor-event 样本 n<3 标记 DEGENERATE 并排除总判。句子由数据与门槛变量生成。
- 七项离线小样本测试通过，仅验证逻辑，不代替链上样本：duplicate 去重、缺覆盖、DEGENERATE、小样本 actor、principal/reward 分开、liquidator 门槛翻转、top1 翻转。
- 新 raw 和完整请求 ledger：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ni_thala/20261011T112328Z/high_t108/`；每条含 UTC、URL/query、HTTP status/error、bytes、SHA256。旧 source/cache 只读。
- 命令：`python3 -B tools/onchain_research/ni_thala_census.py --selftest --build`；输出与测试名在 `TEST_RESULT.json`。新一轮结果为 partial/UNKNOWN，未达 30 天候选条件。
- 结论为负是可接受、甚至预期的结果，不要粉饰。
