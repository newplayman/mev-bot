unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045f.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


任务R045f：RH 传统Swap夹击（sandwich）模式只读测量，纯P3离线零RPC。
派下一项理由：E同币对fee分层候选已收口，A是LP mint-swap-burn JIT，C是单方向大swap回补，D是C回补局部路径，genG023是腿数普查。F独立检验攻击者front swap→第三方victim swap→同攻击者back swap的三交易顺序模式，研究是否存在传统夹击竞争，绝不实际夹击/发送，也不把pattern叫已证实攻击。
来源只精确P3 fleet_revenue_20261004/rpc_cache.jsonl、fleet_tactics_20261004/rpc_cache.jsonl与明确同目录tools注册metadata；路径在已合tools/r045e_fee_tier_analysis.py，元数据只token地址候选映射，无primaryfeeproof不能当费率验证。可复用最新E strict ABI/trusted manager/方向/gate，但E feeproof函数接受范围仅当前无注入proof，禁止将自造semantic字段当官方证明。搜索排除rpc_raw/secrets/*.env，不查上层整个onchain-research-data/home。零网络/Ohio/key/Alchemy/feed/真钱。
先冻结成功eth_getBlockReceipts完整list块（原E3104，但本题需实际核不硬数），单txreceipt块不得视为完整块；空块成功完整，错误/部分/冲突UNKNOWN。去重receipt与logIdentity，冲突隔离；各块按照receipt.transactionIndex与logIndex排序，未知idx或status不假成功。
分别解码V3/V4可信Swap方向并确认pool/token地址；V4 caller视角负input正output，V3相反，完整topics/data/malformedgate。V2可在token地址有证据时支持，但不猜费率，缺pool metadata/Algebra/unknownmanager单列UNKNOWN。不需要fee已证才能研究directionpattern，但该池fixedfee/税未知不可推净利。
候选定义：同一block同一pool，frontTx idx < victimTx idx < backTx idx；front与back精确同EOA，从receipt.from核，执行to可同/异另列，不因共享router/to就认为同actor；victimEOA必须不同且victim独立txhash。front与victim该池swap方向一致，back相反；一tx同池多swap、多个front/back/victim组合歧义单列ambiguous，禁止组合爆炸堆大样本；预注册最小合理相邻pool-event或非重叠episode规则，既给候选总数也给去重front/back pairs、victims与EOA数，优先一front+一back包含中间不同EOA1..k的局部episode，若边界重叠不计已确认。
所有模式只CANDIDATE_SANDWICH_ORDERING，因缺mempool/calltrace/反事实状态，不确认恶意夹击、受害损失或获利，不把无匹配说RH无sandwich。可能独立arb与普通marketmaking造成同顺序，明确竞争归因UNKNOWN。窗口为离散完整块，按有效已观察块分母描述，不能年化全链/外推n0。
账户净流：front/back攻击者同EOA + each执行contract分账户在两个tx全部Transfer raw_units，内部EOA↔contract转账同实体合并不得双算；不同to是否同beneficiary缺traceUNKNOWN。gas真实两receipt native_wei之和，native完整流缺traceUNKNOWN；无decimals/provenUSD只能raw_units，多token不直接求和，本金/库存归还/flashloan未闭合不得叫利润。受害损失/攻击前态价格/可达USDprofit均UNKNOWN，禁止拿Swap deltas差当净利。未收到证明的数据保持UNKNOWN不0。
输出tools/r045f_sandwich_analysis.py、tests/test_r045f_sandwich.py、ops/t2/liq/REPORT-R045f.md≤30行；out /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045f-high/data 中episodes.csv/json、actor_netflows.csv/json、manifest/sourceSHA/coverage完整块vs单receipt/unknown与歧义表、summary和commands真实输出。3真实案例（不足全列DEGENERATE）；候选及确认样本区分，economicDEGENERATE与三档分开，未知经济保持低成本待命。无需证明存在，n0有效阴性有界结果可接受，不能硬编码肯定结论。所有case完整txhash/block/idx/logs/pool/token方向/gas/rawunits来源可重跑。稳定排序输出，E set-order nondeterminism不要继承到F。
测试生产流程至少：完整同EOAfront/victim/back方向正例；front/back不同EOA但共享to不能合并；victim同EOA不算；idx/块顺序不满足不算；back方向相同不算；失败/malformed/missingmappingUNKNOWN；重复logs/receipt不doublecount；多victim/多front歧义不爆炸；本金零净流、twoTx gas与未知USD/native；不完整receipt-only块不纳分母；真实pipeline至少一次冻结全量运行。合成fixtures与raw真实完全隔离，不只测试手工算术。quote候选结果negative也可，不回避UNKNOWN。只提交本题代码tests报告小commands，不提交大raw，不改源语料或共享INBOX/TASKS，独立branch，不删文件不reset，不spawn、不新任务。45min绝对截止。结束commit/status/SHA后退出待根。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根验收拒绝 medium 44e8de52e82a4e9537794630bbc02810f89b9458，不是spec歧义。实际12tests过但生产反例失败：同idx三tx candidate=1、缺mapping candidate=1；全量遍历366788三元组违反非重叠episode要求。报告success40183把失败receipt当成功（真实成功24746）；硬编码未发现/攻击者0，且1279共享router无法归因独立arb。修真实生产入口并加独立反例测试；定义线性局部非重叠episode，多个victim聚合为一episode，边界歧义单列；报告正/负随真实结果翻转。Transfer账户分别列，未知beneficiary不得直接并不同to为actor。冻结raw不变，零网络。全量复跑、稳定明细、至少3raw例，对自己的正例也复跑report，提交本题文件退出。
