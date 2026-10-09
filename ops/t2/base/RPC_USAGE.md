# t2-base 免费 RPC 用量台账

| 日期 UTC | 服务商 | 调用数或 CU | 估算占免费额度百分比 | 限速/告警与备注 |
|---|---|---|---|---|
| 2026-10-08 | Alchemy（Base/配置 OP alias，账号级合并） | 281–299 请求；按官方方法表估算 6,592–7,258 CU | 账户既有用量未知，无法给真实占比；公布免费月额度 30M CU | 首轮每端点 0.5 RPS；包含二级 2 请求抽核；T-003 17 请求去重不明、额外 span11 高度调用不明，保留区间；来源 RPC_SUMMARY_T001_T003.json |
| 2026-10-08 | 公共 Base/OP HTTP | 已确认 3 请求；T-001 另有 8–10 次诊断尝试，重叠边界按汇总说明 | 未知（无确认配额） | 403/连接错误，本环境未获可用能力；不计入 Alchemy CU |
| 2026-10-08 | Base 官方 Flashblocks raw WS | 1 次有界只读握手尝试，未收到首帧；不是 JSON-RPC 请求 | 未知 | ConnectionClosedError；5 秒 open timeout，最多 4096 字节；未发 eth_subscribe |
| 2026-10-08 snapshot cutoff 17:08:26 UTC | Canonical shared ledger (Base; T-005 cutoff snapshot) | 175 unique `begin` attempts: public RPC 160, Alchemy 4, REST 5, WS 6; Alchemy method CU estimate 30 CU; method-weighted total known estimate 4,752 CU (含 public attempts，非 Alchemy 账单)，REST/WS method CU unknown | Alchemy 本快照占公开月额度 0.0001%；账户基线仍 unknown，不等价真实账户占比 | 唯一来源 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`；截至 2026-10-08T17:08:26Z 读取 88,298 bytes/175 begin；OP 0；Alchemy fallback reason `all_public_failed` 3 次。T-003b/c 仍追加，快照之后可能增长。详情 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/rpc_usage_summary.json`。旧 `T-005/rpc_usage.json/jsonl` 未合并。 |
| 2026-10-08 snapshot cutoff 17:41:43 UTC | Canonical shared ledger (UTC 当日冻结快照) | 669 unique `begin` attempts: public RPC 639, Alchemy 16, REST 8, WS 6；已知方法估算 27,438 CU（Alchemy 120 CU，含义为方法估算而非账单）；REST 8 与 WS 4 次 method CU unknown | Alchemy 为本快照 2.39%；账户基线及各公共源配额 unknown | 唯一来源 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`；只计 cutoff 前 begin，outcome 不重复计数；OP 0。Alchemy begin 的已有 reason 字段：`all_public_failed` 12 次，缺 reason 4 次。详情 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/rpc_usage_20261008T174143Z_final.json`（原快照未提取 reason）；旧 `T-005/rpc_usage.json/jsonl` 未合并；cutoff 后 ledger 可能继续增长。 |
| 2026-10-08 cutoff 18:15:10 UTC | R-007 OP 首轮独立段 | 6 unique `begin` attempts: PublicNode 6 (eth_chainId×3、eth_blockNumber×2、eth_getCode×1); Alchemy 0；OP mainnet 公共端点失败请求不在新段可恢复事件中 | 按当前方法表约 40 CU（chainId×3=0、blockNumber×2=20、getCode×1=20） | New snapshot `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json` 与派生 `.jsonl`；3 个额外 begin 为自动 chainId/head health probe。Alchemy 与失败端点的已知尝试不合并；该段独立于旧 669 cutoff，不能据此声称累计完整。 |
| 2026-10-08 cutoff 18:21:48 UTC | R-007 OP PoolTogether 小样本新增段 | 新窗口共 25 unique `begin`：OP PublicNode 25（`eth_chainId`×6、`eth_blockNumber`×4、`eth_call`×13、`eth_getLogs`×2）；Alchemy 0、REST/WS 0 | 按方法表估算 498 CU（chainId 0、blockNumber 40、eth_call 338、getLogs 120；是通用估值，不是公共源账单） | 在 18:20:28–18:21:48Z；16次目标调用及9次自动chainId/head健康检查。窗口内 factory/Pairs日志均0条；新 segment同一event ledger，具体 request IDs/raw在 T-005/OP artifacts；Alchemy未参与。 |
| 2026-10-08 cutoff 18:26:08 UTC | R-007 OP factory pair inventory / address-OR checkpoint | 新时间窗80 unique `begin`：OP PublicNode 80（`eth_call`×75、`eth_chainId`×2、`eth_blockNumber`×2、`eth_getLogs`×1）；Alchemy 0 | 按方法表估算 2,030 CU（eth_call 1,950、blockNumber 20、getLogs 60、chainId 0） | 74 pair indices 已经 RpcPool 逐项枚举；单个1000-block、74地址OR Swap日志请求HTTP403，request `349d8a74be924ee2bb6cf3e449d8a96c`。仅1个日志窗尝试，后9窗未发送；此前3地址OR同为1000跨度曾成功。新段ledger路径不变，未走Alchemy。 |
| 2026-10-08 cutoff 18:40:15 UTC | R-008 Blockscout PRO smoke test | 1 unique `begin` attempt：REST `blockscout_pro_address_logs` 1；provider `blockscout_pro`；无RPC/Alchemy | Unknown；TLS在HTTP响应前失败，没有credits余额头/单次价格；不能把RPC CU换算成credits | 地址页请求 ledger ID `7bea25f4c0dc490eaecdebf01b90348d`，error `URLError_SSLEOFError`；Bearer key不进入URL/ledger。用户提供免费额度100,000 credits/day，账户基线及本次实际扣费未知；余额未知时adapter保守降至0.1 RPS。 |

