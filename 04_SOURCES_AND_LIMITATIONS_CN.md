# 外部来源与证据范围

核验日期：2026-09-21。文档中 Sxx 对应下表。所有工程阈值、预算分配、硬件建议、研究步骤均为本次设计；不是来源声称已达成的市场收益或性能。

## S01 · RH Connecting
来源：`https://docs.robinhood.com/chain/connecting/`
用途/限制：主网身份、官方Feed/RPC、Alchemy入口；公共端点限制。

## S02 · RH About
来源：`https://docs.robinhood.com/chain/`
用途/限制：FCFS排序与生态入口；不是协议地址及可组合性证明。

## S03 · Arbitrum Read Sequencer Feed
来源：`https://docs.arbitrum.io/run-arbitrum-node/sequencer/read-sequencer-feed`
用途/限制：当前标准Feed、消息结构、解析函数、L1字段；RH实现需另测。

## S04 · Alchemy Pricing
来源：`https://www.alchemy.com/pricing`
用途/限制：30M免费CU、当前500CU/s、PAYG $0.525/M CU；实际账号为准。

## S05 · Alchemy Free Tier details (updated 2026-08-25)
来源：`https://support.alchemy.com/articles/5827006872-what-is-included-in-the-free-tier`
用途/限制：新版支持页500CU/s及账户共享额度。

## S06 · Alchemy Pricing Plans reference
来源：`https://www.alchemy.com/docs/reference/pricing-plans`
用途/限制：部分参考页仍写300CU/s，不把文档不一致隐藏。

## S07 · Alchemy Compute Unit Costs
来源：`https://www.alchemy.com/docs/reference/compute-unit-costs`
用途/限制：方法CU/CUP、batch、普通EVM订阅字节计费；单价需开跑前冻结。

## S08 · Alchemy RH eth_getLogs
来源：`https://www.alchemy.com/docs/chains/robinhood-chain/robinhood-chain-api-endpoints/eth-get-logs`
用途/限制：免费最多10块、PAYG范围限制和响应上限。

## S09 · RH Gas & Fees
来源：`https://docs.robinhood.com/chain/gas-and-fees/`
用途/限制：L2执行与L1数据費以及标准估计包含两者。

## S10 · RH Differences from Ethereum
来源：`https://docs.robinhood.com/chain/differences-from-ethereum/`
用途/限制：L1/L2块号、Arbitrum预编译、软硬确认与排序区别。

## S11 · Uniswap deployment registry
来源：`https://developers.uniswap.org/deployments.json`
用途/限制：机器可读官方地址来源；需按4663筛选、保存快照、eth_getCode验证。

## S12 · RH Terms of Service
来源：`https://docs.robinhood.com/chain/terms-of-service/`
用途/限制：官方公共RPC不保证连续可用、完整度或高吞吐。

## S13 · Fables official site
来源：`https://www.fables.fi/`
用途/限制：页面自述hook-native Uniswap v4；本次动态文档正文未完整解析，未验证所有Hook。

## S14 · Ramses official docs
来源：`https://www.ramses.xyz/docs`
用途/限制：池模型/动态费用/部署文档入口；本次未验证全部RH部署。

## S15 · RH full node guide
来源：`https://docs.robinhood.com/chain/run-a-full-node/`
用途/限制：全节点硬件、L1 execution/beacon依赖；不同于本探测器环境。

## S16 · Uniswap V3 pool source
来源：`https://github.com/Uniswap/v3-core/blob/main/contracts/UniswapV3Pool.sol`
用途/限制：实现时固定版本核对池状态/事件；不是本包附带代码。

## S17 · Uniswap V4 deployments
来源：`https://developers.uniswap.org/docs/protocols/v4/deployments`
用途/限制：部署按链不同、指向统一registry。

