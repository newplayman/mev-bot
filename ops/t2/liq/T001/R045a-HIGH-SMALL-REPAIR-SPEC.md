unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，medium实质FAIL；high仅试一次，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045a.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。

任务 R045a JIT 流动性：
RH V3/V4 同块 mint→swap→burn：用真实 block/txIndex/logIndex 排序，关联 position/provider/pool，V4 ModifyLiquidity 须区分增减。统计事件链数、唯一提供者、top1份额；本金回收不能算手续费；真实手续费净收入减全流程 gas 折同块 USD。缺 receipt/价格/position 记 UNKNOWN。判断低竞争空间，区分 JIT 候选和证实的手续费获利。
分配公共RPC alias：rh_pocket（不得换端点）。
OUT_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045a-high/data
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根验收打回7914fa89，需实质修复并真实复跑：
B1 V4筛burn写m2[1]!=m2[1]、V3 vb[1]!=vb[1]永远false。根调用analyze_jit fake poolA增+100、poolA swap、poolB减-100竟计atomic1；须同pool/同manager(可信RH V4地址0x8366a39cc670b4001a1121b8f6a443a643e40951，出处可核已有R044/G018输入)。伪topic/不完整data/failedreceipt不得confirmed，防跨池跨position。
B2 provider=tx.from不等于position owner。V3用Mint/Burn indexed owner+tickLower/Upper、amount liquidity；V4用poolId/sender/ticks/salt+delta，解码完整ABI与可信地址；事件按真实block/txIndex/global logIndex排序。位置无法归属UNKNOWN候选，不能称same-provider confirmed。部分撤资/多个配对/重复缓存须明示，别组合爆炸重复计数；按position生命周期统计。
B3 transfer净流不是手续费。V3需同position mint成本/burn本金/collect费用拆开，已有position/费用归属缺前态UNKNOWN。V4 ModifyLiquidity不直接给费用时只能模式候选+全tx现金流，LP手续费利润UNKNOWN；净流如unionEOA+tx.to会混不同所有权须明确账户范围，native没trace即UNKNOWN，flashloan进出/借贷/本金不能算利润。禁止写1.16~9.96HETH真实净获利或V3~$42.27除非原始可复算。可列ERC20余额变化但不能升级成netUSD/LPfees。
B4 不用默认ETH2500。真实gasUsed×effectiveGasPrice保留native，缺同块nativeUSD/token身份decimalsprice证据则USD UNKNOWN。免费RPC不等于基础设施成本0。禁用夹心存在即ADVANCE；推进需要可达正net/同时间尺度cost；样本不足/覆盖偏差/净利未知只低成本待命，不能以候选top1<50%判低竞争空间。
B5 manifest须冻结源SHA/bytes/date/实际blockspan+连续区间/空块/选择偏差/重复与冲突。不要把32000非连续抽样块覆盖近百万区间当完整普查；“无classic JIT”仅样本内未证实不全链不存在。
B6 报告输出必须ops/t2/liq/REPORT-R045a.md≤30行，首行[DONE]/[BLOCKED]，不要写根目录同名。从JSON动态生成数字与结论，3真实case核receipt/header/日志完整字段/positionkey，无关键证据UNKNOWN，别只写漂亮模式故事。
测试：调用生产函数做V3/V4跨池burn负例、跨owner/跨ticks/salt/部分liq负例、乱序/重cache/failed receipt、有效同position阳性、本金回收/无trace/未知价格不产生正利润、DEGENERATE不能ADVANCE；原5 tests应修错误期望，复跑真实有界样本。输出隔离新OUT，不覆盖原medium数据。所有研究零公网也可交未知，保留脚本/明细/真实执行命令测试输出和SHA，完成commit退出交根验收，不动R044。

本轮为原high预算内唯一局部返修，不升级、不重置截止（21:45:13Z）。5108fcad根10tests通过、3真实样本SHA/position/logIndex/gas通过，真实16模式/10positionowner，费用净利UNKNOWN可接受。只补以下小问题：
1. 当前V3/V4 SWAP只看topics，不验完整ABI数据；根将真实第一案例Swap data改0x0，production仍atomic1。按真实ABI源校验topic宽度/字数/数据长度与基本字段，V3 Mint/Burn也不能缺currencyamounts后仍“完整事件”。长度/格式不全必须drop或UNKNOWN不能confirmed。禁止为通过测试放宽ABI；update fakefixtures完整ABI，加调用生产函数不完整Swap/V3mint/Burn/data格式反例，真实输入复跑不改变证据。
2. generate_report_md把完全撤资占比100%写死。根真实第一案例burn delta改-10，is_full_burnFalse但report仍100%。改为统计full_count/partial_count/denominator动态拼句，加actualreport反例（partial必须0%或正确比例，n0 DEGENERATE不除0）。确认多交易amount不一致不称完整同仓位JIT；样本仅pattern不能声称费用confirmed。
3. summary accounting_flags infrastructure_cost_model仍硬编码$0，report“公网零新增成本排除ABANDON”不成立；生产所需成本UNKNOWN，实际研究新增付费0只能记录已执行成本。候选存在、未知净利与覆盖不足不能推进或放弃；用真实变量组装，去掉任意>0.01ETH无依据阈值，重评条件写缺证字段。
4. 本次代码删除了原根目录REPORT-R045a.md，违反禁止删除规则。请从git show7914fa89:REPORT-R045a.md原文写回，作为rejected历史证据，保留而不修改、不当最新结果；后续所有文件禁止delete/unlink/rmtree/git rm。报告根父写违规及恢复事实。新版报告仍ops/t2/liq/REPORT-R045a.md≤30行。
5. 产物在R045a-high-small-repair/data新目录，原high/medium保留；manifest/outputSHA/commands/tests+新commit clean就退出，无RPC采集、无其他agent/Ohio/key3/R044。budget剩余用原绝对截止21:45:13Z，不重置。
