[BLOCKED] 官方目录确认 OP 有 Morpho Blue 部署，但已批准的最多4页地址日志样本没有命中 canonical `Liquidate`，无独立清算交易可补 receipt/费用分账。
证据：200条日志、97个不同tx、区块157912524–157945929，topic0与官方Liquidate签名匹配数=0；这仅是有限最近页样本，不能推断无机会。
机会：Base仍有同tx执行均价代理毛差约139.025 USDC的候选，但真实净利unknown；Base免费历史地址页仍被TLS阻塞，当前只继续Base PublicNode近端采样（PID 1193）。
下一步：本OP地址样本到4页预算后停止；若将来出现独立清算样本，再按单tx收款、兑换和费用证据分析。无待批的交易或付费动作。

## 来源、范围与地址

Morpho 官方[合约地址目录](https://docs.morpho.org/developers/contracts/addresses/)列出 Optimism Morpho Blue 地址 `0xce95AfbB8EA029495c66020883F87aaE8864AF92`，源码列为 `morpho-org/morpho-blue`；同表列出 OP Adaptive Curve IRM `0x8cD70A8F399428456b29546BC5dBe10ab6a06ef6` 与 ChainlinkOracleV2 Factory `0x1ec408D4131686f727F3Fd6245CF85Bc5c9DAD70`。本采样只查询官方主合约地址日志，不请求其它合约，也未做任何链上RPC/交易调用。

按一级授权，经 `RpcPool.get_blockscout_pro_address_logs('optimism', MORPHO, page=..., return_meta=True)` 读取首页及最多3个游标页。每页50条，总计4次成功 Blockscout PRO 日志 GET。离线按 topic0 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41` 筛 canonical `Liquidate`：4页均为0，故没有继续分页或调用单笔 transaction/logs/token-transfers/internal-transactions 资源。

4页覆盖区块 `157912524–157945929`，共200条、200个唯一 `(transaction_hash,index)`、97个不同 tx。每页均仍有下一页游标；没有因游标耗尽而声称历史完整。当前数据目录合计540,651 bytes，低于20 MiB上限。最新资料截点前Base近端 sampler 仍运行；Base PRO 首次地址页请求 `URLError_SSLEOFError` 的既有失败原样记录，依R009不再试 Base PRO。

### 请求与原始数据

所有四次请求均由共享RpcPool发出并进入外置 canonical ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`：

| OP PRO 页 | request ID | attempt ID | 条数 | canonical Liquidate | ledger观测 credits_remaining |
|---:|---|---|---:|---:|---:|
| 1 | `9507ad398fc8476bad93721c7c1ca604` | `db687415012e4b12bd3ecd15367da599` | 50 | 0 | 99030 |
| 2 | `c7a4c6f196a74cc2b826a94921edeca3` | `733bd694c98143aaac7bf8aee2c77d27` | 50 | 0 | 99000 |
| 3 | `4f9848cf028b4762b04741e820bbd2fc` | `e9c77e47163a45c48d326a2ddc7f0b84` | 50 | 0 | 98970 |
| 4 | `661d29e37e8f4feebf0778a32da02aeb` | `0537dc47148643df8ab9638dc6851360` | 50 | 0 | 98940 |

`credits_remaining` 是每次响应/账本的共享账户读数，其他任务可能并发；不将余额差分归因成仅本任务花费。原始页保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r008/raw/optimism_morpho_logs_page_01.json` 至 `optimism_morpho_logs_page_04.json`；对应元数据在 sibling `meta/` 下。逐页元数据保留游标、request/attempt IDs、原始大小、topic匹配和写前目录大小。

这份有限样本没有新清算交易或机会判定；它既不否定其它OP市场，也不扩展Base范围。现有 Base seed 现金流分析仍为候选代理毛差约139.025 USDC、扣整笔链费代理约138.944 USDC、最终归属/真实净利unknown；详见 `REPORT-T004.md` 与 `docs/base/T004_MORPHO_CENSUS_CN.md`。
