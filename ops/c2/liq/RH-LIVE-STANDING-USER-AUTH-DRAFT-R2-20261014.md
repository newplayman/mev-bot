[ESCALATE] RH 常设信封 R2 候选终审稿；只在一级终审后由用户本人 t2-liq 贴出才生效。
依据：REVIEW-T1-RH-STANDING-R1-20261014T1905Z.md 四条必改；本R2替代R1，当前无部署/签发，正式sender与早退轻量路径仍须相应内容验证。
已通过原生wei CREATE预飞；c2又只读独核当前wallet inode/无holder、C006同步invoke受同FLOCK包裹，条件互斥准入成立，不能称C006永远不能发。
费用参数建议（全部为确定性原生wei，不随USD变动）：UTC日所有RH同EOA gas≤1000000000000000（0.001ETH）；168h本信封累计≤2000000000000000（0.002ETH）；CREATE单次≤300000000000000（0.0003ETH）；早退单次≤30000000000000（0.00003ETH）；native余额保留底线≥400000000000000（0.0004ETH）；日套利回滚gas>390000000000000（0.00039ETH）或连续10笔触熔断；链上minProfit额外WETH余量固定20000000000000（0.00002WETH）。取各闸较紧者，不充值。
阅读参考而非现价：ETH=$2509.715取既有C020-FINAL-USER-AUTH-TEMPLATE.md中Coinbase报价区间$2384.22925–$2635.20075的中点；不声称当前有效报价。上述日/累计/部署/早退/余额/回滚/利润余量按该历史参考分别约$2.509715/$5.01943/$0.7529145/$0.07529145/$1.003886/$0.97878885/$0.0501943，仅帮助阅读；签发不读取/依赖USD，额度不会因币价/日切/换版本而放宽。
CREATE已核原件引用A：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-deploy-address-validated-r2-20261014T184217Z/root-r2-audit-20261014T1853Z.json，SHA256=a2bdf778a02c19a09c175ab5027672182353a101befc31a4e2098fe9dbf1ac0f（一级已ACCEPT）。估3204112/gasLimit4165346/baseFee22390000/maxFee67170000/总cap279786290820000，nonce318，余额1868235102377195wei仅18:46Z快照，不钉动态值。
互斥引用B：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-standing-wallet-mutex-20261014T190514Z/root-mutex-ast-and-lock-20261014T1925Z.json，SHA256=021fda294b7e927dc882389e73d6f1f79c1def2c7ff8c364330ebac3bf137495；三级投影原件/evidence另见WT wt-liq-rh-standing-wallet-mutex-20261014T190514Z/ops/c2/liq/evidence/audit_r2_wallet_mutex_evidence.json SHA1e44269775485a5ec547025cfe618de7d8c78f0dd28530802b19edae73f51c81。
互斥边界：watcher.py5940848cab931834fba392c438d4901299828fb1e08734e717bc2ed560e99edf，runner99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef同accepted配置；L403–412同钱包LOCK_EX|LOCK_NB围住同步run_one→invoke→subprocess.run。C006仍root_live=true/进程存活，不以预测文件0B作为永久停止证据。
以下候选用户原文（需一级终审后本人贴）：