2026-10-08 R008续采：Blockscout PRO OP本轮11次（T003b7：6成功/1HTTP500；T0044成功），0公共RPC/0Alchemy；实际response共享credits_remaining最新观测98940/100000，余额包含共享账户其它用量，不把11请求当11credits或将余额差归本线。remaining≤20000时降速，Base402不调用付费覆盖。

2026-10-08 R010历史cap两单点：OP public4+Alchemy4 begin（含health/header；公共实际失败后单状态兜底）；Base public4+Alchemy0 begin，base_public成功。同块raw/header已核，无history sweep；不把RPC CU当实际账单或PRO credits。Base单独成功receipt亦经公共池，详情/失败保留外盘。
2026-10-08T21:08Z R011：15公共pool begin含health/head/失败，实际eth_getLogs3次（500块+单pair+topic）429/403/503；第四端点chainId URLError无logs；Alchemy0。索引T-003b/recent30d-r011/span_probe_index.json，未启动扫描，不把失败当空日志。
2026-10-08T21:29Z T007异币候选补证：4实际PRO GET全成功=2 distinct tx detail+1误重复detail+1必要token-transfers页，unique样本2；无公共RPC/Alchemy。意外重复由尚在运行exec未wait所致，已记录IDs且不再重发；shared credits_remaining91260，仅共享余额不归因单任务。
2026-10-08T21:57Z T007覆盖阶段收口：89 address-log PRO attempts/88 raw页含1lost-response与恢复，单事件public跨源抽核已记录8b9d84faa8b94ebc8c47168604f5af6c；freeze旧新两轮均保留ledger，Alchemy0历史。异币补证额外总7PRO（4unique detail+2必要transfer+1误重复detail），不混为coverage89或唯一样本7；共享credits余额以adapter响应为准，不将请求数换作credits。

R013（22:05Z）：Base两个研究sampler已停止，Morpho停点82个统一request IDs（41 head+41 logs），UniswapX open GET累计429；非全任务总调用量，两数不得覆盖既有总台账。二级仅本地进程/文件验收，未新增链请求。OP原801继续；R014报价阶段独立预算100 begin，含health/失败，公共优先、Alchemy实际兜底理由留统一台账。

