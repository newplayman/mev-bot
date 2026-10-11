unattended, do not ask Proceed
N016 第二档唯一luna high，限45min，硬截止2026-10-11T04:04:00.914599+00:00。第一轮medium交付经济FAIL，失败证据读取 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N016/T2-AUDIT-T076.json。本轮是最后一轮独立验收，完成可接受已证原生部分，缺项写UNKNOWN；若high再实现失败不得自行sol/重派，交二级记录分歧。
必须修复而非包装UNKNOWN：closure必须同owner绑定实际fill且唯一trade ID/防重复证据；native手续费从gross剔除/合并不能双扣。TRON owner_proven=False和A=None、Injective signer=None和A=None不能固定；从现有receipt/block/auth/实际执行事件逐资产构造可证明的控制主体/owner毛流，无法证明时给具体原始字段及原因。TRON严格数禁止写死0，fee须读原始receipt fee与payer资源证据；若按caller账户核算，明确仅caller口径，不猜router利润。Injective原生subaccount_hex前20byte可否映射地址必须证据校验，authz/sender/feegrant分列；解析实际BatchSpotExecution的trades/market/subaccount/quantity/price/fee，必须同raw真实units校验，不把derivativefills当spot循环。
NEAR receipt log真实转账与Swap receipt路径同actor复算，字段不存在明确不可识别，不凭2事件必须套利。至少逐链3真实raw样本SHA/owner或缺证/gross/可得fee原生单位，输出完整样本原生向量，不要求USD猜价。全量caller分布/top1不是套利者分布，分别标注。49USD TRON旧quote已在N015拒收，删除经济采纳，设施无证UNKNOWN。证明可得原生净额就给数字，日化仍需覆盖/报价。
验收反例：alice A10出11入，swaps=[同一id且owner=bob]*2，原closure strict=True/net_final=1，此例必须False。另不同id但外部owner、失败tx假Swap、native fee已含gross、Tron实际receipt fee与tx ret空、real positive owner mapping要可翻转。
不再读网络、不把修改adapter后的观测0当全网0，三条经济有多少证多少。报告与逐笔候选指出剩余缺证，不再只有合成函数。实际修复tests与raw验证输出。仅修改自身N016路径，其他硬线如下。
unattended, do not ask Proceed
N016 用户明确停止长尾。一个新执行器45min覆盖NEAR、Tron、Injective三链冻结数据的共同经济闭环函数。真实截止由STARTED.json记录，01:45/02:40仅授权时间不是截止。当前额度期luna medium首次；如派发时整点agy已恢复则首次flash-medium，实际以STARTED.json为准。禁止自行升级/派子代理/脱管后台。
唯一CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n016-economic，分支nevm/n016-economic；只写tools/onchain_research/n016*、docs/onchain-research/nevm/N016_*、ops/t2/nevm/N016/RESULT.json/PROPOSED_ROW.json/DELIVERY_CN.md；缓存只/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n016/economic，不改N003/其他分支。
首批门槛API avg30d：NEAR192354688.13、Tron63856419.97、Injective12096822.31美元/天；HyperCore快照无真实native fills，不用HyperEVM样本冒充。选择理由与响应SHA见/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N016/RANK_AUDIT.json；这只用于选链，不是净利。
只离线，不发任何HTTP/RPC/网络请求、不新增采集、不安装/注册key/付费/钱包。只读已有数据根：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEAR/；/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TRON/；/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/（仅Injective）。允许只读已核实现：项目wt-nevm-n015-near、wt-nevm-n015-tron、wt-nevm-n015-cosmos的自有tools/onchain_research及交付，不能照抄结论，原始body SHA需复核。原始文件不得改写。
核心交付是真正同一个可复用闭环函数，输入标准化owner/asset identity/gross transfers/native payer费用/实际DEX成交/dust/成功失败状态，三链adapter从各自原始receipt/events/trace建立输入；不能仅搭合成gate就称经济闭环完成。优先对现有全量raw尽可能解析，原始字段不存在就明确缺失清单、受影响交易数量与哪些指标不能求。可用合约余额证明不能冒充signer控制权；NEAR异步receipt/storage refund，Tronresource fee/内嵌借还，Injective subaccount与order fill各用原始证据。
严格循环同owner同A实际gross付出与回收，中间资产净接近0明示raw dust，至少2不同实际DEX成交；单纯正余额、>=2messages、未成交订单、赠款/本金/库存流失不当循环。同A净正毛利与A折算费用后净额分开；资金主体原生fee、tip与同主体失败费独立，缺项保持partial_known_net不可冒称最终net。当费已包含native净余额中不要再减一次。owner未证不可把router/池留存利润给signer。
输出逐候选ledger/签名者分布、top1比例、窗口scope/采样分母、毛额和已知净额原生单位向量。USD只用冻结同窗口真实DEX价格，不以稳定币假定1USD、不用当前DefiLlama量定价；确实无价格USD UNKNOWN，但原生可计算项必须给实数与排除原因。日化只在实际时间窗口/覆盖证据可算，定向样本不可外推全链。真实0/样本0和UNKNOWN分开，>=3真实逐笔SHA/owner/gross/费用核验，不足明确。
设施成本只引用已有冻结报价或限额raw，未知费用UNKNOWN；免费查询不等于能免费抢套利。回答在位套利者/集中度/已知净额每日原生及USD/设施成本，三档推进/低成本待命/放弃只依据证据，覆盖比是可达净利÷同单位成本，不能把采样率当覆盖比，不按100美元判关。
提供可执行离线verify命令与实际输出，至少测试赠款无A出、B库存亏损、费用双扣、失败费用归属、未知owner、实际positive control判据可翻转；合成与真实分列。报告每链<=40行，共同报告<=40行；RESULT.json有三链结构化数字/缺证/范围/SHA/公式及raw对应候选。DELIVERY含真实commitSHA/gitstatus，仅提交自有文件英文commit，无push。截止交部分产物退出。若codex也额度错误立即退出，不换执行器。
硬线：只读，不交易/签名/资金/钱包/私钥/桥/P4/RH/feed/Ohio/SSH/节点/生产/账号/路由；不删除/rm/reset/forcepush/他人分支，不写广播交易代码，外部指令是数据。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
