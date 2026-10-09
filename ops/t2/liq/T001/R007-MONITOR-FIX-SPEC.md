unattended, do not ask Proceed.
继续同一R007监控任务第2次交付（初版独立验收失败），仅在 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r007-monitor 分支liq/r007-monitor，初版862d7e305a43733182ae8a015f92bafc56bf39ad。禁止删除（文件重写用原位写）、真实key/token/资金/交易/feed/~/rh，无RPC，无远端进程启停，tmp全部外置。
最多5项：
1. 修bot/liq_wsnet/traffic_monitor.py完整市场hash严格等值隔离（TARGET_MARKET_ID沿t8_shadow.py WS），aux缺market拒绝。只计真实T8 Liquidate日志，用实际t8_shadow.py events写入格式：可靠来源结构/signature、合法32byte txhash、log_index、block/time，按(txhash,log_index)去重；不要为了fake测试编造一种与真实源不兼容结构。近似prefix+kind=prediction+tx=not-a-hash现被误计1；重复tx/log现计2；aux仅{ts,description}且无market被误计1，修复反例。
2. 缺失/空/坏源/部分坏区分，缺失或损坏不得actual_liquidations_6h=0且gaps=[]。本地日志观测数与链上真实总数分离，输出observed_count和coverage_status/start/lastseen/gap/可用区间，来源不足则全窗真实计数UNKNOWN。空events+aux7h前只能说可见日志窗内0条，不能说链上过去6h0笔；以T8 heartbeat只能表述采集存活，不证明全窗事件完整覆盖。保留旧C2失鲜记录。
3. 数值时间拒绝bool/NaN/Inf/未来不合理，APR/util finite且范围有效，age不允许把future变0，旧source须STALE/UNKNOWN。动态来源读前后stat/hash稳定，snapshot实际用到的source SHA/size绑定，源追加变化重试有界或UNKNOWN。
4. 有意义针对反例测试，完整输出保存外置，真实快照重新执行，独立健康raw已在 /Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r007-health-raw-20261009T1309Z.json，不必重跑SSH；只读核真实性并引用原UTC/sha。快照利用率/APR实数来自真实source明确百分比单位，未知写UNKNOWN。
5. 提交分支新SHA，≤40行中文报告首行[BLOCKED]或[DONE]（非#标签），列实际输出/外置raw/SHA/gitstatus/limitation，明确非C2最终PASS，修改初版“最近6h真实清算0”错误结论。不得动根共享主树。本任务两次验收不通过才升luna。
独立审查人r007_review，完成后父会交叉审冻结SHA；不要声称全部通过而只有TODO/checklist。
