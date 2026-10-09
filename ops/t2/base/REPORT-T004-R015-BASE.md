[BLOCKED] T-004-R015-BASE：30 日历史仍未覆盖；近端前向窗口新增 1 条事件，向更早扩展的 3 个窗口均遇 403。
精确 30 日窗口为 51059867–52355867；此前历史段触发三次连续 PublicNode 403 后停止，未重试该旧区间。
成功覆盖并集仍为 52345896–52356189（连续 10,294 块，并非 30 天），累计 4 条唯一日志、2 笔交易、4 个 borrower、2 个 market。
前向冻结头扩展在 1 次 412 块查询中成功新增 1 条；后向探测首三个不重叠 5,000 块段均 403 后停止。
部分样本不能代表完整 30 日分布或净利润；T-004 主分析线已收到新增交易，未动用 Alchemy 或 Blockscout PRO。

## 地址与过滤条件

本次目标为 Morpho Blue Base 合约 `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb`，事件为官方 `Liquidate` topic0 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`。Morpho 官方部署地址见 [Morpho Blue contract addresses](https://docs.morpho.org/developers/contracts/addresses/)。请求均经本线 `RpcPool` 和共享 ledger；没有签名、交易、付费接口或密钥使用。

## 执行结果

30 日冻结窗口由公共 Base header 时间二分确定：起点块 51059867 的时间为 `2026-09-08T23:11:21Z`，前一块时间为 `2026-09-08T23:11:19Z`；冻结末端块 52355867 时间为 `2026-10-08T23:11:21Z`。边界请求 ID：起点 `037dd7e7d5d14829b3625dcd42300813`、前一块 `b39559b903204b30abfebb2feb103adb`、末端 `988f222a1f6644158c31fa1b47a1fff7`。

在历史起点按 5,000 块分段，PublicNode 三段均为 HTTP 403：

| 区间 | 结果 | Request ID |
|---|---|---|
| 51059867–51064866 | HTTP 403 | `795bf350ebd246d188eadf7a0d533e4a` |
| 51064867–51069866 | HTTP 403 | `a88d0e7475e94b118b830c19b97755cb` |
| 51069867–51074866 | HTTP 403 | `3ab263b2a6624e0abcf0098618c6b13c` |

相同首段通过另一个公共端点 `base_public` 只试一次，返回 HTTP 429，Request ID `1fee201f82db4680b03558bacd2da176`。扫描 checkpoint 显示 `planned_segments=260`、`completed_segments=3`、`stop_reason=three_consecutive_pool_failures`、失败段原始日志字节 `0`。公共端点近头能力探测的 500、1,000、2,000、5,000 块查询各成功并返回空数组（分别为 0 条），Request ID 依次为 `0348954fca6b43239c3fda7e6f37b493`、`47ed80591fcc423e872bb659d0080ee8`、`e07f262caa9b4b41975dcf60650fdfd9`、`2b0ddb64df6846139abeeb3fc6034e9e`。其中 2,000 与 5,000 块使用仅本次 probe 的本地跨度放宽；这只能说明近头单次响应成功，不能证明历史区间能力或归档能力。

扫描脚本 checkpoint 的实际输出摘要为 `planned=260, completed=3, completed_through_block=51074866, next_block=51074867, stop_reason=three_consecutive_pool_failures, eth_getlogs_call_invocations=3, raw_bytes=0`。这里的 `completed_through_block` / `next_block` 仅表示扫描器按顺序尝试推进到的位置；该三段全失败且没有 raw，**不属于成功覆盖区间**。失败 request IDs 和 HTTP 分类由同一 canonical ledger 记录；header、健康检查及并行任务也会产生事件，故不把本报告的 logs 请求量冒充共享 ledger 总量。

## 可复核的既有覆盖

外置合并摘要 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015/meta/coverage_union.json` 合并了既有成功 seed 窗口 52345896–52346895、41 次历史轮询覆盖 52346526–52353758、以及 4 个近头跨度探测的覆盖。连续并集为 52345896–52355777，共 9,882 块，占本次 30 日目标 1,296,001 块的约 0.76%；这不是全窗口扫描。观察窗口从 `2026-10-08T18:12:27.880618Z` 延伸到最后一次成功 logs probe `2026-10-08T23:08:30.562947Z`。

