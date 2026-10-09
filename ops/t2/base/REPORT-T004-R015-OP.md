[DONE] R015 OP Morpho 地址日志分页已跨过冻结30日下边界；Blockscout indexed head未证。
样本：复用旧4页并新增322页，16,228窗内行/16,217唯一eventkey/11重复/0 payload冲突；Liquidate topic命中0。
覆盖：窗内日志从2026-09-08T23:23:47Z至2026-10-08T22:59:45Z；另72条早于30日下界的行已排除，0缺时间戳。
核验：单个普通事件Alchemy日志与Blockscout payload相同；publicnode同块logs返回403。这是事件级对账，不证明完整索引。
资源：canonical323/600 PRO begin=322success+1未收尾，script counter322；38,508,853 raw bytes/300MiB。page322按下界自动停止，日额度不跨日相减。

## 窗口与接口

冻结依据保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/freeze.json`：OP head `157951060`，hash `0x361258aa7f94bfbf74e2e13d61cc22eb2df9142567e60011c825f8645733c194`，header timestamp `2026-10-08T23:08:17Z`。30日窗口为 `[2026-09-08T23:08:17Z, 2026-10-08T23:08:17Z]`，开始高度不是估算后硬填，而由每条返回 log 的 timestamp 实际筛选。Blockscout 的地址日志返回时间戳；超过freeze高度/时间的行raw保留、统计排除。该端点不返回可验证 indexed head，因此最新日志时间只表示当前捕获边界，不证明API索引已追平freeze head。

旧 `/T-004/OP-r008/raw/optimism_morpho_logs_page_01..04.json` 已离线复用，未重复请求。新的PRO首页为必要head-tail桥接页：50条中11个 `(blockHash,txHash,index)` 与旧页相交，能够跨接已有连续页；之后沿旧page4 cursor向更早区块分页。Blockscout官方v2 OpenAPI地址日志路由只列地址路径参数，不声明topic查询过滤，因此由 RpcPool 原样透传cursor并在本地筛 `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)`；topic0为 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`（仓库 `config/topics.toml:119-123` 与官方Morpho事件签名核验一致）。

## 首批实测与可复现资料

head冻结由 `RpcPool.call_with_meta('optimism','eth_blockNumber',[])` 与固定高度 `eth_getBlockByNumber` 完成，ID分别为 `f2342d68983a4272b2fda2c3ea3f84c4`、`d0e209ce662e4cb39cf67d61efbb5596`。新 PRO 页全部通过 `RpcPool.get_blockscout_pro_address_logs('optimism', MORPHO, page=cursor, return_meta=True)`，默认共享snapshot ledger为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`；新原页、meta、freeze、checkpoint与每页request/attempt ID均保存在 `T-004/OP-r015/{raw,meta}` 外置目录。首页request `2381fee6f4ca4cd685a194f522f295db`，余下9页ID列在外置 `checkpoint_10.json`。首页50条中topic命中0；旧4页topic命中0；新增10页topic命中均0。合并复核为700条返回行、689唯一log key、11重复、冲突0、Liquidate 0。窗口内唯一日志覆盖区块 `157857707–157950804`（UTC `2026-10-06T19:16:31Z–2026-10-08T22:59:45Z`），离30日下界仍缺约28天；这只是早期分页checkpoint，不是无清算结论。

最终状态保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json`；不可变汇总与逐页request/attempt/raw SHA清单为 `final_snapshot.json`，SHA-256 `1d34a3391763065ab4dbcde54111b223d7bc8782e75599183a175db187534868`。新raw合计38,508,853 bytes；旧4页+新322页共16,300返回行。窗内16,228行中16,217个唯一 `(blockHash,txHash,logIndex)` key，11重复、0 canonical payload冲突、0缺时间戳、0高于冻结head或晚于窗口上界；72条早于下界的行不计入。321个新页游标衔接逐项一致，page322全页已早于下界，`stop_reason=30day_lower_boundary_reached`。这证明API分页跨越了时间下边界，但Blockscout未提供indexed head证据，且最新日志比冻结head timestamp早512秒，不能据此声称服务端索引已追平冻结上界或等于全网完整历史。

PRO attempt总数322、PRO失败0。响应credit快照：page1剩80,060；page291剩71,330（请求开始于23:59:51、响应跨至00:00:01）；page292在UTC午夜quota重置后剩99,940；page322剩99,040。每日额度只按响应头分别记录，不把不同UTC日的余额相减。Raw页和meta按编号1–322保存在外置 `T-004/OP-r015/{raw,meta}`，逐页request/attempt、时间、cursor、credits与raw哈希列于final snapshot。

单事件公共抽核：OP publicnode `eth_getLogs` 403 request `b4f88a6ea90845dbb5bd14aa7461ed75` / attempt `a359c971b0df4846a8e07f1c797781d6`；随后RpcPool仅用一次Alchemy `eth_getLogs` 获取同块普通事件，request `6f0aee10a1c24fa197a73f109aec2ab7` / attempt `e6c0b54f5a28491eb6739b6e8e345aae`，block157860837/logIndex137、canonical payload精确相同。此为单个普通Morpho事件的事件级对账，不能外推分页覆盖。冻结head/固定header共2次只读公共调用；之后没有新增RPC。

地址由Morpho官方[合约目录](https://docs.morpho.org/developers/contracts/addresses/)核对；首页50条日志的address均为目标地址，Blockscout标记verified并带Morpho标签，topic分布含本地canonical `Supply`、`Withdraw`、`Borrow`等事件。Liquidate签名及topic来自 `config/topics.toml:118-123` 与官方Morpho `EventsLib.sol`。因此零命中不是地址/topic显见配错的结果；它只表示本轮覆盖中没有匹配清算事件，不是机会证伪。

collector曾以旧版进程PID67581跑到page64安全写盘后由SIGINT正常停止；修正版PID70163从持久cursor继续并于page322边界停下。会话5384关闭、进程已退出；最终工具输出包括分页总结JSON，系统未保留数值exit code，不能补称exit_code=0。修正版按请求前持久化attempt（失败计入600）、06:00Z硬停止、异常只记录error_type和可用request/attempt ID、逐文件计raw字节；`python3 -m py_compile research/base/scan_morpho_op_r015.py` 与 `git diff --check`通过。无Liquidate命中，所以本轮没有market/borrower/liquidator/amount/gas/净利样本；这不证明近期无清算。

单事件公共抽核实际记录在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/meta/public_single_log_crosscheck.json`：OP publicnode `eth_getLogs` 返回403（request `b4f88a6ea90845dbb5bd14aa7461ed75`），随后RpcPool对Alchemy仅一次 `eth_getLogs` 获得一条候选日志（request `6f0aee10a1c24fa197a73f109aec2ab7`），canonical payload匹配。该普通事件不属于Liquidate topic；单条核验不改变主来源分页覆盖限制。

官方API schema：[Blockscout API v2 OpenAPI](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。官方Liquidate声明与字段见已有 `docs/base/T004_MORPHO_CENSUS_CN.md`。无付费、无Alch​​emy历史扫描、无sign/deploy/send。

最终canonical计数补充：323 begin中未收尾request `bba15c3e9819499395ffe4f99a8cc774` / attempt `1ab7dc71f98f45b99799e952ecba32be`，begin2026-10-08T23:22:08.650950Z，只有begin，无outcome及OP-r015 raw/meta映射。与旧进程切换时间相邻，实际是否发HTTP未知；不补造或重发。322成功保存页的321游标连接已验证；当前无采集进程。script state attempt_count322不能替代canonical总数323，实际仍在600预算内。
