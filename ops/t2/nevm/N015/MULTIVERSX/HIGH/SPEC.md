unattended, do not ask Proceed
任务N015-MULTIVERSX，只读普查；用户已授权，执行器gemini-3.8-flash-medium，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-multiversx；独立分支nevm/n015-multiversx。
目标：Aptos：Move交易、sender资产余额/事件、gas及同actor失败；识别主流DEX真实swap调用。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_multiversx*、docs/onchain-research/nevm/N015_MULTIVERSX_CN.md、ops/t2/nevm/N015/MULTIVERSX/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/MULTIVERSX/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/MULTIVERSX/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/MULTIVERSX/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

LATEST CHAIN TARGET (replaces inherited target sentence): MultiversX链：公开无需注册API、shard/nonce有界窗口、交易+smart-contract results/event logs，xExchange/主流DEX真实路由、ESDT资产同ownerA出入、sender实际gas与失败。跨shard异步SCR和单tx原子范围分开；中间资产dust/borrow/repay归属。市场排名未知不强行发现，检测实现与raw三例/不足声明真实输出。
N015首批限定验收后自拟第二批未触达网络；用户已授权广覆盖，理由是不同执行账本/原子性和路由生态。不要套用Aptos或EVM机制，先官方来源核实。每份原始HTTP/RPC完整bytes落盘并记SHA/UTC/方法/status/latency，未知限额<=0.5rps；45min总预算、<=2GB缓存。概率抽样vs锚点分别统计，不用net<0与net>0集合交集冒充A出入，要实际gross out/in分别累计，中间dust/归属缺证标UNKNOWN。没有可验证循环直接可得性+真实排除例交付，不强行0/净正。报告<=40行+RESULT/拟N003行/交付英文commit。不可注册账户/key、付费、签名/发送/钱包/私钥/桥/RH/SSH/node/router/delete/reset/forcepush，不派子代理，不升级。


v2本轮 flash-high一次45min；medium不可用，失败证据：{"status": "FAIL", "source_sha": "83a364e6078df471f1d063b1cb2bb9ef628e9942", "raw3_fields_batch_identity_sha": "PASS", "original_self_test_exit": 0, "failure_evidence": ["verifier checks intermediate balances on receiver contract instead of signer/beneficiary: negative signer B inventory ignored", "collector dust includes asset A profit at contract, unlike verifier excludes A; detector and verifier disagree", "background100 random indices not downloaded: sampling coverage claim unsupported", "main/results/event function counts not deduplicated or grounded in distinct executed swaps; no SCR completeness proof", "tip0 unsupported; all SC failures not necessarily same arb actor fees"], "synthetic_counterexample": {"explicit_synthetic": true, "A_out": 100, "A_in": 110, "signer_B_out": 2000001, "verifier_strict": true, "expected_strict": false}, "overall_strict_count": "UNKNOWN; prior0/921 rejected", "next_tier": "agy flash-high once"}
原缓存只读，优先离线修复，输出新目录/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z-high；不要重跑大规模采集。原100背景交易未下载，不声称覆盖。实际37分页SC对象须去重/窗口核实/跨页稳定性，SCR树、shard、状态完整性缺证UNKNOWN。使用同一owner/受益者gross out/in与中间delta，A排除dust；native费用另计成本，native实际交易库存仍要验证；去重actual DEX invocations而非function/results/log重复计数；async SCR闭合是否原子明确，异步可另列不冒充strict。collector/verify必须使用相同判据。测试至少显式合成正例，签名者B库存变化、单swap多事件、错owner、缺SCR、多hop/借还负例；不得真实回执造样本。三real SHA/hash/sender/fee/完整执行资产账本复核；确实缺资产/SCR则raw-only+UNKNOWN有限交付，不造全链0或tip0。旧窗口价格不用于真实净额。报告<=40行，不写N003，不碰他线，保持原硬线。
