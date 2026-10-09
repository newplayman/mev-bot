[DONE] HANDOFF — 最新接手入口： [HANDOFF_20261009T140623Z_CN.md](HANDOFF_20261009T140623Z_CN.md)。
本入口于2026-10-09T14:06:23Z更新，以下保留历史证据，当前状态以新交接为准。

2026-10-09T13:23:09Z更新：G002b真实PID22557，same frozen allrun/window/scope --resume --base-span500 --include-drpc --drpc-workers4（总6线程）；workerf04879aa合父ece9e6ef，父parallelHTTP/thread-ownership两测试各1 passed。原两worker实际仅.93rps/endpoint2rps，故只提升并发不改rps/guard/span。父抽worker3/4真实raw716/828logs、100块、无address/仅Transfer，两个冻结SHA不变；最新三级union405650/5925985=6.8453%未完整。后续不再性能调参，仅全窗/gaps收尾。G008首版eaef/helpercleanup813f未完成集成，AGY collector raw/page/state修正与Luna quote/Fill并行；不启动12h假覆盖。MSGLOG13:01用户RHAlchemy网络已启用，已派新Luna high仅同R02/R05安全重probe，一次chainId+仅成功时head；old403保留，不重启任何collect。

2026-10-09T12:55:17Z最新：G002b全scope PID15709，同run --resume --base-span500 --include-drpc --drpc-workers2；双线程补丁384dcd96合入，二级3抽测通过。实际原raw抽验两worker无address/仅Transfer topic，counts1665/1333；window SHA40ead38b3bd56d52acad2352ee5cd23a52246565593f351405b654c3f50684b1、scope SHAae3acd92c2f6f68fad99ea0daa4bcb0d88a1b1b3ee5d15fab9956dbb3fe00f9f。union180250/5925985（3.0417%），5段，主Top20未完成。旧PID10246/7883/4897/3227均已替换，原raw保留。Alchemy引用存在但HTTP403，禁重读凭据；提取方式审计UNKNOWN。G001 PID84700不动。Morpho61事件/48tx全窗完成、48原receipt重算核验已记REPORT-G002B-RECEIPTS.md，阶段DONE不是全链Top20。

[DONE] HANDOFF — t2-gen 自包含交接；G002b尚未完成，后台继续。
更新时间：2026-10-09T11:15:15+00:00。

## 接手位置与硬线
- 主树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`；分支 `claude/onchain-arbitrage-research-b5afe3`；交接前tip e0c00657。
- L1/liq共享主树并持续提交/修改；只stage指定gen文件，别覆盖/撤销他人修改、别批量stage。
- 用户会话硬线：不删文件/目录、reset hard、force push、他人分支；不交易/签名/资金/钱包/私钥/桥/实盘开关；不碰节点~/rh、生产服务或网络、feed/WS。
- 用户已于本会话10:52Z明确授权R-G04：本任务自己的工作树内、本任务新建文件允许完整可审计Delete+Add重写；仍不得删其他任务、raw/数据、分支或工作树，仍禁rm -rf。此前事故保留历史。
- 所有raw/tmp/cache外置盘，外置当前约728GiB余量。二级只统筹/小文档修/抽验；重活与代码三级。
- 已读本仓库协议/ROLE及外置artifacts完整协议；新任务以最新INBOX为准。完成/阻塞REPORT<=40行、状态板append、绝对t2-notify。

## 已交付与验收
- T000：REPORT-T000.md 13行，接手tip f22fe992，对账及状态板已完成。
- G006：加急用户指定Luna medium，初稿e9e94bc3、verified followup56dede8f，合入47f92f26；REPORT-G006.md。R-G03已普通优先级收尾，不再深挖。
- G006偏离真实；三阈值2/2/5%、锁2/2/3h，未deviant/challenged；前两分母backup，第三源码verified分母mean。
- 4市场08:32Z借款$24.52M；08:43Z过滤快照新增清算债务0/gross0，仅覆盖范围，不证明当前全量。连续偏离时长UNKNOWN。
- G003：7ac355e0修正合入931ab37a；二级2抽测OK；3函数/1feed证据不足，非穷尽。REPORT-G003.md。
- G004：8df5094a修正合入；二级2抽测通过，小文档3611da7c、旧根文件历史标记57aad116；13/14链文件快照，连续HF/全退出流动性UNKNOWN。REPORT-G004.md。
- R-G02：f5871ad0验收合入d1d616e3；worker12tests、二级2实际抽测通过；配置/客户端已在主树。REPORT-RG02.md。
- G005：两次agy都失败，Luna medium只读审计4cbb85c0仅新报告cherrypick7b27b01b；最新INBOX明确证据不足收尾、不再追加投入。
- G005旧代码/报告未合入；18543创建事件缺注资/套利原始证明，summary未来时间/硬编码/45 vs0矛盾；REPORT-G005.md及G005_BOUNDED_FINDINGS_CN.md。
- G002：两次agy失败后Luna发生禁删，原草稿未验收/运行/合入。仅文档24aab917 cherrypick fda175b9；61事件/48tx/20原receipt/18榜，利润不采信。REPORT-G002.md。

## 当前持续监视器 G001
- worker02c1829a合入64df25b0，43实例/49市场/$773.24M快照；40verified+RH及2Monad source UNKNOWN，93候选coverage UNKNOWN。
- 告警=链上getDeviation>=70%*实例threshold；状态变化也通知；链上13view、六链codehashverified的只读Multicall；全局实际RPC间隔>=2.1s。
- worker8tests、二级selector/阈值2抽验OK；heartbeat小修3d2857f9（worker9tests、二级1抽测OK）cherrypick19b91065。
- **现PID84700**，nohup已启动；旧PID81410已安全替换。ps实际核实，首修正周期11:00:51.863Z..11:03:13.787Z，43/42complete、55RPC、3viewerrors。
- 数据 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`；heartbeat.json、samples.jsonl、alerts.jsonl、raw_rpc.jsonl、nohup.log、t2_launch_nextpoll.json。
- 单个Ethereum实例0x9E103…有backupPrice/getDeviation/isDeviant错误，保留baseline，不夸完整。next_poll已正确start+300s。
- 停止只先核 `ps -p 84700 -o command=` 确认本watcher，再 `kill 84700`；不用重启它。REPORT-G001.md。

