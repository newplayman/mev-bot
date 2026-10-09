# N-002 六链会计与归因验收清单

日期：2026-10-10。范围：按 INBOX N-000/N-002 验收原子循环套利的可执行会计口径；这是方法说明，不含收益结果。本任务未验收采集交易，不提供收益或置信区间。不得把 UNKNOWN 写成 0。

## 共用判定和记账约定

1. 每笔交易以明确的候选签名者/账户为主体，按资产唯一标识计算有符号净变化 Δ。需满足**每种观察到的主体资产** `Δ >= -dust`、至少一种资产 `Δ > 0`、至少两个可验证的 DEX 调用。dust 必须在采集前固定，使用资产最小单位/精度定义；不得为抵消手续费而事后调大。若 fee payer、sender、source、交易 initiator 不同，分别记录，不能把别人的费用或资产并进套利者余额。
2. 交易实际余额变化是净额。费用已在余额变化中的，不能再作为第二次扣项。报告将净利润分解为“链上账户净变化”和“费用/小费解释项”；从成交毛额推净额时才扣费用，并用账户净变化交叉核对。分别列出原生网络费、优先费、Jito 小费、失败费及其币种；费用代付/第三方支付需单列，不能伪称执行者已实现净利。
3. 费用资产造成 `Δ < -dust` 时，依 N-000 原规则，该笔不属于合格循环套利，即使非原生资产盈利也不能放宽规则。可报告为近似闭环/费用缺口候选，但不能混进合格净利。唯一例外是该账户该资产在同笔交易中确有足够收入，令最终净 Δ 满足阈值；不能通过额外扣费或加回费用改造 Δ。
4. 资产键必须含链、mint/合约或 currency+issuer、精度。符号相同不代表同资产。重基/税费/非标准 ERC-20、未建模的返还和托管账户变化应标为不可判定，不能假定标准 Transfer 等于经济余额。
5. “原子循环”还需排除普通转账、空投、借贷还款/闪电贷本金、铸造、质押、跨链桥以及同 tx 的无关收入；资金来源应由 DEX/AMM 交互流或可信池子余额变化支持。未知程序/合约不自动算 DEX。

## 分链可执行验收

### SOL

- 原始字段：签名、slot/blockTime、`transaction.version`（逐笔记录并汇总版本分布，按 N-004 使用 RPC 接受的最高版本作为唯一数据集）、message account keys（含 v0 loaded addresses）、fee payer/account index、meta.err、meta.fee、preBalances/postBalances、preTokenBalances/postTokenBalances（accountIndex、owner、mint、uiTokenAmount.amount/decimals）、innerInstructions、logMessages、已知程序 ID/调用栈、Jito tip account 清单及实际 System/SPL 转账指令。缺失 token balance 项只可在确认 token account 新建/关闭时按零补齐；其他缺项标 UNKNOWN。
- 主体余额：N-002 指定 fee payer。SOL Δ 使用对应 account index 的 post-pre；SPL 按 `owner=fee payer` 聚合每 mint 的 post-pre。meta.fee 已从 fee payer SOL 余额扣除，不能再从利润扣一次。费用字段只用于拆分基础/优先费及核对。
- Jito tip：识别对官方 tip account 的实际 lamport 转账，顶层和 inner 指令都查；转账已经体现在 fee payer 的 SOL Δ 中，归类为小费解释项但不再扣。不能仅凭 bundle 提交/日志或“疑似 tip”地址推定已付。tip account 版本应记录来源和生效时间。
- 失败：meta.err 不为空仍有 fee；按签名者单列交易数与 `meta.fee`，不要计入成功套利毛利。基础/优先费用明细若不可由元数据准确拆解，就只报告总 fee，优先费 UNKNOWN。
- ≥2 次调用：日志中的 `invoke` 计数须映射到已知 DEX 程序，区分顶层和 CPI，记录程序 ID 及调用次数；路由器内部调用同一 DEX 的多次 swap 可计真实 swap 调用，单纯 token/system CPI 不计。
- 盲点：fee payer 不是交易中唯一资产所有者；fee payer 视角不等于策略控制人。ATA rent/关闭返还影响 SOL Δ，分别标为账户生命周期现金流；非循环交易不应靠 rent 回收认定获利。

### SUI

