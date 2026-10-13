# 三链交易排序与数据流机制核实（核实日期 2026-10-14）

## 0. 范围与方法

- 方法：只读网页（WebSearch / WebFetch）。未连接任何 RPC，未发送交易，未注册任何账户，未 git commit。
- 来源分级：官方来源（offchainlabs / arbitrum.io / arbitrum.foundation 论坛 / docs.robinhood.com / docs.base.org / mainnet.base.org 等）作为依据；第三方媒体与服务商博客仅作线索，表中会标注"二手"。
- 可靠性说明：页面内容经工具抽取后转述；关键数字用第二次抓取交叉核对，但未人工逐字复核。"页面未标注"表示该页面没有日期字段，无法确定来源日期。
- 引用规则：为遵守版权约束，本文全部以中文转述官方内容，不做英文原文引用，来源以 URL 标注。
- 状态取值：已核实 / 部分 / UNKNOWN。

## 1. 机制表

| 链 | 排序规则 | 数据流语义（feed / 子块） | 出块 / 子块节奏 | 费用机制 | 提交接口 | 来源 URL | 来源日期 | 核实日期 | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| Arbitrum One · Timeboost（旧机制；官方文档仍标 alpha） | 拍卖取得"快速通道"控制权的一方，其交易优先；在有快速通道控制者的轮次内，非快速通道交易被人为延迟（官方默认 200 ms） | 官方文档未描述独立 feed；快速通道与普通交易在 sequencer 内处理 | 轮次默认 60 秒；轮次前默认 15 秒停止接收出价；区块默认 250 ms，不因 Timeboost 改变 | 快速通道拍卖（密封出价）收入；收益分配见 AIP（97% DAO / 3% Developer Guild） | 出价经 auctioneer_submitBid；快速通道交易的发送方法官方页未写明 | https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/timeboost | 页面未标注；页面关键日期 2025-04-17（One / Nova） | 2026-10-14 | 部分（机制已核实；"是否仍在 One 上运行"未核实，页面可能过时） |
| Arbitrum One · PGA + Fast Feed（官方 AIP 提案；上链执行未证实） | 按每笔交易的优先费排序，并列按到达时间；防饥饿规则给等待中的交易加成（来自 AIP，草案参数可能已改） | PGA 文档本身不定义 feed。Fast Feed（AIP 提案）为付费、需鉴权的 WebSocket 流，在 sequencer 排序之后、整块构建之前推送已排序交易，仅 Arbitrum One；订阅方只能看、不能改序 | 每块 250 ms；每块 2 轮，每轮 125 ms（官方 PGA 文档示例配置） | 交易优先费；收费开关由 ArbOwner setCollectTips 或 TipsCollectionToggler 合约开启（官方 PGA 文档）；收益 97% DAO / 3% Developer Guild（AIP）；Fast Feed 按 API key 订阅付费（AIP 提案，支付资产与定价参数见 AIP） | 用户提交方法官方 PGA 页未写（推测为标准交易加优先费，未核实）；Fast Feed 需 API key 鉴权 | 官方：https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/pga ；https://forum.arbitrum.foundation/t/constitutional-aip-transition-arbitrum-one-ordering-policy-to-priority-gas-auctions-pga/30942 ；https://forum.arbitrum.foundation/t/constitutional-aip-fast-feed/31003 ；https://forum.arbitrum.foundation/t/22-june-2026-roundup-of-active-upcoming-votes/31009 ；https://forum.arbitrum.foundation/t/7-july-2026-roundup-of-active-upcoming-votes/31043 ；链上投票页 https://alt.gov.arbitrum.foundation/proposal/104933844856336554027758452704713321330340501652892001249184191934279866979282?govId=eip155:42161:0xf07DeD9dC292157749B6Fd268E37DF6EA38395B9（本次抓取未加载出内容） | AIP 2026-06-03（更新至 2026-08-17）；Fast Feed AIP 2026-06-19（更新至 2026-08-18）；PGA 文档页无日期 | 2026-10-14 | 部分（提案与机制已核实；上链执行、生效日期、Nova 结果 UNKNOWN） |
| Robinhood Chain 主网 | 先到先服务（FCFS）：按到达 sequencer 的时间排序；官方 hub 页称付更高费用不能让交易插队 | 官方 sequencer feed（WebSocket）。主 feed：wss://feed.mainnet.chain.robinhood.com（页面称公开、尽力而为、无可用性保证）。延迟备份：wss://delayed-feed.mainnet.chain.robinhood.com（比主 feed 慢约 500 ms，页面称是降级时的受支持备选）。消息格式未查到 | 官方页未给出出块数值（只提到节点日志中的出块消息）。软确认亚秒级；批次通常数分钟内写入以太坊 L1；以太坊终局约 13 分钟（官方 transaction-finality 页）。"约 100 ms"的说法仅见第三方，未采用 | ETH 作 gas；单笔费用 = L2 执行费（gas 用量 × L2 gas 价）+ L1 数据费（随 calldata 与以太坊拥堵变化）；页面未给基础费公式，也未提优先费 / 小费机制 | 公共 RPC https://rpc.mainnet.chain.robinhood.com（官方页称有速率限制、不推荐生产）；生产推荐第三方（页面推荐 Alchemy，需 API key）。主网 chain ID 4663，测试网 46630 | https://docs.robinhood.com/chain ；https://docs.robinhood.com/chain/transaction-finality ；https://docs.robinhood.com/chain/run-a-full-node ；https://docs.robinhood.com/chain/gas-and-fees ；https://docs.robinhood.com/chain/connecting | 页面未标注 | 2026-10-14 | 部分（排序、feed、RPC、费用结构已核实；出块数值 UNKNOWN；"Orbit / Nitro 架构"与"单一 sequencer"仅见二手） |
| Base 主网 · Flashblocks（当前） | 按优先费排序（官方排序页表述为优先费加到达时间）。子块内按费用在"选中时"排序，动态 mempool 持续接收交易；已广播子块的顺序锁定，晚到的高费交易可能排在已提交的低费交易之后或下一子块 | 子块（flashblock）200 ms 增量。原始 WebSocket wss://mainnet.flashblocks.base.org/ws 官方称保留给基础设施节点间同步，应用不应直连；FAQ 明确 Base 不提供免费公共 WebSocket RPC，应经节点或服务商获取 | 子块 200 ms；每个 2 秒标准块由 10 个子块组成（官方 spec 与 overview）。子块 j 可用 gas 上限为总限额的 j/10（累积） | L2 执行费（EIP-1559 型基础费 + 优先费）+ L1 安全费（随 L1 活动变化）。官方费用页称 Base 主网最低基础费为 5,000,000 wei（0.005 gwei），页面无生效日期 | 公共 HTTP RPC https://mainnet.base.org（chain ID 8453）；交易提交端点 https://mainnet-sequencer.base.org（官方称仅用于发交易）；官方称公共端点仅 HTTP，不支持 eth_subscribe；Flashblocks 数据需经节点或服务商获取 | https://docs.base.org/specifications/flashblocks ；https://docs.base.org/base-chain/flashblocks/overview ；https://docs.base.org/base-chain/flashblocks/faq ；https://docs.base.org/base-chain/network-information/transaction-ordering ；https://docs.base.org/chain/fees ；https://docs.base.org/base-chain/quickstart/connecting-to-base ；https://docs.base.org/base-chain/api-reference/rpc-overview | 页面未标注；FAQ 称 Flashblocks 已上线，无上线日期 | 2026-10-14 | 已核实（子块机制与端点已核实；公共端点限速条款官方未查到，UNKNOWN） |
| Base · Denim（计划中；官方称将取代 Flashblocks） | 页面未讨论优先费与 mempool 排序；块内顺序为：L1 信息 deposit，再 BaseTime deposit，然后用户交易（官方 200 ms 页） | Denim 停止产出 Flashblocks，改为标准 canonical 块流与 RPC 流；每个 200 ms 块有独立 hash、state root、receipts。Flashblocks 到 canonical 的 API 映射（newFlashblocks 改 newHeads 等）见官方迁移页，本轮未直接抓取 | 每秒 5 个 canonical 块（即 200 ms 块）；时间戳仍为整秒，毫秒部分由 BaseTime deposit 提供 | 页面未讨论（UNKNOWN） | 页面称 200 ms 的 RPC 行为计划于 Denim，当前生产端点不可用；Vibenet 为实验部署，可能变动 | https://docs.base.org/upgrades/denim/overview ；https://docs.base.org/upgrades/denim/200ms-blocks ；https://docs.base.org/base-chain/flashblocks/faq | 页面未标注 | 2026-10-14 | 部分（计划与状态表已核实；激活日期为未来事件，UNKNOWN） |

