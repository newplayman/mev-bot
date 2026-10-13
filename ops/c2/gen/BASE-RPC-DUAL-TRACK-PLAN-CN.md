# Base RPC 双轨切换方案（2026-10-13T19:53Z；只出方案）

用户已批≤$20/月；开户、付款、提供商控制台设置由用户完成。未开户、未接入付费端点、未动生产或冻结S1 manifest；key2保持禁用。

| 轨道 | 用途 | 切换与退出 |
|---|---|---|
| 免费常态 | 现publicnode/drpc近端读取；优先核Base官方Flashblocks免费WS能力 | 不改变现≤1rps/429暂停600s/physical预算。免费失败写原始原因，禁止在被ban端点重试轰炸 |
| 有限付费 | 首选Alchemy PAYG独立Base项目/预算隔离，供必要state/receipt/日志读取 | 仅免费端点报错或存在已实测HF<1.03仓位时进入；条件消失且免费探测正常后退出，具体滞回由实现spec定；按逻辑请求去重，失败也计CU/attempt，不重置账本 |

提供商侧：Alchemy官方说明Billing Settings的Usage Limit可按美元或CU设置，达限自动停服务且不超过上限；另有用量告警。建议用户先设美元硬上限$18（为税/汇率等留$2；若全额仍超$20则下调）、$10/$15告警，再重新打开面板确认保存；全账户其他项目不能挤占或另收费。不能用“付款触发阈值”当硬限额。依据[Alchemy PAYG官方说明](https://support.alchemy.com/articles/2300474614-understanding-alchemy-s-pay-as-you-go-billing-model)。

接入前必须交：控制台已保存硬限额/告警的脱敏证据、计费周期/币种/税费与其他产品全计入确认、只读Base能力与逐方法CU价格表。本地月账留重启持久，达到保守本地$18即停付费；用量UNKNOWN或提供商不能证明硬限额→不启用。无法满足完整请求预算时UNKNOWN并保存cursor/gaps；免费不可用不记0事件。不得自动升级套餐/加充值/另建key绕限额。

免费WS核实：官方列raw wss://mainnet.flashblocks.base.org/ws，但标明仅node operator；应用应走Flashblocks-aware provider的pendingLogs/newFlashblockTransactions/newFlashblocks。最新schema移除了metadata.receipts，不能靠旧字段解析transmit；生产路线需先证明免费provider订阅输出带真实transmit日志与flashblock锚，raw流仅作为独立只读能力评估，不承诺可直接顶替当前observer。依据[Base Flashblocks API官方说明](https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview)。

只读验证分期：本地真实录制fixture（断线、重连、去重、reorg、408拆包、429暂停、月预算拒绝）；用户开户且硬限额核验后另立小额只读能力预算，验证Base chainId/近端state/receipt/filtered订阅与transmit；按真实方法CU测预计月费，流失联则UNKNOWN不切假实时。接入实现/observer重启须对应批准，S1 sender变更只在冒烟完成后走t2-c112。

B.0-2落地排队：真实冒烟收尾后取早退revert实际费用（含L1 fee），minProfit=max($0.50,20×实测失败成本)；bid≤预期净利40%取消$1.50；监控241而执行逐币审批不扩。独立复核+golden fixture+真实最小交易的内容验证替代机械65min；版本SHA绑定保留。P7无名义cap，日$50=$20+$30/累计亏$10/余额$40保持；真钱启用仍用户LIVE信封授权。


2026-10-13T20:32Z 补核：官方当前文档明确raw WS给node operator，应用应接provider订阅；列出raw URL不等于承诺免费可用、无认证或生产SLA。本轮未实际连WS，故“官方免费WS可直接用于生产”状态UNKNOWN，只把能力验证排队；不采纳二手“官方WS不免费公开”作已核事实。[官方API说明](https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview)

Denim迁移登记：官方表Sepolia Scheduled 2026-10-21、Mainnet Planning November 2026无具体日；将以200ms规范块/秒5块取代Flashblocks。现在不改S1 R5的15块确认/2s轮询或observer；10/21之后先只读Sepolia评估块语义、transmit日志/receipt/reorg、费用/出价和P7落位，再由一级决定主网迁移，未经主网上线不能把5块/秒当当前参数。[官方Denim说明](https://docs.base.org/upgrades/denim/overview)

2026-10-13T21:18Z 首WS诊断二级验收：raw mainnet/sepolia各83帧/约16s免费握手成功、原SHA已核；base.org两个WS端点405。原binary为Brotli，首三级未解码，二级首frame实际解出index/base.timestamp/metadata.block_number/diff.transactions；全帧与真实transmit尚待离线R2。只说明当前诊断连接能接收，不将raw nodeoperator流作为生产应用入口；其他免费Flashblocks-aware provider可用性UNKNOWN，不限死Alchemy。付费切换保持“免费报错 OR HF<1.03”，不采用首报告AND。[官方流用途及字段](https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview)

2026-10-13T21:40:20Z 第二轮离线解析已独立重放：166完整Brotli帧、1430raw交易RLP/Keccak调用锚可得，记录无receipts/logs；没有逐帧recvUTC/canonical/提前量证明。其他provider免费档UNKNOWN；不把raw可读转成生产直连或付费接入批准，原trigger OR及硬cap条件不变。
