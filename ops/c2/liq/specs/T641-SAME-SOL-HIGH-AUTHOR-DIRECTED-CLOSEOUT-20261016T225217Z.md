# T641 同一sol/high作者定向续作，先等旧轮退出，不并写

你恢复同一session 01a146e1-325f-78d0-b92a-6e83ecea33b1，模型gpt-6.1-sol/high。旧R1 OUT为/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t638-t626-cursor-extension-bootstrap-sol-high-20261016T224205Z/evidence，已经退出后才有本轮。旧件只读保留。新ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t641-same-author-directed-closeout-20261016T225217Z/evidence；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t641-same-author-directed-closeout-20261016T225217Z/tmp。在新OUT按原R1实际交付复制所需源码/输入/数据，不复制缓存/pytest巨产物。当前T1K定向要求如下，优先于旧spec的歧义；原授权边界未变。

T1K对T638移动稿的明确续作（同一作者/仅离线fixture/127/UDS；0SSH/RPC/生产）：
1. load_cursor_policy要求journal/producer_journal都直接parent==run不符实际C1。最新纠正：事件路径run/nodestate-events.jsonl（不是events.jsonl），匹配journal为run/nodestate/nodestate-would-send-journal.jsonl；不可误读顶层空FULLEXEC journal，不搬/复制生产日志凑布局。策略精确限定真实相对路径/NOFOLLOW身份并用相同树布局测正式main。
2. readonly_idle_ns硬帽500ms通常等不到真实would-send。需有界等待新鲜候选的可达路径；无候选空转超时必须明确NOT_READY/UNKNOWN，不能PASS。等待时不重置producer原构造mono/boot，不放宽300ms，不以收到时间当构造时间。
3. 前缀每行fsync且预算2s会造成新启动阻断。用现有真实first10快照离线计时/容量核：ops/t2/liq/t598-r2-cutover-20261016T2107Z/first10-snapshot/nodestate-events.jsonl.raw；10972066B/6671行/SHAdfea1b7cfe4157d85647b93487404a9ae95bcea21d88f17349de5b9cef4b98ba，以原件实核为准；匹配nodestate__nodestate-would-send-journal.jsonl.raw。前缀可用聚合prefix SHA/行数/候选排除计数与PRE_ADMISSION_UNATTEMPTED有界审计，别逐行资金式fsync；广播前资金意图单次同步/冻结primitive一律不动。有限byte/line/time策略保持并机械测真实原规模，不能只合成小前缀。Mac离线耗时不冒Ohio实测。
4. 必须消费T639旁证：T2既有R7自核意见（非新用户授权），原7d/16ef才是权限；genesis-only专项审是具体代码/配置/argv审定职责，不是原R7新增条款/人类粘贴门。bootstrap不能硬等最终资金ACCEPT；整包审后再交T2具体初始化批准，本轮仍0生产取锁/建账/nonceRPC。
5. 全部T638三源文件/冻结9pin/资金caps/税接口不动、同FD/O_RDONLY/NOFOLLOW/有限完整LF/前缀仅未尝试排除、300ms/四差argv/20提交后结束不等21均照旧。保留已采纳T626状态不覆写与正式decoder纯V3组件。
R1若已完整消费这些要求并实测则仅明确承接与核同，不无谓重写；否则在新r2 ROOT最小delta，原件不覆盖。


所有新产物只在新OUT，无git/TASKS/主仓报告修改。原任务完整spec与已有负例保留，按真实差异跑必要测试；最多3新/改源测试文件（沿原任务三文件），没有额外code模块/测试脚本藏在数据内。只离线/本机127/UDS（T640严禁真实节点网络），不SSH、不新RPC、不生产操作、不stage、不用真实key。输出最小完整diff、原SHA/数据映射、精确请求或argv、真实原件回归、测试命令stdout/stderr/rc和完整MANIFEST及REPORT。明确逐条承接T1K问题/尚未达项；不为出绿伪造fixture/改帽/改语义。工具每次输出<=200行/12KB。原独审正在核的意见保留，最终交主控再按冻结版复核，不提前称生产PASS。