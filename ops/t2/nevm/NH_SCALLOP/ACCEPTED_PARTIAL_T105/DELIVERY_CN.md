# NH_SCALLOP 高档交付（T100）

## 判定

未达到候选判据：状态 TOP1_THRESHOLD_NOT_MET；事件 956 ≥ 1，身份 23 ≥ 3，但 top1 69.874477% ≥ 60%。

- 窗口：`[2026-09-11T11:23:28.735Z, 2026-10-11T11:23:28.735Z)`。
- 覆盖：30/30 checkpoint 区间；2 种 canonical 清算 type 每区间 cursor 链均到终页；package 版本 1–19 地址与 typeOrigins 均匹配；重复键删除 0，区间外行 0。
- 指标：956 个事件、405 个唯一成功交易、23 个 liquidator 身份；最大 actor 668 事件，top1 69.874477%。三个判据阈值为事件 ≥1、身份 ≥3、top1 <60%。
- 结论变量翻转：事件门槛余量 +955、身份门槛余量 +20；top1 headroom -0.098745（-9.8745 个百分点）。

## 类型和部署核验

- canonical 清算类型由官方 Sui GraphQL `MovePackage.typeOrigins` 对 19 个 package version 返回值枚举；类型集合与所有版本 `liquidate` module type origin 的 2 项相等。
- `0x6e641f0dca8aedab3101d047e96439178f16301bf0b57fe8745086ff1195eb3e::liquidate::LiquidateEventV2` 的 defining origin 为 `0x6e641f0dca8aedab3101d047e96439178f16301bf0b57fe8745086ff1195eb3e`（package version 7）；`0xefe8b36d5b2e43728cc323298626b83177803521d195cfb11e15b910e892fddf::liquidate::LiquidateEvent` 的 defining origin 为 `0xefe8b36d5b2e43728cc323298626b83177803521d195cfb11e15b910e892fddf`，自 package version 1 起出现。30 日内 956 个正例全部来自 V2；v1 为 0，但其 30 个区间均已请求且终页。
- 正控：交易 `9dS5vPSFdYjhckA6X3b6KaiFJwJhsvC9jCiSytSBSdAh`，event sequence `3`，actor `0xdcd92e3dedf9d080532714fd2bf1836e6cf9fdc837368416af48ff1db51281eb`；查询 filter 使用完整 V2 canonical type。Sui 已提交 event 是成功执行结果；失败执行的事件不会提交。
- v19 package `0xde5c09ad171544aa3724dc67216668c80e754860f419136a68d78504eb2e2805` 当前链上反汇编显示 `liquidate_entry` 为 entry public、`liquidate` 为 public，并在指令 8 调 `market::assert_whitelist_access`。Scallop 文档所称 permissionless（若泛指可公开调用）不能覆盖该 deployed gate；whitelist 当前成员配置未查，因此不推断允许名单规模。

## 字段和限界

- 956/956 条含 `collateral_price` 与 `debt_price` FixedPoint32 字段。Decimal scaling 与 reward 分配未核，故 USD gross reward 中位数 UNKNOWN，未知分母 956/956；principal、协议收入、抵押扣取额均未冒充奖励。
- `event.csv` 逐行记录 UTC、digest、event sequence、actor、债/抵押资产、raw principal/revenue/seized、价格 raw、type origin 与源响应 SHA。
- 交易数 405 是含至少一条清算事件的 unique digest 数；清算事件按 (digest,sequence) 去重，重复键 0。
- 该轮只完成初筛；判据为负，不进入 economics follow-up。重启条件：新的完整 30 日窗事件 ≥1、liquidator ≥3 且 top1 <60%。

## 证据与复现

- high data：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nh_scallop/20261011T112328Z/high`；38 个请求尝试均有响应记录，Sui GraphQL 最小间隔 20.201336 秒、最大响应 187580 bytes、data_dir 1,131,849 bytes（含 rawmanifest）；外置盘可用空间约 649,391,472,640 bytes。
- 4 次探索性 GraphQL 请求返回 validation error（批量字段语法、PackageKey 形状、分页上限、节点复杂度），均被后续修正请求替代；30 天事件区间页没有错误。所有 38 次 HTTP 状态码为 200。
- `requestsledger.jsonl` SHA256 `7418dcbc38db92db546c32ff24c47ba18a396d8360ed22c13b58394d11cd5765`；`rawmanifest.json` SHA256 `923c5e792942bb596a4cea1e642d5c6dc06fd79cd44ba5b5547ba2e35217adb0`。
- 正控 raw SHA `423cdc8604aca04c9c4067af7a3790b942a712c3162d505c0fb6de3073b4547f`；部署 typeOrigins SHA `d983a573a9461a77025754777fde483310d837859d8237102758bb57e37d2906`；current deployed disassembly SHA `5e8eb88db6e884c4c85ee53d8968071b718a06fa316bb23245d0d54d4a3510b7`。
- 复现命令：`python3 tools/onchain_research/nh_scallop_high_analyze.py --data-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nh_scallop/20261011T112328Z/high' --result ops/t2/nevm/NH_SCALLOP/RESULT.json --csv ops/t2/nevm/NH_SCALLOP/event.csv --min-events 1 --min-liquidators 3 --max-top1 0.60`。
- 测试：`PYTHONPATH=tools/onchain_research python3 -m unittest -v test_nh_scallop_high_analyze`，7 tests passed（cursor缺页/错链、终页、身份字段、principal与reward区分、去重、阈值翻转、零分母）。
- source commit（修改前实际 HEAD）：`4f9c5c39abfef19588ae201757eb80bb598fafa6`；首轮原始数据声明的 source commit `272d44c643d1d6ddf00eabc4217453a380cf4b52`。
