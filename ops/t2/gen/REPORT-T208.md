[DONE] T208 转发退出通知核验：首次launcher退出，当前迁移任务仍在执行
- 本次两条wrapper通知对应初始41033/41051；kill-0均已退出，日志SyntaxError证据存在。
- T207已修正launcher且compile通过；初误没有启动模型，不计执行器失败、不升级、不重复派。
- GA当前wrapper41486/worker41493/守护41495均kill-0存活，exit.json不存在。
- GH当前wrapper41488/worker41492/守护41494均kill-0存活，exit.json不存在。
- 当前worker日志有实际代码/预算核查命令输出，说明在执行迁移；尚无远端resume完成交付可验收。
- 保留原45min截止13:15:19Z与业务任务原截止、资源/预算/不硬杀纪律。
- 父证据gen/remote-migration-t207/stale-exit-review-t208.json；没有新增模型/采集/重计算。
- 状态板/TASKS记账，notify一级后结束本轮，后续等修正后PID的退出守护。
- 2026-10-11T12:32:28.716869+00:00
