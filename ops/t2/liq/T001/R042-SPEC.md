# R042 块内位置分解（离线/链上只读，agy flash-medium 第1档）
你是三级执行器，CWD为本spec所在worktree根目录，分支liq/r042-block-position。本任务45分钟截止2026-10-10T14:30:50.595685+00:00。仅本线文件允许写；不改控制器/runner/资金代码。禁止签名、广播、新真钱、连接真实feed、重启生产服务、读取任何密钥内容、删除文件、reset/forcepush/改他人分支。输出/临时/缓存都外置盘。
输入：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R038-LIVE-EVIDENCE/（12次nonce224..235）及/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R041-LIVE-EVIDENCE/（20次nonce236..255）。根正在归档R041，如本地目录尚无，允许SSH/SCP读取Ohio /home/ubuntu/ohio_research/r041-trigger/run-20261010T131121Z/ 内journal-r041-live.jsonl、results-r041.json、canonical-evidence.json、reconciliation.json、posthoc-attribution.json、comparison-r038.json、r028-live-config.json。SSH ubuntu@3.18.104.246 -i ~/.ssh/aws-rh.pem，只引用key路径不读取打印内容；不碰~/rh。HTTP RPC沿用现有只读helper的公开RPC端点/文件引用，不输出credential；不得eth_send*。输入保持只读并记录SHA。
任务对32笔逐笔（不按多池重复加权）：
1 N+1块我方前每笔交易（包括idx0系统交易单列）：hash/from/to/selector/idx、是否与trigger实际Swap同池（V4 manager+poolId、池日志；仅地址/selector相同不算同池）、重复sender次数和证据；重复出现只能标重复地址/候选bot，不能认定bot。需要eth_getBlockByNumber(...,true)+必要receipt/log；RPC有界退避、缓存到OUT，不使用新的livefeed。按块总交易数量给含/排系统两种归一化位置，分母小标DEGENERATE。
2 每nonce以SEND_START.send_start_mono_ns与send_start_utc成对做clock映射；不能用异步journal.timestamp_utc冒充真实SEND_START。两路send_start_utc有差异，记录映射差和系统UTC/NTP未知误差。用trigger_recv_mono_ns恢复feed recv UTC，与N及N+1 block.timestamp比较。block timestamp若仅整数秒，不得声称测出毫秒精确的出块/feed传播；给秒量化区间和UNKNOWN，区分sequencer时间戳与实测出块时刻。R038旧timestamps语义和decoder延迟校正要说明依据，禁倒用未来观察。
3 同一已签hash两路广播，ACK仅adapter接收返回；CANONICAL_WINNER是否能证明入口线路？核代码语义，若只是首ACK/receipt先发现就UNKNOWN，不能由BR ACK更快推出BR先被排序器收录。给分路由ACK p50/p90/缺失。
4 分解feed传播、发送链路、出块节奏可辨识的值/上下界/UNKNOWN，不强迫三项加起来；需要精确排序器入口/出块测量而当前没有则明确无法识别。换机房/通道/直连建议须基于当前证据，若不能选就给最小补测需求，不上网推荐产品、不引新连接/交易。
交付：tools/r042_block_position.py 可重算；逐笔32行JSON+CSV、所有preceding tx明细、RPC原始缓存与SHA（大文件OUT_DIR=/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042，repo仅小证据索引）、summary.json（带n/UNKNOWN/时钟误差/采集命令），REPORT-R042-WORKER.md中文带[DONE]/[BLOCKED]，commit仅自己的脚本/报告/小证据。根验收之前只交事实与证据，不宣布最终裁决。合适的fake回归验证idx0、多池去重、整秒时间戳区间及无路线归因，至少抽查真实32样本完整性。只读批量RPC总任务有界；若需长跑脚本先交RUN_PLAN根启动，不自己放后台常驻。完成后notify，脚本输出实际pid/commit/SHA/测试，不等待。未经审阅优化不要合入R041运行代码。
反造假三条原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
