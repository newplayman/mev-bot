# T-003b Base Blockscout 全历史清算普查

**状态：T-005 已验收，T-003b 有界数据阶段进行中。** 本文固定来源与覆盖口径；正式请求只经 T-005 `RpcPool`，request IDs 与调用量取自其统一 ledger。当前 cutoff 为 Base block `52344937`，hash `0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa`。

## 来源与已知边界

- PoolTogether 官方 Base 部署页当前列 factory `0x8557a9a33b573dc4403708c5a8746a52648374ea`，router `0xa9c937a0d1d22ad79099aea10efa62a270dfc22c`，并单列已弃用的其他组件；未列出旧版 Tpda pair factory。部署历史仍需用官方历史材料和 Blockscout 创建记录查证，当前 91 个 pair 不能代表全部历史版本。
- 本轮 pair 种子清单来自外置 T-003 的 `base_current_factory_pairs.jsonl`，应复核 91 行、factory 地址与重复 pair；当前 factory 的 `PairCreated` 日志将用于给 pair 定位创建块和发现迁移/旧 factory 线索。
- Blockscout 文档描述兼容端点 `GET /api?module=logs&action=getLogs`，支持 block 范围、地址、topic 过滤，单次最多返回 1,000 条。必须按范围切分并检查结果是否触顶；页面没有承诺 offset/page 的完整分页语义，禁止把 1,000 条结果当作完整页。
- Blockscout API v2 地址日志返回 `items` 与 `next_page_params`，游标示例包含 `block_number`、`index`、`items_count`。每一页的完整游标原样存储，遇重复游标、空页带游标、服务端错误或索引明显滞后即停止该地址并记录断点。
- 正式抓取固定 UA `Mozilla/5.0 base-research/0.1`，每个端点不超过 2 RPS，HTTP 429/403 退避；无需独立网络客户端、直连或本地调用计数。所有服务商、请求 ID、状态和调用数从 `RpcPool` ledger 引用。

来源文档：

