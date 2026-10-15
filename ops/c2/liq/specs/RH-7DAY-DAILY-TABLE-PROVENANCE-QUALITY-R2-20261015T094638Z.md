unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-r2-20261015T094638Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-r2-20261015T094638Z/evidence-20261015T094638Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
SOURCE_R1=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-20261015T093623Z/evidence-20261015T093623Z
INTAKE=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t152-seven-day-intake-20261015T094512Z
18min有限，前5min代码落盘、不后台/不自派，不改T148/M4/慢速Sonnet题。项目Python显式PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard PYTHONDONTWRITEBYTECODE=1；AGY控制面不注入。
根验R1 5SHA同/原11tests0/禁删0，但根counter.py实证：仅tx/block/legs/net_usd999且无token_flows/gas/FX也parse成功，tx_index默认0；有单正币仍直接信999。反例原stdout/exit在INTAKE。唯一质量R2，原件只读，复制至OUT/pkg修。
必须修：1 明确事件证据状态。token_flows缺失/非法/多正币/负币/原生缺trace一律UNKNOWN/不进已证闭环人口，不能默认True，非法数不能变0。base-unit金额用int/Decimal拒NaN/inf与截断精度；首尾同币依据真实逐币净流且保留事件来源request/raw SHA。
2 不信任输入net_usd；逐receipt gasUsed*effectiveGasPrice与同块FX proof绑定(tx/block/hash)，missing=>net=null带原因，gross币种USD/WETH单位不可互换，不能仅有string proof就声称验证；静态引用须明确VERIFIED由root认可的SHA映射或只能UNVERIFIED。不能伪造真实proof。原slack样例只缺省映射，不能当闭环证据。
3 未知tx_index/legs/is_stock保持null/UNKNOWN，不假填0/false；txhash/地址/块号格式校验；重复tx任一经济字段/证据不同必须冲突，不仅block/index比对。冲突要排除对应已录行的可信统计并保留冲突原件，不能首条赢。
4 原SQLite :memory:+seen_txs全量字典违反流式内存，改研究临时路径mkdtemp留存的磁盘SQLite/PERSIST，分批统计SQL游标；不能全量fetchall堆内存；额外CLI真实__main__读取JSONL/SQLite并把输出/覆盖meta/源SHA落新唯一目录，已有目标拒不覆盖。tests只mkdtemp保留。
5 Swap p75以完整区块独立block_count输入/表一块一条计数(冲突UNKNOWN)，非按套利事件数重复加权；slack stale_k与首个盈利块k不能OR混成同一分母，BLOCK_START才可进慢速桶；k_first没校准UNKNOWN。首位机器人count/amount排序各写identity，未知net不当0。
6 四列分桶/净额/剔尾floor(N*.01)/未知分母/0事件完整日保留/partial不全日化按T149勘误。可执行证据为未经root验证不判EXECUTABLE或满足>=1%闸；本单不产真实7day数字，也不重跑旧tx.to现金流。
保留11原tests但修旧tests错误期待；增加CLI级反例：missingflow+net999不得已证；提供net999无gas/FX必须null；小于float精度的一负wei拒；NaN拒；未知index不入idx0；重复经济冲突；同block两事件不重复Swap计数；partial/零日/人口floor与net单位校验。所有mock TEST_ONLY，tests0RPC+socketguard。交原stdout/exit+schema/CLI/runbook+SOURCE-MANIFEST与<=20行报告；完整领域分析等真实输入，不伪造数字。
