# T234：(a) 预言机触发 + 当前块报价新范围（审批稿，替代已作废T226 A）

状态：仅请求下述实现/验证范围，未获实施、生产启动或付费试跑授权。T233/一级17:26采信的是**条件日志覆盖**：v1 0/100、(a) 100/100；不是HF<1、可发送或收益证明。8市场vault完整口径仍UNKNOWN。RH第一、Base第二；新派agy一律gemini-3.8-flash-high，非作者独审同为high。

## 1. 冻结基准、主体和职责

- observer：T224独立产物`ops/c2/gen/scheme_c_t224/gen_c112_base_shadow.py`，SHA05982211344bb2be17f9c5aa5b9d0feb76aa7398bb3f49ec79d33fd8089bd922。只改gen并增下列独立helper；drpc_free_keyed_transport/observer_paid_min/observer_paid_daily_close/observer_receipt_pending四模块字节不动，旧生产bundle不覆盖。
- S0：以16:00只读生产快照为基准：`s0_candidate_loop.py` SHA62757919038f31c5525fbafadc84616021e149a58933613b4f3ba3fa0673a258；`s0_continuous.py` SHA780b93a5054089be2f3cde076be7e1342fdd3d62ce71925a72701ebad82b133a；watchlist cbec2f7ac49265f7d9fbcfda44661ce33fe5f9a45b8617aa7de694d05f679ce7。实施前重新只读核源，漂移则报告/重基准，不将主树旧版直接覆盖生产。
- sender：t2-c112的d2b8d96f3344830e07721962cd1603f4a4e2c325；sender.py f6cd2af077674dbe5fe6d2a7b1966130e42fff185570a3ad325ee4e6a5316011；observer_fresh_gate.py aacd6698a62d240baa447f417a3b84902e266e93824c48e06ecbd56636a5f41b。T230已接受raw身份窄修，112套仍有基线既有1fail/1err，不改成全绿。
- gen/registry/HF筛选/S0报价纯代码由本线agy high写；**sender及S0签名资格适配只交t2-c112 codex luna high，须用户在其窗口贴写码原话**。二级只准备/审查，不代开批、不读取key或签名。新机路径仅定位：ubuntu@18.188.1.151，`~/base/c112/`；当前不SSH/写生产。U26D/旧S0/S1/钱包/合约/其余研究线不动。

## 2. 两类触发、逐市场准入与快照

