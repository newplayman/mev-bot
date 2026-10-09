# N-001 六链桌面核验与 N-002 接续状态

核验区间：2026-10-09 16:17:58Z–17:14Z（UTC，六链并行）。最新一级裁决为 INBOX N-004。这里只读核验数据入口、标识和会计字段，不提供已实现收益结论。
原始证据根目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/`，每链分目录；各专项表列明 HTTP、延迟、UTC、文件与 SHA256。UNKNOWN 代表尚无充分证据。源代码与专项修订已合入本线；采集尚未全部结束。

## SOL

- 实测官方 `https://api.mainnet-beta.solana.com`：getHealth HTTP200/814.02ms；getBlock slot454924265 v1 HTTP200/2094.65ms；历史slot454592265（距探针约24.4h）HTTP200/2231.04ms，满足24h。响应SHA分别见[专项端点表](N001_SOL_DESK_CN.md)。备用PublicNode getHealth HTTP200/814.15ms，Ankr403不能用。
- [官方公共集群限额](https://solana.com/docs/references/clusters)：总请求100/10s、单方法40/10s；实测getBlock动态method-limit=6却未注明周期，当前保守≤0.25rps，429退避。不能根据理论限额承诺持续可用。
- DEX清单覆盖Raydium AMM/CLMM/CPMM、Orca Whirlpool、Meteora DLMM/DAMM、Phoenix、PumpSwap，完整ID和官方仓库在[专项第二节](N001_SOL_DESK_CN.md)。PumpSwap为`pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`，不同于Pump.fun曲线；聚合器Jupiter不自动算额外一个底层DEX。程序存在、executable与窗口内活跃并未逐项由getAccountInfo证明。
- 排序/成本来源：[Solana费用结构](https://solana.com/docs/core/fees/fee-structure)、[Jito文档](https://docs.jito.wtf/lowlatencytxnsend/)。记录meta.fee及可识别的小费转账；余额Δ已有费用时不得再扣一次。公开MEV仪表盘入口见专项，窗口内竞争者实际净利仍UNKNOWN。
- 检测可行字段：fee payer、pre/postBalances、owner匹配的pre/postTokenBalances原始整数、logs/innerInstructions、meta.err；自有程序与资产控制仍需逐笔证明。[独立会计抽查](N001_SOL_ACCOUNTING_AUDIT_CN.md)三笔示例并非三笔已证实套利。
- N-002：原600-slot随机计划不变，v1请求是唯一数据集，每笔保留legacy/0/1/UNKNOWN；v0失败块重取，不能剔除。N-004已验收主线81772077，16:59:25Z快照169slot/218482笔，version比例62.1163%/17.9905%/19.8932%/0%。这是快照，最终重放计划内raw并重算版本和实际覆盖。

## SUI

- 公开fullnode的`sui_getLatestCheckpointSequenceNumber`实测HTTP200但RPC -32601；该入口不能据此采集。GraphQL `https://graphql.mainnet.sui.io/graphql` latest checkpoint HTTP200/3896.50ms，≥24h checkpoint331737229 HTTP200/1355.01ms。完整探针、服务配额与gzip SHA见[专项第一节](N001_SUI_DESK_CN.md)。RPS明确数值UNKNOWN；当前共享2.1s间隔。
- Cetus、Turbos、DeepBook V2/V3、Aftermath package与仓库/部署链接见[专项第二节](N001_SUI_DESK_CN.md)；Bluefin、FlowX、Momentum虽有链上模块证据，官方精确package部署单页仍UNKNOWN，不能以模块名直接认定归属与自有package。
- 排序机制以[SIP仓库](https://github.com/sui-foundation/sips)的SIP-45和[Sui官方共识资料](https://docs.sui.io/concepts/sui-architecture/consensus)为核验入口；具体官方文本与当前网络启用证据见专项，未证实字段UNKNOWN。公开统计只有研究入口，无本窗口已实现净利证明。
- GraphQL余额owner实际为`address`，不是旧JSON-RPC的AddressOwner。sender、各owner integer balanceChanges、gasPayment.owner、gasPrice与RGP均应记录；RGP缺失不能兜底100，赞助者与sender分账。[修复/真实fixture](N002_SUI_QA_REPAIR_CN.md)由luna完成，二级两项复跑OK，主线9f3b63a1。
- N-002：冻结checkpoint331737229..332115000、2500随机PSU；全分页raw继续采集。运行中的旧parser提取结果不可作会计依据，最终必须用`nevm_sui_raw_replay.py`回放关闭的raw pages；记录未完整checkpoint，不把首50笔当完整PSU。

## XRPL

- 官方 `https://s2.ripple.com:51234/` 的ledger(transactions+expand)最新与约24h历史成功，完整HTTP/latency/SHA见[专项第一节](N001_XRPL_DESK_CN.md)。xrplcluster历史探针超时。官方固定RPS UNKNOWN，[公开服务器说明](https://xrpl.org/docs/references/http-websocket-apis/public-servers)不承诺持续业务使用；当前≤0.5rps，429指数退避。
- 原生DEX/AMM没有独立用户部署合约地址；识别OfferCreate/Payment、Offer/RippleState/AMM等账本对象。[原生DEX](https://xrpl.org/docs/concepts/tokens/decentralized-exchange/)、[AMM](https://xrpl.org/docs/concepts/tokens/decentralized-exchange/automated-market-makers)为来源。规范交易排序与同账户顺序见专项官方引用，不能把小额Fee直接当抢跑出价。
- 公布的历史研究是[Jack The Rippler](https://arxiv.org/abs/2106.16158)，不能误称Flash Boys 2.0；与当前24h数据非同一窗口，不能移作本期净利。
- Payment Account==Destination只是候选；要从AffectedNodes按账户方向重建XRP与带issuer资产Δ，Fee已在AccountRoot余额里时不二扣；tecPATH_PARTIAL/DRY失败費归对应账户。[独立三笔抽查](N001_XRPL_ACCOUNTING_AUDIT_CN.md)均不能证明N-000严格闭环，不提供3笔合格套利。
- N-002：实际close_time冻结107520192..107542549（24h），seed20261010，1200随机ledger；源c00e071a、主线4b347995；二级冻结窗口和resume/dedup两项复跑OK。完整PSU成功数与抽样率按最终数据计算。

## STRK

- OnFinality `https://starknet.api.onfinality.io/public` 和Lava公共端点可取历史，具体HTTP200/latency/SHA见[专项第一节](N001_STRK_DESK_CN.md)；Blast403、Nethermind握手失败只证明本次不可用，服务永久下线原因UNKNOWN。未知限额按共享2.15s间隔运行，重试同限速。
- 精确24h二分边界：block16087070时间戳1791478501；16087071为1791478503；末块16134081为1791564902，母体47011块，冻结600随机块。原平均块间隔估算窗口作废，旧raw保留但只允许计划内且timestamp有效的数据复用。
- Ekubo、JediSwap、10KSwap、Nostra、Haiko的候选地址与官方仓库入口见[专项第二节](N001_STRK_DESK_CN.md)。首页/组织链接不证明精确部署地址、活跃或关闭；这些验证状态UNKNOWN，不据此扩大DEX白名单。
- [Starknet JSON-RPC规范](https://github.com/starkware-libs/starknet-specs/blob/master/api/starknet_api_openrpc.json)定义receipt/events；排序入口见[官方交易生命周期](https://docs.starknet.io/learn/protocol/transactions)。本批没有充分直接证据支持FCFS、优先费当前排序规则、Haiko关闭或排序器运营主体，均UNKNOWN；不能从公开mempool可见性推断三明治绝无可能。当前公开套利净利统计UNKNOWN。
- Transfer仅解码已支持的indexed(keys3,data2)或Cairo0(keys1,data4)布局，其他UNKNOWN；actual_fee FRI/WEI与sender/fee payer分别记录。一个Ekubo事件不能由地址+selector计成两个Swap；未知合约selector不能视为已验证DEX。候选未完成全资产/执行证明，is_atomic_arb保持false；未知fee/dust不填0。
- 两次agy会计QA失败后luna修正，主线e33edc0e；二级单Ekubo/未知contract缺fee两项复跑OK。采集PID11769继续保存raw，运行旧parser提取不具权威性；最终按修正口径回放。三笔raw回执金额与sender已复核，但不是3笔合格套利。

## XLM

- SDF官方Horizon/Soroban本地SSL EOF，成因UNKNOWN；LOBSTR `https://horizon.stellar.lobstr.co/` HTTP200/2661.23ms，历史ledger64838046 HTTP200/2568.34ms满足24h。[专项第二节](N001_XLM_DESK_CN.md)列gzip SHA/方法；LOBSTR限额UNKNOWN，当前≤0.5rps。不能把SDF的限额套到LOBSTR。
- Classic SDEX/原生AMM用协议操作和对象识别，无独立合约地址；Soroswap Factory/Router从[官方mainnet配置](https://github.com/soroswap/core/blob/main/public/mainnet.contracts.json)取得，Phoenix池ID来自官方stats API；Aquarius官方资产/组织入口与精确合约未知项见[专项第三节](N001_XLM_DESK_CN.md)。二手DefiLlama标签不等于官方部署证明。
- [Stellar费用/资源](https://developers.stellar.org/docs/learn/fundamentals/fees-resource-limits-metering)：surge fee控制入选；[Core排序代码](https://github.com/stellar/stellar-core/blob/master/src/herder/TxSetFrame.cpp)描述交易集合内ApplyTxSorter；入选和执行顺序分别记录，不能以伪随机排序宣称MEV不可能。公开研究/统计入口见专项，当前净利UNKNOWN。
- 相同资产必须同时匹配type/code/issuer，金额为Decimal→integer stroops；self同资产path payment仅为候选，须核验整笔所有operations/effects和费用主体，Soroban调用分列。费用原始fee_charged为stroops。[独立烟测抽查](N001_XLM_ACCOUNTING_AUDIT_CN.md)只核验金额单位，不冒充最终PSU样本。
- 精确24h64838529..64855809（2026-10-08/09 16:53:47Z），24个随机分层ledgerPSU，π按各stratum_size确定；完整transactions(include_failed)+payments分页。源98e92582、主线52bf624e；二级issuer差异与stroops两项复跑OK。17:00:04Z采集完成，最终会计核验继续，旧首50和3point烟测不入统计。

## SEI

- EVM chainId实测0x531=1329。`https://rpc.swiftnodes.io/rpc/sei` eth_chainId HTTP200/700.0ms、官方`https://evm-rpc.sei-apis.com` HTTP200/979.9ms；深历史不同节点有剪枝，不承诺全节点24h可用；指定6h窗口可用。[专项端点表](N001_SEI_DESK_CN.md)给eth_getLogs/历史调用与SHA。未知免费限额，所有Sei配置≤0.5rps、workers1，429退避，不绕限制。
- Sei当前EVM-only迁移状态依据[SIP仓库](https://github.com/sei-protocol/sips)和[官方开发文档](https://docs.sei.io/learn/dev-chains)，具体文本见专项；EVM本窗口可用已实测，不以提案名称单独证明所有legacy组件已经退役。
- Sei DEX和部署清单在[专项](N001_SEI_DESK_CN.md)及保存的官方ecosystem-contracts来源；传统Cosmos DEX地址不能移作EVM合约。排序/费用机制与公开统计入口见专项，当前窗口真实套利者净利UNKNOWN。
- 按一级授权不改`evm_arb_census.py`检测逻辑；SHA256 `419e1eaaffb97841e487eaee8aee7dd67a67e7737ddd4226b056b3e7161e9227`已二级复核；只增加rpc_pools的Sei1329配置，外置supervisor守预算/期限。源码与配置两项复核通过，主线15f0ad76。
- N-002例外6h：236591359..236638834、2026-10-09 10:38:52Z–16:38:51Z，全窗口日志12chunks已取4098个Swap logs、2668个Swap tx、449个多Swap候选；还在取blocks/receipts，不是449笔套利。stock T2c主体/dust与N-000仍有口径差异，分别列出。[独立审计](N001_SEI_ACCOUNTING_AUDIT_CN.md)：--no-competition下失败成本、小费未知，不能把成功净额当完整群体净利，6h不能直接预测24h。

## 共同验收限制与后续

1. 各链已有≥3原始交易的金额/主体抽查或正在补 final dataset 抽查；这不满足“≥3笔判定合格套利”的替代条件。只有证明符合N-000的交易才计入严格套利；不足3笔如实记录，不能选普通交易凑数。
2. 完整计划PSU与采集成功PSU分列；如果限时只取到按高度顺序的随机计划前缀，不能把实际完成数/母体数当成无偏抽样概率，也不能给虚假的24h bootstrap CI。保留时间覆盖和选择偏差，必要时总体收益CI为UNKNOWN。
3. 价格必须有窗口内公开UTC证据；未知资产不定价，费用内含于余额Δ时不再扣；赞助gas、费用主体和自有程序需证据。会计约定见[N-002清单](N002_ACCOUNTING_CN.md)。
4. 全线≤20GB、各链采集≤4h墙钟，gzip原始数据与冻结plan保存；已设置保守每链约1.9–2GB与deadline，所有修订不重置初始截止。生产/交易/RH/Ohio未触碰。
5. N-002尚在进行，N-003汇总及G1–G4裁决尚未完成；字段缺失是数据限制，不能据此声称经济路线已证伪。
