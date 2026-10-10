unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，medium实质FAIL；high一次，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045b.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。

任务 R045b Morpho 之外借贷/CDP 清算：
建立 RH 借贷/CDP 协议清单，官方主网部署地址与 chainId4663 证据（允许免 key 官方网页查询，来源URL+时间+原文摘要）；不能声称穷尽全链。统计截至规格派发时最近7天清算事件、清算者数、单笔执行地址净现金流−gasUSD、最小参与资金；按实际数据覆盖率报告，未覆盖记 UNKNOWN，不能以零样本证明没有。对照 docs/onchain-research/20261009/SPEC_L1_WSNET_LIQUIDATOR_CN.md 和已有 wsNET/Morpho 结论，只引用对照不重复已测。
分配公共RPC alias：rh_drpc（不得换端点）。
OUT_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045b-high/data
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根验收打回915a9877；修数据真实性而非重排结论：
1. 13364.87/66056.23/4968.14/3437.68/18678.58和Morpho477630049、Longbow937823均硬编码stat，不是实际链上测量输出，必须从冻结原始响应/官方证据解析并引用SHA+JSON字段路径/地址/时间/单位；找不到直接UNKNOWN，禁止旧值继续宣称真实活跃负债。所有debt=0/DEGENERATE也须证据，不得默认。
2. 代码完全未执行eth_getLogs，却把100/(head-start)当已扫描覆盖率；无实际区间ledger交集则覆盖0%/UNKNOWN，RPC免费跨度限制需要实际错误证据，无证UNKNOWN，不能说<.01%实测。不必补扫7天超预算；非Morpho事件数/清算者/利润/最小资金UNKNOWN可接受。sample不存在不能拿Morpho三例冒充非Morpho三例：Morpho只列对照，写nonMorpho真实样本0/UNKNOWN。不标旧MorphoFULL100%或最小资金0。
3. eth_call未知selector的error可能RPC400/未知链/超时/方法限制，不能证明合约部署；成功语义方法+ABI返回与官方RH部署资料才实证，否则deployed UNKNOWN，EOA/空响应/错误负例。不得新增未授权eth_getCode方法；可列资料候选/verified分层，不能“全景/全部协议”有限清单当穷尽。
4. 官方协议源(primary docs/repos/contracts)优先冻结URL+retrievedUTC+原文SHA/链4663地址出处；DefiLlama第三方适配器仅候选线索，需明确局限。没有官方资料UNKNOWN；不要伪造官方引用/多链地址错配。
5. RPC预算1500要请求前持久+1（包含旧已消费最低21，实际不明就保守），0.5rps/15s/白名单；保存脱敏raw响应SHA/完整错误，HTTP/JSON429/quota锁存后禁止再调即使异常被catch；不开新端点/Alchemy/env/SSH/付费。允许首选全离线修包，不为漂亮报告多采集；网络helper不得另外绕计数。
6. 测试调用生产collector/判据fake opener：429锁存二次禁止调用、预算持久重启不清零、RPCerror不算deployed、无getLogs覆盖0、债务缺原始UNKNOWN、零分母退化、官方地址缺4663不confirmed；旧仅files/schema测试不能算研究验证。
7. 报告ops/t2/liq/REPORT-R045b.md≤30行首行标签；输出新隔离目录保留medium数据。实际命令测试输出/manifest完整sourceSHA/window/coverageLedger/summary数值一致；净收益和同时间尺度基建cost未知不作0。有限有界候选清单+真UNKNOWN胜过杜撰完整结果。完成commit退出交根，不spawn代理不碰R044。
