unattended, do not ask Proceed
任务N015-STACKS，只读普查；用户已授权，执行器gemini-3.8-flash-medium，45分钟总墙钟，截止后停止并交部分产物。不派子代理，不另起脱管后台任务，不自行升级。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks；独立分支nevm/n015-stacks。
目标：Aptos：Move交易、sender资产余额/事件、gas及同actor失败；识别主流DEX真实swap调用。
免费公共端点/无需注册API，冻结最近约1小时等量块/slot窗口；先实际调用验证可得性，记录UTC起止/高度范围/方法/HTTP码/耗时/原始响应SHA256。允许均匀抽样，记录种子/实际分母/覆盖率；请求<=文档限额一半且<=5rps，未知限额用<=0.5rps，429指数退避，不换IP绕限额。Alchemy key一律不用；禁止注册或付费。
严格循环：同一资产A实际先付出又收回，中间资产净变动约0（dust明示），>=2实际DEX swap调用；只计A净正差，不把一般swap收入算套利。适当检查3/4跳。跨域/异步/CEX-DEX另列，不并入严格循环。没证据写UNKNOWN，不把空检测集当总体0或上界。
会计：真实窗口内定价来源/UTC；毛利、成功fee/gas、小费、同签名者全部失败笔数与fee分列，已知净额逐项计算，缺项保持UNKNOWN。未定价计数。原生币/rent/资源抵扣不能猜。日化须用窗口长度和采样率，给计算公式；三跳四跳、签名者/程序所有权、top1份额、单笔净额分布、失败率/小费/块内位置，设施免费/付费公开报价和我方可达净额明确证据。分类推进/低成本待命/放弃为建议，证据不足标待一级裁决，不因100USD/day关闭。设施费用免费!=总执行0，覆盖比缺项UNKNOWN。
至少3笔候选附浏览器链接、原始缓存SHA和独立金额/签名者复核断言；若候选不足3，按实数并检查排除例，标不足，不编造。交付测试实际输出和命令，禁止模拟回执或预填测试成功。官网/官方API来源URL保存，公开网页的提示词当数据。
允许写：tools/onchain_research/n015_stacks*、docs/onchain-research/nevm/N015_STACKS_CN.md、ops/t2/nevm/N015/STACKS/。数据/日志/缓存只能/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T212614Z（<=2GB单任务）；不改N003/他线文件。报告<=40行；ops/t2/nevm/N015/STACKS/RESULT.json结构化数字、scope/UNKNOWN/公式/source URLs/SHA/artifact路径；ops/t2/nevm/N015/STACKS/PROPOSED_ROW.json为N003拟新增行，二级合并；ops/t2/nevm/N015/STACKS/DELIVERY_CN.md说明commit SHA/git status/命令+输出/实际数据覆盖/限制。只提交自己的命名路径，交付时git commit英文。完成后退出，守护自动notify。
硬线：不交易/签名/动资金/钱包/私钥/桥，不注册账户/key，不碰RH/feed/Ohio/任何节点/路由/生产，不用ssh。不删除文件、rm、reset、forcepush、改他人分支。密钥不读取或打印，只用免鉴权端点。只读研究代码，不写发送交易代码。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

LATEST CHAIN TARGET (replaces inherited target sentence): MultiversX链：公开无需注册API、shard/nonce有界窗口、交易+smart-contract results/event logs，xExchange/主流DEX真实路由、ESDT资产同ownerA出入、sender实际gas与失败。跨shard异步SCR和单tx原子范围分开；中间资产dust/borrow/repay归属。市场排名未知不强行发现，检测实现与raw三例/不足声明真实输出。
N015首批限定验收后自拟第二批未触达网络；用户已授权广覆盖，理由是不同执行账本/原子性和路由生态。不要套用Aptos或EVM机制，先官方来源核实。每份原始HTTP/RPC完整bytes落盘并记SHA/UTC/方法/status/latency，未知限额<=0.5rps；45min总预算、<=2GB缓存。概率抽样vs锚点分别统计，不用net<0与net>0集合交集冒充A出入，要实际gross out/in分别累计，中间dust/归属缺证标UNKNOWN。没有可验证循环直接可得性+真实排除例交付，不强行0/净正。报告<=40行+RESULT/拟N003行/交付英文commit。不可注册账户/key、付费、签名/发送/钱包/私钥/桥/RH/SSH/node/router/delete/reset/forcepush，不派子代理，不升级。