> 我授权t2-liq从我本人贴出本段的准确UTC起168小时内，在RH chainId4663（0x1237），仅用PROBE-LITE EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，依下述前置闸完成一次CREATE、一笔预期早退冒烟及零本金闪电贷2–4腿套利；EOA每笔value=0。记录UTC起止，期满不新签发。本信封生效不是工具当前已就绪；对应阶段资格不足保持LIVE关。部署前置已引用A根审计及冻结包经一级ACCEPT，我贴出的同一轮内t2-liq完成签前现核、独占锁和限额检查即可部署，不再等待会后一级“验收/继续部署”接力。
>
> CREATE仅一次提交意图，to缺省、value=0，initcode解码SHA256=789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d（14533B，PM0x8366a39CC670B4001A1121B8F6A443A643e40951），源SHA1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e。构造owner=上述发送EOA；预期getCode解码SHA=adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4。不得换initcode/owner/构造参数、升级合约或重部署。key仅t2-liq按既有安全文件引用加载，不打印/复制；不授权充值/提款/桥/独立approval/普通转账，除受审原子借还、swap、利润归还EOA外不动资金。
>
> t2-liq在本人贴出的同轮，先核引用A/B文件SHA、代码/配置/依赖/registry及冻结initcode SHA、EOA20字节精确身份、chain/节点同步、PM代码身份、nonce latest=pending/旧未决与intent清楚、native余额与持久gas账；再真实现取完整CREATE eth_estimateGas（含L1）、baseFee及各时间戳，不把旧nonce318、旧报价或本地2928302当现值。gasLimit=ceil(estimate×13/10)，priorityFee=0，maxFee≤3×签前现取baseFee；可取不高于3×baseFee且满足全部固定wei预算的maxFee，低于当前baseFee则停，不能削gasLimit绕预算。CREATE C=gasLimit×maxFee≤300000000000000wei且≤日/累计/余额可用最紧余量，未知/错误即不签不发，不重试/替换/回退路由。所有签发只rh_official单路由，不继承旧探针三路集合。
>
> 同轮获取并跨构造、签名、提交、canonical结算全程持有/home/ubuntu/ohio_research/probe-wallet.lock独占LOCK_EX|LOCK_NB；失败即停，不自行获取/释放别人的锁或杀进程。引用B仅证明快照及同锁源码；实际开批须核路径/inode/持有者、C006 watcher/config/runner SHA不漂移、旧Lite live_enabled=false且旧控制器无其他EOA发送端，所有nonce writer受同锁。C006可继续守候，但新sender持同一inode时其LOCK_NB必须跳过；锁文件身份变化/其他sender绕锁/未知即停，不把当前无holder或latest=pending当永久独占。不得手动起停feed/producer/C006等生产服务来绕闸。
>
> CREATE后取canonical receipt确认≥15块，核code解码SHA=冻结、owner=部署者、PM正确、pendingOwner=0/paused=false/locked=1；nonce恰+1、原生余额差=gasUsed×effectiveGasPrice、无额外资产变化。推导地址不是已部署证据。结果UNKNOWN/失败/字段不符立即停，无第二次CREATE意图；仅只读追结案，不替换/重发。
>
> 早退冒烟允许经审轻量合约调用链，不等正式套利四验；其三验必须全PASS且同SHA：非作者独立复核ACCEPT、实际发送机全路径只读dry-run到签名前一步PASS、一级终审。golden不适用于这个纯早退负例，不额外以golden卡冒烟。三验齐后仅一笔executeArbN空legs触发已核BAD_LEG_COUNT，value=0，不发生flash借款/swap；必须先对同部署地址/owner/同calldata核预期revert点与RH含L1最坏gas可证。eth_estimateGas预期revert不能被忽略而盲发，缺gas上界则不签。C≤30000000000000wei并占日/累计；canonical status=0/预期原因、nonce+1、余额差实费、借还/中间资产/债务/allowance无新增全核后才进入套利。预期冒烟revert本身不是套利“成交净亏”，但异常原因/费用或资产UNKNOWN仍一次停，实际回滚gas计当日回滚账。
>
> 正式套利sender首次/修复版本仍须四验全PASS：非作者独立复核ACCEPT、真实录制golden回放PASS、实际发送机同完整manifest全路径只读dry-run PASS、一级终审。须覆盖真实触发→同N块末状态→路线/自己身份精确模拟→gas/minProfit与预算互斥→签发构造/路由→canonical逐资产收尾，UNKNOWN/SKIP/纯unit/旧61笔自转账不当全PASS。每版记录源/依赖/配置/白名单manifest/部署codehash、四验原件SHA和UTC生效时刻。同信封内四验修复版本免本人重贴；改变账户/链/冻结合约或initcode/借贷协议/路由集合/借款币或hook准入规则/固定wei额度/期限/允许行为仍须本人另批。四验不解除STOP、熔断或未决，不授权二级动钱包/开LIVE。
>
> 套利仅已核部署合约executeArbN或executeArbNGuarded，固定Morpho0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010，初始借款/结算币只WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73；其他借款币需本人另批。零本金flashLoan同笔全额还款，不动合约原有余额补贴亏损、不设本金/库存名义上限。只闭合2–4腿V2/V3及冻结合约已建模C018 hook/无hook V4；股票代币可为审定中间币。逐池/币只四验registry列明且fee/decimals/方向/factory/PoolKey/代码身份可核者，sender独立逐跳校验，不仅信producer。未建模hook/未知工厂ABI/代理或模型漂移/贷款容量未知即拒，C014其他hook不自动准入。
>
> 触发须真实tx或明确BLOCK_TRIGGER及来源/recv时钟/序号；不得把L1 header.blockNumber用作RH L2 N，sequence无绑定证据即UNKNOWN。只复用已准feed/中继/原录制，不为信封新增官方feed或绕feedguard。发送前精确模拟的状态块距真实head≤1、末次head读取年龄≤300ms、相对积压≤250ms，未知/越限记“无法观察”不发；四验给出实盘机路径真实可达分布，没达到就如实NOT_READY，不宣称同块优势。历史对手盈余/gas/合成池或跨epoch状态不代替当前自己身份模拟。
>
> 每笔精确核真实借额、全部路由、贷款容量/同笔还款及自己gross，用ArbExecutedN或真实完整资金流；executeArbN空返回0x不当gross0。真实estimateGas含L1后gasLimit向上乘1.3，maxFee≤3×签前baseFee，priorityFee=0。链上WETH minProfit固定至少gasLimit×3×同报价块baseFee + 20000000000000wei，且不得小于C+20000000000000wei；精准gross必须达此floor。WETH18decimals与ETH1:1原子单位有代码身份依据，deadline/maxBlock/minOut/还款/利润保护一直开启，不传0/象征1，不用旧receipt effectiveGasPrice冒baseFee。利润余量是固定0.00002WETH，不再读取实时USD/ETH报价、USDG美元锚或做USD转换来放行。
>
> UTC日全部RH同EOA gas（含当日旧探针已付/未决）≤1000000000000000wei，本168h信封累计≤2000000000000000wei，成功/revert/失败/CREATE/早退/UNKNOWN最坏预留全部计入；168h可跨8个UTC日期，日切不清累计，利润不抵扣gas。原生ETH签前保留底线400000000000000wei。每笔C≤min(日剩余、累计剩余、native余额−底线、CREATE/冒烟阶段上限)，取较紧者；若余额成为更紧闸，不充值/换币扩大它。原子预留→canonical实费替代同笔预留不得双记；继承旧nonce/intent/未知，不用新版本或目录抹账。实费=gasUsed×effectiveGasPrice，gasUsedForL1已含gasUsed，不另加L1，不依赖USD记账才能签发。
>
> 发送并发1/单nonce，receipt canonical≥15及逐资产收尾完成后才下一笔；不加速/替换/重试/自动换route/IP。拒绝/HTTP429/4xx/提交或nonce资产结果未知即停新签发；回执只审定有限轮询每300ms最多15s，超时UNKNOWN停，随后仅只读结案。正式套利连续10笔revert或当UTC日回滚gas>390000000000000wei任一熔断（等于该数不触此项，其他额度仍有效）。任何1次UNKNOWN或任何1笔套利成交净亏（所有资产变化扣实费后）立即停，保留STOP/现场，不用换版本重置；预期CREATE与早退成本计gas而非成功套利净亏。用户停令/到期/余额低于底线/额度不足同停，风险/用户停令须本人解除，不自动恢复。本信封不授权关停/延长节点或新增付费状态源，节点不可用就停套利。
>
> 每笔记trigger/hash/N/recv UTC及mono时钟域、路线/金额/registry/stateHash、自己gross/estimate/fee上界/链上minProfit、全栈分段ms、route/版本SHA/tx/canonical receipt/index、gasUsed/effectiveGasPrice/native实费、前后nonce/native/WETH与所有中间币/债务/allowance/净额/预留替代。每日00:05Z追加成功/revert/UNKNOWN、日/累计gas剩余、native余额底线、输入缺口及版本/四验SHA；USD可作离线参考但UNKNOWN不冒0，也不让签发等待USD。到期/停止只做只读回执/未决/nonce与逐资产现金桥收尾，不擅自转账/提款/再发/充值。至少一笔真实净正套利及收尾才报正向成交，部署/早退不作盈利。

一级审稿摘要：本R2已覆盖1引用A+同用户轮现核无会后接力；2全部固定wei及WETH余量，不依USD；3引用B真实锁/源码条件准入，同轮必须持独占锁；4早退轻量三验、正式套利四验。其他借款币仍需另批；300ms/250ms路径四验须实测可达。当前没有实际发送/部署/冒烟轻量三验全收口，用户已睡，不唤醒。
