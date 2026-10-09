# G-008 Robinhood Chain UniswapX 开放订单采集研究规范

## 1. 定位与范围边界
- **当前定位**：仅为针对 Robinhood Chain (chainId 4663) UniswapX Dutch_V3 订单的**公开 Orders API 观察采集器骨架**（Public Orders API Observation Collector Skeleton）。
- **采集方案**：通过公开订单 API（`<= 4.0 rps`，基于 `time.monotonic()` 严格令牌桶）轮询未结订单，杜绝私钥、私有凭据与非官方流。
- **关键架构澄清与 AMM 路由报价边界 (NOT IMPLEMENTED)**：
  - UniswapX 的 `OrderQuoter` (`0x00000000a3db63Df9078cBF3dF88B4CAdD5a7F58`) 的作用仅是**解析与验证订单**（resolves/validates order），**绝不提供 AMM 执行路由报价**。
  - Robinhood 链上白名单内的 `QuoterV2` 才是后续阶段唯一的 AMM 路径报价目标；该路由报价模块在当前采集骨架中**未实现 (NOT IMPLEMENTED)**，由上级在后续工作阶段统一部署接入。
  - 本次清理已移除所有误导性 OrderQuoter 报价与假定 `gross=0.0` 逻辑，严禁捏造任何毛利或净利数值。
- **链上成交核验边界 (NOT IMPLEMENTED IN LOOP)**：
  - API 状态 `filled` 仅作为 API 端观察记录，不作为真实成交依据。
  - 代码提供了离线辅助函数 `reconcile_fill_evidence`，用于严格匹配链上 Reactor `Fill` 事件日志并拒绝脏 padding / 不匹配 Nonce；但**轮询主循环内的实时链上成交/回执对账尚未实现**，留待后续由上级接入。
- **运行就绪状态 (NOT READY)**：
  - 由于 AMM 路径报价与循环内链上回执对账尚未实现，**>=12 小时长跑采集未准备就绪 (NOT READY)**，绝对不可启动。

## 2. 官方来源链接
- 官方部署规范：`https://developers.uniswap.org/docs/liquidity/uniswapx/deployments#robinhood-chain`
- 官方 Filler FAQ：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq`
- 官方 Dutch V3 拍卖指南：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains`
- 官方 Orders API Swagger：`https://api.uniswap.org/v2/uniswapx/docs`

## 3. 部署合约基准
- `V3DutchOrderReactor`: `0x000000007A1C8e570011EeDF86A2A35593013cBA`
- `OrderQuoter` (仅用于订单验证/解析，非 AMM 报价): `0x00000000a3db63Df9078cBF3dF88B4CAdD5a7F58`
- `Permit2`: `0x000000000022D473030F116dDEE9F6B43aC78BA3`

## 4. 关键规则与保留机制
- **429 退避策略**：遭遇 HTTP 429 立即依据官方 FAQ 停止轮询并进入冷却，禁止在节流窗口期重试以免延长 5 分钟滑动限制窗口。
- **多输出腿模型**：每条输出腿（Token、数量、接收方）独立入库，严禁异种代币无折算求和。
- **独占与开放窗口**：依据区块高度与 `decayStartBlock` 严格切分，无独占 Filler 订单直接入开放期；缺少区块高度信息时显式标记 `UNKNOWN`。
- **禁止捏造报价与归因**：报价证据缺失时明确标记为缺失，不假定覆盖率；未获真实链上事件支持前绝不声称成交归因。