既有 1,000 块 seed raw `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/raw/recent_1000_logs.json` 含 3 条唯一日志，均在块 52346290、交易 `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1`，同一 market ID `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`，涉及 3 个 borrower。41 次历史轮询均返回 0 条新日志；并集区间为 52346526–52353758。事件解码、偿还/抵押金额与净利分析由 T-004 主分析线继续处理，本覆盖探测不代替该分析。

外置证据目录：

- `.../T-004/BASE-r015/meta/window_boundaries.json`：30 日时间边界及 header request IDs。
- `.../T-004/BASE-r015/meta/span_probe.json`：近头跨度探测 raw 路径、span、结果数与 request/attempt IDs。
- `.../T-004/BASE-r015/meta/segments.jsonl` 与 `checkpoint/base_30d_scan.json`：失败历史段及停止 checkpoint。
- `.../T-004/BASE-r015/meta/coverage_union.json`：已有成功覆盖并集与事件去重统计。

## 近端扩展增量（2026-10-08 23:22Z）

从已覆盖并集末端 52355777 的后一块开始，没有重复任何旧段。`base_publicnode` 健康检查通过并冻结 head 52356189（chain ID 已由 RpcPool 校验）；截至冻结 head 只有 412 块可查，因此本轮仅发 1 次 logs 请求，而不是为了达到 12 段去查未来块。区间 52355778–52356189 返回 1 条日志；raw 先写入 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015/raw/extension/liquidate_52355778_52356189.json`，大小 961 字节，SHA-256 `6d0d4f265ed0cbd40019b50ca521c6ebc707b812ee766225f5bc963804ab8d49`。request/attempt IDs 为 `3828a3a9b5cc475e9490735afbd96ee4` / `fc8a9e784fc34d149e4aa814b41a7784`。canonical ledger 在 23:22Z 记有 3 个 begin：chain ID、head、logs 各一次；无 Alchemy。

新增事件索引（按 `(blockHash, transactionHash, logIndex)` 去重）为：交易 `0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe`，块 52356126，UTC `2026-10-08T23:19:59Z`，txIndex 19、logIndex 129；market ID `0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6`；caller/liquidator `0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182`；borrower `0x17f5c446dc942bfa92209147bec80b644bf1f132`。事件 ABI 五个 uint256 依序解为 repaidAssets=1490001321513096、repaidShares=1490000000000000000000、seizedAssets=1903890577488954、badDebtAssets=0、badDebtShares=0；以上均为 raw units，未据此推定币值或净利。该交易已另行通知 T-004 主分析线。

新增外置数据：`.../T-004/BASE-r015/meta/forward_extension_run.json`（完整窗口、请求元信息与停止原因）、`.../T-004/BASE-r015/meta/coverage_union_forward_extension.json`（更新后连续范围和去重数）、`.../T-004/BASE-r015/meta/event_index_seed_plus_forward.json`（seed 与新增事件的四条去重索引）。本轮停止原因为 `frozen_head_reached_after_one_partial_5000-block segment`；最大 12 段、30 begin、10 MiB 预算均未耗尽。

## 更早历史的有界扩展（2026-10-08 23:23Z）

按补充指令从既有最早成功区间的前一块开始，顺序查询三个不重叠的 5,000 块范围；未触碰此前返回 403/429 的 30 日窗口段，也未重复查询旧成功块。虽然没有显式重新调用 `health_check`，但新建的 `RpcPool` 在首个 `eth_getLogs` 内部自动执行首次 chainId 校验与 TTL 健康检查：canonical ledger 实际新增 6 个 begin（chainId 两次、head 一次、eth_getLogs 三次），chainId `0x2105` 校验通过。连同前向扩展的 3 个 begin，本扩展阶段累计 9/30。对 5,000 块过滤请求，当前实测池里仅 PublicNode 有满足跨度门槛的已验证路由；Tenderly 最大实测跨度为 1,000，其他公共端点没有该方法已验证的跨度，因此每个失败段只尝试一次 PublicNode，不调用 Alchemy。

| 区间 | Provider | 结果 | Request ID / Attempt ID |
|---|---|---|---|
| 52340896–52345895 | base_publicnode | HTTP 403 | `46337a8fd2db468d8161630462c3da66` / `4a4a49333afe47cb90c40790def468ca` |
| 52335896–52340895 | base_publicnode | HTTP 403 | `c93561ac92ef453fa1bc1f45cefb61c0` / `507f509691a4492b997d4b4717b73712` |
| 52330896–52335895 | base_publicnode | HTTP 403 | `8b2a361363774d919a222d23cb9555de` / `bb6cabffc44a46efb83f57dbadbfe4ae` |

达到连续三次请求失败停止条件，没有继续向更小区块查询。失败段没有 raw 响应，成功覆盖并集不变为 52345896–52356189；这次后向尝试不增加任何日志。checkpoint `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015/meta/backward_extension_run.json` 记录具体范围、错误类别和 ledger IDs；未使用 10 MiB raw 预算。该结果说明近头成功段之外的更早 5,000 块查询仍受端点限制，不能将近头跨度能力当作历史能力。

## 当前四条日志的离线集中度

仅对 canonical 去重索引 `.../T-004/BASE-r015/meta/event_index_seed_plus_forward.json` 的 4 条 Liquidate 日志做离线统计（3 条来自同一笔 seed 交易，1 条来自新增交易）。两笔交易对象均已落盘：seed 的 `tx.from` 来自 `.../T-004/R015/block_context/block_full_transactions.json`，新增交易的 `tx.from` 来自 `.../T-004/R015/new_liquidation/transaction.json`。事件 `caller` 和交易发送者分列，caller 不等同于收款人，也不能互相替代。

| 统计口径 | 样本数 | Top 1 | Top 3 | Top 5 |
|---|---:|---:|---:|---:|
| 按 Liquidate 事件 caller（每条日志计一次） | 4 events | 75% | 100% | 100% |
| 按 Liquidate 事件对应 tx.from（每条日志计一次） | 4 events | 75% | 100% | 100% |
| 独立交易按 caller（每笔交易计一次） | 2 txs | 50% | 100% | 100% |
| 独立交易按 tx.from（每笔交易计一次） | 2 txs | 50% | 100% | 100% |

按当前可见日志定义 batch 为单笔交易包含多条目标 Liquidate 事件：2 笔交易中 1 笔为 batch（50%），它包含 3/4 条事件（75%）。seed 的 3 条清算事件在同一交易、同一 caller `0xd12810b19b596347a3afac206d3ca65d08594b3f`；其 `tx.from` 是 `0xacb1aa42c2b87398005f130f110fb4a7d47294e0`。新增单事件交易 caller 为 `0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182`，`tx.from` 为 `0xac72c49f1e847decfe3715e5e11d062abb75bb7e`。样本仅覆盖 10,294 个连续区块，不能外推到近 30 日，更不能代表全市场集中度。

## 代码与验证

`research/base/scan_morpho_r015_base.py` 是经 `RpcPool` 执行、raw-first 写盘并按三次连续失败停止的有界扫描器；`research/base/public_rpc_capability_manifest.json` 记录近头跨度样本及历史端点失败。历史大扫未成功恢复，因此本次没有启用 Alchemy 替代扫描。

实际验证命令输出：

```text
checkpoint {'planned_segments': 260, 'completed_segments': 3, 'completed_through_block': 51074866, 'next_block': 51074867, 'stop_reason': 'three_consecutive_pool_failures', 'eth_getlogs_call_invocations': 3, 'raw_bytes': 0}
poll_rows 41
poll_ranges 52346526 52353758
git diff --check: passed
AST_OK research/base/scan_morpho_r015_base.py
```

## Canonical shared-RPC 窗口用量快照

只读冻结 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl` 中 `2026-10-08T23:06:00Z` 至 `2026-10-08T23:30:53Z`（含 cutoff）记录；该窗口包含多条并行研究线，**是全共享窗口，不是本 BASE 子任务独占统计**。按 `outcome=begin` 的唯一 request ID 计数，并关联同 request/attempt 的结果：共 384 begins、384 个唯一 request IDs、384 个唯一 attempt IDs；356 success、27 error、1 个在冻结点尚无终态。下表每项记作 `method:begin(ok/error/pending)`；每行的 begin、request ID 与 attempt ID 数相同。

