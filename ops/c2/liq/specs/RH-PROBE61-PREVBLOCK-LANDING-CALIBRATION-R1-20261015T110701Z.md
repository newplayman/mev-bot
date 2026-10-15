unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。


ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-probe61-prevblock-landing-calibration-r1-20261015T110701Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-probe61-prevblock-landing-calibration-r1-20261015T110701Z/evidence-20261015T110701Z
18min，仅OUT新文件，0workerRPC/SSH，项目测试socketguard；不自派/不后台/不commit。
一级11:03新单：61历史探针按同boot官方录制对齐块N-1 recv_mono，offset=send_mono-recv_mono(N-1)，对应块N txidx/交易总数/失败数；分档<=5/10/20/50ms的idx分布、拥挤>=30tx子集。跨boot/缺锚/负offset→UNKNOWN，不均匀到达假设，不写63ms/胜率已证。
原61CSV=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/probe-join-hour18-20261014/probe_joined_61.csv SHA a175edc3891bedff9e65200cace6ed0df453504c5f4c9db3c31508873dd0dcb1；同目录audit_metadata.json/probe_hour18_join_helper.py记录原录制3gzipSHA/源位置。官方录制只读既有/home/ubuntu/ohio_research/c020-r039-recovery-20261013T1550Z/feed-20261013T18-0000..0002.jsonl.gz，禁止restart/新连feed。send boot=42a9c274-746e-4176-95ea-ff8ef9f206e0，feed boot须实际元数据原件绑定，不从当前机器boot推过去。不能把probe自己的recv当N-1锚或seq=N-1直接当L2块，须明确frame解码映射/record字段。相同块多条frame取哪条到达须预注册(首个能确证块映射的真实消息)，尾部later条不可择优。
worker0RPC/SSH/网络；先找已有本地缓存(仅已知onchain-research-data及root c2liq backlog/hour18路径按文件名)实际raw，有则纯离线跑；无则交root可执行有界extractor+家庭receipt补采/离线join包，不先捏数。巨量gzip不内存全读、不Mac重计算；真实root采集任务在家庭/data2 nice10/4GiB/oom1000，已封口录制转家庭只读处理，或发送机仅流式提取61个N-1锚的有限读；资源/位置不能满足就给具体路径缺口。上次真实积压131s已证，本次多数负offset应如实UNKNOWN，不可按100ms/block从seq线性回推假recv。
家庭receipt仅61去重块：<=5rps全线共享，logical<=70、单响应<=16MiB/总256MiB，id/params/chain4663/block/hash/全receipt人口绑定，0官方feed/第三方。worker只写root采集计划/脚本，实际RPC留root启动，不用sender46预算。
交表(probe_hash,N,boot,N-1锚源SHA/行/mono,sendmono,offset,idx,total,fail,crowded,route,status)及分桶(区分累积<=阈与不相交区间)、REPORT<=20行、sourceSHA/原stdout.exit。0新签发，>=3非作者原件抽核后才采标定；单探针idx不是套利胜率结论。项目测试强socketguard，临时目录只建不删。