2026-10-08T23:04Z R014报价阶段结束：global begin1660→2371，保守增量711/800含并发，并非本任务独占计数；raw约1.43MB。公共池历史深度未证或实际失败后Alchemy兜底，root抽核两canonical reasons，未新增PRO报价请求。原R010801 detail结束：801 unique begin+801 success、0fail/0missing；末PRO success22:56:49.874551Z。此数字为原任务总量不再叠加早前50/751快照；不任意换算credits，所有文件保留，不继续网络取数。

2026-10-08T23:38Z R015：23:06–23:30:53Z共享冻结384unique begins(356success/27error/1pending)，含并行任务，不作单任务计数；PRO实测remaining76580/100000，used23420为差值推导。Alchemy8含4个endpoint-specific health，实际历史code及OP单log兜底各解释；Base近端扩展共9/30begin、核心N−2补点8begin。OP600attempt/300MB/06Z硬停继续，最终冻结另记，避免叠加检查点。

2026-10-09T00:10Z R015最终冻结（替代中间快照，不与之相加）：23:06Z–00:05:13.748301Z共享598unique begin=570success/27error/1未收尾；PRO323begin/322success页/1pending，script counter322不作总量。旧额度page291剩71330，新page29299940、最终99040，不跨日相减；raw38,508,853bytes。Alchemy8含指定alias健康4，实际两条code/log最后兜底分别解释。窗口含并行，不伪称单脚本exclusive；进程已退出，未补造pending。

2026-10-09T00:30Z R016最终冻结：morpho_graphql 28unique begin/28success/0error/0pending（9发现+17正式页+2价格），.2RPS；正式raw2790940bytes+价格32843+发现47724。API首begin00:14:45.494053Z、末success00:23:34.961070Z。链上抽核00:24:21–00:24:56Z共享20unique begin=18success/2error/0pending，公共头/health/8receipt，2旧receipt复用；Alchemy0。20含健康/失败，不把40账本行当40请求，不和R015598累加。免费额度百分比无供应方响应，保持unknown，无付费或新增请求。

## R017 最终冻结（2026-10-09）

首API00:37:09.387885Z至最后begin01:39:00.116620Z：1205唯一begin=961success+243error+1pending，全部R017并发共享，不是成本独占，不混OP/R015/R016。6Morpho POST全成功；00:37:45起保守预算窗1201begin，public934/publicnode49/developer81/tenderly51/Alchemy84/Morpho2；前4API另计。Alchemy计attempt包含健康/失败，不是成功quote数；公共失败后兜底。免费额度/CU百分比无可靠服务商账单数据，未知，不按请求数臆推。未决6efd887fa833487db4ea08ec6b22d874保留，进程已停；80receipt已留存、87receipt-methodbegin含7错误。详见REPORT-T004-R017-AUDIT.md。批次无逐笔写盘导致177内存事件丢失，未恢复或重采。

## R018 最终冻结（2026-10-09T02:36Z）

02:08:04.338216Z至02:28:04.593107Z：175唯一begin，126success/49error/0pending，lastcompletion02:28:05.535036Z；RPC161(113/48)、Morpho GraphQL14(13/1)。provider success/error：base_public53/8，publicnode28/8，developer14/12，tenderly6/12，Alchemy12/8，Morpho13/1。公共优先失败后Alchemy兜底；attempt不等成功quote，20Alchemy含8error。错误HTTP400=1/503=10/URLError=10/rpc_error_code3=28。cap本地guard无begin不计provider；T00925为子集不重复相加，T008三窗129不覆盖阶段间全部health。冻结meta/r018_ledger_freeze.json SHA a5b901bc864636d5aa7c1fb213c7b7d2cc103888b8d0a5c0fa896efa4430ac6c。套餐/CU用量百分比无服务商账单，未知，不臆推；总任务预算未达，PT阶段12call>10超2已记偏差停止。全部进程退出。

| 2026-10-09 / T010-R019 | 免费公共RPC | 96物理begin，90success/6error/0pending；public32/publicnode37/developer23/tenderly4；Alchemy0 | 任务150begin预算64%，服务商CU占比未知 | 含错误目标16次均耗额度，不因样本作废扣减；freeze文件usage_counted80口径错误已在报告与本账纠正，所有96ID保留；无新增GraphQL，无活跃采集 |
