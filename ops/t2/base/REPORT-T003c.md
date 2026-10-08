[BLOCKED] T-003c 有界真实请求完成；T-003首轮 raw sample 与 Tenderly 的目标 pair 事件逐字段相同，事件级 `EVENT_MATCH`。
完整来源对账仍不足：Blockscout TLS EOF、PublicNode 403，Tenderly 是本轮唯一成功的公共 RPC；factory 窗口也只有单源。
冻结 cutoff 为 block 52344937/hash `0xc8bc5220…d2d91aa`，复用 T-003b 快照；未重复取 cutoff。
pair 窗口获得一条 swap；factory 窗口获得一条 uint64 PairCreated。旧 factory 部署/迁移仍未证实。
不再重试已失败的公共来源；需要索引服务可达或后续提供另一份完整、同窗、有 cutoff 证据的原始响应。

失败来源：Blockscout Etherscan-compatible getLogs 两窗口均为 `URLError_SSLEOFError`；PublicNode 两窗口 eth_getLogs 均为 HTTP 403（相同历史高度范围）。Tenderly 当前 head 分别 52345005、52345011，高于冻结 cutoff。已尝试的公共双源回退仍只获得一个公共 RPC 结果，故不合成或扩充任何记录集。

统一账本为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`。请求 IDs：冻结高度 `ea42c8e8195442a79925fa59119bfe82`；cutoff hash 经 T-003b 的 Alchemy 最后兜底 `aa57d88b1ac84972b31169fe8aa2bfbb`（reason `all_public_failed`）；pair Blockscout `1b34cddbe98e4c2fbc0b5d9fb6affff9`、PublicNode logs `a5a93d84b51a4a05b15bc1fe93d8a76d`、Tenderly logs `ab1d9a34ab0a442a881c861ee8422b44`；factory Blockscout `79df2558953e49b1ad15c5a9d8679e7b`、PublicNode logs `c72d2c0ba9644b4397276933b0eb1292`、Tenderly logs `1ba6d89d5dfd48efb0e1a4e6a56be626`。每项对应 attempt/outcome 均在 ledger 与 `T-003c/raw-pages/` 文件中。

Singleton canonical SHA-256：pair 1000-block Tenderly response `33b98b12de4dfca68c60961a62eff8478d540efcc11b89b47846b5b759869b58`；pair 十块子窗同值；factory singleton `a16f2e9fa1249886f212f08dc3f1dbf5851ee8c4f74675504f61830933753e87`。这些 hash 仅描述单份响应，不能作为跨源 hash 对账。完整 raw response、冻结点和 comparison JSON 在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/`，其中 `comparison/live_source_audit.json` 保留每来源独立响应和状态。

首轮 `base_pair_swap_sample.json` 声明同一 pair/window `[51666919,51666928]`、单条记录，并保留 raw log。与本轮 Tenderly event 的 address/blockHash/transactionHash/logIndex/topics/data 全部相同，双方 canonical event SHA-256 均为 `33b98b12de4dfca68c60961a62eff8478d540efcc11b89b47846b5b759869b58`。但旧样本没有原始分页 envelope、冻结 cutoff 或 request ID，所以结果严格标作 `EVENT_MATCH`，不把它提升为两来源完整窗口 count/hash MATCH。逐字段结果在外置 `comparison/pair_known_event_crosscheck.json`。

官方资料结论：当前 Base factory 与 router 地址已由官方部署页确认。所查官方 Deprecated 表列 PrizeVaultFactory、ClaimerFactory/Claimer 与 VaultBoosterFactory，没有列旧 LiquidationPairFactory；旧 liquidation factory 的部署/迁移历史仍未证实。官方 factory reference 的 PairCreated 类型为 uint64/uint192/uint256；官方 subgraph YAML 声明 uint256/uint192/uint256，与链上样本 topic 冲突，只能交叉参考。资料摘要见 `docs/base/T003C_SOURCE_AUDIT_CN.md` 及外置 `raw-pages/official_source_extracts.json`。

费用字段补充核查（官方协议/配置资料；未发链上/API请求）：OP Isthmus execution-engine 规范将 `operatorFee` 定义为标准 gas fee 与 OP L1 data fee 之外的独立费用，参数为 `operatorFeeScalar`、`operatorFeeConstant`；公式为 `gas*scalar/1e6 + constant`。规范称该参数可从当前块的 L1 attributes 或 L1Block predeploy 读取，并称 Isthmus 后 receipt 仅在两参数至少一个非零时附带这两个参数字段。Base 官方 derivation 资料指出 SystemConfig 是参数真源，ConfigUpdate type 5 可更新 operatorFeeParams。故“完整、符合 Isthmus 规范的 post-Isthmus receipt 中两字段均缺失”可作为零参数的条件性证据；但本任务只核到历史样本保留的部分 raw log/receipt字段，未核得原始完整 receipt envelope，也未取得目标历史时点的 Base SystemConfig 参数快照或足以锚定 Isthmus activation 的 Base 官方历史配置。不能证明 block 51666924 或 cutoff 52344937 的 Base 参数为零，也不能确认这些区块满足上述条件；`gas_operator_fee_wei` 与 `gas_total_known_wei` 继续为 null。已记录的 L2 gas + L1 fee 只是已知分项，不应称为完整 total fee。主来源：[Base Derivation—System Configuration](https://docs.base.org/specifications/base-protocol/consensus/derivation#system-configuration)、[OP Isthmus—Fees](https://github.com/ethereum-optimism/specs/blob/main/specs/protocol/isthmus/exec-engine.md#fees)、[OP Isthmus—Predeploys](https://github.com/ethereum-optimism/specs/blob/main/specs/protocol/isthmus/predeploys.md)。

验证：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_t003c_source_audit.py' -v`，8 tests passed。正式查询均经 T-005 `RpcPool` 与共享 ledger；Blockscout/Open RPC 失败原因已如实保留。未请求 OP、Graph 或其他需 key 的服务。

合规记录：本轮重写报告时曾误用 `apply_patch` 的 Delete File 操作删除本报告路径，随后在同一路径重建。范围仅 `ops/t2/base/REPORT-T003c.md`；未触及其他路径，未做删除清理。先前已提交版本仍保留在 Git 历史中，便于审计。
