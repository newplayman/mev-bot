unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，medium交付实质失败，已用一次；本high仅试一次，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045c.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。

任务 R045c 大额 swap 后回补 backrun：
仅测量大额单池swap后同块/下一块不同执行者的价格回归交易；预注册大额阈值（如样本金额p95并报告绝对USD阈值）、需要真实方向/池价格变化，交易序与log序确保因果，回归不等于套利。统计原触发数、回补数/金额/执行者、lag=0/1分布、扣gas净现金流与N+1可达性区间；缺价格/净流/覆盖记UNKNOWN；给慢速路径判断证据，不发送。
分配公共RPC alias：rh_blxr（不得换端点）。
OUT_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045c-high/data
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根验收打回412122b9，必须修实际研究逻辑，不能只改报告：
1. matcher只用a0符号反向，没有比较价格。根fake反例：同池pre sqrt1000→触发900→第三方600→反向candidate700，离pre距离100→300却生产analyze计回补1。先恢复pre-trigger价（同池上一条Swap post sqrtP，首条缺前态UNKNOWN）；后续必须真实postprice更接近preprice并区别部分/过度回归，保留中间所有交易序；方向反向不是充分条件。样本abs sqrt距离只是根反例展示，请正式按明确价格尺度计算并记录。
2. 不硬编码ETH2500或无来源USD锚价；只有同块/有日期价格证据可换算，否则native gas保留原单位+USD UNKNOWN。USDG等假设锚须明确标assumed而非real USD，可按原生稳定token规模分层报告，p95仅可靠同尺度样本。缺decimals不能默认猜。禁止默认无价格p95=3788.99。
3. 原69行=53个唯一back tx，48from。区分trigger-pair关联/唯一回补交易/执行者，重复回补不能重复算利润。重叠缓存按blockhash/txhash/logIndex去重并检查冲突；cache有空回执也覆盖，有选择性块不能冒充全窗口。报告coverage时间范围/连续区间/gap/选择偏差，不能概率外推。
4. 用真实logIndex，不是enumerate receipt.logs。根抽验back0x4eee62…2953报告log2实际0x2e；各案例修正，并实际复核3对tx/raw地址/block/txIdx/logIdx/前后价格证据。
5. 报告SHA前缀0c0ce7f7/7d6c6d05与manifest真5c488289/7f4bc409冲突；全部从冻结manifest生成；禁止旧结论“≥70ms同块可达0%”“idx≤3 54%~87%”“持续多块窗口”无计算直接写。N+1可达性如无时序/净利证据UNKNOWN，不硬判同块0%；基础设施成本也UNKNOWN而非免费RPC=全成本0。
6. 单笔gas实际receipt，全执行地址净流未能计算则UNKNOWN；回归候选不是证实套利。所有无法定价/前态/净利的项须数量/覆盖，不要误判放弃或推进。
7. 测试必须调用生产analyze/matcher：上述反例应拒绝，真实回归阳性、同块顺序/同executor/同方向、首条缺preUNKNOWN、跨块gap、空块覆盖、重复cache冲突、真实global logIndex、缺价格UNKNOWN；不能像旧test_backrun_matching自行复制表达式后assert。
8. 输出新的隔离目录，保留原medium数据和根negative-case，不覆盖。不联网也可交有界样本，缺证写UNKNOWN，不需等补全世界。报告≤30行+明细manifest/summary+actualtests+commands；gitcommit仅自己文件，不碰R044或其他任务。

本次为原high预算内唯一局部返修，不算升级；绝对截止仍原21:41:26Z，不重置45min。
18f14115原12tests根PASS，根旧反例已拒绝。但前态恢复idx>0直接取池上一条swap跨未覆盖区间；根已计算5662所谓已知中3008跨gap，34对中17对受影响。仅补连续覆盖门禁：上一池swap到当前swap之间所有块完整covered才可pre_state_known，否则UNKNOWN；同块可取相邻池swap前态，跨覆盖空块可延续，跨一块缺口必须invalidate。候选prestate也须检查，不得None算术；parse冲突要阻断研究输出或剔除受影响位置且报告数，不只记录冲突后继续confirmed。
稳定币decimals当前只从symbol推6/18，不声称已核确凿。需要实际token地址/decimals资料字段证据，若无可将明确assumption附在金额/阈值/每条明细，写假设单位而非verified USD；不扩大采集补证。sqrtP距离为代理尺度须明说sqrt-price metric，不能叫确切价格百分比。其他high逻辑保持，修report/JSON所有数字，旧输出保留/new small-repair目录。加生产analyze小数据E2E跨gap禁止、跨连续空块允许、candidate缺preUNKNOWN、冲突不confirmed；原12项通过，真实再复跑，manifestSHA根同样三份，不得改原语料。完成新SHA交根，不自己开下一任务。