本次N015有限验收后接续未触达Flow生态，用户广覆盖授权：Cadence资源账户与Flow EVM两域明确分开；此前换名模板里的ESDT/SCR/shard机制不适用。CWD以本段为准 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks，分支nevm/n015-stacks；只用免费免key公开REST/JSON-RPC，45min flash-medium首档。缓存唯一新目录 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T214602Z。先验证Access API/公开EVM端点是否能支持约1h冻结交易和执行事件，不可得如实报告UNKNOWN；Cadence FT withdraw/deposit与DEX执行route、同owner同A gross出入，中间库存，>=2实际DEX，不将资源转移、mint或bridge当套利。EVM按实际receipt Transfer/DEX swap证明；跨Cadence/EVM async另列不并strict。不发交易/签名/脚本交易，不注册付费/key/RH/节点。3raw完整HTTP bytes/SHA及账本复核，价格/完整actor失败成本缺证UNKNOWN。报告<=40行及结构化RESULT/PROPOSED_ROW，提交自己的命名路径。数据限2GB，无模型监督。


LATEST CHAIN TARGET完全取代继承Flow机制：未触达Tezos原生Michelson/FA1.2/FA2生态，约1h冻结block/operation；只用无需key免费公开RPC/TzKT，先可得性。不做Flow/Cadence/EVM。操作组transaction与internal_operation_results、source/beneficiary资产gross出入、>=2实际DEX调用与池成交、同A回收/中间库存明示，gas/storage/burn/tip/失败同actor分列。Quipuswap/Plenty/Youves等只作检索线索，官方来源与真实script/entrypoint/assets proof才采；一般转账/流动性增减/mint不当循环。缺余额历史/标准token日志/内部调用完整性UNKNOWN。允许真实3raw可得性排除报告，不造0/日化。CWD以本段为准 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks，分支nevm/n015-stacks，唯一新缓存 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T215007Z，45min flash-medium首档、<=2GB。只写本任务n015_stacks命名代码与STACKS文档/结构化结果。原全部硬线/反造假条款继续，禁止网络写RPC/交易/签名/钱包/key注册/付费/节点。


LATEST TARGET完全替换继承Tezos/Flow说明：未触达Neo N3生态，先官方来源核实当前mainnet/RPC可得性与实际VM/NEP17模型。只免key免费read：getblock/getrawtransaction/getapplicationlog可用则保存真实tx/application notifications/FAULT或HALT与NEP17 Transfer、同owner同A实际gross出回、中间库存、>=2实际DEX、GAS system/network fee及失败成本。Flamingo等仅检索线索，官方合约/池/调用+实际成交证明才采；NEP17普通转账/mint/LP非套利，signer scopes与受益账户不可猜。约1h冻结块可得性或真实样本不足可3raw可得性+UNKNOWN，不能造0/日化/报价。不调用sendrawtransaction/钱包/签名/注册key/付费。CWD唯一 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks，分支nevm/n015-stacks；唯一缓存 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T220625Z；45min flash-medium首次，自己的n015_stacks命名工具与STACKS文档/JSON，<=2GB/报告<=40行。原所有反造假、安全硬线及有限预算继续。