- 原始字段：checkpoint 序号/时间、digest、sender、gas owner、effects.status、balanceChanges（owner、coinType、amount）、gasUsed（computationCost、storageCost、storageRebate、nonRefundableStorageFee，如节点返回）、gas price、reference gas price、交易输入/结果、Move 调用 target package/module/function、对象变更与事件、package 地址映射。
- 主体和费用：先依 N-002 以 sender 的 balanceChanges 聚合 coinType。sender 与 gas owner 不同时，N-000 的签名者净变化不能把 gas owner 的费用扣入 sender；该笔应标费用代付/费用归属不可直接比较。Sui effects 的 owner balance change 是主净额证据；gasUsed 字段用于核算和解释，不在余额变化之外再扣一次。
- Gas rebate：storage rebate 是协议返还，不是“免费 gas”；按实际 balanceChanges 的净 SUI 变化保留正负方向。若需列费用成本，用 effects 中明确字段对账，至少区分计算费、存储费、storage rebate、不可退费；若字段版本缺失或公式无法与 sender Δ 对上，费用拆分 UNKNOWN，不得把 rebate 忽略后再从 Δ 扣总 gas。
- `gas price / reference gas price` 按原值比率记录；零/缺失 reference 不计算。DEX 调用按交易 PTB 命令/调用结果中已知 package 的真实 swap 目标去重并保留重复调用次数；共享 router、动态 package 或 opaque Move 调用需原始输入/类型解析，否则调用数 UNKNOWN。
- 成功与失败：按 effects 状态区分。失败交易若 effects 仍显示 gas 支出，则归集到 sender、gas owner 两个身份维度；不能把 gas 被赞助的交易成本虚构为套利者个人损失。
- 盲点：balanceChanges 未覆盖对象锁定/新建对象的经济价值，需识别 Coin/余额对象拆分、wrapped coin 和对象 owner 改变；没有完整 effects 时不得推断余额为零。

### XRPL

- 原始字段：validated ledger index/time/hash、transaction hash/Account/Destination/Amount/SendMax/DeliverMin/Paths、TransactionResult、Fee、meta.AffectedNodes（Created/Modified/Deleted、LedgerEntryType、PreviousFields、FinalFields/NewFields）、delivered_amount、TransactionIndex、交易 flags；AMM/Offer 相关节点类型及 DEX 归属。
- XRP：AccountRoot 的 Balance 差值以 drops 计。账户支付的 Fee 已包含在 AccountRoot 下降中；不再从该账户净 Δ 扣 Fee。失败 `tecPATH_PARTIAL`/`tecPATH_DRY` 等需确认是否进入 validated ledger；只有已包含且产生费用的交易才计实际 Fee，未上账的失败尝试不凭客户端错误计成本。
- 信任线方向：RippleState 的 Balance 一律从 **low account 视角**存储。先根据账户地址数值排序识别 low/high；目标账户是 low 时，账户持有该发行资产余额变化为 `new-old`，目标账户是 high 时取反。资产键是 currency+issuer/counterparty，不能把同 currency 不同 issuer 合并。CreatedNode 缺 PreviousFields 时旧值按 0；DeletedNode 新值按 0；需以限额/标志辅助确认资产方向，不能把信任线自身当账户资产。
- Payment 跨币：`delivered_amount` 是目的端实际收到数，优先用于目的端实收核对；成功跨币 Payment 的 Amount/SendMax 分别代表目的和源资产上限/要求，不等同实际账户净 Δ。最终仍从 AccountRoot 与 RippleState 变更计算主体全资产 Δ。
- ≥2 DEX 调用与循环：一个 Payment 的 Paths 是路径描述，不保证能从 JSON 得到实际 venue 调用次数；以 metadata 中可验证的 AMM/Offer 余额变化或明确的交易 trace 证明至少两次交换。当前 N-002 指定 Account==Destination 的 Payment 加账户级 AffectedNodes；若不能证明两个 DEX 调用，应记候选/不可判定，不准直接计合格套利。路径由单个交易内部隐式撮合且无逐跳证据时，存在 N-000 与 N-002 证据要求间的落地冲突，提交一级裁决。
- 费用归因：Fee 原币为 XRP，AccountRoot Δ 已净含。余额变化侧与 `Fee` 做恒等核对；Fee 字段只作为费用标签及失败成本，不能重复减一次。已验证的成功 tx 需要 `tesSUCCESS` 和已验证 ledger；`tec` 失败成本按实际 fee 与账户节点变化分别报告。
- 盲点：信任线变化只有共享 RippleState 的单个净 Balance；必须按对手方还原，不能对 low/high 两方重复加总。metadata 不足以证明某个余额变动完全由 DEX 成交造成时不能归因。

### XLM / Stellar

