unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044一级19:56Z明确spec遗漏，同档gemini-3.8-flash-high重做不计失败；本次新的有界40min。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-alchemy-tenblock，base4b58d6d8。根负责真实部署/900s/2h，执行器只离线代码/fake测试，不SSH/真实RPC/真实feed/读env或密钥；不资金/钱包/live/RH_LIVE_ARMED/生产服务/节点/删除/reset/他人树。只改tools/r044*及本树自有ops/t2/liq/T001/R044-TENBLOCK*报告/包/控制模板，不改Rust/不出新二进制。
现有A/区间机制gate+HTTP→localWS bridge；一级最新要求覆盖以前“上游watchlist地址分批”的spec：Alchemy免费getLogs单次inclusive范围<=10块；上游不带address过滤，取全logs，本地按watchlist和实际engine订阅地址/topics匹配后push。RPC filter只fromBlock/toBlock，不能加address/topics绕回先前设计；正常每10块一次约0.9req/s，head轮询约1s，可有界少量时戳/reorgheader，不逐块getBlock。
1 cursor从真实engine订阅start开始，from=last_complete+1，to=min(from+9,current_head)，按照10块顺序切片，无跳块；当前head较远也不能把单次范围扩大。每片抓取成功+本地过滤+全部WS send完记录range_complete再推进cursor；空片取全logs[]或过滤后0条仍覆盖全部10块。遇partial send/failed RPC不推进cursor。普通case多订阅不得某个成功就提前全局推进；至少实际单engine logs正确。
2 全logs本地筛选：实际watchlistJSON含pools，1080pools=464普通地址+616 V4 IDs，465去重addresses（464+可信manager）；复用4b58校验及优先actual subscription addresses/topics，RPC upstream不带address。严格匹配20byte地址、topic0 OR集合/任意通配位置，V4 manager/logpoolId按watchlist确定，不误送非watchlist池、不丢有效池事件；不以字串包含假匹配。记录raw_returned_count/local_filtered_count/delivered_event_ids，覆盖是全slice取日志完成与已筛事件发送成功，空过滤结果也是covered。
3 错误原文：保留JSON-RPC完整error对象(code/message/data)和HTTPstatus/原body的脱敏版本进range ledger+metrics；不得只有false/只截message丢data。全端点URL/token/key只env文件引用不得打印/写argv/报告，gate已redact，bridge从loopbackgate收到错误也保留脱敏完整上下文。root要核错误同rpc.responses.jsonl，不人工读取真实secret。
4 连续失败>=10马上failclosed停止本次bridge/engine（bridge非零exit/marker+runner必须响应），记录失败次数/最后range/error/stop原因，notify由根控制器；计数只在getLogs成功的完整slice后reset，不被head成功重置。不能无限扩大或无限重试。不对429/quota/cap重试，第一次即停（不能等待10）；未知响应/invalidlogs标错误计数，不伪造coverage。单次响应大小确实超限才同一slice减为<=5块，保留错误证据，不因任意error乱改端点/key/付费/预算。
5 12rps共享gate（含bootstrap/head/slices），smoke12000/formal100000总element硬限不变；ledger持久failclosed、HTTP429锁存/secret tests原样保留。runner新marker或bridgeexit正确停，不吞engineexit；下游WS本地只读。大catchup loop async不要starve subscribe/close/signal，冻结engine900s有效窗口的真实chain head，cleanup不刷新分母/不继续请求；短freeze取head仍过gate预算，不用lastdelivered冒充end。
6 A验收：成功range union裁同窗口/链上块数>=95%，empty自然覆盖，重叠去重，internal gap/失败slice不凭headers消除；所有事件裁同窗，engine处理/bridge真实交付单列无门槛，bootstrap jobs_ok/jobs_failed单列无门槛缺任一UNKNOWN。不要恢复旧100%bootstrap/engine空块ACK门槛。未补tail如实算，不能为了PASS缩分母。
7 fake测试必须实际上游reject跨度>10、rejectaddress；8.8块/s成功追齐+请求数符合按slice数量；已落后20/100块严格10切片且顺序连续；空返回/本地全部过滤0仍covered；非watchlist logs不会push；topics/V4pool正确；overlap union95/94负例；full JSON-RPC error code/message/data保留；连续10失败退出且第11次不得发出，head成功不reset、成功slice reset；HTTP429首次即停；body-too-large才5块；shutdown/freeze/secret/cap回归。保留测试raw输出，不能写死PASS，不用真RPC。
真实前轮错误root路径 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T193151Z-alchemy-range-final-raw-metrics.json（只读，等根回收完成）；此前第一个3块成功/from85250412随后越拉越大1286失败。当前engine二进制d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3不改，inputs/publicvendor从原runpack引用不复制secret；无hook模型，旧tax UNKNOWN，不能声称净利。
交独立commit/diff/SHAs、实际测试输出、≤25行报告、可直接部署的新runtime与rootcontroller模板（先根独立range重算PASS notify再2h；失败停保留raw）；源码和worktree clean。不要实际deploy/启动长跑，只根验收后起。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
