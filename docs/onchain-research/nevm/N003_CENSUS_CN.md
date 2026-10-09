# N-003 六链会计汇总（逐链待二级验收稿）

N-006：各链会计并行接续。下表执行器结果均为待二级抽查；未经三笔原始金额/主体复核不能称最终净利或闸门结论。UNKNOWN 不填0。G1–G4由一级裁决。

| 链 | 窗口 | 抽样 | 严格成功 | 合格账户失败 | 已价毛利USD | 费/小费/失败成本USD | 已价净利USD | USD/天及95%CI | 未价笔数 | 签名者数 | 自有程序聚类数 | top1USD | top1笔数 | >=10USD/天聚类 | 单笔净利中位USD | 排序 | 数据成本 | 难度 | 验收状态 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SOL | 2026-10-08T16:29:26Z..2026-10-09T16:29:24Z (24h, slots 454598482..454925811) | 600/327330 (0.1833%, Horvitz-Thompson PSU=slot) | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | Gulf Stream pipeline + Local Priority Fees + Jito Auction (No global public mempool) | $0.00 (Public mainnet-beta official cluster) | HIGH (Parsed loadedAddresses, raw token balances, depth-tracked call stack, WSOL unwraps, Jito tips) | 待二级三笔抽查 |
| XRPL | 2026-10-08 16:27:42Z..2026-10-09 16:27:42Z (24h / 86400s, ledgers 107520192..107542549) | 1200 / 22358 ledgers (rate 5.3672%, seed 20261010, uniform PSU sample) | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN（执行器返回0及退化[0,0]，覆盖/机械证明仍未通过） | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | XRPL 账本共识验证 + 规范哈希排序（canonical order）；内置确定性排序，无优先费或私有 mempool 竞价拍卖 | $0 (完全使用官方免费公共端点 s2.ripple.com JSON-RPC) | MEDIUM (需解析 AffectedNodes 差分、RippleState low/high 方向反转、Offer/AMM 节点变动以及 AccountRoot XRP 余额变化) | 待二级三笔抽查 |
| SEI | 2026-10-09 10:38:52Z..16:38:51Z (6h / 21599s, blocks 236591359..236638834) | 100% full coverage (47476 blocks, 0 sampling bias) | UNKNOWN | UNKNOWN | UNKNOWN（T2c候选0.20989953） | UNKNOWN（T2c成功gas 0.08978041；失败/小费未知） | UNKNOWN（T2c成功减gas 0.12011913，6h） | UNKNOWN；T2c活动敏感度附录非总体/未来收益CI | UNKNOWN（T2c已价子集0） | UNKNOWN（T2c 10 EOA） | UNKNOWN (观测到10个EOA交互3个顶层合约地址，合约所有权归属UNKNOWN) | 70.33896% (仅限T2c成功交易/地址组，非全量净利份额) | 47.916667% (23/48, 仅限T2c成功交易) | UNKNOWN（T2c交互地址组按6h比例标度为0；不作经济闸门） | UNKNOWN（T2c成功候选中位0.0006959018） | Sei EVM / CometBFT 确定性排序机制 (Priority fee 有效 gas price 竞价，无公共 mempool 竞争小费可见性) | 0 USD (使用 SwiftNodes, Official, Stakeme 等免费公共端点; 付费基础设施未知 UNKNOWN) | LOW-MEDIUM (标准 EVM JSON-RPC，直接兼容 evm_arb_census.py，唯缺少 native balance diffs 与失败交易追踪) | 待二级三笔抽查 |
| STRK | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | ACCOUNTING_RUNNING |
| SUI | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | ACCOUNTING_RUNNING |
| XLM | 2026-10-08T16:53:47Z~2026-10-09T16:53:47Z | 分层随机 24/17281 (0.1389%), π=1/720或721 | 3（已证子集；其余候选UNKNOWN） | 3（同账户实际付费，已复核） | 0.00004559148475（已证子集） | 0.00002305511239（成功600+失败600 stroops） | 0.00002253637236（1173 stroops；已证子集） | UNKNOWN | 0（仅3笔子集） | 1（已证账户；全样本UNKNOWN） | UNKNOWN | 100%（仅已证单账户子集） | 100%（3/3，仅已证子集） | UNKNOWN | 0.00000945259608（492 stroops，成功净利中位数） | Stellar 账本交易集规范排序 (surge pricing fee_bid 优先, 同费随机) | 免费公共 Horizon RPC (horizon.stellar.lobstr.co) | 中等 (Horizon REST API 需翻页 effects 补齐成交详情与 fee_account 识别) | 待二级三笔抽查 |

证据和提议行：ops/t2/nevm/N006/<CHAIN>-row.json；逐链交付DELIVERY_<CHAIN>_CN.md。
本表为派工器写入的候选结果；发布最终验收行需二级实际复核，不能用待验收表作P4/经济路线放行。

N008首批已登记：XRPL与SUI上界均≥100美元/天，按最新裁决不能上界判关；不代表精确净利通过。XRPL重算一次后不再独立复审；SUI沿用既有精确会计第二次执行器，其他四链等待各自有限任务通知。
