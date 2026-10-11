# NH_BUCKET 交付

状态：`PARTIAL`，不是 Candidate，也不是协议级完整 negative。v1 `Absorb` 与 v2 `PositionUpdated` 在覆盖窗口内均返回 0 条、`hasNextPage=false`；但 v2 event schema 没有可识别 liquidation 的专用结构，且官方 docs 列出的 CDP package `0x9f835c…be4036e` 未与已核 origin/current package IDs 对上。因此协议级清算数、成功 tx、liquidator 数、top1、资产向量均为 `UNKNOWN`。已覆盖的 v1 event 面本身不满足 `event_count>0`；全窗协议裁决保持 `PARTIAL`。

- Snapshot：`2026-10-11T11:23:28.735056Z`；窗口 `[2026-09-11T11:23:28.735056Z, snapshot)`。
- v1 event type：`0xce7ff77a…b184db2::tank_events::Absorb`。源结构 `Absorb{tank_type,buck_amount,collateral_amount}`；0 事件、0 成功 tx、0 sender；top1 分母为 0，标记 `DEGENERATE`，未填 0%。奖励没有 event 字段，`gross_reward_median_raw=UNKNOWN`，本金未冒充 reward。
- v2：origin `0xa82cb0…8828053`，链上包查询返回 current package `0x0e6b94…f1a1b749`、version 2、type origins 指向 origin package。窗口 `PositionUpdated=0`，它本身不能区分 liquidate 和其他位置更新。
- checkpoint filter 使用 seq `321345000`（2026-09-11T11:18:12.512Z）到 `332790364`（2026-10-11T11:27:20.983Z），完整覆盖冻结窗前后；每个最终页 `hasNextPage=false`。未把 expanded range 的边界外数据计入统计。
- 判据变量位于 `tools/onchain_research/nh_bucket_census.py`。实际 raw 处理由 `nh_bucket_build_delivery.py` 完成。测试覆盖 cursor 缺页、(txDigest,eventSequence) 去重、sender actor、failed tx、principal≠reward、零分母及阈值翻转。
- 实际 raw response 24 个，最大单响应 21,474 bytes；外置 data 目录 `onchain-research-data/nevm/nh_bucket/20261011T112328Z` 当前 278,248 bytes。查询账本 `requests.jsonl` 与 source ledger `source_requests.jsonl` 逐条含 URL、时间、HTTP status、error、bytes、SHA；`RAW_MANIFEST.json` SHA-256 `e944c5f72579603a350d9ff3546c421f38ff273431e495dbf7de8bf29d3b5d84`。
- 可独立核验的 Sui raw SHA：schema `81706c6ffe78b6da2e12f15c6de7d914a9fd18c00014f04d1f24fc9cab710354`；query schema `d2b16f40a791c6f7811dafa34f0501f085ab8789d9b730e972c77613827cbe2b`；v1 window `446d87182be33dba1ef69f23f686656923ae7c763e67feb2aedaf96db7b25f65`；v2 window `446d87182be33dba1ef69f23f686656923ae7c763e67feb2aedaf96db7b25f65`。
- Source repo commit：Bucket v1-core `3f71a24c620d42b30a53b7392919dbaed146e555`；bucket-interface `5215a1e65107406b71acdae78dc7cfb96ba45789`。工作树 source base `272d44c643d1d6ddf00eabc4217453a380cf4b52`。
- **速率纪律偏差**：Sui GraphQL 24 次请求出现 7 个间隔 `<20s`（最短 5.992s）；官方源码请求出现 6 个间隔 `<10s`。已停止全部相关外部请求，无 retry/429；没有尝试补采。

## 实际命令

- `python3 -m unittest discover -s tools/onchain_research -p 'test_nh_bucket_census.py' -v`
- `python3 tools/onchain_research/nh_bucket_build_delivery.py`
- `python3 -m json.tool ops/t2/nevm/NH_BUCKET/RESULT.json`

## 官方来源

- [Bucket 技术资源与文档列出的 mainnet CDP 地址](https://docs.bucketprotocol.io/developer-and-security/technical-resources)
- [Bucket v1-core 源码仓库](https://github.com/Bucket-Protocol/v1-core/tree/3f71a24c620d42b30a53b7392919dbaed146e555)
- [Bucket interface 源码 commit](https://github.com/Bucket-Protocol/bucket-interface/tree/5215a1e65107406b71acdae78dc7cfb96ba45789)，含 v1/v2 Move source；[SDK](https://github.com/Bucket-Protocol/bucket-protocol-sdk) 说明 SDK 依链上配置加载。

官方 source 下载账本中的 6 次 `<10s` 间隔已报告；web search/click 请求没有独立时间账本，因此 source request 的实际总偏差数可能更高。