- [Blockscout Logs module RPC endpoints](https://docs.blockscout.com/devs/apis/rpc/logs)
- [Blockscout API v2 OpenAPI：address logs 路由](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)
- [PoolTogether Base 部署表](https://dev.pooltogether.com/protocol/deployments/base/)
- [PoolTogether factory 参考](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)
- [Base subgraph 配置](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)（`startBlock` 是索引起点，不是部署证明；其 PairCreated ABI 声明与 T-001 链上样本存在 uint64/uint256 冲突）

## 分页完成证明

核心模块 `research/base/blockscout_census.py` 只处理由 pool adapter 返回的页，不自行联网或维护第二套计数。延迟执行的 v2 与 Etherscan 兼容 adapter 调用 T005 `get_blockscout_logs(..., return_meta=True)`；每个页面保存 provider alias、统一 ledger 的 request ID / attempt ID、输入/输出游标、条数、首尾事件键和页摘要。事件按规范化 `(txHash, integer(logIndex), blockHash)` 去重（hex/decimal index 等价）。同一键的 address/topics/data/block 内容冲突则记 dispute，不静默覆盖。raw 页保留 provider 原数据；cutoff 之后或 pair 创建块之前、以及非目标 topic 的日志排除统计。完成标志要求 cursor 自然耗尽、带 ledger request ID 的 Blockscout indexed-head 观测不低于冻结 cutoff、cutoff block hash 有对应高度/来源/request ID 证明，且窗口内每条日志具有 block number；没有上述证据就只能列覆盖不足。页数上限、游标循环、错误、坏日志与空页带游标均是未完成状态。

扫描冻结一个 cutoff block。报告须保存 cutoff block number/hash、pair 创建块、扫描 spec/hash、每个来源的 raw page 与 cursor、断点以及 Blockscout 的索引头证据。任何超过 cutoff 的页面结果保留在 raw 页并排除统计。兼容端点按 address+topic+block range 窗口读取，v2 按地址逆序游标翻页；二者须提交相同过滤器 fingerprint，并逐条比较规范化事件键及 address/topics/data/block payload。不同就列 dispute 并保留双方结果，不能取并集宣称完整。Blockscout API v2 若缺 blockHash，不能由本地合成；该来源须经统一客户端以交易 receipt 原始日志补全并带来源关联，或把对账判为证据不足。

在事件抓取前先用同一 pool 核验 Blockscout chain/head、pair list 与 factory `PairCreated` 原始日志；对当前 factory 与官方历史部署地址及浏览器创建记录做审查。索引服务的头块滞后和最后已索引块必须进入 coverage manifest。Graph 免费档只可交叉核计数；若需要 The Graph API key，报告 `[NEED-APPROVAL]`，由用户自行申请，不注册、不付费。

执行入口先用 `python3 research/base/blockscout_census.py --preflight` 校验外置 91-pair inventory、T-003b 输出盘用量与 5 GB 任务上限，不产生网络流量。预估请求量在 T-005 对 Blockscout span/page 实测前保持 unknown；初始 API 预算为 3,000 次，可带 checkpoint 续跑，不能因首轮预算提前宣告不可行。完成 proof 由 `write_scan_proof` 写入 `base-research-data/T-003b/` 的 raw page JSONL 和 coverage manifest；不覆盖同名既有 run，并在每次写入前核算 5 GB 上限。

## 解码与分析输出要求

主事件为 pair `SwappedExactAmountOut(address,address,uint256,uint256,uint256,bytes)`，topic0 `0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555`。每笔按 raw log 解码 pair、block/time、transaction、input/output 数量；通过同一 pool 补交易 `from` / `to`、receipt 和 block，并读 token decimals。只有可核来源填值，其他字段写 null/unknown。

输出按 `tx.from` 和 transaction `to`（被调用合约）聚类，统计单笔触及多个 pair 的交易数量与占比，以及 top 1/3/5 执行者份额；未全量则给明确样本分母、页覆盖与窗口。净利 median/P90 只对同块 DEX 价格完整且成本可核的 priced 子集计算，同时计 unpriced 数。价格必须来自同块链上 Uniswap V3 `slot0` / Aerodrome 储备读取；缺价格不插值。L2、L1、operator fee 任一未知时总费用和 net PnL 均为 null，tx 级 gas 不在每个 pair 重复记。拍卖距上次 auction 可按 pair 状态历史核证；“从可盈利到成交”缺少可盈利状态连续证据时写 unknown。

## 六问的证据纪律

1. 利润来源：仅在完整可定价成交数据证明扣费后仍有正净利时回答；否则证据不足。
2. 可见时间：事件上链/Blockscout 索引延迟只能给观测边界，不能代表交易前可见时点。
3. 可成交位置：公开历史日志只能证明成交结果；无 mempool/订单流证据时不能声称当时可见或抢得位置。
4. 资金需求：按协议 callback 与逐笔路径证据；不能从一笔成交反推普遍零本金。
5. 失败损失：缺失败交易样本或回放时保持未知，不能只按成功案例推导。
6. 相对优势：以竞争者集中度、批量清算画像及可达性证据判断；没有因果位置证据不声称胜过既有执行者。

## 当前交付检查点

- [x] 官方 API 与部署来源研究完成。
- [x] mock 分页/解码/竞争者画像核心已写，支持 pool request/attempt ID 留痕、cutoff/head 完成证明、重复 cursor 停止、来源 payload dispute、priced 子集分位数与 sample 分母。
- [x] `--preflight` CLI 验证外置 91-pair 输入和 5 GB 预算；不会访问网络。
- [x] T-005 pool adapter 覆盖 `module=logs&action=getLogs` 与完整 v2 `next_page_params` 并验收；接口所有调用共用统一 ledger。
- [x] 冻结 cutoff 与 block hash；实测记录见外置 `base-research-data/T-003b/cutoff-52344937/`。
- [ ] 核实 factory/旧版本部署历史；Blockscout TLS 两种 API 形式均遇 EOF，仍保持 unknown。
- [ ] 91 pair 全历史扫描、二来源争议清单与六问结论；当前新数据只覆盖单 pair × 1,000 blocks。

审计来源（网页核对日期 2026-10-09）：Blockscout 官方文档的兼容 getLogs 页面标注最多 1,000 条；其官方 OpenAPI 给地址日志响应的 `next_page_params` 示例；PoolTogether 当前部署页明确列当前 factory，并记录已弃用组件。旧 factory 是否存在尚未由这些当前部署材料排除。