## 正在执行 G002b（最重要未完成项）
- 最新INBOX要求Luna medium用RH共享池把7天净流入Top20/机制/可定价净额/每类样例及竞争者做完，不能草稿即止。
- 主三级 **/root/g002_luna** 仍继续工作；独立wt `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g002-fix`，分支gen/g002-money-fix。
- 新collector623def16仅2文件已二级实际resume/lock抽测2passed0.06s，cherrypick主树**e0c00657**；6定向tests worker通过。
- **现采集PID86658**，替换旧86140；核command后只停本旧采集，所有raw保留。同run-dir --resume，flock held，未重复启动。
- 命令 `PYTHONDONTWRITEBYTECODE=1 python3 -u tools/onchain_research/gen_g002b_collect.py --run-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/full7d_20261009T111300Z' --resume`，cwd上面worker树。
- 冻结块78181879..84107863，UTC2026-10-02T11:05:38Z..2026-10-09T11:05:38Z，含首尾5925985块。目录/日志文件名是标签，不是UTC采样时间。
- window SHA40ead38b3bd56d52acad2352ee5cd23a52246565593f351405b654c3f50684b1；tokens SHA5b7f149682e2936a0eefadfa62438794ed51f6b04845c6935b897fa0ebf09ca7，恢复前后不变。
- 仅8个候选资产（USDG/USDC/WETH+Morpho旧清算抵押物），不是全token census；原生/内部转账缺口明确，需避免最后冒称全链所有资产Top20。
- 二级最新抽核：manifest105行/73成功叶，union88000块、555457日志含可能恢复重叠；2份成功gzip计数匹配，error原文JSON -32000上限10000与HTTP429确实留存。
- 新raw/rpc_errors保存错误原文与HTTP200/429、UTC、params；旧进程前缀仅成功raw完整、失败仅sanitized error，不能追溯补造。
- 共享DB `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db`；Pocket/官方公共HTTP各2rps、429退避，动态2k/1k/500拆分。不用dRPC做bulk（仅100实测通过）。
- stdout外置gen/g002b/test_runs/full7d_resume_20261009T112000Z.stdout.log；manifest/raw/freeze_raw/window/tokens在run-dir。初估2.5–4h，随区段密度变化，不承诺截止。
- 流式analyzer **793c38ec仅worker提交未验收/合入**：SQLite blockhash/logindex去重，大整数增量账；当前仍骨架，nominal USDG+USDC榜不是最终答案。
- 二级已要求补：assets用token地址键避免同symbol/UNKNOWN覆盖；decimals不能默认为18；有来源quote/价格时间；机制event+emitter+transfer legs；完整union/gaps布尔；逐机制distinct caller/recipient，不能每token非零余额地址冒称竞争者。
- 含Swap的清算/奖励**仍保留机制类别**，变现腿单列，全tx净变化只累计一次；不能一见Swap整tx排除，也不能正流入当净利。
- /root/g002b_mechanisms协助已结束，新外置hints JSON SHA b497cdb37029680150e2322b1e757edb1858a1eed1e9c7b393c46ac51712f840；audit SHA39f0d09e8df0939acbfd336a079c59ab04270f06b43598ad558e48eab51b1e21。
- worker旧gen_g002_follow_money.py仍modified，禁删事故草稿，**不要运行/提交/恢复/清理它**；stage新任务指定文件。
- 下一二级：保留采集运行，检查PID/manifest新增/429冷却；若故障先核PID身份再同冻结目录--resume，不删除截断gzip；coverage缺口须补齐，完整后真实账/分类/报价/测试/SHA抽验再REPORT并notify。

