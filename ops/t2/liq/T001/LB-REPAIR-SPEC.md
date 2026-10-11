unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级 codex luna medium，一级05:25Z明确指定，60min交首轮实现/运行包；Mac本树直接执行，不再委派/MCP/Gemini/agy/subagent。只记录不交易，不签名/钱包/私钥/env/生产/HL机器人VPS/节点~/rh/路由；不下载大包/install/delete/reset/forcepush。临时数据只外置盘。本线R045已停，R044F暂缓，别展开旧题。
阅读 docs/onchain-research/PLAN_20261011_ADVISOR_CN.md 与 INBOX末节 L-B，及外置review树research_notes/链上套利研究轨迹复盘/B3_代币化股票与跨场所外部扫描.md，仅相关E8/C1/R6/R8与来源。外部研究说84%方向/26%定价是假说依据，不能照抄为本次验证数字。涉及API使用仅官方primary docs和实际readonly响应，保存URL/时间/原raw；可从本Mac调用RH/HL公开API短探针，不SSH不访问keys。不要浏览付费数据。
今晚2026-10-11 23:50Z至2026-10-12 02:00Z 首次实时，23:30Z前必须真实5min冒烟。交根可审核的observer+controller+schedule运行包，根负责长跑与部署启动；不要执行器自己留后台长跑或改cron/systemd。
每10s一周期，RH官方 https://api.robinhood.com/rhj/prices/{symbol} 原bid/ask/isTradingHalt，RH全局<=1请求/s轮转并记request ledger；/rhj/assets currentMultiplier归一化，先核实际schema/单位/含乘数与否，raw和normalized均保存，不猜缩放。HL info API xyz universe/metaAndAssetCtxs/allMids及bestbid/ask/L2只读，不得用主dex资产冒充xyz；同股票symbols精确映射，选共有流动性最高6-10只，排序量/深度依据可重算、官方token地址来源保留，GME354冒牌风险不能从symbol认合约。
RH链上主池价: 仅官方资产合约绑定；现成registry仅候选池，按真实token0/token1/fee/liquidity/getCode只读验证，V3 slot0或明确V4 poolmanager读取方案不能假装slot0；Decimals/池方向/sqrtPriceX96价/multiplier/quote资产非USD的换算全部明确，不能定价者UNKNOWN。免费RPC<=1rps起，429停止该采集运行notify，不换付费不key。若RH/HL接口拒绝/无共同6只/池证据缺失，完整披露可观测部分和BLOCKED字段；不fabricate。
采集统一UTC+monotonic ns、source_time、recv_time、age/roundtrip、http状态、每源独立原始raw、归一化jsonl、缺字段UNKNOWN，halt/stale不能给可交易edge。比较RH可成交bid/ask与HL可成交bid/ask，不用mark-mid假当净edge；HL mark/mid仍记录。HL taker费和slippage来自一手或明确参数及深度名义；未知费/深度/股价开盘源则成本/净edge UNKNOWN，设gross/net/cost阈值纯变量。通过净edge>2*往返成本且>=4/6周末同向；>=4无netedge止损；单夜不能判通过，DEGENERATE未足6周。无仓位任何发送。
回看1-2天并行准备：HL xyz candleSnapshot+RH历史价接口协议与~14周末日期列，archive eth_call/key由根单独授权后才可运行；本执行器不key3，不批量archive。交明确历史源覆盖/可行性计划，不把缺失历史数据填方向。真实开盘引用须一手/可核时间，尚未到周一 UNKNOWN。
测试真实生产入口fake HTTP server的字段/multiplier/错mapping/stale/halt/429stop/定时窗口UTC/限速全局/持久raw/SHA、6资产轮转/CLI安全只读；至少正常3周期，反例必须走observer同入口；零网络fake单元要标synthetic。实际短metadata探针保存证据不超过200public HTTP请求，不吞错误码。
交tools/lb_weekend_observer.py及控制器(命名自定)、tests/test_lb_weekend_observer.py、out/lb/preflight inputs/assets/routes/sourcebindings/raw probes/outputSHA/commands；ops/t2/liq/REPORT-LB-PREP.md<=25行，根启动5min冒烟与定时23:50Z计划；60min明确ownedfiles commit冻结退出，shell PID守护通知根，不自行派后续。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