- 原始字段：Horizon transaction hash/ledger/created_at/source_account/fee_charged/fee_account/successful、operation type、source、destination、source_asset、source_amount、asset（目的资产）、amount、path、transaction result；Soroban host-function/invocation/diagnostic events 及 AMM 池标识（若可取）。
- 账户 Δ：path_payment_strict_send 用实际 source_amount 和 destination amount，strict_receive 同理用实际 source_amount 与固定目的 amount；资产标识包括 native 或 asset_code+issuer。只有同一 source/destination 账户、同一资产回流且全资产净变化满足 N-000 条件时才闭环。若 API 对 source==destination 的 operation 省略/重排操作字段，须用账户交易前后资产余额或交易 meta 补齐，不能用 `received > sent` 的异资产数值直接当利润。
- 费用：`fee_charged` 是交易账户的 XLM 支出。若采用交易前后账户净变化/可信 meta，fee 已计入，不再减；若从 path payment amounts 算成交毛利，则单独扣 fee 后与账户净额核对。交易费一般在 transaction 级，交易含多个 operations 时仅计一次。失败 tx 的实际 `fee_charged` 归给 source_account/fee_account（按返回字段），失败 operation 不可当成功路径。
- ≥2 DEX 调用：Horizon 一条 path_payment operation 可能代表多跳兑换，路径数组给出中间资产但不必然给出每跳 venue 或可数的 DEX 调用。按可见 offer/AMM exchange effects 计真实执行跳数；仅有 path 数组时最多是候选，不能证明 N-000 的“至少两次 DEX 调用”。Soroban AMM 另列，并需 invocation/events 证明 DEX 调用数。
- 零和/闭环约束：币种价值不可跨精度直接比较。路径 payments 的源/目的可同账户时，资产结算在 operation 末尾；需按交易内净额结算。若该交易只是账户路由自身资产或只发生一条兑换，不足以认定套利。
- 盲点：Horizon operations 不是完整的账户多资产余额快照；手续费、reserve、信任线创建/回收、资产发行变动可能需要 effects/meta 或 ledger state 补充。拿不到这些时全资产 Δ UNKNOWN。N-002 的 `source==to` 筛选对象字段含义需采集时逐字段核对，防止把 `from` 和 `to` 或操作 source 混同。

### STRK / Starknet

- 原始字段：chain id、block hash/number/timestamp、transaction hash/type/sender_address/calldata、execution/finality status、events（from_address、keys、data）、receipt actual_fee 与 unit、resource bounds、fee payer/fee token 地址（按区块版本/协议配置）、已知 DEX swap event 的合约和 ABI/解码结果。接口版本、fee token 配置按交易所在区块记录。
- 账户资产变化：对 sender 的 ERC-20 Transfer event 做 `to==sender` 加、`from==sender` 减，按 token contract 聚合；Transfer 只覆盖规范发出的事件，不能证明恶意/非标准 token 的真实余额变化。要求至少两个已知 DEX 的 swap event，并且多种 token 的 sender Δ 满足原规则。
- Gas token/Transfer：不能固定假定所有时段/交易都只以 STRK 付费，也不能把 `actual_fee` 与手续费 ERC-20 Transfer 两者都扣。以 receipt fee unit/配置识别实际付费币，并检查 fee transfer 是否出现在 sender token 事件中；事件净额是账户 Δ 的来源时 actual_fee 用于核对和分类。如果标准事件没有可见 fee transfer 或费用由 paymaster/其他账户承担，则 sender 的完整资产 Δ 不可由 Transfer logs 单独还原，需账户状态差分/trace，缺失即 UNKNOWN。成功交易的 sender gas 支出令对应 gas token Δ 为负，按 N-000 规则不能从别的币收益里豁免。
- 调用数：≥2 个已知 DEX swap event 必须按独立交换执行计数；单个 router 聚合 event 不能默认代表多次调用，日志可被合约自定义，应由 ABI/调用 trace 校验。借贷、桥、账户部署/验证事件排除。
- 失败：receipt execution status 需区分验证失败、执行 revert 和成功；只有链上收录并实际收费的失败 tx 计成本。按 sender 和实际 fee payer 各报交易计数与实际费用，成本归属无法证明时标 UNKNOWN。
- 盲点：事件不是账户状态变更的普遍证明；ERC-20 token transfer 行为可非标准，receipt 实际费用字段本身也不证明 fee payer 身份。当前 N-002 只要求事件，可满足候选发现，但若费用支付不是可见 Transfer、或有 token rebase/特殊代币，无法完成“所有资产 Δ”的严格 N-000 证明。

### SEI

