[ESCALATE] T070：保护/费用独审部分接受；M4新口径首轮有效n0，按一级17:24线索同作者续作。
时间 2026-10-14T17:28:58.825794+00:00。当前无真实交易/签名/部署/生产切换。
- AGY32185退出0/17:16:23后核实际报告/11662B manifest；独审report SHA0376c556ca3a3f684b3998db21fc0c6324904994640176c14c63c566406c4fd3；c2抽6原件SHA全match，2错误reason原件先前已独核，不把退出当8例测试全覆盖。
- 保留独审8既有Error(string)原因匹配及边界缺件结论；修正独审“5处不可变/常量地址匹配5/5”表述：source只poolManager一个immutable，solc id112有五处32B引用(start891/1933/2317/5735/10225)，不是五个独立immutable。
- 剩保护：动态嵌套回调重入、真实闪电贷本金欠还原子回滚、fake PoolManager callback、未建模hook拒。原lockedslot置2和MIN_OUT只证明对应早退，不证明前两件。
- route01历史费用代理/毛利差−4506619269543wei（按native/WETH名义1:1条件），n1/DEGENERATE，02/04新费未知；不据一条历史样本否定整个RH。native/quote转换依据及未来gasPriceCap另需绑定。
- 官方eth_estimateGas语义含parentchain折算gas，可用总估算替代不继承override的NI总gas；无须为分项拆分改线上RPC/另写压缩计算器，不重复加L1；估值不是实付或未来严格上界。[官方估gas说明](https://docs.arbitrum.io/arbitrum-essentials/how-to-estimate-gas)。
- 已派新增保护边界luna43877/launcher43875/guards43878,43879，17:22:51→17:40:51Z；仅本地孤立mock EVM/RPC0，不RPC覆写真实lender/token，不改受试冻结source，不再第三轮重复原8例。
- 已派02/04费与利润floor绑定luna44084/launcher44083/guards44085,44086，至17:40:52Z；新最多18历史RPC，共旧60/266788B累计最多78/120/64MiB、shared>=1.10s；只dummy覆写，prepare-only minProfit>=3×保守gas预算，不签发送。
- M4 29977实际luna首轮退出0/17:22:38，source blockpack a6dd1a54f1fcb5a84b581444caf908dbbe70f73aadaabd62b278dbba968a29ce已核；AMD原test4 1PASS、run4b exit0，smoke4b qualified0/2；两块是真的不同N，非20块。
- 独核smoke：88396814 12standard/skip6a1、route未供/池后态校验无；88396816 52standard/skip6a1，tx_idx38 gas20000000>16777216 → TxGasLimitGreaterThanCap。池槽oracle0、quote/sign全链n0，不报G1p50。
- 原ctx.cfg.spec=OSAKA且未设txcap。一级17:24新线索已入同作者R2：tx_gas_limit_cap=u64::MAX、禁blockgas/basefee/nonce/balance校验只SIMULATION_ONLY；prestate全部触及账户槽合并/缺单列；禁止放宽真实sender风控。
- 同会话UUID01a13b5f-8c8d-74c3-9ff9-fb39839f1976 resume已实际核CLI workdir/model/high/UUID相同；actual46420/launcher46419/guards46421,46422，17:26:20→17:44:20Z；沿原WT，唯一M4作者，不新起另一个作者。
- 先修2smoke+真实逐槽oracle+真实loop/testsign，再启动预登记20；20过正确性再扩200，最终10/15T12Z。AMD E5-2686v4 debug部分失败时延不能当node i4i G1通过/否决。
- M4首轮偏差/home/d3/rh存在性检查自报已登记 LIQ-M4-RH-METADATA-TOUCH-20261014，未读内容/未写为作者自述；新spec禁止该路径所有元数据访问，不因“AMD不是节点”自行宽化旧spec。
- 旧22439/22472已SUPERSEDED仅TERM模型，18min提醒不重派；32185独审截止提醒已处理。当前实核luna3/agy0<=4，原因=M4一级明确luna、合约2单资金安全计费例外；无下限不凑数。
- 原件入口 codex-t2/c2liq/rh-contract-remaining-gates-20261014T172248Z/items.json、m4-g1-same-author-resume-20261014T172620Z/dispatch.json；审计根6SHA在rh-protect-fee-independent-20261014T170619Z/root-review-acceptance.json。
- ETA：保护/02/04fee 17:41Z首件，M4 17:44Z首checkpoint；原件过后马上新增独审并交部署闸汇总，过闸即报一级等待用户本人确认，不承诺部署时点。部署后早退冒烟六项仍T066，旧零值探针信封不覆盖合约call。
