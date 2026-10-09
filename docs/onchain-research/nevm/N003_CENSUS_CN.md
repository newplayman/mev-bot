# N-003 六链汇总（N008上界优先；旧会计另列）

四链各三笔原始数据抽查已执行；汇总有缺陷的字段保留 UNKNOWN。XLM 数值仅覆盖已证单账户子集。尚未完成六链最终验收，G1–G4均待一级裁决。

| 链 | 窗口 | 抽样 | 严格成功 | 合格账户失败 | 已价毛利USD | 费/小费/失败成本USD | 已价净利USD | USD/天及95%CI | 未价笔数 | 签名者数 | 自有程序聚类数 | top1USD | top1笔数 | ≥10USD/天聚类 | 单笔净利中位USD | 排序 | 数据成本 | 难度 | 验收状态 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SOL | 2026-10-08T16:29:26Z..2026-10-09T16:29:24Z (24h, slots 454598482..454925811) | 600/327330 (0.1833%, Horvitz-Thompson PSU=slot) | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | Gulf Stream pipeline + Local Priority Fees + Jito Auction (No global public mempool) | $0.00 (Public mainnet-beta official cluster) | HIGH (Parsed loadedAddresses, raw token balances, depth-tracked call stack, WSOL unwraps, Jito tips) | ROUND1_AGGREGATE_REJECTED_CORRECTION_DISPATCHED |
| XRPL | 2026-10-08 16:27:42Z..2026-10-09 16:27:42Z (24h / 86400s, ledgers 107520192..107542549) | 1200 / 22358 ledgers (rate 5.3672%, seed 20261010, uniform PSU sample) | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN（执行器返回0及退化[0,0]，覆盖/机械证明仍未通过） | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | XRPL 账本共识验证 + 规范哈希排序（canonical order）；内置确定性排序，无优先费或私有 mempool 竞价拍卖 | $0 (完全使用官方免费公共端点 s2.ripple.com JSON-RPC) | MEDIUM (需解析 AffectedNodes 差分、RippleState low/high 方向反转、Offer/AMM 节点变动以及 AccountRoot XRP 余额变化) | ROUND2_ESCALATED_AGGREGATE_UNVERIFIED |
| SEI | 2026-10-09 10:38:52Z..16:38:51Z (6h / 21599s, blocks 236591359..236638834) | 100% full coverage (47476 blocks, 0 sampling bias) | UNKNOWN | UNKNOWN | UNKNOWN（T2c候选0.20989953） | UNKNOWN（T2c成功gas 0.08978041；失败/小费未知） | UNKNOWN（T2c成功减gas 0.12011913，6h） | UNKNOWN；T2c活动敏感度附录非总体/未来收益CI | UNKNOWN（T2c已价子集0） | UNKNOWN（T2c 10 EOA） | UNKNOWN (观测到10个EOA交互3个顶层合约地址，合约所有权归属UNKNOWN) | 70.33896% (仅限T2c成功交易/地址组，非全量净利份额) | 47.916667% (23/48, 仅限T2c成功交易) | UNKNOWN（T2c交互地址组按6h比例标度为0；不作经济闸门） | UNKNOWN（T2c成功候选中位0.0006959018） | Sei EVM / CometBFT 确定性排序机制 (Priority fee 有效 gas price 竞价，无公共 mempool 竞争小费可见性) | 0 USD (使用 SwiftNodes, Official, Stakeme 等免费公共端点; 付费基础设施未知 UNKNOWN) | LOW-MEDIUM (标准 EVM JSON-RPC，直接兼容 evm_arb_census.py，唯缺少 native balance diffs 与失败交易追踪) | ROUND2_T2C_APPENDIX_VERIFIED_STRICT_UNKNOWN |
| STRK | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | SCRIPT_WAITING |
| SUI | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | ACCOUNTING_RUNNING |
| XLM | 2026-10-08T16:53:47Z~2026-10-09T16:53:47Z | 分层随机 24/17281 (0.1389%), π=1/720或721 | 3（已证子集；其余候选UNKNOWN） | 3（同账户实际付费，已复核） | 0.00004559148475（已证子集） | 0.00002305511239（成功600+失败600 stroops） | 0.00002253637236（1173 stroops；已证子集） | UNKNOWN | 0（仅3笔子集） | 1（已证账户；全样本UNKNOWN） | UNKNOWN | 100%（仅已证单账户子集） | 100%（3/3，仅已证子集） | UNKNOWN | 0.00000945259608（492 stroops，成功净利中位数） | Stellar 账本交易集规范排序 (surge pricing fee_bid 优先, 同费随机) | 免费公共 Horizon RPC (horizon.stellar.lobstr.co) | 中等 (Horizon REST API 需翻页 effects 补齐成交详情与 fee_account 识别) | ROUND1_BOUNDED_SUBSET_VERIFIED_REPORT_CORRECTION_DISPATCHED |

