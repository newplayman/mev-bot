unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-medium，阶梯v2第一档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045f.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


任务R045g（新题，flash-medium第一档45min）：RH V2池 donation/skim/sync 余额库存异常的只读有界测量，区别A JIT、C/D backrun、E fee-tier、F sandwich；用户R045持续授权，完成一项开下一项。
纯离线零网络，来源只两份P3冻结rpc_cache：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl 与fleet_tactics_20261004/rpc_cache.jsonl；各自manifest/metadata精确同目录，已合tools/r045e_fee_tier_analysis.py可参考其路径与schema。不用R044/Ohio/key/feed；不要扫描其他目录，不查secrets/rpc_raw/*.env。
研究问题：是否存在向V2 pool直转账后非Swap/Mint/Burn出库、或Sync校准的可观察模式，以及已被别人收走的频度。只有ERC20 Transfer方向、标准V2 Swap/Mint/Burn/Sync日志和官方/冻结metadata能证明的事实计数，不能把常规swap结算、LP mint/burn、flashloan/fee转账误判免费余额。
预注册分类：pool输入Transfer同tx是否有swap/mint/burn/sync，pool输出Transfer无swap/mint/burn但无法trace证明skim时只CANDIDATE_UNATTRIBUTED_OUTFLOW；同步后reserve跃迁按真实Sync两uint112比较、相邻有gap前态UNKNOWN，不拿token balances缺证当excess。完整blockreceipts与single-receipt分开、失败/duplicate/conflict隔离。trusted V2 pool需已冻结token0/1/address metadata，不明池或topic/ABI不完整标UNKNOWN。
不调用balanceOf补证、不运行collector。skim tx function selector缺实际transaction input/calltrace则UNKNOWN；仅收款人Transfer净流raw_units，gas实际receipt gasUsed*effectiveGasPrice native_wei，没有decimals/同块USD价/native闭环保持UNKNOWN。未经证明余额>reserve且可获利不要推进；样本n0/覆盖离散不声明RH无机会，经济DEGENERATE与pattern计数独立三档低成本待命。
交付tools/r045g_v2_inventory_analysis.py、tests/test_r045g_v2_inventory_analysis.py、ops/t2/liq/REPORT-R045g.md≤30行，out /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045g/data 下逐pool/tx明细、summary/manifest/sourceSHA/coverage与gaps/commands实际输出。每个结论动态由数生成，合成测试报告只写testout绝不可覆真实报告。抽查3真实tx/block/idx/log索引和Transfer/Sync/gas；不足全列。至少测试普通swap出库排除、LP mint/burn排除、directTransfer候选、无trace skim未知、uint112溢出/ABI截断、missingmapping、failedreceipt、duplicate冲突、gap前态UNKNOWN；真实生产pipeline一次冻结全量执行。报告只有真实数据，synthetic严格隔离。
不得长后台/新任务/扩权限，commit自己code/tests/report，退出供根验收，45min绝对截止。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


原执行器原预算内唯一小返修，截止严格沿用2026-10-11T00:14:30.860848Z，不增加预算、不升级。原提交d847cbcc暂不接受。根已复跑11 tests PASS、全量真实计数equal、3原始案例gas与logbytes一致，以下局部闸门仍阻断。只修这些边界，不重构、不扩范围：
1. logIndex内容冲突必须隔离整个receipt所有pool事件与reserve state，不能警告后继续分类；根反例同idx两条Sync目前仍CANDIDATE_STANDALONE_SYNC。添加真实pipeline反例。
2. ABI严格Sync=1topic/2words，Swap=3topics/4words，Mint=2topics/2words，Burn=3topics/2words，Transfer=3topics/1word；topic word合法32bytes、索引address padding正确、hex非法/截断/超长不崩溃且不能造0；涉及已知pool的malformed Transfer必须使其UNKNOWN/MALFORMED不造donation。根空Transfer data=0x目前donation误报。
3. reserve连续状态需前后两endpoint blocks及中间所有block均完整；相邻单receipt块也UNKNOWN。不要把已隔离冲突/malformed Sync block当可信连续。
4. 报告所有Sync伴随正常事件的结论从实际事件计数生成，synthetic standalone sync必须翻转；UNKNOWN pool不混入可信分母。分类单位是pool-tx 424，不是unique tx400；明确无冲突40183中成功24746/失败15437。成本本轮额外RPC请求0，算力/服务USD成本UNKNOWN，不能说成本0。
5. 按spec交commands.txt实际命令输出、reserve transition明细输出（当前只算未导出），候选收款人Transfer净流raw按token，UNKNOWN不足项保留；样例至少3真实Transfer+Sync+gas引用，确认不覆真实report。真实全量再跑冻结sourcesSHA。不要把V2缺证错写为官方Initialize需求。
6. 加以上反例测试、保留已有11tests；每个结论必须动态，真实/合成输出隔离。仅提交本任务code/tests/report，新SHA与clean status退出根验收。
根证据 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045g/root-review/proof.json。原数据只读无网络。返修真实输出可写新out/data以保留旧交付。
