[NOT READY] G008 当前仅为公开 Orders API 观察采集器骨架；AMM 路由报价与循环内链上对账尚未实现，>=12h 长跑采集未准备就绪 (NOT READY)。

## 1. 任务范围与架构澄清
- **工作区与分支**：隔离工作树 `wt-gen-g008`，独立分支 `gen/g008-uniswapx`。
- **定位边界**：本提交仅交付**公开 Orders API 观察采集器骨架**、离线多输出解析与限速退避逻辑。
- **移除误导性报价与 PnL 假定**：
  - UniswapX 的 `OrderQuoter` (`0x00000000a3db63Df9078cBF3dF88B4CAdD5a7F58`) 仅用于订单解析/验证（resolves/validates order），**绝不提供 AMM 执行路由报价**。
  - Robinhood 链上白名单内的 `QuoterV2` 才是后续阶段唯一的 AMM 路径报价目标；该路由报价模块在当前采集骨架中**未实现 (NOT IMPLEMENTED)**，由上级统一推进。
  - 本次清理已完全移除 `CANONICAL_ORDER_QUOTER`、`QUOTE_SELECTOR`、所有虚拟 `gross=0.0` 路径及将 UNKNOWN 当作报价覆盖的宣称；定义了明确标明无报价证据的窄接口 `RouteQuoteEvidence`。
- **链上成交核验与长跑状态声明**：
  - 提供了离线辅助函数 `reconcile_fill_evidence`，严格依据 BaseReactor `Fill` 事件、干净地址填充和 Nonce 拒绝假归因；但**循环内的实时链上成交/回执核验尚未实现 (NOT IMPLEMENTED IN LOOP)**。
  - 因此，**>=12 小时长跑采集尚未准备就绪 (NOT READY)**，无任何后台采集进程，不宣称完成采集或真实成交归因。

## 2. 关键设计与离线测试验证
- **API 速率控制与 429 退避**：单调时钟令牌桶严格限制 `<= 4.0 rps`；遭遇 HTTP 429 立即根据官方 Filler FAQ 停止轮询冷却，禁止重试避免延长 5 分钟滑动窗口。
- **多输出腿无损解析**：逐腿独立保留 `token`、`amount`、`recipient`、`startAmount`、`endAmount`，严禁跨币种混同求和。
- **独占与开放窗口**：依据区块高度与 `decayStartBlock` 区分独占与开放期，无独占者订单直接入开放期，信息缺失时显式标记 `UNKNOWN`。
- **离线测试全覆盖**：16 项定向离线测试全部通过（耗时 0.40s），包含多输出腿隔离、窗口切换、防伪成交判定、令牌桶与 429 退避、未实现报价声明以及外部事件落盘。杜绝任何网络调用。

## 3. 已知未完成事项 (Known Incompleteness)
1. **AMM 路由报价模块 (QuoterV2)**：尚未接入。后续由上级在白名单 `QuoterV2` 上实现真正的 AMM 路由报价与预言机比价。
2. **循环内链上回执对账 (In-loop Fill Reconciliation)**：尚未集成进采集轮询主循环。后续需在发现订单或状态变更时异步检索链上 BaseReactor 日志。
3. **>=12h 长跑采集**：由于上述核心模块尚未接入，长跑处于 NOT READY 状态，待后续模块就绪并获审批后方可执行。