| Provider | Begin | Success / error / pending | Method 计数 `begin(ok/error/pending)` |
|---|---:|---:|---|
| alchemy_base | 4 | 4 / 0 / 0 | `eth_blockNumber:1(1/0/0)`; `eth_chainId:2(2/0/0)`; `eth_getCode:1(1/0/0)` |
| alchemy_op | 4 | 4 / 0 / 0 | `eth_blockNumber:1(1/0/0)`; `eth_chainId:2(2/0/0)`; `eth_getLogs:1(1/0/0)` |
| base_developer_access | 37 | 28 / 9 / 0 | `eth_blockNumber:7(6/1/0)`; `eth_call:15(8/7/0)`; `eth_chainId:14(14/0/0)`; `eth_getBlockByNumber:1(0/1/0)` |
| base_public | 83 | 79 / 4 / 0 | `eth_blockNumber:12(12/0/0)`; `eth_call:16(13/3/0)`; `eth_chainId:22(22/0/0)`; `eth_getBlockByNumber:31(31/0/0)`; `eth_getLogs:1(0/1/0)`; `eth_getTransactionReceipt:1(1/0/0)` |
| base_publicnode | 40 | 33 / 7 / 0 | `eth_blockNumber:8(8/0/0)`; `eth_chainId:12(12/0/0)`; `eth_getBlockByNumber:3(2/1/0)`; `eth_getLogs:16(10/6/0)`; `eth_getTransactionByHash:1(1/0/0)` |
| base_tenderly | 89 | 84 / 5 / 0 | `eth_blockNumber:6(6/0/0)`; `eth_call:63(59/4/0)`; `eth_chainId:13(12/1/0)`; `eth_getBlockByNumber:7(7/0/0)` |
| blockscout_pro | 117 | 116 / 0 / 1 | `blockscout_pro_address_logs:117(116/0/1)` |
| op_public | 1 | 0 / 1 / 0 | `eth_chainId:1(0/1/0)` |
| op_publicnode | 9 | 8 / 1 / 0 | `eth_blockNumber:3(3/0/0)`; `eth_chainId:4(4/0/0)`; `eth_getBlockByNumber:1(1/0/0)`; `eth_getLogs:1(0/1/0)` |