## 用户项目材料
本对话已提供 AMM LP MVP/升级版PRD与模块化任务包。它们支持复用数据、状态、仿真、账本等架构思路，但不能证明当前仓库实现状态；旧文档中的交易执行、签名、默认费用和传统区间策略不自动继承。本次没有修改这些原件。

## 未执行的验证
未使用用户API密钥；未测成都或大阪机器；未启动Feed长期采集；未核实Fables/RamsesX全部主网部署与Hook；未产生池级收益曲线；未运行7日观察。v1.0 文件包只包含规格、模板和离线预算计算工具；v1.1 新增源码骨架与面板，完成程度见 07_IMPLEMENTATION_STATUS_CN.md。


# v1.1 外部核验与更正（2026-09-21）

下列为本次新增外部核验；不是对旧材料全部事实重新背书。当前账户、额度、主机、RH数据均未读取。

## S18 · Alchemy current CU costs

来源：`https://www.alchemy.com/docs/reference/compute-unit-costs`

用途/边界：Ordinary EVM subscriptions 0.04 CU/byte; distinguish RPC and throughput unit tables.

## S19 · Alchemy current free tier

来源：`https://support.alchemy.com/articles/5827006872-what-is-included-in-the-free-tier`

用途/边界：30M monthly account-wide; documents differ on throughput scope, account dashboard/probes govern.

## S20 · Alchemy throughput

来源：`https://www.alchemy.com/docs/reference/throughput`

用途/边界：Account-level shared throughput; respect 429 and rolling windows.

## S21 · dRPC free limits

来源：`https://drpc.org/docs/howitworks/ratelimiting`

用途/边界：210M CU/30 days; per-IP limits, 2s timeout, 10k logs, batch 3, networks may differ.

## S22 · dRPC method availability

来源：`https://blog.drpc.org/upcoming-changes-to-drpcs-free-plan-effective-june-1-2025/`

用途/边界：Free trace/debug/filter excluded; multiple API keys do not establish multiple allocations.

## S23 · Quicknode RH product

来源：`https://www.quicknode.com/chains/robinhood`

用途/边界：RH free entry documented; actual quota/history/features need account preflight.

## S24 · Chainstack pricing

来源：`https://chainstack.com/pricing/`

用途/边界：Generic product table only; RH free capability NOT verified in this package.

## S25 · EIP-1898

来源：`https://eips.ethereum.org/EIPS/eip-1898`

用途/边界：Fixed blockHash and requireCanonical RPC semantics; not independent consensus proof.

## S26 · SQLite WAL

来源：`https://www.sqlite.org/wal.html`

用途/边界：WAL local-host constraints and WAL-reset fix in 3.51.3+ / named backports.

## S27 · Axum API baseline

来源：`https://docs.rs/axum/0.8.9/axum/`

用途/边界：Web server source API reference; does not establish compilation of this scaffold.

## S28 · SQLx API baseline

来源：`https://docs.rs/sqlx/0.8.6/sqlx/`

用途/边界：Async SQLite pool/migrations API; linked SQLite still needs safety version check.

## S29 · Tokio

来源：`https://docs.rs/tokio/latest/tokio/`

用途/边界：Async tasks, bounded channels and blocking-worker separation.

## S30 · RH official connection

来源：`https://docs.robinhood.com/chain/connecting/`

用途/边界：Chain ID 4663; named official endpoints; not a guarantee of free full-market coverage.

## S31 · Alchemy RH logs

来源：`https://www.alchemy.com/docs/chains/robinhood-chain/robinhood-chain-api-endpoints/eth-get-logs`

用途/边界：RH free log window 10 blocks; rules are provider-specific.

## 交付环境限制

未安装rustc/cargo；工具链下载因网络不可用未成功；因此Rust编译、clippy、Rust单元测试、安全审计为NOT_RUN。Python离线结构/SQL测试和网页浏览器测试在PACKAGE_VALIDATION.json分别列明。原v1.0文件hash保留在CHANGELOG与清单中。
