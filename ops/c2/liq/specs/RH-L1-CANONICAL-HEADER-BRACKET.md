unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是c2-liq三级agy gemini-3.8-flash-medium新数据获取任务，不返修旧OLS/parser（原backlog两轮已部分收口）。WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-l1-header-bracket-20261014，base815f56c4；≤20min截至2026-10-13T22:17Z。B.3 L1总01:30Z。只做实际canonical header包+非概率时间包络，禁止原统计模型换参后自认通过。
硬线：不删任何文件/PID/tmp/cleanup、不新feed/WS、生产服务/锁/节点~/rh/路由器、钱包/key2/auth/签发，不改别人的tree。仅家庭自有RH AMD d3-111-claude http://127.0.0.1:8547（外部RH RPC0）；历史闸target<=syncedhead−100且非初始resync。nice10≤1GiB threads2，与两个Rust构建合计RSS≤8GiB；Mac<300MB；逐请求≤4/s/并发1，硬最多1500新RPC/原数据≤512MB/真实UTC deadline每请求检查；STOP新control下自身stop，仅可用户/既有stop存在即停，不新碰productionstop。写新独立stage/log/summary/raw append/checkpoint，不覆盖输入；后台bounded计算交真实PID/exit/fileSHA，不模型陪跑长计算。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
输入：AMD /home/d3/mev-research/liq/probe-join-hour18-20261014 （三18gz，SHA0000=2bbe6700…，0001=dcefbae5…，0002=83ef06b4…）；stage-backlog raw_headers.jsonl160 rows SHAfc8d12c6…+metadata310451交易rows/34382seqs。61探针join61rows外置主机artifact /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/probe-join-hour18-20261014，必要只按hash/seq/recv读取；不得获取新feed，不碰正在录制段。探针真实已按时上链、raw recv backlog可到131.8s，旧5s OLS筛42不认严格干净。
任务：从封口metadata得到unique seq87,709,022–87,743,517；确定性均匀选约1000个actual seq高度（含两端），再加61实际落块/已知12V2及V3case两高度，去重总≤1200（预算1500含health），复用已有160 headers但核字段/来源/hash；只eth_getBlockByNumber [hex,false]获取实际number/hash/timestamp原response，请求/响应字节SHA/端点/实际数量留存，header缺失/错误不填拟合值。
新独立script tools/rh_header_bracket.py：对每个消息seq，用下邻与上邻actual canonical timestamp做非概率上下界。只有链block timestamp实际被协议/原数据证明单调（采样跨nodeverify）时，可给条件包络recv_wall − [lower_header_ts, upper_header_ts+1s]；uint second取整误差明确。若中间未取得headers且单调性无法严格证明，必须label CONDITION_ON_MONOTONIC_TIMESTAMPS；不能宣称由sampling完整证明整段canonical。精确已有height header可给 floor-second区间，分离exact vs conditional。不用OLS/点bootstrap，不能拿邻居35块当确切块时刻。
全310451交易rows计算 lag_lower/upper，非transaction/空frame覆盖UNKNOWN，不把tx rows叫全WS消息。标签 conservative_backlog if lower>5s；conservative_clean if upper<=5s（前提时钟/gap/canon各证据成立）；straddles/缺header/失配 UNKNOWN。输出区间表开始/结束/rowcount/max lower/max upper及已知exact header点，真实可定位最大131.8s作sanity。未同窗第二feed/systemmetrics则下发vs本机网络/CPU归因UNKNOWN。
61探针分别配exact收据block header+firstrecv（header hash若receipt有须对齐），输出纯lag排除关联表route n/p50/p90及被排除/边界n；实际gap journal可只读既有本地文件核，seq跳变不是gap；有未知gap/时钟/canonical则仅LAG_FILTERED_ASSOCIATION，不能自认真实性能排名。官方21/EIRA20/BR20分时样本不是公平三路比较。对手2/3/4严格causal仍UNKNOWN，不从swaptopics把trigger猜成strict。
有意义tests：integer timestamp区间、精确/邻居包络、非单调reject、越界缺header、下界>5/上界<=5/straddle、clock/gapunknown不能clean、sourcehash失配。不改旧parser/纯V2classifier，不投资新node/外部archive。报告≤30行首标签，rawheader包SHA、实际原命令输出/测试SHA/exit/PID、本次新增家庭RPC/外部0/key2未用、accepted exact和conditional边界与01:30可用表。commit自己的文件；没有证明就UNKNOWN，计划不算交付。
