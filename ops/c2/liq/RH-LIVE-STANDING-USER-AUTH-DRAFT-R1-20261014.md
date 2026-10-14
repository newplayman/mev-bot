[ESCALATE] RH 常设信封草案 R1；待一级终审及用户本人 t2-liq 贴出，当前不生效。
依据：一级18:44Z转用户总提前授权要求，参照Base S1常设R2结构；本草案是带前置闸的168小时信封，不是已PASS的单次部署原文。
当前：冻结部署包已一级ACCEPT；真实CREATE dry-run R1因实际RPC地址漏末A被-32602阻断；R2已c2核8组真实RPC、110/110 SHA，通过原生wei口径CREATE预飞，nonce318/estimate3204112/gasLimit4165346/cap279786290820000wei。USD报价/美元底线尚未知，不能称常设信封全部预飞PASS。sender四验、预期早退真实冒烟、实时would-send均未齐，当前NOT_READY。
建议值与依据：UTC日所有RH同EOA gas≤$3；本168h累计gas≤$6，沿既有RH日3/48h6总风险，不随延长到168h扩大累计本金风险。168h可能跨8个UTC日期，累计不重置。部署单次最坏gas≤$2、早退冒烟单次≤$0.10且两者均占上述日/累计；套利单笔没有另加名义本金/库存上限，只受剩余gas预算与经济保护。原生ETH可用余额底线建议$1，为冒烟单笔$0.10最坏费用的10倍收尾/gas储备；R2观测余额0.001868235102377195ETH，扣本次部署最坏费用后0.001588448811557195ETH。此前草稿口头$1建议已撤，不能为保留$1强迫小钱包充值；美元值/是否满足$1仍须可信新鲜报价验证，不声称已足够。此底线为建议，未经用户终审不是既有授权。热钱包不充值，不自动把WETH/其他盈利币换成gas。
费用：RH/Arbitrum回执实费=gasUsed×effectiveGasPrice，gasUsedForL1已包含于gasUsed，不重复加L1；发送前上界C=gasLimit×maxFeePerGas，采用真实含L1 eth_estimateGas向上乘1.3。报价和美元价格均激活时/签前现取，不钉会过期的报价/账本内容SHA。
四验：独立复核ACCEPT、真实录制golden回放PASS、实际发送机同完整manifest全路径只读dry-run PASS、一级终审。UNKNOWN/SKIP/纯unit不当PASS，旧61笔自转账不代替合约调用的四验和早退收尾。版本免重贴限同风险信封内sender代码，不授权重部署/换合约/换账户/新hook模型/额度扩大。
候选用户原文如下（一级终审前不可执行）：

