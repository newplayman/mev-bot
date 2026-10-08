[DONE] R015 OP Morpho 地址日志分页进行中；截至page 206仍未命中Liquidate topic。
样本：复用旧4页并新增206页，10,500返回行/10,489唯一log key/11重复/0 payload冲突；Liquidate命中0。
覆盖：已连续覆盖2026-09-22T23:52:21Z至2026-10-08T22:59:45Z，30日下界为2026-09-08T23:08:17Z；indexed head未证，不宣称全量。
交叉核验：一个普通事件Alchemy单条日志与Blockscout canonical payload相同；公共OP RPC对该单块请求403，故没有公共第二份日志响应。
预算与守卫：已记PRO attempt=207（含失败）、raw 24.3MB/300MiB，credits 约73,900/100,000；共享0.1 RPS、3连失败及2026-10-09T06:00Z硬停止；修正版PID 70163、exec session 5384继续运行。

## 窗口与接口

冻结依据保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/freeze.json`：OP head `157951060`，hash `0x361258aa7f94bfbf74e2e13d61cc22eb2df9142567e60011c825f8645733c194`，header timestamp `2026-10-08T23:08:17Z`。30日窗口为 `[2026-09-08T23:08:17Z, 2026-10-08T23:08:17Z]`，开始高度不是估算后硬填，而由每条返回 log 的 timestamp 实际筛选。Blockscout 的地址日志返回时间戳；超过freeze高度/时间的行raw保留、统计排除。该端点不返回可验证 indexed head，因此最新日志时间只表示当前捕获边界，不证明API索引已追平freeze head。

旧 `/T-004/OP-r008/raw/optimism_morpho_logs_page_01..04.json` 已离线复用，未重复请求。新的PRO首页为必要head-tail桥接页：50条中11个 `(blockHash,txHash,index)` 与旧页相交，能够跨接已有连续页；之后沿旧page4 cursor向更早区块分页。Blockscout官方v2 OpenAPI地址日志路由只列地址路径参数，不声明topic查询过滤，因此由 RpcPool 原样透传cursor并在本地筛 `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)`；topic0为 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`（仓库 `config/topics.toml:119-123` 与官方Morpho事件签名核验一致）。

## 首批实测与可复现资料

head冻结由 `RpcPool.call_with_meta('optimism','eth_blockNumber',[])` 与固定高度 `eth_getBlockByNumber` 完成，ID分别为 `f2342d68983a4272b2fda2c3ea3f84c4`、`d0e209ce662e4cb39cf67d61efbb5596`。新 PRO 页全部通过 `RpcPool.get_blockscout_pro_address_logs('optimism', MORPHO, page=cursor, return_meta=True)`，默认共享snapshot ledger为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`；新原页、meta、freeze、checkpoint与每页request/attempt ID均保存在 `T-004/OP-r015/{raw,meta}` 外置目录。首页request `2381fee6f4ca4cd685a194f522f295db`，余下9页ID列在外置 `checkpoint_10.json`。首页50条中topic命中0；旧4页topic命中0；新增10页topic命中均0。合并复核为700条返回行、689唯一log key、11重复、冲突0、Liquidate 0。窗口内唯一日志覆盖区块 `157857707–157950804`（UTC `2026-10-06T19:16:31Z–2026-10-08T22:59:45Z`），离30日下界仍缺约28天；这只是早期分页checkpoint，不是无清算结论。

当前cursor及断点保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json`；首个冻结checkpoint在 `checkpoint_10.json`。collector `research/base/scan_morpho_op_r015.py` 已更新为按请求前持久化PRO attempt（失败计入600）、06:00Z硬停止、异常仅保存error_type与可用request/attempt ID、按raw文件字节求和并在写入前执行300MiB检查。旧PID 67581在page64安全写盘后由SIGINT停止；修正版PID 70163从保存游标续跑，无重复页。`python3 -m py_compile research/base/scan_morpho_op_r015.py` 与 `git diff --check` 通过。实际捕获至今无Liquidate事件，因此没有market/borrower/liquidator/amount/gas/净利样本；这不证明近期无清算。

单事件公共抽核实际记录在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/meta/public_single_log_crosscheck.json`：OP publicnode `eth_getLogs` 返回403（request `b4f88a6ea90845dbb5bd14aa7461ed75`），随后RpcPool对Alchemy仅一次 `eth_getLogs` 获得一条候选日志（request `6f0aee10a1c24fa197a73f109aec2ab7`），canonical payload匹配。该普通事件不属于Liquidate topic；单条核验不改变主来源分页覆盖限制。

官方API schema：[Blockscout API v2 OpenAPI](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。官方Liquidate声明与字段见已有 `docs/base/T004_MORPHO_CENSUS_CN.md`。无付费、无Alch​​emy历史扫描、无sign/deploy/send。
