# T281 阶段 C 实盘机影子部署清单（准备件，尚未上传/执行）

依据：T278规格47bf8c31＋A1–A4附录c3224f10；一级已派现S作者sonnet第三档做阶段B，限120min。本线不另派合流。B非作者审通过后按A3推进C，不等待真钱授权；任何真实提交属阶段D另规格和用户t2原话。

## 1. 开始前必须填实的五件输入

| 检查项 | 需要的实际证据 | 当前 |
|---|---|---|
| B候选闭包 | 新ROOT /data2/liq-g2-stageb-<实际UTC>、源manifest、统一Cargo.lock、release binary及动态依赖SHA | 待B交付 |
| M1 | 不给route_id重发现阶段A同fixture V3→V2，输入/输出/毛利逐wei一致，同事件走到本机桩ACK | 待B交付 |
| M2 | 一进程常驻、增量缓存、逐事件不重装ClosedCacheDB；startup与稳态分开 | 待B交付 |
| M3 | K1 EXEC53逐条召回/未召回/缺状态/截断/不支持；缺状态最小清单已报一级 | 待B交付，不能以3状态外推 |
| 独审与模式 | 非作者agy2 high的B ACCEPT、影子模式0生产key/0提交/无生产文件访问的原负例 | 待B非作者审 |

B源及binary固定后才填SHA和真实CLI；不把阶段A旧二进制f8e7e809当作B成品。缺项保留UNKNOWN，不制作假ACCEPT。

## 2. 放置与启动边界

- 实盘机ubuntu@18.188.1.151，仅在/home/ubuntu/ohio_research/新唯一g2-stagec-<实际UTC>研究目录放冻结release二进制、配置、manifest及必要只读fixture。不得上传target/cargo缓存、在该机编译或运行代码agent；不得碰节点~/rh。
- 上传前后比对同一SHA、ELF架构/解释器/共享库闭包及已有运行环境；缺运行库交回，不擅自安装软件或改服务。
- 只引用自家ws://172.31.20.134:9642；不新连官方feed或外部RPC。本阶段若实现必须取新RPC状态，先列自身缺口与内网端点，依T278派码0新RPC范围交一级处理；不能偷偷用第三方补齐。
- 模式必须从B实际CLI/help和审查原件确定，不猜参数。冻结命令包含cwd/解释器或ELF绝对路径、argv/配置SHA、唯一out/测试ledger/测试UDS路径、终止期限，存COMMANDS.json。当前模板不含可运行启动命令。
- 合成测试key只在进程内生成并零化；不读生产key，不拿真实EOA/资格冒测试身份。所有测试token/意图/日志独立研究路径，不获取生产wallet flock、不改生产账本/STOP/LIVE，不启动真实submit adapter。
- 先显式300s pilot；通过只读模式与资源/积压/连接闸后继续同一受控影子流程。启动/延续沿A3已批准范围，不用systemd/cron/sudo、不重启其他进程；只对本任务已核身份的PID停止，留文件，不做宽pkill。

## 3. 连接与资源检查

- 启动前只按已知PID的pid/ppid/lstart/stat/comm核现有相关研究进程，不查args/cmdline/environ；不能确认旧9642连接归属时先报一级，不盲开第二实例或杀旧进程。
- 使用实际已审主机级连接账本与flock机制，记录本小时已有连接/新建/失败/退避/永久停；并发1、滚动小时新建≤6，退避30s→600s，任何4xx/挑战永久停。账本缺失/不可读/锁失败拒连，不新建私有计数绕主机帽。
- 读线程先取mono时间戳，接收/解码/应用队列有界；下游慢不能主动断开重连。记录队列深度、最老事件年龄、spool/丢弃计数；无法保持状态连续即受影响epoch UNKNOWN，不产过时候选。
- 采本任务CPU/RSS/队列、系统steal/iowait/磁盘余量，已知PID安全字段即可；日志滚段与磁盘阈值采用B实际已审配置，不能无帽写满。暂停不得改nitro/节点配置或重启服务。

## 4. 指标与每日口径

同boot单调时钟逐事件写ingress→decode→apply→search/quote/amount→ABI→测试token/STOP→合成sign→测试持久化→shadow-end。带block/tx/prefix/epoch、触及池、环/金额/本地毛利、费用阈值、截断/拒绝原因、cache miss与样本是否重放。

| 指标 | 统计要求 | 禁止混同 |
|---|---|---|
| 上游→9642我方到达 | 原时间戳字段/来源、clock域、偏差界、p50/p90/p99/max/n；无法证明同钟则UNKNOWN | 不用秒级block.timestamp伪算ms，不称官方直连差距 |
| 稳态CPU连续span | release/profile/binarySHA、同一事件连续时间、分段和、p50/p90/p99/max及全失败分母 | 不拼旧样本、startup不冒稳态，800us/10ms合同保持 |
| would-send | UTC窗口起止、有效在线秒数、原始唯一事件/环/epoch去重、真实计数、所有过滤与放弃分母 | 合成token下仅shadow资格，不能称真钱发送资格；短pilot不称全天实数 |
| 日额与覆盖 | 完整UTC日给真实笔/天；部分窗单列观察数和观察时长，估算若给需标假设 | 不按竞品毛利冒我方净利，未知定价单列 |
| 公网ACK/上链 | 阶段C统一UNKNOWN/未发生；submit_attempts和broadcast计数必须0 | 本机桩ACK不是排序器受理，不把0提交写成20ms端到端PASS |

观察到首个真实当前态would-send立即保全原件SHA并报一级，记录后续状态供只读核对；不因阳性自动发送。无would-send也按真实人口和过滤原因交付，不隐藏UNKNOWN。

## 5. 上线后的收据与停止闭环

- 启动收据：B独审、freeze manifest、主机/CPU/FS信息、传输前后SHA、真实命令、实际PID/start、连接账本快照、0key/0submit约束的运行证据。
- Pilot收据：300s原stdout/stderr/退出码、逐事件JSONL、队列/资源/连接统计、单独计时与would-send分母。只有安装/启动成功不算实时链路通过。
- 正常常驻每小时追加健康/计数，日界生成整日/部分窗统计；退出保留原因、最后epoch/序号/账本。进程意外退出不做无帽自愈，按连接账本及A3受控规程处理。
- 条件停止：4xx、小时连接帽、状态gap/epoch不可信、0提交边界失效、资源/磁盘闸失败。停止仅本影子PID，不停feed producer/节点/其他录制，不删除产物。

本清单只完成准备。当前未上传/启动/新连接/读取key/发送交易；SMOKE晨间原文未本人贴入前依旧不执行任何部分。