- SOL：三例账户净变化已核对；多个token账户同mint被覆盖、失败费任意归程序等问题使整表数值暂不采信。唯一v1请求数据集继续；执行器版本分布 legacy 475996 / v0 114541 / v1 119526，合计710063，待修订汇总复核。
- XRPL：抽查为排除案例，未交付三笔合格套利。RippleState不变字段、删除节点及真实撮合识别有缺口，零净利与零置信区间未通过验收。
- SEI：保持原 evm_arb_census.py 检测逻辑；48笔T2c候选成功减gas数额与严格账户全资产净利分列。缺原生余额、失败费、小费、所有权证据，不能把严格结果写0，也不能由6h关闭该链。
- XLM：3成功毛利2373 stroops，成功费600、同账户3失败费600，净1173 stroops；成功单笔净419/492/862，中位492。上述美元额为历史缓存价格代理，其他43笔赞助候选未验，不能据此推断整链集中度或收益。
- 日化、去最大1%及95%CI：全链口径均UNKNOWN。原交付CI未通过统计口径验收；修订须区分有限样本/已证子集/总体推断；6h全量已知实测和未来外推不可混用。
- G1/G2/G3：PENDING（净利/所有权/长尾证据不齐）；G4：PENDING（数据源免费不等于执行设施≤50美元/月）。当前不作关闭或放行结论。

审计证据：[N007_T2_REVIEW_CN.md](N007_T2_REVIEW_CN.md)；原提议行保留在 ops/t2/nevm/N007/ROUND1_ORIGINAL_*-row.json；二级保守行在 N006/*-row.json。SUI/STRK收到通知即验收，修订四链最多再一轮独立复审。

SEI第二轮：三样本原receipt与缓存价格逐字段一致，另独立核对48笔T2c候选合计；有限附录已验收，源0acafeae。去最大1笔后成功减gas 0.06447375189 USD；总体日化和闸门仍待证。详 N002_SEI_FINAL_CN.md。

XRPL第二轮：源d1176f28三排除案例原金额通过；整样本零合格/失败成本/定价未通过覆盖验收，保持UNKNOWN。已到两轮独立复审上限，交一级裁决，不派第三轮。详 N007_XRPL_ROUND2_REVIEW_CN.md。

## N008 最新裁决：六链先算正向已定价上界

本节优先于前文精确会计待证及旧G1叙述。只加签名者每笔交易各已定价资产正向净变动，不扣负腿或失败费用；未定价资产按0计并单列。上界<100美元/天按一级裁决关闭（上界判关），≥100才继续精确会计与G2–G4。XRPL一次重算终裁，不再独立复审。该上界限定于采集/定价/抽样框，缺字段和选择偏差另列，不称未来收益预测。

| 链 | 正向已定价样本额USD | 折算USD/天 | 未定价笔数 | 覆盖缺口 | N008状态 |
|---|---|---|---|---|---|
| SOL | UNKNOWN | UNKNOWN | UNKNOWN | 待计算 | UPPER_RUNNING |
| XRPL | UNKNOWN | UNKNOWN | UNKNOWN | 待计算 | UPPER_RUNNING_FINAL_ONCE |
| SEI | UNKNOWN | UNKNOWN | UNKNOWN | 原生/完整缓存覆盖待列 | UPPER_RUNNING |
| XLM | UNKNOWN | UNKNOWN | UNKNOWN | 包括赞助成功候选，不能仅3笔子集 | UPPER_RUNNING |
| SUI | UNKNOWN | UNKNOWN | UNKNOWN | 关闭raw回放覆盖待列 | UPPER_RUNNING |
| STRK | UNKNOWN | UNKNOWN | UNKNOWN | 原采集完成或原deadline后计算 | SCRIPT_WAITING |

派工规格与真实启动证据：ops/t2/nevm/N008/*-SPEC.md、DISPATCH_PROOF.txt。数字交付后按最新阈值直接登记；不再开启XRPL独立复审。