Alchemy 在此共享窗口有 8 begins。ledger 中带明示 fallback reason 的 6 条为：`no_public_endpoint_configured` 4 次（Base/OP 的 chainId、blockNumber），`all_public_failed` 1 次（OP `eth_getLogs`），`public_historical_depth_unverified` 1 次（Base 历史 `eth_getCode`）。对应 request IDs 依次为 `358eb0f0973044009cd28ef4a982f3cc`、`800ac560d6714c558fdd70e79384504c`、`91ea4268a4f442478116669ca0e7c68a`、`ba07982895ef44c6b87699c6b3f9aaf0`、`6f0aee10a1c24fa197a73f109aec2ab7`、`3750db0696e04cbc959558c907bf9e36`。另有 Base 与 OP 各 1 次初始 `eth_chainId` begin 没有 reason 字段（`ee34e6931bb944bd820c6d2c04f7bd4a`、`9e3a48b138d44432a0a8ac22970c309a`），保留为“reason 未记录/初始化校验”，不推断成兜底。所有 Alchemy 请求结果均成功；这组数据包含其他任务请求，不能全部归因于本报告。

Blockscout PRO 最新已测余额来自冻结窗口内 `2026-10-08T23:30:52.209132Z` 成功事件，request ID `53fd494f228e4630919ed99eb4c0ac04`：`credits_remaining=76,580`、`credit_limit=100,000`。响应未直接返回 `credits_used`；按额度减余额推导为 23,420（23.42%），外部账户基线/其他客户端消耗未知。RpcPool 的 80% 守卫阈值为余额 `<=20,000`（等价额度使用量 `>=80,000`）；该冻结值尚未触发阈值。Blockscout 本身按 0.1 RPS 运行；PRO 窗口共有 117 个 begin，不能把 request 数直接换算为 credit 数。

