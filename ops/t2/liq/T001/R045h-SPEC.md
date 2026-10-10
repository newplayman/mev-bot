unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-medium，阶梯v2第一档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045h.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


任务R045h：新的只读Flash借贷事件与使用者普查，区别此前JIT/backrun/fee/sandwich/donation。阶梯v2 flash-medium首档45min，纯离线零网络，两份P3冻结rpc_cache和同目录registry_compact metadata。禁止任何其他数据树扫描/Ohio/R044/key/env/网络。目标是识别标准V3 Flash事件与同tx Swap使用路径、借用规模与协议收到paid值，而不是把贷款规模或paid当套利毛利。
来源仅 fleet_revenue_20261004/rpc_cache.jsonl、fleet_tactics_20261004/rpc_cache.jsonl（路径如前述）；冻结metadata同revenue/tools/registry_compact.json。解析标准事件Flash(address indexed sender,address indexed recipient,uint256 amount0,uint256 amount1,uint256 paid0,uint256 paid1)：topic运行时keccak由精确签名生成（现有Crypto.Hash.keccak或仓库已可用keccak，不下载）；3 topics/4 words/address padding验证。未知ABI/metadata标UNKNOWN，绝不猜解或把所有V3风格事件当标准。
Receipt必须成功，duplicate/content conflict严格隔离；完整块和单receipt分母分开，gaps不能当无事件。统计标准Flash tx/events/pools/sender/recipient top1，amount0/1与paid0/1分别raw单位，token方向依冻结metadata。paid通常是付给协议的金额，不是借款本金归还与获利的证明，paid-amount会误算，禁止盲减；Flash fee语义若无已冻结primary ABI实现证明则UNKNOWN。零amount但paid>0称候选donation，不计borrow，有证明确borrow>0单列。
同tx>=2标准Swap仅candidate multiSwap-use，不等于原子套利。分析Flash发起者/recipient/receipt.from/to全部Transfer按token净流、gasUsed*effectiveGasPrice nativewei，复用cycle_closure但missing fulltx/native/wrapped身份保持UNKNOWN；不跨币减gas、不把shared contract当同一EOA、不将flashloan入账当毛利。可比fee/净利只在同币原生单位且语义证据完整时，缺则DEGENERATE/低成本待命，不能由n0放弃整链。
输出tools/r045h_flash_usage_analysis.py、tests/test_r045h_flash_usage_analysis.py、REPORT-R045h.md<=30行，out/data逐event/tx/pool/actor CSV/JSON，sourcesSHA、coverage/gaps、summary/manifest、实际commands/stdout。3真实案例Flash及Transfer/gas raw索引（不足全列DEGENERATE），没有Flash也交完整零样本语料计数并抽3非Flash事件负例，禁止造发现。
至少测试真实生产pipeline路径：成功Flash正常borrow、amount=0 paid>0分类、paid非利润反例、topic/words/padding截断或超长/invalidhex、failedreceipt、duplicate/conflict隔离、missingmapping与不明token、multiSwap不当套利、同收款者跨币净流不相加、n0/smalln退化；合成report必须testout不覆真实数据。代码不能硬编码样例hash选择和实测数字defaults，报告每数由实际变量生成。交付完整程序而非plan，commit自己文件，退出由根验收，禁止自开下一项。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