### 1.1 表注

- Base Denim 状态表（官方 overview 页）：Sepolia 为 Scheduled，排期 2026-10-21；Mainnet 为 Planning，写作 2026-11（无具体日）。页面写作 "Sepolia" / "Mainnet"，结合上下文应指 Base Sepolia / Base Mainnet。一条第三方摘要写 "Planning for October 2026"，与官方表不一致，以官方表为准，且仍需以官网后续更新为准。
- Base Flashblocks FAQ 称计划在即将到来的 Denim 硬分叉中弃用 Flashblocks，且该计划"未最终确定"。
- Robinhood 的 "Arbitrum Orbit / Nitro 架构" 与 "单一 sequencer" 两条仅见第三方（Chainstack、BlockRazor、OrdoFi 等），官方抓取页未确认，表中不作为已核实事实。

## 2. Arbitrum：Timeboost 是否已被取代

**结论：未证实**（既不是已证实，也不是证伪）。

支持"Timeboost 被取代"的官方证据：

1. 2026-06-03 发布的宪章 AIP（发起方为 Offchain Labs）提议：停用 Arbitrum One 与 Nova 的 Timeboost 快速通道拍卖，启用 PGA 与优先费收费（论坛帖，更新至 2026-08-17）。
2. 2026-06-19 发布的 Fast Feed AIP，其 2026-08-17 / 08-18 更新称 Fast Feed 已与 PGA AIP 合并为"单一宪章链上投票"，最新页面内容显示该投票仍在进行，未给出结果或执行日期。
3. 官方 PGA 文档页存在，把 PGA 描述为运营方可选启用的排序策略，按运营方自行决定的时间表采用；页面未声明 Arbitrum One 已启用。
4. 官方投票汇总（2026-06-22、2026-07-07）中，PGA 与 Fast Feed 均列在 "Temperature Checks"（临时投票）下，未见链上投票结果条目。

