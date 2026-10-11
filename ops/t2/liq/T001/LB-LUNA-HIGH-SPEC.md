unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级 codex gpt-6-luna high，阶梯v2升级一次：medium66d8f441缺实时pool/mark/wrongcoin，原预算repair7319eff6仍真实16条slot0全失败。45min完成，单档一次，不再委派/MCP/其他agent，不碰生产/节点/路由/HL机器人VPS/钱包/env/key；0真钱0网络。本次只离线修核心实现，不再采public HTTP（medium已304超spec200已披露）。允许已有本树preflight raw与根proof，只显式ownedfilescommit。
完整一级题：L-B 股票代币RH与HL xyz周末信号，只记录。2026-10-11 23:50Z→10-12 02:00Z，23:30Z前根真实5min冒烟。6-10共同深流动性标的，每10s采RH bid/ask/halt+multiplier token/share双单位、RH链上poolslot0价、HL xyz mark/mid和可成交双边；RH API全局<=1req/s、freeRPC<=1rps、429任源立即停且notify，不换端点不key；HL API仅Mac，旧R045停止/F暂缓，不做engine。
基线7319eff6三文件及preflight已在本树。根failureproof /Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-root-final-review/actual_counterexamples.json，实际16slot0字段全来自preflight/rpc_raw与preflight_depth/rpc_raw，6/7word，不是测试fake一word。
必修1：decode_slot0用正确完整ABI形状，不能len==66或FakeServer只回uint160。标准7tuple与已有证据6tuple（候选分叉）严格首uint160/tick int24/padding/tail布局校验，保留layout类型/不把候选label当官方协议。真实7/6raw逐条进入生产价函数，unsupported shape/error/id/wrongchain零价UNKNOWN；坏padding/截断/多word/overflow反例。不猜Algebra/globalState。根独立用真实raw复算sqrt/decimals/方向。
必修2：validate_route_binding不能凭registry_venue=='uniswap_v3'拒MSTR/NVDA/SNDK；官方RH token address+已采token0/token1/fee/liquidity/code/decimals/链4663证据决定是否可采价，registry标签仅候选协议不能造“已官方”。官方RH assets地址与routes所有symbol绑定检查，坏address/换token/缺checks/重复symbols直接UNKNOWN/不回退偷偷选别的8只。
必修3：10秒每标的采样采用独立有锁限速器与固定时钟（RH API8price/10s<=1rps；RPC8slot0/10s<=1rps，chainId在setup一次验证与可低频refresh，不每个slot0重复）；HL metaAndAssetCtxs/allMids每轮各一次映射给8标的，L2每标的读一次。允许有限并发<=8 workers，但两source全局limiter确保任意1s窗口最多1开请求，记录start/recv/mono/每symbolactualinterval，离线fakeclock+真fakeHTTP 8asset3轮验证正常约10s（明确定义容差与overrun），不能patch sleep消失然后宣称实际采样达标。慢请求记录overrun，背压不无限积累；未完成不能拿旧值重复写新时间。429共享stop后等待中的calls全取消，不继续chainprobe/下一source。
必修4：频繁meta/mids/pool与RH双单位同源identity严格；原wrongcoin等闸保留。只有RHunderlying/share与HLshare比较gross；RH乘multiplier仅token价，pool quote_per_token用最新multiplier能给quote/share但USDG不当USD。fee/slippage/open缺证=>netUNKNOWN，单周DEGENERATE；>=4已证noedge STOP；PASS必须同4周同时方向正确且净edge>2cost，而非4方向week与4edgeweek取不同集合。不评价84%/26%假说为验证事实。
必修5：controller预定23:50绝对路径/SHA/独占锁/原inputsSHA，02:00硬终止flush+确认退出，正常结束0/429非0；遇setup不足6/所有pool失效不能return0“smokePASS”。观察器status与controllerexit分开，原raw/请求ledger/assessment全部留。collector安全仅GET RH/POST HL info/JSONRPC eth_chainId/eth_call等read method白名单，禁sendTransaction等字段，endpoint固定public保留routepreflight，不加载keys。
交tools/lb_weekend_observer.py/controller.py/tests/test_lb_weekend_observer.py+out/lb/high-20261011 inputs/sha/commands，REPORT-LB-HIGH.md<=25，实际teststdout/codeSHA/真实冻结raw对照。禁止worker启动长跑；根验后立即独立5minsmoke，再排 tonight controller与shell guard（不是cron）。45min冻结退出，PIDguard通知根，失败交一级不换sol。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
