unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-collector-20261015T093623Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-collector-20261015T093623Z/evidence-20261015T093623Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
项目测试显式PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard，模型控制面不注入。限18min，前5min写实体代码，最后交<=20行REPORT+MANIFEST，留原stdout/exit，代码只在OUT。
新工程阶段R1：RH-7DAY-SINGLE-DAY-COLLECTOR。上一阶段是三份文档准备，本阶段仅实施单日采集入口，不重做第三轮文档泛审，不做慢速模拟(一级Sonnet已接手)，不碰T148钱代码。
先读ROOT_REPO/ops/c2/liq/RH-7DAY-DOC-ERRATA-T149-20261015.md(优先于旧文档)。参考安全源码只读：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-rh-census-capture-20261015T041426Z/pkg，以及/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-transfer-collector-20261015T061125Z/evidence-20261015T061125Z/pkg。按需复用、不要遍历仓库。
交付OUT/pkg内可真实执行__main__的single_day_collect.py及必要依赖、ROOT-RUN.json、测试原stdout/exit与所有源SHA。root验后亲起家庭d3-111-claude /data2唯一新路径。只允许家庭进程本机127.0.0.1:8547，chain4663；禁止外部地址fallback/HTTP redirect/外部RPC/key/feed。签发端RPC预算不使用。
输入--start-time/--end-time及现有raw索引只读引用；目标仅基准日之前第一个缺失日，时间边界用header二分：首块timestamp>=T且前块<T，end=次日start-1，不要求精确相等。显式拒绝与已完整88072745..88930070重叠，不写死144000块；144000是logical RPC上限。目标<=已同步head-100，非初始重同步，历史不套head10s闸。
逐日分批，不自动7天；Swap V2/V3/V4及ERC20 Transfer用getLogs按topic分流自适应区间(初始20000，响应过大/超时减半、错误非空不推进)。日志量大流式落SQLite/raw，不全量内存；已有实际Swap/Transfer表兼容方案写清。raw完整请求+响应(id/SHA/bytes/method/params)绑定，error/removed/重叠冲突UNKNOWN，coverage只成功后推进，末尾无洞验证。ERC721 topics4不能当ERC20。
预算CLI硬参数：<=5rps，logical144000/响应累计16GiB/单响应16MiB/保守reserve128GiB/3h/内存<=4GiB/nice10/oom1000/磁盘85%停，流式read单响应限帽；各次尝试在HTTP前durable charge，解析/网络失败也消耗logical，预算不能通过重试/resume重置。重用原路径只能只读，续跑新唯一路径载旧charge/coverage/raw引用，失败不删除、不truncate。数值帽是本次准备建议，root启动前配置实值核磁盘。SQLite PERSIST/FULL，禁止双层拿同一个flock死锁(仅自己的研究锁，不生产锁)。
有mock标识隔离的最小测试：error不前进覆盖/超帽不发HTTP/流式体限/跨日边界非恰好相等/已有完整日不重复/恢复不reset/恶意endpoint及redirect拒/重复id或receipt混块拒。测试只是测试，不伪实测RPC。若18min内来不及，先可跑单日Swap+Transfer collector/测试，不用写商业结论或收入。
