# G-008 Robinhood Chain UniswapX 开放订单采集与报价研究规范

## 1. 范围与方法
- **定位**：针对 Robinhood Chain (chainId 4663) UniswapX Dutch_V3 订单的只读采集与报价评估工具。
- **采集方案**：通过公开订单 API（`<= 4.0 rps`，基于 `time.monotonic()` 严格令牌桶）轮询未结订单，杜绝私有凭据与非官方流。
- **报价方案**：共用现有 RH HTTP RPC 池与 pacing.db（单端 `<= 2.0 rps`），通过白名单只读 `eth_call` 调用官方 OrderQuoter。
- **防伪核验**：API `filled` 仅记录为 API 观察值；真实成交必须独立由链上 Reactor `Fill` 事件日志证明。

## 2. 官方来源链接
- 官方部署规范：`https://developers.uniswap.org/docs/liquidity/uniswapx/deployments#robinhood-chain`
- 官方 Filler FAQ：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq`
- 官方 Dutch V3 拍卖指南：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains`
- 官方 Orders API Swagger：`https://api.uniswap.org/v2/uniswapx/docs`

## 3. 部署合约基准
- `V3DutchOrderReactor`: `0x000000007A1C8e570011EeDF86A2A35593013cBA`
- `OrderQuoter`: `0x00000000a3db63Df9078cBF3dF88B4CAdD5a7F58`
- `Permit2`: `0x000000000022D473030F116dDEE9F6B43aC78BA3`

## 4. 关键规则与未知项显式保留
- **429 退避策略**：遭遇 HTTP 429 立即依据官方 FAQ 停止轮询冷却，禁止重试延长 5 分钟滑动窗口。
- **多输出腿模型**：每条输出腿（Token、数量、接收方）独立入库，严禁异种代币无折算求和。
- **独占与开放窗口**：依据区块高度与 `decayStartBlock` 严格切分，无独占 Filler 订单直接入开放期。
- **未知成本传播**：缺少报价返回、预言机价格或 gas 时，收益严格保持 `UNKNOWN`，严禁从毛利臆断净利。
- **研究状态声明**：当前仅交付采集代码与离线测试验证，尚未启动 12 小时采集，无任何主观臆造数据。