根首验66d8f441，6 unittest PASS 14.082s，未合未启动smoke。原luna medium原60min预算内一次返修，deadline仍06:56:34Z。今晚时限不变；禁止任何新网络/metadata/RPC探针（原总304超spec200，报告披露；无key泄露证据，不凭此新增费用），本次只用保存raw和fake server离线。
B1 核心缺交付：observer没有任何poolprice/slot0调用，poolpreflight一次snapshot不能代替今晚链上时间序列。接routes.json入observer/controller，循环只读eth_call(slot0)严格JSONRPC id/error/word/padding/sqrt正数/chainId验证、pooltokenasset映射/decimals/方向，保存原始响应/recv/mono/params/block_tag；USDG价只记quote单位，USD转换UNKNOWN不假当$1。429立即stop/return非0/notify文件，未知字段也照实记；不换端点/key，无广播。
B2 HL xyz mark本版只allMids，必须周期metaAndAssetCtxs按同universe索引取mark，mid单列，不把mid_or_last叫mark。l2Book响应coin必须==请求xyz:symbol，wrongcoin生产counter已冻结 /Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-root-review/wrongcoin_counterexample.json。wrongcoin/stale/未来timestamp/缺身份/坏价/NaN/Inf/非正价/crossedbook/坏multiplier必须UNKNOWN，不能GROSS；future时间不得max(0)伪鲜。
B3 RH raw underlying USD乘currentMultiplier为token-equivalent USD，这一步保留；HL通常per-share报价，跨场所edge必须统一每share(raw RH vsHL)或者把HL双边也乘同multiplier token-equivalent（明确basis）。池quote_per_token如比较应先除multiplier到share并保留USDG不是USD，不把乘数制造正edge。加multiplier2对称正例gross应保持不变及wrongcoin生产fake反例。
B4 10s轮转实际每标的80s，根需要明确每选中标的目标10s采样；RHAPI全局1req/s且freeRPC≤1rps，通过独立限速源/固定轮转clock，RH8个price起始覆盖一个10s轮次，HLmark/mid批量每轮、L2与RPC各标的在预算内只读；不能无穷线程/任意并发RPC。若实际超10s记录overrun/实际per-symbol间隔不要宣称10s；8标的fake 3轮证每symbol有3quote+pool+mark记录、限速与429停。
B5 assessment当前只累积gross/net正方向，不用周一开盘真值，且valid不足6先DEGENERATE导致>=4无edge止损永远不触发。观测阶段不得凭同符号median给“预测正确PASS”；缺周一actualopen/fri-close方向配对/费用/滑点则UNKNOWN或DEGENERATE，不自动PASS。固定判据>=4周末无netedge可STOP（必须有效成本/样本有证，UNKNOWN不能算noedge），含negative预测方向、样本6不足、4证实无edge反例。今晚一窗口只DEGENERATE。
B6 正常窗口end obs.stop=True却exit2“stopped_on_429”误报，分stop_reason/normal_end；controller必须02:00Z硬终止子进程并记录已退出（超时I/O有限10s外层保护），不孤儿不超时继续采集，fake subprocess end退出/429非0测试，只研究脚本没有系统服务。
B7 后台长跑仍根亲自起，控制器可以前台睡到23:50但带absolute路径/SHA pin/独占run锁防重复、windowend不给过期启动；5min根验后起，不worker起。交更新pack/code/tests/report≤25,outputSHA/可root一次5mincommand并保留原始304raw；原预算冻结commit。
