# NI_THALA 交付

- 决策：DATA_BLOCKED。没有可用免费事件索引能枚举全部 Thala position 的历史 `liquidation_events` 句柄；不以交易分页替代完整协议事件源。
- 窗口：`[2026-09-11T11:23:28.735056Z, 2026-10-11T11:23:28.735056Z)`。完整窗口、事件数、成功交易数、清算人、top1、principal/reward向量、gross reward median均为 UNKNOWN/null，不是 0。
- 链上主网账户：`0x6f986d146e4a90b828d8c12c14b6f4e003fdff11a8eecceceb63744363eaac01`。当前 `ThalaProtocol` 包 upgrade_number=19，source_digest=`AB8DD2DA0A62D19784F3717F5227D983F08AB14ABF58BCF23CA4AE02DE1462DD`。历史升级世代生效区间 UNKNOWN。
- ABI：`vault::liquidate` 为 public non-entry；`Vault<T>.events.liquidation_events` 属于逐位置资源。`LiquidationEvent<T>` 字段原样保存在 RESULT。`vault_address` 是债务仓位，不作为清算人。`vault_collateral`/`vault_liability` 与 `liquidator_bonus`/`liquidation_fee`/`collateral_penalty` 分开保存。
- 五个真实 REST/GraphQL响应均 HTTP 200、每响应 <8 MiB；逐项请求、字段、字节、SHA256 在外置 raw `requestsledger.jsonl` 与 RESULT。响应载荷及账本合计 150,067 bytes；外置 `raw_manifest.json` 1,055 bytes，SHA256 `6da70d7f3b94095af5fe53b411c6b55abf91001783f6f2b1cdf17d462efd6527`；指定目录剩余 624 GiB，范围限制均满足。
- 六项离线测试通过：duplicate 去重、缺覆盖不得判完整负样本、借款人不等于清算人、本金与奖励独立、liquidator 门槛翻转、top1 门槛翻转。只使用合成小样本验证逻辑，不伪装成原始观察值。
- 命令：`python3 -B tools/onchain_research/ni_thala_census.py --selftest --build`。实际输出见 `TEST_RESULT.json`。
- 原始缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ni_thala/20261011T112328Z`。