1. 主触发`oracle_answer_updated`：已登记的市场依赖聚合器在**已封块B**发出`AnswerUpdated(int256,uint256,uint256)`。按raw address/topic/data/blockHash/txHash/txIndex/logIndex验证，removed/冲突/错ABI/未知依赖立即拒。不从事件附带字段直接相信market/borrower；一条feed更新可扇出多个已核市场，borrower来自该市场的真实仓位快照。
2. 第二类`morpho_position_changed`：保留T227四事件主体规则：Borrow/WithdrawCollateral的topic2；Repay/SupplyCollateral的topic3，market=topic1。Liquidate用于真实仓位变更/清算统计/回执，不以“别人已清算”单独制造新机会。利息倒计时第三类本轮不新增。
3. 逐市场registry：`market_id=keccak(MarketParams)`，核loan/collateral/oracle/IRM/LLTV；四feed getter（零地址按已证常量1处理）→proxy→aggregator，保存调用块/hash/raw SHA和oracle/proxy/aggregator codehash、版本生效区间。起末值相同不证明中间无切换；候选块B依赖关系必须有B的只读视图或已证完整配置变更链。缺依赖、代理升级未核、类型未知即UNKNOWN并撤出执行准入。
4. vault必须核BASE_VAULT/QUOTE_VAULT及其CONVERSION_SAMPLE、SCALE_FACTOR。零vault须有真实返回及sample=1；非零vault还要B的convertToAssets/兑换样本及整数舍入与oracle.price()对照。getter revert/空结果不能证明无vault；Pyth/RedStone/自定义汇率型没有单独合格证明时UNKNOWN。**监控241市场不等于执行241；8个历史样本市场也不自动加白名单。**
5. 仓位快照S≤B−1，保原S/hash/获取时间/borrower全集范围，不把历史B0重打时间。S→B−1的所有相关变更须完整重放；在B按日志顺序加入Borrow/Repay/抵押变化/**Liquidate**，或以B的只读position/market值核正。缺块/gap/借款人母集不完整时标coverage_unknown；只对已证仓位输出，不宣称全市场无机会。
6. HF使用完整oracle B价（四feed与vault均参与），不是把一个AnswerUpdated答案直接当1e36价格。沿用`position_pricer_a.accrue_interest/is_healthy/to_assets_up`等现有整数规则，债务向上/最大借款向下、虚拟份额与IRM时间一致；有债且maxBorrow<debt才HF<1。price≤0/零分母/未知IRM或时间/溢出/原价复算不等→UNKNOWN，无浮点阈值近似。纯快照筛选后，S0报价块H再核当前健康/规模；健康或已被清算就不产发送机会。

## 3. 证据契约：分清B/H/C/N，不改3/6/30

- B=触发已封块；H=真实报价/健康状态块，H∈{B,B+1}；C=observer实游标；N=签前同次原子状态头。快照S独立保留。原文/接口不能把B与H赋成同一变量后“支持B+1”。
- 新`scheme_a_v1`对象：trigger_kind、B/hash/原log与发送顺序；目标market/borrower；registry proof/version/hash与依赖列表；snapshot S/raw lineage/replay coverage；B价/HF证据；H/hash/真实quote/route/amount；一次性acquired_at_utc；实际成功来源family/namespace/批次指纹。所有carrier保持canonical=UNVERIFIED，sender对实际候选核验后只出该候选的验证结果。
- getLogs carrier只能取**本次实际成功**dispatch记录，不能从profile/HB拼SUCCESS；decoded result SHA与HTTP原文SHA分开，不冒称同一。禁止空行、DUMMY calldata/地址/金额、继承旧成功/刷新旧acquired_at、用另一仓位log借壳。
- sender身份变成**按类型严格分派**：Morpho类仍是固定Morpho地址+T227 ABI/market/borrower；oracle类仅接registry证明该市场依赖的aggregator+AnswerUpdated ABI，borrower必须匹配独立的仓位/HF证据。不是“任意合约或任意topic均可”。未知类型/registry/vault任一缺证即拒。
- 独立header(B)应与raw blockHash、MC3 blockhash(B)一致；parent与blockhash(B−1)一致。H≠B时分别核H/hash及B祖先，复用已有合格H读，最终MC3保原5项并按明确ABI加入所需B/H/registry依赖核对（调用数组/返回数严格相等，不能Optional跳过）。来源跨既有provider family，不把两个同族URL当独立。
- 保留0<N−B≤3、0<N−H≤3、0≤N−C≤3；候选原获取/头/状态/墙钟与单调RTT均≤原6s，HB≤30s；N==B/H拒，未知/回拨/缺口账不一致拒。新增依赖核对子调用消耗必须进入现有限时/预算；不保证扩slot后网络仍能过闸，真实预飞测不过就拒。
- 原STOP、deadline、codehash/GPO/L1 fee/nonce/owner/资金与gas闸、F-R1/F-R2、B.0-2/P7和版本规则全部保留。普通minProfit=max($0.50,20×实测失败成本)，出价≤预期净利40%，无$1.50死帽；P7无名义上限、现有20/30/50及净亏/余额硬闸不改。本文不增加币种/账户/合约/本金或允许行为。

## 4. S0当前块报价与真实签名引用（必须同批接通）

- `s0_candidate_loop.py:266`的新触发分支不再以first_liq_block_B0作state_block；明确传H=B或B+1；`:643`命中缓存只认真实quote_block==state_block==H、market/borrower/registry及来源/年龄一致。旧B0研究分支保留其原语义和数据，不覆盖成当前态。
- `position_pricer_b.collect_state`现还用first_liq_block_B0/block_timestamp构造block_matches_observer；新增显式live context读取/核验H，复用原算术与报价函数，不伪造B0/时间、不跳过read error。新live checkpoint按H+market+borrower+registry分隔，不用旧历史checkpoint补“当前”。缺真实route/amount/calldata就拒。
- RPC用已有共享闸；优先复用真实H的watchlist预计算缓存，不能把旧cache作为新HF/quote。只读视图尽量MC3批量并限制eth_call请求payload≤16KiB；每触发批次新增S0公共RPC拟≤4、单候选报价新增≤2（包括失败/重试，不含sender既有费用/签前独立header路径）。做不到则UNKNOWN、计诊断并结束本触发，不在同一行循环烧2400/h。真实调用上界仍须实现后trace，不把此设计上限说成已实测。
- **现有S0引用障碍**：`s0_continuous.match_candidate:22`要求观察frame.block==signal.block；sealed H候选可能在H帧结束后才可用，不能靠改H/假造flashblock来满足。此适配是本新范围的必要一项：t2仅新增显式closed_state模式，仍对同H/market/borrower/真实unsigned tx生成实际S0影子签名引用，event_id=H:market:borrower；记录真实后续observed frame号/时间、trigger B/quote H与证据指纹，不给虚假的同帧排位/delta。保留旧研究模式不变，不复制旧行、不用无签名行冒充引用。
- 上述closed_state资格与sidecar接口必须与sender消费/现有S0引用闸一起审；**保留真实S0引用前置**，若无需改matcher的同等方案能真实通过则提交证据而不多改码。不能为了出候选删引用闸。`s0_shadow_sign.py`签名函数、key路径、nonce/费用算法/原账户均不改，实际读取key/签名/启用不在本次授权内。

## 5. observer减负、来源与成本

1. gen把{Morpho地址∪已核聚合器}与对应topic0 OR到同一getLogs批次，逐地址/类型再严格解码；现有2–20已封块范围/排序/hash冲突/去重/心跳/STOP保留，不能因增feed在无日志块逐块取header/整块receipts。新oracle映射epoch变化须拆区间/更新registry，不能旧批缓存跨epoch。
2. receipt只排队真实Liquidate tx并按tx去重，异步且不阻塞cursor；不查普通事件tx、不取整块receipt。**现冻结paid方法仅eth_call/eth_blockNumber/eth_getLogs，不含receipt**，本范围不扩paid方法或四冻结模块：receipt走已有无key公共队列，新增调用方限额≤80次/h（含失败），积压保留/费用UNKNOWN，触429遵既有共享暂停。gen新增单tx drain入口，不调用原get_transaction_receipt中“先eth_getBlockReceipts再fallback”的整块路径，保留其旧研究模式但新模式禁止触达；按每次物理dispatch扣80/h而非按一个高层函数计一次。controller独立头抽核≤120/h，两者相加≤200/h；公共全机1rps/2400h与sender独立预算仍保留，不把200/h另加到2400外。
3. 链头目标为复用**已获准、已经存在**的免费Flashblocks连接，提供本地只读fanout/缓存；无证据不假定有可复用连接。新建官方feed连接必须先报一级，本文实现/演练不连。当前[Base官方RPC说明](https://docs.base.org/base-chain/api-reference/rpc-overview)及[newFlashblocks](https://docs.base.org/base-chain/api-reference/flashblocks-api/newFlashblocks)明确公共RPC是HTTP-only，newFlashblocks需支持WS的provider。因此不能宣称mainnet.base.org存在免费RPC WS；raw基础设施流与RPC订阅也不同。
4. WS记录只在可证明已封块及时间时用于head；pending/preconfirmation仅hint，不给canonical/6s放行。已准本地源不可用/不完整就保留原paid head每≤4s路径（已计成本），费用/延迟不能满足原6s就UNKNOWN/停；不擅自连新WS或免费轮询挤爆IP。新head parser/helper离线实现，最终运行源/连接权限由一级在启动包核准。
5. 下面为旧冻结记账模型（20CU/attempt、$0.3/百万CU）的**全方法帽**计算，不是新供应商报价承诺。只要增加payload导致实际计费不同，激活前须用实际费表重新上界；无法核则不启用paid。所有失败/重试/拆批都先记账，缺账/坏账disabled，不能退款或reset。

| 情形 | paid head/getLogs/eth_call次数/日 | CU/日 | $/日 | $/30日 |
|---|---:|---:|---:|---:|
| 原模型基线/WS未获用 | 21,600 / 21,600 / 43,249 | 1,728,980 | 0.518694 | 15.560820 |
| WS未获用，现方法帽全用满 | 21,600 / 21,610 / 51,790 | 1,900,000 | 0.570000 | 17.100000 |
| WS可用条件下基线 | 0 / 21,600 / 43,249 | 1,296,980 | 0.389094 | 11.672820 |
| WS可用条件下现其余方法帽全满 | 0 / 21,610 / 51,790 | 1,468,000 | 0.440400 | 13.212000 |

新增registry/当前价/HF读、校正/重试/追平共用eth_call剩余8,541次/日（170,820CU）；getLogs拆批/重试仅原余10次/日。不得在模型满帽之外再加“启动/回填/余额探测”。日1.9M CU且$0.57、月$10、余额<$2停、50%/80%告警不变；当前实际余额UNKNOWN，不引用旧$9.996当现值。即便免费WS基线30日也$11.67282>$10，因此不承诺满月不停；从完整$10预算至$2底线，WS满方法帽仅约18.165天，无WS满帽约14.035天，实际运行随既有月账/余额先到即停，不充值。

sender每候选新增独立header通常0–1免费HTTP（H=B可合格复用，B≠H需另核B）；registry/祖先核对尽量并入现有final MC3，同次外层call数不因subcall数算成多RPC，真实payload/耗时仍须trace。S0公共额外调用取决于触发市场/已缓存仓位数，实际负载UNKNOWN，设计按硬上限拒绝而不承诺241市场同时秒级处理。CPU/IO/调用延迟新增量UNKNOWN；本轮不另租机器/节点、不动RH资源。

## 6. 具体文件/规模与执行者（估算，非交付数）

| 归属/文件 | 业务增改行数量级 | 范围 |
|---|---:|---|
| 本线agy high：新`ops/c2/gen/scheme_a_t234/gen_c112_base_shadow.py`（以T224为基线） | 90–150 | 联合getLogs/carrier、两类分派、receipt调用方限流、helper接线；不覆盖旧文件 |
| 本线agy high：新`tools/base_liq/research/scheme_a_registry.py` | 100–160 | 完整四feed/vault/price/epoch证明与UNKNOWN |
| 本线agy high：新`tools/base_liq/research/scheme_a_candidates.py` | 120–180 | snapshot/replay lineage、B价HF筛选、证据sidecar/quote绑定 |
| 本线agy high：新`tools/base_liq/research/scheme_a_head_source.py` | 40–70 | 只读已批准本地WS fanout/有界paid fallback接口，sealed与pending分清 |
| 本线agy high：`tools/base_liq/research/s0_candidate_loop.py` | 40–70 | 独立live触发分支/显式H/B缓存键/每触发预算，无同一行空转 |
| 本线agy high：`tools/base_liq/research/position_pricer_b.py` | 35–60 | 新live context adapter，不改现有利息/清算/报价算术 |
| 本线agy high：`tools/base_liq/research/schema_validation.py` | 15–30 | 新schema明确识别/类型严格，不使旧schema成为可执行新候选 |
| t2-c112 luna：`tools/base_liq/research/s0_continuous.py` | 30–60 | closed_state引用资格与真实frame标记/本地head fanout，保签名函数不动 |
| t2-c112 luna：`tools/base_liq/sender/observer_fresh_gate.py` | 70–120 | 新类型registry身份验证、B/H严格绑定，保T227 |
| t2-c112 luna：`tools/base_liq/sender/sender.py` | 60–100 | B≠H输入/祖先/当前registry证据、严格MC3数组、S0引用对账；不改资金执行逻辑 |

本线非签名代码7文件约440–720行，t2资格/发送3文件约160–280行，合计600–1000业务行；指定离线测试约300–500行另计。不凑行数；若需改额外冻结模块、签名/key/nonce/合约/交易参数/数据迁移先报范围，不隐含授权。`s0_pipeline.py`生产启动器、watchlist、position_pricer_a算术、s0_shadow_sign和四paid模块本轮0行；运行接线以新stage配置文件供审，不改旧生产配置。

## 7. 验收与止步点

- 新文件和旧diff先扫禁删/自动清理调用；临时只mkdtemp保留，原账/offset/cache/gaps/样本全留，新唯一输出路径，不删除重建。三级spec首段必须写“unattended, execute the full authorized task now; do not ask Proceed; a plan alone is not delivery”，避免T232只计划退出；本条仍不替代任何用户权限。不跑unittest全仓发现：仅冻结名单driver，网络默认封死，最多两质量轮，第3轮一级裁；agy均high。
- 测试文件边界：本线新增`tools/base_liq/research/test_scheme_a_registry.py`、`test_scheme_a_candidates.py`、`test_scheme_a_head_source.py`，扩展同目录`test_s0_candidate_loop.py`、`test_position_pricer_b.py`；t2新增`tools/base_liq/sender/test_scheme_a_trigger.py`及`tools/base_liq/research/test_s0_closed_state.py`（新），仅对原`test_scheme_c_t220.py`/`test_sender.py`指定相关用例回归，不授权整文件Anvil/全仓发现。具体测试名在实现spec固定清单，任何依赖缺失先报告，不自动扩大suite。
- C类：非作者至少3不同市场完整raw链：API身份→S/重放→四feed/vault/price→触发log B→H报价→S0引用→sender核验；未知vault/代理状态必须拒。T233首100录制保留为条件log基准，不把它当已获HF证据。
- B类钱码沿用户分级：既有合约不变量一次复核前提不变，一次非作者high审diff+指定回归、一遍新机真实只读预飞，全部过才按已贴信封的版本规则交一级终审登记；不追加65min/3条自然机会前置，也不拿mock代真预飞。原报告基线1fail/1err明确对照保留，不为绿灯删测试或构建假artifact。
- 必测翻转：foreign feed/错market/错borrower/topic2↔3/配置升级无证/vault缺证或兑率变化/未知IRM/快照gap/B内已被清算/旧B0与重打时间/H=B、B+1、B+2/未来N==B或H/3→4块/6s/30s边界/错误MC3数量/STOP与ledger坏行/429共享暂停/费用预算耗尽。deadline保持原判据，所有拒例sign=send=0。
- 真机演练用新stage：无key、无签发、公共读取真实且总预算明确、paid和observer生产子进程用stub；实际money fullpath只读预飞在t2由用户原话范围内完成。采逐请求source/物理间隔/末读年龄/B/H/C/N/余量，不能带SKIP或UNKNOWN称PASS；健康/无机会只记原因，不伪造HF<1。
- 运行/付费试跑/新feed连接/生产S0或observer重启仍另以新SHA和具体run包交用户批，旧T216/T220/T233不复用。R5旧账不reset/不借用作为新无限预算；LIVE仍由t2按用户信封和本人原话核，不由c2发开批指令。

## 8. 本次交付及审批建议

正文+`SCHEME-A-COST-MODEL-T234.json`+独立用户总范围原文+用户t2写码原文。建议同时批准gen/S0实现与t2窄写码，避免等一侧完成才开另一侧。实现阶段可并行，但未批不派写；以可改变闸门的工作为限，上限4、无下限、不占RH资源。WS来源和S0引用资格是本稿主动标出的必要差异，不把T226 A恢复成获批方案。

官方依据：[MorphoChainlinkOracleV2源码](https://raw.githubusercontent.com/morpho-org/morpho-blue-oracles/main/src/morpho-chainlink/MorphoChainlinkOracleV2.sol)声明四feed/vault/sample/scale及price组合；[Base RPC说明](https://docs.base.org/base-chain/api-reference/rpc-overview)、[newFlashblocks说明](https://docs.base.org/base-chain/api-reference/flashblocks-api/newFlashblocks)。本轮只查静态文档/本地源码与算术，0链RPC/0付费/未连接WS。
