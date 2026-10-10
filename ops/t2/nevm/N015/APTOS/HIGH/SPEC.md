unattended, do not ask Proceed
任务N015-APTOS，只读普查；用户已授权，执行器gemini-3.8-flash-high，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-aptos；独立分支nevm/n015-aptos。
目标：Aptos：Move交易、sender资产余额/事件、gas及同actor失败；识别主流DEX真实swap调用。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_aptos*、docs/onchain-research/nevm/N015_APTOS_CN.md、ops/t2/nevm/N015/APTOS/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z-high（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/APTOS/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/APTOS/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/APTOS/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

本次v2第二档high一次；上一medium源710e24d9519e100e61a7677150962c4690065604普查不合格，3raw仅sender/status/gas可核。失败细项：["7 strict candidates defined only actual_profit>0 + swap event count>=2; no same-A/in-out/dust proof", "top1 29.3808 computed from maximum single transaction; all candidates same sender so signer share is100% in that subset", "flash actual_profit denomination/loan repayment/beneficiary missing balance reconstruction", "priority tips=gas_used*(gas_unit_price-100) assumes100 baseline without source; not independent transferred tip", "57 actor ledger is targeted selection, not full-chain random estimator"]
优先只读复用冻结缓存/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z，先备份旧RESULT/报告到新data目录（不删除）。逐笔给同资产A流出/流入/借款与偿还/所有中间delta及dust，映射actual_profit事件币种、是否已经扣费用与真实受益人；不能凭字段名字等于实现利润。flashloan偿还方向与sender所有权不明写UNKNOWN并排除，勿把利润事件+2swap直接说严格循环。正确按signer聚合top1和数/金额份额，目标单actor子集不能总体推断。手续费gas_used*gas_unit_price只扣一次，基准100未知不得称差价为小费；竞争指标gasprice分布可直接列。价格/DefiLlama90d/rawSHA时间可核，商业报价无证UNKNOWN。输出离线3例含1失败断言和实际命令输出，报告<=40行。冻结近1h窗口保持已采raw、不新增全量大采集；45min硬截止。不预填PASS/净正/净负；原安全硬线不变。
