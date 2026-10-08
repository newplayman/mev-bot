[DONE] T-003 首轮按 R-004 现状关闭；历史统计证据不足，转 T-003b

一级 R-004（2026-10-08T16:40Z，commit 360ff838）覆盖下述二级历史裁决：用量重叠如实披露足够，**不再返工旧台账，不计 luna 失败，不升级模型**。225–242 区间与首轮样本保留；T-005 统一公共池/记账完成后由 T-003b 用免费地址级来源续作。此处 DONE 指首轮按裁决关闭，不表示历史普查完成。

二级最终裁决：首次交付 `c0c758c4` 的台账仍记零调用；修订 `26e3a615` 声称累计 225 次，进一步核对却无法证明早期 RpcPool/probe 17 次是否已归集，最终 `5f201700` 只能登记 225–242 次区间。两次未满足可核验累计计数要求，按协议升级一级裁决；不再重派、不升级模型。代码与真实样本已合并作为首轮证据，不等于任务完整完成。日志与证据路径见 `ACCEPTANCE_LOG_CN.md`、`T003_RPC_USAGE.json` 及外置 `T-003/rpc_usage_state.json`、`t003_rpc_client_ledger.json`、range/span/inventory probe ledgers。

T-003 已完成安全只读首轮抽样，但没有完成从部署至截止区块的连续历史普查。不能据当前 factory 的 91 个 pair 或单笔 swap 推出总体盈利能力、执行者集中度或长期无成交 pair。

交付文件：`docs/base/T003_POOLTOGETHER_CENSUS_CN.md`、`schemas/t003_census_record.schema.json`、`tools/t003_pooltogether_census.py`、`tools/t003_pair_inventory.py`、`tools/t003_factory_deploy_block.py`、`tools/t003_validate_factory_log.py`、`tools/t003_live_sample.py`、`tools/t003_receipt_fee_check.py`、`tools/test_t003_pooltogether_census.py`。覆盖证据：外置 `coverage_manifest.json`；RPC 调用/字节账本：仓库 `ops/t2/base/T003_RPC_USAGE.json` 及外置原始记录 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003/`。

实证结果：Base 当前 Tpda factory `0x8557a9a33b573dc4403708c5a8746a52648374ea` 的首个有代码块为 14506825；截至 inventory head 52343327 当前 factory 有 91 个 pair。receipt 核验 PairCreated 是 `uint64` topic 版本。对 pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` 在 `[51666919,51666928]` 定位到一笔真实 swap，tx `0x401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a`。该交易含 5 个 pair swap 事件，gas 只能记在交易级。receipt 的 L2 execution fee=17,510,844,000,000 wei，L1 fee=4,508,410,930 wei，缺 operatorFee，故完整 gas total 未知；同块 DEX USD 定价缺失，gross/net USD profit 均为 null。

范围/能力：durable `rpc_usage_state.json` 计数为 225 次；另有 T-002 RpcPool 独立账本 `t003_rpc_client_ledger.json` 记 9 次，且三个独立 probe ledger 合记 8 次。没有 seed provenance 或 request-id 可证明它们是否已纳入 225，因此唯一请求总数未知（已登记计数的保守界为 225–242，不能把 225 称作精确去重总数）。详细方法分项只代表 durable counter；外置数据当前约 34 KiB（详见 `T003_RPC_USAGE.json`），远低于 5 GiB。部署块至 cutoff 共 37,836,503 blocks；按实测十块一请求，单 filter 约需 3,783,651 次调用，0.5 RPS 约 87.58 天，官方 60 CU/request 假设约 227,019,060 CU。连续历史扫描未开始；sampled windows 不能换算为覆盖率。30 天 Base 单 filter 可粗估 129,600 次请求、7.776M CU、72 小时，若额度可用则理论可行，待下一阶段确认账户余量和部署版本范围。OP 未采集：配置 OP 的环境 alias 返回 Base chainId 8453，公共端点也不可用；不会伪称 OP 证据。

命令证据（本轮实际运行）：

```text
TMPDIR='/Volumes/My Passport/Local-Migrations/base-research-data/T-003/tmp' PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tools python3 -m unittest tools/test_t003_pooltogether_census.py -v
Ran 11 tests in 0.004s
OK
```

11 个 mock 测试覆盖 crash 后追加去重、checkpoint 参数不匹配拒绝、只读方法 allowlist、非 list logs fail-closed、manifest 来源/topic 门槛、swap 解码、tx/receipt/block enrichment 且 USD 保持未知、fee 缺字段时总额保持 null、executor 未定价统计排除以及跨实例持久调用预算。

数据缺口：历史 factory 版本与迁移未完备核验；没有全范围 PairCreated/swap/DEX 日志，无法给出逐笔总体集、执行者 top-1/3/5、净利中位数/P90、盈利到成交间隔、长期无成交 pair。pair `lastAuctionAt` 到样本成交的间隔仅代表距上次 auction 的 elapsed time，并不表示盈利持续时长。下一阶段需核验历史部署与 chainId=10 的 OP RPC，再以足够范围/配额分段扫描并恢复 checkpoint 后计算统计。

安全边界：只读 RPC；未签名、部署、广播或使用钱包资金；未连接 RH/feed/U26D，未读写 `mev-bot-artifacts/ops/t2`。
