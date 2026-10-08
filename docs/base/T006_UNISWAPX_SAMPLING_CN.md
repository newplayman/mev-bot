# T-006 UniswapX Base 开放 Dutch V3 订单被动采样

## 官方接口与边界

Uniswap 官方 filler FAQ 将 `GET https://api.uniswap.org/v2/orders` 定义为 filler 获取开放订单的接口，并说明 polling 无需 API key；建议不超过 4 RPS，超过限制返回 429，收到 429 应退避且不重试。T-006 采用 30 秒一次（远低于官方限制），仅GET读取，不报价、不填单、不签名或广播交易。

Base 的官方订单类型为 chainId `8453`、`Dutch_V3`。请求过滤条件：`orderStatus=open&chainId=8453&orderType=Dutch_V3&limit=50`。开放订单端点只返回按创建时间倒序的最新单页、最多50条，不能分页读取历史；多次采样用于观察订单首次可见、字段变化和消失。消失可能是成交、取消、过期或缓存/分页置换，须用接口状态字段或后续链上证据分类，不将一次消失当作成交。

官方公开 OpenAPI 的 Dutch V3 响应包含 `orderHash`、`orderStatus`、`createdAt`、`txHash`、`fillBlock`、`fillTimestamp`、`cosignerData.exclusiveFiller`、`cosignerData.decayStartBlock`、输入/输出金额曲线等字段。订单通常先有独占窗口，之后进入非独占 Dutch auction；也可能因未分配独占直接进入衰减。采样仅能记录订单服务公开字段及其观察时刻，订单首次被本采样器看见不是链上创建时间，也不能推导未采样区间中的精确可成交时刻。

## 采样计划

- 任务截止：2026-10-09T01:00:00Z；不设置 cron，不做无限自愈。
- 起始先发1–5个真实 GET 验证 host/path/query、匿名访问、响应schema与ledger落盘。未获 root 明确放行及 T-005 GET guard 可用前，不发请求。
- 确认后每30秒最多一次；全程最多800 GET、外置数据最多100 MB。公共链状态核验最多100次，仅经 RpcPool；Alchemy最多5次末级兜底。
- HTTP 403/429立即退避；连续3次失败停止并封存断点。对未知网络/服务错误按相同失败计数处理，不跳过时间窗伪造完整覆盖。
- 每次保存原始响应到 `base-research-data/T-006/raw/`，并把UTC采样时刻、query、请求结果、request_id/attempt_id、响应hash、订单数、字节数写入 `meta/`。采样开始/结束、轮询间隙、失败和截断记录到 `gaps/`。敏感字段不得打印；URL只记录host/path与已脱敏query。
- 以 `orderHash` 对齐响应，记录订单首次可见、每次参数/状态差分、首次缺失、`exclusiveFiller`、`decayStartBlock`、金额曲线、`txHash`、`fillBlock`、`fillTimestamp`。缺失订单仅在再次查询确认终态或用公共RpcPool核验后归类；不完整响应保持 unknown。
- 只对有限订单用公共链读取校验公开终态/成交交易，限制总计100次并复用已有缓存。若必须调用Alchemy，限5次且仅在公共池不可用时。

## 解释指标

- 订单捕获：不同 `orderHash` 数、跨样本持续可见数、首次/末次观察与样本窗口。
- 独占与开放：有/无 `exclusiveFiller` 的订单数；以 `decayStartBlock`、Base block时间和独占字段观察开放阶段，不把字段缺失按0处理。
- 衰减：按Dutch V3曲线参数和观察到的Base区块/时间重算订单输入/输出边界；分别报告API缓存观察时间与链上估算时间，字段缺失或跨块不确定时标 unknown。
- 成交者与时点：优先使用订单API `txHash`/`fillBlock`/`fillTimestamp`，再经公共RpcPool检查receipt的实际执行者与区块时间；无法核实则unknown。
- 采样缺口：按计划采样点与真实样本时间戳列出中断；本接口单页且最多50条，不能把未见订单当作没有订单。

## 官方来源

- [Filler FAQ：匿名开放订单poll、限速与429处理](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)
- [Fillers Overview：Base chainId/orderType、最新50单、开放阶段](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/overview)
- [UniswapX OpenAPI：GET /orders schema](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)
- [Base Dutch V3 reactor deployments](https://github.com/Uniswap/UniswapX/blob/main/deployments.md)

## 链上 Fill 事件有限核验（2026-10-08）

UniswapX 官方 `ReactorEvents.sol` 定义 `Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce)`；Base Dutch V3 reactor 为 `0x000000008a8330B5d1F43A62Bf4C673A49f27ba0`。针对当时观察到的6个 `orderHash`，用 RpcPool 做了窄窗单合约 `eth_getLogs` 尝试。首个实际请求因本地hex范围构造错误落在52301320–52301383且返回403，明确标为无效scope；之后覆盖订单起点的候选范围52347000–52347999在 `base_tenderly` 返回 `transport_URLError`（request `de59dd97afca4a8d93d041f165af09e8` / attempt `c2d6aaa50953459585b53079ccb4c029`），未取得日志。该候选窗的上界没有固定到实测头块（此前观察head为52347315），不得视为有效完整历史窗；后续窗口须用实际头块作上界。该结果不构成“没有成交”的证据。订单从最新open页消失仍只标为终态unknown；本轮停止额外重试。原始尝试、topic、窗口和观察hash列表见外置 `T-006/raw/fill_event_crosscheck_20261008.json`，公共请求均记录在共享RpcPool ledger。