反对或未证实的部分：

1. 未找到官方链上投票结果。链上投票页（alt.gov.arbitrum.foundation）为前端渲染，本次只拿到页面标题，状态、票数、执行信息均未取得。链上执行状态：UNKNOWN。
2. 未找到官方"PGA 已于某日在 Arbitrum One 上线"的公告或博客。
3. 官方 Timeboost 文档页仍标 alpha、关键日期为 2025-04-17，页面未提及废止或取代；该页很可能已过时，但不能据此断定其已废止。
4. 二手报道中，CryptoBriefing（文章日期 2026-09-24）称 9 月 24 日上线，但未引用任何官方来源，并称 6 月链上投票"以压倒性多数通过"，与上述官方页面"投票仍在进行"的表述冲突。Coinfomania 称 9 月 25 日上线。两家日期不一致，且均未被官方页面佐证。
5. 外部评审的 "2026-09-24 由 PGA + Fast Feed 取代" 只能追溯到上述二手报道；"取代方向"有官方提案支持，"取代已发生"与具体日期无官方证据。
6. Nova：AIP 提议停用 Nova 的 Timeboost，但 PGA 是否在 Nova 启用未确定，Nova 结果 UNKNOWN。

### 2.1 对我方旧结论的修正建议

- 旧结论："Arbitrum 因 Timeboost 放弃（强证据）"。
- 按官方证据，"强证据"不成立：目前只能证明官方已提议以 PGA 取代 Timeboost，不能证明已执行、也无法确认 2026-09-24 这一日期。
- 建议改为："Arbitrum One 的 Timeboost 已被官方提议以 PGA + Fast Feed 取代（2026-06 AIP）；上链执行与生效日期未证实。状态：未验证、暂不投入。"
- 升级为"已放弃 / 已取代"的条件：找到官方链上投票 executed 状态（alt.gov 或其他官方治理面），或 Arbitrum 官方公告，或链上可观测的 PGA 执行证据（后者需要用户授权的只读查询，本次未做）。

## 3. 未查到 / UNKNOWN 清单

- Robinhood：出块数值、feed 消息格式与字段、费用公式、优先费机制（官方页未写）、主网 chain ID 之外的端点细节。
- Base：公共端点限速条款（官方连接页与 RPC 概览页均未写）；Denim 迁移页的 API 映射（未直接抓取）；Denim 激活是否按期进行（未来事件）。
- Arbitrum：链上投票结果与执行日期；PGA 在 Nova 的状态；Fast Feed 的最终参数与实际上线情况；用户侧提交 PGA 交易的具体 RPC 方法。

## 4. 查过的页面（本轮抓取）

官方：
- https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/timeboost
- https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/pga
- https://forum.arbitrum.foundation/t/constitutional-aip-transition-arbitrum-one-ordering-policy-to-priority-gas-auctions-pga/30942
- https://forum.arbitrum.foundation/t/constitutional-aip-fast-feed/31003
- https://forum.arbitrum.foundation/t/22-june-2026-roundup-of-active-upcoming-votes/31009
- https://forum.arbitrum.foundation/t/7-july-2026-roundup-of-active-upcoming-votes/31043
- https://status.arbitrum.io/en-us/cmbie4qgd0022dq32vl19ds1j （2025-06-09 Timeboost 拍卖维护公告，不涉及取代）
- https://docs.robinhood.com/chain ；https://docs.robinhood.com/chain/transaction-finality ；https://docs.robinhood.com/chain/run-a-full-node ；https://docs.robinhood.com/chain/gas-and-fees ；https://docs.robinhood.com/chain/connecting
- https://docs.base.org/specifications/flashblocks ；https://docs.base.org/base-chain/flashblocks/overview ；https://docs.base.org/base-chain/flashblocks/faq ；https://docs.base.org/base-chain/network-information/transaction-ordering ；https://docs.base.org/chain/fees ；https://docs.base.org/base-chain/quickstart/connecting-to-base ；https://docs.base.org/base-chain/api-reference/rpc-overview ；https://docs.base.org/upgrades/denim/overview ；https://docs.base.org/upgrades/denim/200ms-blocks

二手（仅作线索，未作为依据）：
- https://cryptobriefing.com/arbitrum-priority-gas-auctions-replace-timeboost/
- https://coinfomania.com/arbitrum-launches-priority-gas-auctions-and-fast-feed-features/
- https://arxiv.org/abs/2509.22143 ；https://arxiv.org/abs/2603.20175 （Timeboost 实证研究，用于背景，不作为取代证据）
- Robinhood 与 Base 的第三方服务商文档（Chainstack、BlockRazor、OrdoFi、getblock、MadeOnSol、Dwellir 等）仅用于线索。
