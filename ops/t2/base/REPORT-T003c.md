[BLOCKED] T-003c mock 与官方来源准备完成；真实双来源对账等待 T-005

本轮按 R-004 的顺序要求，只完成离线结构与官方资料核查，未向 Blockscout、公共 RPC 或 subgraph 发任何 API/RPC 请求。根代理尚未确认 T-005 通过，且 RpcPool 的 REST 接口签名未交付，所以不能生成真实来源 raw response、cutoff、比较结果或 request IDs。

已交付 `tools/t003c_source_audit.py`、`tests/test_t003c_source_audit.py`、`docs/base/T003C_SOURCE_AUDIT_CN.md`。工具校验相同闭区间、分页完成标记、相同冻结 cutoff/address/topic、index head 覆盖 cutoff、页数及 ledger request IDs；canonical fields 为 transactionHash/logIndex/blockHash/address/topics/data；输出双方独立条数与 SHA-256，不构造 union。缺少 blockHash 会 fail closed，需来源补证或将窗口判为不可判定。无记录只有在完整性成立时才允许被视作 0 条。网络访问能力通过注入的 `AuditClient` 接口预留，后续适配器必须使用 T-005 RpcPool。

官方资料调查结论：PoolTogether 官方 Base 部署页列出当前 factory `0x8557a9a33b573dc4403708c5a8746a52648374ea` 和 router `0xa9c937a0d1d22ad79099aea10efa62a270dfc22c`。Deprecated 表列旧 PrizeVaultFactory、ClaimerFactory/Claimer、VaultBoosterFactory，没有列旧 LiquidationPairFactory；因此当前只能说官方清单未证实旧版 LiquidationPairFactory，不能据此证明历史上不存在。官方 factory reference 的 PairCreated 使用 uint64/uint192/uint256；官方 subgraph `subgraph.base.yaml` 对当前 factory 的 startBlock 是 14506826，但事件声明为 uint256/uint192/uint256，和 ABI/首轮链上 uint64 topic 冲突。subgraph 只能作为 schema 不同的交叉核对候选，不可独立作为链上事件证据。链接及摘录元数据保存在外置 `base-research-data/T-003c/raw-pages/official_source_extracts.json`。

首选后续真实窗口：pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` 的 `[51666919,51666928]`；第二窗口为 current factory `PairCreated` 在 block 18474762 附近。每个来源保存分页响应、服务端 cutoff/head、request IDs，再比较 canonical log hashes。mock fixture 及摘要位于外置 `base-research-data/T-003c/mock/`，fixture 明确标为 synthetic；结果为 1 vs 1、SHA-256 两端相同 `ea8b31cae92f8a99b6aaa3ac27d151a4867e4c056456b7ae3d812c5b7a5f2117`，这不是链上实测。

验证命令及输出：

```text
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_t003c_source_audit.py' -v
Ran 7 tests in 0.001s
OK
```

7 个 mock 测试覆盖字段大小写与 logIndex 规范化、address/data 不一致逐条报告、空响应完整性与 request ID 门槛、cutoff/topic/index head/分页/重复日志防护及缺失 blockHash 的 fail-closed。当前 0 次真实请求，故没有真实调用台账行。待根代理提供 T-005 通过通知及 RpcPool REST/RPC 调用签名后，继续完成两窗口真实抽样；如 subgraph 需要 The Graph key，再另报 `[NEED-APPROVAL]`，不会自行注册或调用需 key 的 endpoint。
