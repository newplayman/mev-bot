[DONE] R015 首个10页checkpoint完成，30日 OP Morpho 日志续采仍在继续。
样本：复用旧4页并新增10页，冻结窗内700条返回行、689个唯一log key、11条重叠、payload冲突0；canonical Liquidate topic命中0。
覆盖：当前连续地址日志覆盖到2026-10-06T19:16:31Z至2026-10-08T22:59:45Z；30日下界为2026-09-08T23:08:17Z，索引head未证，不能称全量。
下一步：从cursor `{block_number:157857707,index:248,items_count:50}` 继续，直到30日边界、600新PRO页、300MB或06:00Z。
预算：10/600新PRO页，1.25MB新raw，响应剩余79,790/100,000 credits；共享RpcPool 0.1 RPS，公共head/header 2 calls，未用Alchemy。

## 窗口与接口

冻结依据保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/freeze.json`：OP head `157951060`，hash `0x361258aa7f94bfbf74e2e13d61cc22eb2df9142567e60011c825f8645733c194`，header timestamp `2026-10-08T23:08:17Z`。30日窗口为 `[2026-09-08T23:08:17Z, 2026-10-08T23:08:17Z]`，开始高度不是估算后硬填，而由每条返回 log 的 timestamp 实际筛选。Blockscout 的地址日志返回时间戳；超过freeze高度/时间的行raw保留、统计排除。该端点不返回可验证 indexed head，因此最新日志时间只表示当前捕获边界，不证明API索引已追平freeze head。

旧 `/T-004/OP-r008/raw/optimism_morpho_logs_page_01..04.json` 已离线复用，未重复请求。新的PRO首页为必要head-tail桥接页：50条中11个 `(blockHash,txHash,index)` 与旧页相交，能够跨接已有连续页；之后沿旧page4 cursor向更早区块分页。Blockscout官方v2 OpenAPI地址日志路由只列地址路径参数，不声明topic查询过滤，因此由 RpcPool 原样透传cursor并在本地筛 `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)`；topic0为 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`（仓库 `config/topics.toml:119-123` 与官方Morpho事件签名核验一致）。

## 首批实测与可复现资料

head冻结由 `RpcPool.call_with_meta('optimism','eth_blockNumber',[])` 与固定高度 `eth_getBlockByNumber` 完成，ID分别为 `f2342d68983a4272b2fda2c3ea3f84c4`、`d0e209ce662e4cb39cf67d61efbb5596`。新 PRO 页全部通过 `RpcPool.get_blockscout_pro_address_logs('optimism', MORPHO, page=cursor, return_meta=True)`，默认共享snapshot ledger为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`；新原页、meta、freeze、checkpoint与每页request/attempt ID均保存在 `T-004/OP-r015/{raw,meta}` 外置目录。首页request `2381fee6f4ca4cd685a194f522f295db`，余下9页ID列在外置 `checkpoint_10.json`。首页50条中topic命中0；旧4页topic命中0；新增10页topic命中均0。合并复核为700条返回行、689唯一log key、11重复、冲突0、Liquidate 0。窗口内唯一日志覆盖区块 `157857707–157950804`（UTC `2026-10-06T19:16:31Z–2026-10-08T22:59:45Z`），离30日下界仍缺约28天；这只是早期分页checkpoint，不是无清算结论。

当前cursor及断点保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json`；冻结checkpoint快照在 `checkpoint_10.json`。collector `research/base/scan_morpho_op_r015.py` 在每个成功响应后先写raw，再解析/index；总上限600新页、300MiB、窗口下界、cursor循环、三连失败与共享20%余额守卫均显式编码。初次直接执行因未设Python模块搜索路径而在import前停止，未发网络；纠正后执行 `PYTHONPATH=. python3 research/base/scan_morpho_op_r015.py` 完成首10页。`python3 -m py_compile research/base/scan_morpho_op_r015.py` 通过。实际冻结窗口里尚无Liquidate事件，因此无market/borrower/liquidator/amount/gas/净利样本；不得解释为近期无清算。

官方API schema：[Blockscout API v2 OpenAPI](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。官方Liquidate声明与字段见已有 `docs/base/T004_MORPHO_CENSUS_CN.md`。无付费、无Alch​​emy历史扫描、无sign/deploy/send。
