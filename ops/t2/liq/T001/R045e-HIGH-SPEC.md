unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045e.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


任务R045e：RH 同币对不同费率池的跨池套利（只做现成P3离线，零网络请求）。
新类别理由：A检验流动性生命周期、C检验大swap后价格回归、D归因C的16笔回补；gen G023是腿数普查。本题专门隔离同一真实token地址对、不同fee tier之间的已执行两池闭环，不重做全链腿数普查，也不假定存在价差。不要以多个pool或多条Swap代替跨费率证据。
固定来源优先：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl 与 fleet_tactics_20261004/rpc_cache.jsonl；fleet_pools.json用于索引，不能当token/fee真实性证据。只读既存P3池注册/Initialize/metadata，冻结来源SHA与schema。资料不足标UNKNOWN；禁止RPC、网页、任何Alchemy、Ohio、secret读取。
从成功receipt去重tx/log解码V3/V4 Swap真实token方向；pool地址/V4 poolId关联真实token0/token1、fee、hook。有hook或动态fee一律单列不并入固定fee样本。V4事件的执行fee与注册fee语义分开，不凭数值直接猜静态fee。只有两个不同pool、同一真实无序token地址对、方向相反且首尾闭合、有已证实不同静态fee的两leg执行，列VERIFIED_CROSS_FEE_PATTERN。未知token/fee/hook、两个同向swap、两条独立路径、未闭合分别标清。
逐笔列block/idx/logs/pool IDs/token方向/fee来源/执行者。统计观察窗口、去重receipt、可映射池、同币对多tier组、闭环候选、严格核验数、provider数/top1份额，分母与UNKNOWN排除数明确。不连续抽样不能计算全链发生率或零机会。
每个严格核验tx按EOA、执行合约分账户计算所有Transfer净变化，真实receipt gas native；本金/贷款归还不当收益；native缺trace UNKNOWN，USD无同块价证UNKNOWN；不同token不能加总，不能以swap差额当手续费收益。费用层不同不意味着套利盈利。最多列静态fee阈值的代数边界，不从缺前态推出当时可达机会。
交付：tools/r045e_fee_tier_analysis.py、tests/test_r045e_fee_tier.py、ops/t2/liq/REPORT-R045e.md≤30行；out目录CSV/JSON/manifest/coverage与缺证表/实际commands.txt，至少3个原始案例（不足则全列并DEGENERATE）。测试至少真实同pair异fee闭环、同fee不算、不同tokenpair不算、未知fee不算、同向不算、hook/dynamicfee排除、重复receipt/log不重复、principal净流不计利润、缺trace/pricing保持UNKNOWN。真实数据和合成测试分离。
三档：已知可达净利及成本才可推进；UNKNOWN/样本不足保持低成本待命；放弃需充分覆盖负证据。冻结数据，结论由变量生成，可复跑生产函数；只提交本题脚本/测试/报告，不提交源语料或共享TASKS/INBOX。原工作树文件不得删除，输出/tmp仅本任务out。45min绝对截止，不spawn、不自派后续。完成后git commit并退出。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。



根验收打回c56bef4f，medium真实失败1；现在flash-high一次45min，执行完整修正并真实再跑。根证据T001/R045e-ROOT-REJECTION.json已复制本树。不能继承219严格样本结论。
B1 production接受伪manager(0xcccc...)、V4 topics2/data2words、metadata hooks=None为VERIFIED=1。必须完整ABI gate：V4 topics3/data6words、RH可信manager0x8366a39cc670b4001a1121b8f6a443a643e40951；V3标准topics3/data5words；V2topics3/data4words。Algebra19b472...不能按UniswapV3固定fee语义，无精确ABI/动态fee证明单列UNKNOWN。保持本轮已正确统一符号V4负input正output、V3池视角取负，新增真实生产decoder双向单测。不能只用截断合成事件测试正例。未知hook不是zero hook，缺字段严格UNKNOWN，metadatavenue与event类型必须匹配。
B2 费率证据：registry_compact/resolved_v4_extra只是待核元数据，不能看到整数就宣称静态已验证。V2 other_v2_factory_0xc802a440 的fee0来自metadata缺证，占位值不能当零费率（除非找到明确费公式官方冻结证据）。V4注册fee来源Initialize/poolKey与来源SHA，交易Swap最后word执行fee另列、非注册fee；动态flag/hook未知排除。metadata字符串必须规范类型，有正整数也要来源/单位/静态语义证明。本题严格V3/V4跨不同固定fee，V2可作为候选附录UNKNOWN，不混入VERIFIED。允许在现成P3明确目录查注册/Initialize/部署官方ABI快照（禁止全域搜rpc_raw/secrets/env），不能上网/RPC。无法证实静态tier可以严格样本0并有效交付缺证，不粉饰，也不说全链无套利。
B3 同tokenpair要按真实地址对齐delta与输入输出，不能仅“地址排序通常一致”假设V2或异协议token0顺序；校验有效相反符号两币、两pool、token方向首尾，排序logIndex。amount中间严格对消可单列EXACT_AMOUNT_MATCH子集，不能把数量不等价自动说无闭环；图方向模式与同本金连续路径来源证据界限明确，不能用delta差额当收益。样例raw_units/tokenaddr不都叫wei，不把USDG rawunits当整币。Transfer所有账户净变化并不“剥离本金识别借贷语义”，删无证利润措辞。
B4 去重/冲突/gas/coverage：真实原始blockReceipts审计3104个块，报告1741因为loader key解析漏掉schema，必须从成功receipt/block响应实际blockNumber及明确empty-block响应算coverage，key格式兼容并列unknownschema。input样本数不能只挑某格式。根审计两cache eth_getBlockReceipts直接list共39801unique tx，另TransactionReceipt另列合并与重复/conflict，不要硬继承A76022数（不同schema/筛选口径先核）。block、txidx以receipt核。重复log按(txhash,logindex)一致去重，冲突UNKNOWN；相同hash不同receipt不能last-wins。真实gas缺失UNKNOWN不可自动0。coverage列完整block vs单txreceipt块，不能当完整块；不要只范围端点当覆盖。源SHA、实际counts/gaps清楚。
B5 零样本n0+discontinuous当前返回放弃（退化待审），违反缺证不能放弃；生产函数改为低成本待命+degenerate true，UNKNOWN经济/缺覆盖永远不ABANDON。加生产反例断言经济tier而非仅degen；n1小样本按specDEGENERATE，不进整体经济判。报告首行[DONE]/[BLOCKED]，≤30行，各数字动态生成，无硬219/173/84/20.09%；至少3真实案例或不足全列并缺证。生产成本UNKNOWN，研究增量服务0与生产基础设施不得混。
B6 本轮所有产物/tmp/tests输出只外置盘 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045e-high/data ，不要写旧out/r045e或把产物整包提交git，旧c56报告/CSV历史保留。交完整summary/CSV/manifest/coverage/gap/commands实际输出/脚本/有意义测试；仅提交代码测试新版ops/t2/liq/REPORT-R045e.md，新commands可小档案。生成报告不要手写定死数字。原data不覆写，不删除、不改他人树，不spawn。完成commit/status/SHA后退出待根。
新增至少：完整真实ABI正例双向V3/V4、wrong manager、shortdata/topic、None hook、动态fee/Algebra、V2fee0未证排除、token0顺序相反正确对齐、同符号两资产非swap、重复logs冲突、cachekey变体/emptyblock/receipt-only coverage、missinggasUNKNOWN、零样本低成本待命、n1DEGENERATE。纯离线零RPC，R044最高不变。
