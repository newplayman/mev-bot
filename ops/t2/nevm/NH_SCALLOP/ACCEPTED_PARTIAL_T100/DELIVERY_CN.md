# NH_SCALLOP 交付

状态由数据判据生成：30 天完整窗口内 Scallop `LiquidateEvent` 为 0，unique 成功 tx 为 0，事件中 `liquidator` 身份为 0。判据要求至少 1 个事件、3 个 liquidator 且 top1 < 0.60；当前 RESULT 状态为 `BELOW_EVENT_THRESHOLD`，不推荐进入经济性复核。事件数为零是完整覆盖下的观测结果，不是 UNKNOWN。

## 覆盖与协议证据

- 窗口：`[2026-09-11T11:23:28.735Z, 2026-10-11T11:23:28.735Z)`。
- 初始 package：`0xefe8b36d5b2e43728cc323298626b83177803521d195cfb11e15b910e892fddf`；官方 GraphQL `packageVersions` 返回连续 1–19 版，`hasNextPage=false`。过滤事件 origin type `0xefe8…fddf::liquidate::LiquidateEvent`。
- 查询边界 checkpoint 321345000（窗口起点前 5m16s）至 332790416（窗口终点后 4m03s）；窗口查询一页、page size 50，0 nodes、`hasNextPage=false`、无 GraphQL errors。
- Move 事件字段：`liquidator`、`obligation`、`debt_type`、`collateral_type`、`repay_on_behalf`、`repay_revenue`、`liq_amount`。分别对应执行清算者、仓位标识、债务币、抵押币、偿债本金、协议侧收入、抵押扣取量。事件未直接给出 USD 毛奖励。
- top1 份额 n=0、毛奖励观察 n=0，均为 `DEGENERATE` 且排除总判；奖励金额 UNKNOWN，价格 NOT_TESTED（清算事件 n=0）。
- 官方文档称 permissionless；留存 mainnet 源码含 whitelist 检查，源码与当前部署版本映射未核实。

## 证据与复现

- 原始数据目录（仅外置盘）：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nh_scallop/20261011T112328Z`；rawmanifest 列出 21 条请求、响应字节、请求体、状态码、时间和 SHA256。19 次 Sui GraphQL 请求最小间隔 20.301 秒；最大响应 7,953 bytes；目录约 69,432 bytes，外置盘可用空间 662,472,327,168 bytes。rawmanifest SHA256 `bd49b4a9da7c679fa412137aebeaa2f3f01e8919aac651b830cad9b1a7b25928`；requestsledger SHA256 `0b4cc87f95da2b3c08bca11541bc1074642ff9bec9413724973fb7454f01cbea`。
- 三个可独立核验响应：mainnet 文档 `415cba27…16f87ba`；liquidate.move `d299ff1e…3cda08`；30 天事件页 `4b3150ff…d09873`。完整 SHA 与请求见 rawmanifest。
- 源提交：`272d44c643d1d6ddf00eabc4217453a380cf4b52`。
- 复现命令：`python3 tools/onchain_research/nh_scallop_analyze.py --data-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nh_scallop/20261011T112328Z' --result ops/t2/nevm/NH_SCALLOP/RESULT.json --csv ops/t2/nevm/NH_SCALLOP/event.csv`。
- 离线测试：`PYTHONPATH=tools/onchain_research python3 -m unittest -v test_nh_scallop_analyze`；7 tests passed，覆盖重复/缺页 cursor、事件去重、liquidator 身份、本金不冒充奖励、判据翻转与零分母。
- 最终 `git status`：`nevm/nh-scallop` 跟踪文件干净；遗留一个本轮误建空文件 `docs/onchain-research/nevm/NH_SCALLOP_LIQ_CENSUS_CN.md.tmp`，未提交。因禁止删除，待授权后处理。
- 负面筛选重启条件：任一新完整 30 天窗口出现至少 1 个事件、至少 3 个唯一事件 liquidator，且 top1 < 0.60。历史结论不外推。