- 原始字段：按 N-002 复用 EVM census，补记 Sei chainId=1329、窗口/区块、tx hash/from/to/value/input、receipt status/gasUsed/effectiveGasPrice/logs、Transfer 和 Swap topics、合约/DEX registry、native asset price。`rpc_pools.json` 只使用批准的免费公共 Sei RPC；本任务没有更改端点或逻辑。
- 现有 detector 边界：`tools/onchain_research/evm_arb_census.py:455-459` 的 `analyze` 将 `A={tx.from, tx.to}` 作为资产账户集合（第 459 行），聚合 ERC-20 Transfer 和 wrapped-native Deposit/Withdraw，并对 venues 做资金闭合检查；`cyclic` 的 token delta 以相对 `gross_flow` 的 dust (`1e-6`) 分类（第 455、542-552 行）。费用计算在第 742 行使用 `gasUsed * effectiveGasPrice + l1Fee`；第 774-777 行将其换算为 gas/native USD 并从 gross 得出 net。它不是 N-000 的签名者全部资产 `Δ >= -dust` 规则：包含 `tx.to` 合约账户、使用 token flow 推断，且 detector 的 dust 定义与 N-000 尚未对齐。因此按 INBOX 原要求报告 T2c 口径，并与 N-000 严格候选/净额分开；不应据此称其违反 SEI 的 6h 窗口要求。
- 费用避免重复：分析器 ERC-20 event 余额不含 EOA 原生 SEI gas；第 742、774-777 行从 gross 得 net 时扣 gas 一次是当前 detector 的既有口径。若额外用 sender pre/post native balance 作为净 Δ，则该差额已包括 gas 与 `tx.value`，应改作交叉核对，不能再从 net 减 gas。两套口径需在最终 Sei 表注明。native `tx.value` 转账/调用 value 目前有第 750-754 行 `native-in filter` 相关逻辑，但无完整 call trace 时 native 循环腿归属只能按 detector 自身限制说明。
- 成功失败：gas cost 由 receipt 字段求实际值；成功/失败都单列。revert 的 EVM logs 通常不代表已提交 swap，不能把失败事件计成成功套利；失败费用进签名者成本。费用以原生 SEI 计价，若价格缺失则保留 native 单位且 USD UNKNOWN。
- 归因和结构：按 detector 当前 top-level `to`/bot 聚类，与 INBOX 要求“自有程序归属”语义不等价；EOA 调 router、delegatecall、代理升级、共享 aggregator/多 bot 共用代码都会造成漏归或误归。自有程序/合约控制权若无法由公开字节码、创建者与资金关系证据确认，只能报地址聚类，不能宣称自有归属。

## 失败成本、聚类和 UNKNOWN

- 失败成本池按签名者/候选套利账户全量交易中实际上链失败收取的费用归集，不能只搜失败 swap event；失败交易可能无成功 DEX log。对同一地址按 tx 唯一 hash 去重。发起失败但未收录/未上链、费用为零或只有客户端错误的项目不得伪造链上成本。
- “套利签名者失败笔数”严格指已识别为成功套利候选签名者在样本窗口内的失败交易；它不是失败套利总数。成功套利交易与失败交易聚类需使用共同主体地址；若费用 payer 不同，拆分实际账户损失与策略归因两个口径，缺证据不得把别人的钱计给策略。
- 自有程序聚类是可见调用地址的代理指标，不等于所有权或控制关系。代理、delegatecall、外部路由器、共用 executor、账户抽象/赞助者、程序升级可能改变实际控制主体。报告应同时列“签名者聚类”和“调用程序地址聚类”，写明归属证据强度；没有链上可验证关联的“自有”只能叫地址聚类。
- 价格：只对窗口内可追溯到公开来源和 UTC 时点的原生币/主要稳定币定价。币价源失败、资产合约不明、币种 issuer 不明、精度缺失、稳定币脱锚、时间映射不可靠均为未定价；未定价资产仅给笔数和原生数量，不折算 0 USD，不纳入 USD 净利。原始 Δ 仍可判符号，但无法验证不同币种的整体经济价值。
- 缺失 owner、fee payer、事件、节点、调用 trace、状态或可比价格时，以 `UNKNOWN` 表示；明确标注它影响候选分类、费用、资产闭环、价格或聚类中的哪一项。不可判定不等于失败，不可从已定价子集外推总体收益而不说明覆盖率。

## 抽样估计与 95% 区间（仅真实观察数据）

