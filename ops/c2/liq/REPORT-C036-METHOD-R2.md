[ESCALATE] C036口径第二次medium断连，零有效交付；按一级规则升flash-high接续

- 实际核验时间2026-10-13T07:21–07:26Z；medium88260已退出，guard通知不构成通过。
- worker.log为Remote end closed connection，AGY_ERROR code2/grpc，error_id527379c3-19f6-49d9-a28a-c67c498b9652-43；没有修正摘要、基准、UNKNOWN表或测试输出。
- 唯一PROGRESS.txt仅STARTED/STAGE_1_INPUT_VERIFICATION；专属工作树git status clean、无新提交，tip96626d02。U26D专属目录不存在，未发现可接续的该任务产物。
- 首次64909亦传输失败；本次是按一级06:42Z规则进行的同档重试，再失败转flash-high。不是第三轮实现返修：两次均无实现交付可验。
- 新执行器agy gemini-3.8-flash-high PID1512，退出守护1873，截止守护1882，截止08:30Z；升档理由两次medium真实断连，不自行回退codex。
- 新spec：specs/C036-METHOD-ACCEPTANCE-HIGH.md；先交小CSV分层去重摘要及基准差异，按需流式处理缓存，不重扫/不新RPC/不在Mac跑大缓存。
- 原证据/ready仍在；旧候选活动率与验证子集均值相乘、脚本年期望继续作废；真实经济事件频率、完整23笔基准和我方可达/q保持UNKNOWN，不能用0替代。
- 既有二级链证已暂并R046；最终修正实际交付验收后再完成终判并ESCALATE。
- 外置日志：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-method-acceptance-r2-20261013/{worker.log,PROGRESS.txt}；新运行目录c036-method-acceptance-high-20261013。
- 旧本机deadline89214已核对脚本/任务身份后停止，未碰远端计算或生产服务。
