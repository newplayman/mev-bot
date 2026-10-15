unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-20261015T093623Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-20261015T093623Z/evidence-20261015T093623Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
项目测试显式PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard，模型控制面不注入。限18min，前5min写实体代码，最后交<=20行REPORT+MANIFEST，留原stdout/exit，代码只在OUT。
新工程阶段R1：RH-7DAY-OFFLINE-DAILY-TABLE。不是慢速eth_call模拟(一级Sonnet负责)，不是旧接收合约cashflow口径重跑。本单纯离线实现日表汇总器，worker0RPC/SSH；不宣称7天已采全。
先读ROOT_REPO/ops/c2/liq/RH-7DAY-DOC-ERRATA-T149-20261015.md和一级顾问#11四列要求(见ROOT_REPO/docs/onchain-research/HANDOFF_20261015_T1E_CN.md)，参考文档字段在/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-spec-only-r2-20261015T091504Z/evidence-20261015T091504Z/result-schema.json，但旧schema非执行标准，修UNKNOWN null/截断公式等勘误。
交付OUT/pkg/daily_table.py，显式event-input-schema.json+来源字段映射、结果schema、测试原件stdout/exit、源码SHA。只读JSONL/SQLite输入，流式以SQLite聚合，构造明确的逐事件接口：tx/hash/block/index/timestamp/arbitrage_address/腿数/池型列表/股票标识/hook建模/起始币及净流入/逐笔gasUsed/effectiveGasPrice/同块FX来源(没有则净USD=null)/slack信息/可执行证据。其他币净0且恰好一币净正才可闭环；不重新假设tx.to是利润地址；原生ETH没trace UNKNOWN。
四列①腿数×V2/V3/V4无hook/已建模hook/未建模hook/股票×我方可执行(没证据UNKNOWN)，笔/完整天、剔尾净USD/天；②slack>=2赢家k(首个盈利块与只知池未动stale_k必须分字段，不能混)，块内index分布、top1/top3占比(同时注明笔数/金额分母)；③逐笔净额median/p75及净>=$0.50笔数；④前1%=floor(N*.01)，按明确人口/排序列时间/路线/池/股票/费率。额外每块swap数p75必须真实Swap计数，不拿套利条数替代。未知不能填0；多币无法折价另列，不捏造可执行份额或slack。
排除Morpho0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010；固定奖励0x07964f135f276412b3182a3b2407b8dd45000000独列；复杂8地址名单未提供UNKNOWN不猜。gas=gasUsed*effectiveGasPrice(L1已含，不能重复加)，同块FX缺失则netUSD=null，grossUSD不得冒净USD。
输入覆盖完整日即使0事件保留分母；partial不得年化/全日化；n<10标精度退化不丢零日。全7天只有真实覆盖7天方能称7天结果。历史gross/校准率不进资金信封。无RPC/hash证据不得claimed executable。root现有slack文件只是部分字段映射样例(非完整输入)：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t146-priority-inputs-20261015T0842Z/slack_events.jsonl；缺字段应UNKNOWN，禁止为了样例全绿假填。
最少测试：完整零日保留/partial拒全日化/单位币种不混/缺gas或FX净null/两正币拒闭环/总笔重复冲突/不同人口floor截断3348=>33与33893=>338/剔尾分母/未知可执行不判真。可用明确synthetic unit fixtures，全部带TEST_ONLY，不制造真实收据/原始RPC。只实现透明汇总与原字段溯源，不编造24h/7天数字。
