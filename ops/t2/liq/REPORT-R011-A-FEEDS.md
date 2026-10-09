[DONE] R011A 第三方 RH Feed 公开文档评估完成；父修正原交付断言，无服务连接。
- 执行器 agy flash-medium，冻结b4c0fc9e clean；父实际核19条HTTP200原body的bytes/SHA全部匹配，manifest SHA3844d908ae2fc7514c21578ac7129efe0bd305b52fda71d8671ecf6646057009。
| 维度 | BlockRazor RH标准/Ultra、Node/Direct | EIRA Pulse |
|---|---|---|
| 接入 | WS/WSS，Ohio主机us.robinhood-feeder.blockrazor.io；Node路径/ws/{authToken}、Ultra /ws/ultra/…、Direct /ws/direct/…、Direct Ultra /ws/direct/ultra/… | pulse.eiranodes.dev:8443，明文gRPC/HTTP2，robin.pulse.v1.Pulse；结构化交易/日志，不是Nitro原协议替换 |
| 免费额度 | RH Feed专属免费额度UNKNOWN | 2h邀请试用：1 gRPC流、1WS、1源IP；不是永久免费 |
| 报价 | 标准$80/unit/day或$800/unit/month；Ultra $200/day或$2000/month，Node/Direct对应条款 | Pro $2000/month；24h Pass $200、7d Pass $900；Starter $250/month不含Pulse；Dedicated起$8000/month；以USDG支付 |
| 宣称延迟 | 同环境逐块“最先源=0ms”相对口径、Ultra微秒级优化，无绝对零延迟保证 | 自报2026-10-05客户同机对比11674交易、82.7%首到、p99相对差0.35ms；RECEIVED/PROCESSED/CONFIRMED分层；非我方实测 |
| 连接数 | 通用pricing FAQ数据配额限定连接/跨区域共用；RH专属连接上限未另明确，UNKNOWN，不能套BSC/ETH Navigator套餐 | Pro/Pass 4gRPC流，其中RECEIVED仅1；4WS、200RPC/s；Trial仅1gRPC/1WS |
| IP白名单 | 文档说明URL token鉴权，未明确RH强制或免IP白名单，UNKNOWN | 注册1源IP白名单，无Pulse API token；Dedicated按约定 |
- EIRA免费Send属于发送产品（2rps/20k每日），不代表Pulse免费；本次不读key/不发Send请求。
- Nitro/交易流边界：Node feed保完整顺序；BR Direct优先最新块且拥塞可能跳过中间块；Pulse RECEIVED并非执行后pool logs，不能替代完整状态重建。
- BR primary：[标准Node](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed)、[Ultra](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed-ultra)、[Direct](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/direct-sequencer-feed)、[报价](https://docs.blockrazor.io/get-started/pricing)。
- EIRA primary：[Pulse](https://eiranodes.dev/docs/pulse)、[交易流](https://eiranodes.dev/robinhood-chain-transaction-feed)、[Nitro](https://eiranodes.dev/docs/robinhood-nitro-feed)、[价格](https://eiranodes.dev/pricing)、[限额](https://eiranodes.dev/docs/limits-and-errors)、[基准](https://eiranodes.dev/docs/benchmarks)。
- 原body不可变证据：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r011-feed-doc/ops/t2/liq/T001/r011-feed-doc-raw/；root索引T001/r011-feed-doc-manifest.json。
- 父修正：原表错误主机us-east-2.blockrazor.io→实际us.robinhood-feeder.blockrazor.io；“IP白名单否”缺明示改UNKNOWN；连接配额通用FAQ与RH专属未知分列。原稿保留T001/r011-feed-doc-AGY-original.md。
- 各价格/优势均provider文档截至2026-10-09，不购买、不付费、不注册IP、不建立feed/WS/gRPC/RPC连接；解封前feed继续禁用，不能当测量或C3放行。
