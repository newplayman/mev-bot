unattended, do not ask Proceed
任务N015-HYDRATION，只读普查；用户已授权，执行器gemini-3.8-flash-medium，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hydration；独立分支nevm/n015-hydration。
目标：Aptos：Move交易、sender资产余额/事件、gas及同actor失败；识别主流DEX真实swap调用。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_hydration*、docs/onchain-research/nevm/N015_HYDRATION_CN.md、ops/t2/nevm/N015/HYDRATION/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYDRATION/20261010T212613Z（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/HYDRATION/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/HYDRATION/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/HYDRATION/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

LATEST CHAIN TARGET (replaces inherited target sentence): Polkadot Hydration链（非重跑Cosmos）：公开Substrate RPC/WS、block/extrinsic/events，Hydration Omnipool/Stableswap/Router实际多跳和sender同资产首尾闭合。先核免费历史/event decoding可得性；费用含transaction payment及同actor失败，asset decimals来源。不要混Polkadot relay与parachain窗口。至少三raw例/不足声明；XCM跨链单列非原子。适合比较3/4跳路由与低费链可达性。
N015首批限定验收后自拟第二批未触达网络；用户已授权广覆盖，理由是不同执行账本/原子性和路由生态。不要套用Aptos或EVM机制，先官方来源核实。每份原始HTTP/RPC完整bytes落盘并记SHA/UTC/方法/status/latency，未知限额<=0.5rps；45min总预算、<=2GB缓存。概率抽样vs锚点分别统计，不用net<0与net>0集合交集冒充A出入，要实际gross out/in分别累计，中间dust/归属缺证标UNKNOWN。没有可验证循环直接可得性+真实排除例交付，不强行0/净正。报告<=40行+RESULT/拟N003行/交付英文commit。不可注册账户/key、付费、签名/发送/钱包/私钥/桥/RH/SSH/node/router/delete/reset/forcepush，不派子代理，不升级。


v2本轮codex gpt-6-luna medium一次45min，medium/high各失败一次；high rc3无新产物，旧报告strict0/1508全覆盖/价格量代理全部未验。CWD唯一 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hydration-luna，分支nevm/n015-hydration-luna，冻结原缓存 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYDRATION/20261010T212613Z 只读。本轮0网络请求、不改旧数据，新输出 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYDRATION/20261010T212613Z-high-luna。41个非空raw extrinsic块+human events缺原始SCALEevents/metadata证明，不能自行补虚拟数据，原解码字段只能标derived/provenance UNKNOWN。优先3例extrinsic hex/账户/fee/tip/asset事件和路由变动对账，actualFee包含tip与否没有runtime原始proof就分列UNKNOWN不双扣。strict0静态结果改UNKNOWN，不能靠仅不同asset_in/out证明完整所有资产闭合与DEX/借还归属；无完整raw资产证据可raw-only+UNKNOWN有限合法交付。禁止继承1508全覆盖/3058总量、90d量/价格常量；可得性/覆盖/全actor失败成本/净额缺证UNKNOWN。实现纯离线tri-state规范化owner/gross/dust/2actualDEX门；显式合成正例与错owner/库存损失/单DEX/费用重复计/缺rawproof负例。报告<=40行，3真实raw一致性及derived字段来源边界清楚，自己的n015_hydration工具/报告/RESULT/行与英文commit。全部原硬线继续有效。
