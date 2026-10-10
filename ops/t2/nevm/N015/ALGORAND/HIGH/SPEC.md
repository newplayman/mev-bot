unattended, do not ask Proceed
任务N015-ALGORAND，只读普查；用户已授权，执行器gemini-3.8-flash-medium，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-algorand；独立分支nevm/n015-algorand。
目标：ALGORAND：区分transaction与receipt执行边界，完整receipt链及sender余额/实际DEX调用，缺receipt不猜净额；gas及失败。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_algorand*、docs/onchain-research/nevm/N015_ALGORAND_CN.md、ops/t2/nevm/N015/ALGORAND/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ALGORAND/20261010T204320Z（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/ALGORAND/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/ALGORAND/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/ALGORAND/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

本次为N015首批验收后自拟第二批：Algorand从未实测，支持atomic transaction group和ASA资产及公开Indexer，适合比较3/4跳低费用入场；用户授权更广覆盖且有积压>=3，不等一级批准。最新链专属目标取代前文NEAR机制说明：Algorand约1h有界round样本，主流Tinyman/Pact/Folks等actualDEX app calls，atomic GROUP与单transaction边界必须分别标注；group循环可另列组原子，不冒充N009单tx循环。回收同ASA/ALGO实际A出入，中间delta/dust，app内转账借还受益归属，费用包括group所有tx/inner费用实际归属及同actor失败（publicIndexer可能不含失败，UNKNOWN不要0）。无需注册key的publicAlgod/Indexer先探测，可用不足则可得性报告，不虚构数据。不要照搬NEAR收据机制；覆盖公式/均匀种子/窗口/候选资产/3raw复核、定价免费来源、成本、top1按signer、3/4跳分布。原始完整响应落盘gzip与请求审计是必需。至少输出3原始例或真实不足，不造数；≤2GB。45min全预算，到点部分交付，最便宜medium一次起步、不能自己升级或开子代理。分类建议待一级，免费!=执行总成本0，空检测集!=总体0；仅取免费公开网页/API，无key/付费/交易/资金/钱包/签名/RH/SSH/delete。


本轮v2：medium实际不可用，agy flash-high只试一次，45min有限预算。此前数字均未验收。失败证据：{"status": "FAIL", "source_sha": "b0b1d3677770c056fe343dab61b149da739626ef", "raw3_fields_and_candidate_audit_sha": "PASS", "original_test_exit": 0, "failure_evidence": ["fees subtracted from ALGO before len(nonzero assets)==1 rejects profitable ASA cycle paying native fees", "no separate same-A gross spent and recovered proof; any positive single inflow may pass", "app-id count includes any application call rather than actual swap evidence; inner traversal only one level", "53 sampled rounds computed range only; groups loaded independently, not actual round sampling coverage", "initiator chosen as first indexed group sender; beneficiary ownership and pagination not proven"], "synthetic_counterexample": {"explicit_synthetic": true, "ASA_A_gross_out": 100, "ASA_A_gross_in": 110, "ALGO_fee": 2000, "original_gate_accepts": false}, "strict_count": "UNKNOWN; previous zero rejected", "next_tier": "agy flash-high once"}
优先冻结已有原始缓存离线修复，旧缓存只读不覆盖；新产物数据目录/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ALGORAND/20261010T204320Z-high。必须gross出/入分开，native fee在闭环识别后计成本，不当中间资产缺口；native交易库存变化仍须区分。递归所有inner交易和fee/close/clawback/rekey等字段，owner/获益者不由第一行猜。2实际DEX成交须方法/参数及金额证据，单纯app出现不够。group原子与单tx严格分别输出；next-token未分页或缺tx完整性UNKNOWN。抽样分母由实际获取round生成，不用range理论53声称已扫描，定向25group不是均匀4.07%。不重新跑全网大普查；足够raw样本无法证严格可提交raw-only+UNKNOWN，但不要再宣称严格0。至少1显式合成正例和负例：ASA闭环盈利+native fee、普通赠与、错owner、中间库存/单DEX；所有结果变量驱动。3real原始SHA与完整组金额核验；费用/日化/可达缺证UNKNOWN。源报告<=40行。