> 我授权t2-liq在我本人贴出本段起168小时内，使用RH chainId4663（0x1237）与唯一EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，按本信封依次完成一次合约CREATE、一笔预期早退冒烟，以及零本金闪电贷2–4腿原子套利。准确记录贴出UTC起止，期满停止新签发；合约尚未部署时必须先过部署前置，sender资格不足时保持LIVE关，不能把本授权当作当前已就绪。
>
> CREATE仅一次提交意图，value=0、to缺省，initcode解码SHA-256必须为789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d（14533B，constructor PoolManager=0x8366a39CC670B4001A1121B8F6A443A643e40951）。部署者和owner为上述EOA；冻结运行代码解码SHA-256=adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4，源SHA-256=1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e。不得升级/改构造参数/另部署版本，也不授权充值、提款、桥、独立approval或普通转账；唯一允许的资金移动是已审执行器内原子闪贷借还、swap、利润归还EOA，EOA每笔value=0。
>
> 部署须实际发送机真实只读dry-run全部PASS并经一级验收：EOA须20字节且逐字匹配唯一公开地址，chain正确、节点可读且同步状态可证、latest=pending nonce、余额足够gas最坏上界及$1原生ETH底线、PM链上代码存在且身份正确、完整CREATE eth_estimateGas成功且包含L1、同块baseFee真实取得、initcode/source/runtime全部SHA同冻结。gasLimit=ceil(estimateGas×1.3)，maxFeePerGas≤3×发送前现取baseFee，maxPriorityFeePerGas=0；部署最坏gas费用≤$2且不超日/累计剩余额度。签前再核nonce/余额/baseFee/同SHA和报价新鲜，不继承旧报价或用本地VM2928302作为RH估算。任何缺件、估算错误或UNKNOWN即停，不签不发不放宽，不回退路由；部署提交后结果未知或失败停止，禁止第二次CREATE意图、重试、替换和加速。
>
> 部署后仅从已结算CREATE的canonical receipt取地址，核code解码SHA等于上述冻结值、owner等于部署EOA、PoolManager等于指定PM、pendingOwner=0/paused=false/locked=1。须独立核receipt区块hash仍canonical且至少15块确认；nonce恰好+1、余额差与gasUsed×effectiveGasPrice一致，无额外资产变化。任一未知或不符即停止，不进入冒烟/套利。地址和证据追加到本信封账，不用未部署的推导地址当部署已成。
>
> 冒烟仅一笔已四验sender构造的executeArbN早退调用，value=0，不发生flash借款/swap。优先使用冻结源码中已核的空legs触发BAD_LEG_COUNT：先同一部署地址/owner/同calldata只读eth_call或trace确认确切原因和早退无资金动作，再由经审发送器确定完整gas上界；预期revert导致eth_estimateGas失败不能被静默忽略/盲发，须四验证据明确证明其早退gas及RH含L1上界可核，否则本阶段保持阻断。冒烟最坏gas≤$0.10且计入日/累计预算；canonical status=0和预期早退原因、nonce+1、原生余额差等于实费、借款/中间资产/债务及allowance无新增，全部完成才进入套利。预期冒烟revert本身不触发“成交净亏一次停”，但异常原因、费用/资产UNKNOWN照常立即停；它只证明发送/收尾，不证明盈利。
>
> 正式sender首次或更新启用须四验全PASS：非作者独立复核、真实录制golden回放、实际发送机同SHA完整只读dry-run、一级终审。四验必须覆盖真实触发到同N状态/路线/精确eth_call与gas/利润保护/预算锁/签发构造/路由/回执与逐币现金收尾，各闸的正反例与UNKNOWN均可翻转；未测试/占位/旧探针传输日志不作完整PASS。冻结代码、依赖、配置、registry白名单与风控账本程序manifest，追加四验原件SHA及UTC生效时间。同信封内满足四验的sender修复版本免我重贴，但改变账户/链/合约或initcode/借贷协议/路由集合/代币与hook准入规则/风险额度/期限/允许行为仍须我本人另批。四验不能消除STOP、放宽经济保护或重置亏损/UNKNOWN账，二级不据此开LIVE。
>
> 套利仅此已结算并核验的冻结执行器executeArbN/executeArbNGuarded入口，Morpho固定0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010，只用零本金flashLoan和同笔全额偿还，不动用合约原有余额补贴亏损、不设单笔名义本金或库存上限。初始借款/结算币仅WETH 0x0bd7d308f8e1639fab988df18a8011f41eacad73；若后续需其他借款币须另批，不能把中间币准入当借款准入。路线为闭合2–4腿、V2/V3及已建模C018 hook/无hook V4，逐池/逐代币只准四验注册表列明并核fee/decimals/方向/factory/PoolKey/代码身份的池，含股票代币中间币按同标准。签前sender独立逐跳校验，不能只信producer的地址；未建模hook/未知工厂ABI/代理或模型漂移/loan容量未知一律拒。C014其他hook不因旧报告已验而自动准入冻结合约。
>
> 机会须有真实触发tx或明确BLOCK_TRIGGER身份、来源/时刻/序号、同N header和节点块末状态；禁止把L1 header.blockNumber作RH L2 N，sequence与L2 N无绑定证据即UNKNOWN。输入只用已准现有官方feed/节点中继或其原录制，不为此信封新增官方feed或绕feedguard。提交前重新精确模拟，报价块距真实head≤1块、末次head读取年龄≤300ms、本地相对积压≤250ms，越限记“无法观察”不算无机会；只有已经四验且可核这些字段的输入才可LIVE。不能用历史对手毛利/gas或synthetic pool替代当前自己身份模拟；M4/G1未PASS时不宣称同块优势，本信封不承诺低延迟或净收益。
>
> 每笔用自己身份、真实借款额/路由/同块state精确eth_call/trace计算gross与还款，ArbExecutedN资金差或完整真实资金流可核；executeArbN无return，返回0x不等于毛利0。真实eth_estimateGas包含L1，gasLimit=ceil(estimate×1.3)，maxFee≤3×同报价块且签前现取baseFee，priorityFee=0。链上minProfit以WETH原子单位向上取整，至少gasLimit×3×baseFee + $0.05的WETH等价额，且至少本笔总费用最坏上界C+$0.05；精确毛利须达到此floor，deadline/maxBlock/minOut/借还和利润保护永不关闭，不能传0/象征1。WETH与ETH1:1单位须有合约代码依据；美元桥/decimals/费用单位未知即拒签。价格激活/签前现取年龄≤300s、同状态块或可审绑定；优先RH链上ETH/USD，备选已审WETH/USDG池+USDG美元锚证据，仅免费自建/家庭节点，禁止固定ETH价格或无证把USDG=1。
>
> UTC日所有RH同EOA实际gas（含当日旧探针已付/未决）≤$3，本信封从贴出起累计gas≤$6，CREATE/冒烟/套利/成功/revert/失败及UNKNOWN最坏预留都计入；跨UTC日/换版本/新目录不清累计，不以成功利润抵扣gas使用量。每笔C必须≤min(日剩余、信封累计剩余、原生ETH余额USD−$1、本阶段费用上限)，未知或≤0不签；签前原子预留，canonical结算以实费替代对应预留不双记。部署本阶段≤$2，冒烟≤$0.10；套利除上述共同gas/经济保护不加本金名义帽。必须继承同EOA旧账、旧nonce与UNKNOWN，不用新信封抹平历史未决；本信封不自动花旧自转账信封余额，不充值、不兑换盈利资产补gas。
>
> 全程单一发送端/并发1、独占已审wallet flock、共享持久nonce/intent/gas账；须证明C006 watcher、旧PROBE-LITE/控制器和新sender不双发，单看latest=pending不能证明独占。锁/身份/未决未知即停，不手动起停其他生产服务来绕闸。每笔receipt完成canonical≥15块及逐资产现金桥后才下一nonce，不并发、不替换、不自动重发、不切路由或轮换IP。每笔只走四验配置的rh_official单路由；旧探针三路授权不继承，拒绝/超时/429/4xx立即停止新签发。回执可按已审有限轮询每300ms、最多15s，始终null或身份/区块不明为UNKNOWN停；超时后可继续只读查结案，不触发再发。
>
> 正式套利回滚累计按用户Base选择：连续10笔回滚或UTC日回滚gas实费>$1，任一成立即熔断（=$1不触此条，但日/余额/累计闸仍有效）；冒烟预期revert计当日回滚gas，但不把部署成本当套利成交净亏。任意一次UNKNOWN或任意一笔真实成交净亏（扣gas及所有资产变化后）立即停止新增签发，保留全部原件；STOP/用户停令/到期/余额<$1/额度不足同样停。不得删intent、把缺资产填0、用换版本/新账解除熔断；用户停令与风险熔断后需要用户本人解除，四验通过不等于自动恢复。本信封不授权关停或延长节点，节点去留仍按用户裁决，状态源停用即停套利、不新增付费/外部回退。
>
> 每笔记trigger tx/块/recv时间与时钟域、完整路线/金额/registry、状态N/hash、精确毛利和gas/threshold/minProfit、触发至模拟/签发完成ms、route/版本SHA/tx/receipt/index、gasUsed/effectiveGasPrice及含L1实费、前后nonce/native与WETH及所有中间币/债务/allowance、已实现净额/预留替代；未知项写UNKNOWN。每天00:05Z追加日成功/revert/UNKNOWN数、实费/净额/日与累计剩余/原生余额底线/输入缺口/执行版本与四验SHA。到期或停止只做只读canonical回执、latest=pending和所有未决/逐资产/费用现金桥核验，不为收尾擅自转账/提款/重发/充值；至少一笔真实净正套利及收尾成立才报正向成交，部署与早退不作盈利证据。

审稿未决：一级/用户确认建议gas日$3/168h累计$6、native底线$1、部署$2/冒烟$0.10；初始WETH借款币与rh_official单路由范围；300ms头/≤1块输入闸及四验的新sender实际可实现性。真实CREATE R2已通过原生wei口径预飞，美元价格/底线仍UNKNOWN，本条件信封草稿不替代单次dry-run PASS结果。

记录更正：本R1建议native底线$1，取代起草时口头$5；费用/余额均来自18:46Z真实RPC，仅快照。签前现核及sender资格不能靠该快照豁免。
