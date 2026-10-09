# G-008 RH UniswapX Dutch_V3 只读研究

## 范围与限制
- Robinhood Chain `chainId=4663`；只读公开 Orders API 与 allowlist QuoterV2/RPC；不含钱包、签名、交易、生产部署。
- API 官方规则：最多 4 req/s；429 期间停止请求直至解除，重复请求会延长限制。[Filler FAQ](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)
- RH 支持 Dutch_V3；订单字段/状态以官方服务 schema 为准。[Filling overview](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/overview) · [API schema](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)
- 公开 API 样本：早先 open-filter 返回空；无状态查询返回 3 个 filled；后续一次 `open&limit=1` 返回一个真实开放订单。前 3 个 fill 均 `fillBlock < decayStartBlock`，归类 exclusive，不进入公开竞争分母。

## 证据方法
- 响应原始字节、状态码、UTC、SHA256 与观察事件关联，均写外置 `onchain-research-data/gen/g008/`；分页字段未从当前 API schema/探测确认，不声称覆盖分页。
- 发现与已知哈希轮询分别限速；总 API 上限 4 req/s。有效覆盖只累计间隔不超过 10 秒的成功观察点之间的 wall-clock；429、错误、超间隔显式记为不可用。无效/naive/past deadline 在网络调用前拒绝。
- Dutch_V3 曲线按相对区块与 cosigner overrides 用整数规则解析；非零 base-fee adjustments 无证据时 UNKNOWN。[V3 reactor](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/V3DutchOrderReactor.sol) · [decay library](https://github.com/Uniswap/UniswapX/blob/main/src/lib/NonlinearDutchDecayLib.sol)
- 仅当 `orderStatus=open` 且 `exclusiveFiller=0` 或固定报价区块 `>=decayStartBlock` 才算 public-open 报价；exclusive/字段缺失且未过 start block 均不报价。
- Route 枚举限定 T007b watchlist + verified pool whitelist + allowlisted V3 factory；native ETH/WETH按1:1 raw单位归一，但 wrap/unwrap执行成本 UNKNOWN。best 仅表示成功路线子集最小输入，不保证失败路线更差或全网最优。
- 多输出按同 token/recipient raw obligation 聚合，不跨币种求和。同 input token 输出 raw 直接扣除；不同腿共享池时组合成本 UNKNOWN。`gross_input_raw` 是 input obligation 减直接输出及每腿成功候选最小成本的 `ROUTE_MODEL_ONLY` 值，可能为负；失败候选可能更优。Gas、税、回调和转账成本未知，net/realized PnL 始终 UNKNOWN。RPC QuoterV2 固定当前区块报价，不是成交前历史报价。
- Hook 回调仅将语义版本加入容量有限的外置队列；独立 worker 做 RPC，producer 不等待 route/receipt。相同语义去重，filled/cancelled/expired 不重复查；queue full 与未排空写 `UNKNOWN`。记录 API observation、worker报价起止/延迟与 pinned block。
- Fill需唯一匹配 BaseReactor receipt。允许 `eth_getBlockByNumber` 读取 receipt 对应 block header；指定历史高度只走 archive-capable endpoint，Alchemy能力仍 UNKNOWN。无法读到header时独立 timestamp 保持 UNKNOWN。
- API `FILLED` 不等于 Fill 证明；仅唯一匹配 BaseReactor `Fill` receipt 可认定实际 filler。[BaseReactor](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/BaseReactor.sol) · [events](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/ReactorEvents.sol)

## 当前结果与状态
- 真实 open 样本：5 条候选、1 条成功；best successful-route input raw曾为 `532087713563998864668833`；当前 hook记录 negative `gross_input_raw`（仅route model），净利 UNKNOWN。
- 真实 filled 样本经 hook + receipt：`PROVEN_ONCHAIN`，receipt block `84182068`，filler 与 exclusive filler 相符。独立只读 block-header probe 与 API fillTimestamp 同为 `2026-10-09T13:11:49Z`；失败/暂不可读时 hook仍保留 UNKNOWN。
- 7 条历史候选样本曾 4 成功/3 失败；best 只限成功子集。离线验证 77 tests pass。
- 12 小时采集尚未启动；有效时长不足 12 小时或有超限 gap 时不得称完成。待上级 review 后按明确 UTC deadline 有界运行；中断则保留 raw 并报告补采。
