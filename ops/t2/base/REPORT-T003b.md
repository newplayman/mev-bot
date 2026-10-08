[BLOCKED] T-003b 全历史覆盖不足，继续有界采集
结论：当前新采样仅覆盖首个pair的1,000块空窗口；对91-pair总体仍证据不足。
证据：Tenderly成功返回0条；PublicNode 91-address查询403；Blockscout v2/getLogs两次TLS EOF，IDs见统一ledger。
下一步：按已取得的known-swap事件级证据补充交易画像；继续有界采集扩大覆盖，保留来源分别计数。
待批：只有需The Graph API key交叉核对时才由用户申请免费key；主来源扫描不依赖它。

## 冻结窗口与实际请求

Base cutoff 为 block `52344937`，hash `0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa`。高度由 `base_public` 的 `eth_blockNumber` request `ea42c8e8195442a79925fa59119bfe82` 取得；hash 由 `alchemy_base` 兜底 `eth_getBlockByNumber` request `aa57d88b1ac84972b31169fe8aa2bfbb` 取得，ledger 明记 `reason=all_public_failed`。Tenderly head `52345018` request `8a58a944938e4d278e7200283f84ba71`，高于 cutoff。

正式请求均由合并后的 T005 `RpcPool.from_env` 发出，实际 request/attempt 事件唯一台账为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`。本轮证据如下：

| 请求 | 地址/范围 | 结果 |
|---|---|---|
| `0fddad985675427a9405b13eaa21d297` | pair `0xeba6aa26ea2c51874a467cc310181617b3a4a266`，v2 地址页首游标 | `URLError_SSLEOFError`；attempt `b45ab75de73a4b38a44dde41702d9cf3` |
| `67aefe5d311e434b98ad93d240bed457` | 同 pair，`module=logs&action=getLogs`，`52343938–52344937` | `URLError_SSLEOFError`；attempt `0bd6b4d5e6874272943cd7a8ff2a5185` |
| `f0a5390fd63d4be886b7668a0174743d` | PublicNode，91个pair地址 OR-filter，`52343938–52344937` | HTTP 403；attempt `6316e6d9cfbc4daeb0f57c9fdc9c8421` |
| `61331138ba2c4d8db16610616926040f` | Tenderly，单 pair `0xeba6…a266`，`52343938–52344937` | 成功，0条；attempt `e322ae48ff404a619414519141ca4492` |

单 pair × 1,000 blocks 的成功空结果已落盘：`/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/cutoff-52344937/coverage.json`、`raw_pages.jsonl`。另有新增失败请求记录 `additional_attempts.jsonl`。该局部窗口已完整回答“此pair在这1,000块内没有匹配事件”，不能推广到其他pair或历史总体。目录当前仅约 7 KB，远低于 5 GB任务上限。

## 已知历史成交与竞争者画像（有限窗口事件级佐证）

T-003c 对 pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` 的 1,000-block 窗口 `[51666424,51667423]` 保存了1条日志；其中十块子窗 `[51666919,51666928]` 包含 block `51666924` 的已知swap。T-003c 的 Tenderly 原始页位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/raw-pages/pair_swap_1000/base_tenderly.json`，窗口审计位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/comparison/live_source_audit.json`。Blockscout TLS EOF、PublicNode 403；该窗口没有第二个成功来源。

