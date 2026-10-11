unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
一级01:45Z临时裁决直接 codex gpt-6-luna medium（临时阶梯medium→high每档一次），本轮45分钟绝对截止，每线最多2并发；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
本轮完全离线0RPC，禁止任何网络/代理/端点探测；原公开RPC许可在本轮不适用。Codex若也额度错误即停并交根ESCALATE，不替代其他模型。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045i.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


新任务R045i：RH已冻结V2/V3 pool的Swap名义数与真实Transfer结算差异，识别token扣款/多跳结算歧义；区别之前JIT/backrun/fee/Flash/donation，不重跑同题。flash-high第二档45min。R044最高优先级，本任务纯离线0网络，无key/Ohio/R044数据。输入仅两份P3 fleet_revenue_20261004/rpc_cache.jsonl、fleet_tactics_20261004/rpc_cache.jsonl（前述完整根）与同revenue/tools/registry_compact.json。不得扫描其他目录或将输入写回。
问题：在冻结已映射标准V2/V3 Swap中，各token Swap amountIn/Out是否与同tx实际pool入/出ERC20 Transfer raw单位相符；差异候选是否能由同tx多Swap、mint/burn/Flash/donation/路由歧义解释。只有唯一pool-tx单Swap、无LP/Flash/其他独立Sync活动、合法完整ABI、Transfer身份完整且token metadata明确的才入可对比分母；其他只AMBIGUOUS，不把amount差当tax实证，不宣称有免费套利。
严格V2 3topics4words，V3 3topics5words、sqrtPriceX96<uint160/liquidity<uint128/tick signextended int24，indexed address padding32bytes，未知非标准ABI隔离；V3正是poolinput负是pooloutput。V4不纳入此比较，计outside。标准topic运行时keccak，缺ABI/unknown token mappingUNKNOWN，日志identity重复去重/内容冲突整tx隔离，receipt.status成功门禁，failed/missing分开。不要复用H的未验收economic/uintbound函数，复用loader也自行核。
每pool-tx token分开计算gross Transfer into pool/out of pool以及净流，不能跨币加，不把txfrom的净现金和pool的净现金混除。单Swap匹配容许精确= only（raw无容差）；转账超过swap数可能donation、两条入转账/出转账可能fees、mint/burn同tx等必须AMBIGUOUS。名义输出to若是下游pool仍可观察poolgross输出但实际recipient净到账需Transfer一致identity；无法追踪internal/balance/token非标准日志就是UNKNOWN，不能只凭tokenTransfer log证明balance实收。候选标签CANDIDATE_SETTLEMENT_MISMATCH，tax_rate_verified UNKNOWN，无balance/trace证据不能VERIFIED_TAX。
统计unique tx/pooltx/tokenlegs与matched/mismatch/ambiguous/unmapped/malformed分母，分token/pool/venue列差额raw、ratio仅sameasset denom>0；denom0 DEGENERATE。保存实际gas receipt，不跨币减gas，无USDprice成本与可达净利UNKNOWN，经济n0待命；借贷/结算差异不作推进/放弃。样本稀疏无法证伪整链。已映射metadata仅冻结归属不是primary ABI/税率证明。
交tools/r045i_settlement_analysis.py、tests/test_r045i_settlement_analysis.py、REPORT-R045i.md<=30行[DONE]/[BLOCKED]首行。out本任务/data逐pooltx/tokenlegs CSV/JSON、summary/coverage/gaps/manifest/sourceSHA及实际commands.stdout。3原始差异案例（不足全列并DEGENERATE，补正常结算负例凑检查不能伪造候选），完整tx/block/idx/log indices/Transfer与Swap rawwords/gas，根可逐字复核。
必须测试真实pipeline：正常V2/V3 raw一致、synthetic扣款只candidate、multiSwap/mint/burn/Flash歧义排除、unknownmapping、failedreceipt/logduplicate/conflict、截断/超长/invalidhex/uint160溢出/int24signextension错误、零分母、无price不跨币减gas、不覆真实report。每报告数字由summary变量生成，无真实数字default/写死样例hash，synthetic outputs只fakeout。提交完整可复跑程序真实全量最后一次生产pipeline结果，不只计划。只提交本题文件退出，禁止自开下一项/扩权。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


首轮90cdf877根FAIL，原agy high因RESOURCE_EXHAUSTED无代码退出，不计实现失败；按一级01:45Z替换为luna medium首档45min。根14testsPASS、fullreplay counts一致，但不能采信11808/23：缺失Transfer被造gross0并计比较（根反例名义100in/90out无Transfer仍2候选）；malformed Transfer空data也只counter后抹掉继续候选。必须修真实生产pipeline，不能只调报告。
1 nominal>0时相关方向无Transfer就是UNKNOWN_MISSING_TRANSFER，不进可对比分母；有对应token malformed Transfer则相关pool/token leg MALFORMED/UNKNOWN排除，不用剩余合法logs冒充完整结算。addr/padding非法无法定位的情况failclosed相应tx全部受影响候选。同tx其他独立Sync/LP/Flash/multipleSwap歧义按原spec明确排除，不仅同pool单Swap就假称同tx唯一；如多跳观察需单列非确证分母。
2 ratio denom0不写0，标DEGENERATE/N_A，原生0delta等价匹配可单列但非ratio样本。gas缺/非法UNKNOWN不造0。报告rounding偏离主要与费用机理必须来自具体计数，+1raw只是观测不证明callback rounding、fee/tax因无balance/trace皆UNKNOWN。
3 pool-tx、tokenlegs、unique tx统计单位分开；原报告歧义131但coverage173legs，不混除，补完整discrete gap区间/成功收据原始分母。未知venue/pool有标准topics不当ABIverified。V4outside单列，metadata与Swapversion一致需校。
4 原报告错位worktree根REPORT-R045i.md，真实最终写ops/t2/liq/REPORT-R045i.md<=30行；合成test report绝不覆盖实际。完整txhash/logidx原始字节3distinct真实候选tx（不足全列DEGENERATE，补normal负例标清不能fake），不要拿同tx两个tokenleg称3笔交易。retain原SOURCE数据/原交付out，不改。
5 新输出在 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045i-luna-medium/data，snapshot sourceSHA、coverage/gaps、CSV/JSON完整legs+rawword+Transfer身份，实际commands/stdout、fullpipeline真实最后一次跑。纯离线0RPC，R044文件/key/Ohio不得碰。
新增真实生产pipeline反例missingTransfer/malformedTransfer、multiSwap跨pool、未知pool、zero denom、gasmissing、报告防覆盖；保留14原测按正确预注册口径调整，代码经济待命n0不由差异判获利/税。交新SHA和status退出根验收，禁止自升级/自开新题。

本轮root额外约束：先读本题原14tests/90cdf877代码、根拒绝证据（根树ops/t2/liq/T001/R045i-ROOT-REJECTION.json），不要重跑其他类别或碰R044；报告必须数字插值，默认真实研究main产物只能本任务data，fake反例output隔离。真实全量重新计算23旧候选与11808旧比较分母，不保留旧数作为新结果。任何未知现金流/税率/收益必须UNKNOWN，不能从单纯log差异推到获利。45min一次完整交付，commit并退出，独立PID守护通知根；不自行开新题/升级/notify一级。
