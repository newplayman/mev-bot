unattended, do not ask Proceed
任务N015-COSMOS，只读普查；用户已授权，执行器gemini-3.8-flash-medium，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-cosmos；独立分支nevm/n015-cosmos。
目标：Cosmos Osmosis + Injective分别核验，不能合并覆盖率；Msg swap实际多跳/事件/余额，费用/失败；跨链异步套利单列非原子。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_cosmos*、docs/onchain-research/nevm/N015_COSMOS_CN.md、ops/t2/nevm/N015/COSMOS/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/20261010T204320Z（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/COSMOS/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/COSMOS/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/COSMOS/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


本轮v2 flash-high（medium实际失败一次），45min。失败证据：{"status": "FAIL", "source_sha": "5b3be40025d7637d51dbe90891265705b99b475a", "failures": ["RPC response bytes discarded; only meta/derived summaries saved, no offline 3raw proof", "test_sample_2 only counts swaps; asserted loan repayment/7925 profit not computed", "Injective strict count literal0; no positive detector", "targeted anchor heights mixed with random sample for daily expansion; window endpoint evidence absent"], "old_numbers_accepted": false, "next_tier": "agy flash-high once"}
保存每个真实响应原始字节/gzip与SHA及采集UTC，可离线重算。窗口端点必须来自真实块，不沿用静态高度。系统/协议收入不能当外部actor毛利，owner/grantee/contract受益与借还需分清；完整资产gross out/in及所有中间dust，>=2真实DEX成交，不是仅message/event数量；判据缺输入UNKNOWN不是0。至少3raw核验，确实无候选允许负结论。采样随机与定向分开，无price时间匹配则USD UNKNOWN。只在本线独立worktree内修改。数据目录本轮改为：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/20261010T204320Z-high