## 安全事件与汇报
- R-G02三级Delete+Add报告、G002三级Delete后重写脚本，均违反本会话硬线；重建不代表逐字恢复或追认批准。
- REPORT-RG02.md、REPORT-G002-INCIDENT.md及已提交INCIDENT-G002-DELETE-20261009.md；旧Git blob可读。两事已t2-notify升级，不能按文件R-G04悄悄撤回。
- 已验收各任务REPORT/status/notify已完成。G002b仍未完成，REPORT-G002b-RUN.md记录运行成本与边界；待下一二级持续验收。
- 不使用sol代理；G002b用户指定Luna medium，G001/RG02两次agy失败按完整协议Luna high，G006用户明文medium。
- t2-notify绝对路径 `/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify`。无交易/签名/钱包/私钥/节点/生产服务变更。

最新三级回报：Transfer采集约4:16 elapsed，union107000/5925985（1.81%），158manifest、105leaf、raw77.8MB；超时/429导致吞吐变化，不能承诺2.5h。分析器8测试通过但仅骨架，新增Morpho全窗口Liquidate事件采集及分类还在实现，均未二级验收。

补充在交接后到达：三级已启动Morpho全窗Liquidate事件扫描PID87112，run-dir外置gen/g002b/morpho7d_20261009T192100Z，10s回报16个5000块成功区间，仍未验收。decimals探针共享冷却影响未全取得，USDC候选返回0x；须同block getCode验证，不能凭注释/标签认定canonical USDC或猜decimals。官方不支持historical call，Pocket低频查；完整参数/响应/UTC在外置token_decimals_head_20261009.json。

R-G02后续已验收：worker8d64105d/ffd92cd4/7630fd7b，主树aa3af102/1574957c/1b6365d2；20tests、二级4抽测通过。Alchemy支持官方文档已核实，opt_in=true但env引用缺失因此disabled/probe0，已向用户仅询问引用。UNKNOWN strict gate、probe shared cooldown/429及构造错误脱敏、Alchemy实际路由计数均修。原G002b已加载旧pool，不为补丁重启。
G002b后续worker57216f7c及d8c8857f/36c7584e分析改进、09aed963旧文档历史标记仍未全部父验收合入；8token真实Morpho API报价+decimals原响应已留（7token有quote，USDC候选UNKNOWN），按quote快照估值非逐笔历史USD或利润。新UTC边界header扫描PID92026使用实际块timestamp/原header、共享冷却恢复；后台Transfer86658与Morpho87112继续，11:32Z约3.86%/52.65%覆盖，最终Top20/分类/每日证据仍未完成。

更新11:59Z：R-G04本会话用户已明文授权，仅ownwt本任务新文件可完整可审计Delete+Add；G005证据不足收尾不加投入。最新Transfer PID98853，旧86658已仅本任务核身份后替换，冻结SHA不变/raw保留。Morpho扫描自然退出、二级核1254原响应5925985全窗61事件48tx18caller；UTC日界自然退出、7午夜14原header核验/8切片全窗。analyzer/event/daily指定新代码已合至b332e6ed（未合旧错误G002源码/旧doc），日覆盖误标伪零已通过真实独立fixture修复，9fb9c11b留审计。Alchemy R-G05文件引用存在，但一次probeHTTP403/chainId未取得，报告51654858及393024d9，公共池继续。Pocket无网络gzip；guard提升到32767边界仍split，最小span guard命中留gap，557d119c/00ae046c，旧成功leaf无minspan cap缺口。
范围核验：API348markets/163token，8以外156token含64有价，T9观察923token外916；8token不能完成用户全链Top20，正在Luna medium验证全Transfer无address filter的小100blockprobe及扩大范围方案，不允许仅改标题交bounded榜。当前8scan仍运行，未经probe与新代码验收不停止。

全scope已实际启动：workerc8c696ee/923e626e合主f61b6ec8/5bb7b7e0；run full7d_all_transfer_20261009T1235Z（仅目录标签，真正RPC UTC12:08:58Z起）、samewindowSHA40ead3...684b1，scope all_transfer addresses=[]、每个实际getLogs无address。首3raw二级count/filter验证，独立all-scope fixture8外资产/3topic/ERC721排除/负unpriced/去重/gapUNKNOWN通过。初PID3227经本任务resume替换当前PID4897 --base-span800，参数64..5000受限 efa8dbd3/d8315035已2tests抽验，原raw保留；截至约12:16Z覆盖58400/5925985(<1%)，研究Top20仍未完成，不将Morpho全覆盖当Transfer全覆盖。匿名indexer调查没找到可实测替代（SQD private、Goldsky需登录、Blockscout403），没有创建账号/key；继续公开池。主三级/root/g002_luna Luna medium持续全窗，并准备48个Liquidate tx回执关联（已有4+旧样例复用）、163asset/71报价元数据及类别净现金流口径。