## 最终资源冻结（OP 扫描到达 30 日下界后）

只读状态 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json` 显示 `stop_reason=30day_lower_boundary_reached`、`coverage_summary_utc=2026-10-09T00:05:13.748301Z`、`new_pro_pages=322`、`attempt_count=322`、`consecutive_failures=0`；故此处 canonical shared ledger 截止冻结在该实际完成时刻。该段共享统计从 `2026-10-08T23:06:00Z` 连续计到 `2026-10-09T00:05:13.748301Z`，跨 UTC 午夜不重置任务级计数。`begin` 共 598，唯一 request IDs 598、唯一 attempt IDs 598；截至冻结点 570 success、27 error、1 pending。窗口包含多条并行任务，不能当成本线独占消耗。

下表每项格式为 `method begin(ok/error/pending)`，begin/request ID/attempt ID 一一对应：

| Provider | Begins | Success / error / pending | 方法分布 |
|---|---:|---:|---|
| alchemy_base | 4 | 4 / 0 / 0 | `eth_blockNumber 1(1/0/0)`; `eth_chainId 2(2/0/0)`; `eth_getCode 1(1/0/0)` |
| alchemy_op | 4 | 4 / 0 / 0 | `eth_blockNumber 1(1/0/0)`; `eth_chainId 2(2/0/0)`; `eth_getLogs 1(1/0/0)` |
| base_developer_access | 37 | 28 / 9 / 0 | `eth_blockNumber 7(6/1/0)`; `eth_call 15(8/7/0)`; `eth_chainId 14(14/0/0)`; `eth_getBlockByNumber 1(0/1/0)` |
| base_public | 91 | 87 / 4 / 0 | `eth_blockNumber 14(14/0/0)`; `eth_call 19(16/3/0)`; `eth_chainId 24(24/0/0)`; `eth_getBlockByNumber 32(32/0/0)`; `eth_getLogs 1(0/1/0)`; `eth_getTransactionReceipt 1(1/0/0)` |
| base_publicnode | 40 | 33 / 7 / 0 | `eth_blockNumber 8(8/0/0)`; `eth_chainId 12(12/0/0)`; `eth_getBlockByNumber 3(2/1/0)`; `eth_getLogs 16(10/6/0)`; `eth_getTransactionByHash 1(1/0/0)` |
| base_tenderly | 89 | 84 / 5 / 0 | `eth_blockNumber 6(6/0/0)`; `eth_call 63(59/4/0)`; `eth_chainId 13(12/1/0)`; `eth_getBlockByNumber 7(7/0/0)` |
| blockscout_pro | 323 | 322 / 0 / 1 | `blockscout_pro_address_logs 323(322/0/1)` |
| op_public | 1 | 0 / 1 / 0 | `eth_chainId 1(0/1/0)` |
| op_publicnode | 9 | 8 / 1 / 0 | `eth_blockNumber 3(3/0/0)`; `eth_chainId 4(4/0/0)`; `eth_getBlockByNumber 1(1/0/0)`; `eth_getLogs 1(0/1/0)` |

Alchemy 共 8 begins，均有成功 outcome。ledger 明示的 fallback reason：`no_public_endpoint_configured` 4 次（Base/OP `eth_chainId`、`eth_blockNumber`）；`all_public_failed` 1 次（OP `eth_getLogs`）；`public_historical_depth_unverified` 1 次（Base `eth_getCode`）。另有 Base/OP 初始化 `eth_chainId` 各 1 条没有 reason 字段。特别是 `no_public_endpoint_configured` 的 chainId/health 内部 alias 记录，只能说明请求指定/校验了 alias，不能据此宣称公共 RPC 全池已失败；仅将日志里的 `all_public_failed` 原因如实保留为一次。所有 fallback reason 对应 request IDs 沿用 canonical ledger，不另写/修改 ledger。

PRO 日额度快照（API响应未提供 `credits_used`；used 为 `100,000 - credits_remaining` 推导，账户外部使用基线未知）：

| UTC 快照 | 最新余额 / 限额 | 推导当日已用 | Request ID |
|---|---:|---:|---|
| 2026-10-08T23:59:51.486729Z（午夜前） | 71,360 / 100,000 | 28,640（28.64%） | `9c6bcf38276747ff9f4784f242f1ecbf` |
| 2026-10-09T00:05:13.252399Z（午夜后） | 99,040 / 100,000 | 960（0.96%） | `eafb3beba43142d8b7a3b1dc45c72424` |

UTC 午夜额度快照回升不重置 23:06 起的任务统计：共享窗口仍为 598 begins，OP-r015 扫描器 checkpoint 为 322 页尝试。80% 守卫是 `credits_remaining <= 20,000`（已用至少 80,000），两个实测快照均未触发；PRO adapter 限速维持 0.1 RPS。OP 状态页累计 raw `38,508,853` 字节；外置目录 `T-004/OP-r015` 的 `du -sk` 为 39,588 KiB、文件字节和 38,848,569（包含 raw 与 metadata）。本线 `T-004/BASE-r015` 目录 `du -sk` 为 84 KiB、文件字节和 28,896；本次纯离线报告追加未产生 raw/API 数据。此节没有改 canonical ledger 或请求网络。

### Ledger pending 与余额时间点更正

冻结窗口唯一未收尾 begin 为 request ID `bba15c3e9819499395ffe4f99a8cc774`，attempt ID `1ab7dc71f98f45b99799e952ecba32be`，provider `blockscout_pro`、method `blockscout_pro_address_logs`、chain `optimism`，begin UTC `2026-10-08T23:22:08.650950Z`（ledger 行 5297）。canonical ledger 中该 ID 只有 begin，没有后续 outcome；外置 `T-004/OP-r015` 中未找到对应 raw/meta 映射。因此它应记作 ledger 未收尾/pending，不能推定成功或失败。扫描状态已记录 `30day_lower_boundary_reached`；当前定向进程查询未发现匹配的 R015 scanner/blockscout 采集进程。这只能说明当前没有发现活进程，不能回溯判断该 begin 当时是否仍在执行。

前表 `2026-10-08T23:59:51.486729Z`、余额 `71,360` 的 request ID `9c6bcf38276747ff9f4784f242f1ecbf` 是共享 PRO 的午夜前额度抽样，不是 OP 扫描器页 291 的响应。OP 页 291 实际响应为 `2026-10-09T00:00:01.521532Z`、余额 `71,330`，request ID `0dc1ff959e6749c9869dcd8b6964a9f1`；页 292 于 `2026-10-09T00:00:12.391988Z` 返回午夜后余额 `99,940`，request ID `a146289c9170442cb7fd0c6f102177b8`。页 322 最终余额仍为 `99,040`。这些时间点及额度重置与任务窗口的累计 begin 相互独立。