1. 先冻结 UTC 起止、抽样框和纳入概率。若全量，直接汇总观察到的样本下界。若均匀抽 slot/checkpoint/ledger/block，记录抽取单元、种子、抽样率、空单元和未完成覆盖；不能把“均匀抓到的 tx”误称概率抽样。分层设计需保留每笔 inclusion probability `π_i`。
2. 以 PSU（slot/checkpoint/ledger/block）为观测单位，完整覆盖的 PSU 全部保留，包括没有套利的空 PSU。每个 PSU 的观测净贡献是该 PSU 内合格成功套利净收益合计，减去该 PSU 内已识别归属账户的失败交易实际费用；费用只扣一次。完整观察的 PSU 没有合格套利且已识别成本为零时，其贡献为 0。对抽样 PSU，按抽样设计/包含概率加权估计窗口总额（如 Horvitz–Thompson）；不完整覆盖、缺失价格或未知成本的 PSU 标 UNKNOWN，不补零。bootstrap 按原分层重抽 PSU，保留 PSU 内交易相关性。
3. 至少 10,000 次有放回 bootstrap，固定并报告随机种子。95% CI 用 bootstrap 分布 2.5% 和 97.5% 分位数，注明估计对象（窗口总额、日化估计）和 PSU 层级。若窗口实际只有 6h（SEI），这是 INBOX 对 SEI 的显式例外：按其要求报告 6h 窗口、T2c 口径及覆盖；不应说它违反 N-002 主窗口。日化只能作为明确标记的比例估计，不能替代 6h 原始数值。T2c 检测口径与 N-000 严格全资产 Δ 判定不同，应并列说明。
4. “去掉最大 1% 交易”：只在完成候选分类和 USD 定价后，按单笔**净利润**从高到低排序，从原始交易样本移除 `ceil(0.01*n)` 笔最大值（n 太小时报告 n 和实际移除数，不能虚构 1% 精度），对剩余集合重新计算目标统计；同样重新做 cluster/bootstrap 95% CI。若估计总额有抽样权重，要报告“去掉观察样本最大 1%”的敏感性，不把它冒称总体 99% winsorized/trimmed 总额；抽样概率不等时列明排序和权重处理。保留并列规则（hash 字典序打破并列）。
5. bootstrap 输出不能制造不存在的收益。全样本完整覆盖且确无合格套利时，可报告观测合格笔数 0、观测毛利 0；总体净收益仍需考虑窗口外推和未知成本，相关总体估计/未知成本标 UNKNOWN。若费用也完整识别，可报告有限样本已观测净额，但不能冒称总体收益。没有任何采样 PSU、未定价或未覆盖 PSU 均为 UNKNOWN。样本没有候选成功交易并不自动令净利 UNKNOWN：以所有完整 PSU 的零成功收益减已识别失败成本计算，并注明覆盖和成本可见性。不能把未知费用或未覆盖数据填 0。

## 明确需一级裁决的接口冲突

N-000 定义所有资产净变化闭环且至少两次 DEX 调用；N-002 的 XLM `source==to` path_payment、XRPL 跨币 Payment、STRK Transfer-event detector 的字段本身未必能证明完整主体资产 Δ 或实际两个 DEX 调用。采集应继续，保守候选独立拆列并保留原始证据；字段不足只限制“严格合格套利”判定，不作为停止采集的理由。按上文标 UNKNOWN/候选且不入严格套利净利；若一级要求这些 detector 的候选数直接计入合格数，需要先裁决是否放宽 N-000 判定证据，执行器不得自行改规则。

## 官方一手资料

- Solana RPC JSON 结构（pre/post balances、owner、mint、fee）：https://solana.com/docs/rpc/json-structures
- Solana 费用、失败仍收费、priority fee：https://solana.com/docs/core/fees/fee-structure
- Jito bundle tip 必须通过转账至 tip account：https://docs.jito.wtf/lowlatencytxnsend/
- Sui 官方 tokenomics/storage rebate 资料入口（本任务未核验其中的具体返还公式）：https://docs.sui.io/paper/tokenomics.pdf
- XRPL transaction metadata、AffectedNodes、delivered_amount：https://xrpl.org/docs/references/protocol/transactions/metadata
- XRPL RippleState low/high 方向：https://xrpl.org/docs/references/protocol/ledger-data/ledger-entry-types/ripplestate
- Stellar Path Payments 以及同账户结算说明：https://developers.stellar.org/docs/build/guides/transactions/path-payments
- Stellar Horizon strict-send 字段：https://developers.stellar.org/docs/data/apis/horizon/api-reference/resources/operations/object/path-payment-strict-send
- Starknet 官方 JSON-RPC 规范（receipt、events、transaction methods）：https://github.com/starkware-libs/starknet-specs/blob/master/api/starknet_api_openrpc.json
- Sei 官方 EVM 交易/费用字段：https://www.docs.sei.io/evm/transactions
- Sei 主网 EVM chain ID 与 RPC：https://www.docs.sei.io/evm/networks

本节引用用于定位官方字段/机制资料，不代表对每一份来源中的公式、当前采集端点、窗口覆盖或交易收益做过实测。