旧 T-003 Alchemy 样本 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003/base_pair_swap_sample.json` 中只有 `raw_log`，缺原始响应 envelope、分页/cutoff 元数据和 request ID。T003c 按规范化 `(blockHash, transactionHash, logIndex, address, topics, data)` 字段核对后，两份已取得的 scope 样本各有1条且事件字段相等（canonical event hash `33b98b12…59869b58`）。这只是事件级相等佐证，不是两个完整来源窗口对账完成；其余窗口仍分别列示，不合并计数。

已知交易 `0x401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a` 的首轮样本记录 `tx.from=0xe9ae255753d563ff9090fa3ad4a71be09f807b57`、被调用合约 `0x7452b6d152d768e9850fb2799fcf388d23b6ee42`，同一交易包含5个当前factory pair swap事件。L2费用 0.017510844 native、L1 fee 0.00000000450841093 native，operator fee未知，因此总gas成本/net PnL仍null；同块DEX/USD价格缺失，记录为unpriced。原始文件：`/Volumes/My Passport/Local-Migrations/base-research-data/T-003/base_pair_swap_sample.json` 与 `base_pair_swap_fee_breakdown.json`。

竞争者画像的可核 scope 目前仅为这1笔交易：成功清算交易分母 `n=1`；其中多pair批量交易 `1/1`（5个pair事件），按观察到的交易计数，executor `tx.from` 与 called contract 的样本 top-1/top-3/top-5 份额均为 `100%`（各自只有1个观察实体），不能外推总体。交易级费用字段仅见 L2 execution 17,510,844,000,000 wei 与 L1 fee 4,508,410,930 wei；operator fee 缺失，未知费用保持 null，不把整笔gas重复摊给5个pair。当前 priced 分母 `n=0`，净利 median/P90 无法计算，unpriced 事件计数为1笔；盈利到成交间隔也未知，距上次auction的3,156,190秒不等于可盈利持续时间。T-003b 新增近 cutoff pair 窗口为0条，不改变上述已知成交样本分母。

## Factory历史与覆盖边界

当前官方Base部署页列factory `0x8557a9a33b573dc4403708c5a8746a52648374ea`；当前factory已有91-pair清单，code首次区块首轮记录为 `14506825`。官方部署材料没有排除旧版 Tpda factory；Blockscout创建记录请求尚未成功，故旧factory仍unknown。全factory PairCreated 与91个pair的部署到cutoff连续扫描未完成。T003c known-swap 对账尝试的 Blockscout request `1b34…` TLS EOF、PublicNode requests `d806…`/`a5a…` 403；成功的 Tenderly 请求 `ab1d…` 保存上述原始页，不能代表全窗口的多源完成对账。

公共 `eth_getLogs` 在有界窗口有成功样本：T-003b Tenderly 的单pair近cutoff 1,000块请求返回0条；T003c Tenderly 在另一个pair的1,000块 known-swap 窗口返回1条。T003b Blockscout 两次 TLS EOF、PublicNode 91-address 请求403；T003c 对目标窗口 Blockscout TLS EOF、PublicNode 403。仅从factory首码区块到cutoff约37.8m blocks；按1000块步长，仅factory日志过滤就约37,837个窗口请求，尚未计入pair swap filters、分页、重试和来源对账；这是规模估算，不是永久任务上限。后续依据实测事件密度和统一ledger调用速度续采；3,000次为初始pilot checkpoint，不作为不可继续的硬上限。

## 六问当前回答

1. 为什么有利润：总体证据不足。已有交易证明有人执行了多pair批量清算；未证明扣完整gas、兑换和USD定价后盈利。
2. 何时能看到：链上日志只有成交后的证据；无mempool/订单流/可盈利连续状态证据。
3. 哪个位置还能成交：同一tx的5个pair表明存在批处理执行，但样本过少且无交易前可见性证据。
4. 需要多少资金：首轮该样本使用receiver/callback路径；不能外推所有pair都可零本金闭合。
5. 失败损失：失败交易与完整交易成本样本不足，unknown。
6. 为什么比现有执行者更适合：暂无因果/延迟位置优势证据；当前仅观察到至少一笔多pair调用。

The Graph仅可作辅助计数；如确需API key，用户自行申请免费key。本轮没有注册账号或付费服务。下一交付需补：T003c同窗跨源结果、更多可核真实清算、交易meta、明确的sample分母与逐source覆盖；任何不同源日志均保持分列争议，禁止取并集冒充全量。
