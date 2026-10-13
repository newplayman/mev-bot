unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级agy gemini-3.8-flash-high，S0-BATCH-PROGRESS第二轮返修；首medium9149实反例失败一次（empty pending恢复卡住、损坏journal忽略、HB竞争、新增unlink违反硬线），PROTOCOL允许升档，理由已记TASKS。deadline2026-10-13T14:15Z。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-batch-progress-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-batch-progress-20261013/r2
PARENT: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-batch-progress-20261013/parent-review
ART规格只读ops/c2/gen/SPEC-S0-BATCH-PROGRESS-CN.md，读该自包含范围，不通读仓库；原诊断REPORT-S0-CANDIDATE-HB-STALL.md/11:56checkpoint17只历史快照，不能当前还写17/151。
只本地代码/mock、单进程<300MB，TMP/缓存DATA/外置。不得网络/RPC/SSH/生产/停止或重启/签名/交易/资金/钱包/key2，不提交、不动ART他人branch、不派下级、不删除文件（包括unlink/rmtree/临时文件/测试清理）；需要移除当前逻辑文件，rename/mv到证据archive而不是删除。原已有run_pricer tmp_out.unlink也应改任务范围内archive，重复archive用唯一名不能覆盖旧证据。测试使用持久fixture目录而非会自动删除的TemporaryDirectory，所有产物保留DATA，外置空间足；不要靠mock删除成功绕硬线。
首轮source SHA8007f224a5762363e030ef8719872d2f10baeffd0d14fccd91b75940a1ef673d/blob29613560e6484137a146f055259d32d4f4aa025d；testSHAc9289d472d26113f4e5a19b1ee48bfc054126f123fe4b450158d859ecedc563d/blobe80d0c346b5bcea5717898655a8724d18770cced。冻结RAW/两源码在PARENT/r1-*。
必须先读PARENT/counterexamples.json，二级无网络实跑实际candidate_loop已证：
- journal pending=[] processed_count2 target_offset100 committed0；candidate_loop(max_iterations=1)返回0却offset仍0且journal留存，因为commit仅在if new_positions内，重启无限idle不完成。
- damaged journal '{'返回None，failopen；HB flush两线程同temp.replace同步复现FileNotFoundError。test“两阶段一致”只是直接write/remove，没跑故障点入口；test168批在0.5sec结束，10秒heartbeat后台线程一次没tick，没验证长阻塞时新写/写者竞态。
必要返修（保持原scope，第二轮仍不足部分接受，不第三轮）：
1. 完整两阶段journal状态机：合法schema版本/类型/offset边界/processedcount总数/pending身份与observer对应；invalid/truncatedjournal保存现场并stop错误HB，不能当缺省重新开batch。完成空pending但offset未commit的restart须按已确认target安全commit再archive；offset已commit但journal未archive不能倒退/重新emit；journal.start与现offset不一致需明确处理，linecount累计多次restart不能重复加，currentoffset确认规则保持。
2. Journal、候选outbox/output与cache确认durable：write临时file.flush/fsync→replace→fsync父目录必要；journal才确认已emit及真实终结状态，archive替unlink留证。不要journal先去掉pos但all_new_cache_rows等到全batch才写，崩溃中段会永久丢前pos的pricer研究输出；每pos先durable必要输出再确认。候选append、journal confirmation之间崩溃重启不得重复“本可发送”；不拿无候选fixture验证exactlyonce。部分写/JSONL半行处理failclosed留证据而非任意忽略；读不全不能当空file。dedup只tail5000无法保证跨大batch：按journal/outbox稳定eventID恢复，本期合法原候选语义不变，不因地址/signal相同但实际参数/利润/repay不同错合并。
3. 候选批内HB并发真正单writer：目前flush持lock造payload后释放才write_heartbeat，主+后台用同tmp竞争。锁覆盖snapshot/完整file写或单线程专写；不要吞异常让main假正常。实际定时线程长单pos阻塞/锁等待HB仍<=30s，progress timestamp不变、HB wall timestamp变，区分主线程alive与处理进展；finally结束状态stopped/completed/error要真实不继续显示processing，并join确认无孤儿worker。
4. last_rpc_attempt原仅set_rpc_waiting+调用quote_positions前一次，不能标“最后真实RPC”；collect_state/route任何rpc.request都更新真实dispatch/完成快照而非每position开始。不能增加网络/改每小时2400、每endpoint1rps、watch450/600s、fallback120。若只有operation起点则字段改名operation_waiting_started_at，不假RPC attempt。HB状态具体paused_429/paused_hourly_cap而非泛gate_tripped；gate snapshot取得真实内存值则使用，否则UNKNOWN不0；extral字段恢复后清理不残留paused原因。
5. 429/hourly保留当前pos并周期HB/可STOP中断，同posper120cap可以原规则终结skip但有明确持久reason（不是只alert+processedcount）；RpcFailure/未知异常pending保存，最终HB终止错误。生产原168行历史不能从17cp说151当前未处理，raw只11:56历史；交dryrun设计或仅offline读取已冻结数据做未知清单，禁止生产offset回退/追加RPC/真replay。
测试：实际candidate_loop在（读journal后、已append真实非空候选而未confirm、已确认cache/journal、最后pending=[]但offset未写、offset已写未archive、archive后）逐点中断+2次restart，全部输入无漏无重复非空候选/研究cache；malformedjournal failclosed；用加速timer真实线程与阻塞pricerEvent测多个tick和并发写，不需要实际sleep30s/600s；不只mockflush算成功。S0_STOP/429/hourly/异常真实状态，基础合法emptybatch/cachehit行为不变。全RPC/网络failclosed mock，禁止测试尝试真实请求；重用已成功单测不无意义反复全量。
交付DATA/REPORT-S0-BATCH-PROGRESS-R2.md<=40行（不要只worktree/reportstdout）、hash/blob/diff/实际测试输出、一切UNKNOWN；未部署未生产。先冻结基线再写，三级退出后二级验收，不第三轮同spec。
反造假原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