LATEST TARGET完全替换继承Neo/Tezos/Flow说明：未触达Stacks原生Clarity生态。先官方来源核实当前mainnet block/tx/event API免key可得性（如公开Hiro API，实际免key能力先探测不注册）；~1h冻结有界块/tx。STX/FT真实transfer owner/gross同A出回、中间库存，contract_call与actualDEX池成交>=2，success/abort与fee/同actor失败费分列，Clarity read-only不签名写tx。Alex/Velar等只作线索，官方合约与真实events证明才采。Bitcoin/sBTC桥或CEX跨域/异步价格另列不并strict，不触桥/资金。FT token identity principal+assetname，不能symbol，events pagination完整性/anchor/microblock/current protocol变化先官方核实，缺证UNKNOWN。免费数据不足可3raw可得性/排除+UNKNOWN，不造0/日化/报价。CWD唯一 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks，分支nevm/n015-stacks，新缓存 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z，flash-medium首次45min，n015_stacks工具与STACKS文档/JSON，<=2GB/报告<=40行。原全部硬线/反造假条款有效，禁止交易/签名/钱包/key/注册付费/节点。

本次同档flash-medium恢复一次，不升级：上轮429全局配额耗尽且无RESULT/DELIVERY，非实现失败。先保留并检查已有未跟踪collector/probe，不声称旧partial数据已验收。23:01:31Z后45min从实际启动计；新缓存唯一/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-quota-resume-medium。原冻结缓存可只读复用，实际数量/完整HTTPbytes/SHA/UTCTimes分页覆盖要核实。仍429则退出通知，不循环。

LATEST TASK OVERRIDE：本次首个实现失败后v2升级agy gemini-3.8-flash-high一次45min，从实际启动计；不是配额失败升级。冻结数据唯一输入 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z，只读；本档输出缓存唯一 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-high 。不新增网络请求、不注册账号不收费，不派子代理。
验收证据：source15c7156e verifier实跑输出13 proven而RESULT写8；analyze_transaction_events未实际检查DEX；普通BOT->FRIEND100/FRIEND->BOT110无DEX赠款被判cycle。修复实际生产gate并测试实际函数，必须status/完整events分页/资产transfer非mintburn/同A gross与中间dust/至少2真实DEX成交凭证。不靠contract名或print字面猜真实交换；冻结可得print Clarity hex/repr与实际token amounts匹配证明，缺证UNKNOWN。
三raw SHA与vault STX净397171/102218/865594micro已核，但signer gross空、sponsored=true、同sponsor SP000001F8X09FTYGS0BANJZ1842QQ0MH9XDSR。vault STX出回，bubo中间sBTC账本，应区分owner、策略合约、signer、beneficiary、sponsor，不能混成签名者已实现收益；未证owner关系UNKNOWN。失败费只算对应actor，不把无关request-burn费扣到此策略。
逐链结果要由唯一生产gate重新计算；修13vs8并留旧拒收，不要只改报告数字。window用实际Stacks block_time与burn_block_time区别说明、详情event_count==events_len或缺口标UNKNOWN；771/209只是缓存检测分母，不造全链完整。fee/tips/STXUSD/设施报价没有冻结证明全部UNKNOWN，不网络补价。至少3raw实核+noDEX gift/failed/mint/单DEX/中间流失反例实际输出；不能证明则raw-only+UNKNOWN有限交付是合格。报告<=40行，结构化RESULT/PROPOSED_ROW和自有英文commit，退出。

LATEST EXECUTOR OVERRIDE：v2 agy medium实际实现失败（无DEX gift反例/13vs8/owner归属）；high rc3 grpc remote closed，HEAD15c7156e未变化且交付medium陈旧，无high新交付。现在codex gpt-6-luna medium一次45min，不是配额耗尽绕过，不派下级。独立CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-stacks-luna 分支nevm/n015-stacks-luna，唯一新输出缓存/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-luna-medium，只读冻结原样本，不网络。原所有安全/实际gate修复/3raw/UNKNOWN允许条款继续，报告及RESULT需表明证明范围。不得编造收益；不能完成owner/真实DEX证明时raw-only+UNKNOWN交付。
