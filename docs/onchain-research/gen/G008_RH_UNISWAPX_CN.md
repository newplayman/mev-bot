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
- 路由只在 T007b watchlist + verified pool whitelist + allowlisted Uniswap V3 factory 的有界候选集搜索；native ETH 以 WETH 1:1 单位询价，未模拟 unwrap/转账。best 仅表示成功子集最小输入，不保证失败路线更差或全网最优。
- 多输出按同 token/recipient raw obligation 聚合，不跨币种求和；共享池跨腿、税、gas 转换及执行成本未知时，成本/毛利/净利不声称为正。RPC QuoterV2 读固定当前区块；不是成交前历史报价。
- API `FILLED` 不等于 Fill 证明；仅唯一匹配 BaseReactor `Fill` receipt 可认定实际 filler。[BaseReactor](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/BaseReactor.sol) · [events](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/ReactorEvents.sol)

## 当前结果与状态
- 真实 open 样本：5 条候选、1 条成功；best 成功路线输入 `532087713563998864668833` raw；gas token 与 net/gross profit 保持 UNKNOWN。
- 真实 filled 样本经 hook + receipt：`PROVEN_ONCHAIN`，receipt block `84182068`，filler 与 exclusive filler 相符；timestamp 标 `API_REPORTED`。
- 7 条历史候选样本曾 4 成功/3 失败；best 只限成功子集。离线验证 43 tests pass。
- 12 小时采集尚未启动；有效时长不足 12 小时或有超限 gap 时不得称完成。待上级 review 后按明确 UTC deadline 有界运行；中断则保留 raw 并报告补采。
